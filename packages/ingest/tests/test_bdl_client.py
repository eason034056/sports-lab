"""BallDontLie client: header auth, pagination, retries, and secret loading."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from ingest.bdl_client import (
    BDL_SECRET_NAME,
    BdlApiError,
    BdlAuthError,
    BdlClient,
    BdlRetryExhausted,
    MissingApiKey,
    resolve_api_key,
)

KEY = "super-secret-key"


def make(handler, **kwargs):
    sleeps: list[float] = []
    client = BdlClient(
        KEY,
        transport=httpx.MockTransport(handler),
        sleep=sleeps.append,
        clock=kwargs.pop("clock", lambda: 0.0),
        **kwargs,
    )
    return client, sleeps


def test_secret_constant_matches_the_stack():
    assert BDL_SECRET_NAME == "sports-lab/bdl-api-key"


def test_key_is_the_authorization_header_and_never_the_url():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"data": [], "meta": {}})

    client, _ = make(handler)
    client.games([date(2026, 1, 15), date(2026, 1, 16)], "regular")
    request = seen[0]
    assert request.url.path == "/v1/games"
    assert request.headers["authorization"] == KEY
    assert KEY not in str(request.url)
    assert request.url.params.get_list("dates[]") == ["2026-01-15", "2026-01-16"]
    assert request.url.params["season_type"] == "regular"
    assert request.url.params["per_page"] == "100"


def test_query_keys_are_dropped():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"data": [], "meta": {}})

    client, _ = make(handler)
    client.get("/v1/games", {"dates[]": ["2026-01-15"], "api_key": KEY, "apiKey": KEY})
    url = str(seen[0].url)
    assert KEY not in url
    assert "api_key" not in url.lower()
    assert "apikey" not in url.lower()


def test_stats_box_scores_and_lineups_use_v1_paths():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"data": [], "meta": {}})

    client, _ = make(handler)
    client.stats([date(2026, 1, 15)], "regular")
    client.box_scores(date(2026, 1, 15), "playoffs")
    client.lineups([11, 12])
    assert [item.url.path for item in seen] == ["/v1/stats", "/v1/box_scores", "/v1/lineups"]
    assert seen[1].url.params["date"] == "2026-01-15"
    assert seen[1].url.params["season_type"] == "playoffs"
    assert seen[2].url.params.get_list("game_ids") == ["11", "12"]
    assert KEY not in str(seen[2].url)


def test_pagination_follows_next_cursor_until_it_is_absent():
    pages = iter(
        [
            {"data": [{"id": 1}], "meta": {"next_cursor": 9, "per_page": 1}},
            {"data": [{"id": 2}], "meta": {"per_page": 1}},
        ]
    )
    seen = []

    def handler(request):
        seen.append(request.url.params.get("cursor"))
        return httpx.Response(200, json=next(pages))

    client, _ = make(handler)
    assert client.paginate("/v1/games", {"per_page": "1"}) == [{"id": 1}, {"id": 2}]
    assert seen == [None, "9"]


def test_a_repeated_cursor_stops_instead_of_looping():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) > 4:
            raise RuntimeError("pagination did not stop")
        return httpx.Response(200, json={"data": [], "meta": {"next_cursor": 5}})

    client, _ = make(handler)
    with pytest.raises(BdlApiError):
        client.paginate("/v1/games", {})
    assert len(calls) == 2


def test_retries_429_then_succeeds_with_backoff():
    codes = iter([429, 429, 200])

    def handler(request):
        return httpx.Response(next(codes), json={"data": [], "meta": {}})

    client, sleeps = make(handler, backoff_base=2.0)
    assert client.get("/v1/games", {}).json["data"] == []
    assert sleeps == [2.0, 4.0]


def test_retries_5xx_and_honours_retry_after():
    codes = iter([503, 200])

    def handler(request):
        if next(codes) == 503:
            return httpx.Response(503, headers={"Retry-After": "7"})
        return httpx.Response(200, json={"data": []})

    client, sleeps = make(handler)
    client.get("/v1/games", {})
    assert sleeps == [7.0]


def test_retries_are_bounded():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(500, json={"message": f"nope {KEY}"})

    client, _ = make(handler, max_retries=2)
    with pytest.raises(BdlRetryExhausted) as exc:
        client.get("/v1/games", {})
    assert len(calls) == 3
    assert KEY not in str(exc.value)


def test_transport_errors_are_retried_without_the_key():
    state = {"n": 0}

    def handler(request):
        state["n"] += 1
        if state["n"] == 1:
            raise httpx.ConnectError(f"down {KEY}")
        return httpx.Response(200, json={"data": []})

    client, _ = make(handler)
    client.get("/v1/games", {})
    assert state["n"] == 2


@pytest.mark.parametrize("status", [401, 403])
def test_auth_failures_are_fatal_and_hide_the_key(status):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(status, json={"message": f"bad {KEY}"})

    client, _ = make(handler)
    with pytest.raises(BdlAuthError) as exc:
        client.get("/v1/games", {})
    assert len(calls) == 1
    assert exc.value.status == status
    assert KEY not in str(exc.value)


def test_other_4xx_raise_without_retry():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(422, json={"message": "bad"})

    client, _ = make(handler)
    with pytest.raises(BdlApiError) as exc:
        client.get("/v1/games", {})
    assert exc.value.status == 422
    assert len(calls) == 1


class _Secrets:
    def __init__(self, value: str, error: Exception | None = None):
        self.value = value
        self.error = error
        self.calls: list[str] = []

    def get_secret_value(self, SecretId: str):
        self.calls.append(SecretId)
        if self.error is not None:
            raise self.error
        return {"SecretString": self.value}


def test_env_key_wins_and_skips_secrets_manager():
    secrets = _Secrets("other-value")
    env = {"BDL_API_KEY": "from-env", "BDL_API_KEY_SECRET": BDL_SECRET_NAME}
    assert resolve_api_key(env, secrets_client=secrets) == "from-env"
    assert secrets.calls == []


def test_alias_env_is_accepted():
    assert resolve_api_key({"BALLDONTLIE_API_KEY": "alias-value"}) == "alias-value"


def test_secret_name_is_read_when_configured():
    secrets = _Secrets("from-secret")
    key = resolve_api_key({"BDL_API_KEY_SECRET": BDL_SECRET_NAME}, secrets_client=secrets)
    assert key == "from-secret"
    assert secrets.calls == [BDL_SECRET_NAME]


def test_json_secret_uses_the_api_key_field():
    secrets = _Secrets('{"api_key": "json-value"}')
    key = resolve_api_key({"BDL_API_KEY_SECRET": BDL_SECRET_NAME}, secrets_client=secrets)
    assert key == "json-value"


def test_secret_errors_do_not_echo_the_key():
    secrets = _Secrets("", error=RuntimeError(f"denied {KEY}"))
    with pytest.raises(MissingApiKey) as exc:
        resolve_api_key({"BDL_API_KEY_SECRET": BDL_SECRET_NAME}, secrets_client=secrets)
    assert KEY not in str(exc.value)
    assert exc.value.__cause__ is None


def test_missing_configuration_raises():
    with pytest.raises(MissingApiKey) as exc:
        resolve_api_key({})
    assert KEY not in str(exc.value)


def test_player_props_reads_one_page_and_does_not_follow_a_cursor():
    """Live props are one GET. The documented response is not paginated."""
    prop = json.loads(
        (Path(__file__).resolve().parent / "fixtures" / "synthetic" / "player_prop.json").read_text(
            encoding="utf-8"
        )
    )
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(
            200,
            json={"data": [prop], "meta": {"per_page": 1, "next_cursor": 5}},
        )

    client, _ = make(handler)
    rows = client.player_props(7001)
    assert len(seen) == 1
    assert seen[0].url.path == "/v2/odds/player_props"
    assert seen[0].url.params["game_id"] == "7001"
    assert KEY not in str(seen[0].url)
    assert rows == [prop]


def test_player_props_treats_null_data_as_an_empty_board():
    """An unpublished board is an empty list, not an error."""

    def handler(request):
        del request
        return httpx.Response(200, json={"data": None, "meta": {"per_page": 0}})

    client, _ = make(handler)
    assert client.player_props(7001) == []
