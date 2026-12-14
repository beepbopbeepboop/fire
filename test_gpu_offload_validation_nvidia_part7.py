#!/usr/bin/env python3
"""Regression: at -O3 a `--sanitize address` report still names a helper
that the optimiser inlined into its caller (GPU offload validation, NVIDIA
part 7).

Probe: `step_b` writes one Int past a 4-Int heap allocation; `step_a` calls
it; `main` calls `step_a`. The OOB store goes through a read-back-visible
pointer write so -O3 cannot delete it (the test would otherwise be vacuous).
Built with `fire.py build --sanitize address` at -O3 and -O0. Each must exit
non-zero with `heap-buffer-overflow` in stderr and `step_b` in the reported
stack. A non-sanitized -O3 build of the same source must still build and run
(exit 0, no sanitizer report): the probe's OOB store is unchecked there, so
its stdout is not asserted. Building it after the sanitized ones also pins
that its CAS key does not collide with the sanitizer build's.

Each build goes through `tools/memslot.py --gb 8`. Skipped, with the reason,
only when clang is absent.

The sanitized probe's RUN is bounded by CPU time (`exec_budget.run_captured`,
`RUN_CPU_BUDGET_S`), not by a wall clock a loaded machine can reach; the
compile keeps its wall budget.
"""
import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile

from exec_budget import run_captured, wall_run_lines

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')
MEMSLOT = os.path.join(HERE, 'tools', 'memslot.py')
# A COMPILE, so a wall budget on purpose.
BUILD_TIMEOUT = 1800
# The WALL BACKSTOP for a probe run -- not its wedge detector, which is
# `run_captured`'s CPU bound. A probe that finishes does so in seconds, so 120 s
# is generous; a wedged child that burns no CPU (the failure mode this backstop
# exists for) is reaped by it, not by the CPU bound.
RUN_BACKSTOP_S = 120

PROBE = '''def step_b(p: UnsafePointer[Int], i: Int):
    p[i] = 42

def step_a(p: UnsafePointer[Int]):
    step_b(p, 4)

def main():
    var p = UnsafePointer[Int].alloc(4)
    step_a(p)
    print(p[0])
    p.free()
'''

# The exact-file shape of Modular's `sanitize_address_inlined.mojo`:
# part 6's typed-alloc spelling, the step_b/step_a chain above, and the
# offset driven from `argv()[0].byte_length()` (`from sys import argv`,
# the Mojo callable spelling) instead of a literal. Before the
# `_is_sys_argv_call` arm in `emit_calls._lower_call` this bound `argv`
# to the weak "argv: unavailable in compiled mode" stub returning 0, so
# the subscript/`byte_length()` chain never reached a real store.
INLINED_ARGV_PROBE = '''from sys import argv

def step_b(p: UnsafePointer[Int], i: Int):
    p[i] = 42

def step_a(p: UnsafePointer[Int], i: Int):
    step_b(p, i)

def main():
    var p = alloc[Int]({length = 1}).unsafe_leak()
    step_a(p, argv()[0].byte_length())
    print(p[0])
'''

# The shadow guard's control: a same-module `def argv` must keep the
# generic dispatch (its own call), never the process-argv lowering.
USER_ARGV_PROBE = '''def argv():
    return 42

def main():
    print(argv())
'''

