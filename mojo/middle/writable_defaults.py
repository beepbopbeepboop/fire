"""The `Writable` trait's default `write_to` / `write_repr_to`, as methods.

Mojo's defaults format a struct by reflection over its fields
(`std.format.Writable`), which this codegen cannot instantiate. A struct that
declares `Writable` and lacks one of the two methods gets it written out here as
ordinary Mojo, one statement per field:

    print(p)        ->  Point(x=1, name=ab)
    print(repr(p))  ->  Point(x=Int(1), name='ab')

Only a non-generic struct whose every field is a builtin scalar, a `String`, or
another struct that has the method is handled; any other keeps its methods as
they are. Applied in place to a parsed module's top-level statements;
idempotent (a struct that has a method is not given a second one).
"""
from fire_compiler import Parser, StructDef, py_tokenize
from mojo.middle.exprtypes import _walk_ast_invalidate

_INT_TYPES = ('Int', 'Int8', 'Int16', 'Int32', 'Int64',
              'UInt', 'UInt8', 'UInt16', 'UInt32', 'UInt64')
_FLOAT_TYPES = ('Float32', 'Float64')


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


def _is_builtin_field(type_name: str) -> bool:
    return (type_name in _INT_TYPES or type_name in _FLOAT_TYPES
            or type_name == 'Bool' or type_name == 'String')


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
        type_name = pair[1]
        if not (_is_builtin_field(type_name)
                or _printable(type_name, method, structs, seen)):
            ok = False
            break
    seen.pop()
    return ok


def _field_statement(field: str, type_name: str, method: str) -> str:
    value = 'self.' + field
    if not _is_builtin_field(type_name):
        return value + '.' + method + '(writer)'
    if type_name == 'Bool':
        return 'writer.write("True" if ' + value + ' else "False")'
    if method == 'write_to':
        return 'writer.write(' + value + ')' if type_name == 'String' \
            else 'writer.write(str(' + value + '))'
    if type_name == 'String':
        return 'writer.write(repr(' + value + '))'
    return 'writer.write("' + type_name + '(", str(' + value + '), ")")'


def _method_source(st, method: str) -> str:
    lines = ['    def ' + method + '(self, mut writer: Some[Writer]):',
             '        writer.write("' + str(st.name) + '(")']
    sep = ''
    for pair in _field_names_and_types(st):
        lines.append('        writer.write("' + sep + pair[0] + '=")')
        lines.append('        ' + _field_statement(pair[0], pair[1], method))
        sep = ', '
    lines.append('        writer.write(")")')
    return '\n'.join(lines) + '\n'


def synthesize_writable_defaults(stmts) -> None:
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
    for pair in wanted:
        st = pair[0]
        source = 'struct _Defaults:\n' + _method_source(st, pair[1])
        parsed = Parser(py_tokenize(source)).parse_module()[0]
        st.methods.append(parsed.methods[0])
        _walk_ast_invalidate(st)
