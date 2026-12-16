#!/usr/bin/env python3
"""`elaborate.infer_struct_type_args` must not bind a type parameter to a C
type spelling.

The gate job `linked-list-copycounter-element` went red when 7e8293237 taught
`infer_struct_type_args` to bind a type parameter directly from a string
argument. That string binding exists for the FORMAL annotation-only path
(`formal.monomorph.infer_bare_call`), whose "arg_ctypes" are declared Mojo
type annotations (`'Int'`, `'Float64'`, `'Writer'`). But the compiled-code
callers of the same function pass real C types, so after 7e8293237 a bare
`CopyCounter(10)` -- whose literal argument's C type is `int64_t` -- bound
`CopyCounter`'s `T` to the C spelling `int64_t` (via the `fill_defaults`
route in `mojo/backend_gimple/elab_intu.py`). The resulting
`CopyCounter[int64_t]` instantiation lowered `Self.T()` to a call to
`int64_t`, colliding with stdint's typedef and failing gcc.

9fb72bcf4 fixed it by SPELLING: `_is_c_shape_type_spelling` recognises the
codegen C shape spellings (`'int64_t'`, `'double'`, `'NotMovable *'`) and
keeps them out of the direct binding, so they fall through to the C-type
path (`_unify_param_ann` + `c_to_mojo`, which translates `int64_t` ->
`Int64`); a Mojo annotation string is not a C shape and still binds
verbatim, preserving what 7e8293237 was for. (An earlier branch,
0f32f4f80, fixed the same root cause with an explicit `arg_mojo_names`
caller flag instead; master's spelling guard superseded it and covers both
callers through one signature.)

This pins both halves of the split, at the unit level the end-to-end
`test_linked_list_copycounter_element.py` cannot see:

* compiled path (the default): C spellings are TRANSLATED (`int64_t` ->
  `Int64`), never bound verbatim, and a C spelling with no Mojo name
  (`Foo *`) refuses the inference instead of binding `T := Foo *`. On
  pre-9fb72bcf4 code the `int64_t` / `int32_t` / `double` / `Foo *` cases
  below bind the raw C string -- e.g. the CopyCounter case returns
  `['int64_t', 'False']` instead of `['Int64', 'False']` -- so those
  assertions fail on the pre-fix code;
* formal path (declared Mojo annotations, through the same default
  signature and end to end through `formal.monomorph.infer_bare_call`):
  Mojo annotation strings bind verbatim, because `c_to_mojo` has no entry
  for `Int` / `Float64` / `Writer` (measured: `_unify_param_ann` returns
  `{}` for them). Deleting the string binding outright -- the
  over-correction this test also guards -- would pass every compiled case
  above and fail these: that is the 7e8293237 shape (`Box(w, "hello")`,
  `FormatStruct(writer, ...)`) regressing.

Run: `python3 test_elaborate_struct_type_args_ctype_binding.py`
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import elaborate  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=''):
    (PASS if cond else FAIL).append(name)
    print(('PASS ' if cond else 'FAIL ') + name
          + (f'  [{detail}]' if detail and not cond else ''))


def _infer(src, name, args, **kwargs):
    try:
        return elaborate.infer_struct_type_args(src, name, args, **kwargs)
    except Exception as e:  # a raise is a failed inference, not a crash here
        return f'<{type(e).__name__}: {e}>'


# A one-parameter generic in the CopyCounter shape: its value constructor's
# sole parameter is annotated `Self.T`, exactly the position 7e8293237's
# string binding captured.
BOX_SRC = '''
struct Box[T: ImplicitlyCopyable & Deinitable](Deinitable, ImplicitlyCopyable):
    var value: Self.T
    def __init__(out self):
        self.value = Self.T()
    def __init__(out self, v: Self.T):
        self.value = v
'''

# The gate failure's own struct, trimmed to its load-bearing shape: `T` with
# a `= NoneType` default and the keyword-only `trivial_copy: Bool = False`
# value parameter that forces the `fill_defaults=True` inference route.
COPYCOUNTER_SRC = '''
struct CopyCounter[
    T: ImplicitlyCopyable & Deinitable & Writable & Defaultable = NoneType,
    *,
    trivial_copy: Bool = False,
](Deinitable, ImplicitlyCopyable, Writable):
    comptime __copy_ctor_is_trivial = Self.trivial_copy
    var value: Self.T
    var copy_count: Int
    def __init__(out self):
        self.value = Self.T()
        self.copy_count = 0
    def __init__(out self, s: Self.T):
        self.value = s
        self.copy_count = 0
    def __init__(out self, *, copy: Self):
        self.value = copy.value
        self.copy_count = copy.copy_count + 1
'''

# The other 7e8293237 shape: a writer-typed first parameter and a literal
# second parameter, where the literal's absent type (`None`) must not poison
# the binding from the first argument.
FORMATSTRUCT_SRC = '''
struct FormatStruct[T: Writer, o: MutOrigin](Movable):
    var name: StaticString
    def __init__(out self, ref[Self.o] writer: Self.T, name: StaticString):
        self.name = name
'''


def _compiled_cases():
    # C spellings translate through `c_to_mojo`; none binds verbatim. On
    # pre-9fb72bcf4 code every one of these returned the raw C string.
    for ctype, want in (('int64_t', 'Int64'), ('int32_t', 'Int32'),
                        ('double', 'Float64')):
        got = _infer(BOX_SRC, 'Box', [ctype])
        check(f'compiled: Box({ctype!r}) binds T to {want!r}, not the C spelling',
              got == [want], f'got {got!r}')

    # The gate case itself: `CopyCounter(10)` reaches inference through
    # `fill_defaults=True` (strict refuses on the unfilled `trivial_copy`),
    # and `T` must be the Mojo `Int64`, never the C `int64_t` that lowered
    # `Self.T()` to a call to stdint's typedef.
    got = _infer(COPYCOUNTER_SRC, 'CopyCounter', ['int64_t'],
                 fill_defaults=True)
    check("compiled: CopyCounter('int64_t') fill_defaults binds "
          "['Int64', 'False']",
          got == ['Int64', 'False'], f'got {got!r}')

    # A C spelling with no Mojo name refuses rather than binding nonsense
    # (`T := Foo *`); pre-fix this returned ['Foo *'].
    got = _infer(BOX_SRC, 'Box', ['Foo *'])
    check("compiled: Box('Foo *') refuses (no Mojo spelling to bind)",
          got is None, f'got {got!r}')

    # A bare literal (`None`) on a TYPE-parameter position still leaves the
    # parameter unbound: no wrong type is inferred from it.
    got = _infer(BOX_SRC, 'Box', [None])
    check('compiled: Box(None) refuses (literal on a type-parameter position)',
          got is None, f'got {got!r}')


def _formal_cases():
    # The strings the formal annotation path hands in: Mojo type NAMES, not
    # C shapes. They bind verbatim -- `c_to_mojo` knows none of these
    # spellings, so routing them through the C-type path would refuse every
    # one (this is what keeps 7e8293237's bare generic constructions
    # inferring instead of refusing).
    for ann in ('Int', 'Float64', 'Writer'):
        got = _infer(BOX_SRC, 'Box', [ann])
        check(f'formal: Box({ann!r}) binds T to {ann!r} verbatim',
              got == [ann], f'got {got!r}')

    # 7e8293237's motivating shape: the string binds `T` from the writer
    # argument and the literal's `None` does not poison it (`o` is the
    # erased origin, filled as before).
    got = _infer(FORMATSTRUCT_SRC, 'FormatStruct', ['Writer', None])
    check("formal: FormatStruct('Writer', None) binds T to 'Writer'",
          got == ['Writer', 'MutOrigin'], f'got {got!r}')


def _formal_bare_call_cases():
    # End to end through the formal caller whose `arg_ctypes` ARE declared
    # Mojo annotations: if the string binding were deleted, these would go
    # through `c_to_mojo`, bind nothing, and return None.
    import formal.monomorph as MM
    import fire_compiler as F
    from fire_compiler import py_tokenize, Parser
    from formal import model as M

    for ann in ('Float64', 'Int'):
        prog = (f"def main():\n    var x: {ann} = 0\n"
                "    var y = Box(x)\n")
        stmts = Parser(py_tokenize(prog)).parse_module()
        main = stmts[0]
        call = [n for n in M.iter_nodes(main.body)
                if isinstance(n, F.CallExpr)][0]
        try:
            got = MM.infer_bare_call(stmts, main, call, BOX_SRC,
                                     MM.KIND_STRUCT, None, prog)
        except Exception as e:
            got = f'<{type(e).__name__}: {e}>'
        check(f'formal bare call: Box(x) with x: {ann} binds ({ann!r},)',
              got == (ann,), f'got {got!r}')


def main() -> int:
    _compiled_cases()
    _formal_cases()
    _formal_bare_call_cases()
    print(f'{len(PASS)} passed, {len(FAIL)} failed')
    return 1 if FAIL else 0


if __name__ == '__main__':
    sys.exit(main())
