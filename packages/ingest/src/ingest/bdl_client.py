"""HTTP client for the BallDontLie NBA API.

The key is read from ``BDL_API_KEY`` or ``BALLDONTLIE_API_KEY``. When
``BDL_API_KEY_SECRET`` names a Secrets Manager secret or ARN, the key is
loaded from that secret. The production name is ``sports-lab/bdl-api-key``.
The key travels in the ``Authorization`` header and is removed from query
strings and error text.
"""

from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from typing import Any

import httpx

BDL_SECRET_NAME = "sports-lab/bdl-api-key"
BASE_URL = "https://api.balldontlie.io"
_ENV_KEYS = ("BDL_API_KEY", "BALLDONTLIE_API_KEY")
_SECRET_ID_ENV = "BDL_API_KEY_SECRET"
_SECRET_FIELDS = ("BDL_API_KEY", "BALLDONTLIE_API_KEY", "api_key", "apiKey", "key")
_KEY_PARAM = re.compile(r"(?i)(api[_-]?key=)[^&\s\"']+")
_AUTH_HEADER = re.compile(r"(?i)(authorization:\s*)\S+")


def mask_secrets(text: str, key: str | None) -> str:
    """Replace a key and any api-key query parameter with ``***``."""
    text = _KEY_PARAM.sub(r"\1***", text)
    text = _AUTH_HEADER.sub(r"\1***", text)
    if key:
        text = text.replace(key, "***")
    return text


def _is_key_param(name: str) -> bool:
    normalized = name.lower().replace("-", "").replace("_", "")
    return normalized in {"apikey", "xapikey", "authorization"}


class BdlError(Exception):
    """Base error for the BallDontLie client."""


class MissingApiKey(BdlError):
    """No env key is set and the configured secret could not be read."""


