"""Shared local bound-name collection for all codegen backends.

ONE copy of the name-binding walk: assignment targets, with-aliases,
control-flow bodies. GIMPLE (`_locally_bound_names`) and the formal
arm64 path (`formal.arm64_codegen._collect_var_names`) both call this;
future architecture backends must too. Do not fork a private walk.

Light module: imports only `fire_compiler` (no `gimple_codegen`, no
`mojo.middle.types` star-imports) so formal can use it without pulling
the C/GIMPLE emission stack — same constraint as `mojo.middle.closures`.
"""
from __future__ import annotations

import dataclasses

from fire_compiler import (
    AssignStmt, AugAssignStmt, Comprehension, ComptimeForStmt,
    ComptimeIfStmt, DelStmt, ForStmt, FunctionDef, GlobalStmt,
    NonlocalStmt,
    IdentExpr, IfStmt, ListExpr, MatchStmt, MultiAssignStmt, TryStmt,
    TupleExpr, VarDecl, WalrusExpr, WhileStmt, WithStmt, _as_str,
    for_target_names, target_slots,
)


def _with_item_alias_name(alias) -> str:
    """Bare name a `with ... as <alias>` binds. `WithItem.alias` is typed
    `object`, so the self-hosted backend erases it to int64_t and
    `isinstance(alias, str)` (the stub) reports False for a real `char *` —
    `alias.name` on the bare string then raises AttributeError and silently
    truncates the enclosing function. Check the node case explicitly."""
    if isinstance(alias, IdentExpr):
        return alias.name
    return _as_str(alias)


class _OrderedNames:
    """Set membership + first-assignment iteration order.

    Plain `set` iteration follows string hashes (PYTHONHASHSEED) — formal
    register allocation must be stable across runs, so names are kept in
    an append-ordered list alongside the membership set."""

    __slots__ = ("_set", "_list")

    def __init__(self):
        self._set = set()
        self._list = []

    def add(self, name):
        if name not in self._set:
            self._set.add(name)
            self._list.append(name)

    def update(self, names):
        for n in names:
            self.add(n)

    def __contains__(self, name):
        return name in self._set

    def __iter__(self):
        return iter(self._list)

    def __len__(self):
        return len(self._list)


def _lbn_split_commas(s: str) -> list:
    """Split on top-level commas only (paren depth 0), dropping empty parts.

    `fire_compiler.target_slots` under the name this module's callers use
    (formal's for-target emit imports it directly), and an alias rather than a
    second implementation. This copy tracked `(`/`)` but not `[`/`]`, so a
    comprehension's list-pattern target `for [a, b] in xs` was split into
    `'[a'` and `'b]'` and both leaked into a bound-name set as if they were
    variables. One bracket-aware splitter now serves the target string, and
    the fire_compiler one is the only place a target's commas are read.

    `target_slots` also drops the empty slot a 1-tuple target's trailing
    comma leaves (`for (a,) in xs` is spelled `'(a,)'`), which this copy turned
    into a variable named `''`."""
    return target_slots(s)


def _lbn_target_names(t) -> list:
    """Hoisted out of `_locally_bound_names` (module-level, not a nested
    closure) — see `_lbn_walk`'s docstring for why.

    Handles every target shape the parser produces: IdentExpr / nested
    TupleExpr|ListExpr nodes, AND the bare-string forms — `ForStmt.target`
    is always a plain `str` (`"i"` or the tuple-target spelling `"(a, b)"`,
    including nested `"(a, (b, c))"`), never an IdentExpr. Missing the str
    case dropped every for-loop variable from the shared bound set (formal
    register allocation then aliased the loop counter onto the X19
    fallback). Returns LEAF names only (nested groups flattened).

    The walk itself is `fire_compiler.for_target_names` — the representation
    is fire_compiler.py's to own, and a private copy is what let a 1-tuple
    target and a parenthesised single name be indistinguishable (they have
    the same leaves; only `for_target_is_tuple` can tell them apart, and this
    function never needed to). What stays here is the one thing that is
    about BOUND NAMES rather than about parsing: a starred leaf binds the
    name after the `*`, because `*rest` is a binding rule and not a
    spelling."""
    names = for_target_names(t)
    return [n[1:].strip() if n.startswith('*') else n for n in names]


