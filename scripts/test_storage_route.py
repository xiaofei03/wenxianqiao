"""Fake-IP routing, certificate and receipt boundaries; no external traffic."""
import http.client
import io
import json
import ssl
import tempfile
import unittest
from unittest.mock import Mock, patch

import assist_bot as bot
import storage_route as route


BUCKET = 'ableb1.oss-cn-shanghai.aliyuncs.com'
ADDRESS = '47.101.28.207'


def dns_result():
    return dict(Status=0, Question=[dict(name=BUCKET+'.', type=1)], Answer=[
        dict(name='alias.example.', type=1, data=ADDRESS),
        dict(name=BUCKET+'.', type=5, data='alias.example.')])


class RoutingTests(unittest.TestCase):
    def test_fake_and_public_dns_paths(self):
        for ips, use_public in ((['198.18.0.59'], True), (['fdfe:dcba:9876::5'], True),
                                ([ADDRESS,'198.19.0.1'], True), ([ADDRESS], False)):
            records = [(0,0,0,'',(ip,443)) for ip in ips]
            with self.subTest(ips=ips), patch('socket.getaddrinfo',return_value=records), \
                 patch.object(route,'resolve_public',return_value=ADDRESS) as resolve:
                opener = bot.storage_opener('https://'+BUCKET+'/', bot.APPROVED_UPLOAD_HOSTS)
                self.assertEqual(resolve.called,use_public)
                self.assertEqual(any(isinstance(h,route.StorageHTTPSHandler) for h in opener.handlers),use_public)
                self.assertTrue(any(isinstance(h,bot.NoRedirect) for h in opener.handlers))

    def test_private_foreign_and_mixed_unsafe_targets_never_get_fallback(self):
        for host,ips in ((BUCKET,['127.0.0.1']), (BUCKET,['198.18.0.1','10.0.0.1']),
                         (BUCKET,['224.0.0.1']), ('unrelated.example',['198.18.0.2'])):
            with self.subTest(host=host,ips=ips), patch('socket.getaddrinfo',return_value=[
                    (0,0,0,'',(ip,443)) for ip in ips]), patch.object(route,'resolve_public') as resolve:
                with self.assertRaises(bot.UploadDestinationError):
                    bot.storage_opener('https://'+host+'/',bot.APPROVED_UPLOAD_HOSTS | {host})
                resolve.assert_not_called()

    def test_only_public_answers_bound_to_the_exact_question_are_usable(self):
        self.assertEqual(route.answer_address(BUCKET, dns_result()), ADDRESS)
        packet = dns_result()
        packet['Question'] = packet['Question'][0]
        self.assertEqual(route.answer_address(BUCKET, packet), ADDRESS)
        for edit in ('wrong_q', 'other_owner', 'cycle', 'private', 'mixed', 'truncated', 'error'):
            packet=dns_result()
            if edit=='wrong_q': packet['Question'][0]['name']='other.example'
            if edit=='other_owner': packet['Answer'][0]['name']='other.example'
            if edit=='cycle': packet['Answer'][1]['data']=BUCKET
            if edit=='private': packet['Answer'][0]['data']='10.0.0.1'
            if edit=='mixed': packet['Answer'].append(dict(name='alias.example.',type=1,data='127.0.0.1'))
            if edit=='truncated': packet['TC']=True
            if edit=='error': packet['Status']=3
            with self.subTest(edit=edit),self.assertRaises(ValueError):
                route.answer_address(BUCKET,packet)

    def test_resolver_failures_never_open_storage(self):
        with patch('socket.getaddrinfo',return_value=[(0,0,0,'',('198.18.0.2',443))]), \
             patch('assist_bot.request.build_opener') as build:
            build.return_value.open.side_effect=TimeoutError()
            with self.assertRaisesRegex(bot.UploadDestinationError,'tun_resolution_failed'):
                bot.storage_opener('https://'+BUCKET+'/',bot.APPROVED_UPLOAD_HOSTS)
            self.assertEqual(build.call_count,1)
            for call in build.return_value.open.call_args_list:
                req=call.args[0]
                self.assertEqual(req.get_method(),'GET')
                self.assertIsNone(req.data)
                self.assertEqual(req.full_url.split('?')[1], 'name='+BUCKET+'&type=A')

    def test_connect_pins_ip_preserves_proxy_and_verifies_original_tls_name(self):
        for proxy in (False,True):
            ctx=ssl.create_default_context()
            conn=route.StorageConnection('proxy.example' if proxy else BUCKET,bucket=BUCKET,
                                        address=ADDRESS,context=ctx)
            if proxy: conn.set_tunnel(BUCKET,443,{'Proxy-Authorization':'fixture'})
            def connected(connection):
                self.assertIs(connection,conn)
                conn.sock=Mock()
                if proxy:
                    self.assertEqual(conn.host,'proxy.example')
                    self.assertEqual(conn._tunnel_host,ADDRESS)
                    self.assertEqual(conn._tunnel_headers['Proxy-Authorization'],'fixture')
                else: self.assertEqual(conn.host,ADDRESS)
            with self.subTest(proxy=proxy),patch.object(http.client.HTTPConnection,'connect',
                    side_effect=connected),patch.object(ctx,'wrap_socket',side_effect=ssl.SSLCertVerificationError()) as tls:
                self.assertTrue(ctx.check_hostname)
                self.assertEqual(ctx.verify_mode,ssl.CERT_REQUIRED)
                with self.assertRaises(ssl.SSLCertVerificationError):
                    conn.connect()
                self.assertEqual(tls.call_args.kwargs['server_hostname'],BUCKET)
                conn.sock.sendall.assert_not_called()

    def test_tun_storage_sends_one_post_to_pinned_peer_with_original_host(self):
        raw=Mock()
        tls=Mock()
        tls.makefile.return_value=io.BytesIO(b'HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\n{"code":0}')
        with patch('socket.getaddrinfo',return_value=[(0,0,0,'',('198.18.0.1',443))]), \
             patch.object(route,'resolve_public',return_value=ADDRESS), \
             patch('urllib.request.getproxies',return_value={}), \
             patch('socket.create_connection',return_value=raw) as dial, \
             patch.object(ssl.SSLContext,'wrap_socket',return_value=tls) as handshake:
            url='https://'+BUCKET+'/'
            opener=bot.storage_opener(url,bot.APPROVED_UPLOAD_HOSTS)
            with opener.open(bot.request.Request(url,data=b'synthetic-body'),timeout=5) as res:
                self.assertEqual(json.load(res),{'code':0})
        self.assertEqual(dial.call_count,1)
        self.assertEqual(dial.call_args.args[0],(ADDRESS,443))
        self.assertEqual(handshake.call_args.kwargs['server_hostname'],BUCKET)
        sent=b''.join(c.args[0] for c in tls.sendall.call_args_list)
        self.assertEqual(sent.count(b'POST / HTTP/1.1'),1)
        self.assertIn(('Host: '+BUCKET+'\r\n').encode(),sent)
        self.assertEqual(sent.split(b'\r\n\r\n',1)[1],b'synthetic-body')

    def test_legacy_unsent_ticket_migrates_once_and_other_unknown_receipts_stay_pending(self):
        with tempfile.TemporaryDirectory() as root:
            ledger=bot.Ledger(root)
            pre=dict(phase='storage_destination',storage_sent=False,response_code=0,reason='nonpublic_address')
            for ident,diag in [('blocked',pre),('lost',dict(pre,phase='storage_callback')),
                               ('missing',{'phase':'storage_destination','response_code':0}),
                               ('ambiguous',dict(pre,storage_sent=0)),('sent',dict(pre,storage_sent=True))]:
                ledger.save(ident,'posting_uncertain',dict(upload_diagnostic=diag))
            ledger.db.close()
            for _ in range(2):
                ledger=bot.Ledger(root)
                self.assertEqual(ledger.summary(),{'upload_destination_blocked':1,'posting_uncertain':4})
                self.assertEqual(ledger.attempted_today(),5)
                self.assertFalse(ledger.runnable('blocked',True))
                self.assertEqual(ledger.db.execute("SELECT COUNT(*) FROM events WHERE state='upload_destination_blocked'").fetchone()[0],1)
                self.assertEqual(json.loads(ledger.db.execute("SELECT data FROM jobs WHERE id='blocked'").fetchone()[0])['upload_diagnostic'],pre)
                ledger.db.close()
