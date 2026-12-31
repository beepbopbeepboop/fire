#!/usr/bin/env python3
"""Regression: the pass-through answers of `_ParamFlow`'s consumer check.

Two directions of one contract in `mojo/middle/coro.py`:

1. A pass-through CYCLE nothing feeds is not a generator source.
   `_ParamFlow` answers "is this argument the tagged generator?" for
   `_mixed_generator_callee`. A parameter is the generator at every call
   site of its callee only if some call site really passes `g(...)`; a
   cycle of functions that pass a parameter to each other, with no call
   from outside the cycle, carries no value at all. The old cycle branch
   answered "ok" for such a cycle, so `a(x)` -> `b(x)` -> `a(x)` made
   `use(x)` look generator-derived, although nothing ever passes the
   generator. (`source_ok` and `passes_generator` still require 'fed', so
   this direction holds.)

2. A FED pass-through chain keeps the tagged word even when the consumer
   check re-enters its own path and the re-entry answers 'cycle'.
   `use_ok`'s consumer check asks `boxed_consumer_ok` about a callee's
   parameter that the outer `source_ok` is already answering; that
   re-entry hits the path being answered and answers 'cycle'. Requiring
   'fed' there refused the whole chain `use(g())` -> `inner(it)` ->
   `for v in it`, the tagged word was dropped, and a `yield None` in it
   hit NONE_YIELD_CPP_REFUSAL (the
   `tagged_none_passed_through_two_functions` regression, bisected to
   492d9fffd; `boxed_consumer_ok` accepts anything not False, i.e. 'fed'
   or 'cycle'). The top-level generator-source question is unchanged.

The fixtures parse real source. `gen` is a generator, `use` a boxed consumer
(a `for` over its parameter), and `use` is called with `x` (a pass-through
parameter) and with `3`, so it is mixed exactly when `x` counts as the
generator.

    python3 test_coro_paramflow_cycle.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fire_compiler  # noqa: E402
import mojo.middle.coro as coro  # noqa: E402

_PRELUDE = '''
def gen():
    yield 1

def use(it):
    for v in it:
        print(v)

def a(x):
    use(x)
    return b(x)

def b(x):
    return a(x)
'''

# The cycle {a, b} is never called from outside, so `x` is never the generator.
UNFED = _PRELUDE + '''
def top():
    use(3)
'''

# Same cycle, but `top` feeds it the generator: now `x` IS the generator at
# `use(x)`, and `use` is genuinely mixed (`use(3)` beside it).
FED = _PRELUDE + '''
def top():
    use(3)
    a(gen())
'''

# The `tagged_none_passed_through_two_functions` regression shape: `use` is
# fed the generator at its one call site and hands its parameter on to
# `inner`, which iterates it. Answering `use`'s parameter re-enters the path
# being answered (the consumer check of `inner(it)` asks about `use`'s
# parameter again), and that re-entry answers 'cycle' -- the consumer check
# must accept it, or the chain loses the tagged word.
TAGGED_NONE_CHAIN = '''
def g():
    yield None
    yield 2

def inner(it):
    for v in it:
        print(v)

def use(it):
    inner(it)

def main():
    use(g())
main()
'''


def _parse(src):
    p = fire_compiler.Parser(fire_compiler.py_tokenize(src))
    p._filename = 't.mojo'
    return p.parse_module()


def test_unfed_cycle_is_not_a_generator_source():
    stmts = _parse(UNFED)
    hit = coro._mixed_generator_callee(stmts, 'gen')
    assert hit is None, (
        f"an unfed pass-through cycle {{a, b}} was reported as the generator "
        f"at {hit[0].name}'s parameter {hit[1]} (sites: {len(hit[2])})")


def test_fed_cycle_is_still_a_generator_source():
    stmts = _parse(FED)
    hit = coro._mixed_generator_callee(stmts, 'gen')
    assert hit is not None, "a cycle fed by a(gen()) must still specialize"
    fd, pidx, gen_sites = hit
    assert fd.name == 'use' and pidx == 0, (fd.name, pidx)
    # Only the call inside the cycle, `use(x)`, is the pass-through; the
    # direct `use(3)` is not generator-derived.
    assert [c.args[0].name for c in gen_sites] == ['x'], gen_sites


def test_fed_passthrough_chain_keeps_the_tagged_word():
    # The tagged-word decision for `use(g())` -> `inner(it)` -> `for v in it`:
    # `passes_generator` asks `source_ok(use, 0)`, whose consumer check
    # re-enters the path and must accept the re-entry's 'cycle'. Without the
    # fix (consumer check requiring 'fed') the chain is refused, `use(g())`
    # is not a tagged-word consumer, and this answer is False -- the exact
    # refusal that dropped the tagged `yield None` in the runner regression.
    stmts = _parse(TAGGED_NONE_CHAIN)
    assert coro._tagged_consumers_ok('g', stmts), (
        "the fed pass-through chain use(g()) -> inner(it) -> for v in it "
        "lost the tagged word: boxed_consumer_ok must accept a re-entered "
        "pass-through ('cycle'), not require 'fed' "
        "(tagged_none_passed_through_two_functions)")


if __name__ == '__main__':
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            try:
                fn()
                print(f'PASS  {name}')
            except AssertionError as e:
                failed += 1
                print(f'FAIL  {name}: {e}')
    sys.exit(1 if failed else 0)
