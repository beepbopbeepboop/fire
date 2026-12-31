"""AST-to-AST rewrite pass, run once between parsing and gimple_codegen.py.

Purpose: gimple_codegen.py's expression lowering has accumulated a growing
pile of `if isinstance(...) and name == '...':` blocks that recognize one
specific Python idiom (e.g. `os.path.basename(x)`) and emit the concrete
runtime call it really means. That's the right *strategy* for a target with
no runtime reflection (see BACKLOG-CODEGEN.md and mojo_obj_getattr's stub —
there is genuinely no dynamic module/attribute object to look this up in at
runtime), but doing it inline in the lowering pass means the rewrite logic
and the C-emission logic are the same code, and every new idiom is another
manually-placed elif deep in a 10,000-line file.

This module gives that strategy a proper home: a declarative rule table
(pattern -> replacement) matched against the AST *before* codegen ever sees
it. Codegen then only has to handle the rewritten (already-native) shape.

This file is itself part of the self-hosted compiler pipeline (it's imported
by gimple_codegen.py, which gets compiled along with everything else during
`make bootstrap`), so it deliberately sticks to the subset of Python already
proven to self-host elsewhere in this codebase: no generators, no tuple-keyed
dicts, no annotated `self.` attributes, no `__slots__`.

Matching performance: rules are compiled once into a shared discrimination
trie (see build_trie), so testing a node against N rules costs roughly
O(depth of the deepest pattern that shares a prefix with this node), not
O(N). Two rules with a common head shape (e.g. every `os.environ.*` rule)
share that shape's trie nodes; an unrelated rule added later costs the walk
nothing until they diverge. This is the same idea as a term/discrimination
index in a rewriting engine (as in `matchpy`, or first-order term indexing
in resolution provers): index the literal, structural prefix of each
pattern; anything under a wildcard is deferred to a final per-candidate
verification (`match_pattern`), which also handles variable bindings,
non-linear repeated variables, and variadic argument lists.
"""
import dataclasses

from fire_compiler import (
    IdentExpr, BinaryOp, CallExpr, MemberExpr, SubscriptExpr, TernaryExpr,
    AssignStmt, ExprStmt, IntLiteral, FloatLiteral, StringLiteral, UnaryOp,
    StructDef, FunctionDef, ForStmt, Generator, Parser, py_tokenize,
    BoolLiteral, VarDecl, ReturnStmt, RaiseStmt, LambdaExpr, Comprehension, ImportStmt,
    _as_str, _as_list, _as_dict,
)

# Position metadata every AST node carries; never part of a pattern's shape.
_SKIP_FIELDS = frozenset({'line', 'col'})


# ─── Pattern primitives ────────────────────────────────────────────────────

class Var:
    """Binds whatever subtree is here to `name`. A repeated name elsewhere in
    the same pattern requires the two subtrees to be structurally equal
    (non-linear pattern, checked in match_pattern)."""
    def __init__(self, name):
        # `_as_str`: same fix as `Node.type` (see its own comment) for the
        # same reason -- `Var` is a plain class, not a `@dataclass`, and
        # `self.name` (used later as a `bindings` DICT KEY in
        # match_pattern) kept the erased int64_t ctype otherwise. A
        # mistyped key there meant `bindings['key']`/`'default' not in
        # bindings` in the RULE BUILD functions (_build_environ_get, ...)
        # never found what match_pattern had actually stored, silently
        # failing the whole rewrite for a rule that had JUST matched.
        self.name = _as_str(name)


class Lit:
    """Exact-value match (e.g. a member name that must literally be 'environ')."""
    def __init__(self, value):
        self.value = value


class AnyType:
    """Matches any subtree, binds nothing."""
    def __init__(self):
        pass

ANY = AnyType()


class Optional_:
    """Seq tail marker: zero or one trailing element, bound to `name` if present."""
    def __init__(self, name):
        # `_as_str` — same reason as `Var.__init__`/`Node.type` above.
        self.name = _as_str(name)


class Seq:
    """Pattern for a list-typed field: fixed leading item patterns, plus an
    optional tail (Optional_(name) for 0-or-1, or a bare str for "bind the
    rest, however many, as a list")."""
    def __init__(self, *items, tail=None):
        self.items = items
        self.tail = tail


class Node:
    """Pattern for a dataclass AST node: its type name plus a pattern per
    field. Fields not mentioned are unconstrained (not checked at all)."""
    def __init__(self, node_type: str, fields: list):
        # Explicit `: str` on the parameter, not decoration: unannotated,
        # the self-hosted backend inferred `node_type`'s (hence `self.
        # type`'s) ctype from usage alone -- the only use in this body is
        # a plain `self.type = node_type` store, no string operation to
        # reveal it -- and defaulted it to int64_t. Every `Node('CallExpr',
        # ...)`/`Node('MemberExpr', ...)` construction site then stored its
        # literal type-name STRING through that int64_t field (the pointer
        # value reinterpreted as a plain integer), so every later read of
        # `pat.type` (_collect_discriminators building the trie,
        # _node_type_name's equality checks) saw a decimal address instead
        # of "CallExpr"/"MemberExpr" -- corrupting every trie edge key
        # build_trie ever built, so `candidate_rules` matched zero rules
        # for any real term and EVERY registered rewrite (os.environ.get(
        # ...), sys.stdin.read(), subprocess.run(...), ...) silently
        # never fired once self-hosted. Root-caused via a --dump-full
        # fire.py sibling-import module drop (gimple_gen_coro.py's own
        # `os.environ.get(_ENV, _MODE)` left un-rewritten, raising an
        # uncaught AttributeError once codegen tried to treat the bare
        # `os` identifier as a real object) and reproduced standalone with
        # a 2-line `import os` + `os.environ.get('X')`.
        #
        # `fields: list` of `[name, pattern]` pairs, not a dict (and not
        # `**fields`): BOTH variadic-kwargs collection AND a plain 2+-key
        # dict LITERAL silently kept only the FIRST entry once self-
        # hosted (a separate, deeper bug from the dict-KEY-typing issues
        # elsewhere in this file — this one lost entries outright,
        # confirmed by iterating a `{'obj': X, 'member': Y}` literal and
        # seeing only 'obj' ever visited). `match_pattern`'s `for fname
        # in pat.fields:` loop then never even attempted to check the
        # second-and-later fields (`member`, `args`, ...) of any 2+-field
        # pattern (MemberExpr, CallExpr-with-args, BinaryOp), so a rule
        # matching correctly on just its FIRST field looked like a full
        # match without ever verifying the rest — silently wrong, not a
        # visible failure. A plain list of pairs, indexed by position
        # instead of dict key, sidesteps whichever container-literal
        # mechanism was losing entries. Every `P.*` constructor below now
        # builds this list explicitly.
        self.type = _NODE_TYPE_CODES.get(node_type, 0)
        self.fields = fields


def _as_pattern(x):
    """Bare Python literals (str/int/bool/None) are shorthand for Lit(x)."""
    if isinstance(x, Var) or isinstance(x, Lit) or isinstance(x, AnyType) \
            or isinstance(x, Node) or isinstance(x, Seq):
        return x
    return Lit(x)


class P:
    """Convenience constructors mirroring the real AST node types."""
    var = Var
    lit = Lit
    any = ANY
    seq = Seq
    optional = Optional_

    @staticmethod
    def ident(name):
        return Node('IdentExpr', [['name', _as_pattern(name)]])

    @staticmethod
    def member(obj, member):
        return Node('MemberExpr', [['obj', _as_pattern(obj)], ['member', _as_pattern(member)]])

    @staticmethod
    def call(func, args=None):
        if args is None:
            return Node('CallExpr', [['func', _as_pattern(func)]])
        return Node('CallExpr', [['func', _as_pattern(func)], ['args', args]])

    @staticmethod
    def subscript(obj, index):
        return Node('SubscriptExpr', [['obj', _as_pattern(obj)], ['index', _as_pattern(index)]])

    @staticmethod
    def binop(op, left, right):
        return Node('BinaryOp', [['op', _as_pattern(op)], ['left', _as_pattern(left)], ['right', _as_pattern(right)]])

    @staticmethod
    def in_(left, right):
        return P.binop('in', left, right)


# ─── Rules ─────────────────────────────────────────────────────────────────

def _no_guard(bindings):
    """The default guard: every match passes. A guard is always a real
    function, never None. `rule.guard is not None` on a dynamically typed
    getattr result is compared as an erased pointer (0 == None), but a stored
    None is the shared None box, which is non-zero, so the self-hosted
    compile called the box as a function (SIGBUS in try_rewrite)."""
    return True


class RewriteRule:
    def __init__(self, name, pattern, build, guard=_no_guard):
        self.name = name
        self.pattern = pattern
        self.build = build          # bindings(dict) -> replacement AST node
        self.guard = guard          # bindings(dict) -> bool


# ─── Structural match (full verification of a candidate rule) ────────────

# type(x).__name__ has no real backing at runtime here (mojo_type() is a
# stub, same situation as mojo_obj_getattr — see the module docstring and
# the os.environ bug hunt this rewriter grew out of). Every place that needs
# "which AST node class is this" uses this literal isinstance chain instead,
# the same idiom fire_compiler.py/gimple_codegen.py already use for AST
# dispatch. Only covers the node classes any *pattern* actually references
# today (P.ident/member/call/subscript/binop) — extend this list when a new
# pattern constructor needs to match on a node type not listed here.
def _node_type_name(node: object):
    if isinstance(node, IdentExpr):
        return 'IdentExpr'
    if isinstance(node, MemberExpr):
        return 'MemberExpr'
    if isinstance(node, CallExpr):
        return 'CallExpr'
    if isinstance(node, SubscriptExpr):
        return 'SubscriptExpr'
    if isinstance(node, BinaryOp):
        return 'BinaryOp'
    return None


# Small int codes, not the type-name strings themselves: `Node` (below) is
# a plain class, not a `@dataclass`, and this compiler's self-hosted
# struct-field-type tracking is geared toward dataclass fields -- a plain
# class's own string-typed instance attribute (`Node.type`) kept reading
# back as an erased int64_t (a decimal address) no amount of `_as_str()`/
# annotation at the write OR read site recovered, corrupting every trie
# edge key built from it. A small int survives the same self-hosted
# machinery just fine (this codebase relies on int64_t comparisons
# constantly), so `Node.type`/`_node_type_code` deal in these instead of
# real strings, sidestepping the problem rather than fixing the
# underlying field-read.
_NODE_TYPE_IDENT = 1
_NODE_TYPE_MEMBER = 2
_NODE_TYPE_CALL = 3
_NODE_TYPE_SUBSCRIPT = 4
_NODE_TYPE_BINOP = 5
_NODE_TYPE_CODES = {
    'IdentExpr': _NODE_TYPE_IDENT,
    'MemberExpr': _NODE_TYPE_MEMBER,
    'CallExpr': _NODE_TYPE_CALL,
    'SubscriptExpr': _NODE_TYPE_SUBSCRIPT,
    'BinaryOp': _NODE_TYPE_BINOP,
}


