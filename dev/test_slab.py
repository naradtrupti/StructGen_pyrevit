# -*- coding: utf-8 -*-
"""
Tests for lib/sg_slab.py, no Revit needed.
    python dev/test_slab.py      ->  "All slab checks passed."
"""
from __future__ import division, print_function

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "StructGen.extension", "lib"))
sys.path.insert(0, HERE)

import sg_slab  # noqa: E402
import test_staad  # noqa: E402  (the README model as Step 1 builds it)


def grid_model(xs, ys, skip=()):
    """Columns on a grid, beams on every grid line at 3 m, storey 0-3 m."""
    cols, pos = [], {}
    n = 0
    for j, y in enumerate(ys):
        for i, x in enumerate(xs):
            n += 1
            cid = "C%03d" % n
            pos[(i, j)] = cid
            cols.append({"cid": cid, "x": x, "y": y, "z0": 0.0, "z1": 3000.0})
    beams = []
    for j in range(len(ys)):
        for i in range(len(xs) - 1):
            beams.append((pos[(i, j)], pos[(i + 1, j)]))
    for i in range(len(xs)):
        for j in range(len(ys) - 1):
            beams.append((pos[(i, j)], pos[(i, j + 1)]))
    beams = [b for b in beams if b not in skip]
    return cols, [{"bid": "B%03d" % (k + 1), "c1": a, "c2": b, "z": 3000.0, "b": 230.0,
                   "h": 450.0} for k, (a, b) in enumerate(beams)], pos


def close(a, b, tol=1e-3):
    return abs(a - b) <= tol


def test_table():
    # Table 26 spot values and interpolation
    t = sg_slab.TABLE26
    assert t[1]["xp"][0] == 0.024 and t[9]["xp"][-1] == 0.107
    assert close(sg_slab.interp(1.05, sg_slab.RATIOS, t[1]["xn"]), 0.0345)
    assert close(sg_slab.tau_c(0.20), 0.325)
    assert sg_slab.k_slab(125) == 1.30 and close(sg_slab.k_slab(200), 1.20)


def test_readme_model():
    cols, beams, walls = test_staad.step1_readme_model()
    panels, levels = sg_slab.find_panels(cols, beams)
    assert len(panels) == 3, [p["sg"] for p in panels]
    by = dict((p["sg"], p) for p in panels)
    # Numbered from bottom-left: S1 = Living (4.5 x 6), S2 = Bed 1, S3 = Bed 2 (4.5 x 3)
    s1, s2, s3 = by["S1-L2"], by["S2-L2"], by["S3-L2"]
    assert s1["rect"] and (round(s1["lx"]), round(s1["ly"])) == (4500, 6000)
    assert sg_slab.panel_case(s1) == 7          # only the inner long edge continuous
    assert (round(s2["lx"]), round(s2["ly"])) == (3000, 4500)
    assert sg_slab.panel_case(s2) == 4 and sg_slab.panel_case(s3) == 4
    designs, thick = sg_slab.design_all(panels)
    for r in designs:
        assert r["ok"], (r["panel"]["sg"], r["fails"])
    assert thick[2] >= 125
    return designs, thick


def test_interior_and_one_way():
    # 3 x 3 grid of 3.5 m panels: the middle panel is case 1, corners case 4
    cols, beams, pos = grid_model([0, 3500, 7000, 10500], [0, 3500, 7000, 10500])
    panels, _ = sg_slab.find_panels(cols, beams)
    assert len(panels) == 9
    cases = sorted(sg_slab.panel_case(p) for p in panels)
    # Square panels: which pair of edges is "short" is arbitrary, so edge panels
    # come out as case 2 or 3; at ly/lx = 1 both have the same coefficients.
    assert cases == [1, 2, 2, 3, 3, 4, 4, 4, 4], cases
    t = sg_slab.TABLE26
    assert t[2]["xn"][0] == t[3]["xn"][0] and t[2]["xp"][0] == t[3]["xp"][0]
    # A 2 x 5 m strip: one-way
    cols, beams, pos = grid_model([0, 2000], [0, 5000])
    panels, _ = sg_slab.find_panels(cols, beams)
    r = sg_slab.design_panel(panels[0])
    assert r["type"].startswith("One-way") and r["ok"], r


def test_l_shape():
    # 3 x 2 grid with the beam between two cells left out -> one L-shaped... no:
    # leaving out one inner beam joins two cells into one 2-cell rectangle;
    # leaving out two makes an L.
    cols, beams, pos = grid_model([0, 3000, 6000], [0, 3000, 6000],
                                  skip=[(pos_key) for pos_key in []])
    # remove the beams that close the top-right cell from the left and from below
    names = dict(((c["x"], c["y"]), c["cid"]) for c in cols)
    gone = {(names[(3000, 3000)], names[(6000, 3000)]), (names[(3000, 3000)], names[(3000, 6000)])}
    beams = [b for b in beams if (b["c1"], b["c2"]) not in gone]
    panels, _ = sg_slab.find_panels(cols, beams)
    shapes = sorted(p["rect"] for p in panels)
    assert shapes == [False, True], [(p["sg"], p["corners"]) for p in panels]
    r = [sg_slab.design_panel(p) for p in panels if not p["rect"]][0]
    assert not r["ok"] and "Not rectangular" in r["type"]


