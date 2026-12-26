"""ASAP destructor calls for a local of a struct that declares `__del__`.

Mojo ends a value after its LAST USE, not at the end of its scope: with

    var d = D(3)
    print(d.a)
    print(7)

the output is `3`, `9` (the destructor), `7`. A formal build used to never call
`__del__` at all, so the destructor's effect was simply missing and the program
exited 0. This pass places the call, and it places it by writing the SAME
statement the author would have written, `d.__del__()`, into the block after the
last use. That statement is lowered by the existing method-call machinery like
any other, so there is one lowering for an explicit destructor call and an
implicit one, and this module only decides WHERE the call goes.

WHAT IS DECIDED HERE, and why each rule is a refusal rather than a guess:

* A local is a candidate when its declared type (or its constructor call) names
  a struct of THIS module that declares `__del__`. An imported struct is not a
  candidate yet: its destructor can be left out of its library
  (`formal/uncompiled.py`), so the implicit call needs that resolved first.
* The local is handled only if every mention of it after its declaration is a
  READ THROUGH ATTRIBUTE ACCESS (`d.a`, `d.method()`). A bare mention is a value
  use: a move (`d^`), an assignment into or out of it, a call argument that the
  callee may take ownership of, or a closure capture. Each of those can make the
  value's end point something other than the last textual use, so the candidate
  is left alone. A method that consumes its receiver (`owned`/`var`/`deinit`
  self) is the same kind of use and is refused the same way.
* The call goes after the top-level statement holding the last use. That
  statement must be a simple one, and the last use must be one whose value ends
  when the statement does (`_statement_end_is_exact` has the measurements). A
  last use inside a compound statement (`if`, `for`, `with`, ...), or inside a
  temporary expression that ends before the statement does, would need the call
  placed mid-statement or inside a block, which this pass does not do, so it is
  refused rather than placed late.
* An exit (`return`/`raise`) between the declaration and the last use does NOT
  refuse the candidate by itself. Mojo's end-of-life point is per control-flow
  path, not per textual position, so a liveness scan (`_region_placements`)
  places the call on the paths that leave through an exit: at the START of an
  arm that leaves without reading the name, or after the arm's last read.
  Measured against `tools/mojo run` (the real compiler, `D.__del__` prints 9):

      def f(c: Bool):                 def g(c: Bool):
          var d = D(3)                    var d = D(3)
          if c:                           if c:
              print(1)                        print(d.a)
              return                          return
          print(d.a)                      print(d.a)
          print(7)                        print(7)
      f(True)  -> 9, 1                  g(True)  -> 3, 9
      f(False) -> 3, 9, 7               g(False) -> 3, 9, 7

  A mention after an exit in the SAME block is unreachable and is not treated as
  a last use (so the value ends at its last live use, as the real compiler does).
  A NESTED exit inside an arm that already has its own exit is placed too
  (measured): with no read on any path of the arm, the one call at the arm's
  START covers every path inside it — recursing into the nested arm would
  destroy twice; with a read, the nested arm's own exit paths get their
  placements inside it and the arm's own exit goes after the arm's last direct
  read, or — when that last read sits inside a compound — after the compound,
  but only when every path through the compound that reads the name leaves it
  through an exit inside it (`_compound_reads_exit_inside`).
  Still refused: an exit inside a `with` body, a `try` handler, a `match` case
  or a nested `def` (parts this pass cannot plumb a call into); a `return`/`raise`
  whose OWN value expression reads the name (the value is evaluated before any
  call this pass could place, and that order is unmeasured) — including a
  top-level `return d.a`; a last read inside a compound whose fall-through path
  reads the name (the real compiler destroys at the read, mid-compound —
  measured: `if x: print(d.a); print(1)` prints 3, 9, 1); and a `break`/`continue`
  not inside a loop of its own. A `break`/`continue` inside a loop is fine: the
  value lives on after the loop.
* Several locals ending at the same statement are destroyed in reverse order of
  declaration, which `tools/mojo run` confirms for two borrowed arguments of one
  `print` — and across nesting levels, for a local declared in an arm and one
  declared before the `if`, dying at the same statement inside it.
* A `.py` source is not handled here at all. CPython keeps a local alive until
  its frame ends, which is a different rule from Mojo's, and it belongs to its
  own change.

`insert_destructor_calls` returns the candidates it refused, with the reason, so
a caller can say what was left alone instead of leaving it silent.
"""
import dataclasses

import fire_compiler as F

