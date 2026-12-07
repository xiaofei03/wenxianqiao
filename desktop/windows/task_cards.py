"""Bounded, keyed task cards; presentation only, no network or persistence."""
from PySide6.QtCore import Qt, Signal, QSize, QRectF
from PySide6.QtGui import QPainter, QTextLayout, QTextOption
from PySide6.QtWidgets import (QWidget, QScrollArea, QVBoxLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QSizePolicy, QFrame, QApplication)
from app_presentation import library_task_label, reason_label
from product_contract import RELEASE, LABELS, CONTRACT


COLUMNS = CONTRACT['layout']['task_columns']


def task_checking(record):
    return record.get('check_status') in ('queued','checking') or record.get('pending_action') == 'checking'


def task_check_label(record):
    return '等待核对' if record.get('check_status') == 'queued' else '正在核对'


def task_requires_user_action(record):
    """Use the engine decision; older snapshots fall back to concrete blockers."""
    explicit=record.get('requires_user_action')
    if type(explicit) is bool:
        return explicit
    if record.get('check_status') in ('queued','checking','waiting') or record.get('pending_action') == 'checking':
        return False
    reason=record.get('pending_action') or record.get('acceptance_reason') or record.get('reason','')
    return str(reason).startswith('zotero_') or reason in {
        'browser_verification_required','verification_required','request_browser_download_required',
        'request_identity_mismatch','request_duplicate_review','request_external_cost_unknown',
        'request_acceptance_file_changed','request_budget_exceeded','request_insufficient_points',
        'invalid_download_directory','download_filesystem_error','confirm_request','request_settings_required'}


def task_human_failure_counts(rows):
    counts={}
    for record in rows:
        if not task_requires_user_action(record):
            continue
        reason=record.get('pending_action') or record.get('acceptance_reason') or record.get('reason')
        if reason:
            counts[reason]=counts.get(reason,0)+1
    return counts


class TaskTitle(QLabel):
    """Two visible lines, with the original title kept for access and tooltips."""
    def __init__(self):
        super().__init__()
        self.setTextFormat(Qt.PlainText)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

    def sizeHint(self):
        return QSize(200, self.fontMetrics().lineSpacing() * COLUMNS['title_line_limit'])

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setPen(self.palette().windowText().color())
        text_layout = QTextLayout(self.text(), self.font())
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        text_layout.setTextOption(option)
        text_layout.beginLayout()
        lines = []
        for _ in range(COLUMNS['title_line_limit']):
            line = text_layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(self.width())
            lines.append(line)
        text_layout.endLayout()
        line_height = self.fontMetrics().lineSpacing()
        top = max(0, (self.height() - line_height * len(lines)) / 2)
        for index, line in enumerate(lines):
            text = self.text()[line.textStart():line.textStart()+line.textLength()].rstrip()
            if index == len(lines)-1:
                text = self.fontMetrics().elidedText(self.text()[line.textStart():], Qt.ElideRight, self.width())
            painter.drawText(QRectF(0, top + index*line_height, self.width(), line_height),
                             Qt.AlignLeft | Qt.AlignVCenter, text)


