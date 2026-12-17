# -*- coding: utf-8 -*-
"""StructGen: place beams along walls between consecutive StructGen columns.

Used by two buttons:
  Place Beams        -> every level the columns reach (each upper level)
  Place Plinth Beams -> the level the columns start from (Level 1)
Each button deletes and replaces only its own beams, so running one never
removes the other's. Beams are tagged SG:BEAM:B001:L2:C001-C002 (Mark B001-L2).

IronPython 2.7: no f-strings.
"""
from pyrevit import revit, DB, forms, script

import sg_common as sg
import sg_geometry as geo


def _level_code_of(beam):
    parts = sg.get_comment(beam).split(":")       # SG BEAM B001 L2 C001-C002
    return parts[3] if len(parts) > 3 else ""


def place_beams(plinth=False):
    doc = revit.doc
    output = script.get_output()
    output.print_md("# StructGen: {}".format("Place Plinth Beams" if plinth else "Place Beams"))
    levels = sg.get_levels(doc)

    # ------------------------------------------------------------ 1 columns
    cols = sg.find_tagged(doc, DB.BuiltInCategory.OST_StructuralColumns, sg.COL_TAG)
    if not cols:
        forms.alert("No StructGen columns found. Run 'Place Columns' first.",
                    title="StructGen", exitscript=True)

    positions = {}       # "C001" -> (x, y) in feet
    top_level_ids = set()
    base_level_ids = set()
    grid_mode = False    # columns on grid crossings (SG:COL:C001:L1:B-2)
    for c in cols:
        parts = sg.get_comment(c).split(":")    # SG, COL, C001, L1 (, B-2)
        if len(parts) < 3:
            continue
        if len(parts) >= 5:
            grid_mode = True
        loc = c.Location
        if isinstance(loc, DB.LocationPoint) and parts[2] not in positions:
            positions[parts[2]] = (loc.Point.X, loc.Point.Y)
        p = c.get_Parameter(DB.BuiltInParameter.FAMILY_TOP_LEVEL_PARAM)
        if p is not None:
            top_level_ids.add(sg.id_int(p.AsElementId()))
        p = c.get_Parameter(DB.BuiltInParameter.FAMILY_BASE_LEVEL_PARAM)
        if p is not None:
            base_level_ids.add(sg.id_int(p.AsElementId()))

    if plinth:
        beam_levels = [l for l in levels if sg.id_int(l.Id) in base_level_ids
                       and sg.id_int(l.Id) not in top_level_ids][:1]
        if not beam_levels:
            forms.alert("Could not find the level the columns start from.",
                        title="StructGen", exitscript=True)
    else:
        beam_levels = [l for l in levels if sg.id_int(l.Id) in top_level_ids]
        if not beam_levels:
            forms.alert("Could not find the top levels of the columns.",
                        title="StructGen", exitscript=True)

    # ------------------------------------------------------------ 2 walls
    walls, skipped = sg.collect_walls(doc)
    plan_level = sg.pick_plan_level(walls, levels)
    if plan_level is None:
        forms.alert("No straight basic walls found.", title="StructGen", exitscript=True)
    plan_walls = [w for w in walls if w["level"] is not None
                  and sg.id_int(w["level"].Id) == sg.id_int(plan_level.Id)]
    segs = [geo.Seg(w["start"], w["end"], keys=[w["id"]], thickness=w["thickness"])
            for w in plan_walls if w["length"] >= sg.mm_to_ft(sg.MIN_WALL_LEN_MM)]
    merged = geo.merge_collinear(segs, sg.mm_to_ft(sg.MERGE_OFFSET_MM))

    if grid_mode:
        output.print_md("**Grid mode:** beams run along grid lines between "
                        "neighbouring columns, where a wall is under at least "
                        "half of the span.")
        spans = geo.grid_beam_spans(sg.collect_grids(doc), positions, segs,
                                    sg.mm_to_ft(sg.JOIN_TOL_MM),
                                    sg.mm_to_ft(sg.GRID_WALL_TOL_MM))
    else:
        spans = geo.compute_beam_spans(merged, positions, sg.mm_to_ft(sg.JOIN_TOL_MM))
    if not spans:
        forms.alert("No beam spans found: no two columns sit on the same wall.",
                    title="StructGen", exitscript=True)

    rows = []
    for k, (a, b) in enumerate(spans):
        length_mm = sg.ft_to_mm(geo.dist(positions[a], positions[b]))
        rows.append(["B{:03d}".format(k + 1), a, b, "{:.0f}".format(length_mm)])
    output.print_table(rows, title="Beam spans per level ({})".format(len(spans)),
                       columns=["ID", "From", "To", "Length (mm)"])
    used = set()
    for a, b in spans:
        used.add(a)
        used.add(b)
    lonely = sorted(n for n in positions if n not in used)
    if lonely:
        output.print_md("- **Check:** no beam reaches columns {}".format(", ".join(lonely)))

    # ------------------------------------------------------------ 3 type
    if plinth:
        text = forms.ask_for_string(
            default="{} x {}".format(sg.PLINTH_BEAM_B_MM, sg.PLINTH_BEAM_H_MM),
            prompt="Plinth beam size, b x h (mm):", title="StructGen")
        if text is None:
            script.exit()
        size = geo.parse_size(text)
        if size is None:
            forms.alert("'{}' is not a size like 230 x 450.".format(text),
                        title="StructGen", exitscript=True)
        b_mm, h_mm = size
        type_name = "{:.0f} x {:.0f}mm".format(b_mm, h_mm)
    else:
        b_mm, h_mm, type_name = sg.BEAM_B_MM, sg.BEAM_H_MM, sg.BEAM_TYPE_NAME
    beam_type = sg.get_or_create_type(
        doc, DB.BuiltInCategory.OST_StructuralFraming, type_name, b_mm, h_mm,
        "Structural Framing (beam)", sg.BEAM_FAMILY_HINT)

    # ------------------------------------------------------------ 4 confirm
    codes = set(sg.level_code(levels, l) for l in beam_levels)
    old = [b for b in sg.find_tagged(doc, DB.BuiltInCategory.OST_StructuralFraming, sg.BEAM_TAG)
           if _level_code_of(b) in codes]
    what = "plinth beams" if plinth else "beams"
    msg = "Place {} {} ({} spans x {} level(s): {})\nusing type '{}'?".format(
        len(spans) * len(beam_levels), what, len(spans), len(beam_levels),
        ", ".join(l.Name for l in beam_levels), sg.el_name(beam_type))
    if old:
        msg += ("\n\n{} {} from an earlier StructGen run on {} will be deleted "
                "first.".format(len(old), what, ", ".join(sorted(codes))))
    if not forms.alert(msg, title="StructGen", yes=True, no=True):
        script.exit()

    # ------------------------------------------------------------ 5 place
    created = 0
    failed = []
    min_len = doc.Application.ShortCurveTolerance
    with revit.Transaction("StructGen: Place {}".format("Plinth Beams" if plinth else "Beams")):
        for el in old:
            doc.Delete(el.Id)
        if not beam_type.IsActive:
            beam_type.Activate()
            doc.Regenerate()
        for lvl in beam_levels:
            z = lvl.ProjectElevation
            code = sg.level_code(levels, lvl)
            for k, (a, b) in enumerate(spans):
                name = "B{:03d}".format(k + 1)
                pa = positions[a]
                pb = positions[b]
                p0 = DB.XYZ(pa[0], pa[1], z)
                p1 = DB.XYZ(pb[0], pb[1], z)
                if p0.DistanceTo(p1) <= min_len:
                    continue
                try:
                    line = DB.Line.CreateBound(p0, p1)
                    inst = doc.Create.NewFamilyInstance(
                        line, beam_type, lvl, DB.Structure.StructuralType.Beam)
                    sg.set_tag(inst,
                               "{}:{}:{}:{}-{}".format(sg.BEAM_TAG, name, code, a, b),
                               "{}-{}".format(name, code))
                    created += 1
                except Exception as ex:
                    failed.append("{} on {}: {}".format(name, lvl.Name, ex))

    # ------------------------------------------------------------ 6 report
    output.print_md("## Done")
    output.print_md("- Deleted old: {}\n- Placed: **{}** {}\n- Failed: {}".format(
        len(old), created, what, len(failed)))
    for f in failed:
        output.print_md("- **Failed:** {}".format(f))
    output.print_md("Each beam has **Comments** like `SG:BEAM:B001:{0}:C001-C002` "
                    "and **Mark** like `B001-{0}`.".format(sorted(codes)[0]))
    if plinth:
        output.print_md("Next: **Export STAAD** puts the ground-floor walls on these "
                        "plinth beams as loads.")
