"""Shared GUI plumbing: app state, background workers, theme, small widgets."""
from __future__ import annotations

import os
import sys
import traceback

from PySide6 import QtCore, QtGui, QtWidgets

from .. import SETTINGS_NAME
from ..core.project import Project

# ------------------------------------------------------------------ themes
# Two complete sets of UI colours in the style of iPad / System Settings:
# rounded cards on a grouped background, a teal accent. Data colours (piles,
# cut/fill, maps) are not part of the theme. The theme can be switched while
# the program runs: T and STATUS are updated in place and theme_bus().changed
# tells widgets that draw their own colours to repaint.
from ..core.theme import STATUS_SETS, THEMES  # noqa: E402  (shared with the web version)
THEME_CHOICES = [("dark", "Dark"), ("light", "Light"),
                 ("system", "Follow macOS" if sys.platform == "darwin" else "Follow Windows")]
DEFAULT_THEME = "dark"
RADIUS, PILL, CARD = 10, 13, 14          # corner radii: fields, buttons, cards (a radius over half the height is dropped by Qt)
FONT_PT = 10.0


def _windows_uses_dark() -> bool:
    if sys.platform == "darwin":            # macOS: System Settings > Appearance
        try:
            app = QtGui.QGuiApplication.instance()
            if app is not None and hasattr(app.styleHints(), "colorScheme"):
                return app.styleHints().colorScheme() != QtCore.Qt.ColorScheme.Light
        except Exception:  # noqa: BLE001
            pass
        try:
            import subprocess
            r = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"], capture_output=True,
                               text=True, timeout=3)
            return "dark" in r.stdout.lower()
        except Exception:  # noqa: BLE001
            return True
    if sys.platform != "win32":
        return True
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                           r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return True


def theme_choice() -> str:
    v = QtCore.QSettings(SETTINGS_NAME, SETTINGS_NAME).value("appearance", DEFAULT_THEME)
    return v if v in THEMES or v == "system" else DEFAULT_THEME


def resolve_theme(choice: str) -> str:
    if choice in THEMES:
        return choice
    return "dark" if _windows_uses_dark() else "light"


THEME_NAME = resolve_theme(os.environ.get("CAIRN_THEME") or theme_choice())
T = dict(THEMES[THEME_NAME])               # current colours (updated in place on a switch)
STATUS = dict(STATUS_SETS[THEME_NAME])


class _ThemeBus(QtCore.QObject):
    changed = QtCore.Signal()


_theme_bus = None


def theme_bus() -> _ThemeBus:
    """theme_bus().changed fires after the light / dark theme was switched."""
    global _theme_bus
    if _theme_bus is None:
        _theme_bus = _ThemeBus()
    return _theme_bus


def _set_theme_name(name: str):
    global THEME_NAME
    THEME_NAME = name
    T.clear()
    T.update(THEMES[name])
    STATUS.clear()
    STATUS.update(STATUS_SETS[name])


