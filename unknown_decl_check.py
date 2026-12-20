"""Unknown-declaration check: a bare name read in a module that nothing binds.

Modular's compiler rejects a read of a name no declaration can supply, at the
use site, before any code is generated:

    kgen_lsp_check_parse_error.mojo:35:13: error: use of unknown declaration 'this_name_does_not_exist'
        var x = this_name_does_not_exist
                ^~~~~~~~~~~~~~~~~~~~~~~~

Without this pass the codegen's own fallback answers the read instead: an
unresolved identifier lowers to `(int64_t)0  /* ct param or undeclared: NAME */`,
a silent zero, and a build of a file that does not compile succeeds.

The check is deliberately conservative, so that it can only reject names that
are bound NOWHERE a valid program could bind them:

  * a name is bound if any declaration, import, parameter, loop/with/except/
    walrus/comprehension target, global/nonlocal or keyword name in the module
    spells it (every string field of every node counts, identifiers inside a
    dotted or comma-separated string included);
  * a name the stdlib declares at top level (the implicit prelude: `Int`,
    `String`, `UnsafePointer`, ...) is not reported, because this pass does
    not model the prelude's exact export list;
  * Python builtins and the runtime's own implicit names are not reported;
  * a module with a wildcard import (`from m import *`) is not checked, since
    its names are unknown here.

Only loads are checked. A name in a binding position (assignment, `for`,
`with ... as`, the target of `del`, a match capture) is a declaration. The
whole `alias NAME = value` declaration is one: its target (including bracket
parameters) binds, and its value is not a read — the value is a compile-time
expression this pass does not model, and an alias it cannot resolve must leave
its consumers undecided rather than become a false positive.
"""

import dataclasses
import functools
import os
import re

import fire_compiler as N
# `_as_str`/`_as_list` are the compiled-backend static-view helpers (identity
# in CPython, `-> str`/`-> list` annotations that stop the self-hosted
# compiler erasing the value to a tagged int64 word): every name read back
# out of a dataclass field, a tuple slot or a list element in this pass must
# go through them before a set-membership test -- and, on the bound side,
# before it ENTERS a set (`_Scan._strs`' findall results, an IdentExpr
# binding's `node.name`, the stdlib-scan group captures) -- or the test
# lowers to an int dispatch on the box bits and answers by pointer hash, not
# by content, and a set holding box-bit words is dereferenced as `char *`
# elements by `mojo_set_contains_str` (measured in the compiled binary:
# 'print'/'len'/parameter names read as undeclared, non-deterministically
# across runs, and a plain `add3` call segfaulting in
# `mojo_set_contains_str` from `unknown_reads`).
from fire_compiler import _COMPTIME_TYPE_FUNCS, _BUILTIN_NAMES, _as_list, _as_str

# Fields whose IdentExpr (directly, or inside a tuple/list target) is a
# declaration rather than a read.
_BINDING_FIELDS = frozenset({'target', 'targets', 'alias', 'pattern', 'patterns'})

# Nodes whose string fields are data (string contents, dotted paths), not names.
_NON_NAME_NODES = (N.StringLiteral, N.TstringLiteral, N.DottedLiteral)

# Fields that hold an attribute name, not a binding.
_NON_BINDING_STR_FIELDS = frozenset({'member'})

# A backtick-escaped identifier (`var `!` = 1`) is one identifier spelling, not
# two punctuations: the parser keeps the backticks in the name, so a binding
# walk that only knew `[A-Za-z_]\w*` bound NOTHING for it and then reported the
# read of the same spelling as undeclared.
_IDENT_RE = re.compile(r'`[^`\n]+`|[A-Za-z_]\w*')

# Fields whose reads are not checked here. A decorator's or `@align(...)`'s
# arguments are compile-time arguments that elaborate.py resolves and reports
# with its own `use of unknown declaration` diagnostic, after the module's
# output is built (the LSP recovery contract); their bindings still count.
_UNCHECKED_READ_FIELDS = frozenset({'decorators', 'align_expr'})

