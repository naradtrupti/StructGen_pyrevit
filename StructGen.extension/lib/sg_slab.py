# -*- coding: utf-8 -*-
"""
sg_slab.py - StructGen: find slab panels between beams and design them
to IS 456 (two-way slabs by Annex D Table 26, one-way slabs if ly/lx > 2).

Pure Python, no Revit: runs in pyRevit (IronPython 2.7) and in Python 3.
Tested by dev/test_slab.py.

IN  (lengths in mm, Revit axes, same dicts as sg_staad)
  columns: {"cid", "x", "y", "z0", "z1", ...}
  beams:   {"bid", "c1", "c2", "z", "b", "h", ...}
OUT
  find_panels(columns, beams)          -> panels (one per closed ring of beams)
  design_all(panels, settings)         -> designs, one per panel, and the slab
                                          thickness chosen for each level
  schedule_csv(designs)                -> text for <name>_slabs.csv

HOW A PANEL IS DESIGNED (all to IS 456:2000)
  * Load: wu = 1.5 (slab weight + finish + imposed). Finish and imposed load
    are the same values Export STAAD uses (sg_staad.SETTINGS).
  * Effective span = smaller of centre-to-centre and clear span + d (cl 22.2).
  * ly/lx <= 2: Table 26 coefficients for the panel's case (which edges are
    continuous), linear between the table's ratios. Mx = ax wu lx^2,
    My = ay wu lx^2. ly/lx > 2: one-way, short span only.
  * Steel: Annex G formula, at least 0.12 % of bD (cl 26.5.1.1), spacing at most
    3d and 300 mm (cl 26.3.3), bars 8/10/12 mm at 100 mm or more.
  * Deflection: span / d <= basic x kt (cl 23.2.1). Basic 26 if the short span
    is continuous at both ends, 20 if at neither; at one end only, the setting
    deflection_basic_one_end (20 by default, on the safe side).
  * Shear: tau_v <= k tau_c (cl 40.2.1.1, Table 19).
  * Torsion steel at corners (Annex D): 3/4 of the short-span mid-span steel in
    4 layers over lx/5 where both edges are discontinuous, half that where one is.
  * If a check fails at the trial thickness, the slab gets 5 mm thicker and is
    designed again. Every panel on a level then uses the thickest one needed.
"""
from __future__ import division

import math

import sg_staad

SETTINGS = {
    "slab_cover": 20.0,          # mm, mild exposure (Table 16); use 30 for exposed roofs
    "bar_dias": [8, 10, 12],     # mm, tried in this order (max D/8 by cl 26.5.2.2)
    "min_spacing": 100.0,        # mm, practical minimum clear placing
    "max_thickness": 250.0,      # mm, give up above this
    "thickness_step": 5.0,       # mm
    "deflection_basic_ss": 20.0, # cl 23.2.1, simply supported
    "deflection_basic_cont": 26.0,  # cl 23.2.1, continuous
    "deflection_basic_one_end": 20.0,  # short span continuous at ONE end only. IS 456
                                 # gives just 20 and 26; 20 is the safe choice. Some
                                 # engineers use about 23 here (Eurocode 2 ratio).
    "edge_overlap": 0.5,         # a side is "continuous" if this share of it touches another slab
    "ground_slab_thickness": 125.0,  # mm, bottom slab on ground (default offered)
}

