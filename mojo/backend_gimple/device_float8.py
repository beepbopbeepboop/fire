"""Float8 refusals for the two device emitters (PTX and MSL).

A device kernel that touches a float8 value has no honest lowering: neither
backend has a storage type for it, and the compiled path's private C typedef
(`__mojo_f8e3m4`, see `mojo.middle.float8_dtype`) names a C `double`, not a
device type. So the emitters refuse, and the refusal must say what Modular
says. Modular words the refusal by the USE, not the parameter: a kernel that
converts an `Float8_e3m4` to `Float32` is "conversion from 'f8e3m4' to 'f32' is
not implemented", and one that adds two is "operation with a type 'f8e3m4' is
not implemented". So a float8 parameter is recorded here and refused at the
first use that has a rule, and a float8 parameter that no use refuses is
refused as a whole once the body has been read (`_f8_finish`). Either way no
device source is emitted for the kernel.

The messages, and which conversions are refused, come from the one table in
`mojo.middle.float8_dtype`; this module only decides where a use is. Both
emitters mix this in, so the wording cannot drift between them.
"""

from __future__ import annotations

from fire_compiler import CallExpr, IdentExpr, MemberExpr, SubscriptExpr, UnaryOp, _as_str
import mojo.middle.float8_dtype as _f8
import mojo.middle.types as gimple_ctypes


