import ctypes
import faulthandler
import sys
import traceback

from PyQt5.QtCore import Qt, QThreadPool
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QApplication

from config import ASSETS_DIR, DEFAULT_DATA_DIR
from ui.main_window import MainWindow
from ui.theme import build_stylesheet


def _setup_logging() -> None:
    DEFAULT_DATA_DIR.mkdir(parents=True, exist_ok=True)
    log_path = DEFAULT_DATA_DIR / "app.log"
    if sys.stdout is None:
        sys.stdout = open(log_path, "a", encoding="utf-8", buffering=1)
    if sys.stderr is None:
        sys.stderr = open(log_path, "a", encoding="utf-8", buffering=1)
    try:
        faulthandler.enable(file=sys.stderr)
    except Exception:
        pass

    def _excepthook(exc_type, exc_value, exc_tb):
        with open(DEFAULT_DATA_DIR / "crash.log", "a", encoding="utf-8") as f:
            f.write("".join(traceback.format_exception(exc_type, exc_value, exc_tb)) + "\n")
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = _excepthook


def main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] == "--player-worker":
        from ui.player_worker import main as worker_main
        sys.argv = [sys.argv[0]] + sys.argv[2:]
        worker_main()
        return 0
    _setup_logging()
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SteamToolbox.Modern.App.1.0")
    except Exception:
        pass
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    app.setApplicationName("SteamToolbox")
    ico_path = ASSETS_DIR / "app_anime.ico"
    if not ico_path.is_file():
        ico_path = ASSETS_DIR / "app.ico"
    if ico_path.is_file():
        app.setWindowIcon(QIcon(str(ico_path)))
    app.setStyleSheet(build_stylesheet())
    app.aboutToQuit.connect(lambda: QThreadPool.globalInstance().waitForDone(2000))

    win = MainWindow()
    win.show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
