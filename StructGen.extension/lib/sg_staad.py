# -*- coding: utf-8 -*-
"""
sg_staad.py - StructGen: turn the framing into a STAAD.Pro input file (.std)

Pure Python. Nothing from Revit is imported here, so the same file runs
  * inside pyRevit (IronPython 2.7), called by the Export STAAD button, and
  * in normal Python 3 for testing:   python dev/test_staad.py

WHAT GOES IN  (plain lists of dicts; lengths in mm; Revit axes, Z up)
  columns: {"cid": "C001", "sg": "C001-L1", "x", "y", "z0", "z1", "b", "h", "eid", "uid"}
           b = column size along Revit X, h = size along Revit Y
  beams:   {"bid": "B001", "sg": "B001-L2", "c1": "C001", "c2": "C002", "z",
            "b", "h", "eid", "uid"}
  walls:   {"x1", "y1", "x2", "y2", "t", "z0", "z1", "eid"}   (centre line, thickness)

WHAT COMES OUT
  build_model(columns, beams, walls, settings)  -> model (a dict)
  std_text(model)                               -> the .std file as text
  mapping(model)                                -> dict, saved as <name>_mapping.json
  members_csv(model)                            -> text, saved as <name>_members.csv
  save_files(model, std_path)                   -> writes all three, returns the paths

STAAD AXES  (Y up: STAAD's IS 1893 load generator does not work with SET Z UP)
  STAAD X =  Revit X
  STAAD Y =  height above the lowest column base
  STAAD Z = -Revit Y    (the minus sign keeps the axes right-handed, so the plan
                          is rotated into STAAD, not mirrored)

NUMBERING  (easy to read in STAAD)
  node   2005  = column line C005 at level 2   (level 1 = lowest)
  member 1005  = column C005 in storey 1 (level 1 to level 2)
  member 20003 = beam B003 at level 2
  If the model is too big for this (more than 9 levels, C999 or B9999),
  plain 1, 2, 3 ... numbers are used. The mapping file always has the full list.

IronPython 2.7 rules kept here: no f-strings, "from __future__ import division".
"""
from __future__ import division

import datetime
import json
import math

VERSION = "1.2"

# ----------------------------------------------------------------------------
# SETTINGS - change values here (the button lets you pick zone and roof access)
# ----------------------------------------------------------------------------
SETTINGS = {
    # Material, IS 456: M25 concrete, Fe500 steel (fy is used later, in design)
    "fck": 25.0,                # N/mm2
    "fy": 500.0,                # N/mm2
    "concrete_density": 25.0,   # kN/m3 (IS 875 Part 1)
    "poisson": 0.17,

    # Slabs are not modelled. Their weight goes on the beams as STAAD floor loads.
    "slab_thickness": 125.0,    # mm, used where a level has no SG slabs
    "slab_thickness_by_level": {},  # {level height mm: thickness mm}, filled by
                                    # Export STAAD from the slabs Place Slabs made
    "floor_finish": 1.0,        # kN/m2 floor finish (IS 875 Part 1 unit weights)
    "roof_finish": 1.5,         # kN/m2 waterproofing + screed

    # Imposed loads, IS 875 Part 2
    "floor_live": 2.0,          # kN/m2, residential rooms (Table 1)
    "roof_live": 1.5,           # kN/m2, flat roof with access; 0.75 without (Table 2)

    # Walls sitting on beams
    "masonry_density": 20.0,    # kN/m3, brick masonry with plaster
    "wall_level_tol": 300.0,    # mm, wall base/top must be this close to a beam level
    "wall_line_tol": 50.0,      # mm, added to half the wall thickness for line matching
    "min_wall_overlap": 100.0,  # mm, shorter overlaps between wall and beam are ignored

    # Seismic, IS 1893 (Part 1) 2016
    "zone": "III",              # II, III, IV or V (Table 3)
    "importance": 1.0,          # Table 8: 1.0 ordinary residential, 1.2 / 1.5 higher
    "response_reduction": 3.0,  # Table 9: 3.0 OMRF (IS 456 detailing, chosen 14 Dec);
                                #   5.0 SMRF needs IS 13920 (columns >= 300 mm).
                                #   Check the Table 9 notes for where OMRF is allowed.
    "soil_type": 2,             # 1 hard, 2 medium, 3 soft
    "damping": 0.05,
    "masonry_infill": True,     # True: Ta = 0.09 h / sqrt(d)   (cl 7.6.2 c)
                                # False: bare RC frame, Ta = 0.075 h^0.75

    # Geometry matching
    "level_tol": 50.0,          # mm, column ends closer than this are one level
    "node_snap_tol": 300.0,     # mm, beam height to column end (same as join tol)
    "plinth_in_seismic_weight": True,   # plinth slab above the supports counts in W
    "plinth_band": 2000.0,      # mm: beam levels this close above the supports are
                                # plinth level (no slab load unless an SG slab is there)

    # Sizes used only if a size cannot be read from Revit (same as sg_common)
    "default_col_b": 230.0,
    "default_col_h": 300.0,
    "default_beam_b": 230.0,
    "default_beam_h": 450.0,
}