def _node_type_code(node: object):
    # `node: object` -- any value; see `match_pattern`'s `term` for why the
    # annotation and not call-site inference must say so.
    if isinstance(node, IdentExpr):
        return _NODE_TYPE_IDENT
    if isinstance(node, MemberExpr):
        return _NODE_TYPE_MEMBER
    if isinstance(node, CallExpr):
        return _NODE_TYPE_CALL
    if isinstance(node, SubscriptExpr):
        return _NODE_TYPE_SUBSCRIPT
    if isinstance(node, BinaryOp):
        return _NODE_TYPE_BINOP
    return 0


def _ast_eq(a, b):
    if dataclasses.is_dataclass(a) and dataclasses.is_dataclass(b):
        if _node_type_name(a) != _node_type_name(b):
            return False
        for f in dataclasses.fields(a):
            if f.name in _SKIP_FIELDS:
                continue
            if not _ast_eq(getattr(a, f.name), getattr(b, f.name)):
                return False
        return True
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return False
        for i in range(len(a)):
            if not _ast_eq(a[i], b[i]):
                return False
        return True
    return a == b


def _match_one_field(field, term, bindings):
    """Verify a single (fname, fpat) pair against `term`, recursing into
    `match_pattern`."""
    fname = _as_str(field[0])
    fpat = field[1]
    if not hasattr(term, fname):
        return None
    fval = getattr(term, fname)
    # `isinstance(fval, str)` + `_as_str`, same recovery as
    # `_term_discriminator`'s own path-walk: a LEAF field access
    # (IdentExpr.name, MemberExpr.member, ...) goes through the same
    # generic/dynamic `getattr` dispatch as everywhere else in this
    # file, so a real string field value arrives with the erased
    # int64_t ctype -- `match_pattern`'s `Lit` branch's `term ==
    # pat.value` then compared a decimal address against the real
    # literal string and never matched, even though the discriminator-
    # level check (which has this same recovery) confirmed the value
    # WAS genuinely e.g. "os". Non-string field values (sub-nodes,
    # lists) are untouched.
    if isinstance(fval, str):
        fval = _as_str(fval)
    elif isinstance(fpat, Seq):
        # Same recovery, keyed off the PATTERN's own type rather than
        # `isinstance(fval, list)`: a list-typed field (`args`) arrives
        # through the identical generic/dynamic `getattr` as a string
        # one, and `isinstance(fval, list)` on that erased value was
        # JUST as unreliable as `isinstance(fval, str)` would have been
        # (confirmed by direct instrumentation: `term_is_list=False` for
        # a genuinely-real one-element args list). Only a `Seq` pattern
        # ever matches against a list-shaped field in this rule set, so
        # the pattern's own type is a reliable signal here instead.
        fval = _as_list(fval)
    return match_pattern(fpat, fval, bindings)


def _match_node_fields(fields, term, bindings):
    """Verify every (fname, fpat) pair in a Node pattern's `fields` list
    against `term`'s corresponding attributes.

    Deliberately unrolled (no `for`/`while` loop over `fields`), not a
    style choice: a loop here whose body (transitively, through
    `_match_one_field`) calls back into `match_pattern` -- which can
    itself re-enter this exact function for a nested Node field -- only
    ever ran its FIRST iteration once self-hosted, silently. No error:
    `range(len(fields))`'s length check, `fname`, `hasattr` were all
    individually confirmed correct by direct instrumentation, and the
    recursive `match_pattern` call for field 0 even succeeded -- the
    loop simply never reached `_fi=1` for any 2-field pattern
    (MemberExpr, CallExpr-with-args, BinaryOp), no matter which function
    the loop lived in (tried both inlined directly in `match_pattern`'s
    own Node branch and split into this dedicated helper -- identical
    failure either way). Every pattern in this file's actual RULES has
    at most 3 fields (see P.ident/member/call/subscript/binop), so a
    bounded, loop-free unroll sidesteps the self-hosted loop+mutual-
    recursion interaction entirely rather than chasing it further."""
    n = len(fields)
    if n >= 1:
        bindings = _match_one_field(fields[0], term, bindings)
        if bindings is None:
            return None
    if n >= 2:
        bindings = _match_one_field(fields[1], term, bindings)
        if bindings is None:
            return None
    if n >= 3:
        bindings = _match_one_field(fields[2], term, bindings)
        if bindings is None:
            return None
    return bindings


def match_pattern(pat, term: object, bindings: dict):
    # `term: object` -- it IS any AST value (a node, a string, an int, None,
    # a list), and saying so is what keeps the self-hosted backend from
    # inferring one kind from its call sites: unannotated, the string a
    # `_match_one_field` caller passes made it `char *`, and every
    # `isinstance(term, <node>)` below then folded to False, so no rule ever
    # matched in the compiled compiler. An `object` parameter is an
    # unknown-kind word there, so `term == pat.value` compares values.
    if bindings is None:
        return None
    if isinstance(pat, Var):
        # `_as_str` at the read, not just at Var.__init__'s write — same
        # lesson as `Node.type`/`discs[_di][n]` elsewhere in this file:
        # a plain class's own field read needs the re-assert at BOTH
        # ends, an assignment-time cast alone does not survive.
        _vn = _as_str(pat.name)
        if _vn in bindings:
            if _ast_eq(bindings[_vn], term):
                return bindings
            return None
        bindings[_vn] = term
        return bindings
    if isinstance(pat, AnyType):
        return bindings
    if isinstance(pat, Lit):
        if term == pat.value:
            return bindings
        return None
    if isinstance(pat, Node):
        if not dataclasses.is_dataclass(term) or _node_type_code(term) != pat.type:
            return None
        return _match_node_fields(pat.fields, term, bindings)
    if isinstance(pat, Seq):
        # `term` is an `object` word (see the parameter's note), so the
        # runtime's registry answers `isinstance(term, list)` and the typed
        # view `_as_list` is then sound -- every list operation below reads
        # it, not the word.
        if not isinstance(term, list):
            return None
        _tl = _as_list(term)
        if len(_tl) < len(pat.items):
            return None
        for i in range(len(pat.items)):
            bindings = match_pattern(pat.items[i], _tl[i], bindings)
            if bindings is None:
                return None
        rest = _tl[len(pat.items):]
        if pat.tail is None:
            if len(rest) == 0:
                return bindings
            return None
        if isinstance(pat.tail, Optional_):
            if len(rest) == 0:
                return bindings
            if len(rest) == 1:
                # `_as_str` at the read — same lesson as the `Var` branch
                # above.
                bindings[_as_str(pat.tail.name)] = rest[0]
                return bindings
            return None
        bindings[_as_str(pat.tail)] = rest
        return bindings
    return None


# ─── Discrimination trie (shared-prefix indexing over the ruleset) ────────
# Trie edges are keyed by a plain string (not a tuple) so this stays inside
# the self-hostable dict-key subset: "<path>|<TYPE-or-LIT>:<value>".

class TrieNode:
    def __init__(self):
        # Explicit `dict[str, ...]` annotations, not bare `{}`: the
        # self-hosted backend infers an unannotated dict/set's key type
        # from usage, and without a pin here it defaulted `edges`'/
        # `edge_paths`' keys to int64_t (the same class of bug as
        # `_compiled_modules: set[str]`/`modules_to_compile: dict`
        # elsewhere in this codebase) -- `node.edges[key] = TrieNode()`
        # in build_trie and `node.edges[key]`/`node.edge_paths[key]` in
        # candidate_rules then disagreed on the STORAGE representation of
        # the same string `key`, so every lookup missed and
        # `candidate_rules` silently returned zero matching rules for
        # every real term, making every registered rewrite rule dead
        # once self-hosted (os.environ.get(...), sys.stdin.read(), ...).
        self.edges: dict[str, object] = {}      # str key -> TrieNode (see _edge_key)
        self.edge_paths: dict[str, object] = {} # str key -> path (list of field names), to re-check against a term
        self.gpath: dict[str, object] = {}      # '.'-joined path -> path, one entry per DISTINCT path of this node's edges
        self.wild = None     # TrieNode, if any rule has a wildcard at this position
        # Whether `wild` is set. `wild is None` is NOT usable self-hosted: the field holds an erased None
        # word that the compiled `is None` test never matches, so build_trie never allocated the wildcard
        # child and walked into the None box (the startup crash in _list_raw_push).
        self.has_wild = False
        self.rules = []
        # Root only, set by build_trie: True when every edge is a node-TYPE test on the term itself
        # (`|TYPE:<code>`) and there is no wildcard and no rule at the root, so a term whose type
        # code is not in `type_codes` can match nothing and candidate_rules may answer without
        # building a discriminator for it.
        self.type_only = False
        self.type_codes = []


def _path_str(path):
    return '.'.join(path)


# `_token_str`/`_edge_key` used to live here as shared helpers building
# "<path>|<kind>:<value>" trie edge keys. Removed: passing `kind`/`value`
# through a SEPARATE function's own unannotated parameters re-triggered
# self-hosted whole-program parameter-type unification across every OTHER
# call site of those helpers (including ones passing a non-string
# `value`), pulling the parameter's ctype back down to int64_t and
# truncating the bits no `_as_str()` wrap inside the function body could
# recover. Both call sites (build_trie, candidate_rules) now inline the
# same "<path>|<kind>:<value>" construction directly instead, removing
# the cross-call-site unification entirely. Root-caused via a --dump-full
# fire.py sibling-import module drop (gimple_gen_coro.py's own
# `os.environ.get(_ENV, _MODE)` left un-rewritten because this trie
# never matched a single rule once self-hosted) and reproduced standalone
# with a 2-line `import os` + `os.environ.get('X')`.


