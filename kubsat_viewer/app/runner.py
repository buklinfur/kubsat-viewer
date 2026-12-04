"""SourceRunner: runs one source at a time in a worker ``QThread``.

Invariants:
- At most one source is active. ``open`` creates the new source first, so a source that
  cannot be opened leaves the current session untouched; only then the old source is
  stopped and the store is cleared.
- ``stop`` asks the source to stop and waits for its thread; a thread that does not finish
  in time is kept referenced (never destroyed while running) and logged.
- Exceptions escaping ``Source.start`` become a fatal ``SourceError``, never a crash.
"""

from __future__ import annotations

import logging
import threading

from PySide6.QtCore import QObject, QThread, Signal

from kubsat_viewer.app.bridge import StoreBridge
from kubsat_viewer.core.events import Emit, SourceError
from kubsat_viewer.sources import registry
from kubsat_viewer.sources.base import Source

log = logging.getLogger(__name__)


class _SourceThread(QThread):
    def __init__(self, source: Source, emit: Emit, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.source = source
        self._emit = emit

    def run(self) -> None:
        threading.current_thread().name = f"source-{self.source.name}"  # for logs
        try:
            self.source.start(self._emit)
        except Exception as exc:
            log.exception("Source %s crashed", self.source.name)
            self._emit(SourceError(f"source stopped unexpectedly: {exc}", fatal=True))


class SourceRunner(QObject):
    started = Signal(str, str)  # source name, uri
    finished = Signal()  # the current source has delivered everything (or was stopped)

    def __init__(self, bridge: StoreBridge, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._bridge = bridge
        self._thread: _SourceThread | None = None
        self._stuck: list[_SourceThread] = []
        self.source_name: str | None = None
        self.uri: str | None = None
        self.watch = False  # the option the current source was opened with

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.isRunning()

    @property
    def watching(self) -> bool:
        """The current source is running and keeps delivering changes."""
        return self.watch and self.is_running

    def open(self, name: str, uri: str, *, watch: bool = False) -> None:
        """Replace the current session with source ``name`` at ``uri``.

        Raises ``KeyError`` (unknown source) or ``SourceOpenError``; in both cases the
        current session keeps running.
        """
        source = registry.create(name, uri, watch=watch)
        self.stop()
        self._bridge.clear()
        self.source_name, self.uri, self.watch = name, uri, watch
        thread = _SourceThread(source, self._bridge.emitter(), self)
        thread.finished.connect(lambda t=thread: self._on_thread_finished(t))
        thread.finished.connect(thread.deleteLater)
        self._thread = thread
        log.info("Opening %s source at %s", name, uri)
        self.started.emit(name, uri)
        thread.start()

    def stop(self, timeout_ms: int = 5000) -> None:
        thread, self._thread = self._thread, None
        if thread is None:
            return
        thread.source.stop()
        if not thread.wait(timeout_ms):
            log.warning("Source %s did not stop within %d ms", thread.source.name, timeout_ms)
            self._stuck.append(thread)

    def _on_thread_finished(self, thread: _SourceThread) -> None:
        if thread in self._stuck:
            self._stuck.remove(thread)
        if thread is self._thread:
            # The thread is deleted later (deleteLater); never touch it after this point.
            self._thread = None
            log.info("Source %s finished", thread.source.name)
            self.finished.emit()
