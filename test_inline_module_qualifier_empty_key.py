#!/usr/bin/env python3
"""Regression: a relative import must never write the empty-string key
into `gen._inline_module_qualifiers`.

Symptom this pins: in a whole-program compile whose root module is
`app.py`, a package `pkg` whose `__init__.py` does `from . import jit`
plants `'' -> 'pkg'` in the inline-module qualifier map (for `'.'`,
`module.lstrip('.').replace('.', '_')` sanitizes to `''`). The root
compile's own module name IS `''`, so any reader that remaps `''`
through that map qualifies every root-defined function with the
importing package (`pkg_build_executable_<hash>` at the definition,
bare `build_executable_<hash>` at call sites — an undefined symbol at
link in the self-host build). The reader-side guard added for the
empty module name (an empty name sanitizes to no qualifier) masks the
spelling symptom; this test pins the invariant at the writers.

The fixture compiles a root module that imports the package, wraps
`GimpleGen._local_sibling_module_exports` and
`GimpleGen._resolve_import_module_qualifier` to snapshot
`_inline_module_qualifiers` after every call (the map is cleaned up by
the end of the pipeline, so a post-compile inspection cannot see a
transient `''` key), and fails if any snapshot contains it. It also
asserts the root-defined `build_executable` keeps its single
unqualified spelling at its extern, definition and call site.

Run:  python3 test_inline_module_qualifier_empty_key.py
"""
import os
import re
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

import gimple_codegen  # noqa: E402

FILES = {
    'app.py': (
        'import pkg\n'
        '\n'
        'def build_executable(name):\n'
        '    return name + "!"\n'
        '\n'
        'def main():\n'
        '    print(pkg.jit.run())\n'
        '\n'
        'main()\n'
    ),
    'pkg/__init__.py': 'from . import jit\n',
    'pkg/jit.py': (
        'def run() -> str:\n'
        '    from app import build_executable\n'
        '    return build_executable("hi")\n'
    ),
}


def _compile_with_snapshots():
    snapshots = []
    orig_local = gimple_codegen.GimpleGen._local_sibling_module_exports
    orig_resolve = gimple_codegen.GimpleGen._resolve_import_module_qualifier

    def wrap_local(self, module):
        result = orig_local(self, module)
        snapshots.append(
            (f'_local_sibling_module_exports({module!r})',
             dict(getattr(self, '_inline_module_qualifiers', {}) or {})))
        return result

    def wrap_resolve(self, mod):
        result = orig_resolve(self, mod)
        snapshots.append(
            (f'_resolve_import_module_qualifier({mod!r})',
             dict(getattr(self, '_inline_module_qualifiers', {}) or {})))
        return result

    gimple_codegen.GimpleGen._local_sibling_module_exports = wrap_local
    gimple_codegen.GimpleGen._resolve_import_module_qualifier = wrap_resolve
    try:
        with tempfile.TemporaryDirectory() as td:
            for rel, body in FILES.items():
                fp = os.path.join(td, rel)
                os.makedirs(os.path.dirname(fp), exist_ok=True)
                with open(fp, 'w') as fh:
                    fh.write(body)
            entry = os.path.join(td, 'app.py')
            c_src = gimple_codegen._run_pipeline(
                FILES['app.py'], filename=entry, do_imports=True)[0]
    finally:
        gimple_codegen.GimpleGen._local_sibling_module_exports = orig_local
        gimple_codegen.GimpleGen._resolve_import_module_qualifier = orig_resolve
    return c_src, snapshots


def main():
    failures = []
    c_src, snapshots = _compile_with_snapshots()

    if not snapshots:
        failures.append('the fixture never reached either qualifier writer; '
                        'the test would pass vacuously')
    # The `from . import jit` edge must actually be exercised.
    if not any("'.'" in label for label, _ in snapshots):
        failures.append(
            'no writer snapshot for the relative `from . import jit` '
            f'edge; snapshots={[label for label, _ in snapshots]}')

    for label, quad_map in snapshots:
        if '' in quad_map:
            failures.append(
                f'{label} left the empty-string key in '
                f'_inline_module_qualifiers: "" -> {quad_map[""]!r}')

    # The root-defined function keeps its unqualified spelling everywhere.
    for bogus in ('pkg_build_executable', 'mojo_middle_build_executable'):
        if bogus in c_src:
            failures.append(f'output contains the remapped spelling {bogus!r}')
    m = re.search(r'\b(build_executable_[0-9a-f]+)\s*\([^;\n]*\)\s*;'
                  r'\s*/\* from app \*/', c_src)
    if m is None:
        failures.append('no `/* from app */` extern for build_executable '
                        'in the output')
    else:
        symbol = m.group(1)
        occurrences = len(re.findall(r'\b%s\b' % re.escape(symbol), c_src))
        if occurrences < 3:
            failures.append(
                f'{symbol} appears {occurrences} time(s); expected at '
                'least its extern, its definition and its call site')
        if not re.search(r'\b%s\s*\([^;{}]*\)\s*\{' % re.escape(symbol), c_src):
            failures.append(f'{symbol} has no definition in the output')

    if failures:
        for f in failures:
            print('FAIL  inline_module_qualifier_empty_key:', f)
        return 1
    print('PASS  inline_module_qualifier_empty_key')
    return 0


if __name__ == '__main__':
    sys.exit(main())