ZONE_FACTORS = {"II": 0.10, "III": 0.16, "IV": 0.24, "V": 0.36}

# Primary load cases (number, title). Numbers are used again in the 12-2 task.
LOAD_EQX, LOAD_EQZ, LOAD_DL, LOAD_LL = 1, 2, 3, 4
LOAD_CASES = [
    (LOAD_EQX, "EQ X"),
    (LOAD_EQZ, "EQ Z"),
    (LOAD_DL, "DL"),
    (LOAD_LL, "LL"),
]

# Limit state combinations, IS 456 Table 18 and IS 1893 (Part 1) 2016 cl 6.3.4.
# Each direction is taken alone (frames are along two square directions).
COMBINATIONS = [
    (101, "1.5(DL+LL)", {LOAD_DL: 1.5, LOAD_LL: 1.5}),
    (102, "1.2(DL+LL+EQX)", {LOAD_DL: 1.2, LOAD_LL: 1.2, LOAD_EQX: 1.2}),
    (103, "1.2(DL+LL-EQX)", {LOAD_DL: 1.2, LOAD_LL: 1.2, LOAD_EQX: -1.2}),
    (104, "1.2(DL+LL+EQZ)", {LOAD_DL: 1.2, LOAD_LL: 1.2, LOAD_EQZ: 1.2}),
    (105, "1.2(DL+LL-EQZ)", {LOAD_DL: 1.2, LOAD_LL: 1.2, LOAD_EQZ: -1.2}),
    (106, "1.5(DL+EQX)", {LOAD_DL: 1.5, LOAD_EQX: 1.5}),
    (107, "1.5(DL-EQX)", {LOAD_DL: 1.5, LOAD_EQX: -1.5}),
    (108, "1.5(DL+EQZ)", {LOAD_DL: 1.5, LOAD_EQZ: 1.5}),
    (109, "1.5(DL-EQZ)", {LOAD_DL: 1.5, LOAD_EQZ: -1.5}),
    (110, "0.9DL+1.5EQX", {LOAD_DL: 0.9, LOAD_EQX: 1.5}),
    (111, "0.9DL-1.5EQX", {LOAD_DL: 0.9, LOAD_EQX: -1.5}),
    (112, "0.9DL+1.5EQZ", {LOAD_DL: 0.9, LOAD_EQZ: 1.5}),
    (113, "0.9DL-1.5EQZ", {LOAD_DL: 0.9, LOAD_EQZ: -1.5}),
]

LINE_WIDTH = 70  # STAAD reads 79 characters per line; stay well below


# ----------------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------------
def num(value, decimals=4):
    """Number as short text: 3.0 -> '3', 0.2300 -> '0.23', -0.0 -> '0'."""
    text = ("%." + str(decimals) + "f") % value
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in ("-0", "", "-"):
        text = "0"
    return text


def id_number(tag):
    """'C012' -> 12, 'B105' -> 105. None if there are no digits."""
    digits = "".join([ch for ch in tag if ch.isdigit()])
    if not digits:
        return None
    return int(digits)


def cluster(values, tol):
    """Group sorted values that are within tol of each other. Returns group means."""
    groups = []
    for v in sorted(values):
        if groups and v - groups[-1][-1] <= tol:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [sum(g) / len(g) for g in groups]


def model_levels(columns, beams, level_tol, snap_tol):
    """Analysis levels from column ends and beam heights.

    Column bottoms lower than every beam are footing tops: once the columns
    run down to their footings, each one stops at its own footing. They share
    one foundation level (the lowest of them) and each support node keeps its
    own height. Beams at a height where no column ends (plinth beams on
    columns that run down to the footings) add a level, so the columns get a
    node there. Returns (levels, bottoms) with bottoms = {column line: z}."""
    beam_z = [b["z"] for b in beams]
    low_beam = min(beam_z) if beam_z else None
    heights = [c["z1"] for c in columns]
    bottoms = {}
    for c in columns:
        z = c["z0"]
        if low_beam is not None and z < low_beam - snap_tol:
            if c["cid"] not in bottoms or z < bottoms[c["cid"]]:
                bottoms[c["cid"]] = z
        else:
            heights.append(z)
    if bottoms:
        heights.append(min(bottoms.values()))
    levels = cluster(heights, level_tol)
    extra = [z for z in beam_z
             if nearest_index(levels, z, snap_tol) is None and levels[0] < z < levels[-1]]
    if extra:
        levels = cluster(heights + extra, level_tol)
    return levels, bottoms