# Declaration keywords. The parser surfaces some of them as identifiers (a
# bare `alias X = ...` is an expression statement reading `alias`), and a
# keyword is never an undeclared name.
_KEYWORDS = frozenset({
    'var', 'let', 'alias', 'comptime', 'def', 'fn', 'struct', 'trait', 'class',
    'ref', 'raise', 'return', 'import', 'from', 'with', 'as', 'in', 'not',
    'and', 'or', 'is', 'if', 'elif', 'else', 'while', 'for', 'try', 'except',
    'finally', 'pass', 'break', 'continue', 'yield', 'await', 'async', 'del',
    'global', 'nonlocal', 'assert', 'lambda', 'match', 'case', 'mut', 'owned',
    'read', 'out', 'inout', 'borrowed', 'where',
})

# Names the runtime supplies in every scope without a declaration.
# Compile-time intrinsics the compiler lowers by name, with no declaration in
# any source file. `constrained` is handled in myinterpreter.py and in
# mojo/backend_gimple/emit_calls.py (the `name == 'constrained'` sites).
# `conforms_to` is NOT listed here: it is
# in GimpleGen._KNOWN_SIGS, read by _compiler_runtime_names().
# `__mlir_op` / `__mlir_attr` / `__mlir_type` are Mojo's own MLIR escape
# hatches (`__mlir_op.`index.add`(a, b)`); the stdlib is written in them.
# `create_future` is the event loop's future constructor, lowered by name in
# mojo/backend_gimple/emit_calls.py and mojo/middle/coro.py. `Event` and
# `Future` are the same Awaitable protocol's other two no-arg constructors,
# lowered by name at the same sites to the `__mojo_event_new` /
# `__mojo_future_new` shims (emit_calls.py, emit_methods.py, module_shared.py,
# coro.py); no source file declares them either. The unknown-decl pass landed
# in 0d277236a whitelisting only `create_future`, and refused the gate's
# coro-future-await job's bare `Event()` as "use of unknown declaration".
# `type_of` / `__type_of` are the compile-time type builtins, whose canonical
# set is `fire_compiler._COMPTIME_TYPE_FUNCS` (shared with ownership_check):
# their argument's STATIC TYPE is the result, so no runtime symbol exists.
_INTRINSIC_LITERALS = frozenset({
    'constrained', '__mlir_op', '__mlir_attr', '__mlir_type', 'create_future',
    'Event', 'Future',
})
# NO `|` unions anywhere on this path, at module level or in a function: the
# compiled compiler lowers `set_a | set_b` to `mojo_or_word` -- a bitwise OR
# of the two pointers, double-boxed -- so a union result is a garbage word,
# not a set (measured in the generated C for both this module's unions and
# `unknown_reads`' `scan.bound | _known_names()`; module_gen.py's
# `_gmh_pending_module_global_field_type` note records the same union
# dropping `_COMPTIME_TYPE_FUNCS` through this very global). Membership is
# therefore tested against each component set separately
# (`_known_name_sets`), and the two union-shaped globals below are built by
# `update` -- kept only for readers outside this module; the check itself
# never reads them.
_COMPILE_TIME_INTRINSICS = set(_INTRINSIC_LITERALS)
_COMPILE_TIME_INTRINSICS.update(_COMPTIME_TYPE_FUNCS)

_RUNTIME_NAME_LITERALS = frozenset({
    'self', 'Self', '__file__', '__name__', '__init__', '__class__',
})
_RUNTIME_NAMES = set(_RUNTIME_NAME_LITERALS)
_RUNTIME_NAMES.update(_KEYWORDS)
_RUNTIME_NAMES.update(_COMPILE_TIME_INTRINSICS)
_RUNTIME_NAMES.update(_BUILTIN_NAMES)  # direct import: `getattr(N, ...)` on a module is a dynamic lookup in the compiled compiler (None/True/... read as undeclared)

