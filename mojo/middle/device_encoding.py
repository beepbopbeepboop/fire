"""The device-encoding size model, shared by the interpreter and the
compiled path.

`DeviceTypeEncoder`'s two questions -- a type's DEVICE encoding size (its
declared `comptime DeviceType` when it has one, else its host layout) and
its HOST layout size (fields in declaration order, each aligned up to its
own alignment capped at one word, the whole rounded up to the largest
field alignment) -- are asked in two engines:

  * the interpreter (`myinterpreter.py`'s part-3b model), which sizes
    RUNTIME type objects resolved through scopes, and
  * the compiled backend (`mojo/backend_gimple/device_select.py`'s
    enqueue-argument validation, GPU offload validation part 3c), which
    sizes ANNOTATION TEXT against the structs a module's own AST declares.

The resolution universes differ, so each engine keeps its own resolver;
everything that must agree is here, once: the scalar size table, the
annotation-argument splitter, the scalar-kind mapping and the encoding
compatibility rule. A second copy of any of those in either engine would
let the two diagnostics drift apart.

Everything here is pure text/table work returning None for "cannot model
this" -- the callers' conservative contract (a value or annotation this
engine cannot size is skipped, never guessed at).
"""

#: Host byte size of the builtin scalar spellings. This is the HOST layout
#: (`Int` is a word here); the device-side widths in
#: `mojo/backend_gimple/device_glue.py` (`Int` narrowing to 4-byte MSL
#: `int`) are a different contract and deliberately not reused.
SCALAR_SIZES_BY_NAME = {
    'Bool': 1, 'Int8': 1, 'UInt8': 1, 'Float8_e3m4': 1,
    'Int16': 2, 'UInt16': 2, 'Float16': 2, 'BFloat16': 2,
    'Int32': 4, 'UInt32': 4, 'Float32': 4,
    'Int': 8, 'UInt': 8, 'Int64': 8, 'UInt64': 8, 'Float64': 8,
    'Int128': 16, 'UInt128': 16,
    'Int256': 32, 'UInt256': 32,
}

#: Spellings whose device encoding is a pointer (one word).
POINTER_TYPE_NAMES = (
    'UnsafePointer', 'MutUnsafePointer', 'ImmutUnsafePointer', 'DeviceBuffer',
)


def scalar_kind_by_name(name):
    """'bool'/'int'/'uint'/'float' for a builtin scalar SPELLING, else None.

    The kind is what stops a same-width Float32 from being accepted where
    Int32 is declared (the interpreter's `_mojo_scalar_encoding_kind`
    answers the same question for runtime scalar objects)."""
    if name == 'Bool':
        return 'bool'
    if name in ('Int', 'Index') or name.startswith('Int'):
        return 'int'
    if name == 'UInt' or name.startswith('UInt'):
        return 'uint'
    if name.startswith('Float') or name == 'BFloat16':
        return 'float'
    return None


#: `DType.<member>` -> the scalar spelling it denotes.
DTYPE_MEMBER_SCALAR_NAMES = {
    'bool': 'Bool',
    'int8': 'Int8', 'int16': 'Int16', 'int32': 'Int32', 'int64': 'Int64',
    'uint8': 'UInt8', 'uint16': 'UInt16', 'uint32': 'UInt32',
    'uint64': 'UInt64',
    'float16': 'Float16', 'float32': 'Float32', 'float64': 'Float64',
    'bfloat16': 'BFloat16', 'float8_e3m4': 'Float8_e3m4',
}


def split_annotation_args(inner):
    """Split a subscript's argument text on top-level commas (nested
    brackets stay together, e.g. `SIMD[DType.float32, 4]`)."""
    args = []
    depth = 0
    current = ''
    for ch in inner:
        if ch == '[':
            depth += 1
        elif ch == ']':
            depth -= 1
        if ch == ',' and depth == 0:
            args.append(current.strip())
            current = ''
        else:
            current += ch
    if current.strip():
        args.append(current.strip())
    return args


def encoding_compatible(actual, expected):
    """Whether a capture's device encoding `actual` is encodable as the
    declared type's `expected`. Same kind of thing (scalar/SIMD/pointer/
    struct) is required, and for a scalar the KIND (int/uint/float/bool)
    is decisive while a size is required to match only when both sides
    state one: an argument whose width this engine cannot see (a plain
    literal) must not be refused for a width nobody stated."""
    if actual is None or expected is None:
        return True
    if actual[0] != expected[0]:
        return False
    if actual[0] == 'scalar':
        if actual[1] != expected[1]:
            return False
        return (actual[2] is None or expected[2] is None
                or actual[2] == expected[2])
    return actual == expected


def encoding_size(descriptor):
    """Byte size of an encoding descriptor, or None when it carries no
    size (a scalar whose width is unstated)."""
    if descriptor is None:
        return None
    if descriptor[0] == 'scalar':
        return descriptor[2]
    if descriptor[0] == 'simd':
        if descriptor[2] is None:
            return None
        return descriptor[2] * descriptor[3]
    if descriptor[0] == 'pointer':
        return 8
    if descriptor[0] == 'struct':
        return descriptor[2]
    return None


def _annotation_int(text):
    """A comptime count from annotation text (`4`), or None."""
    try:
        return int(text.strip())
    except (ValueError, AttributeError):
        return None


