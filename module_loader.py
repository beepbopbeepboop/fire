"""Module loader for stdlib imports.

Resolves and loads .mojo module files from the official stdlib.
Parses imported modules and makes symbols available to the codegen.
"""
import os
import re
import ctypes
from pathlib import Path
from mojo.middle.global_ctypes import dispatch_table_global_ctype

# C keywords / gcc-reserved identifiers that cannot be used as parameter
# names in a generated extern (mirrors gimple_codegen._C_KEYWORDS +
# _C_PARAM_EXTRA_KEYWORDS). The scanner sanitizes param names against these.
_C_KEYWORDS = frozenset({
    'auto', 'break', 'case', 'char', 'const', 'continue', 'default', 'do',
    'double', 'else', 'enum', 'extern', 'float', 'for', 'goto', 'if',
    'inline', 'int', 'long', 'register', 'restrict', 'return', 'short',
    'signed', 'sizeof', 'static', 'struct', 'switch', 'typedef', 'union',
    'unsigned', 'void', 'volatile', 'while',
    '_Bool', '_Complex', '_Imaginary', '_Alignas', '_Alignof', '_Atomic',
    '_Generic', '_Noreturn', '_Static_assert', '_Thread_local',
    'nullptr', 'constexpr', 'thread_local', 'static_assert', 'typeof_unqual',
    'asm', '__asm__', 'typeof', '__typeof__',
})

HERE = os.path.dirname(os.path.abspath(__file__))

# The compiler's own source directory, as recorded at BUILD time. Empty under
# CPython (where `__file__` is real). The self-hosted build rewrites this one
# line when it imports this module (`gimple_codegen.bake_build_source_dir`),
# so the compiled binary knows where its source tree is without depending on
# the directory it is run from. Do not reformat the line: the rewrite matches
# it exactly and refuses to proceed if it is not found exactly once.
BUILD_SOURCE_DIR = ''


def compiler_source_dir(module_file: str) -> str:
    """The directory holding this compiler's own source, for the module whose
    `__file__` is `module_file`.

    Under CPython that is simply the module's directory. The self-hosted
    binary has no source location of its own -- `__file__` is the
    `<bootstrap>` placeholder in every compiled module, so `dirname(abspath(
    __file__))` answers the process CWD, and every "is this the compiler's
    own source?" decision then depended on where the binary was run. For
    `<bootstrap>` the answer is, in order: `MOJO_HOME` when set (the project
    root every runner of the binary names), else `BUILD_SOURCE_DIR` (the
    source directory baked in at build time). The CWD is never an answer: if
    neither is available the binary was built wrong, and this raises rather
    than guess. ONE function, so `gimple_codegen._SELFHOST_DIR` and this
    module's own gate cannot disagree."""
    if module_file != '<bootstrap>':
        return os.path.dirname(os.path.abspath(module_file))
    # The one-argument `os.environ.get` (a plain `char *`, NULL when unset),
    # not `get('MOJO_HOME', '')`: the two-argument form lowers to a ternary
    # whose arms the compiled path boxes as a tagged word, and the binary then
    # handed that box to `os.path.abspath` as text -- `_SELFHOST_DIR` came out
    # as `<cwd>/\x01` and every annotated-parameter program died reading
    # `<cwd>//fire_compiler.py`.
    _mh = os.environ.get('MOJO_HOME')
    if _mh:
        return os.path.abspath(_mh)
    if BUILD_SOURCE_DIR:
        return BUILD_SOURCE_DIR
    raise RuntimeError(
        'compiler_source_dir: this self-hosted binary has no compiler source '
        'directory: MOJO_HOME is unset and the build recorded none '
        '(BUILD_SOURCE_DIR is empty). Set MOJO_HOME to the project root, or '
        'rebuild the binary from the project.')


def _ml_parse_var_global(text: str) -> list:
    """`[name, annotation, rhs]` for a top-level `var NAME[: ANN][= RHS]` line
    (already stripped), or `[]` when the line is not that shape.

    Exactly what the regex it replaced accepted: `var`, whitespace, an
    identifier, an optional `: ANN` (ANN non-empty, no `=` in it), an optional
    `= RHS` (RHS non-empty), nothing else. Plain string scanning so the
    self-hosted build can run it (see the call site)."""
    n = len(text)
    if not text.startswith('var'):
        return []
    i = 3
    j = i
    while j < n and (text[j] == ' ' or text[j] == '\t'):
        j += 1
    if j == i:
        return []
    k = j
    if k < n and (text[k].isalpha() or text[k] == '_'):
        k += 1
        while k < n and (text[k].isalnum() or text[k] == '_'):
            k += 1
    else:
        return []
    name = text[j:k]
    rest = text[k:].strip()
    ann = ''
    rhs = ''
    if rest.startswith(':'):
        body = rest[1:]
        eq = body.find('=')
        if eq < 0:
            ann = body.strip()
        else:
            ann = body[:eq].strip()
            rhs = body[eq + 1:].strip()
            if not rhs:
                return []
        if not ann:
            return []
    elif rest.startswith('='):
        rhs = rest[1:].strip()
        if not rhs:
            return []
    elif rest != '':
        return []
    return [name, ann, rhs]


def _ml_plain_call_callee(rhs: str) -> str:
    """NAME for a whole-RHS `NAME(...)` call (one bare identifier, whose
    argument list closes exactly at the final character), else ''. `g()` and
    `g(1, (2))` qualify; `g() + 1`, `a.b()`, `g()()` and `"x"` do not."""
    e = _ml_ident_end(rhs, 0)
    if e == 0 or e >= len(rhs) or rhs[e] != '(':
        return ''
    for i in range(e, len(rhs)):
        if rhs[i] == ')' and _ml_paren_delta(rhs[e:i + 1]) == 0:
            return rhs[:e] if i == len(rhs) - 1 else ''
    return ''


def _ml_is_space(c) -> bool:
    """`c` is one of the characters a regex `\\s` matches in this compiler's
    own sources."""
    return c == ' ' or c == '\t' or c == '\n' or c == '\r' or c == '\f' or c == '\v'


def _ml_ident_end(text: str, i: int) -> int:
    """The end of the identifier starting at `i` (`[A-Za-z_][A-Za-z0-9_]*`),
    or `i` itself when none starts there."""
    n = len(text)
    if i < n and (text[i].isalpha() or text[i] == '_'):
        j = i + 1
        while j < n and (text[j].isalnum() or text[j] == '_'):
            j += 1
        return j
    return i


def _ml_set_global_name(line: str) -> str:
    """NAME for a column-0 `NAME = frozenset(...)` / `NAME = set(...)` line,
    else '' -- what `^NAME\\s*=\\s*(?:frozenset|set)\\s*\\(` matched."""
    k = _ml_ident_end(line, 0)
    if k == 0:
        return ''
    n = len(line)
    j = k
    while j < n and _ml_is_space(line[j]):
        j += 1
    if j >= n or line[j] != '=':
        return ''
    j += 1
    while j < n and _ml_is_space(line[j]):
        j += 1
    if line.startswith('frozenset', j):
        j += 9
    elif line.startswith('set', j):
        j += 3
    else:
        return ''
    while j < n and _ml_is_space(line[j]):
        j += 1
    if j < n and line[j] == '(':
        return line[:k]
    return ''


def _ml_ann_char(c) -> bool:
    """`c` may continue a container-global annotation (`[\\w.\\[\\], ]`)."""
    return c.isalnum() or c == '_' or c == '.' or c == '[' or c == ']' or c == ',' or c == ' '


def _ml_container_global(line: str) -> list[str]:
    """`[name, annotation, opener]` for a column-0 `NAME[: ANN] = {` or `= [`
    line, else `[]` -- what `^NAME\\s*(?::\\s*ANN)?\\s*=\\s*([\\{\\[])` matched,
    ANN being `[A-Za-z_][\\w.\\[\\], ]*` (returned stripped)."""
    k = _ml_ident_end(line, 0)
    if k == 0:
        return []
    n = len(line)
    j = k
    while j < n and _ml_is_space(line[j]):
        j += 1
    ann: str = ''
    if j < n and line[j] == ':':
        j += 1
        while j < n and _ml_is_space(line[j]):
            j += 1
        a0 = j
        if not (j < n and (line[j].isalpha() or line[j] == '_')):
            return []
        while j < n and _ml_ann_char(line[j]):
            j += 1
        ann = line[a0:j].strip()
        while j < n and _ml_is_space(line[j]):
            j += 1
    if j >= n or line[j] != '=':
        return []
    j += 1
    while j < n and _ml_is_space(line[j]):
        j += 1
    out: list[str] = []
    if j < n and (line[j] == '{' or line[j] == '['):
        # Built by appends into a `list[str]`, not returned as a 3-element
        # display: per-slot types inferred off the display disagreed with
        # the annotation's element type between the two compilers.
        out.append(line[:k])
        out.append(ann)
        out.append(line[j:j + 1])
    return out


_AUG_OPS = ('//=', '**=', '>>=', '<<=', '+=', '-=', '*=', '/=', '%=', '&=',
            '|=', '^=', '@=')


def _ml_triple_quote_state(line: str, open_q: str) -> str:
    """The triple-quote delimiter still OPEN after `line`, given the one open
    before it (empty when none). A delimiter is a run of three quotes, spelled
    with `chr(39)`/`chr(34)` below so this docstring cannot open one itself.

    A run inside a SINGLE-line string or after a `#` is not a delimiter, which
    is what makes the answer agree with Python: this file itself has a
    three-double-quote substring inside a single-quoted string in
    `_out_name_read_in_body`, and treating that as an opener inverted the state
    for the rest of the module. The answer is used to skip column-0 lines that
    are the body of a multi-line string -- exporting `NAME = 41` from one
    declares an accessor the defining module never emits, i.e. an undefined
    symbol at link time."""
    q3 = chr(39) * 3
    d3 = chr(34) * 3
    n = len(line)
    i = 0
    q = open_q
    while i < n:
        c = line[i]
        if q != '':
            if c == '\\':
                i += 2
                continue
            if line.startswith(q, i):
                q = ''
                i += 3
                continue
            i += 1
            continue
        if c == '#':
            return ''
        if line.startswith(q3, i):
            q = q3
            i += 3
            continue
        if line.startswith(d3, i):
            q = d3
            i += 3
            continue
        if c == "'" or c == '"':
            i += 1
            while i < n:
                if line[i] == '\\':
                    i += 2
                    continue
                if line[i] == c:
                    i += 1
                    break
                i += 1
            continue
        i += 1
    return q


def _ml_augmented_assign(line: str) -> tuple:
    """`(name, base_op, rhs)` for a `NAME <augop>= RHS` line, where `base_op`
    is the operator without its `=` (`'/'` for `A /= 2`), else `('', '', '')`.
    `x += 1`, `x //= 2`, `x >>= 3` qualify; a plain `x = 1`, a comparison
    (`x == 1`), a `#` comment and a name inside a string all answer empty (the
    name must be the line's first token and the operator must follow it
    directly). Indentation is deliberately ignored: a function-scope `global x`
    followed by `x += 1` rebinds the same module global."""
    n = len(line)
    i = 0
    while i < n and _ml_is_space(line[i]):
        i += 1
    e = _ml_ident_end(line, i)
    if e == i:
        return ('', '', '')
    j = e
    while j < n and _ml_is_space(line[j]):
        j += 1
    for op in _AUG_OPS:
        if line.startswith(op, j):
            after = j + len(op)
            if after < n and line[after] == '=':
                return ('', '', '')
            return (line[i:e], op[:-1], line[after:].strip())
    return ('', '', '')


def _ml_aug_value_ctype(rhs: str) -> str:
    """The C type of an augmented assignment's RHS when it is a whole-RHS
    number literal, else ''. An integer literal is `int64_t` here, not the
    `int` `_ml_py_number_ctype` answers for a small one: that is the type
    `resolve_shared._local_value_type` gives an `IntLiteral` operand, which is
    what the defining module's widening pass joins with."""
    n = _ml_py_number_ctype(rhs)
    if n == 'int' or n == 'int64_t':
        return 'int64_t'
    if n == 'double':
        return 'double'
    return ''


