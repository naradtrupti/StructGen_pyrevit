# -*- coding: utf-8 -*-
"""
sg_bbs.py - StructGen: bar bending schedule (IS 2502 practice) from the
IS 456 designs of beams, columns, slabs and footings.

Pure Python (IronPython 2.7 + Python 3). Tested by dev/test_bbs.py.

One row per bar mark: member, mark, what it is, dia, shape, segment
lengths A/B/C, cutting length, number of bars, total length, weight.

Cutting length = sum of segments (outside dimensions) - bend deductions
+ hook allowances. Deductions (IS 2502 practice): 45 deg 1d, 90 deg 2d,
135 deg 3d. Stirrups/ties/links: 135 deg hooks, 10d each.
Development length Ld = 0.87 fy d / (4 tau_bd) (IS 456 cl 26.2.1), tau_bd
1.4 x 1.6 = 2.24 N/mm2 (M25, deformed bars in tension) -> 48.5d.
Anchorage of a 90 deg bend = 8d (cl 26.2.2.1). Laps = Ld where a bar is
longer than the stock length. All rules in SETTINGS.
"""
from __future__ import division
import math

SETTINGS = {
    "fy": 500.0,
    "tau_bd": 2.24,              # N/mm2, M25 deformed bars in tension
    "stock": 12000.0,            # mm, longest bar supplied
    "deduct_90": 2.0,            # x d
    "deduct_135": 3.0,           # x d
    "hook_135": 10.0,            # x d per 135 deg hook (stirrups, ties, links)
    "bend_anchorage": 8.0,       # x d, anchorage value of a 90 deg bend
    "min_leg": 12.0,             # x d, shortest bent leg
    "round_to": 10.0,            # mm, cutting lengths rounded up
    "beam_cover": 30.0,          # nominal cover to stirrups
    "col_cover": 40.0,           # to ties
    "slab_cover": 20.0,
    "ftg_cover": 50.0,
    "end_cover": 40.0,           # cover at bar ends inside a support
    "beam_curtail": 0.3,         # extra top bars run 0.3 x clear span past the face
    "slab_top_ext": 0.3,         # slab top bars at continuous edges, x clear short span
    "slab_disc_ext": 0.1,        # top bars at discontinuous edges, x clear short span
    "first_stirrup": 50.0,       # mm from the support face
    "wastage": 3.0,              # % added in the Summary sheet (cutting waste)
}


def ld(dia, s):
    return 0.87 * s["fy"] * dia / (4.0 * s["tau_bd"])


def unit_weight(dia):
    """kg/m = d^2 / 162."""
    return dia * dia / 162.0


def rnd(v, s):
    step = s["round_to"]
    return math.ceil(v / step - 1e-9) * step


def leg_for(dia, straight, s, cap=None):
    """Bent leg so that straight + bend + leg >= Ld, at least 12d. Returns
    (leg, short) with short=True if the cap stopped it."""
    need = ld(dia, s) - straight - s["bend_anchorage"] * dia
    leg = rnd(max(need, s["min_leg"] * dia), s)
    if cap is not None and leg > cap:
        return math.floor(cap / s["round_to"]) * s["round_to"], True
    return leg, False


def cut_length(shape, A, B, C, dia, s):
    d = dia
    if shape == "Straight":
        return A
    if shape == "L-bar":
        return A + B - s["deduct_90"] * d
    if shape == "U-bar":                      # both ends bent (same or opposite sides)
        return A + B + C - 2 * s["deduct_90"] * d
    if shape == "Stirrup":                    # closed, A x B outside, two 135 deg hooks
        return (2 * (A + B) + 2 * s["hook_135"] * d - 3 * s["deduct_90"] * d
                - 2 * s["deduct_135"] * d)
    if shape == "Link":                       # single leg, 135 deg hook at each end
        return A + 2 * s["hook_135"] * d - 2 * s["deduct_135"] * d
    raise ValueError(shape)


SHAPE_CODE = {"Straight": "A", "L-bar": "B", "U-bar": "C", "Stirrup": "D", "Link": "E"}


def bar(member, mark, what, dia, shape, A, B, C, n, s, note="", geoms=None, members=1):
    """One schedule row as a dict; laps added when longer than stock.
    geoms = the Revit bar sets that make up this row (see Geometry below);
    their bar counts add up to n."""
    dia = float(dia)
    cut = rnd(cut_length(shape, A, B or 0.0, C or 0.0, dia, s), s)
    laps = 0
    lap_mm = 0.0
    total_one = cut
    if cut > s["stock"]:
        lap = rnd(ld(dia, s), s)
        laps = int(math.ceil((cut - s["stock"]) / (s["stock"] - lap)))
        lap_mm = laps * lap
        total_one = cut + lap_mm
        note = (note + "; " if note else "") + (
            "longer than the %d m stock: %d lap(s) of %d mm added (cut in %d pieces on site)"
            % (s["stock"] / 1000.0, laps, lap, laps + 1))
    n = int(n)
    members = int(members) if members and n % int(members) == 0 else 1
    return {"member": member, "mark": mark, "what": what, "dia": dia, "shape": shape,
            "A": rnd(A, s), "B": rnd(B, s) if B else None, "C": rnd(C, s) if C else None,
            "code": SHAPE_CODE[shape], "members": members, "per_member": n // members,
            "lap_mm": lap_mm, "cut": cut, "n": n, "length_one": total_one,
            "total_m": n * total_one / 1000.0, "kg": n * total_one / 1000.0 * unit_weight(dia),
            "note": note, "geoms": geoms or []}


# ---------------------------------------------------------------------------
# Geometry of a bar set (what Place Rebar gives Revit), all in mm, model axes
#   host   : ["beam", eid] | ["column", eid] | ["slab", [x, y, z]] | ["footing", col]
#   style  : "standard" | "stirrup" (stirrups, ties, links: 135 deg hooks)
#   curves : [[p0, p1], [p1, p2], ...] bar centre line of the FIRST bar
#   normal : unit vector; the set repeats from the first bar towards it
#   count  : number of bars; spread: distance first -> last bar (0 for one)
# ---------------------------------------------------------------------------
def geom(host, style, points, normal, count, spread, closed=False):
    pts = [[round(c, 2) for c in p] for p in points]
    curves = [[pts[i], pts[i + 1]] for i in range(len(pts) - 1)]
    if closed:
        curves.append([pts[-1], pts[0]])
    return {"host": host, "style": style, "curves": curves,
            "normal": [round(c, 6) for c in normal], "count": int(count),
            "spread": round(max(spread, 0.0), 2) if count > 1 else 0.0}


def _even(count, length):
    """Spread for `count` bars over `length` (0 for one bar)."""
    return length if count > 1 else 0.0