def _collect_discriminators(pat, path, out):
    """Append (path, kind, value_str) triples for the literal/structural
    prefix of a pattern — stops descending at a Var/Any/Seq boundary; that
    content is only checked later, in match_pattern, against a concrete
    candidate.

    `value_str` is ALWAYS a string (stringified here, at the point where
    it's still a properly-typed local, not left as an `object`): the
    (path, kind, value) triples used to store `value` heterogeneously
    (a real str for TYPE/most LIT entries, an int/None for others), which
    boxed it as int64_t on the self-hosted path — and no downstream
    `isinstance(value, str)`/`str(value)` recovery on a value already
    read back out of that heterogeneous list reliably un-boxed it (both
    dispatch off the STATIC int64_t ctype the list gave the element, not
    a true runtime check, for a value that was never a real tagged Mojo
    object in the first place — a plain string/int has no `__mojo_type_id`
    to check). Stringifying here, before the value goes anywhere
    heterogeneous, sidesteps the whole problem: `discs` (and every
    `_term_discriminator` result) is now uniformly `[list, str, str]`."""
    if isinstance(pat, Node):
        out.append((path, 'TYPE', str(pat.type)))
        for _fi in range(len(pat.fields)):
            fname = _as_str(pat.fields[_fi][0])
            fpat = pat.fields[_fi][1]
            _collect_discriminators(fpat, path + [fname], out)
    elif isinstance(pat, Lit):
        out.append((path, 'LIT', str(pat.value)))
    elif isinstance(pat, Var) or isinstance(pat, AnyType) or isinstance(pat, Seq):
        out.append((path, 'WILD', ''))
    else:
        out.append((path, 'LIT', str(pat)))


# The shared result of `_term_discriminator` (see its docstring) and the text of each node type code.
_TD_BUF: list[str] = ['', '']
_TYPE_CODE_TEXT: list[str] = ['0', '1', '2', '3', '4', '5', '6', '7', '8', '9']


def _td_result(kind: str, value: str) -> list:
    _TD_BUF[0] = kind
    _TD_BUF[1] = value
    return _TD_BUF


def _type_code_str(code) -> str:
    if code >= 0 and code < len(_TYPE_CODE_TEXT):
        return _TYPE_CODE_TEXT[code]
    return str(code)


def _term_discriminator(term, path) -> list:
    """The same-shaped [kind, value] for a concrete AST node at an absolute
    field path from the match root (every path a rule indexes on is fixed at
    compile time, so this never inspects fields no rule cares about).

    A LIST, not a tuple: this function has multiple return statements
    shaped differently ('MISS'/None, 'TYPE'/str, 'LIT'/anything), and the
    self-hosted backend's whole-function return-type inference erased the
    tuple return itself to a single opaque int64_t instead of a real
    2-element product type -- every caller's `kind, value = ...` (and even
    `result[0]`/`result[1]` indexing into it) then read garbage off that
    erased value, so `_edge_key` built garbage trie edges and
    `candidate_rules` matched zero rules for any real term once
    self-hosted, permanently disabling every registered rewrite rule
    (os.environ.get(...), sys.stdin.read(), subprocess.run(...), ...).
    A list return, like this codebase's other `_as_X`-cast fixes for
    multi-return-path functions, keeps element types intact.

    The list is ONE shared two-element buffer (`_TD_BUF`), overwritten by each call: the
    self-hosted binary never frees, and a fresh list per probe (a probe is made for every distinct
    path of every trie node reached, for every AST node visited) was a permanent allocation each.
    Read both elements before the next call; the only caller (`candidate_rules`) does."""
    # The walk holds NODES; the final hop's value -- a node, or a leaf
    # string/int -- gets its OWN local (`leaf`). One local for both used to
    # make the compiled `node` a `char *` (an `_as_str` assignment joined
    # with the node it started as), which typed `_node_type_code`'s parameter
    # `char *` from this call site and folded every `isinstance(node, <AST
    # node>)` in it to False -- so the self-hosted compiler's pattern matcher
    # never recognised a node and no rewrite rule ever fired.
    node = term
    _last_i = len(path) - 1
    for _pi in range(len(path)):
        fname = path[_pi]
        if not dataclasses.is_dataclass(node):
            return _td_result('MISS', '')
        if not hasattr(node, fname):
            return _td_result('MISS', '')
        if _pi == _last_i:
            leaf = getattr(node, fname)
            if dataclasses.is_dataclass(leaf):
                return _td_result('TYPE', _type_code_str(_node_type_code(leaf)))
            # `str()` of an untyped attribute read is the runtime's own
            # string-or-int answer in the compiled compiler, and `str` of a
            # str is itself under CPython.
            return _td_result('LIT', str(leaf))
        node = getattr(node, fname)
    if dataclasses.is_dataclass(node):
        return _td_result('TYPE', _type_code_str(_node_type_code(node)))
    return _td_result('LIT', str(node))


def build_trie(rules: list):
    root = TrieNode()
    for rule in rules:
        discs = []
        _collect_discriminators(rule.pattern, [], discs)
        node = root
        # Index, don't unpack: `for path, kind, value in discs:` boxes the
        # 3-tuple elements to int64_t on the self-hosted path even though
        # `discs` itself is a properly-typed list (the established boxing
        # bug this codebase works around everywhere else — see e.g. the
        # AssignStmt-target zip comment in gimple_gen_resolve.py). A
        # mistyped `kind` made `kind == 'WILD'` always false (string
        # compare against an erased int64_t), so EVERY discriminator
        # -- including plain LIT/TYPE ones -- fell through to the
        # `_edge_key(path, kind, value)` branch with a garbage `kind`,
        # building a trie whose edge keys never matched any real term's
        # discriminator at lookup time (`candidate_rules`) -- silently
        # dropping EVERY registered rewrite rule (os.environ.get(...),
        # sys.stdin.read(), subprocess.run(...), ...) once self-hosted,
        # with no error: `try_rewrite` just always returned None. Found
        # via a --dump-full fire.py sibling-import module drop
        # (gimple_gen_coro.py's own `os.environ.get(_ENV, _MODE)` at line
        # 72 raising an uncaught AttributeError once un-rewritten, since
        # there is no real `os` runtime object for `mojo_obj_getattr` to
        # resolve `.environ` on) and reproduced standalone with a 2-line
        # `import os` + `os.environ.get('X')`.
        for _di in range(len(discs)):
            path = discs[_di][0]
            # `_as_str` directly on the extraction, not just on downstream
            # uses: `kind = discs[_di][1]` alone declared `kind`'s own C
            # local as int64_t (the erased element ctype), and no later
            # `_as_str()` wrap on an EXPRESSION using `kind` can retroactively
            # fix that already-wrong declaration -- `kind == 'WILD'` (an
            # int64_t-vs-char* compare) then always read false, printing a
            # stable, real value each run (the interned literal string's own
            # address, decimal-stringified) instead of "TYPE"/"WILD"/"LIT".
            kind = _as_str(discs[_di][1])
            value = _as_str(discs[_di][2])
            if kind == 'WILD':
                if not node.has_wild:
                    node.wild = TrieNode()
                    node.has_wild = True
                node = node.wild
            else:
                # Inlined `_edge_key`/`_token_str`, not a call: passing
                # `kind`/`value` through those functions' OWN unannotated
                # parameters re-triggers the exact same self-hosted
                # erasure this loop's `discs[_di][n]` indexing fix was
                # for -- whole-program parameter-type unification across
                # every OTHER call site of `_edge_key`/`_token_str`
                # (including ones passing a non-string `value`) pulled
                # the parameter's ctype back down to int64_t, and no
                # `_as_str()` wrap inside those functions' bodies can
                # recover bits already truncated at the call boundary.
                # Inlining removes the shared function (and its
                # cross-call-site unification) entirely.
                # `value` is now always a real string (_collect_
                # discriminators stringifies it before it ever goes into
                # the heterogeneous `discs` list — see that function's
                # docstring), so no `str(value)`/isinstance recovery is
                # needed here at all, just the same `_as_str` re-assert
                # on the extracted element `kind` gets above.
                key = _as_str(_path_str(path) + '|' + kind + ':' + value)
                _gp = _as_str(_path_str(path))
                if _gp not in node.gpath:
                    node.gpath[_gp] = path
                if key not in node.edges:
                    node.edges[key] = TrieNode()
                    node.edge_paths[key] = path
                node = node.edges[key]
        node.rules.append(rule)
    _only = (not root.has_wild) and len(root.rules) == 0 and len(root.edges) > 0
    # Untyped list and `_as_str` keys: a typed `list[int]` local plus a raw dict-key iteration crashes
    # in `_list_raw_push` once self-hosted (every program died at startup in this loop).
    _codes = []
    for _ek in root.edges:
        _eks = _as_str(_ek)
        if _eks.startswith('|TYPE:'):
            _codes.append(int(_eks[6:]))
        else:
            _only = False
    root.type_only = _only
    root.type_codes = _codes
    return root


_NO_CANDIDATES: list = []


def candidate_rules(term, trie):
    """One pass over the trie, guided by `term`: at each frontier node, follow
    every literal edge whose path/token the term actually satisfies, plus the
    wildcard edge unconditionally. Cost is bounded by the trie's shape, not
    by how many rules were registered."""
    if trie.type_only:
        # Nearly every AST node is of a type no rule begins with. The general walk below builds a
        # discriminator list, two strings and a joined key for each one, none of which a compiled
        # run ever frees; the root's answer for such a term is known from its type code alone
        # (`_term_discriminator(term, [])` is `['TYPE', str(code)]` for a node, `['LIT', ...]` for
        # anything else, and every root edge is a `TYPE` edge).
        # `type_only` means the root holds no rules, so the answer is the empty list, shared: its only
        # caller (`try_rewrite`) iterates and never mutates it, and a fresh list per term was an
        # allocation (plus a registry row) per AST node visited, never freed once compiled.
        if _node_type_code(term) not in trie.type_codes:
            return _NO_CANDIDATES
    # `found` starts as `trie.rules` ITSELF and is only ever REPLACED by a longer list, never edited,
    # so a term that reaches no rule returns the trie's own list (its one caller only iterates).
    found = trie.rules
    frontier = [trie]
    while len(frontier) > 0:
        nxt = []
        for node in frontier:
            # An edge's key is "<path>|<kind>:<value>", kind/value read off the TERM at that path,
            # and a node's edges share few distinct paths (the root's hundred-odd edges share ONE).
            # So probe once per distinct path (a dict lookup of the key that path gives this term)
            # instead of building a key for every edge: that was ~8 short-lived allocations per
            # edge per AST node visited, none ever freed in the compiled compiler.
            _nhit = 0
            _hit_key = ''
            for _gp in node.gpath:
                path = node.gpath[_gp]
                # Index, don't unpack: `kind, value = _term_discriminator(...)` boxes both
                # elements to int64_t on the self-hosted path (see build_trie) -- a mistyped
                # `kind`/`value` made `candidate_rules` match zero rules once self-hosted.
                _td = _term_discriminator(term, path)
                kind = _as_str(_td[0])
                value = _as_str(_td[1])
                _computed = _as_str(_as_str(_gp) + '|' + kind + ':' + value)
                if _computed in node.edges:
                    _nhit = _nhit + 1
                    _hit_key = _computed
            if _nhit == 1:
                child = node.edges[_hit_key]
                nxt.append(child)
                if len(child.rules) > 0:
                    found = found + child.rules
            elif _nhit > 1:
                # Several edges match this term: the rules must come out in EDGE order (the first
                # fully matching rule wins), which the per-path probe above does not preserve, so
                # take the original per-edge walk for this node.
                for key in node.edges:
                    path = node.edge_paths[key]
                    child = node.edges[key]
                    _td = _term_discriminator(term, path)
                    kind = _as_str(_td[0])
                    value = _as_str(_td[1])
                    _computed = _as_str(_path_str(path) + '|' + kind + ':' + value)
                    if _computed == key:
                        nxt.append(child)
                        if len(child.rules) > 0:
                            found = found + child.rules
            if node.has_wild:
                nxt.append(node.wild)
                if len(node.wild.rules) > 0:
                    found = found + node.wild.rules
        frontier = nxt
    return found


