# -*- coding: utf-8 -*-
"""Put every SG Footing / Column / Beam / Slab Layout view on its own sheet
(S-101, S-102 ...) with a title block, centred. Run Layout Plans first.
Safe to run again: existing sheets are reused."""
__title__ = "Make\nSheets"
__author__ = "StructGen"

from pyrevit import revit, DB, forms, script
import sg_common as sg

doc = revit.doc
output = script.get_output()
output.print_md("# StructGen: Make Sheets")

SHEET_START = 101
SHEET_PREFIX = "S-"

# ---------------------------------------------------------------- 1 views
views = []
for v in DB.FilteredElementCollector(doc).OfClass(DB.ViewPlan):
    if v.IsTemplate:
        continue
    order = None
    for i, prefix in enumerate(("SG Footing Layout", "SG Column Layout",
                                "SG Beam Layout", "SG Slab Layout")):
        if v.Name.startswith(prefix):
            order = i
    if order is not None:
        level = v.GenLevel
        elev = level.ProjectElevation if level else 0.0
        views.append((elev, order, v))
views.sort(key=lambda t: (t[0], t[1]))
views = [t[2] for t in views]
if not views:
    forms.alert("No SG layout views found. Run Layout Plans first.",
                title="StructGen", exitscript=True)

# ---------------------------------------------------------------- 2 title block
blocks = list(DB.FilteredElementCollector(doc)
              .OfCategory(DB.BuiltInCategory.OST_TitleBlocks)
              .OfClass(DB.FamilySymbol))
if not blocks:
    forms.alert("No title block is loaded.\n\nInsert tab > Load Family > "
                "Titleblocks > pick one (A3 or A2 metric), then run again.",
                title="StructGen", exitscript=True)
if len(blocks) == 1:
    block = blocks[0]
else:
    by_name = {}
    for b in blocks:
        by_name["{} : {}".format(sg.el_name(b.Family), sg.el_name(b))] = b
    choice = forms.SelectFromList.show(sorted(by_name.keys()),
                                       title="Pick a title block",
                                       multiselect=False)
    if not choice:
        script.exit()
    block = by_name[choice]

sheets = {}
for s in DB.FilteredElementCollector(doc).OfClass(DB.ViewSheet):
    sheets[s.SheetNumber] = s

# ---------------------------------------------------------------- 3 sheets
done = []
skipped = []
with revit.Transaction("StructGen: Make Sheets"):
    if not block.IsActive:
        block.Activate()
        doc.Regenerate()
    for i, view in enumerate(views):
        number = "{}{}".format(SHEET_PREFIX, SHEET_START + i)
        title = view.Name.replace("SG ", "").upper()
        sheet = sheets.get(number)
        if sheet is None:
            sheet = DB.ViewSheet.Create(doc, block.Id)
            sheet.SheetNumber = number
        sheet.Name = title
        doc.Regenerate()
        if not DB.Viewport.CanAddViewToSheet(doc, sheet.Id, view.Id):
            skipped.append("{} is already on a sheet".format(view.Name))
            done.append(sheet)
            continue
        box = sheet.Outline
        centre = DB.XYZ((box.Min.U + box.Max.U) / 2.0,
                        (box.Min.V + box.Max.V) / 2.0, 0)
        DB.Viewport.Create(doc, sheet.Id, view.Id, centre)
        done.append(sheet)

# ---------------------------------------------------------------- 4 report
output.print_md("## Sheets")
for s in done:
    output.print_md("- {}".format(output.linkify(
        s.Id, "{} - {}".format(s.SheetNumber, s.Name))))
for s in skipped:
    output.print_md("- Skipped: {}".format(s))
output.print_md("If a plan is bigger than the sheet, change the view scale "
                "(e.g. 1:150) or use a bigger title block.")
if done:
    revit.uidoc.ActiveView = done[0]
