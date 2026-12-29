# Moved from gimple_exprtypes.py - shared middle-end (mojo/middle).
# Import rewrite performed via AST; original docstring/comments preserved below.
"""Expression/type-inference helper layer for the GIMPLE backend (extracted M3).

Verbatim extraction of the module-level free-function region of
gimple_codegen.py covering AST walking, generator/async shape eligibility,
await/yield ctype inference, simple-expression ctype inference, and
struct/bracket-parameter annotation utilities. Bodies, comments, and
module-level constants are byte-identical to their originals.
"""
from __future__ import annotations
from fire_compiler import _ann_absent, _sms_key
import re
from mojo.middle.types import TypeLattice, _LIBM_FN_RETVALS,_C_RESERVED_FUNCS, _FORCE_RENAME_RESERVED, _split_top_level_commas, _used_idents_node, _elem_name, _CPP_CALLABLE_CTYPE, _CPP_CALLABLE_CTYPE_1ARG, _CPP_CALLABLE_CTYPE_STARARGS, _CPP_CALLABLE_CTYPE_KWARGS, _CPP_CALLABLE_CTYPE_STAR_KW, _FLOAT_TYPES, _SIGNED_INT_TRUE_DIV_TYPES
from mojo.middle.types import is_builtin_method_name
from mojo.middle.types import _base_ctype
import dataclasses
from fire_compiler import is_fstring_literal, for_target_names, AugAssignStmt, MultiAssignStmt, WalrusExpr, VarDecl, WithStmt, TryStmt, IntLiteral, FloatLiteral, StringLiteral, BoolLiteral, IdentExpr, NoneLiteral, BinaryOp, UnaryOp, CompareChain, CallExpr, MemberExpr, SubscriptExpr, SliceExpr, TernaryExpr, LambdaExpr, ListExpr, DictExpr, SetExpr, TupleExpr, Comprehension, FunctionDef, ReturnStmt, YieldExpr, YieldFromExpr, AwaitExpr, _as_str, _as_set, _as_list, _signed_int64, ForStmt, IfStmt, MatchStmt, StructDef, AssignStmt
_WALK_FIELD_NAMES_CACHE: dict[type, tuple] = {}
# Whether a node's CLASS is a dataclass, cached beside the field names for
# the same reason and on the same key. `dataclasses.is_dataclass` is a pure
# function of its argument's type, so the per-class answer is static for the
# life of the process exactly as the field-name tuple is — but it was being
# re-asked on EVERY node visit, which at the 160-module struct chain this
# file's walk utility is profiled on meant 4,207,567 calls costing 1.42s of a
# 23.3s profiled run (6.1%) to re-derive an answer the very next line's
# `_WALK_FIELD_NAMES_CACHE.get(type(node))` had already been keyed on.
# `None` means "not a dataclass"; a tuple means "a dataclass, and these are
# its field names". A class that is not a dataclass has no entry to compute,
# so it is stored as `None` and never re-tested.
_WALK_DATACLASS_CACHE: dict[type, bool] = {}
_WALK_AST_MAX_DEPTH = 900

# ── the `_walk_ast` memo ──────────────────────────────────────────────────────
# The per-class caches above make ONE visit cheaper; they do not make the
# SECOND visit of the same subtree cheaper, and the second visit is the whole
# problem. A consumer re-walks the same tree at every level of an import
# chain: on the 160-module struct chain this bug doc measures, `_walk_ast` is
# entered 164,662 times and `_walk_ast_into` visits 19.5M nodes for an AST
# with ~50k of them, because each of the ~1,000 whole-subtree walks a module
# performs is re-descending statements an earlier one already descended. That
# is the per-level rescan of the cumulative tree this bug exists to kill, and
# it is why the fix belongs HERE rather than in one more consumer: every one
# of them calls this one function.
#
# Keyed on `id(node)` — the identity the Phase-2..4 per-statement caches in
# this compiler already key on. The VALUE holds the node itself: that is
# hazard 2 of the doc's own two, closed by a strong reference rather than by a
# `weakref`. The key is an address, so a freed node's id could otherwise be
# handed to a different node and the memo would answer with the first one's
# nodes — a wrong artifact, silently. Holding the node pins its id for as long
# as the entry lives, so reuse cannot happen while the entry does.
# (`weakref.ref` would also close it at no extra cost, but `weakref` is not in
# the self-host subset this file is compiled by — nothing under `mojo/`
# imports it — so the strong ref is both the available and the
# cheaper-to-reason-about answer. It is not free in memory: the entry keeps
# the subtree's node list alive, which is why `_walk_ast_reset()` drops the
# whole memo at each compile boundary.)
#
# Hazard 1 — a node mutated after it was walked — is closed by
# `_walk_ast_invalidate`, which drops the entry for that node AND every entry
# that could contain it, found by walking the parent edges the walk itself
# records. It is deliberately NOT a global generation counter, and the
# measurement is why: a counter invalidates everything, and this compiler
# mutates a `StructDef`'s field list twice per module, so a counter at every
# mutation site puts back exactly the per-level rescan the memo exists to
# remove — 160-module chain, 250,192 node visits with per-node invalidation
# against 2,848,778 with a counter at every site and 5,405,540 with a counter
# at each module boundary as well (baseline: 19,480,348).
_WALK_AST_MEMO: dict = {}
_WALK_AST_PARENTS: dict = {}
_NO_EDGES: list = []   # the shared, never-mutated default of the `.get` reads on these tables
# A sibling of the walk memo for WHOLE-TREE DERIVED indices: a census or
# table built from walking a statement list, keyed the same way (id of the
# list, the list itself held so the address cannot be reused, e.g.
# `literal_bindings.binding_index`'s binder census). It shares the walk
# memo's two lifecycle points rather than inventing its own: a node mutated
# after the index was built invalidates EVERY entry that contains it through
# the same parent-edge walk (`_walk_ast_invalidate` drops both memos' entries
# in one loop), and the compile boundary drops both. That is exactly the
# safety contract the binder census needs: the import-closure scan re-asks
# "who binds what in module C" once per module per pass per module compiled,
# and without the memo the per-level re-derivation of the cumulative tree is
# what took the `do_imports` compile of a snippet importing `build_config`
# past the sqliteruntime suite's timeout (bugs/MIDDLE_coro_import_compile_
# hangs_on_large_modules).
_WALK_INDEX_MEMO: dict = {}

# How many node-list ELEMENTS the walk memo holds, and the most it is allowed to hold before it is dropped
# whole (see `_walk_ast`). `_WALK_BUILD_DEPTH` is non-zero while a derived index is being built, during
# which the memo must not be dropped (the index's own entry is written after its build returns and is
# found for invalidation only through edges the build's walks recorded).
_WALK_MEMO_ELEMS: list[int] = [0]
_WALK_MEMO_MAX_ELEMS = 6000000
_WALK_BUILD_DEPTH: list[int] = [0]


def _nid(node) -> int:
    """The memo key of `node`: `id(node) * 2 + 1`.

    Not the bare address. The self-hosted runtime classifies a raw integer dict
    key by looking its VALUE up among the live containers (`mojo_dict_key_for`),
    so `memo[id(some_list)]` raised "unhashable type: 'list'" -- the integer
    equalled a registered list's address -- and the compiled compiler died in
    `_walk_ast_invalidate` on the first struct it registered. An address is
    16-aligned, so an odd number can never equal one; doubling keeps distinct
    nodes distinct."""
    return id(node) * 2 + 1



def _walk_ast_invalidate(node) -> None:
    """Drop every memo entry that could contain `node`'s pre-mutation walk.

    The entry for `node` itself is obviously stale, and so is the entry for
    anything that CONTAINS it — a function body whose `for` target was
    rewritten, a module's statement list once one of its statements grew a
    field. The walk records the parent edge of every node it descends
    (`_WALK_AST_PARENTS`, filled at the same time as the entry it belongs to,
    so an entry's contents and the edges that describe them can never
    disagree), and this walks those edges up to their roots.

    Upward, not downward, and that is what keeps it linear: the AST is shared
    by reference across the passes — one statement is an element of `stmts`,
    of `imported_stmts` at every ancestor level, of `all_functions`, of
    `all_structs_for_methods` — so the edges out of a node fan out to all of
    them at once, while the edges into it are the handful of containers that
    existed when it was last walked. Measured on the 160-module chain: two
    invalidations per module, each touching a few hundred keys.

    Cycles are possible in a walked graph (the walk itself is depth-capped,
    so it survives one), hence the `seen` set rather than a plain loop."""
    stack: list = [_nid(node)]
    seen: set = set()
    while stack:
        k: int = stack.pop()
        if k in seen:
            continue
        seen.add(k)
        if k in _WALK_AST_MEMO:
            del _WALK_AST_MEMO[k]
        if k in _WALK_INDEX_MEMO:
            del _WALK_INDEX_MEMO[k]
        par: list = _as_list(_WALK_AST_PARENTS.get(k, []))
        for p in par:
            if p not in seen:
                stack.append(p)


def _walk_ast_reset() -> None:
    """Drop the whole memo at a compile boundary.

    `_run_pipeline` is the single driver behind every public compile entry
    point, and one call there is one independent output artifact — so this
    is both the natural scope for the memo (all of the reuse it exists for is
    within one whole-program compile) and the point at which the previous
    compile's pinned nodes, and the parent edges that keep them findable, are
    released. Without it a process that compiles many modules in sequence
    (`compile_stdlib.py`, the test runners) would retain every AST it ever
    walked."""
    _WALK_AST_MEMO.clear()
    _WALK_INDEX_MEMO.clear()
    _WALK_AST_PARENTS.clear()
    _WALK_MEMO_ELEMS[0] = 0
    # The field-names / dataclass caches are also keyed on node types and
    # retain (type -> tuple/bool) entries for every node type ever walked;
    # drop them at the same compile boundary so they do not accumulate
    # across compiles in a long-running process.
    _WALK_FIELD_NAMES_CACHE.clear()
    _WALK_DATACLASS_CACHE.clear()

def _walk_ast_into(node, out, _depth=0, _from=0):
    """Append to `out` every AST node `_walk_ast(node)` would return, in
    exactly its order — the same pre-order generic walk, minus the
    intermediate per-subtree lists (`result.extend(_walk_ast(child))`
    copied every node once per ancestor level before being discarded).

    Phase 5 (the `_walk_ast` re-scan bug, closed
    ): this is the whole-program walk utility itself, called by
    the struct-field scans, Pass 1.2's self-assign/self-read collectors,
    gen_func, closure/async pre-passes — every consumer of the flat
    node list. A fresh cProfile of Lib/contextlib.py showed ~29s of its
    71.8s cumulative cost inside `dataclasses.is_dataclass` +
    `dataclasses.fields` re-reflection performed for EVERY node visit
    (56.5M + 16.1M calls), plus the extend-churn above. Both are pure
    overhead: a node class's dataclass field set is static for the life
    of the process, so it is computed once per class via the real
    `dataclasses.fields()` (exact semantics — including fields()' own
    ClassVar exclusion — no private-API replication) and cached;
    traversal order/content is byte-identical by construction.

    `_from` is the id of the value this one was reached from, 0 at the root,
    and the ONLY thing it changes is the parent edge it records on the way
    down — the traversal itself is untouched. It is recorded here, inside the
    walk, rather than derived afterwards because a walk is the only thing
    that knows the shape: the memo's entries are exactly these descents, so
    an entry and the edges describing it are written by the same call and
    cannot disagree, and `_walk_ast_invalidate` can then find every entry
    that could contain a mutated node. A container records its edge too (the
    list/tuple branch below, before it returns), because the items of
    `fn.body` are held by the LIST and only the list is held by `fn`."""
    if node is None:
        return
    if _from:
        _nk = _nid(node)
        # Membership, not `.get(_nk, [])`: the default list was allocated on EVERY visit,
        # hit or miss, and a compiled list is never freed.
        if _nk in _WALK_AST_PARENTS:
            # `.get(_nk, _NO_EDGES)`, not `_WALK_AST_PARENTS[_nk]`: compiled, an Int-keyed SUBSCRIPT
            # read formats the key as a decimal in a pooled block and never releases it (the record
            # kept for a later escape re-reads the key text), one leaked block per node per walk
            # (9.3M live in a whole-closure compile). The `.get` read releases it. The default is
            # never mutated: the append below runs only when the list has an element.
            _par: list = _as_list(_WALK_AST_PARENTS.get(_nk, _NO_EDGES))
            if len(_par) == 0:
                _WALK_AST_PARENTS[_nk] = [_from]
            elif _par[-1] != _from:
                # One dict write per descended node, which the memo is what makes
                # affordable: a descent only happens on a cache MISS, so this is
                # once per node per compile and not once per visit.
                _par.append(_from)
        else:
            _WALK_AST_PARENTS[_nk] = [_from]
    if _depth > _WALK_AST_MAX_DEPTH:
        return
    if isinstance(node, list) or isinstance(node, tuple):
        _lk = _nid(node)
        for item in node:
            _walk_ast_into(item, out, _depth + 1, _lk)
        return
    _self_id = _nid(node)
    out.append(node)
    if isinstance(node, type):
        return
    # Dataclass AST nodes are walked FIRST, before the scalar early-return
    # just below. That scalar test (`isinstance(node, str/int/float/bool)`)
    # is lowered for an int64_t-boxed value to a NON-NULL test
    # (`_isinstance_one_type`'s static `_SCALAR_TYPE_MATCH` branch), and
    # every AST node is a pointer boxed as int64_t — so an AST node was
    # mistaken for an int and the walk returned WITHOUT descending into its
    # fields. Measured: `_seed_addressed_locals`'s `_walk_ast(body)` saw 3
    # nodes where the reference sees 64, so `UnsafePointer(to=value)` was
    # never pre-registered and emitted `(uint64_t *)0` (repro:
    # std/test/memory/uninit_check/test_uninit_check_float64_poison). A
    # genuine int/str/float is never a dataclass, so this ordering is safe.
    _nc = type(node)
    _is_dc = _WALK_DATACLASS_CACHE.get(_nc)
    if _is_dc is None:
        _is_dc = dataclasses.is_dataclass(node)
        _WALK_DATACLASS_CACHE[_nc] = _is_dc
    if _is_dc:
        fnames = _WALK_FIELD_NAMES_CACHE.get(_nc)
        if fnames is None:
            _raw = dataclasses.fields(node)
            _names = []
            for _f in _raw:
                _names.append(_f.name if hasattr(_f, 'type') else _f)
            fnames = tuple(_names)
            _WALK_FIELD_NAMES_CACHE[_nc] = fnames
        for fname in fnames:
            _child = getattr(node, fname, None)
            if _child is node:
                continue
            _walk_ast_into(_child, out, _depth + 1, _self_id)
        return
    if isinstance(node, str) or isinstance(node, int) or isinstance(node, float) or isinstance(node, bool) or (node is None):
        return
    return

def _walk_ast(node):
    """Recursively return a list of every AST node (statement or expression)
    reachable from `node`, generically — walks every dataclasses.field of a
    dataclass node and every element of a list/tuple, rather than a
    hand-maintained per-node-type attribute list. Used where struct-field
    inference needs to see *every* `self.x` reference regardless of which
    statement kind it's nested under (elif bodies, try/except handlers,
    finally blocks, match cases, with-bodies, ...) — the previous hand-rolled
    traversals in this file each covered only a handful of body-bearing
    attribute names and silently missed the rest, which is exactly how fields
    assigned only inside e.g. a `try:`/`except:` or `elif:` branch went
    unregistered and produced 'no member named ...' errors from the C
    compiler on the generated struct.

    MEMOIZED (Phase 10 of the same bug doc). This is the whole traversal
    utility every struct-field scan, Pass 1.2's self-assign collector,
    `gen_func` and the closure/async pre-passes share, and on a large
    transitive-import graph it was re-descending the same subtrees once per
    consumer and once per import level — the per-level rescan of the
    cumulative tree, in one place.

    Returning the SAME list to every caller is what makes the memo cheap, and
    it is what the doc's stated blocker objected to: a caller that mutated
    the list would corrupt every later reader. It cannot, and that is now
    checked rather than believed — `test_gimple.py`'s
    `no_walk_ast_caller_mutates_what_it_is_handed` walks every `.py` under
    `mojo/` and `formal/` with `ast` and fails on any call site that binds
    the result whole and then mutates it (`.append`/`.extend`/`.sort`, an
    index store, `+=`, `del`). 67 sites, none of them mutating.

    A one-node result is not memoized: it is a leaf, so there is nothing to
    reuse, and caching it would pin every distinct scalar ever walked."""
    key = _nid(node)
    if key in _WALK_AST_MEMO:
        hit: list = _as_list(_WALK_AST_MEMO.get(key, _NO_EDGES))    # `.get`: see `_walk_ast_into`
        if len(hit) == 2:
            return _as_list(hit[1])
    out = []
    _walk_ast_into(node, out)
    if len(out) > 1:
        _WALK_AST_MEMO[key] = (node, out)
        # Every module of a whole-closure compile walks its own tree and every enclosing statement
        # list, so the memo's node lists hold each node once per enclosing root (measured: 36M
        # elements over 5.5M distinct nodes four minutes in) and, in the self-hosted binary, are
        # never freed. Past the cap the whole memo is dropped, as at a compile boundary: it is only a
        # cache, and the next ask re-walks. Not while a derived index is mid-build.
        _WALK_MEMO_ELEMS[0] = _WALK_MEMO_ELEMS[0] + len(out)
        if _WALK_MEMO_ELEMS[0] > _WALK_MEMO_MAX_ELEMS and _WALK_BUILD_DEPTH[0] == 0:
            _walk_ast_reset()
    return out

def _walk_derived_index(stmts: list, build) -> object:
    """A whole-tree DERIVED index over the statement list `stmts`, memoized
    with the walk memo's own lifecycle.

    `build(stmts)` is called exactly once per (list, mutation): the first
    call builds and pins the answer under `id(stmts)`, and every later call
    for the SAME list object returns that pinned answer without touching the
    tree. The one consumer is the binder census in
    `literal_bindings.binding_index`, and that census is the per-level
    re-ask the memo exists to kill: the import-closure scan calls it once
    per OTHER module in the closure, twice per pass, for EVERY module it
    compiles (`coro._scan_callsite_param_kinds` -> `_module_literal_env`,
    `module_gen`'s call-site evidence passes) — O(N^2) re-derivation of the
    cumulative tree before, one build per module after.

    Safety is inherited, not re-argued. The answer is stale exactly when the
    tree it was built from is mutated, and a mutation is never silent in this
    compiler: every write site calls `_walk_ast_invalidate(<the node it
    wrote>)`, whose parent-edge walk drops every entry that CONTAINS the node
    — including this one, because the walk that `build` ran (a `_walk_ast`)
    recorded the edge from the list down to each node it reached. So a
    mutation inside `stmts` drops the entry at `id(stmts)` and the next call
    rebuilds; `_walk_ast_reset` drops it whole at the compile boundary. The
    entry holds `stmts` itself (a strong reference), so its address cannot be
    handed to a different list while the entry lives — hazard 2, closed the
    same way the walk memo closes it.

    `build` must run a `_walk_ast` over `stmts` before returning, so the
    parent edges that make invalidation findable are recorded in the same
    call that produces the answer — the memo entry is written AFTER `build`
    returns, and a write-site invalidation can only find it through edges the
    walk already recorded."""
    key = _nid(stmts)
    hit: list = _as_list(_WALK_INDEX_MEMO.get(key, _NO_EDGES))
    if len(hit) == 2:
        return hit[1]
    _WALK_BUILD_DEPTH[0] = _WALK_BUILD_DEPTH[0] + 1
    out = build(stmts)
    _WALK_BUILD_DEPTH[0] = _WALK_BUILD_DEPTH[0] - 1
    _WALK_INDEX_MEMO[key] = (stmts, out)
    return out

class _UnsupportedGeneratorShape(Exception):
    """Raised by GimpleGen._gen_cpp_generator_unit (and nothing else) when a
    generator FunctionDef gen_module already flagged as "worth trying" turns
    out to need something outside Milestone B's narrow C++20-coroutine
    allowlist (a statement/expression kind the .cpp emitter doesn't handle,
    a bare `yield` with no value, `return <value>` inside the body, or a
    `yield` whose value type can't be pinned to one consistent int64_t/double
    across every `yield` site). gen_module's pre-pass catches this ONE
    exception type to decide "fall back to the honest whole-module refusal
    for this function" — deliberately narrow (not a bare `except Exception`)
    so a real bug in the emitter still surfaces as a hard failure instead of
    being silently absorbed into "unsupported shape"."""

class _UnsupportedAsyncShape(_UnsupportedGeneratorShape):
    """Raised by GimpleGen._gen_cpp_async_unit (and nothing else) when an
    `async def` FunctionDef gen_module's pre-pass already flagged as "worth
    trying" (see _async_quick_eligible) turns out to need something outside
    this step's deliberately tiny allowlist: any parameter, any `await`, a
    body whose final statement isn't a `return <scalar-expr>`, or a `return`
    value whose type can't be pinned to one scalar (int64_t/double/_Bool).
    Subclasses _UnsupportedGeneratorShape (not a sibling exception) so
    gen_module's single `except _UnsupportedGeneratorShape` catch already
    used by the generator pre-pass loop also correctly catches this one if
    ever reused verbatim for async — see the dedicated async pre-pass loop's
    own catch, immediately below the generator one, for where this is
    actually caught in practice."""

def _is_asyncio_sleep_call(node) -> bool:
    """True iff `node` is the exact call shape `asyncio.sleep(<one
    positional arg, no kwargs>)` — the ONE recognized special-call shape
    Step C's codegen understands, mirroring the textual os.path.*/re.sub-
    style special-call-shape recognition convention `_lower_method_call`
    already uses elsewhere in this file (grep for "Handle os.path.* calls")
    rather than any general "call into a real Python module" mechanism —
    there isn't one for compiled code, and there shouldn't be: real
    `asyncio` doesn't exist at compiled-program runtime, only Step A's
    mojo_async_runtime scheduler does, so this is a deliberately narrow,
    purely textual/structural match on the exact source shape, not a
    resolution of `asyncio` as an actual importable module."""
    return isinstance(node, CallExpr) and isinstance(node.func, MemberExpr) and isinstance(node.func.obj, IdentExpr) and (node.func.obj.name == 'asyncio') and (node.func.member == 'sleep') and (len(node.args) == 1) and (not getattr(node, 'kwargs', None))