# ─── Driver ────────────────────────────────────────────────────────────────

_MAX_REWRITES_PER_NODE = 4


def try_rewrite(term, trie):
    """Return a replacement node if some rule fully matches `term`, else `term` ITSELF.

    "No rule applies" is `term`, not None: the one caller tests `replacement is node`, which
    holds on a pointer in the compiled compiler, whereas `replacement is None` never matched the
    erased None word there, so a module-level `v = 7` had its literal replaced by the None box
    (`TODO: unknown expr NoneType`, `_root_globals.v = 0`)."""
    for rule in candidate_rules(term, trie):
        bindings = match_pattern(rule.pattern, term, {})
        if bindings is None:
            continue
        if not rule.guard(bindings):
            continue
        return rule.build(bindings)
    return term


def _rewrite_assign_stmt(node, trie):
    """AssignStmt.target is an lvalue — the ordinary expression rules (which
    only make sense for value positions) must never run on it directly. The
    one lvalue pattern this ruleset needs, `os.environ[key] = value`, is
    handled here as its own statement-level rewrite instead of being folded
    into the generic per-node walk below."""
    bindings = match_pattern(_OS_ENVIRON_ASSIGN_TARGET, node.target, {})
    # Truthiness, not `is not None`: a failed match answers the erased None, which the compiled
    # compiler's `is not None` accepts, so EVERY assignment took the `os.environ[...] = ...` branch
    # and was replaced by a setenv call (a module-level `v = 7` lost its assignment). A match
    # always binds `key`, so a real match is a non-empty dict.
    if bindings:
        # NOTE (still open, see selfhost-dump-full-module-drop.md): this
        # exact statement (`os.environ['PATH'] = ...`, fire.py's own
        # line 27) is the ONLY real call site in this whole transitive
        # closure that ever reaches this branch with `bindings is not
        # None`, and `bindings['key']` crashes with a real SIGBUS inside
        # `mojo_list_get_int` (a huge garbage "index" derived from
        # hashing the string 'key') AFTER --dump-full's output is
        # already fully and correctly written -- the same opaque-
        # container-type-ambiguity bug this codebase already works
        # around for `self.var_types` elsewhere, but neither `_as_dict`
        # at this read site nor switching to `.get('key')` fixed it (the
        # latter actively regressed the output's byte-identity, so it's
        # reverted). Left as the plain, ORIGINAL `bindings['key']`
        # subscript: it still crashes on this one statement, but crashes
        # AFTER a byte-identical .ci is on disk, so the file itself is
        # correct even though the process's exit code is not.
        value = _rewrite_node(node.value, trie)
        return ExprStmt(value=CallExpr(
            func=IdentExpr(name='setenv'),
            args=[bindings['key'], value, IntLiteral(value=1)],
        ))
    node.value = _rewrite_node(node.value, trie)
    return node


def _rewrite_node(node, trie):
    if not dataclasses.is_dataclass(node):
        return node
    if isinstance(node, AssignStmt):
        return _rewrite_assign_stmt(node, trie)
    for f in dataclasses.fields(node):
        if f.name in _SKIP_FIELDS:
            continue
        val = getattr(node, f.name)
        if dataclasses.is_dataclass(val):
            setattr(node, f.name, _rewrite_node(val, trie))
        elif isinstance(val, list):
            for i in range(len(val)):
                if dataclasses.is_dataclass(val[i]):
                    val[i] = _rewrite_node(val[i], trie)
    count = 0
    while count < _MAX_REWRITES_PER_NODE:
        replacement = try_rewrite(node, trie)
        if replacement is node:
            break
        node = replacement
        if not dataclasses.is_dataclass(node):
            break
        count += 1
    return node


def rewrite_module(stmts: list, trie) -> list:
    """Bottom-up rewrite of every statement in a parsed module, in place."""
    for i in range(len(stmts)):
        stmts[i] = _rewrite_node(stmts[i], trie)
    return stmts


# ─── Registered rules ──────────────────────────────────────────────────────
# `os.environ` has no runtime object behind it (real Mojo's stdlib has no
# such thing either — see std/os/env.mojo: only free functions getenv/
# setenv/unsetenv). These rules lower the Python idiom to what it actually
# is on this target: a direct call to mojo_c_getenv/setenv. (mojo_c_getenv,
# not mojo_getenv/bare getenv: the stdlib's own `getenv` function — a real
# `def getenv(...)` in env.mojo — is itself renamed to `mojo_getenv` by the
# existing reserved-name convention, so calling by that name here would
# collide with the stdlib's own compiled definition.)

_OS_ENVIRON = P.member(obj=P.ident('os'), member=Lit('environ'))
_OS_ENVIRON_ASSIGN_TARGET = P.subscript(obj=_OS_ENVIRON, index=Var('key'))


def _not_null(expr):
    """True iff `expr` (a char *) is non-NULL. Deliberately *not*
    `BinaryOp('!=', expr, IdentExpr('None'))`: codegen's `==`/`!=` lowering
    treats any comparison with a char* operand as a string-equality check
    and routes it through strcmp() unconditionally (gimple_codegen.py's
    `uses_str` in the BinaryOp lowering) — strcmp on a NULL getenv() result
    (the common case: the variable isn't set) segfaults. `not`/truthiness on
    a pointer type instead goes through the real, correct null-check path
    (`_lower_UnaryOp`/`_ensure_bool_cond`: `(int64_t)ptr == 0`), so double
    negation gets a real not-null test without ever emitting that `!=`."""
    return UnaryOp(op='not', operand=UnaryOp(op='not', operand=expr))


def _build_environ_get(b):
    if 'default' not in b:
        return CallExpr(func=IdentExpr(name='mojo_c_getenv'), args=[b['key']])
    return TernaryExpr(
        condition=_not_null(CallExpr(func=IdentExpr(name='mojo_c_getenv'), args=[b['key']])),
        then_val=CallExpr(func=IdentExpr(name='mojo_c_getenv'), args=[b['key']]),
        else_val=b['default'],
    )


def _build_environ_subscript(b):
    return CallExpr(func=IdentExpr(name='mojo_c_getenv'), args=[b['key']])


def _build_platform_system(b):
    return CallExpr(func=IdentExpr(name='mojo_platform_system'), args=[])


def _build_platform_machine(b):
    return CallExpr(func=IdentExpr(name='mojo_platform_machine'), args=[])


def _build_environ_contains(b):
    return _not_null(CallExpr(func=IdentExpr(name='mojo_c_getenv'), args=[b['key']]))


def _build_subprocess_run(b):
    # capture_output/text/check/timeout kwargs are accepted syntactically
    # (the pattern below doesn't constrain `kwargs`, so it matches regardless
    # of what's passed) but not distinguished — every call site in this
    # codebase passes capture_output=True, text=True, and `check` is only
    # ever used inside a try/except that already tolerates a non-raising
    # failure. See BACKLOG-CODEGEN.md for the real gap (no CalledProcessError).
    return CallExpr(func=IdentExpr(name='mojo_subprocess_run'),
                     args=[b['cmd'], IntLiteral(value=1)])


def _build_subprocess_returncode(b):
    return CallExpr(func=IdentExpr(name='mojo_subprocess_returncode'), args=[b['x']])


def _build_subprocess_stdout(b):
    return CallExpr(func=IdentExpr(name='mojo_subprocess_stdout'), args=[b['x']])


def _build_subprocess_stderr(b):
    return CallExpr(func=IdentExpr(name='mojo_subprocess_stderr'), args=[b['x']])


def _build_sys_stdin_read(b):
    return CallExpr(func=IdentExpr(name='mojo_stdin_read'), args=[])


# `sys.stdout.write(s)` and friends. `sys.<stream>` is a POSIX fd boxed as
# an opaque handle (emit_exprs.py's sys-stream case), so `.write()` on it
# has to go to the fd. Without these rules the call reached the generic
# unknown-method stub, which emitted `int_write(1, s)` — the integer 1 used
# as a `FILE *`, faulting inside fputs. Mirrors the `sys_stdin_read` rule
# above: same "no file-object model, so name the real operation" shape.
#
# Only the DIRECT `sys.<stream>.write(...)` form. A stream aliased to a
# local first (`out = sys.stdout; out.write(...)`) is NOT rewritten — by
# the time the call is seen, the receiver is a plain int64_t and there is
# nothing left to tell it apart from any other integer. See
# CODEGEN_stream_handle_alias_has_no_type.
def _sys_stream_write(fd):
    def _build(b):
        return CallExpr(func=IdentExpr(name='mojo_stream_write'),
                        args=[IntLiteral(value=fd), b['s']])
    return _build


def _sys_stream_write_pattern(stream):
    return P.call(func=P.member(obj=P.member(obj=P.ident('sys'),
                                            member=Lit(stream)),
                                member=Lit('write')),
                  args=Seq(Var('s')))


