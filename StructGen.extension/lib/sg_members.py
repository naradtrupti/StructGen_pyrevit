# -*- coding: utf-8 -*-
"""
sg_members.py - StructGen: STAAD member end forces -> IS 456 design actions.

Pure Python (IronPython 2.7 + Python 3). Tested by dev/test_members.py.

STAAD prints member END forces only. Support moments and shears come
straight from them. The span (sagging) moment comes from statics along the
member:

    V(x) = V1 - integral of w,   M(x) = M(0) + V1 x - integral of w (x - xi)

with w(x) = the loads Export STAAD put on the member, times the combination
factors: self weight (b x D x 25) and wall UDL (DL), plus the floor load
spread by 45 degree lines from each rectangular slab panel (what STAAD's
FLOOR LOAD does). Two closure checks prove the load model and the sign
convention: the computed load equals V1 + V2 from STAAD, and the computed
M(L) equals STAAD's end moment. A beam that does not close is designed with
a safe-side load shape and marked CHECK.
"""
from __future__ import division
import math

import sg_slab
import sg_design

LOAD_DL, LOAD_LL = "3", "4"


# ---------------------------------------------------------------------------
# Frame and slab panels rebuilt from the mapping file
# ---------------------------------------------------------------------------
def frame_from_mapping(mp):
    nodes = mp["nodes"]
    columns, beams = [], []
    for key in sorted(mp["members"], key=lambda k: int(k)):
        m = mp["members"][key]
        ni, nj = nodes[str(m["i"])], nodes[str(m["j"])]
        if m["kind"] == "COL":
            columns.append({"cid": ni["col"], "sg": m["sg"], "x": ni["x_mm"], "y": ni["y_mm"],
                            "z0": ni["z_mm"], "z1": nj["z_mm"]})
        else:
            beams.append({"bid": m["sg"], "sg": m["sg"], "c1": ni["col"], "c2": nj["col"],
                          "z": ni["z_mm"], "b": m["b_mm"], "member": m["no"]})
    return columns, beams


def tributary(mp):
    """({member: [(t0_m, dir, a_m, half_m, q_dl, q_ll)]}, set of members on
    non-rectangular panels). The floor load on a member at distance x from
    its start is sum((dl or ll) x min(t, a - t, half)) with t = t0 + dir x."""
    columns, beams = frame_from_mapping(mp)
    floors = [f for f in mp.get("floors", [])]
    if not floors:
        return {}, set()
    base = mp["base_elevation_mm"]
    loaded = [(base + f["y"] * 1000.0, f) for f in floors]
    include_base = any([f.get("base") for f in floors])
    panels, _ = sg_slab.find_panels(columns, beams, include_base=include_base)
    nodes = mp["nodes"]
    out, odd = {}, set()
    for p in panels:
        floor = None
        for z, f in loaded:
            if abs(p["z"] - z) <= 60.0:
                floor = f
        if floor is None:
            continue
        pts = p["corners"]
        n = len(pts)
        rect = n == 4 and p.get("rect", True)
        for i in range(n):
            a, b = pts[i], pts[(i + 1) % n]
            ln = math.hypot(b[0] - a[0], b[1] - a[1])
            if ln < 1.0:
                continue
            ux, uy = (b[0] - a[0]) / ln, (b[1] - a[1]) / ln
            other = math.hypot(pts[(i + 2) % n][0] - b[0], pts[(i + 2) % n][1] - b[1])
            for bm in beams:
                if abs(bm["z"] - p["z"]) > 60.0:
                    continue
                m = mp["members"][str(bm["member"])]
                s, e = nodes[str(m["i"])], nodes[str(m["j"])]
                ts = (s["x_mm"] - a[0]) * ux + (s["y_mm"] - a[1]) * uy
                te = (e["x_mm"] - a[0]) * ux + (e["y_mm"] - a[1]) * uy
                off_s = abs((s["x_mm"] - a[0]) * uy - (s["y_mm"] - a[1]) * ux)
                off_e = abs((e["x_mm"] - a[0]) * uy - (e["y_mm"] - a[1]) * ux)
                if off_s > 5.0 or off_e > 5.0:
                    continue
                if min(ts, te) < -5.0 or max(ts, te) > ln + 5.0 or abs(te - ts) < 1.0:
                    continue
                if not rect:
                    odd.add(bm["member"])
                    continue
                out.setdefault(bm["member"], []).append(
                    (ts / 1000.0, 1.0 if te > ts else -1.0, ln / 1000.0, other / 2000.0,
                     floor["dl"], floor["ll"]))
    return out, odd