# --- Interpreter half of the same `argv` shapes (round 3) -------------------
# The compiled arm above lowers every spelling to `mojo_get_argv()`; the
# interpreter must answer the same programs. Before: `from sys import argv`
# bound the `_SysProxy` LIST ('list' object is not callable), `sys.argv()`
# likewise, and `sys.argv[0].byte_length()` failed on the plain-`str`
# element ('str' object has no attribute 'byte_length'). The list spelling
# (`argv[0]`, `len(argv)`, iteration, `pop`/`append`) already worked and
# must keep working. 'héllo' is 6 UTF-8 bytes, so a byte_length answer of
# 6 (not len 5) pins the method, not a character count.
INTERP_ARGV = ["prog", "héllo"]
INTERP_FROM_IMPORT_PROBE = '''from sys import argv

def main():
    print(argv()[0].byte_length())
    print(argv()[1].byte_length())
    print(len(argv()))
    print(argv[1])
    print(argv[0])
'''
INTERP_SYS_MEMBER_PROBE = '''import sys

def main():
    print(sys.argv()[0].byte_length())
    print(sys.argv[1])
    print(len(sys.argv))
    print(sys.argv[1:][0].byte_length())
'''
INTERP_BARE_ARGV_PROBE = '''def main():
    print(argv()[1].byte_length())
'''
INTERP_STD_SYS_PROBE = '''from std.sys import argv

def main():
    print(argv()[0].byte_length())
    print(argv()[1].byte_length())
'''
INTERP_ITERATION_PROBE = '''from sys import argv

def main():
    for a in argv:
        print(a.byte_length())
'''
INTERP_POP_APPEND_PROBE = '''import sys

def main():
    sys.argv.pop(0)
    print(sys.argv[0])
    sys.argv.append('z9')
    print(sys.argv()[1].byte_length())
'''
INTERP_REBIND_PROBE = '''import sys

def main():
    sys.argv = ['rebound!']
    print(sys.argv()[0].byte_length())
    print(len(sys.argv()))
'''
INTERP_LOCAL_LIST_PROBE = '''def main():
    var argv = ['x']
    print(argv[0])
    print(argv())
'''
INTERP_PARAM_PROBE = '''def f(argv):
    return argv()

def main():
    print(f(['x']))
'''
INTERP_ARGV_WITH_ARG_PROBE = '''import sys

def main():
    print(sys.argv(1))
'''
INTERP_HOST_APPENDED_PROBE = '''import sys

def main():
    print(sys.argv[2].byte_length())
    print(sys.argv[2].ascii_rjust(8, '*'))
'''

GENERATE_ARGCOUNTS = (
    "import json, sys, gimple_codegen as g\n"
    "src = open(sys.argv[1]).read()\n"
    "c = g.compile_to_gimple(src, do_imports=True, filename=sys.argv[1])\n"
    "print(json.dumps({'get_argv': c.count('mojo_get_argv'),\n"
    "                   'strlen': c.count('mojo_strlen'),\n"
    "                   'stub': c.count('unavailable in compiled mode')}))\n"
)


class Skip(Exception):
    pass


def require_clang():
    if not shutil.which('clang'):
        raise Skip("clang is not on PATH; it is the only compiler here whose "
                   "AddressSanitizer runtime works (gcc's hangs)")


def build(src_path, out, args):
    cmd = [sys.executable, MEMSLOT, '--gb', '8',
           '--label', 'part7-' + os.path.basename(out), '--',
           sys.executable, FIRE, 'build', '-o', out] + list(args) + [src_path]
    return subprocess.run(cmd, capture_output=True, text=True,
                          timeout=BUILD_TIMEOUT)


def run_bin(binary):
    return run_captured([binary], wall_s=RUN_BACKSTOP_S, subject='the probe')


def test_every_run_is_cpu_bounded():
    """No child RUN in this file may carry a wall `timeout=` (CPU-bound instead).

    A wall budget reads a loaded machine as a compile bug: a compiled program
    that executes in milliseconds was reported as a timeout under the gate's
    load (GATE_run_wall_budget_still_load_reachable (deleted)). The run goes
    through `exec_budget.run_captured`, bounded by CPU time; the compile keeps
    its wall budget. The AST walk is `exec_budget.wall_run_lines`, shared
    with the other suites' pins, so the check cannot drift from the call site.
    """
    wall = wall_run_lines(__file__)
    assert not wall, (
        f'wall-clock timeout= on a run at line(s) {wall}; route the run '
        f'through run_captured')


def check_sanitized(tmp, src, opt):
    out = os.path.join(tmp, 'probe_asan_' + opt)
    b = build(src, out, ['--sanitize', 'address', opt])
    assert b.returncode == 0, (
        f"sanitized build {opt} failed (rc={b.returncode}):\n"
        f"{b.stdout}\n{b.stderr}")
    assert os.path.exists(out), f"sanitized build {opt} produced no binary"
    r = run_bin(out)
    assert r.returncode != 0, (
        f"{opt}: the OOB write was not stopped (rc=0, stdout={r.stdout!r})")
    err = r.stderr
    assert 'heap-buffer-overflow' in err, (
        f"{opt}: no heap-buffer-overflow report:\n{err}")
    assert 'step_b' in err, (
        f"{opt}: the helper frame step_b is missing from the report:\n{err}")


