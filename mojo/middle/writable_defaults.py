"""The `Writable` trait's default `write_to` / `write_repr_to`, as methods.

Mojo's defaults format a struct by reflection over its fields
(`std.format.Writable`), which this codegen cannot instantiate. A struct that
declares `Writable` and lacks one of the two methods gets it written out here as
ordinary Mojo, one statement group per field:

    print(p)        ->  Point(x=1, name=ab)
    print(repr(p))  ->  Point(x=Int(1), name='ab')

A field may be a builtin scalar, a `String`, another struct that has the method
(or can be given it), or a `List` / `Dict` / `Set` / `Optional` of those; a
struct with any other field keeps its methods as they are. A generic struct is
given them per instantiation, where its field types are concrete, under the
`Name[args]` spelling passed in `display`. Applied in place to parsed top-level
statements; idempotent (a struct that has a method is not given a second one).
"""
from fire_compiler import (Parser, StructDef, py_tokenize,
                           split_top_level_commas)

# A scalar type and the dtype Mojo's reflection spells it with.
_DTYPES = {
    'Int': 'int', 'Int8': 'int8', 'Int16': 'int16', 'Int32': 'int32',
    'Int64': 'int64', 'UInt': 'uint', 'UInt8': 'uint8', 'UInt16': 'uint16',
    'UInt32': 'uint32', 'UInt64': 'uint64', 'Float32': 'float32',
    'Float64': 'float64',
}
# The number of type arguments each container takes.
_CONTAINER_ARITY = {'List': 1, 'Dict': 2, 'Set': 1, 'Optional': 1}
# What Mojo appends to a `Set`'s element type: its default hasher.
_SET_HASHER = ', Hasher=AHasher[[0, 0, 0, 0] : SIMD[DType.uint64, 4]]'


def _is_builtin_scalar(type_name: str) -> bool:
    return (type_name in _DTYPES or type_name == 'Bool'
            or type_name == 'String')


def _container_parts(type_name: str) -> list:
    """`[base, arg, ...]` of a `List[..]` / `Dict[..]` / `Set[..]` /
    `Optional[..]` type; [] for any other."""
    cut = type_name.find('[')
    if cut < 0 or not type_name.endswith(']'):
        return []
    base = type_name[:cut]
    arity = _CONTAINER_ARITY.get(base)
    if arity is None:
        return []
    parts = [base]
    for arg in split_top_level_commas(type_name[cut + 1:-1]):
        parts.append(str(arg).strip())
    if len(parts) != arity + 1:
        return []
    return parts


def type_spelling(type_name: str) -> str:
    """How Mojo's `repr` names the type `type_name`."""
    dtype = _DTYPES.get(type_name)
    if dtype is not None:
        return 'SIMD[DType.' + dtype + ', 1]'
    parts = _container_parts(type_name)
    if not parts:
        return type_name
    args = []
    for arg in parts[1:]:
        args.append(type_spelling(str(arg)))
    tail = _SET_HASHER if parts[0] == 'Set' else ''
    return str(parts[0]) + '[' + ', '.join(args) + tail + ']'


def _declares_writable(st) -> bool:
    for base in st.bases:
        if str(base) == 'Writable':
            return True
    return False


def _has_method(st, name: str) -> bool:
    for m in st.methods:
        if str(m.name) == name:
            return True
    return False


def _field_names_and_types(st) -> list:
    """`(name, type)` text pairs, as two-element lists; [] if a field has no
    plain annotation."""
    out = []
    for f in st.fields:
        ann = getattr(f, 'type_ann', None)
        if not isinstance(ann, str):
            return []
        out.append([str(f.name), str(ann).strip()])
    return out


def _printable_type(type_name: str, method: str, structs: dict,
                    seen: list) -> bool:
    if _is_builtin_scalar(type_name):
        return True
    parts = _container_parts(type_name)
    if not parts:
        return _printable(type_name, method, structs, seen)
    for arg in parts[1:]:
        # An `Optional` of a container has no `.value()` to hand the writer.
        if parts[0] == 'Optional' and _container_parts(str(arg)):
            return False
        if not _printable_type(str(arg), method, structs, seen):
            return False
    return True


def _printable(name: str, method: str, structs: dict, seen: list) -> bool:
    """Whether struct `name` has `method`, or can be given it."""
    st = structs.get(name)
    if st is None:
        return False
    if _has_method(st, method):
        return True
    if name in seen:
        return False
    if not _declares_writable(st) or st.type_param_names or st.bracket_params:
        return False
    fields = _field_names_and_types(st)
    if len(fields) != len(st.fields):
        return False
    seen.append(name)
    ok = True
    for pair in fields:
        if not _printable_type(str(pair[1]), method, structs, seen):
            ok = False
            break
    seen.pop()
    return ok


def _literal(text: str) -> str:
    """`text` as a double-quoted literal of the generated source."""
    return '"' + text.replace('\\', '\\\\').replace('"', '\\"') + '"'


