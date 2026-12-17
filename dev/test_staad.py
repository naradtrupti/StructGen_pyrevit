# -*- coding: utf-8 -*-
"""
Tests for lib/sg_staad.py, no Revit needed.

Run from the folder that holds StructGen.extension and dev:
    python dev/test_staad.py
Prints "All STAAD checks passed." and writes dev/sample_9x6.std (+ mapping, csv)
so you can open the sample in STAAD.Pro and see that it reads without errors.

Test model = the README model: 9 x 6 m, 2 levels (0 and 3 m), 3 rooms.
    y=6000  C007 ---- C008 ---- C009
             |         |         |
    y=3000  C004      C005 ---- C006
             |         |         |
    y=0     C001 ---- C002 ---- C003
           x=0      x=4500    x=9000
"""
from __future__ import division, print_function

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "StructGen.extension", "lib"))

import sg_staad  # noqa: E402

GRID = {
    "C001": (0, 0), "C002": (4500, 0), "C003": (9000, 0),
    "C004": (0, 3000), "C005": (4500, 3000), "C006": (9000, 3000),
    "C007": (0, 6000), "C008": (4500, 6000), "C009": (9000, 6000),
}
BEAM_LINES = [("C001", "C002"), ("C002", "C003"), ("C003", "C006"), ("C006", "C009"),
              ("C009", "C008"), ("C008", "C007"), ("C007", "C004"), ("C004", "C001"),
              ("C002", "C005"), ("C005", "C008"), ("C005", "C006")]


def make_columns():
    cols = []
    for i, cid in enumerate(sorted(GRID)):
        x, y = GRID[cid]
        cols.append({"cid": cid, "sg": cid + "-L1", "x": x, "y": y, "z0": 0.0,
                     "z1": 3000.0, "b": 230.0, "h": 300.0, "eid": 100 + i, "uid": "c%d" % i})
    return cols


def make_beams():
    beams = []
    n = 0
    for level, z in ((1, 0.0), (2, 3000.0)):
        for c1, c2 in BEAM_LINES:
            n += 1
            bid = "B%03d" % n
            beams.append({"bid": bid, "sg": "%s-L%d" % (bid, level), "c1": c1, "c2": c2,
                          "z": z, "b": 230.0, "h": 450.0, "eid": 200 + n, "uid": "b%d" % n})
    return beams


def wall(p1, p2, z0, z1, t=230.0, eid=0):
    return {"x1": p1[0], "y1": p1[1], "x2": p2[0], "y2": p2[1], "t": t,
            "z0": z0, "z1": z1, "eid": eid}


def make_walls():
    ws = [
        wall((0, 0), (9000, 0), 0, 3000, eid=301),
        wall((9000, 0), (9000, 6000), 0, 3000, eid=302),
        wall((9000, 6000), (0, 6000), 0, 3000, eid=303),
        wall((0, 6000), (0, 0), 0, 3000, eid=304),
        wall((4500, 0), (4500, 6000), 0, 3000, eid=305),
        wall((4500, 3000), (9000, 3000), 0, 3000, t=115.0, eid=306),
        # 1 m parapet on the roof along the front, only from x = 0 to 6000
        wall((0, 0), (6000, 0), 3000, 4000, eid=307),
    ]
    return ws


def close(a, b, tol=1e-6):
    return abs(a - b) <= tol


def expand(tokens):
    """'1 TO 4' '7' -> [1, 2, 3, 4, 7]."""
    out = []
    i = 0
    while i < len(tokens):
        if i + 2 < len(tokens) and tokens[i + 1] == "TO":
            out.extend(range(int(tokens[i]), int(tokens[i + 2]) + 1))
            i += 3
        else:
            out.append(int(tokens[i]))
            i += 1
    return out


def logical_lines(text):
    """Join STAAD continuation lines (ending in ' -')."""
    out, cur = [], ""
    for line in text.splitlines():
        if line.endswith(" -"):
            cur += line[:-2] + " "
        else:
            out.append(cur + line)
            cur = ""
    return out