class BdlApiError(BdlError):
    """An HTTP response that should not be retried, or a broken page."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class BdlAuthError(BdlApiError):
    """401 or 403. The request is not retried."""


class BdlRetryExhausted(BdlError):
    """429, 5xx, or a transport error persisted through every retry."""


def resolve_api_key(env: Mapping[str, str], *, secrets_client: Any | None = None) -> str:
    """Return the API key from the environment or Secrets Manager.

    Environment variables win. Secrets Manager is used only when
    ``BDL_API_KEY_SECRET`` is set to a secret name or ARN.
    """
    for name in _ENV_KEYS:
        value = env.get(name, "").strip()
        if value:
            return value
    secret_id = env.get(_SECRET_ID_ENV, "").strip()
    if not secret_id:
        raise MissingApiKey("BDL API key is not configured")
    client = secrets_client if secrets_client is not None else _secrets_client()
    try:
        response = client.get_secret_value(SecretId=secret_id)
    except Exception:
        raise MissingApiKey("could not read the configured API key secret") from None
    raw = response.get("SecretString") if isinstance(response, dict) else None
    if not isinstance(raw, str) or not raw.strip():
        raise MissingApiKey("configured API key secret is empty")
    return _parse_secret(raw)


def _secrets_client() -> Any:
    import boto3

    return boto3.client("secretsmanager")


def _parse_secret(raw: str) -> str:
    text = raw.strip()
    if not text.startswith("{"):
        return text
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        raise MissingApiKey("configured API key secret could not be read") from None
    if isinstance(data, dict):
        for field in _SECRET_FIELDS:
            value = data.get(field)
            if isinstance(value, str) and value.strip():
                return value.strip()
    raise MissingApiKey("configured API key secret has no key field")


class Response:
    """A successful JSON body."""

    def __init__(self, body: Any, status: int) -> None:
        self.json = body
        self.status = status


class BdlClient:
    """Synchronous client with retries and page tokens."""

    def __init__(
        self,
        api_key: str,
        *,
        transport: httpx.BaseTransport | None = None,
        base_url: str = BASE_URL,
        max_retries: int = 4,
        backoff_base: float = 2.0,
        backoff_cap: float = 60.0,
        timeout: float = 30.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._key = api_key
        self._http = httpx.Client(
            base_url=base_url,
            transport=transport,
            timeout=timeout,
            headers={"Authorization": api_key},
        )
        self._max_retries = max_retries
        self._backoff_base = backoff_base
        self._backoff_cap = backoff_cap
        self._sleep = sleep
        self._clock = clock

    def close(self) -> None:
        self._http.close()

    def _mask(self, text: str) -> str:
        return mask_secrets(text, self._key)

    def _backoff(self, attempt: int, retry_after: str | None) -> float:
        """Honor a finite, non-negative Retry-After. Otherwise use exponential backoff."""
        if retry_after:
            try:
                parsed = float(retry_after)
            except ValueError:
                parsed = None
            if parsed is not None and math.isfinite(parsed) and parsed >= 0:
                return min(parsed, self._backoff_cap)
        return min(self._backoff_base * 2**attempt, self._backoff_cap)

    def get(self, path: str, params: Mapping[str, Any]) -> Response:
        """GET one path. Query parameters named like an API key are dropped."""
        query = _clean_params(params)
        last_problem = "no attempt made"
        for attempt in range(self._max_retries + 1):
            retry_after = None
            try:
                resp = self._http.get(path, params=query)
            except httpx.TransportError:
                last_problem = "network error"
            else:
                if resp.status_code == 429 or resp.status_code >= 500:
                    last_problem = f"HTTP {resp.status_code}"
                    retry_after = resp.headers.get("retry-after")
                elif resp.status_code >= 400:
                    message = self._message(resp)
                    if resp.status_code in (401, 403):
                        raise BdlAuthError(resp.status_code, message)
                    raise BdlApiError(resp.status_code, message)
                else:
                    try:
                        body = resp.json()
                    except ValueError:
                        raise BdlApiError(resp.status_code, "response was not valid JSON") from None
                    return Response(body, resp.status_code)
            if attempt < self._max_retries:
                self._sleep(self._backoff(attempt, retry_after))
        raise BdlRetryExhausted(
            f"gave up after {self._max_retries} retries on {path} ({last_problem})"
        )

    def paginate(self, path: str, params: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Follow ``meta.next_cursor`` until the token is absent.

        A repeated token raises ``BdlApiError`` instead of requesting forever.
        """
        rows: list[dict[str, Any]] = []
        token: int | None = None
        seen: set[int] = set()
        while True:
            query = dict(params)
            if token is not None:
                query["cursor"] = str(token)
            body = self.get(path, query).json
            if not isinstance(body, dict):
                raise BdlApiError(0, "response was not a JSON object")
            data = body.get("data", [])
            if not isinstance(data, list):
                raise BdlApiError(0, "response data was not a list")
            rows.extend(item for item in data if isinstance(item, dict))
            meta = body.get("meta") or {}
            if not isinstance(meta, dict) or "next_cursor" not in meta:
                return rows
            nxt = meta.get("next_cursor")
            if nxt is None:
                return rows
            if type(nxt) is not int or nxt in seen:
                raise BdlApiError(0, "pagination token did not advance")
            seen.add(nxt)
            token = nxt

    def games(self, dates: Sequence[date], season_type: str) -> list[dict[str, Any]]:
        """Return games for ``dates`` and one season type from ``/v1/games``."""
        return self.paginate(
            "/v1/games",
            {
                "dates[]": [item.isoformat() for item in dates],
                "season_type": season_type,
                "per_page": "100",
            },
        )

    def stats(self, dates: Sequence[date], season_type: str | None = None) -> list[dict[str, Any]]:
        """Return full-game player stats from ``/v1/stats``."""
        params: dict[str, Any] = {
            "dates[]": [item.isoformat() for item in dates],
            "per_page": "100",
            "period": "0",
        }
        if season_type:
            params["season_type"] = season_type
        return self.paginate("/v1/stats", params)

    def box_scores(self, on: date, season_type: str | None = None) -> list[dict[str, Any]]:
        """Return box scores for one date from ``/v1/box_scores``."""
        params: dict[str, Any] = {"date": on.isoformat()}
        if season_type:
            params["season_type"] = season_type
        return self.paginate("/v1/box_scores", params)

    def lineups(self, game_ids: Sequence[int]) -> list[dict[str, Any]]:
        """Return lineup rows for ``game_ids`` from ``/v1/lineups``."""
        if not game_ids:
            return []
        return self.paginate(
            "/v1/lineups",
            {
                "game_ids": [str(game_id) for game_id in game_ids],
                "per_page": "100",
            },
        )

    def player_props(self, game_id: int) -> list[dict[str, Any]]:
        """Return live player props for one game from ``/v2/odds/player_props``.

        The documented response is a single page. ``meta.next_cursor`` is not
        followed. ``data: null`` is an unpublished board and returns no rows.
        """
        body = self.get("/v2/odds/player_props", {"game_id": game_id}).json
        if not isinstance(body, dict):
            raise BdlApiError(0, "response was not a JSON object")
        data = body.get("data", [])
        if data is None:
            return []
        if not isinstance(data, list):
            raise BdlApiError(0, "response data was not a list")
        return [item for item in data if isinstance(item, dict)]

    def season_games(self, season: int, season_type: str) -> list[dict[str, Any]]:
        """Return one season and season type from ``/v1/games``.

        ``season`` is the start year, so 2020 is the 2020-21 season. Pages
        follow ``meta.next_cursor``.
        """
        return self.paginate(
            "/v1/games",
            {
                "seasons[]": [str(season)],
                "season_type": season_type,
                "per_page": "100",
            },
        )

    def season_stats(self, season: int, season_type: str) -> list[dict[str, Any]]:
        """Return full-game player stats for one season from ``/v1/stats``.

        ``period=0`` keeps the full game. Pages follow ``meta.next_cursor``.
        """
        return self.paginate(
            "/v1/stats",
            {
                "seasons[]": [str(season)],
                "season_type": season_type,
                "per_page": "100",
                "period": "0",
            },
        )

    def opening_player_props(self, game_id: int) -> tuple[list[dict[str, Any]], bool]:
        """Return ``(rows, unavailable)`` from ``/nba/v2/odds/player_props/opening``.

        The documented response is one page. ``meta.next_cursor`` is not
        followed. HTTP 404, HTTP 422, and ``data: null`` mean this game has
        no stored opening history. An empty list with ``unavailable`` false
        means the request succeeded and posted no lines.
        """
        try:
            body = self.get("/nba/v2/odds/player_props/opening", {"game_id": game_id}).json
        except BdlApiError as exc:
            if exc.status in (404, 422):
                return [], True
            raise
        if not isinstance(body, dict):
            raise BdlApiError(0, "response was not a JSON object")
        data = body.get("data", [])
        if data is None:
            return [], True
        if not isinstance(data, list):
            raise BdlApiError(0, "response data was not a list")
        return [item for item in data if isinstance(item, dict)], False

    def _message(self, resp: httpx.Response) -> str:
        try:
            data = resp.json()
        except ValueError:
            text = resp.text[:200]
        else:
            if isinstance(data, dict) and "message" in data:
                text = str(data["message"])[:200]
            else:
                text = str(data)[:200]
        return self._mask(text)


def _clean_params(params: Mapping[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, value in params.items():
        if _is_key_param(key) or value is None:
            continue
        if isinstance(value, list):
            cleaned[key] = [str(item) for item in value]
        else:
            cleaned[key] = str(value)
    return cleaned
