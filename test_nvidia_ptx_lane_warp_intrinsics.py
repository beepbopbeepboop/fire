"""Lane/warp NVVM intrinsics must lower to real PTX, not C-style text.

Regression pin for the GPU lane/warp intrinsics bug: the register-valued
sreg intrinsics (`llvm.nvvm.read.ptx.sreg.laneid` / `.warpid` / `.nwarpid`)
used to emit parenthesised C expressions (`mov.b32 a, (__lid % 32);`)
that ptxas rejects, and the instruction-valued intrinsics (`barrier0`,
`membar.*`) had no statement lowering at all while being returned as
values by the expression path.

Pins: the derived lane/warp values are computed into fresh `.b32`
registers with `and.b32` / `shr.u32` (immediates derived from the one
`WARP_SIZE` constant), a barrier used as a statement emits `bar.sync 0;`,
an instruction-valued intrinsic used as a value is refused by name, no
`INDEX_PARAM_NAMES['lane_id']` C-text route remains, and every output
passes `test_nvidia_ptx_emitter.py`'s structural invariants.

Quick test: this file only (pure emitter calls; run directly:
`python3 test_nvidia_ptx_lane_warp_intrinsics.py`).
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import gimple_codegen as gctypes  # noqa: E402
import mojo.backend_gimple.emit_nvidia as emit_nvidia  # noqa: E402
import mojo.middle.nvidia_ops as nops  # noqa: E402
from test_nvidia_ptx_emitter import PtxStructureMixin  # noqa: E402


def _parse(src: str):
    return gctypes.Parser(gctypes.py_tokenize(src)).parse_module()


def _emit(src: str) -> str:
    return emit_nvidia.emit_kernel(_parse(src)[0])


def _kernel(body: str) -> str:
    return (f'\ndef kern(out: UnsafePointer[Float32, MutAnyOrigin]):\n'
            f'    {body}\n')


LANE = _kernel(
    'a = llvm_intrinsic["llvm.nvvm.read.ptx.sreg.laneid", Int32, '
    'has_side_effect=False]()\n    out[0] = a')
WARP = _kernel(
    'a = llvm_intrinsic["llvm.nvvm.read.ptx.sreg.warpid", Int32, '
    'has_side_effect=False]()\n    out[0] = a')
NWARP = _kernel(
    'a = llvm_intrinsic["llvm.nvvm.read.ptx.sreg.nwarpid", Int32, '
    'has_side_effect=False]()\n    out[0] = a')
BARRIER_STMT = _kernel(
    'llvm_intrinsic["llvm.nvvm.barrier0", NoneType, '
    'has_side_effect=True]()\n    out[0] = 1.0')
MEMBAR_STMT = _kernel(
    'llvm_intrinsic["llvm.nvvm.membar.cta", NoneType, '
    'has_side_effect=True]()\n    out[0] = 1.0')
BARRIER_AS_VALUE = _kernel(
    'a = llvm_intrinsic["llvm.nvvm.barrier0", NoneType, '
    'has_side_effect=True]()\n    out[0] = a')
LANE_ID_MEMBER = _kernel('a = lane_id.x\n    out[0] = a')


class TestLaneWarpSregIntrinsics(PtxStructureMixin, unittest.TestCase):
    def test_lane_id_is_and_within_warp(self) -> None:
        ptx = _emit(LANE)
        self.assertRegex(ptx, r'and\.b32 %r\d+, __lid, 31;')
        self.assert_structurally_valid(ptx)

    def test_warp_id_is_shr_by_warp_bits(self) -> None:
        ptx = _emit(WARP)
        self.assertRegex(ptx, r'shr\.u32 %r\d+, __lid, 5;')
        self.assert_structurally_valid(ptx)

    def test_warps_per_block_is_shr_of_block(self) -> None:
        ptx = _emit(NWARP)
        self.assertRegex(ptx, r'shr\.u32 %r\d+, __block, 5;')
        self.assert_structurally_valid(ptx)

    def test_no_parenthesised_c_expression_reaches_ptx(self) -> None:
        for src in (LANE, WARP, NWARP):
            ptx = _emit(src)
            self.assertNotRegex(ptx, r'\(\s*__\w+\s*[%/]')
            for bad in ('(__lid % 32)', '(__lid / 32)', '(__block / 32)'):
                self.assertNotIn(bad, ptx)

    def test_immediates_come_from_the_one_warp_size_constant(self) -> None:
        self.assertEqual(nops.WARP_SIZE, 32)
        self.assertEqual(nops.WARP_SIZE.bit_length() - 1, 5)


class TestInstructionValuedIntrinsics(PtxStructureMixin, unittest.TestCase):
    def test_barrier0_statement_emits_bar_sync_0(self) -> None:
        ptx = _emit(BARRIER_STMT)
        self.assertIn('bar.sync 0;', ptx)
        self.assert_structurally_valid(ptx)

    def test_membar_statement_emits_its_instruction(self) -> None:
        ptx = _emit(MEMBAR_STMT)
        self.assertIn('membar.cta;', ptx)
        self.assert_structurally_valid(ptx)

    def test_barrier_used_as_a_value_is_refused_by_name(self) -> None:
        with self.assertRaises(emit_nvidia.NvidiaUnsupported) as cm:
            _emit(BARRIER_AS_VALUE)
        self.assertIn('llvm.nvvm.barrier0', str(cm.exception))


class TestTableSplit(unittest.TestCase):
    def test_register_and_instruction_tables_are_disjoint(self) -> None:
        sreg = set(nops.LLVM_NVVM_SREG_FNS)
        instr = set(nops.LLVM_NVVM_INSTRUCTION_FNS)
        self.assertEqual(
            sreg, {'llvm.nvvm.read.ptx.sreg.laneid',
                   'llvm.nvvm.read.ptx.sreg.warpid',
                   'llvm.nvvm.read.ptx.sreg.nwarpid'})
        self.assertIn('llvm.nvvm.barrier0', instr)
        self.assertTrue(nops.llvm_nvvm_is_intrinsic('llvm.nvvm.barrier0'))
        self.assertTrue(
            nops.llvm_nvvm_is_intrinsic('llvm.nvvm.read.ptx.sreg.laneid'))
        # Neither kind is a callable PTX expression in LLVM_NVVM_FNS.
        for name in sreg | instr:
            self.assertNotIn(name, nops.LLVM_NVVM_FNS)

    def test_no_c_text_lane_id_index_route_remains(self) -> None:
        self.assertNotIn('lane_id', nops.INDEX_PARAM_NAMES)
        with self.assertRaises(emit_nvidia.NvidiaUnsupported):
            _emit(LANE_ID_MEMBER)


if __name__ == '__main__':
    unittest.main()
