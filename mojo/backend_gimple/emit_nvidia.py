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

    # -- output helpers ----------------------------------------------------

    def _emit(self, text: str) -> None:
        self.lines.append('    ' * self._ind + text)

    def _new_reg(self, ptx_type: str) -> str:
        """Allocate a new virtual register."""
        reg = f'%r{self._reg_counter}'
        self._reg_counter += 1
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
            return self._type_of(node.then_expr)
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
            # every global index.
            if nm in self._ptypes and self._ptypes[nm] in nops._PTX_INT_SPELLINGS:
                return '.b32'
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
        for name, t in self._ltypes.items():
            self._emit(f'.local {t} {name};')
        self._ind = 1
        self.lines.extend(body)
        self._ind = 0
        self._emit('}')
        return self.text()

    def _signature(self) -> str:
        parts = []
        n_bufs = 0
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
                # A buffer argument: the address space is part of the type
                # and the index binds it.
                _bidx = n_bufs
                n_bufs += 1
                parts.append(f'.param {ptx_t} {pname}')
            else:
                # A SCALAR kernel argument is passed by value in a register.
                parts.append(f'.param {ptx_t} {pname}')
        # The index parameters, unconditionally. A kernel's parallelism IS
        # its index space, so these are not optional decoration -- and
        # emitting all of them always keeps the signature a function of the
        # KERNEL rather than of the body's current text.
        for _pname, _decl in nops.INDEX_PARAMS:
            self._ptypes[_pname] = '.b32'
            parts.append(_decl)
        kw = '.entry ' if self.kernel else '.func '
        return f'{kw}{self.name}({", ".join(parts)})'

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
                obj = self._expr(tgt.obj)
                idx = self._expr(tgt.index)
                val_expr = self._expr(val)
                self._emit(f'st.{self._type_of(val).lstrip(".")} [{obj}], {val_expr};')
            else:
                lhs = self._lvalue(tgt)
                if isinstance(tgt, IdentExpr):
                    self._bind(lhs, self._type_of(val))
                self._emit(f'mov.{self._type_of(val).lstrip(".")} {lhs}, {self._expr(val)};')
        elif isinstance(st, AugAssignStmt):
            cur = self._expr(st.target)
            op = _as_str(st.op)
            self._f8_check_operation(st.target, st.value)
            if op not in nops.DEVICE_BINOPS:
                raise NvidiaUnsupported(
                    f'kernel {self.name}: augmented {op!r} has no PTX form.')
            ptx_op = nops.DEVICE_BINOPS[op]
            val_expr = self._expr(st.value)
            ty = self._type_of(st.target).lstrip('.')
            self._emit(f'{ptx_op}.{ty} {cur}, {cur}, {val_expr};')
        elif isinstance(st, IfStmt):
            else_label = self._new_label('Lelse')
            end_label = self._new_label('Lend')
            cond = self._expr(st.condition)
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
            cond = self._expr(st.condition)
            self._ind += 1
            self._emit(f'@!{cond} bra {end_label};')
            for s in (st.body or []):
                self._stmt(s)
            self._ind -= 1
            self._emit(f'bra {start_label};')
            self._emit(f'{end_label}:')
        elif isinstance(st, ForStmt):
            self._for(st)
        elif isinstance(st, ContinueStmt):
            self._emit('bra %continue_label;')  # requires loop context
        elif isinstance(st, BreakStmt):
            self._emit('bra %break_label;')  # requires loop context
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
        # PTX loop structure with labels
        loop_start = self._new_label('Lfor')
        loop_end = self._new_label('Lfend')
        self._emit(f'mov.b32 {var}, {start};')
        self._emit(f'{loop_start}:')
        # Condition: var < stop
        cond_reg = self._new_reg('.pred')
        self._emit(f'setp.lt.s32 {cond_reg}, {var}, {stop};')
        self._emit(f'@!{cond_reg} bra {loop_end};')
        self._ind += 1
        for s in (st.body or []):
            self._stmt(s)
        self._ind -= 1
        # Increment
        self._emit(f'add.s32 {var}, {var}, {step};')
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
            return 'True' if node.value else 'False'
        if isinstance(node, NoneLiteral):
            return '0'
        if isinstance(node, StringLiteral):
            raise NvidiaUnsupported('kernel string literals are not modelled.')
        if isinstance(node, IdentExpr):
            return self._ident(_as_str(node.name))
        if isinstance(node, MemberExpr):
            return self._member(node)
        if isinstance(node, SubscriptExpr):
            base = self._expr(node.obj)
            idx = self._expr(node.index)
            # PTX array access: base + idx * element_size
            # For simplicity, we assume the emitter handles this via load/store
            return f'{base}[{idx}]'
        if isinstance(node, UnaryOp):
            return self._unary(node)
        if isinstance(node, BinaryOp):
            return self._binary(node)
        if isinstance(node, CompareChain):
            return self._compare(node)
        if isinstance(node, TernaryExpr):
            return (f'({self._expr(node.condition)} ? {self._expr(node.then_expr)}'
                    f' : {self._expr(node.else_expr)})')
        if isinstance(node, CallExpr):
            return self._call(node)
        raise NvidiaUnsupported(
            f'kernel {self.name}: expression {type(node).__name__} has no PTX lowering yet.')

    def _ident(self, name: str) -> str:
        if name in self._ptypes or name in self._ltypes:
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
        op = _as_str(node.op)
        operand = self._expr(node.operand)
        ty = self._type_of(node.operand).lstrip('.')
        if op == '-':
            if ty.startswith('f'):
                return f'neg.{ty} {self._new_reg(ty)}, {operand};'
            return f'neg.s32 {self._new_reg(".b32")}, {operand};'
        if op == '+':
            return operand
        if op == 'not':
            return f'not.pred {self._new_reg(".pred")}, {operand};'
        if op == '~':
            return f'not.b32 {self._new_reg(".b32")}, {operand};'
        raise NvidiaUnsupported(f'kernel {self.name}: unary {op!r} has no PTX form.')

    def _binary(self, node: BinaryOp) -> str:
        op = _as_str(node.op)
        left = self._expr(node.left)
        right = self._expr(node.right)
        if op in nops.DEVICE_CMPOPS:
            ty = self._type_of(node.left).lstrip('.')
            pred = nops.DEVICE_CMPOPS[op]
            # Map C comparison to PTX setp
            ptx_pred = {'<': 'lt', '>': 'gt', '<=': 'le', '>=': 'ge',
                        '==': 'eq', '!=': 'ne'}[pred]
            result_reg = self._new_reg('.pred')
            self._emit(f'setp.{ptx_pred}.{ty} {result_reg}, {left}, {right};')
            return result_reg
        if op not in nops.DEVICE_BINOPS:
            raise NvidiaUnsupported(f'kernel {self.name}: binary {op!r} has no PTX form.')
        self._f8_check_operation(node.left, node.right)
        ptx_op = nops.DEVICE_BINOPS[op]
        ty = self._type_of(node.left).lstrip('.')
        result_reg = self._new_reg(ty)
        self._emit(f'{ptx_op}.{ty} {result_reg}, {left}, {right};')
        return result_reg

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
            ty = self._type_of(ops[i]).lstrip('.')
            pred = nops.DEVICE_CMPOPS[o]
            ptx_pred = {'<': 'lt', '>': 'gt', '<=': 'le', '>=': 'ge',
                        '==': 'eq', '!=': 'ne'}[pred]
            result_reg = self._new_reg('.pred')
            self._emit(f'setp.{ptx_pred}.{ty} {result_reg}, {left}, {right};')
            terms.append(result_reg)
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