def test_helpers():
    assert sg_staad.num(3.0) == "3"
    assert sg_staad.num(0.23) == "0.23"
    assert sg_staad.num(-0.0) == "0"
    assert sg_staad.id_number("C012") == 12
    assert sg_staad.id_ranges([1, 2, 3, 4, 7, 9, 10]) == ["1 TO 4", "7", "9", "10"]
    lines = sg_staad.list_lines(list(range(1, 200, 2)), "PRIS YD 0.45 ZD 0.23")
    assert all(len(l) <= 79 for l in lines)
    assert all(l.endswith(" -") for l in lines[:-1])
    assert lines[-1].endswith("ZD 0.23")


def test_wall_overlap():
    w = wall((0, 0), (2000, 0), 3000, 6000)
    assert sg_staad.wall_overlap(0, 0, 4500, 0, w, 50, 100) == (0.0, 2000.0)
    # beam drawn the other way: distances are from its own start
    assert sg_staad.wall_overlap(4500, 0, 0, 0, w, 50, 100) == (2500.0, 4500.0)
    # wall 500 mm away from the beam line
    assert sg_staad.wall_overlap(0, 500, 4500, 500, w, 50, 100) is None
    # wall across the beam
    cross = wall((2000, -1000), (2000, 1000), 0, 3000)
    assert sg_staad.wall_overlap(0, 0, 4500, 0, cross, 50, 100) is None


def test_model():
    model = sg_staad.build_model(make_columns(), make_beams(), make_walls(),
                                 {"zone": "III"}, project="Test 9x6")
    assert model["warnings"] == [], model["warnings"]
    assert [round(z) for z in model["levels_mm"]] == [0, 3000]
    assert len(model["nodes"]) == 18
    assert model["supports"] == list(range(1001, 1010))
    assert model["readable_numbers"]

    cols = [m for m in model["members"] if m["kind"] == "COL"]
    beams = [m for m in model["members"] if m["kind"] == "BEAM"]
    assert sorted(m["no"] for m in cols) == list(range(1001, 1010))
    assert sorted(m["no"] for m in beams) == list(range(10001, 10012)) + list(range(20012, 20023))
    c5 = [m for m in cols if m["no"] == 1005][0]
    assert (c5["i"], c5["j"]) == (1005, 2005)
    assert close(c5["YD"], 0.23) and close(c5["ZD"], 0.30)
    b12 = [m for m in beams if m["no"] == 20012][0]          # C001-C002 at level 2
    assert (b12["i"], b12["j"]) == (2001, 2002)
    assert close(b12["YD"], 0.45) and close(b12["ZD"], 0.23) and close(b12["length"], 4.5)

    # Node 2009 = C009 at level 2: Revit (9000, 6000, 3000) -> STAAD (9, 3, -6)
    n = model["nodes"][2009]
    assert (n["X"], n["Y"], n["Z"]) == (9.0, 3.0, -6.0)

    # Ground storey 230 walls on plinth beams: 20 x 0.23 x (3.0 - 0.45) = 11.73 kN/m
    loads = dict(((ld["member"], ld["wall"]), ld) for ld in model["wall_loads"])
    assert close(loads[(10001, 301)]["w"], 11.73)
    assert close(loads[(10011, 306)]["w"], 20 * 0.115 * 2.55)  # 115 wall C005-C006
    # Parapet 1 m on roof beams C001-C002 (full) and C002-C003 (first 1.5 m only)
    assert close(loads[(20012, 307)]["w"], 4.6)
    p = loads[(20013, 307)]
    assert close(p["d1"], 0.0) and close(p["d2"], 1.5)

    # Seismic weight: half of ground-storey wall at roof, all of the parapet
    ww = {}
    for item in model["wall_weights"]:
        ww[item["member"]] = ww.get(item["member"], 0.0) + item["w"] * (item["d2"] - item["d1"])
    assert close(ww[20012], 11.73 / 2 * 4.5 + 4.6 * 4.5)
    assert all(m >= 20000 for m in ww)   # nothing on plinth beams

    f = model["floors"]
    assert len(f) == 1 and f[0]["roof"]
    assert close(f[0]["dl"], 0.125 * 25 + 1.5) and close(f[0]["ll"], 1.5)
    assert close(f[0]["seismic"], f[0]["dl"])     # roof LL not in seismic weight

    sz = model["seismic"]
    assert close(sz["Z"], 0.16)
    assert close(sz["Tx"], 0.09 * 3.0 / 9.0 ** 0.5)
    assert close(sz["Tz"], 0.09 * 3.0 / 6.0 ** 0.5)
    return model


