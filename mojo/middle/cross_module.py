"""Cross-module call-site evidence and method return classes (stage 5c, H2).

A per-file (`do_imports=False`) compile sees only its own module's call sites,
so an unannotated parameter that is only ever passed a string by an IMPORTER
is "no evidence" (rule 3) in the defining unit: the field it is stored into
keeps the bare `int64_t` word, and a `None` stored there prints `0` instead of
`None`. The importer cannot fix the definer's already-built object either.

This module is the missing channel: a SEPARATE, serializable registry of

  * call-site argument kinds, keyed `<module>.<Class>.<method>` (or
    `<module>.<func>`), parameter keyed `#<position>` or `<name>` for a
    keyword, in `mojo.middle.coro`'s kind alphabet (`'i'` int, `'d'` float,
    `'b'` bool, `'p'` str/bytes, `'w'` unknown pointer word);
  * per-module method RETURN CLASSES ('refs' / 'mixed'), which the importer's
    text scan cannot derive;
  * the NUMBER SLOTS of each Python file: the parameters, fields, returns, locals
    and module variables whose every value in the program is a float ('float'), or an
    int at one time and a float at another ('num'), and the returns of an imported file
    that are always a list, a tuple, a dict or a set.

All are produced by a pre-pass over the whole build's SOURCES (`publish_sources`):
the first is consumed where the defining module classifies its parameters
(`emit_infra.collect_param_value_obs`), the second by the imported-method
extern path. A module with no published row compiles exactly as it does alone.

The number slots are the one row that decides a C TYPE, so they are proved
(`mojo.tsolve.exact`) and both sides take them from the same place: `type_module`
writes each one into the module's statements as the annotation a programmer would
have written, in the unit that defines the file and in every unit that parses it for
an import. The definer and its importers then agree by construction, in whatever order
and process they are compiled. Without it `Box(1.5)` reached `def __init__(self, w)`
as the integer `1`.

A module's COMPILE never writes here. It once published its C signatures for
whichever module the same process compiled next, so a module's C depended on
which siblings its pool worker had already done, and a C type spelled in the
definer's names reached units that do not know them: `std/python/_cpython`
after `std/ffi` got `extern _DLHandle * ..._borrow` with no `_DLHandle` typedef
and was skipped from about one stdlib dylib build in five.

Snapshot/install exist because `build_stdlib_dylib.build` compiles modules in
WORKER PROCESSES: the parent's pre-pass publishes, a JSON-able snapshot is
handed to each job, and the job installs exactly that before compiling.
"""

from __future__ import annotations
from mojo.middle.spread_shared import expand_static_star_call_args

# `<module>.<Class>.<method>` / `<module>.<func>` -> param key -> sorted kinds
CALL_KINDS: dict = {}
# module -> { "<Class>.<method>" / "<func>": 'refs' | 'mixed' }
RET_CLASSES: dict = {}
# realpath of a file -> {'name': <label>, 'fns': {'f' | 'Cls.m': {'params': {name: kind},
# 'ret': kind, 'locals': [names]}}, 'fields': {'Cls': {name: kind}}, 'globals': [names]};
# a kind is 'float' (only floats, a C double) or 'num' (ints and floats, the tagged word),
# or for a return also 'list' | 'tuple' | 'dict' | 'set'. 'locals' and 'globals' are 'num'.
NUMBER_SLOTS: dict = {}


def reset() -> None:
    CALL_KINDS.clear()
    RET_CLASSES.clear()
    NUMBER_SLOTS.clear()


def snapshot() -> dict:
    """A JSON-able copy for a worker process (no sets, no live objects)."""
    return {
        'kinds': {k: {p: list(v) for p, v in d.items()} for k, d in CALL_KINDS.items()},
        'ret_classes': {m: dict(d) for m, d in RET_CLASSES.items()},
        'number_slots': _copy_slots(NUMBER_SLOTS),
    }


def _copy_slots(slots: dict) -> dict:
    """A deep copy of a `NUMBER_SLOTS` table."""
    out: dict = {}
    for path in slots:
        row = slots[path]
        fns: dict = {}
        for f in row['fns']:
            fns[f] = {'params': dict(row['fns'][f]['params']), 'ret': row['fns'][f]['ret'],
                      'locals': list(row['fns'][f]['locals'])}
        fields: dict = {}
        for c in row['fields']:
            fields[c] = dict(row['fields'][c])
        out[path] = {'name': row['name'], 'fns': fns, 'fields': fields,
                     'globals': list(row['globals'])}
    return out


