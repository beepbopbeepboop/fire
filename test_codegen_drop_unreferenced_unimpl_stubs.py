#!/usr/bin/env python3
"""Regression tests for the two `_drop_unreferenced_*` helpers in module_gen.

`_drop_unreferenced_unimpl_stubs`: a stub DEFINITION is dropped iff NO other
part references that stub name. After the speedup, every part is scanned once
per candidate stub name to build a reference set, then each stub definition
tests membership of that set (excluding self-reference, so a self-referencing
definition stays). Byte-identical output guarantees the keep/drop contract
holds regardless of algorithmic shape.

`_drop_unreferenced_extern_decls`: a guarded extern declaration is dropped iff
its symbol is never referenced outside its own declaration block. Its counts
are one `\\w+` tokenisation of the whole text, never one regex per symbol: the
whole-closure `--dump-full` of `fire.py` has tens of thousands of guarded
externs over a ~40 MB translation unit, and the per-symbol scan made that dump
run for tens of minutes (`bootstrap-stage1-transitive`'s 3600 s ceiling).
"""

import sys
sys.path.insert(0, '.')

import mojo.backend_gimple.module_gen as module_gen


STUB_NAMES = ('id', '_Bool_items', '_ReflectTable_in_dll')


def def_part(names):
    """Fake emitted stub definition part text."""
    return "\n".join(f"static int {n} ( void ) {{ return 0; }}" for n in names)


def ref_part(names):
    """Fake referencing text that calls the given stub names (not a def)."""
    return "\n".join(f"{n}()" for n in names)


def big_stub_part(name, pad_len):
    """A single stub definition, padded so dropping it is measurable."""
    return f"static int {name} ( void ) {{ /* {'X' * pad_len} */ return 0; }}"


def test_all_unref_dropped():
    """When no other part references the stub names, all stub definitions are
    removed."""
    parts = [def_part(STUB_NAMES)]
    assert module_gen._drop_unreferenced_unimpl_stubs(parts) == []


def test_one_ref_def_kept():
    """One part defines 'id'; another part references it. The id definition is
    preserved; the undefined-name definitions are dropped."""
    defs = [def_part(('id',))]
    others = [def_part(tuple(n for n in STUB_NAMES if n != 'id'))]
    refs = [ref_part(('id',))]
    result = module_gen._drop_unreferenced_unimpl_stubs(defs + others + refs)
    assert len(result) >= 1, f"Expected >= 1 kept, got {len(result)}"
    assert any(p == defs[0] for p in result), \
        f"'id' definition missing from {result}"
    kept_texts = list(result)
    # The unreferenced stub definitions must not be in the keep list.
    for o in others:
        assert o not in kept_texts, f"Unreferenced stub def kept: {o}"


def test_size_shrinks():
    """Kept total byte size < original: unreferenced stub defs removed."""
    input_parts = [big_stub_part(n, 300) for n in STUB_NAMES]
    result = module_gen._drop_unreferenced_unimpl_stubs(input_parts)
    total = sum(len(p) for p in input_parts)
    kept = sum(len(p) for p in result)
    assert kept < total, f"No drop: kept={kept} == total={total}"


def test_duplicates_cleaned():
    """Many copies of one unreferenced stub def and many copies of a
    referenced stub def across multiple parts. Only unreferenced defs are
    dropped; referenced def kept once."""
    ref_defs = [f"static int id ( void ) {{ return 0; }}"]
    unref_defs = [f"static int {n} ( void ) {{ return 0; }}"
                  for n in ('_Bool_items', '_ReflectTable_in_dll')] * 3
    refs = [f"foo({n}())" for n in ('id',)] * 2
    result = module_gen._drop_unreferenced_unimpl_stubs(
        ref_defs + unref_defs + refs
    )
    assert len(result) == 3, f"Expected 3, got {len(result)}"
    kept_ids = [p for p in result if p == ref_defs[0]]
    assert len(kept_ids) == 1, "Referenced id def kept exactly once"
    assert not any(p.startswith('static int _Bool_items') for p in result), \
        "Unreferenced _Bool_items def kept"
    assert not any(p.startswith('static int _ReflectTable_in_dll') for p in result), \
        "Unreferenced _ReflectTable_in_dll def kept"


def test_no_refs_all_dropped_when_only_defs():
    """A single stub def with zero referencing parts: fully dropped."""
    only_def = def_part(('id',))
    result = module_gen._drop_unreferenced_unimpl_stubs([only_def])
    assert result == []


def extern_block(name):
    """One guarded extern declaration block, the shape the codegen emits."""
    return (f"#ifndef _MOJO_STUB_{name}\n"
            f"#define _MOJO_STUB_{name}\n"
            f"extern int64_t {name} (int64_t);\n"
            f"#endif\n")