def test_std(model):
    text = sg_staad.std_text(model)
    for line in text.splitlines():
        assert len(line) <= 79, line
    must = ["STAAD SPACE", "UNIT METER KN", "JOINT COORDINATES", "MEMBER INCIDENCES",
            "DEFINE MATERIAL START", "ISOTROPIC M25", "E 25000000", "MEMBER PROPERTY INDIAN",
            "CONSTANTS", "MATERIAL M25 ALL", "SUPPORTS", "1001 TO 1009 FIXED",
            "DEFINE IS1893 2016 LOAD", "ZONE 0.16 RF 3 I 1 SS 2 ST 1 DM 0.05 PX 0.09 PZ 0.11",
            "1893 LOAD X 1", "1893 LOAD Z 1", "SELFWEIGHT Y -1",
            "YRANGE 2.9 3.1 FLOAD -4.625 GY", "YRANGE 2.9 3.1 FLOAD -1.5 GY",
            "YRANGE 2.9 3.1 FLOAD 4.625", "LOAD COMB 111 0.9DL-1.5EQX",
            "PERFORM ANALYSIS", "LOAD LIST 101 TO 113", "PRINT MEMBER FORCES ALL",
            "PRINT MAXFORCE ENVELOPE NSECTION 12 ALL", "LOAD LIST 1 TO 4",
            "PRINT SUPPORT REACTION", "FINISH"]
    lines = text.splitlines()
    for m in must:
        assert m in lines, "missing line: " + m

    # Order STAAD needs inside the seismic definition
    i_def = lines.index("DEFINE IS1893 2016 LOAD")
    i_sw = lines.index("SELFWEIGHT", i_def)
    i_mw = lines.index("MEMBER WEIGHT", i_def)
    i_fw = lines.index("FLOOR WEIGHT", i_def)
    i_l1 = lines.index("LOAD 1 TITLE EQ X")
    assert i_def < i_sw < i_mw < i_fw < i_l1

    # Every member has exactly one section
    logical = logical_lines(text)
    start = logical.index("MEMBER PROPERTY INDIAN") + 1
    end = logical.index("CONSTANTS")
    seen = []
    for line in logical[start:end]:
        tokens = line.split()
        seen.extend(expand(tokens[:tokens.index("PRIS")]))
    assert sorted(seen) == sorted(m["no"] for m in model["members"])

    # Partial parapet load written with start and end distances
    assert "20013 UNI GY -4.6 0 1.5" in lines
    # Print commands come after the analysis, FINISH is last
    assert lines.index("PERFORM ANALYSIS") < lines.index("LOAD LIST 101 TO 113")
    assert lines[-1] == "FINISH"
    # 13 combinations
    assert len([l for l in lines if l.startswith("LOAD COMB")]) == 13
    return text


def test_mapping(model):
    mp = json.loads(json.dumps(sg_staad.mapping(model)))
    assert mp["members"]["1005"]["sg"] == "C005-L1"
    assert mp["members"]["20012"]["c1"] == "C001"
    assert mp["nodes"]["2005"]["col"] == "C005"
    assert mp["load_cases"]["3"] == "DL"
    assert mp["combinations"]["102"]["factors"]["1"] == 1.2
    csv = sg_staad.members_csv(model).splitlines()
    assert len(csv) == 1 + len(model["members"])
    assert csv[1].startswith("1001,C001-L1,COL,100,1001,2001,1,230,300,3,")


