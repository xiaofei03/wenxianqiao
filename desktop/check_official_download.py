"""Run an offline download through the production receiver and an installed browser."""
import http.cookiejar
from pathlib import Path
import sys
import tempfile
import threading
from unittest.mock import patch

from playwright.async_api import Browser

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from official_pdf import receive


def main():
    fixture = """<script>
        setTimeout(() => {
            const link = document.createElement('a');
            link.href = URL.createObjectURL(new Blob(['%PDF-' + 'x'.repeat(2000)]));
            link.download = 'fixture.pdf';
            document.body.append(link);
            link.click();
        }, 300);
    </script>"""
    new_context = Browser.new_context

    async def offline_context(browser, **options):
        context = await new_context(browser, service_workers='block', **options)
        await context.route('**/*', lambda route: route.fulfill(content_type='text/html', body=fixture))
        return context

    jar = http.cookiejar.CookieJar()
    jar.set_cookie(http.cookiejar.Cookie(0, 'fixture', 'test', None, False, 'www.ablesci.com',
        False, False, '/', True, True, None, True, None, None, {}, False))
    with tempfile.TemporaryDirectory() as tmp, patch.object(Browser, 'new_context', offline_context):
        destination = Path(tmp) / 'received.pdf'
        receive(jar, '/assist/download?id=TEST', destination, threading.Event())
        assert destination.read_bytes() == b'%PDF-' + b'x' * 2000
        assert list(Path(tmp).iterdir()) == [destination]
    print('Offline browser download reached private staging with matching bytes.')


if __name__ == '__main__':
    main()
