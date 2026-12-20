from string import Template

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFontInfo, QPalette


PAGE = 12
GAP = 8
TIGHT = 4
SECTION = 16
ROW = 26

BLACK = "#000000"
SHARK = "#252525"
MASALA = "#3e3e3e"
CHICAGO = "#5d5d5d"
GRAY = "#818181"
SHADY_LADY = "#a6a6a6"
QUILL_GRAY = "#d3d3d3"
INK = "#fefefe"
ACCENT = "#2560ff"
ROYAL_BLUE = "#4a7aff"
CORNFLOWER_BLUE = "#6f96ff"
JORDY_BLUE = "#8fadff"
PERANO = "#b0c5ff"
HAWKES_BLUE = "#d2deff"
TITAN_WHITE = "#edf1ff"

DARK_SELECTION = "#25345c"
DARK_LINK = JORDY_BLUE
LIGHT_LINK = QColor(ACCENT).darker(120).name()


def apply(app, mode="system"):
    if getattr(app, "_dockmoid_native_palette", None) is None:
        app._dockmoid_native_palette = app.palette()
    palette = QPalette(app._dockmoid_native_palette)
    dark = mode == "dark"
    if mode == "system":
        color_scheme = getattr(app.styleHints(), "colorScheme", None)
        scheme = color_scheme() if color_scheme else None
        if scheme is None or scheme == Qt.ColorScheme.Unknown:
            dark = palette.window().color().lightness() < 128
        else:
            dark = scheme == Qt.ColorScheme.Dark
    if dark:
        colours = {
            "window": SHARK, "surface": "#303030", "raised": MASALA, "text": INK,
            "muted": SHADY_LADY, "line": MASALA, "field": "#202020", "selected": DARK_SELECTION,
            "on_focus": BLACK, "focus": DARK_LINK, "danger": "#ffaaa6",
            "border": CHICAGO, "hover": "#404040", "disabled": "#999999",
            "handle": GRAY, "stripe": "#2b2b2b", "outline": GRAY,
        }
    else:
        colours = {
            "window": INK, "surface": "#f6f6f6", "raised": "#ededed", "text": SHARK,
            "muted": CHICAGO, "line": QUILL_GRAY, "field": INK, "selected": HAWKES_BLUE,
            "on_focus": INK, "focus": LIGHT_LINK, "danger": "#a22e39",
            "border": SHADY_LADY, "hover": TITAN_WHITE, "disabled": "#696969",
            "handle": GRAY, "stripe": "#f6f6f6", "outline": GRAY,
        }
    if mode == "system" and dark == (palette.window().color().lightness() < 128):
        colours.update(
            window=palette.window().color().name(), text=palette.windowText().color().name(),
            surface=palette.button().color().name(), raised=palette.button().color().name(),
            field=palette.base().color().name(), stripe=palette.alternateBase().color().name(),
        )
    role = QPalette.ColorRole
    for key, value in {
        role.Window: colours["window"], role.WindowText: colours["text"],
        role.Base: colours["field"], role.AlternateBase: colours["stripe"],
        role.Button: colours["raised"], role.ButtonText: colours["text"],
        role.Text: colours["text"], role.PlaceholderText: colours["muted"],
        role.ToolTipBase: colours["surface"], role.ToolTipText: colours["text"],
        role.Highlight: ACCENT, role.HighlightedText: INK, role.Link: colours["focus"],
        role.Mid: colours["border"], role.Dark: colours["line"], role.Light: colours["hover"],
    }.items():
        palette.setColor(key, QColor(value))
    for key in (role.WindowText, role.Text, role.ButtonText, role.PlaceholderText):
        palette.setColor(QPalette.ColorGroup.Disabled, key, QColor(colours["disabled"]))
    app.setPalette(palette)
    app.setStyle("Fusion")
    size = QFontInfo(app.font()).pointSizeF()
    app.setStyleSheet(_STYLE.substitute(
        colours, accent=ACCENT, ink=INK, primary_hover=ROYAL_BLUE, primary_pressed=LIGHT_LINK,
        selection_edge=CORNFLOWER_BLUE if dark else ACCENT, black=BLACK, primary_ring=INK if dark else BLACK,
        title=round(size * 1.25), caption=max(1, round(size * 0.9)),
        brand=round(size * 1.15), section=round(size * 1.1),
    ))


