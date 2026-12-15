#!/usr/bin/env python3
"""GIR self-host worklist part 8: a `*extra` slot must hold exactly the extra
positional arguments -- an EMPTY tuple when there are none, never a padded 0.

Bug: GIR self-host worklist part 8, "`*extra` slot padded with 0" (closed
2026-12-14, a20n421 lane). The reference-side loci are the two missing-argument padding
loops (`_lnc_pad_args` in emit_calls.py and its statement-level twin in
emit_stmts.py): when neither vararg packer ran for a call, the concrete
`*args` slot (`MojoList *`) fell through to the generic pad and was bound
to a typed NULL/`0`, and the plain-call packer `_pack_kwargs_slot_call`
built the pack without the tuple mark every other pack site emits. Both
now pad/build an empty `mojo_list_new()` marked as a tuple.

The cases below are the params/30 shapes run end to end (compile to a
native exe through the gimple harness, run, compare stdout with CPython's,
checked 2026-12-13): no-extra calls give `len(extra) == 0` and `()`, the
defaulted fixed/keyword-only parameters take their declared defaults
(`retries=3`, `verbose=False`), a keyword spelled like the pack
(`extra=9`) lands in `**options`, and the bare-statement form (the twin
padding loop) behaves identically. Two further cases pin the dict-spread
binder's tagged pop: a `*`+`**` spread call that leaves `verbose` to its
`False` default, and a `False` supplied by the spread dict itself -- both
printed `True` until `_pop_spread_param` marked its tagged result.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gimple_runner import compile_mojo_to_gimple_exe
from exec_budget import run_captured  # noqa: E402

CONFIGURE = (
    'def configure(name, retries=3, *extra, verbose=False, **options):\n'
    '    print("name", name, "retries", retries)\n'
    '    print("extra", len(extra), extra)\n'
    '    print("verbose", verbose)\n'
    '    for k in sorted(options.keys()):\n'
    '        print("opt", k, options[k])\n'
    '    return len(options)\n'
)

CASES = [
    (
        'no_extra_value_call',
        CONFIGURE +
        'def main():\n'
        '    print(configure("a"))\n'
        'main()\n',
        'name a retries 3\n'
        'extra 0 ()\n'
        'verbose False\n'
        '0\n',
    ),
    (
        'extras_and_kwargs',
        CONFIGURE +
        'def main():\n'
        '    print(configure("c", 1, 2, 3, mode="fast", level=-1))\n'
        'main()\n',
        'name c retries 1\n'
        'extra 2 (2, 3)\n'
        'verbose False\n'
        'opt level -1\n'
        'opt mode fast\n'
        '2\n',
    ),
    (
        'no_extra_bare_statement',
        CONFIGURE +
        'def main():\n'
        '    configure("b", 0, verbose=True)\n'
        'main()\n',
        'name b retries 0\n'
        'extra 0 ()\n'
        'verbose True\n',
    ),
    (
        'pack_name_keyword_goes_to_options',
        CONFIGURE +
        'def main():\n'
        '    print(configure("a", extra=9))\n'
        'main()\n',
        'name a retries 3\n'
        'extra 0 ()\n'
        'verbose False\n'
        'opt extra 9\n'
        '1\n',
    ),
    (
        'no_extra_keyword_only_default',
        CONFIGURE +
        'def main():\n'
        '    print(configure(name="d", color=None))\n'
        'main()\n',
        'name d retries 3\n'
        'extra 0 ()\n'
        'verbose False\n'
        'opt color None\n'
        '1\n',
    ),
    (
        # params/30's last call verbatim: a `*` spread plus a `**` spread
        # leaves the keyword-only `verbose` to its `False` default. The
        # dict-spread binder bound it through `mojo_dict_pop_tagged` and
        # `_box_param_call_args` then boxed the already-tagged word a
        # second time, printing `verbose True` (a20n92 admitted this shape
        # to that binder; measured WRONG by pydiff at the 2026-12-12+
        # tree, OK at 8cb45b5f2).
        'star_and_dict_spread_kwonly_default',
        CONFIGURE +
        'def main():\n'
        '    print(configure("g", *[9, 8], **{"x": 1}))\n'
        'main()\n',
        'name g retries 9\n'
        'extra 1 (8,)\n'
        'verbose False\n'
        'opt x 1\n'
        '1\n',
    ),
    (
        # The hit twin of the case above: `False` supplied BY the spread
        # dict must stay `False` (the pop already answers it boxed).
        'dict_spread_false_hit',
        CONFIGURE +
        'def main():\n'
        '    print(configure("a", **{"verbose": False}))\n'
        'main()\n',
        'name a retries 3\n'
        'extra 0 ()\n'
        'verbose False\n'
        '0\n',
    ),
]


def run_case(src: str) -> tuple[int, str, str]:
    exe = compile_mojo_to_gimple_exe(src)
    r = run_captured([exe], text=True)
    return r.returncode, r.stdout, r.stderr


def main() -> int:
    failures = []
    for name, src, expected in CASES:
        rc, out, err = run_case(src)
        if rc != 0 or out != expected:
            failures.append((name, rc, out, expected, err))
    for name, rc, out, expected, err in failures:
        print(f"FAIL {name}: rc={rc}")
        print(f"  expected: {expected!r}")
        print(f"  got:      {out!r}")
        if err:
            print(f"  stderr:   {err.strip()}")
    if failures:
        return 1
    print(f"OK: {len(CASES)} vararg-empty-pack cases match CPython")
    return 0


if __name__ == "__main__":
    sys.exit(main())
