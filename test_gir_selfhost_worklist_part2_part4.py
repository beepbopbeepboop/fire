"""GIR self-host worklist part 2 part 4: the `**dict` spread family.

Six call shapes that pass a `**` spread are bound by parameter NAME in
`_try_lower_call_with_dict_spreads` (mojo/backend_gimple/emit_calls.py), or fall
to `lower_call_args` and its `_kwp` read when that binder declines. Each program
below must print what CPython prints.

Three halves:

1. Reference (runs here, no binary needed): `python3 fire.py run` on each program
   must equal `python3` on the same file, stdout and exit code.
2. Compiler (runs here, no binary needed): `python3 fire.py build` + running the
   executable must equal `python3` on the same file, stdout and exit code. The
   doc's six shapes are pinned here, plus the WIDER family the 2026-12-11
   binder fix repaired: several `**` spreads (merged, not passed as positionals),
   star-slot callees (`**kwargs` / `*args`), surplus positionals beside a spread
   (CPython's TypeError), and non-mapping spread operands (CPython's TypeError,
   not a segfault). Shapes whose CPython answer needs a fix that landed on
   master AFTER this branch point (the missing-required / unexpected-keyword
   raises) are deliberately NOT here -- the doc's Status names them.
3. Self-hosted (needs the binary): `SELFHOST_OUT=<dir>` must hold `mojo_selfhost`,
   built by `python3 tools/selfhost_probe.py build <dir>`. Every program is probed
   with `tools/selfhost_probe.py probe`, and each must report rc=0 and `identical`
   against the reference's `--dump-full` output. The probe has no `OK` verdict; that
   is the word it prints for a clean program.

The self-hosted half FAILS when SELFHOST_OUT is unset or the binary is missing;
it does not skip.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4.py
"""
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

PROGRAMS = {
    # `add3(**kwargs)`: a dict variable.
    'spread_dict_var': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        '\n'
        'kwargs = {"a": 1, "b": 2, "c": 3}\n'
        'print(add3(**kwargs))\n'
    ),
    # `add3(*[], **kwargs)`: empty literal `*` plus a dict variable.
    'empty_star_literal_plus_dict_var': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        '\n'
        'kwargs = {"a": 1, "b": 2, "c": 3}\n'
        'print(add3(*[], **kwargs))\n'
    ),
    # `label(**{"name": "x"})`: dict literal only.
    'dict_literal_only': (
        'def label(name, sep="", tail=""):\n'
        '    return name + sep + tail\n'
        '\n'
        'print(label(**{"name": "x"}))\n'
    ),
    # `label("n", **{"tail": "t"})`: positional plus a dict literal.
    'positional_plus_dict_literal': (
        'def label(name, sep="", tail=""):\n'
        '    return name + sep + tail\n'
        '\n'
        'print(label("n", **{"tail": "t"}))\n'
    ),
    # `label(*["a", "-"], **{"tail": ""})`: literal `*` plus a dict literal.
    'literal_star_plus_dict_literal': (
        'def label(name, sep="", tail=""):\n'
        '    return name + sep + tail\n'
        '\n'
        'print(label(*["a", "-"], **{"tail": ""}))\n'
    ),
    # `add3(0, *[0], **{"c": 0})`: positional plus literal `*` plus a dict literal.
    'positional_literal_star_dict_literal': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        '\n'
        'print(add3(0, *[0], **{"c": 0}))\n'
    ),
}

