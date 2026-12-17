# -*- coding: utf-8 -*-
"""
sg_footing.py - StructGen: isolated footings designed from STAAD reactions,
to IS 456:2000 cl 34 (and cl 31.6 for punching shear).

Pure Python (IronPython 2.7 + Python 3). Tested by dev/test_footing.py.

IN   supports: list of dicts, one per column base
       {"joint": 1001, "col": "C001", "x": mm, "y": mm, "cx": mm, "cy": mm,
        "r": {1: (FX, FY, FZ, MX, MY, MZ), 2: ..., 3: ..., 4: ...}}
       cx = column size along Revit X, cy = along Revit Y.
       r = STAAD support reactions for loads 1 EQ X, 2 EQ Z, 3 DL, 4 LL
           (kN, kN m, STAAD global axes: X = Revit X, Y up, Z = -Revit Y).
OUT  design_all(supports, settings) -> one design per footing, marks F1, F2 ...
     schedule_csv(designs)

METHOD (plain words)
  1. Loads at the footing base. The STAAD support is at Level 1; the footing
     base is `depth` below it, so horizontal reactions add moment:
       about Z (pressure varies along X): Mz - FX * depth
       about X (pressure varies along Y): Mx + FZ * depth
  2. Size (service loads, IS 875 Part 5): DL+LL; DL+-EQ; DL+0.8LL+-0.8EQ.
     P' = 1.1 P (10 % for footing and soil), ex = Mz / P', ey = Mx / P'.
     DL+LL: whole base in contact (6ex/Lx + 6ey/Ly <= 1) and
            q max = P'/A (1 + 6ex/Lx + 6ey/Ly) <= SBC.
     with EQ: part of the base may lift. Pressure on the effective area
            (IS 6403: Lx' = Lx - 2ex, Ly' = Ly - 2ey) <= 1.25 SBC
            (IS 1893 cl 6.3.5.2), and ex <= Lx/4, ey <= Ly/4 (load in the
            middle half, about 3/4 of the base in contact).
     Equal projections, sides rounded up to 50 mm.
  3. Design pressure (factored, the 13 STAAD combinations applied to the same
     reactions, no 10 %: self weight makes no bending): the largest of the
     corner pressure (whole base in contact) or effective-area pressure (part
     lifted), used as uniform over the footing: on the safe side.
  4. Depth: from 300 mm in 50 mm steps until all pass:
       bending at column face   Mu <= 0.133 fck B d^2   (cl 34.2.3)
       one-way shear at d       tau_v <= tau_c (Table 19) (cl 34.2.4.1 a)
       punching at d/2          tau_v <= ks 0.25 sqrt(fck) (cl 31.6.3)
  5. Steel: Annex G, at least 0.12 % of B D (cl 34.5.1 -> slab rule),
     spacing <= 3d and 300 mm; rectangular footing: short-direction bars,
     2/(beta+1) of them in the central band (cl 34.3.1 b).
  6. Development length from column face, Ld = 0.87 fy phi / (4 x 1.6 x 1.4)
     (cl 26.2.1, M25 deformed bars), and bearing at the column base (cl 34.4).
"""
from __future__ import division

import math

import sg_staad
import sg_slab

SETTINGS = {
    "sbc": 250.0,                 # kN/m2 safe bearing capacity (from the soil report)
    "depth": 1500.0,              # mm, footing base below Level 1 (STAAD supports)
    "sbc_eq_increase": 0.25,      # IS 1893 cl 6.3.5.2 / Table 1: check for your soil type
    "eq_max_ecc": 0.25,           # with EQ: e <= 0.25 L (load in the middle half)
    "self_weight_allowance": 0.10,  # 10 % of column load for footing + soil
    "cover": 50.0,                # mm, IS 456 cl 26.4.2.2
    "min_depth": 300.0,           # mm, total footing thickness
    "max_depth": 1200.0,
    "depth_step": 50.0,
    "min_size": 1000.0,           # mm
    "size_step": 50.0,
    "bar_dias": [10, 12, 16],
    "min_spacing": 100.0,
    "tau_bd": 1.4 * 1.6,          # N/mm2, M25, deformed bars in tension (cl 26.2.1.1)
}

