import json
import io
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from reportlab.pdfgen import canvas
import request_download as rd
import personal_download as pd

AUTH = '<a href="/site/logout">退出</a>'
DOI = '10.1234/request-test'
META = dict(doi=DOI, title='Request Test Article', authors=['Smith'], licenses=[])
SETTINGS = dict(reward=10, cap=50, seconds=300, fast=True)


def detail(files=True, owner='owner1', doi=DOI, waiting=True):
    return AUTH + f'''<input class="assist-id-val" value="REQ123">
    <span class="assist-badge {'assist-badge-waiting' if waiting else ''}">status</span>
    <table class="stable"><tr><td>标题</td><td><a title="复制标题" data-clipboard-text="Request Test Article">title</a></td></tr>
    <tr><td>DOI</td><td><a data-clipboard-text="{doi}">doi</a></td></tr>
    <tr><td>求助人</td><td><a class="show-user-tips" data-id="{owner}">owner</a></td></tr></table>
    ''' + ('<a href="/assist/download?id=FILE12">paper.pdf</a>' if files else '')


CONFIG = dict(tokenUrl='/file/request-download-token', hashid='FILE12', csrfParam='_csrf',
              csrfToken='PRIVATE', expectedSize=10000, defaultServerId='3',
              allowedNodeHosts=['filehub3.ablesci.com', 'filehub11vip.ablesci.com'])
DOWNLOAD = '<script>const config = ' + json.dumps(CONFIG) + ';</script>单个文件高速下载扣 2 积分，同一文件后续高速下载不重复扣分'
CURRENT_PRICE = ('高速通道积分：用户积分＜500，高速下载扣 <b>2</b> 积分，同一文件不重复扣分；'
                 '用户积分≥500，免积分。')
CREATE = AUTH + '''<input id="action-url" value="/assist/create"><span id="point-has">671</span>
<form id="assist-create-form"><input type="hidden" name="_csrf" value="PRIVATE"></form>
<script>$('#Assist-close_at').val('2026-09-15 10:00:00');</script>'''


class FakeSite:
    def __init__(self):
        self.calls = []
        self.listing = AUTH+'<h1>我的文献求助</h1><div class="empty">暂无文献求助</div>'
        self.html = detail()
        self.precheck = dict(code=0)
        self.post_error = False

    def call(self, path, fields=None):
        self.calls.append((path, fields))
        if path == '/my/assist-my':
            return self.listing
        if path == '/assist/detail?id=REQ123':
            return self.html
        if path == '/assist/create':
            if fields is None:
                return CREATE
            if self.post_error:
                raise TimeoutError()
            return dict(code=0, data=dict(url='/assist/detail?id=REQ123'))
        if path == '/assist/check-before-assist-create':
            return self.precheck
        if path == '/assist/download?id=FILE12':
            return DOWNLOAD
        if path == '/file/request-download-token':
            channel = fields['channel']
            return dict(code=0, data=dict(host='https://filehub11vip.ablesci.com/download',
                        token='PRIVATE_DOWNLOAD_TOKEN', output_filename='../../unsafe.pdf',
                        channel=channel, transport='vip' if channel == 'highspeed' else 'normal'))
        raise AssertionError(path)


class RequestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cache = self.root/'cache'
        self.cache.mkdir()
        self.dest = self.root/'论文 PDF'
        self.dest.mkdir()
        self.stop = threading.Event()
        self.site = FakeSite()
        self.events = []
        self.fetch = Mock(side_effect=self.pdf)
        self.store = rd.Requests(self.root/'ledger', self.site, 'owner1', self.stop,
                                lambda phase, **kw: self.events.append((phase, kw)), fetch=self.fetch)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def pdf(self, site, url, target, expected, stop, progress):
        c = canvas.Canvas(str(target))
        c.drawString(20, 800, META['title'] + ' Smith ' + DOI)
        for _ in range(2):
            for y in range(40, 750, 20):
                c.drawString(20, y, 'Methods results discussion references. '*3)
            c.showPage()
        c.save()

    def acquire(self, settings=SETTINGS):
        with patch('request_download.cached_crossref', return_value=(META, False)):
            return self.store.acquire(self.cache, DOI, self.stop, settings)

    def test_real_yii_create_contract_reads_head_csrf_before_js_hidden_insertion(self):
        # Observed 2026-11-12: raw authorized response has only head meta.
        html=('<html><head><meta name="csrf-param" content="_csrf">'
              '<meta name="csrf-token" content="FIXTURE_TOKEN"></head><body>'+
              CREATE.replace('<input type="hidden" name="_csrf" value="PRIVATE">',
                             '<input type="hidden" value="">')+'</body></html>')
        original=self.site.call
        self.site.call=lambda p,f=None: html if p=='/assist/create' and f is None else original(p,f)
        self.acquire()
        checks=[f for p,f in self.site.calls if p=='/assist/check-before-assist-create']
        posts=[f for p,f in self.site.calls if p=='/assist/create' and f]
        self.assertEqual(checks[0]['_csrf'],'FIXTURE_TOKEN')
        self.assertEqual(posts[0]['_csrf'],'FIXTURE_TOKEN')
        self.assertNotIn('',posts[0])

    def test_missing_or_ambiguous_csrf_never_posts_or_spends(self):
        empty=CREATE.replace('<input type="hidden" name="_csrf" value="PRIVATE">','')
        for head in ('', '<head><meta name="csrf-token" content="X"></head>',
                     '<head><meta name="csrf-param" content="other"><meta name="csrf-token" content="X"></head>',
                     '<head><meta name="csrf-param" content="_csrf"><meta name="csrf-token" content="X"><meta name="csrf-token" content="Y"></head>'):
            with self.subTest(head=head):
                original=FakeSite().call
                self.site.calls=[]
                self.site.call=Mock(side_effect=lambda p,f=None: head+empty if p=='/assist/create' and f is None else original(p,f))
                with self.assertRaisesRegex(pd.DownloadError,'request_form_changed:csrf'):
                    self.acquire()
                self.assertEqual(self.store.load(DOI)['reserved'],0)
                self.assertFalse(any(c.args[0]=='/assist/create' and len(c.args)>1 and c.args[1]
                                     for c in self.site.call.call_args_list))

    def test_pending_existing_upload_gate_precedes_csrf_and_never_auto_accepts(self):
        self.site.call=Mock(return_value=AUTH+'您有部分求助已经有人上传文件，但您还尚未处理，请先处理完毕再发起新的求助。')
        with self.assertRaisesRegex(pd.DownloadError,'request_pending_acceptance'):
            self.store.post(self.store.load(DOI),META,SETTINGS)
        self.assertEqual(self.site.call.call_args_list[0].args,('/assist/create',))
        self.assertEqual(self.site.call.call_count,1)
        self.assertEqual(self.store.load(DOI)['reserved'],0)

    def test_post_download_validate_save_complete(self):
        with patch('request_download.cached_crossref', return_value=(META, False)):
            result = pd.download(self.cache, DOI, str(self.dest), self.stop,
                resolver=lambda cache, doi, stop: self.store.acquire(cache, doi, stop, SETTINGS))
        self.assertEqual(result['validation'], 'verified')
        self.assertEqual(Path(result['path']).parent, self.dest.resolve())
        self.assertEqual(self.store.load(DOI)['reserved'], 12)
        posts = [c for c in self.site.calls if c[0] == '/assist/create' and c[1]]
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][1]['Assist[doi]'], DOI)
        self.assertFalse(any('accept' in path for path, fields in self.site.calls))
        self.assertFalse((self.root/'unsafe.pdf').exists())

    def test_existing_request_no_repost(self):
        self.site.listing += '<a href="/assist/detail?id=REQ123">Request Test Article</a>'
        self.acquire()
        self.assertFalse(any(path == '/assist/create' for path, _ in self.site.calls))
        self.assertEqual(self.store.load(DOI)['reserved'], 2)

    def with_download_page(self, html):
        original = self.site.call
        self.site.call = Mock(side_effect=lambda path, fields=None:
                              html if path == '/assist/download?id=FILE12'
                              else original(path, fields))

    def test_current_price_contract_still_reserves_two_and_reuses_reservation(self):
        html = '<script>const config = ' + json.dumps(CONFIG) + ';</script>' + CURRENT_PRICE
        self.with_download_page(html)
        job = dict(doi=DOI, request_id='REQ123', reserved=10, files={})
        self.store.receive(self.cache, '/assist/download?id=FILE12', job, META, SETTINGS)
        self.assertEqual(job['reserved'], 12)  # Free account tiers do not erase the reserve.
        self.assertEqual(job['files']['FILE12']['fast_reserved'], 2)
        self.store.receive(self.cache, '/assist/download?id=FILE12', job, META, SETTINGS)
        self.assertEqual(job['reserved'], 12)

    def test_unknown_or_raised_fast_price_never_reserves_or_requests_token(self):
        config = '<script>const config = ' + json.dumps(CONFIG) + ';</script>'
        for price in (CURRENT_PRICE.replace('<b>2</b>', '<b>5</b>'),
                      CURRENT_PRICE.replace('500', '600'),
                      '高速通道免费，费用以实际扣除为准',
                      '单个文件高速下载扣 2 积分，同一文件后续高速下载不重复扣分；高速下载扣5积分'):
            with self.subTest(price=price):
                self.site = FakeSite()
                self.store.site = self.site
                self.with_download_page(config + price)
                job = dict(doi=DOI, request_id='REQ123', reserved=10, files={})
                with self.assertRaisesRegex(pd.DownloadError, 'request_fast_price_changed'):
                    self.store.receive(self.cache, '/assist/download?id=FILE12', job, META, SETTINGS)
                self.assertEqual(job['reserved'], 10)
                self.assertFalse(job['files'])
                self.assertFalse(any(path == '/file/request-download-token' for path, _ in self.site.calls))

    def test_official_browser_encrypted_page_stops_before_token_or_fast_reserve(self):
        self.with_download_page(DOWNLOAD + '<p>本站所有文件均已加密，必须通过科研通官网下载，请勿使用迅雷等下载工具。</p>')
        for fast in (True, False):
            job = dict(doi=DOI, request_id='REQ123', reserved=10, files={})
            with self.assertRaisesRegex(pd.DownloadError, 'request_browser_download_required'):
                self.store.receive(self.cache, '/assist/download?id=FILE12', job, META, dict(SETTINGS, fast=fast))
            self.assertEqual(job['reserved'], 10)
            self.assertFalse(job['files'])
        self.assertFalse(any(path == '/file/request-download-token' for path, _ in self.site.calls))
        self.fetch.assert_not_called()

    def test_browser_marker_is_specific_and_cannot_be_supplied_only_by_script(self):
        self.assertFalse(rd.browser_only_download_page('<p>Encryption research files</p>'))
        self.assertFalse(rd.browser_only_download_page('<p>所有文件均已加密</p>'))
        self.assertFalse(rd.browser_only_download_page('<script>所有文件均已加密，必须通过科研通官网下载</script>'))
        self.assertFalse(rd.known_fast_download_price('<script>'+CURRENT_PRICE+'</script>'))

    def test_post_timeout_reserves_and_never_reposts_after_restart(self):
        self.site.post_error = True
        with self.assertRaisesRegex(pd.DownloadError, 'post_uncertain'):
            self.acquire()
        self.assertEqual(self.store.load(DOI)['reserved'], 10)
        self.store.close()
        self.store = rd.Requests(self.root/'ledger', self.site, 'owner1', self.stop)
        with self.assertRaisesRegex(pd.DownloadError, 'post_uncertain'):
            self.acquire()
        self.assertEqual(len([c for c in self.site.calls if c[0] == '/assist/create' and c[1]]), 1)

    def test_wait_expiry_retains_request_then_resume_downloads(self):
        self.site.html = detail(files=False)
        self.store.clock = Mock(side_effect=[0, 400, 400])
        with self.assertRaisesRegex(pd.DownloadError, 'wait_expired'):
            self.acquire()
        self.site.html = detail()
        self.store.clock = lambda: 0
        self.acquire()
        self.assertEqual(len([c for c in self.site.calls if c[0] == '/assist/create' and c[1]]), 1)

    def test_cancel_before_any_network(self):
        self.stop.set()
        with self.assertRaisesRegex(pd.DownloadError, 'cancelled'):
            self.acquire()
        self.assertEqual(self.site.calls, [])

    def test_wrong_owner_blocks_download(self):
        self.store.save(dict(doi=DOI, request_id='REQ123', reserved=10, files={}))
        self.site.html = detail(owner='other')
        with self.assertRaisesRegex(pd.DownloadError, 'identity_mismatch'):
            self.acquire()
        self.fetch.assert_not_called()

    def test_changed_doi_blocks_download(self):
        self.store.save(dict(doi=DOI, request_id='REQ123', reserved=10, files={}))
        self.site.html = detail(doi='10.1234/other')
        with self.assertRaisesRegex(pd.DownloadError, 'identity_mismatch'):
            self.acquire()

    def test_precheck_confirmation_never_silently_increases_reward(self):
        self.site.precheck = dict(code=2, point=50)
        with self.assertRaisesRegex(pd.DownloadError, 'precheck_review'):
            self.acquire()
        self.assertEqual(self.store.load(DOI)['reserved'], 0)
        self.assertFalse(any(path == '/assist/create' and fields for path, fields in self.site.calls))

    def test_fast_budget_counts_reward(self):
        with self.assertRaisesRegex(pd.DownloadError, 'budget_exceeded'):
            self.acquire(dict(SETTINGS, cap=10))
        self.assertFalse(any(path == '/file/request-download-token' for path, _ in self.site.calls))

    def minimum_prompt(self, value=30):
        return dict(code=2, point=value, content_html=f'积分不符合最低要求提醒：最低需要 <b>{value}</b> 积分')

    def test_minimum_parser_rejects_ambiguous_confirmation(self):
        self.assertEqual(rd.minimum_reward(self.minimum_prompt()),30)
        for prompt in (dict(code=2,point=30),dict(self.minimum_prompt(),point=True),
                       dict(self.minimum_prompt(),point=40),dict(self.minimum_prompt(),code=1),
                       dict(self.minimum_prompt(),content_html='重复求助。积分不符合最低要求，最低需要30积分')):
            self.assertIsNone(rd.minimum_reward(prompt))

    def test_auto_reward_requires_optin_and_records_minimum(self):
        self.site.precheck=self.minimum_prompt()
        with self.assertRaisesRegex(pd.DownloadError,'minimum_reward_required'):
            self.acquire()
        self.assertEqual(self.store.load(DOI)['reserved'],0)
        self.assertIn(('minimum_reward_required',dict(minimum=30,required_total=32,point_cap=50)),self.events)

    def test_auto_reward_rechecks_before_single_post(self):
        original=self.site.call
        def call(path,fields=None):
            if path=='/assist/check-before-assist-create':
                self.site.precheck=self.minimum_prompt() if fields['point']=='10' else dict(code=0)
            return original(path,fields)
        self.site.call=call
        self.acquire(dict(SETTINGS,auto_reward=True))
        posts=[f for p,f in self.site.calls if p=='/assist/create' and f]
        self.assertEqual(len(posts),1)
        self.assertEqual(posts[0]['Assist[point]'],'30')
        self.assertEqual(self.store.load(DOI)['actual_reward'],30)
        self.assertEqual(self.store.load(DOI)['reserved'],32)

    def test_auto_reward_budget_includes_fast_fee(self):
        self.site.precheck=self.minimum_prompt(50)
        with self.assertRaisesRegex(pd.DownloadError,'budget_exceeded'):
            self.acquire(dict(SETTINGS,auto_reward=True))
        self.assertFalse(any(p=='/assist/create' and f for p,f in self.site.calls))
        self.assertEqual(self.store.load(DOI)['reserved'],0)

    def test_second_confirmation_does_not_post_or_loop(self):
        self.site.precheck=self.minimum_prompt()
        with self.assertRaisesRegex(pd.DownloadError,'precheck_review'):
            self.acquire(dict(SETTINGS,auto_reward=True))
        self.assertEqual(sum(p=='/assist/check-before-assist-create' for p,f in self.site.calls),2)
        self.assertFalse(any(p=='/assist/create' and f for p,f in self.site.calls))

    def adjusted_acquire(self, minimum, fast=True, cap=120):
        original=self.site.call
        def call(path, fields=None):
            if path=='/assist/check-before-assist-create':
                self.site.precheck=self.minimum_prompt(minimum) if fields['point']=='10' else dict(code=0)
            return original(path,fields)
        self.site.call=call
        return self.acquire(dict(SETTINGS,cap=cap,fast=fast,auto_reward=True))

    def test_118_reward_plus_fast_fits_120(self):
        self.adjusted_acquire(118)
        self.assertEqual(self.store.load(DOI)['reserved'],120)
        self.assertEqual(self.store.load(DOI)['actual_reward'],118)

    def test_120_reward_without_fast_fits(self):
        # Normal-channel fixture uses an allowed normal node, not the VIP node.
        with patch('request_download.download_url',return_value='https://filehub3.ablesci.com/download'):
            self.adjusted_acquire(120,fast=False)
        self.assertEqual(self.store.load(DOI)['reserved'],120)

    def test_120_reward_plus_fast_never_posts(self):
        with self.assertRaisesRegex(pd.DownloadError,'budget_exceeded'):
            self.adjusted_acquire(120)
        self.assertFalse(any(p=='/assist/create' and f for p,f in self.site.calls))

    def test_legacy_large_cap_cannot_post_over_120(self):
        with self.assertRaisesRegex(pd.DownloadError,'budget_exceeded'):
            self.adjusted_acquire(121,fast=False,cap=1000)
        self.assertEqual(self.store.load(DOI)['reserved'],0)
        self.assertFalse(any(p=='/assist/create' and f for p,f in self.site.calls))

    def test_legacy_large_cap_cannot_reserve_fast_fee_over_120(self):
        job=dict(doi=DOI,request_id='REQ123',reserved=120,files={})
        with self.assertRaisesRegex(pd.DownloadError,'budget_exceeded'):
            self.store.receive(self.cache,'/assist/download?id=FILE12',job,META,dict(SETTINGS,cap=1000))
        self.assertFalse(any(p=='/file/request-download-token' for p,f in self.site.calls))

    def test_adjusted_reward_checks_balance(self):
        original=self.site.call
        def call(path,fields=None):
            result=original(path,fields)
            return result.replace('>671<','>60<') if path=='/assist/create' and fields is None else result
        self.site.call=call
        self.site.precheck=self.minimum_prompt(100)
        with self.assertRaisesRegex(pd.DownloadError,'insufficient_points'):
            self.acquire(dict(SETTINGS,cap=120,auto_reward=True))
        self.assertEqual(self.store.load(DOI)['reserved'],0)

    def test_corrupt_token_keeps_uncertainty_no_recharge(self):
        call = self.site.call
        self.site.call = lambda path, fields=None: ({'code': 0, 'data': {}} if path == '/file/request-download-token' else call(path, fields))
        with self.assertRaisesRegex(pd.DownloadError, 'token_uncertain'):
            self.acquire()
        self.site.call = Mock(wraps=call)
        with self.assertRaisesRegex(pd.DownloadError, 'token_uncertain'):
            self.acquire()
        self.assertFalse(any(c.args[0] == '/file/request-download-token' for c in self.site.call.call_args_list))
        self.assertEqual(self.store.load(DOI)['reserved'], 12)

    def test_ledger_contains_no_secrets(self):
        self.acquire()
        text = self.store.db.execute('SELECT data FROM requests').fetchone()[0]
        self.assertNotIn('PRIVATE', text)
        self.assertNotIn('filehub', text)

    def test_multiple_files_no_automatic_choice(self):
        self.store.save(dict(doi=DOI, request_id='REQ123', reserved=10, files={}))
        self.site.html += '<a href="/assist/download?id=OTHER1">other.pdf</a>'
        with self.assertRaisesRegex(pd.DownloadError, 'multiple_files_review'):
            self.acquire()

    def test_closed_without_file_no_new_request(self):
        self.store.save(dict(doi=DOI, request_id='REQ123', reserved=10, files={}))
        self.site.html = detail(files=False, waiting=False).replace('>status<', '>已关闭<')
        with self.assertRaisesRegex(pd.DownloadError, 'closed_without_pdf'):
            self.acquire()

    def test_answered_missing_link_is_not_closed_and_later_downloads(self):
        job = dict(doi=DOI, request_id='REQ123', reserved=10, files={})
        for badge in ('待确认', '已应助', '已采纳'):
            self.site.html = detail(files=False, waiting=False).replace('>status<', '>'+badge+'<')
            self.assertIsNone(self.store.poll_once(self.cache, job, META, SETTINGS))
            self.assertEqual(job['observed_status']['status'], 'answered')
        self.site.html = detail(files=True, waiting=False).replace('>status<', '>已采纳<')
        result = self.store.poll_once(self.cache, job, META, SETTINGS)
        self.assertTrue(Path(result['pdf']).exists())
        self.assertFalse(any(p == '/assist/create' for p, _ in self.site.calls))

    def test_unknown_badge_requires_recheck_not_closure(self):
        job = dict(doi=DOI, request_id='REQ123', reserved=10, files={})
        self.site.html = detail(files=False, waiting=False)
        with self.assertRaisesRegex(pd.DownloadError, 'request_status_unconfirmed'):
            self.store.poll_once(self.cache, job, META, SETTINGS)
        self.assertEqual(job['observed_status']['status'], 'unknown')

    def test_options_invalid(self):
        for update in ({'reward': 0}, {'point_cap': 9}, {'point_cap': 121}, {'point_cap': 1000}, {'wait_minutes': float('nan')}, {'fast': 'yes'}, {'reward': True}):
            command = dict(reward=10, point_cap=50, wait_minutes=5, fast=True, **{})
            command.update(update)
            with self.assertRaisesRegex(pd.DownloadError, 'invalid_request_options'):
                rd.options(command)

    def test_token_url_blocks_untrusted_hosts_and_credentials(self):
        for host in ('http://filehub3.ablesci.com/x', 'https://evil.example/x', 'https://user@filehub3.ablesci.com/x', 'https://filehub3.ablesci.com:999/x'):
            with self.assertRaisesRegex(pd.DownloadError, 'schema_changed'):
                rd.download_url(dict(host=host, transport='normal', channel='normal', token='SECRET', output_filename='x.pdf'), CONFIG, 'normal')

    def test_free_success_never_calls_site(self):
        def lookup(cache, doi, stop):
            target = cache/'oa.pdf'
            self.pdf(None, None, target, 0, stop, None)
            return dict(pdf=str(target), metadata=META)
        with patch('request_download.pd.lookup', side_effect=lookup):
            result = rd.download(self.root, DOI, str(self.dest), self.stop, self.site, 'owner1',
                                 dict(reward=10, point_cap=50, wait_minutes=5, fast=True))
        self.assertEqual(result['validation'], 'verified')
        self.assertEqual(self.site.calls, [])
        self.assertEqual(list((self.root/'accounts/owner1/personal-requests').glob('lookup-*')), [])

    def test_no_session_cannot_spend(self):
        with self.assertRaisesRegex(pd.DownloadError, 'login_required'):
            rd.download(self.root, DOI, str(self.dest), self.stop, None, None,
                        dict(reward=10, point_cap=50, wait_minutes=5, fast=True))

    def test_invalid_destination_never_posts(self):
        with self.assertRaisesRegex(pd.DownloadError, 'invalid_download_directory'):
            rd.download(self.root, DOI, 'relative', self.stop, self.site, 'owner1',
                        dict(reward=10, point_cap=50, wait_minutes=5, fast=True))
        self.assertEqual(self.site.calls, [])

    def test_login_expired_history_cannot_post(self):
        self.site.listing = '<form id="login-form">login</form>'
        with self.assertRaisesRegex(pd.DownloadError, 'request_login_required'):
            self.acquire()
        self.assertFalse(any(fields for _, fields in self.site.calls))

    def test_pagination_loop_blocks_post(self):
        self.site.listing += '<a rel="next" href="/my/assist-my">下一页</a>'
        with self.assertRaisesRegex(pd.DownloadError, 'history_incomplete'):
            self.acquire()

    def test_corrupt_config_does_not_issue_token(self):
        for html in ('no config', '<script>const config = {};</script>', DOWNLOAD.replace('FILE12', 'OTHER1')):
            with self.assertRaisesRegex(pd.DownloadError, 'schema_changed'):
                rd.config_from_page(html, 'FILE12')

    def test_stream_uses_no_cookie_opener_for_node(self):
        response = io.BytesIO(b'%PDF-' + b'x' * 2000)
        response.status = 200
        response.headers = {}
        opener = Mock()
        opener.open.return_value = response
        self.site.opener = Mock(side_effect=AssertionError('must not send cookies'))
        target = self.cache/'stream.pdf'
        with patch('request_download.request.build_opener', return_value=opener):
            rd.transfer(self.site, 'https://filehub3.ablesci.com/download?token=SECRET',
                        target, 2005, self.stop, lambda *a, **kw: None)
        self.assertEqual(target.stat().st_size, 2005)
        self.site.opener.assert_not_called()

    def test_stream_truncation_fails(self):
        response = io.BytesIO(b'%PDF-' + b'x' * 1000)
        response.status = 200
        response.headers = {}
        opener = Mock()
        opener.open.return_value = response
        with patch('request_download.request.build_opener', return_value=opener), \
             self.assertRaisesRegex(pd.DownloadError, 'file_size_mismatch'):
            rd.transfer(self.site, 'https://filehub3.ablesci.com/file?token=SECRET',
                        self.cache/'short.pdf', 2005, self.stop, lambda *a, **kw: None)


if __name__ == '__main__':
    unittest.main()
