# -*- coding: utf-8 -*-
"""Make standard structural drawings from the StructGen columns and beams:

  * grids through the column lines (1, 2, 3 ... across, A, B, C ... up)
  * "SG Column Layout - <level>": columns cut and solid black, marked C1, C2 ...
  * "SG Beam Layout - <level>": beam outlines as solid lines, columns solid,
    beams marked B1 (230x450) ...
  * "SG Slab Layout - <level>": slabs from Place Slabs, marked S1 (165 thk),
    beams dashed underneath
  * "SG Footing Layout - <level>": footings from Place Footings, marked
    F1 1550x1750x300, columns solid
  * grid dimensions (chain + overall) on all views
  * everything else in the model hidden (walls, floors, doors, trees ...)

Safe to run again: grids, views, marks and dimensions are rebuilt."""
__title__ = "Layout\nPlans"
__author__ = "StructGen"

import math
from pyrevit import revit, DB, forms, script
import sg_common as sg
import sg_geometry as geo

doc = revit.doc
output = script.get_output()
output.print_md("# StructGen: Layout Plans")

SCALE = 100                  # 1:100
GRID_EXT_MM = 2000           # grid lines run this far past the outer columns
DIM_CHAIN_MM = 1200          # chain dimension line, distance from columns
DIM_TOTAL_MM = 1800          # overall dimension line
CROP_MARGIN_MM = 3500        # crop box margin around the columns
SHOW_WALLS_GREY = False      # True = keep walls as faint grey lines
BEAMS_DASHED = False         # True = beams dashed (hidden below slab)

COL_VIEW = "SG Column Layout - {}"
BEAM_VIEW = "SG Beam Layout - {}"
SLAB_VIEW = "SG Slab Layout - {}"
FTG_VIEW = "SG Footing Layout - {}"
FOOTING_VIEW_DEPTH_MM = 3000  # footing plans look this far below the level


# ================================================================ read model
cols = sg.find_tagged(doc, DB.BuiltInCategory.OST_StructuralColumns,
                      sg.COL_TAG)
beams = sg.find_tagged(doc, DB.BuiltInCategory.OST_StructuralFraming,
                       sg.BEAM_TAG)
if not cols:
    forms.alert("No StructGen columns found. Run Place Columns first.",
                title="StructGen", exitscript=True)

levels = sg.get_levels(doc)
level_by_id = dict((sg.id_int(l.Id), l) for l in levels)


def short_mark(code):
    """C001 -> C1, B012 -> B12"""
    return code[0] + str(int(code[1:]))


positions = {}            # C001 -> (x, y)
col_base = {}             # level id -> list of (C001, (x, y))
for c in cols:
    parts = sg.get_comment(c).split(":")     # SG COL C001 L1
    loc = c.Location
    if len(parts) < 3 or not isinstance(loc, DB.LocationPoint):
        continue
    xy = (loc.Point.X, loc.Point.Y)
    positions.setdefault(parts[2], xy)
    p = c.get_Parameter(DB.BuiltInParameter.FAMILY_BASE_LEVEL_PARAM)
    if p is not None:
        col_base.setdefault(sg.id_int(p.AsElementId()), []).append(
            (parts[2], xy))

beam_at = {}              # level id -> list of (B001, p0, p1)
for b in beams:
    parts = sg.get_comment(b).split(":")     # SG BEAM B001 L2 C001-C002
    loc = b.Location
    if len(parts) < 3 or not isinstance(loc, DB.LocationCurve):
        continue
    crv = loc.Curve
    p0 = crv.GetEndPoint(0)
    p1 = crv.GetEndPoint(1)
    p = b.get_Parameter(DB.BuiltInParameter.INSTANCE_REFERENCE_LEVEL_PARAM)
    if p is not None:
        beam_at.setdefault(sg.id_int(p.AsElementId()), []).append(
            (parts[2], (p0.X, p0.Y), (p1.X, p1.Y), sg.el_name(b.Symbol)))

