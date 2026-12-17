# -*- coding: utf-8 -*-
"""IS 456:2000 design of RC beams and columns (limit state).

Pure Python: runs in IronPython 2.7 (pyRevit) and CPython 3 (tests).
Input = design actions in kN, kNm, mm. Reading them from STAAD is in
sg_results.py; this file only does the code checks.

Beams   : flexure (singly / doubly, Annex G and cl 38.1), min/max steel
          (cl 26.5.1.1), bars in one layer (cl 26.3.2), shear (cl 40,
          Table 19 / 20), torsion by equivalent moment and shear (cl 41),
          deflection (cl 23.2.1).
Columns : strain compatibility (cl 39.1 / 38.1), biaxial bending (cl 39.6),
          minimum eccentricity (cl 25.4), slender columns (cl 39.7),
          0.8-4 % steel, bar spacing (cl 26.5.3), ties (cl 26.5.3.2).
"""
from __future__ import division
import math

SETTINGS = {
    "fck": 25.0,                 # N/mm2
    "fy": 500.0,                 # N/mm2
    "es": 200000.0,              # N/mm2
    "beam_cover": 30.0,          # nominal cover to stirrups, moderate exposure (Table 16)
    "col_cover": 40.0,           # nominal cover to ties (cl 26.4.2.1)
    "stirrup_dia": 8.0,
    "stirrup_dias": [8.0, 10.0],
    "stirrup_legs": 2,
    "tie_dia": 8.0,
    "beam_bars": [12.0, 16.0, 20.0, 25.0],
    "beam_through_bars": [12.0, 16.0, 20.0],     # 2 top bars right through
    "col_bars": [12.0, 16.0, 20.0, 25.0],
    "agg": 20.0,                 # max aggregate (clear spacing >= agg + 5)
    "min_stirrup_spacing": 100.0,
    "spacing_step": 25.0,
    "beam_basic_ld_continuous": 26.0,
    "beam_basic_ld_simple": 20.0,
    "col_k": 1.2,                # effective length factor, sway frame (Annex E)
    "col_steel_min": 0.8,        # % (cl 26.5.3.1 a)
    "col_steel_max": 4.0,        # % (6 % allowed; 4 % leaves room for laps)
    "col_max_bar_spacing": 300.0,  # along the face (cl 26.5.3.1 g)
    "beam_depth_for_clear_height": 450.0,
    # cl 41.1: torsion from compatibility in a frame may be ignored. False =
    # ignore it, but report it when Mt is over 20 % of the moment.
    "design_torsion": False,
}

AREA = lambda dia: math.pi * dia * dia / 4.0


# ---------------------------------------------------------------------------
# Material models
# ---------------------------------------------------------------------------
def steel_stress(strain, fy, es=200000.0):
    """Design stress for a strain (signed), IS 456 Fig. 23A (cold worked
    bars, Fe415/Fe500) or Fig. 23B (fy <= 250, elastic-plastic)."""
    e = abs(strain)
    fyd = 0.87 * fy
    if fy <= 250.0:
        f = min(e * es, fyd)
    else:
        pts = [(0.80, 0.0), (0.85, 0.0001), (0.90, 0.0003), (0.95, 0.0007),
               (0.975, 0.001), (1.0, 0.002)]
        curve = [(r * fyd / es + inel, r * fyd) for r, inel in pts]
        if e <= curve[0][0]:
            f = e * es
        elif e >= curve[-1][0]:
            f = fyd
        else:
            f = fyd
            for i in range(len(curve) - 1):
                (e1, f1), (e2, f2) = curve[i], curve[i + 1]
                if e1 <= e <= e2:
                    f = f1 + (f2 - f1) * (e - e1) / (e2 - e1)
                    break
    return f if strain >= 0 else -f


def concrete_stress(strain, fck):
    """Parabolic-rectangular block, compression positive (cl 38.1, Fig. 21)."""
    if strain <= 0.0:
        return 0.0
    peak = 0.446 * fck
    if strain >= 0.002:
        return peak
    r = strain / 0.002
    return peak * (2.0 * r - r * r)


