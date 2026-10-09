"""Check staged files (default) or one Git ref without printing secret values.

This is a scoped pre-publication check, not a comprehensive security audit.
Usage: python scripts/check-public-source.py [--ref HEAD]
"""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BASE = '749186d40894b40b9fd0589791fec243d42e60c9'
VENDOR = 'backend/app/vendor/fanqie_publisher/'


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT)


def blob_sha(data):
    return hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ref', help='Inspect a committed tree instead of the index')
    args = parser.parse_args()
    listing = git('ls-tree', '-r', '-z', '--name-only', args.ref) if args.ref else git('ls-files', '-z')
    paths = [p.decode('utf-8') for p in listing.split(b'\0') if p]
    findings = []
    contents = {}
    patterns = {
        'private-key': re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----'),
        'provider-key': re.compile(r'\bsk-[A-Za-z0-9_-]{24,}\b'),
        'github-token': re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b'),
        'aws-access-key': re.compile(r'\bAKIA[A-Z0-9]{16}\b'),
    }
    for path in paths:
        p = PurePosixPath(path)
        lower = path.lower()
        private = (any(part.lower() in {'.venv', 'node_modules', 'data', 'storage', '.auth', 'logs', 'outputs', '.publish-check'} for part in p.parts)
                   or (p.name.startswith('.env') and p.name != '.env.example')
                   or p.suffix.lower() in {'.db', '.sqlite', '.sqlite3', '.key', '.pem', '.har', '.log', '.onnx'}
                   or p.name.endswith(('.db-wal', '.db-shm'))
                   or p.name.lower().startswith(('cookies', 'storage-state', 'storage_state'))
                   or lower.startswith(('backend/static/', 'frontend/dist/')))
        if private:
            findings.append({'path': path, 'rule': 'private-or-generated-path'})
        data = git('show', f'{args.ref}:{path}' if args.ref else f':{path}')
        contents[path] = data
        if len(data) > 10_000_000:
            findings.append({'path': path, 'rule': 'unexpected-large-file'})
        if b'\0' in data:
            continue
        for line_number, line in enumerate(data.decode('utf-8', errors='replace').splitlines(), 1):
            for name, pattern in patterns.items():
                for match in pattern.finditer(line):
                    # Obvious documentation placeholders are not credentials.
                    if any(marker in match.group().lower() for marker in ('example', 'your-', 'placeholder')):
                        continue
                    findings.append({'path': path, 'line': line_number, 'rule': name})
    expected = {
        'LICENSE': git('rev-parse', BASE + ':LICENSE').decode().strip(),
        'README_UPSTREAM.md': git('rev-parse', BASE + ':README.md').decode().strip(),
        VENDOR + 'upstream.py': 'dacfd06ade026394b421214e22a553ce8fbb0ff0',
        VENDOR + 'LICENSE': '1c5d0fa95d25544789edc583b7efef0cf6547f1d',
    }
    for path, expected_sha in expected.items():
        if path not in contents or blob_sha(contents[path]) != expected_sha:
            findings.append({'path': path, 'rule': 'upstream-provenance-mismatch'})
    for path in ('README.md', 'MODIFICATIONS.md', 'THIRD_PARTY_NOTICES.md', VENDOR + 'NOTICE.md'):
        if path not in contents:
            findings.append({'path': path, 'rule': 'missing-attribution'})
    print(json.dumps({'tree': args.ref or 'index', 'file_count': len(paths), 'findings': findings,
                      'scope': 'private paths, common token patterns, upstream license and vendored blob identity'},
                     ensure_ascii=False, indent=2))
    return 1 if findings else 0


if __name__ == '__main__':
    sys.exit(main())
