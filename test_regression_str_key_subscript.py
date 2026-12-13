"""Regression pin for the Tools/gdb/libpython.py str-key subscript fix.

Before _cpp_str_key_subscript_ex: a generator with d['k'] on an untyped
subject was REFUSED ("a str-keyed subscript ... is not supported"), and
before that refusal existed it emitted mojo_char_at_str((char *)(d), "k")
— const char* where int64_t index belongs, causing g++ 'invalid
conversion' errors in libpython.cpp.

Now: the cpp emitter dispatches through mojo_word_subscript_str (a
registered dict takes the boxed dict read; any other receiver raises
TypeError at run time, as CPython does). No mojo_char_at_str emission,
and the generated .cpp is g++-clean. Build-and-run behaviour is pinned
in test_gimple_generator_runner.py's cpp-path libpython-shape cases.
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))
import gimple_codegen
from test_gimple import _force_cpp_coro, _gxx_syntax_ok

def test_str_key_subscript_word_dispatch_not_char_at():
    with _force_cpp_coro():
        _c, cpp = gimple_codegen.compile_to_gimple_with_cpp(
            "def gen(d):\n    yield d['k']\n", do_imports=False)
    assert "mojo_word_subscript_str" in cpp, cpp[:2000]
    assert "mojo_char_at_str" not in cpp, cpp[:2000]
    assert _gxx_syntax_ok(cpp), "generated .cpp does not compile"

if __name__ == "__main__":
    test_str_key_subscript_word_dispatch_not_char_at()
    print("PASS str_key_subscript_word_dispatch_not_char_at")
