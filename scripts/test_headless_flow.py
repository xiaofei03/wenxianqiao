"""Loopback HTTP integration: real controller/login/cookies/ledger, no live writes.

Only the external resolver and TLS socket destination are substituted. This does
not establish cloud reachability, live authentication or long-duration stability.
"""
import contextlib
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import signal
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib import parse, request

import assist_bot as bot
from test_assist_bot import detail_html


class HeadlessFlowTests(unittest.TestCase):
    def exercise(self, outcome, desktop=False):
        from reportlab.pdfgen.canvas import Canvas
        server_state = dict(logins=0, uploads=0, filename=None, cookie_checks=0)

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def reply(self, text, cookie=False):
                raw = text.encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Length', str(len(raw)))
                if cookie:
                    self.send_header('Set-Cookie', 'fixture_session=fixture-cookie; Path=/; Secure')
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                route = parse.urlsplit(self.path).path
                if route == '/site/login':
                    return self.reply('<meta name="csrf-token" content="fixture-csrf">')
                if self.headers.get('Cookie') != 'fixture_session=fixture-cookie':
                    return self.reply('<form id="login-form"></form>')
                server_state['cookie_checks'] += 1
                if route == '/my/assist-give':
                    return self.reply('<a href="/site/logout">Logout</a>')
                if route == '/my/home':
                    return self.reply('<a href="/user/home?id=ME">Me</a>')
                if route == '/assist/index':
                    return self.reply('<h2 class="assist-list-title"><a href="/assist/detail?id=ABC123">Example Study</a></h2>')
                if route == '/assist/detail':
                    html = detail_html(state='uploaded' if server_state['uploads'] else 'waiting')
                    if server_state['uploads']:
                        html += ('<div class="timeline-body"><p class="timeline-user">'
                                 '<a data-id="ME">Me</a>上传了文件</p>待审核 ' +
                                 server_state['filename'] + '</div>')
                    return self.reply(html)
                self.send_error(404)

            def do_POST(self):
                fields = parse.parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())
                if self.path == '/site/login':
                    server_state['logins'] += 1
                    if fields.get('password') != ['fixture-password'] or fields.get('_csrf') != ['fixture-csrf']:
                        return self.reply('{"code":2}')
                    return self.reply('{"code":2}' if outcome == 'challenge' else '{"code":0}', cookie=True)
                if parse.urlsplit(self.path).path == '/assist/upload-request':
                    if self.headers.get('Cookie') != 'fixture_session=fixture-cookie':
                        return self.reply('{"code":2}')
                    server_state['uploads'] += 1
                    server_state['filename'] = fields['filename'][0]
                    return self.reply('invalid acknowledgement' if outcome == 'uncertain' else '{"code":10}')
                self.send_error(404)

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]

        class LoopbackTLS(request.HTTPSHandler):
            def https_open(self, req):
                if req.host != 'www.ablesci.com':
                    raise AssertionError('Unexpected outbound host in offline test')
                # Test-only transport. Production TLS verification is untouched.
                return self.do_open(lambda host, **kwargs:
                                    http.client.HTTPConnection('127.0.0.1', port, **kwargs), req)

        site_type = bot.Site
        def site_factory():
            site = site_type(interval=0)
            site.opener = request.build_opener(request.ProxyHandler({}), bot.NoRedirect(),
                                              request.HTTPCookieProcessor(site.jar), LoopbackTLS())
            return site

        previous_signals = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
        try:
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                pdf = root / 'fixture.pdf'
                canvas = Canvas(str(pdf))
                for _ in range(2):
                    text = canvas.beginText(30, 800)
                    for line in ['Example Study', 'Smith', '10.1000/test'] + ['Research evidence and reproducible methods. ' * 2] * 20:
                        text.textLine(line)
                    canvas.drawText(text)
                    canvas.showPage()
                canvas.save()
                artifact = dict(status='ready', doi='10.1000/test', pdf=str(pdf),
                                sha256=hashlib.sha256(pdf.read_bytes()).hexdigest(),
                                metadata=dict(doi='10.1000/test', title='Example Study', authors=['Smith']),
                                license=dict(license_url='https://creativecommons.org/licenses/by/4.0/'))
                argv = ['assist_bot.py', 'run', '--work-dir', str(root), '--own-user-id', 'ME',
                        '--allow-upload', '--hours', '0.01', '--max-daily-uploads', '1']
                logs = io.StringIO()
                for run in range(1 if outcome == 'challenge' else 2):
                    bot.STOP.clear()
                    with patch.object(sys, 'argv', argv), patch('assist_bot.Site', side_effect=site_factory), \
                         patch('assist_bot.lookup_child', return_value=artifact) as resolver, \
                         patch.dict('os.environ', ABLESCI_USERNAME='fixture-user', ABLESCI_PASSWORD='fixture-password'), \
                         contextlib.redirect_stdout(logs), contextlib.redirect_stderr(logs):
                        if desktop:
                            from desktop_worker import DesktopWorker
                            worker = DesktopWorker(root / 'desktop', lambda event: print(json.dumps(event)), site_factory)
                            previous_logger = bot.log_event
                            bot.log_event = worker.log
                            try:
                                worker.login(dict(username='fixture-user', password='fixture-password'))
                                if run:
                                    if outcome == 'uncertain':
                                        worker.check_pending()
                                    # Verify restart uses the same durable records, then
                                    # end this second read-only cycle without a 30s wait.
                                    self.assertEqual(worker.ledger.candidates([{'id':'ABC123'}],True,10), [])
                                    bot.STOP.set()
                                worker.run(dict(hours=.01,max_uploads=1,allow_upload=True))
                                code = 0
                            except bot.Halt:
                                code = 2
                            finally:
                                worker.close_account()
                                bot.log_event = previous_logger
                        else:
                            code = bot.cli()
                    expected = 2 if outcome == 'challenge' or (outcome == 'uncertain' and run == 0 and not desktop) else 0
                    self.assertEqual(code, expected, logs.getvalue())
                    if run or outcome == 'challenge':
                        resolver.assert_not_called()
                self.assertEqual(server_state['uploads'], 0 if outcome == 'challenge' else 1)
                dbpath = root / 'desktop/accounts/ME/assist.sqlite' if desktop else root / 'assist.sqlite'
                if desktop and outcome == 'challenge':
                    self.assertFalse(dbpath.exists())
                    return
                # sqlite's context commits but does not close the handle.
                with contextlib.closing(sqlite3.connect(dbpath)) as db:
                    rows = db.execute('SELECT state,data FROM jobs').fetchall()
                    if outcome == 'challenge':
                        self.assertEqual(rows, [])
                    else:
                        # The second run can confirm the exact account + file by
                        # GET without posting it again. Unknown acknowledgement
                        # is not itself failure; a closed page alone is not proof.
                        self.assertEqual(rows[0][0], 'uploaded')
                        if not desktop and outcome == 'uncertain':
                            observed = json.loads(rows[0][1])['remote_observation']
                            self.assertEqual(observed['upload_attribution'], 'account_and_filename_confirmed')
                            self.assertEqual(observed['acceptance'], 'pending')
                        elif outcome == 'success':
                            record=json.loads(rows[0][1])
                            self.assertEqual(record['upload_method'],'md5_fast_upload')
                            self.assertNotIn('remote_observation',record)  # No repeated polling of acknowledged uploads.
                        self.assertGreater(server_state['cookie_checks'], 0)
                    logfile = root / 'desktop/desktop.log' if desktop else root / 'runtime.jsonl'
                    stored = logs.getvalue() + logfile.read_text() + str(rows)
                    for secret in ('fixture-password', 'fixture-cookie', 'fixture-csrf'):
                        self.assertNotIn(secret, stored)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
            for sig, handler in previous_signals.items():
                signal.signal(sig, handler)
            bot.STOP.clear()
            bot.TRACE_FILE = None

    def test_http_login_upload_reconcile_restart(self):
        self.exercise('success')

    def test_uncertain_ack_is_never_reposted_after_restart(self):
        self.exercise('uncertain')

    def test_login_challenge_stops_before_lookup_or_upload(self):
        self.exercise('challenge')

    def test_desktop_http_session_upload_and_durable_restart(self):
        self.exercise('success', desktop=True)

    def test_desktop_uncertain_ack_resolved_by_readback_without_repost(self):
        self.exercise('uncertain', desktop=True)

    def test_desktop_login_challenge_is_not_bypassed(self):
        self.exercise('challenge', desktop=True)
