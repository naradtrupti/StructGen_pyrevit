# -*- coding: utf-8 -*-
"""Find the slab panels between StructGen beams, design them to IS 456 (Annex D two-way, or one-way) at the thickness you choose, and place structural floors. Optional bottom slab at Level 1. Saves a slab schedule."""
#
# HOW IT WORKS (plain words)
#   1. Reads the SG columns and beams (Place Columns / Place Beams first).
#   2. Asks about a bottom slab at the level the columns start from:
#        none | on ground (placed only: the soil carries it, not designed, not
#        in STAAD) | on plinth beams (designed like the others, in STAAD).
#   3. Every closed ring of beams is one panel (lib/sg_slab.py), S1, S2 ...
#   4. For each level it works out the thinnest slab that passes all checks
#      and asks you for the thickness, offering that value. A thinner value is
#      allowed: those panels are then marked CHECK.
#   5. Designs every panel at your thickness: Table 26 case, moments, bars,
#      deflection, shear, corner torsion steel.
#   6. Old SG slabs are deleted; one structural floor per panel is placed,
#      type "SG Slab 150mm" etc., Comments SG:SLAB:S1:L2 (bottom slab on the
#      ground: SG:GSLAB:G1:L1). The schedule can be saved as CSV.
#   Then run Export STAAD again: it uses these slab thicknesses.
#
# IronPython 2.7: no f-strings.

__title__ = "Place\nSlabs"
__author__ = "StructGen"

from pyrevit import revit, DB, forms, script

import sg_common as sg
import sg_frame
import sg_slab

doc = revit.doc
output = script.get_output()
GSLAB_TAG = "SG:GSLAB"

NO_BOTTOM = "No bottom slab"
ON_GROUND = "Bottom slab on ground (placed only: not designed, not in STAAD)"
ON_PLINTH = "Bottom slab on plinth beams (designed, in STAAD)"


def ask_thickness(prompt, default):
    text = forms.ask_for_string(default="{:.0f}".format(default), prompt=prompt,
                                title="StructGen")
    if text is None:
        script.exit()
    try:
        value = float(text.strip())
    except ValueError:
        forms.alert("'{}' is not a number.".format(text), title="StructGen",
                    exitscript=True)
    if value < 75.0 or value > 400.0:
        forms.alert("{:.0f} mm is outside 75-400 mm.".format(value), title="StructGen",
                    exitscript=True)
    return value


