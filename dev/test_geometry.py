# -*- coding: utf-8 -*-
"""Check the column/beam logic on the test model WITHOUT Revit.

Run on any PC with Python:   python test_geometry.py
Numbers here are in mm (the logic works in any unit).
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "StructGen.extension", "lib"))

import sg_geometry as geo  # noqa: E402

# Test model (wall centre lines, mm)
WALLS = [
    ((0, 0), (9000, 0)),        # bottom outer wall
    ((9000, 0), (9000, 6000)),  # right outer wall
    ((9000, 6000), (0, 6000)),  # top outer wall
    ((0, 6000), (0, 0)),        # left outer wall (main door here)
    ((4500, 0), (4500, 6000)),  # inner wall between Living and bedrooms
    ((4500, 3000), (9000, 3000)),  # inner wall between Bed 1 and Bed 2
]
OPENINGS = [
    ((0, 3000), 1000),     # main door D1 on left wall
    ((4500, 1500), 900),   # door D2 Living -> Bed 1
    ((4500, 4500), 900),   # door D3 Living -> Bed 2
    ((2250, 0), 1200),     # window W1
    ((6750, 6000), 1200),  # window W2
]

SETTINGS = dict(max_span=4500.0, join_tol=300.0, merge_tol=50.0,
                clearance=150.0, min_gap=300.0, report_unit="mm")


def run(walls):
    segs = [geo.Seg(a, b, keys=[i]) for i, (a, b) in enumerate(walls)]
    nodes, warnings, merged = geo.compute_column_points(segs, OPENINGS,
                                                        **SETTINGS)
    return nodes, warnings, merged


def check(walls, label):
    nodes, warnings, merged = run(walls)
    print("== {} ==".format(label))
    for n in nodes:
        print("  {}  {:>12}  x={:7.0f}  y={:7.0f}".format(
            n.name, n.kind, n.xy[0], n.xy[1]))
    for w in warnings:
        print("  WARNING:", w)
    # The extra column on the left wall (6 m > 4.5 m) wants y=3000, but the
    # 1000 mm door is there, so it moves to the door edge + 150 mm. Both edges
    # are equally near; the tie goes to the side nearer the wall's start
    # point (the left wall is drawn top to bottom), so y = 3650.
    pts = sorted((round(n.xy[0]), round(n.xy[1])) for n in nodes)
    expected = sorted([(0, 0), (4500, 0), (9000, 0), (0, 3650), (4500, 3000),
                       (9000, 3000), (0, 6000), (4500, 6000), (9000, 6000)])
    assert pts == expected, pts
    positions = dict((n.name, n.xy) for n in nodes)
    beams = geo.compute_beam_spans(merged, positions, SETTINGS["join_tol"])
    print("  beams ({}): {}".format(len(beams), beams))
    assert len(beams) == 11, len(beams)
    print("  OK\n")


check(WALLS, "walls drawn centre line to centre line")

# Same model, but inner walls stop at the FACE of the 230 mm outer walls
# (115 mm short), and the bottom wall is drawn as two pieces.
FACE = [
    ((0, 0), (5000, 0)), ((5000, 0), (9000, 0)),
    ((9000, 0), (9000, 6000)), ((9000, 6000), (0, 6000)), ((0, 6000), (0, 0)),
    ((4500, 115), (4500, 5885)),
    ((4557, 3000), (8885, 3000)),
]
check(FACE, "inner walls stop at wall faces, bottom wall in 2 pieces")

# Long wall with no junctions: 12 m -> 3 spans of 4 m
nodes, warnings, _ = geo.compute_column_points(
    [geo.Seg((0, 0), (12000, 0))], [], **SETTINGS)
assert sorted(round(n.xy[0]) for n in nodes) == [0, 4000, 8000, 12000]
print("12 m free wall -> columns at 0, 4000, 8000, 12000: OK")
print("\nAll checks passed.")

# Grid helpers
assert geo.cluster_values([0, 4500, 4510, 9000, 120], 300) == [60.0, 4505.0, 9000.0]
assert geo.grid_letters(10) == list("ABCDEFGHJK")
assert geo.grid_letters(26)[-2:] == ["AA", "AB"]
print("grid helpers: OK")

# Grid mode on the test model: grids 1,2,3 at x=0,4500,9000 and
# A,B,C at y=0,3000,6000 (+ a grid D at y=9000 with no walls)
G = [(n, geo.Seg((x, -2000), (x, 11000))) for n, x in (("1", 0), ("2", 4500), ("3", 9000))]
G += [(n, geo.Seg((-2000, y), (11000, y))) for n, y in (("A", 0), ("B", 3000), ("C", 6000), ("D", 9000))]
wsegs = [geo.Seg(a, b) for a, b in WALLS]
gnodes, missed = geo.grid_column_points(G, wsegs, 450.0, 300.0)
refs = sorted(n.grid_ref for n in gnodes)
# A-1..C-3 = 9 crossings; (0,3000)=B-1 lies on the left wall -> column;
# total 9, D row has no walls -> none
assert len(gnodes) == 9, refs
assert "B-1" in refs and not any(r.startswith("D") for r in refs), refs
assert missed == [], missed
pos = dict((n.name, n.xy) for n in gnodes)
gb = geo.grid_beam_spans(G, pos, wsegs, 300.0, 450.0)
# B row: 1-2 has no wall under it (B-1 to B-2 is open Living room) -> no beam
assert len(gb) == 11, gb
print("grid mode: 9 columns, 11 beams, no beam across the open Living room: OK")

# Column orientation: h (300) must run along the wall
import math
segs_o = geo.merge_collinear([geo.Seg(a, b) for a, b in WALLS], 50.0)
def rot_deg(xy):
    a = geo.wall_direction_at(xy, segs_o, 300.0)
    return round(math.degrees(geo.column_rotation(a)))
assert rot_deg((0, 3650)) == 0        # left wall runs up -> no rotation
assert rot_deg((4500, 0)) == 90       # T on bottom wall -> follow bottom wall
assert rot_deg((9000, 3000)) == 0     # T on right wall -> follow right wall
assert rot_deg((0, 0)) == 90          # L corner: 9 m wall beats 6 m wall
print("column orientation: OK")

# Outer vs inner columns: on the test model only (4500, 3000) is inside
segs_p = [geo.Seg(a, b) for a, b in WALLS]
inner = [xy for xy in [(0, 0), (4500, 0), (9000, 0), (0, 3650), (4500, 3000),
                       (9000, 3000), (0, 6000), (4500, 6000), (9000, 6000)]
         if not geo.is_perimeter(xy, segs_p, 600.0)]
assert inner == [(4500, 3000)], inner
# L-shaped plan: the inside corner of the L is still a perimeter column
L = [((0, 0), (6000, 0)), ((6000, 0), (6000, 3000)), ((6000, 3000), (3000, 3000)),
     ((3000, 3000), (3000, 6000)), ((3000, 6000), (0, 6000)), ((0, 6000), (0, 0))]
assert geo.is_perimeter((3000, 3000), [geo.Seg(a, b) for a, b in L], 600.0)
assert geo.parse_size("230 x 450") == (230.0, 450.0)
assert geo.parse_size("230*300mm") == (230.0, 300.0)
assert geo.parse_size("abc") is None
print("outer/inner columns: OK")
