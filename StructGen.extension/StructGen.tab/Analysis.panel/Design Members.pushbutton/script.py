# -*- coding: utf-8 -*-
"""Design the StructGen beams and columns to IS 456 from the STAAD member forces, write the bars on each element (SG Rebar / SG Design) and save schedules."""
#
# HOW IT WORKS (plain words)
#   1. Pick the STAAD output file (name.anl); name_mapping.json must sit next
#      to it (both come from the last Export STAAD + Run Analysis).
#   2. Reads the member end forces for combinations 101-113.
#   3. lib/sg_members.py turns them into design actions: support moments and
#      shears from the end forces, the span moment by statics with the loads
#      Export STAAD wrote (self weight, walls, slab by 45 degree lines). Two
#      closure checks prove the load model and STAAD's sign convention.
#   4. lib/sg_design.py designs every member to IS 456: beams (bending,
#      shear, deflection, bars in one layer) and columns (biaxial bending,
#      minimum eccentricity, slenderness, 0.8-4 % steel, ties).
#   5. Writes the result on each Revit beam / column: parameter "SG Rebar"
#      (bars) and "SG Design" (OK / CHECK / FAIL). Saves two CSV schedules.
#
# IronPython 2.7: no f-strings.

__title__ = "Design\nMembers"
__author__ = "StructGen"

import json
import os

from pyrevit import revit, DB, forms, script

import sg_common as sg
import sg_design
import sg_frame
import sg_members
import sg_results

doc = revit.doc
output = script.get_output()

# ---------------------------------------------------------------- inputs
anl = forms.pick_file(file_ext="anl")
if not anl:
    script.exit()
map_path = os.path.splitext(anl)[0] + "_mapping.json"
if not os.path.exists(map_path):
    forms.alert("Could not find {}\n\nIt is written by Export STAAD next to the .std file. "
                "Analyse that .std in STAAD so the .anl sits beside it.".format(
                    os.path.basename(map_path)), title="StructGen", exitscript=True)
f = open(anl)
try:
    text = f.read()
finally:
    f.close()
f = open(map_path)
try:
    mp = json.load(f)
finally:
    f.close()

if not sg_results.units_ok(text):
    forms.alert("The .anl results are not in kN and metre. Export STAAD writes UNIT METER KN; "
                "was the file changed?", title="StructGen", exitscript=True)
forces = sg_results.parse_member_forces(text)
if not forces:
    forms.alert("No MEMBER END FORCES found in the .anl.\n\nRun the analysis of the .std from "
                "the latest Export STAAD (it asks STAAD to print them).",
                title="StructGen", exitscript=True)

# ---------------------------------------------------------------- design
beams, cols, info = sg_members.design_all(mp, forces)

output.print_md("# Design of beams and columns (IS 456)")
output.print_md("- Results: {}\n- Members designed: {} beams, {} columns".format(
    anl, len(beams), len(cols)))
sv, sm, frac = info["signs"]
output.print_md("- Statics closure on 1.5(DL+LL): **{:.0f} %** of beams (load and end moments "
                "match STAAD){}".format(100.0 * frac,
                                         "" if (sv, sm) == (1.0, 1.0) else
                                         " - STAAD sign convention flipped, handled"))
if info["missing"]:
    output.print_md("- **No forces in the .anl for members:** {}. Is this .anl from the "
                    "latest export?".format(", ".join([str(n) for n in info["missing"]])))
for n in info["notes"]:
    output.print_md("- **Check:** " + n)


def count(items, status):
    return len([r for r in items if r["status"] == status])


output.print_md("## Beams: {} OK, {} CHECK, {} FAIL".format(
    count(beams, "OK"), count(beams, "CHECK"), count(beams, "FAIL")))