# Service (working) combinations, IS 875 Part 5: {load case: factor}, eq flag
SERVICE = [
    ("DL+LL", {3: 1.0, 4: 1.0}, False),
    ("DL+EQX", {3: 1.0, 1: 1.0}, True), ("DL-EQX", {3: 1.0, 1: -1.0}, True),
    ("DL+EQZ", {3: 1.0, 2: 1.0}, True), ("DL-EQZ", {3: 1.0, 2: -1.0}, True),
    ("DL+0.8LL+0.8EQX", {3: 1.0, 4: 0.8, 1: 0.8}, True),
    ("DL+0.8LL-0.8EQX", {3: 1.0, 4: 0.8, 1: -0.8}, True),
    ("DL+0.8LL+0.8EQZ", {3: 1.0, 4: 0.8, 2: 0.8}, True),
    ("DL+0.8LL-0.8EQZ", {3: 1.0, 4: 0.8, 2: -0.8}, True),
]


def _combine(r, factors):
    total = [0.0] * 6
    for load, f in factors.items():
        vals = r.get(load)
        if vals is None:
            raise ValueError("reaction for load %d missing" % load)
        for i in range(6):
            total[i] += f * vals[i]
    return total


def lever_m(sup, s):
    """Height from the STAAD support to the footing base (m). Place Footings
    sets sup["lever_mm"]: about the footing thickness once the columns run down
    to the footings, or the full depth while the supports are at Level 1."""
    return sup.get("lever_mm", s["depth"]) / 1000.0


def base_loads(r, factors, depth_m):
    """(P, Mx_base, Mz_base) in kN, kN m for one combination."""
    fx, fy, fz, mx, my, mz = _combine(r, factors)
    return fy, mx + fz * depth_m, mz - fx * depth_m


def pressures(P, Mx, Mz, Lx, Ly, allowance):
    """Soil pressure under the footing (kN/m2). Lx, Ly in m.
    Returns (q max, full contact?, ex, ey). With the whole base in contact
    q max is the corner pressure; otherwise the effective-area pressure."""
    Pt = (1.0 + allowance) * P
    if Pt <= 0.0:
        return float("inf"), False, float("inf"), float("inf")
    ex, ey = abs(Mz) / Pt, abs(Mx) / Pt
    k = 6.0 * ex / Lx + 6.0 * ey / Ly
    if k <= 1.0:
        return Pt / (Lx * Ly) * (1.0 + k), True, ex, ey
    lx, ly = Lx - 2.0 * ex, Ly - 2.0 * ey
    if lx <= 0.0 or ly <= 0.0:
        return float("inf"), False, ex, ey
    return Pt / (lx * ly), False, ex, ey


def _round_up(v, step):
    return math.ceil(v / step - 1e-9) * step


def size_footing(sup, s):
    """Smallest Lx x Ly (mm) with equal projections passing every service case."""
    cx, cy = sup["cx"], sup["cy"]
    h = lever_m(sup, s)
    p0 = max(base_loads(sup["r"], SERVICE[0][1], h)[0], 1.0)
    A = (1.0 + s["self_weight_allowance"]) * p0 / s["sbc"] * 1.0e6      # mm2
    # (cx + 2a)(cy + 2a) = A  ->  4a^2 + 2(cx+cy)a + cx cy - A = 0
    a = (-2.0 * (cx + cy) + math.sqrt(4.0 * (cx + cy) ** 2 - 16.0 * (cx * cy - A))) / 8.0
    a = max(a, (s["min_size"] - min(cx, cy)) / 2.0)
    a = _round_up(a, s["size_step"] / 2.0)
    uplift = [name for name, f, eq in SERVICE if base_loads(sup["r"], f, h)[0] <= 0.0]
    for _ in range(200):
        # sides rounded up to 50 mm (site sizes); projections stay nearly equal
        Lx = _round_up(cx + 2 * a, s["size_step"])
        Ly = _round_up(cy + 2 * a, s["size_step"])
        worst = None
        ok = True
        for name, f, eq in SERVICE:
            if name in uplift:
                continue                    # net tension: flagged, not sized for
            P, Mx, Mz = base_loads(sup["r"], f, h)
            lx, ly = Lx / 1000.0, Ly / 1000.0
            qmax, full, ex, ey = pressures(P, Mx, Mz, lx, ly, s["self_weight_allowance"])
            allow = s["sbc"] * ((1.0 + s["sbc_eq_increase"]) if eq else 1.0)
            if qmax > allow:
                ok = False
            if not eq and not full:
                ok = False                  # DL+LL: whole base must press on soil
            if eq and (ex > s["eq_max_ecc"] * lx or ey > s["eq_max_ecc"] * ly):
                ok = False
            ratio = qmax / allow
            what = "pressure"
            if eq:
                e_ratio = max(ex / lx, ey / ly) / s["eq_max_ecc"]
                if e_ratio > ratio:
                    ratio, what = e_ratio, "eccentricity"
            elif not full:
                ratio, what = max(ratio, 1.0 + 1e-6), "lift under DL+LL"
            if worst is None or ratio > worst[0]:
                worst = (ratio, name, qmax, full, allow, what)
        if ok:
            return Lx, Ly, worst, uplift
        a += s["size_step"] / 2.0
    return Lx, Ly, worst, uplift


