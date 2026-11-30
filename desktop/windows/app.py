"""Windows Qt desktop. QProcess owns the engine; no network/SQLite on UI thread."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import re
import sys
import time
import uuid

SOURCE = Path(__file__).resolve().parents[2]
if not getattr(sys, 'frozen', False):
    sys.path.insert(0, str(SOURCE / 'scripts'))
from platform_runtime import data_root, protect_path, lock_file, save_private_json, load_private_json, installer_guard
from worker_protocol import diagnostic_event
from PySide6.QtCore import Qt, QProcess, QProcessEnvironment, QTimer, QAbstractTableModel, QModelIndex, QSortFilterProxyModel, QUrl, QPropertyAnimation, QEasingCurve
from PySide6.QtGui import QIcon, QPixmap, QDesktopServices, QAction
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QFormLayout, QSplitter, QStackedWidget, QLabel, QLineEdit, QPushButton, QCheckBox,
    QSpinBox, QComboBox, QPlainTextEdit, QTableView, QHeaderView, QFileDialog, QMessageBox,
    QScrollArea, QGraphicsOpacityEffect, QDialog, QButtonGroup, QSizePolicy, QSystemTrayIcon, QMenu)
from theme import apply_theme, StatusDelegate, PALETTE, tone, system_motion
from brand_icon import render_brand_image
from presentation import STATE_LABELS, REASON_LABELS, state_label, reason_label, format_log
from task_cards import TaskCards, TitleCards, task_checking, task_requires_user_action, task_human_failure_counts
from celebration import UploadCelebrationGate, UploadConfetti

from product_contract import CONTRACT, RELEASE, DEFAULTS, LABELS, TOKENS
VERSION = RELEASE['product_version']
ENGINE_VERSION = RELEASE['engine_version']
FILTERS = [('current','当前待办'),('history','历史记录'),('all','全部'),('missing_pdf','缺少 PDF'),('processing','处理中'),('waiting','待全文'),
           ('acceptance','待采纳'),('complete','已完成'),('review','需处理'),('stopped','已停止'),('closed','已关闭')]
STATES = dict(FILTERS) | STATE_LABELS
REASONS = REASON_LABELS


def label(value):
    return STATES.get(value, state_label(value))


def button(text, slot):
    result = QPushButton(text)
    result.clicked.connect(slot)
    return result


def row(*widgets):
    box = QWidget()
    layout = QHBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(10)
    for widget in widgets:
        layout.addWidget(widget)
    return box


def spin(value, lower, upper):
    field = QSpinBox()
    field.setRange(lower, upper)
    field.setValue(value)
    return field


def number_adjuster(field, title):
    """Large explicit steps around the native editable, keyboard-aware field."""
    field.setButtonSymbols(QSpinBox.NoButtons)
    field.setObjectName('runNumber')
    field.setMinimumWidth(48)
    field.setFixedHeight(34)
    field.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
    controls=[]
    for symbol,description,step in [('−',LABELS['number_decrease'],field.stepDown),('+',LABELS['number_increase'],field.stepUp)]:
        control=button(symbol,step)
        control.setObjectName('numberStep')
        control.setFixedSize(28,int(TOKENS['control_height']))
        control.setAccessibleName(description+title)
        control.setToolTip(description+title)
        control.setAutoRepeat(True)
        controls.append(control)
    decrease,increase=controls
    container=row(decrease,field,increase)
    container.layout().setSpacing(2)
    container.layout().setStretch(1,1)
    def bounds():
        decrease.setEnabled(field.value()>field.minimum())
        increase.setEnabled(field.value()<field.maximum())
    field.valueChanged.connect(bounds)
    bounds()
    return container,decrease,increase


class Records(QAbstractTableModel):
    def __init__(self, fields):
        super().__init__()
        self.fields, self.rows = fields, []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(self.fields)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.TextAlignmentRole:
            return Qt.AlignLeft|Qt.AlignVCenter
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.fields[section][1]

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        record = self.rows[index.row()]
        if role == Qt.UserRole:
            return record.get(self.fields[index.column()][0], '')
        if role == Qt.ToolTipRole:
            lines = [str(record.get(k,'')) for k in ('title','doi') if record.get(k)]
            lines += [reason_label(record[k]) for k in ('reason','metadata_reason','acceptance_reason') if record.get(k)]
            state = record.get(self.fields[index.column()][0],'')
            if self.fields[index.column()][0] in ('state','category','acceptance'):
                lines += [label(state),'诊断代码：'+str(state)]
            return '\n'.join(lines)
        if role == Qt.DisplayRole:
            key = self.fields[index.column()][0]
            value = record.get(key, '')
            if key == 'category' and record.get('display_state'):
                return record['display_state']
            if key == 'state' and value == 'ready':
                return '待上传（PDF已核验）'
            return label(value) if key in ('state','category','acceptance') else str(value or '')

    def replace(self, rows):
        if self.rows == rows:
            return
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()


class SettingsDialog(QDialog):
    def reject(self):
        if self.parent().pending_provider_config is None:
            super().reject()

    def closeEvent(self, event):
        if self.parent().pending_provider_config is not None:
            event.ignore()
        else:
            super().closeEvent(event)


class Window(QMainWindow):
    def __init__(self, root, launch=True, isolated=None):
        super().__init__()
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        protect_path(self.root)
        self.instance_lock = (self.root/'windows-ui.lock').open('a')
        lock_file(self.instance_lock)
        self.install_mutex = installer_guard('Desktop')
        self.pending = []
        self.idle = False
        self.logged_in = False
        self.invitation_active = False
        self.configured = False
        self.closing = False
        self.finished = not launch
        self.isolated_mode = not launch if isolated is None else bool(isolated)
        self.followup_paused = False
        self.observation_pending = False
        self.auto_resume_enabled = True
        self.current_account = ''
        self.followup_overview = {}
        self.tray = None
        self.saw_idle = False
        self.engine_exit_code = None
        self.engine_error = None
        self.stderr_tail = ''
        self.buffer = b''
        self.restoring_session = False
        self.password_retry_used = False
        self.session_credentials = {}
        self.credentials = {}
        self.page_number = 0
        self.logs = [[], []]
        self.technical_logs = [[], []]
        self.log_details = []
        self.log_dirty = False
        self.rendered_logs = [None, None]
        self.title_request_id = ''
        self.title_searching = False
        self.pending_view = None
        self.provider_snapshot = None
        self.pending_provider_config = None
        self.prefs_path = self.root/'windows-preferences.json'
        self.vault_path = self.root/'windows-credentials.dpapi'
        try:
            self.prefs = load_private_json(self.prefs_path) if self.prefs_path.exists() else {}
            if os.name == 'nt' and self.vault_path.exists():
                self.credentials = load_private_json(self.vault_path, encrypted=True)
        except Exception:
            self.prefs = {}
            self.credentials = {}
            QTimer.singleShot(0, lambda:self.notice('本地配置未能读取，请重新填写；未清除任务记录。'))
        self.setWindowTitle('文献桥 · Windows ' + VERSION)
        self.resize(*CONTRACT['standard_client_size'])
        self.setMinimumSize(*CONTRACT['minimum_client_size'])
        self.setWindowIcon(QIcon(QPixmap.fromImage(render_brand_image())))
        self.build_ui()
        self.celebration_gate = UploadCelebrationGate()
        self.celebration = UploadConfetti(self.help_table,lambda: not self.reduce_motion.isChecked() and system_motion())
        self.reduce_motion.toggled.connect(lambda value: self.celebration.reset() if value else None)
        self.header_effects = []
        for header in self.headers:
            effect = QGraphicsOpacityEffect(header)
            effect.setOpacity(1)
            header.setGraphicsEffect(effect)
            self.header_effects.append(effect)
        self.header_effect = self.header_effects[0]
        self.header_animation = QPropertyAnimation(self.header_effect,b'opacity',self)
        self.header_animation.setDuration(180)
        self.header_animation.setEasingCurve(QEasingCurve.OutQuart)
        self.nav_buttons[0].setChecked(True)
        self.login_button.setEnabled(False)
        self.logout_button.setEnabled(False)
        self.start_button.setEnabled(False)
        self.apply_button.setEnabled(False)
        self.process = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert('PYTHONUTF8', '1')
        self.process.setProcessEnvironment(env)
        self.process.readyReadStandardOutput.connect(self.read_output)
        self.process.readyReadStandardError.connect(self.read_error)
        self.process.finished.connect(self.engine_finished)
        self.process.errorOccurred.connect(self.process_error)
        self.log_timer = QTimer(self)
        self.log_timer.timeout.connect(self.render_logs)
        self.log_timer.start(200)
        self.restore_fields()
        self.setup_background_controls()
        self.last_background_check = time.time()
        self.wake_timer = QTimer(self)
        self.wake_timer.setInterval(30000)
        self.wake_timer.timeout.connect(self.check_resume)
        if not self.isolated_mode:
            self.wake_timer.start()
        self.queued_restore = True
        if launch:
            command = self.engine_command()
            self.process.start(command[0], command[1:]+['--data-dir',str(self.root)])

    def engine_command(self):
        if getattr(sys,'frozen',False):
            return [str(Path(sys.executable).parent/'engine'/'helper-engine.exe')]
        return [sys.executable, str(SOURCE/'scripts'/'desktop_worker.py')]

    def setup_background_controls(self):
        self.tray_menu = QMenu(self)
        self.tray_open = QAction(LABELS.get('open_window','打开窗口'),self)
        self.tray_open.triggered.connect(self.open_main_window)
        self.tray_pause = QAction(LABELS.get('followup_pause','暂停自动跟进'),self)
        self.tray_pause.triggered.connect(self.toggle_followup)
        self.tray_quit = QAction(LABELS.get('quit_app','退出文献桥'),self)
        self.tray_quit.setShortcut('Ctrl+Q')
        self.tray_quit.triggered.connect(self.request_exit)
        self.addAction(self.tray_quit)
        self.tray_menu.addAction(self.tray_open)
        self.tray_menu.addAction(self.tray_pause)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction(self.tray_quit)
        if not self.isolated_mode and QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self.windowIcon(),self)
            self.tray.setContextMenu(self.tray_menu)
            self.tray.activated.connect(lambda reason:self.open_main_window()
                if reason in (QSystemTrayIcon.Trigger,QSystemTrayIcon.DoubleClick) else None)
            self.tray.setToolTip('文献桥')
            self.tray.show()
        if not self.isolated_mode:
            QApplication.instance().setQuitOnLastWindowClosed(False)

    def open_main_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def toggle_followup(self):
        self.send(dict(action='library_pause',paused=False if not self.auto_resume_enabled else not self.followup_paused))

    def check_resume(self):
        now = time.time()
        elapsed = now-self.last_background_check
        self.last_background_check = now
        # A resumed timer fires once; missed rounds are never replayed in a burst.
        if elapsed > 90 and self.logged_in and not self.closing:
            self.send(dict(action='library_reconcile',observe_only=True))

    def update_followup_status(self, event):
        self.followup_paused = bool(event.get('followup_paused',False))
        self.observation_pending = bool(event.get('observation_pending',False))
        self.auto_resume_enabled = bool(event.get('auto_resume_enabled',True))
        overview = event.get('overview') or {}
        self.followup_overview = overview
        current = overview.get('current',event.get('counts',{}).get('current'))
        history = overview.get('history',event.get('counts',{}).get('history'))
        attention = overview.get('needs_action',sum(task_requires_user_action(task) for task in event.get('tasks',[])))
        self.current_view.setText(LABELS['tasks_current'] + (f' · {current}' if type(current) is int and current >= 0 else ''))
        self.history_view.setText(LABELS['tasks_history'] + (f' · {history}' if type(history) is int and history >= 0 else ''))
        self.tray_open.setText(LABELS['open_window'] + (f' · 需处理 {attention}' if attention else ''))
        caption = (LABELS['followup_start'] if not self.auto_resume_enabled and not self.observation_pending else
                   LABELS['followup_resume'] if self.followup_paused else LABELS['followup_pause'])
        self.followup_pause_button.setText(caption)
        self.tray_pause.setText(caption)
        self.followup_pause_button.setEnabled(not self.observation_pending)
        self.tray_pause.setEnabled(not self.observation_pending)
        if self.observation_pending:
            summary = LABELS['followup_observing']
        elif not self.auto_resume_enabled:
            summary = LABELS['followup_start']
        elif self.followup_paused:
            summary = '自动跟进已暂停'
        else:
            summary = f'需你处理 {attention} 条' if attention else ''
        # Collapse identical blockers; the full reasons remain per-task details.
        reasons = task_human_failure_counts(event.get('tasks',[]))
        if reasons and self.auto_resume_enabled and not self.observation_pending and not self.followup_paused:
            groups = ' · '.join(f'{reason_label(key)}（{count}条）' for key,count in list(reasons.items())[:2])
            summary = summary + (' · ' if summary else '') + groups
        self.task_summary.setText(summary)
        self.task_summary.setVisible(bool(summary))
        if self.tray:
            current_hint = f' · 当前 {current}' if type(current) is int and current >= 0 else ''
            self.tray.setToolTip(f'文献桥{current_hint} · 需处理 {attention}')

    def show_provider_details(self):
        QMessageBox.information(self,'配置详情',
            '联系邮箱必填，其余API key选填，两个工作台共用配置。\n'
            '配置仅在本机加密保存，密钥仅发送给对应服务商。\n'
            'Semantic Scholar请求间隔至少2秒；限流时其他渠道继续。\n'
            'https://www.semanticscholar.org/product/api\n'
            'CORE补充仓储全文。\n'
            'API访问权限不代表文件分享授权。')

    def persist_window_preferences(self):
        save_private_json(self.prefs_path,dict(self.prefs,**self.policy(),ai=self.ai.isChecked(),
            destination=self.destination.text(),collection=self.collections.currentData(),
            auto_checkin=self.auto_checkin.isChecked(),minutes=self.minutes.value(),upload_cap=self.upload_cap.value(),
            reduce_motion=self.reduce_motion.isChecked(),appearance=self.appearance.currentData()))

    def request_exit(self):
        if self.closing:
            return
        self.celebration.reset()
        try:
            self.persist_window_preferences()
        except Exception:
            self.notice('界面配置保存失败。')
        if self.finished:
            self.closing = True
            self.close()
        else:
            self.send({'action':'shutdown','source':'explicit_exit'})
            self.closing = True
            self.process.closeWriteChannel()
            self.centralWidget().setEnabled(False)
            self.notice('正在安全退出…')

    def build_ui(self):
        self.split = QSplitter()
        self.setCentralWidget(self.split)
        self.sidebar = QWidget()
        self.sidebar.setObjectName('sidePanel')
        self.sidebar.setMinimumWidth(270)
        left = QVBoxLayout(self.sidebar)
        left.setContentsMargins(16,12,16,12)
        left.setSpacing(10)
        brand = QLabel('文献桥')
        brand.setObjectName('brand')
        logo = QLabel()
        logo.setPixmap(self.windowIcon().pixmap(32,32))
        logo.setFixedWidth(34)
        self.collapse_button = button('收起',self.toggle_sidebar)
        self.collapse_button.setObjectName('sideButton')
        left.addWidget(row(logo,brand,self.collapse_button))
        self.invitation_button = button('邀请码',self.open_invitation)
        self.invitation_button.setObjectName('sideButton')
        self.invitation_button.setToolTip('激活本机或管理邀请码')
        left.addStretch(1)
        account_heading = QLabel('科研通账号')
        account_heading.setObjectName('section')
        self.remember_login = QCheckBox('记住登录')
        self.remember_login.setToolTip('使用 Windows 当前用户加密保存在本机，不上传至其他服务。')
        self.remember_login.setObjectName('sideCheck')
        self.remember_login.setEnabled(os.name == 'nt')
        self.remember_login.toggled.connect(self.update_remember)
        left.addWidget(row(account_heading,self.remember_login))
        self.username = QLineEdit()
        self.username.setMaxLength(320)
        self.username.setPlaceholderText('邮箱或账号')
        self.password = QLineEdit()
        self.password.setMaxLength(1024)
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setPlaceholderText('密码')
        left.addWidget(self.username)
        left.addWidget(self.password)
        self.login_button = button('登录科研通',self.login)
        self.logout_button = button('退出登录',self.logout)
        self.login_button.setObjectName('sideButton')
        self.logout_button.setObjectName('sideButton')
        left.addWidget(row(self.login_button,self.logout_button))
        self.account = QLabel('尚未登录 · 积分未获取')
        self.account.setObjectName('sideLabel')
        self.account.setWordWrap(True)
        left.addWidget(self.account)
        left.addStretch(1)
        run_heading = QLabel('本轮应助')
        run_heading.setObjectName('section')
        left.addWidget(run_heading)
        self.auto_checkin = QCheckBox('自动签到')
        self.auto_checkin.setObjectName('sideCheck')
        self.auto_checkin.setChecked(DEFAULTS['auto_checkin'])
        self.auto_checkin.setToolTip('登录后检查；每日北京时间08:00自动检查。')
        self.auto_checkin.toggled.connect(lambda value:self.send(dict(action='auto_checkin',enabled=value)))
        left.addWidget(self.auto_checkin)
        self.minutes = spin(DEFAULTS['help_minutes'],1,10080)
        self.upload_cap = spin(DEFAULTS['upload_cap'],1,10000)
        fields = []
        for name,title,field in (('minutes','运行分钟',self.minutes),('upload_cap','上传上限',self.upload_cap)):
            group = QWidget()
            column = QVBoxLayout(group)
            column.setContentsMargins(0,0,0,0)
            column.setSpacing(4)
            caption = QLabel(title)
            caption.setObjectName('sideLabel')
            caption.setBuddy(field)
            field.setAccessibleName(title)
            column.addWidget(caption)
            adjuster,decrease,increase=number_adjuster(field,title)
            setattr(self,name+'_decrease',decrease)
            setattr(self,name+'_increase',increase)
            column.addWidget(adjuster)
            fields.append(group)
        run_fields=row(*fields)
        run_fields.layout().setSpacing(4)
        left.addWidget(run_fields)
        self.unverified = QCheckBox('允许上传未核查许可文件')
        self.unverified.setObjectName('sideCheck')
        self.unverified.clicked.connect(self.confirm_unverified)
        left.addWidget(self.unverified)
        self.start_button = button('启动应助',self.start_help)
        self.start_button.setObjectName('primary')
        self.stop_button = button('安全停止',lambda:self.send({'action':'stop','source':'ui_stop'}))
        self.stop_button.setObjectName('stop')
        self.stop_button.setToolTip('结束本轮应助，等待当前写入收尾，不强制关闭后台。')
        left.addWidget(row(self.start_button,self.stop_button))
        left.addStretch(1)
        self.nav_buttons = []
        for index, name in enumerate(('应助工作台','求助工作台','配置渠道与连接')):
            nav = button(name,lambda checked=False, i=index:self.navigate(i))
            nav.setObjectName('nav')
            nav.setCheckable(True)
            self.nav_buttons.append(nav)
            left.addWidget(row(nav,self.invitation_button) if index == 2 else nav)
        left.addStretch(1)
        self.appearance = QComboBox()
        for title,value in (('跟随系统','system'),('浅色','light'),('深色','dark')):
            self.appearance.addItem(title,value)
        saved = self.prefs.get('appearance','system')
        self.appearance.setCurrentIndex(max(0,self.appearance.findData(saved)))
        self.appearance.setAccessibleName('外观')
        caption = QLabel('外观')
        caption.setObjectName('sideLabel')
        caption.setBuddy(self.appearance)
        left.addWidget(row(caption,self.appearance))
        self.appearance.currentIndexChanged.connect(self.apply_appearance)
        QApplication.instance().styleHints().colorSchemeChanged.connect(self.system_appearance_changed)
        self.apply_appearance()
        left.addStretch(1)
        self.version_label = QLabel(f'v{VERSION} · 引擎 {ENGINE_VERSION}')
        self.version_label.setObjectName('sideMuted')
        self.version_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.version_label.setToolTip('当前运行版本，不代表已联网检查更新。')
        left.addWidget(self.version_label)
        self.diagnostics_button = button('打开诊断日志目录', lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.root))))
        self.diagnostics_button.setObjectName('sideButton')
        left.addWidget(self.diagnostics_button)
        self.split.addWidget(self.sidebar)
        self.stack = QStackedWidget()
        self.split.addWidget(self.stack)
        self.split.setSizes([285,895])
        self.split.setCollapsible(0, False)
        self.split.setCollapsible(1, False)
        self.toolbar = self.addToolBar('导航')
        self.toolbar.setMovable(False)
        self.toolbar.addAction('展开侧栏',self.toggle_sidebar)
        self.toolbar.addAction('应助',lambda:self.navigate(0))
        self.toolbar.addAction('求助',lambda:self.navigate(1))
        self.toolbar.addAction('配置',lambda:self.navigate(2))
        self.toolbar.hide()
        self.headers = []
        for index, title in enumerate(('应助工作台','求助工作台')):
            page = QWidget()
            page.setObjectName('page')
            page.setMinimumWidth(550)
            layout = QVBoxLayout(page)
            layout.setContentsMargins(24,20,24,20)
            layout.setSpacing(14)
            heading = QLabel(title)
            heading.setObjectName('heading')
            status = QLabel('已就绪')
            status.setWordWrap(True)
            status.setAlignment(Qt.AlignRight|Qt.AlignVCenter)
            if index == 0:
                status.setObjectName('workbenchStatus')
                status.setMaximumWidth(220)
            header = row(heading,status)
            self.headers.append(header)
            layout.addWidget(header)
            if index == 0:
                self.help_status = status
                self.build_help(layout)
            elif index == 1:
                self.request_status = status
                self.build_request(layout)
            self.stack.addWidget(page)
        self.settings_dialog = SettingsDialog(self)
        self.settings_dialog.setWindowTitle('免费渠道配置')
        self.settings_dialog.setWindowModality(Qt.WindowModal)
        self.settings_dialog.setMinimumWidth(520)
        self.settings_dialog.resize(560,650)
        settings_layout = QVBoxLayout(self.settings_dialog)
        settings_layout.setContentsMargins(28,24,28,24)
        settings_layout.setSpacing(12)
        self.build_settings(settings_layout)
        self.settings_dialog.rejected.connect(self.cancel_settings)
        self.build_invitation_dialog()
        self.statusBar().showMessage('后台未连接')

    def build_invitation_dialog(self):
        self.invitation_dialog = QDialog(self)
        self.invitation_dialog.setWindowTitle('邀请码与授权')
        self.invitation_dialog.setMinimumSize(600,520)
        layout = QVBoxLayout(self.invitation_dialog)
        layout.setContentsMargins(24,24,24,24)
        layout.setSpacing(10)
        self.invitation_status = QLabel('正在核验本机授权…')
        self.invitation_status.setWordWrap(True)
        layout.addWidget(self.invitation_status)
        self.invitation_code = QLineEdit()
        self.invitation_code.setPlaceholderText('输入同学发给你的邀请码')
        self.invitation_code.setAccessibleName('邀请码')
        layout.addWidget(row(self.invitation_code,button('激活本机',self.activate_invitation)))
        layout.addWidget(button('立即重新核验',lambda:self.send({'action':'invitation_status'},normal=True)))
        heading = QLabel('管理员发码')
        heading.setObjectName('section')
        layout.addWidget(heading)
        description = QLabel('管理员密钥只保存在本机加密存储，不随安装包分发；普通用户不需要填写。每个邀请码只绑定一台安装，且可以撤销。')
        description.setWordWrap(True)
        layout.addWidget(description)
        self.invitation_admin = QLineEdit(self.credentials.get('invitation_admin',''))
        self.invitation_admin.setEchoMode(QLineEdit.Password)
        self.invitation_admin.setPlaceholderText('管理员密钥')
        self.invitation_admin.setAccessibleName('管理员密钥')
        layout.addWidget(self.invitation_admin)
        self.invitation_label = QLineEdit()
        self.invitation_label.setPlaceholderText('备注（选填）')
        self.invitation_days = spin(30,1,365)
        self.invitation_days.setAccessibleName('有效天数')
        layout.addWidget(row(self.invitation_label,self.invitation_days,button('生成邀请码',self.create_invitation)))
        self.generated_invitation = QLineEdit()
        self.generated_invitation.setReadOnly(True)
        self.generated_invitation.setPlaceholderText('生成后仅此处显示一次')
        layout.addWidget(row(self.generated_invitation,button('复制',lambda:QApplication.clipboard().setText(self.generated_invitation.text()))))
        layout.addWidget(button('刷新邀请码列表',self.list_invitations))
        self.invitation_list = QPlainTextEdit()
        self.invitation_list.setReadOnly(True)
        self.invitation_list.setPlaceholderText('管理员可以查看邀请码状态；不会再次显示邀请码原文。')
        layout.addWidget(self.invitation_list,1)
        self.revoke_id = QLineEdit()
        self.revoke_id.setPlaceholderText('粘贴下方编号，撤销指定邀请码')
        layout.addWidget(row(self.revoke_id,button('撤销邀请码',self.revoke_invitation)))
        layout.addWidget(button('关闭',self.invitation_dialog.accept))

    def open_invitation(self):
        self.invitation_dialog.open()

    def activate_invitation(self):
        code = self.invitation_code.text().strip()
        if not re.fullmatch(r'WQ-[A-Za-z0-9_-]{24,48}',code):
            self.invitation_status.setText('邀请码格式不正确，请核对后重试。')
            return
        if self.send(dict(action='invitation_activate',code=code),normal=True):
            self.invitation_code.clear()
            self.invitation_status.setText('正在在线激活…')

    def create_invitation(self):
        token = self.invitation_admin.text()
        if len(token) < 32:
            self.invitation_status.setText('请先填写管理员密钥。')
            return
        if self.send(dict(action='invitation_create',admin_token=token,
                          days=self.invitation_days.value(),label=self.invitation_label.text()),normal=True):
            self.generated_invitation.clear()
            self.invitation_status.setText('正在生成邀请码…')

    def list_invitations(self):
        self.send(dict(action='invitation_list',admin_token=self.invitation_admin.text()),normal=True)

    def revoke_invitation(self):
        identifier = self.revoke_id.text().strip()
        if not re.fullmatch(r'[a-f0-9]{32}',identifier):
            self.invitation_status.setText('请先填写列表中的完整编号。')
            return
        if QMessageBox.question(self,'撤销邀请码','撤销后，已激活设备将在下次在线核验时停止使用。确定撤销？',
                                QMessageBox.Yes|QMessageBox.No,QMessageBox.No) == QMessageBox.Yes:
            self.send(dict(action='invitation_revoke',admin_token=self.invitation_admin.text(),id=identifier),normal=True)

    def table(self, fields):
        model = Records(fields)
        table = QTableView()
        table.setModel(model)
        table.setSelectionBehavior(QTableView.SelectRows)
        table.setSelectionMode(QTableView.SingleSelection)
        table.setAlternatingRowColors(True)
        table.setWordWrap(False)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(48)
        table.setShowGrid(False)
        table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft|Qt.AlignVCenter)
        for column,(key,_) in enumerate(fields[1:],1):
            table.setColumnWidth(column,210 if key == 'doi' else 140)
            if key in ('state','category','acceptance'):
                table.setItemDelegateForColumn(column,StatusDelegate(table))
        return table, model

    def log_panel(self, layout, content, index):
        split = QSplitter(Qt.Vertical)
        split.addWidget(content)
        text = QPlainTextEdit()
        text.setObjectName('log')
        text.setReadOnly(True)
        text.setMaximumBlockCount(300)
        split.addWidget(text)
        split.setSizes([500,180])
        text.hide()
        toggle = QCheckBox('展开实时日志' if index == 0 else '展开下载结果与任务日志')
        toggle.toggled.connect(text.setVisible)
        detail = QCheckBox('技术明细')
        detail.setToolTip('默认显示简洁中文；勾选后显示原始状态码和网络阶段，便于排查。')
        self.log_details.append(detail)
        detail.toggled.connect(lambda _:self.render_logs())
        layout.addWidget(split,1)
        layout.addWidget(row(toggle,detail))
        return text

    def build_help(self, layout):
        self.help_stats = QLabel('累计已上传 — 篇 · 本轮尝试 — 次')
        self.help_stats.setObjectName('muted')
        self.help_stats.setWordWrap(True)
        self.help_stats.setAlignment(Qt.AlignRight|Qt.AlignVCenter)
        self.help_stats.setToolTip('累计仅统计当前账号在本机确认已上传的记录，不是网站全部历史。\n上传待核实、已有应助不计入；上传成功不等于被采纳或获得积分。\n本轮尝试次数包括回执待确认的上传。')
        layout.addWidget(self.help_stats)
        search = QLineEdit()
        search.setPlaceholderText('搜索最近 100 条：题名、DOI、编号')
        layout.addWidget(search)
        self.help_model = Records([('title','文献标题'),('state','当前状态'),('action','主要操作'),('details','详情')])
        self.help_table = TaskCards(mode='help')
        self.help_search = search
        search.textChanged.connect(self.refresh_help_cards)
        self.help_model.modelReset.connect(self.refresh_help_cards)
        self.help_table.action.connect(self.help_task_action)
        self.help_empty = QLabel('还没有处理记录')
        self.help_empty.setToolTip('登录并配置渠道后，点击左侧“启动应助”。')
        self.help_empty.setObjectName('empty')
        self.help_empty.setAlignment(Qt.AlignCenter)
        self.help_empty.setWordWrap(True)
        layout.addWidget(self.help_empty)
        self.help_log = self.log_panel(layout,self.help_table,0)
        self.help_reconcile_button=button(LABELS['upload_reconcile'],lambda:self.send({'action':'reconcile'},normal=True))
        layout.addWidget(self.help_reconcile_button)

    def build_request(self, layout):
        body_layout=layout
        body_layout.setSpacing(10)
        self.request_form=QScrollArea()
        self.request_form.setWidgetResizable(True)
        self.request_form.setFrameShape(QScrollArea.NoFrame)
        self.request_form.setFixedHeight(190)
        form=QWidget()
        form.setObjectName('page')
        layout=QVBoxLayout(form)
        layout.setContentsMargins(0,0,4,0)
        layout.setSpacing(12)
        self.request_form.setWidget(form)
        body_layout.addWidget(self.request_form)
        self.title_query = QLineEdit()
        self.title_query.setMaxLength(300)
        self.title_query.setPlaceholderText('输入论文题名，选择结果后添加 DOI')
        self.title_query.setAccessibleName('论文题名检索')
        self.title_search_button = button('检索题名', self.search_titles)
        self.title_search_button.setSizePolicy(QSizePolicy.Maximum,QSizePolicy.Fixed)
        self.title_query.returnPressed.connect(self.search_titles)
        layout.addWidget(row(self.title_query, self.title_search_button))
        self.title_panel = QWidget()
        titles = QVBoxLayout(self.title_panel)
        titles.setContentsMargins(0, 0, 0, 0)
        self.title_status = QLabel()
        self.title_status.setWordWrap(True)
        titles.addWidget(self.title_status)
        self.title_model = Records([('title','论文'),('authors','作者'),('year','年份')])
        self.title_cards = TitleCards()
        self.title_cards.add_doi.connect(self.add_title_doi)
        self.title_model.modelReset.connect(self.refresh_title_cards)
        titles.addWidget(self.title_cards)
        titles.addWidget(button('收起结果',self.title_panel.hide))
        self.title_panel.hide()
        layout.addWidget(self.title_panel)
        upper = QWidget()
        grid = QHBoxLayout(upper)
        grid.setContentsMargins(0,0,0,0)
        input_box = QVBoxLayout()
        self.doi_count = QLabel('论文 DOI · 0 / 30 篇')
        input_box.addWidget(self.doi_count)
        self.dois = QPlainTextEdit()
        self.dois.setPlaceholderText(LABELS['request_input_help'])
        self.dois.setToolTip(LABELS['request_input_help'])
        self.dois.setMaximumHeight(130)
        self.dois.setMinimumHeight(100)
        self.dois.textChanged.connect(lambda:self.doi_count.setText(f'论文 DOI · {len(self.doi_tokens())} / 30 篇'))
        self.dois.textChanged.connect(self.refresh_title_cards)
        input_box.addWidget(self.dois)
        grid.addLayout(input_box,1)
        target_box = QVBoxLayout()
        target_box.addWidget(QLabel('文献去向'))
        self.destination_mode = QComboBox(self)
        self.destination_mode.addItem('保存到本地','local')
        self.destination_mode.addItem('导入 Zotero','zotero')
        self.destination_mode.setCurrentIndex(self.destination_mode.findData(DEFAULTS['destination']))
        self.destination_mode.currentIndexChanged.connect(self.target_changed)
        # Keep a single selection model; both visible segments drive it.
        self.destination_mode.hide()
        self.destination_group = QButtonGroup(self)
        self.destination_buttons = []
        for index, title in enumerate(('保存到本地','导入 Zotero')):
            segment = button(title, lambda checked=False, i=index:self.destination_mode.setCurrentIndex(i))
            segment.setObjectName('segment')
            segment.setCheckable(True)
            self.destination_group.addButton(segment,index)
            self.destination_buttons.append(segment)
        self.destination_buttons[self.destination_mode.currentIndex()].setChecked(True)
        destination_segments = row(*self.destination_buttons)
        destination_segments.setFixedWidth(300)
        destination_segments.layout().setSpacing(4)
        target_box.addWidget(destination_segments, 0, Qt.AlignLeft)
        self.destination = QLineEdit(str(Path.home()/'Downloads'))
        self.folder_button = button('选择文件夹',self.choose_folder)
        self.local_target = row(self.destination,self.folder_button)
        self.local_target.setVisible(self.destination_mode.currentData() == 'local')
        target_box.addWidget(self.local_target)
        self.collections = QComboBox()
        self.collections.setMinimumContentsLength(12)
        self.collections.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.refresh_button = button('刷新分类',lambda:self.send({'action':'library_zotero_probe'}))
        self.zotero_target = row(self.collections,self.refresh_button)
        self.zotero_target.setVisible(self.destination_mode.currentData() == 'zotero')
        target_box.addWidget(self.zotero_target)
        self.zotero_local_fallback = button(LABELS['local_fallback_action'],self.choose_local_download_fallback)
        self.zotero_local_fallback.setObjectName('zotero-local-fallback')
        self.zotero_local_fallback.hide()
        self.zotero_fallback_available = False
        target_box.addWidget(self.zotero_local_fallback)
        self.destination.setToolTip('选择已有的保存文件夹；支持中文路径，不覆盖已有文件。')
        target_box.addStretch()
        grid.addLayout(target_box,1)
        layout.addWidget(upper)
        self.enable_request = QCheckBox('启用科研通求助')
        self.enable_request.setChecked(DEFAULTS['request_enabled'])
        self.ai = QCheckBox('AI 连接')
        self.ai.setChecked(DEFAULTS['ai_enabled'])
        self.headers[1].layout().removeWidget(self.request_status)
        self.headers[1].layout().addStretch()
        self.headers[1].layout().addWidget(self.ai)
        self.headers[1].layout().addWidget(button('复制 MCP 配置',self.copy_mcp))
        self.request_status.setText('')
        self.reward = spin(DEFAULTS['reward'],10,120)
        self.paper_cap = spin(DEFAULTS['per_paper_cap'],10,120)
        self.batch_cap = spin(DEFAULTS['batch_cap'],10,10000)
        self.wait_minutes = spin(DEFAULTS['retry_minutes'],1,1440)
        self.fast = QCheckBox('高速下载（最多额外 2 分）')
        self.fast.setChecked(DEFAULTS['fast_download'])
        self.auto_reward = QCheckBox('按网站最低要求提高悬赏')
        self.auto_reward.setChecked(DEFAULTS['auto_reward'])
        self.policy_panel = QWidget()
        policy = QFormLayout(self.policy_panel)
        policy.addRow('悬赏 / 单篇累计上限',row(self.reward,self.paper_cap))
        policy.addRow('本批总上限 / 首次等待分钟',row(self.batch_cap,self.wait_minutes))
        policy.addRow(self.fast)
        policy.addRow(self.auto_reward)
        self.policy_panel.hide()
        self.policy_summary = QLabel()
        self.policy_summary.setWordWrap(True)
        self.policy_toggle = button('求助设置',self.toggle_policy)
        controls = row(self.enable_request)
        controls.layout().addStretch()
        controls.layout().addWidget(self.policy_toggle)
        body_layout.addWidget(controls)
        layout.addWidget(self.policy_panel)
        layout=body_layout
        self.submit_button = button('加入检索队列',self.submit)
        self.submit_button.setObjectName('primary')
        self.submit_button.setSizePolicy(QSizePolicy.Maximum,QSizePolicy.Fixed)
        disclosure = QWidget()
        disclosure_layout = QVBoxLayout(disclosure)
        disclosure_layout.setContentsMargins(0,0,0,0)
        disclosure_layout.setSpacing(4)
        disclosure_layout.addWidget(self.policy_summary)
        self.submit_button.setToolTip('先查免费全文，再按当前授权处理求助；已核验的对应文件可自动确认。')
        layout.addWidget(row(disclosure,self.submit_button))
        self.filters = QComboBox()
        self.filters.setFixedWidth(155)
        self.filters.setAccessibleName('按任务状态筛选')
        for key,name in FILTERS:
            self.filters.addItem(name,key)
        self.filters.currentIndexChanged.connect(self.filter_changed)
        self.filters.hide()  # One shared selection model; primary views remain explicit.
        self.count = QLabel('0 条')
        self.current_view = button('当前待办',lambda:self.select_task_view('current'))
        self.history_view = button('历史记录',lambda:self.select_task_view('history'))
        self.view_group = QButtonGroup(self)
        for control in (self.current_view,self.history_view):
            control.setCheckable(True)
            control.setObjectName('segment')
            self.view_group.addButton(control)
        self.current_view.setChecked(True)
        task_heading = row(QLabel('文献任务'),self.current_view,self.history_view)
        task_heading.layout().addStretch()
        task_heading.layout().addWidget(self.count)
        layout.addWidget(task_heading)
        self.reconcile_tasks_button = button('立即核对',lambda:self.reconcile_library())
        self.archive_tasks_button = button('归档已结束',self.archive_visible)
        self.followup_pause_button = button('暂停自动跟进',self.toggle_followup)
        self.task_summary = QLabel()
        self.task_summary.setWordWrap(True)
        self.task_summary.setObjectName('muted')
        layout.addWidget(row(self.reconcile_tasks_button,self.archive_tasks_button,self.followup_pause_button))
        layout.addWidget(self.task_summary)
        self.previous_page = button('上一页',lambda:self.turn_page(-1))
        self.next_page = button('下一页',lambda:self.turn_page(1))
        self.pagination = row(self.previous_page,self.next_page)
        self.pagination.hide()
        layout.addWidget(self.pagination)
        self.task_model = Records([('title','论文'),('doi','DOI'),('category','状态')])
        self.task_list = TaskCards()
        self.task_model.modelReset.connect(lambda:self.task_list.replace(self.task_model.rows))
        self.task_list.action.connect(self.task_action)
        self.request_log = self.log_panel(layout,self.task_list,1)
        self.request_status.setAlignment(Qt.AlignLeft|Qt.AlignVCenter)
        self.request_status.setWordWrap(True)
        layout.addWidget(self.request_status)
        for field in (self.reward,self.paper_cap,self.batch_cap,self.wait_minutes):
            field.valueChanged.connect(self.policy_changed)
        for field in (self.fast,self.auto_reward,self.enable_request,self.ai):
            field.toggled.connect(self.policy_changed)

    def build_settings(self, layout):
        heading = QLabel('免费渠道配置')
        heading.setObjectName('dialogTitle')
        layout.addWidget(heading)
        self.reduce_motion = QCheckBox('减少界面动效')
        self.reduce_motion.setChecked(bool(self.prefs.get('reduce_motion',False)))
        layout.addWidget(self.reduce_motion)
        self.provider_fields = {}
        form = QFormLayout()
        for key,name in [('SCANSCI_EMAIL','联系邮箱'),('OPENALEX_API_KEY','OpenAlex API key'),
                         ('ELSEVIER_API_KEY','Elsevier API key'),('CORE_API_KEY','CORE API key'),
                         ('SEMANTIC_SCHOLAR_API_KEY','Semantic Scholar API key')]:
            field = QLineEdit()
            field.setMaxLength(2048)
            if key != 'SCANSCI_EMAIL':
                field.setEchoMode(QLineEdit.Password)
                field.setPlaceholderText('选填')
            else:
                field.setPlaceholderText('必填')
            form.addRow(name,field)
            self.provider_fields[key] = field
        layout.addLayout(form)
        self.remember_config = QCheckBox('记住配置（Windows 当前用户加密）')
        self.remember_config.setEnabled(os.name == 'nt')
        layout.addWidget(self.remember_config)
        self.provider_error = QLabel()
        self.provider_error.setWordWrap(True)
        layout.addWidget(self.provider_error)
        self.apply_button = button('应用渠道配置',self.apply_config)
        layout.addWidget(button('打开 Zotero 连接器安装文件所在目录',self.open_extension))
        layout.addWidget(button('配置详情',self.show_provider_details))
        layout.addStretch()
        self.cancel_settings_button = button('取消',self.settings_dialog.reject)
        layout.addWidget(row(self.cancel_settings_button,self.apply_button))

    def open_settings(self):
        if not self.settings_dialog.isVisible():
            self.provider_snapshot = ({k:f.text() for k,f in self.provider_fields.items()},
                                      self.remember_config.isChecked(),self.reduce_motion.isChecked())
            self.provider_error.clear()
        self.settings_dialog.open()

    def cancel_settings(self):
        if self.provider_snapshot is not None:
            fields, remember, motion = self.provider_snapshot
            for key,value in fields.items():
                self.provider_fields[key].setText(value)
            self.remember_config.setChecked(remember)
            self.reduce_motion.setChecked(motion)
            self.provider_snapshot = None

    def apply_appearance(self):
        apply_theme(QApplication.instance(),self.appearance.currentData())
        if hasattr(self,'help_status_state'):
            ink, _ = PALETTE[tone(self.help_status_state)]
            self.help_status.setStyleSheet(f'color: {ink}; background: transparent; border: 0; padding: 0;')
        self.update()

    def system_appearance_changed(self, scheme):
        if self.appearance.currentData() == 'system':
            self.apply_appearance()

    def restore_fields(self):
        login = self.credentials.get('login',{})
        self.username.setText(login.get('username',''))
        self.password.setText(login.get('password',''))
        self.remember_login.setChecked(bool(login) and os.name == 'nt')
        config = self.credentials.get('providers',{})
        for key,field in self.provider_fields.items():
            field.setText(config.get(key,''))
        self.remember_config.setChecked(bool(config) and os.name == 'nt')
        for key,field in [('reward',self.reward),('point_cap',self.paper_cap),('batch_cap',self.batch_cap),('wait_minutes',self.wait_minutes)]:
            if type(self.prefs.get(key)) is int:
                field.setValue(self.prefs[key])
        for key,field in [('fast',self.fast),('auto_reward',self.auto_reward),('enable_request',self.enable_request),('ai',self.ai)]:
            if type(self.prefs.get(key)) is bool:
                field.setChecked(self.prefs[key])
        self.destination.setText(self.prefs.get('destination',self.destination.text()))
        for key,field in [('minutes',self.minutes),('upload_cap',self.upload_cap)]:
            if type(self.prefs.get(key)) is int:
                field.setValue(self.prefs[key])
        self.auto_checkin.blockSignals(True)
        self.auto_checkin.setChecked(self.prefs.get('auto_checkin',DEFAULTS['auto_checkin']) is True)
        self.auto_checkin.blockSignals(False)
        self.policy_summary.setText(self.summary())

    def policy(self):
        return dict(reward=self.reward.value(),point_cap=self.paper_cap.value(),batch_cap=self.batch_cap.value(),
                    wait_minutes=self.wait_minutes.value(),fast=self.fast.isChecked(),auto_reward=self.auto_reward.isChecked(),
                    enable_request=self.enable_request.isChecked())

    def summary(self):
        if not self.enable_request.isChecked():
            return '仅免费渠道，不发帖、不消耗积分。'
        return f'悬赏 {self.reward.value()} · 单篇 ≤ {self.paper_cap.value()} · 本批 ≤ {self.batch_cap.value()} 分'

    def policy_changed(self):
        if not hasattr(self,'policy_summary'):
            return
        self.policy_summary.setText(self.summary())
        if hasattr(self,'process'):
            self.sync_mcp()

    def toggle_policy(self):
        self.policy_panel.setVisible(not self.policy_panel.isVisible())
        self.policy_toggle.setText('收起设置' if self.policy_panel.isVisible() else '求助设置')
        self.request_form.setFixedHeight(220 if self.policy_panel.isVisible() else 190)

    def sync_mcp(self):
        self.send(dict(action='mcp_config', enabled=self.ai.isChecked() and self.configured and
                       (self.logged_in or not self.enable_request.isChecked()),
                       request_settings=self.policy()))

    def send(self, command, normal=False):
        if not hasattr(self,'process') or self.process.state() != QProcess.Running or self.closing:
            return False
        if normal:
            if not self.idle:
                self.notice('worker_busy')
                return False
            self.idle = False
        raw = json.dumps(command,ensure_ascii=False).encode('utf-8')+b'\n'
        if len(raw) > 16384:
            self.notice('输入内容过长，请减少本批内容。')
            return False
        if self.process.write(raw) != len(raw):
            self.lifecycle('command_write_failed', reason='control_write_failed')
            self.notice('指令未能完整发送，请重新打开软件；不会自动重发。')
            return False
        return True

    def lifecycle(self, stage, **fields):
        return diagnostic_event(self.root/'windows-lifecycle.jsonl', stage, **fields)

    def read_error(self):
        raw = bytes(self.process.readAllStandardError())
        if not raw:
            return
        # Never persist raw stderr: tracebacks may contain secret-bearing URLs.
        self.stderr_tail = (self.stderr_tail + raw.decode('utf-8', errors='replace'))[-16384:]
        complete, _, self.stderr_tail = self.stderr_tail.rpartition('\n') if '\n' in self.stderr_tail else ('','',self.stderr_tail)
        for line in complete.splitlines():
            match = re.match(r'^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception)):', line)
            if match:
                self.engine_error = match.group(1)
                number = re.search(r'\[(?:WinError|Errno) (\d+)\]', line)
                self.lifecycle('engine_stderr', error_type=self.engine_error,
                               errno=int(number.group(1)) if number else None)
        self.lifecycle('engine_stderr_received', bytes=len(raw))

    def process_error(self, error):
        self.lifecycle('process_error', reason=error.name)
        self.notice('engine_unavailable')
        if error == QProcess.FailedToStart:
            self.finished = True
            self.idle = self.logged_in = False
            self.refresh_controls()

    def refresh_controls(self):
        alive = not self.finished and not self.closing and self.process.state() == QProcess.Running
        self.apply_button.setEnabled(alive and self.idle and self.pending_provider_config is None)
        self.cancel_settings_button.setEnabled(self.pending_provider_config is None)
        self.login_button.setEnabled(alive and self.idle and self.invitation_active and not self.logged_in)
        self.logout_button.setEnabled(alive and self.idle and (self.logged_in or getattr(self,'help_status_state','') == 'reconnect_wait'))
        self.start_button.setEnabled(alive and self.idle and self.invitation_active and self.logged_in and self.configured)
        self.stop_button.setEnabled(alive and not self.idle)
        self.unverified.setEnabled(alive and self.idle)
        if not alive:
            self.submit_button.setEnabled(False)

    def read_output(self):
        self.buffer += bytes(self.process.readAllStandardOutput())
        while b'\n' in self.buffer:
            raw,self.buffer = self.buffer.split(b'\n',1)
            if len(raw) > 2*1024*1024:
                self.notice('后台响应过大，请检查版本。')
                continue
            try:
                event = json.loads(raw)
                self.handle_event(event)
            except (ValueError,KeyError,TypeError):
                self.notice('后台响应格式不符，请检查版本。')
        if len(self.buffer) > 2*1024*1024:
            self.buffer = b''
            self.notice('后台响应过大，请检查版本。')

    def handle_event(self, event):
        kind = event['type']
        if kind == 'invitation_status':
            self.invitation_active = event.get('active') is True
            message = ('本机已激活；授权定期在线核验。' if self.invitation_active else
                       reason_label(event.get('reason') or 'invitation_required'))
            self.invitation_status.setText(message)
            self.invitation_button.setText('已激活' if self.invitation_active else '邀请码')
            if not self.invitation_active:
                self.notice(message)
        elif kind == 'invitation_admin':
            if event.get('reason'):
                self.invitation_status.setText(reason_label(event['reason']))
            else:
                self.credentials['invitation_admin'] = self.invitation_admin.text()
                self.save_vault()
                if event.get('code'):
                    self.generated_invitation.setText(event['code'])
                    self.invitation_status.setText('邀请码已生成，仅显示一次；请安全发送给指定同学。')
                    self.pending.append(self.list_invitations)
                elif 'invitations' in event:
                    import datetime
                    lines = []
                    for item in event['invitations']:
                        expiry = datetime.datetime.fromtimestamp(item['expires_at']).strftime('%Y-%m-%d')
                        state = '已撤销' if item['revoked_at'] else '已激活' if item['installation_id'] else '未使用'
                        lines.append(f"{item['label'] or '未命名邀请码'} · {state} · 到期 {expiry}\n编号 {item['id']}")
                    self.invitation_list.setPlainText('\n\n'.join(lines))
                    self.invitation_status.setText('已刷新邀请码列表。')
                elif event.get('revoked'):
                    self.invitation_status.setText('邀请码已撤销；已激活设备在下次在线核验时停止使用。')
                    self.pending.append(self.list_invitations)
        elif kind == 'title_results':
            if event.get('request_id') != self.title_request_id:
                return
            self.title_searching = False
            self.title_search_button.setEnabled(True)
            self.title_search_button.setText('检索题名')
            error = event.get('error')
            if error:
                message = {'invalid_title_query':'请输入 3–300 字的论文题名。',
                           'title_search_busy':'题名检索正在处理或冷却中，请稍后再试。'}.get(error,
                           '题名检索未完成，可稍后重试；下载队列不受影响。')
            else:
                results = event.get('results',[])[:15]
                self.title_model.replace(results)
                message = (f'找到 {len(results)} 篇；请核对作者、年份与版本后添加。' if results else
                           '未找到含 DOI 的结果，可缩短题名或直接输入 DOI。')
                unavailable = sum(p.get('status') != 'ok' for p in event.get('providers',[]))
                if unavailable:
                    message += f' {unavailable} 个来源暂未完成。'
            self.title_status.setText(message)
            self.title_panel.show()
        elif kind == 'idle':
            self.saw_idle = True
            self.idle = True
            if self.queued_restore:
                self.queued_restore = False
                if self.credentials.get('providers'):
                    self.apply_config()
                    self.pending.append(self.restore_login)
                else:
                    self.restore_login()
            elif self.pending:
                self.pending.pop(0)()
        elif kind == 'state' and event.get('scope') != 'request':
            self.celebration_gate.observe_account(event.get('account',''))
            self.help_status_state = event.get('state')
            self.logged_in = event.get('logged_in',False)
            if event.get('state') in ('signed_out','signing_in') or not self.logged_in:
                self.help_stats.setText('累计已上传 — 篇 · 本轮尝试 — 次')
                self.account.setText('尚未登录 · 积分未获取')
            outcome = event.get('last_run') or {}
            state = event.get('state')
            headline = label(outcome.get('state') or ('help_idle' if state == 'ready' else state))
            detail = outcome.get('reason') or (event.get('reason') if event.get('state') in ('recovering','needs_review') else '')
            self.help_status.setText(headline + ('\n' + reason_label(detail) if detail else ''))
            ink, _ = PALETTE[tone(event.get('state'))]
            self.help_status.setStyleSheet(f'color: {ink}; background: transparent; border: 0; padding: 0;')
            if self.logged_in:
                self.account.setText('账号 ' + str(event.get('account','')))
                account = str(event.get('account',''))
                if account != self.current_account:
                    self.current_account = account
                    self.task_result_cache = {}
                    views = self.prefs.get('task_views',{})
                    category = views.get(account,'current') if isinstance(views,dict) else 'current'
                    self.select_task_view(category if category in ('current','history') else 'current',refresh=False)
                    self.pending.append(self.filter_changed)
            if event.get('state') == 'ready':
                self.restoring_session = False
                self.sync_mcp()
            if event.get('reason'):
                self.notice(event['reason'])
                if self.restoring_session and event.get('state') == 'needs_review':
                    self.restoring_session = False
                    if event['reason'] in ('saved_login_expired', 'login_required') and not self.password_retry_used:
                        self.password_retry_used = True
                        self.pending.append(self.retry_saved_login)
        elif kind == 'configured':
            self.configured = True
            if self.pending_provider_config is not None:
                config, remember = self.pending_provider_config
                if remember:
                    self.credentials['providers'] = config
                else:
                    self.credentials.pop('providers',None)
                self.save_vault()
                self.pending_provider_config = None
                self.provider_snapshot = None
                self.settings_dialog.accept()
            self.notice('渠道配置已应用。')
            self.sync_mcp()
        elif kind == 'saved_session':
            if self.remember_login.isChecked():
                self.credentials['login'] = dict(self.session_credentials,session=event['session'])
                self.save_vault()
        elif kind == 'snapshot':
            self.celebration_gate.observe_snapshot(event.get('jobs',[]))
            self.help_model.replace(event.get('jobs',[]))
            self.help_empty.setVisible(not event.get('jobs'))
            counts = event.get('counts')
            def number(value):
                return f'{value:,}' if type(value) is int and value >= 0 else '—'
            uploaded = counts.get('uploaded',0) if isinstance(counts,dict) else None
            self.help_stats.setText(f"累计已上传 {number(uploaded)} 篇 · 本轮尝试 {number(event.get('run_attempts'))} 次")
        elif kind == 'library_command_result':
            if event.get('action') == 'library_reconcile':
                if event.get('error'):
                    self.clear_pending_reconcile(event.get('task_ids'))
                    self.notice(event['error'])
                elif event.get('skipped'):
                    self.clear_pending_reconcile(event['skipped'])
        elif kind == 'library_check_result':
            task=event.get('task')
            if isinstance(task,dict) and isinstance(task.get('id'),str) and task['id']:
                cache=getattr(self,'task_result_cache',{})
                cache[task['id']]=dict(task)
                self.task_result_cache=dict(list(cache.items())[-200:])
                self.task_model.replace([dict(task) if row.get('id')==task['id'] else row for row in self.task_model.rows])
        elif kind == 'library_tasks':
            if self.pending_view is not None:
                if (event.get('filter'),event.get('page',0)) != self.pending_view:
                    return
                self.pending_view = None
            self.task_list.filtered = event.get('filter','all') != 'all'
            self.task_model.replace(event.get('tasks',[])[:100])
            self.task_list.replace(self.task_model.rows)
            self.page_number = event.get('page',0)
            total = event.get('filtered_total',0)
            self.count.setText(f'{total} 条' + (f' · 第 {self.page_number+1} 页' if total > 100 else ''))
            self.pagination.setVisible(total > 100)
            self.previous_page.setEnabled(self.page_number > 0)
            self.next_page.setEnabled((self.page_number+1)*100 < total)
            self.filters.blockSignals(True)
            for i,(key,name) in enumerate(FILTERS):
                self.filters.setItemText(i,f"{name} · {event.get('counts',{}).get(key,0)}")
            selected = self.filters.findData(event.get('filter','current'))
            if selected >= 0:
                self.filters.setCurrentIndex(selected)
            self.filters.blockSignals(False)
            history = event.get('filter') == 'history'
            self.current_view.setChecked(not history)
            self.history_view.setChecked(history)
            self.archive_tasks_button.setText('恢复记录' if history else '归档已结束')
            self.archive_tasks_button.setEnabled(any(r.get('archived_at') if history else r.get('can_archive') and not r.get('archived_at') for r in self.task_model.rows))
            self.update_followup_status(event)
        elif kind in ('zotero_info','zotero_targets'):
            key = self.collections.currentData() or self.prefs.get('collection')
            self.collections.clear()
            for target in event.get('targets',[]):
                self.collections.addItem(target['name'],target['key'])
            found = self.collections.findData(key)
            self.collections.setCurrentIndex(found if found >= 0 else -1)
            self.request_status.setText('Zotero ' + str(event.get('version','已连接')) + ' · 请选择分类')
        elif kind in ('library_error','error'):
            self.notice(event.get('reason','操作未完成'))
            if kind == 'library_error':
                self.clear_pending_reconcile()
                self.request_status.setText(reason_label(event.get('reason','')))
                self.zotero_fallback_available = event.get('reason') == 'zotero_extension_required'
                self.zotero_local_fallback.setVisible(self.zotero_fallback_available and self.destination_mode.currentData() == 'zotero')
            if kind == 'error' and self.pending_provider_config is not None:
                self.pending_provider_config = None
                self.provider_error.setText(reason_label(event.get('reason','')))
        elif kind == 'library_submitted':
            self.zotero_fallback_available = False
            self.zotero_local_fallback.hide()
            self.request_status.setText(self.submission_summary(event))
        elif kind == 'points' and event.get('field') == 'current' and event.get('ok'):
            self.account.setText('现有积分 ' + str(event.get('value','未获取')))
        elif kind == 'checkin':
            status=event.get('status','')
            self.auto_checkin.setToolTip({'checked_in':'今日签到成功','already_checked_in':'今日已签到',
                'checking':'正在检查签到','disabled':'自动签到已关闭','enabled':'自动签到已开启'}.get(status,
                '签到状态待核实；请查看日志，程序不会因此重复上传。'))
        elif kind == 'log':
            index = 1 if event.get('scope') == 'request' else 0
            facts = event.get('event',{})
            if index == 0 and self.celebration_gate.confirmed(facts):
                self.celebration.burst()
            text = format_log(facts)
            if text:
                self.logs[index].append(text)
                self.logs[index] = self.logs[index][-300:]
            self.technical_logs[index].append(format_log(facts,detail=True))
            self.technical_logs[index] = self.technical_logs[index][-300:]
            self.log_dirty = True
        self.refresh_controls()

    def notice(self, value):
        self.statusBar().showMessage(REASONS.get(value,reason_label(value)))

    def render_logs(self):
        for index,field in enumerate((self.help_log,self.request_log)):
            lines = self.technical_logs[index] if self.log_details[index].isChecked() else self.logs[index]
            if field.isVisible() and self.rendered_logs[index] != lines:
                at_bottom = field.verticalScrollBar().value() >= field.verticalScrollBar().maximum()-2
                field.setPlainText('\n'.join(lines))
                self.rendered_logs[index] = list(lines)
                if at_bottom:
                    field.verticalScrollBar().setValue(field.verticalScrollBar().maximum())

    def navigate(self, index):
        if index == 2:
            self.open_settings()
            return
        if self.settings_dialog.isVisible():
            self.settings_dialog.reject()
        changed = self.stack.currentIndex() != index
        self.stack.setCurrentIndex(index)
        for i, nav in enumerate(self.nav_buttons):
            nav.setChecked(i == index)
        if changed and hasattr(self,'header_animation'):
            self.header_animation.stop()
            # Effects are owned by widgets; reuse on one small heading only.
            self.header_effect.setOpacity(1)
            self.header_effect = self.header_effects[index]
            self.header_animation.setTargetObject(self.header_effect)
            if not self.reduce_motion.isChecked() and system_motion():
                self.header_animation.setStartValue(.65)
                self.header_animation.setEndValue(1)
                self.header_animation.start()
        if index == 1:
            if self.destination_mode.currentData() == 'zotero' and not self.collections.count():
                self.send({'action':'library_zotero_probe'})
            self.filter_changed()

    def toggle_sidebar(self):
        showing = self.sidebar.isVisible()
        self.sidebar.setVisible(not showing)
        self.toolbar.setVisible(showing)

    def login(self):
        if not self.username.text().strip() or not self.password.text():
            self.notice('请填写账号和密码。')
            return
        credentials = dict(username=self.username.text().strip(),password=self.password.text())
        if self.send(dict(action='login',**credentials,remember_login=self.remember_login.isChecked(),
                          auto_checkin=self.auto_checkin.isChecked()),normal=True):
            self.session_credentials = credentials if self.remember_login.isChecked() else {}

    def restore_login(self):
        saved = self.credentials.get('login',{})
        self.session_credentials = {k:saved[k] for k in ('username','password') if saved.get(k)}
        if saved.get('session'):
            self.restoring_session = True
            self.password_retry_used = False
            command = dict(action='login',session=saved['session'],remember_login=True,auto_checkin=self.auto_checkin.isChecked())
            if saved.get('username') and saved.get('password'):
                command.update(recovery_username=saved['username'],recovery_password=saved['password'])
            self.send(command,normal=True)
        elif saved.get('username') and saved.get('password'):
            self.retry_saved_login()

    def retry_saved_login(self):
        saved = self.credentials.get('login',{})
        if self.remember_login.isChecked() and saved.get('username') and saved.get('password'):
            self.send(dict(action='login',username=saved['username'],password=saved['password'],
                           remember_login=True,auto_checkin=self.auto_checkin.isChecked()),normal=True)

    def logout(self):
        if self.send({'action':'logout'},normal=True):
            self.credentials.pop('login',None)
            self.session_credentials = {}
            self.password.clear()
            self.save_vault()

    def save_vault(self):
        if os.name == 'nt':
            try:
                save_private_json(self.vault_path,self.credentials,encrypted=True)
            except Exception:
                self.notice('本机加密保存失败；本次会话可用，但重启后可能需要重新填写。')

    def update_remember(self, checked):
        if not checked:
            self.session_credentials = {}
            self.credentials.pop('login',None)
            self.save_vault()

    def apply_config(self):
        if self.pending_provider_config is not None:
            return
        config = {key:field.text().strip() for key,field in self.provider_fields.items()}
        if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',config['SCANSCI_EMAIL']):
            self.provider_error.setText('请填写有效联系邮箱。')
            self.notice('请填写有效联系邮箱。')
            return
        if self.send(dict(action='configure',**config),normal=True):
            self.pending_provider_config = (config,self.remember_config.isChecked())
            self.provider_error.setText('正在应用配置…')
            self.refresh_controls()

    def confirm_unverified(self, checked):
        if checked and QMessageBox.question(self,'确认分享责任',
            '仅本次运行跳过分享许可查询，不代表已获许可。请确认你有权分享并承担相应责任。\nPDF 身份与完整性仍会核验。是否开启？',
            QMessageBox.Yes|QMessageBox.No,QMessageBox.No) != QMessageBox.Yes:
            self.unverified.setChecked(False)

    def start_help(self):
        command=dict(action='start',hours=self.minutes.value()/60,max_uploads=self.upload_cap.value(),
                     allow_upload=True,unverified_sharing=self.unverified.isChecked())
        self.send(command,normal=True)

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self,'选择 PDF 保存位置',self.destination.text())
        if path:
            self.destination.setText(path)

    @staticmethod
    def normalize_doi(value):
        return re.sub(r'^https?://(?:dx\.)?doi\.org/', '', value.strip().lower())

    def doi_tokens(self):
        return {self.normalize_doi(x) for x in re.split(r'[\s,;，；]+',self.dois.toPlainText()) if x}

    def search_titles(self):
        query = self.title_query.text().strip()
        if self.title_searching:
            return
        self.title_panel.show()
        if not 3 <= len(query) <= 300:
            self.title_status.setText('请输入 3–300 字的论文题名。')
            return
        ident = uuid.uuid4().hex
        self.title_request_id = ident
        self.title_model.replace([])
        if not self.send(dict(action='title_search', request_id=ident, query=query)):
            self.title_request_id = ''
            self.title_status.setText('后台未连接，请等待启动完成。')
            return
        self.title_searching = True
        self.title_search_button.setEnabled(False)
        self.title_search_button.setText('正在检索…')
        self.title_status.setText('正在检索题名，不影响已排队的下载。')
        QTimer.singleShot(14000,lambda:self.title_timeout(ident))

    def title_timeout(self, ident):
        if self.title_searching and self.title_request_id == ident:
            self.title_searching = False
            self.title_request_id = ''
            self.title_search_button.setEnabled(True)
            self.title_search_button.setText('检索题名')
            self.title_status.setText('题名检索超时，可重试；下载队列不受影响。')

    def refresh_title_cards(self):
        if hasattr(self,'dois'):
            self.title_cards.replace(self.title_model.rows,self.doi_tokens())

    def add_title_doi(self, value):
        doi = self.normalize_doi(value)
        if not re.fullmatch(r'10\.\d{4,9}/\S+',doi):
            self.title_status.setText('该结果没有有效 DOI，未添加。')
        elif doi in self.doi_tokens():
            self.title_status.setText('该 DOI 已在输入框中。')
        elif len(self.doi_tokens()) >= 30:
            self.title_status.setText('本批最多 30 篇，请先提交当前 DOI。')
        else:
            self.dois.appendPlainText(doi)
            self.title_status.setText('已添加到 DOI 框；可继续搜索，最后点击“加入检索队列”。')

    def target_changed(self):
        if not hasattr(self,'local_target'):
            return
        zotero = self.destination_mode.currentData() == 'zotero'
        self.destination_buttons[1 if zotero else 0].setChecked(True)
        self.local_target.setVisible(not zotero)
        self.zotero_target.setVisible(zotero)
        self.zotero_local_fallback.setVisible(zotero and self.zotero_fallback_available)
        if zotero:
            self.send({'action':'library_zotero_probe'})

    @staticmethod
    def submission_summary(event):
        parts = [LABELS['batch_submitted'].format(count=len(event.get('task_ids',[])))]
        for rejected in event.get('rejected_inputs',[])[:100]:
            number = rejected.get('number')
            if type(number) is not int or number <= 0:
                continue
            parts.append(LABELS['batch_rejected'].format(number=number,
                reason=reason_label(rejected.get('reason','batch_input_invalid'))))
        return '\n'.join(parts)

    def choose_local_download_fallback(self):
        if not self.zotero_fallback_available:
            return
        self.zotero_fallback_available = False
        self.destination_mode.setCurrentIndex(self.destination_mode.findData('local'))
        self.zotero_local_fallback.hide()
        self.request_status.setText(LABELS['local_fallback_notice'])
        self.destination.setFocus()

    def submit(self):
        if not self.configured and self.destination_mode.currentData() != 'zotero':
            self.notice('contact_email_required')
            return
        if self.reward.value() > self.paper_cap.value():
            self.notice('悬赏不能超过单篇上限。')
            return
        command = dict(action='library_submit',dois=self.dois.toPlainText(),destination_mode=self.destination_mode.currentData(),
                       destination=self.destination.text(),zotero_collection=self.collections.currentData() or '',**self.policy())
        if command['destination_mode'] == 'zotero' and not command['zotero_collection']:
            self.notice('请刷新并明确选择 Zotero 分类。')
            return
        self.zotero_fallback_available = False
        self.zotero_local_fallback.hide()
        self.send(command)

    def filter_changed(self):
        self.page_number = 0
        if self.current_account:
            views = self.prefs.setdefault('task_views',{})
            views[self.current_account] = self.filters.currentData()
            self.persist_window_preferences()
        self.pending_view = (self.filters.currentData(),0)
        self.send(dict(action='library_view',filter=self.filters.currentData(),page=0))

    def select_task_view(self, category, refresh=True):
        selected = self.filters.findData(category)
        if selected < 0:
            return
        self.filters.blockSignals(True)
        self.filters.setCurrentIndex(selected)
        self.filters.blockSignals(False)
        self.current_view.setChecked(category != 'history')
        self.history_view.setChecked(category == 'history')
        self.archive_tasks_button.setText('恢复记录' if category == 'history' else '归档已结束')
        if refresh:
            self.filter_changed()

    def archive_visible(self):
        restore = self.filters.currentData() == 'history'
        ids = [r['id'] for r in self.task_model.rows if r.get('id') and
               (r.get('archived_at') if restore else r.get('can_archive') and not r.get('archived_at'))]
        if ids:
            self.send(dict(action='library_restore' if restore else 'library_archive',task_ids=ids))

    def refresh_help_cards(self):
        query = self.help_search.text().casefold().strip()
        rows = [dict(r,request_id=r.get('request_id') or r.get('id')) for r in self.help_model.rows
                if not query or query in ' '.join(str(r.get(k) or '') for k in ('title','doi','id')).casefold()]
        self.help_table.filtered = bool(query)
        self.help_table.replace(rows)

    def help_task_action(self, action, task_id):
        task = next((r for r in self.help_model.rows if r.get('id') == task_id),None)
        if not task:
            return
        if action == 'help_reconcile':
            request_id = str(task.get('request_id') or task_id)
            if re.fullmatch(r'[A-Za-z0-9]{1,40}',request_id):
                self.send(dict(action='reconcile',request_id=request_id),normal=True)
        elif action == 'request':
            request_id = str(task.get('request_id') or task_id)
            if re.fullmatch(r'[A-Za-z0-9]{1,40}',request_id):
                QDesktopServices.openUrl(QUrl('https://www.ablesci.com/assist/detail?id='+request_id))

    def turn_page(self, delta):
        page = max(0,self.page_number+delta)
        self.pending_view = (self.filters.currentData(),page)
        self.send(dict(action='library_view',filter=self.filters.currentData(),page=page))

    def reconcile_library(self, task_ids=None):
        requested=set(task_ids) if task_ids is not None else None
        selected=[row for row in self.task_model.rows if requested is None or row.get('id') in requested]
        if selected and all(task_checking(row) for row in selected):
            return False
        command=dict(action='library_reconcile')
        if task_ids is not None:
            command['task_ids']=task_ids
        if not self.send(command):
            return False
        self.task_model.replace([dict(row,check_status='queued',ui_reconcile_pending=True)
            if requested is None or row.get('id') in requested else row for row in self.task_model.rows])
        return True

    def clear_pending_reconcile(self, task_ids=None):
        requested=set(task_ids) if task_ids is not None else None
        def clear(row):
            if not row.get('ui_reconcile_pending') or requested is not None and row.get('id') not in requested:
                return row
            return {key:value for key,value in row.items() if key not in ('ui_reconcile_pending','check_status')}
        self.task_model.replace([clear(row) for row in self.task_model.rows])

    def task_action(self, action, task_id):
        # Bind to the clicked card, never a previous selection or row position.
        task = next((r for r in self.task_model.rows if r.get('id') == task_id),None)
        if not task:
            return
        if action in ('library_retry','library_cancel'):
            self.send(dict(action=action,task_id=task_id))
        elif action == 'library_reconcile':
            self.reconcile_library([task_id])
        elif action in ('library_archive','library_restore'):
            self.send(dict(action=action,task_ids=[task_id]))
        elif action == 'task_resume':
            self.send(dict(action='library_pause',task_ids=[task_id],paused=False))
        elif action == 'details':
            card = self.task_list.cards.get(task_id)
            if card:
                card.details_toggle.setChecked(True)
                card.details_toggle.setFocus()
        elif action == 'open_file':
            path = Path(str(task.get('path') or ''))
            if path.is_absolute() and path.is_file():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
            else:
                self.reconcile_library([task_id])
        elif action == 'connect_zotero':
            self.open_extension()
        elif action == 'choose_destination':
            card = self.task_list.cards.get(task_id)
            if card:
                card.details_toggle.setChecked(True)
            folder = Path(str(task.get('destination') or ''))
            if folder.is_absolute() and folder.is_dir():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        elif action == 'request' and re.fullmatch(r'[A-Za-z0-9]{1,40}',str(task.get('request_id',''))):
            QDesktopServices.openUrl(QUrl('https://www.ablesci.com/assist/detail?id='+task['request_id']))
        elif action == 'item' and re.fullmatch(r'[A-Z0-9]{8}',str(task.get('item_key',''))):
            QDesktopServices.openUrl(QUrl('zotero://select/library/items/'+task['item_key']))

    def open_extension(self):
        path = Path(sys.executable).parent if getattr(sys,'frozen',False) else SOURCE/'zotero-extension'
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def copy_mcp(self):
        command = self.engine_command()
        value = dict(mcpServers={'wenxianqiao':dict(command=command[0],args=command[1:]+['mcp',str(self.root/'control.sock')])})
        QApplication.clipboard().setText(json.dumps(value,ensure_ascii=False,indent=2))
        self.notice('已复制本机 MCP 配置，不含密码或密钥。')

    def engine_finished(self, code, _status):
        self.read_output()
        self.read_error()
        self.finished = True
        self.engine_exit_code = code
        self.idle = self.logged_in = False
        self.pending.clear()
        self.pending_provider_config = None
        self.lifecycle('engine_exited', exit_code=code, crashed=_status == QProcess.CrashExit,
                       error_type=self.engine_error, source='explicit_exit' if self.closing else 'unexpected_exit')
        self.refresh_controls()
        if self.closing:
            self.close()
        else:
            self.help_status.setText('后台已断开')
            self.notice(f'后台异常退出（{code}）；请重新打开软件。诊断已保存，不会自动重发上传。')

    def closeEvent(self, event):
        if not self.closing:
            self.celebration.reset()
            try:
                self.persist_window_preferences()
            except Exception:
                self.notice('界面配置保存失败。')
            if not self.isolated_mode:
                event.ignore()
                if self.tray and self.tray.isVisible():
                    self.hide()
                else:
                    self.showMinimized()
                return
        if not self.finished:
            if not self.closing:
                self.send({'action':'shutdown','source':'ui_close'})
                self.process.closeWriteChannel()
                self.closing = True
                self.notice('正在安全退出，等待当前网络写入收尾；不会强杀进程。')
                self.centralWidget().setEnabled(False)
            event.ignore()
        else:
            self.instance_lock.close()
            if self.tray:
                self.tray.hide()
            event.accept()
            if not self.isolated_mode:
                QTimer.singleShot(0,QApplication.instance().quit)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--data-dir',type=Path)
    parser.add_argument('--smoke',action='store_true')
    parser.add_argument('--preview-dir',type=Path)
    parser.add_argument('--ui-fixture',type=Path)
    args = parser.parse_args()
    if (args.smoke or args.preview_dir) and not args.data_dir:
        parser.error('Isolated --data-dir is required for smoke/preview.')
    if args.ui_fixture and not args.preview_dir:
        parser.error('--ui-fixture is only available in isolated preview mode.')
    app = QApplication(sys.argv[:1])
    apply_theme(app)
    try:
        window = Window(args.data_dir or data_root(),launch=not bool(args.preview_dir),
                        isolated=bool(args.smoke or args.preview_dir))
    except Exception as exc:
        QMessageBox.critical(None,'无法启动文献桥','数据目录可能正被另一个实例占用或权限异常：'+type(exc).__name__)
        return 2
    window.show()
    if args.preview_dir:
        args.preview_dir.mkdir(parents=True,exist_ok=True)
        def capture():
            from layout_audit import sidebar_report, request_report, settings_report
            surface_checks={}
            # Deterministic previews only: do not capture a half-faded title.
            window.reduce_motion.setChecked(True)
            window.handle_event(dict(type='snapshot',counts={'uploaded':1032,'posting_uncertain':2},run_attempts=5,jobs=[
                dict(id='DEMO1',title='示例：已上传的开放获取论文',doi='10.0000/demo-one',state='uploaded',acceptance='not_verified'),
                dict(id='DEMO2',title='示例：许可信息尚不完整',doi='10.0000/demo-two',state='license_metadata_missing',acceptance='not_verified'),
                dict(id='DEMO3',title='示例：已有其他用户应助',doi='10.0000/demo-three',state='skip_answered',acceptance='not_verified')]))
            event = dict(type='library_tasks',filter='all',page=0,filtered_total=3,
                counts=dict(all=3,complete=1,waiting=1,review=1),tasks=[
                    dict(id='done',title='示例：论文已导入指定分类',doi='10.0000/demo-0',state='complete',item_key='ITEMKEY1'),
                    dict(id='wait',title='示例：等待科研通全文',doi='10.0000/demo-1',state='awaiting_pdf',request_id='REQ123'),
                    dict(id='review',title='示例：预算上限待核对',doi='10.0000/demo-2',state='review',reason='request_point_cap_exceeded')])
            if args.ui_fixture:
                fixture = json.loads(args.ui_fixture.read_text(encoding='utf-8'))
                if fixture.get('synthetic_only') is not True or fixture.get('schema_version') != 1:
                    app.exit(4)
                    return
                event = fixture['library_tasks']
                window.destination.setText('/Users/example/Downloads')
            window.handle_event(event)
            for index,name in enumerate(('help','request','settings')):
                window.navigate(index)
                app.processEvents()
                (window.settings_dialog if index == 2 else window).grab().save(str(args.preview_dir/(name+'.png')))
                if index == 1:
                    surface_checks['request_standard']=request_report(window)
                if index == 2:
                    surface_checks['provider_settings']=settings_report(window)
            window.navigate(1)
            window.resize(*CONTRACT['minimum_client_size'])
            app.processEvents()
            window.grab().save(str(args.preview_dir/'request-small.png'))
            surface_checks['request_compact']=request_report(window)
            window.toggle_policy()
            app.processEvents()
            surface_checks['request_options']=request_report(window)
            # Both appearances at compact/standard/tall sizes, with the same
            # synthetic data. This also runs in the native Windows preview job.
            window.navigate(0)
            for mode in ('light','dark'):
                window.appearance.setCurrentIndex(window.appearance.findData(mode))
                for size_name,size in (('compact',CONTRACT['minimum_client_size']),
                                       ('standard',CONTRACT['standard_client_size']),('tall',[1280,1100])):
                    window.resize(*size)
                    app.processEvents()
                    window.grab().save(str(args.preview_dir/f'sidebar-{mode}-{size_name}.png'))
                    surface_checks[f'sidebar_{mode}_{size_name}']=sidebar_report(window)['checks']
                window.navigate(1)
                window.resize(*CONTRACT['standard_client_size'])
                app.processEvents()
                window.grab().save(str(args.preview_dir/f'request-{mode}.png'))
                surface_checks[f'request_{mode}']=request_report(window)
                window.navigate(0)
                # Deterministic synthetic animation sample; never emits a worker
                # command. Normal UI/OS reduced-motion behavior remains unchanged.
                window.reduce_motion.setChecked(False)
                window.resize(*CONTRACT['standard_client_size'])
                app.processEvents()
                window.handle_event(dict(type='log',event=dict(stage='upload_acknowledged',request_id='PREVIEW-'+mode)))
                if window.celebration.bursts:
                    window.celebration.bursts=[time.monotonic()-2.0]
                    window.celebration.update()
                    app.processEvents()
                    window.grab().save(str(args.preview_dir/f'celebration-{mode}.png'))
                window.celebration.reset()
                window.reduce_motion.setChecked(True)
            window.appearance.setCurrentIndex(window.appearance.findData('light'))
            window.resize(*CONTRACT['minimum_client_size'])
            app.processEvents()
            report = sidebar_report(window)
            report['surfaces']=surface_checks
            report['checks']['request_and_modal_fit']=all(all(checks.values()) for checks in surface_checks.values())
            save_private_json(args.preview_dir/'layout-report.json',report)
            window.close()
            if not all(report['checks'].values()) or report['window_size'] != CONTRACT['minimum_client_size']:
                app.exit(4)
        QTimer.singleShot(200,capture)
    if args.smoke:
        started = time.monotonic()
        smoke_timer = QTimer(window)
        def smoke_check():
            if window.saw_idle or window.finished or time.monotonic()-started > 20:
                smoke_timer.stop()
                window.close()
        smoke_timer.timeout.connect(smoke_check)
        smoke_timer.start(100)
    result = app.exec()
    if args.smoke:
        checks = dict(engine_ready=window.saw_idle,engine_clean_exit=window.engine_exit_code == 0,
                      no_auto_help=not window.logged_in,version_visible=VERSION in window.version_label.text())
        save_private_json(args.data_dir/'gui-smoke-report.json',dict(version=VERSION,engine_version=ENGINE_VERSION,
            checks=checks,seconds=round(time.monotonic()-started,3)))
        if not all(checks.values()):
            return 3
    return result


if __name__ == '__main__':
    raise SystemExit(main())
