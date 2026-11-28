"""Personal request fallback using the application's in-memory AbleSci session.

Website contract inspected 2026-09-10. No browser, uploads,
credential persistence, automatic repost or automatic replay of a paid request.
"""
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
import unicodedata
from urllib import request, error
from urllib.parse import urljoin, urlsplit, parse_qs, urlencode, urlunsplit

import assist_bot as bot
from paper_core import cached_crossref, norm, validate_pdf
from pypdf import PdfReader
import personal_download as pd


MAX_PAPER_POINTS = 120


def options(command):
    reward, cap, minutes = (command.get(k) for k in ('reward', 'point_cap', 'wait_minutes'))
    if (type(reward) is not int or type(cap) is not int or not 10 <= reward <= cap <= MAX_PAPER_POINTS
            or type(minutes) not in (int, float) or not 0 < minutes <= 1440
            or type(command.get('fast')) is not bool
            or type(command.get('auto_reward', False)) is not bool):
        raise pd.DownloadError('invalid_request_options')
    return dict(reward=reward, cap=cap, seconds=minutes * 60, fast=command['fast'],
                auto_reward=command.get('auto_reward', False))


def history_page(html,route):
    """A signed-in unrelated page is not evidence that own history is empty."""
    root=authenticated(html)
    headings=[n.text() for tag in ('title','h1','h2','h3') for n in root.all(tag)]
    if not any(any(label in text for label in ('我的文献求助','我的求助')) for text in headings):
        raise pd.DownloadError('request_history_incomplete')
    current=parse_qs(urlsplit(route).query).get('page',['1'])[0]
    if not current.isdigit():raise pd.DownloadError('request_history_incomplete')
    nexts=[a for a in root.all('a') if a.text().strip() in ('下一页','下页') or a.attrs.get('rel')=='next']
    if len(nexts)>1:raise pd.DownloadError('request_history_incomplete')
    for anchor in root.all('a'):
        target=urlsplit(anchor.attrs.get('href',''))
        page=parse_qs(target.query).get('page',[''])[0]
        if target.path=='/my/assist-my' and page.isdigit() and int(page)>int(current) and not nexts:
            raise pd.DownloadError('request_history_incomplete')
    return root,nexts


def minimum_reward(check):
    """Only the observed minimum-price confirmation, never generic code=2."""
    if type(check.get('code')) is not int or check['code'] != 2:
        return None
    point = check.get('point')
    if type(point) is str and re.fullmatch(r'[0-9]{1,5}', point):
        point = int(point)
    if type(point) is not int or not 10 <= point <= 10000:
        return None
    content = check.get('content_html')
    if not isinstance(content, str) or len(content) > 20000:
        return None
    text = bot.Page(content).root.text()
    if ('积分不符合最低要求' not in text or
            re.search(r'重复|已存在|已经发布|已有求助|验证码|先处理', text)):
        return None
    amounts = re.findall(r'最低需要\s*([0-9]+)\s*积分', text)
    return point if len(amounts) == 1 and int(amounts[0]) == point else None


def site_path(value, route):
    if not isinstance(value, str):
        raise pd.DownloadError('request_schema_changed')
    u = urlsplit(urljoin(bot.BASE, value))
    if (u.scheme != 'https' or u.netloc != 'www.ablesci.com' or u.path != route
            or u.fragment or u.username or u.password):
        raise pd.DownloadError('request_schema_changed')
    return u.path + ('?' + u.query if u.query else '')


def authenticated(html):
    root = bot.Page(html).root
    if not any(urljoin(bot.BASE, a.attrs.get('href', '')) == bot.BASE + '/site/logout'
               for a in root.all('a')):
        try:
            bot.detail_access_guard(root, html)
        except bot.Halt as exc:
            reason = 'request_login_required' if str(exc) == 'login_required' else str(exc)
            raise pd.DownloadError(reason) from None
        if 'able-head-user-guest' in html:
            raise pd.DownloadError('request_login_required')
        raise pd.DownloadError('request_schema_changed')
    return root


