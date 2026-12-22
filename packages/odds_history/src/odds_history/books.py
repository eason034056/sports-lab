"""Odds API market codes and the nine BDL-overlap sportsbooks.

Threes map to ``fg3m``. That is the code in ``db.constants.MARKETS`` and the
stats column. The names below are the ones stored on ``odds_raw.vendor`` and
later read back when a median is rebuilt from the table.
"""

from __future__ import annotations

import re
import unicodedata

ODDS_API_MARKETS: dict[str, str] = {
    "player_points": "pts",
    "player_rebounds": "reb",
    "player_assists": "ast",
    "player_threes": "fg3m",
    "player_steals": "stl",
    "player_blocks": "blk",
    "player_points_rebounds": "pr",
    "player_points_assists": "pa",
    "player_rebounds_assists": "ra",
    "player_points_rebounds_assists": "pra",
}

# Normalized book token -> the vendor string stored in Postgres.
_OVERLAP: dict[str, str] = {
    "bally bet": "Bally Bet",
    "ballybet": "Bally Bet",
    "betparx": "BetParx",
    "bet parx": "BetParx",
    "betrivers": "BetRivers",
    "bet rivers": "BetRivers",
    "betway": "Betway",
    "caesars": "Caesars",
    "william hill": "Caesars",
    "william hill us": "Caesars",
    "williamhill": "Caesars",
    "williamhill us": "Caesars",
    "draft kings": "DraftKings",
    "draftkings": "DraftKings",
    "fanatics": "Fanatics",
    "fan duel": "FanDuel",
    "fanduel": "FanDuel",
    "rebet": "Rebet",
}


def normalize_name(value: str) -> str:
    """Fold accents, then lowercase and collapse to letters, digits, and spaces.

    ``NFKD`` splits ``Dončić`` into a base letter plus a combining mark. Marks
    in category ``Mn`` are dropped, so ``Luka Dončić`` and ``Luka Doncic`` are
    the same token. Periods and apostrophes are removed so ``P.J. Washington``
    and ``PJ Washington`` both become ``pj washington``. Other punctuation
    becomes a space, so ``williamhill_us`` becomes ``williamhill us``.
    """
    decomposed = unicodedata.normalize("NFKD", value)
    without_marks = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    text = without_marks.casefold().replace(".", "").replace("'", "").replace("’", "")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def _tokens(value: str | None) -> list[str]:
    if not value or not isinstance(value, str):
        return []
    spaced = normalize_name(value)
    if not spaced:
        return []
    compact = spaced.replace(" ", "")
    if compact == spaced:
        return [spaced]
    return [spaced, compact]


def classify_bookmaker(key: str | None, title: str | None) -> tuple[str, bool]:
    """Return ``(vendor, bdl_overlap)``.

    The Odds API key wins when it is one of the nine overlap books, so
    ``williamhill_us`` and ``caesars`` are both Caesars. A title is used when
    the key is missing or unknown. Any other book keeps its title (or the key
    when there is no title) and is marked outside the overlap set.
    """
    for token in _tokens(key):
        if token in _OVERLAP:
            return _OVERLAP[token], True
    title_tokens = _tokens(title)
    for token in title_tokens:
        if token in _OVERLAP:
            return _OVERLAP[token], True
    spaced = title_tokens[0] if title_tokens else ""
    if spaced:
        for alias, canonical in _OVERLAP.items():
            if " " in alias and spaced.startswith(alias + " "):
                return canonical, True
    display = title.strip() if isinstance(title, str) and title.strip() else ""
    if not display and isinstance(key, str):
        display = key.strip()
    return display, False


def is_bdl_overlap_vendor(vendor: str) -> bool:
    """True when a stored vendor name is one of the nine overlap books."""
    _name, overlap = classify_bookmaker(None, vendor)
    return overlap