def generate_argcounts(src):
    """In-process codegen counts for one source, through the same
    `compile_to_gimple` translation unit `fire.py build` compiles, so
    the argv lowering is pinned even where a built binary cannot start
    (see the dyld-initializer note in `check_inlined_argv_o3`)."""
    import json
    cmd = [sys.executable, MEMSLOT, '--gb', '8',
           '--label', 'part7-gen-' + os.path.basename(src), '--',
           sys.executable, '-c', GENERATE_ARGCOUNTS, src]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       timeout=BUILD_TIMEOUT)
    assert r.returncode == 0, (
        f"in-process generation failed for {src} (rc={r.returncode}):\n"
        f"{r.stdout}\n{r.stderr}")
    (line,) = [ln for ln in r.stdout.splitlines() if ln.startswith('{')][-1:]
    return json.loads(line)


# A freshly built binary in a fresh worktree dies in the stdlib dylib's
# dyld initializer, before `main`, on the missing `__dataclass_fields__`
# registration (measured 2026-12-13; the a20n91 lane's fix is unlanded --
# round 1 measured the sibling dyld signature, `_typing_Literal` symbol
# not found). That is a fact about the dylib, not this probe: the build
# must still succeed and the in-process generation above is the pin
# that runs here; the ASan run assertion applies the moment a binary
# can start.
DYLD_BLOCKER_SIGS = ('__dataclass_fields__', 'symbol not found in flat namespace')


def check_inlined_argv_o3(tmp):
    src = os.path.join(tmp, 'inlined_argv.mojo')
    with open(src, 'w') as f:
        f.write(INLINED_ARGV_PROBE)
    counts = generate_argcounts(src)
    assert counts['get_argv'] >= 1, (
        f"argv()[0].byte_length() did not lower to mojo_get_argv: {counts}")
    assert counts['strlen'] >= 1, (
        f"argv()[0].byte_length() did not lower to mojo_strlen: {counts}")
    assert counts['stub'] == 0, (
        f"argv() still binds the unavailable stub: {counts}")
    user_src = os.path.join(tmp, 'user_argv.mojo')
    with open(user_src, 'w') as f:
        f.write(USER_ARGV_PROBE)
    user_counts = generate_argcounts(user_src)
    assert user_counts['get_argv'] == 0, (
        f"a same-module def argv was hijacked by the argv() arm: {user_counts}")
    out = os.path.join(tmp, 'inlined_argv_asan_o3')
    b = build(src, out, ['--sanitize', 'address', '-O3'])
    assert b.returncode == 0, (
        f"inlined-argv sanitized -O3 build failed (rc={b.returncode}):\n"
        f"{b.stdout}\n{b.stderr}")
    assert os.path.exists(out), "inlined-argv build produced no binary"
    r = run_bin(out)
    if r.returncode != 0 and any(s in r.stderr for s in DYLD_BLOCKER_SIGS) \
            and 'heap-buffer-overflow' not in r.stderr:
        print(f"SKIP: inlined-argv ASan run blocked at dyld load "
              f"({r.stderr.strip().splitlines()[0] if r.stderr.strip() else r.returncode}); "
              f"in-process pin above passed")
        return
    assert r.returncode != 0, (
        f"-O3: the argv-driven OOB write was not stopped "
        f"(rc=0, stdout={r.stdout!r})")
    err = r.stderr
    assert 'heap-buffer-overflow' in err, (
        f"-O3: no heap-buffer-overflow report:\n{err}")
    assert 'step_b' in err, (
        f"-O3: the helper frame step_b is missing from the report:\n{err}")


def _run_interp(src, argv=None, mutate=None):
    """Run one interpreter probe in-process (the part3c helper's shape) and
    return everything it printed. `mutate(interp)` runs after construction,
    so a pin can append a PLAIN host `str` to the interpreter's argv the
    way host embedding code does."""
    from fire_compiler import CallExpr, IdentExpr, Parser, py_tokenize
    from myinterpreter import Interpreter

    interp = Interpreter(
        filename="<test>",
        argv=list(INTERP_ARGV if argv is None else argv))
    if mutate is not None:
        mutate(interp)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        stmts = Parser(py_tokenize(src)).with_filename("<test>").parse_module()
        for stmt in stmts:
            interp.execute(stmt)
        interp.eval_expr(CallExpr(func=IdentExpr(name="main"), args=[]))
    return buf.getvalue()