def nearest_index(levels, z, tol):
    """Index of the level closest to z, or None if none is within tol."""
    best_i, best_d = None, None
    for i, lv in enumerate(levels):
        d = abs(lv - z)
        if d <= tol and (best_d is None or d < best_d):
            best_i, best_d = i, d
    return best_i


def id_ranges(ids):
    """[1,2,3,4,7,9,10] -> ['1 TO 4', '7', '9', '10'] (only true runs use TO)."""
    ids = sorted(set([int(i) for i in ids]))
    out = []
    i = 0
    while i < len(ids):
        j = i
        while j + 1 < len(ids) and ids[j + 1] == ids[j] + 1:
            j += 1
        if j - i >= 2:
            out.append("%d TO %d" % (ids[i], ids[j]))
        else:
            for k in ids[i:j + 1]:
                out.append(str(k))
        i = j + 1
    return out


def list_lines(ids, tail):
    """Member/joint list followed by a command, e.g. '1 TO 9 PRIS YD 0.23 ZD 0.3'.

    A long list is written as several complete lines, each repeating the command.
    No ' -' continuation is used: STAAD.Pro 2026 stopped on a property line
    that was wrapped between PRIS and its values.
    """
    room = LINE_WIDTH - len(tail) - 1
    lines = []
    cur = ""
    for t in id_ranges(ids):          # "5 TO 9" is one piece, never split
        if cur and len(cur) + 1 + len(t) > room:
            lines.append(cur + " " + tail)
            cur = t
        elif cur:
            cur = cur + " " + t
        else:
            cur = t
    if cur:
        lines.append(cur + " " + tail)
    return lines


def ascii_only(text):
    return "".join([ch if 32 <= ord(ch) < 127 else "_" for ch in text])


# ----------------------------------------------------------------------------
# Wall on beam matching
# ----------------------------------------------------------------------------
def wall_overlap(ax, ay, bx, by, wall, line_tol, min_overlap):
    """Part of beam A->B that lies under / along this wall.

    Returns (d1, d2): distances in mm from beam end A, or None if the wall
    is not along this beam.
    """
    wx = wall["x2"] - wall["x1"]
    wy = wall["y2"] - wall["y1"]
    wl = math.hypot(wx, wy)
    bl = math.hypot(bx - ax, by - ay)
    if wl < 1.0 or bl < 1.0:
        return None
    ux, uy = wx / wl, wy / wl
    tol = wall["t"] / 2.0 + line_tol

    def off_line(px, py):
        return abs((px - wall["x1"]) * uy - (py - wall["y1"]) * ux)

    if off_line(ax, ay) > tol or off_line(bx, by) > tol:
        return None
    # positions of the beam ends measured along the wall
    ta = (ax - wall["x1"]) * ux + (ay - wall["y1"]) * uy
    tb = (bx - wall["x1"]) * ux + (by - wall["y1"]) * uy
    lo = max(min(ta, tb), 0.0)
    hi = min(max(ta, tb), wl)
    if hi - lo < min_overlap:
        return None
    if ta <= tb:
        d1, d2 = lo - ta, hi - ta
    else:
        d1, d2 = ta - hi, ta - lo
    d1 = max(0.0, min(bl, d1))
    d2 = max(0.0, min(bl, d2))
    return d1, d2