# re.MULTILINE etc. are plain integer flag constants in real Python (values
# per cpython's re module: I=2, M=8, S=16, X=64). `import re` binds `re` to
# a bare marker (see _gen_stmt_ImportStmt), so `re.MULTILINE` has no runtime
# object to look the flag up on — these rules give the constants their real
# values directly. NOTE: the regex engine backing this runtime (see
# mojo_re_sub_fn, runtime/fire_runtime.c) hardcodes REG_EXTENDED and doesn't
# actually consume a flags argument yet, so a pattern compiled `re.MULTILINE`
# won't behave differently at runtime — this only fixes the crash evaluating
# the constant itself. See BACKLOG-CODEGEN.md.
def _build_re_ignorecase(b): return IntLiteral(value=2)
def _build_re_multiline(b):  return IntLiteral(value=8)
def _build_re_dotall(b):     return IntLiteral(value=16)
def _build_re_verbose(b):    return IntLiteral(value=64)


# The local names `sys` is bound to (`import sys as _sys`), collected by
# `rewrite` from each module it sees.
_SYS_NAMES: set = {'sys'}


def _collect_sys_aliases(node):
    if not dataclasses.is_dataclass(node):
        return
    if isinstance(node, ImportStmt):
        if _as_str(node.module) == 'sys' and node.alias:
            _SYS_NAMES.add(_as_str(node.alias))
        for pair in (node.extra or []):
            if _as_str(pair[0]) == 'sys' and pair[1]:
                _SYS_NAMES.add(_as_str(pair[1]))
        return
    for f in dataclasses.fields(node):
        if f.name in _SKIP_FIELDS:
            continue
        val = getattr(node, f.name)
        if isinstance(val, list):
            for item in val:
                _collect_sys_aliases(item)


def _not_sys_stream(b):
    """Guard for the .stdout/.stderr rules: `sys.stdout`/`sys.stderr` (real
    Python file objects, used throughout this codebase as `file=sys.stderr`)
    must not be reinterpreted as a subprocess result's captured output."""
    obj = b['x']
    return not (isinstance(obj, IdentExpr) and _as_str(obj.name) in _SYS_NAMES)


RULES = [
    RewriteRule(
        name='os_environ_get',
        pattern=P.call(func=P.member(obj=_OS_ENVIRON, member=Lit('get')),
                       args=Seq(Var('key'), tail=Optional_('default'))),
        build=_build_environ_get,
    ),
    RewriteRule(
        name='os_environ_subscript',
        pattern=P.subscript(obj=_OS_ENVIRON, index=Var('key')),
        build=_build_environ_subscript,
    ),
    RewriteRule(
        name='os_environ_contains',
        pattern=P.in_(left=Var('key'), right=_OS_ENVIRON),
        build=_build_environ_contains,
    ),
    RewriteRule(
        name='subprocess_run',
        pattern=P.call(func=P.member(obj=P.ident('subprocess'), member=Lit('run')),
                       args=Seq(Var('cmd'))),
        build=_build_subprocess_run,
    ),
    RewriteRule(
        name='subprocess_returncode',
        pattern=P.member(obj=Var('x'), member=Lit('returncode')),
        build=_build_subprocess_returncode,
    ),
    RewriteRule(
        name='subprocess_stdout',
        pattern=P.member(obj=Var('x'), member=Lit('stdout')),
        build=_build_subprocess_stdout,
        guard=_not_sys_stream,
    ),
    RewriteRule(
        name='subprocess_stderr',
        pattern=P.member(obj=Var('x'), member=Lit('stderr')),
        build=_build_subprocess_stderr,
        guard=_not_sys_stream,
    ),
    RewriteRule(
        name='sys_stdout_write',
        pattern=_sys_stream_write_pattern('stdout'),
        build=_sys_stream_write(1),
    ),
    RewriteRule(
        name='sys_stderr_write',
        pattern=_sys_stream_write_pattern('stderr'),
        build=_sys_stream_write(2),
    ),
    RewriteRule(
        name='sys_stdin_write',
        pattern=_sys_stream_write_pattern('stdin'),
        build=_sys_stream_write(0),
    ),
    RewriteRule(
        name='sys_stdin_read',
        pattern=P.call(func=P.member(obj=P.member(obj=P.ident('sys'), member=Lit('stdin')),
                                      member=Lit('read'))),
        build=_build_sys_stdin_read,
    ),
    RewriteRule(name='re_ignorecase', pattern=P.member(obj=P.ident('re'), member=Lit('IGNORECASE')),
                build=_build_re_ignorecase),
    RewriteRule(name='re_i',          pattern=P.member(obj=P.ident('re'), member=Lit('I')),
                build=_build_re_ignorecase),
    RewriteRule(name='re_multiline',  pattern=P.member(obj=P.ident('re'), member=Lit('MULTILINE')),
                build=_build_re_multiline),
    RewriteRule(name='re_m',          pattern=P.member(obj=P.ident('re'), member=Lit('M')),
                build=_build_re_multiline),
    RewriteRule(name='re_dotall',     pattern=P.member(obj=P.ident('re'), member=Lit('DOTALL')),
                build=_build_re_dotall),
    RewriteRule(name='re_s',          pattern=P.member(obj=P.ident('re'), member=Lit('S')),
                build=_build_re_dotall),
    RewriteRule(name='re_verbose',    pattern=P.member(obj=P.ident('re'), member=Lit('VERBOSE')),
                build=_build_re_verbose),
    RewriteRule(name='re_x',          pattern=P.member(obj=P.ident('re'), member=Lit('X')),
                build=_build_re_verbose),
    RewriteRule(
        name='platform_system',
        pattern=P.call(func=P.member(obj=P.ident('platform'), member=Lit('system'))),
        build=_build_platform_system,
    ),
    RewriteRule(
        name='platform_machine',
        pattern=P.call(func=P.member(obj=P.ident('platform'), member=Lit('machine'))),
        build=_build_platform_machine,
    ),
]

TRIE = build_trie(RULES)


def _field_call_default(value):
    """What a dataclass `field(...)` default stands for, as `(kind, expr)`:
    ('value', V) for `field(default=V)`, ('list' | 'dict' | 'set', None) for the
    matching `default_factory`, ('make', F) for any other factory `F`, or None when
    `value` is not such a call."""
    if not isinstance(value, CallExpr):
        return None
    fn = value.func
    is_field = False
    if isinstance(fn, IdentExpr):
        is_field = fn.name == 'field'
    elif isinstance(fn, MemberExpr):
        is_field = fn.member == 'field' and isinstance(fn.obj, IdentExpr) and fn.obj.name == 'dataclasses'
    if not is_field or len(value.args) != 0:
        return None
    for kw in value.kwargs:
        kname = kw[0]
        kval = kw[1]
        if kname == 'default':
            return ('value', kval)
        if kname == 'default_factory':
            if isinstance(kval, IdentExpr):
                if kval.name == 'list' or kval.name == 'dict' or kval.name == 'set':
                    return (kval.name, None)
            return ('make', kval)
    return None


def factory_method_name(field: str) -> str:
    """The method `add_factory_methods` writes for the dataclass field `field`."""
    return '_dataclass_make_' + field


def drop_factory_methods(stmts: list) -> None:
    """Take the methods of `add_factory_methods` out again."""
    from gimple_codegen import _walk_ast_invalidate
    for st in stmts:
        if isinstance(st, StructDef):
            kept: list = []
            for m in st.methods:
                if not _as_str(m.name).startswith('_dataclass_make_'):
                    kept.append(m)
            if len(kept) != len(st.methods):
                st.methods = kept
                _walk_ast_invalidate(st)


def add_factory_methods(stmts: list) -> None:
    """Give each dataclass a method that stores what a field's `default_factory` returns:
    `y: list = field(default_factory=mk)` becomes `def _dataclass_make_y(self): self.y = mk()`.

    The constructor calls it when the field is not given. As a method, the factory's name is
    looked up where the class is written, whichever file constructs the object. Asked twice,
    it adds nothing the second time."""
    from gimple_codegen import _walk_ast_invalidate
    for st in stmts:
        if isinstance(st, FunctionDef):
            add_factory_methods(st.body)
        if not isinstance(st, StructDef) or not _struct_is_dataclass(st):
            continue
        have: dict = {}
        for m in st.methods:
            have[_as_str(m.name)] = True
        for fd in st.fields:
            res = _field_call_default(fd.value)
            fname = _field_decl_name(fd)
            if res is None or res[0] != 'make' or not fname:
                continue
            mname = factory_method_name(fname)
            if mname in have:
                continue
            made = res[1]
            if isinstance(made, LambdaExpr) and len(made.params) == 0:
                made = made.body
            else:
                made = CallExpr(func=made, args=[], kwargs=[], line=fd.line, col=fd.col)
            target = MemberExpr(obj=IdentExpr(name='self', line=fd.line, col=fd.col),
                                member=fname, line=fd.line, col=fd.col)
            st.methods.append(FunctionDef(
                name=mname, params=[('self', None)], return_type=None,
                body=[AssignStmt(target=target, value=made, line=fd.line, col=fd.col)],
                line=fd.line, col=fd.col))
            _walk_ast_invalidate(st)


_CONTAINER_ANN_PREFIXES = {'list': ('list', 'List'), 'dict': ('dict', 'Dict'), 'set': ('set', 'Set')}

# ── dataclass constructor provenance ───────────────────────────────────────
# id(StructDef) -> merged-layout field names CPython's synthesized dataclass
# __init__ (and __match_args__) does NOT take a positional slot for: a field
# declared in a base class that is not itself a dataclass (CPython only
# inherits dataclass fields from dataclass bases — a plain base's annotated
# attribute is storage, not an init parameter) or a `field(init=False, ...)`
# declaration at any dataclass level.
#
# The entry can only be recorded HERE, in desugar_field_defaults: the
# desugaring that follows replaces a `field(init=False, ...)` call with its
# `default` value, erasing the `init=` flag, and the downstream
# `_merge_struct_inheritance` (gimple_codegen) rewrites `.fields` into the
# merged base-first view with no provenance record. Consumers read it back
# through dataclass_noninit_names(): module_gen's gen_module pass seeds
# `gen._struct_noninit_fields` from it, which emit_calls'
# `_lower_struct_constructor` and emit_stmts' dataclass `__match_args__`
# synthesis filter their positional mapping against. Without the filter, a
# `@dataclass class InstDef(Node)` whose `Node` declares
# `context: ... = field(init=False, ...)` maps its six positional
# constructor arguments onto the SEVEN-slot merged layout starting at
# `context`: every node read then answers its neighbour (the measured
# Tools/cases_generator failure — `node.kind` answered `name`, and
# `assert node.kind == "op"` trapped).
_DATACLASS_NONINIT: dict = {}
# The nodes themselves, under the same ids: a freed node's id is given to a new one, and a
# worker that compiles many modules would then read another class's entry for it.
_DATACLASS_NONINIT_NODES: dict = {}


