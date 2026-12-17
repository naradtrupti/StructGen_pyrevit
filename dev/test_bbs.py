# -*- coding: utf-8 -*-
"""Checks for lib/sg_bbs.py (bar bending schedule) and lib/sg_xlsx.py.
Run:  python dev/test_bbs.py"""
from __future__ import print_function, division
import os
import sys
import zipfile
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "StructGen.extension", "lib"))
sys.path.insert(0, HERE)
import sg_bbs as B
import sg_members as SM
import sg_footing
import sg_xlsx
import test_members as TM

S = dict(B.SETTINGS)


def close(a, b, tol=1e-6):
    assert abs(a - b) <= tol, (a, b)


def test_rules():
    close(B.ld(12, S), 0.87 * 500 * 12 / (4 * 2.24))            # 582.6 = 48.5d
    close(B.unit_weight(12), 0.888, 0.001)                       # 12 mm = 0.888 kg/m
    # stirrup 170 x 390, 8 mm: 2(560) + 2x80 - 3x16 - 2x24 = 1184 -> 1190
    close(B.cut_length("Stirrup", 170, 390, 0, 8, S), 1184.0)
    close(B.cut_length("L-bar", 3000, 300, 0, 12, S), 3276.0)    # one 90 deg bend: -2d
    close(B.cut_length("U-bar", 3000, 300, 300, 12, S), 3552.0)  # two bends
    close(B.cut_length("Link", 150, 0, 0, 8, S), 262.0)          # 150 + 160 - 48
    # leg: 582.6 - 190 straight - 96 for the bend = 296.6 -> 300 (> 12d = 144)
    assert B.leg_for(12, 190, S) == (300.0, False)
    assert B.leg_for(12, 410, S) == (150.0, False)               # 12d governs, rounded up
    assert B.leg_for(16, 190, S, cap=370) == (370.0, True)       # does not fit: flagged
    b = B.bar("x", "m", "t", 12, "Straight", 15000, None, None, 2, S)
    assert "lap" in b["note"] and b["length_one"] == 15000 + 590     # one lap of Ld
    assert b["lap_mm"] == 590 and b["cut"] == 15000
    close(b["kg"], 2 * 15.59 * 144 / 162.0, 1e-6)


def model():
    mp = TM.readme_mapping()
    trib, odd = SM.tributary(mp)
    forces = TM.fake_forces(mp, trib)
    beams, cols, info = SM.design_all(mp, forces)
    return mp, beams, cols


def test_beam_lines():
    mp, beams, cols = model()
    lines = B.beam_lines(mp)
    # README model: 9 x 6 box, inner walls x = 4500 and y = 3000 (x 4500-9000), the
    # left wall split by the door column: lines = bottom (2 spans), top (2), left (2),
    # right (2), x=4500 (2), y=3000 (1)
    assert sorted([len(l) for l in lines]) == [1, 2, 2, 2, 2, 2], [len(l) for l in lines]
    assert sum([len(l) for l in lines]) == 11
    rows, notes = B.beam_rows(mp, beams)
    assert not notes, notes
    tops = [r for r in rows if r["mark"].endswith("-T")]
    assert len(tops) == 6 and all([r["n"] == 2 and r["shape"] == "U-bar" for r in tops])
    # a 9 m line ending in 450 columns: to the far faces less 40 cover:
    # 9000 + 2 x (450/2 - 40) = 9370; 12d legs (150) as 410 mm straight anchors well
    nine = [r for r in tops if r["A"] > 8000]
    assert len(nine) == 2 and all([r["A"] == 9370 and r["B"] == 150 for r in nine])
    st = [r for r in rows if "-S" in r["mark"]]
    assert len(st) == 11 and all([r["shape"] == "Stirrup" and r["A"] == 170 and r["B"] == 390
                                  for r in st])
    bottoms = [r for r in rows if "-B" in r["mark"]]
    assert len(bottoms) == 11