def tau_c(pt, fck):
    """Table 19 by its own formula (SP 16): beta = 0.8 fck / (6.89 pt) >= 1."""
    pt = max(0.15, min(pt, 3.0))
    beta = max(1.0, 0.8 * fck / (6.89 * pt))
    return 0.85 * math.sqrt(0.8 * fck) * (math.sqrt(1.0 + 5.0 * beta) - 1.0) / (6.0 * beta)


def tau_c_max(fck):
    """Table 20."""
    table = [(15.0, 2.5), (20.0, 2.8), (25.0, 3.1), (30.0, 3.5), (35.0, 3.7), (40.0, 4.0)]
    if fck <= table[0][0]:
        return table[0][1]
    for (f1, t1), (f2, t2) in zip(table, table[1:]):
        if f1 <= fck <= f2:
            return t1 + (t2 - t1) * (fck - f1) / (f2 - f1)
    return table[-1][1]


def round_down(value, step):
    return math.floor(value / step + 1e-9) * step


def kt_factor(fs, pt):
    """Fig. 4 modification factor for tension steel (usual curve fit)."""
    pt = max(pt, 0.1)
    kt = 1.0 / (0.225 + 0.00322 * fs - 0.625 * math.log10(1.0 / pt))
    return max(0.0, min(kt, 2.0))


# ---------------------------------------------------------------------------
# Beams
# ---------------------------------------------------------------------------
def xu_max_ratio(fy, es=200000.0):
    """cl 38.1 note: xu,max / d = 0.0035 / (0.0055 + 0.87 fy / Es)."""
    return 0.0035 / (0.0055 + 0.87 * fy / es)


def mu_lim(b, d, fck, fy):
    """kNm, cl 38.1 / Annex G-1.1."""
    xm = xu_max_ratio(fy) * d
    return 0.36 * fck * b * xm * (d - 0.42 * xm) / 1.0e6


def flexure_steel(mu, b, d, dc, fck, fy):
    """Required tension (Ast) and compression (Asc) steel, mm2, for mu kNm.
    dc = depth of the compression steel from the compression face."""
    mu = abs(mu)
    lim = mu_lim(b, d, fck, fy)
    if mu <= lim:
        r = 4.6 * mu * 1.0e6 / (fck * b * d * d)
        ast = 0.5 * fck / fy * (1.0 - math.sqrt(max(0.0, 1.0 - r))) * b * d
        return ast, 0.0, False
    xm = xu_max_ratio(fy) * d
    esc = 0.0035 * (xm - dc) / xm
    fsc = steel_stress(esc, fy)
    asc = (mu - lim) * 1.0e6 / ((fsc - 0.446 * fck) * (d - dc))
    ast = 0.36 * fck * b * xm / (0.87 * fy) + asc * (fsc - 0.446 * fck) / (0.87 * fy)
    return ast, asc, True


def bars_fit(n, dia, width, agg):
    """n bars of dia in one layer across `width` (inside the stirrups)."""
    if n < 2:
        return n * dia <= width
    clear = (width - n * dia) / (n - 1)
    return clear >= max(dia, agg + 5.0) - 1e-6


def pick_bars(area, width, s, dias=None, min_n=2):
    """Fewest-area single layer (n, dia) with n x A(dia) >= area. None if
    nothing fits in one layer."""
    best = None
    for dia in (dias or s["beam_bars"]):
        n = max(min_n, int(math.ceil(area / AREA(dia) - 1e-9)))
        if not bars_fit(n, dia, width, s["agg"]):
            continue
        a = n * AREA(dia)
        if best is None or a < best[0] - 1e-6 or (abs(a - best[0]) < 1e-6 and n < best[1]):
            best = (a, n, dia)
    return None if best is None else (best[1], best[2])


