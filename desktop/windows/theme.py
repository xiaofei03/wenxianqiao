"""Native Qt theme: existing violet brand, semantic status colors, bounded motion."""
import os
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QStyledItemDelegate, QStyle

PALETTE = {
    'neutral': ('#514b62', '#eeecf3'),
    'active': ('#4b369b', '#eee8ff'),
    'success': ('#14664e', '#e1f3eb'),
    'warning': ('#875000', '#fff0d7'),
    'error': ('#a52f4a', '#fde8ee'),
}


def tone(value):
    if value in ('uploaded','complete','completed','accepted','ready','已就绪'):
        return 'success'
    if value in ('running','lookup','processing','importing','queued','signing_in'):
        return 'active'
    if value in ('needs_review','review','lookup_failed','download_failed','后台已断开'):
        return 'error'
    if value in ('waiting','no_verified_pdf','posting_uncertain','submitted_unconfirmed','run_deadline','stopping'):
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
            painter.fillRect(option.rect, QColor('#eee8ff'))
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
QWidget { font-family: "Microsoft YaHei UI", "PingFang SC", sans-serif; font-size: 13px; color: #262233; }
QMainWindow, QStackedWidget, QScrollArea, QWidget#page { background: #faf9fc; }
QWidget#sidePanel { background: #eeebf7; }
QLabel#heading { font-size: 26px; font-weight: 700; color: #30214e; }
QLabel#brand { font-size: 22px; font-weight: 700; color: #422675; }
QLabel#section { color: #594977; font-weight: 600; padding-top: 8px; }
QLabel#muted { color: #645e74; }
QLabel#statusBadge { border-radius: 6px; padding: 7px 12px; background: #eee8ff; color: #4b369b; }
QLabel#empty { color: #645e74; padding: 36px 22px; background: #f2eff8; border-radius: 10px; }
QLabel#summary { color: #594977; padding: 10px 14px; background: #eee8ff; border-radius: 8px; }
QPushButton { min-height: 20px; padding: 8px 13px; border: 1px solid #beb6ce; border-radius: 8px; background: #ffffff; font-weight: 500; }
QPushButton:hover { background: #eee8ff; border-color: #8061c5; }
QPushButton:pressed { background: #ded3f6; }
QPushButton:focus { border: 2px solid #6447b3; padding: 7px 12px; }
QPushButton#primary { background: #6447b3; color: #ffffff; border-color: #6447b3; font-weight: 600; }
QPushButton#primary:hover { background: #513596; }
QPushButton#primary:pressed { background: #43287f; }
QPushButton#stop { color: #a52f4a; background: #fff4f6; border-color: #d68a9b; }
QPushButton#nav { text-align: left; padding: 11px 14px; background: transparent; border: 1px solid transparent; }
QPushButton#nav:hover { background: #e5dff2; }
QPushButton#nav:checked { background: #6447b3; color: #ffffff; font-weight: 600; }
QPushButton#nav:focus { border: 2px solid #422675; }
QPushButton:disabled, QPushButton#primary:disabled, QPushButton#stop:disabled { color: #6f697c; background: #e7e3ed; border-color: #d5d0df; }
QLineEdit, QSpinBox, QComboBox { min-height: 21px; padding: 7px; border: 1px solid #aaa1bb; border-radius: 7px; background: #ffffff; }
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus { border: 2px solid #6447b3; }
QPlainTextEdit { padding: 9px; border: 1px solid #aaa1bb; border-radius: 8px; background: #ffffff; }
QPlainTextEdit#log { background: #f1eff6; color: #453c5a; font-family: Consolas, Menlo, monospace; font-size: 12px; }
QTableView { border: 1px solid #e1dce9; border-radius: 8px; background: #ffffff; alternate-background-color: #f8f6fc; gridline-color: #ece8f2; selection-background-color: #eee8ff; selection-color: #30214e; }
QHeaderView::section { padding: 11px 8px; background: #eae4f5; color: #4e3d6c; border: 0; font-weight: 600; }
QSplitter::handle { background: #e0dbe9; }
QCheckBox { spacing: 8px; }
QStatusBar { background: #eae4f5; color: #4e3d6c; padding: 3px 8px; }
QToolTip { color: #262233; background: #ffffff; border: 1px solid #aaa1bb; padding: 6px; }
'''


def apply_theme(app):
    from PySide6.QtGui import QPalette
    app.setStyle('Fusion')
    app.setStyleSheet(STYLE)
    palette = app.palette()
    palette.setColor(QPalette.PlaceholderText, QColor('#6a6179'))
    palette.setColor(QPalette.Highlight, QColor('#6447b3'))
    palette.setColor(QPalette.HighlightedText, QColor('#ffffff'))
    app.setPalette(palette)
