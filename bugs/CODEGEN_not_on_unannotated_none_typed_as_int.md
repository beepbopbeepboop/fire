# `if not v` on a method result holding None compiles as integer zero test

`v = self.stored(k)` where `stored` is an unannotated method (e.g. a `dict.get`
behind it) can hold a stored `None`. The local is typed as `int64_t` (unknown
return), so `if not v` lowers to `v == 0`. A boxed `None` is a non-zero box
pointer, so the condition reads as truthy instead of falsy.

Seen while triaging `CODEGEN_word_typed_locals_lose_their_kind.md` (the
for-loop-binding half of that doc is fixed; this `not`/None case remains).

## Next step

Reproduce with a small case (unannotated method returns `dict.get` result;
store `None`; test `if not v`). Fix by giving unknown/optional word locals a
truthiness test that consults the runtime/boxed-none path instead of integer
zero, or by inferring the local as a boxed word in this shape.
