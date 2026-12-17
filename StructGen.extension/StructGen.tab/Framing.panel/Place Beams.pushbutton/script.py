# -*- coding: utf-8 -*-
"""Place beams along walls between consecutive StructGen columns, at every
level the columns reach (each upper level). Default 230 x 450 mm. Each beam
is tagged with an ID and the two column IDs it joins. Run Place Columns
first. Plinth beams have their own button (Place Plinth Beams)."""
__title__ = "Place\nBeams"
__author__ = "StructGen"

import sg_beams

sg_beams.place_beams(plinth=False)
