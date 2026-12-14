"""One kernel-argument contract, read by both sides of an NVIDIA kernel.

The contract is computed once, from the kernel's declared parameters, by
``device_glue_nvidia.launch_arg_types``. This test pins that both consumers
read it instead of recomputing a different answer:

* the host launch-wrapper mask (``emit_launch_wrappers``'s ``_mg_writable``)
  comes from the annotation's origin via ``LaunchArg.writable``. Before the
  fix it was recomputed as ``0 if 'const' in ctype else 1``, and ``ctype`` is
  built from ``_ELEM_CTYPE`` as ``float *`` -- it never contains ``const`` --
  so every buffer was marked writable and the runtime copied back buffers the
  kernel promised not to write.
* the PTX ``.entry``/``.func`` renderer (``NvidiaEmitter._signature``) renders
  a pointer as exactly ``.param .u64 <name>``, with no state space in any
  ``.param`` declaration; ptxas rejects ``.param .global .u64`` with
  "Multiple state spaces". The pointer/scalar decision is now an explicit
  ``ParamType.is_pointer`` flag rather than a suffix parsed off the rendered
  type.

No build and no GPU: pure in-process emitter calls, well under a second.

Quick test: this file only.
"""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import gimple_codegen as gctypes  # noqa: E402
import mojo.backend_gimple.device_glue as dglue  # noqa: E402
import mojo.backend_gimple.device_glue_nvidia as dglue_nv  # noqa: E402
import mojo.backend_gimple.emit_nvidia as emit_nvidia  # noqa: E402

#: The five kernel shapes `test_nvidia_ptx_emitter.py` emits, reused here so
#: the mask is checked against the same generic/.func/pattern set the emitter
#: test covers rather than a second, drifting corpus.
from test_nvidia_ptx_emitter import ALL_KERNELS  # noqa: E402


IMMUT_MUT_INT = '''
@gpu
def kern(a: UnsafePointer[Float32, ImmutAnyOrigin],
         c: UnsafePointer[Float32, MutAnyOrigin], n: Int):
    tid = global_idx.x
    if tid >= n:
        return
    c[tid] = a[tid]
'''

ALL_IMMUT = '''
@gpu
def kern(a: UnsafePointer[Float32, ImmutAnyOrigin], n: Int):
    tid = global_idx.x
    if tid >= n:
        return
    if a[tid] > 0.0:
        return
'''

ALL_MUTABLE = '''
@gpu
def kern(a: UnsafePointer[Float32, MutAnyOrigin],
         b: UnsafePointer[Float32, MutAnyOrigin], n: Int):
    tid = global_idx.x
    if tid >= n:
        return
    b[tid] = a[tid]
'''

ORIGIN_LESS = '''
@gpu
def kern(a: UnsafePointer[Float32], b: UnsafePointer[Float32], n: Int):
    tid = global_idx.x
    if tid >= n:
        return
    b[tid] = a[tid]
'''

MIXED_ORDER = '''
@gpu
def kern(n: Int, x: Float32, out: UnsafePointer[Float32, ImmutAnyOrigin],
         dst: UnsafePointer[Float32, MutAnyOrigin]):
    dst[0] = out[0] + x
'''

STATE_SPACES = ('.global', '.const', '.shared', '.local')

_MASK_RE = re.compile(
    r'static const uint8_t _mg_writable\[\] = \{([^}]*)\};')


def _fdef(src: str):
    return gctypes.Parser(gctypes.py_tokenize(src)).parse_module()[0]


def _label(src: str) -> str:
    for line in src.splitlines():
        if line.strip().startswith('def '):
            return line.strip()[:40]
    return src.strip().splitlines()[0][:40]


def _buffer_names(fdef) -> list[str]:
    return [name for name, ann in fdef.params
            if (ann or '').strip().startswith(dglue_nv._POINTER_ANNOTATIONS)]


def _wrapper(src: str):
    fdef = _fdef(src)
    args, count_idx = dglue_nv.launch_arg_types(fdef.params)
    c = dglue_nv.emit_launch_wrappers({fdef.name: (args, count_idx)})
    return c, args


def _mask(c_text: str) -> list[int]:
    m = _MASK_RE.search(c_text)
    assert m is not None, f'no _mg_writable initialiser in:\n{c_text}'
    body = m.group(1).strip()
    return [] if not body else [int(x) for x in body.split(',')]