def owned_detail(html, ident, owner):
    authenticated(html)
    item = bot.detail_page(html, ident)
    if not owner or item.get('owner') != owner:
        raise pd.DownloadError('request_identity_mismatch')
    return item


def form_csrf(root, form):
    """Use only the token advertised by this authenticated create response.

    Yii may add the hidden input client-side; the HTTP response then advertises
    csrf-param/csrf-token in head instead. Missing/ambiguous values fail closed.
    The token stays in memory and is never included in diagnostics.
    """
    hidden = [n.attrs.get('value', '') for n in form.all('input')
              if n.attrs.get('name') == '_csrf' and n.attrs.get('type') == 'hidden']
    if hidden:
        if len(hidden) == 1 and isinstance(hidden[0], str) and hidden[0].strip():
            return hidden[0]
        raise pd.DownloadError('request_form_changed:csrf')
    heads = root.all('head')
    heads = list(heads)
    if len(heads) != 1:
        raise pd.DownloadError('request_form_changed:csrf')
    metas = list(heads[0].all('meta'))
    params = [n.attrs.get('content', '') for n in metas if n.attrs.get('name') == 'csrf-param']
    tokens = [n.attrs.get('content', '') for n in metas if n.attrs.get('name') == 'csrf-token']
    if params != ['_csrf'] or len(tokens) != 1 or not tokens[0].strip():
        raise pd.DownloadError('request_form_changed:csrf')
    return tokens[0]


def config_from_page(html, file_id):
    marker = re.search(r'const\s+config\s*=\s*', html)
    try:
        config, _ = json.JSONDecoder().raw_decode(html[marker.end():])
        if (config['tokenUrl'] != '/file/request-download-token'
                or config['hashid'] != file_id or config['csrfParam'] != '_csrf'
                or not isinstance(config['csrfToken'], str) or not config['csrfToken']
                or type(config['expectedSize']) is not int
                or not 1000 <= config['expectedSize'] <= 100 * 1024 * 1024):
            raise ValueError()
        return config
    except (AttributeError, KeyError, ValueError, TypeError):
        raise pd.DownloadError('request_download_schema_changed') from None


def download_page_text(html):
    """Read the displayed contract, excluding script/style fallback strings."""
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', bot.Page(html).root.text()))


def browser_only_download_page(html):
    text = download_page_text(html)
    return ('所有文件均已加密' in text and '必须通过科研通官网下载' in text)


def known_fast_download_price(html):
    """Accept only the two observed 2-point contracts, never infer free use."""
    text = download_page_text(html)
    charges = re.findall(r'高速下载扣([0-9]+)积分', text)
    if not charges or any(int(value) != 2 for value in charges):
        return False
    legacy = ('单个文件高速下载扣2积分' in text
              and '同一文件后续高速下载不重复扣分' in text)
    current = re.search(
        r'用户积分<500,高速下载扣2积分,同一文件不重复扣分;'
        r'用户积分(?:≥|>=)500,免积分', text)
    return bool(legacy or current)


def download_url(data, config, channel):
    try:
        transport = data['transport']
        if (data['channel'] != channel or transport not in ('normal', 'vip', 'cdn')
                or (channel == 'normal') != (transport == 'normal')
                or not isinstance(data['token'], str) or not data['token']
                or not data['output_filename']):
            raise ValueError()
        u = urlsplit(urljoin(bot.BASE, data['host']))
        node = (u.hostname in config['allowedNodeHosts']
                and re.fullmatch(r'filehub(?:2|3|4|1[1-6]vip)\.ablesci\.com', u.hostname or ''))
        proxy = u.netloc == 'www.ablesci.com' and u.path == '/file/download'
        if (u.scheme != 'https' or u.username or u.password or u.port not in (None, 443)
                or u.fragment or not (proxy if transport == 'cdn' else node)):
            raise ValueError()
        query = parse_qs(u.query)
        query['token'] = [data['token']]
        return urlunsplit((u.scheme, u.netloc, u.path, urlencode(query, doseq=True), ''))
    except (KeyError, ValueError, TypeError):
        raise pd.DownloadError('request_download_schema_changed') from None


