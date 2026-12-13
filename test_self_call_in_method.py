#!/usr/bin/env python3
"""`Self()` used as a VALUE inside a method constructs the receiver's struct.

Mojo's `Self` is the receiver type, so `var t = Self()` inside `P.__init__`
allocates a `P` and runs its default `__init__`, exactly like `var t = P()`.
The lowering for `Self()` is separate from the one for an explicit struct
name (`emit_calls._lower_self_ctor` vs the ordinary constructor arm), and it
used to fall through to a call of a `<Struct>___new` symbol that nothing in
this compiler ever DEFINES: the decl-only stub at `module_gen`'s
`_self_ctor_stubs` emission made the program fail at LINK

    Undefined symbols for architecture arm64:
      "_P___new", referenced from:
          _selfassign_p_P___init___... in ...o

for a struct defined in the very translation unit being compiled. The
explicit-type spelling of the same program (`var t = P()`) linked and ran all
along, which is what pinned the fault on the `Self` spelling and not on the
constructor or the `self = t` receiver store (the latter is pinned by
test_self_assign_in_init.py's `local` case, which uses `P()`).

The second pin spells `Self(7)` (an argument, not just the default overload)
inside an ordinary method: the alias must select the same `__init__` overload
the explicit spelling does, so the fix cannot be a zero-argument special case.

The regression is asserted on stdout of the LINKED program, not on the C
text: both spellings produce plausible-looking C, and only the link/run
tells them apart. Each pin also asserts the C carries no `___new` mention at
all — the symbol is undeclarable across units (this unit's own symbols are
module-qualified; the stub was quoted as the bare name) as well as undefined.

    python3 tools/memslot.py --gb 8 --label self-call -- \\
        python3 test_self_call_in_method.py
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from exec_budget import SWEEP_TIMEOUT_S, run_captured  # noqa: E402
RUNTIME = os.path.join(HERE, 'runtime')
TMP = os.path.join(HERE, '.tmp')

# Real Mojo: `7`. The `___new`-stub bug: link error (undefined `P___new`).
SELF_CALL_SRC = '''struct P:
    var a: Int
    def __init__(out self):
        self.a = 0
    def __init__(out self, copy: Int):
        var t = Self()
        t.a = copy
        self = t

def main():
    var p = P(7)
    print(p.a)
'''

# `Self()` passed WITH arguments, inside a non-constructor method: the alias
# must select the same `__init__` overload the explicit spelling does.
SELF_CALL_ARG_SRC = '''struct P:
    var a: Int
    def __init__(out self):
        self.a = 0
    def __init__(out self, v: Int):
        self.a = v
    def make(self) -> Int:
        var t = Self(7)
        return t.a

def main():
    var p = P()
    print(p.make())
'''


def _compile_program(src, name):
    """`src`'s C plus the real `main` entry point the library path omits."""
    os.makedirs(TMP, exist_ok=True)
    import build_stdlib_dylib
    c = build_stdlib_dylib.compile_module_to_c(
        src, os.path.join(TMP, name + '.mojo'), name, linkable=False)
    return c + f'\nint main(void) {{ _{name}_main(); return 0; }}\n'


def _run_program(c, name):
    """Compile, link against the runtime, RUN, and return stdout."""
    import build_config
    c_file = os.path.join(TMP, name + '.c')
    exe = os.path.join(TMP, name + '.exe')
    with open(c_file, 'w') as f:
        f.write(c)
    r = subprocess.run(
        [build_config.find_gcc(), '-fgimple', '-I' + RUNTIME, '-o', exe,
         c_file, os.path.join(RUNTIME, 'fire_runtime.c')],
        capture_output=True, text=True, timeout=SWEEP_TIMEOUT_S)
    assert r.returncode == 0, (
        'gcc/link rejected the generated C:\n' + r.stderr[-3000:])
    p = run_captured([exe],  text=True)
    assert p.returncode == 0, (p.returncode, p.stderr[-2000:])
    return p.stdout


def _assert_no_new_stub(c, name):
    """The decl-only stub (and the call it made) named a symbol nothing
    defines: `int64_t P___new(...)`. Neither may come back."""
    stub = name + '___new'
    assert stub not in c, (
        f'the generated C still mentions the undefined `{stub}` stub:\n'
        + '\n'.join(l for l in c.splitlines() if stub in l))


def test_self_call_constructs_receiver_struct():
    c = _compile_program(SELF_CALL_SRC, 'selfcall_ctor')
    _assert_no_new_stub(c, 'P')
    out = _run_program(c, 'selfcall_ctor')
    assert out == '7\n', f'compiled stdout {out!r} != real Mojo 7'


def test_self_call_with_args_selects_overload():
    c = _compile_program(SELF_CALL_ARG_SRC, 'selfcall_args')
    _assert_no_new_stub(c, 'P')
    out = _run_program(c, 'selfcall_args')
    assert out == '7\n', f'compiled stdout {out!r} != real Mojo 7'


if __name__ == '__main__':
    test_self_call_constructs_receiver_struct()
    test_self_call_with_args_selects_overload()
    print('PASS: Self() in a method constructs the receiver struct')
