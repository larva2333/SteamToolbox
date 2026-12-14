import webbrowser
from typing import Dict, List

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from config import DEFAULT_RESOURCES, config
from services.drm_service import extract_and_submit_drm_ticket
from ui.widgets import ElidedLabel, FramelessDialog, run_async


class AddResourceDialog(FramelessDialog):
    def __init__(self, parent=None) -> None:
        super().__init__("添加自定义网站", parent)
        self.setFixedWidth(400)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("网站名称（如：我的游戏站）")
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("网址（https://...）")
        self.cat_edit = QLineEdit("自定义")
        self.cat_edit.setPlaceholderText("分类（如：工具 / 游戏 / 联机）")

        self.body_layout.addWidget(QLabel("网站名称"))
        self.body_layout.addWidget(self.name_edit)
        self.body_layout.addWidget(QLabel("网站地址"))
        self.body_layout.addWidget(self.url_edit)
        self.body_layout.addWidget(QLabel("分类"))
        self.body_layout.addWidget(self.cat_edit)

        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("添加")
        ok.setObjectName("PrimaryButton")
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        self.body_layout.addLayout(row)


class ToolsPage(QWidget):
    toast_signal = pyqtSignal(str, str)
    drm_log_signal = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        self._cards: List[QFrame] = []
        self._current_cols = 0
        self._relayout_timer = QTimer(self)
        self._relayout_timer.setSingleShot(True)
        self._relayout_timer.timeout.connect(self._relayout_cards)
        self._init_ui()
        self.drm_log_signal.connect(self.drm_log.appendPlainText)
        self._render_resources()

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(14)

        tabs = QTabWidget()
        tabs.addTab(self._build_nav_tab(), "资源导航")
        tabs.addTab(self._build_drm_tab(), "D 授权提取工具")
        root.addWidget(tabs)

    def _build_nav_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)

        bar = QHBoxLayout()
        self.res_search = QLineEdit()
        self.res_search.setPlaceholderText("搜索资源名称或分类...")
        self.res_search.textChanged.connect(self._render_resources)
        bar.addWidget(self.res_search, 1)

        self.cat_combo = QComboBox()
        self.cat_combo.addItems(["全部分类", "Steam", "工具", "游戏", "清单", "联机", "自定义"])
        self.cat_combo.currentTextChanged.connect(self._render_resources)
        bar.addWidget(self.cat_combo)

        add_btn = QPushButton("+ 添加网站")
        add_btn.setObjectName("PrimaryButton")
        add_btn.clicked.connect(self._add_custom_resource)
        bar.addWidget(add_btn)
        layout.addLayout(bar)

        self.res_scroll = QScrollArea()
        self.res_scroll.setWidgetResizable(True)
        self.res_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.res_container = QWidget()
        self.res_grid = QGridLayout(self.res_container)
        self.res_grid.setContentsMargins(2, 2, 8, 8)
        self.res_grid.setSpacing(14)
        self.res_grid.setAlignment(Qt.AlignTop)
        self.res_scroll.setWidget(self.res_container)
        layout.addWidget(self.res_scroll, 1)
        return w

    def _all_resources(self) -> List[Dict]:
        hidden = set(config.data.get("hidden_default_resources", []))
        items = [dict(r, is_custom=False) for r in DEFAULT_RESOURCES if r["name"] not in hidden]
        for r in config.data.get("custom_resources", []):
            items.append(dict(r, is_custom=True))
        return items

    def _calc_cols(self) -> int:
        avail = max(300, self.res_scroll.viewport().width() - 12)
        return max(1, (avail + 14) // (270 + 14))

    def _apply_grid_stretch(self, cols: int) -> None:
        for c in range(12):
            self.res_grid.setColumnStretch(c, 1 if c < cols else 0)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._relayout_cards()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._relayout_cards()

    def _relayout_cards(self) -> None:
        if not self._cards or getattr(self, "_relayouting", False):
            return
        cols = self._calc_cols()
        if cols == self._current_cols:
            return
        self._relayouting = True
        try:
            self._current_cols = cols
            while self.res_grid.count():
                self.res_grid.takeAt(0)
            self._apply_grid_stretch(cols)
            for idx, card in enumerate(self._cards):
                self.res_grid.addWidget(card, idx // cols, idx % cols)
        finally:
            self._relayouting = False

    def _render_resources(self) -> None:
        while self.res_grid.count():
            it = self.res_grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self._cards.clear()

        q = self.res_search.text().strip().lower()
        cat = self.cat_combo.currentText()
        items = []
        for r in self._all_resources():
            if cat != "全部分类" and r.get("category") != cat:
                continue
            if q and q not in r.get("name", "").lower() and q not in r.get("category", "").lower():
                continue
            items.append(r)

        cols = self._calc_cols()
        self._current_cols = cols
        self._apply_grid_stretch(cols)
        for idx, r in enumerate(items):
            card = QFrame()
            card.setObjectName("GameCard")
            card.setMinimumWidth(250)
            card.setFixedHeight(124)
            card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            cl = QVBoxLayout(card)
            cl.setContentsMargins(14, 12, 14, 12)
            cl.setSpacing(6)

            top = QHBoxLayout()
            name_lbl = ElidedLabel(r["name"])
            name_lbl.setStyleSheet("font-size: 14px; font-weight: 600; color: #F8FAFC; background: transparent;")
            top.addWidget(name_lbl, 1)
            cat_lbl = QLabel(r.get("category", "工具"))
            cat_lbl.setStyleSheet(
                "background-color: rgba(59,130,246,28); color: #93C5FD; "
                "border-radius: 6px; padding: 2px 8px; font-size: 11px;"
            )
            top.addWidget(cat_lbl)
            cl.addLayout(top)

            url_lbl = ElidedLabel(r["url"])
            url_lbl.setObjectName("MutedText")
            cl.addWidget(url_lbl)
            cl.addStretch()

            btn_row = QHBoxLayout()
            open_btn = QPushButton("打开网站")
            open_btn.setObjectName("PrimaryButton")
            open_btn.clicked.connect(lambda _, u=r["url"]: webbrowser.open(u))
            btn_row.addWidget(open_btn, 1)
            if r.get("is_custom"):
                del_btn = QPushButton("删除")
                del_btn.setObjectName("DangerButton")
                del_btn.clicked.connect(lambda _, u=r["url"], n=r["name"]: self._remove_custom(n, u))
                btn_row.addWidget(del_btn)
            cl.addLayout(btn_row)

            self._cards.append(card)
            self.res_grid.addWidget(card, idx // cols, idx % cols)

    def _add_custom_resource(self) -> None:
        dlg = AddResourceDialog(self)
        if dlg.exec_():
            name = dlg.name_edit.text().strip()
            url = dlg.url_edit.text().strip()
            cat = dlg.cat_edit.text().strip() or "自定义"
            if not name or not url:
                self.toast_signal.emit("请填写完整名称和网址", "warning")
                return
            if not url.startswith(("http://", "https://")):
                url = "https://" + url
            customs = config.data.setdefault("custom_resources", [])
            customs.append({"name": name, "url": url, "category": cat, "color": "#3B82F6"})
            config.save()
            self._render_resources()
            self.toast_signal.emit(f"已添加 {name}", "success")

    def _remove_custom(self, name: str, url: str) -> None:
        customs = config.data.get("custom_resources", [])
        config.data["custom_resources"] = [c for c in customs if not (c["name"] == name and c["url"] == url)]
        config.save()
        self._render_resources()
        self.toast_signal.emit(f"已删除 {name}", "info")

    def _build_drm_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)

        tip = QLabel("使用说明：请确保 Steam 客户端已运行且已登录，账号拥有目标游戏并已安装。")
        tip.setObjectName("MutedText")
        layout.addWidget(tip)

        row = QHBoxLayout()
        self.drm_appid = QLineEdit()
        self.drm_appid.setPlaceholderText("输入需要提取 D 授权的游戏 AppID...")
        row.addWidget(self.drm_appid, 1)

        run_btn = QPushButton("提取并提交")
        run_btn.setObjectName("SuccessButton")
        run_btn.clicked.connect(self._run_drm)
        row.addWidget(run_btn)
        layout.addLayout(row)

        self.drm_log = QPlainTextEdit()
        self.drm_log.setReadOnly(True)
        self.drm_log.setStyleSheet("font-family: Consolas, monospace; font-size: 12.5px;")
        layout.addWidget(self.drm_log, 1)
        return w

    def _run_drm(self) -> None:
        aid = self.drm_appid.text().strip()
        if not aid.isdigit():
            self.toast_signal.emit("请输入有效的数字 AppID", "warning")
            return
        self.drm_log_signal.emit(f"--- 开始处理 AppID: {aid} ---")

        def _done(res):
            ok, msg = res
            self.drm_log_signal.emit(msg)
            self.toast_signal.emit(msg, "success" if ok else "error")

        run_async(
            lambda: extract_and_submit_drm_ticket(aid, lambda m: self.drm_log_signal.emit(m)),
            on_success=_done,
            on_error=lambda e: self.toast_signal.emit(f"执行异常: {e}", "error"),
        )
