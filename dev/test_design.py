# -*- coding: utf-8 -*-
"""Hand checks for lib/sg_design.py (IS 456 beams and columns).
Run:  python dev/test_design.py"""
from __future__ import print_function, division
import os
import sys
import math

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "StructGen.extension", "lib"))
import sg_design as D

S = dict(D.SETTINGS)


def close(a, b, tol):
    assert abs(a - b) <= tol, (a, b)


def test_materials():
    # Fe500 curve points (IS 456 Fig. 23A / SP 16 Table A)
    close(D.steel_stress(0.00174, 500), 347.8, 0.5)
    close(D.steel_stress(0.00226, 500), 391.3, 0.5)
    close(D.steel_stress(0.00418, 500), 435.0, 0.1)
    close(D.steel_stress(-0.01, 500), -435.0, 0.1)
    close(D.steel_stress(0.001, 500), 200.0, 1e-9)
    # Table 19, M25
    for pt, t in ((0.25, 0.36), (0.5, 0.49), (1.0, 0.64), (2.0, 0.82), (3.0, 0.92)):
        close(D.tau_c(pt, 25.0), t, 0.006)
    close(D.tau_c_max(25.0), 3.1, 1e-9)
    close(D.xu_max_ratio(500.0), 0.456, 0.001)
    # Mu,lim = 0.133 fck b d2 for Fe500 (Annex G / SP 16 Table C)
    close(D.mu_lim(230, 404, 25, 500), 0.133 * 25 * 230 * 404 ** 2 / 1e6, 0.4)


def test_beam_singly():
    # 230 x 450, d = 450 - 30 - 8 - 8 = 404; Mu = 80 kNm
    ast, asc, dbl = D.flexure_steel(80.0, 230, 404, 46, 25, 500)
    close(ast, 511.8, 1.0)
    assert asc == 0.0 and not dbl
    # bars: 3-16 = 603 (4-12 = 452 short, 5-12 does not fit in 154 mm)
    assert D.pick_bars(ast, 230 - 2 * 38, S) == (3, 16.0)
    assert not D.bars_fit(5, 12.0, 154.0, 20.0) and D.bars_fit(4, 16.0, 154.0, 20.0)


def test_beam_doubly():
    lim = D.mu_lim(230, 404, 25, 500)
    ast, asc, dbl = D.flexure_steel(lim + 30.0, 230, 404, 46, 25, 500)
    assert dbl and asc > 0
    # extra 30 kNm on lever (d - d') = 358 mm: Ast2 = 30e6 / (0.87 x 500 x 358) = 192.6
    xm = D.xu_max_ratio(500) * 404
    ast1 = 0.36 * 25 * 230 * xm / (0.87 * 500)
    fsc = D.steel_stress(0.0035 * (xm - 46) / xm, 500)
    close(asc, 30e6 / ((fsc - 0.446 * 25) * 358), 0.5)
    close(ast, ast1 + asc * (fsc - 0.446 * 25) / 435.0, 0.5)


def test_beam_design():
    r = D.design_beam(230, 450, 4500, {"hog1": 60.0, "hog2": 45.0, "sag": 40.0,
                                       "v1": 70.0, "v2": 60.0})
    assert r["status"] == "OK", r["notes"]
    # min steel 0.85 bd / fy = 0.85 x 230 x d / 500
    assert r["a_bot"] >= r["a_min"] and min(r["a_top"]) >= r["a_min"]
    assert r["a_top"][0] >= r["need_top"][0] and r["a_top"][1] >= r["need_top"][1]
    sh = r["shear"][0]
    # tau_v = 70e3 / (230 d); stirrups 2L-8: min-shear spacing 0.87x500x100.5/(0.4x230) = 475 -> 0.75d/300 governs?
    assert sh["ok"] and sh["sv"] <= 0.75 * r["d"] and sh["sv"] <= 300
    vus = (sh["tau_v"] - sh["tau_c"]) * 230 * r["d"]
    if vus > 0:
        assert sh["sv"] <= 0.87 * 500 * 2 * D.AREA(8) * r["d"] / vus + 1e-6
    txt = D.beam_text(r)
    assert txt.startswith("Bot ") and "thru" in txt and "2L-8" in txt, txt
    # too much shear for the section: tau_v > 3.1
    r = D.design_beam(230, 450, 4500, {"hog1": 60.0, "sag": 40.0, "v1": 320.0, "v2": 60.0})
    assert r["status"] == "FAIL" and "make the beam bigger" in " ".join(r["notes"])
    # deflection: 10 m simply supported span on a 450 beam fails (l/d 24.8 > 20 x kt)
    r = D.design_beam(230, 450, 10000, {"hog1": 5.0, "hog2": 5.0, "sag": 100.0, "v1": 40.0, "v2": 40.0})
    assert r["status"] == "FAIL" and "deflection" in " ".join(r["notes"])
    # torsion adds to the moment and the shear
    a = D.design_beam(230, 450, 4500, {"hog1": 30.0, "hog2": 30.0, "sag": 30.0, "v1": 50.0, "v2": 50.0})
    b = D.design_beam(230, 450, 4500, {"hog1": 30.0, "hog2": 30.0, "sag": 30.0, "v1": 50.0,
                                        "v2": 50.0, "t": 6.0}, {"design_torsion": True})
    c = D.design_beam(230, 450, 4500, {"hog1": 30.0, "hog2": 30.0, "sag": 30.0, "v1": 50.0,
                                        "v2": 50.0, "t": 6.0})
    assert c["Mt"] == 0.0 and "ignored" in " ".join(c["notes"])     # default: cl 41.1
    close(b["Mt"], 6.0 * (1 + 450 / 230) / 1.7, 1e-6)
    assert b["shear"][0]["Ve"] > a["shear"][0]["Ve"] and b["shear"][0]["sv"] <= a["shear"][0]["sv"]


