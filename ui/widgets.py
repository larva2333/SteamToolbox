import hashlib
import json
import os
import re
import threading
import webbrowser
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import requests
from requests.adapters import HTTPAdapter
from PyQt5 import sip
from PyQt5.QtCore import QObject, QPoint, QRectF, QRunnable, Qt, QThreadPool, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QRegion
from PyQt5.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QOpenGLWidget,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedLayout,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from config import BIN_DIR, DEFAULT_CACHE_DIR, IMAGE_CACHE_DIR, config

if str(BIN_DIR) not in os.environ.get("PATH", ""):
    os.environ["PATH"] = str(BIN_DIR) + os.pathsep + os.environ.get("PATH", "")

import mpv


class WorkerSignals(QObject):
    finished = pyqtSignal(object)
    error = pyqtSignal(str)
    progress = pyqtSignal(str)


class AsyncWorker(QRunnable):
    """通用异步任务封装，避免阻塞 UI 线程。"""

    def __init__(self, fn: Callable, *args, **kwargs) -> None:
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = WorkerSignals()

    def run(self) -> None:
        try:
            res = self.fn(*self.args, **self.kwargs)
            if not sip.isdeleted(self.signals):
                self.signals.finished.emit(res)
        except Exception as exc:
            try:
                if not sip.isdeleted(self.signals):
                    self.signals.error.emit(str(exc))
            except RuntimeError:
                pass


_ACTIVE_WORKERS = set()


def run_async(fn: Callable, on_success: Optional[Callable] = None, on_error: Optional[Callable] = None, *args, **kwargs) -> None:
    worker = AsyncWorker(fn, *args, **kwargs)
    _ACTIVE_WORKERS.add(worker)

    def _cleanup(*_):
        _ACTIVE_WORKERS.discard(worker)

    if on_success:
        worker.signals.finished.connect(on_success)
    if on_error:
        worker.signals.error.connect(on_error)
    worker.signals.finished.connect(_cleanup)
    worker.signals.error.connect(_cleanup)
    QThreadPool.globalInstance().start(worker)


