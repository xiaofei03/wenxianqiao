import io
from pathlib import Path
import tempfile
import unittest
from reportlab.pdfgen import canvas
from paper_core import validate_pdf


class CoreTests(unittest.TestCase):
    def test_doi_hyperlink_keeps_identity_when_glyph_text_is_split(self):
        meta = {'doi':'10.1234/test', 'title':'Example Study', 'authors':['Smith']}
        with tempfile.TemporaryDirectory() as root:
            for host, expected in [('doi.org','verified'), ('doi.org.evil.example','probably_correct')]:
                p = Path(root)/'input.pdf'; c = canvas.Canvas(str(p))
                c.drawString(20,800,'Example Study Smith 10. 1234 / test')
                c.linkURL('https://'+host+'/10.1234/test',(20,770,250,800))
                for _ in range(2):
                    for y in range(40,750,20): c.drawString(20,y,'Results methods discussion reference evidence. '*2)
                    c.showPage()
                c.save()
                check = validate_pdf(p,meta)
                self.assertEqual(check['status'],expected)
                if expected=='verified': self.assertEqual(check['doi_match_method'],'opening_uri_annotation')
