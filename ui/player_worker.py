import json
import sys
import time
from pathlib import Path

import requests
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QApplication, QVBoxLayout, QWidget

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from ui.webview_player import WebViewVideoWidget


class FloatingPlayerWindow(QWidget):
    """运行在独立子进程中的无边框视频播放窗口，物理隔离主界面消息循环，杜绝跨进程卡死。"""

    def __init__(self, port: int, x: int, y: int, w: int, h: int, init_idx: int, init_url: str, init_thumb: str) -> None:
        super().__init__()
        self.port = port
        self.base_url = f"http://127.0.0.1:{port}"
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating, False)
        self.setStyleSheet("background-color: #090C12;")
        self.setGeometry(x, y, max(320, w), max(240, h))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.wv = WebViewVideoWidget(port=port)
        self.wv.wheel_scrolled.connect(self._on_wheel)
        lay.addWidget(self.wv)

        self.wv.open_slot(init_idx, init_url, init_thumb)

        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._poll_cmds)
        self._poll_timer.start(60)
        self._last_ok = time.monotonic()

    def _on_wheel(self, dy: int) -> None:
        try:
            requests.post(f"{self.base_url}/event", json={"type": "wheel", "dy": dy}, timeout=0.5)
        except Exception:
            pass

    def _poll_cmds(self) -> None:
        try:
            r = requests.get(f"{self.base_url}/cmd_pull", timeout=0.5)
            if r.status_code != 200:
                return
            self._last_ok = time.monotonic()
            cmds = r.json() or []
            for c in cmds:
                op = c.get("op")
                if op == "quit":
                    self._shutdown_and_exit()
                    return
                elif op == "hide":
                    self.wv.pause_video()
                    self.hide()
                elif op == "show":
                    self.show()
                    self.raise_()
                elif op == "geom":
                    self.setGeometry(int(c["x"]), int(c["y"]), max(320, int(c["w"])), max(240, int(c["h"])))
                elif op == "open":
                    if not self.isVisible():
                        self.show()
                        self.raise_()
                    self.wv.open_slot(int(c["idx"]), c.get("url", ""), c.get("thumb", ""))
                elif op == "toggle":
                    self.wv.toggle_play()
        except Exception:
            # 主进程若已退出，子进程自动清理退出
            if time.monotonic() - self._last_ok > 3.0:
                self._shutdown_and_exit()

    def _shutdown_and_exit(self) -> None:
        self._poll_timer.stop()
        self.hide()
        self.wv.shutdown()
        QApplication.quit()


def main() -> None:
    if len(sys.argv) < 9:
        return
    port = int(sys.argv[1])
    x, y, w, h = int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
    init_idx = int(sys.argv[6])
    init_url = sys.argv[7]
    init_thumb = sys.argv[8]

    app = QApplication(sys.argv)
    win = FloatingPlayerWindow(port, x, y, w, h, init_idx, init_url, init_thumb)
    win.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
