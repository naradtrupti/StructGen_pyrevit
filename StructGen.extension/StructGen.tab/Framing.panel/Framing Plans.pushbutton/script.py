# -*- coding: utf-8 -*-
"""Make one Structural Plan view per level ("SG Framing - <level>") that
shows the StructGen columns and beams clearly: walls, doors and windows in
grey (halftone), trees, furniture and rooms hidden, view range set so the
beams just below the level are visible. Safe to run again: it updates the
same views."""
__title__ = "Framing\nPlans"
__author__ = "StructGen"

from pyrevit import revit, DB, forms, script
import sg_common as sg

doc = revit.doc
output = script.get_output()
output.print_md("# StructGen: Framing Plans")

# ---------------------------------------------------------------- 1 what exists
cols = sg.find_tagged(doc, DB.BuiltInCategory.OST_StructuralColumns,
                      sg.COL_TAG)
beams = sg.find_tagged(doc, DB.BuiltInCategory.OST_StructuralFraming,
                       sg.BEAM_TAG)
output.print_md("Found **{}** StructGen columns and **{}** StructGen beams "
                "in the model.".format(len(cols), len(beams)))
if not cols and not beams:
    forms.alert("No StructGen columns or beams in this model yet.\n"
                "Run Place Columns (and Place Beams) first.",
                title="StructGen", exitscript=True)

# levels that columns start from or reach, plus levels that carry beams
level_ids = set()
for c in cols:
    for bip in (DB.BuiltInParameter.FAMILY_BASE_LEVEL_PARAM,
                DB.BuiltInParameter.FAMILY_TOP_LEVEL_PARAM):
        p = c.get_Parameter(bip)
        if p is not None:
            level_ids.add(sg.id_int(p.AsElementId()))
for b in beams:
    p = b.get_Parameter(DB.BuiltInParameter.INSTANCE_REFERENCE_LEVEL_PARAM)
    if p is not None:
        level_ids.add(sg.id_int(p.AsElementId()))
levels = [l for l in sg.get_levels(doc) if sg.id_int(l.Id) in level_ids]

# ---------------------------------------------------------------- 2 view type
vft = None
for t in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType):
    if t.ViewFamily == DB.ViewFamily.StructuralPlan:
        vft = t
        break
if vft is None:
    for t in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType):
        if t.ViewFamily == DB.ViewFamily.FloorPlan:
            vft = t
            break

existing = {}
for v in DB.FilteredElementCollector(doc).OfClass(DB.ViewPlan):
    if not v.IsTemplate:
        existing[v.Name] = v

HALFTONE = [DB.BuiltInCategory.OST_Walls,
            DB.BuiltInCategory.OST_Doors,
            DB.BuiltInCategory.OST_Windows]
HIDE = [DB.BuiltInCategory.OST_Planting,
        DB.BuiltInCategory.OST_Entourage,
        DB.BuiltInCategory.OST_Furniture,
        DB.BuiltInCategory.OST_Rooms,
        DB.BuiltInCategory.OST_RoomTags,
        DB.BuiltInCategory.OST_Topography]


def cat_id(bic):
    try:
        cat = DB.Category.GetCategory(doc, bic)
        return cat.Id if cat is not None else None
    except Exception:
        return None


def set_view_range(view, level):
    """Cut 1200 mm above the level, look down 600 mm below it, so the
    beams (top at the level, 450 deep) and columns both show."""
    vr = view.GetViewRange()
    P = DB.PlanViewPlane
    for plane in (P.TopClipPlane, P.CutPlane, P.BottomClipPlane,
                  P.ViewDepthPlane):
        vr.SetLevelId(plane, level.Id)
    vr.SetOffset(P.TopClipPlane, sg.mm_to_ft(1500))
    vr.SetOffset(P.CutPlane, sg.mm_to_ft(1200))
    vr.SetOffset(P.BottomClipPlane, sg.mm_to_ft(-600))
    vr.SetOffset(P.ViewDepthPlane, sg.mm_to_ft(-600))
    view.SetViewRange(vr)


made = []
problems = []
with revit.Transaction("StructGen: Framing Plans"):
    for lvl in levels:
        name = "SG Framing - {}".format(lvl.Name)
        view = existing.get(name)
        if view is None:
            view = DB.ViewPlan.Create(doc, vft.Id, lvl.Id)
            view.Name = name
        try:
            view.ViewTemplateId = DB.ElementId.InvalidElementId
        except Exception:
            pass
        try:
            view.Discipline = DB.ViewDiscipline.Structural
            view.DetailLevel = DB.ViewDetailLevel.Medium
            view.Scale = 100
        except Exception as ex:
            problems.append("{}: view settings: {}".format(name, ex))
        try:
            set_view_range(view, lvl)
        except Exception as ex:
            problems.append("{}: view range: {}".format(name, ex))

        grey = DB.OverrideGraphicSettings()
        grey.SetHalftone(True)
        for bic in HALFTONE:
            cid = cat_id(bic)
            if cid is not None:
                view.SetCategoryOverrides(cid, grey)
        for bic in HIDE:
            cid = cat_id(bic)
            if cid is not None and view.CanCategoryBeHidden(cid):
                view.SetCategoryHidden(cid, True)
        made.append(view)

output.print_md("## Views ready")
for v in made:
    output.print_md("- {}".format(output.linkify(v.Id, v.Name)))
for p in problems:
    output.print_md("- **Check:** {}".format(p))
output.print_md("Open them from **Project Browser > Structural Plans**. "
                "Walls are grey; columns and beams are black.")
if made:
    revit.uidoc.ActiveView = made[0]