# ---------------------------------------------------------------------------
# Beam statics
# ---------------------------------------------------------------------------
def _load_fn(m, mp, trib, fd, fl, shape=None):
    """w(x) in kN/m for factors fd (DL) and fl (LL). shape overrides the
    floor part: ("uniform" | "triangle", total floor load kN)."""
    density = mp.get("settings", {}).get("concrete_density", 25.0)
    sw = m["b_mm"] * m["h_mm"] / 1.0e6 * density
    walls = mp.get("wall_udl", {}).get(str(m["no"]), [])
    L = m["length"]

    def w(x):
        v = fd * sw
        for wl in walls:
            if wl["from_m"] - 1e-9 <= x <= wl["to_m"] + 1e-9:
                v += fd * wl["w_kN_m"]
        if shape is None:
            for t0, dr, a, half, qd, ql in trib:
                t = t0 + dr * x
                h = min(t, a - t, half)
                if h > 0:
                    v += h * (fd * qd + fl * ql)
        elif shape[0] == "uniform":
            v += shape[1] / L
        else:                                        # triangle, peak at mid-span
            v += shape[1] * 4.0 / (L * L) * min(x, L - x)
        return v
    return w


def statics(L, w, v1, m0, steps=48):
    """M(x), V(x) at steps+1 points for start shear v1 and start moment m0
    (sagging +). Returns (xs, V, M, total load)."""
    h = L / steps
    xs = [i * h for i in range(steps + 1)]
    ws = [w(x) for x in xs]
    V, M = [v1], [m0]
    load = 0.0
    for i in range(steps):
        dw = 0.5 * (ws[i] + ws[i + 1]) * h
        # moment of the load on this strip about its right end (trapezoid)
        mom = h * h * (ws[i] / 3.0 + ws[i + 1] / 6.0)
        M.append(M[-1] + V[-1] * h - mom)
        load += dw
        V.append(v1 - load)
    return xs, V, M, load


def detect_signs(mp, forces, trib, combo="101"):
    """STAAD sign convention check on the gravity combination: try
    M(0) = -s MZ_start, V = sv FY and keep what closes for most beams.
    Returns (sv, sm, closed fraction)."""
    best = None
    fac = mp["combinations"][combo]["factors"]
    fd, fl = fac.get(LOAD_DL, 0.0), fac.get(LOAD_LL, 0.0)
    for sv in (1.0, -1.0):
        for sm in (1.0, -1.0):
            good = total = 0
            for key, m in mp["members"].items():
                if m["kind"] != "BEAM" or m["no"] not in forces:
                    continue
                ends = forces[m["no"]].get(int(combo))
                if not ends or m["i"] not in ends or m["j"] not in ends:
                    continue
                s, e = ends[m["i"]], ends[m["j"]]
                w = _load_fn(m, mp, trib.get(m["no"], []), fd, fl)
                xs, V, M, load = statics(m["length"], w, sv * s[1], -sm * s[5])
                total += 1
                f_ok = abs(load - sv * (s[1] + e[1])) <= max(1.0, 0.05 * load)
                m_ok = abs(M[-1] - sm * e[5]) <= max(1.0, 0.05 * max([abs(q) for q in M]))
                if f_ok and m_ok:
                    good += 1
            frac = good / total if total else 0.0
            if best is None or frac > best[2]:
                best = (sv, sm, frac)
    return best