output.print_table([[r["member"], r["sg"], "{:.0f}x{:.0f}".format(r["b"], r["D"]),
                     "{:.1f} / {:.1f} / {:.1f}".format(r["actions"]["hog1"], r["actions"]["sag"],
                                                       r["actions"]["hog2"]),
                     "{:.1f}".format(max(r["actions"]["v1"], r["actions"]["v2"])),
                     sg_design.beam_text(r), r["status"]] for r in beams],
                   columns=["STAAD", "Beam", "b x D", "Mu kNm hog/sag/hog", "Vu kN", "Bars",
                            "Status"])
output.print_md("## Columns: {} OK, {} FAIL".format(count(cols, "OK"), count(cols, "FAIL")))
output.print_table([[r["member"], r["sg"], "{:.0f}x{:.0f}".format(r["bx"], r["by"]),
                     (r.get("detail") or {}).get("case", ""),
                     "{:.0f}".format((r.get("detail") or {}).get("Pu", 0.0)),
                     sg_design.column_text(r),
                     "{:.2f}".format(r["ratio"]) if r.get("ratio") is not None else "",
                     r["status"]] for r in cols],
                   columns=["STAAD", "Column", "X x Y", "Combo", "Pu kN", "Bars", "Ratio",
                            "Status"])
problems = [r for r in beams + cols if r["status"] != "OK" or r["notes"]]
for r in problems:
    if r["notes"]:
        output.print_md("- **{} {}:** {}".format(r["sg"], r["status"], "; ".join(r["notes"])))

# ---------------------------------------------------------------- write to Revit
# One Revit element can be several STAAD members (a beam split at a column,
# a column run down to its footing): join their texts.
texts, states = {}, {}
for r in beams + cols:
    if r.get("eid") is None:
        continue
    t = sg_design.beam_text(r) if "D" in r else sg_design.column_text(r)
    key = int(r["eid"])
    texts.setdefault(key, []).append(t)
    states.setdefault(key, []).append(r["status"])

written, not_found = 0, []
param_problems = []
with revit.Transaction("StructGen: Design Members"):
    param_problems = sg_frame.ensure_text_params(
        doc, [sg_frame.REBAR_PARAM, sg_frame.STATUS_PARAM],
        [DB.BuiltInCategory.OST_StructuralFraming, DB.BuiltInCategory.OST_StructuralColumns])
    if not param_problems:
        for key, parts in texts.items():
            el = doc.GetElement(sg.make_id(key))
            if el is None:
                not_found.append(key)
                continue
            worst = "FAIL" if "FAIL" in states[key] else ("CHECK" if "CHECK" in states[key] else "OK")
            seen, uniq = set(), []
            for t in parts:
                if t not in seen:
                    seen.add(t)
                    uniq.append(t)
            ok = sg_frame.set_text(el, sg_frame.REBAR_PARAM, " ; ".join(uniq))
            sg_frame.set_text(el, sg_frame.STATUS_PARAM, worst)
            written += 1 if ok else 0

output.print_md("## Written to Revit")
if param_problems:
    for p in param_problems:
        output.print_md("- **Problem:** " + p)
    output.print_md("- Nothing written to the elements; the CSV schedules below still work.")
else:
    output.print_md("- Parameters **{}** and **{}** (Data group) on {} beams/columns. Add them to "
                    "a schedule or a tag to show them on drawings.".format(
                        sg_frame.REBAR_PARAM, sg_frame.STATUS_PARAM, written))
if not_found:
    output.print_md("- {} elements from the export are no longer in the model "
                    "(deleted or replaced since Export STAAD).".format(len(not_found)))


# ---------------------------------------------------------------- schedules
def write_csv(rows):
    def write(path):
        f = open(path, "w")
        try:
            f.write(sg_members.to_csv(rows))
        finally:
            f.close()
        return path
    return write


if forms.alert("Save the beam and column schedules as CSV?", title="StructGen", yes=True, no=True):
    p1 = sg_frame.save_with_retry(write_csv(sg_members.beam_rows(beams)), "csv",
                                  "StructGen_beam_design")
    p2 = sg_frame.save_with_retry(write_csv(sg_members.column_rows(cols)), "csv",
                                  "StructGen_column_design")
    for p in (p1, p2):
        if p:
            output.print_md("- Saved " + p)
