#!/usr/bin/env python3
"""Runtime-diff harness: run the same Mojo program through BOTH the
interpreter (`python3 fire.py run X.mojo`) and the JIT-compiled path
(`python3 fire.py --jit X.mojo`), then diff their stdout + exit code.

This is the concrete measure of "runtime parity" between the two execution
engines (myinterpreter.py's evaluator vs the gimple_codegen-compiled native
binaries). The interpreter is the ultimate correctness backstop (fire.py falls
back to interpreting on compile failure), so a program that silently compiles
to *different* behavior is the divergence this harness exists to catch.

Statuses:
  PASS              stdout and exit code are identical in both modes
  FAIL              stdout or exit code differ (first differing stdout line
                    is reported; exit-code differences include the JIT's
                    "JIT execution failed with code N" note when present)
  JIT-COMPILE-FAILED the program cannot be JIT-compiled at all (gcc / codegen
                    error, seen via fire.py's "JIT compilation failed" /
                    "JIT error" stderr markers). This is reported distinctly
                    rather than as a plain stdout diff because the compiled
                    path falls back to the interpreter on failure — a naive
                    stdout comparison would otherwise show a false "match"
                    against the interpreter's own output.
  TIMEOUT           a mode exceeded the per-run timeout
  ERROR             a harness-level failure (e.g. subprocess couldn't start)

Usage:
    python3 test_runtime_diff.py [file.mojo ...]
    python3 test_runtime_diff.py --case NAME [NAME ...]

With no file arguments, runs the built-in corpus of small programs.
`--case NAME` runs named entries of that corpus, which is how a
CPython-comparable case gets CPython: `run_file` deliberately has no third
opinion, because a file on disk is not necessarily valid Python, while a
built-in case always is. The whole corpus JIT-compiles every program, so
`--case` is also the cheap way to run ONE of them.
"""
import os
import sys
import subprocess
import tempfile
import textwrap

HERE = os.path.dirname(os.path.abspath(__file__))
MOJO = os.path.join(HERE, 'fire.py')
TIMEOUT = 120  # seconds per (program, mode) run

# fire.py's jit_compile_and_execute prints one of these to stderr when the
# program fails in the COMPILE stage (codegen / gcc / link). The compiled
# binary never ran, so parity is unevaluable.
JIT_COMPILE_FAIL_MARKERS = (
    "JIT compilation failed",
    "JIT runtime compilation failed",
    "JIT linking failed",
    "JIT error:",
)
# Distinct marker for the binary compiling fine but exiting nonzero at runtime
# (includes real crashes like segfaults — "JIT execution failed with code -11").
JIT_RUN_FAIL_MARKER = "JIT execution failed with code"


def run_one(mode: str, fpath: str) -> tuple:
    """Run fpath through one execution engine.

    mode is 'interp' (`python3 fire.py run X.mojo`), 'jit'
    (`python3 fire.py --jit X.mojo`), or 'cpy' (`python3 X.mojo` — CPython
    itself, for a program it can run). Returns (status, stdout, exit_code,
    stderr). status is 'ok', 'timeout', or 'error'.
    """
    if mode == 'cpy':
        # CPython defines `main` and stops; Mojo RUNS it. So the CPython run
        # gets a driver line appended, which is the whole difference between
        # "CPython printed nothing" and "CPython printed the wrong thing".
        cpy = fpath + '.py'
        with open(fpath) as f:
            _src = f.read()
        with open(cpy, 'w') as f:
            f.write(_src + "\nmain()\n")
        cmd = [sys.executable, cpy]
    else:
        cmd = [sys.executable, MOJO, 'run' if mode == 'interp' else '--jit',
               fpath]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           errors='replace', timeout=TIMEOUT, cwd=HERE)
    except subprocess.TimeoutExpired:
        return ('timeout', None, 'TIMEOUT', f"timed out after {TIMEOUT}s")
    except Exception as e:
        return ('error', None, 'ERROR', str(e))
    return ('ok', r.stdout, r.returncode, r.stderr)


def _first_stdout_diff(stdout_a: str, stdout_b: str) -> str:
    """Describe the first line where two stdout streams differ."""
    if stdout_a == stdout_b:
        return 'stdout identical'
    lines_a = stdout_a.splitlines(keepends=True)
    lines_b = stdout_b.splitlines(keepends=True)
    for i, (la, lb) in enumerate(zip(lines_a, lines_b)):
        if la != lb:
            return (f"stdout line {i + 1}: "
                    f"interp={la!r}  jit={lb!r}")
    i = min(len(lines_a), len(lines_b))
    if i < len(lines_a):
        which = "interp"
        extra = lines_a[i]
    elif i < len(lines_b):
        which = "jit"
        extra = lines_b[i]
    else:
        return (f"stdout length differs ({len(lines_a)} vs {len(lines_b)} lines) "
                f"but all lines match")
    return (f"stdout length differs ({len(lines_a)} vs {len(lines_b)} lines); "
            f"first {which}-only line at {i + 1}: {extra!r}")


def diff_program(fpath: str, cpython: bool = False) -> tuple:
    """Run fpath through both engines and compare stdout + exit code.

    `cpython=True` adds a third run — CPython itself — and requires the
    compiled path to agree with it as well, which is the only check here that
    can see a bug the two engines share (see `CPYTHON_COMPARABLE`).

    Returns (status, detail). See the module docstring for status meanings.
    """
    i_status, i_out, i_code, i_err = run_one('interp', fpath)
    j_status, j_out, j_code, j_err = run_one('jit', fpath)

    if i_status == 'timeout' or j_status == 'timeout':
        who = ('interp' if i_status == 'timeout' else 'jit')
        return 'TIMEOUT', f"{who} run timed out after {TIMEOUT}s"
    if i_status == 'error' or j_status == 'error':
        who = ('interp' if i_status == 'error' else 'jit')
        what = i_err if i_status == 'error' else j_err
        return 'ERROR', f"{who} run failed: {what}"

    # The program never compiled to a runnable binary on the JIT path: the
    # compiled path fell back (would have) to the interpreter, which would
    # mask any divergence — report it as its own status, not a stdout diff.
    if j_code != 0 and any(m in j_err for m in JIT_COMPILE_FAIL_MARKERS):
        reason = j_err.strip().splitlines()
        reason = next((ln for ln in reason if ln.strip()), reason[0])
        return 'JIT-COMPILE-FAILED', f"{reason[:300]}"

    if i_code == j_code and i_out == j_out:
        if not cpython:
            return 'PASS', 'stdout + exit identical'
        # The two engines agreeing is not evidence that EITHER is right — a
        # bug they share is invisible here, which is why test_interp_oracle.py
        # exists. For a program CPython can also run, the third opinion is
        # available and this is where it is asked for: the compiled path has
        # to agree with CPython too, not merely with the interpreter.
        c_status, c_out, c_code, c_err = run_one('cpy', fpath)
        if c_status != 'ok':
            return 'ERROR', f"cpython run failed: {c_err}"
        if j_out != c_out or j_code != c_code:
            detail = _first_stdout_diff(c_out or '', j_out or '')
            if j_code != c_code:
                detail = (f"exit codes differ: cpython={c_code} jit={j_code}"
                          if j_out == c_out
                          else f"{detail}; exit codes differ: "
                               f"cpython={c_code} jit={j_code}")
            return 'FAIL', f"compiled path disagrees with CPython: {detail}"
        return 'PASS', 'stdout + exit identical, and CPython agrees'

    detail = _first_stdout_diff(i_out or '', j_out or '')
    if i_code != j_code:
        extra = ""
        if JIT_RUN_FAIL_MARKER in j_err:
            note = next((ln.strip() for ln in j_err.splitlines()
                         if JIT_RUN_FAIL_MARKER in ln), "")
            extra = f"; {note}"
        exit_detail = f"exit codes differ: interp={i_code} jit={j_code}{extra}"
        detail = f"{exit_detail}" if i_out == j_out else f"{detail}; {exit_detail}"
    return 'FAIL', detail


# ── Built-in corpus ────────────────────────────────────────────────────────
# Derived from test_ab_native.BUILTIN_TESTS (same program names/shapes) but
# adapted to emit stdout: each program prints its result instead of (or in
# addition to) returning it, so the runtime-diff comparison has non-empty
# stdout in both engines.

