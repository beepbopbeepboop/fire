#!/usr/bin/env python3
"""Storing a value of a different kind into a list slot must stamp that
slot with the VALUE's kind, not the list's static element kind.

`a = [1, 2, 3]; a[0] = "y"` used to emit `mojo_list_set_int` (the setter
chosen from the LIST's element type, `int64_t`), so the string's bits
landed in the slot under kind 'i' and `print(a)` showed the pointer as a
decimal (`[4374263776, 2, 3]`). `a[0] = 2.5` truncated the double to the
int `2`. The symmetric stores were wrong the same way (`5` into a double
list printed `5.0`; `"y"` into a double list and `2.5` into a str list
did not compile at all), and container/bytes values printed their
addresses. The store now decides its kind from the stored VALUE: the
typed setters for a statically known int/double/str value, and
`mojo_list_set_word` -- which stamps the kind the word itself carries,
exactly as `mojo_list_append_word` does on the append path -- for every
other value (a container, bytes, a bool, or an opaque word whose kind
only the runtime can see). A mismatched store also records the list as
kind-carrying at compile time (`_note_list_store_kinds`), so a later
element READ (`a[0]`, iteration) takes the runtime-kinded accessor
instead of the list's uniform one -- the write side alone left
`print(a[0])` printing a stored double's bits. `list.insert` had the
same element-chosen flavour and takes the same decision
(`mojo_list_insert_word`).

The first two cases are the ones named in the bug doc; the rest pin the
same root cause from the other sides and guard the same-kind fast paths
that must not move. The answer is asserted on the ACTUAL output of a
compiled program, linked against `runtime/fire_runtime.c` directly (the
same single-TU path the bootstrap gcc step uses), against CPython's
stdout and exit status on the same text.

Known limit, deliberately not pinned here: a bare `True`/`False`/`None`
LITERAL stored into a slot. Those lower to the plain words `1`/`0`/`0`
before the store site sees them (`_lower_BoolLiteral` returns
`('int', '1')`), indistinguishable from the ints 1/0 there; list
LITERALS recover the kind from the node, a subscript store has no node
in hand at the shared suffix decision. A bool/None that arrives in a
typed local or a boxed word DOES keep its kind (cases below).

Run:  python3 test_regress_list_slot_store_kind.py [-v] [--keep]
"""
import argparse
import os
import platform
import subprocess
import sys
import tempfile

from exec_budget import COMPILE_TIMEOUT_S, BudgetExceeded, run_captured

HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME = os.path.join(HERE, 'runtime')


def _p(*lines: str) -> str:
    return "\n".join(lines) + "\n"


CASES = [
    # The two programs named in the bug doc.
    ("str-into-int-list", _p(
        "def main():",
        "    a = [1, 2, 3]",
        '    a[0] = "y"',
        "    print(a)",
        "main()")),
    ("double-into-int-list", _p(
        "def main():",
        "    a = [1, 2, 3]",
        "    a[0] = 2.5",
        "    print(a)",
        "main()")),
    # The same root cause from the other sides: the setter must follow
    # the VALUE, so an int into a double/str list is an int slot, a
    # double into a str list is a double slot, and so on.
    ("int-into-double-list", _p(
        "def main():",
        "    a = [1.5, 2.5]",
        "    a[0] = 5",
        "    print(a)",
        "main()")),
    ("int-into-str-list", _p(
        "def main():",
        '    a = ["x", "y"]',
        "    a[0] = 5",
        "    print(a)",
        "main()")),
    ("double-into-str-list", _p(
        "def main():",
        '    a = ["x", "y"]',
        "    a[0] = 2.5",
        "    print(a)",
        "main()")),
    ("str-into-double-list", _p(
        "def main():",
        "    a = [1.5, 2.5]",
        '    a[0] = "y"',
        "    print(a)",
        "main()")),
    # Container and bytes values are words: the slot must take the
    # container/bytes kind, not print the pointer as an int.
    ("list-into-int-list", _p(
        "def main():",
        "    a = [1, 2, 3]",
        "    a[0] = [4, 5]",
        "    print(a)",
        "main()")),
    ("bytes-into-int-list", _p(
        "def main():",
        "    a = [1, 2, 3]",
        '    a[0] = b"y"',
        "    print(a)",
        "main()")),
    # A value whose kind is known only from its word (a generator's
    # loop variable travels boxed): the runtime stamps the boxed kind.
    ("boxed-word-values", _p(
        "def g():",
        "    yield 2.5",
        '    yield "x"',
        "",
        "def main():",
        "    a = [1, 2, 3]",
        "    for v in g():",
        "        a[0] = v",
        "        print(a)",
        "main()")),
    # A bool in a typed local and a None in a word local keep their
    # kinds through the store.
    ("bool-var-into-int-list", _p(
        "def main():",
        "    s = True",
        "    a = [1, 2, 3]",
        "    a[0] = s",
        "    print(a)",
        "main()")),
    ("none-var-into-int-list", _p(
        "def main():",
        "    s = None",
        "    a = [1, 2, 3]",
        "    a[0] = s",
        "    print(a)",
        "main()")),
    # Same-kind stores keep working (the typed fast paths).
    ("int-into-int-list", _p(
        "def main():",
        "    a = [1, 2, 3]",
        "    a[0] = 9",
        "    print(a)",
        "main()")),
    ("str-into-str-list", _p(
        "def main():",
        '    a = ["x", "y"]',
        '    a[0] = "z"',
        "    print(a)",
        "main()")),
    ("double-into-double-list", _p(
        "def main():",
        "    a = [1.5, 2.5]",
        "    a[0] = 9.5",
        "    print(a)",
        "main()")),
    # Reading the slot back after a mismatched store still answers the
    # stored value (the word itself never changed, only its kind byte).
    # This is the read-side half of the fix: the mismatched store marks
    # the list kind-carrying, so the read takes the runtime-kinded
    # accessor instead of the uniform int one.
    ("readback-str-and-double", _p(
        "def main():",
        "    a = [1, 2, 3]",
        '    a[0] = "y"',
        "    print(a[0])",
        "    a[0] = 2.5",
        "    print(a[0])",
        "    print(a)",
        "main()")),
    ("readback-int-into-double-and-str", _p(
        "def main():",
        "    a = [1.5, 2.5]",
        "    a[0] = 5",
        "    print(a[0])",
        '    b = ["x", "y"]',
        "    b[0] = 5",
        "    print(b[0])",
        "main()")),
    ("iterate-after-mismatch-store", _p(
        "def main():",
        "    a = [1, 2, 3]",
        "    a[0] = 2.5",
        "    for v in a:",
        "        print(v)",
        "main()")),
    ("augassign-float-into-int-list", _p(
        "def main():",
        "    a = [1, 2, 3]",
        "    a[0] += 0.5",
        "    print(a)",
        "    print(a[0])",
        "main()")),
    # list.insert chose its flavour from the element type the same way
    # (truncating `2.5` to `2`, storing a string pointer as an int).
    ("insert-double-into-int-list", _p(
        "def main():",
        "    a = [1, 2, 3]",
        "    a.insert(0, 2.5)",
        "    print(a)",
        "    print(a[0])",
        "main()")),
    ("insert-str-into-int-list", _p(
        "def main():",
        "    a = [1, 2, 3]",
        "    a.insert(1, \"y\")",
        "    print(a)",
        "main()")),
    ("insert-int-into-double-list", _p(
        "def main():",
        "    a = [1.5, 2.5]",
        "    a.insert(0, 5)",
        "    print(a)",
        "main()")),
    # A same-kind struct-pointer store is NOT kind-mismatched: its read
    # must still cast back to the struct type (the 'word' setter for an
    # opaque pointer stamps 'i', the element's own byte).
    ("struct-list-samekind-store-readback", _p(
        "class R:",
        "    def __init__(self, w):",
        "        self.w = w",
        "",
        "def main():",
        "    rs = [R(1), R(2)]",
        "    rs[0] = R(9)",
        "    print(rs[0].w)",
        "    r = rs[0]",
        "    print(r.w)",
        "main()")),
]


