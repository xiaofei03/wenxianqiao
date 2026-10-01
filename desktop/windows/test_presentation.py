"""Display semantics only: never use real credentials or network requests."""
import unittest
from presentation import STATE_LABELS, REASON_LABELS, format_log, reason_label, state_label


class PresentationTests(unittest.TestCase):
    def test_observed_license_and_skip_states_are_chinese(self):
        for code in ('skip_answered','license_metadata_missing','license_terms_review','license_other_version',
                     'license_date_missing','license_not_effective','file_license_not_confirmed'):
            with self.subTest(code=code):
                self.assertNotIn(code,state_label(code))
                self.assertRegex(state_label(code),r'[\u4e00-\u9fff]')
                self.assertNotEqual(state_label(code),'待核对')

    def test_every_declared_state_and_reason_has_chinese_copy(self):
        for table in (STATE_LABELS,REASON_LABELS):
            for code,value in table.items():
                self.assertRegex(value,r'[\u4e00-\u9fff]',code)

    def test_unknown_code_is_not_passed_through_or_called_success(self):
        self.assertEqual(state_label('new_unsafe_code'),'待核对')
        self.assertIn('核对',reason_label('new_unsafe_code'))
        self.assertNotIn('new_unsafe_code',reason_label('new_unsafe_code'))

    def test_normal_log_translates_stage_result_and_reason(self):
        facts=dict(stage='pdf_result',request_id='DEMO01',result='license_other_version',reason='no_explicit_vor_license')
        normal=format_log(facts)
        for code in ('pdf_result','license_other_version','no_explicit_vor_license'):
            self.assertNotIn(code,normal)
            self.assertIn(code,format_log(facts,detail=True))
        self.assertIn('DEMO01',normal)
        self.assertIn('许可版本不符',normal)

    def test_chinese_summary_has_priority_over_diagnostic_reason(self):
        facts=dict(stage='pdf_result',summary='CORE：本次记录未提供全文地址',reason='received,candidates')
        self.assertIn('CORE：本次记录未提供全文地址',format_log(facts))
        self.assertNotIn('received',format_log(facts))
        self.assertIn('received',format_log(facts,detail=True))

    def test_network_only_details_hidden_by_default(self):
        for stage in ('site_request','site_response'):
            facts=dict(stage=stage,seconds=0,response_code=0)
            self.assertIsNone(format_log(facts))
            self.assertIn('response_code=0',format_log(facts,detail=True))

    def test_logs_keep_identifiers_but_not_unapproved_protocol_fields(self):
        facts=dict(stage='pdf_result',request_id='AbC123',doi='10.1234/test',password='hidden-secret',
                   session='hidden-secret',token='hidden-secret',reason='https://host.invalid/?token=hidden-secret')
        for detail in (False,True):
            text=format_log(facts,detail=detail)
            self.assertIn('AbC123',text)
            self.assertNotIn('hidden-secret',text)

    def test_invalid_time_or_duration_cannot_crash_rendering(self):
        for value in (None,True,'bad',float('nan'),float('inf'),-1):
            text=format_log(dict(stage='pdf_lookup',seconds=value,at=value))
            self.assertIn('检索全文',text)
            self.assertNotIn('nan',text)
            self.assertNotIn('inf',text)

    def test_stop_button_and_unexpected_pipe_failure_remain_distinct(self):
        normal=format_log(dict(stage='worker_state',status='stopped',reason='ui_stop'))
        failed=format_log(dict(stage='control_failure',reason='control_eof'))
        self.assertIn('按停止按钮',normal)
        self.assertNotIn('核对',normal)
        self.assertIn('通信意外断开',failed)

    def test_mixed_chinese_message_translates_embedded_code(self):
        text=reason_label('本次跳过：skip_answered；后续：unknown_future_state')
        self.assertIn('已有应助',text)
        self.assertNotIn('skip_answered',text)
        self.assertNotIn('unknown_future_state',text)
