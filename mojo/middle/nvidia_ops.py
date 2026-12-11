"""PTX (NVIDIA) emission tables.

The NVIDIA counterpart of ``mlir.py`` and ``metal_ops.py``, built the same way:
**pure data, no gen object, no emission.** Every entry answers "given this
operation and these already-lowered operand strings, what PTX text do I
write?" — so the tables here can be read, and tested, without constructing
a GimpleGen or running an emitter.

Why a table at all? Because the parts that are *not* C-like are exactly the
parts that must not be guessed at:

- **No ``double`` in device math by default.** PTX has ``f64`` but many
  kernels run faster on ``f32``. The stdlib's ``double`` becomes ``f32``
  unless explicitly requested — same precision reduction as Metal.
- **Address spaces are load-bearing.** ``.global``, ``.shared``, ``.const``,
  ``.local`` are distinct, and conflating them is a silent miscompile.
  ``mlir.py`` collapses every LLVM address space to ``void *`` (correct for
  C, wrong here), so the host's ``void *`` representation must be *undone*
  on the way to a device.
- **No libc.** ``sqrt``/``exp`` are ``__sqrtf``/``__expf`` intrinsics; no
  ``printf``, no ``malloc``, no ``mojo_list_get_double``. A kernel operates
  on typed memory and nothing else.
- **NVVM intrinsics map to PTX.** The stdlib reaches NVIDIA GPUs through
  ``llvm_intrinsic["llvm.nvvm....", ...]()`` — this table lowers them to
  real PTX instructions.

Each of those is a place where "emit it like C" is not merely inelegant
but wrong, which is the whole reason this is a table and not a comment.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------

#: C type -> PTX type. PTX has no C-style type names; it uses ``.b8``,
#: ``.b16``, ``.b32``, ``.b64``, ``.f16``, ``.f32``, ``.f64``, ``.pred``.
#: We map through the same C types the rest of the compiler uses, so the
#: emitter resolves annotations via ``_mojo_type`` and then maps the C type.
C_TO_PTX_TYPE: dict[str, str] = {
    'void': '.b8',           # placeholder, void not used in PTX params
    '_Bool': '.pred',
    'bool': '.pred',
    'char': '.b8',
    'int8_t': '.b8',
    'uint8_t': '.b8',
    'int16_t': '.b16',
    'uint16_t': '.b16',
    'int32_t': '.b32',
    'uint32_t': '.b32',
    'int64_t': '.b64',
    'uint64_t': '.b64',
    'size_t': '.b64',
    'float': '.f32',
    'double': '.f32',        # precision reduction: device math is f32 unless f64 explicitly requested
    '__fp16': '.f16',
    'bf16': '.f16',          # bfloat16 stored as f16 in PTX
}

#: PTX float types. Checked before emission.
_PTX_FLOAT_TYPES = frozenset({'.f16', '.f32', '.f64'})

#: Address space for a pointer, keyed by the LLVM address-space number.
#: ``mlir.py:71-77`` maps ``!llvm.ptr<1>``/``<3>``/``<7>`` all to ``void *``;
#: this is the table that keeps them apart on the way back out.
#: The LLVM address-space numbers are the stdlib's own (see
#: ``std/gpu/memory/memory.mojo``'s ``AddressSpace`` enum).
ADDRESS_SPACE: dict[int, str] = {
    0: '.global',      # generic/global
    1: '.const',       # constant
    3: '.shared',      # shared memory
    7: '.shared',      # cluster-shared (treated as shared)
}

#: Address spaces a kernel ARGUMENT may have. ``.shared`` is not one of them:
#: a shared array is declared inside the kernel, not passed in from the host.
ARG_ALLOWED_ADDRESS_SPACES = frozenset({'.global', '.const'})

#: Types a PTX kernel ARGUMENT may have. PTX requires kernel inputs to be
#: 32/64-bit scalars or pointers. ``.b64`` scalars are allowed (unlike Metal).
#: The stdlib's ``len: Int`` resolves to ``int64_t``, which becomes ``.b64``.
_KERNEL_ARG_NARROW: dict[str, str] = {
    # Metal narrows 64-bit to 32-bit; PTX does NOT need this for scalars.
    # But we keep the structure for consistency.
}

#: Memory-order flags for ``bar.sync``. The stdlib writes these as
#: ``mem_flags::mem_threadgroup`` (``std/gpu/sync/sync.mojo``).
MEM_FLAGS: dict[str, str] = {
    'mem_none': '',
    'mem_device': '.cta',
    'mem_threadgroup': '.cta',      # PTX uses .cta for threadgroup scope
    'mem_threadgroup_imageblock': '.cluster',
}

#: Threads per warp. The ONE definition of "the lane width": lane_id is
#: ``thread_in_block AND (WARP_SIZE - 1)`` and warp_id is
#: ``thread_in_block SHR log2(WARP_SIZE)``, so the mask and the shift the
#: emitter derives from this constant can never disagree with each other
#: (three literals -- 31, 5, 5 -- could, silently).
WARP_SIZE = 32

#: Thread index builtins. PTX provides these as special registers.
THREAD_INDEX_REGISTERS: dict[str, str] = {
    'thread_idx_x': '%tid.x',
    'thread_idx_y': '%tid.y',
    'thread_idx_z': '%tid.z',
    'block_idx_x': '%ctaid.x',
    'block_idx_y': '%ctaid.y',
    'block_idx_z': '%ctaid.z',
    'grid_dim_x': '%nctaid.x',
    'grid_dim_y': '%nctaid.y',
    'grid_dim_z': '%nctaid.z',
    'block_dim_x': '%ntid.x',
    'block_dim_y': '%ntid.y',
    'block_dim_z': '%ntid.z',
    'lane_id': '%laneid',
    'warp_id': '%warpid',
    'warps_per_block': '%nwarpid',
}

#: The stdlib's index VARIABLES (``std/gpu/primitives/id.mojo``) rewritten
#: onto PTX. This is the concrete form of "transform the hand-written
#: speciality code": upstream writes ``global_idx.y`` and this table says
#: what that means on an NVIDIA device.
#:
#: Per (base, DIMENSION): ``thread_idx.y`` is ``%tid.y``, not ``%tid.x``.
#: While this table mapped a base to ONE register with no dimension, every
#: component of an index variable lowered to the base's ``.x`` register --
#: right for a 1-D kernel, wrong for every axis after it. The ``.x``
#: entries keep the historical register names (``__lid`` and friends), so a
#: 1-D kernel's body is unchanged.
#:
#: They lower to the GENERATED INDEX REGISTERS in
#: :data:`INDEX_SPECIAL_REGISTERS` (``__gid`` and friends), not to a PTX special
#: register at the use site. The signature the host marshals against is the
#: buffers and scalars only, so editing a body cannot change it.
# NOTE: there is deliberately no ``lane_id`` entry. A lane id is a DERIVED
# value (``__lid AND (WARP_SIZE - 1)``), not a register this table can name:
# the old ``'(__lid % 32)'`` spelling was C text that ptxas rejects as an
# operand, and as a member expression (`lane_id.x`) it was a second silent
# route to that same invalid PTX. The derived intrinsics live in
# :data:`LLVM_NVVM_SREG_FNS` and are computed by the emitter into a fresh
# register; a bare ``lane_id`` that reaches `_ident` is refused instead.
INDEX_PARAM_NAMES: dict[str, dict[str, str]] = {
    'thread_idx': {'x': '__lid', 'y': '__lidy', 'z': '__lidz'},
    'block_idx': {'x': '__bid', 'y': '__bidy', 'z': '__bidz'},
    'grid_dim': {'x': '__grid', 'y': '__gridy', 'z': '__gridz'},
    'block_dim': {'x': '__block', 'y': '__blocky', 'z': '__blockz'},
    'global_idx': {'x': '__gid', 'y': '__gidy', 'z': '__gidz'},
}

#: The index variables every generated kernel reads, as (register name,
#: initialising PTX instruction). They are NOT kernel parameters: the host
#: passes only the buffers and scalars (``device_glue_nvidia._mg_run``), so an
#: index parameter in the ``.entry`` signature is an argument the driver never
#: supplies. The emitter declares each register and initialises it from the
#: hardware special registers in the kernel prologue, and emits them all
#: unconditionally so the prologue is a function of the KERNEL, not of the
#: body's current text -- which includes the y/z registers, whether or not a
#: given body reads them. lane_id/warp_id are derived from __lid, not separate
#: registers.
INDEX_SPECIAL_REGISTERS: list[tuple[str, str]] = [
    ('__lid', 'mov.u32 __lid, %tid.x;'),
    ('__lidy', 'mov.u32 __lidy, %tid.y;'),
    ('__lidz', 'mov.u32 __lidz, %tid.z;'),
    ('__bid', 'mov.u32 __bid, %ctaid.x;'),
    ('__bidy', 'mov.u32 __bidy, %ctaid.y;'),
    ('__bidz', 'mov.u32 __bidz, %ctaid.z;'),
    ('__grid', 'mov.u32 __grid, %nctaid.x;'),
    ('__gridy', 'mov.u32 __gridy, %nctaid.y;'),
    ('__gridz', 'mov.u32 __gridz, %nctaid.z;'),
    ('__block', 'mov.u32 __block, %ntid.x;'),
    ('__blocky', 'mov.u32 __blocky, %ntid.y;'),
    ('__blockz', 'mov.u32 __blockz, %ntid.z;'),
    # __gid = blockIdx.x * blockDim.x + threadIdx.x, per dimension:
    # __gidy/__gidz are the y/z versions of the same product.
    # Must move special registers to regular registers first (PTX doesn't allow
    # special registers as arithmetic operands)
    ('__gid', 'mov.u32 %tmp_ctaid, %ctaid.x;\n'
     'mov.u32 %tmp_ntid, %ntid.x;\n'
     'mov.u32 %tmp_tid, %tid.x;\n'
     'mad.lo.u32 __gid, %tmp_ctaid, %tmp_ntid, %tmp_tid;'),
    ('__gidy', 'mov.u32 %tmp_ctaidy, %ctaid.y;\n'
     'mov.u32 %tmp_ntidy, %ntid.y;\n'
     'mov.u32 %tmp_tidy, %tid.y;\n'
     'mad.lo.u32 __gidy, %tmp_ctaidy, %tmp_ntidy, %tmp_tidy;'),
    ('__gidz', 'mov.u32 %tmp_ctaidz, %ctaid.z;\n'
     'mov.u32 %tmp_ntidz, %ntid.z;\n'
     'mov.u32 %tmp_tidz, %tid.z;\n'
     'mad.lo.u32 __gidz, %tmp_ctaidz, %tmp_ntidz, %tmp_tidz;'),
]

#: The temporaries the :data:`INDEX_SPECIAL_REGISTERS` initialisers need: a
#: ``__gid`` product moves its three special-register operands through
#: regular registers first (PTX forbids special registers as arithmetic
#: operands), one set per dimension. The prologue declares exactly these
#: (see ``emit_nvidia.emit_function``).
INDEX_SPECIAL_TEMPS: tuple[str, ...] = (
    '%tmp_ctaid', '%tmp_ntid', '%tmp_tid',
    '%tmp_ctaidy', '%tmp_ntidy', '%tmp_tidy',
    '%tmp_ctaidz', '%tmp_ntidz', '%tmp_tidz',
)


def kernel_arg_type(c_ctype: str) -> str | None:
    """PTX type for a kernel ARGUMENT.

    Refuses what it cannot honestly represent -- a struct, a host container --
    by returning None rather than guessing.
    """
    ptx = ptx_type(c_ctype)
    if ptx is None:
        return None
    if ptx.startswith('.'):
        # A pointer keeps its base, narrowed the same way a scalar is.
        return ptx
    return _KERNEL_ARG_NARROW.get(ptx, ptx)


def ptx_type(c_ctype: str) -> str | None:
    """PTX type for a host C type, or None if PTX has no equivalent.

    Pointers are handled by stripping the indirection and mapping the base,
    so ``float *`` gives ``.f32`` and ``int64_t **`` gives ``.b64``.
    The ADDRESS SPACE is deliberately not applied here: which space a
    pointer lives in is a property of the use, not of the C type (the host
    collapses every space to a bare pointer, see :func:`address_space`),
    so the caller adds it. Returning a bare ``.f32`` from here is not a
    valid PTX type on its own and is not meant to be used as one.

    None is a refusal, not a default. A type this table does not know is
    a type that needs a decision and defaulting it to something plausible
    is how a kernel ends up silently wrong.
    """
    if c_ctype in C_TO_PTX_TYPE:
        return C_TO_PTX_TYPE[c_ctype]
    stripped = c_ctype.rstrip()
    while stripped.endswith('*'):
        stripped = stripped[:-1].rstrip()
    base = C_TO_PTX_TYPE.get(stripped)
    if base is None:
        return None
    # One `*` per level stripped, so the indirection is preserved exactly.
    return base + ' ' + '*' * (c_ctype.count('*'))


# ---------------------------------------------------------------------------
# Math / builtin intrinsics
# ---------------------------------------------------------------------------

#: math function -> PTX intrinsic. No libc on the device; these are PTX
#: intrinsics (``__sinf``, ``__cosf``, etc.) or fast math approximations.
#: Kept as an explicit table rather than a prefix because the set that ISN'T
#: an intrinsic is larger than it looks -- ``abs``/``min``/``max`` are
#: PTX instructions (``max``, ``min``, ``abs``), not function calls.
_MATH_FNS: dict[str, str] = {
    'sqrt': '__sqrtf', 'rsqrt': '__frsqrt_rn',   # fast reciprocal sqrt
    'exp': '__expf', 'exp2': '__exp2f', 'expm1': '__expm1f',
    'log': '__logf', 'log2': '__log2f', 'log10': '__log10f',
    'pow': '__powf',
    'sin': '__sinf', 'cos': '__cosf', 'tan': '__tanf',
    'asin': '__asinf', 'acos': '__acosf', 'atan': '__atanf',
    'atan2': '__atan2f',
    'sinh': '__sinhf', 'cosh': '__coshf', 'tanh': '__tanhf',
    'fabs': '__fabsf', 'fmod': '__fmodf',
    'floor': '__floorf', 'ceil': '__ceilf', 'trunc': '__truncf',
    'rcp': '__frcp_rn',     # fast reciprocal
}

#: Builtin (NOT namespaced) device functions. These are PTX instructions.
_BUILTIN_FNS: dict[str, str] = {
    'abs': 'abs', 'fabs': 'abs', 'min': 'min', 'max': 'max',
    'clamp': 'clamp', 'sign': 'setp', 'fma': 'fma',
    'mix': 'lerp', 'saturate': 'sat', 'isnan': 'isnan', 'isinf': 'isinf',
}

#: NVVM (``llvm.nvvm.*``) intrinsics, on to their PTX form. This is
#: increment 2 for NVIDIA: the stdlib reaches the GPU through
#: ``llvm_intrinsic["llvm.nvvm....", ...]``, and until this table
#: existed there was no way for that call to become PTX at all.
#:
#: SCOPE: These are the ``llvm.nvvm.*`` names the stdlib's own
#: ``is_nvidia_gpu()`` branches can reach -- counted from the sources,
#: not guessed. The ``llvm.air.*`` (Apple) and ``rocdl.*`` (AMD) families
#: are deliberately NOT here: they are vendor intrinsics reached only from
#: ``is_apple_gpu()`` / ``is_amd_gpu()`` branches, they have no 1:1 PTX
#: equivalent, and mapping them would be invention rather than lowering.
#: Every omission here REFUSES at emit time, which is the honest outcome.
#:
#: The dimension-suffixed families (``...sreg.tid.x``) resolve to the
#: generated index registers PER DIMENSION. The value is the stdlib index
#: base name whose :data:`INDEX_PARAM_NAMES` row gives the register for each
#: of x/y/z, so the intrinsic spelling and the attribute spelling
#: (``thread_idx.y``) are the same function of (base, dimension) and cannot
#: disagree -- which matters because the stdlib's own accessors compile to
#: exactly these intrinsics.
LLVM_NVVM_INDEX_FAMILIES: dict[str, str] = {
    'llvm.nvvm.read.ptx.sreg.tid.': 'thread_idx',      # + x/y/z
    'llvm.nvvm.read.ptx.sreg.ctaid.': 'block_idx',     # + x/y/z
    'llvm.nvvm.read.ptx.sreg.nctaid.': 'grid_dim',     # + x/y/z
    'llvm.nvvm.read.ptx.sreg.ntid.': 'block_dim',      # + x/y/z
    # NOTE: warp_id/lane_id have separate intrinsics below
}

#: Register-valued *derived* sreg intrinsics: a value computed from a
#: generated index register by a warp-width operation -- NOT an expression
#: the emitter may splice into an operand. Keys are the full NVVM name;
#: values are ``(source register, operation)`` where the operation is
#: ``'and'`` (lane within its warp: mask with ``WARP_SIZE - 1``) or
#: ``'shr'`` (warp index: shift right by ``log2(WARP_SIZE)``). The emitter
#: allocates a ``.b32`` register, emits the instruction, and returns the
#: REGISTER -- the old ``'(__lid % 32)'`` / ``'(__lid / 32)'`` spellings in
#: this table were parenthesised C text, which ptxas rejects as an operand.
LLVM_NVVM_SREG_FNS: dict[str, tuple[str, str]] = {
    'llvm.nvvm.read.ptx.sreg.laneid': ('__lid', 'and'),
    'llvm.nvvm.read.ptx.sreg.warpid': ('__lid', 'shr'),
    'llvm.nvvm.read.ptx.sreg.nwarpid': ('__block', 'shr'),
}

#: Instruction-valued intrinsics: real PTX *instructions*, not expressions.
#: They have no result register to hand an expression context, so the
#: emitter refuses them in value position (naming the intrinsic) and
#: lowers them only as statements -- and there, only the valueless forms
#: (``barrier*``, ``membar.*``) have a destination-less PTX spelling. The
#: warp shuffle/vote forms write a result register whose PTX type and
#: operand shape this emitter does not model, so both positions refuse
#: them by name rather than emitting a destination-less instruction.
#: Keys are the full NVVM name; values are the PTX instruction text.
LLVM_NVVM_INSTRUCTION_FNS: dict[str, str] = {
    'llvm.nvvm.barrier0': 'bar.sync 0',
    'llvm.nvvm.barrier': 'bar.sync',   # with argument
    'llvm.nvvm.membar.cta': 'membar.cta',
    'llvm.nvvm.membar.gl': 'membar.gl',
    'llvm.nvvm.membar.sys': 'membar.sys',
    # Warp shuffle / vote (PTX instructions that write a result register)
    'llvm.nvvm.shfl.sync': 'shfl.sync',
    'llvm.nvvm.shfl.up': 'shfl.up',
    'llvm.nvvm.shfl.down': 'shfl.down',
    'llvm.nvvm.shfl.xor': 'shfl.xor',
    'llvm.nvvm.vote.all': 'vote.all',
    'llvm.nvvm.vote.any': 'vote.any',
    'llvm.nvvm.vote.ballot': 'vote.ballot',
}

#: The ``llvm.nvvm.*`` intrinsics that are a callable PTX expression
#: (register-valued function forms). Keys are the full NVVM name; values
#: are the PTX callable the emitter applies the call's arguments to.
#: The derived-sreg and instruction-valued intrinsics above are
#: deliberately NOT here: neither is an expression, and keeping them in
#: one string table with these is what returned instruction text (and
#: C-style ``%``/``/`` text) as if it were a value.
LLVM_NVVM_FNS: dict[str, str] = {
    # Math intrinsics that map to PTX fast math
    'llvm.nvvm.sqrt.f': '__sqrtf',
    'llvm.nvvm.rsqrt.f': '__frsqrt_rn',
    'llvm.nvvm.sin.f': '__sinf',
    'llvm.nvvm.cos.f': '__cosf',
    'llvm.nvvm.exp.f': '__expf',
    'llvm.nvvm.log.f': '__logf',
    'llvm.nvvm.floor.f': '__floorf',
    'llvm.nvvm.ceil.f': '__ceilf',
    'llvm.nvvm.trunc.f': '__truncf',
    'llvm.nvvm.rint.f': '__rintf',
    'llvm.nvvm.fabs.f': '__fabsf',
}


def llvm_nvvm_sreg(name: str) -> tuple[str, str] | None:
    """``(source register, operation)`` for a derived-sreg intrinsic, or None.

    See :data:`LLVM_NVVM_SREG_FNS`. The caller computes the value into a
    fresh register; this function never returns expression text.
    """
    return LLVM_NVVM_SREG_FNS.get(name)


def llvm_nvvm_instruction(name: str) -> str | None:
    """PTX instruction text for an instruction-valued intrinsic, or None.

    See :data:`LLVM_NVVM_INSTRUCTION_FNS`. Instruction text is a
    *statement*, never a value: the caller must not splice it into an
    operand position.
    """
    return LLVM_NVVM_INSTRUCTION_FNS.get(name)


def llvm_nvvm(name: str) -> str | None:
    """Callable PTX expression for an NVVM intrinsic name, or None.

    Covers the register-valued callable forms (:data:`LLVM_NVVM_FNS`) and
    the dimension-suffixed index families (which resolve to a bare index
    register). The derived-sreg and instruction-valued intrinsics are NOT
    here -- they are not expressions; see :func:`llvm_nvvm_sreg` and
    :func:`llvm_nvvm_instruction`.

    ``None`` means REFUSE, not "emit the name and hope": the caller turns
    it into an exception naming the intrinsic, because a GPU intrinsic
    that silently lowers to the wrong thing is the worst available outcome.
    """
    # An exact function name first, so a dimension-suffixed family prefix
    # can never swallow one of these.
    fn = LLVM_NVVM_FNS.get(name)
    if fn is not None:
        return fn
    for base, idx_base in LLVM_NVVM_INDEX_FAMILIES.items():
        if name.startswith(base) and len(name) == len(base) + 1:
            dim = name[len(base)]
            if dim in 'xyz':
                # The SAME per-dimension register the attribute spelling
                # (``thread_idx.y``) gets -- one table, INDEX_PARAM_NAMES.
                # A family whose base the table does not know returns None
                # here, which the caller turns into a refusal naming the
                # intrinsic.
                return index_var(idx_base, dim)
    return None


def llvm_nvvm_is_intrinsic(name: str) -> bool:
    """True if `name` is an NVVM name this module knows about AT ALL.

    Distinguishes "not an intrinsic" from "an intrinsic we cannot lower",
    which matters because only the second is worth a message that names the
    intrinsic: the first is some other call that the ordinary path already
    reports. The derived-sreg and instruction-valued tables count: both
    are recognised intrinsics whose lowering is context-dependent (a
    computed register, or a statement), not absent ones.
    """
    return (name in LLVM_NVVM_FNS or name in LLVM_NVVM_SREG_FNS
            or name in LLVM_NVVM_INSTRUCTION_FNS or any(
                name.startswith(b) for b in LLVM_NVVM_INDEX_FAMILIES))


#: The PTX type an NVVM intrinsic's declared return type implies. The stdlib
#: passes the return type as the SECOND template argument of
#: ``llvm_intrinsic[...]`` (``std/sys/intrinsics.mojo``:
#: ``type: TrivialRegisterPassable``), so it is available and is honoured
#: rather than assumed.
#:
#: This is a correctness table. The emitter DEFAULTS an unknown expression
#: to ``.f32``, so without this an ``Int32``-returning index intrinsic was
#: declared ``.f32`` and silently routed through a float.
#:
#: Keyed by the SPELLING the stdlib uses in the subscript. An unknown
#: spelling returns None, and the caller then keeps the existing default
#: rather than inventing a type.
LLVM_NVVM_RET_TYPES: dict[str, str] = {
    'Int8': '.b8', 'Int16': '.b16', 'Int32': '.b32', 'Int64': '.b64',
    'UInt8': '.b8', 'UInt16': '.b16', 'UInt32': '.b32', 'UInt64': '.b64',
    'Bool': '.pred',
    'Float16': '.f16', 'Float32': '.f32', 'Float64': '.f64',
    'BFloat16': '.f16',
}


def llvm_nvvm_ret_type(name: str | None) -> str | None:
    """PTX type for the declared return type of an NVVM intrinsic.

    ``name`` is the return type AS SPELLED in the subscript (an ``IdentExpr``
    for a scalar, anything else for a vector). Returns None for anything not
    in the table, which includes every vector spelling -- those need the
    element width, and guessing it is how a ``.f32`` default got in.
    """
    if not name:
        return None
    return LLVM_NVVM_RET_TYPES.get(name)


def is_float_type(ptx: str) -> bool:
    return ptx in _PTX_FLOAT_TYPES


def address_space(llvm_as: int | None) -> str:
    """PTX address-space keyword for an LLVM address-space number.

    Unknown numbers fall back to ``.global``, which is the runtime's own
    default (``mlir.py:71-77`` maps every pointer there). Callers that care
    -- kernel signatures, in particular -- should check
    :data:`ARG_ALLOWED_ADDRESS_SPACES` rather than rely on this.
    """
    return ADDRESS_SPACE.get(llvm_as, '.global')


def intrinsic(name: str) -> str | None:
    """PTX spelling of a math/builtin function, or None if unrecognised."""
    return _MATH_FNS.get(name) or _BUILTIN_FNS.get(name)


def thread_index_register(name: str) -> str | None:
    return THREAD_INDEX_REGISTERS.get(name)


def is_index_var(name: str) -> bool:
    """True if `name` is one of the stdlib's index variable names.

    The base-level question -- "is ``thread_idx`` an index variable at all?"
    -- without a dimension: :func:`index_var` needs one to answer what the
    register IS.
    """
    return name in INDEX_PARAM_NAMES


def index_var(name: str, dim: str) -> str | None:
    """PTX expression for one DIMENSION of an index VARIABLE, or None.

    ``('thread_idx', 'y')`` is the y component -- ``__lidy``, read from
    ``%tid.y`` -- and not the base's x register: while this took no
    dimension, every component of an index variable lowered to the x
    register, which is right for a 1-D kernel and wrong for every axis
    after it. See :data:`INDEX_PARAM_NAMES`.

    Separate from :func:`thread_index_register` on purpose: those are the PTX
    special registers under their own names, while these are the stdlib's
    names rewritten onto the generated index registers.
    """
    dims = INDEX_PARAM_NAMES.get(name)
    if dims is None:
        return None
    return dims.get(dim)


def mem_flag(name: str) -> str | None:
    return MEM_FLAGS.get(name)


# ---------------------------------------------------------------------------
# Statements the device supports
# ---------------------------------------------------------------------------

#: Ops PTX spells differently from C, or supports at all. Kept as a table
#: because the *absence* of an op is as informative as its presence: what is
#: not listed here is not something to guess at on a device.
DEVICE_BINOPS: dict[str, str] = {
    '+': 'add', '-': 'sub', '*': 'mul', '/': 'div', '%': 'rem',
    '&': 'and', '|': 'or', '^': 'xor', '<<': 'shl', '>>': 'shr',
}

#: Comparison operators, unchanged from C -- listed so a caller can CHECK
#: membership rather than assume, and so the set is in one place when PTX
#: diverges (it currently does not).
DEVICE_CMPOPS: dict[str, str] = {
    '<': '<', '>': '>', '<=': '<=', '>=': '>=',
    '==': '==', '!=': '!=',
}


# ---------------------------------------------------------------------------
# PTX preamble
# ---------------------------------------------------------------------------

#: PTX version and target. Every generated kernel needs this.
# Version 7.7 is the latest supported by CUDA 11.7's ptxas.
# Target sm_70 is a reasonable baseline (Volta+) that runs on newer GPUs.
PTX_PREAMBLE = ('.version 7.7\n'
                '.target sm_70\n'
                '.address_size 64\n\n')


#: PTX scalar type spellings for the emitter.
#: Not C types: they name the GPU source language's types.
_PTX_INT_SPELLINGS = ('.b8', '.b16', '.b32', '.b64')
_PTX_FLOAT_SPELLINGS = ('.f16', '.f32', '.f64')


#: Unsupported types for kernel arguments (same as Metal: host containers).
_UNSUPPORTED_TYPES = frozenset({'MojoList *', 'MojoDict *', 'MojoSet *',
                                'MojoBytes *', 'MojoStr *'})


#: Scalar parameter type -> (C storage type, BYTES the PTX declares for it).
#: The byte count is the load-bearing half. PTX scalars are passed by value
#: in registers (``.param .b32`` / ``.b64``), so the host must hand over
#: exactly those bytes. This is the contract between the emitter (which chose
#: the PTX type) and the wrapper (which narrows the value).
_SCALAR_WIDTH = {
    'Int': ('int32_t', 4), 'Int32': ('int32_t', 4), 'UInt32': ('uint32_t', 4),
    'Int64': ('int64_t', 8), 'UInt64': ('uint64_t', 8),
    'Float32': ('float', 4), 'Float16': ('uint16_t', 2),
    'BFloat16': ('uint16_t', 2), 'Bool': ('int8_t', 1),
}