def _ml_augmented_global_ctype(base: str, augs: list) -> str:
    """The C type a module global ends up with after the augmented assignments
    `augs` (`[(base_op, rhs), ...]`, in source order) rebind it, starting from
    the type its one plain binding gave it (`base`). Mirrors
    `module_gen._phase17_apply_augmented_global_types` step for step, with the
    same `augmented_result_ctype` rule, so the export answers what the
    defining module's accessor returns. Returns '' (withhold the export) when
    the widening is not a numeric one the text scan can type: a non-numeric
    base, or an RHS that is not a whole-RHS number literal (`A /= n`, `A +=
    -1`, a string)."""
    from mojo.middle.types import TypeLattice, augmented_result_ctype
    if not TypeLattice.is_numeric(base):
        return ''
    cur = base
    for base_op, rhs in augs:
        rt = _ml_aug_value_ctype(rhs)
        if rt == '':
            return ''
        cur = TypeLattice.join(cur, augmented_result_ctype(base_op, cur, rt))
        if not TypeLattice.is_numeric(cur):
            return ''
    return cur


def _ml_scalar_global(line: str) -> list[str]:
    """`[name, annotation, rhs]` for a column-0 `NAME[: ANN] = RHS` line (a
    plain `=`, not `==`), else `[]`. ANN is returned stripped, '' when absent;
    RHS is the rest of the line, stripped. An annotation that is not a plain
    `_ml_ann_char` run (`str | None`) does not match at all."""
    k = _ml_ident_end(line, 0)
    if k == 0:
        return []
    n = len(line)
    j = k
    while j < n and _ml_is_space(line[j]):
        j += 1
    ann: str = ''
    if j < n and line[j] == ':':
        j += 1
        while j < n and _ml_is_space(line[j]):
            j += 1
        a0 = j
        if not (j < n and (line[j].isalpha() or line[j] == '_')):
            return []
        while j < n and _ml_ann_char(line[j]):
            j += 1
        ann = line[a0:j].strip()
        while j < n and _ml_is_space(line[j]):
            j += 1
    if j >= n or line[j] != '=':
        return []
    j += 1
    if j < n and line[j] == '=':
        return []
    rhs = line[j:].strip()
    if rhs == '':
        return []
    out: list[str] = []
    out.append(line[:k])
    out.append(ann)
    out.append(rhs)
    return out


def _ml_py_ann_ctype(ann: str) -> str:
    """The C type of a `.py` module global annotated `ann` (the head before any
    `[`), or '' when it has no scalar C type here. These are the types the
    DEFINING module's own accessor is emitted with: `int` and `bool` are both
    `int`, `float` is `double`, `str` is `char *` (the mojo branch's table is
    different -- there `Int` is int64_t -- and must not be shared)."""
    annb = ann.split('[', 1)[0].strip()
    if annb == 'str':
        return 'char *'
    if annb == 'float':
        return 'double'
    if annb == 'int' or annb == 'bool':
        return 'int'
    return ''


def _ml_plain_str_literal(rhs: str) -> bool:
    """True when `rhs` is exactly one quoted string literal with no quote of
    the same kind inside it (`'x'`, `"x"`). Concatenation (`'a' + b`), a
    triple-quoted or escaped string all answer False and stay unexported."""
    if len(rhs) < 2 or rhs[0] not in ('"', "'") or rhs[-1] != rhs[0]:
        return False
    return rhs[0] not in rhs[1:-1] and '\\' not in rhs


def _ml_radix_digit(c: str, radix: int) -> bool:
    """`c` is one ASCII digit of the given radix (16, 10, 8 or 2)."""
    if radix == 16:
        return ('0' <= c <= '9') or ('a' <= c <= 'f') or ('A' <= c <= 'F')
    if radix == 8:
        return '0' <= c <= '7'
    if radix == 2:
        return c == '0' or c == '1'
    return '0' <= c <= '9'


def _ml_radix_digit_value(c: str) -> int:
    """The numeric value of one ASCII digit `_ml_radix_digit` accepted."""
    if '0' <= c <= '9':
        return ord(c) - 48
    if 'a' <= c <= 'f':
        return ord(c) - 87
    return ord(c) - 55


_ML_C_INT_MAX = 2147483647
_ML_C_INT_MIN = -2147483648
# The largest signed 64-bit word. Both constants fit a C int64_t, which matters
# because this file is compiled by the self-hosted compiler: `0x10000000000000000`
# (2**64) does NOT fit and would arrive here as 0, and `0xFFFFFFFFFFFFFFFF`
# arrives as -1 -- see `_ml_int_literal_ctype` for why that is harmless.
_ML_I64_MAX = 0x7FFFFFFFFFFFFFFF
_ML_I64_MIN = -0x8000000000000000
_ML_U64_MASK = 0xFFFFFFFFFFFFFFFF


def _ml_int_literal_ctype(text: str, i: int, end: int, radix: int) -> str:
    """`int` / `int64_t` for the literal digits `text[i:end]` in `radix`,
    decided by VALUE the way the defining module decides it: the digits are
    taken as a signed 64-bit word (two's complement, so `0xffffffffffffffff`
    and its decimal spelling are -1) and the type is `int` only when that word
    fits a C int. Measured at the boundaries through `compile_module_to_c`
    (2026-11-23): `0xffffffff` -> int64_t, `0xffffffffffffffff` -> int,
    `0x8000000000000000` -> int64_t, `0xffffffff80000000` -> int,
    `0xffffffff7fffffff` -> int64_t.

    The two worlds this runs in read the same expression differently, and both
    readings are the answer: `_ML_U64_MASK` truncates to the low 64 bits under
    CPython's arbitrary-precision ints, while the SELF-HOSTED build's ints are
    already 64-bit, so the mask is `& -1` (a no-op) and `v` is already the
    signed reading. That is also why the re-reading below is guarded by
    `v > _ML_I64_MAX`: only CPython can get there."""
    v = 0
    for k in range(i, end):
        c = text[k]
        if c == '_':
            continue
        v = (v * radix + _ml_radix_digit_value(c)) & _ML_U64_MASK
    if v > _ML_I64_MAX:
        v = _ML_I64_MIN + (v - _ML_I64_MAX - 1)
    return 'int' if _ML_C_INT_MIN <= v <= _ML_C_INT_MAX else 'int64_t'


def _ml_digit_span(text: str, i: int, radix: int) -> int:
    """The index just past the run of radix-`radix` digits starting at `i`,
    where one `_` BETWEEN two digits of the run is allowed (`1_000`) and a
    leading or trailing `_` ends it. Answers `i` itself when there is no digit
    at `i`. Plain scanning, not a regex: this file is compiled by the
    self-hosted compiler, where `re` is not available inside a function."""
    n = len(text)
    j = i
    while j < n:
        c = text[j]
        if _ml_radix_digit(c, radix):
            j += 1
        elif (c == '_' and j > i and j + 1 < n
              and _ml_radix_digit(text[j + 1], radix)):
            j += 1
        else:
            break
    return j


def _ml_py_number_ctype(rhs: str) -> str:
    """`int` / `int64_t` / `double` for a whole-RHS Python NUMBER literal,
    else ''.

    Int: `41`, `0`, `1_000`, `0x29`, `0o17`, `0b101` -- typed by the VALUE
    (`_ml_int_literal_ctype`: `int` while the literal's signed 64-bit word
    fits a C int, `int64_t` otherwise; `_gscan_declare_global`'s IntLiteral
    row says `int`, but the defining module's Phase 1.7 widening and the
    accessor it emits follow the value -- measured at the boundaries
    `2147483647` vs `2147483648`, `0x7fffffff` vs `0x80000000`, and
    `0xffffffffffffffff`, which wraps to -1 and stays `int`).
    Float: `1.5`, `.5`, `1.`, `1e9`, `1.5e-3` -- the exponent's sign is part
    of the literal, a LEADING sign is not (`-41` is a UnaryOp, which the
    defining module types from `_quick_type` as `int64_t`, so it must not be
    claimed here)."""
    n = len(rhs)
    if n == 0:
        return ''
    # `0x29` / `0o17` / `0b101`: a radix marker then radix digits.
    if n > 2 and rhs[0] == '0' and rhs[1] in 'xXoObB':
        radix = 16 if rhs[1] in 'xX' else (8 if rhs[1] in 'oO' else 2)
        end = _ml_digit_span(rhs, 2, radix)
        if end != n or end == 2:
            return ''
        return _ml_int_literal_ctype(rhs, 2, end, radix)
    i = _ml_digit_span(rhs, 0, 10)
    int_end = i
    is_float = False
    if i < n and rhs[i] == '.':
        is_float = True
        frac = _ml_digit_span(rhs, i + 1, 10)
        if i == 0 and frac == i + 1:
            return ''          # a lone `.` with no digit on either side
        i = frac
    if i < n and rhs[i] in 'eE':
        is_float = True
        j = i + 1
        if j < n and rhs[j] in '+-':
            j += 1
        exp = _ml_digit_span(rhs, j, 10)
        if exp == j:
            return ''          # `1e`, `1e+`
        i = exp
    if i != n or (i == 0):
        return ''
    if is_float:
        return 'double'
    return _ml_int_literal_ctype(rhs, 0, int_end, 10)


def _ml_py_literal_ctype(rhs: str) -> str:
    """The C type the DEFINING `.py` module gives a whole-RHS scalar literal
    -- `char *` for a plain string, `int` / `int64_t` for a number or a bool,
    `double` for a float -- or '' when `rhs` is not one. Each answer is the
    type that module's own `__mojo_global_get_` accessor returns for the same
    literal (module_gen's `_gscan_declare_global` literal rows plus the
    out-of-range widening its Phase 1.7 pass applies), which is what makes the
    importer's extern and the accessor agree by construction."""
    if _ml_plain_str_literal(rhs):
        return 'char *'
    if rhs == 'True' or rhs == 'False':
        return 'int'
    return _ml_py_number_ctype(rhs)


def _ml_py_global_ctype(ann: str, rhs: str, exports: dict) -> str:
    """The C type a `.py` sibling's `NAME[: ANN] = RHS` global is exported
    with, or '' to leave it unexported (its reads then keep the stub, as they
    always did). An annotation decides it alone. Unannotated, a whole-RHS
    scalar literal (`NAME = 'x'`, `NAME = 41`, `NAME = 1.5`, `NAME = True`)
    qualifies with the type the defining module's own accessor returns for it
    (see `_ml_py_literal_ctype`), as does a whole-RHS `callee(...)` to a
    same-file `def` whose C return is a pointer, `char *` or `double`: that is
    the rule the defining module applies to the same RHS, so the importer's
    extern matches its accessor."""
    if ann != '':
        return _ml_py_ann_ctype(ann)
    lit = _ml_py_literal_ctype(rhs)
    if lit != '':
        return lit
    callee = _ml_plain_call_callee(rhs)
    if callee == '' or callee not in exports:
        return ''
    ent = exports[callee]
    if ent.get('kind') is not None or 'c_return_type' not in ent:
        return ''
    ct = ent['c_return_type']
    if ct == 'char *' or ct == 'double' or ct.endswith(' *'):
        return ct
    return ''


def _ml_from_imports(content: str) -> list[str]:
    """`[module, names_blob, module, names_blob, ...]` for every column-0
    `from MOD import (a, b)` (the blob is what the parentheses hold, which may
    span lines), followed by every column-0 `from MOD import a, b` (the rest of
    the line, which may not contain `(`) -- the two `re.MULTILINE` scans this
    replaced, in the same order."""
    out_paren: list = []
    out_plain: list = []
    n = len(content)
    pos = 0
    while pos < n:
        eol = content.find('\n', pos)
        if eol < 0:
            eol = n
        if content.startswith('from', pos):
            j = pos + 4
            j0 = j
            while j < n and _ml_is_space(content[j]):
                j += 1
            m0 = j
            if j > j0 and j < n and (content[j].isalpha() or content[j] == '_'):
                while j < n and (content[j].isalnum() or content[j] == '_' or content[j] == '.'):
                    j += 1
                mod = content[m0:j]
                j1 = j
                while j < n and _ml_is_space(content[j]):
                    j += 1
                if j > j1 and content.startswith('import', j):
                    j += 6
                    j2 = j
                    while j < n and _ml_is_space(content[j]):
                        j += 1
                    if j > j2 and j < n:
                        if content[j] == '(':
                            close = content.find(')', j + 1)
                            if close >= 0:
                                out_paren.append(mod)
                                out_paren.append(content[j + 1:close])
                        elif j < eol:
                            blob = content[j:eol]
                            if blob.find('(') < 0:
                                out_plain.append(mod)
                                out_plain.append(blob)
        pos = eol + 1
    return out_paren + out_plain


