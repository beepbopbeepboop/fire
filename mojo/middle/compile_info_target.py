"""`compile_info[kernel, ..., target=T]` refusals, shared by both engines.

A kernel whose body carries a top-level `comptime assert` that is FALSE for
the NVIDIA target it is compiled for (`comptime assert not is_nvidia_gpu(),
"<kern> is not supported on NVIDIA GPU"`) is refused when the module asks for
that target: `constraint failed: <message>`. Modular's diagnostic for this is
emitted once per kernel, in mangled-name order (the
`compile_offload_bundle_order.mojo` FileCheck shape), so this module returns
the refusals sorted by kernel name, not by where the compile request sits.

One pure AST pass answers the question for both engines:

* the interpreter's declaration-level pass
  (`myinterpreter.static_module_diagnostics`), which runs before anything
  executes, the way the modular compiler reports declaration errors;
* the compiled path's pre-pass (`mojo/backend_gimple/device_select.py`),
  which runs before import resolution and emission.

Deliberately conservative, like `device_select.validate_enqueue_arguments`:
an assert condition this pass cannot fold to a definite truth value under the
target is NOT refused. The folding covers the target predicates
(`is_nvidia_gpu()`, `is_amd_gpu()`, `is_apple_gpu()`, `is_gpu()`), `not`,
`and`, `or` and bool literals; the descriptor table below says which target a
`target=` expression names.
"""

from __future__ import annotations

import fire_compiler as N

#: The `std.gpu.host.info` descriptors that carry a compile target, as
#: `name -> (vendor, arch)`. `A100` is Modular's NVIDIA descriptor. Mirrored by
#: `runtime/host_shims/std_gpu_host_info.mojo` for the compiled path's shim.
GPU_DESCRIPTOR_TARGETS = {
    'A100': ('nvidia', 'sm_80'),
}

#: The modules a descriptor can be imported from, under every spelling the
#: parser may leave (`max.gpu.host.info` is canonicalised to `std.gpu.host.info`
#: by module_aliases.py; the bare `max.gpu.host` spelling is listed as well).
_DESCRIPTOR_MODULES = frozenset({
    'std.gpu.host.info', 'max.gpu.host.info',
    'std.gpu.host', 'max.gpu.host',
})

#: The target predicates, as `name -> (vendor -> truth)`. Only a call with no
#: arguments to one of these names is folded.
_PREDICATES = {
    'is_nvidia_gpu': lambda vendor: vendor == 'nvidia',
    'is_amd_gpu': lambda vendor: vendor == 'amd',
    'is_apple_gpu': lambda vendor: vendor == 'apple',
    'is_gpu': lambda vendor: vendor in ('nvidia', 'amd', 'apple'),
}


def _callee_leaf(func):
    """The bare name a callee ends in: `f` for `f`, `f` for `pkg.f`."""
    if isinstance(func, N.IdentExpr):
        return func.name
    if isinstance(func, N.MemberExpr):
        return func.member
    return None


def _walk(root):
    """Every AST node under `root` (lists, tuples and dicts included), as a
    list.

    Deliberately NOT a generator, for the reason `mojo/middle/coro.py`'s
    identically-named `_walk` gives in its own docstring: a `yield` function
    compiles to a real stack-switching coroutine in this codegen, and a
    `mojo_raise()` longjmp from elsewhere in this compiler's pipeline while
    the walk is mid-iteration crosses that coroutine's fiber stack --
    undefined behavior (and, measured here, the bare-name generator entry
    also captured `cross_module`'s `_coro._walk(s, True)` calls, whose
    `_walk` is coro's plain list-returning function). The sole caller fully
    consumes the result, so building the list up front loses nothing."""
    out = []
    stack = [root]
    while stack:
        x = stack.pop()
        if isinstance(x, (list, tuple)):
            stack.extend(x)
            continue
        if isinstance(x, dict):
            stack.extend(x.values())
            continue
        d = getattr(x, '__dict__', None)
        if d is None or isinstance(x, type):
            continue
        out.append(x)
        for v in d.values():
            if isinstance(v, (list, tuple, dict)) or hasattr(v, '__dict__'):
                stack.append(v)
    return out


def _descriptor_imports(stmts):
    """`local name -> descriptor name` for the descriptors the module imports
    from a GPU host module (`from std.gpu.host.info import A100 as X`)."""
    out = {}
    for st in stmts:
        if not isinstance(st, N.FromImportStmt) or st.module not in _DESCRIPTOR_MODULES:
            continue
        for name, alias in st.names:
            if name in GPU_DESCRIPTOR_TARGETS:
                out[alias or name] = name
    return out


def _target_of(expr, imported):
    """`(vendor, arch)` for a `target=` expression spelled `<Descriptor>.target`
    with `<Descriptor>` imported from a GPU host module, else None."""
    if isinstance(expr, N.MemberExpr) and expr.member == 'target' \
            and isinstance(expr.obj, N.IdentExpr):
        desc = imported.get(expr.obj.name)
        if desc is not None:
            return GPU_DESCRIPTOR_TARGETS[desc]
    return None