# The wider family the 2026-12-11 binder fix repaired, each shape one defect
# class (measured BEFORE the fix, the compiled engine printed a heap pointer,
# a wrong arity, or segfaulted where CPython prints a value or raises).
FAMILY_PROGRAMS = {
    # Several `**` spreads: CPython merges them left to right; the binder used
    # to decline and the positional path passed each dict AS an argument.
    'two_spreads_merge': (
        'def add3(a, b, c):\n'
        '    return a + b + c\n'
        '\n'
        'print(add3(**{"a": 1, "b": 2}, **{"c": 3}))\n'
    ),
    'three_spreads_merge': (
        'def add3(a, b, c):\n'
        '    return a + b + c\n'
        '\n'
        'print(add3(**{"a": 1}, **{"b": 2}, **{"c": 3}))\n'
    ),
    # A literal `*` beside TWO spreads: the fallback packing used to die at
    # run time ("object is not iterable" in mojo_args_extend_word).
    'star_literal_two_spreads': (
        'def add3(a, b, c):\n'
        '    return a + b + c\n'
        '\n'
        'print(add3(*[1], **{"b": 2}, **{"c": 3}))\n'
    ),
    # Two spreads do not mutate the caller's dicts.
    'two_spreads_no_mutation': (
        'def add3(a, b, c):\n'
        '    return a + b + c\n'
        '\n'
        'd1 = {"a": 1}\n'
        'd2 = {"b": 2, "c": 3}\n'
        'print(add3(**d1, **d2))\n'
        'print(len(d1), len(d2))\n'
    ),
    # A `**kwargs` callee fed by the spread ALONE: the binder's name/slot
    # guard used to decline every **kwargs callee (param_names strips the
    # `**` spelling), so `a` took the null default and the dict went to kw.
    'kwargs_callee_spread_only': (
        'def g(a, **kw):\n'
        '    return str(a) + "|" + str(len(kw))\n'
        '\n'
        'print(g(**{"a": 1, "b": 2}))\n'
    ),
    # The same callee with a positional beside the spread.
    'kwargs_callee_positional_and_spread': (
        'def g(a, **kw):\n'
        '    return str(a) + "|" + str(len(kw))\n'
        '\n'
        'print(g(1, **{"b": 2}))\n'
    ),
    # A `*args`-only callee: the spread fills the fixed parameter and the
    # pack stays EMPTY (the null default used to reach len(xs) as a zero
    # word; before the fix the output was the dict's heap pointer).
    'vararg_only_callee_spread': (
        'def f(a, *xs):\n'
        '    return str(a) + "|" + str(len(xs))\n'
        '\n'
        'print(f(**{"a": 1}))\n'
    ),
    # A default before the pack survives the spread binding.
    'default_before_vararg': (
        'def f(a, b=2, *xs):\n'
        '    return str(a) + "|" + str(b) + "|" + str(len(xs))\n'
        '\n'
        'print(f(**{"a": 1}))\n'
    ),
    # A keyword-only parameter fed by the spread.
    'kwonly_from_spread': (
        'def f(a, *, b=2):\n'
        '    return a + b\n'
        '\n'
        'print(f(1, **{"b": 9}))\n'
    ),
    # Surplus positionals beside a `**` spread: CPython's TypeError (the
    # binder declined and the positional path dropped the surplus silently).
    'surplus_positional_spread_raises': (
        'def add3(a, b, c):\n'
        '    return a + b + c\n'
        '\n'
        'try:\n'
        '    print(add3(1, 2, 3, 4, **{"c": 4}))\n'
        'except TypeError:\n'
        '    print("TypeError")\n'
    ),
    'surplus_positional_kwargs_callee_raises': (
        'def g(a, **kw):\n'
        '    return str(a)\n'
        '\n'
        'try:\n'
        '    print(g(1, 2, **{"b": 3}))\n'
        'except TypeError:\n'
        '    print("TypeError")\n'
    ),
    # A non-mapping spread operand: CPython's TypeError. The bare cast used
    # to hand the dict readers a list's bits -- a segfault (rc=139), measured
    # for `**[1, 2]`, `**5` and a list variable alike.
    'spread_list_operand_raises': (
        'def add3(a, b, c):\n'
        '    return a + b + c\n'
        '\n'
        'try:\n'
        '    print(add3(**[1, 2]))\n'
        'except TypeError:\n'
        '    print("TypeError")\n'
    ),
    'spread_int_operand_raises': (
        'def add3(a, b, c):\n'
        '    return a + b + c\n'
        '\n'
        'try:\n'
        '    print(add3(**5))\n'
        'except TypeError:\n'
        '    print("TypeError")\n'
    ),
    'spread_list_var_operand_raises': (
        'def add3(a, b, c):\n'
        '    return a + b + c\n'
        '\n'
        'xs = [1, 2]\n'
        'try:\n'
        '    print(add3(**xs))\n'
        'except TypeError:\n'
        '    print("TypeError")\n'
    ),
    # The caller's dict survives the spread (the binder pops from a COPY).
    'spread_dict_reused': (
        'def add3(a, b, c):\n'
        '    return a + b + c\n'
        '\n'
        'kwargs = {"a": 1, "b": 2, "c": 3}\n'
        'print(add3(**kwargs))\n'
        'print(add3(**kwargs))\n'
        'print(len(kwargs))\n'
    ),
    # An explicit keyword beside the spread binds by name first.
    'explicit_kw_beside_spread': (
        'def add3(a, b, c):\n'
        '    return a + b + c\n'
        '\n'
        'print(add3(a=1, **{"b": 2, "c": 3}))\n'
    ),
    # A `*args` callee with a keyword-only parameter and NO `**kwargs`: the
    # collapsed signature. The spread dict used to ride into the keyword-only
    # slot as a positional (a heap pointer printed for `b`, CPython prints 3);
    # the trailing packer now takes the value from the spread (and the default
    # when the key is absent), with the pack still holding the positionals.
    'collapsed_trailing_kwonly_spread': (
        'def f(a, *xs, b=5):\n'
        '    return str(a) + "|" + str(len(xs)) + "|" + str(b)\n'
        '\n'
        'print(f(1, 2, **{"b": 3}))\n'
        'print(f(1, **{"b": 3}))\n'
        'print(f(1, **{}))\n'
        'print(f(1, 2, 7))\n'
    ),
    # The same collapsed shape as a BARE statement call (the statement-level
    # twin of the expression packer, `_gen_stmt_ExprStmt`).
    'collapsed_trailing_kwonly_spread_stmt': (
        'def h(a, *xs, b=5):\n'
        '    print(a, len(xs), b)\n'
        '\n'
        'h(1, 2, **{"b": 3})\n'
        'h(1, **{})\n'
    ),
    'collapsed_trailing_str_kwonly_spread': (
        'def g(a, *xs, sep="-"):\n'
        '    return str(a) + sep + str(len(xs))\n'
        '\n'
        'print(g(1, 2, **{"sep": "+"}))\n'
        'print(g(1, **{}))\n'
    ),
    # The zero-positional collapsed shape: the packer's spread split used
    # to DECLINE it (`len(pairs) < n_fixed`), so the spread dict rode
    # downstream as a positional and the missing required `a` took the
    # null default (measured `0|0|3` where CPython raises). The short
    # fixed slot is now filled from the spread (or its default), and a
    # required slot the mapping lacks raises CPython's TypeError.
    'collapsed_zero_positional_spread': (
        'def f(a, *xs, b=5):\n'
        '    return str(a) + "|" + str(len(xs)) + "|" + str(b)\n'
        '\n'
        'try:\n'
        '    print(f(**{"b": 3}))\n'
        'except TypeError:\n'
        '    print("TypeError")\n'
        'print(f(**{"a": 1, "b": 3}))\n'
        'try:\n'
        '    print(f(**{}))\n'
        'except TypeError:\n'
        '    print("TypeError")\n'
        'print(f(9, **{"b": 3}))\n'
    ),
    # A defaulted fixed slot beside the spread: the spread's entry wins
    # over the default, and an absent key takes the default.
    'collapsed_zero_positional_default_spread': (
        'def f(a=7, *xs, b=5):\n'
        '    return str(a) + "|" + str(len(xs)) + "|" + str(b)\n'
        '\n'
        'print(f(**{"a": 1, "b": 3}))\n'
        'print(f(**{"b": 3}))\n'
    ),
    # A REQUIRED trailing keyword-only slot fed by the spread: absent key
    # is CPython's TypeError, not the typed zero the pop fell back to.
    'collapsed_trailing_required_spread': (
        'def f(a, *xs, b):\n'
        '    return str(a) + "|" + str(len(xs)) + "|" + str(b)\n'
        '\n'
        'try:\n'
        '    print(f(1, **{}))\n'
        'except TypeError:\n'
        '    print("TypeError")\n'
        'print(f(1, 2, **{"b": 3}))\n'
    ),
    # A spread key naming no parameter of the collapsed callee (which has
    # no `**kwargs` slot to absorb it) is CPython's TypeError, not a key
    # silently dropped by the packer.
    'collapsed_spread_unexpected_key': (
        'def f(a, *xs, b=5):\n'
        '    return str(a) + "|" + str(len(xs)) + "|" + str(b)\n'
        '\n'
        'try:\n'
        '    print(f(1, 2, **{"zz": 3}))\n'
        'except TypeError:\n'
        '    print("TypeError")\n'
        'print(f(1, 2, **{"b": 3}))\n'
    ),
    # The zero-positional collapsed shape as a BARE statement call (the
    # statement-level twin packer call site).
    'collapsed_zero_positional_spread_stmt': (
        'def h(a, *xs, b=5):\n'
        '    print(a, len(xs), b)\n'
        '\n'
        'try:\n'
        '    h(**{"b": 3})\n'
        'except TypeError:\n'
        '    print("TypeError")\n'
        'h(**{"a": 1, "b": 3})\n'
    ),
    # A key repeated ACROSS two `**` spreads is CPython's TypeError ("got
    # multiple values for keyword argument 'b'"). The merge used to keep the
    # last value silently (`add3` printed 8 where CPython raises); the
    # non-colliding call beside it pins that the merge itself still binds.
    'duplicate_key_across_spreads': (
        'def add3(a, b, c):\n'
        '    return a + b + c\n'
        '\n'
        'try:\n'
        '    print(add3(**{"a": 1, "b": 2}, **{"b": 3, "c": 4}))\n'
        'except TypeError:\n'
        '    print("dup")\n'
        'print(add3(**{"a": 1}, **{"b": 2, "c": 3}))\n'
    ),
    # A generator with BOTH a `*args` pack and a `**kw` dict, started with a
    # positional that overflows into the pack plus a spread. The binder already
    # builds the pack and the dict into the start call's argument list; the
    # generator-start arm used to pack the star slot a SECOND time, so the start
    # call reached `__mgco_gen_start` with two arguments where it takes three.
    # Annotated parameters and the loop inside `main()`: an untyped generator
    # parameter, or a module-level spread call, leaves the yield-type scan unable
    # to type the call site and the module declines (a separate limitation).
    'generator_star_and_kw_spread': (
        'def gen(n: Int, *xs: Int, **kw: Int) -> Int:\n'
        '    yield n\n'
        '    for x in xs:\n'
        '        yield x\n'
        '    yield len(kw)\n'
        '\n'
        'def main():\n'
        '    for v in gen(2, 3, **{"a": 1}):\n'
        '        print(v)\n'
        '\n'
        'main()\n'
    ),
    # A generator METHOD with BOTH a `*args` pack and a `**kw` dict,
    # started with a spread: the method generator-start arm had its own
    # positional packing and never called the binder, so the spread dict
    # rode into the pack and the dict slot was left null. It now binds by
    # name like the free-function generator start (receiver excluded,
    # star/kwargs slots shifted for it).
    'generator_method_star_and_kw_spread': (
        'class G:\n'
        '    def gen(self, n: Int, *xs: Int, **kw: Int) -> Int:\n'
        '        yield n\n'
        '        for x in xs:\n'
        '            yield x\n'
        '        yield len(kw)\n'
        '\n'
        'def main():\n'
        '    g = G()\n'
        '    for v in g.gen(2, 3, **{"a": 1}):\n'
        '        print(v)\n'
        '\n'
        'main()\n'
    ),
    # A NESTED (inner) generator with both star slots, started with a
    # spread. The inner generator compiles on the C++20-coroutine path,
    # whose api registration carried NO star/kwargs slot keys and bare
    # parameter names, so the binder treated `xs`/`kw` as ordinary
    # required parameters ("missing 1 required positional argument:
    # 'kw'") and the positional path cast the raw int into the pack
    # slot (a segfault in the body). The registration now carries the
    # slots and the binder excludes them by index.
    'inner_generator_star_and_kw_spread': (
        'def main():\n'
        '    def gen(n: Int, *xs: Int, **kw: Int) -> Int:\n'
        '        yield n\n'
        '        for x in xs:\n'
        '            yield x\n'
        '        yield len(kw)\n'
        '    for v in gen(2, 3, **{"a": 1}):\n'
        '        print(v)\n'
        '\n'
        'main()\n'
    ),
    # The same nested generator started WITHOUT any keyword: the pack
    # and the empty dict must both be built positionally (measured: the
    # pack slot took the raw `3` cast to MojoList* and the body segfaulted
    # in mojo_list_len; with the slots registered it still needed the
    # post-pack dict fill below).
    'inner_generator_no_kwarg': (
        'def main():\n'
        '    def gen(n: Int, *xs: Int, **kw: Int) -> Int:\n'
        '        yield n\n'
        '        for x in xs:\n'
        '            yield x\n'
        '        yield len(kw)\n'
        '    for v in gen(2, 3):\n'
        '        print(v)\n'
        '\n'
        'main()\n'
    ),
    # A free generator with both star slots started without keywords
    # (spread-free): after packing `*xs` the `**kw` slot was never
    # filled -- gcc "too few arguments to function '__mgco_gen_start';
    # expected 3, have 2" (measured for free, method and nested alike).
    'generator_star_kw_no_kwarg': (
        'def gen(n: Int, *xs: Int, **kw: Int) -> Int:\n'
        '    yield n\n'
        '    for x in xs:\n'
        '        yield x\n'
        '    yield len(kw)\n'
        '\n'
        'def main():\n'
        '    for v in gen(2, 3):\n'
        '        print(v)\n'
        '\n'
        'main()\n'
    ),
    # The same free generator with an explicit keyword for the dict
    # slot and no spread: the keyword must land in the dict.
    'generator_star_kw_explicit_kw': (
        'def gen(n: Int, *xs: Int, **kw: Int) -> Int:\n'
        '    yield n\n'
        '    for x in xs:\n'
        '        yield x\n'
        '    yield len(kw)\n'
        '\n'
        'def main():\n'
        '    for v in gen(2, 3, a=1):\n'
        '        print(v)\n'
        '\n'
        'main()\n'
    ),
    # A generator METHOD with both star slots started without keywords
    # (the method twin of the post-pack dict fill).
    'generator_method_no_kwarg': (
        'class G:\n'
        '    def gen(self, n: Int, *xs: Int, **kw: Int) -> Int:\n'
        '        yield n\n'
        '        for x in xs:\n'
        '            yield x\n'
        '        yield len(kw)\n'
        '\n'
        'def main():\n'
        '    for v in G().gen(2, 3):\n'
        '        print(v)\n'
        '\n'
        'main()\n'
    ),
    # CAPTURING nested generators (66a707efc capture-splitting, pinned
    # 2026-12-13 a20n92): the nested gen reads `k` from the enclosing
    # scope, so coro appends a trailing `__cap_k` box slot at every call
    # site. The generator-start binder must split that capture arg off,
    # bind/pad/pack the USER call, then append the capture last -- in
    # both the binder (spread) and positional paths. Measured before the
    # capture-splitting: gcc "too few arguments ... expected 4, have 3".
    'capturing_plain': (
        'def main():\n'
        '    k = 10\n'
        '    def gen(n: Int, *xs: Int, **kw: Int) -> Int:\n'
        '        yield n + k\n'
        '        for x in xs:\n'
        '            yield x + k\n'
        '        yield len(kw)\n'
        '    for v in gen(2):\n'
        '        print(v)\n'
        '\n'
        'main()\n'
    ),
    'capturing_star_literal': (
        'def main():\n'
        '    k = 10\n'
        '    def gen(n: Int, *xs: Int, **kw: Int) -> Int:\n'
        '        yield n + k\n'
        '        for x in xs:\n'
        '            yield x + k\n'
        '        yield len(kw)\n'
        '    for v in gen(2, *[3, 4]):\n'
        '        print(v)\n'
        '\n'
        'main()\n'
    ),
    'capturing_spread': (
        'def main():\n'
        '    k = 10\n'
        '    def gen(n: Int, *xs: Int, **kw: Int) -> Int:\n'
        '        yield n + k\n'
        '        for x in xs:\n'
        '            yield x + k\n'
        '        yield len(kw)\n'
        '    for v in gen(2, 3, **{"a": 1}):\n'
        '        print(v)\n'
        '\n'
        'main()\n'
    ),
    'capturing_explicit_kw': (
        'def main():\n'
        '    k = 10\n'
        '    def gen(n: Int, *xs: Int, **kw: Int) -> Int:\n'
        '        yield n + k\n'
        '        for x in xs:\n'
        '            yield x + k\n'
        '        yield len(kw)\n'
        '    for v in gen(2, 3, a=1):\n'
        '        print(v)\n'
        '\n'
        'main()\n'
    ),
    'capturing_spread_only': (
        'def main():\n'
        '    k = 10\n'
        '    def gen(n: Int, *xs: Int, **kw: Int) -> Int:\n'
        '        yield n + k\n'
        '        for x in xs:\n'
        '            yield x + k\n'
        '        yield len(kw)\n'
        '    for v in gen(2, **{"a": 1}):\n'
        '        print(v)\n'
        '\n'
        'main()\n'
    ),
    'capturing_no_star_spread': (
        'def main():\n'
        '    k = 10\n'
        '    def gen(n: Int, **kw: Int) -> Int:\n'
        '        yield n + k\n'
        '        yield len(kw)\n'
        '    for v in gen(2, **{"a": 1}):\n'
        '        print(v)\n'
        '\n'
        'main()\n'
    ),
    'capturing_in_method': (
        'class G:\n'
        '    def m(self):\n'
        '        k = 10\n'
        '        def gen(n: Int, *xs: Int, **kw: Int) -> Int:\n'
        '            yield n + k\n'
        '            for x in xs:\n'
        '                yield x + k\n'
        '            yield len(kw)\n'
        '        for v in gen(2, 3, **{"a": 1}):\n'
        '            print(v)\n'
        '\n'
        'def main():\n'
        '    G().m()\n'
        '\n'
        'main()\n'
    ),
    # A keyword-only parameter BETWEEN the pack and the `**kw` dict,
    # capturing (`def gen(n, *xs, b=5, **kw)`): the binder's old
    # trailing-stars guard declined it (star slot index < name count),
    # the positional fallback packed the spread dict into `*xs`, `b`
    # took its default and `len(kw)` was 0 (measured `12,3,<ptr>,5,0`).
    # The binder now maps each name to its C slot skipping the pack and
    # dict slots (`_name_slots` in `_try_lower_call_with_dict_spreads`).
    'capturing_kwonly_spread': (
        'def main():\n'
        '    k = 10\n'
        '    def gen(n: Int, *xs: Int, b: Int = 5, **kw: Int) -> Int:\n'
        '        yield n + k\n'
        '        for x in xs:\n'
        '            yield x\n'
        '        yield b\n'
        '        yield len(kw)\n'
        '    for v in gen(2, 3, **{"b": 7, "a": 1}):\n'
        '        print(v)\n'
        '\n'
        'main()\n'
    ),
    # The same kwonly-between-pack-and-dict shape on a FREE generator
    # and on a plain function: the free plain call used to bind `b`
    # correctly but leak it into `**kw` too (len(kw)==2, measured).
    'generator_kwonly_spread': (
        'def gen(n: Int, *xs: Int, b: Int = 5, **kw: Int) -> Int:\n'
        '    yield n\n'
        '    for x in xs:\n'
        '        yield x\n'
        '    yield b\n'
        '    yield len(kw)\n'
        '\n'
        'def main():\n'
        '    for v in gen(2, 3, **{"b": 7, "a": 1}):\n'
        '        print(v)\n'
        '\n'
        'main()\n'
    ),
    'plain_kwonly_after_pack_spread': (
        'def f(a, *xs, b=5, **kw):\n'
        '    return str(a) + "|" + str(len(xs)) + "|" + str(b) + "|" + str(len(kw))\n'
        '\n'
        'print(f(1, 2, **{"b": 7, "a2": 1}))\n'
        'print(f(1, 2, **{"a2": 1}))\n'
    ),
    # str values through the spread (the char* pop accessor).
    'spread_str_values': (
        'def label(name, sep, tail):\n'
        '    return name + sep + tail\n'
        '\n'
        'print(label(**{"name": "n", "sep": "-", "tail": "!"}))\n'
    ),
}