slab_at = {}              # level id -> list of (S1, (x, y), thickness mm)
for s_el in (sg.find_tagged(doc, DB.BuiltInCategory.OST_Floors, "SG:SLAB") +
             sg.find_tagged(doc, DB.BuiltInCategory.OST_Floors, "SG:GSLAB")):
    parts = sg.get_comment(s_el).split(":")  # SG SLAB S1 L2 (GSLAB G1 = on ground)
    box = s_el.get_BoundingBox(None)
    if len(parts) < 3 or box is None:
        continue
    xy = ((box.Min.X + box.Max.X) / 2.0, (box.Min.Y + box.Max.Y) / 2.0)
    p = s_el.get_Parameter(DB.BuiltInParameter.FLOOR_ATTR_THICKNESS_PARAM)
    t = sg.ft_to_mm(p.AsDouble()) if p is not None else 0.0
    slab_at.setdefault(sg.id_int(s_el.LevelId), []).append((parts[2], xy, t))

ftg_at = {}               # level id -> list of (F1, (x, y), "1550x1750x300")
for f_el in sg.find_tagged(doc, DB.BuiltInCategory.OST_StructuralFoundation,
                           "SG:FTG"):
    parts = sg.get_comment(f_el).split(":")  # SG FTG F1 C001
    loc = f_el.Location
    if len(parts) < 3 or not isinstance(loc, DB.LocationPoint):
        continue
    size = sg.el_name(f_el.Symbol).split(" ")[-1]   # "SG F1 1550x1750x300"
    ftg_at.setdefault(sg.id_int(f_el.LevelId), []).append(
        (parts[2], (loc.Point.X, loc.Point.Y), size))

xs = [xy[0] for xy in positions.values()]
ys = [xy[1] for xy in positions.values()]
tol = sg.mm_to_ft(sg.JOIN_TOL_MM)
grid_x = geo.cluster_values(xs, tol)     # vertical grid lines 1, 2, 3
grid_y = geo.cluster_values(ys, tol)     # horizontal grid lines A, B, C
names_x = [str(i + 1) for i in range(len(grid_x))]
names_y = geo.grid_letters(len(grid_y))
min_x, max_x = min(xs), max(xs)
min_y, max_y = min(ys), max(ys)

col_levels = [l for l in levels if sg.id_int(l.Id) in col_base]
beam_levels = [l for l in levels if sg.id_int(l.Id) in beam_at]
slab_levels = [l for l in levels if sg.id_int(l.Id) in slab_at]
ftg_levels = [l for l in levels if sg.id_int(l.Id) in ftg_at]

output.print_md("Column layouts: {}. Beam layouts: {}. Slab layouts: {}. "
                "Footing layouts: {}.".format(
                    ", ".join(l.Name for l in col_levels) or "none",
                    ", ".join(l.Name for l in beam_levels) or "none",
                    ", ".join(l.Name for l in slab_levels) or "none (run Place Slabs)",
                    ", ".join(l.Name for l in ftg_levels) or "none (run Place Footings)"))
EXTRA = len(slab_levels) + len(ftg_levels)


# ================================================================ grids
def split_existing_grids():
    """Straight grids already in the model, split into those running up
    the plan (sorted left to right) and those running across (sorted
    bottom to top). Sloped grids are left out of the dimensions."""
    across, up, other = [], [], []
    for g in DB.FilteredElementCollector(doc).OfClass(DB.Grid):
        crv = g.Curve
        if not isinstance(crv, DB.Line):
            other.append(g)
            continue
        d = crv.Direction
        mid = crv.Evaluate(0.5, True)
        if abs(d.X) < 0.02:          # runs up the plan -> 1, 2, 3 type
            up.append((mid.X, g))
        elif abs(d.Y) < 0.02:        # runs across -> A, B, C type
            across.append((mid.Y, g))
        else:
            other.append(g)
    up.sort(key=lambda t: t[0])
    across.sort(key=lambda t: t[0])
    return up, across, other


ex_up, ex_across, ex_other = split_existing_grids()
USE_EXISTING = False
if ex_up or ex_across:
    pick = forms.CommandSwitchWindow.show(
        ["Use the existing grids", "Make new grids from the columns"],
        message="This model already has {} grids. Which grids should the "
                "layout plans use?".format(
                    len(ex_up) + len(ex_across) + len(ex_other)))
    if not pick:
        script.exit()
    USE_EXISTING = pick.startswith("Use")