# Python's builtin names, as `dir(builtins)` lists them (generated from CPython 3.14). A literal,
# not `dir(...)` at run time: the self-hosted compiled compiler has no host builtins module to
# enumerate, so `issubclass`, `Exception`, ... read as undeclared there.
_PY_BUILTIN_NAMES = frozenset({
    'ArithmeticError', 'AssertionError', 'AttributeError', 'BaseException', 'BaseExceptionGroup',
    'BlockingIOError', 'BrokenPipeError', 'BufferError', 'BytesWarning', 'ChildProcessError',
    'ConnectionAbortedError', 'ConnectionError', 'ConnectionRefusedError', 'ConnectionResetError',
    'DeprecationWarning', 'EOFError', 'Ellipsis', 'EncodingWarning', 'EnvironmentError',
    'Exception', 'ExceptionGroup', 'False', 'FileExistsError', 'FileNotFoundError',
    'FloatingPointError', 'FutureWarning', 'GeneratorExit', 'IOError', 'ImportCycleError',
    'ImportError', 'ImportWarning', 'IndentationError', 'IndexError', 'InterruptedError',
    'IsADirectoryError', 'KeyError', 'KeyboardInterrupt', 'LookupError', 'MemoryError',
    'ModuleNotFoundError', 'NameError', 'None', 'NotADirectoryError', 'NotImplemented',
    'NotImplementedError', 'OSError', 'OverflowError', 'PendingDeprecationWarning',
    'PermissionError', 'ProcessLookupError', 'PythonFinalizationError', 'RecursionError',
    'ReferenceError', 'ResourceWarning', 'RuntimeError', 'RuntimeWarning', 'StopAsyncIteration',
    'StopIteration', 'SyntaxError', 'SyntaxWarning', 'SystemError', 'SystemExit', 'TabError',
    'TimeoutError', 'True', 'TypeError', 'UnboundLocalError', 'UnicodeDecodeError',
    'UnicodeEncodeError', 'UnicodeError', 'UnicodeTranslateError', 'UnicodeWarning', 'UserWarning',
    'ValueError', 'Warning', 'ZeroDivisionError', '_IncompleteInputError', '__build_class__',
    '__debug__', '__doc__', '__import__', '__lazy_import__', '__loader__', '__name__',
    '__package__', '__spec__', 'abs', 'aiter', 'all', 'anext', 'any', 'ascii', 'bin', 'bool',
    'breakpoint', 'bytearray', 'bytes', 'callable', 'chr', 'classmethod', 'compile', 'complex',
    'copyright', 'credits', 'delattr', 'dict', 'dir', 'divmod', 'enumerate', 'eval', 'exec', 'exit',
    'filter', 'float', 'format', 'frozendict', 'frozenset', 'getattr', 'globals', 'hasattr', 'hash',
    'help', 'hex', 'id', 'input', 'int', 'isinstance', 'issubclass', 'iter', 'len', 'license',
    'list', 'locals', 'map', 'max', 'memoryview', 'min', 'next', 'object', 'oct', 'open', 'ord',
    'pow', 'print', 'property', 'quit', 'range', 'repr', 'reversed', 'round', 'sentinel', 'set',
    'setattr', 'slice', 'sorted', 'staticmethod', 'str', 'sum', 'super', 'tuple', 'type', 'vars',
    'zip',
})

_STDLIB_DECL_RE = re.compile(
    r'^(?:def|fn|struct|trait|class|alias|comptime|var)\s+([A-Za-z_]\w*)'
    r'|^(?:from\s+\S+\s+)?import\s+(\([^)]*\)|[^\n]*)'
    r'|^([A-Za-z_]\w*)\s*[:=]',
    re.M)