def pick_top(need1, need2, width, s):
    """2 through bars + extra bars at each support, same face, one layer.
    Returns (through_dia, (n1, dia1), (n2, dia2)) with the least steel."""
    best = None
    for t in s["beam_through_bars"]:
        ends = []
        for need in (need1, need2):
            rest = need - 2 * AREA(t)
            if rest <= 1e-6:
                ends.append((0, 0.0))
                continue
            pick = None
            for dia in s["beam_bars"]:
                n = int(math.ceil(rest / AREA(dia) - 1e-9))
                if not bars_fit(2 + n, max(t, dia), width, s["agg"]):
                    continue
                a = n * AREA(dia)
                if pick is None or a < pick[0] - 1e-6:
                    pick = (a, n, dia)
            if pick is None:
                ends = None
                break
            ends.append((pick[1], pick[2]))
        if ends is None:
            continue
        cost = 2 * AREA(t) + 0.3 * sum([n * AREA(dia) for n, dia in ends])
        if best is None or cost < best[0] - 1e-6:
            best = (cost, t, ends[0], ends[1])
    return None if best is None else (best[1], best[2], best[3])


def stirrup_spacing(vu, tu, b, D, d, ast_end, s):
    """Spacing (mm) and stirrup dia for one end; None spacing if the
    section is too small (tau_v > tau_c,max)."""
    fck, fy = s["fck"], s["fy"]
    legs = s["stirrup_legs"]
    ve = abs(vu) + 1.6 * abs(tu) * 1.0e3 / b       # cl 41.3.1, kN (tu kNm, b mm)
    tv = ve * 1.0e3 / (b * d)
    out = {"Ve": ve, "tau_v": tv, "tau_c": tau_c(100.0 * ast_end / (b * d), fck)}
    if tv > tau_c_max(fck):
        out.update({"ok": False, "sv": None, "dia": None,
                    "why": "tau_v {:.2f} > tau_c,max {:.1f}: make the beam bigger".format(
                        tv, tau_c_max(fck))})
        return out
    for dia in s["stirrup_dias"]:
        asv = legs * AREA(dia)
        cover = s["beam_cover"]
        x1 = b - 2 * cover - dia                       # c/c of stirrup legs
        y1 = D - 2 * cover - dia
        limits = [0.75 * d, 300.0, 0.87 * fy * asv / (0.4 * b)]   # cl 26.5.1.5, 26.5.1.6
        if abs(tu) > 1e-6:
            b1, d1 = x1, y1
            tu_n = abs(tu) * 1.0e6
            limits.append(0.87 * fy * asv / (tu_n / (b1 * d1) + abs(vu) * 1.0e3 / (2.5 * d1)))
            if tv > out["tau_c"]:
                limits.append(0.87 * fy * asv / ((tv - out["tau_c"]) * b))
            limits += [x1, (x1 + y1) / 4.0]          # cl 26.5.1.7
        else:
            vus = (tv - out["tau_c"]) * b * d
            if vus > 0:
                limits.append(0.87 * fy * asv * d / vus)   # cl 40.4 a
        sv = round_down(min(limits), s["spacing_step"])
        if sv >= s["min_stirrup_spacing"]:
            out.update({"ok": True, "sv": sv, "dia": dia, "legs": legs})
            return out
    out.update({"ok": False, "sv": None, "dia": None,
                "why": "stirrups closer than {:.0f} mm needed".format(s["min_stirrup_spacing"])})
    return out