old_grids = []
if USE_EXISTING:
    output.print_md("Using the existing grids: {} up ({}) and {} across "
                    "({}).".format(
                        len(ex_up), ", ".join(g.Name for _, g in ex_up),
                        len(ex_across),
                        ", ".join(g.Name for _, g in ex_across)))
    if ex_other:
        output.print_md("- Sloped or curved grids not dimensioned: {}".format(
            ", ".join(g.Name for g in ex_other)))
    # which columns are not on a grid line?
    gx = [x for x, _ in ex_up]
    gy = [y for y, _ in ex_across]
    off = []
    for code in sorted(positions):
        x, y = positions[code]
        dx = min([abs(x - v) for v in gx]) if gx else 0
        dy = min([abs(y - v) for v in gy]) if gy else 0
        if dx > tol or dy > tol:
            off.append("{} ({:.0f} mm, {:.0f} mm off)".format(
                short_mark(code), sg.ft_to_mm(dx), sg.ft_to_mm(dy)))
    if off:
        output.print_md("- **Columns not on a grid crossing:** {}".format(
            ", ".join(off)))
    msg = "Make {} column layout, {} beam layout and {} slab/footing layout " \
          "views on the existing grids?".format(len(col_levels),
                                                len(beam_levels), EXTRA)
else:
    output.print_md("New grids: **{}** up ({}) and **{}** across ({})."
                    .format(len(grid_x), ", ".join(names_x), len(grid_y),
                            ", ".join(names_y)))
    our_names = set(names_x + names_y)
    old_grids = [g for g in DB.FilteredElementCollector(doc).OfClass(DB.Grid)
                 if g.Name in our_names]
    msg = "Create {} grids, {} column layout, {} beam layout and {} " \
          "slab/footing layout views?".format(
              len(grid_x) + len(grid_y), len(col_levels), len(beam_levels), EXTRA)
    if old_grids:
        msg += ("\n\n{} existing grids with the same names ({}) will be "
                "replaced.".format(len(old_grids), ", ".join(
                    sorted(g.Name for g in old_grids))))
if not forms.alert(msg, title="StructGen", yes=True, no=True):
    script.exit()


# ================================================================ helpers
def find_solid_fill():
    for fp in DB.FilteredElementCollector(doc).OfClass(DB.FillPatternElement):
        try:
            if fp.GetFillPattern().IsSolidFill:
                return fp.Id
        except Exception:
            pass
    return None


def find_dash():
    best = None
    for lp in DB.FilteredElementCollector(doc).OfClass(DB.LinePatternElement):
        n = (lp.Name or "").lower()
        if n == "dash":
            return lp.Id
        if best is None and "dash" in n and "dot" not in n:
            best = lp.Id
    return best


SOLID = find_solid_fill()
DASH = find_dash()
BLACK = DB.Color(0, 0, 0)
KEEP = set([sg.id_int(DB.Category.GetCategory(doc, bic).Id) for bic in (
    DB.BuiltInCategory.OST_StructuralColumns,
    DB.BuiltInCategory.OST_StructuralFraming)])
if SHOW_WALLS_GREY:
    KEEP.add(sg.id_int(DB.Category.GetCategory(
        doc, DB.BuiltInCategory.OST_Walls).Id))
HIDE_ANNO = (DB.BuiltInCategory.OST_RoomTags, DB.BuiltInCategory.OST_DoorTags,
             DB.BuiltInCategory.OST_WindowTags, DB.BuiltInCategory.OST_Elev,
             DB.BuiltInCategory.OST_Sections, DB.BuiltInCategory.OST_Callouts)


def plan_type():
    for t in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType):
        if t.ViewFamily == DB.ViewFamily.StructuralPlan:
            return t
    for t in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType):
        if t.ViewFamily == DB.ViewFamily.FloorPlan:
            return t
    return None


