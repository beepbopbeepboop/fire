"""Device-region selection: which functions become MSL instead of C.

A pass over the module's ``FunctionDef``s that partitions them into HOST
(emit as C, today's path) and DEVICE (emit as MSL). It runs *before*
emission, because "emit this function to a different target" is not a
decision an emitter can make about a function it has already started.

Three selection rules, in strict priority order -- explicit always beats
inferred, because an inferred wrong answer is a silently wrong kernel:

1. **Explicit marker.** ``'gpu' in fdef.decorators``. ``decorators`` is
   already a list of strings on ``FunctionDef`` and ``module_gen.py:3631``
   already reads it for ``'export'``, so this costs nothing and is the
   thing to write when you mean it.

2. **Stdlib reachability.** A function named as the callee of
   ``DeviceContext.compile_function[...]`` / ``enqueue_function`` is a
   kernel. This is the rule that makes the *hand-written* stdlib GPU code
   work without editing it: ``stdlib/test/asyncrt/
   test_device_pointer_kernel.mojo`` defines ``vec_add`` as an ordinary
   ``def`` with no marker at all, and the test hands it to
   ``ctx.compile_function[vec_add]()``. The function carries no signal, so
   the *call* is the only honest place to find the signal.

3. **Inferred loop nests.** Deliberately NOT implemented here. Recognising
   a parallel loop nest in ordinary Python is the increment-3 transform
   and the only rule that can be wrong in a way that matters; it should be
   built on a path already proven correct when explicitly asked for. The
   hook for it is :func:`classify_functions` returning DEVICE, so adding it
   is one more rule here and no change anywhere else.

Why a separate module rather than a flag in ``gen_module_impl``: the
selection has to be queryable by the plan's Seam 3 (to know whether a
module has any device region at all, and so whether to emit the MSL
sidecar and link the runtime), and by tests, without constructing a
GimpleGen. Same reason ``mlir.py`` is pure.
"""

from __future__ import annotations

from fire_compiler import (
    BoolLiteral, CallExpr, FloatLiteral, FunctionDef, IdentExpr, IntLiteral,
    MemberExpr, StringLiteral, SubscriptExpr, StructDef, TupleExpr,
    _as_str,
)

import mojo.middle.device_encoding as _device_encoding
from mojo.middle.compile_info_target import nvidia_compile_info_refusals
from mojo.middle.compile_info_target import (
    nvidia_compile_info_kernels as _nvidia_compile_info_kernels,
)

#: HOST — emit as C. The default for everything.
HOST = 'host'

#: DEVICE — emit as MSL, and make the host call it through a dispatch.
DEVICE = 'device'

#: Method names whose ``[...]`` index names a device kernel. Matched on the
#: member name only -- the receiver type is not always statically known
#: (``ctx`` is usually a local of inferred type), and the alternative is
#: refusing to recognise the stdlib's own idiom because of it.
KERNEL_REGISTRARS = frozenset({'compile_function', 'enqueue_function'})

#: Decorators that mark a function as a device kernel explicitly.
KERNEL_DECORATORS = frozenset({'gpu', 'kernel'})

#: Decorators that mark a function as an exported (ABI-called) function.
#: An `@export` function is neither a kernel nor host-only by construction:
#: cross-compiling a module for a device target (`fire.py build --emit asm
#: --target-accelerator nvidia:...`) emits it as a device `.func`, while the
#: host build path keeps emitting it as C.
EXPORT_DECORATORS = frozenset({'export'})


def _callee_name_from_registrar(node) -> str | None:
    """The function a ``<recv>.compile_function[<fn>]`` / ``enqueue_function[<fn>]``
    call names, or None if this is not that shape.

    The shape is a ``CallExpr`` whose callee is a ``SubscriptExpr`` over a
    ``MemberExpr`` -- the ``[...]`` carries the kernel as an explicit type
    parameter, which is why the name is syntactically recoverable here at
    all. Deliberately tolerant about the index's own form (bare name, or a
    name wrapped in a cast) because a kernel reference is written as a
    *value* and the parser's shape for that varies.
    """
    if not isinstance(node, CallExpr):
        return None
    func = node.func
    if not isinstance(func, SubscriptExpr):
        return None
    obj = func.obj
    if not isinstance(obj, MemberExpr):
        return None
    if _as_str(obj.member) not in KERNEL_REGISTRARS:
        return None
    idx = getattr(func, 'index', None)
    # A TupleExpr index would be a generic argument list, not a kernel.
    if idx is not None and isinstance(idx, IdentExpr):
        return _as_str(idx.name)
    return None