def design_beam(b, D, span_mm, actions, settings=None):
    """actions (kN, kNm, all >= 0): hog1, hog2 (support moments), sag (span),
    v1, v2 (end shears), t (torsion, optional). Returns a dict."""
    s = dict(SETTINGS)
    s.update(settings or {})
    fck, fy = s["fck"], s["fy"]
    tu = abs(actions.get("t", 0.0))
    mt = tu * (1.0 + D / b) / 1.7                     # cl 41.4.2
    notes = []
    if not s["design_torsion"]:
        biggest = max([abs(actions.get(k, 0.0)) for k in ("hog1", "hog2", "sag")] + [1e-9])
        if mt > 0.2 * biggest:
            notes.append("torsion {:.1f} kNm ignored (compatibility, cl 41.1); check if the "
                         "beam carries a cantilever or eccentric load".format(tu))
        tu = mt = 0.0
    hog = [abs(actions.get("hog1", 0.0)), abs(actions.get("hog2", 0.0))]
    sag = abs(actions.get("sag", 0.0))
    width = b - 2.0 * (s["beam_cover"] + s["stirrup_dia"])
    status = "OK"
    if mt > 0:
        notes.append("torsion {:.1f} kNm included (Mt = {:.1f} kNm)".format(tu, mt))

    def eff_depth(dia):
        return D - s["beam_cover"] - s["stirrup_dia"] - dia / 2.0

    # Bar choice and depth depend on each other: start with 16 mm, redo once
    dia_guess = 16.0
    for _ in range(3):
        d = eff_depth(dia_guess)
        dc = s["beam_cover"] + s["stirrup_dia"] + dia_guess / 2.0
        a_min = 0.85 * b * d / fy
        a_max = 0.04 * b * D
        need_top, need_bot = [], 0.0
        doubly = False
        for m in hog:
            ast, asc, dbl = flexure_steel(m + mt, b, d, dc, fck, fy)
            need_top.append(max(ast, a_min))
            need_bot = max(need_bot, asc)
            doubly = doubly or dbl
        ast, asc, dbl = flexure_steel(sag + mt, b, d, dc, fck, fy)
        need_bot = max(need_bot, ast, a_min)
        top_comp = asc                                  # compression in the span: top through bars
        doubly = doubly or dbl
        # cl 41.4.2.1: with Mt > Mu the face in compression needs Mt - Mu
        if mt > 0:
            for m in hog:
                if mt > m:
                    need_bot = max(need_bot, flexure_steel(mt - m, b, d, dc, fck, fy)[0])
        bottom = pick_bars(need_bot, width, s)
        top = pick_top(max(need_top[0], top_comp), max(need_top[1], top_comp), width, s)
        if bottom is None or top is None:
            break
        if top_comp > 2 * AREA(top[0]):              # span compression on 2 through bars
            fits = [t for t in s["beam_through_bars"] if 2 * AREA(t) >= top_comp]
            if not fits:
                top = None
                break
            top = (fits[0], top[1], top[2])
        new_guess = max(bottom[1], top[0], top[1][1], top[2][1])
        if new_guess == dia_guess:
            break
        dia_guess = new_guess

    out = {"b": b, "D": D, "span": span_mm, "d": d, "doubly": doubly, "Mt": mt,
           "need_top": need_top, "need_bot": need_bot, "a_min": a_min, "a_max": a_max,
           "Mu_lim": mu_lim(b, d, fck, fy), "notes": notes}
    if bottom is None or top is None:
        out.update({"status": "FAIL", "bottom": bottom, "top": top})
        notes.append("bars do not fit in one layer: make the beam wider or deeper")
        return out
    out["bottom"] = bottom
    out["top_through"] = top[0]
    out["top_extra"] = [top[1], top[2]]
    a_bot = bottom[0] * AREA(bottom[1])
    a_top = [2 * AREA(top[0]) + n * AREA(dia) for n, dia in (top[1], top[2])]
    out["a_bot"], out["a_top"] = a_bot, a_top
    if max([a_bot] + a_top) > a_max:
        status = "FAIL"
        notes.append("steel over 4 % of bD (cl 26.5.1.1 b): make the beam bigger")
    if doubly:
        notes.append("doubly reinforced (Mu > Mu,lim {:.1f} kNm)".format(out["Mu_lim"]))
        if status == "OK":
            status = "CHECK"

    # Shear at each end (tension steel at a support = top steel there)
    out["shear"] = []
    for k, v in enumerate((actions.get("v1", 0.0), actions.get("v2", 0.0))):
        sh = stirrup_spacing(v, tu, b, D, d, a_top[k], s)
        out["shear"].append(sh)
        if not sh["ok"]:
            status = "FAIL"
            notes.append("end {}: {}".format(k + 1, sh["why"]))
    if all([sh["ok"] for sh in out["shear"]]):
        # middle half: from the largest shear there if given, else the end shear
        v_mid = actions.get("v_mid")
        ends = min([sh["sv"] for sh in out["shear"]])
        if v_mid is None:
            out["sv_mid"] = ends
        else:
            sh = stirrup_spacing(v_mid, tu, b, D, d, a_bot, s)
            out["sv_mid"] = max(ends, sh["sv"]) if sh["ok"] else ends

    # Deflection (cl 23.2.1): span/d <= basic x kt
    continuous = min(hog) >= 0.5 * sag if sag > 0 else True
    basic = s["beam_basic_ld_continuous"] if continuous else s["beam_basic_ld_simple"]
    if span_mm > 10000.0:
        basic *= 10000.0 / span_mm
    fs = 0.58 * fy * max(need_bot, 1e-6) / a_bot
    kt = kt_factor(fs, 100.0 * a_bot / (b * d))
    allowed = basic * kt
    out["defl"] = {"l_d": span_mm / d, "allowed": allowed, "basic": basic, "kt": kt}
    if span_mm / d > allowed:
        status = "FAIL"
        notes.append("deflection: span/d {:.1f} > {:.1f}: make the beam deeper".format(
            span_mm / d, allowed))
    out["status"] = status
    return out


