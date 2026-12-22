"""Copy S3 claim status into ``snapshot_runs`` from the Fargate task.

This module imports the Postgres driver. The Lambda handler does not import
this module. ``snapshot_runs.status`` stores the claim word
(``claimed``, ``running``, ``completed``, ``failed``, ``missed``) in addition
to the original ``done`` and ``superseded`` values.

When a claim's ``tip_utc`` differs from rows already stored for that
``game_id``, those older ``snapshot_runs`` and ``prediction_snapshots`` rows
are marked ``superseded``. Rows for other games are left alone.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import psycopg

from dispatcher.points import target_at

COPYABLE_STATUSES = frozenset({"claimed", "running", "completed", "failed", "missed"})

_SUPERSEDE_RUNS = """
UPDATE snapshot_runs
SET status = 'superseded'
WHERE game_id = %(game_id)s
  AND tip_utc <> %(tip_utc)s
  AND status <> 'superseded'
"""

_SUPERSEDE_PREDICTIONS = """
UPDATE prediction_snapshots
SET status = 'superseded'
WHERE game_id = %(game_id)s
  AND tip_utc <> %(tip_utc)s
  AND status <> 'superseded'
"""

_UPSERT_RUN = """
INSERT INTO snapshot_runs (
    game_id, snapshot_point, tip_utc, target_at, started_at, published_at, status, json_key
) VALUES (
    %(game_id)s, %(snapshot_point)s, %(tip_utc)s, %(target_at)s,
    %(started_at)s, %(published_at)s, %(status)s, %(json_key)s
)
ON CONFLICT (game_id, snapshot_point, tip_utc) DO UPDATE SET
    target_at = EXCLUDED.target_at,
    started_at = EXCLUDED.started_at,
    published_at = EXCLUDED.published_at,
    status = EXCLUDED.status,
    json_key = EXCLUDED.json_key
"""


@dataclass(frozen=True)
class ClaimSync:
    """One claim to copy. ``status`` is the S3 claim status, not ``done``."""

    game_id: int
    snapshot_point: str
    tip_utc: datetime
    status: str
    claimed_at: datetime
    claim_key: str


def sync_claims(conn: psycopg.Connection, claims: Sequence[ClaimSync]) -> None:
    """Upsert each current-tip claim and supersede rows stored under an older tip.

    Calling this twice with the same claims leaves one row per primary key.
    A ``missed`` claim stores null ``started_at`` and ``published_at``.
    ``completed`` stores ``published_at`` equal to ``claimed_at``. The other
    copyable statuses store ``started_at`` equal to ``claimed_at``.
    When one game has more than one tip in the batch, the tip with the latest
    ``claimed_at`` wins. An equal ``claimed_at`` keeps the later ``tip_utc``.
    Input order does not choose the winner.
    """
    for claim in claims:
        _check(claim)
    current_tip = _winning_tips(claims)
    for game_id, tip in current_tip.items():
        params = {"game_id": game_id, "tip_utc": tip}
        conn.execute(_SUPERSEDE_RUNS, params)
        conn.execute(_SUPERSEDE_PREDICTIONS, params)
    for claim in claims:
        if claim.tip_utc != current_tip[claim.game_id]:
            continue
        missed = claim.status == "missed"
        conn.execute(
            _UPSERT_RUN,
            {
                "game_id": claim.game_id,
                "snapshot_point": claim.snapshot_point,
                "tip_utc": claim.tip_utc,
                "target_at": target_at(claim.snapshot_point, claim.tip_utc),
                "started_at": None if missed else claim.claimed_at,
                "published_at": claim.claimed_at if claim.status == "completed" else None,
                "status": claim.status,
                "json_key": claim.claim_key,
            },
        )


def _winning_tips(claims: Sequence[ClaimSync]) -> dict[int, datetime]:
    """Pick one tip per game: latest claimed_at, then latest tip_utc."""
    winners: dict[int, tuple[datetime, datetime]] = {}
    for claim in claims:
        rank = (claim.claimed_at, claim.tip_utc)
        current = winners.get(claim.game_id)
        if current is None or rank > current:
            winners[claim.game_id] = rank
    return {game_id: tip for game_id, (_claimed_at, tip) in winners.items()}


def _check(claim: ClaimSync) -> None:
    if claim.status not in COPYABLE_STATUSES:
        raise ValueError(f"unsupported claim status {claim.status}")
    if claim.tip_utc.tzinfo is None or claim.claimed_at.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
