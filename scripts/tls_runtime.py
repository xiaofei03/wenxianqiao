"""Use macOS system CA roots for the frozen runtime, never disable TLS checks.

Python.org's embedded OpenSSL points at its build-machine Python.framework.
That framework need not exist on an end user's Mac. Windows ssl already loads
the native Windows root store. Explicit administrator CA overrides are retained.
"""
import os
from pathlib import Path
import ssl
import sys


def configure_tls():
    if sys.platform != 'darwin' or not getattr(sys, 'frozen', False):
        return
    if 'SSL_CERT_FILE' in os.environ or 'SSL_CERT_DIR' in os.environ:
        return
    system_roots = Path('/etc/ssl/cert.pem')
    if system_roots.is_file():
        # Load now to fail closed if the OS bundle is corrupt or unreadable.
        ssl.create_default_context(cafile=str(system_roots))
        os.environ['SSL_CERT_FILE'] = str(system_roots)


def tls_diagnostics():
    context = ssl.create_default_context()
    return dict(ca_certificates=context.cert_store_stats()['x509_ca'],
                certificate_required=context.verify_mode == ssl.CERT_REQUIRED,
                hostname_checked=context.check_hostname,
                source='macos_system_bundle' if os.environ.get('SSL_CERT_FILE') == '/etc/ssl/cert.pem'
                else 'default_or_explicit_trust_store')
