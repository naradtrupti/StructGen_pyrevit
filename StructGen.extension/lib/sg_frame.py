# -*- coding: utf-8 -*-
"""StructGen: read and write the structural model in Revit.

Used by Export STAAD, Place Slabs and Place Footings, so all of them read
the model the same way. Lengths go out in mm (Revit works in feet inside).

IronPython 2.7: no f-strings.
"""
import math
import re

from pyrevit import revit, DB, forms

import sg_common as sg

FT = sg.MM_PER_FT
BIP = DB.BuiltInParameter

SLAB_TAG = "SG:SLAB"    # Comments = SG:SLAB:S1:L2, Mark = S1-L2
FTG_TAG = "SG:FTG"      # Comments = SG:FTG:F1:C001, Mark = F1-C001
FOOTING_FAMILY_HINT = ("Structural Foundations > "
                       "M_Footing-Rectangular.rfa (or Footing-Rectangular.rfa)")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def text_param(el, bip):
    p = el.get_Parameter(bip)
    if p is None:
        return ""
    return p.AsString() or ""


def level_height(doc, el, level_bip, offset_bip):
    """Height in mm of a level parameter plus its offset, or None."""
    p = el.get_Parameter(level_bip)
    if p is None:
        return None
    level = doc.GetElement(p.AsElementId())
    if level is None:
        return None
    off = el.get_Parameter(offset_bip) if offset_bip is not None else None
    off_ft = off.AsDouble() if off is not None else 0.0
    # ProjectElevation: same origin that Place Columns / Place Beams use
    return (level.ProjectElevation + off_ft) * FT


def size_param(doc, el, names):
    """First length parameter found (instance, then type), in mm."""
    for owner in (el, doc.GetElement(el.GetTypeId())):
        if owner is None:
            continue
        for name in names:
            p = owner.LookupParameter(name)
            if (p is not None and p.HasValue
                    and p.StorageType == DB.StorageType.Double):
                value = p.AsDouble() * FT
                if value > 1.0:
                    return value
    return None


def round5(mm):
    return round(mm / 5.0) * 5.0


def save_with_retry(write, file_ext, default_name):
    """Ask where to save, then call write(path) and return its result.
    If the file is open in another program (STAAD.Pro and Excel lock the
    files they have open), say so and ask again. None if the user stops."""
    while True:
        path = forms.save_file(file_ext=file_ext, default_name=default_name)
        if not path:
            return None
        try:
            return write(path)
        except Exception as err:
            again = forms.alert(
                "Could not write:\n{}\n\n{}\n\nThe file is probably open in "
                "STAAD.Pro or Excel. Close it there (STAAD: File > Close), or pick "
                "another name.\n\nTry again?".format(path, err),
                title="StructGen", yes=True, no=True)
            if not again:
                return None


def ground_level(doc, z_mm, tol=50.0):
    """Lowest Revit level at or above z_mm. With the STAAD supports at the
    footing tops this is the level the columns are based on (Level 1)."""
    for lv in sg.get_levels(doc):
        if lv.ProjectElevation * FT >= z_mm - tol:
            return lv
    return None


def level_at(doc, z_mm, tol=50.0):
    """The Revit level at this height (mm), or None."""
    best, best_d = None, None
    for lv in sg.get_levels(doc):
        d = abs(lv.ProjectElevation * FT - z_mm)
        if d <= tol and (best_d is None or d < best_d):
            best, best_d = lv, d
    return best