def reference_half(scratch: str) -> list:
    """Return a list of failure messages; empty when every shape matches CPython."""
    fails = []
    fire = os.path.join(HERE, 'fire.py')
    for name, src in PROGRAMS.items():
        path = os.path.join(scratch, name + '.mojo')
        with open(path, 'w') as f:
            f.write(src)
        ref = subprocess.run([sys.executable, fire, 'run', path],
                             cwd=scratch, capture_output=True, text=True)
        py = subprocess.run([sys.executable, path],
                             cwd=scratch, capture_output=True, text=True)
        if (ref.stdout, ref.returncode) != (py.stdout, py.returncode):
            fails.append('%s: fire.py run gave (%r, rc=%d), CPython gave (%r, rc=%d)'
                         % (name, ref.stdout, ref.returncode, py.stdout, py.returncode))
    return fails


def compiler_half(scratch: str) -> list:
    """Return a list of failure messages; empty when the REFERENCE COMPILER's
    executable matches CPython on every pinned shape (the doc's six plus the
    family the 2026-12-11 binder fix repaired)."""
    fails = []
    fire = os.path.join(HERE, 'fire.py')
    for name, src in list(PROGRAMS.items()) + list(FAMILY_PROGRAMS.items()):
        path = os.path.join(scratch, name + '.mojo')
        with open(path, 'w') as f:
            f.write(src)
        py = subprocess.run([sys.executable, path],
                             cwd=scratch, capture_output=True, text=True)
        exe = os.path.join(scratch, name + '.exe')
        bld = subprocess.run([sys.executable, fire, 'build', '-o', exe, path],
                             cwd=scratch, capture_output=True, text=True)
        if bld.returncode != 0:
            tail = (bld.stderr or bld.stdout).strip().splitlines()
            fails.append('%s: fire.py build failed rc=%d: %s'
                         % (name, bld.returncode, tail[-1] if tail else ''))
            continue
        run = subprocess.run([exe], cwd=scratch, capture_output=True, text=True)
        if (run.stdout, run.returncode) != (py.stdout, py.returncode):
            fails.append('%s: compiled gave (%r, rc=%d), CPython gave (%r, rc=%d)'
                         % (name, run.stdout, run.returncode, py.stdout, py.returncode))
    return fails


