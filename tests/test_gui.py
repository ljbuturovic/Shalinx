import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QApplication, QMessageBox

from shalinx.database import HistoryStore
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
            button = window.history.cellWidget(0, 5)
            self.assertFalse(button.icon().isNull())

            with patch("shalinx.gui.QMessageBox.question", return_value=QMessageBox.StandardButton.Cancel):
                button.click()
            self.assertEqual([row["title"] for row in store.recent()], ["Second", "First"])

            with patch("shalinx.gui.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
                button.click()
            self.assertEqual([row["title"] for row in store.recent()], ["First"])
            self.assertEqual(window.history.rowCount(), 1)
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


if __name__ == "__main__":
    unittest.main()
