"""Structural PTX tests for the NVIDIA device emitter (`emit_nvidia`).

Regression suite for the NVIDIA-sidecar PTX-validity fix (the emitter was
wired into the build, but what it emitted was not loadable PTX):

* pointer parameters declared `.param .global .f32 * in0` -- not `.param`
  syntax at all (`ptxas` rejects the module);
* indexing emitted as raw text (`add.f32 %r1, in0[tid], in1[tid]`,
  `st.f32 [output], %r1`) with no loads, no stores, no address arithmetic;
* temporaries `%r0`/`%r1` used with no `.reg` declaration, scalar locals
  declared `.local` (local memory) instead of registers;
* the guard lowering to `@!%r0 bra Lelse0` with no declared predicate
  register, and integer `setp`/`add` spelled with `.b32` modifiers PTX
  does not accept there;
* a scalar `len: Int` declared `.param .b64` while the host wrapper
  narrows `Int` to the 4 bytes in `device_glue_nvidia._SCALAR_WIDTH`.

This host has no `ptxas`, so validity is pinned structurally: every
register used is declared, every branch target is defined, parameters are
materialised with `ld.param`, buffers are reached with `ld.global` /
`st.global` through computed addresses, and the declared scalar widths
equal the byte counts the host contract hands over.

Quick test: this file only (pure emitter calls; no compile).
"""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import gimple_codegen as gctypes  # noqa: E402
import mojo.backend_gimple.device_glue_nvidia as dglue_nv  # noqa: E402
import mojo.backend_gimple.emit_nvidia as emit_nvidia  # noqa: E402


VEC_ADD = '''
@gpu
def vec_add(in0: UnsafePointer[Float32, MutAnyOrigin],
            in1: UnsafePointer[Float32, MutAnyOrigin],
            output: UnsafePointer[Float32, MutAnyOrigin], len: Int):
    tid = global_idx.x
    if tid >= len:
        return
    output[tid] = in0[tid] + in1[tid]
'''

FOR_LOOP = '''
@gpu
def kern(out: UnsafePointer[Float32, MutAnyOrigin], n: Int):
    acc = 0.0
    for i in range(n):
        if i == 3:
            continue
        acc += 1.0
        if acc > 100.0:
            break
    out[0] = acc
'''

TERNARY = '''
@gpu
def kern(out: UnsafePointer[Float32, MutAnyOrigin], x: Float32):
    y = x if x >= 0.0 else -x
    out[0] = y
'''

INT64_LEN = '''
@gpu
def kern(out: UnsafePointer[Float32, MutAnyOrigin], n: Int64):
    tid = global_idx.x
    if tid >= n:
        return
    out[tid] = 1.0
'''

WHILE_AUG = '''
@gpu
def kern(out: UnsafePointer[Float32, MutAnyOrigin], n: Int):
    i = 0
    while i < n:
        out[i] += 2.0
        i += 1
    out[0] = 3.0
'''

ALL_KERNELS = (VEC_ADD, FOR_LOOP, TERNARY, INT64_LEN, WHILE_AUG)

_WIDTH_BYTES = {'.b8': 1, '.b16': 2, '.b32': 4, '.b64': 8,
                '.f16': 2, '.f32': 4, '.f64': 8}


def _parse(src: str):
    return gctypes.Parser(gctypes.py_tokenize(src)).parse_module()


def _emit(src: str) -> str:
    return emit_nvidia.emit_kernel(_parse(src)[0])


class PtxStructureMixin:
    """Invariants every emitted kernel must hold, checked per construct."""

    def assert_structurally_valid(self, ptx: str) -> None:
        # Every temporary register used (including in its own declaration
        # line) is declared with `.reg` before the body.
        declared = set(re.findall(r'\.reg\s+\.\w+\s+(%r\d+);', ptx))
        used = set(re.findall(r'%r\d+', ptx))
        self.assertLessEqual(
            used, declared,
            f'undeclared registers in PTX:\n{sorted(used - declared)}\n{ptx}')
        # Every branch target is defined by a label in the same body.
        targets = set(re.findall(r'bra\s+(\w+);', ptx))
        defs = set(re.findall(r'(?m)^\s*(\w+):\s*$', ptx))
        self.assertLessEqual(
            targets, defs,
            f'undefined branch targets {sorted(targets - defs)}:\n{ptx}')
        # No raw source-level subscript text reaches the output.
        self.assertIsNone(re.search(r'\b\w+\[tid\]', ptx), ptx)
        # Parameters are read through ld.param, never used as operands.
        for param in re.findall(r'\.param\s+\.\w+\s+(?:\.\w+\s+)?(\w+)', ptx):
            self.assertNotRegex(
                ptx, rf'(?<![\w.\[]) {re.escape(param)}(?![\w])',
                f'parameter {param!r} used as an operand:\n{ptx}')