# ---------------------------------------------------------------------------
# Geometry helpers on the mapping
# ---------------------------------------------------------------------------
def _cols_at_nodes(mp):
    at = {}
    for m in mp["members"].values():
        if m["kind"] == "COL":
            at.setdefault(m["i"], m)
            at.setdefault(m["j"], m)
    return at


def _dir(mp, m):
    a, b = mp["nodes"][str(m["i"])], mp["nodes"][str(m["j"])]
    dx, dy = b["x_mm"] - a["x_mm"], b["y_mm"] - a["y_mm"]
    L = math.hypot(dx, dy) or 1.0
    return dx / L, dy / L


def support_width(mp, node, m, cols_at):
    """Column size along the beam at a node (230 if no column there)."""
    c = cols_at.get(node)
    if c is None:
        return 230.0
    ux, uy = _dir(mp, m)
    return c["b_mm"] if abs(ux) >= abs(uy) else c["h_mm"]


def beam_lines(mp):
    """Continuous beam lines: lists of (member, reversed) in order, same
    level, collinear, joined at nodes."""
    beams = [m for m in mp["members"].values() if m["kind"] == "BEAM"]
    at = {}
    for m in beams:
        at.setdefault(m["i"], []).append(m)
        at.setdefault(m["j"], []).append(m)
    seen, lines = set(), []

    def collinear(a, b):
        ua, ub = _dir(mp, a), _dir(mp, b)
        return abs(ua[0] * ub[1] - ua[1] * ub[0]) < 0.02

    def nxt(m, node):
        cands = [q for q in at.get(node, []) if q is not m and q["no"] not in seen
                 and q["level"] == m["level"] and collinear(q, m)]
        return cands[0] if len(cands) == 1 else None

    for m in sorted(beams, key=lambda q: q["no"]):
        if m["no"] in seen:
            continue
        seen.add(m["no"])
        chain = [(m, False)]
        node = m["j"]                          # walk forward
        cur = m
        while True:
            q = nxt(cur, node)
            if q is None:
                break
            seen.add(q["no"])
            rev = q["j"] == node
            chain.append((q, rev))
            node = q["i"] if rev else q["j"]
            cur = q
        node = m["i"]                          # walk backward
        cur = m
        while True:
            q = nxt(cur, node)
            if q is None:
                break
            seen.add(q["no"])
            rev = q["i"] == node
            chain.insert(0, (q, rev))
            node = q["j"] if rev else q["i"]
            cur = q
        lines.append(chain)
    return lines


