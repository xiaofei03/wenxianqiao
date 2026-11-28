"""Receive the site's normal browser download in a private, disposable context."""
import asyncio
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit

from personal_download import DownloadError

ORIGIN = 'https://www.ablesci.com'


def session_cookies(jar):
    # Only the application's active first-party session. Limit even domain cookies
    # to the exact HTTPS host; never read the user's browser profile.
    return [dict(name=c.name,value=c.value,domain='www.ablesci.com',path=c.path or '/',
                 secure=True,httpOnly=c.has_nonstandard_attr('HttpOnly'))
            for c in jar if c.domain.lstrip('.').lower() in ('ablesci.com','www.ablesci.com')
            and not c.is_expired()]


async def check_login_redirect(page):
    current = urlsplit(page.url)
    if (current.scheme, current.netloc, current.path) != ('https', 'www.ablesci.com', '/site/login'):
        return
    if (await page.locator('.g-recaptcha:visible, .h-captcha:visible, .cf-turnstile:visible, iframe[src*="challenges.cloudflare.com"]:visible').count()
            or re.search(r'just a moment|安全验证|人机验证|verify you are human', await page.title(), re.I)):
        raise DownloadError('browser_verification_required')
    raise DownloadError('request_official_login_required')


async def _receive(jar, path, target, stop, free_fast, request_id=None, on_status=None):
    from playwright.async_api import async_playwright, Error
    if not re.fullmatch(r'/assist/download\?id=[A-Za-z0-9]{4,20}',path):
        raise DownloadError('request_download_schema_changed')
    if request_id and not re.fullmatch(r'[A-Za-z0-9]{4,20}',request_id):
        raise DownloadError('request_identity_mismatch')
    cookies = session_cookies(jar)
    if not cookies:
        raise DownloadError('request_login_required')
    def progress(stage):
        if on_status:
            on_status(dict(stage=stage,free_fast=free_fast))
    progress('starting')
    with tempfile.TemporaryDirectory(prefix='official-',dir=target.parent) as temp:
        async with async_playwright() as service:
            browser = None
            for channel in ('msedge','chrome'):
                try:
                    browser = await service.chromium.launch(channel=channel,headless=True,chromium_sandbox=True,
                        downloads_path=temp,timeout=10000)
                    break
                except Error:
                    continue
            if browser is None:
                raise DownloadError('request_official_browser_unavailable')
            try:
                context = await browser.new_context(accept_downloads=True)
                await context.add_cookies(cookies)
                downloads = []
                def capture_download(download):
                    downloads.append(download)
                def observe_page(opened):
                    opened.on('download', capture_download)
                context.on('page', observe_page)
                page = await context.new_page()
                if request_id:
                    progress('checking_original')
                    detail = ORIGIN + '/assist/detail?id=' + request_id
                    response = await page.goto(detail,wait_until='domcontentloaded',timeout=20000)
                    if not response or response.status in (401,403,429):
                        raise DownloadError('browser_verification_required')
                    await check_login_redirect(page)
                    if (await page.locator('input[type=password]:visible, .g-recaptcha:visible, .h-captcha:visible, iframe[src*="challenges.cloudflare.com"]:visible').count()
                            or re.search(r'just a moment|安全验证|人机验证|verify you are human',await page.title(),re.I)):
                        raise DownloadError('browser_verification_required')
                    links=page.locator(f'a[href="{path}"],a[href="{ORIGIN+path}"]')
                    if page.url!=detail or await links.count()!=1:
                        raise DownloadError('request_download_schema_changed')
                    progress('opening_file_page')
                    response=await page.goto(ORIGIN+path,referer=detail,wait_until='domcontentloaded',timeout=20000)
                else:
                    response = await page.goto(ORIGIN+path,wait_until='domcontentloaded',timeout=20000)
                if not response or response.status in (401,403,429):
                    raise DownloadError('browser_verification_required')
                started=asyncio.get_running_loop().time()
                used_fast=False
                last_report=-10
                while not downloads:
                    if stop.is_set():
                        raise DownloadError('download_cancelled')
                    elapsed=asyncio.get_running_loop().time()-started
                    await check_login_redirect(page)
                    if page.url!=ORIGIN+path:
                        raise DownloadError('request_download_schema_changed')
                    if (await page.locator('input[type=password]:visible').count() or
                            await page.locator('iframe[src*="challenges.cloudflare.com"]:visible, .g-recaptcha:visible, .h-captcha:visible').count() or
                            re.search(r'just a moment|安全验证|人机验证|verify you are human',await page.title(),re.I)):
                        raise DownloadError('browser_verification_required')
                    button=page.locator('#download-highspeed-direct')
                    fast_available=await button.count()==1 and await button.is_visible() and await button.is_enabled()
                    if on_status and elapsed-last_report>=5:
                        display=await page.locator('body').inner_text(timeout=4000)
                        labels=('正在连接','下载中','下载完成','已完成','失败','重试','保存文件','排队',
                                '高速通道','普通通道','积分不足','验证码','请先登录','文件不存在','解密','限速')
                        on_status(dict(free_fast=free_fast,fast_button=fast_available,used_fast=used_fast,
                                       messages=[s for s in labels if s in display]))
                        last_report=elapsed
                    if elapsed>24 and free_fast and fast_available and not used_fast:
                        await button.click(timeout=3000)
                        used_fast=True
                    await asyncio.sleep(.4)
                if len(downloads)!=1:
                    raise DownloadError('request_multiple_files_review')
                incoming=Path(temp)/'received.pdf'
                await downloads[0].save_as(incoming)
                if stop.is_set():
                    raise DownloadError('download_cancelled')
                if not 1000 <= incoming.stat().st_size <= 100*1024*1024:
                    raise DownloadError('request_file_size_mismatch')
                with incoming.open('rb') as src:
                    if src.read(5)!=b'%PDF-':
                        raise DownloadError('download_identity_failed')
                os.replace(incoming,target)
            finally:
                await browser.close()


def receive(jar, path, target, stop, free_fast=False, **options):
    try:
        asyncio.run(asyncio.wait_for(_receive(jar,path,Path(target),stop,free_fast,**options),100))
    except DownloadError:
        raise
    except (TimeoutError, asyncio.TimeoutError):
        raise DownloadError('request_transfer_timeout') from None
    except ImportError:
        raise DownloadError('request_official_browser_unavailable') from None
    except Exception:
        raise DownloadError('request_transfer_failed') from None