def beam_text(r):
    """Short text for Revit / schedules:
    Bot 3-16 | Top 2-12 thru +1-16 start +2-12 end | 2L-8 @ 125/175/125"""
    if r.get("top_through") is None:
        return "FAIL: " + "; ".join(r["notes"])
    top = "Top 2-{:.0f} thru".format(r["top_through"])
    for (n, dia), where in zip(r["top_extra"], ("start", "end")):
        if n:
            top += " +{}-{:.0f} {}".format(n, dia, where)
    sh = r.get("shear") or []
    st = ""
    if sh and all([x["ok"] for x in sh]):
        st = " | {}L-{:.0f} @ {:.0f}/{:.0f}/{:.0f}".format(
            sh[0]["legs"], max(sh[0]["dia"], sh[1]["dia"]), sh[0]["sv"], r["sv_mid"], sh[1]["sv"])
    return "Bot {}-{:.0f} | {}{}".format(r["bottom"][0], r["bottom"][1], top, st)


# ---------------------------------------------------------------------------
# Columns
# ---------------------------------------------------------------------------
def column_bars(bx, by, nx, ny, dia, cover, tie):
    """Bar positions (x, y) from the centre: nx bars on each face parallel to
    X (corners included), ny on each face parallel to Y."""
    c = cover + tie + dia / 2.0
    hx, hy = bx / 2.0 - c, by / 2.0 - c
    pts = set()
    for i in range(nx):
        x = -hx + 2.0 * hx * i / (nx - 1)
        pts.add((round(x, 3), round(-hy, 3)))
        pts.add((round(x, 3), round(hy, 3)))
    for j in range(ny):
        y = -hy + 2.0 * hy * j / (ny - 1)
        pts.add((round(-hx, 3), round(y, 3)))
        pts.add((round(hx, 3), round(y, 3)))
    return sorted(pts)


def section_forces(depth, width, bars_u, area, xu, fck, fy, es=200000.0, strips=60):
    """(P kN, M kNm about the centroid) for neutral axis depth xu (mm from the
    compression face). bars_u: bar distances from the centroid toward the
    compression face (mm)."""
    D = depth
    if xu <= D:
        def strain(y):
            return 0.0035 * (xu - y) / xu
    else:
        pivot = 3.0 * D / 7.0                          # cl 39.1 b
        def strain(y):
            return 0.002 * (xu - y) / (xu - pivot)
    p = m = 0.0
    h = D / strips
    for i in range(strips):
        y = (i + 0.5) * h
        f = concrete_stress(strain(y), fck) * width * h
        p += f
        m += f * (D / 2.0 - y)
    for u in bars_u:
        y = D / 2.0 - u
        e = strain(y)
        f = (steel_stress(e, fy, es) - concrete_stress(e, fck)) * area
        p += f
        m += f * u
    return p / 1.0e3, m / 1.0e6