# IS 456 Table 26: two-way restrained slabs. Short-span coefficients for
# ly/lx = 1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.75, 2.0; long-span coefficient is one
# value for all ratios. "xn"/"yn" negative (at continuous edges), "xp"/"yp"
# positive (mid-span). None = no negative moment (those edges are discontinuous).
RATIOS = [1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.75, 2.0]
TABLE26 = {
    1: {"name": "Interior panel",
        "xn": [0.032, 0.037, 0.043, 0.047, 0.051, 0.053, 0.060, 0.065],
        "xp": [0.024, 0.028, 0.032, 0.036, 0.039, 0.041, 0.045, 0.049],
        "yn": 0.032, "yp": 0.024},
    2: {"name": "One short edge discontinuous",
        "xn": [0.037, 0.043, 0.048, 0.051, 0.055, 0.057, 0.064, 0.068],
        "xp": [0.028, 0.032, 0.036, 0.039, 0.041, 0.044, 0.048, 0.052],
        "yn": 0.037, "yp": 0.028},
    3: {"name": "One long edge discontinuous",
        "xn": [0.037, 0.044, 0.052, 0.057, 0.063, 0.067, 0.077, 0.085],
        "xp": [0.028, 0.033, 0.039, 0.044, 0.047, 0.051, 0.059, 0.065],
        "yn": 0.037, "yp": 0.028},
    4: {"name": "Two adjacent edges discontinuous",
        "xn": [0.047, 0.053, 0.060, 0.065, 0.071, 0.075, 0.084, 0.091],
        "xp": [0.035, 0.040, 0.045, 0.049, 0.053, 0.056, 0.063, 0.069],
        "yn": 0.047, "yp": 0.035},
    5: {"name": "Two short edges discontinuous",
        "xn": [0.045, 0.049, 0.052, 0.056, 0.059, 0.060, 0.065, 0.069],
        "xp": [0.035, 0.037, 0.040, 0.043, 0.044, 0.045, 0.049, 0.052],
        "yn": None, "yp": 0.035},
    6: {"name": "Two long edges discontinuous",
        "xn": None,
        "xp": [0.035, 0.043, 0.051, 0.057, 0.063, 0.068, 0.080, 0.088],
        "yn": 0.045, "yp": 0.035},
    7: {"name": "Three edges discontinuous (one long edge continuous)",
        "xn": [0.057, 0.064, 0.071, 0.076, 0.080, 0.084, 0.091, 0.097],
        "xp": [0.043, 0.048, 0.053, 0.057, 0.060, 0.064, 0.069, 0.073],
        "yn": None, "yp": 0.043},
    8: {"name": "Three edges discontinuous (one short edge continuous)",
        "xn": None,
        "xp": [0.043, 0.051, 0.059, 0.065, 0.071, 0.076, 0.087, 0.096],
        "yn": 0.057, "yp": 0.043},
    9: {"name": "Four edges discontinuous",
        "xn": None,
        "xp": [0.056, 0.064, 0.072, 0.079, 0.085, 0.089, 0.100, 0.107],
        "yn": None, "yp": 0.056},
}

# IS 456 Table 19, M25: design shear strength tau_c (N/mm2) against 100As/bd
TAU_C_M25 = [(0.15, 0.29), (0.25, 0.36), (0.50, 0.49), (0.75, 0.57), (1.00, 0.64),
             (1.25, 0.70), (1.50, 0.74), (1.75, 0.78), (2.00, 0.82), (2.25, 0.85),
             (2.50, 0.88), (2.75, 0.90), (3.00, 0.92)]


# ----------------------------------------------------------------------------
# Small maths helpers
# ----------------------------------------------------------------------------
def interp(x, xs, ys):
    if x <= xs[0]:
        return ys[0]
    for i in range(len(xs) - 1):
        if xs[i] <= x <= xs[i + 1]:
            t = (x - xs[i]) / (xs[i + 1] - xs[i])
            return ys[i] + t * (ys[i + 1] - ys[i])
    return ys[-1]


def tau_c(pt):
    """Table 19 (M25), pt in %. Below 0.15 % use the 0.15 % value."""
    return interp(pt, [p for p, t in TAU_C_M25], [t for p, t in TAU_C_M25])


def k_slab(depth):
    """cl 40.2.1.1: shear strength factor for solid slabs."""
    return interp(depth, [150.0, 175.0, 200.0, 225.0, 250.0, 275.0, 300.0],
                  [1.30, 1.25, 1.20, 1.15, 1.10, 1.05, 1.00]) if depth > 150 else 1.30


def area(poly):
    a = 0.0
    for i in range(len(poly)):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % len(poly)]
        a += x1 * y2 - x2 * y1
    return a / 2.0


