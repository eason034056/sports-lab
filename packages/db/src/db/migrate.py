"""Apply and reverse the Alembic schema revisions.

``upgrade(database_url)`` moves a database to the latest revision.
``downgrade(database_url)`` returns it to an empty application schema.
Pass a ``postgresql://`` URL. The function adds the psycopg driver name
itself. Running ``upgrade`` twice leaves the schema where it is.
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config

PACKAGE_ROOT = Path(__file__).resolve().parents[2]


def to_sqlalchemy_url(database_url: str) -> str:
    """Turn a libpq URL into the SQLAlchemy URL Alembic connects with."""
    if database_url.startswith("postgresql+psycopg://"):
        rest = database_url[len("postgresql+psycopg://") :]
    elif database_url.startswith("postgresql://"):
        rest = database_url[len("postgresql://") :]
    elif database_url.startswith("postgres://"):
        rest = database_url[len("postgres://") :]
    else:
        raise ValueError("database_url must be a postgresql URL")
    return "postgresql+psycopg://" + rest


def _config(database_url: str) -> Config:
    cfg = Config(str(PACKAGE_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PACKAGE_ROOT / "migrations"))
    # ConfigParser treats % as interpolation. Escape it before storing the URL.
    cfg.set_main_option("sqlalchemy.url", to_sqlalchemy_url(database_url).replace("%", "%%"))
    return cfg


def upgrade(database_url: str, revision: str = "head") -> None:
    """Apply revisions through ``revision``. The default is the latest revision."""
    command.upgrade(_config(database_url), revision)


def downgrade(database_url: str, revision: str = "base") -> None:
    """Reverse revisions down to ``revision``. The default removes the app schema."""
    command.downgrade(_config(database_url), revision)
