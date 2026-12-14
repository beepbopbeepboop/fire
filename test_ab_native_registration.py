#!/usr/bin/env python3
"""The `ab-native` registration describes the job as it is registered: enabled.

The job carries no `disabled=` and no `expect=` (tools/suite.py's `test('ab-native', ...)`),
so `--list` shows it enabled. Its `memwhy` is printed by `--list` and `--dry-run`, and
it must not tell the reader the job is disabled: that text predates the marker's
removal (2026-11-13), and a reader who trusts it stops looking for the red this
job exists to show.

Run: python3 test_ab_native_registration.py   (exit 0 = pass)
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'tools'))

import suite  # noqa: E402


def check() -> list[str]:
    failures = []
    spec = suite.REGISTRY['ab-native']
    if suite.is_disabled(spec):
        failures.append('ab-native is registered disabled; it must be enabled')
    if getattr(spec, 'expect', None):
        failures.append('ab-native carries expect=; the job is red by design, not marked')
    memwhy = getattr(spec, 'memwhy', '') or ''
    if 'disabled' in memwhy.lower():
        failures.append('ab-native memwhy still says the job is disabled: ' + repr(memwhy[:120]))
    failures.extend(dangling_citations())
    return failures


DELETED_PART_STEM = 'gate-ab-native-part'
SCAN_DIRS = ('', 'mojo', 'tools')


def dangling_citations() -> list[str]:
    """No source file may cite a `gate-ab-native-partN` doc: those docs were deleted
    when their fixes landed, so the citation names nothing. Cite the fix commit."""
    hits = []
    for sub in SCAN_DIRS:
        base = os.path.join(HERE, sub)
        for name in sorted(os.listdir(base)):
            path = os.path.join(base, name)
            if not (os.path.isfile(path) and name.endswith('.py')) or name == os.path.basename(__file__):
                continue
            with open(path, encoding='utf-8', errors='replace') as fh:
                for n, line in enumerate(fh, 1):
                    if DELETED_PART_STEM in line:
                        rel = os.path.relpath(path, HERE)
                        hits.append(f'{rel}:{n} cites a deleted doc ({DELETED_PART_STEM}*)')
    return hits


if __name__ == '__main__':
    fails = check()
    for f in fails:
        print('FAIL:', f)
    if fails:
        sys.exit(1)
    print('OK: ab-native is enabled and its memwhy does not say otherwise')