def _walk_calls(nodes, out: list) -> None:
    """Collect every CallExpr in a statement list, at any nesting depth.

    A registration is a single expression wherever it sits -- the top level
    of a function, inside a ``with``, under an ``if`` -- so a depth-limited
    walk would miss real ones. Iterative with an explicit stack, because
    comprehension bodies nest several levels deep in real stdlib code.
    """
    stack = list(reversed(list(nodes or [])))
    while stack:
        node = stack.pop()
        if node is None:
            continue
        if isinstance(node, CallExpr):
            out.append(node)
        for child in _child_nodes(node):
            if isinstance(child, list):
                stack.extend(reversed(child))
            else:
                stack.append(child)


def _child_nodes(node) -> list:
    """The statement/expression children of an AST node, as a flat list of
    nodes and lists-of-nodes. Generic over the node's fields so it does not
    need to know every node class -- the alternative is a per-class visitor
    that silently goes stale when ``fire_compiler`` grows a node.
    """
    out = []
    fields = getattr(node, '__dataclass_fields__', None)
    if not fields:
        return out
    for fname in fields:
        val = getattr(node, fname, None)
        if isinstance(val, list):
            out.append(val)
        elif hasattr(val, '__dataclass_fields__'):
            out.append(val)
    return out


def _registered_kernels(stmts: list) -> set[str]:
    """Names of functions passed to a kernel registrar anywhere in `stmts`.

    Scans the whole module, not just function bodies, because a
    registration can live at top level (the common case) or inside any
    function -- and a kernel is just as much a kernel when registered from
    inside a test helper.
    """
    calls: list = []
    _walk_calls(stmts, calls)
    found = set()
    for call in calls:
        nm = _callee_name_from_registrar(call)
        if nm:
            found.add(nm)
    return found


def classify_functions(stmts: list) -> dict[str, str]:
    """Map every function name in `stmts` to HOST or DEVICE.

    Includes struct methods under their qualified ``Struct_method`` key, so
    the caller can look up exactly the key the emitter will use. A method
    is DEVICE only if it carries the explicit marker: the registrar rule
    names free functions, and a method reached through one is the method's
    own business, not something to infer.
    """
    registered = _registered_kernels(stmts)

    def _classify_one(fdef) -> str:
        if _decorator_names(fdef) & KERNEL_DECORATORS:
            return DEVICE
        if _as_str(fdef.name) in registered:
            return DEVICE
        return HOST

    out: dict[str, str] = {}
    for s in stmts or []:
        if isinstance(s, FunctionDef):
            out[_as_str(s.name)] = _classify_one(s)
        elif isinstance(s, StructDef):
            for m in (getattr(s, 'methods', None) or []):
                if isinstance(m, FunctionDef):
                    out[f'{_as_str(s.name)}_{_as_str(m.name)}'] = _classify_one(m)
    return out


def _explicit_marker(fdef) -> bool:
    """True when a human marked this function `@gpu`/`@kernel`."""
    return bool(_decorator_names(fdef) & KERNEL_DECORATORS)