def _struct_is_dataclass(node):
    for d in (getattr(node, 'decorators', None) or []):
        if _decorator_name(d) == 'dataclass':
            return True
    return False


def _field_decl_name(fd):
    if isinstance(fd, AssignStmt):
        tgt = getattr(fd, 'target', None)
        if isinstance(tgt, IdentExpr):
            return _as_str(tgt.name)
        return ''
    if isinstance(fd, VarDecl):
        n = getattr(fd, 'name', None)
        if n is None:
            return ''
        return _as_str(n)
    return ''


def is_initvar_field(field) -> bool:
    """Is `field` a dataclass `InitVar` pseudo-field (not stored on the instance)?

    CPython's dataclass decorator accepts the annotation's `InitVar` wrapper as a
    constructor parameter handed to `__post_init__`; it is not a field of the
    generated `__init__`'s stored data. The annotation is kept as source text on
    the AST node, so both `InitVar[int]` and `dataclasses.InitVar[int]` answer yes.
    """
    ann = getattr(field, 'type_ann', None)
    if not ann:
        return False
    return 'InitVar' in _as_str(ann)


def dataclass_initvars(sdef) -> list:
    """`[(name, field_node)]` of the `InitVar` pseudo-fields of `sdef` in declaration
    order, with a repeated name overriding the earlier row in place (the same order
    CPython's synthesized `__init__` and `__post_init__` signature use)."""
    rows: list = []
    names: list = []
    if sdef is None or not _struct_is_dataclass(sdef):
        return rows
    for fd in (sdef.fields or []):
        if not is_initvar_field(fd):
            continue
        nm = _field_decl_name(fd)
        if not nm:
            continue
        if nm in names:
            rows[names.index(nm)] = (nm, fd)
        else:
            names.append(nm)
            rows.append((nm, fd))
    return rows


def _field_call_init_false(value):
    """True when `value` is a `field(...)` call whose `init` keyword is
    False — CPython then keeps the field OUT of the synthesized dataclass
    __init__ and __match_args__. Mirrors _field_call_default's field-call
    recognition (both the bare `field` and the `dataclasses.field` spelling)."""
    if not isinstance(value, CallExpr):
        return False
    fn = value.func
    is_field = False
    if isinstance(fn, IdentExpr):
        is_field = fn.name == 'field'
    elif isinstance(fn, MemberExpr):
        is_field = (fn.member == 'field' and isinstance(fn.obj, IdentExpr)
                    and fn.obj.name == 'dataclasses')
    if not is_field:
        return False
    for kw in value.kwargs:
        kname = kw[0]
        kval = kw[1]
        # Truthiness, not `is False`: self-built, a bool read off the node is
        # a plain word that no identity test against False matches.
        if kname == 'init' and isinstance(kval, BoolLiteral) and not kval.value:
            return True
    return False


def _as_boollit_value(node):
    """The truth of a BoolLiteral. Not an `is True` test: see above."""
    return True if getattr(node, 'value', None) else False


def _record_dataclass_noninit(stmts):
    """Populate _DATACLASS_NONINIT for every @dataclass StructDef reachable
    from `stmts` (module level plus function bodies — nested classes are
    rewritten too, so their provenance is recorded in the same scope)."""
    scope = {}

    def _collect(ns):
        for st in (ns or []):
            if st is None:
                continue
            if isinstance(st, StructDef):
                nm = _as_str(getattr(st, 'name', ''))
                if nm and nm not in scope:
                    scope[nm] = st
            if isinstance(st, FunctionDef):
                _collect(getattr(st, 'body', None))

    _collect(stmts)
    if not scope:
        return
    info_names = {}
    info_initfalse = {}
    info_dc = {}

    def _class_info(cn):
        if cn in info_names:
            return True
        c = scope.get(cn)
        if c is None:
            return False
        nms = []
        inits = set()
        for fd in (c.fields or []):
            fn = _field_decl_name(fd)
            if not fn:
                continue
            nms.append(fn)
            if _field_call_init_false(getattr(fd, 'value', None)):
                inits.add(fn)
        info_names[cn] = nms
        info_initfalse[cn] = inits
        info_dc[cn] = _struct_is_dataclass(c)
        return True

    def _ancestor_order(cn, seen, out):
        # `cn`'s bases in _merge_struct_inheritance's own order (each
        # base's bases first, the base itself last), then `cn`.
        if cn in seen or not _class_info(cn):
            return
        seen.add(cn)
        c = scope.get(cn)
        for bn in (getattr(c, 'bases', None) or []):
            _ancestor_order(_as_str(bn), seen, out)
        out.append(cn)

    def _merged_names(cn, seen, out):
        # `cn`'s MERGED field names in the merge's own order (each base's
        # merged names first, the class's own names last) — mirrors
        # _merge_struct_inheritance (gimple_codegen), whose merged
        # `.fields` is the layout the constructor positional mapping runs
        # against. Walking only `cn`'s own fields would miss an inherited
        # `field(init=False, ...)` like Tools/cases_generator's
        # `Node.context`: CPython keeps it out of every subclass's
        # synthesized __init__/__match_args__ too, but it is NOT in the
        # subclass's own field list (the merge folds it in base-first).
        if cn in seen or not _class_info(cn):
            return
        seen.add(cn)
        c = scope.get(cn)
        for bn in (getattr(c, 'bases', None) or []):
            _merged_names(_as_str(bn), seen, out)
        for fd in (c.fields or []):
            fn = _field_decl_name(fd)
            if fn and fn not in out:
                out.append(fn)

    for cn in scope:
        sd = scope[cn]
        # The desugar recurses into function bodies, re-running this
        # recorder on the NARROWER body scope; the module-level run (which
        # sees the full class scope) already recorded those nodes, and
        # recomputing them against the narrow scope would drop the
        # base-provenance entries — never overwrite.
        if id(sd) in _DATACLASS_NONINIT:
            continue
        if not _struct_is_dataclass(sd):
            continue
        _class_info(cn)
        mnames = []
        _merged_names(cn, set(), mnames)
        excluded = []
        for fn in mnames:
            if fn in excluded:
                continue
            # Declaring class: the own class's declaration wins (CPython
            # override semantics); else the first base that has it.
            decl = None
            if fn in info_names.get(cn, ()):
                decl = cn
            else:
                seen = set()
                ob_list = []
                c0 = scope.get(cn)
                for bn in (getattr(c0, 'bases', None) or []):
                    _ancestor_order(_as_str(bn), seen, ob_list)
                for obn in ob_list:
                    if fn in info_names.get(obn, ()):
                        decl = obn
                        break
            if decl is None:
                # Declared in a base this module cannot see (cross-module
                # base): no provenance — keep the legacy mapping.
                continue
            if decl != cn:
                if not info_dc.get(decl) or fn in info_initfalse.get(decl, ()):
                    excluded.append(fn)
            elif fn in info_initfalse.get(decl, ()):
                excluded.append(fn)
        _DATACLASS_NONINIT[id(sd)] = excluded
        _DATACLASS_NONINIT_NODES[id(sd)] = sd


def dataclass_noninit_names(node):
    """The _DATACLASS_NONINIT entry recorded for a StructDef node by
    desugar_field_defaults, or None when the node has no entry (not a
    dataclass, or a tree that never ran the desugar)."""
    v = _DATACLASS_NONINIT.get(id(node))
    if v is None:
        return None
    return v


# ── @dataclass value equality (compiled path) ─────────────────────────────
# A `@dataclass` is a plain Python class in the SOURCE, so the compiled path
# used to get no `__eq__`/`__hash__` at all: `a == b` fell through to the
# struct-pointer comparison, and every set/dict lookup keyed by pointer. The
# interpreter has its own answer (myinterpreter's `_DATACLASS_EQ_SPECS`,
# `MojoInstance.__eq__`/`__hash__`); it does not run this module, so this is
# the compiled path's single implementation, not a second one.
#
# Field collection is CPython's: the class's fields in declaration order. The
# merge in `_merge_struct_inheritance` has already folded dataclass bases in
# (base fields first), and that is the only point where a CROSS-MODULE base's
# fields are visible, which is why this runs after the merge rather than in
# the pre-codegen rewrite. `own_dunders` says which method nodes the class
# itself declared before the merge, so an inherited `__eq__`/`__hash__` is
# not mistaken for the user's own.

def _decorator_name(d):
    """The name a decorator node spells, or ''.

    A bare `@dataclass` reaches the AST as the plain STRING `'dataclass'`
    (`_struct_is_dataclass` reads it the same way); a parameterised one is a
    `CallExpr` whose `func` is an `IdentExpr`/`MemberExpr`."""
    if isinstance(d, CallExpr):
        d = d.func
    if isinstance(d, str):
        return d.lstrip('@')
    if isinstance(d, IdentExpr):
        return _as_str(d.name)
    if isinstance(d, MemberExpr):
        return _as_str(d.member)
    return ''


def _dataclass_options(sd):
    """The dataclass decorator's keyword options, or None when `sd` is not a
    `@dataclass`. Only the booleans this synthesis reads are returned."""
    dec = None
    for d in (getattr(sd, 'decorators', None) or []):
        if _decorator_name(d) == 'dataclass':
            dec = d
            break
    if dec is None:
        return None
    opts = {}
    if isinstance(dec, CallExpr):
        for kw_name, kw_val in (dec.kwargs or []):
            if isinstance(kw_val, BoolLiteral):
                opts[_as_str(kw_name)] = bool(_as_boollit_value(kw_val))
    return opts


def _dc_field_names(sd):
    """`sd`'s field names in declaration order (the merged layout), excluding the
    `InitVar` pseudo-fields CPython keeps out of the stored dataclass fields."""
    names = []
    for fd in (sd.fields or []):
        if is_initvar_field(fd):
            continue
        fn = _field_decl_name(fd)
        if fn and fn not in names:
            names.append(fn)
    return names


def _dc_member(owner, field):
    return MemberExpr(obj=IdentExpr(name=owner), member=field)


def _dc_addr(node, line):
    """`a and b and c` from a list of comparison nodes (True when empty)."""
    if not node:
        return BoolLiteral(value=True, line=line, col=0)
    out = node[0]
    for nxt in node[1:]:
        out = BinaryOp(op='and', left=out, right=nxt, line=line, col=0)
    return out


