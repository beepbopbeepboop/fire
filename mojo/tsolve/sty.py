"""Source-level types of the whole-closure type solver (bugs/focus/GIR_type_solver.md, 2.1).

An `STy` is a SOURCE-level type: the lattice the solver computes over. It is
neither a GIR type (`mojo/ir/types.py`) nor a C spelling; `mojo/tsolve/lower.py`
is the one place that maps one to the other.

Rules (the self-hostable-code rule): plain classes, every field annotated in `__init__`,
no closures, no lambdas, no `re`, no tuple unpacking, no `getattr`, no
generators. Every constructor interns its result, so two equal types are the
same object and `a.key == b.key` is the equality test.

`join` is the only place two types are combined. `dyn` is the top of the
lattice ("conflicting or unknowable"); `bot` is the bottom ("no information
yet") and the identity of `join`.
"""
# No `from __future__ import annotations`: it turns every annotation into a string, and the compiled
# compiler then does not see `STy` as a struct type in this module (`a: STy` became int64_t).

KINDS = ('bot', 'none', 'bool', 'int', 'float', 'num', 'str', 'list', 'tuple', 'dict',
         'set', 'struct', 'func', 'dyn')

# Container nesting limit (bugs/focus/GIR_type_solver.md, 2.1 `cap`). A container
# nested deeper than this becomes `dyn`, so the lattice has finite height and
# the solver terminates.
MAX_DEPTH = 3

# Kinds that are a nullable pointer in the C representation: `None` joined with
# one of these is that type (`None` is NULL), the rule in `join` below.
_POINTER_KINDS = ('str', 'list', 'tuple', 'dict', 'set', 'struct')
_NUMBER_KINDS = ('bool', 'int', 'float', 'num')


class STy:
    """One source-level type. Use the module constructors, never this one."""

    def __init__(self, kind: str, name: str, args: list):
        self.kind: str = kind      # one of KINDS
        self.name: str = name      # class name when kind == 'struct', else ''
        self.args: list = args     # list/set: [elem]; dict: [key, val]; tuple: slots
        self.key: str = _sty_spell(kind, name, args)

    def __repr__(self) -> str:
        return self.key


_INTERN: dict = {}


def _key_of(a: STy) -> str:
    return a.key


def _kind_of(a: STy) -> str:
    return a.kind


def _str_eq(x: str, y: str) -> bool:
    """Text equality of two strings. The operands are typed `str` PARAMETERS on purpose: the compiled
    compiler lowers `a.key == b.key` (two struct fields) and `ka == kb` (untyped locals) to a `char *`
    ADDRESS compare (`cmp x1, x0`), which is never true for two equal keys built separately, while a
    comparison of typed `str` parameters goes through `mojo_cstr_cmp`."""
    if x == y:
        return True
    return False


def same_key(a: STy, b: STy) -> bool:
    """Do two STy values spell the same type? Text compare: a scalar's key is interned but a
    list/dict/tuple key is built fresh on every join, so an address compare never reaches a
    fixpoint (`tsolve: no fixpoint`)."""
    return _str_eq(_key_of(a), _key_of(b))


def _arg_key(args: list, i: int) -> str:
    # `.key` through a PARAMETER typed STy is a direct field read. On an untyped list element, and
    # on a local annotated `a: STy = args[i]` (which stays int64_t), the compiled compiler went
    # through the dynamic getattr dispatch and raised AttributeError: key.
    return _key_of(args[i])


def _sty_spell(kind: str, name: str, args: list) -> str:
    if kind == 'struct':
        return 'struct:' + name
    if kind == 'list':
        return 'list[' + _arg_key(args, 0) + ']'
    if kind == 'set':
        return 'set[' + _arg_key(args, 0) + ']'
    if kind == 'dict':
        return 'dict[' + _arg_key(args, 0) + ', ' + _arg_key(args, 1) + ']'
    if kind == 'tuple':
        parts = []
        for i in range(len(args)):
            parts.append(_arg_key(args, i))
        return 'tuple[' + ', '.join(parts) + ']'
    return kind