def simplify(poly, tol=0.01):
    """Drop points that sit on a straight line between their neighbours."""
    pts = list(poly)
    changed = True
    while changed and len(pts) > 3:
        changed = False
        for i in range(len(pts)):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % len(pts)]
            ux, uy = b[0] - a[0], b[1] - a[1]
            vx, vy = c[0] - b[0], c[1] - b[1]
            lu, lv = math.hypot(ux, uy), math.hypot(vx, vy)
            if lu < 1e-6 or lv < 1e-6 or abs(ux * vy - uy * vx) / (lu * lv) < tol:
                pts.pop(i)
                changed = True
                break
    return pts


def is_rectangle(pts, tol=0.02):
    if len(pts) != 4:
        return False
    for i in range(4):
        a, b, c = pts[i - 1], pts[i], pts[(i + 1) % 4]
        ux, uy = a[0] - b[0], a[1] - b[1]
        vx, vy = c[0] - b[0], c[1] - b[1]
        lu, lv = math.hypot(ux, uy), math.hypot(vx, vy)
        if abs(ux * vx + uy * vy) / (lu * lv) > tol:
            return False
    return True


def overlap_on_line(p1, p2, q1, q2, tol=50.0):
    """Length of segment q lying on segment p (collinear within tol), mm."""
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    L = math.hypot(dx, dy)
    if L < 1.0:
        return 0.0
    ux, uy = dx / L, dy / L
    for q in (q1, q2):
        if abs((q[0] - p1[0]) * uy - (q[1] - p1[1]) * ux) > tol:
            return 0.0
    t1 = (q1[0] - p1[0]) * ux + (q1[1] - p1[1]) * uy
    t2 = (q2[0] - p1[0]) * ux + (q2[1] - p1[1]) * uy
    lo, hi = max(min(t1, t2), 0.0), min(max(t1, t2), L)
    return max(0.0, hi - lo)


# ----------------------------------------------------------------------------
# 1. Panels: closed rings of beams at each level
# ----------------------------------------------------------------------------
def _faces(points, edges):
    """Faces of a flat graph. points {name: (x, y)}, edges [(a, b)].
    Returns lists of names, counter-clockwise, outer boundary left out."""
    adj = {}
    for a, b in edges:
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)
    for n in adj:
        x0, y0 = points[n]
        adj[n] = sorted(set(adj[n]), key=lambda m: math.atan2(points[m][1] - y0,
                                                               points[m][0] - x0))
    used = set()
    faces = []
    for a in adj:
        for b in adj[a]:
            if (a, b) in used:
                continue
            ring = []
            u, v = a, b
            guard = 0
            while (u, v) not in used and guard < 10000:
                used.add((u, v))
                ring.append(u)
                nbrs = adj[v]
                w = nbrs[(nbrs.index(u) - 1) % len(nbrs)]
                u, v = v, w
                guard += 1
            poly = [points[n] for n in ring]
            if area(poly) > 1.0e5:          # > 0.1 m2 and counter-clockwise
                faces.append(ring)
    return faces


