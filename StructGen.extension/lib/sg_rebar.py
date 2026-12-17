# -*- coding: utf-8 -*-
"""
sg_rebar.py - StructGen: put the bar sets of lib/sg_bbs.py into Revit as
real Rebar (Revit Structure).

Each bar set (one geometry of a schedule row) becomes one Revit Rebar:
    Rebar.CreateFromCurves(doc, style, bar type, hooks, host, normal,
                           curves of the first bar, ...)
    then a fixed-number layout spread along the normal.
Comments = SG:REBAR:<mark>, Schedule Mark = <mark> (the same mark as the
Excel bar schedule). Bar types "SG 12 mm" and the hook "SG 135 deg 10d" are
made when the project has none of that size.

IronPython 2.7: no f-strings.
"""
import math

from pyrevit import DB

import sg_common as sg

try:
    from System.Collections.Generic import List
except Exception:                            # outside Revit (tests)
    List = None

FT = sg.MM_PER_FT
BIP = DB.BuiltInParameter
ST = DB.Structure
TAG = "SG:REBAR"
VIEW_3D = "SG Rebar 3D"
SCHEDULE = "SG Rebar Schedule"


def xyz(p):
    return DB.XYZ(p[0] / FT, p[1] / FT, p[2] / FT)


# ---------------------------------------------------------------------------
# Bar types and hooks
# ---------------------------------------------------------------------------
def bar_diameter_mm(t):
    for attr in ("BarNominalDiameter", "BarDiameter", "BarModelDiameter"):
        try:
            return getattr(t, attr) * FT
        except Exception:
            pass
    p = t.get_Parameter(BIP.REBAR_BAR_DIAMETER)
    return p.AsDouble() * FT if p else None


def bar_types(doc, dias, problems):
    """{dia: RebarBarType}, using the project's types where the size exists."""
    have = {}
    for t in DB.FilteredElementCollector(doc).OfClass(ST.RebarBarType):
        d = bar_diameter_mm(t)
        if d:
            have.setdefault(int(round(d)), t)
    out = {}
    for dia in sorted(set([int(round(d)) for d in dias])):
        if dia in have:
            out[dia] = have[dia]
            continue
        try:
            t = ST.RebarBarType.Create(doc)
            d = dia / FT
            for attr in ("BarModelDiameter", "BarNominalDiameter", "BarDiameter"):
                try:
                    setattr(t, attr, d)
                except Exception:
                    pass
            for attr in ("StandardBendDiameter", "StandardHookBendDiameter",
                         "StirrupTieBendDiameter"):
                try:
                    setattr(t, attr, 4.0 * d)       # bend radius 2d (IS 2502 for HYSD)
                except Exception:
                    pass
            try:
                t.DeformationType = ST.RebarDeformationType.Deformed
            except Exception:
                pass
            try:
                t.Name = "SG %d mm" % dia
            except Exception:
                pass
            out[dia] = t
        except Exception as ex:
            problems.append("Could not make a {} mm bar type: {}".format(dia, ex))
    return out


def hook_135(doc, types, problems):
    """A 135 degree stirrup/tie hook (10d extension), allowed on all bar types."""
    hook = None
    for h in DB.FilteredElementCollector(doc).OfClass(ST.RebarHookType):
        try:
            if abs(h.HookAngle - math.radians(135.0)) < 0.02 and \
                    h.Style == ST.RebarStyle.StirrupTie:
                hook = h
                break
        except Exception:
            pass
    if hook is None:
        try:
            hook = ST.RebarHookType.Create(doc, math.radians(135.0), 10.0)
            hook.Style = ST.RebarStyle.StirrupTie
            try:
                hook.Name = "SG 135 deg 10d"
            except Exception:
                pass
        except Exception as ex:
            problems.append("Could not make a 135 deg hook type: {}".format(ex))
            return None
    for t in types.values():
        try:
            t.SetHookPermission(hook.Id, True)
        except Exception:
            pass
    return hook