def _truth(expr, vendor):
    """The truth value of `expr` when compiled for `vendor`, or None when this
    pass cannot fold it."""
    if isinstance(expr, N.BoolLiteral):
        return bool(expr.value)
    if isinstance(expr, N.UnaryOp) and expr.op == 'not':
        inner = _truth(expr.operand, vendor)
        return None if inner is None else not inner
    if isinstance(expr, N.BinaryOp) and expr.op in ('and', 'or'):
        left = _truth(expr.left, vendor)
        right = _truth(expr.right, vendor)
        if left is None or right is None:
            return None
        return (left and right) if expr.op == 'and' else (left or right)
    if isinstance(expr, N.CallExpr) and not expr.args and not expr.kwargs:
        pred = _PREDICATES.get(_callee_leaf(expr.func))
        if pred is not None:
            return pred(vendor)
    return None


def _bracket_pairs(node):
    """`(name|None, value)` for each element of a `compile_info[...]` bracket.
    A keyword-style bracket (`attrs`) carries them directly; a bracket that
    leads with a positional and mixes keywords after it keeps its values in
    `index` and their names in `kw_names` (see fire_compiler.py's
    SubscriptExpr); a purely positional bracket has no names."""
    if node.attrs:
        return list(node.attrs)
    idx = node.index
    elems = list(idx.elements) if isinstance(idx, N.TupleExpr) else [idx]
    names = node.kw_names or [None] * len(elems)
    return list(zip(names, elems))


def _kernel_name(pairs):
    """The kernel a `compile_info[...]` bracket names: its first positional
    element, as an identifier, or None."""
    if not pairs:
        return None
    kernel = next((v for nm, v in pairs if nm is None), pairs[0][1])
    return kernel.name if isinstance(kernel, N.IdentExpr) else None


def _assert_message(stmt):
    msg = stmt.msg
    return msg.value if isinstance(msg, N.StringLiteral) else None


def _nvidia_compile_info_wanted(stmts):
    """`(wanted, kernels)`: the module-level kernel names a
    `compile_info[kern, ..., target=<NVIDIA descriptor>]` anywhere in the
    module names, and the module's own `{name: FunctionDef}` table those
    names resolve against. One computation for both consumers -- the
    refusals below and :func:`nvidia_compile_info_kernels` -- so the two
    can never disagree about which kernels an NVIDIA compile request
    names."""
    imported = _descriptor_imports(stmts)
    kernels = {st.name: st for st in stmts if isinstance(st, N.FunctionDef)}
    if not imported:
        return set(), kernels
    wanted = set()
    for node in _walk(stmts):
        if not isinstance(node, N.SubscriptExpr):
            continue
        if _callee_leaf(node.obj) != 'compile_info':
            continue
        pairs = _bracket_pairs(node)
        # A vendor STRING, '' when the call names no NVIDIA descriptor: the compiled compiler
        # cannot hold "a pair or None" in one local (a container joined with a null word).
        vendor = ''
        for nm, val in pairs:
            if nm == 'target':
                _tgt = _target_of(val, imported)
                vendor = _tgt[0] if _tgt is not None else ''
        if vendor != 'nvidia':
            continue
        name = _kernel_name(pairs)
        if name is not None and name in kernels:
            wanted.add(name)
    return wanted, kernels


def nvidia_compile_info_kernels(stmts):
    """The names of the module-level kernels a
    `compile_info[kern, ..., target=<NVIDIA descriptor>]` names -- the same
    set :func:`nvidia_compile_info_refusals` evaluates asserts for, good
    kernels included. The NVIDIA cross-compile path (`fire.py build --emit
    asm --target-accelerator nvidia:...`) routes exactly these to PTX
    emission: naming a kernel in a `compile_info` NVIDIA request IS the
    request to compile it for that target (the
    `compile_offload_bundle_order.mojo` shape), whether or not `@gpu` or a
    registrar also names it. Target-specific by construction -- it reads
    the descriptor's vendor -- so it lives here rather than in the
    target-agnostic `device_select.classify_functions`."""
    wanted, _kernels = _nvidia_compile_info_wanted(stmts)
    return wanted


def nvidia_compile_info_refusals(stmts):
    """The refusals for every kernel the module compiles for an NVIDIA target,
    as a list of `(kernel_name, line, col, text)` sorted by kernel name and then
    by position. `text` is `constraint failed: <message>` (or `constraint
    failed` when the assert carries no literal message).

    A kernel is one a `compile_info[kern, ..., target=<NVIDIA descriptor>]`
    anywhere in the module names, and is resolved to a module-level `def`. Only
    the kernel body's top-level `comptime assert` statements are evaluated."""
    wanted, kernels = _nvidia_compile_info_wanted(stmts)
    out = []
    for name in sorted(wanted):
        for st in kernels[name].body:
            if not (isinstance(st, N.AssertStmt) and st.is_comptime):
                continue
            if _truth(st.value, 'nvidia') is not False:
                continue
            msg = _assert_message(st)
            text = 'constraint failed' if msg is None else f'constraint failed: {msg}'
            out.append((name, st.line, st.col, text))
    out.sort(key=lambda r: (r[0], r[1], r[2]))
    return out