def _bracket_parts(text):
    """(base, [args]) for `Base[args...]` annotation text, else None."""
    bracket = text.find('[')
    if bracket >= 0 and text.endswith(']'):
        return text[:bracket].strip(), split_annotation_args(text[bracket + 1:-1])
    return None


def annotation_layout_size(text, structs, seen):
    """Host layout size of one annotation's type, against the AST struct
    table `structs` ({name: {'fields': [(field, ann), ...], ...}}), or
    None when this engine cannot model the spelling. `seen` breaks
    recursive-field cycles (the caller then skips the check)."""
    if text is None:
        # An unannotated `var x` field: one word, say so rather than guess
        # a narrower size the annotation never promised (the interpreter's
        # `_mojo_annotation_layout_size` answers the same for None).
        return 8
    text = text.strip()
    parts = _bracket_parts(text)
    if parts is not None:
        base, args = parts
        if base == 'SIMD' and len(args) == 2:
            elem = annotation_layout_size(args[0], structs, seen)
            width = _annotation_int(args[1])
            if elem is None or width is None:
                return None
            return elem * width
        if base == 'InlineArray' and len(args) == 2:
            elem = annotation_layout_size(args[0], structs, seen)
            count = _annotation_int(args[1])
            if elem is None or count is None:
                return None
            return elem * count
        if base == 'Tuple':
            offset = 0
            max_align = 1
            for arg in args:
                size = annotation_layout_size(arg, structs, seen)
                if size is None:
                    return None
                align = size if size < 8 else 8
                if align < 1:
                    align = 1
                if align > max_align:
                    max_align = align
                offset = ((offset + align - 1) // align) * align + size
            return ((offset + max_align - 1) // max_align) * max_align
        if base in POINTER_TYPE_NAMES:
            return 8
        # A generic user type (`Foo[...]`): its layout is Foo's.
        return annotation_layout_size(base, structs, seen)
    if '.' in text:
        head, tail = text.split('.', 1)
        if head.strip() == 'DType':
            scalar = DTYPE_MEMBER_SCALAR_NAMES.get(tail.strip())
            if scalar is not None:
                return SCALAR_SIZES_BY_NAME.get(scalar)
        # A qualified spelling this module's own AST does not declare:
        # unmodelled here, so the caller skips rather than guesses.
        return None
    if text in SCALAR_SIZES_BY_NAME:
        return SCALAR_SIZES_BY_NAME[text]
    return struct_layout_size(text, structs, seen)


def struct_layout_size(name, structs, seen):
    """Host layout size of struct `name` in the AST table: fields in
    declaration order, each aligned up to its own alignment (capped at
    one word), the whole rounded up to the largest field alignment --
    the part-3b layout rule. None when unmodelled or recursive."""
    entry = structs.get(name)
    if entry is None or name in seen:
        return None
    seen = seen + (name,)
    offset = 0
    max_align = 1
    for _field_name, field_ann in entry.get('fields') or []:
        size = annotation_layout_size(field_ann, structs, seen)
        if size is None:
            return None
        align = size if size < 8 else 8
        if align < 1:
            align = 1
        if align > max_align:
            max_align = align
        offset = ((offset + align - 1) // align) * align + size
    return ((offset + max_align - 1) // max_align) * max_align


def annotation_descriptor(text, structs, seen=()):
    """Device-encoding descriptor of an annotation's type:
    ('scalar', kind, size), ('simd', kind, element_size, width),
    ('pointer',), or ('struct', name, size) for an identity-encoded
    struct -- the comparable shape both engines' checks use. None when
    unmodelled (the caller skips the check)."""
    if not isinstance(text, str):
        return None
    text = text.strip()
    parts = _bracket_parts(text)
    if parts is not None:
        base, args = parts
        if base == 'SIMD' and len(args) == 2:
            elem = annotation_descriptor(args[0], structs, seen)
            width = _annotation_int(args[1])
            if elem is None or width is None or elem[0] != 'scalar':
                return None
            return ('simd', elem[1], elem[2], width)
        if base in POINTER_TYPE_NAMES:
            return ('pointer',)
        # A generic user type describes its base type's encoding.
        return annotation_descriptor(base, structs, seen)
    if '.' in text:
        head, tail = text.split('.', 1)
        if head.strip() == 'DType':
            scalar = DTYPE_MEMBER_SCALAR_NAMES.get(tail.strip())
            if scalar is not None:
                return ('scalar', scalar_kind_by_name(scalar),
                        SCALAR_SIZES_BY_NAME.get(scalar))
        return None
    if text in SCALAR_SIZES_BY_NAME or scalar_kind_by_name(text) is not None:
        return ('scalar', scalar_kind_by_name(text),
                SCALAR_SIZES_BY_NAME.get(text))
    return struct_encoding_descriptor(text, structs, seen)


def struct_encoding_descriptor(name, structs, seen=()):
    """Device-encoding descriptor of struct `name`: its declared
    `DeviceType`'s descriptor when it has one (that IS the encoding a
    device sees), else the identity ('struct', name, host size). A
    `DeviceType` cycle (`= Self`) falls back to the identity encoding,
    the same fallback the interpreter's size model uses."""
    entry = structs.get(name)
    if entry is None:
        return None
    device_type = entry.get('device_type')
    if device_type is not None and name not in seen:
        described = annotation_descriptor(
            device_type, structs, seen + (name,))
        if described is not None:
            return described
    size = struct_layout_size(name, structs, seen)
    if size is None:
        return None
    return ('struct', name, size)
