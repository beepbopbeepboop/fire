# A word of unknown kind is typed as a string, or tested as an integer

Found by the file-identity comparison (`python3 tools/ratchet.py diffs`): the
self-built compiler differs from the Python one wherever its own source hits these.

1. **Loop variable reused for a string.** A `for a in alts:` over a bare `list`
   (element type unknown) followed, anywhere in the same function, by
   `a = <str>` types `a`, and any parameter `a` is passed to, as `char *`. An
   object then arrives as text. Failing case:
   `tools/ratchet_cases/param_fed_from_untyped_list_keeps_object.py`
   (listed in KNOWN_FAILING). `_infer_local_var_types` records assignments but
   no `for` binding (mojo/middle/resolve_shared.py). Counting an unknown-element
   loop binding as a word would also change `for line in lines: line =
   line.strip()`, so it needs the element kind solved first, not a blanket rule.
   The one instance in the compiler (cpp_core.py `_a`) is renamed.
2. **`if not v` on a method result holding None.** `v = self.stored(k)` (a
   `dict.get` behind an unannotated method) with a stored None: `not v` compiles
   to `v == 0`, and None is a box, so it reads as true-ish.