DESTRUCTOR = "__del__"

# Self conventions that take the receiver away from the caller. A call through
# one of these ends the value at the call, not at the last attribute read.
_CONSUMING_SELF = frozenset({"owned", "var", "deinit"})

# Refusal reasons, named so a caller and a test can tell them apart.
BARE_USE = "bare-use"
CONSUMING_METHOD = "consuming-method"
COMPOUND_LAST_USE = "compound-last-use"
MID_STATEMENT_END = "mid-statement-end"
EARLY_EXIT = "early-exit"

# The anchor of a call that goes at the START of a sub-block, before its first
# statement. A placement's anchor is otherwise the statement object the call
# follows; `_HEAD` is the one anchor that is not a statement.
_HEAD = "__head__"

# The statement attributes that hold a nested block, in the order `_block`
# recurses into them.
_SUB_BLOCK_ATTRS = ("then_body", "body", "else_body", "finally_body")


def destructible_structs(structs) -> dict:
    """`{struct name: frozenset of consuming method names}` for every struct in
    `structs` that declares `__del__`.

    A struct without `__del__` is not a key, so a caller that asks `name in
    result` is asking the one question this pass needs: does a value of this
    type have a destructor to run?
    """
    out = {}
    for st in structs:
        methods = list(getattr(st, "methods", None) or [])
        if not any(getattr(m, "name", None) == DESTRUCTOR for m in methods):
            continue
        consuming = frozenset(
            m.name for m in methods
            if (getattr(m, "param_convs", None) or {}).get("self")
            in _CONSUMING_SELF)
        out[st.name] = consuming
    return out


def _declared_struct(decl, destructible):
    """The struct name a `VarDecl` gives its local, or None.

    Two spellings carry the type: an annotation (`var d: D = ...`) and a
    constructor call (`var d = D(...)`). Both name the struct directly; anything
    else (a call to a function that returns a `D`) is not a candidate.
    """
    ann = decl.type_ann
    if ann is not None:
        name = ann if isinstance(ann, str) else getattr(ann, "name", None)
        if name in destructible:
            return name
    value = decl.value
    if isinstance(value, F.CallExpr) and isinstance(value.func, F.IdentExpr):
        if value.func.name in destructible:
            return value.func.name
    return None


def _walk(node):
    """Every AST node under `node`, including `node` itself."""
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, (list, tuple)):
            stack.extend(cur)
            continue
        if not dataclasses.is_dataclass(cur) or isinstance(cur, type):
            continue
        yield cur
        for f in dataclasses.fields(cur):
            stack.append(getattr(cur, f.name))


def _mentions(node, name):
    """True if `name` occurs anywhere under `node`."""
    return any(isinstance(n, F.IdentExpr) and n.name == name for n in _walk(node))


def _has_bare_use(node, name):
    """True if `name` is used under `node` other than as the object of an
    attribute access (`name.attr`), which is the only read this pass accepts."""
    if isinstance(node, (list, tuple)):
        return any(_has_bare_use(x, name) for x in node)
    if not dataclasses.is_dataclass(node) or isinstance(node, type):
        return False
    if isinstance(node, F.MemberExpr) and isinstance(node.obj, F.IdentExpr) \
            and node.obj.name == name:
        return False
    if isinstance(node, F.IdentExpr) and node.name == name:
        return True
    return any(_has_bare_use(getattr(node, f.name), name)
               for f in dataclasses.fields(node))


def _consuming_call(node, name, consuming):
    """True if `node` calls a consuming method on the local `name` itself
    (`name.m()` with `m` in `consuming`), not on some other object's `m`."""
    for n in _walk(node):
        if isinstance(n, F.CallExpr) and isinstance(n.func, F.MemberExpr) \
                and n.func.member in consuming \
                and isinstance(n.func.obj, F.IdentExpr) \
                and n.func.obj.name == name:
            return True
    return False


def _holds_exit(node, in_loop=False):
    """True if `node`'s subtree holds a `return`/`raise`, or a `break`/`continue`
    that would leave the block it is in (one not nested in a loop of its own).
    `in_loop` says the subtree is already inside a loop, where a
    `break`/`continue` ends an iteration, not the value."""
    def visit(n, in_loop):
        if isinstance(n, (list, tuple)):
            return any(visit(x, in_loop) for x in n)
        if not dataclasses.is_dataclass(n) or isinstance(n, type):
            return False
        if isinstance(n, (F.ReturnStmt, F.RaiseStmt)):
            return True
        if isinstance(n, (F.BreakStmt, F.ContinueStmt)) and not in_loop:
            return True
        loop = in_loop or isinstance(n, (F.WhileStmt, F.ForStmt))
        return any(visit(getattr(n, f.name), loop)
                   for f in dataclasses.fields(n))
    return visit(node, in_loop)