def moment_capacity(depth, width, bars_u, area, pu, s):
    """Uniaxial moment capacity (kNm) at axial load pu (kN, compression +).
    None if pu is outside the section's axial range."""
    fck, fy = s["fck"], s["fy"]
    lo, hi = 1e-3 * depth, 60.0 * depth
    p_lo = section_forces(depth, width, bars_u, area, lo, fck, fy)[0]
    p_hi = section_forces(depth, width, bars_u, area, hi, fck, fy)[0]
    if pu < p_lo or pu > p_hi:
        return None
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        if section_forces(depth, width, bars_u, area, mid, fck, fy)[0] < pu:
            lo = mid
        else:
            hi = mid
    return abs(section_forces(depth, width, bars_u, area, 0.5 * (lo + hi), fck, fy)[1])


def balanced_load(depth, width, bars_u, area, s):
    """Pb (kN): tension steel at 0.87 fy / Es + 0.002 when concrete is at 0.0035."""
    d = depth / 2.0 + max([-u for u in bars_u])
    xb = d * 0.0035 / (0.0035 + 0.002 + 0.87 * s["fy"] / s["es"])
    return section_forces(depth, width, bars_u, area, xb, s["fck"], s["fy"])[0]


def alpha_n(pu, puz):
    r = pu / puz
    if r <= 0.2:
        return 1.0
    if r >= 0.8:
        return 2.0
    return 1.0 + (r - 0.2) / 0.6


def check_column(bx, by, bars, dia, cases, length_mm, clear_mm, s):
    """bars = list of (x, y). cases = list of (name, Pu, Mz, My) with Pu in
    kN (compression +), Mz = moment bending across bx (MZ in STAAD), My =
    across by. Returns (worst ratio, details)."""
    fck, fy = s["fck"], s["fy"]
    a_bar = AREA(dia)
    ag = bx * by
    asc = len(bars) * a_bar
    puz = (0.45 * fck * (ag - asc) + 0.75 * fy * asc) / 1.0e3
    ux = [x for x, y in bars]                   # depth along X: bending by Mz
    uy = [y for x, y in bars]
    lex, ley = s["col_k"] * clear_mm, s["col_k"] * clear_mm
    ex_min = max(length_mm / 500.0 + bx / 30.0, 20.0)
    ey_min = max(length_mm / 500.0 + by / 30.0, 20.0)
    slx, sly = lex / bx, ley / by
    pbx = balanced_load(bx, by, ux, a_bar, s) if slx > 12 else None
    pby = balanced_load(by, bx, uy, a_bar, s) if sly > 12 else None
    worst, detail = 0.0, None
    for name, pu, mz, my in cases:
        mz, my = abs(mz), abs(my)
        # cl 39.7.1: additional moments for slender columns, reduced by k
        maz = may = 0.0
        if slx > 12 and pu > 0:
            k = min(1.0, max(0.0, (puz - pu) / (puz - pbx))) if puz > pbx else 1.0
            maz = k * pu * bx / 2000.0 * slx * slx / 1.0e3
        if sly > 12 and pu > 0:
            k = min(1.0, max(0.0, (puz - pu) / (puz - pby))) if puz > pby else 1.0
            may = k * pu * by / 2000.0 * sly * sly / 1.0e3
        # cl 25.4 note: minimum eccentricity about one axis at a time
        pc = max(pu, 0.0)
        mz1 = moment_capacity(bx, by, ux, a_bar, pu, s)
        my1 = moment_capacity(by, bx, uy, a_bar, pu, s)
        for tag, mzd, myd in (("emin-x", max(mz + maz, pc * ex_min / 1.0e3), my + may),
                              ("emin-y", mz + maz, max(my + may, pc * ey_min / 1.0e3))):
            if mz1 is None or my1 is None or mz1 <= 0 or my1 <= 0:
                ratio = 99.0
            else:
                an = alpha_n(pu, puz) if pu > 0 else 1.0
                ratio = (mzd / mz1) ** an + (myd / my1) ** an
            if ratio > worst:
                worst = ratio
                detail = {"case": name, "check": tag, "Pu": pu, "Mz": mzd, "My": myd,
                          "Mz1": mz1, "My1": my1, "Puz": puz, "ratio": ratio,
                          "slender": slx > 12 or sly > 12, "lex/D": slx, "ley/b": sly}
    return worst, detail


