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
kernel is; PTX also has ``.func``, which this does not model.
"""

from __future__ import annotations

from fire_compiler import (
    AssignStmt, AugAssignStmt, BinaryOp, BoolLiteral, BreakStmt, CallExpr,
    CompareChain, ContinueStmt, FloatLiteral, ForStmt, FunctionDef,
    IdentExpr, IfStmt, IntLiteral, MemberExpr, NoneLiteral,
    ReturnStmt, StringLiteral, SubscriptExpr, TernaryExpr, UnaryOp,
    WhileStmt, _as_str,
)
import mojo.middle.nvidia_ops as nops
from mojo.backend_gimple.device_float8 import Float8DeviceRefusals
import gimple_codegen as gimple_ctypes


class NvidiaUnsupported(Exception):
    """A construct with no honest PTX lowering. Carries the reason, because
    the message is the only thing the user sees when a kernel will not
    build and it has to say WHICH construct and WHY."""


_UNSUPPORTED_TYPES = frozenset({'MojoList *', 'MojoDict *', 'MojoSet *',
                                'MojoBytes *', 'MojoStr *'})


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

    def __init__(self, name: str, params, kernel: bool = True):
        self.name = name
        self.params = list(params or [])
        self.kernel = kernel
        self._f8_init()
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
            # ``global_idx.x`` and friends: an index, so an integer. Asking
            # here is what stops ``tid = global_idx.x`` declaring ``.f32 tid``
            # and then indexing a buffer with it.
            if nops.index_var(_as_str(node.obj.name)
                               if isinstance(node.obj, IdentExpr) else '') is not None:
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
        self.lines = []
        self._ind = 0
        for pline in self.PREAMBLE.rstrip('\n').split('\n'):
            self._emit(pline)
        self._emit('')
        self._emit(sig)
        self._emit('{')
        self._ind = 1
        # Every register the body may name is declared here, before any use:
        # the temporaries allocated during emission and the body's own
        # scalar locals. A scalar local is a `.reg`, not a `.local` --
        # `.local` allocates local-memory storage that then needs explicit
        # loads and stores, which is not the model this emitter walks.
        for reg, t in self._regs.items():
            self._emit(f'.reg {t} {reg};')
        for name, t in self._ltypes.items():
            self._emit(f'.reg {t} {name};')
        # The index space: declare each register, then read it from the
        # hardware special registers. PTX needs every .reg ahead of the first
        # executable instruction, which is why both the declarations and the
        # initialisers sit here, after the parameter loads.
        for rname, _init in nops.INDEX_SPECIAL_REGISTERS:
            self._emit(f'.reg .b32 {rname};')
        for load in self._param_loads:
            self._emit(load)
        for _rname, init in nops.INDEX_SPECIAL_REGISTERS:
            self._emit(init)
        self._ind = 1
        self.lines.extend(body)
        self._ind = 0
        self._emit('}')
        return self.text()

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
            ptx_t = self._param_type(pname, _ptype)
            self._ptypes[pname] = ptx_t
            if ptx_t.endswith('*'):
                # A buffer argument. PTX has no pointer type in a `.param`
                # declaration: a kernel pointer argument IS a 64-bit global
                # address, declared `.param .global .u64 <name>` -- the
                # `.global .f32 *` shape this rendered before is not valid
                # `.param` syntax and ptxas rejects the module. The element
                # type stays in `_ptypes` (that is what loads/stores are
                # typed by); only the declaration is the address.
                space = ptx_t.split()[0]
                buffers.append(f'.param {space} .u64 {pname}')
                reg = self._new_reg('.u64')
                self._param_regs[pname] = reg
                self._param_loads.append(f'ld.param.u64 {reg}, [{pname}];')
            else:
                # A SCALAR kernel argument is passed by value.
                scalars.append(f'.param {ptx_t} {pname}')
                reg = self._new_reg(ptx_t)
                self._param_regs[pname] = reg
                self._param_loads.append(
                    f'ld.param{ptx_t} {reg}, [{pname}];')
        # The host (device_glue_nvidia._mg_run) marshals every buffer, then
        # every scalar, each in declaration order. The .entry has to present
        # the same argument list or each scalar is read from another slot.
        # The index variables are NOT parameters: the driver never supplies
        # them, so they are registers initialised in the prologue (see
        # nvidia_ops.INDEX_SPECIAL_REGISTERS).
        for rname, _init in nops.INDEX_SPECIAL_REGISTERS:
            self._ptypes[rname] = '.b32'
        kw = '.entry ' if self.kernel else '.func '
        return f'{kw}{self.name}({", ".join(buffers + scalars)})'

    def _param_type(self, pname: str, ptype) -> str:
        """PTX type for a kernel parameter.

        Resolved through ``_mojo_type`` -- the SAME resolver the C backend
        uses -- rather than through a second, PTX-only annotation grammar.
        That is deliberate: if the two resolved annotations independently
        they would agree today and drift the first time either added a type,
        and the divergence would show up as a kernel silently reading the
        wrong bytes rather than as a build error.
        """
        if ptype is None:
            # An unannotated kernel parameter is a float. There is no way
            # to know it was meant to be a pointer, and defaulting to a
            # pointer would be far worse: a scalar where a buffer was meant
            # is a wrong answer, and a buffer where a scalar was meant is a
            # crash inside the driver.
            return '.f32'
        ann = _as_str(ptype)
        c_type = gimple_ctypes._mojo_type(ann)
        if self._f8_note_param(pname, ann, c_type):
            # A float8 value has no PTX type. Refused where it is used, with
            # the use's own message (see device_float8); emit_function refuses
            # the kernel if no use does. The placeholder is never emitted.
            return '.f8'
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
            # because that is what a kernel argument is.
            return f'{nops.address_space(None)} {ptx_t}'
        return ptx_t

    # -- statements --------------------------------------------------------

    def _stmt(self, st) -> None:
        if isinstance(st, ReturnStmt):
            # A compute kernel's return type is void; a ``return`` with a
            # value in one is a real error, not something to drop.
            if getattr(st, 'value', None) is not None:
                raise NvidiaUnsupported(
                    f'kernel {self.name}: a compute kernel returns void, but '
                    'this return has a value.')
            self._emit('ret;')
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
            # ``global_idx.x`` and friends: the stdlib's index VARIABLES,
            # rewritten onto PTX. This is the speciality-code transform --
            # see nvidia_ops.INDEX_PARAM_NAMES. Guarded on the base NOT being a
            # parameter, so a user variable called ``global_idx`` still
            # means their variable.
            if base not in self._ptypes:
                idx = nops.index_var(base)
                if idx is not None:
                    # Only x/y/z are addressable; the stdlib exposes those
                    # three components, and anything else is a mistake worth
                    # naming rather than silently taking the x of.
                    if member not in ('x', 'y', 'z'):
                        raise NvidiaUnsupported(
                            f'kernel {self.name}: {base}.{member} -- a GPU '
                            'index has three components, x, y and z.')
                    # `idx` names the generated index REGISTER, initialised
                    # in the prologue from the special registers.
                    return idx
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

    def _llvm_intrinsic_call(self, node: CallExpr) -> str | None:
        """``llvm_intrinsic["llvm.nvvm...", Type, ...](args)`` on a device.

        The stdlib reaches the NVIDIA GPU ONLY through this shape
        (``std/sys/intrinsics.mojo``, called from the ``is_nvidia_gpu()``
        branches of ``std/gpu/primitives/id.mojo`` and friends), so without
        it no real stdlib GPU code can lower at all.

        The callee is a ``SubscriptExpr`` whose index is a TUPLE of the
        template arguments: the intrinsic NAME first (a string literal), then
        the return type, then any argument types, then the flags. Only the
        name matters here; the type arguments are compile-time and have no
        PTX spelling, and the runtime arguments are the call's own ``args``.

        Returns the PTX expression, or None if this is not an
        ``llvm_intrinsic`` subscript call (so the caller reports it normally).
        A recognised NVVM name with no PTX form RAISES, naming the
        intrinsic: an unimplemented GPU intrinsic must not quietly become
        something that computes a plausible wrong answer.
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
            # A name built at runtime (``"llvm.nvvm..." + dim`` in the stdlib,
            # where ``dim`` is a ``StaticString`` parameter) does not reach here
            # as a literal. Refuse with that said plainly rather than
            # treating a non-literal as some default name.
            raise NvidiaUnsupported(
                f'kernel {self.name}: the llvm_intrinsic name is not a string '
                'literal, so the NVVM intrinsic it names cannot be resolved. '
                'A device kernel must name its intrinsic statically.')
        name = _as_str(first.value)
        args = [self._expr(a) for a in (node.args or [])]
        ptx = nops.llvm_nvvm(name)
        if ptx is None:
            if nops.llvm_nvvm_is_intrinsic(name):
                raise NvidiaUnsupported(
                    f'kernel {self.name}: {name!r} has no PTX lowering on this '
                    'target. See nvidia_ops.LLVM_NVVM_FNS for what is '
                    'implemented, and the omission note there for why the '
                    'warp shuffle and vote forms are not in it.')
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
        # Handle special PTX instructions that take arguments
        if ptx.startswith('bar.sync') or ptx.startswith('membar') or ptx.startswith('shfl') or ptx.startswith('vote'):
            if ptx.startswith('bar.sync') and args:
                # bar.sync takes an optional barrier ID
                return f'{ptx} {args[0]};'
            if ptx.startswith('shfl') and len(args) >= 2:
                # shfl.sync width, var, src, offset
                return f'{ptx} {args[0]}, {args[1]}, {args[2]}, {args[3] if len(args) > 3 else "0"};'
            if ptx.startswith('vote') and args:
                return f'{ptx}.pred {self._new_reg(".pred")}, {args[0]};'
            return f'{ptx};'
        return f'{ptx}({", ".join(args)})' if args else ptx

    def _call(self, node: CallExpr) -> str:
        nvvm = self._llvm_intrinsic_call(node)
        if nvvm is not None:
            return nvvm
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
    em = NvidiaEmitter(_as_str(fdef.name), fdef.params, kernel=kernel)
    return em.emit_function(fdef)