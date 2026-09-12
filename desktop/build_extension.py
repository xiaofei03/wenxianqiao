"""Build the manually distributed Zotero bridge with install-time validation."""
import json
from pathlib import Path
import zipfile


def build_extension(source: Path, output: Path):
    manifest = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))
    target = manifest.get('applications', {}).get('zotero', {})
    # Zotero 9 ExtensionData.parseManifest rejects missing update_url even
    # though the generic Mozilla manifest schema marks it as optional.
    for field in ('id', 'update_url', 'strict_min_version', 'strict_max_version'):
        if not isinstance(target.get(field), str) or not target[field]:
            raise ValueError('Missing applications.zotero.' + field)
    if manifest.get('manifest_version') != 2:
        raise ValueError('Bridge requires Zotero manifest version 2')
    if not target['update_url'].startswith('https://'):
        raise ValueError('Update declaration must use HTTPS')
    assets = []
    for size, name in manifest.get('icons', {}).items():
        path = Path(name)
        if (not str(size).isdigit() or path.is_absolute() or '..' in path.parts
                or path.suffix != '.png' or not (source / path).is_file()
                or not (source / path).resolve().is_relative_to(source.resolve())):
            raise ValueError('Invalid or missing icon: ' + str(name))
        assets.append(name)
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name in ('manifest.json', 'bootstrap.js', *sorted(set(assets))):
            archive.write(source / name, name)
    return output


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    print(build_extension(Path(__file__).resolve().parents[1] / 'zotero-extension', args.output))
