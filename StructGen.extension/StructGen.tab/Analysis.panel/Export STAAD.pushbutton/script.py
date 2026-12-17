# -*- coding: utf-8 -*-
"""Write the StructGen frame to a STAAD.Pro .std file (nodes, members, M25 sections, fixed base, DL/LL/IS 1893 loads and IS 456 combinations) plus a mapping file. Does not change the model."""
#
# HOW IT WORKS (plain words)
#   1. Finds the columns and beams that Place Columns / Place Beams made
#      (Comments start with SG:COL / SG:BEAM) and every straight wall.
#   2. If Place Slabs has been run, uses each level's slab thickness.
#   3. Asks two questions: seismic zone and whether the roof has access.
#   4. sg_staad.py (in lib) builds the STAAD model and the text.
#   5. You pick where to save. Three files are written side by side:
#        name.std            STAAD input file
#        name_mapping.json   STAAD node/member number <-> Revit element
#        name_members.csv    the member list, opens in Excel
#   6. Optional: opens the .std in STAAD.Pro. Then use Analyze > Run Analysis.
#      STAAD writes name.anl next to it: Place Footings reads that file.
#
# Runs on pyRevit's default IronPython 2.7: no f-strings.

__title__ = "Export\nSTAAD"
__author__ = "StructGen"

import os

from pyrevit import revit, forms, script

import sg_common as sg
import sg_frame
import sg_staad

doc = revit.doc
output = script.get_output()


def ask_settings():
    zone = forms.CommandSwitchWindow.show(
        ["Zone II", "Zone III", "Zone IV", "Zone V"],
        message="Seismic zone (IS 1893 Part 1, Table 3)")
    if not zone:
        script.exit()
    roof = forms.CommandSwitchWindow.show(
        ["Roof with access (1.5 kN/m2)", "Roof without access (0.75 kN/m2)"],
        message="Roof imposed load (IS 875 Part 2, Table 2)")
    if not roof:
        script.exit()
    return {
        "zone": zone.replace("Zone ", "").strip(),
        "roof_live": 0.75 if roof.startswith("Roof without") else 1.5,
        # fall-back sizes and tolerance come from sg_common, like Step 1
        "default_col_b": sg.COLUMN_B_MM, "default_col_h": sg.COLUMN_H_MM,
        "default_beam_b": sg.BEAM_B_MM, "default_beam_h": sg.BEAM_H_MM,
        "node_snap_tol": sg.JOIN_TOL_MM,
    }


def safe_name(text):
    keep = []
    for ch in text:
        if (ch.isalnum() and ord(ch) < 128) or ch in "-_":
            keep.append(ch)
        else:
            keep.append("_")
    return "".join(keep).strip("_") or "model"


def report(model, problems):
    output.print_md("# StructGen: Export STAAD")
    output.print_table(table_data=sg_staad.summary_rows(model),
                       columns=["Item", "Value"])
    for note in model["notes"]:
        output.print_md("- " + note)
    issues = problems + model["warnings"]
    if issues:
        output.print_md("## Check these ({})".format(len(issues)))
        for line in issues:
            output.print_md("- **Check:** " + line)


def open_file(path):
    try:
        os.startfile(path)
    except Exception:
        from System.Diagnostics import Process
        Process.Start(path)


def main():
    problems = []
    columns = sg_frame.read_columns(doc, problems)
    if not columns:
        forms.alert("No StructGen columns found (Comments starting with SG:COL).\n"
                    "Run Place Columns and Place Beams first.",
                    title="StructGen", exitscript=True)
    beams = sg_frame.read_beams(doc, problems)
    if not beams:
        forms.alert("No StructGen beams found (Comments starting with SG:BEAM).\n"
                    "Run Place Beams first.", title="StructGen", exitscript=True)
    walls = sg_frame.read_walls(doc, problems)

    settings = ask_settings()
    slabs = sg_frame.read_slab_thickness(doc, problems)
    if slabs:
        settings["slab_thickness_by_level"] = slabs
    else:
        problems.append("No SG slabs in the model: slab weight uses {:.0f} mm "
                        "(run Place Slabs first to use the designed thickness)."
                        .format(sg_staad.SETTINGS["slab_thickness"]))
    try:
        model = sg_staad.build_model(columns, beams, walls, settings,
                                     project=doc.Title)
    except ValueError as err:
        forms.alert(str(err), title="StructGen", exitscript=True)

    report(model, problems)

    saved = sg_frame.save_with_retry(lambda p: sg_staad.save_files(model, p), "std",
                                     safe_name(doc.Title) + "_StructGen")
    if not saved:
        script.exit()
    std_path, map_path, csv_path = saved

    output.print_md("## Files written")
    for p in (std_path, map_path, csv_path):
        output.print_md("- " + p)

    if forms.alert("Saved {}\n\nOpen it in STAAD.Pro now?".format(
            os.path.basename(std_path)), title="StructGen", yes=True, no=True):
        open_file(std_path)


main()