def seed(snap) -> None:
    """Merge a `snapshot()` produced in another process. Idempotent."""
    if not isinstance(snap, dict):
        return
    for k, d in (snap.get('kinds') or {}).items():
        slot = CALL_KINDS.setdefault(k, {})
        for p, ks in (d or {}).items():
            slot.setdefault(p, [])
            for kind in (ks or []):
                if kind not in slot[p]:
                    slot[p].append(kind)
    for m, d in (snap.get('ret_classes') or {}).items():
        RET_CLASSES.setdefault(m, {}).update(d or {})
    NUMBER_SLOTS.update(_copy_slots(snap.get('number_slots') or {}))


def install(snap) -> None:
    """Make the registry exactly `snap` (None: empty), dropping whatever the
    process held. What a per-module job calls before it compiles."""
    reset()
    seed(snap)


def evidence_text(snap, module: str) -> str:
    """The part of `snap` that `module`'s own compile can read, as canonical
    text for its cache key: the call kinds published FOR its callees, and every
    return class and number slot (which of them it imports is the compile's question).
    '' when there is none."""
    if not isinstance(snap, dict):
        return ''
    lines: list = []
    kinds = snap.get('kinds') or {}
    for key in sorted(kinds):
        if key.startswith(module + '.'):
            row = kinds[key]
            for pkey in sorted(row):
                lines.append('kind ' + key + ' ' + pkey + ' ' + ','.join(sorted(row[pkey])))
    classes = snap.get('ret_classes') or {}
    for mod in sorted(classes):
        row = classes[mod]
        for callee in sorted(row):
            lines.append('ret ' + mod + ' ' + callee + ' ' + _name(row[callee]))
    slots = snap.get('number_slots') or {}
    typed: list = []
    for path in slots:
        # Labelled by module name, never by path: a checkout's location is not evidence.
        row = slots[path]
        for f in row['fns']:
            for p in row['fns'][f]['params']:
                typed.append('slot ' + row['name'] + ' ' + f + ' ' + p + ' ' + row['fns'][f]['params'][p])
            if row['fns'][f]['ret']:
                typed.append('slot ' + row['name'] + ' ' + f + ' -> ' + row['fns'][f]['ret'])
            for v in row['fns'][f]['locals']:
                typed.append('slot ' + row['name'] + ' ' + f + ' local ' + _name(v))
        for c in row['fields']:
            for f in row['fields'][c]:
                typed.append('slot ' + row['name'] + ' ' + c + ' .' + f + ' ' + row['fields'][c][f])
        for v in row['globals']:
            typed.append('slot ' + row['name'] + ' global ' + _name(v))
    lines.extend(sorted(typed))
    return '\n'.join(lines)


def publish_call_kinds(entries) -> None:
    for key, pkey, kind in entries or ():
        slot = CALL_KINDS.setdefault(key, {})
        ks = slot.setdefault(pkey, [])
        if kind not in ks:
            ks.append(kind)


def call_kinds(key):
    """The published param-key -> kind-list map for one callee (a fresh dict)."""
    d = CALL_KINDS.get(key) or {}
    return {p: list(v) for p, v in d.items()}


def publish_ret_classes(module: str, classes: dict) -> None:
    if module:
        RET_CLASSES.setdefault(module, {}).update(classes or {})


def ret_class(module: str, callee: str) -> str:
    """'refs' / 'mixed' / '' for `<Class>.<method>` of `module`."""
    return _name((RET_CLASSES.get(module) or {}).get(callee))


# ── the evidence pre-pass ────────────────────────────────────────────────────

def _name(x) -> str:
    return x if isinstance(x, str) else ('' if x is None else str(x))


def _module_name_for(path: str) -> str:
    import os
    base = os.path.splitext(os.path.basename(path))[0]
    return base


def _imports(stmts):
    """(from_imports: local -> (home module, original), module_aliases)."""
    from_imports: dict = {}
    aliases: dict = {}
    for s in stmts:
        cls = type(s).__name__
        if cls == 'FromImportStmt' and not getattr(s, 'wildcard', False):
            home = _name(getattr(s, 'module', ''))
            for pair in (getattr(s, 'names', None) or []):
                try:
                    nm, al = pair[0], pair[1]
                except Exception:
                    continue
                nm = _name(nm)
                local = _name(al) if al else nm
                if nm and home:
                    from_imports[local] = (home, nm)
        elif cls == 'ImportStmt':
            home = _name(getattr(s, 'module', ''))
            al = _name(getattr(s, 'alias', '')) or home.split('.')[-1]
            if home:
                aliases[al] = home
            for pair in (getattr(s, 'extra', None) or []):
                try:
                    m2, a2 = _name(pair[0]), pair[1]
                except Exception:
                    continue
                if m2:
                    aliases[_name(a2) if a2 else m2.split('.')[-1]] = m2
    return from_imports, aliases


