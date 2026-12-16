from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

BG = "#141417"
PANEL = "#1b1b1f"
PANEL2 = "#24242a"
HOVER = "#2d2d34"
BORDER = "#2f2f36"
TEXT = "#e7e7ea"
MUTED = "#9a9aa3"
ACCENT = "#f5a524"   # amber, the "GM" accent
ACCENT_DIM = "#3a2e14"
FONTS = ("Segoe UI Variable Text", "Segoe UI", "SF Pro Text", "Inter", "Helvetica Neue", "Arial")

QSS = f"""
QWidget {{ background: {BG}; color: {TEXT}; font-size: 10pt; }}
QMainWindow::separator {{ background: {BORDER}; width: 1px; }}
QMenuBar {{ background: {BG}; border-bottom: 1px solid {BORDER}; padding: 2px 6px; }}
QMenuBar::item {{ padding: 4px 10px; border-radius: 4px; background: transparent; }}
QMenuBar::item:selected {{ background: {HOVER}; }}
QStatusBar {{ background: {BG}; border-top: 1px solid {BORDER}; color: {MUTED}; }}
QStatusBar QLabel {{ color: {MUTED}; background: transparent; }}

QWidget#SidebarWrap {{ background: {PANEL}; border-right: 1px solid {BORDER}; }}
QLabel#Brand {{ color: {ACCENT}; font-size: 13pt; font-weight: 700; padding: 16px 20px 6px 20px; }}
QListWidget#Sidebar {{ background: transparent; border: none; padding-top: 10px; outline: 0; }}
QListWidget#Sidebar::item {{ padding: 9px 14px; border-radius: 7px; margin: 1px 10px; color: {MUTED}; }}
QListWidget#Sidebar::item:hover {{ background: {PANEL2}; color: {TEXT}; }}
QListWidget#Sidebar::item:selected {{ background: {ACCENT_DIM}; color: {ACCENT}; font-weight: 600; }}
QPushButton#OpenUnreal {{ margin: 10px; padding: 8px; }}

QLabel {{ background: transparent; }}
QLabel#Title {{ font-size: 16pt; font-weight: 600; }}
QLabel#H2 {{ font-size: 11pt; font-weight: 600; color: {TEXT}; }}
QLabel#Muted {{ color: {MUTED}; }}
QFrame#Card {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 10px; }}
QFrame#Card > QWidget, QFrame#Card QLabel, QFrame#Card QProgressBar {{ background: transparent; }}
QFrame#Card QProgressBar {{ background: {PANEL2}; }}
QFrame#Card QTreeView, QFrame#Card QTableView {{ border: none; background: transparent; }}
QFrame#TaskRow {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; }}
QFrame#TaskRow QLabel {{ background: transparent; }}
QListWidget#Board::item {{ background: {PANEL2}; border: 1px solid {BORDER}; border-radius: 8px; padding: 8px; margin: 3px; }}
QListWidget#Board::item:selected {{ border-color: {ACCENT}; }}

QLineEdit, QComboBox, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox {{
    background: {PANEL2}; border: 1px solid {BORDER}; border-radius: 6px; padding: 5px 8px;
    selection-background-color: {ACCENT}; selection-color: #141417; }}
QLineEdit:hover, QComboBox:hover, QPlainTextEdit:hover, QTextEdit:hover {{ border-color: #44444d; }}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{ border-color: {ACCENT}; }}
QComboBox {{ padding-right: 22px; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox::down-arrow {{ image: url(@CHEVRON@); width: 10px; height: 10px; margin-right: 8px; }}
QComboBox QAbstractItemView {{ background: {PANEL2}; border: 1px solid {BORDER}; border-radius: 6px; padding: 4px;
    selection-background-color: {HOVER}; outline: 0; }}

QPushButton, QToolButton {{ background: {PANEL2}; border: 1px solid {BORDER}; border-radius: 6px; padding: 5px 12px; }}
QPushButton:hover, QToolButton:hover {{ background: {HOVER}; border-color: #44444d; }}
QPushButton:pressed, QToolButton:pressed {{ background: {BORDER}; }}
QPushButton:checked, QToolButton:checked {{ background: {ACCENT_DIM}; border-color: {ACCENT}; color: {ACCENT}; }}
QPushButton#Primary {{ background: {ACCENT}; color: #141417; border: 1px solid {ACCENT}; font-weight: 600; }}
QPushButton#Primary:hover {{ background: #ffb840; border-color: #ffb840; }}
QPushButton#Primary:disabled {{ background: #4a3d20; border-color: #4a3d20; color: #8a7a55; }}
QPushButton:disabled, QToolButton:disabled {{ color: #5a5a63; background: {PANEL}; }}
QPushButton::menu-indicator {{ subcontrol-position: right center; right: 6px; width: 8px; }}
QPushButton[menu="true"] {{ padding-right: 20px; }}

QTableView, QTreeView, QListView, QTableWidget, QListWidget {{
    background: {PANEL}; alternate-background-color: #1f1f24; border: 1px solid {BORDER};
    border-radius: 8px; gridline-color: {PANEL2}; selection-background-color: {HOVER}; outline: 0; }}
QTableView::item, QTreeView::item {{ padding: 3px 4px; }}
QTableView::item:hover, QTreeView::item:hover {{ background: #222228; }}
QTableView::item:selected, QTreeView::item:selected {{ background: {HOVER}; color: {TEXT}; }}
QHeaderView {{ background: transparent; border: none; }}
QHeaderView::section {{ background: {PANEL}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER};
    padding: 6px 6px; font-weight: 600; }}
QHeaderView::section:hover {{ color: {TEXT}; }}
QTableCornerButton::section {{ background: {PANEL}; border: none; }}

QTabWidget::pane {{ border: none; border-top: 1px solid {BORDER}; top: -1px; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 7px 14px; border-bottom: 2px solid transparent; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}

QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #3a3a42; border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background: #52525b; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #3a3a42; border-radius: 3px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QProgressBar {{ background: {PANEL2}; border: none; border-radius: 4px; text-align: center; height: 8px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
QMenu {{ background: {PANEL2}; border: 1px solid {BORDER}; border-radius: 8px; padding: 4px; }}
QMenu::item {{ padding: 6px 22px 6px 14px; border-radius: 5px; background: transparent; }}
QMenu::item:selected {{ background: {HOVER}; }}
QMenu::item:disabled {{ color: #5a5a63; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 8px; }}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ border-left: 1px solid {BORDER}; margin: 0 3px; }}
QSplitter::handle:vertical {{ border-top: 1px solid {BORDER}; margin: 3px 0; }}
QSplitter::handle:hover {{ background: {ACCENT}; border: none; }}
QToolTip {{ background: {PANEL2}; color: {TEXT}; border: 1px solid #44444d; border-radius: 6px; padding: 6px 8px; }}
QCheckBox, QRadioButton {{ background: transparent; spacing: 8px; }}
QCheckBox::indicator, QTreeView::indicator, QListView::indicator, QTableView::indicator {{
    width: 14px; height: 14px; border: 1px solid #5a5a63; border-radius: 4px; background: {PANEL2}; }}
QCheckBox::indicator:hover, QTreeView::indicator:hover, QListView::indicator:hover, QTableView::indicator:hover {{
    border-color: {ACCENT}; }}
QCheckBox::indicator:checked, QTreeView::indicator:checked, QListView::indicator:checked,
QTableView::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url(@CHECK@); }}
QDialog {{ background: {BG}; }}
QGroupBox {{ border: 1px solid {BORDER}; border-radius: 8px; margin-top: 14px; padding: 10px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {MUTED}; }}
"""


