"""NVIDIA part 4: float8 refusals on the device emitters match Modular's wording.

`op_with_unsupported_type_error.mojo` on the NVPTX target. A device kernel
that converts a `Float8_e3m4` to `Float32`, or adds two, must be refused with
the two Modular messages, not with the emitter's internal C typedef name
(`__mojo_f8e3m4`, "resolves to the C type ..."). The refusal is at the USE,
because that is where Modular's rule is; a float8 parameter that no use
refuses is refused as a whole. No device source is emitted for a refused
kernel.

Two halves, as the doc's acceptance asks:

* Emitter API (no compile, no memslot): the PTX emitter's own refusal for the
  conversion and operation shapes, and the plain Float32 kernel still emits
  its `.visible .entry shared_kernel_<hash>`. The MSL emitter is checked for
  the same shapes because both
  device emitters mix in `mojo/backend_gimple/device_float8.py` and must not
  drift.
* Build (`fire.py build --gpu-target nvidia` through `tools/memslot.py --gb 8`):
  a conversion kernel exits non-zero with the Modular message and no Python
  traceback. The build lowers `@gpu` kernels through the emitter its
  `--gpu-target` selects (PTX for `nvidia`, see `module_gen`'s device loop);
  the refusal text is the same for both emitters.
* Exported functions (round 10): the exact Modular file's shapes are
  `@export` non-kernel functions -- a `.cast[.float32]()` store and a
  pointer-to-float8 augmented store. Cross-compiling them
  (`--emit asm --target-accelerator nvidia:sm_90a`) emits exported
  functions as device `.func`s, so each refuses with its own Modular
  message instead of the file being turned away as kernel-free, and a
  good exported function emits its `.func`.
* `compile_info`-named kernels (round 11): the
  `compile_offload_bundle_order.mojo` shape -- a kernel named only by a
  `compile_info[..., target=A100.target]` request. Before, `--emit asm`
  classified it HOST (the request is vendor-specific metadata the
  target-agnostic classifier does not read) and never ran the NVIDIA
  refusals, so a good kernel was turned away as kernel-free and a refused
  one was silently omitted. Now the refusals run first (mangled-name
  order) and a good kernel emits its `.visible .entry`; a thunk-only
  kernel (`enqueue_function[...]`, no `@gpu`) emits its entry on this
  path too, pinned here (part 5 pins it on the sidecar path).
* One PTX preamble per joined module (round 11): several functions under
  `--emit asm` (and in the embedded sidecar) joined with the shared
  `.version`/`.target` preamble emitted once -- a second `.version`
  directive mid-module is not a compilable PTX unit.
* Declared locals (round 12, modular lane a20n357): ``var x = ...`` /
  ``var x: T = ...`` in a device kernel. Before, a `VarDecl` hit the
  emitters' generic "statement VarDecl has no lowering yet" refusal on
  both backends, so the ordinary declared-local kernel shape did not
  lower at all; a plain first assignment to the same name did. Now a
  declared local is a first assignment (annotation-resolved type,
  initializer widened to it on PTX), while tuple unpacking, a local
  shadowing a parameter, a pointer-annotated local, an annotation-less
  uninitialized local and float8 locals/uses refuse with their own
  messages on both emitters.
* Build-path routing (round 12): the same two routings on a
  `--gpu-target nvidia` BUILD (in-process generation, the part-5 shape),
  gated on the target in `module_gen` -- never in the target-agnostic
  classifier, so a Metal build emits neither. A `compile_info[target=...]`
  kernel becomes a sidecar `.entry` (with a launch wrapper when it carries
  a `len: Int`, entry-only without one; an emitter refusal is a build
  error), and an `@export`ed function additionally becomes a device
  `.func` while KEEPING its host C definition (a refusal there falls back
  to host-only: `@export` is ABI visibility, not a device request).

Quick test: this file only (the emitter half is instant; the build half is one
`fire.py build` that stops at the device lowering, ~2 s).
"""

import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from exec_budget import BUILD_TIMEOUT

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import gimple_codegen as gctypes  # noqa: E402
import mojo.backend_gimple.emit_metal as emit_metal  # noqa: E402
import mojo.backend_gimple.emit_nvidia as emit_nvidia  # noqa: E402


CONVERSION_KERNEL = '''def kern(x: Float8_e3m4, out: UnsafePointer[Float32, MutAnyOrigin]):
    out[0] = x
'''

OPERATION_KERNEL = '''def kern(x: Float8_e3m4, out: UnsafePointer[Float32, MutAnyOrigin]):
    out[0] = x + x
'''

# A store into a SCALAR parameter (not a subscript): the other shape
# `_f8_target_ctype` resolves, where the destination is the parameter's own
# C type rather than a pointer's element type.
SCALAR_CONVERSION_KERNEL = '''def kern(x: Float8_e3m4, y: Float32):
    y = x
'''

AUGMENTED_KERNEL = '''def kern(x: Float8_e3m4, out: UnsafePointer[Float32, MutAnyOrigin]):
    x += x
'''

UNUSED_KERNEL = '''def kern(x: Float8_e3m4, out: UnsafePointer[Float32, MutAnyOrigin]):
    out[0] = 1.0
'''

FLOAT32_KERNEL = '''def kern(out: UnsafePointer[Float32, MutAnyOrigin]):
    out[0] = 1.0
'''

# Round 12: declared locals -- inferred, annotated, int-narrowed, widened
# from an int literal, and annotated-but-uninitialized then assigned.
VARDECL_KERNEL = '''def kern(a: UnsafePointer[Float32, MutAnyOrigin], b: UnsafePointer[Float32, MutAnyOrigin], out: UnsafePointer[Float32, MutAnyOrigin]):
    var x = a[0]
    var acc: Float32 = x + b[0]
    var n: Int = 3
    var f: Float32 = 1
    var u: Int
    u = n
    out[0] = acc + f
'''