# ---------------------------------------------------------------------------
# Read columns, beams, walls, slabs
# ---------------------------------------------------------------------------
def read_columns(doc, problems):
    columns = []
    for el in sg.find_tagged(doc, DB.BuiltInCategory.OST_StructuralColumns,
                             sg.COL_TAG + ":"):
        tag = sg.get_comment(el)
        parts = tag.split(":")       # SG : COL : C001 : L1 (: B-2 in grid mode)
        if len(parts) < 4:
            problems.append("Column {}: Comments '{}' not understood.".format(
                sg.id_int(el.Id), tag))
            continue
        cid = parts[2]
        mark = text_param(el, BIP.ALL_MODEL_MARK) or "{}-{}".format(cid, parts[3])

        loc = el.Location
        if not isinstance(loc, DB.LocationPoint):
            problems.append("{}: slanted column, skipped.".format(mark))
            continue
        pt = loc.Point

        z0 = level_height(doc, el, BIP.FAMILY_BASE_LEVEL_PARAM,
                          BIP.FAMILY_BASE_LEVEL_OFFSET_PARAM)
        z1 = level_height(doc, el, BIP.FAMILY_TOP_LEVEL_PARAM,
                          BIP.FAMILY_TOP_LEVEL_OFFSET_PARAM)
        box = el.get_BoundingBox(None)
        if z0 is None or z1 is None:
            if box is None:
                problems.append("{}: no base/top level, skipped.".format(mark))
                continue
            z0, z1 = box.Min.Z * FT, box.Max.Z * FT

        # Section from the column's plan outline: size along X and along Y.
        # Place Columns turns columns by 0 or 90 degrees to follow the wall,
        # and the outline follows that turn.
        if box is not None:
            sx = round5((box.Max.X - box.Min.X) * FT)
            sy = round5((box.Max.Y - box.Min.Y) * FT)
        else:
            sx = sy = None
        angle = abs(getattr(loc, "Rotation", 0.0)) % (math.pi / 2.0)
        if 0.01 < angle < (math.pi / 2.0 - 0.01):
            problems.append("{} is turned at {:.0f} deg (not 0 or 90): its section "
                            "is only approximate.".format(
                                mark, math.degrees(loc.Rotation)))

        columns.append({
            "cid": cid, "sg": mark,
            "x": pt.X * FT, "y": pt.Y * FT, "z0": z0, "z1": z1,
            "b": sx, "h": sy,
            "eid": sg.id_int(el.Id), "uid": el.UniqueId,
        })
    return columns


def read_beams(doc, problems):
    beams = []
    for el in sg.find_tagged(doc, DB.BuiltInCategory.OST_StructuralFraming,
                             sg.BEAM_TAG + ":"):
        tag = sg.get_comment(el)
        parts = tag.split(":")       # SG : BEAM : B001 : L2 : C001-C002
        if len(parts) < 5 or "-" not in parts[4]:
            problems.append("Beam {}: Comments '{}' not understood.".format(
                sg.id_int(el.Id), tag))
            continue
        bid = parts[2]
        c1, c2 = parts[4].split("-", 1)
        mark = text_param(el, BIP.ALL_MODEL_MARK) or "{}-{}".format(bid, parts[3])

        loc = el.Location
        if not isinstance(loc, DB.LocationCurve):
            problems.append("{}: no location line, skipped.".format(mark))
            continue
        crv = loc.Curve
        z = (crv.GetEndPoint(0).Z + crv.GetEndPoint(1).Z) / 2.0 * FT

        b = size_param(doc, el, ["b", "Width", "B"])
        h = size_param(doc, el, ["h", "Depth", "H"])
        if b is None or h is None:
            box = el.get_BoundingBox(None)
            if box is not None:
                if h is None:
                    h = (box.Max.Z - box.Min.Z) * FT
                if b is None:
                    b = min(box.Max.X - box.Min.X, box.Max.Y - box.Min.Y) * FT
            problems.append("{}: size read from its outline ({:.0f} x {:.0f} mm)."
                            .format(mark, b or 0, h or 0))

        beams.append({
            "bid": bid, "sg": mark, "c1": c1.strip(), "c2": c2.strip(), "z": z,
            "b": round5(b) if b else None, "h": round5(h) if h else None,
            "eid": sg.id_int(el.Id), "uid": el.UniqueId,
        })
    return beams


def read_walls(doc, problems):
    """Straight basic walls (sg_common.collect_walls) with base and top height."""
    raw, skipped = sg.collect_walls(doc)
    walls = []
    for w in raw:
        el = w["element"]
        z0 = level_height(doc, el, BIP.WALL_BASE_CONSTRAINT, BIP.WALL_BASE_OFFSET)
        hp = el.get_Parameter(BIP.WALL_USER_HEIGHT_PARAM)
        height = hp.AsDouble() * FT if hp is not None else None
        if z0 is None or not height:
            box = el.get_BoundingBox(None)
            if box is None:
                continue
            z0, z1 = box.Min.Z * FT, box.Max.Z * FT
        else:
            z1 = z0 + height
        walls.append({
            "x1": w["start"][0] * FT, "y1": w["start"][1] * FT,
            "x2": w["end"][0] * FT, "y2": w["end"][1] * FT,
            "t": w["thickness"] * FT, "z0": z0, "z1": z1, "eid": w["id"],
        })
    reasons = {}
    for wid, why in skipped:
        reasons[why] = reasons.get(why, 0) + 1
    for why in sorted(reasons):
        problems.append("{} wall(s) skipped ({}): their load is not in STAAD."
                        .format(reasons[why], why))
    return walls


