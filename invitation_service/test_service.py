import io
import json
from pathlib import Path
import tempfile
import threading
import unittest

from service import Application, InvitationAuthority


class ServiceTests(unittest.TestCase):
    def test_deployed_service_keeps_invitation_state_private(self):
        unit = (Path(__file__).parent / 'deploy/wenxianqiao-invite.service').read_text(encoding='utf-8')
        self.assertIn('StateDirectoryMode=0700', unit)
        self.assertIn('UMask=0077', unit)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = 1_800_000_000
        self.admin = 'a' * 40
        self.authority = InvitationAuthority(Path(self.tmp.name) / 'invites.sqlite',
                                             self.admin, 's' * 40, clock=lambda: self.now)
        self.app = Application(self.authority)

    def request(self, path, body=None, admin=None, remote='127.0.0.1', method='POST'):
        payload = json.dumps(body or {}).encode()
        response = {}
        def start(status, headers):
            response['status'] = int(status[:3])
            response['headers'] = dict(headers)
        chunks = self.app({'PATH_INFO': path, 'REQUEST_METHOD': method,
                           'CONTENT_LENGTH': str(len(payload)), 'wsgi.input': io.BytesIO(payload),
                           'REMOTE_ADDR': remote,
                           'HTTP_AUTHORIZATION': 'Bearer ' + (admin or '')}, start)
        return response['status'], json.loads(b''.join(chunks)), response['headers']

    def issue(self):
        status, body, _ = self.request('/v1/admin/invitations', {'days': 30}, self.admin)
        self.assertEqual(status, 201)
        return body

    def test_one_use_idempotent_and_revocation(self):
        issued = self.issue()
        install_a, install_b = 'a' * 32, 'b' * 32
        status, activated, headers = self.request('/v1/activate', {'code': issued['code'], 'installation_id': install_a})
        self.assertEqual(status, 200)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        again = self.request('/v1/activate', {'code': issued['code'], 'installation_id': install_a})
        self.assertEqual(again[1]['activation_token'], activated['activation_token'])
        self.assertEqual(self.request('/v1/activate', {'code': issued['code'], 'installation_id': install_b})[0], 409)
        token = activated['activation_token']
        self.assertEqual(self.request('/v1/check', {'activation_token': token, 'installation_id': install_a})[0], 200)
        self.assertEqual(self.request('/v1/check', {'activation_token': token, 'installation_id': install_b})[0], 403)
        self.assertEqual(self.request('/v1/admin/invitations/' + issued['id'] + '/revoke', {}, self.admin)[0], 200)
        self.assertEqual(self.request('/v1/check', {'activation_token': token, 'installation_id': install_a})[0], 403)

    def test_expiry_admin_and_limited_attempts(self):
        self.assertEqual(self.request('/v1/admin/invitations', {})[0], 403)
        self.assertEqual(self.request('/v1/admin/invitations', {'days': True}, self.admin)[0], 400)
        issued = self.issue()
        self.assertNotIn('code', json.dumps(self.request('/v1/admin/invitations', admin=self.admin, method='GET')[1]))
        self.now += 31 * 86400
        self.assertEqual(self.request('/v1/activate', {'code': issued['code'], 'installation_id': 'c'*32})[0], 403)
        for _ in range(11):
            self.request('/v1/activate', {'code': issued['code'], 'installation_id': 'c'*32})
        self.assertEqual(self.request('/v1/activate', {'code': issued['code'], 'installation_id': 'c'*32})[0], 429)

    def test_single_use_under_race(self):
        issued = self.issue()
        results = []
        def activate(identifier):
            results.append(self.request('/v1/activate', {'code': issued['code'], 'installation_id': identifier},remote=identifier)[0])
        threads = [threading.Thread(target=activate,args=(str(i).zfill(32),)) for i in range(8)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual(results.count(200), 1)
        self.assertEqual(results.count(409), 7)


if __name__ == '__main__':
    unittest.main()