def _lbn_add_all(dest: set, names) -> None:
    """`dest.update(names)` as an explicit loop of `.add`. `names` is a list
    (a target's leaf names, a `global` statement's names) and `update` of a
    list into a set lowered, self-hosted, to a set-from-set merge that walked
    the LIST's header as slot storage and never finished -- the binary grew a
    set without bound (40 GB, SIGKILL) inside the first `--dump-full` of a
    function with an assignment. `dest` is any object with `.add` (a plain
    `set`, or `_OrderedNames` for formal's register allocator)."""
    for _n in names:
        dest.add(_n)


def _lbn_walk(bound: set, global_declared: set, nodes) -> None:
    """Hoisted out of `_locally_bound_names` (module-level, not a nested,
    RECURSIVE closure mutating two captured sets) — a real --dump-full
    fire.py crash (SIGSEGV in mojo_set_update -> mojo_set_add_str ->
    _set_slot_str -> _str_hash, address 0x1) traced here via lldb: the
    lifted-closure env carrying `bound`/`global_declared` across this
    closure's OWN recursive self-calls wasn't reliably allocated/valid at
    every recursion depth. Threading both sets as explicit parameters
    (mutated in place, same as any ordinary Python call) sidesteps the
    lifted-closure machinery entirely.

    `bound` is any object with `.add`/`.update` (a plain `set` for
    GIMPLE membership tests, or `_OrderedNames` when first-assignment
    order matters for register allocation).

    `bound: set` is the annotation that keeps this compiling, and it is
    the SAME shape `global_declared` beside it has always carried — see
    the note on `_lbn_compr_targets` below for the full mechanism, since
    both parameters were miscompiled the same way and for the same
    reason. One caller does pass an `_OrderedNames`:
    `bound_names_in_order` below, which exists for formal's register
    allocator. That caller is INTERPRETED-ONLY — `formal/` is not in
    the self-host closure (`cas.selfhost_closure_is_complete('fire.py')`
    reports it absent), and Python ignores annotations at runtime, so
    the duck-typing `bound_names_in_order` relies on is untouched. The
    only compiled call site, `emit_resolve._locally_bound_names`, passes
    a real `set`."""
    for node in nodes or []:
        if isinstance(node, GlobalStmt):
            _lbn_add_all(global_declared, node.names)
        elif isinstance(node, AssignStmt):
            _lbn_add_all(bound, _lbn_target_names(node.target))
            _lbn_compr_targets(bound, node.value)
        elif isinstance(node, MultiAssignStmt):
            for t in node.targets:
                _lbn_add_all(bound, _lbn_target_names(t))
            _lbn_compr_targets(bound, node.value)
        elif isinstance(node, AugAssignStmt):
            _lbn_add_all(bound, _lbn_target_names(node.target))
            _lbn_compr_targets(bound, node.value)
        elif isinstance(node, VarDecl):
            bound.add(node.name)
            _lbn_compr_targets(bound, node.value)
        elif isinstance(node, ForStmt):
            _lbn_add_all(bound, _lbn_target_names(node.target))
            _lbn_compr_targets(bound, node.iterable)
            _lbn_walk(bound, global_declared, node.body)
            if node.else_body:
                _lbn_walk(bound, global_declared, node.else_body)
        elif isinstance(node, WhileStmt):
            _lbn_compr_targets(bound, node.condition)
            _lbn_walk(bound, global_declared, node.body)
            if node.else_body:
                _lbn_walk(bound, global_declared, node.else_body)
        elif isinstance(node, IfStmt):
            _lbn_compr_targets(bound, node.condition)
            for _c, _b in (node.elifs or []):
                _lbn_compr_targets(bound, _c)
            _lbn_walk(bound, global_declared, node.then_body)
            if node.else_body:
                _lbn_walk(bound, global_declared, node.else_body)
            for _, elif_body in (node.elifs or []):
                _lbn_walk(bound, global_declared, elif_body)
        elif isinstance(node, ComptimeIfStmt):
            # A `comptime if` is a DISTINCT NODE (`fire_compiler.ComptimeIfStmt`),
            # not an `IfStmt` with a flag, so the arm above never saw it — and a
            # name bound in a comptime branch got no home at all. The symptom is
            # a refusal that names the allocator rather than the construct:
            #
            #     pick: 'a' has no home: the register allocator collected no home
            #     for it, so the emitter and the allocation walk disagree about
            #     this function's locals
            #
            # measured 2026-10-02, arm64 and x86-64 identically, on
            # `comptime if T == 1: var a = k + 1 ... else: var b = k + 2` and
            # on `std/testing/prop/random.mojo`'s `Rng.rand_scalar`, whose
            # `comptime if dtype == .bool: … elif dtype.is_integral():` arms
            # declare `offset`, `a`, `b`, `diff` and `uint64`.
            #
            # The arms below are the `IfStmt` arm verbatim, because the two nodes
            # have the same four fields (`condition`, `then_body`, `elifs` as
            # `(condition, body)` PAIRS, `else_body`) and one implementation of
            # a shape is the whole reason the shape is not re-derived per node
            # type. Only ONE arm is emitted for a statically decidable condition
            # (`formal/model.py`'s comptime decision), so a name bound in a dead
            # arm is given a register nothing writes — which costs one callee-
            # saved register, and is the same trade `formal/arm64_codegen.py`'s
            # `_allocation_order` already makes for every unused local.
            _lbn_compr_targets(bound, node.condition)
            for _c, _b in (node.elifs or []):
                _lbn_compr_targets(bound, _c)
            _lbn_walk(bound, global_declared, node.then_body)
            if node.else_body:
                _lbn_walk(bound, global_declared, node.else_body)
            for _, elif_body in (node.elifs or []):
                _lbn_walk(bound, global_declared, elif_body)
        elif isinstance(node, ComptimeForStmt):
            # The same gap one loop deeper, and the same shape as the `ForStmt`
            # arm: the loop's own target is a local, and a `VarDecl` in its body
            # is a local. Both were invisible here, for the same reason as above.
            _lbn_add_all(bound, _lbn_target_names(node.target))
            _lbn_compr_targets(bound, node.iterable)
            _lbn_walk(bound, global_declared, node.body)
        elif isinstance(node, MatchStmt):
            # A local bound in a `case` body is this function's own local.
            # The arm was missing, so `bound_name_set` under-approximated and
            # a class-capture candidate whose ONLY binding is a case body was
            # left on the by-VALUE cell -- a snapshot taken before the case
            # ran -- and the method read 0. The guard and the subject are
            # expression positions like an `if` condition, so comprehension
            # (and walrus) targets in them are locals too; the patterns are
            # not walked for bindings because this tree's match lowering
            # treats a bare name as a comparison against an existing binding,
            # not a PEP 634 capture (see MatchStmt's docstring).
            _lbn_compr_targets(bound, node.subject)
            for _mc in (node.cases or []):
                if _mc.guard is not None:
                    _lbn_compr_targets(bound, _mc.guard)
                _lbn_walk(bound, global_declared, _mc.body)
        elif isinstance(node, TryStmt):
            _lbn_walk(bound, global_declared, node.body)
            for h in (node.handlers or []):
                # `except E as e:` binds `e` in this function. The handler
                # BODY was walked but the name was never added, so the same
                # by-value snapshot bug applied to a name whose only binding
                # was an `except ... as`.
                _hn = _as_str(h.name)
                if _hn:
                    bound.add(_hn)
                _lbn_walk(bound, global_declared, h.body)
            if node.else_body:
                _lbn_walk(bound, global_declared, node.else_body)
            if node.finally_body:
                _lbn_walk(bound, global_declared, node.finally_body)
        elif isinstance(node, WithStmt):
            for item in (node.items or []):
                _al = item.alias
                if _al is not None:
                    # `isinstance(_al, str)` is unreliable in the
                    # self-hosted backend (WithItem.alias is typed
                    # `object` -> int64_t -> the isinstance stub says
                    # False for a real `char *`, then `_al.name` on the
                    # bare string "f" raises AttributeError). Check for
                    # the node case explicitly; everything else is the
                    # string alias.
                    if isinstance(_al, IdentExpr):
                        bound.add(_al.name)
                    else:
                        bound.add(_as_str(_al))
            _lbn_walk(bound, global_declared, node.body)


