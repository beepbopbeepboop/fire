"""The functions a Python program calls when every value says what it is.

`formal/python_objects.py` compiles a program into calls of these. A value is
one 64-bit word in the format of `formal/number_words.py`, which already tells
a float, an int, a bool, a string and `None` apart, with one more range for a
block on the heap:

        -1970324836974588   a name nothing is bound to
                     …587   the end of an iterator
                     …586   an element a generator expression leaves out
                     …585   NotImplemented
                     …584   a guarded block ended with `break`
                     …583   and one with `continue`
                     …582   a generator stopped at a `yield`
        -1688849860263936+p the object at p

An object is a block of 64-bit words whose first word is its kind:

    5 list, 6 tuple      count, capacity, address of the items
    7 instance           class, one word for each attribute the program names
    8 class              name, base class or 0, the same words
    9 function           id, name, defaults, captured cells
    10 bound method      function, receiver
    11 builtin function  id, name
    12 type              kind of its values
    13 range             start, stop, step
    14 iterator          which, and up to four words of state
    15 property, 16 staticmethod, 17 classmethod     the function
    18 super             class, receiver
    20 slice             start, stop, step
    21 traceback         nothing: only that there is one
    22 text stream       the number of the file
    23 bytes             count, address of them
    30 dict              entries in use, entries made, their capacity, address
                         of the entries (hash, key, value), address of the
                         places by hash, places used
    31 set, 34 frozenset elements, mask, address of the table (hash, element),
                         places used, where `pop` goes on
    36-38 dict_keys, dict_values, dict_items     the dict

A set is the table CPython keeps, with its hashes, because the order it is read
in is what the table gives. A string has another hash in every run there, and
so no order to keep.

A string is a NUL-terminated address, as everywhere on this path. Where a
program can have characters outside ASCII, `_WIDE` replaces the few functions
that go from one character to the next or ask what a character is. Nothing is
freed, like every other block this path allocates.

What CPython raises for stops the program with the exception's name and exit
status 1. What this path cannot answer (an int outside 64 bits, the address in
an object's default repr) stops it too, and says which.

The text is source in the dialect both backends compile, so it exists once and
neither backend knows about it. `P_` stands for `PREFIX`, and the words in
capitals for the numbers in `_WORDS`."""

import builtins
import functools
import math
import re
import unicodedata

import fire_compiler as F

from formal import model as M
from formal import number_words as NW
from formal import python_identity as PI
from formal import object_integers as OI
from formal import python_files as PF
from formal import object_modules
from formal import python_modules as PM
from formal import python_library, python_numbers

PREFIX = M.OBJECT_PREFIX

NONE, FALSE, TRUE = (NW.small_word(v) for v in (None, False, True))
UNBOUND, STOP, SKIP, NOT_IMPLEMENTED, BREAK, CONTINUE, YIELD = (
    NONE + n for n in range(4, 11))
TEXT = -1829587348619264
OBJECT = -1688849860263936
_OBJECT_END = -1548112371908608
#: The words of the integers held in the word itself: `ZERO` + n, between these.
ZERO, SMALLEST, LARGEST = (NW.small_word(0) + n for n in (
    0, 1 - (1 << 49), (1 << 49) - 1))

LIST, TUPLE, INSTANCE, CLASS, FUNCTION, METHOD, BUILTIN, TYPE, RANGE, ITER, \
    PROPERTY, STATIC, CLASSMETHOD, SUPER = range(5, 19)
