"""Per-dimension index register pins for the NVIDIA PTX emitter.

Regression pin for the GPU offload validation NVIDIA PTX part 2 bug: every
index variable's `y`/`z` component lowered to the base's `.x` register --
`thread_idx.y` read `__lid` (`%tid.x`), `block_idx.z` read `__bid`
(`%ctaid.x`), `grid_dim.y` read `__grid` (`%nctaid.x`), `block_dim.z` read
`__block` (`%ntid.x`), `global_idx.y`/`.z` read the flat `__gid`, and the
`llvm.nvvm.read.ptx.sreg.*` intrinsics the stdlib's own accessors compile
to were equally dimension-blind. Each component must now read ITS OWN
dimension's generated register (`__lidy` <- `%tid.y`, `__bidz` <-
`%ctaid.z`, `__gidy` <- `%ctaid.y * %ntid.y + %tid.y`, ...), the two
spellings must agree per dimension, the `.x` registers keep their names so
a 1-D kernel's body is untouched, and every register the output uses is
declared.

Quick test: this file only (pure emitter calls; no compile). Run with
`python3 test_nvidia_ptx_emitter_index_dims.py`.
"""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import gimple_codegen as gctypes  # noqa: E402
import mojo.backend_gimple.emit_nvidia as emit_nvidia  # noqa: E402
import mojo.middle.nvidia_ops as nops  # noqa: E402
# The structural invariants (declared %rN registers, defined branch
# targets, parameters read through ld.param only) are the emitter suite's
# own -- one implementation, not a second copy.
from test_nvidia_ptx_emitter import PtxStructureMixin  # noqa: E402


# (base, dim) -> the generated register the stdlib's meaning requires
# (std/_gpu/primitives/id.mojo): thread_idx.d = %tid.d, block_idx.d =
# %ctaid.d, grid_dim.d = %nctaid.d, block_dim.d = %ntid.d, and
# global_idx.d = block_idx.d * block_dim.d + thread_idx.d computed PER
# DIMENSION. The `.x` names are the historical ones, so a 1-D kernel's
# body is unchanged by the dimension fix.
EXPECTED_REG = {
    ('thread_idx', 'x'): '__lid',
    ('thread_idx', 'y'): '__lidy',
    ('thread_idx', 'z'): '__lidz',
    ('block_idx', 'x'): '__bid',
    ('block_idx', 'y'): '__bidy',
    ('block_idx', 'z'): '__bidz',
    ('grid_dim', 'x'): '__grid',
    ('grid_dim', 'y'): '__gridy',
    ('grid_dim', 'z'): '__gridz',
    ('block_dim', 'x'): '__block',
    ('block_dim', 'y'): '__blocky',
    ('block_dim', 'z'): '__blockz',
    ('global_idx', 'x'): '__gid',
    ('global_idx', 'y'): '__gidy',
    ('global_idx', 'z'): '__gidz',
}

# The PTX special register each base's components read...
SPECIAL_REG = {'thread_idx': 'tid', 'block_idx': 'ctaid',
               'grid_dim': 'nctaid', 'block_dim': 'ntid'}

# ...and the NVVM family the stdlib compiles each accessor to. global_idx
# has no intrinsic: the stdlib computes it from the other three.
NVVM_FAMILY = {
    'thread_idx': 'llvm.nvvm.read.ptx.sreg.tid.',
    'block_idx': 'llvm.nvvm.read.ptx.sreg.ctaid.',
    'grid_dim': 'llvm.nvvm.read.ptx.sreg.nctaid.',
    'block_dim': 'llvm.nvvm.read.ptx.sreg.ntid.',
}

# The %tmp_* names the __gid product moves its operands through, per
# dimension ('' for x -- the historical names -- then 'y', 'z').
GID_TEMPS = {'x': ('%tmp_ctaid', '%tmp_ntid', '%tmp_tid'),
             'y': ('%tmp_ctaidy', '%tmp_ntidy', '%tmp_tidy'),
             'z': ('%tmp_ctaidz', '%tmp_ntidz', '%tmp_tidz')}

# One kernel per spelling: the body reads the component into `v` and stores
# it, so the emitted `mov.b32 v, <reg>;` names the register the component
# actually reads.
_ATTR_KERNEL = '''
@gpu
def kern(out: UnsafePointer[Int32, MutAnyOrigin]):
    v = {base}.{dim}
    out[0] = v
'''

