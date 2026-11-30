"""Headless UI tests with synthetic task events, no app account or Zotero access."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit, QDialog, QTableView, QSpinBox
from PySide6.QtGui import QPalette, QImage
from PySide6.QtCore import QProcess, Qt, QRect, QEvent
from app import Window, Records, VERSION, ENGINE_VERSION, label
from product_contract import CONTRACT, DEFAULTS, STATE_LABELS, LABELS
from theme import COLORS, PALETTE, STYLE_TEMPLATE, apply_theme, theme_colors

QT = QApplication.instance() or QApplication([])
apply_theme(QT)


def contrast(first, second):
    def luminance(value):
        channels = [int(value[i:i+2],16)/255 for i in (1,3,5)]
        linear = [v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in channels]
        return sum(a*b for a,b in zip(linear,(.2126,.7152,.0722)))
    values = sorted((luminance(first),luminance(second)))
    return (values[1]+.05)/(values[0]+.05)


class UITests(unittest.TestCase):
    def test_upload_confetti_only_confirmed_new_uploads_and_no_commands(self):
        from celebration import PROFILE
        self.window.send.reset_mock()
        with patch('app.system_motion',return_value=True):
            def log(stage,ident,result=None,scope=None):
                self.window.handle_event(dict(type='log',scope=scope,event=dict(stage=stage,request_id=ident,result=result)))
            self.window.handle_event(dict(type='state',state='running',account='DEMO',logged_in=True))
            self.window.handle_event(dict(type='snapshot',jobs=[dict(id='OLD',state='uploaded')]))
            for stage in ('upload_acknowledged','upload_readback'):
                log(stage,'OLD','uploaded')
            log('upload_readback','HISTORICAL','uploaded')
            log('upload_acknowledged','PERSONAL',scope='request')
            log('storage_response_uncertain','PENDING')
            log('pdf_result','PDF','ready')
            self.assertFalse(self.window.celebration.timer.isActive())
            log('upload_acknowledged','NEW')
            self.assertEqual(len(self.window.celebration.bursts),1)
            log('upload_acknowledged','NEW')
            log('upload_readback','NEW','uploaded')
            self.assertEqual(len(self.window.celebration.bursts),1)
            log('upload_readback','PENDING','uploaded')
            self.assertEqual(len(self.window.celebration.bursts),2)
            self.window.celebration.bursts = [time.monotonic()-6]
            self.window.celebration.advance()
            self.assertFalse(self.window.celebration.timer.isActive())
            self.assertTrue(self.window.celebration.isHidden())
            for i in range(10):
                log('upload_acknowledged',f'NEW-{i}')
            self.assertEqual(len(self.window.celebration.bursts),PROFILE['max_bursts'])
            self.assertTrue(self.window.celebration.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.window.send.assert_not_called()

    def test_confetti_respects_reduced_motion_and_does_not_replay(self):
        def upload(ident):
            self.window.handle_event(dict(type='log',event=dict(stage='upload_acknowledged',request_id=ident)))
        with patch('app.system_motion',return_value=True):
            self.window.reduce_motion.setChecked(True)
            upload('MUTED')
            self.assertFalse(self.window.celebration.timer.isActive())
            self.window.reduce_motion.setChecked(False)
            upload('MUTED')
            self.assertFalse(self.window.celebration.timer.isActive())
            upload('NEW')
            self.assertTrue(self.window.celebration.timer.isActive())
            self.window.reduce_motion.setChecked(True)
            self.assertFalse(self.window.celebration.timer.isActive())
        self.window.reduce_motion.setChecked(False)
        with patch('app.system_motion',return_value=False):
            upload('OS-MUTED')
            self.assertFalse(self.window.celebration.timer.isActive())

    def test_celebration_account_and_snapshot_gates(self):
        from celebration import UploadCelebrationGate
        gate = UploadCelebrationGate()
        event = dict(stage='upload_acknowledged',request_id='ONE')
        gate.observe_account('A')
        self.assertTrue(gate.confirmed(event))
        gate.observe_account('')
        gate.observe_account('A')
        self.assertFalse(gate.confirmed(event))
        gate.observe_account('B')
        self.assertTrue(gate.confirmed(event))
        gate.observe_snapshot([dict(id='RESTORED',state='posting_uncertain')])
        self.assertTrue(gate.confirmed(dict(stage='upload_readback',request_id='RESTORED',result='uploaded')))
        self.assertFalse(gate.confirmed(dict(stage='upload_acknowledged',request_id='')))

    def test_confetti_fills_records_only_and_tracks_resizes(self):
        from celebration import PROFILE, particle_pose
        self.window.handle_event(dict(type='snapshot',jobs=[dict(id='NEW',state='ready')]))
        with patch('app.system_motion',return_value=True):
            self.window.handle_event(dict(type='log',event=dict(stage='upload_acknowledged',request_id='NEW')))
            for size in (CONTRACT['minimum_client_size'],CONTRACT['standard_client_size']):
                self.window.resize(*size)
                QT.processEvents()
                self.assertIs(self.window.celebration.parentWidget(),self.window.help_table)
                self.assertEqual(self.window.celebration.geometry(),self.window.help_table.rect())
                self.assertGreater(self.window.celebration.width(),500)
                self.assertGreater(self.window.celebration.height(),200)
            for t in (.1,.4,.85):
                poses=[particle_pose(i,t,1000,600) for i in range(PROFILE['particles'])]
                occupied={(int(x/250),int(y/150)) for x,y,_,_ in poses if 0<=x<1000 and 0<=y<600}
                self.assertEqual(len(occupied),16,'particles must cover every work-area quadrant')
            self.window.navigate(1)
            QT.processEvents()
            self.assertFalse(self.window.celebration.timer.isActive())
            self.window.navigate(0)
            self.assertFalse(self.window.celebration.timer.isActive())

    def test_confetti_lasts_five_seconds_without_delaying_input(self):
        from PySide6.QtTest import QTest
        from celebration import PROFILE
        self.assertEqual(PROFILE['duration_ms'],5000)
        with patch('app.system_motion',return_value=True):
            self.window.celebration.burst()
            QTest.qWait(1100)
            self.assertTrue(self.window.celebration.timer.isActive())
            self.window.minutes.setValue(27)
            self.assertEqual(self.window.minutes.value(),27)
            # At 4.5 seconds it remains visible, and expires on the next frame
            # after 5 seconds. Advancing the clock avoids slow suite-wide waits.
            self.window.celebration.bursts=[time.monotonic()-4.5]
            self.window.celebration.advance()
            self.assertTrue(self.window.celebration.timer.isActive())
            self.window.celebration.bursts=[time.monotonic()-5.05]
            self.window.celebration.advance()
            self.assertFalse(self.window.celebration.timer.isActive())

    def test_ready_header_is_plain_text_in_both_themes(self):
        for mode in ('light','dark'):
            self.window.appearance.setCurrentIndex(self.window.appearance.findData(mode))
            self.window.handle_event(dict(type='state',state='ready',account='DEMO',logged_in=True))
            self.assertEqual(self.window.help_status.text(),'等待启动应助')
            self.assertEqual(self.window.help_status.objectName(),'workbenchStatus')
            self.assertIn('background: transparent',self.window.help_status.styleSheet())
            self.assertIn('border: 0',self.window.help_status.styleSheet())

    def test_request_form_never_overlaps_or_pushes_task_actions_below_viewport(self):
        from layout_audit import request_report
        self.window.navigate(1)
        self.window.resize(*CONTRACT['minimum_client_size'])
        for _ in range(2):
            QT.processEvents()
            self.assertTrue(all(request_report(self.window).values()),str(request_report(self.window)))
            self.window.toggle_policy()

    def test_idle_relogin_preserves_interrupted_round_in_workbench_header(self):
        outcome=dict(state='help_interrupted',reason='site_tls_certificate_error',elapsed_seconds=18958)
        self.window.handle_event(dict(type='state',state='ready',logged_in=True,account='DEMO',last_run=outcome))
        self.assertIn('应助已中断',self.window.help_status.text())
        self.assertIn('证书验证失败',self.window.help_status.text())
        self.assertTrue(self.window.logged_in)
        self.window.handle_event(dict(type='state',state='running',logged_in=True,account='DEMO'))
        self.assertEqual(self.window.help_status.text(),'正在应助')

    def test_destination_segments_match_mac_width_and_selection(self):
        self.window.navigate(1)
        QT.processEvents()
        local,zotero=self.window.destination_buttons
        self.assertEqual(local.parentWidget().width(),300)
        self.assertTrue(zotero.isChecked())
        self.assertFalse(local.isChecked())
        local.click()
        QT.processEvents()
        self.assertTrue(local.isChecked())
        self.assertFalse(zotero.isChecked())
        zotero.click()
        QT.processEvents()
        self.assertTrue(zotero.isChecked())
        self.assertFalse(local.isChecked())

    def test_all_sidebar_controls_fully_visible_without_scrolling(self):
        from layout_audit import sidebar_report
        minimum=tuple(CONTRACT['minimum_client_size'])
        for width,height in (minimum,(1100,780),(1280,800)):
            self.window.resize(width,height)
            QT.processEvents()
            report=sidebar_report(self.window)
            # A native Windows desktop may clamp larger requested windows to its
            # available screen (the CI desktop is smaller than 1240x880). Audit
            # every control in the actual viewport, and enforce the exact minimum.
            if (width,height)==minimum:
                self.assertEqual(report['window_size'],[width,height])
            else:
                self.assertGreaterEqual(report['window_size'][0],minimum[0])
                self.assertGreaterEqual(report['window_size'][1],minimum[1])
                self.assertLessEqual(report['window_size'][0],width)
                self.assertLessEqual(report['window_size'][1],height)
            self.assertTrue(all(report['checks'].values()),str(report))

    def test_invitation_screen_and_activation_state(self):
        self.assertFalse(self.window.invitation_active)
        self.assertTrue(self.window.invitation_button.isVisible())
        self.window.handle_event(dict(type='invitation_status',active=False,reason='invitation_required'))
        self.assertIn('邀请码',self.window.invitation_status.text())
        self.window.handle_event(dict(type='invitation_status',active=True))
        self.assertTrue(self.window.invitation_active)
        self.assertEqual(self.window.invitation_button.text(),'已激活')
        self.window.handle_event(dict(type='invitation_admin',operation='invitation_create',
                                      code='WQ-'+'a'*32,id='b'*32,expires_at=2000000000))
        self.assertEqual(self.window.generated_invitation.text(),'WQ-'+'a'*32)
        self.assertNotIn('WQ-'+'a'*32,self.window.invitation_list.toPlainText())

    def test_stats_use_full_account_ledger_not_visible_rows(self):
        event=dict(type='snapshot',jobs=[dict(id='X',state='uploaded')],
                   counts={'uploaded':1032,'posting_uncertain':8,'skip_answered':90},run_attempts=5)
        for _ in range(3):
            self.window.handle_event(event)
            self.assertEqual(self.window.help_stats.text(),'累计已上传 1,032 篇 · 本轮尝试 5 次')
        self.assertIn('不是网站全部历史',self.window.help_stats.toolTip())

    def test_stats_missing_invalid_zero_and_account_switch(self):
        for uploaded in (-1,'123',None,True):
            self.window.handle_event(dict(type='snapshot',counts={'uploaded':uploaded}))
            self.assertEqual(self.window.help_stats.text(),'累计已上传 — 篇 · 本轮尝试 — 次')
        self.window.handle_event(dict(type='snapshot',counts={},run_attempts=0))
        self.assertEqual(self.window.help_stats.text(),'累计已上传 0 篇 · 本轮尝试 0 次')
        for state in ('signed_out','signing_in'):
            self.window.handle_event(dict(type='snapshot',counts={'uploaded':5},run_attempts=2))
            self.window.handle_event(dict(type='state',state=state,logged_in=False))
            self.assertEqual(self.window.help_stats.text(),'累计已上传 — 篇 · 本轮尝试 — 次')
        self.window.handle_event(dict(type='state',state='ready',logged_in=True,account='synthetic'))
        self.window.handle_event(dict(type='snapshot',counts={'uploaded':1},run_attempts=0))
        self.assertIn('累计已上传 1 篇',self.window.help_stats.text())

    def test_chinese_status_keeps_paper_title_doi_and_diagnostic_tooltip(self):
        model=Records([('title','论文'),('doi','DOI'),('state','状态')])
        model.replace([dict(title='Original English title',doi='10.1234/Test',state='skip_answered')])
        self.assertEqual(model.data(model.index(0,0)),'Original English title')
        self.assertEqual(model.data(model.index(0,1)),'10.1234/Test')
        self.assertEqual(model.data(model.index(0,2)),'已有应助')
        self.assertIn('skip_answered',model.data(model.index(0,2),Qt.ToolTipRole))

    def test_log_detail_switch_bounded_and_presentation_only(self):
        self.window.help_log.show()
        for _ in range(350):
            self.window.handle_event(dict(type='log',event=dict(stage='pdf_result',result='skip_answered')))
        self.window.handle_event(dict(type='log',event=dict(stage='site_response',seconds=2.1)))
        self.assertEqual(len(self.window.logs[0]),300)
        self.assertEqual(len(self.window.technical_logs[0]),300)
        self.window.render_logs()
        self.assertNotIn('skip_answered',self.window.help_log.toPlainText())
        self.assertIn('已有应助',self.window.help_log.toPlainText())
        self.window.send.reset_mock()
        self.window.log_details[0].setChecked(True)
        self.assertIn('site_response',self.window.help_log.toPlainText())
        self.window.log_details[0].setChecked(False)
        self.assertNotIn('site_response',self.window.help_log.toPlainText())
        self.window.send.assert_not_called()

    def test_run_controls_and_navigation_stay_visible_at_minimum_size(self):
        self.window.resize(*CONTRACT['minimum_client_size'])
        QT.processEvents()
        for widget in [self.window.start_button,self.window.stop_button,self.window.version_label,*self.window.nav_buttons]:
            point=widget.mapTo(self.window,widget.rect().center())
            self.assertTrue(self.window.rect().contains(point))
            self.assertTrue(widget.isVisible())

    def test_exit_and_late_idle_never_reenable_dead_engine(self):
        self.window.idle=self.window.logged_in=self.window.configured=True
        self.window.engine_finished(74,QProcess.NormalExit)
        self.window.handle_event(dict(type='idle'))
        self.assertFalse(self.window.start_button.isEnabled())
        self.assertFalse(self.window.submit_button.isEnabled())
        self.assertFalse(self.window.stop_button.isEnabled())

    def test_stderr_keeps_only_error_type_not_secrets(self):
        with patch.object(self.window.process,'readAllStandardError',return_value=b'OSError: [WinError 109] https://x/?key=secret-token\n'):
            self.window.read_error()
        raw=(Path(self.tmp.name)/'windows-lifecycle.jsonl').read_text()
        self.assertIn('OSError',raw)
        self.assertNotIn('secret-token',raw)
        self.assertNotIn('https',raw)

    def test_state_names_minutes_and_stop_source(self):
        self.assertEqual(label('not_verified'),'采纳尚未核实')
        self.window.minutes.setValue(15)
        self.window.start_help()
        self.assertEqual(self.window.send.call_args.args[0]['hours'],.25)
        self.window.stop_button.setEnabled(True)
        self.window.stop_button.click()
        self.assertEqual(self.window.send.call_args.args[0],dict(action='stop',source='ui_stop'))

    def test_run_numbers_have_large_steps_editable_values_and_original_ranges(self):
        from PySide6.QtTest import QTest
        self.window.resize(*CONTRACT['minimum_client_size'])
        self.window.send.reset_mock()
        for name,maximum in (('minutes',10080),('upload_cap',10000)):
            field=getattr(self.window,name)
            decrease=getattr(self.window,name+'_decrease')
            increase=getattr(self.window,name+'_increase')
            self.assertEqual((field.minimum(),field.maximum()),(1,maximum))
            self.assertEqual(field.buttonSymbols(),QSpinBox.NoButtons)
            self.assertEqual((decrease.text(),increase.text()),('−','+'))
            for control in (decrease,increase):
                self.assertGreaterEqual(control.width(),28)
                self.assertGreaterEqual(control.height(),30)
                self.assertTrue(control.accessibleName())
                control.setFocus()
                QT.processEvents()
                self.assertGreaterEqual(control.width(),28)
                self.assertGreaterEqual(control.height(),30)
            field.setValue(10)
            increase.click()
            self.assertEqual(field.value(),11)
            decrease.click()
            self.assertEqual(field.value(),10)
            field.setFocus()
            QTest.keyClick(field,Qt.Key_Up)
            self.assertEqual(field.value(),11)
            QTest.keyClick(field,Qt.Key_Down)
            self.assertEqual(field.value(),10)
            field.lineEdit().selectAll()
            QTest.keyClicks(field,'125')
            QTest.keyClick(field,Qt.Key_Return)
            self.assertEqual(field.value(),125)
            field.setValue(maximum)
            QT.processEvents()
            self.assertFalse(increase.isEnabled())
            increase.click()
            self.assertEqual(field.value(),maximum)
            self.assertGreaterEqual(field.lineEdit().contentsRect().width(),
                field.fontMetrics().horizontalAdvance(str(maximum)))
            field.setValue(1)
            self.assertFalse(decrease.isEnabled())
            decrease.click()
            self.assertEqual(field.value(),1)
        self.window.send.assert_not_called()

    def test_motion_can_be_disabled_and_navigation_selected(self):
        self.window.reduce_motion.setChecked(True)
        self.window.navigate(1)
        self.assertTrue(self.window.nav_buttons[1].isChecked())
        self.assertFalse(self.window.nav_buttons[0].isChecked())
        self.assertEqual(self.window.header_effect.opacity(),1)

    def test_status_palette_contrast(self):
        for ink,surface in PALETTE.values():
            self.assertGreaterEqual(contrast(ink,surface),4.5)

    def test_warm_theme_text_and_focus_contrast(self):
        for ink,surface in [('ink','canvas'),('muted','surface'),('muted','subtle'),
                            ('side_ink','side'),('side_ink','side_hover'),('side_muted','side'),
                            ('ink','accent'),('ink','accent_hover'),('ink','accent_pressed'),
                            ('disabled_ink','disabled_surface')]:
            with self.subTest(ink=ink,surface=surface):
                self.assertGreaterEqual(contrast(COLORS[ink],COLORS[surface]),4.5)
        for border,surface in [('focus','surface'),('focus','canvas'),('focus','side'),('border','surface')]:
            with self.subTest(border=border,surface=surface):
                self.assertGreaterEqual(contrast(COLORS[border],COLORS[surface]),3)

    def test_warm_action_text_uses_shared_ink_in_both_themes(self):
        for mode in ('light','dark'):
            colors=theme_colors(mode)
            stylesheet=STYLE_TEMPLATE.substitute(colors)
            for ink,surface in (('accent_ink','accent'),('accent_ink','accent_hover'),
                                ('accent_ink','accent_pressed'),('active_ink','active_surface'),
                                ('disabled_ink','disabled_surface')):
                with self.subTest(mode=mode,ink=ink,surface=surface):
                    self.assertGreaterEqual(contrast(colors[ink],colors[surface]),4.5)
            self.assertIn(f'background: {colors["accent"]}; color: {colors["accent_ink"]}',stylesheet)
            self.assertIn(f'color: {colors["active_ink"]}; background: {colors["active_surface"]}',stylesheet)

    def test_placeholder_color_is_opaque_and_readable_after_qss(self):
        # Qt's default placeholder is translucent; application palette alone is insufficient.
        for widget in self.window.findChildren(QLineEdit)+self.window.findChildren(QPlainTextEdit):
            widget.ensurePolished()
            color=widget.palette().color(QPalette.Active,QPalette.PlaceholderText)
            self.assertEqual(color.alpha(),255)
            self.assertGreaterEqual(contrast(color.name(),COLORS['surface']),4.5)

    def test_sidebar_palette_has_readable_light_and_dark_states(self):
        for mode in ('light','dark'):
            colors=theme_colors(mode)
            for text,surface in (('side_ink','side'),('side_muted','side'),
                                 ('side_ink','side_raised'),('side_ink','side_hover'),
                                 ('side_selected_ink','side_selection')):
                with self.subTest(mode=mode,text=text,surface=surface):
                    self.assertGreaterEqual(contrast(colors[text],colors[surface]),4.5)
        self.assertEqual(theme_colors('system',True),theme_colors('dark'))
        self.assertEqual(theme_colors('system',False),theme_colors('light'))

    def test_sidebar_distributes_spare_height_in_both_modes(self):
        from layout_audit import sidebar_report
        gaps=[]
        for mode in ('light','dark'):
            self.window.appearance.setCurrentIndex(self.window.appearance.findData(mode))
            for height in (760,1000):
                self.window.resize(1280,height)
                QT.processEvents()
                report=sidebar_report(self.window)
                self.assertTrue(all(report['checks'].values()),report)
                # Last control stays anchored near the footer; extra height is
                # not concentrated between the run controls and navigation.
                def bottom(widget):
                    return widget.mapTo(self.window.sidebar,widget.rect().bottomLeft()).y()
                def top(widget):
                    return widget.mapTo(self.window.sidebar,widget.rect().topLeft()).y()
                gap=top(self.window.nav_buttons[0])-bottom(self.window.start_button)
                self.assertLess(gap,max(100,self.window.sidebar.height()*0.2))
                gaps.append((height,gap))
        self.window.appearance.setCurrentIndex(self.window.appearance.findData('light'))

    def test_appearance_switch_is_presentation_only_and_saved(self):
        self.window.minutes.setValue(37)
        self.window.send.reset_mock()
        for mode in ('dark','light','system'):
            self.window.appearance.setCurrentIndex(self.window.appearance.findData(mode))
            QT.processEvents()
            self.assertEqual(self.window.minutes.value(),37)
        self.window.send.assert_not_called()
        self.window.appearance.setCurrentIndex(self.window.appearance.findData('dark'))
        self.window.close()
        import json
        saved=json.loads(self.window.prefs_path.read_text())
        self.assertEqual(saved['appearance'],'dark')
        # A separate isolated window proves preference restoration, not only writing.
        restored=Window(Path(self.tmp.name),launch=False)
        self.assertEqual(restored.appearance.currentData(),'dark')
        restored.close()

    def test_help_table_omits_unreliable_acceptance_without_changing_tasks(self):
        self.assertEqual([key for key,_ in self.window.help_model.fields],CONTRACT['layout']['help_table_columns'])
        self.assertIn(('acceptance','待采纳'),__import__('app').FILTERS)

    def test_windows_book_icon_and_installer_ico_use_same_warm_asset(self):
        from brand_icon import render_brand_image, asset_path
        original=QImage(str(asset_path()))
        for size in (32,256):
            image=render_brand_image(size)
            self.assertFalse(image.isNull())
            self.assertEqual(image,original.scaled(size,size,Qt.IgnoreAspectRatio,Qt.SmoothTransformation))
            self.assertTrue(image.hasAlphaChannel())
            self.assertEqual(image.pixelColor(0,0).alpha(),0)
        target=Path(self.tmp.name)/'warm.ico'
        self.assertTrue(render_brand_image().save(str(target),'ICO'))
        image=QImage(str(target))
        self.assertFalse(image.isNull())
        self.assertEqual(image.width(),256)

    def test_theme_switches_preserve_operational_fields(self):
        self.window.minutes.setValue(37)
        self.window.paper_cap.setValue(110)
        self.window.dois.setPlainText('10.0000/fixture')
        self.window.send.reset_mock()
        for index in (1,2,0):
            self.window.navigate(index)
        self.assertEqual(self.window.minutes.value(),37)
        self.assertEqual(self.window.paper_cap.value(),110)
        self.assertEqual(self.window.dois.toPlainText(),'10.0000/fixture')
        actions=[call.args[0]['action'] for call in self.window.send.call_args_list]
        self.assertFalse(set(actions)&{'start','library_submit','stop','shutdown'})

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.window = Window(Path(self.tmp.name),launch=False)
        self.window.appearance.setCurrentIndex(self.window.appearance.findData('light'))
        self.window.send = Mock(return_value=True)
        self.window.show()
        QT.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        QT.sendPostedEvents(None,QEvent.DeferredDelete)
        QT.processEvents()
        self.tmp.cleanup()

    def test_defaults_and_budget_boundary(self):
        self.assertEqual(self.window.policy(),dict(reward=10,point_cap=120,batch_cap=200,
            wait_minutes=5,fast=True,auto_reward=True,enable_request=True))
        self.window.paper_cap.setValue(1000)
        self.assertEqual(self.window.paper_cap.value(),120)
        self.assertFalse(self.window.unverified.isChecked())
        self.assertTrue(self.window.ai.isChecked())

    def test_checkin_uses_visible_preference_on_login_and_restore(self):
        self.assertTrue(self.window.auto_checkin.isChecked())
        self.window.username.setText('synthetic@example.org')
        self.window.password.setText('synthetic-only')
        self.window.login()
        self.assertTrue(self.window.send.call_args.args[0]['auto_checkin'])
        self.window.auto_checkin.setChecked(False)
        self.window.credentials={'login':{'session':[]}}
        self.window.login()
        self.assertFalse(self.window.send.call_args.args[0]['auto_checkin'])
        self.window.credentials={'login':{'session':[{'synthetic':True}]}}
        self.window.restore_login()
        self.assertFalse(self.window.send.call_args.args[0]['auto_checkin'])

    def test_saved_credentials_follow_confirmed_expiry_and_survive_field_edits(self):
        w=self.window
        w.remember_login.setChecked(True)
        w.credentials={'login':dict(session=[{'fixture':True}],username='fixture-user',password='fixture-password')}
        w.handle_event(dict(type='idle'))
        cmd=w.send.call_args.args[0]
        self.assertNotIn('password',cmd)
        self.assertEqual(cmd['recovery_password'],'fixture-password')
        w.password.setText('unsubmitted-edit')
        w.handle_event(dict(type='state',state='needs_review',reason='login_required'))
        w.handle_event(dict(type='idle'))
        self.assertEqual(w.send.call_args.args[0]['password'],'fixture-password')
        w.handle_event(dict(type='saved_session',session=[{'fresh':True}]))
        self.assertEqual(w.credentials['login']['password'],'fixture-password')
        w.send.reset_mock()
        w.handle_event(dict(type='state',state='needs_review',reason='login_credentials_rejected'))
        w.handle_event(dict(type='idle'))
        w.send.assert_not_called()

    def test_free_only_ai_does_not_require_site_login(self):
        self.window.configured=True
        self.window.logged_in=False
        self.window.enable_request.setChecked(False)
        self.window.sync_mcp()
        self.assertTrue(self.window.send.call_args.args[0]['enabled'])
        self.window.enable_request.setChecked(True)
        self.window.sync_mcp()
        self.assertFalse(self.window.send.call_args.args[0]['enabled'])

    def test_upgrade_preserves_explicit_preferences_and_never_restores_upload_permission(self):
        self.window.prefs={'batch_cap':500,'auto_checkin':False,'ai':False,'minutes':37,
                           'upload_cap':19,'unverified_sharing':True}
        self.window.restore_fields()
        self.assertEqual(self.window.batch_cap.value(),500)
        self.assertFalse(self.window.auto_checkin.isChecked())
        self.assertFalse(self.window.ai.isChecked())
        self.assertEqual(self.window.minutes.value(),37)
        self.assertEqual(self.window.upload_cap.value(),19)
        self.assertFalse(self.window.unverified.isChecked())

    def test_display_state_is_common_contract(self):
        for key,value in STATE_LABELS.items():
            self.assertEqual(label(key),value)

    def test_filter_is_read_only(self):
        self.window.filters.setCurrentIndex(self.window.filters.findData('missing_pdf'))
        self.assertEqual(self.window.send.call_args.args[0],dict(action='library_view',filter='missing_pdf',page=0))

    def test_explicit_zotero_selection(self):
        self.window.configured = False
        self.assertEqual(self.window.destination_mode.currentData(),'zotero')
        self.window.handle_event(dict(type='zotero_targets',targets=[dict(key='ABCD1234',name='测试分类')],version='9'))
        self.assertIsNone(self.window.collections.currentData())
        self.window.send.reset_mock()
        self.window.submit()
        self.window.send.assert_not_called()
        self.window.collections.setCurrentIndex(0)
        self.window.dois.setPlainText('10.1234/test')
        self.window.submit()
        command = self.window.send.call_args.args[0]
        self.assertEqual(command['destination_mode'],'zotero')
        self.assertEqual(command['zotero_collection'],'ABCD1234')

    def test_missing_zotero_extension_offers_explicit_local_fallback_without_submit(self):
        self.window.configured = True
        self.window.navigate(1)
        self.window.destination_mode.setCurrentIndex(1)
        original = '10.1234/test\nhttps://papers.ssrn.com/sol3/papers.cfm?abstract_id=1234567'
        self.window.dois.setPlainText(original)
        self.window.paper_cap.setValue(100)
        self.window.batch_cap.setValue(180)
        policy = self.window.policy()
        self.window.send.reset_mock()
        self.window.handle_event(dict(type='library_error',reason='zotero_extension_required'))
        self.assertEqual(self.window.destination_mode.currentData(),'zotero')
        self.assertTrue(self.window.zotero_local_fallback.isVisible())
        self.window.send.assert_not_called()
        self.window.zotero_local_fallback.click()
        self.assertEqual(self.window.destination_mode.currentData(),'local')
        self.assertEqual(self.window.dois.toPlainText(),original)
        self.assertEqual(self.window.policy(),policy)
        self.assertEqual(self.window.request_status.text(),LABELS['local_fallback_notice'])
        self.assertFalse(self.window.zotero_local_fallback.isVisible())
        self.window.send.assert_not_called()
        self.window.submit()
        command = self.window.send.call_args.args[0]
        self.assertEqual(command['destination_mode'],'local')
        self.assertEqual(command['dois'],original)
        self.assertEqual(command['point_cap'],100)
        self.assertEqual(command['batch_cap'],180)

    def test_partial_submission_reports_rejected_input_numbers_and_preserves_input(self):
        original = '10.1234/test\nhttps://journal.example/article/123'
        self.window.dois.setPlainText(original)
        self.window.handle_event(dict(type='library_submitted',task_ids=['A'],
            rejected_inputs=[dict(number=2,reason='input_url_unsupported')]))
        self.assertIn('已加入 1 条',self.window.request_status.text())
        self.assertIn('第 2 条未加入',self.window.request_status.text())
        self.assertIn('普通网页',self.window.request_status.text())
        self.assertEqual(self.window.dois.toPlainText(),original)
        self.assertIn('SSRN',self.window.dois.placeholderText())
        self.assertIn('科研通求助原帖链接',self.window.dois.placeholderText())
        self.assertEqual(self.window.dois.toolTip(),LABELS['request_input_help'])

    def test_scoped_logs_and_no_idle_repaint(self):
        self.window.handle_event(dict(type='log',scope='request',event=dict(stage='download',request_id='ONE')))
        self.assertEqual(len(self.window.logs[0]),0)
        self.assertEqual(len(self.window.logs[1]),1)
        self.window.navigate(1)
        self.window.request_log.show()
        self.window.render_logs()
        self.window.request_log.setPlainText = Mock()
        self.window.render_logs()
        self.window.request_log.setPlainText.assert_not_called()

    def test_points_contract(self):
        self.window.handle_event(dict(type='points',field='current',ok=True,value=1234))
        self.assertIn('1234',self.window.account.text())

    def test_snapshot_is_bounded_and_fast(self):
        rows = [dict(id=str(i),doi=f'10.1234/{i}',title='Synthetic paper '+str(i),category='waiting') for i in range(100)]
        start = time.perf_counter()
        for _ in range(100):
            self.window.handle_event(dict(type='library_tasks',tasks=rows,counts={},filtered_total=100))
        self.assertLess(time.perf_counter()-start,1)
        self.assertEqual(self.window.task_model.rowCount(),100)

    def test_private_session_never_appears_in_logs(self):
        self.window.handle_event(dict(type='saved_session',session=[dict(value='synthetic-session')]))
        self.assertNotIn('synthetic-session',str(self.window.logs))

    def test_sidebar_can_restore(self):
        self.window.toggle_sidebar()
        self.assertFalse(self.window.sidebar.isVisible())
        self.assertTrue(self.window.toolbar.isVisible())
        self.window.toggle_sidebar()
        self.assertTrue(self.window.sidebar.isVisible())

    def test_version_is_visible_and_matches_installer(self):
        import build
        self.assertEqual(VERSION,build.VERSION)
        self.assertIn(VERSION,self.window.version_label.text())
        self.assertIn(ENGINE_VERSION,self.window.version_label.text())

    def test_title_search_deduplicates_clicks_and_ignores_stale_reply(self):
        self.window.title_query.setText('A synthetic title')
        self.window.search_titles()
        ident = self.window.title_request_id
        self.assertTrue(self.window.title_searching)
        self.assertEqual(self.window.send.call_args.args[0]['action'],'title_search')
        self.window.send.reset_mock()
        self.window.search_titles()
        self.window.send.assert_not_called()
        self.window.handle_event(dict(type='title_results',request_id='stale',results=[]))
        self.assertTrue(self.window.title_searching)
        self.window.handle_event(dict(type='title_results',request_id=ident,
            results=[dict(doi='10.1234/TEST',title='A synthetic title',authors='A',year='2026')],providers=[]))
        self.assertFalse(self.window.title_searching)
        self.window.title_cards.entries[0][1].click()
        self.assertEqual(self.window.dois.toPlainText(),'10.1234/test')
        self.window.send.assert_not_called()

    def test_title_doi_duplicate_and_batch_cap(self):
        self.window.title_model.replace([dict(doi='10.1234/TEST')])
        self.window.dois.setPlainText('https://doi.org/10.1234/test')
        self.window.add_title_doi('10.1234/TEST')
        self.assertEqual(len(self.window.doi_tokens()),1)
        self.window.dois.setPlainText('\n'.join(f'10.1234/{i}' for i in range(30)))
        self.window.add_title_doi('10.1234/TEST')
        self.assertEqual(len(self.window.doi_tokens()),30)
        self.assertNotIn('10.1234/test',self.window.doi_tokens())

    def test_title_timeout_restores_search_and_rejects_late_results(self):
        self.window.title_query.setText('A title')
        self.window.search_titles()
        ident = self.window.title_request_id
        self.window.title_timeout(ident)
        self.assertFalse(self.window.title_searching)
        self.assertTrue(self.window.title_search_button.isEnabled())
        self.window.handle_event(dict(type='title_results',request_id=ident,results=[dict(doi='10.1234/test')]))
        self.assertEqual(self.window.title_model.rowCount(),0)

    def test_log_prefers_chinese_summary(self):
        self.window.handle_event(dict(type='log',event=dict(stage='pdf_result',summary='渠道暂时冷却',reason='raw_evidence')))
        self.assertIn('渠道暂时冷却',self.window.logs[0][-1])
        self.assertNotIn('raw_evidence',self.window.logs[0][-1])

    def test_filter_ignores_stale_snapshot(self):
        self.window.filters.setCurrentIndex(self.window.filters.findData('missing_pdf'))
        self.window.handle_event(dict(type='library_tasks',filter='all',page=0,tasks=[dict(title='stale')]))
        self.assertEqual(self.window.task_model.rowCount(),0)
        self.window.handle_event(dict(type='library_tasks',filter='missing_pdf',page=0,tasks=[dict(title='current')]))
        self.assertEqual(self.window.task_model.rows[0]['title'],'current')

    def test_task_uses_shared_specific_state_not_filter_bucket(self):
        self.window.handle_event(dict(type='library_tasks',filter='all',page=0,
            tasks=[dict(id='test',title='fixture',category='acceptance',state='complete',
                        display_state='已导入，采纳需处理')]))
        model=self.window.task_model
        self.assertEqual(model.data(model.index(0,2)),'已导入，采纳需处理')

    def test_settings_are_modal_without_replacing_workbench(self):
        self.window.navigate(1)
        self.window.dois.setPlainText('10.1234/keep')
        self.window.send.reset_mock()
        self.window.navigate(2)
        QT.processEvents()
        self.assertIsInstance(self.window.settings_dialog,QDialog)
        self.assertEqual(self.window.settings_dialog.windowModality(),Qt.WindowModal)
        self.assertEqual(self.window.stack.count(),2)
        self.assertEqual(self.window.stack.currentIndex(),1)
        self.assertTrue(self.window.settings_dialog.isVisible())
        self.window.settings_dialog.reject()
        self.assertEqual(self.window.dois.toPlainText(),'10.1234/keep')
        self.window.send.assert_not_called()

    def test_cancel_settings_restores_draft_and_sends_nothing(self):
        self.window.provider_fields['SCANSCI_EMAIL'].setText('before@example.org')
        self.window.navigate(2)
        self.window.provider_fields['SCANSCI_EMAIL'].setText('after@example.org')
        self.window.provider_fields['CORE_API_KEY'].setText('synthetic-not-real')
        self.window.send.reset_mock()
        self.window.settings_dialog.reject()
        self.assertEqual(self.window.provider_fields['SCANSCI_EMAIL'].text(),'before@example.org')
        self.assertEqual(self.window.provider_fields['CORE_API_KEY'].text(),'')
        self.window.send.assert_not_called()

    def test_config_applies_once_closes_only_after_receipt(self):
        self.window.navigate(2)
        self.window.provider_fields['SCANSCI_EMAIL'].setText('test@example.org')
        self.window.send.reset_mock()
        self.window.apply_config()
        self.window.apply_config()
        self.assertEqual(self.window.send.call_count,1)
        self.assertTrue(self.window.settings_dialog.isVisible())
        self.window.settings_dialog.reject()
        self.assertTrue(self.window.settings_dialog.isVisible())
        self.assertFalse(self.window.credentials)
        self.window.handle_event(dict(type='configured'))
        self.assertFalse(self.window.settings_dialog.isVisible())
        self.assertIsNone(self.window.pending_provider_config)

    def test_config_error_preserves_draft_and_can_cancel(self):
        self.window.navigate(2)
        self.window.provider_fields['SCANSCI_EMAIL'].setText('test@example.org')
        self.window.apply_config()
        self.window.handle_event(dict(type='error',reason='worker_busy'))
        self.assertTrue(self.window.settings_dialog.isVisible())
        self.assertEqual(self.window.provider_fields['SCANSCI_EMAIL'].text(),'test@example.org')
        self.assertTrue(self.window.provider_error.text())
        self.assertFalse(self.window.credentials)
        self.window.settings_dialog.reject()
        self.assertFalse(self.window.settings_dialog.isVisible())

    def test_request_cards_show_reason_and_bind_actions_by_id(self):
        self.window.navigate(1)
        rows=[dict(id='A',title='<b>Plain title</b>',doi='10.1234/a',state='review',reason='identity_mismatch'),
              dict(id='B',title='Waiting title',doi='10.1234/b',state='awaiting_pdf',request_id='ABC123')]
        self.window.handle_event(dict(type='library_tasks',filter='current',page=0,tasks=rows,filtered_total=2))
        QT.processEvents()
        first=self.window.task_list.cards['A']
        self.assertEqual(first.title.textFormat(),Qt.PlainText)
        self.assertTrue(first.notes.text())
        self.assertFalse(first.notes.isVisible())
        self.assertTrue(first.primary.isVisible())
        self.assertFalse(first.buttons['library_cancel'].isVisible())
        self.assertFalse(self.window.stack.widget(1).findChildren(QTableView))
        self.window.send.reset_mock()
        first.primary.click()
        self.assertEqual(self.window.send.call_args.args[0],dict(action='library_reconcile',task_ids=['A']))
        second=self.window.task_list.cards['B']
        second.details_toggle.click()
        second.buttons['library_cancel'].click()
        self.assertEqual(self.window.send.call_args.args[0],dict(action='library_cancel',task_id='B'))
        self.window.task_model.replace(rows[::-1])
        self.assertIs(self.window.task_list.cards['A'],first)
        first.primary.click()
        self.assertEqual(self.window.send.call_args.args[0]['task_ids'],['A'])
        self.window.task_model.replace(rows[1:])
        self.window.send.reset_mock()
        self.window.task_action('library_retry','A')
        self.window.send.assert_not_called()

    def test_completed_card_does_not_offer_retry_or_cancel_unless_acceptance_pending(self):
        self.window.navigate(1)
        row=dict(id='done',title='Complete',state='complete',acceptance='confirmed')
        self.window.task_model.replace([row])
        card=self.window.task_list.cards['done']
        card.details_toggle.click()
        self.assertFalse(card.buttons['library_cancel'].isVisible())
        self.assertNotIn('library_retry',card.buttons)
        self.window.task_model.replace([dict(row,acceptance='pending')])
        QT.processEvents()
        self.assertTrue(card.buttons['library_cancel'].isVisible())
        self.assertEqual(card.state.text(),'已导入，待采纳')

    def test_card_unchanged_snapshot_preserves_selection_and_widgets(self):
        row=dict(id='keep',doi='10.1234/selection',state='awaiting_pdf')
        self.window.task_model.replace([row])
        card=self.window.task_list.cards['keep']
        card.doi.setSelection(0,7)
        self.window.task_model.replace([dict(row)])
        self.assertIs(self.window.task_list.cards['keep'],card)
        self.assertEqual(card.doi.selectedText(),'10.1234')

    def test_destination_segments_use_same_explicit_selection(self):
        self.window.destination_buttons[1].click()
        self.assertEqual(self.window.destination_mode.currentData(),'zotero')
        self.assertTrue(self.window.destination_buttons[1].isChecked())
        self.window.destination_mode.setCurrentIndex(0)
        self.assertTrue(self.window.destination_buttons[0].isChecked())
        self.assertFalse(self.window.destination_buttons[1].isChecked())

    def test_long_card_keeps_all_actions_inside_at_minimum_size(self):
        self.window.navigate(1)
        self.window.resize(*CONTRACT['minimum_client_size'])
        self.window.task_model.replace([dict(id='long',state='review',item_key='ITEMKEY1',request_id='REQ123',
            title='很长的中文论文标题与英文版本需要保留完整查看能力。' * 12,
            doi='10.1234/long-doi',reason='identity_mismatch')])
        QT.processEvents()
        card=self.window.task_list.cards['long']
        card.details_toggle.click()
        QT.processEvents()
        for key in ('item','request'):
            control=card.buttons[key]
            rect=QRect(control.mapTo(card,control.rect().topLeft()),control.size())
            self.assertTrue(control.isVisible(),key)
            self.assertTrue(card.rect().contains(rect),(key,rect,card.rect()))
            self.assertGreaterEqual(control.width(),control.minimumSizeHint().width())
        self.assertEqual(self.window.task_list.horizontalScrollBar().maximum(),0)
        self.assertEqual(card.title.toolTip(),card.record['title'])

    def test_task_lists_keep_four_columns_aligned_for_mixed_actions_and_long_titles(self):
        columns=CONTRACT['layout']['task_columns']
        rows=[dict(id='long', title='A long paper title with 中文 and versions ' * 25,
                   state='upload_quarantined', next_action='reconcile', action_label='核对上传结果'),
              dict(id='none', title='Short title', state='complete',next_action='details'),
              dict(id='request', title='Another title',state='skip_closed',request_id='REQ123',
                   next_action='open_request', action_label='查看求助')]
        for page, table in ((0,self.window.help_table),(1,self.window.task_list)):
            self.window.navigate(page)
            table.replace(rows)
            for size in (CONTRACT['minimum_client_size'],CONTRACT['standard_client_size']):
                self.window.resize(*size)
                QT.processEvents()
                self.assertTrue(table.header.isVisible())
                self.assertEqual([label.text() for label in table.header_labels],
                                 [columns[key] for key in ('title_label','status_label','action_label','details_label')])
                expected=[label.mapTo(table.content,label.rect().topLeft()).x() for label in table.header_labels]
                for card in table.cards.values():
                    cells=(card.title,card.state,card.action_cell,card.details_toggle)
                    actual=[cell.mapTo(table.content,cell.rect().topLeft()).x() for cell in cells]
                    self.assertEqual(actual,expected)
                    self.assertEqual([cell.width() for cell in cells[1:]],
                                     [columns[key] for key in ('status_width','action_width','details_width')])
                    for cell in cells:
                        rect=QRect(cell.mapTo(card,cell.rect().topLeft()),cell.size())
                        self.assertTrue(card.rect().contains(rect), (page,size,rect,card.rect()))
                    self.assertLessEqual(card.title.height(),card.title.fontMetrics().lineSpacing()*columns['title_line_limit'])
                self.assertEqual(table.horizontalScrollBar().maximum(),0)
                card=table.cards['none']
                if page == 1:
                    self.assertTrue(card.primary.isHidden())
                card.details_toggle.click()
                QT.processEvents()
                self.assertTrue(card.details.isVisible())
                header_x=table.header_labels[-1].mapTo(table.content,table.header_labels[-1].rect().topLeft()).x()
                self.assertEqual(card.details_toggle.mapTo(table.content,card.details_toggle.rect().topLeft()).x(),header_x)
                card.details_toggle.setFocus()
                self.assertTrue(card.details_toggle.hasFocus())
                card.details_toggle.click()

    def test_current_history_pause_archive_and_restore_use_shared_actions(self):
        self.assertEqual(self.window.filters.currentData(),'current')
        self.window.select_task_view('history')
        self.assertEqual(self.window.send.call_args.args[0],dict(action='library_view',filter='history',page=0))
        self.window.handle_event(dict(type='library_tasks',filter='history',page=0,
            tasks=[dict(id='safe',state='complete',archived_at=123,can_archive=True),
                   dict(id='uncertain',state='complete',acceptance='pending',can_archive=False)],
            overview=dict(current=1,history=1,needs_action=1),followup_paused=True))
        self.window.archive_tasks_button.click()
        self.assertEqual(self.window.send.call_args.args[0],dict(action='library_restore',task_ids=['safe']))
        self.window.followup_pause_button.click()
        self.assertEqual(self.window.send.call_args.args[0],dict(action='library_pause',paused=False))
        self.window.select_task_view('current')
        self.window.handle_event(dict(type='library_tasks',filter='current',page=0,
            tasks=[dict(id='safe',state='complete',can_archive=True),
                   dict(id='uncertain',state='complete',acceptance='pending',can_archive=False)]))
        self.window.archive_tasks_button.click()
        self.assertEqual(self.window.send.call_args.args[0],dict(action='library_archive',task_ids=['safe']))

    def test_reconcile_feedback_is_immediate_then_tracks_authoritative_progress_and_result(self):
        self.window.navigate(1)
        rows=[dict(id='A',title='First paper',state='review',display_state='需要核对',next_action='reconcile'),
              dict(id='B',title='Second paper',state='complete',next_action='open_file',path='/Users/example/paper.pdf')]
        self.window.handle_event(dict(type='library_tasks',filter='current',tasks=rows,filtered_total=2))
        QT.processEvents()
        first=self.window.task_list.cards['A']; saved=self.window.task_list.cards['B']
        self.assertTrue(saved.primary.isHidden())
        saved.details_toggle.click()
        QT.processEvents()
        self.assertTrue(saved.buttons['open_file'].isVisible())
        self.window.send.reset_mock()
        first.primary.click()
        self.assertEqual(first.state.text(),'等待核对')
        self.assertEqual(first.primary.text(),'等待核对')
        self.assertFalse(first.primary.isEnabled())
        self.window.task_action('library_reconcile','A')
        self.window.send.assert_called_once_with(dict(action='library_reconcile',task_ids=['A']))
        first.details_toggle.click()
        for status in ('queued','checking'):
            self.window.handle_event(dict(type='library_tasks',filter='current',tasks=[dict(rows[0],check_status=status)],filtered_total=1))
            self.assertFalse(first.primary.isEnabled())
            self.assertEqual(first.state.text(),'等待核对' if status=='queued' else '正在核对')
        self.window.handle_event(dict(type='library_tasks',filter='current',tasks=[dict(rows[0],
            check_status='needs_action',check_result_reason='zotero_extension_required',check_completed_at=1730000000)],filtered_total=1))
        self.assertTrue(first.primary.isEnabled())
        self.assertTrue(first.details.isVisible())
        self.assertIn('核对结果：',first.notes.text())
        self.assertIn('Zotero',first.notes.text())
        self.assertIn('核对完成：',first.facts.text())

    def test_reconcile_send_failure_does_not_leave_fake_busy_state(self):
        self.window.task_model.replace([dict(id='A',title='First paper',state='review')])
        self.window.send.return_value=False
        self.assertFalse(self.window.reconcile_library(['A']))
        self.assertNotIn('check_status',self.window.task_model.rows[0])

    def test_authoritative_check_result_updates_details_and_survives_history_move(self):
        self.window.navigate(1)
        original=dict(id='A',title='First paper',state='review',check_status='checking')
        self.window.handle_event(dict(type='library_tasks',filter='current',tasks=[original]))
        card=self.window.task_list.cards['A']
        card.details_toggle.click()
        result=dict(original,state='complete',display_state='已完成',next_action='details',check_status='checked',
                    check_completed_at=1730000010,check_result_reason='')
        self.window.handle_event(dict(type='library_check_result',task=result))
        self.assertEqual(card.state.text(),'已完成')
        self.assertIn('核对完成：',card.facts.text())
        self.window.handle_event(dict(type='library_tasks',filter='current',tasks=[]))
        self.assertEqual(self.window.task_result_cache['A'],result)

    def test_reconcile_error_clears_only_unacknowledged_ui_feedback(self):
        self.window.task_model.replace([dict(id='A',state='review'),dict(id='B',state='review',check_status='checking')])
        self.window.reconcile_library(['A'])
        self.window.handle_event(dict(type='library_error',reason='login_required'))
        self.assertNotIn('check_status',self.window.task_model.rows[0])
        self.assertEqual(self.window.task_model.rows[1]['check_status'],'checking')

    def test_reconcile_skipped_ack_clears_only_selected_queued_row(self):
        self.window.task_model.replace([dict(id='A',state='review'),dict(id='B',state='review')])
        self.window.reconcile_library()
        self.window.handle_event(dict(type='library_command_result',action='library_reconcile',scheduled=['B'],skipped=['A']))
        self.assertNotIn('check_status',self.window.task_model.rows[0])
        self.assertEqual(self.window.task_model.rows[1]['check_status'],'queued')

    def test_details_keep_old_error_real_timestamps_budget_and_copy_doi(self):
        self.window.navigate(1)
        self.window.task_model.replace([dict(id='detail',doi='10.1234/copy',state='review',
            destination='/Users/example/Papers',reserved=10,point_cap=120,batch_cap=200,
            last_error=dict(reason='identity_mismatch'),last_checked_at=1730000000,
            attempt_version='0.5.6',next_action='details',action_label='查看详情')])
        QT.processEvents()
        card=self.window.task_list.cards['detail']
        self.assertFalse(card.details.isVisible())
        self.assertTrue(card.primary.isHidden())
        card.details_toggle.click()
        QT.processEvents()
        self.assertTrue(card.details.isVisible())
        self.assertIn('/Users/example/Papers',card.facts.text())
        self.assertIn('单篇累计上限：120',card.facts.text())
        self.assertIn('原批次总上限：200',card.facts.text())
        self.assertIn('最近核对：',card.facts.text())
        self.assertNotIn('历史错误：202',card.notes.text())
        self.assertIn('历史错误：',card.notes.text())
        card.copy_doi.click()
        self.assertEqual(QApplication.clipboard().text(),'10.1234/copy')
        card.details_toggle.setFocus()
        self.assertTrue(card.details_toggle.hasFocus())

    def test_help_workbench_uses_collapsed_cards_and_accessible_details(self):
        self.window.handle_event(dict(type='snapshot',jobs=[dict(id='REQ123',title='Paper',doi='10.1234/help',state='uploaded')]))
        QT.processEvents()
        card=self.window.help_table.cards['REQ123']
        self.assertFalse(card.details.isVisible())
        card.details_toggle.click()
        QT.processEvents()
        self.assertTrue(card.doi.isVisible())
        self.assertEqual(card.doi.text(),'10.1234/help')
        self.window.help_search.setText('unmatched')
        self.assertFalse(self.window.help_table.cards)

    def test_uncertain_help_uploads_use_readback_action_without_personal_import_copy(self):
        states=('posting_uncertain','submitted_unconfirmed','upload_quarantined',
                'storage_response_uncertain','upload_uncertain')
        for state in states:
            self.window.handle_event(dict(type='snapshot',jobs=[dict(id='UNCERTAIN',title='Paper',
                state=state,acceptance='not_verified')]))
            QT.processEvents()
            card=self.window.help_table.cards['UNCERTAIN']
            self.assertEqual(card.primary.text(),LABELS['upload_reconcile'])
            self.assertEqual(card.primary_action,'help_reconcile')
            self.assertEqual(card.notes.text(),'')
            self.window.send.reset_mock()
            card.primary.click()
            self.window.send.assert_called_once_with(dict(action='reconcile',request_id='UNCERTAIN'),normal=True)
            self.assertEqual(card.record['state'],state)
            self.assertEqual(card.record['acceptance'],'not_verified')
            self.assertNotIn('已导入',card.state.text())
        self.assertEqual(self.window.help_reconcile_button.text(),LABELS['upload_reconcile'])
        self.window.send.reset_mock()
        self.window.help_reconcile_button.click()
        self.window.send.assert_called_once_with(dict(action='reconcile'),normal=True)
        self.window.handle_event(dict(type='snapshot',jobs=[dict(id='UNCERTAIN',title='Paper',
            state='upload_quarantined',acceptance='not_verified',reason='upload_identity_missing')]))
        QT.processEvents()
        card=self.window.help_table.cards['UNCERTAIN']
        self.assertEqual(card.notes.text(),__import__('presentation').reason_label('upload_identity_missing'))
        self.assertFalse(card.notes.isVisible())
        card.details_toggle.click()
        QT.processEvents()
        self.assertTrue(card.notes.isVisible())
        self.assertEqual(card.record['acceptance'],'not_verified')
        self.window.send.reset_mock()
        card.primary.click()
        self.window.send.assert_called_once_with(dict(action='reconcile',request_id='UNCERTAIN'),normal=True)

    def test_help_upload_readback_uses_exact_request_id_and_rejects_bad_ids(self):
        self.window.handle_event(dict(type='snapshot',jobs=[dict(id='ROW1',request_id='REQUEST98',
            title='Paper',state='upload_quarantined',acceptance='not_verified')]))
        self.window.send.reset_mock()
        self.window.help_task_action('help_reconcile','ROW1')
        self.window.send.assert_called_once_with(dict(action='reconcile',request_id='REQUEST98'),normal=True)
        self.window.send.reset_mock()
        self.window.help_task_action('help_reconcile','MISSING')
        self.window.send.assert_not_called()
        self.window.handle_event(dict(type='snapshot',jobs=[dict(id='ROW1',request_id='../other',
            title='Paper',state='upload_quarantined')]))
        self.window.help_task_action('help_reconcile','ROW1')
        self.window.send.assert_not_called()

    def test_help_upload_approval_is_details_only_and_unknown_stays_unknown(self):
        for approval,expected in (('pending','等待求助者审核'),('not_verified','尚未核实'),
                                 ('unknown','尚未核实')):
            self.window.handle_event(dict(type='snapshot',jobs=[dict(id='UPLOADED',title='Paper',
                state='uploaded',acceptance=approval)]))
            QT.processEvents()
            card=self.window.help_table.cards['UPLOADED']
            card.details_toggle.setChecked(False)
            self.assertFalse(card.notes.isVisible())
            self.assertEqual(card.notes.text(),'对方审核：'+expected)
            self.assertNotIn('已导入',card.notes.text())
            card.details_toggle.click()
            QT.processEvents()
            self.assertTrue(card.notes.isVisible())
            self.assertEqual(card.record['state'],'uploaded')
            self.assertEqual(card.record['acceptance'],approval)
            if approval != 'pending':
                self.assertNotIn('已采纳',card.notes.text())

    def test_close_to_tray_reopens_same_background_and_keeps_round_limits(self):
        self.window.isolated_mode=False
        self.window.tray=Mock()
        self.window.tray.isVisible.return_value=True
        before=(self.window.process,self.window.minutes.value(),self.window.upload_cap.value())
        self.window.send.reset_mock()
        self.window.close()
        self.assertFalse(self.window.isVisible())
        self.assertFalse(self.window.closing)
        self.assertFalse(self.window.instance_lock.closed)
        self.window.send.assert_not_called()
        self.window.open_main_window()
        self.assertTrue(self.window.isVisible())
        self.assertEqual(before,(self.window.process,self.window.minutes.value(),self.window.upload_cap.value()))
        self.window.isolated_mode=True

    def test_tray_unavailable_minimizes_and_explicit_quit_safely_stops(self):
        self.window.isolated_mode=False
        self.window.tray=None
        self.window.send.reset_mock()
        self.window.close()
        self.assertTrue(self.window.isMinimized())
        self.window.send.assert_not_called()
        self.window.finished=False
        with patch.object(self.window.process,'closeWriteChannel') as closed:
            self.window.request_exit()
            self.window.send.assert_called_once_with(dict(action='shutdown',source='explicit_exit'))
            closed.assert_called_once()
            self.assertTrue(self.window.closing)
            self.assertFalse(self.window.instance_lock.closed)
            self.window.request_exit()
            self.assertEqual(self.window.send.call_count,1)
        self.window.isolated_mode=True
        self.window.finished=True

    def test_filter_preference_is_scoped_per_account(self):
        self.window.current_account='A'
        self.window.select_task_view('history')
        self.window.current_account='B'
        self.window.select_task_view('current')
        self.assertEqual(self.window.prefs['task_views'],dict(A='history',B='current'))
        self.window.handle_event(dict(type='state',state='ready',logged_in=True,account='A'))
        self.assertEqual(self.window.filters.currentData(),'history')

    def test_migration_observation_finishes_before_enabling_original_authorization(self):
        self.window.handle_event(dict(type='library_tasks',filter='current',page=0,tasks=[],
            observation_pending=True,auto_resume_enabled=False,followup_paused=False))
        self.assertFalse(self.window.followup_pause_button.isEnabled())
        self.assertEqual(self.window.task_summary.text(),LABELS['followup_observing'])
        self.window.handle_event(dict(type='library_tasks',filter='current',page=0,tasks=[],
            observation_pending=False,auto_resume_enabled=False,followup_paused=False))
        self.assertTrue(self.window.followup_pause_button.isEnabled())
        self.assertEqual(self.window.followup_pause_button.text(),LABELS['followup_start'])
        self.window.followup_pause_button.click()
        self.assertEqual(self.window.send.call_args.args[0],dict(action='library_pause',paused=False))

    def test_identical_blockers_have_one_readable_summary(self):
        self.window.handle_event(dict(type='library_tasks',filter='current',page=0,
            tasks=[dict(id='one',state='review',category='review',reason='zotero_extension_required'),
                   dict(id='two',state='review',category='review',reason='zotero_extension_required')],
            overview=dict(current=2,history=0,needs_action=2)))
        summary=self.window.task_summary.text()
        self.assertIn('需你处理 2 条',summary)
        self.assertIn('（2条）',summary)
        self.assertNotIn('zotero_extension_required',summary)
        self.assertEqual(self.window.tray_open.text(),LABELS['open_window']+' · 需处理 2')

    def test_automatic_checks_do_not_become_human_blocker_summary_or_counts(self):
        from presentation import reason_label
        automatic=[dict(id=f'check-{i}',state='review',category='review',reason='checking',
                        pending_action='checking',check_status='checking',requires_user_action=False) for i in range(17)]
        manual=[dict(id=f'zotero-{i}',state='review',category='review',reason='zotero_item_missing',
                     check_status='needs_action',requires_user_action=True) for i in range(2)]
        self.window.handle_event(dict(type='library_tasks',filter='current',page=0,tasks=automatic+manual,
            filtered_total=19,counts=dict(all=19,review=2,processing=17),overview=dict(current=19,history=0,needs_action=2)))
        summary=self.window.task_summary.text()
        self.assertIn('需你处理 2 条',summary)
        self.assertIn('（2条）',summary)
        self.assertNotIn(reason_label('checking'),summary)
        self.assertNotIn('17',summary)
        self.assertEqual(self.window.count.text(),'19 条')
        index=self.window.filters.findData('processing')
        self.assertEqual(self.window.filters.itemText(index),'处理中 · 17')
        self.assertEqual(self.window.tray_open.text(),LABELS['open_window']+' · 需处理 2')

    def test_legacy_automatic_waiting_is_not_human_action(self):
        from task_cards import task_requires_user_action, task_human_failure_counts
        for status in ('queued','checking','waiting'):
            row=dict(id='legacy',state='review',category='review',reason='zotero_connection_failed',check_status=status)
            self.assertFalse(task_requires_user_action(row))
            self.assertEqual(task_human_failure_counts([row]*17),{})
        self.assertFalse(task_requires_user_action(dict(reason='zotero_item_missing',requires_user_action=False)))
        self.assertTrue(task_requires_user_action(dict(reason='zotero_item_missing',requires_user_action=True)))
        self.window.handle_event(dict(type='library_tasks',filter='current',tasks=[dict(id='legacy',state='review',
            display_state='需你处理',check_status='waiting',pending_action='request_history_incomplete')]*1,counts=dict(review=17)))
        self.assertEqual(self.window.task_summary.text(),'')
        self.assertEqual(self.window.task_list.cards['legacy'].state.text(),'等待自动核对')

    def test_old_snapshot_does_not_invent_zero_view_counts(self):
        self.window.handle_event(dict(type='library_tasks',filter='all',page=0,
            tasks=[dict(id='one',state='review')],total=3,counts=dict(all=3,review=1)))
        self.assertEqual(self.window.current_view.text(),LABELS['tasks_current'])
        self.assertEqual(self.window.history_view.text(),LABELS['tasks_history'])
        self.window.handle_event(dict(type='library_tasks',filter='current',page=0,tasks=[],
            overview=dict(current=0,history=3,needs_action=0)))
        self.assertEqual(self.window.current_view.text(),LABELS['tasks_current']+' · 0')
        self.assertEqual(self.window.history_view.text(),LABELS['tasks_history']+' · 3')

    def test_current_blocker_summary_takes_priority_over_old_error(self):
        self.window.handle_event(dict(type='library_tasks',filter='current',page=0,
            tasks=[dict(id='one',state='review',category='review',
                pending_action='zotero_extension_required',reason='identity_mismatch')],
            overview=dict(current=1,history=0,needs_action=1)))
        from presentation import reason_label
        self.assertIn(reason_label('zotero_extension_required'),self.window.task_summary.text())
        self.assertNotIn(reason_label('identity_mismatch'),self.window.task_summary.text())

    def test_resume_checks_once_without_restarting_help_round_or_catching_up(self):
        self.window.logged_in=True
        before=(self.window.minutes.value(),self.window.upload_cap.value())
        self.window.send.reset_mock()
        self.window.last_background_check=100
        with patch('app.time.time',return_value=1000):
            self.window.check_resume()
            self.window.check_resume()
        self.window.send.assert_called_once_with(dict(action='library_reconcile',observe_only=True))
        self.assertEqual(before,(self.window.minutes.value(),self.window.upload_cap.value()))
        self.window.logged_in=False
        with patch('app.time.time',return_value=2000):
            self.window.check_resume()
        self.assertEqual(self.window.send.call_count,1)

    def test_review_task_can_be_explicitly_stopped_before_auto_retry(self):
        self.window.navigate(1)
        self.window.task_model.replace([dict(id='review-stop',state='review',reason='network_timeout')])
        QT.processEvents()
        card=self.window.task_list.cards['review-stop']
        card.details_toggle.click()
        QT.processEvents()
        self.assertTrue(card.buttons['library_cancel'].isVisible())
        card.buttons['library_cancel'].click()
        self.assertEqual(self.window.send.call_args.args[0],dict(action='library_cancel',task_id='review-stop'))

    def test_existing_task_folder_action_keeps_original_destination(self):
        self.window.navigate(1)
        original=str(Path(self.tmp.name))
        self.window.task_model.replace([dict(id='folder',state='review',destination=original,
            next_action='choose_destination',action_label='检查保存目录')])
        QT.processEvents()
        selected=self.window.destination.text()
        card=self.window.task_list.cards['folder']
        self.window.send.reset_mock()
        with patch('app.QDesktopServices.openUrl') as opened:
            card.primary.click()
            self.assertEqual(Path(opened.call_args.args[0].toLocalFile()), Path(original))
        self.assertEqual(self.window.destination.text(),selected)
        self.assertTrue(card.details_toggle.isChecked())
        self.window.send.assert_not_called()

    def test_modal_fields_and_buttons_fit_without_scroll(self):
        self.window.resize(*CONTRACT['minimum_client_size'])
        self.window.navigate(2)
        QT.processEvents()
        dialog=self.window.settings_dialog
        controls=[*self.window.provider_fields.values(),self.window.remember_config,
                  self.window.apply_button,self.window.cancel_settings_button]
        for control in controls:
            rect=QRect(control.mapTo(dialog,control.rect().topLeft()),control.size())
            self.assertTrue(control.isVisible())
            self.assertTrue(dialog.rect().contains(rect),(rect,dialog.rect()))
            self.assertGreaterEqual(control.height(),control.minimumSizeHint().height())


if __name__ == '__main__':
    unittest.main()
