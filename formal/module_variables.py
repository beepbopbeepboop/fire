"""A Python module's variables, reached from another image.

A library publishes functions. A variable is one slot in its library, so a copy
of a library's function made in the unit that calls it (`formal/paths.py`) has
no slot for `SEEN` in

    SEEN = 0
    def ask(x):
        global SEEN
        SEEN += 1
        return SEEN if x else 0

The library therefore also has

    def _fire_get_SEEN(): return SEEN
    def _fire_set_SEEN(v):
        global SEEN
        SEEN = v
        return v

and the copy calls them, so there is one `SEEN` whoever counts. They are part of
the module's text as every reader in `formal/imports.py` gets it (`extended`),
and they follow from the file alone: which program builds the library first
changes nothing in it.

A key is another matter. `def look(k): return D[k]` does not say that `k` is a
string, so the library compares words, and a string its caller made is at an
address of its own. A module with such a function also has

    def _fire_here_key(s: str) -> str:
        if s == "a":
            return "a"
        return s

over the strings its displays hold, and a caller that knows it hands over a
string passes it through there first (`formal/key_text.py`).

A dict's block has one size, so `D[k] = v` with a new key has to be the
library's own, which left room for it (`note_room`):

    def _fire_put_D(v: int, k: str) -> int:
        D[k] = v
        return v

A getter is made for each variable that a function which could be copied names,
and a setter for each one such a function sets. Neither adds a fact to the
library's own analysis: only a name that is set already gets a setter, and what
it is given is what that name holds (`formal/true_division.py`).
"""

import copy
import re

import fire_compiler as F

from formal import model as M
from formal import told_tests

GET, SET = M.MODULE_VARIABLE_GET, M.MODULE_VARIABLE_SET
PUT = M.MODULE_VARIABLE_PUT

#: What a parameter is declared when no struct is ever handed to it.
_PLAIN = frozenset({"int", "str", "bool", "float", "bytes", "Int", "String",
                    "Bool", "Float64"})


_STATEMENTS = tuple(
    cls for name, cls in vars(F).items() if isinstance(cls, type)
    and (name.endswith("Stmt") or name in ("VarDecl", "FunctionDef",
                                           "StructDef")))


class CannotReach(Exception):
    """The body binds a variable in a way nothing here can write as a call."""


def is_accessor(name) -> bool:
    return isinstance(name, str) and name.startswith((GET, SET, PUT))


def is_added(name) -> bool:
    """Whether `extended` wrote the function called `name`."""
    return is_accessor(name) or isinstance(name, str) \
        and (name.startswith(M.MODULE_TOLD) or name == M.MODULE_KEY)


def extended(path, raw: bytes) -> bytes:
    """The text of the module at `path`, with the functions its importers need."""
    if not path.endswith(".py") or b"def " not in raw:
        return raw
    text = raw.decode("utf-8", "replace")
    try:
        stmts = F.Parser(F.py_tokenize(text)).with_filename(path).parse_module()
        made = _accessors(stmts, text)
    except Exception:
        return raw                       # whoever compiles it says why
    return raw + made.encode() if made else raw


def _accessors(stmts, text) -> str:
    from formal import paths as P                    # lazy — cycle
    held = P.Carried.bindings(stmts)
    read, written, users = {}, set(), set()
    for fn in stmts:
        if not isinstance(fn, F.FunctionDef) or fn.decorators \
                or is_added(fn.name) or not _may_be_given_a_struct(fn):
            continue
        inside = P._bound_inside(fn)
        said = globals_of(fn)
        for name in [*P._named_by(fn), *said]:
            if name in held and name not in inside \
                    and not P.is_carried(stmts, held[name], name):
                read[name] = None
                users.add(fn.name)
        written.update(n for n in said if n in read and _binds(fn, n))
    out = []
    for name in read:
        try:
            note = _annotation(stmts, name)
            if note == "dict" and name in written:
                raise CannotReach     # its strings would be the caller's own
        except CannotReach:
            continue
        out.append(f"\n\ndef {GET}{name}()"
                   f"{f' -> {note}' if note else ''}:\n    return {name}\n")
        if name in written:
            given, back = (f": {note}", f" -> {note}") if note else ("", "")
            out.append(f"\n\ndef {SET}{name}(v{given}){back}:\n"
                       f"    global {name}\n    {name} = v\n    return v\n")
        elif note and note.startswith("dict[") and _adds(stmts, name) \
                and _displays(stmts, name):
            key, held = note[len("dict["):-1].split(", ")
            held = "" if held == "object" else f": {held}"
            out.append(f"\n\ndef {PUT}{name}(v{held}, k: {key})"
                       f"{held.replace(':', ' ->')}:\n"
                       f"    {name}[k] = v\n    return v\n")
    out.append(told_tests.written(text, users))
    out.append(_own_keys(stmts))
    return "\n" + "".join(out) if any(out) else ""