def _is_asyncio_sock_recv_call(node) -> bool:
    """True iff `node` is the exact call shape `asyncio.sock_recv(<one
    positional fd expr>)` — Step F's ONE recognized real-socket-I/O call
    shape, chosen after confirming (grep across myinterpreter.py and every
    stdlib test file this project's interpreter/compiled paths already
    cover) that this project has NEVER built any Mojo-level `socket` type or
    module, at either the interpreter or compiled layer — this is genuinely
    new ground, not a port of an existing Mojo-level API. Real Python's
    asyncio exposes this operation as `await loop.sock_recv(sock, nbytes)`
    (the low-level, loop-method API — see asyncio.AbstractEventLoop); this
    textually mirrors that spelling minus two things this step deliberately
    narrows away: the `loop.` receiver indirection (this file's own
    `_is_asyncio_sleep_call` precedent already elides the same kind of
    indirection — real `asyncio.sleep` needs no loop at all, but the
    convention of "textually recognize `asyncio.<op>(...)`, not a real
    resolved-module/method-lookup" is the established one this mirrors) and
    `nbytes` (fixed at exactly 1 byte — the smallest useful real transfer
    that still proves genuine reactor-driven suspension end-to-end; see
    _mojoasync_SockRecvAwaiter's docstring in gen_module for why a fixed
    1-byte transfer, not a real short-read-safe buffered `nbytes` read, is
    this step's deliberately narrow scope). `<fd expr>` is an ordinary
    already-supported scalar (int64_t) expression — a plain int literal or a
    local/param already declared in the coroutine body — exactly like
    `asyncio.sleep`'s own single scalar argument; there is no Mojo-level
    socket TYPE (`socket.socket()`) for it to come from yet, so a raw
    integer fd is this step's whole "socket handle" representation,
    mirroring how a raw fd is exactly what a real POSIX `recv(2)`/`read(2)`
    needs anyway."""
    return isinstance(node, CallExpr) and isinstance(node.func, MemberExpr) and isinstance(node.func.obj, IdentExpr) and (node.func.obj.name == 'asyncio') and (node.func.member == 'sock_recv') and (len(node.args) == 1) and (not getattr(node, 'kwargs', None))

def _async_quick_eligible(fn: FunctionDef, known_async_names=frozenset()) -> bool:
    """Cheap pre-filter before attempting the real _gen_cpp_async_unit
    translation, mirroring _generator_quick_eligible's role exactly: is_async,
    not is_generator (an `async def f(): yield x` async generator is its own
    combined-refusal category, handled entirely separately below). Step B
    required NO `await` anywhere in the body at all (proving the zero-
    suspension-point pipeline end-to-end first); Step C narrowed that rule
    instead of keeping it absolute (every `AwaitExpr` had to be the one
    recognized `asyncio.sleep(<scalar seconds>)` shape — see
    _is_asyncio_sleep_call); Step D narrows it once more: an `AwaitExpr` is
    ALSO eligible when it's a call to another `async def` this same module
    compile has ALREADY successfully compiled to the C++20-coroutine path
    (`known_async_names` — self._async_api's keys at the time of this check,
    passed by gen_module's async pre-pass loop, which runs in module source
    order — see _is_async_call_to_known_fn's docstring for the resulting
    "callee must be defined first" ordering constraint). Step H (the
    create_task/Task/TaskGroup/RaisingTask project) widens this once more:
    params ARE now allowed through this quick filter, mirroring
    _generator_quick_eligible's own identical widening for the exact same
    reason (parameters are simply ordinary by-value C++20 coroutine-frame
    locals — see _gen_cpp_async_unit's docstring for the empirical
    confirmation this is safe for async too, not just generators) — whether
    a given param's TYPE is actually compilable (scalar int64_t/double/_Bool
    only) is decided by _gen_cpp_async_unit itself, the single source of
    truth, not duplicated here. Call-WITH-arguments composition
    (`await inner(x, y)`) is correspondingly also now allowed (see
    _is_async_call_to_known_fn). Awaiting anything else (a socket operation,
    an arbitrary non-async expression) is still out of scope and correctly
    makes the whole function ineligible here, falling back to the honest
    whole-module refusal exactly as an unsupported `await` always has.
    Whether the body's actual STATEMENTS are otherwise compilable (only the
    shared _cpp_stmt/_cpp_expr whitelist, ending in one `return
    <scalar-expr>`) is decided by _gen_cpp_async_unit itself, the single
    source of truth, not duplicated here."""
    if fn.is_generator or not fn.is_async:
        return False
    for n in _walk_ast(fn.body):
        if isinstance(n, AwaitExpr):
            v = n.value
            if _is_asyncio_sleep_call(v):
                continue
            if _is_async_call_to_known_fn(v, known_async_names):
                continue
            if _is_asyncio_sock_recv_call(v):
                continue
            if isinstance(v, CallExpr) and isinstance(v.func, IdentExpr) and (v.func.name in ('create_task', 'create_raising_task')) and (len(v.args) == 1) and (not getattr(v, 'kwargs', None)):
                continue
            if isinstance(v, CallExpr) and isinstance(v.func, SubscriptExpr) and isinstance(v.func.obj, IdentExpr):
                continue
            if isinstance(v, IdentExpr):
                continue
            if isinstance(v, MemberExpr):
                # `await self.c` / `await obj.c`: awaiting a stored
                # handle held in a field -- the dynamic-await shape
                # `_cpx_await_expr`'s non-call branch lowers through
                # the type-erased `_mojoasync_DynAwaiter` (the handle
                # word's producing unit is not statically known here).
                continue
            if isinstance(v, CallExpr) and isinstance(v.func, MemberExpr) and (v.func.member in known_async_names) and (not getattr(v, 'kwargs', None)):
                continue
            if isinstance(v, CallExpr) and isinstance(v.func, MemberExpr) and (v.func.member == 'wait') and (not v.args) and (not getattr(v, 'kwargs', None)):
                continue
            if isinstance(v, CallExpr) and isinstance(v.func, (IdentExpr, MemberExpr)):
                # Allow awaiting a callable value passed with variable arity,
                # e.g. contextlib's _exit_wrapper/callback(*args, **kwds),
                # inner/func(*args, **kwds), or a plain call like
                # `await cb(exc_type, exc, tb)`. The arity/delegation
                # decision is deferred to runtime in _gen_cpp_async_unit
                # and _cpp_try_unpack_call / _cpp_dyn_call_expr.
                # (Bare `await <ident>` was already accepted here.)
                continue
            return False
    return True

def _generator_quick_eligible(fn: FunctionDef) -> bool:
    """Cheap pre-filter before attempting the real (and more expensive)
    _gen_cpp_generator_unit translation: is_generator, not is_async, and
    nothing in the body that this milestone explicitly excludes by design
    (try/except, with — richer generator semantics left for a later
    milestone; see the module docstring on _UnsupportedGeneratorShape for
    the rest of the narrowing, which is enforced by actually attempting the
    translation rather than duplicated here as a second hand-maintained
    checklist). Params ARE allowed through this quick filter as of the
    parameter-support step — whether a given param's TYPE is actually
    compilable (scalar int64_t/double/_Bool only; *args/**kwargs and
    string/pointer params are refused) is decided by
    _gen_cpp_generator_unit itself, the single source of truth, not
    duplicated here.

    `yield from` is ALSO allowed through this quick filter as of the
    yield-from-delegation step — whether a given `yield from` actually
    targets a plain call to another generator this same compile already
    supports (the only delegation shape this step handles; delegating to a
    list/other iterable, to an unsupported-shape generator, or to a call
    qualified by a module/attribute access, are all still refused) is,
    again, decided by _cpp_stmt/_gen_cpp_generator_unit — the single source
    of truth — not duplicated here as a second checklist.

    `try`/`except`/`raise` are ALSO allowed through this quick filter as of
    Milestone D (real C++ exceptions confined to the generator's own .cpp
    translation unit, translated to the existing mojo_exc_type/msg/obj
    global state only at the extern "C" `_resume` boundary — see
    _cpp_try_stmt/_cpp_raise_stmt). `with` is also allowed as of Phase 3,
    implemented via __enter__/__exit__ calls in _cpp_with_stmt."""
    if fn.is_async or not fn.is_generator:
        return False
    return True

def _trailing_default_at(dflts: list, n_params: int, pos: int):
    """Default-arg AST node for call slot `pos` out of `n_params` total
    params, given `dflts` = [(param_name, default_ast), ...] covering ONLY
    the params that HAVE a default (`FunctionDef.param_defaults`'s shape).
    Returns None when that slot has no default — i.e. when the omitted
    argument is genuinely required and the caller must refuse/pad-zero per
    its own convention.

    Shared by every generator-call/consumption padding site (the direct
    `<base>_start` construction paths in gimple_gen_calls/gimple_gen_methods
    and the coroutine-body consumption paths in gimple_cpp_core) so the
    offset arithmetic lives in exactly one place. That offset matters:
    Python guarantees defaults form a TRAILING run, so the first defaulted
    slot is `n_params - len(dflts)` — naive `dflts[pos]` indexing misses
    every time once a leading required param exists (e.g. `def prod(n,
    step=10)` called as `prod(3)`), silently padding the omitted arg with a
    typed zero instead of the declared default — the GIMPLE-side
    BUG-2026-020 family, regressed by the generator-call sites that
    predate it."""
    _first = n_params - len(dflts)
    if dflts and 0 <= pos - _first < len(dflts):
        return dflts[pos - _first][1]
    return None

def _async_gen_quick_eligible(fn: FunctionDef, known_async_names=frozenset()) -> bool:
    """Cheap pre-filter for the final step of the async/await codegen
    project: `async def f(): ... yield ... ...` (is_async AND is_generator
    both true).

    Parameters ARE supported (see bugs/hard/
    CODEGEN_async_gen_params_silent_regression for the full history).
    Phase 7 (commit 1b736d7) first taught `_gen_cpp_async_generator_unit`
    to emit a real parametrized C++ signature, but the ONLY real
    consumption path -- `_cpp_async_for_stmt` (`async for x in f(<args>):`)
    -- was never updated in that same commit to thread call-site arguments
    through, so this gate was temporarily restored to `if fn.params: return
    False` as a safety net (an honest front-door refusal beats letting
    invalid C++ reach g++, or a same-shape correct call get refused via the
    generic whole-module fallback). The follow-up fix landed
    `_cpp_async_for_stmt` support for real positional arguments (threaded
    into `{base}_impl(...)` exactly like the sibling `AwaitExpr`
    async-awaits-async composition call site, PLUS an argument-count
    validation against `api['params']` that sibling site doesn't itself do
    -- see that method's own docstring), so this gate no longer needs to
    exclude `fn.params` at all: any real mismatch between a call site's
    argument count and this generator's own parameter count is now caught
    by `_cpp_async_for_stmt` itself, with a clear, specific
    `_UnsupportedAsyncShape` message, not by refusing every parametrized
    async generator here regardless of how it's actually called. no `yield
    from` (delegation composed with async suspension is genuinely new risk
    this step doesn't take on), `with` still excluded (same reason
    `_generator_quick_eligible` excludes it). Every `await` must be one of
    the same recognized shapes `_async_quick_eligible` already accepts
    (asyncio.sleep, a bare call to an already-compiled plain async
    function, asyncio.sock_recv) -- an async generator awaiting ANOTHER
    async generator is out of scope this step (composed `async for`-of-
    `async for` isn't this step's target shape); try/except/raise ARE
    allowed through (Milestone D's exception machinery, reused verbatim by
    this step's promise -- see `_gen_cpp_async_generator_unit`)."""
    if not (fn.is_async and fn.is_generator):
        return False
    for n in _walk_ast(fn.body):
        if isinstance(n, YieldFromExpr):
            return False
        if isinstance(n, AwaitExpr):
            if _is_asyncio_sleep_call(n.value):
                continue
            if _is_async_call_to_known_fn(n.value, known_async_names):
                continue
            if _is_asyncio_sock_recv_call(n.value):
                continue
            if isinstance(n.value, (IdentExpr, MemberExpr)):
                # `await c` / `await self.c` inside an async generator:
                # the same stored-handle dynamic await plain async
                # functions use (see _async_quick_eligible).
                continue
            return False
    return True

def async_method_key(struct_name: str, method_name: str) -> str:
    """The `_async_api` key a compiled struct's `async def` METHOD is
    registered under: `<Struct>.<method>`. A dot cannot occur in a Mojo
    identifier, so a qualified key can never collide with a top-level
    function's bare name, and two classes that each define `m` get two
    keys (and two units, `_mojoasync_<Struct>_<m>`) instead of one slot
    that the second definition silently overwrites. Written by module_gen's
    async pass 2, read by `resolve_async_method_api` and cpp_core's await
    arm -- the one place the spelling lives."""
    return f"{struct_name}.{method_name}"

def async_callee_first_order(items: list) -> list:
    """Reorder `(key, FunctionDef)` pairs so every async callee is lowered
    before the async function that awaits it.

    Module_gen's async pass 2 registers each compiled unit in `_async_api`
    as it goes, and an `await <call>` / `await <recv>.<method>(...)` site
    resolves only against units already registered (the callee's typed
    awaiter/impl must exist earlier in the TU). Pass 2 used to visit the
    functions in plain name order, so `__aexit__` (which sorts before
    `athrow`) was lowered before `Gen.athrow` existed and its
    `await self.gen.athrow(...)` was refused as an unsupported shape.

    The input order is kept wherever no dependency forces a change (a
    depth-first post-order over the input sequence), so output is
    deterministic. Dependencies are over-approximated by callee NAME: any
    call target `f(...)` or `x.f(...)` in a body counts as a dependency on
    every pending item named `f`. That can only reorder, never drop or
    duplicate an item, and an extra edge between two same-named units is
    harmless. A cycle (mutual recursion) is broken at the back edge, which
    is the same position the unordered walk would have used."""
    by_name: dict[str, list[int]] = {}
    for _idx, (_key, _fn) in enumerate(items):
        by_name.setdefault(str(getattr(_fn, 'name', '')), []).append(_idx)
    deps: list[list[int]] = []
    for _idx, (_key, _fn) in enumerate(items):
        _called: set[str] = set()
        for _n in _walk_ast(getattr(_fn, 'body', None) or []):
            if isinstance(_n, CallExpr):
                if isinstance(_n.func, IdentExpr):
                    _called.add(str(_n.func.name))
                elif isinstance(_n.func, MemberExpr):
                    _called.add(str(_n.func.member))
        deps.append(sorted({_j for _nm in _called for _j in by_name.get(_nm, ())
                            if _j != _idx}))
    _state = [0] * len(items)  # 0 unvisited, 1 on the stack, 2 emitted
    _order: list = []

    def _visit(_i: int) -> None:
        if _state[_i]:
            return
        _state[_i] = 1
        for _j in deps[_i]:
            _visit(_j)
        _state[_i] = 2
        _order.append(items[_i])

    for _i in range(len(items)):
        _visit(_i)
    return _order


def resolve_async_method_api(async_api: dict, method_name: str, recv_ctype: str | None) -> dict | None:
    """The `_async_api` entry an `await <recv>.<method>(...)` dispatches to,
    or None (the caller refuses the shape, it never guesses).

    - Receiver's static type is a struct pointer (`A *`): only that struct's
      own `<A>.<method>` entry can answer. A miss is None, NOT the entry of
      some other class's `async def` of the same name -- that is the
      wrong-unit dispatch this key scheme exists to prevent. A non-pointer
      type (an int, a str...) can never be a struct method receiver, and its
      `<T>.<method>` key cannot be registered, so it misses the same way.
    - Receiver type unknown (None): answer only when exactly one registered
      method unit carries that name, however many keys alias it (an
      inherited method is registered under every subclass's key and is still
      one unit). Two different units share the name -> None, which the
      caller reports as an unsupported shape instead of emitting either.
    """
    if recv_ctype is not None:
        if not TypeLattice.ends_in_star(recv_ctype):
            return None
        return async_api.get(async_method_key(_base_ctype(recv_ctype), method_name))
    suffix = '.' + method_name
    units = {id(v): v for k, v in async_api.items() if k.endswith(suffix)}
    return next(iter(units.values())) if len(units) == 1 else None

def _await_call_ctype(e: 'AwaitExpr', async_api: dict | None, closure_api: dict | None=None,
                      known: dict | None=None, recv_ctype: str | None=None) -> str | None:
    """Resolves `await <call>`'s contributed scalar type when `<call>` is a
    bare, no-argument call to ANOTHER async function this same module
    compile has already itself lowered to the C++20-coroutine path
    (`async_api`, threaded from self._async_api) — Step D (async-awaits-
    async composition). Mirrors _yield_from_delegate_ctype's identical role
    for `yield from <call>` exactly (same "resolve via the sibling API
    dict, None if unresolvable" shape), not a fresh pattern. `await
    asyncio.sleep(...)` deliberately is NOT resolved here — it contributes
    no value (real Python: None) and is only ever reachable as a bare
    statement via GimpleGen._cpp_stmt's own AwaitExpr case, never as a
    value-producing sub-expression — so a caller that reaches this helper
    with a sleep-shaped `e.value` still correctly falls through to None
    (unsupported) below, exactly like any other unresolvable shape.

    `known` (the unit's declared name -> ctype map, threaded by
    _infer_simple_expr_ctype) widens this one more shape: `await <call>`
    through a WORD-typed callable PARAMETER/local whose callee is NOT a
    compiled async function this module knows. That dynamic call lowers
    through the generic `_mojoasync_DynAwaiter` (see _cpx_await_expr's
    parameter-callee fallback), whose `await_resume` yields ONE int64_t
    word, so the awaited value contributes int64_t exactly like the
    stored-handle shapes below. Real shape: Lib/contextlib.py's
    `return await func(*args, **kwds)` in AsyncContextDecorator's `inner`.
    A callee that is not such a word stays None — the honest refusal."""
    call = e.value
    if _is_asyncio_sock_recv_call(call):
        return 'int64_t'
    # `await anext(g)`: an async generator VALUE's yielded word (only int64_t
    # yields have one -- see _gen_cpp_async_generator_unit's agen_word gate).
    if (isinstance(call, CallExpr) and isinstance(call.func, IdentExpr)
            and call.func.name == 'anext' and len(call.args) == 1
            and not getattr(call, 'kwargs', None)):
        return 'int64_t'
    if isinstance(call, IdentExpr):
        return 'int64_t'
    if isinstance(call, MemberExpr):
        # `await self.c` / `await obj.c` -- a stored handle awaited
        # through the type-erased dynamic awaiter, which returns one
        # int64_t word (see `_cpx_await_expr`'s non-call branch).
        return 'int64_t'
    if isinstance(call, CallExpr) and isinstance(call.func, MemberExpr) and (call.func.member == 'wait') and (not call.args) and (not getattr(call, 'kwargs', None)):
        return 'int64_t'
    # `await g.athrow(exc)`: the next yielded word of the async generator
    # VALUE (only int64_t yields have one -- the same gate as `anext` above).
    if isinstance(call, CallExpr) and isinstance(call.func, MemberExpr) and (call.func.member == 'athrow') and (len(call.args) == 1) and (not getattr(call, 'kwargs', None)):
        return 'int64_t'
    if isinstance(call, CallExpr) and isinstance(call.func, IdentExpr) and (call.func.name in ('create_task', 'create_raising_task')) and (len(call.args) == 1) and (not getattr(call, 'kwargs', None)):
        call = call.args[0]
    if not isinstance(call, CallExpr):
        return None
    if getattr(call, 'kwargs', None):
        return None
    if isinstance(call.func, IdentExpr):
        api = async_api.get(call.func.name) if async_api is not None else None
        if api is not None:
            return api.get('value_ctype')
        # A word-typed callable parameter/local -- a DYNAMIC awaitable call,
        # not a compiled async function this module knows by name. The
        # lowering drives it through the generic `_mojoasync_DynAwaiter`
        # (see _cpx_await_expr's parameter-callee fallback), whose
        # `await_resume` yields ONE int64_t word, so the awaited value
        # contributes int64_t exactly like the stored-handle shapes above.
        # `known` is the same name -> ctype map `_cpp_dyn_call_expr`'s gate
        # reads (`gen._cpp_declared`); a word/cstr entry is that gate's
        # word test. When the callee is not such a word (truly unknown), this
        # stays None and the honest refusal stands -- and if the emission side
        # does not in fact produce a DynAwaiter for it, that emission refuses
        # first (body lowering runs before this value-ctype walk), so the
        # looser inference here can never yield a wrong-but-compiled module.
        if known is not None and TypeLattice.is_word_or_cstr(known.get(call.func.name)):
            return 'int64_t'
        return None
    # Step J: `await <recv>.<method>(...)` -- a compiled async METHOD, resolved
    # through its receiver's static type exactly as _cpx_await_expr's
    # MemberExpr arm resolves it (see resolve_async_method_api).
    if isinstance(call.func, MemberExpr) and (async_api is not None):
        api = resolve_async_method_api(async_api, call.func.member, recv_ctype)
        return api.get('value_ctype') if api else None
    if isinstance(call.func, SubscriptExpr) and isinstance(call.func.obj, IdentExpr) and (closure_api is not None):
        api = closure_api.get(call.func.obj.name)
        if api is None or not api.get('comptime_params'):
            return None
        idx = call.func.index
        elems = idx.elements if isinstance(idx, TupleExpr) else [idx]
        if len(elems) != len(api['comptime_params']):
            return None
        return api.get('value_ctype')
    return None

def _is_async_call_to_known_fn(node, known_async_names) -> bool:
    """True iff `node` is a call `g(...)` where `g` names ANOTHER `async
    def` this same module compile has already successfully lowered to the
    C++20-coroutine path (registered by name in `known_async_names` —
    self._async_api's keys at the time this is checked, threaded through by
    both _async_quick_eligible's caller and GimpleGen._cpp_expr's own
    AwaitExpr case). This makes async-awaits-async composition source-
    order-dependent: the callee must be DEFINED (and have already compiled
    successfully) before the caller in the module's own top-level statement
    order — gen_module's single forward pass over `stmts` (see the Step B/C
    compile-attempt loop this reuses verbatim) never builds a two-pass/
    topological ordering, so a forward reference (caller textually before
    its not-yet-registered callee) correctly falls back to the honest
    whole-module refusal, exactly like any other not-yet-supported shape,
    instead of ever emitting a dangling/forward C++ type reference.

    Step H (create_task/Task/TaskGroup/RaisingTask project) widens this
    from Step D's original argument-LESS-only shape to allow real
    positional arguments (`await inner(x, y)`) — the callee's own
    parameters are now compiled as ordinary C++20 coroutine-frame locals
    (see _gen_cpp_async_unit's Step H parameter-support addition), so the
    caller just needs to pass the same argument expressions through to
    `{callee_base}_impl(...)` at the composition call site (see
    GimpleGen._cpp_expr's AwaitExpr case). Keyword arguments are still
    refused here (this codegen's scalar-arg call convention throughout this
    file is positional-only; no keyword-arg support exists for ANY call
    shape here, not just this one)."""
    return isinstance(node, CallExpr) and isinstance(node.func, IdentExpr) and (node.func.name in known_async_names) and (not getattr(node, 'kwargs', None))

def _local_literal_ctype(value) -> str | None:
    """The REAL declared C type `_gen_stmt_VarDecl` gives an unannotated
    `var name = <value>` whose `value` is a bare literal -- mirrors
    `GimpleGen._lower_IntLiteral`/`_lower_FloatLiteral`/`_lower_BoolLiteral`'s
    own exact rules (a SMALL int literal lowers to plain C `int`, NOT
    `int64_t` -- unlike this file's other two "guess a scalar type"
    estimators, `_quick_type`/`_infer_simple_expr_ctype`, which both assume
    `int64_t` for any integer literal and disagree with the real lowering)
    rather than reusing either of those broader, already-established-
    elsewhere estimators and risking the same disagreement `_enclosing_
    scope_with_locals`'s own docstring describes hitting the hard way.
    Deliberately narrow: only the three literal kinds `_gen_stmt_VarDecl`
    actually special-cases via a bare lowered literal are recognized here;
    anything else returns None (not a guess)."""
    if isinstance(value, IntLiteral):
        value64 = _signed_int64(value.value)
        return 'int' if -0x80000000 <= value64 <= 0x7FFFFFFF else 'int64_t'
    if isinstance(value, FloatLiteral):
        return 'double'
    if isinstance(value, BoolLiteral):
        return '_Bool'
    return None