def design_pressure(sup, Lx, Ly, s):
    """Largest factored corner pressure over the 13 STAAD combinations (kN/m2)."""
    h = lever_m(sup, s)
    best = (0.0, None, 0.0)
    for no, title, f in sg_staad.COMBINATIONS:
        P, Mx, Mz = base_loads(sup["r"], f, h)
        qmax, full, ex, ey = pressures(P, Mx, Mz, Lx / 1000.0, Ly / 1000.0, 0.0)
        if qmax > best[0]:
            best = (qmax, title, P)
    return best


def _bars(ast, width, d, s):
    """Bars across a width (mm) giving at least ast (mm2)."""
    smax = min(3.0 * d, 300.0)
    for dia in s["bar_dias"]:
        a = math.pi * dia * dia / 4.0
        spacing = math.floor(min(width * a / max(ast, 1e-6), smax) / 10.0) * 10.0
        if spacing >= s["min_spacing"]:
            n = int(math.floor(width / spacing)) + 1
            return {"dia": dia, "spacing": spacing, "n": n, "ast": n * a,
                    "text": "%d mm @ %d c/c" % (dia, spacing)}
    return None


def _check_depth(sup, Lx, Ly, qu, D, s):
    fck, fy = s["fck"], s["fy"]
    cx, cy = sup["cx"], sup["cy"]
    phi = 12.0
    d = D - s["cover"] - 1.5 * phi           # inner layer, on the safe side
    q = qu / 1000.0                         # kN/m2 -> N/mm2 (1 kN/m2 = 0.001 N/mm2)
    res = {"D": D, "d": d, "fails": []}
    steel = {}
    for name, L, B, c in (("X", Lx, Ly, cx), ("Y", Ly, Lx, cy)):
        a = (L - c) / 2.0                   # projection from column face
        mu = q * B * a * a / 2.0            # N mm, over the full width B
        mu_lim = 0.133 * fck * B * d * d
        if mu > mu_lim:
            res["fails"].append("bending %s: Mu %.0f > Mu,lim %.0f kN m" % (name, mu / 1e6, mu_lim / 1e6))
            continue
        k = 4.6 * mu / (fck * B * d * d)
        ast = 0.5 * fck / fy * (1.0 - math.sqrt(1.0 - k)) * B * d
        ast = max(ast, 0.0012 * B * D)
        steel[name] = {"mu": mu / 1e6, "ast_req": ast, "width": B, "proj": a}
        # one-way shear at d from the column face
        vu = q * B * max(a - d, 0.0)
        tv = vu / (B * d)
        pt = 100.0 * ast / (B * d)
        tc = sg_slab.tau_c(pt)
        steel[name].update({"vu": vu / 1e3, "tau_v": tv, "tau_c": tc})
        if tv > tc:
            res["fails"].append("one-way shear %s: %.2f > %.2f N/mm2" % (name, tv, tc))
    # punching shear at d/2 from the column faces
    b0 = 2.0 * ((cx + d) + (cy + d))
    vp = q * (Lx * Ly - (cx + d) * (cy + d))
    tvp = vp / (b0 * d)
    ks = min(1.0, 0.5 + min(cx, cy) / max(cx, cy))
    tcp = ks * 0.25 * math.sqrt(fck)
    res["punching"] = {"vu": vp / 1e3, "tau_v": tvp, "allowed": tcp}
    if tvp > tcp:
        res["fails"].append("punching: %.2f > %.2f N/mm2" % (tvp, tcp))
    res["steel"] = steel
    return res