def _class_bindings(stmts) -> dict:
    """A conservative `local name -> class name` map for method calls.

    Only the shapes that name a class unambiguously: `x = Cls(...)` with a bare
    class name, and a parameter annotated `x: Cls`. A name bound to more than
    one class, or anywhere associated with another shape, is left out — the
    published row is evidence for a DEFINING unit, so a guess here would be a
    wrong type over there. False rows for a non-class name are harmless (the
    consumer only reads keys of its own classes).
    """
    import mojo.middle.exprtypes as _ex
    import mojo.middle.types as N

    out: dict = {}
    ambiguous: set = set()

    def _add(name, cls):
        if not name or not cls:
            return
        cur = out.get(name)
        if cur is not None and cur != cls:
            ambiguous.add(name)
        else:
            out[name] = cls

    for n in _ex._walk_ast(stmts):
        if isinstance(n, N.AssignStmt) and isinstance(n.target, N.IdentExpr):
            v = n.value
            if isinstance(v, N.CallExpr) and isinstance(v.func, N.IdentExpr):
                _add(_name(n.target.name), _name(v.func.name))
            elif isinstance(v, N.IdentExpr):
                _add(_name(n.target.name), _name(v.name))
        elif isinstance(n, N.FunctionDef):
            for p in (getattr(n, 'params', None) or []):
                try:
                    pn, pa = p[0], p[1]
                except Exception:
                    continue
                if isinstance(pa, str) and pa and pa[:1].isupper():
                    _add(_name(pn), pa)
    for nm in ambiguous:
        out.pop(nm, None)
    return out


def _kinds_of(arg, env) -> str:
    """One argument's kind in coro's alphabet, or '' when it cannot be typed."""
    import mojo.middle.coro as _coro
    try:
        k = _coro._argkind(arg, env)
    except Exception:
        return ''
    # A container answer is a tuple; container call-site kinds are the
    # container table's business, not a plain parameter kind.
    return k if isinstance(k, str) else ''


def scan_module_calls(src: str, module_name: str, publish: bool = True) -> list:
    """Publish this module's calls to OTHER modules' callees, by param kind.

    Returns the entries as `[(key, param_key, kind)]`. Every failure path is
    silent: this is an evidence pre-pass, and a module it cannot parse simply
    contributes none (its own compile reports the real error).
    """
    entries: list = []
    try:
        from fire_compiler import Parser, py_tokenize
        import mojo.middle.coro as _coro
        import mojo.middle.types as N
        stmts = Parser(py_tokenize(src)).parse_module()
    except Exception:
        return entries
    try:
        from_imports, aliases = _imports(stmts)
        bindings = _class_bindings(stmts)

        def _method_key(obj_name):
            """(home module, class name) for a receiver name, or None."""
            if obj_name in bindings:
                cls = bindings[obj_name]
                if cls in from_imports:
                    home, orig = from_imports[cls]
                    return home, orig
                return None  # class defined in THIS module: local evidence
            if obj_name in from_imports:
                home, orig = from_imports[obj_name]
                return home, orig
            return None

        def _visit_call(call, env):
            fn = call.func
            key = None
            if isinstance(fn, N.IdentExpr):
                nm = _name(fn.name)
                if nm in from_imports:
                    home, orig = from_imports[nm]
                    key = home + '.' + orig
            elif isinstance(fn, N.MemberExpr):
                obj = fn.obj
                if isinstance(obj, N.IdentExpr):
                    on = _name(obj.name)
                    if on in aliases:
                        key = aliases[on] + '.' + _name(fn.member)
                    else:
                        mc = _method_key(on)
                        if mc is not None:
                            key = mc[0] + '.' + mc[1] + '.' + _name(fn.member)
            if key is None:
                return
            for i, a in enumerate(expand_static_star_call_args(call.args or [])):
                if isinstance(a, N.UnaryOp) and a.op in ('*', '**'):
                    continue
                k = _kinds_of(a, env)
                if k:
                    entries.append((key, '#%d' % i, k))
            for pname, a in (getattr(call, 'kwargs', None) or []):
                k = _kinds_of(a, env)
                if k:
                    entries.append((key, _name(pname), k))

        for s in stmts:
            if isinstance(s, N.FunctionDef):
                env = None
                try:
                    env = _coro._static_env(s, None)
                except Exception:
                    env = None
                for n in _coro._walk(s, True):
                    if isinstance(n, N.CallExpr):
                        _visit_call(n, env)
            elif isinstance(s, N.StructDef):
                for m in (s.methods or []):
                    try:
                        env = _coro._static_env(m, s)
                    except Exception:
                        env = None
                    for n in _coro._walk(m, True):
                        if isinstance(n, N.CallExpr):
                            _visit_call(n, env)
            else:
                # module-level statements (rare): type literals only.
                for n in _coro._walk(s):
                    if isinstance(n, N.CallExpr):
                        _visit_call(n, None)
    except Exception:
        return entries
    if publish:
        publish_call_kinds(entries)
    return entries