def task_columns_row(title, state, action, details, parent=None):
    row = QWidget(parent)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(COLUMNS['gap'])
    layout.addWidget(title, 1)
    for widget, key in ((state,'status_width'), (action,'action_width'), (details,'details_width')):
        widget.setFixedWidth(COLUMNS[key])
        widget.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        layout.addWidget(widget, 0, Qt.AlignVCenter)
    return row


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

    def __init__(self, parent=None, mode='request'):
        super().__init__(parent)
        self.setObjectName('taskCard')
        self.setMinimumHeight(COLUMNS['row_min_height'])
        self.record = None
        self.mode = mode
        self.primary_action = ''
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 12)
        layout.setSpacing(6)
        self.title = TaskTitle()
        self.title.setObjectName('taskTitle')
        self.state = plain_label()
        self.state.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.primary = QPushButton('立即核对')
        self.primary.setObjectName('taskAction')
        self.primary.clicked.connect(lambda:self.action.emit(self.primary_action,str(self.record.get('id',''))))
        self.details_toggle = QPushButton('查看详情')
        self.details_toggle.setObjectName('taskLink')
        self.details_toggle.setCheckable(True)
        self.details_toggle.toggled.connect(self.toggle_details)
        self.action_cell = QWidget()
        action_layout = QVBoxLayout(self.action_cell)
        action_layout.setContentsMargins(0, 0, 0, 0)
        action_layout.addWidget(self.primary)
        self.summary = task_columns_row(self.title, self.state, self.action_cell, self.details_toggle)
        self.summary.setMinimumHeight(max(0, COLUMNS['row_min_height']-24))
        layout.addWidget(self.summary)
        self.details = QWidget()
        details_layout = QVBoxLayout(self.details)
        details_layout.setContentsMargins(0,4,0,0)
        details_layout.setSpacing(6)
        self.doi = QLineEdit()
        self.doi.setReadOnly(True)
        self.doi.setObjectName('taskDOI')
        self.doi.setAccessibleName('论文 DOI')
        doi_row = QHBoxLayout()
        doi_row.addWidget(self.doi,1)
        self.copy_doi = QPushButton('复制 DOI')
        self.copy_doi.clicked.connect(lambda:QApplication.clipboard().setText(self.doi.text()))
        doi_row.addWidget(self.copy_doi)
        details_layout.addLayout(doi_row)
        self.notes = plain_label(muted=True)
        self.notes.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        details_layout.addWidget(self.notes)
        self.facts = plain_label(muted=True)
        self.facts.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        details_layout.addWidget(self.facts)
        self.buttons = {}
        for key, text in [('open_file', '查看已保存 PDF'), ('item', '查看 Zotero 条目'), ('request', '查看求助'),
                          ('help_reconcile', LABELS['upload_reconcile']),
                          ('library_cancel', '停止跟踪'),('library_archive','归档记录'),('library_restore','恢复记录')]:
            button = QPushButton(text)
            button.setObjectName('taskAction' if key.startswith('library_') else 'taskLink')
            button.clicked.connect(lambda checked=False, k=key: self.action.emit(k, str(self.record.get('id', ''))))
            self.buttons[key] = button
            button.setSizePolicy(QSizePolicy.Maximum,QSizePolicy.Fixed)
            details_layout.addWidget(button)
        layout.addWidget(self.details)
        self.details.hide()

    def toggle_details(self, expanded):
        self.details.setVisible(expanded)
        self.details_toggle.setText('收起详情' if expanded else '查看详情')

    @staticmethod
    def timestamp(value):
        if type(value) in (int,float) and value > 0:
            from datetime import datetime, timezone
            try:
                instant = datetime.fromtimestamp(value, tz=timezone.utc)
                return instant.astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')
            except (OSError, ValueError, OverflowError):
                return str(value)
        return str(value) if value else ''

    def update_record(self, record):
        if record == self.record:
            return
        self.record = dict(record)
        title = str(record.get('title') or record.get('doi') or '')
        self.title.setText(title)
        self.title.setToolTip(title)
        self.title.setAccessibleName(title)
        checking=self.mode == 'request' and task_checking(record)
        waiting=self.mode == 'request' and record.get('check_status') == 'waiting' and bool(record.get('pending_action'))
        self.state.setText(task_check_label(record) if checking else library_task_label(record) if waiting else record.get('display_state') or library_task_label(record))
        self.state.setToolTip(self.state.text())
        self.doi.setText(str(record.get('doi') or ''))
        notes = []
        if self.mode == 'request' and record.get('check_result_reason'):
            notes.append('核对结果：'+reason_label(record['check_result_reason']))
        acceptance = record.get('acceptance')
        if self.mode == 'help':
            if record.get('state') == 'uploaded':
                approval = {'pending':LABELS['help_review_pending'],'accepted':'已采纳','confirmed':'已采纳',
                            'rejected':'未采纳'}.get(acceptance,LABELS['help_review_unknown'])
                notes.append(LABELS['help_review_label']+'：'+approval)
        elif acceptance:
            notes.append({'confirmed': '已导入，网站已确认', 'pending': '已导入，等待网站确认'}
                         .get(acceptance, '已导入，网站确认需核对'))
        for field in (('reason','metadata_reason') if self.mode=='help' else ('acceptance_reason','reason','metadata_reason')):
            if record.get(field):
                notes.append(('资料补全：' if field == 'metadata_reason' else '') + reason_label(record[field]))
        error = record.get('last_error')
        if isinstance(error,dict) and error.get('reason'):
            text = '历史错误：' + reason_label(error['reason'])
            if error.get('at'):
                text += ' · ' + self.timestamp(error['at'])
            if error.get('version'):
                text += ' · 版本 ' + str(error['version'])
            notes.append(text)
        self.notes.setText('\n'.join(notes))
        self.notes.setVisible(bool(notes))
        facts = []
        for key,name in (('destination','保存位置'),('collection','Zotero 分类'),('path','PDF 文件'),
                         ('reserved','已预留积分'),('point_cap','单篇累计上限'),('batch_cap','原批次总上限')):
            if record.get(key) not in (None,''):
                facts.append(f'{name}：{record[key]}')
        for key,name in (('last_checked_at','最近核对'),('check_completed_at','核对完成'),('last_activity_at','最近有效活动'),
                         ('last_attempt_at','最近尝试'),('archived_at','归档时间')):
            if record.get(key):
                facts.append(f'{name}：{self.timestamp(record[key])}')
        if record.get('attempt_version'):
            facts.append('尝试版本：'+str(record['attempt_version']))
        facts.append(f"当前版本：{RELEASE['product_version']} · build {RELEASE['build']} · 引擎 {RELEASE['engine_version']}")
        self.facts.setText('\n'.join(facts))
        if self.mode == 'help':
            self.primary_action = 'help_reconcile' if record.get('state') in ('posting_uncertain','submitted_unconfirmed',
                'upload_quarantined','storage_response_uncertain','upload_uncertain') else 'request'
            self.primary.setText(LABELS['upload_reconcile'] if self.primary_action == 'help_reconcile' else '查看求助')
        else:
            self.primary_action = 'library_reconcile'
            self.primary.setText(str(record.get('action_label') or '立即核对'))
            if record.get('next_action') == 'open_request':
                self.primary_action = 'request'
            elif record.get('next_action') == 'open_file':
                self.primary_action = 'details'
            elif record.get('next_action') == 'connect_zotero':
                self.primary_action = 'connect_zotero'
            elif record.get('next_action') == 'choose_destination':
                self.primary_action = 'choose_destination'
            elif record.get('next_action') in ('details','none'):
                self.primary_action = 'details'
            elif record.get('next_action') == 'resume' or record.get('automation_paused'):
                self.primary_action = 'task_resume'
                self.primary.setText('继续自动跟进')
            if checking:
                self.primary_action = 'library_reconcile'
                self.primary.setText(task_check_label(record))
        # The disclosure is the sole action when the task only needs details.
        self.primary.setVisible(self.primary_action != 'details')
        import re
        self.buttons['open_file'].setVisible(self.mode=='request' and bool(record.get('path')))
        self.buttons['help_reconcile'].setVisible(self.mode=='help' and record.get('state')=='upload_inactive_unconfirmed')
        self.buttons['item'].setVisible(bool(re.fullmatch(r'[A-Z0-9]{8}', str(record.get('item_key', '')))))
        self.buttons['request'].setVisible(bool(re.fullmatch(r'[A-Za-z0-9]{1,40}', str(record.get('request_id', '')))))
        self.primary.setEnabled(not checking and (self.primary_action != 'request' or bool(re.fullmatch(r'[A-Za-z0-9]{1,40}',str(record.get('request_id',record.get('id','') if self.mode=='help' else ''))))))
        self.buttons['library_cancel'].setVisible(self.mode=='request' and (record.get('state') not in ('complete', 'cancelled', 'closed')
            or record.get('tracking_acceptance') is True or acceptance == 'pending'))
        self.buttons['library_archive'].setVisible(self.mode=='request' and bool(record.get('can_archive')) and not record.get('archived_at'))
        self.buttons['library_restore'].setVisible(self.mode=='request' and bool(record.get('archived_at')))


class TaskCards(QScrollArea):
    action = Signal(str, str)

    def __init__(self, mode='request'):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMinimumHeight(100)
        self.mode = mode
        self.content = QWidget()
        self.content.setObjectName('page')
        self.column = QVBoxLayout(self.content)
        self.column.setContentsMargins(0, 0, 4, 0)
        self.column.setSpacing(0)
        self.header_labels = [plain_label(COLUMNS[key], muted=True)
                              for key in ('title_label','status_label','action_label','details_label')]
        self.header = task_columns_row(*self.header_labels)
        self.header.setContentsMargins(0, 6, 0, 8)
        self.column.addWidget(self.header)
        self.header.hide()
        self.empty = plain_label('当前没有待办', muted=True)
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
                    card = self.cards[key] = TaskCard(mode=self.mode)
                    card.action.connect(self.action)
                card = self.cards[key]
                if self.column.indexOf(card) != index + 2:
                    self.column.insertWidget(index + 2, card)
                card.update_record(record)
            self.empty.setText('没有符合条件的记录' if self.filtered else '当前没有待办')
            self.empty.setVisible(not rows)
            self.header.setVisible(bool(rows))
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
