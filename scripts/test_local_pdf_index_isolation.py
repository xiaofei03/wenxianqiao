"""Real child-process scan deadlines; no network, accounts, or library writes."""
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import personal_download as pd
from task_followup import LocalPDFIndex
from test_library_tasks import make_pdf
from test_request_download import DOI,META


class IsolatedIndexTests(unittest.TestCase):
    def child_started(self,index):
        deadline=time.monotonic()+1
        while index.child is None and time.monotonic()<deadline:time.sleep(.005)
        self.assertIsNotNone(index.child)
        return index.child

    def test_hung_scan_is_killed_without_poisoning_another_task(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);blocked=root/'blocked';blocked.mkdir();good=root/'good';good.mkdir()
            make_pdf(good/'paper.pdf')
            index=LocalPDFIndex(timeout=.2)
            command=index._command()
            with patch.object(index,'_command',side_effect=[
                    [sys.executable,'-c','import time;time.sleep(20)'],command]):
                before=time.monotonic()
                self.assertEqual(index.candidates([blocked],DOI),([],True))
                self.assertLess(time.monotonic()-before,.2)
                child=self.child_started(index)
                # A waiting task has no evidence of a bad directory of its own.
                self.assertEqual(index.candidates([good],DOI,metadata=META),([],True))
                index.thread.join(timeout=2)
                self.assertFalse(index.thread.is_alive());self.assertIsNotNone(child.poll())
                index.timeout=3
                self.assertEqual(index.candidates([good],DOI,metadata=META),([],True))
                index.thread.join(timeout=3)
                found,pending=index.candidates([good],DOI,metadata=META)
                self.assertEqual(len(found),1);self.assertFalse(pending)
                self.assertEqual(found[0]['validation'],'verified')
                self.assertEqual(Path(found[0]['path']),(good/'paper.pdf').resolve())
                self.assertNotIn(str(blocked),index.entries)
                with self.assertRaisesRegex(pd.DownloadError,'local_pdf_check_timeout'):
                    index.candidates([blocked],DOI)
                self.assertIsNone(index.child)
            index.close()

    def test_close_cancels_and_reaps_child_without_waiting_for_its_deadline(self):
        index=LocalPDFIndex(timeout=10)
        with patch.object(index,'_command',return_value=[sys.executable,'-c','import time;time.sleep(20)']):
            index.candidates([],DOI)
            child=self.child_started(index)
            started=time.monotonic();index.close()
            self.assertLess(time.monotonic()-started,.2)
            index.thread.join(timeout=2)
            self.assertFalse(index.thread.is_alive())
            self.assertIsNotNone(child.poll());self.assertIsNone(index.child)

    def test_bad_unrelated_pdf_does_not_turn_valid_file_into_directory_error(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);make_pdf(root/'good.pdf');(root/'bad.pdf').write_bytes(b'not a PDF')
            index=LocalPDFIndex(timeout=3)
            index.candidates([root],DOI,metadata=META)
            index.thread.join(timeout=3)
            found,pending=index.candidates([root],DOI,metadata=META)
            self.assertEqual(len(found),1);self.assertFalse(pending)
            self.assertEqual(Path(found[0]['path']),(root/'good.pdf').resolve())
            index.close()

    def test_child_does_not_receive_account_or_provider_secrets(self):
        command=[sys.executable,'-c',
            'import os,json;assert not any(k in os.environ for k in '
            '("ABLESCI_PASSWORD","ABLESCI_USERNAME","OPENALEX_API_KEY","SCANSCI_EMAIL"));'
            'print(json.dumps(dict(entries=[],found=[],pending=False,error="")))']
        index=LocalPDFIndex(timeout=3)
        with patch.dict('os.environ',dict(ABLESCI_PASSWORD='private-fixture',ABLESCI_USERNAME='fixture',
                         OPENALEX_API_KEY='private-fixture',SCANSCI_EMAIL='fixture@example.invalid')), \
                patch.object(index,'_command',return_value=command):
            index.candidates([],DOI);index.thread.join(timeout=3)
            self.assertEqual(index.candidates([],DOI),([],False))
        index.close()

    def test_exact_verified_task_file_does_not_enumerate_unrelated_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);good=root/'delivered.pdf';make_pdf(good)
            with patch.object(Path,'iterdir',side_effect=AssertionError('unrelated folder read')) as listing:
                _,found,pending,error=LocalPDFIndex._scan([str(root)],DOI,4,{},META,[str(good)])
            listing.assert_not_called()
            self.assertFalse(pending);self.assertFalse(error);self.assertEqual(len(found),1)
            result=dict(found[0]);self.assertEqual(result['validation'],'verified')
            self.assertEqual(result['bound_directory'],str(root))
            self.assertEqual(result['path'],str(good.resolve()))

    def test_wrong_identity_explicit_file_cannot_short_circuit_correct_folder_scan(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);wrong=root/'wrong.pdf';good=root/'delivered.pdf'
            make_pdf(wrong,doi='10.9999/unrelated');make_pdf(good)
            _,found,pending,error=LocalPDFIndex._scan([str(root)],DOI,4,{},META,[str(wrong)])
            self.assertFalse(pending);self.assertFalse(error);self.assertEqual(len(found),1)
            self.assertEqual(dict(found[0])['path'],str(good.resolve()))


if __name__=='__main__':unittest.main()
