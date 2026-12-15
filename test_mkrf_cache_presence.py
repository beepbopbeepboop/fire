"""Regression test: module_gen's `_mkrf_round` memo reads its cache by
PRESENCE, never by `.get(...) is None`.

Measured on the self-hosted binary (a20n493, HEAD 6181c3fbf + the
`_fwg_children` fix): every program defining a function died in
`gen_module_impl__mkrf_round__mkrf` -> `mojo_len_word` with
`TypeError: object of type 'int' has no len()`. The frame is the
`len(_kinds)` in `_mkrf`, where `_kinds` came from
`_mkrf_cache.get(_k)` guarded by `if _kinds is None:`. On the compiled
path an untyped dict `.get()` miss answers an int word, not the None
box, so `is None` was False on every first call and the miss sentinel
reached `len()`.

Exact-shape fixture (whole-program compile+link+run at HEAD, before
this pin): a nested function doing
`kinds = cache.get(name); if kinds is None: kinds = infer(...);
if len(kinds) ...` exits 1 with the same int-len TypeError, while the
presence-test spelling (`if name in cache: kinds = cache[name]`)
prints CPython's answer. The sibling `_mk_round` in the same file
already used the presence shape; `_mkrf_round` now mirrors it.

The binary probe is the end-to-end evidence (a defining program's
`--dump-full` identical); this pin guards the two halves that are
checkable without a self-host build: the load-bearing spelling in
the real compiler source, and the presence form running correctly
compiled-and-linked on both the miss and hit paths.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_gimple import program_stdout_linked  # noqa: E402

PRESENCE_SRC = (
    'def infer(body):\n'
    '    kinds = set()\n'
    '    kinds.add("MojoList *")\n'
    '    return tuple(sorted(kinds))\n'
    '\n'
    'def outer():\n'
    '    cache: dict = {}\n'
    '    def mkrf(name, body):\n'
    '        if name in cache:\n'
    '            kinds = cache[name]\n'
    '        else:\n'
    '            kinds = infer(body)\n'
    '            cache[name] = kinds\n'
    '        if len(kinds) > 1:\n'
    '            return 9\n'
    '        elif len(kinds) == 1:\n'
    '            return kinds[0]\n'
    '        return 0\n'
    '    a = mkrf("f", [1])\n'
    '    b = mkrf("f", [1])\n'
    '    print(a)\n'
    '    print(b)\n'
    '    return 0\n'
    '\n'
    'outer()\n'
)


def test_mkrf_cache_read_is_presence_not_get_is_none():
    src = open(os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        'mojo/backend_gimple/module_gen.py')).read()
    assert 'if _k in _mkrf_cache:' in src, (
        '_mkrf no longer reads its memo by presence test')
    assert '_mkrf_cache.get(_k)' not in src, (
        '_mkrf_cache.get(_k) is back: on the compiled path its miss '
        'sentinel reaches len() (int has no len)')


def test_presence_form_runs_compiled_miss_and_hit():
    got, _c_src, err = program_stdout_linked(PRESENCE_SRC)
    assert not err, err
    assert got == 'MojoList *\nMojoList *\n', repr(got)


if __name__ == '__main__':
    test_mkrf_cache_read_is_presence_not_get_is_none()
    test_presence_form_runs_compiled_miss_and_hit()
    print('PASS: _mkrf memo reads by presence (no .get-is-None trap); '
          'presence form runs compiled on miss and hit paths')
