"""Market and snapshot-point lists shared by the schema and callers.

``MARKETS`` is the ten player-prop markets. ``SNAPSHOT_POINTS`` is the four
lead times. Together they are the 40 ``market_gate`` rows (10 x 4).
"""

SNAPSHOT_POINTS: tuple[str, ...] = ("12h", "6h", "3h", "1h")

MARKETS: tuple[str, ...] = (
    "pts",
    "reb",
    "ast",
    "fg3m",
    "stl",
    "blk",
    "pr",
    "pa",
    "ra",
    "pra",
)
