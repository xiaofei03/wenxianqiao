"""Warm graphite/amber Qt theme; semantic colors and bounded motion."""
import math
import os
from string import Template
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QStyledItemDelegate, QStyle

def oklch(lightness, chroma, hue):
    """Convert design tokens to sRGB hex: Qt stylesheets cannot parse OKLCH."""
    a, b = chroma * math.cos(math.radians(hue)), chroma * math.sin(math.radians(hue))
    l = (lightness + .3963377774*a + .2158037573*b)**3
    m = (lightness - .1055613458*a - .0638541728*b)**3
    s = (lightness - .0894841775*a - 1.291485548*b)**3
    linear = (4.0767416621*l-3.3077115913*m+.2309699292*s,
              -1.2684380046*l+2.6097574011*m-.3413193965*s,
              -.0041960863*l-.7034186147*m+1.707614701*s)
    def channel(value):
        value = 12.92*value if value <= .0031308 else 1.055*value**(1/2.4)-.055
        return round(max(0, min(1, value))*255)
    return '#' + ''.join(f'{channel(value):02x}' for value in linear)


# Both platforms read the same semantic light/dark palette.
import sys
from pathlib import Path
if not getattr(sys,'frozen',False):
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
from product_contract import CONTRACT, COLORS as LIGHT_COLORS, TOKENS
COLORS = dict(LIGHT_COLORS)
PALETTE = {name: (COLORS[name+'_ink'], COLORS[name+'_surface'])
           for name in ('neutral','active','success','warning','error')}


def tone(value):
    if value in ('uploaded','complete','completed','accepted','ready','已就绪'):
        return 'success'
    if value in ('running','lookup','processing','importing','queued','signing_in'):
        return 'active'
    if value in ('needs_review','review','lookup_failed','download_failed','后台已断开'):
        return 'error'
    if value in ('waiting','no_verified_pdf','posting_uncertain','submitted_unconfirmed','run_deadline','stopping',
                 'detail_page_deferred','detail_schema_review','slow_lookup_pending','upload_quarantined') or str(value).startswith('license_'):
        return 'warning'
    return 'neutral'


def system_motion():
    if os.name != 'nt':
        return True
    import ctypes
    enabled = ctypes.c_int()
    # SPI_GETCLIENTAREAANIMATION: respect Windows accessibility animation setting.
    if not ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0):
        return False
    return bool(enabled.value)


class StatusDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        raw = index.data(Qt.UserRole) or ''
        ink, surface = PALETTE[tone(raw)]
        painter.save()
        if option.state & QStyle.State_Selected:
            painter.fillRect(option.rect, QColor(COLORS['selection']))
        box = option.rect.adjusted(8, 9, -8, -9)
        text = str(index.data() or '')
        box.setWidth(min(box.width(), option.fontMetrics.horizontalAdvance(text) + 22))
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(surface))
        painter.drawRoundedRect(box, 6, 6)
        painter.setPen(QColor(ink))
        painter.drawText(box.adjusted(10,0,-8,0), Qt.AlignVCenter | Qt.AlignLeft,
                         option.fontMetrics.elidedText(text, Qt.ElideRight, box.width()-18))
        painter.restore()