# ---------------------------------------------------------------------------
# Beams
# ---------------------------------------------------------------------------
def beam_rows(mp, designs, s=None):
    s = dict(SETTINGS, **(s or {}))
    by_no = dict((r["member"], r) for r in designs)
    cols_at = _cols_at_nodes(mp)
    nodes = mp["nodes"]
    rows, notes = [], []
    for k, line in enumerate(beam_lines(mp)):
        spans = []
        for m, rev in line:
            r = by_no.get(m["no"])
            if (r is None or r.get("top_through") is None or r.get("bottom") is None
                    or r.get("sv_mid") is None):
                notes.append("Beam %s: no complete design (FAIL?), its line is left out"
                             % m["sg"])
                spans = None
                break
            start, end = (m["j"], m["i"]) if rev else (m["i"], m["j"])
            w1 = support_width(mp, start, m, cols_at)
            w2 = support_width(mp, end, m, cols_at)
            ex = r["top_extra"]
            sh = r["shear"]
            spans.append({"m": m, "r": r, "w1": w1, "w2": w2, "start": start, "end": end,
                          "L": m["length"] * 1000.0,
                          "Lc": m["length"] * 1000.0 - w1 / 2.0 - w2 / 2.0,
                          "ex1": ex[1] if rev else ex[0], "ex2": ex[0] if rev else ex[1],
                          "sv1": sh[1]["sv"] if rev else sh[0]["sv"],
                          "sv2": sh[0]["sv"] if rev else sh[1]["sv"],
                          "sd": max(sh[0]["dia"], sh[1]["dia"])})
        if not spans:
            continue
        # line frame: s along the line from the first node, lat across, z up
        n0, n1 = nodes[str(spans[0]["start"])], nodes[str(spans[0]["end"])]
        ux, uy = n1["x_mm"] - n0["x_mm"], n1["y_mm"] - n0["y_mm"]
        ln = math.hypot(ux, uy) or 1.0
        ux, uy = ux / ln, uy / ln
        vx, vy = -uy, ux
        x0, y0, ztop = n0["x_mm"], n0["y_mm"], n0["z_mm"]

        def P(sv, lat, z):
            return [x0 + ux * sv + vx * lat, y0 + uy * sv + vy * lat, z]
        U, V = [ux, uy, 0.0], [vx, vy, 0.0]
        sn = [0.0]
        for sp in spans:
            sn.append(sn[-1] + sp["L"])
        b, D = spans[0]["r"]["b"], spans[0]["r"]["D"]
        sd = max([sp["sd"] for sp in spans])
        name = " + ".join([sp["m"]["sg"] for sp in spans])
        tag = "BL%d" % (k + 1)
        bar_cap = D - 2.0 * (s["beam_cover"] + sd)              # bent leg must fit the depth

        def cm(dia):                                            # face to bar centre
            return s["beam_cover"] + sd + dia / 2.0
        host0 = ["beam", spans[0]["m"].get("eid")]
        # 1. Top through bars along the whole line, legs down at both ends
        t = max([sp["r"]["top_through"] for sp in spans])
        e1, e2 = spans[0]["w1"] - s["end_cover"], spans[-1]["w2"] - s["end_cover"]
        sa = -spans[0]["w1"] / 2.0 + s["end_cover"]
        sb = sn[-1] + spans[-1]["w2"] / 2.0 - s["end_cover"]
        leg1, short1 = leg_for(t, e1, s, bar_cap)
        leg2, short2 = leg_for(t, e2, s, bar_cap)
        lat0, zt = -(b / 2.0 - cm(t)), ztop - cm(t)
        g = geom(host0, "standard", [P(sa, lat0, zt - leg1), P(sa, lat0, zt), P(sb, lat0, zt),
                                     P(sb, lat0, zt - leg2)], V, 2, b - 2.0 * cm(t))
        rows.append(bar(name, tag + "-T", "Top through bars", t, "U-bar", sb - sa, leg1, leg2, 2,
                        s, "anchorage short at an end: check" if (short1 or short2) else "", [g]))
        # 2. Bottom bars, each span, into both supports; bent up at the line ends
        for i, sp in enumerate(spans):
            n, dia = sp["r"]["bottom"]
            outer = (i == 0, i == len(spans) - 1)
            ends = []
            for w, out in ((sp["w1"], outer[0]), (sp["w2"], outer[1])):
                e = w - s["end_cover"]
                if out:
                    leg, short = leg_for(dia, e, s, bar_cap)
                    ends.append((e, leg, short))
                else:
                    ends.append((max(e, ld(dia, s) / 3.0), 0.0, False))   # cl 26.2.3.3: Ld/3
            a = sn[i] + sp["w1"] / 2.0 - ends[0][0]
            z2 = sn[i + 1] - sp["w2"] / 2.0 + ends[1][0]
            lat, zb = -(b / 2.0 - cm(dia)), ztop - D + cm(dia)
            pts = [P(a, lat, zb), P(z2, lat, zb)]
            if ends[0][1]:
                pts.insert(0, P(a, lat, zb + ends[0][1]))
            if ends[1][1]:
                pts.append(P(z2, lat, zb + ends[1][1]))
            legs = [x[1] for x in ends if x[1]]
            shape = "U-bar" if len(legs) == 2 else ("L-bar" if legs else "Straight")
            g = geom(["beam", sp["m"].get("eid")], "standard", pts, V, n, b - 2.0 * cm(dia))
            rows.append(bar(sp["m"]["sg"], "%s-B%d" % (tag, i + 1), "Bottom bars", dia, shape,
                            z2 - a, legs[0] if legs else None, legs[1] if len(legs) > 1 else None,
                            n, s, "anchorage short: check" if any([x[2] for x in ends]) else "",
                            [g]))
        # 3. Extra top bars over each support, in the gaps between the through bars
        for j in range(len(spans) + 1):
            left = spans[j - 1] if j > 0 else None
            right = spans[j] if j < len(spans) else None
            cands = []
            if left and left["ex2"][0]:
                cands.append(left["ex2"])
            if right and right["ex1"][0]:
                cands.append(right["ex1"])
            if not cands:
                continue
            n, dia = max(cands, key=lambda c: c[0] * c[1] * c[1])
            gap = (b - 2.0 * cm(dia)) / (n + 1.0)
            lat, zt2 = -(b / 2.0 - cm(dia)) + gap, ztop - cm(dia)
            host = ["beam", (left or right)["m"].get("eid")]
            if left and right:
                w = left["w2"]
                a = sn[j] - w / 2.0 - s["beam_curtail"] * left["Lc"]
                z2 = sn[j] + w / 2.0 + s["beam_curtail"] * right["Lc"]
                g = geom(host, "standard", [P(a, lat, zt2), P(z2, lat, zt2)], V, n,
                         gap * (n - 1))
                rows.append(bar(name, "%s-X%d" % (tag, j + 1), "Extra top bars over support",
                                dia, "Straight", z2 - a, None, None, n, s, "", [g]))
            else:
                sp = right or left
                w = sp["w1"] if right else sp["w2"]
                e = w - s["end_cover"]
                leg, short = leg_for(dia, e, s, bar_cap)
                if right:
                    a = sn[j] - w / 2.0 + s["end_cover"]
                    z2 = sn[j] + w / 2.0 + s["beam_curtail"] * sp["Lc"]
                    pts = [P(a, lat, zt2 - leg), P(a, lat, zt2), P(z2, lat, zt2)]
                else:
                    a = sn[j] - w / 2.0 - s["beam_curtail"] * sp["Lc"]
                    z2 = sn[j] + w / 2.0 - s["end_cover"]
                    pts = [P(a, lat, zt2), P(z2, lat, zt2), P(z2, lat, zt2 - leg)]
                g = geom(host, "standard", pts, V, n, gap * (n - 1))
                rows.append(bar(name, "%s-X%d" % (tag, j + 1), "Extra top bars at end support",
                                dia, "L-bar", z2 - a, leg, None, n, s,
                                "anchorage short: check" if short else "", [g]))
        # 4. Stirrups, each span: designed end spacing over a quarter of the clear
        #    span at each end, middle spacing between (closed, 135 deg hooks)
        for i, sp in enumerate(spans):
            dia = sp["sd"]
            s1, s2, sm = sp["sv1"], sp["sv2"], sp["r"]["sv_mid"]
            f1, f2 = sn[i] + sp["w1"] / 2.0, sn[i + 1] - sp["w2"] / 2.0
            zone = sp["Lc"] / 4.0
            n1 = int(math.floor(max(zone - s["first_stirrup"], 0.0) / s1)) + 1
            n2 = int(math.floor(max(zone - s["first_stirrup"], 0.0) / s2)) + 1
            nm = max(int(math.ceil(2.0 * zone / sm)) - 1, 0)
            hw = b / 2.0 - s["beam_cover"] - dia / 2.0
            zh, zl = ztop - s["beam_cover"] - dia / 2.0, ztop - D + s["beam_cover"] + dia / 2.0
            host = ["beam", sp["m"].get("eid")]

            def ring(sv):
                return [P(sv, -hw, zh), P(sv, hw, zh), P(sv, hw, zl), P(sv, -hw, zl)]
            gs = [geom(host, "stirrup", ring(f1 + s["first_stirrup"]), U, n1, (n1 - 1) * s1, True),
                  geom(host, "stirrup", ring(f2 - s["first_stirrup"] - (n2 - 1) * s2), U, n2,
                       (n2 - 1) * s2, True)]
            if nm:
                step = 2.0 * zone / (nm + 1)
                gs.append(geom(host, "stirrup", ring(f1 + zone + step), U, nm, (nm - 1) * step,
                               True))
            rows.append(bar(sp["m"]["sg"], "%s-S%d" % (tag, i + 1),
                            "Stirrups %d @ %d / %d @ %d / %d @ %d" % (n1, s1, nm, sm, n2, s2),
                            dia, "Stirrup", b - 2.0 * s["beam_cover"], D - 2.0 * s["beam_cover"],
                            None, n1 + nm + n2, s, "", gs))
    return rows, notes


