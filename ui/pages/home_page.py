import datetime
import webbrowser
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from PyQt5 import sip
from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from config import config
from services.game_service import (
    fetch_game_chart,
    fetch_server_stats,
    load_local_keys,
    search_games,
    unlock_game,
)
from services.settings_service import download_keys_and_tokens
from services.steam_service import get_stplugin_dir
from ui.widgets import CoverImageLabel, DailyUpdateDialog, ElidedLabel, GameDetailDialog, LuaEditorDialog, run_async


class GameCardWidget(QFrame):
    """现代游戏卡片组件（点击卡片空白/封面/标题区域可打开游戏详情）。"""

    def __init__(
        self,
        game: Dict[str, Any],
        on_unlock: Callable[[str, str], None],
        on_edit_lua: Callable[[str, str], None],
        on_open_detail: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        super().__init__()
        self.setObjectName("GameCard")
        self.setMinimumWidth(250)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.game = game
        self._on_open_detail = on_open_detail
        appid = str(game.get("appid", ""))
        name = str(game.get("name", f"App {appid}"))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        cover = CoverImageLabel(262, 130, flexible=True)
        cover.load_app(appid, game.get("header_image", ""))
        layout.addWidget(cover)

        title = ElidedLabel(name)
        title.setStyleSheet("font-size: 14px; font-weight: 600; color: #F8FAFC; background: transparent;")
        layout.addWidget(title)

        meta_row = QHBoxLayout()
        id_badge = QLabel(f"AppID: {appid}")
        id_badge.setStyleSheet(
            "background-color: rgba(59, 130, 246, 28); color: #93C5FD; "
            "border-radius: 6px; padding: 2px 8px; font-size: 11px; font-weight: 600;"
        )
        meta_row.addWidget(id_badge)

        if game.get("concurrent_in_game"):
            online_lbl = QLabel(f"在线 {game['concurrent_in_game']:,}")
            online_lbl.setStyleSheet("color: #10B981; font-size: 11px; background: transparent;")
            meta_row.addWidget(online_lbl)
        meta_row.addStretch()
        layout.addLayout(meta_row)

        btn_row1 = QHBoxLayout()
        btn_row1.setSpacing(6)
        unlock_btn = QPushButton("一键入库")
        unlock_btn.setObjectName("SuccessButton")
        unlock_btn.clicked.connect(lambda: on_unlock(appid, name))
        btn_row1.addWidget(unlock_btn, 1)

        lua_btn = QPushButton("Lua")
        lua_btn.setToolTip("查看/编辑已生成的 Lua 文件")
        lua_btn.clicked.connect(lambda: on_edit_lua(appid, name))
        btn_row1.addWidget(lua_btn)
        layout.addLayout(btn_row1)

        btn_row2 = QHBoxLayout()
        btn_row2.setSpacing(6)
        store_btn = QPushButton("Steam 商店")
        store_btn.clicked.connect(lambda: webbrowser.open(f"https://store.steampowered.com/app/{appid}"))
        db_btn = QPushButton("SteamDB")
        db_btn.clicked.connect(lambda: webbrowser.open(f"https://steamdb.info/app/{appid}/"))
        btn_row2.addWidget(store_btn, 1)
        btn_row2.addWidget(db_btn, 1)
        layout.addLayout(btn_row2)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._on_open_detail:
            child = self.childAt(event.pos())
            if not isinstance(child, QPushButton):
                self._on_open_detail(self.game)
                return
        super().mouseReleaseEvent(event)


class HomePage(QWidget):
    log_signal = pyqtSignal(str)
    toast_signal = pyqtSignal(str, str)
    keys_progress_signal = pyqtSignal(int, str)

    def __init__(self) -> None:
        super().__init__()
        self._cards: List[GameCardWidget] = []
        self._current_cols = 3
        self._daily_checked = False
        self._current_chart = "top_sellers"
        self._current_page = 1
        self._total_pages = 1
        self._relayout_timer = QTimer(self)
        self._relayout_timer.setSingleShot(True)
        self._relayout_timer.timeout.connect(self._relayout_cards)
        self._init_ui()
        self.log_signal.connect(self._append_log)
        self.keys_progress_signal.connect(self._on_keys_progress)
        self.refresh_stats(check_daily_popup=True)
        self.load_chart("top_sellers", page=1)

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(16)

        # 顶部信息条
        stats_card = QFrame()
        stats_card.setObjectName("Card")
        stats_outer = QVBoxLayout(stats_card)
        stats_outer.setContentsMargins(16, 12, 16, 12)
        stats_outer.setSpacing(8)

        stats_layout = QHBoxLayout()
        stats_layout.setSpacing(12)

        self.local_keys_lbl = QLabel("本地密钥: 加载中...")
        self.server_stats_lbl = QLabel("云端今日新增: 查询中...")
        self.server_stats_lbl.setStyleSheet("color: #10B981; font-weight: 600;")

        stats_layout.addWidget(self.local_keys_lbl)
        stats_layout.addSpacing(8)
        stats_layout.addWidget(self.server_stats_lbl)
        stats_layout.addStretch()

        self.update_keys_btn = QPushButton("更新密钥")
        self.update_keys_btn.setObjectName("PrimaryButton")
        self.update_keys_btn.setToolTip("立即下载更新最新密钥与 Token")
        self.update_keys_btn.clicked.connect(self.update_keys_now)
        stats_layout.addWidget(self.update_keys_btn)

        self.toggle_log_btn = QPushButton("入库日志")
        self.toggle_log_btn.setCheckable(True)
        self.toggle_log_btn.toggled.connect(lambda c: self.log_box.setVisible(c))
        stats_layout.addWidget(self.toggle_log_btn)
        stats_outer.addLayout(stats_layout)

        self.keys_progress_lbl = QLabel("")
        self.keys_progress_lbl.setObjectName("MutedText")
        self.keys_progress_lbl.hide()
        stats_outer.addWidget(self.keys_progress_lbl)

        self.keys_progress = QProgressBar()
        self.keys_progress.setRange(0, 100)
        self.keys_progress.setValue(0)
        self.keys_progress.hide()
        stats_outer.addWidget(self.keys_progress)

        root.addWidget(stats_card)

        # 搜索栏
        search_card = QFrame()
        search_card.setObjectName("Card")
        s_layout = QHBoxLayout(search_card)
        s_layout.setContentsMargins(14, 10, 14, 10)
        s_layout.setSpacing(10)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("输入 AppID 或游戏名称（例如 1091500 或 黑神话 / Elden Ring），按回车搜索...")
        self.search_input.returnPressed.connect(self.on_search)
        s_layout.addWidget(self.search_input, 1)

        search_btn = QPushButton("在线搜索")
        search_btn.setObjectName("PrimaryButton")
        search_btn.clicked.connect(self.on_search)
        s_layout.addWidget(search_btn)

        clear_btn = QPushButton("清空输入")
        clear_btn.clicked.connect(self._clear_search)
        s_layout.addWidget(clear_btn)

        root.addWidget(search_card)

        # 可折叠日志框
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumHeight(130)
        self.log_box.setStyleSheet("font-family: Consolas, monospace; font-size: 12px;")
        self.log_box.hide()
        root.addWidget(self.log_box)

        # 榜单切换栏 + 标题 + 成人模式开关 + 最右侧纯图标刷新按钮
        chart_bar = QHBoxLayout()
        chart_bar.setSpacing(8)
        self.grid_title = QLabel("热门游戏销量排行")
        self.grid_title.setObjectName("SectionTitle")
        chart_bar.addWidget(self.grid_title)
        chart_bar.addStretch()

        self.chart_buttons: Dict[str, QPushButton] = {}
        for key, text in (
            ("top_sellers", "热门游戏销量排行"),
            ("new_releases", "新游推荐"),
            ("most_played", "实时热玩榜"),
        ):
            btn = QPushButton(text)
            btn.setObjectName("PrimaryButton" if key == "top_sellers" else "")
            btn.clicked.connect(lambda _, k=key: self.load_chart(k))
            chart_bar.addWidget(btn)
            self.chart_buttons[key] = btn

        self.adult_switch = QCheckBox("成人模式")
        self.adult_switch.setChecked(False)
        self.adult_switch.setToolTip("开启后，前面 3 个分类将全部切换为成人向游戏榜单")
        self.adult_switch.toggled.connect(lambda _: self.load_chart(self._current_chart, 1))
        chart_bar.addSpacing(4)
        chart_bar.addWidget(self.adult_switch)

        refresh_icon_btn = QPushButton("↻")
        refresh_icon_btn.setFixedSize(34, 34)
        refresh_icon_btn.setToolTip("刷新当前榜单")
        refresh_icon_btn.setStyleSheet("font-size: 16px; font-weight: 700; padding: 0px;")
        refresh_icon_btn.clicked.connect(lambda: self.load_chart(self._current_chart, self._current_page, force_refresh=True))
        chart_bar.addWidget(refresh_icon_btn)

        root.addLayout(chart_bar)

        # 游戏卡片滚动区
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

        # 底部分页控制栏
        self.pager_bar = QHBoxLayout()
        self.pager_bar.setSpacing(10)
        self.pager_bar.addStretch()
        self.prev_page_btn = QPushButton("上一页")
        self.prev_page_btn.clicked.connect(self._prev_page)
        self.page_info_lbl = QLabel("第 1 / 1 页")
        self.page_info_lbl.setObjectName("MutedText")
        self.next_page_btn = QPushButton("下一页")
        self.next_page_btn.clicked.connect(self._next_page)
        self.pager_bar.addWidget(self.prev_page_btn)
        self.pager_bar.addWidget(self.page_info_lbl)
        self.pager_bar.addWidget(self.next_page_btn)
        self.pager_bar.addStretch()
        root.addLayout(self.pager_bar)

    def _append_log(self, msg: str) -> None:
        self.log_box.appendPlainText(msg)

    def refresh_stats(self, check_daily_popup: bool = False) -> None:
        dk, tk = load_local_keys()
        self.local_keys_lbl.setText(f"本地密钥: {len(dk):,} 个  |  Token: {len(tk):,} 个")

        def _fetch():
            return fetch_server_stats()

        def _ok(data: Dict[str, Any]):
            nk = data.get("today_new", 0)
            nt = data.get("today_new_tokens", 0)
            self.server_stats_lbl.setText(f"今日新增密钥: +{nk}  |  新Token: +{nt}")
            if check_daily_popup and not self._daily_checked:
                self._daily_checked = True
                today_str = datetime.date.today().isoformat()
                if config.data.get("last_token_prompt_date") != today_str:
                    config.data["last_token_prompt_date"] = today_str
                    config.save()
                    if nk or nt:
                        self._show_daily_token_popup(nk, nt)

        run_async(_fetch, on_success=_ok, on_error=lambda _: self.server_stats_lbl.setText("云端统计: 离线"))

    def _show_daily_token_popup(self, new_keys: int, new_tokens: int) -> None:
        dlg = DailyUpdateDialog(new_keys, new_tokens, self)
        if dlg.exec_():
            self.update_keys_now()

    def _on_keys_progress(self, pct: int, text: str) -> None:
        self.keys_progress_lbl.show()
        self.keys_progress.show()
        self.keys_progress_lbl.setText(text)
        if pct > 0:
            self.keys_progress.setRange(0, 100)
            self.keys_progress.setValue(pct)
        else:
            self.keys_progress.setRange(0, 0)

    def update_keys_now(self) -> None:
        self.update_keys_btn.setEnabled(False)
        self._on_keys_progress(0, "准备下载密钥与 Token...")

        def _done(res):
            self.update_keys_btn.setEnabled(True)
            ok, msg = res
            self._on_keys_progress(100, msg if ok else f"失败: {msg}")
            self.refresh_stats(check_daily_popup=False)
            short_msg = (
                "当前密钥与 Token 已是最新"
                if "已是最新" in msg
                else ("密钥与 Token 更新完成" if ok else msg)
            )
            self.toast_signal.emit(short_msg, "success" if ok else "error")

        def _err(e):
            self.update_keys_btn.setEnabled(True)
            self._on_keys_progress(0, f"下载异常: {e}")
            self.toast_signal.emit(f"下载异常: {e}", "error")

        run_async(
            lambda: download_keys_and_tokens(
                lambda m: self.log_signal.emit(m),
                progress_cb=lambda p, t: self.keys_progress_signal.emit(p, t),
            ),
            on_success=_done,
            on_error=_err,
        )

    def load_chart(self, chart_type: str = "top_sellers", page: int = 1, force_refresh: bool = False) -> None:
        if chart_type != self._current_chart:
            page = 1
        self._current_chart = chart_type
        self._current_page = max(1, page)
        adult_only = self.adult_switch.isChecked()
        titles = {
            "top_sellers": "热门游戏销量排行",
            "new_releases": "新游推荐",
            "most_played": "实时热玩榜",
        }
        for k, btn in self.chart_buttons.items():
            btn.setObjectName("PrimaryButton" if k == chart_type else "")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        prefix = "成人 · " if adult_only else ""
        label = prefix + titles.get(chart_type, "热门游戏")
        self.grid_title.setText(f"正在加载 {label}...")
        run_async(
            lambda: fetch_game_chart(
                chart_type, page=self._current_page, page_size=10, adult_only=adult_only, force_refresh=force_refresh
            ),
            on_success=lambda res: self._on_chart_loaded(res, label),
            on_error=lambda err: self.toast_signal.emit(f"加载榜单失败: {err}", "error"),
        )

    def _on_chart_loaded(self, res, label: str) -> None:
        items, total_pages = res
        self._total_pages = max(1, total_pages)
        self._update_pager(visible=True)
        self._render_games(items, label)
        # 后台静默预加载下一页数据与封面，翻页秒开
        if self._current_page < self._total_pages:
            ct = self._current_chart
            np = self._current_page + 1
            ao = self.adult_switch.isChecked()
            run_async(lambda: fetch_game_chart(ct, page=np, page_size=10, adult_only=ao))

    def _update_pager(self, visible: bool) -> None:
        self.prev_page_btn.setVisible(visible)
        self.page_info_lbl.setVisible(visible)
        self.next_page_btn.setVisible(visible)
        if visible:
            self.page_info_lbl.setText(f"第 {self._current_page} / {self._total_pages} 页")
            self.prev_page_btn.setEnabled(self._current_page > 1)
            self.next_page_btn.setEnabled(self._current_page < self._total_pages)

    def _prev_page(self) -> None:
        if self._current_page > 1:
            self.load_chart(self._current_chart, self._current_page - 1)

    def _next_page(self) -> None:
        if self._current_page < self._total_pages:
            self.load_chart(self._current_chart, self._current_page + 1)

    def _clear_search(self) -> None:
        self.search_input.clear()
        self.load_chart(self._current_chart, 1)

    def on_search(self) -> None:
        q = self.search_input.text().strip()
        if not q:
            self.toast_signal.emit("请输入 AppID 或游戏名称", "warning")
            return
        self.grid_title.setText(f"正在搜索: {q} ...")
        self._update_pager(visible=False)
        run_async(
            lambda: search_games(q),
            on_success=lambda items: self._render_games(items, f"搜索结果 ({len(items)} 款): {q}"),
            on_error=lambda err: self.toast_signal.emit(f"搜索出错: {err}", "error"),
        )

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

    def _render_games(self, games: List[Dict[str, Any]], title: str) -> None:
        self.grid_title.setText(title)
        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._cards.clear()

        if not games:
            self._apply_grid_stretch(1)
            empty = QLabel("未找到匹配的游戏，请尝试更换关键词或直接输入数字 AppID")
            empty.setObjectName("MutedText")
            self.grid_layout.addWidget(empty, 0, 0)
            return

        cols = self._calc_cols()
        self._current_cols = cols
        self._apply_grid_stretch(cols)
        for idx, game in enumerate(games):
            card = GameCardWidget(game, self._on_unlock, self._on_edit_lua, on_open_detail=self._open_detail)
            self._cards.append(card)
            self.grid_layout.addWidget(card, idx // cols, idx % cols)

    def _open_detail(self, game: Dict[str, Any]) -> None:
        dlg = GameDetailDialog(
            appid=str(game.get("appid", "")),
            name=str(game.get("name", "")),
            header_image=str(game.get("header_image", "")),
            on_unlock=self._on_unlock,
            parent=self.window(),
        )
        dlg.exec_()

    def _on_unlock(self, appid: str, name: str) -> None:
        self.log_box.show()
        self.toggle_log_btn.setChecked(True)
        self.log_signal.emit(f"--- 开始为 [{name}] ({appid}) 执行一键入库 ---")
        self.toast_signal.emit(f"正在入库 {name} ({appid})...", "info")

        def _work():
            return unlock_game(appid, name, log_cb=lambda m: self.log_signal.emit(m))

        def _done(res):
            ok, msg = res
            self.log_signal.emit(msg)
            self.toast_signal.emit(msg, "success" if ok else "error")

        run_async(_work, on_success=_done, on_error=lambda e: self.toast_signal.emit(f"入库异常: {e}", "error"))

    def _on_edit_lua(self, appid: str, name: str) -> None:
        st_dir = get_stplugin_dir()
        if not st_dir:
            self.toast_signal.emit("未配置有效的 Steam 路径", "warning")
            return
        lua_path = Path(st_dir) / f"{appid}.lua"
        if not lua_path.exists():
            self.toast_signal.emit(f"尚未生成 {appid}.lua，请先点击一键入库", "info")
            return
        dlg = LuaEditorDialog(f"编辑 Lua - {name} ({appid})", lua_path, self)
        if dlg.exec_():
            self.toast_signal.emit(f"已保存 {lua_path.name}", "success")
