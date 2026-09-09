import io
import unittest
from reportlab.pdfgen import canvas
from pypdf import PdfReader
from rights import file_license_evidence


class RightsTests(unittest.TestCase):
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
