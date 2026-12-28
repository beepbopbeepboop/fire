# CODEGEN: `str()` of a None forwarded into a `char *` slot spells "" — the identity fold loses the NULL spelling

Found 2026-12-28 while probing the None-default-parameter family around
`bugs/CODEGEN_selfhost_workarounds_hide_compiler_gaps.md` item 4 (that item's
crash is still unreproduced; this is a different, exactly-reproducible wrong
value in the same family). Pre-existing on HEAD — verified on a clean
`git archive HEAD` snapshot.

## What was run

```python
def g(s):
    return str(s) + '!'

def f(x=None):
    return g(x)

def main():
    print(f('fwd'))
    print(f(None))

main()
```

CPython:

    fwd!
    None!

Compiled (GIMPLE backend), on the fixed tree AND on clean HEAD:

    fwd!
    !

`str(None)` must spell `None`; the compiled path concatenates the empty
string. The trigger needs BOTH:

* **mixed call sites** — `f` called with a string AND with None, which makes
  `x` the tagged word (`_box_param_call_args`' None-tested-parameter path; a
  single `f(None)` call site passes: the literal-None arm spells the slot and
  `str` prints "None" through the print path's own NULL handling);
* **a string CONSUMER of the `str()` result** — `str(s) + '!'`. The bare
  `return str(s)` shape passes because `print` re-spells NULL as "None"
  itself; the loss shows wherever the value is consumed AS a string.

## Why

The generated C (both trees):

```c
char * g_d719e0 (char * s)      /* str(s) folded away entirely */
{
  _t1 = _slit_10000;            /* "!" */
  _t2 = mojo_str_cat (s, _t1);  /* s is NULL here */
  ...
}
char * f_9f63a2 (int64_t x)
{
  _t3 = mojo_word_cstr_value (x);   /* the None box -> NULL */
  _t1 = g_d719e0 (_t3);
}
```

* `mojo_word_cstr_value` answers NULL for the None box (its documented
  contract: "None is NULL in a `char *`"), and the literal-None call arm casts
  to NULL the same way.
* Inside `g`, `str(s)` on a statically `char *` value is the IDENTITY fold —
  `_stringify_value` (emit_infra.py, `if gimple_ctypes.TypeLattice.is_cstr(et):
  return ev`) — which is right for a real string and wrong for NULL: the
  literal-`None` arm just above it (11073-11076) spells "None", but that arm
  needs the AST NODE to be the literal; a forwarded None arrives as an
  IdentExpr whose value is NULL at run time.
* `mojo_str_cat(NULL, "!")` treats NULL as "" — so the result is "!".

## Expected

CPython's `None!`.

## Exact next step

1. Give `_stringify_value`'s char* arm a NULL spelling: instead of returning
   `ev` bare, return a runtime helper (`mojo_cstr_or_none_str(ev)` — "None"
   for NULL, `ev` otherwise, a fresh block or the interned literal) — or keep
   the identity fold only where the value provably cannot be NULL (a param
   with no `=None` default in its flow and no None-able source), which is the
   narrower but inference-heavy alternative. The helper is the smaller change
   and matches how `print` already answers NULL.
2. Check the sibling consumers of a NULL `char *` in the same family while
   there: `len(s)`, `s == 'x'`, `'%s' % s`, f-string interpolation of a
   forwarded None — each should spell "None" (CPython) or raise TypeError
   where CPython raises (direct `None + '!'` without `str()` is a TypeError —
   confirm the compiled path refuses it too, or file that separately).
3. Test: the program above plus the single-call-site shape (must keep
   passing) plus the bare-`return str(s)` shape, each compared with CPython;
   pin as a `tools/ratchet_cases/` entry.

One doc per bug: this is the str()-identity-fold NULL loss. Item 4 of
`bugs/CODEGEN_selfhost_workarounds_hide_compiler_gaps.md` (a
POINTER_BEING_FREED_WAS_NOT_ALLOCATED crash, ~25 shapes tried without a hit)
is a different symptom in the same None-default/str/char*-slot family — its
next step (reduce the actual program that crashed) is recorded there.