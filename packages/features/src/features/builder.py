"""Build point-in-time features for the ten full-game over/under markets.

``build_features(conn, as_of)`` returns one row for each upcoming player
prop whose game, box scores, and median line were knowable at ``as_of``.
``conn`` must yield dict rows, the same convention ``select_injury_report_as_of``
uses.

Point-in-time rules, all compared as UTC instants:

* ``games.available_at <= as_of``
* ``player_game_stats.available_at <= as_of`` and the joined game is visible
* a prior game also needs ``tip_utc <`` the target tip and a different
  ``game_id``
* ``odds_median.available_at <= as_of`` for games with ``tip_utc > as_of``
* the injury report comes only from ``select_injury_report_as_of``

Player rolling stats use prior games with ``min > 0``, ordered by
``(tip_utc, game_id)``. A combo stat is null for a game when any component
is null, and that game is left out of the combo series rather than treated
as zero. ``player_target_mean_season`` uses the target game's ``season``
only. The other rolling windows keep earlier seasons. Windows of 5 and 10
use however many prior games exist, up to that length.

Cold start, when the player or the team has no prior games: every mean,
EWMA, standard deviation, rate, and team or opponent total is ``0.0``.
``player_games_played`` is ``0.0``. ``rest_days`` is ``7.0`` and ``is_b2b``
is ``0.0``. No feature is null, NaN, or infinite. With a prior game,
``rest_days`` is the Eastern calendar-day gap from that game to the target,
and ``is_b2b`` is ``1.0`` when that gap is at most one day.

A prior game keeps the club from that game: a box-score row counts toward
the total of ``player_game_stats.team_id``, so a later trade does not change
it. A row with no club counts toward neither team. ``team_games_played``
counts prior visible games in which the team has at least one row.

The target game uses ``players.team_id``, the club today, because that game
is normally upcoming. A caller that builds features for a finished game
passes ``clubs_by_game`` with the club each player had in it.

Roster candidates for one game at ``as_of`` are the union of three sets.
A player whose current ``players.team_id`` is the home or away club is
included when that player has a visible ``player_game_stats`` row in the
target game's ``season`` on a different game. A matched
``injury_report_rows.player_id`` is included when the selected report is
``ok`` and the row's ``team_id`` is one of those two clubs. A player with
a visible ``odds_median`` row for that ``game_id`` and ``snapshot_point``
is included even when ``players.team_id`` is a third club. Opening night,
with no prior box in the new season, still keeps the injury-report and
lined players.

Injury features: ``ok`` reads ``injury_report_rows`` for the selected
report. ``empty_valid`` sets ``injury_report_available`` to ``1.0`` and
every count and flag to ``0.0``, including when stray rows are stored.
``failed``, ``missing``, or no report sets ``injury_report_available`` to
``0.0`` and the counts to ``0.0``. A newer report wins even when its
``parse_status`` is not ``ok``, so an older ``ok`` report stays hidden.
Status words are matched after stripping and case-folding, and only the
exact words out, doubtful, questionable, and probable set a flag.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from db.constants import MARKETS, SNAPSHOT_POINTS
from ingest.injury_parse import select_injury_report_as_of
from ingest.injury_reports import latest_public

from features.contract import (
    FEATURE_NAMES,
    MARKET_COMPONENTS,
    FeatureMap,
    FeatureRow,
    RosterFeatureRow,
)
from features.rolling import ewma, mean, sample_std

_SNAPSHOT_RANK = {"1h": 3, "3h": 2, "6h": 1, "12h": 0}
_REST_DEFAULT = 7.0
_STATUS_WORDS = ("out", "doubtful", "questionable", "probable")
_INJURY_FLAGS = tuple(f"player_injury_{word}" for word in _STATUS_WORDS)

_GAMES_SQL = """
SELECT game_id, season, tip_utc, game_date_et, home_team_id, away_team_id
FROM games
WHERE available_at <= %(as_of)s
"""

_STATS_SQL = """
SELECT pgs.game_id,
       pgs.player_id,
       pgs.starter,
       pgs."min" AS minutes,
       pgs.pts,
       pgs.reb,
       pgs.ast,
       pgs.fg3m,
       pgs.stl,
       pgs.blk,
       pgs.team_id
FROM player_game_stats pgs
JOIN games g ON g.game_id = pgs.game_id
WHERE pgs.available_at <= %(as_of)s
  AND g.available_at <= %(as_of)s
"""

_PLAYERS_SQL = """
SELECT player_id, team_id
FROM players
"""

_ODDS_SQL = """
SELECT om.game_id,
       om.player_id,
       om.market,
       om.snapshot_point,
       om.tip_utc,
       om.line,
       om.book_count,
       om.available_at,
       g.tip_utc AS game_tip_utc,
       g.season,
       g.game_date_et,
       g.home_team_id,
       g.away_team_id
FROM odds_median om
JOIN games g ON g.game_id = om.game_id
WHERE om.available_at <= %(as_of)s
  AND g.available_at <= %(as_of)s
  AND g.tip_utc > %(as_of)s
  AND om.market = ANY(%(markets)s)
  AND (
        %(snapshot_point)s::text IS NULL
        OR om.snapshot_point = %(snapshot_point)s
      )
"""

_INJURY_ROWS_SQL = """
SELECT team_id, player_raw, player_id, status
FROM injury_report_rows
WHERE report_id = %(report_id)s
"""

_ALL_GAMES_SQL = """
SELECT game_id, season, tip_utc, game_date_et, home_team_id, away_team_id, available_at
FROM games
"""

_ALL_STATS_SQL = """
SELECT pgs.game_id,
       pgs.player_id,
       pgs.starter,
       pgs."min" AS minutes,
       pgs.pts,
       pgs.reb,
       pgs.ast,
       pgs.fg3m,
       pgs.stl,
       pgs.blk,
       pgs.team_id,
       pgs.available_at,
       g.available_at AS game_available_at