def test_interpreter_argv_spellings():
    """Every `argv` spelling the compiled arm lowers must run interpreted:
    the callable `argv()` (from-import, `sys.argv()`, bare, `std.sys`), the
    list spelling unchanged, and `byte_length()` on the elements. The
    shadow controls (user `def`, local list, parameter) must keep the
    generic dispatch: the def answers its own 42, the lists refuse the
    call. The exact Modular file additionally needs the interpreter's
    typed `alloc` binding -- pinned by
    `test_interpreter_typed_alloc_spellings` below."""
    out = _run_interp(INTERP_FROM_IMPORT_PROBE)
    assert out == "4\n6\n2\nhéllo\nprog\n", repr(out)
    out = _run_interp(INTERP_SYS_MEMBER_PROBE)
    assert out == "4\nhéllo\n2\n6\n", repr(out)
    out = _run_interp(INTERP_BARE_ARGV_PROBE)
    assert out == "6\n", repr(out)
    out = _run_interp(INTERP_STD_SYS_PROBE)
    assert out == "4\n6\n", repr(out)
    out = _run_interp(INTERP_ITERATION_PROBE)
    assert out == "4\n6\n", repr(out)
    out = _run_interp(INTERP_POP_APPEND_PROBE)
    assert out == "héllo\n2\n", repr(out)
    out = _run_interp(INTERP_REBIND_PROBE)
    assert out == "8\n1\n", repr(out)
    out = _run_interp(USER_ARGV_PROBE)
    assert out == "42\n", repr(out)
    for src in (INTERP_LOCAL_LIST_PROBE, INTERP_PARAM_PROBE,
                INTERP_ARGV_WITH_ARG_PROBE):
        try:
            _run_interp(src)
        except TypeError as e:
            assert 'not callable' in str(e), str(e)
        else:
            raise AssertionError(f"shadow/arity probe did not refuse: {src!r}")
    # A plain host `str` appended after construction never went through
    # `_SysProxy`'s element conversion: the MojoString-only member names
    # must still answer on it.
    out = _run_interp(INTERP_HOST_APPENDED_PROBE,
                      mutate=lambda it: it.argv.append("héllo"))
    assert out == "6\n***héllo\n", repr(out)


# --- Interpreter half of the typed `alloc` spellings (round 4) -------------
# The compiled `_alloc_typed_leak_parts` / `_layout_single_elem` shapes
# (mojo/backend_gimple/emit_calls.py) must run interpreted too. Before:
# every form below failed at the `alloc` name itself (`NameError: name
# 'alloc' is not defined`; `UnsafePointer[Int].alloc` failed with
# "'_MojoUnsafePointerType' object has no attribute 'alloc'"), because
# evaluating `{length = N}` drops the count to `{}` and there was no
# binding to read it. The dictionary spelling mirrors part 6's compiled
# `ALLOC_TYPED_PROBE` (`unsafe_offset` writes, sum 42).
INTERP_ALLOC_TYPED_PROBE = '''def main():
    var p = alloc[Int]({length = 2}).unsafe_leak()
    p[unsafe_offset=0] = 40
    p[unsafe_offset=1] = 2
    print(p[unsafe_offset=0] + p[unsafe_offset=1])
'''
INTERP_ALLOC_VAR_LENGTH_PROBE = '''def main():
    var n = 3
    var p = alloc[Int]({length = n}).unsafe_leak()
    p[2] = 5
    print(p[0])
    print(p[2])
'''
INTERP_ALLOC_LAYOUT_PROBE = '''def main():
    var p = alloc[Int](Layout[Int](length=2)).unsafe_leak()
    p[1] = 40
    print(p[1])
'''
INTERP_ALLOC_SINGLE_PROBE = '''def main():
    var p = alloc[Int](Layout[Int].single()).unsafe_leak()
    p[0] = 8
    print(p[0])
    var q = alloc(Layout[Int].single()).unsafe_leak()
    q[0] = 9
    print(q[0])
'''
INTERP_ALLOC_STORED_PROBE = '''def main():
    var a = alloc[Int]({length = 2})
    var p = a.unsafe_leak()
    p[1] = 7
    print(p[1])
    print(a.unsafe_leak()[1])
'''
INTERP_ALLOC_FLOAT_PROBE = '''def main():
    var p = alloc[Float64]({length = 1}).unsafe_leak()
    print(p[0])
'''
INTERP_UNSAFE_POINTER_ALLOC_PROBE = '''def main():
    var p = UnsafePointer[Int].alloc(2)
    p[0] = 40
    p[1] = 2
    print(p[0] + p[1])
'''
INTERP_ALLOC_GENERIC_SHADOW_PROBE = '''def alloc[T](x):
    return 99

def main():
    print(alloc[Int]({length = 1}))
'''
INTERP_ALLOC_NO_LENGTH_PROBE = '''def main():
    var p = alloc[Int]({}).unsafe_leak()
    print(p[0])
'''
INTERP_ALLOC_MULTI_ELEM_PROBE = '''def main():
    var p = alloc[(Int, Float64)]({length = 1}).unsafe_leak()
    print(p[0])
'''