def _lbn_compr_targets(bound: set, expr) -> None:
    """Bind Comprehension generator targets found anywhere in an expression.

    `bound: set` for the same reason, and with the same blast radius, as
    `_lbn_walk`'s — see its docstring. The mechanism, recorded here
    because it is a general hole rather than a local mistake:

    an unannotated parameter that is used as a METHOD RECEIVER gets its C
    type from the cross-call struct contract in
    `mojo/backend_gimple/module_gen.py` (`_arg_struct_ptr_type` and the
    `_struct_obs` application loop), which observes the types passed at
    the call sites **visible in the same module** and requires them to be
    unanimous. For this function that set is `{_OrderedNames *}` — the
    single `bound_names_in_order` call below — so the contract settled on
    `_OrderedNames *` and emitted

        void _lbn_compr_targets_6b945a (_OrderedNames *, int64_t);
        void _lbn_walk_f9dd53 (_OrderedNames *, MojoSet *, int64_t);

    `bound`'s other caller, `emit_resolve._locally_bound_names`, lives in
    ANOTHER module and so is not in the observation set, and it passes a
    genuine `set` (`bound = set()`). Both the call and the definition
    compiled; the mismatch is two pointer types, so GCC had nothing to
    say. At runtime `_OrderedNames_add` read `self._set` at struct offset
    0 — which on a freshly `mojo_set_new()`ed empty set is the `used`
    counter, i.e. 0 — and handed that to `mojo_set_add_int`, which
    dereferenced NULL. That killed the self-hosted compiler on its FIRST
    statement of a two-line program: `./mojoc --dump-full` on
    `x = 1 / print(x)` crashed in `mojo_set_add_int` with `s == NULL`,
    reached from `_reset_func` -> `GimpleGen._locally_bound_names` ->
    `_lbn_walk` -> `OrderedNames_add`.

    The contract's own `if ann.get(pname) is not None: continue  # respect
    explicit annotation` makes the annotation the supported way to opt
    out, which is why both parameters here carry one. The underlying
    limitation is real and NOT closed by this: a free function's full
    caller set is invisible to the contract (its sibling
    `prefer_refined_param` docstring in the same file says as much), so
    any unannotated struct-typed receiver parameter that is called from
    two modules with two different types will still be miscompiled
    silently.

    Comprehension targets live in expression positions (AssignStmt value,
    ReturnStmt, conditions, …), not as statement-level ForStmt nodes, so
    `_lbn_walk` never sees them. Mirrors `eval_Comprehension`'s
    current-scope leak: `x` in `[x for x in xs]` becomes a real local."""
    if expr is None:
        return
    if isinstance(expr, WalrusExpr):
        # `x := ...` binds `x` exactly like an assignment. The generic
        # dataclass branch below would recurse into its `value` but never see
        # the BINDING, so a name bound only by a walrus was not "own" to the
        # function and a class capture of it stayed a by-value snapshot.
        _wn = _as_str(expr.name)
        if _wn:
            bound.add(_wn)
        _lbn_compr_targets(bound, expr.value)
        return
    if isinstance(expr, Comprehension):
        for g in expr.generators or []:
            _lbn_add_all(bound, _lbn_target_names(g.target))
            _lbn_compr_targets(bound, g.iterable)
            for c in g.conditions or []:
                _lbn_compr_targets(bound, c)
        _lbn_compr_targets(bound, expr.element)
        if expr.value is not None:
            _lbn_compr_targets(bound, expr.value)
        return
    # A plain list/tuple container: recurse into each element. Written as a
    # SINGLE flat loop rather than the original list-then-nested-tuple form.
    # The nested `for x in item:` bound `x` to `item`'s element type, and the
    # self-hosted inference mis-typed `item` as `char *` (a str) — so `x`
    # became a plain `char` and its use as an int64_t recursion argument
    # emitted `x = (char *)_mojo_dict_iter_key(...)`, a real
    # `-Wint-conversion` HARD ERROR ("assignment to 'char' from 'char *'")
    # that aborted the compiled build. Flattening removes the misleading
    # inner loop; recursing into a tuple element still descends, because a
    # tuple lands in this same branch on the next call.
    if isinstance(expr, (list, tuple)):
        for _elt in expr:
            _lbn_compr_targets(bound, _elt)
        return
    # `is_dataclass` + `fields`, the spelling `_walk_ast_into` uses:
    # `hasattr(expr, "__dataclass_fields__")` answers False for every node in
    # the self-hosted compiler, so a walrus in a call argument or a bare
    # comprehension bound nothing there and a class capture of the name lost
    # its by-reference cell. No scalar early return above it either: an AST
    # node boxed as int64_t passes `isinstance(node, int)` compiled.
    if dataclasses.is_dataclass(expr):
        for f in dataclasses.fields(expr):
            fname = f.name if hasattr(f, 'type') else f
            if fname in ("line", "col"):
                continue
            _lbn_compr_targets(bound, getattr(expr, fname, None))