class ToastOverlay(QFrame):
    """轻量级顶部悬浮提示卡片（限制最大宽度、自动换行、带状态色圆点）。"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.SubWindow)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setMaximumWidth(420)
        self.setMinimumWidth(180)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 16, 10)
        layout.setSpacing(10)

        self.dot = QLabel("●")
        self.dot.setFixedWidth(14)
        self.dot.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        self.dot.setStyleSheet("border: none; background: transparent; font-size: 12px;")
        layout.addWidget(self.dot)

        self.label = QLabel("")
        self.label.setWordWrap(True)
        self.label.setStyleSheet(
            "color: #F8FAFC; font-weight: 500; font-size: 13px; border: none; background: transparent;"
        )
        layout.addWidget(self.label, 1)
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_message(self, text: str, level: str = "info", duration_ms: int = 3200) -> None:
        colors = {
            "info": "#3B82F6",
            "success": "#10B981",
            "warning": "#F59E0B",
            "error": "#EF4444",
        }
        accent = colors.get(level, "#3B82F6")
        self.setStyleSheet(
            f"QFrame {{ background-color: rgba(21, 25, 34, 248); border: 1px solid {accent}; "
            f"border-radius: 12px; }}"
        )
        self.dot.setStyleSheet(f"color: {accent}; border: none; background: transparent; font-size: 12px;")
        self.label.setText(text)
        self.adjustSize()
        if self.width() > 420:
            self.setFixedWidth(420)
            self.adjustSize()
        if self.parent():
            pw = self.parent().width()
            self.move(max(16, (pw - self.width()) // 2), 68)
        self.show()
        self.raise_()
        self._timer.start(duration_ms)


class FramelessDialog(QDialog):
    """统一无边框暗色圆角弹窗基类，支持 QRegion 圆角、点击遮罩关闭（不可拖拽移动）。"""

    def __init__(self, title: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        self._backdrop: Optional[QWidget] = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self._card = QFrame()
        self._card.setObjectName("FramelessDialogCard")
        self._card.setStyleSheet(
            "QFrame#FramelessDialogCard { background-color: #151922; border: 1px solid #2E374B; border-radius: 16px; }"
        )
        outer.addWidget(self._card)

        self._root = QVBoxLayout(self._card)
        self._root.setContentsMargins(22, 16, 22, 20)
        self._root.setSpacing(14)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        self._title_lbl = QLabel(title)
        self._title_lbl.setStyleSheet("font-size: 15px; font-weight: 700; color: #F8FAFC; border: none;")
        title_row.addWidget(self._title_lbl)
        title_row.addStretch()

        close_btn = QPushButton("✕")
        close_btn.setObjectName("TitleCloseBtn")
        close_btn.setFixedSize(28, 28)
        close_btn.clicked.connect(self.reject)
        title_row.addWidget(close_btn)
        self._root.addLayout(title_row)

        self.body_layout = QVBoxLayout()
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(12)
        self._root.addLayout(self.body_layout, 1)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 16, 16)
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        p = self.parentWidget()
        host = p.window() if p else None
        # 始终相对于最外层主界面居中（支持嵌套弹窗如 详情页 -> 媒体预览）
        top_host = host
        while top_host and isinstance(top_host, FramelessDialog) and top_host.parentWidget():
            top_host = top_host.parentWidget().window()
        if top_host and top_host is not self:
            c = top_host.geometry().center()
            self.move(c.x() - self.width() // 2, c.y() - self.height() // 2)

        if host and host is not self and self._backdrop is None:
            # 设为非模态并由全屏遮罩拦截主窗点击，保证点击遮罩本身 100% 可触发关闭
            self.setWindowModality(Qt.NonModal)
            bd = QWidget(host)
            bd.setGeometry(host.rect())
            radius = "0px" if host.isMaximized() else "14px"
            bd.setStyleSheet(f"background-color: rgba(8, 10, 16, 175); border-radius: {radius};")

            def _on_bd_click(ev):
                if ev.button() == Qt.LeftButton and not sip.isdeleted(self):
                    for child in self.findChildren(FramelessDialog):
                        if child.isVisible():
                            child.reject()
                            return
                    self.reject()

            bd.mousePressEvent = _on_bd_click
            bd.show()
            bd.raise_()
            self._backdrop = bd
            self.raise_()

    def _remove_backdrop(self) -> None:
        if self._backdrop is not None:
            if not sip.isdeleted(self._backdrop):
                self._backdrop.hide()
                self._backdrop.deleteLater()
            self._backdrop = None

    def done(self, r: int) -> None:
        self._remove_backdrop()
        super().done(r)

    def closeEvent(self, event) -> None:
        self._remove_backdrop()
        super().closeEvent(event)


class ConfirmDialog(FramelessDialog):
    """统一暗色圆角确认弹窗，替代系统原生 QMessageBox。"""

    def __init__(
        self,
        title: str,
        message: str,
        confirm_text: str = "确定",
        danger: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(title, parent)
        self.setFixedWidth(400)

        msg_lbl = QLabel(message)
        msg_lbl.setWordWrap(True)
        msg_lbl.setStyleSheet("font-size: 13px; color: #CBD5E1; line-height: 1.5; border: none;")
        self.body_layout.addWidget(msg_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch()
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton(confirm_text)
        ok_btn.setObjectName("DangerButton" if danger else "PrimaryButton")
        ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(ok_btn)
        self.body_layout.addLayout(btn_row)


class DailyUpdateDialog(FramelessDialog):
    """自定义暗色圆角每日密钥/Token 更新提醒弹窗。"""

    def __init__(self, new_keys: int, new_tokens: int, parent: Optional[QWidget] = None) -> None:
        super().__init__("每日密钥与 Token 更新提醒", parent)
        self.setFixedWidth(420)

        desc = QLabel("云端已收录新的游戏仓库密钥与访问令牌，更新后可解锁更多新游戏：")
        desc.setWordWrap(True)
        desc.setStyleSheet("font-size: 12.5px; color: #94A3B8; border: none;")
        self.body_layout.addWidget(desc)

        stat_row = QHBoxLayout()
        stat_row.setSpacing(12)
        for label_text, val, col in (
            ("今日新增密钥", f"+{new_keys}", "#3B82F6"),
            ("今日新增 Token", f"+{new_tokens}", "#10B981"),
        ):
            box = QFrame()
            box.setStyleSheet(
                "QFrame { background-color: #1A1F2B; border: 1px solid #2A3244; border-radius: 12px; }"
            )
            bl = QVBoxLayout(box)
            bl.setContentsMargins(14, 12, 14, 12)
            bl.setSpacing(4)
            v_lbl = QLabel(val)
            v_lbl.setStyleSheet(f"font-size: 22px; font-weight: 700; color: {col}; border: none;")
            k_lbl = QLabel(label_text)
            k_lbl.setStyleSheet("font-size: 12px; color: #94A3B8; border: none;")
            bl.addWidget(v_lbl)
            bl.addWidget(k_lbl)
            stat_row.addWidget(box, 1)
        self.body_layout.addLayout(stat_row)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch()
        later_btn = QPushButton("稍后再说")
        later_btn.clicked.connect(self.reject)
        now_btn = QPushButton("立即更新")
        now_btn.setObjectName("PrimaryButton")
        now_btn.clicked.connect(self.accept)
        btn_row.addWidget(later_btn)
        btn_row.addWidget(now_btn)
        self.body_layout.addLayout(btn_row)


class ElidedLabel(QLabel):
    """支持超长文本自动右侧省略（...）的自适应标签，悬停显示完整内容。"""

    def __init__(self, text: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        self._full_text = text
        self.setToolTip(text)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumWidth(60)
        self.setFixedHeight(24)

    def setText(self, text: str) -> None:
        self._full_text = text
        self.setToolTip(text)
        super().setText(text)
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setPen(self.palette().color(self.foregroundRole()))
        avail = max(20, self.width() - 2)
        elided = QFontMetrics(self.font()).elidedText(self._full_text, Qt.ElideRight, avail)
        painter.drawText(self.rect(), Qt.AlignLeft | Qt.AlignVCenter, elided)


class StatusBadge(QLabel):
    """紧凑胶囊状态徽章。"""

    def __init__(self, text: str = "", color: str = "#64748B") -> None:
        super().__init__(text)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.setFixedHeight(26)
        self.setAlignment(Qt.AlignCenter)
        self.set_badge(text, color)

    def set_badge(self, text: str, color: str) -> None:
        self.setText(text)
        self.setStyleSheet(
            f"background-color: rgba({self._hex_to_rgb(color)}, 32); "
            f"color: {color}; border: 1px solid rgba({self._hex_to_rgb(color)}, 95); "
            f"border-radius: 9px; padding: 2px 10px; font-size: 11.5px; font-weight: 600;"
        )
        self.adjustSize()

    @staticmethod
    def _hex_to_rgb(hx: str) -> str:
        hx = hx.lstrip("#")
        return f"{int(hx[0:2], 16)}, {int(hx[2:4], 16)}, {int(hx[4:6], 16)}"


_META_LOCK = threading.Lock()
_NET_SEMAPHORE = threading.Semaphore(8)
_THREAD_LOCAL = threading.local()


def _get_img_session() -> requests.Session:
    s = getattr(_THREAD_LOCAL, "session", None)
    if s is None:
        s = requests.Session()
        s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0.0.0"})
        adapter = HTTPAdapter(pool_connections=12, pool_maxsize=12)
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        _THREAD_LOCAL.session = s
    return s

_APP_META_FILE = DEFAULT_CACHE_DIR / "app_meta_cache.json"
_APP_META_MEM: Optional[Dict[str, Dict[str, str]]] = None


def _get_app_meta_cache() -> Dict[str, Dict[str, str]]:
    global _APP_META_MEM
    with _META_LOCK:
        if _APP_META_MEM is None:
            if _APP_META_FILE.is_file():
                try:
                    _APP_META_MEM = json.loads(_APP_META_FILE.read_text(encoding="utf-8"))
                except Exception:
                    _APP_META_MEM = {}
            else:
                _APP_META_MEM = {}
        return _APP_META_MEM


def _save_app_meta_entry(appid: str, name: str, header_image: str) -> None:
    with _META_LOCK:
        cache = _get_app_meta_cache() if _APP_META_MEM is None else _APP_META_MEM
        cache[str(appid)] = {"name": name, "header_image": header_image}
        try:
            _APP_META_FILE.parent.mkdir(parents=True, exist_ok=True)
            _APP_META_FILE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass


class CoverImageLabel(QLabel):
    """带本地 Steam 缓存、appdetails 真实 hash 封面解析与自适应宽度的异步封面控件。"""

    loaded_signal = pyqtSignal(str, bytes)
    name_resolved = pyqtSignal(str, str)

    def __init__(self, width: int = 260, height: int = 122, flexible: bool = False) -> None:
        super().__init__()
        self._flexible = flexible
        self._raw_pixmap: Optional[QPixmap] = None
        if flexible:
            self.setMinimumWidth(200)
            self.setFixedHeight(height)
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        else:
            self.setFixedSize(width, height)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet(
            "background-color: #141821; border-radius: 10px; color: #475569; font-size: 12px;"
        )
        self.setText("加载封面中...")
        self.loaded_signal.connect(self._apply_bytes)
        self._current_key = ""

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._flexible and self._raw_pixmap is not None and not self._raw_pixmap.isNull():
            self.update()

    def paintEvent(self, event) -> None:
        if self._flexible and self._raw_pixmap is not None and not self._raw_pixmap.isNull():
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            path = QPainterPath()
            path.addRoundedRect(QRectF(self.rect()), 10, 10)
            p.setClipPath(path)
            scaled = self._raw_pixmap.scaled(self.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            x = (self.width() - scaled.width()) // 2
            y = (self.height() - scaled.height()) // 2
            p.drawPixmap(x, y, scaled)
            return
        super().paintEvent(event)

    def load_app(self, appid: str, url: str = "") -> None:
        """按 AppID 智能加载封面（本地磁盘缓存 -> Steam librarycache -> 传入URL -> appdetails真实URL -> 备用CDN）。"""
        key = f"app:{appid}"
        self._current_key = key

        # 1. 优先命中工具箱本地图片缓存
        app_cache = IMAGE_CACHE_DIR / f"{appid}.jpg"
        if app_cache.is_file():
            pix = QPixmap(str(app_cache))
            if not pix.isNull():
                self._set_pixmap(pix)
                return

        # 2. 命中本地 Steam librarycache
        sp = config.steam_path
        if sp:
            lib_dir = Path(sp) / "appcache" / "librarycache"
            if lib_dir.is_dir():
                for pat in (f"{appid}_header*.jpg", f"{appid}/*header*.jpg"):
                    hits = list(lib_dir.glob(pat))
                    if hits:
                        pix = QPixmap(str(hits[0]))
                        if not pix.isNull():
                            self._set_pixmap(pix)
                            return

        def _fetch() -> bytes:
            with _NET_SEMAPHORE:
                sess = _get_img_session()
                headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0.0.0"}
                candidates = []
                meta = _get_app_meta_cache().get(str(appid), {})
                if meta.get("header_image"):
                    candidates.append(meta["header_image"])
                if url:
                    candidates.append(url)

                # 优先尝试 akamai 镜像与已有候选 URL
                expanded = []
                for u in candidates:
                    if "shared.fastly.steamstatic.com" in u:
                        expanded.append(u.replace("shared.fastly.steamstatic.com", "shared.akamai.steamstatic.com"))
                    expanded.append(u)

                for u in expanded:
                    try:
                        r = sess.get(u, timeout=5)
                        if r.status_code == 200 and len(r.content) > 500:
                            app_cache.write_bytes(r.content)
                            return r.content
                    except Exception:
                        pass

                # 查 appdetails 获取带 hash 的真实封面 URL 与游戏名
                try:
                    ar = sess.get(
                        f"https://store.steampowered.com/api/appdetails?appids={appid}&filters=basic&l=schinese",
                        timeout=8,
                    )
                    if ar.status_code == 200:
                        entry = ar.json().get(str(appid), {})
                        if entry.get("success") and isinstance(entry.get("data"), dict):
                            d = entry["data"]
                            real_url = d.get("header_image", "").replace(
                                "shared.fastly.steamstatic.com", "shared.akamai.steamstatic.com"
                            )
                            real_name = d.get("name", "")
                            if real_url or real_name:
                                _save_app_meta_entry(appid, real_name, real_url)
                            if real_name and not sip.isdeleted(self):
                                self.name_resolved.emit(str(appid), real_name)
                            if real_url:
                                ir = sess.get(real_url, timeout=8)
                                if ir.status_code == 200 and len(ir.content) > 500:
                                    app_cache.write_bytes(ir.content)
                                    return ir.content
                except Exception:
                    pass

                # 最后兜底传统 CDN
                for fb in (
                    f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg",
                    f"https://steamcdn-a.akamaihd.net/steam/apps/{appid}/header.jpg",
                ):
                    try:
                        r = sess.get(fb, timeout=6)
                        if r.status_code == 200 and len(r.content) > 500:
                            app_cache.write_bytes(r.content)
                            return r.content
                    except Exception:
                        pass

                raise RuntimeError("暂无可用封面")

        run_async(
            _fetch,
            on_success=lambda data: self._safe_emit_loaded(key, data),
            on_error=lambda _: self._safe_set_text("暂无封面"),
        )

    def load_url(self, url: str) -> None:
        self._current_key = url
        if not url:
            self.setText("暂无封面")
            return
        cache_name = hashlib.md5(url.encode("utf-8")).hexdigest() + ".jpg"
        cache_path = IMAGE_CACHE_DIR / cache_name
        if cache_path.exists():
            pix = QPixmap(str(cache_path))
            if not pix.isNull():
                self._set_pixmap(pix)
                return

        def _fetch() -> bytes:
            with _NET_SEMAPHORE:
                resp = _get_img_session().get(url, timeout=8)
                resp.raise_for_status()
                cache_path.write_bytes(resp.content)
                return resp.content

        run_async(
            _fetch,
            on_success=lambda data: self._safe_emit_loaded(url, data),
            on_error=lambda _: self._safe_set_text("封面加载失败"),
        )

    def _safe_emit_loaded(self, key: str, data: bytes) -> None:
        if not sip.isdeleted(self):
            self.loaded_signal.emit(key, data)

    def _safe_set_text(self, text: str) -> None:
        if not sip.isdeleted(self):
            self.setText(text)

    def _apply_bytes(self, key: str, data: bytes) -> None:
        if sip.isdeleted(self) or key != self._current_key:
            return
        pix = QPixmap()
        if pix.loadFromData(data):
            self._set_pixmap(pix)

    def _set_pixmap(self, pix: QPixmap) -> None:
        self._raw_pixmap = pix
        if self._flexible:
            self.setText("")
            self.update()
        else:
            scaled = pix.scaled(self.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            self.setPixmap(scaled)


class LuaEditorDialog(FramelessDialog):
    """Lua 配置文件查看/编辑弹窗（暗色圆角无边框）。"""

    def __init__(self, title: str, file_path: Path, parent: Optional[QWidget] = None) -> None:
        super().__init__(title, parent)
        self.file_path = file_path
        self.resize(700, 520)

        path_label = QLabel(f"文件路径: {file_path}")
        path_label.setObjectName("MutedText")
        self.body_layout.addWidget(path_label)

        self.editor = QPlainTextEdit()
        self.editor.setStyleSheet(
            "font-family: 'Consolas', 'Cascadia Code', monospace; font-size: 13px; line-height: 1.5;"
        )
        if file_path.exists():
            self.editor.setPlainText(file_path.read_text(encoding="utf-8", errors="replace"))
        self.body_layout.addWidget(self.editor, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("保存修改")
        save_btn.setObjectName("SuccessButton")
        save_btn.clicked.connect(self._save)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        self.body_layout.addLayout(btn_row)

    def _save(self) -> None:
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        self.file_path.write_text(self.editor.toPlainText(), encoding="utf-8")
        self.accept()


class ClickableMediaThumb(CoverImageLabel):
    """可点击的媒体缩略图（支持视频播放角标）。"""

    clicked = pyqtSignal()

    def __init__(self, width: int = 214, height: int = 120, is_video: bool = False, badge_text: str = "") -> None:
        super().__init__(width, height)
        self.setCursor(Qt.PointingHandCursor)
        if is_video:
            badge = QLabel(badge_text or "▶ 视频", self)
            badge.setStyleSheet(
                "background-color: rgba(16, 185, 129, 220); color: #FFFFFF; "
                "border-radius: 6px; padding: 2px 8px; font-size: 11px; font-weight: 700;"
            )
            badge.adjustSize()
            badge.move(8, height - badge.height() - 8)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


_IMAGE_VIEWER_CACHE: Dict[str, bytes] = {}
VIDEO_CACHE_DIR = DEFAULT_CACHE_DIR / "videos"


_STREAM_URL_CACHE: Dict[str, tuple] = {}


def _resolve_mpv_streams(video_url: str) -> tuple:
    """将 Steam hls_264_master.m3u8 解析为单路 480p/720p 视频流与独立音轨流，避免 mpv 并发探测 5 路流超时。"""
    if video_url in _STREAM_URL_CACHE:
        return _STREAM_URL_CACHE[video_url]
    if ".m3u8" not in video_url or "master" not in video_url:
        return video_url, ""
    try:
        master_txt = _get_img_session().get(video_url, timeout=8).text
        base_url = video_url.rsplit("/", 1)[0] + "/"
        m_aud = re.search(r'#EXT-X-MEDIA:TYPE=AUDIO[^#]*URI="([^"]+)"', master_txt)
        audio_rel = m_aud.group(1) if m_aud else ""
        streams = re.findall(r"#EXT-X-STREAM-INF:([^\n]+)\n([^\n]+)", master_txt)
        video_rel = ""
        if streams:
            video_rel = streams[-1][1].strip()
            for info, uri in streams:
                if "x480" in info:
                    video_rel = uri.strip()
                    break
                if "x360" in info:
                    video_rel = uri.strip()
        v_url = (video_rel if video_rel.startswith("http") else base_url + video_rel) if video_rel else video_url
        a_url = (audio_rel if audio_rel.startswith("http") else base_url + audio_rel) if audio_rel else ""
        _STREAM_URL_CACHE[video_url] = (v_url, a_url)
        return v_url, a_url
    except Exception:
        return video_url, ""


class MpvVideoWidget(QOpenGLWidget):
    """基于开源 libmpv + QOpenGLWidget 的专业视频渲染控件，100% 兼容无边框圆角窗口。"""

    frame_update = pyqtSignal()
    time_changed = pyqtSignal(float)
    duration_changed = pyqtSignal(float)
    pause_changed = pyqtSignal(bool)
    eof_changed = pyqtSignal(bool)
    cache_changed = pyqtSignal(object)
    buffering_changed = pyqtSignal(bool)
    stream_resolved = pyqtSignal(int, str, str)
    clicked = pyqtSignal()
    wheel_scrolled = pyqtSignal(int)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(860, 450)
        self.ctx = None
        self._play_seq = 0
        self.player = mpv.MPV(
            vo="libmpv",
            hwdec="auto",
            keep_open="yes",
            cache="yes",
            cache_on_disk="no",
            demuxer_readahead_secs=15,
            cache_pause="yes",
            cache_pause_initial="no",
            network_timeout=10,
            demuxer_max_bytes="64M",
            demuxer_max_back_bytes="48M",
            hr_seek="yes",
            hr_seek_framedrop="yes",
            ytdl=False,
        )
        self.player.volume = 80
        self.frame_update.connect(self.update, Qt.QueuedConnection)
        self.stream_resolved.connect(self._on_stream_resolved)

        @self.player.property_observer("time-pos")
        def _on_time(_name, val):
            if val is not None and not sip.isdeleted(self):
                self.time_changed.emit(float(val))

        @self.player.property_observer("duration")
        def _on_dur(_name, val):
            if val is not None and not sip.isdeleted(self):
                self.duration_changed.emit(float(val))

        @self.player.property_observer("pause")
        def _on_pause(_name, val):
            if val is not None and not sip.isdeleted(self):
                self.pause_changed.emit(bool(val))

        @self.player.property_observer("eof-reached")
        def _on_eof(_name, val):
            if val is not None and not sip.isdeleted(self):
                self.eof_changed.emit(bool(val))

        self._buf_flags = [False, False]  # [paused_for_cache, seeking]

        @self.player.property_observer("paused-for-cache")
        def _on_pfc(_name, val):
            if val is not None and not sip.isdeleted(self):
                self._buf_flags[0] = bool(val)
                self.buffering_changed.emit(any(self._buf_flags))

        @self.player.property_observer("seeking")
        def _on_seeking_prop(_name, val):
            if val is not None and not sip.isdeleted(self):
                self._buf_flags[1] = bool(val)
                self.buffering_changed.emit(any(self._buf_flags))

    def initializeGL(self) -> None:
        get_proc = mpv.MpvGlGetProcAddressFn(lambda _, name: int(self.context().getProcAddress(name)))
        self.ctx = mpv.MpvRenderContext(self.player, "opengl", opengl_init_params={"get_proc_address": get_proc})
        self.ctx.update_cb = lambda: (not sip.isdeleted(self)) and self.frame_update.emit()

    def paintGL(self) -> None:
        if self.ctx:
            dpr = self.devicePixelRatioF()
            w, h = max(1, int(self.width() * dpr)), max(1, int(self.height() * dpr))
            self.ctx.render(flip_y=True, opengl_fbo={"fbo": self.defaultFramebufferObject(), "w": w, "h": h})

    def play_url(self, url: str) -> None:
        self._play_seq += 1
        seq = self._play_seq

        def _worker():
            v_u, a_u = _resolve_mpv_streams(url)
            if not sip.isdeleted(self):
                self.stream_resolved.emit(seq, v_u, a_u)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_stream_resolved(self, seq: int, v_url: str, a_url: str) -> None:
        if seq != self._play_seq or not self.player:
            return
        self.player.pause = False
        self.player.audio_files = [a_url] if a_url else []
        self.player.play(v_url)

    def stop_play(self) -> None:
        self._play_seq += 1
        if self.player:
            try:
                self.player.command("stop")
            except Exception:
                pass

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
            event.accept()
        else:
            super().mousePressEvent(event)

    def wheelEvent(self, event) -> None:
        dy = event.angleDelta().y()
        if dy != 0:
            self.wheel_scrolled.emit(dy)
            event.accept()
        else:
            super().wheelEvent(event)

    def shutdown(self) -> None:
        if self.ctx:
            try:
                self.makeCurrent()
                self.ctx.free()
                self.doneCurrent()
            except Exception:
                pass
            self.ctx = None
        if self.player:
            pl = self.player
            self.player = None

            def _bg_term():
                try:
                    pl.terminate()
                except Exception:
                    pass

            threading.Thread(target=_bg_term, daemon=True).start()


class PlayerIconButton(QPushButton):
    """矢量自绘播放器控制图标按钮（play / pause / volume / mute）。"""

    def __init__(self, icon_kind: str, size: int = 34, accent: bool = False, parent=None) -> None:
        super().__init__("", parent)
        self.icon_kind = icon_kind
        self.accent = accent
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        if accent:
            self.setStyleSheet(
                f"QPushButton {{ background-color: #3B82F6; border: none; border-radius: {size // 2}px; }}"
                "QPushButton:hover { background-color: #2563EB; }"
            )
        else:
            self.setStyleSheet(
                f"QPushButton {{ background-color: transparent; border: none; border-radius: {size // 2}px; }}"
                "QPushButton:hover { background-color: rgba(255, 255, 255, 22); }"
            )

    def set_icon_kind(self, kind: str) -> None:
        self.icon_kind = kind
        self.update()

    set_icon = set_icon_kind

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        col = QColor("#FFFFFF") if (self.accent or self.underMouse()) else QColor("#CBD5E1")
        cx, cy = self.width() // 2, self.height() // 2

        if self.icon_kind == "play":
            p.setBrush(col)
            p.setPen(Qt.NoPen)
            r = max(6.0, self.width() * 0.20)
            ox = max(1.0, r * 0.18)
            tri = QPolygonF([
                QPoint(int(cx - r * 0.72 + ox), int(cy - r * 0.92)),
                QPoint(int(cx + r * 0.98 + ox), int(cy)),
                QPoint(int(cx - r * 0.72 + ox), int(cy + r * 0.92)),
            ])
            p.drawPolygon(tri)
        elif self.icon_kind == "pause":
            p.setBrush(col)
            p.setPen(Qt.NoPen)
            bw = max(3, int(self.width() * 0.11))
            bh = max(12, int(self.height() * 0.42))
            gap = max(2, int(bw * 0.8))
            p.drawRoundedRect(cx - gap - bw, cy - bh // 2, bw, bh, 1, 1)
            p.drawRoundedRect(cx + gap, cy - bh // 2, bw, bh, 1, 1)
        elif self.icon_kind in ("volume", "mute"):
            p.setBrush(col)
            p.setPen(Qt.NoPen)
            body = QPolygonF([
                QPoint(cx - 6, cy - 3), QPoint(cx - 2, cy - 3),
                QPoint(cx + 2, cy - 6), QPoint(cx + 2, cy + 6),
                QPoint(cx - 2, cy + 3), QPoint(cx - 6, cy + 3),
            ])
            p.drawPolygon(body)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(col, 1.5))
            if self.icon_kind == "volume":
                p.drawArc(QRectF(cx + 1, cy - 4, 6, 8), -55 * 16, 110 * 16)
            else:
                p.drawLine(cx + 4, cy - 3, cx + 8, cy + 3)
                p.drawLine(cx + 8, cy - 3, cx + 4, cy + 3)


class ClickableSlider(QSlider):
    """支持鼠标左键单击任意位置直接跳转，并支持白色已缓存区间显示。"""

    seek_requested = pyqtSignal(int)

    def __init__(self, orientation=Qt.Horizontal, parent=None) -> None:
        super().__init__(orientation, parent)
        self._show_buffer = False
        self._buf_ranges: List[tuple] = []

    def enable_buffer_display(self, enabled: bool = True) -> None:
        self._show_buffer = enabled
        self.update()

    def set_buffered_ranges(self, ranges: List[tuple]) -> None:
        self._buf_ranges = ranges
        self.update()

    def paintEvent(self, event) -> None:
        if not self._show_buffer or self.orientation() != Qt.Horizontal:
            super().paintEvent(event)
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        pad = 6
        track_w = max(1, w - pad * 2)
        cy = h // 2
        gh = 4
        gy = cy - gh // 2

        # 1. 底槽
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#263248"))
        p.drawRoundedRect(pad, gy, track_w, gh, 2, 2)

        # 2. 白色已缓存区间
        if self._buf_ranges:
            p.setBrush(QColor(255, 255, 255, 165))
            for s, e in self._buf_ranges:
                x1 = pad + int(max(0.0, min(1.0, s)) * track_w)
                x2 = pad + int(max(0.0, min(1.0, e)) * track_w)
                if x2 > x1:
                    p.drawRoundedRect(x1, gy, max(3, x2 - x1), gh, 2, 2)

        # 3. 天蓝已播放进度 + 滑块
        span = max(1, self.maximum() - self.minimum())
        ratio = max(0.0, min(1.0, (self.value() - self.minimum()) / span))
        px = pad + int(ratio * track_w)
        if px > pad:
            p.setBrush(QColor("#66C0F4"))
            p.drawRoundedRect(pad, gy, px - pad, gh, 2, 2)

        r = 6 if self.underMouse() else 5
        p.setBrush(QColor("#FFFFFF") if self.underMouse() else QColor("#66C0F4"))
        p.drawEllipse(QPoint(px, cy), r, r)

    def _pos_to_val(self, x: int) -> int:
        pad = 6 if self._show_buffer else 0
        span = max(1, self.width() - pad * 2)
        ratio = max(0.0, min(1.0, (x - pad) / span))
        return int(self.minimum() + ratio * (self.maximum() - self.minimum()))

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.maximum() > self.minimum():
            self.setValue(self._pos_to_val(event.x()))
            self.setSliderDown(True)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if (event.buttons() & Qt.LeftButton) and self.maximum() > self.minimum():
            self.setValue(self._pos_to_val(event.x()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.maximum() > self.minimum():
            self.setValue(self._pos_to_val(event.x()))
            self.setSliderDown(False)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class LoadingSpinner(QWidget):
    """平滑旋转的加载圆环控件，用于视频缓冲加载指示。"""

    def __init__(self, size: int = 34, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    def _tick(self) -> None:
        self._angle = (self._angle + 18) % 360
        self.update()

    def start(self) -> None:
        if not self._timer.isActive():
            self._timer.start(35)
        self.show()

    def stop(self) -> None:
        self._timer.stop()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pen_bg = QPen(QColor(255, 255, 255, 45), 3.5, Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen_bg)
        rect = self.rect().adjusted(4, 4, -4, -4)
        p.drawEllipse(rect)

        pen_fg = QPen(QColor("#60A5FA"), 3.5, Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen_fg)
        p.drawArc(rect, (90 - self._angle) * 16, -105 * 16)


class _StripScrollArea(QScrollArea):
    """支持鼠标滚轮横向滚动的底部缩略图预览栏。"""

    def wheelEvent(self, event) -> None:
        dy = event.angleDelta().y()
        if dy != 0:
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() - dy)
            event.accept()
        else:
            super().wheelEvent(event)


class MediaViewerDialog(FramelessDialog):
    """Steam 商店经典款媒体预览框：libmpv OpenGL 内核 + 极简天蓝细进度条 + 底部缩略图快速切换 + 滚轮切换。"""

    def __init__(self, media_items: List[Dict[str, str]], start_index: int = 0, parent: Optional[QWidget] = None) -> None:
        super().__init__("商店媒体预览", parent)
        self.media_items = media_items
        self.index = max(0, min(start_index, len(media_items) - 1))
        self._poster_pixmap: Optional[QPixmap] = None
        self._duration = 0.0
        self._seeking = False
        self._seek_hold = False
        self._muted = False
        self._last_vol = 80
        self._wheel_locked = False
        self._thumb_btns: List[QPushButton] = []

        host = parent.window() if parent else None
        if host and (host.isMaximized() or host.width() > 1400):
            self.resize(max(960, int(host.width() * 0.84)), max(690, int(host.height() * 0.88)))
        else:
            self.resize(960, 690)

        self._load_timeout_timer = QTimer(self)
        self._load_timeout_timer.setSingleShot(True)
        self._load_timeout_timer.timeout.connect(self._on_load_timeout)

        self._cache_poll_timer = QTimer(self)
        self._cache_poll_timer.timeout.connect(self._poll_cache_ranges)
        self._cache_poll_timer.start(350)

        self._buf_show_timer = QTimer(self)
        self._buf_show_timer.setSingleShot(True)
        self._buf_show_timer.timeout.connect(self._show_buf_overlay)

        # 主内容容器（上方：媒体主视图；下方：底部缩略图条）
        root_box = QWidget()
        root_lay = QVBoxLayout(root_box)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(10)
        self.body_layout.addWidget(root_box, 1)

        self.stack = QStackedWidget()
        root_lay.addWidget(self.stack, 1)

        # Page 0: 高清截图页
        self.img_lbl = QLabel("加载高清原图中...")
        self.img_lbl.setAlignment(Qt.AlignCenter)
        self.img_lbl.setMinimumSize(760, 440)
        self.img_lbl.setStyleSheet("background-color: #07090E; border-radius: 12px; color: #94A3B8;")
        self.stack.addWidget(self.img_lbl)

        # Page 1: Steam 经典视频容器（画面 + 紧贴下方的极简细进度条）
        self.video_box = QFrame()
        self.video_box.setObjectName("SteamVideoBox")
        self.video_box.setStyleSheet(
            "QFrame#SteamVideoBox { background-color: #090C12; border-radius: 12px; }"
        )
        vb_lay = QVBoxLayout(self.video_box)
        vb_lay.setContentsMargins(0, 0, 0, 0)
        vb_lay.setSpacing(0)

        # 视频画面区（MpvVideoWidget 缓冲池 + 居中暂停悬浮大按钮 + 悬浮动态封面加载层）
        self.video_stage = QWidget()
        vs_lay = QStackedLayout(self.video_stage)
        vs_lay.setStackingMode(QStackedLayout.StackAll)
        vs_lay.setContentsMargins(0, 0, 0, 0)

        self.video_pool: Dict[int, MpvVideoWidget] = {}
        self.mpv_widget: Optional[MpvVideoWidget] = None
        self.video_stack = QStackedWidget()
        self.video_stack.setMinimumSize(760, 400)
        self.video_stack.setStyleSheet("background-color: #05070B;")

        # 暂停时画面正中央的悬浮大播放按钮（点击大按钮或画面任意位置均可恢复播放）
        self.center_pause_wrap = QWidget()
        self.center_pause_wrap.setStyleSheet("background: transparent;")
        self.center_pause_wrap.setCursor(Qt.PointingHandCursor)
        self.center_pause_wrap.mousePressEvent = (
            lambda ev: (ev.button() == Qt.LeftButton) and self._toggle_play()
        )
        cp_lay = QVBoxLayout(self.center_pause_wrap)
        cp_lay.setContentsMargins(0, 0, 0, 0)
        cp_lay.setAlignment(Qt.AlignCenter)
        self.center_play_btn = PlayerIconButton("play", size=68, accent=True, parent=self.center_pause_wrap)
        self.center_play_btn.setStyleSheet(
            "QPushButton { background-color: rgba(15, 20, 32, 195); border: 2px solid rgba(102, 192, 244, 210); border-radius: 34px; }"
            "QPushButton:hover { background-color: rgba(59, 130, 246, 225); border-color: #FFFFFF; }"
        )
        self.center_play_btn.clicked.connect(self._toggle_play)
        cp_lay.addWidget(self.center_play_btn, 0, Qt.AlignCenter)
        self.center_pause_wrap.hide()

        # 播放中/跳转时若触发网络缓冲，在画面正中央悬浮轻量级加载提示
        self.buf_overlay = QWidget()
        self.buf_overlay.setStyleSheet("background: transparent;")
        self.buf_overlay.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        bo_lay = QVBoxLayout(self.buf_overlay)
        bo_lay.setContentsMargins(0, 0, 0, 0)
        bo_lay.setAlignment(Qt.AlignCenter)
        buf_pill = QFrame()
        buf_pill.setStyleSheet(
            "QFrame { background-color: rgba(12, 16, 26, 200); border: 1px solid rgba(102, 192, 244, 130); border-radius: 14px; }"
        )
        bp_lay = QHBoxLayout(buf_pill)
        bp_lay.setContentsMargins(16, 10, 18, 10)
        bp_lay.setSpacing(10)
        self.buf_spinner = LoadingSpinner(22, buf_pill)
        buf_txt = QLabel("正在缓冲...")
        buf_txt.setStyleSheet("background: transparent; border: none; color: #F1F5F9; font-size: 12px; font-weight: 600;")
        bp_lay.addWidget(self.buf_spinner)
        bp_lay.addWidget(buf_txt)
        bo_lay.addWidget(buf_pill, 0, Qt.AlignCenter)
        self.buf_overlay.hide()

        # 封面预加载层（内嵌动态旋转圆环，开播首帧到达后自动隐藏）
        self.poster_wrap = QLabel()
        self.poster_lbl = self.poster_wrap
        self.poster_lbl.setMinimumSize(1, 1)
        self.poster_lbl.setAlignment(Qt.AlignCenter)
        self.poster_lbl.setStyleSheet(
            "background-color: #07090E; border-top-left-radius: 12px; border-top-right-radius: 12px;"
        )

        pw_lay = QVBoxLayout(self.poster_lbl)
        pw_lay.setContentsMargins(0, 0, 0, 0)
        pw_lay.setAlignment(Qt.AlignCenter)

        loading_card = QFrame()
        loading_card.setStyleSheet(
            "QFrame { background-color: rgba(12, 16, 26, 215); border: 1px solid rgba(102, 192, 244, 140); "
            "border-radius: 16px; }"
        )
        lc_lay = QVBoxLayout(loading_card)
        lc_lay.setContentsMargins(24, 16, 24, 16)
        lc_lay.setSpacing(10)
        lc_lay.setAlignment(Qt.AlignCenter)

        self.spinner = LoadingSpinner(34, loading_card)
        self.poster_hint = QLabel("正在缓冲视频...")
        self.poster_hint.setAlignment(Qt.AlignCenter)
        self.poster_hint.setStyleSheet(
            "background: transparent; border: none; color: #F1F5F9; font-size: 13px; font-weight: 600;"
        )
        lc_lay.addWidget(self.spinner, 0, Qt.AlignCenter)
        lc_lay.addWidget(self.poster_hint, 0, Qt.AlignCenter)
        pw_lay.addWidget(loading_card, 0, Qt.AlignCenter)

        vs_lay.addWidget(self.video_stack)
        vs_lay.addWidget(self.center_pause_wrap)
        vs_lay.addWidget(self.buf_overlay)
        vs_lay.addWidget(self.poster_wrap)
        self.poster_wrap.raise_()
        vb_lay.addWidget(self.video_stage, 1)

        # Steam 经典底部细控制条（紧贴视频下方）
        self.ctrl_bar = QFrame()
        self.ctrl_bar.setFixedHeight(42)
        self.ctrl_bar.setStyleSheet(
            "QFrame { background-color: #121824; border-top: 1px solid #1E293B; "
            "border-bottom-left-radius: 12px; border-bottom-right-radius: 12px; }"
        )
        cb_lay = QHBoxLayout(self.ctrl_bar)
        cb_lay.setContentsMargins(12, 4, 14, 4)
        cb_lay.setSpacing(10)

        self.play_btn = PlayerIconButton("pause", size=28, accent=False)
        self.play_btn.setStyleSheet(
            "QPushButton { background-color: rgba(102, 192, 244, 38); border: 1px solid #3B82F6; border-radius: 6px; }"
            "QPushButton:hover { background-color: rgba(102, 192, 244, 72); }"
        )
        self.play_btn.clicked.connect(self._toggle_play)

        self.seek_slider = ClickableSlider(Qt.Horizontal)
        self.seek_slider.setRange(0, 1000)
        self.seek_slider.setValue(0)
        self.seek_slider.enable_buffer_display(True)
        self.seek_slider.setCursor(Qt.PointingHandCursor)
        self.seek_slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 4px; background: #263248; border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: #66C0F4; border-radius: 2px; }"
            "QSlider::handle:horizontal { width: 11px; height: 11px; margin: -4px 0; border-radius: 5px; background: #66C0F4; }"
            "QSlider::handle:horizontal:hover { width: 13px; height: 13px; margin: -5px 0; border-radius: 6px; background: #FFFFFF; }"
        )
        self.seek_slider.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
        self.seek_slider.sliderReleased.connect(self._on_seek_released)
        self.seek_slider.seek_requested.connect(self._on_seek_to)

        self.time_lbl = QLabel("00:00 / 00:00")
        self.time_lbl.setStyleSheet("color: #94A3B8; font-size: 11px; font-weight: 600; background: transparent;")

        self.vol_btn = PlayerIconButton("volume", size=26, accent=False)
        self.vol_btn.clicked.connect(self._toggle_mute)

        self.vol_slider = ClickableSlider(Qt.Horizontal)
        self.vol_slider.setFixedWidth(70)
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setValue(80)
        self.vol_slider.setCursor(Qt.PointingHandCursor)
        self.vol_slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 4px; background: #263248; border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: #66C0F4; border-radius: 2px; }"
            "QSlider::handle:horizontal { width: 10px; height: 10px; margin: -3px 0; border-radius: 5px; background: #E2E8F0; }"
        )
        self.vol_slider.valueChanged.connect(self._on_vol_changed)
        self.vol_slider.seek_requested.connect(self._on_vol_changed)

        cb_lay.addWidget(self.play_btn)
        cb_lay.addWidget(self.seek_slider, 1)
        cb_lay.addWidget(self.time_lbl)
        cb_lay.addWidget(self.vol_btn)
        cb_lay.addWidget(self.vol_slider)
        vb_lay.addWidget(self.ctrl_bar)
        self.stack.addWidget(self.video_box)

        # 底部横向缩略图快速切换栏
        self.thumb_scroll = _StripScrollArea()
        self.thumb_scroll.setFixedHeight(92)
        self.thumb_scroll.setWidgetResizable(True)
        self.thumb_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.thumb_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.thumb_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        strip_host = QWidget()
        strip_host.setStyleSheet("background: transparent;")
        self.strip_lay = QHBoxLayout(strip_host)
        self.strip_lay.setContentsMargins(0, 2, 0, 2)
        self.strip_lay.setSpacing(8)

        self._build_thumb_strip()
        self.strip_lay.addStretch(1)
        self.thumb_scroll.setWidget(strip_host)
        root_lay.addWidget(self.thumb_scroll)

        self._load_current()

    @staticmethod
    def _fmt_time(sec: float) -> str:
        s = max(0, int(sec))
        return f"{s // 60:02d}:{s % 60:02d}"

    def _build_thumb_strip(self) -> None:
        for idx, item in enumerate(self.media_items):
            btn = QPushButton()
            btn.setFixedSize(152, 84)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(
                "QPushButton { background-color: #171E2E; border: 1px solid #2A3447; border-radius: 8px; padding: 0; }"
                "QPushButton:hover { border-color: #60A5FA; }"
            )
            btn.clicked.connect(lambda _=False, i=idx: self._jump_to(i))

            # 缩略图内部用 QLabel 铺满图像 + 视频角标
            lay = QVBoxLayout(btn)
            lay.setContentsMargins(2, 2, 2, 2)
            pic_lbl = QLabel()
            pic_lbl.setAlignment(Qt.AlignCenter)
            pic_lbl.setStyleSheet("background-color: #0D111A; border-radius: 6px;")
            lay.addWidget(pic_lbl)

            if item.get("type") == "video":
                tag = QLabel("▶ 宣传片", pic_lbl)
                tag.move(6, 56)
                tag.setStyleSheet(
                    "background-color: rgba(12, 16, 26, 205); color: #93C5FD; "
                    "border-radius: 4px; padding: 2px 6px; font-size: 10px; font-weight: 600;"
                )

            self._load_strip_thumb(item.get("thumb", ""), pic_lbl)
            self._thumb_btns.append(btn)
            self.strip_lay.addWidget(btn)

    def _load_strip_thumb(self, url: str, target_lbl: QLabel) -> None:
        if not url:
            return
        cache_file = IMAGE_CACHE_DIR / f"strip_{hashlib.md5(url.encode('utf-8')).hexdigest()}.jpg"
        if cache_file.is_file():
            pix = QPixmap(str(cache_file))
            if not pix.isNull():
                target_lbl.setPixmap(pix.scaled(148, 80, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))
                return

        def _fetch():
            r = _get_img_session().get(url, timeout=8)
            r.raise_for_status()
            try:
                cache_file.write_bytes(r.content)
            except Exception:
                pass
            return r.content

        def _ok(data: bytes):
            if sip.isdeleted(self) or sip.isdeleted(target_lbl):
                return
            pix = QPixmap()
            if pix.loadFromData(data):
                target_lbl.setPixmap(pix.scaled(148, 80, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))

        run_async(_fetch, on_success=_ok)

    def _update_strip_highlight(self) -> None:
        for i, btn in enumerate(self._thumb_btns):
            if i == self.index:
                btn.setStyleSheet(
                    "QPushButton { background-color: #171E2E; border: 2px solid #66C0F4; border-radius: 8px; padding: 0; }"
                )
                self.thumb_scroll.ensureWidgetVisible(btn, 40, 0)
            else:
                btn.setStyleSheet(
                    "QPushButton { background-color: #171E2E; border: 1px solid #2A3447; border-radius: 8px; padding: 0; }"
                    "QPushButton:hover { border-color: #60A5FA; }"
                )

    def _jump_to(self, idx: int) -> None:
        if 0 <= idx < len(self.media_items) and idx != self.index:
            self.index = idx
            self._load_current()

    def _on_main_wheel(self, dy: int) -> None:
        if self._wheel_locked or len(self.media_items) <= 1:
            return
        self._wheel_locked = True
        QTimer.singleShot(120, lambda: (not sip.isdeleted(self)) and setattr(self, "_wheel_locked", False))
        if dy > 0:
            self._prev()
        elif dy < 0:
            self._next()

    def wheelEvent(self, event) -> None:
        # 主预览区域上下滚动直接切换上一张/下一张；底部缩略图栏交由 _StripScrollArea 自行横向滚动
        if not self.thumb_scroll.geometry().contains(self.thumb_scroll.parentWidget().mapFrom(self, event.pos())):
            dy = event.angleDelta().y()
            if dy != 0:
                self._on_main_wheel(dy)
                event.accept()
                return
        super().wheelEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._refresh_poster_pixmap()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._refresh_poster_pixmap()
        QTimer.singleShot(0, self._refresh_poster_pixmap)

    def _refresh_poster_pixmap(self) -> None:
        if self._poster_pixmap and not self._poster_pixmap.isNull() and self.poster_lbl.width() > 50:
            scaled = self._poster_pixmap.scaled(
                self.poster_lbl.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
            )
            self.poster_lbl.setPixmap(scaled)

    def _get_or_create_video(self, idx: int) -> tuple:
        if idx in self.video_pool:
            return self.video_pool[idx], False
        w = MpvVideoWidget()
        w.setMinimumSize(760, 400)
        w.clicked.connect(self._toggle_play)
        w.wheel_scrolled.connect(self._on_main_wheel)
        w.time_changed.connect(lambda pos, i=idx: self._on_time_changed(pos, i))
        w.duration_changed.connect(lambda dur, i=idx: self._on_duration_changed(dur, i))
        w.pause_changed.connect(lambda paused, i=idx: self._on_pause_changed(paused, i))
        w.eof_changed.connect(lambda eof, i=idx: self._on_eof_changed(eof, i))
        w.cache_changed.connect(lambda ranges, i=idx: self._on_cache_changed(ranges, i))
        w.buffering_changed.connect(lambda buf, i=idx: self._on_buffering_changed(buf, i))
        self.video_pool[idx] = w
        self.video_stack.addWidget(w)
        return w, True

    def _show_buf_overlay(self) -> None:
        if not sip.isdeleted(self) and not self.poster_wrap.isVisible():
            self.buf_spinner.start()
            self.buf_overlay.show()
            self.buf_overlay.raise_()

    def _on_buffering_changed(self, buffering: bool, src_idx: int = -1) -> None:
        if sip.isdeleted(self) or (src_idx != -1 and src_idx != self.index):
            return
        if buffering and not self.poster_wrap.isVisible():
            if not self._buf_show_timer.isActive() and not self.buf_overlay.isVisible():
                self._buf_show_timer.start(200)
        else:
            self._buf_show_timer.stop()
            self.buf_spinner.stop()
            self.buf_overlay.hide()

    def _on_cache_changed(self, ranges: list, src_idx: int = -1) -> None:
        if sip.isdeleted(self) or (src_idx != -1 and src_idx != self.index):
            return
        if self._duration <= 0 or not ranges:
            self.seek_slider.set_buffered_ranges([])
            return
        norm = []
        for seg in ranges:
            if isinstance(seg, dict):
                s_sec = float(seg.get("start", 0.0))
                e_sec = float(seg.get("end", 0.0))
                # 若尚未缓冲至文件末尾，保守预留 1.0s 音画对齐余量避免虚标边缘
                if e_sec < self._duration - 0.8:
                    e_sec = max(s_sec, e_sec - 1.0)
                s = s_sec / self._duration
                e = e_sec / self._duration
                if e > s:
                    norm.append((s, e))
        self.seek_slider.set_buffered_ranges(norm)

    def _on_time_changed(self, pos: float, src_idx: int = -1) -> None:
        if sip.isdeleted(self) or (src_idx != -1 and src_idx != self.index):
            return
        if pos > 0.02:
            self._load_timeout_timer.stop()
            self.spinner.stop()
            if self.poster_wrap.isVisible():
                self.poster_wrap.hide()
                p = self.mpv_widget.player if self.mpv_widget else None
                paused = bool(p.pause) if p else False
                self.center_pause_wrap.setVisible(paused)
        if not self._seeking and not self._seek_hold and self._duration > 0:
            self.seek_slider.blockSignals(True)
            self.seek_slider.setValue(int((pos / self._duration) * 1000))
            self.seek_slider.blockSignals(False)
        self.time_lbl.setText(f"{self._fmt_time(pos)} / {self._fmt_time(self._duration)}")

    def _on_duration_changed(self, dur: float, src_idx: int = -1) -> None:
        if not sip.isdeleted(self) and dur > 0 and (src_idx == -1 or src_idx == self.index):
            self._duration = dur

    def _on_pause_changed(self, paused: bool, src_idx: int = -1) -> None:
        if sip.isdeleted(self) or (src_idx != -1 and src_idx != self.index):
            return
        self.play_btn.set_icon_kind("play" if paused else "pause")
        if not self.poster_wrap.isVisible():
            self.center_pause_wrap.setVisible(paused)
            if paused:
                self.center_pause_wrap.raise_()

    def _on_eof_changed(self, eof: bool, src_idx: int = -1) -> None:
        if eof and not sip.isdeleted(self) and (src_idx == -1 or src_idx == self.index):
            self.play_btn.set_icon_kind("play")
            if not self.poster_wrap.isVisible():
                self.center_pause_wrap.show()
                self.center_pause_wrap.raise_()

    def _toggle_play(self) -> None:
        p = self.mpv_widget.player if self.mpv_widget else None
        if p:
            if p.eof_reached:
                p.seek(0, reference="absolute")
                p.pause = False
            else:
                p.pause = not bool(p.pause)

    def _on_seek_released(self) -> None:
        self._seeking = False
        self._on_seek_to(self.seek_slider.value())

    def _poll_cache_ranges(self) -> None:
        if sip.isdeleted(self) or self.stack.currentIndex() != 1 or not self.mpv_widget:
            return
        p = self.mpv_widget.player
        if p and self._duration > 0:
            try:
                cs = p.demuxer_cache_state
                if isinstance(cs, dict):
                    self._on_cache_changed(cs.get("seekable-ranges") or [], self.index)
            except Exception:
                pass

    def _on_seek_to(self, slider_val: int) -> None:
        p = self.mpv_widget.player if self.mpv_widget else None
        if p and self._duration > 0:
            target = min((slider_val / 1000.0) * self._duration, max(0.0, self._duration - 0.35))
            self._seek_hold = True
            QTimer.singleShot(350, lambda: (not sip.isdeleted(self)) and setattr(self, "_seek_hold", False))
            try:
                was_eof = bool(p.eof_reached)
                p.command("seek", f"{target:.3f}", "absolute")
                if was_eof:
                    p.pause = False
            except Exception:
                pass

    def _toggle_mute(self) -> None:
        self._muted = not self._muted
        if self._muted:
            self._last_vol = max(10, self.vol_slider.value())
            self.vol_slider.setValue(0)
            self.vol_btn.set_icon_kind("mute")
        else:
            self.vol_slider.setValue(self._last_vol)
            self.vol_btn.set_icon_kind("volume")

    def _on_vol_changed(self, val: int) -> None:
        for w in self.video_pool.values():
            if w.player:
                w.player.volume = val
                w.player.mute = (val == 0)
        self._muted = (val == 0)
        self.vol_btn.set_icon_kind("mute" if val == 0 else "volume")

    def _on_load_timeout(self) -> None:
        if not sip.isdeleted(self) and self.poster_wrap.isVisible():
            self.spinner.stop()
            self.poster_hint.setText("视频缓冲较慢或网络超时，可滚轮切换下一个")

    def _prev(self) -> None:
        if self.index > 0:
            self.index -= 1
            self._load_current()

    def _next(self) -> None:
        if self.index < len(self.media_items) - 1:
            self.index += 1
            self._load_current()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Left:
            self._prev()
        elif event.key() == Qt.Key_Right:
            self._next()
        elif event.key() == Qt.Key_Space and self.stack.currentIndex() == 1:
            self._toggle_play()
        else:
            super().keyPressEvent(event)

    def _load_current(self) -> None:
        if self.mpv_widget and self.mpv_widget.player:
            try:
                self.mpv_widget.player.pause = True
            except Exception:
                pass
        self._load_timeout_timer.stop()
        self.spinner.stop()
        self._buf_show_timer.stop()
        self.buf_spinner.stop()
        self.buf_overlay.hide()
        self.center_pause_wrap.hide()
        self._update_strip_highlight()

        item = self.media_items[self.index]
        kind = item.get("type", "image")
        title = item.get("title", "")
        kind_tag = "宣传片" if kind == "video" else "商店截图"
        suffix = f" · {title}" if title else ""
        self._title_lbl.setText(f"{kind_tag}  ({self.index + 1} / {len(self.media_items)}){suffix}")

        if kind == "video":
            self.stack.setCurrentIndex(1)
            w, is_new = self._get_or_create_video(self.index)
            self.mpv_widget = w
            self.video_stack.setCurrentWidget(w)

            p = w.player
            if p:
                p.volume = self.vol_slider.value()
                p.mute = (self.vol_slider.value() == 0)

            already_started = False
            if not is_new and p:
                try:
                    t_pos = p.time_pos or 0.0
                    dur = p.duration or 0.0
                    if dur > 0 or t_pos > 0.02:
                        already_started = True
                        self._duration = float(dur)
                        if p.eof_reached:
                            p.seek(0, reference="absolute")
                            t_pos = 0.0
                        p.pause = False
                        self.play_btn.set_icon_kind("pause")
                        self.seek_slider.blockSignals(True)
                        self.seek_slider.setValue(int((t_pos / dur) * 1000) if dur > 0 else 0)
                        self.seek_slider.blockSignals(False)
                        self.time_lbl.setText(f"{self._fmt_time(t_pos)} / {self._fmt_time(dur)}")
                        cs = p.demuxer_cache_state
                        if isinstance(cs, dict):
                            self._on_cache_changed(cs.get("seekable-ranges") or [], self.index)
                except Exception:
                    already_started = False

            if already_started:
                self.poster_wrap.hide()
            else:
                self._duration = 0.0
                self.seek_slider.setValue(0)
                self.seek_slider.set_buffered_ranges([])
                self.time_lbl.setText("00:00 / 00:00")
                self.play_btn.set_icon_kind("pause")
                self.poster_wrap.show()
                self.poster_wrap.raise_()
                self.poster_hint.setText("正在缓冲视频...")
                self.spinner.start()
                self._load_timeout_timer.start(14000)
                self._load_video_poster(item.get("thumb", ""))
                if is_new:
                    w.play_url(item.get("url", ""))
                elif p:
                    w.play_url(item.get("url", ""))
        else:
            self.stack.setCurrentIndex(0)
            self._load_image(item.get("url", ""))

    def _load_video_poster(self, thumb_url: str) -> None:
        self._poster_pixmap = None
        self.poster_lbl.setPixmap(QPixmap())
        if not thumb_url:
            return
        cache_file = IMAGE_CACHE_DIR / f"{hashlib.md5(thumb_url.encode('utf-8')).hexdigest()}.jpg"
        if cache_file.is_file():
            pix = QPixmap(str(cache_file))
            if not pix.isNull():
                self._poster_pixmap = pix
                self._refresh_poster_pixmap()
                return

        def _fetch():
            r = _get_img_session().get(thumb_url, timeout=8)
            r.raise_for_status()
            cache_file.write_bytes(r.content)
            return r.content

        def _ok(data: bytes):
            if sip.isdeleted(self):
                return
            pix = QPixmap()
            if pix.loadFromData(data):
                self._poster_pixmap = pix
                self._refresh_poster_pixmap()

        run_async(_fetch, on_success=_ok)

    def _show_image_bytes(self, url: str, data: bytes) -> None:
        if sip.isdeleted(self):
            return
        cur = self.media_items[self.index]
        if cur.get("type") != "image" or cur.get("url") != url:
            return
        pix = QPixmap()
        if pix.loadFromData(data):
            scaled = pix.scaled(self.img_lbl.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.img_lbl.setPixmap(scaled)

    def _load_image(self, url: str) -> None:
        if url in _IMAGE_VIEWER_CACHE:
            self._show_image_bytes(url, _IMAGE_VIEWER_CACHE[url])
            return
        cache_file = IMAGE_CACHE_DIR / f"full_{hashlib.md5(url.encode('utf-8')).hexdigest()}.jpg"
        if cache_file.is_file():
            data = cache_file.read_bytes()
            _IMAGE_VIEWER_CACHE[url] = data
            self._show_image_bytes(url, data)
            return

        self.img_lbl.setText("正在加载高清大图...")
        self.img_lbl.setPixmap(QPixmap())

        def _fetch() -> bytes:
            r = _get_img_session().get(url, timeout=12)
            r.raise_for_status()
            _IMAGE_VIEWER_CACHE[url] = r.content
            try:
                cache_file.write_bytes(r.content)
            except Exception:
                pass
            return r.content

        run_async(
            _fetch,
            on_success=lambda data: self._show_image_bytes(url, data),
            on_error=lambda _: (not sip.isdeleted(self)) and self.img_lbl.setText("高清大图加载失败"),
        )

    def _shutdown_mpv(self) -> None:
        self._cache_poll_timer.stop()
        self._load_timeout_timer.stop()
        self._buf_show_timer.stop()
        self.buf_spinner.stop()
        for w in self.video_pool.values():
            w.shutdown()
        self.video_pool.clear()
        self.mpv_widget = None

    def done(self, r: int) -> None:
        self._shutdown_mpv()
        super().done(r)

    def closeEvent(self, event) -> None:
        self._shutdown_mpv()
        super().closeEvent(event)


class GameDetailDialog(FramelessDialog):
    """游戏详情暗色圆角弹窗：独立线程异步拉取详情、评测与媒体画廊，全屏时自动等比放大。"""

    details_loaded_signal = pyqtSignal(object)
    reviews_loaded_signal = pyqtSignal(object)

    def __init__(
        self,
        appid: str,
        name: str,
        header_image: str = "",
        on_unlock: Optional[Callable[[str, str], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(f"游戏详情 · {name}", parent)
        self.appid = str(appid)
        self.game_name = name
        host = parent.window() if parent else None
        if host and (host.isMaximized() or host.width() > 1400):
            self.resize(max(780, int(host.width() * 0.78)), max(640, int(host.height() * 0.84)))
        else:
            self.resize(780, 640)
        self.details_loaded_signal.connect(self._apply_details)
        self.reviews_loaded_signal.connect(self._apply_reviews)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        container = QWidget()
        self._content = QVBoxLayout(container)
        self._content.setContentsMargins(2, 2, 8, 8)
        self._content.setSpacing(14)
        scroll.setWidget(container)
        self.body_layout.addWidget(scroll, 1)

        # 顶部横幅卡片
        hero = QFrame()
        hero.setObjectName("Card")
        hl = QHBoxLayout(hero)
        hl.setContentsMargins(14, 14, 14, 14)
        hl.setSpacing(16)

        self.cover = CoverImageLabel(300, 140)
        self.cover.load_app(self.appid, header_image)
        hl.addWidget(self.cover)

        info_col = QVBoxLayout()
        info_col.setSpacing(6)
        self.title_lbl = QLabel(name)
        self.title_lbl.setStyleSheet("font-size: 18px; font-weight: 700; color: #F8FAFC; border: none;")
        self.title_lbl.setWordWrap(True)
        info_col.addWidget(self.title_lbl)

        self.meta_lbl = QLabel(f"AppID: {self.appid}  |  正在加载详细信息...")
        self.meta_lbl.setObjectName("MutedText")
        self.meta_lbl.setWordWrap(True)
        info_col.addWidget(self.meta_lbl)

        self.hero_review_lbl = QLabel("Steam 评价: 加载中...")
        self.hero_review_lbl.setStyleSheet("color: #94A3B8; font-size: 12.5px; font-weight: 600; border: none;")
        self.hero_review_lbl.setWordWrap(True)
        info_col.addWidget(self.hero_review_lbl)

        self.tags_lbl = QLabel("")
        self.tags_lbl.setStyleSheet("color: #93C5FD; font-size: 12px; border: none;")
        self.tags_lbl.setWordWrap(True)
        info_col.addWidget(self.tags_lbl)

        self.price_lbl = QLabel("")
        self.price_lbl.setStyleSheet("color: #10B981; font-size: 13px; font-weight: 600; border: none;")
        info_col.addWidget(self.price_lbl)
        info_col.addStretch()
        hl.addLayout(info_col, 1)
        self._content.addWidget(hero)

        # 游戏简介卡片
        desc_card = QFrame()
        desc_card.setObjectName("Card")
        dl = QVBoxLayout(desc_card)
        dl.setContentsMargins(16, 14, 16, 14)
        dl.setSpacing(8)
        dt = QLabel("游戏简介")
        dt.setObjectName("SectionTitle")
        dl.addWidget(dt)
        self.desc_lbl = QLabel("正在加载游戏简介...")
        self.desc_lbl.setWordWrap(True)
        self.desc_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px; line-height: 1.55; border: none;")
        dl.addWidget(self.desc_lbl)
        self._content.addWidget(desc_card)

        # 游戏媒体区（宣传视频 + 全部商店截图，可点击预览大图/播放视频）
        shots_card = QFrame()
        shots_card.setObjectName("Card")
        sl = QVBoxLayout(shots_card)
        sl.setContentsMargins(16, 14, 16, 14)
        sl.setSpacing(10)
        self.media_title = QLabel("商店视频与截图")
        self.media_title.setObjectName("SectionTitle")
        sl.addWidget(self.media_title)

        media_scroll = QScrollArea()
        media_scroll.setWidgetResizable(True)
        media_scroll.setFixedHeight(152)
        media_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        media_container = QWidget()
        self.shots_row = QHBoxLayout(media_container)
        self.shots_row.setContentsMargins(0, 0, 0, 6)
        self.shots_row.setSpacing(10)
        self.shots_hint = QLabel("正在加载视频与截图...")
        self.shots_hint.setObjectName("MutedText")
        self.shots_row.addWidget(self.shots_hint)
        self.shots_row.addStretch()
        media_scroll.setWidget(media_container)
        sl.addWidget(media_scroll)
        self._content.addWidget(shots_card)

        # Steam 评测概览卡片
        reviews_card = QFrame()
        reviews_card.setObjectName("Card")
        self._reviews_layout = QVBoxLayout(reviews_card)
        self._reviews_layout.setContentsMargins(16, 14, 16, 14)
        self._reviews_layout.setSpacing(10)
        rt = QLabel("Steam 用户评测与热门评论")
        rt.setObjectName("SectionTitle")
        self._reviews_layout.addWidget(rt)

        self.summary_row = QHBoxLayout()
        self.summary_row.setSpacing(12)
        self.review_summary_hint = QLabel("正在加载 Steam 评测概览...")
        self.review_summary_hint.setObjectName("MutedText")
        self.summary_row.addWidget(self.review_summary_hint)
        self.summary_row.addStretch()
        self._reviews_layout.addLayout(self.summary_row)

        self.comments_box = QVBoxLayout()
        self.comments_box.setSpacing(10)
        self.comments_hint = QLabel("正在加载玩家热门评论...")
        self.comments_hint.setObjectName("MutedText")
        self.comments_box.addWidget(self.comments_hint)
        self._reviews_layout.addLayout(self.comments_box)

        self._content.addWidget(reviews_card)
        self._content.addStretch()

        # 底部操作栏
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        if on_unlock:
            unlock_btn = QPushButton("一键入库")
            unlock_btn.setObjectName("SuccessButton")
            unlock_btn.clicked.connect(lambda: (on_unlock(self.appid, self.game_name), self.accept()))
            btn_row.addWidget(unlock_btn)

        store_btn = QPushButton("Steam 商店")
        store_btn.setObjectName("PrimaryButton")
        store_btn.clicked.connect(lambda: webbrowser.open(f"https://store.steampowered.com/app/{self.appid}"))
        db_btn = QPushButton("SteamDB")
        db_btn.clicked.connect(lambda: webbrowser.open(f"https://steamdb.info/app/{self.appid}/"))
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.reject)

        btn_row.addWidget(store_btn)
        btn_row.addWidget(db_btn)
        btn_row.addStretch()
        btn_row.addWidget(close_btn)
        self.body_layout.addLayout(btn_row)

        self._load_details()
        self._load_reviews()

    def _load_reviews(self) -> None:
        from services.game_service import fetch_steam_reviews

        def _worker() -> None:
            try:
                res = fetch_steam_reviews(self.appid, limit=8)
            except Exception:
                res = {"summary": [], "reviews": []}
            if not sip.isdeleted(self):
                self.reviews_loaded_signal.emit(res)

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_reviews(self, data: Dict[str, Any]) -> None:
        if sip.isdeleted(self):
            return
        summaries = data.get("summary", [])
        reviews = data.get("reviews", [])

        # 渲染全部评测 / 最近评测概览（同时更新顶部 hero_review_lbl）
        self.review_summary_hint.setVisible(False)
        if not summaries:
            self.hero_review_lbl.setText("Steam 评价: 暂无足够评测")
            self.review_summary_hint.setText("暂无 Steam 评测概览")
            self.review_summary_hint.setVisible(True)
        else:
            hero_parts = []
            for item in summaries:
                rat = item["rating"]
                pct = item.get("pct", "")
                if "好评" in rat or "Positive" in rat:
                    col = "#66C0F4"
                elif "褒贬" in rat or "Mixed" in rat:
                    col = "#F59E0B"
                else:
                    col = "#EF4444"
                pct_str = f" ({pct})" if pct else ""
                hero_parts.append(f"{item['label']}：<span style='color:{col};'>{rat}{pct_str}</span>")
                box = QFrame()
                box.setStyleSheet(
                    "QFrame { background-color: #141821; border: 1px solid #2A3244; border-radius: 10px; }"
                )
                bl = QVBoxLayout(box)
                bl.setContentsMargins(12, 10, 12, 10)
                bl.setSpacing(4)
                top = QLabel(f"{item['label']}：<span style='color:{col}; font-weight:700;'>{rat}{pct_str}</span>")
                top.setStyleSheet("font-size: 13px; color: #E2E8F0; border: none;")
                bl.addWidget(top)
                if item.get("desc"):
                    sub = QLabel(item["desc"])
                    sub.setWordWrap(True)
                    sub.setStyleSheet("font-size: 11.5px; color: #94A3B8; border: none;")
                    bl.addWidget(sub)
                self.summary_row.insertWidget(self.summary_row.count() - 1, box, 1)
            self.hero_review_lbl.setText("  |  ".join(hero_parts))

        # 渲染玩家热门评论
        self.comments_hint.setVisible(False)
        if not reviews:
            self.comments_hint.setText("暂无中文玩家评论")
            self.comments_hint.setVisible(True)
            return

        for rv in reviews:
            rec = rv.get("recommended", True)
            accent = "#3B82F6" if rec else "#EF4444"
            badge_bg = "rgba(59, 130, 246, 35)" if rec else "rgba(239, 68, 68, 35)"
            badge_txt = "👍 推荐" if rec else "👎 不推荐"

            rcard = QFrame()
            rcard.setStyleSheet(
                "QFrame { background-color: #141821; border: 1px solid #262E3F; border-radius: 10px; }"
            )
            rl = QVBoxLayout(rcard)
            rl.setContentsMargins(12, 10, 12, 10)
            rl.setSpacing(6)

            head = QHBoxLayout()
            head.setSpacing(8)
            badge = QLabel(badge_txt)
            badge.setStyleSheet(
                f"background-color: {badge_bg}; color: {accent}; border-radius: 6px; "
                "padding: 2px 8px; font-size: 11.5px; font-weight: 700; border: none;"
            )
            author = QLabel(rv.get("author", "Steam 玩家"))
            author.setStyleSheet("font-size: 12.5px; font-weight: 600; color: #F1F5F9; border: none;")
            meta = QLabel("  ·  ".join(x for x in (rv.get("hours", ""), rv.get("date", "")) if x))
            meta.setStyleSheet("font-size: 11.5px; color: #64748B; border: none;")
            head.addWidget(badge)
            head.addWidget(author)
            head.addStretch()
            head.addWidget(meta)
            rl.addLayout(head)

            body = QLabel(rv.get("body", ""))
            body.setWordWrap(True)
            body.setTextInteractionFlags(Qt.TextSelectableByMouse)
            body.setStyleSheet("font-size: 12.5px; color: #CBD5E1; line-height: 1.5; border: none;")
            rl.addWidget(body)

            if rv.get("helpful"):
                hlp = QLabel(rv["helpful"])
                hlp.setStyleSheet("font-size: 11px; color: #64748B; border: none;")
                rl.addWidget(hlp)

            self.comments_box.addWidget(rcard)

    def _load_details(self) -> None:
        def _worker() -> None:
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0.0.0"}
            result = None
            for cc in ("cn", "us"):
                try:
                    r = requests.get(
                        f"https://store.steampowered.com/api/appdetails?appids={self.appid}&l=schinese&cc={cc}",
                        headers=headers,
                        timeout=8,
                    )
                    if r.status_code == 200:
                        entry = r.json().get(self.appid, {})
                        if entry.get("success") and isinstance(entry.get("data"), dict):
                            result = entry["data"]
                            break
                except Exception:
                    pass
            if not sip.isdeleted(self):
                self.details_loaded_signal.emit(result)

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_details(self, data: Optional[Dict[str, Any]]) -> None:
        if sip.isdeleted(self):
            return
        if not data:
            self.meta_lbl.setText(f"AppID: {self.appid}  |  暂无商店详情")
            self.desc_lbl.setText("未能从 Steam 商店获取到该游戏的详细描述。")
            self.shots_hint.setText("暂无截图")
            return

        real_name = data.get("name") or self.game_name
        self.game_name = real_name
        self.title_lbl.setText(real_name)

        devs = ", ".join(data.get("developers") or []) or "未知开发商"
        pubs = ", ".join(data.get("publishers") or []) or "未知发行商"
        rel = (data.get("release_date") or {}).get("date") or "未知日期"
        dlc_cnt = len(data.get("dlc") or [])
        self.meta_lbl.setText(f"AppID: {self.appid}  |  开发商: {devs}  |  发行商: {pubs}\n发行日期: {rel}  |  包含 DLC: {dlc_cnt} 个")

        genres = [g.get("description", "") for g in (data.get("genres") or []) if g.get("description")]
        if genres:
            self.tags_lbl.setText("类型标签: " + " · ".join(genres))

        if data.get("is_free"):
            self.price_lbl.setText("免费游玩")
        elif isinstance(data.get("price_overview"), dict):
            po = data["price_overview"]
            disc = po.get("discount_percent", 0)
            final_p = po.get("final_formatted", "")
            self.price_lbl.setText(f"国区价格: {final_p}" + (f" (-{disc}%)" if disc else ""))

        desc = (data.get("short_description") or "").strip()
        self.desc_lbl.setText(desc or "暂无简介")

        # 加载全部视频与全部商店截图
        movies = data.get("movies") or []
        shots = data.get("screenshots") or []
        self.media_title.setText(f"商店视频与截图（视频 {len(movies)} 个 · 截图 {len(shots)} 张，点击可放大/播放）")
        self.shots_hint.setVisible(False)
        if not movies and not shots:
            self.shots_hint.setText("暂无视频或截图")
            self.shots_hint.setVisible(True)
            return

        media_items: List[Dict[str, str]] = []
        for mv in movies:
            video_url = (
                mv.get("hls_h264")
                or (mv.get("mp4") or {}).get("max")
                or (mv.get("mp4") or {}).get("480")
                or mv.get("dash_h264")
                or ""
            )
            if video_url:
                media_items.append(
                    {
                        "type": "video",
                        "url": video_url,
                        "thumb": (mv.get("thumbnail") or "").replace(
                            "shared.fastly.steamstatic.com", "shared.akamai.steamstatic.com"
                        ),
                        "title": mv.get("name") or "宣传视频",
                    }
                )
        for s in shots:
            full_url = (s.get("path_full") or s.get("path_thumbnail") or "").replace(
                "shared.fastly.steamstatic.com", "shared.akamai.steamstatic.com"
            )
            thumb_url = (s.get("path_thumbnail") or s.get("path_full") or "").replace(
                "shared.fastly.steamstatic.com", "shared.akamai.steamstatic.com"
            )
            media_items.append(
                {
                    "type": "image",
                    "url": full_url,
                    "thumb": thumb_url,
                    "title": "",
                }
            )

        # 画廊横向栏最多先渲染前 14 张缩略图防止瞬时创建过多控件卡顿，点开预览框仍可翻看全部视频与截图
        for idx, item in enumerate(media_items[:14]):
            is_vid = item["type"] == "video"
            thumb = ClickableMediaThumb(214, 120, is_video=is_vid, badge_text="▶ 宣传片")
            thumb.setToolTip(f"点击播放：{item['title']}" if is_vid else "点击查看大图")
            thumb.load_url(item["thumb"])
            thumb.clicked.connect(lambda i=idx, items=media_items: self._open_media_viewer(items, i))
            self.shots_row.insertWidget(self.shots_row.count() - 1, thumb)

    def _open_media_viewer(self, media_items: List[Dict[str, str]], index: int) -> None:
        if not media_items:
            return
        dlg = MediaViewerDialog(media_items, index, parent=self)
        dlg.exec_()