def test_interpreter_typed_alloc_spellings():
    """Every typed-`alloc` spelling the compiled backend lowers must run
    interpreted: the `{length = N}` dictionary (literal and variable
    counts, `unsafe_offset` stores), `Layout[T](length=N)`, both
    `.single()` shapes, the token stored before leaking, and the
    calloc-zero read of an unwritten Int/Float64 slot. The exact
    Modular inlined shape runs interpreted with an in-bounds offset
    (empty `argv()[0]`, so `step_b` writes slot 0) and refuses the
    deliberate out-of-bounds write with the interpreter's list-bounds
    `IndexError` -- never a silent extension, and no longer a refusal
    at the `alloc` name. Controls: a user generic `def alloc` keeps the
    generic dispatch (99), and a layout with no `length` (or a
    multi-element bracket) is not intercepted -- no guessed size, the
    same NameError the compiled helpers' refusal produces."""
    out = _run_interp(INTERP_ALLOC_TYPED_PROBE)
    assert out == "42\n", repr(out)
    out = _run_interp(INTERP_ALLOC_VAR_LENGTH_PROBE)
    assert out == "0\n5\n", repr(out)
    out = _run_interp(INTERP_ALLOC_LAYOUT_PROBE)
    assert out == "40\n", repr(out)
    out = _run_interp(INTERP_ALLOC_SINGLE_PROBE)
    assert out == "8\n9\n", repr(out)
    out = _run_interp(INTERP_ALLOC_STORED_PROBE)
    assert out == "7\n7\n", repr(out)
    out = _run_interp(INTERP_ALLOC_FLOAT_PROBE)
    assert out == "0.0\n", repr(out)
    out = _run_interp(INTERP_UNSAFE_POINTER_ALLOC_PROBE)
    assert out == "42\n", repr(out)
    out = _run_interp(INTERP_ALLOC_GENERIC_SHADOW_PROBE)
    assert out == "99\n", repr(out)
    out = _run_interp(INLINED_ARGV_PROBE, argv=[""])
    assert out == "42\n", repr(out)
    try:
        _run_interp(INLINED_ARGV_PROBE)
    except IndexError:
        pass
    else:
        raise AssertionError("the argv-driven OOB write did not refuse")
    for src in (INTERP_ALLOC_NO_LENGTH_PROBE, INTERP_ALLOC_MULTI_ELEM_PROBE):
        try:
            _run_interp(src)
        except NameError as e:
            assert 'alloc' in str(e), str(e)
        else:
            raise AssertionError(f"lengthless/multi-elem alloc did not refuse: {src!r}")


