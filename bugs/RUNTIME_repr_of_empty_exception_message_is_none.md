# `repr(str(e))` for an empty-message exception prints `None`

**Status:** open. Root-caused and fixed on
`work/bug-runtime-repr-of-empty-exception-mess`: a message-less raise set only
the runtime's exception type tag, so the handler-bound object was NULL (printed
`None` by `repr`) or the previous raise's text. `mojo_exc_set_empty(type_id)` is
now the one producer for every message-less StopIteration/raise (the bare-raise
lowering, the zero-argument constructor, generator and comprehension
exhaustion, the list iterator's `next()`, and both `mojo_next_word` raises) and
sets the type tag plus an empty message and object. Acceptance is the quick test
under `## Done when`; this doc is deleted in the commit where it is green.

## What

For an exception whose message is empty, the compiled program's
`print(repr(str(e)))` prints `None` where CPython prints `''`. The
exception's `str(e)` itself is correct — concatenating it into a string
shows the empty text — so the empty message is being read as the None
word on the `repr(str(...))` lowering of a handler-bound exception.
Both producers show it, so it is not specific to the runtime raisers:

```
def main():
    try:
        raise StopIteration
    except StopIteration as e:
        print(repr(str(e)))          # compiled: None   CPython: ''
        print("[" + str(e) + "]")    # compiled: []     CPython: []
    try:
        raise StopIteration("boom")
    except StopIteration as e:
        print(repr(str(e)))          # compiled: 'boom' CPython: 'boom'
main()
```

Measured with `python3 fire.py build` (2026-12-09): the empty case
prints `None`, the `"boom"` case prints `'boom'`. The same shape with a
runtime-raised `StopIteration` (an exhausted `next(it)`) prints `None`
too. `print(repr(""))` on a literal is correct (`''`), so the defect is
in how a handler-bound exception's empty text reaches `repr(str(...))`,
not in `repr` of strings generally.

## Expected

`repr(str(e))` is `''` whenever `str(e)` is empty, for compiled and
runtime-raised exceptions alike, as in CPython.

## Next step

Fixed: `mojo_exc_set_empty` (see Status). The remaining work was to prove it,
which the `## Done when` test below does for every producer.

## Done when

`test_gimple_runner.py`'s `test_empty_message_exception_str_repr_is_empty_string`
is green, with and without the rest of the file. Quickest:

```
python3 -c 'import test_gimple_runner as t; t.test_empty_message_exception_str_repr_is_empty_string()'
```

It must FAIL before the fix (prints `None` for the compiled raises and
`'boom'`, the previous raise's text, for the generator and list-iterator
exhaustions) and PASS after (prints `''` for every empty shape, `'boom'` for the
non-empty one). The doc is deleted in the commit where that is green.