def find_panels(columns, beams, level_tol=50.0, snap_tol=300.0, include_base=False):
    """One panel per closed ring of beams, per level above the base.
    include_base=True also gives panels at the base level (bottom slab on
    plinth beams)."""
    plan = {}
    for c in columns:
        plan.setdefault(c["cid"], (c["x"], c["y"]))
    levels, _ = sg_staad.model_levels(columns, beams, level_tol, snap_tol)

    def is_plinth(k):               # the support level or just above it
        return levels[k] - levels[0] <= sg_staad.SETTINGS["plinth_band"]
    by_level = {}
    beam_b = {}
    for b in beams:
        k = sg_staad.nearest_index(levels, b["z"], snap_tol)
        if k is None or (is_plinth(k) and not include_base) or b["c1"] not in plan \
                or b["c2"] not in plan:
            continue
        by_level.setdefault(k, []).append((b["c1"], b["c2"]))
        beam_b[(k, b["c1"], b["c2"])] = b.get("b") or 230.0
        beam_b[(k, b["c2"], b["c1"])] = b.get("b") or 230.0

    upper_ks = [k for k in by_level if not is_plinth(k)]
    roof_k = max(upper_ks) if upper_ks else None   # a bottom slab alone is not a roof
    panels = []
    for k in sorted(by_level):
        rings = _faces(plan, by_level[k])
        level_panels = []
        for ring in rings:
            poly = [plan[n] for n in ring]
            simple = simplify(poly)
            widths = [beam_b.get((k, ring[i], ring[(i + 1) % len(ring)]), 230.0)
                      for i in range(len(ring))]
            stub = len(ring) != len(set(ring))       # a beam ends inside this panel
            level_panels.append({"level": k + 1, "z": levels[k], "roof": k == roof_k,
                                 "plinth": is_plinth(k),
                                 "ring": ring, "poly": poly, "corners": simple,
                                 "outline": simple, "has_stub_beam": stub,
                                 "rect": is_rectangle(simple),
                                 "beam_b": max(widths),
                                 "area_m2": area(poly) / 1.0e6})
        level_panels.sort(key=lambda p: (round(min(q[1] for q in p["poly"]) / 100.0),
                                         min(q[0] for q in p["poly"])))
        for i, p in enumerate(level_panels):
            p["mark"] = "S%d" % (i + 1)
            p["sg"] = "S%d-L%d" % (i + 1, k + 1)
        _edge_conditions(level_panels)
        _outer_edges(level_panels, beam_b, k)
        panels.extend(level_panels)
    return panels, levels


def _outer_edges(level_panels, beam_b, k):
    """Revit outline: on the outside of the building the slab runs to the
    outer face of the edge beam (half the beam width past the beam line), so
    the beam does not stick out past the slab. Edges shared with another
    panel stay on the beam line. The design still uses beam-line spans."""
    for p in level_panels:
        pts = p["corners"]
        n = len(pts)
        ring = p["ring"]
        lines = []
        for i in range(n):
            a, b = pts[i], pts[(i + 1) % n]
            length = math.hypot(b[0] - a[0], b[1] - a[1])
            if length < 1e-6:
                lines = None
                break
            ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
            touched = 0.0
            for q in level_panels:
                if q is p:
                    continue
                for j in range(len(q["poly"])):
                    touched += overlap_on_line(a, b, q["poly"][j],
                                               q["poly"][(j + 1) % len(q["poly"])])
            d = 0.0
            if touched < 1.0:                      # outside edge of the building
                width = 0.0
                for m in range(len(ring)):
                    c1, c2 = ring[m], ring[(m + 1) % len(ring)]
                    if overlap_on_line(a, b, p["poly"][m], p["poly"][(m + 1) % len(ring)]) > 1.0:
                        width = max(width, beam_b.get((k, c1, c2), 230.0))
                d = (width or 230.0) / 2.0
            # counter-clockwise outline: outward is to the right of the edge
            lines.append(((a[0] + uy * d, a[1] - ux * d), (ux, uy)))
        if not lines:
            continue
        out = []
        for i in range(n):
            (p0, u0), (p1, u1) = lines[i - 1], lines[i]
            cross = u0[0] * u1[1] - u0[1] * u1[0]
            if abs(cross) < 1e-9:
                out.append(p1)
                continue
            t = ((p1[0] - p0[0]) * u1[1] - (p1[1] - p0[1]) * u1[0]) / cross
            out.append((round(p0[0] + u0[0] * t, 3), round(p0[1] + u0[1] * t, 3)))
        p["outline"] = out


def _edge_conditions(level_panels):
    """For rectangular panels: lx, ly and which sides touch another slab."""
    for p in level_panels:
        if not p["rect"]:
            continue
        c = p["corners"]
        sides = [(c[i], c[(i + 1) % 4]) for i in range(4)]
        lens = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in sides]
        p["lx"], p["ly"] = min(lens), max(lens)
        short_first = lens[0] <= lens[1]
        info = []
        for i, (a, b) in enumerate(sides):
            touched = 0.0
            for q in level_panels:
                if q is p:
                    continue
                for j in range(len(q["poly"])):
                    touched += overlap_on_line(a, b, q["poly"][j],
                                               q["poly"][(j + 1) % len(q["poly"])])
            is_short = (i % 2 == 0) == short_first
            info.append({"start": a, "end": b, "length": lens[i], "short": is_short,
                         "continuous": touched >= SETTINGS["edge_overlap"] * lens[i]})
        p["sides"] = info


