"""The words a number that may be a `float` is held in, and the calls on them.

A formal value is one 64-bit word whose kind the source states. A name that is
an `int` on one path and a `float` on another has no such kind, so its word says
which it is (`formal/true_division.py` decides which names those are):

  * a `float` is its double, unchanged;
  * anything else is a NaN whose payload is the value. Arithmetic makes one NaN,
    0x7FF8… or 0xFFF8…, and the words here are the ones above 0xFFF9…, which it
    never makes. As signed integers they are the negative numbers from `None` up.

        -1970324836974592   None
                     …591   0 or None, from code that holds the two as one word
                     …590   False
                     …589   True
        -1829587348619264+p the string at p
        -985162418487296+n  the int n, for |n| < 2**49
        -422212465065984+p  the int in the cell at p
        -281474976710656+p  the int in the cell at p, which was a float if the
                            float a library was handed as an int was one

So no integer loses precision here, and `print` knows what to write.

The functions are source in the dialect both backends compile. A caller hands
over the word, so an argument's kind is not checked against `w: Int`
(`model.takes_a_word`)."""

import re

import fire_compiler as F

from formal import model as M

PREFIX = "_fire_num_"
DIV = "_fire_int_truediv"
WORD = "_fire_float_word"
ORDER = "_fire_float_vs_int"

_CENTRE = -985162418487296
_NONE = -1970324836974592
_SMALL = 1 << 49

