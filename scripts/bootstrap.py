#!/usr/bin/env python3
"""Restore a managed interpreter offline without destroying the retained package set."""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from importlib.metadata import distributions
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offline', action='store_true')
    args = parser.parse_args()
    font_cache = ROOT / '.cache/matplotlib'
    font_cache.mkdir(parents=True, exist_ok=True)
    for source in (Path.home() / '.cache/matplotlib').glob('fontlist-*.json'):
        destination = font_cache / source.name
        if not destination.exists():
            shutil.copy2(source, destination)
    environment = ROOT / '.venv'
    if args.offline:
        candidates = list(
            (Path.home() / '.local/share/uv/python').glob('cpython-3.12*/bin/python3.12')
        )
        if sys.version_info[:2] == (3, 12):
            interpreter = Path(sys.executable)
        elif candidates:
            interpreter = sorted(candidates)[-1]
        else:
            parser.exit(
                1,
                'Managed Python 3.12 is required. Run uv python install 3.12 with network access.\n',
            )
        retained = ROOT / 'venv/lib/python3.12/site-packages'
        if not retained.exists():
            parser.exit(1, 'Retained packages unavailable; use the normal uv installation.\n')
        if not (environment / 'pyvenv.cfg').exists():
            subprocess.run(
                [str(interpreter), '-m', 'venv', '--without-pip', str(environment)], check=True
            )
        site = environment / 'lib/python3.12/site-packages'
        site.mkdir(parents=True, exist_ok=True)
        (site / 'retained-packages.pth').write_text(str(retained) + '\n')
        records = []
        for dist in sorted(
            distributions(path=[str(retained)]), key=lambda d: d.metadata.get('Name', '')
        ):
            metadata = dist.read_text('METADATA') or ''
            records.append(
                {
                    'name': dist.metadata['Name'],
                    'version': dist.version,
                    'metadata_sha256': hashlib.sha256(metadata.encode()).hexdigest(),
                }
            )
        receipt = {
            'interpreter': str(interpreter.resolve()),
            'python': '3.12',
            'source': str(retained),
            'packages': records,
            'clean_dependency_lock_verified': False,
        }
        (ROOT / 'reports/offline-runtime.json').write_text(json.dumps(receipt, indent=2) + '\n')
        (ROOT / 'requirements.offline.lock').write_text(
            '# Exact retained package set. See reports/offline-runtime.json.\n'
            '# For this machine only; clean installs use pyproject.toml and uv.\n'
            + '\n'.join(f'{d["name"]}=={d["version"]}' for d in records)
            + '\n'
        )
        print(f'Offline interpreter restored: {environment}/bin/python')
        print('Retained packages preserved. Clean dependency resolution remains unverified.')
    else:
        subprocess.run(['uv', 'sync', '--python', '3.12'], cwd=ROOT, check=True)
        retained_path = environment / 'lib/python3.12/site-packages/retained-packages.pth'
        retained_path.unlink(missing_ok=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