FROM player_game_stats pgs
JOIN games g ON g.game_id = pgs.game_id
"""

_ALL_ODDS_SQL = """
SELECT om.game_id,
       om.player_id,
       om.market,
       om.snapshot_point,
       om.tip_utc,
       om.line,
       om.book_count,
       om.available_at,
       g.tip_utc AS game_tip_utc,
       g.season,
       g.game_date_et,
       g.home_team_id,
       g.away_team_id,
       g.available_at AS game_available_at
FROM odds_median om
JOIN games g ON g.game_id = om.game_id
"""

_ALL_REPORTS_SQL = """
SELECT report_id, published_at_et, parse_status
FROM injury_reports
"""

_ALL_INJURY_ROWS_SQL = """
SELECT report_id, team_id, player_raw, player_id, status
FROM injury_report_rows
"""


def build_features(
    conn: Any,
    as_of: datetime,
    *,
    snapshot_point: str | None = None,
    markets: Sequence[str] | None = None,
) -> tuple[FeatureRow, ...]:
    """Return feature rows knowable at ``as_of``.

    ``as_of`` must be timezone-aware. ``snapshot_point`` limits the median
    to one of ``12h``, ``6h``, ``3h``, or ``1h``. When it is omitted, each
    ``(game_id, player_id, market)`` keeps the latest median: newest
    ``available_at``, then ``1h`` over ``3h`` over ``6h`` over ``12h``, then
    the later ``tip_utc``. ``markets`` defaults to all ten full-game markets.
    """
    as_of_utc = _require_utc(as_of)
    point = _require_point(snapshot_point)
    chosen = _require_markets(markets)
    if not chosen:
        return ()
    history = _History.load(conn, as_of_utc, point, chosen)
    rows = [history.row_for(quote) for quote in history.quotes]
    rows.sort(
        key=lambda row: (
            row.tip_utc,
            row.game_id,
            row.player_id,
            row.market,
            row.snapshot_point,
        )
    )
    return tuple(rows)


_ACTIVE_SEASON_SQL = """
SELECT DISTINCT p.player_id
FROM players p
JOIN player_game_stats pgs ON pgs.player_id = p.player_id
JOIN games g ON g.game_id = pgs.game_id
JOIN games target ON target.game_id = %(game_id)s
WHERE p.team_id IN (%(home)s, %(away)s)
  AND g.season = %(season)s
  AND g.game_id <> %(game_id)s
  AND g.tip_utc < target.tip_utc
  AND pgs.available_at <= %(as_of)s
  AND g.available_at <= %(as_of)s
"""

_INJURY_CANDIDATE_SQL = """
SELECT DISTINCT player_id
FROM injury_report_rows
WHERE report_id = %(report_id)s
  AND team_id IN (%(home)s, %(away)s)
  AND player_id IS NOT NULL