def bound_names_in_order(body, params=None) -> list:
    """Parameters first (verbatim names), then locals in first-assignment
    order. Used by formal register allocation; GIMPLE's set-based
    `_locally_bound_names` shares the same `_lbn_walk` structure walk."""
    bound = _OrderedNames()
    for pname, _ptype in (params or []):
        bound.add(pname)
    _lbn_walk(bound, set(), body)
    # Expression-position comprehensions (ReturnStmt/ExprStmt and any
    # we missed in nested structures) — full recursive sweep.
    for stmt in body or []:
        _lbn_compr_targets(bound, stmt)
    return list(bound)


def bound_name_set(body) -> set:
    """The names `body` binds, as a plain `set` -- for COMPILED callers.
    `bound_names_in_order` threads an `_OrderedNames` (a duck-typed Python
    class) through `_lbn_walk`, whose parameter is annotated `set`; compiled, the
    walk then treated that object's header as a hash table and its first `add`
    ran away (a set growing without bound, 40 GB, SIGKILL) inside the first
    `--dump-full` of any function with an assignment. The order is not needed
    by the one compiled caller (`infra_infer._returned_param_containers`
    asks membership), so it gets a real set."""
    bound: set = set()
    _lbn_walk(bound, set(), body)
    for stmt in body or []:
        _lbn_compr_targets(bound, stmt)
    return bound


