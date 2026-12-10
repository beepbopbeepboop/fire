#!/usr/bin/env python3
"""Regression: a call's element type is read from its OWN caller's scope.

`_gmh_record_param_elem`'s call-site pass walks every caller body and types a
bare-name argument from that body's scanned local map. The module-level
caller entry (`<toplevel>`) used to be handed the WHOLE statement list, so its
name-keyed map merged every function's locals. In Tools/cases_generator/
analyzer.py, `analyze_stack` declares a local `inputs: list[StackItem]`, and
`make_uop` (a different function) passes its own `inputs` parameter to
`analyze_caches`. The module-level walk saw the `analyze_stack` local, so
`analyze_caches`'s parameter was recorded as a `StackItem *` list and its loop
variable was cast to `StackItem *`. Reading `.name` through that layout returns
the bytes at the wrong offset (`CacheEffect` puts its inherited `context` field
first), so the compiled analyzer printed garbage where CPython prints the cache
entry names.

The program below has exactly that shape in miniature. The fast half checks
the generated C: `cache_entries` must not cast its element to `StackItem *`.
The slow half builds the program with `fire.py build`, runs it, and requires
the same stdout as CPython.

Run: `python3 test_codegen_toplevel_caller_scope.py`   (~2 min cold, < 1 GB)
"""
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRATCH = os.path.join(HERE, '.tmp')
os.makedirs(SCRATCH, exist_ok=True)
sys.path.insert(0, HERE)

PROGRAM = r'''
from dataclasses import dataclass, field


@dataclass
class Node:
    context: int | None = field(init=False, compare=False, default=None)


@dataclass
class StackEffect(Node):
    name: str = ""
    size: str = ""


@dataclass
class CacheEffect(Node):
    name: str = ""
    size: int = 0


InputEffect = StackEffect | CacheEffect


@dataclass
class StackItem:
    name: str
    size: str


@dataclass
class CacheEntry:
    name: str
    size: int


def count_stack(items: list[StackEffect]) -> int:
    inputs: list[StackItem] = [StackItem(i.name, i.size) for i in items]
    return len(inputs)


def cache_entries(inputs: list[InputEffect]) -> list[CacheEntry]:
    caches = [i for i in inputs if isinstance(i, CacheEffect)]
    return [CacheEntry(i.name, int(i.size)) for i in caches]


def build(inputs: list[InputEffect]) -> list[CacheEntry]:
    return cache_entries(inputs)


class Reader:
    def read(self, xs: list[InputEffect]) -> int:
        # A method is a caller too: its call into `build` must still reach
        # the callee's parameter contract, from the method's own scope.
        return len(build(xs))


def main() -> None:
    items: list[StackEffect] = [StackEffect("value", "")]
    print(count_stack(items))
    xs: list[InputEffect] = [CacheEffect("counter", 1), StackEffect("v", "")]
    print(Reader().read(xs))
    for e in build(xs):
        print(e.name, e.size)


main()
'''


def _c_check() -> str | None:
    """`cache_entries`'s element must not be typed as the unrelated StackItem.

    Before the fix, the module-level caller entry recorded `inputs` as a
    `StackItem *` list, and the loop variable was then cast to `StackItem *`
    inside `cache_entries`. The check is on that function's own body, because
    `StackItem` appears in every program that declares it.
    """
    import build_stdlib_dylib as b
    path = os.path.join(HERE, 'no_such_dir_toplevel_caller_scope', 'p.mojo')
    c = b.compile_module_to_c(PROGRAM, path, 'p', linkable=False)
    m = re.search(r'\nMojoList \* \w*cache_entries_\w+ \(MojoList \* inputs\)\s*\n\{', c)
    if m is None:
        return 'cache_entries is not in the generated C'
    body = c[m.end():c.index('\n}', m.end())]
    if '(StackItem *)' in body:
        return ('cache_entries casts its element to StackItem *: the call-site '
                'element type came from another function\'s local `inputs`')
    return None


def main() -> int:
    bad = _c_check()
    if bad:
        print(f'FAIL  test_codegen_toplevel_caller_scope  {bad}')
        return 1

    tmp = tempfile.mkdtemp(dir=SCRATCH)
    try:
        src = os.path.join(tmp, 'toplevel_caller_scope.py')
        with open(src, 'w') as f:
            f.write(PROGRAM)

        ref = subprocess.run([sys.executable, src], capture_output=True, text=True,
                             timeout=120)
        if ref.returncode != 0:
            print(f'FAIL  test_codegen_toplevel_caller_scope  CPython exit {ref.returncode}: '
                  f'{ref.stderr[:500]}')
            return 1

        exe = os.path.join(tmp, 'toplevel-caller-scope-bin')
        build = subprocess.run(
            [sys.executable, os.path.join(HERE, 'tools', 'memslot.py'), '--gb', '8',
             '--label', 'toplevel-caller-scope-build', '--',
             sys.executable, os.path.join(HERE, 'fire.py'), 'build', '-o', exe, src],
            capture_output=True, text=True, cwd=HERE, timeout=600)
        if build.returncode != 0 or any('error:' in ln for ln in (build.stdout + build.stderr).splitlines()):
            print(f'FAIL  test_codegen_toplevel_caller_scope  build exit {build.returncode}: '
                  f'{(build.stdout + build.stderr)[:500]!r}')
            return 1

        got = subprocess.run([exe], capture_output=True, text=True, timeout=60)
        if got.returncode != 0:
            print(f'FAIL  test_codegen_toplevel_caller_scope  binary exit {got.returncode}: '
                  f'{(got.stdout + got.stderr)[:500]!r}')
            return 1
        if got.stdout != ref.stdout:
            print('FAIL  test_codegen_toplevel_caller_scope  binary output differs from CPython:\n'
                  f'  cpython: {ref.stdout!r}\n  binary:  {got.stdout!r}')
            return 1

        print('PASS  a call\'s element type comes from its own caller, not a module-wide name map')
        return 0
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
