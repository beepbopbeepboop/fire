#!/usr/bin/env python3
"""Every `_RUNTIME_KINDED_ROW` row carries the WordFacts runtime-kinded flag.

The `_RUNTIME_KINDED_ROW` list-subclass tag does not survive self-hosting: the
compiled compiler lowers `_RUNTIME_KINDED_ROW([...])` to a sentinel 0, so an
`isinstance(row, _RUNTIME_KINDED_ROW)` answers False there. The flag
(`gen._word_mark_runtime_kinded`, read by `gen._word_is_runtime_kinded`) is the
one form that survives, so:

(a) SOURCE AUDIT: no open-coded `gen._struct_slot_kinds[X] = _RUNTIME_KINDED_ROW`
    writer in `emit_calls.py`, `emit_methods.py` or the `_lower_binary_tail`
    concat arms of `emit_exprs.py` lacks its flag -- there are none left to
    lack one: every former pair now routes through
    `mark_runtime_kinded_container(gen, X)`, which makes all three writes
    itself. The audit pins the converted sites exactly so none can silently
    regress to open code: seven helper calls in `emit_calls.py`
    (`GIR_selfhost_worklist-part4-part1-part2`), the helper's own remaining
    writer in `emit_infra.py` (whose call sites, with `emit_methods.py`'s,
    are pinned by `test_open_coded_writers_route_through_helper`), and
    exactly two helper calls in `_lower_binary_tail`. Any writer that does
    remain in a whole file must still be paired, on the same name, with
    `gen._word_mark_runtime_kinded(X)` in the same statement block. The
    floor below counts writers PLUS helper calls so it stays a proof the
    scan is alive as each part converts its sites. The literal-lowering
    writers of `emit_exprs.py` (parts 1-2) are not audited here.

(b) READER CONTRACT: with a hand-built gen whose `_struct_slot_kinds` value is
    the compiled sentinel 0 and whose runtime-kinded flag is set, the in-scope
    readers give the answer a live `_RUNTIME_KINDED_ROW` row gets on the reference
    path: `_list_repr_fn` answers `mojo_repr_list_kinds`,
    `fold_kinds_may_mix` answers True (it used to call `len(set(0))` and crash
    when the flag was the only signal), and `_struct_slot_kind_bytes` answers
    None.

Run:  python3 test_gir_selfhost_worklist_part4_part4.py
"""
import ast
import os
import sys
import types

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from mojo.backend_gimple import emit_infra

BACKEND = os.path.join(ROOT, 'mojo', 'backend_gimple')
WHOLE_FILES = ('emit_calls.py', 'emit_infra.py', 'emit_methods.py')
# (file, function): the concat arms are the only in-scope sites in emit_exprs.py
FUNC_SCOPE = (('emit_exprs.py', '_lower_binary_tail'),)
MARK = '_word_mark_runtime_kinded'
HELPER = 'mark_runtime_kinded_container'
# The seven pairs `GIR_selfhost_worklist-part4-part1-part2` converted in
# emit_calls.py, in source order: `_ch` (itertools.chain), `_res`
# (fnmatch.filter), `res` (the mixed-word element append), `t` (a
# runtime-kinded return) and the three `_slice_slot_kinds` leaves (`t`).
CALLS_HELPER_NAMES = ['_ch', '_res', 'res', 'res', 't', 't', 't', 't']


def _is_runtime_kinded_row(node):
    """`_RUNTIME_KINDED_ROW` or `ginf._RUNTIME_KINDED_ROW`."""
    if isinstance(node, ast.Name):
        return node.id == '_RUNTIME_KINDED_ROW'
    return isinstance(node, ast.Attribute) and node.attr == '_RUNTIME_KINDED_ROW'


def _writer_key(stmt):
    """The NAME `X` of `gen._struct_slot_kinds[X] = _RUNTIME_KINDED_ROW`, else None."""
    if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
        return None
    tgt = stmt.targets[0]
    if not (isinstance(tgt, ast.Subscript)
            and isinstance(tgt.value, ast.Attribute)
            and tgt.value.attr == '_struct_slot_kinds'
            and isinstance(tgt.slice, ast.Name)):
        return None
    if not _is_runtime_kinded_row(stmt.value):
        return None
    return tgt.slice.id