BUILTIN_PROGRAMS = {
    "minimal_main": textwrap.dedent("""\
        def main():
            print(42)
    """),
    # `def main(n):` is this repository's own entry-point convention and it is
    # the shape the compiled path's C wrapper exists for: `emit_funcs.py`
    # renames `main` to `_gimple_main` and calls it as `_gimple_main(0, 0,
    # ...)`, one boxed zero per declared parameter, because a bare `main()`
    # cannot satisfy a signature that declares one. `fire.py run` had no such
    # wrapper — it invoked `main()` with nothing at all — and `n` came out as
    # `None`, which was invisible while `_invoke` bound an unsupplied
    # parameter to `None` and became an arity error (not a silent 0) the
    # moment that was fixed. It is not in CPYTHON_COMPARABLE: CPython has no
    # auto-invoked entry point, so there is no third opinion to ask.
    #
    # The program READS `n`, so a `None` cannot hide behind an unused
    # parameter, and it calls a function with a DECLARED DEFAULT as well: the
    # wrapper passes 0 for every parameter of `main` unconditionally because
    # it cannot spell a default expression in a C call site, while a call
    # inside a body gets its default on both paths. Those are two different
    # rules and one case that reads both.
    "main_takes_a_parameter": textwrap.dedent("""\
        def with_default(a: Int = 3) -> Int:
            return a

        def main(n):
            print(n)
            print(with_default())
    """),
    "arithmetic": textwrap.dedent("""\
        def main():
            var x: Int = 10
            var y: Int = 32
            print(x + y)
    """),
    "if_else": textwrap.dedent("""\
        def main():
            var x: Int = 5
            if x > 0:
                print(42)
            else:
                print(0)
    """),
    "while_loop": textwrap.dedent("""\
        def main():
            var i: Int = 0
            var total: Int = 0
            while i < 10:
                total = total + i
                i = i + 1
            print(total)
    """),
    "function_def": textwrap.dedent("""\
        def add(a: Int, b: Int) -> Int:
            return a + b

        def main():
            print(add(20, 22))
    """),
    "list_ops": textwrap.dedent("""\
        def main():
            var items = [1, 2, 3, 4, 5]
            var total = 0
            for i in range(len(items)):
                total = total + items[i]
            print(total)
    """),
    "string_ops": textwrap.dedent("""\
        def main():
            var s: String = "hello world"
            print(len(s))
    """),
    "fstring": textwrap.dedent("""\
        def main():
            var x: Int = 42
            var s = f"value={x}"
            print(s)
    """),
    # `!a` is CPython's ascii(): repr() with every NON-ASCII code point
    # escaped, and it is a conversion, so it applies to the value itself
    # rather than to str(value). The compiled path parsed the conversion but
    # had only the `!r` arm, so `!a` fell through to the str() arm and printed
    # the plain value; the interpreter did the same by treating `!a` as repr,
    # whose display spelling leaves non-ASCII raw. `!s` and the bare spelling
    # are the control: both ARE str(), so they stay unquoted/unescaped.
    # The λ/😀 row pins code-point escaping (`\u03bb`/`\U0001f600`) rather
    # than a byte-wise `\xce\xbb`, and the list row pins that the escape pass
    # also reaches the repr walker's nested strings.
    "fstring_ascii_conversion": textwrap.dedent("""\
        def main():
            s = "héllo"
            print(f"({s!a})")
            print(f"({s!s})")
            print(f"({s})")
            print(f"({('λ😀')!a})")
            print(f"({['é']!a})")
            print(f"({42!a})")
            print(f"({True!a})")
            print(f"({1.5!a})")
    """),
    # An ordinary string whose own TEXT begins with an f/t prefix and a quote.
    # Both engines printed the STRIPPED body (`n`, `x`) and exited 0, so the
    # diff between them was clean — which is why this program is also in
    # CPYTHON_COMPARABLE: engine-vs-engine is the comparison that cannot see a
    # bug the two share, and CPython prints `f"n"` and `t'x'`. The escaped row
    # is the control: with the inner and the outer quote the same kind, `\"`
    # survives into the value, so it starts `f\` and the prefix sniff every
    # engine used to do was accidentally right about it.
    "string_body_that_starts_with_a_prefix": textwrap.dedent("""\
        def main():
            a = 'f"n"'
            b = "t'x'"
            c = "f\\"n\\""
            print(a)
            print(b)
            print(c)
    """),
    # `bytes` is an int SEQUENCE, and the interpreter boxed a `b'...'` literal
    # as a `MojoString`, so `for x in b"ab"` yielded the CHARACTERS `'a'`/`'b'`
    # where CPython (and the compiled path) yield `97`/`98`. An engine-vs-engine
    # diff could not see it — the compiled half is right and the interpreter
    # wrong, so the two disagreed only once this was fixed, which is why the
    # third opinion is required. `list(b"cd")` was deliberately out of this
    # case for a while: the COMPILED path read the `MojoBytes` struct as a
    # list of its own slots — five ascending pointer-sized words, exit 0 —
    # where CPython says `2 / [99, 100]`. That codegen gap is closed by the
    # `MojoBytes *` arm of `_materialize_as_list`, so the line below pins it
    # here: it answers the struct's fields before the fix and the bytes'
    # ints after.
    "bytes_iterates_as_ints": textwrap.dedent("""\
        def main():
            for x in b"ab":
                print(x)
            print(b"ab"[0])
            print(b"ab" == b"ab")
            print(list(b"cd"))
        print(set(b"ab"))
        print([x for x in b"ab"])
        print({x for x in b"ab"})
    """),
    # A `List`/`Dict`/`Set` field or local with no initializer is an empty
    # container of the declared kind — the compiled path's answer and real
    # Mojo's — not None: the interpreter used to leave it None, so
    # `q.xs.append(1)` raised `'NoneType' object has no attribute 'append'`
    # where the language and the compiled path accept it. The `String` field
    # prints None on BOTH engines (a shared, deliberately separate gap),
    # which is what makes the container rows here the whole test. The
    # MUTATION of a defaulted container field was deliberately kept out of
    # this case: the compiled path once printed the right default and then
    # SIGSEGVd on `q.xs.append(1)` (a no-initializer container field stayed
    # NULL — not a valid owned container — so the first mutation crashed).
    # That codegen half is fixed, and the mutating shape is pinned by its
    # own case right below, `defaulted_container_field_mutates`.
    "container_field_default_is_empty": textwrap.dedent("""\
        struct Box:
            var s: String
            var xs: List[Int]
            var d: Dict[String, Int]
            var st: Set[Int]

        def main():
            var q = Box()
            print(q.s)
            print(q.xs)
            print(q.d)
            print(q.st)
            var ys: List[Int]
            print(ys)
    """),
    # The mutation half of the case above. A `List`/`Dict`/`Set` field with
    # no initializer is an empty container of the declared kind, and the
    # compiled path used to hold a NULL where the container should be:
    # `print(q.xs)` answered `[]` (a NULL field reprs as an empty container)
    # and the FIRST mutation — `q.xs.append(1)`, `q.d["a"] = 2`,
    # `q.st.add(3)` — SIGSEGVd, because the field was not retained for
    # mutation the way an explicit `= []` field's value is. The fix seeds
    # every instance from a per-class empty container in the struct's
    # allocator, exactly like the explicit empty-literal initializer, so the
    # three mutations below land on a live container on the compiled path
    # and both engines print the same mutated contents.
    "defaulted_container_field_mutates": textwrap.dedent("""\
        struct Box:
            var xs: List[Int]
            var d: Dict[String, Int]
            var st: Set[Int]

        def main():
            var q = Box()
            q.xs.append(1)
            q.d["a"] = 2
            q.st.add(3)
            print(q.xs)
            print(q.d)
            print(q.st)
    """),
    # A method call is the only `return` EXPRESSION KIND whose type the
    # enclosing function's inference had no case for: `_quick_type`'s
    # method-call branch is gated on the RECEIVER's type naming a registered
    # struct, and during return inference the receiver local (`p` here) is not
    # in `var_types` yet. So `g` below was declared `int64_t` and its correct
    # `char *` came back as a pointer DECIMAL (measured: 4380508000), and the
    # compiled path disagreed with the interpreter and with CPython about the
    # program while `k` — the same local, read as a FIELD — was already right.
    # That contrast is the test: the receiver is the same `P *` in both, so
    # only `k` passing would be evidence the inference never had the receiver
    # type at all.
    #
    # `repr(p)` is deliberately NOT in this program: the interpreter has its
    # own documented gap there (it prints `<P instance>` instead of `R<a>`,
    # bugs/CODEGEN_user_defined_dunder_repr_not_consulted_by_str_and_container_
    # spellings.md), and this harness diffs the two engines, so putting it
    # here would make this case red for a bug that is not the one under test.
    "method_call_result": textwrap.dedent("""\
        class P:
            def __init__(self, x):
                self.x = x
            def __repr__(self):
                return "R<" + self.x + ">"

        def g():
            p = P("a")
            return p.__repr__()

        def k():
            p = P("a")
            return p.x

        def main():
            print(g())
            print(k())
    """),
    # The natural missing-key guard, and it was INVERTED on the compiled
    # path: `d.get(k)` lowers to `mojo_dict_get_str`, which returns NULL for an
    # absent key, and `None` — a singleton, with no NULL to compare against —
    # was routed through `mojo_char_to_str((char)0)`, i.e. compared against
    # the one-character string NUL. So the branch that tells "absent" from
    # "present" answered the wrong way (CPython True, compiled False), exit 0,
    # no diagnostic. `print(d.get("MISSING"))` printed whatever printf does
    # with a NULL `%s` ("(null)") rather than `None`, which is the same
    # misreading in a second place.
    "dict_get_none_guard": textwrap.dedent("""\
        def main():
            a = {"A": "1"}
            print(a.get("MISSING"))
            print(a.get("MISSING") == None)
            print(a.get("A") == None)
            print(a.get("MISSING") is None)
    """),
    "struct_def": textwrap.dedent("""\
        struct Point:
            var x: Int
            var y: Int

        def main():
            var p = Point(3, 4)
            print(p.x + p.y)
    """),
    # A struct field with no initializer is the declared type's ZERO in Mojo,
    # not `None`. The interpreter stored `None` for the read of an unassigned
    # field, so `print(p.x)` printed `None` where both the compiled path and
    # `doc/ABI.md`'s formal backend print `0`.
    "struct_field_with_no_initializer_is_zero": textwrap.dedent("""\
        struct Pair:
            var x: Int
            var y: Int

        def main():
            var p = Pair()
            print(p.x)
            print(p.y)
            p.y = 5
            print(p.y)
    """),
    "class_methods": textwrap.dedent("""\
        class Counter:
            var count: Int

            fn __init__(inout self):
                self.count = 0

            fn inc(inout self):
                self.count += 1

            fn get(self) -> Int:
                return self.count

        def main():
            var c = Counter()
            c.inc()
            c.inc()
            c.inc()
            print(c.get())
    """),
    "match_stmt": textwrap.dedent("""\
        def main():
            var x: Int = 2
            match x:
                case 1:
                    print(10)
                case 2:
                    print(20)
                case _:
                    print(0)
    """),
    # A bare capture in front of a wildcard over a CONSTANT subject: the
    # comptime match fast path (`_match_stmt_const_arm`) used to skip the
    # capture it could not bind and emit the wildcard arm, so the JIT
    # printed `rest` where the interpreter binds the capture (and an
    # undecidable guard on a proven pattern fell into the same wildcard
    # fallback). Not in CPYTHON_COMPARABLE: CPython rejects a capture
    # followed by more patterns as unreachable, while this compiler
    # deliberately keeps captures reachable for unbound names.
    "match_comptime_subject_capture": textwrap.dedent("""\
        def main():
            n = 7
            match n:
                case v:
                    print("cap", v)
                case _:
                    print("rest")
            match 7:
                case v:
                    print("litcap", v)
                case _:
                    print("rest")
            n2 = 5
            match n2:
                case 1, other:
                    print("low", other)
                case _:
                    print("rest")
            match 7:
                case 7 if n > 0:
                    print("seven-pos")
                case _:
                    print("rest")
    """),
    "try_except": textwrap.dedent("""\
        def main():
            var x: Int = 0
            try:
                x = 5
            except:
                x = 0
            print(x)
    """),
    "recursive": textwrap.dedent("""\
        def fib(n: Int) -> Int:
            if n <= 1:
                return n
            return fib(n - 1) + fib(n - 2)

        def main():
            print(fib(10))
    """),
    "closure": textwrap.dedent("""\
        def make_adder(n: Int):
            def add(x: Int) -> Int:
                return x + n
            return add

        def main():
            var add5 = make_adder(5)
            print(add5(37))
    """),
    "string_methods": textwrap.dedent("""\
        def main():
            var s: String = "Hello World"
            print(s.lower())
            print(s.upper())
            print(s.replace("World", "Mojo"))
    """),
    "nested_loops": textwrap.dedent("""\
        def main():
            var total: Int = 0
            for i in range(3):
                for j in range(3):
                    total = total + i * j
            print(total)
    """),
    # A 1-TUPLE for-target and a PARENTHESISED SINGLE NAME are different
    # targets. The parser spelled both `"(a)"`, so "is there a comma?" — the
    # question every consumer asked — could not tell them apart, and BOTH
    # engines bound the whole item: `for (a,) in [(1,), (2,)]` printed `1` / `2`
    # where CPython prints `(1,)` / `(2,)`, exit 0, no diagnostic
    # (CODEGEN_for_loop_target_one_tuple_vs_paren_single_name).
    # CPython-comparable because the two engines were wrong in the SAME
    # direction here, which is exactly the case a plain engine-vs-engine diff
    # cannot see.
    #
    # Every spelling of each target is in the one program, and each line is a
    # different question: the parenthesised 1-tuple, the bare 1-tuple, the
    # parenthesised single name, the bare name, the 2-tuple, and the nested
    # 1-tuple — the last two are the regression guard for the fix's own two
    # failure modes (dropping a trailing comma, and reading a group's text as
    # a single name).
    "for_target_one_tuple_vs_paren_name": textwrap.dedent("""\
        def main():
            # 1-tuple: unpack each item's single element.
            for (a,) in [(1,), (2,)]:
                print(a)
            for b, in [(3,), (4,)]:
                print(b)
            # Parenthesised single NAME: bind the whole item.
            for (c) in [(5,), (6,)]:
                print(c)
            for d in [(7,), (8,)]:
                print(d)
            # 2-tuple, both spellings, and the nested 1-tuple.
            for (e, f) in [(9, 10)]:
                print(e, f)
            for g, h in [(11, 12)]:
                print(g, h)
            for (i, (j,)) in [(13, (14,))]:
                print(i, j)
            # A comprehension's target has its own parser path
            # (`_parse_generator_target`) and produced `'a'` for `a,` — the
            # comma dropped outright, which is not even the same wrong answer.
            print([k for (k,) in [(15,), (16,)]])
            print([m for m, in [(17,), (18,)]])
            print([(n) for (n) in [(19,), (20,)]])
            print([(o, p) for (o, p) in [(21, 22)]])
    """),
    # The same distinction through a DICT and through a NESTED group, because
    # those two for-loop lowerings are separate code with their own "is this a
    # tuple target" test: `_gen_for_dict` and the interpreter's binder.
    #
    # Two shapes deliberately left OUT, each for a reason that is its own bug
    # and not this one:
    #   * `for (v) in d.items(): print(v)` puts a [key, value] PAIR in the loop
    #     variable and this runtime has no repr for a pair-valued variable — the
    #     compiled path prints the MojoList pointer (it was wrong before this fix
    #     too, differently: the paren test unpacked the pair's slot 0). See
    #     CODEGEN_dict_items_pair_valued_loop_var_prints_as_pointer.
    "for_target_one_tuple_dict_and_nested": textwrap.dedent("""\
        def main():
            d = {"a": 1, "b": 2}
            for (k, v) in d.items():
                print(k, v)
            for k2, v2 in d.items():
                print(k2, v2)
            for (only,) in [(7,), (8,)]:
                print(only)
            for (a2, (b2, c2)) in [(9, (10, 11))]:
                print(a2, b2, c2)
    """),
    # Extended unpacking (`*rest`) in a for target, in all three positions the
    # rule has: a star at the end, a star with slots after it, and the
    # dict-`.items()` pair shape. Each line was `1 0` where CPython prints
    # `1 [2, 3]` — the star reached the C declarator as `int64_t *rest;` and
    # the assignment after it was `*rest = _t22;`, a store through an
    # uninitialised pointer that happens to be mapped. The comprehension form
    # (`[r for first, *r in pairs]`) is in its own case below because it was
    # a PARSER gap as well as this lowering one: the generator-target parser
    # had no `*` arm at all, so the whole comprehension was a SyntaxError on
    # both engines before the star reached any lowering.
    "for_target_starred_rest": textwrap.dedent("""\
        def main():
            for first, *rest in [(1, 2, 3), (4, 5, 6)]:
                print(first, rest)
            for a, *mid, z in [(1, 2, 3, 4)]:
                print(a, mid, z)
            for k, *vs in {"k1": 1, "k2": 2}.items():
                print(k, vs)
            for x, *ys in [("p", "q", "r")]:
                print(x, ys, ys[0])
            # enumerate and zip yield a PAIR per iteration, so the starred
            # remainder is a ONE-ELEMENT list there — a different lowering
            # again (`_emit_starred_slot_from_value`, not a slice of a row).
            # Distinct target names per loop, because a loop TARGET rebinds
            # its name and this compiler still keeps the FIRST loop's declared
            # type for the rest of the function: reusing `i` across an int and
            # a double sequence prints the wrong number (and killed the image
            # on the read side), which is
            # CODEGEN_zip_loop_target_keeps_the_first_loops_type —
            # fixed for the generator consumers, still open for the
            # zip/enumerate/str/bytes/list/dict/set families, where the fix's
            # cost is measured and its blocker is named.
            for ei, *erest in enumerate([7, 8]):
                print(ei, erest)
            for zi, *zrest in zip([1, 2], ["u", "v"]):
                print(zi, zrest)
            for si, *srest in enumerate("ab"):
                print(si, srest)
    """),
    # A starred for-target over a DICT, whose item is the KEY — and a key is a
    # `str`, so the target unpacks the key STRING: CPython gives `k == 'a'` and
    # `vs == ['b', 'c']`. Three engines disagreed here, and the middle one is
    # why this case had to wait for the other two: the interpreter bound the
    # WHOLE key ("abc" and an empty `vs`) because `_bind_comprehension_target`
    # exempted `str`/`bytes` from the unpack, and the compiled path REFUSED the
    # shape outright (`_emit_unsupported_iter`) because lowering CPython's
    # reading while the interpreter disagreed would have made the two engines
    # differ on the one comparison this file is. Both are fixed (2026-10-04,
    # with the filing deleted).
    #
    # All three positions the star can be in, because each is a different piece
    # of arithmetic and the slots after the star are counted from the END of the
    # key. Distinct target names per loop, for the first-decl-wins reason
    # `for_target_starred_rest` states.
    "for_target_starred_rest_over_a_dict": textwrap.dedent("""\
        def main():
            d = {"abc": 1, "de": 2, "fgh": 3}
            for k1, *vs1 in d:
                print(k1, vs1, len(vs1))
            for k2, *mid2, w2 in d:
                print(k2, mid2, w2)
            for *only3, in d:
                print(only3)
    """),
    # A STARBLESS pair target over a DICT — the shape next to the starred one
    # above, which that change did not touch. The dict's item is the KEY and a
    # key is a `str`, so `for k, v in d` unpacks the key STRING: CPython
    # refuses any key that is not exactly the target's arity
    # (`ValueError: too many values to unpack (expected 2)`), and so does the
    # interpreter (`_check_exact_arity`, measured). The compiled path was the
    # one engine that never checked: it bound the whole key to the first name
    # and the literal 0 to every other, so this program printed `3 abc 0` and
    # exited 0 where the other two raise — measured on master, pre-fix.
    #
    # `len("abc")` and the list-of-pairs loop print BEFORE the raise, so the
    # comparison has non-empty stdout to compare (a case that only raised
    # would pass on two empty streams plus matching exit codes, which is a
    # weaker check) and so the working shape the old lowering was RIGHT about
    # — `for pk, pv in [("ab", 7)]`, a list of pairs, where slot 1 really does
    # have a value — is asserted still to work. Three characters is the count
    # that catches a `<`-only guard: a short-key check passes a 3-over-2 key
    # silently and is still wrong, and `!=` catches the 1-character case too.
    "for_target_starless_pair_over_a_dict_key": textwrap.dedent("""\
        def main():
            d = {"abc": 1}
            print(len("abc"))
            for pk, pv in [("ab", 7)]:
                print(pk, pv)
            for k, v in d:
                print(len(k), k, v)
    """),
    "for_target_starless_pair_over_a_dict_key_split": textwrap.dedent("""\
        def main():
            d = {"ab": 7}
            for k, v in d:
                print(k, v)
    """),
    "dict_ops": textwrap.dedent("""\
        def main():
            var d = {"a": 1, "b": 2}
            print(d["a"] + d["b"])
    """),
    "comprehension": textwrap.dedent("""\
        def main():
            var items = [i * 2 for i in range(5)]
            var total = 0
            for x in items:
                total = total + x
            print(total)
    """),
    # A comprehension's `for` target is a FRESH BINDING: it must not share the
    # enclosing function's C variable for the same source name. It did not —
    # `_compr_list_loop` declared the target without
    # `force=_compr_target_is_shadowed(...)`, the argument its three sibling
    # comprehension loops pass, so first-decl-wins kept whatever was already
    # live under that name (CODEGEN_comprehension_target_shadows_struct_local).
    # With a `struct` pointer live under the name the shape did not compile at
    # all (gcc "non-trivial conversion in 'var_decl'"), which is how it was
    # found; with a `char *` live it compiled and printed string ADDRESSES.
    #
    # The comprehension is deliberately NOT inside a branch, so that this case
    # measures the target's binding and nothing else; the branch spelling is
    # its own case below
    # (`comprehension_result_elem_type_across_a_branch`), which is what the
    # branch-shaped reproducer for
    # “A comprehension inside an `if` body loses its RESULT list's element type”
    # turned out to be measuring.
    "comprehension_target_shadows_an_enclosing_local": textwrap.dedent("""\
        class Token:
            def __init__(self, kind):
                self.kind = kind

        def pick(s):
            return Token(s)

        def struct_pointer_live():
            t = pick("outer")
            i = 0
            while i < 2:
                t = pick("loop")
                i = i + 1
            return [t for t in ["a", "b"]]

        def char_star_live():
            t = "outer"
            i = 0
            while i < 2:
                t = "loop"
                i = i + 1
            return [t for t in ["c", "d"]]

        def main():
            print(struct_pointer_live())
            print(char_star_live())
    """),
    # The SAME fresh-binding rule, against a binding that is not a local at
    # all: a MODULE constant. `_declare_var` writes `var_types[name]`, and
    # `_lower_IdentExpr`\'s module-global branch is gated on
    # `(name in _func_declared_globals or name not in var_types)`, so a target
    # named like a module global silently REBOUND that global for the rest of
    # the enclosing function \u2014 `var_types` was the only thing routing the
    # later read away from `root__mojo_global_get_G()`. The compiled path
    # answered 3 (the iterable\'s last element) where CPython answers 6.
    # Both engines and CPython agree on `6` now; see
    # `module_shared.bare_global_read_plan`, which is the one decision both the
    # read and the comprehension lowering ask.
    "comprehension_target_does_not_shadow_a_module_constant": textwrap.dedent("""\
        G = 5

        def f(rows):
            out = [G for G in rows]
            return G + out[0]

        def main():
            print(f([1, 2]))
    """),
    # And the OTHER half of the same pair, which the module-constant case
    # cannot reach: an arm that DID take the shadow (`_declare_var(\'',
    # force=True)`) but never undid it, so the shadow outlived the
    # comprehension and the enclosing function\'s own `x` read back as the
    # loop\'s last value. The list/set/cursor arms already restored; the range
    # arm did not. `3` vs CPython\'s `5` before, `5` now.
    "comprehension_target_does_not_outlive_its_own_loop": textwrap.dedent("""\
        def f(n):
            x = 5
            out = [x for x in range(n)]
            return x

        def main():
            print(f(3))
    """),
    # A dict value slot the runtime TAGGED as a plain int went through the
    # generic element repr, whose 0-is-the-None-sentinel rule turned a real
    # int 0 into `None` (`{i: i for i in range(2)}` printed `{'0': None, '1': 1}`).
    # `_DictSlot.kind` is `0` for a plain int64_t (see its own comment: 1 =
    # double bit-cast, 2 = char *, 3 = a Python bool), so the tag IS the
    # evidence and `kind == 0` is `mojo_repr_int(val)`. The `kind == 1` arm is
    # added in the same place: a double's IEEE-754 bits went to `mojo_repr_str`
    # as a `char *`, and that pattern is pointer-shaped, so it printed garbage
    # or faulted. See CODEGEN_dict_comprehension_repr_is_separately_broken (dict
    # repr: 0-is-None sentinel, int-key stringification, tuple-key address).
    #
    # INTEGER KEYS are all this case uses, and they are all STRINGS on purpose:
    # `{1: "a"}` prints `{'1': 'a'}`, and that needs the slot to remember
    # whether the key ARRIVED as an integer or as the string "1" (`_canon_int`
    # deliberately makes those one entry, as CPython does). Pinning either
    # spelling here would make this case stop describing its own fix; the
    # discriminator is written down at the missing arm in `module_gen.py`'s
    # `_mojo_repr_dict` template. The last two lines are the controls: a dict
    # LITERAL and a hand-built dict whose entries arrive by SUBSCRIPT STORE
    # rather than through a comprehension, so the case is not measuring only
    # one lowering.
    #
    # A double stored by SUBSCRIPT (`d["j"] = 1.5; print(d)` -> `{'j': 1}`) is
    # also absent, and that one is a store-side tag the subscript-store
    # lowering does not set -- it is recorded in the bug doc rather than pinned
    # here, because pinning it would make this case describe two fixes.
    "dict_repr_zero_value_is_not_the_none_sentinel": textwrap.dedent("""\
        def main():
            print({"k" + str(i): i for i in range(2)})
            print({"k" + str(i): i * 1.5 for i in range(2)})
            print({"k" + str(i): i + 1 for i in range(2)})
            print({"a": 1, "b": 0})
            d = {}
            d["k"] = 0
            d["j"] = 1
            print(d)
    """),
    # A `+` of two lists where one side records NO kinds row (the all-'i' row
    # invariant stores none for an all-int list). The row-less side's slots are
    # derived from what they hold with prior 'i', never from the other side's
    # kind; before that, `[0] + [None]` printed `[None, None]`, `[0] + ["a"]`
    # printed `[None, 'a']`, and `[0] + [1.5]` printed `[0.0, 1.5]` — the
    # interpreter got all three right, so engine-vs-engine alone saw nothing,
    # which is why CPython is asked for the third opinion.
    "list_concat_rowless_side_keeps_zero_slots": textwrap.dedent("""\
        def main():
            print([0] + [None])
            print([0] + ["a"])
            print([0, 1] + [None])
            print(["a"] + [0])
            print([0] + [1.5])
    """),
    # INTEGER key spelling in a repr, for the shapes that already match CPython
    # (measured 2026-11-01 against CPython 3.14): an integer key prints
    # unquoted, a canonical-decimal STRING key prints quoted, and a
    # comprehension's int keys are integers. NOT pinned here, because they are
    # still wrong and belong to bugs/CODEGEN_dict_comprehension_repr_is_
    # separately_broken.md: `d[5]="int"; d["5"]="str"` is ONE entry here
    # (CPython: two), `{True: 1}` prints `{1: 1}`, and `{1.5: "x"}` prints
    # `{'1.5': 'x'}` -- those are the int/str domain merge, a bool lowered to
    # the integer 1, and a float key with no domain of its own.
    "dict_int_key_spelling_repr_matches_cpython": textwrap.dedent("""\
        def main():
            print({10: "a"})
            print({"10": "a"})
            print({i: 1 for i in range(3)})
            print({i: i for i in range(2)})
            print({"10": 1})
    """),
    # The SAME value kinds, read back through `.items()` instead of through
    # `print(d)`. The dict's own repr reads `_DictSlot.kind`; a `(key, value)`
    # PAIR does not, because a pair slot is a raw int64_t and the pair is built
    # by the runtime with nothing from the dict slot travelling with it. So the
    # two halves of one program disagreed: `print({'mid': 0})` printed `0` and
    # `sorted({'mid': 0}.items())` printed `[('mid', None)]` — and a float value
    # did not merely print wrong, it SEGFAULTED, because the pair walker handed
    # the IEEE-754 bits to the runtime type-tag reader, which dereferences them.
    # `mojo_dict_items` records a per-slot kinds row on each pair now (the same
    # bargain `mojo_list_set_kinds` and `MojoDict.val_repr` make), and
    # `mojo_repr_slot_kind` is the ONE renderer every walker asks.
    #
    # `list(d.items())` is deliberately NOT here: that spelling reads each pair
    # pointer as an integer and segfaults, which is the element-type half of
    # `list(<a boxed container>)` and is already filed as
    # `CODEGEN_materialized_container_has_no_element_type (fixed)`. Adding it
    # here would make this case a place where an unrelated red lives.
    "dict_items_reads_each_slot_kind": textwrap.dedent("""\
        def main():
            d = {}
            d["z"] = 0
            d["n"] = None
            d["b"] = True
            d["f"] = 1.5
            d["s"] = "q"
            d["c"] = [1, 2]
            d["d"] = {"x": 1}
            print(d)
            print(sorted(d.items()))
            # `for k, v in d.items()` is deliberately NOT here: the loop\'s slot-1
            # accessor comes from `_dict_items_val_elems`, ONE value type per
            # dict, so a HETEROGENEOUS dict reads every value with that one
            # accessor (a container prints as a pointer decimal, a float as its
            # IEEE-754 bits). The kinds row fixes what a pair PRINTS with, not
            # what a subscript loop READS with, and that half is still open —
            # `CODEGEN_dict_slot_read_loses_its_value_kind`.
            #
            # The keyed spec of the SAME value kinds, which was already right and
            # is the control that keeps this case from being satisfied by
            # broadening something else.
            print("%(z)s %(n)s %(b)s %(f)s" % d)
    """),
    # `getattr(o, name, default)` computed the default-selection ternary
    # correctly -- `_mojo_getattr_missed` was set, `_t9 = missed ? dflt : raw`
    # was emitted -- and then BOXED the whole expression as `int64_t`, so
    # `print` read it with the numeric path and printed the string's own heap
    # address. The default's own C type is the domain both answers share, so
    # the result is presented there; a `char *` default makes the expression a
    # `char *`. The int default and the `hasattr` probe beside it are the
    # controls: neither involves the cast. See
    # the dynamic-attribute string-read miss fix.
    "getattr_default_on_a_miss": textwrap.dedent("""\
        class C:
            pass

        def main():
            o = C()
            print(getattr(o, "nope", "dflt"))
            print(getattr(o, "nope", 7))
            o.y = "set"
            print(getattr(o, "y", "dflt"))
            print(o.y)
            print(hasattr(o, "nope"), hasattr(o, "y"))
    """),
    # A method referenced as a VALUE through a receiver the codegen ERASES to
    # int64_t (an unannotated parameter — `c` in `H.__init__(self, c)`). There
    # is no static type at that read, so `c.add` lowers to the runtime getattr
    # dispatch, which lands on the object's own type tag and, until the
    # `_mojo_getattr_<Struct>` method arm existed, answered a fields-only
    # lookup and raised `AttributeError: add` — the stored `cb` never became a
    # callable. The typed spelling (`c: C`) worked throughout, which is what
    # made this a gap in the dynamic dispatch rather than in the bound-method
    # value itself; the arm answers with the same `mojo_bound_method_new` value
    # that spelling builds.
    "bound_method_value_on_an_untyped_receiver": textwrap.dedent("""\
        class C:
            def __init__(self):
                self.k = 9
            def add(self, a, b):
                return self.k + a + b

        class H:
            def __init__(self, c):          # c is unannotated: erased to int64_t
                self.cb = c.add
            def go(self):
                return self.cb(1, 2)

        def main():
            m = C()
            print(H(m).go())                # 12, through the value stored in a field
            e = m                           # the same read, kept in a local
            f = e.add
            print(f(10, 20))                # 39
            print(e.add(1, 2))              # 12, a direct call on the erased receiver
    """),
    # Dynamic `getattr(obj, "method")` must agree with the static spelling
    # `obj.method` and return a callable bound method, not raise AttributeError.
    "dynamic_getattr_of_a_method": textwrap.dedent("""\
        class C:
            def __init__(self):
                self.k = 9
            def add(self, a, b):
                return self.k + a + b

        def main():
            c = C()
            t = getattr(c, "add")
            print(t(1, 2))                  # 12
            print(getattr(c, "add")(10, 20))  # 39
    """),
    # An EMPTY container literal asserts no element type, and one place
    # believed otherwise: `_lower_list_literal` /
    # `_lower_tuple_literal` recorded `_infer_list_elem_type([])`'s
    # `'int64_t'` no-evidence default as the temp's element type, and
    # `_gen_ReturnStmt` publishes the returned temp's element type as the
    # FUNCTION's return element type, last write wins. So a function whose
    # `return []` came after a container return published `int64_t` for the
    # whole function and `print(...)` of its result routed to
    # `mojo_repr_list_ints`, which reads each slot with the integer accessor —
    # a `char *` slot came back as a heap-address decimal. Measured in
    # “A comprehension inside an `if` body loses its RESULT list's element type”,
    # whose own diagnosis ("the ReturnStmt walk does not descend into an
    # `if`") was wrong on both counts: `_collect_return_elems` has always
    # descended, and the program WITHOUT the trailing `return []` was right.
    #
    # Each line is one shape, and the pair (first / second function) is the
    # measurement: the same comprehension, the same `if`, and the only
    # difference is whether an empty `return []` follows it. `b4`/`b5` have no
    # branch at all and are the no-branch control.
    "comprehension_result_elem_type_across_a_branch": textwrap.dedent("""\
        def b2(i):
            if i:
                return [t for t in ["a", "b"]]
            return []

        def b7(i):
            if i:
                x = [t for t in ["a", "b"]]
                return x
            else:
                return []

        def b4(i):
            x = [t for t in ["a", "b"]]
            return x

        def b8():
            return []

        def b9():
            return ()

        def main():
            print(b2(1))
            print(b7(1))
            print(b4(1))
            print(b8())
            print(b9())
    """),
    # The same extended unpacking in a COMPREHENSION target, which needed two
    # fixes rather than one: the generator-target parser had no `*` arm, so
    # `[r for first, *r in pairs]` was a SyntaxError on both engines (the
    # statement path's own `_parse_unpack_target` has always spelled it
    # "*name" in the same target string), and once it parsed, the per-slot
    # walk read `*r` as a slot NAME — a variable literally called `*r`, so
    # the element repr came out `[0, 0]`.
    #
    # The remainder rows have THREE elements on purpose: a two-element
    # remainder prints as a `(a, b)` pair through the runtime's
    # registered-2-element-list heuristic (`_mojo_repr_pair`), which is a
    # separate bug from this one and would mask it here — and the nested
    # comprehension's own result holds three inner lists for the same reason.
    "comprehension_starred_rest": textwrap.dedent("""\
        def main():
            pairs = [(1, "a", "b", "c"), (2, "d", "e", "f")]
            print([r for first, *r in pairs])
            rows = [[(1, "m", "n", "o"), (2, "p", "q", "r"), (3, "s", "t", "u")]]
            print([[q for head, *q in r] for r in rows])
    """),
    # binds only `node.generators[0]` and every `_compr_*_loop` helper takes a
    # single generator, so the extra clauses were silently dropped -- exit 0,
    # wrong answer. `for i in range(5) for j in range(5)` gave a 5-element
    # list summing to 10 where the correct 25-element list sums to 100, and
    # the inner target behaved as 0 throughout. Covers all three observable
    # surfaces, because each was separately wrong at different times: the
    # value (`f(5)`), the length, and the repr when the comprehension is
    # printed in place (the outer result's element type must be carried over
    # from the inner one, or element 0 -- an int 0 -- reads back as a NULL
    # `char *` and prints as `None`).
    "comprehension_two_clauses": textwrap.dedent("""\
        def two(n):
            xs = [i + j for i in range(n) for j in range(n)]
            total = 0
            for x in xs:
                total = total + x
            return total

        def main():
            print(two(5))
            print(len([i + j for i in range(3) for j in range(3)]))
            print([i + j for i in range(3) for j in range(3)])
            print(sum(i + j for i in range(3) for j in range(3)))
    """),
    # Three clauses, and a filter attached to the SECOND one: `[x for x in a
    # if p for y in b if q]` filters at each clause's own depth, which is what
    # makes the recursive lowering correct rather than merely nested.
    "comprehension_three_clauses_with_filters": textwrap.dedent("""\
        def main():
            print([i * 100 + j * 10 + k for i in range(2) for j in range(2) for k in range(2)])
            print([i * j for i in range(4) for j in range(4) if j > i])
    """),
    # A set/dict comprehension with MORE THAN ONE `for` clause. `set` and
    # `dict` were left out of the multi-clause lowering that fixed `list`
    # (the parked-remainder mechanism in `_gen_compr_append`), so every
    # clause after the first was silently DROPPED — exit 0, and for a set
    # that is invisible in the printed result because the outer clause alone
    # is still a plausible-looking smaller set: `{i + j for i in range(3) for
    # j in range(3)}` gave `{0, 1, 2}` where CPython gives `{0, 1, 2, 3, 4}`.
    # Each kind needs its own merge — a list extend concatenates, a set must
    # re-add per element so it deduplicates, a dict must re-insert per pair
    # keeping each pair's key/value kinds — so the merge is `mojo_set_update`
    # / `mojo_dict_update` respectively.
    #
    # The value-1 minimum in the element expressions is deliberate and NOT a
    # dodge: a dict/slot holding the int 0 renders as `None` through the
    # generic value reader, which is a SEPARATE pre-existing defect (a plain
    # `{1: 0}` dict literal does it too, no comprehension involved). Using
    # `i + j + 1` keeps this case measuring the clause count and the merge,
    # which is what it is for.
    "comprehension_multi_clause_set_and_dict": textwrap.dedent("""\
        def main():
            print({i + j for i in range(3) for j in range(3)})
            print({i * j + 1 for i in range(3) for j in range(3)})
            print(len({i + j for i in range(3) for j in range(3)}))
            print(4 in {i + j for i in range(3) for j in range(3)})
            print({str(i) + str(j): i + j + 1 for i in range(2) for j in range(2)})
            print({str(i) + str(j): i + j + 1 for i in range(2) for j in range(2) if j > 0})
            print(len({str(i) + str(j): i + j + 1 for i in range(3) for j in range(3)}))
            print({str(i) + str(j): i + j + 1 for i in range(3) for j in range(3) if j > 1})
            # …and the pairs themselves, read back out. The printed set and
            # dict above are built by `mojo_set_update` / `mojo_dict_update`,
            # so a merge that DROPPED a clause would still print a plausible
            # smaller container; a subscript on the right pair is what
            # distinguishes "fewer pairs" from "the wrong pair".
            d = {i + j: i * j for i in range(2) for j in range(2)}
            print(len(d), (1 + 1) in d, d[0 + 1], d[1 + 1])
    """),
    # A heterogeneous list built in a CALLEE and read at a computed index in the
    # caller. The elements' joined type is `char *` (TypeLattice.join resolves
    # double-vs-char* to char*), so without the cross-function kinds marker the
    # subscript lowered to `mojo_list_get_str` and handed a float slot's
    # IEEE-754 bits to strlen — SIGSEGV. The callee already records the
    # literal's per-slot kinds on the VALUE, so the read has to be lowered as a
    # boxed one and the runtime has to be able to answer a str slot as well as a
    # float one.
    "list_returned_by_a_call_reads_heterogeneous_slots": textwrap.dedent("""\
        def mixed(x: Float64, s: String) -> List:
            return [x, 1, s]

        def ints() -> List:
            return [1, 2, 3]

        def strs(s: String) -> List:
            return [s, s]

        def main():
            var a = mixed(2.5, "yy")
            var p = 0
            print(a[p])
            print(a[2])
            print(a)
            print(a[0] + 1)
            print(str(a[2]))
            for e in a:
                print(e)
            print(len(a))
            var b = ints()
            print(b[0])
            print(b)
            var c = strs("q")
            print(c[0])
            print(c)
    """),
    # A comprehension whose ELEMENT is itself a list or a tuple. The result is
    # a list of containers, which needs a SECOND type map (`_nested_elem_types`
    # — what the inner containers hold) on top of `_elem_types` ("they are
    # lists"); the single-clause path recorded only the first, so the repr
    # helper that reads an inner slot as an int was never selected and the
    # generic walker's None-sentinel heuristic rendered the first element's int
    # 0 as `None`: `[[5, j] for j in range(3)]` printed `[(5, None), (5, 1),
    # (5, 2)]`. Both the list and the tuple element, and both iterable kinds,
    # because the two maps are recorded per ELEMENT and per RESULT, not per
    # iterable — so the shape of the comprehension does not matter, only that
    # its element is a container.
    #
    # The ZEROS are the point of this case; a version without them is the one
    # that hid the bug, and it is also why the symptom read as "the later slots
    # lose their element type" when every non-zero slot printed correctly.
    # `_gen_compr_append` records `_tuple_slot_types` but NOT
    # `_nested_elem_types`, so `_list_repr_fn` picked the generic repr. The
    # literal-of-tuples and one-slot-tuple lines pin the other half of the same
    # family: `mojo_repr_list_intlists` opened every inner element on "["
    # instead of consulting `mojo_is_tuple`, so a list of tuples printed as a
    # list of lists.
    "comprehension_of_tuples_and_lists": textwrap.dedent("""\
        def main():
            print([[5, j] for j in range(3)])
            print([(5, j) for j in range(3)])
            ys = [7, 8, 9]
            print([[5, y] for y in ys])
            print([(5, y) for y in ys])
            print([[i, j] for i in range(2) for j in range(2)])
            print([(i, j) for i in range(2) for j in range(2)])
            print([[0, 7], [1, 8]])
            print([(0, 7), (1, 8)])
            print(([0, 7], [1, 8]))
            print(([0, 7],))
            print([[5, y] for y in [7, 0, 9]])
            print([(5, 0), (5, 1)])
            print([[5, 0], [5, 1]])
            print([(7,)])
            print([(0, 0)])
    """),
    # A TUPLE holding a nested container in one of its slots, read on its own —
    # `comprehension_of_tuples_and_lists`'s shape one level down, where the
    # container is a tuple SLOT rather than an element. Every uniform repr
    # helper takes one accessor for the whole value and one list-wide element
    # ctype for what that accessor is reading, and neither says anything about a
    # 2-slot tuple whose slots disagree: the list-wide ctype here is the inner
    # list's own element type (`int64_t`, because slot 0 is a list of ints), so
    # `_mojo_repr_intlists` read slot 1 — a plain int — through the inner-list
    # reader, found no list there, and fell to `mojo_repr_obj`
    # (`([1, 2], <object at 0x3>)`). The literal already records its own
    # per-slot kinds on the VALUE (`mojo_list_set_kinds`, "li"), so the fix is
    # for those two helpers to describe the value by them first, exactly as
    # `_mojo_repr_defers_to_kinds` already does for the int/double/bool/bytes
    # helpers. `str()` and a local are here because the value's own kinds row
    # travels with the value, so a derived read needs no second record.
    # `([[1, 2], 3], 4)` is the same defect one level out and takes the
    # `slotkinds` helper instead, whose `kinds` argument describes the INNER
    # slots and so was not a description of this value at all.
    "tuple_with_a_nested_container_slot": textwrap.dedent("""\
        def main():
            print(([1, 2], 3))
            print(([1, 2], 3.5))
            print(([1, 2], "z"))
            print(([1, 2], None))
            print((1, [2, 3], "a", 4.5))
            print(([1, 2], [3, 4]))
            t = ([1, 2], 3)
            print(t)
            print(list(t))
            print(t[0])
            print(str(([1, 2], 3)))
            print(([[1, 2], 3], 4))
            print(((1, 2), 3))
            print([([1, 2], 3)])
    """),
    # A literal-index read after an in-place mutation of a heterogeneous
    # list: the slot's accessor must follow the LIVE kinds row, not the
    # compile-time snapshot (CODEGEN_subscript_static_kinds_stale). The
    # interpreter is pure Python and already right; the JIT must agree.
    "subscript_after_inplace_mutation": textwrap.dedent("""\
        def main():
            ys = [1, 2.5]
            ys.reverse()
            print(ys[0])
            zs = [1, 2.5, 3]
            del zs[0]
            print(zs[1])
            ws = [3, 2**100, 2.5]
            ws.sort()
            print(ws[0])
            print(ws[2])
            es = [1, 2.5, 3]
            es[0:1] = [7.5]
            print(es[2])
    """),
    "global_var": textwrap.dedent("""\
        var counter: Int = 0

        def bump() -> Int:
            global counter
            counter += 1
            return counter

        def main():
            bump()
            bump()
            print(bump())
    """),
    "exception_msg": textwrap.dedent("""\
        def main():
            try:
                raise Error("boom")
            except Error as e:
                print("caught")
    """),
    # A caught KeyError's `args` is `(key,)` with the KEY itself, while `str(e)`
    # is the key's repr. The compiled runtime built the one text for both, so
    # `e.args` carried the quoted message: `("'k'",)` against `('k',)` in CPython
    # and the interpreter, and `len(e.args[0])` was 3 instead of 1. An int key's
    # args element is the int (`(7,)`), not its decimal text.
    "keyerror_args_are_the_key": textwrap.dedent("""\
        def main():
            d = {"a": 1}
            try:
                print(d["k"])
            except KeyError as e:
                print(e)
                print(e.args)
                print(e.args[0])
                print(len(e.args[0]))
            di = {1: 2}
            try:
                print(di[7])
            except KeyError as e:
                print(e)
                print(e.args)
            try:
                print(d["it's"])
            except KeyError as e:
                print(str(e))
                print(e.args)
            s = {1, 2}
            try:
                s.remove(7)
            except KeyError as e:
                print(e.args)
            b = {b"x": 1}
            try:
                print(b[b"y"])
            except KeyError as e:
                print(e.args)
    """),
    # `except ... as e` binds the MESSAGE TEXT in both engines: the compiled
    # path has bound the registered message `char *` (args list in a header
    # before it) since 87ab6cfbf, and every consumer (`print`/`str`/f-string,
    # `len`, concatenation, string methods, a `List[String]` element read,
    # `e.args`, `e.value`) is built on that representation. The interpreter
    # bound the raised exception OBJECT instead, so `len(e)`, `e + "|"`,
    # `e.upper()` and the append-then-read below raised TypeError under
    # `fire.py run` while printing fine compiled. Both engines now bind the
    # text (the interpreter binds a str carrying the exception's `.args` /
    # `.value` / re-raise identity), so they agree. Deliberately NOT in
    # CPYTHON_COMPARABLE: CPython binds the instance and `len(e)` raises
    # there — this dialect's compiled semantics are the pinned ones, and
    # this case exists to stop the two FIRE engines drifting apart again.
    "except_as_binding_is_message_text": textwrap.dedent("""\
        def boom(n: Int) raises:
            raise Error("zero")

        def g(kept: List[String]):
            try:
                boom(0)
            except Error as e:
                kept.append(e)

        def main():
            var kept: List[String] = []
            g(kept)
            g(kept)
            print(kept[0] + "|" + kept[1])
            try:
                boom(0)
            except Error as e:
                print(e)
                print(len(e))
                print(e + "|")
                print(str(e))
                print(e.args)
                print(e == "zero")
                print(isinstance(e, str))
                print(e.upper())
            try:
                raise StopIteration(5)
            except StopIteration as e:
                print(e.value)
                print(str(e))
    """),
    "generator_simple": textwrap.dedent("""\
        def gen():
            yield 1
            yield 2
            yield 3

        def main():
            var g = gen()
            print(g.__next__())
            print(g.__next__())
            print(g.__next__())
    """),
    "string_format": textwrap.dedent("""\
        def main():
            var x: Int = 42
            var s = f"{x:04d}"
            print(s)
    """),
    "nested_list": textwrap.dedent("""\
        def main():
            var matrix = [[1, 2], [3, 4]]
            var total = 0
            for row in matrix:
                for v in row:
                    total = total + v
            print(total)
    """),
    "default_args": textwrap.dedent("""\
        def greet(name: String = "world") -> String:
            return name

        def main():
            print(greet())
            print(greet("mojo"))
    """),
    # `os.environ` as a WHOLE VALUE. The per-key idioms (`os.environ.get(k)`,
    # `os.environ[k]`, `k in os.environ`) are lowered to `mojo_c_getenv` by
    # ast_rewriter.py and always worked; a bare value read did not, and fell
    # through to the generic dynamic-getattr dispatch, which typed it
    # `int64_t`. Any `dict |` union over it then passed an integer to
    # `mojo_dict_union` — a hard `-Wint-conversion` error, which is how
    # `Tools/wasm/wasi/__main__.py`'s `env_defaults | os.environ | updates`
    # surfaced it. Asserts a real, environment-dependent property: the
    # process's own PATH must be reachable, the union must be bigger than
    # the one-entry dict it started from, and the dict's own entry must
    # survive the union.
    #
    # Deliberately NOT `merged.get(...)`: `.get()` on a `dict | dict` result
    # used to dispatch on a value type the union lowering did not propagate,
    # so it returned the stored pointer's bit pattern. That gap is FIXED
    # (`mojo_dict_union`'s lowering now carries the operands' agreed value
    # type onto the result — see `dict_union_get_value_type` below, which is
    # the case that covers it), so a subscript read is no longer the only
    # form that can be asserted here; both are kept, since they take
    # different lowering paths (`_lower_SubscriptExpr` vs the `.get` method
    # dispatch) and a fix to one would not have caught the other.
    "os_environ_value": textwrap.dedent("""\
        def main():
            merged = {"MOJO_MARKER": "1"} | os.environ
            print(len(merged) > 1)
            print("PATH" in os.environ)
            print(merged["MOJO_MARKER"] == "1")
            print(merged.get("MOJO_MARKER") == "1")
    """),
    # A function that returns a LOCAL container. `return env` for a local
    # built from a `{}` literal used to infer the scalar `int64_t` (the
    # local is not in `var_types` yet at return-inference time), so the body
    # laundered the real `MojoDict *` through a scalar and every CALLER got
    # an `int64_t` where a `MojoDict *` was declared. The caller's `|` here
    # is what turned that into a compile error; the assertions are on the
    # VALUE (length, membership, a subscript read, and the union's length),
    # which also catch a laundered pointer that happened to survive.
    "return_local_container": textwrap.dedent("""\
        def build(k):
            env = {"A": "1", "B": "2"}
            env["C"] = k
            return env

        def main():
            d = build("3")
            print(len(d))
            print("C" in d)
            print(d["C"] == "3")
            print(len({"Z": "9"} | d))
    """),
    # An unannotated parameter whose DEFAULT is a container literal is a
    # container parameter: `def updated_env(updates={})` in
    # `Tools/wasm/wasi/__main__.py` kept the generic `int64_t` box and fed
    # it straight into `mojo_dict_union` as argument 2. The default
    # expression is type evidence exactly as strong as an annotation, by the
    # same argument the existing `StringLiteral`-default rule already states.
    #
    # Shaped exactly like the real function -- `updates`'s ONLY use is the
    # union -- on purpose. A variant that also does `out.update(extra)` is
    # rescued by usage inference (`_inferred_param_types` sees a dict) and
    # passed even before this rule existed, so it would not have been a
    # regression for anything. Both the omitted and the passed case, so a
    # fix that only handled one is caught.
    "container_literal_default": textwrap.dedent("""\
        def updated_env(updates={}):
            env_defaults = {"MOJO_A": "1"}
            environment = env_defaults | updates
            return environment

        def main():
            print(len(updated_env()))
            e = updated_env({"MOJO_B": "2"})
            print(len(e))
            print(e["MOJO_A"] == "1")
    """),
    # `.get()` on a `dict | dict` result. `a | b` allocates a NEW dict, so
    # nothing downstream recorded its value type and every read dispatched to
    # `mojo_dict_get_int` — handing back the stored `char *` as a pointer
    # decimal (a real address, so the program exited 0 with garbage). The
    # SUBSCRIPT form of the same read always worked, which is why
    # `os_environ_value` above used `merged["MOJO_MARKER"]` and carried a
    # comment explaining why it could not use `.get()`; that comment is now
    # obsolete and the case below is the replacement.
    #
    # All-string dicts on purpose: that is the only case with a sound static
    # answer, and it is the shape real code has
    # (`env_defaults | os.environ | updates` in
    # `Tools/wasm/wasi/__main__.py`). A `dict | dict` whose two sides
    # DISAGREE on value type is genuinely heterogeneous in Python
    # (`{'x': 1} | {'y': 's'}`), which this dict representation — one
    # int64_t slot plus a `kind` tag — has no static type for; those stay
    # unrecorded rather than being mis-typed, and that gap is tracked in
    # the remaining heterogeneous dict-union gap.
    "dict_union_get_value_type": textwrap.dedent("""\
        def main():
            a = {"A": "1"}
            b = {"B": "2"}
            m = a | b
            print(m.get("A"))
            print(m.get("B"))
            print((a | b).get("B"))
            print(m.get("A", "dflt"))
    """),
    # `@classmethod` binds the CLASS. The interpreter had NO classmethod
    # support at all: `C.m(...)` returned the raw unbound MojoFunction, so
    # the call bound the first REAL ARGUMENT to the `cls` parameter —
    # `C.gen(5)` made `cls == 5`, and `cls.tag` then raised
    # "'int' object has no attribute 'tag'". That is an ORACLE bug, and the
    # worst kind: the compiled path passes a receiver correctly, so a
    # compiled-path bug on this shape would have agreed with the wrong
    # answer instead of showing up as a diff. See
    # COMPILE_FAIL_importlib_resources_readers's
    # `yield from cls.<sibling generator>(...)`, which is the real code
    # that needs it.
    #
    # `C()` (instance) access is included because it takes a different
    # interpreter path (`_eval_member_of`'s MojoInstance branch, not
    # `MojoClass.__getattr__`) and must bind the class too.
    "classmethod_binds_cls": textwrap.dedent("""\
        class Paths:
            tag = 7

            @classmethod
            def who(cls):
                return cls.tag

            @classmethod
            def gen(cls, n):
                yield cls.tag
                yield n

        def main():
            print(Paths.who())
            print(Paths().who())
            for v in Paths.gen(5):
                print(v)
    """),
    # A @classmethod generator delegating to a @staticmethod generator of
    # the same class — the exact `readers.py` shape
    # (`_candidate_paths` doing `yield from cls._resolve_zip_path(...)`).
    # Exercises the interpreter's classmethod receiver, the receiver-LESS
    # staticmethod callee on both compiled backends, and the delegation
    # itself, and asserts CPython's own output.
    "classmethod_yield_from_staticmethod_generator": textwrap.dedent("""\
        class MP:
            @staticmethod
            def resolve_zip_path(p: Int):
                yield p + 10
                yield p + 20

            @classmethod
            def candidate_paths(cls, p: Int):
                yield p
                yield from cls.resolve_zip_path(p)

        def main():
            for v in MP.candidate_paths(1):
                print(v)
    """),
    # A SIBLING closure called with KEYWORD arguments, from inside another
    # lifted closure. `_lower_outer_closure_call` built its argument list from
    # `node.args` alone, so every keyword was dropped and the callee silently
    # used its own defaults — the C prototype carries no defaults, so nothing
    # failed to compile. `deep_str=True, prefer_refined_param=True` in
    # `module_gen.py`'s `_collect_method_scalar_obs` is the real instance.
    # Both keywords AND the positional/default mix are covered: the second
    # program passes only the first keyword, so a fix that shifted values
    # into the wrong slots would show up as the wrong branch being taken.
    # An `await` nested inside a CALL'S ARGUMENT LIST. Both coroutine
    # backends are statement emitters and cannot suspend from the middle
    # of a C expression, so `results.append(await fetch(i))` was refused
    # at any nesting depth -- which made the most ordinary async
    # accumulation loop uncompilable, while the hand-split form
    # (`v = await fetch(i); results.append(v)`) compiled fine.
    # `gimple_gen_coro.hoist_awaits_from_call_args` rewrites the provably
    # order-preserving shape into exactly that. Four placements covered:
    # top level, and inside `if` / `while` / `for`. The value assertions
    # (not just "it compiled") are what make this a real check that the
    # hoist preserved evaluation order and did not drop a suspension
    # point.
    "await_inside_call_argument": textwrap.dedent("""\
        import asyncio

        async def step1(n):
            await asyncio.sleep(0)
            return n * 2

        async def top_level(n):
            out = []
            out.append(await step1(3))
            return out[0]

        async def in_if(n):
            out = []
            if n:
                out.append(await step1(4))
            return out[0]

        async def in_while(n):
            out = []
            i = 0
            while i < 2:
                out.append(await step1(i))
                i = i + 1
            return out[0] + out[1]

        async def in_for(n):
            out = []
            for i in range(3):
                out.append(await step1(i))
            return out[0] + out[1] + out[2]

        def main():
            print(asyncio.run(top_level(0)))
            print(asyncio.run(in_if(1)))
            print(asyncio.run(in_while(0)))
            print(asyncio.run(in_for(0)))
    """),
    # `asyncio.run(x)` where `x` is a NAME, not a bare call. The rewrite
    # refused every non-call argument, so the two-step idiom every larger
    # `main` actually uses — build the coroutine, then run it — did not
    # compile. The static half is `mojo/middle/coro.py`'s
    # `_scan_handle_vars`: the name must be bound by THIS function from
    # `create_task(...)` or from a call to an `async def` this module
    # actually compiled, and a name bound from anything else is still
    # refused (driving it would reinterpret an arbitrary int64_t as a
    # coroutine handle).
    #
    # The RUNTIME half is `__mojo_async_run_gen`'s live-handle check, which
    # raises the Python-faithful ValueError rather than trusting the static
    # inference. That half is not reachable through the compiler — every
    # shape the compiler can get wrong is already refused statically — so it
    # is asserted directly in runtime/test_fire_coro_gen.c
    # (`test_run_gen_rejects_non_handle`), which `coro` runs.
    #
    # `rebound` deliberately re-binds a handle name to a plain integer AFTER
    # the coroutine was created: Python would raise here
    # ("a coroutine was expected"), and the compiled path refuses to compile
    # it rather than pretending, which is the honest outcome and is asserted
    # as a compile-time refusal by a separate case below.
    "asyncio_run_of_a_name": textwrap.dedent("""\
        import asyncio

        async def work(n):
            await asyncio.sleep(0)
            return n * 3

        def main():
            c = work(5)
            print(asyncio.run(c))
            print(asyncio.run(work(7)))
    """),
    # `asyncio.iscoroutine(x)` had NO lowering at all, so it answered `False`
    # for a value that really was a coroutine: the
    # `if asyncio.iscoroutine(result):` guard that guards `asyncio.run` — the
    # idiom `Android/android.py` writes — evaluated backwards. Silent, exit 0,
    # no diagnostic, and it reads as correct because the `else` branch of a
    # guard nobody is looking at is usually empty.
    #
    # Both the positive and the negative spelling are asserted, because the
    # failure mode is the guard choosing the wrong branch rather than a value
    # being wrong: a test with only the positive case would pass on a
    # predicate that always answered True. `await`-free on purpose — the
    # question is about the handle, not about suspension. (`isawaitable` is
    # deliberately absent: it is `inspect.isawaitable` in CPython 3.14, so a
    # compiled answer where CPython raises `AttributeError` would be the
    # divergence, not the fix.)
    "asyncio_iscoroutine_predicate": textwrap.dedent("""\
        import asyncio

        async def work(n):
            await asyncio.sleep(0)
            return n

        def main():
            c = work(5)
            if asyncio.iscoroutine(c):
                print('coroutine')
            else:
                print('not a coroutine')
            d = 7
            if asyncio.iscoroutine(d):
                print('coroutine')
            else:
                print('not a coroutine')
            print(asyncio.iscoroutine(5))
            print(asyncio.iscoroutine('s'))
            print(asyncio.iscoroutine(None))
            # Driven at the end so CPython does not report an un-awaited
            # coroutine at exit -- which would make this case's interpreter
            # side fail on a warning rather than on the predicate.
            print(asyncio.run(c))
    """),
    # Regression for bug:COMPILE_FAIL_Android_android — the guard
    # `if asyncio.iscoroutine(result): asyncio.run(result)` where `result`
    # comes from a dynamic callee (dict subscript) must compile: inside the
    # then-branch the predicate proves `result` is a live handle.
    "asyncio_iscoroutine_guard_run": textwrap.dedent("""\
        import asyncio

        async def work(n):
            await asyncio.sleep(0)
            return n

        def main():
            dispatch = {"a": work}
            result = dispatch["a"](5)
            if asyncio.iscoroutine(result):
                print(asyncio.run(result))
    """),
    "sibling_closure_kwargs": textwrap.dedent("""\
        def outer(flag):
            def probe(a, deep=False, refine=False):
                if deep:
                    return 1
                if refine:
                    return 2
                return 3

            def runner(items):
                total = 0
                for v in items:
                    if flag:
                        total = total + probe(v, deep=True, refine=True)
                return total

            def runner2(items):
                total = 0
                for v in items:
                    if flag:
                        total = total + probe(v, deep=True)
                return total

            return runner([1, 2]) * 10 + runner2([1, 2])

        def main():
            print(outer(True))
    """),
    # A VARIADIC lambda, called every way a real program holds one: through
    # a local, as an argument, returned, rebound across branches, and as a
    # `sorted(key=)` / `map` / `filter` callable. Its lifted C signature is
    # the PACKED form (`MojoList *` for `*args`, `MojoDict *` for
    # `**kwargs`) while the call site writes loose arguments, so the compiled
    # path used to hand the callee a raw integer where a `MojoList *` was
    # wanted and dereference it — a SIGSEGV in both engines' shared shape.
    # Belongs HERE rather than in test_interp_oracle.py because the compiled
    # path now supports it, and this harness additionally proves the two
    # engines agree (a strictly stronger assertion).
    #
    # `sorted(key=lambda *a: ...)` / `map(lambda *a: ...)` are deliberately
    # NOT here: the COMPILED path handles them (test_gimple_runner.py's
    # `gimple_variadic_lambda_works_through_every_holder` covers both), but
    # the INTERPRETER crashes on a user-defined function passed as a builtin
    # callback at all — `sorted(key=lambda a: -a)` and `sorted(key=k)` for a
    # plain `def k(a)` fail the same way — so this harness could not compare
    # anything. Tracked in
    # CODEGEN_interpreter_user_function_as_builtin_callback_crashes.
    "variadic_lambda_packs_its_arguments": textwrap.dedent("""\
        def add(a, b):
            return a + b

        def apply(f, v):
            return f(v, v)

        def mk(n):
            return lambda *a: a[0] * n

        class Box:
            def __init__(self):
                self.fn = None

        def main():
            print(apply(lambda *a: a[0] + a[1], 3))
            print(mk(2)(21))
            n = 7
            cap = lambda *args, **kwargs: add(n, args[0])
            print(cap(1))
            b = Box()
            b.fn = lambda *a: a[0] + 1
            print(b.fn(41))
            if 1:
                r = lambda *a: a[0]
            else:
                r = lambda *a: a[1]
            print(r(7, 8))
            e = lambda *a, **k: len(a) * 100 + len(k)
            print(e(1, 2, z=9))
            f = lambda *a: len(a)
            print(f(1, 2, 3, 4, 5, 6, 7))
    """),
    # `*args` and `**kwargs` together, with keyword arguments at the call
    # site and a zero-argument call (which must still hand the callee a real
    # empty dict, never NULL).
    "variadic_lambda_kwargs_at_the_call_site": textwrap.dedent("""\
        def walk(*a, **k):
            return len(a) * 10 + len(k)

        def main():
            e = lambda *a, **k: len(a) * 100 + len(k)
            print(e(1, 2))
            print(e(1, 2, z=9))
            only = lambda **k: len(k)
            print(only(a=1, b=2, c=3))
            print(only())
            both = lambda *a, **k: walk(*a, **k)
            print(both(1, 2, 3))
            print(both(1, z=5))
            two = lambda f, g, *a: f * g + len(a)
            print(two(3, 4, 1, 2))
    """),
    # INTEGER OVERFLOW is unbounded on both engines (CPython semantics):
    # the compiled path stages bignums on `+ - * **` (CODEGEN_arbitrary_
    # precision stages 1-2, pinned by tools/pydiff_corpus/ flow/20), and
    # the interpreter used to WRAP every result to signed int64 — the
    # interpreter int64-wrap divergence, fixed 2026-12-06 (pinned by
    # test_interp_oracle's `int_overflow_unbounded_shifts_and_div_m1`
    # row). This is the shape that divergence lived on: the loop-carried
    # multiply past 2**63, and the producers whose boxes the helpers must
    # consume. The shift/-1 shapes at the end joined 2026-12-06 with the
    # compiled-path shift fix (the last uncovered bignum operators were
    # `<<`/`>>` and the INT64_MIN / -1 and % -1 UB divisions), and the
    # ordering shapes with the same day's cmp-order fix (the comparison
    # tail and min/max's INT fold used to compare the 'I' box POINTERS —
    # `2 ** 100 > 2 ** 99` answered False by heap address; the list-form
    # min/max and sorted() joined them 2026-12-07 (2637c866f — the
    # runtime list-ordering machinery), pinned by the
    # bignum_list_ordering row below, and stay out of this row). All three
    # engines now agree row for row
    # on every shape here (verified 2026-12-06), so this is in
    # CPYTHON_COMPARABLE — the third opinion is the only witness that both
    # engines got it RIGHT and not merely that they agree.
    # NOTE: `-9223372036854775808 - 1` is deliberately NOT here — its
    # literal is out-of-int64 and WRAPS AT PARSE in both engines (fixed);
    # the engines agree with each other and disagree with CPython, which
    # would fail the third-opinion check.
    "int_overflow_unbounded": textwrap.dedent("""\
        def main():
            x = 1
            for _ in range(40):
                x = x * 3
            print(x)
            print(2 ** 100)
            print(3 ** 40)
            print(9223372036854775807 + 1)
            print(2 ** 62 + 2 ** 61)
            y = 9223372036854775807
            print(y * 2 - 1)
            print(1 << 63)
            print(1 << 64)
            print((-9223372036854775807 - 1) // -1)
            print((-9223372036854775807 - 1) % -1)
            print((-9223372036854775807 - 1) >> 64)
            print(9223372036854775807 >> 64)
            print(2 ** 100 > 2 ** 99)
            print(2 ** 100 < 2 ** 99)
            z = (-2) ** 101
            print(z < 0)
            print(5 < z)
            print(min(2 ** 100, 2 ** 99))
            print(max(-2 ** 100, -5))
            # Bitwise `& | ^ ~` on unbounded ints (the compiled path used to
            # run native C on the 'I' box WORD — the limb vector pointer —
            # so `(2 ** 100) & 255` printed the address's low byte, exit 0 —
            # fixed 2026-12-07 by the kind-dispatched
            # mojo_and_word/or_word/xor_word/bnot_word helpers. Python's
            # infinite two's complement: a negative operand is sign-extended
            # forever, and ~x == -x - 1 exactly. Both engines and CPython
            # agree on every shape here.)
            print((2 ** 100) & 255)
            print((2 ** 100) | 1)
            print((2 ** 100) ^ 255)
            print(~(2 ** 64))
            print(~(2 ** 100))
            print(-2 & 255)
            print(-1 | 0)
            print(-1 ^ -1)
            print(~( -(2 ** 64) ))
            print((2 ** 100) & (2 ** 200))
            print((2 ** 100) & (2 ** 100 - 1))
            print(-(2 ** 100) & 255)
            print((2 ** 100) | (2 ** 64) ^ (2 ** 32))
            print((2 ** 100) & -256)
            print((2 ** 100) ^ -1)
            print((2 ** 300) & 12345)
            print(12345 & (2 ** 300))
            print(~(2 ** 100) & 0xFFFF)
            print((2 ** 100) & 0xFF & 0xFF)
            print((2 ** 100) | (2 ** 100))
            print((2 ** 100) ^ (2 ** 100))
            print(~(2 ** 100) == -(2 ** 100) - 1)
    """),

    # A local whose TYPE CHANGES: `p = 2` then `p = "x"` leaves one word slot
    # holding either an int box or a string box. The word arithmetic helpers
    # used to let the string box through as a char POINTER (mojo_box_int on a
    # str reads its data pointer), so `n - p` printed the address / a bogus
    # word instead of raising (fixed in 0640dce58: "string box leaked as char*").
    # Now the helpers dispatch on the operand's kind and raise TypeError for a
    # mismatched operand, and the interpreter and CPython agree. All three
    # engines print `TypeError` for the three caught ops and then the correct
    # values for the legitimate neighbours (repetition, //, %, /, bignum -/+).
    "str_rebound_arith": textwrap.dedent("""\
        def sub(n: Int) -> Int:
            p = 2
            p = "x"
            return n - p

        def add(n: Int) -> Int:
            p = 2
            p = "x"
            return n + p

        def floordiv(n: Int) -> Int:
            p = 2
            p = "x"
            return n // p

        def main():
            for name, fn in [("sub", sub), ("add", add), ("floordiv", floordiv)]:
                try:
                    print(name, fn(10))
                except Exception:
                    print(name, "TypeError")
            # The legitimate neighbours still work:
            print(10 * 3)
            print(10 // 3)
            print(10 % 3)
            print(10 / 4)
            print("ab" + "cd")
            print("ab" * 3)
            print(3 * "ab")
            big = 2 ** 100
            print(big - 1)
            print(big + 1)
            print(big // 3)
            print(big % 7)
    """),
    "set_ior_is_in_place": textwrap.dedent("""\
        def collect(words):
            acc = set()
            for w in words:
                part = set()
                part |= {w, w + "x"}
                acc |= part
            return acc

        def main():
            s = {1, 2}
            alias = s
            s |= {3}
            print(sorted(s), sorted(alias))
            print(s is alias)
            t = {10}
            t |= t
            print(sorted(t))
            print(sorted(collect(["p", "q", "p"])))
            u = set()
            for i in range(6):
                u |= {i % 3}
            print(sorted(u))
    """),

    # The list-ordering machinery compared element WORDS raw, so an 'I' box
    # (unbounded int) ordered by its limb-vector heap address:
    # sorted([2**100, 5, 2**99]) came back in address order, list-form
    # min/max flipped between builds of equivalent programs, and a mixed
    # int/float row promoted box POINTERS to doubles. Fixed 2026-12-07
    # (2637c866f): the sort core dispatches 'I' boxes through the same
    # exact limb comparison the comparison tail gives, numeric-mixed rows
    # compare exactly (promotion decides when the doubles differ, the
    # bigint machinery when it cannot), and the repr reads the list's own
    # row so an in-place .sort() renders the slots where they now are.
    # The interpreter is pure Python and was already right; CPython is the
    # third opinion on every row.
    "bignum_list_ordering": textwrap.dedent("""\
        def main():
            print(sorted([2 ** 100, 5, 2 ** 99]))
            xs = [2 ** 100, 5, 2 ** 99]
            xs.sort()
            print(xs)
            print(sorted([2 ** 100, 5, 2 ** 99], reverse=True))
            print(min([2 ** 100, 2 ** 99]))
            print(max([2 ** 100, 2 ** 99]))
            print(sorted([5, 3, 1]))
            print(sorted([-2 ** 100, 5, 2 ** 99]))
            print(max([2 ** 100, 0.5]))
            print(min([2 ** 100, 0.5]))
            print(sorted([2 ** 100, 2.5, 3]))
            print(max([-(2 ** 60 + 1), -2.0 ** 60]))
            print(max([2 ** 100, 2 ** 100]))
            print(min(2 ** 100, 2 ** 99))
            print(max(-2 ** 100, -5))
            print(sorted([(2 ** 100, 'a'), (5, 'b'), (2 ** 100, 'c')],
                       key=lambda p: p[0]))
            print(sorted([1, 2, 3], key=lambda x: x * 2 ** 100))
            print(sorted([[2 ** 100, 1], [5, 2]]))
            print(min([5, 3, 1]), max([5, 3, 1]))
            print(sorted(['b', 'a', 'c']))
            print(sorted([2.5, 1.5, 0.5]))
    """),
    # The 2026-12-07 coercion-site sweep, fixed 2026-12-08:
    # `chr` had no bound check at all in the compiled path (a bignum argument's
    # box POINTER was truncated to a byte, exit 0, so `except ValueError`
    # never ran) and `int(float)` saturated past ±2^63 instead of answering the
    # double's exact value. The interpreter was always right; CPython is the
    # third opinion on every row. `chr(0)` is read back through `ord` because a
    # NUL cannot be printed through the C string path.
    "bignum_coercion_sites": textwrap.dedent("""\
        def main():
            print(chr(65))
            print(ord(chr(0)))
            try:
                print(chr(2 ** 100))
            except ValueError:
                print("huge ValueError")
            try:
                print(chr(-5))
            except ValueError:
                print("negative ValueError")
            print(int(2.7), int(-2.7))
            print(int(1e30))
            print(int(1e300))
            print(int(-1e300))
            try:
                print(int(float("inf")))
            except OverflowError:
                print("inf OverflowError")
            try:
                print(int(float("nan")))
            except ValueError:
                print("nan ValueError")
            r = range(2 ** 100)
            print(r[0], r[1])
            print(range(2 ** 100, 2 ** 100 + 5)[0])
            try:
                list(range(2 ** 100))
            except OverflowError:
                print("materialize OverflowError")
    """),
    # `ord` of a str read back out of a mixed tuple is a BOXED word: the
    # compiled path answered the box magic's first byte, 1.
    "ord_of_a_boxed_str": textwrap.dedent("""\
        def lower(parts):
            exprs = []
            for kind, text, conv in parts:
                if kind == 'expr':
                    exprs.append((text, conv))
            for i, (text, conv) in enumerate(exprs):
                print(i, text, repr(conv), str(ord(conv)) if conv else '0')

        def main():
            p = []
            p.append(('lit', 'a', ''))
            p.append(('expr', 'x', ''))
            p.append(('expr', 'x', 'r'))
            lower(p)

        main()
    """),
}