def _decorator_names(fdef) -> set:
    """The NAMES a function's decorators carry, as a set of strings.

    A decorator is NOT always a bare name. `@gpu` and `@kernel` are, but
    `@functools.lru_cache(maxsize=1)` is a CALL, and its
    `FunctionDef.decorators` entry is a CallExpr node -- which is
    unhashable, so the obvious `{_as_str(d) for d in decorators}` dies
    with `TypeError: cannot use 'CallExpr' as a set element`.

    That is not hypothetical: `version.py` carried
        `@functools.lru_cache(maxsize=1)` on `version()`, and it was inside
        the self-host closure, so the whole closure failed to compile with
        that TypeError and the link then failed on an undefined
        `_version_version`. Any module with a parameterized decorator hit it.

        **`version.py` no longer carries that decorator** (`formal37-2`,
        2026-10-05 — it was the file's whole `functools` dependency, and it was
        the only call-shaped decorator in `fire.py`'s import closure), so this
        branch is now covered by
        `test_metal_codegen.py::TestDeviceSelect::test_a_parameterized_decorator_is_its_callees_name`
        rather than by a real file's incidental shape. Keep that test in step
        with this arm: it is the only thing exercising the `CallExpr` line
        below.

    So: take a string entry as itself, an `IdentExpr`/`MemberExpr` as its
    attribute name, and a call as its callee's name (`lru_cache` from
    `functools.lru_cache(...)`). A parameterized `@gpu(...)` is then
    still recognised, which the bare-string form silently was not.
    """
    names: set = set()
    for d in (getattr(fdef, 'decorators', None) or []):
        if isinstance(d, str):
            names.add(d)
            continue
        if isinstance(d, (IdentExpr, MemberExpr)):
            _n = getattr(d, 'name', None) or getattr(d, 'member', None)
            if _n:
                names.add(_as_str(_n))
            continue
        if isinstance(d, CallExpr):
            _f = getattr(d, 'func', None)
            if isinstance(_f, IdentExpr) and getattr(_f, 'name', None):
                names.add(_as_str(_f.name))
            elif isinstance(_f, MemberExpr) and getattr(_f, 'member', None):
                names.add(_as_str(_f.member))
    return names


def explicitly_marked_functions(stmts: list) -> set:
    """The names a HUMAN marked `@gpu`/`@kernel`, free functions and methods.

    Distinct from `classify_functions`, which also selects by INFERENCE -- a
    function reached through `compile_function[...]` / `enqueue_function[...]`
    is a kernel even though nothing marks it. The caller needs the
    difference because the two deserve different behaviour when the MSL
    emitter cannot lower them (see `module_gen`'s DEVICE branch).
    """
    out: set = set()
    for s in stmts or []:
        if isinstance(s, FunctionDef):
            if _explicit_marker(s):
                out.add(_as_str(s.name))
        elif isinstance(s, StructDef):
            for m in (getattr(s, 'methods', None) or []):
                if isinstance(m, FunctionDef) and _explicit_marker(m):
                    out.add(f'{_as_str(s.name)}_{_as_str(m.name)}')
    return out


def exported_functions(stmts: list) -> set:
    """The names a HUMAN marked `@export`, free functions and methods --
    the same shape as :func:`explicitly_marked_functions`, for the
    cross-compile paths that emit exported functions as device `.func`s
    (`fire.py`'s `--emit asm`, and an NVIDIA build's sidecar in
    `module_gen`, where the `.func` is ADDITIONAL to the host C definition
    the build still emits). A function that is also a kernel is in
    both sets; the caller decides which emission it gets (a kernel's
    `.entry` wins, because the host launches it by that entry)."""
    out: set = set()
    for s in stmts or []:
        if isinstance(s, FunctionDef):
            if _decorator_names(s) & EXPORT_DECORATORS:
                out.add(_as_str(s.name))
        elif isinstance(s, StructDef):
            for m in (getattr(s, 'methods', None) or []):
                if isinstance(m, FunctionDef) and _decorator_names(m) & EXPORT_DECORATORS:
                    out.add(f'{_as_str(s.name)}_{_as_str(m.name)}')
    return out


def nvidia_compile_info_kernels(stmts: list) -> set:
    """The kernels a `compile_info[..., target=<NVIDIA descriptor>]` names
    (the shared computation in `mojo.middle.compile_info_target`).

    Deliberately NOT folded into `classify_functions`: classification is
    target-agnostic (HOST/DEVICE), while a `compile_info` target names a
    VENDOR -- routing its kernels to DEVICE would emit them for whatever
    `--gpu-target` a build happens to select, Metal included, which is a
    silently wrong-target compilation. The consumers that know the target
    is NVIDIA route these names to PTX themselves: `fire.py`'s `--emit asm`
    cross-compile (round 11), and `module_gen`'s build path, which augments
    its classification with exactly this set when (and only when)
    `_gpu_target == 'nvidia'` (round 12)."""
    return _nvidia_compile_info_kernels(stmts)


