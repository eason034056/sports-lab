"""Postgres fixtures for snapshot prediction tests.

Connection settings come from PGHOST, PGPORT, PGUSER, PGPASSWORD, and
PGDATABASE, or from DATABASE_URL when that is set. The URL is built at
runtime so the tests do not store a password in the repository.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from urllib.parse import quote_plus, urlsplit, urlunsplit

import pytest
from db.constants import MARKETS
from db.migrate import upgrade
from features.contract import FEATURE_NAMES, MARKET_COMPONENTS
from models import LocalArtifactStore, VariantSpec, fit_model, save_model

ADMIN_DATABASE = "postgres"
HYPERPARAMS = {
    "n_estimators": 8,
    "max_depth": 2,
    "learning_rate": 0.3,
    "min_child_samples": 1,
    "num_leaves": 4,
    "random_state": 0,
}


def database_url() -> str:
    """Return the Postgres URL for the admin role used by these tests."""
    explicit = os.environ.get("DATABASE_URL")
    if explicit:
        return explicit
    user = os.environ["PGUSER"]
    password = os.environ["PGPASSWORD"]
    host = os.environ.get("PGHOST", "127.0.0.1")
    port = os.environ.get("PGPORT", "5432")
    name = os.environ.get("PGDATABASE", "sports_lab")
    scheme = "postgresql://"
    auth = quote_plus(user) + ":" + quote_plus(password) + "@"
    return scheme + auth + host + ":" + port + "/" + quote_plus(name)


def url_for_database(url: str, dbname: str) -> str:
    """Replace the database name in a Postgres URL."""
    if not dbname.replace("_", "").isalnum():
        raise ValueError("database name must be alphanumeric")
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{dbname}", "", ""))


@pytest.fixture(scope="session")
def admin_url() -> str:
    """URL of the maintenance database, used only to create and drop test databases."""
    return url_for_database(database_url(), ADMIN_DATABASE)


def _create_database(admin_url: str, name: str) -> str:
    import psycopg

    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{name}"')
    return url_for_database(admin_url, name)


def _drop_database(admin_url: str, name: str) -> None:
    import psycopg

    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture(scope="session")
def migrated_database(admin_url: str) -> Iterator[str]:
    """Apply migrations once to a clean database shared by prediction tests."""
    name = f"spo193_{uuid.uuid4().hex[:8]}"
    url = _create_database(admin_url, name)
    upgrade(url)
    try:
        yield url
    finally:
        _drop_database(admin_url, name)


@pytest.fixture
def conn(migrated_database: str) -> Iterator[object]:
    """Yield a dict-row connection that rolls back when the test ends."""
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(migrated_database, row_factory=dict_row) as connection:
        connection.execute("SET TIME ZONE 'UTC'")
        connection.execute("SELECT 1")
        yield connection
        connection.rollback()


class _TrainRow:
    """One in-memory labeled row. The line is not a feature."""

    def __init__(self, market: str, index: int) -> None:
        components = MARKET_COMPONENTS[market]
        parts = {name: float((index + 1) * 5) for name in components}
        actual = float(sum(parts.values()))
        features = dict.fromkeys(FEATURE_NAMES, 0.0)
        features["player_target_mean_10"] = actual
        component_features = {}
        for name, value in parts.items():
            column = dict.fromkeys(FEATURE_NAMES, 0.0)
            column["player_target_mean_10"] = value
            component_features[name] = column
        day = datetime(2024, 1, 1, tzinfo=UTC) + timedelta(days=index)
        self.game_id = index + 1
        self.player_id = 1
        self.market = market
        self.snapshot_point = "12h"
        self.tip_utc = day
        self.actual = actual
        self.features = features
        self.component_features = component_features if len(components) > 1 else {}
        self.components = parts


def _fit(market: str, version: str, store: LocalArtifactStore, *, scale: float) -> tuple[str, str]:
    rows = []
    for index in range(6):
        row = _TrainRow(market, index)
        row.actual *= scale
        row.features["player_target_mean_10"] = row.actual
        rows.append(row)
    combo = len(MARKET_COMPONENTS[market]) > 1
    model = fit_model(
        rows,
        market=market,
        family="lightgbm",
        variant=VariantSpec(
            "pooled",
            "mean",
            "sum_components" if combo else "direct",
            False,
        ),
        hyperparams=HYPERPARAMS,
        trained_through=datetime(2026, 1, 1, tzinfo=UTC).date(),
        code_sha="spo193",
        version=version,
    )
    uri = save_model(model, store, f"{version}/bundle")
    return uri, model.feature_hash


class ModelBundles:
    """Temporary model files and the URI plus feature hash for each version."""

    def __init__(self, store: LocalArtifactStore, versions: dict[str, dict[str, tuple[str, str]]]):
        self.store = store
        self.versions = versions


@pytest.fixture(scope="session")
def model_bundles(tmp_path_factory: pytest.TempPathFactory) -> ModelBundles:
    """Train one bundle per market, plus a second points bundle.

    Files stay under pytest's temporary directory. Nothing is written into
    the worktree.
    """
    root = tmp_path_factory.mktemp("spo193-models")
    store = LocalArtifactStore(root)
    versions: dict[str, dict[str, tuple[str, str]]] = {}
    for market in MARKETS:
        version = f"{market}-v1"
        versions[market] = {"v1": _fit(market, version, store, scale=1.0)}
    versions["pts"]["v2"] = _fit("pts", "pts-v2", store, scale=2.0)
    return ModelBundles(store, versions)