# ---------------------------------------------------------------------------
# Columns
# ---------------------------------------------------------------------------
def column_rows(mp, designs, footings=None, s=None):
    """designs = Design Members column results; footings = sg_footing.to_record()."""
    s = dict(SETTINGS, **(s or {}))
    by_no = dict((r["member"], r) for r in designs)
    ftg = dict((f["col"], f) for f in ((footings or {}).get("footings") or []))
    lines = {}
    for m in mp["members"].values():
        if m["kind"] == "COL":
            lines.setdefault(mp["nodes"][str(m["i"])]["col"], []).append(m)
    beam_depth = {}
    for m in mp["members"].values():
        if m["kind"] == "BEAM":
            for n in (m["i"], m["j"]):
                beam_depth[n] = max(beam_depth.get(n, 0.0), m["h_mm"])
    rows, notes = [], []
    for k, cid in enumerate(sorted(lines)):
        pieces = sorted(lines[cid], key=lambda m: mp["nodes"][str(m["i"])]["z_mm"])
        res = [by_no.get(m["no"]) for m in pieces]
        if any([r is None or r.get("n") is None for r in res]):
            notes.append("Column %s: not designed (or FAIL), left out" % cid)
            continue
        best = max(res, key=lambda r: r["asc"])
        n, dia, nx, ny = best["n"], best["dia"], best["nx"], best["ny"]
        bx, by = best["bx"], best["by"]
        tdia = max([r["tie"] for r in res])
        pitch = min([r["pitch"] for r in res])
        tag = "C%d" % (k + 1)
        name = "%s (%s)" % (cid, " + ".join([m["sg"] for m in pieces]))
        bot = mp["nodes"][str(pieces[0]["i"])]
        x0, y0, z_bot = bot["x_mm"], bot["y_mm"], bot["z_mm"]   # footing top (STAAD support)
        top_node = pieces[-1]["j"]
        z_top = mp["nodes"][str(top_node)]["z_mm"]
        eid = [m.get("eid") for m in pieces if m.get("eid") is not None]
        host = ["column", eid[-1] if eid else None]
        f = ftg.get(cid)
        if f and f.get("top_z") is not None and f["top_z"] < z_top - 500.0:
            z_bot = f["top_z"]             # real footing top (the support can differ)
        if f:
            fd = max([b["dia"] for b in f["bars"].values() if "dia" in b] or [12.0])
            embed = f["D"] - s["ftg_cover"] - 2.0 * fd                 # down to the footing mesh
            cap = (min(f["Lx"], f["Ly"]) - max(bx, by)) / 2.0
        else:
            embed = 300.0 - s["ftg_cover"] - 24.0
            cap = 400.0
            notes.append("Column %s: no footing record, 300 mm footing assumed for the "
                         "bottom bend" % cid)
        bottom_leg, short_b = leg_for(dia, embed, s, cap)
        top_depth = beam_depth.get(top_node, 450.0)
        top_leg, short_t = leg_for(dia, top_depth - s["col_cover"], s, max(top_depth, 300.0))
        z0, z1 = z_bot - embed, z_top - s["col_cover"]
        c = s["col_cover"] + tdia + dia / 2.0
        hx, hy = bx / 2.0 - c, by / 2.0 - c
        sx, sy = 2.0 * hx / (nx - 1), 2.0 * hy / (ny - 1)
        gs = []
        # bars on the two faces parallel to X (corners included): legs out at the
        # bottom (into the footing), in at the top (into the beam)
        for side in (1.0, -1.0):
            y = side * hy
            pts = [[x0 - hx, y0 + y + side * bottom_leg, z0], [x0 - hx, y0 + y, z0],
                   [x0 - hx, y0 + y, z1], [x0 - hx, y0 + y - side * top_leg, z1]]
            gs.append(geom(host, "standard", pts, [1.0, 0.0, 0.0], nx, 2.0 * hx))
        # middle bars of the two faces parallel to Y
        if ny > 2:
            for side in (1.0, -1.0):
                x = side * hx
                pts = [[x0 + x + side * bottom_leg, y0 - hy + sy, z0], [x0 + x, y0 - hy + sy, z0],
                       [x0 + x, y0 - hy + sy, z1], [x0 + x - side * top_leg, y0 - hy + sy, z1]]
                gs.append(geom(host, "standard", pts, [0.0, 1.0, 0.0], ny - 2, (ny - 3) * sy))
        rows.append(bar(name, tag + "-M", "Main bars (L into footing, bent into top beam)",
                        dia, "U-bar", z1 - z0, bottom_leg, top_leg, n, s,
                        "anchorage short: check" if (short_b or short_t) else "", gs))
        if len(set([(r["n"], r["dia"]) for r in res])) > 1:
            notes.append("Column %s: storeys need different bars; the largest (%d-%d) is "
                         "run full height" % (cid, n, dia))
        # ties from 50 above the footing to 50 below the top, at most the pitch apart
        H = z_top - z_bot - 2.0 * s["first_stirrup"]
        nt = int(math.ceil(H / pitch - 1e-9)) + 1
        zt0 = z_bot + s["first_stirrup"]
        tx, ty = bx / 2.0 - s["col_cover"] - tdia / 2.0, by / 2.0 - s["col_cover"] - tdia / 2.0
        ring = [[x0 - tx, y0 - ty, zt0], [x0 + tx, y0 - ty, zt0], [x0 + tx, y0 + ty, zt0],
                [x0 - tx, y0 + ty, zt0]]
        rows.append(bar(name, tag + "-T", "Ties @ %d max" % pitch, tdia, "Stirrup",
                        bx - 2.0 * s["col_cover"], by - 2.0 * s["col_cover"], None, nt, s, "",
                        [geom(host, "stirrup", ring, [0.0, 0.0, 1.0], nt, H, True)]))
        # cl 26.5.3.2 b: middle bars more than 75 mm from the next bar get a link
        links = []
        if nx > 2 and sx - dia > 75.0:
            links.append(("X", [(x0 - hx + i * sx, None) for i in range(1, nx - 1)]))
        if ny > 2 and sy - dia > 75.0:
            links.append(("Y", [(None, y0 - hy + i * sy) for i in range(1, ny - 1)]))
        for j, (face, spots) in enumerate(links):
            gl = []
            for px, py in spots:
                if face == "X":                       # across Y at a middle bar of the X faces
                    pts = [[px, y0 - ty, zt0], [px, y0 + ty, zt0]]
                else:
                    pts = [[x0 - tx, py, zt0], [x0 + tx, py, zt0]]
                gl.append(geom(host, "stirrup", pts, [0.0, 0.0, 1.0], nt, H))
            length = (by if face == "X" else bx) - 2.0 * s["col_cover"]
            rows.append(bar(name, "%s-L%d" % (tag, j + 1), "Links holding middle bars "
                            "(cl 26.5.3.2 b)", tdia, "Link", length, None, None,
                            len(spots) * nt, s, "", gl))
    return rows, notes


# ---------------------------------------------------------------------------
# Slabs
# ---------------------------------------------------------------------------
def _edge_overlap(a, b, c, d):
    """Length shared by collinear segments ab and cd (0 if not collinear)."""
    ux, uy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(ux, uy)
    if L < 1e-6:
        return 0.0
    ux, uy = ux / L, uy / L
    for p in (c, d):
        if abs((p[0] - a[0]) * uy - (p[1] - a[1]) * ux) > 5.0:
            return 0.0
    t1 = (c[0] - a[0]) * ux + (c[1] - a[1]) * uy
    t2 = (d[0] - a[0]) * ux + (d[1] - a[1]) * uy
    lo, hi = max(0.0, min(t1, t2)), min(L, max(t1, t2))
    return max(hi - lo, 0.0)


def _unit(a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy) or 1.0
    return dx / L, dy / L