_INTRINSIC_KERNEL = '''
@gpu
def kern(out: UnsafePointer[Int32, MutAnyOrigin]):
    v = llvm_intrinsic["{family}{dim}", Int32, has_side_effect=False]()
    out[0] = v
'''


def _emit(src: str) -> str:
    return emit_nvidia.emit_kernel(
        gctypes.Parser(gctypes.py_tokenize(src)).parse_module()[0])


class TestIndexDimensionRegisters(PtxStructureMixin, unittest.TestCase):

    def assert_index_registers_declared(self, ptx: str) -> None:
        # PtxStructureMixin's declaration check sees `%rN` only; the index
        # registers (`__lidy`) and the __gid temporaries (`%tmp_ctaidy`) are
        # named differently, so "every register used is declared" needs its
        # own pass over the names this fix introduced.
        declared = set(re.findall(r'(?m)^\s*\.reg\s+\.\w+\s+(\S+);\s*$', ptx))
        used = (set(re.findall(r'\b__\w+', ptx))
                | set(re.findall(r'%tmp_\w+', ptx)))
        self.assertLessEqual(
            used, declared,
            f'undeclared index registers in PTX: '
            f'{sorted(used - declared)}\n{ptx}')

    def _check_attribute_component(self, base: str, dim: str) -> None:
        reg = EXPECTED_REG[(base, dim)]
        ptx = _emit(_ATTR_KERNEL.format(base=base, dim=dim))
        # The body reads THIS dimension's register, not the base's x one.
        self.assertIn(f'mov.b32 v, {reg};', ptx)
        if dim != 'x':
            self.assertNotIn(
                f'mov.b32 v, {EXPECTED_REG[(base, "x")]};', ptx,
                f'{base}.{dim} still reads the x register:\n{ptx}')
        # The register is declared ...
        self.assertIn(f'.reg .b32 {reg};', ptx)
        # ... and initialised from its own dimension's special register.
        if base == 'global_idx':
            # __gidy = %ctaid.y * %ntid.y + %tid.y, through the y temporaries
            ctaid, ntid, tid = GID_TEMPS[dim]
            self.assertIn(f'mov.u32 {ctaid}, %ctaid.{dim};', ptx)
            self.assertIn(f'mov.u32 {ntid}, %ntid.{dim};', ptx)
            self.assertIn(f'mov.u32 {tid}, %tid.{dim};', ptx)
            self.assertIn(f'mad.lo.u32 {reg}, {ctaid}, {ntid}, {tid};', ptx)
        else:
            self.assertIn(f'mov.u32 {reg}, %{SPECIAL_REG[base]}.{dim};', ptx)
        self.assert_structurally_valid(ptx)
        self.assert_index_registers_declared(ptx)

    def _check_intrinsic_component(self, base: str, dim: str) -> None:
        reg = EXPECTED_REG[(base, dim)]
        ptx = _emit(_INTRINSIC_KERNEL.format(
            family=NVVM_FAMILY[base], dim=dim))
        self.assertIn(f'mov.b32 v, {reg};', ptx)
        self.assert_structurally_valid(ptx)
        self.assert_index_registers_declared(ptx)

    def test_attribute_components_read_their_dimension_register(self) -> None:
        for (base, dim) in sorted(EXPECTED_REG):
            with self.subTest(base=base, dim=dim):
                self._check_attribute_component(base, dim)

    def test_intrinsic_components_read_their_dimension_register(self) -> None:
        for base in sorted(NVVM_FAMILY):
            for dim in 'xyz':
                with self.subTest(base=base, dim=dim):
                    self._check_intrinsic_component(base, dim)

    def test_the_two_spellings_agree_per_dimension(self) -> None:
        # The acceptance the stdlib's accessors need: `thread_idx.y` and
        # `llvm.nvvm.read.ptx.sreg.tid.y` name the SAME register, per
        # dimension, per family.
        for base in sorted(NVVM_FAMILY):
            for dim in 'xyz':
                reg = EXPECTED_REG[(base, dim)]
                with self.subTest(base=base, dim=dim):
                    attr = _emit(_ATTR_KERNEL.format(base=base, dim=dim))
                    intr = _emit(_INTRINSIC_KERNEL.format(
                        family=NVVM_FAMILY[base], dim=dim))
                    self.assertIn(f'mov.b32 v, {reg};', attr)
                    self.assertIn(f'mov.b32 v, {reg};', intr)

    def test_y_z_registers_are_distinct_from_each_other_and_from_x(self) -> None:
        # The register each kernel's BODY reads (not the table's claim about
        # it): the ten y/z registers differ from one another and from the
        # five x registers -- no two components share a register.
        body_reg = {}
        for (base, dim) in EXPECTED_REG:
            ptx = _emit(_ATTR_KERNEL.format(base=base, dim=dim))
            m = re.search(r'(?m)^\s*mov\.b32 v, (\S+);\s*$', ptx)
            self.assertIsNotNone(m, f'no body read in:\n{ptx}')
            body_reg[(base, dim)] = m.group(1)
        yz = [r for (_b, d), r in body_reg.items() if d in 'yz']
        x = [r for (_b, d), r in body_reg.items() if d == 'x']
        self.assertEqual(len(yz), 10)
        self.assertEqual(len(set(yz)), 10,
                         f'y/z registers are not distinct: {sorted(yz)}')
        self.assertFalse(set(yz) & set(x),
                         f'a y/z register collides with an x register: '
                         f'{sorted(set(yz) & set(x))}')
        # And each body reads the register its (base, dim) is owed.
        for key, reg in body_reg.items():
            self.assertEqual(reg, EXPECTED_REG[key], key)

    def test_global_idx_x_is_still_the_flat_gid(self) -> None:
        # The x path is untouched by the dimension fix: __gid is still
        # %ctaid.x * %ntid.x + %tid.x through the historical temporaries.
        ptx = _emit(_ATTR_KERNEL.format(base='global_idx', dim='x'))
        self.assertIn('mov.b32 v, __gid;', ptx)
        self.assertIn('mad.lo.u32 __gid, %tmp_ctaid, %tmp_ntid, %tmp_tid;',
                      ptx)

    def test_a_non_component_member_is_refused(self) -> None:
        # The restructured member path still names a bad component rather
        # than silently taking the x of.
        src = '''
@gpu
def kern(out: UnsafePointer[Int32, MutAnyOrigin]):
    v = thread_idx.w
    out[0] = v
'''
        with self.assertRaises(emit_nvidia.NvidiaUnsupported) as cm:
            _emit(src)
        self.assertIn('three components', str(cm.exception))


