"""Fetch and cache AudD song thumbnails without blocking the GUI."""

import os
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtNetwork import (
    QNetworkAccessManager, QNetworkDiskCache, QNetworkReply, QNetworkRequest,
)


def thumbnail_url(song_link: str | None) -> str | None:
    """AudD exposes cover art for lis.tn song links via the thumb query."""
    if not song_link:
        return None
    parts = urlsplit(song_link)
    if parts.scheme != "https" or parts.hostname != "lis.tn" or not parts.path.strip("/"):
        return None
    query = f"{parts.query}&thumb" if parts.query else "thumb"
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


class ArtworkLoader(QObject):
    loaded = Signal(str, QPixmap)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.manager = QNetworkAccessManager(self)
        self.manager.finished.connect(self._on_finished)
        self.pending: set[str] = set()
        self.queue: deque[str] = deque()
        self.active = False
        self.memory_cache: dict[str, QPixmap] = {}
        cache_dir = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "shalinx" / "artwork"
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            cache = QNetworkDiskCache(self.manager)
            cache.setCacheDirectory(str(cache_dir))
            cache.setMaximumCacheSize(50 * 1024 * 1024)
            self.manager.setCache(cache)
        except OSError:
            pass  # Artwork still loads when the cache directory is unavailable.

    def fetch(self, url: str) -> None:
        if url in self.memory_cache:
            self.loaded.emit(url, self.memory_cache[url])
            return
        if url in self.pending:
            return
        self.pending.add(url)
        self.queue.append(url)
        self._start_next()

    def _start_next(self) -> None:
        if self.active or not self.queue:
            return
        url = self.queue.popleft()
        self.active = True
        request = QNetworkRequest(QUrl(url))
        request.setAttribute(QNetworkRequest.Attribute.CacheLoadControlAttribute,
                             QNetworkRequest.CacheLoadControl.PreferCache)
        request.setTransferTimeout(10_000)
        self.manager.get(request)

    def _on_finished(self, reply: QNetworkReply) -> None:
        url = reply.request().url().toString()
        self.pending.discard(url)
        if reply.error() == QNetworkReply.NetworkError.NoError:
            pixmap = QPixmap()
            if pixmap.loadFromData(reply.readAll()):
                self.memory_cache[url] = pixmap
                self.loaded.emit(url, pixmap)
        reply.deleteLater()
        self.active = False
        QTimer.singleShot(150, self._start_next)
