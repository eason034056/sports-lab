"""Thin, polite HTTP client for The Odds API."""

from __future__ import annotations

import inspect
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

BASE_URL = "https://api.the-odds-api.com"
_KEY_PARAM = re.compile(r"(?i)(api[_-]?key=)[^&\s\"']+")


def _is_key_param(name: str) -> bool:
    """True for apiKey and x-api-key query names, with any mix of - and _."""
    normalized = name.lower().replace("-", "").replace("_", "")
    return normalized in {"apikey", "xapikey"}


def _without_key_params(params: dict[str, str]) -> dict[str, str]:
    """Drop caller-supplied key query params. The key travels in the header only."""
    return {key: value for key, value in params.items() if not _is_key_param(key)}


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status


class AuthError(ApiError):
    """401/403: bad key or out of credits. Never retried."""


class RetryExhausted(Exception):
    """429/5xx/network errors persisted through every allowed retry."""


def _callback_takes_cost(callback: Callable[..., None]) -> bool:
    """True when the error callback can accept the call estimate after the headers."""
    try:
        signature = inspect.signature(callback)
    except (TypeError, ValueError):
        return False
    positional = [
        param
        for param in signature.parameters.values()
        if param.kind in (param.POSITIONAL_ONLY, param.POSITIONAL_OR_KEYWORD)
    ]
    return len(positional) >= 2


def mask_secrets(text: str, key: str | None) -> str:
    text = _KEY_PARAM.sub(r"\1***", text)
    if key:
        text = text.replace(key, "***")
    return text


@dataclass(frozen=True)
class Response:
    json: Any
    headers: dict[str, str]
    status: int


class OddsClient:
    def __init__(
        self,
        api_key: str,
        *,
        transport: httpx.BaseTransport | None = None,
        base_url: str = BASE_URL,
        min_interval: float = 1.0,
        max_retries: int = 4,
        backoff_base: float = 2.0,
        backoff_cap: float = 60.0,
        timeout: float = 30.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        on_error_response: Callable[..., None] | None = None,
        before_attempt: Callable[[int], None] | None = None,
    ):
        self._key = api_key
        self._http = httpx.Client(
            base_url=base_url,
            transport=transport,
            timeout=timeout,
            headers={"x-api-key": api_key, "accept-encoding": "gzip"},
        )
        self._min_interval = min_interval
        self._max_retries = max_retries
        self._backoff_base = backoff_base
        self._backoff_cap = backoff_cap
        self._sleep = sleep
        self._clock = clock
        self._last: float | None = None
        # Called with the quota headers of every failed attempt, retried or fatal,
        # including timeouts. The API may bill a call the client never gets a result for.
        # A second argument, when the callback accepts one, is the call's credit estimate.
        self._on_error_response = on_error_response
        # Called with that estimate before each retry, so a billed 429/5xx cannot continue
        # after the cap is already spent.
        self._before_attempt = before_attempt

    def close(self) -> None:
        self._http.close()

    def _throttle(self) -> None:
        if self._last is not None:
            wait = self._min_interval - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)

    def _backoff(self, attempt: int, retry_after: str | None) -> float:
        if retry_after:
            try:
                return min(float(retry_after), self._backoff_cap)
            except ValueError:
                pass
        return min(self._backoff_base * 2**attempt, self._backoff_cap)

    def _mask(self, text: str) -> str:
        return mask_secrets(text, self._key)

    def _note_error(self, headers: dict[str, str], cost: int) -> None:
        """Hand a failed attempt to the guard. Pass `cost` when the callback can book it."""
        callback = self._on_error_response
        if callback is None:
            return
        if _callback_takes_cost(callback):
            callback(headers, cost)
        else:
            callback(headers)

    def get(self, path: str, params: dict[str, str], *, cost: int = 0) -> Response:
        params = _without_key_params(params)
        last_problem = "no attempt made"
        for attempt in range(self._max_retries + 1):
            self._throttle()
            retry_after = None
            try:
                resp = self._http.get(path, params=params)
            except httpx.TransportError as exc:
                last_problem = self._mask(f"network error: {type(exc).__name__}")
                # No response headers: the guard falls back to the call estimate.
                self._note_error({}, cost)
            else:
                self._last = self._clock()
                if resp.status_code >= 400:
                    self._note_error({k.lower(): v for k, v in resp.headers.items()}, cost)
                if resp.status_code == 429 or resp.status_code >= 500:
                    last_problem = f"HTTP {resp.status_code}"
                    retry_after = resp.headers.get("retry-after")
                elif resp.status_code >= 400:
                    message = self._mask(self._message(resp))
                    if resp.status_code in (401, 403):
                        raise AuthError(resp.status_code, message)
                    raise ApiError(resp.status_code, message)
                else:
                    try:
                        body = resp.json()
                    except ValueError as exc:
                        raise ApiError(resp.status_code, "response was not valid JSON") from exc
                    headers = {k.lower(): v for k, v in resp.headers.items()}
                    return Response(body, headers, resp.status_code)
            if attempt < self._max_retries:
                if self._before_attempt is not None:
                    self._before_attempt(cost)
                self._sleep(self._backoff(attempt, retry_after))
        raise RetryExhausted(
            f"gave up after {self._max_retries} retries on {path} ({last_problem})"
        )

    @staticmethod
    def _message(resp: httpx.Response) -> str:
        try:
            data = resp.json()
        except ValueError:
            return resp.text[:200]
        if isinstance(data, dict) and "message" in data:
            return str(data["message"])[:200]
        return str(data)[:200]