def _sty_intern(kind: str, name: str, args: list) -> STy:
    t = STy(kind, name, args)
    got = _INTERN.get(t.key)
    if got is not None:
        return got
    _INTERN[t.key] = t
    return t


BOT: STy = _sty_intern('bot', '', [])
NONE: STy = _sty_intern('none', '', [])
BOOL: STy = _sty_intern('bool', '', [])
INT: STy = _sty_intern('int', '', [])
FLOAT: STy = _sty_intern('float', '', [])
STR: STy = _sty_intern('str', '', [])
FUNC: STy = _sty_intern('func', '', [])
DYN: STy = _sty_intern('dyn', '', [])
# "An int at one time and a float at another." Only an EXACT solve makes it (see `join`).
NUM: STy = _sty_intern('num', '', [])

# Whether `join` keeps an int beside a float apart (`num`) or promotes the pair to
# `float`. One cell, set only by `solve_closure(exact=True)` for the length of one solve.
_EXACT_NUMBERS: list = [False]


def list_of(elem: STy) -> STy:
    return _sty_intern('list', '', [elem])


def set_of(elem: STy) -> STy:
    return _sty_intern('set', '', [elem])


def dict_of(key: STy, val: STy) -> STy:
    return _sty_intern('dict', '', [key, val])


def tuple_of(slots: list) -> STy:
    # Re-append each slot as a typed STy. A list display of struct constants (`[sty.STR, sty.STR,
    # sty.STR]`) is built by the compiled compiler with integer-kind slots, and `list(slots)` kept
    # that row, so `_sty_spell`'s `a.key` read an int-tagged word (AttributeError: key).
    out: list = []
    for i in range(len(slots)):
        e: STy = slots[i]
        out.append(e)
    return _sty_intern('tuple', '', out)


def struct_of(name: str) -> STy:
    return _sty_intern('struct', name, [])


def _sty_rebuild(t: STy, args: list) -> STy:
    if t.kind == 'list':
        return list_of(args[0])
    if t.kind == 'set':
        return set_of(args[0])
    if t.kind == 'dict':
        return dict_of(args[0], args[1])
    return tuple_of(args)


def _sty_cap_at(t: STy, level: int) -> STy:
    # `level` is the nesting level of `t` itself: the outermost type is 1.
    if not t.args:
        return t
    if level > MAX_DEPTH:
        return DYN
    new_args = []
    for a in t.args:
        new_args.append(_sty_cap_at(a, level + 1))
    return _sty_rebuild(t, new_args)


def cap(t: STy) -> STy:
    """Limit container nesting to `MAX_DEPTH`; a deeper container becomes `dyn`."""
    return _sty_cap_at(t, 1)