# ----------------------------------------------------------------------------
# Build the analysis model
# ----------------------------------------------------------------------------
def build_model(columns, beams, walls, settings=None, project="StructGen"):
    s = dict(SETTINGS)
    if settings:
        s.update(settings)
    if s["zone"] not in ZONE_FACTORS:
        raise ValueError("Seismic zone must be II, III, IV or V, not %r" % s["zone"])
    warnings = []
    notes = []

    if not columns:
        raise ValueError("No StructGen columns found. Run Place Columns first.")

    # 1. Levels = distinct column end and beam heights. Level 1 is the lowest
    #    (the footing tops once the columns run down to the footings).
    levels, bottoms = model_levels(columns, beams, s["level_tol"], s["node_snap_tol"])
    base = levels[0]

    # 2. Plan position of each column line (Cxxx is the same spot on every floor)
    plan = {}
    for c in columns:
        p = plan.get(c["cid"])
        if p is None:
            plan[c["cid"]] = (c["x"], c["y"])
        else:
            gap = math.hypot(p[0] - c["x"], p[1] - c["y"])
            if gap > 10.0:
                warnings.append("%s is %.0f mm away from %s below it. The first "
                                "position was used." % (c["sg"], gap, c["cid"]))

    # 3. Column pieces, one per storey (a column over 2 storeys is split)
    node_keys = set()
    col_parts = []
    seen_col = {}
    for c in columns:
        if bottoms.get(c["cid"]) == c["z0"]:
            i = 0                       # stands on its footing
        else:
            i = nearest_index(levels, c["z0"], s["level_tol"])
        j = nearest_index(levels, c["z1"], s["level_tol"])
        if i is None or j is None or j <= i:
            warnings.append("%s: top is not above the bottom, skipped." % c["sg"])
            continue
        for k in range(i, j):
            key = (c["cid"], k)
            if key in seen_col:
                warnings.append("%s overlaps %s, skipped." % (c["sg"], seen_col[key]))
                continue
            seen_col[key] = c["sg"]
            col_parts.append((c["cid"], k, k + 1, c))
            node_keys.add((c["cid"], k))
            node_keys.add((c["cid"], k + 1))

    # 4. Beams join two column nodes at one level
    beam_parts = []
    seen_pair = {}
    for b in beams:
        k = nearest_index(levels, b["z"], s["node_snap_tol"])
        if k is None:
            warnings.append("%s: no column ends at this height, skipped." % b["sg"])
            continue
        if b["c1"] == b["c2"]:
            warnings.append("%s: both ends on %s, skipped." % (b["sg"], b["c1"]))
            continue
        a, e = (b["c1"], k), (b["c2"], k)
        missing = [key[0] for key in (a, e) if key not in node_keys]
        if missing:
            warnings.append("%s: column %s does not reach level %d, skipped."
                            % (b["sg"], ", ".join(missing), k + 1))
            continue
        pair = tuple(sorted([a, e]))
        if pair in seen_pair:
            warnings.append("%s repeats %s, skipped." % (b["sg"], seen_pair[pair]))
            continue
        seen_pair[pair] = b["sg"]
        beam_parts.append((a, e, k, b))

    # 5. Numbers
    col_no = dict([(cid, id_number(cid)) for cid in plan])
    readable = (len(levels) <= 9
                and all([n is not None and 1 <= n <= 999 for n in col_no.values()])
                and len(set(col_no.values())) == len(col_no))
    if readable:
        node_no = dict([(key, (key[1] + 1) * 1000 + col_no[key[0]]) for key in node_keys])
    else:
        ordered = sorted(node_keys, key=lambda kk: (kk[1], kk[0]))
        node_no = dict([(key, n + 1) for n, key in enumerate(ordered)])

    member_numbers = []
    if readable:
        for cid, i, j, c in col_parts:
            member_numbers.append((i + 1) * 1000 + col_no[cid])
        for a, e, k, b in beam_parts:
            n = id_number(b["bid"])
            if n is None or not (1 <= n <= 9999):
                member_numbers = None
                break
            member_numbers.append((k + 1) * 10000 + n)
        if member_numbers is not None and len(set(member_numbers)) != len(member_numbers):
            member_numbers = None
    else:
        member_numbers = None
    members_readable = member_numbers is not None
    if member_numbers is None:
        member_numbers = list(range(1, len(col_parts) + len(beam_parts) + 1))
        notes.append("Members are numbered 1, 2, 3 ... (see the mapping file).")
    if not readable:
        notes.append("Nodes are numbered 1, 2, 3 ... (see the mapping file).")

    # 6. Node records (mm in Revit axes, metres in STAAD axes)
    def node_z(key):
        cid, k = key
        if k == 0 and cid in bottoms:
            return bottoms[cid]         # its own footing top
        return levels[k]

    nodes = {}
    for key in node_keys:
        cid, k = key
        x, y = plan[cid]
        z = node_z(key)
        nodes[node_no[key]] = {
            "no": node_no[key], "col": cid, "level": k + 1,
            "x_mm": x, "y_mm": y, "z_mm": z,
            "X": x / 1000.0, "Y": (z - base) / 1000.0, "Z": -y / 1000.0,
        }

    # 7. Member records
    members = []
    n_iter = iter(member_numbers)
    for cid, i, j, c in col_parts:
        b = c.get("b") or s["default_col_b"]
        h = c.get("h") or s["default_col_h"]
        members.append({
            "no": next(n_iter), "kind": "COL", "sg": c["sg"], "line": cid,
            "eid": c.get("eid"), "uid": c.get("uid"),
            "i": node_no[(cid, i)], "j": node_no[(cid, j)], "level": i + 1,
            "b_mm": b, "h_mm": h,
            # vertical member, beta 0: local y is along global X, local z along Z
            "YD": b / 1000.0, "ZD": h / 1000.0,
            "length": (node_z((cid, j)) - node_z((cid, i))) / 1000.0,
        })
    for a, e, k, bm in beam_parts:
        b = bm.get("b") or s["default_beam_b"]
        h = bm.get("h") or s["default_beam_h"]
        ax, ay = plan[a[0]]
        bx, by = plan[e[0]]
        members.append({
            "no": next(n_iter), "kind": "BEAM", "sg": bm["sg"], "line": bm["bid"],
            "eid": bm.get("eid"), "uid": bm.get("uid"),
            "i": node_no[a], "j": node_no[e], "level": k + 1,
            "c1": a[0], "c2": e[0],
            "b_mm": b, "h_mm": h,
            # horizontal member, beta 0: local y is vertical, so YD = depth
            "YD": h / 1000.0, "ZD": b / 1000.0,
            "length": math.hypot(bx - ax, by - ay) / 1000.0,
            "_ends": (ax, ay, bx, by), "_k": k,
        })

    # Fixed support at the bottom of every column line that starts near the base
    # (footings can sit at slightly different heights). A column starting higher
    # up stands on a beam and is not a support.
    lowest = {}
    for cid, k in node_keys:
        if cid not in lowest or k < lowest[cid]:
            lowest[cid] = k
    supports = sorted([node_no[(cid, k)] for cid, k in lowest.items()
                       if levels[k] - base <= s["plinth_band"]])

    # 8. Walls: gravity load on the beam under the wall; for seismic weight,
    #    half the wall goes to the beam under it and half to the beam over it
    #    (all of it to the beam under it if nothing is above, e.g. a parapet).
    beam_members = [m for m in members if m["kind"] == "BEAM"]
    wall_loads = []      # gravity, case DL
    wall_weights = []    # seismic weight
    no_beam_under = []   # walls standing on the base level (no plinth beam)
    wall_problems = []
    tol = s["wall_level_tol"]
    for w in walls:
        kb = nearest_index(levels, w["z0"], tol)
        kt = nearest_index(levels, w["z1"], tol)
        if kb is None:
            wall_problems.append("Wall %s: base is not at a beam level, no load "
                                 "taken." % w.get("eid"))
            continue

        def along(level_index):
            found = []
            for m in beam_members:
                if m["_k"] != level_index:
                    continue
                ax, ay, bx, by = m["_ends"]
                ov = wall_overlap(ax, ay, bx, by, w, s["wall_line_tol"],
                                  s["min_wall_overlap"])
                if ov is not None:
                    found.append((m, ov))
            return found

        under = along(kb)
        over = along(kt) if (kt is not None and kt != kb) else []
        height = w["z1"] - w["z0"]
        deduct = max([m["h_mm"] for m, ov in over]) if over else 0.0
        clear = height - deduct
        if clear <= 0:
            continue
        udl = s["masonry_density"] * (w["t"] / 1000.0) * (clear / 1000.0)  # kN/m

        # Seismic weight shares: half under, half over. With nothing over it
        # (a parapet) the whole wall counts at the beam under it. Weight at the
        # base level (plinth beams) goes to the foundation, so it is not added.
        share_under = 0.5 if over else 1.0
        share_over = 0.5

        if not under:
            if kb == 0:
                no_beam_under.append(w.get("eid"))
            else:
                wall_problems.append("Wall %s at level %d has no beam under it; "
                                     "its load is not in STAAD." % (w.get("eid"), kb + 1))
        else:
            covered = sum([(ov[1] - ov[0]) for m, ov in under])
            wall_len = math.hypot(w["x2"] - w["x1"], w["y2"] - w["y1"])
            if covered < 0.9 * wall_len - 300.0:
                wall_problems.append("Wall %s: only %.0f of %.0f mm sits on beams."
                                     % (w.get("eid"), covered, wall_len))
            for m, ov in under:
                wall_loads.append({"member": m["no"], "w": udl, "d1": ov[0] / 1000.0,
                                   "d2": ov[1] / 1000.0, "length": m["length"],
                                   "wall": w.get("eid")})
                if kb > 0:
                    wall_weights.append({"member": m["no"], "w": udl * share_under,
                                         "d1": ov[0] / 1000.0, "d2": ov[1] / 1000.0,
                                         "length": m["length"]})
        for m, ov in over:
            wall_weights.append({"member": m["no"], "w": udl * share_over,
                                 "d1": ov[0] / 1000.0, "d2": ov[1] / 1000.0,
                                 "length": m["length"]})

    if no_beam_under:
        notes.append("%d wall(s) stand on the base level with no plinth beam: "
                     "their weight goes straight to the foundation (not in STAAD)."
                     % len(no_beam_under))
    warnings.extend(wall_problems)

    # 9. Floor loads. With SG slabs in Revit: at the levels that have them.
    #    Without: at every beam level higher than the plinth band. Top one = roof.
    slab_map = s.get("slab_thickness_by_level") or {}

    def slab_here(k):
        for z, t in slab_map.items():
            if abs(float(z) - levels[k]) <= s["level_tol"]:
                return float(t)
        return None

    beam_ks = sorted(set([m["_k"] for m in beam_members]))
    if slab_map:
        beam_levels = [k for k in beam_ks if slab_here(k) is not None]
    else:
        beam_levels = [k for k in beam_ks if levels[k] - base > s["plinth_band"]]
    upper = [k for k in beam_levels if levels[k] - base > s["plinth_band"]]
    gaps = [levels[i + 1] - levels[i] for i in range(len(levels) - 1)]
    half_band = min([0.1] + [g / 3000.0 for g in gaps])   # metres
    floors = []
    for k in beam_levels:
        roof = bool(upper) and k == upper[-1]
        slab_mm = slab_here(k) or s["slab_thickness"]
        slab = slab_mm / 1000.0 * s["concrete_density"]
        dl = slab + (s["roof_finish"] if roof else s["floor_finish"])
        ll = s["roof_live"] if roof else s["floor_live"]
        # IS 1893 Table 10: 25 % of imposed load up to 3 kN/m2, 50 % above.
        # Imposed load on the roof is not counted in seismic weight.
        frac = 0.0 if roof else (0.25 if ll <= 3.0 else 0.5)
        y = (levels[k] - base) / 1000.0
        floors.append({"level": k + 1, "base": k not in upper, "y": y, "y1": y - half_band,
                       "y2": y + half_band,
                       "roof": roof, "slab_mm": slab_mm, "dl": dl, "ll": ll, "ll_frac": frac,
                       # A bottom (plinth) slab that sits AT the supports has no seismic
                       # mass. Once the columns go down to the footings it is above the
                       # supports and is carried by the plinth beams, so it counts
                       # (IS 1893 cl 7.3.1), like the walls and beams at that level.
                       "seismic": (dl + frac * ll) if (k in upper or (
                           s["plinth_in_seismic_weight"] and y > 0.05)) else 0.0})
    if not floors:
        warnings.append("No beams above the base level, so no floor loads.")

    # 10. Seismic data, IS 1893 (Part 1) 2016
    xs = [p[0] for p in plan.values()]
    ys = [p[1] for p in plan.values()]
    dx = (max(xs) - min(xs)) / 1000.0
    dz = (max(ys) - min(ys)) / 1000.0
    h_total = (levels[-1] - base) / 1000.0

    def period(d):
        if s["masonry_infill"] and d > 0:
            return 0.09 * h_total / math.sqrt(d)
        return 0.075 * h_total ** 0.75

    seismic = {
        "zone": s["zone"], "Z": ZONE_FACTORS[s["zone"]],
        "I": s["importance"], "R": s["response_reduction"],
        "soil": s["soil_type"], "damping": s["damping"],
        "height_m": h_total, "dx_m": dx, "dz_m": dz,
        "Tx": period(dx), "Tz": period(dz),
        "period_rule": ("0.09h/sqrt(d), RC frame with masonry infill (cl 7.6.2 c)"
                        if s["masonry_infill"] else "0.075h^0.75, bare RC frame (cl 7.6.2 a)"),
    }

    for m in members:
        m.pop("_ends", None)
        m.pop("_k", None)

    return {
        "project": project,
        "date": datetime.datetime.now().strftime("%d-%b-%Y %H:%M"),
        "settings": s,
        "levels_mm": levels,
        "base_mm": base,
        "nodes": nodes,
        "members": members,
        "supports": supports,
        "wall_loads": wall_loads,
        "wall_weights": wall_weights,
        "floors": floors,
        "seismic": seismic,
        "readable_numbers": readable and members_readable,
        "warnings": warnings,
        "notes": notes,
    }