@functools.lru_cache(maxsize=None)
def _stdlib_declared_names(stdlib_root: str) -> frozenset:
    """Every name the stdlib declares at column 0 (the prelude's candidates)."""
    names: set = set()
    std = os.path.join(stdlib_root, 'std')
    if not os.path.isdir(std):
        return frozenset()
    for root, _dirs, files in os.walk(std):
        for fname in files:
            if not fname.endswith('.mojo'):
                continue
            try:
                with open(os.path.join(root, fname), encoding='utf-8',
                          errors='replace') as fh:
                    text = fh.read()
            except OSError:
                continue
            for m in _STDLIB_DECL_RE.finditer(text):
                # Bound side, same rule as `_Scan._strs`: a capture read back
                # out of a match object is a boxed word in the compiled
                # binary until `_as_str` unwraps it, and a known-name set
                # holding box-bit words misses (or crashes
                # `mojo_set_contains_str`) at membership time. The findall
                # result is indexed through its `_as_list` view, never
                # iterated/`update`d: iteration boxes its elements.
                if m.group(1):
                    names.add(_as_str(m.group(1)))
                elif m.group(2) is not None:
                    _found = _as_list(_IDENT_RE.findall(_as_str(m.group(2))))
                    for _i in range(len(_found)):
                        names.add(_as_str(_found[_i]))
                elif m.group(3):
                    names.add(_as_str(m.group(3)))
    return frozenset(names)


def _compiler_runtime_names() -> frozenset:
    """Every function the compiler provides to a program at run time.

    Three tables. `RT_SIGS` (mojo/middle/rt_sigs.py) is generated from the
    runtime headers and names every C function the runtime exports; a program
    may call any of them by name. `GimpleGen._KNOWN_SIGS` is hand-written and
    covers fewer of those, but also holds the compile-time builtins such as
    `conforms_to`, which the compiler lowers specially and no header declares.
    `gimple_codegen._RUNTIME_FUNCS` is the table a call resolves against: it
    holds functions whose definition is emitted by the compiler itself rather
    than exported by a header, e.g. the GPU sidecar's `_mojo_gpu_*`
    introspection entry points (mojo/backend_gimple/device_glue.py), so
    omitting it rejected a program calling them with "use of unknown
    declaration". Read lazily because gimple_codegen imports this module at
    load time.
    """
    # Name imports, not `import gimple_codegen` + attribute reads: a function-local
    # module import is a null module in the compiled compiler, so `issubclass` & co.
    # (supplied by _KNOWN_SIGS) read as undeclared there.
    from gimple_codegen import GimpleGen, _RUNTIME_FUNCS
    from mojo.middle.rt_sigs import RT_SIGS
    # A tuple of sets, NOT their union: `|` on sets lowers to `mojo_or_word`
    # in the compiled compiler (see the note at `_COMPILE_TIME_INTRINSICS`),
    # so the caller tests membership in each set separately.
    return (frozenset(GimpleGen._KNOWN_SIGS), frozenset(RT_SIGS),
            frozenset(_RUNTIME_FUNCS))


def _known_name_sets() -> tuple:
    """Every known-name set, as a tuple to test membership against in turn.

    No union (see `_compiler_runtime_names`): `_PY_BUILTIN_NAMES`, the
    runtime-name components, the compiler-runtime sets and the stdlib
    prelude candidates stay separate frozensets, each a bare literal or a
    table conversion the compiled compiler builds correctly."""
    import module_loader
    return ((_PY_BUILTIN_NAMES, _RUNTIME_NAME_LITERALS, _KEYWORDS,
             _INTRINSIC_LITERALS, _COMPTIME_TYPE_FUNCS, _BUILTIN_NAMES)
            + _compiler_runtime_names()
            + (_stdlib_declared_names(module_loader.STDLIB_PATH),))


# Per-type field-name cache, mirroring `mojo/middle/exprtypes._walk_ast_into`:
# `dataclasses.fields(node)` elements are `Field` objects in CPython but plain
# name strings (a `MojoList *` from `_mojo_dispatch_fields`) in the compiled
# compiler, and a loop variable over them is a tagged-box word there -- so
# `f.name` in the compiled binary is `mojo_box_int(f)` garbage (measured in
# the generated C: the field-membership tests received the box itself as an
# int needle, and `getattr` on a garbage name crashed the binary on import
# statements). Extracting the names ONCE per type into plain strings -- the
# form exprtypes' walk uses on both paths -- makes every later iteration
# yield a real `char *` field name.
_FIELD_NAMES_CACHE: dict = {}