def _dc_eq_method(sd_name, fields, line):
    """`def __eq__(self, other: S) -> bool:` comparing every field in order."""
    cmps = [BinaryOp(op='==',
                     left=_dc_member('self', f),
                     right=_dc_member('other', f),
                     line=line, col=0)
            for f in fields]
    body = [ReturnStmt(value=_dc_addr(cmps, line), line=line, col=0)]
    return FunctionDef(name='__eq__',
                       params=[('self', None), ('other', sd_name)],
                       return_type='bool', body=body, line=line, col=0)


def _dc_hash_method(fields, line):
    """`def __hash__(self) -> int: return hash(self.a) ^ hash(self.b) ...`.

    Each field is hashed by its OWN static type, which is what makes a field
    that is itself a `@dataclass` (a struct pointer) hash by its value: the
    codegen's `hash(x)` dispatches to that struct's synthesized `__hash__`.
    Routing the fields through one `hash((self.a, ...))` instead would leave
    a nested struct as a bare pointer word in the tuple, whose content hash
    the runtime cannot recover. XOR is a legal combining function here — the
    set/dict comparison always checks `__eq__` after the hash matches, so a
    collision only costs a comparison, while a hash that is constant for
    equal values is the requirement that must hold."""
    acc = None
    for f in fields:
        call = CallExpr(func=IdentExpr(name='hash'),
                        args=[_dc_member('self', f)], kwargs=[],
                        line=line, col=0)
        # Plain if/else, not a conditional expression: the self-hosted
        # compiler pins a local's type at its first binding, and a ternary
        # returning AST nodes from one arm and None from the other is the
        # shape that has bitten this file before.
        if acc is None:
            acc = call
        else:
            acc = BinaryOp(op='^', left=acc, right=call, line=line, col=0)
    if acc is None:
        acc = IntLiteral(value=0, line=line, col=0)
    body = [ReturnStmt(value=acc, line=line, col=0)]
    return FunctionDef(name='__hash__', params=[('self', None)],
                       return_type='int', body=body, line=line, col=0)


def _dc_unhashable_method(sd_name, line):
    """CPython's `__hash__ = None` for a mutable eq=True dataclass, spelled as
    the raise it means so `hash(x)` and a set insert behave the same way."""
    msg = "unhashable type: '" + sd_name + "'"
    call = CallExpr(func=IdentExpr(name='TypeError'),
                    args=[StringLiteral(value=msg)], kwargs=[],
                    line=line, col=0)
    return FunctionDef(name='__hash__', params=[('self', None)],
                       return_type='int',
                       body=[RaiseStmt(value=call, line=line, col=0)],
                       line=line, col=0)


def _dunder_key(sd, method_name: str) -> str:
    """The `own_dunders` key saying class `sd` declares `method_name` itself."""
    return _as_str(sd.name) + ':' + str(getattr(sd, 'line', 0) or 0) + '.' + method_name


def add_dataclass_eq_methods(struct_defs, own_dunders):
    """Give every `@dataclass` in `struct_defs` CPython's synthesized
    `__eq__`/`__hash__`, unless the class itself defines that dunder.

    Run AFTER `_merge_struct_inheritance`, so `sd.fields` is the merged
    base-first layout (a cross-module dataclass base's fields are only
    visible at that point). An inherited copy of a dunder this synthesis is
    about to (re)define is dropped first: the merge injects base method
    nodes into `sd.methods`, and leaving both would emit two definitions of
    the same symbol. A class that declares the dunder ITSELF keeps it —
    `own_dunders` holds a `_dunder_key` per pre-merge method for exactly that
    question.

    Exact CPython rules: `eq=False` synthesizes nothing; `__hash__` is the
    field-value hash when `eq and (frozen or unsafe_hash)`, is
    `None`-equivalent (a TypeError) for a mutable eq=True class, and is left
    alone (object identity) otherwise.
    """
    for sd in struct_defs:
        if not isinstance(sd, StructDef):
            continue
        if getattr(sd, '_dataclass_eq_synth', False):
            continue
        opts = _dataclass_options(sd)
        if opts is None:
            continue
        sd._dataclass_eq_synth = True
        sd_name = _as_str(sd.name)
        line = getattr(sd, 'line', 0) or 0
        own_eq = bool(own_dunders) and _dunder_key(sd, '__eq__') in own_dunders
        own_hash = bool(own_dunders) and _dunder_key(sd, '__hash__') in own_dunders
        eq = opts.get('eq', True)
        frozen = opts.get('frozen', False)
        unsafe = opts.get('unsafe_hash', False)
        add_eq = eq and not own_eq
        add_hash = False
        unhashable = False
        if own_eq and not own_hash:
            # Python puts `__hash__ = None` in a class's own dict when the
            # class defines `__eq__` without one, so the dataclass decorator
            # sees an explicit hash and leaves the type unhashable.
            unhashable = True
        elif not own_hash:
            if eq and (frozen or unsafe):
                add_hash = True
            elif (eq and not frozen) or (unsafe and not eq and not frozen):
                # CPython 3.11+ `_hash_action`'s `_hash_set_none` rows.
                unhashable = True
        # Drop the inherited copies of the dunders this class now defines. A
        # name is only redefined here when the class has no own method of it,
        # so every method of that name is an inherited copy.
        if add_eq or add_hash or unhashable:
            redefined = set()
            if add_eq:
                redefined.add('__eq__')
            if add_hash or unhashable:
                redefined.add('__hash__')
            kept = []
            for m in (sd.methods or []):
                mn = _as_str(getattr(m, 'name', ''))
                if mn in redefined:
                    continue
                kept.append(m)
            sd.methods = kept
        fields = _dc_field_names(sd)
        new_methods = []
        if add_eq:
            new_methods.append(_dc_eq_method(sd_name, fields, line))
        if add_hash:
            new_methods.append(_dc_hash_method(fields, line))
        elif unhashable:
            new_methods.append(_dc_unhashable_method(sd_name, line))
        if new_methods:
            sd.methods = list(sd.methods or []) + new_methods
            # An in-place mutation of a node `_walk_ast` memoises by identity
            # (the merge invalidates the same way for the same reason).
            try:
                from gimple_codegen import _walk_ast_invalidate
                _walk_ast_invalidate(sd)
            except Exception:
                pass
    return struct_defs


# Typed receivers on purpose: compiled, a `None` stored through an untyped
# receiver goes through run-time attribute dispatch and arrives as the word 0,
# which a later `value is None` does not recognize as None.
def _drop_assign_value(fd: AssignStmt) -> None:
    fd.value = None


def _drop_vardecl_value(fd: VarDecl) -> None:
    fd.value = None


def desugar_field_defaults(stmts: list) -> list:
    """Make a dataclass `field(...)` default mean what it says.

    The call was never evaluated, so `items: list = field(default_factory=list)`
    left the member NULL and the first `.append` crashed (31 such fields in
    fire_compiler.py alone, which the self-hosted compiler reads as NULL).
    `default=V` becomes the plain default `= V`. A `list` / `dict` / `set`
    factory becomes a field with NO initializer and a container annotation,
    which is the shape `_alloc_<S>` already builds as a fresh container for every
    instance (a literal `= []` would be one object shared by all instances).
    Nested classes (inside function bodies) are rewritten too."""
    # BEFORE the rewrite loop below erases the `field(...)` calls: record
    # which dataclass fields CPython keeps out of the synthesized __init__
    # (see _DATACLASS_NONINIT's docstring for why only this point in the
    # pipeline can see the `init=` flag).
    _record_dataclass_noninit(stmts)
    add_factory_methods(stmts)
    for st in stmts:
        if isinstance(st, StructDef):
            for fd in st.fields:
                res = _field_call_default(fd.value)
                if res is None:
                    continue
                kind = res[0]
                if kind == 'make':
                    continue        # `add_factory_methods` modelled it
                if kind == 'value':
                    fd.value = res[1]
                else:
                    if isinstance(fd, VarDecl):
                        _drop_vardecl_value(fd)
                    else:
                        _drop_assign_value(fd)
                    ann = _as_str(fd.type_ann) if fd.type_ann is not None else ''
                    ok = False
                    for pre in _CONTAINER_ANN_PREFIXES[kind]:
                        if ann.startswith(pre):
                            ok = True
                    if not ok:
                        fd.type_ann = kind
        elif isinstance(st, FunctionDef):
            desugar_field_defaults(st.body)
    return stmts


def _qualify_names(node, owner: str, names: set):
    """`node` with each read of a name in `names` spelled `owner.<name>`. A
    lambda or comprehension body does not see class-body names, so is left."""
    if not dataclasses.is_dataclass(node) or isinstance(node, (LambdaExpr, Comprehension)):
        return node
    if isinstance(node, IdentExpr):
        if _as_str(node.name) in names:
            return MemberExpr(obj=IdentExpr(name=owner, line=node.line, col=node.col),
                              member=node.name, line=node.line, col=node.col)
        return node
    for f in dataclasses.fields(node):
        if f.name in _SKIP_FIELDS:
            continue
        val = getattr(node, f.name)
        if dataclasses.is_dataclass(val):
            setattr(node, f.name, _qualify_names(val, owner, names))
        elif isinstance(val, list):
            for i in range(len(val)):
                item = val[i]
                if dataclasses.is_dataclass(item):
                    val[i] = _qualify_names(item, owner, names)
                elif isinstance(item, tuple) and len(item) == 2:
                    # dict pairs and keyword arguments
                    k = item[0]
                    v = item[1]
                    if dataclasses.is_dataclass(k):
                        k = _qualify_names(k, owner, names)
                    if dataclasses.is_dataclass(v):
                        v = _qualify_names(v, owner, names)
                    val[i] = (k, v)
    return node


def qualify_class_body_refs(stmts: list) -> None:
    """A class-body value may read an earlier attribute of the same body by
    its bare name (`nowhitespace = '[^' + whitespace[1:]`, textwrap). No scope
    holds those names where the value is evaluated, so they read as 0; spell
    them `Cls.name`, which is what they mean."""
    for st in (stmts or []):
        if not isinstance(st, StructDef):
            continue
        owner = _as_str(st.name)
        names: set = set()
        for field in (st.fields or []):
            if isinstance(field, AssignStmt) and isinstance(field.target, IdentExpr):
                aname = _as_str(field.target.name)
            elif isinstance(field, VarDecl) and field.value is not None:
                aname = _as_str(field.name)
            else:
                continue
            if names and field.value is not None:
                field.value = _qualify_names(field.value, owner, names)
            names.add(aname)