#: More strings than this are not worth a comparison with each.
_MOST_KEYS = 512


def _own_keys(stmts) -> str:
    """`M.MODULE_KEY` for this module, if something in it looks up a key whose
    kind it does not state."""
    if not _has_own_keys(stmts):
        return ""
    return f"\n\ndef {M.MODULE_KEY}(s: str) -> str:\n" + "".join(
        f"    if s == {text!r}:\n        return {text!r}\n"
        for text in _held_texts(stmts)) + "    return s\n"


def _has_own_keys(stmts) -> bool:
    texts, known = _held_texts(stmts), {}
    return 0 < len(texts) <= _MOST_KEYS and any(
        unstated_keys(stmts, fn, known) for fn in M.iter_nodes(stmts)
        if isinstance(fn, F.FunctionDef)) or 0 < len(texts) <= _MOST_KEYS \
        and any(isinstance(n, F.DictExpr) and _kinds_differ(n)
                for n in M.iter_nodes(stmts))


def _kinds_differ(display) -> bool:
    return len({type(k) for k, _v in display.pairs}) > 1


def _held_texts(stmts) -> list:
    """The strings the displays of a module hold as keys or elements."""
    out = {}
    for n in M.iter_nodes(stmts):
        held = [k for k, _v in n.pairs] if isinstance(n, F.DictExpr) \
            else n.elements if isinstance(
                n, (F.SetExpr, F.ListExpr, F.TupleExpr)) else ()
        for e in held:
            if isinstance(e, F.StringLiteral) and not e.is_bytes:
                out[F.decoded_literal(e)] = None
    return list(out)


def unstated_keys(stmts, fn, known=None) -> list:
    """The parameters of `fn`, a function of `stmts`, that it does not declare
    and looks up in what the module itself made. A container it was handed may
    hold strings of its caller's.

    `known` is a dict to share between the calls about one module: what each
    function does with its parameters, which is worked out once."""
    known = {} if known is None else known
    if None not in known:
        known[None] = {f.name: f for f in stmts
                       if isinstance(f, F.FunctionDef)}

    def undeclared(f):
        return [p[0] for p in f.params if len(p) < 2 or p[1] is None]

    def reaches(name) -> bool:
        """Whether this parameter is a key, here or where it is handed on."""
        todo, seen = [(fn, name)], set()
        while todo:
            f, name = todo.pop()
            if (id(f), name) in seen:
                continue
            seen.add((id(f), name))
            if id(f) not in known:
                known[id(f)] = _keys_and_handed_on(f, known[None])
            keys, handed_on = known[id(f)]
            if name in keys:
                return True
            todo += [(to, q) for to, q in handed_on.get(name, ())
                     if q in undeclared(to)]
        return False

    return [name for name in undeclared(fn) if reaches(name)]


def _keys_and_handed_on(fn, functions):
    """The names `fn` looks up in a container it was not handed, and the
    parameters of `functions` each name is passed to."""
    handed, keys, on = {p[0] for p in fn.params}, set(), {}

    def look(key, held):
        while isinstance(held, (F.MemberExpr, F.SubscriptExpr)):
            held = held.obj
        if isinstance(held, F.IdentExpr) and held.name not in handed:
            keys.add(getattr(key, "name", None))

    for n in M.iter_nodes(fn.body):
        if isinstance(n, F.SubscriptExpr):
            look(n.index, n.obj)
        elif isinstance(n, F.BinaryOp) and n.op in ("in", "not in"):
            look(n.left, n.right)
        elif isinstance(n, F.CallExpr) and isinstance(n.func, F.IdentExpr) \
                and n.func.name in functions:
            to = functions[n.func.name]
            for name, value in [*zip([p[0] for p in to.params], n.args),
                                *n.kwargs]:
                on.setdefault(getattr(value, "name", None), []).append(
                    (to, name))
    return keys, on


def _may_be_given_a_struct(fn) -> bool:
    return any(ann is None or str(ann) not in _PLAIN
               for _name, ann in M.function_param_shape(fn).fixed)


def globals_of(nodes) -> list:
    """The names a `global` statement among `nodes` declares, in order."""
    return list(dict.fromkeys(
        n for node in M.iter_nodes(nodes)
        if isinstance(node, F.GlobalStmt) for n in node.names))


def module_variable_names(stmts) -> set:
    """The names `stmts` binds as module variables.

    A function, a class or an import is not one; a name bound at module level
    or by a function's `global` declaration is, whatever it holds."""
    from formal import paths as P                    # lazy — cycle
    return {name for name, how in P.Carried.bindings(stmts).items()
            if not isinstance(how, (F.FunctionDef, F.StructDef,
                                    F.ImportStmt, tuple))}