def _ml_idents(text: str) -> list[str]:
    """Every `[A-Za-z_][A-Za-z0-9_]*` in `text`, in order."""
    out: list = []
    n = len(text)
    i = 0
    while i < n:
        c = text[i]
        if c.isalpha() or c == '_':
            j = _ml_ident_end(text, i)
            out.append(text[i:j])
            i = j
        else:
            i += 1
    return out


def _ml_def_logical_lines(content: str) -> list[str]:
    """`content`'s physical lines, with every `def`/`fn` signature that spans
    several lines joined back into ONE line (its first line's indentation
    kept, the continuation lines' stripped text appended with single spaces).

    The export scan reads one line at a time, and a signature split across
    lines has no `)` on its first line, so it was dropped entirely: a
    module-level `def compile_to_gimple(mojo_src: str, do_imports: bool =
    False, filename: str = "",\n    auto_gpu: bool = True) -> str:` produced no
    export record, so an importer of it got no prototype, no parameter names
    and no defaults, and its keyword call lowered to a bare one-argument call
    (`fire_compiler.py`'s `compile_to_gimple(src, do_imports=False,
    filename=filename)` on master). Parenthesis depth is counted outside
    string literals; a comment line inside the signature is skipped, since
    the signature's own text is what the scan reads."""
    out: list = []
    lines = content.split('\n')
    i = 0
    n = len(lines)
    while i < n:
        raw = lines[i]
        i += 1
        stripped = raw.strip()
        if not (stripped.startswith('def ') or stripped.startswith('fn ')):
            out.append(raw)
            continue
        depth = _ml_paren_delta(stripped)
        joined = raw.rstrip()
        while depth > 0 and i < n:
            cont = lines[i].strip()
            i += 1
            if not cont or cont.startswith('#'):
                continue
            joined = joined + ' ' + cont
            depth += _ml_paren_delta(cont)
        out.append(joined)
    return out


def _ml_paren_delta(text: str) -> int:
    """Count of `(` minus `)` in `text`, ignoring anything inside a
    '...' or "..." string literal (a `\\`-escaped quote does not end one) and
    anything after a `#` comment."""
    delta = 0
    quote = ''
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if quote:
            if c == '\\':
                i += 2
                continue
            if c == quote:
                quote = ''
        elif c in ('"', "'"):
            quote = c
        elif c == '#':
            break
        elif c == '(':
            delta += 1
        elif c == ')':
            delta -= 1
        i += 1
    return delta


def _ml_number_kind(s: str) -> int:
    """2 when `s` STARTS with `-?DIGITS.DIGITS`, 1 when it is entirely
    `-?DIGITS`, else 0 — the two `re.match` shapes the global scan used."""
    n = len(s)
    i = 0
    if i < n and s[i] == '-':
        i += 1
    d0 = i
    while i < n and s[i].isdigit():
        i += 1
    if i == d0:
        return 0
    if i == n:
        return 1
    if s[i] == '.':
        j = i + 1
        k = j
        while k < n and s[k].isdigit():
            k += 1
        if k > j:
            return 2
    return 0


def _ml_as_str(e: object) -> str:
    """Re-tag a value the self-hosted backend erased to int64_t back to `str`.
    Identity on CPython; the char* bits are intact, only the static type was lost.
    Used at signature-string interpolation sites so an erased `c_return_type`
    prints its text, not its pointer address (determinism)."""
    return e


def _mkfn(sig):
    before_paren = sig.split('(')[0].strip()
    parts = before_paren.rsplit(None, 1)  # split on last whitespace token
    ret = 'void'
    if len(parts) > 1:
        ret = parts[0].strip()
    return {'c_return_type': ret, 'c_parameters': [], 'signature': sig,
            'return_type': ret, 'parameters': []}


_TESTING_EXPORTS = {
    'assert_equal':        _mkfn('void assert_equal (...)'),
    'assert_true':         _mkfn('void assert_true (...)'),
    'assert_false':        _mkfn('void assert_false (...)'),
    'assert_almost_equal': _mkfn('void assert_almost_equal (...)'),
    'assert_raises':       _mkfn('void assert_raises (...)'),
    'assert_not_equal':    _mkfn('void assert_not_equal (...)'),
}


# Reflection table layout (mirrors reflect.h). Defined at module scope — NOT
# nested inside read_reflection — so the self-host codegen emits their struct
# typedefs at top level (a class nested in a function is referenced but never
# declared in the generated C).


def _out_name_read_in_body(lines: list, start: int, indent: int, name: str) -> bool:
    """True when the body of the `def` on `lines[start]` (indented past `indent`)
    reads `name` other than as a plain `name = e` assignment target. Docstrings
    are skipped. The same test as mojo/middle/out_result.py's `_reads_name`, on
    text: the scan must not rewrite a function the lowering leaves alone."""
    import re as _re
    body = []
    for raw in lines[start + 1:]:
        if raw.strip() == '':
            continue
        ind = len(raw) - len(raw.lstrip(' '))
        if ind <= indent:
            break
        body.append(raw.strip())
    in_doc = False
    word = _re.compile(r'\b' + _re.escape(name) + r'\b')
    for ln in body:
        if ln.count('"""') % 2 == 1:
            in_doc = not in_doc
            continue
        if in_doc:
            continue
        m = _re.match(r'^' + _re.escape(name) + r'\s*=(?!=)\s*(.*)$', ln)
        if m:
            if word.search(m.group(1)):
                return True
            continue
        if word.search(ln):
            return True
    return False

def _out_param_names(params_str: str) -> set:
    """Names of the parameters in a `def` parameter-list text that carry the
    `out` convention (`out result: T`)."""
    names = set()
    for _pp in params_str.split(','):
        if ':' not in _pp:
            continue
        _head, _ = _pp.split(':', 1)
        _words = _head.split()
        if _words[:1] == ['out'] and len(_words) >= 2:
            names.add(_words[-1])
    return names

class _ReflectSym(ctypes.Structure):
    _fields_ = [('name', ctypes.c_char_p), ('signature', ctypes.c_char_p),
                ('addr', ctypes.c_void_p), ('kind', ctypes.c_int32)]


class _ReflectTable(ctypes.Structure):
    _fields_ = [('magic', ctypes.c_uint32), ('version', ctypes.c_uint32),
                ('n_syms', ctypes.c_uint32), ('reserved', ctypes.c_uint32),
                ('syms', ctypes.POINTER(_ReflectSym))]

# The stdlib path's finder lives in the LEAF module `stdlib_path` (which imports
# only `os`), not here, and the three finder names are re-exported so every
# existing caller — tests, tools — keeps importing them from the module it always
# did; `STDLIB_PATH` is computed here from that finder exactly as before.
# `cas.stdlib_fingerprint` needs the path too, and it must NOT drag this module
# into a compile: this module is part of the compiler's own import closure, so a
# function-scoped `from module_loader import STDLIB_PATH` there inlined the WHOLE
# compiler (123 MB of C, 6.5 GB peak) into any compile that touched `cas`,
# RESOURCE-killing the `gimple` job at its 4 GB class. See stdlib_path.py's
# docstring.
from stdlib_path import (_STDLIB_CHECKOUTS, _find_stdlib_path,  # noqa: F401  (re-export)
                         _is_stdlib_root)
STDLIB_PATH = _find_stdlib_path()


# Everything below that is found relative to the compiler's own tree (the test
# modules, the host shims) must not depend on the directory a self-hosted binary
# is run from: there `HERE` above is the CWD. Reassigned here, after
# `compiler_source_dir` and `BUILD_SOURCE_DIR` exist.
if __file__ == '<bootstrap>':
    HERE = compiler_source_dir(__file__)

TEST_PATH = os.path.join(HERE, 'runtime')  # For test modules

# Canonical stdlib module names the CHECKED-OUT stdlib does not carry as
# source, mapped to a host-side shim source in this repo. `std.gpu.host` is
# the canonical spelling of Modular's `max.gpu.host` (see module_aliases.py);
# the stdlib moved that package to `max` and no longer has a `std/gpu` tree at
# all, so without this the compiled backend resolved nothing for the name and
# reported `unable to locate module 'gpu'`. The shim file's BASENAME is
# deliberately `<canonical name with dots as underscores>.mojo`: it lives
# outside STDLIB_PATH, so `module_name_for_path` takes its basename as the
# module qualifier, and that has to equal the qualifier the canonical module
# spelling produces or an imported symbol's definition and its extern
# declaration disagree on the C name.
_HOST_SHIM_SOURCES = {
    'std.gpu.host': os.path.join(HERE, 'runtime', 'host_shims',
                                 'std_gpu_host.mojo'),
    # The per-architecture descriptors (`A100`, `GPUInfo`): Modular's
    # `max.gpu.host.info`, a sibling shim with its own basename.
    'std.gpu.host.info': os.path.join(HERE, 'runtime', 'host_shims',
                                      'std_gpu_host_info.mojo'),
    # CPython's `contextlib` has no source in the Mojo stdlib checkout and
    # the loader refuses bare non-`std` names, so compiled uses of it used
    # to degrade to opaque stubs (and `AsyncExitStack()` in a coroutine body
    # refused the module). The shim hand-ports the exit-stack family in the
    # subset the compiler accepts; see the file's own docstring for scope.
    # The interpreter never consults this table and keeps CPython's module.
    'contextlib': os.path.join(HERE, 'runtime', 'host_shims',
                               'contextlib.mojo'),
}


def host_shim_source(module_name: str) -> str | None:
    """The in-tree host-shim source for `module_name`, or None when the name
    is not a host shim.

    The one test of the HOST-SHIM ORIGIN: a shim wears a stdlib-looking
    canonical name (`std.gpu.host`) but is LOCAL source in this repo, not a
    stdlib-dylib member — so callers must not infer "stdlib module" from
    the name (or from the shim file's path, which sits under TEST_PATH)
    and skip inlining its source. `can_resolve_module_path` already
    answers False for a shim for exactly this reason; this is the same
    fact, asked positively. Keyed on the CANONICAL name, like
    `_HOST_SHIM_SOURCES` itself (the parser canonicalises
    `max.gpu.host` to `std.gpu.host` — see module_aliases.py)."""
    return _HOST_SHIM_SOURCES.get(module_name)


def _package_qualified_name(path: str) -> str:
    """The qualifier of a module OUTSIDE the stdlib tree: its basename, prefixed by
    each enclosing package directory (one holding an `__init__.py`), outermost first.

    `mojo/middle/types.py` is `mojo_middle_types` and `mojo/ir/types.py` is
    `mojo_ir_types`; a bare `types` named both, so two modules shared one symbol prefix.
    It is also what an importer derives from the dotted import (`mojo.middle.types`
    with the dots made underscores), so the definer's symbols and every importer's call
    sites and declarations come from one spelling. A module in a directory that is not a
    package (a test file, a top-level script) keeps its bare basename."""
    base = os.path.splitext(os.path.basename(path))[0].replace('-', '_')
    parts = [base]
    d = os.path.dirname(path)
    while d and d != '/' and os.path.exists(d + '/__init__.py'):
        parts.insert(0, os.path.basename(d).replace('-', '_'))
        d = os.path.dirname(d)
    return '_'.join(parts)


