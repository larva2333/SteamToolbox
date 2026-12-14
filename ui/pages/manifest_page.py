import webbrowser

from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from config import config
from services.manifest_service import manifest_controller
from ui.widgets import StatusBadge


class ManifestPage(QWidget):
    log_signal = pyqtSignal(str)
    state_signal = pyqtSignal(bool)
    toast_signal = pyqtSignal(str, str)

    def __init__(self) -> None:
        super().__init__()
        self._init_ui()
        self.log_signal.connect(self.log_box.appendPlainText)
        self.state_signal.connect(self._update_state)

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(16)

        card = QFrame()
        card.setObjectName("Card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(18, 16, 18, 16)
        cl.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("Steam 清单实时捕获与下载器")
        title.setObjectName("SectionTitle")
        header.addWidget(title)
        self.status_badge = StatusBadge("未运行", "#64748B")
        header.addWidget(self.status_badge)
        header.addStretch()

        get_key_btn = QPushButton("前往获取 API Key")
        get_key_btn.clicked.connect(lambda: webbrowser.open("https://manifesthub1.filegear-sg.me/"))
        header.addWidget(get_key_btn)

        backup_key_btn = QPushButton("备用线路 2")
        backup_key_btn.setToolTip("主线路不可用时点击备用线路：manifesthub2")
        backup_key_btn.clicked.connect(lambda: webbrowser.open("https://manifesthub2.filegear-sg.me/"))
        header.addWidget(backup_key_btn)
        cl.addLayout(header)

        desc = QLabel(
            "使用说明：1. 填写 ManifestHub API Key  2. 点击启动监控  3. 确保 Steam 以 -dev -console 参数启动并在 Steam 中开始下载游戏，工具将自动捕获并保存清单到 depotcache。"
        )
        desc.setObjectName("MutedText")
        desc.setWordWrap(True)
        cl.addWidget(desc)

        key_row = QHBoxLayout()
        key_row.setSpacing(10)
        self.api_key_input = QLineEdit(config.data.get("manifesthub_api_key", ""))
        self.api_key_input.setPlaceholderText("输入 ManifestHub API Key...")
        self.api_key_input.textChanged.connect(self._save_key)
        key_row.addWidget(self.api_key_input, 1)

        self.start_btn = QPushButton("启动监控")
        self.start_btn.setObjectName("SuccessButton")
        self.start_btn.clicked.connect(self._toggle)
        key_row.addWidget(self.start_btn)

        clear_log_btn = QPushButton("清空日志")
        clear_log_btn.clicked.connect(lambda: self.log_box.clear())
        key_row.addWidget(clear_log_btn)
        cl.addLayout(key_row)

        root.addWidget(card)

        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setPlaceholderText("监控日志将在此处实时输出...")
        self.log_box.setStyleSheet("font-family: 'Consolas', monospace; font-size: 12.5px; line-height: 1.5;")
        root.addWidget(self.log_box, 1)

    def _save_key(self, val: str) -> None:
        config.data["manifesthub_api_key"] = val.strip()
        config.save()

    def _toggle(self) -> None:
        if manifest_controller.running:
            manifest_controller.stop()
            self.toast_signal.emit("正在停止清单监控...", "info")
        else:
            ok, msg = manifest_controller.start(
                self.api_key_input.text(),
                log_cb=lambda m: self.log_signal.emit(m),
                state_cb=lambda r: self.state_signal.emit(r),
            )
            self.toast_signal.emit(msg, "success" if ok else "warning")

    def _update_state(self, running: bool) -> None:
        if running:
            self.status_badge.set_badge("监控中", "#10B981")
            self.start_btn.setText("停止监控")
            self.start_btn.setObjectName("DangerButton")
        else:
            self.status_badge.set_badge("未运行", "#64748B")
            self.start_btn.setText("启动监控")
            self.start_btn.setObjectName("SuccessButton")
        self.start_btn.style().unpolish(self.start_btn)
        self.start_btn.style().polish(self.start_btn)