# ----------------------------------------------------------------------------
# Write the .std text
# ----------------------------------------------------------------------------
def _uni_lines(loads, direction):
    """Group full-length loads by value; partial loads get one line each.

    direction 'GY' writes gravity loads (negative = down); '' writes weights.
    """
    lines = []
    full = {}
    partial = []
    for ld in loads:
        is_full = ld["d1"] <= 0.005 and ld["d2"] >= ld["length"] - 0.005
        if is_full:
            key = round(ld["w"], 3)
            full.setdefault(key, []).append(ld["member"])
        else:
            partial.append(ld)
    for value in sorted(full):
        if direction:
            tail = "UNI %s %s" % (direction, num(-value, 3))
        else:
            tail = "UNI %s" % num(value, 3)
        lines.extend(list_lines(full[value], tail))
    for ld in sorted(partial, key=lambda q: (q["member"], q["d1"])):
        if direction:
            tail = "UNI %s %s %s %s" % (direction, num(-ld["w"], 3),
                                        num(ld["d1"], 3), num(ld["d2"], 3))
        else:
            tail = "UNI %s %s %s" % (num(ld["w"], 3), num(ld["d1"], 3), num(ld["d2"], 3))
        lines.extend(list_lines([ld["member"]], tail))
    return lines


def std_text(model):
    s = model["settings"]
    sz = model["seismic"]
    L = []
    add = L.append

    add("STAAD SPACE")
    add("* Made by StructGen Export STAAD (sg_staad %s) on %s" % (VERSION, model["date"]))
    add("* Project: %s" % ascii_only(model["project"])[:60])
    add("* Units: metre and kN. STAAD X = Revit X, Y = up, Z = minus Revit Y")
    if model["readable_numbers"]:
        add("* Node 2005 = column line C005 at level 2 (level 1 = base).")
        add("* Member 1005 = column C005, storey 1. Member 20003 = beam B003, level 2.")
    add("* Full list: the _mapping.json file next to this one.")
    add("INPUT WIDTH 79")
    add("UNIT METER KN")

    add("JOINT COORDINATES")
    for n in sorted(model["nodes"]):
        nd = model["nodes"][n]
        add("%d %s %s %s;" % (n, num(nd["X"]), num(nd["Y"]), num(nd["Z"])))

    add("MEMBER INCIDENCES")
    for m in sorted(model["members"], key=lambda q: q["no"]):
        add("%d %d %d;" % (m["no"], m["i"], m["j"]))

    # Material: Ec = 5000 sqrt(fck) N/mm2 (IS 456 cl 6.2.3.1), written in kN/m2
    ec = 5000.0 * math.sqrt(s["fck"]) * 1000.0
    mat = "M%d" % int(round(s["fck"]))
    add("DEFINE MATERIAL START")
    add("ISOTROPIC %s" % mat)
    add("E %s" % num(ec, 1))
    add("POISSON %s" % num(s["poisson"]))
    add("DENSITY %s" % num(s["concrete_density"]))
    add("ALPHA 1e-05")
    add("DAMP 0.05")
    add("TYPE CONCRETE")
    add("STRENGTH FCU %s" % num(s["fck"] * 1000.0, 1))
    add("END DEFINE MATERIAL")

    add("MEMBER PROPERTY INDIAN")
    groups = {}
    for m in model["members"]:
        key = (round(m["YD"], 4), round(m["ZD"], 4))
        groups.setdefault(key, []).append(m["no"])
    for key in sorted(groups):
        L.extend(list_lines(groups[key], "PRIS YD %s ZD %s" % (num(key[0]), num(key[1]))))

    add("CONSTANTS")
    add("MATERIAL %s ALL" % mat)

    add("SUPPORTS")
    L.extend(list_lines(model["supports"], "FIXED"))

    # Seismic definition, IS 1893 (Part 1) 2016. Weights are positive values,
    # in the order STAAD needs: self weight, member weight, floor weight.
    add("DEFINE IS1893 2016 LOAD")
    add("ZONE %s RF %s I %s SS %d ST 1 DM %s PX %s PZ %s"
        % (num(sz["Z"], 2), num(sz["R"], 2), num(sz["I"], 2), int(sz["soil"]),
           num(sz["damping"], 3), num(sz["Tx"], 3), num(sz["Tz"], 3)))
    add("SELFWEIGHT")
    if model["wall_weights"]:
        add("MEMBER WEIGHT")
        L.extend(_uni_lines(model["wall_weights"], ""))
    upper = [f for f in model["floors"] if f.get("seismic", 0.0) > 0.0]
    if upper:
        add("FLOOR WEIGHT")
        for f in upper:
            add("YRANGE %s %s FLOAD %s" % (num(f["y1"], 3), num(f["y2"], 3),
                                           num(f["seismic"], 3)))

    add("LOAD %d TITLE EQ X" % LOAD_EQX)
    add("1893 LOAD X 1")
    add("LOAD %d TITLE EQ Z" % LOAD_EQZ)
    add("1893 LOAD Z 1")

    add("LOAD %d LOADTYPE DEAD TITLE DL" % LOAD_DL)
    add("SELFWEIGHT Y -1")
    if model["wall_loads"]:
        add("MEMBER LOAD")
        L.extend(_uni_lines(model["wall_loads"], "GY"))
    if model["floors"]:
        add("FLOOR LOAD")
        for f in model["floors"]:
            add("YRANGE %s %s FLOAD %s GY" % (num(f["y1"], 3), num(f["y2"], 3),
                                              num(-f["dl"], 3)))

    add("LOAD %d LOADTYPE LIVE TITLE LL" % LOAD_LL)
    if model["floors"]:
        add("FLOOR LOAD")
        for f in model["floors"]:
            add("YRANGE %s %s FLOAD %s GY" % (num(f["y1"], 3), num(f["y2"], 3),
                                              num(-f["ll"], 3)))

    for no, title, factors in COMBINATIONS:
        add("LOAD COMB %d %s" % (no, title))
        parts = []
        for case in sorted(factors):
            parts.append("%d %s" % (case, num(factors[case], 2)))
        add(" ".join(parts))

    add("PERFORM ANALYSIS")
    # Results written into the .ANL output file, read back by Read Results:
    #   member end forces and max/min along each member for the design
    #   combinations, and support reactions for the 4 basic cases (checks).
    combos = [c[0] for c in COMBINATIONS]
    add("LOAD LIST %s" % " ".join(id_ranges(combos)))
    add("PRINT MEMBER FORCES ALL")
    add("PRINT MAXFORCE ENVELOPE NSECTION 12 ALL")
    add("LOAD LIST %s" % " ".join(id_ranges([n for n, t in LOAD_CASES])))
    add("PRINT SUPPORT REACTION")
    add("FINISH")
    return "\n".join(L) + "\n"