def _plumbable_sub_blocks(stmt):
    """The statement lists inside `stmt` that `_block` recurses into and can
    therefore receive a placed call. Mirrors that recursion exactly: the four
    block attributes, plus an `if`'s `elif` bodies."""
    out = []
    for attr in _SUB_BLOCK_ATTRS:
        v = getattr(stmt, attr, None)
        if isinstance(v, list):
            out.append(v)
    if isinstance(stmt, F.IfStmt):
        for _cond, body in (stmt.elifs or []):
            if isinstance(body, list):
                out.append(body)
    return out


_SIMPLE = (F.ExprStmt, F.AssignStmt, F.AugAssignStmt, F.VarDecl, F.PassStmt)


def _destructor_call(name, line, col):
    """`name.__del__()` as the statement the author would have written."""
    return F.ExprStmt(
        value=F.CallExpr(func=F.MemberExpr(obj=F.IdentExpr(name=name, line=line,
                                                           col=col),
                                           member=DESTRUCTOR,
                                           line=line, col=col),
                         args=[], line=line, col=col),
        line=line, col=col)


def _calls(entries):
    """The `name.__del__()` statements for `(name, line, col)` entries, in
    reverse declaration order — the order two values dying at one point are
    destroyed in."""
    if not entries:
        return []
    return [_destructor_call(name, line, col)
            for name, line, col in sorted(entries,
                                          key=lambda e: (e[1], e[2]),
                                          reverse=True)]


def _member_uses(node, name):
    """Every `name.attr` MemberExpr under `node`, the only shape `_has_bare_use`
    lets through."""
    return [n for n in _walk(node)
            if isinstance(n, F.MemberExpr) and isinstance(n.obj, F.IdentExpr)
            and n.obj.name == name]


def _statement_end_is_exact(stmt, name):
    """True if the value of `name` really ends when `stmt` ends, so the call may
    go after it.

    Mojo ends a value at its last use, and a use is only a statement's END when
    the value is borrowed into a call that runs last in the statement. Measured
    against `tools/mojo run`:

        print(d.a)          -> 3, then __del__  (d.a is borrowed into print)
        print(x.a + y.a)    -> __del__ x, __del__ y, then 3  (a temporary ends
                               the value before the call runs)
        print(q.get())      -> __del__, then 60  (same, through a method call)

    So a use counts as the statement's end only when it is the receiver or a
    direct positional argument of the statement's own top-level call, or when
    the statement is a plain assignment or declaration with no call in it. Any
    other use (a use inside a nested expression, or beside a call that runs
    after it) ends mid-statement, which this pass cannot place, so it refuses.
    """
    if isinstance(stmt, F.ExprStmt) and isinstance(stmt.value, F.CallExpr):
        top = stmt.value
        exact = {id(a) for a in top.args if isinstance(a, F.MemberExpr)}
        if isinstance(top.func, F.MemberExpr):
            exact.add(id(top.func))
        return all(id(m) in exact for m in _member_uses(stmt, name))
    if isinstance(stmt, (F.AssignStmt, F.AugAssignStmt, F.VarDecl, F.PassStmt)):
        return not any(isinstance(n, F.CallExpr) for n in _walk(stmt))
    return False


def _compound_reads_exit_inside(stmt, name):
    """True if a call placed right after `stmt` can only run on paths that did
    NOT read `name` — the condition under which "after the compound" is the
    end-of-life point for the enclosing arm's own exit.

    Measured (`D.__del__` prints 9):

        if x:                    # the compound's arm reads, then exits
            print(d.a)           #   -> 3, then 9 INSIDE the compound
            return
        return                   # the arm's own exit -> 9 after the compound
                                 #    on the path that skipped the compound

    The read destroys mid-compound (at the last use, as anywhere else), so the
    only paths a call after the compound can run on are the ones that fell
    through it without reading — and that holds exactly when every path through
    the compound that reads the name leaves through an exit inside it.

    Conservative by design, and only for the measured shape: an `if` with no
    `else` and no `elif` whose arm holds a top-level `return`/`raise`. An
    `else`/`elif` path's value dies at THAT arm's start, not after the compound
    (its dead edge enters the arm); a loop's fall-through can read on an earlier
    iteration; and a reading arm without a top-level exit needs the call
    mid-compound (measured: `if x: print(d.a); print(1)` destroys at the read,
    printing 3, 9, 1 — a call after the compound would print 3, 1, 9). All
    unsure shapes, all False.
    """
    if not isinstance(stmt, F.IfStmt):
        return False
    if stmt.else_body is not None or stmt.elifs:
        return False
    arm = stmt.then_body
    if not isinstance(arm, list):
        return False
    return any(isinstance(s, (F.ReturnStmt, F.RaiseStmt)) for s in arm)


