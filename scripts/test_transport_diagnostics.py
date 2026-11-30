"""Regression coverage for the recovered build60 transport behavior."""
import ssl
import socket
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

import assist_bot as bot
from app_presentation import format_log


class TransportDiagnosticsTests(unittest.TestCase):
    def tearDown(self):
        bot.STOP.clear()

    def test_direct_and_wrapped_certificate_errors_fail_closed_without_retry(self):
        for wrapped in (False,True):
            with self.subTest(wrapped=wrapped):
                error=ssl.SSLCertVerificationError('private certificate detail')
                if wrapped:
                    error=urllib.error.URLError(error)
                site=bot.Site(interval=0)
                site._call_once=MagicMock(side_effect=error)
                with patch.object(bot,'progress') as log:
                    with self.assertRaisesRegex(bot.ReadCertificateError,'^site_tls_certificate_error$'):
                        site.call('/assist/create')
                self.assertEqual(site._call_once.call_count,1)
                self.assertIn('tls_certificate_error',str(log.call_args_list))
                self.assertNotIn('private certificate detail',str(log.call_args_list))
                with self.assertRaisesRegex(bot.Halt,'^site_tls_certificate_error$') as caught:
                    site.call('/assist/upload-request',{'filename':'fixture.pdf'})
                self.assertNotIsInstance(caught.exception, bot.ReadCertificateError)
                self.assertEqual(site._call_once.call_count,2)

    def test_tls_connection_failure_is_classified_without_replaying_post(self):
        site=bot.Site(interval=0)
        site._call_once=MagicMock(side_effect=ssl.SSLError('private body'))
        with patch.object(bot,'progress') as log:
            with self.assertRaisesRegex(bot.Halt,'^site_transport_error$'):
                site.call('/assist/create',{'_csrf':'private-token'})
        self.assertEqual(site._call_once.call_count,1)
        self.assertIn('tls_connection_error',str(log.call_args_list))
        self.assertNotIn('private-token',str(log.call_args_list))
        self.assertNotIn('private body',str(log.call_args_list))

    def test_connection_and_dns_errors_use_safe_transport_reason(self):
        for error in (ConnectionError('private peer'),socket.gaierror('private host')):
            site=bot.Site(interval=0)
            site._call_once=MagicMock(side_effect=error)
            with self.assertRaisesRegex(bot.Halt,'^site_transport_error$'):
                site.call('/assist/index')
            self.assertEqual(site._call_once.call_count,1)

    def test_failure_diagnostic_is_available_only_as_safe_structured_detail(self):
        facts=dict(stage='site_transport_failure',reason='site_tls_certificate_error',
                   failure='tls_certificate_error')
        self.assertIn('网站证书验证失败',format_log(facts))
        self.assertNotIn('tls_certificate_error',format_log(facts))
        self.assertIn('failure=tls_certificate_error',format_log(facts,detail=True))


if __name__=='__main__':
    unittest.main()