# ── provisional signatures: the parent-side half of a parallel build ────────

def _store_class(node, stmts, params, key) -> str:
    """The value class of one `self.<f> = <value>` store: 'none' | 'refs' |
    'scalar' | 'unknown'. `params` is the method's parameter list (self
    included); `key` the callee's qualified registry key (for an
    importer-published argument kind)."""
    import mojo.middle.types as N
    if node is None:
        return 'unknown'
    if isinstance(node, N.NoneLiteral) or (
            isinstance(node, N.IdentExpr) and _name(node.name) == 'None'):
        return 'none'
    if isinstance(node, (N.IntLiteral, N.FloatLiteral, N.BoolLiteral)):
        return 'scalar'
    if isinstance(node, N.StringLiteral):
        return 'refs'          # str or bytes: a pointer either way
    if isinstance(node, (N.ListExpr, N.DictExpr, N.SetExpr, N.TupleExpr)):
        return 'refs'
    if isinstance(node, N.IdentExpr):
        # A parameter stored into a field: the call sites' kinds are the
        # evidence (the pre-pass published them for THIS module's callees).
        nm = _name(node.name)
        pos = -1
        seen_self = False
        for p in (params or []):
            try:
                pn = _name(p[0])
            except Exception:
                continue
            if pn in ('self', 'cls') and not seen_self:
                seen_self = True
                continue
            if pn.startswith('*'):
                continue
            pos += 1
            if pn == nm:
                break
            if pos >= 64:
                break
        if pos < 0:
            return 'unknown'
        kinds = call_kinds(key).get('#%d' % pos) or call_kinds(key).get(nm) or []
        if not kinds:
            return 'unknown'
        if any(k in ('p', 'w') for k in kinds):
            return 'refs'
        if any(k in ('i', 'b', 'd') for k in kinds):
            return 'scalar'
    return 'unknown'


def _field_classes(stmts, module_name: str) -> dict:
    """{(struct, field): 'refs'|'mixed'|'unknown'} from the module's stores.

    'refs' means the field holds `None` AND references and no scalar (stage
    5c rule 1: its bare 0 IS None). 'mixed' is a scalar beside a reference
    (the box). A field with no informative store is 'unknown' and is not
    published."""
    import mojo.middle.types as N
    import mojo.middle.exprtypes as _ex
    bits: dict = {}   # key -> int (1 none, 2 refs, 4 scalar)
    for s in stmts or []:
        if not isinstance(s, N.StructDef):
            continue
        sname = _name(s.name)
        for m in (s.methods or []):
            if not isinstance(m, N.FunctionDef):
                continue
            key = module_name + '.' + sname + '.' + _name(m.name)
            for n in _ex._walk_ast(m.body or []):
                if not (isinstance(n, N.AssignStmt)
                        and isinstance(n.target, N.MemberExpr)
                        and isinstance(n.target.obj, N.IdentExpr)
                        and _name(n.target.obj.name) == 'self'):
                    continue
                fname = _name(n.target.member)
                cls = _store_class(n.value, stmts, m.params, key)
                b = 0
                if cls == 'none':
                    b = 1
                elif cls == 'refs':
                    b = 2
                elif cls == 'scalar':
                    b = 4
                if b:
                    k = sname + '\x1f' + fname
                    bits[k] = bits.get(k, 0) | b
    out: dict = {}
    for k in bits:
        b = bits[k]
        sname, fname = k.split('\x1f', 1)
        if (b & 2) and (b & 4):
            out[(sname, fname)] = 'mixed'
        elif (b & 1) and (b & 2):
            out[(sname, fname)] = 'refs'
        elif (b & 2) and not (b & 1):
            # References only, no `None` store: the bare 0 is not a None
            # spelling here (nothing says the slot can hold None), so it is
            # not the rule-1 shape this pass publishes.
            out[(sname, fname)] = 'unknown'
        else:
            out[(sname, fname)] = 'unknown'
    return out