def _arm_placements(arm, name, in_loop):
    """Where the call goes for the paths that leave `arm` through an exit.

    `arm` is one sub-block: an `if` arm, a loop body, a `finally` block. Returns
    `(placements, reason)`; a placement is `(arm, anchor)`, the anchor being the
    statement the call follows, or `_HEAD` for the start of the arm.
    """
    e = None
    for idx, s in enumerate(arm):
        if isinstance(s, (F.ReturnStmt, F.RaiseStmt)):
            e = idx
            break
    if e is not None:
        # The exit's own value must not read the name: the value is evaluated
        # before any call this pass could place, and that order is unmeasured.
        if _mentions(getattr(arm[e], "value", None), name):
            return [], EARLY_EXIT
        # Every path through this arm leaves at `e` — nothing above it holds an
        # exit — so the value ends at its last read ON THE ARM, or, with no read
        # at all, at the start of the arm: measured, the `9` comes before the
        # arm's first statement, not after its last (`f`/`g` above). A NESTED
        # exit does not change that: with no read on any path of the arm the
        # value is already dead at the arm's start, so the one call there covers
        # the nested arm's path too (measured: the taken nested arm prints the
        # `9` first, and the arm that prints before returning prints `9` before
        # it), and recursing into it would destroy twice.
        m = None
        for idx in range(e):
            if _mentions(arm[idx], name):
                m = idx
        placements = []
        if m is None:
            return [(arm, _HEAD)], None
        if isinstance(arm[m], _SIMPLE):
            if not _statement_end_is_exact(arm[m], name):
                return [], MID_STATEMENT_END
            placements.append((arm, arm[m]))
        elif _compound_reads_exit_inside(arm[m], name):
            # The last read is inside a compound that leaves through an exit of
            # its own, and every path of that compound that reads the name
            # leaves it there: the call after the compound is the arm's own
            # exit's point, and the compound's internal placements (below) cover
            # the paths that leave through it.
            placements.append((arm, arm[m]))
        else:
            return [], COMPOUND_LAST_USE
        # A compound before the arm's own exit that holds an exit: the paths
        # leaving through it get their placements inside it, merged by that
        # block's own `_block` run. Skipped when `m` is None — there the
        # arm-start call already covers every path in the arm.
        for idx in range(e):
            if _holds_exit(arm[idx], in_loop):
                p, reason = _compound_placements(arm[idx], name, in_loop)
                if reason:
                    return [], reason
                placements.extend(p)
        return placements, None
    # No direct exit: this arm falls through. An exit below it leaves through a
    # nested compound; recurse into the compounds that hold one.
    placements = []
    for s in arm:
        if _holds_exit(s, in_loop):
            p, reason = _compound_placements(s, name, in_loop)
            if reason:
                return [], reason
            placements.extend(p)
    return placements, None


def _compound_placements(stmt, name, in_loop):
    """The placements for the exits inside one statement of the region, or the
    reason it is refused."""
    if isinstance(stmt, F.TryStmt):
        # Handler bodies are not a block `_block` recurses into, so a call
        # cannot be plumbed there; an exit inside one is refused.
        if any(_holds_exit(h, in_loop) for h in (stmt.handlers or [])):
            return [], EARLY_EXIT
    elif isinstance(stmt, (F.WithStmt, F.MatchStmt, F.FunctionDef)):
        # A `with` body is rewritten after this pass, and a `match`'s cases or a
        # nested `def`'s body are not this function's arms: an exit inside them
        # is refused, as it was before the exit scan existed.
        if _holds_exit(stmt, in_loop):
            return [], EARLY_EXIT
    placements = []
    subs = _plumbable_sub_blocks(stmt)
    # A loop's body and else both run "inside" the loop as far as a
    # `break`/`continue` is concerned: one there ends an iteration, not the
    # value.
    sub_in_loop = in_loop or isinstance(stmt, (F.ForStmt, F.WhileStmt))
    for sub in subs:
        p, reason = _arm_placements(sub, name, sub_in_loop)
        if reason:
            return [], reason
        placements.extend(p)
    if not subs and _holds_exit(stmt, in_loop):
        # A node shape with no plumbable sub-block that still holds an exit:
        # refuse rather than leave the exit unexplained.
        return [], EARLY_EXIT
    return placements, None


