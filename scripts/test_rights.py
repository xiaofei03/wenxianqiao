import io
import unittest
import unittest.mock
from reportlab.pdfgen import canvas
from pypdf import PdfReader
from rights import file_license_evidence
from rights import license_assessment


class RightsTests(unittest.TestCase):
    def assessment(self, url='https://creativecommons.org/licenses/by/4.0/', version='vor', start=None):
        return license_assessment(dict(doi='10.1234/test',metadata_source='Crossref',licenses=[
            {'URL':url,'content-version':version,'start':start or {'date-parts':[[2020,1,1]]}}]))

    def test_license_conditions_are_not_mislabeled_as_absent(self):
        for kind in ('by-nc','by-nd','by-nc-sa','by-nc-nd'):
            result=self.assessment('https://creativecommons.org/licenses/'+kind+'/4.0/')
            self.assertEqual(result['status'],'license_conditional')
            self.assertEqual(result['reason'],'cc_'+kind.replace('-','_'))
            self.assertNotIn('proof',result)

    def test_effective_licenses_still_provide_proof(self):
        for path in ('licenses/by/4.0/','licenses/by-sa/4.0/','publicdomain/zero/1.0/'):
            self.assertIn('proof',self.assessment('https://creativecommons.org/'+path))

    def test_version_date_future_and_terms_are_distinct(self):
        self.assertEqual(self.assessment(version='am')['status'],'license_other_version')
        self.assertEqual(self.assessment(start={'date-parts':[[2020]]})['status'],'license_date_missing')
        self.assertEqual(self.assessment(start={'date-parts':[[2999,1,1]]})['status'],'license_not_effective')
        self.assertEqual(self.assessment('https://publisher.example/tdm')['status'],'license_terms_review')
        self.assertEqual(self.assessment('https://creativecommons.org.evil.example/licenses/by/4.0/')['status'],'license_terms_review')

    def test_missing_and_corrupt_are_distinct(self):
        meta=dict(doi='10.1234/test',metadata_source='Crossref',licenses=[])
        self.assertEqual(license_assessment(meta)['status'],'license_metadata_missing')
        meta['licenses']=[None]
        self.assertEqual(license_assessment(meta)['status'],'license_metadata_invalid')

    @unittest.mock.patch('rights.urllib.request.urlopen')
    def test_supplemental_openalex_only_accepts_explicit_published_cc_license(self, openurl):
        class Response:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def read(self,limit): return b'{"doi":"https://doi.org/10.1234/test","primary_location":{"license":"cc-by","version":"publishedVersion"}}'
        openurl.return_value=Response()
        from rights import supplemental_license
        result=supplemental_license({'doi':'10.1234/test'})
        self.assertEqual(result['content_version'],'vor')
        self.assertEqual(result['license_url'],'https://creativecommons.org/licenses/by/4.0/')

    @unittest.mock.patch('rights.urllib.request.urlopen')
    def test_supplemental_author_version_is_not_vor(self, openurl):
        class Response:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def read(self,limit): return b'{"doi":"https://doi.org/10.1234/test","primary_location":{"license":"cc-by","version":"acceptedVersion"}}'
        openurl.return_value=Response()
        from rights import supplemental_license
        self.assertEqual(supplemental_license({'doi':'10.1234/test'})['content_version'],'am')

    def reader(self, url):
        stream = io.BytesIO()
        c = canvas.Canvas(stream)
        c.drawString(30, 600, 'Copyright. Creative Commons Attribution License (CC BY).')
        c.linkURL(url, (30, 580, 400, 620))
        c.showPage(); c.save()
        return PdfReader(io.BytesIO(stream.getvalue()))

    def test_implicit_annotation_without_printed_url(self):
        proof = {'license_url':'https://creativecommons.org/licenses/by/4.0/'}
        found = file_license_evidence(self.reader('http://creativecommons.org/licenses/by/4.0/'), proof)
        self.assertEqual(found['method'], 'pdf_uri_annotation')
        self.assertEqual(found['page'], 1)

    def test_other_license_or_host_is_not_equivalent(self):
        proof = {'license_url':'https://creativecommons.org/licenses/by/4.0/'}
        for uri in ('https://creativecommons.org/licenses/by-nc/4.0/',
                    'https://creativecommons.org.evil.example/licenses/by/4.0/',
                    'https://creativecommons.org/licenses/by/3.0/'):
            self.assertIsNone(file_license_evidence(self.reader(uri), proof))

    def test_publisher_explicit_license_identifier_must_match(self):
        from types import SimpleNamespace
        class Page(dict):
            def extract_text(self):
                return '© 2021 The Authors. Published by Elsevier B.V. CC_B Y_4.0 ]'
        reader = SimpleNamespace(pages=[Page()])
        self.assertEqual(file_license_evidence(reader, {'license_url':'https://creativecommons.org/licenses/by/4.0/'})['method'],
                         'pdf_license_identifier')
        self.assertIsNone(file_license_evidence(reader, {'license_url':'https://creativecommons.org/licenses/by-sa/4.0/'}))