def _param_declarations(ptx: str) -> list[str]:
    """The `.param` declarations of the `.entry`/`.func` signature."""
    m = re.search(r'^(?:\.visible )?\.(?:entry|func)\s+\w+\((.*)\)$', ptx, re.MULTILINE)
    assert m is not None, f'no .entry/.func signature in:\n{ptx}'
    return [d.strip() for d in m.group(1).split(',') if d.strip()]


class TestWritableMaskComesFromLaunchArg(unittest.TestCase):
    """`_mg_writable` is `LaunchArg.writable`, not a C-type inference."""

    def test_immut_buffer_is_read_only_in_the_mask(self) -> None:
        c, args = _wrapper(IMMUT_MUT_INT)
        self.assertEqual([a.writable for a in args if a.is_buffer],
                         [False, True])
        self.assertIn('static const uint8_t _mg_writable[] = {0, 1};', c)
        self.assertEqual(_mask(c), [0, 1])

    def test_all_immutable_buffers_are_all_zero(self) -> None:
        c, _ = _wrapper(ALL_IMMUT)
        self.assertEqual(_mask(c), [0])

    def test_all_mutable_buffers_are_all_one(self) -> None:
        c, _ = _wrapper(ALL_MUTABLE)
        self.assertEqual(_mask(c), [1, 1])

    def test_origin_less_buffers_are_writable(self) -> None:
        # No origin is no promise, and the conservative direction is to copy
        # the buffer back: an unnecessary write-back is wasted work, a
        # skipped one is a wrong answer.
        c, _ = _wrapper(ORIGIN_LESS)
        self.assertEqual(_mask(c), [1, 1])

    def test_mixed_order_keeps_the_mask_in_buffer_order(self) -> None:
        c, args = _wrapper(MIXED_ORDER)
        self.assertEqual(_mask(c), [0, 1])
        self.assertEqual([a.name for a in args if a.is_buffer], ['out', 'dst'])

    def test_mask_agrees_with_launch_arg_writable_for_every_shape(self) -> None:
        for src in ALL_KERNELS + (IMMUT_MUT_INT, ALL_IMMUT, ALL_MUTABLE,
                                  ORIGIN_LESS, MIXED_ORDER):
            with self.subTest(kernel=_label(src)):
                fdef = _fdef(src)
                args, count_idx = dglue_nv.launch_arg_types(fdef.params)
                buffers = [a for a in args if a.is_buffer]
                # The `LaunchArg` table is the single source, whichever way
                # the kernel is spelled.
                self.assertEqual(
                    [a.writable for a in buffers],
                    [dglue_nv.buffer_is_writable(ann)
                     for _n, ann in fdef.params
                     if (ann or '').strip().startswith(
                         dglue_nv._POINTER_ANNOTATIONS)],
                    src)
                try:
                    c = dglue_nv.emit_launch_wrappers(
                        {fdef.name: (args, count_idx)})
                except dglue_nv.LaunchError:
                    # A kernel with no Int/Int64 length has no host wrapper
                    # at all (element_count_index refuses it), so there is no
                    # emitted mask to disagree with. Its writable contract is
                    # still pinned by the assertion above.
                    self.assertLess(count_idx, 0, src)
                    continue
                self.assertGreaterEqual(count_idx, 0, src)
                self.assertEqual(
                    _mask(c),
                    [1 if a.writable else 0 for a in buffers],
                    c)


class TestParamDeclarationsCarryNoStateSpace(unittest.TestCase):
    """Every pointer param is exactly `.param .u64`; no param has a space."""

    def _check(self, src: str, kernel: bool = True) -> None:
        fdef = _fdef(src)
        ptx = emit_nvidia.emit_kernel(fdef, kernel=kernel)
        decls = _param_declarations(ptx)
        lowered = [d.lower() for d in decls]
        for decl in decls:
            for space in STATE_SPACES:
                self.assertNotIn(
                    space, decl,
                    f'{decl!r} carries the state space {space}:\n{ptx}')
        buffers = _buffer_names(fdef)
        for name in buffers:
            self.assertIn(f'.param .u64 {name}', lowered, ptx)
        # Every declaration is one of the two legal shapes, and no pointer
        # was rendered as a typed `.param`.
        for decl in lowered:
            self.assertRegex(
                decl, r'^\.param (\.u64 \w+|\.(?:b|u|f|s)\d+ \w+)$',
                f'illegal .param declaration {decl!r}:\n{ptx}')
            self.assertNotIn('*', decl, ptx)

    def test_pointer_params_are_param_u64(self) -> None:
        self._check(IMMUT_MUT_INT)

    def test_kernel_shapes_emit_clean_param_declarations(self) -> None:
        for src in ALL_KERNELS:
            with self.subTest(kernel=_label(src)):
                self._check(src)

    def test_func_mode_emits_clean_param_declarations(self) -> None:
        # `.func` renders the same parameter list; nothing about the
        # declaration is `.entry`-specific.
        self._check(IMMUT_MUT_INT, kernel=False)

    def test_pointer_params_are_still_loaded_as_u64(self) -> None:
        ptx = emit_nvidia.emit_kernel(_fdef(IMMUT_MUT_INT))
        for name in ('a', 'c'):
            self.assertRegex(ptx, rf'ld\.param\.u64 %r\d+, \[{name}\];')
        # And the element type stays on the memory operations.
        self.assertIn('ld.global.f32', ptx)
        self.assertIn('st.global.f32', ptx)

    def test_scalar_widths_are_unchanged(self) -> None:
        ptx = emit_nvidia.emit_kernel(_fdef(IMMUT_MUT_INT))
        self.assertIn('.param .b32 n', ptx)
        self.assertNotIn('.b64 n', ptx)


