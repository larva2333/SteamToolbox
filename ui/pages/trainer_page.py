from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from services.trainer_service import (
    download_and_extract_trainer,
    find_local_trainer_exe,
    launch_trainer,
    load_cached_trainers,
    search_trainers,
    sync_fling_trainers,
)
from ui.widgets import run_async


class TrainerPage(QWidget):
    toast_signal = pyqtSignal(str, str)

    def __init__(self) -> None:
        super().__init__()
        self._init_ui()
        self._load_initial()

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(14)

        top_card = QFrame()
        top_card.setObjectName("Card")
        tl = QHBoxLayout(top_card)
        tl.setContentsMargins(14, 10, 14, 10)
        tl.setSpacing(10)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("输入游戏名称（建议英文关键词，如 Elden Ring / Cyberpunk），回车搜索...")
        self.search_input.returnPressed.connect(self.on_search)
        tl.addWidget(self.search_input, 1)

        search_btn = QPushButton("搜索")
        search_btn.setObjectName("PrimaryButton")
        search_btn.clicked.connect(self.on_search)
        tl.addWidget(search_btn)

        self.sync_btn = QPushButton("同步 FLiNG 目录")
        self.sync_btn.clicked.connect(self.on_sync)
        tl.addWidget(self.sync_btn)

        root.addWidget(top_card)

        self.info_lbl = QLabel("提示：首次使用请点击“同步 FLiNG 目录”拉取云端修改器列表（支持本地缓存）")
        self.info_lbl.setObjectName("MutedText")
        root.addWidget(self.info_lbl)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["修改器名称", "状态", "操作"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Fixed)
        self.table.setColumnWidth(1, 120)
        self.table.setColumnWidth(2, 160)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        root.addWidget(self.table, 1)

    def _load_initial(self) -> None:
        cached = load_cached_trainers()
        if cached:
            self.info_lbl.setText(f"已加载本地缓存：{len(cached)} 款修改器（输入关键词即可筛选）")
            self._populate(cached[:100])

    def on_sync(self) -> None:
        self.sync_btn.setEnabled(False)
        self.toast_signal.emit("正在从 FLiNG 同步修改器目录...", "info")

        def _done(items):
            self.sync_btn.setEnabled(True)
            self.info_lbl.setText(f"同步完成！共缓存 {len(items)} 款修改器")
            self.toast_signal.emit(f"已同步 {len(items)} 款修改器", "success")
            self._populate(items[:100])

        def _err(e):
            self.sync_btn.setEnabled(True)
            self.toast_signal.emit(f"同步失败: {e}", "error")

        run_async(sync_fling_trainers, on_success=_done, on_error=_err)

    def on_search(self) -> None:
        items = search_trainers(self.search_input.text())
        self._populate(items)
        if not items and not load_cached_trainers():
            self.toast_signal.emit("本地无缓存，请先点击“同步 FLiNG 目录”", "warning")

    def _populate(self, items) -> None:
        self.table.setRowCount(len(items))
        for row, item in enumerate(items):
            name = item.get("name", "")
            url = item.get("url", "")
            local_exe = find_local_trainer_exe(name)

            self.table.setItem(row, 0, QTableWidgetItem(name))
            status_item = QTableWidgetItem("已下载" if local_exe else "云端可用")
            status_item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(row, 1, status_item)

            cell = QWidget()
            cl = QHBoxLayout(cell)
            cl.setContentsMargins(6, 4, 6, 4)
            cl.setSpacing(6)

            if local_exe:
                btn = QPushButton("启动")
                btn.setObjectName("SuccessButton")
                btn.clicked.connect(lambda _, n=name: self._launch(n))
            else:
                btn = QPushButton("下载安装")
                btn.setObjectName("PrimaryButton")
                btn.clicked.connect(lambda _, n=name, u=url: self._download(n, u))
            cl.addWidget(btn)
            self.table.setCellWidget(row, 2, cell)
            self.table.setRowHeight(row, 44)

    def _download(self, name: str, url: str) -> None:
        self.toast_signal.emit(f"正在下载并解压 {name} ...", "info")

        def _done(res):
            ok, msg = res
            self.toast_signal.emit(msg, "success" if ok else "error")
            self.on_search()

        run_async(
            lambda: download_and_extract_trainer(name, url),
            on_success=_done,
            on_error=lambda e: self.toast_signal.emit(f"下载失败: {e}", "error"),
        )

    def _launch(self, name: str) -> None:
        ok, msg = launch_trainer(name)
        self.toast_signal.emit(msg, "success" if ok else "error")