# ---------------------------------------------------------------------------
# Hosts
# ---------------------------------------------------------------------------
def footing_boxes(doc):
    """{column id: (top z mm, thickness mm)} of the SG footings in the model."""
    out = {}
    for el in sg.find_tagged(doc, DB.BuiltInCategory.OST_StructuralFoundation, "SG:FTG:"):
        parts = sg.get_comment(el).split(":")
        bb = el.get_BoundingBox(None)
        if len(parts) >= 4 and bb is not None:
            out[parts[3]] = (bb.Max.Z * FT, (bb.Max.Z - bb.Min.Z) * FT)
    return out



def host_finder(doc):
    """Returns find(host) for the host descriptions of sg_bbs geometry."""
    floors = []
    for f in DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_Floors) \
            .WhereElementIsNotElementType():
        c = sg.get_comment(f)
        if c.startswith("SG:SLAB"):
            bb = f.get_BoundingBox(None)
            if bb is not None:
                floors.append((f, bb))
    ftgs = {}
    for el in sg.find_tagged(doc, DB.BuiltInCategory.OST_StructuralFoundation, "SG:FTG:"):
        parts = sg.get_comment(el).split(":")
        if len(parts) >= 4:
            ftgs[parts[3]] = el

    def find(host):
        kind, ref = host[0], host[1]
        if kind in ("beam", "column"):
            if ref is None:
                return None
            return doc.GetElement(sg.make_id(ref))
        if kind == "footing":
            return ftgs.get(ref)
        if kind == "slab":
            x, y, z = ref[0] / FT, ref[1] / FT, ref[2] / FT
            best = None
            for f, bb in floors:
                if bb.Min.X - 0.01 <= x <= bb.Max.X + 0.01 and \
                        bb.Min.Y - 0.01 <= y <= bb.Max.Y + 0.01 and abs(bb.Max.Z - z) < 0.2:
                    area = (bb.Max.X - bb.Min.X) * (bb.Max.Y - bb.Min.Y)
                    if best is None or area < best[0]:
                        best = (area, f)
            return best[1] if best else None
        return None
    return find


def make_valid_host(el):
    """Rebar needs a structural concrete host; switch SG slabs to structural."""
    try:
        if ST.RebarHostData.IsValidHost(el):
            return True
    except Exception:
        return True                                   # cannot ask: try anyway
    p = el.get_Parameter(BIP.FLOOR_PARAM_IS_STRUCTURAL)
    if p is not None and not p.IsReadOnly:
        p.Set(1)
        try:
            return ST.RebarHostData.IsValidHost(el)
        except Exception:
            return True
    return False


# ---------------------------------------------------------------------------
# Rebar
# ---------------------------------------------------------------------------
def delete_old(doc):
    old = [r.Id for r in DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_Rebar)
           .WhereElementIsNotElementType() if sg.get_comment(r).startswith(TAG)]
    for i in old:
        try:
            doc.Delete(i)
        except Exception:
            pass
    return len(old)


# ---------------------------------------------------------------------------
# Hooks of closed stirrups / ties must point into the core
# ---------------------------------------------------------------------------
def _plane_2d(points, normal):
    """Points of a flat ring in 2D, seen from the side the normal points to."""
    ax = max(range(3), key=lambda i: abs(normal[i]))
    k0, k1 = [i for i in range(3) if i != ax]
    cyclic = (k0, k1, ax) in ((0, 1, 2), (1, 2, 0), (2, 0, 1))
    flip = (1.0 if cyclic else -1.0) * (1.0 if normal[ax] > 0 else -1.0)
    return [(p[k0] * flip, p[k1]) for p in points]


def inside_on_right(points, normal):
    """True if the ring runs clockwise when looked at with the normal towards
    you, i.e. its inside is on the right of the bar (RebarHookOrientation)."""
    pts = _plane_2d(points, normal)
    area = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        area += x1 * y2 - x2 * y1
    return area < 0.0