def read_slab_thickness(doc, problems=None):
    """{level height mm: thickness mm} from the slabs Place Slabs made.
    Adds a warning to problems if a slab is not as thick as its type name says."""
    out = {}
    bad = set()
    for el in sg.find_tagged(doc, DB.BuiltInCategory.OST_Floors, SLAB_TAG + ":"):
        p = el.get_Parameter(BIP.FLOOR_ATTR_THICKNESS_PARAM)
        lv = doc.GetElement(el.LevelId)
        if p is None or lv is None:
            continue
        tname = sg.el_name(doc.GetElement(el.GetTypeId()))
        m = re.search(r"SG Slab (\d+)mm", tname)
        t_now = p.AsDouble() * FT
        if (m and abs(float(m.group(1)) - t_now) > 1.0) or t_now > 250.0:
            bad.add("{} is {:.0f} mm thick".format(tname or "slab", t_now))
        off = el.get_Parameter(BIP.FLOOR_HEIGHTABOVELEVEL_PARAM)
        z = (lv.ProjectElevation + (off.AsDouble() if off is not None else 0.0)) * FT
        t = round5(p.AsDouble() * FT)
        key = round(z)
        out[key] = max(out.get(key, 0.0), t)
    if bad and problems is not None:
        problems.append("Slab thickness looks wrong ({}). Run Place Slabs again "
                        "(it repairs the type), then Export STAAD.".format("; ".join(sorted(bad))))
    return out


# ---------------------------------------------------------------------------
# Slabs (floors)
# ---------------------------------------------------------------------------
def concrete_material(doc):
    mats = list(DB.FilteredElementCollector(doc).OfClass(DB.Material))
    for want in ("Concrete, Cast-in-Place gray", "Concrete - Cast-in-Place Concrete"):
        for m in mats:
            if sg.el_name(m) == want:
                return m.Id
    for m in mats:
        if "concrete" in sg.el_name(m).lower():
            return m.Id
    return DB.ElementId.InvalidElementId


def _set_floor_thickness(ftype, thickness_mm, material_id):
    """Make a floor type one concrete layer of thickness_mm. Two ways are tried:
    edit the type's own layers (keeps Revit's layer rules happy), else build a
    new one-layer structure. Raises with a clear message if neither works."""
    target = sg.mm_to_ft(thickness_mm)
    errors = []
    try:
        cs = ftype.GetCompoundStructure()
        for i in range(cs.LayerCount - 1, 0, -1):
            cs.DeleteLayer(i)
        cs.SetLayerFunction(0, DB.MaterialFunctionAssignment.Structure)
        if material_id != DB.ElementId.InvalidElementId:
            cs.SetMaterialId(0, material_id)
        cs.SetLayerWidth(0, target)
        ftype.SetCompoundStructure(cs)
    except Exception as ex:
        errors.append("editing its layers: {}".format(ex))
    if abs(ftype.GetCompoundStructure().GetWidth() - target) > sg.mm_to_ft(1.0):
        try:
            cs = DB.CompoundStructure.CreateSingleLayerCompoundStructure(
                DB.MaterialFunctionAssignment.Structure, target, material_id)
            ftype.SetCompoundStructure(cs)
        except Exception as ex:
            errors.append("new one-layer structure: {}".format(ex))
    got = ftype.GetCompoundStructure().GetWidth() * FT
    if abs(got - thickness_mm) > 1.0:
        raise Exception("could not set floor type '{}' to {:.0f} mm (it is {:.0f} mm). "
                        "{}".format(sg.el_name(ftype), thickness_mm, got, "; ".join(errors)))


