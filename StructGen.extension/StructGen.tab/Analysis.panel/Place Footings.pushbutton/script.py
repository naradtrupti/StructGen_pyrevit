# -*- coding: utf-8 -*-
"""Design isolated footings from the STAAD support reactions (IS 456 cl 34) and place them under the StructGen columns. Saves a footing schedule."""
#
# HOW IT WORKS (plain words)
#   1. Pick the STAAD output file (name.anl) of a model written by Export STAAD
#      and analysed in STAAD. name_mapping.json must sit next to it.
#   2. Reads the support reactions for loads 1-4 (EQ X, EQ Z, DL, LL).
#   3. Asks the safe bearing capacity and the depth of the footing base.
#   4. lib/sg_footing.py sizes each footing (service loads and SBC; with EQ
#      part of the base may lift, effective-area pressure),
#      then finds the depth (bending, one-way shear, punching) and the bars.
#      Footings with the same size and bars get the same mark F1, F2 ...
#   5. Old SG footings are deleted and new ones placed: type "SG F1 1550x1750x300",
#      Comments SG:FTG:F1:C001, Mark F1-C001, base at the chosen depth.
#   6. The schedule is shown and can be saved as CSV.
#
# IronPython 2.7: no f-strings.

__title__ = "Place\nFootings"
__author__ = "StructGen"

import json
import os

from pyrevit import revit, DB, forms, script

import sg_common as sg
import sg_footing
import sg_frame
import sg_results

doc = revit.doc
output = script.get_output()


def ask_number(prompt, default):
    text = forms.ask_for_string(default=str(default), prompt=prompt, title="StructGen")
    if text is None:
        script.exit()
    try:
        return float(text.strip())
    except ValueError:
        forms.alert("'{}' is not a number.".format(text), title="StructGen",
                    exitscript=True)


def load_inputs():
    anl = forms.pick_file(file_ext="anl")
    if not anl:
        script.exit()
    stem = os.path.splitext(anl)[0]
    map_path = stem + "_mapping.json"
    if not os.path.exists(map_path):
        forms.alert("Could not find {}\n\nIt is written by Export STAAD next to the "
                    ".std file. Analyse that .std in STAAD so the .anl sits beside "
                    "it.".format(os.path.basename(map_path)),
                    title="StructGen", exitscript=True)
    f = open(anl)
    try:
        text = f.read()
    finally:
        f.close()
    f = open(map_path)
    try:
        mapping = json.load(f)
    finally:
        f.close()
    return anl, text, mapping


def supports_from(text, mapping, problems):
    if not sg_results.units_ok(text):
        problems.append("Could not confirm kN / metre units in the .anl file.")
    reactions = sg_results.parse_reactions(text)
    return (sg_footing.supports_from(reactions, mapping, problems, sg.COLUMN_B_MM,
                                     sg.COLUMN_H_MM), reactions)


