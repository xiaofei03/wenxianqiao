import unittest
from unittest.mock import Mock
from assist_bot import note_reason, skip_reason, detail_page
from help_scheduler import Scheduler
from test_assist_bot import detail_html


class SkipReasonTests(unittest.TestCase):
    def test_polite_and_full_text_notes_are_allowed(self):
        for text in ('谢谢', '需要全文', '麻烦帮忙下载PDF全文，谢谢！',
                     '请提供论文正文，感谢帮助🙏', 'Please help me download the paper, many thanks!',
                     '需要PDF，谢谢您', '请帮忙下载，辛苦了', '求完整PDF，感谢大佬',
                     '劳烦提供一份完整的全文，感激不尽', '麻烦您提供电子版，谢谢老师',
                     'Could you please provide the full article? Thanks!'):
            with self.subTest(text=text):
                self.assertIsNone(note_reason(text))
                self.assertFalse(detail_page(detail_html(note=text), 'ABC123')['special'])

    def test_substantive_requests_are_not_erased_by_politeness(self):
        for text, reason in [('谢谢，需要补充材料','skip_supplement'),
                             ('Please, supporting information','skip_supplement'),
                             ('麻烦提供作者稿版本','skip_version_request'),
                             ('禁止应助，谢谢','skip_restricted'),
                             ('请翻译成中文','skip_note_review')]:
            self.assertEqual(note_reason(text), reason)

    def test_state_evidence_and_missing_info(self):
        item=dict(state='closed_or_uploaded', inactive_reason='skip_closed')
        self.assertEqual(skip_reason(item,'ME'),'skip_closed')
        self.assertEqual(skip_reason(dict(state='waiting'),'ME'),'skip_missing_info')
        self.assertEqual(skip_reason(dict(state='closed_or_uploaded'),'ME'),'skip_inactive_unknown')

    def test_badge_labels_not_guessed(self):
        for label, reason in [('已关闭','skip_closed'), ('待确认','skip_answered'),
                              ('未知状态','skip_inactive_unknown')]:
            html = detail_html(state='closed').replace('求助中', label)
            self.assertEqual(skip_reason(detail_page(html,'ABC123'),'ME'), reason)

    def test_invalidate_both_queues_and_no_readd_terminal(self):
        ledger=Mock(); ledger.runnable.return_value=True
        ledger.db.execute.return_value.fetchall.return_value=[]
        scheduler=Scheduler(Mock(),ledger,True)
        scheduler.add([dict(id='A')],'old')
        scheduler.new['A']=dict(id='A')
        scheduler.invalidate('A')
        ledger.runnable.return_value=False
        scheduler.add([dict(id='A')],'new')
        self.assertEqual(scheduler.take(),[])