SLICE, TRACEBACK, STREAM, BYTES = 20, 21, 22, 23
DICT, SET, FROZENSET, KEYS, VALUES, ITEMS = 30, 31, 34, 36, 37, 38
_WORDS = {
    "NONE": NONE, "FALSE": FALSE, "TRUE": TRUE, "UNBOUND": UNBOUND,
    "STOP": STOP, "SKIP": SKIP, "BREAK": BREAK, "CONTINUE": CONTINUE,
    "YIELD": YIELD,
    "NOT_IMPLEMENTED": NOT_IMPLEMENTED, "TEXT": TEXT, "OBJECT": OBJECT,
    "OBJECT_END": _OBJECT_END, "ZERO": ZERO, "SMALLEST": SMALLEST,
    "LARGEST": LARGEST,
    **dict(zip(("SMALL_FROM", "SMALL_TO"), PI.smallest_and_largest())),
    # In 64-bit words, for `P_get`: the object at p is `OBJECT` + p.
    "OBJECT_WORDS": -OBJECT // 8}

#: The kinds of value, as `P_kind` answers them, and the name of each type.
TYPE_NAMES = {0: "NoneType", 1: "bool", 2: "int", 3: "float", 4: "str",
              LIST: "list", TUPLE: "tuple", CLASS: "type",
              FUNCTION: "function", METHOD: "method",
              BUILTIN: "builtin_function_or_method", TYPE: "type",
              RANGE: "range", 19: "NotImplementedType", SLICE: "slice",
              TRACEBACK: "traceback", STREAM: "_io.TextIOWrapper",
              BYTES: "bytes", DICT: "dict", SET: "set",
              33: "object", FROZENSET: "frozenset", 35: "complex",
              KEYS: "dict_keys", VALUES: "dict_values", ITEMS: "dict_items"}

_SOURCE = r'''
def P_load(p: UnsafePointer[Int64], i: Int) -> Int:
    return p[i]

def P_store(p: UnsafePointer[Int64], i: Int, v: Int) -> Int:
    p[i] = v
    return p

def P_block(n: Int) -> UnsafePointer[Int64]:
    var cell: UnsafePointer[Int64] = malloc(n * 8 + 8)
    if cell == 0:
        P_die("MemoryError")
    return cell

def P_bytes(n: Int) -> UnsafePointer[UInt8]:
    var cell: UnsafePointer[UInt8] = malloc(n + 1)
    if cell == 0:
        P_die("MemoryError")
    return cell

def P_byte(p: UnsafePointer[UInt8], i: Int) -> Int:
    return Int(p[i])

def P_set_byte(p: UnsafePointer[UInt8], i: Int, v: Int) -> Int:
    p[i] = v
    return p

def P_write(s: String) -> Int:
    print(s, end="")
    return NONE

def P_say(s: String) -> Int:
    return TEXT + _fire_num_word(s)

def P_die(why: String) -> Int:
    P_write_error(_fire_num_word(why))
    external_call["write", Int](2, "\n", 1)
    exit(1)
    return 0

def P_write_error(s: Int) -> Int:
    return external_call["write", Int](2, s, P_length(s))

def P_raise(name: Int, why: Int) -> Int:
    if P_byte(why, 0) == 0:
        return P_throw_with(name, UNBOUND, why)
    return P_throw_with(name, P_lit(why), why)

def P_die_of(name: Int, why: Int) -> Int:
    if P_byte(why, 0) == 0:
        P_die(name)
    P_die(P_cat(P_cat(name, _fire_num_word(": ")), why))
    return NONE

def P_inexact(name: String, why: Int) -> Int:
    return P_throw_with(_fire_num_word(name), SKIP, why)

def P_length(s: Int) -> Int:
    return external_call["strlen", Int](s)

def P_copy_bytes(to: Int, at: Int, s: Int, start: Int, n: Int) -> Int:
    external_call["memcpy", Int](to + at, s + start, n)
    return to

def P_cat(a: Int, b: Int) -> Int:
    n: Int = P_length(a)
    m: Int = P_length(b)
    t: Int = P_bytes(n + m)
    P_copy_bytes(t, 0, a, 0, n)
    P_copy_bytes(t, n, b, 0, m)
    P_set_byte(t, n + m, 0)
    return t

def P_part(s: Int, start: Int, stop: Int) -> Int:
    n: Int = stop - start
    if n < 0:
        n = 0
    t: Int = P_bytes(n)
    P_copy_bytes(t, 0, s, start, n)
    P_set_byte(t, n, 0)
    return t

def P_same_text(a: Int, b: Int) -> Bool:
    return external_call["strcmp", Int32](a, b) == 0

def P_text_order(a: Int, b: Int) -> Int:
    return external_call["strcmp", Int32](a, b)

def P_chars(s: Int) -> Int:
    return P_length(s)

def P_offset(s: Int, i: Int) -> Int:
    return i

def P_index_at(s: Int, at: Int) -> Int:
    return at

def P_after(s: Int, at: Int) -> Int:
    return at + 1

def P_before(s: Int, at: Int) -> Int:
    return at - 1

def P_code(s: Int, at: Int) -> Int:
    return P_byte(s, at)

def P_put_code(b: Int, c: Int) -> Int:
    return P_put(b, c)

def P_escaped(s: Int) -> Int:
    return s

def P_lit(s: Int) -> Int:
    return TEXT + s

def P_text(w: Int) -> Int:
    return w - TEXT

def P_builder() -> Int:
    b: Int = P_block(3)
    P_store(b, 0, P_bytes(32))
    P_store(b, 1, 0)
    P_store(b, 2, 32)
    return b

def P_room(b: Int, n: Int) -> Int:
    held: Int = P_load(b, 1)
    cap: Int = P_load(b, 2)
    if held + n > cap:
        while held + n > cap:
            cap = cap * 2
        t: Int = P_bytes(cap)
        P_copy_bytes(t, 0, P_load(b, 0), 0, held)
        P_store(b, 0, t)
        P_store(b, 2, cap)
    P_store(b, 1, held + n)
    return held

def P_put(b: Int, c: Int) -> Int:
    at: Int = P_room(b, 1)
    P_set_byte(P_load(b, 0), at, c)
    return b

def P_puts(b: Int, s: Int) -> Int:
    n: Int = P_length(s)
    at: Int = P_room(b, n)
    P_copy_bytes(P_load(b, 0), at, s, 0, n)
    return b

def P_built(b: Int) -> Int:
    P_set_byte(P_load(b, 0), P_load(b, 1), 0)
    return P_load(b, 0)

def P_int(n: Int) -> Int:
    if n > -562949953421312 and n < 562949953421312:
        return ZERO + n
    return _fire_num_word(_fire_num_of_int(n))

def P_bool(b: Bool) -> Int:
    if b:
        return TRUE
    return FALSE

def P_float(x: Float64) -> Int:
    if x != x:
        return 9221120237041090560
    return _fire_num_word(x)

def P_num(w: Int) -> Int:
    if w >= SMALLEST and w <= LARGEST:
        return w - ZERO
    if w >= OBJECT and w < OBJECT_END:
        P_die("an integer past 64 bits is not lowered on this path in this place")
    return _fire_num_int(w)

def P_is_object(w: Int) -> Bool:
    return w >= OBJECT and w < OBJECT_END

def P_new(kind: Int, n: Int) -> Int:
    p: Int = P_block(n + 1)
    P_store(p, 0, kind)
    return OBJECT + p

def P_get(w: UnsafePointer[Int64], i: Int) -> Int:
    return w[i + OBJECT_WORDS]

def P_set(w: UnsafePointer[Int64], i: Int, v: Int) -> Int:
    w[i + OBJECT_WORDS] = v
    return w

def P_kind(w: Int) -> Int:
    if w >= 0 or w < NONE:
        return 3
    if w >= OBJECT_END:
        return 2
    if w >= OBJECT:
        return P_get(w, 0)
    if w >= TEXT and w < OBJECT:
        return 4
    if w == NONE:
        return 0
    if w == TRUE or w == FALSE:
        return 1
    if w == NOT_IMPLEMENTED:
        return 19
    if w < TEXT:
        P_die("a word that is no value was read")
    return 2

def P_is_whole(k: Int) -> Bool:
    return k == 1 or k == 2

def P_is_number(k: Int) -> Bool:
    return k >= 1 and k <= 3

def P_are_floats(a: Int, b: Int) -> Bool:
    return (a >= 0 or a < NONE) and (b >= 0 or b < NONE)

def P_double(w: Int) -> Float64:
    if P_is_big(w):
        return P_big_double(w)
    return _fire_num_to_float(w)

{KIND_NAMES}
def P_type_name(w: Int) -> Int:
    k: Int = P_kind(w)
    if k == 7:
        return P_get(P_get(w, 1), 1)
    return P_kind_name(k)

def P_wrong(head: Int, a: Int, middle: Int, b: Int, tail: Int) -> Int:
    if P_kind(a) == 14 or b != UNBOUND and P_kind(b) == 14:
        return P_wrongly(head, a, middle, b, tail)
    return P_raise(_fire_num_word("TypeError"), P_wrong_text(head, a, middle, b, tail))

def P_wrongly(head: Int, a: Int, middle: Int, b: Int, tail: Int) -> Int:
    return P_inexact("TypeError", P_wrong_text(head, a, middle, b, tail))

def P_wrong_text(head: Int, a: Int, middle: Int, b: Int, tail: Int) -> Int:
    t: Int = P_builder()
    P_puts(t, head)
    P_puts(t, P_said_type(a))
    P_puts(t, middle)
    if b != UNBOUND:
        P_puts(t, P_said_type(b))
    P_puts(t, tail)
    return P_built(t)

def P_no_operator(op: Int, a: Int, b: Int) -> Int:
    head: Int = P_cat(P_cat(_fire_num_word("unsupported operand type(s) for "), op), _fire_num_word(": '"))
    return P_wrong(head, a, _fire_num_word("' and '"), b, _fire_num_word("'"))

def P_operate_by(op: Int, sign: Int, a: Int, b: Int) -> Int:
    r: Int = P_special_operator(op, a, b)
    if r == UNBOUND:
        return P_no_operator(sign, a, b)
    return r

def P_matmul(a: Int, b: Int) -> Int:
    return P_operate_by(12, _fire_num_word("@"), a, b)

def P_wrong_place(name: String, before: String, n: Int, middle: String, m: Int, after: String) -> Int:
    t: Int = P_builder()
    P_puts(t, _fire_num_word(before))
    P_puts(t, P_int_text(n))
    P_puts(t, _fire_num_word(middle))
    if m >= 0:
        P_puts(t, P_int_text(m))
    P_puts(t, _fire_num_word(after))
    return P_raise(_fire_num_word(name), P_built(t))

def P_error(name: String, why: String) -> Int:
    return P_raise(_fire_num_word(name), _fire_num_word(why))

def P_index_word(w: Int) -> Int:
    if P_find_special(w, 75) == UNBOUND:
        return w
    v: Int = P_by(w, 75, 0, 0, 0)
    if not P_is_whole(P_kind(v)):
        P_wrong(_fire_num_word("__index__ returned non-int (type "), v, _fire_num_word(")"), UNBOUND, _fire_num_word(""))
    return v

def P_index_of(w: Int) -> Int:
    w = P_index_word(w)
    if not P_is_whole(P_kind(w)):
        return P_wrong(_fire_num_word("'"), w, _fire_num_word("' object cannot be interpreted as an integer"), UNBOUND, _fire_num_word(""))
    if P_is_big(w):
        P_inexact("OverflowError", _fire_num_word("cannot fit 'int' into an index-sized integer"))
    return P_num(w)

def P_seq(kind: Int, cap: Int) -> Int:
    w: Int = P_new(kind, 3)
    P_set(w, 1, 0)
    P_set(w, 2, cap)
    P_set(w, 3, P_block(cap))
    return w

def P_push(w: Int, v: Int) -> Int:
    n: Int = P_get(w, 1)
    cap: Int = P_get(w, 2)
    if n >= cap:
        more: Int = cap * 2 + 4
        p: Int = P_block(more)
        external_call["memcpy", Int](p, P_get(w, 3), n * 8)
        P_set(w, 2, more)
        P_set(w, 3, p)
    P_store(P_get(w, 3), n, v)
    P_set(w, 1, n + 1)
    return w

def P_item(w: Int, i: Int) -> Int:
    return P_load(P_get(w, 3), i)

def P_seq_of(kind: Int, v: Int) -> Int:
    out: Int = P_seq(kind, 4)
    P_extend(out, v)
    return out

def P_splice(out: Int, v: Int) -> Int:
    k: Int = P_kind(v)
    if k < 4 or k > 7 and k < 13 or k == 7 and P_find_special(v, 64) == UNBOUND and P_find_special(v, 60) == UNBOUND:
        return P_wrong(_fire_num_word("Value after * must be an iterable, not "), v, _fire_num_word(""), UNBOUND, _fire_num_word(""))
    return P_extend_list(out, v)

def P_extend_list(out: Int, v: Int) -> Int:
    it: Int = v
    if P_kind(v) == 7:
        it = P_iter(v)
        n: Int = P_by(v, 58, 0, 0, 0)
        if n != UNBOUND and P_is_whole(P_kind(n)) and P_whole_order(n, ZERO) < 0:
            P_error("ValueError", "__len__() should return >= 0")
    return P_extend(out, it)

def P_new_list(v: Int) -> Int:
    out: Int = P_seq(5, 4)
    P_extend_list(out, v)
    return out

def P_extend(out: Int, v: Int) -> Int:
    k: Int = P_kind(v)
    if k == 5 or k == 6:
        n: Int = P_get(v, 1)
        i: Int = 0
        while i < n:
            P_push(out, P_item(v, i))
            i = i + 1
        return NONE
    if k == 13:
        P_range_size(v)
    it: Int = P_iter(v)
    e: Int = P_next(it)
    while e != STOP:
        P_push(out, e)
        e = P_next(it)
    return NONE

def P_as_seq(v: Int) -> Int:
    k: Int = P_kind(v)
    if k == 5 or k == 6:
        return v
    return P_seq_of(5, v)

def P_range(start: Int, stop: Int, step: Int) -> Int:
    start = P_index_word(start)
    stop = P_index_word(stop)
    step = P_index_word(step)
    if P_is_far(start) or P_is_far(stop) or P_is_far(step):
        P_index_of(P_step_of(start))
        P_index_of(P_step_of(stop))
        if P_index_of(P_step_of(step)) == 0:
            P_error("ValueError", "range() arg 3 must not be zero")
        return P_wide_range(P_pos(start), P_pos(stop), P_pos(step))
    r: Int = P_new(13, 4)
    P_set(r, 4, 0)
    P_set(r, 1, P_index_of(start))
    P_set(r, 2, P_index_of(stop))
    P_set(r, 3, P_index_of(step))
    if P_get(r, 3) == 0:
        P_error("ValueError", "range() arg 3 must not be zero")
    return r

def P_is_far(w: Int) -> Bool:
    return P_kind(w) == 2 and not P_is_small(w)

def P_step_of(w: Int) -> Int:
    if P_is_big(w):
        return ZERO + 1
    return w

def P_span(start: Int, stop: Int, step: Int) -> Int:
    if step > 0:
        if start >= stop:
            return 0
        return (stop - start - 1) // step + 1
    if start <= stop:
        return 0
    return (start - stop - 1) // (0 - step) + 1

def P_range_len(r: Int) -> Int:
    return P_span(P_get(r, 1), P_get(r, 2), P_get(r, 3))

def P_iterator(which: Int, a: Int, b: Int, c: Int, d: Int) -> Int:
    it: Int = P_new(14, 5)
    P_set(it, 1, which)
    P_set(it, 2, a)
    P_set(it, 3, b)
    P_set(it, 4, c)
    P_set(it, 5, d)
    return it

def P_iter(v: Int) -> Int:
    k: Int = P_kind(v)
    if k == 7:
        it: Int = P_special_iter(v)
        if it != UNBOUND:
            return it
    if k == 14:
        return v
    if k == 5 or k == 6:
        return P_iterator(0, v, 0, 0, 0)
    if k == 4:
        return P_iterator(1, P_text(v), 0, 0, 0)
    if k == 13 and P_get(v, 4) != 0:
        return P_iterator(22, P_range_word(v, 0), P_range_len(v), P_range_word(v, 2), 0)
    if k == 13:
        return P_iterator(2, P_get(v, 1), P_range_len(v), P_get(v, 3), 0)
    if k == 23:
        return P_iterator(0, P_bytes_list(v), 0, 0, 0)
    if k >= 30:
        return P_hashed_iter(v)
    return P_wrong(_fire_num_word("'"), v, _fire_num_word("' object is not iterable"), UNBOUND, _fire_num_word(""))

def P_next(it: Int) -> Int:
    return P_next_at(it - OBJECT, it)

def P_next_at(p: UnsafePointer[Int64], it: Int) -> Int:
    which: Int = p[1]
    a: Int = p[2]
    b: Int = p[3]
    if which == 0:
        if b < 0 or b >= P_get(a, 1):
            p[3] = -1
            return STOP
        p[3] = b + 1
        return P_item(a, b)
    if which == 1:
        if P_byte(a, b) == 0:
            return STOP
        which = P_after(a, b)
        P_set(it, 3, which)
        return P_lit(P_part(a, b, which))
    if which == 2:
        if b <= 0:
            return STOP
        P_set(it, 3, b - 1)
        if b > 1:
            P_set(it, 2, a + P_get(it, 4))
        return P_int(a)
    return P_next_other(it, which, a, b)

def P_enumerate(v: Int, start: Int) -> Int:
    return P_iterator(3, P_iter(v), P_whole_number(start), 0, 0)

def P_reversed(v: Int) -> Int:
    k: Int = P_kind(v)
    if k == 13 and P_get(v, 4) != 0:
        return P_iterator(22, P_range_element(v, P_whole_sub(P_range_word(v, 3), ZERO + 1)), P_range_len(v), P_whole_sub(ZERO, P_range_word(v, 2)), 0)
    if k == 13:
        n: Int = P_range_len(v)
        step: Int = P_get(v, 3)
        if n == 0:
            return P_iterator(2, 0, 0, 1, 0)
        return P_iterator(2, P_get(v, 1) + (n - 1) * step, n, 0 - step, 0)
    if k >= 30:
        return P_hashed_reversed(v)
    if k == 4 or k == 23:
        v = P_seq_of(5, v)
        k = 5
    if P_find_special(v, 71) != UNBOUND:
        return P_by(v, 71, 0, 0, 0)
    if P_find_special(v, 60) != UNBOUND and P_find_special(v, 58) != UNBOUND:
        P_die("reversed() of an object by its __getitem__ is not lowered on this path")
    if k != 5 and k != 6:
        return P_wrong(_fire_num_word("'"), v, _fire_num_word("' object is not reversible"), UNBOUND, _fire_num_word(""))
    return P_iterator(4, v, P_get(v, 1) - 1, 0, 0)

def P_iters(vs: Int) -> Int:
    n: Int = P_get(vs, 1)
    out: Int = P_seq(5, n)
    i: Int = 0
    while i < n:
        P_push(out, P_iter(P_item(vs, i)))
        i = i + 1
    return out

def P_zip(vs: Int) -> Int:
    return P_iterator(5, P_iters(vs), 0, 0, 0)

def P_map(f: Int, vs: Int) -> Int:
    return P_iterator(6, P_iters(vs), 0, f, 0)

def P_filter(f: Int, v: Int) -> Int:
    return P_iterator(7, P_iter(v), 0, f, 0)

def P_generator(f: Int, v: Int, nested: Int) -> Int:
    return P_iterator(8 + nested, P_iter(v), 0, f, 0)

def P_next_row(its: Int) -> Int:
    n: Int = P_get(its, 1)
    if n == 0:
        return STOP
    row: Int = P_seq(6, n)
    i: Int = 0
    while i < n:
        e: Int = P_next(P_item(its, i))
        if e == STOP:
            return STOP
        P_push(row, e)
        i = i + 1
    return row

def P_call_one(f: Int, a: Int) -> Int:
    return P_call(f, 1, P_store(P_block(1), 0, a), 0)

def P_next_other(it: Int, which: Int, a: Int, b: Int) -> Int:
    if which == 22:
        return P_wide_next(it)
    if which < 0 or which >= 20:
        return P_next_by(it, which, a, b)
    if which >= 10:
        return P_hashed_next(it, which, a, b)
    f: Int = P_get(it, 4)
    e: Int = 0
    if which == 3:
        e = P_next(a)
        if e == STOP:
            return STOP
        P_set(it, 3, P_add(b, ZERO + 1))
        return P_push(P_push(P_seq(6, 2), b), e)
    if which == 4:
        if b < 0 or b >= P_get(a, 1):
            P_set(it, 3, -1)
            return STOP
        P_set(it, 3, b - 1)
        return P_item(a, b)
    if which == 5 or which == 6:
        e = P_next_row(a)
        if e == STOP or which == 5:
            return e
        return P_call(f, P_get(e, 1), P_get(e, 3), 0)
    while which == 9:
        if b != 0:
            e = P_next(b)
            if e != STOP:
                return e
        e = P_next(a)
        if e == STOP:
            return STOP
        b = P_call_one(f, e)
        if b == SKIP:
            b = 0
        P_set(it, 3, b)
    while True:
        e = P_next(a)
        if e == STOP:
            return STOP
        if which == 7:
            if f == NONE:
                if P_truth(e):
                    return e
            elif P_truth(P_call_one(f, e)):
                return e
        else:
            e = P_call_one(f, e)
            if e != SKIP:
                return e
    return STOP

def P_next_value(it: Int, fallback: Int) -> Int:
    if P_kind(it) == 7 and fallback == UNBOUND and P_find_special(it, 65) != UNBOUND:
        return P_by(it, 65, 0, 0, 0)
    if P_kind(it) != 14 and P_find_special(it, 65) == UNBOUND:
        return P_wrong(_fire_num_word("'"), it, _fire_num_word("' object is not an iterator"), UNBOUND, _fire_num_word(""))
    e: Int = P_next(it)
    if e != STOP:
        return e
    if fallback == UNBOUND:
        if P_get(it, 1) == 21:
            return P_gen_ended(it, STOP)
        P_error("StopIteration", "")
    return fallback

def P_need_many(v: Int) -> Int:
    k: Int = P_kind(v)
    if k < 4 or k > 7 and k < 13 or k == 7 and P_find_special(v, 64) == UNBOUND and P_find_special(v, 60) == UNBOUND:
        P_wrong(_fire_num_word("cannot unpack non-iterable "), v, _fire_num_word(" object"), UNBOUND, _fire_num_word(""))
    return v

def P_unpack(v: Int, n: Int) -> Int:
    k: Int = P_kind(P_need_many(v))
    if k != 5 and k != 6:
        v = P_seq_of(5, v)
    held: Int = P_get(v, 1)
    if held < n:
        P_wrong_place("ValueError", "not enough values to unpack (expected ", n, ", got ", held, ")")
    if held > n and (k == 5 or k == 6 or k == 30):
        P_wrong_place("ValueError", "too many values to unpack (expected ", n, ", got ", held, ")")
    if held > n:
        P_wrong_place("ValueError", "too many values to unpack (expected ", n, ")", -1, "")
    return P_get(v, 3)

def P_unpack_rest(v: Int, before: Int, after: Int) -> Int:
    v = P_as_seq(P_need_many(v))
    n: Int = P_get(v, 1)
    if n < before + after:
        P_wrong_place("ValueError", "not enough values to unpack (expected at least ", before + after, ", got ", n, ")")
    out: Int = P_block(before + after + 1)
    i: Int = 0
    while i < before:
        P_store(out, i, P_item(v, i))
        i = i + 1
    rest: Int = P_seq(5, n)
    while i < n - after:
        P_push(rest, P_item(v, i))
        i = i + 1
    P_store(out, before, rest)
    while i < n:
        P_store(out, before + 1 + i - (n - after), P_item(v, i))
        i = i + 1
    return out

def P_len(v: Int) -> Int:
    k: Int = P_kind(v)
    if k == 4:
        return P_int(P_chars(P_text(v)))
    if k == 5 or k == 6:
        return P_int(P_get(v, 1))
    if k == 13:
        return P_int(P_range_size(v))
    if k == 23:
        return P_int(P_get(v, 1))
    if k >= 30:
        return P_int(P_hashed_len(v))
    n: Int = P_special_len(v)
    if n != UNBOUND:
        return n
    return P_wrong(_fire_num_word("object of type '"), v, _fire_num_word("' has no len()"), UNBOUND, _fire_num_word(""))

def P_truth(v: Int) -> Bool:
    k: Int = P_kind(v)
    if k <= 2:
        return v == TRUE or k == 2 and v != ZERO
    if k == 3:
        return _fire_float_word(v) != 0.0
    if k == 4:
        return P_byte(P_text(v), 0) != 0
    if k == 5 or k == 6 or k == 23:
        return P_get(v, 1) != 0
    if k == 13:
        return P_range_len(v) != 0
    if k >= 30:
        return P_hashed_len(v) != 0
    if k == 7:
        return P_special_truth(v)
    if k == 19:
        P_error("TypeError", "NotImplemented should not be used in a boolean context")
    return True

def P_not(v: Int) -> Int:
    return P_bool(not P_truth(v))

def P_times(w: Int) -> Int:
    if P_is_big(w):
        P_error("OverflowError", "cannot fit 'int' into an index-sized integer")
    return P_num(w)

def P_repeat(v: Int, times: Int) -> Int:
    n: Int = P_times(times)
    k: Int = P_kind(v)
    if k == 23:
        return P_bytes_repeat(v, n)
    i: Int = 0
    if k == 4:
        m: Int = P_length(P_text(v))
        if n < 0 or m == 0:
            n = 0
        t: Int = P_bytes(n * m)
        while i < n:
            P_copy_bytes(t, i * m, P_text(v), 0, m)
            i = i + 1
        return P_lit(P_set_byte(t, n * m, 0))
    out: Int = P_seq(k, 4)
    while i < n:
        P_extend_by(out, v, P_get(v, 1))
        i = i + 1
    return out

def P_extend_by(out: Int, v: Int, n: Int) -> Int:
    i: Int = 0
    while i < n:
        P_push(out, P_item(v, i))
        i = i + 1
    return out

def P_add(a: Int, b: Int) -> Int:
    if P_are_floats(a, b):
        return P_float(_fire_float_word(a) + _fire_float_word(b))
    if P_is_small(a) and P_is_small(b):
        return P_int((a - ZERO) + (b - ZERO))
    j: Int = P_kind(a)
    k: Int = P_kind(b)
    if P_is_whole(j) and P_is_whole(k):
        return P_whole_add(a, b)
    if P_is_number(j) and P_is_number(k):
        return P_float(P_double(a) + P_double(b))
    if j == k and j == 4:
        return P_lit(P_cat(P_text(a), P_text(b)))
    if j == k and (j == 5 or j == 6):
        out: Int = P_seq(j, P_get(a, 1) + P_get(b, 1))
        P_extend_by(out, a, P_get(a, 1))
        return P_extend_by(out, b, P_get(b, 1))
    if j == k and j == 23:
        return P_bytes_cat(a, b)
    return P_add_other(a, b, _fire_num_word("+"))

def P_add_other(a: Int, b: Int, sign: Int) -> Int:
    r: Int = P_special_operator(0, a, b)
    if r != UNBOUND:
        return r
    j: Int = P_kind(a)
    if j == 5 or j == 6:
        return P_wrong(P_cat(P_cat(_fire_num_word("can only concatenate "), P_type_name(a)), _fire_num_word(" (not \"")), b, P_cat(_fire_num_word("\") to "), P_type_name(a)), UNBOUND, _fire_num_word(""))
    if j == 23:
        return P_wrong(_fire_num_word("can't concat "), b, _fire_num_word(" to bytes"), UNBOUND, _fire_num_word(""))
    if j == 4:
        return P_wrong(_fire_num_word("can only concatenate str (not \""), b, _fire_num_word("\") to str"), UNBOUND, _fire_num_word(""))
    return P_no_operator(sign, a, b)

def P_onto(op: Int, a: Int, b: Int) -> Int:
    j: Int = P_kind(a)
    own: Bool = (j == 7 or P_kind(b) == 7) and not (op == 5 and j == 4)
    if own or P_refuses(op, j, P_kind(b)):
        s: Int = P_say("+=  -=  *=  /=  //= %=  **= <<= >>= &=  |=  ^=  @=  ")
        s = P_text(P_str_strip(P_lit(P_part(P_text(s), 4 * op, 4 * op + 4)), NONE))
        if op == 0 and j != 5:
            return P_add_other(a, b, s)
        if j == 23 and op == 5:
            P_die("% with bytes is not lowered on this path")
        if op == 2 and j != 7:
            return P_mul_other(a, b, s)
        if op != 0:
            return P_operate_by(op, s, a, b)
    if op == 0:
        return P_add_to(a, b)
    if op == 1:
        return P_sub_to(a, b)
    if op == 2:
        return P_mul_to(a, b)
    if op == 3:
        return P_truediv(a, b)
    if op == 4:
        return P_floordiv(a, b)
    if op == 5:
        return P_mod(a, b)
    if op == 6:
        return P_pow(a, b)
    if op == 7:
        return P_lshift(a, b)
    if op == 8:
        return P_rshift(a, b)
    if op == 12:
        return P_matmul(a, b)
    return P_bits_to(op - 9, a, b)

def P_refuses(op: Int, j: Int, k: Int) -> Bool:
    if P_is_number(j) and P_is_number(k):
        return op == 12 or op >= 7 and (j == 3 or k == 3)
    if (op == 0 or op == 2) and (j == 23 or op == 2 and k == 23):
        return False
    if op == 0 or op == 2:
        return (j < 4 or j > 6) and (op == 0 or k < 4 or k > 6)
    if op == 5:
        return j != 4
    if op == 1 or op >= 9 and op < 12:
        return j < 30 or k < 30
    return True

def P_add_to(a: Int, b: Int) -> Int:
    if P_kind(a) == 5:
        r: Int = P_special_operator(0, a, b)
        if r != UNBOUND:
            return r
        P_extend_list(a, b)
        return a
    return P_add(a, b)

def P_sub(a: Int, b: Int) -> Int:
    if P_are_floats(a, b):
        return P_float(_fire_float_word(a) - _fire_float_word(b))
    if P_is_small(a) and P_is_small(b):
        return P_int(a - b)
    j: Int = P_kind(a)
    k: Int = P_kind(b)
    if P_is_whole(j) and P_is_whole(k):
        return P_whole_sub(a, b)
    if P_is_number(j) and P_is_number(k):
        return P_float(P_double(a) - P_double(b))
    if j >= 30 or k >= 30:
        return P_set_operator(3, a, b, False)
    return P_operate_by(1, _fire_num_word("-"), a, b)

def P_mul(a: Int, b: Int) -> Int:
    if P_are_floats(a, b):
        return P_float(_fire_float_word(a) * _fire_float_word(b))
    j: Int = P_kind(a)
    k: Int = P_kind(b)
    if P_is_whole(j) and P_is_whole(k):
        return P_whole_mul(a, b)
    if P_is_number(j) and P_is_number(k):
        return P_float(P_double(a) * P_double(b))
    if (j >= 4 and j <= 6 or j == 23) and P_is_whole(k):
        return P_repeat(a, b)
    if (k >= 4 and k <= 6 or k == 23) and P_is_whole(j):
        return P_repeat(b, a)
    if (j >= 4 and j <= 6 or j == 23) and P_index_word(b) != b and P_find_special(b, 18) == UNBOUND:
        return P_repeat(a, P_index_word(b))
    if (k >= 4 and k <= 6 or k == 23) and P_index_word(a) != a and P_find_special(a, 2) == UNBOUND:
        return P_repeat(b, P_index_word(a))
    return P_mul_other(a, b, _fire_num_word("*"))

def P_mul_other(a: Int, b: Int, sign: Int) -> Int:
    r: Int = P_special_operator(2, a, b)
    if r != UNBOUND:
        return r
    if P_kind(a) >= 4 and P_kind(a) <= 6 or P_kind(a) == 23:
        return P_wrong(_fire_num_word("can't multiply sequence by non-int of type '"), b, _fire_num_word("'"), UNBOUND, _fire_num_word(""))
    if P_kind(b) >= 4 and P_kind(b) <= 6 or P_kind(b) == 23:
        return P_wrong(_fire_num_word("can't multiply sequence by non-int of type '"), a, _fire_num_word("'"), UNBOUND, _fire_num_word(""))
    return P_no_operator(sign, a, b)

def P_mul_to(a: Int, b: Int) -> Int:
    if P_kind(a) != 5 or not P_is_whole(P_kind(b)):
        return P_mul(a, b)
    n: Int = P_get(a, 1)
    i: Int = P_times(b)
    if i <= 0:
        P_set(a, 1, 0)
    while i > 1:
        P_extend_by(a, a, n)
        i = i - 1
    return a

def P_divides(a: Int, b: Int) -> Int:
    if P_is_big(a) and P_kind(b) == 3:
        P_big_double(a)
    if not P_truth(b):
        P_error("ZeroDivisionError", "division by zero")
    return 0

def P_truediv(a: Int, b: Int) -> Int:
    j: Int = P_kind(a)
    k: Int = P_kind(b)
    if not P_is_number(j) or not P_is_number(k):
        return P_operate_by(3, _fire_num_word("/"), a, b)
    P_divides(a, b)
    if P_is_whole(j) and P_is_whole(k):
        return P_float(P_whole_truediv(a, b))
    return P_float(P_double(a) / P_double(b))

def P_floordiv(a: Int, b: Int) -> Int:
    j: Int = P_kind(a)
    k: Int = P_kind(b)
    if not P_is_number(j) or not P_is_number(k):
        return P_operate_by(4, _fire_num_word("//"), a, b)
    P_divides(a, b)
    if P_is_whole(j) and P_is_whole(k):
        return P_whole_div(a, b, 0)
    return P_float(_fire_num_float_floordiv(P_double(a), P_double(b)))

def P_mod(a: Int, b: Int) -> Int:
    j: Int = P_kind(a)
    k: Int = P_kind(b)
    if j == 4:
        return P_percent(a, b)
    if j == 23:
        P_die("% with bytes is not lowered on this path")
    if not P_is_number(j) or not P_is_number(k):
        return P_operate_by(5, _fire_num_word("%"), a, b)
    P_divides(a, b)
    if P_is_whole(j) and P_is_whole(k):
        return P_whole_div(a, b, 1)
    return P_float(_fire_num_float_mod(P_double(a), P_double(b)))

def P_divmod(a: Int, b: Int) -> Int:
    if not P_is_number(P_kind(a)) or not P_is_number(P_kind(b)):
        return P_no_operator(_fire_num_word("divmod()"), a, b)
    return P_push(P_push(P_seq(6, 2), P_floordiv(a, b)), P_mod(a, b))

def P_pow(a: Int, b: Int) -> Int:
    j: Int = P_kind(a)
    k: Int = P_kind(b)
    if not P_is_number(j) or not P_is_number(k):
        return P_operate_by(6, _fire_num_word("** or pow()"), a, b)
    if P_is_whole(j) and P_is_whole(k) and P_whole_order(b, ZERO) >= 0:
        return P_whole_pow(a, b)
    if not P_truth(a) and P_double(b) < 0.0:
        P_error("ZeroDivisionError", "zero to a negative power")
    return P_float(_fire_num_float_pow(P_double(a), P_double(b)))

def P_pow_mod(a: Int, b: Int, m: Int) -> Int:
    if not P_is_whole(P_kind(a)) or not P_is_whole(P_kind(b)) or not P_is_whole(P_kind(m)):
        if P_is_number(P_kind(a)) and P_is_number(P_kind(b)) and P_is_number(P_kind(m)):
            P_error("TypeError", "pow() 3rd argument not allowed unless all arguments are integers")
        P_die("pow() of this and a modulus is not lowered on this path")
    if not P_truth(m):
        P_error("ValueError", "pow() 3rd argument cannot be 0")
    if P_is_big(a) or P_is_big(b) or P_is_big(m) or not P_is_half(P_num(m)) or P_num(b) < 0:
        return P_whole_pow_mod(a, b, m)
    n: Int = P_num(b)
    by: Int = P_num(m)
    r: Int = 1 % by
    x: Int = P_num(a) % by
    while n > 0:
        if n & 1:
            r = (r * x) % by
        n = n >> 1
        if n > 0:
            x = (x * x) % by
    return P_int(r)

def P_bits(op: Int, a: Int, b: Int) -> Int:
    j: Int = P_kind(a)
    k: Int = P_kind(b)
    if not P_is_whole(j) or not P_is_whole(k):
        return P_set_operator(op, a, b, False)
    if P_is_big(a) or P_is_big(b):
        return P_whole_bits(op, a, b)
    m: Int = P_num(a)
    n: Int = P_num(b)
    r: Int = 0
    if op == 0:
        r = m & n
    elif op == 1:
        r = m | n
    else:
        r = m ^ n
    if j == 1 and k == 1:
        return P_bool(r != 0)
    return P_int(r)

def P_set_operator(op: Int, a: Int, b: Int, onto: Bool) -> Int:
    if P_kind(a) >= 30 or P_kind(b) >= 30:
        r: Int = P_hashed_operate(op, a, b, onto)
        if r != UNBOUND:
            return r
    if op == 0:
        return P_operate_by(9, _fire_num_word("&"), a, b)
    if op == 1:
        return P_operate_by(10, _fire_num_word("|"), a, b)
    if op == 2:
        return P_operate_by(11, _fire_num_word("^"), a, b)
    return P_operate_by(1, _fire_num_word("-"), a, b)

def P_bits_to(op: Int, a: Int, b: Int) -> Int:
    if P_kind(a) >= 30:
        return P_set_operator(op, a, b, True)
    return P_bits(op, a, b)

def P_sub_to(a: Int, b: Int) -> Int:
    if P_kind(a) >= 30:
        return P_set_operator(3, a, b, True)
    return P_sub(a, b)

def P_lshift(a: Int, b: Int) -> Int:
    if not P_is_whole(P_kind(a)) or not P_is_whole(P_kind(b)):
        return P_operate_by(7, _fire_num_word("<<"), a, b)
    n: Int = P_shift_count(b)
    if n < 0:
        P_error("ValueError", "negative shift count")
    if not P_truth(a):
        return ZERO
    return P_whole_lshift(a, n)

def P_rshift(a: Int, b: Int) -> Int:
    if not P_is_whole(P_kind(a)) or not P_is_whole(P_kind(b)):
        return P_operate_by(8, _fire_num_word(">>"), a, b)
    n: Int = P_shift_count(b)
    if n < 0:
        P_error("ValueError", "negative shift count")
    return P_whole_rshift(a, n)

def P_neg(a: Int) -> Int:
    k: Int = P_kind(a)
    if P_is_whole(k):
        return P_whole_sub(ZERO, a)
    if k == 3:
        return P_float(-_fire_float_word(a))
    if P_find_special(a, 54) != UNBOUND:
        return P_by(a, 54, 0, 0, 0)
    return P_wrong(_fire_num_word("bad operand type for unary -: '"), a, _fire_num_word("'"), UNBOUND, _fire_num_word(""))

def P_pos(a: Int) -> Int:
    k: Int = P_kind(a)
    if k == 2:
        return a
    if k == 1:
        return P_int(P_num(a))
    if k == 3:
        return a
    if P_find_special(a, 55) != UNBOUND:
        return P_by(a, 55, 0, 0, 0)
    return P_wrong(_fire_num_word("bad operand type for unary +: '"), a, _fire_num_word("'"), UNBOUND, _fire_num_word(""))

def P_invert(a: Int) -> Int:
    if P_is_whole(P_kind(a)):
        return P_whole_not(a)
    if P_find_special(a, 56) != UNBOUND:
        return P_by(a, 56, 0, 0, 0)
    return P_wrong(_fire_num_word("bad operand type for unary ~: '"), a, _fire_num_word("'"), UNBOUND, _fire_num_word(""))

def P_abs(a: Int) -> Int:
    k: Int = P_kind(a)
    if P_is_whole(k):
        return P_whole_abs(a)
    if k == 3:
        if a < 0:
            return P_float(-_fire_float_word(a))
        return a
    if P_find_special(a, 57) != UNBOUND:
        return P_by(a, 57, 0, 0, 0)
    return P_wrong(_fire_num_word("bad operand type for abs(): '"), a, _fire_num_word("'"), UNBOUND, _fire_num_word(""))

def P_equal(a: Int, b: Int) -> Bool:
    j: Int = P_kind(a)
    k: Int = P_kind(b)
    if P_is_number(j) and P_is_number(k):
        return P_order(a, b) == 0.0
    if j >= 30 and k >= 30:
        return P_hashed_equal(a, b)
    if j == 7 or k == 7:
        r: Int = P_special_compare(4, a, b)
        if r != UNBOUND:
            return P_truth(r)
        return a == b
    if j != k:
        return False
    if j == 4:
        return P_same_text(P_text(a), P_text(b))
    if j == 23:
        return P_bytes_order(a, b) == 0
    if j == 22:
        return P_get(a, 1) == P_get(b, 1)
    if a == b:
        return True
    if j == 5 or j == 6:
        n: Int = P_get(a, 1)
        if n != P_get(b, 1):
            return False
        i: Int = 0
        while i < n:
            if not P_holds(P_item(a, i), P_item(b, i)):
                return False
            i = i + 1
        return True
    if j == 10:
        return P_get(a, 1) == P_get(b, 1) and P_get(a, 2) == P_get(b, 2)
    if j == 11 or j == 12:
        return P_get(a, 1) == P_get(b, 1)
    if j == 20:
        return P_equal(P_get(a, 1), P_get(b, 1)) and P_equal(P_get(a, 2), P_get(b, 2)) and P_equal(P_get(a, 3), P_get(b, 3))
    if j == 13 and (P_get(a, 4) != 0 or P_get(b, 4) != 0):
        return P_wide_equal(a, b)
    if j == 13:
        n = P_range_len(a)
        if n != P_range_len(b):
            return False
        return n == 0 or P_get(a, 1) == P_get(b, 1) and (n == 1 or P_get(a, 3) == P_get(b, 3))
    return False

def P_holds(e: Int, x: Int) -> Bool:
    if e == x and P_kind(e) == 3 and not P_equal(e, x):
        P_die("whether a NaN is one of these elements is up to which object it is, so it has no answer here")
    return e == x or P_equal(e, x)

def P_eq(a: Int, b: Int) -> Int:
    return P_bool(P_equal(a, b))

def P_ne(a: Int, b: Int) -> Int:
    return P_bool(not P_equal(a, b))

def P_equal_word(a: Int, b: Int) -> Int:
    r: Int = P_special_compare(4, a, b)
    if r == UNBOUND:
        return P_bool(P_equal(a, b))
    return r

def P_unequal_word(a: Int, b: Int) -> Int:
    r: Int = P_special_compare(5, a, b)
    if r != UNBOUND:
        return r
    if P_kind(a) == 7 or P_kind(b) == 7:
        return P_bool(a != b)
    return P_bool(not P_equal(a, b))

def P_same(a: Int, b: Int) -> Bool:
    k: Int = P_kind(a)
    if a != b and P_is_number(k) and k == P_kind(b) and P_equal(a, b):
        P_die("whether these two equal numbers are one object is not known on this path, so `is` has no answer here")
    return P_same_word(a, b)

def P_same_word(a: Int, b: Int) -> Bool:
    k: Int = P_kind(a)
    if a == b:
        return True
    if k != P_kind(b):
        return False
    if k == 4:
        return P_equal(a, b) and P_chars(P_text(a)) <= 1 and P_code(P_text(a), 0) < 256
    if k == 23 or k == 6:
        return P_get(a, 1) == P_get(b, 1) and P_get(a, 1) <= k // 23 and P_equal(a, b)
    if k == 11 or k == 12 or k == 22:
        return P_get(a, 1) == P_get(b, 1)
    return k <= 3 and P_equal(a, b)

def P_unchanged(w: Int, r: Int) -> Int:
    k: Int = P_kind(w)
    i: Int = 0
    if (k == 4 or k == 23) and P_kind(r) == k and P_equal(w, r):
        return w
    if k == 6 and P_kind(r) == 6 and P_get(w, 1) == P_get(r, 1):
        while i < P_get(w, 1) and P_item(w, i) == P_item(r, i):
            i = i + 1
        if i == P_get(w, 1):
            return w
    elif (k == 4 or k == 23) and (P_kind(r) == 5 or P_kind(r) == 6):
        while i < P_get(r, 1):
            P_store(P_get(r, 3), i, P_unchanged(w, P_item(r, i)))
            i = i + 1
    return r

def P_unchanged_joined(v: Int, r: Int) -> Int:
    if (P_kind(v) == 5 or P_kind(v) == 6) and P_get(v, 1) == 1:
        return P_unchanged(P_item(v, 0), r)
    return r

def P_same_one(a: Int, b: Int) -> Bool:
    return a == b or P_kind(a) == P_kind(b) and P_equal(a, b)

def P_same_other(a: Int, b: Int) -> Bool:
    if P_kind(a) == 3 and P_kind(b) == 3:
        return False
    return P_same_word(a, b) and (P_kind(a) != 2 or not P_is_big(a) and P_num(a) >= SMALL_FROM and P_num(a) <= SMALL_TO)

def P_less(a: Int, b: Int, op: Int) -> Int:
    j: Int = P_kind(a)
    k: Int = P_kind(b)
    if P_is_number(j) and P_is_number(k):
        x: Float64 = P_order(a, b)
        if op == 0:
            return P_bool(x < 0.0)
        if op == 1:
            return P_bool(x <= 0.0)
        if op == 2:
            return P_bool(x > 0.0)
        return P_bool(x >= 0.0)
    c: Int = 0
    if j == 4 and k == 4:
        c = P_text_order(P_text(a), P_text(b))
    elif j == 23 and k == 23:
        c = P_bytes_order(a, b)
    elif j == k and (j == 5 or j == 6):
        n: Int = P_get(a, 1)
        m: Int = P_get(b, 1)
        i: Int = 0
        while i < n and i < m and P_holds(P_item(a, i), P_item(b, i)):
            i = i + 1
        if i < n and i < m:
            return P_less(P_item(a, i), P_item(b, i), op)
        c = n - m
    else:
        if j == 7 or k == 7:
            c = P_special_compare(op, a, b)
            if c != UNBOUND:
                return c
        if j >= 30 and k >= 30:
            c = P_hashed_less(a, b, op)
            if c != UNBOUND:
                return c
        sign: Int = _fire_num_word("<")
        if op == 1:
            sign = _fire_num_word("<=")
        if op == 2:
            sign = _fire_num_word(">")
        if op == 3:
            sign = _fire_num_word(">=")
        return P_wrong(P_cat(P_cat(_fire_num_word("'"), sign), _fire_num_word("' not supported between instances of '")), a, _fire_num_word("' and '"), b, _fire_num_word("'"))
    if op == 0:
        return P_bool(c < 0)
    if op == 1:
        return P_bool(c <= 0)
    if op == 2:
        return P_bool(c > 0)
    return P_bool(c >= 0)

def P_hash_word(w: Int) -> Int:
    return P_int(P_hash(w))

def P_iter_in(v: Int) -> Int:
    if P_find_special(v, 64) == UNBOUND:
        return P_iter(v)
    it: Int = P_by(v, 64, 0, 0, 0)
    if P_kind(it) != 14 and P_find_special(it, 65) == UNBOUND:
        P_wrong(_fire_num_word("argument of type '"), v, _fire_num_word("' is not a container or iterable"), UNBOUND, _fire_num_word(""))
    return it

def P_in(e: Int, v: Int) -> Bool:
    k: Int = P_kind(v)
    if k == 7 and P_find_special(v, 63) != UNBOUND:
        return P_truth(P_by(v, 63, 1, e, 0))
    if k == 4:
        if P_kind(e) != 4:
            P_wrong(_fire_num_word("'in <string>' requires string as left operand, not "), e, _fire_num_word(""), UNBOUND, _fire_num_word(""))
        return external_call["strstr", Int](P_text(v), P_text(e)) != 0
    if k == 23:
        return P_bytes_in(e, v)
    if k == 13 and P_is_whole(P_kind(e)) and (P_is_big(e) or P_get(v, 4) != 0):
        return P_wide_in(e, v)
    if k == 13 and P_is_whole(P_kind(e)):
        n: Int = P_num(e) - P_get(v, 1)
        step: Int = P_get(v, 3)
        return n % step == 0 and n // step >= 0 and n // step < P_range_len(v)
    if k >= 30:
        return P_hashed_in(e, v)
    if k < 5 or k > 7 and k != 13 and k != 14 or k == 7 and P_find_special(v, 64) == UNBOUND and P_find_special(v, 60) == UNBOUND:
        P_wrong(_fire_num_word("argument of type '"), v, _fire_num_word("' is not a container or iterable"), UNBOUND, _fire_num_word(""))
    it: Int = P_iter_in(v)
    x: Int = P_next(it)
    while x != STOP:
        if P_holds(x, e):
            return True
        x = P_next(it)
    return False

def P_place(v: Int, at: Int, n: Int, why: Int) -> Int:
    at = P_index_word(at)
    if not P_is_whole(P_kind(at)):
        if P_kind(v) == 4:
            return P_wrong(_fire_num_word("string indices must be integers, not '"), at, _fire_num_word("'"), UNBOUND, _fire_num_word(""))
        if P_kind(v) == 23:
            return P_wrong(_fire_num_word("byte indices must be integers or slices, not "), at, _fire_num_word(""), UNBOUND, _fire_num_word(""))
        return P_wrong(P_cat(P_type_name(v), _fire_num_word(" indices must be integers or slices, not ")), at, _fire_num_word(""), UNBOUND, _fire_num_word(""))
    if P_is_big(at):
        P_error("IndexError", "cannot fit 'int' into an index-sized integer")
    i: Int = P_num(at)
    if i < 0:
        i = i + n
    if i < 0 or i >= n:
        if P_kind(v) == 4:
            P_error("IndexError", "string index out of range")
        if P_kind(v) == 23:
            P_error("IndexError", "index out of range")
        P_raise(_fire_num_word("IndexError"), P_cat(P_type_name(v), why))
    return i

def P_at(v: Int, at: Int) -> Int:
    k: Int = P_kind(v)
    if k == 5 and at >= ZERO and at - ZERO < P_get(v, 1):
        return P_item(v, at - ZERO)
    i: Int = 0
    if P_kind(at) == 20 and k >= 4 and k < 30 and k != 7:
        return P_slice(v, P_get(at, 1), P_get(at, 2), P_get(at, 3))
    if k == 5 or k == 6:
        return P_item(v, P_place(v, at, P_get(v, 1), _fire_num_word(" index out of range")))
    if k == 4:
        i = P_place(v, at, P_chars(P_text(v)), _fire_num_word(" index out of range"))
        i = P_offset(P_text(v), i)
        return P_lit(P_part(P_text(v), i, P_after(P_text(v), i)))
    if k == 13 and P_get(v, 4) != 0:
        return P_wide_at(v, at)
    if k == 13:
        i = P_place(v, at, P_range_len(v), _fire_num_word(" object index out of range"))
        return P_int(P_get(v, 1) + i * P_get(v, 3))
    if k == 23:
        return P_int(P_byte(P_get(v, 2), P_place(v, at, P_get(v, 1), _fire_num_word(""))))
    if k >= 30:
        return P_hashed_at(v, at)
    if P_find_special(v, 60) != UNBOUND:
        return P_by(v, 60, 1, at, 0)
    return P_wrong(_fire_num_word("'"), v, _fire_num_word("' object is not subscriptable"), UNBOUND, _fire_num_word(""))

def P_set_at(v: Int, at: Int, e: Int) -> Int:
    if P_kind(v) == 5 and at >= ZERO and at - ZERO < P_get(v, 1):
        P_store(P_get(v, 3), at - ZERO, e)
        return NONE
    if P_kind(v) >= 30:
        return P_hashed_set_at(v, at, e)
    if P_find_special(v, 61) != UNBOUND:
        return P_by(v, 61, 2, at, e)
    if P_kind(v) != 5:
        return P_wrong(_fire_num_word("'"), v, _fire_num_word("' object does not support item assignment"), UNBOUND, _fire_num_word(""))
    P_store(P_get(v, 3), P_place(v, at, P_get(v, 1), _fire_num_word(" assignment index out of range")), e)
    return NONE

def P_delete_at(v: Int, at: Int) -> Int:
    if P_kind(v) >= 30:
        return P_hashed_delete_at(v, at)
    if P_find_special(v, 62) != UNBOUND:
        return P_by(v, 62, 1, at, 0)
    if P_kind(v) != 5:
        return P_wrong(_fire_num_word("'"), v, _fire_num_word("' object doesn't support item deletion"), UNBOUND, _fire_num_word(""))
    P_take(v, P_place(v, at, P_get(v, 1), _fire_num_word(" assignment index out of range")))
    return NONE

def P_take(v: Int, i: Int) -> Int:
    n: Int = P_get(v, 1)
    p: Int = P_get(v, 3)
    e: Int = P_load(p, i)
    external_call["memmove", Int](p + 8 * i, p + 8 * i + 8, (n - i - 1) * 8)
    P_set(v, 1, n - 1)
    return e

def P_bound_of(w: Int, n: Int, step: Int, missing: Int) -> Int:
    if w == NONE:
        return missing
    w = P_index_word(w)
    if not P_is_whole(P_kind(w)):
        P_error("TypeError", "slice indices must be integers or have an __index__ method")
    i: Int = n
    if P_is_big(w):
        if P_get(w, 1) == 1:
            i = -1 - n
    else:
        i = P_num(w)
    if i < 0:
        i = i + n
        if i < 0:
            i = 0
            if step < 0:
                i = -1
    elif i >= n:
        i = n
        if step < 0:
            i = n - 1
    return i

def P_slice_object(start: Int, stop: Int, by: Int) -> Int:
    s: Int = P_new(20, 3)
    P_set(s, 1, start)
    P_set(s, 2, stop)
    return P_set(s, 3, by)

def P_slice(v: Int, start: Int, stop: Int, by: Int) -> Int:
    k: Int = P_kind(v)
    n: Int = 0
    if k == 4:
        n = P_chars(P_text(v))
    elif k == 5 or k == 6 or k == 23:
        n = P_get(v, 1)
    elif k == 13:
        if P_get(v, 4) != 0:
            P_die("a part of a range past 64 bits is not lowered on this path")
        n = P_range_len(v)
    elif P_find_special(v, 60) != UNBOUND:
        return P_by(v, 60, 1, P_slice_object(start, stop, by), 0)
    else:
        return P_wrong(_fire_num_word("'"), v, _fire_num_word("' object is not subscriptable"), UNBOUND, _fire_num_word(""))
    step: Int = 1
    if by != NONE:
        by = P_index_word(by)
        if P_is_big(by):
            by = P_int((1 - 2 * P_get(by, 1)) * 1125899906842624)
        step = P_index_of(by)
    if step == 0:
        P_error("ValueError", "slice step cannot be zero")
    i: Int = 0
    j: Int = n
    if step < 0:
        i = n - 1
        j = -1
    i = P_bound_of(start, n, step, i)
    j = P_bound_of(stop, n, step, j)
    m: Int = 0
    if k == 13:
        n = P_get(v, 1)
        m = P_get(v, 3)
        return P_range(P_int(n + i * m), P_int(n + j * m), P_int(step * m))
    count: Int = P_span(i, j, step)
    if k == 4:
        s: Int = P_text(v)
        if step == 1:
            return P_lit(P_part(s, P_offset(s, i), P_offset(s, i + count)))
        t: Int = P_builder()
        while m < count:
            P_put_code(t, P_code(s, P_offset(s, i + m * step)))
            m = m + 1
        return P_lit(P_built(t))
    if k == 23:
        return P_bytes_slice(v, i, count, step)
    out: Int = P_seq(k, count)
    while m < count:
        P_push(out, P_item(v, i + m * step))
        m = m + 1
    return out

def P_replace_slice(v: Int, start: Int, stop: Int, by: Int, new: Int) -> Int:
    if P_find_special(v, 61) != UNBOUND:
        return P_by(v, 61, 2, P_slice_object(start, stop, by), new)
    if P_kind(v) != 5:
        return P_wrong(_fire_num_word("'"), v, _fire_num_word("' object does not support item assignment"), UNBOUND, _fire_num_word(""))
    step: Int = 1
    if by != NONE:
        by = P_index_word(by)
        if P_is_big(by):
            by = P_int((1 - 2 * P_get(by, 1)) * 1125899906842624)
        step = P_index_of(by)
    if step == 0:
        P_error("ValueError", "slice step cannot be zero")
    n: Int = P_get(v, 1)
    if P_kind(new) < 4 or P_kind(new) > 7 and P_kind(new) < 13:
        P_error("TypeError", "must assign iterable to extended slice")
    given: Int = P_seq_of(5, new)
    i: Int = 0
    j: Int = n
    if step < 0:
        i = n - 1
        j = -1
    i = P_bound_of(start, n, step, i)
    j = P_bound_of(stop, n, step, j)
    out: Int = P_seq(5, n)
    if step == 1:
        if j < i:
            j = i
        P_extend_by(out, v, i)
        P_extend_by(out, given, P_get(given, 1))
        while j < n:
            P_push(out, P_item(v, j))
            j = j + 1
    else:
        count: Int = P_span(i, j, step)
        if P_get(given, 1) != count:
            P_wrong_place("ValueError", "attempt to assign sequence of size ", P_get(given, 1), " to extended slice of size ", count, "")
        P_extend_by(out, v, n)
        at: Int = i
        g: Int = 0
        while g < count:
            P_store(P_get(out, 3), at, P_item(given, g))
            at = at + step
            g = g + 1
    P_set(v, 1, P_get(out, 1))
    P_set(v, 2, P_get(out, 2))
    P_set(v, 3, P_get(out, 3))
    return NONE

def P_delete_slice(v: Int, start: Int, stop: Int, by: Int) -> Int:
    if P_kind(v) >= 30:
        return P_hashed_delete_slice(v, start, stop, by)
    if P_find_special(v, 62) != UNBOUND:
        return P_by(v, 62, 1, P_slice_object(start, stop, by), 0)
    if P_kind(v) != 5:
        return P_wrong(_fire_num_word("'"), v, _fire_num_word("' object does not support item deletion"), UNBOUND, _fire_num_word(""))
    step: Int = 1
    if by != NONE:
        by = P_index_word(by)
        if P_is_big(by):
            by = P_int((1 - 2 * P_get(by, 1)) * 1125899906842624)
        step = P_index_of(by)
    if step == 0:
        P_error("ValueError", "slice step cannot be zero")
    n: Int = P_get(v, 1)
    i: Int = 0
    j: Int = n
    if step < 0:
        i = n - 1
        j = -1
    i = P_bound_of(start, n, step, i)
    j = P_bound_of(stop, n, step, j)
    count: Int = P_span(i, j, step)
    if count == 0:
        return NONE
    out: Int = P_seq(5, n - count)
    at: Int = i
    if step < 0:
        at = i + (count - 1) * step
    skip: Int = count
    k: Int = 0
    while k < n:
        if skip > 0 and k == at:
            if step < 0:
                at = at - step
            else:
                at = at + step
            skip = skip - 1
        else:
            P_push(out, P_item(v, k))
        k = k + 1
    P_set(v, 1, P_get(out, 1))
    P_set(v, 2, P_get(out, 2))
    P_set(v, 3, P_get(out, 3))
    return NONE

def P_int_text(n: Int) -> Int:
    t: Int = P_bytes(32)
    external_call["snprintf", Int32](t, 32, "%lld", n)
    return t

def P_parse_double(s: Int) -> Float64:
    c: Int = P_block(1)
    external_call["sscanf", Int32](s, "%lf", c)
    return _fire_float_word(P_load(c, 0))

def P_scientific(x: Float64, digits: Int) -> Int:
    t: Int = P_bytes(64)
    external_call["snprintf", Int32](t, 64, "%.*e", digits - 1, x)
    return t

def P_special_float(x: Float64) -> Int:
    if x != x:
        return _fire_num_word("nan")
    if x > 0.0:
        return _fire_num_word("inf")
    return _fire_num_word("-inf")

def P_float_text(x: Float64) -> Int:
    if x - x != 0.0:
        return P_special_float(x)
    digits: Int = 1
    t: Int = P_scientific(x, digits)
    while digits < 17 and P_parse_double(t) != x:
        digits = digits + 1
        t = P_scientific(x, digits)
    if digits == 17:
        # Below a power of two the numbers are closer together than above it:
        # the text of 16 digits that is x again can be the one after x.
        near: Int = P_scientific(x, 16)
        i: Int = P_length(near)
        while P_byte(near, i) != 101:
            i = i - 1
        if P_byte(near, i - 1) != 57:
            P_set_byte(near, i - 1, P_byte(near, i - 1) + 1)
            if P_parse_double(near) == x:
                return P_lay_out(near, 16)
    return P_lay_out(t, 16)

def P_lay_out(t: Int, most: Int) -> Int:
    b: Int = P_builder()
    i: Int = 0
    if P_byte(t, 0) == 45:
        P_put(b, 45)
        i = 1
    digits: Int = P_builder()
    while P_byte(t, i) != 101:
        if P_byte(t, i) != 46:
            P_put(digits, P_byte(t, i))
        i = i + 1
    e: Int = 0
    j: Int = i + 2
    while P_byte(t, j) != 0:
        e = e * 10 + P_byte(t, j) - 48
        j = j + 1
    if P_byte(t, i + 1) == 45:
        e = 0 - e
    d: Int = P_built(digits)
    n: Int = P_length(d)
    while n > 1 and P_byte(d, n - 1) == 48:
        n = n - 1
    d = P_part(d, 0, n)
    at: Int = e + 1
    if at <= -4 or at > most:
        P_put(b, P_byte(d, 0))
        if n > 1:
            P_put(b, 46)
            P_puts(b, P_part(d, 1, n))
        P_put(b, 101)
        if e < 0:
            P_put(b, 45)
            e = 0 - e
        else:
            P_put(b, 43)
        if e < 10:
            P_put(b, 48)
        P_puts(b, P_int_text(e))
        return P_built(b)
    if at <= 0:
        P_puts(b, _fire_num_word("0."))
        while at < 0:
            P_put(b, 48)
            at = at + 1
        P_puts(b, d)
        return P_built(b)
    j = 0
    while j < at:
        if j < n:
            P_put(b, P_byte(d, j))
        else:
            P_put(b, 48)
        j = j + 1
    P_put(b, 46)
    if at >= n:
        P_put(b, 48)
    else:
        P_puts(b, P_part(d, at, n))
    return P_built(b)

def P_quoted(s: Int) -> Int:
    q: Int = 39
    if external_call["strchr", Int](s, 39) != 0 and external_call["strchr", Int](s, 34) == 0:
        q = 34
    b: Int = P_builder()
    P_put(b, q)
    i: Int = 0
    while P_byte(s, i) != 0:
        c: Int = P_code(s, i)
        if c == q or c == 92:
            P_put(b, 92)
            P_put(b, c)
        elif c == 10:
            P_puts(b, _fire_num_word("\\n"))
        elif c == 13:
            P_puts(b, _fire_num_word("\\r"))
        elif c == 9:
            P_puts(b, _fire_num_word("\\t"))
        elif c < 32 or c == 127:
            P_puts(b, _fire_num_word("\\x"))
            P_put(b, P_digit(c >> 4))
            P_put(b, P_digit(c & 15))
        else:
            P_put_quoted(b, c)
        i = P_after(s, i)
    P_put(b, q)
    return P_built(b)

def P_put_quoted(b: Int, c: Int) -> Int:
    return P_put(b, c)

def P_digit(n: Int) -> Int:
    if n < 10:
        return 48 + n
    return 87 + n

def P_show_items(v: Int, depth: Int) -> Int:
    if depth > 200:
        P_die("a container this deep, or one that holds itself, is not printed on this path")
    b: Int = P_builder()
    k: Int = P_kind(v)
    if k == 5:
        P_put(b, 91)
    else:
        P_put(b, 40)
    i: Int = 0
    while i < P_get(v, 1):
        if i > 0:
            P_puts(b, _fire_num_word(", "))
        P_puts(b, P_show(P_item(v, i), depth + 1))
        i = i + 1
    if k == 5:
        P_put(b, 93)
    else:
        if i == 1:
            P_put(b, 44)
        P_put(b, 41)
    return P_built(b)

def P_show(v: Int, depth: Int) -> Int:
    k: Int = P_kind(v)
    if k == 0:
        return _fire_num_word("None")
    if k == 1:
        if v == TRUE:
            return _fire_num_word("True")
        return _fire_num_word("False")
    if k == 2:
        return P_whole_text(v)
    if k == 3:
        return P_float_text(_fire_float_word(v))
    if k == 4:
        return P_quoted(P_text(v))
    if k == 5 or k == 6:
        return P_show_items(v, depth)
    if k == 7:
        return P_show_instance(v, 0)
    if k == 23:
        return P_bytes_show(v)
    if k >= 30:
        return P_hashed_show(v, depth)
    b: Int = P_builder()
    if k == 8 or k == 12:
        P_puts(b, _fire_num_word("<class '"))
        if k == 8 and not P_is_builtin_class(v):
            P_puts(b, P_cat(P_module_of(v), _fire_num_word(".")))
        P_puts(b, P_qualname_of(v))
        P_puts(b, _fire_num_word("'>"))
        return P_built(b)
    if k == 11:
        P_puts(b, _fire_num_word("<built-in function "))
        P_puts(b, P_get(v, 2))
        P_puts(b, _fire_num_word(">"))
        return P_built(b)
    if k == 19:
        return _fire_num_word("NotImplemented")
    if k == 20:
        P_puts(b, _fire_num_word("slice("))
        P_puts(b, P_show(P_get(v, 1), depth + 1))
        P_puts(b, _fire_num_word(", "))
        P_puts(b, P_show(P_get(v, 2), depth + 1))
        P_puts(b, _fire_num_word(", "))
        P_puts(b, P_show(P_get(v, 3), depth + 1))
        P_puts(b, _fire_num_word(")"))
        return P_built(b)
    if k == 13:
        P_puts(b, _fire_num_word("range("))
        P_puts(b, P_whole_text(P_range_word(v, 0)))
        P_puts(b, _fire_num_word(", "))
        P_puts(b, P_whole_text(P_range_word(v, 1)))
        if P_range_word(v, 2) != ZERO + 1:
            P_puts(b, _fire_num_word(", "))
            P_puts(b, P_whole_text(P_range_word(v, 2)))
        P_puts(b, _fire_num_word(")"))
        return P_built(b)
    P_no_repr(v)
    return P_built(b)

def P_no_repr(v: Int) -> Int:
    P_die("the text of an object without a __repr__ holds its address, which is not CPython's here")
    return 0

def P_name_of(v: Int) -> Int:
    k: Int = P_kind(v)
    if k == 8:
        return P_get(v, 1)
    if k == 12:
        return P_kind_name(P_get(v, 1))
    if k == 9 or k == 11:
        return P_get(v, 2)
    if k == 10:
        return P_get(P_get(v, 1), 2)
    P_wrong(_fire_num_word("'"), v, _fire_num_word("' object has no attribute '__name__'"), UNBOUND, _fire_num_word(""))
    return 0

def P_plain(v: Int) -> Int:
    k: Int = P_kind(v)
    if k == 4:
        return P_text(v)
    if k == 7:
        return P_show_instance(v, 1)
    return P_show(v, 0)

def P_str(v: Int) -> Int:
    return P_lit(P_plain(v))

def P_repr(v: Int) -> Int:
    return P_lit(P_show(v, 0))

def P_ascii(v: Int) -> Int:
    return P_lit(P_escaped(P_show(v, 0)))

def P_wrong_result(o: Int, name: Int, what: String, w: Int) -> Int:
    t: Int = P_cat(P_cat(P_type_name(o), _fire_num_word(".")), name)
    t = P_cat(P_cat(t, _fire_num_word("() must return ")), _fire_num_word(what))
    return P_wrong(P_cat(t, _fire_num_word(", not ")), w, _fire_num_word(""), UNBOUND, _fire_num_word(""))

def P_text_result(o: Int, w: Int, name: Int) -> Int:
    if P_kind(w) != 4:
        P_wrong_result(o, name, "a str", w)
    return P_text(w)

def P_type(v: Int) -> Int:
    k: Int = P_kind(v)
    if k == 7:
        return P_get(v, 1)
    if k == 14:
        P_die("the type of an iterator is not lowered on this path")
    if k == 8:
        k = 12
    return P_type_of_kind(k)

def P_type_of_kind(k: Int) -> Int:
    t: Int = P_new(12, 1)
    return P_set(t, 1, k)

def P_isinstance(v: Int, t: Int) -> Bool:
    j: Int = P_kind(t)
    i: Int = 0
    if j == 6:
        while i < P_get(t, 1):
            if P_isinstance(v, P_item(t, i)):
                return True
            i = i + 1
        return False
    if j != 8 and j != 12:
        P_error("TypeError", "isinstance() arg 2 must be a type, a tuple of types, or a union")
    if P_kind(v) == 14:
        return j == 12 and P_get(t, 1) == 33
    return P_issubclass(P_type(v), t)

def P_issubclass(c: Int, t: Int) -> Bool:
    j: Int = P_kind(c)
    i: Int = 0
    if P_kind(t) == 6:
        while i < P_get(t, 1):
            if P_issubclass(c, P_item(t, i)):
                return True
            i = i + 1
        return False
    if j != 8 and j != 12:
        P_error("TypeError", "issubclass() arg 1 must be a class")
    if P_kind(t) == 12:
        j = P_get(t, 1)
        if j == 33:
            return True
        if P_kind(c) != 12:
            return P_builtin_base(c) == j
        i = P_get(c, 1)
        return i == j or i == 1 and j == 2
    if P_kind(t) != 8:
        P_error("TypeError", "issubclass() arg 2 must be a class, a tuple of classes, or a union")
    return j == 8 and P_in_order(c, t)

def P_callable(v: Int) -> Bool:
    k: Int = P_kind(v)
    if k == 7:
        return P_find_special(v, 66) != UNBOUND
    return k >= 8 and k <= 12

def P_class(name: String, base: Int) -> Int:
    return P_class_named(_fire_num_word(name), base)

def P_class_named(name: Int, base: Int) -> Int:
    slots: Int = P_slots()
    c: Int = P_new(8, slots + 2)
    P_set(c, 1, name)
    P_set(c, 2, base)
    i: Int = 0
    while i < slots:
        P_set(c, 3 + i, UNBOUND)
        i = i + 1
    return c

def P_instance(c: Int) -> Int:
    slots: Int = P_slots()
    o: Int = P_new(7, slots + 2)
    P_set(o, 1, c)
    P_set(o, 2, 0)
    i: Int = 0
    while i < slots:
        P_set(o, 3 + i, UNBOUND)
        i = i + 1
    return o

def P_class_of(name: String, bases: Int) -> Int:
    # What is behind a class of several bases is no class but the tuple of all
    # that come after it in its `__mro__`. Each of them stands for itself there.
    rows: Int = P_seq(6, 4)
    i: Int = 0
    j: Int = 0
    while i < P_get(bases, 1):
        j = 0
        while j < i:
            if P_item(bases, i) == P_item(bases, j):
                P_raise(_fire_num_word("TypeError"), P_cat(_fire_num_word("duplicate base class "), P_name_of(P_item(bases, i))))
            j = j + 1
        P_push(rows, P_mro(P_item(bases, i)))
        i = i + 1
    P_push(rows, bases)
    P_refuse_mixed(rows)
    out: Int = P_seq(6, 4)
    c: Int = P_first_of(rows, bases)
    while c != 0:
        P_push(out, c)
        c = P_first_of(rows, bases)
    return P_class(name, out)

def P_mro(c: Int) -> Int:
    out: Int = P_seq(6, 4)
    while c != 0:
        if P_kind(c) == 6:
            P_extend(out, c)
            return out
        P_push(out, c)
        c = P_get(c, 2)
    return out

def P_first_of(rows: Int, bases: Int) -> Int:
    # The next class of an `__mro__`: the first that begins a row and is behind
    # the beginning of none. It is taken from the rows; 0 when they are empty.
    left: Bool = False
    i: Int = 0
    j: Int = 0
    while i < P_get(rows, 1):
        row: Int = P_item(rows, i)
        if P_get(row, 1) > 0:
            left = True
            c: Int = P_item(row, 0)
            j = 0
            while j < P_get(rows, 1) and not P_is_behind(P_item(rows, j), c):
                j = j + 1
            if j == P_get(rows, 1):
                j = 0
                while j < P_get(rows, 1):
                    P_leave_out(rows, j, c)
                    j = j + 1
                return c
        i = i + 1
    if left:
        said: Int = P_name_of(P_item(bases, 0))
        i = 1
        while i < P_get(bases, 1):
            said = P_cat(P_cat(said, _fire_num_word(", ")), P_name_of(P_item(bases, i)))
            i = i + 1
        P_raise(_fire_num_word("TypeError"), P_cat(_fire_num_word("Cannot create a consistent method resolution order (MRO) for bases "), said))
    return 0

def P_is_behind(row: Int, c: Int) -> Bool:
    i: Int = 1
    while i < P_get(row, 1):
        if P_item(row, i) == c:
            return True
        i = i + 1
    return False

def P_leave_out(rows: Int, j: Int, c: Int) -> Int:
    row: Int = P_item(rows, j)
    if P_get(row, 1) > 0:
        if P_item(row, 0) == c:
            P_store(P_get(rows, 3), j, P_rest(P_get(row, 1), P_get(row, 3), 1))
    return 0

def P_refuse_mixed(rows: Int) -> Int:
    # Two exceptions of the builtins, or two that hold a builtin, in one class.
    n: Int = P_get(rows, 1) - 1
    i: Int = 0
    held: Int = 0
    errors: Int = P_seq(6, 4)
    while i < n:
        row: Int = P_item(rows, i)
        if P_builtin_base(P_item(row, 0)) != -1:
            held = held + 1
        j: Int = 0
        while j < P_get(row, 1):
            if P_is_builtin_class(P_item(row, j)):
                P_push(errors, P_item(row, j))
                j = P_get(row, 1)
            j = j + 1
        i = i + 1
    if held > 1:
        P_die("a class made of two that hold a builtin is not lowered on this path")
    i = 0
    while i < P_get(errors, 1):
        held = 0
        while held < P_get(errors, 1):
            if not P_issubclass(P_item(errors, i), P_item(errors, held)) and not P_issubclass(P_item(errors, held), P_item(errors, i)):
                P_refuse_layouts(P_item(errors, i))
                P_refuse_layouts(P_item(errors, held))
            held = held + 1
        i = i + 1
    return 0

def P_refuse_layouts(c: Int) -> Int:
    # These have attributes, or a text, of their own.
    while c != 0:
        if P_among_words(P_get(c, 1), " OSError SyntaxError ImportError StopIteration StopAsyncIteration SystemExit UnicodeError NameError AttributeError "):
            P_die("a class made of these exceptions is not lowered on this path")
        c = P_get(c, 2)
    return 0

def P_among_words(name: Int, names: String) -> Bool:
    return external_call["strstr", Int](names, P_cat(P_cat(_fire_num_word(" "), name), _fire_num_word(" "))) != 0

def P_base(v: Int) -> Int:
    if P_kind(v) != 8:
        P_die("a class made of a value that is no class of the program is not lowered on this path")
    return v

def P_in_order(c: Int, t: Int) -> Bool:
    while c != 0:
        if P_kind(c) == 6:
            return P_get(c, 1) > 0 and (P_item(c, 0) == t or P_is_behind(c, t))
        if c == t:
            return True
        c = P_get(c, 2)
    return False

def P_find_in_row(row: Int, i: Int, slot: Int) -> Int:
    while i < P_get(row, 1):
        v: Int = P_get(P_item(row, i), slot)
        if v != UNBOUND:
            return v
        if slot < 6 and P_is_builtin_class(P_item(row, i)):
            return UNBOUND      # an exception has them, before what follows
        i = i + 1
    return UNBOUND

def P_find_by_super(o: Int, slot: Int) -> Int:
    # Behind the class of the method, in the order of the object's class.
    t: Int = P_get(o, 1)
    c: Int = P_get(o, 2)
    if P_kind(c) == 7:
        c = P_get(c, 1)
    elif P_kind(c) != 8:
        c = 0
    i: Int = 0
    while c != 0 and c != t:
        c = P_get(c, 2)
        if c != 0 and P_kind(c) == 6:
            while i < P_get(c, 1):
                i = i + 1
                if P_item(c, i - 1) == t:
                    return P_find_in_row(c, i, slot)
            c = 0
    c = P_get(t, 2)
    if c != 0 and P_kind(c) == 6:
        return P_find_in_row(c, 0, slot)
    return P_find_in_class(c, slot)

def P_find_in_class(c: Int, slot: Int) -> Int:
    while c != 0:
        v: Int = P_get(c, slot)
        if v != UNBOUND:
            return v
        c = P_get(c, 2)
        if c != 0 and P_kind(c) == 6:
            return P_find_in_row(c, 0, slot)
    return UNBOUND

def P_function(id: Int, name: String, defaults: Int, cells: Int) -> Int:
    f: Int = P_new(9, 4)
    P_set(f, 1, id)
    P_set(f, 2, _fire_num_word(name))
    P_set(f, 3, defaults)
    P_set(f, 4, cells)
    return f

def P_builtin(id: Int, name: String) -> Int:
    f: Int = P_new(11, 2)
    P_set(f, 1, id)
    P_set(f, 2, _fire_num_word(name))
    return f

def P_wrap(kind: Int, f: Int) -> Int:
    return P_set(P_new(kind, 1), 1, f)

def P_method(f: Int, me: Int) -> Int:
    m: Int = P_new(10, 2)
    P_set(m, 1, f)
    P_set(m, 2, me)
    return m

def P_super(c: Int, me: Int) -> Int:
    s: Int = P_new(18, 2)
    P_set(s, 1, c)
    P_set(s, 2, me)
    return s

def P_bind(v: Int, me: Int, c: Int) -> Int:
    k: Int = P_kind(v)
    if k == 9 and me != 0:
        return P_method(v, me)
    if k == 15 and me != 0:
        return P_property_of(v, me)
    if k == 16:
        return P_get(v, 1)
    if k == 17:
        return P_method(P_get(v, 1), c)
    return v

def P_own_attribute(o: Int, slot: Int, name: String, missing: Int, id: Int, having: Int) -> Int:
    k: Int = P_kind(o)
    if (having >> k) & 1 == 1:
        return P_method(P_builtin(id, name), o)
    if P_is_number(k):
        v: Int = P_number_part(o, k, name)
        if v != UNBOUND:
            return v
    if k != 7 and k != 8 and k != 18:
        P_die("an attribute of a builtin type is not lowered on this path")
    return P_attribute(o, slot, name, missing)

def P_number_part(o: Int, k: Int, name: String) -> Int:
    n: Int = _fire_num_word(name)
    if P_same_text(n, _fire_num_word("real")) or k < 3 and P_same_text(n, _fire_num_word("numerator")):
        return P_pos(o)
    if P_same_text(n, _fire_num_word("imag")):
        if k == 3:
            return P_float(0.0)
        return ZERO
    if k < 3 and P_same_text(n, _fire_num_word("denominator")):
        return ZERO + 1
    return UNBOUND

def P_part_attribute(o: Int, slot: Int, name: String, missing: Int, i: Int) -> Int:
    k: Int = P_kind(o)
    if k == 13:
        return P_range_word(o, i - 1)
    if k == 20:
        return P_get(o, i)
    return P_attribute(o, slot, name, missing)

def P_attribute(o: Int, slot: Int, name: String, missing: Int) -> Int:
    k: Int = P_kind(o)
    v: Int = UNBOUND
    c: Int = 0
    if k == 7:
        c = P_get(o, 1)
        v = P_find_in_class(c, slot)
        if v != UNBOUND and P_kind(v) == 15:
            return P_property_of(v, o)
        if P_get(o, slot) != UNBOUND:
            return P_get(o, slot)
        if v != UNBOUND:
            return P_bind(v, o, c)
    elif k == 8:
        v = P_find_in_class(o, slot)
        if v != UNBOUND:
            return P_bind(v, 0, o)
    elif k == 18:
        v = P_find_by_super(o, slot)
        if v != UNBOUND:
            if P_kind(P_get(o, 2)) == 8:
                return P_bind(v, 0, P_get(o, 2))
            return P_bind(v, P_get(o, 2), P_get(P_get(o, 2), 1))
    if k == 7:
        v = P_error_attribute(o, name)
        if v != UNBOUND:
            return v
    elif k > 0 and k < 4:
        v = P_number_part(o, k, name)
        if v != UNBOUND:
            return v
    if slot < 6:
        P_die("a method every object has is not lowered on this path as a value")
    if missing != UNBOUND:
        return missing
    return P_no_attribute(o, name)

def P_no_attribute(o: Int, name: String) -> Int:
    k: Int = P_kind(o)
    t: Int = P_builder()
    if k == 8 or k == 12:
        P_puts(t, _fire_num_word("type object '"))
        P_puts(t, P_name_of(o))
        P_puts(t, _fire_num_word("' has no attribute '"))
    else:
        if k == 18:
            P_puts(t, _fire_num_word("'super"))
        else:
            P_put(t, 39)
            P_puts(t, P_said_type(o))
        P_puts(t, _fire_num_word("' object has no attribute '"))
    P_puts(t, _fire_num_word(name))
    P_put(t, 39)
    return P_raise(_fire_num_word("AttributeError"), P_built(t))

def P_has_method(o: Int, slot: Int) -> Bool:
    k: Int = P_kind(o)
    if k == 18:
        return P_find_by_super(o, slot) != UNBOUND
    if k == 7:
        o = P_get(o, 1)
    elif k != 8:
        return False
    return P_find_in_class(o, slot) != UNBOUND

def P_set_attribute(o: Int, slot: Int, v: Int, name: String) -> Int:
    k: Int = P_kind(o)
    if k == 7:
        if P_keeps_out(o, slot, _fire_num_word(name), _fire_num_word("set"), v):
            return NONE
        P_set(o, slot, v)
        return NONE
    if k == 8:
        P_set(o, slot, v)
        return NONE
    return P_inexact("AttributeError", P_wrong_text(_fire_num_word("'"), o, _fire_num_word("' object has no such attribute to set"), UNBOUND, _fire_num_word("")))

def P_delete_attribute(o: Int, slot: Int, name: String) -> Int:
    k: Int = P_kind(o)
    if k == 7:
        if P_keeps_out(o, slot, _fire_num_word(name), _fire_num_word("delete"), UNBOUND):
            return NONE
    if k != 7 and k != 8:
        return P_inexact("AttributeError", _fire_num_word(name))
    if P_get(o, slot) == UNBOUND:
        return P_no_attribute(o, name)
    P_set(o, slot, UNBOUND)
    return NONE

def P_given(v: Int, name: String) -> Int:
    if v == UNBOUND:
        P_raise(_fire_num_word("NameError"), P_cat(P_cat(_fire_num_word("name '"), _fire_num_word(name)), _fire_num_word("' is not defined")))
    return v

def P_given_free(v: Int, name: String) -> Int:
    if v == UNBOUND:
        P_raise(_fire_num_word("NameError"), P_cat(P_cat(_fire_num_word("cannot access free variable '"), _fire_num_word(name)), _fire_num_word("' where it is not associated with a value in enclosing scope")))
    return v

def P_given_local(v: Int, name: String) -> Int:
    if v == UNBOUND:
        P_raise(_fire_num_word("UnboundLocalError"), P_cat(P_cat(_fire_num_word("cannot access local variable '"), _fire_num_word(name)), _fire_num_word("' where it is not associated with a value")))
    return v

def P_deleted(v: Int, name: String) -> Int:
    P_given(v, name)
    return UNBOUND

def P_cell(v: Int) -> Int:
    return P_store(P_block(1), 0, v)

def P_call_error(name: Int, why: String, what: Int) -> Int:
    return P_inexact("TypeError", P_cat(P_cat(name, _fire_num_word(why)), what))

def P_named(name: String, n: Int, args: Int, names: Int, at: Int, key: String, fallback: Int) -> Int:
    i: Int = 0
    found: Int = UNBOUND
    if at >= 0 and at < n:
        found = P_load(args, at)
    if names != 0:
        while i < P_load(names, 0):
            if P_same_text(P_load(names, i + 1), _fire_num_word(key)):
                if found != UNBOUND:
                    P_call_error(_fire_num_word(name), "() got multiple values for argument ", _fire_num_word(key))
                found = P_load(args, n + i)
            i = i + 1
    if found == UNBOUND:
        return fallback
    return found

def P_argument(f: Int, n: Int, args: Int, names: Int, at: Int, key: String, default: Int) -> Int:
    i: Int = 0
    if names != 0:
        while i < P_load(names, 0):
            if P_same_text(P_load(names, i + 1), _fire_num_word(key)):
                if at >= 0 and at < n:
                    return UNBOUND
                return P_load(args, n + i)
            i = i + 1
    if at >= 0 and at < n:
        return P_load(args, at)
    if default >= 0:
        return P_load(P_get(f, 3), default)
    return UNBOUND

def P_takes(n: Int, names: Int, most: Int, known: String) -> Bool:
    i: Int = 0
    if most >= 0 and n > most:
        return False
    while names != 0 and i < P_load(names, 0):
        if external_call["strstr", Int](known, P_cat(P_cat(_fire_num_word(","), P_load(names, i + 1)), _fire_num_word(","))) == 0:
            return False
        i = i + 1
    return True

def P_place_among(v: Int, name: Int) -> Int:
    i: Int = 0
    while i < P_get(v, 1):
        if P_same_text(P_trimmed_mark(P_item(v, i)), name):
            return i
        i = i + 1
    return -1

def P_trimmed_mark(w: Int) -> Int:
    s: Int = P_text(w)
    n: Int = P_length(s)
    if n > 0 and P_byte(s, n - 1) == 61:
        return P_part(s, 0, n - 1)
    return s

def P_needed(v: Int, start: Int, names: Int) -> Int:
    out: Int = P_seq(5, 4)
    while start < P_get(v, 1):
        s: Int = P_text(P_item(v, start))
        named: Bool = P_byte(s, P_length(s) - 1) == 61
        i: Int = 0
        while names != 0 and i < P_load(names, 0):
            if P_same_text(P_load(names, i + 1), s):
                named = True
            i = i + 1
        if not named:
            P_push(out, P_item(v, start))
        start = start + 1
    return out

def P_plural(b: Int, n: Int, one: String) -> Int:
    P_puts(b, _fire_num_word(one))
    if n != 1:
        P_put(b, 115)
    return b

def P_missing(name: String, v: Int, kind: String) -> Int:
    n: Int = P_get(v, 1)
    b: Int = P_builder()
    P_puts(b, _fire_num_word(name))
    P_puts(b, _fire_num_word("() missing "))
    P_puts(b, P_int_text(n))
    P_puts(b, _fire_num_word(" required "))
    P_puts(b, _fire_num_word(kind))
    P_plural(b, n, " argument")
    P_puts(b, _fire_num_word(": "))
    i: Int = 0
    while i < n:
        if i > 0 and n > 2:
            P_puts(b, _fire_num_word(","))
        if i > 0:
            P_put(b, 32)
        if i > 0 and i == n - 1:
            P_puts(b, _fire_num_word("and "))
        P_put(b, 39)
        P_puts(b, P_text(P_item(v, i)))
        P_put(b, 39)
        i = i + 1
    return P_raise(_fire_num_word("TypeError"), P_built(b))

def P_bad_call(name: String, places: String, keys: String, more: Int, n: Int, names: Int) -> Int:
    v: Int = P_str_split(P_say(places), NONE, P_int(-1))
    ks: Int = P_str_split(P_say(keys), NONE, P_int(-1))
    many: Int = P_get(v, 1)
    b: Int = P_builder()
    P_puts(b, _fire_num_word(name))
    i: Int = 0
    given: Int = 0
    while names != 0 and i < P_load(names, 0):
        key: Int = P_load(names, i + 1)
        at: Int = P_place_among(v, key)
        if at >= 0 and at < n:
            P_puts(b, _fire_num_word("() got multiple values for argument '"))
            P_puts(b, key)
            P_put(b, 39)
            return P_raise(_fire_num_word("TypeError"), P_built(b))
        if P_place_among(ks, key) >= 0:
            given = given + 1
        elif at < 0 and more & 2 == 0:
            P_puts(b, _fire_num_word("() got an unexpected keyword argument '"))
            P_puts(b, key)
            P_put(b, 39)
            return P_inexact("TypeError", P_built(b))
        i = i + 1
    if n > many and more & 1 == 0:
        least: Int = 0
        while least < many and P_same_text(P_trimmed_mark(P_item(v, least)), P_text(P_item(v, least))):
            least = least + 1
        P_puts(b, _fire_num_word("() takes "))
        if least < many:
            P_puts(b, _fire_num_word("from "))
            P_puts(b, P_int_text(least))
            P_puts(b, _fire_num_word(" to "))
        P_puts(b, P_int_text(many))
        if least < many:
            P_plural(b, 2, " positional argument")
        else:
            P_plural(b, many, " positional argument")
        P_puts(b, _fire_num_word(" but "))
        P_puts(b, P_int_text(n))
        if given > 0:
            P_plural(b, n, " positional argument")
            P_puts(b, _fire_num_word(" (and "))
            P_puts(b, P_int_text(given))
            P_plural(b, given, " keyword-only argument")
            P_puts(b, _fire_num_word(")"))
        if n == 1 and given == 0:
            P_puts(b, _fire_num_word(" was given"))
        else:
            P_puts(b, _fire_num_word(" were given"))
        return P_raise(_fire_num_word("TypeError"), P_built(b))
    v = P_needed(v, n, names)
    if P_get(v, 1) > 0:
        return P_missing(name, v, "positional")
    return P_missing(name, P_needed(ks, 0, names), "keyword-only")

def P_check_call(name: String, n: Int, names: Int, most: Int, known: String) -> Int:
    i: Int = 0
    if most >= 0 and n > most:
        P_call_error(_fire_num_word(name), "() takes fewer positional arguments than were given", _fire_num_word(""))
    if names != 0:
        while i < P_load(names, 0):
            key: Int = P_load(names, i + 1)
            if external_call["strstr", Int](known, P_cat(P_cat(_fire_num_word(","), key), _fire_num_word(","))) == 0:
                P_call_error(_fire_num_word(name), "() got an unexpected keyword argument ", key)
            i = i + 1
    return 0

def P_keywords(n: Int, names: String) -> Int:
    p: Int = P_block(n + 1)
    P_store(p, 0, n)
    s: Int = _fire_num_word(names)
    i: Int = 0
    j: Int = 0
    while i < n:
        j = P_length(s)
        P_store(p, i + 1, s)
        while P_byte(s, 0) != 44 and P_byte(s, 0) != 0:
            s = s + 1
        j = s - P_load(p, i + 1)
        P_store(p, i + 1, P_part(P_load(p, i + 1), 0, j))
        s = s + 1
        i = i + 1
    return p

def P_call(f: Int, n: Int, args: Int, names: Int) -> Int:
    k: Int = P_kind(f)
    if k == 9:
        return P_enter(P_get(f, 1), f, n, args, names)
    if k == 11:
        return P_enter_builtin(P_get(f, 1), n, args, names)
    if k == 12:
        return P_enter_type(P_get(f, 1), n, args, names)
    if P_find_special(f, 66) != UNBOUND:
        return P_call(P_bind(P_find_special(f, 66), f, P_get(f, 1)), n, args, names)
    if k != 8 and k != 10:
        return P_wrong(_fire_num_word("'"), f, _fire_num_word("' object is not callable"), UNBOUND, _fire_num_word(""))
    m: Int = n
    if names != 0:
        m = n + P_load(names, 0)
    more: Int = P_block(m + 1)
    external_call["memcpy", Int](more + 8, args, m * 8)
    if k == 10:
        P_store(more, 0, P_get(f, 2))
        return P_call(P_get(f, 1), n + 1, more, names)
    o: Int = P_instance(f)
    P_store(more, 0, o)
    init: Int = P_find_in_class(f, 5)
    if init != UNBOUND or m == 0:
        P_not_abstract(f)
    made: Bool = P_begin_error(o, n, more + 8, names, init)
    if init != UNBOUND:
        r: Int = P_call(init, n + 1, more, names)
        if r != NONE:
            P_wrong(_fire_num_word("__init__() should return None, not '"), r, _fire_num_word("'"), UNBOUND, _fire_num_word(""))
    elif not made and m > 0:
        P_raise(_fire_num_word("TypeError"), P_cat(P_get(f, 1), _fire_num_word("() takes no arguments")))
    return o

def P_call_attribute(o: Int, slot: Int, name: String, n: Int, args: Int, names: Int) -> Int:
    k: Int = P_kind(o)
    f: Int = UNBOUND
    if k == 7 and P_get(o, slot) == UNBOUND:
        f = P_find_in_class(P_get(o, 1), slot)
        if f != UNBOUND and P_kind(f) == 9:
            P_store(args, 0, o)
            return P_enter(P_get(f, 1), f, n + 1, args, names)
    if slot < 6:
        f = P_error_method(o, slot, n, args, names)
        if f != UNBOUND:
            return f
    if slot == 5 and k == 18 and n == 0 and names == 0 and P_find_by_super(o, 5) == UNBOUND:
        return NONE
    return P_call(P_attribute(o, slot, name, UNBOUND), n, args + 8, names)

def P_show_instance(o: Int, plain: Int) -> Int:
    f: Int = UNBOUND
    if plain != 0:
        f = P_find_in_class(P_get(o, 1), 4)
        if f != UNBOUND:
            return P_text_result(o, P_call_one(f, o), _fire_num_word("__str__"))
        if P_is_exception(o):
            return P_error_text(o)
    f = P_find_in_class(P_get(o, 1), 3)
    if f == UNBOUND:
        if P_is_exception(o):
            return P_error_repr(o)
        c: Int = P_dotted_name(P_get(o, 1))
        t: Int = P_bytes(P_length(c) + 64)
        external_call["sprintf", Int32](t, "<%s object at 0x%llx>", c, o - OBJECT)
        return t
    return P_text_result(o, P_call_one(f, o), _fire_num_word("__repr__"))

def P_print_text(w: Int, usual: Int, what: Int) -> Int:
    if w == NONE:
        return usual
    if P_kind(w) != 4:
        P_wrong(P_cat(what, _fire_num_word(" must be None or a string, not ")), w, _fire_num_word(""), UNBOUND, _fire_num_word(""))
    return P_text(w)

def P_print(vs: Int, sep: Int, end: Int) -> Int:
    i: Int = 0
    between: Int = P_print_text(sep, _fire_num_word(" "), _fire_num_word("sep"))
    after: Int = P_print_text(end, _fire_num_word("\n"), _fire_num_word("end"))
    while i < P_get(vs, 1):
        if i > 0:
            P_write(between)
        P_write(P_plain(P_item(vs, i)))
        i = i + 1
    return P_write(after)

def P_print_piece(file: Int, slot: Int, s: Int) -> Int:
    args: Int = P_block(2)
    P_store(args, 1, P_lit(s))
    return P_call_attribute(file, slot, "write", 1, args, 0)

def P_print_file(vs: Int, sep: Int, end: Int, file: Int, slot: Int) -> Int:
    if P_kind(file) == 7 and slot != 0:
        sep = P_print_text(sep, _fire_num_word(" "), _fire_num_word("sep"))
        end = P_print_text(end, _fire_num_word("\n"), _fire_num_word("end"))
        j: Int = 0
        while j < P_get(vs, 1):
            if j > 0:
                P_print_piece(file, slot, sep)
            P_print_piece(file, slot, P_plain(P_item(vs, j)))
            j = j + 1
        P_print_piece(file, slot, end)
        return NONE
    if file != NONE and P_kind(file) != 22:
        P_die("print to this object is not lowered on this path")
    if file == NONE or P_get(file, 1) == 1:
        return P_print(vs, sep, end)
    b: Int = P_builder()
    between: Int = P_print_text(sep, _fire_num_word(" "), _fire_num_word("sep"))
    after: Int = P_print_text(end, _fire_num_word("\n"), _fire_num_word("end"))
    i: Int = 0
    while i < P_get(vs, 1):
        if i > 0:
            P_puts(b, between)
        P_puts(b, P_plain(P_item(vs, i)))
        i = i + 1
    P_puts(b, after)
    P_write_error(P_built(b))
    return NONE

def P_stream(fd: Int) -> Int:
    return P_set(P_new(22, 1), 1, fd)

def P_stream_write(o: Int, w: Int) -> Int:
    if P_kind(w) != 4:
        P_wrong(_fire_num_word("write() argument must be str, not "), w, _fire_num_word(""), UNBOUND, _fire_num_word(""))
    if P_get(o, 1) == 1:
        P_write(P_text(w))
    else:
        P_write_error(P_text(w))
    return P_int(P_chars(P_text(w)))

def P_stream_flush(o: Int) -> Int:
    return NONE

def P_print_one(v: Int) -> Int:
    P_write(P_plain(v))
    return P_write("\n")

def P_rest(n: Int, args: Int, at: Int) -> Int:
    out: Int = P_seq(6, 4)
    while at < n:
        P_push(out, P_load(args, at))
        at = at + 1
    return out

def P_count_wrong(name: String) -> Int:
    return P_call_error(_fire_num_word(name), "() was given arguments it does not take", _fire_num_word(""))

def P_no_method(o: Int, name: String) -> Int:
    return P_wrong(_fire_num_word("'"), o, P_cat(_fire_num_word("' object has no attribute '"), P_cat(_fire_num_word(name), _fire_num_word("'"))), UNBOUND, _fire_num_word(""))

def P_call_with(f: Int, args: Int) -> Int:
    return P_call(f, P_get(args, 1), P_get(args, 3), 0)

def P_shifted(args: Int) -> Int:
    n: Int = P_get(args, 1)
    p: Int = P_block(n + 1)
    external_call["memcpy", Int](p + 8, P_get(args, 3), n * 8)
    return p

def P_sum(v: Int, start: Int) -> Int:
    if P_kind(start) == 4:
        P_error("TypeError", "sum() can't sum strings [use ''.join(seq) instead]")
    it: Int = P_iter(v)
    e: Int = P_next(it)
    total: Int = start
    lost: Float64 = 0.0
    while e != STOP:
        if P_kind(total) == 3 and P_is_number(P_kind(e)):
            x: Float64 = P_double(e)
            s: Float64 = _fire_float_word(total)
            t: Float64 = s + x
            if P_size(s) >= P_size(x):
                lost = lost + ((s - t) + x)
            else:
                lost = lost + ((x - t) + s)
            total = P_float(t)
        else:
            if lost != 0.0 and lost - lost == 0.0:
                total = P_float(_fire_float_word(total) + lost)
            lost = 0.0
            total = P_add(total, e)
        e = P_next(it)
    if lost != 0.0 and lost - lost == 0.0:
        total = P_float(_fire_float_word(total) + lost)
    return total

def P_size(x: Float64) -> Float64:
    if x < 0.0:
        return -x
    return x

def P_any(v: Int) -> Int:
    it: Int = P_iter(v)
    e: Int = P_next(it)
    while e != STOP:
        if P_truth(e):
            return TRUE
        e = P_next(it)
    return FALSE

def P_all(v: Int) -> Int:
    it: Int = P_iter(v)
    e: Int = P_next(it)
    while e != STOP:
        if not P_truth(e):
            return FALSE
        e = P_next(it)
    return TRUE

def P_key_of(key: Int, e: Int) -> Int:
    if key == NONE:
        return e
    return P_call_one(key, e)

def P_extreme(v: Int, key: Int, fallback: Int, op: Int) -> Int:
    it: Int = P_iter(v)
    best: Int = P_next(it)
    if best == STOP:
        if fallback == UNBOUND:
            if op == 0:
                P_error("ValueError", "min() iterable argument is empty")
            P_error("ValueError", "max() iterable argument is empty")
        return fallback
    held: Int = P_key_of(key, best)
    e: Int = P_next(it)
    while e != STOP:
        k: Int = P_key_of(key, e)
        if P_truth(P_less(k, held, op)):
            best = e
            held = k
        e = P_next(it)
    return best

def P_sorted(v: Int, key: Int, reverse: Int) -> Int:
    out: Int = P_new_list(v)
    P_sort(out, key, reverse)
    return out

def P_sort(v: Int, key: Int, reverse: Int) -> Int:
    n: Int = P_get(v, 1)
    back: Bool = P_truth(reverse)
    keys: Int = P_block(n)
    vals: Int = P_block(n)
    i: Int = 0
    while i < n:
        j: Int = i
        if back:
            j = n - 1 - i
        P_store(vals, j, P_item(v, i))
        P_store(keys, j, P_key_of(key, P_item(v, i)))
        i = i + 1
    P_merge_sort(keys, vals, n)
    i = 0
    while i < n:
        j = i
        if back:
            j = n - 1 - i
        P_store(P_get(v, 3), j, P_load(vals, i))
        i = i + 1
    return NONE

def P_merge_sort(keys: Int, vals: Int, n: Int) -> Int:
    width: Int = 1
    k2: Int = P_block(n)
    v2: Int = P_block(n)
    while width < n:
        lo: Int = 0
        while lo < n:
            P_merge(keys, vals, k2, v2, lo, width, n)
            lo = lo + 2 * width
        external_call["memcpy", Int](keys, k2, n * 8)
        external_call["memcpy", Int](vals, v2, n * 8)
        width = width * 2
    return 0

def P_merge(keys: Int, vals: Int, k2: Int, v2: Int, lo: Int, width: Int, n: Int) -> Int:
    mid: Int = lo + width
    if mid > n:
        mid = n
    hi: Int = mid + width
    if hi > n:
        hi = n
    i: Int = lo
    j: Int = mid
    at: Int = lo
    while at < hi:
        right: Bool = i >= mid
        if not right and j < hi:
            right = P_truth(P_less(P_load(keys, j), P_load(keys, i), 0))
        if right:
            P_store(k2, at, P_load(keys, j))
            P_store(v2, at, P_load(vals, j))
            j = j + 1
        else:
            P_store(k2, at, P_load(keys, i))
            P_store(v2, at, P_load(vals, i))
            i = i + 1
        at = at + 1
    return 0
'''

_NUMBERS = r'''
def P_is_space(c: Int) -> Bool:
    return c == 32 or c >= 9 and c <= 13 or c >= 28 and c <= 31

def P_trimmed(s: Int) -> Int:
    i: Int = 0
    j: Int = P_length(s)
    while P_is_space(P_byte(s, i)):
        i = i + 1
    while j > i and P_is_space(P_byte(s, j - 1)):
        j = j - 1
    return P_part(s, i, j)

def P_digit_value(c: Int) -> Int:
    if c >= 48 and c <= 57:
        return c - 48
    if c >= 97 and c <= 122:
        return c - 87
    if c >= 65 and c <= 90:
        return c - 55
    return 99

def P_plain_digits(s: Int) -> Int:
    return s

def P_digits_of(w: Int) -> Int:
    if P_kind(w) == 23:
        return P_text(P_bytes_latin(w))
    return P_plain_digits(P_text(w))

def P_no_int(w: Int, base: Int) -> Int:
    t: Int = P_builder()
    P_puts(t, _fire_num_word("invalid literal for int() with base "))
    P_puts(t, P_int_text(base))
    P_puts(t, _fire_num_word(": "))
    P_puts(t, P_show(w, 0))
    return P_raise(_fire_num_word("ValueError"), P_built(t))

def P_parse_int(w: Int, base: Int) -> Int:
    s: Int = P_trimmed(P_digits_of(w))
    i: Int = 0
    negative: Bool = P_byte(s, 0) == 45
    if negative or P_byte(s, 0) == 43:
        i = 1
    asked: Int = base
    if P_byte(s, i) == 48:
        c: Int = P_byte(s, i + 1) | 32
        meant: Int = 0
        if c == 120:
            meant = 16
        if c == 111:
            meant = 8
        if c == 98:
            meant = 2
        if meant != 0 and (base == 0 or base == meant):
            base = meant
            i = i + 2
            if P_byte(s, i) == 95:
                i = i + 1
    if base == 0:
        base = 10
        if P_byte(s, i) == 48 and P_length(s) > i + 1:
            P_die("int() of a string that starts with 0, to base 0, is not lowered on this path")
    n: Int = 0
    if P_byte(s, i) == 0:
        return P_no_int(w, asked)
    if P_length(s) - i > 11:
        n = P_big_parsed(s, i, base, negative)
        if n == UNBOUND:
            return P_no_int(w, asked)
        return n
    wants: Bool = True
    while P_byte(s, i) != 0:
        d: Int = P_digit_value(P_byte(s, i))
        if P_byte(s, i) == 95 and not wants:
            wants = True
        elif d < base:
            n = n * base - d
            wants = False
        else:
            return P_no_int(w, asked)
        i = i + 1
    if wants:
        return P_no_int(w, asked)
    if negative:
        return P_int(n)
    return P_int(0 - n)

def P_to_int(w: Int) -> Int:
    k: Int = P_kind(w)
    if P_is_whole(k):
        return P_pos(w)
    if k == 4 or k == 23:
        return P_parse_int(w, 10)
    if P_find_special(w, 68) != UNBOUND:
        r: Int = P_by(w, 68, 0, 0, 0)
        if not P_is_whole(P_kind(r)):
            P_wrong_result(w, _fire_num_word("__int__"), "an int", r)
        return P_pos(r)
    if P_index_word(w) != w:
        return P_pos(P_index_word(w))
    if k != 3:
        return P_wrong(_fire_num_word("int() argument must be a string, a bytes-like object or a real number, not '"), w, _fire_num_word("'"), UNBOUND, _fire_num_word(""))
    x: Float64 = _fire_float_word(w)
    if x != x:
        P_error("ValueError", "cannot convert float NaN to integer")
    if x - x != 0.0:
        P_error("OverflowError", "cannot convert float infinity to integer")
    return P_whole_word(x)

def P_whole(x: Float64) -> Int:
    if x >= 9223372036854775808.0 or x < -9223372036854775808.0:
        P_die("OverflowError: this float is an integer outside the signed 64-bit range this target keeps one in")
    return Int(x)

def P_to_int_base(w: Int, base: Int) -> Int:
    n: Int = P_index_of(base)
    if P_kind(w) != 4 and P_kind(w) != 23:
        P_error("TypeError", "int() can't convert non-string with explicit base")
    if n != 0 and (n < 2 or n > 36):
        P_error("ValueError", "int() base must be >= 2 and <= 36, or 0")
    return P_parse_int(w, n)

def P_digits_end(s: Int, i: Int) -> Int:
    start: Int = i
    while P_byte(s, i) >= 48 and P_byte(s, i) <= 57 or P_byte(s, i) == 95 and i > start and P_byte(s, i - 1) != 95 and P_byte(s, i + 1) >= 48 and P_byte(s, i + 1) <= 57:
        i = i + 1
    return i

def P_to_float(w: Int) -> Int:
    k: Int = P_kind(w)
    if P_is_number(k):
        return P_float(P_double(w))
    if P_find_special(w, 69) != UNBOUND:
        r: Int = P_by(w, 69, 0, 0, 0)
        if P_kind(r) != 3:
            P_wrong_result(w, _fire_num_word("__float__"), "a float", r)
        return r
    if P_index_word(w) != w:
        return P_float(P_double(P_index_word(w)))
    if k != 4 and k != 23:
        return P_wrong(_fire_num_word("float() argument must be a string or a real number, not '"), w, _fire_num_word("'"), UNBOUND, _fire_num_word(""))
    s: Int = P_trimmed(P_digits_of(w))
    i: Int = 0
    if P_byte(s, 0) == 45 or P_byte(s, 0) == 43:
        i = 1
    low: Int = P_text(P_str_lower(P_lit(P_part(s, i, P_length(s)))))
    x: Float64 = 0.0
    if P_same_text(low, _fire_num_word("inf")) or P_same_text(low, _fire_num_word("infinity")):
        x = 1e308 * 10.0
        if P_byte(s, 0) == 45:
            x = -x
        return P_float(x)
    if P_same_text(low, _fire_num_word("nan")):
        return 9221120237041090560
    j: Int = P_digits_end(s, i)
    n: Int = j - i
    if P_byte(s, j) == 46:
        i = j + 1
        j = P_digits_end(s, i)
        n = n + j - i
    if n > 0 and (P_byte(s, j) == 101 or P_byte(s, j) == 69):
        i = j + 1
        if P_byte(s, i) == 45 or P_byte(s, i) == 43:
            i = i + 1
        j = P_digits_end(s, i)
        if j == i:
            n = 0
    if n == 0 or P_byte(s, j) != 0:
        P_raise(_fire_num_word("ValueError"), P_cat(_fire_num_word("could not convert string to float: "), P_show(w, 0)))
    return P_float(P_parse_double(P_text(P_str_replace(P_lit(s), P_lit(_fire_num_word("_")), P_lit(_fire_num_word("")), P_int(-1)))))

def P_round(w: Int) -> Int:
    k: Int = P_kind(w)
    if P_is_whole(k):
        return P_pos(w)
    if P_find_special(w, 70) != UNBOUND:
        return P_by(w, 70, 0, 0, 0)
    if k != 3:
        return P_wrong(_fire_num_word("type "), w, _fire_num_word(" doesn't define __round__ method"), UNBOUND, _fire_num_word(""))
    x: Float64 = _fire_float_word(w)
    if x != x:
        P_error("ValueError", "cannot convert float NaN to integer")
    if x - x != 0.0:
        P_error("OverflowError", "cannot convert float infinity to integer")
    if P_size(x) >= 4503599627370496.0:
        return P_whole_word(x)
    n: Int = P_whole(x)
    rest: Float64 = P_size(x - Float64(n))
    if rest > 0.5 or rest == 0.5 and (n & 1) == 1:
        if x < 0.0:
            n = n - 1
        else:
            n = n + 1
    return P_int(n)

def P_round_to(w: Int, places: Int) -> Int:
    if P_find_special(w, 70) != UNBOUND:
        return P_by(w, 70, 1, places, 0)
    if places == NONE:
        return P_round(w)
    n: Int = P_index_of(places)
    k: Int = P_kind(w)
    if P_is_whole(k):
        if n >= 0:
            return P_pos(w)
        return P_whole_round(w, 0 - n)
    if k != 3:
        return P_round(w)
    x: Float64 = _fire_float_word(w)
    if x - x != 0.0 or n > 300:
        return w
    if n < 0:
        return P_float(P_round_tens(x, 0 - n))
    return P_float(P_parse_double(P_fixed(x, n)))

def P_round_tens(x: Float64, places: Int) -> Float64:
    t: Int = P_fixed(P_size(x), 60)
    n: Int = P_spec_end(t, 0)
    r: Int = P_builder()
    if places > n:
        return P_signed_zero(x)
    P_puts(r, P_part(t, 0, n - places))
    up: Bool = P_byte(t, n - places) >= 53
    if P_byte(t, n - places) == 53:
        i: Int = n - places + 1
        while P_byte(t, i) == 48 or P_byte(t, i) == 46:
            i = i + 1
        if P_byte(t, i) == 0 and (places == n or (P_byte(t, n - places - 1) & 1) == 0):
            up = False
    k: Int = P_built(r)
    if up:
        k = P_next_up(k)
    if P_byte(k, 0) == 0:
        return P_signed_zero(x)
    r = P_builder()
    P_puts(r, k)
    while places > 0:
        P_put(r, 48)
        places = places - 1
    if x < 0.0:
        return -P_parse_double(P_built(r))
    return P_parse_double(P_built(r))

def P_float_sign(x: Float64) -> Bool:
    return _fire_num_word(x) < 0

def P_signed_zero(x: Float64) -> Float64:
    if P_float_sign(x):
        return -0.0
    return 0.0

def P_next_up(s: Int) -> Int:
    i: Int = P_length(s) - 1
    while i >= 0 and P_byte(s, i) == 57:
        P_set_byte(s, i, 48)
        i = i - 1
    if i < 0:
        return P_cat(_fire_num_word("1"), s)
    P_set_byte(s, i, P_byte(s, i) + 1)
    return s

def P_fixed(x: Float64, places: Int) -> Int:
    t: Int = P_bytes(places + 400)
    external_call["snprintf", Int32](t, places + 400, "%.*f", places, x)
    return t

def P_radix(w: Int, base: Int, mark: Int) -> Int:
    w = P_index_word(w)
    if not P_is_whole(P_kind(w)):
        P_index_of(w)
    b: Int = P_builder()
    if P_whole_order(w, ZERO) < 0:
        P_put(b, 45)
    P_put(b, 48)
    P_put(b, mark)
    P_puts(b, P_whole_digits(w, base))
    return P_lit(P_built(b))

def P_digits(n: Int, base: Int) -> Int:
    t: Int = P_bytes(70)
    i: Int = 69
    d: Int = 0
    P_set_byte(t, 69, 0)
    if n == 0:
        P_set_byte(t, 68, 48)
        return t + 68
    while n != 0:
        d = n % base
        if n < 0 and d != 0:
            d = base - d
            n = n + d
        elif n < 0:
            d = 0
        else:
            n = n - d
        n = n // base
        i = i - 1
        P_set_byte(t, i, P_digit(d))
    return t + i

def P_chr(w: Int) -> Int:
    if P_is_big(w):
        w = P_int(-1)
    n: Int = P_index_of(w)
    if n < 0 or n > 1114111:
        P_error("ValueError", "chr() arg not in range(0x110000)")
    if n == 0 or n > 127:
        P_die("a character outside ASCII, or of 0, in a program that has none in its text")
    return P_lit(P_set_byte(P_set_byte(P_bytes(1), 0, n), 1, 0))

def P_ord(w: Int) -> Int:
    if P_kind(w) == 23:
        if P_get(w, 1) != 1:
            P_wrong_place("TypeError", "ord() expected a character, but string of length ", P_get(w, 1), " found", -1, "")
        return P_at(w, ZERO)
    if P_kind(w) != 4:
        P_wrong(_fire_num_word("ord() expected string of length 1, but "), w, _fire_num_word(" found"), UNBOUND, _fire_num_word(""))
    n: Int = P_chars(P_text(w))
    if n != 1:
        P_wrong_place("TypeError", "ord() expected a character, but string of length ", n, " found", -1, "")
    return P_int(P_code(P_text(w), 0))

def P_is_integer(w: Int) -> Int:
    if P_is_whole(P_kind(w)):
        return TRUE
    x: Float64 = _fire_float_word(w)
    if x - x != 0.0:
        return FALSE
    if P_size(x) >= 4503599627370496.0:
        return TRUE
    return P_bool(Float64(Int(x)) == x)

def P_bit_length(w: Int) -> Int:
    if P_is_big(w):
        return P_int(P_mag_bits(P_get(w, 3), P_get(w, 2)))
    n: Int = P_num(w)
    if n == -9223372036854775807 - 1:
        return P_int(64)
    if n < 0:
        n = 0 - n
    r: Int = 0
    while n > 0:
        n = n >> 1
        r = r + 1
    return P_int(r)
'''

_FORMAT = r'''
def P_spec_int(s: Int, at: Int) -> Int:
    n: Int = 0
    while P_byte(s, at) >= 48 and P_byte(s, at) <= 57:
        n = n * 10 + P_byte(s, at) - 48
        at = at + 1
    return n

def P_spec_end(s: Int, at: Int) -> Int:
    while P_byte(s, at) >= 48 and P_byte(s, at) <= 57:
        at = at + 1
    return at

def P_is_align(c: Int) -> Bool:
    return c == 60 or c == 62 or c == 94 or c == 61

def P_padded(head: Int, body: Int, width: Int, align: Int, fill: Int) -> Int:
    pad: Int = width - P_length(head) - P_chars(body)
    if pad <= 0:
        return P_cat(head, body)
    left: Int = 0
    if align == 62:
        left = pad
    if align == 94:
        left = pad // 2
    b: Int = P_builder()
    i: Int = 0
    while i < left:
        P_put_code(b, fill)
        i = i + 1
    P_puts(b, head)
    if align == 61:
        while i < pad:
            P_put_code(b, fill)
            i = i + 1
    P_puts(b, body)
    while i < pad:
        P_put_code(b, fill)
        i = i + 1
    return P_built(b)

def P_grouped(s: Int, mark: Int, every: Int) -> Int:
    n: Int = P_spec_end(s, 0)
    if every == 4:
        n = P_length(s)
    b: Int = P_builder()
    i: Int = 0
    while i < n:
        if i > 0 and (n - i) % every == 0:
            P_put(b, mark)
        P_put(b, P_byte(s, i))
        i = i + 1
    P_puts(b, s + n)
    return P_built(b)

def P_bad_format(w: Int, c: Int) -> Int:
    t: Int = P_builder()
    P_puts(t, _fire_num_word("Unknown format code '"))
    P_put(t, c)
    P_puts(t, _fire_num_word("' for object of type '"))
    P_puts(t, P_type_name(w))
    P_put(t, 39)
    return P_raise(_fire_num_word("ValueError"), P_built(t))

def P_float_body(x: Float64, c: Int, places: Int) -> Int:
    if x - x != 0.0:
        return P_special_float(x)
    if places > 300:
        P_die("a float with more than 300 places is not lowered on this path")
    t: Int = 0
    if c == 0 and places < 0:
        return P_float_text(x)
    if c == 0:
        if places == 0:
            places = 1
        return P_lay_out(P_scientific_wide(x, places), places - 1)
    if places < 0:
        places = 6
    if c == 102:
        return P_fixed(x, places)
    if c == 101:
        return P_scientific_wide(x, places + 1)
    if places == 0:
        places = 1
    t = P_bytes(400)
    external_call["snprintf", Int32](t, 400, "%.*g", places, x)
    return t

def P_scientific_wide(x: Float64, digits: Int) -> Int:
    t: Int = P_bytes(400)
    external_call["snprintf", Int32](t, 400, "%.*e", digits - 1, x)
    return t

def P_upper_text(s: Int) -> Int:
    return P_text(P_str_upper(P_lit(s)))

def P_format(w: Int, given: Int) -> Int:
    return P_lit(P_formatted(w, P_text(given)))

def P_formatted(w: Int, s: Int) -> Int:
    k: Int = P_kind(w)
    if P_find_special(w, 72) != UNBOUND:
        return P_text_result(w, P_by(w, 72, 1, P_lit(s), 0), _fire_num_word("__format__"))
    if P_byte(s, 0) == 0:
        return P_plain(w)
    if k == 0 or k > 4:
        P_wrong(_fire_num_word("unsupported format string passed to "), w, _fire_num_word(".__format__"), UNBOUND, _fire_num_word(""))
    fill: Int = 32
    align: Int = 0
    at: Int = 0
    filled: Bool = P_is_align(P_byte(s, P_after(s, 0)))
    if filled:
        fill = P_code(s, 0)
        at = P_after(s, 0)
        align = P_byte(s, at)
        at = at + 1
    elif P_is_align(P_byte(s, 0)):
        align = P_byte(s, 0)
        at = 1
    sign: Int = 45
    if P_byte(s, at) == 43 or P_byte(s, at) == 45 or P_byte(s, at) == 32:
        sign = P_byte(s, at)
        at = at + 1
        if k == 4:
            P_error("ValueError", "Sign not allowed in string format specifier")
    marked: Bool = P_byte(s, at) == 35
    if marked:
        at = at + 1
        if k == 4:
            P_error("ValueError", "Alternate form (#) not allowed in string format specifier")
    zero: Bool = P_byte(s, at) == 48 and not filled
    if zero:
        at = at + 1
        fill = 48
        if align == 0 and k != 4:
            align = 61
    width: Int = P_spec_int(s, at)
    at = P_spec_end(s, at)
    group: Int = 0
    if P_byte(s, at) == 44 or P_byte(s, at) == 95:
        group = P_byte(s, at)
        at = at + 1
        if k == 4:
            P_error("ValueError", "Cannot specify ',' with 's'.")
        if zero or align == 61 and fill == 48:
            P_die("a grouped number with leading zeros is not lowered on this path")
    places: Int = -1
    if P_byte(s, at) == 46:
        at = at + 1
        if P_spec_end(s, at) == at:
            P_error("ValueError", "Format specifier missing precision")
        places = P_spec_int(s, at)
        at = P_spec_end(s, at)
    c: Int = P_byte(s, at)
    if c != 0 and P_byte(s, at + 1) != 0:
        P_die("this format specifier is not valid, or not lowered on this path")
    if c == 110 and P_is_number(k):
        # A number as the locale writes it, and a program starts in the C one.
        c = 100
        if k == 3:
            c = 103
    if k == 4:
        return P_format_text(w, c, align, fill, width, places)
    return P_format_number(w, c, align, fill, width, places, sign, marked, group)

def P_format_text(w: Int, c: Int, align: Int, fill: Int, width: Int, places: Int) -> Int:
    if c != 0 and c != 115:
        P_bad_format(w, c)
    if align == 61:
        P_inexact("ValueError", _fire_num_word("'=' alignment not allowed in string format specifier"))
    if align == 0:
        align = 60
    t: Int = P_text(w)
    if places >= 0 and places < P_chars(t):
        t = P_part(t, 0, P_offset(t, places))
    return P_padded(_fire_num_word(""), t, width, align, fill)

def P_format_number(w: Int, c: Int, align: Int, fill: Int, width: Int, places: Int, sign: Int, marked: Bool, group: Int) -> Int:
    k: Int = P_kind(w)
    head: Int = P_builder()
    body: Int = 0
    negative: Bool = False
    if align == 0:
        align = 62
    if c == 99 and k != 3:
        if sign != 45:
            P_inexact("ValueError", _fire_num_word("Sign not allowed with integer format specifier 'c'"))
        body = P_text(P_chr(w))
        if align == 61 or align == 62:
            align = 60
            if width > 1:
                P_die("a width with format code 'c' is not lowered on this path")
        return P_padded(_fire_num_word(""), body, width, align, fill)
    base: Int = 0
    if c == 0 or c == 100:
        base = 10
    if c == 120 or c == 88:
        base = 16
    if c == 111:
        base = 8
    if c == 98:
        base = 2
    if k != 3 and base != 0:
        if places >= 0:
            P_error("ValueError", "Precision not allowed in integer format specifier")
        negative = P_whole_order(w, ZERO) < 0
        body = P_whole_digits(w, base)
        if group == 44 and base != 10:
            P_inexact("ValueError", _fire_num_word("Cannot specify ',' with this format code"))
        if group != 0:
            if base == 10:
                body = P_grouped(body, group, 3)
            else:
                body = P_grouped(body, group, 4)
        if c == 88:
            body = P_upper_text(body)
    else:
        low: Int = c | 32
        if c == 0:
            low = 0
        if low != 0 and low != 102 and low != 101 and low != 103 and c != 37:
            P_bad_format(w, c)
        if marked:
            P_die("the alternate form of a float is not lowered on this path")
        x: Float64 = P_double(w)
        if c == 37:
            x = x * 100.0
            low = 102
        negative = _fire_num_word(x) < 0 and x == x
        body = P_float_body(x, low, places)
        if negative:
            body = body + 1
        if group != 0:
            body = P_grouped(body, group, 3)
        if c == 37:
            body = P_cat(body, _fire_num_word("%"))
        if c == 70 or c == 69 or c == 71:
            body = P_upper_text(body)
    if negative:
        P_put(head, 45)
    elif sign != 45:
        P_put(head, sign)
    if marked and base != 10 and base != 0:
        P_put(head, 48)
        P_put(head, c)
    return P_padded(P_built(head), body, width, align, fill)

def P_percent(f: Int, given: Int) -> Int:
    given = P_held(given)
    s: Int = P_text(f)
    b: Int = P_builder()
    args: Int = given
    if P_kind(given) != 6:
        args = P_push(P_seq(6, 1), given)
    used: Int = 0
    i: Int = 0
    while P_byte(s, i) != 0:
        if P_byte(s, i) != 37:
            P_put(b, P_byte(s, i))
            i = i + 1
            continue
        i = i + 1
        if P_byte(s, i) == 37:
            P_put(b, 37)
            i = i + 1
            continue
        w: Int = UNBOUND
        if P_byte(s, i) == 40:
            if P_kind(given) < 30:
                P_wrong(_fire_num_word("format requires a mapping, not "), given, _fire_num_word(""), UNBOUND, _fire_num_word(""))
            start: Int = i + 1
            while P_byte(s, i) != 41:
                if P_byte(s, i) == 0:
                    P_inexact("ValueError", _fire_num_word("incomplete format key"))
                i = i + 1
            w = P_hashed_at(given, P_lit(P_part(s, start, i)))
            i = i + 1
        align: Int = 62
        fill: Int = 32
        sign: Int = 45
        marked: Bool = False
        flag: Bool = True
        while flag:
            c: Int = P_byte(s, i)
            if c == 45:
                align = 60
            elif c == 48:
                fill = 48
            elif c == 43:
                sign = 43
            elif c == 32:
                if sign == 45:
                    sign = 32
            elif c == 35:
                marked = True
            else:
                flag = False
            if flag:
                i = i + 1
        width: Int = 0
        if P_byte(s, i) == 42:
            width = P_index_of(P_percent_argument(args, used))
            used = used + 1
            i = i + 1
            if width < 0:
                align = 60
                width = 0 - width
        else:
            width = P_spec_int(s, i)
            i = P_spec_end(s, i)
        places: Int = -1
        if P_byte(s, i) == 46:
            i = i + 1
            if P_byte(s, i) == 42:
                places = P_index_of(P_percent_argument(args, used))
                used = used + 1
                i = i + 1
                if places < 0:
                    places = 0
            else:
                places = P_spec_int(s, i)
                i = P_spec_end(s, i)
        c = P_byte(s, i)
        if c == 0:
            P_inexact("ValueError", _fire_num_word("stray %"))
        i = i + 1
        if w == UNBOUND:
            w = P_percent_argument(args, used)
        P_puts(b, P_converted(w, c, align, fill, width, places, sign, marked))
        used = used + 1
    if used < P_get(args, 1):
        if used > 0 or P_kind(given) != 5 and P_kind(given) != 13 and P_kind(given) != 30 and P_find_special(given, 60) == UNBOUND:
            P_wrong_place("TypeError", "not all arguments converted during string formatting (required ", used, ", got ", P_get(args, 1), ")")
    return P_lit(P_built(b))

def P_percent_argument(args: Int, i: Int) -> Int:
    if i >= P_get(args, 1):
        P_wrong_place("TypeError", "not enough arguments for format string (got ", P_get(args, 1), ")", -1, "")
    return P_item(args, i)

def P_converted(w: Int, c: Int, align: Int, fill: Int, width: Int, places: Int, sign: Int, marked: Bool) -> Int:
    if c != 115 and c != 114 and c != 97:
        w = P_index_word(w)
    k: Int = P_kind(w)
    t: Int = 0
    if c == 115 or c == 114 or c == 97:
        if c == 115:
            t = P_plain(w)
        else:
            t = P_show(w, 0)
        if c == 97:
            t = P_escaped(t)
        if places >= 0 and places < P_chars(t):
            t = P_part(t, 0, P_offset(t, places))
        return P_padded(_fire_num_word(""), t, width, align, 32)
    if c == 99:
        if k == 4 and P_chars(P_text(w)) == 1:
            return P_padded(_fire_num_word(""), P_text(w), width, align, 32)
        return P_padded(_fire_num_word(""), P_text(P_chr(w)), width, align, 32)
    if c == 105 or c == 117:
        c = 100
    whole: Bool = c == 100 or c == 120 or c == 88 or c == 111
    low: Int = c | 32
    if not whole and low != 102 and low != 101 and low != 103:
        P_inexact("ValueError", _fire_num_word("unsupported format character"))
    if not P_is_number(k):
        P_wrongly(_fire_num_word("% format: a real number is required, not "), w, _fire_num_word(""), UNBOUND, _fire_num_word(""))
    if whole and k == 3:
        if c != 100:
            P_wrongly(_fire_num_word("% format: an integer is required, not "), w, _fire_num_word(""), UNBOUND, _fire_num_word(""))
        w = P_to_int(w)
    if whole and places >= 0:
        P_die("a precision with an integer % conversion is not lowered on this path")
    if align == 62 and fill == 48:
        align = 61
    if align == 60:
        fill = 32
    return P_format_number(w, c, align, fill, width, places, sign, marked, 0)
'''

_TEXT = r'''
def P_need_text(w: Int) -> Int:
    if P_kind(w) != 4:
        P_wrongly(_fire_num_word("a str is needed, not "), w, _fire_num_word(""), UNBOUND, _fire_num_word(""))
    return P_text(w)

def P_is_lower(c: Int) -> Bool:
    return c >= 97 and c <= 122

def P_is_upper(c: Int) -> Bool:
    return c >= 65 and c <= 90

def P_is_title(c: Int) -> Bool:
    return False

def P_recased(w: Int, how: Int) -> Int:
    s: Int = P_text(w)
    n: Int = P_length(s)
    t: Int = P_bytes(n)
    i: Int = 0
    start: Bool = True
    while i < n:
        c: Int = P_byte(s, i)
        lower: Bool = P_is_lower(c)
        upper: Bool = P_is_upper(c)
        if lower and (how == 0 or how == 2 or start and (how == 3 or how == 4)):
            c = c - 32
        elif upper and (how == 1 or how == 2 or how == 5 or not start and how >= 3):
            c = c + 32
        if how == 3:
            start = not lower and not upper
        else:
            start = False
        P_set_byte(t, i, c)
        i = i + 1
    return P_lit(P_set_byte(t, n, 0))

def P_str_upper(w: Int) -> Int:
    return P_recased(w, 0)

def P_str_lower(w: Int) -> Int:
    return P_recased(w, 1)

def P_str_swapcase(w: Int) -> Int:
    return P_recased(w, 2)

def P_str_title(w: Int) -> Int:
    return P_recased(w, 3)

def P_str_capitalize(w: Int) -> Int:
    return P_recased(w, 4)

def P_str_casefold(w: Int) -> Int:
    return P_recased(w, 5)

def P_strip(w: Int, chars: Int, sides: Int) -> Int:
    s: Int = P_text(w)
    of: Int = 0
    if chars != NONE:
        of = P_need_text(chars)
    i: Int = 0
    j: Int = P_length(s)
    if sides & 1:
        while i < j and P_strips(P_code(s, i), of):
            i = P_after(s, i)
    if sides & 2:
        while j > i and P_strips(P_code(s, P_before(s, j)), of):
            j = P_before(s, j)
    return P_lit(P_part(s, i, j))

def P_strips(c: Int, of: Int) -> Bool:
    if of == 0:
        return P_is_space(c)
    i: Int = 0
    while P_byte(of, i) != 0:
        if P_code(of, i) == c:
            return True
        i = P_after(of, i)
    return False

def P_str_strip(w: Int, chars: Int) -> Int:
    return P_strip(w, chars, 3)

def P_str_lstrip(w: Int, chars: Int) -> Int:
    return P_strip(w, chars, 1)

def P_str_rstrip(w: Int, chars: Int) -> Int:
    return P_strip(w, chars, 2)

def P_matches(s: Int, at: Int, part: Int, n: Int) -> Bool:
    return external_call["strncmp", Int32](s + at, part, n) == 0

def P_search(s: Int, part: Int, start: Int, stop: Int, back: Bool) -> Int:
    m: Int = P_length(part)
    i: Int = start
    if back:
        i = stop - m
        while i >= start:
            if P_matches(s, i, part, m):
                return i
            i = i - 1
        return -1
    while i + m <= stop:
        if P_matches(s, i, part, m):
            return i
        i = i + 1
    return -1

def P_find(w: Int, part: Int, start: Int, stop: Int, back: Bool) -> Int:
    s: Int = P_text(w)
    n: Int = P_chars(s)
    P_need_text(part)
    if start != NONE and P_num(start) > n:
        return -1
    i: Int = P_offset(s, P_bound_of(start, n, 1, 0))
    i = P_search(s, P_text(part), i, P_offset(s, P_bound_of(stop, n, 1, n)), back)
    if i < 0:
        return i
    return P_index_at(s, i)

def P_str_find(w: Int, part: Int, start: Int, stop: Int) -> Int:
    return P_int(P_find(w, part, start, stop, False))

def P_str_rfind(w: Int, part: Int, start: Int, stop: Int) -> Int:
    return P_int(P_find(w, part, start, stop, True))

def P_str_index(w: Int, part: Int, start: Int, stop: Int) -> Int:
    i: Int = P_find(w, part, start, stop, False)
    if i < 0:
        P_error("ValueError", "substring not found")
    return P_int(i)

def P_str_rindex(w: Int, part: Int, start: Int, stop: Int) -> Int:
    i: Int = P_find(w, part, start, stop, True)
    if i < 0:
        P_error("ValueError", "substring not found")
    return P_int(i)

def P_str_count(w: Int, part: Int, start: Int, stop: Int) -> Int:
    s: Int = P_text(w)
    n: Int = P_chars(s)
    m: Int = P_length(P_need_text(part))
    if start != NONE and P_num(start) > n:
        return P_int(0)
    i: Int = P_bound_of(start, n, 1, 0)
    j: Int = P_bound_of(stop, n, 1, n)
    if m == 0:
        if j < i:
            return P_int(0)
        return P_int(j - i + 1)
    held: Int = 0
    i = P_offset(s, i)
    j = P_offset(s, j)
    i = P_search(s, P_text(part), i, j, False)
    while i >= 0:
        held = held + 1
        i = P_search(s, P_text(part), i + m, j, False)
    return P_int(held)

def P_affixed(w: Int, part: Int, start: Int, stop: Int, end: Bool) -> Int:
    i: Int = 0
    if P_kind(part) == 6:
        while i < P_get(part, 1):
            if P_affixed(w, P_item(part, i), start, stop, end) == TRUE:
                return TRUE
            i = i + 1
        return FALSE
    s: Int = P_text(w)
    n: Int = P_chars(s)
    m: Int = P_length(P_need_text(part))
    if start != NONE and P_num(start) > n:
        return FALSE
    i = P_offset(s, P_bound_of(start, n, 1, 0))
    j: Int = P_offset(s, P_bound_of(stop, n, 1, n))
    if j - i < m:
        return FALSE
    if end:
        i = j - m
    return P_bool(P_matches(s, i, P_text(part), m))

def P_str_startswith(w: Int, part: Int, start: Int, stop: Int) -> Int:
    return P_affixed(w, part, start, stop, False)

def P_str_endswith(w: Int, part: Int, start: Int, stop: Int) -> Int:
    return P_affixed(w, part, start, stop, True)

def P_str_replace(w: Int, old: Int, new: Int, count: Int) -> Int:
    s: Int = P_text(w)
    n: Int = P_length(s)
    m: Int = P_length(P_need_text(old))
    P_need_text(new)
    left: Int = P_index_of(count)
    b: Int = P_builder()
    i: Int = 0
    while i <= n:
        if left != 0 and i + m <= n and P_matches(s, i, P_text(old), m):
            P_puts(b, P_text(new))
            left = left - 1
            if m > 0:
                i = i + m
                continue
        if i < n:
            P_put_code(b, P_code(s, i))
        i = P_after(s, i)
    return P_lit(P_built(b))

def P_push_part(out: Int, s: Int, i: Int, j: Int) -> Int:
    return P_push(out, P_lit(P_part(s, i, j)))

def P_str_split(w: Int, sep: Int, most: Int) -> Int:
    s: Int = P_text(w)
    n: Int = P_length(s)
    left: Int = P_index_of(most)
    out: Int = P_seq(5, 8)
    i: Int = 0
    j: Int = 0
    if sep == NONE:
        while True:
            while i < n and P_is_space(P_code(s, i)):
                i = P_after(s, i)
            if i >= n:
                return out
            j = i
            if left == 0:
                return P_push_part(out, s, i, n)
            while j < n and not P_is_space(P_code(s, j)):
                j = P_after(s, j)
            P_push_part(out, s, i, j)
            left = left - 1
            i = j
    m: Int = P_length(P_need_text(sep))
    if m == 0:
        P_error("ValueError", "empty separator")
    j = P_search(s, P_text(sep), 0, n, False)
    while j >= 0 and left != 0:
        P_push_part(out, s, i, j)
        left = left - 1
        i = j + m
        j = P_search(s, P_text(sep), i, n, False)
    return P_push_part(out, s, i, n)

def P_str_rsplit(w: Int, sep: Int, most: Int) -> Int:
    s: Int = P_text(w)
    j: Int = P_length(s)
    left: Int = P_index_of(most)
    out: Int = P_seq(5, 8)
    i: Int = 0
    if sep == NONE:
        while True:
            while j > 0 and P_is_space(P_code(s, P_before(s, j))):
                j = P_before(s, j)
            if j <= 0:
                P_list_reverse(out)
                return out
            i = j
            if left == 0:
                P_push_part(out, s, 0, j)
                P_list_reverse(out)
                return out
            while i > 0 and not P_is_space(P_code(s, P_before(s, i))):
                i = P_before(s, i)
            P_push_part(out, s, i, j)
            left = left - 1
            j = i
    m: Int = P_length(P_need_text(sep))
    if m == 0:
        P_error("ValueError", "empty separator")
    i = P_search(s, P_text(sep), 0, j, True)
    while i >= 0 and left != 0:
        P_push_part(out, s, i + m, j)
        left = left - 1
        j = i
        i = P_search(s, P_text(sep), 0, j, True)
    P_push_part(out, s, 0, j)
    P_list_reverse(out)
    return out

def P_str_splitlines(w: Int, keep: Int) -> Int:
    s: Int = P_text(w)
    out: Int = P_seq(5, 8)
    i: Int = 0
    j: Int = 0
    while P_byte(s, j) != 0:
        c: Int = P_code(s, j)
        if c >= 10 and c <= 13 or c >= 28 and c <= 30 or c == 133 or c == 8232 or c == 8233:
            end: Int = P_after(s, j)
            if c == 13 and P_byte(s, end) == 10:
                end = end + 1
            if P_truth(keep):
                P_push_part(out, s, i, end)
            else:
                P_push_part(out, s, i, j)
            i = end
            j = end
        else:
            j = P_after(s, j)
    if j > i:
        P_push_part(out, s, i, j)
    return out

def P_parted(w: Int, sep: Int, back: Bool) -> Int:
    s: Int = P_text(w)
    n: Int = P_length(s)
    m: Int = P_length(P_need_text(sep))
    if m == 0:
        P_error("ValueError", "empty separator")
    i: Int = P_search(s, P_text(sep), 0, n, back)
    out: Int = P_seq(6, 3)
    if i < 0:
        if back:
            P_push(P_push(out, P_lit(_fire_num_word(""))), P_lit(_fire_num_word("")))
            return P_push(out, w)
        P_push(out, w)
        return P_push(P_push(out, P_lit(_fire_num_word(""))), P_lit(_fire_num_word("")))
    P_push_part(out, s, 0, i)
    P_push(out, sep)
    return P_push_part(out, s, i + m, n)

def P_str_partition(w: Int, sep: Int) -> Int:
    return P_parted(w, sep, False)

def P_str_rpartition(w: Int, sep: Int) -> Int:
    return P_parted(w, sep, True)

def P_str_join(w: Int, v: Int) -> Int:
    if P_kind(v) < 4 or P_kind(v) > 7 and P_kind(v) < 13:
        P_error("TypeError", "can only join an iterable")
    b: Int = P_builder()
    vs: Int = P_as_seq(v)
    i: Int = 0
    while i < P_get(vs, 1):
        if P_kind(P_item(vs, i)) != 4:
            P_wrong(P_cat(P_cat(_fire_num_word("sequence item "), P_int_text(i)), _fire_num_word(": expected str instance, ")), P_item(vs, i), _fire_num_word(" found"), UNBOUND, _fire_num_word(""))
        if i > 0:
            P_puts(b, P_text(w))
        P_puts(b, P_text(P_item(vs, i)))
        i = i + 1
    return P_lit(P_built(b))

def P_fill_of(w: Int) -> Int:
    if P_chars(P_need_text(w)) != 1:
        P_error("TypeError", "The fill character must be exactly one character long")
    return P_code(P_text(w), 0)

def P_str_ljust(w: Int, width: Int, fill: Int) -> Int:
    return P_lit(P_padded(_fire_num_word(""), P_text(w), P_index_of(width), 60, P_fill_of(fill)))

def P_str_rjust(w: Int, width: Int, fill: Int) -> Int:
    return P_lit(P_padded(_fire_num_word(""), P_text(w), P_index_of(width), 62, P_fill_of(fill)))

def P_str_center(w: Int, width: Int, fill: Int) -> Int:
    n: Int = P_chars(P_text(w))
    to: Int = P_index_of(width)
    pad: Int = to - n
    if pad <= 0:
        return w
    left: Int = pad // 2 + (pad & to & 1)
    t: Int = P_padded(_fire_num_word(""), P_text(w), n + left, 62, P_fill_of(fill))
    return P_lit(P_padded(_fire_num_word(""), t, to, 60, P_fill_of(fill)))

def P_str_zfill(w: Int, width: Int) -> Int:
    s: Int = P_text(w)
    if P_byte(s, 0) == 45 or P_byte(s, 0) == 43:
        return P_lit(P_padded(P_part(s, 0, 1), s + 1, P_index_of(width), 61, 48))
    return P_lit(P_padded(_fire_num_word(""), s, P_index_of(width), 62, 48))

def P_char_is(c: Int, how: Int, first: Bool) -> Bool:
    letter: Bool = P_is_lower(c) or P_is_upper(c)
    digit: Bool = c >= 48 and c <= 57
    if how == 0 or how >= 7:
        return digit
    if how == 1:
        return letter
    if how == 2:
        return letter or digit
    if how == 3:
        return P_is_space(c)
    if how == 4:
        return letter or c == 95 or digit and not first
    if how == 5:
        return c >= 32 and c < 127
    return c < 128

def P_all_chars(w: Int, how: Int) -> Int:
    s: Int = P_text(w)
    i: Int = 0
    if P_byte(s, 0) == 0:
        return P_bool(how == 5 or how == 6)
    while P_byte(s, i) != 0:
        if not P_char_is(P_code(s, i), how, i == 0):
            return FALSE
        i = P_after(s, i)
    return TRUE

def P_str_isdigit(w: Int) -> Int:
    return P_all_chars(w, 0)

def P_str_isalpha(w: Int) -> Int:
    return P_all_chars(w, 1)

def P_str_isalnum(w: Int) -> Int:
    return P_all_chars(w, 2)

def P_str_isspace(w: Int) -> Int:
    return P_all_chars(w, 3)

def P_str_isidentifier(w: Int) -> Int:
    return P_all_chars(w, 4)

def P_str_isprintable(w: Int) -> Int:
    return P_all_chars(w, 5)

def P_str_isascii(w: Int) -> Int:
    return P_all_chars(w, 6)

def P_str_isdecimal(w: Int) -> Int:
    return P_all_chars(w, 7)

def P_str_isnumeric(w: Int) -> Int:
    return P_all_chars(w, 8)

def P_one_case(w: Int, upper: Bool) -> Int:
    s: Int = P_text(w)
    i: Int = 0
    seen: Int = FALSE
    while P_byte(s, i) != 0:
        c: Int = P_code(s, i)
        if P_is_lower(c) and upper or P_is_upper(c) and not upper or P_is_title(c):
            return FALSE
        if P_is_lower(c) or P_is_upper(c):
            seen = TRUE
        i = P_after(s, i)
    return seen

def P_str_istitle(w: Int) -> Int:
    s: Int = P_text(w)
    i: Int = 0
    seen: Int = FALSE
    inside: Bool = False
    while P_byte(s, i) != 0:
        c: Int = P_code(s, i)
        big: Bool = P_is_upper(c) or P_is_title(c)
        if big and inside or P_is_lower(c) and not inside:
            return FALSE
        inside = big or P_is_lower(c)
        if inside:
            seen = TRUE
        i = P_after(s, i)
    return seen

def P_str_expandtabs(w: Int, size: Int) -> Int:
    s: Int = P_text(w)
    n: Int = P_index_of(size)
    b: Int = P_builder()
    i: Int = 0
    at: Int = 0
    while P_byte(s, i) != 0:
        c: Int = P_code(s, i)
        i = P_after(s, i)
        if c != 9:
            P_put_code(b, c)
            at = at + 1
            if c == 10 or c == 13:
                at = 0
        elif n > 0:
            P_put(b, 32)
            at = at + 1
            while at % n != 0:
                P_put(b, 32)
                at = at + 1
    return P_lit(P_built(b))

def P_str_isupper(w: Int) -> Int:
    return P_one_case(w, True)

def P_str_islower(w: Int) -> Int:
    return P_one_case(w, False)

def P_str_removeprefix(w: Int, part: Int) -> Int:
    if P_affixed(w, part, NONE, NONE, False) == TRUE:
        return P_lit(P_text(w) + P_length(P_text(part)))
    return w

def P_str_removesuffix(w: Int, part: Int) -> Int:
    if P_affixed(w, part, NONE, NONE, True) == TRUE:
        return P_lit(P_part(P_text(w), 0, P_length(P_text(w)) - P_length(P_text(part))))
    return w
'''

_LIST = r'''
def P_list_append(v: Int, e: Int) -> Int:
    P_push(v, e)
    return NONE

def P_list_extend(v: Int, more: Int) -> Int:
    return P_extend_list(v, more)

def P_list_insert(v: Int, at: Int, e: Int) -> Int:
    n: Int = P_get(v, 1)
    i: Int = P_index_of(at)
    if i < 0:
        i = i + n
        if i < 0:
            i = 0
    if i > n:
        i = n
    P_push(v, e)
    p: Int = P_get(v, 3)
    external_call["memmove", Int](p + 8 * i + 8, p + 8 * i, (n - i) * 8)
    P_store(p, i, e)
    return NONE

def P_list_pop(v: Int, at: Int) -> Int:
    n: Int = P_get(v, 1)
    if n == 0:
        P_error("IndexError", "pop from empty list")
    i: Int = P_index_of(at)
    if i < 0:
        i = i + n
    if i < 0 or i >= n:
        P_error("IndexError", "pop index out of range")
    return P_take(v, i)

def P_position(v: Int, e: Int, i: Int, n: Int) -> Int:
    while i < n and i < P_get(v, 1):
        if P_holds(P_item(v, i), e):
            return i
        i = i + 1
    return -1

def P_list_remove(v: Int, e: Int) -> Int:
    i: Int = P_position(v, e, 0, P_get(v, 1))
    if i < 0:
        P_error("ValueError", "list.remove(x): x not in list")
    P_take(v, i)
    return NONE

def P_list_index(v: Int, e: Int, start: Int, stop: Int) -> Int:
    n: Int = P_get(v, 1)
    i: Int = P_position(v, e, P_bound_of(start, n, 1, 0), P_bound_of(stop, n, 1, n))
    if i < 0:
        if P_kind(v) == 6:
            P_error("ValueError", "tuple.index(x): x not in tuple")
        P_error("ValueError", "list.index(x): x not in list")
    return P_int(i)

def P_range_index(v: Int, e: Int) -> Int:
    if not P_in(e, v):
        P_error("ValueError", "range.index(x): x not in range")
    return P_to_int(P_floordiv(P_sub(e, P_range_word(v, 0)), P_range_word(v, 2)))

def P_range_count(v: Int, e: Int) -> Int:
    if P_in(e, v):
        return ZERO + 1
    return ZERO

def P_list_count(v: Int, e: Int) -> Int:
    n: Int = 0
    i: Int = P_position(v, e, 0, P_get(v, 1))
    while i >= 0:
        n = n + 1
        i = P_position(v, e, i + 1, P_get(v, 1))
    return P_int(n)

def P_list_reverse(v: Int) -> Int:
    i: Int = 0
    j: Int = P_get(v, 1) - 1
    p: Int = P_get(v, 3)
    while i < j:
        e: Int = P_load(p, i)
        P_store(p, i, P_load(p, j))
        P_store(p, j, e)
        i = i + 1
        j = j - 1
    return NONE

def P_list_copy(v: Int) -> Int:
    return P_seq_of(5, v)

def P_list_clear(v: Int) -> Int:
    P_set(v, 1, 0)
    return NONE
'''


_HASHED = r'''
def P_unhashable(w: Int) -> Int:
    k: Int = P_kind(w)
    i: Int = 0
    if k == 5 or k == 30 or k == 31 or k == 36 or k == 38 or k == 7 and P_find_special(w, 67) == NONE:
        return w
    while k == 6 and i < P_get(w, 1):
        e: Int = P_unhashable(P_item(w, i))
        if e != UNBOUND:
            return e
        i = i + 1
    return UNBOUND

def P_hash_key(w: Int) -> Int:
    if P_kind(w) > 4:
        P_need_hash(w, "' as a dict key (unhashable type: '")
    return P_hash(w)

def P_hash_element(w: Int) -> Int:
    if P_kind(w) > 4:
        P_need_hash(w, "' as a set element (unhashable type: '")
    return P_hash(w)

def P_need_hash(w: Int, what: String) -> Int:
    e: Int = P_unhashable(w)
    if e != UNBOUND:
        P_wrong(_fire_num_word("cannot use '"), w, _fire_num_word(what), e, _fire_num_word("')"))
    return w

def P_hash(w: Int) -> Int:
    k: Int = P_kind(w)
    if k == 0:
        return 4238894112
    if k <= 2:
        if P_is_big(w):
            return P_big_hash(w)
        return P_hash_int(P_num(w))
    if k == 3:
        return P_hash_float(_fire_float_word(w))
    if k == 4:
        return P_hash_text(P_text(w))
    if k == 23:
        return P_hash_text(P_text(P_bytes_latin(w)))
    if k == 6:
        return P_hash_tuple(w)
    if k == 34:
        return P_hash_frozen(w)
    if k == 13:
        if P_get(w, 4) != 0:
            P_die("the hash of a range past 64 bits is not lowered on this path")
        n: Int = P_range_len(w)
        if n == 0:
            return 0
        if n == 1:
            return P_hash_int(P_get(w, 1))
        return P_hash_int((P_get(w, 1) ^ P_get(w, 3)) + (n & 1048575))
    if k == 11 or k == 12:
        return k * 100 + P_get(w, 1)
    if k == 10:
        return P_get(w, 2) & 1152921504606846975
    if k == 7 and P_find_special(w, 67) != UNBOUND:
        if P_find_special(w, 67) == NONE:
            return P_wrong(_fire_num_word("unhashable type: '"), w, _fire_num_word("'"), UNBOUND, _fire_num_word(""))
        n = P_by(w, 67, 0, 0, 0)
        if not P_is_whole(P_kind(n)):
            P_inexact("TypeError", _fire_num_word("__hash__ method should return an integer"))
        if P_is_big(n):
            return P_big_hash(n)
        n = P_num(n)
        if n == -1:
            return -2
        return n
    if k == 5 or k == 30 or k == 31 or k == 36 or k == 38:
        return P_wrong(_fire_num_word("unhashable type: '"), w, _fire_num_word("'"), UNBOUND, _fire_num_word(""))
    return w - OBJECT

def P_hash_int(n: Int) -> Int:
    if n >= 0:
        return n % 2305843009213693951
    if n == -9223372036854775807 - 1:
        return -4
    n = 0 - ((0 - n) % 2305843009213693951)
    if n == -1:
        return -2
    return n

def P_hash_float(x: Float64) -> Int:
    if x != x:
        return 0
    if x - x != 0.0:
        if x > 0.0:
            return 314159
        return -314159
    bits: Int = P_float(x)
    e: Int = (bits >> 52) & 2047
    m: Int = bits & 4503599627370495
    if e == 0:
        e = 1
    else:
        m = m | 4503599627370496
    e = (e - 1075) % 61
    m = (P_wrap_shift(m, e) & 2305843009213693951) | (m >> (61 - e))
    if x < 0.0:
        m = 0 - m
        if m == -1:
            return -2
    return m

def P_hash_text(s: Int) -> Int:
    h: Int = 0
    c: Int = P_byte(s, 0)
    while c != 0:
        h = (h * 31 + c) & 281474976710655
        s = s + 1
        c = P_byte(s, 0)
    return h

def P_wrap_shift(a: Int, n: Int) -> Int:
    if n == 0:
        return a
    r: Int = (a & ((1 << (63 - n)) - 1)) << n
    if (a >> (63 - n)) & 1 == 1:
        return r | (-9223372036854775807 - 1)
    return r

def P_wrap_add(a: Int, b: Int) -> Int:
    low: Int = (a & 4294967295) + (b & 4294967295)
    return P_wrap_shift((a >> 32) + (b >> 32) + (low >> 32), 32) | (low & 4294967295)

def P_wrap_mul(a: Int, b: Int) -> Int:
    r: Int = 0
    i: Int = 0
    while i < 4:
        digit: Int = (b >> (16 * i)) & 65535
        r = P_wrap_add(r, P_wrap_shift((a & 4294967295) * digit, 16 * i))
        if i < 2:
            r = P_wrap_add(r, P_wrap_shift(((a >> 32) & 4294967295) * digit, 16 * i + 32))
        i = i + 1
    return r

def P_hash_tuple(w: Int) -> Int:
    acc: Int = 2870177450012600261
    n: Int = P_get(w, 1)
    i: Int = 0
    while i < n:
        acc = P_wrap_add(acc, P_wrap_mul(P_hash(P_item(w, i)), -4417276706812531889))
        acc = P_wrap_shift(acc, 31) | ((acc >> 33) & 2147483647)
        acc = P_wrap_mul(acc, -7046029288634856825)
        i = i + 1
    acc = P_wrap_add(acc, n ^ 2870177450013471926)
    if acc == -1:
        return 1546275796
    return acc

def P_shuffled(h: Int) -> Int:
    return P_wrap_mul((h ^ 89869747) ^ P_wrap_shift(h, 16), 3644798167)

def P_hash_frozen(s: Int) -> Int:
    h: Int = 0
    i: Int = 0
    t: Int = P_get(s, 3)
    while i <= P_get(s, 2):
        if P_is_key(P_load(t, 2 * i + 1)):
            h = h ^ P_shuffled(P_load(t, 2 * i))
        i = i + 1
    h = h ^ P_wrap_mul(P_get(s, 1) + 1, 1927868237)
    h = h ^ (((h >> 11) & 9007199254740991) ^ ((h >> 25) & 549755813887))
    h = P_wrap_add(P_wrap_mul(h, 69069), 907133923)
    if h == -1:
        return 590923713
    return h

def P_is_key(e: Int) -> Bool:
    return e != UNBOUND and e != SKIP

def P_set_table(n: Int) -> Int:
    t: Int = P_block(2 * n)
    i: Int = 0
    while i < n:
        P_store(t, 2 * i, 0)
        P_store(t, 2 * i + 1, UNBOUND)
        i = i + 1
    return t

def P_set_empty(s: Int) -> Int:
    P_set(s, 1, 0)
    P_set(s, 2, 7)
    P_set(s, 3, P_set_table(8))
    P_set(s, 4, 0)
    P_set(s, 5, 0)
    return s

def P_set_new(kind: Int) -> Int:
    return P_set_empty(P_new(kind, 5))

def P_set_next_probe(i: Int, perturb: Int, mask: Int) -> Int:
    return (i * 5 + 1 + perturb) & mask

def P_set_slot(s: Int, key: Int, h: Int) -> Int:
    mask: Int = P_get(s, 2)
    t: Int = P_get(s, 3)
    perturb: Int = h
    i: Int = h & mask
    left: Int = -1
    while True:
        j: Int = i
        last: Int = i
        if i + 9 <= mask:
            last = i + 9
        while j <= last:
            e: Int = P_load(t, 2 * j + 1)
            if e == UNBOUND:
                if left >= 0:
                    return -1 - left
                return -1 - j
            if e == SKIP:
                left = j
            elif P_load(t, 2 * j) == h and P_holds(e, key):
                return j
            j = j + 1
        perturb = (perturb >> 5) & 576460752303423487
        i = P_set_next_probe(i, perturb, mask)
    return 0

def P_set_clean(t: Int, mask: Int, key: Int, h: Int) -> Int:
    perturb: Int = h
    i: Int = h & mask
    while True:
        j: Int = i
        last: Int = i
        if i + 9 <= mask:
            last = i + 9
        while j <= last:
            if P_load(t, 2 * j + 1) == UNBOUND:
                P_store(t, 2 * j, h)
                P_store(t, 2 * j + 1, key)
                return NONE
            j = j + 1
        perturb = (perturb >> 5) & 576460752303423487
        i = P_set_next_probe(i, perturb, mask)
    return NONE

def P_set_refill(to: Int, mask: Int, t: Int, size: Int) -> Int:
    i: Int = 0
    while i < size:
        e: Int = P_load(t, 2 * i + 1)
        if P_is_key(e):
            P_set_clean(to, mask, e, P_load(t, 2 * i))
        i = i + 1
    return NONE

def P_set_resize(s: Int, least: Int) -> Int:
    size: Int = 8
    while size <= least:
        size = size * 2
    if size == 8 and P_get(s, 2) == 7 and P_get(s, 4) == P_get(s, 1):
        return NONE
    t: Int = P_set_table(size)
    P_set_refill(t, size - 1, P_get(s, 3), P_get(s, 2) + 1)
    P_set(s, 2, size - 1)
    P_set(s, 3, t)
    P_set(s, 4, P_get(s, 1))
    return NONE

def P_set_roomier(s: Int) -> Int:
    used: Int = P_get(s, 1)
    if used > 50000:
        return P_set_resize(s, used * 2)
    return P_set_resize(s, used * 4)

def P_set_put(s: Int, key: Int, h: Int) -> Int:
    j: Int = P_set_slot(s, key, h)
    if j >= 0:
        return NONE
    j = -1 - j
    t: Int = P_get(s, 3)
    left: Bool = P_load(t, 2 * j + 1) == SKIP
    P_store(t, 2 * j, h)
    P_store(t, 2 * j + 1, key)
    P_set(s, 1, P_get(s, 1) + 1)
    if left:
        return NONE
    P_set(s, 4, P_get(s, 4) + 1)
    if P_get(s, 4) * 5 >= P_get(s, 2) * 3:
        P_set_roomier(s)
    return NONE

def P_set_with(s: Int, key: Int) -> Int:
    P_set_put(s, key, P_hash_element(key))
    return s

def P_set_drop(s: Int, key: Int, h: Int) -> Bool:
    j: Int = P_set_slot(s, key, h)
    if j < 0:
        return False
    P_store(P_get(s, 3), 2 * j, -1)
    P_store(P_get(s, 3), 2 * j + 1, SKIP)
    P_set(s, 1, P_get(s, 1) - 1)
    return True

def P_set_merge(s: Int, o: Int) -> Int:
    more: Int = P_get(o, 1)
    if s == o or more == 0:
        return NONE
    if (P_get(s, 4) + more) * 5 >= P_get(s, 2) * 3:
        P_set_resize(s, (P_get(s, 1) + more) * 2)
    size: Int = P_get(o, 2) + 1
    t: Int = P_get(o, 3)
    if P_get(s, 4) == 0:
        if P_get(s, 2) == P_get(o, 2) and P_get(o, 4) == more:
            external_call["memcpy", Int](P_get(s, 3), t, size * 16)
        else:
            P_set_refill(P_get(s, 3), P_get(s, 2), t, size)
        P_set(s, 1, more)
        P_set(s, 4, more)
        return NONE
    i: Int = 0
    while i < size:
        e: Int = P_load(t, 2 * i + 1)
        if P_is_key(e):
            P_set_put(s, e, P_load(t, 2 * i))
        i = i + 1
    return NONE

def P_is_set(v: Int) -> Bool:
    k: Int = P_kind(v)
    return k == 31 or k == 34

def P_set_take_in(s: Int, v: Int) -> Int:
    if P_is_set(v):
        return P_set_merge(s, v)
    if P_kind(v) == 30:
        n: Int = P_get(v, 1)
        if (P_get(s, 4) + n) * 5 >= P_get(s, 2) * 3:
            P_set_resize(s, (P_get(s, 1) + n) * 2)
    it: Int = P_iter(v)
    e: Int = P_next(it)
    while e != STOP:
        P_set_with(s, e)
        e = P_next(it)
    return NONE

def P_set_from(kind: Int, v: Int) -> Int:
    if kind == 34 and P_kind(v) == 34:
        return v
    s: Int = P_set_new(kind)
    P_set_take_in(s, v)
    return s

def P_set_become(s: Int, o: Int) -> Int:
    i: Int = 1
    while i < 6:
        P_set(s, i, P_get(o, i))
        i = i + 1
    return NONE

def P_set_and(kind: Int, s: Int, v: Int) -> Int:
    if s == v:
        return P_set_from_copy(kind, s)
    out: Int = P_set_new(kind)
    if P_is_set(v) and P_get(v, 1) > P_get(s, 1):
        held: Int = s
        s = v
        v = held
    it: Int = P_iter(v)
    e: Int = P_next(it)
    while e != STOP:
        h: Int = P_hash_element(e)
        if P_set_slot(s, e, h) >= 0:
            P_set_put(out, e, h)
        e = P_next(it)
    return out

def P_set_from_copy(kind: Int, s: Int) -> Int:
    out: Int = P_set_new(kind)
    P_set_merge(out, s)
    return out

def P_set_remove_all(s: Int, v: Int) -> Int:
    if s == v:
        P_set_empty(s)
        return NONE
    if P_is_set(v) and P_get(v, 1) >> 3 > P_get(s, 1):
        v = P_set_and(31, s, v)
    it: Int = P_iter(v)
    e: Int = P_next(it)
    while e != STOP:
        P_set_drop(s, e, P_hash_element(e))
        e = P_next(it)
    if P_get(s, 4) - P_get(s, 1) > P_get(s, 2) // 4:
        P_set_roomier(s)
    return NONE

def P_set_minus(kind: Int, s: Int, v: Int) -> Int:
    k: Int = P_kind(v)
    out: Int = 0
    if k != 30 and not P_is_set(v) or (P_get(s, 1) >> 2) > P_get(v, 1):
        out = P_set_from_copy(kind, s)
        P_set_remove_all(out, v)
        return out
    out = P_set_new(kind)
    it: Int = P_iter(s)
    e: Int = P_next(it)
    while e != STOP:
        if not P_hashed_in(e, v):
            P_set_with(out, e)
        e = P_next(it)
    return out

def P_set_toggle(s: Int, v: Int) -> Int:
    if s == v:
        P_set_empty(s)
        return NONE
    if not P_is_set(v) and P_kind(v) != 30:
        v = P_set_from(31, v)
    it: Int = P_iter(v)
    e: Int = P_next(it)
    while e != STOP:
        h: Int = P_hash_element(e)
        if not P_set_drop(s, e, h):
            P_set_put(s, e, h)
        e = P_next(it)
    return NONE

def P_set_xor(kind: Int, s: Int, v: Int) -> Int:
    out: Int = P_set_new(kind)
    P_set_take_in(out, v)
    P_set_toggle(out, s)
    return out

def P_set_within(s: Int, v: Int) -> Bool:
    if P_hashed_len(s) > P_hashed_len(v):
        return False
    it: Int = P_iter(s)
    e: Int = P_next(it)
    while e != STOP:
        if not P_hashed_in(e, v):
            return False
        e = P_next(it)
    return True

def P_set_add(s: Int, e: Int) -> Int:
    P_set_with(s, e)
    return NONE

def P_set_discard(s: Int, e: Int) -> Int:
    P_set_drop(s, e, P_hash_sought(e))
    return NONE

def P_hash_sought(e: Int) -> Int:
    if P_kind(e) == 31:
        return P_hash_frozen(e)
    return P_hash_element(e)

def P_set_remove(s: Int, e: Int) -> Int:
    if not P_set_drop(s, e, P_hash_sought(e)):
        P_no_key(e)
    return NONE

def P_set_pop(s: Int) -> Int:
    if P_get(s, 1) == 0:
        P_no_key(P_say("pop from an empty set"))
    t: Int = P_get(s, 3)
    mask: Int = P_get(s, 2)
    i: Int = P_get(s, 5) & mask
    while not P_is_key(P_load(t, 2 * i + 1)):
        i = i + 1
        if i > mask:
            i = 0
    e: Int = P_load(t, 2 * i + 1)
    P_store(t, 2 * i, -1)
    P_store(t, 2 * i + 1, SKIP)
    P_set(s, 1, P_get(s, 1) - 1)
    P_set(s, 5, i + 1)
    return e

def P_set_clear(s: Int) -> Int:
    P_set_empty(s)
    return NONE

def P_set_copy(s: Int) -> Int:
    if P_kind(s) == 34:
        return s
    return P_set_from_copy(31, s)

def P_no_keywords(name: String, names: Int) -> Int:
    if names != 0 and P_load(names, 0) != 0:
        P_call_error(_fire_num_word(name), "() takes no keyword arguments", _fire_num_word(""))
    return NONE

def P_set_update(s: Int, n: Int, args: Int, names: Int) -> Int:
    P_no_keywords("update", names)
    i: Int = 0
    while i < n:
        P_set_take_in(s, P_load(args, i))
        i = i + 1
    return NONE

def P_set_union(s: Int, n: Int, args: Int, names: Int) -> Int:
    out: Int = P_set_from_copy(P_kind(s), s)
    i: Int = 0
    while i < n:
        if P_load(args, i) != s:
            P_set_take_in(out, P_load(args, i))
        i = i + 1
    P_no_keywords("union", names)
    return out

def P_set_intersection(s: Int, n: Int, args: Int, names: Int) -> Int:
    P_no_keywords("intersection", names)
    if n == 0:
        return P_set_copy(s)
    out: Int = s
    i: Int = 0
    while i < n:
        out = P_set_and(P_kind(s), out, P_load(args, i))
        i = i + 1
    return out

def P_set_intersection_update(s: Int, n: Int, args: Int, names: Int) -> Int:
    return P_set_become(s, P_set_from_copy_if(s, P_set_intersection(s, n, args, names)))

def P_set_from_copy_if(s: Int, o: Int) -> Int:
    if s == o:
        return P_set_from_copy(31, s)
    return o

def P_set_difference(s: Int, n: Int, args: Int, names: Int) -> Int:
    P_no_keywords("difference", names)
    if n == 0:
        return P_set_copy(s)
    out: Int = P_set_minus(P_kind(s), s, P_load(args, 0))
    i: Int = 1
    while i < n:
        P_set_remove_all(out, P_load(args, i))
        i = i + 1
    return out

def P_set_difference_update(s: Int, n: Int, args: Int, names: Int) -> Int:
    P_no_keywords("difference_update", names)
    i: Int = 0
    while i < n:
        P_set_remove_all(s, P_load(args, i))
        i = i + 1
    return NONE

def P_set_symmetric_difference(s: Int, v: Int) -> Int:
    return P_set_xor(P_kind(s), s, v)

def P_set_symmetric_difference_update(s: Int, v: Int) -> Int:
    return P_set_toggle(s, v)

def P_as_set(v: Int) -> Int:
    if P_is_set(v):
        return v
    return P_set_from(31, v)

def P_set_issubset(s: Int, v: Int) -> Int:
    return P_bool(P_set_within(s, P_as_set(v)))

def P_set_issuperset(s: Int, v: Int) -> Int:
    return P_bool(P_set_within(P_as_set(v), s))

def P_set_isdisjoint(s: Int, v: Int) -> Int:
    it: Int = P_iter(v)
    e: Int = P_next(it)
    while e != STOP:
        if P_hashed_in(e, s):
            return FALSE
        e = P_next(it)
    return TRUE

def P_dict() -> Int:
    return P_dict_sized(P_new(30, 6), 8)

def P_dict_sized(d: Int, cap: Int) -> Int:
    t: Int = P_block(2 * cap)
    i: Int = 0
    while i < 2 * cap:
        P_store(t, i, 0)
        i = i + 1
    P_set(d, 1, 0)
    P_set(d, 2, 0)
    P_set(d, 3, cap)
    P_set(d, 4, P_block(3 * cap))
    P_set(d, 5, t)
    P_set(d, 6, 0)
    return d

def P_dict_find(d: Int, key: Int, h: Int) -> Int:
    mask: Int = 2 * P_get(d, 3) - 1
    t: Int = P_get(d, 5)
    held: Int = P_get(d, 4)
    i: Int = h & mask
    e: Int = P_load(t, i)
    while e != 0:
        if e > 0 and P_load(held, 3 * e - 3) == h and P_holds(P_load(held, 3 * e - 2), key):
            return e - 1
        i = (i + 1) & mask
        e = P_load(t, i)
    return -1

def P_dict_insert(d: Int, key: Int, h: Int, v: Int) -> Int:
    mask: Int = 2 * P_get(d, 3) - 1
    t: Int = P_get(d, 5)
    i: Int = h & mask
    while P_load(t, i) != 0:
        i = (i + 1) & mask
    n: Int = P_get(d, 2)
    P_store(t, i, n + 1)
    p: Int = P_get(d, 4) + 24 * n
    P_store(p, 0, h)
    P_store(p, 1, key)
    P_store(p, 2, v)
    P_set(d, 2, n + 1)
    P_set(d, 1, P_get(d, 1) + 1)
    P_set(d, 6, P_get(d, 6) + 1)
    return d

def P_dict_make_room(d: Int) -> Int:
    n: Int = P_get(d, 2)
    old: Int = P_get(d, 4)
    cap: Int = 8
    while cap < P_get(d, 1) * 2:
        cap = cap * 2
    P_dict_sized(d, cap)
    i: Int = 0
    while i < n:
        if P_load(old, 3 * i + 1) != UNBOUND:
            P_dict_insert(d, P_load(old, 3 * i + 1), P_load(old, 3 * i), P_load(old, 3 * i + 2))
        i = i + 1
    return d

def P_dict_put(d: Int, key: Int, v: Int) -> Int:
    h: Int = P_hash_key(key)
    i: Int = P_dict_find(d, key, h)
    if i >= 0:
        P_store(P_get(d, 4), 3 * i + 2, v)
        return d
    if P_get(d, 6) >= P_get(d, 3):
        P_dict_make_room(d)
    return P_dict_insert(d, key, h, v)

def P_dict_seek(d: Int, key: Int, missing: Int) -> Int:
    i: Int = P_dict_find(d, key, P_hash_key(key))
    if i < 0:
        return missing
    return P_load(P_get(d, 4), 3 * i + 2)

def P_dict_drop(d: Int, i: Int) -> Int:
    p: Int = P_get(d, 4) + 24 * i
    v: Int = P_load(p, 2)
    mask: Int = 2 * P_get(d, 3) - 1
    j: Int = P_load(p, 0) & mask
    while P_load(P_get(d, 5), j) != i + 1:
        j = (j + 1) & mask
    P_store(P_get(d, 5), j, -1)
    P_store(p, 1, UNBOUND)
    P_set(d, 1, P_get(d, 1) - 1)
    n: Int = P_get(d, 2)
    while n > 0 and P_load(P_get(d, 4), 3 * n - 2) == UNBOUND:
        n = n - 1
    P_set(d, 2, n)
    return v

def P_no_key(key: Int) -> Int:
    return P_throw_with(_fire_num_word("KeyError"), key, P_show(key, 0))

def P_dict_get(d: Int, key: Int, missing: Int) -> Int:
    return P_dict_seek(d, key, missing)

def P_dict_pop(d: Int, key: Int, missing: Int) -> Int:
    i: Int = P_dict_find(d, key, P_hash_key(key))
    if i >= 0:
        return P_dict_drop(d, i)
    if missing == UNBOUND:
        P_no_key(key)
    return missing

def P_dict_popitem(d: Int) -> Int:
    n: Int = P_get(d, 2) - 1
    if n < 0:
        P_no_key(P_say("popitem(): dictionary is empty"))
    pair: Int = P_dict_entry(d, n, 38)
    P_dict_drop(d, n)
    return pair

def P_dict_setdefault(d: Int, key: Int, v: Int) -> Int:
    held: Int = P_dict_seek(d, key, UNBOUND)
    if held != UNBOUND:
        return held
    P_dict_put(d, key, v)
    return v

def P_dict_clear(d: Int) -> Int:
    P_dict_sized(d, 8)
    return NONE

def P_dict_copy(d: Int) -> Int:
    return P_dict_take_in(P_dict(), d)

def P_dict_take_in(d: Int, v: Int) -> Int:
    v = P_mapping(P_held(v))
    i: Int = 0
    if P_kind(v) == 30:
        while i < P_get(v, 2):
            if P_load(P_get(v, 4), 3 * i + 1) != UNBOUND:
                P_dict_put(d, P_load(P_get(v, 4), 3 * i + 1), P_load(P_get(v, 4), 3 * i + 2))
            i = i + 1
        return d
    it: Int = P_iter(v)
    e: Int = P_next(it)
    i = 0
    while e != STOP:
        if P_kind(e) < 4 or P_kind(e) > 7 and P_kind(e) < 13:
            P_error("TypeError", "object is not iterable")
        e = P_as_seq(e)
        if P_get(e, 1) != 2:
            P_wrong_place("ValueError", "dictionary update sequence element #", i, " has length ", P_get(e, 1), "; 2 is required")
        i = i + 1
        pair: Int = P_get(e, 3)
        P_dict_put(d, P_load(pair, 0), P_load(pair, 1))
        e = P_next(it)
    return d

def P_dict_splat(d: Int, v: Int) -> Int:
    v = P_mapping(P_held(v))
    if P_kind(v) != 30:
        P_wrongly(_fire_num_word("'"), v, _fire_num_word("' object is not a mapping"), UNBOUND, _fire_num_word(""))
    return P_dict_take_in(d, v)

def P_dict_update(d: Int, n: Int, args: Int, names: Int) -> Int:
    if n > 1:
        P_count_wrong("update")
    if n == 1:
        P_dict_take_in(d, P_load(args, 0))
    P_dict_take_in(d, P_rest_keywords(n, args, names, ","))
    return NONE

def P_dict_of(args: Int, more: Int) -> Int:
    d: Int = P_dict()
    P_dict_update(d, P_get(args, 1), P_get(args, 3), 0)
    return P_dict_take_in(d, more)

def P_format_key(d: Int, key: Int) -> Int:
    v: Int = P_dict_seek(d, key, UNBOUND)
    if v == UNBOUND:
        return P_no_key(key)
    return v

def P_print_named(vs: Int, d: Int) -> Int:
    sep: Int = P_dict_seek(d, P_say("sep"), UNBOUND)
    end: Int = P_dict_seek(d, P_say("end"), UNBOUND)
    file: Int = P_dict_seek(d, P_say("file"), UNBOUND)
    known: Int = 0
    if sep != UNBOUND:
        known = known + 1
    else:
        sep = NONE
    if end != UNBOUND:
        known = known + 1
    else:
        end = NONE
    if file != UNBOUND:
        known = known + 1
    else:
        file = NONE
    if P_dict_seek(d, P_say("flush"), UNBOUND) != UNBOUND:
        known = known + 1
    if known != P_get(d, 1):
        P_inexact("TypeError", _fire_num_word("print() got an unexpected keyword argument"))
    return P_print_file(vs, sep, end, file, 0)

def P_dict_keys(d: Int) -> Int:
    return P_set(P_new(36, 1), 1, d)

def P_dict_values(d: Int) -> Int:
    return P_set(P_new(37, 1), 1, d)

def P_dict_items(d: Int) -> Int:
    return P_set(P_new(38, 1), 1, d)

def P_dict_fromkeys(o: Int, keys: Int, v: Int) -> Int:
    if P_kind(o) == 12 and P_get(o, 1) != 30:
        P_no_method(o, "fromkeys")
    d: Int = P_dict()
    it: Int = P_iter(keys)
    e: Int = P_next(it)
    while e != STOP:
        P_dict_put(d, e, v)
        e = P_next(it)
    return d

def P_dict_entry(d: Int, i: Int, kind: Int) -> Int:
    p: Int = P_get(d, 4) + 24 * i
    if kind == 37:
        return P_load(p, 2)
    if kind == 38:
        return P_push(P_push(P_seq(6, 2), P_load(p, 1)), P_load(p, 2))
    return P_load(p, 1)

def P_rest_keywords(n: Int, args: Int, names: Int, known: String) -> Int:
    d: Int = P_dict()
    i: Int = 0
    if names != 0:
        while i < P_load(names, 0):
            key: Int = P_load(names, i + 1)
            if external_call["strstr", Int](known, P_cat(P_cat(_fire_num_word(","), key), _fire_num_word(","))) == 0:
                P_dict_put(d, P_lit(key), P_load(args, n + i))
            i = i + 1
    return d

def P_keyword(d: Int, key: Int, v: Int) -> Int:
    if P_kind(key) != 4:
        P_error("TypeError", "keywords must be strings")
    if P_dict_seek(d, key, UNBOUND) != UNBOUND:
        P_inexact("TypeError", _fire_num_word("a keyword argument was given twice"))
    return P_dict_put(d, key, v)

def P_keywords_of(d: Int, v: Int) -> Int:
    v = P_mapping(P_held(v))
    if P_kind(v) != 30:
        P_wrong(_fire_num_word("Value after ** must be a mapping, not "), v, _fire_num_word(""), UNBOUND, _fire_num_word(""))
    it: Int = P_iter(v)
    e: Int = P_next(it)
    while e != STOP:
        P_keyword(d, e, P_dict_seek(v, e, NONE))
        e = P_next(it)
    return d

def P_spread(args: Int, d: Int, hole: Int) -> Int:
    n: Int = P_get(args, 1)
    p: Int = P_block(hole + n + P_get(d, 1))
    external_call["memcpy", Int](p + 8 * hole, P_get(args, 3), n * 8)
    i: Int = hole + n
    it: Int = P_iter(P_dict_values(d))
    e: Int = P_next(it)
    while e != STOP:
        P_store(p, i, e)
        i = i + 1
        e = P_next(it)
    return p

def P_spread_names(d: Int) -> Int:
    n: Int = P_get(d, 1)
    if n == 0:
        return 0
    p: Int = P_block(n + 1)
    P_store(p, 0, n)
    i: Int = 1
    it: Int = P_iter(d)
    e: Int = P_next(it)
    while e != STOP:
        P_store(p, i, P_text(e))
        i = i + 1
        e = P_next(it)
    return p

def P_hashed_iter(v: Int) -> Int:
    k: Int = P_kind(v)
    d: Int = v
    if k == 31 or k == 34:
        return P_iterator(11, v, 0, 0, P_get(v, 1))
    if k != 30:
        d = P_get(v, 1)
    return P_iterator(10, d, 0, k, P_get(d, 1))

def P_hashed_reversed(v: Int) -> Int:
    k: Int = P_kind(v)
    d: Int = v
    if k == 31 or k == 34:
        return P_wrong(_fire_num_word("'"), v, _fire_num_word("' object is not reversible"), UNBOUND, _fire_num_word(""))
    if k != 30:
        d = P_get(v, 1)
    return P_iterator(12, d, P_get(d, 2) - 1, k, P_get(d, 1))

def P_hashed_next(it: Int, which: Int, a: Int, b: Int) -> Int:
    if b == -1:
        return STOP
    if P_get(it, 5) != P_get(a, 1):
        if which == 11:
            P_error("RuntimeError", "Set changed size during iteration")
        P_error("RuntimeError", "dictionary changed size during iteration")
    if which == 11:
        t: Int = P_get(a, 3)
        while b <= P_get(a, 2):
            if P_is_key(P_load(t, 2 * b + 1)):
                P_set(it, 3, b + 1)
                return P_load(t, 2 * b + 1)
            b = b + 1
        P_set(it, 3, -1)
        return STOP
    by: Int = 1
    if which == 12:
        by = -1
    while b >= 0 and b < P_get(a, 2):
        if P_load(P_get(a, 4), 3 * b + 1) != UNBOUND:
            P_set(it, 3, b + by)
            return P_dict_entry(a, b, P_get(it, 4))
        b = b + by
    P_set(it, 3, -1)
    return STOP

def P_hashed_len(v: Int) -> Int:
    k: Int = P_kind(v)
    if k >= 36:
        return P_get(P_get(v, 1), 1)
    return P_get(v, 1)

def P_hashed_in(e: Int, v: Int) -> Bool:
    k: Int = P_kind(v)
    if k == 30:
        return P_dict_find(v, e, P_hash_key(e)) >= 0
    if k == 31 or k == 34:
        return P_set_slot(v, e, P_hash_sought(e)) >= 0
    if k == 36:
        return P_dict_find(P_get(v, 1), e, P_hash_key(e)) >= 0
    x: Int = 0
    if k == 38:
        if P_kind(e) != 6 or P_get(e, 1) != 2:
            return False
        x = P_dict_seek(P_get(v, 1), P_item(e, 0), UNBOUND)
        return x != UNBOUND and P_holds(x, P_item(e, 1))
    it: Int = P_iter(v)
    x = P_next(it)
    while x != STOP:
        if P_holds(x, e):
            return True
        x = P_next(it)
    return False

def P_is_set_like(k: Int) -> Bool:
    return k == 31 or k == 34 or k == 36 or k == 38

def P_hashed_equal(a: Int, b: Int) -> Bool:
    j: Int = P_kind(a)
    k: Int = P_kind(b)
    if P_is_set_like(j) and P_is_set_like(k):
        return P_hashed_len(a) == P_hashed_len(b) and P_set_within(a, b)
    if j != 30 or k != 30 or P_get(a, 1) != P_get(b, 1):
        return a == b
    it: Int = P_iter(a)
    e: Int = P_next(it)
    while e != STOP:
        x: Int = P_dict_seek(b, e, UNBOUND)
        if x == UNBOUND or not P_holds(P_dict_seek(a, e, UNBOUND), x):
            return False
        e = P_next(it)
    return True

def P_hashed_less(a: Int, b: Int, op: Int) -> Int:
    if not P_is_set_like(P_kind(a)) or not P_is_set_like(P_kind(b)):
        return UNBOUND
    if op >= 2:
        held: Int = a
        a = b
        b = held
        op = op - 2
    if op == 0 and P_hashed_len(a) == P_hashed_len(b):
        return FALSE
    return P_bool(P_set_within(a, b))

def P_hashed_operate(op: Int, a: Int, b: Int, onto: Bool) -> Int:
    j: Int = P_kind(a)
    k: Int = P_kind(b)
    if j == 30 and op == 1 and (k == 30 or onto):
        if not onto:
            a = P_dict_copy(a)
        return P_dict_take_in(a, b)
    if j == 31 and onto and P_is_set(b):
        if op == 0:
            P_set_become(a, P_set_and(31, a, b))
        elif op == 1:
            P_set_merge(a, b)
        elif op == 2:
            P_set_toggle(a, b)
        else:
            P_set_remove_all(a, b)
        return a
    s: Int = a
    if P_is_set(a) and P_is_set(b):
        if op == 0:
            return P_set_and(j, a, b)
        if op == 1:
            s = P_set_from_copy(j, a)
            P_set_merge(s, b)
            return s
        if op == 2:
            return P_set_xor(j, a, b)
        return P_set_minus(j, a, b)
    if j != 36 and j != 38 and k != 36 and k != 38 or j < 30 and j != 5 and j != 6 or k < 30 and k != 5 and k != 6:
        return UNBOUND
    if op == 0:
        if j != 36 and j != 38 or P_is_set_like(k) and P_hashed_len(b) > P_hashed_len(a):
            s = b
            b = a
            a = s
        s = P_set_new(31)
        it: Int = P_iter(b)
        e: Int = P_next(it)
        while e != STOP:
            if P_hashed_in(e, a):
                P_set_with(s, e)
            e = P_next(it)
        return s
    s = P_set_from(31, a)
    if op == 1:
        P_set_take_in(s, b)
    elif op == 2:
        P_set_toggle(s, b)
    else:
        P_set_remove_all(s, b)
    return s

def P_hashed_at(v: Int, at: Int) -> Int:
    if P_kind(v) != 30:
        return P_wrong(_fire_num_word("'"), v, _fire_num_word("' object is not subscriptable"), UNBOUND, _fire_num_word(""))
    held: Int = P_dict_seek(v, at, UNBOUND)
    if held == UNBOUND:
        return P_no_key(at)
    return held

def P_hashed_set_at(v: Int, at: Int, e: Int) -> Int:
    if P_kind(v) != 30:
        return P_wrong(_fire_num_word("'"), v, _fire_num_word("' object does not support item assignment"), UNBOUND, _fire_num_word(""))
    P_dict_put(v, at, e)
    return NONE

def P_hashed_delete_at(v: Int, at: Int) -> Int:
    if P_kind(v) != 30:
        return P_wrong(_fire_num_word("'"), v, _fire_num_word("' object doesn't support item deletion"), UNBOUND, _fire_num_word(""))
    P_dict_pop(v, at, UNBOUND)
    return NONE

def P_hashed_delete_slice(v: Int, start: Int, stop: Int, by: Int) -> Int:
    if P_kind(v) != 30:
        return P_wrong(_fire_num_word("'"), v, _fire_num_word("' object does not support item deletion"), UNBOUND, _fire_num_word(""))
    P_dict_pop(v, P_slice_object(start, stop, by), UNBOUND)
    return NONE

def P_hashed_show(v: Int, depth: Int) -> Int:
    if depth > 200:
        P_die("a container this deep, or one that holds itself, is not printed on this path")
    k: Int = P_kind(v)
    n: Int = P_hashed_len(v)
    b: Int = P_builder()
    if n == 0 and (k == 31 or k == 34):
        P_puts(b, P_kind_name(k))
        P_puts(b, _fire_num_word("()"))
        return P_built(b)
    if k == 34 or k >= 36:
        P_puts(b, P_kind_name(k))
        P_put(b, 40)
    if k >= 36:
        P_put(b, 91)
    else:
        P_put(b, 123)
    it: Int = P_iter(v)
    e: Int = P_next(it)
    n = 0
    while e != STOP:
        if n > 0:
            P_puts(b, _fire_num_word(", "))
        n = 1
        P_puts(b, P_show(e, depth + 1))
        if k == 30:
            P_puts(b, _fire_num_word(": "))
            P_puts(b, P_show(P_dict_seek(v, e, NONE), depth + 1))
        e = P_next(it)
    if k >= 36:
        P_put(b, 93)
    else:
        P_put(b, 125)
    if k == 34 or k >= 36:
        P_put(b, 41)
    return P_built(b)
'''


#: The methods an operation looks for in the class of its operands, by the
#: number the runtime asks with: a binary operator, 16 more for the reflected
#: one and 32 more for the one of an assignment.
_OPERATORS = ("add", "sub", "mul", "truediv", "floordiv", "mod", "pow",
              "lshift", "rshift", "and", "or", "xor", "matmul")
SPECIAL = {
    **{f"__{r}{n}__": more + i for more, r in ((0, ""), (16, "r"), (32, "i"))
       for i, n in enumerate(_OPERATORS)},
    **{f"__{n}__": 48 + i for i, n in enumerate((
        "lt", "le", "gt", "ge", "eq", "ne", "neg", "pos", "invert", "abs",
        "len", "bool", "getitem", "setitem", "delitem", "contains", "iter",
        "next", "call", "hash", "int", "float", "round", "reversed",
        "format", "enter", "exit", "index"))}}

# What an operation does with an instance of a class that has methods for it.
# `P_special_slot`, where a class keeps method number k, is the program's.
_SPECIAL = r'''
def P_find_special(o: Int, k: Int) -> Int:
    if P_kind(o) != 7:
        return UNBOUND
    return P_find_special_in(P_get(o, 1), k)

def P_find_special_in(c: Int, k: Int) -> Int:
    slot: Int = P_special_slot(k)
    if slot == 0 or c == 0:
        return UNBOUND
    return P_find_in_class(c, slot)

def P_by(o: Int, k: Int, n: Int, x: Int, y: Int) -> Int:
    f: Int = P_find_special(o, k)
    if f == UNBOUND:
        return UNBOUND
    args: Int = P_block(n + 1)
    P_store(args, 0, o)
    if n > 0:
        P_store(args, 1, x)
    if n > 1:
        P_store(args, 2, y)
    if P_kind(f) == 9:
        return P_enter(P_get(f, 1), f, n + 1, args, 0)
    return P_call(P_bind(f, o, P_get(o, 1)), n, args + 8, 0)

def P_class_or_none(o: Int) -> Int:
    if P_kind(o) == 7:
        return P_get(o, 1)
    return 0

def P_answered(r: Int) -> Bool:
    return r != UNBOUND and r != NOT_IMPLEMENTED

def P_goes_first(c: Int, d: Int, k: Int) -> Bool:
    if c == 0 or d == 0 or c == d or not P_issubclass(d, c):
        return False
    return P_find_special_in(d, k) != UNBOUND

def P_special_operator(op: Int, a: Int, b: Int) -> Int:
    c: Int = P_class_or_none(a)
    d: Int = P_class_or_none(b)
    r: Int = UNBOUND
    first: Bool = P_goes_first(c, d, 16 + op) and P_find_special_in(d, 16 + op) != P_find_special_in(c, 16 + op)
    if first:
        r = P_by(b, 16 + op, 1, a, 0)
        if P_answered(r):
            return r
    r = P_by(a, op, 1, b, 0)
    if P_answered(r):
        return r
    if c != d and not first:
        r = P_by(b, 16 + op, 1, a, 0)
        if P_answered(r):
            return r
    return UNBOUND

def P_special_in_place(op: Int, a: Int, b: Int) -> Int:
    r: Int = P_by(a, 32 + op, 1, b, 0)
    if P_answered(r):
        return r
    return UNBOUND

def P_compare_one(op: Int, a: Int, b: Int) -> Int:
    if op == 5 and P_find_special(a, 53) == UNBOUND:
        r: Int = P_by(a, 52, 1, b, 0)
        if P_answered(r):
            return P_not(r)
        return UNBOUND
    r = P_by(a, 48 + op, 1, b, 0)
    if P_answered(r):
        return r
    return UNBOUND

def P_special_compare(op: Int, a: Int, b: Int) -> Int:
    back: Int = op
    if op < 4:
        back = op ^ 2
    c: Int = P_class_or_none(a)
    d: Int = P_class_or_none(b)
    if c == 0 and d == 0:
        return UNBOUND
    r: Int = UNBOUND
    first: Bool = P_goes_first(c, d, 48 + back) or op == 5 and P_goes_first(c, d, 52)
    if first:
        r = P_compare_one(back, b, a)
        if r != UNBOUND:
            return r
    r = P_compare_one(op, a, b)
    if r == UNBOUND and not first:
        r = P_compare_one(back, b, a)
    return r

def P_special_len(v: Int) -> Int:
    n: Int = P_by(v, 58, 0, 0, 0)
    if n == UNBOUND:
        return n
    if P_index_of(n) < 0:
        P_error("ValueError", "__len__() should return >= 0")
    return P_int(P_num(n))

def P_special_truth(v: Int) -> Bool:
    r: Int = P_by(v, 59, 0, 0, 0)
    if r != UNBOUND:
        if P_kind(r) != 1:
            P_wrong_result(v, _fire_num_word("__bool__"), "a bool", r)
        return r == TRUE
    r = P_special_len(v)
    return r == UNBOUND or P_num(r) != 0

def P_special_iter(v: Int) -> Int:
    it: Int = P_by(v, 64, 0, 0, 0)
    if it == UNBOUND:
        if P_find_special(v, 60) != UNBOUND:
            return P_iterator(20, v, 0, 0, 0)
        return it
    if P_kind(it) != 14 and P_find_special(it, 65) == UNBOUND:
        P_wrong_result(v, _fire_num_word("__iter__"), "an iterator", it)
    return it
'''


# The classes of exceptions the program does not make itself: `\\nclass base`.
_EXCEPTION_BASES = {
    c.__name__: c.__base__.__name__ for c in vars(builtins).values()
    if isinstance(c, type) and issubclass(c, BaseException)
    and not issubclass(c, BaseExceptionGroup)}
EXCEPTIONS = frozenset(_EXCEPTION_BASES)

# Exceptions as objects, for a program that raises, handles or names one.
#
# `P_state()` is the program's: a block of the handler an exception goes to,
# the last exception thrown, the classes made so far, the root of them, and
# the first handler ever made. A handler is the one around it, the one made
# inside it before, and where to go on (`_setjmp`). A guarded block is a
# function of the program, so that nothing the machine keeps in registers for
# the function around it is lost on the way: `P_guarded` answers what the block
# did, `UNBOUND` for an exception.
_THROWN = r'''
def P_guarded(id: Int, cells: Int) -> Int:
    h: Int = P_new_handler(P_load(P_state(), 0))
    if external_call["_setjmp", Int32](h + 16) != 0:
        return UNBOUND
    r: Int = P_run_block(id, cells)
    P_store(P_state(), 0, P_load(P_load(P_state(), 0), 0))
    return r

def P_new_state() -> Int:
    s: Int = P_block(6)
    i: Int = 0
    while i < 6:
        P_store(s, i, 0)
        i = i + 1
    return s

def P_new_handler(top: Int) -> Int:
    held: Int = P_state()
    at: Int = 4
    if top != 0:
        held = top
        at = 1
    h: Int = P_load(held, at)
    if h == 0:
        h = P_block(64)
        P_store(h, 1, 0)
        P_store(held, at, h)
    P_store(h, 0, top)
    P_store(P_state(), 0, h)
    return h

def P_run_block(id: Int, cells: Int) -> Int:
    if id == -1:
        return P_by(cells, 65, 0, 0, 0)
    if id == -2:
        return P_by(P_get(cells, 2), 60, 1, P_int(P_get(cells, 3)), 0)
    return P_enter_block(id, cells)

def P_generator_of(id: Int, cells: Int) -> Int:
    return P_iterator(21, id, cells, 0, NONE)

def P_gen_run(it: Int, sent: Int) -> Int:
    at: Int = P_load(P_get(it, 3), 0)
    if P_get(it, 4) == -2:
        P_error("ValueError", "generator already executing")
    P_store(at, 0, sent)
    P_set(it, 4, -2)
    r: Int = P_guarded(P_get(it, 2), P_get(it, 3))
    P_set(it, 4, -1)
    if r == YIELD:
        P_set(it, 4, 1)
    elif r == SKIP:
        r = NONE
    return r

def P_gen_step(it: Int, sent: Int) -> Int:
    P_set(it, 5, NONE)
    if P_get(it, 4) == -1:
        if sent == UNBOUND:
            return P_throw(P_thrown())
        return STOP
    r: Int = P_gen_run(it, sent)
    if r == YIELD:
        return P_load(P_load(P_get(it, 3), 0), 0)
    if r == UNBOUND:
        r = P_thrown()
        if P_is_a(r, "StopIteration"):
            P_error("RuntimeError", "generator raised StopIteration")
        return P_throw(r)
    P_set(it, 5, r)
    return STOP

def P_is_generator(it: Int) -> Bool:
    return P_kind(it) == 14 and P_get(it, 1) == 21

def P_need_generator(it: Int, name: String) -> Int:
    if not P_is_generator(it):
        P_inexact("AttributeError", P_wrong_text(_fire_num_word("'"), it, _fire_num_word("' object has no attribute '"), UNBOUND, P_cat(_fire_num_word(name), _fire_num_word("'"))))
    return it

def P_gen_ended(it: Int, e: Int) -> Int:
    if e != STOP:
        return e
    if P_get(it, 5) == NONE:
        P_error("StopIteration", "")
    return P_throw_with(_fire_num_word("StopIteration"), P_get(it, 5), 0)

def P_gen_send(it: Int, v: Int) -> Int:
    P_need_generator(it, "send")
    if v != NONE and P_get(it, 4) == 0:
        P_error("TypeError", "can't send non-None value to a just-started generator")
    return P_gen_ended(it, P_gen_step(it, v))

def P_gen_throw_in(it: Int, e: Int) -> Int:
    if P_get(it, 4) == 0:
        P_set(it, 4, -1)
    P_store(P_state(), 1, e)
    return P_gen_step(it, UNBOUND)

def P_gen_throw(it: Int, e: Int) -> Int:
    P_need_generator(it, "throw")
    if P_kind(e) == 8 and P_is_exception_class(e):
        e = P_call(e, 0, P_block(1), 0)
    if not P_is_exception(e):
        P_inexact("TypeError", _fire_num_word("exceptions must be classes or instances deriving from BaseException"))
    return P_gen_ended(it, P_gen_throw_in(it, e))

def P_gen_close(it: Int) -> Int:
    P_need_generator(it, "close")
    if P_get(it, 4) == 0:
        P_set(it, 4, -1)
    if P_get(it, 4) == -1:
        return NONE
    P_store(P_state(), 1, P_call(P_exception_class(_fire_num_word("GeneratorExit")), 0, P_block(1), 0))
    r: Int = P_gen_run(it, UNBOUND)
    if r == YIELD:
        P_error("RuntimeError", "generator ignored GeneratorExit")
    if r != UNBOUND:
        return r
    r = P_thrown()
    if P_is_a(r, "GeneratorExit") or P_is_a(r, "StopIteration"):
        return NONE
    return P_throw(r)

def P_delegate(it: Int, sent: Int) -> Int:
    if sent == UNBOUND:
        if not P_is_generator(it):
            return P_throw(P_thrown())
        if P_is_a(P_thrown(), "GeneratorExit"):
            e: Int = P_thrown()
            P_gen_close(it)
            return P_throw(e)
        return P_gen_throw_in(it, P_thrown())
    if P_is_generator(it):
        return P_gen_step(it, sent)
    if sent != NONE:
        P_need_generator(it, "send")
    return P_next(it)

def P_delegated(it: Int) -> Int:
    if P_is_generator(it):
        return P_get(it, 5)
    if P_kind(it) == 7:
        return P_error_attribute(P_thrown(), "value")
    return NONE

def P_suspended(by: Int) -> Int:
    return P_store(P_state(), 5, P_load(P_state(), 5) + by)

def P_finish() -> Int:
    if P_load(P_state(), 5) != 0:
        P_die("a generator that is left inside a `try` or `with` is closed when CPython frees it, which is not lowered on this path")
    return 0

def P_next_by(it: Int, which: Int, a: Int, b: Int) -> Int:
    if which == 21:
        return P_gen_step(it, NONE)
    if which == 20 and b < 0:
        return STOP
    if which == 20:
        which = -2
    else:
        which = -1
    r: Int = P_guarded(which, it)
    if r != UNBOUND:
        if which == -2:
            P_set(it, 3, b + 1)
        return r
    e: Int = P_thrown()
    if P_is_a(e, "StopIteration") or which == -2 and P_is_a(e, "IndexError"):
        if which == -2:
            P_set(it, 3, -1)
        return STOP
    return P_throw(e)

def P_thrown() -> Int:
    return P_load(P_state(), 1)

def P_throw(e: Int) -> Int:
    s: Int = P_state()
    h: Int = P_load(s, 0)
    if h == 0:
        return P_uncaught(e)
    P_store(s, 1, e)
    P_store(s, 0, P_load(h, 0))
    external_call["_longjmp", Int](h + 16, 1)
    return NONE

def P_throw_with(name: Int, word: Int, shown: Int) -> Int:
    o: Int = P_instance(P_exception_class(name))
    if word == UNBOUND:
        P_set(o, 6, P_seq(6, 1))
    elif word == SKIP:
        P_set(o, 2, shown)
        P_set(o, 6, P_seq(6, 1))
    else:
        P_set(o, 6, P_push(P_seq(6, 1), word))
    return P_throw(o)

def P_raise_value(w: Int) -> Int:
    if P_kind(w) == 8 and P_is_exception_class(w):
        w = P_call(w, 0, P_block(1), 0)
    if not P_is_exception(w):
        P_error("TypeError", "exceptions must derive from BaseException")
    return P_throw(w)

def P_caused(w: Int, cause: Int) -> Int:
    if P_kind(w) == 8 and P_is_exception_class(w):
        w = P_call(w, 0, P_block(1), 0)
    if not P_is_exception(w):
        P_error("TypeError", "exceptions must derive from BaseException")
    if P_kind(cause) == 8 and P_is_exception_class(cause):
        P_call(cause, 0, P_block(1), 0)
    elif cause != NONE and not P_is_exception(cause):
        P_error("TypeError", "exception causes must derive from BaseException")
    return w

def P_depth_limit(n: Int) -> Int:
    if P_index_of(n) < 1:
        P_error("ValueError", "recursion limit must be greater or equal than 1")
    return NONE

def P_exception_class(name: Int) -> Int:
    s: Int = P_state()
    at: Int = P_load(s, 2)
    while at != 0:
        if P_same_text(P_get(P_load(at, 0), 1), name):
            return P_load(at, 0)
        at = P_load(at, 1)
    row: Int = external_call["strstr", Int]({BASES}, P_cat(P_cat(_fire_num_word("\n"), name), _fire_num_word(" ")))
    base: Int = 0
    if row == 0:
        P_die("an exception class that is not known on this path")
    row = row + P_length(name) + 2
    n: Int = external_call["strcspn", Int](row, "\n")
    if n > 0:
        base = P_exception_class(P_part(row, 0, n))
    c: Int = P_class_named(name, base)
    if base == 0:
        P_store(s, 3, c)
    at = P_store(P_block(2), 0, c)
    P_store(at, 1, P_load(s, 2))
    P_store(s, 2, at)
    return c

def P_is_builtin_class(c: Int) -> Bool:
    at: Int = P_load(P_state(), 2)
    while at != 0:
        if P_load(at, 0) == c:
            return True
        at = P_load(at, 1)
    return False

def P_is_exception_class(c: Int) -> Bool:
    return P_in_order(c, P_load(P_state(), 3))

def P_is_exception(o: Int) -> Bool:
    return P_kind(o) == 7 and P_is_exception_class(P_get(o, 1))

def P_is_a(e: Int, name: String) -> Bool:
    return P_issubclass(P_get(e, 1), P_exception_class(_fire_num_word(name)))

def P_handles(e: Int, t: Int) -> Bool:
    i: Int = 0
    found: Bool = False
    if P_kind(t) == 6:
        while i < P_get(t, 1):
            if P_kind(P_item(t, i)) == 6:
                P_handles(e, 0)
            if P_handles(e, P_item(t, i)):
                found = True
            i = i + 1
        return found
    if P_kind(t) != 8 or not P_is_exception_class(t):
        P_error("TypeError", "catching classes that do not inherit from BaseException is not allowed")
    return P_issubclass(P_get(e, 1), t)

def P_begin_error(o: Int, n: Int, args: Int, names: Int, init: Int) -> Bool:
    if not P_is_exception(o):
        return False
    P_set(o, 6, P_rest(n, args, 0))
    if names != 0 and init == UNBOUND:
        P_die("a keyword argument of an exception is not lowered on this path")
    if n > 1 and (P_is_a(o, "OSError") and (n > 3 or P_same_text(P_type_name(o), _fire_num_word("OSError"))) or P_is_a(o, "SyntaxError")) or P_is_a(o, "UnicodeEncodeError") or P_is_a(o, "UnicodeDecodeError") or P_is_a(o, "UnicodeTranslateError"):
        P_die("the arguments of this exception are not lowered on this path")
    if n > 1 and P_is_a(o, "OSError"):
        P_set(o, 6, P_error_of_file(P_get(o, 6)))
    return True

def P_error_of_file(args: Int) -> Int:
    t: Int = P_push(P_push(P_push(P_seq(6, 3), P_item(args, 0)), P_item(args, 1)), NONE)
    if P_get(args, 1) == 3:
        if P_item(args, 2) == NONE:
            return t
        P_store(P_get(t, 3), 2, P_item(args, 2))
    return P_set(t, 1, 2)

def P_error_args(o: Int) -> Int:
    if P_get(o, 2) != 0:
        P_die(P_cat(_fire_num_word("the text of this exception is not CPython's on this path: "), P_get(o, 2)))
    if P_kind(P_get(o, 6)) != 6:
        P_die("`args` of an exception that are no tuple are not lowered on this path")
    return P_get(o, 6)

def P_error_text(o: Int) -> Int:
    a: Int = P_error_args(o)
    n: Int = P_get(a, 1)
    if n == 0:
        return _fire_num_word("")
    if n == 1 and P_is_a(o, "KeyError"):
        return P_show(P_item(a, 0), 0)
    if n == 1:
        return P_plain(P_item(a, 0))
    if n > 1 and P_is_a(o, "OSError"):
        t: Int = P_cat(P_cat(P_cat(_fire_num_word("[Errno "), P_plain(P_item(a, 0))), _fire_num_word("] ")), P_plain(P_item(a, 1)))
        if P_item(a, 2) != NONE:
            t = P_cat(P_cat(t, _fire_num_word(": ")), P_show(P_item(a, 2), 0))
        return t
    return P_show(a, 0)

def P_error_repr(o: Int) -> Int:
    a: Int = P_error_args(o)
    if P_get(a, 1) != 1:
        return P_cat(P_type_name(o), P_show(a, 0))
    return P_cat(P_cat(P_cat(P_type_name(o), _fire_num_word("(")), P_show(P_item(a, 0), 0)), _fire_num_word(")"))

def P_among(name: String, names: String) -> Bool:
    return external_call["strstr", Int](names, P_cat(P_cat(_fire_num_word(" "), _fire_num_word(name)), _fire_num_word(" "))) != 0

def P_error_attribute(o: Int, name: String) -> Int:
    if not P_is_exception(o):
        return UNBOUND
    if P_among(name, " args "):
        return P_error_args(o)
    a: Int = P_get(o, 6)
    if P_among(name, " value ") and P_is_a(o, "StopIteration") or P_among(name, " code ") and P_is_a(o, "SystemExit"):
        a = P_error_args(o)
        if P_get(a, 1) == 0:
            return NONE
        if P_get(a, 1) == 1 or P_among(name, " value "):
            return P_item(a, 0)
        return a
    if P_among(name, " errno strerror filename ") and P_is_a(o, "OSError"):
        a = P_get(o, 6)
        if P_get(o, 2) != 0 or P_kind(a) != 6:
            a = P_error_args(o)
        if P_get(a, 1) < 2:
            return NONE
        if P_among(name, " errno "):
            return P_item(a, 0)
        if P_among(name, " strerror "):
            return P_item(a, 1)
        return P_item(a, 2)
    if P_among(name, " with_traceback add_note ") or P_among(name, " name obj msg path name_from ") and (P_is_a(o, "NameError") or P_is_a(o, "AttributeError") or P_is_a(o, "ImportError")) or P_among(name, " errno strerror filename filename2 characters_written ") and P_is_a(o, "OSError") or P_among(name, " msg filename lineno offset text end_lineno end_offset print_file_and_line ") and P_is_a(o, "SyntaxError"):
        P_die("this attribute of an exception is not lowered on this path")
    return UNBOUND

def P_error_method(o: Int, slot: Int, n: Int, args: Int, names: Int) -> Int:
    k: Int = P_kind(o)
    me: Int = o
    c: Int = 0
    found: Int = UNBOUND
    args = args + 8
    if k == 7:
        c = P_get(o, 1)
    elif k == 18:
        me = P_get(o, 2)
        c = P_get(o, 1)
        found = P_find_by_super(o, slot)
    elif k == 8 and n > 0:
        me = P_load(args, 0)
        c = o
        n = n - 1
        args = args + 8
    if k != 18 and c != 0:
        found = P_find_in_class(c, slot)
    if c == 0 or not P_is_exception(me) or found != UNBOUND:
        return UNBOUND
    if names != 0:
        P_die("a keyword argument of an exception is not lowered on this path")
    if slot == 5:
        if n > 1 and P_is_a(me, "OSError"):
            P_die("the arguments of this exception are not lowered on this path")
        P_set(me, 2, 0)
        P_set(me, 6, P_rest(n, args, 0))
        return NONE
    if slot == 4:
        return P_lit(P_error_text(me))
    return P_lit(P_error_repr(me))

def P_uncaught(e: Int) -> Int:
    P_finish()
    a: Int = 0
    if P_is_a(e, "SystemExit"):
        a = P_error_attribute(e, "code")
        if a == NONE:
            exit(0)
        if P_is_whole(P_kind(a)):
            exit(P_num(a) & 255)
        P_die(P_plain(a))
    name: Int = P_shown_name(e)
    if P_get(e, 2) != 0:
        return P_die_of(name, P_get(e, 2))
    a = P_plain(e)
    if P_is_a(e, "KeyboardInterrupt"):
        external_call["fflush", Int32](0)
        external_call["raise", Int32](2)
    return P_die_of(name, a)

def P_enter_context(m: Int) -> Int:
    if P_find_special(m, 74) == UNBOUND:
        return P_wrong(_fire_num_word("'"), m, _fire_num_word("' object does not support the context manager protocol (missed __exit__ method)"), UNBOUND, _fire_num_word(""))
    if P_find_special(m, 73) == UNBOUND:
        return P_wrong(_fire_num_word("'"), m, _fire_num_word("' object does not support the context manager protocol (missed __enter__ method)"), UNBOUND, _fire_num_word(""))
    return P_by(m, 73, 0, 0, 0)

def P_leave_context(m: Int, e: Int) -> Int:
    args: Int = P_block(4)
    P_store(args, 0, m)
    P_store(args, 1, e)
    P_store(args, 2, e)
    P_store(args, 3, e)
    if e != NONE:
        P_store(args, 1, P_get(e, 1))
        P_store(args, 3, P_new(21, 1))
    f: Int = P_find_special(m, 74)
    if P_kind(f) == 9:
        return P_enter(P_get(f, 1), f, 4, args, 0)
    return P_call(P_bind(f, m, P_get(m, 1)), 3, args + 8, 0)
'''


#: What of the above is another where a program can have characters outside
#: ASCII, or U+0000: a text is then UTF-8, with U+0000 as the two bytes C0 80 so
#: that the byte 0 still ends it, and a lone surrogate as three bytes like its
#: neighbours. `s` is the address of a text, `at` counts bytes and `i` and `n`
#: characters.
_WIDE = r'''
def P_text_order(a: Int, b: Int) -> Int:
    i: Int = 0
    while P_byte(a, i) == P_byte(b, i) and P_byte(a, i) != 0:
        i = i + 1
    c: Int = P_byte(a, i)
    d: Int = P_byte(b, i)
    if c == 0 or d == 0:
        return c - d
    if c == 192:
        c = 0
    if d == 192:
        d = 0
    return c - d

def P_chars(s: Int) -> Int:
    return P_index_at(s, P_length(s))

def P_offset(s: Int, i: Int) -> Int:
    at: Int = 0
    while i > 0:
        at = P_after(s, at)
        i = i - 1
    return at

def P_index_at(s: Int, at: Int) -> Int:
    n: Int = 0
    while at > 0:
        at = at - 1
        if P_byte(s, at) & 192 != 128:
            n = n + 1
    return n

def P_after(s: Int, at: Int) -> Int:
    c: Int = P_byte(s, at)
    if c < 128:
        return at + 1
    if c < 224:
        return at + 2
    if c < 240:
        return at + 3
    return at + 4

def P_before(s: Int, at: Int) -> Int:
    at = at - 1
    while P_byte(s, at) & 192 == 128:
        at = at - 1
    return at

def P_code(s: Int, at: Int) -> Int:
    c: Int = P_byte(s, at)
    if c < 128:
        return c
    c = c & 63
    if P_byte(s, at) >= 224:
        c = c & 15
    end: Int = P_after(s, at)
    at = at + 1
    while at < end:
        c = c << 6 | P_byte(s, at) & 63
        at = at + 1
    return c

def P_put_code(b: Int, c: Int) -> Int:
    if c > 0 and c < 128:
        return P_put(b, c)
    if c < 2048:
        P_put(b, 192 | c >> 6)
        return P_put(b, 128 | c & 63)
    if c < 65536:
        P_put(b, 224 | c >> 12)
    else:
        P_put(b, 240 | c >> 18)
        P_put(b, 128 | c >> 12 & 63)
    P_put(b, 128 | c >> 6 & 63)
    return P_put(b, 128 | c & 63)

def P_put_escape(b: Int, c: Int) -> Int:
    n: Int = 28
    P_put(b, 92)
    if c < 256:
        P_put(b, 120)
        n = 4
    elif c < 65536:
        P_put(b, 117)
        n = 12
    else:
        P_put(b, 85)
    while n >= 0:
        P_put(b, P_digit(c >> n & 15))
        n = n - 4
    return b

def P_put_quoted(b: Int, c: Int) -> Int:
    if c < 128 or P_trait(c, 256):
        return P_put_code(b, c)
    return P_put_escape(b, c)

def P_escaped(s: Int) -> Int:
    b: Int = P_builder()
    at: Int = 0
    while P_byte(s, at) != 0:
        c: Int = P_code(s, at)
        if c < 128:
            P_put_code(b, c)
        else:
            P_put_escape(b, c)
        at = P_after(s, at)
    return P_built(b)

def P_write(s: String) -> Int:
    p: Int = _fire_num_word(s)
    at: Int = 0
    odd: Bool = False
    while P_byte(p, at) != 0:
        if P_byte(p, at) == 192:
            odd = True
        if P_byte(p, at) == 237 and P_byte(p, at + 1) >= 160:
            return P_inexact("UnicodeEncodeError", _fire_num_word("'utf-8' codec can't encode a surrogate"))
        at = at + 1
    if not odd:
        print(s, end="")
        return NONE
    at = 0
    while P_byte(p, at) != 0:
        c: Int = P_byte(p, at)
        if c == 192:
            c = 0
            at = at + 1
        external_call["putchar", Int32](c)
        at = at + 1
    return NONE

def P_chr(w: Int) -> Int:
    if P_is_big(w):
        w = P_int(-1)
    n: Int = P_index_of(w)
    if n < 0 or n > 1114111:
        P_error("ValueError", "chr() arg not in range(0x110000)")
    return P_lit(P_built(P_put_code(P_builder(), n)))

def P_hex(s: Int, at: Int, n: Int) -> Int:
    c: Int = 0
    n = at + n
    while at < n:
        c = c << 4 | P_digit_value(P_byte(s, at))
        at = at + 1
    return c

def P_row(s: Int, c: Int, size: Int) -> Int:
    low: Int = 0
    high: Int = P_length(s) // size
    while high - low > 1:
        i: Int = (low + high) // 2
        if P_hex(s, i * size, 5) <= c:
            low = i
        else:
            high = i
    return low * size

def P_traits(c: Int) -> Int:
    s: Int = _fire_num_word("{TRAITS}")
    return P_hex(s, P_row(s, c, 9) + 5, 4)

def P_trait(c: Int, bits: Int) -> Bool:
    return P_traits(c) & bits != 0

def P_is_space(c: Int) -> Bool:
    if c < 128:
        return c == 32 or c >= 9 and c <= 13 or c >= 28 and c <= 31
    return P_trait(c, 16)

def P_is_upper(c: Int) -> Bool:
    if c < 128:
        return c >= 65 and c <= 90
    return P_trait(c, 32)

def P_is_lower(c: Int) -> Bool:
    if c < 128:
        return c >= 97 and c <= 122
    return P_trait(c, 64)

def P_is_title(c: Int) -> Bool:
    return c >= 128 and P_trait(c, 128)

def P_char_is(c: Int, how: Int, first: Bool) -> Bool:
    if how == 6:
        return c < 128
    if how == 0:
        return P_trait(c, 4)
    if how == 1:
        return P_trait(c, 1)
    if how == 2:
        return P_trait(c, 15)
    if how == 3:
        return P_is_space(c)
    if how == 4 and first:
        return P_trait(c, 512)
    if how == 4:
        return P_trait(c, 1024)
    if how == 5:
        return P_trait(c, 256)
    if how == 7:
        return P_trait(c, 2)
    return P_trait(c, 8)

def P_plain_digits(s: Int) -> Int:
    b: Int = P_builder()
    zeros: Int = _fire_num_word("{ZEROS}")
    at: Int = 0
    while P_byte(s, at) != 0:
        c: Int = P_code(s, at)
        if c >= 128 and P_is_space(c):
            c = 32
        elif c >= 128 and P_trait(c, 2):
            c = 48 + c - P_hex(zeros, P_row(zeros, c, 5), 5)
        P_put_code(b, c)
        at = P_after(s, at)
    return P_built(b)

def P_put_case(b: Int, c: Int, how: Int) -> Int:
    if c > 0 and c < 128:
        if how == 0 or how == 2:
            if c >= 97 and c <= 122:
                c = c - 32
        elif c >= 65 and c <= 90:
            c = c + 32
        return P_put(b, c)
    s: Int = _fire_num_word("{UPPER}")
    if how == 1:
        s = _fire_num_word("{LOWER}")
    if how == 2:
        s = _fire_num_word("{TITLE}")
    if how == 3:
        s = _fire_num_word("{FOLDED}")
    at: Int = P_row(s, c, 20)
    if P_hex(s, at, 5) != c:
        return P_put_code(b, c)
    P_put_code(b, P_hex(s, at + 5, 5))
    if P_hex(s, at + 10, 5) != 0:
        P_put_code(b, P_hex(s, at + 10, 5))
    if P_hex(s, at + 15, 5) != 0:
        P_put_code(b, P_hex(s, at + 15, 5))
    return b

def P_ends_word(s: Int, at: Int) -> Bool:
    i: Int = at
    c: Int = 2048
    while i > 0 and c & 2048 != 0:
        i = P_before(s, i)
        c = P_traits(P_code(s, i))
    if c & 4096 == 0:
        return False
    i = P_after(s, at)
    c = 2048
    while P_byte(s, i) != 0 and c & 2048 != 0:
        c = P_traits(P_code(s, i))
        i = P_after(s, i)
    return c & 4096 == 0

def P_recased(w: Int, how: Int) -> Int:
    s: Int = P_text(w)
    b: Int = P_builder()
    at: Int = 0
    start: Bool = True
    while P_byte(s, at) != 0:
        c: Int = P_code(s, at)
        to: Int = how
        if how == 5:
            to = 3
        elif how == 2:
            to = 4
            if P_is_upper(c):
                to = 1
            elif P_is_lower(c):
                to = 0
        elif how >= 3:
            to = 1
            if start:
                to = 2
        if how == 3:
            start = not P_trait(c, 4096)
        else:
            start = False
        if to == 4:
            P_put_code(b, c)
        elif to == 1 and c == 931 and P_ends_word(s, at):
            P_put_code(b, 962)
        else:
            P_put_case(b, c, to)
        at = P_after(s, at)
    return P_lit(P_built(b))

def P_write_error(s: Int) -> Int:
    b: Int = P_builder()
    at: Int = 0
    while P_byte(s, at) != 0:
        c: Int = P_code(s, at)
        if c >= 55296 and c < 57344:
            P_put_escape(b, c)
        elif c == 0:
            P_put(b, 0)
        else:
            P_put_code(b, c)
        at = P_after(s, at)
    return external_call["write", Int](2, P_load(b, 0), P_load(b, 1))

def P_literals(s: Int, n: Int) -> Int:
    out: Int = P_block(n)
    i: Int = 0
    while i < n:
        b: Int = P_builder()
        while P_byte(s, 0) != 32:
            P_put(b, P_hex(s, 0, 2))
            s = s + 2
        s = s + 1
        P_store(out, i, P_built(b))
        i = i + 1
    return out
'''


# Bytes. Their methods are those of the text `P_bytes_latin` makes: a character
# for each byte, with a private one for a byte that is no ASCII character or
# is a space only as a character, so that nothing takes it for a letter or one.
_BYTES = r'''
def P_bytes_new(n: Int) -> Int:
    v: Int = P_new(23, 2)
    P_set(v, 1, n)
    return P_set(v, 2, P_set_byte(P_bytes(n), n, 0))

def P_blob(s: Int) -> Int:
    n: Int = P_length(s) // 2
    v: Int = P_bytes_new(n)
    i: Int = 0
    while i < n:
        P_set_byte(P_get(v, 2), i, P_hex(s, 2 * i, 2))
        i = i + 1
    return v

def P_bytes_list(v: Int) -> Int:
    n: Int = P_get(v, 1)
    out: Int = P_seq(5, n)
    i: Int = 0
    while i < n:
        P_push(out, P_int(P_byte(P_get(v, 2), i)))
        i = i + 1
    return out

def P_bytes_cat(a: Int, b: Int) -> Int:
    v: Int = P_bytes_new(P_get(a, 1) + P_get(b, 1))
    P_copy_bytes(P_get(v, 2), 0, P_get(a, 2), 0, P_get(a, 1))
    P_copy_bytes(P_get(v, 2), P_get(a, 1), P_get(b, 2), 0, P_get(b, 1))
    return v

def P_bytes_repeat(v: Int, n: Int) -> Int:
    m: Int = P_get(v, 1)
    if n < 0:
        n = 0
    out: Int = P_bytes_new(n * m)
    i: Int = 0
    while i < n:
        P_copy_bytes(P_get(out, 2), i * m, P_get(v, 2), 0, m)
        i = i + 1
    return out

def P_bytes_slice(v: Int, i: Int, count: Int, step: Int) -> Int:
    out: Int = P_bytes_new(count)
    m: Int = 0
    while m < count:
        P_set_byte(P_get(out, 2), m, P_byte(P_get(v, 2), i + m * step))
        m = m + 1
    return out

def P_bytes_splitlines(w: Int, keep: Int) -> Int:
    n: Int = P_get(w, 1)
    data: Int = P_get(w, 2)
    out: Int = P_seq(5, 8)
    i: Int = 0
    j: Int = 0
    while j < n:
        c: Int = P_byte(data, j)
        if c == 10 or c == 13:
            end: Int = j + 1
            if c == 13 and end < n and P_byte(data, end) == 10:
                end = end + 1
            if P_truth(keep):
                P_push(out, P_bytes_slice(w, i, end - i, 1))
            else:
                P_push(out, P_bytes_slice(w, i, j - i, 1))
            i = end
            j = end
        else:
            j = j + 1
    if j > i:
        P_push(out, P_bytes_slice(w, i, j - i, 1))
    return out

def P_bytes_order(a: Int, b: Int) -> Int:
    n: Int = P_get(a, 1)
    m: Int = P_get(b, 1)
    i: Int = 0
    while i < n and i < m:
        c: Int = P_byte(P_get(a, 2), i) - P_byte(P_get(b, 2), i)
        if c != 0:
            return c
        i = i + 1
    return n - m

def P_bytes_in(e: Int, v: Int) -> Bool:
    k: Int = P_kind(e)
    if P_is_whole(k):
        if P_num(e) < 0 or P_num(e) > 255:
            P_error("ValueError", "byte must be in range(0, 256)")
        return P_in(e, P_bytes_list(v))
    if k != 23:
        P_wrong(_fire_num_word("a bytes-like object is required, not '"), e, _fire_num_word("'"), UNBOUND, _fire_num_word(""))
    return P_in(P_bytes_latin(e), P_bytes_latin(v))

def P_bytes_show(v: Int) -> Int:
    b: Int = P_builder()
    n: Int = P_get(v, 1)
    q: Int = 39
    i: Int = 0
    while i < n:
        c: Int = P_byte(P_get(v, 2), i)
        if c == 39 and q == 39:
            q = 34
        if c == 34:
            q = 0
        i = i + 1
    if q == 0:
        q = 39
    P_put(b, 98)
    P_put(b, q)
    i = 0
    while i < n:
        c: Int = P_byte(P_get(v, 2), i)
        if c == q or c == 92:
            P_put(b, 92)
            P_put(b, c)
        elif c == 10:
            P_puts(b, _fire_num_word("\\n"))
        elif c == 13:
            P_puts(b, _fire_num_word("\\r"))
        elif c == 9:
            P_puts(b, _fire_num_word("\\t"))
        elif c < 32 or c > 126:
            P_put_escape(b, c)
        else:
            P_put(b, c)
        i = i + 1
    P_put(b, q)
    return P_built(b)

def P_bytes_latin(v: Int) -> Int:
    b: Int = P_builder()
    i: Int = 0
    while i < P_get(v, 1):
        c: Int = P_byte(P_get(v, 2), i)
        if c > 127 or c >= 28 and c < 32:
            c = c + 57344
        P_put_code(b, c)
        i = i + 1
    return P_lit(P_built(b))

def P_bytes_from(s: Int) -> Int:
    n: Int = P_chars(s)
    v: Int = P_bytes_new(n)
    i: Int = 0
    at: Int = 0
    while i < n:
        P_set_byte(P_get(v, 2), i, P_code(s, at) & 255)
        at = P_after(s, at)
        i = i + 1
    return v

def P_bytes_result(w: Int) -> Int:
    k: Int = P_kind(w)
    if k == 4:
        return P_bytes_from(P_text(w))
    if k != 5 and k != 6:
        return w
    out: Int = P_seq(k, P_get(w, 1))
    i: Int = 0
    while i < P_get(w, 1):
        P_push(out, P_bytes_result(P_item(w, i)))
        i = i + 1
    return out

def P_bytes_argument(w: Int, joined: Bool) -> Int:
    k: Int = P_kind(w)
    if k == 23 and not joined:
        return P_bytes_latin(w)
    if k == 4:
        P_wrongly(_fire_num_word("a bytes-like object is required, not '"), w, _fire_num_word("'"), UNBOUND, _fire_num_word(""))
    if k < 4 or k > 6 and not joined:
        return w
    w = P_as_seq(w)
    out: Int = P_seq(6, P_get(w, 1))
    i: Int = 0
    while i < P_get(w, 1):
        if joined and P_kind(P_item(w, i)) != 23:
            P_wrong(P_cat(P_cat(_fire_num_word("sequence item "), P_int_text(i)), _fire_num_word(": expected a bytes-like object, ")), P_item(w, i), _fire_num_word(" found"), UNBOUND, _fire_num_word(""))
        P_push(out, P_bytes_argument(P_item(w, i), False))
        i = i + 1
    return out

def P_bytes_arguments(args: Int, n: Int, names: Int, joined: Bool) -> Int:
    if names != 0:
        n = n + P_load(names, 0)
    out: Int = P_block(n + 1)
    i: Int = 1
    while i <= n:
        P_store(out, i, P_bytes_argument(P_load(args, i), joined))
        i = i + 1
    return out

def P_bytes_index(v: Int, i: Int) -> Int:
    if P_num(i) < 0:
        P_error("ValueError", "subsection not found")
    return i

def P_codec(w: Int) -> Int:
    s: Int = P_text(P_str_lower(P_lit(P_need_text(w))))
    s = P_text(P_str_replace(P_lit(s), P_say("_"), P_say("-"), P_int(-1)))
    if P_same_text(s, _fire_num_word("utf-8")) or P_same_text(s, _fire_num_word("utf8")):
        return 1114111
    if P_same_text(s, _fire_num_word("ascii")):
        return 127
    if P_same_text(s, _fire_num_word("latin-1")) or P_same_text(s, _fire_num_word("latin1")) or P_same_text(s, _fire_num_word("iso-8859-1")):
        return 255
    P_die("this encoding is not lowered on this path")
    return 0

def P_strictly(errors: Int, name: String, why: String) -> Int:
    if not P_same_text(P_need_text(errors), _fire_num_word("strict")):
        P_die("text that has to be encoded or decoded with this `errors` is not lowered on this path")
    return P_inexact(name, _fire_num_word(why))

def P_str_encode(w: Int, codec: Int, errors: Int) -> Int:
    s: Int = P_need_text(w)
    last: Int = P_codec(codec)
    b: Int = P_builder()
    at: Int = 0
    while P_byte(s, at) != 0:
        c: Int = P_code(s, at)
        if c > last or last > 255 and c >= 55296 and c < 57344:
            P_strictly(errors, "UnicodeEncodeError", "the codec can't encode a character")
        if last > 255 and c != 0:
            P_put_code(b, c)
        else:
            P_put(b, c)
        at = P_after(s, at)
    v: Int = P_bytes_new(P_load(b, 1))
    P_copy_bytes(P_get(v, 2), 0, P_load(b, 0), 0, P_load(b, 1))
    return v

def P_bytes_decode(v: Int, codec: Int, errors: Int) -> Int:
    last: Int = P_codec(codec)
    n: Int = P_get(v, 1)
    b: Int = P_builder()
    i: Int = 0
    while i < n:
        c: Int = P_byte(P_get(v, 2), i)
        more: Int = 0
        least: Int = 0
        i = i + 1
        if last > 255 and c > 127:
            more = -1
            if c >= 194 and c < 224:
                more = 1
                least = 128
                c = c & 31
            elif c >= 224 and c < 240:
                more = 2
                least = 2048
                c = c & 15
            elif c >= 240 and c < 245:
                more = 3
                least = 65536
                c = c & 7
        while more > 0 and i < n and P_byte(P_get(v, 2), i) & 192 == 128:
            c = c << 6 | P_byte(P_get(v, 2), i) & 63
            more = more - 1
            i = i + 1
        if more != 0 or c < least or c > last or c >= 55296 and c < 57344:
            P_strictly(errors, "UnicodeDecodeError", "the codec can't decode a byte")
        P_put_code(b, c)
    return P_lit(P_built(b))

def P_bytes_hex(v: Int) -> Int:
    b: Int = P_builder()
    i: Int = 0
    while i < P_get(v, 1):
        P_put(b, P_digit(P_byte(P_get(v, 2), i) >> 4))
        P_put(b, P_digit(P_byte(P_get(v, 2), i) & 15))
        i = i + 1
    return P_lit(P_built(b))

def P_to_bytes(v: Int) -> Int:
    v = P_index_word(v)
    k: Int = P_kind(v)
    if k == 23:
        return v
    if k == 4:
        P_error("TypeError", "string argument without an encoding")
    if P_is_whole(k):
        if P_num(v) < 0:
            P_error("ValueError", "negative count")
        return P_bytes_repeat(P_blob(_fire_num_word("00")), P_num(v))
    if k < 4 or k > 6 and k < 13:
        P_wrong(_fire_num_word("cannot convert '"), v, _fire_num_word("' object to bytes"), UNBOUND, _fire_num_word(""))
    vs: Int = P_as_seq(v)
    out: Int = P_bytes_new(P_get(vs, 1))
    i: Int = 0
    while i < P_get(vs, 1):
        c: Int = P_index_of(P_item(vs, i))
        if c < 0 or c > 255:
            P_error("ValueError", "bytes must be in range(0, 256)")
        P_set_byte(P_get(out, 2), i, c)
        i = i + 1
    return out
'''


def encoded(text: str) -> bytes:
    """The bytes of `text`, as `_WIDE` keeps it."""
    return text.encode("utf-8", "surrogatepass").replace(b"\0", b"\xc0\x80")


@functools.cache
def _unicode_tables() -> dict:
    """What the Python that compiles knows of each character, as text: hex
    digits, in rows of one length, in the order of the characters."""
    # The planes between and after these have no assigned characters.
    codes = [*range(0x40000), *range(0xE0000, 0xE1000)]
    traits, before, zeros = [], None, []
    cases = {"UPPER": str.upper, "LOWER": str.lower, "TITLE": str.title,
             "FOLDED": str.casefold}
    rows = {name: [] for name in cases}
    for n in codes:
        c = chr(n)
        cased = ("1" + c + "\u03a3").lower().endswith("\u03c2")
        looks_past = not cased and ("a" + c + "\u03a3").lower().endswith(
            "\u03c2")
        bits = sum(1 << i for i, yes in enumerate((
            c.isalpha(), c.isdecimal(), c.isdigit(), c.isnumeric(),
            c.isspace(), c.isupper(), c.islower(),
            c.istitle() and not c.isupper(), c.isprintable(),
            c.isidentifier(), ("a" + c).isidentifier(), looks_past, cased))
            if yes)
        if bits != before:
            traits.append(f"{n:05x}{bits:04x}")
            before = bits
        if c.isdecimal() and unicodedata.decimal(c) == 0:
            zeros.append(f"{n:05x}")
        for name, of in cases.items():
            to = of(c)
            if to != c:
                rows[name].append("".join(
                    f"{ord(x):05x}" for x in (c + to).ljust(4, "\0")))
    return {"TRAITS": "".join(traits), "ZEROS": "".join(zeros),
            **{name: "".join(held) for name, held in rows.items()}}


def _spelled(text: str) -> str:
    text = re.sub(r"\bP_", PREFIX, text)
    return re.sub(r"\b(%s)\b" % "|".join(_WORDS),
                  lambda m: str(_WORDS[m.group(1)]), text)


_KIND_NAMES = "def P_kind_name(k: Int) -> Int:\n" + "".join(
    f"    if k == {k}:\n        return _fire_num_word(\"{name}\")\n"
    for k, name in TYPE_NAMES.items()) \
    + "    return _fire_num_word(\"iterator\")\n"


def _functions(source: str) -> dict:
    """`{name: text}` of the functions in `source`."""
    return {re.match(r"def (\w+)", part).group(1): "def " + part[4:]
            for part in re.split(r"\n(?=def )", _spelled(source))
            if part.startswith("def ")}


#: What the modules of `formal/python_modules.py` call.
_MODULES = r'''
def P_real_number(w: Int) -> Int:
    w = P_index_word(w)
    if not P_is_number(P_kind(w)):
        P_wrong(_fire_num_word("must be real number, not "), w, _fire_num_word(""), UNBOUND, _fire_num_word(""))
    return w

def P_real_double(w: Int) -> Int:
    return P_float(P_double(P_real_number(w)))

def P_whole_number(w: Int) -> Int:
    w = P_index_word(w)
    if P_is_big(w):
        return w
    return P_int(P_index_of(w))

def P_math_trunc(w: Int) -> Int:
    if not P_is_number(P_kind(w)):
        P_wrong(_fire_num_word("type "), w, _fire_num_word(" doesn't define __trunc__ method"), UNBOUND, _fire_num_word(""))
    return P_to_int(w)

def P_math_result(x: Float64, r: Float64, why: String, shown: Bool, pole: Bool) -> Int:
    if r != r and x == x or pole and r - r != 0.0 and x - x == 0.0:
        t: Int = _fire_num_word(why)
        if shown:
            t = P_cat(t, P_text(P_repr(P_float(x))))
        P_raise(_fire_num_word("ValueError"), t)
    if r - r != 0.0 and x - x == 0.0:
        P_error("OverflowError", "math range error")
    return P_float(r)

def P_math_two(x: Float64, y: Float64, r: Float64) -> Int:
    if r != r and x == x and y == y:
        P_error("ValueError", "math domain error")
    if r - r != 0.0 and x - x == 0.0 and y - y == 0.0:
        P_error("OverflowError", "math range error")
    return P_float(r)

def P_math_fmod(a: Int, b: Int) -> Int:
    x: Float64 = P_double(P_real_number(a))
    y: Float64 = P_double(P_real_number(b))
    return P_math_two(x, y, external_call["fmod", Float64](x, y))

def P_math_atan2(a: Int, b: Int) -> Int:
    x: Float64 = P_double(P_real_number(a))
    y: Float64 = P_double(P_real_number(b))
    return P_float(external_call["atan2", Float64](x, y))

def P_math_copysign(a: Int, b: Int) -> Int:
    x: Float64 = P_double(P_real_number(a))
    y: Float64 = P_double(P_real_number(b))
    return P_float(external_call["copysign", Float64](x, y))

def P_math_pow(a: Int, b: Int) -> Int:
    x: Float64 = P_double(P_real_number(a))
    y: Float64 = P_double(P_real_number(b))
    if x == 0.0 and y < 0.0 and y - y == 0.0:
        P_error("ValueError", "math domain error")
    return P_math_two(x, y, external_call["pow", Float64](x, y))

def P_math_gamma(w: Int) -> Int:
    x: Float64 = P_double(P_real_number(w))
    r: Float64 = external_call["tgamma", Float64](x)
    if r != r and x == x:
        t: Int = _fire_num_word("expected a noninteger or positive integer, got ")
        t = P_cat(t, P_text(P_repr(P_float(x))))
        P_raise(_fire_num_word("ValueError"), t)
    if r - r != 0.0 and x - x == 0.0:
        if x == 0.0:
            t: Int = _fire_num_word("expected a noninteger or positive integer, got ")
            t = P_cat(t, P_text(P_repr(P_float(x))))
            P_raise(_fire_num_word("ValueError"), t)
        P_error("OverflowError", "math range error")
    return P_float(r)

def P_math_lgamma(w: Int) -> Int:
    x: Float64 = P_double(P_real_number(w))
    r: Float64 = external_call["lgamma", Float64](x)
    if r != r and x == x:
        t: Int = _fire_num_word("expected a noninteger or positive integer, got ")
        t = P_cat(t, P_text(P_repr(P_float(x))))
        P_raise(_fire_num_word("ValueError"), t)
    if r - r != 0.0 and x - x == 0.0:
        if x <= 0.0 and x == external_call["trunc", Float64](x):
            t: Int = _fire_num_word("expected a noninteger or positive integer, got ")
            t = P_cat(t, P_text(P_repr(P_float(x))))
            P_raise(_fire_num_word("ValueError"), t)
        P_error("OverflowError", "math range error")
    return P_float(r)

def P_named_as(f: Int, like: Int) -> Int:
    k: Int = P_kind(like)
    if P_kind(f) == 9 and (k == 9 or k == 11):
        P_set(f, 2, P_get(like, 2))
    return f

def P_copied(w: Int) -> Int:
    k: Int = P_kind(w)
    if k == 5:
        return P_list_copy(w)
    if k == 30:
        return P_dict_copy(w)
    if k == 31:
        return P_set_copy(w)
    if k == 7 and not P_is_exception(w):
        o: Int = P_instance(P_get(w, 1))
        i: Int = P_slots() + 2
        while i > 1:
            P_set(o, i, P_get(w, i))
            i = i - 1
        return P_copy_held(o)
    if k == 7 or k > 9 and k != 11 and k != 12 and k != 13 and k != 23 and k != 34:
        P_die("a copy of this object is not lowered on this path")
    return w

def P_deep_copied(w: Int) -> Int:
    return P_deep_copy(w, P_store(P_block(1), 0, 0))

def P_deep_copy(w: Int, seen: Int) -> Int:
    k: Int = P_kind(w)
    if k != 5 and k != 6 and k != 7 and k < 30:
        return P_copied(w)
    at: Int = P_load(seen, 0)
    while at != 0:
        if P_load(at, 0) == w:
            return P_load(at, 1)
        at = P_load(at, 2)
    o: Int = w
    n: Int = 0
    i: Int = 0
    it: Int = 0
    e: Int = 0
    if k == 6:
        n = P_get(w, 1)
        o = P_seq(6, n)
        changed: Bool = False
        while i < n:
            e = P_deep_copy(P_item(w, i), seen)
            changed = changed or e != P_item(w, i)
            P_push(o, e)
            i = i + 1
        if not changed:
            return w
        P_deep_seen(w, o, seen)
        return o
    if k == 34:
        return P_set_from(34, P_deep_copy(P_seq_of(5, w), seen))
    if k == 5:
        o = P_seq(5, P_get(w, 1))
    elif k == 30:
        o = P_dict()
    elif k == 31:
        o = P_set_new(31)
    else:
        o = P_copied(w)
    P_deep_seen(w, o, seen)
    if k == 7:
        i = P_slots() + 2
        while i > 2:
            if P_get(w, i) != UNBOUND:
                P_set(o, i, P_deep_copy(P_get(w, i), seen))
            i = i - 1
        return o
    it = P_iter(w)
    e = P_next(it)
    while e != STOP:
        if k == 5:
            P_push(o, P_deep_copy(e, seen))
        elif k == 31:
            P_set_add(o, P_deep_copy(e, seen))
        else:
            P_dict_put(o, P_deep_copy(e, seen), P_deep_copy(P_dict_get(w, e, UNBOUND), seen))
        e = P_next(it)
    return o

def P_deep_seen(w: Int, o: Int, seen: Int) -> Int:
    at: Int = P_block(3)
    P_store(at, 0, w)
    P_store(at, 1, o)
    P_store(at, 2, P_load(seen, 0))
    return P_store(seen, 0, at)
'''


def _of_the_c_library(name) -> str:
    """The function of `math` that asks the C library's `name`, with the error
    the Python that builds the program has for what that has no answer to."""
    why, shown, pole = "math domain error", False, False
    for x in (-2.0, 2.0, math.inf):
        try:
            getattr(math, name)(x)
        except ValueError as e:
            said = str(e)
            shown = said.endswith(repr(x))
            why = said.removesuffix(repr(x)) if shown else said
            break
    for x in (-1.0, 0.0):
        try:
            getattr(math, name)(x)
        except ValueError:
            pole = True
        except ArithmeticError:
            pass
    whole = ""
    if name.startswith("log") and name != "log1p":       # it says less of an int
        try:
            getattr(math, name)(0)
        except ValueError as e:
            whole = f'''
    if P_is_whole(P_kind(w)) and P_whole_order(w, ZERO) <= 0:
        P_error("ValueError", "{e}")
    if P_is_big(w) and P_mag_bits(P_get(w, 3), P_get(w, 2)) > 1023:
        by: Int = P_mag_bits(P_get(w, 3), P_get(w, 2))
        m: Float64 = P_scaled(Float64(P_big_leading(w, by - 56)), -56)
        return P_float(external_call["{name}", Float64](m) + external_call["{name}", Float64](2.0) * Float64(by))'''
    return f'''
def P_math_{name}(w: Int) -> Int:{whole}
    x: Float64 = P_double(P_real_number(w))
    return P_math_result(x, external_call["{name}", Float64](x), "{why}", {shown}, {pole})
'''


_HASHED_TEXTS, _SPECIAL_TEXTS, _THROWN_TEXTS = map(_functions, (
    _HASHED, _SPECIAL, _THROWN.replace("{BASES}", '"%s\\n"' % "".join(
        f"\\n{name} {base if base != 'object' else ''}"
        for name, base in _EXCEPTION_BASES.items()))))
_TEXTS = {**_functions(_SOURCE.replace("{KIND_NAMES}", _KIND_NAMES)
                       + object_modules.RUNTIME + _NUMBERS
                       + _FORMAT + _TEXT + _LIST + _MODULES + PF.RUNTIME
                       + OI.RUNTIME
                       + python_numbers.RUNTIME + python_library.RUNTIME
                       + "".join(map(_of_the_c_library, PM.LIBM))),
          **_HASHED_TEXTS,
          **_SPECIAL_TEXTS, **_THROWN_TEXTS}
_WIDE_TEXTS, _BYTES_TEXTS = _functions(_WIDE), _functions(_BYTES)
#: What in the text of a program can give it a character outside ASCII: a
#: literal of it, `chr`, and a number that is formatted as one.
_MAKES_WIDE = re.compile(
    PREFIX + r"""(?:chr|literals|blob|to_bytes|str_encode|file_contents|working_directory|environment)\(|%[^a-zA-Z"]*c|["{:][^a-zA-Z"{}]*c["}]""")
#: The calls that make bytes, and what the others are where there is none.
_MAKES_BYTES = re.compile(PREFIX + r"(?:blob|to_bytes|int_to_bytes|int_from_bytes|str_encode|file_contents)\(")
_NOT_BYTES = {
    name: re.sub(r":\n.*", ":\n    return %s\n" % (
        "False" if "-> Bool:" in text else "0"), text, count=1, flags=re.S)
    for name, text in _BYTES_TEXTS.items()}
_ORDER_OF_TEXTS = dict.fromkeys([*_TEXTS, *_WIDE_TEXTS, *_BYTES_TEXTS])
NAMES = frozenset(_ORDER_OF_TEXTS)
#: What the functions of the other sections call for a dict or a set. A program
#: that makes neither has these instead, and none of the rest.
_NOT_HASHED = {
    name: re.sub(r":\n.*", ":\n    " + PREFIX
                 + 'die("a dict or set in a program that makes none")\n'
                 "    return %s\n" % ("False" if "-> Bool:" in text else "0"),
                 text, count=1, flags=re.S)
    for name, text in _HASHED_TEXTS.items()
    if name.startswith(PREFIX + "hashed_")}


#: And what they call for an instance, where no class has such a method.
_NOT_SPECIAL = {
    name: re.sub(r":\n.*", ":\n    return %s\n" % (
        "True" if "-> Bool:" in text else str(UNBOUND)), text, count=1,
        flags=re.S)
    for name, text in _SPECIAL_TEXTS.items()}


#: How a name is found where no class has several bases: `super()` finds what is
#: behind the class of the method, whatever the object is.
_ONE_BASE = _functions("""
def P_find_in_class(c: Int, slot: Int) -> Int:
    while c != 0:
        v: Int = P_get(c, slot)
        if v != UNBOUND:
            return v
        c = P_get(c, 2)
    return UNBOUND

def P_find_by_super(o: Int, slot: Int) -> Int:
    return P_find_in_class(P_get(P_get(o, 1), 2), slot)
""")


#: The arguments of an `OSError` are a tuple of two with the name of the file
#: behind them (`error_of_file`): `args` does not show it and `filename` does.
#: And what they call for exceptions, in a program that has none of its own.
_NOT_THROWN = {
    name: re.sub(r":\n.*", ":\n    return %s\n" % (
        PREFIX + "die_of(name, shown)" if name.endswith("throw_with")
        else "False" if "-> Bool:" in text else str(UNBOUND)), text, count=1,
        flags=re.S)
    for name, text in _THROWN_TEXTS.items()}


def source_of(text: str) -> tuple:
    """`(the text of every function here that the program `text` reaches, the
    `formal/number_words.py` ones both reach)`."""
    held, numbers, todo = {}, set(), [text]
    texts = _TEXTS
    if not _HASHED_TEXTS.keys() & set(re.findall(r"\b_fire_\w+", text)):
        texts = {**texts, **_NOT_HASHED}
    if PREFIX + "special_slot(" not in text:
        texts = {**texts, **_NOT_SPECIAL}
    if PREFIX + "class_of(" not in text:
        texts = {**texts, **_ONE_BASE}
    if PREFIX + "state() ->" not in text:
        texts = {**texts, **_NOT_THROWN}
    if _MAKES_WIDE.search(text):
        texts = {**texts, **_WIDE_TEXTS}
    texts = {**texts, **(_BYTES_TEXTS if _MAKES_BYTES.search(text)
                         else _NOT_BYTES)}
    while todo:
        for name in re.findall(r"\b_fire_\w+", todo.pop()):
            if name in texts and name not in held:
                held[name] = texts[name]
                todo.append(texts[name])
            elif name in NW.NAMES:
                numbers.add(name)
    out = "\n".join(held[n] for n in _ORDER_OF_TEXTS if n in held)
    if held.keys() & _WIDE_TEXTS.keys() and "{" in out:
        out = re.sub(r"\{([A-Z]+)\}",
                     lambda m: _unicode_tables()[m.group(1)], out)
    return out, numbers
