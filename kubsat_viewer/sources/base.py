"""The Source port: anything that delivers session items as events.

Invariants:
- ``start(emit)`` runs in a worker thread and blocks until the source is exhausted (a
  folder scan) or until ``stop()`` is called (a live stream). It reports everything,
  including problems, through ``emit``; it does not raise for data or I/O problems.
- ``stop()`` may be called from any thread, before, during or after ``start`` and any
  number of times. A source object is single-use: after ``stop`` it is not restarted.
- Construction validates the URI and raises ``SourceOpenError`` if it cannot work at all.
- ``watch`` asks the source to keep delivering changes after what is there now (a folder
  is polled); a source that is live anyway ignores it. With ``watch=False`` a finite
  source returns from ``start`` when it has delivered everything.
"""

from __future__ import annotations

from typing import Protocol

from kubsat_viewer.core.events import Emit


class SourceOpenError(Exception):
    """The source cannot be opened (missing folder, bad URI, unreachable device)."""


class Source(Protocol):
    @property
    def name(self) -> str:
        """Registry name of the source type, e.g. ``"folder"``."""
        ...

    def start(self, emit: Emit) -> None: ...

    def stop(self) -> None: ...


class SourceFactory(Protocol):
    """What the registry stores: usually the source class itself."""

    def __call__(self, uri: str, *, watch: bool) -> Source: ...
