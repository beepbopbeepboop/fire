"""Pattern-path launch ABI pin for the NVIDIA PTX emitter (`emit_nvidia`).

Regression suite for the NVIDIA PTX emitter's pattern-ABI defect (part 1
of the GPU-offload-validation emitter split): the five hand-tuned kernel
emitters (`_emit_matvec_kernel` and friends) each spelled their own
`.entry` signature, hard-coding the parameter
names/types and appending `__gid`/`__bid`/`__lid`/`__grid`/`__block` as
`.param .b32` kernel arguments loaded with `ld.param ... [__gid]`. The
host (`device_glue_nvidia._mg_run` -> `mojo_cuda_dispatch`) marshals only
the kernel's own buffers and scalars, so it never supplies those five
arguments: on a device the tuned kernels read their indices from nowhere,
and any kernel whose parameters were not literally named `W, x, y, ...`
got an `.entry` naming arguments it does not have.

The fix routes every pattern body through the same frame the generic
emitter uses (`_signature` + the `INDEX_SPECIAL_REGISTERS` prologue):
the `.entry` list is the kernel's own declared parameters, the index
variables are `.reg .b32` registers initialised from the hardware
special registers, and a pattern whose declared names/types the tuned
body cannot honour is refused and falls back to the generic emitter.

Each fixture also asserts its tuned body's own marker (shared-memory
tile, unrolled tail, ...) so the test cannot pass on a generic fallback
that merely happens to share the signature.

Quick test: this file only (parse + emit in-process; no build).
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

_PTR = 'UnsafePointer[Float32, MutAnyOrigin]'

MATVEC = f'''
@gpu
def matvec(W: {_PTR}, x: {_PTR}, y: {_PTR}, rows: Int, cols: Int):
    for i in range(rows):
        sum = 0.0
        for j in range(cols):
            sum = sum + W[i * cols + j] * x[j]
        y[i] = sum
'''

ATTN_STATE_UPDATE = f'''
@gpu
def attn_state_update(S: {_PTR}, k: {_PTR}, v: {_PTR},
                      alpha: Float32, d: Int):
    for j in range(d):
        for i in range(d):
            S[j * d + i] = alpha * S[j * d + i] + k[j] * v[i]
'''

ATTN_READ = f'''
@gpu
def attn_read(S: {_PTR}, q: {_PTR}, o: {_PTR}, d: Int):
    for i in range(d):
        sum = 0.0
        for j in range(d):
            sum = sum + S[j * d + i] * q[j]
        o[i] = sum
'''

SWIGLU_AXPY = f'''
@gpu
def swiglu_axpy(out: {_PTR}, x: {_PTR}, y: {_PTR}, k: Float32, n: Int):
    for i in range(n):
        out[i] = x[i] + k * y[i]
'''

GRAD_ROW_UPDATE = f'''
@gpu
def grad_row_update(row: {_PTR}, col: {_PTR}, s: Float32, n: Int):
    for i in range(n):
        row[i] += s * col[i]
'''

# The grad shape under parameter names the tuned body was written for
# (`row`/`col`): the old emitter emitted `.param .u64 row, .param .u64 col`
# for a function that has no such parameters.
GRAD_RENAMED = f'''
@gpu
def kern(a: {_PTR}, c: {_PTR}, s: Float32, n: Int):
    for i in range(n):
        a[i] += s * c[i]
'''

# The grad shape with the canonical names but a scalar width the tuned
# body (hard-coded `.b32` index arithmetic) cannot honour: `n: Int64` is
# a `.b64` kernel argument. This must fall back to the generic emitter,
# which widens correctly, rather than emit `.b32` arithmetic over it.
GRAD_INT64_N = f'''
@gpu
def kern(row: {_PTR}, col: {_PTR}, s: Float32, n: Int64):
    for i in range(n):
        row[i] += s * col[i]
'''

_INDEX_PARAMS = ('__gid', '__bid', '__lid', '__grid', '__block')

_INDEX_INITIALISERS = (
    'mov.u32 __lid, %tid.x;',
    'mov.u32 __bid, %ctaid.x;',
    'mov.u32 __grid, %nctaid.x;',
    'mov.u32 __block, %ntid.x;',
    'mov.u32 %tmp_ctaid, %ctaid.x;',
    'mov.u32 %tmp_ntid, %ntid.x;',
    'mov.u32 %tmp_tid, %tid.x;',
    'mad.lo.u32 __gid, %tmp_ctaid, %tmp_ntid, %tmp_tid;',
)


def _parse(src: str):
    return gctypes.Parser(gctypes.py_tokenize(src)).parse_module()


def _emit(src: str) -> str:
    return emit_nvidia.emit_kernel(_parse(src)[0])


def _entry_params(ptx: str) -> list[str]:
    """The parameter names of the `.entry` line, in declaration order."""
    m = re.search(r'\.entry\s+\w+\((.*?)\)\s*$', ptx, re.MULTILINE)
    assert m is not None, f'no .entry signature in:\n{ptx}'
    return [p.split()[-1] for p in m.group(1).split(',') if p.strip()]


class PatternAbiMixin:
    """The launch ABI every kernel -- tuned or generic -- must satisfy."""

    def assert_launch_abi(self, ptx: str, params: list[str]) -> None:
        self.assertEqual(_entry_params(ptx), params, ptx)
        for name in _INDEX_PARAMS:
            self.assertNotIn(f'.param .b32 {name}', ptx)
            self.assertNotIn(f'[{name}]', ptx)
            self.assertIn(f'.reg .b32 {name};', ptx)
        for line in _INDEX_INITIALISERS:
            self.assertIn(line, ptx)
        # No register is declared twice (a tuned body register reusing a
        # %r0..%rN parameter register name would be, under a second type).
        declared = re.findall(r'\.reg\s+\.\w+\s+(\S+);', ptx)
        self.assertEqual(len(declared), len(set(declared)), ptx)
        # Every register used is declared, and every branch target is
        # defined (the tuned bodies declare through `_body_reg` now, so
        # a register used but never recorded there would slip through
        # without this).
        used = set(re.findall(r'%[A-Za-z_]\w*', ptx))
        used -= {'%tid', '%ctaid', '%nctaid', '%ntid'}
        self.assertLessEqual(used, set(declared), ptx)
        targets = set(re.findall(r'bra\s+(\w+);', ptx))
        defs = set(re.findall(r'(?m)^\s*(\w+):\s*$', ptx))
        self.assertLessEqual(targets, defs, ptx)


class TestPatternAbi(PatternAbiMixin, unittest.TestCase):
    def test_matvec(self) -> None:
        ptx = _emit(MATVEC)
        self.assert_launch_abi(ptx, ['W', 'x', 'y', 'rows', 'cols'])
        # The tuned body (shared-memory tile for x), not a generic loop.
        self.assertIn('.shared .b8 x_s[4096];', ptx)

    def test_attn_state_update(self) -> None:
        ptx = _emit(ATTN_STATE_UPDATE)
        self.assert_launch_abi(ptx, ['S', 'k', 'v', 'alpha', 'd'])
        self.assertIn('%S_new', ptx)

    def test_attn_read(self) -> None:
        ptx = _emit(ATTN_READ)
        self.assert_launch_abi(ptx, ['S', 'q', 'o', 'd'])
        self.assertIn('.shared .b8 q_s[4096];', ptx)

    def test_swiglu_axpy(self) -> None:
        ptx = _emit(SWIGLU_AXPY)
        self.assert_launch_abi(ptx, ['out', 'x', 'y', 'k', 'n'])
        # The four-elements-per-thread unrolled tail.
        self.assertIn('%out3', ptx)

    def test_grad_row_update(self) -> None:
        ptx = _emit(GRAD_ROW_UPDATE)
        self.assert_launch_abi(ptx, ['row', 'col', 's', 'n'])
        self.assertIn('%rv3_new', ptx)


class TestPatternRefusals(PatternAbiMixin, unittest.TestCase):
    """A shape the tuned body cannot honour falls back to the generic
    emitter, whose `.entry` names the function's own parameters."""

    def test_grad_row_update_renamed_parameters(self) -> None:
        ptx = _emit(GRAD_RENAMED)
        self.assert_launch_abi(ptx, ['a', 'c', 's', 'n'])
        # Generic-shaped output: none of the tuned body's unrolled tail.
        self.assertNotIn('%rv3_new', ptx)
        self.assertNotIn('%rv0_new', ptx)

    def test_grad_row_update_int64_bound(self) -> None:
        ptx = _emit(GRAD_INT64_N)
        self.assert_launch_abi(ptx, ['row', 'col', 's', 'n'])
        self.assertIn('.param .b64 n', ptx)
        self.assertNotIn('%rv3_new', ptx)


if __name__ == '__main__':
    unittest.main()
