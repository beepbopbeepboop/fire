# The interpreter prints a `*args` pack as a list, not a tuple

`fire.py run` (the interpreter, `myinterpreter.py`) binds a `*args` parameter to a plain
list, so printing the parameter shows list brackets where CPython shows tuple
parentheses (and no single-element trailing comma). The compiled path is correct on this
shape — measured below — so this is an interpreter-only divergence from the oracle, and
per CLAUDE.md a new interpreter-oracle bug is pinned in `test_interp_oracle.py`, not in
`test_runtime_diff.py`.

Found while rescuing the GIR part8 family (the `*extra` slot padded with 0; reference
fix `8cb45b5f2`, closed `0ff8cd40a` with its doc deleted after a from-tree self-hosted
build reported `identical` for `params/30`). That closure's evidence is `.ci` TEXT —
the probe never runs the program and never compares stdout — and the compiled path is
right here anyway, so this gap was invisible to it. This is a separate defect in a
separate engine, not a reopening of part 8 (umbrella: `bugs/focus/GIR_selfhost_worklist.md`).

## Measured (master tip 908efc772, 2026-12-14, worktree work-11227)

Repro (valid Mojo AND valid Python):

    def f(*extra):
        print(len(extra), extra)

    def main():
        f()
        f(1, 2)
        f(9)

    main()

- `python3 fire.py run <repro>` prints:

      0 []
      2 [1, 2]
      1 [9]

- CPython (`python3 -I <repro>`) prints:

      0 ()
      2 (1, 2)
      1 (9,)

- Compiled path: `python3 tools/memslot.py --gb 8 --label tup -- python3 fire.py build
  -o .tmp/tup_compiled <repro>` (exit 0, peak 1.0 GB), then run the binary:

      0 ()
      2 (1, 2)
      1 (9,)

  identical to CPython.

`tools/pydiff_corpus/params/30_kwargs_dict_collect.py` shows the same single gap: the
interpreter-vs-CPython stdout diff is ONLY the `extra` lines (`extra 0 []` vs
`extra 0 ()`, `extra 2 [2, 3]` vs `extra 2 (2, 3)`, `extra 1 [8]` vs `extra 1 (8,)`);
every other value (retries, verbose, the `opt` collection) matches. Note CPython's
single-element trailing comma `(8,)`.

## Expected

`fire.py run` prints `()` / `(1, 2)` / `(9,)`: CPython's `*args` is a tuple, and this
tree's compiled path presents the pack as a tuple-marked list whose repr prints with
parentheses. The interpreter is the odd engine out.

## Where it comes from (measured, not guessed)

Do NOT chase the runtime or the codegen — the compiled path is clean:

- The generated C marks the pack at the call site and again inside the callee
  (`mojo_mark_as_tuple`), and the repr helpers read that mark: `mojo_repr_list_kinds`
  (`runtime/fire_runtime.c:16905`, `_is_tup = l && mojo_is_tuple(l)`, parens plus the
  single-element trailing comma) and the uniform helpers beside it
  (`mojo_repr_list_doubles` :16424, `mojo_repr_list_ints` :16470,
  `mojo_repr_list_bools` :16501, ...); `mojo_is_tuple` at `runtime/fire_runtime.c:5483`.
- The interpreter builds the pack as a plain list: `myinterpreter.py:3270-3276`
  (`_rest = []`, append the leftover positionals in a plain loop,
  `func_scope.define(_var_pos_name, _rest)`). A plain list reprs with brackets and has
  no trailing comma. (The `**kwargs` side, `myinterpreter.py:3277-3281`, binds a dict —
  CPython's `**kw` is a dict too; read, not measured here.)

## Next step

1. Pin the case in `test_interp_oracle.py`'s CORPUS: the repro above minus the trailing
   `main()` call (the runner appends it; the program defines `main` and does not call
   it itself). The text is valid in both languages, so it fits the corpus promise, and
   it is RED today on all three lines (measured above).
2. Fix the binding at `myinterpreter.py:3270-3276`. Preferred direction: bind a real
   Python tuple — CPython's repr (including the `(9,)` trailing comma), `len`,
   iteration and indexing then come free, and immutability matches too. Constraints to
   check before choosing: `myinterpreter.py` is SELF-HOSTED (the comment above the
   binding site says plain loops are what that compiler lowers reliably), and the
   engine's value model treats list as the sequence everywhere else (e.g. the
   append-on-tuple diagnostics at `myinterpreter.py:306-309`, the parameter-type
   coercion below the binding site) — a tuple value must survive those paths. If the
   engine cannot carry a tuple, the fallback is a list the print path renders like a
   tuple, which is weaker: equality/iteration semantics then need a hand audit.
3. Audit the operations the corpus can express on the pack (`len`, indexing, iteration,
   repr, equality against a literal tuple) against CPython; the pin covers repr and len.
4. Delete this doc in the commit that fixes it, with
   `python3 tools/dangling_doc_refs.py --ratchet` clean.
