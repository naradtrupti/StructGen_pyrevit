# -*- coding: utf-8 -*-
"""
sg_results.py - StructGen: read results from the STAAD.Pro output file (.ANL).

Pure Python (IronPython 2.7 + Python 3). Tested by dev/test_results.py.

Export STAAD ends the .std with print commands, so after Run Analysis the
.ANL file holds:
    SUPPORT REACTIONS   for loads 1-4            -> parse_reactions()
    MEMBER END FORCES   for combinations 101-113 -> parse_member_forces()

How lines are read: STAAD prints one row per joint/load with plain numbers.
Instead of fixed column positions, each line is split into numbers and the
COUNT tells what it is:
    reactions:      8 numbers = joint load FX FY FZ MX MY MZ
                    7 numbers =       load FX FY FZ MX MY MZ (same joint as above)
    member forces:  9 numbers = member load joint FX FY FZ MX MY MZ
                    8 numbers =        load joint FX FY FZ MX MY MZ
                    7 numbers =             joint FX FY FZ MX MY MZ
Anything else (headings, page headers, blank lines) is skipped.

Units: Export STAAD uses UNIT METER KN, so forces are kN and moments kN m.
Reactions are the forces the support puts on the structure (global axes):
FY is + upward, so a column pushing down on its footing gives FY > 0.
"""
from __future__ import division

REACTION_TITLE = "SUPPORT REACTIONS"
MEMBER_TITLE = "MEMBER END FORCES"
OTHER_TITLES = ("JOINT DISPLACEMENT", "MEMBER FORCE ENVELOPE", "MAXIMUM", "MINIMUM",
                "SECTION FORCES", "END OF LATEST ANALYSIS", "MEMBER STRESSES",
                "STAAD.PRO", "LOADING", "ANALYSIS RESULTS")


def _numbers(line):
    parts = line.split()
    if not parts:
        return None
    try:
        return [float(p) for p in parts]
    except ValueError:
        return None


def _mode_change(upper, mode):
    if REACTION_TITLE in upper:
        return "react"
    if MEMBER_TITLE in upper:
        return "memb"
    for t in OTHER_TITLES:
        if t in upper:
            return None
    return mode


def units_ok(text):
    """True if every results heading says KN and METE (metre)."""
    found = False
    for line in text.splitlines():
        u = line.upper()
        if "UNIT" in u and (REACTION_TITLE in u or "ALL UNITS ARE" in u):
            found = True
            if "KN" not in u or "METE" not in u:
                return False
    return found


def parse_reactions(text):
    """{joint: {load: (FX, FY, FZ, MX, MY, MZ)}} in kN and kN m."""
    out = {}
    mode, joint = None, None
    for line in text.splitlines():
        new = _mode_change(line.upper(), mode)
        if new != mode:
            mode, joint = new, None
        if mode != "react":
            continue
        nums = _numbers(line)
        if nums is None:
            continue
        if len(nums) == 8 and nums[0] == int(nums[0]) and nums[1] == int(nums[1]):
            joint, load, vals = int(nums[0]), int(nums[1]), nums[2:]
        elif len(nums) == 7 and joint is not None and nums[0] == int(nums[0]):
            load, vals = int(nums[0]), nums[1:]
        else:
            continue
        out.setdefault(joint, {})[load] = tuple(vals)
    return out


def parse_member_forces(text):
    """{member: {load: {joint: (FX, FY, FZ, MX, MY, MZ)}}}, local axes, kN / kN m."""
    out = {}
    mode, member, load = None, None, None
    for line in text.splitlines():
        new = _mode_change(line.upper(), mode)
        if new != mode:
            mode, member, load = new, None, None
        if mode != "memb":
            continue
        nums = _numbers(line)
        if nums is None:
            continue
        if len(nums) == 9:
            member, load, joint, vals = int(nums[0]), int(nums[1]), int(nums[2]), nums[3:]
        elif len(nums) == 8 and member is not None:
            load, joint, vals = int(nums[0]), int(nums[1]), nums[2:]
        elif len(nums) == 7 and load is not None:
            joint, vals = int(nums[0]), nums[1:]
        else:
            continue
        out.setdefault(member, {}).setdefault(load, {})[joint] = tuple(vals)
    return out


def combine(cases, factors):
    """Add up result tuples: cases {load: tuple}, factors {load: factor}."""
    total = None
    for load, f in factors.items():
        vals = cases.get(load)
        if vals is None:
            return None
        if total is None:
            total = [0.0] * len(vals)
        for i, v in enumerate(vals):
            total[i] += f * v
    return tuple(total) if total is not None else None