def slab_type(doc, thickness_mm):
    """Floor type 'SG Slab 165mm' (one concrete layer), made if missing and
    repaired if its thickness is wrong. Call inside a transaction."""
    name = "SG Slab {:.0f}mm".format(thickness_mm)
    types = list(DB.FilteredElementCollector(doc).OfClass(DB.FloorType))
    for ft in types:
        if sg.el_name(ft) == name:
            got = ft.GetCompoundStructure().GetWidth() * FT
            if abs(got - thickness_mm) > 1.0:          # left wrong by an earlier run
                _set_floor_thickness(ft, thickness_mm, concrete_material(doc))
            return ft
    bases = [ft for ft in types if not getattr(ft, "IsFoundationSlab", False)
             and ft.GetCompoundStructure() is not None]
    if not bases:
        forms.alert("No floor type found in this model to copy from.",
                    title="StructGen", exitscript=True)
    new = bases[0].Duplicate(name)
    _set_floor_thickness(new, thickness_mm, concrete_material(doc))
    return new


def make_floor(doc, points_mm, ftype, level):
    """Floor with its top at the level, outline through points (mm).
    Revit 2022+ uses Floor.Create; older versions doc.Create.NewFloor."""
    z = level.ProjectElevation
    pts = [DB.XYZ(sg.mm_to_ft(x), sg.mm_to_ft(y), z) for x, y in points_mm]
    lines = [DB.Line.CreateBound(pts[i], pts[(i + 1) % len(pts)])
             for i in range(len(pts))]
    if hasattr(DB.Floor, "Create"):
        from System.Collections.Generic import List
        loop = DB.CurveLoop()
        for ln in lines:
            loop.Append(ln)
        floor = DB.Floor.Create(doc, List[DB.CurveLoop]([loop]), ftype.Id, level.Id)
    else:
        arr = DB.CurveArray()
        for ln in lines:
            arr.Append(ln)
        floor = doc.Create.NewFloor(arr, ftype, level, True)
    sg.set_param(floor, BIP.FLOOR_PARAM_IS_STRUCTURAL, 1)
    return floor


# ---------------------------------------------------------------------------
# Footings (isolated foundations)
# ---------------------------------------------------------------------------
def _length_param(owner, names):
    for name in names:
        p = owner.LookupParameter(name)
        if p is not None and not p.IsReadOnly and p.StorageType == DB.StorageType.Double:
            return p
    return None


WIDTH_NAMES = ["Width", "b"]
LENGTH_NAMES = ["Length", "h"]
# M_Footing-Rectangular: Width runs along X and Length along Y when placed
# without rotation. If your footings come out turned 90 degrees on the first
# run, set this to True.
FOOTING_SWAP_WIDTH_LENGTH = False
THICK_NAMES = ["Foundation Thickness", "Thickness", "Depth"]


def footing_type(doc, name, lx_mm, ly_mm, depth_mm):
    """Isolated footing type with Width (X) x Length (Y) x Foundation Thickness.
    Made by copying a loaded rectangular footing type. Call inside a transaction."""
    symbols = sg.get_symbols(doc, DB.BuiltInCategory.OST_StructuralFoundation)
    for s in symbols:
        if sg.el_name(s) == name:
            return s
    bases = [s for s in symbols if _length_param(s, WIDTH_NAMES)
             and _length_param(s, LENGTH_NAMES) and _length_param(s, THICK_NAMES)]
    if not bases:
        forms.alert("No rectangular footing family is loaded.\n\nLoad one first:\n"
                    "Insert tab > Load Family > {}\n\nThen run this button again."
                    .format(FOOTING_FAMILY_HINT),
                    title="StructGen: missing family", exitscript=True)
    new = bases[0].Duplicate(name)
    if FOOTING_SWAP_WIDTH_LENGTH:
        lx_mm, ly_mm = ly_mm, lx_mm
    _length_param(new, WIDTH_NAMES).Set(sg.mm_to_ft(lx_mm))
    _length_param(new, LENGTH_NAMES).Set(sg.mm_to_ft(ly_mm))
    _length_param(new, THICK_NAMES).Set(sg.mm_to_ft(depth_mm))
    return new


