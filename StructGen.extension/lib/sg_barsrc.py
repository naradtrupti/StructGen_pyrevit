# -*- coding: utf-8 -*-
"""StructGen: inputs shared by Place Rebar and Bar Schedule (Revit side).

Pick the .anl, read name_mapping.json, design beams/columns again from the
member forces (same as Design Members), take the footings from
name_footings.json (Place Footings) or design them again, then build every
bar set with lib/sg_bbs.py. Both buttons therefore use exactly the same bars.

IronPython 2.7: no f-strings.
"""
import json
import os

from pyrevit import forms, script

import sg_common as sg
import sg_bbs
import sg_footing
import sg_frame
import sg_members
import sg_results


def _read(path):
    f = open(path)
    try:
        return f.read()
    finally:
        f.close()


def _ask_number(prompt, default):
    text = forms.ask_for_string(default=str(default), prompt=prompt, title="StructGen")
    if text is None:
        script.exit()
    try:
        return float(text.strip())
    except ValueError:
        forms.alert("'{}' is not a number.".format(text), title="StructGen", exitscript=True)


def load(doc):
    """Everything the bar buttons need, as a dict. Exits the script with a
    message when an input is missing."""
    anl = forms.pick_file(file_ext="anl")
    if not anl:
        script.exit()
    stem = os.path.splitext(anl)[0]
    map_path = stem + "_mapping.json"
    if not os.path.exists(map_path):
        forms.alert("Could not find {}\n\nExport STAAD writes it next to the .std. Run "
                    "Export STAAD again if it is missing, then Run Analysis in STAAD.".format(
                        os.path.basename(map_path)), title="StructGen", exitscript=True)
    text = _read(anl)
    mp = json.loads(_read(map_path))
    if not sg_results.units_ok(text):
        forms.alert("The .anl results are not in kN and metre.", title="StructGen",
                    exitscript=True)
    forces = sg_results.parse_member_forces(text)
    if not forces:
        forms.alert("No MEMBER END FORCES in the .anl. Run the analysis of the .std from the "
                    "latest Export STAAD.", title="StructGen", exitscript=True)
    problems = []
    beams, cols, info = sg_members.design_all(mp, forces)

    ftg_path = stem + "_footings.json"
    if os.path.exists(ftg_path):
        footings = json.loads(_read(ftg_path))
        source = os.path.basename(ftg_path) + " (from Place Footings)"
    else:
        supports = sg_footing.supports_from(sg_results.parse_reactions(text), mp, problems,
                                            sg.COLUMN_B_MM, sg.COLUMN_H_MM)
        base = sg_frame.ground_level(doc, min([p["z"] for p in supports])) if supports else None
        if base is None:
            footings, source = {"footings": []}, "none (no supports or no Revit level found)"
        else:
            forms.alert("No footing record ({}) next to the .anl, so the footings are "
                        "designed again here. Use the same SBC and depth as in Place "
                        "Footings.".format(os.path.basename(ftg_path)), title="StructGen")
            sbc = _ask_number("Safe bearing capacity (kN/m2):", int(sg_footing.SETTINGS["sbc"]))
            depth = _ask_number("Depth of the footing base below {} (mm):".format(base.Name),
                                int(sg_footing.SETTINGS["depth"]))
            base_z = base.ProjectElevation * sg.MM_PER_FT
            footings = sg_footing.to_record(
                sg_footing.design_from(supports, sbc, depth, base_z), sbc, depth, base_z)
            source = "designed here, SBC {:.0f}, depth {:.0f} mm".format(sbc, depth)
    # the footings as they really are in the Revit model decide the bar levels
    try:
        import sg_rebar
        problems.extend(sg_bbs.sync_footings(footings, sg_rebar.footing_boxes(doc)))
    except Exception as ex:
        problems.append("Could not read the footings from the Revit model: {}".format(ex))
    groups, notes = sg_bbs.build_groups(mp, beams, cols, footings)
    return {"anl": anl, "stem": stem, "mp": mp, "beams": beams, "cols": cols, "info": info,
            "footings": footings, "footing_source": source, "groups": groups,
            "notes": problems + info["notes"] + notes}