def module_name_for_path(path: str) -> str:
    """Path-relative module name so __init__.mojo files from different
    packages get unique symbol prefixes (std_os___init__ vs std___init__).
    Falls back to basename for modules outside STDLIB_PATH (e.g. test
    modules) — os.path.relpath would produce '../../../...' paths with dots
    that are invalid in C identifiers and cause GCC to reject the generated
    .c file.

    Single source of truth for "which module owns this file", shared by
    build_stdlib_dylib.py (compiling a module to its own .o) and
    gimple_codegen.py (resolving an imported struct's home module at a
    cross-module call site) — both MUST derive a struct's module-qualified
    C symbol from the exact same function applied to the exact same
    resolved file path, or the two sides can disagree (e.g. a naive
    dotted-import-string transform like 'std.os'.replace('.', '_') gives
    'std_os', but a struct physically defined in std/os/__init__.mojo needs
    'std_os___init__' to match what this function returns when compiling
    that file directly) — that divergence would turn "module qualification"
    into a NEW class of undefined-symbol linker error. See ABI.md's
    "Functions and methods" section and STDLIB-BUGS.md for the collision
    class this fixes."""
    # Strip the STDLIB_PATH prefix with plain string slicing FIRST, rather
    # than relying on os.path.relpath: the compiled backend lowers
    # relpath(p, start) to a stub that returns p unchanged, so the
    # self-hosted compiler derived this qualifier from the ABSOLUTE path
    # (`_Users_..._stdlib_std_testing___init__`) while the python3 shim
    # derived the relative one (`std_testing___init__`) — the same module
    # compiled to two different symbol prefixes, and every imported-symbol
    # extern that used the qualifier diverged between the two. Slicing is
    # identical on both sides. Fall back to relpath for a path that isn't
    # literally under STDLIB_PATH (the old behavior).
    _pfx = STDLIB_PATH.rstrip('/') + '/'
    if not path.startswith(_pfx):
        # Outside STDLIB_PATH: always the basename, decided by the
        # startswith test ALONE. The old code fell back to
        # `os.path.relpath(path, STDLIB_PATH)` and then tested
        # `rel.startswith('..')` — but `os.path.relpath` is a self-host
        # codegen STUB that returns its first argument unchanged, so on
        # the compiled backend a RELATIVE path like `runtime/test_helper.mojo`
        # came back verbatim (no leading `..`), took the dotted-relative
        # branch, and produced the qualifier `runtime_test_helper` where
        # CPython's real relpath produced `test_helper` — every imported
        # symbol from such a module got a different C symbol prefix
        # (`runtime_test_helper_mojo_double_9f63a2` vs
        # `test_helper_mojo_double_9f63a2`), a real stage1-vs-stage2
        # `make bootstrap` divergence (example_imports.mojo).
        return _package_qualified_name(path)
    rel = path[len(_pfx):]
    if rel.startswith('..'):
        return _package_qualified_name(path)
    # '/', not os.sep: the compiled backend leaves `os.sep` opaque (see
    # gimple_gen_exprs.py's `os` member handling), and every supported host
    # path here is slash-separated.
    return os.path.splitext(rel)[0].replace('/', '_').replace('-', '_')


_IMPORTED_NAMES_MEMO: dict[str, set] = {}


def scan_imported_names(src_content):
    """Every word on a `from <module> import ...` line of `src_content`.

    A struct name a function returns is an IMPORTED struct exactly when it is a
    word on such a line. This replaces a per-function
    `re.search(r'^\\s*from\\s+[\\w.]+\\s+import\\b.*\\b' + name + r'\\b', src, re.M)`, which
    rescanned the whole source once per function returning a capitalised name; in the
    self-hosted binary the regex engine allocates per start position and never frees
    (measured: 50 GB of a 57 GB allocation sample on `--dump-full fire.py`). One pass
    per source text, the answer kept for the next ask."""
    if src_content in _IMPORTED_NAMES_MEMO:
        return _IMPORTED_NAMES_MEMO[src_content]
    _names: set = set()
    for _il in src_content.split('\n'):
        _im = re.match(r'^\s*from\s+[\w.]+\s+import\b(.*)', _il)
        if _im:
            for _w in re.findall(r'\w+', _im.group(1)):
                _names.add(_w)
    _IMPORTED_NAMES_MEMO[src_content] = _names
    return _names