_SOURCE = '''\
def _fire_int_truediv(a: Int, b: Int) -> Float64:
    lim: Int = 9007199254740992
    if a <= lim and a >= -lim and b <= lim and b >= -lim:
        return Float64(a) / Float64(b)
    lowest: Int = -9223372036854775807 - 1
    if b == lowest:
        return Float64(a) / -9223372036854775808.0
    if b == 1:
        return Float64(a)
    if b == -1:
        return -Float64(a)
    scale: Float64 = 1.0
    n: Int = a
    if a == lowest:
        n = 4611686018427387904
        scale = 2.0
    elif a < 0:
        n = 0 - a
    d: Int = b
    if b < 0:
        d = 0 - b
    if d == 0:
        return Float64(n) / 0.0
    q: Int = n // d
    r: Int = n - q * d
    while q < 18014398509481984 and (q > 0 or r > 0):
        q = q + q
        if r >= d - r:
            q = q + 1
            r = r - (d - r)
        else:
            r = r + r
        scale = scale * 0.5
    if r > 0:
        q = q | 1
    if (a < 0) != (b < 0):
        return -(Float64(q) * scale)
    return Float64(q) * scale

def _fire_float_word(x: Float64) -> Float64:
    return x

def _fire_float_vs_int(x: Float64, n: Int) -> Float64:
    d: Float64 = Float64(n)
    if x != d:
        return x - d
    if d >= 9223372036854775808.0:
        return 1.0
    return Float64(Int(d) - n)

def _fire_num_word(x: Int) -> Int:
    return x

def _fire_num_stop(why: String) -> Int:
    external_call["write", Int](2, why, len(why))
    exit(1)
    return 0

def _fire_num_halt(why: String) -> Float64:
    _fire_num_stop(why)
    return 0.0

def _fire_num_new(n: Int64) -> UnsafePointer[Int64]:
    var cell: UnsafePointer[Int64] = malloc(8)
    if cell == 0:
        external_call["abort", Int]()
    cell[0] = n
    return cell

def _fire_num_held(cell: UnsafePointer[Int64]) -> Int64:
    return cell[0]

def _fire_num_cell(n: Int) -> Int:
    return _fire_num_word(_fire_num_new(n))

def _fire_num_none() -> Float64:
    return _fire_float_word(-1970324836974592)

def _fire_num_none_of(w: Int) -> Float64:
    return _fire_float_word(-1970324836974592)

def _fire_num_of_int(n: Int) -> Float64:
    if n < 562949953421312 and n > -562949953421312:
        return _fire_float_word(-985162418487296 + n)
    return _fire_float_word(-422212465065984 + _fire_num_cell(n))

def _fire_num_of_bool(n: Int) -> Float64:
    if n:
        return _fire_float_word(-1970324836974589)
    return _fire_float_word(-1970324836974590)

def _fire_num_of_int_or_none(n: Int) -> Float64:
    if n == 0:
        return _fire_float_word(-1970324836974591)
    return _fire_num_of_int(n)

def _fire_num_of_address_or_none(n: Int) -> Float64:
    if n == 0:
        return _fire_float_word(-1970324836974592)
    return _fire_num_of_int(n)

def _fire_num_of_either(n: Int) -> Float64:
    return _fire_float_word(-281474976710656 + _fire_num_cell(n))

def _fire_num_of_text(s: String) -> Float64:
    return _fire_float_word(-1829587348619264 + _fire_num_word(s))

def _fire_num_of_text_or_none(s: String) -> Float64:
    if _fire_num_word(s) == 0:
        return _fire_float_word(-1970324836974592)
    return _fire_num_of_text(s)

def _fire_num_of_float_or_none(w: Int) -> Float64:
    if w == 0:
        return _fire_float_word(-1970324836974592)
    return _fire_float_word(w)

def _fire_num_is_text(w: Int) -> Bool:
    return w >= -1829587348619264 and w < -1688849860263936

def _fire_num_text_word(w: Int) -> Int:
    return w - -1829587348619264

def _fire_num_text(w: String) -> String:
    return w

def _fire_num_has_text(s: String) -> Bool:
    return len(s) != 0

def _fire_num_is_int(w: Int) -> Bool:
    if w >= -1829587348619264 and w < -1688849860263936:
        return False
    return w < 0 and w > -1970324836974591

def _fire_num_either(w: Int) -> Float64:
    if _fire_num_is_int(w):
        return _fire_num_of_either(_fire_num_int(w))
    return _fire_float_word(w)

def _fire_num_is_bool(w: Int) -> Bool:
    return w == -1970324836974590 or w == -1970324836974589

def _fire_num_is_none(w: Int) -> Bool:
    return w == -1970324836974592 or w == -1970324836974591

def _fire_num_is_float(w: Int) -> Bool:
    return w >= 0 or w < -1970324836974592

def _fire_num_int(w: Int) -> Int:
    if w <= -1970324836974589:
        if w == -1970324836974589:
            return 1
        return 0
    if w < -422212465065984:
        return w - -985162418487296
    at: Int = w - -422212465065984
    if w >= -281474976710656:
        at = w - -281474976710656
    return _fire_num_held(_fire_num_word(at))

def _fire_num_to_float(w: Int) -> Float64:
    if _fire_num_is_float(w):
        return _fire_float_word(w)
    if w == -1970324836974592:
        _fire_num_stop("TypeError: None where a number is needed\\n")
    if _fire_num_is_text(w):
        _fire_num_stop("TypeError: a str where a number is needed\\n")
    return Float64(_fire_num_int(w))

def _fire_num_result(n: Int, a: Int, b: Int) -> Float64:
    if (a < 0 and a >= -281474976710656) or (b < 0 and b >= -281474976710656):
        return _fire_num_of_either(n)
    return _fire_num_of_int(n)

def _fire_num_add(a: Int, b: Int) -> Float64:
    if _fire_num_is_int(a) and _fire_num_is_int(b):
        return _fire_num_result(_fire_num_int(a) + _fire_num_int(b), a, b)
    return _fire_num_to_float(a) + _fire_num_to_float(b)

def _fire_num_sub(a: Int, b: Int) -> Float64:
    if _fire_num_is_int(a) and _fire_num_is_int(b):
        return _fire_num_result(_fire_num_int(a) - _fire_num_int(b), a, b)
    return _fire_num_to_float(a) - _fire_num_to_float(b)

def _fire_num_mul(a: Int, b: Int) -> Float64:
    if _fire_num_is_int(a) and _fire_num_is_int(b):
        return _fire_num_result(_fire_num_int(a) * _fire_num_int(b), a, b)
    return _fire_num_to_float(a) * _fire_num_to_float(b)

def _fire_num_div(a: Int, b: Int) -> Float64:
    if _fire_num_is_int(a) and _fire_num_is_int(b):
        return _fire_int_truediv(_fire_num_int(a), _fire_num_int(b))
    return _fire_num_to_float(a) / _fire_num_to_float(b)

def _fire_num_neg(a: Int) -> Float64:
    if _fire_num_is_int(a):
        return _fire_num_result(0 - _fire_num_int(a), a, a)
    return -_fire_num_to_float(a)

def _fire_num_fmod(a: Float64, b: Float64) -> Float64:
    if b == 0.0:
        _fire_num_stop("ZeroDivisionError: division by zero\\n")
    if a - a != 0.0 or b != b:
        return (a - a) + b
    r: Float64 = a
    if a < 0.0:
        r = -a
    y: Float64 = b
    if b < 0.0:
        y = -b
    while r >= y:
        t: Float64 = y
        while r - t >= t:
            t = t + t
        r = r - t
    if _fire_num_word(a) < 0:
        return -r
    return r

def _fire_num_zero_like(x: Float64) -> Float64:
    if _fire_num_word(x) < 0:
        return -0.0
    return 0.0

def _fire_num_float_mod(a: Float64, b: Float64) -> Float64:
    m: Float64 = _fire_num_fmod(a, b)
    if m == 0.0:
        return _fire_num_zero_like(b)
    if (b < 0.0) != (m < 0.0):
        return m + b
    return m

def _fire_num_float_floordiv(a: Float64, b: Float64) -> Float64:
    m: Float64 = _fire_num_fmod(a, b)
    q: Float64 = (a - m) / b
    if m != 0.0 and (b < 0.0) != (m < 0.0):
        q = q - 1.0
    if q == 0.0:
        return _fire_num_zero_like(a / b)
    if q >= 4503599627370496.0 or q <= -4503599627370496.0 or q != q:
        return q
    f: Float64 = Float64(Int(q))
    if f > q:
        f = f - 1.0
    if q - f > 0.5:
        f = f + 1.0
    if f == 0.0:
        return _fire_num_zero_like(q)
    return f

def _fire_num_floordiv(a: Int, b: Int) -> Float64:
    if _fire_num_is_int(a) and _fire_num_is_int(b):
        return _fire_num_result(_fire_num_int(a) // _fire_num_int(b), a, b)
    return _fire_num_float_floordiv(_fire_num_to_float(a), _fire_num_to_float(b))

def _fire_num_mod(a: Int, b: Int) -> Float64:
    if _fire_num_is_int(a) and _fire_num_is_int(b):
        return _fire_num_result(_fire_num_int(a) % _fire_num_int(b), a, b)
    return _fire_num_float_mod(_fire_num_to_float(a), _fire_num_to_float(b))

def _fire_num_rounded(a: Float64, b: Float64) -> Bool:
    p: Float64 = a * b
    if p == 0.0:
        return a != 0.0 and b != 0.0
    if p - p != 0.0 or (p < 1e-250 and p > -1e-250):
        return True
    if a > 1e150 or a < -1e150 or b > 1e150 or b < -1e150:
        return True
    c: Float64 = a * 134217729.0
    ah: Float64 = c - (c - a)
    al: Float64 = a - ah
    c = b * 134217729.0
    bh: Float64 = c - (c - b)
    bl: Float64 = b - bh
    e: Float64 = ((ah * bh - p) + ah * bl + al * bh) + al * bl
    return e != 0.0

def _fire_num_float_pow(x: Float64, y: Float64) -> Float64:
    if y == 0.0 or x == 1.0:
        return 1.0
    if y < 0.0 or y > 4096.0 or y != Float64(Int(y)):
        _fire_num_stop("this power of a float needs the C library's pow, which this path does not call\\n")
    r: Float64 = x
    n: Int = Int(y) - 1
    while n > 0:
        if _fire_num_rounded(r, x):
            _fire_num_stop("this power of a float is not exact, and this path does not round it as CPython's pow does\\n")
        r = r * x
        n = n - 1
    return r

def _fire_num_int_pow(a: Int, n: Int) -> Int:
    r: Int = 1
    while n > 0:
        r = r * a
        n = n - 1
    return r

def _fire_num_pow(a: Int, b: Int) -> Float64:
    if _fire_num_is_int(a) and _fire_num_is_int(b) and _fire_num_int(b) >= 0:
        return _fire_num_result(_fire_num_int_pow(_fire_num_int(a), _fire_num_int(b)), a, b)
    return _fire_num_float_pow(_fire_num_to_float(a), _fire_num_to_float(b))

def _fire_num_cmp(a: Int, b: Int) -> Float64:
    if _fire_num_is_int(a):
        if _fire_num_is_int(b):
            m: Int = _fire_num_int(a)
            n: Int = _fire_num_int(b)
            if m < n:
                return -1.0
            if m > n:
                return 1.0
            return 0.0
        return -_fire_float_vs_int(_fire_num_to_float(b), _fire_num_int(a))
    if _fire_num_is_int(b):
        return _fire_float_vs_int(_fire_num_to_float(a), _fire_num_int(b))
    x: Float64 = _fire_num_to_float(a)
    y: Float64 = _fire_num_to_float(b)
    if x < y:
        return -1.0
    if x > y:
        return 1.0
    if x == y:
        return 0.0
    return x + y

def _fire_num_eq(a: Int, b: Int) -> Bool:
    if _fire_num_is_none(a):
        return _fire_num_is_none(b)
    if _fire_num_is_none(b):
        return False
    if _fire_num_is_text(a) or _fire_num_is_text(b):
        if not _fire_num_is_text(a) or not _fire_num_is_text(b):
            return False
        return _fire_num_text(_fire_num_text_word(a)) == _fire_num_text(_fire_num_text_word(b))
    return _fire_num_cmp(a, b) == 0.0

def _fire_num_max(a: Int, b: Int) -> Float64:
    if _fire_num_cmp(b, a) > 0.0:
        return _fire_float_word(b)
    return _fire_float_word(a)

def _fire_num_min(a: Int, b: Int) -> Float64:
    if _fire_num_cmp(b, a) < 0.0:
        return _fire_float_word(b)
    return _fire_float_word(a)

def _fire_num_truth(w: Int) -> Bool:
    if _fire_num_is_float(w):
        return _fire_float_word(w) != 0.0
    if _fire_num_is_none(w):
        return False
    if _fire_num_is_text(w):
        return _fire_num_has_text(_fire_num_text_word(w))
    return _fire_num_int(w) != 0

def _fire_num_number(w: Int) -> Int:
    if _fire_num_is_text(w):
        _fire_num_stop("TypeError: a str where a number is needed\\n")
    return w

def _fire_num_to_int(w: Int) -> Int:
    _fire_num_number(w)
    if w == -1970324836974592:
        _fire_num_stop("TypeError: int() of None\\n")
    if _fire_num_is_float(w):
        return Int(_fire_float_word(w))
    return _fire_num_int(w)

def _fire_num_as_int(w: Int) -> Int:
    _fire_num_number(w)
    if _fire_num_is_float(w):
        _fire_num_stop("TypeError: a float where an integer is needed\\n")
    if _fire_num_is_none(w):
        return 0
    return _fire_num_int(w)

def _fire_num_not_an_int(w: Int, why: String) -> Int:
    _fire_num_stop(why)
    return 0

def _fire_num_is_whole(w: Int) -> Bool:
    if not _fire_num_is_float(w):
        return True
    x: Float64 = _fire_float_word(w)
    if x >= 9223372036854775808.0 or x < -9223372036854775808.0 or x != x:
        return False
    return x == Float64(Int(x))

def _fire_num_whole(w: Int) -> Int:
    if not _fire_num_is_whole(w):
        _fire_num_stop("a float that is not a whole number reached code that was compiled to take an integer\\n")
    if _fire_num_is_float(w):
        return Int(_fire_float_word(w))
    return _fire_num_as_int(w)

def _fire_num_case(w: Int, other: Int) -> Int:
    if _fire_num_is_none(w) or not _fire_num_is_whole(w):
        return other
    return _fire_num_whole(w)

def _fire_num_show(w: Int) -> Int:
    if w >= -281474976710656:
        _fire_num_stop("a number that is about to be printed went through a library that takes integers, so whether CPython prints it with `.0` is not known here\\n")
    return _fire_num_int(w)
'''

