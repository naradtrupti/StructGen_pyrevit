# StructGen

A pyRevit plugin that turns an architectural Revit model into an RCC structural frame. It exports the model to STAAD.Pro for analysis, designs the members, places rebar in Revit and creates the Bar Bending Schedule (BBS) in Excel.

## Features

- Reads levels, walls, doors and rooms from the architectural model
- Places columns (separate outer and inner sizes), beams, plinth beams and slabs
- Exports to STAAD.Pro with IS 1893 earthquake loads and 13 load combinations
- Designs isolated footings from STAAD.Pro reactions
- Designs beams, columns and slabs to IS 456
- Places real Revit rebar with a 3D view and rebar schedule
- Exports the BBS (IS 2502) to Excel
- Creates layout plans and sheets

## Requirements

- Revit 2026
- pyRevit 7.1
- STAAD.Pro (tested with STAAD.Pro 2026 Academic)
- Excel, to open the BBS

## Installation

1. Download or clone this repository.
2. In pyRevit Settings, add the folder that contains `StructGen.extension` to **Custom Extension Directories**.
3. Reload pyRevit.

## How to use

1. **Model:** Read Model → Place Columns → Place Beams → Place Plinth Beams → Place Slabs
2. **Footings:** Export STAAD → run the analysis in STAAD.Pro → Place Footings (choose Yes to extend columns)
3. **Check supports:** Export STAAD → run the analysis → Place Footings again, until the supports match the footing tops
4. **Reinforcement:** Design Members → Place Rebar → Bar Schedule (pick the same `.anl` file each time)

> **Note:** Do not run Place Columns again on a finished model. It resets the columns and breaks the link to STAAD.Pro.

## Design settings used

| Item | Value |
|---|---|
| Concrete and steel | M25, Fe500 |
| Clear cover | Beams 30 mm, columns 40 mm, slabs 20 mm, footings 50 mm |
| Seismic | Zone III, I = 1, medium soil, R = 3 (OMRF) |
| Safe bearing capacity | 250 kN/m² |

## Test results

On our test model (13 columns, 32 beams, 3 m storey height), all beams and columns passed design. The plugin placed 362 rebar sets with 2,205 bars.

## Code files

All in `StructGen.extension/lib`:

| File | Purpose |
|---|---|
| `sg_common.py`, `sg_geometry.py` | Settings, column and beam layout from walls |
| `sg_frame.py` | Reads and writes Revit elements |
| `sg_staad.py`, `sg_results.py` | Writes the `.std` file and reads STAAD.Pro results |
| `sg_slab.py`, `sg_footing.py` | Slab and footing design |
| `sg_design.py`, `sg_members.py` | Beam and column design |
| `sg_bbs.py`, `sg_xlsx.py` | Bar data, BBS rows and Excel writer |
| `sg_rebar.py`, `sg_barsrc.py` | Rebar placement and shared bar inputs |

## Challenges solved

- Added separate size options for outer and inner columns
- Fixed rebar placement in Revit after STAAD.Pro analysis
- Corrected oversized footings
- Extended columns down to reach the footings

## Limitations

- IS 13920 ductile detailing is not included. A real building in Zone III or above needs it.
- Beam bars are in one layer only
- Non-rectangular slabs and stepped or combined footings must be done by hand
- Slab on ground, chairs, lintels and stairs are not in the BBS
- No wind, drift or accidental torsion checks
- Walls are not joined with columns and beams automatically

## Status

In development. The latest fixes to Design Members, Place Rebar and Bar Schedule need to be re-tested in Revit. Slab and footing views in Layout Plans and Make Sheets are not yet confirmed.

**Results must be checked by a qualified structural engineer before use in construction.**

## Team

- **Developed by:** [Your name]
- **Team member:** Aarti Labade
- **Under the guidance of:** Suraj Narkhede