VARDECL_TUPLE_KERNEL = '''def kern(out: UnsafePointer[Float32, MutAnyOrigin]):
    var x, y = 1.0, 2.0
    out[0] = x
'''

VARDECL_SHADOW_KERNEL = '''def kern(out: UnsafePointer[Float32, MutAnyOrigin]):
    var out2 = 1.0
    var out = out2
    out[0] = out
'''

VARDECL_POINTER_KERNEL = '''def kern(out: UnsafePointer[Float32, MutAnyOrigin]):
    var p: UnsafePointer[Float32, MutAnyOrigin] = out
    p[0] = 1.0
'''

VARDECL_UNANNOTATED_UNINIT_KERNEL = '''def kern(out: UnsafePointer[Float32, MutAnyOrigin]):
    var n
    out[0] = 1.0
'''

VARDECL_F8_CONVERSION_KERNEL = '''def kern(x: Float8_e3m4, out: UnsafePointer[Float32, MutAnyOrigin]):
    var y: Float32 = x
    out[0] = y
'''

VARDECL_F8_TYPED_KERNEL = '''def kern(out: UnsafePointer[Float32, MutAnyOrigin]):
    var y: Float8_e3m4 = 1.0
    out[0] = 1.0
'''

VARDECL_F8_UNANNOTATED_KERNEL = '''def kern(x: Float8_e3m4, out: UnsafePointer[Float32, MutAnyOrigin]):
    var y = x
    out[0] = 1.0
'''

VARDECL_GPU_KERNEL = '''@gpu
def kern(a: UnsafePointer[Float32, MutAnyOrigin], out: UnsafePointer[Float32, MutAnyOrigin], len: Int):
    var x = a[0]
    var acc: Float32 = x + 1.0
    out[0] = acc
'''

# The exact exported shapes in Modular's
# `op_with_unsupported_type_error.mojo`: a `.cast[...]` conversion store
# and an augmented store through a pointer to a float8 scalar. Neither is
# a kernel (`@export`, no `@gpu`, no registrar), so the device emitter
# meets them as `.func`s.
CAST_EXPORTED = '''@export
def cast_from(dst: Pointer[Float32, MutAnyOrigin],
              src: Scalar[.float8_e3m4]) abi("Mojo"):
    dst[0] = src.cast[.float32]()
'''

AUG_EXPORTED = '''@export
def add_from(dst: Pointer[Scalar[.float8_e3m4], MutAnyOrigin],
             src: Scalar[.float8_e3m4]) abi("Mojo"):
    dst[0] += src
'''

# A good exported function: one `.func`, no entry, a real store.
GOOD_EXPORTED = '''@export
def copy_one(dst: Pointer[Float32, MutAnyOrigin], src: Float32) abi("Mojo"):
    dst[0] = src
'''

# Round 11: the `compile_offload_bundle_order.mojo` shape -- kernels named
# only by a `compile_info[..., target=A100.target]` request (no `@gpu`, no
# registrar): one good, two refused by their false-for-NVIDIA asserts.
GOOD_CI_KERNEL = '''from std.compile import compile_info
from max.gpu.host.info import A100


def good_kern(out: UnsafePointer[Float32, MutAnyOrigin]):
    out[0] = 1.0


def main():
    print(compile_info[good_kern, emission_kind="llvm", target=A100.target]())
'''

BAD_CI_KERNELS = '''from std.compile import compile_info
from std.sys.info import is_nvidia_gpu
from max.gpu.host.info import A100


def zebra_kern(out: UnsafePointer[Float32, MutAnyOrigin]):
    comptime assert not is_nvidia_gpu(), "zebra_kern is not supported on NVIDIA GPU"
    out[0] = 1.0


def alpha_kern(out: UnsafePointer[Float32, MutAnyOrigin]):
    comptime assert not is_nvidia_gpu(), "alpha_kern is not supported on NVIDIA GPU"
    out[0] = 1.0


def main():
    print(compile_info[zebra_kern, emission_kind="llvm", target=A100.target]())
    print(compile_info[alpha_kern, emission_kind="llvm", target=A100.target]())
'''

# Reached only through the `enqueue_function[...]` thunk (no `@gpu`): the
# registrar classification part 5 pins on the sidecar path, on `--emit asm`.
THUNK_ONLY_KERNEL = '''from std.gpu.host import DeviceContext


def kern(out: UnsafePointer[Float32, MutAnyOrigin], len: Int):
    out[0] = 1.0


def main():
    var ctx = DeviceContext()
    var buf = ctx.enqueue_create_buffer[DType.float32](1)
    ctx.enqueue_function[kern](buf, 1, grid_dim=1, block_dim=1)
'''

# Two `@gpu` kernels with distinguishable signatures, for entry order.
TWO_GPU_KERNELS = '''@gpu
def kern_a(out: UnsafePointer[Float32, MutAnyOrigin]):
    out[0] = 1.0


@gpu
def kern_b(out: UnsafePointer[Float32, MutAnyOrigin], len: Int):
    out[0] = 2.0
'''

# Round 12: the round-11 `compile_info` shape WITH a `len: Int`, so the
# build path's host launch wrapper can be generated for it.
GOOD_CI_KERNEL_LEN = '''from std.compile import compile_info
from max.gpu.host.info import A100


def good_kern(out: UnsafePointer[Float32, MutAnyOrigin], len: Int):
    out[0] = 1.0


def main():
    print(compile_info[good_kern, emission_kind="llvm", target=A100.target]())
'''

# A parameter-shadowing `VarDecl` body: the device emitter refuses it
# (declared locals otherwise lower since a20n357), so an explicit
# `compile_info[target=A100]` request must refuse the BUILD, not fall back.
CI_VARDECL_KERNEL = '''from std.compile import compile_info
from max.gpu.host.info import A100


def bad_kern(out: UnsafePointer[Float32, MutAnyOrigin], len: Int):
    var out2: Int = 3
    var out: Int = out2
    out[0] = 1.0


def main():
    print(compile_info[bad_kern, emission_kind="llvm", target=A100.target]())
'''

