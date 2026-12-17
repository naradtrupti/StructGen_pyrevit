# -*- coding: utf-8 -*-
"""Place structural columns at wall corners, T-junctions and crossings,
plus extra columns where the span is longer than your limit (kept out of
door and window openings). One column per storey at every position,
default 230 x 300 mm, each tagged with an ID for STAAD mapping later."""
__title__ = "Place\nColumns"
__author__ = "StructGen"

import math
from pyrevit import revit, DB, forms, script
import sg_common as sg
import sg_geometry as geo

doc = revit.doc
output = script.get_output()
output.print_md("# StructGen: Place Columns")

# ---------------------------------------------------------------- 1 levels
levels = sg.get_levels(doc)
if len(levels) < 2:
    forms.alert("The model needs at least 2 levels (for example Level 1 and "
                "Level 2).", title="StructGen", exitscript=True)

# ---------------------------------------------------------------- 2 walls
walls, skipped = sg.collect_walls(doc)
if not walls:
    forms.alert("No straight basic walls found in this model.",
                title="StructGen", exitscript=True)

plan_level = sg.pick_plan_level(walls, levels)
plan_walls = [w for w in walls if w["level"] is not None
              and sg.id_int(w["level"].Id) == sg.id_int(plan_level.Id)]
storey_levels = [l for l in levels
                 if l.ProjectElevation >= plan_level.ProjectElevation - 1e-6]
if len(storey_levels) < 2:
    forms.alert("There is no level above '{}', so there is nowhere for "
                "columns to go up to.".format(plan_level.Name),
                title="StructGen", exitscript=True)

output.print_md("Column positions are found from the **{}** walls on level "
                "**{}**.".format(len(plan_walls), plan_level.Name))

# ---------------------------------------------------------------- 3 mode
grids = sg.collect_grids(doc)
GRID_MODE = False
if grids:
    pick = forms.CommandSwitchWindow.show(
        ["On grid crossings (uses the {} grids in the model)".format(
            len(grids)),
         "Along walls (corners, T-junctions, extra columns on long spans)"],
        message="Where should the columns go?")
    if not pick:
        script.exit()
    GRID_MODE = pick.startswith("On grid")

# ---------------------------------------------------------------- 4 span limit
span_txt = forms.ask_for_string(
    default=str(sg.DEFAULT_MAX_SPAN_MM),
    prompt=("Maximum distance between columns along a wall (mm):"
            if not GRID_MODE else
            "Warn me about column spans longer than (mm):"),
    title="StructGen: Place Columns")
if span_txt is None:
    script.exit()
try:
    max_span_mm = float(span_txt)
except ValueError:
    forms.alert("'{}' is not a number.".format(span_txt), exitscript=True)
if max_span_mm < 1000:
    forms.alert("Please use a span of at least 1000 mm.", exitscript=True)


def ask_size(label, b, h):
    txt = forms.ask_for_string(
        default="{}x{}".format(b, h),
        prompt="{} column size b x h in mm (b = across the wall, "
               "h = along the wall):".format(label),
        title="StructGen: Place Columns")
    if txt is None:
        script.exit()
    size = geo.parse_size(txt)
    if size is None:
        forms.alert("'{}' is not a size like 230x450.".format(txt),
                    exitscript=True)
    return size


outer_size = ask_size("OUTER (perimeter)", sg.OUTER_COLUMN_B_MM,
                      sg.OUTER_COLUMN_H_MM)
inner_size = ask_size("INNER", sg.COLUMN_B_MM, sg.COLUMN_H_MM)

# ---------------------------------------------------------------- 5 geometry
segs = [geo.Seg(w["start"], w["end"], keys=[w["id"]], thickness=w["thickness"])
        for w in plan_walls if w["length"] >= sg.mm_to_ft(sg.MIN_WALL_LEN_MM)]
short = [w for w in plan_walls
         if w["length"] < sg.mm_to_ft(sg.MIN_WALL_LEN_MM)]
for w in short:
    output.print_md("- Ignored short wall {} ({:.0f} mm long)".format(
        w["id"], sg.ft_to_mm(w["length"])))

warnings = []
if GRID_MODE:
    output.print_md("**Grid mode:** a column goes on every grid crossing "
                    "that sits on a wall (within {} mm).".format(
                        sg.GRID_WALL_TOL_MM))
    nodes, missed = geo.grid_column_points(
        grids, segs, sg.mm_to_ft(sg.GRID_WALL_TOL_MM),
        sg.mm_to_ft(sg.JOIN_TOL_MM))
    for xy in missed:
        warnings.append("Wall corner/junction at ({:.0f}, {:.0f}) mm has no "
                        "grid crossing near it. Add a grid there if it needs "
                        "a column.".format(sg.ft_to_mm(xy[0]),
                                           sg.ft_to_mm(xy[1])))
    beam_pairs = geo.grid_beam_spans(
        grids, dict((n.name, n.xy) for n in nodes), segs,
        sg.mm_to_ft(sg.JOIN_TOL_MM), sg.mm_to_ft(sg.GRID_WALL_TOL_MM))
    refs = dict((n.name, n.grid_ref) for n in nodes)
    pos = dict((n.name, n.xy) for n in nodes)
    for a, b in beam_pairs:
        span = sg.ft_to_mm(geo.dist(pos[a], pos[b]))
        if span > max_span_mm:
            warnings.append("Span {} to {} is {:.0f} mm, more than {:.0f} mm. "
                            "Consider an extra grid.".format(
                                refs[a], refs[b], span, max_span_mm))
