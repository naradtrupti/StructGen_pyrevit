# -*- coding: utf-8 -*-
"""Join the walls with the StructGen columns and beams, so the walls are cut at the concrete instead of running through it. Does not move or shorten any wall."""
#
# HOW IT WORKS (plain words)
#   1. Finds every StructGen column and beam (Comments SG:COL... / SG:BEAM...).
#   2. For every wall that passes through one of them, does Revit's
#      Modify > Join Geometry, with the column or beam cutting the wall.
#   3. Wall location lines, lengths and heights stay as they are, so Read
#      Model, Place Columns and Export STAAD give the same results as before.
#   Run it again after Place Columns / Place Beams / Place Plinth Beams.
#   To undo: Ctrl+Z, or Modify > Unjoin Geometry.
#
# IronPython 2.7: no f-strings.

__title__ = "Join\nWalls"
__author__ = "StructGen"

from pyrevit import revit, forms, script

import sg_frame

doc = revit.doc
output = script.get_output()

if not forms.alert("Join all walls with the StructGen columns and beams?\n\n"
                   "The concrete will cut the walls. No wall is moved or shortened. "
                   "In a large model this can take a minute.",
                   title="StructGen", yes=True, no=True):
    script.exit()

with revit.Transaction("StructGen: Join Walls"):
    made, already, switched, failed = sg_frame.join_walls(doc)

output.print_md("# Join Walls")
output.print_md("- New joins: **{}**\n- Already joined: {}\n- Join order turned round so the "
                "concrete cuts the wall: {}".format(made, already, switched))
if failed:
    output.print_md("- {} wall/member pairs are close but do not really overlap: left "
                    "alone".format(failed))
if not (made or already):
    output.print_md("- **Check:** no wall passes through a StructGen column or beam. Run "
                    "Place Columns and Place Beams first.")
output.print_md("Look at a plan or section: the walls now stop at the column and beam faces.")