def test_base_level_and_fixed_thickness():
    cols, beams, walls = test_staad.step1_readme_model()
    plinth = [dict(b, z=0.0) for b in beams]
    panels, _ = sg_slab.find_panels(cols, beams + plinth)
    assert sorted(set(p["level"] for p in panels)) == [2]          # base left out by default
    panels, _ = sg_slab.find_panels(cols, beams + plinth, include_base=True)
    assert sorted(set(p["level"] for p in panels)) == [1, 2]
    assert not [p for p in panels if p["level"] == 1][0]["roof"]
    # designed at a thickness you choose: no automatic thickening
    designs = sg_slab.design_at(panels, {1: 125.0, 2: 125.0})
    assert all(r["D"] == 125.0 for r in designs)
    assert any(not r["ok"] for r in designs)                      # 125 is too thin for S1
    designs = sg_slab.design_at(panels, {1: 200.0, 2: 200.0})
    assert all(r["ok"] for r in designs)


def test_plinth_on_extended_columns():
    """Columns run down to the footings: the plinth beams are part-way up the
    columns. Slabs at the roof only by default; with include_base the plinth
    panels come too, marked as plinth."""
    import test_staad
    cols, beams, walls = test_staad.extended_model()
    panels, _ = sg_slab.find_panels(cols, beams)
    assert panels and all(p["z"] == 3000.0 and not p["plinth"] for p in panels)
    assert all(p["roof"] for p in panels)
    both, _ = sg_slab.find_panels(cols, beams, include_base=True)
    low = [p for p in both if p["plinth"]]
    assert len(low) == len(panels) and all(p["z"] == 0.0 and not p["roof"] for p in low)
    # first run (columns at Level 1): the same answer
    c0, b0, _ = test_staad.step1_readme_model()
    plinth = [dict(b, sg=b["bid"] + "-L1", z=0.0) for b in b0]
    both0, _ = sg_slab.find_panels(c0, b0 + plinth, include_base=True)
    assert len([p for p in both0 if p["plinth"]]) == len(low)


def test_outline_to_outer_beam_face():
    """On the outside the slab runs to the outer face of the edge beam
    (115 mm past the beam line for 230 beams); shared edges stay on the line."""
    import test_staad
    cols, beams, walls = test_staad.step1_readme_model()
    panels, _ = sg_slab.find_panels(cols, beams)
    xs = [q[0] for p in panels for q in p["outline"]]
    ys = [q[1] for p in panels for q in p["outline"]]
    assert min(xs) == -115.0 and max(xs) == 9115.0 and min(ys) == -115.0 and max(ys) == 6115.0
    # the slabs meet on the inner beam line (x = 4500): no gap, no overlap
    total = sum(sg_slab.area(p["outline"]) for p in panels) / 1.0e6
    assert abs(total - 9.23 * 6.23) < 1e-6, total
    # design spans unchanged (beam lines)
    assert all(q[0] >= 0.0 for p in panels for q in p["corners"])


if __name__ == "__main__":
    test_outline_to_outer_beam_face()
    test_plinth_on_extended_columns()
    test_base_level_and_fixed_thickness()
    test_table()
    designs, thick = test_readme_model()
    test_interior_and_one_way()
    test_l_shape()
    for r in designs:
        p = r["panel"]
        print("%s  %.1f x %.1f m  D %d  %s" % (p["sg"], p["lx"] / 1000, p["ly"] / 1000,
                                             r["D"], r["type"]))
        print("    wu %.2f kN/m2; Mx+ %.2f, Mx- %.2f, My+ %.2f, My- %.2f kN m/m"
              % (r["wu"], r["moments"]["Mx_pos"], r["moments"]["Mx_neg"],
                 r["moments"]["My_pos"], r["moments"]["My_neg"]))
        print("    short bottom %s | long bottom %s | short top %s | long top %s"
              % tuple(sg_slab.bar_text(r, k) for k in ("Mx_pos", "My_pos", "Mx_neg", "My_neg")))
        d = r["deflection"]
        print("    l/d %.1f <= %.1f (basic %d x kt %.2f); shear %.2f <= %.2f N/mm2"
              % (d["l_over_d"], d["allowed"], d["basic"], d["kt"], r["shear"]["tau_v"],
                 r["shear"]["k_tau_c"]))
    print("Level thickness:", thick)
    print("All slab checks passed.")
