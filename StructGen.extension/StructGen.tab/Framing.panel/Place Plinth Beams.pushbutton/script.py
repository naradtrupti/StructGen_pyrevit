# -*- coding: utf-8 -*-
"""Place plinth beams at the level the StructGen columns start from (Level 1),
along the same walls as the upper beams. Asks the size (default 230 x 450 mm).
They tie the column bases and carry the ground-floor walls: Export STAAD then
puts those walls on them as loads. Replaces only earlier plinth beams."""
__title__ = "Plinth\nBeams"
__author__ = "StructGen"

import sg_beams

sg_beams.place_beams(plinth=True)