def recoverable_size_mismatch(target, meta):
    """A byte-count discrepancy is not proof of truncation. Require strong
    identity AND a complete, strictly parsed PDF before accepting an exception.
    This never applies to timeouts, challenge pages or uncertain token requests.
    """
    target = Path(target)
    try:
        if target.is_symlink() or not 1000 <= target.stat().st_size <= 100 * 1024 * 1024:
            return False
        with target.open('rb') as stream:
            stream.seek(max(0, target.stat().st_size - 1024))
            if not stream.read().rstrip().endswith(b'%%EOF'):
                return False
        reader = PdfReader(str(target), strict=True)
        if reader.is_encrypted or len(reader.pages) < 2:
            return False
        for page in reader.pages:
            contents = page.get_contents()
            if contents is not None:
                contents.get_data()  # Force all content streams to decode.
        checked = validate_pdf(target, meta)
        return (checked['status'] == 'verified' and checked.get('title_match')
                and checked.get('doi_match') and checked.get('first_author_match'))
    except Exception:
        return False


def transfer(site, url, target, expected, stop, progress):
    """Only advertised HTTPS nodes, bounded bytes/time, no site cookies to CDN."""
    public = request.build_opener(bot.NoRedirect())
    deadline = time.monotonic() + 900
    for _ in range(3):
        if stop.is_set():
            raise pd.DownloadError('download_cancelled')
        u = urlsplit(url)
        own = u.netloc == 'www.ablesci.com' and u.path == '/file/download'
        opener = site.opener if own else public
        try:
            response = opener.open(request.Request(url, headers={
                'User-Agent': 'ScansciAssist/0.1 (personal research download)',
                'Referer': bot.BASE + '/'}), timeout=25)
        except error.HTTPError as exc:
            if own and exc.code in (301, 302, 303, 307, 308):
                next_url = urljoin(url, exc.headers.get('Location', ''))
                dest = urlsplit(next_url)
                if (dest.scheme != 'https' or dest.netloc not in
                        ('filecdn1s1.ablesci.com', 'filecdn1bak11.ablesci.com')
                        or dest.username or dest.password):
                    raise pd.DownloadError('request_download_redirect_blocked') from None
                url = next_url
                continue
            raise pd.DownloadError('request_transfer_failed') from None
        with response, target.open('xb') as out:
            count, last_report = 0, 0.0
            if response.status != 200 or response.headers.get('cf-mitigated') == 'challenge':
                raise pd.DownloadError('request_transfer_failed')
            while True:
                if stop.is_set():
                    raise pd.DownloadError('download_cancelled')
                if time.monotonic() > deadline:
                    raise pd.DownloadError('request_transfer_timeout')
                chunk = response.read(64 * 1024)
                if not chunk:
                    break
                count += len(chunk)
                if count > expected:
                    raise pd.DownloadError('request_file_size_mismatch')
                out.write(chunk)
                if time.monotonic() - last_report >= 1:
                    progress('receiving_pdf', percent=int(count * 100 / expected))
                    last_report = time.monotonic()
            out.flush()
            os.fsync(out.fileno())
        if count != expected:
            raise pd.DownloadError('request_file_size_mismatch')
        return
    raise pd.DownloadError('request_transfer_failed')


