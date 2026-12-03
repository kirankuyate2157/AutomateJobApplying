"""Single place that decides which database backend the app uses."""

from __future__ import annotations

from ..exceptions import ConfigError
from ..settings import Settings
from ..settings import env
from .db import Repository


def open_repository(settings: Settings) -> Repository:
    cfg = settings.database
    backend = (cfg.backend or "sqlite").lower()
    if backend == "sqlite":
        return Repository(settings.db_path)
    if backend == "postgres":
        dsn = cfg.postgres_dsn or env(cfg.postgres_dsn_env)
        if not dsn:
            raise ConfigError(  # noqa: TRY003
                f"database.backend=postgres needs {cfg.postgres_dsn_env} in .env "
                "or database.postgres_dsn in settings.yaml"
            )
        from .db_adapters import PgConnection
        return Repository(PgConnection(dsn))
    raise ConfigError(f"unknown database.backend {backend!r}; use 'sqlite' or 'postgres'")  # noqa: TRY003
