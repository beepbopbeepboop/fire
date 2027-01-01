#!/usr/bin/env python3
"""Audit the self-host AST-struct field map against the real source classes.

`mojo/backend_gimple/module_gen.py` hardcodes `self.struct_field_types['<Node>'] = {...}`
for this compiler's OWN AST nodes (the "self-host" struct injection). A field
present on the real class in `fire_compiler.py` but MISSING from that map is
silently dropped from the emitted C struct, its reflection
(`_mojo_getattr_<Node>`/`_mojo_setattr_<Node>`/`_mojo_fieldnames_<Node>`) and
its `_mojo_repr_<Node>` — so a compiled read of that attribute falls through
to `mojo_obj_getattr`, which returns a garbage sentinel (observed: 1). When the
field is read in the closure itself, the emitted C names a member the struct
does not have and gcc rejects the whole self-host translation unit.

Real fallout: `struct_field_types['CallExpr']` listed only `func`/`args`, so
`node.kwargs` read back 1 instead of the parsed kwarg list, and
`_resolve_overload`'s `len(kwargs)` SIGSEGV'd (mojo_list_len(0x1)) while
compiling std/collections/dict.mojo; and `Parser._lazy_import_blockers` /
`_last_bracket_variadics` / `errors` each went missing, which gcc reported as
`'Parser' has no member named ...` in the self-host closure.

The reader is the class-level ANNOTATIONS, not `@dataclass` decorators: the
rows this map needs are exactly the annotated members, and `Parser` is a plain
class whose annotations are its fields. A dataclass-only reader missed the
three `Parser` fields above, which is the one shape the tool cannot afford to
miss. Init-annotated `self.<x>: T = ...` assignments inside `__init__` count
as fields too: `WordFacts` (mojo/middle/valueinfo.py) declares both its
fields that way, and its home is outside `fire_compiler.py`, so the audit
scans `mojo/middle/valueinfo.py` as well.

Usage:
    python3 tools/audit_selfhost_struct_fields.py [--all]

Default prints only structs with MISSING fields (and `--all` also lists
extra/typo'd map keys). `line`/`col` are reported but do not fail: they are
source-position fields an error-only struct may deliberately omit. Exits 1
when a field other than `line`/`col` is missing, so this is usable as a check;
`test_selfhost_struct_layout_map_regression.py` calls the same two readers.
"""
import argparse
import ast
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Fields a source class may declare that the emitted struct deliberately omits.
# Error-message-only source positions: no generated code reads them.
OPTIONAL_FIELDS = ('line', 'col')


def annotated_fields(path: str) -> dict:
    """name -> [annotated member names] for every class in `path` that has any.

    Class-level annotations, not the `@dataclass` decorator: the map rows this
    compares against cover plain classes too (`Parser`), and their annotations
    are their emitted struct's fields exactly as a dataclass's are.

    Also reads init-annotated `self.<x>: T = ...` assignments that are direct
    statements of `__init__`: `WordFacts` (mojo/middle/valueinfo.py) declares
    both its fields that way. Only `self.<x>` targets count — a bare `x: T = ...`
    in `__init__` is a local variable, never an instance attribute, so it can
    never be a field of the emitted struct; counting it would be a false
    positive. The `missing_fields` caller only checks names present in the
    struct_field_types layout map, so this is conservative: classes not in the
    layout map are silently ignored even if they have init-annotated fields.
    """
    src = open(path).read()
    tree = ast.parse(src)
    out = {}
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        fields = []
        # Class-level annotations
        for st in node.body:
            if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
                fields.append(st.target.id)
        # Init-annotated fields from __init__ (self.<x>: T = ...)
        for st in node.body:
            if isinstance(st, ast.FunctionDef) and st.name == '__init__':
                for init_st in st.body:
                    if not isinstance(init_st, ast.AnnAssign):
                        continue
                    tgt = init_st.target
                    # self.x: T = ...  -> target is ast.Attribute on `self`
                    if isinstance(tgt, ast.Attribute) and isinstance(
                            tgt.value, ast.Name) and tgt.value.id == 'self':
                        fields.append(tgt.attr)
        if fields:
            out[node.name] = fields
    return out