def join(a: STy, b: STy) -> STy:
    """The least upper bound of two source types (bugs/focus/GIR_type_solver.md, 2.1)."""
    # 1. `bot` is the identity; equal types join to themselves.
    if a.kind == 'bot':
        return b
    if b.kind == 'bot':
        return a
    if _str_eq(_key_of(a), _key_of(b)):
        return cap(a)
    # 2. `None` joined with a nullable pointer is that pointer (None is NULL).
    if a.kind == 'none' or b.kind == 'none':
        other = b if a.kind == 'none' else a
        if other.kind in _POINTER_KINDS:
            return other
        return DYN
    if a.kind == 'dyn' or b.kind == 'dyn':
        return DYN
    ka = a.kind
    kb = b.kind
    # Numeric promotion: int joined with float is float. Python's arithmetic
    # promotes (`2 * 2.5` is a float), a variable assigned both is a float, and
    # the backend emits `double` for both shapes the S2 shadow report measured
    # (bugs/focus/GIR_type_solver.md, Status 2026-12-08): without this rule those
    # returns lowered to the boxed word from `dyn`.
    #
    # An EXACT solve answers `num` instead: its reader turns `float` into the C type of a
    # slot in every file that uses it, and a slot that also receives an int would then
    # spell that int `3.0` where CPython prints `3`.
    if (ka == 'int' and kb == 'float') or (ka == 'float' and kb == 'int'):
        return NUM if _EXACT_NUMBERS[0] else FLOAT
    if (ka == 'num' and (kb == 'int' or kb == 'float')) or (kb == 'num' and (ka == 'int' or ka == 'float')):
        return NUM
    # 3. Same container kind joins elementwise.
    if ka == 'list' and kb == 'list':
        return cap(list_of(join(a.args[0], b.args[0])))
    if ka == 'set' and kb == 'set':
        return cap(set_of(join(a.args[0], b.args[0])))
    if ka == 'dict' and kb == 'dict':
        return cap(dict_of(join(a.args[0], b.args[0]), join(a.args[1], b.args[1])))
    if ka == 'tuple' and kb == 'tuple':
        if len(a.args) == len(b.args):
            slots = []
            for i in range(len(a.args)):
                slots.append(join(a.args[i], b.args[i]))
            return cap(tuple_of(slots))
        return cap(list_of(_join_all(a.args + b.args)))
    if (ka == 'tuple' and kb == 'list') or (ka == 'list' and kb == 'tuple'):
        tup = a if ka == 'tuple' else b
        lst = b if ka == 'tuple' else a
        return cap(list_of(join(lst.args[0], _join_all(tup.args))))
    # 4. Everything else (bool with int, bool with float, str with list, a
    # struct with another struct, ...) is `dyn`.
    return DYN


def arith(a: STy, b: STy) -> STy:
    """The type of `a op b` for an arithmetic operator: a float operand makes a float.

    `join` answers the same except in an exact solve, where `join(int, float)` is the
    union of the two rather than the promoted result."""
    if _EXACT_NUMBERS[0]:
        if (a.kind == 'float' and b.kind in _NUMBER_KINDS) or (b.kind == 'float' and a.kind in _NUMBER_KINDS):
            return FLOAT
        if (a.kind == 'num' and b.kind in _NUMBER_KINDS) or (b.kind == 'num' and a.kind in _NUMBER_KINDS):
            return NUM
    return join(a, b)


def _join_all(types: list) -> STy:
    out = BOT
    for t in types:
        out = join(out, t)
    return out


# ── from_annotation ─────────────────────────────────────────────────────────

def split_top(text: str, sep: str) -> list:
    """Split `text` on `sep` where it is not nested in brackets or parentheses."""
    parts = []
    depth = 0
    cur = ''
    for ch in text:
        if ch in '[(':
            depth += 1
        elif ch in '])':
            depth -= 1
        if ch == sep and depth == 0:
            parts.append(cur.strip())
            cur = ''
        else:
            cur += ch
    parts.append(cur.strip())
    return parts


def _bare(name: str, class_names: dict[str, str]) -> STy:
    if name in ('int', 'Int', 'Int64'):
        return INT
    if name in ('float', 'Float64'):
        return FLOAT
    if name in ('bool', 'Bool'):
        return BOOL
    if name in ('str', 'String', 'StringLiteral'):
        return STR
    if name in ('list', 'List', 'tuple', 'Tuple'):
        return list_of(DYN)
    if name in ('dict', 'Dict'):
        return dict_of(DYN, DYN)
    if name in ('set', 'Set'):
        return set_of(DYN)
    if name in class_names:
        # Typed `dict[str, str]` (the signature), so this is a dict read; the untyped
        # parameter indexed a list here (IndexError on the first class annotation).
        return struct_of(class_names[name])
    return DYN