# A direct host call to a no-`len` compile_info kernel: entry-only routing
# records no launch types, so the call is refused at lowering.
CI_NOLEN_DIRECT_CALL = '''from std.compile import compile_info
from max.gpu.host.info import A100


def good_kern(out: UnsafePointer[Float32, MutAnyOrigin]):
    out[0] = 1.0


def main():
    var vals = [0.0]
    good_kern(vals)
    print(compile_info[good_kern, emission_kind="llvm", target=A100.target]())
'''

# A good exported function CALLED from host code: on an NVIDIA build it
# keeps its host C definition (the call binds to it) and additionally
# becomes a device `.func` in the sidecar.
GOOD_EXPORTED_WITH_MAIN = GOOD_EXPORTED + '''

def main():
    var x: Float32 = 0.0
    copy_one(UnsafePointer(to=x), 2.0)
    print(x)
'''

# Kernel-shaped AND exported: the `.entry` wins (as on `--emit asm`), so
# exactly one device emission, never an entry plus a duplicate `.func`.
EXPORTED_KERNEL = '''@gpu
@export
def both_kern(out: UnsafePointer[Float32, MutAnyOrigin], len: Int) abi("Mojo"):
    out[0] = 1.0


def main():
    print(1)
'''

# Round 13 (2026-12-22): return-valued exported device functions. Before,
# both device emitters refused any `return` with a value -- even on a
# `@export` `.func` with a declared scalar return type, where there is no
# compute-kernel void restriction -- so such an export fell back to host-only
# on the NVIDIA build path and refused under `--emit asm`.
RETURN_EXPORTED = '''@export
def add_one(x: Float32) -> Float32:
    return x + 1.0
'''

RETURN_INT_EXPORTED = '''@export
def bump(x: Int) -> Int:
    return x + 1
'''

RETURN_BOOL_EXPORTED = '''@export
def is_pos(x: Float32) -> Bool:
    return x > 0.0
'''

RETURN_POINTER_EXPORTED = '''@export
def identity(p: Pointer[Float32, MutAnyOrigin]) -> Pointer[Float32, MutAnyOrigin]:
    return p
'''

RETURN_LIST_EXPORTED = '''@export
def bad_list(x: Float32) -> List[Float32]:
    return x
'''

RETURN_FLOAT8_EXPORTED = '''@export
def bad_f8(x: Float32) -> Float8_e3m4:
    return x.cast[Float8_e3m4]()
'''

RETURN_VOID_VALUE = '''@export
def bad(x: Float32):
    return x
'''

RETURN_MISSING_VALUE = '''@export
def bad(x: Float32) -> Float32:
    return
'''

RETURN_EXPORTED_WITH_MAIN = RETURN_EXPORTED + '''

def main():
    print(add_one(1.0))
'''

CONVERSION_MESSAGE = "conversion from 'f8e3m4' to 'f32' is not implemented"
OPERATION_MESSAGE = "operation with a type 'f8e3m4' is not implemented"
INTERNAL_SPELLINGS = ("__mojo_f8e3m4", "resolves to the C type")


def _parse(src: str):
    return gctypes.Parser(gctypes.py_tokenize(src)).parse_module()


def _refusal(emitter, src: str, kernel: bool = True) -> str:
    """The message a device emitter refuses `src` with; fails if it emits."""
    try:
        emitter.emit_kernel(_parse(src)[0], kernel=kernel)
    except (emit_nvidia.NvidiaUnsupported, emit_metal.MetalUnsupported) as e:
        return str(e)
    raise AssertionError(f"expected a refusal for:\n{src}")


class TestNvptxEmitterFloat8(unittest.TestCase):
    def test_conversion_to_f32_is_refused_with_modular_wording(self) -> None:
        msg = _refusal(emit_nvidia, CONVERSION_KERNEL)
        self.assertIn(CONVERSION_MESSAGE, msg)
        for bad in INTERNAL_SPELLINGS:
            self.assertNotIn(bad, msg)

    def test_scalar_store_conversion_is_refused_with_modular_wording(self) -> None:
        msg = _refusal(emit_nvidia, SCALAR_CONVERSION_KERNEL)
        self.assertIn(CONVERSION_MESSAGE, msg)
        for bad in INTERNAL_SPELLINGS:
            self.assertNotIn(bad, msg)

    def test_operation_is_refused_with_modular_wording(self) -> None:
        msg = _refusal(emit_nvidia, OPERATION_KERNEL)
        self.assertIn(OPERATION_MESSAGE, msg)
        for bad in INTERNAL_SPELLINGS:
            self.assertNotIn(bad, msg)

    def test_augmented_assignment_is_an_operation(self) -> None:
        self.assertIn(OPERATION_MESSAGE, _refusal(emit_nvidia, AUGMENTED_KERNEL))

    def test_unused_float8_parameter_refuses_the_kernel(self) -> None:
        msg = _refusal(emit_nvidia, UNUSED_KERNEL)
        self.assertIn("'Float8_e3m4'", msg)
        for bad in INTERNAL_SPELLINGS:
            self.assertNotIn(bad, msg)

    def test_exported_cast_converts_with_modular_wording(self) -> None:
        # Round 10: the exact-file `.cast[.float32]()` store. Before, the
        # cast call hit the generic call-shape refusal ("only a bare
        # function call lowers"), naming no conversion at all.
        for kern in (False, True):
            msg = _refusal(emit_nvidia, CAST_EXPORTED, kernel=kern)
            self.assertIn(CONVERSION_MESSAGE, msg, msg=msg)
            for bad in INTERNAL_SPELLINGS:
                self.assertNotIn(bad, msg)

    def test_exported_pointer_augassign_is_an_operation(self) -> None:
        # Round 10: the exact-file augmented store through a
        # pointer-to-float8 parameter. Before, that parameter died in
        # `_param_type` with the internal `__mojo_f8e3m4 *` typedef
        # spelling, ahead of the operation check that names the use.
        msg = _refusal(emit_nvidia, AUG_EXPORTED, kernel=False)
        self.assertIn(OPERATION_MESSAGE, msg)
        for bad in INTERNAL_SPELLINGS:
            self.assertNotIn(bad, msg)

    def test_float32_control_still_emits_ptx(self) -> None:
        ptx = emit_nvidia.emit_kernel(_parse(FLOAT32_KERNEL)[0])
        self.assertRegex(ptx, r"\.visible \.entry shared_kernel_[0-9a-f]{8}\(")
        # A real store: address-space-qualified, through a computed
        # address. (The bare `st.f32 [out]` spelling this asserted before
        # was the invalid-PTX shape CODEGEN_nvidia_sidecar... documents.)
        self.assertIn("st.global.f32", ptx)


