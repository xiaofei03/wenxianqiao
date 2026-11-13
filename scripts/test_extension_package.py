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
                self.assertIsNone(archive.testzip())
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(set(archive.namelist()),
                    {'manifest.json', 'bootstrap.js', *manifest['icons'].values()})
                for size, name in manifest['icons'].items():
                    png = archive.read(name)
                    self.assertEqual(png[:8], b'\x89PNG\r\n\x1a\n')
                    self.assertEqual(int.from_bytes(png[16:20], 'big'), int(size))
                    self.assertEqual(int.from_bytes(png[20:24], 'big'), int(size))
                self.assertEqual(manifest['applications']['zotero']['strict_max_version'], '10.*')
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

    def test_missing_or_escaping_icon_fails_before_packaging(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            manifest = json.loads((ROOT / 'zotero-extension/manifest.json').read_text())
            for icon in ('icons/missing.png', '../outside.png', '/tmp/outside.png'):
                manifest['icons'] = {'48': icon}
                (source / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'icon'):
                    builder.build_extension(source, source / 'must-not-exist.xpi')
                self.assertFalse((source / 'must-not-exist.xpi').exists())


if __name__ == '__main__':
    unittest.main()
