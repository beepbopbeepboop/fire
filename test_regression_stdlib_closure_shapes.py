"""Regression pins for shapes met while compiling the Python stdlib closure
(bugs/focus/CODEGEN_python_stdlib_closure_compilation.md).

Each program is built with `fire.py build`, run, and compared with CPython on
the same text.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

# A method whose result is another generator method's handle: the call was
# typed as the int64 word of the `mojo_gen_note_a3` ABI although the method's
# own definition returns `MojoGenerator *` (gcc -Wint-conversion).
RETURNED_GENERATOR = '''
class L:
    def __init__(self):
        self.v = [1, 2]
    def gen(self):
        for x in self.v:
            yield x
    def m(self):
        return self.gen()
    @property
    def items(self):
        return self.gen()

def main():
    x = L()
    for n in x.m():
        print(n)
    for n in x.items:
        print(n)

main()
'''

# A `@property` that is a generator (email._header_value_parser's
# `MimeParameters.params`): it is split into a generator method and a property
# returning its handle, so the body gets the ordinary lowering (dict of lists,
# `sorted(key=...)`).
PROPERTY_GENERATOR = '''
class L(list):
    @property
    def params(self):
        params = {}
        for token in self:
            name = token.strip()
            if name not in params:
                params[name] = []
            params[name].append((len(token), token))
        for name, parts in params.items():
            parts = sorted(parts, key=lambda p: p[0])
            yield name, len(parts)

def main():
    x = L()
    x.append(' aa ')
    x.append('b')
    x.append('aa')
    for n, c in x.params:
        print(n, c)

main()
'''

PROGRAMS = [
    ('returned-generator', RETURNED_GENERATOR),
    ('property-generator', PROPERTY_GENERATOR),
]


def run_one(name: str, source: str) -> bool:
    want = run_captured([sys.executable, '-c', source])
    td = tempfile.mkdtemp(prefix='closure_')
    src_path = os.path.join(td, 'prog.py')
    with open(src_path, 'w') as f:
        f.write(source)
    out = os.path.join(td, 'prog')
    built = subprocess.run(
        [sys.executable, os.path.join(HERE, 'fire.py'), 'build', src_path, '-o', out],
        capture_output=True, text=True, cwd=td)
    if built.returncode != 0 or not os.path.exists(out):
        print(f'FAIL  {name}: build rc={built.returncode}: {built.stderr[-1500:]}')
        return False
    got = run_captured([out])
    if got.returncode != 0 or got.stdout != want.stdout:
        print(f'FAIL  {name}: rc={got.returncode} stdout={got.stdout!r} '
              f'want={want.stdout!r} stderr={got.stderr[:500]!r}')
        return False
    print(f'PASS  {name}')
    return True


def main() -> int:
    ok = [run_one(name, src) for name, src in PROGRAMS]
    print(f'{sum(ok)} passed, {len(ok) - sum(ok)} failed')
    return 0 if all(ok) else 1


if __name__ == '__main__':
    sys.exit(main())