def _receiver_ctypes(gen, node) -> list:
    """Every C type this backend has RECORDED for the receiver expression
    `node`, most authoritative first. For a bare name these are the four
    places a name's type can live, and they genuinely disagree in coverage:

    - `_quick_type` reads `var_types`, which covers a local and a parameter
      but NOT a module-level GLOBAL (`b = Box(True, 5)` at module scope has no
      `var_types` entry, so `_quick_type` answers the `int64_t` default);
    - `_global_var_types` is where a module-level name's own declaration is
      recorded;
    - `_param_struct_types` is where a parameter's struct identity is kept when
      the C signature had to ABI-box it to a scalar and `_quick_type` can only
      see the box;
    - `_actual_types` is where a value's real type is recorded after it was
      stored into an `int64_t` slot.

    An EMPTY list is the honest answer for an expression none of them describes,
    and every caller treats it as "cannot tell" rather than guessing — which is
    why the answer here is a LIST and not a single winner: a field lookup
    keyed on the struct name can accept any of them, and a wrong winner would
    silently answer about the wrong struct."""
    if isinstance(node, IdentExpr):
        out = []
        try:
            out.append(gen._quick_type(node))
        except Exception:
            pass
        _gvt = getattr(gen, '_global_var_types', None) or {}
        if node.name in _gvt:
            out.append(_gvt[node.name])
        _pst = getattr(gen, '_param_struct_types', None) or {}
        if node.name in _pst:
            out.append(f'{_as_str(_pst[node.name])} *')
        _at = getattr(gen, '_actual_types', None) or {}
        if node.name in _at:
            out.append(_at[node.name])
        return out
    try:
        return [gen._quick_type(node)]
    except Exception:
        return []


def record_bool_params(gen, node) -> None:
    """Record which of the function being lowered has a `bool`-annotated
    PARAMETER, keyed by `gen.current_func_name`.

    Called from the two sites in `emit_funcs.py` that set `current_func_name`
    with the `FunctionDef` in hand — the free-function path (`node.name`) and
    the struct-method path (`<Struct>_<method><overload>`) — because those are
    the only places where the annotation text and the emitted function name are
    both available. `_signature_ctypes` was the alternative chokepoint, but it
    is only reached for a varargs signature on the body-lowering path (the
    unconditional `func_param_types[...] = _signature_ctypes(...)` writes are
    in later pre-passes and in prototype emission), so it would have missed
    every ordinary signature.

    The key is `current_func_name` verbatim rather than a name derived here,
    so the reader cannot disagree with the writer about what a method's key is.

    `*args` / `**kwargs` are skipped: they are packed into a `MojoList *` /
    `MojoDict *` and have no per-element annotation to honour, so claiming
    them would be a claim about nothing.
    """
    _tbl = getattr(gen, '_bool_param_names', None)
    if _tbl is None:
        _tbl = {}
        gen._bool_param_names = _tbl
    _key = _as_str(getattr(gen, 'current_func_name', '') or '')
    if not _key:
        return
    _names = _tbl.get(_key)
    if _names is None:
        _names = set()
        _tbl[_key] = _names
    # Indexed, and never `isinstance(_p, list)`: a param element is a
    # (name, annotation) TUPLE under CPython, so a list test is False for
    # every one of them and the whole table stays empty. Self-hosted, the
    # documented shape is a 2-slot list, which is why the codebase indexes.
    _params = getattr(node, 'params', None) or []
    for _pi in range(len(_params)):
        _p = _params[_pi]
        _pn = _as_str(_p[0])
        if not _pn or _pn.startswith('*'):
            continue
        if not _ann_absent(_p[1]) and TypeLattice.is_cpp_bool(_as_str(_p[1]).strip()):
            _names.add(_pn)
            continue
        # An UNANNOTATED parameter whose DEFAULT is a bool literal
        # (`def configure(..., verbose=False)`) is bool-valued for the same
        # reason and with the same evidence: the default IS a Python bool, so
        # every value bound to it comes from a `True`/`False` argument (or
        # that default). Without this `print(verbose)` formatted the C `int`
        # as `0` where CPython prints `False` (params/30).
        _dfl = (getattr(node, 'param_defaults', None) or {}).get(_pn)
        if isinstance(_dfl, BoolLiteral):
            _names.add(_pn)


def bool_param_in_scope(gen, name: str) -> bool:
    """Is `name` a `bool`-annotated parameter of the function being lowered?
    See `record_bool_params` for how the table is written.

    The trailing-digit strip is the one wrinkle: an OVERLOADED method's
    `current_func_name` carries its overload id (`Box_report2`) while the
    annotation is per-declaration, and `Box_report` is the key that names it.
    Stripping the digit run recovers that key; without it an overloaded
    method's bool parameters simply fall back to today's answer, which is the
    safe direction.
    """
    _tbl = getattr(gen, '_bool_param_names', None)
    if not _tbl or not name:
        return False
    _cf = _as_str(getattr(gen, 'current_func_name', '') or '')
    _names = _tbl.get(_cf)
    if _names is not None and name in _names:
        return True
    _base = _cf
    while _base and _base[-1].isdigit():
        _base = _base[:-1]
    if _base != _cf:
        _names = _tbl.get(_base)
        if _names is not None and name in _names:
            return True
    return False


def bool_default_param_in_scope(gen, name: str) -> bool:
    """Is `name` a parameter of the function being lowered whose DECLARED
    DEFAULT is a bool literal (`def configure(*, verbose=False)`)?

    The fourth source of bool evidence, beside the `bool` annotation
    (`bool_param_in_scope`), a field's annotation and a recorded local. A
    parameter is the one binding whose value the codegen may never see: an
    omitted argument is padded with the declared default, and when that
    default is `False` the value IS a Python bool — but the parameter's C slot
    is the plain `int64_t` word (defaults are not type evidence for
    `_param_ctype`'s bool case, because a call site may pass an int), so
    `print(verbose)` printed `0` where CPython prints `False` (params/30).

    Only an UNANNOTATED parameter is asked: an annotation is stronger evidence
    and `bool_param_in_scope` already answers it, and a parameter annotated
    `Int` beside a `False` default is genuinely an int.

    The function is resolved through `_analysis_funcs`, the same
    plain-uniquely-named-def table the return-type proofs use, so an overload
    set or a method simply answers False and keeps its previous formatting.
    """
    _cf = _as_str(getattr(gen, 'current_func_name', '') or '')
    if not _cf or not name:
        return False
    _fd = (getattr(gen, '_analysis_funcs', None) or {}).get(_cf)
    if _fd is None:
        return False
    _dflts = getattr(_fd, 'param_defaults', None) or {}
    _d = _dflts.get(name)
    if not isinstance(_d, BoolLiteral):
        return False
    for _p in (getattr(_fd, 'params', None) or []):
        if isinstance(_p, (tuple, list)) and len(_p) > 1 and _as_str(_p[0]) == name:
            return _ann_absent(_p[1])
    return False


def is_none_literal_expr(e) -> bool:
    """Is this AST expression the literal `None`?

    The parser spells `None` as a bare `IdentExpr('None')`; a `NoneLiteral`
    node is accepted too (fire_compiler defines it, and a producer that builds
    one must not be missed). This is the one definition: the GIR backend's
    list-literal slot kinds (`emit_exprs`), its node predicate (`emit_infra`),
    and the resolver's literal-shape checks (`resolve_shared`) all import it.
    """
    return isinstance(e, NoneLiteral) or (
        isinstance(e, IdentExpr) and TypeLattice.is_none_type(_as_str(e.name)))


def is_python_bool_expr(gen, node) -> bool:
    """Does this AST expression hold a Python `bool` VALUE, as distinct from a
    plain int?

    A bool's C type is a plain `int` in this backend — `BoolLiteral` lowers to
    `int`, and `any`/`all`/`isinstance` return a C `int` on purpose — so every
    consumer that has to CHOOSE between the int formatting and the bool one
    (`1`/`0` vs `True`/`False`) has to look at the expression instead, and a
    bare NAME has nothing left to look at: `b = True` gives `b` an `int`
    lowered type. Those names are recorded in `gen._bool_valued` by
    `_record_bool_valued` (emit_stmts.py) for exactly this purpose.

    A FIELD read is the other shape with nothing left to look at, and for the
    same reason: `_TYPE_MAP` maps `'bool'` to `'int'` (deliberately — see
    `struct_bool_fields`' own docstring), so a `flag: bool` field's lowered
    type is an ordinary integer and `gen._quick_type` cannot tell it from an
    `int` field. `gen.struct_bool_fields` already records which fields carry a
    `bool` annotation (module_gen.py populates it where the annotation is still
    readable — the struct-field scan for a class-body declaration, and
    `_gmi_collect_self_assigns` for the `self.flag = flag` shape that carries
    the annotation on the `__init__` PARAMETER — and the reflection repr
    consults it) so this is the SAME evidence the struct's own
    `_mojo_repr_<Sn>` uses, read here instead of re-derived. Without this arm
    every spelling of a bool field printed `1`/`0` — `print(b.flag)`,
    `repr(b.flag)`, `f'{b.flag}'`, `'%r' % (b.flag,)`, `{'k': b.flag}` and
    `[b.flag]` — while the same value compared (`b.flag == True`) was right,
    because the comparison produces its own `_Bool`.

    A `bool`-annotated PARAMETER is the third shape, and the hardest of the
    three to key. `'bool'` resolves to `'int'` and `'int'` to `'int64_t'`, so
    a bool param IS distinguishable from an int param in `func_param_types` —
    but NOT from a small integer LITERAL's own lowering, which is also a plain
    C `int` (see `_local_literal_ctype`'s docstring). Keying off `'int'` would
    be a guess that turns `x = 5; print(x)` into `True`. So the annotation is
    captured where it is still readable — `record_bool_params`, called from
    the two places that set `gen.current_func_name` with the `FunctionDef` in
    hand — and read back per function by `bool_param_in_scope`.

    One predicate, so `print`, a dict store and a list literal cannot disagree
    about the same value — which they did: `print(b)` formatted as True/False
    while `{'k': b}` stored a value the dict repr then rendered as `1`.

    Best-effort by contract: a node nothing can type simply answers False,
    which is the pre-existing behaviour of every caller."""
    # `and`/`or` return one of their OPERANDS, not a bool. When only one
    # operand is bool-valued, the result can be a string/None/list, and
    # formatting it as a bool printed the pointer's truthiness ("True")
    # instead of the selected value (`off or 'fallback'` -> "fallback").
    _op = getattr(node, 'op', None)
    if _op in ('and', 'or') and hasattr(node, 'left') and hasattr(node, 'right'):
        return (is_python_bool_expr(gen, node.left)
                and is_python_bool_expr(gen, node.right))
    if isinstance(node, BoolLiteral):
        return True
    if isinstance(node, IdentExpr) and _name_set_has(getattr(gen, '_bool_valued', None), node.name):
        return True
    if isinstance(node, IdentExpr) and bool_param_in_scope(gen, _as_str(node.name)):
        return True
    if isinstance(node, IdentExpr) and bool_default_param_in_scope(gen, _as_str(node.name)):
        # `def f(*, verbose=False)` + `print(verbose)`: the padded default IS
        # a bool, though the parameter's slot is a plain word. See the
        # predicate's own docstring.
        return True
    # A bare-imported module global whose defining value is a Python bool
    # (`from helper import FLAG` with `FLAG = True`). Its accessor is a C
    # `int`, so the bool-ness is recorded beside it. A same-named LOCAL
    # shadows the import exactly as `_lower_IdentExpr` decides, so the local
    # wins here too.
    if (isinstance(node, IdentExpr)
            and _as_str(node.name) in getattr(gen, '_imported_global_bool', ())
            and _as_str(node.name) not in getattr(gen, 'var_types', {})):
        return True
    # A module-alias-qualified global whose defining value is a Python bool
    # (`import helper as h`, `h.FLAG` with `FLAG = True`): the same accessor
    # and the same bool-ness record as the bare `from` spelling above, keyed
    # by the alias. A local of the same name shadows the alias, as it does
    # in `_lower_MemberExpr`.
    if (isinstance(node, MemberExpr) and isinstance(node.obj, IdentExpr)
            and (_as_str(node.obj.name), _as_str(node.member))
            in getattr(gen, '_imported_alias_global_bool', ())
            and _as_str(node.obj.name) not in getattr(gen, 'var_types', {})):
        return True
    # An own-module global whose module-level defining value is a Python bool
    # (`g = False` read inside a function): the field is a C `int` (same
    # `_TYPE_MAP` reason as the imported arms above), so the bool-ness rides
    # in `_own_global_bool` -- seeded by the module-level binding scan
    # (`module_gen._gmp_seed_own_global_bools`) BEFORE any function body is
    # lowered, because function bodies emit before `_toplevel` lowers the
    # toplevel store that would otherwise record the name in `_bool_valued`
    # (the defect: a bare `print(g)` in a function printed 0/1 while the
    # toplevel print said True/False).
    # The shadow gate is the one `bare_global_read_plan` decides a bare read
    # by: a same-named LOCAL (in `var_types`, not `global`-declared) shadows
    # the global exactly as `_lower_IdentExpr` decides, so the local wins
    # here too -- but a `global`-declared name does NOT: `_gen_stmt_GlobalStmt`
    # seeds `var_types` for type inference while the read path checks
    # `_func_declared_globals` FIRST, so `def f(): global g; print(g)` is a
    # global read and must see the record.
    if (isinstance(node, IdentExpr)
            and _name_set_has(getattr(gen, '_own_global_bool', None), node.name)
            and (_name_set_has(getattr(gen, '_func_declared_globals', None),
                               node.name)
                 or _as_str(node.name) not in getattr(gen, 'var_types', {}))):
        return True
    if isinstance(node, MemberExpr):
        return _is_python_bool_field(gen, node)
    if isinstance(node, CallExpr):
        # `bool(x)` IS a Python bool value, whatever x is: `print(bool(-1))`
        # must say `True`, not the integer 1 the C `int` result otherwise
        # prints as (params/33's `bool(get_count(3))`). The builtin is
        # checked before the recorded-return arm below because its own
        # symbol returns the plain `int` this predicate exists to see
        # through; a module that shadows the name with its own `def bool`
        # keeps whatever that definition's return says.
        if (isinstance(node.func, IdentExpr)
                and TypeLattice.is_cpp_bool(_as_str(node.func.name))
                and not gen._locally_binds_name('bool')
                and 'bool' not in getattr(gen, 'imported_symbols', ())):
            return True
        # The read of a boxed (nested-def captured) local: `__mojo_box_get_i64(n)`
        # holds the bool iff `n` was bound to one (`_record_bool_valued` looks
        # through the `__mojo_box_new_i64(...)` of the first binding).
        if (isinstance(node.func, IdentExpr) and _as_str(node.func.name) == '__mojo_box_get_i64'
                and len(node.args) == 1 and isinstance(node.args[0], IdentExpr)
                and _name_set_has(getattr(gen, '_bool_valued', None), node.args[0].name)):
            return True
        # A call to a plain function whose return type is `_Bool`
        # (`def is_pos(n): return n > 0`): its result is a bool VALUE, so
        # `[is_pos(1)]`, `{'k': is_pos(3)}` and `(True, is_pos(0))` print
        # True/False, not 1/0. A name with several same-named definitions has
        # no single return type to read, so it is left alone.
        if isinstance(node.func, IdentExpr):
            _fname = _as_str(node.func.name)
            _ov = (getattr(gen, '_local_def_overloads', None) or {}).get(_fname)
            if (not (_ov and len(_ov) >= 2)
                    and TypeLattice.is_bool(_as_str(gen.func_return_types.get(_fname, '')))):
                return True
        return _is_python_bool_method(gen, node)
    try:
        return TypeLattice.is_bool(gen._quick_type(node))
    except Exception:
        return False


def _name_set_has(names, member) -> bool:
    """`member in names` for a registry value that is a SET of names (or absent).
    The inline `member in (names or ())` was compiled as a LIST membership test
    over the set's header on the self-hosted path -- `mojo_list_contains_str`
    strcmp'ing slot words (0xffffffff) -- so every `print` of an int field
    crashed the binary."""
    if not names:
        return False
    return _as_str(member) in _as_set(names)


def _is_python_bool_field(gen, node) -> bool:
    """Is this `x.f` / `self.f` a struct field whose ANNOTATION says `bool`?

    The fourth source `is_python_bool_expr` consults, and the one that
    cannot be a ctype test. `_TYPE_MAP` maps `'bool'` to `'int'`, so
    `_resolve_type('bool')` returns `'int'` and a `bool`-annotated field
    occupies an ordinary integer slot: the field read lowers to `int`, the
    struct declares `int flag`, and every `_Bool` arm downstream has
    nothing to fire on. The bool-ness is destroyed before any chokepoint
    could look at it, which is why `struct_bool_fields` exists — the
    annotation is recorded while the StructDef is still readable (the
    struct's own generated `__repr__` has consulted that table all along,
    so `print(b)` said `flag=True` while `print(b.flag)` said `1`).

    Resolving the RECEIVER's struct is the whole job, and there are two
    spellings: `self.f` inside the struct's own method, where the current
    struct is the answer, and `b.f` everywhere else, where the receiver is an
    ordinary expression whose type has to be ASKED FOR -- through
    `_receiver_ctypes`, which is the one place that knows a name's type can
    live in four tables that genuinely disagree in coverage. Calling
    `gen._quick_type` here instead answered `int64_t` for a module-scope
    `b = Box(True, 5)`, because `_quick_type` reads `var_types`, which has no
    entry for a module-level GLOBAL: every spelling of `b.flag` printed
    `1`/`0` at module scope while the same field inside a function printed
    `True`/`False`. `_receiver_ctypes` answers with a LIST of every type the
    backend has RECORDED for the name, so a spelling it cannot type at all
    (a call result, a subscript) matches nothing and this answers False --
    the pre-existing behaviour of every caller of the shared predicate.
    """
    _member = getattr(node, 'member', None)
    if not _member:
        return False
    _bf = getattr(gen, 'struct_bool_fields', None)
    if not _bf:
        return False
    _recv = getattr(node, 'obj', None)
    if isinstance(_recv, IdentExpr) and _recv.name == 'self':
        _sn = getattr(gen, '_current_struct_name', None)
        if _sn and _name_set_has(_bf.get(_sn), _member):
            return True
    for _rt in _receiver_ctypes(gen, _recv):
        if not _rt or not TypeLattice.ends_in_star(_rt):
            continue
        _rsn = _struct_name_of(_rt)
        if _rsn and _name_set_has(_bf.get(_rsn), _member):
            return True
    return False


def _is_python_bool_method(gen, node) -> bool:
    """Is this `x.m(...)` a method of a struct that RETURNS a `bool` field?

    The fifth source `is_python_bool_expr` consults, and the shape most real
    code uses: `def get(self): return self.flag`. The method's C return type
    is inferred from its body, the body is a read of an `int` field, so the
    inference lands on `int64_t` exactly as the direct read does — and
    `print(b.get())` printed `1` where CPython prints `True`.

    Note that `b.get() == True` was ALREADY right, because the comparison
    produces a `_Bool`; a test that only checked the equality would pass
    while every printing spelling was wrong, which is the same trap
    `CODEGEN_repr_of_a_bool_prints_1` documents for print vs repr.

    `struct_bool_methods` records only methods whose EVERY `return` hands
    back a bool field (see module_gen.py's second per-method loop), so a
    method that merely reads one is not claimed. The receiver is resolved
    through `_receiver_ctypes` for the same reason the field case is — a
    LIST, so `b.get()` at module scope and the identical call inside a
    `def` cannot disagree. As with the field case, the answer is
    deliberately NOT a `_Bool` return type: that would make `b.get() + 1` a
    GIMPLE operand-type error, which is the reason the real fix (this
    document's option A, `_TYPE_MAP['bool'] = '_Bool'`) needs the full gate
    and its own session.

    Also covers a method whose REGISTERED return type is `_Bool` (a body
    returning a comparison), for both a typed receiver and an erased word
    receiver: `_method_registered_return` resolves the owner's registered
    return, unanimous across all compiled owners for an erased receiver, so
    `print`, dict/list repr and f-strings agree with the typed path.
    """
    if _method_bool_field_verdict(gen, node):
        return True
    _res = _method_registered_return(gen, node)
    return bool(_res and TypeLattice.is_bool(_res))


def _registered_method_return_ctype(gen, owner: str, method: str) -> str:
    """The registered C return type of `owner.method` as a string, or ''."""
    frt = getattr(gen, 'func_return_types', None) or {}
    bare = f'{owner}_{method}'
    if bare in frt:
        return _as_str(frt[bare])
    sms = getattr(gen, '_struct_method_signatures', None) or {}
    key = _sms_key(owner, method)
    if key in sms and sms[key]:
        _ret = ''
        for _cand in sms[key]:
            _rt = _as_str(_cand.get('ret_type', '') or '')
            if not _rt:
                continue
            if not _ret:
                _ret = _rt
            elif _ret != _rt:
                return ''
        if _ret:
            return _ret
    try:
        _mangled = _as_str(gen._struct_method_csym(owner, method, ''))
    except Exception:
        _mangled = ''
    if _mangled and _mangled in frt:
        return _as_str(frt[_mangled])
    return ''


def _method_registered_return(gen, node) -> str:
    """The registered return C type of the method call `node`, or ''.

    Checks a typed receiver's own struct owner first, then — for an ERASED
    word receiver, where the static type names no struct — every compiled
    struct that defines the method, requiring unanimous agreement. Builtin
    container/string method names are excluded from the erased-receiver
    lookup because the same word may be a builtin whose method of that name
    returns something else.
    """
    _f = getattr(node, 'func', None)
    if not isinstance(_f, MemberExpr):
        return ''
    _method = _as_str_node(_f.member)
    _typed_owners = []
    for _rt in _receiver_ctypes(gen, _f.obj):
        if not _rt or not TypeLattice.ends_in_star(_rt):
            continue
        _sn = _struct_name_of(_rt)
        _names = (getattr(gen, '_struct_method_names', None) or {}).get(_sn)
        if _names is not None and _method in _as_set(_names):
            if _sn not in _typed_owners:
                _typed_owners.append(_sn)
    if _typed_owners:
        _ret = ''
        for _sn in _typed_owners:
            _rt = _registered_method_return_ctype(gen, _sn, _method)
            if not _rt:
                return ''
            if not _ret:
                _ret = _rt
            elif _ret != _rt:
                return ''
        return _ret
    if is_builtin_method_name(_method):
        return ''
    if isinstance(_f.obj, IdentExpr):
        _nm = _as_str_node(_f.obj.name)
        _imp = getattr(gen, 'imported_symbols', None) or {}
        _cmods = getattr(gen, '_compiled_modules', None) or set()
        _malias = getattr(gen, '_module_alias_names', None) or set()
        if _nm in _imp or _nm in _cmods or _nm in _malias:
            return ''
    _owners = []
    for _sn in (getattr(gen, '_struct_method_names', None) or {}):
        if _method in _as_set(gen._struct_method_names[_sn]):
            _owners.append(_as_str_node(_sn))
    if not _owners:
        return ''
    _ret = ''
    for _sn in _owners:
        _rt = _registered_method_return_ctype(gen, _sn, _method)
        if not _rt:
            return ''
        if not _ret:
            _ret = _rt
        elif _ret != _rt:
            return ''
    return _ret