class ModuleLoader:
    """Loads and caches Mojo modules from stdlib."""

    def __init__(self):
        self.loaded_modules: dict = {}  # module_path -> parsed AST
        self.exported_symbols: dict = {}  # (module, name) -> type_info
        self._path_cache: dict = {}  # absolute file path -> exports (see load_module_from_path)

    def can_resolve_module_path(self, module_name: str) -> bool:
        """Non-raising predicate mirroring `resolve_module_path`'s own
        acceptance test (test-module-under-TEST_PATH, or `std`/`std.*`).
        Callers on the compiled backend must use this to GUARD a call to
        `resolve_module_path`/`load_module` rather than wrapping the call
        in try/except: this codegen's compiled `try`/`except` does not
        reliably catch a raised exception (a documented gap — see the
        `_is_py_sibling` pre-filter comments in gimple_gen_infra.py /
        gimple_gen_funcs.py), so a genuine non-stdlib Python import (e.g.
        `from dataclasses import dataclass`, real stdlib source this
        project's own `myinterpreter.py` uses) reached `resolve_module_
        path`'s `raise` UNCAUGHT and crashed the whole
        `MOJO_NO_SHIM=1 --dump` compile instead of just skipping that
        one import's externs."""
        parts = module_name.split('.')
        if module_name in _HOST_SHIM_SOURCES:
            # A host shim is a LOCAL source module, not a stdlib-dylib member:
            # answering True here made the compiled path look for its symbols
            # in the prebuilt stdlib dylib (where they are not) and dispatch
            # `import std.gpu.host as m; m.DeviceContext` through the runtime's
            # reflection, which does not know the shim's structs
            # (`AttributeError: device_id` on the constructed value). False
            # routes it through the same inline/sibling machinery a project's
            # own `import helper as h` uses.
            return False
        if len(parts) == 1 and not parts[0].startswith('std'):
            if os.path.exists(os.path.join(TEST_PATH, parts[0] + '.mojo')):
                return True
        return parts[0] == 'std'

    def resolve_module_path(self, module_name: str) -> str:
        """Convert module name to file path.

        std.memory → .../stdlib/std/memory/__init__.mojo
        std.memory.Pointer → .../stdlib/std/memory/__init__.mojo (same module)
        test_helper → .../runtime/test_helper.mojo (for testing)

        A name in `_HOST_SHIM_SOURCES` resolves to this repo's host-side shim
        source instead of the (absent) stdlib file — see that table.
        """
        if module_name in _HOST_SHIM_SOURCES:
            return _HOST_SHIM_SOURCES[module_name]
        parts = module_name.split('.')

        # Check for test modules first (simple names like 'test_helper')
        if len(parts) == 1 and not parts[0].startswith('std'):
            test_file = os.path.join(TEST_PATH, parts[0] + '.mojo')
            if os.path.exists(test_file):
                return test_file

        # Standard stdlib imports
        if parts[0] != 'std':
            raise ValueError(f"Only stdlib and test imports supported: {module_name}")

        # Build path: std/submodule/__init__.mojo
        path_parts = [STDLIB_PATH] + parts + ['__init__.mojo']
        path = os.path.join(*path_parts)

        # Fallback: try just the submodule file
        if not os.path.exists(path):
            alt_parts = [STDLIB_PATH] + parts[:-1] + [parts[-1] + '.mojo']
            alt_path = os.path.join(*alt_parts)
            if os.path.exists(alt_path):
                return alt_path

        return path

    def load_module(self, module_name: str) -> dict:
        """Load a module and extract exported symbols with full signatures.

        Returns dict mapping symbol names to their type info:
          {
            'symbol_name': {
              'return_type': 'int',
              'parameters': [('param_name', 'int'), ...],
              'signature': 'int symbol_name (int param_name, ...)'
            },
            ...
          }
        """
        if module_name in self.loaded_modules:
            return self.loaded_modules[module_name]

        # Hardcoded exports for modules whose signatures the simple parser cannot parse
        _HARDCODED = {
            'std.testing': _TESTING_EXPORTS,
            'std.testing.testing': _TESTING_EXPORTS,
            'testing': _TESTING_EXPORTS,
        }
        if module_name in _HARDCODED:
            self.loaded_modules[module_name] = _HARDCODED[module_name]
            return _HARDCODED[module_name]

        path = self.resolve_module_path(module_name)
        exports = self.load_module_from_path(path)
        self.loaded_modules[module_name] = exports
        return exports

    # Cache for load_module_from_path, keyed by absolute file path — separate
    # from `loaded_modules` (keyed by the STDLIB-resolved module NAME string,
    # which a local/sibling project module never has: resolve_module_path
    # raises "Only stdlib and test imports supported" for anything not under
    # STDLIB_PATH/TEST_PATH). Callers that already resolved an arbitrary
    # local .mojo file's path themselves (e.g. gimple_codegen.py's sibling-
    # import fallback for `fire dylib`'s per-module standalone compiles,
    # which resolves local project modules via imports.resolve_source /
    # _resolve_test_relative_module instead of this class's stdlib-only
    # resolve_module_path) call this directly, keeping the exact same
    # signature-extraction logic `load_module` itself uses for stdlib/test
    # modules — one implementation, two entry points, per this project's
    # "consolidate, don't duplicate" convention. (self._path_cache is set
    # up in __init__.)
    def _py_sibling_exports(self, content: str, pydir: str, path: str) -> dict:
        """`{name: export entry}` for every name a column-0 `from SIBLING import
        ...` in the `.py` source `content` pulls from a sibling in `pydir`
        (never `path` itself). The first sibling that exports a name wins."""
        out: dict = {}
        _reexp = _ml_from_imports(content)
        for _rxi in range(0, len(_reexp) - 1, 2):
            _srcmod = _ml_as_str(_reexp[_rxi])
            _names_blob = _ml_as_str(_reexp[_rxi + 1])
            _sib = os.path.join(pydir, _srcmod.split('.')[-1] + '.py')
            if not os.path.isfile(_sib) or _sib == path:
                continue
            _sib_exp = self.load_module_from_path(_sib)
            for _nm in _ml_idents(_names_blob):
                if _nm in _sib_exp:
                    out.setdefault(_nm, _sib_exp[_nm])
        return out

    def load_module_from_path(self, path: str) -> dict:
        """Extract exported fn/def signatures from an ARBITRARY .mojo file
        path (no STDLIB_PATH/TEST_PATH restriction — see docstring above).
        Same text-scan/`_mojo_type_to_c` logic `load_module` uses once it
        has resolved a stdlib/test module name to a path; factored out so
        both a name-based stdlib/test lookup and a path-based local-sibling
        lookup share one implementation."""
        if path in self._path_cache:
            return self._path_cache[path]

        if not path or not os.path.exists(path):
            self._path_cache[path] = {}
            return {}

        try:
            with open(path, 'r') as f:
                content = f.read()

            exports = {}

            # BUG-2026-023 (box.3d/game): the C-stdlib skip below exists to
            # keep THIS compiler's prelude headers (stdio's remove/rename,
            # math's nan/abs, ...) from conflicting with an unqualified
            # extern — a concern that only applies to STDLIB/TEST modules,
            # whose exported symbols the extern-emission pass emits under
            # their bare C names. A LOCAL PROJECT module (game mod code:
            # `def remove(t: Tuff, amount: Int) -> Int` in tuff.mojo) is
            # compiled with its symbols module-qualified AND
            # overload-suffix-mangled (`mod_tuff_tuff_remove_2ea17f`), so a
            # same-named C stdlib function can never collide — but skipping
            # it here silently DELETED the export, the importer's
            # FromImportStmt registration then marked the alias unresolved,
            # and every call site bound to a weak "unavailable in compiled
            # mode" stub that returned 0 instead of mutating (the exact
            # "remove/craft leave counts unchanged" signature of
            # BUG-2026-023). Apply the filter ONLY when scanning this
            # compiler's own stdlib/test trees.
            _apply_c_stdlib_skip = path.startswith(STDLIB_PATH + os.sep) or \
                path.startswith(TEST_PATH + os.sep)

            # C standard library function names that are already declared by
            # our prelude headers (stdint/stdlib/string/math/stdio). Returning
            # them from load_module would cause _emit_stdlib_import_externs to
            # emit a conflicting extern (e.g. int64_t nan(void) vs double
            # nan(const char *) from <math.h>).
            _C_STDLIB_SKIP = frozenset({
                'abort', 'exit', '_exit',
                'malloc', 'calloc', 'realloc', 'free',
                'memcpy', 'memmove', 'memset', 'memcmp', 'memchr',
                'strlen', 'strcmp', 'strncmp', 'strcpy', 'strncpy',
                'strcat', 'strncat', 'strstr', 'strchr', 'strrchr',
                'strtok', 'strerror', 'strdup', 'strndup',
                'printf', 'fprintf', 'sprintf', 'snprintf',
                'fopen', 'fclose', 'fread', 'fwrite', 'fseek', 'ftell',
                'fflush', 'fgets', 'fputs', 'feof', 'ferror', 'fileno',
                'stdin', 'stdout', 'stderr',
                'sin', 'cos', 'tan', 'asin', 'acos', 'atan', 'atan2',
                'sinh', 'cosh', 'tanh',
                'sqrt', 'cbrt', 'pow', 'exp', 'log', 'log2', 'log10',
                'ceil', 'floor', 'round', 'trunc',
                'fabs', 'fmod', 'hypot',
                'nan', 'nanf',
                'rand', 'srand', 'abs',
                'getenv', 'setenv', 'unsetenv',
                'system', 'atexit',
                'remove', 'rename',
                'time', 'clock', 'difftime', 'mktime',
                'localtime', 'gmtime', 'asctime', 'ctime', 'strftime',
                'signal', 'raise',
                'dlopen', 'dlsym', 'dlclose', 'dlerror',
                'index', 'rindex',
                'isalpha', 'isdigit', 'isalnum', 'isspace',
                'isupper', 'islower', 'toupper', 'tolower',
            })

            def _scan_source(src_content):
                """Extract fn/def exports from Mojo source text into exports dict."""
                # Pre-pass: count how many times each bare name is DEFINED
                # (fn/def), including multi-line signatures. Names defined more
                # than once are overloaded; the single-signature model can't
                # represent them, so they are emitted as a variadic extern
                # `name(...)` which accepts any call arity (the codegen's
                # _resolve_overload handles real overloads for local functions;
                # this only affects imported externs). Without this, a
                # multi-line overload (e.g. std.math.iota's 3-param
                # UnsafePointer version) is invisible to the single-line scan,
                # leaving a wrong-arity extern that breaks its call sites.
                _overloaded: set = set()
                _name_counts: dict = {}
                for _l in src_content.split('\n'):
                    _l = _l.strip()
                    if _l.startswith('fn ') or _l.startswith('def '):
                        _n = _l[3:] if _l.startswith('fn ') else _l[4:]
                        _n = _n.split('[')[0].split('(')[0].strip()
                        if _n and (not _apply_c_stdlib_skip or _n not in _C_STDLIB_SKIP):
                            _name_counts[_n] = _name_counts.get(_n, 0) + 1
                _overloaded = {n for n, c in _name_counts.items() if c > 1}

                # NOTE: a function whose signature includes a struct type
                # defined in ANOTHER file (e.g. box.3d/game's real
                # `chest_total_count(c: Chest, item_id: UInt64)`) is a KNOWN,
                # separate, deeper gap this text-only scan does not attempt
                # to solve: this scan's blind int64_t default for `Chest`
                # disagrees with the struct's own defining module's real,
                # struct_field_types-aware C parameter type, so the overload-
                # suffix hash this scan computes for such a function can
                # differ from the hash its own compile actually used —
                # producing an honest undefined-symbol link/dlopen failure
                # for THAT function specifically, not the silent wrong-value
                # weak-stub binding this whole fix (see bugs/DYLIB_sibling_
                # import_calls_bind_to_weak_stubs.md) addresses for ordinary
                # (scalar-signature) functions. A local `struct Name` pre-
                # scan promoting such params to `Name *` was tried and
                # reverted: while it fixes the HASH, the extern declaration
                # text this scan emits into a DIFFERENT file's own
                # translation unit then references `Name` as a bare type
                # with no typedef/forward-declaration visible there (the
                # established convention for a genuinely cross-TU struct
                # reference this codebase already uses elsewhere — see
                # gimple_codegen.py's Span/StringSlice handling in
                # `_mojo_type_to_c` — is an opaque int64_t handle, not the
                # literal struct pointer type), which broke unrelated,
                # previously-working cross-module calls elsewhere in the
                # same file (confirmed: box.3d/game/lib/game_ffi.mojo
                # regressed from a clean build to "unknown type name
                # 'World'" compile errors). Solving this correctly needs the
                # real struct-materialization machinery (_find_imported_
                # struct / struct_field_types) this text scan deliberately
                # doesn't have — out of scope here; left as an honest
                # (link-time, not silent) failure for that narrower case.

                # Block stack for nested-def detection: (indent, kind), kind
                # 'fn' or 'other'. Maintained as the loop walks (see the
                # nested-closure note on the skip below for the measured
                # failure this exists for).
                _block_stack: list = []
                _all_def_lines = _ml_def_logical_lines(src_content)
                for _li, _raw_line in enumerate(_all_def_lines):
                    line = _raw_line.strip()
                    if not line or line.startswith('#'):
                        continue
                    _indent = len(_raw_line) - len(_raw_line.lstrip(' '))
                    while _block_stack and _block_stack[-1][0] >= _indent:
                        _block_stack.pop()
                    _is_defline = line.startswith('fn ') or line.startswith('def ')
                    _nested_def = _is_defline and any(
                        _k == 'fn' for _i, _k in _block_stack)
                    if _is_defline:
                        _block_stack.append((_indent, 'fn'))
                    elif line.endswith(':'):
                        _block_stack.append((_indent, 'other'))
                    if _nested_def:
                        # A nested closure (`def inner` inside a function
                        # body): the stripped-line match used to register it
                        # as a module-level function export, and — because the
                        # param extraction only keeps ANNOTATED params (`if
                        # ':' in param`) while the Python stdlib's nested defs
                        # are unannotated — the entry came out `int64_t
                        # fsdecode (void)`: a 0-arg prototype the importer
                        # emits as `extern int64_t os_fsdecode (void);` for
                        # `os.fsdecode(x)` — gcc's "too many arguments ...
                        # expected 0, have 1" at Lib/ntpath.py:317/373/387/461
                        # and Lib/posixpath.py:266/278/325 (the
                        # os_fsdecode/os_fsencode 0-arg-stub class on rows
                        # 10/24/25, measured 2026-10-24). It is doubly wrong:
                        # the C function a nested def compiles to is named
                        # after the ENCLOSING function (closure_lifted_name:
                        # `outer_inner`), so the `module_name` symbol the
                        # extern names does not exist at all — the
                        # module-level binding (`fsencode, fsdecode =
                        # _fscodec()` in os.py) is a VALUE, and its
                        # cross-module call falls to the dynamic dispatch
                        # path, which refuses loudly rather than binding to a
                        # non-existent symbol. Module-level defs inside
                        # module-level control flow and class methods are NOT
                        # nested: their innermost open block is 'other', and
                        # they register exactly as before. The overload
                        # COUNTING pre-pass above deliberately still sees
                        # nested defs, so a module-level def that merely
                        # shares a name with a nested one keeps its measured
                        # variadic treatment byte for byte.
                        continue
                    # Match 'fn name(...) -> Type:' or 'fn name(...)'
                    if line.startswith('fn ') or line.startswith('def '):
                        # Remove 'fn ' or 'def '
                        is_fn = line.startswith('fn ')
                        sig = line[3:] if is_fn else line[4:]

                        # Extract function name and parameters
                        if '(' not in sig or ')' not in sig:
                            continue

                        paren_start = sig.index('(')
                        paren_end = sig.rindex(')')

                        name_part = sig[:paren_start].strip()
                        # Strip generic parameters first (e.g.,
                        # 'listdir[PathLike]' → 'listdir') before
                        # whitespace split, since generics contain no
                        # spaces and would become the last token.
                        _brk = name_part.find('[')
                        if _brk >= 0:
                            name = name_part[:_brk].strip().split()[-1]
                        else:
                            name = name_part.split()[-1] if name_part else ''
                        params_str = sig[paren_start + 1:paren_end].strip()

                        if not name or (_apply_c_stdlib_skip and name in _C_STDLIB_SKIP):
                            continue

                        # Extract return type
                        return_type = 'int'  # default
                        int_annotated = False
                        if '->' in sig:
                            after_arrow = sig.split('->')[-1].split(':')[0].strip()
                            return_type = after_arrow if after_arrow else 'int'
                            int_annotated = after_arrow == 'int'

                        # Extract parameters as list of (name, type) tuples
                        _MOJO_PARAM_MODS = {'var', 'owned', 'inout', 'borrowed', 'mut',
                                            'ref', 'out', 'copy', 'read', 'write'}
                        parameters = []
                        if params_str:
                            for param in params_str.split(','):
                                param = param.strip()
                                if ':' in param:
                                    param_name, param_type = param.split(':', 1)
                                    # Strip Mojo mutability keywords from parameter name
                                    words = param_name.strip().split()
                                    words = [w for w in words if w not in _MOJO_PARAM_MODS]
                                    param_name = words[-1] if words else '_p'
                                    param_type = param_type.strip()
                                    parameters.append((param_name, param_type))

                        # A pointer-typed `out` result is a pointer RETURN (see
                        # mojo/middle/out_result.py, which the definer and the
                        # import parse both apply): drop the parameter and return
                        # `struct <Pointee> *`, so the extern and the overload hash
                        # (now over no parameters) match the definition.
                        _ptr_out = [(_pn, _pt) for _pn, _pt in parameters
                                    if _pt.strip().startswith(('Pointer[', 'UnsafePointer['))
                                    and _pn in _out_param_names(params_str)]
                        _ptr_return_c = None
                        _ptr_pointee = None
                        # Mirror mojo/middle/out_result.py: a body that reads the out name
                        # (anything but a plain `name = e` target) is not rewritten.
                        if _ptr_out and _out_name_read_in_body(
                                _all_def_lines, _li, _indent, _ptr_out[0][0]):
                            _ptr_out = []
                        if '->' not in sig and len(_ptr_out) == 1:
                            _pn0, _pt0 = _ptr_out[0]
                            _inner = _pt0.split('[', 1)[1].split(',', 1)[0].split(']', 1)[0].strip()
                            if _inner and '[' not in _inner:
                                return_type = None
                                parameters = [(_n, _t) for _n, _t in parameters if _n != _pn0]
                                _ptr_return_c = f'struct {_inner} *'
                                _ptr_pointee = _inner

                        # Build C signature from extracted info
                        if return_type is None:
                            # The pointee is mapped like any return annotation, so an
                            # imported struct registers its layout here; only a struct
                            # this module cannot name (private to its home) falls back to
                            # the tag spelling.
                            try:
                                _pee = _ml_as_str(self._mojo_type_to_c(_ptr_pointee))
                            except Exception:
                                _pee = 'int64_t'
                            c_return_type = (_pee[:-2].rstrip() + ' *') if _pee.endswith(' *') else _ptr_return_c
                        else:
                            try:
                                c_return_type = _ml_as_str(self._mojo_type_to_c(return_type))
                            except Exception:
                                c_return_type = 'int64_t'
                        # A return annotation naming a struct this module IMPORTS (`-> Passwd`
                        # with `from .pwd import Passwd`) maps to the word above; the struct
                        # is a pointer, so its extern returns `struct X *` (the same C type
                        # as the definition's `X *`).
                        if (isinstance(return_type, str) and c_return_type == 'int64_t'
                                and re.match(r'^[A-Z]\w*$', return_type.strip())
                                and return_type.strip() in scan_imported_names(src_content)):
                            c_return_type = f'struct {return_type.strip()} *'
                        # An `out` parameter is the result: the definer emits the
                        # function void and writes through the pointer, so the
                        # extern must be void too (see emit_calls._lower_out_param_call).
                        # Only a plain (non-generic) annotation: that is the one shape the
                        # caller rewrite supports (a struct object it allocates).
                        if '->' not in sig and any(
                                _pp.split(':', 1)[0].split()[:1] == ['out']
                                and '[' not in _pp.split(':', 1)[1]
                                for _pp in params_str.split(',') if ':' in _pp):
                            c_return_type = 'void'
                        c_params = []
                        _star_idx = None
                        for idx_p, (pname, ptype) in enumerate(parameters):
                            if pname.startswith('*'):
                                _star_idx = idx_p
                                break
                        # Sanitize C-keyword param names (asm, sizeof, etc.) the
                        # same way gimple_codegen._safe_field does — the extern's
                        # param list must be valid C. Inlined (no nested closure)
                        # so the self-host compiler handles it.
                        def _safe_pn(pn):
                            if pn in _C_KEYWORDS:
                                return '_kw_' + pn
                            return pn
                        if _star_idx is not None:
                            # Fixed params come first, then the '...' packing
                            # sentinel ONLY when *args is the last parameter.
                            # If *args is followed by (keyword-only) params, the
                            # single-signature model can't represent them after
                            # '...' in C — drop the trailing params rather than
                            # emit an invalid `(..., x)`.
                            for (pname, ptype) in parameters[:_star_idx]:
                                if '=' in ptype:
                                    bare_type = ptype.split('=')[0].strip()
                                else:
                                    bare_type = ptype
                                try:
                                    c_type = self._mojo_type_to_c(bare_type)
                                except Exception:
                                    c_type = 'int64_t'
                                if c_type == 'void':
                                    c_type = 'int64_t'
                                c_params.append(f"{c_type} {_safe_pn(pname)}")
                            c_params.append('...')
                        else:
                            for pname, ptype in parameters:
                                # Strip default values (e.g., 'String = ""' becomes 'String')
                                if '=' in ptype:
                                    bare_type = ptype.split('=')[0].strip()
                                else:
                                    bare_type = ptype
                                try:
                                    c_type = self._mojo_type_to_c(bare_type, param=True)
                                except Exception:
                                    c_type = 'int64_t'
                                # A named parameter can never be typed 'void' in C
                                # (only the sole, unnamed '(void)' no-args marker is
                                # legal) -- e.g. a parameter annotated `: None`
                                # resolves to 'void' via _mojo_type since that's the
                                # correct RETURN-type mapping for NoneType, but is
                                # invalid here. Box it the same way gimple_codegen.py's
                                # own _param_ctype already does for the exact same
                                # case ("A named PARAMETER can never be typed void").
                                if c_type == 'void':
                                    c_type = 'int64_t'
                                c_params.append(f"{c_type} {_safe_pn(pname)}")

                        if name in exports:
                            existing = exports[name]
                            existing['signature'] = _ml_as_str(existing['c_return_type']) + ' ' + name + ' (...)'
                            existing['c_parameters'] = []
                            existing['parameters'] = []
                            existing['variadic'] = True
                            continue

                        # Overloaded name (defined more than once in this file,
                        # e.g. std.math.iota's several overloads): the single-
                        # signature model can't represent all of them, so emit a
                        # variadic extern `name(...)` that accepts any arity.
                        # This is the LAST overload's return type; the first
                        # single-line overload was parsed above but overloaded
                        # names must be variadic to satisfy every call site.
                        if name in _overloaded:
                            c_signature = _ml_as_str(c_return_type) + ' ' + name + ' (...)'
                            c_params = []
                        else:
                            c_param_str = ', '.join(c_params) if c_params else 'void'
                            c_signature = _ml_as_str(c_return_type) + ' ' + name + ' (' + c_param_str + ')'

                        exports[name] = {
                            'return_type': return_type,
                            'int_annotated': int_annotated,
                            'parameters': parameters,
                            'c_return_type': c_return_type,
                            'c_parameters': c_params,
                            'signature': c_signature,
                        }

            # Extract function definitions with full signatures
            _scan_source(content)

            # Self-host `.py` compiler modules: a module-scope
            # `NAME = frozenset({...})` / `NAME = set(...)` global is a real
            # export the `.mojo`-only `var NAME = ...` scan above never saw,
            # so an importer's cross-TU reference (`from gimple_codegen import
            # _C_RESERVED_FUNCS`, itself re-exported from gimple_ctypes) fell
            # to the codegen's "undeclared -> (int64_t)0" path — a NULL set
            # into `mojo_set_difference` / `mojo_set_union` -> segfault in the
            # compiled compile_to_gimple. SCOPED to frozenset/set-CALL RHS
            # only: the compiler's Phase-1.7 global-type inference doesn't
            # recognise `frozenset(...)` so its accessor return type is
            # `int64_t` (boxed pointer) — matching the extern emitted here.
            # Dict / set-LITERAL / list globals get a precise `MojoDict *` /
            # `MojoSet *` accessor from their home compile that a blind
            # int64_t extern here would CONFLICT with, so they are left out
            # (they weren't the crash and their undeclared->0 fallback, while
            # imprecise, is not a hard failure).
            _selfhost_dir = compiler_source_dir(__file__)
            # STILL OPEN (see bugs/CODEGEN_selfhost_actual_types_identifier_
            # field_key.md's "module_loader.py" section for the full trail):
            # the original `os.path.dirname(os.path.abspath(path)) ==
            # _selfhost_dir` string compare is FALSE self-hosted even though
            # both operands are, by construction, "the directory containing
            # this compiler's own .py files" computed the identical way
            # (`dirname(abspath(__file__))`) from two different modules
            # (gimple_codegen.py's module-level `_SELFHOST_DIR` vs this
            # function's own local `_selfhost_dir`). Ruled out empirically,
            # in order: (1) string-hash corruption in the `==` itself --
            # `os.path.dirname`/`os.path.abspath`'s return values came back
            # with a working `os.path.isfile()` but a corrupted `len()`
            # (same failure class as `os.path.join`'s return value, fixed
            # elsewhere in this session), so switched the comparison to
            # `os.path.samefile()` (a stat()-based directory-IDENTITY check,
            # not a string compare) to sidestep it entirely -- but (2)
            # `samefile()` ALSO reports the two directories as different,
            # meaning this isn't just a string-representation artifact: the
            # two independently-computed "self-host source directory"
            # values are ACTUALLY resolving to different real filesystem
            # locations self-hosted, for a reason not yet found (candidates:
            # `__file__`'s compiled-in placeholder value differs per module
            # rather than being the uniform "<bootstrap>" this session
            # otherwise assumed everywhere; or CWD itself somehow differs
            # between when gimple_codegen.py's module-level constant gets
            # evaluated vs when this function runs). `samefile()` is kept
            # regardless -- it is strictly more correct than the string
            # compare it replaced and correctly returns False here rather
            # than papering over a still-real mismatch with a coincidental
            # string comparison that used to sometimes match by luck.
            #
            # ROOT CAUSE FOUND AND FIXED: `__file__` IS the uniform
            # `"<bootstrap>"` placeholder in every module self-hosted
            # (confirmed directly: `len(__file__) == 11`, `__file__ ==
            # '<bootstrap>'` is True) -- that part of this session's working
            # model was correct. The actual culprit was `os.getcwd()`
            # itself: `len(os.getcwd())` read back as **0** self-hosted,
            # right here in this function, even though nothing about the
            # CWD had changed. Root cause: `os.getcwd()` (as a CALL, e.g.
            # `os.getcwd()`, distinct from the `os.path`/`os.sep`-style
            # attribute accesses) had NO lowering case anywhere in
            # gimple_gen_methods.py/gimple_gen_exprs.py/gimple_gen_calls.py
            # at all -- confirmed via a full grep for "getcwd" across every
            # gimple_gen_*.py before the fix. It fell all the way through
            # to the generic opaque-module-call fallback for an
            # unrecognized module method, which stubs the result to a bare
            # `int64_t 0` -- not a boxing/return-type-inference bug: the
            # real runtime function (`int_getcwd` in runtime/
            # fire_runtime.c`, itself correct all along -- a plain `malloc`
            # + real `getcwd()` libc call) was simply never being called.
            # `len()` on a NULL char* legitimately returns 0, matching the
            # symptom exactly. Other `os.getcwd()` call sites in the SAME
            # compile (e.g. gimple_codegen.py's module-level `_SELFHOST_DIR
            # = os.path.dirname(os.path.abspath(__file__))` constant) only
            # ever "worked" because the python3 SHIM evaluates them
            # directly in real CPython -- this was a compiled-path-only
            # bug, invisible to every shim-only check. Fixed by adding a
            # real `module_name == 'os' and method_name == 'getcwd'` case
            # in gimple_gen_methods.py (mirroring the existing `os.
            # listdir()` case just below it) that calls `int_getcwd`, plus
            # registering `int_getcwd` in gimple_codegen.py's call-signature
            # table so link-mode's own separate-TU codegen resolves its
            # return type correctly too.
            try:
                _selfhost_gate = os.path.samefile(
                    os.path.dirname(os.path.abspath(path)), _selfhost_dir)
            except OSError:
                _selfhost_gate = False
            if path.endswith('.py') and _selfhost_gate:
                _pydir = os.path.dirname(path)
                # `NAME = frozenset(...)` / `set(...)` -> boxed int64_t accessor
                # (Phase 1.7 doesn't classify a `frozenset(...)` CALL, so the
                # home emits an int64_t accessor and this extern must match).
                # `NAME: set = {...}` / `NAME = {x, ...}` / `NAME: dict = {...}`
                # / `NAME = {k: v}` / `NAME: list = [...]` / `NAME = [...]` — a
                # container LITERAL global. The home compile's Phase 1.7 gives
                # these a precise `MojoSet *` / `MojoDict *` / `MojoList *`
                # accessor, so this extern must declare the SAME type (a blind
                # int64_t extern would `conflicting types` against the home
                # definition). Without exporting them at all, a re-exported
                # such global (`from generated_dispatch import _CMP_OPS as
                # _GD_CMP_OPS` in gimple_ctypes.py) fell to codegen's
                # "undeclared -> (int64_t)0" -> NULL set into
                # `mojo_set_contains_str` -> SEGV lowering any BinaryOp.
                #
                # SCOPED to `generated_dispatch.py`: it is nothing BUT
                # cross-module dispatch-table container globals, every one of
                # which its home compile emits a `__mojo_global_get_` accessor
                # for. A broader match hits modules (gimple_codegen.py,
                # gimple_ctypes.py) whose same-named `{...}` globals are also
                # locally re-defined / imported both ways, so the importer
                # extern raced the home's own decl -> `conflicting types for
                # 'gimple_codegen__mojo_global_get__RUNTIME_FUNCS'`.
                _scan_container_literals = (
                    os.path.basename(path) == 'generated_dispatch.py')
                _local_set_globals = set()
                for _line in content.split('\n'):
                    if not _line or _line[0] in ' \t#':
                        continue
                    _ls = _line.rstrip()
                    # Plain scanners (`_ml_set_global_name`,
                    # `_ml_container_global`, `_ml_from_imports`,
                    # `_ml_idents`), not the `import re as _re_py` patterns
                    # they replace: the self-hosted compiler runs no regex
                    # through a function-local alias, so this whole block
                    # raised there and every generated_dispatch table
                    # global (`_BIN_OPS`, ...) went unexported.
                    _sgn = _ml_set_global_name(_ls)
                    if _sgn and _sgn not in exports:
                        _local_set_globals.add(_sgn)
                        # The owner declares this global from the same dispatch
                        # table (mojo/middle/global_ctypes.py), so the importer's
                        # extern must agree or gcc rejects the two declarations.
                        _sgn_ctype = dispatch_table_global_ctype(_sgn)
                        if _sgn_ctype is None:
                            _sgn_ctype = 'int64_t'
                        exports[_sgn] = {
                            'kind': 'global_var', 'c_return_type': _sgn_ctype,
                            'home_module_path': path}
                        continue
                    if not _scan_container_literals:
                        continue
                    _cm = _ml_container_global(_ls)
                    if not _cm or _cm[0] in exports:
                        continue
                    _nm = _ml_as_str(_cm[0])
                    _ann = _ml_as_str(_cm[1])
                    _open = _ml_as_str(_cm[2])
                    _annb = _ann.split('[', 1)[0].strip().lower()
                    if _annb in ('dict', 'mapping'):
                        _crt = 'MojoDict *'
                    elif _annb in ('set', 'frozenset'):
                        _crt = 'MojoSet *'
                    elif _annb in ('list', 'tuple', 'sequence'):
                        _crt = 'MojoList *'
                    elif _open == '[':
                        _crt = 'MojoList *'
                    else:
                        # `{...}` with no annotation — a set literal `{a, b}` or
                        # a dict literal `{k: v}`. `:` at brace-depth 1 before
                        # the first top-level `,` means dict.
                        _body = _ls[_ls.index('{') + 1:]
                        _depth, _is_dict = 1, False
                        for _ch in _body:
                            if _ch in '([{':
                                _depth += 1
                            elif _ch in ')]}':
                                _depth -= 1
                                if _depth == 0:
                                    break
                            elif _ch == ':' and _depth == 1:
                                _is_dict = True
                                break
                            elif _ch == ',' and _depth == 1:
                                break
                        _crt = 'MojoDict *' if _is_dict else 'MojoSet *'
                    _local_set_globals.add(_nm)
                    exports[_nm] = {
                        'kind': 'global_var', 'c_return_type': _crt,
                        'home_module_path': path}
            # Scalar globals: `NAME: str = ...`, `NAME: int = ...`,
            # `NAME = 41` / `NAME = 'x'` / `NAME = 1.5` / `NAME = True` (a
            # whole-RHS scalar literal), `NAME = callee(...)` (all three
            # decided by `_ml_py_global_ctype`), in ANY `.py` module, not
            # only the compiler's own directory. The scan types a
            # global exactly as its home module's accessor is typed, so an
            # outside-dir definer exports the same entry a compiler sibling
            # does. Gating it to `_selfhost_dir` left a separate compile of
            # `from k_src import NAME` (k_src.py outside the compiler dir)
            # reading `(int64_t)0` for a `str` global. Without an export, a
            # function-scoped `from M import NAME` declared the name as a
            # no-signature `extern int64_t NAME (...)` and read it through a
            # `_funcptr_` stub, not the defining module's `M__mojo_global_get_
            # NAME` accessor. Anything whose type is not decided here stays
            # unexported, as before. The set/container scans above stay gated:
            # they carry the conflicting-declaration cases documented there.
            if path.endswith('.py'):
                _pydir = os.path.dirname(path)
                # Names this module imports from its sibling modules, with
                # the sibling's own export entry. A callee that is re-exported
                # (`from stdlib_path import _find_stdlib_path`, then
                # `STDLIB_PATH = _find_stdlib_path()`) is typed by the sibling
                # that DEFINES it, exactly as the home module types its accessor.
                _sib_exp_by_name = self._py_sibling_exports(content, _pydir, path)
                _callee_exports = dict(_sib_exp_by_name)
                _callee_exports.update(exports)
                # Names this module REBINDS with an augmented assignment
                # (`X = 41` then `X /= 2`, at module scope or under `global
                # X` in a body). The defining module's
                # `_phase17_apply_augmented_global_types` widens the accessor
                # after its literal/annotation rows: `double` for `A = 9; A /=
                # 2` (also for the ANNOTATED `A: int = 9; A /= 2`), `int64_t`
                # for `C = 3; C += 1`. The widening is typed here by
                # `_ml_augmented_global_ctype`, which applies the SAME
                # `augmented_result_ctype` rule as the definer, so the export
                # is the accessor's type rather than a guess. The one case the
                # text scan cannot decide is a name with more than one plain
                # binding (a second `X = ...`, or one under `global X` in a
                # body): its base type is the definer's join of all of them,
                # so it is withheld and reads the old stub, where a
                # wrong-typed extern reads garbage. Over-approximated (a LOCAL
                # `X += 1` in a function without `global X` also counts), which
                # again only withholds.
                _aug_stmts: dict = {}
                # Lines that are real module-level code. A `NAME = 41` line
                # inside a multi-line string is not code: this tree's own
                # fixtures embed whole generated programs in `"""..."""` (e.g.
                # test_formal_x86_64_dylib.py's `BODY_MODULE` carries
                # `LITERAL = 3` on its own column-0 line), and exporting those
                # declares an accessor the defining module never emits -- an
                # undefined symbol at link time.
                _code_lines = []
                _in_triple = ''
                for _line in content.split('\n'):
                    if _in_triple != '':
                        _in_triple = _ml_triple_quote_state(_line, _in_triple)
                        continue
                    _in_triple = _ml_triple_quote_state(_line, '')
                    if _in_triple == '':
                        _code_lines.append(_line)
                for _aline in _code_lines:
                    _an, _aop, _arhs = _ml_augmented_assign(_aline)
                    if _an != '':
                        _aug_stmts.setdefault(_an, []).append((_aop, _arhs))
                # Plain bindings of each name anywhere in the module, at any
                # indentation (see the docstring: a `global` body binding
                # rebinds the same global).
                _plain_binds: dict = {}
                for _line in _code_lines:
                    _pb = _ml_scalar_global(_line.lstrip())
                    if len(_pb) != 0:
                        _plain_binds[_pb[0]] = _plain_binds.get(_pb[0], 0) + 1
                for _line in _code_lines:
                    if not _line or _line[0] in ' \t#':
                        continue
                    _sg = _ml_scalar_global(_line)
                    if len(_sg) == 0 or _sg[0] in exports:
                        continue
                    _sgt = _ml_py_global_ctype(_sg[1], _sg[2], _callee_exports)
                    if _sgt == '':
                        continue
                    if _sg[0] in _aug_stmts:
                        if _plain_binds.get(_sg[0], 0) != 1:
                            continue
                        _sgt = _ml_augmented_global_ctype(_sgt, _aug_stmts[_sg[0]])
                        if _sgt == '':
                            continue
                    # `FLAG = True` / `FLAG: bool = False`: the accessor is
                    # `int` (a C word), but the VALUE is a Python bool, and
                    # the importer's `print` must render True/False. Carried
                    # as its own key so the C type stays what the definer's
                    # accessor returns. An augmented name is no longer a bool
                    # (`FLAG = True; FLAG += 1` is an int), so it never carries
                    # the flag.
                    _sg_entry = {
                        'kind': 'global_var', 'c_return_type': _sgt,
                        'home_module_path': path}
                    if _sg[2] in ('True', 'False') and _sg[0] not in _aug_stmts:
                        _sg_entry['py_bool'] = True
                    exports[_sg[0]] = _sg_entry
                # Re-exports: `from SIBLING import (a, b)` — a set global not
                # defined locally but surfaced through this module carries the
                # sibling's own home accessor.
                for _nm, _si in _sib_exp_by_name.items():
                    if (isinstance(_si, dict) and _si.get('kind') == 'global_var'
                            and _si.get('c_return_type') in (
                                'int64_t', 'MojoSet *', 'MojoDict *', 'MojoList *')
                            and _nm not in exports):
                        exports[_nm] = dict(_si)

            # Extract module-scope PLAIN `var NAME = EXPR` globals (not
            # `comptime` — those are handled separately, by re-parsing and
            # constant-folding the imported module's own source directly at
            # the call site in gimple_codegen.py's `_prefold_imported_
            # comptime`, since a comptime constant's VALUE — not a runtime
            # symbol reference — is what a bare cross-module import needs).
            # See BUG-2026-009 (box.3d/game): a bare `from X import
            # <module_global>` for a plain `var` was previously invisible
            # to this scanner entirely (only fn/def signatures were ever
            # extracted here), so `_emit_stdlib_import_externs`/its callers
            # in gimple_codegen.py had no way to know the name even existed,
            # let alone that it needs a real cross-translation-unit
            # reference into the DEFINING module's own storage — the
            # importing module's own compile (each `fire dylib` module is a
            # fully independent translation unit — see driver.compile_dylib)
            # silently fell through to codegen's "unknown identifier"
            # placeholder (0 / NULL), reading zero or segfaulting on a
            # stale/garbage pointer instead. This entry is consumed by
            # gimple_codegen.py's `_emit_imported_global_accessors`, which
            # declares a real `extern <c_type> <mod>__mojo_global_get_<name>
            # (void);` and routes any bare read of the imported name through
            # a call to it — a synthesized accessor function the DEFINING
            # module (see gen_module's own "Module-level globals" emission)
            # unconditionally exports for every one of its own module-scope
            # `var` globals, mirroring how every free function is already
            # unconditionally exported (no separate "who imports me"
            # tracking needed on the defining side).
            #
            # Deliberately NOT using an AST parse here (this whole file's
            # established convention — see `_scan_source`'s own docstring
            # comparison to gimple_codegen.py — is a fast, dependency-free
            # text scan, the same approach already used for fn/def). Only a
            # top-level (column-0, no indent) `var NAME = EXPR` line counts;
            # anything inside a function/struct body is indented and never
            # matches. `EXPR`'s own shape (not its evaluated value — this
            # scanner cannot evaluate arbitrary expressions) picks the C
            # return type: a scalar literal shape maps to the same concrete
            # C type gimple_codegen.py's own real compile would give it;
            # everything else (in particular a constructor call like
            # `World()`) defaults to `int64_t`, matching this codebase's
            # established convention that a struct-instance global is always
            # stored/returned as a boxed pointer via int64_t (see
            # gimple_codegen.py's own "Globals are stored at C level as
            # int64_t (boxed pointers)..." — the SAME default this scanner
            # mirrors here so both sides of the accessor call agree on the
            # return type without either side needing to know the other's
            # verdict in advance).
            # BUG-2026-029 cross-file follow-up: a DECLARATION-ONLY global
            # (`var g_world: World`, no `= EXPR` — the real box.3d/game
            # shape, assigned later inside `ffi_init()`) never matched this
            # regex at all before (the trailing `=\s*(.+?)` was mandatory),
            # so `g_world` was invisible to this scanner entirely and a
            # cross-file `from game_ffi import g_world` in engine_world.mojo
            # fell straight through to codegen's "undeclared -> 0"
            # placeholder — with or without reflect.py's own same-file-only
            # struct-global gap (a SEPARATE mechanism entirely: this
            # `load_module_from_path` scan is what `fire dylib`'s per-module-
            # independent compile actually consults via
            # `_local_sibling_module_exports` / `_emit_imported_global_
            # accessors`, not reflect.py's `collect_exports`/
            # `_register_link_imports`, which is `fire build`'s link-mode-
            # only path). The `= EXPR` part is optional;
            # a bare `var NAME: Type` (or untyped `var NAME`, though Mojo
            # requires an annotation or initializer) still exports an entry.
            # Parsed by `_ml_parse_var_global` (plain string scanning), NOT a
            # regex: this file is compiled by the self-hosted compiler, where a
            # FUNCTION-LOCAL `import re as _re` is not an importable module —
            # `_re.compile(...)` raised "module 're' is not compiled into this
            # binary", the surrounding `except Exception` swallowed it, and
            # EVERY exports table this function built came back EMPTY, so no
            # sibling-module import resolved to a signature and every call to
            # one bound to a bare, unqualified, weak-stub symbol.
            for _line in content.split('\n'):
                if not _line or _line[0] in ' \t#':
                    continue   # indented (not top-level) or a comment
                _vparts = []
                if _line.strip().startswith('var '):
                    _vparts = _ml_parse_var_global(_line.strip())
                if len(_vparts) == 0:
                    continue
                _vname = _vparts[0]
                _vann = _vparts[1]
                _vrhs = _vparts[2]
                if _vname in exports or (_apply_c_stdlib_skip and _vname in _C_STDLIB_SKIP):
                    continue   # a same-named fn/def export always wins
                # `var NAME = callee(...)`: the callee's C return type when
                # `callee` is a plain `def` exported by this same file ('' if
                # the RHS is not a whole-call to one). See the RHS-shape arm.
                _vcallee_ct = ''
                _vcallee = _ml_plain_call_callee(_vrhs)
                if (_vcallee != '' and _vcallee in exports
                        and exports[_vcallee].get('kind') is None
                        and 'c_return_type' in exports[_vcallee]):
                    _vcallee_ct = exports[_vcallee]['c_return_type']
                _SCALAR_INT_ANNS = frozenset({
                    'Int', 'Int8', 'Int16', 'Int32', 'Int64',
                    'UInt', 'UInt8', 'UInt16', 'UInt32', 'UInt64',
                })
                if not _vrhs:
                    # Declaration-only global (BUG-2026-029): no RHS shape to
                    # read, so classify from the type annotation instead —
                    # the same handful of scalar C types the RHS-shape branch
                    # below already special-cases. A struct/custom/unresolved
                    # annotation (e.g. `World`) gets `void *`, NOT `int64_t`:
                    # BUG-2026-030's "structs are always T *" convention means
                    # the REAL accessor gen_module emits for a struct-typed
                    # global genuinely returns a pointer type — an `int64_t`
                    # extern here would declare a MISMATCHED prototype in
                    # this (separate) translation unit. Harmless at the ABI
                    # level (both are one register-width value on this
                    # platform, which is exactly why the wider "int64_t
                    # boxed pointer" convention already relies on the same
                    # coincidence elsewhere) but NOT harmless at the Mojo
                    # codegen level: `addr(x)`/pointer-directed lowering
                    # decisions key off whether the C type STRING ends in
                    # ' *' (see gimple_gen_calls.py's `addr()` lowering,
                    # BUG-2026-028) — an `int64_t`-declared accessor for a
                    # struct global made `Int64(addr(g_world))` silently fall
                    # through to the "no real address-of support" branch
                    # instead of recognizing the value as already-a-pointer.
                    _annb = _vann.split('[', 1)[0].strip()
                    if _annb in ('str', 'String', 'StringLiteral', 'StaticString'):
                        _vctype = 'char *'
                    elif _annb == 'Bool':
                        _vctype = '_Bool'
                    elif _annb in ('Float64', 'Float32'):
                        _vctype = 'double'
                    elif _annb in _SCALAR_INT_ANNS:
                        _vctype = 'int64_t'
                    else:
                        _vctype = 'void *'   # struct/custom/unresolved type: real pointer
                elif _vrhs.startswith('"') or _vrhs.startswith("'"):
                    _vctype = 'char *'
                elif _vrhs in ('True', 'False'):
                    _vctype = '_Bool'
                elif _ml_number_kind(_vrhs) == 2:
                    _vctype = 'double'
                elif _ml_number_kind(_vrhs) == 1:
                    _vctype = 'int64_t'
                elif _vann.split('[', 1)[0].strip() in _SCALAR_INT_ANNS:
                    # An explicit scalar-int annotation overrides a
                    # non-scalar-looking RHS shape (e.g. `var n: Int64 =
                    # compute()`) — still a real int64_t at the C level,
                    # not a boxed pointer.
                    _vctype = 'int64_t'
                elif _vcallee_ct != '':
                    # `var N = g()` where `g` is a `def` in this same file:
                    # the defining module types the global from `g`'s return
                    # type by module_gen's `_phase17_value_type` rule for
                    # a known callee — a pointer return (`X *`), `char *` and
                    # `double` pass through, everything else is `int64_t`.
                    # Mirror that rule from the export's own fn entry (the
                    # signature the definer reads), so the importer's extern
                    # matches the accessor the defining module emits. Before
                    # this, every call-valued RHS answered `void *` and
                    # `var N = g()` with `g() -> int` failed "conflicting
                    # types" in the importer's translation unit.
                    if _vcallee_ct.endswith(' *') or _vcallee_ct in ('char *', 'double'):
                        _vctype = _vcallee_ct
                    else:
                        _vctype = 'int64_t'
                else:
                    # struct instance / call / container / other: real
                    # pointer at the C level (BUG-2026-030's "structs are
                    # always T *"; see the declaration-only branch above for
                    # why `void *`, not `int64_t`, is the correct default
                    # here too — same reasoning, same ABI-identical fix).
                    _vctype = 'void *'
                exports[_vname] = {
                    'kind': 'global_var',
                    'c_return_type': _vctype,
                }

            # Package fallback: when the primary source is __init__.mojo,
            # also scan the same-named sibling file (common Mojo package
            # pattern: std.os/__init__.mojo re-exports from os.mojo, etc.)
            if path.endswith('__init__.mojo'):
                pkg_dir = os.path.dirname(path)
                base_name = os.path.basename(pkg_dir)
                same_name_file = os.path.join(pkg_dir, f'{base_name}.mojo')
                if os.path.isfile(same_name_file) and same_name_file != path:
                    try:
                        with open(same_name_file, 'r') as f:
                            _scan_source(f.read())
                    except Exception:
                        pass

            self._path_cache[path] = exports
            return exports

        except Exception:
            # Gracefully handle parse errors
            self._path_cache[path] = {}
            return {}

    @staticmethod
    def _mojo_type_to_c(mojo_type: str, param: bool = False) -> str:
        """Convert Mojo type annotation to C type.

        This used to maintain its own small type_map (a second, independent
        implementation of the same job gimple_codegen.py's `_mojo_type` does)
        with subtly different defaults — most importantly 'Int' → 'int' (a
        32-bit C int) here vs 'int64_t' (Mojo's real 64-bit Int) there, and
        an unknown/unresolved annotation (e.g. a cross-module struct this
        source-only text scan can't see the definition of, like
        `AnyCoroutine`) defaulting to 'int' here vs 'int64_t' there.

        That divergence is not cosmetic: this fallback path's C parameter
        types feed straight into GimpleGen.overload_suffix_for's md5-based
        free-function overload mangling (see gimple_codegen.py's _func_csym).
        A module compiled standalone by build_stdlib_dylib.py (which goes
        through the real GimpleGen/_mojo_type resolver and its int64_t
        default) and a second module that only *imports* the same function
        without a dylib to reflect off of (falling back to this loader,
        module_loader.load_module, for a leading-underscore/unexported name)
        used to compute two DIFFERENT mangled C symbols for the exact same
        function — confirmed root cause of BUG-2026-036's `_coro_destroy_fn`
        dyld crash: coroutine.mojo's own compile emitted
        `_coro_destroy_fn_0c85c9` (int64_t, gimple_codegen's default) while
        device_context.mojo's import of it (routed through this method,
        since `_coro_destroy_fn` starts with `_` and reflect.py never
        exports underscore-prefixed names) computed `int` for the same
        unresolved `AnyCoroutine` parameter and expected
        `_coro_destroy_fn_fa7153` instead — two files disagreeing about one
        function's own C symbol, which crashes `dlopen` regardless of which
        Mojo program is actually run.

        Per CLAUDE.md ("consolidate duplicates ... don't maintain parallel
        implementations"), this delegates to gimple_codegen._mojo_type — the
        codegen's own canonical Mojo-annotation → C-type resolver, already
        reused as-is by reflect.py's `_c_signature` for the dylib-reflection
        import path. Deferred (function-local) import: gimple_codegen.py
        imports `load_module`/`get_symbol_type` from this module at its own
        top level, so a top-level import here would be a circular partial-
        init failure; by the time `load_module` is actually called at
        runtime both modules are fully loaded.

        `param=True` asks for a PARAMETER's type instead of a general/return
        one. The two differ for the string wrappers only, and that difference
        is the whole point: a bare `StringSlice` parameter is `char *` in the
        definition while `_mojo_type` (the return-type rule) boxes it to
        int64_t, and `StringSlice[_]` is the fat-pointer `Span *`. The
        parameter rule is `param_annotation_ctype`, the ONE statement of it
        that `funcs_shared._param_ctype` also uses — see its docstring for
        the stdlib-dylib undefined-reference this drift used to cause."""
        from gimple_codegen import _mojo_type
        from mojo.middle.types import param_annotation_ctype
        mojo_type = mojo_type.strip()

        # A few shapes this text-only extractor can hand in that aren't a
        # bare Mojo source annotation `_mojo_type` expects — e.g. a type
        # string that already carries a trailing '*' (from a prior C
        # signature re-parse) or the runtime's own boxed-container spelling.
        # Pass everything else straight through to the canonical resolver.
        if mojo_type.endswith('*'):
            base_type = mojo_type[:-1].strip()
            c_base = _mojo_type(base_type)
            return f"{c_base} *"
        if mojo_type.startswith('MojoList'):
            return 'MojoList *'
        if mojo_type.startswith('MojoDict'):
            return 'MojoDict *'
        if mojo_type.startswith('MojoSet'):
            return 'MojoSet *'
        # Bare (unparameterized) `UnsafePointer` with no `[T]` — _mojo_type's
        # bracket handling only fires when it sees '[', so an un-bracketed
        # occurrence would otherwise silently fall to its int64_t catch-all
        # default instead of a pointer type.
        if mojo_type == 'UnsafePointer':
            return 'int64_t *'
        # Span/StringSlice: _mojo_type correctly resolves bracketed forms to
        # 'Span *' and bare ones to boxed int64_t, but PARAMETER spellings
        # differ (bare -> char *, bracketed -> Span *) per the shared rule.
        # Every generated TU carries `typedef struct Span Span;` in its
        # prelude, so returning Span * is parseable.
        if param:
            return param_annotation_ctype(mojo_type)
        if mojo_type.split('[', 1)[0].strip() in ('Span', 'StringSlice'):
            return 'Span *' if '[' in mojo_type else _mojo_type(mojo_type)
        return _mojo_type(mojo_type)

    def get_symbol_type(self, module_name: str, symbol_name: str) -> str:
        """Get the type of an imported symbol."""
        exports = self.load_module(module_name)
        return exports.get(symbol_name, 'unknown')