def run_cpython(src: str, tmp: str):
    path = os.path.join(tmp, "ref.py")
    with open(path, "w") as f:
        f.write(src + "\n")
    p = run_captured([sys.executable, path])
    return p.stdout, p.returncode, p.stderr


def run_compiled(src: str, tmp: str, name: str):
    from build_config import find_gcc
    from gimple_codegen import compile_to_gimple

    c = compile_to_gimple(src)
    c_file = os.path.join(tmp, name + ".c")
    exe = os.path.join(tmp, name)
    with open(c_file, "w") as f:
        f.write(c)
    sources = [c_file, os.path.join(RUNTIME, "fire_runtime.c")]
    if "__mgco_" in c or "__mojo_coro_yield_i" in c:
        arch = ("fire_coro_ctx_aarch64.S"
                if platform.machine().lower() in ("arm64", "aarch64")
                else "fire_coro_ctx_generic.c")
        sources += [os.path.join(RUNTIME, x) for x in
                    ("fire_coro_gen.c", "fire_coro.c", "fire_async_sched.c",
                     arch)]
    r = subprocess.run([find_gcc(), "-fgimple", "-I" + RUNTIME, "-o", exe,
                        *sources], capture_output=True, text=True,
                       timeout=COMPILE_TIMEOUT_S)
    if r.returncode != 0:
        raise RuntimeError("generated C rejected by gcc -fgimple:\n"
                           + r.stderr[-3000:])
    p = run_captured([exe])
    return p.stdout, p.returncode, p.stderr


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-v", "--verbose", action="store_true",
                    help="print every case, not just failures")
    ap.add_argument("--keep", action="store_true",
                    help="keep the generated C and binaries")
    args = ap.parse_args()

    tmp = tempfile.mkdtemp(prefix="slotkind-", dir=HERE)
    passed = failed = 0
    try:
        for name, src in CASES:
            want_out, want_rc, want_err = run_cpython(src, tmp)
            if want_rc != 0 or want_err.strip():
                print(f"BROKEN {name}: the CPython reference itself failed")
                print(want_err[-800:])
                failed += 1
                continue
            try:
                got_out, got_rc, _got_err = run_compiled(src, tmp, name)
            except (subprocess.TimeoutExpired, BudgetExceeded):
                # TimeoutExpired is the compile's wall budget; BudgetExceeded is
                # the run's CPU bound (exec_budget.run_captured).
                print(f"FAIL {name}: compiled program did not finish")
                failed += 1
                continue
            except RuntimeError as e:
                print(f"FAIL {name}: {e}")
                failed += 1
                continue
            if got_rc != want_rc or got_out != want_out:
                failed += 1
                print(f"FAIL {name}: compiled exit {got_rc}, cpython "
                      f"exit {want_rc}")
                print(f"      cpython {want_out!r}")
                print(f"      compiled {got_out!r}")
            else:
                passed += 1
                if args.verbose:
                    print(f"ok   {name}: {got_out.strip()}")
    finally:
        if not args.keep:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
    print(f"{passed} passed, {failed} failed"
          + ("" if passed + failed == len(CASES) else
             f" ({len(CASES)} cases)"))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