def device_functions(stmts: list) -> list[str]:
    """Just the DEVICE names, in declaration order. The convenience form
    most callers want; :func:`classify_functions` is for when the host
    names matter too."""
    return [n for n, kind in classify_functions(stmts).items() if kind == DEVICE]


# ---------------------------------------------------------------------------
# Enqueue-argument validation (GPU offload validation part 3c, compiled half)
#
# `ctx.enqueue_function[kernel](args...)` ships every argument to the device
# as a closure capture, so two elaboration-time constraints hold (the same
# pair the interpreter enforces in `myinterpreter._mojo_check_enqueue_arguments`
# before its simulated launch):
#
#   1. a capture's DEVICE ENCODING must be the encoding of the kernel's
#      declared parameter type, and
#   2. a `DevicePassable` capture whose device encoding differs in size
#      from its host layout would cross to the device truncated or padded.
#
# This pass is the compiled path's enforcement, run by `module_gen` right
# after classification -- that is, BEFORE import resolution, so a bad
# capture is diagnosed as itself rather than masked by whatever module
# problem the program also has. Sizes and compatibility come from the one
# shared model (`mojo/middle/device_encoding.py`, the part-3b table); this
# pass only supplies the AST side of it: each module's own struct table
# and the type spelling of each argument expression.
#
# Deliberately CONSERVATIVE, mirroring the interpreter: only
# `enqueue_function[...]` calls (NOT `compile_function[...]` -- that
# registrar returns a compiled kernel and its call args are not captures;
# the interpreter checks enqueue only, and `compile_function[k](4, 1, 1)`
# against pointer parameters is an established shape), only kernels and
# structs this module itself declares, and only argument expressions whose
# type spelling is statically known (a scalar/SIMD/struct constructor or
# a literal). Anything else -- a variable, a kernel from another module,
# an unannotated parameter -- is skipped rather than guessed at, which is
# what keeps the stdlib's own launches (`enqueue_function[_kernel](
# Int64(...))`, a DeviceBuffer variable passed to an `UnsafePointer`
# parameter) compiling.


def _walk_all_nodes(nodes, out: list) -> None:
    """Collect every AST node in `nodes`, at any nesting depth (the
    statement-wide walk `_walk_calls` does for calls, for declarations)."""
    stack = list(reversed(list(nodes or [])))
    while stack:
        node = stack.pop()
        if node is None:
            continue
        out.append(node)
        for child in _child_nodes(node):
            if isinstance(child, list):
                stack.extend(reversed(child))
            else:
                stack.append(child)


def _type_node_text(node):
    """Annotation TEXT for a type-spelling AST node (`SIMD[DType.float32,
    4]`, `Pair`, `DType.float32`), or None for a shape this pass does not
    model. Only the spellings a `comptime DeviceType` alias takes in
    practice need answers; anything fancier skips the check."""
    if node is None:
        return None
    if isinstance(node, IdentExpr):
        return _as_str(node.name)
    if isinstance(node, MemberExpr):
        obj = _type_node_text(node.obj)
        if obj is None:
            return None
        return obj + '.' + _as_str(node.member)
    if isinstance(node, SubscriptExpr):
        obj = _type_node_text(node.obj)
        if obj is None:
            return None
        index = _type_node_text(getattr(node, 'index', None))
        if index is None:
            return None
        return obj + '[' + index + ']'
    if isinstance(node, TupleExpr):
        parts = []
        for element in (getattr(node, 'elements', None) or []):
            text = _type_node_text(element)
            if text is None:
                return None
            parts.append(text)
        return ', '.join(parts)
    if isinstance(node, IntLiteral):
        return str(node.value)
    if isinstance(node, StringLiteral):
        return str(node.value)
    return None


def _struct_bases_text(sdef) -> list:
    names = []
    for base in (getattr(sdef, 'bases', None) or []):
        if isinstance(base, str):
            names.append(base)
        elif isinstance(base, (IdentExpr, MemberExpr)):
            names.append(_as_str(getattr(base, 'name', None)
                                 or getattr(base, 'member', None)))
    return names