def panel_case(p):
    """Table 26 case number from the number of discontinuous short/long edges."""
    ns = len([s for s in p["sides"] if s["short"] and not s["continuous"]])
    nl = len([s for s in p["sides"] if not s["short"] and not s["continuous"]])
    table = {(0, 0): 1, (1, 0): 2, (0, 1): 3, (1, 1): 4, (2, 0): 5, (0, 2): 6,
             (2, 1): 7, (1, 2): 8, (2, 2): 9}
    return table[(ns, nl)]


# ----------------------------------------------------------------------------
# 2. Design
# ----------------------------------------------------------------------------
def ast_required(mu_knm, d, fck, fy):
    """Annex G, per metre width: Ast (mm2/m) for Mu (kN m/m). None if Mu > Mu,lim."""
    if mu_knm <= 0:
        return 0.0
    mu = mu_knm * 1.0e6
    k = 4.6 * mu / (fck * 1000.0 * d * d)
    if k >= 1.0:
        return None
    return 0.5 * fck / fy * (1.0 - math.sqrt(1.0 - k)) * 1000.0 * d


def pick_bars(ast_req, smax, s):
    """Smallest bar giving at least ast_req at a spacing of 100 mm or more."""
    for dia in s["bar_dias"]:
        a = math.pi * dia * dia / 4.0
        spacing = math.floor(min(1000.0 * a / max(ast_req, 1e-6), smax) / 10.0) * 10.0
        if spacing >= s["min_spacing"]:
            return {"dia": dia, "spacing": spacing, "ast": 1000.0 * a / spacing,
                    "text": "%d mm @ %d c/c" % (dia, spacing)}
    return None