def slab_rows(designs, s=None):
    """designs = sg_slab.design_at(...) results (with their panels)."""
    s = dict(SETTINGS, **(s or {}))
    rows, notes = [], []
    rect = [r for r in designs if r["panel"].get("rect") and r.get("bars")]
    for r in designs:
        if not (r["panel"].get("rect") and r.get("bars")):
            notes.append("Slab %s: not rectangular or not designed, detail by hand"
                         % r["panel"]["sg"])
    edge = 50.0                                         # first bar from the beam face
    for r in rect:
        p = r["panel"]
        bw, D, zt = p["beam_b"], r["D"], p["z"]
        sides = p["sides"]
        short = [sd for sd in sides if sd["short"]][0]
        longs = [sd for sd in sides if not sd["short"]][0]
        ax, ay = _unit(short["start"], short["end"])     # bars of the short span run this way
        bx_, by_ = _unit(longs["start"], longs["end"])
        cx = sum([q[0] for q in p["corners"]]) / len(p["corners"])
        cy = sum([q[1] for q in p["corners"]]) / len(p["corners"])
        lxc, lyc = p["lx"] - bw, p["ly"] - bw
        e = bw - 25.0                                   # into the supporting beam
        host = ["slab", [round(cx, 1), round(cy, 1), zt]]
        name, tag = p["sg"], p["sg"]
        mx, my = r["bars"].get("Mx_pos"), r["bars"].get("My_pos")

        def pt(a, b, z):                                # a along short span, b along long
            return [cx + ax * a + bx_ * b, cy + ay * a + by_ * b, z]
        if mx:
            z = zt - D + s["slab_cover"] + mx["dia"] / 2.0
            n = int(math.ceil((lyc - 2 * edge) / mx["spacing"] - 1e-9)) + 1
            half = lxc / 2.0 + e
            g = geom(host, "standard", [pt(-half, -(lyc / 2.0 - edge), z),
                                        pt(half, -(lyc / 2.0 - edge), z)],
                     [bx_, by_, 0.0], n, lyc - 2 * edge)
            rows.append(bar(name, tag + "-B1", "Bottom, short span (%d c/c)" % mx["spacing"],
                            mx["dia"], "Straight", 2 * half, None, None, n, s, "", [g]))
        if my:
            z = zt - D + s["slab_cover"] + (mx["dia"] if mx else 0.0) + my["dia"] / 2.0
            n = int(math.ceil((lxc - 2 * edge) / my["spacing"] - 1e-9)) + 1
            half = lyc / 2.0 + e
            g = geom(host, "standard", [pt(-(lxc / 2.0 - edge), -half, z),
                                        pt(-(lxc / 2.0 - edge), half, z)],
                     [ax, ay, 0.0], n, lxc - 2 * edge)
            rows.append(bar(name, tag + "-B2", "Bottom, long span (%d c/c)" % my["spacing"],
                            my["dia"], "Straight", 2 * half, None, None, n, s, "", [g]))
        # discontinuous edges: top bars, half the mid-span steel, 0.1 lx into the span,
        # bent down at the edge
        for i, sd in enumerate(sides):
            if sd["continuous"]:
                continue
            mid = mx if not sd["short"] else (my or mx)
            if not mid:
                continue
            sp = min(2.0 * mid["spacing"], 300.0)
            run = sd["length"] - bw - 2 * edge
            n = int(math.ceil(run / sp - 1e-9)) + 1
            tx, ty = _unit(sd["start"], sd["end"])
            mx_, my_ = (sd["start"][0] + sd["end"][0]) / 2.0, (sd["start"][1] + sd["end"][1]) / 2.0
            ix, iy = cx - mx_, cy - my_                 # inward
            L = math.hypot(ix, iy) or 1.0
            ix, iy = ix / L, iy / L
            leg = rnd(s["min_leg"] * mid["dia"], s)
            z = zt - s["slab_cover"] - mid["dia"] / 2.0
            d_out, d_in = -(bw / 2.0 - 25.0), bw / 2.0 + s["slab_disc_ext"] * lxc
            sx0, sy0 = mx_ - tx * run / 2.0, my_ - ty * run / 2.0
            pts = [[sx0 + ix * d_out, sy0 + iy * d_out, z - leg],
                   [sx0 + ix * d_out, sy0 + iy * d_out, z],
                   [sx0 + ix * d_in, sy0 + iy * d_in, z]]
            g = geom(host, "standard", pts, [tx, ty, 0.0], n, run)
            rows.append(bar(name, "%s-E%d" % (tag, i + 1), "Top at discontinuous edge "
                            "(%d c/c)" % sp, mid["dia"], "L-bar", d_in - d_out, leg, None, n, s,
                            "", [g]))
        # corner torsion steel, top two layers (bottom layers = bottom bars, >= 3/4)
        tor = r.get("torsion")
        if tor and mx:
            size = tor["length"]
            groups = {"full": [], "half": []}
            for i, sd in enumerate(sides):
                nxt = sides[(i + 1) % len(sides)]
                nd = int(not sd["continuous"]) + int(not nxt["continuous"])
                if nd:
                    groups["full" if nd == 2 else "half"].append((sd, nxt))
            for what, area in (("full", tor["area_full"]), ("half", tor["area_half"])):
                if not groups[what]:
                    continue
                a = math.pi * mx["dia"] ** 2 / 4.0
                sp = min(math.floor(1000.0 * a / area / 10.0) * 10.0, 300.0)
                nb = int(math.floor(size / sp)) + 1
                gs = []
                for sd, nxt in groups[what]:
                    K = sd["end"]
                    d1 = _unit(K, nxt["end"])           # along the next side
                    d2 = _unit(K, sd["start"])          # back along this side
                    for layer, (da, db) in enumerate(((d1, d2), (d2, d1))):
                        z = zt - s["slab_cover"] - mx["dia"] / 2.0 - layer * mx["dia"]
                        a0, a1 = bw / 2.0 - e, bw / 2.0 + size
                        b0 = bw / 2.0 + edge
                        pts = [[K[0] + da[0] * a0 + db[0] * b0, K[1] + da[1] * a0 + db[1] * b0, z],
                               [K[0] + da[0] * a1 + db[0] * b0, K[1] + da[1] * a1 + db[1] * b0, z]]
                        gs.append(geom(host, "standard", pts, [db[0], db[1], 0.0], nb,
                                       (nb - 1) * sp))
                rows.append(bar(name, "%s-K%s" % (tag, "1" if what == "full" else "2"),
                                "Corner torsion mesh, top, %d corner(s), 2 layers (%d c/c)"
                                % (len(groups[what]), sp), mx["dia"], "Straight", size + e,
                                None, None, 2 * nb * len(groups[what]), s, "", gs))
    # continuous edges: one set of top bars per shared edge, the larger of the two needs
    done = set()
    for i, ra in enumerate(rect):
        pa = ra["panel"]
        for sa in pa["sides"]:
            if not sa["continuous"]:
                continue
            for j, rb in enumerate(rect):
                if j <= i or rb["panel"]["level"] != pa["level"] or (i, j, tuple(sa["start"])) in done:
                    continue
                pb = rb["panel"]
                for sb in pb["sides"]:
                    ov = _edge_overlap(sa["start"], sa["end"], sb["start"], sb["end"])
                    if ov < 100.0:
                        continue
                    done.add((i, j, tuple(sa["start"])))
                    need = []
                    for rr, sd in ((ra, sa), (rb, sb)):
                        key = "Mx_neg" if not sd["short"] else "My_neg"
                        bb = rr["bars"].get(key) or rr["bars"].get("Mx_neg")
                        if bb:
                            need.append(bb)
                    if not need:
                        continue
                    use = max(need, key=lambda q: q["ast"])
                    bw = max(pa["beam_b"], pb["beam_b"])
                    la = s["slab_top_ext"] * (pa["lx"] - pa["beam_b"])
                    lb = s["slab_top_ext"] * (pb["lx"] - pb["beam_b"])
                    # shared part of the edge, and the direction from pa into pb
                    tx, ty = _unit(sa["start"], sa["end"])
                    t1 = (sb["start"][0] - sa["start"][0]) * tx + (sb["start"][1] - sa["start"][1]) * ty
                    t2 = (sb["end"][0] - sa["start"][0]) * tx + (sb["end"][1] - sa["start"][1]) * ty
                    lo, hi = max(0.0, min(t1, t2)), min(sa["length"], max(t1, t2))
                    mid = ((lo + hi) / 2.0)
                    ex_, ey_ = sa["start"][0] + tx * mid, sa["start"][1] + ty * mid
                    pcx = sum([q[0] for q in pa["corners"]]) / len(pa["corners"])
                    pcy = sum([q[1] for q in pa["corners"]]) / len(pa["corners"])
                    # across the edge, pointing from pa into pb
                    nx_, ny_ = -ty, tx
                    if nx_ * (ex_ - pcx) + ny_ * (ey_ - pcy) < 0:
                        nx_, ny_ = -nx_, -ny_
                    run = ov - bw - 2 * edge
                    n = int(math.ceil(run / use["spacing"] - 1e-9)) + 1
                    z = pa["z"] - s["slab_cover"] - use["dia"] / 2.0
                    sx0, sy0 = ex_ - tx * run / 2.0, ey_ - ty * run / 2.0
                    d0, d1 = -(bw / 2.0 + la), bw / 2.0 + lb
                    pts = [[sx0 + nx_ * d0, sy0 + ny_ * d0, z], [sx0 + nx_ * d1, sy0 + ny_ * d1, z]]
                    pcx_r = [round(pcx, 1), round(pcy, 1), pa["z"]]
                    g = geom(["slab", pcx_r], "standard", pts, [tx, ty, 0.0], n, run)
                    rows.append(bar(pa["sg"] + " / " + pb["sg"],
                                    "%s-%s-T" % (pa["sg"], pb["sg"]),
                                    "Top over continuous edge (%d c/c), on chairs" % use["spacing"],
                                    use["dia"], "Straight", d1 - d0, None, None, n, s, "", [g]))
                    break
    return rows, notes