def struct_field_map(path: str) -> dict:
    """name -> [keys] from `self.struct_field_types['<name>'] = { ... }`."""
    src = open(path).read()
    tree = ast.parse(src)
    out = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        tgt = node.targets[0] if node.targets else None
        if not (isinstance(tgt, ast.Subscript)
                and isinstance(tgt.value, ast.Attribute)
                and tgt.value.attr == 'struct_field_types'):
            continue
        try:
            name = ast.literal_eval(tgt.slice)
        except Exception:
            continue
        if not isinstance(node.value, ast.Dict):
            continue
        keys = []
        for k in node.value.keys:
            try:
                keys.append(ast.literal_eval(k))
            except Exception:
                keys.append('<dynamic>')
        out[name] = keys
    return out


def collect_fields(repo: str) -> dict:
    """Annotated + init-annotated fields of every class in the self-host
    contract sources, keyed by class name.

    The source list is the measured self-host build contract: `fire_compiler.py`
    (the compiler's own AST nodes) and `mojo/middle/valueinfo.py` (`WordFacts`,
    whose home is outside fire_compiler.py and whose fields are init-annotated).
    Add a source here only when a struct in module_gen.py's layout map is really
    defined there — an unmeasured source can turn the audit red on a healthy
    tree."""
    fields = annotated_fields(os.path.join(repo, 'fire_compiler.py'))
    fields.update(annotated_fields(os.path.join(repo, 'mojo', 'middle',
                                                'valueinfo.py')))
    return fields


def missing_fields(fields: dict, layout: dict) -> dict:
    """name -> [fields absent from that struct's map row].

    Only names the map HAS an opinion about: a class with no row is not this
    check's subject (module_gen decides which structs it materializes).
    `line`/`col` are exempt — see OPTIONAL_FIELDS. Kept as a pure function so
    the regression test can hand it a control pair and prove it can fail.
    """
    out = {}
    for name in layout:
        if name not in fields:
            continue
        missing = [f for f in fields[name]
                   if f not in layout[name] and f not in OPTIONAL_FIELDS]
        if missing:
            out[name] = missing
    return out


def audit(repo: str = HERE) -> dict:
    """`missing_fields` over this tree's fire_compiler.py, valueinfo.py,
    and module_gen.py.

    Fire_compiler.py holds the compiler's own AST nodes (`Parser`, `Token`,
    ...). mojo/middle/valueinfo.py holds `WordFacts`, whose home is outside
    fire_compiler.py and whose fields are init-annotated in `__init__`, so it
    needed its own source file scanned as well. Both feeds go into the same
    dict keyed by class name; `missing_fields` only checks names that are in
    the layout map, so uninvolved classes stay invisible to this check.
    """
    fields = collect_fields(repo)
    layout = struct_field_map(os.path.join(repo, 'mojo', 'backend_gimple',
                                           'module_gen.py'))
    return missing_fields(fields, layout)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--all', action='store_true',
                    help='also list structs with no missing fields / stray keys')
    args = ap.parse_args()

    fields = collect_fields(HERE)
    layout = struct_field_map(os.path.join(HERE, 'mojo', 'backend_gimple',
                                           'module_gen.py'))
    missing = missing_fields(fields, layout)

    for name in sorted(layout):
        if name not in fields:
            if args.all:
                print(f'  (map only) {name}: {layout[name]}')
            continue
        absent = [f for f in fields[name] if f not in layout[name]]
        if absent:
            tag = 'MISSING' if name in missing else 'missing(lo/col)'
            print(f'{tag:16} {name}: {absent}   (map has {layout[name]})')

    if args.all:
        print('\n-- classes with no self-host struct map entry --')
        for name in sorted(fields):
            if name not in layout:
                print(f'  {name}: {fields[name]}')

    print(f'\n{len(missing)} struct(s) with fields missing from the map')
    return 1 if missing else 0


if __name__ == '__main__':
    sys.exit(main())