class TestMslEmitterFloat8Parity(unittest.TestCase):
    def test_conversion_and_operation_match_the_ptx_wording(self) -> None:
        self.assertIn(CONVERSION_MESSAGE, _refusal(emit_metal, CONVERSION_KERNEL))
        self.assertIn(CONVERSION_MESSAGE, _refusal(emit_metal, SCALAR_CONVERSION_KERNEL))
        self.assertIn(OPERATION_MESSAGE, _refusal(emit_metal, OPERATION_KERNEL))
        self.assertIn(OPERATION_MESSAGE, _refusal(emit_metal, AUGMENTED_KERNEL))

    def test_exported_cast_and_pointer_augassign_match_the_ptx_wording(self) -> None:
        self.assertIn(CONVERSION_MESSAGE,
                      _refusal(emit_metal, CAST_EXPORTED, kernel=False))
        self.assertIn(OPERATION_MESSAGE,
                      _refusal(emit_metal, AUG_EXPORTED, kernel=False))

    def test_float32_control_still_emits_msl(self) -> None:
        msl = emit_metal.emit_kernel(_parse(FLOAT32_KERNEL)[0])
        self.assertIn("kern", msl)


class TestNvidiaBuildRefusesConversion(unittest.TestCase):
    """`fire.py build --gpu-target nvidia` of the conversion kernel.

    `@gpu` makes it a device kernel. Built under the memory ceiling; the build
    stops at the device lowering, so nothing heavy runs.
    """

    SOURCE = '''@gpu
def kern(x: Float8_e3m4, len: Int, out: UnsafePointer[Float32, MutAnyOrigin]):
    out[0] = x

def main():
    print(1)
'''

    def test_build_exits_nonzero_with_modular_message_and_no_traceback(self) -> None:
        (ROOT / ".tmp").mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", suffix=".mojo", delete=False, dir=ROOT / ".tmp"
        ) as f:
            f.write(self.SOURCE)
            path = Path(f.name)
        binary = ROOT / ".tmp" / "gpu-part4-conversion"
        binary.unlink(missing_ok=True)
        try:
            r = subprocess.run(
                [
                    sys.executable, "tools/memslot.py", "--gb", "8",
                    "--label", "gpu-part4-build", "--",
                    sys.executable, "fire.py", "build", "--gpu-target", "nvidia",
                    "-o", str(binary), str(path),
                ],
                cwd=ROOT, capture_output=True, text=True, timeout=BUILD_TIMEOUT,
            )
        finally:
            path.unlink(missing_ok=True)
        combined = r.stdout + r.stderr
        self.assertNotEqual(r.returncode, 0, msg=combined)
        self.assertIn(CONVERSION_MESSAGE, combined, msg=combined)
        self.assertNotIn("Traceback (most recent call last)", combined, msg=combined)
        for bad in INTERNAL_SPELLINGS:
            self.assertNotIn(bad, combined, msg=combined)


def _run_emit_asm(src: str, stem: str):
    """`fire.py build --target-accelerator nvidia:sm_90a --emit asm` of
    `src`, under the 8 GB memslot wrapper."""
    (ROOT / ".tmp").mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", suffix=".mojo", delete=False, dir=ROOT / ".tmp"
    ) as f:
        f.write(src)
        path = Path(f.name)
    try:
        return subprocess.run(
            [
                sys.executable, "tools/memslot.py", "--gb", "8",
                "--label", stem, "--",
                sys.executable, "fire.py", "build",
                "--target-accelerator", "nvidia:sm_90a",
                "--emit", "asm", str(path),
            ],
            cwd=ROOT, capture_output=True, text=True, timeout=BUILD_TIMEOUT,
        )
    finally:
        path.unlink(missing_ok=True)