def _point_in(p, ring, normal):
    pts = _plane_2d(ring, normal)
    x, y = _plane_2d([p], normal)[0]
    inside = False
    for i in range(len(pts)):
        (x1, y1), (x2, y2) = pts[i], pts[(i + 1) % len(pts)]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _centerline(rb):
    for args in ((False, False, True, ST.MultiplanarOption.IncludeOnlyPlanarCurves, 0),
                 (False, False, True, ST.MultiplanarOption.IncludeOnlyPlanarCurves)):
        try:
            return list(rb.GetCenterlineCurves(*args))
        except Exception:
            pass
    return None


def hooks_inside(rb, ring, normal):
    """True/False: are both hook tips inside the ring? None if Revit cannot say."""
    curves = _centerline(rb)
    if not curves or len(curves) < 3:
        return None
    tips = [curves[0].GetEndPoint(0), curves[-1].GetEndPoint(1)]
    return all([_point_in([t.X * FT, t.Y * FT, t.Z * FT], ring, normal) for t in tips])


def _is_ring(g):
    c = g["curves"]
    return g["style"] == "stirrup" and len(c) >= 4 and c[-1][1] == c[0][0]


def create_set(doc, g, mark, btype, hook, host, report=None):
    """One Revit Rebar for one bar set. Returns the Rebar. Closed stirrups and
    ties get their 135 deg hooks on the inside; this is checked on the bar
    Revit made and flipped if Revit put them outside."""
    ring = [p for p, q in g["curves"]] if _is_ring(g) else None
    orient = ST.RebarHookOrientation.Right
    if ring and not inside_on_right(ring, g["normal"]):
        orient = ST.RebarHookOrientation.Left
    rb = _make(doc, g, btype, hook, host, orient)
    if ring:
        ok = hooks_inside(rb, ring, g["normal"])
        if ok is False:
            other = (ST.RebarHookOrientation.Left if orient == ST.RebarHookOrientation.Right
                     else ST.RebarHookOrientation.Right)
            doc.Delete(rb.Id)
            rb = _make(doc, g, btype, hook, host, other)
            ok = hooks_inside(rb, ring, g["normal"])
            if report is not None:
                report["flipped"] = report.get("flipped", 0) + 1
        if report is not None:
            key = {True: "inside", False: "outside", None: "unchecked"}[ok]
            report[key] = report.get(key, 0) + 1
    sg.set_param(rb, BIP.ALL_MODEL_INSTANCE_COMMENTS, "%s:%s" % (TAG, mark))
    p = rb.LookupParameter("Schedule Mark")
    if p is not None and not p.IsReadOnly:
        p.Set(mark)
    return rb


def _make(doc, g, btype, hook, host, orient):
    curves = List[DB.Curve]()
    for p, q in g["curves"]:
        curves.Add(DB.Line.CreateBound(xyz(p), xyz(q)))
    n = g["normal"]
    normal = DB.XYZ(n[0], n[1], n[2])
    stirrup = g["style"] == "stirrup"
    style = ST.RebarStyle.StirrupTie if stirrup else ST.RebarStyle.Standard
    h = hook if stirrup else None
    rb = ST.Rebar.CreateFromCurves(doc, style, btype, h, h, host, normal, curves,
                                   orient, orient, True, True)
    if g["count"] > 1:
        rb.GetShapeDrivenAccessor().SetLayoutAsFixedNumber(
            g["count"], g["spread"] / FT, True, True, True)
    return rb