def place_footing(doc, symbol, x_mm, y_mm, level, top_below_level_mm):
    """Footing under a column. Its top sits top_below_level_mm below the level."""
    if not symbol.IsActive:
        symbol.Activate()
    pt = DB.XYZ(sg.mm_to_ft(x_mm), sg.mm_to_ft(y_mm), level.ProjectElevation)
    inst = doc.Create.NewFamilyInstance(pt, symbol, level,
                                        DB.Structure.StructuralType.Footing)
    offset = -sg.mm_to_ft(top_below_level_mm)
    done = False
    for bip in (BIP.INSTANCE_ELEVATION_PARAM, BIP.INSTANCE_FREE_HOST_OFFSET_PARAM):
        try:
            done = sg.set_param(inst, bip, offset)
        except Exception:
            done = False
        if done:
            break
    if not done:
        p = inst.LookupParameter("Height Offset From Level")
        if p is not None and not p.IsReadOnly:
            p.Set(offset)
            done = True
    return inst, done


# ---------------------------------------------------------------------------
# Columns down to the footings, slabs joined to beams
# ---------------------------------------------------------------------------
def extend_columns(doc, tops_mm, ground):
    """Columns based on `ground` start at their footing top instead:
    tops_mm = {"C001": footing top height in mm}. Call inside a transaction.
    Returns (number changed, problems)."""
    changed, problems = 0, []
    for el in sg.find_tagged(doc, DB.BuiltInCategory.OST_StructuralColumns, sg.COL_TAG + ":"):
        parts = sg.get_comment(el).split(":")
        if len(parts) < 4 or parts[2] not in tops_mm:
            continue
        p = el.get_Parameter(BIP.FAMILY_BASE_LEVEL_PARAM)
        if p is None or sg.id_int(p.AsElementId()) != sg.id_int(ground.Id):
            continue                         # upper-storey column
        off = el.get_Parameter(BIP.FAMILY_BASE_LEVEL_OFFSET_PARAM)
        if off is None or off.IsReadOnly:
            problems.append("{}: base offset cannot be changed".format(parts[2]))
            continue
        off.Set(sg.mm_to_ft(tops_mm[parts[2]] - ground.ProjectElevation * FT))
        changed += 1
    return changed, problems


def _boxes_touch(a, b, gap):
    return (a.Min.X - gap <= b.Max.X and b.Min.X - gap <= a.Max.X and
            a.Min.Y - gap <= b.Max.Y and b.Min.Y - gap <= a.Max.Y and
            a.Min.Z - gap <= b.Max.Z and b.Min.Z - gap <= a.Max.Z)


def join_with_beams(doc, floors):
    """Join each slab with the SG beams it overlaps, so Revit shows clean
    slab/beam junctions. Call inside a transaction. Returns joins made."""
    beams = sg.find_tagged(doc, DB.BuiltInCategory.OST_StructuralFraming, sg.BEAM_TAG + ":")
    made = 0
    gap = sg.mm_to_ft(10.0)
    for f in floors:
        fb = f.get_BoundingBox(None)
        if fb is None:
            continue
        for b in beams:
            bb = b.get_BoundingBox(None)
            if bb is None or not _boxes_touch(fb, bb, gap):
                continue
            try:
                if not DB.JoinGeometryUtils.AreElementsJoined(doc, f, b):
                    DB.JoinGeometryUtils.JoinGeometry(doc, f, b)
                    made += 1
            except Exception:
                pass                         # not touching after all
    return made


def _boxes_overlap(a, b, by):
    """True if the boxes share a volume at least `by` deep in every direction
    (touching faces do not count)."""
    return (min(a.Max.X, b.Max.X) - max(a.Min.X, b.Min.X) > by and
            min(a.Max.Y, b.Max.Y) - max(a.Min.Y, b.Min.Y) > by and
            min(a.Max.Z, b.Max.Z) - max(a.Min.Z, b.Min.Z) > by)