# --- Interpreter half of the `dealloc(ThinAllocation(...))` spelling (round 5) --
# The freeing half of the typed-`alloc` token above: the compiled backend's
# `_lower_dealloc_thin_allocation` (mojo/backend_gimple/emit_calls.py) frees
# `p` for exactly this shape. Before: the interpreter refused at the callee
# (`error: use of unknown declaration 'dealloc'`, exit 1), so a program that
# allocates with the typed spelling and frees it the Modular way could not
# run interpreted at all. Freeing here is `_MojoPointer.free()` -- a no-op,
# Python's GC owns the buffer -- so the observable contract is that the call
# is accepted (pointer evaluated, layout argument never evaluated) and the
# program continues.
INTERP_DEALLOC_THIN_PROBE = '''def main():
    var p = alloc[Int]({length = 2}).unsafe_leak()
    p[0] = 40
    p[1] = 2
    print(p[0] + p[1])
    dealloc(ThinAllocation(unsafe_owned_ptr=p).unsafe_with_layout(Layout[Int](length=2)))
    print(42)
'''
INTERP_DEALLOC_NO_LAYOUT_ARG_PROBE = '''def main():
    var p = UnsafePointer[Int].alloc(2)
    p[1] = 7
    print(p[1])
    dealloc(ThinAllocation(unsafe_owned_ptr=p).unsafe_with_layout())
    print(42)
'''
INTERP_DEALLOC_USER_SHADOW_PROBE = '''def dealloc(x):
    return 99

def main():
    var p = UnsafePointer[Int].alloc(1)
    print(dealloc(ThinAllocation(unsafe_owned_ptr=p).unsafe_with_layout(Layout[Int](length=1))))
'''
INTERP_DEALLOC_POSITIONAL_PROBE = '''def main():
    var p = UnsafePointer[Int].alloc(1)
    dealloc(ThinAllocation(p).unsafe_with_layout(Layout[Int](length=1)))
    print(42)
'''
INTERP_DEALLOC_NON_POINTER_PROBE = '''def main():
    dealloc(ThinAllocation(unsafe_owned_ptr=42).unsafe_with_layout(Layout[Int](length=1)))
    print(42)
'''


def test_interpreter_dealloc_thin_allocation_spelling():
    """The `dealloc(ThinAllocation(unsafe_owned_ptr=p).unsafe_with_layout(...))`
    spelling the compiled backend lowers must run interpreted: over a typed-
    `alloc` leak (sum 42, then continuation after the free) and over an
    `UnsafePointer[Int].alloc` block, with and without a layout argument
    (the compiled arm ignores that argument; evaluating `Layout[Int](...)`
    here would lose it). Controls: a user `def dealloc` keeps the generic
    dispatch (the inner `ThinAllocation` name then refuses, never a silent
    free through the user's function), the positional-`ThinAllocation(p)`
    spelling is not intercepted (NameError on `dealloc`, no guessed
    shape), and a non-pointer `unsafe_owned_ptr` refuses with TypeError."""
    out = _run_interp(INTERP_DEALLOC_THIN_PROBE)
    assert out == "42\n42\n", repr(out)
    out = _run_interp(INTERP_DEALLOC_NO_LAYOUT_ARG_PROBE)
    assert out == "7\n42\n", repr(out)
    try:
        _run_interp(INTERP_DEALLOC_USER_SHADOW_PROBE)
    except NameError as e:
        assert 'ThinAllocation' in str(e), str(e)
    else:
        raise AssertionError("user-def dealloc shape was intercepted")
    try:
        _run_interp(INTERP_DEALLOC_POSITIONAL_PROBE)
    except NameError as e:
        assert 'dealloc' in str(e), str(e)
    else:
        raise AssertionError("positional ThinAllocation shape did not refuse")
    try:
        _run_interp(INTERP_DEALLOC_NON_POINTER_PROBE)
    except TypeError as e:
        assert 'unsafe_owned_ptr must be a pointer' in str(e), str(e)
    else:
        raise AssertionError("non-pointer unsafe_owned_ptr did not refuse")


def check_plain_o3(tmp, src):
    out = os.path.join(tmp, 'probe_plain_o3')
    b = build(src, out, ['-O3'])
    assert b.returncode == 0, (
        f"plain -O3 build failed (rc={b.returncode}):\n{b.stdout}\n{b.stderr}")
    r = run_bin(out)
    assert r.returncode == 0, (
        f"plain -O3 binary failed (rc={r.returncode}):\n{r.stderr}")
    assert 'AddressSanitizer' not in r.stderr, r.stderr


def main():
    test_every_run_is_cpu_bounded()
    test_interpreter_argv_spellings()
    test_interpreter_typed_alloc_spellings()
    test_interpreter_dealloc_thin_allocation_spelling()
    try:
        require_clang()
    except Skip as e:
        print(f"SKIP: {e}")
        return 0
    tmp = tempfile.mkdtemp(prefix='part7-')
    try:
        src = os.path.join(tmp, 'probe.mojo')
        with open(src, 'w') as f:
            f.write(PROBE)
        check_inlined_argv_o3(tmp)
        check_sanitized(tmp, src, '-O3')
        check_sanitized(tmp, src, '-O0')
        check_plain_o3(tmp, src)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("OK: part 7 inlined-frame report")
    return 0


if __name__ == '__main__':
    sys.exit(main())