def design_footing(sup, settings=None):
    s = dict(sg_staad.SETTINGS)
    s.update(SETTINGS)
    if settings:
        s.update(settings)
    Lx, Ly, worst, uplift = size_footing(sup, s)
    qu, qu_case, pu = design_pressure(sup, Lx, Ly, s)
    h = lever_m(sup, s)
    pu_max = max([base_loads(sup["r"], f, h)[0] for no, t, f in sg_staad.COMBINATIONS])
    D = s["min_depth"]
    while True:
        res = _check_depth(sup, Lx, Ly, qu, D, s)
        if not res["fails"] or D >= s["max_depth"]:
            break
        D += s["depth_step"]
    res.update({"support": sup, "Lx": Lx, "Ly": Ly, "qu": qu, "qu_case": qu_case,
                "service": {"ratio": worst[0], "case": worst[1], "qmax": worst[2],
                            "full_contact": worst[3], "allowed": worst[4],
                            "governs": worst[5]}})
    notes = []
    if uplift:
        res["fails"].append("column pulls up (net tension) under %s: needs an anchor/"
                            "bigger footing designed by hand" % ", ".join(uplift))
    # bars, with the central band for rectangular footings (cl 34.3.1 b)
    bars = {}
    for name in ("X", "Y"):
        st = res["steel"].get(name)
        if not st:
            continue
        b = _bars(st["ast_req"], st["width"], res["d"], s)
        if b is None:
            res["fails"].append("steel %s: bars too close" % name)
            continue
        bars[name] = b
        # development length from the column face (cl 26.2.1)
        ld = 0.87 * s["fy"] * b["dia"] / (4.0 * s["tau_bd"])
        avail = st["proj"] - s["cover"]
        b["ld"], b["ld_avail"] = ld, avail
        if avail < ld:
            notes.append("bars %s: Ld %.0f > %.0f mm available; bend the bar ends up"
                         % (name, ld, avail))
    if abs(Lx - Ly) > 1.0 and "X" in bars and "Y" in bars:
        short = "X" if Lx < Ly else "Y"
        beta = max(Lx, Ly) / min(Lx, Ly)
        band = min(Lx, Ly)
        total = res["steel"][short]["ast_req"]
        in_band = total * 2.0 / (beta + 1.0)
        bb = _bars(in_band, band, res["d"], s)
        bars["band"] = {"direction": short, "width": band, "ast": in_band,
                        "bars": bb, "text": (bb["text"] if bb else "-")}
    res["bars"] = bars
    # bearing at the column base (cl 34.4)
    a1 = Lx * Ly
    a2 = sup["cx"] * sup["cy"]
    allow_b = 0.45 * s["fck"] * min(2.0, math.sqrt(a1 / a2))
    fb = pu_max * 1e3 / a2
    res["bearing"] = {"stress": fb, "allowed": allow_b}
    if fb > allow_b:
        notes.append("bearing at column base %.1f > %.1f N/mm2: dowels/pedestal needed"
                     % (fb, allow_b))
    res["notes"] = notes
    res["ok"] = not res["fails"] and res["service"]["ratio"] <= 1.0 + 1e-6
    return res


def design_all(supports, settings=None):
    designs = [design_footing(sup, settings) for sup in supports]
    # Same size, depth and bars -> same mark. Biggest first: F1, F2 ...
    def key(r):
        bx = r["bars"].get("X", {}).get("text", "")
        by = r["bars"].get("Y", {}).get("text", "")
        return (r["Lx"], r["Ly"], r["D"], bx, by)
    groups = sorted(set([key(r) for r in designs]),
                    key=lambda k: (-k[0] * k[1], -k[2], k))
    marks = dict((k, "F%d" % (i + 1)) for i, k in enumerate(groups))
    for r in designs:
        r["mark"] = marks[key(r)]
        r["type_name"] = "SG %s %.0fx%.0fx%.0f" % (r["mark"], r["Lx"], r["Ly"], r["D"])
    designs.sort(key=lambda r: (int(r["mark"][1:]), r["support"]["col"]))
    return designs


SCHEDULE_COLUMNS = ["Footing", "Column", "Lx x Ly x D (mm)", "Bars along X",
                    "Bars along Y", "Central band", "Size set by (service)",
                    "Punching tau_v / allowed", "Status"]


