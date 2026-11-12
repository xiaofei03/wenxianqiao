import io
from pathlib import Path
import tempfile
import unittest
from reportlab.pdfgen import canvas
from paper_core import validate_pdf, plain_title, cached_crossref
import hashlib,json,time
from unittest.mock import patch


class CoreTests(unittest.TestCase):
    def test_inline_publisher_markup_is_plain_text_not_lost_words(self):
        self.assertEqual(plain_title('<scp>AI</scp> washing'), 'AI washing')
        self.assertEqual(plain_title('CO<sub>2</sub> &amp; <i>AI</i>'), 'CO2 & AI')
        self.assertEqual(plain_title('AI washing: How does it influence firm value?'),
                         'AI washing: How does it influence firm value?')

    def test_existing_metadata_cache_removes_inline_markup_without_network(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'metadata-cache'; path.mkdir()
            meta=dict(doi='10.1234/test',title='<scp>AI</scp> washing',
                      metadata_source='Crossref',licenses=[],authors=['Smith'])
            (path/(hashlib.sha256(meta['doi'].encode()).hexdigest()+'.json')).write_text(
                json.dumps(dict(at=time.time(),metadata=meta)))
            with patch('lookup_state.configured_state',return_value=None), patch('paper_core.crossref') as network:
                actual,reused=cached_crossref(root,meta['doi'])
            self.assertTrue(reused); network.assert_not_called()
            self.assertEqual(actual,dict(meta,title='AI washing'))

    def test_entity_encoded_cached_title_is_clean_on_first_read_and_idempotent(self):
        for value in ('&lt;p&gt;Signals &amp; smoke?&lt;/p&gt;',
                      '&amp;lt;p&amp;gt;Signals &amp;amp; smoke?&amp;lt;/p&amp;gt;'):
            self.assertEqual(plain_title(value), 'Signals & smoke?')
            self.assertEqual(plain_title(plain_title(value)), 'Signals & smoke?')
        self.assertEqual(plain_title('AI &lt; 5% &amp; costs &gt; 0'), 'AI < 5% & costs > 0')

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
