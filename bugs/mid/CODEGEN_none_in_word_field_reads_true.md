# `if obj.field:` is true while the field holds `None` (word-typed fields)

A field assigned `None` and later a value whose type is not known stays `int64_t`,
and `None` is stored as the shared box (a non-zero word). A direct read in a
condition compiles to `!= 0`:

    class G:
        def __init__(self):
            self.sol = None
    g = G()
    if g.sol: print('BAD')        # printed, CPython prints nothing
    box = [object(), 3]; g.sol = box[0]

`bool(g.sol)` is also `True`. `getattr(g, 'sol', None)` is fixed
(`tools/ratchet_cases/getattr_default_none_is_false.py`); `g.sol is None` and
`g.sol or x` are right.

Next step: mark the read in `emit_exprs._lme_struct_field` so the truth test asks
`mojo_truthy_word`, for fields that some store gives `None` (the defining module's
stores, so an importer needs the fact too). The mark has to follow
`x = obj.field` into `x`. Marking every `int64_t` field read is too wide.
