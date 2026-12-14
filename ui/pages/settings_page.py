import os
import shutil
from pathlib import Path

from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from config import DEFAULT_KEYS_DIR, TRAINER_DIR, WALLPAPER_CACHE_DIR, config, detect_steam_path
from services.settings_service import (
    clear_cache,
    download_keys_and_tokens,
    download_steamtools_kernel,
    get_cache_stats,
)
from ui.widgets import run_async


class SettingsPage(QWidget):
    toast_signal = pyqtSignal(str, str)
    log_signal = pyqtSignal(str)
    progress_signal = pyqtSignal(int, str)
    wallpaper_changed = pyqtSignal()
    status_changed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._init_ui()
        self.log_signal.connect(self.log_box.appendPlainText)
        self.progress_signal.connect(self._on_progress)
        self._refresh_cache_label()

    def _init_ui(self) -> None:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        container = QWidget()
        root = QVBoxLayout(container)
        root.setContentsMargins(24, 20, 24, 24)
        root.setSpacing(16)
        scroll.setWidget(container)

        # 1. 路径配置（默认与安装目录在一起，支持自定义，不写死桌面）
        path_card = QFrame()
        path_card.setObjectName("Card")
        pl = QVBoxLayout(path_card)
        pl.setContentsMargins(18, 16, 18, 16)
        pl.setSpacing(12)

        t1 = QLabel("路径与配置管理（默认保存在程序安装目录下，可自由更改）")
        t1.setObjectName("SectionTitle")
        pl.addWidget(t1)

        # Steam 路径
        self.steam_edit = self._add_path_row(
            pl,
            "Steam 安装路径",
            config.steam_path,
            self._browse_steam,
            extra_btn=("自动检测", self._auto_detect_steam),
        )
        # 密钥/配置路径
        self.keys_edit = self._add_path_row(
            pl,
            "密钥与配置文件路径 (depotkeys.json)",
            str(config.keys_dir),
            self._browse_keys,
            extra_btn=("恢复默认", self._reset_keys_dir),
        )
        # 修改器路径
        self.trainer_edit = self._add_path_row(
            pl,
            "修改器存储路径",
            str(config.trainer_dir),
            self._browse_trainer,
            extra_btn=("恢复默认", self._reset_trainer_dir),
        )
        root.addWidget(path_card)

        # 2. 密钥与内核下载
        dl_card = QFrame()
        dl_card.setObjectName("Card")
        dl = QVBoxLayout(dl_card)
        dl.setContentsMargins(18, 16, 18, 16)
        dl.setSpacing(12)

        t2 = QLabel("密钥数据与 Steamtools 内核管理（仅手动触发，无后台自动更新）")
        t2.setObjectName("SectionTitle")
        dl.addWidget(t2)

        self.keys_target_lbl = QLabel(f"当前密钥/Token 下载保存位置：{config.keys_dir}")
        self.keys_target_lbl.setObjectName("MutedText")
        dl.addWidget(self.keys_target_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.dl_keys_btn = QPushButton("手动下载 / 更新密钥与 Token")
        self.dl_keys_btn.setObjectName("PrimaryButton")
        self.dl_keys_btn.clicked.connect(self._download_keys)

        open_keys_btn = QPushButton("打开密钥文件夹")
        open_keys_btn.clicked.connect(self._open_keys_dir)

        self.dl_kernel_btn = QPushButton("下载 / 安装 Steamtools 内核 (xinput1_4.dll)")
        self.dl_kernel_btn.setObjectName("SuccessButton")
        self.dl_kernel_btn.clicked.connect(self._download_kernel)

        btn_row.addWidget(self.dl_keys_btn)
        btn_row.addWidget(open_keys_btn)
        btn_row.addWidget(self.dl_kernel_btn)
        btn_row.addStretch()
        dl.addLayout(btn_row)

        self.dl_status_lbl = QLabel("就绪")
        self.dl_status_lbl.setObjectName("MutedText")
        self.dl_status_lbl.hide()
        dl.addWidget(self.dl_status_lbl)

        self.dl_progress = QProgressBar()
        self.dl_progress.setRange(0, 100)
        self.dl_progress.setValue(0)
        self.dl_progress.hide()
        dl.addWidget(self.dl_progress)

        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumHeight(130)
        self.log_box.setPlaceholderText("下载与安装日志...")
        self.log_box.setStyleSheet("font-family: Consolas, monospace; font-size: 12px;")
        dl.addWidget(self.log_box)
        root.addWidget(dl_card)

        # 3. 外观与缓存
        ui_card = QFrame()
        ui_card.setObjectName("Card")
        ul = QVBoxLayout(ui_card)
        ul.setContentsMargins(18, 16, 18, 16)
        ul.setSpacing(12)

        t3 = QLabel("个性化外观与缓存清理")
        t3.setObjectName("SectionTitle")
        ul.addWidget(t3)

        wp_row = QHBoxLayout()
        wp_btn = QPushButton("选择背景壁纸")
        wp_btn.clicked.connect(self._pick_wallpaper)
        clear_wp_btn = QPushButton("清除壁纸")
        clear_wp_btn.clicked.connect(self._clear_wallpaper)
        wp_row.addWidget(wp_btn)
        wp_row.addWidget(clear_wp_btn)
        wp_row.addStretch()
        ul.addLayout(wp_row)

        cache_row = QHBoxLayout()
        self.cache_lbl = QLabel("缓存统计中...")
        self.cache_lbl.setObjectName("MutedText")
        clear_img_btn = QPushButton("清理封面图片缓存")
        clear_img_btn.setObjectName("DangerButton")
        clear_img_btn.clicked.connect(self._clear_images)
        cache_row.addWidget(self.cache_lbl, 1)
        cache_row.addWidget(clear_img_btn)
        ul.addLayout(cache_row)

        root.addWidget(ui_card)
        root.addStretch()

    def _add_path_row(self, parent_layout, label_text: str, init_val: str, browse_cb, extra_btn=None) -> QLineEdit:
        lbl = QLabel(label_text)
        lbl.setObjectName("MutedText")
        parent_layout.addWidget(lbl)

        row = QHBoxLayout()
        row.setSpacing(8)
        edit = QLineEdit(init_val)
        edit.setReadOnly(True)
        row.addWidget(edit, 1)

        browse = QPushButton("浏览...")
        browse.clicked.connect(browse_cb)
        row.addWidget(browse)

        if extra_btn:
            eb = QPushButton(extra_btn[0])
            eb.setFixedWidth(96)
            eb.clicked.connect(extra_btn[1])
            row.addWidget(eb)

        parent_layout.addLayout(row)
        return edit

    def _browse_steam(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "选择 Steam 安装目录", config.steam_path)
        if d:
            config.steam_path = d
            self.steam_edit.setText(config.steam_path)
            self.status_changed.emit()
            self.toast_signal.emit("Steam 路径已更新", "success")

    def _auto_detect_steam(self) -> None:
        found = detect_steam_path()
        if found:
            config.steam_path = found
            self.steam_edit.setText(found)
            self.status_changed.emit()
            self.toast_signal.emit(f"已检测到 Steam: {found}", "success")
        else:
            self.toast_signal.emit("未能从注册表检测到 Steam，请手动选择", "warning")

    def _browse_keys(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "选择密钥与配置文件目录", str(config.keys_dir))
        if d:
            config.keys_dir = d
            self.keys_edit.setText(str(config.keys_dir))
            self.keys_target_lbl.setText(f"当前密钥/Token 下载保存位置：{config.keys_dir}")
            self.status_changed.emit()
            self.toast_signal.emit("密钥路径已更新", "success")

    def _reset_keys_dir(self) -> None:
        config.keys_dir = str(DEFAULT_KEYS_DIR)
        self.keys_edit.setText(str(config.keys_dir))
        self.keys_target_lbl.setText(f"当前密钥/Token 下载保存位置：{config.keys_dir}")
        self.status_changed.emit()
        self.toast_signal.emit("已恢复密钥路径到程序安装目录", "info")

    def _open_keys_dir(self) -> None:
        config.keys_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(config.keys_dir))

    def _browse_trainer(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "选择修改器存储目录", str(config.trainer_dir))
        if d:
            config.trainer_dir = d
            self.trainer_edit.setText(str(config.trainer_dir))
            self.toast_signal.emit("修改器存储路径已更新", "success")

    def _reset_trainer_dir(self) -> None:
        config.trainer_dir = str(TRAINER_DIR)
        self.trainer_edit.setText(str(config.trainer_dir))
        self.toast_signal.emit("已恢复修改器路径到程序安装目录", "info")

    def _on_progress(self, pct: int, text: str) -> None:
        self.dl_status_lbl.show()
        self.dl_progress.show()
        self.dl_status_lbl.setText(text)
        if pct > 0:
            self.dl_progress.setRange(0, 100)
            self.dl_progress.setValue(pct)
        else:
            self.dl_progress.setRange(0, 0)

    def _download_keys(self) -> None:
        self.dl_keys_btn.setEnabled(False)
        self._on_progress(0, "准备下载密钥与 Token...")
        self.log_signal.emit(f"--- 开始下载密钥与 Token -> {config.keys_dir} ---")

        def _done(res):
            self.dl_keys_btn.setEnabled(True)
            ok, msg = res
            self._on_progress(100, msg if ok else f"失败: {msg}")
            self.status_changed.emit()
            short_msg = (
                "当前密钥与 Token 已是最新"
                if "已是最新" in msg
                else ("密钥与 Token 更新完成" if ok else msg)
            )
            self.toast_signal.emit(short_msg, "success" if ok else "error")

        def _err(e):
            self.dl_keys_btn.setEnabled(True)
            self._on_progress(0, f"下载异常: {e}")
            self.toast_signal.emit(f"下载异常: {e}", "error")

        run_async(
            lambda: download_keys_and_tokens(
                lambda m: self.log_signal.emit(m),
                progress_cb=lambda p, t: self.progress_signal.emit(p, t),
            ),
            on_success=_done,
            on_error=_err,
        )

    def _download_kernel(self) -> None:
        self.dl_kernel_btn.setEnabled(False)
        self._on_progress(0, "准备下载 Steamtools 内核...")
        self.log_signal.emit("--- 开始下载 Steamtools 内核 ---")

        def _done(res):
            self.dl_kernel_btn.setEnabled(True)
            ok, msg = res
            self._on_progress(100, msg if ok else f"失败: {msg}")
            self.status_changed.emit()
            short_msg = (
                "当前密钥与 Token 已是最新"
                if "已是最新" in msg
                else ("密钥与 Token 更新完成" if ok else msg)
            )
            self.toast_signal.emit(short_msg, "success" if ok else "error")

        def _err(e):
            self.dl_kernel_btn.setEnabled(True)
            self._on_progress(0, f"内核安装异常: {e}")
            self.toast_signal.emit(f"内核安装异常: {e}", "error")

        run_async(
            lambda: download_steamtools_kernel(
                lambda m: self.log_signal.emit(m),
                progress_cb=lambda p, t: self.progress_signal.emit(p, t),
            ),
            on_success=_done,
            on_error=_err,
        )

    def _pick_wallpaper(self) -> None:
        fp, _ = QFileDialog.getOpenFileName(self, "选择背景图片", "", "Images (*.png *.jpg *.jpeg *.webp)")
        if fp:
            dst = WALLPAPER_CACHE_DIR / Path(fp).name
            shutil.copy2(fp, dst)
            config.data["wallpaper_path"] = str(dst)
            config.save()
            self.wallpaper_changed.emit()
            self._refresh_cache_label()
            self.toast_signal.emit("背景壁纸已应用", "success")

    def _clear_wallpaper(self) -> None:
        config.data["wallpaper_path"] = ""
        config.save()
        self.wallpaper_changed.emit()
        self.toast_signal.emit("已清除背景壁纸", "info")

    def _clear_images(self) -> None:
        clear_cache(clear_images=True, clear_wallpapers=False)
        self._refresh_cache_label()
        self.toast_signal.emit("封面图片缓存已清理", "success")

    def _refresh_cache_label(self) -> None:
        stats = get_cache_stats()
        ic, isz = stats["images"]
        wc, wsz = stats["wallpapers"]
        self.cache_lbl.setText(
            f"封面缓存: {ic} 个 ({isz / 1024 / 1024:.2f} MB)  |  壁纸缓存: {wc} 个 ({wsz / 1024 / 1024:.2f} MB)"
        )
