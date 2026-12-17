# -*- coding: utf-8 -*-
"""StructGen shared Revit helpers.

Written for pyRevit's default IronPython 2.7 engine, so: no f-strings,
use "{}".format(...) instead.

Revit stores every length in FEET inside the API. We think in mm, so we
convert at the edges with mm_to_ft() and ft_to_mm().
"""
from pyrevit import revit, DB, forms, script

# ------------------------------------------------------------ settings (mm)
MM_PER_FT = 304.8

DEFAULT_MAX_SPAN_MM = 4500   # extra column if columns are farther apart
COLUMN_TYPE_NAME = "230 x 300mm"   # inner columns (default)
COLUMN_B_MM = 230
COLUMN_H_MM = 300
OUTER_COLUMN_B_MM = 230            # outer (perimeter) columns (default)
OUTER_COLUMN_H_MM = 450
PERIMETER_PROBE_MM = 600           # how far we step out to test "outside"
BEAM_TYPE_NAME = "230 x 450mm"
BEAM_B_MM = 230
BEAM_H_MM = 450
PLINTH_BEAM_B_MM = 230             # Place Plinth Beams default (asked each run)
PLINTH_BEAM_H_MM = 450

JOIN_TOL_MM = 300       # wall ends this close count as joined; columns this
                        # close are merged into one
MERGE_OFFSET_MM = 50    # parallel walls this close are treated as one line
OPENING_CLEAR_MM = 150  # column centre stays this far past a door/window edge
MIN_GAP_MM = 300        # a moved column must stay this far from its neighbours
ALIGN_COLUMNS_TO_WALLS = True   # 300 side along the wall, 230 across it
COLUMN_EXTRA_ROTATION_DEG = 0   # set 90 if your column family has b and h swapped
GRID_WALL_TOL_MM = 450  # grid mode: a grid crossing this close to a wall gets a column
MIN_WALL_LEN_MM = 600   # walls shorter than this (stubs, stray bits) are ignored

COL_TAG = "SG:COL"      # Comments = SG:COL:C001:L1
BEAM_TAG = "SG:BEAM"    # Comments = SG:BEAM:B001:L2:C001-C002

COLUMN_FAMILY_HINT = ("Structural Columns > Concrete > "
                      "Concrete-Rectangular-Column.rfa")
BEAM_FAMILY_HINT = ("Structural Framing > Concrete > "
                    "Concrete-Rectangular Beam.rfa")


# ------------------------------------------------------------ small helpers
def mm_to_ft(v):
    return float(v) / MM_PER_FT


def ft_to_mm(v):
    return float(v) * MM_PER_FT


def make_id(n):
    """ElementId from a plain number. Revit 2024+ only has ElementId(Int64),
    so a Python int is ambiguous there (BuiltInParameter / BuiltInCategory /
    Int64): pass an explicit Int64. Older Revit: ElementId(Int32)."""
    try:
        from System import Int64
        return DB.ElementId(Int64(int(n)))
    except Exception:
        return DB.ElementId(int(n))


def id_int(eid):
    """ElementId as a plain int (works in Revit 2023 and 2024+)."""
    v = getattr(eid, "Value", None)   # Revit 2024+
    if v is None:
        v = eid.IntegerValue           # Revit 2023 and older
    return int(v)


def el_name(el):
    """Name of any element or type, safely."""
    if el is None:
        return ""
    try:
        return DB.Element.Name.GetValue(el)
    except Exception:
        pass
    for bip in (DB.BuiltInParameter.SYMBOL_NAME_PARAM,
                DB.BuiltInParameter.ALL_MODEL_TYPE_NAME):
        p = el.get_Parameter(bip)
        if p is not None and p.AsString():
            return p.AsString()
    return ""


def set_param(el, bip, value):
    p = el.get_Parameter(bip)
    if p is None or p.IsReadOnly:
        return False
    p.Set(value)
    return True