def test_fallback_numbering():
    cols = make_columns()
    cols[0]["cid"] = "C1000"           # too big for readable numbers
    cols[0]["sg"] = "C1000-L1"
    beams = [b for b in make_beams() if "C001" not in (b["c1"], b["c2"])]
    model = sg_staad.build_model(cols, beams, [], {})
    assert not model["readable_numbers"]
    assert sorted(model["nodes"]) == list(range(1, 19))
    assert sorted(m["no"] for m in model["members"]) == list(range(1, 9 + len(beams) + 1))


def test_bad_beam():
    beams = make_beams()
    beams.append({"bid": "B099", "sg": "B099-L2", "c1": "C001", "c2": "C777", "z": 3000.0,
                  "b": 230.0, "h": 450.0})
    model = sg_staad.build_model(make_columns(), beams, [], {})
    assert any("B099-L2" in w for w in model["warnings"])
    assert len([m for m in model["members"] if m["kind"] == "BEAM"]) == 22


def step1_readme_model():
    """The README model exactly as Place Columns / Place Beams place it,
    using the real Step 1 geometry code (sg_geometry):
      * columns from compute_column_points (extra one moved to y = 3650 by the door),
      * outer columns 230 x 450, inner 230 x 300, turned to follow their wall,
      * 11 beams at Level 2 only (no plinth beams), all walls 230 mm."""
    import math
    import sg_geometry as geo
    walls_xy = [((0, 0), (9000, 0)), ((9000, 0), (9000, 6000)),
                ((9000, 6000), (0, 6000)), ((0, 6000), (0, 0)),
                ((4500, 0), (4500, 6000)), ((4500, 3000), (9000, 3000))]
    openings = [((0, 3000), 1000), ((4500, 1500), 900), ((4500, 4500), 900),
                ((2250, 0), 1200), ((6750, 6000), 1200)]
    segs = [geo.Seg(a, b, keys=[i], thickness=230.0) for i, (a, b) in enumerate(walls_xy)]
    nodes, _, merged = geo.compute_column_points(
        segs, openings, max_span=4500.0, join_tol=300.0, merge_tol=50.0,
        clearance=150.0, min_gap=300.0, report_unit="mm")
    orient = geo.merge_collinear(segs, 50.0)
    cols = []
    for i, n in enumerate(nodes):
        a = geo.wall_direction_at(n.xy, orient, 300.0)
        rot = geo.column_rotation(a) if a is not None else 0.0
        b, h = (230.0, 450.0) if geo.is_perimeter(n.xy, orient, 600.0) else (230.0, 300.0)
        # not turned: b along X, h along Y; turned 90 deg: the other way round
        turned = int(round(math.degrees(rot))) % 180 == 90
        sx, sy = (h, b) if turned else (b, h)
        cols.append({"cid": n.name, "sg": n.name + "-L1", "x": n.xy[0], "y": n.xy[1],
                     "z0": 0.0, "z1": 3000.0, "b": sx, "h": sy, "eid": 500 + i})
    positions = dict((n.name, n.xy) for n in nodes)
    spans = geo.compute_beam_spans(merged, positions, 300.0)
    beams = [{"bid": "B%03d" % (k + 1), "sg": "B%03d-L2" % (k + 1), "c1": a, "c2": b,
              "z": 3000.0, "b": 230.0, "h": 450.0, "eid": 600 + k}
             for k, (a, b) in enumerate(spans)]
    walls = [wall(a, b, 0, 3000, eid=700 + i) for i, (a, b) in enumerate(walls_xy)]
    return cols, beams, walls


