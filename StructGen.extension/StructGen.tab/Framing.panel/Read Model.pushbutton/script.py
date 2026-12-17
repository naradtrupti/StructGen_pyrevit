# -*- coding: utf-8 -*-
"""Read the architectural model: levels, walls (as 2D lines with thickness),
doors, windows and rooms. Prints a summary. Changes nothing in the model."""
__title__ = "Read\nModel"
__author__ = "StructGen"

from pyrevit import revit, script
import sg_common as sg

doc = revit.doc
output = script.get_output()
output.print_md("# StructGen: Read Model")
output.print_md("Model: **{}**".format(doc.Title))

# ---------------------------------------------------------------- 1 levels
levels = sg.get_levels(doc)
rows = []
for i, lvl in enumerate(levels):
    rows.append([
        "L{}".format(i + 1),
        lvl.Name,
        "{:.0f}".format(sg.ft_to_mm(lvl.Elevation)),
    ])
output.print_table(rows, title="Levels ({})".format(len(levels)),
                   columns=["Code", "Name", "Elevation (mm)"])

# ---------------------------------------------------------------- 2 walls
walls, skipped = sg.collect_walls(doc)
rows = []
for w in walls:
    rows.append([
        w["id"],
        w["level_name"],
        w["type_name"],
        "{:.0f}".format(sg.ft_to_mm(w["thickness"])),
        "{:.2f}".format(sg.ft_to_mm(w["length"]) / 1000.0),
        "({:.0f}, {:.0f})".format(sg.ft_to_mm(w["start"][0]),
                                  sg.ft_to_mm(w["start"][1])),
        "({:.0f}, {:.0f})".format(sg.ft_to_mm(w["end"][0]),
                                  sg.ft_to_mm(w["end"][1])),
    ])
output.print_table(rows, title="Walls as 2D lines ({})".format(len(walls)),
                   columns=["Id", "Level", "Type", "Thick (mm)",
                            "Length (m)", "Start x,y (mm)", "End x,y (mm)"])
if skipped:
    output.print_md("**Skipped {} walls:**".format(len(skipped)))
    for wid, why in skipped:
        output.print_md("- Wall {} : {}".format(wid, why))

# ---------------------------------------------------------------- 3 openings
openings = sg.collect_openings(doc)
rows = []
for o in openings:
    rows.append([
        o["id"],
        o["kind"],
        o["type_name"],
        o["level_name"],
        o["host_id"] if o["host_id"] is not None else "-",
        "{:.0f}{}".format(sg.ft_to_mm(o["width"]),
                          "" if o["width_known"] else " (guess)"),
    ])
output.print_table(rows,
                   title="Doors and windows ({})".format(len(openings)),
                   columns=["Id", "Kind", "Type", "Level", "Host wall",
                            "Width (mm)"])

# ---------------------------------------------------------------- 4 rooms
rooms = sg.collect_rooms(doc)
rows = []
for r in rooms:
    rows.append([
        r["number"],
        r["name"],
        r["level_name"],
        "{:.2f}".format(r["area_m2"]) if r["placed"] else "not placed",
    ])
output.print_table(rows, title="Rooms ({})".format(len(rooms)),
                   columns=["Number", "Name", "Level", "Area (m2)"])

# ---------------------------------------------------------------- 5 summary
n_doors = len([o for o in openings if o["kind"] == "Door"])
n_windows = len(openings) - n_doors
total_len_m = sum(sg.ft_to_mm(w["length"]) for w in walls) / 1000.0
output.print_md("## Summary")
output.print_md(
    "- Levels: **{}**\n"
    "- Walls read: **{}** (total length {:.2f} m), skipped: {}\n"
    "- Doors: **{}**, windows: **{}**\n"
    "- Rooms: **{}** ({} not placed)".format(
        len(levels), len(walls), total_len_m, len(skipped),
        n_doors, n_windows,
        len(rooms), len([r for r in rooms if not r["placed"]])))

if len(levels) < 2:
    output.print_md("**Note:** you need at least 2 levels before "
                    "Place Columns can work.")