VFT = plan_type()
existing_views = {}
for v in DB.FilteredElementCollector(doc).OfClass(DB.ViewPlan):
    if not v.IsTemplate:
        existing_views[v.Name] = v

problems = []


def get_view(name, level):
    view = existing_views.get(name)
    if view is None:
        view = DB.ViewPlan.Create(doc, VFT.Id, level.Id)
        view.Name = name
    else:
        # clear our old marks and dimensions from this view
        for cls in (DB.TextNote, DB.Dimension):
            for el in list(DB.FilteredElementCollector(doc, view.Id)
                           .OfClass(cls)):
                if sg.id_int(el.OwnerViewId) == sg.id_int(view.Id):
                    doc.Delete(el.Id)
    try:
        view.ViewTemplateId = DB.ElementId.InvalidElementId
    except Exception:
        pass
    view.Scale = SCALE
    view.DetailLevel = DB.ViewDetailLevel.Medium
    try:
        view.Discipline = DB.ViewDiscipline.Structural
    except Exception:
        pass
    return view


def set_range(view, level, below_mm):
    vr = view.GetViewRange()
    P = DB.PlanViewPlane
    for plane in (P.TopClipPlane, P.CutPlane, P.BottomClipPlane,
                  P.ViewDepthPlane):
        vr.SetLevelId(plane, level.Id)
    vr.SetOffset(P.TopClipPlane, sg.mm_to_ft(1500))
    vr.SetOffset(P.CutPlane, sg.mm_to_ft(1200))
    vr.SetOffset(P.BottomClipPlane, sg.mm_to_ft(-below_mm))
    vr.SetOffset(P.ViewDepthPlane, sg.mm_to_ft(-below_mm))
    view.SetViewRange(vr)


def hide_everything_else(view, keep_extra=()):
    for cat in doc.Settings.Categories:
        try:
            if cat.CategoryType not in (DB.CategoryType.Model,
                                        DB.CategoryType.AnalyticalModel):
                continue
            if sg.id_int(cat.Id) in KEEP or sg.id_int(cat.Id) in keep_extra:
                continue
            if view.CanCategoryBeHidden(cat.Id):
                view.SetCategoryHidden(cat.Id, True)
        except Exception:
            pass
    for bic in HIDE_ANNO:
        try:
            cid = DB.Category.GetCategory(doc, bic).Id
            if view.CanCategoryBeHidden(cid):
                view.SetCategoryHidden(cid, True)
        except Exception:
            pass
    if SHOW_WALLS_GREY:
        grey = DB.OverrideGraphicSettings()
        grey.SetHalftone(True)
        view.SetCategoryOverrides(DB.Category.GetCategory(
            doc, DB.BuiltInCategory.OST_Walls).Id, grey)


def style_columns(view):
    ogs = DB.OverrideGraphicSettings()
    if SOLID is not None:
        ogs.SetCutForegroundPatternId(SOLID)
        ogs.SetCutForegroundPatternColor(BLACK)
        ogs.SetSurfaceForegroundPatternId(SOLID)
        ogs.SetSurfaceForegroundPatternColor(BLACK)
    view.SetCategoryOverrides(DB.Category.GetCategory(
        doc, DB.BuiltInCategory.OST_StructuralColumns).Id, ogs)


def style_beams_dashed(view):
    ogs = DB.OverrideGraphicSettings()
    if DASH is not None:
        ogs.SetProjectionLinePatternId(DASH)
    ogs.SetProjectionLineColor(BLACK)
    view.SetCategoryOverrides(DB.Category.GetCategory(
        doc, DB.BuiltInCategory.OST_StructuralFraming).Id, ogs)


def crop(view):
    m = sg.mm_to_ft(CROP_MARGIN_MM)
    try:
        cb = view.CropBox
        cb.Min = DB.XYZ(min_x - m, min_y - m, cb.Min.Z)
        cb.Max = DB.XYZ(max_x + m, max_y + m, cb.Max.Z)
        view.CropBox = cb
        view.CropBoxActive = True
        view.CropBoxVisible = False
    except Exception as ex:
        problems.append("{}: crop: {}".format(view.Name, ex))


