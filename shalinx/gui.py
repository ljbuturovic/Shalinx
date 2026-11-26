"""PySide6 main window and background recognition worker."""

from datetime import datetime
import os
from pathlib import Path
import tempfile
from urllib.parse import urlparse

from PySide6.QtCore import QObject, QSize, Qt, QThread, QUrl, Signal, Slot
from PySide6.QtGui import QCloseEvent, QColor, QDesktopServices, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QHeaderView, QLabel, QMainWindow,
    QMessageBox, QProgressBar, QPushButton, QStyle, QTableWidget,
    QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from .audio import AudioCaptureError, capture_desktop_audio
from .artwork import ArtworkLoader, thumbnail_url
from .database import HistoryStore
from .provider import AudDProvider, RecognitionError, RecognitionProvider, Song


class RecognitionWorker(QObject):
    progress = Signal(int)
    stage = Signal(str)
    completed = Signal(object, str)

    def __init__(self, provider: RecognitionProvider):
        super().__init__()
        self.provider = provider

    @Slot()
    def run(self) -> None:
        path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(prefix="shalinx-", suffix=".wav", delete=False) as file:
                path = Path(file.name)
            self.stage.emit("Recording desktop audio…")
            capture_desktop_audio(path, self.progress.emit)
            self.stage.emit("Identifying song…")
            song = self.provider.recognize(path)
            self.completed.emit(song, "")
        except (AudioCaptureError, RecognitionError) as exc:
            self.completed.emit(None, str(exc))
        except Exception as exc:
            self.completed.emit(None, f"Recognition failed: {exc}")
        finally:
            if path is not None:
                path.unlink(missing_ok=True)