def test_column_balanced_point():
    # 300 x 300, 4-16, cover to bar centre 40 + 8 + 8 = 56. Hand values (cl 38.1, 0.36/0.42 block):
    # xb = 244 x 0.0035 / 0.007675 = 111.3; C = 300.5 kN, Cs = 402 x (347.8 - 11.2) = 135.3, T = 174.8
    # Pb = 261.0 kN, Mb = 60.2 kNm
    bars_u = [94.0, 94.0, -94.0, -94.0]
    a = D.AREA(16)
    pb = D.balanced_load(300, 300, bars_u, a, S)
    close(pb, 261.0, 261.0 * 0.02)
    xb = 244 * 0.0035 / (0.0035 + 0.002 + 0.87 * 500 / 2e5)
    p, m = D.section_forces(300, 300, bars_u, a, xb, 25, 500)
    close(m, 60.2, 60.2 * 0.02)
    # far down the curve: uniform 0.002 strain -> close to Puz = 0.45 fck Ac + 0.75 fy Asc
    puz = (0.45 * 25 * (90000 - 4 * a) + 0.75 * 500 * 4 * a) / 1e3
    p_far = D.section_forces(300, 300, bars_u, a, 60 * 300, 25, 500)[0]
    close(p_far, puz, puz * 0.02)
    # capacity drops toward Puz and toward tension
    m_b = D.moment_capacity(300, 300, bars_u, a, pb, S)
    assert m_b > D.moment_capacity(300, 300, bars_u, a, 0.8 * puz, S)
    assert m_b > D.moment_capacity(300, 300, bars_u, a, 0.0, S)
    assert D.moment_capacity(300, 300, bars_u, a, puz * 1.05, S) is None


def test_column_design():
    # ground-storey column 230 x 450 (450 along X), 3 m storey
    cases = [("101", 450.0, 20.0, 8.0), ("106", 300.0, 45.0, 5.0), ("110", 120.0, 40.0, 4.0)]
    r = D.design_column(450, 230, 3000, cases)
    assert r["status"] == "OK", r["notes"]
    assert 0.8 - 1e-9 <= r["p"] <= 4.0 and r["ratio"] <= 1.0
    # 450 face: 450 - 2 x (40 + 8 + dia/2) > 300 needs a middle bar -> at least 6 bars
    assert r["n"] >= 6 and r["nx"] >= 3
    assert r["tie"] == 8.0 and r["pitch"] <= min(230, 16 * r["dia"], 300)
    # clear 2550, lex = 1.2 x 2550 = 3060 -> 230 side slender (13.3 > 12)
    assert r["detail"]["slender"]
    assert D.column_text(r).endswith("@ {:.0f}".format(r["pitch"]))
    # more load -> not less steel
    r2 = D.design_column(450, 230, 3000, [(n, 2.0 * p, 2.0 * mz, 2.0 * my) for n, p, mz, my in cases])
    assert r2["status"] == "FAIL" or r2["asc"] >= r["asc"]
    # far too much load fails
    r3 = D.design_column(300, 230, 3000, [("101", 3000.0, 50.0, 10.0)])
    assert r3["status"] == "FAIL"
    # short pedestal piece (footing to plinth) is not slender
    r4 = D.design_column(450, 230, 1200, cases)
    assert r4["status"] == "OK" and not r4["detail"]["slender"]


if __name__ == "__main__":
    test_materials()
    test_beam_singly()
    test_beam_doubly()
    test_beam_design()
    test_column_balanced_point()
    test_column_design()
    print("All design checks passed.")
