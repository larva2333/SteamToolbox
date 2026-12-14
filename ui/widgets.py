import hashlib
import json
import os
import re
import subprocess
import sys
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
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from config import DEFAULT_CACHE_DIR, IMAGE_CACHE_DIR, config
from ui.webview_player import (
    clear_player_ipc,
    ensure_player_server,
    pop_player_events,
    prefetch_hls_video,
    push_player_cmd,
    warmup_webview2,
)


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
_NET_SEMAPHORE = threading.Semaphore(10)
_THREAD_LOCAL = threading.local()
QThreadPool.globalInstance().setMaxThreadCount(max(12, QThreadPool.globalInstance().maxThreadCount()))


def _get_img_session() -> requests.Session:
    s = getattr(_THREAD_LOCAL, "session", None)
    if s is None:
        s = requests.Session()
        s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0.0.0"})
        adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16)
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

                # 优先尝试实测更快的 fastly 节点，akamai 作为兜底
                expanded = []
                for u in candidates:
                    if "shared.akamai.steamstatic.com" in u:
                        expanded.append(u.replace("shared.akamai.steamstatic.com", "shared.fastly.steamstatic.com"))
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
                                "shared.akamai.steamstatic.com", "shared.fastly.steamstatic.com"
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
    """Steam 商店经典款媒体预览框：Edge WebView2 + hls.js 轻量内核 + 底部缩略图快速切换 + 滚轮切换。"""

    def __init__(self, media_items: List[Dict[str, str]], start_index: int = 0, parent: Optional[QWidget] = None) -> None:
        super().__init__("商店媒体预览", parent)
        self.media_items = media_items
        self.index = max(0, min(start_index, len(media_items) - 1))
        self._wheel_locked = False
        self._thumb_btns: List[QPushButton] = []
        self._player_proc: Optional[subprocess.Popen] = None
        self._server_port: Optional[int] = None
        clear_player_ipc()

        host = parent.window() if parent else None
        top_host = host
        while top_host and isinstance(top_host, FramelessDialog) and top_host.parentWidget():
            top_host = top_host.parentWidget().window()
        if top_host and (top_host.isMaximized() or top_host.width() > 1400):
            self.resize(max(960, int(top_host.width() * 0.84)), max(690, int(top_host.height() * 0.88)))
        else:
            self.resize(960, 690)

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

        # Page 1: 独立进程 WebView2 视频占位容器（子进程窗口精确贴合在上方，物理隔离杜绝卡死）
        self.video_placeholder = QLabel("正在启动独立播放器...")
        self.video_placeholder.setAlignment(Qt.AlignCenter)
        self.video_placeholder.setMinimumSize(760, 440)
        self.video_placeholder.setStyleSheet("background-color: #090C12; border-radius: 12px; color: #94A3B8;")
        self.stack.addWidget(self.video_placeholder)

        self._ev_timer = QTimer(self)
        self._ev_timer.timeout.connect(self._poll_player_events)
        self._ev_timer.start(60)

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

    def _build_thumb_strip(self) -> None:
        for idx, item in enumerate(self.media_items):
            btn = QPushButton()
            btn.setFixedSize(152, 84)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(
                "QPushButton { background-color: #171E2E; border: 1px solid #2A3447; border-radius: 8px; padding: 0; }"
                "QPushButton:hover { border-color: #3B82F6; }"
            )
            btn.clicked.connect(lambda _=False, i=idx: self._jump_to(i))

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
        cache_file = IMAGE_CACHE_DIR / f"{hashlib.md5(url.encode('utf-8')).hexdigest()}.jpg"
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
                    "QPushButton:hover { border-color: #3B82F6; }"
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
        if not self.thumb_scroll.geometry().contains(self.thumb_scroll.parentWidget().mapFrom(self, event.pos())):
            dy = event.angleDelta().y()
            if dy != 0:
                self._on_main_wheel(dy)
                event.accept()
                return
        super().wheelEvent(event)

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
        elif event.key() == Qt.Key_Space and self.stack.currentIndex() == 1 and self._player_proc:
            push_player_cmd({"op": "toggle"})
        else:
            super().keyPressEvent(event)

    def _poll_player_events(self) -> None:
        if sip.isdeleted(self):
            return
        for ev in pop_player_events():
            if ev.get("type") == "wheel":
                self._on_main_wheel(int(ev.get("dy", 0)))

    def _video_screen_rect(self) -> tuple:
        tl = self.video_placeholder.mapToGlobal(QPoint(0, 0))
        return tl.x(), tl.y(), max(320, self.video_placeholder.width()), max(240, self.video_placeholder.height())

    def _sync_player_geom(self) -> None:
        if self._player_proc and self._player_proc.poll() is None and self.stack.currentIndex() == 1:
            x, y, w, h = self._video_screen_rect()
            push_player_cmd({"op": "geom", "x": x, "y": y, "w": w, "h": h})

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(20, self._sync_player_geom)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_player_geom()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        self._sync_player_geom()

    def _ensure_player_proc(self, idx: int, url: str, thumb: str) -> None:
        if self._player_proc and self._player_proc.poll() is None:
            self._sync_player_geom()
            push_player_cmd({"op": "open", "idx": idx, "url": url, "thumb": thumb})
            return
        port = self._server_port or ensure_player_server()
        self._server_port = port
        x, y, w, h = self._video_screen_rect()
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        args = [str(port), str(x), str(y), str(w), str(h), str(idx), url, thumb]
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--player-worker", *args]
        else:
            worker_script = str(Path(__file__).resolve().parent / "player_worker.py")
            cmd = [sys.executable, worker_script, *args]
        self._player_proc = subprocess.Popen(cmd, creationflags=flags)

    def _load_current(self) -> None:
        self._update_strip_highlight()

        item = self.media_items[self.index]
        kind = item.get("type", "image")
        title = item.get("title", "")
        kind_tag = "宣传片" if kind == "video" else "商店截图"
        suffix = f" · {title}" if title else ""
        self._title_lbl.setText(f"{kind_tag}  ({self.index + 1} / {len(self.media_items)}){suffix}")

        if kind == "video":
            self.stack.setCurrentIndex(1)
            QTimer.singleShot(
                10,
                lambda i=self.index, u=item.get("url", ""), t=item.get("thumb", ""): (
                    (not sip.isdeleted(self)) and self.stack.currentIndex() == 1 and self._ensure_player_proc(i, u, t)
                ),
            )
        else:
            if self._player_proc and self._player_proc.poll() is None:
                push_player_cmd({"op": "hide"})
            self.stack.setCurrentIndex(0)
            self._load_image(item.get("url", ""), item.get("thumb", ""))
            self._prefetch_neighbor_images()

    def _prefetch_neighbor_images(self) -> None:
        for offset in (1, 2, -1):
            ni = self.index + offset
            if 0 <= ni < len(self.media_items):
                it = self.media_items[ni]
                if it.get("type") == "image":
                    u = it.get("url", "")
                    if u and u not in _IMAGE_VIEWER_CACHE:
                        cf = IMAGE_CACHE_DIR / f"full_{hashlib.md5(u.encode('utf-8')).hexdigest()}.jpg"
                        if not cf.is_file():
                            def _pf(url=u, cache_f=cf):
                                with _NET_SEMAPHORE:
                                    r = _get_img_session().get(url, timeout=10)
                                    if r.status_code == 200 and len(r.content) > 200:
                                        _IMAGE_VIEWER_CACHE[url] = r.content
                                        try:
                                            cache_f.write_bytes(r.content)
                                        except Exception:
                                            pass
                            run_async(_pf)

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

    def _load_image(self, url: str, thumb_url: str = "") -> None:
        if url in _IMAGE_VIEWER_CACHE:
            self._show_image_bytes(url, _IMAGE_VIEWER_CACHE[url])
            return
        cache_file = IMAGE_CACHE_DIR / f"full_{hashlib.md5(url.encode('utf-8')).hexdigest()}.jpg"
        if cache_file.is_file():
            data = cache_file.read_bytes()
            _IMAGE_VIEWER_CACHE[url] = data
            self._show_image_bytes(url, data)
            return

        # 优先使用已缓存的缩略图秒速占位铺底，避免黑屏干等
        shown_placeholder = False
        if thumb_url:
            thumb_file = IMAGE_CACHE_DIR / f"{hashlib.md5(thumb_url.encode('utf-8')).hexdigest()}.jpg"
            if thumb_file.is_file():
                tpix = QPixmap(str(thumb_file))
                if not tpix.isNull():
                    self.img_lbl.setPixmap(tpix.scaled(self.img_lbl.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
                    shown_placeholder = True
        if not shown_placeholder:
            self.img_lbl.setText("正在加载高清大图...")
            self.img_lbl.setPixmap(QPixmap())

        def _fetch() -> bytes:
            with _NET_SEMAPHORE:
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
            on_error=lambda _: (not sip.isdeleted(self) and not shown_placeholder) and self.img_lbl.setText("高清大图加载失败"),
        )

    def _shutdown_videos(self) -> None:
        self._ev_timer.stop()
        proc = self._player_proc
        self._player_proc = None
        if proc and proc.poll() is None:
            push_player_cmd({"op": "quit"})

            def _force_kill():
                try:
                    if proc.poll() is None:
                        proc.terminate()
                except Exception:
                    pass

            threading.Timer(0.6, _force_kill).start()

    def done(self, r: int) -> None:
        self._shutdown_videos()
        super().done(r)

    def closeEvent(self, event) -> None:
        self._shutdown_videos()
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
        QTimer.singleShot(150, warmup_webview2)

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
                            "shared.akamai.steamstatic.com", "shared.fastly.steamstatic.com"
                        ),
                        "title": mv.get("name") or "宣传视频",
                    }
                )
        for it in media_items:
            if it["type"] == "video":
                prefetch_hls_video(it["url"])
                break
        for s in shots:
            full_url = (s.get("path_full") or s.get("path_thumbnail") or "").replace(
                "shared.akamai.steamstatic.com", "shared.fastly.steamstatic.com"
            )
            thumb_url = (s.get("path_thumbnail") or s.get("path_full") or "").replace(
                "shared.akamai.steamstatic.com", "shared.fastly.steamstatic.com"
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