def _design_once(p, D, s):
    fck, fy = s["fck"], s["fy"]
    roof = p["roof"]
    dl = D / 1000.0 * s["concrete_density"] + (s["roof_finish"] if roof else s["floor_finish"])
    ll = s["roof_live"] if roof else s["floor_live"]
    wu = 1.5 * (dl + ll)
    big_bar = max(s["bar_dias"][:2])
    dx = D - s["slab_cover"] - big_bar / 2.0       # short span, outer layer
    dy = dx - big_bar                              # long span, inner layer
    bw = p["beam_b"]
    lx = min(p["lx"], p["lx"] - bw + dx)
    ly = min(p["ly"], p["ly"] - bw + dx)
    r = ly / lx
    out = {"D": D, "dl": dl, "ll": ll, "wu": wu, "dx": dx, "dy": dy,
           "lx_eff": lx, "ly_eff": ly, "ratio": r, "fails": [], "notes": []}
    lxm = lx / 1000.0
    long_cont = [sd["continuous"] for sd in p["sides"] if not sd["short"]]
    short_cont = [sd["continuous"] for sd in p["sides"] if sd["short"]]

    if r <= 2.0:
        case = panel_case(p)
        t = TABLE26[case]
        out["type"] = "Two-way, case %d (%s)" % (case, t["name"])
        out["case"] = case
        ax_n = interp(r, RATIOS, t["xn"]) if t["xn"] else 0.0
        ax_p = interp(r, RATIOS, t["xp"])
        ay_n = t["yn"] or 0.0
        ay_p = t["yp"]
        out["coef"] = {"ax_neg": ax_n, "ax_pos": ax_p, "ay_neg": ay_n, "ay_pos": ay_p}
        moments = {"Mx_pos": ax_p * wu * lxm ** 2, "Mx_neg": ax_n * wu * lxm ** 2,
                   "My_pos": ay_p * wu * lxm ** 2, "My_neg": ay_n * wu * lxm ** 2}
    else:
        n_cont = len([c for c in long_cont if c])
        out["type"] = "One-way (ly/lx > 2), spans the short way"
        out["case"] = None
        pos = {0: 1 / 8.0, 1: 1 / 10.0, 2: 1 / 12.0}[n_cont]
        neg = 1 / 9.0 if n_cont else 0.0          # IS 456 Table 12, imposed load, safe side
        moments = {"Mx_pos": pos * wu * lxm ** 2, "Mx_neg": neg * wu * lxm ** 2,
                   "My_pos": 0.0, "My_neg": 0.0}
        out["notes"].append("One-way: long-span bars are distribution steel (0.12 %).")
    out["moments"] = moments

    ast_min = 0.0012 * 1000.0 * D                  # cl 26.5.1.1, HYSD bars
    bars = {}
    for key, d, smax in (("Mx_pos", dx, min(3 * dx, 300.0)),
                         ("My_pos", dy, min(3 * dy, 300.0) if r <= 2.0 else min(5 * dy, 450.0)),
                         ("Mx_neg", dx, min(3 * dx, 300.0)),
                         ("My_neg", dx, min(3 * dx, 300.0))):
        m = moments[key]
        if key.endswith("neg") and m <= 0:
            continue
        req = ast_required(m, d, fck, fy)
        if req is None:
            out["fails"].append("%s %.1f kN m/m is above Mu,lim at d = %.0f mm" % (key, m, d))
            continue
        req = max(req, ast_min)
        choice = pick_bars(req, smax, s)
        if choice is None:
            out["fails"].append("%s needs %.0f mm2/m: bars too close" % (key, req))
            continue
        choice["ast_req"] = req
        bars[key] = choice
    out["bars"] = bars
    out["ast_min"] = ast_min

    # Deflection, cl 23.2.1 (short span, mid-span steel)
    if "Mx_pos" in bars:
        b = bars["Mx_pos"]
        pt = 100.0 * b["ast"] / (1000.0 * dx)
        fs = 0.58 * fy * b["ast_req"] / b["ast"]
        kt = 1.0 / (0.225 + 0.00322 * fs - 0.625 * math.log10(1.0 / pt))
        kt = max(0.0, min(kt, 2.0))
        n_cont = len([c for c in long_cont if c])
        basic = {2: s["deflection_basic_cont"], 1: s["deflection_basic_one_end"],
                 0: s["deflection_basic_ss"]}[n_cont]
        allowed = basic * kt
        actual = lx / dx
        out["deflection"] = {"l_over_d": actual, "allowed": allowed, "basic": basic,
                             "kt": kt, "ok": actual <= allowed}
        if actual > allowed:
            out["fails"].append("deflection: l/d %.1f > %.1f" % (actual, allowed))
        # Shear, cl 40.2.1.1, at the long edges, safe side Vu = wu lx / 2
        vu = wu * lxm / 2.0
        tv = vu * 1000.0 / (1000.0 * dx)
        tc = k_slab(D) * tau_c(pt)
        out["shear"] = {"Vu": vu, "tau_v": tv, "k_tau_c": tc, "ok": tv <= tc}
        if tv > tc:
            out["fails"].append("shear: tau_v %.2f > %.2f N/mm2" % (tv, tc))

        # Torsion steel at corners (Annex D)
        if out["case"]:
            corners = []
            for i, sd in enumerate(p["sides"]):
                nxt = p["sides"][(i + 1) % 4]
                n_disc = int(not sd["continuous"]) + int(not nxt["continuous"])
                if n_disc:
                    corners.append(n_disc)
            if corners:
                full = 0.75 * b["ast"]
                out["torsion"] = {"both_edges_free": corners.count(2),
                                  "one_edge_free": corners.count(1),
                                  "area_full": full, "area_half": full / 2.0,
                                  "length": lx / 5.0}
    return out