class TestNvidiaEmitAsmExportedFunctions(unittest.TestCase):
    """`--emit asm --target-accelerator nvidia:sm_90a` of exported functions.

    Round 10. Before: an exported-only file exited 2 with "has no GPU
    kernels to emit" -- classification put `@export` functions in HOST
    and the emitter never saw them, so neither Modular message nor a
    good function's `.func` ever appeared.
    """

    def _emit_asm(self, src: str, stem: str):
        return _run_emit_asm(src, stem)

    def test_exact_file_shape_refuses_with_the_conversion_message(self) -> None:
        r = self._emit_asm(CAST_EXPORTED + "\n" + AUG_EXPORTED, "gpu-part4-exact")
        combined = r.stdout + r.stderr
        self.assertEqual(r.returncode, 2, msg=combined)
        self.assertIn(CONVERSION_MESSAGE, combined, msg=combined)
        self.assertNotIn("has no GPU kernels", combined, msg=combined)
        self.assertNotIn("Traceback (most recent call last)", combined, msg=combined)
        self.assertNotIn(".func cast_from", r.stdout, msg=combined)

    def test_exported_augassign_refuses_with_the_operation_message(self) -> None:
        r = self._emit_asm(AUG_EXPORTED, "gpu-part4-aug")
        combined = r.stdout + r.stderr
        self.assertEqual(r.returncode, 2, msg=combined)
        self.assertIn(OPERATION_MESSAGE, combined, msg=combined)
        self.assertNotIn("Traceback (most recent call last)", combined, msg=combined)

    def test_good_exported_function_emits_a_func_not_an_entry(self) -> None:
        r = self._emit_asm(GOOD_EXPORTED, "gpu-part4-good")
        combined = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, msg=combined)
        self.assertIn(".func copy_one(", r.stdout, msg=combined)
        self.assertNotIn(".entry", r.stdout, msg=combined)
        self.assertIn("st.global.f32", r.stdout, msg=combined)

    def test_return_valued_exported_function_emits_returning_func(self) -> None:
        r = self._emit_asm(RETURN_EXPORTED, "gpu-part4-return")
        combined = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, msg=combined)
        self.assertRegex(
            r.stdout,
            r"\.func \(\.param \.f32 func_retval0\) add_one\(",
            msg=combined)
        self.assertIn("st.param.f32 [func_retval0],", r.stdout, msg=combined)
        self.assertNotIn(".entry", r.stdout, msg=combined)
        self.assertNotIn("Traceback (most recent call last)", combined,
                         msg=combined)


class TestNvidiaEmitAsmCompileInfoRouting(unittest.TestCase):
    """`--emit asm` of `compile_info[target=A100]`-named kernels (round 11).

    Before: classification put these kernels in HOST (a `compile_info`
    NVIDIA request is vendor-specific metadata the target-agnostic
    classifier does not read) and this path never ran the NVIDIA
    refusals -- a good kernel exited 2 with "has no GPU kernels or
    exported functions to emit", and refused kernels were silently
    omitted with the same message, their `constraint failed` lines never
    printed.
    """

    def test_good_compile_info_kernel_emits_an_entry(self) -> None:
        r = _run_emit_asm(GOOD_CI_KERNEL, "gpu-part4-ci-good")
        combined = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, msg=combined)
        self.assertRegex(r.stdout, r"\.visible \.entry shared_kernel_[0-9a-f]{8}\(")
        self.assertEqual(r.stdout.count(".version 7.7"), 1, msg=combined)
        self.assertNotIn(".func", r.stdout, msg=combined)

    def test_refused_compile_info_kernels_diagnose_in_mangled_order(self) -> None:
        r = _run_emit_asm(BAD_CI_KERNELS, "gpu-part4-ci-bad")
        combined = r.stdout + r.stderr
        self.assertEqual(r.returncode, 2, msg=combined)
        refusals = [ln for ln in r.stderr.splitlines()
                    if "constraint failed:" in ln]
        self.assertEqual(refusals, [
            "constraint failed: alpha_kern is not supported on NVIDIA GPU",
            "constraint failed: zebra_kern is not supported on NVIDIA GPU",
        ], msg=combined)
        self.assertNotIn("has no GPU kernels", combined, msg=combined)
        self.assertNotIn(".visible .entry", r.stdout, msg=combined)
        self.assertNotIn("Traceback (most recent call last)", combined, msg=combined)

    def test_thunk_only_kernel_emits_an_entry_on_emit_asm(self) -> None:
        r = _run_emit_asm(THUNK_ONLY_KERNEL, "gpu-part4-thunk")
        combined = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, msg=combined)
        self.assertRegex(r.stdout, r"\.visible \.entry shared_kernel_[0-9a-f]{8}\(")
        self.assertEqual(r.stdout.count(".version 7.7"), 1, msg=combined)

    def test_two_kernels_share_one_preamble_in_declaration_order(self) -> None:
        r = _run_emit_asm(TWO_GPU_KERNELS, "gpu-part4-two-preamble")
        combined = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, msg=combined)
        self.assertEqual(r.stdout.count(".version 7.7"), 1, msg=combined)
        self.assertEqual(r.stdout.count(".target sm_"), 1, msg=combined)
        params = re.findall(
            r"\.visible \.entry shared_kernel_[0-9a-f]{8}\(([^)]*)\)", r.stdout)
        self.assertEqual(params, [
            ".param .u64 out",
            ".param .u64 out, .param .b32 len",
        ], msg=combined)


def _generate_build(src: str, target: str) -> str:
    """The generated C of a `--gpu-target <target>` BUILD of `src`
    (in-process, part 5's shape; `do_imports=False` keeps it to this
    module, whose routing is what is pinned)."""
    return gctypes.compile_to_gimple(
        src, do_imports=False, filename="<part4-build>.mojo",
        auto_gpu=False, gpu_target=target)


def _joined_literals(c: str) -> str:
    """The generated C with adjacent string-literal boundaries removed
    (the PTX payload is chunked into adjacent literals)."""
    return re.sub(r'"\s*\n\s*"', '', c)


def _kernel_count(c: str):
    m = re.search(r"_mojo_gpu_kernel_count\(void\)\s*\{ return (\d+); \}", c)
    return m.group(1) if m else None