def _chevron():
    """A small down chevron for combo boxes, drawn once into the temp folder (a style sheet needs a file)."""
    import os
    import tempfile
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QImage, QPainter, QPen
    path = os.path.join(tempfile.gettempdir(), "gmscreen_chevron_v1.png")
    if not os.path.isfile(path):
        img = QImage(40, 40, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(MUTED), 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline([QPointF(8, 14), QPointF(20, 26), QPointF(32, 14)])
        p.end()
        img.save(path)
    return path.replace("\\", "/")


def _check():
    """A dark tick for ticked check boxes (drawn once into the temp folder, like the chevron)."""
    import os
    import tempfile
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QImage, QPainter, QPen
    path = os.path.join(tempfile.gettempdir(), "gmscreen_check_v1.png")
    if not os.path.isfile(path):
        img = QImage(40, 40, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor("#141417"), 6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline([QPointF(9, 21), QPointF(17, 29), QPointF(31, 12)])
        p.end()
        img.save(path)
    return path.replace("\\", "/")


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
    from PySide6.QtGui import QFont, QFontDatabase
    have = set(QFontDatabase.families())
    fam = next((f for f in FONTS if f in have), None)
    if fam:
        f = QFont(fam)
        f.setPointSizeF(10)
        f.setHintingPreference(QFont.PreferNoHinting)
        app.setFont(f)
    app.setStyleSheet(QSS.replace("@CHEVRON@", _chevron()).replace("@CHECK@", _check()))