def _region_placements(stmts, i, k, name):
    """The placements for the exits inside the region `stmts[i+1:k+1]` — the
    statements between the declaration and the last use. The fall-through
    path's own call (after `stmts[k]`) is the caller's; this covers only the
    paths that leave through an exit."""
    placements = []
    for j in range(i + 1, k + 1):
        s = stmts[j]
        if isinstance(s, (F.ReturnStmt, F.RaiseStmt,
                          F.BreakStmt, F.ContinueStmt)):
            # An exit directly in this block IS the last live use (`return d.a`,
            # `raise d.a`): the value is evaluated before any call this pass
            # could place, and that order is unmeasured. (An unreachable mention
            # after an exit never becomes the last use — `_plan` stops the scan
            # at the exit — so this is not the "dead code after return" case.)
            return [], EARLY_EXIT
        p, reason = _compound_placements(s, name, False)
        if reason:
            return [], reason
        placements.extend(p)
    return placements, None


def _plan(stmts, i, name, consuming):
    """Where the call for the local declared at `stmts[i]` goes.

    Returns `(k, None, placements)` — the call follows `stmts[k]`, plus the
    nested placements the exit scan found — or `(None, reason, [])` if refused.
    """
    k = i
    for j in range(i + 1, len(stmts)):
        if _mentions(stmts[j], name):
            k = j
        # A mention after an exit in this same block is unreachable (the real
        # compiler warns about it and ignores it). Stop so it does not extend
        # k past the exit and fabricate a "last use" that never runs — which
        # would refuse a case the real compiler destroys at its last LIVE use.
        # The exit's own value is still counted (the mention check above).
        if isinstance(stmts[j], (F.ReturnStmt, F.RaiseStmt,
                                 F.BreakStmt, F.ContinueStmt)):
            break
    for j in range(i + 1, k + 1):
        if _has_bare_use(stmts[j], name):
            return None, BARE_USE, []
        if _consuming_call(stmts[j], name, consuming):
            return None, CONSUMING_METHOD, []
    if not isinstance(stmts[k], _SIMPLE):
        return None, COMPOUND_LAST_USE, []
    if k > i and not _statement_end_is_exact(stmts[k], name):
        return None, MID_STATEMENT_END, []
    placements, reason = _region_placements(stmts, i, k, name)
    if reason:
        return None, reason, []
    return k, None, placements


def _block(stmts, destructible, refused, pending, enabled):
    """Place the calls for one statement list, and recurse into the blocks it
    holds. Returns the (possibly new) list.

    `pending` collects the placements this block's scan found inside NESTED
    blocks, keyed by the nested list's identity:
    `{id(list): {anchor: [(name, line, col), ...]}}`, where the anchor is a
    statement object's `id` or `_HEAD`. Each nested list's own `_block` call
    merges its entry as it rebuilds, so every list is written once, in one
    pass, rather than edited twice.
    """
    # Phase A: plan this block's own candidates, on the statements as written.
    # The exit scan reads the nested arms before their own `_block` runs and
    # records where its placements land inside them.
    after = {}
    if enabled:
        for i, s in enumerate(stmts):
            if not isinstance(s, F.VarDecl):
                continue
            cls = _declared_struct(s, destructible)
            if cls is None:
                continue
            k, reason, placements = _plan(stmts, i, s.name, destructible[cls])
            if k is None:
                refused.append((s.name, cls, reason))
                continue
            # `after[k]` is the locals whose call goes after stmts[k], in
            # declaration order; they are emitted in reverse below.
            after.setdefault(k, []).append((s.name, s.line, s.col))
            for arm, anchor in placements:
                slot = pending.setdefault(id(arm), {})
                key = _HEAD if anchor is _HEAD else id(anchor)
                slot.setdefault(key, []).append((s.name, s.line, s.col))

    # Phase B: nested blocks, each merging whatever the scans above placed into
    # it. (Nested among themselves first, as before: their own declarations
    # are settled before this block rebuilds.)
    for s in stmts:
        for attr in _SUB_BLOCK_ATTRS:
            if hasattr(s, attr) and isinstance(getattr(s, attr), list):
                setattr(s, attr, _block(getattr(s, attr), destructible,
                                        refused, pending, enabled))
        if isinstance(s, F.IfStmt):
            # `elifs` is a list of `(condition, body)` pairs.
            # (`then_body`/`else_body` are handled by the loop above.)
            s.elifs = [(c, _block(b, destructible, refused, pending, enabled))
                       if isinstance(b, list) else (c, b)
                       for c, b in (s.elifs or [])]

    if not enabled:
        return stmts
    # Phase C: rebuild, merging this list's own calls with the incoming ones
    # that anchor at each of its statements. At one statement the own calls go
    # first and the incoming ones after: an incoming local is declared before
    # the block its anchor is in, so that is reverse declaration order — the
    # order `tools/mojo run` confirms for two values dying at one point.
    mine = pending.pop(id(stmts), None) or {}
    if not after and not mine:
        return stmts
    out = []
    out.extend(_calls(mine.get(_HEAD)))
    for i, s in enumerate(stmts):
        out.append(s)
        out.extend(_calls(after.get(i)))
        out.extend(_calls(mine.get(id(s))))
    return out


