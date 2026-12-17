# -*- coding: utf-8 -*-
"""StructGen 2D geometry (pure Python, no Revit imports).

Because this file does not import Revit, it can be tested on any PC with
plain Python (see dev/test_geometry.py). The buttons call it with lengths in
FEET (Revit internal units). Any unit works as long as every number you pass
is in the same unit.

Words used here:
  Seg   = one wall centre line seen from above (2D), from p0 to p1
  t     = distance along a Seg measured from p0
  Node  = one column position
"""
import math


# ---------------------------------------------------------------- vectors
def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


PARALLEL_SIN = 1e-3  # walls within about 0.06 degrees count as parallel


# ---------------------------------------------------------------- classes
class Seg(object):
    """A straight wall centre line in plan."""

    def __init__(self, p0, p1, keys=None, thickness=0.0):
        self.p0 = (float(p0[0]), float(p0[1]))
        self.p1 = (float(p1[0]), float(p1[1]))
        self.keys = list(keys or [])      # Revit wall ids that make this line
        self.thickness = float(thickness)
        d = _sub(self.p1, self.p0)
        self.length = math.hypot(d[0], d[1])
        if self.length <= 0:
            raise ValueError("zero length wall")
        self.u = (d[0] / self.length, d[1] / self.length)  # unit direction

    def param(self, p):
        """Distance along the wall from p0 to the foot of point p."""
        return _dot(_sub(p, self.p0), self.u)

    def point_at(self, t):
        return (self.p0[0] + self.u[0] * t, self.p0[1] + self.u[1] * t)

    def offset(self, p):
        """Perpendicular distance from point p to the wall line."""
        return abs(_cross(self.u, _sub(p, self.p0)))

    def contains(self, p, tol):
        """True if p is on this wall (within tol, ends extended by tol)."""
        t = self.param(p)
        return self.offset(p) <= tol and -tol <= t <= self.length + tol


class Node(object):
    """A column position. Lower prio wins when two nodes are merged."""

    def __init__(self, xy, kind, prio):
        self.xy = (float(xy[0]), float(xy[1]))
        self.kind = kind
        self.prio = prio
        self.name = ""

    def __repr__(self):
        return "Node({}, {:.1f}, {:.1f}, {})".format(
            self.name, self.xy[0], self.xy[1], self.kind)


# ---------------------------------------------------------------- steps
def merge_collinear(segs, tol):
    """Join walls that lie on the same line and touch or overlap.

    Example: one long wall drawn as two pieces becomes one line, so we do not
    put a column at the joint and the span check sees the full length.
    """
    segs = list(segs)
    changed = True
    while changed:
        changed = False
        for i in range(len(segs)):
            a = segs[i]
            for j in range(i + 1, len(segs)):
                b = segs[j]
                if abs(_cross(a.u, b.u)) > PARALLEL_SIN:
                    continue
                if a.offset(b.p0) > tol or a.offset(b.p1) > tol:
                    continue
                tb = sorted([a.param(b.p0), a.param(b.p1)])
                if tb[0] > a.length + tol or tb[1] < -tol:
                    continue  # same line but a gap between them
                lo = min(0.0, tb[0])
                hi = max(a.length, tb[1])
                segs[i] = Seg(a.point_at(lo), a.point_at(hi),
                              keys=a.keys + b.keys,
                              thickness=max(a.thickness, b.thickness))
                del segs[j]
                changed = True
                break
            if changed:
                break
    return segs


def line_intersection(s1, s2, tol):
    """Crossing point of two walls, or None.

    The lines are extended by tol at the ends, so a wall drawn up to the
    FACE of another wall (not its centre line) still counts as joined.
    """
    denom = _cross(s1.u, s2.u)
    if abs(denom) < PARALLEL_SIN:
        return None
    w = _sub(s2.p0, s1.p0)
    t = _cross(w, s2.u) / denom
    p = s1.point_at(t)
    if s1.contains(p, tol) and s2.contains(p, tol):
        return p
    return None


def dedupe(nodes, tol):
    """Merge nodes closer than tol. The node with the lowest prio is kept."""
    kept = []
    for n in sorted(nodes, key=lambda x: x.prio):
        if all(dist(n.xy, k.xy) > tol for k in kept):
            kept.append(n)
    return kept


