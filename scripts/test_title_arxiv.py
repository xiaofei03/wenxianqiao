import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from contextlib import closing
from unittest.mock import Mock, patch
from reportlab.pdfgen import canvas
from arxiv_identity import from_doi, matches, page_matches
from free_sources import FreeSources
from paper_core import validate_pdf
from title_search import query_text, candidate, ranked, search, records
from desktop_worker import DesktopWorker
from test_request_download import CREATE, META, SETTINGS, FakeSite
import request_download as rd
import personal_download as pd

ARXIV = dict(doi='10.48550/arxiv.2608.29843',title='The Price of Intelligence',authors=['Zhu'],url='https://arxiv.org/abs/2608.29843')

class ArxivTests(unittest.TestCase):
    def test_alias_versions(self):
        self.assertEqual(from_doi(ARXIV['doi']), '2608.29843')
        self.assertTrue(matches('2608.29843','2608.29843v2'))
        self.assertFalse(matches('2608.29843v1','2608.29843v2'))
        self.assertFalse(matches('2608.29843','2608.298430'))
        self.assertTrue(matches('hep-th/9901001','hep-th/9901001v2'))
        self.assertIsNone(from_doi('10.9999/arxiv.2608.29843'))

    def test_page_requires_official_host_and_matching_id(self):
        values={'citation_arxiv_id':'2608.29843v1'}
        self.assertTrue(page_matches(ARXIV['doi'],values,ARXIV['url']))
        for url in ('https://evil.test/abs/2608.29843','https://arxiv.org/abs/2608.99999','https://arxiv.org.evil.test/abs/2608.29843'):
            self.assertFalse(page_matches(ARXIV['doi'],values,url))
        self.assertFalse(page_matches(ARXIV['doi'],{},ARXIV['url']))

    def test_provider_accepts_id_without_doi_and_rejects_conflicts(self):
        tags='<meta name="citation_title" content="The Price of Intelligence"><meta name="citation_arxiv_id" content="2608.29843"><meta name="citation_pdf_url" content="https://arxiv.org/pdf/2608.29843">'
        with tempfile.TemporaryDirectory() as root:
            client=FreeSources(root,{})
            for markup,expected in [(tags,1),(tags.replace('The Price','Wrong Price'),0),
                                    (tags+'<meta name="citation_doi" content="10.1234/wrong">',0),
                                    (tags.replace('/pdf/2608.29843','/pdf/2608.12345'),0)]:
                client.fetch=Mock(return_value=(markup.encode(),ARXIV['url']))
                found,_=client.provider('publisher_metadata',ARXIV,time.monotonic()+2)
                self.assertEqual(len(found),expected)
                if found: self.assertEqual(found[0]['version'],'submittedVersion')

    def pdf(self, path, front, reference=''):
        c=canvas.Canvas(str(path)); c.drawString(20,800,front)
        for page in range(3):
            for y in range(40,750,20): c.drawString(20,y,'Methods results and discussion of prices in the market. '*2)
            c.showPage()
            if page==1: c.drawString(20,800,reference)
        c.save()

    def test_pdf_alias_does_not_fabricate_literal_doi(self):
        with tempfile.TemporaryDirectory() as root:
            file=Path(root)/'paper.pdf'
            self.pdf(file,'The Price of Intelligence Zhu arXiv:2608.29843v1')
            check=validate_pdf(file,ARXIV)
            self.assertEqual(check['status'],'verified'); self.assertFalse(check['doi_match'])
            self.assertEqual(check['identity_match_method'],'opening_arxiv_id')
            self.assertEqual(validate_pdf(file,dict(ARXIV,doi=ARXIV['doi']+'v2'))['reason'],'opening_arxiv_conflicts')

    def test_pdf_wrong_identity_or_reference_only_cannot_pass(self):
        with tempfile.TemporaryDirectory() as root:
            file=Path(root)/'paper.pdf'
            for front in ('The Price of Intelligence Zhu arXiv:2608.12345',
                          'Wrong title Zhu arXiv:2608.29843',
                          'The Price of Intelligence Smith arXiv:2608.29843',
                          'The Price of Intelligence Zhu 10.1234/wrong arXiv:2608.29843'):
                self.pdf(file,front)
                self.assertNotEqual(validate_pdf(file,ARXIV)['status'],'verified')
            self.pdf(file,'The Price of Intelligence Zhu','arXiv:2608.29843')
            self.assertEqual(validate_pdf(file,ARXIV)['status'],'probably_correct')

