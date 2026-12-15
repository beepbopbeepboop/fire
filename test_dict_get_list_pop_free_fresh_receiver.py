"""Regression test: a fresh receiver of `dict.get` / `list.pop` is freed after the read.

`{"a": 1}.get("a", 0)` builds a dict display for ONE get, and `[1, 2, 3].pop()`
builds a list display for ONE pop. The lookup / pop answers a VALUE (an int
copy, a default, a stored value pointer, or a popped element) and keeps
neither the display nor its slot buffer, so the display temp was never released
and leaked on every evaluation -- the containers-and-strings live set of the
2026-12-08c census (`bugs/hard/gate-native-dumpfull.md`, design (1)).

The receiver is freed SHELL-ONLY (`mojo_dict_free` / `mojo_list_free`). Those
release the container and its slot buffer (and a dict's key copies), never the
values or elements: a `str` value or popped element is a pointer the slots
reference, and it outlives the shell. An owned-strings free
(`mojo_list_free_owned_strs`) WOULD dangle a popped owned string
(`"b,a".split(",").pop()`), so it is never used here.

The fresh `char *` KEY of `get` (`d.get(s[1:4], 0)`) is the other leak in the
same call: the lookup reads it once and keeps nothing, so it is freed right after
the read. A named key or receiver (`k = s[1:4]; d.get(k)`, `t = [...]; t.pop()`)
keeps its owner and is not freed.

Built on `gimple_codegen.compile_to_gimple(src)` (no build, no link) for the
shape assertions, and on `test_gimple.program_stdout_linked` for the runtime
check that the freed operands are read correctly across a loop.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gimple_codegen import compile_to_gimple


def _compile(src):
    return compile_to_gimple(src, do_imports=False)


def _lines(c):
    return c.splitlines()


def _temp_from(lines, producer):
    """The (first) temp assigned from `producer (...)`."""
    pat = re.compile(r"\s*(\w+) = %s \(" % re.escape(producer))
    for line in lines:
        m = pat.match(line)
        if m:
            return m.group(1)
    raise AssertionError("no temp from %s in:\n%s" % (producer, "\n".join(lines)))


def _call_args(lines, producer):
    """The argument tuples of each `temp = producer (...)` call, in order."""
    pat = re.compile(r"= %s \((.*)\);" % re.escape(producer))
    out = []
    for line in lines:
        m = pat.search(line)
        if m:
            out.append([a.strip() for a in m.group(1).split(",")])
    assert out, "no %s in:\n%s" % (producer, "\n".join(lines))
    return out


def _free_indices(lines, temp, fn="free"):
    pat = re.compile(r"\b%s \(%s\);" % (re.escape(fn), re.escape(temp)))
    return [i for i, line in enumerate(lines) if pat.search(line)]


def _last_read_index(lines, temp):
    """The last line that mentions `temp` other than a free of it."""
    pat = re.compile(r"\b%s\b" % re.escape(temp))
    hits = [i for i, line in enumerate(lines)
            if pat.search(line) and not re.search(r"\w*free\w* \(%s\);" % re.escape(temp), line)]
    assert hits, "no read of %s in:\n%s" % (temp, "\n".join(lines))
    return hits[-1]


def _assert_freed_once_after_read(lines, temp, fn="free"):
    frees = _free_indices(lines, temp, fn)
    assert len(frees) == 1, (
        "%s (%s) must appear exactly once, found %s:\n%s"
        % (fn, temp, frees, "\n".join(lines)))
    read = _last_read_index(lines, temp)
    assert frees[0] > read, (
        "%s (%s) at line %d precedes the read at line %d:\n%s"
        % (fn, temp, frees[0], read, "\n".join(lines)))


def _assert_not_freed_by_the_read(lines, temp):
    """No free of `temp` lands before its last read. A NAME is freed by its
    owner's scope-exit cleanup, which runs after every read; what must not
    happen is the read's consumer freeing a value it does not own."""
    read = _last_read_index(lines, temp)
    for fn in ("free", "mojo_dict_free", "mojo_dict_destroy", "mojo_list_free",
               "mojo_list_destroy", "mojo_list_free_owned_strs"):
        early = [i for i in _free_indices(lines, temp, fn) if i < read]
        assert early == [], (
            "%s (%s) freed before its read at line %d:\n%s"
            % (fn, temp, read, "\n".join(lines)))


def test_get_of_int_display_frees_the_dict_after_the_lookup():
    lines = _lines(_compile(
        'def f() -> int:\n'
        '    return {"a": 1}.get("a", 0)\n'))
    tmp = _temp_from(lines, "mojo_dict_new")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_dict_free")


