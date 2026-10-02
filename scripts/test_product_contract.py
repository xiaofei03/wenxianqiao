"""Source contract checks are NOT installed/native cross-platform acceptance."""
import json
import unittest
from pathlib import Path
from product_contract import CONTRACT, DEFAULTS, RELEASE, COLORS, STATE_LABELS
from app_presentation import format_log, state_label, library_task_label

ROOT=Path(__file__).resolve().parents[1]


class ContractTests(unittest.TestCase):
    def test_confirmed_authority_defaults(self):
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
        self.assertEqual(CONTRACT['layout']['help_table_columns'],['title','doi','state'])
        self.assertEqual(CONTRACT['design_tokens']['sidebar'],COLORS['side'])
        self.assertNotEqual(COLORS['side'],CONTRACT['dark_colors']['side'])
        mac=(ROOT/'desktop/HelperApp.swift').read_text()
        self.assertNotIn('TableColumn("采纳")',mac)
        self.assertNotIn('.environment(\\.colorScheme,.dark)',mac)
        # Personal import/acceptance is a separate feature, deliberately retained.
        self.assertIn('tracking_acceptance',mac)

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


if __name__ == '__main__':
    unittest.main()