# ----------------------------------------------------------------------------
# Mapping files (read again in the 12-2 task to put results back on Revit)
# ----------------------------------------------------------------------------
def mapping(model):
    members = {}
    for m in model["members"]:
        rec = dict(m)
        members[str(m["no"])] = rec
    nodes = {}
    for n, nd in model["nodes"].items():
        nodes[str(n)] = nd
    udl = {}
    for ld in model["wall_loads"]:
        udl.setdefault(str(ld["member"]), []).append(
            {"w_kN_m": round(ld["w"], 3), "from_m": round(ld["d1"], 3),
             "to_m": round(ld["d2"], 3), "wall_id": ld["wall"]})
    return {
        "generator": "StructGen sg_staad %s" % VERSION,
        "project": model["project"],
        "date": model["date"],
        "units": {"std": "metre, kN", "revit_values_here": "mm"},
        "axes": "STAAD X = Revit X, STAAD Y = Revit Z - base, STAAD Z = -Revit Y",
        "base_elevation_mm": model["base_mm"],
        "levels_mm": model["levels_mm"],
        "load_cases": dict([(str(n), t) for n, t in LOAD_CASES]),
        "combinations": dict([(str(n), {"title": t, "factors": dict(
            [(str(k), v) for k, v in f.items()])}) for n, t, f in COMBINATIONS]),
        "seismic": model["seismic"],
        "floors": model["floors"],
        "supports": model["supports"],
        "nodes": nodes,
        "members": members,
        "wall_udl": udl,
        "settings": model["settings"],
        "warnings": model["warnings"],
    }


