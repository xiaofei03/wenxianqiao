import os
import ssl
import unittest
from unittest.mock import patch
import tls_runtime


class TLSRuntimeTests(unittest.TestCase):
    def mac(self):
        self.enterContext(patch.object(tls_runtime.sys, 'platform', 'darwin'))
        self.enterContext(patch.object(tls_runtime.sys, 'frozen', True, create=True))

    def test_frozen_mac_uses_system_roots_without_python_install(self):
        self.mac()
        with patch.dict(os.environ, {}, clear=True), patch.object(tls_runtime.Path, 'is_file', return_value=True), \
                patch.object(tls_runtime.ssl, 'create_default_context') as load:
            tls_runtime.configure_tls()
            self.assertEqual(os.environ['SSL_CERT_FILE'], '/etc/ssl/cert.pem')
            load.assert_called_once_with(cafile='/etc/ssl/cert.pem')

    def test_explicit_overrides_are_not_silently_replaced(self):
        self.mac()
        for key in ('SSL_CERT_FILE', 'SSL_CERT_DIR'):
            with self.subTest(key=key), patch.dict(os.environ, {key:'/custom/roots'}, clear=True), \
                    patch.object(tls_runtime.ssl, 'create_default_context') as load:
                tls_runtime.configure_tls()
                self.assertEqual(dict(os.environ), {key:'/custom/roots'})
                load.assert_not_called()

    def test_windows_native_store_is_unchanged(self):
        with patch.object(tls_runtime.sys, 'platform', 'win32'), patch.dict(os.environ, {}, clear=True):
            tls_runtime.configure_tls()
            self.assertNotIn('SSL_CERT_FILE', os.environ)

    def test_missing_system_roots_do_not_disable_verification(self):
        self.mac()
        with patch.dict(os.environ, {}, clear=True), patch.object(tls_runtime.Path, 'is_file', return_value=False):
            tls_runtime.configure_tls()
            self.assertNotIn('SSL_CERT_FILE', os.environ)

    def test_corrupt_roots_fail_closed(self):
        self.mac()
        with patch.dict(os.environ, {}, clear=True), patch.object(tls_runtime.Path, 'is_file', return_value=True), \
                patch.object(tls_runtime.ssl, 'create_default_context', side_effect=ssl.SSLError('invalid roots')):
            with self.assertRaises(ssl.SSLError):
                tls_runtime.configure_tls()
            self.assertNotIn('SSL_CERT_FILE', os.environ)

    def test_diagnostics_preserve_certificate_and_hostname_checks(self):
        observation = tls_runtime.tls_diagnostics()
        self.assertTrue(observation['certificate_required'])
        self.assertTrue(observation['hostname_checked'])
        self.assertGreater(observation['ca_certificates'], 0)
