import json
import time
import unittest
from unittest.mock import Mock
from core_api import api_headers,parse_outputs,retry_seconds,search_candidates


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.meta=dict(doi='10.1234/example',title='A Research Article')
        self.record=dict(id=123,doi=self.meta['doi'],title=self.meta['title'],
                         downloadUrl='https://core.ac.uk/download/123.pdf',
                         sourceFulltextUrls=['https://archive.example/paper.pdf','https://orcid.org/123'])

    def test_originals_before_documented_api_fallback(self):
        found,stats=parse_outputs({'results':[self.record,self.record]},self.meta)
        self.assertEqual(len(found),2)
        self.assertEqual(found[0]['url'],'https://archive.example/paper.pdf')
        self.assertFalse(found[0]['fallback_only'])
        self.assertEqual(found[1]['url'],'https://api.core.ac.uk/v3/outputs/123/download')
        self.assertTrue(found[1]['fallback_only'])
        self.assertEqual(stats['original_candidates'],1)

    def test_record_identity_and_disabled(self):
        for extra in ({'doi':'10.1234/wrong'},{'title':'Other paper'},{'disabled':True},{'deleted':True}):
            self.assertEqual(parse_outputs({'results':[{**self.record,**extra}]},self.meta)[0],[])

    def test_metadata_only_has_no_invented_download(self):
        row={**self.record,'downloadUrl':'','sourceFulltextUrls':['https://orcid.org/123','https://doi.org/10.1234/example']}
        self.assertEqual(parse_outputs({'results':[row]},self.meta)[0],[])

    def test_untrusted_urls(self):
        row={**self.record,'id':'../secret','downloadUrl':'http://127.0.0.1/x.pdf',
             'sourceFulltextUrls':['https://archive.example/a.pdf?sig=secret','https://evil.core.ac.uk/a.pdf','https://u:p@archive.example/b.pdf',None]}
        self.assertEqual(parse_outputs({'results':[row]},self.meta)[0],[])

    def test_secret_scope(self):
        for url in ('https://api.core.ac.uk.evil.test/v3/outputs/123/download',
                    'http://api.core.ac.uk/v3/outputs/123/download',
                    'https://api.core.ac.uk:444/v3/outputs/123/download',
                    'https://other.test/paper.pdf'):
            with self.assertRaises(ValueError): api_headers(url,'test-secret',True)
        self.assertEqual(api_headers('https://api.core.ac.uk/v3/outputs/123/download','test-secret',True)['Accept'],'application/pdf')

    def test_numeric_iso_and_http_retry_after(self):
        self.assertEqual(retry_seconds({'Retry-After':'7200'},0),7200)
        self.assertEqual(retry_seconds({'X-RateLimit-Retry-After':'1970-01-01T02:00:00+0000'},0),7200)
        self.assertEqual(retry_seconds({'Retry-After':'Thu, 01 Jan 1970 02:00:00 GMT'},0),7200)
        self.assertEqual(retry_seconds({'Retry-After':'invalid'},0),60)

    def test_query_is_bounded_and_secret_not_in_result(self):
        fetch=Mock(return_value=(json.dumps({'results':[self.record]}).encode(),'https://api.core.ac.uk'))
        found,events=search_candidates(fetch,self.meta,'test-secret',time.monotonic()+30)
        args=fetch.call_args.args
        self.assertIn('/v3/search/outputs/?',args[1])
        self.assertIn('limit=5',args[1])
        self.assertEqual(args[2]['Authorization'],'Bearer test-secret')
        self.assertNotIn('test-secret',json.dumps([found,events]))
        self.assertLess(args[3]-time.monotonic(),8.1)

    def test_no_key_and_invalid_payload(self):
        fetch=Mock()
        self.assertEqual(search_candidates(fetch,self.meta,'',time.monotonic()+5)[0],[])
        fetch.assert_not_called()
        fetch.return_value=(b'{}','https://api.core.ac.uk')
        self.assertEqual(search_candidates(fetch,self.meta,'key',time.monotonic()+5)[1][-1]['status'],'invalid_metadata_or_identity')


if __name__=='__main__':unittest.main()
