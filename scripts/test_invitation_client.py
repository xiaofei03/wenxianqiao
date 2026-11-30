import tempfile
import unittest
import os
from pathlib import Path
from unittest.mock import patch

from invitation_client import InvitationClient, InvitationError, _endpoint
from desktop_worker import DesktopWorker
import assist_bot as bot
from platform_runtime import private_file


class InvitationClientTests(unittest.TestCase):
    def test_watch_retries_network_failure_and_preserves_failure_reason(self):
        for recover in (True, False):
            with self.subTest(recover=recover), tempfile.TemporaryDirectory() as folder:
                worker = DesktopWorker(folder, lambda _: None)
                worker.invitation.active = True
                worker.invitation.next_check = 0
                worker.invitation.last_error = 'invitation_network_unavailable'
                calls = []
                def check(force=False):
                    calls.append(force)
                    worker.invitation.active = recover and len(calls) == 2
                    return worker.invitation.active
                def wait(_delay):
                    return worker.requested_stop.is_set() or bool(recover and len(calls) == 2)
                with patch.object(worker.closing, 'wait', side_effect=wait), \
                     patch.object(worker, 'invitation_status', side_effect=check):
                    worker.invitation_watch()
                self.assertEqual(len(calls), 2 if recover else 4)
                self.assertEqual(worker.stop_reason, None if recover else 'invitation_network_unavailable')
                self.assertEqual(worker.requested_stop.is_set(), not recover)
                bot.STOP.clear()

    def test_only_https_fixed_host_and_no_redirect_target(self):
        self.assertEqual(_endpoint('https://aidoc-magic.cn/wenxianqiao-license','v1/check'),
                         'https://aidoc-magic.cn/wenxianqiao-license/v1/check')
        for base in ('http://aidoc-magic.cn','https://user:pass@aidoc-magic.cn',
                     'https://aidoc-magic.cn:444','https://aidoc-magic.cn/path?x=1'):
            with self.assertRaises(InvitationError): _endpoint(base,'v1/check')

    def test_activation_persists_privately_and_revocation_blocks(self):
        with tempfile.TemporaryDirectory() as folder:
            client = InvitationClient(folder)
            token = 'f' * 64
            with patch.object(client,'_post',return_value={'activation_token':token,'expires_at':2000000000}):
                self.assertTrue(client.activate('WQ-'+'a'*32)['active'])
            stored = Path(folder)/'invitation-activation.json'
            if os.name == 'nt':
                self.assertTrue(private_file(stored))
                self.assertNotIn(token.encode(), stored.read_bytes())  # DPAPI payload
            else:
                self.assertEqual(stored.stat().st_mode & 0o077,0)
            reloaded = InvitationClient(folder)
            with patch.object(reloaded,'_post',return_value={'active':True,'next_check_after':900}):
                self.assertTrue(reloaded.check(force=True))
            with patch.object(reloaded,'_post',side_effect=InvitationError('invitation_denied')):
                self.assertFalse(reloaded.check(force=True))
            self.assertEqual(reloaded.last_error,'invitation_denied')

    def test_worker_denies_login_before_website_touch(self):
        events = []
        with tempfile.TemporaryDirectory() as folder:
            worker = DesktopWorker(folder,events.append)
            with self.assertRaisesRegex(bot.Halt,'invitation_required'):
                worker.dispatch({'action':'login','username':'u','password':'p'})
            self.assertIsNone(worker.site)
            worker.accept({'action':'queue_request','doi':'10.1/example'})
            self.assertEqual(events[-1]['reason'],'invitation_required')


if __name__ == '__main__':
    unittest.main()