def main():
    problems = []
    columns = sg_frame.read_columns(doc, problems)
    beams = sg_frame.read_beams(doc, problems)
    if not columns or not beams:
        forms.alert("No StructGen columns/beams found.\n"
                    "Run Place Columns and Place Beams first.",
                    title="StructGen", exitscript=True)
    output.print_md("# StructGen: Place Slabs")
    output.print_md("- Read {} SG columns and {} SG beams.".format(len(columns), len(beams)))

    # ------------------------------------------------------------ bottom slab
    bottom = forms.CommandSwitchWindow.show(
        [NO_BOTTOM, ON_GROUND, ON_PLINTH],
        message="Bottom slab at the level the columns start from (Level 1)?")
    if not bottom:
        script.exit()
    base_panels, levels = sg_slab.find_panels(columns, beams, snap_tol=sg.JOIN_TOL_MM,
                                              include_base=True)
    base_panels = [p for p in base_panels if p.get("plinth")]
    if bottom == ON_PLINTH and not base_panels:
        forms.alert("No closed rings of plinth beams at Level 1.\n"
                    "Run Place Plinth Beams first, or choose another bottom slab.",
                    title="StructGen", exitscript=True)

    panels, levels = sg_slab.find_panels(columns, beams, snap_tol=sg.JOIN_TOL_MM,
                                         include_base=(bottom == ON_PLINTH))
    if not panels and bottom != ON_GROUND:
        per_level = {}
        for b in beams:
            k = sg_slab.sg_staad.nearest_index(levels, b["z"], sg.JOIN_TOL_MM)
            per_level[k] = per_level.get(k, 0) + 1
        output.print_md("- Levels from the columns (mm): {}".format(
            ", ".join("{:.0f}".format(z) for z in levels)))
        output.print_md("- Beams per level: {}".format(", ".join(
            "{} at {}".format(n, "no level" if k is None else "L{}".format(k + 1))
            for k, n in sorted(per_level.items(), key=lambda t: (t[0] is None, t[0])))))
        forms.alert("No closed rings of beams found, so there are no slab panels.\n\n"
                    "See the output window (beams per level) and send a screenshot.",
                    title="StructGen", exitscript=True)

    # Revit level names and codes for prompts and tags (STAAD level numbers
    # shift once the columns run down to the footings)
    rlevels = sg.get_levels(doc)
    names = {}
    for p in panels + base_panels:
        lv = sg_frame.level_at(doc, p["z"])
        p["code"] = sg.level_code(rlevels, lv) if lv is not None else "L?"
        p["sg"] = "{}-{}".format(p["mark"], p["code"])
        names[p["level"]] = lv.Name if lv is not None else "{:.2f} m".format(p["z"] / 1000.0)

    # ------------------------------------------------------------ thickness
    _, needed = sg_slab.design_all(panels) if panels else ([], {})
    chosen = {}
    for lv in sorted(needed):
        chosen[lv] = ask_thickness(
            "Slab thickness at {} (mm).\nThe design needs at least {:.0f} mm "
            "(deflection / bending / shear).".format(names[lv], needed[lv]), needed[lv])
        if chosen[lv] < needed[lv]:
            problems.append("{}: {:.0f} mm is thinner than the {:.0f} mm the "
                            "design needs; see the CHECK panels.".format(
                                names[lv], chosen[lv], needed[lv]))
    designs = sg_slab.design_at(panels, chosen)

    ground = []
    ground_t = None
    if bottom == ON_GROUND:
        if base_panels:
            outlines = [p["outline"] for p in base_panels]
        else:      # no plinth beams: same plan as the first slab level above
            first = min([p["level"] for p in panels]) if panels else None
            outlines = [p["outline"] for p in panels if p["level"] == first]
        if not outlines:
            forms.alert("Could not find an outline for the bottom slab.",
                        title="StructGen", exitscript=True)
        ground_t = ask_thickness("Bottom slab on ground: thickness (mm)?",
                                 sg_slab.SETTINGS["ground_slab_thickness"])
        for i, o in enumerate(outlines):
            ground.append({"mark": "G{}".format(i + 1), "outline": o})

    # ------------------------------------------------------------ report
    plinth_levels = set(p["level"] for p in panels if p.get("plinth"))
    for lv in sorted(chosen):
        output.print_md("- **{}**: slab **{:.0f} mm** (design needs {:.0f} mm){}".format(
            names[lv], chosen[lv], needed[lv],
            " - bottom slab on plinth beams" if lv in plinth_levels else ""))
    if ground:
        output.print_md("- **Level 1**: bottom slab on ground, **{:.0f} mm**, {} piece(s); "
                        "not designed and not in STAAD (the soil carries it).".format(
                            ground_t, len(ground)))
    if designs:
        output.print_table(table_data=sg_slab.schedule_rows(designs),
                           columns=sg_slab.SCHEDULE_COLUMNS,
                           title="Slab schedule (IS 456 Annex D)")
    for r in designs:
        p = r["panel"]
        if r.get("torsion"):
            t = r["torsion"]
            output.print_md(
                "- {}: corner torsion steel over {:.0f} x {:.0f} mm, top and bottom "
                "both ways: {:.0f} mm2/m at {} corner(s) with both edges free, "
                "{:.0f} mm2/m at {} corner(s) with one".format(
                    p["sg"], t["length"], t["length"], t["area_full"],
                    t["both_edges_free"], t["area_half"], t["one_edge_free"]))
        for f in r.get("fails", []):
            problems.append("{}: {}".format(p["sg"], f))
        for n in r.get("notes", []):
            output.print_md("- {}: {}".format(p["sg"], n))
        if p.get("has_stub_beam"):
            output.print_md("- {}: a beam ends inside this slab; the slab is designed "
                            "as one panel without it".format(p["sg"]))
    if problems:
        output.print_md("## Check these ({})".format(len(problems)))
        for line in problems:
            output.print_md("- **Check:** " + line)

    # ------------------------------------------------------------ confirm
    old = sg.find_tagged(doc, DB.BuiltInCategory.OST_Floors, sg_frame.SLAB_TAG) + \
        sg.find_tagged(doc, DB.BuiltInCategory.OST_Floors, GSLAB_TAG)
    msg = "Place {} slab(s){}?".format(
        len(panels), " and {} bottom slab piece(s) on ground".format(len(ground)) if ground else "")
    if old:
        msg += "\n\n{} slabs from an earlier StructGen run will be deleted first.".format(
            len(old))
    if not forms.alert(msg, title="StructGen", yes=True, no=True):
        script.exit()

    # ------------------------------------------------------------ place
    placed, failed, new_ids = 0, [], []
    with revit.Transaction("StructGen: Place Slabs"):
        for el in old:
            doc.Delete(el.Id)
        types = {}

        def get_type(D):
            if D not in types:
                types[D] = sg_frame.slab_type(doc, D)
            return types[D]

        for p in panels:
            level = sg_frame.level_at(doc, p["z"])
            if level is None:
                failed.append("{}: no Revit level at {:.0f} mm".format(p["sg"], p["z"]))
                continue
            try:
                floor = sg_frame.make_floor(doc, p["outline"], get_type(chosen[p["level"]]), level)
                sg.set_tag(floor, "{}:{}:{}".format(sg_frame.SLAB_TAG, p["mark"],
                                                    p["code"]), p["sg"])
                new_ids.append(floor.Id)
                placed += 1
            except Exception as ex:
                failed.append("{}: {}".format(p["sg"], ex))

        if ground:
            level = sg_frame.ground_level(doc, levels[0])
            for g in ground:
                try:
                    floor = sg_frame.make_floor(doc, g["outline"], get_type(ground_t), level)
                    sg.set_tag(floor, "{}:{}:L1".format(GSLAB_TAG, g["mark"]),
                               "{}-L1".format(g["mark"]))
                    new_ids.append(floor.Id)
                    placed += 1
                except Exception as ex:
                    failed.append("{} (bottom slab): {}".format(g["mark"], ex))

        doc.Regenerate()
        joins = sg_frame.join_with_beams(doc, [doc.GetElement(i) for i in new_ids])

    output.print_md("## Done")
    output.print_md("- Deleted old: {}\n- Placed: **{}** slabs\n- Failed: {}\n"
                    "- Slab/beam joins: {}".format(len(old), placed, len(failed), joins))
    for f in failed:
        output.print_md("- **Failed:** " + f)
    now = sg.find_tagged(doc, DB.BuiltInCategory.OST_Floors, sg_frame.SLAB_TAG) + \
        sg.find_tagged(doc, DB.BuiltInCategory.OST_Floors, GSLAB_TAG)
    output.print_md("- SG slabs now in the model: **{}** (selected)".format(len(now)))
    try:
        from System.Collections.Generic import List
        revit.uidoc.Selection.SetElementIds(List[DB.ElementId](new_ids))
    except Exception:
        pass
    if placed:
        output.print_md("Next: run **Export STAAD** again so STAAD uses these slab "
                        "thicknesses.")

    if designs:
        def write_csv(path):
            f = open(path, "w")
            try:
                f.write(sg_slab.schedule_csv(designs))
            finally:
                f.close()
            return path

        path = sg_frame.save_with_retry(write_csv, "csv", "StructGen_slabs")
        if path:
            output.print_md("- Saved schedule: " + path)


main()