def selfhost_half(out_dir: str, scratch: str) -> list:
    """Return a list of failure messages; empty when every shape probes clean."""
    exe = os.path.join(out_dir, 'mojo_selfhost')
    if not os.path.isfile(exe):
        return ['no self-hosted binary at %s' % exe]
    paths = []
    for name, src in PROGRAMS.items():
        path = os.path.join(scratch, name + '.mojo')
        with open(path, 'w') as f:
            f.write(src)
        paths.append(path)
    probe = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'selfhost_probe.py'),
         'probe', out_dir] + paths,
        capture_output=True, text=True)
    fails = []
    seen = 0
    for line in probe.stdout.splitlines():
        m = re.match(r'^(\S+)\s+rc=(-?\d+)\s+\S+\s+(identical|DIFFERENT)', line)
        if not m:
            continue
        seen += 1
        name, rc, verdict = m.group(1), int(m.group(2)), m.group(3)
        if rc != 0 or verdict != 'identical':
            fails.append('%s: rc=%d verdict=%s' % (name, rc, verdict))
    if seen != len(PROGRAMS):
        fails.append('probe reported %d of %d programs:\n%s'
                     % (seen, len(PROGRAMS), probe.stdout + probe.stderr))
    return fails


def main() -> int:
    scratch = os.path.join(HERE, '.tmp')
    os.makedirs(scratch, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as d:
        fails = reference_half(d)
        if fails:
            print('FAIL (reference, fire.py run vs CPython):')
            for f in fails:
                print('  ' + f)
            return 1
        print('PASS: reference, %d shapes match CPython' % len(PROGRAMS))

        fails = compiler_half(d)
        if fails:
            print('FAIL (compiler, fire.py build + run vs CPython):')
            for f in fails:
                print('  ' + f)
            return 1
        print('PASS: compiler, %d shapes match CPython'
              % (len(PROGRAMS) + len(FAMILY_PROGRAMS)))

        out_dir = os.environ.get('SELFHOST_OUT', '')
        if not out_dir:
            print('FAIL: SELFHOST_OUT is unset; point it at a directory holding a '
                  'mojo_selfhost built by tools/selfhost_probe.py build')
            return 1
        fails = selfhost_half(os.path.abspath(out_dir), d)
        if fails:
            print('FAIL (self-hosted):')
            for f in fails:
                print('  ' + f)
            return 1
        print('PASS: self-hosted, %d shapes identical, rc=0' % len(PROGRAMS))
    return 0


if __name__ == '__main__':
    sys.exit(main())
