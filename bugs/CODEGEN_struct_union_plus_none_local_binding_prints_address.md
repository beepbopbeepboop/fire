# CODEGEN: a local bound to a struct-union callee that ALSO has a `None` arm prints struct pointers as digits and None as `0`

Found 2026-12-10 while fixing the parser-shaped spurious-`None` bug: a method
whose returns mix several struct types and `None` answered `r is None` False
(the `is None` half of that repro). This is a DIFFERENT defect, in the bind of
the call result, and it is pre-existing: the `repr`/`is None` of the program
below is the same with and without that fix.

## Repro

```python
from dataclasses import dataclass

@dataclass
class Pos:
    line: int

@dataclass
class Tok:
    text: str

def node(kind):
    if kind == 0:
        return Pos(1)
    if kind == 1:
        return Tok('t')
    return None

def probe(kind):
    r = node(kind)
    print(repr(r))
    print(r is None)

def main():
    probe(0)
    probe(1)
    probe(2)

main()
```

CPython: `Pos(line=1)`, `False`, `Tok(text='t')`, `False`, `None`, `True`.
Compiled on HEAD + the parser fix:

```
4306440848
False
4306442736
False
0
True
```

So `repr(local)` prints the struct pointer's address and the `None` arm prints
`0` (the local was unboxed), while `is None` happens to be True because the
unboxed None box is the bare word 0.

Related shape that does NOT reproduce: the same two-struct return WITHOUT a
`None` arm (`def pick(flag): ... return Node/Leaf`), and the same three arms as
a METHOD (`self.pick(k)`) — in both, the local keeps the raw pointer word with
the struct-union mark and `repr(local)` dispatches on the object's tag (pinned
by `gimple_repr_struct_union_returns` and `gimple_struct_union_word_is_none`).

## Cause (measured from the generated C)

`node` is recorded BOTH in `_ret_struct_union` (`funcs_shared.returns_struct_union`:
two unrelated struct roots, plus arms that `None` is allowed on) and in
`_ret_boxed_word_funcs` (`emit_stmts`' return handler, because the arm set is
not "every arm a raw struct pointer"). `emit_calls._emit_call` runs both marks:

- line ~16571 `fname_raw in gen._ret_struct_union` -> `_word_mark_struct_union(t)`;
- line ~16590 `fname_raw in gen._ret_boxed_word_funcs` -> `_word_mark_boxed(t)`
  + `_word_mark_maybe_none(t)` + `_word_mark_dyn(t)`, whose KIND (Box) replaces
  the DynWord kind the union mark set.

The bind (`emit_stmts._gen_stmt_AssignStmt`) then sees `_word_bind_box(v)` and
emits `r = mojo_box_word(<call temp>)`, creating a fresh temp with NO facts:

```
_t1 = node_9f63a2 (kind);
_t2 = mojo_box_word (_t1);   /* _t2 and r get no WordFacts at all */
r = _t2;
```

`repr(r)` therefore goes through `mojo_repr_word` (digits) instead of
`_mojo_dispatch_repr`, and the None arm's box has been turned into the bare 0.
The method path does not take this bind: a method's result is not in
`_ret_boxed_word_funcs` for this shape, so `r = _t1` keeps the whole word and
the struct-union flag.

## Next step

Decide the ONE representation for "a callee whose arms mix unrelated struct
pointers AND `None`" and make both marks agree, rather than letting
`_ret_boxed_word_funcs` silently win:

1. Measure which of the two sets actually contains the callee in the repro
   above (add a temporary print at both marks in `_emit_call`), and why the
   return handler records it as a boxed word (`emit_stmts`' return arm:
   `_ret_boxed_word_funcs` is written where the join of the arms is a word and
   at least one arm has a kind — the `None` arm is that arm here).
2. Then pick: either (a) `returns_struct_union` excludes a callee whose non-None
   arms are all raw struct pointers from the boxed-word set (the None arm is the
   shared box, so the word is "raw pointer or None box", which
   `_lbt_boxed_none_compare` already answers by kind, and `repr` must ask
   `mojo_is_boxed` before `_mojo_dispatch_repr`), or (b) the boxed-word set wins
   and the None arm's handling must survive `mojo_box_word` at the bind (keep
   the box for these names, like a tagged word: then `repr` must render a box
   holding a struct pointer by its type tag, which is the missing runtime arm).
   (a) is smaller and matches what the method path already does.
3. Pin it with a compiled-vs-CPython case: the repro above, plus
   `xs = [r]; print(repr(xs))` and the `is None`/`== None` polarities, next to
   `test_repr_of_struct_union_return_results_and_their_list` in
   `test_gimple_runner.py`.

`## Done when`: the repro prints exactly what CPython prints, both when the
callee is a plain function and when it is a method, and the pinning case runs
in `test_gimple_runner.py`.
