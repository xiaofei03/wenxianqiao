import json
import unittest
from unittest.mock import patch
import paper_core as pc
import library_tasks as lt
from zotero_bridge import citation_item


class BibliographyTests(unittest.TestCase):
    def test_crossref_fields_survive_task_and_connector(self):
        source=dict(DOI='10.1234/test',title=['Fixture'],author=[dict(given='Jane',family='Smith')],
                    **{'container-title':['Journal'], 'published':{'date-parts':[[2023,7,1]]},
                       'page':'30-73','volume':'15','issue':'3','ISSN':['1234-5678'],'URL':'https://doi.org/10.1234/test'})
        with patch.object(pc,'remote_json',return_value={'message':source}):
            meta=pc.crossref('10.1234/test')
        compact=lt.compact_meta(meta,meta['doi'])
        record=citation_item(compact)
        for field,value in [('volume','15'),('issue','3'),('pages','30-73'),('ISSN','1234-5678'),('date','2023-07-01')]:
            self.assertEqual(record[field],value)

    def test_datacite_preserves_personal_and_collective_creators(self):
        source=dict(doi='10.48550/arxiv.1234.56789',titles=[dict(title='Fixture')],
                    creators=[dict(givenName='Jane',familyName='Smith'),dict(name='Study Group')],publicationYear=2025)
        with patch.object(pc,'http',return_value=(json.dumps({'data':{'attributes':source}}).encode(),'unused',200)):
            meta=pc.fallback_metadata(source['doi'],ValueError(),'DataCite')
        self.assertEqual(meta['creators'][0]['firstName'],'Jane')
        self.assertEqual(meta['creators'][1]['name'],'Study Group')
        self.assertEqual(citation_item(lt.compact_meta(meta,meta['doi']))['itemType'],'preprint')

    def test_working_paper_not_given_journal_volume(self):
        record=citation_item(dict(doi='10.3386/w34608',title='Fixture',publisher='NBER',volume='wrong'))
        self.assertEqual(record['itemType'],'report')
        self.assertEqual(record['reportNumber'],'34608')
        self.assertNotIn('volume',record)

    def test_article_number_is_not_a_fabricated_page_range(self):
        record=citation_item(dict(doi='10.1234/a',title='Fixture',article_number='108625'))
        self.assertEqual(record['pages'],'')
        self.assertEqual(record['extra'],'Number: 108625')

    def test_same_registry_page_and_number_are_not_duplicated(self):
        record=citation_item(dict(doi='10.1234/a',title='Fixture',article_number='113160',page_range='113160'))
        self.assertEqual(record['pages'],'')
        self.assertEqual(record['extra'],'Number: 113160')

    def test_page_range_and_number_can_coexist(self):
        record=citation_item(dict(doi='10.1234/a',title='Fixture',article_number='e25',page_range='30-73'))
        self.assertEqual(record['pages'],'30-73')
        self.assertEqual(record['extra'],'Number: e25')

    def test_large_single_page_is_not_guessed_to_be_article_number(self):
        record=citation_item(dict(doi='10.1234/113160',title='Fixture',page_range='113160'))
        self.assertEqual(record['pages'],'113160')
        self.assertNotIn('extra',record)

    def test_article_number_cannot_inject_extra_fields(self):
        with self.assertRaises(ValueError):
            citation_item(dict(doi='10.1234/a',title='Fixture',article_number='11\nDOI: other'))

    def test_empty_creators_fall_back(self):
        record=citation_item(dict(doi='10.1234/a',title='Fixture',creators=[],authors=['Smith']))
        self.assertEqual(record['creators'][0]['lastName'],'Smith')
