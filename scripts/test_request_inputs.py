from io import BytesIO
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from reportlab.pdfgen import canvas
import request_inputs as inputs
from personal_download import DownloadError

DOI='10.1234/identity-test'
META=dict(doi=DOI,title='Input Identity Study',authors=['Smith'])


def pdf_bytes(doi=DOI,title=META['title']):
    stream=BytesIO(); c=canvas.Canvas(stream)
    c.drawString(20,800,title+' Smith '+doi)
    for _ in range(2):
        for y in range(40,750,20):
            c.drawString(20,y,'Methods results discussion references evidence. '*2)
        c.showPage()
    c.save(); return stream.getvalue()


class InputTests(unittest.TestCase):
    def test_original_and_doi_share_one_task_regardless_of_order(self):
        url='https://www.ablesci.com/assist/detail?id=REQ123'
        for values in ([url,DOI,url],[DOI,url]):
            inspect=Mock(return_value=DOI)
            out=inputs.prepare_inputs(values,Path('/unused'),resolve_original=inspect)
            self.assertEqual((out['dois'],out['original_posts'],out['rejected_inputs']),([DOI],{DOI:'REQ123'},[]))
            inspect.assert_called_once_with('REQ123')

    def test_two_originals_for_one_doi_cannot_downgrade_to_a_paid_submission(self):
        urls=['https://www.ablesci.com/assist/detail?id='+s for s in ('REQ123','REQ456')]
        out=inputs.prepare_inputs([DOI,*urls,'10.1234/other'],Path('/unused'),resolve_original=lambda ident:DOI)
        self.assertEqual(out['dois'],['10.1234/other'])
        self.assertEqual(out['original_posts'],{})
        self.assertEqual(out['rejected_inputs'],[dict(number=n,reason='request_duplicate_review') for n in (1,2,3)])

    def test_original_requires_the_official_https_detail_link(self):
        for url in ('http://www.ablesci.com/assist/detail?id=REQ123',
                    'https://www.ablesci.com/assist/detail?id=REQ123&id=REQ456',
                    'https://www.ablesci.com/assist/download?id=REQ123',
                    'https://different.example/assist/detail?id=REQ123'):
            with self.subTest(url=url),self.assertRaises(DownloadError):inputs.classify(url)
    def test_doi_urls_ssrn_and_publisher_paths_have_explicit_identity(self):
        for value in (DOI,'https://doi.org/'+DOI+'?download=1#reader',
                      'https://publisher.example/doi/full/'+DOI,
                      'https://link.springer.com/article/'+DOI):
            self.assertEqual(inputs.classify(value),dict(kind='doi',doi=DOI))
        for value in ('https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7541680',
                      'https://ssrn.com/abstract=7541680'):
            self.assertEqual(inputs.classify(value),dict(kind='doi',doi='10.2139/ssrn.7541680'))

    def test_mixed_batch_preserves_valid_entries_and_rejects_only_unsupported_rows(self):
        value=DOI+'\nhttps://journal.example/article/123\nhttps://papers.ssrn.com/sol3/papers.cfm?abstract_id=7541680'
        resolver=Mock(side_effect=AssertionError('DOI admission must not fetch'))
        out=inputs.prepare_inputs(value,Path('/unused'),resolver=resolver)
        self.assertEqual(out['dois'],[DOI,'10.2139/ssrn.7541680'])
        self.assertEqual(out['rejected_inputs'],[dict(number=2,reason='input_url_unsupported')])
        resolver.assert_not_called()

    def test_deduplicate_and_thirty_unique_limit(self):
        out=inputs.prepare_inputs([DOI,'https://doi.org/'+DOI],Path('/unused'))
        self.assertEqual(out['dois'],[DOI])
        with self.assertRaisesRegex(DownloadError,'batch_input_invalid'):
            inputs.entries([f'10.1234/{i}' for i in range(31)])

    def test_untrusted_or_non_public_urls_are_not_fetched(self):
        for value in ('file:///etc/passwd','http://localhost/a.pdf','https://127.0.0.1/a.pdf',
                      'https://user:password@publisher.example/a.pdf','https://publisher.example:444/a.pdf',
                      'https://papers.ssrn.com/sol3/papers.cfm?abstract_id=1&abstract_id=2'):
            with self.subTest(value=value),self.assertRaises(DownloadError):inputs.classify(value)

    def test_public_pdf_needs_independent_metadata_and_full_identity(self):
        with tempfile.TemporaryDirectory() as root,patch('request_inputs.download_bytes',return_value=(pdf_bytes(),'https://repository.example/p.pdf')),patch('request_inputs.cached_crossref',return_value=(META,False)):
            out=inputs.identify_pdf('https://repository.example/p.pdf',root)
            self.assertEqual(out['doi'],DOI);self.assertTrue(Path(out['pdf']).is_file())

    def test_pdf_without_doi_and_wrong_metadata_do_not_become_download_success(self):
        with tempfile.TemporaryDirectory() as root:
            with patch('request_inputs.download_bytes',return_value=(pdf_bytes(doi=''),'https://repository.example/p.pdf')),patch('request_inputs.cached_crossref') as meta:
                with self.assertRaisesRegex(DownloadError,'input_pdf_identity_required'):
                    inputs.identify_pdf('https://repository.example/p.pdf',root)
                meta.assert_not_called()
            with patch('request_inputs.download_bytes',return_value=(pdf_bytes(),'https://repository.example/p.pdf')),patch('request_inputs.cached_crossref',return_value=(dict(META,title='Different Paper'),False)):
                with self.assertRaisesRegex(DownloadError,'input_pdf_identity_failed'):
                    inputs.identify_pdf('https://repository.example/p.pdf',root)

    def test_failed_pdf_does_not_discard_other_dois_or_report_fake_import(self):
        resolver=Mock(side_effect=DownloadError('input_pdf_identity_required'))
        out=inputs.prepare_inputs([DOI,'https://repository.example/p.pdf'],Path('/unused'),resolver=resolver)
        self.assertEqual(out['dois'],[DOI])
        self.assertEqual(out['input_pdfs'],{})
        self.assertEqual(out['rejected_inputs'],[dict(number=2,reason='input_pdf_identity_required')])

    def test_cancelled_admission_never_downloads(self):
        stop=threading.Event();stop.set();resolver=Mock()
        with self.assertRaisesRegex(DownloadError,'download_cancelled'):
            inputs.prepare_inputs(['https://repository.example/p.pdf'],Path('/unused'),stop,resolver)
        resolver.assert_not_called()


if __name__=='__main__':unittest.main()