class TestOneHostMarshallingContract(unittest.TestCase):
    """Metal and CUDA share one host-side contract, implemented once.

    `device_glue.py` and `device_glue_nvidia.py` used to carry their own copies
    of the parameter contract, the launch-wrapper table and the list
    pack/unpack helpers. The writable-mask bug landed twice because of that:
    the two copies drifted apart. The shared implementation now lives in
    `device_glue_common`, and each backend module re-exports it. These pin
    that: the same objects, not look-alikes that could drift again.
    """

    _SHARED = (
        'LaunchArg', 'LaunchError', 'launch_arg_types', 'element_count_index',
        'buffer_is_writable', 'c_string_literal', 'c_suffix',
        'list_marshalling_prototypes', 'list_marshalling_definitions',
        '_c_helper_name', '_c_unpack_name', '_SCALAR_WIDTH',
        '_POINTER_ANNOTATIONS',
    )

    def test_each_shared_name_is_one_object_in_both_backends(self) -> None:
        for name in self._SHARED:
            with self.subTest(name=name):
                self.assertIs(getattr(dglue, name), getattr(dglue_nv, name))

    def test_the_shared_implementation_lives_in_device_glue_common(self) -> None:
        self.assertEqual(
            dglue_nv.launch_arg_types.__module__,
            'mojo.backend_gimple.device_glue_common')
        self.assertEqual(
            dglue_nv.LaunchArg.__module__,
            'mojo.backend_gimple.device_glue_common')

    def test_wrapper_text_matches_except_the_dispatch_name(self) -> None:
        # One marshalling contract, two device lookup keys: Metal resolves
        # its kernels by source name, CUDA by the PTX linkage name
        # (`shared_kernel_<hash>`), so the wrapper texts are identical
        # apart from the `_mg_run("...", ...)` dispatch string.
        params = [('a', 'UnsafePointer[Float32, ImmutAnyOrigin]'),
                  ('c', 'UnsafePointer[Float32, MutAnyOrigin]'),
                  ('n', 'Int')]
        types, count = dglue_nv.launch_arg_types(params)
        kernels = {'k': (types, count)}
        metal = dglue.emit_launch_wrappers(kernels)
        cuda = dglue_nv.emit_launch_wrappers(kernels)
        linkage = dglue_nv.ptx_kernel_linkage_name('k', types)
        self.assertIn('_mg_run("k",', metal)
        self.assertIn(f'_mg_run("{linkage}",', cuda)
        self.assertEqual(
            metal.replace('_mg_run("k",', '_mg_run("<name>",'),
            cuda.replace(f'_mg_run("{linkage}",', '_mg_run("<name>",'))

    def test_each_backend_keeps_its_own_runtime_entry_points(self) -> None:
        """The shared sidecar is parameterised, not merged: Metal still calls
        `mojo_metal_*` and CUDA still calls `mojo_cuda_*`, and neither leaks
        into the other's output."""
        parts = ['kernel void k() {}']
        metal = dglue.emit_device_sidecar(parts, ['k'], None, 'm')
        cuda = dglue_nv.nvidia_emit_device_sidecar(parts, ['k'], None, 'm')
        self.assertIn('mojo_metal_init(', metal)
        self.assertNotIn('mojo_cuda', metal)
        self.assertIn('mojo_cuda_init(', cuda)
        self.assertNotIn('mojo_metal', cuda)


if __name__ == '__main__':
    unittest.main()
