"""Relocated personal libraries require exact original-item readback evidence."""
import copy
from pathlib import Path
import unittest
from unittest.mock import Mock,call

import personal_download as pd
import test_library_tasks as fixtures
from test_request_download import DOI


class BindingRelocationTests(unittest.TestCase):
    setUp=fixtures.TasksTests.setUp
    tearDown=fixtures.TasksTests.tearDown
    job=fixtures.TasksTests.job
    submit=fixtures.TasksTests.submit
    seed=fixtures.TasksTests.seed

    def relocated(self):
        task=self.seed('review')
        current=self.root/'current-zotero';current.mkdir(exist_ok=True)
        task.update(item_key='ITEMKEY1',binding=dict(instance=str(self.root/'old-zotero'),library_id=1))
        self.q.store.save(task)
        self.bridge.probe=Mock(return_value=dict(instance=str(current),library_id=1))
        self.bridge.client=Mock()
        self.item=dict(key='ITEMKEY1',library=dict(type='user',id=999),
            data=dict(key='ITEMKEY1',DOI=DOI,collections=['TESTKEY1']))
        self.collection=dict(key='TESTKEY1',library=dict(type='user',id=999),data=dict(key='TESTKEY1'))
        self.bridge.client.call.side_effect=lambda route:copy.deepcopy(
            self.item if '/items/' in route else self.collection)
        self.bridge.ensure=Mock(side_effect=AssertionError('must not write'))
        self.bridge.attach=Mock(side_effect=AssertionError('must not write'))
        return task

    def test_exact_original_item_and_collection_allow_move_without_replacing_binding(self):
        task=self.relocated();before=copy.deepcopy(task)
        self.q._binding(task)
        self.assertEqual(self.bridge.client.call.call_args_list,[
            call('/api/users/0/items/ITEMKEY1'),call('/api/users/0/collections/TESTKEY1')])
        after=self.job();proof=after.pop('binding_relocation')
        self.assertEqual(after,before)
        self.assertEqual(task['binding'],before['binding'])
        self.assertEqual(proof['original_item_key'],'ITEMKEY1')
        self.assertEqual(proof['doi'],DOI);self.assertEqual(proof['collection'],'TESTKEY1')
        self.assertEqual(proof['library_id'],1);self.assertEqual(proof['api_library_id'],999)
        self.assertEqual(proof['confirmed_at'],self.clock)
        self.bridge.ensure.assert_not_called();self.bridge.attach.assert_not_called()

    def test_matching_relocation_receipt_is_reused_without_unrelated_library_reads(self):
        task=self.relocated();self.q._binding(task)
        self.bridge.client.call.reset_mock();self.q._binding(task)
        self.bridge.client.call.assert_not_called()

    def test_original_directory_still_exists_prevents_automatic_switch(self):
        task=self.relocated();Path(task['binding']['instance']).mkdir()
        with self.assertRaisesRegex(pd.DownloadError,'zotero_item_changed'):self.q._binding(task)
        self.bridge.client.call.assert_not_called()
        self.assertNotIn('binding_relocation',self.job())

    def test_original_local_library_id_must_match(self):
        task=self.relocated();self.bridge.probe.return_value['library_id']=2
        with self.assertRaisesRegex(pd.DownloadError,'zotero_item_changed'):self.q._binding(task)
        self.bridge.client.call.assert_not_called()

    def test_missing_original_item_cannot_create_or_search_for_a_replacement(self):
        task=self.relocated();self.bridge.client.call.side_effect=pd.DownloadError('zotero_connection_failed')
        with self.assertRaisesRegex(pd.DownloadError,'zotero_item_changed'):self.q._binding(task)
        self.assertEqual(self.bridge.client.call.call_count,1)
        self.bridge.ensure.assert_not_called();self.bridge.attach.assert_not_called()
        self.assertNotIn('binding_relocation',self.job())

    def test_wrong_doi_collection_key_or_personal_library_cannot_rebind(self):
        for change in ('doi','membership','item_key','collection_key','group','different_user'):
            with self.subTest(change=change):
                task=self.relocated()
                if change=='doi':self.item['data']['DOI']='10.9999/wrong'
                elif change=='membership':self.item['data']['collections']=[]
                elif change=='item_key':self.item['key']='OTHERKEY'
                elif change=='collection_key':self.collection['data']['key']='OTHERKEY'
                elif change=='group':self.item['library']['type']='group'
                else:self.collection['library']['id']=1000
                with self.assertRaisesRegex(pd.DownloadError,'zotero_item_changed'):self.q._binding(task)
                self.assertNotIn('binding_relocation',self.job())
                self.bridge.ensure.assert_not_called();self.bridge.attach.assert_not_called()

    def test_changed_original_identity_invalidates_existing_relocation_receipt(self):
        task=self.relocated();self.q._binding(task)
        self.bridge.client.call.reset_mock()
        task['item_key']='OTHERKEY'
        with self.assertRaisesRegex(pd.DownloadError,'zotero_item_changed'):self.q._binding(task)
        self.assertGreater(self.bridge.client.call.call_count,0)

    def test_equivalent_directory_alias_does_not_require_relocation_receipt(self):
        task=self.relocated();current=Path(self.bridge.probe.return_value['instance'])
        task['binding']['instance']=str(current/'..'/current.name)
        self.q.store.save(task);self.q._binding(task)
        self.bridge.client.call.assert_not_called();self.assertNotIn('binding_relocation',self.job())


if __name__=='__main__':unittest.main()