def _annotation(stmts, name):
    """What the module's own binding of `name` says it holds, for a kind a word
    does not show. A number needs none.

    Raises `CannotReach` for a dict with keys that are not literals or tuples
    of them, or whose strings `M.MODULE_KEY` does not know."""
    return _annotation_of(stmts, name, frozenset())


def _annotation_of(stmts, name, seen):
    """`_annotation` with the aliases already followed in `seen`, so a chain
    of `other = name` bindings ends at the first name and a cycle cannot
    recurse forever."""
    from formal import paths as P                    # lazy — cycle
    if name in seen:
        return None
    seen = seen | {name}
    value = None
    for s in stmts:
        if isinstance(s, F.AssignStmt) and P._names(s.target, name):
            value = s.value
    if isinstance(value, F.StringLiteral):
        return "str"
    kinds = {_kind(node.value, name, stmts, seen)
             for node in M.iter_nodes(stmts)
             if isinstance(node, (F.AssignStmt, F.WalrusExpr))
             and name in _bound_by(node)} - {"itself"}
    if any(k and k.startswith("dict") for k in kinds):
        return _dict(stmts, name)
    if len(kinds) > 1 and all(k and k.startswith("list") for k in kinds):
        return "list"
    return kinds.pop() if len(kinds) == 1 else None


def _assigned_name(node):
    """The simple name an assignment statement binds, or None."""
    if isinstance(node, (F.VarDecl, F.WalrusExpr)):
        return node.name
    if isinstance(node, F.AssignStmt) and isinstance(node.target,
                                                    F.IdentExpr):
        return node.target.name
    return None


def _alias_names(stmts, name) -> set:
    """The module variables bound to the same value as `name` through direct
    `other = name` assignments, transitively; `name` is always one of them."""
    names, changed = {name}, True
    while changed:
        changed = False
        for node in M.iter_nodes(stmts):
            value = getattr(node, "value", None)
            if not isinstance(node, (F.AssignStmt, F.VarDecl,
                                     F.WalrusExpr)) \
                    or not isinstance(value, F.IdentExpr):
                continue
            target = _assigned_name(node)
            if target is None:
                continue
            if target in names and value.name not in names:
                names.add(value.name)
                changed = True
            elif value.name in names and target not in names:
                names.add(target)
                changed = True
    return names


def _dict(stmts, name):
    """The annotation for the dict `name`: what the displays bound to it hold,
    what the module's own statements add, and what its functions do as far as
    they spell it. A direct alias of the dict is the same dict, so its
    displays and stores count too."""
    names = _alias_names(stmts, name)
    keys, held = [], []
    for node in M.iter_nodes(stmts):
        if isinstance(node, (F.AssignStmt, F.WalrusExpr)) \
                and names & set(_bound_by(node)) \
                and isinstance(node.value, F.DictExpr):
            keys += [k for k, _v in node.value.pairs]
            held += [v for _k, v in node.value.pairs]
    for node in M.iter_nodes([s for s in stmts if not isinstance(
            s, (F.FunctionDef, F.StructDef))]):
        if isinstance(node, F.AssignStmt) \
                and isinstance(node.target, F.SubscriptExpr) \
                and getattr(node.target.obj, "name", None) in names:
            keys.append(node.target.index)
            held.append(node.value)
    spelled = (F.StringLiteral, F.IntLiteral, F.FloatLiteral)
    for fn in _functions(stmts):
        for node in M.iter_nodes([fn]):
            if isinstance(node, F.AssignStmt) and any(
                    node.target is s for s in _store_sites(
                        stmts, names, [fn])):
                keys += [e for e in [node.target.index]
                         if isinstance(e, spelled)]
                held += [e for e in [node.value] if isinstance(e, spelled)]
    each = _each(keys) if keys else "int"
    if each is None:
        if not _has_own_keys(stmts) or not all(map(_literal_key, keys)):
            raise CannotReach
        return "dict"
    return f"dict[{each}, {_each(held) or 'object'}]"


def _literal_key(key) -> bool:
    """Whether `key` is written as a literal, or a tuple of literals."""
    if isinstance(key, F.TupleExpr):
        return all(map(_literal_key, key.elements))
    return isinstance(key, (F.IntLiteral, F.StringLiteral))


def _kind(value, name, stmts=None, seen=frozenset()):
    """The annotation for `value`, "itself" for `name + ...`, or None."""
    if isinstance(value, F.BoolLiteral) or isinstance(
            value, F.UnaryOp) and value.op == "not":
        return "bool"
    if isinstance(value, F.ListExpr):
        return f"list[{_each(value.elements)}]" if _each(
            value.elements) else "list"
    if isinstance(value, F.DictExpr):
        keys, held = (_each([p[i] for p in value.pairs]) for i in (0, 1))
        return f"dict[{keys}, {held}]" if keys and held else "dict"
    if isinstance(value, F.BinaryOp) and isinstance(value.left, F.IdentExpr) \
            and value.left.name == name:
        return "itself"
    if isinstance(value, F.IdentExpr) and stmts is not None:
        if value.name == name:
            return "itself"
        return _annotation_of(stmts, value.name, seen)
    return None