def _method_bool_field_verdict(gen, node) -> bool:
    """True for a method of a struct that returns a `bool` field."""
    _f = getattr(node, 'func', None)
    if not isinstance(_f, MemberExpr):
        return False
    _bm = getattr(gen, 'struct_bool_methods', None)
    if not _bm:
        return False
    for _rt in _receiver_ctypes(gen, _f.obj):
        if not _rt or not TypeLattice.ends_in_star(_rt):
            continue
        if _name_set_has(_bm.get(_struct_name_of(_rt)), _as_str_node(_f.member)):
            return True
    return False


def _as_str_node(v) -> str:
    """`v` as text, for an AST field read that may be boxed.

    The self-hosted backend boxes a struct field read to `int64_t`, so a
    bare comparison would compare an address; every other consumer in this
    file goes through `fire_compiler._as_str` for the same reason."""
    from fire_compiler import _as_str
    return _as_str(v)


def _receiver_key(e) -> str | None:
    """Stable string identity for a "receiver" sub-expression whose STORED
    per-name type info (`dict_val_types`, below) was recorded under that
    same identity — a bare local/param name (`d`), or `self.<field>`
    (`self.d`). Anything else (a nested attribute chain, a subscript, a
    call result used as a receiver, ...) has no such stored identity and
    returns None — used by `_infer_simple_expr_ctype`'s dict-`.get()`
    struct-pointer-yield case (below) to look a receiver up in
    `dict_val_types` the exact same way `self.<field>` reads are already
    looked up in `self_fields`, not a new convention."""
    if isinstance(e, IdentExpr):
        return e.name
    if isinstance(e, MemberExpr) and isinstance(e.obj, IdentExpr) and (e.obj.name == 'self'):
        return 'self.' + e.member
    if isinstance(e, MemberExpr) and isinstance(e.obj, IdentExpr) and (e.obj.name == 'cls'):
        return 'cls.' + e.member
    return None

def _is_known_struct_ptr_ctype(ctype, known_structs) -> bool:
    """True iff `ctype` is a real pointer-to-a-known-struct C type (e.g.
    'Flag *') rather than one of this file's scalar/container ctypes or an
    arbitrary/unvalidated pointer-ish string — `known_structs` (a set of
    struct names this compile actually has a layout for, e.g.
    `self.struct_field_types.keys()`) is the single source of truth this
    checks against. THE one definition of "is this really a struct
    pointer": the yield join in `_generator_value_ctype`, the struct-yield
    site marking in the cpp emitter (`_cps_expr_stmt`, cpp_core.py), and
    the gimple_codegen/resolve_shared checks all ask it here rather than
    re-deriving a second notion (the ratchet's `endswith(' *')` spelling
    it replaced answered only the one `' *'` shape)."""
    return known_structs is not None and isinstance(ctype, str) and TypeLattice.ends_in_star(ctype) and (_base_ctype(ctype) in known_structs)

# Single-link comparison operators a BinaryOp node can carry (the chained form is
# a CompareChain). Every one of them is a truth value, whatever its operands are.
_COMPARISON_OPS = ('==', '!=', '<', '<=', '>', '>=', 'in', 'not in', 'is', 'is not')


def _infer_simple_expr_ctype(e, known: dict | None=None, self_fields: dict | None=None, async_api: dict | None=None, closure_api: dict | None=None, known_structs: frozenset | None=None, dict_val_types: dict | None=None, method_return_types: dict | None=None, fn_return_types: dict | None=None, self_struct_ctype: str | None=None, module_global_types: dict | None=None) -> str | None:
    """Best-effort scalar C++ type of a narrow-generator-body expression —
    used both to pick each first-assigned local's declared type and to infer
    a generator's single yielded-value type. Deliberately conservative:
    returns None (== "don't know, refuse this shape") rather than guessing,
    for anything beyond plain int/float/bool literals, a bare identifier
    (looked up in `known` — a name -> ctype map of the generator's own
    parameters and/or already-declared locals, threaded through by both
    call sites so a parameter/local's REAL scalar type is used instead of
    always guessing int64_t; falls back to the int64_t default, matching
    this codegen's own untyped-local default — see _param_ctype's identical
    default elsewhere in this file — for any name not in `known`, e.g. a
    module-level global), a `self.<field>` attribute read (generator
    METHODS only — `self_fields`, non-None exactly when this is a generator
    method, is a name -> ctype map of the enclosing struct's OWN fields;
    resolves to None, not a guess, for a field whose real type isn't scalar
    or a known struct pointer, and for a bare `self` with no `.field` at all
    — self is never itself a scalar value, unlike an ordinary
    parameter/local, so it must NOT fall through to the int64_t default
    below), or +-*/ arithmetic/unary ops over those.

    `known_structs`/`dict_val_types`/`method_return_types` (all optional,
    default None — every EXISTING caller that doesn't pass them keeps this
    function's original scalar-only behavior unchanged) widen this beyond
    pure scalars to also recognize a real STRUCT POINTER value, the same
    "this generator yields/returns a genuine pointer, not a scalar" category
    a bare struct-typed parameter/local already gets via `known` — see the
    CallExpr/MemberExpr branch below for the two shapes this covers: a dict
    `.get()` call whose stored value type (`dict_val_types`) is a known
    struct pointer, and an arbitrary struct METHOD call chain whose return
    type (`method_return_types` — this file's own existing
    `self.func_return_types`, keyed `f"{struct_name}_{method_name}"` exactly
    like every other compiled struct-method call site already resolves it)
    is one. Reuses this codegen's ALREADY-established per-struct dict-value-
    type/method-return-type registries rather than inventing new tracking —
    see CODEGEN_enum_runtime_class_creation's 2026-08-20 update.

    `module_global_types` (optional, default None — every existing caller
    that doesn't pass it keeps this function's original behaviour) is a
    `"<module marker>.<name>" -> ctype` map of module-level constants this
    compile can read by name (`os.linesep`, `fsutil.USE_CWD`). A MemberExpr
    rooted at one of those names is the value of a real field of that
    module's globals struct, so it has a real type; without the map it fell
    through to `return None` and every local bound to one took this
    function's `int64_t` default — a string constant became an `int64_t`
    local, which then disagreed with its sibling string locals and turned a
    generator that yields strings everywhere into the mixed-kind refusal
    (scriptutil.py's `iter_marks`: `div = os.linesep` beside
    `end = f'{mark}{os.linesep}'`, bugs/COMPILE_FAIL_Tools_c-analyzer_c_
    common_scriptutil.md). The map is the coroutine-body half of the
    ordinary GIMPLE path's `submod.GLOBAL` read, which resolves the same
    field's own `(c_type, mojo_type)` triple."""
    if isinstance(e, IntLiteral):
        return 'int64_t'
    if isinstance(e, FloatLiteral):
        return 'double'
    if isinstance(e, BoolLiteral):
        return '_Bool'
    if isinstance(e, StringLiteral):
        return 'char *'
    # `self.<field>` is resolved from the receiver's own field table, and
    # must be decided HERE, before the module-global arm below: that arm
    # matches ANY `<name>.<attr>` read, so with `module_global_types` threaded
    # (every cpp unit passes it) it answered None for `self.thing` before
    # self_fields was ever consulted, refusing `async def __aenter__(self):
    # return self.thing` (Lib/contextlib.py's aclosing/nullcontext) even
    # though the field's type was known.
    if isinstance(e, MemberExpr) and isinstance(e.obj, IdentExpr) and (e.obj.name == 'self'):
        if self_fields is None:
            return None
        ft = self_fields.get(e.member)
        if TypeLattice.is_py_scalar(ft):
            return ft
        if _is_known_struct_ptr_ctype(ft, known_structs):
            return ft
        return None
    if isinstance(e, MemberExpr) and module_global_types is not None \
            and isinstance(e.obj, IdentExpr):
        _mg_t = module_global_types.get(f"{e.obj.name}.{e.member}")
        if _mg_t is not None:
            return _mg_t
        # Absent from the module-global map is NOT an answer of None:
        # fall through to the member arms below (`<local>.name` /
        # `<match>.lastgroup` / `.lastindex`), which the unconditional
        # `return ...get(...)` used to preempt whenever a caller
        # threaded `module_global_types` (every cpp unit does) --
        # `mo.lastgroup` beside `yield ''` then typed int64_t vs
        # char * and refused the generator (Lib/gettext.py's
        # `_tokenize` shape, `yield mo.lastgroup`). A genuinely unknown
        # module attribute still falls to the final `return None`.
    # An exception-attribute read on a handler-bound exc var (`char *`
    # message word in `known`): the None word, mirroring cpp_core's
    # emission arm — a message carries no cause/context (contextlib
    # inner part14: Lib/contextlib.py's `exc.__cause__ is value`).
    if isinstance(e, MemberExpr) and e.member in ('__cause__', '__context__', '__traceback__'):
        _eroot = e
        while isinstance(_eroot, MemberExpr):
            _eroot = _eroot.obj
        if (isinstance(_eroot, IdentExpr) and known is not None
                and TypeLattice.is_cstr(known.get(_eroot.name))):
            return 'int64_t'
    if isinstance(e, IdentExpr):
        if e.name in ('None', 'True', 'False'):
            return 'int64_t'
        if self_fields is not None and e.name == 'self':
            return self_struct_ctype
        if known is not None and e.name in known:
            return known[e.name]
        return 'int64_t'
    if isinstance(e, UnaryOp):
        return _infer_simple_expr_ctype(e.operand, known, self_fields, async_api, closure_api, fn_return_types=fn_return_types, module_global_types=module_global_types)
    if isinstance(e, TernaryExpr):
        ct = _infer_simple_expr_ctype(e.condition, known, self_fields, async_api, closure_api, fn_return_types=fn_return_types, module_global_types=module_global_types)
        tt = _infer_simple_expr_ctype(e.then_val, known, self_fields, async_api, closure_api, fn_return_types=fn_return_types, module_global_types=module_global_types)
        et = _infer_simple_expr_ctype(e.else_val, known, self_fields, async_api, closure_api, fn_return_types=fn_return_types, module_global_types=module_global_types)
        if tt is not None:
            return tt
        if et is not None:
            return et
        return 'int64_t'
    if isinstance(e, BinaryOp) and e.op in _COMPARISON_OPS:
        # A comparison answers a truth value whatever its operands are: `exc is
        # not value` is a `_Bool` even when `exc` is a `char *` handler binding
        # and `value` an int64_t. Typing it by its left operand (below) made
        # `return exc is not value` beside `return False` disagree (`char *` vs
        # `_Bool`), so the coroutine was refused as having no consistent return
        # type (Lib/contextlib.py's __aexit__ shape).
        return '_Bool'
    if isinstance(e, BinaryOp):
        lt = _infer_simple_expr_ctype(e.left, known, self_fields, async_api, closure_api, fn_return_types=fn_return_types, module_global_types=module_global_types)
        rt = _infer_simple_expr_ctype(e.right, known, self_fields, async_api, closure_api, fn_return_types=fn_return_types, module_global_types=module_global_types)
        if lt is None or rt is None:
            return None
        if 'char *' in (lt, rt):
            return 'char *'
        if 'double' in (lt, rt):
            return 'double'
        if e.op == '/' and lt in _SIGNED_INT_TRUE_DIV_TYPES and rt in _SIGNED_INT_TRUE_DIV_TYPES:
            return 'double'
        return 'int64_t'
    if isinstance(e, CallExpr) and isinstance(e.func, IdentExpr):
        if e.func.name in ('str', 'String', 'repr', 'os.path.join', 'os.path.basename', 'os.path.dirname', 'os.path.splitext'):
            return 'char *'
        if e.func.name in ('len', 'ord', 'mojo_dirent_name', 'mojo_dirent_path', 'mojo_fsencode_w'):
            # DirEntry.name/.path and os.fsencode: a pointer WORD (a str or a
            # bytes, by the value's kind at run time) -- the runtime's int64_t
            return 'int64_t'
        if e.func.name in ('mojo_os_scandir', 'mojo_list_slice_word'):
            return 'MojoList *'
        if e.func.name in ('mojo_bytes_from_cstr', 'mojo_bytes_from_str'):
            return 'MojoBytes *'
        if e.func.name == 'sorted' and e.args:
            return 'MojoList *'
        if e.func.name in ('list', 'set') and len(e.args) == 1 and (len(e.kwargs or []) == 0):
            return 'MojoList *' if e.func.name == 'list' else 'MojoSet *'
        if e.func.name == 'map' and len(e.args) == 2 and (len(e.kwargs or []) == 0):
            return 'MojoList *'
        if e.func.name == 'filter' and len(e.args) == 2 and (len(e.kwargs or []) == 0):
            return 'MojoList *'
        if e.func.name == 'next' and len(e.args) == 1 and (len(e.kwargs or []) == 0) and (method_return_types is not None):
            _next_arg = e.args[0]
            if isinstance(_next_arg, IdentExpr) and _next_arg.name == 'self':
                recv_ctype = self_struct_ctype
            else:
                recv_ctype = _infer_simple_expr_ctype(_next_arg, known, self_fields, async_api, closure_api, known_structs, dict_val_types, method_return_types, fn_return_types, self_struct_ctype=self_struct_ctype, module_global_types=module_global_types)
            if _is_known_struct_ptr_ctype(recv_ctype, known_structs):
                rt = method_return_types.get(f'{_base_ctype(recv_ctype)}___next__')
                if TypeLattice.is_boxable(rt):
                    return rt
                if _is_known_struct_ptr_ctype(rt, known_structs):
                    return rt
        if known is not None and e.func.name in known:
            if known[e.func.name] in (_CPP_CALLABLE_CTYPE, _CPP_CALLABLE_CTYPE_1ARG,
                                      _CPP_CALLABLE_CTYPE_STARARGS,
                                      _CPP_CALLABLE_CTYPE_KWARGS,
                                      _CPP_CALLABLE_CTYPE_STAR_KW):
                # A call through a DECLARED callable-value local yields the
                # model's int64 result box, whatever the callable's shape —
                # NOT the local's own ctype: a `std::function<...>`-typed
                # yield-value or assignment target is invalid C on the
                # consumer side (the zero-arg shape got this mapping first;
                # every other callable ctype fell through to the callable
                # type itself, so `yield e(4, 5)` through a 1-arg/`*args`
                # local declared the consumer's loop variable a std::
                # function — an undecodable C declaration, refused only as
                # a g++ syntax error).
                return 'int64_t'
            _ct = known[e.func.name]
            if _is_known_struct_ptr_ctype(_ct, known_structs):
                # An INSTANCE call (`d(foo)` on a `Dec *` local): the
                # value is `__call__`'s return, exactly as the
                # MemberExpr-method branch below types `d.__call__(foo)`
                # and the SubscriptExpr branch types `obj[k]` by
                # `__getitem__` — never the receiver's own type, which
                # typed `decorated = d(foo)` as `Dec *` and refused the
                # later await of the returned closure. Unresolvable
                # here (no method-return registry, or no `__call__`
                # return recorded): None, the conservative answer this
                # function documents, not a guess.
                if method_return_types is not None:
                    _rt = method_return_types.get(f'{_base_ctype(_ct)}___call__')
                    if TypeLattice.is_py_scalar(_rt) or _is_known_struct_ptr_ctype(_rt, known_structs):
                        return _rt
                return None
            return _ct
        if fn_return_types is not None:
            _frt = fn_return_types.get(e.func.name)
            if isinstance(_frt, str) and (TypeLattice.is_boxable(_frt) or (TypeLattice.ends_in_star(_frt) and known_structs is not None and (_base_ctype(_frt) in known_structs))):
                return _frt
    if isinstance(e, CallExpr) and isinstance(e.func, MemberExpr):
        if isinstance(e.func.obj, MemberExpr) and isinstance(e.func.obj.obj, IdentExpr) and (e.func.obj.obj.name == 'os') and (e.func.obj.member == 'path'):
            if e.func.member in ('join', 'basename', 'dirname', 'splitext', 'normpath', 'abspath', 'realpath'):
                return 'char *'
            if e.func.member == 'split':
                return 'MojoList *'
        if isinstance(e.func.obj, IdentExpr) and e.func.obj.name == 'math':
            if e.func.member in ('isnan', 'isinf', 'isfinite', 'isclose'):
                return '_Bool'
            # Every 1:1 libm member answers with the table that names its C
            # return type (`_LIBM_FN_RETVALS`), not a shorter copy of it: the
            # copy missed `pow`, `hypot` and `copysign`, so `print(math.copysign(3, -1))`
            # typed the call as an int and printed `-3` for `-3.0`.
            if e.func.member == 'fsum' or TypeLattice.is_double(_LIBM_FN_RETVALS.get(_as_str(e.func.member))):
                return 'double'
        # `asyncio.create_task(<coro>)` / `ensure_future(<coro>)` on
        # the real asyncio module: the cpp emitter lowers it to the
        # dyn task scheduler, which returns the handle word -- so a
        # `return asyncio.create_task(...)` carries int64_t (a20n490
        # cross-task shape). A local named `asyncio` shadows the
        # module, exactly as the emission arm gates it.
        if (isinstance(e.func.obj, IdentExpr) and e.func.obj.name == 'asyncio'
                and not (known is not None and 'asyncio' in known)
                and e.func.member in ('create_task', 'ensure_future')
                and len(e.args) == 1 and not getattr(e, 'kwargs', None)):
            return 'int64_t'
        if e.func.member == 'format':
            return 'char *'
        if e.func.member == 'replace' and len(e.args) == 2:
            return 'char *'
        if e.func.member in ('strip', 'lstrip', 'rstrip') and len(e.args) in (0, 1):
            return 'char *'
        if e.func.member in ('lower', 'upper') and len(e.args) == 0:
            return 'char *'
        if e.func.member == 'join' and len(e.args) == 1:
            # A bytes receiver joins to bytes, not text (mirrors
            # resolve_shared._quick_type's row): answering char* here
            # declared bytes-join locals/returns as strings.
            _jrecv = _infer_simple_expr_ctype(e.func.obj, known, self_fields, async_api, closure_api, known_structs, dict_val_types, method_return_types, fn_return_types, self_struct_ctype=self_struct_ctype, module_global_types=module_global_types)
            if TypeLattice.is_bytes(_jrecv):
                return 'MojoBytes *'
            return 'char *'
        if e.func.member in ('split', 'rsplit', 'splitlines') and len(e.args) <= 1:
            return 'MojoList *'
        if e.func.member in ('startswith', 'endswith') and len(e.args) == 1:
            return '_Bool'
        if e.func.member == 'read' and not e.args and not getattr(e, 'kwargs', None):
            # File-handle .read() returns the content as char * (see
            # int_read / cpp generator file-handle lowering).
            return 'char *'
        if e.func.member == 'get' and len(e.args) in (1, 2) and (dict_val_types is not None):
            key = _receiver_key(e.func.obj)
            if key is not None and key in dict_val_types:
                vt = dict_val_types[key]
                if TypeLattice.is_py_scalar(vt):
                    return vt
                if _is_known_struct_ptr_ctype(vt, known_structs):
                    return vt
        if method_return_types is not None and (not getattr(e, 'kwargs', None)) and (e.func.member != 'get'):
            recv_ctype = _infer_simple_expr_ctype(e.func.obj, known, self_fields, async_api, closure_api, known_structs, dict_val_types, method_return_types, module_global_types=module_global_types)
            if _is_known_struct_ptr_ctype(recv_ctype, known_structs):
                rt = method_return_types.get(f'{_base_ctype(recv_ctype)}_{e.func.member}')
                if TypeLattice.is_py_scalar(rt):
                    return rt
                if _is_known_struct_ptr_ctype(rt, known_structs):
                    return rt
                # A container/string return recorded for the method is the
                # call's type too (summarize_stats' `get_opcode_names ->
                # KeysView[str]`, a MojoList* materialization): without it a
                # generator's `for k in obj.get_names():` inferred no type
                # for the iterable and fell to a range-for over a pointer.
                if (TypeLattice.is_list(rt) or TypeLattice.is_dict(rt)
                        or TypeLattice.is_set(rt) or TypeLattice.is_cstr(rt)):
                    return rt
        if e.func.member == 'group' and len(e.args or []) <= 1 and not getattr(e, 'kwargs', None):
            # `m.group(...)` on a regex match answers the captured text --
            # a str for a str subject (the runtime records a bytes subject
            # separately, but a generator's yield slot is decided by the
            # sibling sites, and a bytes group beside a str yield is
            # already a kind conflict there). A receiver whose static type
            # is a KNOWN STRUCT was resolved through `method_return_types`
            # just above and its own `group` must never be typed by this
            # name; anything else (a match word from a dynamic
            # `finditer`, an unknown receiver) takes the str answer, the
            # same name-based rule `format`/`replace` above already use.
            # Real: Lib/gettext.py's `_tokenize` yielding
            # `value = mo.group(kind)` beside `yield ''`.
            _group_recv_ct = _infer_simple_expr_ctype(e.func.obj, known, self_fields, async_api, closure_api, known_structs, dict_val_types, method_return_types, fn_return_types, self_struct_ctype=self_struct_ctype, module_global_types=module_global_types)
            if not _is_known_struct_ptr_ctype(_group_recv_ct, known_structs):
                return 'char *'
    if isinstance(e, MemberExpr) and e.member in ('name', 'path', 'lastgroup') \
            and not (isinstance(e.obj, IdentExpr) and e.obj.name in ('os', 'sys')):
        # DirEntry.name/path (and most .name/.path attrs in compiled code) are
        # string pointer words. `lastgroup` joins them: a match's lastgroup
        # is a group NAME (a str, or None -- the runtime's None box in a
        # `char *` slot, exactly the spelling the compile-time-pattern
        # loop's `mojo_regex_lastgroup` NULL takes). Real:
        # Lib/gettext.py's `_tokenize` binding `kind = mo.lastgroup`.
        return 'char *'
    if isinstance(e, MemberExpr) and e.member == 'lastindex' \
            and not (isinstance(e.obj, IdentExpr) and e.obj.name in ('os', 'sys')):
        # Match.lastindex: the 1-based index behind `lastgroup` above, an
        # int (or the runtime's None box) in the same word slot.
        return 'int64_t'
    if isinstance(e, (ListExpr, DictExpr, SetExpr)):
        return 'MojoList *' if isinstance(e, ListExpr) else 'MojoDict *' if isinstance(e, DictExpr) else 'MojoSet *'
    if isinstance(e, Comprehension):
        return 'MojoSet *' if e.kind == 'set' else 'MojoList *'
    if isinstance(e, SliceExpr):
        return 'char *'
    if isinstance(e, SubscriptExpr):
        if known is not None and isinstance(e.obj, IdentExpr) and ((TypeLattice.is_dict(known.get(e.obj.name)) or TypeLattice.is_list(known.get(e.obj.name)))):
            # A dict whose stored VALUE type the caller knows (a struct
            # pointer, `dict_val_types[name]`) reads back as that type, not the
            # boxed int64 word the dict stores it as. Only a dict is consulted:
            # a list's element type is not in this registry.
            if TypeLattice.is_dict(known.get(e.obj.name)) and dict_val_types is not None:
                _vt = dict_val_types.get(e.obj.name)
                if _vt is not None:
                    return _vt
            return 'int64_t'
        # `obj[key]` on a local/parameter whose type is a USER STRUCT that
        # defines `__getitem__` is the dunder protocol (the same dispatch
        # `_cpx_subscript_expr` emits as a direct `Struct___getitem__(obj,
        # key)` call): the subscript's static type is the method's declared
        # return type, not the str-key convention below. Typing it `char *`
        # put an int64_t call into a `yield_value(char *)` slot (g++ error).
        if method_return_types is not None and known is not None and isinstance(e.obj, IdentExpr):
            _recv_ct = known.get(e.obj.name)
            if _is_known_struct_ptr_ctype(_recv_ct, known_structs):
                _gi_rt = method_return_types.get(f'{_base_ctype(_recv_ct)}___getitem__')
                if TypeLattice.is_py_scalar(_gi_rt) or _is_known_struct_ptr_ctype(_gi_rt, known_structs):
                    return _gi_rt
        # `obj[<str>]`: the emitter dispatches through
        # `mojo_word_subscript_str` (`_cpp_str_key_subscript_ex`), an
        # int64_t word read — a dict value box or a run-time TypeError
        # (a str key on a string is a TypeError in CPython, which the
        # dispatch raises). Typing it by the string convention below
        # put that int64_t word into a `yield_value(char *)` slot
        # (g++ invalid-conversion error), the same failure the
        # __getitem__ arm above fixed for its dispatch. No
        # subject-type gate: this model's `char *` subscript-result
        # convention makes most subjects look string-typed here.
        _idx_ct = _infer_simple_expr_ctype(e.index, known, self_fields, async_api, closure_api, known_structs, dict_val_types, method_return_types, fn_return_types, self_struct_ctype, module_global_types)
        if isinstance(e.index, StringLiteral) or TypeLattice.is_cstr(_idx_ct):
            return 'int64_t'
        return 'char *'
    if isinstance(e, AwaitExpr):
        _recv_ct = None
        if isinstance(e.value, CallExpr) and isinstance(e.value.func, MemberExpr):
            _recv_ct = _infer_simple_expr_ctype(e.value.func.obj, known, self_fields, async_api, closure_api, known_structs, dict_val_types, method_return_types, fn_return_types, self_struct_ctype, module_global_types)
        return _await_call_ctype(e, async_api, closure_api, known, recv_ctype=_recv_ct)
    return None