_STYLE = Template("""
QMainWindow, QDialog { background: $window; }
QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; border: none; }
#sidebar { background: $stripe; border-right: 1px solid $line; }
QFrame#toolbar { background: $window; border-bottom: 1px solid $line; }
QFrame#footer { background: $window; border-top: 1px solid $line; }
QFrame#inspector { background: $stripe; border: none; }
QFrame#section { border: none; border-top: 1px solid $line; }
QToolButton#sectionHeader, QToolButton#tool {
    background: transparent; color: $text; border: 2px solid transparent;
    padding: 1px 4px; min-height: 18px;
}
QToolButton#tool { qproperty-toolButtonStyle: ToolButtonTextBesideIcon; }
QToolButton#sectionHeader { font-weight: 600; text-align: left; }
QToolButton#tool:enabled:hover, QToolButton#sectionHeader:enabled:hover { background: $hover; }
QToolButton#tool:enabled:pressed, QToolButton#sectionHeader:enabled:pressed { background: $selected; }
QToolButton#tool:enabled:focus, QToolButton#sectionHeader:enabled:focus { border-color: $text; }
QToolButton#tool:enabled:checked { background: $selected; border-bottom-color: $selection_edge; }
QToolButton#tool:disabled, QToolButton#sectionHeader:disabled { color: $disabled; }
#pageHeader { border: none; }
QFrame#card { background: $surface; border: none; border-radius: 4px; }
#emptyState { background: transparent; border: none; }
#brand { font-size: ${brand}pt; font-weight: 700; padding: 3px; }
QLabel#pageTitle { font-size: ${title}pt; font-weight: 700; }
QLabel#sectionTitle { font-size: ${section}pt; font-weight: 600; }
QLabel#caption { font-size: ${caption}pt; color: $muted; }
QLabel#value { color: $text; font-weight: 600; }
#eyebrow { color: $focus; font-weight: 600; }
QLabel#muted, QStatusBar { color: $muted; }
#status { color: $text; padding: 2px 4px; }
#banner { background: $surface; border-left: 3px solid $selection_edge; padding: 4px 8px; }
QToolTip { background: $surface; color: $text; border: 1px solid $border; padding: 5px 8px; }

QPushButton {
    background: $raised; border: 1px solid transparent; border-bottom-color: $border;
    border-radius: 4px; padding: 2px 8px; min-height: 18px;
}
QPushButton[nav="true"] { text-align: left; background: transparent; border-color: transparent; }
QPushButton:enabled:hover, QPushButton[nav="true"]:enabled:hover { background: $hover; border-color: $border; }
QPushButton:enabled:checked, QPushButton[nav="true"]:enabled:checked {
    background: $selected; border-bottom-color: $selection_edge; color: $text;
}
QPushButton[primary="true"]:enabled { background: $accent; color: $ink; border-color: $accent; font-weight: 600; }
QPushButton[primary="true"]:enabled:hover { background: $primary_hover; color: $black; }
QPushButton[danger="true"]:enabled { color: $danger; border-bottom-color: $danger; }
QPushButton:enabled:pressed, QPushButton[nav="true"]:enabled:pressed { background: $selected; }
QPushButton[primary="true"]:enabled:pressed { background: $primary_pressed; color: $ink; }
QPushButton:disabled, QPushButton[nav="true"]:disabled { background: $stripe; color: $disabled; border-color: transparent; }
QPushButton:enabled:default { border-color: $focus; }
QPushButton:enabled:focus, QPushButton[nav="true"]:enabled:focus,
QPushButton[danger="true"]:enabled:focus { border: 2px solid $text; padding: 1px 7px; }
QPushButton[primary="true"]:enabled:focus { border: 2px solid $primary_ring; padding: 1px 7px; }

QCheckBox, QRadioButton { spacing: 8px; border: 1px solid transparent; border-radius: 4px; padding: 3px; }
QCheckBox:enabled:focus, QRadioButton:enabled:focus { border: 2px solid $focus; padding: 2px; }
QCheckBox:disabled, QRadioButton:disabled { color: $disabled; }
QCheckBox::indicator { width: 18px; height: 18px; }
QCheckBox::indicator:unchecked {
    width: 14px; height: 14px; background: $field; border: 2px solid $muted; border-radius: 4px;
}
QCheckBox::indicator:unchecked:enabled:hover { background: $selected; border-color: $selection_edge; }
QCheckBox:enabled:pressed { background: $selected; }
QCheckBox::indicator:unchecked:enabled:pressed { background: $field; border-color: $focus; }
QCheckBox::indicator:unchecked:disabled { background: $window; border-color: $border; }
QLineEdit, QComboBox, QAbstractSpinBox, QPlainTextEdit, QTextEdit {
    background: $field; border: 1px solid $outline; border-radius: 4px; padding: 3px 5px; min-height: 16px;
    selection-background-color: $accent; selection-color: $ink;
}
QAbstractSpinBox QLineEdit, QComboBox QLineEdit { background: transparent; border: none; padding: 0; min-height: 0; }
QLineEdit:enabled:hover, QComboBox:enabled:hover, QAbstractSpinBox:enabled:hover,
QPlainTextEdit:enabled:hover, QTextEdit:enabled:hover { border-color: $muted; }
QLineEdit:enabled:focus, QComboBox:enabled:focus, QAbstractSpinBox:enabled:focus,
QPlainTextEdit:enabled:focus, QTextEdit:enabled:focus { border: 2px solid $focus; padding: 2px 4px; }
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button, QComboBox::drop-down {
    width: 27px; border: none; border-left: 1px solid $line;
}
QComboBox::drop-down { width: 29px; }
QComboBox::drop-down:enabled:hover, QAbstractSpinBox::up-button:enabled:hover,
QAbstractSpinBox::down-button:enabled:hover { background: $selected; }
QComboBox::down-arrow, QAbstractSpinBox::down-arrow {
    width: 10px; height: 5px;
    background: qconicalgradient(cx:0.5, cy:1, angle:0, stop:0.175 transparent,
        stop:0.176 $muted, stop:0.324 $muted, stop:0.325 transparent);
}
QAbstractSpinBox::up-arrow {
    width: 10px; height: 5px;
    background: qconicalgradient(cx:0.5, cy:0, angle:180, stop:0.175 transparent,
        stop:0.176 $muted, stop:0.324 $muted, stop:0.325 transparent);
}
QLineEdit:disabled, QComboBox:disabled, QAbstractSpinBox:disabled, QPlainTextEdit:disabled, QTextEdit:disabled {
    background: $window; border-color: $line; color: $disabled;
}

QPlainTextEdit#viewer {
    qproperty-readOnly: true; background: $window; border: none; border-radius: 0; padding: 4px;
}
QPlainTextEdit#viewer:focus { border-left: 2px solid $focus; padding-left: 2px; }

InventoryView QAbstractButton { selection-background-color: $selected; selection-color: $text; }
QTableView, QListView, QTreeView, QComboBox QAbstractItemView {
    background: $window; alternate-background-color: $stripe; gridline-color: $line;
    border: 1px solid $line; border-radius: 4px;
    selection-background-color: $selected; selection-color: $text;
}
QListView:focus, QTreeView:focus { border-color: $focus; }
QTableView {
    qproperty-showGrid: false; qproperty-alternatingRowColors: true;
    border: none; border-radius: 0; gridline-color: transparent;
}
QTableView::item { padding: 0 8px; }
QTableView::item:focus { border: 1px solid $focus; padding: 0 7px; }
QTableView::item:enabled:hover:!selected { background: $hover; }
QListView::item, QTreeView::item { padding: 5px 8px; }
QListView::item:enabled:hover:!selected, QTreeView::item:enabled:hover:!selected { background: $hover; }
QComboBox QAbstractItemView::item { border-radius: 4px; }
QComboBox QAbstractItemView { padding: 4px; border-color: $border; }
QHeaderView::section, QTableCornerButton::section {
    background: $surface; color: $text; border: none; border-bottom: 1px solid $line; padding: 4px 8px; font-weight: 600;
}
QHeaderView::section:hover { background: $hover; }
QSplitter::handle:hover { background: $focus; }

QTabWidget::pane { background: $window; border: none; }
QTabBar::tab, QMenuBar::item {
    background: transparent; color: $muted; padding: 3px 8px; border: 2px solid transparent;
}
QTabBar::tab:enabled:hover, QMenuBar::item:enabled:selected { background: $hover; color: $text; }
QTabBar::tab:enabled:selected, QMenuBar::item:enabled:selected {
    color: $text; border-bottom-color: $selection_edge;
}
QTabBar::tab:enabled:selected:focus { border-color: $text; border-bottom-color: $selection_edge; }
QTabBar::tab:disabled, QMenu::item:disabled { color: $disabled; }
QMenu {
    background: $surface; border: 1px solid $border; padding: 4px;
    selection-background-color: $focus; selection-color: $on_focus;
}
QMenu::item { padding: 4px 22px; border-radius: 2px; }
QMenu::item:selected:enabled { background: $focus; color: $on_focus; }
QMenu::separator { height: 1px; background: $line; margin: 4px 8px; }

QScrollBar { background: transparent; border: none; margin: 0; }
QScrollBar:vertical { width: 12px; }
QScrollBar:horizontal { height: 12px; }
QScrollBar::handle { background: $handle; margin: 2px; border-radius: 4px; }
QScrollBar::handle:vertical { min-height: 28px; }
QScrollBar::handle:horizontal { min-width: 28px; }
QScrollBar::handle:enabled:hover { background: $muted; }
QScrollBar::handle:enabled:pressed { background: $focus; }
QScrollBar::handle:disabled { background: $border; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; background: transparent; }
QScrollBar::add-page, QScrollBar::sub-page, QAbstractScrollArea::corner { background: transparent; }
""")