class TestIndexTables(unittest.TestCase):
    """The tables behind both spellings, pinned without emitting."""

    def test_index_var_is_dimension_total(self) -> None:
        for (base, dim), reg in EXPECTED_REG.items():
            self.assertEqual(nops.index_var(base, dim), reg, (base, dim))
        self.assertIsNone(nops.index_var('not_an_index', 'x'))
        # lane_id is NOT a dimensioned index and the dimension fix does not
        # touch it: its components keep the one (pending) value they had.
        self.assertEqual(nops.index_var('lane_id', 'x'),
                         nops.index_var('lane_id', 'y'))
        self.assertEqual(nops.index_var('lane_id', 'y'),
                         nops.index_var('lane_id', 'z'))

    def test_every_index_register_is_declared_and_initialised(self) -> None:
        names = [r for r, _init in nops.INDEX_SPECIAL_REGISTERS]
        self.assertEqual(len(names), len(set(names)),
                         'a register is declared twice')
        for (_base, _dim), reg in EXPECTED_REG.items():
            if reg.startswith('('):
                continue  # C-style text is not a register
            self.assertIn(reg, names,
                          f'{reg} is read but never initialised')

    def test_nvvm_families_agree_with_the_index_table(self) -> None:
        bases = {b for (b, _d) in EXPECTED_REG}
        for family, base in nops.LLVM_NVVM_INDEX_FAMILIES.items():
            self.assertIn(base, bases,
                          f'{family} lowers to {base!r}, which is not an '
                          'index base')
            for dim in 'xyz':
                # The intrinsic spelling and the attribute spelling are the
                # same function of (base, dim) -- one table, not two.
                self.assertEqual(nops.llvm_nvvm(family + dim),
                                 nops.index_var(base, dim))
                self.assertEqual(nops.llvm_nvvm(family + dim),
                                 EXPECTED_REG[(base, dim)])
        # A dimension the family does not have is refused, not defaulted.
        self.assertIsNone(nops.llvm_nvvm('llvm.nvvm.read.ptx.sreg.tid.w'))


if __name__ == '__main__':
    unittest.main()