# ---------------------------------------------------------------------------
# Footings
# ---------------------------------------------------------------------------
def footing_rows(record, s=None):
    s = dict(SETTINGS, **(s or {}))
    rows, notes = [], []
    groups = {}
    for f in (record or {}).get("footings", []):
        groups.setdefault(f["mark"], []).append(f)
    for mark in sorted(groups, key=lambda m: int(m[1:]) if m[1:].isdigit() else 0):
        fs = groups[mark]
        f = fs[0]
        name = "%s (%s)" % (mark, ", ".join([q["col"] for q in fs]))
        c = s["ftg_cover"]
        band = f["bars"].get("band")
        dx = (f["bars"].get("X") or {}).get("dia", 0.0)
        for k, (L, B) in (("X", (f["Lx"], f["Ly"])), ("Y", (f["Ly"], f["Lx"]))):
            b = f["bars"].get(k)
            if not b:
                continue
            A = L - 2 * c
            up = 0.0
            if b.get("ld_avail", 0) < b.get("ld", 0):
                up = min(f["D"] - 2 * c, rnd(max(b["ld"] - b["ld_avail"] - s["bend_anchorage"] *
                                                  b["dia"], s["min_leg"] * b["dia"]), s))
            shape = "U-bar" if up else "Straight"

            def sets(dia, positions):
                """One set per footing: bars along k at offsets `positions` across."""
                out = []
                if not positions:
                    return out
                for q in fs:
                    zb = q["top_z"] - q["D"] + c + dia / 2.0 + (dx if k == "Y" else 0.0)
                    o = positions[0]
                    if k == "X":
                        p0 = [q["x"] - A / 2.0, q["y"] + o, zb]
                        p1 = [q["x"] + A / 2.0, q["y"] + o, zb]
                        nrm = [0.0, 1.0, 0.0]
                    else:
                        p0 = [q["x"] + o, q["y"] - A / 2.0, zb]
                        p1 = [q["x"] + o, q["y"] + A / 2.0, zb]
                        nrm = [1.0, 0.0, 0.0]
                    pts = [p0, p1]
                    if up:
                        pts = [[p0[0], p0[1], zb + up]] + pts + [[p1[0], p1[1], zb + up]]
                    out.append(geom(["footing", q["col"]], "standard", pts, nrm, len(positions),
                                    positions[-1] - positions[0]))
                return out
            if band and band["direction"] == k:
                # short-way bars: central band of width = short side, rest outside
                nb = int(math.floor(band["width"] / band["spacing"])) + 1
                pos_b = [-(nb - 1) * band["spacing"] / 2.0 + i * band["spacing"] for i in range(nb)]
                outer = (B - band["width"]) / 2.0 - c
                k_side = int(math.ceil(outer / b["spacing"])) if outer > 1 else 0
                rows.append(bar(name, "%s-%s1" % (mark, k), "Bottom along %s, central band "
                                "(%d c/c)" % (k, band["spacing"]), band["dia"], shape, A,
                                up or None, up or None, nb * len(fs), s, "",
                                sets(band["dia"], pos_b), len(fs)))
                if k_side:
                    step = outer / k_side
                    lo = [-(band["width"] / 2.0) - i * step for i in range(k_side, 0, -1)]
                    hi = [band["width"] / 2.0 + i * step for i in range(1, k_side + 1)]
                    gs = sets(b["dia"], lo) + sets(b["dia"], hi)
                    rows.append(bar(name, "%s-%s2" % (mark, k), "Bottom along %s, outer strips "
                                    "(%d c/c)" % (k, b["spacing"]), b["dia"], shape, A,
                                    up or None, up or None, 2 * k_side * len(fs), s, "", gs, len(fs)))
            else:
                n = max(b.get("n", 0), int(math.floor((B - 2 * c) / b["spacing"])) + 1)
                w = B - 2 * c
                pos = [-w / 2.0 + i * w / (n - 1) for i in range(n)] if n > 1 else [0.0]
                rows.append(bar(name, "%s-%s" % (mark, k), "Bottom along %s (%d c/c)"
                                % (k, b["spacing"]), b["dia"], shape, A, up or None,
                                up or None, n * len(fs), s, "", sets(b["dia"], pos), len(fs)))
        if not f.get("ok", True):
            notes.append("Footing %s did not pass its design checks: check before use" % mark)
    return rows, notes


