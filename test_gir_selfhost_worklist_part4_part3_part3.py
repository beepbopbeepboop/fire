#!/usr/bin/env python3
"""Regression: the `_bool_valued` record and lookup sides key by the name's TEXT.

The self-hosted compiler records `'i'` for a list-literal slot that is a NAME
bound to a bool (`x = True` then `[x]`), where the reference records `'b'`
(the self-hosted None/bool list-slot-kinds bug, fixed by 7477c2c07). The slot kind
comes from `is_python_bool_expr` (mojo/middle/exprtypes.py), and for a bare
name its only evidence is `gen._bool_valued`, written by
`_record_bool_valued` (mojo/backend_gimple/emit_stmts.py). Both sides compared
the RAW `name` attribute and tested membership with a bare `in`: on the
self-hosted compiled path the two reads of a name (the record side's target
read at the store, the lookup side's `IdentExpr.name` at the use) can hand
back erased int64 handles that only compare equal once routed through the
backend's static str view -- `fire_compiler._as_str`, whose `-> str`
annotation is the point (see its docstring, and `_name_set_has` for the same
class of defect) -- and a bare `member in set` test is lowered as a LIST
membership over the set header (the defect `_name_set_has` was written for).
Every other lookup in the same predicate already went through `_as_str` /
`_name_set_has`; these did not, and neither did the record side. The
`__mojo_box_new_i64` / `__mojo_box_get_i64` helper-name comparisons and the
`bool(x)` arm's type lookup read the same erased handles raw.

On the reference path `_as_str`/`_as_set` are identities, so the flip is
invisible to a reference-path test -- the bug doc says exactly this, and the
done-when proof remains the self-hosted binary's `.ci`
(`test_gir_selfhost_worklist_part4_part3.py`, which needs SELFHOST_OUT). This
test closes the Python-level gap by MODELLING the compiled path: it replaces
the `_as_str` view in both modules with a normalizing stand-in (an erased
handle -> its text, anything else passes through), then exercises the REAL
record -> lookup round trip. Before the fix the raw handles miss the set and
the predicate answers False (the `'i'` slot); after the fix both sides key by
text and it answers True (the `'b'` slot). The reference-path controls at the
end run on the real identity views and pin that the fix changes nothing there.

Run:  python3 test_gir_selfhost_worklist_part4_part3_part3.py   (exit 0 = pass)
"""
import contextlib
import os
import sys
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from fire_compiler import CallExpr, BoolLiteral, IdentExpr, IntLiteral  # noqa: E402
from mojo.backend_gimple import emit_stmts  # noqa: E402
from mojo.middle import exprtypes  # noqa: E402

FAILURES: list = []


def check(label: str, got, want) -> None:
    if got != want:
        FAILURES.append(f"{label}: got {got!r}, want {want!r}")


class _Gen:
    """Minimal stand-in for GimpleGen: only the tables the predicate reads on
    the shapes below -- `_bool_valued`, `func_return_types` (the CallExpr arm
    reads it raw), `_locally_binds_name` (the `bool(x)` arm), plus the
    `_quick_type` fallthrough every node no arm claims lands on."""

    def __init__(self):
        self._bool_valued = set()
        self.func_return_types = {}

    def _quick_type(self, node):
        return 'int64_t'

    def _locally_binds_name(self, name):
        return False


class _Erased:
    """A name the compiled backend erased to an int64 handle: two reads of
    the same source name hand back DIFFERENT instances that only compare
    equal through the backend's static str view."""

    __slots__ = ('text',)

    def __init__(self, text: str):
        self.text = text


def _compiled_str_view(v):
    """The compiled backend's static str view: an erased handle normalizes
    to its text; a value already in text form passes through."""
    if isinstance(v, _Erased):
        return v.text
    return v


@contextlib.contextmanager
def _compiled_path_views():
    """Install the normalizing view in both modules that touch the key.
    (`exprtypes._as_str` and `emit_stmts._as_str` are separate module
    bindings of the same function, so both must be replaced.)"""
    saved = (exprtypes._as_str, emit_stmts._as_str)
    exprtypes._as_str = _compiled_str_view
    emit_stmts._as_str = _compiled_str_view
    try:
        yield
    finally:
        exprtypes._as_str, emit_stmts._as_str = saved


SET_VIEW_CALLS: list = []


def _recording_set_view(v):
    """Stand-in for the compiled backend's `_as_set` view. Identity, but it
    records that the set was viewed, so the test can tell that the lookup and
    the record side reach the `_bool_valued` set THROUGH the view (the
    compiled-path membership defect is a bare `in` over the set header)."""
    SET_VIEW_CALLS.append(v)
    return v


@contextlib.contextmanager
def _set_views_recorded():
    # create=True: on a tree where a module has no `_as_set` binding the
    # check must report "0 calls" as a FAIL, not die at setup.
    with mock.patch.object(exprtypes, '_as_set', _recording_set_view, create=True), \
            mock.patch.object(emit_stmts, '_as_set', _recording_set_view, create=True):
        yield