def _return_class(stmts, module_name: str, classes: dict, owner, fn) -> str:
    """'refs' / 'mixed' / '' for one function/method's return slot."""
    import mojo.middle.types as N
    import mojo.middle.exprtypes as _ex
    out = ''
    for n in _ex._walk_ast(getattr(fn, 'body', None) or []):
        if not isinstance(n, N.ReturnStmt):
            continue
        v = getattr(n, 'value', None)
        if v is None:
            continue
        if (owner and isinstance(v, N.MemberExpr)
                and isinstance(v.obj, N.IdentExpr)
                and _name(v.obj.name) == 'self'):
            cls = classes.get((owner, _name(v.member)))
            if cls == 'refs':
                return 'refs'
            if cls == 'mixed':
                out = 'mixed'
        elif isinstance(v, N.MemberExpr):
            # A field of another object is not this module's decision.
            continue
        elif isinstance(v, N.NoneLiteral):
            continue
    return out


def publish_source_ret_classes(sources) -> None:
    """Publish the return class of each method/function of each source.

    The one fact an importer needs and cannot re-derive from its text scan:
    'refs' (a return arm reads a refs-only field). The C return/parameter
    types are deliberately NOT published — the importer's text scan already
    has them, and a C type that disagreed with the definition, or named a
    struct the importer does not declare, would be an ABI claim, while the
    class only changes the caller's spelling. `sources` is
    `[(path, src)]`; failures are silent (the module's real compile reports
    them)."""
    for path, src in sources or ():
        mod = _module_name_for(path)
        try:
            from fire_compiler import Parser, py_tokenize
            import mojo.middle.types as N
            stmts = Parser(py_tokenize(src)).parse_module()
        except Exception:
            continue
        try:
            classes = _field_classes(stmts, mod)
            rows: dict = {}
            for s in stmts or []:
                if isinstance(s, N.StructDef):
                    sname = _name(s.name)
                    for m in (s.methods or []):
                        if not isinstance(m, N.FunctionDef):
                            continue
                        cls = _return_class(stmts, mod, classes, sname, m)
                        if cls:
                            rows[sname + '.' + _name(m.name)] = cls
                elif isinstance(s, N.FunctionDef):
                    cls = _return_class(stmts, mod, classes, None, s)
                    if cls:
                        rows[_name(s.name)] = cls
            if rows:
                publish_ret_classes(mod, rows)
        except Exception:
            continue


# ── number slots: the C type of a slot more than one file touches ───────────

class _SourceSet:
    """The loader of the exact solve: an import resolves to a file of THIS build, looked
    for beside the importer and then in each directory above it."""

    def __init__(self):
        self.stmts: dict = {}       # realpath -> parsed statements

    def resolve(self, ref: str, importer: str):
        from mojo.tsolve.summarize import ModuleFile
        if ref in self.stmts:       # the synthetic root names each file by its path
            return ModuleFile(ref, self.stmts[ref])
        path = self.find(ref, importer)
        if not path:
            return None
        return ModuleFile(path, self.stmts[path])

    def find(self, ref: str, importer: str) -> str:
        import os
        rel = ref.lstrip('.')
        level = len(ref) - len(rel)
        base = os.path.dirname(importer)
        for _i in range(level - 1):
            base = os.path.dirname(base)
        tail = rel.replace('.', os.sep)
        while base:
            stem = os.path.join(base, tail) if tail else base
            for cand in (stem + '.py', stem + '.mojo', os.path.join(stem, '__init__.py'),
                         os.path.join(stem, '__init__.mojo')):
                if cand in self.stmts:
                    return cand
            up = os.path.dirname(base)
            if level > 0 or up == base:
                break
            base = up
        return ''


def publish_sources(sources, name_of=None, library=None) -> None:
    """The whole pre-pass over `[(path, src)]`, every module of one build.

    `name_of(path)` is the module name the build compiles a file under. `library(path)` is
    True for a file whose callers are not all in the build (a CPython `Lib` module shipped
    in the stdlib dylib): its call kinds are evidence, but no C type is decided from them."""
    label = name_of if name_of is not None else _module_name_for
    for path, src in sources or ():
        scan_module_calls(src, label(path))
    publish_source_ret_classes(sources)
    publish_number_slots(sources, label, library)