def _is_mark(stmt, key):
    """`gen._word_mark_runtime_kinded(key)` as a bare expression statement."""
    if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)):
        return False
    f = stmt.value.func
    if not (isinstance(f, ast.Attribute) and f.attr == MARK):
        return False
    args = stmt.value.args
    return len(args) == 1 and isinstance(args[0], ast.Name) and args[0].id == key


def _blocks(tree):
    """Every statement list in the tree (function bodies, if/else, loops, ...)."""
    for node in ast.walk(tree):
        for field in ('body', 'orelse', 'finalbody'):
            seq = getattr(node, field, None)
            if isinstance(seq, list) and seq and isinstance(seq[0], ast.stmt):
                yield seq


def _audit(tree, scope=None):
    """Return (sites, unpaired): writers seen, and those with no paired mark.

    A writer is paired when the same statement block carries
    `gen._word_mark_runtime_kinded(<same name>)` within the next three statements.
    """
    sites, unpaired = [], []
    for seq in _blocks(tree):
        for i, stmt in enumerate(seq):
            key = _writer_key(stmt)
            if key is None:
                continue
            sites.append((stmt.lineno, key))
            if not any(_is_mark(s, key) for s in seq[i + 1:i + 4]):
                unpaired.append((stmt.lineno, key))
    return sites, unpaired


def _helper_calls(tree):
    """(lineno, name) for each `mark_runtime_kinded_container(gen, NAME)` call.

    Accepts the `ginf.`-qualified spelling used in `emit_exprs.py` and a bare
    name. Sorted by line so callers can pin the calls in source order.
    """
    calls = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        attr = f.attr if isinstance(f, ast.Attribute) else getattr(f, 'id', None)
        if attr != HELPER:
            continue
        if (len(node.args) == 2
                and isinstance(node.args[0], ast.Name) and node.args[0].id == 'gen'
                and isinstance(node.args[1], ast.Name)):
            calls.append((node.lineno, node.args[1].id))
    return sorted(calls)


def _function_tree(tree, name):
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"function {name} not found")


def test_every_runtime_kinded_writer_is_paired():
    """(a) the source audit: no in-scope `_RUNTIME_KINDED_ROW` row lacks its flag,
    and `emit_calls.py` writes the tag only through the helper."""
    problems, writers, helpers = [], 0, 0
    for fname in WHOLE_FILES:
        with open(os.path.join(BACKEND, fname)) as fh:
            tree = ast.parse(fh.read(), filename=fname)
        sites, unpaired = _audit(tree)
        hcalls = _helper_calls(tree)
        if fname == 'emit_calls.py':
            # part4-part1-part2 converted every open-coded pair in this file;
            # a new writer or a missing helper call means the conversion (or a
            # later edit) regressed.
            assert not sites, (
                f"{fname}: open-coded _RUNTIME_KINDED_ROW writers remain: {sites}")
            assert [name for _ln, name in hcalls] == CALLS_HELPER_NAMES, (
                f"{fname}: expected {HELPER} calls on {CALLS_HELPER_NAMES}, "
                f"saw {hcalls}")
        elif fname == 'emit_infra.py':
            # the helper's own body is the one writer left here: seeing it
            # proves the scan is alive on the file the writers moved into.
            helper = _function_tree(tree, HELPER)
            lo, hi = helper.lineno, helper.end_lineno
            assert any(lo <= ln <= hi for ln, _ in sites), \
                f"{fname}: the audit does not see the helper's writer, the scan is broken"
        else:
            assert sites or hcalls, f"{fname}: the audit found no writers, the scan is broken"
        writers += len(sites)
        helpers += len(hcalls)
        problems += [f"{fname}:{ln} {key}" for ln, key in unpaired]
    for fname, func in FUNC_SCOPE:
        with open(os.path.join(BACKEND, fname)) as fh:
            tree = ast.parse(fh.read(), filename=fname)
        body = _function_tree(tree, func)
        wrapper = ast.Module(body=[body], type_ignores=[])
        sites, unpaired = _audit(wrapper)
        # `_lower_binary_tail` has the two concat arms (fold-mix on `_t`, and the
        # list+list fold on `t`). Both route through the helper, which makes
        # all three writes itself, so no open-coded writer may remain there
        # and the helper must be called exactly twice, once per arm.
        assert len(sites) == 0, f"{fname}:{func}: expected 0 open-coded writers, saw {len(sites)}: {sites}"
        hcalls = _helper_calls(body)
        assert [name for _ln, name in hcalls] == ['_t', 't'], \
            f"{fname}:{func}: expected helper calls on _t then t, saw {hcalls}"
        writers += len(sites)
        helpers += len(hcalls)
        problems += [f"{fname}:{ln} {key} ({func})" for ln, key in unpaired]
    # The floor counts writers AND helper calls: every part of the parent worklist
    # moves a writer from the first column to the second, so the sum only drops
    # if the scan itself has stopped seeing sites.
    assert writers + helpers >= 10, f"audit saw only {writers} writers + {helpers} helper calls"
    assert not problems, "unpaired _RUNTIME_KINDED_ROW writers:\n  " + "\n  ".join(problems)