# Corpus programs that CPython can run verbatim, so the compiled path has to
# agree with CPython and not only with the interpreter. Every entry here is
# plain Python 3 — no `var`, no `struct`, no Mojo-only annotation — because
# `python3 X.mojo` has to parse it.
# (`var x: Int = 10` — the corpus's `arithmetic`, `if_else`, `while_loop`,
# `list_ops`, `string_ops` and `fstring` — is Mojo-only syntax and is
# therefore NOT in this list: `python3 X.mojo` cannot parse it, so there is
# no third opinion to ask for. `function_def` is here because PEP 649 makes
# `def add(a: Int, b: Int) -> Int:` a legal Python annotation, so it runs.)
CPYTHON_COMPARABLE = {
    "minimal_main", "function_def", "method_call_result",
    "dict_get_none_guard",
    # `KeyError.args` is `(key,)` and `str(e)` is repr(key) in CPython; this
    # row is the witness that the compiled path spells both as CPython does.
    "keyerror_args_are_the_key",
    # Integer overflow is unbounded on all three (the interpreter's int64
    # wrap was removed — fixed 2026-12-06, pinned by the int_overflow rows
    # in test_interp_oracle / test_runtime_diff); this row is the witness
    # that both engines got it RIGHT, not merely that they agree.
    "int_overflow_unbounded",
    # A type-changing local in word arithmetic: the compiled path must raise
    # TypeError (not compute on the string box's pointer) exactly as the
    # interpreter and CPython do — the third opinion is the witness.
    "str_rebound_arith",
    # List-ordering over bignums (sorted/.sort/reverse/min/max, mixed
    # int/float rows, stability): plain Python, so CPython witnesses all
    # three engines getting it right, not merely agreeing.
    "bignum_list_ordering",
    # chr's bound check, int(float)'s exact bignum answer and the lazy bignum
    # range (r[0]/r[1] answer, list(range(2**100)) refuses): plain Python, so
    # CPython witnesses that the compiled path is RIGHT and not merely
    # agreeing with the interpreter.
    "bignum_coercion_sites",
    # Int-key spelling in a repr: both engines and CPython agree on these shapes.
    "dict_int_key_spelling_repr_matches_cpython",
    # Both engines answered these the SAME wrong way before the for-target
    # fix, so an engine-vs-engine diff was clean while both printed `1` where
    # CPython prints `(1,)`. The third opinion is the only thing that could
    # have seen it.
    "for_target_one_tuple_vs_paren_name",
    "for_target_one_tuple_dict_and_nested",
    "for_target_starred_rest",
    # …and the dict-KEY shape above it: the compiled path used to REFUSE it
    # rather than disagree with the interpreter, and a refusal here scores
    # JIT-COMPILE-FAILED, which the summary counts and does NOT fail on — so
    # without CPython in the comparison the case could have stayed a green
    # non-check.
    "for_target_starred_rest_over_a_dict",
    # …and the STARLESS shape beside it, for the same third-opinion reason
    # turned the other way: the two engines could be made to agree here by
    # binding the whole key in the INTERPRETER too, which is what the compiled
    # path did before the fix. That would leave this file green on a lowering
    # CPython refuses outright, so the only witness that raising is the right
    # answer (and not merely agreement) is CPython's own run.
    "for_target_starless_pair_over_a_dict_key",
    "for_target_starless_pair_over_a_dict_key_split",
    "comprehension_starred_rest",
    "comprehension_target_shadows_an_enclosing_local",
    "comprehension_target_does_not_shadow_a_module_constant",
    "comprehension_target_does_not_outlive_its_own_loop",
    "comprehension_result_elem_type_across_a_branch",
    "dict_repr_zero_value_is_not_the_none_sentinel",
    # A row-less list side of `+` keeps its 0 slots as integers. The compiled
    # path used to inherit the other side's kind for them (`[0] + [None]` ->
    # `[None, None]`); plain Python, so CPython witnesses all three engines
    # getting it right, not merely the two of them agreeing.
    "list_concat_rowless_side_keeps_zero_slots",
    "dict_items_reads_each_slot_kind",
    "getattr_default_on_a_miss",
    # An erased receiver is a PARAMETER with no annotation (a local keeps the
    # type its initializer gave it, which is why `method_call_result` above
    # never came near this); the only witness that the word the getattr
    # dispatch hands back is a callable and not a raw int is CPython's own run
    # of the same text.
    "bound_method_value_on_an_untyped_receiver",
    "dynamic_getattr_of_a_method",
    "dict_update_preserves_insertion_order",
    "string_body_that_starts_with_a_prefix",
    # `!a` has to agree with CPython, not merely with the interpreter: ascii()
    # and repr() differ on non-ASCII, so engine-vs-engine alone could have
    # been satisfied by making both engines wrong the same way.
    "fstring_ascii_conversion",
    # The interpreter yielded characters where the compiled path yielded ints;
    # only CPython can say which is right, and it says ints.
    "bytes_iterates_as_ints",
}


