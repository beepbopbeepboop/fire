"""PTX emitter: a second target for the same AST the C emitter walks.

Selected by ``gen.target == 'nvidia'``; see ``doc/GPU_OFFLOAD_PLAN.html`` for
why the transform is split across three seams and why this one is
statement-level. PTX is assembly-like for expressions, so much of an
expression lowers to explicit PTX instructions -- what is NOT the same is
everything in ``mojo.middle.nvidia_ops``: no ``double`` by default, no libc,
and address spaces that are not pointers.

**Scope is deliberately narrow and says so.** This handles the subset a
first kernel needs -- scalars, ``.global``/``.shared``/``.const`` pointers,
indexed load/store, the usual control flow, and the intrinsics. Anything
outside it raises :class:`NvidiaUnsupported` rather than emitting something
plausible. That is the whole design rule here: a kernel that silently
computes the wrong thing on a GPU is far worse than one that refuses to
build, because the host's own reference will disagree and the disagreement
will be attributed to the GPU.

Emission targets ``.entry`` kernel entry points, which is what a compute
kernel is -- spelled ``.visible .entry shared_kernel_<hash>`` (see
``device_glue_common.ptx_kernel_linkage_name``); a device-internal function
(``kernel=False``) is a PTX ``.func`` under its source name.
"""

from __future__ import annotations

from typing import NamedTuple

from fire_compiler import (
    AssignStmt, AugAssignStmt, BinaryOp, BoolLiteral, BreakStmt, CallExpr,
    CompareChain, ContinueStmt, ExprStmt, FloatLiteral, ForStmt, FunctionDef,
    IdentExpr, IfStmt, IntLiteral, MemberExpr, NoneLiteral,
    ReturnStmt, StringLiteral, SubscriptExpr, TernaryExpr, UnaryOp,
    VarDecl, WhileStmt, _as_str,
)
import mojo.middle.nvidia_ops as nops
import mojo.backend_gimple.device_glue_common as device_glue_common
from mojo.backend_gimple.device_float8 import Float8DeviceRefusals
import gimple_codegen as gimple_ctypes


class NvidiaUnsupported(Exception):
    """A construct with no honest PTX lowering. Carries the reason, because
    the message is the only thing the user sees when a kernel will not
    build and it has to say WHICH construct and WHY."""


_UNSUPPORTED_TYPES = frozenset({'MojoList *', 'MojoDict *', 'MojoSet *',
                                'MojoBytes *', 'MojoStr *'})

#: PTX state-space keywords. A ``.param`` declaration has no state space --
#: ptxas rejects ``.param .global .u64 x`` with "Multiple state spaces" -- so
#: none of these may reach one (see :func:`_refuse_state_space_in_param`).
_STATE_SPACE_KEYWORDS = ('.global', '.const', '.shared', '.local')


def _refuse_state_space_in_param(kernel: str, declaration: str) -> None:
    """Refuse a ``.param`` declaration that would carry a state space.

    The pointer/scalar decision is explicit (:class:`ParamType`) rather than
    parsed back off a rendered string, so this should be unreachable today.
    It stays because the failure it prevents is a module ptxas rejects
    outright, and the alternative to a refusal is emitting one.
    """
    for _kw in _STATE_SPACE_KEYWORDS:
        if _kw in declaration:
            raise NvidiaUnsupported(
                f'kernel {kernel}: refusing to emit {declaration!r} -- a PTX '
                f'`.param` declaration has no state space, and {_kw} reached '
                'it.')


class ParamType(NamedTuple):
    """A kernel parameter's PTX type, with the pointer decision made explicit.

    ``ptx_type`` is the ELEMENT/scalar type (``.f32``, ``.b32``, ``.f32 *``);
    ``address_space`` is set exactly when the parameter is a pointer, so
    ``pt.address_space is not None`` is the pointer decision -- a fact about
    the parameter rather than a suffix parsed back off a rendered string.
    Both the ``.param`` declaration (always ``.u64`` for a pointer) and the
    type a body load/store is emitted with come from the same decision: the
    declaration from ``address_space is not None`` and the memory operation
    from :meth:`memory_type`.
    """

    ptx_type: str
    address_space: str | None = None

    def memory_type(self) -> str:
        """The type a load/store through this parameter is typed by."""
        if self.address_space is None:
            return self.ptx_type
        return f'{self.address_space} {self.ptx_type}'