def global_declared_names(body) -> set:
    """The names `body` declares `global`, i.e. the assignments in it that
    bind a MODULE variable rather than a local of this function.

    `_lbn_walk` collects these into its `global_declared` set precisely so a
    caller can subtract them (see `emit_resolve._locally_bound_names`'s
    `bound - global_declared`, which is what makes Python's scoping rule
    "unless `global NAME` is declared" true for the local set). `bound_name_set`
    above deliberately returns the raw bound set without that subtraction, so
    a caller that needs the declaration set (the class-capture pass asks "is
    this name a local THIS frame owns") reads it from the same walk rather
    than growing a second one.

    No nested `def`/`class` adds to this set (`_lbn_walk` has no arm for those
    nodes): a `global G` inside a nested function is that function's
    declaration, not this one's."""
    declared: set = set()
    _lbn_walk(set(), declared, body)
    return declared


def _lbn_add_count(counts: dict, name) -> None:
    """One store of `name` into a census dict. Explicit membership +
    subscript rather than `.get`: an untyped `.get` miss is a truthy None
    box on the compiled path (the hazard the selfhost divergence doc
    records), and the census walk runs there — its answer feeds a codegen
    seed decision."""
    name = _as_str(name)
    if name in counts:
        counts[name] = counts[name] + 1
    else:
        counts[name] = 1


