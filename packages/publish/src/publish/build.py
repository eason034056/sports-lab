"""Turn active snapshot rows into slate and game snapshot documents."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from db.constants import MARKETS, SNAPSHOT_POINTS
from gamelog.form import json_number
from gamelog.teams import POSITIONS

from publish.form import form_at_line, last_ten_std
from publish.query import (
    load_active_predictions,
    load_books,
    load_form_games,
    load_game_dates,
    load_latest_gate,
    load_prediction_dates,
    load_read_time,
)
from publish.schema import validate_game_point, validate_gate, validate_slate

ET = ZoneInfo("America/New_York")


class NoActivePredictionError(ValueError):
    """There is no active prediction to publish."""


@dataclass(frozen=True)
class Publication:
    """The documents one publish writes, keyed by public path pieces.

    ``read_at`` is the database clock just before the rows were read, so the
    documents hold every change committed by then.
    """

    read_at: datetime
    date_et: str
    slates: dict[str, dict[str, Any]]
    games: dict[tuple[str, str], dict[str, Any]]
    latest: dict[str, Any]
    gate: dict[str, Any] | None


def build_publication(
    conn: Any, *, now: datetime, game_ids: Collection[int] | None = None
) -> Publication:
    """Build the slate and game files from the current active rows.

    ``game_ids`` limits the build to the dates of those games, plus the date on
    the home page. That date can differ from theirs, and it can change with no
    new prediction. By default every date is built.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    read_at = load_read_time(conn)
    published = load_prediction_dates(conn)
    if not published:
        raise NoActivePredictionError("no active prediction rows to publish")
    home = _home_date(now, published)
    wanted = published if game_ids is None else load_game_dates(conn, game_ids) | {home}
    rows = load_active_predictions(conn, wanted)
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_date[_date_et(row)].append(row)
    slates: dict[str, dict[str, Any]] = {}
    games: dict[tuple[str, str], dict[str, Any]] = {}
    for date_et, date_rows in by_date.items():
        slate, game_docs = _build_date(conn, date_et, date_rows, now=now)
        slates[date_et] = slate
        games.update(game_docs)
    latest = slates[home.isoformat()]
    for slate in slates.values():
        validate_slate(slate)
    for document in games.values():
        validate_game_point(document)
    gate = _build_gate(load_latest_gate(conn))
    if gate is not None:
        validate_gate(gate)
    return Publication(
        read_at=read_at,
        date_et=home.isoformat(),
        slates=slates,
        games=games,
        latest=latest,
        gate=gate,
    )


def _build_gate(decisions: dict[tuple[str, str], dict[str, Any]]) -> dict[str, Any] | None:
    """Return the public gate report, or ``None`` until every cell has a decision.

    The site reads an absent file as "unknown". A partial one would label the
    undecided cells as failed.
    """
    keys = [(market, point) for market in MARKETS for point in SNAPSHOT_POINTS]
    if any(key not in decisions for key in keys):
        return None
    rows = [decisions[key] for key in keys]
    return {
        "sample": False,
        "as_of": _iso(max(row["decided_at"] for row in rows).astimezone(UTC)),
        "cells": [
            {
                "market": row["market"],
                "snapshot_point": row["snapshot_point"],
                "passed": bool(row["passed"]),
                "n": int(row["n"]),
                "hit_rate": row["hit_rate"],
            }
            for row in rows
        ],
    }


