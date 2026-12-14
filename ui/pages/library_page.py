import webbrowser
from pathlib import Path
from typing import Dict, List

from PyQt5 import sip
from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from config import config
from services.launcher_service import configure_and_launch_480
from services.steam_service import delete_lua_file, scan_local_library
from ui.widgets import ConfirmDialog, CoverImageLabel, ElidedLabel, GameDetailDialog, LuaEditorDialog, run_async


class LibraryPage(QWidget):
    toast_signal = pyqtSignal(str, str)

    def __init__(self) -> None:
        super().__init__()
        self._all_games: List[Dict] = []
        self._cards: List[QFrame] = []
        self._current_cols = 3
        self._relayout_timer = QTimer(self)
        self._relayout_timer.setSingleShot(True)
        self._relayout_timer.timeout.connect(self._relayout_cards)
        self._init_ui()
        self.refresh_library()

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(14)

        top_bar = QFrame()
        top_bar.setObjectName("Card")
        tb_layout = QHBoxLayout(top_bar)
        tb_layout.setContentsMargins(14, 10, 14, 10)
        tb_layout.setSpacing(10)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("在本地已入库游戏中搜索 AppID 或名称...")
        self.search_input.textChanged.connect(self._filter_games)
        tb_layout.addWidget(self.search_input, 1)

        self.count_lbl = QLabel("共 0 款游戏")
        self.count_lbl.setObjectName("MutedText")
        tb_layout.addWidget(self.count_lbl)

        refresh_btn = QPushButton("刷新列表")
        refresh_btn.setObjectName("PrimaryButton")
        refresh_btn.clicked.connect(self.refresh_library)
        tb_layout.addWidget(refresh_btn)

        root.addWidget(top_bar)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.grid_container = QWidget()
        self.grid_layout = QGridLayout(self.grid_container)
        self.grid_layout.setContentsMargins(2, 2, 6, 12)
        self.grid_layout.setSpacing(14)
        self.grid_layout.setAlignment(Qt.AlignTop)
        self.scroll.setWidget(self.grid_container)
        root.addWidget(self.scroll, 1)

    def refresh_library(self) -> None:
        run_async(
            scan_local_library,
            on_success=self._on_loaded,
            on_error=lambda e: self.toast_signal.emit(f"扫描本地库失败: {e}", "error"),
        )

    def _on_loaded(self, games: List[Dict]) -> None:
        self._all_games = games
        self._filter_games()

    def _filter_games(self) -> None:
        q = self.search_input.text().strip().lower()
        filtered = [
            g
            for g in self._all_games
            if not q or q in g["appid"].lower() or q in g["name"].lower()
        ]
        self.count_lbl.setText(f"共 {len(filtered)} 款游戏")
        self._render(filtered)

    def _calc_cols(self) -> int:
        avail = max(300, self.scroll.viewport().width() - 12)
        return max(1, (avail + 14) // (286 + 14))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._relayout_cards()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._relayout_cards()

    def _apply_grid_stretch(self, cols: int) -> None:
        for c in range(12):
            self.grid_layout.setColumnStretch(c, 1 if c < cols else 0)

    def _relayout_cards(self) -> None:
        if not self._cards or getattr(self, "_relayouting", False):
            return
        cols = self._calc_cols()
        if cols == self._current_cols:
            return
        self._relayouting = True
        try:
            self._current_cols = cols
            while self.grid_layout.count():
                self.grid_layout.takeAt(0)
            self._apply_grid_stretch(cols)
            for idx, card in enumerate(self._cards):
                self.grid_layout.addWidget(card, idx // cols, idx % cols)
        finally:
            self._relayouting = False

    def _render(self, games: List[Dict]) -> None:
        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._cards.clear()

        if not games:
            self._apply_grid_stretch(1)
            lbl = QLabel("本地 stplug-in 目录暂无已入库游戏（请先检查 Steam 路径或去首页入库）")
            lbl.setObjectName("MutedText")
            self.grid_layout.addWidget(lbl, 0, 0)
            return

        online_map = config.data.get("online_games_480", {})
        cols = self._calc_cols()
        self._current_cols = cols
        self._apply_grid_stretch(cols)
        for idx, g in enumerate(games):
            card = QFrame()
            card.setObjectName("GameCard")
            card.setMinimumWidth(250)
            card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            card.setCursor(Qt.PointingHandCursor)
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 12, 12, 12)
            cl.setSpacing(8)

            cover = CoverImageLabel(262, 126, flexible=True)
            cl.addWidget(cover)

            title = ElidedLabel(g["name"])
            title.setStyleSheet("font-size: 14px; font-weight: 600; color: #F8FAFC; background: transparent;")
            cl.addWidget(title)

            cover.name_resolved.connect(lambda _, nm, lbl=title: (not sip.isdeleted(lbl)) and lbl.setText(nm))
            cover.load_app(g["appid"], g.get("header_image", ""))

            meta = QLabel(f"AppID: {g['appid']}  |  {g['size']} B")
            meta.setObjectName("MutedText")
            cl.addWidget(meta)

            row1 = QHBoxLayout()
            row1.setSpacing(6)
            edit_btn = QPushButton("编辑 Lua")
            edit_btn.clicked.connect(lambda _, item=g: self._edit_lua(item))
            del_btn = QPushButton("移除")
            del_btn.setObjectName("DangerButton")
            del_btn.clicked.connect(lambda _, item=g: self._delete_lua(item))
            row1.addWidget(edit_btn, 1)
            row1.addWidget(del_btn)
            cl.addLayout(row1)

            row2 = QHBoxLayout()
            row2.setSpacing(6)
            has_exe = g["appid"] in online_map and Path(online_map[g["appid"]]).is_file()
            launch_btn = QPushButton("启动480联机" if has_exe else "配置480联机")
            launch_btn.setObjectName("SuccessButton" if has_exe else "PrimaryButton")
            launch_btn.clicked.connect(lambda _, item=g: self._handle_480(item))
            db_btn = QPushButton("SteamDB")
            db_btn.clicked.connect(lambda _, aid=g["appid"]: webbrowser.open(f"https://steamdb.info/app/{aid}/"))
            row2.addWidget(launch_btn, 1)
            row2.addWidget(db_btn)
            cl.addLayout(row2)

            def _make_click_handler(item_data, card_widget):
                def _handler(ev):
                    if ev.button() == Qt.LeftButton:
                        child = card_widget.childAt(ev.pos())
                        if not isinstance(child, QPushButton):
                            self._open_detail(item_data)
                            return
                    QFrame.mouseReleaseEvent(card_widget, ev)
                return _handler

            card.mouseReleaseEvent = _make_click_handler(g, card)
            self._cards.append(card)
            self.grid_layout.addWidget(card, idx // cols, idx % cols)

    def _open_detail(self, item: Dict) -> None:
        dlg = GameDetailDialog(
            appid=item["appid"],
            name=item["name"],
            header_image=item.get("header_image", ""),
            on_unlock=None,
            parent=self.window(),
        )
        dlg.exec_()

    def _edit_lua(self, item: Dict) -> None:
        dlg = LuaEditorDialog(f"编辑 Lua - {item['name']}", Path(item["lua_path"]), self)
        if dlg.exec_():
            self.toast_signal.emit(f"已更新 {item['appid']}.lua", "success")

    def _delete_lua(self, item: Dict) -> None:
        dlg = ConfirmDialog(
            "确认移除",
            f"确定要删除 {item['name']} ({item['appid']}.lua) 吗？\n删除后重启 Steam 生效。",
            confirm_text="确认移除",
            danger=True,
            parent=self,
        )
        if dlg.exec_():
            if delete_lua_file(item["appid"]):
                self.toast_signal.emit("已移除入库文件", "success")
                self.refresh_library()

    def _handle_480(self, item: Dict) -> None:
        appid = item["appid"]
        online_map = config.data.get("online_games_480", {})
        exe_path = online_map.get(appid, "")
        if not exe_path or not Path(exe_path).is_file():
            exe_path, _ = QFileDialog.getOpenFileName(
                self,
                f"选择 {item['name']} 的游戏主程序 EXE",
                "",
                "Executable (*.exe)",
            )
            if not exe_path:
                return
        ok, msg = configure_and_launch_480(appid, exe_path)
        self.toast_signal.emit(msg, "success" if ok else "error")
        if ok:
            self._filter_games()