def _lbn_count_target(counts: dict, t) -> None:
    """Count every leaf name a target binds — the target shapes are
    `_lbn_target_names`' own (IdentExpr / nested Tuple|List / the bare-string
    for-target forms, starred leaves stripped). The question here is
    multiplicity, not membership."""
    for _n in _lbn_target_names(t):
        _lbn_add_count(counts, _n)


def _lbn_count_walk(counts: dict, ineligible: set, nodes, nested) -> None:
    """The COUNTING sibling of `_lbn_walk` — and the only walk allowed to
    differ from it. `_lbn_walk`'s bound set answers "which names does THIS
    function bind"; this walk answers "how many stores touch this name
    anywhere in this function's code, and are they in positions guaranteed
    to execute". Two deliberate differences, both required by the
    single-store analysis (the 2026-12-07 constant-locals fix):

    - It RECURSES into nested FunctionDef bodies. A nested def's store to a
      name this function declares writes the enclosing slot when the name is
      captured (the env-pointer mutation the analysis must see); a nested
      def's own locals over-count against same-named outer names, which is
      the safe direction — a lost seed costs speed, a wrong one is a wrong
      answer. `_lbn_walk` deliberately does NOT recurse here, and this walk
      is a sibling rather than a reuse for exactly that reason.
    - `nested` marks the position: a store inside ANY nested statement body
      (if/else/elif, loop, comptime arm, match case, try body/handler/else/
      finally, with body) or inside a nested def's body may not execute
      before later reads, or may execute a different number of times, so a
      name whose only store sits there is disqualified UNLESS the store is a
      VarDecl — a declaration binds the name where it stands, and an unbound
      read of a never-declared local is the pre-existing semantics either
      way. This is the doc's hole 3 ("a store inside any loop or conditional
      disqualifies ... unless that store IS the declaration"), taken over
      every position whose execution is not straight-line guaranteed.

    Compiled-path rules are `_lbn_walk`'s: module-level hoisted walk (a
    recursive closure mutating captured containers SIGSEGV'd the self-hosted
    dump), explicit accumulators, concrete dict/set, no `.get`."""
    for node in nodes or []:
        if isinstance(node, FunctionDef):
            _lbn_count_walk(counts, ineligible, node.body, True)
        elif isinstance(node, AssignStmt):
            _lbn_count_target(counts, node.target)
            if nested:
                _lbn_mark_ineligible(counts, ineligible, node.target)
        elif isinstance(node, MultiAssignStmt):
            for t in node.targets:
                _lbn_count_target(counts, t)
                if nested:
                    _lbn_mark_ineligible(counts, ineligible, t)
        elif isinstance(node, AugAssignStmt):
            _lbn_count_target(counts, node.target)
            if nested:
                _lbn_mark_ineligible(counts, ineligible, node.target)
        elif isinstance(node, VarDecl):
            # A declaration is eligible at ANY position (the doc's exception:
            # the binding it creates IS the value from here on, and a read
            # of a name whose declaration never ran is an unbound read —
            # the pre-existing semantics, seeded or not).
            _lbn_add_count(counts, node.name)
        elif isinstance(node, DelStmt):
            # `del a` unbinds rather than rebinds, but a deleted name's
            # provenance must not outlive the deletion — count it, so a
            # del anywhere makes the name's census ambiguous. `del d["k"]` /
            # `del obj.attr` rebind no name.
            for t in (node.targets or []):
                if isinstance(t, IdentExpr):
                    _lbn_add_count(counts, t.name)
                    if nested:
                        ineligible.add(_as_str(t.name))
        elif isinstance(node, ForStmt):
            _lbn_count_target(counts, node.target)
            _lbn_mark_ineligible(counts, ineligible, node.target)
            _lbn_count_walk(counts, ineligible, node.body, True)
            if node.else_body:
                _lbn_count_walk(counts, ineligible, node.else_body, True)
        elif isinstance(node, ComptimeForStmt):
            _lbn_count_target(counts, node.target)
            _lbn_mark_ineligible(counts, ineligible, node.target)
            _lbn_count_walk(counts, ineligible, node.body, True)
        elif isinstance(node, WhileStmt):
            _lbn_count_walk(counts, ineligible, node.body, True)
            if node.else_body:
                _lbn_count_walk(counts, ineligible, node.else_body, True)
        elif isinstance(node, IfStmt):
            _lbn_count_walk(counts, ineligible, node.then_body, True)
            if node.else_body:
                _lbn_count_walk(counts, ineligible, node.else_body, True)
            for _c, _b in (node.elifs or []):
                _lbn_count_walk(counts, ineligible, _b, True)
        elif isinstance(node, ComptimeIfStmt):
            _lbn_count_walk(counts, ineligible, node.then_body, True)
            if node.else_body:
                _lbn_count_walk(counts, ineligible, node.else_body, True)
            for _c, _b in (node.elifs or []):
                _lbn_count_walk(counts, ineligible, _b, True)
        elif isinstance(node, MatchStmt):
            for _mc in (node.cases or []):
                _lbn_count_walk(counts, ineligible, _mc.body, True)
            # Patterns are not walked: this tree's match lowering treats a
            # bare name as a comparison against an existing binding, not a
            # PEP 634 capture (the `_lbn_walk` MatchStmt comment).
        elif isinstance(node, TryStmt):
            _lbn_count_walk(counts, ineligible, node.body, True)
            for h in (node.handlers or []):
                _hn = _as_str(h.name)
                if _hn:
                    _lbn_add_count(counts, _hn)
                    ineligible.add(_hn)
                _lbn_count_walk(counts, ineligible, h.body, True)
            if node.else_body:
                _lbn_count_walk(counts, ineligible, node.else_body, True)
            if node.finally_body:
                _lbn_count_walk(counts, ineligible, node.finally_body, True)
        elif isinstance(node, WithStmt):
            for item in (node.items or []):
                _al = item.alias
                if _al is not None:
                    if isinstance(_al, IdentExpr):
                        _lbn_add_count(counts, _al.name)
                        ineligible.add(_al.name)
                    else:
                        _lbn_add_count(counts, _as_str(_al))
                        ineligible.add(_as_str(_al))
            _lbn_count_walk(counts, ineligible, node.body, True)
        # GlobalStmt / NonlocalStmt are declarations, not stores — the
        # stores they authorize are counted where they occur, and
        # over-counting a global-named store disqualifies (the safe
        # direction). LambdaExpr's body is ONE expression (no statement
        # stores live in it; a walrus inside is the final sweep's), and
        # every other node kind (ReturnStmt, ExprStmt, RaiseStmt, struct/
        # class defs — whose bodies bind no local of this function) holds
        # none.