def build_style() -> str:
    c = T
    fs = FONT_PT
    return f"""
QMainWindow, QWidget {{ font-size: {fs}pt; color: {c['ink']}; }}
QMainWindow, QDialog, QStackedWidget, QStackedWidget > QWidget, QScrollArea, QScrollArea > QWidget > QWidget {{ background: {c['bg']}; }}
QMenuBar {{ background: {c['bg']}; color: {c['ink']}; padding: 2px 6px; }}
QMenuBar::item {{ padding: 3px 9px; border-radius: 5px; background: transparent; }}
QMenuBar::item:selected, QMenu::item:selected {{ background: {c['accent']}; color: {c['accent_ink']}; }}
QMenu {{ background: {c['surface']}; border: 1px solid {c['border2']}; border-radius: 8px; padding: 5px; }}
QMenu::item {{ padding: 5px 22px 5px 14px; border-radius: 5px; }}
QMenu::item:disabled {{ color: {c['disabled']}; }}
QMenu::separator {{ height: 1px; background: {c['grid']}; margin: 4px 8px; }}
QStatusBar {{ background: {c['bg']}; color: {c['ink2']}; }}
QStatusBar QLabel {{ color: {c['ink2']}; }}
QLabel {{ background: transparent; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit {{ background: {c['surface2']}; border: 1px solid {c['border']};
    border-radius: {RADIUS - 2}px; padding: 4px 8px; min-height: 18px; selection-background-color: {c['accent']};
    selection-color: {c['accent_ink']}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus {{ border: 2px solid {c['accent']}; padding: 3px 7px; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{ color: {c['disabled']}; }}
QComboBox {{ combobox-popup: 0; }}
QComboBox::drop-down, QDateEdit::drop-down {{ border: none; width: 20px; }}
QComboBox QAbstractItemView {{ background: {c['surface']}; border: 1px solid {c['border2']}; border-radius: 8px;
    selection-background-color: {c['accent']}; selection-color: {c['accent_ink']}; outline: 0; padding: 4px; }}
QComboBox QAbstractItemView::item {{ min-height: 24px; padding: 2px 10px; border-radius: 6px; color: {c['ink']}; }}
QComboBox QAbstractItemView::item:hover {{ background: {c['hover']}; }}
QComboBox QAbstractItemView::item:selected {{ background: {c['accent']}; color: {c['accent_ink']}; }}
QComboBoxPrivateContainer {{ background: {c['surface']}; border: none; }}
QCalendarWidget QWidget {{ alternate-background-color: {c['surface2']}; }}
QCalendarWidget QWidget#qt_calendar_navigationbar {{ background: {c['surface']}; padding: 4px; }}
QCalendarWidget QToolButton {{ color: {c['ink']}; font-weight: 600; padding: 4px 8px; border-radius: 8px; }}
QCalendarWidget QToolButton:hover {{ background: {c['hover']}; }}
QCalendarWidget QToolButton::menu-indicator {{ image: none; }}
QCalendarWidget QMenu {{ background: {c['surface']}; }}
QCalendarWidget QSpinBox {{ min-width: 60px; }}
QCalendarWidget QAbstractItemView:enabled {{ background: {c['surface']}; color: {c['ink']}; border: none;
    selection-background-color: {c['accent']}; selection-color: {c['accent_ink']}; outline: 0; }}
QCalendarWidget QAbstractItemView:disabled {{ color: {c['disabled']}; }}
QLabel#verdict {{ background: {c['banner']}; border-radius: {RADIUS}px; padding: 8px 10px; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ border: none; width: 16px; }}
QPlainTextEdit, QTextEdit, QTextBrowser {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: {RADIUS}px;
    selection-background-color: {c['accent']}; selection-color: {c['accent_ink']}; }}
QPushButton {{ background: {c['surface2']}; border: 1px solid {c['border']}; border-radius: {PILL}px; padding: 6px 14px; }}
QPushButton:hover {{ background: {c['hover']}; }}
QPushButton:pressed {{ background: {c['border2']}; }}
QPushButton:checked {{ background: {c['accent']}; color: {c['accent_ink']}; border-color: {c['accent']}; }}
QPushButton#primary {{ background: {c['accent']}; color: {c['accent_ink']}; border: 1px solid {c['accent']}; font-weight: 600; }}
QPushButton#primary:hover {{ background: {c['accent_dark']}; border-color: {c['accent_dark']}; }}
QPushButton#big {{ background: {c['accent']}; color: {c['accent_ink']}; border: none; font-weight: 600;
    font-size: {fs + 1.5}pt; padding: 9px 26px; border-radius: 16px; }}
QPushButton#big:hover {{ background: {c['accent_dark']}; }}
QPushButton:disabled, QPushButton#primary:disabled {{ color: {c['disabled']}; background: {c['bg']}; border-color: {c['grid']}; }}
QPushButton::menu-indicator {{ subcontrol-position: right center; right: 8px; }}
QToolBar {{ background: transparent; border: none; spacing: 3px; padding: 2px 4px; }}
QToolBar::separator {{ background: {c['border2']}; width: 1px; margin: 6px 6px; }}
QToolButton {{ padding: 4px 10px; border: 1px solid transparent; border-radius: {PILL}px; background: transparent; }}
QToolButton:hover {{ background: {c['surface2']}; }}
QToolButton:checked {{ background: {c['accent']}; color: {c['accent_ink']}; }}
QToolButton:disabled {{ color: {c['disabled']}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}
QFrame#seg {{ background: {c['seg']}; border-radius: 9px; }}
QFrame#seg QToolButton, QFrame#seg QPushButton {{ background: transparent; border: none; border-radius: 7px;
    padding: 3px 14px; margin: 2px; color: {c['ink']}; font-weight: 500; min-height: 0; }}
QFrame#seg QToolButton:hover:!checked, QFrame#seg QPushButton:hover:!checked {{ background: {c['hover']}; }}
QFrame#seg QToolButton:checked, QFrame#seg QPushButton:checked {{ background: {c['seg_sel']}; color: {c['ink']}; font-weight: 600; }}
QFrame#toolgroup {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 12px; }}
QFrame#toolgroup QToolButton {{ margin: 1px; }}
QTableWidget, QTableView, QTreeWidget, QTreeView, QListWidget, QListView {{ background: {c['surface']}; border: 1px solid {c['border']};
    border-radius: {RADIUS}px; gridline-color: {c['grid']}; alternate-background-color: {c['surface2']};
    selection-background-color: {c['selection']}; selection-color: {c['ink']}; outline: 0; }}
QListWidget#custlist {{ padding: 6px; border-radius: 14px; }}
QListWidget#custlist::item {{ min-height: 36px; padding: 0 8px; border-radius: 10px; margin: 1px 0; }}
QListWidget#custlist::item:hover {{ background: {c['hover']}; }}
QListWidget#custlist::item:selected {{ background: {c['selection']}; color: {c['ink']}; }}
QTreeWidget#libtree {{ padding: 6px; }}
QTreeWidget#libtree::item {{ min-height: 34px; padding: 0 6px; border-radius: 0; margin: 0; }}
QTreeWidget#libtree::item:hover {{ background: {c['hover']}; }}
QTreeWidget#libtree::item:selected {{ background: {c['selection']}; color: {c['ink']}; }}
QTreeWidget#libtree::branch {{ background: transparent; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: {c['surface']}; color: {c['ink2']}; padding: 6px 8px; border: none;
    border-bottom: 1px solid {c['grid']}; font-weight: 600; }}
QTableCornerButton::section {{ background: {c['surface']}; border: none; }}
QGroupBox {{ background: {c['surface']}; font-weight: 600; border: 1px solid {c['border']};
    border-radius: {CARD}px; margin-top: 22px; padding: 10px 8px 8px 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 6px; top: 2px; padding: 0 4px; color: {c['ink2']}; }}
QGroupBox QLabel, QGroupBox QCheckBox, QGroupBox QRadioButton {{ background: transparent; }}
QTabWidget::pane {{ border: 1px solid {c['border']}; border-radius: {RADIUS}px; top: -1px; background: {c['surface']}; }}
QTabWidget > QWidget, QTabWidget QStackedWidget > QWidget {{ background: {c['surface']}; }}
QTabBar::tab {{ background: {c['seg']}; color: {c['ink']}; padding: 4px 16px; border: none; margin: 0 0 4px 0; }}
QTabBar::tab:first {{ border-top-left-radius: 9px; border-bottom-left-radius: 9px; }}
QTabBar::tab:last {{ border-top-right-radius: 9px; border-bottom-right-radius: 9px; }}
QTabBar::tab:only-one {{ border-radius: 9px; }}
QTabBar::tab:selected {{ background: {c['seg_sel']}; font-weight: 600; }}
QProgressBar {{ border: none; border-radius: 5px; background: {c['surface2']}; text-align: center; min-height: 10px;
    max-height: 18px; color: {c['ink']}; font-size: {fs - 1.5}pt; }}
QProgressBar::chunk {{ background: {c['accent']}; border-radius: 5px; }}
QSlider::groove:horizontal {{ height: 4px; background: {c['border2']}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {c['accent']}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: #ffffff; border: 1px solid {c['disabled']}; width: 20px; height: 20px;
    margin: -9px 0; border-radius: 10px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {c['border2']}; border-radius: 4px; min-height: 30px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {c['border2']}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; border: none; height: 0; width: 0; }}
QSplitter::handle {{ background: {c['bg']}; }}
QToolTip {{ background: {c['surface']}; color: {c['ink']}; border: 1px solid {c['border2']}; border-radius: 6px; padding: 4px 6px; }}
QLabel#h1 {{ font-size: {fs + 7}pt; font-weight: 700; }}
QLabel#muted {{ color: {c['ink2']}; }}
QLabel#hint {{ color: {c['accent_text']}; font-weight: 500; }}
QLabel#kpi {{ font-size: {fs + 6}pt; font-weight: 700; background: transparent; }}
QLabel#kpilabel {{ color: {c['ink2']}; background: transparent; }}
QLabel#emptytitle {{ font-size: {fs + 4}pt; font-weight: 600; }}
QFrame#card {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: {CARD}px; }}
QFrame#card QLabel {{ background: transparent; }}
QFrame#empty {{ background: {c['surface']}; border: 1px dashed {c['border2']}; border-radius: {CARD}px; }}
QFrame#banner {{ background: {c['banner']}; border: none; border-radius: {RADIUS}px; }}
QPlainTextEdit#log {{ font-family: Consolas, 'DejaVu Sans Mono', monospace; font-size: 9pt; background: {c['log']}; }}
QWidget#side {{ background: {c['sidebar']}; border-radius: {CARD}px; }}
QWidget#side QLabel {{ background: transparent; }}
QLabel#projlabel {{ color: {c['nav_muted']}; padding: 10px 16px; font-size: {fs - 1}pt; }}
QToolButton#userbtn {{ text-align: left; color: {c['nav_text']}; background: transparent; border: none; border-radius: 8px; padding: 6px 12px; margin: 0 6px; font-weight: 600; }}
QToolButton#userbtn:hover {{ background: {c['nav_hover']}; }}
QToolButton#userbtn::menu-indicator {{ image: none; }}
QToolButton#updatebtn {{ text-align: left; color: {c['nav_muted']}; background: transparent; border: none; border-radius: 8px; padding: 6px 10px; margin: 0 6px; font-size: {fs - 1}pt; }}
QToolButton#updatebtn:hover {{ background: {c['nav_hover']}; color: {c['nav_text']}; }}
QToolButton#updatebtn[ready="true"] {{ background: {c['accent']}; color: {c['accent_ink']}; font-weight: 600; }}
QListWidget#nav {{ background: transparent; border: none; color: {c['nav_text']}; font-size: {fs + 0.5}pt; outline: 0; padding: 0 8px; }}
QListWidget#nav::item {{ padding: 7px 8px; border-radius: 8px; margin: 1px 0; border: none; }}
QListWidget#nav::item:selected {{ background: {c['nav_selected']}; color: #ffffff; }}
QListWidget#nav::item:hover:!selected {{ background: {c['nav_hover']}; }}
QLabel#brand {{ color: {c['ink']}; font-size: {fs + 4}pt; font-weight: 700; padding: 16px 16px 0 16px; }}
QLabel#brandsub {{ color: {c['ink2']}; font-size: {fs - 1}pt; padding: 0 16px 10px 16px; }}
"""


