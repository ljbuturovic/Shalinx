import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from importlib.metadata import version
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QEventLoop, QTimer, Qt, QUrl
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtNetwork import QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QApplication, QCheckBox, QMessageBox, QPushButton, QWidgetAction

from shalinx.artwork import ArtworkLoader
from shalinx.database import HistoryStore
from shalinx.cloud import Account, CloudConfig, PolicyStatus
from shalinx.gui import MainWindow
from shalinx.provider import Song


class FakeProvider:
    def recognize(self, audio_path: Path) -> Song:
        assert audio_path.exists()
        return Song("夜に駆ける", "YOASOBI", "THE BOOK", "2020-01-01",
                    "https://example.com/song", {"result": {"title": "夜に駆ける"}})


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        cloud_config = patch("shalinx.gui.CloudConfig.from_environment", return_value=None)
        cloud_config.start()
        self.addCleanup(cloud_config.stop)

    def test_policy_confirmation_requires_all_three_checks(self):
        with tempfile.TemporaryDirectory() as folder:
            window = MainWindow(HistoryStore(Path(folder) / "history.sqlite3"), FakeProvider())
            window.active_user_id = "account-a"
            versions = []
            window.cloud_accept_policy_requested.connect(versions.append)
            window.on_policy_status_ready("account-a", PolicyStatus("2026-11-27", False, False), "")
            dialog = window.policy_dialog
            self.assertIsNotNone(dialog)
            checks = dialog.findChildren(QCheckBox)
            self.assertEqual(len(checks), 3)
            confirm = next(button for button in dialog.findChildren(QPushButton)
                           if button.text() == "Confirm for this account")
            self.assertFalse(confirm.isEnabled())
            checks[0].setChecked(True)
            checks[1].setChecked(True)
            self.assertFalse(confirm.isEnabled())
            checks[2].setChecked(True)
            self.assertTrue(confirm.isEnabled())
            confirm.click()
            self.assertEqual(versions, ["2026-11-27"])
            dialog.close()
            window.close()

    def test_background_recognition_saves_history_and_removes_temp_file(self):
        captured = []

        def fake_capture(path, progress):
            captured.append(path)
            path.write_bytes(b"audio")
            progress(10)

        with tempfile.TemporaryDirectory() as folder:
            window = MainWindow(HistoryStore(Path(folder) / "history.sqlite3"), FakeProvider())
            loop = QEventLoop()
            timer = QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(loop.quit)
            with patch("shalinx.gui.capture_desktop_audio", fake_capture):
                window.identify()
                self.assertFalse(window.identify_button.isEnabled())
                window.thread.finished.connect(loop.quit)
                timer.start(3000)
                loop.exec()
            timer.stop()
            self.assertIsNone(window.thread)
            self.assertEqual(window.history.rowCount(), 1)
            self.assertIn("夜に駆ける", window.result_label.text())
            self.assertFalse(window.result_label.isHidden())
            self.assertTrue(window.open_button.isEnabled())
            self.assertEqual(len(captured), 1)
            self.assertFalse(captured[0].exists())
            window.close()

    def test_trash_button_deletes_only_its_row_after_confirmation(self):
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / "history.sqlite3")
            store.add(Song("First", "Artist A", None, None, None, {}))
            store.add(Song("Second", "Artist B", None, None, None, {}))
            window = MainWindow(store, FakeProvider())
            self.assertEqual(window.history.rowCount(), 2)
            self.assertEqual(window.history_heading.text(), "History (2 songs)")
            button = window.history.cellWidget(0, 5)
            self.assertFalse(button.icon().isNull())

            with patch("shalinx.gui.QMessageBox.question", return_value=QMessageBox.StandardButton.Cancel):
                button.click()
            self.assertEqual([row["title"] for row in store.recent()], ["Second", "First"])

            with patch("shalinx.gui.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
                button.click()
            self.assertEqual([row["title"] for row in store.recent()], ["First"])
            self.assertEqual(window.history.rowCount(), 1)
            self.assertEqual(window.history_heading.text(), "History (1 song)")
            window.close()

    def test_sorting_keeps_delete_action_on_its_song(self):
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / "history.sqlite3")
            store.add(Song("Alpha", "Artist", None, None, None, {}))
            store.add(Song("Zulu", "Artist", None, None, None, {}))
            window = MainWindow(store, FakeProvider())
            window.history.sortItems(1, Qt.SortOrder.DescendingOrder)
            self.assertEqual(window.history.item(0, 1).text(), "Zulu")
            with patch("shalinx.gui.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
                window.history.cellWidget(0, 5).click()
            self.assertEqual([row["title"] for row in store.recent()], ["Alpha"])
            window.close()

    def test_release_date_sorts_as_date_and_survives_refresh(self):
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / "history.sqlite3")
            for title, released in (("February", "2020-2-1"),
                                    ("October", "2020-10-01"),
                                    ("Year", "2019"),
                                    ("Unknown", None)):
                store.add(Song(title, "Artist", None, released, None, {}))
            window = MainWindow(store, FakeProvider())
            window.history.sortItems(4, Qt.SortOrder.AscendingOrder)
            self.assertEqual([window.history.item(row, 1).text()
                              for row in range(window.history.rowCount())],
                             ["Unknown", "Year", "February", "October"])
            window.history.sortItems(4, Qt.SortOrder.DescendingOrder)
            window.load_history()
            self.assertEqual([window.history.item(row, 1).text()
                              for row in range(window.history.rowCount())],
                             ["October", "February", "Year", "Unknown"])
            window.close()

    def test_history_requests_and_displays_audd_cover(self):
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / "history.sqlite3")
            store.add(Song("Track", "Artist", None, None, "https://lis.tn/Track", {}))
            with patch("shalinx.gui.ArtworkLoader.fetch", autospec=True) as fetch:
                window = MainWindow(store, FakeProvider())
            fetch.assert_called_once_with(window.artwork, "https://lis.tn/Track?thumb")
            item = window.history.item(0, 1)
            placeholder_key = item.icon().cacheKey()
            cover = QPixmap(32, 32)
            cover.fill(QColor("red"))
            window.on_artwork_loaded("https://lis.tn/Track?thumb", cover)
            self.assertNotEqual(item.icon().cacheKey(), placeholder_key)
            window.close()

    def test_artwork_requests_are_serialized(self):
        loader = ArtworkLoader()
        urls = [f"https://lis.tn/track-{index}?thumb" for index in range(3)]

        def failed_reply(url):
            reply = Mock()
            reply.request.return_value = QNetworkRequest(QUrl(url))
            reply.error.return_value = QNetworkReply.NetworkError.ContentNotFoundError
            return reply

        with patch.object(loader.manager, "get") as get, patch(
            "shalinx.artwork.QTimer.singleShot", side_effect=lambda _delay, callback: callback()
        ):
            for url in urls:
                loader.fetch(url)
            loader.fetch(urls[1])
            self.assertEqual(get.call_count, 1)
            self.assertEqual(get.call_args.args[0].transferTimeout(), 10_000)
            loader._on_finished(failed_reply(urls[0]))
            self.assertEqual(get.call_count, 2)
            loader._on_finished(failed_reply(urls[1]))
            self.assertEqual(get.call_count, 3)
            loader._on_finished(failed_reply(urls[2]))
            self.assertFalse(loader.pending)
            self.assertFalse(loader.active)

    def test_history_and_result_are_isolated_on_sign_out(self):
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / "history.sqlite3")
            store.add(Song("Local", "Artist", None, None, None, {}))
            store.add(Song("Account A", "Artist", None, None, None, {}), "account-a")
            store.add(Song("Account B", "Artist", None, None, None, {}), "account-b")
            window = MainWindow(store, FakeProvider())
            self.assertEqual(window.history.item(0, 1).text(), "Local")
            self.assertEqual(window.history_heading.text(), "History (1 song)")
            self.assertTrue(window.result_label.isHidden())
            self.assertFalse(window.windowIcon().isNull())
            self.assertFalse(window.brand_icon_label.pixmap().isNull())
            with patch("shalinx.gui.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
                window.on_auth_changed(Account("account-a", "a@example.com", False), "")
            self.assertEqual(window.history.rowCount(), 1)
            self.assertEqual(window.history.item(0, 1).text(), "Account A")
            self.assertEqual(window.history_heading.text(), "History (1 song)")
            window.show_song(Song("Account A", "Artist", None, None, "https://example.com", {}))
            window.sign_out()
            self.assertEqual(window.history.item(0, 1).text(), "Local")
            self.assertEqual(window.history_heading.text(), "History (1 song)")
            self.assertEqual(window.result_label.text(), "")
            self.assertTrue(window.result_label.isHidden())
            self.assertFalse(window.open_button.isEnabled())
            window.close()

    def test_recording_keeps_owner_when_account_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / "history.sqlite3")
            window = MainWindow(store, FakeProvider())
            window.recognition_user_id = "account-a"
            window.on_completed(Song("Private", "Artist", None, None, None, {}), "")
            self.assertEqual([row["title"] for row in store.recent("account-a")], ["Private"])
            self.assertEqual(window.result_label.text(), "")
            self.assertTrue(window.result_label.isHidden())
            window.close()

    def test_hosted_recognition_requires_sign_in_without_a_client_audd_token(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict("os.environ", {"SHALINX_RECOGNITION_MODE": "", "AUDD_API_TOKEN": ""}):
                window = MainWindow(HistoryStore(Path(folder) / "history.sqlite3"))
            self.assertEqual(window.windowTitle(), f"Shalinx {version('shalinx')}")
            self.assertEqual(window.version_label.text(), f"v{version('shalinx')}")
            window.cloud_config = CloudConfig("https://example.supabase.co", "public-key")
            with patch.object(window, "show_sign_in_options") as show_options:
                window.identify()
            show_options.assert_called_once_with()
            self.assertIsNone(window.thread)
            window.close()

    def test_account_entry_changes_with_authentication(self):
        with tempfile.TemporaryDirectory() as folder:
            window = MainWindow(HistoryStore(Path(folder) / "history.sqlite3"), FakeProvider())
            self.assertEqual(window.account_button.text(), "Account")
            self.assertFalse(window.account_button.isEnabled())
            self.assertTrue(window.sign_out_button.isHidden())
            self.assertFalse(window.sign_in_button.isHidden())
            window.cloud_config = CloudConfig("https://example.supabase.co", "public-key")
            window.on_providers_ready({"google": True, "apple": False})
            menu = window.sign_in_menu()
            self.assertEqual([action.text() for action in menu.actions() if action.text()],
                             ["Sign in or create an account.", "Apple sign-in unavailable",
                              "Sign in with Google", "Sign in with provided credentials.",
                              "Sign in with email",
                              "Privacy Policy", "Terms of Use", "Support"])
            notes = [action.defaultWidget().text() for action in menu.actions()
                     if isinstance(action, QWidgetAction)]
            self.assertEqual(notes, [
                "New accounts are created automatically when you sign in with Apple or Google.",
                "For users who have been issued an email and password by the Shalinx administrator.",
            ])
            self.assertFalse(menu.actions()[1].isEnabled())
            window.on_auth_changed(Account("account-a", "a@example.com", False), "")
            self.assertEqual(window.account_button.text(), "Account")
            self.assertTrue(window.sign_in_button.isHidden())
            self.assertFalse(window.sign_out_button.isHidden())
            self.assertEqual([action.text() for action in window.account_menu().actions()],
                             ["Signed in as a@example.com", "", "Linked identities",
                              "Review age and terms", "Refresh history"])
            window.show_account_settings()
            self.assertFalse(window.link_buttons["google"].isEnabled())
            window.on_identities_ready("account-a", {"email"})
            self.assertTrue(window.link_buttons["google"].isEnabled())
            self.assertFalse(window.link_buttons["apple"].isVisible())
            window.account_settings_dialog.close()
            window.close()

    def test_account_settings_keep_migration_explicit_and_history_isolated(self):
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / "history.sqlite3")
            store.add(Song("Local", "Artist", None, None, None, {}))
            store.add(Song("Only A", "Artist", None, None, None, {}), "account-a")
            store.add(Song("Only B", "Artist", None, None, None, {}), "account-b")
            window = MainWindow(store, FakeProvider())
            with patch("shalinx.gui.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
                window.on_auth_changed(Account("account-a", "a@example.com", False), "")
            window.show_account_settings()
            self.assertTrue(window.settings_import_button.isEnabled())
            account_actions = [action.text() for action in window.account_menu().actions()]
            self.assertIn("Upload local history", account_actions)
            self.assertNotIn("Delete account", account_actions)
            self.assertEqual([window.history.item(0, 1).text()], ["Only A"])
            window.account_settings_dialog.close()
            with patch("shalinx.gui.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
                window.on_auth_changed(Account("account-b", "b@example.com", False), "")
            self.assertEqual([window.history.item(0, 1).text()], ["Only B"])
            self.assertEqual(store.unowned_count(), 1)
            window.close()

    def test_allowance_lives_in_status_bar_and_is_cleared_on_sign_out(self):
        with tempfile.TemporaryDirectory() as folder:
            window = MainWindow(HistoryStore(Path(folder) / "history.sqlite3"), FakeProvider())
            window.on_auth_changed(Account("account-a", "a@example.com", False), "")
            window.recognition_user_id = "account-a"
            window.on_completed(None, "", 29)
            self.assertEqual(window.allowance_label.text(), "Monthly left: 29")
            window.sign_out()
            self.assertEqual(window.allowance_label.text(), "")
            window.close()


if __name__ == "__main__":
    unittest.main()
