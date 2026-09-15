"""Offline transport/scheduling regressions. No credentials or live requests."""
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import MagicMock, Mock, patch
import urllib.error

from core_api import parse_outputs, search_candidates
from free_sources import FreeSources, NotPDFResponse, _download_bytes, candidate_priority
from lookup_evidence import summarize
from lookup_state import LookupState
from publisher_priority import PublisherStats


class CircuitTests(unittest.TestCase):
    host = 'api.unpaywall.org'

    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.now = 1000
        self.enterContext(patch('lookup_state.time.time',side_effect=lambda:self.now))
        self.state = LookupState(self.root)

    def failures(self, n=3):
        for _ in range(n):
            token, reason = self.state.admit(self.host)
            self.assertIsNone(reason)
            self.state.observe_host(self.host,'timeout')
            self.state.release(token)

    def test_three_timeouts_share_cooldown_across_instances(self):
        self.failures()
        other = LookupState(self.root)
        self.assertEqual(other.admit(self.host),(None,'shared_host_cooldown'))
        self.assertIsNotNone(other.admit('api.openalex.org')[0])

    def test_single_half_open_probe_then_success_reopens_two_slots(self):
        self.failures()
        self.now += 60
        probe, reason = self.state.admit(self.host)
        self.assertIsNone(reason)
        self.assertEqual(LookupState(self.root).admit(self.host),(None,'shared_host_probe_busy'))
        self.state.observe_host(self.host,'received')
        self.state.release(probe)
        self.assertIsNotNone(self.state.admit(self.host)[0])
        self.assertIsNotNone(self.state.admit(self.host)[0])
        self.assertEqual(self.state.admit(self.host),(None,'shared_host_busy'))

    def test_failed_probe_backs_off_exponentially_with_bound(self):
        self.failures()
        for delay in (120,240,300,300):
            with self.state.connect() as db:
                self.now = db.execute('SELECT cooldown FROM hosts WHERE host=?',(self.host,)).fetchone()[0]
            self.failures(1)
            with self.state.connect() as db:
                until = db.execute('SELECT cooldown FROM hosts WHERE host=?',(self.host,)).fetchone()[0]
            self.assertEqual(until-self.now,delay)

    def test_late_success_does_not_erase_open_circuit(self):
        self.failures()
        self.state.observe_host(self.host,'received')
        self.assertEqual(self.state.admit(self.host),(None,'shared_host_cooldown'))

    def test_retry_after_never_shortened_and_repeated_429_increases_backoff(self):
        self.state.observe_host(self.host,'rate_limited','3600')
        self.now += 61
        self.assertEqual(self.state.admit(self.host),(None,'shared_host_cooldown'))
        self.now = 4600
        self.state.observe_host(self.host,'rate_limited','1')
        with self.state.connect() as db:
            until = db.execute('SELECT cooldown FROM hosts WHERE host=?',(self.host,)).fetchone()[0]
        self.assertEqual(until-self.now,120)

    def test_dead_probe_lease_expiry_allows_recovery(self):
        self.failures()
        self.now += 60
        self.assertIsNotNone(self.state.admit(self.host,lease_seconds=30)[0])
        self.now += 31
        self.assertIsNotNone(self.state.admit(self.host)[0])

    def test_not_found_is_a_healthy_transport_probe_not_an_oa_hit(self):
        self.failures()
        self.now += 60
        probe,_ = self.state.admit(self.host)
        self.state.observe_host(self.host,'not_found')
        self.state.release(probe)
        self.assertIsNotNone(self.state.admit(self.host)[0])
        self.assertIsNotNone(self.state.admit(self.host)[0])

    def test_atomic_single_probe_under_concurrent_readers(self):
        from concurrent.futures import ThreadPoolExecutor
        self.failures()
        self.now += 60
        readers = [LookupState(self.root) for _ in range(8)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda state:state.admit(self.host),readers))
        self.assertEqual(sum(token is not None for token,_ in results),1)

    def test_health_resets_consecutive_failures(self):
        self.failures(2)
        self.state.observe_host(self.host,'received')
        self.failures(2)
        self.assertIsNotNone(self.state.admit(self.host)[0])

    def test_no_circuit_for_absent_pdf_or_site_write_hosts(self):
        for outcome in ('not_found','not_pdf','access_denied','tls_certificate_error'):
            for _ in range(4): self.state.observe_host(self.host,outcome)
        for _ in range(4): self.state.observe_host('www.ablesci.com','timeout')
        with self.state.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM host_health').fetchone()[0],0)

    def test_fetch_integrates_cross_child_circuit_without_network(self):
        for _ in range(3):
            source = FreeSources(self.root,config={})
            source.shared = LookupState(self.root)
            with patch('free_sources.download_bytes',side_effect=TimeoutError):
                events = []
                self.assertIsNone(source.fetch('unpaywall','https://api.unpaywall.org/v2/fixture',{},time.monotonic()+10,events))
                self.assertEqual(events[-1]['status'],'timeout')
        with patch('free_sources.download_bytes') as download:
            events = []
            source.fetch('unpaywall','https://api.unpaywall.org/v2/fixture',{},time.monotonic()+10,events)
            download.assert_not_called()
            self.assertEqual(events[-1]['status'],'shared_host_cooldown')
            self.assertTrue(summarize(events)['transient_failure'])

    def test_half_open_status_is_transient_not_negative_pdf_evidence(self):
        self.assertTrue(summarize([{'source':'unpaywall','status':'shared_host_probe_busy'}])['transient_failure'])


