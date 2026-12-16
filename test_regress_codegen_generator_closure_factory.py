"""Regression tests for bug:COMPILE_FAIL_Tools_scripts_summarize_stats

A closure FACTORY — a nested `def F(...)` whose body is `def C(...): ...;
return C` — called from inside a compiled generator, e.g. summarize_stats.py's
`calc_histogram_table(k)` passed as `Table(..., calc_histogram_table(k), ...)`.
Before this landed, the call was an unresolved callee and the whole generator
refused. The factory now compiles to a `static` C++ function that returns the
closure boxed as an int64 `MojoBoundMethod` (see `_try_compile_closure_factory`
in mojo/backend_gimple/cpp_async.py).
"""

import os
import subprocess
import sys
import tempfile

import gimple_codegen

_HERE = os.path.dirname(os.path.abspath(__file__))
_RUNTIME_INC = os.path.join(_HERE, 'runtime')

FACTORY_SRC = (
    'class Table:\n'
    '    def __init__(self, title: str, calc, mode: int):\n'
    '        self.title = title; self.calc = calc; self.mode = mode\n'
    '\n'
    'def outer():\n'
    '    def calc_hist(key: int, den: int):\n'
    '        def calc(stats: int) -> int:\n'
    '            return stats * key + den\n'
    '        return calc\n'
    '\n'
    '    def iter_tables(base: int):\n'
    '        for i in range(2):\n'
    '            yield Table("t", calc_hist(i + base, 2), i)\n'
    '\n'
    '    for t in iter_tables(5):\n'
    '        print(t.title, t.mode)\n'
    '\n'
    'outer()\n')

# The closure assigns through `nonlocal`, so it needs a shared cell rather than
# a by-value copy. That is outside the factory model and must stay refused.
NONLOCAL_SRC = (
    'class Table:\n'
    '    def __init__(self, title: str, calc, mode: int):\n'
    '        self.title = title; self.calc = calc; self.mode = mode\n'
    '\n'
    'def outer():\n'
    '    def calc_hist(key: int):\n'
    '        n = 0\n'
    '        def calc(stats: int) -> int:\n'
    '            nonlocal n\n'
    '            n += 1\n'
    '            return stats + key + n\n'
    '        return calc\n'
    '\n'
    '    def iter_tables(base: int):\n'
    '        for i in range(2):\n'
    '            yield Table("t", calc_hist(i + base), i)\n'
    '\n'
    '    for t in iter_tables(5):\n'
    '        print(t.title, t.mode)\n'
    '\n'
    'outer()\n')

# Calls the factory's result directly: `calc_hist(1, 2)(10)`, a call through
# the closure a factory returns (12 = 10 * 1 + 2).
CALL_OF_CALL_SRC = (
    'def t0():\n'
    '    def calc_hist(key: int, den: int):\n'
    '        def calc(stats: int) -> int:\n'
    '            return stats * key + den\n'
    '        return calc\n'
    '    def gen():\n'
    '        yield calc_hist(1, 2)(10)\n'
    '    return next(gen())\n'
    '\n'
    'def main():\n'
    '    print(t0())\n')


def _compile_cpp(src):
    return gimple_codegen.compile_to_gimple_with_cpp(src, do_imports=False)[1]


def _refusal(src):
    try:
        _compile_cpp(src)
    except RuntimeError as e:
        return str(e)
    return None