def _field_names(node) -> tuple:
    """The dataclass field names of `node`'s type, as plain strings."""
    _nc = type(node)
    if _nc in _FIELD_NAMES_CACHE:
        return _FIELD_NAMES_CACHE[_nc]
    _names = []
    for _f in dataclasses.fields(node):
        _names.append(_as_str(_f.name) if hasattr(_f, 'type') else _as_str(_f))
    _fnames = tuple(_names)
    _FIELD_NAMES_CACHE[_nc] = _fnames
    return _fnames


class _Scan:
    """One walk of the module AST: the names it binds, and every read."""

    def __init__(self):
        self.bound: set = set()
        self.reads: list = []   # IdentExpr nodes in read position
        self.wildcard = False
        self._unchecked = 0     # >0 while inside an _UNCHECKED_READ_FIELDS subtree
        self._alias_values = set()   # ids of the value nodes of `alias NAME = V`

    def _strs(self, s: str):
        # A string field may hold a dotted module path (`import a.b`), or a
        # target list (`a, b`): every identifier it spells is bound.
        # Indexed `_as_list` loop, never `bound.update(findall(...))`:
        # iteration/`update` over the findall list boxes its elements in the
        # compiled binary, so `bound` held box-bit words that a plain
        # `char *` needle could never match (and `mojo_set_contains_str`
        # dereferenced them). Subscripting the `_as_list` view returns the
        # boxed element with its kind intact; `_as_str` unwraps it to a
        # plain string before it enters the set (see `_value`).
        _found = _as_list(_IDENT_RE.findall(_as_str(s)))
        for _i in range(len(_found)):
            self.bound.add(_as_str(_found[_i]))

    def _bind_alias_target(self, node):
        """The names an `alias` declaration's target declares.

        `alias NAME = ...` is a plain IdentExpr; `alias NAME[T, U] = ...` is a
        SubscriptExpr whose index holds the bracket parameters. A subscript
        target is normally a mutation of a value read (`xs[0] = 1` reads
        `xs`), which is why the generic binding walk does not bind it — but in
        an alias declaration both the subscripted name and its parameters are
        declarations."""
        if isinstance(node, N.SubscriptExpr):
            self._value(node.obj, True, False)
            self._value(node.index, True, False)
            return
        self._value(node, True, False)

    def _value(self, v, binding: bool, strs: bool):
        if isinstance(v, str):
            if strs:
                self._strs(v)
        elif isinstance(v, (list, tuple)):
            # Indexed subscript on the `_as_list` view, not iteration: an
            # untyped list's elements lower to `mojo_list_get_str` under
            # iteration (the compiler guesses string elements), which reads
            # a tuple/node element as a `char *` and silently drops it --
            # parameter tuples never bound their names that way in the
            # compiled binary. A subscript of a `MojoList *` view returns
            # the boxed element with its kind intact, so the recursive
            # dispatch above sees the str/tuple/node it actually is.
            _lst = _as_list(v)
            for _i in range(len(_lst)):
                self._value(_lst[_i], binding, strs)
        elif isinstance(v, dict):
            for k, x in v.items():
                if strs and isinstance(k, str):
                    self._strs(k)
                self._value(x, False, strs)
        elif dataclasses.is_dataclass(v):
            self._node(v, binding)

    def _node(self, node, binding: bool = False):
        if isinstance(node, N.IdentExpr):
            if id(node) in self._alias_values:
                return
            if binding:
                # `_as_str`: the bound-side twin of the read-side unwrap in
                # `unknown_reads`. A boxed `node.name` entered `bound` as a
                # box-bit word, so the parameter/assignment name it spells
                # never matched its plain-string read (the false positives
                # above), and the contaminated set crashed
                # `mojo_set_contains_str`.
                self.bound.add(_as_str(node.name))
            elif not self._unchecked and node.line > 0:
                # line 0 is a synthesized node, not a source read.
                self.reads.append(node)
            return
        if id(node) in self._alias_values:
            # The VALUE of `alias NAME = V` is the alias's definition, not a
            # read: the whole subtree is skipped, not just its head.
            return
        if binding and isinstance(node, (N.TupleExpr, N.ListExpr,
                                         N.TupleLiteral, N.ListLiteral)):
            self._value(node.elements, True, False)
            return
        if (binding and isinstance(node, N.UnaryOp)
                and _as_str(node.op) == '*'):
            # A starred target (`head, *rest = xs`, `*init, last = xs`): the
            # parser spells it `UnaryOp('*', IdentExpr)`, and the generic walk
            # below does not carry `binding` into `operand`, so `rest` was a
            # READ of an undeclared name (the reference rejected
            # containers/23_tuple_unpack_swap.py with it too).
            self._value(node.operand, True, False)
            return
        if binding and isinstance(node, N.DictExpr):
            # A mapping pattern `case {"k": v}:` (Lib/pdb.py's protocol
            # dispatch): every name inside the pairs is a capture binding
            # (a bare value, a class-pattern argument, a nested mapping),
            # exactly as a class pattern's arguments are. Without this arm
            # the binding flag dies at the `pairs` field and every capture
            # read in the arm body reports as an unknown declaration.
            self._value(node.pairs, True, False)
            return
        if binding and isinstance(node, N.CallExpr):
            # `var (p, q) = ...` parses as a call target: its arguments are
            # the declared names, the callee is the `var` keyword.
            self._value(node.args, True, False)
            return
        if isinstance(node, N.FromImportStmt) and node.wildcard:
            self.wildcard = True
        strs = not isinstance(node, _NON_NAME_NODES)
        # An `alias NAME = value` declaration's value is a compile-time
        # expression, not a read: its names may be bracket parameters, type
        # spellings, or a name the folder cannot resolve yet, and this pass is
        # deliberately conservative about what no valid program could bind.
        # Reporting it made an alias whose value is not foldable a hard error,
        # which in turn made a `where` clause consuming it undecided-but-
        # refused instead of undecided-and-accepted. The target of the
        # same statement is still a binding via _BINDING_FIELDS.
        alias_value = isinstance(node, N.AssignStmt) and getattr(
            node, 'is_alias', False)
        for fname in _field_names(node):
            # `fname` is a plain string from the per-type cache, never a
            # `Field` read: in the compiled binary the loop variable over
            # `dataclasses.fields(...)` is a tagged-box word, and testing
            # `f.name in <frozenset>` there lowered to an int dispatch on
            # the box bits, so binding fields (`target`, `alias`, ...)
            # were never recognised and every assignment/parameter target
            # read as undeclared (see `_field_names`).
            child = getattr(node, fname)
            if fname in _NON_BINDING_STR_FIELDS:
                # An attribute name is neither a read nor a declaration.
                if isinstance(child, str):
                    continue
            if alias_value and fname == 'target':
                # `alias Foo = ...` declares Foo, and `alias Foo[T] = ...`
                # declares the bracket parameters the parser leaves in the
                # subscript's index. Neither is a read.
                self._bind_alias_target(child)
                continue
            unchecked = (fname in _UNCHECKED_READ_FIELDS
                         or (alias_value and fname == 'value'))
            self._unchecked += unchecked
            try:
                self._value(child, fname in _BINDING_FIELDS, strs)
            finally:
                self._unchecked -= unchecked