def _build_date(
    conn: Any,
    date_et: str,
    rows: list[dict[str, Any]],
    *,
    now: datetime,
) -> tuple[dict[str, Any], dict[tuple[str, str], dict[str, Any]]]:
    games_by_id: dict[int, dict[str, Any]] = {}
    for row in rows:
        games_by_id[int(row["game_id"])] = row
    slate_props: list[dict[str, Any]] = []
    game_docs: dict[tuple[str, str], dict[str, Any]] = {}
    form_cache: dict[tuple[int, str], dict[int, list[dict[str, Any]]]] = {}
    for game_id, sample in games_by_id.items():
        for point in SNAPSHOT_POINTS:
            point_rows = [
                row
                for row in rows
                if int(row["game_id"]) == game_id and row["snapshot_point"] == point
            ]
            if not point_rows:
                continue
            as_of = point_rows[0]["as_of"]
            cache_key = (game_id, point)
            if cache_key not in form_cache:
                form_cache[cache_key] = load_form_games(
                    conn,
                    sorted({int(row["player_id"]) for row in point_rows}),
                    tip=sample["tip_utc"],
                    as_of=as_of,
                    season=str(sample["season"]),
                )
            props: list[dict[str, Any]] = []
            form_block: list[dict[str, Any]] = []
            for row in point_rows:
                prop, form_row = _prop_and_form(
                    conn,
                    row,
                    form_cache[cache_key].get(int(row["player_id"]), []),
                    include_books=True,
                    now=now,
                )
                props.append(prop)
                form_block.append(form_row)
                slate_prop = dict(prop)
                slate_prop.pop("books")
                slate_props.append(slate_prop)
            document = {
                "game_id": str(game_id),
                "date_et": date_et,
                "snapshot_point": point,
                "as_of": _iso(as_of),
                "freshness": {"kind": "fresh"},
                "away_abbr": sample["away_abbr"],
                "home_abbr": sample["home_abbr"],
                "away_name": sample["away_name"],
                "home_name": sample["home_name"],
                "tip_et": _tip_et(sample["tip_utc"]),
                "props": props,
                "form": form_block,
            }
            game_docs[(str(game_id), point)] = document
    slate = {
        "date_et": date_et,
        # Newest scheduled snapshot instant among the active rows on this slate.
        "as_of": max(_iso(row["as_of"]) for row in rows),
        "freshness": {"kind": "fresh"},
        "games": [
            {
                "game_id": str(game_id),
                "away_abbr": sample["away_abbr"],
                "home_abbr": sample["home_abbr"],
                "away_name": sample["away_name"],
                "home_name": sample["home_name"],
                "tip_et": _tip_et(sample["tip_utc"]),
            }
            for game_id, sample in games_by_id.items()
        ],
        "props": slate_props,
    }
    return slate, game_docs


def _prop_and_form(
    conn: Any,
    row: dict[str, Any],
    games: list[dict[str, Any]],
    *,
    include_books: bool,
    now: datetime,
) -> tuple[dict[str, Any], dict[str, Any]]:
    line = None if row["line"] is None else float(row["line"])
    edge = None if row["edge"] is None else float(row["edge"])
    as_of = _iso(row["as_of"])
    season = str(row["season"])
    form_row = form_at_line(games, row["market"], line, as_of=as_of, season=season)
    form_row["player"] = row["player"]
    prop = {
        "prop_id": f"{row['game_id']}-{row['player_id']}-{row['market']}-{row['snapshot_point']}",
        "game_id": str(row["game_id"]),
        "snapshot_point": row["snapshot_point"],
        "player": row["player"],
        "team": row["team"] or row["home_abbr"],
        "position": _position(row["position"]),
        "market": row["market"],
        "prediction": json_number(float(row["prediction"])),
        "line": None if line is None else json_number(line),
        "edge": None if edge is None else json_number(edge),
        "l10_hits": form_row["l10_hits"],
        "l10_pushes": form_row["l10_pushes"],
        "l10_n": form_row["l10_n"],
        "std_10": last_ten_std(
            games,
            row["market"],
            prediction=float(row["prediction"]),
            season=season,
        ),
        "as_of": as_of,
    }
    if include_books:
        if line is None:
            prop["books"] = []
        else:
            prop["books"] = load_books(
                conn,
                game_id=int(row["game_id"]),
                player_id=int(row["player_id"]),
                market=row["market"],
                snapshot_point=row["snapshot_point"],
                tip=row["tip_utc"],
                now=now,
            )
    return prop, form_row


def _position(value: object) -> str:
    text = str(value or "G")
    if text in POSITIONS:
        return text
    return "G"


def _date_et(row: dict[str, Any]) -> str:
    value = row["game_date_et"]
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _iso(value: datetime) -> str:
    return value.isoformat()


def _tip_et(tip: datetime) -> str:
    local = tip.astimezone(ET)
    hour = local.strftime("%I").lstrip("0") or "12"
    return f"{hour}:{local.strftime('%M %p')}"


def _home_date(now: datetime, dates: Collection[date]) -> date:
    """Return today in New York, else the next date, else the last one."""
    today = now.astimezone(ET).date()
    upcoming = [value for value in dates if value >= today]
    return min(upcoming) if upcoming else max(dates)