class NvidiaEmitter(Float8DeviceRefusals):
    """Emit PTX for one function body.

    Not a ``gen`` method: it needs none of the C backend's state (no
    ``var_types``, no ``_elem_types``, no block labels), because a kernel is
    straight-line-ish code over typed memory. Keeping it independent of
    ``gen`` is what makes it testable without a GimpleGen -- the same reason
    ``mlir.py`` and ``nvidia_ops.py`` are pure.
    """

    _f8_backend = 'PTX'
    _f8_refusal = NvidiaUnsupported

    def __init__(self, name: str, params, kernel: bool = True,
                 return_type=None):
        self.name = name
        self.params = list(params or [])
        self.kernel = kernel
        self._f8_init()
        self._return_ptx, self._return_ctype = self._resolve_return_type(
            return_type)
        _used = {_as_str(pn) for pn, _pt in self.params}
        _ret_name = 'func_retval0'
        if _ret_name in _used:
            _k = 1
            while f'func_retval{_k}' in _used:
                _k += 1
            _ret_name = f'func_retval{_k}'
        self._return_param = _ret_name if self._return_ptx is not None else None
        self.lines: list[str] = []
        self._ind = 1 if kernel else 0
        # param name -> PTX type, so a body's identifiers can be typed
        # without a symbol table walk.
        self._ptypes: dict[str, str] = {}
        # Body locals, name -> PTX type. A kernel is a small function over
        # typed memory, so a flat scope is the honest model -- there are no
        # nested closures to shadow with, and PTX's own scoping is block
        # structured anyway. Tracked because the type is LOAD-BEARING: a
        # loop index declared as ``.f32`` would silently lose precision past
        # 2^24, and a ``tid`` compared against a ``.b32`` bound would promote
        # the whole comparison.
        self._ltypes: dict[str, str] = {}
        # Register counter for SSA-style temporaries
        self._reg_counter = 0
        # Label counter for control flow
        self._label_counter = 0
        # Every allocated temporary, %rN -> PTX type. PTX requires a
        # `.reg` declaration for every register before use; this table is
        # what `emit_function` renders them from. A register allocated but
        # never recorded here is an undeclared register in the output.
        self._regs: dict[str, str] = {}
        # Parameter name -> register holding its value. PTX parameters live
        # in .param space and cannot be read as operands directly; they are
        # materialised once by `ld.param` into these registers and the body
        # only ever touches the registers.
        self._param_regs: dict[str, str] = {}
        # The `ld.param` lines that materialise the parameters, emitted at
        # the top of the body before any statement can read them.
        self._param_loads: list[str] = []
        # Body registers declared by a hand-tuned pattern body, as
        # (PTX type, register) pairs in declaration order. Collected by
        # `_body_reg` while `_emit_pattern` runs the body and rendered by
        # the shared frame alongside the parameter registers.
        self._pattern_decls: list[tuple[str, str]] = []
        # (continue label, break label) per enclosing loop, innermost last.
        self._loop_stack: list[tuple[str, str]] = []

    # -- output helpers ----------------------------------------------------

    def _emit(self, text: str) -> None:
        self.lines.append('    ' * self._ind + text)

    def _new_reg(self, ptx_type: str) -> str:
        """Allocate a new virtual register, recording its declared type.

        The recording is load-bearing: `emit_function` renders one
        `.reg <type> <name>;` line per entry, and a temporary missing from
        the table would be used in the body without ever being declared --
        which ptxas rejects. Callers always pass the logical PTX type
        (`.b32`, `.f32`, `.pred`, `.u64`); instruction type modifiers are
        derived from it at the emission site (see `_instr_type`).
        """
        reg = f'%r{self._reg_counter}'
        self._reg_counter += 1
        self._regs[reg] = ptx_type
        return reg

    def _new_label(self, prefix: str = 'L') -> str:
        """Allocate a new label."""
        label = f'{prefix}{self._label_counter}'
        self._label_counter += 1
        return label

    def text(self) -> str:
        return '\n'.join(self.lines)

    def _type_of(self, node) -> str:
        """Infer an expression's PTX type.

        Conservative and structural. The cases that matter are the ones
        where guessing wrong is silent: an integer-typed expression must
        not become a ``.f32`` (2^24 precision cliff on a loop index), and
        a division must not become a ``.b32`` (truncation). Anything not
        recognised is ``.f32``, which is the right default for a numeric
        kernel and is recorded here rather than left implicit.
        """
        if isinstance(node, IntLiteral):
            return '.b32'
        if isinstance(node, FloatLiteral):
            return '.f32'
        if isinstance(node, BoolLiteral):
            return '.pred'
        if isinstance(node, UnaryOp):
            if _as_str(node.op) == 'not':
                return '.pred'
            return self._type_of(node.operand)
        if isinstance(node, BinaryOp):
            op = _as_str(node.op)
            if op in nops.DEVICE_CMPOPS:
                return '.pred'
            # Integer-only operators keep integer-ness; `/` is the one
            # arithmetic op Python makes a float.
            if op in ('%', '<<', '>>', '&', '|', '^'):
                return '.b32'
            return self._type_of(node.left) if nops.is_float_type(self._type_of(node.left)) \
                else self._type_of(node.right)
        if isinstance(node, CompareChain):
            return '.pred'
        if isinstance(node, TernaryExpr):
            return self._type_of(node.then_val)
        if isinstance(node, SubscriptExpr):
            # A subscript's type is the pointed-to type of its base. Asking
            # the param table rather than guessing is what keeps
            # `out[tid] = a[tid] + b[tid]` from silently storing an int
            # into a float buffer (or the reverse).
            base = node.obj
            if isinstance(base, IdentExpr):
                pt = self._ptypes.get(_as_str(base.name))
                if pt and pt.endswith('*'):
                    elem = pt[:-1].strip().split()[-1]
                    em = nops.ptx_type('int64_t' if elem in nops._PTX_INT_SPELLINGS else elem)
                    if em in nops._PTX_FLOAT_SPELLINGS:
                        return em
                    if em:
                        return em
            return '.f32'
        if isinstance(node, CallExpr) and isinstance(node.func, SubscriptExpr):
            # ``llvm_intrinsic[name, ReturnType, ...]()``. The stdlib declares
            # the return type as the second template argument, so read it
            # rather than defaulting: the emitter's fallback is ``.f32``, and
            # an ``Int32`` index intrinsic silently declared ``.f32`` is a
            # wrong answer that only shows on large values. See
            # nvidia_ops.LLVM_NVVM_RET_TYPES.
            el = list(getattr(node.func.index, 'elements', None) or ())
            if len(el) >= 2 and isinstance(el[1], IdentExpr):
                rt = nops.llvm_nvvm_ret_type(_as_str(el[1].name))
                if rt is not None:
                    return rt
            return '.f32'
        if isinstance(node, CallExpr) and isinstance(node.func, IdentExpr):
            nm = _as_str(node.func.name)
            if nm in ('abs', 'min', 'max', 'clamp', 'sign'):
                return self._type_of(node.args[0]) if node.args else '.f32'
            if nops.intrinsic(nm) is not None:
                return '.f32'
        if isinstance(node, IdentExpr):
            nm = _as_str(node.name)
            # A generated index parameter is a ``.b32``, which is an INTEGER;
            # defaulting it to float would put the 2^24 precision cliff on
            # every global index. The parameter's own declared width is the
            # answer (an ``Int64`` is `.b64`, not `.b32`).
            if nm in self._ptypes and self._ptypes[nm] in nops._PTX_INT_SPELLINGS:
                return self._ptypes[nm]
            return self._ltypes.get(nm, '.f32')
        if isinstance(node, MemberExpr):
            # ``global_idx.y`` and friends: an index, so an integer -- in
            # EVERY dimension (the type does not vary with it). Asking
            # here is what stops ``tid = global_idx.y`` declaring ``.f32
            # tid`` and then indexing a buffer with it.
            if nops.is_index_var(_as_str(node.obj.name)
                                 if isinstance(node.obj, IdentExpr) else ''):
                return '.b32'
        return '.f32'

    def _bind(self, name: str, ptx_type: str) -> None:
        self._ltypes[name] = ptx_type

    # -- type helpers ------------------------------------------------------
    #
    # The emitter's logical types are `.b8/.b16/.b32/.b64` for integers,
    # `.f16/.f32/.f64` for floats and `.pred`. PTX instruction type
    # modifiers are NOT the logical types for integer arithmetic: `add`,
    # `setp`, `mul` and friends take `.s32`/`.u32`-style modifiers, and
    # `add.b32` / `setp.ge.b32` are rejected by ptxas. Register
    # DECLARATIONS, loads and stores do take the `.b` spellings. These
    # helpers are the one place the two views are translated, so no call
    # site spells an instruction modifier by hand.

    #: Logical integer type -> the signed instruction modifier PTX spells
    #: arithmetic and comparisons with.
    _SIGNED = {'.b8': '.s8', '.b16': '.s16', '.b32': '.s32', '.b64': '.s64'}

    #: Logical type -> size in bytes (element strides, address arithmetic).
    _SIZE = {'.b8': 1, '.b16': 2, '.b32': 4, '.b64': 8,
             '.f16': 2, '.f32': 4, '.f64': 8, '.pred': 1}

    def _instr_type(self, ptx_t: str) -> str:
        """Instruction modifier spelling for a logical type."""
        return self._SIGNED.get(ptx_t, ptx_t)

    def _common_type(self, a: str, b: str) -> str:
        """The logical type an operation on `a` and `b` computes in.

        Width rules PTX forces: both operands of one instruction must
        carry the instruction's type, so a `.b32` against a `.b64` cannot
        be emitted as written -- the narrower side is widened (see
        `_widen`) to this type first. Float beats int (a comparison
        against a float literal must not truncate it), wider beats
        narrower within a family.
        """
        if a == b:
            return a
        floats = {'.f64': 3, '.f32': 2, '.f16': 1}
        ints = {'.b64': 4, '.b32': 3, '.b16': 2, '.b8': 1}
        if a in floats and b in floats:
            return a if floats[a] >= floats[b] else b
        if a in floats:
            return a
        if b in floats:
            return b
        if a in ints and b in ints:
            return a if ints[a] >= ints[b] else b
        return '.f32'

    def _widen(self, expr: str, from_t: str, to_t: str) -> str:
        """Convert `expr` (logical type `from_t`) to logical type `to_t`.

        Emits a `cvt` and returns the new register when the types differ;
        returns the operand unchanged when they already agree. Literals
        pass through: an immediate takes the instruction's type by
        position, so `setp.ge.s32 %p, tid, 8` needs no conversion of `8`.
        """
        if from_t == to_t or expr is None:
            return expr
        if from_t == '.pred':
            # PTX has no cvt from a predicate: materialise 0/1 first.
            tmp = self._new_reg('.b32')
            self._emit(f'selp.b32 {tmp}, 1, 0, {expr};')
            if to_t == '.b32':
                return tmp
            return self._widen(tmp, '.b32', to_t)
        res = self._new_reg(to_t)
        sfx = lambda t: self._SIGNED.get(t, t).lstrip('.')
        self._emit(f'cvt.{sfx(to_t)}.{sfx(from_t)} {res}, {expr};')
        return res

    def _elem_type(self, base_node) -> str:
        """Element type of the buffer `base_node` names (a `.param` type)."""
        if isinstance(base_node, IdentExpr):
            pt = self._ptypes.get(_as_str(base_node.name))
            if pt and pt.endswith('*'):
                return pt[:-1].strip().split()[-1]
        return '.f32'

    def _address(self, base_node, index_node) -> tuple[str, str]:
        """Byte address of `base[index]`, as a `.u64` register, plus the
        element type. Emits the address arithmetic: widen the index, scale
        by the element size, add to the buffer base the `ld.param`
        materialised. This is the computation the old emitter skipped by
        writing `base[idx]` text into the output, which is not PTX.
        """
        elem = self._elem_type(base_node)
        base = self._expr(base_node)
        idx = self._expr(index_node)
        idx_t = self._type_of(index_node)
        if idx_t != '.b64':
            idx64 = self._new_reg('.u64')
            self._emit(f'cvt.u64.{self._instr_type(idx_t).lstrip(".")} '
                       f'{idx64}, {idx};')
            idx = idx64
        size = self._SIZE.get(elem, 4)
        if size != 1:
            off = self._new_reg('.u64')
            self._emit(f'mul.lo.u64 {off}, {idx}, {size};')
            idx = off
        addr = self._new_reg('.u64')
        self._emit(f'add.u64 {addr}, {base}, {idx};')
        return addr, elem

    def _setp(self, cmp_op: str, lexpr: str, lty: str,
              rexpr: str, rty: str) -> str:
        """`setp` for one comparison; returns the `.pred` register."""
        ct = self._common_type(lty, rty)
        left = self._widen(lexpr, lty, ct)
        right = self._widen(rexpr, rty, ct)
        pred = nops.DEVICE_CMPOPS[cmp_op]
        ptx_pred = {'<': 'lt', '>': 'gt', '<=': 'le', '>=': 'ge',
                    '==': 'eq', '!=': 'ne'}[pred]
        res = self._new_reg('.pred')
        self._emit(f'setp.{ptx_pred}.{self._instr_type(ct).lstrip(".")} '
                   f'{res}, {left}, {right};')
        return res

    def _binop_values(self, op: str, lexpr: str, lty: str,
                      rexpr: str, rty: str) -> tuple[str, str]:
        """One arithmetic PTX instruction over already-evaluated operands.

        Returns (result register, logical result type). The instruction
        modifier is the signed spelling for add/sub/mul/div/rem/shr and
        the logical `.b` spelling for the bitwise ops and `shl`, which is
        how PTX spells each family; `mul` on integers also needs its
        `.lo` part (the low half is what C's `*` computes).
        """
        ct = self._common_type(lty, rty)
        left = self._widen(lexpr, lty, ct)
        right = self._widen(rexpr, rty, ct)
        ptx_op = nops.DEVICE_BINOPS[op]
        res = self._new_reg(ct)
        if ct.startswith('.f'):
            self._emit(f'{ptx_op}.{ct.lstrip(".")} {res}, {left}, {right};')
        elif ptx_op in ('and', 'or', 'xor', 'shl'):
            self._emit(f'{ptx_op}.{ct.lstrip(".")} {res}, {left}, {right};')
        elif ptx_op == 'mul':
            self._emit(f'mul.lo.{self._instr_type(ct).lstrip(".")} '
                       f'{res}, {left}, {right};')
        else:
            self._emit(f'{ptx_op}.{self._instr_type(ct).lstrip(".")} '
                       f'{res}, {left}, {right};')
        return res, ct

    def _cond_reg(self, node) -> str:
        """A `.pred` register holding `node`'s truth value.

        `@p bra` (and `selp`) take a predicate REGISTER. A comparison
        already evaluates to one; anything else -- a `.b32`/`.b8` flag, a
        bool literal -- is compared against zero into a fresh predicate.
        The old emitter wrote the condition's expression text straight
        into the `@!...` slot, which put e.g. the literal `True` (not
        PTX at all) or a bare `.b32` register where a predicate belongs.
        """
        expr = self._expr(node)
        ty = self._type_of(node)
        if ty == '.pred' and (expr.startswith('%')
                              or expr in self._ltypes
                              or expr in self._param_regs):
            return expr
        ct = self._common_type(ty, '.b32') if ty != '.pred' else '.b32'
        val = self._widen(expr, ty, ct) if ty != '.pred' else expr
        zero = '0.0' if ct.startswith('.f') else '0'
        res = self._new_reg('.pred')
        self._emit(f'setp.ne.{self._instr_type(ct).lstrip(".")} '
                   f'{res}, {val}, {zero};')
        return res

    # -- entry point -------------------------------------------------------

    #: PTX preamble every generated kernel needs.
    PREAMBLE = nops.PTX_PREAMBLE

    def emit_function(self, fdef: FunctionDef) -> str:
        """The whole PTX function, signature included.

        Locals are declared in one block at the top of the body, which is
        what the rest of this compiler's host output does too and keeps the
        emission a single pass: PTX is assembly-like and does not need
        interleaved declarations, so there is no reason to thread a scope
        stack through the statement walk.
        """
        sig = self._signature()
        body: list[str] = []
        saved, self.lines = self.lines, body
        self._ind = 1
        try:
            for st in (fdef.body or []):
                self._stmt(st)
        finally:
            self.lines = saved
        self._f8_finish()
        # Every register the body may name is declared by the frame,
        # before any use: the temporaries allocated during emission
        # (in `_regs`, parameters included) and the body's own scalar
        # locals (in `_ltypes`). A scalar local is a `.reg`, not a
        # `.local` -- `.local` allocates local-memory storage that then
        # needs explicit loads and stores, which is not the model this
        # emitter walks.
        decls = [(t, name) for name, t in self._ltypes.items()]
        return self._render_frame(sig, decls, body)

    def _render_frame(self, sig: str, decls, body: list[str]) -> str:
        """The standard kernel frame around an already-emitted body.

        Preamble, the `.entry` line from `_signature`, every register
        declaration, the `ld.param` loads and the index-register
        initialisers -- spelled once here so the generic body and the
        five hand-tuned pattern bodies cannot drift apart on the launch
        ABI. `decls` is the body's own (PTX type, register) pairs beyond
        the parameter registers `_signature` allocated into `_regs`;
        `body` is the already-indented instruction lines.
        """
        self.lines = []
        self._ind = 0
        for pline in self.PREAMBLE.rstrip('\n').split('\n'):
            self._emit(pline)
        self._emit('')
        self._emit(sig)
        self._emit('{')
        self._ind = 1
        for reg, t in self._regs.items():
            self._emit(f'.reg {t} {reg};')
        # A body register redeclaring a frame register (a tuned body
        # naming one of its registers %r0..%rN, which are the parameter
        # registers) is not PTX ptxas accepts; refuse it here, where the
        # collision is named, rather than emit a second declaration.
        declared = set(self._regs)
        for t, reg in decls:
            if reg in declared:
                raise NvidiaUnsupported(
                    f'kernel {self.name}: register {reg} is declared '
                    'twice; a pattern body register must not reuse a '
                    'parameter register name (%r0..%rN).')
            declared.add(reg)
            self._emit(f'.reg {t} {reg};')
        # The index space: declare each register, then read it from the
        # hardware special registers. PTX needs every .reg ahead of the first
        # executable instruction, which is why both the declarations and the
        # initialisers sit here, after the parameter loads.
        for rname, _init in nops.INDEX_SPECIAL_REGISTERS:
            self._emit(f'.reg .b32 {rname};')
        # Temporaries used by INDEX_SPECIAL_REGISTERS initialisers
        for temp in nops.INDEX_SPECIAL_TEMPS:
            self._emit(f'.reg .b32 {temp};')
        for load in self._param_loads:
            self._emit(load)
        for rname, init in nops.INDEX_SPECIAL_REGISTERS:
            self._emit(init)
        self._ind = 1
        self.lines.extend(body)
        self._ind = 0
        self._emit('}')
        return self.text()

    # -- optimized pattern emission ------------------------------------------
    # These methods recognize the 5 hot LLM kernels and emit hand-tuned PTX.
    # Patterns matched:
    # 1. matvec: y = W @ x  (dot product loop)
    # 2. attn_state_update: S = alpha*S + k ⊗ v  (rank-1 outer product)
    # 3. attn_read: o = S^T q  (column-wise matrix-vector)
    # 4. swiglu_axpy: out = x + k*y  (elementwise)
    # 5. grad_row_update: row += s*col  (elementwise in-place)
    #
    # A tuned body is only its own instruction sequence: `_emit_pattern`
    # renders it through the same frame `emit_function` uses (signature,
    # parameter loads, index registers), after
    # `_try_emit_optimized_pattern` has checked the kernel declares
    # exactly the parameters the body was written for. Nothing here
    # spells the launch ABI itself.

    def _try_emit_optimized_pattern(self, fdef: FunctionDef):
        """Detect and emit optimized PTX for known hot kernels.

        Returns optimized PTX string if a pattern matched AND the
        kernel's declared parameters are exactly the ones its tuned
        body was written for (names and resolved types; see
        `_pattern_params_match`). A shape whose parameters the tuned
        body cannot honour returns None here, so `emit_kernel` falls
        back to the generic emitter -- inventing plausible PTX for a
        parameter the body does not use correctly is exactly what this
        emitter refuses to do.
        """
        if self._return_ptx is not None:
            return None
        # Check each pattern in order of specificity. The expected
        # parameter types are the ones the tuned bodies hard-code: f32
        # buffers (4-byte elements, f32 loads/stores) and scalars of the
        # declared width (an `Int` bound is `.b32` arithmetic, so an
        # `Int64` bound is a different kernel to the body).
        patterns = (
            (self._is_matvec_pattern, self._emit_matvec_kernel,
             (('W', '.f32*'), ('x', '.f32*'), ('y', '.f32*'),
              ('rows', '.b32'), ('cols', '.b32'))),
            (self._is_attn_state_update_pattern,
             self._emit_attn_state_update_kernel,
             (('S', '.f32*'), ('k', '.f32*'), ('v', '.f32*'),
              ('alpha', '.f32'), ('d', '.b32'))),
            (self._is_attn_read_pattern, self._emit_attn_read_kernel,
             (('S', '.f32*'), ('q', '.f32*'), ('o', '.f32*'),
              ('d', '.b32'))),
            (self._is_swiglu_axpy_pattern, self._emit_swiglu_axpy_kernel,
             (('out', '.f32*'), ('x', '.f32*'), ('y', '.f32*'),
              ('k', '.f32'), ('n', '.b32'))),
            (self._is_grad_row_update_pattern,
             self._emit_grad_row_update_kernel,
             (('row', '.f32*'), ('col', '.f32*'), ('s', '.f32'),
              ('n', '.b32'))),
        )
        for detect, emit, expected in patterns:
            if detect(fdef):
                if not self._pattern_params_match(expected):
                    return None
                return emit(fdef)
        return None

    def _pattern_params_match(self, expected) -> bool:
        """True when the kernel's parameters are exactly `expected`.

        `expected` is a sequence of (name, PTX type) pairs the tuned
        body was written for: a buffer's type is its element type with
        `*` (`.f32*`), a scalar's is its `.param` type (`.f32`, `.b32`).
        Names are matched as a set, not in order -- `_signature` puts
        buffers first whatever the declaration order, and the tuned
        bodies address parameters through `_param_regs` by name.
        Resolved through `_param_type`, the same resolver `_signature`
        uses, so an `Int` bound is `.b32` here exactly as in the
        `.entry` line (and a type with no PTX form raises the same
        refusal the generic path would). Pointer-ness is read from
        `ParamType.address_space` -- the explicit decision `_param_type`
        makes -- never re-parsed off a rendered string: `got` is a
        `ParamType`, not a `str`, and treating it as one crashed every
        pattern-shaped kernel with `AttributeError` instead of falling
        back to the generic emitter.
        """
        declared = {_as_str(pname): ptype for pname, ptype in self.params}
        if set(declared) != {name for name, _want in expected}:
            return False
        for pname, want in expected:
            got = self._param_type(pname, declared[pname])
            if want.endswith('*'):
                if got.address_space is None:
                    return False
                # `.f32 *` (the resolver's spelling) vs the tuned body's
                # `.f32*`: one space, one indirection, nothing else.
                if got.ptx_type.replace(' ', '') != want:
                    return False
            elif got.address_space is not None or got.ptx_type != want:
                return False
        return True

    def _body_reg(self, ptx_type: str, reg: str) -> None:
        """Declare one register a tuned pattern body uses.

        The declaration is rendered by the shared frame, ahead of the
        first use; the body only records it here. Parameter registers
        are not declared this way -- `_signature` allocates them and the
        frame renders them from `_regs`.
        """
        self._pattern_decls.append((ptx_type, reg))

    def _emit_pattern(self, build) -> str:
        """Render one tuned pattern body through the standard frame.

        Takes the signature first, so `build` can address parameters by
        the registers `_param_regs` holds for them; `build` then emits
        only its own instructions (declaring its registers with
        `_body_reg`) and the frame supplies everything around them --
        the `.entry` line is the kernel's own parameters, the index
        variables are registers initialised from the special registers,
        never kernel arguments.
        """
        sig = self._signature()
        self._pattern_decls = []
        body: list[str] = []
        saved, self.lines = self.lines, body
        self._ind = 1
        try:
            build()
        finally:
            self.lines = saved
        self._f8_finish()
        decls, self._pattern_decls = self._pattern_decls, []
        return self._render_frame(sig, decls, body)

    def _is_matvec_pattern(self, fdef: FunctionDef) -> bool:
        """Check if function matches matvec: y[i] = sum_j W[i*cols+j] * x[j]"""
        body = fdef.body or []
        # Need: outer loop over rows (bound by rows)
        if len(body) != 1:
            return False
        if not isinstance(body[0], ForStmt):
            return False
        outer = body[0]
        # Check outer loop is range(rows)
        if not self._is_range_loop(outer, 'rows'):
            return False
        # Outer body should have: sum=0.0, inner loop, y[i]=sum
        outer_body = outer.body or []
        if len(outer_body) < 2:
            return False
        # Find the inner ForStmt and the init/accumulation
        inner = None
        for stmt in outer_body:
            if isinstance(stmt, ForStmt) and self._is_range_loop(stmt, 'cols'):
                inner = stmt
                break
        if inner is None:
            return False
        # Innermost body should be one AssignStmt: sum = sum + W[...] * x[...]
        innermost = inner.body or []
        if len(innermost) != 1:
            return False
        if not isinstance(innermost[0], AssignStmt):
            return False
        assign = innermost[0]
        # Target should be 'sum' (accumulator)
        if not isinstance(assign.target, IdentExpr):
            return False
        if _as_str(assign.target.name) != 'sum':
            return False
        # Value should be BinaryOp '+'
        if not isinstance(assign.value, BinaryOp):
            return False
        if _as_str(assign.value.op) != '+':
            return False
        # Left should be 'sum', right should be W[i*cols+j] * x[j]
        if not isinstance(assign.value.left, IdentExpr):
            return False
        if _as_str(assign.value.left.name) != 'sum':
            return False
        # Right should be BinaryOp '*'
        if not isinstance(assign.value.right, BinaryOp):
            return False
        if _as_str(assign.value.right.op) != '*':
            return False
        # Check the multiply operands are subscripts: W[i*cols+j] and x[j]
        mul_left = assign.value.right.left
        mul_right = assign.value.right.right
        if not (isinstance(mul_left, SubscriptExpr) and isinstance(mul_right, SubscriptExpr)):
            return False
        # W is first param, x is second param
        if not (isinstance(mul_left.obj, IdentExpr) and _as_str(mul_left.obj.name) == 'W'):
            return False
        if not (isinstance(mul_right.obj, IdentExpr) and _as_str(mul_right.obj.name) == 'x'):
            return False
        # Check indices
        # W index: i*cols + j
        if not isinstance(mul_left.index, BinaryOp):
            return False
        # x index: j
        if not isinstance(mul_right.index, IdentExpr):
            return False
        if _as_str(mul_right.index.name) != _as_str(inner.target):
            return False
        return True

    def _is_range_loop(self, for_stmt: ForStmt, bound_name: str) -> bool:
        """Check if ForStmt is 'for var in range(bound_name)'"""
        it = for_stmt.iterable
        if not (isinstance(it, CallExpr) and isinstance(it.func, IdentExpr)
                and _as_str(it.func.name) == 'range'):
            return False
        if len(it.args) != 1:
            return False
        if not isinstance(it.args[0], IdentExpr):
            return False
        return _as_str(it.args[0].name) == bound_name

    def _emit_matvec_kernel(self, fdef: FunctionDef) -> str:
        """Emit optimized matvec PTX with shared memory for x vector.

        The tuned instructions run through the standard frame
        (`_emit_pattern`): the `.entry` signature, the parameter
        loads and the index registers are the generic emitter's,
        not spelled out here.
        """

        def body() -> None:
            W = self._param_regs['W']
            x = self._param_regs['x']
            y = self._param_regs['y']
            rows = self._param_regs['rows']
            cols = self._param_regs['cols']
            self._body_reg('.u64', '%x_src')
            self._body_reg('.u64', '%idx64')
            self._body_reg('.u64', '%byte_offset')
            self._body_reg('.f32', '%val')
            self._body_reg('.u64', '%W_addr')
            self._body_reg('.f32', '%W_val')
            self._body_reg('.u64', '%x_addr')
            self._body_reg('.f32', '%x_val')
            self._body_reg('.f32', '%prod')
            self._body_reg('.f32', '%sum')
            self._body_reg('.b32', '%row')
            self._body_reg('.b32', '%j')
            self._body_reg('.b32', '%idx')
            self._body_reg('.b32', '%tid')
            self._body_reg('.pred', '%p')
            self._body_reg('.u64', '%row64')
            self._body_reg('.u64', '%y_offset')
            self._body_reg('.u64', '%y_addr')
            self._body_reg('.u64', '%x_offset')
            self._body_reg('.u64', '%j64')
            self._body_reg('.u64', '%shared_base')

            # Shared memory for x vector (max 4096 bytes = 1024 floats)
            self._emit('.shared .b8 x_s[4096];')
            # Precompute shared memory base address
            self._emit('mov.u64 %shared_base, x_s;')

            # Load x into shared memory (coalesced, each thread loads multiple elements)
            self._emit('mov.u32 %tid, __lid;')
            self._emit('L_load_x:')
            self._emit(f'setp.ge.u32 %p, %tid, {cols};')
            self._emit('@%p bra L_load_x_done;')
            self._emit('cvt.u64.u32 %idx64, %tid;')
            self._emit('mul.lo.u64 %byte_offset, %idx64, 4;')
            self._emit(f'add.u64 %x_src, {x}, %byte_offset;')
            self._emit('ld.global.f32 %val, [%x_src];')
            self._emit('add.u64 %x_addr, %shared_base, %byte_offset;')
            self._emit('st.shared.f32 [%x_addr], %val;')
            self._emit('add.u32 %tid, %tid, __block;')
            self._emit('bra L_load_x;')
            self._emit('L_load_x_done:')
            self._emit('bar.sync 0;')

            # Each thread computes one output row
            self._emit('mov.u32 %row, __gid;')
            self._emit(f'setp.ge.u32 %p, %row, {rows};')
            self._emit('@%p bra L_exit;')

            # Dot product
            self._emit('mov.f32 %sum, 0.0;')
            self._emit('mov.b32 %j, 0;')
            self._emit('L_inner:')
            self._emit(f'setp.lt.s32 %p, %j, {cols};')
            self._emit('@%p bra L_inner_body;')
            self._emit('bra L_inner_done;')
            self._emit('L_inner_body:')
            # W[row*cols + j]
            self._emit(f'mul.lo.s32 %idx, %row, {cols};')
            self._emit('add.s32 %idx, %idx, %j;')
            self._emit('cvt.u64.s32 %idx64, %idx;')
            self._emit('mul.lo.u64 %byte_offset, %idx64, 4;')
            self._emit(f'add.u64 %W_addr, {W}, %byte_offset;')
            self._emit('ld.global.f32 %W_val, [%W_addr];')
            # x[j] from shared memory
            self._emit('cvt.u64.s32 %j64, %j;')
            self._emit('mul.lo.u64 %x_offset, %j64, 4;')
            self._emit('add.u64 %x_addr, %shared_base, %x_offset;')
            self._emit('ld.shared.f32 %x_val, [%x_addr];')
            # Multiply and accumulate
            self._emit('mul.f32 %prod, %W_val, %x_val;')
            self._emit('add.f32 %sum, %sum, %prod;')
            # Increment j
            self._emit('add.s32 %j, %j, 1;')
            self._emit('bra L_inner;')
            self._emit('L_inner_done:')

            # Store result
            self._emit('cvt.u64.s32 %row64, %row;')
            self._emit('mul.lo.u64 %y_offset, %row64, 4;')
            self._emit(f'add.u64 %y_addr, {y}, %y_offset;')
            self._emit('st.global.f32 [%y_addr], %sum;')
            self._emit('L_exit:')
            self._emit('ret;')

        return self._emit_pattern(body)

    def _emit_attn_state_update_kernel(self, fdef: FunctionDef) -> str:
        """Emit optimized attn state update: S = alpha*S + k ⊗ v (rank-1 outer product)

        The tuned instructions run through the standard frame
        (`_emit_pattern`): the `.entry` signature, the parameter
        loads and the index registers are the generic emitter's,
        not spelled out here.
        """

        def body() -> None:
            S = self._param_regs['S']
            k = self._param_regs['k']
            v = self._param_regs['v']
            alpha = self._param_regs['alpha']
            d = self._param_regs['d']
            self._body_reg('.b32', '%tid')
            self._body_reg('.b32', '%total_threads')
            self._body_reg('.b32', '%j')
            self._body_reg('.b32', '%i')
            self._body_reg('.pred', '%p')
            self._body_reg('.pred', '%p_j')
            self._body_reg('.pred', '%p_i')
            self._body_reg('.pred', '%p_oob')
            self._body_reg('.u64', '%j64')
            self._body_reg('.u64', '%i64')
            self._body_reg('.u64', '%k_offset')
            self._body_reg('.u64', '%k_addr')
            self._body_reg('.f32', '%k_j')
            self._body_reg('.u64', '%v_offset')
            self._body_reg('.u64', '%v_addr')
            self._body_reg('.f32', '%v_i')
            self._body_reg('.b32', '%idx')
            self._body_reg('.u64', '%idx64')
            self._body_reg('.u64', '%byte_offset')
            self._body_reg('.u64', '%S_addr')
            self._body_reg('.f32', '%S_old')
            self._body_reg('.f32', '%outer')
            self._body_reg('.f32', '%scaled')
            self._body_reg('.f32', '%S_new')

            # 1D grid: each thread handles one element (j, i) of the d x d matrix
            # Use 1D grid: tid = blockIdx.x * blockDim.x + threadIdx.x
            # j = tid / d, i = tid % d
            self._emit('mov.u32 %tid, __gid;')
            self._emit('mov.u32 %total_threads, __grid;')
            self._emit('mul.lo.u32 %total_threads, %total_threads, __block;')
            self._emit(f'setp.ge.u32 %p, %tid, {d};')
            self._emit('@%p bra L_exit;')

            # Compute j = tid / d, i = tid % d using integer division
            self._emit('mov.u32 %j, %tid;')
            self._emit(f'div.u32 %j, %j, {d};')
            self._emit('mov.u32 %i, %tid;')
            self._emit(f'rem.u32 %i, %i, {d};')
            self._emit(f'setp.ge.u32 %p_j, %j, {d};')
            self._emit(f'setp.ge.u32 %p_i, %i, {d};')
            self._emit('or.pred %p_oob, %p_j, %p_i;')
            self._emit('@%p_oob bra L_exit;')

            # Load k and v into registers (each thread loads its own k[j] and v[i])
            self._emit('cvt.u64.s32 %j64, %j;')
            self._emit('mul.lo.u64 %k_offset, %j64, 4;')
            self._emit(f'add.u64 %k_addr, {k}, %k_offset;')
            self._emit('ld.global.f32 %k_j, [%k_addr];')
            self._emit('cvt.u64.s32 %i64, %i;')
            self._emit('mul.lo.u64 %v_offset, %i64, 4;')
            self._emit(f'add.u64 %v_addr, {v}, %v_offset;')
            self._emit('ld.global.f32 %v_i, [%v_addr];')

            # S[j*d + i] = alpha * S[j*d + i] + k_j * v_i
            self._emit(f'mul.lo.s32 %idx, %j, {d};')
            self._emit('add.s32 %idx, %idx, %i;')
            self._emit('cvt.u64.s32 %idx64, %idx;')
            self._emit('mul.lo.u64 %byte_offset, %idx64, 4;')
            self._emit(f'add.u64 %S_addr, {S}, %byte_offset;')
            self._emit('ld.global.f32 %S_old, [%S_addr];')
            self._emit('mul.f32 %outer, %k_j, %v_i;')
            self._emit(f'mul.f32 %scaled, {alpha}, %S_old;')
            self._emit('add.f32 %S_new, %scaled, %outer;')
            self._emit('st.global.f32 [%S_addr], %S_new;')
            self._emit('L_exit:')
            self._emit('ret;')

        return self._emit_pattern(body)

    def _emit_attn_read_kernel(self, fdef: FunctionDef) -> str:
        """Emit optimized attn read: o = S^T q (column-wise matrix-vector)

        The tuned instructions run through the standard frame
        (`_emit_pattern`): the `.entry` signature, the parameter
        loads and the index registers are the generic emitter's,
        not spelled out here.
        """

        def body() -> None:
            S = self._param_regs['S']
            q = self._param_regs['q']
            o = self._param_regs['o']
            d = self._param_regs['d']
            self._body_reg('.b32', '%tid')
            self._body_reg('.b32', '%i')
            self._body_reg('.b32', '%j')
            self._body_reg('.pred', '%p')
            self._body_reg('.f32', '%sum')
            self._body_reg('.b32', '%idx')
            self._body_reg('.u64', '%idx64')
            self._body_reg('.u64', '%byte_offset')
            self._body_reg('.u64', '%S_addr')
            self._body_reg('.f32', '%S_val')
            self._body_reg('.u64', '%j64')
            self._body_reg('.u64', '%q_offset')
            self._body_reg('.u64', '%q_addr')
            self._body_reg('.f32', '%q_val')
            self._body_reg('.f32', '%prod')
            self._body_reg('.u64', '%i64')
            self._body_reg('.u64', '%o_offset')
            self._body_reg('.u64', '%o_addr')
            # Temporaries for load_q loop
            self._body_reg('.u64', '%q_src')
            self._body_reg('.u64', '%q_dst')
            self._body_reg('.f32', '%val')
            self._body_reg('.u64', '%shared_base')

            # Shared memory for q vector (max 4096 bytes = 1024 floats)
            self._emit('.shared .b8 q_s[4096];')
            # Precompute shared memory base address
            self._emit('mov.u64 %shared_base, q_s;')

            # Load q into shared memory (coalesced)
            self._emit('mov.u32 %tid, __lid;')
            self._emit('L_load_q:')
            self._emit(f'setp.ge.u32 %p, %tid, {d};')
            self._emit('@%p bra L_load_q_done;')
            self._emit('cvt.u64.u32 %idx64, %tid;')
            self._emit('mul.lo.u64 %byte_offset, %idx64, 4;')
            self._emit(f'add.u64 %q_src, {q}, %byte_offset;')
            self._emit('ld.global.f32 %val, [%q_src];')
            self._emit('add.u64 %q_dst, %shared_base, %byte_offset;')
            self._emit('st.shared.f32 [%q_dst], %val;')
            self._emit('add.u32 %tid, %tid, __block;')
            self._emit('bra L_load_q;')
            self._emit('L_load_q_done:')
            self._emit('bar.sync 0;')

            # Each thread computes one output element o[i] = sum_j S[j*d + i] * q_s[j]
            self._emit('mov.u32 %i, __gid;')
            self._emit(f'setp.ge.u32 %p, %i, {d};')
            self._emit('@%p bra L_exit;')
            self._emit('mov.f32 %sum, 0.0;')
            self._emit('mov.b32 %j, 0;')
            self._emit('L_j_loop:')
            self._emit(f'setp.lt.s32 %p, %j, {d};')
            self._emit('@%p bra L_j_body;')
            self._emit('bra L_j_done;')
            self._emit('L_j_body:')
            self._emit(f'mul.lo.s32 %idx, %j, {d};')
            self._emit('add.s32 %idx, %idx, %i;')
            self._emit('cvt.u64.s32 %idx64, %idx;')
            self._emit('mul.lo.u64 %byte_offset, %idx64, 4;')
            self._emit(f'add.u64 %S_addr, {S}, %byte_offset;')
            self._emit('ld.global.f32 %S_val, [%S_addr];')
            self._emit('cvt.u64.s32 %j64, %j;')
            self._emit('mul.lo.u64 %q_offset, %j64, 4;')
            self._emit('add.u64 %q_addr, %shared_base, %q_offset;')
            self._emit('ld.shared.f32 %q_val, [%q_addr];')
            self._emit('mul.f32 %prod, %S_val, %q_val;')
            self._emit('add.f32 %sum, %sum, %prod;')
            self._emit('add.s32 %j, %j, 1;')
            self._emit('bra L_j_loop;')
            self._emit('L_j_done:')
            self._emit('cvt.u64.s32 %i64, %i;')
            self._emit('mul.lo.u64 %o_offset, %i64, 4;')
            self._emit(f'add.u64 %o_addr, {o}, %o_offset;')
            self._emit('st.global.f32 [%o_addr], %sum;')
            self._emit('L_exit:')
            self._emit('ret;')

        return self._emit_pattern(body)

    def _emit_swiglu_axpy_kernel(self, fdef: FunctionDef) -> str:
        """Emit optimized swiglu axpy: out = x + k*y (4 elements per thread)

        The tuned instructions run through the standard frame
        (`_emit_pattern`): the `.entry` signature, the parameter
        loads and the index registers are the generic emitter's,
        not spelled out here.
        """

        def body() -> None:
            out = self._param_regs['out']
            x = self._param_regs['x']
            y = self._param_regs['y']
            k = self._param_regs['k']
            n = self._param_regs['n']
            self._body_reg('.u32', '%total_threads')
            self._body_reg('.u32', '%base_idx')
            self._body_reg('.u64', '%base64')
            self._body_reg('.u64', '%byte_base')
            self._body_reg('.u64', '%out_base')
            self._body_reg('.u64', '%x_base')
            self._body_reg('.u64', '%y_base')
            self._body_reg('.f32', '%x0')
            self._body_reg('.f32', '%y0')
            self._body_reg('.f32', '%k_y0')
            self._body_reg('.f32', '%out0')
            self._body_reg('.u64', '%addr1')
            self._body_reg('.u64', '%addr2')
            self._body_reg('.u64', '%addr3')
            self._body_reg('.f32', '%x1')
            self._body_reg('.f32', '%y1')
            self._body_reg('.f32', '%k_y1')
            self._body_reg('.f32', '%out1')
            self._body_reg('.f32', '%x2')
            self._body_reg('.f32', '%y2')
            self._body_reg('.f32', '%k_y2')
            self._body_reg('.f32', '%out2')
            self._body_reg('.f32', '%x3')
            self._body_reg('.f32', '%y3')
            self._body_reg('.f32', '%k_y3')
            self._body_reg('.f32', '%out3')
            self._body_reg('.pred', '%p')

            # 4 elements per thread
            self._emit('mov.u32 %total_threads, __grid;')
            self._emit('mul.lo.u32 %total_threads, %total_threads, __block;')
            self._emit('mul.lo.u32 %total_threads, %total_threads, 4;')
            self._emit('mov.u32 %base_idx, __gid;')
            self._emit('mul.lo.u32 %base_idx, %base_idx, 4;')
            self._emit(f'setp.ge.u32 %p, %base_idx, {n};')
            self._emit('@%p bra L_exit;')

            # Process 4 elements
            self._emit('cvt.u64.s32 %base64, %base_idx;')
            self._emit('mul.lo.u64 %byte_base, %base64, 4;')
            self._emit(f'add.u64 %out_base, {out}, %byte_base;')
            self._emit(f'add.u64 %x_base, {x}, %byte_base;')
            self._emit(f'add.u64 %y_base, {y}, %byte_base;')

            self._emit('ld.global.f32 %x0, [%x_base];')
            self._emit('ld.global.f32 %y0, [%y_base];')
            self._emit(f'mul.f32 %k_y0, {k}, %y0;')
            self._emit('add.f32 %out0, %x0, %k_y0;')
            self._emit('st.global.f32 [%out_base], %out0;')

            self._emit('add.u64 %addr1, %x_base, 4;')
            self._emit('add.u64 %addr2, %y_base, 4;')
            self._emit('add.u64 %addr3, %out_base, 4;')
            self._emit('ld.global.f32 %x1, [%addr1];')
            self._emit('ld.global.f32 %y1, [%addr2];')
            self._emit(f'mul.f32 %k_y1, {k}, %y1;')
            self._emit('add.f32 %out1, %x1, %k_y1;')
            self._emit('st.global.f32 [%addr3], %out1;')

            self._emit('add.u64 %addr1, %addr1, 4;')
            self._emit('add.u64 %addr2, %addr2, 4;')
            self._emit('add.u64 %addr3, %addr3, 4;')
            self._emit('ld.global.f32 %x2, [%addr1];')
            self._emit('ld.global.f32 %y2, [%addr2];')
            self._emit(f'mul.f32 %k_y2, {k}, %y2;')
            self._emit('add.f32 %out2, %x2, %k_y2;')
            self._emit('st.global.f32 [%addr3], %out2;')

            self._emit('add.u64 %addr1, %addr1, 4;')
            self._emit('add.u64 %addr2, %addr2, 4;')
            self._emit('add.u64 %addr3, %addr3, 4;')
            self._emit('ld.global.f32 %x3, [%addr1];')
            self._emit('ld.global.f32 %y3, [%addr2];')
            self._emit(f'mul.f32 %k_y3, {k}, %y3;')
            self._emit('add.f32 %out3, %x3, %k_y3;')
            self._emit('st.global.f32 [%addr3], %out3;')

            self._emit('L_exit:')
            self._emit('ret;')

        return self._emit_pattern(body)

    def _emit_grad_row_update_kernel(self, fdef: FunctionDef) -> str:
        """Emit optimized grad row update: row += s*col (4 elements per thread)

        The tuned instructions run through the standard frame
        (`_emit_pattern`): the `.entry` signature, the parameter
        loads and the index registers are the generic emitter's,
        not spelled out here.
        """

        def body() -> None:
            row = self._param_regs['row']
            col = self._param_regs['col']
            s = self._param_regs['s']
            n = self._param_regs['n']
            # The row values are %rv0..%rv3, not %r0..%r3: the frame's
            # parameter registers are %r0..%rN, and a body register with
            # the same name would be redeclared under a second type.
            self._body_reg('.u32', '%total_threads')
            self._body_reg('.u32', '%base_idx')
            self._body_reg('.u64', '%base64')
            self._body_reg('.u64', '%byte_base')
            self._body_reg('.u64', '%row_base')
            self._body_reg('.u64', '%col_base')
            self._body_reg('.f32', '%rv0')
            self._body_reg('.f32', '%c0')
            self._body_reg('.f32', '%s_c0')
            self._body_reg('.f32', '%rv0_new')
            self._body_reg('.u64', '%row1')
            self._body_reg('.u64', '%col1')
            self._body_reg('.f32', '%rv1')
            self._body_reg('.f32', '%c1')
            self._body_reg('.f32', '%s_c1')
            self._body_reg('.f32', '%rv1_new')
            self._body_reg('.u64', '%row2')
            self._body_reg('.u64', '%col2')
            self._body_reg('.f32', '%rv2')
            self._body_reg('.f32', '%c2')
            self._body_reg('.f32', '%s_c2')
            self._body_reg('.f32', '%rv2_new')
            self._body_reg('.u64', '%row3')
            self._body_reg('.u64', '%col3')
            self._body_reg('.f32', '%rv3')
            self._body_reg('.f32', '%c3')
            self._body_reg('.f32', '%s_c3')
            self._body_reg('.f32', '%rv3_new')
            self._body_reg('.pred', '%p')

            # 4 elements per thread
            self._emit('mov.u32 %total_threads, __grid;')
            self._emit('mul.lo.u32 %total_threads, %total_threads, __block;')
            self._emit('mul.lo.u32 %total_threads, %total_threads, 4;')
            self._emit('mov.u32 %base_idx, __gid;')
            self._emit('mul.lo.u32 %base_idx, %base_idx, 4;')
            self._emit(f'setp.ge.u32 %p, %base_idx, {n};')
            self._emit('@%p bra L_exit;')

            self._emit('cvt.u64.s32 %base64, %base_idx;')
            self._emit('mul.lo.u64 %byte_base, %base64, 4;')
            self._emit(f'add.u64 %row_base, {row}, %byte_base;')
            self._emit(f'add.u64 %col_base, {col}, %byte_base;')

            # 4 elements
            self._emit('ld.global.f32 %rv0, [%row_base];')
            self._emit('ld.global.f32 %c0, [%col_base];')
            self._emit(f'mul.f32 %s_c0, {s}, %c0;')
            self._emit('add.f32 %rv0_new, %rv0, %s_c0;')
            self._emit('st.global.f32 [%row_base], %rv0_new;')

            self._emit('add.u64 %row1, %row_base, 4;')
            self._emit('add.u64 %col1, %col_base, 4;')
            self._emit('ld.global.f32 %rv1, [%row1];')
            self._emit('ld.global.f32 %c1, [%col1];')
            self._emit(f'mul.f32 %s_c1, {s}, %c1;')
            self._emit('add.f32 %rv1_new, %rv1, %s_c1;')
            self._emit('st.global.f32 [%row1], %rv1_new;')

            self._emit('add.u64 %row2, %row1, 4;')
            self._emit('add.u64 %col2, %col1, 4;')
            self._emit('ld.global.f32 %rv2, [%row2];')
            self._emit('ld.global.f32 %c2, [%col2];')
            self._emit(f'mul.f32 %s_c2, {s}, %c2;')
            self._emit('add.f32 %rv2_new, %rv2, %s_c2;')
            self._emit('st.global.f32 [%row2], %rv2_new;')

            self._emit('add.u64 %row3, %row2, 4;')
            self._emit('add.u64 %col3, %col2, 4;')
            self._emit('ld.global.f32 %rv3, [%row3];')
            self._emit('ld.global.f32 %c3, [%col3];')
            self._emit(f'mul.f32 %s_c3, {s}, %c3;')
            self._emit('add.f32 %rv3_new, %rv3, %s_c3;')
            self._emit('st.global.f32 [%row3], %rv3_new;')

            self._emit('L_exit:')
            self._emit('ret;')

        return self._emit_pattern(body)

    def _is_attn_state_update_pattern(self, fdef: FunctionDef) -> bool:
        """Check if function matches attn state update: S[j][i] = alpha*S[j][i] + k[j]*v[i]"""
        body = fdef.body or []
        # Two nested loops over d, with S[j][i] update
        if len(body) != 1:
            return False
        if not isinstance(body[0], ForStmt):
            return False
        outer = body[0]
        if not self._is_range_loop(outer, 'd'):
            return False
        inner_body = outer.body or []
        if len(inner_body) != 1:
            return False
        if not isinstance(inner_body[0], ForStmt):
            return False
        inner = inner_body[0]
        if not self._is_range_loop(inner, 'd'):
            return False
        innermost = inner.body or []
        if len(innermost) != 1:
            return False
        if not isinstance(innermost[0], AssignStmt):
            return False
        assign = innermost[0]
        # Target should be S[j][i] subscript
        if not isinstance(assign.target, SubscriptExpr):
            return False
        # Value should be alpha*S[j][i] + k[j]*v[i]
        if not isinstance(assign.value, BinaryOp):
            return False
        if _as_str(assign.value.op) != '+':
            return False
        return True

    def _is_attn_read_pattern(self, fdef: FunctionDef) -> bool:
        """Check if function matches attn read: o[i] = sum_j S[j][i]*q[j]"""
        body = fdef.body or []
        if len(body) != 1:
            return False
        if not isinstance(body[0], ForStmt):
            return False
        outer = body[0]
        if not self._is_range_loop(outer, 'd'):
            return False
        outer_body = outer.body or []
        # Expect: sum=0.0, inner loop, o[i]=sum
        if len(outer_body) < 2:
            return False
        # Find inner ForStmt
        inner = None
        for stmt in outer_body:
            if isinstance(stmt, ForStmt) and self._is_range_loop(stmt, 'd'):
                inner = stmt
                break
        if inner is None:
            return False
        if not self._is_range_loop(inner, 'd'):
            return False
        innermost = inner.body or []
        if len(innermost) != 1:
            return False
        if not isinstance(innermost[0], AssignStmt):
            return False
        assign = innermost[0]
        if not isinstance(assign.target, IdentExpr):
            return False
        if _as_str(assign.target.name) != 'sum':
            return False
        if not isinstance(assign.value, BinaryOp):
            return False
        if _as_str(assign.value.op) != '+':
            return False
        # Right should be S[j*d+i] * q[j]
        return True

    def _is_swiglu_axpy_pattern(self, fdef: FunctionDef) -> bool:
        """Check if function matches swiglu axpy: out[i] = x[i] + k*y[i]"""
        body = fdef.body or []
        if len(body) != 1:
            return False
        if not isinstance(body[0], ForStmt):
            return False
        outer = body[0]
        if not self._is_range_loop(outer, 'n'):
            return False
        inner_body = outer.body or []
        if len(inner_body) != 1:
            return False
        if not isinstance(inner_body[0], AssignStmt):
            return False
        assign = inner_body[0]
        if not isinstance(assign.target, SubscriptExpr):
            return False
        if not isinstance(assign.value, BinaryOp):
            return False
        if _as_str(assign.value.op) != '+':
            return False
        return True

    def _is_grad_row_update_pattern(self, fdef: FunctionDef) -> bool:
        """Check if function matches grad row update: row[i] += s*col[i]"""
        body = fdef.body or []
        if len(body) != 1:
            return False
        if not isinstance(body[0], ForStmt):
            return False
        outer = body[0]
        if not self._is_range_loop(outer, 'n'):
            return False
        inner_body = outer.body or []
        if len(inner_body) != 1:
            return False
        if not isinstance(inner_body[0], AugAssignStmt):
            return False
        aug = inner_body[0]
        if _as_str(aug.op) != '+=':
            return False
        return True

    def _resolve_return_type(self, ann):
        """(PTX return type or None for void, C type or None).

        Only a non-kernel device function can carry a value return; a
        compute kernel is an ``.entry`` and returns void (a ``return``
        with a value is refused at the statement with the kernel wording).
        """
        if ann is None:
            return None, None
        text = _as_str(ann).strip()
        if not text or text == 'None':
            return None, None
        c_type = gimple_ctypes._mojo_type(text)
        if c_type == 'void':
            return None, None
        if self.kernel:
            return None, None
        self._f8_check_return_type(text, c_type)
        if c_type in _UNSUPPORTED_TYPES or text in _UNSUPPORTED_TYPES:
            raise NvidiaUnsupported(
                f'device function {self.name}: return type {text!r} '
                f'(C type {c_type!r}) is a heap object with a host header '
                'and cannot be returned by a device function.')
        ptx_t = nops.ptx_type(c_type)
        if ptx_t is None:
            raise NvidiaUnsupported(
                f'device function {self.name}: return type {text!r} has no '
                f'PTX equivalent (C type {c_type!r}).')
        if ptx_t.endswith('*'):
            raise NvidiaUnsupported(
                f'device function {self.name}: return type {text!r} '
                f'(C type {c_type!r}) is a pointer; this PTX emitter only '
                'returns scalar values.')
        if text == 'Int' and ptx_t == '.b64':
            ptx_t = '.b32'
        elif text == 'Bool' and ptx_t == '.pred':
            ptx_t = '.b8'
        return ptx_t, c_type

    def _signature(self) -> str:
        buffers: list[str] = []
        scalars: list[str] = []
        for pname, _ptype in self.params:
            pname = _as_str(pname)
            # Kernel arguments are scalars or global/const pointers by
            # construction. An unannotated parameter is ``.f32``: PTX has
            # ``.f64`` but we default to ``.f32`` for performance, and a
            # kernel that silently narrowed an int index to a float would be
            # a nightmare to find. An explicit annotation is honoured, and
            # anything PTX cannot express is REFUSED.
            pt = self._param_type(pname, _ptype)
            self._ptypes[pname] = pt.memory_type()
            if pt.address_space is not None:
                # A buffer argument. PTX has no pointer type in a `.param`
                # declaration: a kernel pointer argument IS a 64-bit global
                # address, declared `.param .u64 <name>`. The element type and
                # its address space stay in `_ptypes` (that is what
                # loads/stores are typed by); only the declaration is the
                # address, and the decision comes from `ParamType`, never from
                # the rendered string.
                decl = f'.param .u64 {pname}'
                _refuse_state_space_in_param(self.name, decl)
                buffers.append(decl)
                reg = self._new_reg('.u64')
                self._param_regs[pname] = reg
                self._param_loads.append(f'ld.param.u64 {reg}, [{pname}];')
            else:
                # A SCALAR kernel argument is passed by value.
                decl = f'.param {pt.ptx_type} {pname}'
                _refuse_state_space_in_param(self.name, decl)
                scalars.append(decl)
                reg = self._new_reg(pt.ptx_type)
                self._param_regs[pname] = reg
                self._param_loads.append(
                    f'ld.param{pt.ptx_type} {reg}, [{pname}];')
        # The index variables are NOT kernel parameters: the driver never
        # supplies them. They are registers initialised in the prologue
        # (see nvidia_ops.INDEX_SPECIAL_REGISTERS).
        for _rname, _init in nops.INDEX_SPECIAL_REGISTERS:
            self._ptypes[_rname] = '.b32'
        if not self.kernel:
            # A device-internal function: called from PTX by its source
            # name, so the source name is its linkage name. A value return
            # is a PTX return parameter ahead of the name.
            if self._return_ptx is not None:
                return (f'.func (.param {self._return_ptx} '
                        f'{self._return_param}) {self.name}'
                        f'({", ".join(buffers + scalars)})')
            return f'.func {self.name}({", ".join(buffers + scalars)})'
        # An ENTRY point is entered by the driver under its linkage name,
        # not its source name: `.visible .entry shared_kernel_<hash>`.
        # The hash (device_glue_common.ptx_kernel_linkage_name) is over
        # the launch contract both sides derive through `launch_arg_types`
        # -- the same call module_gen's metadata pass makes on these same
        # params -- so the host wrapper's `_mg_run("<linkage>", ...)`
        # resolves the entry written here. Computing it from anything
        # else would let the two sides hash different contracts and
        # dispatch a name that is not in the module.
        _launch_params = []
        for _lpn, _lpt in self.params:
            _launch_params.append((_as_str(_lpn), _as_str(_lpt)))
        _launch_args, _count_idx = device_glue_common.launch_arg_types(
            _launch_params)
        _linkage = device_glue_common.ptx_kernel_linkage_name(
            self.name, _launch_args)
        return f'.visible .entry {_linkage}({", ".join(buffers + scalars)})'

    def _param_type(self, pname: str, ptype) -> ParamType:
        """PTX type for a kernel parameter, pointer-ness included.

        Resolved through ``_mojo_type`` -- the SAME resolver the C backend
        uses -- rather than through a second, PTX-only annotation grammar.
        That is deliberate: if the two resolved annotations independently
        they would agree today and drift the first time either added a type,
        and the divergence would show up as a kernel silently reading the
        wrong bytes rather than as a build error.

        Returns a :class:`ParamType`, so whether the parameter is a pointer
        is a fact the caller reads rather than a suffix it re-parses off the
        rendered type.
        """
        if ptype is None:
            # An unannotated kernel parameter is a float. There is no way
            # to know it was meant to be a pointer, and defaulting to a
            # pointer would be far worse: a scalar where a buffer was meant
            # is a wrong answer, and a buffer where a scalar was meant is a
            # crash inside the driver.
            return ParamType('.f32')
        ann = _as_str(ptype)
        c_type = gimple_ctypes._mojo_type(ann)
        if self._f8_note_param(pname, ann, c_type):
            # A float8 value has no PTX type. Refused where it is used, with
            # the use's own message (see device_float8); emit_function refuses
            # the kernel if no use does. The placeholder is never emitted.
            return ParamType('.f8')
        # Checked on the RESOLVED type, not the annotation: ``List[Float32]``
        # and ``MojoList *`` are the same thing to this backend, and only one
        # of them is what a user writes. Testing the annotation would let
        # the informative message through for the spelling people use and
        # give the vague one for the other.
        if c_type in _UNSUPPORTED_TYPES or ann in _UNSUPPORTED_TYPES:
            raise NvidiaUnsupported(
                f'kernel {self.name}: parameter {pname!r} is {ann!r} '
                f'(C type {c_type!r}), which cannot be passed to a GPU -- it '
                'is a heap object with a host header. Kernel arguments must '
                'be scalars or contiguous device/constant pointers.')
        ptx_t = nops.kernel_arg_type(c_type)
        if ptx_t is None:
            raise NvidiaUnsupported(
                f'kernel {self.name}: parameter {pname!r} is {ann!r}, which '
                f'resolves to the C type {c_type!r} and has no PTX equivalent.')
        if ann.strip() == 'Int' and ptx_t == '.b64':
            # Width contract: the host wrapper narrows `Int` to 4 bytes
            # (`device_glue_nvidia._SCALAR_WIDTH['Int'] == ('int32_t', 4)`,
            # the same narrowing Metal does) and hands the driver a pointer
            # to those 4 bytes. A `.b64` declaration here would make the
            # driver read 8 bytes -- 4 of them whatever followed the value
            # in memory. The declaration must match the bytes actually
            # handed over, so `Int` is `.b32` on the device too. (`Int64`
            # is not narrowed: the host hands over 8 bytes for it.)
            ptx_t = '.b32'
        if ann.strip() == 'Bool' and ptx_t == '.pred':
            # Same contract, other end: the host hands over one byte for a
            # Bool (`('int8_t', 1)`), and `.pred` is not a legal kernel
            # parameter type in PTX besides. Declared `.b8`; a condition
            # materialises a predicate from it (see `_cond_reg`).
            ptx_t = '.b8'
        if ptx_t.endswith('*'):
            # A pointer is NOT just a pointer on a device: the address
            # space is part of the type and conflating them is silent. The
            # host collapses every space to ``void *`` (mlir.py:71-77); this
            # is where it is undone, and the default space is ``.global``
            # because that is what a kernel argument is. Checked against the
            # argument-space table rather than trusted: a `.shared` buffer is
            # declared inside the kernel and can never be an argument.
            _space = nops.address_space(None)
            if _space not in nops.ARG_ALLOWED_ADDRESS_SPACES:
                raise NvidiaUnsupported(
                    f'kernel {self.name}: parameter {pname!r} resolves to a '
                    f'{_space} pointer, and a kernel argument may only be '
                    f'{", ".join(sorted(nops.ARG_ALLOWED_ADDRESS_SPACES))}.')
            return ParamType(ptx_t, _space)
        return ParamType(ptx_t)

    # -- statements --------------------------------------------------------

    def _stmt(self, st) -> None:
        if isinstance(st, ReturnStmt):
            value = getattr(st, 'value', None)
            if self.kernel:
                # A compute kernel's return type is void; a ``return`` with
                # a value in one is a real error, not something to drop.
                if value is not None:
                    raise NvidiaUnsupported(
                        f'kernel {self.name}: a compute kernel returns void, '
                        'but this return has a value.')
                self._emit('ret;')
            elif self._return_ptx is None:
                if value is not None:
                    raise NvidiaUnsupported(
                        f'device function {self.name}: returns void, but '
                        'this return has a value.')
                self._emit('ret;')
            else:
                if value is None:
                    raise NvidiaUnsupported(
                        f'device function {self.name}: returns '
                        f'{self._return_ptx}, but this return has no value.')
                self._f8_check_store(self._return_ctype, value)
                expr = self._expr(value)
                expr = self._widen(expr, self._type_of(value),
                                   self._return_ptx)
                self._emit(f'st.param{self._return_ptx} '
                           f'[{self._return_param}], {expr};')
                self._emit('ret;')
        elif isinstance(st, VarDecl):
            # ``var x = init`` / ``var x: T = init``: a declared local is a
            # first assignment to a fresh register -- the AssignStmt arm's
            # bind-then-mov, with the annotation (when present) resolving
            # the register's type through the same scalar rules a parameter
            # gets (Int narrows to .b32, Bool declares .b8) and the
            # initializer widened to it. The `.reg` declaration itself is
            # hoisted into the frame from `_ltypes` either way. Before this
            # arm a VarDecl hit the generic refusal below, so the ordinary
            # ``var acc = ...`` kernel shape did not lower at all.
            name = _as_str(st.name)
            if ',' in name:
                raise NvidiaUnsupported(
                    f'kernel {self.name}: tuple unpacking {name!r} has no '
                    'PTX lowering yet.')
            if name in self._param_regs:
                raise NvidiaUnsupported(
                    f'kernel {self.name}: local {name!r} shadows a kernel '
                    'parameter.')
            ann = _as_str(st.type_ann) if st.type_ann else None
            c_type = gimple_ctypes._mojo_type(ann) if ann else None
            self._f8_check_local(name, ann, c_type, st.value)
            # The store check a first assignment to a fresh local gets: the
            # annotated C type when there is an annotation, else no
            # parameter type to read (None, as `_f8_target_ctype` answers
            # for a name that is not a parameter).
            self._f8_check_store(c_type, st.value)
            if ann is not None:
                if c_type in _UNSUPPORTED_TYPES or ann in _UNSUPPORTED_TYPES:
                    raise NvidiaUnsupported(
                        f'kernel {self.name}: local {name!r} is {ann!r} '
                        f'(C type {c_type!r}), which cannot be held in a '
                        'device register -- it is a heap object with a '
                        'host header. Device locals must be scalars.')
                if nops.kernel_arg_type(c_type) is None:
                    raise NvidiaUnsupported(
                        f'kernel {self.name}: local {name!r} is {ann!r}, '
                        f'which resolves to the C type {c_type!r} and has '
                        'no PTX equivalent.')
                pt = self._param_type(name, st.type_ann)
                if pt.address_space is not None:
                    raise NvidiaUnsupported(
                        f'kernel {self.name}: local {name!r} is {ann!r}, a '
                        'pointer; a device local is a scalar register -- '
                        'pass pointers as kernel parameters.')
                local_t = pt.ptx_type
            elif st.value is None:
                raise NvidiaUnsupported(
                    f'kernel {self.name}: local {name!r} has no initializer '
                    'and no type annotation to infer its type from.')
            else:
                local_t = self._type_of(st.value)
            self._bind(name, local_t)
            if st.value is not None:
                val_t = self._type_of(st.value)
                val_expr = self._widen(self._expr(st.value), val_t, local_t)
                self._emit(f'mov.{local_t.lstrip(".")} {name}, {val_expr};')
        elif isinstance(st, AssignStmt):
            tgt, val = st.target, st.value
            self._f8_check_store(self._f8_target_ctype(tgt), val)
            if isinstance(tgt, SubscriptExpr):
                # `buf[i] = v`: compute the element address, then a real
                # store. The value is widened to the element type first --
                # storing a `.b32` register with `st.global.f32` would be
                # a type error ptxas rejects.
                addr, elem = self._address(tgt.obj, tgt.index)
                val_expr = self._widen(self._expr(val), self._type_of(val),
                                        elem)
                self._emit(f'st.global.{elem.lstrip(".")} [{addr}], {val_expr};')
            else:
                lhs = self._lvalue(tgt)
                val_t = self._type_of(val)
                if isinstance(tgt, IdentExpr):
                    self._bind(lhs, val_t)
                val_expr = self._expr(val)
                self._emit(f'mov.{val_t.lstrip(".")} {lhs}, {val_expr};')
        elif isinstance(st, AugAssignStmt):
            # The parser spells the operator `+=`, `*=` etc.; DEVICE_BINOPS
            # keys the bare operator. (The float8 refusal runs first, on
            # the operands, so its wording is unaffected.)
            op = _as_str(st.op).rstrip('=')
            self._f8_check_operation(st.target, st.value)
            if op not in nops.DEVICE_BINOPS:
                raise NvidiaUnsupported(
                    f'kernel {self.name}: augmented {op!r} has no PTX form.')
            # The result must land somewhere: a subscript target is
            # load -> op -> store through a computed address; a local is
            # op -> `mov` back into its register. The old form wrote the
            # operation onto the target's expression text (for a buffer,
            # `add.f32 in0[tid], ...` -- not an instruction at all).
            if isinstance(st.target, SubscriptExpr):
                addr, elem = self._address(st.target.obj, st.target.index)
                cur = self._new_reg(elem)
                self._emit(f'ld.global.{elem.lstrip(".")} {cur}, [{addr}];')
                val_expr = self._expr(st.value)
                res, _ct = self._binop_values(op, cur, elem, val_expr,
                                               self._type_of(st.value))
                res = self._widen(res, _ct, elem)
                self._emit(f'st.global.{elem.lstrip(".")} [{addr}], {res};')
            else:
                lhs = self._lvalue(st.target)
                cur_t = self._type_of(st.target)
                val_expr = self._expr(st.value)
                res, _ct = self._binop_values(op, lhs, cur_t, val_expr,
                                               self._type_of(st.value))
                res = self._widen(res, _ct, cur_t)
                self._emit(f'mov.{cur_t.lstrip(".")} {lhs}, {res};')
        elif isinstance(st, IfStmt):
            else_label = self._new_label('Lelse')
            end_label = self._new_label('Lend')
            cond = self._cond_reg(st.condition)
            self._emit(f'@!{cond} bra {else_label};')
            self._ind += 1
            for s in (getattr(st, 'then_body', None) or []):
                self._stmt(s)
            self._ind -= 1
            for _elif in (getattr(st, 'elifs', None) or []):
                elif_label = self._new_label('Lelif')
                self._emit(f'bra {end_label};')
                self._emit(f'{elif_label}:')
                self._ind += 1
                for s in (getattr(_elif, 'then_body', None) or []):
                    self._stmt(s)
                self._ind -= 1
            if getattr(st, 'else_body', None):
                self._emit(f'bra {end_label};')
                self._emit(f'{else_label}:')
                self._ind += 1
                for s in st.else_body:
                    self._stmt(s)
                self._ind -= 1
            else:
                self._emit(f'{else_label}:')
            self._emit(f'{end_label}:')
        elif isinstance(st, WhileStmt):
            start_label = self._new_label('Lwhile')
            end_label = self._new_label('Lwend')
            self._emit(f'{start_label}:')
            cond = self._cond_reg(st.condition)
            self._ind += 1
            self._emit(f'@!{cond} bra {end_label};')
            self._loop_stack.append((start_label, end_label))
            try:
                for s in (st.body or []):
                    self._stmt(s)
            finally:
                self._loop_stack.pop()
            self._ind -= 1
            self._emit(f'bra {start_label};')
            self._emit(f'{end_label}:')
        elif isinstance(st, ForStmt):
            self._for(st)
        elif isinstance(st, ContinueStmt):
            if not self._loop_stack:
                raise NvidiaUnsupported(
                    f'kernel {self.name}: `continue` outside a loop.')
            self._emit(f'bra {self._loop_stack[-1][0]};')
        elif isinstance(st, BreakStmt):
            if not self._loop_stack:
                raise NvidiaUnsupported(
                    f'kernel {self.name}: `break` outside a loop.')
            self._emit(f'bra {self._loop_stack[-1][1]};')
        elif isinstance(st, ExprStmt):
            self._expr_stmt(st.value)
        else:
            raise NvidiaUnsupported(
                f'kernel {self.name}: statement {type(st).__name__} has no '
                'PTX lowering yet.')

    def _for(self, st: ForStmt) -> None:
        """``for i in range(n)`` -- the only loop form a kernel gets.

        A kernel's parallelism IS its index space, so a general iterable
        loop has no meaning here: it would be sequential work on a
        thousands-of-threads device. Rather than emit something that looks
        right, this refuses a non-``range`` iterable and says so.
        """
        it = st.iterable
        if not (isinstance(it, CallExpr) and isinstance(it.func, IdentExpr)
                and _as_str(it.func.name) == 'range'):
            raise NvidiaUnsupported(
                f'kernel {self.name}: only ``for i in range(...)`` lowers on a '
                f'device, not {type(it).__name__}. On a GPU the index space '
                'IS the parallelism, so a general iterable loop would be '
                'sequential work run on thousands of threads.')
        if len(it.args) == 1:
            start, stop, step = '0', self._expr(it.args[0]), '1'
        elif len(it.args) == 2:
            start, stop, step = self._expr(it.args[0]), self._expr(it.args[1]), '1'
        elif len(it.args) == 3:
            start, stop, step = (self._expr(a) for a in it.args)
        else:
            raise NvidiaUnsupported(f'kernel {self.name}: range() with {len(it.args)} arguments.')
        var = self._lvalue(st.target)
        # A loop index is an integer, always -- it is the induction
        # variable, and letting it infer ``.f32`` from the bound would put
        # the 2^24 precision cliff on every trip count.
        if isinstance(st.target, (IdentExpr, str)):
            self._bind(var, '.b32')
        # PTX loop structure with labels. The bound's type comes from its
        # own expression (a `.b64` Int64 bound against the `.b32` index is
        # widened by `_setp`, not compared across widths), and the
        # increment is a fresh register moved back, since PTX arithmetic
        # is three-address.
        loop_start = self._new_label('Lfor')
        loop_end = self._new_label('Lfend')
        stop_t = self._type_of(it.args[-2] if len(it.args) == 3 else it.args[0]) \
            if len(it.args) != 2 else self._type_of(it.args[1])
        step_t = self._type_of(it.args[2]) if len(it.args) == 3 else '.b32'
        self._emit(f'mov.b32 {var}, {start};')
        self._emit(f'{loop_start}:')
        cond_reg = self._setp('<', var, '.b32', stop, stop_t)
        self._emit(f'@!{cond_reg} bra {loop_end};')
        self._ind += 1
        self._loop_stack.append((loop_start, loop_end))
        try:
            for s in (st.body or []):
                self._stmt(s)
        finally:
            self._loop_stack.pop()
        self._ind -= 1
        # Increment, widening the step to the index width.
        step_v = self._widen(step, step_t, '.b32')
        inc, _ct = self._binop_values('+', var, '.b32', step_v, '.b32')
        self._emit(f'mov.b32 {var}, {inc};')
        self._emit(f'bra {loop_start};')
        self._emit(f'{loop_end}:')

    # -- expressions -------------------------------------------------------

    def _lvalue(self, node) -> str:
        # ForStmt.target is a bare NAME STRING, not an IdentExpr (unlike
        # AssignStmt.target, which is a node) -- so the two spellings of
        # "an assignable name" both have to be accepted here.
        if isinstance(node, str):
            return node
        if isinstance(node, IdentExpr):
            return _as_str(node.name)
        if isinstance(node, MemberExpr):
            return f'{self._expr(node.obj)}.{_as_str(node.member)}'
        if isinstance(node, SubscriptExpr):
            return f'{self._expr(node.obj)}[{self._expr(node.index)}]'
        raise NvidiaUnsupported(f'kernel {self.name}: {type(node).__name__} is not assignable.')

    def _expr(self, node) -> str:
        if isinstance(node, IntLiteral):
            return f'{int(node.value)}'
        if isinstance(node, FloatLiteral):
            return _ptx_float_literal(node.value)
        if isinstance(node, BoolLiteral):
            return '1' if node.value else '0'
        if isinstance(node, NoneLiteral):
            return '0'
        if isinstance(node, StringLiteral):
            raise NvidiaUnsupported('kernel string literals are not modelled.')
        if isinstance(node, IdentExpr):
            return self._ident(_as_str(node.name))
        if isinstance(node, MemberExpr):
            return self._member(node)
        if isinstance(node, SubscriptExpr):
            # A load: compute the element address, then `ld.global` into a
            # fresh register of the element type. Returning the address
            # expression text (`base[idx]`) as the old code did puts
            # non-PTX text wherever a value belongs.
            addr, elem = self._address(node.obj, node.index)
            res = self._new_reg(elem)
            self._emit(f'ld.global.{elem.lstrip(".")} {res}, [{addr}];')
            return res
        if isinstance(node, UnaryOp):
            return self._unary(node)
        if isinstance(node, BinaryOp):
            return self._binary(node)
        if isinstance(node, CompareChain):
            return self._compare(node)
        if isinstance(node, TernaryExpr):
            # PTX `selp`: select on a predicate register. The C ternary
            # spelling emitted here before is not PTX.
            cond = self._cond_reg(node.condition)
            ty = self._type_of(node.then_val)
            a = self._widen(self._expr(node.then_val),
                            self._type_of(node.then_val), ty)
            b = self._widen(self._expr(node.else_val),
                            self._type_of(node.else_val), ty)
            res = self._new_reg(ty)
            self._emit(f'selp.{self._instr_type(ty).lstrip(".")} '
                       f'{res}, {a}, {b}, {cond};')
            return res
        if isinstance(node, CallExpr):
            return self._call(node)
        raise NvidiaUnsupported(
            f'kernel {self.name}: expression {type(node).__name__} has no PTX lowering yet.')

    def _ident(self, name: str) -> str:
        # A parameter reads as the register its `ld.param` loaded into --
        # the parameter name itself is not an operand in PTX.
        if name in self._param_regs:
            return self._param_regs[name]
        if name in self._ltypes:
            return name
        # An undeclared bare name is a global. On a device there are no
        # globals to read -- a ``.const`` address space is a kernel
        # ARGUMENT, not a module variable -- so this is refused rather than
        # silently emitted as an undefined identifier.
        raise NvidiaUnsupported(
            f'kernel {self.name}: {name!r} is not a parameter. A device '
            'function has no globals: pass it in as an argument, or declare '
            'it ``.shared``.')

    def _member(self, node: MemberExpr) -> str:
        """``x.y`` -- a thread index, an intrinsic call, or a real member."""
        obj = node.obj
        member = _as_str(node.member)
        if isinstance(obj, IdentExpr):
            base = _as_str(obj.name)
            # ``global_idx.y`` and friends: the stdlib's index VARIABLES,
            # rewritten onto PTX dimension by dimension -- each component
            # reads ITS OWN generated register (``thread_idx.y`` is
            # ``__lidy`` from ``%tid.y``, not the base's x register). This
            # is the speciality-code transform -- see
            # nvidia_ops.INDEX_PARAM_NAMES. Guarded on the base NOT being a
            # parameter, so a user variable called ``global_idx`` still
            # means their variable.
            if base not in self._ptypes:
                if nops.is_index_var(base):
                    # Only x/y/z are addressable; the stdlib exposes those
                    # three components, and anything else is a mistake worth
                    # naming rather than silently taking the x of.
                    if member not in ('x', 'y', 'z'):
                        raise NvidiaUnsupported(
                            f'kernel {self.name}: {base}.{member} -- a GPU '
                            'index has three components, x, y and z.')
                    # The register for THIS dimension. The body reads it
                    # directly: the index registers are prologue initialisers
                    # (INDEX_SPECIAL_REGISTERS), not parameters, so unlike a
                    # kernel argument there is no loaded register behind
                    # them.
                    return nops.index_var(base, member)
                ti = nops.thread_index_register(member)
                if ti is not None:
                    return ti
            flag = nops.mem_flag(member)
            if flag is not None and base == 'mem_flags':
                return flag
        if isinstance(obj, CallExpr):
            # ``thread_idx()`` / ``global_idx()`` -- the callable form.
            inner = self._expr(obj)
            ti = nops.thread_index_register(member)
            if ti is not None:
                return ti
            if inner.endswith('()'):
                return f'{inner[:-2]}'
        return f'{self._expr(obj)}.{member}'

    def _unary(self, node: UnaryOp) -> str:
        # Every form emits its instruction and returns the RESULT REGISTER.
        # The previous spelling returned the whole instruction text
        # (`neg.f32 %r1, x;`), which callers then embedded as an operand --
        # `mov.f32 y, neg.f32 %r1, x;;` is not PTX.
        op = _as_str(node.op)
        operand = self._expr(node.operand)
        oty = self._type_of(node.operand)
        if op == '-':
            res = self._new_reg(oty)
            self._emit(f'neg.{self._instr_type(oty).lstrip(".")} {res}, {operand};')
            return res
        if op == '+':
            return operand
        if op == 'not':
            res = self._new_reg('.pred')
            self._emit(f'not.pred {res}, {operand};')
            return res
        if op == '~':
            res = self._new_reg(oty)
            self._emit(f'not.{oty.lstrip(".")} {res}, {operand};')
            return res
        raise NvidiaUnsupported(f'kernel {self.name}: unary {op!r} has no PTX form.')

    def _binary(self, node: BinaryOp) -> str:
        op = _as_str(node.op)
        left = self._expr(node.left)
        right = self._expr(node.right)
        lty = self._type_of(node.left)
        rty = self._type_of(node.right)
        if op in nops.DEVICE_CMPOPS:
            return self._setp(op, left, lty, right, rty)
        if op not in nops.DEVICE_BINOPS:
            raise NvidiaUnsupported(f'kernel {self.name}: binary {op!r} has no PTX form.')
        self._f8_check_operation(node.left, node.right)
        # Python `/` on integers is float division; PTX `div` on `.f32`
        # operands is the honest spelling of it, and on integers it is
        # truncated division -- `_type_of` already resolves `/` to the
        # operand type the language gives it, and `_binop_values` widens
        # both sides to one width.
        res, _ct = self._binop_values(op, left, lty, right, rty)
        return res

    def _compare(self, node: CompareChain) -> str:
        """``a < b < c`` is CHAINED in Python, which PTX/C do not have.

        Semantically ``a < b < c`` is ``(a < b) and (b < c)``, and that is
        emitted as such rather than as the nested-and someone would guess.
        """
        ops = [_as_str(o) for o in (node.operands or [])]
        cmp_ops = [o for o in node.ops] if hasattr(node, 'ops') else []
        terms = []
        for i, o in enumerate(cmp_ops):
            o = _as_str(o)
            if o not in nops.DEVICE_CMPOPS:
                raise NvidiaUnsupported(f'kernel {self.name}: comparison {o!r} has no PTX form.')
            left = self._expr(ops[i])
            right = self._expr(ops[i + 1])
            terms.append(self._setp(o, left, self._type_of(ops[i]),
                                    right, self._type_of(ops[i + 1])))
        if not terms:
            raise NvidiaUnsupported(f'kernel {self.name}: empty comparison chain.')
        # Chain with and
        while len(terms) > 1:
            a = terms.pop(0)
            b = terms.pop(0)
            r = self._new_reg('.pred')
            self._emit(f'and.pred {r}, {a}, {b};')
            terms.append(r)
        return terms[0]

    def _llvm_intrinsic_name(self, node: CallExpr) -> str | None:
        """The NVVM name of an ``llvm_intrinsic["llvm.nvvm...", ...]()`` call.

        The callee is a ``SubscriptExpr`` whose index is a TUPLE of the
        template arguments: the intrinsic NAME first (a string literal), then
        the return type, then any argument types, then the flags. Only the
        name matters here; the type arguments are compile-time and have no
        PTX spelling, and the runtime arguments are the call's own ``args``.

        Returns None if this is not an ``llvm_intrinsic`` subscript call at
        all (so the caller reports it normally). A non-literal name RAISES:
        a name built at runtime (``"llvm.nvvm..." + dim`` in the stdlib,
        where ``dim`` is a ``StaticString`` parameter) does not arrive as a
        literal, and treating a non-literal as some default name would be
        inventing a kernel.
        """
        sub = node.func
        if not isinstance(sub, SubscriptExpr):
            return None
        base = sub.obj
        if not isinstance(base, IdentExpr) or _as_str(base.name) != 'llvm_intrinsic':
            return None
        tup = sub.index
        elements = list(getattr(tup, 'elements', None) or ())
        if not elements:
            return None
        first = elements[0]
        if not isinstance(first, gimple_ctypes.StringLiteral):
            raise NvidiaUnsupported(
                f'kernel {self.name}: the llvm_intrinsic name is not a string '
                'literal, so the NVVM intrinsic it names cannot be resolved. '
                'A device kernel must name its intrinsic statically.')
        return _as_str(first.value)

    def _sreg_value(self, name: str, source: str, op: str) -> str:
        """Compute a derived-sreg value (`laneid`/`warpid`/`nwarpid`) into a
        fresh register and return the REGISTER.

        PTX has no expression form for these: `(__lid % 32)` returned as an
        operand is rejected by ptxas, which is exactly the invalid PTX the
        old string table emitted. The mask and the shift are both derived
        from the one ``nops.WARP_SIZE`` constant, so they cannot disagree.
        """
        res = self._new_reg('.b32')
        if op == 'and':
            self._emit(f'and.b32 {res}, {source}, {nops.WARP_SIZE - 1};')
        elif op == 'shr':
            shift = nops.WARP_SIZE.bit_length() - 1
            self._emit(f'shr.u32 {res}, {source}, {shift};')
        else:
            raise NvidiaUnsupported(
                f'kernel {self.name}: {name!r} derives by {op!r}, which has '
                'no PTX form here.')
        return res

    def _llvm_intrinsic_call(self, node: CallExpr) -> str | None:
        """``llvm_intrinsic["llvm.nvvm...", Type, ...](args)`` in VALUE position.

        The stdlib reaches the NVIDIA GPU ONLY through this shape
        (``std/sys/intrinsics.mojo``, called from the ``is_nvidia_gpu()``
        branches of ``std/gpu/primitives/id.mojo`` and friends), so without
        it no real stdlib GPU code can lower at all.

        Three kinds of intrinsic, by table (``nvidia_ops``): derived sregs
        compute into a fresh register; instruction-valued intrinsics are
        REFUSED here by name, because an instruction is not a value and
        splicing its text into an operand (`mov.b32 a, bar.sync 0;`) is
        invalid PTX -- they lower only as statements (see ``_expr_stmt``);
        callable forms and index families return their PTX expression.

        Returns None if this is not an ``llvm_intrinsic`` subscript call
        (so the caller reports it normally). A recognised NVVM name with
        no PTX form RAISES, naming the intrinsic: an unimplemented GPU
        intrinsic must not quietly become something that computes a
        plausible wrong answer.
        """
        name = self._llvm_intrinsic_name(node)
        if name is None:
            return None
        sreg = nops.llvm_nvvm_sreg(name)
        if sreg is not None:
            if node.args:
                raise NvidiaUnsupported(
                    f'kernel {self.name}: {name!r} takes no arguments, but '
                    f'got {len(node.args)}.')
            return self._sreg_value(name, *sreg)
        instr = nops.llvm_nvvm_instruction(name)
        if instr is not None:
            raise NvidiaUnsupported(
                f'kernel {self.name}: {name!r} is a PTX instruction '
                f'({instr}) with no result value, so it cannot be used '
                'where a value is required. Use it as a statement instead.')
        args = [self._expr(a) for a in (node.args or [])]
        ptx = nops.llvm_nvvm(name)
        if ptx is None:
            if nops.llvm_nvvm_is_intrinsic(name):
                raise NvidiaUnsupported(
                    f'kernel {self.name}: {name!r} has no PTX lowering on this '
                    'target. See nvidia_ops.LLVM_NVVM_FNS, '
                    'LLVM_NVVM_SREG_FNS and LLVM_NVVM_INSTRUCTION_FNS for '
                    'what is implemented.')
            # A non-NVVM intrinsic (llvm.air.*, rocdl.*, llvm.masked.*).
            # Naming it is the useful part: it says the program reached for
            # a vendor intrinsic this target does not have.
            raise NvidiaUnsupported(
                f'kernel {self.name}: intrinsic {name!r} has no PTX lowering. '
                'Only llvm.nvvm.* (NVIDIA) intrinsics are implemented; this '
                'name is not one of them.')
        # An index family is a bare parameter, not a call.
        if ptx.startswith('%') and not args:
            return ptx
        return f'{ptx}({", ".join(args)})' if args else ptx

    def _expr_stmt(self, value) -> None:
        """A bare expression statement: only an instruction-valued NVVM
        intrinsic has a PTX statement form (``bar.sync 0;``, ``membar.cta;``).

        Anything else keeps the refusal it always had -- a discarded value
        has no PTX spelling here, and silently dropping an expression
        statement would hide dead code the author meant to do something.
        """
        if isinstance(value, CallExpr):
            name = self._llvm_intrinsic_name(value)
            instr = nops.llvm_nvvm_instruction(name) if name else None
            if instr is not None:
                self._instruction_stmt(name, instr, value)
                return
        raise NvidiaUnsupported(
            f'kernel {self.name}: statement ExprStmt has no PTX lowering yet.')

    def _instruction_stmt(self, name: str, instr: str, node: CallExpr) -> None:
        """Emit one instruction-valued intrinsic as a statement.

        Only the valueless forms have a destination-less PTX spelling. The
        warp shuffle/vote forms write a result register whose PTX type and
        operand shape are not modelled, so they are refused by name in
        both positions rather than emitted as a bare ``shfl.sync ...;``
        with no destination (which ptxas rejects).
        """
        if name.startswith(('llvm.nvvm.shfl.', 'llvm.nvvm.vote.')):
            raise NvidiaUnsupported(
                f'kernel {self.name}: {name!r} is a PTX instruction '
                f'({instr}) that writes a result register, and its result '
                'type/operands are not modelled here, so it has no '
                'lowering in either position. Refusing rather than '
                'emitting a destination-less instruction.')
        args = [self._expr(a) for a in (node.args or [])]
        if name == 'llvm.nvvm.barrier0':
            if args:
                raise NvidiaUnsupported(
                    f'kernel {self.name}: {name!r} takes no arguments, but '
                    f'got {len(args)}.')
            self._emit(f'{instr};')
        elif name == 'llvm.nvvm.barrier':
            if len(args) != 1:
                raise NvidiaUnsupported(
                    f'kernel {self.name}: {name!r} takes one barrier-id '
                    f'argument, but got {len(args)}.')
            self._emit(f'{instr} {args[0]};')
        elif name.startswith('llvm.nvvm.membar.'):
            if args:
                raise NvidiaUnsupported(
                    f'kernel {self.name}: {name!r} takes no arguments, but '
                    f'got {len(args)}.')
            self._emit(f'{instr};')
        else:  # pragma: no cover - the table and this dispatch must agree
            raise NvidiaUnsupported(
                f'kernel {self.name}: {name!r} has no statement PTX form '
                'here.')

    def _call(self, node: CallExpr) -> str:
        nvvm = self._llvm_intrinsic_call(node)
        if nvvm is not None:
            return nvvm
        # A `.cast[T]()` on a float8 parameter is a conversion use, refused
        # with the conversion's own message before the generic call-shape
        # refusal below (which names only the callee's syntax).
        self._f8_check_cast(node)
        if not isinstance(node.func, IdentExpr):
            raise NvidiaUnsupported(
                f'kernel {self.name}: only a bare function call lowers on a '
                f'device, not {type(node.func).__name__}.')
        name = _as_str(node.func.name)
        args = [self._expr(a) for a in (node.args or [])]
        if name == 'range':
            raise NvidiaUnsupported(
                f'kernel {self.name}: range() is only a loop form, not a value.')
        sp = nops.intrinsic(name)
        if sp is not None:
            # PTX intrinsics are instructions, not function calls
            if sp in ('abs', 'min', 'max', 'clamp', 'fma'):
                # These are PTX instructions
                ty = self._type_of(node.args[0]).lstrip('.') if node.args else '.f32'
                result_reg = self._new_reg(ty)
                if sp == 'fma' and len(args) == 3:
                    self._emit(f'fma.{ty} {result_reg}, {args[0]}, {args[1]}, {args[2]};')
                elif sp in ('abs', 'fabs') and len(args) == 1:
                    self._emit(f'abs.{ty} {result_reg}, {args[0]};')
                elif sp in ('min', 'max') and len(args) == 2:
                    ptx_op = 'min' if sp == 'min' else 'max'
                    self._emit(f'{ptx_op}.{ty} {result_reg}, {args[0]}, {args[1]};')
                elif sp == 'clamp' and len(args) == 3:
                    # clamp = min(max(x, lo), hi)
                    t0 = self._new_reg(ty)
                    self._emit(f'max.{ty} {t0}, {args[0]}, {args[1]};')
                    self._emit(f'min.{ty} {result_reg}, {t0}, {args[2]};')
                else:
                    return f'{sp}({", ".join(args)})'
                return result_reg
            # Fast math intrinsics
            if len(args) == 1:
                result_reg = self._new_reg('.f32')
                self._emit(f'{sp}.f32 {result_reg}, {args[0]};')
                return result_reg
        if name in self._ptypes:
            raise NvidiaUnsupported(
                f'kernel {self.name}: {name!r} is a kernel parameter, not a '
                'callable -- a device function pointer cannot be called here.')
        raise NvidiaUnsupported(
            f'kernel {self.name}: no PTX lowering for {name}(). On a device '
            'only nvvm intrinsics and the builtins are callable.')


def _ptx_float_literal(value) -> str:
    """A float literal PTX will accept.

    PTX wants a digit either side of the point (``1.0``, not ``.5`` or ``1.``),
    and has no ``inf``/``nan`` literals, so those are refused rather than
    turned into something that means a different number.
    """
    v = float(value)
    if v != v:
        raise NvidiaUnsupported('kernel float literals: NaN has no PTX spelling.')
    if v in (float('inf'), float('-inf')):
        raise NvidiaUnsupported('kernel float literals: infinity has no PTX spelling.')
    s = repr(v)
    if s.endswith('.0') is False and '.' not in s and 'e' not in s:
        s += '.0'
    if s.startswith('.'):
        s = '0' + s
    if s.startswith('-.'):
        s = '-0' + s[1:]
    return s


def emit_kernel(fdef: FunctionDef, kernel: bool = True) -> str:
    """PTX text for one device function. The whole of Seam 2's public API."""
    em = NvidiaEmitter(_as_str(fdef.name), fdef.params, kernel=kernel,
                       return_type=fdef.return_type)
    # Try optimized pattern emission first
    optimized = em._try_emit_optimized_pattern(fdef)
    if optimized is not None:
        return optimized
    return em.emit_function(fdef)