class TestNvidiaBuildPathRouting(unittest.TestCase):
    """`--gpu-target nvidia` BUILD routing (round 12).

    Before: both shapes classified HOST on the build path -- a
    `compile_info[target=A100]` kernel and an `@export`ed function each
    emitted only as host C (entries/funcs measured empty), so the build's
    sidecar never held them even though `--emit asm` routed both. The
    routing is gated on the nvidia target in `module_gen`, NOT folded
    into `classify_functions`: the Metal pins below are the wrong-target
    hazard round 11 recorded, kept byte-for-byte host-only.
    """

    def test_compile_info_kernel_with_len_emits_entry_and_wrapper(self) -> None:
        c = _generate_build(GOOD_CI_KERNEL_LEN, 'nvidia')
        j = _joined_literals(c)
        entries = re.findall(r"\.visible \.entry (\w+)\(", j)
        self.assertEqual(len(entries), 1, msg=j[:2000])
        self.assertRegex(entries[0], r"\Ashared_kernel_[0-9a-f]{8}\Z")
        self.assertEqual(re.findall(r'_mg_run\("(\w+)"', j), entries)
        self.assertIn("void _mg_launch_good_kern(float * out, int32_t len) {", c)
        self.assertEqual(_kernel_count(c), "1")

    def test_compile_info_kernel_without_len_emits_entry_only(self) -> None:
        # Round 11's exact no-`len` shape: `compile_info` is a compile
        # request, so the entry lands in the sidecar without a host launch
        # wrapper (which is all the `len` contract gates).
        c = _generate_build(GOOD_CI_KERNEL, 'nvidia')
        j = _joined_literals(c)
        entries = re.findall(r"\.visible \.entry (\w+)\(", j)
        self.assertEqual(len(entries), 1, msg=j[:2000])
        self.assertRegex(entries[0], r"\Ashared_kernel_[0-9a-f]{8}\Z")
        self.assertNotIn("_mg_launch_good_kern", c)
        self.assertEqual(re.findall(r'_mg_run\("(\w+)"', j), [])
        self.assertEqual(_kernel_count(c), "1")

    def test_compile_info_kernel_stays_host_on_a_metal_build(self) -> None:
        # The round-11 hazard, pinned on the build path: an A100-named
        # kernel must not become MSL because a build selected Metal.
        c = _generate_build(GOOD_CI_KERNEL_LEN, 'metal')
        j = _joined_literals(c)
        self.assertEqual(re.findall(r"\.visible \.entry (\w+)\(", j), [])
        self.assertEqual(re.findall(r'_mg_run\("(\w+)"', j), [])
        self.assertNotIn("_mg_launch_good_kern", c)
        self.assertEqual(_kernel_count(c), "0")

    def test_refused_compile_info_kernels_diagnose_before_routing(self) -> None:
        # The no-param refused pair: the `constraint failed` pre-pass runs
        # before any routing/metadata, so the build refuses with those
        # lines -- not a `len` LaunchError for the same kernels.
        with self.assertRaises(RuntimeError) as cm:
            _generate_build(BAD_CI_KERNELS, 'nvidia')
        self.assertEqual(str(cm.exception).splitlines(), [
            "constraint failed: alpha_kern is not supported on NVIDIA GPU",
            "constraint failed: zebra_kern is not supported on NVIDIA GPU",
        ])

    def test_compile_info_emitter_refusal_is_a_build_error(self) -> None:
        with self.assertRaises(RuntimeError) as cm:
            _generate_build(CI_VARDECL_KERNEL, 'nvidia')
        self.assertIn("did not lower to PTX", str(cm.exception))
        self.assertIn("shadows a kernel parameter", str(cm.exception))

    def test_direct_call_to_a_no_len_compile_info_kernel_is_refused(self) -> None:
        with self.assertRaises(RuntimeError) as cm:
            _generate_build(CI_NOLEN_DIRECT_CALL, 'nvidia')
        self.assertIn("no recorded parameter types", str(cm.exception))

    def test_return_valued_exported_gets_a_func_and_keeps_host_definition(self) -> None:
        c = _generate_build(RETURN_EXPORTED_WITH_MAIN, 'nvidia')
        j = _joined_literals(c)
        self.assertRegex(
            j, r"\.func \(\.param \.f32 func_retval0\) add_one\(")
        self.assertIn("st.param.f32 [func_retval0],", j)
        self.assertIn("float add_one (float x)", c)
        self.assertEqual(_kernel_count(c), "0")

    def test_good_exported_gets_a_func_and_keeps_its_host_definition(self) -> None:
        c = _generate_build(GOOD_EXPORTED_WITH_MAIN, 'nvidia')
        j = _joined_literals(c)
        self.assertIn(".func copy_one(", j)
        self.assertIn("st.global.f32", j)
        self.assertNotIn(".visible .entry", j)
        # The host C definition (measured spelling) and a plain host call:
        # the `.func` is additional, the C symbol is still defined.
        self.assertIn("void copy_one (float * dst, float src)", c)
        self.assertNotIn("_mg_launch_copy_one", c)
        self.assertEqual(_kernel_count(c), "0")
        # Metal: unchanged -- host C only, no device text at all.
        cm = _generate_build(GOOD_EXPORTED_WITH_MAIN, 'metal')
        self.assertNotIn(".func copy_one(", _joined_literals(cm))
        self.assertIn("void copy_one (float * dst, float src)", cm)

    def test_cast_exported_falls_back_to_host_only_on_nvidia_build(self) -> None:
        # The exact-file conversion shape does not lower as a device
        # `.func`; `@export` is ABI visibility, not a device request, so
        # the build keeps the host C instead of refusing (contrast the
        # `@gpu` conversion kernel's build refusal above, and `--emit
        # asm`'s refusal, where there is no host definition to keep).
        c = _generate_build(CAST_EXPORTED + "\n\ndef main():\n    print(1)\n",
                            'nvidia')
        j = _joined_literals(c)
        self.assertNotIn(".func cast_from(", j)
        self.assertNotIn(".visible .entry", j)
        self.assertIn("cast_from", c)

    def test_kernel_shaped_export_emits_only_its_entry(self) -> None:
        c = _generate_build(EXPORTED_KERNEL, 'nvidia')
        j = _joined_literals(c)
        entries = re.findall(r"\.visible \.entry (\w+)\(", j)
        self.assertEqual(len(entries), 1, msg=j[:2000])
        self.assertNotIn(".func both_kern(", j)
        self.assertEqual(re.findall(r'_mg_run\("(\w+)"', j), entries)
        self.assertEqual(_kernel_count(c), "1")


