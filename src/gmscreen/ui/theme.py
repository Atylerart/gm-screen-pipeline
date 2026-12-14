from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

BG = "#18181b"
PANEL = "#1f1f23"
PANEL2 = "#27272a"
BORDER = "#3f3f46"
TEXT = "#e4e4e7"
MUTED = "#a1a1aa"
ACCENT = "#f59e0b"   # amber, the "GM" accent

QSS = f"""
QWidget {{ background: {BG}; color: {TEXT}; font-size: 10pt; }}
QMainWindow::separator {{ background: {BORDER}; width: 1px; }}
QListWidget#Sidebar {{ background: {PANEL}; border: none; border-right: 1px solid {BORDER}; padding-top: 8px; }}
QListWidget#Sidebar::item {{ padding: 10px 14px; border-radius: 6px; margin: 2px 8px; }}
QWidget#SidebarWrap {{ background: {PANEL}; border-right: 1px solid {BORDER}; }}
QPushButton#OpenUnreal {{ margin: 8px; padding: 8px; }}
QListWidget#Sidebar::item:selected {{ background: {PANEL2}; color: {ACCENT}; }}
QLabel#Title {{ font-size: 15pt; font-weight: 600; }}
QLabel#H2 {{ font-size: 11pt; font-weight: 600; color: {TEXT}; }}
QLabel#Muted {{ color: {MUTED}; }}
QFrame#Card {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; }}
QFrame#Card > QWidget, QFrame#Card QLabel, QFrame#Card QProgressBar {{ background: transparent; }}
QFrame#Card QProgressBar {{ background: {PANEL2}; }}
QListWidget#Board::item {{ background: {PANEL2}; border: 1px solid {BORDER}; border-radius: 6px; padding: 8px; margin: 3px; }}
QListWidget#Board::item:selected {{ border-color: {ACCENT}; }}
QLineEdit, QComboBox, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox {{
    background: {PANEL2}; border: 1px solid {BORDER}; border-radius: 5px; padding: 4px 6px; }}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ background: {PANEL2}; selection-background-color: {BORDER}; }}
QPushButton, QToolButton {{ background: {PANEL2}; border: 1px solid {BORDER}; border-radius: 5px; padding: 5px 12px; }}
QPushButton:hover, QToolButton:hover {{ border-color: {ACCENT}; }}
QPushButton:checked, QToolButton:checked {{ background: {BORDER}; color: {ACCENT}; }}
QPushButton#Primary {{ background: {ACCENT}; color: #18181b; border: none; font-weight: 600; }}
QPushButton:disabled {{ color: #52525b; }}
QTableView, QTreeView, QListView, QTableWidget, QListWidget {{
    background: {PANEL}; alternate-background-color: #222226; border: 1px solid {BORDER};
    border-radius: 6px; gridline-color: {PANEL2}; selection-background-color: #3a3a42; }}
QHeaderView::section {{ background: {PANEL2}; color: {MUTED}; border: none; border-right: 1px solid {BORDER}; padding: 5px; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 6px; top: -1px; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 6px 12px; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
QScrollBar:vertical {{ background: {BG}; width: 10px; }}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 4px; min-height: 30px; }}
QScrollBar:horizontal {{ background: {BG}; height: 10px; }}
QScrollBar::handle:horizontal {{ background: {BORDER}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QProgressBar {{ background: {PANEL2}; border: none; border-radius: 4px; text-align: center; height: 8px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
QMenu {{ background: {PANEL2}; border: 1px solid {BORDER}; }}
QMenu::item:selected {{ background: {BORDER}; }}
QSplitter::handle {{ background: {BORDER}; }}
QToolTip {{ background: {PANEL2}; color: {TEXT}; border: 1px solid {BORDER}; }}
"""


def apply(app: QApplication):
    app.setStyle("Fusion")
    pal = QPalette()
    for role, c in ((QPalette.Window, BG), (QPalette.WindowText, TEXT), (QPalette.Base, PANEL),
                    (QPalette.AlternateBase, PANEL2), (QPalette.Text, TEXT), (QPalette.Button, PANEL2),
                    (QPalette.ButtonText, TEXT), (QPalette.Highlight, "#3a3a42"),
                    (QPalette.HighlightedText, TEXT), (QPalette.ToolTipBase, PANEL2),
                    (QPalette.ToolTipText, TEXT), (QPalette.PlaceholderText, "#71717a")):
        pal.setColor(role, QColor(c))
    app.setPalette(pal)
    app.setStyleSheet(QSS)