def set_title(view, title):
    p = view.get_Parameter(DB.BuiltInParameter.VIEW_DESCRIPTION)
    if p is not None and not p.IsReadOnly:
        p.Set(title)


TEXT_TYPE = doc.GetDefaultElementTypeId(DB.ElementTypeGroup.TextNoteType)


def text(view, xy, s, angle=0.0):
    opts = DB.TextNoteOptions(TEXT_TYPE)
    opts.HorizontalAlignment = DB.HorizontalTextAlignment.Center
    opts.Rotation = angle
    z = view.GenLevel.ProjectElevation if view.GenLevel else 0.0
    DB.TextNote.Create(doc, view.Id, DB.XYZ(xy[0], xy[1], z), s, opts)


def mark_columns(view, items):
    off = sg.mm_to_ft(350)
    for code, xy in items:
        text(view, (xy[0] + off, xy[1] + off), short_mark(code))


def mark_beams(view, items):
    off = sg.mm_to_ft(350)
    for code, p0, p1, type_name in items:
        dx = p1[0] - p0[0]
        dy = p1[1] - p0[1]
        length = math.hypot(dx, dy)
        if length <= 0:
            continue
        ang = math.atan2(dy, dx)
        if ang > math.pi / 2 + 1e-6:
            ang -= math.pi
        if ang <= -math.pi / 2 + 1e-6:
            ang += math.pi
        nx, ny = -math.sin(ang), math.cos(ang)      # side "above" the text
        mid = ((p0[0] + p1[0]) / 2.0 + nx * off,
               (p0[1] + p1[1]) / 2.0 + ny * off)
        size = type_name.replace("mm", "").replace(" ", "")
        text(view, mid, "{} ({})".format(short_mark(code), size), ang)


def see_through_slabs(view):
    """Slabs see-through so the beams under them show (dashed)."""
    ogs = DB.OverrideGraphicSettings()
    try:
        ogs.SetSurfaceTransparency(80)
    except Exception:
        pass
    ogs.SetProjectionLineColor(BLACK)
    view.SetCategoryOverrides(DB.Category.GetCategory(
        doc, DB.BuiltInCategory.OST_Floors).Id, ogs)


def mark_slabs(view, items):
    for code, xy, t in items:
        extra = ", on ground" if code.startswith("G") else ""
        text(view, xy, "{} ({:.0f} thk{})".format(short_mark(code), t, extra))


def mark_footings(view, items):
    off = sg.mm_to_ft(600)
    for code, xy, size in items:
        text(view, (xy[0] + off, xy[1] - off), "{} {}".format(code, size))


def dimension(view, grids_sorted, horizontal, z):
    """Chain + overall dimension of a set of parallel grids."""
    if len(grids_sorted) < 2:
        return
    for dist_mm, chain in ((DIM_CHAIN_MM, True), (DIM_TOTAL_MM, False)):
        refs = DB.ReferenceArray()
        use = grids_sorted if chain else [grids_sorted[0], grids_sorted[-1]]
        for g in use:
            refs.Append(DB.Reference(g))
        d = sg.mm_to_ft(dist_mm)
        if horizontal:      # dimension the 1, 2, 3 grids below the plan
            y = min_y - d
            line = DB.Line.CreateBound(DB.XYZ(min_x, y, z),
                                       DB.XYZ(max_x, y, z))
        else:               # dimension the A, B, C grids left of the plan
            x = min_x - d
            line = DB.Line.CreateBound(DB.XYZ(x, min_y, z),
                                       DB.XYZ(x, max_y, z))
        try:
            doc.Create.NewDimension(view, line, refs)
        except Exception as ex:
            problems.append("{}: dimension: {}".format(view.Name, ex))


