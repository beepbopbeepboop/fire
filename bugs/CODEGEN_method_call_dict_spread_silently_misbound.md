# CODEGEN: a method call's `**dict` spread is not bound by name in the compiled path

Found 2026-12-11 while fixing the missing-required-argument-under-`**dict`
defect for free-function calls (`test_dict_spread_missing_required.py`); the
method-call path does not go through that binder at all, and misbinds even
the present case. (The plain free-function call shape — `f()` against `def f(a)` — was the
separate bug the 2026-12-11 `_direct_call_binding_message` fix closed, pinned
by `test_plain_call_missing_required.py`.)

Repro (present case — the dict DOES carry `a`):

    struct C:
        def m(self, a):
            return a
    c = C()
    d = {"a": 3}
    print(c.m(**d))

Measured:

| engine | output |
|---|---|
| `fire.py run` (interpreter) | `3` |
| `fire.py --jit` (compiled) | `4378209680` (a heap address: the dict word bound as `a`), exit 0 |

The missing case (`d = {}`, same shape) prints a heap address compiled and
raises `TypeError: m() missing 1 required positional argument: 'a'` in the
interpreter. An explicit missing keyword-only method argument
(`def m(self, *, a)` called as `c.m()`) prints `0` compiled.

## Why (read, not measured)

`_try_lower_call_with_dict_spreads` (`mojo/backend_gimple/emit_calls.py`) is
the only binder that binds a call-site `**dict` by parameter name, and its
two callers are the bare-name call path and generator-start construction.
A struct method call goes to `_lower_struct_method_call`
(`mojo/backend_gimple/emit_methods.py`), which never consults it: the spread
dict pair is lowered as an ordinary argument and lands in the first
parameter slot after the receiver. `self` is likewise not a name the dict
may supply, which a naive reuse of the free-function binder (whose parameter
list would include the receiver slot) has to exclude explicitly.

## Expected

`c.m(**d)` binds `a` from `d` by name in every engine, and a spread that
omits a required parameter raises CPython's missing-required TypeError
(positional and keyword-only phrasings) in every engine.

## Exact next step

1. In `_lower_struct_method_call` (`mojo/backend_gimple/emit_methods.py`),
   where the method's parameter names/types/defaults are resolved for the
   direct-call arm, detect a single `**dict` spread in `node.args` and bind
   through `_try_lower_call_with_dict_spreads` with the receiver already
   bound: the binder's `param_names`/`expected_params` must be the method's
   declared parameters WITHOUT the receiver slot (bound methods prepend
   `ov`), `kwslot` from the method's `**kwargs` slot if it has one, and the
   returned pairs prepended with the receiver pair exactly as the existing
   direct call prepends it. Shapes the binder declines (returning None)
   keep today's behaviour — do not guess a positional binding for them.
   Static and classmethod receivers take no prepended receiver, so they
   need their own alignment with the binder's slot list.
2. Cover present, missing-positional and missing-keyword-only spreads, plus
   a `*args`/`**kwargs` method control, in a test next to
   `test_dict_spread_missing_required.py` running `fire.py run` and
   `fire.py --jit` (the struct syntax is Mojo-only, so no CPython leg).