def test_columns_and_footings():
    mp, beams, cols = model()
    # footings from fake reactions are not needed: a record by hand
    at = dict((n["col"], n) for n in mp["nodes"].values() if n["level"] == 1)
    rec = {"footings": [{"mark": "F1", "col": c, "joint": 0, "Lx": 1500.0, "Ly": 1300.0,
                         "x": at[c]["x_mm"], "y": at[c]["y_mm"],
                         "D": 400.0, "cx": 450, "cy": 230, "top_z": 0.0,
                         "bars": {"X": {"dia": 10.0, "spacing": 150.0, "n": 9, "ld": 485.0,
                                        "ld_avail": 475.0},
                                  "Y": {"dia": 10.0, "spacing": 200.0, "n": 8, "ld": 485.0,
                                        "ld_avail": 600.0},
                                  "band": {"direction": "Y", "width": 1300.0, "dia": 10.0,
                                           "spacing": 180.0}}}
                       for c in ("C001", "C002")]}
    rows, notes = B.column_rows(mp, cols, rec)
    mains = [r for r in rows if r["mark"].endswith("-M")]
    assert len(mains) == 9
    m = [r for r in mains if r["member"].startswith("C001")][0]
    # footing top 0, top 3000: vertical = 3000 - 40 + (400 - 50 - 2 x 10) = 3290
    close(m["A"], 3290.0)
    # ties from 50 above the footing to 50 below the top: ceil(2900 / pitch) + 1
    t1 = [r for r in rows if r["mark"] == m["mark"][:-2] + "-T"][0]
    pitch = [c for c in cols if c["sg"].startswith("C001")][0]["pitch"]
    assert t1["n"] == int(-(-2900 // pitch)) + 1
    assert any(["300 mm footing assumed" in n for n in notes])    # columns without a record
    ties = [r for r in rows if r["mark"].endswith("-T")]
    assert all([r["shape"] == "Stirrup" for r in ties])
    f_rows, fn = B.footing_rows(rec)
    x = [r for r in f_rows if r["mark"] == "F1-X"][0]
    assert x["shape"] == "U-bar" and x["n"] == 2 * 9 and x["A"] == 1400   # ends bent up
    assert len(x["geoms"]) == 2 and x["geoms"][0]["host"] == ["footing", "C001"]
    band = [r for r in f_rows if r["mark"] == "F1-Y1"][0]
    assert band["shape"] == "Straight" and band["n"] == 2 * (int(1300 // 180) + 1)
    outer = [r for r in f_rows if r["mark"] == "F1-Y2"][0]
    assert outer["n"] == 2 * 2 * 1                                       # 100 - 50 mm a side


def test_slabs():
    mp, beams, cols = model()
    designs = B.slab_designs(mp)
    assert len(designs) == 3 and all([r["D"] == 165.0 for r in designs])
    rows, notes = B.slab_rows(designs)
    assert not notes
    marks = [r["mark"] for r in rows]
    # every panel has bottom bars both ways; shared edges get one set of top bars each
    assert len([m for m in marks if m.endswith("-B1")]) == 3
    # shared edges: S1|S2 and S1|S3 (x = 4500, split at y = 3000) and S2|S3 (y = 3000)
    assert len([m for m in marks if m.endswith("-T")]) == 3
    for r in rows:
        assert r["dia"] in (8.0, 10.0, 12.0) and r["n"] > 0 and r["cut"] > 0


def test_workbook():
    mp, beams, cols = model()
    b_rows, _ = B.beam_rows(mp, beams)
    c_rows, _ = B.column_rows(mp, cols, None)
    s_rows, _ = B.slab_rows(B.slab_designs(mp))
    groups = [("Beams", b_rows), ("Columns", c_rows), ("Slabs", s_rows), ("Footings", [])]
    path = os.path.join(tempfile.mkdtemp(), "bbs.xlsx")
    sg_xlsx.write(path, B.workbook(groups, ["a note"]))
    z = zipfile.ZipFile(path)
    names = z.namelist()
    assert "xl/workbook.xml" in names and "xl/worksheets/sheet6.xml" in names
    beams_xml = z.read("xl/worksheets/sheet2.xml").decode("utf-8")
    assert "<f>K3*L3" in beams_xml and "<f>M3*(J3+N3)/1000" in beams_xml
    assert "<f>SUM(Q3:Q" in beams_xml and "<f>SUM(M3:M" in beams_xml
    # an empty group (no footings yet) must not add up a backwards range
    empty_xml = z.read("xl/worksheets/sheet5.xml").decode("utf-8")
    assert "SUM(" not in empty_xml
    for r in b_rows + c_rows + s_rows:
        assert r["members"] * r["per_member"] == r["n"] and r["code"] in "ABCDE"
        assert abs(r["total_m"] - r["n"] * (r["cut"] + r["lap_mm"]) / 1000.0) < 1e-9
    rows, used, bold = B.summary_rows(groups)
    assert rows[-2][0] == "Wastage (%)" and rows[-2][1] == 3.0
    assert rows[-1][1].startswith("=B7*(1+$B$") and "'Beams'!Q:Q" in rows[2][1]
    assert "'Beams'!O:O" in rows[10][1]
    fb = B.bar("F1 (C1, C2, C3)", "F1-X", "t", 10, "Straight", 950, None, None, 18, S, "", None, 3)
    assert fb["members"] == 3 and fb["per_member"] == 6
    summary = z.read("xl/worksheets/sheet1.xml").decode("utf-8")
    assert "SUMIF(&apos;Beams&apos;" in summary or "SUMIF('Beams'" in summary
    tot = B.totals_by_dia(groups)
    assert abs(sum(tot.values()) - sum([r["kg"] for g, rows in groups for r in rows])) < 1e-6


def _len(p, q):
    return sum([(p[i] - q[i]) ** 2 for i in range(3)]) ** 0.5


def test_footing_levels():
    """Bars follow the footing that is really in Revit, not the STAAD support."""
    rec = {"footings": [{"col": "C001", "D": 300.0, "top_z": 0.0, "support_z": 0.0},
                        {"col": "C002", "D": 300.0, "top_z": 0.0, "support_z": 0.0},
                        {"col": "C003", "D": 300.0, "top_z": -700.0, "support_z": -700.0}]}
    notes = B.sync_footings(rec, {"C001": (-700.0, 300.0), "C002": (-700.0, 350.0),
                                  "C003": (-700.0, 300.0)})
    assert [f["top_z"] for f in rec["footings"]] == [-700.0, -700.0, -700.0]
    assert any("thickness" in n and "C002" in n for n in notes)
    assert any("supports are not at the footing tops (700 mm off under C001 and 1 more)" in n
               for n in notes)
    assert B.sync_footings({"footings": [dict(rec["footings"][2])]}, {"C003": (-700.0, 300.0)}) == []
    # nothing placed yet (Bar Schedule before Place Footings): record left alone, no noise
    r2 = {"footings": [{"col": "C001", "D": 300.0, "top_z": -700.0, "support_z": -700.0}]}
    assert B.sync_footings(r2, {}) == [] and r2["footings"][0]["top_z"] == -700.0


def test_geometry():
    """Every bar set: connected curves, normal at right angles to the bars,
    counts add up to the schedule, and the bar centre line matches A/B/C."""
    mp, beams, cols = model()
    at = dict((n["col"], n) for n in mp["nodes"].values() if n["level"] == 1)
    rec = {"footings": [{"mark": "F1", "col": c, "joint": 0, "Lx": 1300.0, "Ly": 1300.0,
                         "x": at[c]["x_mm"], "y": at[c]["y_mm"], "D": 350.0, "cx": 230,
                         "cy": 450, "top_z": 0.0,
                         "bars": {"X": {"dia": 10.0, "spacing": 150.0, "n": 9, "ld": 485.0,
                                        "ld_avail": 375.0},
                                  "Y": {"dia": 10.0, "spacing": 150.0, "n": 9, "ld": 485.0,
                                        "ld_avail": 375.0}}} for c in sorted(at)]}
    groups = [B.beam_rows(mp, beams)[0], B.column_rows(mp, cols, rec)[0],
              B.slab_rows(B.slab_designs(mp))[0], B.footing_rows(rec)[0]]
    nsets = 0
    for rows in groups:
        for r in rows:
            assert r["geoms"], r["mark"]
            assert sum([g["count"] for g in r["geoms"]]) == r["n"], r["mark"]
            for g in r["geoms"]:
                nsets += 1
                c = g["curves"]
                for a, b in zip(c, c[1:]):
                    assert a[1] == b[0], r["mark"]                     # connected
                nv = g["normal"]
                close(sum([x * x for x in nv]), 1.0, 1e-4)
                for p, q in c:
                    d = [q[i] - p[i] for i in range(3)]
                    L = _len(p, q)
                    assert L > 1.0, r["mark"]
                    assert abs(sum([d[i] * nv[i] for i in range(3)])) / L < 1e-3, r["mark"]
                total = sum([_len(p, q) for p, q in c])
                if g["style"] == "stirrup" and r["shape"] == "Stirrup":
                    # centre line = outside sizes less one bar dia each way
                    close(total, 2 * (r["A"] + r["B"]) - 4 * r["dia"], 12.0)
                    assert len(c) == 4 and c[-1][1] == c[0][0]          # closed ring
                elif r["shape"] == "Link":
                    close(total, r["A"] - r["dia"], 12.0)
                else:
                    close(total, r["A"] + (r["B"] or 0) + (r["C"] or 0), 12.0)
                assert g["host"][0] in ("beam", "column", "slab", "footing")
    assert nsets > 60


if __name__ == "__main__":
    test_footing_levels()
    test_geometry()
    test_rules()
    test_beam_lines()
    test_columns_and_footings()
    test_slabs()
    test_workbook()
    print("All BBS checks passed.")