STYLE = '''
QWidget { font-family: "Microsoft YaHei UI", "PingFang SC", sans-serif; font-size: 13px; color: $ink; }
QMainWindow, QStackedWidget, QScrollArea, QWidget#page { background: $canvas; }
QDialog { background: $canvas; }
QFrame#taskCard { border: 0; border-bottom: 1px solid $divider; background: transparent; }
QLabel#taskTitle { font-weight: 600; }
QLabel#statValue { font-size: 22px; font-weight: 600; }
QLabel#dialogTitle { font-size: 18px; font-weight: 600; }
QLineEdit#taskDOI { border: 0; background: transparent; color: $muted; padding: 0; min-height: 18px; font-family: Consolas, Menlo, monospace; }
QLineEdit#taskDOI:focus { border: 1px solid $focus; }
QPushButton#taskLink { border: 0; background: transparent; color: $active_ink; padding: 4px 0; }
QPushButton#taskLink:hover { text-decoration: underline; }
QPushButton#taskLink:focus { border: 1px solid $focus; }
QPushButton#taskAction { color: $active_ink; background: $active_surface; padding: 4px 8px; }
QPushButton#taskAction:disabled, QPushButton#taskLink:disabled { color: $disabled_ink; background: $disabled_surface; border-color: $divider; }
QPushButton#segment { color: $active_ink; background: $subtle; border-color: $divider; min-height: 30px; padding: 0 8px; }
QPushButton#segment:checked { color: $accent_ink; background: $accent; border-color: $divider; font-weight: 600; }
QWidget#sidePanel, QScrollArea#sideScroll { background: $side; }
QWidget#sidePanel QPushButton { padding: 5px 10px; min-height: 20px; }
QWidget#sidePanel QPushButton:focus { padding: 4px 9px; }
QWidget#sidePanel QPushButton#nav { padding: 7px 12px; }
QWidget#sidePanel QPushButton#nav:focus { padding: 6px 11px; }
QWidget#sidePanel QLineEdit, QWidget#sidePanel QSpinBox { padding: 5px 7px; min-height: 18px; }
QWidget#sidePanel QSpinBox#runNumber { padding: 1px; min-height: 18px; }
QWidget#sidePanel QPushButton#numberStep { min-width: 26px; max-width: 26px; min-height: 28px; max-height: 28px; padding: 0; color: $ink; background: $surface; border: 1px solid $border; border-radius: 5px; font-size: 18px; font-weight: 600; }
QWidget#sidePanel QPushButton#numberStep:hover { background: $active_surface; border-color: $focus; }
QWidget#sidePanel QPushButton#numberStep:focus { min-width: 24px; max-width: 24px; min-height: 26px; max-height: 26px; padding: 0; border: 2px solid $focus; }
QWidget#sidePanel QPushButton#numberStep:disabled { color: $disabled_ink; background: $disabled_surface; border-color: $divider; }
QLabel#heading { font-size: 26px; font-weight: 700; color: $ink; }
QLabel#brand { font-size: 22px; font-weight: 700; color: $side_ink; }
QLabel#section { color: $side_ink; font-weight: 600; padding-top: 2px; }
QLabel#sideLabel, QCheckBox#sideCheck { color: $side_ink; }
QLabel#sideMuted, QCheckBox#sideCheck:disabled { color: $side_muted; }
QLabel#muted { color: $muted; }
QLabel#workbenchStatus { font-size: 17px; font-weight: 600; padding: 0; border: 0; background: transparent; color: $ink; }
QLabel#empty { color: $muted; padding: 36px 22px; background: $subtle; border-radius: 6px; }
QLabel#summary { color: $active_ink; padding: 10px 14px; background: $active_surface; border-radius: 6px; }
QPushButton { min-height: 20px; padding: 8px 13px; border: 1px solid $border; border-radius: 6px; background: $surface; font-weight: 500; }
QPushButton:hover { background: $active_surface; border-color: $focus; }
QPushButton:pressed { background: $selection; }
QPushButton:focus { border: 2px solid $focus; padding: 7px 12px; }
QPushButton#primary { background: $accent; color: $accent_ink; border-color: $accent; font-weight: 600; }
QPushButton#primary:hover { background: $accent_hover; }
QPushButton#primary:pressed { background: $accent_pressed; }
QPushButton#primary:focus { border: 2px solid $ink; }
QPushButton#sideButton { background: $side_raised; border-color: $side_border; color: $side_ink; }
QPushButton#sideButton:hover { background: $side_hover; border-color: $accent; }
QPushButton#sideButton:pressed { background: $side; }
QPushButton#sideButton:focus { border: 2px solid $focus; }
QPushButton#sideButton:disabled { background: $side; color: $side_muted; border-color: $side_border; }
QPushButton#stop { color: $error_ink; background: $error_surface; border-color: $error_ink; }
QPushButton#stop:hover { border: 2px solid $error_ink; padding: 7px 12px; }
QPushButton#nav { text-align: left; padding: 11px 14px; background: transparent; border: 1px solid transparent; color: $side_ink; }
QPushButton#nav:hover { background: $side_hover; }
QPushButton#nav:checked { background: $side_selection; color: $side_selected_ink; font-weight: 600; }
QPushButton#nav:checked:hover { background: $side_hover; }
QPushButton#nav:focus { border: 2px solid $focus; }
QPushButton#nav:checked:focus { border: 2px solid $ink; }
QPushButton:disabled, QPushButton#primary:disabled, QPushButton#stop:disabled, QPushButton#segment:disabled { color: $disabled_ink; background: $disabled_surface; border-color: $divider; }
QLineEdit, QSpinBox, QComboBox { min-height: 21px; padding: 7px; border: 1px solid $border; border-radius: 5px; background: $surface; placeholder-text-color: $muted; }
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus { border: 2px solid $focus; }
QPlainTextEdit { padding: 9px; border: 1px solid $border; border-radius: 6px; background: $surface; placeholder-text-color: $muted; }
QPlainTextEdit#log { background: $subtle; color: $muted; font-family: Consolas, Menlo, monospace; font-size: 12px; }
QTableView { border: 1px solid $divider; border-radius: 6px; background: $surface; alternate-background-color: $subtle; gridline-color: $divider; selection-background-color: $selection; selection-color: $ink; }
QHeaderView::section { padding: 11px 8px; background: $neutral_surface; color: $neutral_ink; border: 0; font-weight: 600; }
QSplitter::handle { background: $divider; }
QScrollBar:vertical { background: $subtle; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: $muted; min-height: 32px; border-radius: 3px; }
QScrollBar:horizontal { background: $subtle; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: $muted; min-width: 32px; border-radius: 3px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }
QScrollArea#sideScroll QScrollBar { background: $side; }
QScrollArea#sideScroll QScrollBar::handle { background: $side_muted; }
QCheckBox { spacing: 8px; }
QStatusBar { background: $subtle; color: $muted; padding: 3px 8px; }
QToolBar { background: $side; border: 0; spacing: 8px; }
QToolButton { color: $side_ink; padding: 8px 12px; }
QToolButton:hover { background: $side_hover; }
QToolButton:focus { border: 2px solid $focus; }
QToolTip { color: $ink; background: $surface; border: 1px solid $border; padding: 6px; }
'''
STYLE_TEMPLATE = Template(STYLE)
STYLE = STYLE_TEMPLATE.substitute(COLORS)


