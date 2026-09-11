import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('build_extension', ROOT / 'desktop/build_extension.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class ExtensionPackageTests(unittest.TestCase):
    def test_release_has_zotero_install_requirements(self):
        with tempfile.TemporaryDirectory() as directory:
            package = builder.build_extension(ROOT / 'zotero-extension', Path(directory) / 'bridge.xpi')
            with zipfile.ZipFile(package) as archive:
                self.assertEqual(set(archive.namelist()), {'manifest.json', 'bootstrap.js'})
                self.assertIsNone(archive.testzip())
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['applications']['zotero']['strict_max_version'], '9.*')
                self.assertTrue(manifest['applications']['zotero']['update_url'].startswith('https://'))

    def test_missing_update_url_fails_before_packaging(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            manifest = json.loads((ROOT / 'zotero-extension/manifest.json').read_text())
            del manifest['applications']['zotero']['update_url']
            (source / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'update_url'):
                builder.build_extension(source, source / 'must-not-exist.xpi')
            self.assertFalse((source / 'must-not-exist.xpi').exists())


if __name__ == '__main__':
    unittest.main()