def publish_number_slots(sources, name_of, library=None) -> None:
    """Prove and publish the number slots of every Python file of the build.

    If any source does not parse, nothing is published: the calls it makes are unknown."""
    import os
    typed: list = []
    for path, _src in sources or ():
        if path.endswith('.py') and not (library is not None and library(path)):
            typed.append(path)
    if not typed:
        return
    from fire_compiler import ImportStmt
    from mojo.middle.module_parse import parse_module_source
    from mojo.tsolve.exact import solve_exact
    loader = _SourceSet()
    root: list = []
    try:
        for path, src in sources:
            real = os.path.realpath(path)
            loader.stmts[real] = parse_module_source(src, path)
            root.append(ImportStmt(module=real, alias=None))
    except Exception:
        return                  # its own compile reports the error
    solved = solve_exact('', root, loader)
    imported: dict = {}
    for importer in solved.mods:
        if importer:
            for ref in solved.mods[importer].imports:
                imported[solved.mods[importer].imports[ref]] = True
    for path in typed:
        real = os.path.realpath(path)
        row = _slots_row(solved, real, real in imported)
        if row['fns'] or row['fields'] or row['globals']:
            row['name'] = name_of(path)
            NUMBER_SLOTS[real] = row


def closure_number_slots(root: str, stmts: list, loader) -> dict:
    """{file: row}, as in `NUMBER_SLOTS`, for a compile that has the whole import closure of
    `root` in hand: the parameters, fields and returns of its Python files, `root` included,
    that hold only floats ('float') or ints and floats ('num'). It belongs to that compile,
    which passes it to `type_stmts`; nothing is published."""
    from mojo.tsolve.exact import solve_exact
    out: dict = {}
    solved = solve_exact(root, stmts, loader)
    for path in solved.mods:
        if path.endswith('.py'):
            row = _slots_row(solved, path, False)
            if row['fns'] or row['fields'] or row['globals']:
                out[path] = row
    return out


def slots_have_numbers(slots: dict) -> bool:
    """Does any slot of `slots` hold ints and floats?"""
    for path in slots:
        row = slots[path]
        if row['globals']:
            return True
        for c in row['fields']:
            for f in row['fields'][c]:
                if row['fields'][c][f] == 'num':
                    return True
        for n in row['fns']:
            fn = row['fns'][n]
            if fn['ret'] == 'num' or fn['locals']:
                return True
            for p in fn['params']:
                if fn['params'][p] == 'num':
                    return True
    return False


def _slots_row(solved, path: str, containers: bool) -> dict:
    """The number slots of the file at `path`, and with `containers` its functions that
    always return a list, tuple, dict or set."""
    fns: dict = {}
    fields: dict = {}
    for key in solved.prog.fns:
        fs = solved.prog.fns[key]
        if fs.path != path or key == '':
            continue
        params = solved.param_kinds(fs)
        ret = solved.ret_kind(fs)
        if not containers and ret != _NUM_FLOAT and ret != _NUM_NUM:
            ret = ''            # the only reader compiles the definition, and infers it
        locs = solved.number_locals(fs)
        if params or ret or locs:
            fns[(fs.cls + '.' if fs.cls else '') + fs.name] = {'params': params, 'ret': ret,
                                                               'locals': locs}
    for cs in solved.class_list:
        if cs.path == path:
            kinds = solved.field_kinds(cs)
            if kinds:
                fields[cs.name] = kinds
    return {'name': '', 'fns': fns, 'fields': fields, 'globals': solved.number_globals(path)}


# Number-slot kind labels (not C types): a name for a reader.
_NUM_FLOAT = 'float'
_NUM_NUM = 'num'

def slots_of(path) -> dict:
    """The published row of the file at `path`, or {}."""
    import os
    if not path or not NUMBER_SLOTS:
        return {}
    return NUMBER_SLOTS.get(os.path.realpath(path)) or {}


def float_field(cls, field) -> bool:
    """Is `field` of the Python class `cls` a proven float slot (a C `double` in the class's
    layout)? A class name with two definitions in the build has no number slots at all."""
    c = _name(cls)
    f = _name(field)
    for path in NUMBER_SLOTS:
        fields = NUMBER_SLOTS[path]['fields']
        if c in fields:
            return f in fields[c] and fields[c][f] == _NUM_FLOAT
    return False


def field_slot_kind(slots: dict, bases: dict, cls, field) -> str:
    """The kind of `cls.field` in `slots` (`NUMBER_SLOTS`, or one compile's
    `closure_number_slots`), or ''. A class that never stores the field itself (`bases`:
    {class: [base names]}) has its base's slot."""
    f = _name(field)
    todo: list = [_name(cls)]
    seen: dict = {}
    while todo:
        c = _name(todo.pop())
        if c in seen:
            continue
        seen[c] = True
        for path in slots:
            fields = slots[path]['fields']
            if c in fields and f in fields[c]:
                return _name(fields[c][f])
        if c in bases:
            for b in bases[c]:
                todo.append(_name(b))
    return ''