def theme_colors(mode='light', system_dark=False):
    dark = mode == 'dark' or (mode == 'system' and system_dark)
    return dict(LIGHT_COLORS, **(CONTRACT['dark_colors'] if dark else {}))


def apply_theme(app, mode='light'):
    from PySide6.QtGui import QPalette
    system_dark = app.styleHints().colorScheme() == Qt.ColorScheme.Dark
    COLORS.clear()
    COLORS.update(theme_colors(mode,system_dark))
    PALETTE.update({name:(COLORS[name+'_ink'],COLORS[name+'_surface']) for name in PALETTE})
    if app.style().objectName().lower() != 'fusion':
        app.setStyle('Fusion')
    app.setStyleSheet(STYLE_TEMPLATE.substitute(COLORS))
    palette = QPalette()
    for role,key in ((QPalette.Window,'canvas'),(QPalette.WindowText,'ink'),
                     (QPalette.Base,'surface'),(QPalette.Text,'ink'),
                     (QPalette.Button,'surface'),(QPalette.ButtonText,'ink')):
        palette.setColor(role,QColor(COLORS[key]))
    palette.setColor(QPalette.PlaceholderText, QColor(COLORS['muted']))
    palette.setColor(QPalette.Highlight, QColor(COLORS['accent']))
    palette.setColor(QPalette.HighlightedText, QColor(COLORS['accent_ink']))
    app.setPalette(palette)
