"""PySide6 main window and background recognition worker."""

from datetime import date, datetime
from importlib.metadata import version
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlparse
from uuid import uuid4

from PySide6.QtCore import QObject, QSize, Qt, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QCloseEvent, QColor, QDesktopServices, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QDialog, QDialogButtonBox, QFormLayout,
    QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox,
    QProgressBar, QPushButton, QStyle, QTableWidget, QTableWidgetItem,
    QToolButton, QVBoxLayout, QWidget, QWidgetAction,
)

from .audio import AudioCaptureError, capture_desktop_audio
from .artwork import ArtworkLoader, thumbnail_url
from .cloud import Account, CloudConfig, PolicyStatus, SyncReport
from .database import HistoryStore
from .provider import AudDProvider, HostedProvider, RecognitionError, RecognitionProvider, Song
from .sync_worker import CloudWorker


class RecognitionWorker(QObject):
    progress = Signal(int)
    stage = Signal(str)
    completed = Signal(object, str, object)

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
            self.completed.emit(song, "", getattr(self.provider, "monthly_remaining", None))
        except (AudioCaptureError, RecognitionError) as exc:
            self.completed.emit(None, str(exc), getattr(self.provider, "monthly_remaining", None))
        except Exception as exc:
            self.completed.emit(None, f"Recognition failed: {exc}", None)
        finally:
            if path is not None:
                path.unlink(missing_ok=True)


class ReleaseDateItem(QTableWidgetItem):
    """Compare AudD's full or partial ISO release dates chronologically."""

    def __lt__(self, other: QTableWidgetItem) -> bool:
        def key(value: str) -> tuple:
            match = re.fullmatch(r"(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?", value.strip())
            if match:
                year, month, day = (int(match.group(1)), int(match.group(2) or 1),
                                    int(match.group(3) or 1))
                try:
                    date(year, month, day)
                except ValueError:
                    pass
                else:
                    return (1, year, month, day, "")
            return (0, 0, 0, 0, value.casefold())

        return key(self.text()) < key(other.text())


