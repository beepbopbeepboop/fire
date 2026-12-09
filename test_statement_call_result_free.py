#!/usr/bin/env python3
"""A bare, value-discarding statement call frees a FRESH result.

`gimple_codegen` records a proven-fresh call result in `gen._fresh_vals`
(`analyze_returns_fresh` for this module's own functions, the runtime tables
`_FRESH_STRING_RETURNS` / `_FRESH_CONTAINER_RETURNS` for the runtime's), but
`emit_stmts._gen_stmt_ExprStmt` never consulted it: a user function's result
was not even NAMED (the general path handed `_emit_call` an empty result
slot, emitting `make ();`), and a method call's temp (`"ab".upper()`) was
bound and then dropped. Both leaked the whole value on every call.

These checks are codegen-only (no gcc, no link):

  - `make()` in statement position binds its result and frees it
    (`mojo_list_free` for a list);
  - a statement `"ab".upper()` frees its fresh string temp;
  - `x = make()` does NOT free at the call site — the value is owned by `x`
    and released once at function exit (so the test cannot pass by freeing a
    bound value);
  - `print(1)` and a bare call to a function with no fresh return (`g()`)
    add no free at all.

Run: python3 test_statement_call_result_free.py
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gimple_codegen  # noqa: E402

_FREE_STMT = re.compile(r'^(?:mojo_list_free(?:_owned_strs)?|free) \((?P<val>[^)]*)\);$')


def _main_body(c_code: str) -> list:
    """The statement lines of `_gimple_main`, as written (no `#line`
    directives, blanks, or the entry prologue)."""
    lines = c_code.splitlines()
    try:
        start = next(i for i, ln in enumerate(lines)
                     if ln.startswith('int64_t _gimple_main (void)'))
    except StopIteration:  # pragma: no cover - a missing entry is a failure below
        return []
    body = []
    for ln in lines[start + 1:]:
        if ln == '}':
            break
        s = ln.strip()
        if not s or s.startswith('#line') or s == '_mojo_classattr_init ();' or s == '{':
            continue
        body.append(s)
    return body


def _free_after(body: list, call_re: str, free_re: str, what: str,
                failures: list) -> None:
    """The call line matching `call_re` must be followed immediately by a
    free statement matching `free_re` for the SAME temp."""
    for i, line in enumerate(body):
        m = re.match(call_re, line)
        if m:
            val = m.group('val')
            want = free_re.format(val=val)
            if i + 1 >= len(body) or body[i + 1] != want:
                failures.append(
                    f'{what}: line {line!r} is not followed by {want!r} '
                    f'(next is {body[i + 1] if i + 1 < len(body) else "EOF"!r})')
            return
    failures.append(f'{what}: no call line matching {call_re!r} in main '
                    f'(body: {body!r})')


def _free_statements(body: list) -> list:
    return [ln for ln in body if _FREE_STMT.match(ln)]


REPRO = """\
def make():
    return [1, 2]

def main():
    make()
    "ab".upper()
    print(1)
"""


def test_fresh_statement_results_are_freed() -> None:
    c = gimple_codegen.compile_to_gimple(REPRO, do_imports=False,
                                         filename='stmt_call_free.py')
    body = _main_body(c)
    failures = []
    # The user function's fresh list result: bound, then freed.
    if 'make ();' in body:
        failures.append('make() is still a void statement call (`make ();`)')
    _free_after(body, r'^(?P<val>\w+) = make \(\);$',
                'mojo_list_free ({val});', 'make()', failures)
    # A fresh STRING result, reached through the method-call fall-through.
    _free_after(body, r'^(?P<val>\w+) = string_upper \(\w+\);$',
                'free ({val});', '"ab".upper()', failures)
    # print(1) contributes no result temp of its own (only the transient
    # decimal conversion, released by `mojo_cstr_or_int_release`).
    frees = _free_statements(body)
    if len(frees) != 2:
        failures.append(f'expected exactly the two result frees, got {frees!r}')
    if failures:
        raise AssertionError('\n  ' + '\n  '.join(failures))


BOUND = """\
def make():
    return [1, 2]

def main():
    x = make()
    print(len(x))
"""


def test_a_bound_result_is_not_freed_at_the_call() -> None:
    c = gimple_codegen.compile_to_gimple(BOUND, do_imports=False,
                                         filename='stmt_call_bound.py')
    body = _main_body(c)
    failures = []
    call = next((i for i, ln in enumerate(body)
                 if re.match(r'^\w+ = make \(\);$', ln)), None)
    if call is None:
        failures.append(f'no `T = make ();` in main (body: {body!r})')
    else:
        val = body[call].split(' = ')[0]
        # `x = <the call's temp>` is the very next statement: nothing freed
        # the value between the call and the binding.
        if body[call + 1] != f'x = {val};':
            failures.append(
                f'{body[call]!r} is not followed by the binding '
                f'"x = {val};" (next is {body[call + 1]!r})')
        # Exactly one release: the function-exit free of `x`, made from the
        # name, not from the call's temp.
        frees = _free_statements(body)
        if frees != ['mojo_list_free (x);']:
            failures.append(
                f'expected exactly the exit free of `x`, got {frees!r}')
    if failures:
        raise AssertionError('\n  ' + '\n  '.join(failures))


NON_FRESH = """\
def g():
    print(2)

def main():
    g()
    print(1)
"""


def test_no_free_for_a_void_or_plain_result() -> None:
    c = gimple_codegen.compile_to_gimple(NON_FRESH, do_imports=False,
                                         filename='stmt_call_void.py')
    body = _main_body(c)
    frees = _free_statements(body)
    if frees:
        raise AssertionError(
            f'a void statement call / print added frees: {frees!r}')
    if 'g ();' not in body:
        raise AssertionError(f'g() was not lowered (body: {body!r})')


if __name__ == '__main__':
    test_fresh_statement_results_are_freed()
    test_a_bound_result_is_not_freed_at_the_call()
    test_no_free_for_a_void_or_plain_result()
    print('PASS')