class Requests:
    def __init__(self, root, site, owner, stop, progress=lambda *a, **kw: None,
                 clock=time.monotonic, fetch=transfer):
        self.root, self.site, self.owner, self.stop = Path(root), site, owner, stop
        self.progress, self.clock, self.fetch = progress, clock, fetch
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(self.root / 'requests.sqlite')
        self.db.execute('CREATE TABLE IF NOT EXISTS requests (doi TEXT PRIMARY KEY, data TEXT NOT NULL)')

    def close(self):
        self.db.close()

    def load(self, doi):
        row = self.db.execute('SELECT data FROM requests WHERE doi=?', (doi,)).fetchone()
        return json.loads(row[0]) if row else dict(doi=doi, reserved=0, files={})

    def save(self, job):
        self.db.execute('INSERT OR REPLACE INTO requests VALUES (?,?)', (job['doi'], json.dumps(job)))
        self.db.commit()

    def check_stop(self):
        if self.stop.is_set():
            raise pd.DownloadError('download_cancelled')

    def detail(self, ident, meta):
        html = self.site.call('/assist/detail?id=' + ident)
        item = owned_detail(html, ident, self.owner)
        if item['doi'] != meta['doi']:
            raise pd.DownloadError('request_identity_mismatch')
        return html, item

    def existing(self, meta):
        route, visited, matches = '/my/assist-my', set(), set()
        for _ in range(30):
            self.check_stop()
            if route in visited:
                raise pd.DownloadError('request_history_incomplete')
            visited.add(route)
            root,next_links = history_page(self.site.call(route),route)
            for a in root.all('a'):
                ident = bot.request_id(a.attrs.get('href', ''))
                if ident:
                    html=self.site.call('/assist/detail?id='+ident)
                    authenticated(html)
                    item=bot.detail_page(html,ident)
                    if item.get('owner')!=self.owner:
                        raise pd.DownloadError('request_identity_mismatch')
                    if not item.get('doi'):
                        raise pd.DownloadError('request_history_incomplete')
                    if item.get('doi')==meta['doi']:matches.add(ident)
            if not next_links:
                if len(matches) > 1:
                    raise pd.DownloadError('request_duplicate_review')
                if matches:
                    ident = matches.pop()
                    self.detail(ident, meta)
                    return ident
                return None
            if len(next_links) != 1:
                raise pd.DownloadError('request_history_incomplete')
            route = site_path(next_links[0].attrs['href'], '/my/assist-my')
        raise pd.DownloadError('request_history_incomplete')

    def post(self, job, meta, settings):
        # Also constrain restored legacy tasks; never increase their original cap.
        settings = dict(settings, cap=min(settings['cap'], MAX_PAPER_POINTS))
        html = self.site.call('/assist/create')
        root = authenticated(html)
        if '请先处理完毕再发起新的求助' in root.text():
            raise pd.DownloadError('request_pending_acceptance')
        def required(nodes, field):
            nodes = list(nodes)
            if len(nodes) != 1:
                raise pd.DownloadError('request_form_changed:' + field)
            return nodes[0]
        form = required((n for n in root.all('form') if n.attrs.get('id') == 'assist-create-form'), 'form')
        action = required((n for n in root.all('input') if n.attrs.get('id') == 'action-url'), 'action').attrs.get('value')
        try:
            if site_path(action, '/assist/create') != '/assist/create':
                raise ValueError()
        except (ValueError, TypeError, pd.DownloadError):
            raise pd.DownloadError('request_form_changed:action') from None
        fields = {}
        for n in form.all('input'):
            name = n.attrs.get('name', '')
            if name and 'disabled' not in n.attrs and (n.attrs.get('type') == 'hidden'
                    or (n.attrs.get('type') == 'radio' and 'checked' in n.attrs)):
                fields[name] = n.attrs.get('value', '')
        fields['_csrf'] = form_csrf(root, form)
        balance = required((n for n in root.all() if n.attrs.get('id') == 'point-has'), 'balance').text().strip()
        if not balance.isdigit() or settings['reward'] > int(balance):
            raise pd.DownloadError('request_insufficient_points')
        if settings.get('batch') and int(balance) <= 1000:
            raise pd.DownloadError('batch_balance_required')
        # Use the website's current close-date default, not a guessed site lifetime.
        dates = set(re.findall(r'''\$\(\s*["']#Assist-close_at["']\s*\)\s*\.val\(\s*["']([0-9 :\-]+)["']\s*\)''', html))
        dates.update(n.attrs['value'].strip() for n in form.all('input')
                     if n.attrs.get('id') == 'Assist-close_at' and n.attrs.get('value', '').strip())
        if len(dates) != 1:
            raise pd.DownloadError('request_form_changed:close_date')
        close_date = dates.pop()
        try:
            from datetime import datetime
            datetime.strptime(close_date, '%Y-%m-%d %H:%M:%S')
        except ValueError:
            raise pd.DownloadError('request_form_changed:close_date') from None
        fields.update({'Assist[doi]': meta['doi'], 'Assist[title]': meta['title'],
                       'Assist[url]': 'https://doi.org/' + meta['doi'], 'Assist[type]': '1',
                       'Assist[point]': str(settings['reward']), 'Assist[suppl]': '0',
                       'Assist[close_at]': close_date, 'Assist[remark]': '',
                       'Assist[note]': '; '.join(str(meta.get(k, '')) for k in ('journal', 'year'))[:1000]})
        check = self.site.call('/assist/check-before-assist-create', {
            '_csrf': fields['_csrf'], 'title': meta['title'], 'doi': meta['doi'],
            'url': fields['Assist[url]'], 'point': str(settings['reward'])})
        reward = settings['reward']
        if check.get('code') != 0:
            minimum = minimum_reward(check)
            if minimum is None or minimum <= reward:
                raise pd.DownloadError('request_precheck_review')
            required = job['reserved'] + minimum + (2 if settings['fast'] else 0)
            self.progress('minimum_reward_required', minimum=minimum, required_total=required, point_cap=settings['cap'])
            if not settings.get('auto_reward', False):
                raise pd.DownloadError('request_minimum_reward_required')
            if required > settings['cap']:
                raise pd.DownloadError('request_budget_exceeded')
            if minimum > int(balance):
                raise pd.DownloadError('request_insufficient_points')
            self.check_stop()
            reward = minimum
            fields['Assist[point]'] = str(reward)
            check = self.site.call('/assist/check-before-assist-create', {
                '_csrf': fields['_csrf'], 'title': meta['title'], 'doi': meta['doi'],
                'url': fields['Assist[url]'], 'point': str(reward)})
            if check.get('code') != 0:
                raise pd.DownloadError('request_precheck_review')
            self.progress('reward_adjusted', previous=settings['reward'], reward=reward)
        if job['reserved'] + reward + (2 if settings['fast'] else 0) > settings['cap']:
            raise pd.DownloadError('request_budget_exceeded')
        self.check_stop()
        job.update(state='posting_uncertain', reserved=job['reserved'] + reward, actual_reward=reward)
        self.save(job)  # Never replay a post after a crash or an ambiguous receipt.
        self.progress('posting_request', reserved=job['reserved'])
        try:
            result = self.site.call('/assist/create', fields)
            if result.get('code') != 0:
                raise ValueError()
            url = result['data']['url']
            ident = bot.request_id(url)
            if not ident:
                # Successful receipt may link to an intermediate success page;
                # read the user's own list instead of following arbitrary URLs.
                ident = self.existing(meta)
            if not ident:
                raise ValueError()
            self.detail(ident, meta)
        except Exception:
            raise pd.DownloadError('request_post_uncertain') from None
        job.update(state='waiting', request_id=ident)
        self.save(job)

    def ensure(self, meta, settings, existing_checked=False):
        """Create/reconcile once; the durable scheduler owns subsequent polling."""
        job = self.load(meta['doi'])
        if not job.get('request_id'):
            self.progress('checking_existing_requests')
            ident = None if existing_checked else self.existing(meta)
            if ident:
                job.update(request_id=ident, state='waiting')
                self.save(job)
            elif job.get('state') == 'posting_uncertain':
                raise pd.DownloadError('request_post_uncertain')
            else:
                self.post(job, meta, settings)
        return job

    def poll_once(self, cache, job, meta, settings):
        self.check_stop()
        ident = job['request_id']
        html, item = self.detail(ident, meta)
        links = {site_path(n.attrs['href'], '/assist/download')
                 for n in bot.Page(html).root.all('a')
                 if urlsplit(urljoin(bot.BASE, n.attrs.get('href', ''))).path == '/assist/download'}
        if len(links) > 1:
            raise pd.DownloadError('request_multiple_files_review')
        if links:
            return self.receive(cache, links.pop(), job, meta, settings)
        # An answered/accepted post may briefly have no visible download link.
        # Only explicit website closure text proves that tracking should end.
        status = ('closed' if item.get('inactive_reason') == 'skip_closed' else
                  'waiting' if item['state'] == 'waiting' else
                  'answered' if item.get('inactive_reason') == 'skip_answered' else 'unknown')
        observed = dict(status=status, badge=item.get('badge_text', '')[:80])
        if job.get('observed_status') != observed:
            job['observed_status'] = observed
            self.save(job)
            self.progress('request_status_checked', **observed)
        if status == 'closed':
            raise pd.DownloadError('request_closed_without_pdf')
        if status == 'unknown':
            raise pd.DownloadError('request_status_unconfirmed')
        return None

    def acquire(self, cache, doi, stop, settings):
        meta, _ = cached_crossref(cache, doi)
        if meta.get('doi') != doi or not meta.get('title'):
            raise pd.DownloadError('request_metadata_failed')
        job = self.ensure(meta, settings)
        ident = job['request_id']
        deadline = self.clock() + settings['seconds']
        while True:
            result = self.poll_once(cache, job, meta, settings)
            self.progress('waiting_for_file', request_id=ident, reserved=job['reserved'],
                          remaining=max(0, int(deadline-self.clock())))
            if result:
                return result
            remaining = deadline - self.clock()
            if remaining <= 0:
                raise pd.DownloadError('request_wait_expired')
            if stop.wait(min(3, remaining)):
                raise pd.DownloadError('download_cancelled')

    def receive(self, cache, path, job, meta, settings):
        settings = dict(settings, cap=min(settings['cap'], MAX_PAPER_POINTS))
        ids = parse_qs(urlsplit(path).query).get('id', [])
        if len(ids) != 1 or not re.fullmatch(r'[A-Za-z0-9]{4,20}', ids[0]):
            raise pd.DownloadError('request_download_schema_changed')
        file_id = ids[0]
        html = self.site.call(path)
        if browser_only_download_page(html):
            if not (settings.get('receipt_only') or settings.get('official_delivery')) or not hasattr(self.site,'receive_official_pdf'):
                raise pd.DownloadError('request_browser_download_required')
            old=job['files'].get(file_id,{})
            if old.get('token_uncertain'):
                raise pd.DownloadError('request_token_uncertain')
            free_fast=False
            if ((settings['fast'] or settings.get('receipt_only')) and known_fast_download_price(html)
                    and re.search(r'用户积分(?:≥|>=)500,免积分',download_page_text(html))):
                from account_points import balance
                try:
                    free_fast=balance(self.site.call('/assist/create'))>=500
                except ValueError:
                    pass
            self.check_stop()
            target=Path(cache)/('ablesci-'+file_id+'.pdf')
            if not recoverable_size_mismatch(target,meta):
                def record_status(status):
                    if old.get('official_status')!=status:
                        old['official_status']=status
                        job['files'][file_id]=old
                        self.save(job)
                self.site.receive_official_pdf(path,target,self.stop,free_fast,
                    request_id=job['request_id'],on_status=record_status)
            if validate_pdf(target,meta)['status'] not in ('verified','probably_correct'):
                raise pd.DownloadError('download_identity_failed')
            old.update(token_uncertain=False,official_browser=True)
            job['files'][file_id]=old
            self.save(job)
            return dict(pdf=str(target),metadata=meta,source='ablesci',version='unknown')
        config = config_from_page(html, file_id)
        channel = 'highspeed' if settings['fast'] else 'normal'
        old = job['files'].get(file_id, {})
        # Reserve the maximum possible 2 points, including free >=500 accounts.
        # Preserve across resume; do not report the reservation as actual spending.
        if channel == 'highspeed' and not old.get('fast_reserved'):
            if not known_fast_download_price(html):
                raise pd.DownloadError('request_fast_price_changed')
            if job['reserved'] + 2 > settings['cap']:
                raise pd.DownloadError('request_budget_exceeded')
            job['reserved'] += 2
            old['fast_reserved'] = 2
        if old.get('token_uncertain'):
            raise pd.DownloadError('request_token_uncertain')
        self.check_stop()
        old['token_uncertain'] = True
        job['files'][file_id] = old
        self.save(job)
        fields = {'_csrf': config['csrfToken'], 'type': 'assistFile', 'id': file_id,
                  'channel': channel, 'highspeed': '1' if settings['fast'] else '0',
                  'fallback': '0', 'file_server': '0' if settings['fast'] else str(config['defaultServerId'])}
        self.progress('requesting_download', reserved=job['reserved'])
        try:
            response = self.site.call(config['tokenUrl'], fields)
            if response.get('code') != 0:
                raise ValueError()
            url = download_url(response['data'], config, channel)
        except Exception:
            raise pd.DownloadError('request_token_uncertain') from None
        old['token_uncertain'] = False
        self.save(job)
        # Unique per-run path; no remote filename is used as a local path.
        target = Path(cache) / ('ablesci-' + file_id + '.pdf')
        try:
            self.fetch(self.site, url, target, config['expectedSize'], self.stop, self.progress)
        except pd.DownloadError as exc:
            if str(exc) != 'request_file_size_mismatch' or not recoverable_size_mismatch(target, meta):
                raise
            self.progress('download_size_reconciled', expected=config['expectedSize'],
                          actual=target.stat().st_size, validation='strict_pdf_identity')
        return dict(pdf=str(target), metadata=meta, source='ablesci', version='unknown')