def number_member(slots: dict, field) -> bool:
    """Does `field` of some class in `slots` hold ints and floats?"""
    f = _name(field)
    for path in slots:
        fields = slots[path]['fields']
        for c in fields:
            if f in fields[c] and fields[c][f] == 'num':
                return True
    return False


def float_member(field) -> bool:
    """Does `field` of some class of the build hold floats, always or beside ints?"""
    f = _name(field)
    for path in NUMBER_SLOTS:
        fields = NUMBER_SLOTS[path]['fields']
        for c in fields:
            if f in fields[c]:
                return True
    return False


def float_callee(name) -> bool:
    """Does some method `name`, or the constructor of some class `name`, take a parameter
    that holds floats, always or beside ints?"""
    n = _name(name)
    for path in NUMBER_SLOTS:
        fns = NUMBER_SLOTS[path]['fns']
        for f in fns:
            if fns[f]['params'] and '.' in f:
                parts = f.split('.')
                if parts[1] == n or (parts[1] == '__init__' and parts[0] == n):
                    return True
    return False


def type_module(stmts, path) -> None:
    """Write the number slots of the file at `path` into its parsed statements, as the
    annotations they amount to. Called on every parse of the file that a compile reads."""
    row = slots_of(path)
    if row:
        type_stmts(stmts, row)


def type_stmts(stmts, row) -> None:
    """Write the number slots `row` of one file into its parsed statements."""
    import mojo.middle.types as N
    for s in stmts or []:
        if isinstance(s, N.FunctionDef):
            _type_function(s, row['fns'].get(_name(s.name)))
        elif isinstance(s, N.StructDef):
            cls = _name(s.name)
            fields = row['fields'].get(cls) or {}
            _type_fields(s, fields)
            for m in (s.methods or []):
                if isinstance(m, N.FunctionDef):
                    _type_function(m, row['fns'].get(cls + '.' + _name(m.name)))
                    _type_stores(m.body, fields)


def number_locals_of(stmts, row) -> list:
    """`[(function, [names])]` of the locals in the file of `row` that hold ints and floats."""
    import mojo.middle.types as N
    out: list = []
    for s in stmts or []:
        if isinstance(s, N.FunctionDef):
            _add_number_locals(out, s, row['fns'].get(_name(s.name)))
        elif isinstance(s, N.StructDef):
            for m in (s.methods or []):
                if isinstance(m, N.FunctionDef):
                    _add_number_locals(out, m, row['fns'].get(_name(s.name) + '.' + _name(m.name)))
    return out


def _add_number_locals(out: list, fn, row) -> None:
    if row and row['locals']:
        out.append((fn, row['locals']))


def _annotation(kind: str) -> str:
    """The annotation that says what a slot of `kind` holds."""
    import mojo.middle.types as N
    return N.NUMBER_UNION_ANN if kind == 'num' else kind


def _type_function(fn, row) -> None:
    if not row or fn.is_generator or fn.is_async:
        return
    import mojo.middle.exprtypes as _ex
    params: list = []
    for p in fn.params:
        if p[0] in row['params'] and not p[1]:
            params.append((p[0], _annotation(row['params'][p[0]])))
        else:
            params.append(p)
    fn.params = params
    if row['ret'] and not fn.return_type:
        kind = row['ret']
        if kind == 'num' and _returns_quotients(fn):
            kind = 'float'
        fn.return_type = _annotation(kind)
    _ex._walk_ast_invalidate(fn)


def _returns_quotients(fn) -> bool:
    """Is every `return` of `fn` a float by itself (`return a / b`), or the name that the
    statement before it made one (`x /= 2` then `return x`)? The solve keeps one kind for the
    whole life of a name, so an `x = 9` above makes it answer 'num'."""
    import mojo.middle.exprtypes as _ex
    import mojo.middle.types as N
    total = 0
    for n in _ex._walk_ast(fn.body or []):
        if isinstance(n, N.ReturnStmt):
            total += 1
    found = 0
    prev = None
    for s in fn.body or []:
        if isinstance(s, N.ReturnStmt):
            if _is_quotient(s.value):
                found += 1
            elif isinstance(s.value, N.IdentExpr) and prev is not None:
                if (isinstance(prev, N.AugAssignStmt) and prev.op == '/='
                        and isinstance(prev.target, N.IdentExpr)
                        and _name(prev.target.name) == _name(s.value.name)):
                    found += 1
                elif (isinstance(prev, N.AssignStmt) and _is_quotient(prev.value)
                        and isinstance(prev.target, N.IdentExpr)
                        and _name(prev.target.name) == _name(s.value.name)):
                    found += 1
        prev = s
    return total > 0 and found == total