class TestParamDeclarations(unittest.TestCase):
    def test_pointer_params_are_global_u64(self) -> None:
        ptx = _emit(VEC_ADD)
        for name in ('in0', 'in1', 'output'):
            # Correct PTX syntax: kernel pointer parameters are .param .u64
            # (not .param .global .u64 which ptxas rejects with "Multiple state spaces")
            self.assertIn(f'.param .u64 {name}', ptx)
        # The pre-fix spelling: a typed pointer in a `.param` declaration.
        self.assertNotIn('.f32 *', ptx)
        self.assertNotIn('.param .global .f32', ptx)
        self.assertNotIn('.param .global .u64', ptx)

    def test_parameters_are_materialised_with_ld_param(self) -> None:
        ptx = _emit(VEC_ADD)
        self.assertIn('ld.param.u64', ptx)
        self.assertIn('ld.param.b32', ptx)


MIXED_ORDER_KERNEL = '''
@gpu
def kern(len: Int, x: Float32, out: UnsafePointer[Float32, MutAnyOrigin]):
    out[0] = x
'''


def _entry_params(ptx: str) -> list[str]:
    """The parameter names of the `.entry` line, in declaration order."""
    m = re.search(r'\.entry\s+\w+\((.*?)\)\s*$', ptx, re.MULTILINE)
    assert m is not None, f'no .entry signature in:\n{ptx}'
    return [p.split()[-1] for p in m.group(1).split(',') if p.strip()]


class TestLaunchAbi(unittest.TestCase):
    """The `.entry` signature is exactly the argument list the host passes.

    `device_glue_nvidia._mg_run` marshals every buffer, then every scalar, in
    declaration order, and passes nothing else. The index variables are
    registers initialised in the prologue, never kernel parameters.
    """

    def test_index_variables_are_not_kernel_parameters(self) -> None:
        ptx = _emit(VEC_ADD)
        self.assertEqual(_entry_params(ptx),
                         ['in0', 'in1', 'output', 'len'], ptx)
        for name in ('__gid', '__bid', '__lid', '__grid', '__block'):
            self.assertNotIn(f'.param .b32 {name}', ptx)

    def test_buffers_precede_scalars_in_the_signature(self) -> None:
        # The source declares the scalar first; the host still passes the
        # buffer first, so the signature must put it first too.
        ptx = _emit(MIXED_ORDER_KERNEL)
        self.assertEqual(_entry_params(ptx), ['out', 'len', 'x'], ptx)

    def test_index_registers_are_read_from_special_registers(self) -> None:
        ptx = _emit(VEC_ADD)
        for line in ('mov.u32 __lid, %tid.x;',
                     'mov.u32 __bid, %ctaid.x;',
                     'mov.u32 __grid, %nctaid.x;',
                     'mov.u32 __block, %ntid.x;',
                     'mov.u32 %tmp_ctaid, %ctaid.x;',
                     'mov.u32 %tmp_ntid, %ntid.x;',
                     'mov.u32 %tmp_tid, %tid.x;',
                     'mad.lo.u32 __gid, %tmp_ctaid, %tmp_ntid, %tmp_tid;'):
            self.assertIn(line, ptx)
        for name in ('__gid', '__lid', '__bid', '__grid', '__block', '%tmp_ctaid', '%tmp_ntid', '%tmp_tid'):
            self.assertIn(f'.reg .b32 {name};', ptx)
        # No index register is ever loaded from a parameter slot, and the
        # body reads the register itself.
        self.assertNotIn('[__gid]', ptx)
        self.assertIn('mov.b32 tid, __gid;', ptx)