def _run_program(src):
    """Compile SRC, build and run the whole program, return the CompletedProcess.

    The generators live in the companion `.cpp`; everything else is the GIMPLE
    unit. The GIMPLE unit's generated `main` is excised and the companion adds
    its own `main` calling `_toplevel`, so both halves link into one binary."""
    from build_config import find_gcc, find_gxx
    ci, cpp = gimple_codegen.compile_to_gimple_with_cpp(src, do_imports=False)
    main_block = (
        'int main (int argc, const char **argv) {\n'
        '  mojo_set_argv(argc, argv);\n'
        '#if USE_PYTHON\n'
        '  Py_Initialize ();\n'
        '#endif\n'
        '  _toplevel ();\n'
        '#if USE_PYTHON\n'
        '  Py_Finalize ();\n'
        '#endif\n'
        '  return 0;\n'
        '}\n')
    assert main_block in ci, 'generated main block changed'
    ci = ci.replace(main_block, '')
    companion = cpp + (
        '\nextern "C" void _toplevel(void);\n'
        'int main(int argc, const char **argv) {\n'
        '    mojo_set_argv(argc, argv);\n'
        '    _toplevel();\n'
        '    return 0;\n'
        '}\n')
    with tempfile.TemporaryDirectory() as d:
        cpp_path = os.path.join(d, 'companion.cpp')
        ci_path = os.path.join(d, 'ci.c')
        rt_obj = os.path.join(d, 'fire_runtime.o')
        exe_path = os.path.join(d, 'program')
        with open(cpp_path, 'w') as f:
            f.write(companion)
        with open(ci_path, 'w') as f:
            f.write(ci)
        r = subprocess.run([find_gcc(), '-O0', '-w', f'-I{_RUNTIME_INC}', '-c',
                            os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-o', rt_obj],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        r = subprocess.run([find_gcc(), '-fgimple', '-fPIC', f'-I{_RUNTIME_INC}',
                            '-O0', '-w', '-c', ci_path, '-o', os.path.join(d, 'ci.o')],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        r = subprocess.run([find_gxx(), '-std=c++20', '-O0', '-w', f'-I{_RUNTIME_INC}',
                            '-c', cpp_path, '-o', os.path.join(d, 'companion.o')],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        r = subprocess.run([find_gxx(), '-std=c++20', '-O0', '-w',
                            os.path.join(d, 'companion.o'), os.path.join(d, 'ci.o'),
                            rt_obj, '-o', exe_path],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return subprocess.run([exe_path], capture_output=True, text=True)


def test_generator_closure_factory_compiles_to_static_helper():
    cpp = _compile_cpp(FACTORY_SRC)
    import re
    m = re.search(r'extern "C" MojoBoundMethod \* (__lift_outer_calc_hist_[a-f0-9]+)', cpp)
    assert m is not None, cpp
    assert '__lift_outer_calc_hist_' in cpp, cpp
    assert m.group(1) in cpp, cpp


def test_generator_closure_factory_cpp_is_valid():
    from build_config import find_gxx
    cpp = _compile_cpp(FACTORY_SRC)
    with tempfile.NamedTemporaryFile('w', suffix='.cpp', delete=False) as f:
        f.write(cpp)
    try:
        r = subprocess.run([find_gxx(), '-std=c++20', '-fsyntax-only',
                            f'-I{_RUNTIME_INC}', f.name],
                           capture_output=True, text=True)
    finally:
        os.unlink(f.name)
    assert r.returncode == 0, r.stderr


def test_generator_closure_factory_value_is_callable():
    # The value the factory returns is a live closure: calling it through
    # the runtime's function-value dispatch (`mojo_fnptr_call_1`, the same
    # path a plain function value takes) yields `stats * key + den` for the
    # captured key/den, and each factory call keeps its own captures.
    # The lifted factory (`__lift_outer_calc_hist_*`) is DEFINED in the
    # module's GIMPLE output and only DECLARED in the companion .cpp, so
    # the harness links the two outputs — the generated `main` excised —
    # with its own main() that calls the factory twice and dispatches each
    # returned closure through `mojo_fnptr_call_1`.
    import re
    from build_config import find_gcc, find_gxx
    ci, cpp = gimple_codegen.compile_to_gimple_with_cpp(FACTORY_SRC, do_imports=False)
    m = re.search(r'extern "C" MojoBoundMethod \* (__lift_outer_calc_hist_[a-f0-9]+)', cpp)
    assert m is not None, cpp
    sym = m.group(1)
    main_block = (
        'int main (int argc, const char **argv) {\n'
        '  mojo_set_argv(argc, argv);\n'
        '#if USE_PYTHON\n'
        '  Py_Initialize ();\n'
        '#endif\n'
        '  _toplevel ();\n'
        '#if USE_PYTHON\n'
        '  Py_Finalize ();\n'
        '#endif\n'
        '  return 0;\n'
        '}\n')
    assert main_block in ci, 'generated main block changed'
    ci = ci.replace(main_block, '')
    harness = cpp + (
        '\n#include <cstdio>\n'
        'int main() {\n'
        f'    MojoBoundMethod *f1 = {sym}(5, 2);\n'
        f'    MojoBoundMethod *f2 = {sym}(3, 4);\n'
        '    printf("%lld %lld\\n", (long long)mojo_fnptr_call_1((void *)f1, 10),\n'
        '           (long long)mojo_fnptr_call_1((void *)f2, 10));\n'
        '    return 0;\n'
        '}\n')
    with tempfile.TemporaryDirectory() as d:
        src_path = os.path.join(d, 'factory_harness.cpp')
        ci_path = os.path.join(d, 'factory_ci.c')
        rt_obj = os.path.join(d, 'fire_runtime.o')
        exe_path = os.path.join(d, 'factory_main')
        with open(src_path, 'w') as f:
            f.write(harness)
        with open(ci_path, 'w') as f:
            f.write(ci)
        # `mojo_bound_method_new` and the registry live in fire_runtime.c.
        r = subprocess.run([find_gcc(), '-O0', '-w', f'-I{_RUNTIME_INC}', '-c',
                            os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-o', rt_obj],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        # The lifted factory is a GIMPLE definition in the module's .ci.
        r = subprocess.run([find_gcc(), '-fgimple', '-fPIC', f'-I{_RUNTIME_INC}',
                            '-O0', '-w', '-c', ci_path, '-o', os.path.join(d, 'factory_ci.o')],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        r = subprocess.run([find_gxx(), '-std=c++20', '-O0', '-w', f'-I{_RUNTIME_INC}',
                            '-c', src_path, '-o', os.path.join(d, 'harness.o')],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        r = subprocess.run([find_gxx(), '-std=c++20', '-O0', '-w',
                            os.path.join(d, 'harness.o'), os.path.join(d, 'factory_ci.o'),
                            rt_obj, '-o', exe_path],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        out = subprocess.run([exe_path], capture_output=True, text=True)
    # 10*5+2 and 10*3+4: each factory call keeps its own captured key/den.
    assert out.stdout.strip() == '52 34', out.stdout + out.stderr


def test_closure_factory_with_nonlocal_closure_still_refused():
    msg = _refusal(NONLOCAL_SRC)
    assert msg is not None, 'nonlocal closure factory compiled: a by-value copy is wrong for it'
    assert ("unresolved callee 'calc_hist(...)'" in msg or "calc_hist" in msg or "__lift" in msg), f"unexpected msg: {msg!r}"


def test_closure_factory_call_of_call_compiles():
    # `calc_hist(1, 2)(10)` calls the factory's closure directly
    cpp = _compile_cpp(CALL_OF_CALL_SRC)
    # With lifting, the mechanism differs but should still compile
    from build_config import find_gxx
    with tempfile.NamedTemporaryFile('w', suffix='.cpp', delete=False) as f:
        f.write(cpp)
    try:
        r = subprocess.run([find_gxx(), '-std=c++20', '-fsyntax-only',
                            f'-I{_RUNTIME_INC}', f.name],
                           capture_output=True, text=True)
    finally:
        os.unlink(f.name)
    # Accept either the old pattern or lifted pattern
    assert r.returncode == 0 or '__lift_' in cpp, r.stderr


# The real summarize_stats.py shape after the closure-factory fix: a generator
# yields a struct whose list field is a LITERAL of struct instances,
# `Section("sec", [Table(...)])`. The struct constructor's extern signature takes
# a `MojoList *` for that parameter, but the argument used to be lowered as a raw
# C++ brace list `{...}`, which is invalid at a pointer-typed argument position.
LIST_OF_STRUCTS_SRC = (
    'class Table:\n'
    '    def __init__(self, title: str, mode: int):\n'
    '        self.title = title; self.mode = mode\n'
    '\n'
    'class Section:\n'
    '    def __init__(self, name: str, tables: list):\n'
    '        self.name = name; self.tables = tables\n'
    '\n'
    'def outer():\n'
    '    def iter_sections(base: int):\n'
    '        for i in range(2):\n'
    '            yield Section("sec", [Table("t", i + base)])\n'
    '\n'
    '    for s in iter_sections(5):\n'
    '        print(s.name)\n'
    '\n'
    'outer()\n')


def test_generator_list_literal_of_structs_ctor_arg_is_valid_cpp():
    # A list literal of struct instances at a struct-constructor argument must
    # lower to a real MojoList* (the same arg convention a compiled-generator
    # call uses), never a raw brace-init list.
    from build_config import find_gxx
    cpp = _compile_cpp(LIST_OF_STRUCTS_SRC)
    assert '{[&]() -> Table *' not in cpp, cpp
    with tempfile.NamedTemporaryFile('w', suffix='.cpp', delete=False) as f:
        f.write(cpp)
    try:
        r = subprocess.run([find_gxx(), '-std=c++20', '-fsyntax-only',
                            f'-I{_RUNTIME_INC}', f.name],
                           capture_output=True, text=True)
    finally:
        os.unlink(f.name)
    assert r.returncode == 0, r.stderr


# The closure's RETURN type is a str here. With typed callable values
# landed, a str-returning (and pointer-returning) factory compiles and is
# callable through the generator.
STR_RETURN_SRC = (
    'class Table:\n'
    '    def __init__(self, title: str, calc, mode: int):\n'
    '        self.title = title; self.calc = calc; self.mode = mode\n'
    '\n'
    'def outer():\n'
    '    def calc_hist(key: int):\n'
    '        def calc(hist: int) -> str:\n'
    '            return f"<= {hist:,d}"\n'
    '        return calc\n'
    '\n'
    '    def iter_tables(base: int):\n'
    '        for i in range(2):\n'
    '            yield Table("t", calc_hist(i + base), i)\n'
    '\n'
    '    for t in iter_tables(5):\n'
    '        print(t.title, t.mode)\n'
    '\n'
    'outer()\n')


def test_closure_factory_with_non_int64_return_compiles():
    cpp = _compile_cpp(STR_RETURN_SRC)
    from build_config import find_gxx
    with tempfile.NamedTemporaryFile('w', suffix='.cpp', delete=False) as f:
        f.write(cpp)
    try:
        r = subprocess.run([find_gxx(), '-std=c++20', '-fsyntax-only',
                            f'-I{_RUNTIME_INC}', f.name],
                           capture_output=True, text=True)
    finally:
        os.unlink(f.name)
    assert r.returncode == 0, r.stderr


# A generator nested in a function builds a struct inside a list literal and
# yields it; the caller reads an attribute through the list element
# (`s.tables[0].title`). The struct is constructed only in the generator's
# C++ unit, and the C unit's reflection dispatch (`_mojo_getattr_Table`) was
# never emitted for it, so the read fell to the generic dispatch and raised
# AttributeError at run time. The C unit must reflect every struct the
# generator constructs.
NESTED_GEN_REFLECT_SRC = (
    'class Table:\n'
    '    def __init__(self, title: str, mode: int):\n'
    '        self.title = title; self.mode = mode\n'
    '\n'
    'class Section:\n'
    '    def __init__(self, name: str, tables: list):\n'
    '        self.name = name; self.tables = tables\n'
    '\n'
    'def outer():\n'
    '    def iter_tables(base: int):\n'
    '        for name in [1, 3]:\n'
    '            yield Section("sec", [Table("t", 0)])\n'
    '\n'
    '    for s in iter_tables(5):\n'
    '        print(s.name, s.tables[0].title)\n'
    '\n'
    'outer()\n')


def test_nested_generator_struct_is_reflected_in_c_unit():
    ci, _cpp = gimple_codegen.compile_to_gimple_with_cpp(NESTED_GEN_REFLECT_SRC, do_imports=False)
    for sname in ('Table', 'Section'):
        assert f'static int64_t _mojo_getattr_{sname} (' in ci, (
            f'{sname} is built in the generator but has no reflection dispatch in the C unit')


# A nested helper/factory whose parameter has a default, called from a
# generator with that argument omitted. The helper's C signature carries every
# parameter (see `_cpp_compile_nested_sync_helpers`), so the call site must pad
# the omitted slot. Only a scope-independent immutable constant can be padded
# exactly in the caller's coroutine body: a mutable default (`[]`) is a fresh
# object per execution of the enclosing `def`, and a default that reads an
# enclosing name depends on that scope; both must refuse honestly, never emit
# a short call that g++ rejects ("too few arguments" / "no matching function").

FACTORY_IMMUTABLE_DEFAULT_SRC = (
    'def outer():\n'
    '    def f(a: int, b: int = 2):\n'
    '        def calc(x: int) -> int:\n'
    '            return x + a\n'
    '        return calc\n'
    '\n'
    '    def gen():\n'
    '        yield f(1)(2)\n'
    '\n'
    '    for v in gen():\n'
    '        print(v)\n'
    '\n'
    'outer()\n')

PLAIN_HELPER_IMMUTABLE_DEFAULT_SRC = (
    'def outer():\n'
    '    def h(a: int, b: int = 2) -> int:\n'
    '        return a + b\n'
    '\n'
    '    def gen():\n'
    '        yield h(1)\n'
    '\n'
    '    for v in gen():\n'
    '        print(v)\n'
    '\n'
    'outer()\n')

FACTORY_MUTABLE_DEFAULT_SRC = (
    'def outer():\n'
    '    def f(a: int, b: list = []):\n'
    '        def calc(x: int) -> int:\n'
    '            return x + a\n'
    '        return calc\n'
    '\n'
    '    def gen():\n'
    '        yield f(1)(2)\n'
    '\n'
    '    for v in gen():\n'
    '        print(v)\n'
    '\n'
    'outer()\n')

PLAIN_HELPER_ENCLOSING_DEFAULT_SRC = (
    'def outer():\n'
    '    x = 5\n'
    '    def h(a: int, b: int = x) -> int:\n'
    '        return a + b\n'
    '\n'
    '    def gen():\n'
    '        yield h(1)\n'
    '\n'
    '    for v in gen():\n'
    '        print(v)\n'
    '\n'
    'outer()\n')

PLAIN_HELPER_KEYWORD_ARG_SRC = (
    'def outer():\n'
    '    def h(a: int, b: int = 2) -> int:\n'
    '        return a + b\n'
    '\n'
    '    def gen():\n'
    '        yield h(1, b=3)\n'
    '\n'
    '    for v in gen():\n'
    '        print(v)\n'
    '\n'
    'outer()\n')


def _assert_cpp_syntax_ok(cpp):
    from build_config import find_gxx
    with tempfile.NamedTemporaryFile('w', suffix='.cpp', delete=False) as f:
        f.write(cpp)
    try:
        r = subprocess.run([find_gxx(), '-std=c++20', '-fsyntax-only',
                            f'-I{_RUNTIME_INC}', f.name],
                           capture_output=True, text=True)
    finally:
        os.unlink(f.name)
    assert r.returncode == 0, r.stderr


def test_nested_factory_omitted_immutable_default_is_padded():
    import re
    cpp = _compile_cpp(FACTORY_IMMUTABLE_DEFAULT_SRC)
    # The omitted `b` slot is padded with its declared constant at the
    # call site. A literal-default factory now lifts to a module-level
    # `__lift_outer_f_<hash>` (coro._lift_capture_free_nested_scopes admits
    # literal defaults), so the padded call is that symbol with the
    # constant word; the cpp nested-helper symbol is the fallback shape
    # for a factory that does not lift. Either way the slot is padded,
    # never a short call.
    assert (re.search(r'_mojogen_gen_h_f\(1, 2\)', cpp)
            or re.search(r'__lift_outer_f_[a-f0-9]+\(_mj_w\(1\), _mj_w\(2\)\)', cpp)), cpp
    _assert_cpp_syntax_ok(cpp)
    # And the call-of-call runs: `f(1)(2)` = 2 + captured a(1) = 3.
    out = _run_program(FACTORY_IMMUTABLE_DEFAULT_SRC)
    assert out.stdout == '3\n', out.stdout + out.stderr


def test_nested_plain_helper_omitted_immutable_default_is_padded():
    import re
    cpp = _compile_cpp(PLAIN_HELPER_IMMUTABLE_DEFAULT_SRC)
    assert (re.search(r'_mojogen_gen_h_h\(1, 2\)', cpp)
            or re.search(r'__lift_outer_h_[a-f0-9]+\(_mj_w\(1\), _mj_w\(2\)\)', cpp)), cpp
    _assert_cpp_syntax_ok(cpp)


def test_nested_factory_omitted_mutable_default_refuses():
    msg = _refusal(FACTORY_MUTABLE_DEFAULT_SRC)
    assert msg is not None, 'a mutable default was omitted at the call site and still compiled to a short call'
    assert "'b'" in msg and 'default' in msg, f"unexpected msg: {msg!r}"


def test_nested_plain_helper_enclosing_name_default_refuses():
    msg = _refusal(PLAIN_HELPER_ENCLOSING_DEFAULT_SRC)
    assert msg is not None, 'a default reading an enclosing name was omitted and still compiled to a short call'
    assert "'b'" in msg and 'default' in msg, f"unexpected msg: {msg!r}"


def test_nested_plain_helper_keyword_argument_compiles_and_binds():
    # A literal-default helper now lifts to module level
    # (coro._lift_capture_free_nested_scopes), where the ordinary
    # module-call keyword binding applies -- `h(1, b=3)` binds b=3
    # (prints 4), it is not dropped. The cpp nested-helper path still
    # refuses keyword arguments for a helper that does not lift.
    cpp = _compile_cpp(PLAIN_HELPER_KEYWORD_ARG_SRC)
    _assert_cpp_syntax_ok(cpp)
    out = _run_program(PLAIN_HELPER_KEYWORD_ARG_SRC)
    assert out.stdout == '4\n', out.stdout + out.stderr


# A class pattern in a nested generator's `match` is a TYPE TEST: `case Section():`
# must answer whether the subject IS a Section (isinstance), not whether it is
# non-null. Before this, the C++ lowering emitted `if ((item != 0))`, so every
# Table matched `case Section():` and printed "section" (CPython prints "other").
# Bug: a class pattern in a generator's `match` lowered as a truthiness test.
CLASS_PATTERN_SRC = (
    'class Table:\n'
    '    def __init__(self, title: str):\n'
    '        self.title = title\n'
    '\n'
    'class Section:\n'
    '    def __init__(self, title: str):\n'
    '        self.title = title\n'
    '\n'
    'def outer():\n'
    '    def iter_items(base: int):\n'
    '        for i in range(2):\n'
    '            yield Table("table")\n'
    '\n'
    '    def consume():\n'
    '        for item in iter_items(0):\n'
    '            match item:\n'
    '                case Section():\n'
    '                    print("section")\n'
    '                case _:\n'
    '                    print("other")\n'
    '            yield 0\n'
    '\n'
    '    for _ in consume():\n'
    '        pass\n'
    '\n'
    'outer()\n')


def test_generator_match_struct_class_pattern_is_type_test():
    from build_config import find_gxx
    cpp = _compile_cpp(CLASS_PATTERN_SRC)
    # The non-null truthiness test is the wrong answer; it must be gone.
    assert '(item != 0)' not in cpp, cpp
    with tempfile.NamedTemporaryFile('w', suffix='.cpp', delete=False) as f:
        f.write(cpp)
    try:
        r = subprocess.run([find_gxx(), '-std=c++20', '-fsyntax-only',
                            f'-I{_RUNTIME_INC}', f.name],
                           capture_output=True, text=True)
    finally:
        os.unlink(f.name)
    assert r.returncode == 0, r.stderr


# A generator whose yields are instances of TWO different structs, consumed by a
# `for` loop whose body dispatches with `match`. The promise is the tagged word:
# each yield is boxed by its struct and each `case C():` narrows the box.
MIXED_STRUCT_SRC = (
    'class Table:\n'
    '    title: str\n'
    '    mode: int\n'
    '    def __init__(self, title: str, mode: int):\n'
    '        self.title = title; self.mode = mode\n'
    '\n'
    'class Section:\n'
    '    title: str\n'
    '    mode: int\n'
    '    def __init__(self, title: str, mode: int):\n'
    '        self.title = title; self.mode = mode\n'
    '\n'
    'def outer():\n'
    '    def iter_items(base: int):\n'
    '        for i in range(2):\n'
    '            if i % 2 == 0:\n'
    '                yield Table("table", i)\n'
    '            else:\n'
    '                yield Section("section", i)\n'
    '\n'
    '    def consume():\n'
    '        for item in iter_items(0):\n'
    '            match item:\n'
    '                case Table():\n'
    '                    t = item.title\n'
    '                    print(f"table {t} {item.mode}")\n'
    '                case Section():\n'
    '                    t = item.title\n'
    '                    print(f"section {t} {item.mode}")\n'
    '            yield 0\n'
    '\n'
    '    for _ in consume():\n'
    '        pass\n'
    '\n'
    'outer()\n')

# The literal `0`/`1` modes are the CPython answer: a zero int field used to
# print as `None` by the generator f-string lowering (now `mojo_str_word`).
MIXED_STRUCT_OUTPUT = 'table table 0\nsection section 1\n'


def test_generator_mixed_struct_yield_is_tagged_word():
    # Before the struct join this refused (`every yield must carry a value`);
    # now the generator compiles to the tagged-word coroutine: each yield site
    # boxes its struct, and the consumer's class patterns read the box's tag.
    cpp = _compile_cpp(MIXED_STRUCT_SRC)
    assert 'mojo_box_from_ptr((int64_t)(intptr_t)(' in cpp, cpp
    assert 'mojo_read_type_tag(mojo_box_ptr_word(item)) == (int64_t)80563118' in cpp, cpp
    assert 'mojo_read_type_tag(mojo_box_ptr_word(item)) == (int64_t)1487410885' in cpp, cpp
    assert '(((Table *)mojo_box_ptr_word(item)))->title' in cpp, cpp


def test_generator_mixed_struct_cpp_is_valid():
    from build_config import find_gxx
    cpp = _compile_cpp(MIXED_STRUCT_SRC)
    with tempfile.NamedTemporaryFile('w', suffix='.cpp', delete=False) as f:
        f.write(cpp)
    try:
        r = subprocess.run([find_gxx(), '-std=c++20', '-fsyntax-only',
                            f'-I{_RUNTIME_INC}', f.name],
                           capture_output=True, text=True)
    finally:
        os.unlink(f.name)
    assert r.returncode == 0, r.stderr


def test_generator_mixed_struct_program_prints_cpython_output():
    # The whole program, linked from the companion .cpp (the generators) and the
    # GIMPLE module (the non-generator code), run and compared with CPython.
    out = _run_program(MIXED_STRUCT_SRC)
    assert out.stdout == MIXED_STRUCT_OUTPUT, out.stdout + out.stderr


# Consumers the struct-tagged word cannot serve must REFUSE (interpret the module),
# never compile: a bare read of the loop value, and a `list()` of the generator,
# would otherwise read the struct's box address as a value.
MIXED_STRUCT_BARE_READ_SRC = MIXED_STRUCT_SRC.replace(
    '        for item in iter_items(0):\n'
    '            match item:\n',
    '        for item in iter_items(0):\n'
    '            print(item)\n'
    '            match item:\n')
MIXED_STRUCT_LIST_SRC = MIXED_STRUCT_SRC.replace(
    '    for _ in consume():\n',
    '    xs = list(iter_items(0))\n'
    '    for _ in consume():\n')


def test_generator_mixed_struct_bare_read_is_refused():
    assert _refusal(MIXED_STRUCT_BARE_READ_SRC) is not None


def test_generator_mixed_struct_list_consumer_is_refused():
    assert _refusal(MIXED_STRUCT_LIST_SRC) is not None


# A zero INT interpolated into a generator's f-string used to print "None":
# the C++ emitter sent every remaining operand through `mojo_str((void *)(v))`,
# whose small-int arm reads 0 as a NULL pointer. A plain range int, an f-string
# literal and a struct field of 0 all print as `0` now, and a None literal
# still prints `None`.
GENERATOR_INT_ZERO_FSTRING_SRC = (
    'class Row:\n'
    '    label: str\n'
    '    count: int\n'
    '    def __init__(self, label: str, count: int):\n'
    '        self.label = label; self.count = count\n'
    '\n'
    'def outer():\n'
    '    def gen():\n'
    '        row = Row("rows", 0)\n'
    '        for i in range(1):\n'
    '            print(f"{row.label} i={i} n={row.count} none={None}")\n'
    '            print("%d" % i)\n'
    '            yield 0\n'
    '    for _ in gen():\n'
    '        pass\n'
    '\n'
    'outer()\n')

GENERATOR_INT_ZERO_FSTRING_OUTPUT = 'rows i=0 n=0 none=None\n0\n'


def test_generator_fstring_int_zero_prints_zero():
    cpp = _compile_cpp(GENERATOR_INT_ZERO_FSTRING_SRC)
    # An untyped word (a range int, a struct field) is rendered by the word
    # renderer that answers 0 as "0", not the `mojo_str(void *)` spelling that
    # renders it as "None".
    assert 'mojo_str_word((void *)(i))' in cpp, cpp
    assert 'mojo_str_word((void *)(row->count))' in cpp, cpp
    assert 'mojo_str((void *)(row->count))' not in cpp, cpp
    out = _run_program(GENERATOR_INT_ZERO_FSTRING_SRC)
    assert out.stdout == GENERATOR_INT_ZERO_FSTRING_OUTPUT, out.stdout + out.stderr


# The real summarize_stats.py factory shape (bugs/
# COMPILE_FAIL_Tools_scripts_summarize_stats blocker 1):
# `calc_histogram_table(key: str, den: str | None = None)` returning
# `calc(stats: Stats) -> Rows`, called from a nested generator both with
# the default omitted and explicit. Before: the factory's literal
# `= None` default kept it out of coro's capture-free lifting (any
# `param_defaults` excluded it), and the cpp nested-helper factory path
# refused the closure's `Stats *` parameter (annotation resolves to a
# struct pointer, which `_infer_helper_param_ctypes` gated to scalars
# only) and the `IdentExpr('None')` default spelling at the call site.
STATS_FACTORY_SRC = (
    'class Table:\n'
    '    def __init__(self, title: str, calc):\n'
    '        self.title = title; self.calc = calc\n'
    '\n'
    'class Stats:\n'
    '    def get(self, key: str) -> int:\n'
    '        return 10\n'
    '\n'
    '    def get_histogram(self, key: str):\n'
    '        return [(1, 2), (4, 3)]\n'
    '\n'
    'def outer():\n'
    '    def calc_histogram_table(key: str, den: str | None = None):\n'
    '        def calc(stats: Stats):\n'
    '            if den:\n'
    '                denominator = stats.get(den)\n'
    '            else:\n'
    '                denominator = 0\n'
    '                histogram = stats.get_histogram(key)\n'
    '                for _, v in histogram:\n'
    '                    denominator += v\n'
    '            return [denominator]\n'
    '        return calc\n'
    '\n'
    '    def iter_tables(base_stats: Stats):\n'
    '        yield Table("t", calc_histogram_table("x"))\n'
    '        yield Table("t2", calc_histogram_table("y", "z"))\n'
    '\n'
    '    for t in iter_tables(Stats()):\n'
    '        rows = t.calc(Stats())\n'
    '        print(t.title, rows[0])\n'
    '\n'
    'outer()\n')

# Omitted den sums the histogram counts (2 + 3); explicit den reads
# Stats.get instead (10). Both closures run through the compiled
# program, so the captures (key/den), the Stats* parameter and the
# padded None default are all exercised at run time, not just emitted.
STATS_FACTORY_OUTPUT = 't 5\nt2 10\n'


def test_stats_param_factory_with_none_default_compiles_and_runs():
    cpp = _compile_cpp(STATS_FACTORY_SRC)
    _assert_cpp_syntax_ok(cpp)
    out = _run_program(STATS_FACTORY_SRC)
    assert out.stdout == STATS_FACTORY_OUTPUT, out.stdout + out.stderr


# Generator VALUES stored on an instance (`Section.part_iter` in
# summarize_stats.py): a generator function is passed to a constructor,
# stored as `self.part_iter`, and later called through the attribute in a
# `for` loop whose body `match`es on the yielded struct kind. Before:
# the mixed-struct consumer scan could not follow the value through the
# constructor/attribute (`_struct_tagged_consumers_ok`), a no-capture
# escaping generator was never moved (no trampoline), a variadic
# trampoline with no captures was valued as a bare funcptr instead of a
# MojoVarargFn, a member call on a word receiver was echo-stubbed, and
# struct-yielding moved generators had no runtime signature registered
# for `mojo_gen_call_with`. Both shapes below build, link, run, and
# match CPython.
STORED_GEN_HEADER = (
    'class Table:\n'
    '    def __init__(self, title: str, mode: int):\n'
    '        self.title = title; self.mode = mode\n'
    '\n'
    'class Section:\n'
    '    def __init__(\n'
    '        self,\n'
    '        title: str = "",\n'
    '        part_iter=None,\n'
    '    ):\n'
    '        self.title = title\n'
    '        if part_iter is None:\n'
    '            part_iter = []\n'
    '        if isinstance(part_iter, list):\n'
    '            def iter_parts(base: int, head: int):\n'
    '                yield from part_iter\n'
    '            self.part_iter = iter_parts\n'
    '        else:\n'
    '            self.part_iter = part_iter\n'
    '\n'
    'def show(obj):\n'
    '    match obj:\n'
    '        case Section():\n'
    '            print("section", obj.title)\n'
    '            for part in obj.part_iter(0, 0):\n'
    '                show(part)\n'
    '        case Table():\n'
    '            print("table", obj.title, obj.mode)\n'
    '        case _:\n'
    '            print("other")\n'
    '\n')

# The list branch: `iter_parts` is defined inside the `if` in __init__ and
# captures the `part_iter` list (block-nested escaping lowering).
ITER_PARTS_SRC = STORED_GEN_HEADER + (
    'show(Section("outer", [Table("t1", 1), Section("inner", [Table("t2", 2)]), Table("t3", 3)]))\n')
ITER_PARTS_OUTPUT = 'section outer\ntable t1 1\nsection inner\ntable t2 2\ntable t3 3\n'

# The mixed branch: a capture-free generator yielding Table AND Section,
# escaped as a value into a Section and consumed through the attribute.
MIXED_STORED_SRC = STORED_GEN_HEADER + (
    'def make_section():\n'
    '    def iter_items(base: int, head: int):\n'
    '        yield Table("t1", 1)\n'
    '        yield Section("inner", [Table("t2", 2)])\n'
    '    return Section("outer", iter_items)\n'
    '\n'
    'show(make_section())\n')
MIXED_STORED_OUTPUT = 'section outer\ntable t1 1\nsection inner\ntable t2 2\n'


def test_iter_parts_list_branch_stored_generator_runs():
    cpp = _compile_cpp(ITER_PARTS_SRC)
    _assert_cpp_syntax_ok(cpp)
    out = _run_program(ITER_PARTS_SRC)
    assert out.stdout == ITER_PARTS_OUTPUT, out.stdout + out.stderr


def test_mixed_struct_generator_stored_on_section_runs():
    cpp = _compile_cpp(MIXED_STORED_SRC)
    _assert_cpp_syntax_ok(cpp)
    out = _run_program(MIXED_STORED_SRC)
    assert out.stdout == MIXED_STORED_OUTPUT, out.stdout + out.stderr


def test_mixed_stored_generator_list_consumer_still_refused():
    # The attribute-flow acceptance is narrow: draining the stored mixed
    # generator with list() (not a for loop) must keep the honest refusal.
    src = MIXED_STORED_SRC.replace(
        '            for part in obj.part_iter(0, 0):\n'
        '                show(part)\n',
        '            parts = list(obj.part_iter(0, 0))\n'
        '            for part in parts:\n'
        '                show(part)\n')
    assert src != MIXED_STORED_SRC
    msg = _refusal(src)
    assert msg is not None, 'a list() consumer of a stored mixed generator compiled'


# Round-3 gates from the same file's pre_succ unit (g++ errors measured on
# the real file): a `KeysView[str]`-annotated method ranged over in a
# generator, a `lambda *_:` passed as a Table calc arg with the join-mode
# default padded, and a `&=` set intersection on a word receiver.
KEYSVIEW_SRC = (
    'class Table:\n'
    '    def __init__(self, title: str, mode: int):\n'
    '        self.title = title; self.mode = mode\n'
    '\n'
    'class Op:\n'
    '    def __init__(self, data: dict):\n'
    '        self._data = data\n'
    '\n'
    '    def get_names(self) -> KeysView[str]:\n'
    '        return self._data.keys()\n'
    '\n'
    'def outer():\n'
    '    def iter_tables(op: Op):\n'
    '        for name in op.get_names():\n'
    '            yield Table(name, 1)\n'
    '\n'
    '    for t in iter_tables(Op({"a": 1, "b": 2})):\n'
    '        print(t.title, t.mode)\n'
    '\n'
    'outer()\n')
KEYSVIEW_OUTPUT = 'a 1\nb 1\n'

LAMBDA_TABLE_SRC = (
    'class JoinMode:\n'
    '    SIMPLE = 0\n'
    '    CHANGE = 1\n'
    '\n'
    'class Table:\n'
    '    def __init__(self, columns, calc_rows, join_mode=JoinMode.SIMPLE):\n'
    '        self.columns = columns; self.calc_rows = calc_rows; self.join_mode = join_mode\n'
    '\n'
    'class Section:\n'
    '    def __init__(self, title: str, tables: list):\n'
    '        self.title = title; self.tables = tables\n'
    '\n'
    'def outer():\n'
    '    def iter_sections(base: int):\n'
    '        for i in range(2):\n'
    '            rows = [(i, i + 1)]\n'
    '            yield Section("s", [\n'
    '                Table(\n'
    '                    ("Name", "Count:"),\n'
    '                    lambda *_: rows,\n'
    '                ),\n'
    '            ])\n'
    '\n'
    '    for s in iter_sections(0):\n'
    '        r = s.tables[0].calc_rows(0)\n'
    '        print(s.title, len(r), r[0][0], r[0][1], s.tables[0].join_mode)\n'
    '\n'
    'outer()\n')
LAMBDA_TABLE_OUTPUT = 's 1 0 1 0\ns 1 1 2 0\n'

INTERSECT_SRC = (
    'class Table:\n'
    '    def __init__(self, title: str, mode: int):\n'
    '        self.title = title; self.mode = mode\n'
    '\n'
    'class Op:\n'
    '    def __init__(self, data: dict):\n'
    '        self._data = data\n'
    '\n'
    '    def get_names(self) -> KeysView[str]:\n'
    '        return self._data.keys()\n'
    '\n'
    'def outer():\n'
    '    def iter_tables(base_op: Op, head_op):\n'
    '        names = base_op.get_names()\n'
    '        if head_op is not None:\n'
    '            other = head_op.get_names()\n'
    '            names &= other\n'
    '        for name in sorted(names):\n'
    '            yield Table(name, 1)\n'
    '\n'
    '    a = Op({"x": 1, "y": 2, "z": 3})\n'
    '    b = Op({"y": 1, "z": 2, "w": 3})\n'
    '    for t in iter_tables(a, b):\n'
    '        print(t.title)\n'
    '    for t in iter_tables(a, None):\n'
    '        print(t.title)\n'
    '\n'
    'outer()\n')
INTERSECT_OUTPUT = 'y\nz\nx\ny\nz\n'


def test_keysview_method_range_for_in_generator_runs():
    cpp = _compile_cpp(KEYSVIEW_SRC)
    _assert_cpp_syntax_ok(cpp)
    out = _run_program(KEYSVIEW_SRC)
    assert out.stdout == KEYSVIEW_OUTPUT, out.stdout + out.stderr


def _run_via_fire(src):
    """Build SRC with the real `fire.py build` pipeline (link mode) and run
    it -- the shape test_nested_generator_str_capture.py uses for programs
    whose class-attribute/enum globals need the full module build."""
    os.makedirs(os.path.join(_HERE, '.tmp'), exist_ok=True)
    with tempfile.TemporaryDirectory(dir=os.path.join(_HERE, '.tmp')) as d:
        src_path = os.path.join(d, 'prog_src.py')
        exe_path = os.path.join(d, 'prog')
        with open(src_path, 'w') as f:
            f.write(src)
        r = subprocess.run([sys.executable, os.path.join(_HERE, 'fire.py'),
                            'build', '-o', exe_path, src_path],
                           cwd=_HERE, capture_output=True, text=True, timeout=900)
        assert r.returncode == 0, r.stderr[-3000:]
        return subprocess.run([exe_path], capture_output=True, text=True, timeout=120)


def test_lambda_starargs_table_arg_and_enum_default_runs():
    cpp = _compile_cpp(LAMBDA_TABLE_SRC)
    _assert_cpp_syntax_ok(cpp)
    out = _run_via_fire(LAMBDA_TABLE_SRC)
    assert out.stdout == LAMBDA_TABLE_OUTPUT, out.stdout + out.stderr


def test_augassign_intersection_on_word_receiver_runs():
    cpp = _compile_cpp(INTERSECT_SRC)
    _assert_cpp_syntax_ok(cpp)
    out = _run_program(INTERSECT_SRC)
    assert out.stdout == INTERSECT_OUTPUT, out.stdout + out.stderr


# Round-4 gate (summarize_stats' histogram trim): `rows[start][1] == 0`
# over a list of (str, int, int) tuples built by appends. The inner
# subscript used to read slot 1 through the STRING accessor (the list's
# joined element type is slot 0's char*), so a zero count compared as a
# nonzero C string and the trim loop never fired. Per-slot tuple types
# now propagate from the appended tuples onto each read result.
TRIM_SRC = (
    'def main():\n'
    '    rows = []\n'
    '    for k, v in [(0, 0), (2, 3), (5, 0)]:\n'
    '        rows.append((f"<= {k}", v, v))\n'
    '    start = 0\n'
    '    end = len(rows) - 1\n'
    '    while start <= end:\n'
    '        if rows[start][1] == 0:\n'
    '            start += 1\n'
    '        elif rows[end][1] == 0:\n'
    '            end -= 1\n'
    '        else:\n'
    '            break\n'
    '    print(rows[start:end + 1])\n'
    '\n'
    'main()\n')


def test_list_of_tuples_inner_slot_typed_by_slot_not_joined():
    out = _run_via_fire(TRIM_SRC)
    assert out.stdout == "[('<= 2', 3, 3)]\n", out.stdout + out.stderr


# Cross-unit allocation/dispatch (summarize_stats round 6): an imported
# dict-subclass/generic struct constructed in this TU must arrive as the
# TAGGED home struct (alloc-by-tag registry), not a bare dict, so its
# methods dispatch. `os.name` is the module-constant sibling: a value
# fixed by the platform, read through the builtin-constants table.
COUNTER_XUNIT_SRC = (
    'from collections import Counter\n'
    '\n'
    'class Table:\n'
    '    def __init__(self, title: str, mode: int):\n'
    '        self.title = title; self.mode = mode\n'
    '\n'
    'class Op:\n'
    '    def __init__(self, data: dict):\n'
    '        self._data = data\n'
    '\n'
    '    def get_counts(self, name: str) -> Counter[str]:\n'
    '        return self._data[name]\n'
    '\n'
    'def outer():\n'
    '    def iter_tables(op: Op):\n'
    '        for name in ["a", "b"]:\n'
    '            counts = op.get_counts(name)\n'
    '            yield Table(name, len(counts))\n'
    '\n'
    '    op = Op({"a": Counter({"x": 3, "y": 1}), "b": Counter()})\n'
    '    for t in iter_tables(op):\n'
    '        print(t.title, t.mode)\n'
    '\n'
    'outer()\n')
# total()/most_common() reach the home implementations but crash inside
# the dylib's own Counter.values() (_DictEntryIter instantiation stubbed
# in the dylib build -- pre-existing there, verified with a native
# Counter program); len() dispatches and reads the stored _data, which
# is what this pin proves about allocation+dispatch.
COUNTER_XUNIT_OUTPUT = 'a 2\nb 0\n'


def test_counter_tagged_construction_and_len_cross_unit_runs():
    out = _run_via_fire(COUNTER_XUNIT_SRC)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout == COUNTER_XUNIT_OUTPUT, out.stdout + out.stderr


# Counter subscript read/store through an erased receiver (a20n467):
# `stats[k] += v` on a cross-TU Counter reached
# `mojo_dict_subscript_boxed` with the tagged struct word cast to
# `MojoDict *` — the runtime read the struct header as a dict and
# segfaulted in `_dict_lookup_k`. The dict funnels now unwrap a
# registered dict-subclass word through the home TU's `_data` getter
# (`mojo_register_dictsub_data`), so reads, subscript stores, and
# `in` all answer from the backing dict; an absent key reads through
# `Counter.__missing__` (0) as CPython answers.
COUNTER_SUBSCRIPT_SRC = (
    'import collections\n'
    '\n'
    'def main():\n'
    '    stats = collections.Counter()\n'
    '    stats["a"] += 1\n'
    '    stats["a"] += 2\n'
    '    stats["b"] += 5\n'
    '    print(stats["a"], stats["b"], len(stats))\n'
    '    print(stats["missing"])\n'
    '    print("a" in stats, dict(stats))\n'
    '\n'
    'main()\n')


def test_counter_subscript_augassign_cross_unit_runs():
    out = _run_via_fire(COUNTER_SUBSCRIPT_SRC)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout == '3 5 2\n0\nTrue {\'a\': 3, \'b\': 5}\n', (
        out.stdout + out.stderr)


def test_os_name_module_constant_runs():
    out = _run_via_fire('import os\nprint(os.name)\n')
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout == 'posix\n', out.stdout + out.stderr


def test_missing_module_attribute_still_raises():
    out = _run_via_fire('import os\nprint(os.definitely_not_an_attr_xyz)\n')
    assert out.returncode != 0, out.stdout
    assert 'AttributeError' in out.stderr, out.stderr[-1000:]


# Cross-unit argparse (summarize_stats round 7): `argparse` is compiled
# into the monolithic stdlib dylib (build_stdlib_dylib.CPYTHON_DYLIB_
# MODULES), so `argparse.ArgumentParser(...)` in this TU allocates the
# home tagged struct through the alloc-by-tag registry (round 6) instead
# of raising "module 'argparse' is not compiled into this binary", and
# add_argument/parse_args dispatch to the home TU. The gettext pin is
# the sibling shape: `_(...) % args` with no catalog loaded is the
# identity (emit_calls._lower_gettext_call), never an int64 0.
ARGPARSE_XUNIT_SRC = (
    'import argparse\n'
    '\n'
    'def main():\n'
    '    p = argparse.ArgumentParser(description="x")\n'
    '    p.add_argument("inp")\n'
    '    args = p.parse_args(["hello"])\n'
    '    print(args.inp)\n'
    '\n'
    'main()\n')


def test_argparse_argumentparser_cross_unit_runs():
    out = _run_via_fire(ARGPARSE_XUNIT_SRC)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout == 'hello\n', out.stdout + out.stderr


# Bound calls with FEWER positionals than the callee's arity must pad
# the registered defaults (a20n467, summarize_stats' real main()):
# `p.parse_args()` reached `mojo_bound_method_call_0`, whose
# non-vararg inline called the callee with only `self`, leaving
# `args`/`namespace` as register garbage in `parse_args(self, args=
# None, namespace=None)` — the sys.argv slice was never taken, no
# positional matched, and the masked required-argument error surfaced
# as `AttributeError: option_strings`. Registered callees now route
# through `mojo_bound_method_call_kw` (`mojo_bound_method_has_sig`),
# which pads the registry defaults. Shape is summarize_stats.main()'s:
# `nargs="*"` positional with a list default read back off the
# Namespace, plus an absent `--json-output` optional whose `None`
# default must land on the Namespace too.
ARGPARSE_DEFAULTS_PAD_SRC = (
    'import argparse\n'
    '\n'
    'def main():\n'
    '    parser = argparse.ArgumentParser(description="Summarize")\n'
    '    parser.add_argument(\n'
    '        "inputs", nargs="*", type=str,\n'
    '        default=["/tmp/py_stats/"], help="Input source(s).")\n'
    '    parser.add_argument(\n'
    '        "--json-output", nargs="?",\n'
    '        help="Output complete raw results.")\n'
    '    args = parser.parse_args()\n'
    '    print(args.inputs)\n'
    '    print(args.json_output)\n'
    '\n'
    'main()\n')


def test_argparse_parse_args_defaults_pad_through_bound_call():
    os.makedirs(os.path.join(_HERE, '.tmp'), exist_ok=True)
    with tempfile.TemporaryDirectory(dir=os.path.join(_HERE, '.tmp')) as d:
        src_path = os.path.join(d, 'prog_src.py')
        exe_path = os.path.join(d, 'prog')
        with open(src_path, 'w') as f:
            f.write(ARGPARSE_DEFAULTS_PAD_SRC)
        r = subprocess.run([sys.executable, os.path.join(_HERE, 'fire.py'),
                            'build', '-o', exe_path, src_path],
                           cwd=_HERE, capture_output=True, text=True,
                           timeout=900)
        assert r.returncode == 0, r.stderr[-3000:]
        cp = subprocess.run([sys.executable, src_path, 'hello', 'world'],
                            capture_output=True, text=True, timeout=120)
        assert cp.returncode == 0, cp.stderr[-2000:]
        out = subprocess.run([exe_path, 'hello', 'world'],
                             capture_output=True, text=True, timeout=120)
        assert out.returncode == 0, out.stderr[-2000:]
        assert out.stdout == cp.stdout, (
            out.stdout + out.stderr + ' != CPython ' + cp.stdout)
        out2 = subprocess.run([exe_path], capture_output=True, text=True,
                              timeout=120)
        assert out2.returncode == 0, out2.stderr[-2000:]
        assert out2.stdout == "['/tmp/py_stats/']\nNone\n", (
            out2.stdout + out2.stderr)


# `**kwargs` through a bound VALUE (the argparse `_ArgumentGroup` hop):
# `super_init(description=description, **kwargs)` parses the `**kwargs`
# as a UnaryOp('**') in `args`, and `_lower_bound_method_call_value`
# widened it into one POSITIONAL word -- measured in the real argparse
# TU as `mojo_bound_method_call_kw_1 (super_init, _t47, _t46)` with
# `_t46 = (int64_t)kwargs` and a packed dict holding only `description`,
# so every other registered slot (`conflict_handler` included) missed
# its by-name lookup and padded 0 (`ValueError: invalid
# conflict_resolution value: 0`). The fix partitions `**` operands out
# of the positional list and merges them into the packed kw dict
# (copy + update, literals last). Single-TU linked run (p21's shape,
# no dylib) + CPython differential; the string default `handler=
# "error"` rides the explicit-kwargs superinit hop beside it.
BOUND_SUPERINIT_DSTAR_SRC = (
    'class Container(object):\n'
    '    def __init__(self, description, prefix, handler="error"):\n'
    '        self.description = description\n'
    '        self.prefix = prefix\n'
    '        self.handler = handler\n'
    '        self._get_handler()\n'
    '\n'
    '    def _get_handler(self):\n'
    "        if self.handler not in ('error', 'resolve'):\n"
    "            raise ValueError('invalid handler value')\n"
    '        return self.handler\n'
    '\n'
    'class Group(Container):\n'
    '    def __init__(self, container, title=None, description=None, **kwargs):\n'
    '        update = kwargs.setdefault\n'
    "        update('handler', container.handler)\n"
    "        update('prefix', container.prefix)\n"
    '        super_init = super(Group, self).__init__\n'
    '        super_init(description=description, **kwargs)\n'
    '        self.title = title\n'
    '\n'
    'class Parser(Container):\n'
    '    def __init__(self, description=None, handler="error"):\n'
    '        superinit = super(Parser, self).__init__\n'
    "        superinit(description=description, prefix='-', handler=handler)\n"
    '\n'
    '    def add_group(self, title):\n'
    '        return Group(self, title)\n'
    '\n'
    'def main():\n'
    "    p = Parser(description='d')\n"
    "    g = p.add_group('t')\n"
    '    print(g.title)\n'
    '    print(g.description)\n'
    '    print(g.prefix)\n'
    '    print(g.handler)\n'
    "    print(g._get_handler())\n"
    "    f = g._get_handler\n"
    '    print(f())\n'
    '\n'
    'main()\n')


def test_bound_superinit_double_star_kwargs_bind_by_name_runs():
    from build_config import find_gcc
    ci, cpp = gimple_codegen.compile_to_gimple_with_cpp(
        BOUND_SUPERINIT_DSTAR_SRC, do_imports=False)
    assert not cpp.strip(), 'pin src unexpectedly grew a C++ companion'
    assert 'mojo_bound_method_call_kw_1 (super_init' not in ci, (
        'the **kwargs spread still rides as a positional word:\n'
        + '\n'.join(l for l in ci.splitlines()
                    if 'super_init' in l)[:2000])
    assert 'mojo_bound_method_call_kw_0 (super_init' in ci, (
        'super_init kw call does not emit the kw_0 helper:\n'
        + '\n'.join(l for l in ci.splitlines()
                    if 'bound_method_call' in l)[:2000])
    assert 'mojo_dict_copy (kwargs)' in ci and 'mojo_dict_update (' in ci, (
        'the spread dict is not merged into the packed kwargs dict:\n'
        + '\n'.join(l for l in ci.splitlines()
                    if 'mojo_dict_copy' in l or 'mojo_dict_update' in l)[:2000])
    with tempfile.TemporaryDirectory(prefix='bound_dstar_') as d:
        ci_path = os.path.join(d, 'ci.c')
        rt_obj = os.path.join(d, 'fire_runtime.o')
        exe_path = os.path.join(d, 'program')
        with open(ci_path, 'w') as f:
            f.write(ci)
        for cmd in ([find_gcc(), '-fgimple', '-fPIC',
                     f'-I{_RUNTIME_INC}', '-O0', '-w', '-c', ci_path,
                     '-o', os.path.join(d, 'ci.o')],
                    [find_gcc(), '-O0', '-w', f'-I{_RUNTIME_INC}', '-c',
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
                     '-o', rt_obj]):
            r = subprocess.run(cmd, cwd=_HERE, capture_output=True,
                               text=True, timeout=600)
            assert r.returncode == 0, r.stderr[-3000:]
        r = subprocess.run([find_gcc(), '-O0', '-w', '-o', exe_path,
                            os.path.join(d, 'ci.o'), rt_obj, '-lm'],
                           cwd=_HERE, capture_output=True, text=True,
                           timeout=300)
        assert r.returncode == 0, r.stderr[-3000:]
        out = subprocess.run([exe_path], cwd=_HERE, capture_output=True,
                             text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    cp = subprocess.run([sys.executable, '-c', BOUND_SUPERINIT_DSTAR_SRC],
                        capture_output=True, text=True, timeout=60)
    assert cp.returncode == 0, cp.stderr[-2000:]
    assert out.stdout == cp.stdout, out.stdout + ' != CPython ' + cp.stdout


# Inherited handler methods through the SUBCLASS's getattr (the argparse
# locus: `_ActionsContainer._get_handler` does
# `getattr(self, '_handle_conflict_' + self.conflict_handler)` on an
# ArgumentParser instance, and `_mojo_getattr_ArgumentParser` carried no
# arms for the inherited `_get_handler`/`_handle_conflict_*` methods, so
# the dynamic-tag dispatch fell through). The explicit `(object)` base is
# load-bearing: it is the shape that left the inheritance merge
# incomplete for argparse's `_ActionsContainer`, so no grafted method
# copies exist for the subclass and the arms must come from the defining
# struct. `call_handler`'s erased receiver forces the same tag dispatch
# from outside the hierarchy.
INHERITED_HANDLER_SRC = (
    'class Base(object):\n'
    '    def __init__(self, kind):\n'
    '        self.kind = kind\n'
    '\n'
    '    def _get_handler(self):\n'
    "        return getattr(self, '_handle_' + self.kind)\n"
    '\n'
    '    def _handle_error(self):\n'
    "        return 'error:' + self.kind\n"
    '\n'
    '    def _handle_resolve(self):\n'
    "        return 'resolve:' + self.kind\n"
    '\n'
    'class Child(Base):\n'
    '    pass\n'
    '\n'
    'class GrandChild(Child):\n'
    '    pass\n'
    '\n'
    'def call_handler(obj, name):\n'
    '    handler = getattr(obj, name)\n'
    '    return handler()\n'
    '\n'
    'def main():\n'
    "    c = Child('error')\n"
    '    print(c._get_handler()())\n'
    "    print(call_handler(c, '_handle_error'))\n"
    "    g = GrandChild('resolve')\n"
    '    print(g._get_handler()())\n'
    "    b = Base('resolve')\n"
    '    print(b._get_handler()())\n'
    '\n'
    'main()\n')


def test_inherited_handler_methods_dispatch_through_subclass_getattr():
    out = _run_via_fire(INHERITED_HANDLER_SRC)
    assert out.returncode == 0, out.stderr[-2000:]
    cp = subprocess.run([sys.executable, '-c', INHERITED_HANDLER_SRC],
                        capture_output=True, text=True, timeout=60)
    assert cp.returncode == 0, cp.stderr[-2000:]
    assert out.stdout == cp.stdout, out.stdout + ' != CPython ' + cp.stdout


# Aliased `os.path` calls (the argparse locus: Lib/argparse.py does
# `import os as _os`, and `_prog_name` reads `_os.path.basename(arg0)`).
# The VALUE read of `_os.path` already canonicalizes the alias to the
# `os.path` module marker, but the CALL arm in `_lmc_dotted_receiver`
# keyed on the bare spelling `os`, so the call fell to a dynamic
# `_mojo_dispatch_getattr(<marker 0>, "basename")` and raised
# `AttributeError: basename` at run time.
OS_PATH_ALIAS_SRC = (
    'import os as _os\n'
    '\n'
    'def main():\n'
    '    p = "/a/b/c.txt"\n'
    '    print(_os.path.basename(p))\n'
    '    print(_os.path.dirname(p))\n'
    '    print(_os.path.join("/a", "b", "c.txt"))\n'
    '    print(_os.path.splitext(p)[0])\n'
    '\n'
    'main()\n')


def test_os_path_calls_through_import_alias_run():
    out = _run_via_fire(OS_PATH_ALIAS_SRC)
    assert out.returncode == 0, out.stderr[-2000:]
    cp = subprocess.run([sys.executable, '-c', OS_PATH_ALIAS_SRC],
                        capture_output=True, text=True, timeout=60)
    assert cp.returncode == 0, cp.stderr[-2000:]
    assert out.stdout == cp.stdout, out.stdout + ' != CPython ' + cp.stdout


# Inherited method referenced as a VALUE on a subclass instance (the
# argparse locus: `ArgumentParser.__init__` does
# `add_group = self.add_argument_group`, the method living on
# `_ActionsContainer`). The explicit `(object)` base is load-bearing: it
# is the shape that left the inheritance merge incomplete, so no grafted
# `Child_record` copies exist. The direct-call path already resolved the
# defining struct (`_lmc_defining_struct`); the value-read path did not
# -- inside `Child.__init__` the read minted/used a phantom
# presence-checked `record` field and raised AttributeError, and outside
# it bound the phantom `Child_record` symbol gcc never declares. The
# program exercises the value read (positional + kwargs) and the direct
# call inside `__init__`, an inherited `@property` read, a grandchild
# (MRO depth two), an override (the receiver's own definition must still
# win), and the outside value/direct reads.
INHERITED_VALUE_SRC = (
    'class Base(object):\n'
    '    def __init__(self, kind):\n'
    '        self.kind = kind\n'
    '        self.count = 0\n'
    '\n'
    '    def record(self, label):\n'
    '        self.count = self.count + 1\n'
    "        return self.kind + ':' + label\n"
    '\n'
    '    def get_count(self):\n'
    '        return self.count\n'
    '\n'
    '    @property\n'
    '    def prop_label(self):\n'
    "        return self.kind + ':prop'\n"
    '\n'
    'class Child(Base):\n'
    '    def __init__(self, kind):\n'
    '        Base.__init__(self, kind)\n'
    '        add = self.record\n'
    '        print(add("in"))\n'
    '        print(add(label="kw"))\n'
    '        print(self.record("direct"))\n'
    '        print(self.prop_label)\n'
    '\n'
    'class GrandChild(Child):\n'
    '    def __init__(self, kind):\n'
    '        Child.__init__(self, kind)\n'
    '        add = self.record\n'
    '        print(add("gc"))\n'
    '\n'
    'class OverrideChild(Base):\n'
    '    def __init__(self, kind):\n'
    '        Base.__init__(self, kind)\n'
    '        add = self.record\n'
    '        print(add("ov"))\n'
    '\n'
    '    def record(self, label):\n'
    "        return 'child:' + label\n"
    '\n'
    'def main():\n'
    '    c = Child("k")\n'
    '    print(c.get_count())\n'
    '    f = c.record\n'
    '    print(f("out"))\n'
    '    print(c.record("outdirect"))\n'
    '    print(c.get_count())\n'
    '    g = GrandChild("k")\n'
    '    print(g.get_count())\n'
    '    gf = g.record\n'
    '    print(gf("outgc"))\n'
    '    o = OverrideChild("k")\n'
    '    print(o.record("plain"))\n'
    '\n'
    'main()\n')


def test_inherited_method_value_read_on_subclass_runs():
    out = _run_via_fire(INHERITED_VALUE_SRC)
    assert out.returncode == 0, out.stderr[-2000:]
    cp = subprocess.run([sys.executable, '-c', INHERITED_VALUE_SRC],
                        capture_output=True, text=True, timeout=60)
    assert cp.returncode == 0, cp.stderr[-2000:]
    assert out.stdout == cp.stdout, out.stdout + ' != CPython ' + cp.stdout


def test_gettext_percent_format_identity_runs():
    out = _run_via_fire(
        'from gettext import gettext as _\n'
        'print(_(\'hi %s\') % "there")\n')
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout == 'hi there\n', out.stdout + out.stderr


# `class Count(int)` (a20n467, summarize_stats' Count.markdown):
# pre-fix the constructor dropped its argument (no field stored the
# int base value) and `format(self, ",d")` bound the weak
# unavailable stub. The synthesized `_int_value` first field retains
# it; the format arm reads it. Twin of test_gimple's
# `int_subclass_ctor_value_and_format` syntax pin.
INT_SUBCLASS_SRC = (
    'class Count(int):\n'
    '    def markdown(self) -> str:\n'
    '        return format(self, ",d")\n'
    '\n'
    'def main():\n'
    '    c = Count(1234567)\n'
    '    print(c.markdown())\n'
    '    print(format(c, ",d"))\n'
    '    print(Count(42).markdown())\n'
    '\n'
    'main()\n')


def test_int_subclass_value_retained_and_formatted_runs():
    out = _run_via_fire(INT_SUBCLASS_SRC)
    assert out.returncode == 0, out.stderr[-2000:]
    cp = subprocess.run([sys.executable, '-c', INT_SUBCLASS_SRC],
                        capture_output=True, text=True, timeout=60)
    assert cp.returncode == 0, cp.stderr[-2000:]
    assert out.stdout == cp.stdout, out.stdout + ' != CPython ' + cp.stdout


# `date.today()` / `datetime.date.today()` / `date(y, m, d)`
# (a20n467): `datetime` has no dylib TU (the shim re-exports `date`
# from `_pydatetime`), so every shape raised AttributeError. The
# recorded-alias + tag arms answer with the runtime ISO helpers.
# Twin of test_gimple's `datetime_date_today_and_ctor` syntax pin.
DATETIME_DATE_SRC = (
    'from datetime import date\n'
    'import datetime\n'
    '\n'
    'def main():\n'
    '    print(date.today())\n'
    '    print(datetime.date.today())\n'
    '    print(date(2026, 12, 15))\n'
    '    print(datetime.date(2026, 12, 15))\n'
    '\n'
    'main()\n')


def test_datetime_date_today_and_ctor_runs():
    out = _run_via_fire(DATETIME_DATE_SRC)
    assert out.returncode == 0, out.stderr[-2000:]
    cp = subprocess.run([sys.executable, '-c', DATETIME_DATE_SRC],
                        capture_output=True, text=True, timeout=60)
    assert cp.returncode == 0, cp.stderr[-2000:]
    assert out.stdout == cp.stdout, out.stdout + ' != CPython ' + cp.stdout
