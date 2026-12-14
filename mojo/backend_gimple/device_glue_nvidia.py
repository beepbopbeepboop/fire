"""The NVIDIA device sidecar: PTX into a C string, plus the host dispatch shims.

Seam 3 of ``doc/GPU_OFFLOAD_PLAN.html``. The device emitter
(``emit_nvidia.py``) produces PTX; this turns that PTX into something the
already-generated C can call, and it does so **inside the same .ci file**.

That single fact is the whole design. The alternative -- emit a second
artifact and run ``ptxas`` / ``nvlink`` over it -- buys a precompiled binary
and pays for it with build wiring, a second file to ship, and a cache key
that has to be invalidated per GPU architecture. The CUDA driver compiles
the same text at load time, for whatever GPU is actually present, for the
cost of one ``cuModuleLoadData``. This generalises the Metal trick
(``test_llm/kernels.metal.inc``) from a hand-maintained file to compiler
output.

**Everything emitted here is pure C, and that is a hard constraint rather
than a preference.** The generated ``.ci`` is compiled with
``gcc -fgimple -x c`` (``jit/arm64.py``), and gimple is a C front end:
CUDA driver API calls go through a small C API implemented in the runtime
(``runtime/fire_cuda.h`` / ``fire_cuda.c``), exactly as every other
runtime capability in this tree already does, and this module emits only
calls into it.

The host marshalling that is common to every device backend (the parameter
contract, the launch wrappers, the list pack/unpack helpers, the sidecar
skeleton) lives in ``device_glue_common``. This module is the CUDA
description of it: the PTX payload, the ``mojo_cuda_*`` runtime names, and
the grid table. Public names here are re-exports, so callers are unchanged.
"""

from __future__ import annotations

from mojo.backend_gimple.device_glue_common import (  # noqa: F401 -- re-exported
    LaunchArg,
    LaunchError,
    SidecarBackend,
    _C_ESCAPES,
    _ELEM_CTYPE,
    _IMMUTABLE_ORIGINS,
    _POINTER_ANNOTATIONS,
    _PACK_TEMPLATE,
    _SCALAR_WIDTH,
    _UNPACK_TEMPLATE,
    _c_helper_name,
    _c_unpack_name,
    buffer_is_writable,
    c_string_literal,
    c_suffix,
    element_count_index,
    join_module,
    launch_arg_types,
    list_marshalling_definitions,
    list_marshalling_prototypes,
    ptx_kernel_linkage_name,
)
from mojo.backend_gimple.device_glue_common import (
    emit_launch_wrappers as _emit_launch_wrappers,
    emit_sidecar as _emit_sidecar,
    empty_sidecar as _empty_sidecar,
    introspection_prototypes as nvidia_emit_introspection_prototypes,
    launch_prototypes as nvidia_emit_launch_prototypes,
)

#: What the CUDA backend says about itself to the shared sidecar skeleton.
CUDA = SidecarBackend(
    kind='PTX',
    runtime='mojo_cuda',
    artifact='.cubin',
    device='CUDA',
    dims=('block_size', 'grid_size'),
)

#: Per-kernel grid override, {kernel_name: (block_size, grid_size)} as C
#: expressions. Empty unless the synthesiser populates it, so every existing
#: kernel keeps the inferred 0,0 grid and its generated C is unchanged.
_GRID: dict = {}


def emit_launch_wrappers(kernels: dict, grids: dict | None = None) -> str:
    """The per-kernel host wrappers, using this backend's grid table.

    `grids` is accepted for the historical signature. The grid this backend
    consults is `_GRID`, which `nvidia_emit_device_sidecar` fills from its own
    `grids` argument; that is the path the module takes.
    """
    return _emit_launch_wrappers(kernels, _GRID,
                                 linkage_name=ptx_kernel_linkage_name)


def ptx_module(parts: list[str]) -> str:
    """The accumulated PTX as one compilable translation unit."""
    return join_module(parts)


def nvidia_emit_device_sidecar(parts: list[str], kernel_names: list[str],
                               kernels: dict | None = None,
                               module_name: str = '',
                               grids: dict | None = None) -> str:
    """The whole CUDA device sidecar as C text, ready to append to the module.

    `parts` and `kernel_names` are in the SAME order -- `module_gen` builds
    both in one pass over the functions -- so they pair positionally rather
    than by re-parsing the PTX to recover which kernel is which.
    """
    return _emit_sidecar(CUDA, parts, kernel_names, kernels, module_name,
                         grids, _GRID,
                         linkage_name=ptx_kernel_linkage_name)


#: The introspection entry points, for a module with NO device code at all.
EMPTY_SIDECAR = _empty_sidecar('device_glue_nvidia')
