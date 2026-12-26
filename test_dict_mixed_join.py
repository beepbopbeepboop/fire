#!/usr/bin/env python3
"""A dict whose values disagree on kind is joined to 'mixed', literal or store, so no typed accessor misreads a slot.

Regression for the silent wrong answer `d = {"a": "s", "b": 2}; x = d["b"]; print(x + 1)`, which printed 1 (the slot
read as a string) instead of 3 (CPython). Runs through the gimple harness.

Two shapes of the same answer are pinned, because they are decided by two different passes: a FUNCTION-LOCAL dict,
where the store-side join runs as the store is lowered, and a MODULE-LEVEL one, where Phase 1.7's pre-scan has to
join the subscript stores into the literal's recorded kind and re-type the globals bound to that dict's reads — a
global bound `x = d['b']` was declared `char *` (the literal's first kind) while its own read emitted the boxed
accessor, so `x + 1` became string concatenation. The alias and store-in-a-function cases are the same global shape
reached by the two routes that hid it; the `*_unchanged` cases are the guards that pass before and after.

    python3 test_dict_mixed_join.py
"""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_gimple_runner import compile_mojo_to_gimple_exe, run_executable_stdout

CASES = [
    ("literal_str_then_int_arith",
     'def main():\n    d = {"a": "s", "b": 2}\n    x = d["b"]\n    print(x + 1)\n', "3\n"),
    ("store_str_then_int_arith",
     'def main():\n    d = {"a": "s"}\n    d["b"] = 2\n    x = d["b"]\n    print(x + 1)\n', "3\n"),
    ("uniform_int_unchanged",
     'def main():\n    d = {"a": 1, "b": 2}\n    print(d["b"] + 1)\n', "3\n"),
    ("toplevel_each_kind_print",
     "d = {}\nd['n'] = None\nd['z'] = 0\nd['b'] = False\nd['f'] = 1.5\nprint(d['n'], d['z'], d['b'], d['f'])\n",
     "None 0 False 1.5\n"),
    ("toplevel_str_then_int_arith",
     "d = {'a': 's'}\nd['b'] = 2\nx = d['b']\nprint(x + 1)\n", "3\n"),
    # The same bind reached through an ALIAS: the toplevel name's type has to
    # follow its target's joined answer, not the literal's first kind.
    ("toplevel_alias_of_mixed_read_arith",
     "d = {'a': 's'}\nd['b'] = 2\nx = d['b']\ny = x\nprint(y + 1)\n", "3\n"),
    # ...and when the joining store happens inside a FUNCTION body, which the
    # Phase 1.7 store-hit collection reaches before the module level read.
    ("toplevel_store_in_function_then_read_arith",
     "d = {'a': 's'}\ndef f():\n    d['b'] = 2\nf()\nx = d['b']\nprint(x + 1)\n", "3\n"),
    # A uniform int-valued global dict must NOT be joined to mixed by the
    # re-resolution: its read keeps the integer accessor.
    ("toplevel_uniform_int_unchanged",
     "d = {'a': 1, 'b': 2}\nx = d['b']\nprint(x + 1)\n", "3\n"),
    ("uniform_str_unchanged",
     'def main():\n    d = {"a": "x", "b": "y"}\n    print(d["a"])\n    print(str(d["b"]))\n', "x\ny\n"),
    # A BOOL-typed local (a comparison result) is a bool value kind, so a
    # literal mixing it with a str value is 'mixed': its read takes the boxed
    # accessor and the bool slot is not read as a string (printed None).
    ("bool_local_value_mixed_with_str_read",
     'def main():\n    o = 3 > 4\n    d = {"k": o, "s": "v"}\n    print(d["k"], d["s"])\n', "False v\n"),
    # A bool-typed local as a dict KEY: the read, the delete and `in` spell it
    # as the bool-marked key (the integer 1/0 domain), not `(char *)o`, a NULL
    # key that raised KeyError: None.
    ("bool_local_key_read",
     'def main():\n    o = 3 > 4\n    d = {o: "v"}\n    print(d[o])\n', "v\n"),
    ("bool_local_key_del_and_in",
     'def main():\n    o = 3 > 4\n    d = {"k": 1, o: "v"}\n    del d[o]\n    print(len(d), o in d)\n', "1 False\n"),
    # `in` with a PRESENT bool needle: the membership test takes the same
    # bool-marked key. The unmarked `(char *)o` cast of a 1 segfaulted.
    ("bool_local_key_in_present",
     'def main():\n    o = 3 > 4\n    d = {o: "v", "k": 2}\n    print(o in d, (not o) in d)\n', "True False\n"),
    # A dict SUBCLASS instance: the subscript READ spelled the key through
    # `_ls_dict_subclass`, which dropped the key expression like the plain-dict
    # read did before it -- a `_Bool` key fell to the `(char *)o` cast, so the
    # store and the read disagreed (a miss for `o = False`, a segfault for
    # `o = True`). Fixed 2026-12-24: the read passes the key node and the
    # transient ownership, and the `__missing__` arm resolves the key to a
    # stable form (its method receives the key and may keep it).
    ("bool_local_key_dict_subclass_read",
     'class D(dict):\n    def __missing__(self, k):\n        return "miss"\n\n'
     'def run(n):\n    o = n > 100\n    d = D()\n    d[o] = "v"\n    print(d[o])\nrun(0)\n',
     "v\n"),
    # The True-valued bool key: the `(char *)o` cast of a 1 was a wild pointer
    # the contains probe dereferenced.
    ("bool_key_true_dict_subclass",
     'class D(dict):\n    def __missing__(self, k):\n        return "miss"\n\n'
     'def main():\n    o = 3 > 2\n    d = D()\n    d[o] = "yes"\n    print(d[o], d[o] == "yes")\n',
     "yes True\n"),
    # `in` on a subclass instance: the same dropped key expression on the
    # needle (the plain-dict `in` arm already passed it).
    ("bool_local_key_dict_subclass_in",
     'class D(dict):\n    def __missing__(self, k):\n        return "miss"\n\n'
     'def main():\n    o = 3 > 4\n    d = D()\n    d[o] = "v"\n'
     '    print(o in d, (not o) in d, len(d))\n',
     "True False 1\n"),
    # Repeat reads: the `__missing__` arm's key is used by the contains probe
    # AND the slot read, so it is resolved to a stable form first and the hit
    # branch's slot read releases it after its last use -- the pool recycles
    # the block and every read still finds the entry.
    ("bool_local_key_dict_subclass_loop",
     'class D(dict):\n    def __missing__(self, k):\n        return "miss"\n\n'
     'def main():\n    o = 3 > 4\n    d = D()\n    d[o] = "v"\n'
     '    for i in range(3):\n        print(d[o])\n',
     "v\nv\nv\n"),
    # A genuinely absent bool key still reaches `__missing__` (the stable key
    # survives the contains probe without crashing).
    ("bool_key_dict_subclass_absent_missing",
     'class D(dict):\n    def __missing__(self, k):\n        return "miss"\n\n'
     'def main():\n    o = 3 > 4\n    d = D()\n    d["x"] = "v"\n    print(d[o])\n',
     "miss\n"),
    # A subclass WITHOUT `__missing__`: the boxed-subscript arm spells the key
    # the same way (and keeps it alive for the read's record).
    ("bool_key_dict_subclass_no_missing",
     'class D(dict):\n    pass\n\n'
     'def main():\n    o = 3 > 4\n    d = D()\n    d[o] = "v"\n    print(d[o])\n',
     "v\n"),
    # A TUPLE key on a subclass with `__missing__`: the read side now passes
    # word_ok, and the arm's lookups go through the `_kw` twins -- the same
    # CONTENT key the store wrote (it used to probe the tuple's address).
    ("tuple_key_dict_subclass_read",
     'class D(dict):\n    def __missing__(self, k):\n        return "miss"\n\n'
     'def main():\n    d = D()\n    k = ("a", "b")\n    d[k] = "tv"\n'
     '    print(d[k], k in d)\n',
     "tv True\n"),
]


def main():
    failed = 0
    for name, src, expected in CASES:
        exe = None
        try:
            exe = compile_mojo_to_gimple_exe(src)
            out = run_executable_stdout(exe)
        except Exception as e:
            print("FAIL %s: %s" % (name, str(e).splitlines()[0][:160]))
            failed += 1
            continue
        finally:
            if exe:
                try:
                    os.unlink(exe)
                except OSError:
                    pass
        if out == expected:
            print("PASS %s" % name)
        else:
            print("FAIL %s: expected %r, got %r" % (name, expected, out))
            failed += 1
    print("%d failure(s)" % failed)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
