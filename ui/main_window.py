import sys
from pathlib import Path

from PyQt5.QtCore import QPoint, QProcess, QRectF, QThreadPool, Qt
from PyQt5.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPolygonF, QPixmap
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from config import ASSETS_DIR, config
from services.steam_service import (
    check_steamtools_kernel,
    get_steamtools_status,
    restart_steam,
    set_steamtools_status,
)
from ui.pages.home_page import HomePage
from ui.pages.library_page import LibraryPage
from ui.pages.manifest_page import ManifestPage
from ui.pages.settings_page import SettingsPage
from ui.pages.tools_page import ToolsPage
from ui.pages.trainer_page import TrainerPage
from ui.widgets import StatusBadge, ToastOverlay, run_async


class WallpaperContainer(QWidget):
    """支持自定义半透明壁纸的根容器。"""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("RootContainer")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._pixmap = None
        self.reload_wallpaper()

    def reload_wallpaper(self) -> None:
        wp = config.data.get("wallpaper_path", "")
        if wp and Path(wp).is_file():
            self._pixmap = QPixmap(wp)
        else:
            self._pixmap = None
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        path = QPainterPath()
        radius = 0.0 if (self.window() and self.window().isMaximized()) else 14.0
        path.addRoundedRect(QRectF(self.rect()), radius, radius)
        painter.setClipPath(path)
        painter.fillRect(self.rect(), QColor("#10131A"))
        if self._pixmap and not self._pixmap.isNull():
            painter.setOpacity(float(config.data.get("wallpaper_opacity", 0.14)))
            scaled = self._pixmap.scaled(self.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            x = (self.width() - scaled.width()) // 2
            y = (self.height() - scaled.height()) // 2
            painter.drawPixmap(x, y, scaled)
        painter.setOpacity(1.0)
        if radius > 0:
            painter.setPen(QPen(QColor("#262E3F"), 1.5))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)


class WindowControlButton(QPushButton):
    """矢量绘制窗口控制按钮（最小化/最大化/关闭），保证像素级等大居中对齐。"""

    def __init__(self, kind: str, parent=None) -> None:
        super().__init__("", parent)
        self.kind = kind  # "min" | "max" | "restore" | "close"
        self.setFixedSize(38, 28)
        self.setObjectName("TitleCloseBtn" if kind == "close" else "TitleWinBtn")

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        color = QColor("#FFFFFF") if (self.kind == "close" and self.underMouse()) else (
            QColor("#F8FAFC") if self.underMouse() else QColor("#94A3B8")
        )
        pen = QPen(color, 1.5)
        painter.setPen(pen)

        cx, cy = self.width() // 2, self.height() // 2
        if self.kind == "restart":
            # 绘制标准圆形刷新/重启箭头（270° 圆弧 + 实心三角箭头）
            r = 5.5
            painter.drawArc(QRectF(cx - r, cy - r, r * 2, r * 2), 45 * 16, 275 * 16)
            painter.setBrush(color)
            painter.setPen(Qt.NoPen)
            arrow = QPolygonF([
                QPoint(cx + 5, cy - 2),
                QPoint(cx + 5, cy - 7),
                QPoint(cx + 1, cy - 4),
            ])
            painter.drawPolygon(arrow)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(pen)
        elif self.kind == "min":
            painter.drawLine(cx - 5, cy, cx + 5, cy)
        elif self.kind == "max":
            painter.drawRect(cx - 5, cy - 5, 10, 10)
        elif self.kind == "restore":
            painter.drawRect(cx - 5, cy - 3, 8, 8)
            painter.drawLine(cx - 3, cy - 5, cx + 5, cy - 5)
            painter.drawLine(cx + 5, cy - 5, cx + 5, cy + 3)
        elif self.kind == "close":
            painter.drawLine(cx - 5, cy - 5, cx + 5, cy + 5)
            painter.drawLine(cx + 5, cy - 5, cx - 5, cy + 5)