def join_walls(doc):
    """Join every wall with the SG columns and beams that pass through it, the
    column / beam cutting the wall (so walls stop at the concrete in plans,
    sections and 3D). Call inside a transaction. Wall lengths, heights and
    location lines are not changed. Returns (joins made, already joined,
    order switched, failed)."""
    members = (sg.find_tagged(doc, DB.BuiltInCategory.OST_StructuralColumns, sg.COL_TAG + ":") +
               sg.find_tagged(doc, DB.BuiltInCategory.OST_StructuralFraming, sg.BEAM_TAG + ":"))
    boxes = []
    for m in members:
        mb = m.get_BoundingBox(None)
        if mb is not None:
            boxes.append((m, mb))
    walls = (DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_Walls)
             .WhereElementIsNotElementType())
    by = sg.mm_to_ft(5.0)
    made = already = switched = failed = 0
    J = DB.JoinGeometryUtils
    for w in walls:
        wb = w.get_BoundingBox(None)
        if wb is None:
            continue
        for m, mb in boxes:
            if not _boxes_overlap(wb, mb, by):
                continue
            try:
                if J.AreElementsJoined(doc, w, m):
                    already += 1
                else:
                    J.JoinGeometry(doc, w, m)
                    made += 1
                if J.IsCuttingElementInJoin(doc, w, m):      # wall cuts concrete: turn round
                    J.SwitchJoinOrder(doc, w, m)
                    switched += 1
            except Exception:
                failed += 1                  # boxes overlap but the solids do not meet
    return made, already, switched, failed


# ---------------------------------------------------------------------------
# Design results on the elements: text parameters "SG Rebar" and "SG Design"
# ---------------------------------------------------------------------------
REBAR_PARAM = "SG Rebar"      # e.g. Bot 3-16 | Top 2-12 thru +1-16 start | 2L-8 @ 125/175/125
STATUS_PARAM = "SG Design"    # e.g. OK 0.78  /  CHECK ...  /  FAIL ...


def _bound_names(doc):
    names = set()
    it = doc.ParameterBindings.ForwardIterator()
    while it.MoveNext():
        try:
            names.add(it.Key.Name)
        except Exception:
            pass
    return names


def ensure_text_params(doc, names, bics, numbers=()):
    """Add shared text instance parameters (group "StructGen", file in the
    temp folder) to the given categories, if the project does not have them.
    Call inside a transaction. The user's own shared parameter file setting
    is put back afterwards. Returns a list of problems (empty = fine)."""
    import os
    import tempfile
    missing = [n for n in names if n not in _bound_names(doc)]
    if not missing:
        return []
    app = doc.Application
    problems = []
    old = app.SharedParametersFilename
    path = os.path.join(tempfile.gettempdir(), "StructGen_shared_parameters.txt")
    try:
        if not os.path.exists(path):
            open(path, "w").close()
        app.SharedParametersFilename = path
        spf = app.OpenSharedParameterFile()
        grp = spf.Groups.get_Item("StructGen") or spf.Groups.Create("StructGen")
        cats = app.Create.NewCategorySet()
        for bic in bics:
            cats.Insert(doc.Settings.Categories.get_Item(bic))
        for n in missing:
            d = grp.Definitions.get_Item(n)
            if d is None:
                try:                                   # names in `numbers` hold plain numbers
                    spec = DB.SpecTypeId.Number if n in numbers else DB.SpecTypeId.String.Text
                    opt = DB.ExternalDefinitionCreationOptions(n, spec)
                except Exception:                      # Revit 2021 and older
                    old_type = DB.ParameterType.Number if n in numbers else DB.ParameterType.Text
                    opt = DB.ExternalDefinitionCreationOptions(n, old_type)
                d = grp.Definitions.Create(opt)
            binding = app.Create.NewInstanceBinding(cats)
            try:
                ok = doc.ParameterBindings.Insert(d, binding, DB.GroupTypeId.Data)
            except Exception:                          # before GroupTypeId
                ok = doc.ParameterBindings.Insert(d, binding, DB.BuiltInParameterGroup.PG_DATA)
            if not ok:
                problems.append("Revit did not add the parameter '{}'".format(n))
    except Exception as ex:
        problems.append("Could not add the parameters {}: {}".format(", ".join(missing), ex))
    finally:
        try:
            if old:
                app.SharedParametersFilename = old
        except Exception:
            pass
    return problems


def set_text(el, name, value):
    p = el.LookupParameter(name)
    if p is None or p.IsReadOnly:
        return False
    p.Set(value)
    return True