def _lbn_mark_ineligible(counts: dict, ineligible: set, t) -> None:
    """Mark every leaf name a nested-position target binds as disqualified
    (same target shapes `_lbn_count_target` counts)."""
    for _n in _lbn_target_names(t):
        ineligible.add(_as_str(_n))


def single_store_names(body) -> set:
    """The names `body` binds EXACTLY ONCE anywhere in it — counting nested
    function bodies — in a position guaranteed to execute, and which no
    expression position binds: the single-store census (2026-12-07).
    A local that qualifies IS
    its declared value everywhere, so no later store can change it and no
    overflow loop can reach it; arithmetic on it is arithmetic on a
    constant the fw-evidence rules already accept.

    Three accumulators, one answer: `_lbn_count_walk` counts the
    statement-level stores and marks the nested-position ones `ineligible`;
    the final full sweep — the `bound_name_set` pattern — collects the
    expression-position bindings (walrus names, comprehension targets: the
    current-scope leak that makes them real locals) into `expr_bound`. A
    name qualifies iff its count is 1, it is not in `expr_bound`, and it is
    not in `ineligible`. Callers that need the pieces (the codegen seed
    decision, cached per function) get them from this one function; the
    answer is a pure function of the body AST."""
    counts: dict = {}
    ineligible: set = set()
    _lbn_count_walk(counts, ineligible, body, False)
    expr_bound: set = set()
    for _stmt in body or []:
        _lbn_compr_targets(expr_bound, _stmt)
    single: set = set()
    for _n in counts:
        if counts[_n] == 1 and _n not in expr_bound and _n not in ineligible:
            single.add(_n)
    return single