class EarlyPDFTests(unittest.TestCase):
    def read(self, chunks, *, pdf=True, headers=None, response_headers=None, status=200):
        response = MagicMock()
        response.__enter__.return_value = response
        response.status = status
        response.headers = response_headers or {'Content-Type':'text/html'}
        response.geturl.return_value = 'https://example.org/file'
        response.read1.side_effect = chunks
        self.response = response
        opener = self.enterContext(patch('free_sources.request.build_opener'))
        opener.return_value.open.return_value = response
        return _download_bytes('https://example.org/file',headers or {},time.monotonic()+5,100000,2,expect_pdf=pdf)

    def test_html_early_stop_closes_response_before_large_tail(self):
        with self.assertRaises(NotPDFResponse):
            self.read([b'<!DOCTYPE html><html>',AssertionError('must not read full HTML')])
        self.assertEqual(self.response.read1.call_count,1)
        self.response.__exit__.assert_called_once()

    def test_split_signature_is_recognized(self):
        with self.assertRaises(NotPDFResponse):
            self.read([b'\xef\xbb\xbf \n<ht',b'ml><body>',AssertionError('too much read')])
        self.assertEqual(self.response.read1.call_count,2)

    def test_pdf_is_not_rejected_because_of_wrong_mime(self):
        data,_ = self.read([b'%PD',b'F-1.7\n<ht',b'ml pdf contents',b''])
        self.assertTrue(data.startswith(b'%PDF-'))

    def test_metadata_html_and_pdf_range_are_not_early_rejected(self):
        self.assertEqual(self.read([b'<html>',b''],pdf=False)[0],b'<html>')
        self.assertEqual(self.read([b'<html>',b''],headers={'Range':'bytes=100-105'},
            response_headers={'Content-Range':'bytes 100-105/200'},status=206)[0],b'<html>')

    def test_size_limit_still_enforced(self):
        with self.assertRaisesRegex(ValueError,'response_too_large'):
            self.read([b'%PDF-'+b'x'*100001])

    def test_fetch_labels_html_without_marking_host_broken(self):
        with tempfile.TemporaryDirectory() as root:
            source = FreeSources(root,config={})
            source.shared = Mock()
            source.shared.admit.return_value = ('lease',None)
            with patch('free_sources.download_bytes',side_effect=NotPDFResponse):
                events = []
                source.fetch('publisher','https://example.org/file',{},time.monotonic()+5,events,pdf=True)
            self.assertEqual(events[-1]['status'],'not_pdf')
            source.shared.observe_host.assert_not_called()
            source.shared.release.assert_called_once_with('lease')


class EvidenceAndRankingTests(unittest.TestCase):
    def test_core_diagnostics_distinguish_each_identity_rejection_without_relaxing(self):
        meta = dict(doi='10.1234/test',title='Correct title')
        rows = [None, {'title':'Secret title'}, {'doi':'10.1234/other'},
                {'doi':meta['doi']},dict(meta,title='Wrong secret title')]
        found,stats = parse_outputs({'results':rows},meta)
        self.assertEqual(found,[])
        for key in ('invalid_record','doi_missing','doi_mismatch','title_missing','title_mismatch'):
            self.assertEqual(stats[key],1)
        fetch = Mock(return_value=(json.dumps({'results':rows}).encode(),'https://api.core.ac.uk'))
        _,events = search_candidates(fetch,meta,'fake-secret',time.monotonic()+10)
        summary = summarize(events)
        self.assertEqual(summary['channels'][0]['reason_code'],'identity_mismatch')
        self.assertEqual(summary['channels'][0]['record_counts']['doi_missing'],1)
        self.assertNotIn('secret',json.dumps(summary))

    def test_core_invalid_json_vs_schema(self):
        for payload,reason in ((b'{','invalid_json'),(b'{}','invalid_schema')):
            _,events = search_candidates(Mock(return_value=(payload,'')),
                dict(doi='10.1234/test',title='Test'),'fake-key',time.monotonic()+10)
            self.assertEqual(events[-1]['reason_code'],reason)

    def test_pending_candidates_use_evidence_without_publisher_bias(self):
        plain = dict(source='publisher',url='https://example.org/download',version='unknown')
        direct = dict(plain,url='https://example.org/file.pdf')
        version = dict(plain,version='publishedVersion')
        pmc = dict(direct,source='pmc_cloud',expected_md5='fixture')
        backup = dict(direct,source='core',fallback_only=True)
        self.assertEqual(sorted([backup,plain,direct,version,pmc],key=candidate_priority),[pmc,version,direct,plain,backup])
        self.assertEqual(candidate_priority(dict(direct,publisher='popular')),candidate_priority(direct))

    def test_bad_candidate_url_does_not_break_sorting_valid_candidates(self):
        good = dict(source='publisher',version='unknown',url='https://example.org/a.pdf')
        for bad_url in ('https://[broken',None,{},12):
            bad = dict(good,url=bad_url)
            self.assertEqual(sorted([bad,good],key=candidate_priority),[good,bad])

    def test_reused_pdf_preserves_lookup_stats_and_upload_success(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        stats = PublisherStats(db)
        stats.record('10.1234/test','Example','ready',14.54)
        stats.record('10.1234/test','Example','ready',0,True,reused=True)
        stats.record('10.1234/test','Example','ready',0,False,reused=True)
        row = stats.summary()['example']
        self.assertEqual(row['mean_seconds'],14.54)
        self.assertEqual(row['uploaded'],1)
        self.assertEqual(row['samples'],1)

    def test_unknown_old_zero_duration_is_excluded_not_invented(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        stats = PublisherStats(db)
        db.execute('INSERT INTO publisher_trials VALUES(?,?,?,?,?,?)',('10.1234/old','example',1,1,0,0))
        self.assertIsNone(stats.summary()['example']['mean_seconds'])
        stats.record('10.1234/new','Example','ready',10)
        self.assertEqual(stats.summary()['example']['mean_seconds'],10)


if __name__ == '__main__': unittest.main()