def main():
    problems = []
    anl, text, mapping = load_inputs()
    supports, reactions = supports_from(text, mapping, problems)
    if not supports:
        forms.alert("No support reactions found in\n{}\n\nCheck that the .std was "
                    "made by Export STAAD (it prints the reactions) and that STAAD's "
                    "analysis finished.".format(anl), title="StructGen", exitscript=True)

    # The level the footings hang from: where the columns are based in Revit
    # (Level 1), also once the columns run down to the footings.
    base = sg_frame.ground_level(doc, min([sup["z"] for sup in supports]))
    if base is None:
        forms.alert("No Revit level at or above the column bases.", title="StructGen",
                    exitscript=True)
    base_z = base.ProjectElevation * sg.MM_PER_FT

    sbc = ask_number("Safe bearing capacity of the soil (kN/m2), from the soil report:",
                     int(sg_footing.SETTINGS["sbc"]))
    depth = ask_number("Depth of the footing base below {} (mm):".format(base.Name),
                       int(sg_footing.SETTINGS["depth"]))
    footing_base = base_z - depth
    # STAAD support to footing base = the moment arm of the horizontal reaction
    designs = sg_footing.design_from(supports, sbc, depth, base_z)
    # kept beside the .anl for the bar schedule
    try:
        f = open(os.path.splitext(anl)[0] + "_footings.json", "w")
        try:
            f.write(json.dumps(sg_footing.to_record(designs, sbc, depth, base_z), indent=1))
        finally:
            f.close()
    except Exception as ex:
        output.print_md("- Could not save the footing record for Bar Schedule: {}".format(ex))

    # ------------------------------------------------------------ report
    output.print_md("# StructGen: Place Footings")
    output.print_md("- Results: {}\n- SBC {:.0f} kN/m2 ({:.0f} with EQ), base {:.0f} mm "
                    "below {}".format(anl, sbc,
                                      sbc * (1 + sg_footing.SETTINGS["sbc_eq_increase"]),
                                      depth, base.Name))
    output.print_md("- STAAD supports: {}".format(
        "at {} (columns not yet down to the footings): moment arm to the footing base "
        "= full depth".format(base.Name) if max([sup["lever_mm"] for sup in supports]) > depth - 1.0
        else "at the footing tops: moment arm = footing thickness"))
    for load, name in ((3, "DL"), (4, "LL")):
        tot = sum([v[load][1] for v in reactions.values() if load in v])
        output.print_md("- Check: total vertical reaction {} = {:.1f} kN".format(name, tot))
    output.print_table(table_data=sg_footing.schedule_rows(designs),
                       columns=sg_footing.SCHEDULE_COLUMNS,
                       title="Footing schedule (IS 456 cl 34)")
    for r in designs:
        for f in r["fails"]:
            problems.append("{} under {}: {}".format(r["mark"], r["support"]["col"], f))
        for n in r["notes"]:
            output.print_md("- {} under {}: {}".format(r["mark"], r["support"]["col"], n))
        if not r["service"]["full_contact"]:
            output.print_md("- {} under {}: under {} part of the base lifts (allowed "
                            "with EQ, effective-area pressure used; plinth/tie beams "
                            "would reduce the base moment)".format(
                                r["mark"], r["support"]["col"], r["service"]["case"]))
    if problems:
        output.print_md("## Check these ({})".format(len(problems)))
        for line in problems:
            output.print_md("- **Check:** " + line)

    supports_at_level = max([sup["lever_mm"] for sup in supports]) > depth - 1.0
    extend = forms.alert(
        "Extend the columns down to the top of their footings?\n\nRecommended: the "
        "columns then pass through the plinth beams and stand on the footings. "
        "Afterwards run Export STAAD, STAAD Run Analysis and Place Footings once more "
        "(supports move to the footing tops).", title="StructGen", yes=True, no=True)

    # ------------------------------------------------------------ confirm
    old = sg.find_tagged(doc, DB.BuiltInCategory.OST_StructuralFoundation,
                         sg_frame.FTG_TAG)
    msg = "Place {} footing(s), {} type(s), under level '{}'?".format(
        len(designs), len(set(r["mark"] for r in designs)), base.Name)
    if old:
        msg += "\n\n{} footings from an earlier StructGen run will be deleted first.".format(
            len(old))
    if not forms.alert(msg, title="StructGen", yes=True, no=True):
        script.exit()

    # ------------------------------------------------------------ place
    placed, failed, no_offset = 0, [], 0
    extended, col_problems = 0, []
    with revit.Transaction("StructGen: Place Footings"):
        for el in old:
            doc.Delete(el.Id)
        types = {}
        for r in designs:
            if r["type_name"] not in types:
                types[r["type_name"]] = sg_frame.footing_type(
                    doc, r["type_name"], r["Lx"], r["Ly"], r["D"])
            sup = r["support"]
            try:
                inst, ok = sg_frame.place_footing(doc, types[r["type_name"]], sup["x"],
                                                  sup["y"], base, depth - r["D"])
                if not ok:
                    no_offset += 1
                sg.set_tag(inst, "{}:{}:{}".format(sg_frame.FTG_TAG, r["mark"], sup["col"]),
                           "{}-{}".format(r["mark"], sup["col"]))
                placed += 1
            except Exception as ex:
                failed.append("{} under {}: {}".format(r["mark"], sup["col"], ex))
        if extend:
            tops = dict((r["support"]["col"], footing_base + r["D"]) for r in designs)
            extended, col_problems = sg_frame.extend_columns(doc, tops, base)

    output.print_md("## Done")
    output.print_md("- Deleted old: {}\n- Placed: **{}** footings\n- Failed: {}".format(
        len(old), placed, len(failed)))
    if no_offset:
        output.print_md("- **Check:** {} footing(s): could not set the offset below the "
                        "level; set 'Height Offset From Level' to -(depth - thickness) "
                        "by hand.".format(no_offset))
    for f in failed:
        output.print_md("- **Failed:** " + f)
    if extend:
        output.print_md("- Columns extended down to their footing tops: **{}**".format(extended))
        for c in col_problems:
            output.print_md("- **Check:** " + c)
        moved = [r for r in designs
                 if abs(r["support"]["z"] - (footing_base + r["D"])) > 25.0]
        if supports_at_level:
            output.print_md("**Next:** the STAAD supports are still at {0}. Run **Export "
                            "STAAD**, STAAD **Run Analysis** and **Place Footings** once more: "
                            "supports then sit at the footing tops and the plinth beams tie "
                            "the columns at {0}.".format(base.Name))
        elif moved:
            output.print_md("**Next:** {} footing(s) changed thickness, so their columns "
                            "moved. Run Export STAAD, Run Analysis and Place Footings once "
                            "more to match.".format(len(moved)))
        else:
            output.print_md("The STAAD supports match the footing tops: done.")

    def write_csv(path):
        f = open(path, "w")
        try:
            f.write(sg_footing.schedule_csv(designs))
        finally:
            f.close()
        return path

    path = sg_frame.save_with_retry(write_csv, "csv", "StructGen_footings")
    if path:
        output.print_md("- Saved schedule: " + path)


main()