def _value_lines(lines: list, pad: str, value: str, type_name: str,
                 method: str, depth: int) -> None:
    """Append the statements that write `value`, of type `type_name`, for
    `method`. `depth` numbers the locals of nested containers."""
    reprs = method == 'write_repr_to'
    if type_name == 'Bool':
        lines.append(pad + 'writer.write("True" if ' + value + ' else "False")')
        return
    if type_name == 'String':
        # `String(..)`: a `Dict` key is read as an untyped word.
        text = 'repr(String(' + value + '))' if reprs else value
        lines.append(pad + 'writer.write(' + text + ')')
        return
    if type_name in _DTYPES:
        if reprs:
            lines.append(pad + 'writer.write("' + type_name + '(", str('
                         + value + '), ")")')
        else:
            lines.append(pad + 'writer.write(str(' + value + '))')
        return
    parts = _container_parts(type_name)
    if not parts:
        lines.append(pad + value + '.' + method + '(writer)')
        return
    base = str(parts[0])
    if reprs:
        lines.append(pad + 'writer.write('
                     + _literal(type_spelling(type_name) + '(') + ')')
    if base == 'Optional':
        lines.append(pad + 'if ' + value + ':')
        _value_lines(lines, pad + '    ', value + '.value()', str(parts[1]),
                     method, depth + 1)
        lines.append(pad + 'else:')
        lines.append(pad + '    writer.write("None")')
    else:
        first = '_first' + str(depth)
        item = '_item' + str(depth)
        inner = pad + '    '
        lines.append(pad + 'writer.write("' + ('[' if base == 'List' else '{')
                     + '")')
        lines.append(pad + 'var ' + first + ' = True')
        lines.append(pad + 'for ' + item + ' in ' + value + ':')
        lines.append(inner + 'if not ' + first + ':')
        lines.append(inner + '    writer.write(", ")')
        lines.append(inner + first + ' = False')
        _value_lines(lines, inner, item, str(parts[1]), method, depth + 1)
        if base == 'Dict':
            lines.append(inner + 'writer.write(": ")')
            _value_lines(lines, inner, value + '[' + item + ']', str(parts[2]),
                         method, depth + 1)
        lines.append(pad + 'writer.write("' + (']' if base == 'List' else '}')
                     + '")')
    if reprs:
        lines.append(pad + 'writer.write(")")')


def _method_source(st, method: str, spelled: str) -> str:
    lines = ['    def ' + method + '(self, mut writer: Some[Writer]):',
             '        writer.write(' + _literal(spelled + '(') + ')']
    sep = ''
    for pair in _field_names_and_types(st):
        lines.append('        writer.write("' + sep + str(pair[0]) + '=")')
        _value_lines(lines, '        ', 'self.' + str(pair[0]), str(pair[1]),
                     method, 0)
        sep = ', '
    lines.append('        writer.write(")")')
    return '\n'.join(lines) + '\n'


def _drop_memo_node(node) -> None:
    """Drop `node`'s own walk-memo entries without walking up the parent
    chain. The parent-chain walk in `_walk_ast_invalidate` is correct for a
    general mutation, but it destroys every ancestor memo (including the
    module stmt list). `synthesize_writable_defaults` appends methods to
    top-level structs inside `stmts`: dropping the struct's stale entry and
    then refreshing the stmt list once is enough, and avoids the catastrophic
    drop-and-rebuild storms that hung the mojoc whole-program self-host build
    (over-broad parent-chain invalidation of the stmt-list walk memo)."""
    from mojo.middle.exprtypes import _WALK_AST_MEMO, _WALK_INDEX_MEMO, _nid
    k = _nid(node)
    _WALK_AST_MEMO.pop(k, None)
    _WALK_INDEX_MEMO.pop(k, None)


def synthesize_writable_defaults(stmts, display: str = '') -> None:
    structs: dict = {}
    for st in stmts:
        if isinstance(st, StructDef):
            structs[str(st.name)] = st
    # Decide every answer before adding a method, so that the order of the
    # structs does not matter.
    wanted = []
    for name in structs:
        st = structs[name]
        for method in ('write_to', 'write_repr_to'):
            if (_declares_writable(st) and not _has_method(st, method)
                    and _printable(name, method, structs, [])):
                wanted.append([st, method])
    mutated = False
    for pair in wanted:
        st = pair[0]
        source = 'struct _Defaults:\n' + _method_source(
            st, str(pair[1]), display or str(st.name))
        parsed = Parser(py_tokenize(source)).parse_module()[0]
        st.methods.append(parsed.methods[0])
        _drop_memo_node(st)
        mutated = True
    if mutated:
        # Refresh the stmt list memo so it includes the synthesized methods.
        # Dropping only this node (not parents) keeps ancestor memos intact.
        _drop_memo_node(stmts)
        from mojo.middle.exprtypes import _walk_ast
        _walk_ast(stmts)


def instance_default_methods(concrete_src: str, base: str, type_args) -> str:
    """The source of the default methods a generic `Writable` struct's instance
    needs, to append to its template; '' for none. `concrete_src` is the
    instance, so its field types are concrete."""
    parsed = Parser(py_tokenize(concrete_src)).parse_module()
    structs: dict = {}
    for st in parsed:
        if isinstance(st, StructDef):
            structs[str(st.name)] = st
    if len(structs) != 1:
        return ''
    args = []
    for arg in type_args:
        args.append(type_spelling(str(arg)))
    out = ''
    for name in structs:
        st = structs[name]
        if st.type_param_names or st.bracket_params:
            return ''
        for method in ('write_to', 'write_repr_to'):
            if (_declares_writable(st) and not _has_method(st, method)
                    and _printable(name, method, structs, [])):
                out += '\n' + _method_source(
                    st, method, base + '[' + ', '.join(args) + ']')
    return out