class TestJoinModulePreambleOnce(unittest.TestCase):
    """`device_glue_common.join_module` emits the shared preamble once
    (round 11). This is the join the embedded sidecar uses for both
    backends, so the pin covers PTX and MSL here rather than through a
    generated sidecar."""

    def test_ptx_parts_join_with_one_version_and_target(self) -> None:
        import mojo.backend_gimple.device_glue_common as glue_common
        import mojo.backend_gimple.device_glue_nvidia as glue_nvidia

        a = emit_nvidia.emit_kernel(_parse(FLOAT32_KERNEL)[0])
        b = emit_nvidia.emit_kernel(_parse(
            'def kern_b(out: UnsafePointer[Float32, MutAnyOrigin], len: Int):\n'
            '    out[0] = 2.0\n')[0])
        joined = glue_common.join_module([a, b])
        self.assertEqual(joined.count(".version 7.7"), 1)
        self.assertEqual(joined.count(".target sm_70"), 1)
        self.assertEqual(len(re.findall(r"\.visible \.entry ", joined)), 2)
        # The PTX spelling is the same join under its own name.
        self.assertEqual(glue_nvidia.ptx_module([a, b]), joined)
        # One part joins byte-identically (single-kernel output unchanged).
        self.assertEqual(glue_common.join_module([a]), a)

    def test_msl_parts_join_with_one_include(self) -> None:
        import mojo.backend_gimple.device_glue_common as glue_common

        a = emit_metal.emit_kernel(_parse(FLOAT32_KERNEL)[0])
        b = emit_metal.emit_kernel(_parse(
            'def kern_b(out: UnsafePointer[Float32, MutAnyOrigin], len: Int):\n'
            '    out[0] = 2.0\n')[0])
        joined = glue_common.join_module([a, b])
        self.assertEqual(joined.count("#include <metal_stdlib>"), 1)
        self.assertEqual(joined.count("kernel void"), 2)

    def test_differing_preambles_are_kept_verbatim(self) -> None:
        import mojo.backend_gimple.device_glue_common as glue_common

        a = ".version 7.7\n.target sm_70\n\nA"
        b = ".version 8.0\n.target sm_80\n\nB"
        self.assertEqual(glue_common.join_module([a, b]), a + "\n\n" + b)
        # No leading block (no blank line early): plain concatenation.
        self.assertEqual(glue_common.join_module(["a b", "c d"]), "a b\n\nc d")
        self.assertEqual(glue_common.join_module([]), "")


class TestDeviceEmitterVarDecl(unittest.TestCase):
    """Declared locals (`VarDecl`) on both device emitters (round 12).

    Before: both emitters refused every `VarDecl` with the generic
    "statement VarDecl has no PTX/MSL lowering yet", while the same body
    spelled with plain first assignments lowered -- so the ordinary
    `var acc = a[tid] + b[tid]` kernel shape was refused for its spelling
    alone. Now a declared local lowers as a first assignment: inferred
    type from the initializer, annotated type through the parameter
    scalar rules (Int -> .b32/int, Float32 -> .f32/float), the PTX
    initializer widened to the annotated type, and an annotated local
    with no initializer bound and assigned later.
    """

    def test_ptx_declared_locals_bind_and_move(self) -> None:
        ptx = emit_nvidia.emit_kernel(_parse(VARDECL_KERNEL)[0])
        for decl in (".reg .f32 x;", ".reg .f32 acc;", ".reg .b32 n;",
                     ".reg .f32 f;", ".reg .b32 u;"):
            self.assertIn(decl, ptx, msg=ptx)
            self.assertEqual(ptx.count(decl), 1, msg=ptx)
        self.assertIn("mov.f32 x,", ptx, msg=ptx)
        self.assertIn("mov.f32 acc,", ptx, msg=ptx)
        self.assertIn("mov.b32 n, 3;", ptx, msg=ptx)
        # `var f: Float32 = 1`: the int literal is widened to the
        # annotated type, not moved into the .f32 register as-is.
        self.assertIn("cvt.f32.s32", ptx, msg=ptx)
        self.assertIn("mov.f32 f,", ptx, msg=ptx)
        # `var u: Int` binds without a move; the later assignment is the
        # only write to it.
        self.assertEqual(ptx.count("mov.b32 u,"), 1, msg=ptx)
        self.assertIn("st.global.f32", ptx, msg=ptx)

    def test_msl_declared_locals_bind_and_assign(self) -> None:
        msl = emit_metal.emit_kernel(_parse(VARDECL_KERNEL)[0])
        for decl in ("float x;", "float acc;", "int n;", "float f;", "int u;"):
            self.assertIn(decl, msl, msg=msl)
            self.assertEqual(msl.count(decl), 1, msg=msl)
        self.assertIn("x = a[0];", msl, msg=msl)
        self.assertIn("acc = (x + b[0]);", msl, msg=msl)
        self.assertIn("n = 3;", msl, msg=msl)
        self.assertIn("u = n;", msl, msg=msl)

    def test_guarded_shapes_refuse_on_both_emitters(self) -> None:
        cases = [
            (VARDECL_TUPLE_KERNEL, "tuple unpacking"),
            (VARDECL_SHADOW_KERNEL, "shadows a kernel parameter"),
            (VARDECL_POINTER_KERNEL, "a pointer"),
            (VARDECL_UNANNOTATED_UNINIT_KERNEL, "no initializer"),
        ]
        for src, needle in cases:
            for em in (emit_nvidia, emit_metal):
                with self.subTest(emitter=em.__name__, needle=needle):
                    self.assertIn(needle, _refusal(em, src))

    def test_float8_local_shapes_refuse_with_modular_wording(self) -> None:
        for em in (emit_nvidia, emit_metal):
            with self.subTest(emitter=em.__name__):
                # Annotated Float32 local from a float8 parameter: the
                # conversion refuses with Modular's own message.
                msg = _refusal(em, VARDECL_F8_CONVERSION_KERNEL)
                self.assertIn(CONVERSION_MESSAGE, msg, msg=msg)
                # A float8-ANNOTATED local has no device storage type.
                msg = _refusal(em, VARDECL_F8_TYPED_KERNEL)
                self.assertIn("local 'y' is 'Float8_e3m4'", msg, msg=msg)
                self.assertIn("has no storage type for it", msg, msg=msg)
                # An unannotated local from a float8 parameter refuses as
                # a conversion, exactly as a plain first assignment to a
                # fresh local does.
                msg = _refusal(em, VARDECL_F8_UNANNOTATED_KERNEL)
                self.assertIn("conversion from 'f8e3m4'", msg, msg=msg)
                for bad in INTERNAL_SPELLINGS:
                    self.assertNotIn(bad, msg, msg=msg)


