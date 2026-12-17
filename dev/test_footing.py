# -*- coding: utf-8 -*-
"""
Tests for lib/sg_footing.py (IS 456 isolated footings), no Revit/STAAD needed.
    python dev/test_footing.py      ->  "All footing checks passed."
"""
from __future__ import division, print_function

import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "StructGen.extension", "lib"))

import sg_footing  # noqa: E402


def support(col, cx, cy, dl, ll, eq=5.0, m=6.0):
    """Reactions like STAAD gives for loads 1 EQ X, 2 EQ Z, 3 DL, 4 LL."""
    return {"joint": 1000 + int(col[1:]), "col": col, "x": 0.0, "y": 0.0, "cx": cx, "cy": cy,
            "r": {1: (-eq, -2.0, 0.0, 0.0, 0.0, m),
                  2: (0.0, -2.0, -eq, -m, 0.0, 0.0),
                  3: (0.8, dl, -0.6, -0.8, 0.0, -1.2),
                  4: (0.1, ll, -0.1, -0.1, 0.0, -0.2)}}


def test_hand_check():
    """Square footing, axial load only: compare with a hand calculation."""
    sup = support("C005", 300.0, 300.0, 400.0, 100.0, eq=0.0, m=0.0)
    for k in (1, 2):
        sup["r"][k] = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    sup["r"][3] = (0.0, 400.0, 0.0, 0.0, 0.0, 0.0)
    sup["r"][4] = (0.0, 100.0, 0.0, 0.0, 0.0, 0.0)
    r = sg_footing.design_footing(sup, {"sbc": 250.0})
    # area >= 1.1 x 500 / 250 = 2.2 m2 -> 1.5 m side (2.25 m2), 50 mm steps
    assert (r["Lx"], r["Ly"]) == (1500.0, 1500.0), (r["Lx"], r["Ly"])
    # qu = 1.5 x 500 / 2.25 = 333.3 kN/m2 (combination 101 governs)
    assert abs(r["qu"] - 333.33) < 0.1 and r["qu_case"] == "1.5(DL+LL)"
    # bending at the face: 333.3 x 1.5 x 0.6^2 / 2 = 90 kN m
    assert abs(r["steel"]["X"]["mu"] - 90.0) < 0.1
    # punching shear must pass at the chosen depth, and fail 50 mm thinner
    assert r["punching"]["tau_v"] <= r["punching"]["allowed"]
    thinner = sg_footing._check_depth(sup, r["Lx"], r["Ly"], r["qu"], r["D"] - 50.0,
                                      dict(sg_footing.sg_staad.SETTINGS, **sg_footing.SETTINGS))
    assert thinner["fails"] or r["D"] == sg_footing.SETTINGS["min_depth"]
    assert r["ok"], r["fails"]
    return r


def test_moment_grows_footing():
    plain = sg_footing.design_footing(support("C001", 230.0, 450.0, 60.0, 10.0, m=0.0))
    big_m = sg_footing.design_footing(support("C001", 230.0, 450.0, 60.0, 10.0, m=25.0))
    assert big_m["Lx"] * big_m["Ly"] > plain["Lx"] * plain["Ly"]
    # sides in 50 mm steps, projections within 25 mm of each other
    assert plain["Lx"] % 50 == 0 and plain["Ly"] % 50 == 0
    assert abs((plain["Ly"] - 450.0) - (plain["Lx"] - 230.0)) <= 50.0
    assert "band" in plain["bars"]           # rectangular -> central band


def test_partial_contact_with_eq():
    """Big EQ moment on a light column: part of the base may lift under EQ,
    but the load must stay in the middle half and the effective-area pressure
    within 1.25 SBC."""
    r = sg_footing.design_footing(support("C001", 230.0, 450.0, 40.0, 6.0, eq=6.0, m=10.0))
    s = dict(sg_footing.sg_staad.SETTINGS, **sg_footing.SETTINGS)
    h = s["depth"] / 1000.0
    lifted = False
    for name, f, eq in sg_footing.SERVICE:
        P, Mx, Mz = sg_footing.base_loads(r["support"]["r"], f, h)
        q, full, ex, ey = sg_footing.pressures(P, Mx, Mz, r["Lx"] / 1000.0, r["Ly"] / 1000.0,
                                               s["self_weight_allowance"])
        if eq:
            assert ex <= 0.25 * r["Lx"] / 1000.0 + 1e-9 and ey <= 0.25 * r["Ly"] / 1000.0 + 1e-9
            assert q <= 1.25 * s["sbc"] + 1e-6
            lifted = lifted or not full
        else:
            assert full
    assert lifted, "this case should lift part of the base under EQ"
    assert r["Lx"] < 2500 and r["Ly"] < 2500, (r["Lx"], r["Ly"])   # not absurd
    assert r["ok"], r["fails"]