def get_comment(el):
    p = el.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
    if p is None:
        return ""
    return p.AsString() or ""


def set_tag(el, comment, mark):
    """Write our ID into Comments and Mark (used later for STAAD mapping)."""
    set_param(el, DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS, comment)
    set_param(el, DB.BuiltInParameter.ALL_MODEL_MARK, mark)


# ------------------------------------------------------------ levels
def get_levels(doc):
    """All levels, lowest first."""
    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level))
    levels.sort(key=lambda l: l.ProjectElevation)
    return levels


def level_code(levels, level):
    """L1 for the lowest level, L2 for the next, and so on."""
    for i, l in enumerate(levels):
        if id_int(l.Id) == id_int(level.Id):
            return "L{}".format(i + 1)
    return "L?"


def pick_plan_level(walls, levels):
    """Lowest level that has walls. Columns are found from its walls."""
    ids = set(id_int(w["level"].Id) for w in walls if w["level"] is not None)
    for l in levels:
        if id_int(l.Id) in ids:
            return l
    return None


# ------------------------------------------------------------ walls
def collect_walls(doc):
    """Straight basic walls as plain dicts. Returns (walls, skipped)."""
    walls = []
    skipped = []
    collector = (DB.FilteredElementCollector(doc)
                 .OfClass(DB.Wall)
                 .WhereElementIsNotElementType())
    for w in collector:
        try:
            kind = w.WallType.Kind
        except Exception:
            kind = None
        if kind != DB.WallKind.Basic:
            skipped.append((id_int(w.Id), "curtain or stacked wall"))
            continue
        loc = w.Location
        if not isinstance(loc, DB.LocationCurve):
            skipped.append((id_int(w.Id), "no location line"))
            continue
        crv = loc.Curve
        if not isinstance(crv, DB.Line):
            skipped.append((id_int(w.Id), "curved wall (not supported yet)"))
            continue
        p0 = crv.GetEndPoint(0)
        p1 = crv.GetEndPoint(1)
        level = doc.GetElement(w.LevelId)
        walls.append({
            "element": w,
            "id": id_int(w.Id),
            "level": level,
            "level_name": el_name(level) if level else "?",
            "start": (p0.X, p0.Y),
            "end": (p1.X, p1.Y),
            "length": crv.Length,
            "thickness": w.Width,
            "type_name": el_name(w.WallType),
        })
    return walls, skipped


# ------------------------------------------------------------ doors/windows
def _width_from(el):
    for bip in (DB.BuiltInParameter.DOOR_WIDTH,
                DB.BuiltInParameter.WINDOW_WIDTH,
                DB.BuiltInParameter.FAMILY_WIDTH_PARAM):
        p = el.get_Parameter(bip)
        if (p is not None and p.StorageType == DB.StorageType.Double
                and p.AsDouble() > 0):
            return p.AsDouble()
    p = el.LookupParameter("Width")
    if (p is not None and p.StorageType == DB.StorageType.Double
            and p.AsDouble() > 0):
        return p.AsDouble()
    return None


def opening_width(inst):
    """Width in feet. Falls back to 900 mm if the family has no width."""
    for el in (inst, inst.Symbol):
        w = _width_from(el)
        if w:
            return w, True
    return mm_to_ft(900), False


def collect_openings(doc):
    out = []
    cats = ((DB.BuiltInCategory.OST_Doors, "Door"),
            (DB.BuiltInCategory.OST_Windows, "Window"))
    for cat, kind in cats:
        collector = (DB.FilteredElementCollector(doc)
                     .OfCategory(cat)
                     .WhereElementIsNotElementType())
        for inst in collector:
            if not isinstance(inst, DB.FamilyInstance):
                continue
            loc = inst.Location
            if not isinstance(loc, DB.LocationPoint):
                continue
            width, known = opening_width(inst)
            host = inst.Host
            level = doc.GetElement(inst.LevelId)
            out.append({
                "id": id_int(inst.Id),
                "kind": kind,
                "xy": (loc.Point.X, loc.Point.Y),
                "width": width,
                "width_known": known,
                "host_id": id_int(host.Id) if host is not None else None,
                "level_name": el_name(level) if level else "?",
                "type_name": el_name(inst.Symbol),
            })
    return out


