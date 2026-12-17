# -*- coding: utf-8 -*-
"""Put real Revit rebar into every StructGen beam, column, slab and footing, from the IS 456 designs. Same bars and marks as the Excel bar schedule."""
#
# HOW IT WORKS (plain words)
#   1. Pick the STAAD output file (name.anl); name_mapping.json must sit next
#      to it, and name_footings.json from Place Footings (or you are asked
#      the SBC and depth). lib/sg_barsrc.py designs and details every member
#      exactly as Bar Schedule does.
#   2. Old StructGen rebar (Comments SG:REBAR...) is deleted.
#   3. Each bar set becomes one Revit Rebar (lib/sg_rebar.py): bar type of
#      its size ("SG 12 mm" is made if missing), 135 deg hooks on stirrups,
#      ties and links, hosted by its beam / column / slab / footing.
#      Schedule Mark = the bar mark of the Excel schedule (e.g. BL2-X2).
#   4. Makes the 3D view "SG Rebar 3D" (bars shown through the concrete) and
#      two Revit schedules: "SG Rebar Schedule" (one row per bar mark) and
#      "SG Rebar Summary" (length and weight per diameter). Their numbers come
#      from seven "SG ..." parameters written on each rebar set.
#   5. Run Bar Schedule afterwards for the IS 2502 Excel bar bending schedule.
#
# IronPython 2.7: no f-strings.

__title__ = "Place\nRebar"
__author__ = "StructGen"

from pyrevit import revit, forms, script

import sg_barsrc
import sg_rebar

doc = revit.doc
output = script.get_output()

src = sg_barsrc.load(doc)
groups = src["groups"]
n_sets = sum([len(r["geoms"]) for _, rows in groups for r in rows])
n_bars = sum([r["n"] for _, rows in groups for r in rows])
if not n_sets:
    forms.alert("No bars to place: nothing was designed. Run Design Members first and check "
                "its output.", title="StructGen", exitscript=True)
if not forms.alert("Place {} rebar sets ({} bars) in beams, columns, slabs and footings?\n\n"
                   "Old StructGen rebar is replaced.".format(n_sets, n_bars),
                   title="StructGen", yes=True, no=True):
    script.exit()

problems = []
hooks = {}
# The schedule parameters go in first, in their own transaction, so they exist
# on the bars when the bars are made.
with revit.Transaction("StructGen: rebar schedule parameters"):
    problems.extend(sg_rebar.ensure_params(doc))
schedules = []
with revit.Transaction("StructGen: Place Rebar"):
    removed = sg_rebar.delete_old(doc)
    made, bars, rebars, fails = sg_rebar.place_all(doc, groups, problems, hooks)
    view = sg_rebar.rebar_view(doc, rebars)
    for make in (sg_rebar.rebar_schedule, sg_rebar.rebar_summary):
        try:
            sched, missing = make(doc)
            schedules.append(sched.Name)
            if missing:
                problems.append("Schedule '{}': Revit has no field {}".format(
                    sched.Name, ", ".join(missing)))
        except Exception as ex:
            problems.append("Could not make a rebar schedule: {}".format(ex))

output.print_md("# Place Rebar")
output.print_md("- Results: {}\n- Footings: {}\n- Statics closure: {:.0f} % of beams".format(
    src["anl"], src["footing_source"], 100.0 * float(src["info"]["signs"][2])))
output.print_md("- Old StructGen rebar removed: {}\n- Rebar sets placed: **{}** of {} "
                "({} bars)".format(removed, made, n_sets, bars))
output.print_table([[g, len(rows), sum([len(r["geoms"]) for r in rows]),
                     sum([r["n"] for r in rows]), "{:.0f}".format(sum([r["kg"] for r in rows], 0.0))]
                    for g, rows in groups],
                   columns=["Members", "Bar marks", "Rebar sets", "Bars", "kg"])
if hooks:
    output.print_md("- Stirrup/tie hooks checked: {} inside the core{}{}{}".format(
        hooks.get("inside", 0),
        ", {} turned round by StructGen".format(hooks["flipped"]) if hooks.get("flipped") else "",
        ", **{} still outside: check**".format(hooks["outside"]) if hooks.get("outside") else "",
        ", {} not checkable".format(hooks["unchecked"]) if hooks.get("unchecked") else ""))
if view is not None:
    output.print_md("- 3D view **{}**: bars shown through the concrete".format(view.Name))
if schedules:
    output.print_md("- Revit schedules (Project Browser > Schedules/Quantities): **{}**. Same "
                    "numbers as the Excel bar schedule.".format("**, **".join(schedules)))
for n in src["notes"] + problems:
    output.print_md("- **Check:** " + n)
if fails:
    output.print_md("## Not placed ({})".format(len(fails)))
    seen = {}
    for mark, why in fails:
        seen.setdefault(why, []).append(mark)
    for why, marks in seen.items():
        output.print_md("- **{}**: {}".format(why, ", ".join(sorted(set(marks))[:20])))
output.print_md("**Next:** run **Bar Schedule** with the same .anl for the Excel bar "
                "bending schedule (same marks).")
