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

Quick test: this file only (the emitter half is instant; the build half is one
`fire.py build` that stops at the device lowering, ~2 s).
"""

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

CONVERSION_MESSAGE = "conversion from 'f8e3m4' to 'f32' is not implemented"
OPERATION_MESSAGE = "operation with a type 'f8e3m4' is not implemented"
INTERNAL_SPELLINGS = ("__mojo_f8e3m4", "resolves to the C type")


def _parse(src: str):
    return gctypes.Parser(gctypes.py_tokenize(src)).parse_module()


def _refusal(emitter, src: str) -> str:
    """The message a device emitter refuses `src` with; fails if it emits."""
    try:
        emitter.emit_kernel(_parse(src)[0])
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


if __name__ == "__main__":
    unittest.main()