def test_step1_readme_model():
    cols, beams, walls = step1_readme_model()
    model = sg_staad.build_model(cols, beams, walls, {"zone": "III"},
                                 project="README model (Step 1)")
    assert model["warnings"] == [], model["warnings"]
    assert len(model["nodes"]) == 18 and model["supports"] == list(range(1001, 1010))
    bm = sorted(m["no"] for m in model["members"] if m["kind"] == "BEAM")
    assert bm == list(range(20001, 20012)), bm
    # Ground-storey walls stand on the foundation (no plinth beams):
    # no wall load on any beam, but half of each wall is roof seismic weight.
    assert model["wall_loads"] == []
    assert any("no plinth beam" in n for n in model["notes"])
    selfw = sum(m["YD"] * m["ZD"] * m["length"] * 25.0 for m in model["members"])
    slab = 54.0 * model["floors"][0]["dl"]
    dl = selfw + slab
    assert close(selfw, 8 * 0.23 * 0.45 * 3 * 25 + 0.23 * 0.30 * 3 * 25 + 40.5 * 0.45 * 0.23 * 25)
    assert abs(dl - 421.8) < 0.1, dl
    wall_w = sum(w["w"] * (w["d2"] - w["d1"]) for w in model["wall_weights"])
    assert abs(wall_w - 0.5 * 11.73 * 40.5) < 0.01, wall_w
    roof_w = selfw - (8 * 0.23 * 0.45 + 0.23 * 0.30) * 1.5 * 25 + slab + wall_w
    return model, dl, wall_w, roof_w


def test_bottom_slab_on_plinth():
    """Plinth beams + an SG slab at the base level: floor load at Level 1,
    walls on the plinth beams, no seismic mass at the base."""
    cols, beams, walls = step1_readme_model()
    plinth = [dict(b, bid=b["bid"], sg=b["bid"] + "-L1", z=0.0) for b in beams]
    model = sg_staad.build_model(cols, beams + plinth, walls,
                                 {"slab_thickness_by_level": {0: 150.0, 3000: 165.0}})
    base = [f for f in model["floors"] if f["base"]]
    assert len(base) == 1 and base[0]["slab_mm"] == 150.0 and base[0]["seismic"] == 0.0
    assert not base[0]["roof"] and base[0]["ll"] == 2.0
    lines = sg_staad.std_text(model).splitlines()
    assert "YRANGE -0.1 0.1 FLOAD -4.75 GY" in lines          # 0.15 x 25 + 1.0 finish
    i = lines.index("FLOOR WEIGHT")
    assert lines[i + 1].startswith("YRANGE 2.9") and not lines[i + 2].startswith("YRANGE")
    assert len(set(w["member"] for w in model["wall_loads"])) == 11   # walls on plinth beams


def extended_model():
    """README model after Place Footings has run the columns down to their
    footings (tops at -1200 and -1100 mm), with plinth beams at Level 1."""
    cols, beams, walls = step1_readme_model()
    plinth = [dict(b, sg=b["bid"] + "-L1", z=0.0) for b in beams]
    ext = [dict(c, z0=-1500.0 + (300.0 if n % 2 else 400.0)) for n, c in enumerate(cols)]
    return ext, beams + plinth, walls