def _record_and_read(gen, text: str, value):
    """The real round trip with TWO reads of one source name -- the record
    side's handle at the store and the lookup side's handle at the use are
    different instances, exactly as two erased reads on the compiled path
    are. (`_bool_valued` membership must survive that: it keys by the name's
    text, not by the handle.)"""
    emit_stmts._record_bool_valued(gen, _Erased(text), value)
    return exprtypes.is_python_bool_expr(gen, IdentExpr(_Erased(text)))


def main() -> int:
    # --- the compiled-path model: each positive case flips False -> True --

    # The set view: both the record side (`.add`/`.discard`) and the lookup
    # side (membership) must reach `gen._bool_valued` through `_as_set`. Before
    # the fix neither did, so the count stays 0 and this check fails.
    with _set_views_recorded():
        gen = _Gen()
        emit_stmts._record_bool_valued(gen, 'x', BoolLiteral(True))
        exprtypes.is_python_bool_expr(gen, IdentExpr('x'))
        check("set view: record + lookup both go through _as_set",
              len(SET_VIEW_CALLS) >= 2, True)

    with _compiled_path_views():
        # `x = True` then a bare use of `x` (the doc's measurement row 3:
        # the `_bool_valued` key mismatch). The two reads are two handles;
        # `_record_and_read` models that.
        check("compiled: x = True; [x] records a bool",
              _record_and_read(_Gen(), 'x', BoolLiteral(True)), True)

        # The boxed read of a recorded name: `__mojo_box_get_i64(n)`.
        gen = _Gen()
        emit_stmts._record_bool_valued(gen, _Erased('n'), BoolLiteral(True))
        boxed = CallExpr(func=IdentExpr('__mojo_box_get_i64'),
                         args=[IdentExpr(_Erased('n'))])
        check("compiled: __mojo_box_get_i64(n) reads a bool",
              exprtypes.is_python_bool_expr(gen, boxed), True)

        # The record side looks through the first binding's box:
        # `y = __mojo_box_new_i64(True)` records `y`.
        check("compiled: box_new_i64(True) records a bool",
              _record_and_read(_Gen(), 'y',
                               CallExpr(func=IdentExpr('__mojo_box_new_i64'),
                                        args=[BoolLiteral(True)])), True)

        # The box-helper NAMES are compared too: on the compiled path the
        # `func.name` read of `__mojo_box_new_i64` / `__mojo_box_get_i64` is
        # an erased handle, so a raw `==` misses the helper and the bool arm
        # answers False. Both comparisons must go through the text view.
        check("compiled: box_new_i64 helper name (erased) records a bool",
              _record_and_read(_Gen(), 'z',
                               CallExpr(func=IdentExpr(_Erased('__mojo_box_new_i64')),
                                        args=[BoolLiteral(True)])), True)
        gen = _Gen()
        emit_stmts._record_bool_valued(gen, _Erased('n'), BoolLiteral(True))
        boxed_erased = CallExpr(func=IdentExpr(_Erased('__mojo_box_get_i64')),
                                args=[IdentExpr(_Erased('n'))])
        check("compiled: __mojo_box_get_i64 helper name (erased) reads a bool",
              exprtypes.is_python_bool_expr(gen, boxed_erased), True)

        # `bool(x)`: the builtin arm feeds `func.name` into the C++-bool type
        # lookup raw; an erased handle misses (or raises in the type view).
        check("compiled: bool(x) with an erased helper name is a bool",
              exprtypes.is_python_bool_expr(
                  _Gen(), CallExpr(func=IdentExpr(_Erased('bool')),
                                   args=[IntLiteral(1)])), True)

        # A rebind to an int CLEARS the mark: the discard side is keyed the
        # same way, so record and rebind agree on one key.
        gen = _Gen()
        emit_stmts._record_bool_valued(gen, _Erased('x'), BoolLiteral(True))
        check("compiled: record before rebind reads a bool",
              exprtypes.is_python_bool_expr(gen, IdentExpr(_Erased('x'))), True)
        emit_stmts._record_bool_valued(gen, _Erased('x'), IntLiteral(5))
        check("compiled: rebind to int clears the mark",
              exprtypes.is_python_bool_expr(gen, IdentExpr(_Erased('x'))), False)

    # --- reference-path controls: the real identity views, unchanged ------

    gen = _Gen()
    emit_stmts._record_bool_valued(gen, 'x', BoolLiteral(True))
    check("reference: recorded name reads a bool",
          exprtypes.is_python_bool_expr(gen, IdentExpr('x')), True)
    emit_stmts._record_bool_valued(gen, 'x', IntLiteral(5))
    check("reference: rebind to int clears the mark",
          exprtypes.is_python_bool_expr(gen, IdentExpr('x')), False)
    check("reference: unrecorded name is not a bool",
          exprtypes.is_python_bool_expr(gen, IdentExpr('y')), False)
    check("reference: a bool literal is a bool",
          exprtypes.is_python_bool_expr(_Gen(), BoolLiteral(True)), True)
    check("reference: bool(x) is a bool",
          exprtypes.is_python_bool_expr(
              _Gen(), CallExpr(func=IdentExpr('bool'), args=[IntLiteral(1)])), True)

    if FAILURES:
        for f in FAILURES:
            print("FAIL:", f)
        return 1
    print("PASS: _bool_valued keys by name text on both sides "
          "(compiled-path model flips; reference path unchanged)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
