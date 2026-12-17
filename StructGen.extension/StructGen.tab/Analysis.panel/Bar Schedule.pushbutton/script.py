# -*- coding: utf-8 -*-
"""Bar bending schedule (IS 2502 practice) of all StructGen beams, columns, slabs and footings, from the IS 456 designs. Saves one Excel file."""
#
# HOW IT WORKS (plain words)
#   1. Pick the STAAD output file (name.anl); name_mapping.json must sit next
#      to it. Beams and columns are designed again from it, exactly as
#      Design Members does (same code, same result).
#   2. Footings: name_footings.json, written by Place Footings, if it is
#      there. If not, you are asked the SBC and depth and they are designed
#      again from the reactions (same as Place Footings).
#   3. Slabs: designed again from the panels and the slab thickness that
#      Export STAAD used (same as Place Slabs).
#      (Inputs: lib/sg_barsrc.py, shared with Place Rebar, so both use the same bars.)
#   4. lib/sg_bbs.py turns every design into bars: marks, shapes, lengths
#      A/B/C, cutting lengths, numbers and weights.
#   5. Saves name_BBS.xlsx: Summary (kg by diameter), Beams, Columns, Slabs,
#      Footings, Notes (the rules used). Totals are Excel formulas.
#
# IronPython 2.7: no f-strings.

__title__ = "Bar\nSchedule"
__author__ = "StructGen"

import os

from pyrevit import revit, script

import sg_barsrc
import sg_bbs
import sg_frame
import sg_xlsx

doc = revit.doc
output = script.get_output()


# ---------------------------------------------------------------- inputs and bars
src = sg_barsrc.load(doc)
anl, stem, groups, notes = src["anl"], src["stem"], src["groups"], src["notes"]
info, ftg_source = src["info"], src["footing_source"]
checks = [r for g, rows in groups for r in rows if r["note"]]

output.print_md("# Bar bending schedule")
output.print_md("- Results: {}\n- Footings: {}\n- Statics closure: {:.0f} % of beams".format(
    anl, ftg_source, 100.0 * float(info["signs"][2])))
tot = sg_bbs.totals_by_dia(groups)
dias = sorted(tot)
def kg(v):
    return "{:.1f}".format(float(v))       # IronPython: no decimals on a whole number


output.print_table([[g] + [kg(sum([r["kg"] for r in rows if r["dia"] == d], 0.0)) for d in dias] +
                    [kg(sum([r["kg"] for r in rows], 0.0))] for g, rows in groups] +
                   [["Total"] + [kg(tot[d]) for d in dias] + [kg(sum(tot.values(), 0.0))]],
                   columns=["kg"] + ["{:.0f} mm".format(float(d)) for d in dias] + ["Total"])
for n in notes:
    output.print_md("- **Check:** " + n)
for r in checks:
    output.print_md("- **{} {}:** {}".format(r["mark"], r["member"], r["note"]))


def write(path):
    return sg_xlsx.write(path, sg_bbs.workbook(groups, notes))


name = os.path.basename(stem) + "_BBS"
saved = sg_frame.save_with_retry(write, "xlsx", name)
if saved:
    output.print_md("- Saved **{}** (sheets: Summary, Beams, Columns, Slabs, Footings, "
                    "Notes)".format(saved))
