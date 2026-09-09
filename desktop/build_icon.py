"""Convert the generated artwork to a standard multiresolution macOS icon."""
from pathlib import Path
import subprocess


def build_icon(source: Path, work: Path, destination: Path) -> None:
    iconset = work / 'AppIcon.iconset'
    iconset.mkdir(parents=True, exist_ok=True)
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            suffix = '@2x' if scale == 2 else ''
            output = iconset / f'icon_{size}x{size}{suffix}.png'
            pixels = str(size * scale)
            subprocess.run(['sips', '-z', pixels, pixels, str(source),
                            '--out', str(output)], check=True, capture_output=True)
    subprocess.run(['iconutil', '-c', 'icns', str(iconset),
                    '-o', str(destination)], check=True)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    build_icon(args.source, args.work, args.output)
