"""Read a one-time invitation from stdin and activate the owner's Mac install.

This script intentionally prints no code, token, or installation identifier.
"""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from invitation_client import InvitationClient


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', required=True, type=Path)
    args = parser.parse_args()
    code = sys.stdin.readline().strip()
    client = InvitationClient(args.root)
    client.activate(code)
    if not client.check(force=True):
        raise SystemExit('Activation was not confirmed by the service')
    print('owner_activation_verified')


if __name__ == '__main__':
    main()
