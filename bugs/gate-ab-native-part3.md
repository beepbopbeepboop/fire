# Gate ab-native part 3: an empty inferred-parameter entry must not become an empty C parameter type

Part 3 of 4 of the split replan of `bugs/hard/gate-ab-native.md` (see its
SPLIT line). Independent of parts 1, 2 and 4; this is a READER-side defect in
the signature/prototype path, not another annotation-slot conversion.

## Goal

The parent doc and `bugs/hard/GIR_selfhost_compiled_output_diverges.md` both
record the measured symptom `int64_t g_000000 ( a)`: `_signature_ctypes`
returned a one-element list holding the EMPTY STRING, so the definition and
every prototype for `g` had a blank parameter type and a zero overload hash.
The bare `_param_ctype` path already treats an empty `_inferred_param_types`
entry as absent (`len(_ipt_v) > 0`), but two method-qualified readers do not:

    >>> # funcs_shared._signature_ctypes, method-qualified table
    >>> gen._inferred_param_types = {'S_m': {'x': ''}}
    >>> funcs_shared._signature_ctypes(gen, [('x', 0)], node, self_struct='S')
    ['']                     # missing entry -> ['int64_t']; must never be ['']
    >>> # module_gen.py's struct-method prototype loop does the same:
    >>> ct = self._inferred_param_types[method_full_name][pname]   # can be ''

An empty C type is never a legitimate conclusion; the reference path cannot
produce one because a missing entry falls through to the parameter's default
evidence. Make every signature/prototype reader treat an empty (or
whitespace-only) table entry as absent and fall through to the same answer a
missing entry gets, so no `''` can reach a `func_param_types` entry, a
prototype, or a mangled-signature hash.

## Acceptance

- `funcs_shared._signature_ctypes` with a method-qualified entry of `''` or
  `'   '` answers exactly the same list as with the entry absent; it never
  returns `''` for a parameter.
- A real entry still wins unchanged (`'char *'` stays `'char *'`).
- The struct-method prototype loop in `module_gen.py` (around line 2466) takes
  the same `int64_t` fallback for an empty entry that it takes for a missing
  one, so the prototype and the definition still agree.
- The shared reader behavior is pinned by one direct test; reference-path
  output is unchanged (`test_gimple.py` stays green).
- The fall-through is one shared rule (a small helper or the existing
  `_ipt_get`-style absence check), not a third copy of `len(x) > 0`.

## Done when

Test: `test_signature_ctypes_blank_evidence.py` (new, pure Python, no build).
Command: `python3 test_signature_ctypes_blank_evidence.py`

The test reuses the `DummyGen` shape from
`test_erased_param_annotation_gates.py` (whose `_param_ctype` answers the
`int64_t` default) and calls `_signature_ctypes` three times for the same
unannotated parameter: table absent, table `''`, table `'char *'`. The first
two must be identical (`['int64_t']`) and the third `['char *']`. It is RED
before the fix (the blank entry gives `['']`), GREEN after, and needs no
`mojoc`.

## Where to start

- `mojo/middle/funcs_shared.py:305-321` — the qualified `_msig_tbl` lookup in
  `_signature_ctypes`; the guard is currently `_msig_ct is not None`, and the
  value must also be non-empty (and non-blank after `_as_str(...).strip()`).
- `mojo/backend_gimple/module_gen.py:2466-2468` — the struct-method prototype
  loop's `ct = self._inferred_param_types[method_full_name][pname]`; it must
  fall back to `'int64_t'` for an empty entry.
- `module_gen._ipt_get` (around line 4377) is the existing "absent or empty"
  reader; reuse its shape rather than inventing another.
- `bugs/hard/GIR_selfhost_compiled_output_diverges.md` item 1 carries the
  original lldb measurement (`_inferred_param_types['g']['a']` written as
  `''`) and the `int64_t g_000000 ( a)` output.

## Status

- Filed 2026-12-09 by the replan of `bugs/hard/gate-ab-native.md`.
- Measured red on this tree: the blank-entry case answers `['']`; the missing
  and real-entry cases answer `['int64_t']` and `['char *']`.