# ------------------------------------------------------------ rooms
def collect_rooms(doc):
    out = []
    collector = (DB.FilteredElementCollector(doc)
                 .OfCategory(DB.BuiltInCategory.OST_Rooms)
                 .WhereElementIsNotElementType())
    for r in collector:
        p = r.get_Parameter(DB.BuiltInParameter.ROOM_NAME)
        name = p.AsString() if p is not None else ""
        level = r.Level
        out.append({
            "id": id_int(r.Id),
            "name": name or "",
            "number": r.Number or "",
            "level_name": el_name(level) if level else "-",
            "area_m2": r.Area * 0.09290304,   # sq ft -> sq m
            "placed": r.Location is not None and r.Area > 0,
        })
    return out


# ------------------------------------------------------------ family types
def get_symbols(doc, bic):
    return list(DB.FilteredElementCollector(doc)
                .OfCategory(bic)
                .OfClass(DB.FamilySymbol))


def get_or_create_type(doc, bic, type_name, b_mm, h_mm, what, family_hint):
    """Find a type called type_name. If missing, make it by duplicating a
    loaded concrete rectangular type and setting b and h. If that is not
    possible, ask the user to pick a type. Stops with a message if no
    family of this category is loaded at all."""
    symbols = get_symbols(doc, bic)
    for s in symbols:
        if el_name(s) == type_name:
            return s

    if not symbols:
        forms.alert(
            "No {0} family is loaded in this model.\n\n"
            "Load one first:\nInsert tab > Load Family > {1}\n\n"
            "Then run this button again.".format(what, family_hint),
            title="StructGen: missing family", exitscript=True)

    bases = [s for s in symbols
             if s.LookupParameter("b") is not None
             and s.LookupParameter("h") is not None]
    if bases:
        base = bases[0]
        with revit.Transaction("StructGen: create {} type".format(what)):
            new_sym = base.Duplicate(type_name)
            new_sym.LookupParameter("b").Set(mm_to_ft(b_mm))
            new_sym.LookupParameter("h").Set(mm_to_ft(h_mm))
        print("Created new {} type '{}' ({} x {} mm) from '{}'.".format(
            what, type_name, b_mm, h_mm, el_name(base)))
        return new_sym

    by_name = {}
    for s in symbols:
        label = "{} : {}".format(el_name(s.Family), el_name(s))
        by_name[label] = s
    choice = forms.SelectFromList.show(
        sorted(by_name.keys()),
        title="Pick a {} type ('{}' could not be created)".format(
            what, type_name),
        multiselect=False)
    if not choice:
        script.exit()
    return by_name[choice]


# ------------------------------------------------------------ old results
def find_tagged(doc, bic, prefix):
    """Instances whose Comments start with prefix (our earlier output)."""
    out = []
    collector = (DB.FilteredElementCollector(doc)
                 .OfCategory(bic)
                 .WhereElementIsNotElementType())
    for el in collector:
        if get_comment(el).startswith(prefix):
            out.append(el)
    return out


# ------------------------------------------------------------ grids
def collect_grids(doc):
    """Straight grids as (name, Seg). Curved grids are left out."""
    import sg_geometry as geo
    out = []
    for g in DB.FilteredElementCollector(doc).OfClass(DB.Grid):
        crv = g.Curve
        if not isinstance(crv, DB.Line):
            continue
        p0 = crv.GetEndPoint(0)
        p1 = crv.GetEndPoint(1)
        if abs(p0.X - p1.X) + abs(p0.Y - p1.Y) < 1e-6:
            continue
        out.append((g.Name, geo.Seg((p0.X, p0.Y), (p1.X, p1.Y))))
    return out
