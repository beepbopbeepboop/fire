# CODEGEN: the dispatched for-loop's dict arm iterates keys as `char *` string reprs — arithmetic on the loop key is silently wrong for both str and int keys

## Status (2026-12-11 — refiled from the dropped rescue branch; measured on master bdca866cf)

**Lineage.** Found 2026-11-01 while fixing the dispatched-for-loop shared-variable
regression on branch `work/fix-rescue-codegen-dispatched-for-loop-shares-one-var-betwee`
(commit 32d755207), which filed it under the slug
CODEGEN_dispatched_for_loop_floordiv_on_str_arm — a doc that never landed on master.
That branch was DROPped 2026-12-11 as obsolete (every code fix it carried is on
master in evolved form; its behaviour is pinned by test_reg_dispatched_for_loop.py,
which passes on master 11/11). This doc refiles the one piece of the branch that
master never received, widened by what measuring it on today's master shows.

The old doc's subject: `//` on a dispatched for-loop variable in the DICT arm
lowered to `__mojo_floordiv (i, 2)` with `i` a `char *` (the dict's keys), and gcc
rejected it — `makes integer from pointer without a cast` — a LOUD compile error.

On today's master the same path COMPILES and is SILENTLY WRONG (exit 0, garbage
value) — a worse failure mode than the one the old doc recorded — and the scope is
wider: it is not `//`-specific and not str-key-specific.

### Measurements on master (bdca866cf, 2026-12-11)

All programs compiled through `test_gimple_runner.compile_mojo_to_gimple_exe` and
compared against CPython run on the same source. Shared head:

```python
class Owner:
    def __init__(self, items):
        self._items = items
    def read(self):
        return Reader(self._items).items
```

(For the dict cases `read` returns the dict itself: `return self._items`.)

**A — str-keyed dict, `//` (the old doc's subject).**
`o = Owner({'a': 1, 'b': 2})` … `for k in o.read(): t = t + k // 2` … `print(t)`:
- CPython: rc 1, `TypeError: unsupported operand type(s) for //: 'str' and 'int'`.
- compiled: rc 0, prints `4320927352` — the key POINTER floor-divided.

Generated C (dict arm, master):

```
_t12 = mojo_dict_iter_key (_t9);
k = (char *) _t12;
_t13 = (int64_t)k;              /* pointer -> int64_t identity cast */
_t14 = __mojo_floordiv (_t13, 2);
_t15 = mojo_add_words (t, _t14);
```

The `(int64_t)k` cast is what turned November's gcc rejection into a silent value.

**B — INT-keyed dict, same loop shape.** `o = Owner({1: 'x', 3: 'y'})`:
- `for k in o.read(): print(k)` → `1\n3\n` — correct, but only by coincidence (see C).
- `t = t + k // 2` → CPython `1`; compiled `4382040760` (pointer garbage).
- `t = t + k % 2` → CPython `2`; compiled `433637862432` (garbage).
- `print(k * 2)` → CPython `2\n6\n`; compiled `11\n33\n` — STRING REPETITION of
  `"1"`/`"3"`, i.e. the int key arrived as its decimal string repr.

**C — what the dict arm's key actually is.** `print(len(k), type(k))` over
`{1: 'x', 3: 'y'}`:
- CPython: rc 1, `TypeError: object of type 'int' has no len()`.
- compiled: rc 0, `1 49\n1 51\n` — `len("1") == 1`, and `type(k)` answers 49/51,
  the ASCII codes of `'1'`/`'3'`.

The dict arm iterates `mojo_dict_iter_key` (a `const char *`) and lowers the whole
body against the key's STRING REPRESENTATION. An int key reaches the body as its
decimal string; every operation on it is a string operation.

**D — str-keyed siblings (scope of the operator set).**
- `print(k * 2)` over `{'a': 1, 'b': 2}` → `aa\nbb\n` — CORRECT (repetition matches
  CPython; the one operator the string-repr lowering happens to get right).
- `print(k % 2)` → `a2\nb2\n`, rc 0; CPython raises `TypeError` (not all arguments
  converted during string formatting). Silently wrong.

So in the dict arm EVERY measured arithmetic op on the loop key is silently wrong
versus CPython (exit 0): `//` is pointer floor-division for both key kinds, `%` is
garbage/string-formatting, `*` is string repetition (wrong for int keys), and
CPython's TypeErrors (`str // int`, `str % int`, `len(int)`) are never raised.

### What is NOT broken — do not conflate

- The LIST arm: the old doc's own repro was `Owner([7, 9])` with `i // 2`; that is
  correct on master and pinned as `int_list_floordiv` in
  test_reg_dispatched_for_loop.py (11/11 pass on master). The branch's
  `emit_infra.py` `_float_param_arith` bare-operand fix is on master in evolved
  form (the "Operands are bare names" comment).
- `print(k)` over a str-keyed dict: pinned as `str_keyed_dict_print`, passes.
- The shared-variable bug itself (one C variable declared by both arms): fixed on
  master a different way from the branch — `_gen_for_list`'s slot-kinds machinery
  (`_word_has_slot_kinds`, forced int64_t redeclares, `_dyn_word_locals`) inside
  the shared dispatch, not per-arm variables. Pinned by the same test.

### Root-cause direction

Two stacked defects in the dict arm of `_gen_for_iter`
(mojo/backend_gimple/emit_loops.py):

1. **Key kind is lost.** The arm reads keys through `mojo_dict_iter_key` and
   declares the loop variable `char *`, so the body is lowered against a string
   representation regardless of the dict's recorded key kind (probe C: int keys
   arrive as decimal strings). Measure how MojoDict stores keys at run time
   (runtime/fire_runtime.c: `mojo_dict_iter_key`, the int/str key insertion
   paths) before designing: the list arm's per-slot kinds recording is the model
   to check the dict against.
2. **Arithmetic on the key word bypasses the run-time kind select** the list arm
   uses (`_float_param_arith` / the tagged-word paths): `//` reaches the integer
   helper on a cast pointer, `%` reaches string formatting. And CPython raises
   TypeError for `str // int` / `str % int` — a full fix must decide how the
   compiled path surfaces those (check how master already answers other
   str/int operand mismatches before designing; the list arm's kind select
   answers int-or-double, not TypeError).

### Next step

1. Census: how `mojo_dict_iter_key` represents int vs str keys in fire_runtime.c,
   and whether the dict records key kinds anywhere at run time.
2. In the dict arm of `_gen_for_iter`, make the loop variable's kind follow the
   dict's key kind so body ops lower against the recorded kind (print, `*`,
   arithmetic all dispatch on it).
3. Route `//`/`%` on keys through the same run-time kind select as list-arm
   arithmetic, and answer CPython's TypeErrors for str-key `//`/`%` rather than a
   silent value.
4. Pin in test_reg_dispatched_for_loop.py. Note the harness's `_run` asserts
   rc == 0 and compares stdout; CPython's answer for str-key `//` is rc 1 +
   TypeError, so either the harness grows an expected-raise form, or pin the
   int-key cases CPython answers plainly (`k // 2` → `1`, `k % 2` → `2`,
   `k * 2` → `2\n6\n`) plus a str-key `print` case that stays correct.

Found while assessing the rescue-branch landing decision (bugs/LAND- prefix doc,
dropped 2026-12-11); the branch's own floordiv doc was never on master, so this
doc is that bug's only record.