#: The searches, once for each container that can be walked. An equal key is one
#: key in Python whatever its kind, and the container's own lookup compares
#: words, so the key it is asked for is the one it already holds.
_SEARCH = '''\
def _fire_num_in_{K}(held: {T}, w: Int) -> Bool:
    for e in held:
        if _fire_num_eq(e, w):
            return True
    return False

def _fire_num_key_{K}(held: {T}, w: Int) -> Int:
    for e in held:
        if _fire_num_eq(e, w):
            return e
    return w

def _fire_num_raw_in_{K}(held: {T}, w: Int) -> Bool:
    if _fire_num_is_none(w):
        return False
    for e in held:
        if _fire_num_is_int(w):
            if e == _fire_num_int(w):
                return True
        elif _fire_float_vs_int(_fire_float_word(w), e) == 0.0:
            return True
    return False

def _fire_num_raw_key_{K}(held: {T}, w: Int) -> Int:
    if _fire_num_raw_in_{K}(held, w):
        return _fire_num_whole(w)
    k: Int = -9223372036854775807
    while k in held:
        k = k + 1
    return k
'''
SOURCE = _SOURCE + "".join(
    "\n" + _SEARCH.replace("{K}", k).replace("{T}", t)
    for k, t in (("list", "List[Int]"), ("dict", "Dict[Int, Int]"),
                 ("set", "Set[Int]")))