def _c_to_cpp_scalar_type(ctype: str) -> str:
    """'_Bool' is a valid C99 type but NOT a valid C++ type name (`bool` is)
    — used wherever a scalar ctype from _infer_simple_expr_ctype/
    _generator_yield_ctype needs to appear INSIDE the .cpp text (local var
    decls, the promise's current_value field, yield_value's parameter, the
    `<base>_value` C++ return type). The .c-side extern declaration for
    `<base>_value` keeps the original '_Bool' — see gen_module's preamble
    emission — since that side genuinely is C and bool/_Bool are ABI-
    identical there (1-byte, same representation), only the SPELLING needs
    to differ per language."""
    if TypeLattice.is_bool(ctype):
        return 'bool'
    if TypeLattice.is_cstr(ctype):
        return 'char *'
    return ctype

def _yield_from_delegate_ctype(n: 'YieldFromExpr', generator_api: dict | None, field_elem_types: dict | None=None, local_elem_types: dict | None=None, generator_method_api: dict | None=None, self_struct_name: str | None=None, nested_generator_api: dict | None=None, outer_fn_name: str | None=None, known: dict | None=None, home_generator_api: dict | None=None, imported_symbols: dict | None=None, module_alias_names=None, known_structs: frozenset | None=None) -> str | None:
    """The C type a `yield from <expr>` site contributes to its enclosing
    generator's overall yield-value type, for _generator_yield_ctype's
    same-type-everywhere check — None if `<expr>` isn't a bare call to a
    plain name (e.g. `yield from [1, 2, 3]`, `yield from mod.gen()`) or that
    name isn't (yet — see the source-order note on the yield-from-delegation
    step) a generator this same compile has already itself compiled via the
    C++20-coroutine path (`generator_api`, threaded through from
    self._generator_api by _gen_cpp_generator_unit/_generator_yield_ctype's
    caller). Delegating to anything else remains out of this step's scope
    and is refused here, at the same single-source-of-truth chokepoint as
    every other unsupported generator-body shape."""
    call = n.value
    if isinstance(call, (ListExpr, TupleExpr)):
        if call.elements:
            et = _infer_simple_expr_ctype(call.elements[0])
            return et if et is not None else 'int64_t'
        return 'int64_t'
    if isinstance(call, CallExpr) and _is_itertools_repeat2_call(call):
        et = _infer_simple_expr_ctype(call.args[0])
        return et if et is not None else 'int64_t'
    if isinstance(call, CallExpr) and isinstance(call.func, IdentExpr) and (call.func.name == 'range') and (len(call.kwargs or []) == 0) and (len(call.args) in (1, 2, 3)):
        return 'int64_t'
    if isinstance(call, CallExpr) and isinstance(call.func, IdentExpr) and (call.func.name == 'sorted') and call.args:
        _inner = call.args[0]
        _inner_yf = YieldFromExpr(value=_inner) if not isinstance(_inner, YieldFromExpr) else _inner
        _inner_ctype = _yield_from_delegate_ctype(_inner_yf, generator_api,
                                                  nested_generator_api=nested_generator_api,
                                                  outer_fn_name=outer_fn_name,
                                                  known=known,
                                                  known_structs=known_structs)
        return (_inner_ctype if _inner_ctype is not None
            and not TypeLattice.is_cstr(_inner_ctype) else 'int64_t')
    # `yield from cls.<generator>(...)` -- a @classmethod generator
    # delegating to a SIBLING generator method of the same class. Resolved
    # from the same `generator_method_api` the body-emission side reads
    # (see GimpleGen._cpp_yield_from's own `cls.<method>` branch), keyed
    # `(struct_name, method_name)`; the receiver is the literal `cls`, and
    # `self_struct_name` is the enclosing class this body was compiled for
    # (the `cls` of a @classmethod generator). Without this the call fell
    # through to the `return 'char *'` default below, so a delegating
    # classmethod generator that yields int64_t was typed `char *` and
    # then refused the "yields conflicting types" check against its own
    # `yield 1` -- a refusal for a shape the emitter CAN now compile.
    if (generator_method_api is not None and self_struct_name
            and isinstance(call, CallExpr)
            and isinstance(call.func, MemberExpr)
            and isinstance(call.func.obj, IdentExpr)
            and call.func.obj.name == 'cls'):
        _mname = call.func.member
        if _mname == '_iter_member_':
            for _cand in ('_iter_member_by_def_', '_iter_member_by_value_'):
                _mapi = generator_method_api.get((self_struct_name, _cand))
                if _mapi is not None:
                    return _mapi.get('value_ctype')
        _mapi = generator_method_api.get((self_struct_name, _mname))
        if _mapi is not None:
            return _mapi.get('value_ctype')
    # `yield from module.gen(...)` where `module.gen` resolves to a compiled
    # generator in another module of the same whole-program build. The
    # emission side resolves this via `_cpp_resolve_generator_call_api`;
    # mirror that here so tuple/ctype inference does not refuse a
    # delegatable yield-from. Real: c_common/scriptutil.py's
    # `_iter_filenames` doing `yield from fsutil.process_filenames(...)`
    # beside a 4-tuple yield site.
    if (home_generator_api is not None and isinstance(call, CallExpr)
            and isinstance(call.func, MemberExpr)
            and isinstance(call.func.obj, IdentExpr)):
        bname = call.func.obj.name
        if module_alias_names and bname in module_alias_names:
            info = (imported_symbols or {}).get(bname) or {}
            mod = info.get('module')
            if mod:
                qual = module_qualifier(mod)
                api = home_generator_api.get(f"{qual}::{call.func.member}")
                if api is not None:
                    return api.get('value_ctype')
    if isinstance(call, CallExpr) and isinstance(call.func, IdentExpr):
        api = (generator_api or {}).get(call.func.name)
        if api is None and nested_generator_api is not None and outer_fn_name is not None:
            api = nested_generator_api.get((outer_fn_name, call.func.name))
        if api is not None:
            return api.get('value_ctype')
    if generator_api is None and nested_generator_api is None:
        return None
    if isinstance(call, CallExpr) and isinstance(call.func, MemberExpr) and isinstance(call.func.obj, IdentExpr) and (call.func.obj.name == 'self'):
        _mname = call.func.member
        if _mname == '_iter_member_' and generator_method_api is not None and self_struct_name:
            for _cand in ('_iter_member_by_def_', '_iter_member_by_value_'):
                _mapi = generator_method_api.get((self_struct_name, _cand))
                if _mapi is not None:
                    return _mapi.get('value_ctype')
        # try generator method on self
        if generator_method_api is not None and self_struct_name:
            _mapi = generator_method_api.get((self_struct_name, _mname))
            if _mapi is not None:
                return _mapi.get('value_ctype')
        et = (field_elem_types or {}).get(_mname)
        if et is not None:
            return et if (TypeLattice.is_cstr(et) or TypeLattice.is_double(et)) else 'int64_t'
    elif isinstance(call, MemberExpr) and isinstance(call.obj, IdentExpr) and (call.obj.name == 'self'):
        et = (field_elem_types or {}).get(call.member)
        if et is None:
            # Unknown field element kind (`yield from self.members` with
            # no recorded append/annotation evidence): the elements are
            # boxed words whatever they hold, so the delegate contributes
            # the word type — the old 'char *' guess here disagreed with
            # every struct-pointer yield site beside it and refused the
            # whole generator (tarfile.__iter__ shape).
            return 'int64_t'
        if et is not None:
            # A struct-pointer element type (`TarFile.members`:
            # `list[TarInfo]`) answers itself: collapsing it to the
            # int64_t word made a following struct-pointer yield site
            # disagree with the delegate and refused the whole
            # generator (tarfile.__iter__ shape).
            if _is_known_struct_ptr_ctype(et, known_structs):
                return et
            return et if (TypeLattice.is_cstr(et) or TypeLattice.is_double(et)) else 'int64_t'
    elif isinstance(call, IdentExpr):
        et = (local_elem_types or {}).get(call.name)
        if et is not None:
            if _is_known_struct_ptr_ctype(et, known_structs):
                return et
            return et if (TypeLattice.is_cstr(et) or TypeLattice.is_double(et)) else 'int64_t'
        # `yield from <opaque word local>` — a local/param this unit holds as
        # a bare `int64_t` word: `items = iter(...)` passed into an escaped
        # nested generator, a tuple-unpacked element of an unknown-kind call
        # result, a captured `object` parameter. The emitter drives exactly
        # these through the runtime's dynamic iterable view
        # (`mojo_iter_word` — see cpp_core._cpp_yield_from), which consumes a
        # list, a first-class list iterator, a dict/set, a string, or a live
        # generator handle and yields each element as a boxed WORD. The one
        # value-slot type that carries those boxed words is `int64_t`;
        # reporting the old `char *` default here made `yield peeked` (an
        # int64_t word) and `yield from items` (a word iterator) look like
        # conflicting yield kinds, so the whole generator was refused even
        # though the emitter can compile both sites. A name whose element
        # type IS known (`local_elem_types`) keeps its precise type above;
        # this is only the genuinely opaque case.
        if known is not None and TypeLattice.is_word(known.get(call.name)):
            return 'int64_t'
    return 'char *'

def _is_tuple_unpacked_call_word(fn: FunctionDef, name: str) -> bool:
    """True when `name` is a target of a tuple/list unpacking in `fn`'s own body whose
    value is a call to a plain name (`_, render = build_section(name, items)`): a word
    read out of a returned tuple, with no static kind of its own. Mirrors the places
    `cpp_core` records such a name for `_cpp_dyn_call_expr`
    (`_cpp_unpacked_call_words`), so inference and emission agree on what it yields."""
    for st in _walk_own_body(fn.body):
        if (isinstance(st, AssignStmt) and isinstance(st.target, (TupleExpr, ListExpr))
                and isinstance(st.value, CallExpr) and isinstance(st.value.func, IdentExpr)
                and any(isinstance(el, IdentExpr) and el.name == name
                        for el in st.target.elements)):
            return True
    return False

def _is_itertools_repeat2_call(call: 'CallExpr') -> bool:
    """True for the FINITE 2-argument form of `itertools.repeat(value,
    times)` — either bare `repeat(value, times)` (the common shape after
    `from itertools import repeat`, e.g. Lib/calendar.py's
    `Calendar.itermonthdays`: `yield from repeat(0, days_before)`) or the
    qualified `itertools.repeat(value, times)` form, with exactly 2
    positional arguments and no keyword arguments. The 1-argument INFINITE
    form (`repeat(value)`, no `times` — yields forever) is a different,
    harder shape (would need a `while (true)` loop) and is deliberately
    NOT matched here; callers fall through to whatever generic handling
    they already have for it. Shared by `_yield_from_delegate_ctype` (type
    inference for `yield from repeat(...)`), `GimpleGen._cpp_yield_from`
    (emission for the same), and `GimpleGen._cpp_for_stmt` (the analogous
    plain `for x in repeat(...):` consumption path) so all three agree on
    exactly which call shapes count."""
    if not isinstance(call, CallExpr) or call.kwargs or len(call.args) != 2:
        return False
    fn = call.func
    if isinstance(fn, IdentExpr):
        return fn.name == 'repeat'
    if isinstance(fn, MemberExpr):
        return fn.member == 'repeat' and isinstance(fn.obj, IdentExpr) and (fn.obj.name == 'itertools')
    return False

def _walk_own_body(node):
    """Recursively return a list of every AST node reachable from `node`,
    generically (same walk shape as `_walk_ast`) — EXCEPT it does NOT
    descend into nested FunctionDef/LambdaExpr bodies (a nested def's own
    `yield`/`return` belongs to ITS scope, not the enclosing generator's,
    and would corrupt any caller's own-body-only scan). Factored out of
    `_generator_yield_ctype`'s formerly-inline `_own_walk` (identical
    logic) so `_generator_tuple_yield_slot_ctypes` (below) can reuse the
    exact same own-body walk instead of maintaining a second copy — both
    need to see precisely the same set of a generator's own top-level
    YieldExpr sites."""
    # Built on `_walk_ast` and a prune of nested-def subtrees, NOT a second
    # reflective walk of its own: the previous form tested
    # `hasattr(node, '__dataclass_fields__')`, which the self-hosted compiler
    # answers False for every node, so the walk stopped at the first statement
    # level and the compiled `_generator_yield_ctype` never saw a `yield` inside
    # a `for`/`while`/`if` -- every generator with any control flow was refused
    # as "yields cannot be resolved" and the stage2 binary could not compile
    # `fire.py`, `fire_compiler.py` or `myinterpreter.py`.
    if node is None or isinstance(node, (FunctionDef, LambdaExpr)):
        return []
    allnodes = _walk_ast(node)
    inner: dict = {}
    for n in allnodes:
        if isinstance(n, (FunctionDef, LambdaExpr)):
            for m in _walk_ast(n):
                inner[id(m)] = True
    out = []
    for n in allnodes:
        if id(n) not in inner:
            out.append(n)
    return out

def _generator_tuple_yield_slot_ctypes(fn: FunctionDef, known: dict | None=None, self_fields: dict | None=None, async_api: dict | None=None, closure_api: dict | None=None, generator_api: dict | None=None, nested_generator_api: dict | None=None, outer_fn_name: str | None=None, home_generator_api: dict | None=None, imported_symbols: dict | None=None, module_alias_names=None) -> tuple[bool, list | None]:
    """Companion to `_generator_yield_ctype` for the tuple-valued-yield
    case (`yield a, b` / `yield a, b, c`): computes the unified per-SLOT
    C++ element type list every tuple-yield site in `fn`'s own body must
    agree on, the way `_generator_yield_ctype` unifies one overall scalar
    type across every (non-tuple) yield site. A tuple-valued yield is
    boxed at its own site into a real runtime `MojoList *` (see
    `_cpp_yield_tuple` — the SAME representation `_lower_tuple_literal`
    already builds for an ordinary, non-generator tuple literal), so the
    promise's own value type just needs to be the ALREADY-supported
    `MojoList *` scalar (`_generator_yield_ctype`'s TupleExpr branch
    contributes exactly that) — but a consumer unpacking that pointer back
    into `for a, b in gen():`'s loop variables needs to know each slot's
    REAL type (int64_t/double/char*) to pick the right accessor
    (mojo_list_get_int/_double/_str), which this function supplies.

    Returns `(has_tuple_yield, slot_ctypes)`:
      - `(False, None)`: `fn` has no tuple-valued yield at all — the
        ordinary, unrelated case for every scalar/list/string-yielding
        generator this codegen already supports; callers must not treat
        this as a refusal.
      - `(True, None)`: `fn` DOES have at least one tuple-valued yield,
        but two sites disagree irreconcilably on ONE SLOT's TYPE (a
        pair the same char*-preference rule `_generator_yield_ctype`
        itself uses doesn't resolve — e.g. int64_t vs double). Callers
        must treat this exactly like `_generator_yield_ctype` returning
        None for any other unsupported shape: refuse the whole generator.
        Differing element COUNTS across sites are NOT a refusal anymore:
        they're unified to the LONGEST site's shape by padding every
        shorter site's slot list with the longer site's tail types
        (first-contributing-site-wins per tail position) — the producer
        side (`_cpp_yield_tuple`, via the pre-pass
        `_cpp_pending_tuple_slots` stash its callers set before body
        emission) boxes each site's real elements and then appends
        zero/empty padding values so EVERY co_yield'd list carries
        exactly the unified arity, keeping every consumer-side per-slot
        accessor read in bounds. A consumer unpacking fewer names than
        the unified arity simply ignores the tail slots; unpacking more
        than some site really produced reads that site's zero padding
        (real Python would raise ValueError there — compiled consumers
        in practice always unpack the common prefix). Real: Lib/
        pickletools.py's `_genops` yielding a 3-tuple (`opcode, arg,
        pos`) at one site and a 4-tuple (`opcode, arg, pos, getpos()`,
        gated by `yield_end_pos`) at another.
      - `(True, [ctype, ...])`: every tuple-yield site agreed (directly or
        via the char*-preference rule) on both arity and each slot's type
        — the list to hand to the consumer-side unpacking helper.

    Per-element types are inferred the exact same way
    `_generator_yield_ctype`'s own per-scalar-yield case does (via
    `_infer_simple_expr_ctype`, defaulting an unresolvable element to
    int64_t — e.g. save_env.py's `getattr(self, get_name)` slot, which
    `_infer_simple_expr_ctype` has no case for): a slot this function
    can't precisely type still gets a usable, consistent int64_t
    convention rather than aborting the whole tuple-yield feature over
    one unresolvable element.

    `generator_api` (self._generator_api, threaded through the same way
    `_generator_yield_ctype`'s own `generator_api` param is) lets a
    `yield from <call>` SITE contribute its delegate's own already-
    resolved slot shape when that delegate is itself a tuple-yielding
    compiled generator — e.g. `def outer(): yield from inner()` where
    `inner()` tuple-yields: `outer`'s own body has no DIRECT `yield a,
    b`, so without this it would (wrongly) come back `(False, None)` —
    "not a tuple yielder at all" — even though every value `outer`
    actually produces at runtime IS one of `inner`'s boxed tuples
    (`_generator_yield_ctype`'s OWN `_yield_from_delegate_ctype` call
    already resolves `outer`'s overall promise value type to `inner`'s
    'MojoList *' via this exact mechanism — this function just needed
    the same propagation for the per-slot metadata a consumer's `for a,
    b in outer():` needs to unpack it). A self-recursive `yield from
    <this-same-function>(...)` site is skipped here for the identical
    reason `_generator_yield_ctype` skips it (see that function's own
    YieldFromExpr branch): `fn` hasn't registered itself into
    `generator_api` yet, and a self-recursive site contributes no
    independent shape opinion of its own anyway."""
    # A tuple slot holding a body-bound local (`yield value, n` over
    # `value = mo.group(kind)`) resolves through the same assignment
    # overlay `_generator_yield_ctype` uses, so the slot type and the
    # emitter's declaration for the local agree -- see
    # `_overlay_local_assign_types`.
    known = _overlay_local_assign_types(fn, known, self_fields, async_api, closure_api)
    found = False
    slots: list | None = None
    for n in _walk_own_body(fn.body):
        if isinstance(n, YieldExpr) and isinstance(n.value, TupleExpr):
            site = [_infer_simple_expr_ctype(el, known, self_fields, async_api, closure_api) or 'int64_t' for el in n.value.elements]
            # A slot holding a callable value (a parameter a tuple yield
            # passes on, e.g. `_iter_filenames`'s `check` lambda) is stored
            # in the tuple's MojoList as its WORD: `_cpp_yield_tuple` picks
            # `mojo_list_append_int` for it (`TypeLattice.list_suffix` maps
            # every non-float/non-str ctype to 'int'), and a consumer's
            # `mojo_list_get_int` hands the word back. Declaring the slot
            # `std::function<...>` therefore cannot be assigned from that
            # read, and it made the slot disagree with another site that
            # inferred the same callable as an int64_t word. Normalize here
            # so the unified slot list and the storage agree.
            for _si in range(len(site)):
                if site[_si].startswith('std::function<'):
                    site[_si] = 'int64_t'
            # A tuple slot that is a TAGGED word -- a name the body tests with
            # `isinstance(<name>, tuple)` (so it is a boxed word that is
            # sometimes a tuple) and otherwise uses as a string -- is a string
            # in the non-tuple case this yield sits in.
            for _si, _el in enumerate(n.value.elements):
                if (TypeLattice.is_word(site[_si]) and isinstance(_el, IdentExpr)
                        and _name_has_str_evidence(_el.name, fn)):
                    site[_si] = 'char *'
        elif (isinstance(n, YieldFromExpr) and isinstance(n.value, CallExpr)
              and isinstance(n.value.func, IdentExpr) and (n.value.func.name != fn.name)):
            delegate_api = (generator_api or {}).get(n.value.func.name)
            if delegate_api is None and nested_generator_api is not None and outer_fn_name is not None:
                delegate_api = nested_generator_api.get((outer_fn_name, n.value.func.name))
            delegate_slots = delegate_api.get('tuple_slot_ctypes') if delegate_api else None
            if delegate_slots is None:
                continue
            site = list(delegate_slots)
        elif (isinstance(n, YieldFromExpr) and isinstance(n.value, CallExpr)
              and isinstance(n.value.func, MemberExpr)
              and isinstance(n.value.func.obj, IdentExpr)):
            # `yield from module.gen(...)` — mirror the emission side's
            # whole-program resolution (`_cpp_resolve_generator_call_api`)
            # so a delegating generator's tuple-slot shape is the foreign
            # delegate's. Real: `_iter_filenames` delegating to
            # `fsutil.process_filenames`.
            bname = n.value.func.obj.name
            delegate_api = None
            if home_generator_api is not None and module_alias_names and bname in module_alias_names:
                info = (imported_symbols or {}).get(bname) or {}
                mod = info.get('module')
                if mod:
                    qual = module_qualifier(mod)
                    delegate_api = home_generator_api.get(f"{qual}::{n.value.func.member}")
            delegate_slots = delegate_api.get('tuple_slot_ctypes') if delegate_api else None
            if delegate_slots is None:
                continue
            site = list(delegate_slots)
        else:
            continue
        found = True
        if slots is None:
            slots = list(site)
        else:
            if len(site) != len(slots):
                if len(site) > len(slots):
                    slots = slots + site[len(slots):]
                else:
                    site = site + slots[len(site):]
            merged = []
            for a, b in zip(slots, site):
                if a == b:
                    merged.append(a)
                elif 'char *' in (a, b):
                    merged.append('char *')
                elif {a, b} == {'int64_t', '_Bool'}:
                    # A bool and a word share one scalar slot: int64_t holds
                    # both. Real: `process_filenames` yields its `solo` flag
                    # from a tuple whose slot is `_Bool`, while a delegating
                    # site infers the same flag as an int64_t word.
                    merged.append('int64_t')
                else:
                    return (True, None)
            slots = merged
    return (found, slots)