class TestScalarWidthContract(unittest.TestCase):
    """The emitter's `.param` width equals the bytes the host hands over."""

    def _param_bytes(self, ptx: str, name: str) -> int:
        m = re.search(rf'\.param\s+(\.\w+)\s+{re.escape(name)}[),]', ptx)
        self.assertIsNotNone(m, f'no scalar .param {name} in:\n{ptx}')
        return _WIDTH_BYTES[m.group(1)]

    def test_int_width_matches_host_narrowing(self) -> None:
        ptx = _emit(VEC_ADD)
        contract = dglue_nv._SCALAR_WIDTH['Int'][1]
        self.assertEqual(self._param_bytes(ptx, 'len'), contract)
        self.assertIn('.param .b32 len', ptx)
        self.assertNotIn('.b64 len', ptx)

    def test_int64_width_matches_host(self) -> None:
        ptx = _emit(INT64_LEN)
        contract = dglue_nv._SCALAR_WIDTH['Int64'][1]
        self.assertEqual(self._param_bytes(ptx, 'n'), contract)

    def test_int64_comparison_widens_the_index(self) -> None:
        # tid is .b32, n is .b64: the comparison widens tid (the pre-fix
        # output compared them across widths under a `.b32` modifier).
        ptx = _emit(INT64_LEN)
        self.assertIn('setp.ge.s64', ptx)
        self.assertIn('cvt.s64.s32', ptx)


class TestVecAddStructure(PtxStructureMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ptx = _emit(VEC_ADD)

    def test_structurally_valid(self) -> None:
        self.assert_structurally_valid(self.ptx)

    def test_scalar_local_is_a_reg_not_local_memory(self) -> None:
        self.assertIn('.reg .b32 tid;', self.ptx)
        self.assertNotIn('.local', self.ptx)

    def test_indexed_access_loads_and_stores_through_addresses(self) -> None:
        self.assertIn('ld.global.f32', self.ptx)
        self.assertIn('st.global.f32', self.ptx)
        # Address arithmetic: index widened to 64-bit, scaled by the
        # 4-byte element, added to the buffer base.
        self.assertIn('cvt.u64.s32', self.ptx)
        self.assertIn('mul.lo.u64', self.ptx)
        self.assertIn('add.u64', self.ptx)
        self.assertIn(', 4;', self.ptx)

    def test_guard_uses_a_declared_predicate(self) -> None:
        self.assertIn('setp.ge.s32', self.ptx)
        self.assertRegex(self.ptx, r'\.reg\s+\.pred\s+%r\d+;')
        self.assertRegex(self.ptx, r'@!%r\d+ bra Lelse\d+;')
        # `.b32` is not a legal setp/add modifier.
        self.assertNotIn('setp.ge.b32', self.ptx)


class TestControlFlowStructure(PtxStructureMixin, unittest.TestCase):
    def test_for_loop_break_and_continue_resolve(self) -> None:
        ptx = _emit(FOR_LOOP)
        self.assert_structurally_valid(ptx)
        self.assertIn('bra Lfor', ptx)          # continue -> loop head
        self.assertRegex(ptx, r'bra Lfend\d+;')  # break -> loop end
        self.assertNotIn('%continue_label', ptx)
        self.assertNotIn('%break_label', ptx)

    def test_while_augmented_subscript_is_load_op_store(self) -> None:
        ptx = _emit(WHILE_AUG)
        self.assert_structurally_valid(ptx)
        self.assertIn('ld.global.f32', ptx)
        self.assertIn('st.global.f32', ptx)
        self.assertIn('add.f32', ptx)

    def test_ternary_lowers_to_selp(self) -> None:
        ptx = _emit(TERNARY)
        self.assert_structurally_valid(ptx)
        self.assertIn('selp.f32', ptx)
        self.assertIn('neg.f32', ptx)
        self.assertNotIn('?', ptx)

    def test_all_kernels_structurally_valid(self) -> None:
        for src in ALL_KERNELS:
            with self.subTest(kernel=src.strip().splitlines()[2][:40]):
                self.assert_structurally_valid(_emit(src))


if __name__ == '__main__':
    unittest.main()