class MainWindow(QMainWindow):
    cloud_sign_in_requested = Signal(str, str)
    cloud_sign_out_requested = Signal()
    cloud_sync_requested = Signal()
    cloud_prepare_recognition_requested = Signal()
    cloud_oauth_requested = Signal(str, bool)
    cloud_identities_requested = Signal()
    cloud_delete_account_requested = Signal(str, str)
    cloud_policy_status_requested = Signal()
    cloud_accept_policy_requested = Signal(str)

    def __init__(self, store: HistoryStore | None = None,
                 provider: RecognitionProvider | None = None):
        super().__init__()
        self.store = store or HistoryStore()
        self.direct_mode = os.environ.get("SHALINX_RECOGNITION_MODE") == "direct"
        self.provider = provider or (
            AudDProvider(os.environ.get("AUDD_API_TOKEN", "")) if self.direct_mode else None
        )
        self.thread: QThread | None = None
        self.worker: RecognitionWorker | None = None
        self.close_when_finished = False
        self.current_link: str | None = None
        self.active_user_id: str | None = None
        self.recognition_user_id: str | None = None
        self.awaiting_recognition_token = False
        self.cloud_thread: QThread | None = None
        self.cloud_worker: CloudWorker | None = None
        self.sync_in_progress = False
        self.provider_status: dict[str, bool] = {}
        self.oauth_busy = False
        self.sign_out_pending = False
        self.deletion_busy = False
        self.deletion_pending = False
        self.account_email = ""
        self.account_settings_dialog: QDialog | None = None
        self.policy_dialog: QDialog | None = None
        self.linked_providers: set[str] | None = None
        try:
            self.cloud_config = CloudConfig.from_environment()
            config_error = ""
        except ValueError as exc:
            self.cloud_config = None
            config_error = str(exc)
        installed_version = version("shalinx")
        self.setWindowTitle(f"Shalinx {installed_version}")
        brand_icon = QPixmap(str(Path(__file__).parent / "assets" / "icon.png"))
        self.setWindowIcon(QIcon(brand_icon))
        self.resize(820, 620)

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setSpacing(8)
        layout.setContentsMargins(12, 10, 12, 8)
        self.setCentralWidget(central)

        heading = QLabel("Shalinx")
        heading.setObjectName("heading")
        heading_row = QHBoxLayout()
        self.brand_icon_label = QLabel()
        self.brand_icon_label.setPixmap(brand_icon.scaled(
            38, 38, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ))
        heading_row.addWidget(self.brand_icon_label)
        heading_row.addWidget(heading)
        self.version_label = QLabel(f"v{installed_version}")
        self.version_label.setObjectName("version")
        heading_row.addWidget(self.version_label)
        heading_row.addStretch()
        self.sign_in_button = QPushButton("Sign in ▾")
        self.sign_in_button.setToolTip("Choose a sign-in method")
        self.sign_in_button.clicked.connect(self.show_sign_in_options)
        heading_row.addWidget(self.sign_in_button)
        self.sign_out_button = QPushButton("Sign out")
        self.sign_out_button.clicked.connect(self.sign_out)
        heading_row.addWidget(self.sign_out_button)
        self.account_button = QPushButton("Account")
        self.account_button.setToolTip("Linked identities and account actions")
        self.account_button.clicked.connect(self.open_account)
        heading_row.addWidget(self.account_button)
        self._update_account_controls()
        layout.addLayout(heading_row)
        self.cloud_status_label = QLabel(
            config_error or ("Cloud sync unavailable." if not self.cloud_config else "Checking account…")
        )
        self.statusBar().addWidget(self.cloud_status_label, 1)
        self.allowance_label = QLabel("")
        self.statusBar().addPermanentWidget(self.allowance_label)

        self.identify_button = QPushButton("Identify song")
        self.identify_button.setObjectName("identifyButton")
        self.identify_button.setMinimumHeight(52)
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

        self.result_label = QLabel("")
        self.result_label.setObjectName("result")
        self.result_label.setWordWrap(True)
        self.result_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.result_label.hide()
        layout.addWidget(self.result_label)
        self.open_button = QPushButton("Open song link")
        self.open_button.setEnabled(False)
        self.open_button.hide()
        self.open_button.clicked.connect(self.open_link)
        layout.addWidget(self.open_button, alignment=Qt.AlignmentFlag.AlignLeft)

        self.history_heading = QLabel("History (0 songs)")
        self.history_heading.setObjectName("historyHeading")
        layout.addWidget(self.history_heading)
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
            QLabel#version { color: #64748b; padding-top: 8px; }
            QLabel#historyHeading { font-size: 14px; font-weight: 600; color: #202b3a; }
            QLabel#result { font-size: 16px; padding: 8px; background: white;
                            border: 1px solid #e3e7ed; border-radius: 8px; }
            QPushButton#identifyButton { font-size: 20px; font-weight: 600;
                color: white; background: #315fc4; border: 0; border-radius: 10px; }
            QPushButton#identifyButton:hover { background: #264fa9; }
            QPushButton#identifyButton:disabled { background: #9ba9ca; }
        """)
        self.load_history()
        self.history.horizontalHeader().setSortIndicator(0, Qt.SortOrder.DescendingOrder)
        self.history.setSortingEnabled(True)
        if self.cloud_config:
            self.start_cloud_worker()

    def load_history(self) -> None:
        sorting = self.history.isSortingEnabled()
        if sorting:
            self.history.setSortingEnabled(False)
        records = self.store.recent(self.active_user_id)
        self.history.setRowCount(len(records))
        count = len(records)
        self.history_heading.setText(f"History ({count} {'song' if count == 1 else 'songs'})")
        for row_index, record in enumerate(records):
            try:
                date = datetime.fromisoformat(record["recognized_at"]).astimezone().strftime("%Y-%m-%d %H:%M")
            except ValueError:
                date = record["recognized_at"]
            cover_url = thumbnail_url(record["song_link"])
            values = [date, record["title"], record["artist"],
                      record["album"] or "", record["release_date"] or ""]
            for column, value in enumerate(values):
                item = ReleaseDateItem(value) if column == 4 else QTableWidgetItem(value)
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
        if sorting:
            self.history.setSortingEnabled(True)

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
            (f"Delete “{title}” by {artist} from all devices when history syncs?" if self.active_user_id else
             f"Delete “{title}” by {artist} from history?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.store.delete(record_id, self.active_user_id)
            self.load_history()
        except Exception as exc:
            QMessageBox.warning(self, "Shalinx", f"Could not delete the history entry: {exc}")
            return
        self.status_label.setText(f"Deleted “{title}” from history." if not self.active_user_id
                                  else f"Deleted “{title}” locally; syncing to other devices…")
        if self.active_user_id:
            self.request_sync()

    @Slot()
    def identify(self) -> None:
        if self.thread is not None or self.awaiting_recognition_token:
            return
        if self.deletion_busy or self.deletion_pending:
            self.status_label.setText("Account deletion is pending. Retry from Account settings or contact support.")
            return
        if self.provider is None:
            if not self.active_user_id or self.cloud_worker is None:
                if not self.active_user_id and self.cloud_config:
                    self.show_sign_in_options()
                elif not self.cloud_config:
                    self.status_label.setText("Cloud sign-in is unavailable.")
                else:
                    self.status_label.setText("Cloud connection unavailable. Try again shortly.")
                return
            self.identify_button.setEnabled(False)
            self.awaiting_recognition_token = True
            self.status_label.setText("Checking sign-in…")
            self.cloud_prepare_recognition_requested.emit()
            return
        if isinstance(self.provider, AudDProvider) and not self.provider.token:
            self.status_label.setText("Set AUDD_API_TOKEN for direct recognition mode.")
            return
        self._start_recognition(self.provider)

    def _start_recognition(self, provider: RecognitionProvider) -> None:
        self.identify_button.setEnabled(False)
        self.recognition_user_id = self.active_user_id
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.thread = QThread(self)
        self.worker = RecognitionWorker(provider)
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

    @Slot(object, str, object)
    def on_completed(self, song: Song | None, error: str, monthly_remaining: int | None = None) -> None:
        if (monthly_remaining is not None and self.recognition_user_id is not None
                and self.recognition_user_id == self.active_user_id):
            self.allowance_label.setText(f"Monthly left: {monthly_remaining}")
        if error:
            self.status_label.setText(error)
        elif song is None:
            self.status_label.setText("No song recognized. Try a clearer 10-second segment.")
        else:
            try:
                owner = self.recognition_user_id
                self.store.add(song, owner)
                self.load_history()
            except Exception as exc:
                self.status_label.setText(f"Song identified, but history could not be saved: {exc}")
            else:
                self.status_label.setText("Song identified and saved to history.")
                if owner == self.active_user_id and owner is not None:
                    self.request_sync()
            if owner == self.active_user_id:
                self.show_song(song)
            else:
                self.status_label.setText("Song saved under the account active when recording began.")
        self.progress_bar.hide()
        self.recognition_user_id = None

    @Slot()
    def on_thread_finished(self) -> None:
        self.worker = None
        self.thread = None
        self.identify_button.setEnabled(True)
        if self.close_when_finished and self.cloud_thread is None:
            self.close()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.cloud_worker is not None:
            self.cloud_worker.cancel_oauth()
        if self.thread is not None or self.cloud_thread is not None:
            self.close_when_finished = True
            self.status_label.setText("Finishing background work before closing…")
            if self.cloud_thread is not None:
                self.cloud_thread.quit()
            event.ignore()
        else:
            event.accept()

    def start_cloud_worker(self) -> None:
        self.sign_in_button.setEnabled(False)
        self.cloud_status_label.setText("Checking saved session…")
        self.cloud_thread = QThread(self)
        self.cloud_worker = CloudWorker(self.cloud_config, self.store)
        self.cloud_worker.moveToThread(self.cloud_thread)
        self.cloud_thread.started.connect(self.cloud_worker.restore)
        self.cloud_sign_in_requested.connect(self.cloud_worker.sign_in)
        self.cloud_oauth_requested.connect(self.cloud_worker.oauth)
        self.cloud_identities_requested.connect(self.cloud_worker.load_identities)
        self.cloud_delete_account_requested.connect(self.cloud_worker.delete_account)
        self.cloud_sign_out_requested.connect(self.cloud_worker.sign_out)
        self.cloud_sync_requested.connect(self.cloud_worker.sync)
        self.cloud_prepare_recognition_requested.connect(self.cloud_worker.prepare_recognition)
        self.cloud_policy_status_requested.connect(self.cloud_worker.load_policy_status)
        self.cloud_accept_policy_requested.connect(self.cloud_worker.accept_policy)
        self.cloud_worker.auth_changed.connect(self.on_auth_changed)
        self.cloud_worker.providers_ready.connect(self.on_providers_ready)
        self.cloud_worker.oauth_finished.connect(self.on_oauth_finished)
        self.cloud_worker.identities_ready.connect(self.on_identities_ready)
        self.cloud_worker.account_deletion_finished.connect(self.on_account_deletion_finished)
        self.cloud_worker.signed_out.connect(self.on_signed_out)
        self.cloud_worker.sync_finished.connect(self.on_sync_finished)
        self.cloud_worker.recognition_ready.connect(self.on_recognition_ready)
        self.cloud_worker.policy_status_ready.connect(self.on_policy_status_ready)
        self.cloud_worker.policy_accepted.connect(self.on_policy_accepted)
        self.cloud_thread.finished.connect(self.on_cloud_thread_finished)
        self.cloud_thread.finished.connect(self.cloud_worker.deleteLater)
        self.cloud_thread.finished.connect(self.cloud_thread.deleteLater)
        self.cloud_thread.start()
        self.sync_timer = QTimer(self)
        self.sync_timer.setInterval(60_000)
        self.sync_timer.timeout.connect(self.request_sync)
        self.sync_timer.start()

    @Slot(str, str, str)
    def on_recognition_ready(self, user_id: str, token: str, error: str) -> None:
        self.awaiting_recognition_token = False
        if self.close_when_finished:
            return
        if not self.active_user_id or user_id != self.active_user_id or error:
            self.identify_button.setEnabled(True)
            self.status_label.setText(error or "Sign in again before identifying a song.")
            return
        if self.deletion_busy or self.deletion_pending:
            self.identify_button.setEnabled(False)
            return
        self._start_recognition(HostedProvider(
            self.cloud_config.url, self.cloud_config.publishable_key, token, str(uuid4())
        ))

    @Slot(str, object, str)
    def on_policy_status_ready(self, user_id: str, status: PolicyStatus | None, error: str) -> None:
        if user_id != self.active_user_id or self.close_when_finished:
            return
        if error or status is None:
            self.cloud_status_label.setText(error or "Policy status unavailable.")
        elif not status.accepted:
            self.show_policy_dialog(status.version)

    def show_policy_dialog(self, policy_version: str) -> None:
        if self.policy_dialog is not None:
            self.policy_dialog.raise_()
            self.policy_dialog.activateWindow()
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Confirm Shalinx account terms")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Confirm these once for your account before hosted recognition."))
        for label, url in self._public_pages():
            if label == "Support":
                continue
            link = QPushButton(f"Read {label}")
            link.clicked.connect(lambda checked=False, page=url: QDesktopServices.openUrl(QUrl(page)))
            layout.addWidget(link)
        checks = [QCheckBox("I confirm that I am at least 16 years old."),
                  QCheckBox("I have read and accept the Terms of Use."),
                  QCheckBox("I have read and acknowledge the Privacy Policy.")]
        for check in checks:
            layout.addWidget(check)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        accept = buttons.addButton("Confirm for this account", QDialogButtonBox.ButtonRole.AcceptRole)
        accept.setEnabled(False)
        for check in checks:
            check.toggled.connect(lambda: accept.setEnabled(all(item.isChecked() for item in checks)))
        accept.clicked.connect(lambda: (accept.setEnabled(False),
                                        self.cloud_accept_policy_requested.emit(policy_version)))
        buttons.rejected.connect(dialog.close)
        layout.addWidget(buttons)
        self.policy_dialog = dialog
        dialog.finished.connect(lambda _: setattr(self, "policy_dialog", None))
        dialog.show()

    @Slot(str, object, str)
    def on_policy_accepted(self, user_id: str, status: PolicyStatus | None, error: str) -> None:
        if user_id != self.active_user_id:
            return
        if error or status is None or not status.accepted:
            self.cloud_status_label.setText(error or "Policy acceptance could not be confirmed.")
            if self.policy_dialog is not None:
                self.policy_dialog.close()
            return
        if self.policy_dialog is not None:
            self.policy_dialog.close()
        self.cloud_status_label.setText("Age, Terms and Privacy confirmation saved for this account.")

    def _update_account_controls(self) -> None:
        signed_in = bool(self.active_user_id)
        self.sign_in_button.setVisible(not signed_in)
        self.sign_in_button.setEnabled(bool(self.cloud_config) and not self.sign_out_pending)
        self.sign_out_button.setVisible(signed_in)
        self.sign_out_button.setEnabled(signed_in and not self.oauth_busy and not self.deletion_busy)
        self.account_button.setEnabled(signed_in and not self.deletion_busy)

    def account_menu(self) -> QMenu:
        menu = QMenu(self)
        identity = menu.addAction(f"Signed in as {self.account_email or self.active_user_id}")
        identity.setEnabled(False)
        if self.active_user_id:
            menu.addSeparator()
            menu.addAction("Linked identities", self.show_account_settings)
            menu.addAction("Review age and terms", lambda: self.cloud_policy_status_requested.emit())
            if self.store.unowned_count() > 0:
                menu.addAction("Upload local history", self.import_local_history)
            menu.addAction("Refresh history", self.request_sync)
        if self.oauth_busy:
            menu.addAction("Cancel browser sign-in", self.cancel_oauth)
        return menu

    def open_account(self) -> None:
        if not self.active_user_id:
            return
        menu = self.account_menu()
        menu.exec(self.account_button.mapToGlobal(self.account_button.rect().bottomLeft()))
        menu.deleteLater()

    def sign_in_menu(self) -> QMenu:
        menu = QMenu(self)
        if self.oauth_busy:
            menu.addAction("Cancel browser sign-in", self.cancel_oauth)
            return menu

        def add_note(message: str) -> None:
            note = QLabel(message)
            note.setWordWrap(True)
            note.setFixedWidth(360)
            note.setContentsMargins(10, 2, 10, 4)
            action = QWidgetAction(menu)
            action.setDefaultWidget(note)
            menu.addAction(action)

        menu.addSection("Sign in or create an account.")
        for provider, label in (("apple", "Apple"), ("google", "Google")):
            available = bool(self.cloud_config and self.provider_status.get(provider))
            action = menu.addAction(
                f"Sign in with {label}" if available else f"{label} sign-in unavailable",
                lambda checked=False, name=provider: self.start_oauth(name, False),
            )
            action.setEnabled(available)
        add_note("New accounts are created automatically when you sign in with Apple or Google.")
        menu.addSection("Sign in with provided credentials.")
        add_note("For users who have been issued an email and password by the Shalinx administrator.")
        email = menu.addAction("Sign in with email", self.show_sign_in)
        email.setEnabled(self.cloud_config is not None)
        self._add_public_page_actions(menu)
        return menu

    def _public_pages(self) -> list[tuple[str, str]]:
        pages = []
        for label, name, default in (
            ("Privacy Policy", "SHALINX_PRIVACY_URL", "https://ljbuturovic.github.io/Shalinx/privacy/"),
            ("Terms of Use", "SHALINX_TERMS_URL", "https://ljbuturovic.github.io/Shalinx/terms/"),
            ("Support", "SHALINX_SUPPORT_URL", "https://ljbuturovic.github.io/Shalinx/"),
        ):
            url = os.environ.get(name) or default
            parsed = urlparse(url)
            if parsed.scheme == "https" and parsed.netloc:
                pages.append((label, url))
        return pages

    def _add_public_page_actions(self, menu: QMenu) -> None:
        pages = self._public_pages()
        if pages:
            menu.addSeparator()
        for label, url in pages:
            menu.addAction(label, lambda checked=False, page=url:
                           QDesktopServices.openUrl(QUrl(page)))

    def show_sign_in_options(self) -> None:
        if self.active_user_id or not self.cloud_config:
            return
        menu = self.sign_in_menu()
        menu.exec(self.sign_in_button.mapToGlobal(self.sign_in_button.rect().bottomLeft()))
        menu.deleteLater()

    def show_sign_in(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Sign in with provided credentials.")
        form = QFormLayout(dialog)
        description = QLabel("For users who have been issued an email and password by the Shalinx administrator.")
        description.setWordWrap(True)
        description.setMaximumWidth(400)
        form.addRow(description)
        email = QLineEdit()
        email.setPlaceholderText("you@example.com")
        password = QLineEdit()
        password.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Email", email)
        form.addRow("Password", password)
        form.addRow(QLabel("Identify song sends a ten-second desktop audio sample through "
                           "Supabase to AudD when you click it."))
        for label, url in self._public_pages():
            link = QPushButton(label)
            link.clicked.connect(lambda checked=False, page=url:
                                 QDesktopServices.openUrl(QUrl(page)))
            form.addRow(link)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Sign in")
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        address = email.text().strip()
        secret = password.text()
        password.clear()
        if not address or not secret:
            self.cloud_status_label.setText("Enter both email and password.")
            return
        self.cloud_status_label.setText("Signing in…")
        self.cloud_sign_in_requested.emit(address, secret)

    def show_account_settings(self) -> None:
        if not self.active_user_id:
            return
        if self.account_settings_dialog is not None:
            self.account_settings_dialog.raise_()
            self.account_settings_dialog.activateWindow()
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Account settings")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(self.account_email or self.active_user_id))
        self.identity_labels = {}
        self.link_buttons = {}
        for provider, label in (("google", "Google"), ("apple", "Apple")):
            row = QHBoxLayout()
            status = QLabel(f"{label}: checking linked status…")
            self.identity_labels[provider] = status
            row.addWidget(status, 1)
            button = QPushButton(f"Link {label}")
            button.setEnabled(False)
            button.clicked.connect(lambda checked=False, name=provider: self.start_oauth(name, True))
            self.link_buttons[provider] = button
            row.addWidget(button)
            layout.addLayout(row)
        self.settings_import_button = QPushButton("Upload local history")
        self.settings_import_button.setEnabled(self.store.unowned_count() > 0)
        self.settings_import_button.clicked.connect(self.import_local_history)
        layout.addWidget(self.settings_import_button)
        refresh = QPushButton("Refresh history")
        refresh.clicked.connect(self.request_sync)
        layout.addWidget(refresh)
        for label, url in self._public_pages():
            link = QPushButton(label)
            link.clicked.connect(lambda checked=False, page=url:
                                 QDesktopServices.openUrl(QUrl(page)))
            layout.addWidget(link)
        self.delete_account_button = QPushButton("Delete account…")
        self.delete_account_button.setToolTip("Permanently delete this account on Linux and iPhone")
        self.delete_account_button.clicked.connect(self.confirm_delete_account)
        layout.addWidget(self.delete_account_button)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.close)
        layout.addWidget(close)
        self.account_settings_dialog = dialog
        dialog.finished.connect(lambda _: setattr(self, "account_settings_dialog", None))
        dialog.show()
        self.cloud_identities_requested.emit()
        self._update_account_settings()

    def _update_account_settings(self) -> None:
        if self.account_settings_dialog is None:
            return
        for provider, label in (("google", "Google"), ("apple", "Apple")):
            linked = self.linked_providers
            state = ("linked" if provider in linked else "not linked") if linked is not None else "unknown"
            unavailable = " (sign-in unavailable)" if not self.provider_status.get(provider) else ""
            self.identity_labels[provider].setText(f"{label}: {state}{unavailable}")
            self.link_buttons[provider].setEnabled(
                bool(self.active_user_id and self.provider_status.get(provider)
                     and linked is not None and provider not in linked and not self.oauth_busy))
            self.link_buttons[provider].setVisible(bool(self.provider_status.get(provider)))
        self.settings_import_button.setEnabled(self.store.unowned_count() > 0)
        self.delete_account_button.setEnabled(
            not self.deletion_busy and self.thread is None and not self.awaiting_recognition_token
        )

    def confirm_delete_account(self) -> None:
        if (not self.active_user_id or self.deletion_busy or
                self.thread is not None or self.awaiting_recognition_token):
            return
        confirmation = QMessageBox(self)
        confirmation.setWindowTitle("Delete Shalinx account")
        confirmation.setText(
            "Permanently delete this account, its linked sign-in identities and cloud song "
            "history across Linux and iPhone? Other devices clear local copies when next online. "
            "This is different from deleting a song or signing out."
        )
        delete_button = confirmation.addButton("Delete account", QMessageBox.ButtonRole.DestructiveRole)
        confirmation.addButton(QMessageBox.StandardButton.Cancel)
        confirmation.exec()
        if confirmation.clickedButton() is not delete_button:
            return
        if self.linked_providers is None:
            self.cloud_status_label.setText("Linked sign-in methods are still loading. Try again shortly.")
            self.cloud_identities_requested.emit()
            return
        choices = []
        if "email" in self.linked_providers:
            choices.append("Email / password")
        if "google" in self.linked_providers and self.provider_status.get("google"):
            choices.append("Google")
        if "apple" in self.linked_providers and self.provider_status.get("apple"):
            choices.append("Apple")
        if not choices:
            self.cloud_status_label.setText("No linked sign-in method is available. Contact support.")
            return
        selection, accepted = QInputDialog.getItem(
            self, "Verify your identity", "Sign in again with a linked method:", choices, 0, False
        )
        if not accepted:
            return
        method = {"Email / password": "email", "Google": "google", "Apple": "apple"}[selection]
        password = ""
        if method == "email":
            password, accepted = QInputDialog.getText(
                self, "Verify password", "Current password:", QLineEdit.EchoMode.Password
            )
            if not accepted or not password:
                return
        self.deletion_busy = True
        self.identify_button.setEnabled(False)
        self._update_account_controls()
        self._update_account_settings()
        self.cloud_status_label.setText("Verifying identity and deleting account…")
        self.cloud_delete_account_requested.emit(method, password)

    @Slot(str, str, str)
    def on_account_deletion_finished(self, user_id: str, outcome: str, message: str) -> None:
        self.deletion_busy = False
        if user_id != self.active_user_id:
            return
        if outcome == "deleted":
            self.active_user_id = None
            self.sync_in_progress = False
            self.account_email = ""
            self.linked_providers = None
            self.deletion_pending = False
            self.allowance_label.clear()
            self.clear_result()
            self.identify_button.setEnabled(True)
            if self.account_settings_dialog is not None:
                self.account_settings_dialog.close()
            self.load_history()
        elif outcome == "pending":
            self.deletion_pending = True
        else:
            self.identify_button.setEnabled(True)
        self._update_account_controls()
        self._update_account_settings()
        self.cloud_status_label.setText(message)

    @Slot(str, object)
    def on_identities_ready(self, user_id: str, providers: set[str] | None) -> None:
        if user_id == self.active_user_id:
            self.linked_providers = providers
            self._update_account_settings()
        elif not user_id and self.active_user_id:
            self.linked_providers = None
            self._update_account_settings()

    @Slot(object)
    def on_providers_ready(self, providers: dict) -> None:
        self.provider_status = providers
        self._update_account_settings()

    def start_oauth(self, provider: str, link: bool) -> None:
        if self.oauth_busy or not self.provider_status.get(provider, False):
            return
        self.oauth_busy = True
        self._update_account_controls()
        self._update_account_settings()
        self.cloud_status_label.setText(f"Opening {provider.title()} sign-in in your browser…")
        self.cloud_oauth_requested.emit(provider, link)

    def cancel_oauth(self) -> None:
        if self.cloud_worker is not None:
            self.cloud_worker.cancel_oauth()

    @Slot(object, str, bool)
    def on_oauth_finished(self, account: Account | None, error: str, link: bool) -> None:
        self.oauth_busy = False
        self._update_account_controls()
        self._update_account_settings()
        if error:
            self.cloud_status_label.setText(error)
        elif link:
            self.cloud_status_label.setText(f"Linked sign-in method to {account.email or account.user_id}.")
            self.linked_providers = None
            self.cloud_identities_requested.emit()
        else:
            self.on_auth_changed(account, "")

    @Slot(object, str)
    def on_auth_changed(self, account: Account | None, error: str) -> None:
        if self.close_when_finished:
            return
        if error:
            self.cloud_status_label.setText(error)
            self._update_account_controls()
            return
        if account is None:
            self.cloud_status_label.setText("Cloud sync is ready. Sign in to start.")
            self._update_account_controls()
            return
        if self.active_user_id != account.user_id and self.account_settings_dialog is not None:
            self.account_settings_dialog.close()
        if self.active_user_id != account.user_id:
            self.deletion_pending = False
            self.identify_button.setEnabled(True)
        self.active_user_id = account.user_id
        self.account_email = account.email
        self.linked_providers = None
        self.allowance_label.clear()
        self.clear_result()
        self._update_account_controls()
        self._update_account_settings()
        self.cloud_status_label.setText(
            "Signed in. Session saved in local credential storage."
            if account.session_saved else "Signed in. Sign in again after restarting this app."
        )
        self.load_history()
        if self.store.unowned_count() and not self.store.was_claim_prompted(account.user_id):
            self.import_local_history(first_sign_in=True)
        self.request_sync()
        self.cloud_policy_status_requested.emit()

    def import_local_history(self, first_sign_in: bool = False) -> None:
        if not self.active_user_id:
            return
        count = self.store.unowned_count()
        if count == 0:
            self._update_account_settings()
            return
        answer = QMessageBox.question(
            self, "Upload existing history",
            f"Upload {count} local recognition(s) to this signed-in account? "
            "They will then appear on your other signed-in devices.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if first_sign_in and answer in (QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No):
            self.store.mark_claim_prompted(self.active_user_id)
        if answer == QMessageBox.StandardButton.Yes:
            claimed = self.store.claim_unowned(self.active_user_id)
            self.load_history()
            self.cloud_status_label.setText(f"Queued {claimed} local recognition(s) for upload.")
            self.request_sync()
        self._update_account_settings()

    def sign_out(self) -> None:
        if not self.active_user_id:
            return
        self.active_user_id = None
        if self.policy_dialog is not None:
            self.policy_dialog.close()
        self.deletion_pending = False
        self.identify_button.setEnabled(True)
        self.sign_out_pending = True
        self.account_email = ""
        self.linked_providers = None
        self.allowance_label.clear()
        self.sync_in_progress = False
        self.clear_result()
        self._update_account_controls()
        if self.account_settings_dialog is not None:
            self.account_settings_dialog.close()
        self.cloud_status_label.setText("Signing out…")
        self.load_history()
        self.cloud_sign_out_requested.emit()

    @Slot(str)
    def on_signed_out(self, warning: str) -> None:
        self.sign_out_pending = False
        self._update_account_controls()
        self.cloud_status_label.setText(warning or "Signed out. Account history is hidden on this device.")

    def request_sync(self) -> None:
        if (not self.active_user_id or self.cloud_worker is None or self.sync_in_progress
                or self.deletion_busy or self.deletion_pending):
            return
        self.sync_in_progress = True
        self.cloud_status_label.setText("Syncing history…")
        self.cloud_sync_requested.emit()

    @Slot(str, object, str)
    def on_sync_finished(self, user_id: str, report: SyncReport | None, error: str) -> None:
        if not self.active_user_id or user_id != self.active_user_id:
            return
        self.sync_in_progress = False
        if error:
            pending = self.store.pending_count(self.active_user_id)
            pending_deletions = len(self.store.pending_deletions(self.active_user_id))
            self.cloud_status_label.setText(
                f"{error} Pending uploads: {pending}; deletions: {pending_deletions}."
            )
            return
        self.load_history()
        self.cloud_status_label.setText(
            f"Synced. Uploaded {report.uploaded}, downloaded {report.downloaded}, "
            f"deleted {report.deleted}; pending {report.pending + report.pending_deletions}."
        )

    @Slot()
    def on_cloud_thread_finished(self) -> None:
        self.cloud_worker = None
        self.cloud_thread = None
        if self.close_when_finished and self.thread is None:
            self.close()

    def show_song(self, song: Song) -> None:
        self.result_label.setText(
            f"{song.title} — {song.artist}\n"
            f"Album: {song.album or 'Unknown'}\n"
            f"Release date: {song.release_date or 'Unknown'}"
        )
        self.result_label.show()
        self.current_link = song.song_link
        self.open_button.setEnabled(self._valid_link(self.current_link))
        self.open_button.setVisible(self.open_button.isEnabled())

    def clear_result(self) -> None:
        self.result_label.clear()
        self.result_label.hide()
        self.current_link = None
        self.open_button.setEnabled(False)
        self.open_button.hide()

    @Slot()
    def select_history_song(self) -> None:
        row = self.history.currentRow()
        if row < 0:
            return
        item = self.history.item(row, 0)
        self.current_link = item.data(Qt.ItemDataRole.UserRole) if item else None
        self.open_button.setEnabled(self._valid_link(self.current_link))
        self.open_button.setVisible(self.open_button.isEnabled())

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