def _is_device_passable_struct(name: str, raw_bases, seen) -> bool:
    """Whether struct `name` is, or transitively through this module's own
    structs inherits, `DevicePassable` (name-based, like the interpreter:
    the spelling is the stable identity across modules).

    `name: str` is what makes `name in seen` compare text when compiled: an
    untyped word is compared by address, and `class X(mod.X)` (its own base
    by name) then recursed until the machine ran out of memory."""
    if name == 'DevicePassable':
        return True
    if name in seen:
        return False
    seen = seen + (name,)
    for base in raw_bases.get(name) or []:
        if _is_device_passable_struct(base, raw_bases, seen):
            return True
    return False


def _collect_validation_tables(stmts):
    """(structs, kernels) for the validation pass: `structs` is the leaf
    model's table ({name: {'fields': [(field, ann), ...], 'device_type':
    ann-text-or-None, 'passable': bool}}) built from every StructDef in
    the module, and `kernels` maps each top-level function name to its
    FunctionDef. A name declared twice is ambiguous in both tables and is
    dropped (None / absent) so the pass skips rather than guesses."""
    all_nodes: list = []
    _walk_all_nodes(stmts, all_nodes)
    structs: dict = {}
    ambiguous_structs: set = set()
    raw_bases: dict = {}
    for node in all_nodes:
        if not isinstance(node, StructDef):
            continue
        name = _as_str(node.name)
        if not name:
            continue
        if name in ambiguous_structs:
            continue
        if name in structs:
            ambiguous_structs.add(name)
            del structs[name]
            raw_bases.pop(name, None)
            continue
        fields = []
        for field in (getattr(node, 'fields', None) or []):
            fields.append((_as_str(getattr(field, 'name', '')),
                           getattr(field, 'type_ann', None)))
        aliases = getattr(node, 'comptime_aliases', None) or {}
        device_text = None
        if 'DeviceType' in aliases:
            device_text = _type_node_text(aliases['DeviceType'])
        structs[name] = {
            'fields': fields,
            'device_type': device_text,
            'passable': False,
        }
        raw_bases[name] = _struct_bases_text(node)
    for name in list(structs.keys()):
        structs[name]['passable'] = _is_device_passable_struct(
            name, raw_bases, ())
    kernels: dict = {}
    for stmt in stmts or []:
        if not isinstance(stmt, FunctionDef):
            continue
        name = _as_str(stmt.name)
        if not name:
            continue
        if name in kernels:
            kernels[name] = None
        else:
            kernels[name] = stmt
    return structs, kernels


def _enqueue_kernel_name(call):
    """The kernel an `enqueue_function[...]` call names, or None if this
    is not that shape. Only enqueue: see the section note on why
    `compile_function[...]` is not validated here."""
    func = getattr(call, 'func', None)
    if not isinstance(func, SubscriptExpr):
        return None
    obj = func.obj
    if not isinstance(obj, MemberExpr):
        return None
    if _as_str(obj.member) != 'enqueue_function':
        return None
    index = getattr(func, 'index', None)
    if isinstance(index, IdentExpr):
        return _as_str(index.name)
    if isinstance(index, TupleExpr):
        elements = getattr(index, 'elements', None) or []
        if elements and isinstance(elements[0], IdentExpr):
            return _as_str(elements[0].name)
    return None


def _SIMD_descriptor_from_ctor(func, structs):
    """('simd', kind, elem_size, width) + display name for a
    `SIMD[DType.x, n](...)` constructor's callee, else (None, None)."""
    if not isinstance(func, SubscriptExpr):
        return None, None
    obj = func.obj
    if not (isinstance(obj, IdentExpr) and _as_str(obj.name) == 'SIMD'):
        return None, None
    index = getattr(func, 'index', None)
    if not isinstance(index, TupleExpr):
        return None, None
    elements = getattr(index, 'elements', None) or []
    if len(elements) != 2:
        return None, None
    elem_text = _type_node_text(elements[0])
    desc = None
    elem_name = None
    if elem_text is not None:
        desc = _device_encoding.annotation_descriptor(elem_text, structs)
        member = elem_text.rsplit('.', 1)[-1] if '.' in elem_text else elem_text
        elem_name = _device_encoding.DTYPE_MEMBER_SCALAR_NAMES.get(member)
    width_node = elements[1]
    if desc is None or desc[0] != 'scalar' \
            or not isinstance(width_node, IntLiteral):
        return None, None
    width = width_node.value
    return (('simd', desc[1], desc[2], width),
            'SIMD[' + (elem_name or elem_text) + ', ' + str(width) + ']')