def place_all(doc, groups, problems, hooks=None):
    """Create every bar set. Returns (sets made, bars made, list of Rebar,
    failures [(mark, reason)]). hooks (dict) gets the stirrup hook check:
    inside / outside / unchecked / flipped counts."""
    dias = [r["dia"] for _, rows in groups for r in rows]
    types = bar_types(doc, dias, problems)
    hook = hook_135(doc, types, problems)
    find = host_finder(doc)
    checked = {}
    made, bars, rebars, fails = 0, 0, [], []
    unfilled = []
    for _, rows in groups:
        for r in rows:
            btype = types.get(int(round(r["dia"])))
            if btype is None:
                fails.append((r["mark"], "no {:.0f} mm bar type".format(float(r["dia"]))))
                continue
            for g in r["geoms"]:
                host = find(g["host"])
                if host is None:
                    fails.append((r["mark"], "host {} not found".format(g["host"][0])))
                    continue
                key = sg.id_int(host.Id)
                if key not in checked:
                    checked[key] = make_valid_host(host)
                if not checked[key]:
                    fails.append((r["mark"], "{} is not a valid rebar host (needs a concrete "
                                  "structural material)".format(g["host"][0])))
                    continue
                if g["style"] == "stirrup" and hook is None:
                    fails.append((r["mark"], "no 135 deg hook type"))
                    continue
                try:
                    rb = create_set(doc, g, r["mark"], btype, hook, host, hooks)
                    rebars.append(rb)
                    made += 1
                    bars += g["count"]
                    if not set_schedule_values(rb, r, g):
                        unfilled.append(r["mark"])
                except Exception as ex:
                    fails.append((r["mark"], str(ex).split("\n")[0][:120]))
    if unfilled:
        problems.append("The SG schedule values could not be written on {} rebar sets, so some "
                        "columns of the Revit schedules are empty. Run Place Rebar once "
                        "more.".format(len(unfilled)))
    return made, bars, rebars, fails


# ---------------------------------------------------------------------------
# A 3D view that shows the bars, and a Revit rebar schedule
# ---------------------------------------------------------------------------
def rebar_view(doc, rebars):
    view = None
    for v in DB.FilteredElementCollector(doc).OfClass(DB.View3D):
        if not v.IsTemplate and v.Name == VIEW_3D:
            view = v
    if view is None:
        vft = [t for t in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType)
               if t.ViewFamily == DB.ViewFamily.ThreeDimensional]
        if not vft:
            return None
        view = DB.View3D.CreateIsometric(doc, vft[0].Id)
        try:
            view.Name = VIEW_3D
        except Exception:
            pass
    try:
        view.DetailLevel = DB.ViewDetailLevel.Fine
    except Exception:
        pass
    for rb in rebars:
        try:
            rb.SetUnobscuredInView(view, True)
        except Exception:
            pass
        try:
            rb.SetSolidInView(view, True)
        except Exception:
            pass
    return view


# Values of the Excel bar schedule on every rebar set, so the Revit schedules
# show the same numbers (Revit's own Bar Length differs slightly from IS 2502).
TEXT_PARAMS = ["SG Group", "SG Member", "SG Description", "SG Shape"]
NUM_PARAMS = ["SG Cut Length mm", "SG Length m", "SG Weight kg"]
SUMMARY = "SG Rebar Summary"


def ensure_params(doc):
    """Add the SG schedule parameters to rebar. Call inside its OWN transaction,
    before the one that places the bars. Returns problems (empty = fine)."""
    import sg_frame
    return sg_frame.ensure_text_params(doc, TEXT_PARAMS + NUM_PARAMS,
                                       [DB.BuiltInCategory.OST_Rebar], NUM_PARAMS)


def shape_text(r):
    parts = ["%s (%s)" % (r["shape"], r.get("code", "")), "A %d" % r["A"]]
    if r.get("B"):
        parts.append("B %d" % r["B"])
    if r.get("C"):
        parts.append("C %d" % r["C"])
    return " ".join(parts)


def set_schedule_values(rb, r, g):
    """Write one bar set's share of schedule row r. True if every value went in."""
    share = float(g["count"]) / float(r["n"]) if r.get("n") else 0.0
    values = [("SG Group", r.get("group", "")), ("SG Member", r["member"]),
              ("SG Description", r["what"]), ("SG Shape", shape_text(r)),
              ("SG Cut Length mm", float(r["cut"])),
              ("SG Length m", float(r["total_m"]) * share),
              ("SG Weight kg", float(r["kg"]) * share)]
    ok = True
    for name, v in values:
        try:
            p = rb.LookupParameter(name)
            if p is None or p.IsReadOnly:
                ok = False
            else:
                p.Set(v)
        except Exception:
            ok = False
    return ok


