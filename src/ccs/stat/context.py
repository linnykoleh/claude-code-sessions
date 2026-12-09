"""Everything a command needs: paths, the current time and time zone, the parsed flags, and lazy access to
the archive, the price table and the console. The heavy parts are imported only when a command asks."""

from __future__ import annotations

import argparse
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from typing import Any

from . import paths


@dataclass
class AppContext:
    config_dir: Path
    data_dir: Path
    cache_dir: Path
    now: datetime  # aware; $CCSTAT_NOW (ISO 8601) pins it for demos and screenshots
    env: Mapping[str, str]
    args: argparse.Namespace
    _tz: tzinfo | None = field(default=None, repr=False)
    _store: Any = field(default=None, repr=False)
    _prices: Any = field(default=None, repr=False)
    _console: Any = field(default=None, repr=False)

    @classmethod
    def from_args(cls, args: argparse.Namespace, env: Mapping[str, str] = os.environ) -> AppContext:
        raw_now = env.get("CCSTAT_NOW")
        now = datetime.fromisoformat(raw_now) if raw_now else datetime.now(UTC)
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        return cls(
            config_dir=paths.config_dir(env),
            data_dir=paths.data_dir(env),
            cache_dir=paths.cache_dir(env),
            now=now,
            env=env,
            args=args,
        )

    @property
    def tz(self) -> tzinfo:
        """The time zone days are counted in: --tz, else the system's zone."""
        if self._tz is None:
            from .metrics.period import resolve_tz

            self._tz = resolve_tz(getattr(self.args, "tz", None))
        return self._tz

    def open_store(self) -> Any:
        """The archive, brought up to date with the transcripts unless --no-sync was given."""
        if self._store is None:
            from .ingest.sync import open_synced_store

            self._store = open_synced_store(self)
        return self._store

    def prices(self) -> Any:
        if self._prices is None:
            from .pricing import PriceTable

            self._prices = PriceTable.load()
        return self._prices

    def console(self) -> Any:
        if self._console is None:
            from .render.console import make_console

            self._console = make_console(
                color=getattr(self.args, "color", "auto"),
                width=getattr(self.args, "width", None),
                env=self.env,
            )
        return self._console