def test_uplift_flagged():
    sup = support("C009", 230.0, 450.0, 10.0, 2.0, eq=5.0, m=6.0)
    sup["r"][1] = (-5.0, -15.0, 0.0, 0.0, 0.0, 6.0)    # EQ lifts the column
    r = sg_footing.design_footing(sup)
    assert not r["ok"] and any("pulls up" in f for f in r["fails"])


def test_marks():
    sups = [support("C%03d" % i, 230.0, 450.0, 60.0, 10.0) for i in range(1, 9)]
    sups.append(support("C009", 230.0, 300.0, 300.0, 60.0))   # interior column, more load
    designs = sg_footing.design_all(sups)
    marks = sorted(set(r["mark"] for r in designs))
    assert marks == ["F1", "F2"], marks
    light = [r for r in designs if r["support"]["col"] == "C001"][0]
    heavy = [r for r in designs if r["support"]["col"] == "C009"][0]
    assert heavy["mark"] == "F1" and light["mark"] == "F2"      # biggest first
    assert heavy["service"]["case"] == "DL+LL" and heavy["service"]["ratio"] <= 1.0
    csv = sg_footing.schedule_csv(designs).splitlines()
    assert len(csv) == 10
    return designs


def test_lever_from_support():
    """Columns down to the footings: the horizontal reaction acts at the
    footing top, so its arm to the footing base is short (lever_mm), not
    the full depth below Level 1."""
    sup = support("C002", 230.0, 450.0, 120.0, 30.0, eq=20.0, m=8.0)
    full = sg_footing.design_footing(dict(sup), {"sbc": 250.0, "depth": 1500.0})
    near = dict(sup, lever_mm=400.0)
    short = sg_footing.design_footing(near, {"sbc": 250.0, "depth": 1500.0})
    lx = sg_footing.lever_m(near, dict(sg_footing.SETTINGS))
    assert abs(lx - 0.4) < 1e-9 and abs(sg_footing.lever_m(sup, {"depth": 1500.0}) - 1.5) < 1e-9
    # same loads, smaller base moment: 1250 x 1450 x 400 drops to 1050 x 1250 x 300
    assert (full["Lx"], full["Ly"], full["D"]) == (1250.0, 1450.0, 400.0)
    assert (short["Lx"], short["Ly"], short["D"]) == (1050.0, 1250.0, 300.0)


def test_record_top_is_real_footing_top():
    """First pass: the STAAD support is at Level 1 (z = 0) but the footing is
    placed with its base `depth` below it. The record must give the top of the
    footing as placed, or the bars float above the footing in Revit."""
    sup = dict(support("C002", 230.0, 450.0, 120.0, 30.0, eq=20.0, m=8.0), z=0.0, x=0.0, y=0.0)
    designs = sg_footing.design_from([sup], 250.0, 1500.0, 0.0)
    rec = sg_footing.to_record(designs, 250.0, 1500.0, 0.0)["footings"][0]
    assert rec["top_z"] == 0.0 - 1500.0 + designs[0]["D"] and rec["support_z"] == 0.0
    # second pass: support at the footing top, both agree
    sup2 = dict(sup, z=rec["top_z"])
    d2 = sg_footing.design_from([sup2], 250.0, 1500.0, 0.0)
    rec2 = sg_footing.to_record(d2, 250.0, 1500.0, 0.0)["footings"][0]
    assert d2[0]["D"] != designs[0]["D"] or rec2["top_z"] == rec2["support_z"]


if __name__ == "__main__":
    test_lever_from_support()
    test_record_top_is_real_footing_top()
    r = test_hand_check()
    print("Hand check: %.0f x %.0f x %.0f mm, qu %.1f kN/m2, Mu %.1f kN m, X bars %s, "
          "punching %.2f <= %.2f N/mm2" % (r["Lx"], r["Ly"], r["D"], r["qu"],
                                           r["steel"]["X"]["mu"], r["bars"]["X"]["text"],
                                           r["punching"]["tau_v"], r["punching"]["allowed"]))
    test_moment_grows_footing()
    test_partial_contact_with_eq()
    test_uplift_flagged()
    designs = test_marks()
    for row in sg_footing.schedule_rows(designs)[:2]:
        print("  " + " | ".join(row))
    print("All footing checks passed.")