def test_pop_of_int_display_frees_the_list_after_the_pop():
    lines = _lines(_compile(
        'def f() -> int:\n'
        '    return [1, 2, 3].pop()\n'))
    tmp = _temp_from(lines, "mojo_list_new")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_list_free")


def test_get_of_str_display_frees_the_dict_shell_only():
    # A str value is a pointer the dict's slots reference, not storage the
    # dict owns: the shell free (mojo_dict_free) leaves it valid.
    lines = _lines(_compile(
        'def f() -> str:\n'
        '    return {"a": "x"}.get("a", "y")\n'))
    tmp = _temp_from(lines, "mojo_dict_new")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_dict_free")


def test_pop_of_str_display_frees_the_list_shell_only():
    lines = _lines(_compile(
        'def f() -> str:\n'
        '    return ["x", "y"].pop()\n'))
    tmp = _temp_from(lines, "mojo_list_new")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_list_free")


def test_pop_of_owned_strings_never_uses_the_owned_free():
    # The split result OWNS its strings and the popped one is returned: the
    # owned-strings free would dangle it. The shell free is safe.
    lines = _lines(_compile(
        'def f() -> str:\n'
        '    return "b,a".split(",").pop()\n'))
    tmp = _temp_from(lines, "mojo_str_split")
    assert _free_indices(lines, tmp, fn="mojo_list_free_owned_strs") == [], "\n".join(lines)
    # The shell free is safe for the popped string, so it is emitted once,
    # after the pop.
    _assert_freed_once_after_read(lines, tmp, fn="mojo_list_free")


def test_get_with_fresh_str_key_frees_the_key_after_the_lookup():
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    d = {"abc": 1}\n'
        '    return d.get(s[1:4], 0)\n'))
    (args,) = _call_args(lines, "mojo_dict_get_int_or")
    key = args[1]
    _assert_freed_once_after_read(lines, key)


def test_named_dict_receiver_and_named_key_are_not_freed():
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    d = {"abc": 1}\n'
        '    k = s[1:4]\n'
        '    return d.get(k, 0)\n'))
    (args,) = _call_args(lines, "mojo_dict_get_int_or")
    dict_tmp, key_tmp = args[0], args[1]
    _assert_not_freed_by_the_read(lines,dict_tmp)
    _assert_not_freed_by_the_read(lines,key_tmp)


def test_named_list_receiver_is_not_freed_and_pop_still_shrinks_it():
    lines = _lines(_compile(
        'def f() -> int:\n'
        '    t = [1, 2, 3]\n'
        '    return t.pop()\n'))
    # A named list is a stack-declared MojoList (`t = _t2`), so the receiver is
    # the first argument of the pop itself.
    (args,) = _call_args(lines, "mojo_list_pop_at")
    _assert_not_freed_by_the_read(lines, args[0])


def test_get_preserves_struct_pointer_value_with_string_default():
    # `dict.get(k, 'char *')` on a dict whose value domain is a struct
    # pointer (known non-scalar) must return the stored object pointer on a
    # hit, not its decimal address. `mojo_cstr_or_int_str` on the raw word
    # turned the pointer into the string "4386977824", so the consumer's
    # `isinstance`/field read saw text instead of the object: the compiled
    # compiler's `gen.var_types.get(name, 'char *')` fed `_elem_name` a
    # text pointer and emitted the wrong loop-target cast in funcs/32.
    from test_gimple import program_stdout_linked
    src = '''
class Type:
    def __init__(self, name: str):
        self.name: str = name

def _elem_name(elem) -> str:
    if isinstance(elem, Type):
        return elem.name
    return str(elem)

def main():
    var_types = {}
    var_types['x'] = Type('int64_t')
    vt = _elem_name(var_types.get('x', 'char *'))
    print(vt)
    print(vt == 'int64_t')
main()
'''
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.strip().splitlines() == ['int64_t', 'True'], stdout


def test_get_preserves_struct_pointer_through_dict_parameter_with_string_default():
    # Same pointer-preserving `dict.get` contract through a FUNCTION
    # PARAMETER: `d = {}; d['x'] = Type(...)` is an empty-literal default
    # (`int64_t` storage marker) followed by a struct-pointer store. The
    # cross-call dict-value scan must let the pointer replace that marker
    # (the same rule `_join_dict_store` applies at codegen time), or the
    # callee's parameter is typed int64_t and `d.get(k, 'char *')` goes
    # through `mojo_cstr_or_int_str`, printing the object pointer's decimal
    # address where CPython returns the object.
    from test_gimple import program_stdout_linked
    src = '''
class Type:
    def __init__(self, name: str):
        self.name: str = name

def pick(d, k):
    return d.get(k, 'char *')

def _elem_name(elem) -> str:
    if isinstance(elem, Type):
        return elem.name
    return str(elem)

def main():
    var_types = {}
    var_types['x'] = Type('int64_t')
    vt = _elem_name(pick(var_types, 'x'))
    print(vt)
    print(vt == 'int64_t')
main()
'''
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.strip().splitlines() == ['int64_t', 'True'], stdout