def find_junctions(segs, tol):
    """Corners, T-junctions, crossings and free wall ends."""
    cands = []
    for i in range(len(segs)):
        for j in range(i + 1, len(segs)):
            p = line_intersection(segs[i], segs[j], tol)
            if p is not None:
                cands.append(Node(p, "junction", 0))
    for s in segs:
        cands.append(Node(s.p0, "end", 1))
        cands.append(Node(s.p1, "end", 1))
    return dedupe(cands, tol)


def _inside(t, ranges):
    for a, b in ranges:
        if a < t < b:
            return True
    return False


def _avoid_openings(t, t_lo, t_hi, ranges, min_gap):
    """Move t out of any door/window range. None if there is no room."""
    if not _inside(t, ranges):
        return t
    cands = []
    for a, b in ranges:
        if a < t < b:
            cands.extend([a, b])
    cands.sort(key=lambda c: abs(c - t))
    for c in cands:
        if t_lo + min_gap <= c <= t_hi - min_gap and not _inside(c, ranges):
            return c
    return None


def _opening_ranges(seg, openings, clearance, tol):
    """openings = list of ((x, y), width). Returns (start_t, end_t) list."""
    out = []
    for xy, width in openings:
        if seg.contains(xy, tol):
            tc = seg.param(xy)
            half = width / 2.0 + clearance
            out.append((tc - half, tc + half))
    return out


def _nodes_on(seg, nodes, tol):
    ts = [seg.param(n.xy) for n in nodes if seg.contains(n.xy, tol)]
    ts.sort()
    return ts


def classify(node, segs, tol):
    """Name a node: corner, T, cross, free end or on wall."""
    if node.kind == "intermediate":
        return "intermediate"
    ends = 0
    mids = 0
    for s in segs:
        if s.contains(node.xy, tol):
            t = s.param(node.xy)
            if t <= tol or t >= s.length - tol:
                ends += 1
            else:
                mids += 1
    if mids >= 2:
        return "cross"
    if mids == 1 and ends >= 1:
        return "T"
    if ends >= 2:
        return "corner"
    if ends == 1:
        return "free end"
    return "on wall"


def compute_column_points(segs, openings, max_span, join_tol, merge_tol,
                          clearance, min_gap, report_scale=1.0,
                          report_unit=""):
    """Main recipe for column positions.

    1. join collinear wall pieces
    2. corners / T / crossings / free ends
    3. extra columns where the gap between columns on a wall > max_span,
       moved out of door and window openings
    4. merge near duplicates, classify and name C001, C002 ...
    Returns (nodes, warnings, merged_segs).
    """
    def fmt(v):
        return "{:.0f} {}".format(v * report_scale, report_unit).strip()

    def fmt_xy(xy):
        return "({}, {})".format(fmt(xy[0]), fmt(xy[1]))

    warnings = []
    merged = merge_collinear(segs, merge_tol)
    nodes = find_junctions(merged, join_tol)

    extra = []
    for s in merged:
        ts = _nodes_on(s, nodes, join_tol)
        ranges = _opening_ranges(s, openings, clearance, join_tol)
        for t0, t1 in zip(ts, ts[1:]):
            gap = t1 - t0
            if gap <= join_tol:
                continue
            count = int(math.ceil(gap / max_span - 1e-9))
            for k in range(1, count):
                t = t0 + gap * k / float(count)
                t2 = _avoid_openings(t, t0, t1, ranges, min_gap)
                if t2 is None:
                    warnings.append(
                        "No room for an extra column near {}: openings fill "
                        "the gap. Check this wall by hand.".format(
                            fmt_xy(s.point_at(t))))
                    continue
                if abs(t2 - t) > 1e-9:
                    warnings.append(
                        "Extra column moved {} to clear a door/window, now at "
                        "{}.".format(fmt(abs(t2 - t)), fmt_xy(s.point_at(t2))))
                extra.append(Node(s.point_at(t2), "intermediate", 2))

    nodes = dedupe(nodes + extra, join_tol)

    for s in merged:
        ranges = _opening_ranges(s, openings, clearance, join_tol)
        ts = _nodes_on(s, nodes, join_tol)
        for t in ts:
            if _inside(t, ranges):
                warnings.append(
                    "Column at {} sits in a door/window zone. Check it.".format(
                        fmt_xy(s.point_at(t))))
        for t0, t1 in zip(ts, ts[1:]):
            if t1 - t0 > max_span + join_tol:
                warnings.append(
                    "Span of {} between {} and {} is more than the limit "
                    "(openings were in the way).".format(
                        fmt(t1 - t0), fmt_xy(s.point_at(t0)),
                        fmt_xy(s.point_at(t1))))

    for n in nodes:
        n.kind = classify(n, merged, join_tol)
    # name from bottom-left, row by row (sort by y, then x)
    nodes.sort(key=lambda n: (round(n.xy[1], 3), round(n.xy[0], 3)))
    for i, n in enumerate(nodes):
        n.name = "C{:03d}".format(i + 1)
    return nodes, warnings, merged