def download(root, value, destination, stop, site, owner, command, progress=lambda *a, **kw: None):
    settings = options(command)
    if not site or not owner:
        raise pd.DownloadError('request_login_required')
    request_root = Path(root) / 'accounts' / owner / 'personal-requests'
    store = Requests(request_root, site, owner, stop, progress)
    try:
        # All temporary PDFs belong to this task; only the verified destination
        # copy and tiny request/budget ledger survive normal completion/cancel.
        with tempfile.TemporaryDirectory(prefix='lookup-', dir=request_root) as stage:
            def resolver(cache, doi, stopped):
                existing = store.load(doi)
                if existing.get('request_id') or existing.get('state') == 'posting_uncertain':
                    return store.acquire(cache, doi, stopped, settings)
                try:
                    return pd.lookup(cache, doi, stopped)
                except pd.DownloadError as exc:
                    if str(exc) not in ('no_verified_pdf', 'lookup_timeout', 'lookup_failed'):
                        raise
                    progress('free_sources_exhausted')
                    return store.acquire(cache, doi, stopped, settings)
            result = pd.download(stage, value, destination, stop, resolver=resolver,
                                 progress=lambda phase: progress(phase))
            job = store.load(result['doi'])
            if job.get('request_id'):
                job['state'] = 'saved'
                store.save(job)
                result['request_id'] = job['request_id']
                result['reserved_points'] = job['reserved']
            return result
    finally:
        store.close()