def _expr_type_spelling(expr, structs):
    """(descriptor, display_name, struct_name) for an argument expression
    whose type this pass can state statically, else (None, None, None).

    A constructor call spells its type (`Float32(1.5)`, `Wide()`); a
    literal spells its scalar kind with NO width (mirroring the
    interpreter, whose plain-Python scalar values carry no width, so a
    literal is never refused for a width nobody stated). A bare variable
    spells nothing here and is skipped."""
    if isinstance(expr, IntLiteral):
        return ('scalar', 'int', None), 'Int', None
    if isinstance(expr, FloatLiteral):
        return ('scalar', 'float', None), 'Float64', None
    if isinstance(expr, BoolLiteral):
        return ('scalar', 'bool', 1), 'Bool', None
    if not isinstance(expr, CallExpr):
        return None, None, None
    func = getattr(expr, 'func', None)
    desc, display = _SIMD_descriptor_from_ctor(func, structs)
    if desc is not None:
        return desc, display, None
    callee = None
    if isinstance(func, IdentExpr):
        callee = _as_str(func.name)
    elif isinstance(func, SubscriptExpr) and isinstance(func.obj, IdentExpr):
        callee = _as_str(func.obj.name)
    if not callee:
        return None, None, None
    kind = _device_encoding.scalar_kind_by_name(callee)
    if kind is not None and callee in _device_encoding.SCALAR_SIZES_BY_NAME:
        return (('scalar', kind,
                 _device_encoding.SCALAR_SIZES_BY_NAME[callee]),
                callee, None)
    if callee in structs:
        return (_device_encoding.struct_encoding_descriptor(callee, structs),
                callee, callee)
    return None, None, None


def _expr_fallback_name(expr):
    """Best-effort type-ish name for the `host_args=` hint when the
    argument's type cannot be stated (the hint only has to identify the
    argument list; the interpreter prints the runtime type, this pass
    prints the spelling it has)."""
    if isinstance(expr, IntLiteral):
        return 'Int'
    if isinstance(expr, FloatLiteral):
        return 'Float64'
    if isinstance(expr, BoolLiteral):
        return 'Bool'
    if isinstance(expr, CallExpr):
        func = getattr(expr, 'func', None)
        if isinstance(func, IdentExpr):
            return _as_str(func.name)
        if isinstance(func, MemberExpr):
            return _as_str(func.member)
        if isinstance(func, SubscriptExpr):
            sub = func.obj
            if isinstance(sub, IdentExpr):
                return _as_str(sub.name)
    if isinstance(expr, IdentExpr):
        return _as_str(expr.name)
    if isinstance(expr, MemberExpr):
        return _as_str(expr.member)
    return '?'


def _host_args_hint(call, spellings, structs) -> str:
    """The `host_args=(...)` list the layout diagnostic carries. Launch
    chrome (`grid_dim`/`block_dim`) is not a capture and never appears,
    matching the interpreter (whose launch params consume those names)."""
    parts = []
    args = getattr(call, 'args', None) or []
    for i in range(len(args)):
        _desc, display, _struct = spellings[i]
        parts.append(display if display else _expr_fallback_name(args[i]))
    for pair in (getattr(call, 'kwargs', None) or []):
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        kw_name, kw_expr = pair
        kw_name = _as_str(kw_name)
        if kw_name in ('grid_dim', 'block_dim'):
            continue
        kw_desc, kw_display, _s = _expr_type_spelling(kw_expr, structs)
        parts.append(kw_name + '=' + (kw_display
                                      or _expr_fallback_name(kw_expr)))
    if len(parts) == 1:
        return 'host_args=(' + parts[0] + ',)'
    return 'host_args=(' + ', '.join(parts) + ')'