def _alias_value_ids(stmts) -> set:
    """The ids of the VALUE nodes of `alias NAME = <value>` pairs.

    `alias` is not a keyword in this parser: it parses as an ExprStmt holding an
    IdentExpr named `alias`, immediately followed by the AssignStmt that binds
    NAME. That pairing is already how the backend finds aliases
    (mojo/backend_gimple/module_gen.py, the `ExprStmt('alias')` + `AssignStmt`
    scan), so this mirrors it rather than inventing a second convention.

    The value is the alias's DEFINITION, not a read, so it must not be reported
    as an unknown declaration. Otherwise `alias LIMIT = some_unknown_name` is a
    hard error and a `where x < LIMIT` clause can never be undecided.
    """
    # Indexed `_as_list` pairs, direct field reads, `_as_str` on the name
    # compare: `zip` iteration over the statement list boxes its elements
    # in the compiled binary, and `getattr(a.value, 'name', None)` is a
    # dynamic lookup whose boxed result compared unequal to the literal
    # 'alias' -- so the pairing silently never matched there and an alias
    # value's reads were reported (the generic `_value`/`_node` indexed
    # view above is the proven shape; `ExprStmt.value`/`AssignStmt.target`
    # are dataclass fields on every node of these types).
    _items = _as_list(list(stmts or []))
    out = set()
    for _i in range(len(_items) - 1):
        a = _items[_i]
        b = _items[_i + 1]
        if (isinstance(a, N.ExprStmt)
                and isinstance(a.value, N.IdentExpr)
                and _as_str(a.value.name) == 'alias'
                and isinstance(b, N.AssignStmt)
                and isinstance(b.target, N.IdentExpr)):
            out.add(id(b.value))
    return out