def _tuple_tested_names(fn: FunctionDef) -> set:
    """Names `fn`'s own body tests with `isinstance(<name>, tuple)`."""
    out: set = set()
    for n in _walk_own_body(fn.body):
        if (isinstance(n, CallExpr) and isinstance(n.func, IdentExpr)
                and n.func.name == 'isinstance' and len(n.args) == 2
                and isinstance(n.args[0], IdentExpr)
                and isinstance(n.args[1], IdentExpr) and n.args[1].name == 'tuple'):
            out.add(n.args[0].name)
    return out


def _str_evidence_names(fn) -> set:
    """Every identifier of `fn` the body uses as a string, to a FIXPOINT: a name
    with direct evidence (`_name_has_str_evidence`), plus the other operand of a
    `+` whose one side is already known to be a string (`toppath + name` where
    `toppath` is sliced makes `name` a string too -- `int + str` is a
    TypeError)."""
    names = set(n.name for n in _walk_own_body(fn.body) if isinstance(n, IdentExpr))
    known = set(nm for nm in names if _name_has_str_evidence(nm, fn))
    changed = True
    while changed:
        changed = False
        for n in _walk_own_body(fn.body):
            if isinstance(n, BinaryOp) and n.op == '+':
                for a, b in ((n.left, n.right), (n.right, n.left)):
                    if (isinstance(a, IdentExpr) and a.name in known
                            and isinstance(b, IdentExpr) and b.name not in known):
                        known.add(b.name)
                        changed = True
    return known


def _name_has_str_evidence(name: str, fn) -> bool:
    """True when `fn`'s body uses `name` in a way only a string supports:
    subscripted / sliced, a str-method receiver, or the left/right operand of
    `+` with a string literal."""
    for n in _walk_own_body(fn.body):
        if isinstance(n, (SubscriptExpr, SliceExpr)):
            if isinstance(n.obj, IdentExpr) and n.obj.name == name:
                return True
        elif isinstance(n, CallExpr) and isinstance(n.func, MemberExpr):
            if (n.func.member in ('strip', 'lstrip', 'rstrip', 'lower', 'upper',
                                  'split', 'rsplit', 'join', 'replace',
                                  'startswith', 'endswith')
                    and isinstance(n.func.obj, IdentExpr) and n.func.obj.name == name):
                return True
        elif isinstance(n, BinaryOp) and n.op == '+':
            for a, b in ((n.left, n.right), (n.right, n.left)):
                if isinstance(a, IdentExpr) and a.name == name \
                        and isinstance(b, StringLiteral):
                    return True
    return False


def _list_method_names(fn) -> set:
    """Identifiers `fn`'s body uses as a LIST through a list-only method: an
    `append(x)` / `extend(x)` with one argument or a zero-argument `pop()`."""
    out: set = set()
    for n in _walk_own_body(fn.body):
        if (isinstance(n, CallExpr) and isinstance(n.func, MemberExpr)
                and isinstance(n.func.obj, IdentExpr)):
            m = n.func.member
            if m in ('append', 'extend') and len(n.args) == 1 or m == 'pop' and not n.args:
                out.add(n.func.obj.name)
    return out


def _list_method_params(fn: FunctionDef) -> set:
    """Unannotated parameters of `fn` the body uses as a LIST: `p.append(x)`,
    `p.extend(x)` or a zero-argument `p.pop()`. A parameter whose call sites
    could not be typed (a forward call, `_fwalk(stack, ...)` before `stack` is
    known) is an `int64_t` word otherwise, and `stack.pop()` then lowers to a
    stub; these methods are lists' (a dict's `pop` takes a key, a set's `add`)."""
    names = set(p[0] if isinstance(p, (tuple, list)) else p for p in (fn.params or []))
    out: set = set()
    for n in _walk_own_body(fn.body):
        if (isinstance(n, CallExpr) and isinstance(n.func, MemberExpr)
                and isinstance(n.func.obj, IdentExpr) and n.func.obj.name in names):
            m = n.func.member
            if m in ('append', 'extend') and len(n.args) == 1 or m == 'pop' and not n.args:
                out.add(n.func.obj.name)
    return out


def _tagged_word_params(fn: FunctionDef) -> set:
    """Parameters of `fn` that the body REBINDS from `<list>.pop(...)` and also
    tests with `isinstance(<name>, tuple)`: Lib/os.py's `walk(top, ...)` does
    `top = stack.pop()` where the stack holds path strings AND pushed
    `(top, dirs, nondirs)` tuples. Such a parameter cannot keep the one C type
    its call sites gave it; it is the boxed WORD (`int64_t`), and each use
    narrows it (cast to `char *` / `MojoList *`)."""
    names = {p[0] if isinstance(p, (tuple, list)) else p for p in (fn.params or [])}
    tested = _tuple_tested_names(fn) & names
    if not tested:
        return set()
    out: set = set()
    for n in _walk_own_body(fn.body):
        if (isinstance(n, AssignStmt) and isinstance(n.target, IdentExpr)
                and n.target.name in tested
                and isinstance(n.value, CallExpr)
                and isinstance(n.value.func, MemberExpr)
                and n.value.func.member == 'pop'):
            out.add(n.target.name)
    return out


def _tuple_guarded_bare_yields(fn) -> set:
    """ids of the `yield <name>` nodes of `fn` that sit inside an
    `if isinstance(<name>, tuple):` body (the same name), i.e. yields that are
    known to hand out a tuple whatever type inference gave the name."""
    out: set = set()
    for n in _walk_own_body(fn.body):
        if not isinstance(n, IfStmt):
            continue
        c = n.condition
        if not (isinstance(c, CallExpr) and isinstance(c.func, IdentExpr)
                and c.func.name == 'isinstance' and len(c.args) == 2
                and isinstance(c.args[0], IdentExpr)
                and isinstance(c.args[1], IdentExpr) and c.args[1].name == 'tuple'):
            continue
        name = c.args[0].name
        for sub in _walk_own_body(n.then_body):
            if (isinstance(sub, YieldExpr) and isinstance(sub.value, IdentExpr)
                    and sub.value.name == name):
                out.add(id(sub))
    # A generator whose EVERY yield is either a tuple display or a bare name
    # (`yield value` beside `yield toppath, dirs, nondirs, topfd` -- Lib/os.py's
    # `_fwalk`, whose `value` is a 4-tuple popped off its own stack): the bare
    # names are those tuples. A bare name that was anything else could not be
    # unpacked by the consumers of the tuple yields in the first place.
    sites = [n for n in _walk_own_body(fn.body) if isinstance(n, YieldExpr)]
    if (sites and all(isinstance(x.value, (TupleExpr, IdentExpr)) for x in sites)
            and any(isinstance(x.value, TupleExpr) for x in sites)):
        for x in sites:
            if isinstance(x.value, IdentExpr):
                out.add(id(x))
    return out


def _yield_from_is_opaque_word_iterator(n: 'YieldFromExpr', generator_api: dict | None, local_elem_types: dict | None, known: dict | None) -> bool:
    """True when `n` is `yield from <bare local/param held as a boxed word>`
    — the shape `_yield_from_delegate_ctype`'s last IdentExpr arm types as
    `int64_t` and `cpp_core._cpp_yield_from` drives through the runtime's
    dynamic iterable view (`mojo_iter_word`).

    Such a site says nothing about WHAT the elements are: `mojo_iter_word`
    consumes a list, a first-class list iterator, a dict/set, a string or a
    live generator handle, and the element word can be an int, a string
    pointer, or a boxed tuple-list pointer. `_generator_yield_ctype` uses
    this predicate to let the site adopt a `MojoList *` promise decided by
    another yield site (a tuple yield, or a tuple-yielding delegate), since
    at runtime the elements of a word iterator over tuples ARE those boxed
    tuple lists — the emission side casts them to `MojoList *` in exactly
    that case (see `_cpp_yield_from`'s `/*YFWORD*/` marker and
    cpp_async._cpp_adapt_word_iter_yields).

    Mirrors `_yield_from_delegate_ctype`'s own decision order exactly: a
    name that resolves as a compiled generator (`generator_api`) or has a
    known element type (`local_elem_types`) is handled by an earlier arm,
    and only the genuinely opaque int64_t word remains here.
    """
    call = n.value
    if not isinstance(call, IdentExpr):
        return False
    if generator_api is None or call.name in generator_api:
        return False
    if (local_elem_types or {}).get(call.name) is not None:
        return False
    return known is not None and TypeLattice.is_word(known.get(call.name))


def _overlay_local_assign_types(fn: FunctionDef, known: dict | None=None, self_fields: dict | None=None, async_api: dict | None=None, closure_api: dict | None=None, known_structs: frozenset | None=None, dict_val_types: dict | None=None, method_return_types: dict | None=None, fn_return_types: dict | None=None, self_struct_ctype: str | None=None, module_global_types: dict | None=None) -> dict:
    """`known` (a COPY-safe name -> ctype map) widened with the types of
    this body's own plain `<name> = <expr>` bindings, each read through
    `_infer_simple_expr_ctype` -- the same function the emitter reads to
    pick a first-assigned local's declared type, so a later read of the
    name and the local's own declaration cannot disagree.

    Why this exists: the yield-kind walkers resolve a bare `yield <name>`
    through `known`, which callers build from PARAMETERS (and delegate
    loop vars) only. A local bound in the body -- `value = mo.group(kind)`
    in Lib/gettext.py's `_tokenize` -- therefore saw only
    `_infer_simple_expr_ctype`'s unknown-name int64_t default and
    disagreed with the sibling `yield ''`, refusing the whole generator
    as mixed-kind even though every yield is a str.

    Deliberately conservative, matching the emitter:
    - FIRST binding wins (the emitter declares a local once, at its first
      assignment), and a name already in `known` (a parameter, a delegate
      loop var seeded by `_generator_yield_ctype`'s own pre-pass) is
      never overlaid.
    - An RHS `_infer_simple_expr_ctype` cannot resolve (None) overlays
      nothing, and neither does a bare unknown identifier RHS, whose
      int64_t would be the default this overlay exists to replace, not
      evidence. A bare KNOWN identifier (a parameter) does propagate.
    - Flow-insensitive, like the loop-var pre-pass it sits beside: the
      walk is source order, so an assignment textually before the yield
      it types is the usual shape."""
    known = dict(known) if known is not None else {}
    for n in _walk_own_body(fn.body):
        if not isinstance(n, AssignStmt):
            continue
        if not isinstance(n.target, IdentExpr):
            continue
        _nm = n.target.name
        if _nm in known:
            continue
        if isinstance(n.value, IdentExpr) and n.value.name not in known:
            continue
        _t = _infer_simple_expr_ctype(n.value, known, self_fields, async_api, closure_api, known_structs, dict_val_types, method_return_types, fn_return_types, self_struct_ctype=self_struct_ctype, module_global_types=module_global_types)
        if _t is not None:
            known[_nm] = _t
    return known


def _generator_yield_ctype(fn: FunctionDef, known: dict | None=None, generator_api: dict | None=None, self_fields: dict | None=None, async_api: dict | None=None, closure_api: dict | None=None, known_structs: frozenset | None=None, dict_val_types: dict | None=None, method_return_types: dict | None=None, fn_return_types: dict | None=None, field_elem_types: dict | None=None, local_elem_types: dict | None=None, include_returns: bool=True, self_struct_ctype: str | None=None, generator_method_api: dict | None=None, self_struct_name: str | None=None, module_global_types: dict | None=None, nested_generator_api: dict | None=None, outer_fn_name: str | None=None, home_generator_api: dict | None=None, imported_symbols: dict | None=None, module_alias_names=None) -> str | None:
    """The single scalar C++ type every `yield <value>` / `yield from
    <call>` in fn's own body must agree on (mixed types, a bare `yield` with
    no value, or a `yield from` that doesn't resolve to a known compiled
    generator's value type, all return None == unsupported). Milestone B
    only supports numeric generators — see the milestone writeup's "Value
    type crossing the boundary" section. `known` (a name -> ctype map,
    passed by _gen_cpp_generator_unit for its own generator's parameters)
    lets `yield <param>` resolve to the param's real type instead of always
    guessing int64_t — see _infer_simple_expr_ctype's docstring.
    `generator_api` (self._generator_api, passed the same way) resolves a
    `yield from <call>`'s contributed type via _yield_from_delegate_ctype.

    Loop-bound names (`for <name> in <gen>(...)`) get their value type
    from the delegate generator's registered `value_ctype`, NOT from
    `known`'s int64_t default — this overlay WINS over any stale `known`
    entry (a `for` loop target is always freshly declared as a local, so
    `known` carries it as the int64_t box default; the generator's actual
    value_ctype must win, or `yield <loop_var>` sees a wrong type).
    `self_fields` (generator METHODS only) lets `yield self.<field>` resolve
    the field's real scalar type — see _infer_simple_expr_ctype. `async_api`
    (self._async_api, Step D) lets an async function's `return await
    <call>` resolve the awaited call's contributed type via
    _await_call_ctype — mirrors `generator_api`'s role for `yield from`
    exactly, kept as its own parameter (not reusing the `generator_api`
    slot) since the two dicts serve genuinely different node shapes
    (YieldFromExpr vs. AwaitExpr) that can never both appear in the same
    function body (a generator can't `await`, an async function can't
    `yield` — see gen_module's combined-refusal category). `known_structs`/
    `dict_val_types`/`method_return_types` (struct-pointer-yield support —
    see CODEGEN_enum_runtime_class_creation's 2026-08-20 update) are
    threaded straight through to every `_infer_simple_expr_ctype` call
    below unchanged — see that function's own docstring for what each
    widens. `field_elem_types`/`local_elem_types` (struct_name-scoped
    `self.<field>` -> elem-ctype / local-name -> elem-ctype maps, the
    same registries `_cpp_for_stmt`'s plain `for x in self.<field>:`
    case already consults) let a `yield from self.<field>`/`yield from
    <local list>` site resolve its REAL element type instead of always
    defaulting to char* — see `_yield_from_delegate_ctype`'s matching
    case. Real: Lib/tarfile.py's `TarFile.__iter__`. `module_global_types`
    (`"<module marker>.<name>" -> ctype`, threaded straight through to
    `_infer_simple_expr_ctype` below exactly as `known_structs` and friends
    are) lets a `yield <module constant>` site resolve that constant's real
    type instead of reporting the kind as unresolved — see
    `_infer_simple_expr_ctype`'s own `module_global_types` entry."""
    # Pre-pass: a `for <name> in <gen>(...)` loop inside this generator binds
    # <name> to the delegate's yielded VALUE type (the same registry
    # `_cpp_for_stmt`'s generator-delegate arm and `_yield_from_delegate_ctype`
    # read). Overlay it onto a COPY of `known` BEFORE the walk below, so a
    # `yield <loop_var>` resolves the delegate's real value_ctype instead of
    # falling to `_infer_simple_expr_ctype`'s int64_t default.
    known = dict(known) if known is not None else None
    for n in _walk_own_body(fn.body):
        if isinstance(n, ForStmt):
            target = n.target
            if isinstance(target, list) or isinstance(target, tuple):
                continue  # tuple targets stay out of scope here
            target_name = target if isinstance(target, str) else None
            if not target_name:
                continue
            iterable = n.iterable
            # `generator_api` is None when this walker is reused for an ASYNC
            # unit (cpp_async.py's _gen_cpp_async_unit calls it to infer the
            # function's value ctype; an async function has no generator
            # delegates, so there is nothing to overlay) — and an async body
            # is exactly where `async for x in f():` lives, so the unguarded
            # `in generator_api` below is a TypeError there. dd35f41cc added
            # this pre-pass for the generator case (test_regress_nested_gen_
            # yield_direct.py) and the async call site went red with it
            # (test_gimple's async-generator cpp-path cases, 2026-10-28 gate
            # triage); the None case has nothing to bind, so skip the overlay.
            if (isinstance(iterable, CallExpr) and isinstance(iterable.func, IdentExpr)
                    and generator_api is not None
                    and iterable.func.name in generator_api):
                _vct = generator_api[iterable.func.name].get('value_ctype')
                if _vct is not None:
                    known[target_name] = _vct
    # A local bound by a plain assignment in this body (`value =
    # mo.group(kind)`) carries its RHS type into a later `yield <name>`,
    # exactly as the emitter declares it -- see
    # `_overlay_local_assign_types`. Runs AFTER the delegate loop-var
    # overlay above, whose entries it must not replace.
    known = _overlay_local_assign_types(
        fn, known, self_fields, async_api, closure_api,
        known_structs=known_structs, dict_val_types=dict_val_types,
        method_return_types=method_return_types,
        fn_return_types=fn_return_types,
        self_struct_ctype=self_struct_ctype,
        module_global_types=module_global_types)
    # `if isinstance(top, tuple): yield top` -- a bare `yield <name>` under an
    # `isinstance(<name>, tuple)` guard yields a TUPLE (a boxed `MojoList *`)
    # whatever the name's inferred type is: Lib/os.py's `walk` pops `top` off a
    # heterogeneous stack (a path string or a pushed `(top, dirs, nondirs)`
    # tuple), and its bottom-up path yields the popped tuple beside the
    # top-down `yield top, dirs, nondirs`.
    _tuple_guarded = _tuple_guarded_bare_yields(fn)
    ctype = None
    # True while the promise type is int64_t SOLELY because of
    # `yield from <opaque word iterator>` sites (see
    # `_yield_from_is_opaque_word_iterator`). Such a site's elements are
    # whatever the word holds at run time, so a `MojoList *` promise decided
    # by a tuple-yield site (or a tuple-yielding delegate) wins: emission
    # casts each word to `MojoList *` (the boxed tuple list it points at).
    # A plain `yield <value>` makes this False — a generator that really
    # mixes scalars and tuples still refuses below.
    _word_only = False
    # True once two DIFFERENT struct-pointer yields have joined into the tagged
    # word (see the struct-join arm below). From then on EVERY yield must be a
    # struct pointer: a bare, None or scalar yield would otherwise match the
    # 'int64_t' sentinel by equality and be read as a struct word.
    _struct_join = False
    for n in _walk_own_body(fn.body):
        if isinstance(n, YieldExpr):
            if n.value is None:
                if _struct_join:
                    return None
                if ctype is None:
                    ctype = 'int64_t'
                continue
            if id(n) in _tuple_guarded:
                t = 'MojoList *'
            elif isinstance(n.value, TupleExpr):
                if any((isinstance(el, (TupleExpr, ListExpr, DictExpr, SetExpr)) for el in n.value.elements)):
                    return None
                t = 'MojoList *'
            elif isinstance(n.value, (ListExpr, DictExpr, SetExpr)):
                return None
            else:
                t = _infer_simple_expr_ctype(n.value, known, self_fields, async_api, closure_api, known_structs, dict_val_types, method_return_types, fn_return_types, self_struct_ctype=self_struct_ctype, module_global_types=module_global_types)
                # DirEntry.name/path and fsencode words are runtime int64_t words
                # but semantically string/bytes pointers; treat as char * for yield
                # type unification/boxing in generators.
                if (isinstance(n.value, CallExpr) and isinstance(n.value.func, IdentExpr)
                        and n.value.func.name in ('mojo_dirent_name', 'mojo_dirent_path', 'mojo_fsencode_w')):
                    t = 'char *'
                if t is None:
                    t = 'int64_t'
            # A concrete-value yield is not a word-iterator site: the promise
            # must be decided by real types from here on (see the
            # `_word_only` declaration above).
            _word_only = False
            if _struct_join:
                if not _is_known_struct_ptr_ctype(t, known_structs):
                    return None
                continue
            if ctype is None:
                ctype = t
            elif ctype != t:
                if 'MojoList *' in (ctype, t) and 'char *' in (ctype, t):
                    return None
                if (_is_known_struct_ptr_ctype(t, known_structs)
                        and TypeLattice.is_word(ctype)):
                    # A struct yield beside an unresolved word delegate
                    # (`yield from self.members` + `yield tarinfo`): the
                    # delegate's elements are boxed words at runtime, so
                    # they join the tagged-word promise exactly like a
                    # second struct type would.
                    _struct_join = True
                    continue
                if (_is_known_struct_ptr_ctype(ctype, known_structs)
                        and _is_known_struct_ptr_ctype(t, known_structs)):
                    # Two DIFFERENT struct pointers (`yield Table(..)` beside
                    # `yield Section(..)`): no single C pointer type holds both,
                    # so the promise becomes the TAGGED word. Each site is boxed
                    # by its struct (cpp_async._cpp_tag_struct_yield_sites) and
                    # the consumer reads the word through a class pattern.
                    ctype = 'int64_t'
                    _struct_join = True
                    continue
                if TypeLattice.is_cstr(ctype) or TypeLattice.is_cstr(t):
                    # Widen to the common `char *` representation ONLY when
                    # both sides are pointer-shaped — which is all the
                    # coroutine's single promise slot can hold (a struct
                    # pointer and a string are both pointers; an int and a
                    # string are not). The scalar/pointer mismatch widened
                    # here too, and the int side then failed to convert at
                    # `co_yield`, so the shape died as a C++ error naming
                    # an internal type instead of as this generator's own
                    # refusal. Mirrors the mixed int/string check in
                    # coro.py's _generator_value_kind, which is what routes
                    # such a generator here in the first place.
                    if TypeLattice.ends_in_star(ctype) and TypeLattice.ends_in_star(t):
                        ctype = 'char *'
                    else:
                        return None
                else:
                    return None
        elif isinstance(n, YieldFromExpr):
            if isinstance(n.value, CallExpr) and isinstance(n.value.func, IdentExpr) and (n.value.func.name == fn.name):
                continue
            _word_iter = _yield_from_is_opaque_word_iterator(
                n, generator_api, local_elem_types, known)
            # `yield from walk(root)` where `walk` is a PARAMETER holding a
            # callable as a word: what the call yields is an unsolved word.
            if (isinstance(n.value, CallExpr) and isinstance(n.value.func, IdentExpr)
                    and known is not None
                    and TypeLattice.is_word_or_cstr(known.get(n.value.func.name))
                    and n.value.func.name in {_p[0] for _p in (fn.params or [])}):
                t = 'int64_t'
            # The same for a word bound by unpacking a module function's returned
            # tuple (`_, render = build_section(...)`, then `yield from render()`):
            # `cpp_core._cpp_dyn_call_expr` drives it as a dynamic call whose
            # elements are words.
            elif (isinstance(n.value, CallExpr) and isinstance(n.value.func, IdentExpr)
                    and known is not None
                    and TypeLattice.is_word(known.get(n.value.func.name))
                    and _is_tuple_unpacked_call_word(fn, n.value.func.name)):
                t = 'int64_t'
            else:
                t = _yield_from_delegate_ctype(n, generator_api, field_elem_types,
                                               local_elem_types,
                                               generator_method_api,
                                               self_struct_name,
                                               nested_generator_api,
                                               outer_fn_name,
                                               known,
                                               home_generator_api,
                                               imported_symbols,
                                               module_alias_names,
                                               known_structs)
            if t is None:
                return None
            if ctype is None:
                ctype = t
                _word_only = _word_iter and TypeLattice.is_word(t)
            elif ctype == t:
                if TypeLattice.is_word(t) and not _word_iter:
                    _word_only = False
            else:
                if _word_iter and TypeLattice.is_word(t) and TypeLattice.is_list(ctype):
                    # The word iterator's elements ARE the boxed tuple lists
                    # this generator already yields (the `_iter_filenames`
                    # `yield from items` shape: `items` is a first-class
                    # iterator over the 4-tuples another site yields).
                    # Nothing to change here; emission casts the word.
                    pass
                elif _word_only and TypeLattice.is_word(ctype) and TypeLattice.is_list(t):
                    ctype = t
                    _word_only = False
                elif 'MojoList *' in (ctype, t) and 'char *' in (ctype, t):
                    return None
                elif (_is_known_struct_ptr_ctype(ctype, known_structs)
                        and TypeLattice.is_word(t)):
                    # Mirror of the YieldExpr arm's promotion: an
                    # unresolved-word delegate beside an established
                    # struct-pointer promise joins the tagged word.
                    ctype = 'int64_t'
                    _struct_join = True
                elif TypeLattice.is_cstr(ctype) or TypeLattice.is_cstr(t):
                    # Widen to the common `char *` representation ONLY when
                    # both sides are pointer-shaped — which is all the
                    # coroutine's single promise slot can hold (a struct
                    # pointer and a string are both pointers; an int and a
                    # string are not). The scalar/pointer mismatch widened
                    # here too, and the int side then failed to convert at
                    # `co_yield`, so the shape died as a C++ error naming
                    # an internal type instead of as this generator's own
                    # refusal. Mirrors the mixed int/string check in
                    # coro.py's _generator_value_kind, which is what routes
                    # such a generator here in the first place.
                    if TypeLattice.ends_in_star(ctype) and TypeLattice.ends_in_star(t):
                        ctype = 'char *'
                    else:
                        return None
                else:
                    return None
        elif isinstance(n, ReturnStmt):
            if not include_returns:
                continue
            if n.value is None:
                continue
            # `self_struct_ctype` forwarded exactly as the YieldExpr arm
            # above does: a bare `return self` in a METHOD resolves the
            # receiver's real struct-pointer type (Lib/contextlib.py's
            # `async def __aenter__(self): return self`), not None --
            # without it the ReturnStmt arm dropped the one argument that
            # tells `_infer_simple_expr_ctype` what `self` is, so the
            # async unit's value-ctype walk came back None and the whole
            # function was refused.
            t = _infer_simple_expr_ctype(n.value, known, self_fields, async_api, closure_api, known_structs, dict_val_types, method_return_types, fn_return_types, self_struct_ctype=self_struct_ctype, module_global_types=module_global_types)
            if t is None or _struct_join:
                return None
            if ctype is None:
                ctype = t
            elif ctype != t:
                # A comparison is a `_Bool` (see _COMPARISON_OPS), and a
                # `return x < 3` beside `return 0` must still join: a bool and a
                # word share one int64_t slot, the same rule the slot merge
                # applies (`{int64_t, _Bool}` -> int64_t).
                if {ctype, t} == {'int64_t', '_Bool'}:
                    ctype = 'int64_t'
                else:
                    return None
    return ctype