class MainWindow(QMainWindow):
    def __init__(self, store: HistoryStore | None = None,
                 provider: RecognitionProvider | None = None):
        super().__init__()
        self.store = store or HistoryStore()
        self.provider = provider or AudDProvider(os.environ.get("AUDD_API_TOKEN", ""))
        self.thread: QThread | None = None
        self.worker: RecognitionWorker | None = None
        self.close_when_finished = False
        self.current_link: str | None = None
        self.setWindowTitle("Shalinx")
        self.resize(820, 620)

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setSpacing(14)
        layout.setContentsMargins(24, 24, 24, 24)
        self.setCentralWidget(central)

        heading = QLabel("Shalinx")
        heading.setObjectName("heading")
        layout.addWidget(heading)

        self.identify_button = QPushButton("Identify song")
        self.identify_button.setObjectName("identifyButton")
        self.identify_button.setMinimumHeight(64)
        self.identify_button.clicked.connect(self.identify)
        layout.addWidget(self.identify_button)

        self.status_label = QLabel("Play music on this computer, then identify it.")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 10)
        self.progress_bar.setValue(0)
        self.progress_bar.hide()
        layout.addWidget(self.progress_bar)

        self.result_label = QLabel("No song identified yet")
        self.result_label.setObjectName("result")
        self.result_label.setWordWrap(True)
        self.result_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.result_label)
        self.open_button = QPushButton("Open song link")
        self.open_button.setEnabled(False)
        self.open_button.clicked.connect(self.open_link)
        layout.addWidget(self.open_button, alignment=Qt.AlignmentFlag.AlignLeft)

        history_heading = QLabel("History")
        history_heading.setObjectName("historyHeading")
        layout.addWidget(history_heading)
        self.history = QTableWidget(0, 6)
        self.history.setHorizontalHeaderLabels(
            ["Recognized", "Title", "Artist", "Album", "Release date", ""]
        )
        self.history.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.history.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.history.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.history.verticalHeader().hide()
        self.history.verticalHeader().setDefaultSectionSize(42)
        self.history.setIconSize(QSize(32, 32))
        self.history.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.history.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.history.setColumnWidth(5, 44)
        self.history.itemSelectionChanged.connect(self.select_history_song)
        self.history.cellDoubleClicked.connect(lambda *_: self.open_link())
        layout.addWidget(self.history, 1)

        self.placeholder_icon = self._make_placeholder_icon()
        self.artwork = ArtworkLoader(self)
        self.artwork.loaded.connect(self.on_artwork_loaded)

        self.setStyleSheet("""
            QMainWindow { background: #f7f8fa; }
            QLabel#heading { font-size: 30px; font-weight: 700; color: #202b3a; }
            QLabel#historyHeading { font-size: 18px; font-weight: 600; }
            QLabel#result { font-size: 17px; padding: 14px; background: white;
                            border: 1px solid #e3e7ed; border-radius: 8px; }
            QPushButton#identifyButton { font-size: 20px; font-weight: 600;
                color: white; background: #315fc4; border: 0; border-radius: 10px; }
            QPushButton#identifyButton:hover { background: #264fa9; }
            QPushButton#identifyButton:disabled { background: #9ba9ca; }
        """)
        self.load_history()

    def load_history(self) -> None:
        records = self.store.recent()
        self.history.setRowCount(len(records))
        for row_index, record in enumerate(records):
            try:
                date = datetime.fromisoformat(record["recognized_at"]).astimezone().strftime("%Y-%m-%d %H:%M")
            except ValueError:
                date = record["recognized_at"]
            cover_url = thumbnail_url(record["song_link"])
            values = [date, record["title"], record["artist"],
                      record["album"] or "", record["release_date"] or ""]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, record["song_link"])
                elif column == 1:
                    item.setIcon(self.placeholder_icon)
                    item.setData(Qt.ItemDataRole.UserRole, cover_url)
                self.history.setItem(row_index, column, item)
            if cover_url:
                self.artwork.fetch(cover_url)
            delete_button = QToolButton(self.history)
            delete_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_TrashIcon))
            delete_button.setAutoRaise(True)
            delete_button.setToolTip(f"Delete {record['title']} from history")
            delete_button.setAccessibleName(f"Delete {record['title']} from history")
            delete_button.clicked.connect(
                lambda _checked=False, record_id=record["id"], title=record["title"],
                       artist=record["artist"]: self.delete_history_entry(record_id, title, artist)
            )
            self.history.setCellWidget(row_index, 5, delete_button)

    @staticmethod
    def _make_placeholder_icon() -> QIcon:
        pixmap = QPixmap(32, 32)
        pixmap.fill(QColor("#e5eaf2"))
        painter = QPainter(pixmap)
        painter.setPen(QColor("#64748b"))
        font = painter.font()
        font.setPointSize(18)
        painter.setFont(font)
        painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "♫")
        painter.end()
        return QIcon(pixmap)

    @Slot(str, QPixmap)
    def on_artwork_loaded(self, url: str, pixmap: QPixmap) -> None:
        icon = QIcon(pixmap.scaled(
            QSize(32, 32), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ))
        for row in range(self.history.rowCount()):
            item = self.history.item(row, 1)
            if item and item.data(Qt.ItemDataRole.UserRole) == url:
                item.setIcon(icon)

    def delete_history_entry(self, record_id: int, title: str, artist: str) -> None:
        answer = QMessageBox.question(
            self, "Delete recognition",
            f"Delete “{title}” by {artist} from history?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.store.delete(record_id)
            self.load_history()
        except Exception as exc:
            QMessageBox.warning(self, "Shalinx", f"Could not delete the history entry: {exc}")
            return
        self.status_label.setText(f"Removed “{title}” from history.")

    @Slot()
    def identify(self) -> None:
        if self.thread is not None:
            return
        if isinstance(self.provider, AudDProvider) and not self.provider.token:
            self.status_label.setText("Set AUDD_API_TOKEN before identifying a song.")
            return
        self.identify_button.setEnabled(False)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.thread = QThread(self)
        self.worker = RecognitionWorker(self.provider)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.progress_bar.setValue)
        self.worker.stage.connect(self.status_label.setText)
        self.worker.completed.connect(self.on_completed)
        self.worker.completed.connect(self.thread.quit)
        self.worker.completed.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.on_thread_finished)
        self.thread.finished.connect(self.thread.deleteLater)
        self.thread.start()

    @Slot(object, str)
    def on_completed(self, song: Song | None, error: str) -> None:
        if error:
            self.status_label.setText(error)
        elif song is None:
            self.status_label.setText("No song recognized. Try a clearer 10-second segment.")
        else:
            try:
                self.store.add(song)
                self.load_history()
            except Exception as exc:
                self.status_label.setText(f"Song identified, but history could not be saved: {exc}")
            else:
                self.status_label.setText("Song identified and saved to history.")
            self.show_song(song)
        self.progress_bar.hide()

    @Slot()
    def on_thread_finished(self) -> None:
        self.worker = None
        self.thread = None
        self.identify_button.setEnabled(True)
        if self.close_when_finished:
            self.close()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.thread is not None:
            self.close_when_finished = True
            self.status_label.setText("Finishing recognition before closing…")
            event.ignore()
        else:
            event.accept()

    def show_song(self, song: Song) -> None:
        self.result_label.setText(
            f"{song.title} — {song.artist}\n"
            f"Album: {song.album or 'Unknown'}\n"
            f"Release date: {song.release_date or 'Unknown'}"
        )
        self.current_link = song.song_link
        self.open_button.setEnabled(self._valid_link(self.current_link))

    @Slot()
    def select_history_song(self) -> None:
        row = self.history.currentRow()
        if row < 0:
            return
        item = self.history.item(row, 0)
        self.current_link = item.data(Qt.ItemDataRole.UserRole) if item else None
        self.open_button.setEnabled(self._valid_link(self.current_link))

    @staticmethod
    def _valid_link(link: str | None) -> bool:
        return bool(link and urlparse(link).scheme in ("http", "https") and urlparse(link).netloc)

    @Slot()
    def open_link(self) -> None:
        if self._valid_link(self.current_link):
            if not QDesktopServices.openUrl(QUrl(self.current_link)):
                QMessageBox.warning(self, "Shalinx", "Could not open the song link.")


def run() -> int:
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.show()
    return app.exec()
