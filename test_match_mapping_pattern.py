"""Pins for PEP 634 mapping patterns (`case {"k": sub}:`) on the compiled
path, the interpreter, and CPython -- the Lib/pdb.py `_PdbServer` protocol
dispatch shape that gated `pdb.py` standalone compilation
(CODEGEN_python_stdlib_closure_compilation, resume item 2).

Before this fix the parser read the pattern as a dict display and both
paths refused it: the compiled path raised the formal model's
"mapping pattern" refusal, and the interpreter equality-eval'd the
display (reading capture names as undeclared variables).

Each program runs through `python3 fire.py run` (interpreter), through
the real compiled GIMPLE pipeline (`compile_mojo_to_gimple_exe`), and
its expected output is what CPython prints for the same source. Two
refusal pins check the honest boundaries: a name captured twice, and an
unsupported sequence sub-pattern inside a mapping value.

Run directly: `python3 test_match_mapping_pattern.py`.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from exec_budget import run_captured  # noqa: E402
from formal.diagnostics import CodegenError  # noqa: E402
from test_gimple_runner import compile_mojo_to_gimple_exe  # noqa: E402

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


def _cpython(src: str, filename: str) -> str:
    wd = tempfile.mkdtemp(prefix='mojo_map_cpy_')
    p = os.path.join(wd, filename)
    with open(p, 'w') as f:
        f.write(src)
    r = run_captured(['python3', p])
    if r.returncode != 0:
        raise RuntimeError(f"CPython itself failed: {r.stderr}")
    return r.stdout


def _interp(src: str, filename: str) -> str:
    wd = tempfile.mkdtemp(prefix='mojo_map_interp_')
    p = os.path.join(wd, filename)
    with open(p, 'w') as f:
        f.write(src)
    r = run_captured([sys.executable, os.path.join(HERE, 'fire.py'), 'run', p])
    if r.returncode != 0:
        raise RuntimeError(f"fire.py run exited {r.returncode}: {r.stderr}")
    return r.stdout


def _compiled(src: str) -> str:
    exe = compile_mojo_to_gimple_exe(src)
    r = run_captured([exe])
    if r.returncode != 0:
        raise RuntimeError(f"compiled program exited {r.returncode}: {r.stderr}")
    return r.stdout


def check_program(name, src, filename):
    want = _cpython(src, filename)
    try:
        got_i = _interp(src, filename)
        check(f"{name} (interpreter == CPython)", got_i == want,
              f"want {want!r} got {got_i!r}")
    except Exception as e:
        check(f"{name} (interpreter == CPython)", False, str(e)[:600])
    try:
        got_c = _compiled(src)
        check(f"{name} (compiled == CPython)", got_c == want,
              f"want {want!r} got {got_c!r}")
    except Exception as e:
        check(f"{name} (compiled == CPython)", False, str(e)[:600])


# The pdb protocol shapes: class-pattern captures, a literal value, a
# nested mapping, a guarded list capture, extra keys, a type mismatch,
# and a non-dict subject falling through to the wildcard.
SRC_PROTOCOL = """\
def handle(msg):
    match msg:
        case {"message": str(m), "type": str(t)}:
            print("msg", m, t)
        case {"signal": "EOF"}:
            print("eof")
        case {"complete": {"text": str(text), "line": str(line)}}:
            print("complete", text, line)
        case {"items": list(items)} if all(isinstance(c, str) for c in items):
            print("items", items)
        case _:
            print("other")

handle({"message": "hi", "type": "error", "extra": 1})
handle({"signal": "EOF"})
handle({"complete": {"text": "ab", "line": "x = ab"}})
handle({"items": ["a", "b"]})
handle({"items": [1, 2]})
handle([1, 2])
handle({"message": 5, "type": "error"})
handle("not a dict")
print("done")
"""

# Bare captures bind; a failed second key binds nothing (the pre-bound
# `y` keeps its value); `_` still requires the key to be present.
SRC_CAPTURES = """\
def handle(msg):
    y = 99
    match msg:
        case {"a": y, "b": 3}:
            print("inner", y)
        case {"a": _, "b": str(b)}:
            print("wild-b", b, y)
        case _:
            print("other", y)

handle({"a": 1, "b": 2})
handle({"a": 1})
handle({"b": "x"})
"""

# A guard failure keeps the pattern's bindings (CPython semantics,
# measured): the wildcard arm reads the capture the guarded case bound.
SRC_GUARD = """\
def handle(msg):
    match msg:
        case {"items": list(items)} if False:
            print("guarded", items)
        case _:
            print("wild", items)

handle({"items": [7, 8]})
"""

# The empty mapping pattern matches any dict and no non-dict.
SRC_EMPTY = """\
def handle(msg):
    match msg:
        case {}:
            print("dict")
        case _:
            print("other")

handle({"k": 1})
handle([1])
handle(5)
"""

# A class test with no capture (`str()`), and an int key.
SRC_TYPE_ONLY = """\
def handle(msg):
    match msg:
        case {"reply": str()}:
            print("reply")
        case {1: v}:
            print("one", v)
        case _:
            print("other")

handle({"reply": "hello"})
handle({"reply": 3})
handle({1: "x"})
"""

DUP_SRC = """\
def handle(msg):
    match msg:
        case {"a": str(n), "b": str(n)}:
            print(n)
        case _:
            print("other")

handle({"a": "x", "b": "y"})
"""

SEQUENCE_SRC = """\
def handle(msg):
    match msg:
        case {"k": [a, b]}:
            print(a, b)
        case _:
            print("other")

handle({"k": [1, 2]})
"""


def main() -> int:
    check_program("pdb protocol dispatch", SRC_PROTOCOL, 'map_protocol.py')
    check_program("bare captures + failed-key atomicity", SRC_CAPTURES,
                  'map_captures.py')
    check_program("guard failure keeps bindings", SRC_GUARD, 'map_guard.py')
    check_program("empty mapping pattern", SRC_EMPTY, 'map_empty.py')
    check_program("type-only test and int key", SRC_TYPE_ONLY,
                  'map_type_only.py')

    try:
        _compiled(DUP_SRC)
        dup = False
        dup_detail = "compiled `case {\"a\": str(n), \"b\": str(n)}:`"
    except CodegenError as e:
        dup = "multiple assignments to name 'n' in pattern" in str(e)
        dup_detail = f"message was {e!s}"
    except Exception as e:
        dup = False
        dup_detail = f"wrong exception {type(e).__name__}: {e}"
    check("one name captured twice in a mapping pattern is refused",
          dup, dup_detail)

    try:
        _compiled(SEQUENCE_SRC)
        seq = False
        seq_detail = "compiled a sequence sub-pattern inside a mapping value"
    except CodegenError as e:
        seq = "MAPPING PATTERN" in str(e)
        seq_detail = f"message was {e!s}"
    except Exception as e:
        seq = False
        seq_detail = f"wrong exception {type(e).__name__}: {e}"
    check("sequence sub-pattern inside a mapping value is refused by name",
          seq, seq_detail)

    print(f"\n{_PASS} passed, {_FAIL} failed")
    return 0 if _FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