def sync_footings(record, actual, tol=5.0):
    """Make the footing record follow the footings that are really in the Revit
    model. actual = {column id: (top z mm, thickness mm)}. The record's top
    level is replaced by the real one, so the mesh and the column bars always
    land inside the footing. Returns notes for the user."""
    moved, thick, missing = [], [], []
    for f in (record or {}).get("footings") or []:
        a = actual.get(f["col"])
        if a is None:
            missing.append(f["col"])
            continue
        top, D = a
        if abs(D - f["D"]) > tol:
            thick.append("%s (Revit %d, design %d)" % (f["col"], round(D), round(f["D"])))
        if f.get("top_z") is None or abs(top - f["top_z"]) > tol:
            moved.append(f["col"])
            f["top_z"] = top
    notes = []
    if thick:
        notes.append("Footing thickness in Revit differs from the design record under %s: run "
                     "Place Footings again with this .anl, then Place Rebar." % ", ".join(thick))
    if missing and len(missing) < len((record or {}).get("footings") or []):
        notes.append("No footing in the Revit model under %s: its bars are left out or have "
                     "no host. Run Place Footings." % ", ".join(missing))
    sup = [f for f in (record or {}).get("footings") or []
           if f.get("support_z") is not None and abs(f["support_z"] - f["top_z"]) > 10.0]
    if sup:
        notes.append("STAAD supports are not at the footing tops (%d mm off under %s%s). The bars "
                     "are placed in the real footings, but the analysis is one pass behind: run "
                     "Export STAAD, STAAD Run Analysis and Place Footings again."
                     % (round(abs(sup[0]["support_z"] - sup[0]["top_z"])), sup[0]["col"],
                        " and %d more" % (len(sup) - 1) if len(sup) > 1 else ""))
    return notes


def slab_designs(mp):
    """Slab panels and their IS 456 design at the thickness Export STAAD used
    (the SG slabs in Revit), rebuilt from the mapping."""
    import sg_members
    import sg_slab
    cols, beams = sg_members.frame_from_mapping(mp)
    floors = mp.get("floors", [])
    if not floors:
        return []
    base = mp["base_elevation_mm"]
    panels, _ = sg_slab.find_panels(cols, beams,
                                    include_base=any([f.get("base") for f in floors]))
    keep, thick = [], {}
    for p in panels:
        for f in floors:
            if abs(base + f["y"] * 1000.0 - p["z"]) <= 60.0:
                t = f.get("slab_mm")
                if not t:                               # older mapping: from the dead load
                    finish = 1.5 if f.get("roof") else 1.0
                    t = round((f["dl"] - finish) / 0.025)
                thick[p["level"]] = float(t)
                where = "roof" if p.get("roof") else ("plinth" if p.get("plinth") else
                                                      "level %d" % p["level"])
                p["sg"] = "%s %s" % (p["mark"], where)
                keep.append(p)
                break
    return sg_slab.design_at(keep, thick)


def fill_footing_positions(record, mp):
    """Older footing records have no x/y: take them from the support nodes."""
    for f in (record or {}).get("footings", []):
        if "x" not in f:
            node = mp["nodes"].get(str(f.get("joint")))
            if node:
                f["x"], f["y"] = node["x_mm"], node["y_mm"]
    return record


def build_groups(mp, beams, cols, footings, s=None):
    """All bar rows (with their Revit geometry), grouped for the workbook.
    Returns (groups, notes)."""
    fill_footing_positions(footings, mp)
    b_rows, n1 = beam_rows(mp, beams, s)
    c_rows, n2 = column_rows(mp, cols, footings, s)
    s_rows, n3 = slab_rows(slab_designs(mp), s)
    f_rows, n4 = footing_rows(footings, s)
    fails = [r["sg"] for r in beams + cols if r["status"] == "FAIL"]
    notes = n1 + n2 + n3 + n4
    if fails:
        notes.append("Members that FAIL the design are left out: " + ", ".join(fails))
    groups = [("Beams", b_rows), ("Columns", c_rows), ("Slabs", s_rows), ("Footings", f_rows)]
    for name, rows in groups:
        for r in rows:
            r["group"] = name
    return groups, notes


# ---------------------------------------------------------------------------
# Workbook
# ---------------------------------------------------------------------------
HEAD = ["Member", "Bar mark", "Description", "Dia (mm)", "Shape code", "Shape", "A (mm)",
        "B (mm)", "C (mm)", "Cutting length (mm)", "No. of members", "Bars per member",
        "Total bars", "Lap per bar (mm)", "Total length (m)", "kg/m", "Weight (kg)", "Notes"]
COL_DIA, COL_LEN, COL_KG = "D", "O", "Q"          # columns the Summary sheet adds up


def sheet_rows(title, items):
    """Rows with live Excel formulas: total bars = members x bars per member,
    total length = bars x (cutting length + laps), kg/m, weight."""
    out = [[title], HEAD]
    for b in items:
        r = len(out) + 1                                 # Excel row number of this line
        out.append([b["member"], b["mark"], b["what"], b["dia"], b["code"], b["shape"], b["A"],
                    b["B"] or "", b["C"] or "", b["cut"], b["members"], b["per_member"],
                    "=K%d*L%d" % (r, r), b["lap_mm"] or "",
                    "=M%d*(J%d+N%d)/1000" % (r, r, r), "=D%d^2/162" % r,
                    "=O%d*P%d" % (r, r), b["note"]])
    last = len(out)
    total = ["Total"] + [""] * (len(HEAD) - 1)
    for col in (12, 14, 16):                             # M, O, Q
        letter = _xl_col(col)
        # an empty group has no rows to add up (SUM(M3:M2) would be circular)
        total[col] = "=SUM(%s3:%s%d)" % (letter, letter, last) if items else 0
    out.append(total)
    return out