class Float8DeviceRefusals:
    """Mixin for a device emitter. The host class must set ``name`` and call
    ``_f8_init()`` from its constructor, pass each parameter through
    ``_f8_note_param`` while it resolves the signature, and call ``_f8_finish``
    once the body has been lowered.

    Subclasses set ``_f8_backend`` (the device's name, for the message) and
    ``_f8_refusal`` (the exception class their other refusals use).
    """

    _f8_backend = 'device'
    _f8_refusal: type = RuntimeError

    def _f8_init(self) -> None:
        # param name -> (lowered float8 spelling, annotation as written)
        self._f8params: dict = {}
        # param name -> C type of the resolved annotation, for the target of a
        # store (a pointer's element type, or a scalar parameter's own type)
        self._pctypes: dict = {}

    def _f8_note_param(self, pname, ann, c_type) -> bool:
        """Record one parameter. True when it is a float8 value; the caller
        then gives it a placeholder type, which ``_f8_finish`` makes sure is
        never emitted."""
        self._pctypes[pname] = c_type
        sp = _f8.float8_spelling(ann) or _f8.float8_spelling_of_ctype(c_type)
        if sp is None and c_type:
            # A POINTER to a float8 value (`Pointer[Scalar[.float8_e3m4],
            # ...]`, the exported shape in `op_with_unsupported_type_error.
            # mojo`): the resolved C type names the element with a trailing
            # `*`, which the scalar spelling lookup above misses, and the
            # parameter then died in `_param_type` with the internal
            # typedef spelling before its USE could be refused with the
            # use's own message. Recorded like a scalar float8 parameter:
            # the placeholder is never emitted, because a use refuses with
            # its own message and `_f8_finish` refuses any use that does
            # not (`_f8_target_ctype` still reads the element type from
            # `_pctypes` for the store check).
            _ct = str(c_type).strip()
            if gimple_ctypes.TypeLattice.ends_with_star(_ct):
                sp = _f8.float8_spelling_of_ctype(_ct[:-1].strip())
        if sp is None:
            return False
        self._f8params[pname] = (sp, ann)
        return True

    def _f8_refuse(self, message: str):
        raise self._f8_refusal(f'kernel {self.name}: error: {message}')

    def _f8_operand(self, node):
        """The lowered spelling when ``node`` is a float8 parameter (possibly
        negated), else None."""
        while isinstance(node, UnaryOp):
            node = node.operand
        if isinstance(node, IdentExpr):
            ent = self._f8params.get(_as_str(node.name))
            if ent is not None:
                return ent[0]
        return None

    def _f8_cast_target(self, node):
        """(source spelling, target spelling) when `node` is a `.cast[T]()`
        call on a float8 parameter, else None. The target spelling is read
        off the cast's own index (`.float32` dotted, `Float32` bare, or a
        `DType.` member) through the one spelling table, so the refusal
        words the conversion the source wrote, not the store it lands in."""
        if not isinstance(node, CallExpr):
            return None
        func = getattr(node, 'func', None)
        if not isinstance(func, SubscriptExpr):
            return None
        obj = getattr(func, 'obj', None)
        if not isinstance(obj, MemberExpr) or _as_str(obj.member) != 'cast':
            return None
        sp = self._f8_operand(obj.obj)
        if sp is None:
            return None
        idx = getattr(func, 'index', None)
        raw = getattr(idx, 'path', None) or getattr(idx, 'name', None) \
            or getattr(idx, 'member', None) or ''
        raw = str(raw).strip()
        if raw.startswith('.'):
            raw = raw[1:]
        dst = _f8.float8_spelling(raw)
        if dst is None:
            lowered = {k.lower(): v for k, v in _f8.SCALAR_TYPE_SPELLINGS.items()}
            dst = lowered.get(raw.lower(), raw)
        return (sp, dst)

    def _f8_check_cast(self, node) -> None:
        """Refuse a `.cast[T]()` on a float8 parameter at the call, with the
        conversion's own message (the exact exported shape in
        `op_with_unsupported_type_error.mojo` stores the cast result).
        A cast to the parameter's own dtype is no conversion, and a cast
        on a non-float8 value is not this mixin's business: both fall
        through to the emitters' ordinary call handling."""
        cast = self._f8_cast_target(node)
        if cast is None:
            return
        sp, dst = cast
        if dst == sp:
            return
        if not _f8.has_float_conversion(sp, dst):
            self._f8_refuse(_f8.conversion_message(sp, dst))
        self._f8_refuse(
            f"conversion from '{sp}' to '{dst}' has no {self._f8_backend} "
            'lowering yet')

    def _f8_check_operation(self, *operands) -> None:
        """Refuse a binary or augmented operation with a float8 operand: no
        dtype here has an arithmetic rule for one (see `has_arithmetic`)."""
        for node in operands:
            sp = self._f8_operand(node)
            if sp is not None:
                self._f8_refuse(_f8.operation_message(sp))

    def _f8_check_store(self, dst_ctype, value) -> None:
        """Refuse a store of a float8 value into a location of another dtype
        (a conversion). ``dst_ctype`` is the C type of the destination itself,
        e.g. ``float`` for an element of a ``float *`` buffer."""
        sp = self._f8_operand(value)
        if sp is None:
            return
        dst = _f8.spelling_of_ctype(dst_ctype)
        if dst == sp:
            return
        if not _f8.has_float_conversion(sp, dst):
            self._f8_refuse(_f8.conversion_message(sp, dst))
        # Modular has this conversion (e3m4 -> bf16); the device emitter does
        # not lower it. Refused, not emitted as a plain copy.
        self._f8_refuse(
            f"conversion from '{sp}' to '{dst}' has no {self._f8_backend} "
            'lowering yet')

    def _f8_check_local(self, name, ann, c_type, value) -> None:
        """Refuse a float8-ANNOTATED local declaration (``var y: Float8_e3m4``):
        the device has no storage type for the value, annotated or not. A
        conversion INTO another dtype from a float8 initializer refuses first
        with its own Modular message (the store check below, on the annotated
        C type); an identity or literal initializer then refuses naming the
        local, in `_f8_finish`'s wording but for a local, not a parameter.
        A non-float8 annotation (or none) is not this mixin's business."""
        sp = _f8.float8_spelling(ann)
        if sp is None and c_type:
            _ct = str(c_type).strip()
            if gimple_ctypes.TypeLattice.ends_with_star(_ct):
                _ct = _ct[:-1].strip()
            sp = _f8.float8_spelling_of_ctype(_ct)
        if sp is None:
            return
        self._f8_check_store(c_type, value)
        self._f8_refuse(
            f'local {name!r} is {ann!r}, a float8 value; the '
            f'{self._f8_backend} backend has no storage type for it')

    def _f8_check_return_type(self, ann, c_type) -> None:
        """Refuse a float8 RETURN annotation: the device has no storage type
        for the value, so no function signature can honestly spell it."""
        sp = _f8.float8_spelling(ann) or _f8.float8_spelling_of_ctype(
            str(c_type or '').strip().rstrip('*').strip())
        if sp is not None:
            self._f8_refuse(
                f'return type {ann!r} is a float8 value; the '
                f'{self._f8_backend} backend has no storage type for it')

    def _f8_target_ctype(self, tgt):
        """The C type a store to ``tgt`` writes: the element type of a pointer
        parameter for a subscript, the parameter's own type for a name. None
        when the target is not a parameter."""
        if isinstance(tgt, SubscriptExpr):
            if not isinstance(tgt.obj, IdentExpr):
                return None
            pt = self._pctypes.get(_as_str(tgt.obj.name))
            if pt and gimple_ctypes.TypeLattice.ends_with_star(pt):
                return pt[:-1].strip()
            return None
        if isinstance(tgt, IdentExpr):
            pt = self._pctypes.get(_as_str(tgt.name))
            if pt and not gimple_ctypes.TypeLattice.ends_with_star(pt):
                return pt
        return None

    def _f8_finish(self) -> None:
        """Called once the body is lowered. A float8 parameter that no use
        refused is still a parameter the device cannot hold, so the kernel as
        a whole is refused."""
        if not self._f8params:
            return
        pname, (_sp, ann) = next(iter(self._f8params.items()))
        self._f8_refuse(
            f'parameter {pname!r} is {ann!r}, a float8 value; the '
            f'{self._f8_backend} backend has no storage type for it')