"""


def active_roster_player_ids(
    conn: Any,
    *,
    game_id: int,
    home_team_id: int,
    away_team_id: int,
    season: str,
    as_of: datetime,
) -> list[int]:
    """Return current-season and injury-report candidates for one game.

    A current ``players.team_id`` on the home or away club is not enough.
    The player needs a visible box in ``season`` on another game, or a
    matched row on the injury report selected at ``as_of``. Lined players
    are added by the caller from ``odds_median``.
    """
    as_of_utc = _require_utc(as_of)
    params = {
        "game_id": int(game_id),
        "home": int(home_team_id),
        "away": int(away_team_id),
        "season": season,
        "as_of": as_of_utc,
    }
    found = {int(row["player_id"]) for row in conn.execute(_ACTIVE_SEASON_SQL, params).fetchall()}
    report = select_injury_report_as_of(conn, as_of_utc)
    if report is not None and report.parse_status == "ok":
        injury_params = {
            "report_id": report.report_id,
            "home": int(home_team_id),
            "away": int(away_team_id),
        }
        found.update(
            int(row["player_id"])
            for row in conn.execute(_INJURY_CANDIDATE_SQL, injury_params).fetchall()
        )
    return sorted(found)


def build_roster_features(
    conn: Any,
    game_id: int,
    as_of: datetime,
    snapshot_point: str,
    *,
    markets: Sequence[str] | None = None,
    extra_player_ids: Sequence[int] | None = None,
) -> tuple[RosterFeatureRow, ...]:
    """Return point-in-time features for one game without requiring a quote.

    ``build_features`` only emits a row when ``odds_median`` has a visible
    line. This function keeps the same history rules and fills the players
    who have no median yet.

    The player universe is the dated active candidate roster: current-season
    players on the two clubs, matched injury-report players for those clubs,
    and players with a visible median for this game and snapshot.
    ``extra_player_ids`` adds other players the caller already knows about.
    Those extras are not part of the no-line universe.

    History rules, compared as UTC instants:

    * ``games.available_at <= as_of`` and ``player_game_stats.available_at
      <= as_of``
    * a prior game also needs ``tip_utc`` before the target tip and a
      different ``game_id``
    * the injury report comes from ``select_injury_report_as_of``, so
      it was public at ``as_of``

    The target game itself must already be visible. ``snapshot_point`` is
    one of ``12h``, ``6h``, ``3h``, or ``1h``. ``markets`` defaults to all
    ten full-game markets.
    """
    as_of_utc = _require_utc(as_of)
    point = _require_point(snapshot_point)
    if point is None:
        raise ValueError("snapshot_point is required")
    chosen = _require_markets(markets)
    if not chosen:
        return ()
    history = _History.load(conn, as_of_utc, point, chosen)
    rows = history.roster_rows(int(game_id), point, chosen, extra_player_ids or ())
    rows.sort(key=lambda row: (row.player_id, row.market))
    return tuple(rows)


def iter_roster_features_for_cutoffs(
    conn: Any,
    cutoffs: Sequence[tuple[int, datetime, str]],
    *,
    markets: Sequence[str] | None = None,
    extra_player_ids_by_game: Mapping[int, Sequence[int]] | None = None,
    clubs_by_game: Mapping[int, Mapping[int, int]] | None = None,
) -> Iterator[tuple[RosterFeatureRow, ...]]:
    """Yield one cutoff's roster rows at a time.

    ``clubs_by_game`` maps a target game to the club each player had in it.
    A player it does not name is placed on the club today.

    History tables load once. The caller can drop each batch after it copies
    the rows it needs, so a full historical build does not keep every roster
    row.
    """
    chosen = _require_markets(markets)
    if not chosen or not cutoffs:
        return
    archive = _Archive.load(conn)
    extras = extra_player_ids_by_game or {}
    prepared: list[tuple[datetime, int, str]] = []
    for game_id, as_of, snapshot_point in cutoffs:
        as_of_utc = _require_utc(as_of)
        point = _require_point(snapshot_point)
        if point is None:
            raise ValueError("snapshot_point is required")
        prepared.append((as_of_utc, int(game_id), point))
    walk = _RosterWalk(archive, clubs_by_game or {})
    for as_of_utc, game_id, point in sorted(prepared, key=lambda item: item[0]):
        history = walk.at(as_of_utc)
        rows = history.roster_rows(game_id, point, chosen, extras.get(game_id, ()))
        rows.sort(key=lambda row: (row.player_id, row.market))
        yield tuple(rows)


def build_roster_features_for_cutoffs(
    conn: Any,
    cutoffs: Sequence[tuple[int, datetime, str]],
    *,
    markets: Sequence[str] | None = None,
    extra_player_ids_by_game: Mapping[int, Sequence[int]] | None = None,
) -> tuple[RosterFeatureRow, ...]:
    """Return roster features for many ``(game_id, as_of, snapshot_point)`` cutoffs.

    History tables are loaded once. Visible games, box scores, and injury
    reports then advance with ``as_of``. Each cutoff still sees only rows
    knowable at that instant. Callers that only need labeled rows should
    consume ``iter_roster_features_for_cutoffs`` and drop each batch.
    """
    rows: list[RosterFeatureRow] = []
    for batch in iter_roster_features_for_cutoffs(
        conn,
        cutoffs,
        markets=markets,
        extra_player_ids_by_game=extra_player_ids_by_game,
    ):
        rows.extend(batch)
    rows.sort(
        key=lambda row: (
            row.tip_utc,
            row.game_id,
            row.as_of,
            row.snapshot_point,
            row.player_id,
            row.market,
        )
    )
    return tuple(rows)


def _require_utc(as_of: datetime) -> datetime:
    if not isinstance(as_of, datetime) or as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    return as_of.astimezone(UTC)


def _require_point(snapshot_point: str | None) -> str | None:
    if snapshot_point is None:
        return None
    if snapshot_point not in SNAPSHOT_POINTS:
        listed = ", ".join(SNAPSHOT_POINTS)
        raise ValueError(f"snapshot_point must be one of {listed}, not {snapshot_point}")
    return snapshot_point


def _require_markets(markets: Sequence[str] | None) -> tuple[str, ...]:
    if markets is None:
        return MARKETS
    chosen: list[str] = []
    seen: set[str] = set()
    for market in markets:
        if market not in MARKET_COMPONENTS:
            raise ValueError(f"unknown market: {market}")
        if market not in seen:
            chosen.append(market)
            seen.add(market)
    return tuple(chosen)


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(UTC)


def _number(value: object) -> float | None:
    if value is None:
        return None
    return float(value)  # type: ignore[arg-type]


def _line(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _status_word(status: object) -> str | None:
    if not isinstance(status, str):
        return None
    word = " ".join(status.split()).casefold()
    if word in _STATUS_WORDS:
        return word
    return None


def _stat_value(box: _Box, components: tuple[str, ...]) -> float | None:
    total = 0.0
    for name in components:
        value = getattr(box, name)
        if value is None:
            return None
        total += value
    return total


class _Game:
    __slots__ = (
        "away_team_id",
        "game_date_et",
        "game_id",
        "home_team_id",
        "season",
        "tip_utc",
    )

    def __init__(
        self,
        game_id: int,
        season: str,
        tip_utc: datetime,
        game_date_et: date,
        home_team_id: int,
        away_team_id: int,
    ) -> None:
        self.game_id = game_id
        self.season = season
        self.tip_utc = tip_utc
        self.game_date_et = game_date_et
        self.home_team_id = home_team_id
        self.away_team_id = away_team_id


class _Box:
    __slots__ = (
        "ast",
        "blk",
        "fg3m",
        "game_id",
        "minutes",
        "player_id",
        "pts",
        "reb",
        "starter",
        "stl",
        "team_id",
    )

    def __init__(self, row: Mapping[str, Any]) -> None:
        self.game_id = int(row["game_id"])
        self.player_id = int(row["player_id"])
        starter = row["starter"]
        self.starter = starter if isinstance(starter, bool) else None
        self.minutes = float(row["minutes"])
        self.pts = _number(row["pts"])
        self.reb = _number(row["reb"])
        self.ast = _number(row["ast"])
        self.fg3m = _number(row["fg3m"])
        self.stl = _number(row["stl"])
        self.blk = _number(row["blk"])
        self.team_id = None if row["team_id"] is None else int(row["team_id"])


class _Quote:
    __slots__ = (
        "available_at",
        "book_count",
        "game",
        "line",
        "market",
        "player_id",
        "snapshot_point",
    )

    def __init__(self, row: Mapping[str, Any]) -> None:
        self.player_id = int(row["player_id"])
        self.market = str(row["market"])
        self.snapshot_point = str(row["snapshot_point"])
        self.line = _line(row["line"])
        self.book_count = int(row["book_count"])
        self.available_at = _utc(row["available_at"])
        self.game = _Game(
            int(row["game_id"]),
            str(row["season"]),
            _utc(row["game_tip_utc"]),
            row["game_date_et"],
            int(row["home_team_id"]),
            int(row["away_team_id"]),
        )


def _quote_sort_key(row: Mapping[str, Any]) -> tuple[datetime, int, datetime]:
    return (
        _utc(row["available_at"]),
        _SNAPSHOT_RANK[str(row["snapshot_point"])],
        _utc(row["tip_utc"]),
    )


class _History:
    def __init__(
        self,
        as_of: datetime,
        games: dict[int, _Game],
        boxes_by_player: dict[int, list[_Box]],
        boxes_by_game: dict[int, list[_Box]],
        player_team: dict[int, int | None],
        quotes: list[_Quote],
        injury_status: str | None,
        injury_rows: list[Mapping[str, Any]],
        clubs_by_game: Mapping[int, Mapping[int, int]] | None = None,
    ) -> None:
        self.as_of = as_of
        self.games = games
        self.boxes_by_player = boxes_by_player
        self.boxes_by_game = boxes_by_game
        self.player_team = player_team
        self.quotes = quotes
        self.injury_status = injury_status
        self.injury_rows = injury_rows
        self.clubs_by_game = clubs_by_game or {}
        self.games_by_team = _index_games(games)
        self._played_cache: dict[tuple[int, int], list[tuple[_Game, _Box]]] = {}
        self._team_games_cache: dict[tuple[int, int], list[_Game]] = {}
        self._team_total_cache: dict[tuple[int, int, tuple[str, ...]], float | None] = {}
        self._team_block_cache: dict[tuple[int | None, int, tuple[str, ...]], dict[str, float]] = {}
        self._opp_block_cache: dict[tuple[int | None, int, tuple[str, ...]], dict[str, float]] = {}

    def clear_caches(self) -> None:
        self._played_cache.clear()
        self._team_games_cache.clear()
        self._team_total_cache.clear()
        self._team_block_cache.clear()
        self._opp_block_cache.clear()

    @classmethod
    def load(
        cls,
        conn: Any,
        as_of: datetime,
        snapshot_point: str | None,
        markets: Sequence[str],
    ) -> _History:
        params = {"as_of": as_of, "snapshot_point": snapshot_point, "markets": list(markets)}
        game_rows = conn.execute(_GAMES_SQL, params).fetchall()
        stat_rows = conn.execute(_STATS_SQL, params).fetchall()
        player_rows = conn.execute(_PLAYERS_SQL).fetchall()
        odds_rows = conn.execute(_ODDS_SQL, params).fetchall()
        report = select_injury_report_as_of(conn, as_of)
        injury_status = None if report is None else report.parse_status
        injury_rows: list[Mapping[str, Any]] = []
        if injury_status == "ok":
            injury_rows = list(
                conn.execute(_INJURY_ROWS_SQL, {"report_id": report.report_id}).fetchall()
            )
        games = {
            int(row["game_id"]): _Game(
                int(row["game_id"]),
                str(row["season"]),
                _utc(row["tip_utc"]),
                row["game_date_et"],
                int(row["home_team_id"]),
                int(row["away_team_id"]),
            )
            for row in game_rows
        }
        boxes_by_player: dict[int, list[_Box]] = {}
        boxes_by_game: dict[int, list[_Box]] = {}
        for raw in stat_rows:
            box = _Box(raw)
            boxes_by_player.setdefault(box.player_id, []).append(box)
            boxes_by_game.setdefault(box.game_id, []).append(box)
        for boxes in boxes_by_game.values():
            boxes.sort(key=lambda box: box.player_id)
        player_team = {
            int(row["player_id"]): (None if row["team_id"] is None else int(row["team_id"]))
            for row in player_rows
        }
        grouped: dict[tuple[int, int, str], list[Mapping[str, Any]]] = {}
        for row in odds_rows:
            key = (int(row["game_id"]), int(row["player_id"]), str(row["market"]))
            grouped.setdefault(key, []).append(row)
        quotes = [_Quote(max(group, key=_quote_sort_key)) for group in grouped.values()]
        return cls(
            as_of,
            games,
            boxes_by_player,
            boxes_by_game,
            player_team,
            quotes,
            injury_status,
            injury_rows,
        )

    def row_for(self, quote: _Quote) -> FeatureRow:
        game = quote.game
        team_id, opp_id, _is_home = _sides(
            game.home_team_id,
            game.away_team_id,
            self._club(quote.player_id, game),
        )
        return FeatureRow(
            game_id=game.game_id,
            player_id=quote.player_id,
            team_id=team_id,
            opponent_team_id=opp_id,
            market=quote.market,
            snapshot_point=quote.snapshot_point,
            tip_utc=game.tip_utc,
            as_of=self.as_of,
            line=quote.line,
            book_count=quote.book_count,
            odds_available_at=quote.available_at,
            features=self.features_for(quote.player_id, game, quote.market),
        )

    def features_for(self, player_id: int, game: _Game, market: str) -> Mapping[str, float]:
        """Feature map for one player. The prop line is not an input."""
        team_id, opp_id, is_home = _sides(
            game.home_team_id,
            game.away_team_id,
            self._club(player_id, game),
        )
        played = self._played(player_id, game)
        components = MARKET_COMPONENTS[market]
        target = _series(played, components)
        season_values = _series(played, components, season=game.season)
        minutes = [box.minutes for _prior, box in played]
        payload: dict[str, float] = {
            "player_target_mean_5": mean(target, 5),
            "player_target_mean_10": mean(target, 10),
            "player_target_mean_season": mean(season_values),
            "player_target_ewma_5": ewma(target, 5),
            "player_target_ewma_10": ewma(target, 10),
            "player_target_std_10": sample_std(target, 10),
            "player_min_mean_5": mean(minutes, 5),
            "player_min_mean_10": mean(minutes, 10),
            "player_min_ewma_5": ewma(minutes, 5),
            "player_pts_mean_5": mean(_series(played, ("pts",)), 5),
            "player_reb_mean_5": mean(_series(played, ("reb",)), 5),
            "player_ast_mean_5": mean(_series(played, ("ast",)), 5),
            "player_fg3m_mean_5": mean(_series(played, ("fg3m",)), 5),
            "player_stl_mean_5": mean(_series(played, ("stl",)), 5),
            "player_blk_mean_5": mean(_series(played, ("blk",)), 5),
            "player_games_played": float(len(played)),
            "player_starter_rate_5": _starter_rate(played, 5),
            "player_starter_rate_10": _starter_rate(played, 10),
            "is_home": is_home,
            "rest_days": _rest(played, game)[0],
            "is_b2b": _rest(played, game)[1],
        }
        payload.update(self._team_block(team_id, game, components))
        payload.update(self._opp_block(opp_id, game, components))
        payload.update(self._injury_block(player_id, team_id, opp_id, game))
        return FeatureMap(tuple(payload[name] for name in FEATURE_NAMES))

    def roster_rows(
        self,
        game_id: int,
        snapshot_point: str,
        markets: Sequence[str],
        extra_player_ids: Sequence[int],
    ) -> list[RosterFeatureRow]:
        game = self.games.get(game_id)
        if game is None:
            raise ValueError(f"game {game_id} is not visible at as_of")
        player_ids = sorted(self._candidate_ids(game, snapshot_point))
        seen = set(player_ids)
        for player_id in extra_player_ids:
            if player_id in seen:
                continue
            if player_id not in self.player_team:
                raise ValueError(f"unknown player_id {player_id}")
            player_ids.append(player_id)
            seen.add(player_id)
        player_ids.sort()
        rows: list[RosterFeatureRow] = []
        for player_id in player_ids:
            team_id, opp_id, _is_home = _sides(
                game.home_team_id,
                game.away_team_id,
                self._club(player_id, game),
            )
            for market in markets:
                rows.append(
                    RosterFeatureRow(
                        game_id=game.game_id,
                        player_id=player_id,
                        team_id=team_id,
                        opponent_team_id=opp_id,
                        market=market,
                        snapshot_point=snapshot_point,
                        tip_utc=game.tip_utc,
                        as_of=self.as_of,
                        features=self.features_for(player_id, game, market),
                    )
                )
        return rows

    def _club(self, player_id: int, target: _Game) -> int | None:
        known = self.clubs_by_game.get(target.game_id, {})
        return known.get(player_id, self.player_team.get(player_id))

    def _candidate_ids(self, game: _Game, snapshot_point: str) -> set[int]:
        clubs = {game.home_team_id, game.away_team_id}
        found: set[int] = set()
        for player_id, team_id in self.player_team.items():
            if team_id in clubs and self._played_this_season(player_id, game):
                found.add(player_id)
        for row in self.injury_rows:
            raw_id = row["player_id"]
            if raw_id is None or int(row["team_id"]) not in clubs:
                continue
            player_id = int(raw_id)
            if player_id in self.player_team:
                found.add(player_id)
        for quote in self.quotes:
            if quote.game.game_id == game.game_id and quote.snapshot_point == snapshot_point:
                if quote.player_id in self.player_team:
                    found.add(quote.player_id)
        return found

    def _played_this_season(self, player_id: int, target: _Game) -> bool:
        for box in self.boxes_by_player.get(player_id, ()):
            prior = self.games.get(box.game_id)
            if prior is None or prior.game_id == target.game_id:
                continue
            if prior.season == target.season and prior.tip_utc < target.tip_utc:
                return True
        return False

    def _played(self, player_id: int, target: _Game) -> list[tuple[_Game, _Box]]:
        key = (player_id, target.game_id)
        cached = self._played_cache.get(key)
        if cached is not None:
            return cached
        rows: list[tuple[_Game, _Box]] = []
        for box in self.boxes_by_player.get(player_id, ()):
            game = self.games.get(box.game_id)
            if game is None or game.game_id == target.game_id:
                continue
            if not game.tip_utc < target.tip_utc or box.minutes <= 0:
                continue
            rows.append((game, box))
        rows.sort(key=lambda item: (item[0].tip_utc, item[0].game_id))
        self._played_cache[key] = rows
        return rows

    def _team_games(self, team_id: int, target: _Game) -> list[_Game]:
        key = (team_id, target.game_id)
        cached = self._team_games_cache.get(key)
        if cached is not None:
            return cached
        games = [
            game
            for game in self.games_by_team.get(team_id, ())
            if game.game_id != target.game_id
            and game.tip_utc < target.tip_utc
            and self._team_has_row(game.game_id, team_id)
        ]
        games.sort(key=lambda game: (game.tip_utc, game.game_id))
        self._team_games_cache[key] = games
        return games

    def _team_has_row(self, game_id: int, team_id: int) -> bool:
        return any(box.team_id == team_id for box in self.boxes_by_game.get(game_id, ()))

    def _team_total(
        self,
        game_id: int,
        team_id: int,
        components: tuple[str, ...],
    ) -> float | None:
        key = (game_id, team_id, components)
        if key in self._team_total_cache:
            return self._team_total_cache[key]
        total = 0.0
        seen = False
        for box in self.boxes_by_game.get(game_id, ()):
            if box.team_id != team_id:
                continue
            value = _stat_value(box, components)
            if value is None:
                continue
            total += value
            seen = True
        result = total if seen else None
        self._team_total_cache[key] = result
        return result

    def _team_block(
        self,
        team_id: int | None,
        target: _Game,
        components: tuple[str, ...],
    ) -> dict[str, float]:
        cache_key = (team_id, target.game_id, components)
        cached = self._team_block_cache.get(cache_key)
        if cached is not None:
            return cached
        if team_id is None:
            empty = {
                "team_pts_mean_5": 0.0,
                "team_pts_ewma_5": 0.0,
                "team_target_stat_mean_5": 0.0,
                "team_games_played": 0.0,
            }
            self._team_block_cache[cache_key] = empty
            return empty
        games = self._team_games(team_id, target)
        points = _present(self._team_total(game.game_id, team_id, ("pts",)) for game in games)
        target_stat = _present(
            self._team_total(game.game_id, team_id, components) for game in games
        )
        block = {
            "team_pts_mean_5": mean(points, 5),
            "team_pts_ewma_5": ewma(points, 5),
            "team_target_stat_mean_5": mean(target_stat, 5),
            "team_games_played": float(len(games)),
        }
        self._team_block_cache[cache_key] = block
        return block

    def _opp_block(
        self,
        opp_id: int | None,
        target: _Game,
        components: tuple[str, ...],
    ) -> dict[str, float]:
        cache_key = (opp_id, target.game_id, components)
        cached = self._opp_block_cache.get(cache_key)
        if cached is not None:
            return cached
        empty = {
            "opp_pts_allowed_mean_5": 0.0,
            "opp_pts_allowed_ewma_5": 0.0,
            "opp_target_stat_allowed_mean_5": 0.0,
            "opp_games_played": 0.0,
        }
        if opp_id is None:
            self._opp_block_cache[cache_key] = empty
            return empty
        games = self._team_games(opp_id, target)
        allowed_points: list[float] = []
        allowed_target: list[float] = []
        for game in games:
            other = game.away_team_id if game.home_team_id == opp_id else game.home_team_id
            points = self._team_total(game.game_id, other, ("pts",))
            if points is not None:
                allowed_points.append(points)
            stat = self._team_total(game.game_id, other, components)
            if stat is not None:
                allowed_target.append(stat)
        block = {
            "opp_pts_allowed_mean_5": mean(allowed_points, 5),
            "opp_pts_allowed_ewma_5": ewma(allowed_points, 5),
            "opp_target_stat_allowed_mean_5": mean(allowed_target, 5),
            "opp_games_played": float(len(games)),
        }
        self._opp_block_cache[cache_key] = block
        return block

    def _injury_block(
        self,
        player_id: int,
        team_id: int | None,
        opp_id: int | None,
        target: _Game,
    ) -> dict[str, float]:
        zeros = dict.fromkeys(_INJURY_FLAGS, 0.0)
        zeros.update(
            {
                "injury_report_available": 0.0,
                "team_teammates_out": 0.0,
                "team_teammates_doubtful": 0.0,
                "team_teammates_questionable": 0.0,
                "team_missing_min_out": 0.0,
                "opp_players_out": 0.0,
            }
        )
        if self.injury_status == "empty_valid":
            zeros["injury_report_available"] = 1.0
            return zeros
        if self.injury_status != "ok":
            return zeros
        zeros["injury_report_available"] = 1.0
        for row in self.injury_rows:
            raw_id = row["player_id"]
            if raw_id is None or int(raw_id) != player_id:
                continue
            word = _status_word(row["status"])
            if word is not None:
                zeros[f"player_injury_{word}"] = 1.0
        if team_id is not None:
            for word in ("out", "doubtful", "questionable"):
                zeros[f"team_teammates_{word}"] = _count_status(
                    self.injury_rows,
                    team_id,
                    word,
                    exclude_player=player_id,
                )
            zeros["team_missing_min_out"] = self._missing_minutes(player_id, team_id, target)
        if opp_id is not None:
            zeros["opp_players_out"] = _count_status(
                self.injury_rows,
                opp_id,
                "out",
                exclude_player=None,
            )
        return zeros

    def _missing_minutes(self, player_id: int, team_id: int, target: _Game) -> float:
        seen: set[int] = set()
        total = 0.0
        for row in self.injury_rows:
            if int(row["team_id"]) != team_id or _status_word(row["status"]) != "out":
                continue
            raw_id = row["player_id"]
            if raw_id is None:
                continue
            mate_id = int(raw_id)
            if mate_id == player_id or mate_id in seen:
                continue
            seen.add(mate_id)
            played = self._played(mate_id, target)
            total += mean([box.minutes for _game, box in played], 5)
        return total


def _sides(
    home: int,
    away: int,
    player_team: int | None,
) -> tuple[int | None, int | None, float]:
    if player_team == home:
        return home, away, 1.0
    if player_team == away:
        return away, home, 0.0
    return player_team, None, 0.0


def _series(
    played: list[tuple[_Game, _Box]],
    components: tuple[str, ...],
    *,
    season: str | None = None,
) -> list[float]:
    values: list[float] = []
    for game, box in played:
        if season is not None and game.season != season:
            continue
        value = _stat_value(box, components)
        if value is not None:
            values.append(value)
    return values


def _starter_rate(played: list[tuple[_Game, _Box]], window: int) -> float:
    tail = played[-window:]
    if not tail:
        return 0.0
    starts = sum(1 for _game, box in tail if box.starter is True)
    return starts / len(tail)


def _rest(played: list[tuple[_Game, _Box]], target: _Game) -> tuple[float, float]:
    if not played:
        return _REST_DEFAULT, 0.0
    days = (target.game_date_et - played[-1][0].game_date_et).days
    if days < 0:
        days = 0
    rest = float(days)
    return rest, (1.0 if rest <= 1.0 else 0.0)


def _present(values: Any) -> list[float]:
    return [value for value in values if value is not None]


def _count_status(
    rows: list[Mapping[str, Any]],
    team_id: int,
    word: str,
    *,
    exclude_player: int | None,
) -> float:
    seen: set[tuple[str, object]] = set()
    for row in rows:
        if int(row["team_id"]) != team_id or _status_word(row["status"]) != word:
            continue
        raw_id = row["player_id"]
        if exclude_player is not None and raw_id is not None and int(raw_id) == exclude_player:
            continue
        if raw_id is None:
            seen.add(("raw", row["player_raw"]))
        else:
            seen.add(("id", int(raw_id)))
    return float(len(seen))


def _index_games(games: Mapping[int, _Game]) -> dict[int, list[_Game]]:
    indexed: dict[int, list[_Game]] = {}
    for game in games.values():
        indexed.setdefault(game.home_team_id, []).append(game)
        indexed.setdefault(game.away_team_id, []).append(game)
    return indexed


class _RosterWalk:
    """Advance visible roster history as ``as_of`` moves forward."""

    def __init__(self, archive: _Archive, clubs_by_game: Mapping[int, Mapping[int, int]]) -> None:
        self.archive = archive
        self.clubs_by_game = clubs_by_game
        self.player_team = {
            int(row["player_id"]): (None if row["team_id"] is None else int(row["team_id"]))
            for row in archive.players
        }
        self._reset()

    def _reset(self) -> None:
        self.game_index = 0
        self.stat_index = 0
        self.pending_stats: list[Mapping[str, Any]] = []
        self.games: dict[int, _Game] = {}
        self.boxes_by_player: dict[int, list[_Box]] = {}
        self.boxes_by_game: dict[int, list[_Box]] = {}
        self.games_by_team: dict[int, list[_Game]] = {}
        self.odds_index = 0
        self.pending_odds: list[Mapping[str, Any]] = []
        self.upcoming_odds: list[Mapping[str, Any]] = []
        self.history: _History | None = None
        self.as_of: datetime | None = None

    def at(self, as_of: datetime) -> _History:
        if self.as_of is not None and as_of < self.as_of:
            self._reset()
        grew = self._ingest(as_of)
        report = _report_as_of(self.archive.reports, as_of)
        injury_status = None if report is None else str(report["parse_status"])
        injury_rows: list[Mapping[str, Any]] = []
        if injury_status == "ok" and report is not None:
            injury_rows = list(self.archive.injury_rows.get(int(report["report_id"]), ()))
        self.upcoming_odds = [
            row for row in self.upcoming_odds if self.games[int(row["game_id"])].tip_utc > as_of
        ]
        quotes = _latest_quotes(self.upcoming_odds)
        if self.history is None:
            self.history = _History(
                as_of,
                self.games,
                self.boxes_by_player,
                self.boxes_by_game,
                self.player_team,
                quotes,
                injury_status,
                injury_rows,
                self.clubs_by_game,
            )
            self.history.games_by_team = self.games_by_team
        else:
            self.history.as_of = as_of
            self.history.quotes = quotes
            self.history.injury_status = injury_status
            self.history.injury_rows = injury_rows
            if grew:
                self.history.clear_caches()
        self.as_of = as_of
        return self.history

    def _ingest(self, as_of: datetime) -> bool:
        grew = False
        games = self.archive.games
        while self.game_index < len(games):
            row = games[self.game_index]
            if row["_available_at"] > as_of:
                break
            self._add_game(row)
            self.game_index += 1
            grew = True
        if grew:
            self._flush_pending()
        stats = self.archive.stats
        while self.stat_index < len(stats):
            row = stats[self.stat_index]
            if row["_available_at"] > as_of:
                break
            self.stat_index += 1
            if int(row["game_id"]) in self.games:
                self._add_box(row)
                grew = True
            else:
                self.pending_stats.append(row)
        odds = self.archive.odds
        while self.odds_index < len(odds):
            row = odds[self.odds_index]
            if row["_available_at"] > as_of:
                break
            self.odds_index += 1
            if int(row["game_id"]) in self.games:
                self.upcoming_odds.append(row)
                grew = True
            else:
                self.pending_odds.append(row)
        return grew

    def _flush_pending(self) -> None:
        kept_stats: list[Mapping[str, Any]] = []
        for row in self.pending_stats:
            if int(row["game_id"]) in self.games:
                self._add_box(row)
            else:
                kept_stats.append(row)
        self.pending_stats = kept_stats
        kept_odds: list[Mapping[str, Any]] = []
        for row in self.pending_odds:
            if int(row["game_id"]) in self.games:
                self.upcoming_odds.append(row)
            else:
                kept_odds.append(row)
        self.pending_odds = kept_odds

    def _add_game(self, row: Mapping[str, Any]) -> None:
        game = _Game(
            int(row["game_id"]),
            str(row["season"]),
            _utc(row["tip_utc"]),
            row["game_date_et"],
            int(row["home_team_id"]),
            int(row["away_team_id"]),
        )
        self.games[game.game_id] = game
        self.games_by_team.setdefault(game.home_team_id, []).append(game)
        self.games_by_team.setdefault(game.away_team_id, []).append(game)

    def _add_box(self, row: Mapping[str, Any]) -> None:
        box = _Box(row)
        self.boxes_by_player.setdefault(box.player_id, []).append(box)
        bucket = self.boxes_by_game.setdefault(box.game_id, [])
        bucket.append(box)
        bucket.sort(key=lambda item: item.player_id)


class _Archive:
    """All feature source rows, filtered in memory for each cutoff."""

    def __init__(
        self,
        games: list[Mapping[str, Any]],
        stats: list[Mapping[str, Any]],
        players: list[Mapping[str, Any]],
        odds: list[Mapping[str, Any]],
        reports: list[Mapping[str, Any]],
        injury_rows: dict[int, list[Mapping[str, Any]]],
    ) -> None:
        self.games = games
        self.stats = stats
        self.players = players
        self.odds = odds
        self.reports = reports
        self.injury_rows = injury_rows

    @classmethod
    def load(cls, conn: Any) -> _Archive:
        games = [
            _with_utc(row, "available_at", "tip_utc")
            for row in conn.execute(_ALL_GAMES_SQL).fetchall()
        ]
        stats = [_with_utc(row, "available_at") for row in conn.execute(_ALL_STATS_SQL).fetchall()]
        players = list(conn.execute(_PLAYERS_SQL).fetchall())
        odds = [
            _with_utc(row, "available_at", "game_tip_utc")
            for row in conn.execute(_ALL_ODDS_SQL).fetchall()
        ]
        reports = [
            _with_utc(row, "published_at_et") for row in conn.execute(_ALL_REPORTS_SQL).fetchall()
        ]
        injury_rows: dict[int, list[Mapping[str, Any]]] = {}
        for row in conn.execute(_ALL_INJURY_ROWS_SQL).fetchall():
            injury_rows.setdefault(int(row["report_id"]), []).append(row)
        games.sort(key=lambda row: row["_available_at"])
        stats.sort(key=lambda row: row["_available_at"])
        odds.sort(key=lambda row: row["_available_at"])
        reports.sort(key=lambda row: (row["_published_at_et"], int(row["report_id"])))
        return cls(games, stats, players, odds, reports, injury_rows)

    def history_at(
        self,
        as_of: datetime,
        snapshot_point: str | None,
        markets: Sequence[str],
    ) -> _History:
        game_rows = [row for row in self.games if row["_available_at"] <= as_of]
        visible_games = {int(row["game_id"]) for row in game_rows}
        stat_rows = [
            row
            for row in self.stats
            if row["_available_at"] <= as_of and int(row["game_id"]) in visible_games
        ]
        market_set = set(markets)
        odds_rows = [
            row
            for row in self.odds
            if row["_available_at"] <= as_of
            and int(row["game_id"]) in visible_games
            and row["_game_tip_utc"] > as_of
            and str(row["market"]) in market_set
            and (snapshot_point is None or str(row["snapshot_point"]) == snapshot_point)
        ]
        report = _report_as_of(self.reports, as_of)
        injury_status = None if report is None else str(report["parse_status"])
        injury_rows: list[Mapping[str, Any]] = []
        if injury_status == "ok":
            injury_rows = list(self.injury_rows.get(int(report["report_id"]), ()))
        return _history_from_rows(
            as_of,
            game_rows,
            stat_rows,
            self.players,
            odds_rows,
            injury_status,
            injury_rows,
        )


def _report_as_of(
    reports: Sequence[Mapping[str, Any]], as_of: datetime
) -> Mapping[str, Any] | None:
    until = latest_public(as_of)
    eligible = [
        row for row in reports if row.get("_published_at_et", _utc(row["published_at_et"])) <= until
    ]
    if not eligible:
        return None
    return max(
        eligible,
        key=lambda row: (
            row.get("_published_at_et", _utc(row["published_at_et"])),
            int(row["report_id"]),
        ),
    )


def _with_utc(row: Mapping[str, Any], *fields: str) -> dict[str, Any]:
    copied = dict(row)
    for field in fields:
        copied[f"_{field}"] = _utc(row[field])
    return copied


def _latest_quotes(odds_rows: Sequence[Mapping[str, Any]]) -> list[_Quote]:
    grouped: dict[tuple[int, int, str, str], list[Mapping[str, Any]]] = {}
    for row in odds_rows:
        key = (
            int(row["game_id"]),
            int(row["player_id"]),
            str(row["market"]),
            str(row["snapshot_point"]),
        )
        grouped.setdefault(key, []).append(row)
    return [_Quote(max(group, key=_quote_sort_key)) for group in grouped.values()]


def _history_from_rows(
    as_of: datetime,
    game_rows: Sequence[Mapping[str, Any]],
    stat_rows: Sequence[Mapping[str, Any]],
    player_rows: Sequence[Mapping[str, Any]],
    odds_rows: Sequence[Mapping[str, Any]],
    injury_status: str | None,
    injury_rows: Sequence[Mapping[str, Any]],
) -> _History:
    games = {
        int(row["game_id"]): _Game(
            int(row["game_id"]),
            str(row["season"]),
            _utc(row["tip_utc"]),
            row["game_date_et"],
            int(row["home_team_id"]),
            int(row["away_team_id"]),
        )
        for row in game_rows
    }
    boxes_by_player: dict[int, list[_Box]] = {}
    boxes_by_game: dict[int, list[_Box]] = {}
    for raw in stat_rows:
        box = _Box(raw)
        boxes_by_player.setdefault(box.player_id, []).append(box)
        boxes_by_game.setdefault(box.game_id, []).append(box)
    for boxes in boxes_by_game.values():
        boxes.sort(key=lambda box: box.player_id)
    player_team = {
        int(row["player_id"]): (None if row["team_id"] is None else int(row["team_id"]))
        for row in player_rows
    }
    grouped: dict[tuple[int, int, str], list[Mapping[str, Any]]] = {}
    for row in odds_rows:
        key = (int(row["game_id"]), int(row["player_id"]), str(row["market"]))
        grouped.setdefault(key, []).append(row)
    quotes = [_Quote(max(group, key=_quote_sort_key)) for group in grouped.values()]
    return _History(
        as_of,
        games,
        boxes_by_player,
        boxes_by_game,
        player_team,
        quotes,
        injury_status,
        list(injury_rows),
    )