STYLE = build_style()


def _check_image() -> str:
    """A white tick drawn at run time (no SVG plug-in needed) for ticked boxes."""
    import tempfile
    d = os.path.join(tempfile.gettempdir(), "cairn_theme")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "check.png")
    pm = QtGui.QPixmap(36, 36)
    pm.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    pen = QtGui.QPen(QtGui.QColor("white"), 5, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
    p.setPen(pen)
    p.drawPolyline([QtCore.QPointF(8, 19), QtCore.QPointF(15, 26), QtCore.QPointF(28, 10)])
    p.end()
    pm.save(path, "PNG")
    return path.replace("\\", "/")


def _chevron_image(down: bool, color: str) -> str:
    """A small chevron (tree expand arrows), drawn at run time in the theme's colour."""
    import tempfile
    d = os.path.join(tempfile.gettempdir(), "cairn_theme")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"chev_{'d' if down else 'r'}_{color.strip('#')}.png")
    pm = QtGui.QPixmap(32, 32)
    pm.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.setPen(QtGui.QPen(QtGui.QColor(color), 3.5, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
    P = QtCore.QPointF
    p.drawPolyline([P(10, 13), P(16, 19), P(22, 13)] if down else [P(13, 10), P(19, 16), P(13, 22)])
    p.end()
    pm.save(path, "PNG")
    return path.replace("\\", "/")


def _indicator_style() -> str:
    img = _check_image()
    cr, cd = _chevron_image(False, T["ink2"]), _chevron_image(True, T["ink2"])
    return f"""
QTreeWidget#libtree::branch:has-children:closed {{ image: url({cr}); }}
QTreeWidget#libtree::branch:has-children:open {{ image: url({cd}); }}
QTreeWidget#libtree::branch:selected {{ background: {T['selection']}; border-top-left-radius: 8px;
    border-bottom-left-radius: 8px; }}
QCheckBox::indicator, QGroupBox::indicator {{ width: 15px; height: 15px; border: 1px solid {T['border2']};
    border-radius: 4px; background: {T['surface2']}; }}
QCheckBox::indicator:hover {{ border-color: {T['accent']}; }}
QCheckBox::indicator:checked, QGroupBox::indicator:checked {{ background: {T['accent']}; border-color: {T['accent']};
    image: url({img}); }}
QCheckBox::indicator:disabled {{ background: {T['bg']}; border-color: {T['border']}; }}
QCheckBox::indicator:checked:disabled {{ background: {T['disabled']}; border-color: {T['disabled']}; }}
QCheckBox:disabled, QRadioButton:disabled {{ color: {T['disabled']}; }}
"""


def theme_palette() -> QtGui.QPalette:
    """Palette for the Fusion style in the current theme (so checkboxes,
    scroll bars, menus and native-looking parts match the stylesheet)."""
    P = QtGui.QPalette
    pal = P()
    c = QtGui.QColor
    roles = {
        P.Window: T["bg"], P.WindowText: T["ink"], P.Base: T["surface"], P.AlternateBase: T["surface2"],
        P.ToolTipBase: T["surface"], P.ToolTipText: T["ink"], P.PlaceholderText: T["placeholder"],
        P.Text: T["ink"], P.Button: T["surface2"], P.ButtonText: T["ink"], P.BrightText: "#ffffff",
        P.Highlight: T["accent"], P.HighlightedText: T["accent_ink"], P.Link: T["link"],
        P.LinkVisited: T["link_visited"], P.Light: T["hover"], P.Midlight: T["grid"],
        P.Mid: T["border2"], P.Dark: T["disabled"], P.Shadow: "#000000" if THEME_NAME == "dark" else "#6b7178",
    }
    for role, col in roles.items():
        pal.setColor(role, c(col))
    for role in (P.WindowText, P.Text, P.ButtonText):
        pal.setColor(P.Disabled, role, c(T["disabled"]))
    return pal


_fonts_loaded = None


def load_fonts() -> str:
    """Register the bundled Inter font; returns the family to use."""
    global _fonts_loaded
    if _fonts_loaded is None:
        _fonts_loaded = ""
        d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
        if getattr(sys, "frozen", False):
            d = os.path.join(resource_dir(), "cairn", "gui", "fonts")
        for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if f.lower().endswith((".otf", ".ttf")):
                fid = QtGui.QFontDatabase.addApplicationFont(os.path.join(d, f))
                fams = QtGui.QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
                if fams and not _fonts_loaded:
                    _fonts_loaded = fams[0]
    return _fonts_loaded


def apply_theme(app: QtWidgets.QApplication, name: str | None = None):
    """Apply the current theme (or switch to `name`, "dark" / "light") to the whole program."""
    switching = name is not None and name != THEME_NAME
    if name is not None:
        _set_theme_name(name)
    try:   # Qt 6.8+: native parts (title bar, file dialogs) follow the same scheme
        app.styleHints().setColorScheme(QtCore.Qt.ColorScheme.Dark if THEME_NAME == "dark"
                                        else QtCore.Qt.ColorScheme.Light)
    except AttributeError:
        pass
    if not isinstance(app.style(), _ThemeStyle):
        app.setStyle(_ThemeStyle())
    if not getattr(app, "_cairn_combo_filter", None):
        app._cairn_combo_filter = _ComboFilter(app)
        app.installEventFilter(app._cairn_combo_filter)
    fam = load_fonts()
    f = QtGui.QFont(fam or app.font().family())
    if fam:
        f.setFamilies([fam, "Segoe UI Variable", "Segoe UI"])
    f.setPointSizeF(FONT_PT)
    f.setHintingPreference(QtGui.QFont.PreferNoHinting)
    app.setFont(f)
    app.setPalette(theme_palette())
    global STYLE
    STYLE = build_style()
    app.setStyleSheet(STYLE + _indicator_style())
    pg = sys.modules.get("pyqtgraph")
    if pg is not None:
        pg.setConfigOptions(background=T["plot_bg"], foreground=T["plot_fg"])
        for w in app.allWidgets():
            if isinstance(w, pg.GraphicsView):
                w.setBackground(T["plot_bg"])
    if switching:
        theme_bus().changed.emit()


class _ThemeStyle(QtWidgets.QProxyStyle):
    """Fusion, without the stock icons on dialog buttons and with drop-down lists that open below the box."""

    def __init__(self):
        super().__init__(QtWidgets.QStyleFactory.create("Fusion"))
        self.setObjectName("fusion")

    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint in (QtWidgets.QStyle.SH_DialogButtonBox_ButtonsHaveIcons, QtWidgets.QStyle.SH_ComboBox_Popup):
            return 0
        return super().styleHint(hint, option, widget, returnData)


def _scroll_target(w: QtWidgets.QWidget, horizontal: bool):
    """The nearest scroll bar above ``w`` that can move, so the page scrolls instead of the control."""
    p = w.parentWidget()
    while p is not None:
        if isinstance(p, QtWidgets.QAbstractScrollArea):
            bar = p.horizontalScrollBar() if horizontal else p.verticalScrollBar()
            if bar is not None and bar.maximum() > bar.minimum():
                return bar
        p = p.parentWidget()
    return None


class _ComboFilter(QtCore.QObject):
    """Every drop-down opens as a plain list showing all its choices (no scrolling for short lists).
    The mouse wheel never changes a drop-down (and a number box only once it was clicked into):
    scrolling the page over one scrolls the page, so settings don't change by accident."""

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QtCore.QEvent.Wheel and isinstance(obj, (QtWidgets.QComboBox, QtWidgets.QAbstractSpinBox)):
            if isinstance(obj, QtWidgets.QComboBox) or not obj.hasFocus():
                horiz = abs(ev.angleDelta().x()) > abs(ev.angleDelta().y())
                bar = _scroll_target(obj, horiz)
                if bar is not None:
                    QtWidgets.QApplication.sendEvent(bar, ev)
                return True
        if isinstance(obj, QtWidgets.QComboBox):
            if t == QtCore.QEvent.Polish and not isinstance(obj.itemDelegate(), QtWidgets.QStyledItemDelegate):
                obj.setItemDelegate(QtWidgets.QStyledItemDelegate(obj))     # so the themed item style applies
            elif t in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.KeyPress, QtCore.QEvent.Polish):
                obj.setMaxVisibleItems(max(10, min(obj.count(), 40)))
        return False


class ValueCombo(QtWidgets.QComboBox):
    """A drop-down of numbers with the spin box's value() / setValue() / valueChanged."""
    valueChanged = QtCore.Signal(float)

    def __init__(self, values, fmt="{:g}", value=None, parent=None, labels=None, exact=False):
        """labels: {value: text} for some entries ("Auto"); exact: setValue keeps a value that is not
        in the list (adding it in order) instead of taking the nearest."""
        super().__init__(parent)
        self.fmt, self.labels, self.exact = fmt, dict(labels or {}), exact
        for v in values:
            self.addItem(self._text(v), float(v))
        self.currentIndexChanged.connect(lambda _i: self.valueChanged.emit(self.value()))
        if value is not None:
            self.setValue(value)

    def _text(self, v) -> str:
        for k, t in self.labels.items():
            if abs(float(k) - float(v)) < 1e-9:
                return t
        return self.fmt.format(v)

    def value(self) -> float:
        v = self.currentData()
        return float(v) if v is not None else 0.0

    def setValue(self, v: float):
        v = float(v)
        if not self.count():
            return
        i = min(range(self.count()), key=lambda k: abs(float(self.itemData(k)) - v))
        if self.exact and abs(float(self.itemData(i)) - v) > 1e-9 * max(1.0, abs(v)):
            i = next((k for k in range(self.count()) if float(self.itemData(k)) > v), self.count())
            self.insertItem(i, self._text(v), v)
        self.setCurrentIndex(i)

    def set_values(self, values, fmt=None):
        """New list (and format), keeping the value as near as it can be."""
        v = self.value() if self.count() else None
        self.blockSignals(True)
        if fmt:
            self.fmt = fmt
        self.clear()
        for x in values:
            self.addItem(self._text(x), float(x))
        if v is not None:
            self.setValue(v)
        self.blockSignals(False)

    # spin-box API the old code used
    def setSuffix(self, _s):
        pass

    def setRange(self, *_a):
        pass

    def setDecimals(self, _d):
        pass

    def setSingleStep(self, _s):
        pass


def nav_icon(kind: str, color: str, size: int = 40) -> QtGui.QIcon:
    """Simple line icons in the spirit of SF Symbols (drawn, so they follow the theme)."""
    pm = QtGui.QPixmap(size, size)
    pm.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.scale(size / 40, size / 40)
    pen = QtGui.QPen(QtGui.QColor(color), 3.2, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
    p.setPen(pen)
    P = QtCore.QPointF
    if kind == "projects":
        path = QtGui.QPainterPath(P(5, 12)); path.lineTo(16, 12); path.lineTo(19, 15); path.lineTo(35, 15)
        path.lineTo(35, 32); path.lineTo(5, 32); path.closeSubpath(); p.drawPath(path)
    elif kind == "images":
        p.drawRoundedRect(QtCore.QRectF(5, 9, 30, 23), 4, 4)
        p.drawPolyline([P(8, 29), P(16, 19), P(22, 25), P(26, 21), P(33, 29)])
        p.drawEllipse(P(27, 15), 2.2, 2.2)
    elif kind == "process":
        p.drawArc(QtCore.QRectF(7, 7, 26, 26), 30 * 16, 250 * 16)
        p.drawPolyline([P(33, 9), P(33, 16), P(26, 16)])
    elif kind == "piles":
        path = QtGui.QPainterPath(P(4, 31)); path.cubicTo(12, 30, 15, 12, 21, 12); path.cubicTo(27, 12, 29, 30, 36, 31)
        p.drawPath(path); p.drawLine(P(4, 31), P(36, 31))
    elif kind == "cutfill":
        p.drawLine(P(4, 22), P(36, 22))
        p.drawPolyline([P(8, 22), P(14, 12), P(20, 22)]); p.drawPolyline([P(22, 22), P(28, 31), P(34, 22)])
    elif kind == "timeline":
        p.drawRoundedRect(QtCore.QRectF(5, 8, 30, 24), 4, 4)
        p.drawLine(P(20, 8), P(20, 32))
        p.drawPolyline([P(16, 4), P(20, 8), P(24, 4)])
        p.drawPolyline([P(16, 36), P(20, 32), P(24, 36)])
    elif kind == "report":
        p.drawRoundedRect(QtCore.QRectF(9, 5, 22, 30), 3, 3)
        for y in (13, 19, 25):
            p.drawLine(P(14, y), P(26, y))
    elif kind == "contours":            # nested contour rings
        p.drawEllipse(QtCore.QRectF(5, 8, 30, 24)); p.drawEllipse(QtCore.QRectF(11, 13, 18, 14))
        p.drawEllipse(QtCore.QRectF(17, 18, 6, 4))
    elif kind == "qa":
        p.drawEllipse(QtCore.QRectF(6, 6, 28, 28)); p.drawPolyline([P(13, 20), P(18, 25), P(27, 15)])
    elif kind == "customer":            # a building
        p.drawRoundedRect(QtCore.QRectF(8, 6, 24, 29), 2, 2)
        for x in (14, 23):
            for y in (12, 19):
                p.drawLine(P(x, y), P(x + 3, y))
        p.drawLine(P(17, 35), P(17, 28)); p.drawLine(P(23, 35), P(23, 28))
    elif kind == "site":                # a map pin
        path = QtGui.QPainterPath(P(20, 36))
        path.cubicTo(12, 26, 8, 21, 8, 16); path.arcTo(QtCore.QRectF(8, 4, 24, 24), 180, -180)
        path.cubicTo(32, 21, 28, 26, 20, 36); p.drawPath(path)
        p.drawEllipse(P(20, 16), 4, 4)
    elif kind == "section":             # a stack of sheets (a section of the site's work)
        p.drawRoundedRect(QtCore.QRectF(6, 14, 28, 20), 3, 3)
        p.drawLine(P(10, 9), P(30, 9))
    elif kind == "survey":              # a calendar page
        p.drawRoundedRect(QtCore.QRectF(6, 9, 28, 26), 4, 4)
        p.drawLine(P(6, 17), P(34, 17)); p.drawLine(P(13, 5), P(13, 11)); p.drawLine(P(27, 5), P(27, 11))
    elif kind == "status":              # a board of three columns
        p.drawRoundedRect(QtCore.QRectF(5, 7, 30, 26), 4, 4)
        p.drawLine(P(15, 7), P(15, 33)); p.drawLine(P(25, 7), P(25, 33))
    elif kind == "reports":             # a sheet going out
        p.drawRoundedRect(QtCore.QRectF(6, 5, 20, 27), 3, 3)
        p.drawLine(P(11, 13), P(21, 13)); p.drawLine(P(11, 19), P(19, 19))
        p.drawPolyline([P(24, 29), P(35, 29)]); p.drawPolyline([P(31, 25), P(35, 29), P(31, 33)])
    elif kind == "batch":
        for y in (10, 17, 24):
            p.drawRoundedRect(QtCore.QRectF(7, y, 26, 7), 2, 2)
    p.end()
    return QtGui.QIcon(pm)


def settings() -> QtCore.QSettings:
    return QtCore.QSettings(SETTINGS_NAME, SETTINGS_NAME)    # (kept from the earlier name: settings carry over)


class AppState(QtCore.QObject):
    """Holds the open project and broadcasts changes to every page."""
    projectLoaded = QtCore.Signal()
    surfacesChanged = QtCore.Signal()
    pilesChanged = QtCore.Signal()
    pileUpdated = QtCore.Signal(int)
    unitsChanged = QtCore.Signal()
    imagesChanged = QtCore.Signal()
    detailsChanged = QtCore.Signal()         # survey date / report details changed on another page
    edited = QtCore.Signal()                 # any change to the open project (see mark_dirty)
    status = QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        self.project = Project()
        self.dirty = False

    def set_project(self, p: Project):
        from ..core import editlock
        if self.project is not None:
            editlock.release(self.project.path)
            self.project.close()
        self.project = p
        editlock.acquire(p.path)
        self.dirty = False
        self.note_disk()
        self.projectLoaded.emit()

    @staticmethod
    def _digest(path):
        import hashlib
        try:
            with open(path, "rb") as f:
                return hashlib.sha1(f.read()).hexdigest()
        except OSError:
            return None

    def note_disk(self):
        """Remember the project file's time on disk and what was in it (to notice another program
        changing it)."""
        path = self.project.path if self.project is not None else ""
        ok = bool(path) and os.path.exists(path)
        self.disk_mtime = os.path.getmtime(path) if ok else None
        self.disk_digest = self._digest(path) if ok else None

    def changed_on_disk(self) -> bool:
        """The project file was written by something else (e.g. the batch queue) since it was opened.
        A newer time alone isn't enough: a network share can report a later time for the file this
        program just saved, so what is in it is compared too."""
        path = self.project.path if self.project is not None else ""
        if not path or not os.path.exists(path) or getattr(self, "disk_mtime", None) is None:
            return False
        mt = os.path.getmtime(path)
        if mt <= self.disk_mtime + 0.5:
            return False
        if getattr(self, "disk_digest", None) and self._digest(path) == self.disk_digest:
            self.disk_mtime = mt              # the same file (only its time moved)
            return False
        return True

    def mark_dirty(self):
        self.dirty = True
        self.edited.emit()


class TaskCancelled(Exception):
    """Raised inside a job when the user cancels it."""


class Worker(QtCore.QThread):
    """Run ``fn(progress)`` in a thread. progress(percent:int, text:str='')."""
    progress = QtCore.Signal(int, str)
    done = QtCore.Signal(object)
    failed = QtCore.Signal(str)

    _alive: set = set()

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn
        self._cancel = False
        Worker._alive.add(self)
        self.finished.connect(lambda: Worker._alive.discard(self))

    def cancel(self):
        self._cancel = True

    @property
    def cancelled(self):
        return self._cancel

    def run(self):
        try:
            def report(p, t=""):
                if self._cancel:                  # stopped by the user: end the job at its next step
                    raise TaskCancelled()
                self.progress.emit(int(p), str(t))
            res = self.fn(report)
            self.done.emit(res)
        except TaskCancelled:
            self.failed.emit("Cancelled")
        except Exception as exc:  # noqa: BLE001
            if self._cancel:
                self.failed.emit("Cancelled")
                return
            traceback.print_exc()
            self.failed.emit(f"{exc}")


def run_task(parent, fn, on_done=None, title="Working...", text="", modal=True):
    """Run fn in a worker with a progress dialog. Returns the worker. Cancel (or closing the dialog)
    stops the job at its next progress step and drops its result."""
    dlg = None
    w = Worker(fn, parent)
    if modal:
        dlg = QtWidgets.QProgressDialog(text or title, "Cancel", 0, 100, parent)
        dlg.setWindowTitle(title)
        dlg.setWindowModality(QtCore.Qt.WindowModal)
        dlg.setMinimumDuration(300)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setValue(0)

        def cancelled():
            if not dlg.isVisible() or w.isFinished() or getattr(w, "_returned", False):
                return                                  # (Qt also emits this when the dialog resets/closes)
            w.cancel()
            dlg.hide()
            st = getattr(parent, "state", None)
            if st is not None and hasattr(st, "status"):
                st.status.emit(f"{title}: cancelled")

        dlg.canceled.connect(cancelled)

    def prog(p, t):
        if dlg and not w.cancelled:
            dlg.setValue(max(0, min(100, p)))
            if t:
                dlg.setLabelText(t)

    def ok(res):
        w._returned = True
        if dlg:
            dlg.close()
        if w.cancelled:
            return
        if on_done:
            on_done(res)

    def bad(msg):
        w._returned = True
        if dlg:
            dlg.close()
        if w.cancelled or msg == "Cancelled":
            return
        QtWidgets.QMessageBox.warning(parent, title, msg)

    w.progress.connect(prog)
    w.done.connect(ok)
    w.failed.connect(bad)
    w.start()
    return w


def card(title: str, value: str = "-") -> tuple[QtWidgets.QFrame, QtWidgets.QLabel]:
    f = QtWidgets.QFrame()
    f.setObjectName("card")
    lay = QtWidgets.QVBoxLayout(f)
    lay.setContentsMargins(12, 8, 12, 8)
    v = QtWidgets.QLabel(value)
    v.setObjectName("kpi")
    t = QtWidgets.QLabel(title)
    t.setObjectName("kpilabel")
    lay.addWidget(v)
    lay.addWidget(t)
    return f, v


def h1(text: str) -> QtWidgets.QLabel:
    l = QtWidgets.QLabel(text)
    l.setObjectName("h1")
    return l


def muted(text: str) -> QtWidgets.QLabel:
    l = QtWidgets.QLabel(text)
    l.setObjectName("muted")
    l.setWordWrap(True)
    return l


def hint(text: str = "") -> QtWidgets.QLabel:
    """The page's "next step" line (accent coloured)."""
    l = QtWidgets.QLabel(text)
    l.setObjectName("hint")
    l.setWordWrap(True)
    l.setTextFormat(QtCore.Qt.RichText)
    return l


class EmptyState(QtWidgets.QFrame):
    """A friendly "nothing here yet" panel with one big next-step button."""

    def __init__(self, title: str, text: str, button: str = "", on_click=None, parent=None):
        super().__init__(parent)
        self.setObjectName("empty")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(30, 36, 30, 36)
        lay.setSpacing(10)
        lay.addStretch(1)
        self.title = QtWidgets.QLabel(title)
        self.title.setObjectName("emptytitle")
        self.title.setAlignment(QtCore.Qt.AlignCenter)
        self.text = QtWidgets.QLabel(text)
        self.text.setObjectName("muted")
        self.text.setAlignment(QtCore.Qt.AlignCenter)
        self.text.setWordWrap(True)
        lay.addWidget(self.title)
        lay.addWidget(self.text)
        self.button = None
        if button:
            self.button = QtWidgets.QPushButton(button)
            self.button.setObjectName("big")
            self.button.setCursor(QtCore.Qt.PointingHandCursor)
            if on_click:
                self.button.clicked.connect(on_click)
            row = QtWidgets.QHBoxLayout()
            row.addStretch(1)
            row.addWidget(self.button)
            row.addStretch(1)
            lay.addSpacing(6)
            lay.addLayout(row)
        lay.addStretch(1)


class Segmented(QtWidgets.QFrame):
    """An Apple-style segmented control: one choice of a few, shown side by side."""
    changed = QtCore.Signal(str)

    def __init__(self, choices, parent=None):
        """choices: [(key, label, tooltip), ...]"""
        super().__init__(parent)
        self.setObjectName("seg")
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(1, 1, 1, 1)
        lay.setSpacing(0)
        self.group = QtWidgets.QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = {}
        for item in choices:
            key, label = item[0], item[1]
            b = QtWidgets.QToolButton()
            b.setText(label)
            b.setCheckable(True)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            if len(item) > 2:
                b.setToolTip(item[2])
            b.clicked.connect(lambda _=False, k=key: self.changed.emit(k))
            self.group.addButton(b)
            lay.addWidget(b)
            self.buttons[key] = b

    def set_current(self, key: str):
        b = self.buttons.get(key)
        if b is not None:
            b.setChecked(True)

    def current(self) -> str:
        for k, b in self.buttons.items():
            if b.isChecked():
                return k
        return ""


class _FitWrapped(QtCore.QObject):
    def eventFilter(self, obj, ev):
        if ev.type() == QtCore.QEvent.Resize:
            h = obj.heightForWidth(obj.width())
            if h > 0 and obj.minimumHeight() != h:
                obj.setMinimumHeight(h)
        return False


def fit_wrapped(label: QtWidgets.QLabel) -> QtWidgets.QLabel:
    """Keep a word-wrapped label as tall as its text needs at its width (in dialogs Qt doesn't
    always, and the text is then cut off or drawn over the next row)."""
    label.setWordWrap(True)
    label.installEventFilter(_FitWrapped(label))
    return label


def scroll_column(min_w: int = 320, max_w: int = 520, margins=(0, 0, 8, 0)):
    """A side column that scrolls instead of squeezing its contents when the window is short.
    Returns (scroll_area, layout); add the scroll area to the page and the widgets to the layout."""
    sc = QtWidgets.QScrollArea()
    sc.setWidgetResizable(True)
    sc.setFrameShape(QtWidgets.QFrame.NoFrame)
    sc.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
    sc.setMinimumWidth(min_w)
    if max_w:
        sc.setMaximumWidth(max_w)
    inner = QtWidgets.QWidget()
    lay = QtWidgets.QVBoxLayout(inner)
    lay.setContentsMargins(*margins)
    sc.setWidget(inner)
    return sc, lay


def fit_form(form: QtWidgets.QFormLayout) -> QtWidgets.QFormLayout:
    """Let a form put a field under its label when the column is narrow, rather than squash it."""
    form.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
    form.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
    form.setLabelAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
    return form


def open_path(path: str):
    QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(path))


def num_item(value, fmt="{:,.0f}") -> QtWidgets.QTableWidgetItem:
    it = QtWidgets.QTableWidgetItem("" if value is None else fmt.format(value))
    it.setData(QtCore.Qt.UserRole, value if value is not None else -1e300)
    it.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
    return it


class NumItem(QtWidgets.QTableWidgetItem):
    """Sorts by numeric value."""
    def __lt__(self, other):
        a = self.data(QtCore.Qt.UserRole)
        b = other.data(QtCore.Qt.UserRole)
        try:
            return float(a) < float(b)
        except (TypeError, ValueError):
            return super().__lt__(other)


def nitem(value, fmt="{:,.0f}") -> NumItem:
    it = NumItem("" if value is None else fmt.format(value))
    it.setData(QtCore.Qt.UserRole, value if value is not None else -1e300)
    it.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
    it.setFlags(it.flags() & ~QtCore.Qt.ItemIsEditable)
    return it


def titem(text) -> QtWidgets.QTableWidgetItem:
    it = QtWidgets.QTableWidgetItem(str(text))
    it.setFlags(it.flags() & ~QtCore.Qt.ItemIsEditable)
    return it


def resource_dir() -> str:
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ColorButton(QtWidgets.QToolButton):
    """Swatch button with a palette menu, "Custom…" and (optionally) "Automatic".

    ``chosen(str)`` is emitted with a "#rrggbb" colour, or "" for automatic."""
    chosen = QtCore.Signal(str)

    def __init__(self, auto_text: str = "", parent=None):
        super().__init__(parent)
        from ..core.project import EXTRA_COLORS, MATERIAL_COLORS
        self._color, self._shown = "", "#8c8c8c"
        self.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.setToolTip("Colour used on the map, in the 3D view and in every report")
        menu = QtWidgets.QMenu(self)
        grid = QtWidgets.QWidget()
        gl = QtWidgets.QGridLayout(grid)
        gl.setContentsMargins(8, 8, 8, 4)
        gl.setSpacing(4)
        for i, c in enumerate(MATERIAL_COLORS + EXTRA_COLORS):
            b = QtWidgets.QToolButton()
            b.setFixedSize(26, 26)
            b.setToolTip(c)
            b.setStyleSheet(f"QToolButton{{background:{c};border:1px solid #00000055;border-radius:4px}}"
                            "QToolButton:hover{border:2px solid palette(text)}")
            b.clicked.connect(lambda _=False, c=c: (menu.close(), self._pick(c)))
            gl.addWidget(b, i // 8, i % 8)
        wa = QtWidgets.QWidgetAction(menu)
        wa.setDefaultWidget(grid)
        menu.addAction(wa)
        menu.addSeparator()
        menu.addAction("Custom colour…", self._custom)
        if auto_text:
            menu.addAction(auto_text, lambda: self._pick(""))
        self.setMenu(menu)

    def _custom(self):
        c = QtWidgets.QColorDialog.getColor(QtGui.QColor(self._shown), self, "Pick a colour")
        if c.isValid():
            self._pick(c.name())

    def _pick(self, c: str):
        self.chosen.emit(c)

    def set_color(self, own: str, shown: str, label: str = ""):
        """own: the stored colour ("" = automatic); shown: the colour actually used."""
        self._color, self._shown = own, shown
        pm = QtGui.QPixmap(28, 16)
        pm.fill(QtGui.QColor(shown))
        p = QtGui.QPainter(pm)
        p.setPen(QtGui.QColor(0, 0, 0, 90))
        p.drawRect(0, 0, 27, 15)
        p.end()
        self.setIcon(QtGui.QIcon(pm))
        self.setIconSize(pm.size())
        self.setText(label or (shown.upper() if own else "Material colour"))


def record(page, what: str, detail: str = "", save: bool = True):
    """Note a step in the open survey's history under the signed-in person (and save it, so the
    other computers and the Status page see it)."""
    from ..core import activity
    st = page.state
    activity.log(st.project, what, detail)
    st.mark_dirty()
    win = page.window()
    if save and st.project.path and hasattr(win, "save_project"):
        win.save_project()


class FlowLayout(QtWidgets.QLayout):
    """Lays widgets out left to right and wraps them onto the next line when there isn't room (toolbars
    that must fit narrow windows). ``addStretch`` is accepted and ignored (items keep their size)."""

    def __init__(self, parent=None, spacing: int = 8):
        super().__init__(parent)
        self._items: list = []
        self._sp = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):  # noqa: N802
        self._items.append(item)

    def addStretch(self, _s=0):  # noqa: N802
        pass

    def addSpacing(self, n):  # noqa: N802
        self.addItem(QtWidgets.QSpacerItem(n, 0, QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Minimum))

    def count(self):
        return len(self._items)

    def itemAt(self, i):  # noqa: N802
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):  # noqa: N802
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):  # noqa: N802
        return QtCore.Qt.Orientations(0)

    def hasHeightForWidth(self):  # noqa: N802
        return True

    def heightForWidth(self, w):  # noqa: N802
        return self._do(QtCore.QRect(0, 0, w, 0), True)

    def setGeometry(self, rect):  # noqa: N802
        super().setGeometry(rect)
        self._do(rect, False)

    def sizeHint(self):  # noqa: N802
        w = sum(i.sizeHint().width() for i in self._visible()) + self._sp * max(0, len(self._visible()) - 1)
        h = max((i.sizeHint().height() for i in self._visible()), default=0)
        m = self.contentsMargins()
        return QtCore.QSize(w + m.left() + m.right(), h + m.top() + m.bottom())

    def minimumSize(self):  # noqa: N802
        s = QtCore.QSize()
        for i in self._visible():
            s = s.expandedTo(i.minimumSize())
        m = self.contentsMargins()
        return s + QtCore.QSize(m.left() + m.right(), m.top() + m.bottom())

    def _visible(self):
        return [i for i in self._items if not (i.widget() and i.widget().isHidden())]

    def _do(self, rect, test):
        m = self.contentsMargins()
        r = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line_h = r.x(), r.y(), 0
        row: list = []

        def place_row():
            for it, px in row:          # centre each item on its line
                sz = it.sizeHint()
                it.setGeometry(QtCore.QRect(QtCore.QPoint(px, y + (line_h - sz.height()) // 2), sz))

        for it in self._visible():
            sz = it.sizeHint()
            if x > r.x() and x + sz.width() > r.right() + 1:
                if not test:
                    place_row()
                row = []
                x, y = r.x(), y + line_h + self._sp
                line_h = 0
            row.append((it, x))
            x += sz.width() + self._sp
            line_h = max(line_h, sz.height())
        if not test:
            place_row()
        return y + line_h - rect.y() + m.bottom()


class ClickCard(QtWidgets.QFrame):
    """A card that works like a button but grows with its text (a button with a layout keeps one height,
    and wrapped text in a narrow column was drawn over the next line)."""
    clicked = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(QtCore.Qt.WA_Hover, True)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Minimum)

    def mouseReleaseEvent(self, e):  # noqa: N802
        if e.button() == QtCore.Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)


class WrapBar(QtWidgets.QWidget):
    """A toolbar that wraps onto another line when the window is narrow, instead of hiding its last buttons
    behind a small » arrow (QToolBar does that, and the buttons were easy to miss). Same calls as QToolBar:
    addAction(text or QAction), addWidget(widget), addSeparator()."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("wrapbar")
        self._lay = FlowLayout(self, spacing=3)
        self._lay.setContentsMargins(4, 2, 4, 2)
        self._buttons: dict = {}

    def setIconSize(self, _size):  # noqa: N802  (kept for QToolBar code)
        pass

    def addWidget(self, w):  # noqa: N802
        self._lay.addWidget(w)
        return w                          # (like QToolBar's action: setVisible() hides it)

    def addAction(self, a, *args):  # noqa: N802
        if isinstance(a, str):
            a = QtGui.QAction(a, self)
        b = QtWidgets.QToolButton()
        b.setAutoRaise(True)
        b.setDefaultAction(a)
        b.setToolButtonStyle(QtCore.Qt.ToolButtonTextOnly)
        b.setVisible(a.isVisible())
        a.changed.connect(lambda b=b, a=a: b.setVisible(a.isVisible()))
        self._buttons[a] = b
        self._lay.addWidget(b)
        return a

    def widgetForAction(self, a):  # noqa: N802
        return self._buttons.get(a)

    def addSeparator(self):  # noqa: N802
        s = QtWidgets.QFrame()
        s.setObjectName("wrapsep")
        s.setFixedSize(13, 22)
        s.setStyleSheet(f"QFrame#wrapsep {{ border:none; border-left:1px solid {T['border2']}; margin:0 6px; }}")
        self._lay.addWidget(s)
        return s
