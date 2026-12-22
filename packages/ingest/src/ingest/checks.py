"""Checks that run before a schedule document is published.

A failed check raises ``DataQualityError``. Callers must not publish when
that happens. Quarantine rows are counted and reported. They do not by
themselves fail the check, because a same-day collision is stored there
instead of replacing the active row.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from psycopg.rows import dict_row

from ingest.schedule import game_date_et_from_tip, parse_tip

_STAT_COLUMNS = ('"min"', "pts", "reb", "ast", "fg3m", "stl", "blk")


@dataclass(frozen=True)
class CheckReport:
    """The result of one pre-publish check."""

    ok: bool
    duplicate_player_dates: int
    quarantine_count: int
    non_finite_stats: int
    violations: tuple[str, ...]

    def summary(self) -> str:
        """One line describing the check, including the quarantine count."""
        details = "; ".join(self.violations)
        base = (
            "data check failed: "
            f"{self.duplicate_player_dates} duplicate player dates, "
            f"{self.non_finite_stats} non-finite stats, "
            f"{self.quarantine_count} quarantined rows"
        )
        if self.ok:
            return f"data check passed: {self.quarantine_count} quarantined rows"
        if details:
            return f"{base}; {details}"
        return base


class DataQualityError(Exception):
    """Raised when a check fails. Schedule publish must not run."""

    def __init__(self, report: CheckReport) -> None:
        self.report = report
        super().__init__(report.summary())


def run_checks(
    conn: Any,
    payload: dict[str, Any],
    problems: Sequence[str] | None = None,
) -> CheckReport:
    """Check the payload and the live tables.

    Active ``player_game_stats`` must have no duplicate
    ``(player_id, game_date_et)``. Stored numbers must be finite. Every
    published game needs ``tip_utc``, an Eastern date that matches that tip,
    and a stage other than preseason or the NBA Cup championship.
    """
    violations = [str(item) for item in (problems or [])]
    violations.extend(payload_violations(payload))
    violations.extend(database_violations(conn))
    duplicates = _duplicate_player_dates(conn)
    non_finite = _non_finite_stats(conn)
    quarantine = _quarantine_count(conn)
    ok = not violations and duplicates == 0 and non_finite == 0
    return CheckReport(
        ok=ok,
        duplicate_player_dates=duplicates,
        quarantine_count=quarantine,
        non_finite_stats=non_finite,
        violations=tuple(violations),
    )


def publish_schedule(publisher: Any, payload: dict[str, Any], report: CheckReport) -> None:
    """Publish ``payload`` when ``report.ok`` is true.

    A failed report raises ``DataQualityError`` before ``publisher.publish``.
    """
    if not report.ok:
        raise DataQualityError(report)
    publisher.publish(payload)


def payload_violations(payload: dict[str, Any]) -> list[str]:
    """Return schedule-document problems."""
    games = payload.get("games")
    if not isinstance(games, list):
        return ["schedule payload is missing games"]
    violations: list[str] = []
    for game in games:
        if not isinstance(game, dict):
            violations.append("schedule game is not an object")
            continue
        game_id = game.get("game_id")
        stage = str(game.get("stage") or "")
        if _blocked_stage(stage):
            violations.append(f"game {game_id} stage {stage} is not a counting game")
        season_type = str(game.get("season_type") or "")
        if season_type.strip().casefold() in {"preseason", "championship"}:
            violations.append(f"game {game_id} season_type is excluded")
        tip_raw = game.get("tip_utc")
        if not isinstance(tip_raw, str) or not tip_raw.strip():
            violations.append(f"game {game_id} is missing tip_utc")
            continue
        try:
            tip = parse_tip(tip_raw)
        except ValueError:
            violations.append(f"game {game_id} has an invalid tip_utc")
            continue
        expected = game_date_et_from_tip(tip).isoformat()
        if game.get("game_date_et") != expected:
            violations.append(
                f"game {game_id} game_date_et does not match tip_utc in America/New_York"
            )
    return violations


def database_violations(conn: Any) -> list[str]:
    """Return games whose tip or season type breaks the publish rules."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT game_id, season_type
            FROM games
            WHERE tip_utc IS NULL
               OR game_date_et IS DISTINCT FROM
                    CAST((tip_utc AT TIME ZONE 'America/New_York') AS date)
               OR lower(season_type) IN ('preseason', 'championship')
            ORDER BY game_id
            """
        )
        rows = cur.fetchall()
    violations: list[str] = []
    for row in rows:
        violations.append(
            f"game {row['game_id']} season_type {row['season_type']} breaks a tip or season rule"
        )
    return violations


def _blocked_stage(stage: str) -> bool:
    folded = stage.strip().casefold()
    if folded in {"preseason", "championship"}:
        return True
    return folded.endswith(" championship")


def _duplicate_player_dates(conn: Any) -> int:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT player_id, game_date_et
            FROM player_game_stats
            GROUP BY player_id, game_date_et
            HAVING count(*) > 1
            """
        )
        return len(cur.fetchall())


def _non_finite_stats(conn: Any) -> int:
    clauses = [
        (
            f"{column} = 'NaN'::numeric"
            f" OR {column} >= 'Infinity'::numeric"
            f" OR {column} <= '-Infinity'::numeric"
        )
        for column in _STAT_COLUMNS
    ]
    sql = f"SELECT count(*) AS n FROM player_game_stats WHERE {' OR '.join(clauses)}"
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql)
        return int(cur.fetchone()["n"])


def _quarantine_count(conn: Any) -> int:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT count(*) AS n FROM stats_quarantine")
        return int(cur.fetchone()["n"])
