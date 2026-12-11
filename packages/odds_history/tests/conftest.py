"""Shared test helpers: a synthetic stand-in for The Odds API v4 historical endpoints.

Everything here is hand-built from the documented response shape. No recorded
responses, no network (httpx.MockTransport only).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import httpx
import pytest

KEY = "TESTKEY-abc123-synthetic"
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


class FakeOdds:
    """Synthetic historical API. Records every call; mimics the quota headers."""

    def __init__(self, games, remaining: int = 1_000_000):
        self.games = list(games)  # [(event_id, commence datetime)]
        self.remaining = remaining
        self.used = 0
        self.calls: list[tuple[str, dict]] = []
        self.fail_next: list[int] = []  # status codes served before normal handling
        self.bill_failures = 0  # credits the account is charged for each served failure
        self.failure_headers = False  # whether failure responses carry the quota headers
        self.missing_events: set[str] = set()  # odds for these events answer 404
        self.ignore_event_filter = False  # events endpoint leaks games outside the window
        self.quota_calls: list[str] = []  # free /v4/sports calls, kept out of `calls`
        self.market_filter = lambda event_id, requested, tip, markets: markets
        self.transport = httpx.MockTransport(self._handle)

    @property
    def event_calls(self):
        return [c for c in self.calls if c[0].endswith("/events")]

    @property
    def odds_calls(self):
        return [c for c in self.calls if c[0].endswith("/odds")]

    def _headers(self, last: int) -> dict:
        self.used += last
        self.remaining -= last
        return {
            "x-requests-used": str(self.used),
            "x-requests-remaining": str(self.remaining),
            "x-requests-last": str(last),
        }

    def _handle(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        authorised = request.headers.get("x-api-key") == KEY
        if request.url.path == "/v4/sports":
            if not authorised:
                return httpx.Response(401, json={"message": "Invalid key"})
            self.quota_calls.append(request.url.path)
            return httpx.Response(200, json=[], headers=self._headers(0))
        self.calls.append((request.url.path, params))
        if not authorised:
            return httpx.Response(401, json={"message": "Invalid key"})
        if self.fail_next:
            billed = self._headers(self.bill_failures)
            headers = billed if self.failure_headers else {}
            return httpx.Response(self.fail_next.pop(0), json={"message": "boom"}, headers=headers)
        date = parse(params["date"])
        snap = date - timedelta(seconds=160)
        envelope = {
            "timestamp": iso(snap),
            "previous_timestamp": iso(snap - timedelta(minutes=5)),
            "next_timestamp": iso(snap + timedelta(minutes=5)),
        }
        if request.url.path.endswith("/events"):
            lo = parse(params["commenceTimeFrom"])
            hi = parse(params["commenceTimeTo"])
            data = [
                self._event(eid, tip)
                for eid, tip in self.games
                if self.ignore_event_filter or lo <= tip <= hi
            ]
            return httpx.Response(
                200, json={**envelope, "data": data}, headers=self._headers(1 if data else 0)
            )
        match = re.search(r"/events/([^/]+)/odds$", request.url.path)
        event_id = match.group(1)
        if event_id in self.missing_events:
            return httpx.Response(404, json={"message": "Event not found"})
        tip = dict(self.games)[event_id]
        asked = params["markets"].split(",")
        got = list(self.market_filter(event_id, date, tip, asked))
        if not got:
            data = {**self._event(event_id, tip), "bookmakers": []}
            return httpx.Response(200, json={**envelope, "data": data}, headers=self._headers(0))
        books = [
            {
                "key": book,
                "title": book.title(),
                "last_update": iso(snap),
                "markets": [
                    {
                        "key": m,
                        "last_update": iso(snap),
                        "outcomes": [
                            {
                                "name": "Over",
                                "description": "Player A",
                                "price": -110,
                                "point": 20.5,
                            },
                            {
                                "name": "Under",
                                "description": "Player A",
                                "price": -110,
                                "point": 20.5,
                            },
                        ],
                    }
                    for m in got
                ],
            }
            for book in ("book_a", "book_b")
        ]
        data = {**self._event(event_id, tip), "bookmakers": books}
        return httpx.Response(
            200, json={**envelope, "data": data}, headers=self._headers(10 * len(got))
        )

    @staticmethod
    def _event(event_id: str, tip: datetime) -> dict:
        return {
            "id": event_id,
            "sport_key": "basketball_nba",
            "sport_title": "NBA",
            "commence_time": iso(tip),
            "home_team": "Home Team",
            "away_team": "Away Team",
        }


@pytest.fixture
def games():
    return [
        ("evt0001", datetime(2024, 11, 13, 0, 0, tzinfo=UTC)),
        ("evt0002", datetime(2024, 11, 13, 2, 30, tzinfo=UTC)),
    ]


@pytest.fixture
def fake(games):
    return FakeOdds(games)


@pytest.fixture
def env():
    return {"ODDS_API_KEY": KEY}


@pytest.fixture
def run_cli(tmp_path, fake, env, capsys):
    """Run the CLI against the fake API. Returns (exit_code, stdout, stderr)."""
    from odds_history.cli import main

    def _run(*args, transport=None, environ=None, now=NOW):
        argv = ["download", "--out", str(tmp_path), "--rate-per-sec", "1000", *args]
        code = main(
            argv,
            env=env if environ is None else environ,
            transport=transport or fake.transport,
            sleep=lambda s: None,
            now=now,
        )
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return _run


@pytest.fixture
def window():
    return ["--season", "2024-25", "--start-date", "2024-11-12", "--end-date", "2024-11-13"]


__all__ = ["KEY", "NOW", "FakeOdds", "iso", "parse"]