def schedule_rows(designs):
    rows = []
    for r in designs:
        sv, pn = r["service"], r["punching"]
        band = r["bars"].get("band")
        rows.append([
            r["mark"], r["support"]["col"],
            "%.0f x %.0f x %.0f" % (r["Lx"], r["Ly"], r["D"]),
            r["bars"].get("X", {}).get("text", "-"),
            r["bars"].get("Y", {}).get("text", "-"),
            ("%s in middle %.0f mm (%s bars)" % (band["text"], band["width"], band["direction"])
             if band else "-"),
            ("q %.0f / %.0f kN/m2 (%s)" % (sv["qmax"], sv["allowed"], sv["case"])
             if sv["governs"] == "pressure" else
             "e = %.2f of limit L/4 (%s)" % (sv["ratio"], sv["case"])
             if sv["governs"] == "eccentricity" else sv["governs"]),
            "%.2f / %.2f" % (pn["tau_v"], pn["allowed"]),
            "OK" if r["ok"] else "CHECK",
        ])
    return rows


def schedule_csv(designs):
    lines = [",".join(SCHEDULE_COLUMNS + ["qu kN/m2", "qu from", "d mm", "Notes"])]
    for r, row in zip(designs, schedule_rows(designs)):
        notes = "; ".join(r["fails"] + r["notes"])
        vals = row + ["%.1f" % r["qu"], r["qu_case"], "%.0f" % r["d"], notes]
        lines.append(",".join([str(v).replace(",", ";") for v in vals]))
    return "\n".join(lines) + "\n"


def supports_from(reactions, mapping, problems, col_b=230.0, col_h=300.0):
    """STAAD supports with their reactions (loads 1-4) and column sizes.
    reactions = sg_results.parse_reactions(text). Problems are appended."""
    cols_at = {}
    for no, m in mapping["members"].items():
        if m["kind"] == "COL":
            cols_at.setdefault(int(m["i"]), m)
    out = []
    for joint in mapping["supports"]:
        node = mapping["nodes"][str(joint)]
        r = reactions.get(int(joint), {})
        missing = [k for k in (1, 2, 3, 4) if k not in r]
        if missing:
            problems.append("Joint {} ({}): no reactions for load(s) {} in the .anl."
                            .format(joint, node["col"], ", ".join(map(str, missing))))
            continue
        col = cols_at.get(int(joint))
        cx = col["b_mm"] if col else col_b
        cy = col["h_mm"] if col else col_h
        out.append({"joint": int(joint), "col": node["col"], "x": node["x_mm"],
                    "y": node["y_mm"], "z": node["z_mm"], "cx": cx, "cy": cy, "r": r})
    return out


def design_from(supports, sbc, depth, base_z):
    """Footing designs with the base `depth` below the level at base_z (mm):
    the arm of the horizontal reactions is support height - footing base."""
    footing_base = base_z - depth
    for sup in supports:
        sup["lever_mm"] = max(sup["z"] - footing_base, 0.0)
    return design_all(supports, {"sbc": sbc, "depth": depth})


def to_record(designs, sbc, depth, base_z):
    """What the bar schedule needs, as plain JSON-able data."""
    out = {"sbc": sbc, "depth": depth, "base_z": base_z, "footings": []}
    for r in designs:
        sup = r["support"]
        bars = {}
        for k in ("X", "Y"):
            b = r["bars"].get(k)
            if b:
                bars[k] = {"dia": b["dia"], "spacing": b["spacing"], "n": b["n"],
                           "ld": b.get("ld", 0.0), "ld_avail": b.get("ld_avail", 0.0)}
        band = r["bars"].get("band")
        if band and band.get("bars"):
            bars["band"] = {"direction": band["direction"], "width": band["width"],
                            "dia": band["bars"]["dia"], "spacing": band["bars"]["spacing"]}
        out["footings"].append({"mark": r["mark"], "col": sup["col"], "joint": sup["joint"],
                                "x": sup["x"], "y": sup["y"],
                                "Lx": r["Lx"], "Ly": r["Ly"], "D": r["D"],
                                "cx": sup["cx"], "cy": sup["cy"],
                                # top of the footing AS PLACED in Revit (base + thickness).
                                # The STAAD support can be at another level (first pass,
                                # or depth / thickness changed since the last export).
                                "top_z": base_z - depth + r["D"], "support_z": sup["z"],
                                "bars": bars, "ok": r.get("ok", True)})
    return out