def rewrite(stmts: list) -> list:
    """Entry point: run the full registered ruleset over a parsed module."""
    stmts = desugar_field_defaults(stmts)
    qualify_class_body_refs(stmts)
    for st in (stmts or []):
        _collect_sys_aliases(st)
    return rewrite_module(stmts, TRIE)


def rewrite_node(node) -> object:
    """Entry point for rewriting a single expression/statement node, not a
    whole module — needed for f-string interpolations, which gimple_codegen.py
    parses lazily at codegen time (from raw source text still embedded in a
    StringLiteral node) rather than upfront alongside the rest of the module,
    so they never pass through rewrite() otherwise."""
    return _rewrite_node(node, TRIE)


# ─── Plain `Enum` classes ──────────────────────────────────────────────────
#
# `class Color(Enum): RED = 1` used to go through the run-time metaclass
# transform (gimple_codegen._transform_enum_classes), which leaves a member as
# the bare value: `Color.RED` was the int 1, so `.name`, `.value`, `str()`,
# iteration and `Color(2)` all failed or printed the number.
#
# The desugar below gives a member real identity with nothing but features the
# compiler already types well: an ordinary class (`name`, `value`, `__str__`,
# `__repr__`), one typed module global per member (`Color__RED`), the member
# list (`Color__members`) and a lookup function (`Color__lookup`). References
# are then rewritten to those globals: `Color.RED` -> `Color__RED`,
# `Color(2)` -> `Color__lookup(2)`, and an iteration over the class itself
# (`for c in Color`, `[c for c in Color]`, `list(Color)`, `len(Color)`) ->
# `Color__members`.
#
# Deliberately narrow, so a shape this does not model keeps the old transform
# instead of being modelled wrongly: base exactly `Enum`; body only
# `NAME = <int|float|str literal or its negation>` members and `def` methods;
# no `auto()`, no `Flag` / `IntEnum` (an `IntEnum` member must also be an int).
# Aliases (a repeated value) resolve to the first member, as in CPython.

_ENUM_ITER_BUILTINS = frozenset({'list', 'tuple', 'len', 'sorted', 'enumerate', 'reversed', 'set', 'iter'})


def _enum_literal_src(expr):
    """Python source for a literal member value, or None when it is not one."""
    if isinstance(expr, IntLiteral):
        return str(expr.value)
    if isinstance(expr, FloatLiteral):
        return repr(expr.value)
    if isinstance(expr, StringLiteral) and not getattr(expr, 'is_bytes', False):
        return repr(_as_str(expr.value))
    if (isinstance(expr, UnaryOp) and expr.op == '-'
            and isinstance(expr.operand, (IntLiteral, FloatLiteral))):
        return '-' + _enum_literal_src(expr.operand)
    return None


def _plain_enum_members(sd):
    """[(NAME, value-source)] for a plain `Enum` StructDef this pass models,
    else None."""
    if not isinstance(sd, StructDef):
        return None
    # Element by element, not `list(sd.bases) != ['Enum']`: compiled, the copy
    # of an untyped list holds plain words, which never equal a string, so the
    # self-built compiler rejected every enum.
    bases = sd.bases or []
    if len(bases) != 1 or _as_str(bases[0]) != 'Enum':
        return None
    out = []
    for f in sd.fields or []:
        if not (isinstance(f, AssignStmt) and isinstance(f.target, IdentExpr)):
            return None
        name = _as_str(f.target.name)
        src = _enum_literal_src(f.value)
        if src is None or name.startswith('_'):
            return None
        out.append((name, src))
    if not out:
        return None
    if getattr(sd, 'comptime_aliases', None):
        return None
    # One `value` field has one C type: an enum mixing int, float and str
    # members would store some of them as the wrong kind, so it keeps the
    # old transform.
    kinds = set()
    for (_n, v) in out:
        kinds.add('s' if v[:1] in ('"', "'") else ('f' if ('.' in v or 'e' in v) else 'i'))
    if len(kinds) != 1:
        return None
    return out


def _desugar_one_enum(sd, members):
    """The statements replacing one plain-Enum StructDef, and its member names
    (aliases included)."""
    cls = _as_str(sd.name)
    first_by_value = {}
    lines = [
        'class %s:' % cls,
        '    def __init__(self, name: str, value):',
        '        self.name = name',
        '        self.value = value',
    ]
    own = set(_as_str(m.name) for m in sd.methods or [])
    if '__str__' not in own:
        lines += ['    def __str__(self) -> str:', '        return "%s." + self.name' % cls]
    if '__repr__' not in own:
        lines += ['    def __repr__(self) -> str:',
                  '        return "<%s." + self.name + ": " + repr(self.value) + ">"' % cls]
    ordered = []
    names = []
    for (n, v) in members:
        names.append(n)
        if v in first_by_value:
            lines.append('%s__%s = %s__%s' % (cls, n, cls, first_by_value[v]))
        else:
            first_by_value[v] = n
            ordered.append(n)
            lines.append('%s__%s = %s("%s", %s)' % (cls, n, cls, n, v))
    lines.append('%s__members = [%s]' % (cls, ', '.join('%s__%s' % (cls, n) for n in ordered)))
    lines += [
        'def %s__lookup(v) -> %s:' % (cls, cls),
        '    for m in %s__members:' % cls,
        '        if m.value == v:',
        '            return m',
        '    raise ValueError(repr(v) + " is not a valid %s")' % cls,
    ]
    stmts = Parser(py_tokenize('\n'.join(lines) + '\n')).parse_module()
    for st in stmts:
        if isinstance(st, StructDef) and _as_str(st.name) == cls:
            for m in sd.methods or []:
                st.methods.append(m)
            st.decorators = list(sd.decorators or [])
            break
    # ...and bind every member AND the member list as CLASS ATTRIBUTES of the
    # class itself. A module that IMPORTS this enum reads `mod.KIND.TYPEDEF`
    # and `for k in mod.KIND` through the class-as-value lowering, which
    # reaches the runtime class table, not this module's globals: without
    # these bindings an imported member read was an AttributeError and an
    # imported iteration was the class's type-tag word ("object is not
    # iterable"). The `__members__` name is what `mojo_class_members` answers,
    # which is the runtime half of that iteration (see `mojo_iter_boxed_list`
    # and emit_loops' word-loop probe). Local references are still rewritten
    # to the faster globals below; these are for the cross-module reader.
    #
    # The marker keeps `_rewrite_enum_node` from rewriting the TARGET of these
    # same statements back to the globals (it would see `KIND.TYPEDEF` and
    # turn it into `KIND__TYPEDEF = KIND__TYPEDEF`).
    binds = Parser(py_tokenize('\n'.join(
        ['%s.%s = %s__%s' % (cls, n, cls, n) for n in names]
        + ['%s.__members__ = %s__members' % (cls, cls)]) + '\n')).parse_module()
    for st in binds:
        st._enum_classattr_binding = True
    stmts.extend(binds)
    return stmts, names


def _iter_enum_name(node, enums):
    """The enum class a bare `IdentExpr` iterable names, else None."""
    if isinstance(node, IdentExpr) and _as_str(node.name) in enums:
        return _as_str(node.name)
    return None


def _rewrite_enum_node(node, enums):
    if not dataclasses.is_dataclass(node):
        return node
    # `KIND.TYPEDEF = KIND__TYPEDEF` / `KIND.__members__ = KIND__members`, the
    # class-attribute bindings `_desugar_one_enum` adds for cross-module
    # readers: the TARGET must stay a member expression, so do not descend.
    if getattr(node, '_enum_classattr_binding', False):
        return node
    for f in dataclasses.fields(node):
        if f.name in _SKIP_FIELDS:
            continue
        val = getattr(node, f.name)
        if dataclasses.is_dataclass(val):
            setattr(node, f.name, _rewrite_enum_node(val, enums))
        elif isinstance(val, list):
            for i in range(len(val)):
                if dataclasses.is_dataclass(val[i]):
                    val[i] = _rewrite_enum_node(val[i], enums)
    if isinstance(node, MemberExpr) and isinstance(node.obj, IdentExpr):
        en = _as_str(node.obj.name)
        if en in enums and _as_str(node.member) in ('__name__', '__qualname__'):
            # The metaclass path answered this; a plain class has no static
            # `__name__`, and for an enum it is just the class's own name.
            return StringLiteral(value=en, line=node.line, col=node.col)
        if en in enums and _as_str(node.member) in enums[en]:
            return IdentExpr(name='%s__%s' % (en, _as_str(node.member)),
                             line=node.line, col=node.col)
    if isinstance(node, CallExpr) and isinstance(node.func, IdentExpr) and not node.kwargs:
        fn = _as_str(node.func.name)
        if fn in enums and len(node.args) == 1:
            return CallExpr(func=IdentExpr(name=fn + '__lookup', line=node.line, col=node.col),
                            args=list(node.args), kwargs=[], line=node.line, col=node.col)
        if fn in _ENUM_ITER_BUILTINS and len(node.args) >= 1:
            en = _iter_enum_name(node.args[0], enums)
            if en is not None:
                node.args[0] = IdentExpr(name=en + '__members', line=node.line, col=node.col)
    if isinstance(node, ForStmt):
        en = _iter_enum_name(node.iterable, enums)
        if en is not None:
            node.iterable = IdentExpr(name=en + '__members', line=node.line, col=node.col)
    if isinstance(node, Generator):
        en = _iter_enum_name(node.iterable, enums)
        if en is not None:
            node.iterable = IdentExpr(name=en + '__members')
    return node


def desugar_enums(stmts: list) -> list:
    """Replace every module-level plain `Enum` class by the class, member
    globals and helpers described above, and rewrite the references to it.
    Enums this does not model are left untouched for the old transform."""
    enums = {}
    out = []
    for st in stmts:
        members = _plain_enum_members(st)
        if members is None:
            out.append(st)
            continue
        # Index the pair: a tuple-unpack of an untyped call result gives erased
        # slots in the compiled compiler, and `extend` of an erased word appends
        # it as ONE element, leaving a non-node in the module's statement list.
        _one = _desugar_one_enum(st, members)
        new_stmts: list = _one[0]
        names: list = _one[1]
        enums[_as_str(st.name)] = set(names)
        for _ns in new_stmts:
            out.append(_ns)
    if not enums:
        return stmts
    for i in range(len(out)):
        out[i] = _rewrite_enum_node(out[i], enums)
    return out