def _each(nodes):
    """"int" or "str" when every one of `nodes` is such a literal, or literals
    added."""
    def holds(e, literal):
        return isinstance(e, literal) or isinstance(e, F.BinaryOp) \
            and e.op == "+" and holds(e.left, literal) \
            and holds(e.right, literal)

    for literal, kind in ((F.StringLiteral, "str"), (F.IntLiteral, "int")):
        if nodes and all(holds(e, literal) for e in nodes):
            return kind
    if nodes and any(isinstance(e, F.FloatLiteral) for e in nodes):
        return "float"
    return None


def _bound_by(node) -> list:
    """The names the statement or expression `node` binds itself."""
    from formal import paths as P                    # lazy — cycle
    if isinstance(node, (F.VarDecl, F.WalrusExpr)):
        return [node.name]
    if isinstance(node, F.Generator):
        return []                        # a scope of its own
    out = []
    for field in ("target", "targets"):
        target = getattr(node, field, None)
        if isinstance(target, str):
            out += re.findall(r"\w+", target)
        elif target is not None:
            out += [n.name for n in P._targets(target)]
    return out


def _binds(fn, name) -> bool:
    return any(name in _bound_by(node) for node in M.iter_nodes([fn]))


def replace(fn, names, get, put, add, stmts) -> None:
    """Write each use of the module variables `names` of `stmts` in `fn` as a
    call. `get[name]`, `put[name]` and `add[name]` are what the functions that
    read it, set it and store a pair in it are called here."""
    _one_scope(fn, names)
    for name in set(names) - add.keys():
        displays = _displays(stmts, name, whole=False)
        held = set().union(*map(_texts_of, displays))
        if displays and any(k is not None and k not in held
                            for k in _stored(stmts, name, [fn])):
            raise CannotReach         # there is no room for that pair here
    _Calls(names, get, put, add).function(fn)


#: The pairs one `D[k] = v` with a computed key has room to add.
_COMPUTED_ROOM = 256


def _static_int(expr):
    """A compile-time integer from a simple expression, or None."""
    if isinstance(expr, F.IntLiteral):
        return expr.value
    if isinstance(expr, F.BoolLiteral):
        return 1 if expr.value else 0
    if isinstance(expr, F.UnaryOp) and expr.op in ("+", "-"):
        v = _static_int(expr.operand)
        if v is None:
            return None
        return v if expr.op == "+" else -v
    if isinstance(expr, F.BinaryOp):
        a = _static_int(expr.left)
        b = _static_int(expr.right)
        if a is None or b is None:
            return None
        op = expr.op
        if op == "+":
            return a + b
        if op == "-":
            return a - b
        if op == "*":
            return a * b
        if op == "//":
            if b == 0:
                return None
            return a // b
        if op == "%":
            if b == 0:
                return None
            return a % b
        if op == "**":
            try:
                return a ** b
            except (OverflowError, ValueError):
                return None
    return None


def _range_info(expr):
    """range(...) arguments as (start, stop, step) expressions, or None."""
    if not (isinstance(expr, F.CallExpr)
            and isinstance(expr.func, F.IdentExpr)
            and expr.func.name == "range"):
        return None
    rargs = list(expr.args or [])
    zero = F.IntLiteral(value=0)
    one = F.IntLiteral(value=1)
    if len(rargs) == 1:
        return zero, rargs[0], one
    if len(rargs) == 2:
        return rargs[0], rargs[1], one
    if len(rargs) == 3:
        return rargs[0], rargs[1], rargs[2]
    return None


def _for_trips(node) -> int | None:
    """The trip count of a `for` over a range, or None when not a bounded range."""
    ri = _range_info(node.iterable)
    if ri is None:
        return None
    start, stop, step = ri
    return M.loop_trip_count(_static_int(start), _static_int(stop),
                            _static_int(step))


