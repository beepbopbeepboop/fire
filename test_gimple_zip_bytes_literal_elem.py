#!/usr/bin/env python3
"""Value-form `list(zip([b'...']))` over a BYTES literal must repr the bytes.

The literal form lowers through the elab struct-iterator materialization
(`_materialize_in_tu_wrapper`'s by-value-tuple arm), whose `_ZipIterator`
Element type is derived from the `[b'...']` literal's element type. That
derivation (`iter_factory.list_literal_elem`) answered `String` for a bytes
literal — a `StringLiteral` node carrying `is_bytes=True` — so the elab
instantiation was `_ListIter[... String ...]`, the by-value tuple struct
declared `char * _0`, and the materializer recorded the pair's slot under
the 'p' kind: the repr read the MojoBytes memory as a C string and printed
garbage (the CODEGEN_zip_bytes_literal_elab_element_type bug, fixed
2026-12-16 — its doc is deleted with the fix, per the queue's convention).
The derivation now answers `bytes` — the `types._TYPE_MAP`
spelling of `MojoBytes *` — so the inner, the tuple field and the slot kind
all carry the bytes pointer, and the pair reprs as `b'a'`.

The variable form (`xs = [b'a', b'b']; list(zip(xs))`) and the for-loop
form already worked through the runtime's per-slot kinds row; both are
pinned here as guards, exactly as the doc's next step names them.

Run:  python3 test_gimple_zip_bytes_literal_elem.py
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_gimple_runner import compile_mojo_to_gimple_exe


def _run(src):
    exe = compile_mojo_to_gimple_exe(src)
    out = subprocess.run([exe], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, f"{src!r}: rc={out.returncode} err={out.stderr!r}"
    return out.stdout


def test_list_literal_elem_answers_bytes_for_bytes_literals():
    """The direct pin for the root cause: the elab element derivation
    answers `bytes` for a homogeneous bytes literal, keeps `String` for a
    str literal, and refuses a bytes-beside-str mix (heterogeneous, the
    same refusal a str-beside-int takes)."""
    from fire_compiler import StringLiteral
    from mojo.middle.iter_factory import _MOJO_ELEM_C, list_literal_elem

    _b = lambda s: StringLiteral(s, is_bytes=True)
    _s = lambda s: StringLiteral(s)
    assert list_literal_elem([_b('a'), _b('b')]) == 'bytes'
    assert list_literal_elem([_s('a'), _s('b')]) == 'String'
    assert list_literal_elem([_b('a'), _s('b')]) is None
    # The C-side mirror: `bytes` is the `_TYPE_MAP` spelling of the runtime
    # bytes pointer, so the monomorphized `Pointer[Self.T, ...]` field and
    # the synthesized `Tuple[...]` struct type the element as `MojoBytes *`
    # (a capitalised `Bytes` is in no map and would erase to `int64_t`).
    assert _MOJO_ELEM_C['bytes'] == 'MojoBytes *'
    import mojo.middle.types as gimple_ctypes
    assert gimple_ctypes._mojo_type('bytes') == 'MojoBytes *'


# (label, source, exact stdout) -- the doc's two repros first, then the two
# guard forms it names, then the scalar-literal guards that must not move.
CASES = [
    ("1-input bytes literal",
     "print(list(zip([b'a', b'b'])))", "[(b'a',), (b'b',)]\n"),
    ("2-input bytes literal",
     "print(list(zip([b'a', b'b'], [1, 2])))", "[(b'a', 1), (b'b', 2)]\n"),
    ("variable-form guard",
     "xs = [b'a', b'b']; print(list(zip(xs)))", "[(b'a',), (b'b',)]\n"),
    ("for-loop guard",
     "for x in zip([b'a', b'b'], [1, 2]):\n    print(x)",
     "(b'a', 1)\n(b'b', 2)\n"),
    ("str-literal guard",
     "print(list(zip(['a', 'b'])))", "[('a',), ('b',)]\n"),
    ("int-literal guard",
     "print(list(zip([0, 7])))", "[(0,), (7,)]\n"),
    ("assigned bytes zip then indexed",
     "z = list(zip([b'a', b'b'])); print(z[1])", "(b'b',)\n"),
]


def test_zip_bytes_literal_value_cases():
    for label, src, want in CASES:
        got = _run(src)
        assert got == want, f"{label}: {src!r} printed {got!r}, want {want!r}"


if __name__ == '__main__':
    test_list_literal_elem_answers_bytes_for_bytes_literals()
    test_zip_bytes_literal_value_cases()
    print("PASS: zip bytes literal elem type")