def beam_actions(m, mp, member_forces, trib, odd, signs):
    """Design actions for one beam member over all combinations (kN, kNm)."""
    sv, sm = signs[0], signs[1]
    L = m["length"]
    act = {"hog1": 0.0, "hog2": 0.0, "sag": 0.0, "v1": 0.0, "v2": 0.0, "v_mid": 0.0, "t": 0.0}
    gov = {}
    closed = True
    shape_note = None
    for combo, ends in sorted(member_forces.items()):
        if str(combo) not in mp["combinations"] or m["i"] not in ends or m["j"] not in ends:
            continue
        fac = mp["combinations"][str(combo)]["factors"]
        fd, fl = fac.get(LOAD_DL, 0.0), fac.get(LOAD_LL, 0.0)
        s, e = ends[m["i"]], ends[m["j"]]
        v1, m1, m2 = sv * s[1], -sm * s[5], sm * e[5]
        runs = []
        known = m["no"] not in odd
        w = _load_fn(m, mp, trib.get(m["no"], []), fd, fl)
        xs, V, M, load = statics(L, w, v1, m1)
        w_staad = sv * (s[1] + e[1])
        ok = (known and abs(load - w_staad) <= max(1.0, 0.05 * abs(w_staad)) and
              abs(M[-1] - m2) <= max(1.0, 0.05 * max([abs(q) for q in M] + [1.0])))
        if ok:
            runs.append((xs, V, M))
        else:
            closed = False
            # safe side: the floor part (STAAD total minus own weight and walls) as a
            # uniform and as a mid-peak triangle; keep the worse of the two
            w0 = _load_fn(m, mp, [], fd, fl)
            base_load = statics(L, w0, 0.0, 0.0)[3]
            extra = max(w_staad - base_load, 0.0)
            for shp in ("uniform", "triangle"):
                wf = _load_fn(m, mp, [], fd, fl, (shp, extra))
                xs, V, M, _ = statics(L, wf, v1, m1)
                # end moment from STAAD, shear adjusted so M(L) = m2
                corr = (m2 - M[-1]) / L
                M = [M[i] + corr * xs[i] for i in range(len(xs))]
                V = [q + corr for q in V]
                runs.append((xs, V, M))
            shape_note = ("load on the member does not match STAAD's (V1+V2 = {:.1f} kN): "
                          "span moment from a safe-side load shape".format(w_staad))
        for xs, V, M in runs:
            n = len(xs) - 1
            cand = {"hog1": max(-M[0], 0.0), "hog2": max(-M[-1], 0.0),
                    "sag": max([max(q, 0.0) for q in M]),
                    "v1": abs(V[0]), "v2": abs(V[-1]),
                    "v_mid": max([abs(V[i]) for i in range(n // 4, 3 * n // 4 + 1)]),
                    "t": max(abs(s[3]), abs(e[3]))}
            for k, v in cand.items():
                if v > act[k] + 1e-9:
                    act[k] = v
                    gov[k] = combo
    return act, gov, closed, shape_note


# ---------------------------------------------------------------------------
# Columns
# ---------------------------------------------------------------------------
def column_cases(m, member_forces, axial_sign=1.0):
    """[(combo, Pu, Mz, My)] with Pu compression +; moments = larger end."""
    cases = []
    for combo, ends in sorted(member_forces.items()):
        if m["i"] not in ends or m["j"] not in ends:
            continue
        s, e = ends[m["i"]], ends[m["j"]]
        pu = max(axial_sign * s[0], -axial_sign * e[0])
        mz = max(abs(s[5]), abs(e[5]))
        my = max(abs(s[4]), abs(e[4]))
        cases.append((str(combo), pu, mz, my))
    return cases


def axial_sign(mp, forces, combo=101):
    """+1 if STAAD gives compression as + FX at the start of columns (the
    usual convention): checked on the gravity combination."""
    plus = minus = 0
    for m in mp["members"].values():
        if m["kind"] != "COL" or m["no"] not in forces:
            continue
        ends = forces[m["no"]].get(combo)
        if not ends or m["i"] not in ends:
            continue
        if ends[m["i"]][0] > 0:
            plus += 1
        elif ends[m["i"]][0] < 0:
            minus += 1
    return 1.0 if plus >= minus else -1.0


# ---------------------------------------------------------------------------
# Everything
# ---------------------------------------------------------------------------
def design_all(mp, forces, settings=None):
    """Design every SG beam and column member in the mapping. forces =
    sg_results.parse_member_forces(text). Returns (beams, columns, info)."""
    trib, odd = tributary(mp)
    signs = detect_signs(mp, forces, trib)
    a_sign = axial_sign(mp, forces)
    info = {"signs": signs, "axial_sign": a_sign, "missing": [], "notes": []}
    sz = mp.get("seismic") or {}
    try:
        zone_factor = float(sz.get("Z", 0.0))
    except Exception:
        zone_factor = 0.0
    if zone_factor >= 0.16:
        small = sorted(set(["%dx%d" % (m["b_mm"], m["h_mm"]) for m in mp["members"].values()
                            if m["kind"] == "COL" and min(m["b_mm"], m["h_mm"]) < 300.0]))
        info["notes"].append(
            "Seismic Zone {} (Z = {}): IS 13920 ductile detailing is required for a real "
            "building. This design is IS 456 only (R = {}): no confining ties, no capacity "
            "shear, no strong-column check.{}".format(
                sz.get("zone", ""), zone_factor, sz.get("R", ""),
                " Columns {} are under the 300 mm minimum of IS 13920.".format(", ".join(small))
                if small else ""))
    if signs is None or signs[2] < 0.5:
        info["notes"].append("Under half the beams close on 1.5(DL+LL) ({:.0f} %): the span "
                             "moments use safe-side load shapes; check the .anl units and "
                             "that it belongs to this mapping.".format(
                                 100.0 * (signs[2] if signs else 0.0)))
    beams, cols = [], []
    for key in sorted(mp["members"], key=lambda k: int(k)):
        m = mp["members"][key]
        if m["no"] not in forces:
            info["missing"].append(m["no"])
            continue
        if m["kind"] == "BEAM":
            act, gov, closed, note = beam_actions(m, mp, forces[m["no"]], trib, odd, signs)
            r = sg_design.design_beam(m["b_mm"], m["h_mm"], m["length"] * 1000.0, act, settings)
            r.update({"member": m["no"], "sg": m["sg"], "eid": m.get("eid"), "level": m["level"],
                      "actions": act, "governing": gov, "closed": closed})
            if note:
                r["notes"].append(note)
                if r["status"] == "OK":
                    r["status"] = "CHECK"
            beams.append(r)
        else:
            cases = column_cases(m, forces[m["no"]], a_sign)
            # bx = size along X (STAAD YD, bent by MZ), by = along Y (ZD, bent by MY)
            r = sg_design.design_column(m["b_mm"], m["h_mm"], m["length"] * 1000.0, cases,
                                        settings, clear_mm=_clear_height(m, mp))
            r.update({"member": m["no"], "sg": m["sg"], "eid": m.get("eid"), "level": m["level"],
                      "cases": cases})
            cols.append(r)
    return beams, cols, info


def _clear_height(m, mp):
    """Storey height minus the deepest beam framing into the top of the column."""
    top = m["j"]
    depth = 0.0
    for b in mp["members"].values():
        if b["kind"] == "BEAM" and top in (b["i"], b["j"]):
            depth = max(depth, b["h_mm"])
    return max(m["length"] * 1000.0 - depth, 0.5 * m["length"] * 1000.0)


# ---------------------------------------------------------------------------
# Schedules
# ---------------------------------------------------------------------------
def beam_rows(beams):
    rows = [["STAAD", "Beam", "Level", "b x D", "Span m", "Hog start", "Sag", "Hog end",
             "V max", "T", "Bottom", "Top through", "Top extra start", "Top extra end",
             "Stirrups start / mid / end", "Status", "Notes"]]
    for r in beams:
        a = r["actions"]
        ex = r.get("top_extra") or [(0, 0), (0, 0)]
        sh = r.get("shear") or []
        st = ""
        if sh and all([x["ok"] for x in sh]):
            st = "{}L-{:.0f} @ {:.0f} / {:.0f} / {:.0f}".format(
                sh[0]["legs"], max(sh[0]["dia"], sh[1]["dia"]), sh[0]["sv"], r["sv_mid"], sh[1]["sv"])
        rows.append([str(r["member"]), r["sg"], str(r["level"]),
                     "{:.0f} x {:.0f}".format(r["b"], r["D"]), "{:.2f}".format(r["span"] / 1000.0),
                     "{:.1f}".format(a["hog1"]), "{:.1f}".format(a["sag"]), "{:.1f}".format(a["hog2"]),
                     "{:.1f}".format(max(a["v1"], a["v2"])), "{:.1f}".format(a["t"]),
                     "{}-{:.0f}".format(*r["bottom"]) if r.get("bottom") else "",
                     "2-{:.0f}".format(r["top_through"]) if r.get("top_through") else "",
                     "{}-{:.0f}".format(*ex[0]) if ex[0][0] else "-",
                     "{}-{:.0f}".format(*ex[1]) if ex[1][0] else "-",
                     st, r["status"], "; ".join(r["notes"])])
    return rows


def column_rows(cols):
    rows = [["STAAD", "Column", "Storey", "Size (X x Y)", "Length m", "Governing combo",
             "Pu kN", "Mz kNm", "My kNm", "Bars", "Steel %", "Ties", "Ratio", "Status", "Notes"]]
    for r in cols:
        d = r.get("detail") or {}
        rows.append([str(r["member"]), r["sg"], str(r["level"]),
                     "{:.0f} x {:.0f}".format(r["bx"], r["by"]), "{:.2f}".format(r["length"] / 1000.0),
                     d.get("case", ""), "{:.1f}".format(d.get("Pu", 0.0)),
                     "{:.1f}".format(d.get("Mz", 0.0)), "{:.1f}".format(d.get("My", 0.0)),
                     "{}-{:.0f}".format(r["n"], r["dia"]) if r.get("n") else "",
                     "{:.2f}".format(r["p"]) if r.get("p") else "",
                     "{:.0f} @ {:.0f}".format(r["tie"], r["pitch"]) if r.get("tie") else "",
                     "{:.2f}".format(r["ratio"]) if r.get("ratio") is not None else "",
                     r["status"], "; ".join(r["notes"])])
    return rows


def to_csv(rows):
    def cell(v):
        v = str(v)
        return '"' + v.replace('"', '""') + '"' if ("," in v or '"' in v) else v
    return "\n".join([",".join([cell(c) for c in row]) for row in rows]) + "\n"
