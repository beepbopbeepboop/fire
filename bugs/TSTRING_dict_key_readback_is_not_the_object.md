# TSTRING: a Template dict key reads back as its spelling, not the object

Found while reviewing the part6 identity-keying fix (the compiled path now
files a t-string Template dict key by the object's identity, and lookup
agrees with CPython). Part6's acceptance — lookup identity — does not cover
what the key reads back AS, and this is a separate, pre-existing discrepancy.

## Goal

CPython's dict yields the key OBJECT back on iteration (`for k in d`,
`list(d.keys())`, `d.items()`); for a Template key that object is the
`Template` (its `__eq__`/`__hash__` are identity, CPython 3.15.2 measured).
The compiled path yields the key's SPELLING instead:

```
t = t"a"
d = {t: 1}
for k in d:
    print(type(k).__name__)
print(len(d))
```

CPython prints `Template` then `1`. Measured on the compiled path
(CPython 3.15.2 oracle, `test_tstring_what_differs.py` machinery):

- with the part6 identity-keying fix in place: prints `int` then `1` — the
  key's decimal (the Template pointer's address) is normalized by
  `_key_is_int_text`/`_canon_int` into the dict's INT domain
  (`_dict_set_raw_seq_kind_k`, `keykind = 2`, `ikey` = the decimal), so
  iteration reconstructs an `int`.
- with that fix reverted to master's code: prints `str` then `1` — the key
  was filed by the template's rendered text (str domain).

So the readback discrepancy is PRE-EXISTING (master diverges as `str`); the
part6 fix changed its flavor (`str` -> `int`), it did not introduce it. The
identity decimal is the right LOOKUP spelling (part6, proven by
`test_tstring_what_differs.py template_dict_key`), but it is the wrong
readback answer.

Unmeasured but shared mechanism: `print(d)` (the dict repr) and
`list(d.keys())`/`list(d.items())` read the same slot provenance
(`mojo_dict_slot_key_repr`; its comment requires views and the slot repr not
to disagree), so they are expected to yield the same wrong key and must be
fixed and checked together with iteration.

## Acceptance

- The program above prints `Template` then `1` on the compiled path,
  matching the CPython oracle.
- `list(d.keys())`, `list(d.items())` and `print(d)` agree with iteration
  and with CPython on the key's type/spelling.
- Ordinary keys (int/str/bool/float/bytes/None/tuple/container) read back
  exactly as before — the `keybool` (bool) and `keyobj` (bytes) provenance
  arms must not change.

## Next step

The slot already models key-OBJECT provenance beyond the spelling:
`keybool` makes a keykind-2 slot read back as `True`/`False`
(`mojo_dict_slot_key_repr`), and bytes slots keep the key object in
`keyobj`. Give identity-keyed Template/Interpolation keys the same:

1. Store side: when the key word is a registered Template/Interpolation (the
   same predicate `mojo_dict_key_word`'s identity arm uses —
   `mojo_is_registered_interp(w) || (w >= 65536 && _pr_has(&_reg_template, w))`),
   record the key object's WORD in the slot (a new provenance field beside
   `keybool`/`keyobj`; the decimal stays the slot's lookup spelling so part6's
   agreement is untouched), and keep it out of the int-domain reconstruction
   on readback. First-write-wins, matching the existing key-object rule.
2. Readback side: make every surface yield the recorded object —
   `mojo_dict_slot_key_repr`, the keys()/items() views, `for k in d`
   iteration, and the dict repr — via the runtime's Template/Interpolation
   reprs (`mojo_template_repr`, `mojo_interpolation_repr`), the way the
   `keybool`/`keyobj` arms already special-case their kinds.
3. Lifetime: the recorded word must not outlive the object (the registry
   comment at `_reg_interp` notes a freed interpolation's address can be
   reused as an interpolation); decide and record what readback yields after
   the key object dies — CPython keeps the dict's own reference, so the slot
   should too (or the view must refuse by name, never print a stale address).
4. Design note: the identity decimal lives in the INT domain, so an int key
   with the same decimal would land in the same slot. Unreachable from source
   today (no way to obtain a pointer as an int), but the readback fix should
   choose a domain/provenance that cannot collide.
5. Test: add a `template_dict_key_readback` case to
   `test_tstring_what_differs.py` (PYTHON_CASES, CPython oracle — the
   program above), run under the memory slot like its siblings:

       python3 tools/memslot.py --gb 8 --label tstring-readback -- \
         python3 test_tstring_what_differs.py template_dict_key_readback

## Status

2026-12-26: filed by the part6 review worker. Measurement above is on this
tree at the part6 fix (identity keying, `mojo_dict_key_word` arm in
`runtime/fire_runtime.c`); both flavors (`int` with the fix, `str` with it
reverted) were measured against CPython 3.15.2. Not fixed here: the part6
review's scope was lookup identity, which is proven fixed.