class CustomTitleBar(QFrame):
    """自定义暗色现代窗口标题栏（替换系统原生标题栏）。"""

    def __init__(self, win: QMainWindow) -> None:
        super().__init__(win)
        self.win = win
        self._drag_pos: QPoint = QPoint()
        self._dragging = False
        self.setObjectName("CustomTitleBar")
        self.setFixedHeight(42)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 0, 10, 0)
        layout.setSpacing(8)

        icon_lbl = QLabel()
        icon_lbl.setFixedSize(22, 22)
        icon_lbl.setAlignment(Qt.AlignCenter)
        app_png = ASSETS_DIR / "app.png"
        if app_png.is_file():
            pix = QPixmap(str(app_png)).scaled(20, 20, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            icon_lbl.setPixmap(pix)
        layout.addWidget(icon_lbl, 0, Qt.AlignVCenter)

        title_lbl = QLabel("SteamToolbox")
        title_lbl.setStyleSheet("font-size: 13px; font-weight: 700; color: #E2E8F0;")
        layout.addWidget(title_lbl, 0, Qt.AlignVCenter)
        layout.addStretch()

        restart_win_btn = WindowControlButton("restart", self)
        restart_win_btn.setToolTip("重启软件")
        restart_win_btn.clicked.connect(self._restart_app)

        min_btn = WindowControlButton("min", self)
        min_btn.clicked.connect(self.win.showMinimized)

        self.max_btn = WindowControlButton("max", self)
        self.max_btn.clicked.connect(self._toggle_max)

        close_btn = WindowControlButton("close", self)
        close_btn.clicked.connect(self.win.close)

        layout.addWidget(restart_win_btn, 0, Qt.AlignVCenter)
        layout.addWidget(min_btn, 0, Qt.AlignVCenter)
        layout.addWidget(self.max_btn, 0, Qt.AlignVCenter)
        layout.addWidget(close_btn, 0, Qt.AlignVCenter)

    def _restart_app(self) -> None:
        QThreadPool.globalInstance().waitForDone(500)
        QProcess.startDetached(sys.executable, sys.argv)
        QApplication.quit()

    def _toggle_max(self) -> None:
        if self.win.isMaximized():
            self.win.showNormal()
            self.max_btn.kind = "max"
            self.max_btn.update()
        else:
            self.win.showMaximized()
            self.max_btn.kind = "restore"
            self.max_btn.update()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._toggle_max()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._dragging = True
            self._drag_pos = event.globalPos() - self.win.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._dragging and event.buttons() & Qt.LeftButton:
            if self.win.isMaximized():
                self.win.showNormal()
                self.max_btn.kind = "max"
                self.max_btn.update()
            self.win.move(event.globalPos() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._dragging = False


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("SteamToolbox")
        self.resize(1240, 820)
        self.setMinimumSize(1020, 680)

        ico_path = ASSETS_DIR / "app.ico"
        if ico_path.is_file():
            self.setWindowIcon(QIcon(str(ico_path)))

        self.root_container = WallpaperContainer()
        self.setCentralWidget(self.root_container)

        outer_layout = QVBoxLayout(self.root_container)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        # 自定义标题栏
        self.title_bar = CustomTitleBar(self)
        outer_layout.addWidget(self.title_bar)

        main_layout = QHBoxLayout()
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        outer_layout.addLayout(main_layout, 1)

        # 左侧导航栏
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(212)
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(14, 18, 14, 18)
        sb_layout.setSpacing(8)

        nav_title = QLabel("功能导航")
        nav_title.setStyleSheet("font-size: 11px; font-weight: 600; color: #64748B; padding-left: 8px; margin-bottom: 4px;")
        sb_layout.addWidget(nav_title)

        self.nav_buttons = []
        nav_items = [
            ("首页入库", 0),
            ("本地游戏库", 1),
            ("清单获取", 2),
            ("修改器下载", 3),
            ("资源与工具", 4),
            ("设置与路径", 5),
        ]
        for label, idx in nav_items:
            btn = QPushButton(label)
            btn.setObjectName("NavButton")
            btn.setProperty("active", idx == 0)
            btn.clicked.connect(lambda _, i=idx: self.switch_page(i))
            sb_layout.addWidget(btn)
            self.nav_buttons.append(btn)

        sb_layout.addStretch()

        restart_btn = QPushButton("重启 Steam 客户端")
        restart_btn.setObjectName("WarningButton")
        restart_btn.clicked.connect(self._on_restart_steam)
        sb_layout.addWidget(restart_btn)

        main_layout.addWidget(sidebar)

        # 右侧主体区域
        right_panel = QWidget()
        right_panel.setObjectName("ContentArea")
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        # 顶部功能状态栏
        header = QFrame()
        header.setObjectName("TopHeader")
        header.setFixedHeight(54)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(24, 0, 24, 0)
        hl.setSpacing(14)

        self.page_title = QLabel("首页入库")
        self.page_title.setObjectName("PageTitle")
        hl.addWidget(self.page_title)
        hl.addStretch()

        self.kernel_badge = StatusBadge("内核检测中", "#64748B")
        hl.addWidget(self.kernel_badge, 0, Qt.AlignVCenter)

        self.unlock_chk = QCheckBox("解锁模式")
        self.unlock_chk.toggled.connect(self._on_unlock_toggled)
        self.always_chk = QCheckBox("始终解锁")
        self.always_chk.toggled.connect(self._on_always_toggled)
        hl.addWidget(self.unlock_chk)
        hl.addWidget(self.always_chk)

        right_layout.addWidget(header)

        # 页面栈
        self.pages = QStackedWidget()
        self.home_page = HomePage()
        self.library_page = LibraryPage()
        self.manifest_page = ManifestPage()
        self.trainer_page = TrainerPage()
        self.tools_page = ToolsPage()
        self.settings_page = SettingsPage()

        for p in (
            self.home_page,
            self.library_page,
            self.manifest_page,
            self.trainer_page,
            self.tools_page,
            self.settings_page,
        ):
            self.pages.addWidget(p)
            if hasattr(p, "toast_signal"):
                p.toast_signal.connect(self.show_toast)

        self.settings_page.wallpaper_changed.connect(self.root_container.reload_wallpaper)
        self.settings_page.status_changed.connect(self._on_config_changed)

        right_layout.addWidget(self.pages, 1)
        main_layout.addWidget(right_panel, 1)

        self.toast = ToastOverlay(self.root_container)
        self.refresh_top_status()

    def switch_page(self, index: int) -> None:
        titles = ["首页入库", "本地游戏库", "清单获取", "修改器下载", "资源与工具", "设置与路径"]
        self.pages.setCurrentIndex(index)
        self.page_title.setText(titles[index])
        for i, btn in enumerate(self.nav_buttons):
            btn.setProperty("active", i == index)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if index == 1:
            self.library_page.refresh_library()

    def refresh_top_status(self) -> None:
        k = check_steamtools_kernel()
        if not k["valid_path"]:
            self.kernel_badge.set_badge("未找到 Steam 路径", "#F59E0B")
        elif k["has_kernel"]:
            self.kernel_badge.set_badge("Steamtools 内核正常", "#10B981")
        else:
            self.kernel_badge.set_badge("未检测到 xinput1_4.dll", "#EF4444")

        u_on, a_on = get_steamtools_status()
        self.unlock_chk.blockSignals(True)
        self.always_chk.blockSignals(True)
        self.unlock_chk.setChecked(u_on)
        self.always_chk.setChecked(a_on)
        self.unlock_chk.blockSignals(False)
        self.always_chk.blockSignals(False)

    def _on_config_changed(self) -> None:
        self.refresh_top_status()
        self.home_page.refresh_stats()
        self.library_page.refresh_library()

    def _on_unlock_toggled(self, checked: bool) -> None:
        ok = set_steamtools_status(activate_unlock=checked)
        self.show_toast(
            f"解锁模式已{'开启' if checked else '关闭'}（重启 Steam 生效）" if ok else "注册表写入失败",
            "success" if ok else "error",
        )

    def _on_always_toggled(self, checked: bool) -> None:
        ok = set_steamtools_status(always_unlock=checked)
        self.show_toast(
            f"始终解锁已{'开启' if checked else '关闭'}（重启 Steam 生效）" if ok else "注册表写入失败",
            "success" if ok else "error",
        )

    def _on_restart_steam(self) -> None:
        self.show_toast("正在重启 Steam 客户端...", "info")
        run_async(
            restart_steam,
            on_success=lambda res: self.show_toast(res[1], "success" if res[0] else "error"),
            on_error=lambda e: self.show_toast(f"重启失败: {e}", "error"),
        )

    def show_toast(self, msg: str, level: str = "info") -> None:
        self.toast.show_message(msg, level=level)