# ================================================================ build
made = []
with revit.Transaction("StructGen: Layout Plans"):
    # ---- grids
    for g in old_grids:
        doc.Delete(g.Id)
    ext = sg.mm_to_ft(GRID_EXT_MM)
    grids_x = []
    grids_y = []
    if USE_EXISTING:
        grids_x = [g for _, g in ex_up]
        grids_y = [g for _, g in ex_across]
        names_x = []
        names_y = []
        grid_x = []
        grid_y = []
    for name, x in zip(names_x, grid_x):
        g = DB.Grid.Create(doc, DB.Line.CreateBound(
            DB.XYZ(x, min_y - ext, 0), DB.XYZ(x, max_y + ext, 0)))
        g.Name = name
        grids_x.append(g)
    for name, y in zip(names_y, grid_y):
        g = DB.Grid.Create(doc, DB.Line.CreateBound(
            DB.XYZ(min_x - ext, y, 0), DB.XYZ(max_x + ext, y, 0)))
        g.Name = name
        grids_y.append(g)
    doc.Regenerate()

    # ---- column layout views
    for lvl in col_levels:
        view = get_view(COL_VIEW.format(lvl.Name), lvl)
        set_range(view, lvl, 0)
        hide_everything_else(view)
        style_columns(view)
        crop(view)
        set_title(view, "COLUMN LAYOUT PLAN ({})".format(lvl.Name.upper()))
        doc.Regenerate()
        mark_columns(view, col_base[sg.id_int(lvl.Id)])
        dimension(view, grids_x, True, lvl.ProjectElevation)
        dimension(view, grids_y, False, lvl.ProjectElevation)
        made.append(view)

    # ---- beam layout views
    for lvl in beam_levels:
        view = get_view(BEAM_VIEW.format(lvl.Name), lvl)
        set_range(view, lvl, 600)
        hide_everything_else(view)
        style_columns(view)
        if BEAMS_DASHED:
            style_beams_dashed(view)
        crop(view)
        set_title(view, "BEAM LAYOUT PLAN ({})".format(lvl.Name.upper()))
        doc.Regenerate()
        mark_beams(view, beam_at[sg.id_int(lvl.Id)])
        dimension(view, grids_x, True, lvl.ProjectElevation)
        dimension(view, grids_y, False, lvl.ProjectElevation)
        made.append(view)

    # ---- footing layout views (footings sit below the level)
    ftg_cat = sg.id_int(DB.Category.GetCategory(
        doc, DB.BuiltInCategory.OST_StructuralFoundation).Id)
    for lvl in ftg_levels:
        view = get_view(FTG_VIEW.format(lvl.Name), lvl)
        set_range(view, lvl, FOOTING_VIEW_DEPTH_MM)
        hide_everything_else(view, (ftg_cat,))
        style_columns(view)
        crop(view)
        set_title(view, "FOOTING LAYOUT PLAN")
        doc.Regenerate()
        mark_footings(view, ftg_at[sg.id_int(lvl.Id)])
        dimension(view, grids_x, True, lvl.ProjectElevation)
        dimension(view, grids_y, False, lvl.ProjectElevation)
        made.append(view)

    # ---- slab layout views
    floor_cat = sg.id_int(DB.Category.GetCategory(
        doc, DB.BuiltInCategory.OST_Floors).Id)
    for lvl in slab_levels:
        view = get_view(SLAB_VIEW.format(lvl.Name), lvl)
        set_range(view, lvl, 600)
        hide_everything_else(view, (floor_cat,))
        style_columns(view)
        style_beams_dashed(view)
        see_through_slabs(view)
        crop(view)
        set_title(view, "SLAB LAYOUT PLAN ({})".format(lvl.Name.upper()))
        doc.Regenerate()
        mark_slabs(view, slab_at[sg.id_int(lvl.Id)])
        dimension(view, grids_x, True, lvl.ProjectElevation)
        dimension(view, grids_y, False, lvl.ProjectElevation)
        made.append(view)

# ================================================================ report
output.print_md("## Views ready")
for v in made:
    output.print_md("- {}".format(output.linkify(v.Id, v.Name)))
for p in problems:
    output.print_md("- **Check:** {}".format(p))
if SOLID is None:
    output.print_md("- **Check:** no solid fill pattern found, columns are "
                    "not filled black.")
if DASH is None:
    output.print_md("- **Check:** no 'Dash' line pattern found, beams are "
                    "drawn solid.")
output.print_md("Next: run **Make Sheets** to put these views on sheets.")
if made:
    revit.uidoc.ActiveView = made[0]
