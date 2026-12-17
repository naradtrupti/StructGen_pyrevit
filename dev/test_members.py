# -*- coding: utf-8 -*-
"""Checks for lib/sg_members.py: STAAD end forces -> design actions.
Synthetic end forces are made from the same loads Export STAAD writes, so
statics must close; a flipped sign convention must be detected.
Run:  python dev/test_members.py"""
from __future__ import print_function, division
import os
import sys
import json

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "StructGen.extension", "lib"))
sys.path.insert(0, HERE)
import sg_staad
import sg_members as SM
import test_staad


def readme_mapping(slabs=None):
    cols, beams, walls = test_staad.step1_readme_model()
    model = sg_staad.build_model(cols, beams, walls,
                                 {"slab_thickness_by_level": slabs or {3000.0: 165.0}})
    return json.loads(json.dumps(sg_staad.mapping(model)))   # like the file


def fake_forces(mp, trib, flip=1.0, axial=1.0):
    """End forces in STAAD's convention (MZ_start = -M(0), MZ_end = M(L)),
    with M(0) = -0.08 W L and M(L) = -0.06 W L; columns get P, Mz, My."""
    out = {}
    for key, m in mp["members"].items():
        out[m["no"]] = {}
        for combo, c in mp["combinations"].items():
            f = c["factors"]
            fd, fl = f.get("3", 0.0), f.get("4", 0.0)
            if m["kind"] == "BEAM":
                w = SM._load_fn(m, mp, trib.get(m["no"], []), fd, fl)
                L = m["length"]
                xs, V, M, W = SM.statics(L, w, 0.0, 0.0, steps=400)
                m0, mL = -0.08 * W * L, -0.06 * W * L
                # M(L) = m0 + V1 L - (moment of the load about the end) = mL
                v1 = (mL - m0 - M[-1]) / L
                s = (0.0, flip * v1, 0.0, 0.4, 0.1, flip * (-m0))
                e = (0.0, flip * (W - v1), 0.0, -0.4, -0.1, flip * mL)
            else:
                p = 100.0 * fd + 30.0 * fl + 5.0 * len(combo)
                s = (axial * p, 2.0, 1.0, 0.0, 3.0 + fd, 12.0 + fl)
                e = (-axial * (p - 4.0), -2.0, -1.0, 0.0, 4.0, -10.0)
            out[m["no"]][int(combo)] = {m["i"]: s, m["j"]: e}
    return out


def test_tributary():
    mp = readme_mapping()
    trib, odd = SM.tributary(mp)
    assert not odd
    total = 0.0
    for no, parts in trib.items():
        m = mp["members"][str(no)]
        w = SM._load_fn(dict(m, b_mm=0.0), dict(mp, wall_udl={}), parts, 0.0, 1.0 / 2.0)
        # ll = 2.0 at the roof with access? use the floor's own ll to normalise
        ll = parts[0][5]
        total += SM.statics(m["length"], w, 0.0, 0.0, steps=400)[3] / (0.5 * ll)
    assert abs(total - 54.0) < 0.05, total          # 9 x 6 m of slab, every m2 once
    # the left beam line (x = 0) is split at the door column y = 3650: two members
    left = [no for no in trib if mp["nodes"][str(mp["members"][str(no)]["i"])]["x_mm"] == 0.0
            and mp["nodes"][str(mp["members"][str(no)]["j"])]["x_mm"] == 0.0
            and mp["members"][str(no)]["level"] == 2]
    assert len(left) == 2, left


def test_actions_close():
    mp = readme_mapping()
    trib, odd = SM.tributary(mp)
    forces = fake_forces(mp, trib)
    signs = SM.detect_signs(mp, forces, trib)
    assert signs == (1.0, 1.0, 1.0), signs
    beams, cols, info = SM.design_all(mp, forces)
    assert len(beams) == 11 and len(cols) == 9 and not info["missing"]
    for r in beams:
        m = mp["members"][str(r["member"])]
        assert r["closed"], (r["sg"], r["notes"])
        a = r["actions"]
        # 1.5(DL+LL) has the most load: hogging = 0.08 W L / 0.06 W L of that combo
        f = mp["combinations"]["101"]["factors"]
        w = SM._load_fn(m, mp, trib.get(m["no"], []), f["3"], f["4"])
        W = SM.statics(m["length"], w, 0.0, 0.0, steps=400)[3]
        assert abs(a["hog1"] - 0.08 * W * m["length"]) < 0.01 * a["hog1"] + 0.01
        assert abs(a["hog2"] - 0.06 * W * m["length"]) < 0.01 * a["hog2"] + 0.01
        assert a["sag"] > 0 and a["v1"] > 0 and a["t"] == 0.4 and r["Mt"] == 0.0
        assert r["status"] in ("OK", "CHECK", "FAIL")
    # flipped convention found and the same actions come out
    flipped = fake_forces(mp, trib, flip=-1.0, axial=-1.0)
    assert SM.detect_signs(mp, flipped, trib)[:2] == (-1.0, -1.0)
    assert SM.axial_sign(mp, flipped) == -1.0
    beams2, cols2, _ = SM.design_all(mp, flipped)
    for r1, r2 in zip(beams, beams2):
        for k in ("hog1", "hog2", "sag", "v1", "v2"):
            assert abs(r1["actions"][k] - r2["actions"][k]) < 1e-6, (k, r1["sg"])
    for c1, c2 in zip(cols, cols2):
        assert [round(x[1], 6) for x in c1["cases"]] == [round(x[1], 6) for x in c2["cases"]]
    # columns: Pu = larger end, compression +
    c = cols[0]
    assert all([pu > 0 for _, pu, _, _ in c["cases"]]) and c["status"] in ("OK", "FAIL")
    # schedules
    assert SM.to_csv(SM.beam_rows(beams)).count("\n") == 12
    assert SM.to_csv(SM.column_rows(cols)).count("\n") == 10


def test_wrong_loads_marked():
    """Forces that do not match the load model: safe-side shape, CHECK."""
    mp = readme_mapping()
    trib, odd = SM.tributary(mp)
    forces = fake_forces(mp, trib)
    bad = {}
    for no, combos in forces.items():
        bad[no] = {}
        for combo, ends in combos.items():
            bad[no][combo] = {}
            for j, t in ends.items():
                bad[no][combo][j] = tuple([1.3 * v for v in t])   # 30 % more of everything
    beams, cols, info = SM.design_all(mp, bad)
    assert all([not r["closed"] for r in beams])
    assert all([r["status"] in ("CHECK", "FAIL") for r in beams])
    assert info["notes"]


if __name__ == "__main__":
    test_tributary()
    test_actions_close()
    test_wrong_loads_marked()
    print("All member checks passed.")