def _is_quotient(e) -> bool:
    import mojo.middle.types as N
    return isinstance(e, N.FloatLiteral) or (isinstance(e, N.BinaryOp) and e.op == '/')


def _type_fields(sdef, fields: dict) -> None:
    """Rewrite the class-body `float` fields whose slot holds ints as well to the tagged
    word's annotation, so codegen lays them out and prints them like `int | float` fields."""
    if not fields:
        return
    import mojo.middle.exprtypes as _ex
    import mojo.middle.types as N
    changed = False
    for f in (sdef.fields or []):
        if isinstance(f, N.VarDecl):
            name = _name(f.name)
        elif isinstance(f, N.AssignStmt) and isinstance(f.target, N.IdentExpr):
            name = _name(f.target.name)
        else:
            continue
        if fields.get(name) != 'num':
            continue
        ann = f.type_ann
        if isinstance(ann, str) and ann.strip() == _NUM_FLOAT:
            f.type_ann = N.NUMBER_UNION_ANN
            changed = True
    if changed:
        _ex._walk_ast_invalidate(sdef)


def _type_stores(body, fields: dict) -> None:
    """Annotate each `self.<field> = ...` of the number fields `fields`."""
    if not fields:
        return
    import mojo.middle.exprtypes as _ex
    import mojo.middle.types as N
    for n in _ex._walk_ast(body or []):
        if (isinstance(n, N.AssignStmt) and isinstance(n.target, N.MemberExpr)
                and isinstance(n.target.obj, N.IdentExpr) and _name(n.target.obj.name) == 'self'
                and _name(n.target.member) in fields and not n.type_ann):
            n.type_ann = _annotation(fields[_name(n.target.member)])
            _ex._walk_ast_invalidate(n)


_SLOT_CTYPES = {'float': 'double', 'num': 'int64_t', 'list': 'MojoList *', 'tuple': 'MojoList *',
                'dict': 'MojoDict *', 'set': 'MojoSet *'}


def returns_from_typed_file(csym) -> bool:
    """Is the C symbol `csym` a function or method of a file that has number slots?"""
    from mojo.middle.module_shared import module_qualifier
    s = _name(csym)
    for path in NUMBER_SLOTS:
        if s.startswith(module_qualifier(NUMBER_SLOTS[path]['name']) + '_') and not s.startswith('mojo_'):
            return True
    return False


def typed_exports(exports, stmts, path) -> dict:
    """`exports` (the text scan of the file at `path`) with the number slots of its
    functions. The scan reads the source, which does not carry them; `stmts` does."""
    row = slots_of(path)
    if not exports:
        return exports
    import mojo.middle.types as N
    from mojo.middle.funcs_shared import number_params
    out = dict(exports)
    for s in stmts or []:
        if not isinstance(s, N.FunctionDef):
            continue
        name = _name(s.name)
        info = out.get(name)
        if not isinstance(info, dict):
            continue
        if number_params(s):
            info = dict(info)
            info['fn_node'] = s         # its callers box a float for such a parameter
            out[name] = info
        if not row or name not in row['fns']:
            continue
        info = dict(info)
        kind = row['fns'][name]['ret']
        if kind and s.return_type == _annotation(kind):
            info['return_type'] = _annotation(kind)
            info['c_return_type'] = _SLOT_CTYPES[kind]
        # Like the scan, list only the annotated parameters.
        params: list = []
        c_params: list = []
        old: dict = {}
        old_c = info.get('c_parameters') or []
        for i in range(len(info.get('parameters') or [])):
            if i < len(old_c):
                old[info['parameters'][i][0]] = (info['parameters'][i], old_c[i])
        for p in s.params:
            if p[0] in old:
                params.append(old[p[0]][0])
                c_params.append(old[p[0]][1])
            elif p[0] in row['fns'][name]['params']:
                kind = row['fns'][name]['params'][p[0]]
                params.append((p[0], _annotation(kind)))
                c_params.append(_SLOT_CTYPES[kind] + ' ' + p[0])
        info['parameters'] = params
        info['c_parameters'] = c_params
        info['signature'] = (info['c_return_type'] + ' ' + name + ' ('
                             + (', '.join(c_params) if c_params else 'void') + ')')
        out[name] = info
    return out