def from_annotation(text, class_names: dict[str, str]) -> STy:
    """Parse an annotation string into an `STy` (bugs/focus/GIR_type_solver.md, 2.1).

    `class_names` maps each spelling a closure class can be written as (its bare name,
    `alias.Class` through a module binding) to the class's name, and a name in it is
    `struct_of(that class)`; any other unknown name is `dyn` (the GIR type solver precision fix, 4.2b).
    The text is split with a small scanner, not a regex.
    """
    if text is None:
        return DYN
    s = text.strip()
    if s == '':
        return DYN
    bars = split_top(s, '|')
    if len(bars) > 1:
        out = BOT
        for p in bars:
            out = join(out, from_annotation(p, class_names))
        return out
    if s == 'None':
        return NONE
    lb = s.find('[')
    if lb < 0:
        return _bare(s, class_names)
    if not s.endswith(']'):
        return DYN
    head = s[:lb].strip()
    args = split_top(s[lb + 1:-1], ',')
    if head == 'Optional' and len(args) == 1:
        return join(from_annotation(args[0], class_names), NONE)
    if head in ('list', 'List') and len(args) == 1:
        return cap(list_of(from_annotation(args[0], class_names)))
    if head in ('set', 'Set') and len(args) == 1:
        return cap(set_of(from_annotation(args[0], class_names)))
    if head in ('dict', 'Dict') and len(args) == 2:
        return cap(dict_of(from_annotation(args[0], class_names),
                           from_annotation(args[1], class_names)))
    if head in ('tuple', 'Tuple') and len(args) == 2 and args[1] == '...':
        return cap(list_of(from_annotation(args[0], class_names)))
    if head in ('tuple', 'Tuple') and len(args) >= 1:
        slots = []
        for a in args:
            slots.append(from_annotation(a, class_names))
        return cap(tuple_of(slots))
    return DYN


# ── kind pins (the GIR type solver precision fix, 4.2g) ─────────────────────

_BARE_KIND = {'list': 'list', 'List': 'list', 'dict': 'dict', 'Dict': 'dict',
              'set': 'set', 'Set': 'set'}


def bare_container_kind(text) -> str:
    """The container KIND of a bare annotation (`list`, `-> dict`, `set | None`), or ''.

    A bare container annotation says what kind of value it is, not what is in it: its
    contents are whatever flows in (`kind_join`), not `dyn` (the old full pin)."""
    if text is None:
        return ''
    kept = []
    for p in split_top(text.strip(), '|'):
        if p != 'None' and p != '':
            kept.append(p)
    if len(kept) != 1:
        return ''
    return _BARE_KIND.get(kept[0], '')


def kind_join(kind: str, old: STy, val: STy) -> STy:
    """The value of a kind-pinned variable after `val` flows in (4.2g).

    `none` and `bot` add nothing. A value of the pinned kind (a tuple into a list too) joins
    its contents into the old ones; any other value, `dyn` included, makes the contents
    `dyn` while the kind stays. So the contents are exactly what flows in, and `dyn` when
    something unknown does: an unknown is never taken for an empty container."""
    if val.kind == 'none' or val.kind == 'bot':
        return old
    if kind == 'list':
        old_el = old.args[0] if old.kind == 'list' else BOT
        if val.kind == 'list':
            el = val.args[0]
        elif val.kind == 'tuple':
            el = _join_all(val.args)
        else:
            el = DYN
        return cap(list_of(join(old_el, el)))
    if kind == 'set':
        old_el = old.args[0] if old.kind == 'set' else BOT
        el = val.args[0] if val.kind == 'set' else DYN
        return cap(set_of(join(old_el, el)))
    # dict
    if old.kind == 'dict':
        old_k = old.args[0]
        old_v = old.args[1]
    else:
        old_k = BOT
        old_v = BOT
    if val.kind == 'dict':
        k = val.args[0]
        v = val.args[1]
    else:
        k = DYN
        v = DYN
    return cap(dict_of(join(old_k, k), join(old_v, v)))