def design_panel(p, settings=None, start=None, fixed=False):
    s = dict(sg_staad.SETTINGS)
    s.update(SETTINGS)
    if settings:
        s.update(settings)
    if not p["rect"]:
        return {"panel": p, "ok": False, "D": None,
                "type": "Not rectangular: Annex D does not apply",
                "fails": ["design this slab by hand (or with plates in STAAD)"]}
    D = start or s["slab_thickness"]
    while True:
        res = _design_once(p, D, s)
        if fixed or not res["fails"] or D >= s["max_thickness"]:
            break
        D += s["thickness_step"]
    res["panel"] = p
    res["ok"] = not res["fails"]
    return res


def design_at(panels, thickness_by_level, settings=None):
    """Design every panel at the thickness chosen for its level (no automatic
    thickening). Panels that fail at that thickness come back with fails."""
    s = dict(sg_staad.SETTINGS)
    s.update(SETTINGS)
    if settings:
        s.update(settings)
    return [design_panel(p, s, start=thickness_by_level.get(p["level"]), fixed=True)
            for p in panels]


def design_all(panels, settings=None):
    """Design every panel; each level uses the thickest slab any panel needs."""
    s = dict(sg_staad.SETTINGS)
    s.update(SETTINGS)
    if settings:
        s.update(settings)
    first = [design_panel(p, s) for p in panels]
    thickness = {}
    for res in first:
        if res.get("D"):
            lv = res["panel"]["level"]
            thickness[lv] = max(thickness.get(lv, 0.0), res["D"])
    final = []
    for res in first:
        p = res["panel"]
        if p["rect"]:
            res = design_panel(p, s, start=thickness[p["level"]])
            if res["D"] > thickness[p["level"]]:       # should not happen, but be safe
                thickness[p["level"]] = res["D"]
        final.append(res)
    return final, thickness


# ----------------------------------------------------------------------------
# 3. Reports
# ----------------------------------------------------------------------------
def bar_text(res, key):
    b = res.get("bars", {}).get(key)
    return b["text"] if b else "-"


def schedule_rows(designs):
    rows = []
    for r in designs:
        p = r["panel"]
        if not p["rect"]:
            rows.append([p["sg"], "%.1f m2" % p["area_m2"], "-", r["type"], "-", "-", "-", "-",
                         "-", "CHECK"])
            continue
        defl = r.get("deflection", {})
        rows.append([
            p["sg"],
            "%.2f x %.2f" % (p["lx"] / 1000.0, p["ly"] / 1000.0),
            "%.0f" % r["D"],
            r["type"].split(" (")[0],
            bar_text(r, "Mx_pos"), bar_text(r, "My_pos"),
            bar_text(r, "Mx_neg"), bar_text(r, "My_neg"),
            "%.1f / %.1f" % (defl.get("l_over_d", 0), defl.get("allowed", 0)),
            "OK" if r["ok"] else "CHECK",
        ])
    return rows


SCHEDULE_COLUMNS = ["Slab", "lx x ly (m, c/c)", "D (mm)", "Type", "Short span bottom",
                    "Long span bottom", "Short span top (cont. edges)",
                    "Long span top (cont. edges)", "l/d (actual / allowed)", "Status"]


def schedule_csv(designs):
    lines = [",".join(SCHEDULE_COLUMNS + ["wu kN/m2", "Mx+ kNm/m", "Mx- kNm/m",
                                          "My+ kNm/m", "My- kNm/m", "Torsion steel", "Notes"])]
    for r, row in zip(designs, schedule_rows(designs)):
        m = r.get("moments", {})
        tor = r.get("torsion")
        tor_txt = ""
        if tor:
            tor_txt = ("%d corner(s) 4 layers %.0f mm2/m; %d corner(s) %.0f mm2/m; over %.0f mm"
                       % (tor["both_edges_free"], tor["area_full"], tor["one_edge_free"],
                          tor["area_half"], tor["length"]))
        notes = "; ".join(r.get("fails", []) + r.get("notes", []))
        vals = row + ["%.2f" % r.get("wu", 0)] + ["%.2f" % m.get(k, 0) for k in
                                                   ("Mx_pos", "Mx_neg", "My_pos", "My_neg")]
        vals += [tor_txt, notes]
        lines.append(",".join([str(v).replace(",", ";") for v in vals]))
    return "\n".join(lines) + "\n"
