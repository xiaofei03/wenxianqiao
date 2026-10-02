"""Bounded, keyed task cards; presentation only, no network or persistence."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QWidget, QScrollArea, QVBoxLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QSizePolicy, QFrame)
from app_presentation import library_task_label, reason_label


def plain_label(text='', muted=False):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setMinimumWidth(0)
    label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    if muted:
        label.setObjectName('muted')
    return label


class TaskCard(QFrame):
    action = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('taskCard')
        self.record = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 12)
        layout.setSpacing(6)
        header = QHBoxLayout()
        header.setSpacing(16)
        self.title = plain_label()
        self.title.setObjectName('taskTitle')
        self.state = plain_label()
        self.state.setAlignment(Qt.AlignRight | Qt.AlignTop)
        self.state.setMaximumWidth(230)
        header.addWidget(self.title, 3)
        header.addWidget(self.state, 1)
        layout.addLayout(header)
        self.doi = QLineEdit()
        self.doi.setReadOnly(True)
        self.doi.setObjectName('taskDOI')
        self.doi.setAccessibleName('论文 DOI')
        layout.addWidget(self.doi)
        self.notes = plain_label(muted=True)
        self.notes.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        layout.addWidget(self.notes)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        self.buttons = {}
        for key, text in [('item', '查看 Zotero 条目'), ('request', '查看求助'),
                          ('library_retry', '重新核对'), ('library_cancel', '停止跟踪')]:
            if key == 'library_retry':
                actions.addStretch()
            button = QPushButton(text)
            button.setObjectName('taskAction' if key.startswith('library_') else 'taskLink')
            button.clicked.connect(lambda checked=False, k=key: self.action.emit(k, str(self.record.get('id', ''))))
            self.buttons[key] = button
            actions.addWidget(button)
        layout.addLayout(actions)

    def update_record(self, record):
        if record == self.record:
            return
        self.record = dict(record)
        title = str(record.get('title') or record.get('doi') or '')
        self.title.setText(title)
        self.title.setToolTip(title)
        self.state.setText(record.get('display_state') or library_task_label(record))
        self.doi.setText(str(record.get('doi') or ''))
        notes = []
        acceptance = record.get('acceptance')
        if acceptance:
            notes.append({'confirmed': '已导入，网站已确认', 'pending': '已导入，等待网站确认'}
                         .get(acceptance, '已导入，网站确认需核对'))
        for field in ('acceptance_reason', 'reason', 'metadata_reason'):
            if record.get(field):
                notes.append(('资料补全：' if field == 'metadata_reason' else '') + reason_label(record[field]))
        self.notes.setText('\n'.join(notes))
        self.notes.setVisible(bool(notes))
        import re
        self.buttons['item'].setVisible(bool(re.fullmatch(r'[A-Z0-9]{8}', str(record.get('item_key', '')))))
        self.buttons['request'].setVisible(bool(re.fullmatch(r'[A-Za-z0-9]{1,40}', str(record.get('request_id', '')))))
        self.buttons['library_retry'].setVisible(record.get('state') in ('review', 'cancelled', 'closed'))
        self.buttons['library_cancel'].setVisible(record.get('state') not in ('complete', 'cancelled', 'closed', 'review')
            or record.get('tracking_acceptance') is True or acceptance == 'pending')


class TaskCards(QScrollArea):
    action = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMinimumHeight(100)
        self.content = QWidget()
        self.content.setObjectName('page')
        self.column = QVBoxLayout(self.content)
        self.column.setContentsMargins(0, 0, 4, 0)
        self.column.setSpacing(0)
        self.empty = plain_label('任务会保留进度；登录后继续跟踪全文与采纳。', muted=True)
        self.column.addWidget(self.empty)
        self.column.addStretch()
        self.setWidget(self.content)
        self.cards = {}
        self.last_rows = None
        self.filtered = False
        self.last_filter = None

    def replace(self, rows):
        rows = rows[:100]
        if rows == self.last_rows and self.filtered == self.last_filter:
            return
        self.last_filter = self.filtered
        self.last_rows = [dict(r) for r in rows]
        self.setUpdatesEnabled(False)
        try:
            keys = [str(r.get('id') or f'row-{i}') for i, r in enumerate(rows)]
            for key in set(self.cards) - set(keys):
                card = self.cards.pop(key)
                self.column.removeWidget(card)
                card.hide()
                card.deleteLater()
            for index, (key, record) in enumerate(zip(keys, rows)):
                if key not in self.cards:
                    card = self.cards[key] = TaskCard()
                    card.action.connect(self.action)
                card = self.cards[key]
                if self.column.indexOf(card) != index + 1:
                    self.column.insertWidget(index + 1, card)
                card.update_record(record)
            self.empty.setText('此状态暂无任务；可切换为全部查看。' if self.filtered else
                               '任务会保留进度；登录后继续跟踪全文与采纳。')
            self.empty.setVisible(not rows)
        finally:
            self.setUpdatesEnabled(True)


class TitleCards(QScrollArea):
    add_doi = Signal(str)

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFixedHeight(140)
        self.body = QWidget()
        self.column = QVBoxLayout(self.body)
        self.column.setContentsMargins(8, 8, 8, 8)
        self.setWidget(self.body)
        self.entries = []

    def replace(self, rows, dois):
        while self.column.count():
            item = self.column.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.entries = []
        for paper in rows[:15]:
            entry = QWidget()
            horizontal = QHBoxLayout(entry)
            horizontal.setContentsMargins(0, 4, 0, 8)
            text = QVBoxLayout()
            title = plain_label(str(paper.get('title', '')))
            title.setObjectName('taskTitle')
            text.addWidget(title)
            text.addWidget(plain_label(' · '.join(str(paper.get(k) or '') for k in
                ('authors', 'year', 'journal', 'kind', 'source') if paper.get(k)), muted=True))
            text.addWidget(plain_label(str(paper.get('doi', '')), muted=True))
            horizontal.addLayout(text, 1)
            doi = str(paper.get('doi', '')).lower()
            add = QPushButton('已添加' if doi in dois else '添加 DOI')
            add.setEnabled(bool(doi) and doi not in dois and len(dois) < 30)
            add.clicked.connect(lambda checked=False, value=doi: self.add_doi.emit(value))
            horizontal.addWidget(add, 0, Qt.AlignTop)
            self.column.addWidget(entry)
            self.entries.append((doi, add))
        self.column.addStretch()
