"""现代深空灰 + Steam 蓝绿点缀暗色主题样式定义。"""

from config import ASSETS_DIR


def build_stylesheet() -> str:
    check_url = (ASSETS_DIR / "check.png").as_posix()
    return f"""
    QWidget {{
        color: #F1F5F9;
        font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
        font-size: 13px;
    }}

    QMainWindow, QDialog, QMessageBox {{
        background-color: #10131A;
    }}

    QStackedWidget, QScrollArea, QScrollArea > QWidget, QScrollArea > QWidget > QWidget {{
        background-color: transparent;
        border: none;
    }}

    QAbstractScrollArea::viewport {{
        background-color: transparent;
    }}

    #RootContainer {{
        background-color: transparent;
        border: none;
    }}

    #CustomTitleBar {{
        background-color: #131722;
        border-bottom: 1px solid #232A3B;
        border-top-left-radius: 14px;
        border-top-right-radius: 14px;
    }}

    QPushButton#TitleWinBtn {{
        background-color: transparent;
        border: none;
        border-radius: 6px;
        color: #94A3B8;
        font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif;
        font-size: 13px;
        font-weight: 500;
        padding: 0px;
    }}

    QPushButton#TitleWinBtn:hover {{
        background-color: #242B3B;
        color: #F8FAFC;
    }}

    QPushButton#TitleCloseBtn {{
        background-color: transparent;
        border: none;
        border-radius: 6px;
        color: #94A3B8;
        font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif;
        font-size: 13px;
        font-weight: 500;
        padding: 0px;
    }}

    QPushButton#TitleCloseBtn:hover {{
        background-color: #EF4444;
        color: #FFFFFF;
    }}

    #Sidebar {{
        background-color: #151922;
        border-right: 1px solid #232A3B;
        border-bottom-left-radius: 10px;
    }}

    #TopHeader {{
        background-color: rgba(21, 25, 34, 210);
        border-bottom: 1px solid #232A3B;
    }}

    #ContentArea {{
        background-color: transparent;
    }}

    QPushButton#NavButton {{
        text-align: left;
        padding: 11px 16px;
        border-radius: 10px;
        border: 1px solid transparent;
        background-color: transparent;
        color: #94A3B8;
        font-size: 13px;
        font-weight: 500;
    }}

    QPushButton#NavButton:hover {{
        background-color: #1F2533;
        color: #F1F5F9;
    }}

    QPushButton#NavButton[active="true"] {{
        background-color: rgba(59, 130, 246, 36);
        border: 1px solid rgba(59, 130, 246, 95);
        color: #FFFFFF;
        font-weight: 600;
    }}

    QFrame#Card, QWidget#Card {{
        background-color: rgba(26, 31, 43, 232);
        border: 1px solid #2A3244;
        border-radius: 14px;
    }}

    QFrame#GameCard {{
        background-color: rgba(31, 37, 51, 238);
        border: 1px solid #2A3244;
        border-radius: 14px;
    }}

    QFrame#GameCard:hover {{
        border: 1px solid #3B82F6;
        background-color: rgba(38, 46, 63, 245);
    }}

    QLabel#PageTitle {{
        font-size: 18px;
        font-weight: 700;
        color: #F8FAFC;
        background: transparent;
    }}

    QLabel#SectionTitle {{
        font-size: 15px;
        font-weight: 600;
        color: #E2E8F0;
        background: transparent;
    }}

    QLabel#MutedText {{
        color: #94A3B8;
        font-size: 12px;
        background: transparent;
    }}

    QLabel {{
        background-color: transparent;
    }}

    QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox {{
        background-color: #141821;
        border: 1px solid #2A3244;
        border-radius: 9px;
        padding: 8px 12px;
        color: #F1F5F9;
        selection-background-color: #3B82F6;
    }}

    QComboBox QAbstractItemView {{
        background-color: #1A1F2B;
        color: #F1F5F9;
        border: 1px solid #2A3244;
        selection-background-color: #3B82F6;
    }}

    QLineEdit:hover, QTextEdit:hover, QPlainTextEdit:hover, QComboBox:hover, QSpinBox:hover {{
        border-color: #3B82F6;
    }}

    QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{
        border: 1px solid #3B82F6;
        background-color: #161B26;
    }}

    QPushButton {{
        background-color: #242B3B;
        border: 1px solid #333D52;
        border-radius: 9px;
        padding: 7px 14px;
        color: #E2E8F0;
        font-weight: 500;
    }}

    QPushButton:hover {{
        background-color: #2E374B;
        border-color: #3B82F6;
    }}

    QPushButton:pressed {{
        background-color: #1E2432;
    }}

    QPushButton:disabled {{
        background-color: #1A1F2B;
        color: #475569;
        border-color: #232A3B;
    }}

    QPushButton#PrimaryButton {{
        background-color: #3B82F6;
        border: 1px solid #3B82F6;
        color: #FFFFFF;
        font-weight: 600;
    }}

    QPushButton#PrimaryButton:hover {{
        background-color: #2563EB;
        border-color: #2563EB;
    }}

    QPushButton#SuccessButton {{
        background-color: #10B981;
        border: 1px solid #10B981;
        color: #FFFFFF;
        font-weight: 600;
    }}

    QPushButton#SuccessButton:hover {{
        background-color: #059669;
        border-color: #059669;
    }}

    QPushButton#DangerButton {{
        background-color: rgba(239, 68, 68, 30);
        border: 1px solid rgba(239, 68, 68, 110);
        color: #FCA5A5;
        font-weight: 500;
    }}

    QPushButton#DangerButton:hover {{
        background-color: #EF4444;
        border-color: #EF4444;
        color: #FFFFFF;
    }}

    QPushButton#WarningButton {{
        background-color: rgba(245, 158, 11, 30);
        border: 1px solid rgba(245, 158, 11, 110);
        color: #FCD34D;
    }}

    QPushButton#WarningButton:hover {{
        background-color: #F59E0B;
        color: #111827;
    }}

    QCheckBox {{
        spacing: 8px;
        color: #E2E8F0;
        background-color: transparent;
    }}

    QCheckBox::indicator {{
        width: 18px;
        height: 18px;
        border-radius: 5px;
        border: 1px solid #475569;
        background-color: #141821;
    }}

    QCheckBox::indicator:hover {{
        border-color: #3B82F6;
    }}

    QCheckBox::indicator:checked {{
        background-color: #10B981;
        border-color: #10B981;
        image: url("{check_url}");
    }}

    QTableWidget, QTableView {{
        background-color: #141821;
        alternate-background-color: #1A1F2B;
        border: 1px solid #2A3244;
        border-radius: 12px;
        gridline-color: #232A3B;
        selection-background-color: rgba(59, 130, 246, 55);
    }}

    QTableWidget::item {{
        background-color: transparent;
        padding: 4px 8px;
    }}

    QTableCornerButton::section {{
        background-color: #1A1F2B;
        border: none;
    }}

    QHeaderView::section {{
        background-color: #1A1F2B;
        color: #94A3B8;
        padding: 9px 12px;
        border: none;
        border-bottom: 1px solid #2A3244;
        font-weight: 600;
    }}

    QScrollBar:vertical {{
        background: transparent;
        width: 14px;
        margin: 0px;
    }}

    QScrollBar::handle:vertical {{
        background: #3B465E;
        border-radius: 3px;
        margin: 2px 4px;
        min-height: 36px;
    }}

    QScrollBar::handle:vertical:hover {{
        background: #60A5FA;
        border-radius: 5px;
        margin: 2px 2px;
    }}

    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: none;
        height: 0px;
    }}

    QScrollBar:horizontal {{
        background: transparent;
        height: 14px;
        margin: 0px;
    }}

    QScrollBar::handle:horizontal {{
        background: #3B465E;
        border-radius: 3px;
        margin: 4px 2px;
        min-width: 36px;
    }}

    QScrollBar::handle:horizontal:hover {{
        background: #60A5FA;
        border-radius: 5px;
        margin: 2px 2px;
    }}

    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        background: none;
        width: 0px;
    }}

    QTabWidget::pane {{
        border: 1px solid #2A3244;
        border-radius: 12px;
        background-color: rgba(26, 31, 43, 210);
        padding: 8px;
    }}

    QTabWidget QWidget {{
        background-color: transparent;
    }}

    QTabBar::tab {{
        background-color: #151922;
        color: #94A3B8;
        padding: 8px 18px;
        border-top-left-radius: 8px;
        border-top-right-radius: 8px;
        margin-right: 4px;
    }}

    QTabBar::tab:selected {{
        background-color: #1F2533;
        color: #F8FAFC;
        font-weight: 600;
        border-bottom: 2px solid #3B82F6;
    }}

    QProgressBar {{
        background-color: #141821;
        border: 1px solid #2A3244;
        border-radius: 6px;
        padding: 1px;
        min-height: 12px;
        max-height: 12px;
        text-align: center;
        color: transparent;
    }}

    QProgressBar::chunk {{
        background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #3B82F6, stop:1 #10B981);
        border-radius: 4px;
    }}

    QToolTip {{
        background-color: #1A1F2B;
        color: #F1F5F9;
        border: 1px solid #3B82F6;
        border-radius: 6px;
        padding: 5px 9px;
        font-size: 12px;
    }}
    """