def members_csv(model):
    udl = {}
    for ld in model["wall_loads"]:
        udl[ld["member"]] = udl.get(ld["member"], 0.0) + ld["w"] * (ld["d2"] - ld["d1"])
    rows = ["staad_member,sg_id,kind,revit_id,node_i,node_j,level,b_mm,h_mm,"
            "length_m,wall_load_kN"]
    for m in sorted(model["members"], key=lambda q: q["no"]):
        rows.append("%d,%s,%s,%s,%d,%d,%d,%s,%s,%s,%s" % (
            m["no"], m["sg"], m["kind"], m.get("eid") if m.get("eid") is not None else "",
            m["i"], m["j"], m["level"], num(m["b_mm"], 0), num(m["h_mm"], 0),
            num(m["length"], 3), num(udl.get(m["no"], 0.0), 2)))
    return "\n".join(rows) + "\n"


def summary_rows(model):
    """Short table for the pyRevit output window."""
    sz = model["seismic"]
    n_col = len([m for m in model["members"] if m["kind"] == "COL"])
    n_beam = len([m for m in model["members"] if m["kind"] == "BEAM"])
    rows = [
        ["Levels", ", ".join(["L%d = %s m" % (i + 1, num((z - model["base_mm"]) / 1000.0, 3))
                              for i, z in enumerate(model["levels_mm"])])],
        ["Nodes", str(len(model["nodes"]))],
        ["Columns / beams", "%d / %d" % (n_col, n_beam)],
        ["Fixed supports", str(len(model["supports"]))],
        ["Beams with wall load", str(len(set([w["member"] for w in model["wall_loads"]])))],
    ]
    for f in model["floors"]:
        rows.append(["Level %d %s" % (f["level"], "(roof)" if f["roof"] else
                                      "(bottom slab)" if f.get("base") else ""),
                     "slab %s mm; DL %s, LL %s, seismic weight %s kN/m2"
                     % (num(f["slab_mm"], 0), num(f["dl"], 3), num(f["ll"], 3),
                        num(f["seismic"], 3))])
    rows.append(["Seismic", "Zone %s (Z %s), I %s, R %s, soil %d"
                 % (sz["zone"], num(sz["Z"], 2), num(sz["I"], 2), num(sz["R"], 2),
                    sz["soil"])])
    rows.append(["Period Tx / Tz", "%s / %s s, %s" % (num(sz["Tx"], 3), num(sz["Tz"], 3),
                                                    sz["period_rule"])])
    return rows


def save_files(model, std_path):
    """Write <name>.std, <name>_mapping.json and <name>_members.csv."""
    stem = std_path[:-4] if std_path.lower().endswith(".std") else std_path
    std_path = stem + ".std"
    map_path = stem + "_mapping.json"
    csv_path = stem + "_members.csv"
    f = open(std_path, "w")
    try:
        f.write(std_text(model))
    finally:
        f.close()
    f = open(map_path, "w")
    try:
        f.write(json.dumps(mapping(model), indent=2, sort_keys=True))
    finally:
        f.close()
    f = open(csv_path, "w")
    try:
        f.write(members_csv(model))
    finally:
        f.close()
    return std_path, map_path, csv_path