def test_extern_unreferenced_dropped_referenced_kept():
    """A guarded extern nothing else names is dropped; one named after its
    block (a real caller) is kept verbatim."""
    kept = extern_block('used')
    dropped = extern_block('unused')
    text = kept + dropped + 'int64_t r = used (1);\n'
    out = module_gen._drop_unreferenced_extern_decls(text)
    assert 'unused' not in out, f"unreferenced extern kept: {out!r}"
    assert kept in out, f"referenced extern dropped: {out!r}"
    assert 'int64_t r = used (1);' in out


def test_extern_self_named_only_inside_block_is_dropped():
    """The `#define` line naming the symbol does not count as a reference."""
    text = extern_block('solo') + 'int x;\n'
    out = module_gen._drop_unreferenced_extern_decls(text)
    assert out == 'int x;\n', f"block not dropped cleanly: {out!r}"


def test_extern_one_whole_text_scan():
    """The whole-text count is ONE pass, not a regex per symbol.

    This is the algorithmic half of the fix. Before it, each of the 2,000
    symbols here got its own `re.findall` over the ~400 KB text (seconds
    measured; the real 40 MB closure ran for tens of minutes and could not
    finish inside the suite's 3600 s ceiling). A regression to that shape
    fails here without depending on a wall-clock threshold.
    """
    n = 2000
    body = ''.join(extern_block(f'f{i}') for i in range(n))
    pad = 'int x = 0;\n' * 20000
    text = body + pad
    whole_text_scans = []
    real_findall = module_gen.re.findall

    def recording_findall(pattern, string, flags=0):
        if len(string) > 100000:
            whole_text_scans.append(pattern)
        return real_findall(pattern, string, flags)

    module_gen.re.findall = recording_findall
    try:
        out = module_gen._drop_unreferenced_extern_decls(text)
    finally:
        module_gen.re.findall = real_findall
    assert not whole_text_scans, (
        f"{len(whole_text_scans)} whole-text re.findall call(s): the count "
        "regressed to one scan per symbol")
    assert out == pad, f"blocks not all dropped: {len(out)} bytes left"


def test_weak_unavailable_stub_kept_iff_referenced():
    """The weak 'unavailable in compiled mode' definitions that
    `_gmh_guarded_stub` emits from the utility table are the SAME class as the
    static unimplemented helpers: a body every module used to carry whether or
    not anything named it. A client that imports one small struct grew ~23 KB
    of them (the module-cache gate's object-size line), so they get the same
    keep-iff-named rule. Built with the real emitter, including the
    `#ifndef`-wrapped `Pointer` row."""
    iter_stub = module_gen._gmh_guarded_stub('iter', 'int64_t iter(...);')
    next_stub = module_gen._gmh_guarded_stub('next', 'int64_t next(...);')
    ptr_stub = module_gen._gmh_guarded_stub(
        'Pointer', '#ifndef _MOJO_POINTER_STRUCT_DEF\nint64_t Pointer(...);\n#endif')
    body = 'int64_t r = iter(1);'
    result = module_gen._drop_unreferenced_unimpl_stubs(
        [iter_stub, next_stub, ptr_stub, body])
    assert iter_stub in result, "referenced weak stub 'iter' was dropped"
    assert body in result, "ordinary body text was dropped"
    assert next_stub not in result, "unreferenced weak stub 'next' was kept"
    assert ptr_stub not in result, "unreferenced weak stub 'Pointer' was kept"


def test_weak_unavailable_stub_name_in_own_message_does_not_keep_it():
    """The stub's own `mojo_print` message names it, and that is not a
    reference; neither is a sibling stub's text."""
    alone = module_gen._gmh_guarded_stub('swap', 'void swap(...);')
    other = module_gen._gmh_guarded_stub('chr', 'int64_t chr(...);')
    result = module_gen._drop_unreferenced_unimpl_stubs([alone, other])
    assert result == [], f"self-naming stubs kept: {result!r}"


if __name__ == '__main__':
    test_weak_unavailable_stub_kept_iff_referenced()
    test_weak_unavailable_stub_name_in_own_message_does_not_keep_it()
    test_all_unref_dropped()
    test_one_ref_def_kept()
    test_size_shrinks()
    test_duplicates_cleaned()
    test_no_refs_all_dropped_when_only_defs()
    test_extern_unreferenced_dropped_referenced_kept()
    test_extern_self_named_only_inside_block_is_dropped()
    test_extern_one_whole_text_scan()
    print('All tests passed')