def report(status: str, name: str, detail: str) -> None:
    """Print one program's result line, mirroring test_ab_native's style."""
    if status == 'PASS':
        print(f"  PASS  {name}")
    else:
        print(f"  {status}  {name}")
        print(f"         {detail}")


def run_program_source(name: str, source: str) -> str:
    """Write an inline program to a temp file and diff it."""
    with tempfile.TemporaryDirectory() as td:
        fpath = os.path.join(td, f"{name}.mojo")
        with open(fpath, 'w') as f:
            f.write(source)
        status, detail = diff_program(fpath, cpython=name in
                                      CPYTHON_COMPARABLE)
        report(status, name, detail)
        return status


def run_file(path: str) -> str:
    """Diff a .mojo file from disk."""
    name = os.path.splitext(os.path.basename(path))[0]
    status, detail = diff_program(path)
    report(status, name, detail)
    return status


def main():
    print("=" * 60)
    print("RUNTIME DIFF — interpreter (fire.py run) vs JIT (fire.py --jit)")
    print("=" * 60)
    print()

    counts = {'PASS': 0, 'FAIL': 0, 'JIT-COMPILE-FAILED': 0, 'TIMEOUT': 0, 'ERROR': 0}

    if len(sys.argv) > 2 and sys.argv[1] == '--case':
        unknown = [n for n in sys.argv[2:] if n not in BUILTIN_PROGRAMS]
        if unknown:
            print("no such built-in case: " + ", ".join(unknown), file=sys.stderr)
            sys.exit(2)
        for name in sys.argv[2:]:
            counts[run_program_source(name, BUILTIN_PROGRAMS[name])] += 1
    elif len(sys.argv) > 1:
        for path in sys.argv[1:]:
            counts[run_file(path)] += 1
    else:
        for name, source in BUILTIN_PROGRAMS.items():
            counts[run_program_source(name, source)] += 1

    print()
    summary = (f"Results: {counts['PASS']} passed, {counts['FAIL']} failed, "
               f"{counts['JIT-COMPILE-FAILED']} jit-compile-failed, "
               f"{counts['TIMEOUT']} timed out, {counts['ERROR']} errors")
    print(summary)
    sys.exit(0 if counts['FAIL'] == 0 else 1)


if __name__ == '__main__':
    main()