def test_columns_down_to_footings():
    cols, beams, walls = extended_model()
    model = sg_staad.build_model(cols, beams, walls)
    # one foundation level (the lowest footing top), the plinth, the roof
    assert model["levels_mm"] == [-1200.0, 0.0, 3000.0], model["levels_mm"]
    # one fixed support per column line, at its own footing top
    nodes = model["nodes"]
    assert len(model["supports"]) == len(cols)
    tops = dict((c["cid"], c["z0"]) for c in cols)
    for n in model["supports"]:
        assert nodes[n]["z_mm"] == tops[nodes[n]["col"]]
    assert set(nodes[n]["z_mm"] for n in model["supports"]) == set([-1200.0, -1100.0])
    # columns split at the plinth: footing-to-plinth piece + ground storey
    colm = [m for m in model["members"] if m["kind"] == "COL"]
    assert len(colm) == 2 * len(cols)
    assert sorted(set(round(m["length"], 3) for m in colm)) == [1.1, 1.2, 3.0]
    # plinth beams are all in the model (none skipped)
    assert len([m for m in model["members"] if m["kind"] == "BEAM"]) == len(beams)
    assert not [w for w in model["warnings"] if "skipped" in w], model["warnings"]
    # no slab at the plinth: floor load at the roof only, walls on plinth beams
    assert [f["level"] for f in model["floors"]] == [3] and model["floors"][0]["roof"]
    plinth_beams = set(m["no"] for m in model["members"]
                       if m["kind"] == "BEAM" and m["level"] == 2)
    assert set(w["member"] for w in model["wall_loads"]) <= plinth_beams
    lines = sg_staad.std_text(model).splitlines()
    assert "YRANGE -0.1 0.1" not in " ".join(lines)          # nothing at the footing tops
    assert not [l for l in lines if l.startswith("YRANGE 1.1") or l.startswith("YRANGE 1.2")]
    i = lines.index("SUPPORTS")
    assert lines[i + 1].endswith("FIXED") and "1001" in lines[i + 1]

    # with a slab on the plinth beams (and the roof): load at the plinth, no seismic mass
    model = sg_staad.build_model(cols, beams, walls,
                                 {"slab_thickness_by_level": {0: 150.0, 3000: 165.0}})
    fl = dict((f["level"], f) for f in model["floors"])
    # the plinth slab is above the supports now: slab + finish + 25 % of LL is seismic mass
    assert sorted(fl) == [2, 3] and fl[2]["base"]
    assert close(fl[2]["seismic"], 0.150 * 25.0 + 1.0 + 0.25 * 2.0)
    text = sg_staad.std_text(model)
    k = text.index("FLOOR WEIGHT")
    block = text[k:text.index("LOAD 1 TITLE")]
    assert block.count("YRANGE") == 2 and "FLOAD 5.25" in block
    off = sg_staad.build_model(cols, beams, walls, {"slab_thickness_by_level": {0: 150.0, 3000: 165.0},
                                                    "plinth_in_seismic_weight": False})
    assert dict((f["level"], f) for f in off["floors"])[2]["seismic"] == 0.0
    assert not fl[2]["roof"] and fl[3]["roof"] and fl[3]["slab_mm"] == 165.0

    # columns still at Level 1 (first run): supports there, as before
    cols0, beams0, walls0 = step1_readme_model()
    plinth = [dict(b, sg=b["bid"] + "-L1", z=0.0) for b in beams0]
    model = sg_staad.build_model(cols0, beams0 + plinth, walls0)
    assert model["levels_mm"] == [0.0, 3000.0]
    assert all(model["nodes"][n]["z_mm"] == 0.0 for n in model["supports"])
    assert [f["level"] for f in model["floors"]] == [2]


if __name__ == "__main__":
    test_columns_down_to_footings()
    test_bottom_slab_on_plinth()
    test_helpers()
    test_wall_overlap()
    model = test_model()
    test_std(model)
    test_mapping(model)
    test_fallback_numbering()
    test_bad_beam()
    readme, dl, wall_w, roof_w = test_step1_readme_model()
    paths = sg_staad.save_files(readme, os.path.join(HERE, "sample_9x6.std"))
    print("README model: DL total %.1f kN, LL total %.1f kN, seismic weight W %.1f kN, "
          "V = Ah W = %.1f kN (Ah = 0.16/2 x 2.5 / 3)" % (dl, 54.0 * readme["floors"][0]["ll"], roof_w,
                                                     0.08 * 2.5 / 3.0 * roof_w))
    print("Wrote: " + ", ".join(os.path.basename(p) for p in paths))
    print("All STAAD checks passed.")