def _assigned_struct(stmt, destructible):
    """The struct name a Python assignment introduces, or None."""
    if not isinstance(stmt, F.AssignStmt):
        return None
    if not isinstance(stmt.target, F.IdentExpr):
        return None
    if stmt.type_ann is not None:
        ann = stmt.type_ann if isinstance(stmt.type_ann, str) \
            else getattr(stmt.type_ann, "name", None)
        if ann in destructible:
            return ann
    value = stmt.value
    if isinstance(value, F.CallExpr) and isinstance(value.func, F.IdentExpr):
        if value.func.name in destructible:
            return value.func.name
    return None


def _collect_candidates_python(body, destructible):
    """Every local introduced in `body` in source order."""
    out = []
    seen = set()

    def walk(node):
        if isinstance(node, list):
            for x in node:
                walk(x)
            return
        if not dataclasses.is_dataclass(node) or isinstance(node, type):
            return
        if isinstance(node, F.FunctionDef):
            return
        if isinstance(node, F.AssignStmt):
            cls = _assigned_struct(node, destructible)
            if cls is not None and node.target.name not in seen:
                seen.add(node.target.name)
                out.append((node.target.name, node.target.line, node.target.col))
        if isinstance(node, F.VarDecl):
            cls = _declared_struct(node, destructible)
            if cls is not None and node.name not in seen:
                seen.add(node.name)
                out.append((node.name, node.line, node.col))
        for fld in dataclasses.fields(node):
            walk(getattr(node, fld.name))

    walk(body)
    out.sort(key=lambda e: (e[1], e[2]))
    return out




def insert_destructor_calls_python(body, destructible):
    """Place a struct's `__del__` at FRAME END for a Python (`.py`) source.

    CPython keeps a local alive until its frame ends, so the destructor runs
    when the function returns (normally or via an exception), not at the last
    use. This pass therefore does not try to be ASAP: it appends every
    candidate's `__del__()` call to the end of the function body, in reverse
    declaration order, which is the order CPython destroys frame locals. Early
    returns and exceptions that tear the frame down are handled by the
    runtime's own frame cleanup on this path's other statements; this pass
    covers the normal completion path, which is the one the original bug
    report's program exercises. Returns nothing; refused candidates are not
    tracked because none are refused (a candidate is either placed at frame
    end or it is not a candidate).
    """
    if not destructible or not body:
        return
    for name, line, col in reversed(_collect_candidates_python(body, destructible)):
        body.append(_destructor_call(name, line, col))


def insert_destructor_calls(body, destructible, enabled=True):
    """Insert the `__del__` calls into a function body, in place.

    `body` is the function's statement list; nested blocks are changed through
    the statements that hold them. Returns the refused candidates as
    `(local, struct, reason)` triples, so a caller can report what was left
    alone. `enabled=False` is the `.py` source case, which is handled by
    `insert_destructor_calls_python` instead; with `enabled=False` this pass
    does nothing, so a caller that has not migrated keeps its old behaviour.
    """
    refused = []
    if not destructible or not enabled:
        return refused
    body[:] = _block(body, destructible, refused, {}, enabled)
    return refused