class TestDeviceEmitterReturnValues(unittest.TestCase):
    """Device `.func` scalar returns on both emitters (round 13).

    A non-kernel device function's declared return type is part of its
    signature and a `return value` stores/hands that value back; an entry
    kernel still returns void and refuses a value return.
    """

    def test_ptx_returning_device_func_signature_and_store(self) -> None:
        ptx = emit_nvidia.emit_kernel(_parse(RETURN_EXPORTED)[0], kernel=False)
        self.assertRegex(
            ptx, r"\.func \(\.param \.f32 func_retval0\) add_one\(")
        self.assertIn("add.f32", ptx, msg=ptx)
        self.assertIn("st.param.f32 [func_retval0],", ptx, msg=ptx)
        self.assertIn("ret;", ptx, msg=ptx)
        self.assertNotIn(".entry", ptx, msg=ptx)

    def test_msl_returning_device_func_signature_and_return(self) -> None:
        msl = emit_metal.emit_kernel(_parse(RETURN_EXPORTED)[0], kernel=False)
        self.assertIn("float add_one(", msl, msg=msl)
        self.assertIn("return (x + 1.0);", msl, msg=msl)
        self.assertNotIn("void add_one", msl, msg=msl)

    def test_ptx_scalar_return_widths_and_bool_predicate(self) -> None:
        ptx_i = emit_nvidia.emit_kernel(
            _parse(RETURN_INT_EXPORTED)[0], kernel=False)
        self.assertRegex(
            ptx_i, r"\.func \(\.param \.b32 func_retval0\) bump\(")
        self.assertIn("st.param.b32 [func_retval0],", ptx_i, msg=ptx_i)
        ptx_b = emit_nvidia.emit_kernel(
            _parse(RETURN_BOOL_EXPORTED)[0], kernel=False)
        self.assertIn("selp.b32", ptx_b, msg=ptx_b)
        self.assertIn("st.param.b8 [func_retval0],", ptx_b, msg=ptx_b)
        self.assertIn("ret;", ptx_b, msg=ptx_b)

    def test_msl_scalar_return_type_is_honoured(self) -> None:
        msl_i = emit_metal.emit_kernel(
            _parse(RETURN_INT_EXPORTED)[0], kernel=False)
        self.assertIn("int bump(", msl_i, msg=msl_i)
        msl_b = emit_metal.emit_kernel(
            _parse(RETURN_BOOL_EXPORTED)[0], kernel=False)
        self.assertIn("bool is_pos(", msl_b, msg=msl_b)
        self.assertIn("return (x > 0.0);", msl_b, msg=msl_b)

    def test_kernel_value_return_still_refused_with_kernel_wording(self) -> None:
        for em in (emit_nvidia, emit_metal):
            msg = _refusal(em, RETURN_EXPORTED, kernel=True)
            self.assertIn("a compute kernel returns void", msg, msg=msg)
            self.assertIn("return has a value", msg, msg=msg)

    def test_pointer_or_host_or_float8_returns_refuse_on_both_emitters(self) -> None:
        for em in (emit_nvidia, emit_metal):
            msg = _refusal(em, RETURN_POINTER_EXPORTED, kernel=False)
            self.assertIn("return type 'Pointer[Float32,MutAnyOrigin]'", msg, msg=msg)
            self.assertIn('is a pointer', msg, msg=msg)
            msg = _refusal(em, RETURN_LIST_EXPORTED, kernel=False)
            self.assertIn("return type 'List[Float32]'", msg, msg=msg)
            self.assertIn('is a heap object', msg, msg=msg)
            msg = _refusal(em, RETURN_FLOAT8_EXPORTED, kernel=False)
            self.assertIn("return type 'Float8_e3m4' is a float8 value", msg, msg=msg)
            for bad in INTERNAL_SPELLINGS:
                self.assertNotIn(bad, msg, msg=msg)

    def test_void_or_missing_return_values_refuse_on_both_emitters(self) -> None:
        for em in (emit_nvidia, emit_metal):
            msg = _refusal(em, RETURN_VOID_VALUE, kernel=False)
            self.assertIn("returns void", msg, msg=msg)
            self.assertIn("return has a value", msg, msg=msg)
            msg = _refusal(em, RETURN_MISSING_VALUE, kernel=False)
            self.assertIn("return has no value", msg, msg=msg)


class TestNvidiaEmitAsmVarDecl(unittest.TestCase):
    """`--emit asm` of a `@gpu` kernel with declared locals (round 12)."""

    def test_vardecl_kernel_emits_an_entry(self) -> None:
        r = _run_emit_asm(VARDECL_GPU_KERNEL, "gpu-part4-vardecl")
        combined = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, msg=combined)
        self.assertRegex(r.stdout, r"\.visible \.entry shared_kernel_[0-9a-f]{8}\(")
        self.assertIn(".reg .f32 x;", r.stdout, msg=combined)
        self.assertIn(".reg .f32 acc;", r.stdout, msg=combined)
        self.assertIn("mov.f32 acc,", r.stdout, msg=combined)
        self.assertNotIn("Traceback (most recent call last)", combined, msg=combined)


if __name__ == "__main__":
    unittest.main()