class TitleTests(unittest.TestCase):
    def test_input_bounds_and_untrusted_values(self):
        for value in ('','xx','x'*301,None,'abc\x00def'):
            with self.assertRaises(ValueError): query_text(value)
        self.assertEqual(query_text('  Title\n  search  '),'Title search')
        self.assertIsNone(candidate('no DOI','Title','','','','',''))
        row=candidate('https://doi.org/10.1234/TEST','<i>Title</i> &amp; Test','','','','','')
        self.assertEqual(row['doi'],'10.1234/test'); self.assertEqual(row['title'],'Title & Test')

    def test_ranking_deduplicates_without_merging_versions(self):
        items=[candidate('10.1234/'+str(i),'Another topic','','','','Crossref','') for i in range(20)]
        exact=candidate('10.1234/exact','The Price of Intelligence','','','','DataCite','Preprint')
        near=candidate('10.1234/near','The Price of Intelligence in Markets','','','','','')
        rows=ranked(exact['title'],items+[exact,exact,near])
        self.assertEqual(len(rows),15); self.assertEqual(rows[0]['doi'],exact['doi']); self.assertEqual(rows[1]['doi'],near['doi'])

    def test_all_provider_shapes(self):
        fixtures={'crossref':{'message':{'items':[{'DOI':'10.1234/a','title':['Title A'],'author':[{'family':'Zhu'}],'published':{'date-parts':[[2026]]}}]}},
                  'datacite':{'data':[{'attributes':{'doi':'10.1234/b','titles':[{'title':'Title B'}],'creators':[{'name':'Zhu'}],'publicationYear':2026}}]},
                  'openalex':{'results':[{'doi':'https://doi.org/10.1234/c','display_name':'Title C','publication_year':2026}]}}
        for source,data in fixtures.items():
            rows=records(source,data); self.assertEqual(len(rows),1); self.assertEqual(rows[0]['year'],'2026')

    def test_partial_failures_do_not_erase_success_or_start_download(self):
        def fetch(source,url,headers,deadline,events):
            if source=='crossref': return json.dumps({'message':{'items':[{'DOI':'10.1234/test','title':['Title Test']}]}}).encode(),url
            events.append({'status':'rate_limited'}); return None
        with tempfile.TemporaryDirectory() as root:
            result=search(root,'Title Test',fetch=fetch)
            self.assertEqual(len(result['results']),1)
            self.assertEqual(sum(p['status']=='rate_limited' for p in result['providers']),2)

    def test_deadline_does_not_wait_for_slow_channel(self):
        done=threading.Event()
        def fetch(*args): done.wait(.4); return None
        with tempfile.TemporaryDirectory() as root:
            started=time.monotonic(); result=search(root,'Title Test',fetch=fetch,seconds=.02)
            self.assertLess(time.monotonic()-started,.2); done.set()
            self.assertEqual(len(result['providers']),3)

    def test_worker_search_is_independent_of_help_and_single_flight(self):
        finished=threading.Event(); entered=threading.Event()
        def lookup(*args,**kwargs): entered.set(); finished.wait(2); return dict(results=[],providers=[])
        with tempfile.TemporaryDirectory() as root,patch('personal_download.lookup',side_effect=lookup):
            events=[]; worker=DesktopWorker(root,events.append); worker.busy.set()
            worker.invitation.active=True
            start=time.monotonic(); worker.accept(dict(action='title_search',query='Title Test',request_id='one'))
            self.assertLess(time.monotonic()-start,.1); self.assertTrue(entered.wait(1))
            worker.accept(dict(action='title_search',query='Title Test',request_id='two'))
            self.assertTrue(any(e.get('error')=='title_search_busy' for e in events))
            self.assertTrue(worker.commands.empty()); self.assertTrue(worker.busy.is_set()); self.assertIsNone(worker.site)
            finished.set()
            with worker.title_lock: pass

    def test_worker_cache_does_not_repeat_network(self):
        with tempfile.TemporaryDirectory() as root, patch('personal_download.lookup') as lookup:
            events=[]; worker=DesktopWorker(root,events.append)
            worker.invitation.active=True
            worker.title_cache['title test']=(time.monotonic(),dict(results=[{'doi':'10.1234/test'}],providers=[]))
            worker.accept(dict(action='title_search',query='Title Test',request_id='cached'))
            lookup.assert_not_called(); self.assertTrue(events[-1]['cached'])

class FormTests(unittest.TestCase):
    def test_form_variants_and_fail_before_post(self):
        variants=[CREATE,CREATE.replace("$('#Assist-close_at').val('", '$ ("#Assist-close_at").val("').replace("');", '");').replace('$ (','$('),
                  CREATE.replace("<input type=\"hidden\"",'<input id="Assist-close_at" value="2026-09-15 10:00:00"><input type="hidden"')]
        with tempfile.TemporaryDirectory() as root, closing(rd.Requests(
                Path(root),FakeSite(),'owner1',threading.Event())) as requests:
            for markup in variants:
                with patch.object(requests.site,'call',side_effect=lambda p,f=None: markup if f is None else (_ for _ in ()).throw(pd.DownloadError('passed_form'))):
                    with self.assertRaisesRegex(pd.DownloadError,'passed_form'): requests.post({'reserved':0},META,SETTINGS)
            for markup,field in [(CREATE.replace('assist-create-form','different'),'form'),
                                 (CREATE.replace('name="_csrf"','name="invalid"'),'csrf'),
                                 (CREATE.replace('2026-09-15 10:00:00','2026-99-15 10:00:00'),'close_date'),
                                 (CREATE.replace('/assist/create','https://evil.test/assist/create'),'action')]:
                with patch.object(requests.site,'call',return_value=markup) as call:
                    with self.assertRaisesRegex(pd.DownloadError,'request_form_changed:'+field): requests.post({'reserved':0},META,SETTINGS)
                    self.assertEqual(call.call_count,1)