else:
    openings = [(o["xy"], o["width"]) for o in sg.collect_openings(doc)]
    nodes, warnings, merged = geo.compute_column_points(
        segs, openings,
        max_span=sg.mm_to_ft(max_span_mm),
        join_tol=sg.mm_to_ft(sg.JOIN_TOL_MM),
        merge_tol=sg.mm_to_ft(sg.MERGE_OFFSET_MM),
        clearance=sg.mm_to_ft(sg.OPENING_CLEAR_MM),
        min_gap=sg.mm_to_ft(sg.MIN_GAP_MM),
        report_scale=sg.MM_PER_FT, report_unit="mm")

if not nodes:
    forms.alert("Could not find any column positions.", exitscript=True)

# ---- turn each column so its 300 side runs along its wall
orient_segs = geo.merge_collinear(segs, sg.mm_to_ft(sg.MERGE_OFFSET_MM))
orient_tol = sg.mm_to_ft(sg.GRID_WALL_TOL_MM if GRID_MODE else sg.JOIN_TOL_MM)
extra = math.radians(sg.COLUMN_EXTRA_ROTATION_DEG)
for n in nodes:
    n.rotation = extra
    if sg.ALIGN_COLUMNS_TO_WALLS:
        a = geo.wall_direction_at(n.xy, orient_segs, orient_tol)
        if a is not None:
            n.rotation = geo.column_rotation(a) + extra

rows = [[n.name, getattr(n, "grid_ref", "") or n.kind,
         "{:.0f}".format(sg.ft_to_mm(n.xy[0])),
         "{:.0f}".format(sg.ft_to_mm(n.xy[1])),
         "{:.0f}".format(math.degrees(n.rotation))] for n in nodes]
output.print_table(rows, title="Column positions ({})".format(len(nodes)),
                   columns=["ID", "Grid / why here", "X (mm)", "Y (mm)",
                            "Turned (deg)"])
for w in warnings:
    output.print_md("- **Check:** {}".format(w))

# ---------------------------------------------------------------- 6 type
# ---- outer or inner? then find/create the two column types
probe = sg.mm_to_ft(sg.PERIMETER_PROBE_MM)
for n in nodes:
    n.outer = geo.is_perimeter(n.xy, orient_segs, probe)


def size_name(size):
    return "{:.0f} x {:.0f}mm".format(size[0], size[1])


types = {}
for key, size in (("outer", outer_size), ("inner", inner_size)):
    types[key] = sg.get_or_create_type(
        doc, DB.BuiltInCategory.OST_StructuralColumns,
        size_name(size), size[0], size[1],
        "Structural Column", sg.COLUMN_FAMILY_HINT)
n_outer = len([n for n in nodes if n.outer])
output.print_md("Outer columns: **{}** ({}), inner columns: **{}** ({}).".format(
    n_outer, sg.el_name(types["outer"]), len(nodes) - n_outer,
    sg.el_name(types["inner"])))
output.print_md("Inner: {}".format(", ".join(
    n.name for n in nodes if not n.outer) or "none"))

# ---------------------------------------------------------------- 7 confirm
old = sg.find_tagged(doc, DB.BuiltInCategory.OST_StructuralColumns,
                     sg.COL_TAG)
n_storeys = len(storey_levels) - 1
msg = "Place {} columns ({} positions x {} storeys)\nusing type '{}'?".format(
    len(nodes) * n_storeys, len(nodes), n_storeys,
    "{} outer / {} inner".format(sg.el_name(types["outer"]),
                                 sg.el_name(types["inner"])))
if old:
    msg += ("\n\n{} columns from an earlier StructGen run will be deleted "
            "first.".format(len(old)))
if not forms.alert(msg, title="StructGen", yes=True, no=True):
    script.exit()

# ---------------------------------------------------------------- 7 place
created = 0
failed = []
with revit.Transaction("StructGen: Place Columns"):
    for el in old:
        doc.Delete(el.Id)

    for t in types.values():
        if not t.IsActive:
            t.Activate()
    doc.Regenerate()

    for i in range(n_storeys):
        base = storey_levels[i]
        top = storey_levels[i + 1]
        code = sg.level_code(levels, base)
        for n in nodes:
            point = DB.XYZ(n.xy[0], n.xy[1], base.ProjectElevation)
            try:
                inst = doc.Create.NewFamilyInstance(
                    point, types["outer" if n.outer else "inner"], base,
                    DB.Structure.StructuralType.Column)
                sg.set_param(inst,
                             DB.BuiltInParameter.FAMILY_BASE_LEVEL_OFFSET_PARAM,
                             0.0)
                sg.set_param(inst, DB.BuiltInParameter.FAMILY_TOP_LEVEL_PARAM,
                             top.Id)
                sg.set_param(inst,
                             DB.BuiltInParameter.FAMILY_TOP_LEVEL_OFFSET_PARAM,
                             0.0)
                if abs(n.rotation) > 1e-6:
                    axis = DB.Line.CreateBound(point,
                                               point + DB.XYZ(0, 0, 1))
                    DB.ElementTransformUtils.RotateElement(
                        doc, inst.Id, axis, n.rotation)
                sg.set_tag(inst,
                           "{}:{}:{}{}".format(sg.COL_TAG, n.name, code,
                                             ":" + n.grid_ref if GRID_MODE
                                             else ""),
                           "{}-{}".format(n.name, code))
                created += 1
            except Exception as ex:
                failed.append("{} on {}: {}".format(n.name, base.Name, ex))

# ---------------------------------------------------------------- 8 report
output.print_md("## Done")
output.print_md("- Deleted old: {}\n- Placed: **{}** columns\n- Failed: {}"
                .format(len(old), created, len(failed)))
for f in failed:
    output.print_md("- **Failed:** {}".format(f))
output.print_md("Each column has **Comments** like `SG:COL:C001:L1` and "
                "**Mark** like `C001-L1`. Next: run **Place Beams**.")