NAMES = frozenset(re.findall(r"^def (\w+)", SOURCE, re.M))
_PARSED: list = []


def _reached(names) -> set:
    """`names` and every helper they call."""
    if not _PARSED:
        _PARSED.append({fn.name: fn for fn in F.Parser(
            F.py_tokenize(SOURCE)).parse_module()})
    held, todo = set(), list(names)
    while todo:
        name = todo.pop()
        if name in held:
            continue
        held.add(name)
        todo += [n.name for n in M.iter_nodes(_PARSED[0][name].body)
                 if isinstance(n, F.IdentExpr) and n.name in NAMES]
    return held


def definitions(names) -> list:
    """Fresh definitions of `names` and of every helper they call."""
    import copy
    held = _reached(names)
    return [copy.deepcopy(_PARSED[0][n]) for n in _PARSED[0] if n in held]


def source_of(names) -> str:
    """The text of the same."""
    held = _reached(names)
    return "\n".join(part for part in re.split(r"\n(?=def )", SOURCE)
                     if re.match(r"def (\w+)", part).group(1) in held)


def small_word(n):
    """The word of a small int, a bool or None known here, or None."""
    if n is None:
        return _NONE
    if isinstance(n, bool):
        return _NONE + (3 if n else 2)
    return _CENTRE + n if abs(n) < _SMALL else None