def _make_schedule(doc, name, columns, sort_by, totals):
    """columns = [(field name, heading or None, hidden)]; sort_by = [(field name,
    header+footer)]; totals = field names added up. One row per sort value
    (not itemised), grand total at the end. Returns (schedule, missing fields)."""
    for v in DB.FilteredElementCollector(doc).OfClass(DB.ViewSchedule):
        if v.Name == name:
            try:
                doc.Delete(v.Id)
            except Exception:
                pass
    sched = DB.ViewSchedule.CreateSchedule(doc, DB.ElementId(DB.BuiltInCategory.OST_Rebar))
    try:
        sched.Name = name
    except Exception:
        pass
    d = sched.Definition
    fields = {}
    for f in d.GetSchedulableFields():
        try:
            fields.setdefault(f.GetName(doc), f)
        except Exception:
            pass
    added, missing = {}, []
    for fname, heading, hidden in columns:
        if fname not in fields:
            missing.append(fname)
            continue
        try:
            fld = d.AddField(fields[fname])
            added[fname] = fld
        except Exception:
            missing.append(fname)
            continue
        try:
            if heading:
                fld.ColumnHeading = heading
        except Exception:
            pass
        if fname in totals:
            try:
                fld.DisplayType = DB.ScheduleFieldDisplayType.Totals
            except Exception:
                pass
    for fname, band in sort_by:
        if fname not in added:
            continue
        try:
            sgf = DB.ScheduleSortGroupField(added[fname].FieldId)
            if band:
                try:
                    sgf.ShowHeader = True
                    sgf.ShowFooter = True
                except Exception:
                    pass
            d.AddSortGroupField(sgf)
        except Exception:
            pass
    try:
        if "Comments" in added:                       # only StructGen rebar
            d.AddFilter(DB.ScheduleFilter(added["Comments"].FieldId,
                                          DB.ScheduleFilterType.BeginsWith, TAG))
    except Exception:
        pass
    for fname, heading, hidden in columns:
        if hidden and fname in added:
            try:
                added[fname].IsHidden = True
            except Exception:
                pass
    for prop, value in (("IsItemized", False), ("ShowGrandTotal", True),
                        ("ShowGrandTotalTitle", True)):
        try:
            setattr(d, prop, value)
        except Exception:
            pass
    return sched, missing


def rebar_schedule(doc):
    """'SG Rebar Schedule': one row per bar mark, grouped by member type, with
    totals. Returns (schedule, missing field names)."""
    return _make_schedule(doc, SCHEDULE, [
        ("SG Group", "Member type", True), ("Schedule Mark", "Bar mark", False),
        ("SG Member", "Member", False), ("SG Description", "Description", False),
        ("Bar Diameter", "Dia", False), ("SG Shape", "Shape and sizes (mm)", False),
        ("SG Cut Length mm", "Cutting length (mm)", False), ("Quantity", "No. of bars", False),
        ("SG Length m", "Total length (m)", False), ("SG Weight kg", "Weight (kg)", False),
        ("Comments", None, True)],
        [("SG Group", True), ("Schedule Mark", False)],
        ("Quantity", "SG Length m", "SG Weight kg"))


def rebar_summary(doc):
    """'SG Rebar Summary': bars, length and weight for each diameter."""
    return _make_schedule(doc, SUMMARY, [
        ("Bar Diameter", "Dia", False), ("Quantity", "No. of bars", False),
        ("SG Length m", "Total length (m)", False), ("SG Weight kg", "Weight (kg)", False),
        ("Comments", None, True)],
        [("Bar Diameter", False)], ("Quantity", "SG Length m", "SG Weight kg"))