def validate_enqueue_arguments(stmts) -> None:
    """Refuse provably-invalid `enqueue_function[kernel](...)` captures in
    this module's AST, with the interpreter's `constraint failed`
    diagnostics. Raises RuntimeError on the first violation; returns None
    when nothing provable is wrong (the conservative contract above).

    Called by `module_gen` immediately after device classification and
    before import resolution/emission, so both engines diagnose the same
    program the same way."""
    if not stmts:
        return
    structs, kernels = _collect_validation_tables(stmts)
    calls: list = []
    _walk_calls(stmts, calls)
    for call in calls:
        kernel_name = _enqueue_kernel_name(call)
        if not kernel_name:
            continue
        kernel = kernels.get(kernel_name)
        if kernel is None:
            continue
        declared = []  # (param_name, annotation_text-or-None)
        for param in (getattr(kernel, 'params', None) or []):
            if not isinstance(param, (list, tuple)) or len(param) != 2:
                continue
            param_name, param_ann = param
            param_name = _as_str(param_name)
            if param_name.startswith('*'):
                break
            declared.append((param_name, param_ann))
        if not declared:
            continue
        args = getattr(call, 'args', None) or []
        spellings = [_expr_type_spelling(arg, structs) for arg in args]
        kwargs = {}
        for pair in (getattr(call, 'kwargs', None) or []):
            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                kwargs[_as_str(pair[0])] = pair[1]
        checked = []
        index = 0
        while index < len(args) and index < len(declared):
            checked.append((index, declared[index][0], declared[index][1],
                            args[index], spellings[index]))
            index += 1
        for position in range(len(declared)):
            param_name = declared[position][0]
            if param_name in kwargs and param_name not in ('grid_dim', 'block_dim'):
                kw_expr = kwargs[param_name]
                checked.append((position, param_name, declared[position][1],
                                kw_expr,
                                _expr_type_spelling(kw_expr, structs)))
        for arg_index, _param_name, annotation, _expr, spelling in checked:
            desc, display, struct_name = spelling
            # Layout first (the interpreter's order): it is a property of
            # the capture itself, annotation or not.
            if struct_name is not None and structs[struct_name]['passable']:
                host = _device_encoding.struct_layout_size(
                    struct_name, structs, ())
                device = _device_encoding.encoding_size(desc)
                if host is not None and device is not None and device != host:
                    raise RuntimeError(
                        f"constraint failed: argument #{arg_index} of "
                        f"'{kernel_name}' ('{struct_name}') encodes to "
                        f"{device} bytes but the host layout is {host} "
                        f"bytes; {_host_args_hint(call, spellings, structs)}")
            if not annotation:
                continue
            expected = _device_encoding.annotation_descriptor(
                annotation, structs)
            if expected is None:
                continue
            if struct_name is not None \
                    and not structs[struct_name]['passable']:
                raise RuntimeError(
                    f"constraint failed: argument #{arg_index} of "
                    f"'{kernel_name}' ('{struct_name}') is not encodable "
                    f"as the declared function argument type "
                    f"'{annotation}': it does not conform to DevicePassable")
            if desc is None:
                continue
            if not _device_encoding.encoding_compatible(desc, expected):
                raise RuntimeError(
                    f"constraint failed: argument #{arg_index} of "
                    f"'{kernel_name}' of type '{display}' is not encodable "
                    f"as the declared function argument type '{annotation}'")


def validate_nvidia_compile_info(stmts) -> None:
    """Refuse the kernels a `compile_info[kern, ..., target=<NVIDIA>]` names
    whose comptime asserts are false for that target (GPU offload validation
    NVIDIA part 2, compiled half). Raises RuntimeError carrying every refusal,
    one `constraint failed: ...` line per kernel in mangled-name order, before
    import resolution, so the diagnostic is not masked by an unrelated module
    failure. The same pass the interpreter's static diagnostics run
    (mojo/middle/compile_info_target.py); a module with no such request is a
    no-op."""
    refusals = nvidia_compile_info_refusals(stmts)
    if refusals:
        raise RuntimeError('\n'.join(text for _name, _line, _col, text in refusals))