def test_get_preserves_struct_pointer_default_with_string_value_domain():
    # The DEFAULT arm of the same contract: `d.get(k, <struct pointer>)` over
    # a str-valued dict returns a `char *` result, and the pointer-valued
    # default must keep its bits rather than be rendered as its decimal
    # address by `mojo_cstr_or_int_str`. `_elem_name` hides the consumer's
    # static `char *` view so the runtime tag check sees the object pointer.
    # The fallback arm returns the untyped word as the result's `char *`
    # directly (`return elem`): it deliberately does not call `str(elem)`,
    # whose `mojo_boxed_is_str` word check needs string-literal pool
    # registration and would make this default-arm pin fail for an unrelated
    # reason if that registration is missing on master.
    from test_gimple import program_stdout_linked
    src = '''
class Type:
    def __init__(self, name: str):
        self.name: str = name

def make_type() -> Type:
    return Type('int64_t')

def _elem_name(elem) -> str:
    if isinstance(elem, Type):
        return elem.name
    return elem

def main():
    d = {'a': 'x'}
    print(_elem_name(d.get('z', make_type())))
    print(_elem_name(d.get('a', make_type())))
main()
'''
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.strip().splitlines() == ['int64_t', 'x'], stdout


def test_get_str_dict_keeps_scalar_alias_default_as_text():
    # A scalar default that is not one of the `int64_t`/`bool`/`double`/`str`
    # special cases (here an `Int32` function result) must still be rendered
    # as TEXT when the result slot is `char *`; casting its bits to `void *`
    # makes `mojo_print` dereference the integer as an address (this exited
    # 139 on 1234567). `mojo_print` special-cases values below 0x10000 as
    # small ints, so use a value outside that window.
    from test_gimple import program_stdout_linked
    src = '''
def g() -> Int32:
    return 1234567

def main():
    d = {'a': 'x'}
    print(d.get('a', g()))
    print(d.get('z', g()))
main()
'''
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.strip().splitlines() == ['x', '1234567'], stdout


def test_pop_struct_dict_keeps_same_type_default():
    # `dict.pop(k, default)` on a struct-valued dict with a default of the
    # dict's OWN value type (`Type *` on both sides) must answer the stored
    # object on a hit and the default object on a miss. The pop lowering
    # refused EVERY untagged default (`_pop_tagged_ok` is False for a struct
    # pointer) without asking whether the default's domain matches the
    # slot's, even though the word path below the refusal already pops the
    # raw int64_t slot and casts it back to the struct type -- the one path
    # that can carry a struct pointer. Same-domain, so no tagged word is
    # needed and no second domain has to ride in the result.
    from test_gimple import program_stdout_linked
    src = '''
class Type:
    def __init__(self, name: str):
        self.name: str = name

def _elem_name(elem) -> str:
    if isinstance(elem, Type):
        return elem.name
    return str(elem)

def main():
    var_types = {}
    var_types['x'] = Type('hitname')
    print(_elem_name(var_types.pop('x', Type('fallback'))))
    print(_elem_name(var_types.pop('z', Type('fallback'))))
main()
'''
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.strip().splitlines() == ['hitname', 'fallback'], stdout


def test_runtime_get_and_pop_read_the_same_values_as_cpython():
    # The freed displays are read by the lookup/pop before the free: a linked
    # 1000-iteration run prints the CPython answers, including a pop that
    # empties a fresh single-element display every time.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    total = 0\n'
           '    s = "xabcx"\n'
           '    d = {"abc": 1}\n'
           '    for i in range(1000):\n'
           '        total = total + {"a": i}.get("a", 0)\n'
           '        total = total + [i, 1, 2].pop()\n'
           '        total = total + [i].pop()\n'
           '        total = total + {"k": 3}.get("zz", 7)\n'
           '        total = total + d.get(s[1:4], 0)\n'
           '    print(total)\n'
           '    print({"a": "x"}.get("a", "y"))\n'
           '    print(["p", "q"].pop())\n'
           '    print({"a": "x"}.get("b", "y"))\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # Per iteration: {"a": i}.get -> i ; [i, 1, 2].pop() -> 2 ; [i].pop() -> i ;
    # {"k": 3}.get("zz", 7) -> 7 ; d.get("abc", 0) -> 1.
    expected_total = sum(i + 2 + i + 7 + 1 for i in range(1000))
    lines = stdout.strip().splitlines()
    assert lines == [str(expected_total), "x", "q", "y"], stdout