def summary_rows(groups, wastage=None):
    """groups = [(sheet name, items)]. Weight and length by diameter (live
    SUMIF formulas), then a wastage line. Returns (rows, diameters, bold rows)."""
    if wastage is None:
        wastage = SETTINGS["wastage"]
    used = sorted(set([b["dia"] for _, items in groups for b in items]))
    last_col = _xl_col(len(used))
    out, bold, total_row = [], [], {}
    for what, col in (("Weight of steel by diameter (kg)", COL_KG),
                      ("Length of steel by diameter (m)", COL_LEN)):
        if out:
            out.append([""])
        bold.extend([len(out), len(out) + 1])
        out.append([what])
        out.append(["Member type"] + ["%d mm" % d for d in used] + ["Total"])
        r0 = len(out) + 1
        for name, items in groups:
            r = len(out) + 1
            cells = ["=SUMIF('%s'!%s:%s,%d,'%s'!%s:%s)" % (name, COL_DIA, COL_DIA, d, name, col, col)
                     for d in used]
            out.append([name] + cells + (["=SUM(B%d:%s%d)" % (r, last_col, r)] if used else [0]))
        r1 = len(out)
        bold.append(len(out))
        total_row[col] = len(out) + 1
        out.append(["Total"] + ["=SUM(%s%d:%s%d)" % (_xl_col(c), r0, _xl_col(c), r1)
                                for c in range(1, len(used) + 2)])
    out.append([""])
    w = len(out) + 1
    out.append(["Wastage (%)", wastage])
    bold.append(len(out))
    kg = total_row[COL_KG]
    out.append(["Weight to order (kg)"] + ["=%s%d*(1+$B$%d/100)" % (_xl_col(c), kg, w)
                                           for c in range(1, len(used) + 2)])
    return out, used, bold


def _xl_col(n):
    s = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def totals_by_dia(groups):
    out = {}
    for _, items in groups:
        for b in items:
            out[b["dia"]] = out.get(b["dia"], 0.0) + b["kg"]
    return out


NOTES = [
    "How this schedule is made (StructGen, IS 456 + IS 2502 practice)",
    "Cutting length = outside dimensions - bend deductions + hooks; rounded up to 10 mm.",
    "Bend deductions: 90 deg = 2d, 135 deg = 3d. Stirrups/ties/links: two 135 deg hooks of 10d.",
    "Stirrup/tie cutting length = 2(A + B) + 2 x 10d - 3 x 2d - 2 x 3d (A x B outside sizes).",
    "Ld = 0.87 fy d / (4 x 2.24) = 48.5d (Fe500, M25, IS 456 cl 26.2.1). A 90 deg bend counts 8d.",
    "Bent legs: long enough for Ld, at least 12d, and must fit the member ('check' note if not).",
    "Beams: 2 top bars run through each beam line; extra top bars run 0.3 x clear span past the support face;",
    "  bottom bars span by span, into the supports (Ld/3 at least, cl 26.2.3.3), bent up at the line ends.",
    "  Stirrups: designed end spacing over a quarter of the clear span at each end, middle spacing between.",
    "Columns: bars from the footing mesh (L-bend) to the top beam (bent in); largest storey bars full height;",
    "  ties at the closest designed pitch over the full height; links hold middle bars (cl 26.5.3.2 b).",
    "Slabs: bottom bars into the beams; top bars over continuous edges 0.3 x clear short span each side;",
    "  half the mid-span steel at discontinuous edges, 0.1 x clear short span (IS 456 Annex D practice);",
    "  corner torsion mesh lx/5, top two layers (the bottom bars give the bottom layers).",
    "Footings: bottom mesh, central band in the short direction (cl 34.3.1 b); ends bent up when Ld is short.",
    "Laps: only where a bar is longer than the 12 m stock length (one Ld per lap). 'Cutting length' is the",
    "  detailed length of the bar; 'Lap per bar' is added to it in 'Total length'.",
    "Total bars = No. of members x Bars per member (members = footings or members with the same mark).",
    "A, B and C are each rounded up to 10 mm for the bender; the cutting length is worked out from the exact",
    "  sizes and then rounded up, so A + B + C by hand can differ from it by up to 20 mm.",
    "Bar positions in Revit follow the bar centre line; lengths here use outside sizes (IS 2502). They can",
    "  differ by about 0.3 %. The Excel file is the one to cut from.",
    "Shape codes A to E are StructGen's own (sheet 'Shapes'), not IS 2502 shape numbers.",
    "Summary: wastage (default 3 %) can be changed in the Summary sheet; 'Weight to order' follows it.",
    "Columns: ties at one pitch over the full height (IS 456 cl 26.5.3.2). Closer confining ties near the",
    "  joints (IS 13920) are NOT included. Column bars run in one length where it is within 12 m stock;",
    "  for buildings of two or more storeys, laps at each floor must be detailed by the engineer.",
    "Not included: slab on ground (SG:GSLAB, not designed), chairs/spacers, dowels, lintels, stairs.",
    "Weight = d^2/162 kg/m. Formulas in the sheets update if you edit a number of bars or a length.",
    "Check against the drawings before cutting. All rules are in SETTINGS in lib/sg_bbs.py.",
]


SHAPES = [
    ["Shape code", "Shape", "What A, B and C are (outside sizes)", "Cutting length"],
    ["A", "Straight", "A = length of the bar", "A"],
    ["B", "L-bar", "A = long leg, B = bent leg (one 90 deg bend)", "A + B - 2d"],
    ["C", "U-bar", "A = middle length, B and C = the two bent legs (two 90 deg bends; legs on the "
     "same side or on opposite sides, see Description)", "A + B + C - 2 x 2d"],
    ["D", "Stirrup / tie", "Closed ring, A x B outside, 135 deg hook of 10d at both ends",
     "2(A + B) + 2 x 10d - 3 x 2d - 2 x 3d"],
    ["E", "Link", "Single leg of length A (outside to outside of the bars it holds), 135 deg hook "
     "of 10d at both ends", "A + 2 x 10d - 2 x 3d"],
]


def workbook(groups, notes):
    """Sheets for sg_xlsx.write: Summary, one per group, Notes."""
    summary, used, bold = summary_rows(groups)
    sheets = [{"name": "Summary", "rows": summary, "bold_rows": bold,
               "widths": [34] + [11] * (len(used) + 1),
               "two_dp_cols": list(range(1, len(used) + 2))}]
    for name, items in groups:
        rows = sheet_rows(name, items)
        sheets.append({"name": name, "rows": rows, "bold_rows": [0, 1, len(rows) - 1],
                       "freeze": 2, "widths": [30, 14, 44, 8, 7, 9, 9, 9, 9, 11, 9, 9, 8, 9, 12,
                                               8, 11, 44],
                       "two_dp_cols": [14, 15, 16]})
    sheets.append({"name": "Shapes", "rows": SHAPES, "bold_rows": [0], "widths": [11, 14, 90, 36]})
    sheets.append({"name": "Notes", "rows": [[t] for t in NOTES] + [[""], ["Checks"]] +
                   [[n] for n in notes], "bold_rows": [0], "widths": [120]})
    return sheets
