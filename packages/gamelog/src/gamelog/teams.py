"""The thirty NBA clubs the game-log publisher always writes.

``NBA_TEAMS`` is the Ball Don't Lie abbreviation set the Event page loads:
two or three letters, matching ``gamelogSchema`` in ``apps/web``. The tuple
is sorted so team files and the manifest list stay in one order on every run.
``POSITIONS`` is the same five-value set as ``positionSchema``. ``MARKETS``
is re-exported from ``db.constants`` so a new box-score market cannot appear
here without the schema package adding it too.
"""

from __future__ import annotations

from db.constants import MARKETS

NBA_TEAMS: tuple[str, ...] = (
    "ATL",
    "BKN",
    "BOS",
    "CHA",
    "CHI",
    "CLE",
    "DAL",
    "DEN",
    "DET",
    "GSW",
    "HOU",
    "IND",
    "LAC",
    "LAL",
    "MEM",
    "MIA",
    "MIL",
    "MIN",
    "NOP",
    "NYK",
    "OKC",
    "ORL",
    "PHI",
    "PHX",
    "POR",
    "SAC",
    "SAS",
    "TOR",
    "UTA",
    "WAS",
)

POSITIONS: tuple[str, ...] = ("G", "F", "C", "G-F", "F-C")

# A combo is the sum of these counting columns. The keys are the ten
# ``stats`` fields on a published game, in the order the frontend reads them.
STAT_COMPONENTS: dict[str, tuple[str, ...]] = {
    "pts": ("pts",),
    "reb": ("reb",),
    "ast": ("ast",),
    "fg3m": ("fg3m",),
    "stl": ("stl",),
    "blk": ("blk",),
    "pr": ("pts", "reb"),
    "pa": ("pts", "ast"),
    "ra": ("reb", "ast"),
    "pra": ("pts", "reb", "ast"),
}

# BDL sometimes stores the same combo with the letters reversed.
POSITION_ALIASES: dict[str, str] = {
    "F-G": "G-F",
    "C-F": "F-C",
    "G/F": "G-F",
    "F/G": "G-F",
    "F/C": "F-C",
    "C/F": "F-C",
    "PG": "G",
    "SG": "G",
    "SF": "F",
    "PF": "F",
}

COUNTING_STATS: tuple[str, ...] = ("pts", "reb", "ast", "fg3m", "stl", "blk")

if tuple(STAT_COMPONENTS) != MARKETS:
    raise RuntimeError("STAT_COMPONENTS must list db.constants.MARKETS in that order")
