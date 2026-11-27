"""Source contract checks are NOT installed/native cross-platform acceptance."""
import json
import unittest
from pathlib import Path
from product_contract import CONTRACT, DEFAULTS, RELEASE, COLORS, STATE_LABELS
from app_presentation import format_log, state_label, library_task_label

ROOT=Path(__file__).resolve().parents[1]


class ContractTests(unittest.TestCase):
    def test_confirmed_authority_defaults(self):
        self.assertEqual(DEFAULTS['destination'],'zotero')
        self.assertEqual(DEFAULTS['batch_cap'],200)
        self.assertEqual(DEFAULTS['per_paper_cap'],120)
        self.assertTrue(DEFAULTS['auto_checkin'])
        self.assertFalse(DEFAULTS['allow_unverified'])
        self.assertEqual(DEFAULTS['max_dois'],30)
        self.assertEqual(DEFAULTS['retry_minutes'],5)

    def test_complete_declared_contract(self):
        policy=json.loads((ROOT/'desktop/parity/policy.json').read_text())
        self.assertEqual(set(CONTRACT['defaults']),set(policy['defaults']))
        self.assertEqual(set(CONTRACT['labels']),set(policy['labels']))
        self.assertEqual(set(CONTRACT['design_tokens']),set(policy['tokens']))

    def test_confirmed_mac_layout_matches_release_spec(self):
        spec=json.loads((ROOT/'desktop/parity/product-spec.json').read_text())
        self.assertEqual(CONTRACT['layout'],spec['layout'])
        self.assertEqual(CONTRACT['layout']['baseline'],'macos')
        self.assertEqual(CONTRACT['layout']['provider_settings'],'modal')
        self.assertEqual(CONTRACT['layout']['request_tasks'],'cards')
        self.assertEqual(CONTRACT['layout']['task_actions'],'per_task')

    def test_chinese_common_copy_and_technical_details(self):
        for key,value in STATE_LABELS.items():
            self.assertEqual(state_label(key),value)
        event=dict(stage='pdf_result',result='skip_answered',reason='unknown_technical_code')
        self.assertNotIn('unknown_technical_code',format_log(event))
        self.assertIn('unknown_technical_code',format_log(event,detail=True))
        self.assertEqual(state_label('new_unrecognized_state'),'待核对')

    def test_sidebar_modes_and_help_columns_match_shared_spec(self):
        self.assertEqual(CONTRACT['layout']['appearance_modes'],['system','light','dark'])
        self.assertEqual(CONTRACT['layout']['sidebar_spacing'],'distribute_surplus_between_groups')
        self.assertEqual(CONTRACT['layout']['help_table_columns'],['title','state','action','details'])
        self.assertEqual(CONTRACT['layout']['task_view_default'],'current')
        self.assertEqual(CONTRACT['layout']['task_details'],'disclosure')
        self.assertTrue(DEFAULTS['background_on_close'])
        self.assertEqual(DEFAULTS['reconcile_interval_seconds'],120)
        self.assertEqual(CONTRACT['layout']['numeric_controls'],'input_minus_plus')
        self.assertEqual(CONTRACT['design_tokens']['sidebar'],COLORS['side'])
        self.assertNotEqual(COLORS['side'],CONTRACT['dark_colors']['side'])
        mac=(ROOT/'desktop/HelperApp.swift').read_text()
        self.assertNotIn('TableColumn("采纳")',mac)
        self.assertNotIn('.environment(\\.colorScheme,.dark)',mac)
        # Personal import/acceptance is a separate feature, deliberately retained.
        self.assertIn('tracking_acceptance',mac)

    def test_task_columns_fit_compact_workbench_without_losing_title(self):
        columns=CONTRACT['layout']['task_columns']
        self.assertEqual([columns[key+'_label'] for key in ('title','status','action','details')],
                         ['文献标题','当前状态','主要操作','详情'])
        fixed=sum(columns[key+'_width'] for key in ('status','action','details'))+3*columns['gap']
        # Minimum window minus the default sidebar, resize handle and page padding.
        title_width=CONTRACT['minimum_client_size'][0]-268-6-48-fixed
        self.assertGreaterEqual(title_width,300)
        self.assertGreaterEqual(columns['action_width'],13*7+32)
        self.assertGreaterEqual(columns['row_min_height'],columns['title_line_limit']*18+16)

    def test_upload_followup_pacing_matches_shared_spec(self):
        spec=json.loads((ROOT/'desktop/parity/product-spec.json').read_text())
        self.assertEqual(CONTRACT['upload_followup'],spec['upload_followup'])
        policy=CONTRACT['upload_followup']
        self.assertEqual(policy['queue_interval_seconds'],5)
        self.assertEqual(policy['record_interval_seconds'],120)
        self.assertGreaterEqual(policy['rate_limit_retry_seconds'],600)
        self.assertLessEqual(policy['error_retry_seconds'],policy['error_max_retry_seconds'])

    def test_action_text_is_readable_on_warm_surfaces_in_both_themes(self):
        def luminance(hex_color):
            values=[int(hex_color[index:index+2],16)/255 for index in (1,3,5)]
            linear=[value/12.92 if value <= .04045 else ((value+.055)/1.055)**2.4 for value in values]
            return sum(value*weight for value,weight in zip(linear,(.2126,.7152,.0722)))

        for mode,palette in (('light',COLORS),('dark',dict(COLORS,**CONTRACT['dark_colors']))):
            for ink,surface in (('accent_ink','accent'),('accent_ink','accent_hover'),
                                ('accent_ink','accent_pressed'),('active_ink','active_surface'),
                                ('active_ink','surface'),('active_ink','canvas'),
                                ('disabled_ink','disabled_surface')):
                with self.subTest(mode=mode,ink=ink,surface=surface):
                    first,second=sorted((luminance(palette[ink]),luminance(palette[surface])))
                    self.assertGreaterEqual((second+.05)/(first+.05),4.5)
        mac=(ROOT/'desktop/HelperApp.swift').read_text()
        qt=(ROOT/'desktop/windows/theme.py').read_text()
        self.assertIn('static let actionInk = ProductContract.color("active_ink")',mac)
        self.assertIn('static let accentInk = ProductContract.color("accent_ink")',mac)
        self.assertIn('struct WarmPrimaryButtonStyle: ButtonStyle',mac)
        self.assertIn('struct WarmSegmentButtonStyle: ButtonStyle',mac)
        self.assertIn('foregroundStyle(isEnabled ? Theme.accentInk : Theme.disabledInk)',mac)
        self.assertNotIn('foregroundStyle(model.showingRequest == request ? Theme.accent :',mac)
        self.assertIn('background: $accent; color: $accent_ink',qt)
        self.assertIn('color: $active_ink; background: $active_surface',qt)
        self.assertIn('QPushButton#segment { color: $active_ink; background: $subtle;',qt)

    def test_both_packagers_include_same_resource(self):
        for file in ('desktop/build.py','desktop/windows/build.py'):
            text=(ROOT/file).read_text()
            self.assertIn('CONTRACT_PATH',text)
            self.assertIn('--add-data',text)
            self.assertIn("RELEASE['product_version']",text)
        self.assertIn('ProductContract.swift',(ROOT/'desktop/build.py').read_text())

    def test_native_confetti_uses_common_small_bounded_profile(self):
        spec=json.loads((ROOT/'desktop/parity/product-spec.json').read_text())
        self.assertEqual(CONTRACT['upload_celebration'],spec['upload_celebration'])
        self.assertEqual(CONTRACT['upload_celebration']['particles'],96)
        self.assertEqual(CONTRACT['upload_celebration']['duration_ms'],5000)
        self.assertEqual(CONTRACT['upload_celebration']['region'],'help_records')
        self.assertIn('UploadCelebration.swift',(ROOT/'desktop/build.py').read_text())
        swift=(ROOT/'desktop/UploadCelebration.swift').read_text()
        qt=(ROOT/'desktop/windows/celebration.py').read_text()
        self.assertIn('allowsHitTesting(false)',swift)
        self.assertIn('accessibilityReduceMotion',swift)
        self.assertIn('WA_TransparentForMouseEvents',qt)
        self.assertIn('self.timer.stop()',qt)

    def test_imported_is_not_confused_with_confirmed_acceptance(self):
        for fields,expected in [({'acceptance':'pending'},'已导入，待采纳'),
                                ({'acceptance':'review'},'已导入，采纳需处理'),
                                ({'acceptance_reason':'request_acceptance_stopped'},'已导入，已停止采纳'),
                                ({'acceptance':'confirmed'},'已完成')]:
            self.assertEqual(library_task_label(dict(state='complete',**fields)),expected)
        self.assertEqual(library_task_label(dict(state='waiting',site_status='answered')),'已有应助，等待下载链接')
        self.assertEqual(library_task_label(dict(state='complete',mode='local',acceptance='pending')),'已保存，待采纳')
        self.assertEqual(library_task_label(dict(state='review',pending_action='checking')),'正在核对')
        self.assertEqual(library_task_label(dict(state='complete',delivery_missing=True)),'全文需恢复')


if __name__ == '__main__':
    unittest.main()