def compute_beam_spans(segs, positions, tol):
    """Pairs of column names to join with a beam.

    segs      = merged wall lines
    positions = {"C001": (x, y), ...}
    A beam goes along a wall from each column to the next one on that wall.
    Returns a sorted list of (name_a, name_b).
    """
    pairs = {}
    for s in segs:
        on = [(s.param(xy), name) for name, xy in positions.items()
              if s.contains(xy, tol)]
        on.sort()
        for (ta, a), (tb, b) in zip(on, on[1:]):
            if tb - ta <= tol:
                continue
            key = tuple(sorted([a, b]))
            pairs[key] = True

    def mid(key):
        pa = positions[key[0]]
        pb = positions[key[1]]
        return (round((pa[1] + pb[1]) / 2.0, 3), round((pa[0] + pb[0]) / 2.0, 3))

    return sorted(pairs.keys(), key=mid)


# ---------------------------------------------------------------- grids
def cluster_values(values, tol):
    """Group numbers that are within tol of their neighbour and return the
    average of each group, sorted. Used to turn column X (or Y) positions
    into grid line positions."""
    vals = sorted(float(v) for v in values)
    groups = []
    for v in vals:
        if groups and v - groups[-1][-1] <= tol:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [sum(g) / len(g) for g in groups]


def grid_letters(count):
    """A, B, C ... (I and O skipped, as is usual on drawings), then AA, AB ..."""
    alphabet = [c for c in "ABCDEFGHJKLMNPQRSTUVWXYZ"]
    out = []
    i = 0
    while len(out) < count:
        if i < len(alphabet):
            out.append(alphabet[i])
        else:
            j = i - len(alphabet)
            out.append(alphabet[j // len(alphabet)] + alphabet[j % len(alphabet)])
        i += 1
    return out


def nearest_index(values, v):
    best = 0
    for i, x in enumerate(values):
        if abs(x - v) < abs(values[best] - v):
            best = i
    return best


# ---------------------------------------------------------------- grid mode
def grid_crossings(grids, tol):
    """grids = list of (name, Seg). Returns list of (xy, name_a, name_b)
    for every pair of grids that cross."""
    out = []
    for i in range(len(grids)):
        for j in range(i + 1, len(grids)):
            na, sa = grids[i]
            nb, sb = grids[j]
            p = line_intersection(sa, sb, tol)
            if p is not None:
                out.append((p, na, nb))
    return out


def on_any_wall(xy, segs, tol):
    for s in segs:
        if s.contains(xy, tol):
            return True
    return False


def grid_column_points(grids, wall_segs, wall_tol, tol):
    """Column positions in grid mode: grid crossings that sit on a wall
    (within wall_tol). Also returns wall junctions with no grid column
    near them, so the user can add a grid there.
    Returns (nodes, missed) where nodes have .grid_ref like 'B-2'."""
    merged = merge_collinear(wall_segs, tol / 6.0)
    nodes = []
    for xy, na, nb in grid_crossings(grids, tol):
        if on_any_wall(xy, merged, wall_tol):
            n = Node(xy, "grid", 0)
            # letters first, then numbers: B-2
            a, b = sorted([na, nb], key=lambda s: (s[:1].isdigit(), s))
            n.grid_ref = "{}-{}".format(a, b)
            nodes.append(n)
    nodes = dedupe(nodes, tol)
    nodes.sort(key=lambda n: (round(n.xy[1], 3), round(n.xy[0], 3)))
    for i, n in enumerate(nodes):
        n.name = "C{:03d}".format(i + 1)
    missed = []
    for j in find_junctions(merged, tol):
        if all(dist(j.xy, n.xy) > wall_tol for n in nodes):
            missed.append(j.xy)
    return nodes, missed


def grid_beam_spans(grids, positions, wall_segs, tol, wall_tol,
                    min_cover=0.5):
    """Beams along grid lines between neighbouring columns, only where
    walls run under at least min_cover of the span (so no beam is made
    across an open area). Returns sorted (name_a, name_b) pairs."""
    merged = merge_collinear(wall_segs, tol / 6.0)
    pairs = {}
    for gname, g in grids:
        on = [(g.param(xy), name) for name, xy in positions.items()
              if g.contains(xy, tol)]
        on.sort()
        walls = []
        for s in merged:
            if abs(_cross(g.u, s.u)) > PARALLEL_SIN:
                continue
            if g.offset(s.p0) > wall_tol or g.offset(s.p1) > wall_tol:
                continue
            walls.append(tuple(sorted([g.param(s.p0), g.param(s.p1)])))
        for (ta, a), (tb, b) in zip(on, on[1:]):
            span = tb - ta
            if span <= tol:
                continue
            cover = 0.0
            for w0, w1 in walls:
                cover += max(0.0, min(tb, w1) - max(ta, w0))
            if cover >= min_cover * span:
                pairs[tuple(sorted([a, b]))] = True

    def mid(key):
        pa = positions[key[0]]
        pb = positions[key[1]]
        return (round((pa[1] + pb[1]) / 2.0, 3),
                round((pa[0] + pb[0]) / 2.0, 3))

    return sorted(pairs.keys(), key=mid)


# ---------------------------------------------------------------- orientation
def wall_direction_at(xy, segs, tol):
    """Direction (radians, 0 <= a < pi) of the wall a column at xy should
    follow, or None if it is on no wall.

    Rule: a wall that runs THROUGH the point (T-junction, crossing, extra
    column) wins over a wall that ends there; among those, the longest wall
    wins. So at a T the column follows the continuous wall, and at an L
    corner it follows the longer of the two walls."""
    best = None
    best_key = None
    for s in segs:
        if not s.contains(xy, tol):
            continue
        t = s.param(xy)
        through = tol < t < s.length - tol
        key = (1 if through else 0, s.length)
        if best_key is None or key > best_key:
            best_key = key
            best = s
    if best is None:
        return None
    a = math.atan2(best.u[1], best.u[0])
    while a < 0:
        a += math.pi
    while a >= math.pi:
        a -= math.pi
    return a


def column_rotation(wall_angle):
    """Rotation for a rectangular column whose depth h (300) is along the
    family's local Y axis, so that h runs along the wall and b (230)
    matches the wall thickness. Result is in (-pi/2, pi/2]."""
    r = wall_angle - math.pi / 2.0
    while r <= -math.pi / 2.0:
        r += math.pi
    while r > math.pi / 2.0:
        r -= math.pi
    return r


# ---------------------------------------------------------------- outer / inner
def _ray_hits(p, d, segs):
    """Does the ray from p in direction d (unit) cross any wall?"""
    for s in segs:
        e = _sub(s.p1, s.p0)
        denom = _cross(d, e)
        if abs(denom) < 1e-12:
            continue
        w = _sub(s.p0, p)
        t = _cross(w, e) / denom          # distance along the ray
        u = _cross(w, d) / denom          # 0..1 along the wall
        if t > 0 and -1e-9 <= u <= 1 + 1e-9:
            return True
    return False


_DIRS = [(1, 0), (-1, 0), (0, 1), (0, -1),
         (0.7071, 0.7071), (-0.7071, 0.7071),
         (0.7071, -0.7071), (-0.7071, -0.7071)]


def is_perimeter(xy, segs, probe):
    """True if the column at xy is on the outside of the building.

    We step a short distance (probe, bigger than half a wall) away from the
    column in 8 directions. If from any of those points a straight line can
    reach far away without crossing a wall, that side is outside, so the
    column is a perimeter column."""
    for dx, dy in _DIRS:
        p = (xy[0] + dx * probe, xy[1] + dy * probe)
        if any(s.contains(p, probe * 0.25) for s in segs):
            continue
        for d in _DIRS:
            if not _ray_hits(p, d, segs):
                return True
    return False


def parse_size(text):
    """'230x450', '230 x 450', '230*450' -> (230.0, 450.0) or None."""
    t = text.lower().replace("mm", "").replace("*", "x").replace(" ", "")
    parts = t.split("x")
    if len(parts) != 2:
        return None
    try:
        b = float(parts[0])
        h = float(parts[1])
    except ValueError:
        return None
    if b <= 0 or h <= 0:
        return None
    return (b, h)
