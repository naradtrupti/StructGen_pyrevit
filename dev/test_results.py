# -*- coding: utf-8 -*-
"""
Tests for lib/sg_results.py (reading the STAAD .ANL output), no STAAD needed.
    python dev/test_results.py      ->  "All results checks passed."

FAKE_ANL below copies the layout of a STAAD output file (page headers, input
echo, tables). When you have a real .anl, run:
    python dev/test_results.py path\\to\\model.anl
to see what the parser reads from it.
"""
from __future__ import division, print_function

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "StructGen.extension", "lib"))

import sg_results  # noqa: E402

FAKE_ANL = """
                 ****************************************************
                 *                                                  *
                 *           STAAD.Pro CONNECT Edition              *
                 *                                                  *
                 ****************************************************

     1. STAAD SPACE
   114. PERFORM ANALYSIS
   115. LOAD LIST 101 TO 113
   116. PRINT MEMBER FORCES ALL
  STAAD SPACE                                              -- PAGE NO.    7


   MEMBER END FORCES    STRUCTURE TYPE = SPACE
   -----------------
   ALL UNITS ARE -- KN   METE  (LOCAL )

   MEMBER  LOAD  JT     AXIAL   SHEAR-Y  SHEAR-Z   TORSION     MOM-Y      MOM-Z


    1001   101  1001     58.20     -2.10      0.85      0.00     -1.20     -3.10
                2001    -54.10      2.10     -0.85      0.00     -1.35     -3.20
           102  1001     49.00      3.40     -0.20      0.00      0.30      6.10
                2001    -45.80     -3.40      0.20      0.00      0.30      4.10

   20001   101  2001     -1.10     18.40      0.00      0.00      0.00     11.20
                2002      1.10     21.30      0.00      0.00      0.00    -17.90
  STAAD SPACE                                              -- PAGE NO.    8

   MEMBER  LOAD  JT     AXIAL   SHEAR-Y  SHEAR-Z   TORSION     MOM-Y      MOM-Z

           102  2001     -0.90     12.10      0.00      0.00      0.00      2.40
                2002      0.90     15.60      0.00      0.00      0.00     -9.80

   117. PRINT MAXFORCE ENVELOPE NSECTION 12 ALL
   118. LOAD LIST 1 TO 4
   119. PRINT SUPPORT REACTION
  STAAD SPACE                                              -- PAGE NO.    9

  SUPPORT REACTIONS -UNIT KN   METE      STRUCTURE TYPE = SPACE
  -----------------

  JOINT  LOAD   FORCE-X   FORCE-Y   FORCE-Z     MOM-X     MOM-Y     MOM Z

   1001    1     -4.21     -3.05      0.02      0.01      0.00      6.12
           2      0.03     -2.10     -4.30     -6.05      0.00     -0.04
           3      0.95     38.40     -0.70     -0.95      0.00     -1.30
           4      0.18      6.30     -0.12     -0.16      0.00     -0.22
   1005    1     -5.10      0.10      0.00      0.00      0.00      7.90
           2      0.00      0.05     -5.20     -8.10      0.00      0.00
           3      0.00    104.60      0.00      0.00      0.00      0.00
           4      0.00     19.80      0.00      0.00      0.00      0.00

           ************** END OF LATEST ANALYSIS RESULT **************

   120. FINISH
"""


def close(a, b, tol=1e-9):
    return abs(a - b) <= tol


def test_fake():
    assert sg_results.units_ok(FAKE_ANL)
    r = sg_results.parse_reactions(FAKE_ANL)
    assert sorted(r) == [1001, 1005], sorted(r)
    assert sorted(r[1001]) == [1, 2, 3, 4]
    assert r[1001][3] == (0.95, 38.40, -0.70, -0.95, 0.00, -1.30)
    assert r[1005][4][1] == 19.80
    m = sg_results.parse_member_forces(FAKE_ANL)
    assert sorted(m) == [1001, 20001], sorted(m)
    assert m[1001][102][2001] == (-45.80, -3.40, 0.20, 0.00, 0.30, 4.10)
    # rows after the page break still belong to member 20001
    assert m[20001][102][2002][5] == -9.80
    # DL + LL at joint 1001
    c = sg_results.combine(r[1001], {3: 1.0, 4: 1.0})
    assert close(c[1], 44.70)
    assert sg_results.combine(r[1001], {7: 1.0}) is None


if __name__ == "__main__":
    test_fake()
    print("All results checks passed.")
    if len(sys.argv) > 1:
        text = open(sys.argv[1]).read()
        r = sg_results.parse_reactions(text)
        m = sg_results.parse_member_forces(text)
        print("\n%s" % sys.argv[1])
        print("units kN / metre:", sg_results.units_ok(text))
        print("support joints:", len(r), sorted(r)[:12])
        for load in (3, 4):
            tot = sum(v[load][1] for v in r.values() if load in v)
            print("load %d: total FY = %.2f kN" % (load, tot))
        print("members with end forces:", len(m))
        loads = set()
        for v in m.values():
            loads.update(v.keys())
        print("load cases in member forces:", sorted(loads))