def _walk_loop_trips(node, mult, into, sites=None, fn=None) -> None:
    """Record, for every store site under `node`, the product of the trip counts
    of the loops enclosing it (or None if any enclosing loop is unbounded).

    `sites`, when given, also collects the call sites: one `(caller, mult)` pair
    per `name(...)` under `node` — the innermost `FunctionDef` the call is
    written in (None at module level), and the trip count of the loops enclosing
    the call. `_call_needs` turns those pairs into how often each function's
    body runs; `fn` is what tells the pairs apart, and is None at module
    level."""
    if isinstance(node, list):
        for child in node:
            _walk_loop_trips(child, mult, into, sites, fn)
        return
    if not hasattr(node, "__dataclass_fields__"):
        return
    if isinstance(node, F.FunctionDef):
        # A function is its own scope: module-level loops do not carry in.
        _walk_loop_trips(node.body, 1, into, sites, node)
        return
    if isinstance(node, F.ForStmt):
        t = _for_trips(node)
        if mult is None or t is None:
            new_mult = None
        else:
            new_mult = mult * t
        _walk_loop_trips(node.body, new_mult, into, sites, fn)
        _walk_loop_trips(getattr(node, "else_body", None), new_mult, into,
                         sites, fn)
        return
    if isinstance(node, F.WhileStmt):
        _walk_loop_trips(node.body, None, into, sites, fn)
        _walk_loop_trips(getattr(node, "else_body", None), None, into, sites, fn)
        return
    if sites is not None and isinstance(node, F.CallExpr) \
            and isinstance(node.func, F.IdentExpr):
        sites.setdefault(node.func.name, []).append(
            (fn.name if fn is not None else None, mult))
    if isinstance(node, F.AssignStmt) and isinstance(node.target, F.SubscriptExpr):
        into[id(node.target)] = mult
    for fname in node.__dataclass_fields__:
        if fname in ("line", "col"):
            continue
        val = getattr(node, fname, None)
        if isinstance(val, (list, tuple)):
            for x in val:
                _walk_loop_trips(x, mult, into, sites, fn)
        elif hasattr(val, "__dataclass_fields__"):
            _walk_loop_trips(val, mult, into, sites, fn)


def _call_needs(sites, names):
    """How many times each of `names` runs its body, from its call sites.

    One function's count is the sum over the sites that name it: the trip count
    at the site times the count of the function the call is written in — a loop
    inside a called function runs once per CALL, so the counts multiply down a
    chain, and a site at module level contributes its own trip count alone. The
    answer is None when no finite number bounds the runs: a site inside an
    unbounded loop, or a cycle in the call graph — a function that calls itself,
    directly or through others, runs an unbounded number of times however
    bounded its callers are, and so does everything a cycle can reach. A
    function no call names still runs its body once, the count the store walk
    gives it anyway."""
    called_by: dict = {}
    callees: dict = {}
    for name, calls in sites.items():
        callers = {caller for caller, _mult in calls if caller is not None}
        called_by[name] = callers
        for caller in callers:
            callees.setdefault(caller, set()).add(name)
    waiting = {n: len(called_by.get(n, ())) for n in names}
    need: dict = {}
    queue = [n for n in names if not waiting[n]]
    while queue:
        n = queue.pop()
        total = 0
        for caller, mult in sites.get(n, ()):
            if caller is not None:
                mult = None if (mult is None or need[caller] is None) \
                    else need[caller] * mult
            if mult is None:
                total = None
            elif total is not None:
                total += mult
        need[n] = None if total is None else max(1, total)
        for callee in callees.get(n, ()):
            if callee in waiting:
                waiting[callee] -= 1
                if not waiting[callee]:
                    queue.append(callee)
    for n in names:                      # in, or downstream of, a call cycle
        need.setdefault(n, None)
    return need


def note_room(stmts) -> None:
    """Say how many pairs the dict of each module variable has room for.

    Its block has one size. A store of a key the source spells adds one pair at
    most, however often it runs, and one with a computed key is checked against
    what is left. Only for a variable that every binding gives a display: a
    block made elsewhere has no such room."""
    trips_map: dict = {}
    sites: dict = {}
    _walk_loop_trips(stmts, 1, trips_map, sites)
    # A function is its own scope, so the loops around a CALL do not carry into
    # the store in the callee: the walk above gives a store inside a function
    # only the trip count of the loops inside that function, and a helper called
    # from a bounded loop looks like it ran once — the room stops at 256 pairs
    # and the program overflows at run time. The call sites heard through
    # `sites` say how often each function's body runs, so every function with a
    # finite count is walked again with it: a store reached through a bounded
    # call gets the callers' loops too, multiplied down a chain. A call through
    # anything but a bare name (a method, an alias) is not a site here, and the
    # run-time store check is the net for it, as it is for every unbounded
    # loop. Parents before children, so an enclosing function's walk runs
    # before a nested function's own.
    funcs = [n for n in M.iter_nodes(stmts) if isinstance(n, F.FunctionDef)]
    needs = _call_needs(sites, {fn.name for fn in funcs})
    for fn in funcs:
        t = needs.get(fn.name)
        if isinstance(t, int):
            _walk_loop_trips(fn.body, t, trips_map)
    names = {s.obj.name for n in M.iter_nodes(stmts)
             if isinstance(n, F.AssignStmt) for s in [n.target]
             if isinstance(s, F.SubscriptExpr)
             and isinstance(s.obj, F.IdentExpr)}
    for name in names:
        displays = _displays(stmts, name)
        if not displays:
            continue
        stores = list(_store_sites(stmts, _alias_names(stmts, name)))
        keys = {_text(s.index) for s in stores}
        computed = 0
        for s in stores:
            if _text(s.index) is None:
                t = trips_map.get(id(s), 1)
                if t is None:
                    computed += _COMPUTED_ROOM
                else:
                    computed += max(t, _COMPUTED_ROOM)
        room = max(len(d.pairs) for d in displays) + len(keys - {None}) \
            + computed
        for node in [*displays, *(s.obj for s in stores)]:
            M.note_dict_room(node, room)
    for fn in _functions(stmts):
        _note_local_room(fn)