def unknown_reads(stmts: list) -> list:
    """The IdentExpr reads in `stmts` that no name in scope can supply, in
    source order. An empty list for a module with a wildcard import."""
    scan = _Scan()
    scan._alias_values = _alias_value_ids(stmts)
    scan._value(list(stmts or []), False, True)
    if scan.wildcard:
        return []
    # No `scan.bound | _known_names()` union: `|` on sets lowers to
    # `mojo_or_word` in the compiled compiler, so `known` was a garbage
    # double-boxed word and every membership test against it missed
    # (measured in the generated C; 'print'/'len' read as undeclared in the
    # compiled binary, non-deterministically). Test each component set
    # separately instead.
    known_sets = _known_name_sets()
    # Indexed loop + `_as_str(n.name)` before the membership tests, for the
    # same compiled-mode reason as `fname` above: `scan.reads` elements
    # lower to int64 words under iteration, so `n.name` was a dynamic
    # getattr on a word whose result was cast to `char *` unchecked.
    # `_as_list` gives the reads list its `MojoList *` view so a subscript
    # returns the element as its node box (the `_value` pattern), and
    # `_as_str` unwraps the name to a plain `char *` needle. Membership is
    # only sound against a `bound` whose every element entered through the
    # same unwrap (see `_strs`/`_node` above).
    unknown = []
    _reads = _as_list(scan.reads)
    for _ri in range(len(_reads)):
        n = _reads[_ri]
        _nm = _as_str(n.name)
        if _nm in scan.bound:
            continue
        _found = False
        for _ks in known_sets:
            if _nm in _ks:
                _found = True
                break
        if not _found:
            unknown.append(n)
    return sorted(unknown, key=lambda n: (n.line, n.col))


def format_diagnostic(filename: str, src: str, node) -> str:
    """One error in the modular layout: location, message, the source line,
    and a caret run under the name."""
    # `_as_str`: on the error path only, but `len(name)` on a boxed word is
    # the same unchecked cast as everywhere else in this pass.
    name = _as_str(node.name)
    lines = src.split('\n')
    text = lines[node.line - 1] if 0 < node.line <= len(lines) else ''
    label = filename or '<source>'
    return (f"{label}:{node.line}:{node.col}: error: "
            f"use of unknown declaration '{name}'\n"
            f"{text}\n"
            f"{' ' * max(node.col - 1, 0)}^{'~' * (len(name) - 1)}")


def check_module(stmts: list, src: str, filename: str = "") -> None:
    """Raise SyntaxError listing every unknown-declaration read in `stmts`.

    This is Modular's MOJO diagnostic. A Python source (`.py`) resolves names
    lazily: a read of an unbound name is a runtime NameError, and a function
    that never runs it (dead code after a `raise`, a branch never taken) is a
    valid program. Real: CPython's Tools/c-analyzer/c_common/tables.py reads
    the undefined `_resolve_column` after an unconditional `raise`, and the
    check turned that file's build into a compile error. Python sources are
    therefore not checked.
    """
    if filename.endswith('.py'):
        return
    reads = unknown_reads(stmts)
    if not reads:
        return
    raise SyntaxError("\n".join(format_diagnostic(filename, src, n)
                                for n in reads))
