"""Regression for bug COMPILE_FAIL_Tools_cases_generator_analyzer: positional
class capture patterns (`case C(x, _):`) bind each capture to
`subject.<C.__match_args__[i]>`, on BOTH paths, with CPython 3.14 semantics.

Before the fix the compiled path lowered `case Op(n):` as the isinstance test
alone and never bound `n`, so `return n` printed 0 with exit 0 (a silent
miscompile); the interpreter raised NameError on the `_` sub-pattern.

Each program runs through `python3 fire.py run` (interpreter) and through the
real compiled path (`driver.compile_program`, link mode). Expected output is
what CPython 3.14 prints for the same source. A class with no literal
`__match_args__` must be refused at compile time with CPython's message.

Run budgets: `fire.py run` (the interpreter) is CPU-bounded by
`RUN_INTERP_CPU_S`, measured at HEAD on 2026-12-11 at 0.16 s of CPU warm
(1.1 s on a cold .pyc), so 20 s is about 100x that. Compiled binaries and
CPython runs keep the default `RUN_CPU_BUDGET_S` (measured 0.004-0.02 s).
Compile budgets stay wall-clock.
"""
import os
import sys
import tempfile

import driver
from exec_budget import run_captured
from formal.diagnostics import CodegenError

RUN_INTERP_CPU_S = 20

HERE = os.path.dirname(os.path.abspath(__file__))

_PASS = 0
_FAIL = 0


def check(name, cond, detail=""):
    global _PASS, _FAIL
    if cond:
        print(f"PASS  {name}")
        _PASS += 1
    else:
        print(f"FAIL  {name}  {detail}")
        _FAIL += 1


SRC = """\
class Op:
    __match_args__ = ('n', 'm')
    def __init__(self, n: int, m: int):
        self.n = n
        self.m = m

def first(x: Op) -> int:
    match x:
        case Op(n, _):
            return n
        case _:
            return -1

def both(x: Op) -> int:
    match x:
        case Op(n, m):
            return n * 10 + m
        case _:
            return -1

def typed(x: Op) -> int:
    match x:
        case Op():
            return 1
        case _:
            return 0

print("Interpreter:", first(Op(3, 4)), typed(Op(1, 2)), both(Op(3, 4)))
print("not Op:", first(3), typed(3), both(3))
"""

# What CPython 3.14 prints for SRC (checked against real python3).
EXPECTED = "Interpreter: 3 1 34\nnot Op: -1 0 -1\n"

REFUSED_SRC = """\
class Plain:
    def __init__(self, n: int):
        self.n = n

def f(x: Plain) -> int:
    match x:
        case Plain(n):
            return n
        case _:
            return -1

print(f(Plain(2)))
"""


DUP_SRC = """\
class Op:
    __match_args__ = ('n', 'm')
    def __init__(self, n: int, m: int):
        self.n = n
        self.m = m

def f(x: Op) -> int:
    match x:
        case Op(n, n):
            return n
        case _:
            return -1

print(f(Op(3, 4)))
"""


# A positional capture rebound to a wider/different kind must not
# truncate into the attribute-typed slot (the class-pattern arm of
# CODEGEN_match_capture_rebind_truncates): a bool field captured and
# rebound to a str (read before the rebind too), an int field rebound
# to a bigint.
REBIND_SRC = """\
class Op:
    __match_args__ = ('n',)
    def __init__(self, n: bool):
        self.n = n

def bool_then_str(x: Op):
    match x:
        case Op(n):
            print("cap", n)
            n = "hi"
            print("str", n)
        case _:
            print("rest")

class Num:
    __match_args__ = ('n',)
    def __init__(self, n: int):
        self.n = n

def int_then_big(x: Num):
    match x:
        case Num(n):
            n = 3000000000
            print("big", n)
        case _:
            print("rest")

bool_then_str(Op(True))
int_then_big(Num(3))
"""

REBIND_EXPECTED = "cap True\nstr hi\nbig 3000000000\n"


def _interp(src: str, filename: str) -> str:
    wd = tempfile.mkdtemp(prefix='mojo_match_class_interp_')
    src_path = os.path.join(wd, filename)
    with open(src_path, 'w') as f:
        f.write(src)
    r = run_captured([sys.executable, os.path.join(HERE, 'fire.py'), 'run', src_path],
                     cpu_s=RUN_INTERP_CPU_S)
    if r.returncode != 0:
        raise RuntimeError(f"fire.py run exited {r.returncode}, stderr={r.stderr}")
    return r.stdout


def _compiled(src: str, filename: str) -> str:
    wd = tempfile.mkdtemp(prefix='mojo_match_class_compiled_')
    src_path = os.path.join(wd, filename)
    with open(src_path, 'w') as f:
        f.write(src)
    exe = os.path.join(wd, 'prog.exe')
    rc = driver.compile_program(src_path, src, output=exe, run=False)
    if rc is None:
        raise RuntimeError("driver.compile_program failed to build (returned None)")
    r = run_captured([exe])
    if r.returncode != 0:
        raise RuntimeError(f"program exited {r.returncode}, stderr={r.stderr}")
    return r.stdout


def main() -> int:
    interp = _interp(SRC, 'match_class_positional.py')
    check("interpreter prints CPython output", interp == EXPECTED,
          f"got {interp!r}")

    compiled = _compiled(SRC, 'match_class_positional.py')
    check("compiled path prints CPython output", compiled == EXPECTED,
          f"got {compiled!r}")

    try:
        _compiled(REFUSED_SRC, 'match_class_refused.py')
        refused = False
        detail = "compiled a case C(x) against a class with no __match_args__"
    except CodegenError as e:
        refused = "accepts 0 positional sub-patterns (1 given)" in str(e)
        detail = f"message was {e!s}"
    check("class without __match_args__ is refused with CPython's message",
          refused, detail)

    try:
        _compiled(DUP_SRC, 'match_class_dup.py')
        dup_refused = False
        dup_detail = "compiled `case Op(n, n):`, which CPython rejects"
    except CodegenError as e:
        dup_refused = "multiple assignments to name 'n'" in str(e)
        dup_detail = f"message was {e!s}"
    check("one name captured twice in a class pattern is refused",
          dup_refused, dup_detail)

    interp_rebind = _interp(REBIND_SRC, 'match_class_rebind.py')
    check("interpreter: capture rebind to wider/different kind",
          interp_rebind == REBIND_EXPECTED, f"got {interp_rebind!r}")

    compiled_rebind = _compiled(REBIND_SRC, 'match_class_rebind.py')
    check("compiled: capture rebind to wider/different kind",
          compiled_rebind == REBIND_EXPECTED, f"got {compiled_rebind!r}")

    print(f"\n{_PASS} passed, {_FAIL} failed")
    return 0 if _FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