def _dict_literal_spread_operand(key_expr):
    """The mapping a `**expr` pair spreads, or None if this pair is not one.

    PEP 448 mapping unpacking is spelled by the parser as a PAIR whose KEY is
    a `UnaryOp(op='**', operand=<mapping>)` and whose VALUE is the `NoneType`
    sentinel — `fire_compiler.py`'s `_parse_dict_entry`, and
    `myinterpreter.py`'s `eval_DictLiteral` (whose docstring states the
    convention) is the reference reading of it. `value is None` is the
    discriminator, not the key's type, because a `{**d}` pair and a real
    `{k: v}` pair both have an expression in the key slot.

    Lives here rather than in the backend module that first needed it because
    two of them ask: the dict literal's STORE asks for the operand (it calls
    `mojo_dict_update` with it) and `dict_literal_val_ctype` asks only whether
    the pair is one (a spread pair carries no value sample).
    """
    if isinstance(key_expr, UnaryOp) and key_expr.op == '**':
        return key_expr.operand
    return None


def _is_dict_spread_pair(key_expr) -> bool:
    """True when a dict-literal pair is a `**spread` pair.

    The DECISION half of `_dict_literal_spread_operand`, as a real bool. The
    operand helper returns None for an ordinary pair, and `is None` / `is not
    None` on that return is not reliable on the self-hosted path: the erased
    None comes back as the word 0 and tests the wrong way, so every ordinary
    `{k: v}` pair was skipped as a spread (dict value types were never
    sampled, and `{"a": "x"}` lowered to an empty dict plus a bogus
    `mojo_dict_update(d, NULL)` -- `containers/22_dict_setdefault_update.py`).
    Callers that only need the yes/no ask this instead.
    """
    if isinstance(key_expr, UnaryOp) and key_expr.op == '**':
        return True
    return False


def dict_value_kind(gen, node):
    """The kind a dict VALUE node stores under, or None when the node does not say.

    Only KNOWN kinds answer: a literal, a float- or str-typed expression, or a registered struct pointer. Anything
    else is None, which joins nothing (see `dict_kind_join`), so an unknown value never turns a dict into `mixed`.
    `'none'` is the None literal; it is a kind of its own, so `{'n': None, 'z': 0}` is mixed.
    """
    if node is None:
        return None
    if gen._is_none_literal(node):
        return 'none'
    if isinstance(node, BoolLiteral):
        return '_Bool'
    if isinstance(node, IntLiteral):
        return 'int64_t'
    if isinstance(node, FloatLiteral):
        return 'double'
    if isinstance(node, StringLiteral):
        # A BYTES literal is the same node class with `is_bytes` set; the
        # dict stores a `MojoBytes *` and `.get`/`d[k]` need the bytes
        # readers (`len`, repr, `==`), not the `char *` ones.
        return 'MojoBytes *' if getattr(node, 'is_bytes', False) else 'char *'
    _vt = _elem_name(gen._quick_type(node))
    if _vt in _FLOAT_TYPES:
        return 'double'
    if TypeLattice.is_cstr(_vt):
        return 'char *'
    # A bool-typed EXPRESSION (`o = n > 100`, `{"k": o}`) is the same kind as
    # a `True`/`False` literal: without this it answered None (unknown), so a
    # literal mixing it with a str value was typed `char *` and `d["k"]` read
    # the bool slot as a string (None).
    if TypeLattice.is_bool(_vt):
        return '_Bool'
    # A CONTAINER value kind (`{'a': [1]}`, `{'a': {'n': 1}}`) is its own
    # answer: the dict stores the pointer and a `.get`/`d[k]` read must know
    # the reader (len/subscript/repr), not treat it as an int64 word.
    #
    # BYTES is a container-shaped value too: `d = {"a": b"xy"}` stores a
    # `MojoBytes *`, and `.get` must return that pointer so `len`/`print`/`==`
    # use the bytes readers instead of an int64 word (which printed the
    # pointer). `_ldm_get`'s container arm and `mojo_bytes_repr`'s NULL arm
    # (a miss prints `None`) are the other two halves.
    if _vt and (TypeLattice.is_list(_vt) or TypeLattice.is_dict(_vt)
                or TypeLattice.is_set(_vt) or TypeLattice.is_bytes(_vt)):
        return _vt
    if _vt and TypeLattice.ends_in_star(_vt) and gen.struct_field_types.get(_base_ctype(_vt)):
        return _vt
    return None


def dict_kind_join(a, b):
    """The join of two dict value kinds: an unknown (None) side joins to the other; equal kinds stay; two different
    kinds are 'mixed', because no single accessor reads both. Used by every writer of a dict's value type, so a
    literal and a later store cannot disagree about the same dict."""
    # Truthiness for "unknown" and a typed text compare for "equal": self-hosted,
    # an untyped `None` is the erased word 0 (`is None` is unreliable) and `a == b`
    # between untyped strings compares ADDRESSES, so two equal container kinds
    # (each a freshly built `'MojoList *'`) joined to 'mixed' -- and
    # `{"a": (1, "x"), "b": (None, "y")}` was read through the boxed accessor.
    if not a:
        return b
    if not b:
        return a
    if _kind_text_eq(_as_str(a), _as_str(b)):
        return a
    return 'mixed'


def _kind_text_eq(x: str, y: str) -> bool:
    """Text equality of two dict value kinds; typed `str` parameters on purpose (see `dict_kind_join`)."""
    if x == y:
        return True
    return False


def dict_store_kind_join(prev, kind):
    """The dict VALUE kind after one store of `kind` into a dict whose recorded
    kind is `prev`; `prev` unchanged when the store says nothing (`kind` None).

    THE definition of the store-side join, beside `dict_kind_join` which it
    builds on, because BOTH writers of a dict's value kind have to reach the
    same answer for the same store:

    * the emission-time store (`emit_stmts._join_dict_store`), which owns the
      per-function `None` bookkeeping and derives 'mixedbox' from it;
    * Phase 1.7's global pre-scan (`module_gen`'s `_phase17_store_hits` loop),
      which has no per-store ordering but must not answer LESS than the store
      path does — a module-level `d = {'a': 's'}` followed by `d['b'] = 2` is
      'mixed' there too, not the literal's `char *`, or a global bind read from
      that dict is declared `char *` and its arithmetic becomes string
      concatenation (the `toplevel_str_then_int_arith` cases in
      `test_dict_mixed_join.py`).

    The `int64_t`-beside-a-struct-pointer rule is the emission path's, moved
    here rather than copied: a recorded `int64_t` is the STORAGE default (an
    empty-literal default or an untyped first store), not evidence of an
    integer value, so joining it with a real struct pointer would turn the
    dict 'mixed' and `players["ann"].win()` could no longer resolve to the
    class method. A struct pointer strictly says more than the default, so it
    REPLACES it. Deliberately narrow: only a non-`char *` pointer kind, so a
    genuine `{'a': 1}` beside `d['b'] = 's'` still joins to 'mixed' (and must:
    the read is boxed for both slots).
    """
    if kind is None:
        return prev
    if (TypeLattice.is_int_word(prev) and TypeLattice.ends_in_star(kind)
            and not TypeLattice.is_cstr(kind)):
        prev = None
    joined = dict_kind_join(prev, kind)
    if TypeLattice.is_bool(joined):
        joined = 'int64_t'
    return joined


def _dict_literal_first_sample_ctype(gen, pairs) -> str:
    """The first-sample rule a literal used before the join (kept for literals with no known value kind)."""
    """The dict VALUE ctype a `{k: v, ...}` LITERAL stores under, by the
    first-pair sample rule the dict-literal lowering has always used.

    ONE definition of that rule, because two callers need it and they must
    not drift: `_lower_dict_literal` (which stamps the answer onto the temp
    it allocates) and `module_gen.py`'s cross-call dict-value contract
    (which stamps the same answer onto a CALLEE's unannotated parameter, from
    a literal written at the call site instead — `f({"x": "1"})`). With two
    copies, a call site's contract and the literal's own lowering could
    disagree about the very dict they describe, and the parameter would be
    typed one way while the argument is stored another.

    Deliberately still a single SAMPLE rather than a join over every pair:
    this dict representation has one `int64_t` slot plus a per-slot `kind`
    tag, so a heterogeneous `{'x': 1, 'y': 's'}` has no single value type to
    record anyway, and widening it to a join would be a decision about that
    representation rather than about type inference.

    The FIRST pair that CARRIES A VALUE, not `pairs[0]`: a `**spread` pair's
    value slot is the NoneType sentinel (see
    `_dict_literal_spread_operand`), so `{'a': 1, **d}`'s leading pair is not a
    value sample and `_quick_type(None)` says nothing about the dict. Sampling
    it recorded `int64_t` for a dict whose real values are strings.
    """
    for _pair in (pairs or ()):
        if _is_dict_spread_pair(_pair[0]):
            continue
        _vt = _elem_name(gen._quick_type(_pair[1]))
        if _vt in _FLOAT_TYPES:
            return 'double'
        if TypeLattice.is_cstr(_vt):
            return 'char *'
        # A STRUCT value is nameable, and naming it is what the container half
        # of the repr machinery needs: the store (`emit_dict_int_value_store`)
        # already records the struct's repr shim on the dict and hands it to
        # every list the dict goes on to build (`mojo_dict_values`,
        # `mojo_dict_items`), but a reader chooses a WALKER from this table,
        # and `int64_t` picks `mojo_repr_list_ints` — so the struct's own
        # `__repr__` was asked for at the store and then not consulted, and
        # the value printed as its own pointer decimal.
        #
        # Measured on the shape that isolates it, because the dict's OWN repr
        # was already right in both halves and only the derived list differed:
        #
        #     p = P("a"); d = {}; d['k'] = p; print(d.values())   # [R<a>]
        #     e = {"k": p};                          print(e.values())  # pointer
        #
        # `dict_literal_val_ctype` is the only difference: the subscript store
        # records the value type itself, and the literal's sample could not
        # name a struct at all. Restricted to a REGISTERED struct (the same
        # `struct_field_types` test `struct_elem_repr_shim` makes, and for the
        # same reason: a ctype that merely ends in ` *` is a container or a
        # runtime type whose accessor rules are a separate question), so no
        # scalar, `char *`, bytes or container answer changes.
        if TypeLattice.ends_in_star(_vt) and gen.struct_field_types.get(_base_ctype(_vt)):
            return _vt
        return 'int64_t'
    return 'int64_t'


def dict_literal_val_ctype(gen, pairs) -> str:
    """The dict VALUE ctype a `{k: v, ...}` literal stores under: the join of every value's known kind (see
    `dict_value_kind`). 'mixed' when the values disagree, so reads take the boxed path; 'mixedbox' when a
    `None` is one of them (its slot IS the shared box, which the identity read must ask -- see
    `emit_infra._DICT_VAL_MIXEDBOX_MARKER`). A literal whose values are all unknown keeps the first-sample
    rule. Callers: `_lower_dict_literal` and `module_gen`'s cross-call contract, which both use this one
    definition."""
    kind = None
    saw_none = False
    for _pair in (pairs or ()):
        if _is_dict_spread_pair(_pair[0]):
            continue
        _vk = dict_value_kind(gen, _pair[1])
        if _vk and _kind_text_eq(_as_str(_vk), 'none'):
            saw_none = True
        kind = dict_kind_join(kind, _vk)
    if kind and _kind_text_eq(_as_str(kind), 'mixed'):
        # A `None` among the values is the BOX (the literal stores it with
        # `mojo_dict_set_none`), so reads must ask the slot's kind; that is
        # 'mixedbox' (see `emit_infra._DICT_VAL_MIXEDBOX_MARKER`). A mix with
        # no None ('mixed') reads as the boxed word too, but never claims
        # its None convention.
        return 'mixedbox' if saw_none else 'mixed'
    if TypeLattice.is_bool(kind):
        return 'int64_t'
    if kind and _kind_text_eq(_as_str(kind), 'none'):
        # Every value is `None`: the slot is kind 'n', so the read must take
        # the boxed accessor and `d[k] is None` must ask the kind. The
        # first-sample ctype below would claim an int domain.
        return 'mixedbox'
    if kind:
        return _as_str(kind)
    return _dict_literal_first_sample_ctype(gen, pairs)


def _struct_name_of(ctype) -> str:
    """Extract the bare struct name from a C type like 'const Foo *' → 'Foo', or
    from its tag spelling 'struct Foo *' → 'Foo' (a struct private to another
    unit is typed that way in an import signature).

    `ctype` may be a `Type` (stage 4's element/type flow hands one over); a
    text-only `.startswith` on it would raise."""
    s = _elem_name(ctype)
    if s.startswith('const '):
        s = s[6:]
    if s.startswith('struct '):
        s = s[7:]
    # Strip every trailing `*`/space, not one `' *'` occurrence:
    # `'char **'` (the canonical pointer-to-pointer spelling stage 4's
    # `Type` -> `.name` view produces) and `'char * *'` (the codegen's older
    # one) must both answer `'char'`. `replace(' *', '')` left `'char*'` for
    # the former, which the method dispatcher then treated as a struct name.
    while s and (s[-1] == '*' or s[-1] == ' '):
        s = s[:-1]
    return s.strip()

def is_bound_method_value(gen, node, obj_ctype: str) -> bool:
    """True when `node` is `recv.method` read as a VALUE (not called).

    `obj_ctype` is the C type of `node.obj` and is passed in because the two
    callers look a bare name up in different tables -- the closure pre-pass in
    the function's own locals, the Phase 1.7 global scan in the module globals.
    The answer is the one `_lower_MemberExpr` gives when it routes to
    `_lower_bound_method_value`: the receiver is a user struct, the method is
    registered for it, and the name is not a data field. `_quick_type` cannot
    answer this -- for such a node it reports the method's RETURN type (the
    estimate `_infer_return_type` wants for a property-shaped read), so a
    caller that stores the value in a slot typed by `_quick_type` declares a
    `MojoBoundMethod *` as the method's `int`/`_Bool` result and truncates the
    pointer."""
    if not (isinstance(node, MemberExpr) and isinstance(node.obj, IdentExpr)):
        return False
    if not TypeLattice.ends_in_star(obj_ctype):
        return False
    owner = _struct_name_of(obj_ctype)
    return (f"{owner}_{node.member}" in gen.func_return_types
            and node.member not in gen.struct_field_types.get(owner, {}))


def struct_has_user_repr(gen, sn) -> bool:
    """Whether struct `sn` defines a `char *`-returning `__repr__`.

    The one gate for a struct's repr shims (`_mojo_repr_<S>` /
    `_mojo_elem_repr_<S>`): `_emit_reflection_dispatch` puts it on the
    struct's own repr body, and the reflection emitter admits a struct with NO
    fields into its helper set only when it passes. A fieldless struct with a
    user `__repr__` otherwise has no shim, so a container of it prints the
    object's address (its element is an int64_t word with no repr behind it).
    `struct_elem_repr_shim` asks the same question at the store, so the store
    and the emitter cannot disagree."""
    return TypeLattice.is_cstr(
        gen.func_return_types.get(gen._struct_method_csym(sn, '__repr__', '')))


def struct_repr_dump_struct(gen, ctype) -> str:
    """The struct name whose generated `_mojo_repr_<S>` field dump this unit
    emits for a struct-pointer `ctype`, else ''.

    The ONE decision behind "may this unit name a struct's repr dump, and is
    one emitted for it", shared by the two places that write such a name into
    the generated C: `print(obj)` (which calls `_mojo_repr_<S>` directly) and
    `struct_elem_repr_shim` (whose element shim falls back to it). Asking the
    question twice is what makes the answers drift, and one of the copies going
    stale is how `struct_field_types[struct]` being non-empty stopped being the
    same question as "a dump exists": the emitter's `reflect_structs` is
    narrower (it also requires the struct to be emitted and allocated in this
    unit), so a caller named `_mojo_repr_TrieNode` in a module that never emits
    it and the self-host closure failed to LINK with
    `'_mojo_repr_TrieNode' undeclared` (ast_rewriter.py). The request is
    therefore recorded in `gen._elem_repr_needed` — the set
    `_emit_reflection_dispatch` reads — so the name written and the symbol
    emitted cannot disagree.

    A unit compiled with `emit_struct_defs=False` emits no reflection preamble
    of its own, so it must not name a dump either -- unless its output is
    spliced into a root unit that does (`_elem_repr_hosted`, set by
    `emit_resolve` for an inline import, which also shares the root's
    `_elem_repr_needed` so the request reaches the preamble that emits it).
    That is why the answer is '' for any other unit, checked BEFORE anything is
    recorded.

    Answers '' for a ctype that is not a struct pointer, and for a struct with
    neither a field table nor a user `__repr__` (the reflection emitter gives
    those no helper).
    """
    ctype = _elem_name(ctype)
    if not (getattr(gen, 'emit_struct_defs', False)
            or getattr(gen, '_elem_repr_hosted', False)):
        return ''
    if not ctype or not TypeLattice.ends_in_star(ctype):
        return ''
    sn = _base_ctype(ctype)
    if not sn or not _struct_name_of(ctype):
        return ''
    if not (gen.struct_field_types.get(sn) or struct_has_user_repr(gen, sn)):
        return ''
    gen._elem_repr_needed.add(sn)
    return sn


def struct_elem_repr_shim(gen, ctype) -> str:
    """`_mojo_elem_repr_<Struct>` for a CONTAINER-ELEMENT ctype, else ''.

    The one decision behind `mojo_list_set_elem_repr` (a list or tuple) and
    `mojo_dict_set_val_repr` (a dict, via its `kind == 5` slots). Which structs
    have an element shim, and the request that makes the preamble emit it, are
    `struct_repr_dump_struct`'s answer — the same gate the direct `print(obj)`
    spelling names, so the two call sites cannot drift.

    Returns the shim's NAME, which the caller hands to the runtime as a
    function pointer; the runtime calls it with the slot's word. Empty string
    for every other value type (int, str, bytes, a nested list, a dict), where
    the runtime's own per-slot reader is already right — that is what makes
    this a strict improvement and not a new dispatch to get wrong.

    Lives here, in the middle tier, rather than in the backend module that
    first needed it: the two containers ask the same question about the same
    ctype, and a copy per container is how the two drifted before.
    """
    sn = struct_repr_dump_struct(gen, ctype)
    if not sn:
        return ''
    return f'_mojo_elem_repr_{sn}'

def _struct_type_id(name: str) -> int:
    """Deterministic runtime type tag for a struct name — a pure function of
    the name, so the allocation site (which stamps this into the struct's
    leading `__mojo_type_id` field) and any isinstance(x, name) call site
    (which compares against it) always agree without a shared registry, even
    across separately-compiled modules. See mojo_read_type_tag in
    runtime/fire_runtime.c for the read side.

    Deliberately a plain `while`-loop over `name[i]` + `ord(c)`, NOT
    `for c in name` — the self-hosted compiler has no lowering for iterating
    a char* string (mojo_unsupported_iter, body runs zero times), which made
    the COMPILED _struct_type_id return 0 for every name and broke
    `type(x).__name__` dispatch / isinstance in the self-hosted backend."""
    h = 0
    i = 0
    n = len(name)
    while i < n:
        # Two names, not one rebound: `c = name[i]` is a `char *` and `c = ord(c)`
        # an int, and the compiled path fixes a local's C type at its first
        # binding -- so `h * 31 + c` was lowered as a STRING CONCATENATION
        # (`mojo_str_cat (str(h*31), c)`) and every struct tag the self-hosted
        # compiler computed differed from the reference's (`Point` = 77292912
        # in CPython, 1025687760 compiled), which is why no stage2 `.ci`
        # could ever equal stage1's.
        _ch = name[i]
        _code = ord(_ch)
        h = h * 31 + _code & 2147483647
        i = i + 1
    # A tag below 2**24 is also the first word of a NUL-terminated string of up
    # to three bytes (the text "P" reads as 80, the tag of a `class P`), which
    # the runtime would take for an instance of that struct. Byte 3 set to
    # \x01 puts it out of reach of any text.
    if h < 16777216:
        h = h | 16777216
    return h

# Type arguments already substituted into the instantiation unit being built
# (`monomorphize.instantiate` sets it for the duration of one unit): real types
# by construction, whatever they are spelled like.
_SUBSTITUTED_TYPE_ARGS: list = []


