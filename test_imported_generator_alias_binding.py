#!/usr/bin/env python3
"""A `**dict`-spread call to an ALIASED import of a compiled generator binds
against the DEFINING module's api, not a same-named generator elsewhere.

`_generator_api` is keyed by BARE NAME and is shared by every module of a
`do_imports=True` build, so two siblings that define the same generator name
overwrite each other (last-compiled-wins). `_imported_generator_bindings`
exists precisely to keep both discoverable: the FromImportStmt pass snapshots
an import's api under the LOCAL spelling (alias included).

The c-analyzer corpus is the measured case:

* `c_common/scriptutil.py` defines its own `_parse_files(filenames)`;
* `cpython/_parser.py` imports `c_parser.parse_files as _parse_files` and
  calls it with a `**dict` spread plus three explicit keyword-only
  arguments (`match_kind`, `get_file_preprocessor`, `file_maxsizes`).

The bare-name entry answered with scriptutil's api, whose `param_names` are
`['filenames']`; the `**dict` binder then refused `match_kind` — from the
false premise that the callee has no such parameter — and `._parser` fell
back to interpretation (`__parser_parse_files_*` undefined at link; seven
declared-but-undefined symbols in all). The binding carries the real four
names.

The call is lowered here in-process against a `GimpleGen` holding exactly
those two competing entries. Before the alias-first resolution the same
lowering raises `unexpected keyword argument 'match_kind' in call to
'_parse_files' with **dict spread`; it must now bind by name and target the
DEFINING module's `_start` symbol.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import fire_compiler as N
from gimple_codegen import GimpleGen
from mojo.backend_gimple.emit_calls import _generator_api_for_call

_PASS = 0
_FAIL = 0


def check(name, cond, detail=''):
    global _PASS, _FAIL
    if cond:
        print(f"PASS  {name}")
        _PASS += 1
    else:
        print(f"FAIL  {name}  {detail}")
        _FAIL += 1


# The DEFINING module's own api: `c_parser.parse_files(filenames, *,
# match_kind, get_file_preprocessor, file_maxsizes)`.
_DEFINING = {
    'base': 'c_parser_parse_files',
    'params': ['int64_t', 'int64_t', 'int64_t', 'int64_t'],
    'param_names': ['filenames', 'match_kind', 'get_file_preprocessor',
                    'file_maxsizes'],
}
# What the shared bare-name table held: `c_common/scriptutil.py`'s own
# `_parse_files(filenames)`.
_OTHER = {
    'base': '__mgco_c_common_scriptutil__parse_files',
    'params': ['int64_t'],
    'param_names': ['filenames'],
}


def _gen(with_binding: bool = True, local_def: bool = False) -> GimpleGen:
    gen = GimpleGen()
    gen.module_name = '.probe'
    gen._generator_api['_parse_files'] = dict(_OTHER)
    gen.func_param_types['__mgco_c_common_scriptutil__parse_files_start'] = ['int64_t']
    if with_binding:
        gen._imported_generator_bindings['_parse_files'] = dict(_DEFINING)
    if local_def:
        # The real table is a set built by gen_module_impl; created lazily,
        # so the probe creates the one attribute it needs.
        gen._local_top_level_func_names = {'_parse_files'}
    return gen


def _spread_call() -> N.CallExpr:
    """`_parse_files("xy", match_kind=..., get_file_preprocessor=...,
    file_maxsizes=..., **opts)` — the corpus's call."""
    return N.CallExpr(
        func=N.IdentExpr('_parse_files'),
        args=[N.StringLiteral('xy'), N.UnaryOp('**', N.IdentExpr('opts'))],
        kwargs=[('match_kind', N.NoneLiteral()),
                ('get_file_preprocessor', N.NoneLiteral()),
                ('file_maxsizes', N.NoneLiteral())])


def test_an_alias_binding_wins_over_the_bare_name_table() -> bool:
    gen = _gen()
    api, from_import = _generator_api_for_call(gen, '_parse_files')
    check('the aliased import resolves to the defining module api',
          from_import and api['base'] == _DEFINING['base'],
          f"got {api and api['base']!r} from_import={from_import}")
    return from_import and api['base'] == _DEFINING['base']


def test_a_local_definition_still_wins_over_an_alias_binding() -> bool:
    gen = _gen(local_def=True)
    api, from_import = _generator_api_for_call(gen, '_parse_files')
    check('a locally defined name keeps its own api',
          not from_import and api['base'] == _OTHER['base'],
          f"got {api and api['base']!r} from_import={from_import}")
    return not from_import and api['base'] == _OTHER['base']


def test_the_spread_call_binds_keyword_only_arguments() -> bool:
    """The corpus's refusal: the call must bind `match_kind` by NAME (it is a
    declared keyword-only parameter of the defining function), not raise."""
    gen = _gen()
    try:
        rtype, rval = gen._lower_call(_spread_call())
    except RuntimeError as e:
        check('the **dict spread call does not refuse a declared kw-only arg',
              False, str(e)[:200])
        return False
    check('the **dict spread call does not refuse a declared kw-only arg',
          rtype == 'MojoGenerator *', rtype)
    api = gen._generator_var_api.get(rval)
    check('the constructed handle carries the DEFINING module api',
          api is not None and api['base'] == _DEFINING['base'],
          api and api['base'])
    return rtype == 'MojoGenerator *' and api is not None \
        and api['base'] == _DEFINING['base']


def main() -> int:
    test_an_alias_binding_wins_over_the_bare_name_table()
    test_a_local_definition_still_wins_over_an_alias_binding()
    test_the_spread_call_binds_keyword_only_arguments()
    print(f"Results: {_PASS} passed, {_FAIL} failed")
    return 0 if _FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
