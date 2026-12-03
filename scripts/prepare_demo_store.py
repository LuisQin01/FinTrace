#!/usr/bin/env python3
"""Build or verify a portable, fictional-only Relate demonstration store.

No .env, model client, existing runtime, or investigation database is read.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import tempfile
import zipfile

from fintrace.graph import GraphService
from fintrace.ingestion import import_package, safe_path, validate_package

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_PATH = {'entity_ids': ['B', 'C', 'D'], 'assertion_ids': ['a2', 'a3']}
EXPECTED_COUNTS = {'entity_count': 6, 'assertion_count': 5, 'report_count': 1, 'evidence_count': 5}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def inspect_store(store: Path) -> dict:
    """Read actual graph rows and source bytes, releasing the connection on all paths."""
    graph = GraphService(store)
    try:
        stats = graph.stats()
        if len(stats['snapshots']) != 1 or stats['snapshots'][0]['dataset_kind'] != 'fixture':
            raise ValueError('Only the fictional demo snapshot is accepted')
        if any(stats[name] != expected for name, expected in EXPECTED_COUNTS.items()):
            raise ValueError('Unexpected fictional demo graph counts')
        if stats['snapshots'][0]['snapshot_id'] != 'fixture-2025':
            raise ValueError('Unexpected demo snapshot')
        result = graph.paths('fixture-2025', 'B', 'D', max_depth=3)
        if result['paths'] != [EXPECTED_PATH] or result['truncated']:
            raise ValueError('The expected B → C → D path was not returned')
        if {a['id'] for a in result['assertions']} != {'a2', 'a3'}:
            raise ValueError('Unexpected path assertions')
        if any(a['review_status'] != 'fixture_verified' for a in result['assertions']):
            raise ValueError('The demo must not claim human review')
        evidence = [graph.evidence('fixture-2025', key) for key in ('ev2', 'ev3')]
        generation = Path(stats['store_path']).parent
        for item in evidence:
            report = item['report']
            source = safe_path(generation / 'sources', report['local_path'])
            if digest(source) != report['sha256']:
                raise ValueError('Fictional source checksum mismatch')
            text = source.read_text(encoding='utf-8')
            loc = item['locator']
            if text[loc['text_start']:loc['text_end']] != item['quote']:
                raise ValueError('Evidence does not match the fictional original text')
        # Paths in the evidence describe the package, not this machine.
        stats['store_path'] = Path(stats['store_path']).relative_to(store.resolve()).as_posix()
        return {'stats': stats, 'query': {'snapshot_id': 'fixture-2025', 'source_id': 'B',
                                       'target_id': 'D', 'max_depth': 3},
                'result': result, 'evidence': evidence}
    finally:
        graph.close()


def verify(store: Path) -> dict:
    """Open, query, close, and reopen the selected runtime; never open concurrently."""
    first = inspect_store(store)
    graph_path = store / first['stats']['store_path']
    first_hash = digest(graph_path)
    second = inspect_store(store)
    if first != second or digest(graph_path) != first_hash:
        raise ValueError('Read-only close/reopen changed the graph or query results')
    return {'status': 'passed', 'dataset_kind': 'fixture', 'real_model_calls': 0,
            'close_reopen_equal': True, 'graph_sha256_unchanged': True,
            'graph_sha256': first_hash, 'first_open': first, 'reopened': second}


INSTRUCTIONS = '''# FinTrace fictional demo store

This package contains a real persistent Relate graph and the project-authored
fictional source text. It contains no real-company materials, model credentials,
investigation history or human review decisions.

After cloning FinTrace and installing its locked dependencies, extract this ZIP
into a NEW directory. From the FinTrace checkout, replace DEMO/store below with
the extracted store path:

```sh
uv run fintrace graph-check --store DEMO/store
uv run python scripts/prepare_demo_store.py verify --store DEMO/store
uv run fintrace serve --store DEMO/store --host 127.0.0.1 --port 8001
```

Never run the CLI against this store while its web service is running. Each
verification closes the first read-only connection before reopening the graph.
The expected path is B → C → D, supported by a2/a3 and ev2/ev3. The database is
at store/generations/<generation>/graph.rl. All store references are relative.

proof.json records actual generation, counts, path rows, evidence, read-only
close/reopen equality, and a second check after extracting the archive elsewhere.
These checks were performed on the recorded platform only; they do not establish
cross-platform compatibility or financial accuracy. No model call is needed.
'''


def create(output: Path) -> dict:
    fixture = ROOT / 'fixtures/demo'
    package = validate_package(fixture)
    if package['manifest']['dataset_kind'] != 'fixture':
        raise ValueError('The bundled fixture must remain explicitly fictional')
    # Exclusive creation prevents overwriting an existing store or prior proof.
    output.mkdir(parents=True, exist_ok=False)
    store = output / 'store'
    imported = import_package(fixture, store)
    proof = verify(store)
    generation = imported['generation_id']
    files = [Path('active.json'), Path(f'generations/{generation}/graph.rl'),
             Path(f'generations/{generation}/manifest.json')]
    for report in package['reports']:
        for name in ('local_path', 'normalized_text_path'):
            if report[name]:
                files.append(Path(f'generations/{generation}/sources') / report[name])
    files = sorted(set(files))
    manifest = []
    for relative in files:
        path = safe_path(store, relative.as_posix())
        if path.is_symlink() or not path.is_file():
            raise ValueError('Store payload must contain regular files only')
        manifest.append({'path': 'store/' + relative.as_posix(), 'size': path.stat().st_size,
                         'sha256': digest(path)})
    archive_path = output / 'FinTrace-demo-store.zip'
    with zipfile.ZipFile(archive_path, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
        for relative in files:
            archive.write(store / relative, 'store/' + relative.as_posix())
    # Read the actual extracted ZIP, not an in-memory graph or a second import.
    with tempfile.TemporaryDirectory(prefix='fintrace-store-relocation-') as temporary:
        extracted = Path(temporary)
        with zipfile.ZipFile(archive_path) as archive:
            archive.extractall(extracted)
        relocated = verify(extracted / 'store')
        if relocated != proof:
            raise ValueError('Extracted store differs from the original store')
    proof.update(created_at=datetime.now(timezone.utc).isoformat(),
                 host={'system': platform.system(), 'machine': platform.machine()},
                 input='fixtures/demo', import_result=imported,
                 archive_extraction_reopen_equal=True, files=manifest)
    save(output / 'proof.json', proof)
    (output / 'README.md').write_text(INSTRUCTIONS, encoding='utf-8')
    with zipfile.ZipFile(archive_path, 'a', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(output / 'proof.json', 'proof.json')
        archive.write(output / 'README.md', 'README.md')
    (output / 'SHA256SUMS').write_text('\n'.join(
        f'{digest(output / name)}  {name}' for name in ('FinTrace-demo-store.zip', 'proof.json', 'README.md')) + '\n')
    return {'status': 'passed', 'archive': archive_path.name, 'relate_version': proof['first_open']['stats']['relate_version'],
            'generation_id': generation, 'counts': imported['counts'], 'path': EXPECTED_PATH,
            'close_reopen_equal': True, 'archive_extraction_reopen_equal': True,
            'graph_sha256': proof['graph_sha256'], 'archive_sha256': digest(archive_path)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    build = commands.add_parser('create', help='Create a new fictional-only portable store package')
    build.add_argument('--output', type=Path, required=True)
    check = commands.add_parser('verify', help='Verify a stopped demo store by closing and reopening it')
    check.add_argument('--store', type=Path, required=True)
    args = parser.parse_args()
    result = create(args.output) if args.command == 'create' else verify(args.store)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