def _is_concrete_type_arg(ann: str, structs=None) -> bool:
    """Whether a generic type argument is a concrete type (Int64, String, a struct,
    DType.int64) rather than an unbound type parameter (T, U, T0, *Ts, Self.T,
    Self.Types[i]). Only concrete args may be instantiated — substituting one
    symbol for another never converges and blows up the elaborator.

    `structs` is the table of struct names the unit knows
    (`gen.struct_field_types`): a one-letter or letter-digit name (`P`, `V2`)
    is spelled like a type parameter, and is one only when no struct of that
    name exists."""
    if not isinstance(ann, str) or not ann:
        return False
    base = ann.split('[', 1)[0].strip()
    if base.startswith('Self') or base.startswith('*') or (not base):
        return False
    if (re.fullmatch('[A-Z][0-9]?', base)
            and (structs is None or base not in structs)
            and base not in _SUBSTITUTED_TYPE_ARGS):
        return False
    if _is_value_attribute_ref(base):
        return False
    return True


def _is_value_attribute_ref(base: str) -> bool:
    """Whether a type-argument base is an ATTRIBUTE of a value in scope —
    `exp.dtype` in `SIMD[exp.dtype, self.length]`, `self.length`, `x.y.z` —
    rather than a type name.

    A dotted name is a type when its LAST segment is a type name
    (`std.x.Int`, `DType.float64`: the head is a module or a type, and the
    tail is capitalised or a DType member). An attribute of a variable has a
    lowercase head (`self`, `exp`: the parameter the call sits in) and a
    lowercase tail (`dtype`, `length`). Before this check `exp.dtype` passed
    as concrete, so a `__pow__` body mentioning `SIMD[exp.dtype, self.length]`
    elaborated a bogus instance whose gcc errors were printed by a build that
    still exited 0.
    """
    if '.' not in base:
        return False
    if re.fullmatch(r'[A-Za-z_]\w*(\.[A-Za-z_]\w*)+', base) is None:
        return False
    head, last = base.split('.', 1)[0], base.rsplit('.', 1)[1]
    return head[0].islower() and last[0].islower()
_BRACKET_HEAD_RE = re.compile('\\b(?:fn|def)\\s+(\\w+)\\s*\\[')

def _matching_bracket(src: str, open_idx: int) -> int:
    """Index of the `]` closing the `[` at `open_idx`, counting nesting, or
    -1 if unbalanced. Skips string literals (single/double-quoted, with
    backslash escapes) so a bracket inside a default-value string can't
    throw off the depth count. Needed because a bracket parameter's type
    annotation routinely contains ITS OWN brackets — dict.mojo's
    `_write_dict_body[f_key: def(Self.K, mut Some[Writer]) thin, ...]` —
    and a naive capture truncated the list at that inner `]`,
    silently dropping every parameter declared after it (f_val) from
    _method_threaded_comptime_params registration."""
    depth, i, n = (0, open_idx, len(src))
    while i < n:
        c = src[i]
        if c in ('"', "'"):
            q = c
            i += 1
            while i < n:
                if src[i] == '\\':
                    i += 2
                    continue
                if src[i] == q:
                    break
                i += 1
        elif c == '[':
            depth += 1
        elif c == ']':
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1

def _bracket_param_type_annotations(gsrc: str, name: str, occurrence: int=0) -> dict:
    """For `def/fn name[p1: T1, p2: T2, ...](...)` (a method or free function
    with a bracket/comptime parameter list), map each bracket parameter name
    to its raw type-annotation text (e.g. {'func': 'def() capturing -> None'}
    or {'FuncType': 'def() -> None'}). Used to distinguish a FUNCTION-TYPED
    comptime bracket parameter (see _method_threaded_comptime_params) from an
    Int/Bool/other comptime parameter — a function-typed one carries no
    compile-time-varying information this codegen's monomorphization needs
    (it's always just an opaque callable pointer, regardless of which
    concrete function is bound at a given call site — see bugs/CODEGEN_
    device_context_captured_function_parameter_closures_broken.md's Repro 1),
    so it can be threaded through as an ordinary trailing C parameter instead
    of needing per-call-site specialization. Purely textual (mirrors
    elaborate.py's own `_HEAD`/`type_param_names`), since the parser itself
    only records comptime PARAM NAMES (FunctionDef.comptime_params), not
    their type annotations.

    `occurrence` selects the Nth (0-based) `def/fn name[...]` match in
    source order — REQUIRED when `name` is overloaded (multiple sibling
    definitions sharing one name, e.g. std/memory/span.mojo's two
    `binary_search_by` overloads with completely different bracket-parameter
    shapes): matching by name alone would always return the FIRST overload's
    bracket text regardless of which one is actually being processed,
    silently applying its parameter-threading decision to every sibling
    overload too. Returns {} if `name`'s `occurrence`-th match isn't found or
    has no bracket parameter list."""
    m = _BRACKET_HEAD_RE.search(gsrc)
    seen = -1
    while m:
        if m.group(1) == name:
            seen += 1
            if seen == occurrence:
                break
        m = _BRACKET_HEAD_RE.search(gsrc, m.end())
    if not m:
        return {}
    close = _matching_bracket(gsrc, m.end() - 1)
    if close == -1:
        return {}
    out = {}
    for part in _split_top_level_commas(gsrc[m.end():close]):
        part = part.strip()
        if not part or part in ('/', '*') or ':' not in part:
            continue
        pname, ptype = part.split(':', 1)
        out[pname.strip()] = ptype.strip()
    return out

def _used_idents_deep(node) -> set[str]:
    """Like _used_idents_node, but ALSO recurses into nested FunctionDef
    bodies (a nested closure's own free-identifier references count as
    "used" by the enclosing function too) — needed to detect a comptime
    bracket parameter that's referenced only inside a nested closure (e.g.
    device_context.mojo's `async def wrapper() capturing -> None: func()`,
    where `func` is the enclosing method's own comptime bracket parameter,
    never referenced directly in the method's own top-level body)."""
    if isinstance(node, FunctionDef):
        r = set()
        for b in node.body:
            r |= _used_idents_deep(b)
        return r
    if isinstance(node, list):
        r = set()
        for b in node:
            r |= _used_idents_deep(b)
        return r
    base = _used_idents_node(node)
    for attr in ('then_body', 'else_body', 'body', 'finally_body'):
        sub = getattr(node, attr, None)
        if isinstance(sub, list):
            for s in sub:
                base |= _used_idents_deep(s)
    for _elif in getattr(node, 'elifs', []) or []:
        for s in _elif[1]:
            base |= _used_idents_deep(s)
    for handler in getattr(node, 'handlers', []) or []:
        hbody = getattr(handler, 'body', None)
        if isinstance(hbody, list):
            for s in hbody:
                base |= _used_idents_deep(s)
    return base

def expr_provably_str(e) -> bool:
    """Recursive, pure. Is `e` an expression whose Python runtime value is
    provably a `str`?

    Sound transitive closure over the two string-producing binary operators:
    `%`-format yields str whenever the FORMAT (LHS) is a str literal, and `+`
    yields str whenever EITHER operand is a str (`str.__add__` rejects a
    non-str operand, so a literal str on either side proves both sides are
    str — which is what disambiguates this from list/tuple concatenation).

    Lives here, in the shared middle layer, rather than in the GIMPLE module
    pass that first needed it, because it is asked from two of them: the
    cross-call "this untyped slot may hold a string" evidence collector, and
    `_lower_LambdaExpr`, which runs at EMISSION time and so cannot reach
    anything the module pass computed. A predicate this load-bearing — every
    answer widens a parameter's evidence — must have exactly one
    implementation, or the two callers can disagree about whether a `char *`
    was observed and the disagreement is invisible."""
    if isinstance(e, StringLiteral):
        # NOT TstringLiteral: a t-string's runtime value is a Template,
        # not a str, so it proves nothing about a str slot — saying it
        # did widened evidence collectors to treat the template pointer
        # as `char *` text.
        return True
    if isinstance(e, BinaryOp):
        if e.op == '%':
            return expr_provably_str(e.left)
        if e.op == '+':
            return (expr_provably_str(e.left)
                    or expr_provably_str(e.right))
    return False


# The statement-lists a `class` statement can be nested inside. A tuple of
# names, not a dict of attribute name -> is-a-list: the walk has to try EVERY
# slot on every node type (only the statement types that carry one of them
# actually have it, and `getattr(..., None)` answers the rest), so the test is
# "does this attribute hold a statement list", not "is this node a kind that
# does". Written out rather than reusing the shared `_walk_ast`, for the
# reason `_gmi_collect_self_assigns`'s own nested-def descent documents:
# `_walk_ast` does not reliably recurse into a nested `StructDef`/`FunctionDef`
# self-hosted (the node is misclassified as a scalar leaf), so a walker built
# on it would find nested classes in the CPython shim and miss them under
# `mojoc`. Every consumer of "is there a class declared in here" has to be
# written out, so it is written out once here.
_NESTED_CLASS_BODY_SLOTS = (
    'body', 'then_body', 'else_body', 'finally_body', 'items',
)


def _gmi_nested_struct_defs(body, enclosing, out: list, top: bool = False,
                            params=None, frame=None) -> None:
    """Every `StructDef` written INSIDE `body`, in source order, as
    `[node, enclosing_key, params, frame]` QUADS rather than 2-tuples.

    The pairs are index-addressed by the one caller for the reason the rest of
    this file writes index loops instead of `zip()`: the self-hosted backend
    has no `zip()` lowering, and a 2-tuple unpack in a `for` header boxes both
    slots to `int64_t` — which here would box the `StructDef` POINTER (losing
    the node) and the string (losing the name). A list element read by index
    keeps each slot's own type.

    Recursive over the statement-lists a class can hide in: a plain function
    body, an `if`/`else`/`while`/`for`/`try`/`with`/`match` body, and a nested
    `def` or `class` body. `enclosing` is the `current_func_name`-shaped key of
    the innermost enclosing function — which is exactly the value
    `current_func_name` holds while that function's body is lowered, so the
    rename map the caller builds is keyed the same way the constructor call
    site reads it. `top` is True only for the module-level statement list,
    whose classes are already module scope and must not be collected again.

    `params` is the parameter list (`(name, annotation)` slots) of the
    innermost enclosing function or method, or None at module level. It is
    carried so a class-level attribute whose value is a bare parameter name
    can take its C type from that parameter's annotation
    (a `str` parameter used to read back as a pointer-sized int).

    `frame` is the innermost enclosing `FunctionDef`/method NODE (the frame
    whose body declares the class), or None when the caller does not need it.
    The class-capture pass reads it to decide whether a captured name is
    LOCAL TO THE CLASS-DECLARING FRAME (`_gmi_capture_nested_class_enclosing_
    reads`): a name owned by the same nested `def` that writes the `class`
    statement is boxed in THAT lifted frame, not in the outermost one. Slot 3
    is append-only for the same reason slot 2 was -- every other consumer
    indexes `[0]`/`[1]`/`[2]`.
    """
    for _nc in (body or []):
        if isinstance(_nc, StructDef):
            if not top:
                out.append([_nc, enclosing, params, frame])
            # A struct METHOD's enclosing key is `current_func_name`, which the
            # method emitter sets to `<struct>_<method>` — the class's own name
            # with no enclosing-function prefix (`closures.discover_closures`
            # composes it the same way).
            _cname = _as_str(_nc.name)
            for _ncm in (_nc.methods or []):
                if isinstance(_ncm, FunctionDef):
                    _gmi_nested_struct_defs(
                        _ncm.body, _cname + '_' + _as_str(_ncm.name), out,
                        False, _ncm.params, _ncm)
            # Classes declared in THIS struct's own body (`class _Section`
            # inside `class HelpFormatter`, retained by the parser on
            # `nested_structs`): collected like function-nested classes
            # (the hoist lifts them to module scope), with slot 4 naming
            # the enclosing struct so the hoist can record the parent for
            # `self.<Nested>(...)` resolution. No enclosing function, so
            # params/frame are None (no capture pass applies).
            for _nns in (getattr(_nc, 'nested_structs', None) or []):
                if isinstance(_nns, StructDef):
                    out.append([_nns, _cname, None, None, _cname])
                    _nns_name = _as_str(_nns.name)
                    for _nnm in (_nns.methods or []):
                        if isinstance(_nnm, FunctionDef):
                            _gmi_nested_struct_defs(
                                _nnm.body, _nns_name + '_' + _as_str(_nnm.name),
                                out, False, _nnm.params, _nnm)
            continue
        if isinstance(_nc, FunctionDef):
            # A nested `def` is LIFTED as `<outer>_<name>`, and `current_func_name`
            # is the lifted name while its body is lowered — so the key
            # composes rather than replacing. `closures.discover_closures`'s
            # `lifted = f"{outer_name}_{inner.name}"` is the other half of
            # that fact.
            _gmi_nested_struct_defs(
                _nc.body,
                enclosing + '_' + _as_str(_nc.name) if enclosing else _as_str(_nc.name),
                out, False, _nc.params, _nc)
            continue
        if isinstance(_nc, IfStmt):
            _gmi_nested_struct_defs(_nc.then_body, enclosing, out, False, params, frame)
            # `elifs` is a list of (condition, body) PAIRS, so the body is an
            # indexed slot read and not another statement list — the same
            # shape `_gmi_collect_self_assigns` walks.
            # `list(...)` copy, not an index off the field: a list field
            # that a pass re-stored through an untyped word reads back as a
            # BOXED list, which `list()` unwraps and `elifs[i]` does not.
            _nc_elifs: list = list(_nc.elifs or [])
            for _nce in range(len(_nc_elifs)):
                _gmi_nested_struct_defs(_nc_elifs[_nce][1], enclosing, out, False, params, frame)
            _gmi_nested_struct_defs(_nc.else_body, enclosing, out, False, params, frame)
            continue
        if isinstance(_nc, MatchStmt):
            for _ncmc in (_nc.cases or []):
                _gmi_nested_struct_defs(
                    getattr(_ncmc, 'body', None), enclosing, out, False, params, frame)
            continue
        for _slot in _NESTED_CLASS_BODY_SLOTS:
            _gmi_nested_struct_defs(
                getattr(_nc, _slot, None), enclosing, out, False, params, frame)


def _hbn_add_target(bound: set, t) -> None:
    """Hoisted out of `_helper_bound_names` (was a recursive nested
    closure) — the lifted-closure-env determinism fix. `bound` (set)
    threaded and annotated.

    Bound NAMES, not slots, so this is `for_target_names` (the shared leaf
    walk) with the `*` stripped — the same shape
    `mojo/middle/boundnames.py::_lbn_target_names` needs, and the same
    reason: the previous private copy did a bare `s[1:-1].split(',')`, which
    tore a nested target into paren-carrying fragments and — because it
    recursed on the paren branch only — could not tell `'(a)'` from a
    1-tuple `'(a,)'`."""
    if isinstance(t, str):
        for name in for_target_names(t):
            if name:
                bound.add(name.lstrip('*').strip())
        return
    if isinstance(t, IdentExpr):
        bound.add(t.name)
        return
    if isinstance(t, (TupleExpr, ListExpr)):
        for e in t.elements:
            _hbn_add_target(bound, e)


def _binding_node_names(n) -> set:
    """Names that ONE node of a helper's own body binds (see
    `_helper_bound_names` for the full list of binding forms). Per-node so
    a caller can count binding SITES, not just the set of names."""
    bound: set = set()
    if isinstance(n, AssignStmt):
        _hbn_add_target(bound, n.target)
    elif isinstance(n, AugAssignStmt):
        _hbn_add_target(bound, n.target)
    elif isinstance(n, MultiAssignStmt):
        for t in (n.targets or []):
            _hbn_add_target(bound, t)
    elif isinstance(n, WalrusExpr):
        bound.add(n.name)
    elif isinstance(n, BinaryOp) and getattr(n, 'op', None) == ':=' and isinstance(getattr(n, 'left'), IdentExpr):
        bound.add(n.left.name)
    elif isinstance(n, ForStmt):
        _hbn_add_target(bound, n.target)
    elif isinstance(n, VarDecl):
        bound.add(n.name)
    elif isinstance(n, WithStmt):
        for it in n.items:
            if isinstance(it.alias, str):
                bound.add(it.alias)
            elif isinstance(it.alias, IdentExpr):
                bound.add(it.alias.name)
    elif isinstance(n, TryStmt):
        for h in (n.handlers or []):
            if getattr(h, 'name', None):
                bound.add(h.name)
    return bound


def module_qualifier(q: str) -> str:
    """The ONE module-string -> C-qualifier sanitization every cross-module
    registry key and symbol prefix in this codegen must agree on.

    Every one of these keys is written by ONE half of the compiler and read
    by the OTHER (a defining module registering its own signature/struct/-
    generator under a `(home, name)` key; an importing module looking that
    same key up to mangle its call site to the same symbol). Two internally
    consistent but MUTUALLY DISAGREEING spellings of one module therefore
    do not fail loudly — they make a lookup MISS, and a miss silently
    falls through to a worse tier (the shared bare-name slot, all-int64_t
    param types) whose overload hash then differs from the definition's,
    producing `implicit declaration of function '<name>_<suffixA>'; did you
    mean '<name>_<suffixB>'?` at g++ time.

    That is exactly what happened for every module whose name carries a
    leading depth dot AND an underscore of its own — the overwhelmingly
    common `from . import _common` / `from ._regexes import ...` shape.
    The leading-dot strip is load-bearing, NOT cosmetic:
      `'._common'` -> lstrip-then-substitute -> `_common`   (correct)
                   -> substitute-only        -> `__common`  (a key nothing
                                                     will ever look up)
    `._regexes` happens to agree under both (`_regexes` either way), which
    is why the bug read as "sometimes it works" rather than "always
    broken".

    Callers that additionally need the per-compile `_inline_module_qualifiers`
    remap keep doing that lookup themselves (it needs a `gen`; this is a pure
    string function on purpose, so both the reference side and the defining
    side can call it without one).

    Consolidated out of four near-identical private copies
    (`_func_qualifier._sanitize_qualifier`,
    `_struct_method_qualifier._sanitize_qualifier`,
    `_cpp_sanitize_module_qualifier`, and the inline chain in `_local_def_pts`
    / `_imported_def_pts`), two of which omitted the lstrip. One
    implementation, so the halves cannot drift again.
    """
    if not q:
        return q
    return q.lstrip('.').replace('.', '_').replace('-', '_')

# ── moved from backend_gimple/cpp_async.py (2026-11-03) ──────────────────────────
# Pure helpers that cpp_core.py and middle/coro.py call through a lazily imported
# `cpp_async` alias. That module sits in an import cycle with both, so the
# self-hosted closure lowered those calls before cpp_async registered anything
# and stubbed them (`bootstrap-stage1-transitive` rejects that). A leaf module
# has no such ordering problem.

def _cpp_word_of_kind(ctype: str, expr: str) -> str:
    """`expr` (of scalar C++ type `ctype`) as ONE tagged int64_t word, the form
    every consumer renders by the kind the box carries: a double as
    `mojo_box_from_double`, a bool as `mojo_box_from_bool`, a string as
    `mojo_box_from_str`, None as `mojo_box_none()`, and an int as itself. The
    single mapping both a tagged yield slot (`_cpp_tag_yield_sites`) and a
    tagged operand of `and`/`or` (`cpp_core._cpp_tagged_operand_word`) use."""
    if TypeLattice.is_none_type(ctype):
        return "mojo_box_none()"
    if TypeLattice.is_double(ctype):
        return f"mojo_box_from_double((double)({expr}))"
    if TypeLattice.is_bool(ctype):
        return f"mojo_box_from_bool((int64_t)({expr}))"
    if TypeLattice.is_cstr(ctype):
        # boxed by kind like the others: a raw pointer is only read as a
        # string when the runtime registered it (a C++ literal is not)
        return f"mojo_box_from_str((char *)({expr}))"
    if TypeLattice.is_bytes(ctype):
        return f"(int64_t)(intptr_t)({expr})"
    return f"(int64_t)({expr})"


_FSTRING_FIELD_RE = re.compile(r"\{([^{}]*)\}")
_FSTRING_QUOTED_RE = re.compile(r"'[^']*'|\"[^\"]*\"")
_FSTRING_NAME_RE = re.compile(r"(?<![\w.])([A-Za-z_]\w*)")


def _fstring_field_names(node_list: list) -> set[str]:
    """Identifiers an f-string in `node_list` reads from its `{...}` fields.

    The parser keeps an f-string as one raw `StringLiteral` (see
    fire_compiler.is_fstring_literal), so `_used_idents_deep` never sees
    the names interpolated into it. Those names are real reads: a nested
    generator that prints `f'{name}:'` reads `name`. Quoted substrings
    inside a field (`d['key']`) and attribute names after a dot (`x.attr`)
    are not variable reads and are skipped.
    """
    out: set[str] = set()
    for n in _walk_ast(node_list):
        if not (isinstance(n, StringLiteral) and is_fstring_literal(n)):
            continue
        for field in _FSTRING_FIELD_RE.findall(str(n.value)):
            field = _FSTRING_QUOTED_RE.sub('', field)
            out.update(_FSTRING_NAME_RE.findall(field))
    return out


def scalar_shape_arm_kind(node) -> str | None:
    """The scalar family a return arm is BY ITS SOURCE SHAPE, or None.

    The C type cannot answer this question, and that is the whole reason this
    function exists: a String or container value is an erased `int64_t` box,
    `None` is `int 0`, and a `Bool` value is `_Bool`, so on the C side a
    legitimate pointer arm and a mistyped scalar arm are the same word. Only
    shapes whose static Mojo type is a scalar in every context are named here
    — literals, comparisons, `not`, a sign applied to a literal, and floor
    division. An IdentExpr or a call is deliberately NOT named: `return
    result^` returning a String is an `int64_t` on the C side and must stay
    legal.

    Two readers, and they must agree: the return emitter's refusal of a
    scalar arm in an ANNOTATED pointer return (emit_stmts), and
    `infra_infer._return_arms_need_boxed_word`, which decides whether an
    INFERRED pointer join is really a mix of a pointer and a scalar and so
    has to become the boxed word."""
    while isinstance(node, UnaryOp) and node.op in ('-', '+'):
        node = node.operand
    if isinstance(node, IntLiteral):
        return 'int'
    if isinstance(node, FloatLiteral):
        return 'float'
    if isinstance(node, BoolLiteral):
        return 'bool'
    if isinstance(node, CompareChain):
        return 'bool'
    if isinstance(node, BinaryOp) and node.op in ('==', '!=', '<', '<=', '>', '>='):
        return 'bool'
    if isinstance(node, BinaryOp) and node.op == '//':
        # Floor division is a NUMBER in every context: Python defines it only
        # for numeric operands, so it can never be the str/bytes their `+`,
        # `*` and `%` produce. It belongs here for the same reason a
        # comparison does — `_return_arms_need_boxed_word` must see that
        # `return a // b` beside `return "div by zero"` is a scalar/pointer
        # mix, or the join casts the int result to `char *` and the caller
        # dereferences address 3 (the mixed int/str return join that crashed
        # `return a // b` beside `return "div by zero"`). A float-side `//`
        # is already a tag in the int64_t word (`_lower_floordiv`'s
        # float-param arm boxes it), so the family is the word's, not a C
        # scalar's.
        return 'int'
    if isinstance(node, UnaryOp) and node.op == 'not':
        return 'bool'
    return None