def column_layouts(bx, by, s):
    """Candidate (nx, ny, dia) layouts, least steel first, that meet the
    spacing rules and 0.8-4 %."""
    out = []
    ag = bx * by
    for dia in s["col_bars"]:
        c = s["col_cover"] + s["tie_dia"] + dia / 2.0
        lx, ly = bx - 2 * c, by - 2 * c
        for nx in range(2, 8):
            for ny in range(2, 8):
                sx, sy = lx / (nx - 1), ly / (ny - 1)
                if max(sx, sy) > s["col_max_bar_spacing"] + 1e-6:
                    continue
                gap = max(dia, s["agg"] + 5.0)
                if sx - dia < gap - 1e-6 or sy - dia < gap - 1e-6:
                    continue
                n = 2 * nx + 2 * ny - 4
                p = 100.0 * n * AREA(dia) / ag
                if p < s["col_steel_min"] - 1e-9 or p > s["col_steel_max"] + 1e-9:
                    continue
                out.append((n * AREA(dia), n, round(max(sx, sy), 1), nx, ny, dia))
    # least steel, then fewest bars, then the most even spacing (bars on the long faces)
    out.sort()
    return [(a, n, nx, ny, dia) for a, n, sp, nx, ny, dia in out]


def design_column(bx, by, length_mm, cases, settings=None, clear_mm=None):
    """bx = size along X (STAAD YD), by = along Y (ZD). cases: (name, Pu, Mz, My).
    Picks the least steel that passes. Returns a dict."""
    s = dict(SETTINGS)
    s.update(settings or {})
    if clear_mm is None:
        clear_mm = max(length_mm - s["beam_depth_for_clear_height"], 0.5 * length_mm)
    out = {"bx": bx, "by": by, "length": length_mm, "clear": clear_mm, "notes": []}
    for area, n, nx, ny, dia in column_layouts(bx, by, s):
        bars = column_bars(bx, by, nx, ny, dia, s["col_cover"], s["tie_dia"])
        ratio, detail = check_column(bx, by, bars, dia, cases, length_mm, clear_mm, s)
        if ratio <= 1.0:
            tie = max(s["tie_dia"], dia / 4.0)
            pitch = round_down(min(bx, by, 16.0 * dia, 300.0), s["spacing_step"])
            out.update({"status": "OK", "n": n, "nx": nx, "ny": ny, "dia": dia,
                        "asc": area, "p": 100.0 * area / (bx * by), "ratio": ratio,
                        "detail": detail, "tie": tie, "pitch": pitch})
            if detail and detail["slender"]:
                out["notes"].append("slender (lex/D {:.1f}): additional moments added".format(
                    max(detail["lex/D"], detail["ley/b"])))
            return out
    out.update({"status": "FAIL", "n": None, "dia": None, "ratio": None})
    out["notes"].append("no bar layout up to {:.0f} % passes: make the column bigger".format(
        s["col_steel_max"]))
    return out


def column_text(r):
    if r["status"] == "FAIL":
        return "FAIL: " + "; ".join(r["notes"])
    return "{}-{:.0f} ({:.2f} %) | ties {:.0f} @ {:.0f}".format(
        r["n"], r["dia"], r["p"], r["tie"], r["pitch"])