def read_reflection(dylib_path: str, runtime_dylib: str = None) -> dict:
    """Read a dylib's `__mojo_reflect` table (reflect.h) — the compiler's import
    path consuming the *same* C-ABI reflection interface any other language uses.
    Returns {name: {'signature': str, 'kind': int, 'addr': int}}.

    This is the structured, ABI-accurate replacement for the line-regex
    signature extraction above: when a prebuilt dylib exists, its self-describing
    table is authoritative.

    Args:
        dylib_path: Path to the module dylib to read
        runtime_dylib: Optional path to the runtime dylib (pre-loaded to resolve symbols)
    """
    # Pre-load runtime dylib if provided, so its symbols are available for the module dylib
    if runtime_dylib and os.path.exists(runtime_dylib):
        try:
            ctypes.CDLL(runtime_dylib)
        except Exception:
            pass  # If runtime dylib can't be loaded, module dylib might still work

    lib = ctypes.CDLL(dylib_path)
    tbl = _ReflectTable.in_dll(lib, '__mojo_reflect')
    if tbl.magic != 0x4D4F4A4F:   # 'MOJO'
        raise ValueError(f"{dylib_path}: not a Mojo reflection table")
    out = {}
    for i in range(tbl.n_syms):
        s = tbl.syms[i]
        name = s.name.decode() if s.name else ''
        if name:
            out[name] = {'signature': s.signature.decode() if s.signature else '',
                         'kind': s.kind, 'addr': s.addr}
    return out


# Global module loader instance
_module_loader = ModuleLoader()


def can_resolve_module_path(module_name: str) -> bool:
    """Module-level wrapper — see ModuleLoader.can_resolve_module_path's
    docstring for why callers on the compiled backend must guard with
    this instead of relying on try/except around `load_module`/
    `resolve_module_path`."""
    return _module_loader.can_resolve_module_path(module_name)


def resolve_module_path(module_name: str) -> str:
    """Module-level wrapper for ModuleLoader.resolve_module_path. Compiler
    modules call this, not `module_loader._module_loader.<method>`: the
    self-hosted binary read that sibling global as 0 and raised
    AttributeError."""
    return _module_loader.resolve_module_path(module_name)


def load_module(module_name: str) -> dict:
    """Load a module and get its exported symbols."""
    return _module_loader.load_module(module_name)


def load_module_from_path(path: str) -> dict:
    """Load a module's exported symbols from an arbitrary file path (no
    STDLIB_PATH/TEST_PATH restriction — see ModuleLoader.load_module_from_path)."""
    return _module_loader.load_module_from_path(path)


def get_symbol_type(module_name: str, symbol_name: str) -> str:
    """Get the inferred type of an imported symbol."""
    return _module_loader.get_symbol_type(module_name, symbol_name)