def _note_local_room(fn) -> None:
    """The same for a function's own dicts that a loop stores computed keys in,
    and its lists that a loop appends to, which share the room of one: their
    blocks are in its frame. Without a loop each store runs once, and the
    emitters count those."""
    loops = {id(n) for s in M.iter_nodes(fn.body)
             if isinstance(s, (F.ForStmt, F.WhileStmt))
             for n in M.iter_nodes(s.body)}
    shared = globals_of([fn])
    for kind, sites in ((F.DictExpr, _stores_in(fn)),
                        (F.ListExpr, _appends_in(fn))):
        found = []
        for name, holders in sites.items():
            displays = None if name in shared or not any(
                id(n) in loops for n, _h in holders) \
                else _bound_displays(fn.body, name, kind=kind)
            if displays:
                found.append((displays, holders))
        many = sum(len(displays) for displays, _holders in found)
        for displays, holders in found:
            room = max(M.display_length(d) for d in displays) + max(
                len(holders), _COMPUTED_ROOM // many)
            for node in [*displays, *(h for _n, h in holders)]:
                M.note_dict_room(node, room)


def _stores_in(fn) -> dict:
    """{name: [(the store `name[k] = v`, its `name`)]}, the computed keys
    alone deciding whether there is a loop to make room for."""
    out = {}
    for n in M.iter_nodes(fn.body):
        if isinstance(n, F.AssignStmt) and isinstance(n.target, F.SubscriptExpr) \
                and isinstance(n.target.obj, F.IdentExpr):
            out.setdefault(n.target.obj.name, []).append((n, n.target.obj))
    return {name: sites for name, sites in out.items() if any(
        _text(n.target.index) is None for n, _h in sites)}


def _appends_in(fn) -> dict:
    out = {}
    for n in M.iter_nodes(fn.body):
        if isinstance(n, F.CallExpr) and isinstance(n.func, F.MemberExpr) \
                and n.func.member == "append" \
                and isinstance(n.func.obj, F.IdentExpr):
            out.setdefault(n.func.obj.name, []).append((n, n.func.obj))
    return out


def _module_level(stmts) -> list:
    return [s for s in stmts if not isinstance(s, (F.FunctionDef, F.StructDef))]


def _functions(stmts) -> list:
    return [f for s in stmts for f in (
        [s] if isinstance(s, F.FunctionDef) else M.struct_methods(s)
        if isinstance(s, F.StructDef) else ())]


def _displays(stmts, name, whole=True, kind=F.DictExpr) -> list:
    """The dict (or list) displays the module variable `name` is bound to, and with
    `whole` none if it is bound to anything else.

    A direct module-variable alias (`ys = xs`) resolves to the display of the
    name it aliases: both names hold the one container, so an append or store
    through either reaches that display."""
    found = _displays_in(stmts, name, whole, kind, frozenset())
    return [] if found is None else found


def _displays_in(stmts, name, whole, kind, seen):
    """`_displays` with `seen` the names already followed, so an alias chain
    ends at the first name and a cycle cannot recurse forever."""
    from formal import paths as P                    # lazy — cycle
    if name in seen:
        return None if whole else []
    seen = seen | {name}
    out = []
    for part in [_module_level(stmts), *(
            [f] for f in _functions(stmts) if name in globals_of([f])
            and not is_accessor(f.name))]:
        fn = part[0] if len(part) == 1 and isinstance(
            part[0], F.FunctionDef) else None

        def resolve(target, fn=fn, seen=seen):
            if fn is None:
                return _displays_in(stmts, target, whole, kind, seen)
            if target in P._bound_inside(fn) \
                    and target not in globals_of([fn]):
                return _local_displays(stmts, part, fn, target, whole, kind,
                                       frozenset(), seen)
            return _displays_in(stmts, target, whole, kind, seen)

        found = _bound_displays(part, name, whole, kind, resolve)
        if found is None:
            return None
        for display in found:
            if all(display is not old for old in out):
                out.append(display)
    return out


def _local_displays(stmts, part, fn, name, whole, kind, seen, module_seen):
    """The displays of a function-local alias target `name` inside `part`."""
    from formal import paths as P                    # lazy — cycle
    if name in seen:
        return None if whole else []
    seen = seen | {name}

    def resolve(target, seen=seen):
        if target in P._bound_inside(fn) \
                and target not in globals_of([fn]):
            return _local_displays(stmts, part, fn, target, whole, kind, seen,
                                   module_seen)
        return _displays_in(stmts, target, whole, kind, module_seen)

    return _bound_displays(part, name, whole, kind, resolve)


def _bound_displays(part, name, whole=True, kind=F.DictExpr, resolve=None):
    """The dict displays the statements `part` bind `name` to, or None if
    `whole` and they bind it to anything else. With `resolve`, a direct
    `name = other` binding follows `other` to the displays it resolves to."""
    out = []
    for node in M.iter_nodes(part):
        if name not in _bound_by(node) and name != getattr(
                node, "alias", None):
            continue
        value = getattr(node, "value", None)
        if isinstance(node, (F.AssignStmt, F.VarDecl)) \
                and isinstance(value, kind) \
                and not isinstance(getattr(node, "target", None), (
                    F.TupleExpr, F.ListExpr)) \
                and _spells_its_length(value):
            out.append(value)
        elif resolve is not None and isinstance(
                node, (F.AssignStmt, F.VarDecl)) \
                and isinstance(value, F.IdentExpr) \
                and not isinstance(getattr(node, "target", None), (
                    F.TupleExpr, F.ListExpr)):
            found = resolve(value.name)
            if found is None:
                if whole:
                    return None
                continue
            if whole and not found:
                return None
            for display in found:
                if all(display is not old for old in out):
                    out.append(display)
        elif whole:
            return None
    return out


def _spells_its_length(display) -> bool:
    """Whether no part of it is a `*` or `**` of something."""
    if isinstance(display, F.DictExpr):
        return all(v is not None and not isinstance(k, F.UnaryOp)
                   for k, v in display.pairs)
    return not any(isinstance(e, F.UnaryOp) and e.op in ("*", "**")
                   for e in display.elements)


def _store_sites(stmts, name, functions=None):
    """The `D[k]` that is assigned to where `D` is the module variable `name`."""
    from formal import paths as P                    # lazy — cycle
    names = {name} if isinstance(name, str) else set(name)
    for part in [*([_module_level(stmts)] if functions is None else ()), *(
            [f] for f in (_functions(stmts) if functions is None
                          else functions)
            if any(n in globals_of([f]) or n not in P._bound_inside(f)
                   for n in names))]:
        for node in M.iter_nodes(part):
            if isinstance(node, F.AssignStmt) \
                    and isinstance(node.target, F.SubscriptExpr) \
                    and getattr(node.target.obj, "name", None) in names:
                yield node.target


def _text(key):
    """What a key the source spells is, or None."""
    return F.decoded_literal(key) if isinstance(key, F.StringLiteral) \
        and not key.is_bytes else key.value \
        if isinstance(key, F.IntLiteral) else None


def _texts_of(display) -> set:
    return {_text(k) for k, _v in display.pairs}


def _stored(stmts, name, functions=None) -> list:
    return [_text(s.index) for s in _store_sites(stmts, name, functions)]


def _adds(stmts, name) -> bool:
    """Whether a function may add a pair to the dict `name`."""
    return any(k is None or any(k not in _texts_of(d) for d in _displays(
        stmts, name, whole=False)) for k in _stored(
            stmts, name, _functions(stmts)))


def _one_scope(fn, names) -> None:
    """Refuse a body where a nested function has a local of the same name, or
    a statement binds a variable to what no call can hand over."""
    from formal import operators as OPS              # lazy — cycle
    from formal import paths as P
    for node in M.iter_nodes([fn]):
        if isinstance(node, F.LambdaExpr):
            mine = {str(p[0] if isinstance(p, (tuple, list)) else p)
                    for p in node.params}
        elif isinstance(node, F.FunctionDef):
            own = list(OPS._own_nodes(node.body))
            said = {n for g in own if isinstance(g, F.GlobalStmt)
                    for n in g.names}
            mine = {n for o in own for n in _bound_by(o)} - said \
                | {n for n in M.function_param_shape(node).names if n}
        elif isinstance(node, F.Generator):
            mine = set(node.target.replace("(", " ").replace(")", " ")
                       .replace(",", " ").split()) \
                if isinstance(node.target, str) else set()
        else:
            continue
        if mine & set(names):
            raise CannotReach
    for node in M.iter_nodes([fn]):
        held = node.name if isinstance(node, F.ExceptHandler) else \
            node.alias if isinstance(node, F.WithItem) else \
            node.targets if isinstance(node, F.DelStmt) else None
        if isinstance(held, str) and held in names or any(
                n.name in names for n in P._targets(held)):
            raise CannotReach


def _calls(node) -> bool:
    return any(isinstance(n, F.CallExpr) for n in M.iter_nodes([node]))


class _Calls:
    def __init__(self, names, get, put, add):
        self.names, self.get, self.put = set(names), get, put
        self.add = add
        self.count = 0

    def fresh(self, name) -> F.IdentExpr:
        self.count += 1
        return F.IdentExpr(f"_fire_var_{name}_{self.count}")

    def reading(self, name):
        if name not in self.get:
            raise CannotReach
        return F.CallExpr(F.IdentExpr(self.get[name]), [])

    def setting(self, name, value):
        if name not in self.put:
            raise CannotReach
        return F.CallExpr(F.IdentExpr(self.put[name]), [value])

    def function(self, fn):
        fn.body = self.block(fn.body)
        fn.param_defaults = self.expr(fn.param_defaults)

    def expr(self, node):
        if isinstance(node, list):
            if any(isinstance(n, _STATEMENTS) for n in node):
                return self.block(node)
            return [self.expr(n) for n in node]
        if isinstance(node, tuple):
            return tuple(self.expr(n) for n in node)
        if isinstance(node, dict):
            return {k: self.expr(v) for k, v in node.items()}
        if not hasattr(node, "__dataclass_fields__"):
            return node
        if isinstance(node, F.IdentExpr):
            return self.reading(node.name) if node.name in self.names else node
        if isinstance(node, F.FunctionDef):
            self.function(node)
            return node
        for name in M._node_subtree_fields(node):
            value = getattr(node, name)
            if isinstance(value, (list, tuple, dict)) or hasattr(
                    value, "__dataclass_fields__"):
                setattr(node, name, self.expr(value))
        if isinstance(node, F.WalrusExpr) and node.name in self.names:
            return self.setting(node.name, node.value)
        return node

    def block(self, body) -> list:
        out = []
        for s in body:
            out += self.statement(s)
        return out or [F.PassStmt()]

    def statement(self, s) -> list:
        if isinstance(s, F.GlobalStmt):
            s.names = [n for n in s.names if n not in self.names]
            return [s] if s.names else []
        if isinstance(s, F.AssignStmt):
            value, first = self.expr(s.value), []
            if isinstance(s.target, F.IdentExpr) \
                    and s.target.name in self.names:
                return [F.ExprStmt(self.setting(s.target.name, value))]
            if isinstance(s.target, F.SubscriptExpr) and getattr(
                    s.target.obj, "name", None) in self.add:
                # The library stores it: the value first, as Python has it.
                return [F.ExprStmt(F.CallExpr(
                    F.IdentExpr(self.add[s.target.obj.name]),
                    [value, self.expr(s.target.index)]))]
            if _calls(value) and not isinstance(s.target, F.IdentExpr) and any(
                    isinstance(n, F.IdentExpr) and n.name in self.names
                    for n in M.iter_nodes([s.target])):
                # `XS[SEEN] = bump()` reads SEEN last.
                held = self.fresh("value")
                first, value = [F.AssignStmt(held, value)], \
                    copy.deepcopy(held)
            s.target, after = self.target(s.target)
            s.value = value
            return [*first, s, *after]
        if isinstance(s, F.MultiAssignStmt):
            held = self.fresh("all")
            out = [F.AssignStmt(held, self.expr(s.value))]
            for target in s.targets:
                target, after = self.target(target)
                out += [F.AssignStmt(target, copy.deepcopy(held)), *after]
            return out
        if isinstance(s, F.AugAssignStmt):
            if isinstance(s.target, F.IdentExpr) \
                    and s.target.name in self.names:
                name = s.target.name
                return [F.ExprStmt(self.setting(name, F.BinaryOp(
                    s.op[:-1] if s.op.endswith("=") else s.op,
                    self.reading(name), self.expr(s.value))))]
            s.target = self.expr(s.target)
            s.value = self.expr(s.value)
            return [s]
        if isinstance(s, F.ForStmt):
            s.iterable = self.expr(s.iterable)
            s.target, after = self.target(s.target)
            s.body = after + self.block(s.body)
            if s.else_body:
                s.else_body = self.block(s.else_body)
            return [s]
        return [self.expr(s)]

    def target(self, target) -> tuple:
        """`target` with a local for each variable it names, and the statements
        that hand the locals over."""
        after = []

        def walk(t):
            if isinstance(t, str):
                return walk(F.IdentExpr(t)).name if t in self.names else t
            if isinstance(t, F.IdentExpr) and t.name in self.names:
                held = self.fresh(t.name)
                after.append(F.ExprStmt(self.setting(
                    t.name, copy.deepcopy(held))))
                return held
            if isinstance(t, (F.TupleExpr, F.ListExpr)):
                t.elements = [walk(e) for e in t.elements]
                return t
            if isinstance(t, (list, tuple)):
                return type(t)(walk(e) for e in t)
            if isinstance(t, F.UnaryOp):
                t.operand = walk(t.operand)
                return t
            return self.expr(t)
        return walk(target), after