def test_open_coded_writers_route_through_helper():
    """The open-coded pairs in emit_infra.py / emit_methods.py are the helper's
    job now: the only `_RUNTIME_KINDED_ROW` constructor left in those two files
    is the helper's own body, and the three sites that used to open-code it
    call `mark_runtime_kinded_container` instead. The scan must stay alive while
    doing it, so the helper calls are counted, not inferred from a lowered floor."""
    ctor_sites, helper_calls = 0, 0
    for fname in ('emit_infra.py', 'emit_methods.py'):
        with open(os.path.join(BACKEND, fname)) as fh:
            tree = ast.parse(fh.read(), filename=fname)
        ctor_sites += sum(1 for n in ast.walk(tree)
                          if _writer_key(n) is not None)
        helper_calls += len(_helper_calls(tree))
    assert ctor_sites == 1, f"expected only the helper's writer, saw {ctor_sites}"
    assert helper_calls == 3, f"expected 3 helper call sites, saw {helper_calls}"


def _compiled_gen(name, flagged):
    """A gen as the compiled compiler presents a `_RUNTIME_KINDED_ROW` row: the
    value is the sentinel 0, and the WordFacts flag is the only truth."""
    return types.SimpleNamespace(
        _struct_slot_kinds={name: 0},
        _elem_types={},
        _nested_elem_types={},
        _tuple_slot_types={},
        _word_has_slot_kinds=lambda n: False,
        _word_is_runtime_kinded=lambda n: flagged and n == name,
    )


def test_list_repr_answers_kinds_for_compiled_sentinel():
    """(b) `_list_repr_fn` routes a sentinel-carrying, flagged list to kinds."""
    gen = _compiled_gen('xs', flagged=True)
    got = emit_infra._list_repr_fn(gen, 'xs')
    assert got == 'mojo_repr_list_kinds', f"got {got!r}"


def test_fold_kinds_sees_flag_on_sentinel_row():
    """(b) a flagged sentinel row is mixed, not an `len(set(0))` crash."""
    gen = _compiled_gen('xs', flagged=True)
    gen._struct_slot_kinds['ys'] = 0
    got = emit_infra.fold_kinds_may_mix(gen, 'xs', 'ys')
    assert got is True, f"got {got!r}"


def test_struct_slot_kind_bytes_is_none_for_flagged_sentinel():
    """(b) a runtime-kinded row has no static table."""
    gen = _compiled_gen('xs', flagged=True)
    got = emit_infra._struct_slot_kind_bytes(gen, 'xs')
    assert got is None, f"got {got!r}"


def _run_all():
    failed = []
    for name, fn in sorted(globals().items()):
        if name.startswith('test_') and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as exc:  # a reader crash is a red test, not an abort
                failed.append(name)
                print(f"FAIL {name}: {type(exc).__name__}: {exc}")
    print(f"{len(failed)} failing" if failed else "all passed")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(_run_all())
