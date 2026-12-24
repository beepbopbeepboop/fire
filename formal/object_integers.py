"""Integers of any size for the words of `formal/object_runtime.py`.

An integer that fits 64 bits is a word or a cell, as before. One that does not
is an object: the kind 2, 1 for a negative one or 0, the number of its digits
and their address. A digit is 30 bits in a 32-bit cell, the lowest first, and
the highest is not 0. `P_big_word` gives back the short form whenever the value
has one, so that a value has one form: equality of two big ones is equality of
their digits, and none is equal to a short one.

`P_num` stops by name on a big one. What takes a number out of a word and is
not taught here about big ones cannot go on with a wrong one."""

RUNTIME = r'''
def P_big_digits(n: Int) -> UnsafePointer[UInt32]:
    var cell: UnsafePointer[UInt32] = malloc(n * 4 + 8)
    if cell == 0:
        P_die("MemoryError")
    return cell

def P_big_free(p: Int) -> Int:
    external_call["free", Int](p)
    return 0

def P_big_new(sign: Int, n: Int, p: Int) -> Int:
    w: Int = P_new(2, 3)
    P_set(w, 1, sign)
    P_set(w, 2, n)
    return P_set(w, 3, p)

def P_is_big(w: Int) -> Bool:
    return w >= OBJECT and w < OBJECT_END and P_get(w, 0) == 2

def P_is_small(w: Int) -> Bool:
    return w >= SMALLEST and w <= LARGEST

def P_big(w: Int) -> Int:
    if P_is_big(w):
        return w
    n: Int = P_num(w)
    p: Int = P_big_digits(3)
    sign: Int = 0
    more: Int = 0
    if n < 0:
        sign = 1
        n = -1 - n
        more = 1
    return P_big_trim(P_big_new(sign, P_mag_of_int(n, more, p), p))

def P_mag_of_int(n: Int, more: Int, p: UnsafePointer[UInt32]) -> Int:
    d: Int = (n & 1073741823) + more
    p[0] = d & 1073741823
    d = ((n >> 30) & 1073741823) + (d >> 30)
    p[1] = d & 1073741823
    p[2] = (n >> 60) + (d >> 30)
    return 3

def P_mag_trim(p: UnsafePointer[UInt32], n: Int) -> Int:
    while n > 0 and Int(p[n - 1]) == 0:
        n = n - 1
    return n

def P_big_trim(w: Int) -> Int:
    return P_set(w, 2, P_mag_trim(P_get(w, 3), P_get(w, 2)))

def P_mag_int(p: UnsafePointer[UInt32], n: Int) -> Int:
    v: Int = 0
    while n > 0:
        n = n - 1
        v = v * 1073741824 + Int(p[n])
    return v

def P_big_word(w: Int) -> Int:
    P_big_trim(w)
    n: Int = P_get(w, 2)
    p: Int = P_get(w, 3)
    if n > 3:
        return w
    if n < 3 or P_mag_int(p + 8, 1) < 8:
        v: Int = P_mag_int(p, n)
        P_big_free(p)
        if P_get(w, 1) == 1:
            v = 0 - v
        return P_int(v)
    if P_get(w, 1) == 1 and P_mag_int(p + 8, 1) == 8 and P_mag_int(p, 2) == 0:
        return P_int(-9223372036854775807 - 1)
    return w

def P_mag_order(p: UnsafePointer[UInt32], n: Int, q: UnsafePointer[UInt32], m: Int) -> Int:
    if n != m:
        return n - m
    while n > 0:
        n = n - 1
        if Int(p[n]) != Int(q[n]):
            return Int(p[n]) - Int(q[n])
    return 0

def P_mag_add(p: UnsafePointer[UInt32], n: Int, q: UnsafePointer[UInt32], m: Int, r: UnsafePointer[UInt32]) -> Int:
    i: Int = 0
    c: Int = 0
    while i < m:
        c = Int(p[i]) + Int(q[i]) + (c >> 30)
        r[i] = c & 1073741823
        i = i + 1
    while i < n:
        c = Int(p[i]) + (c >> 30)
        r[i] = c & 1073741823
        i = i + 1
    r[n] = c >> 30
    return n + 1

def P_mag_sub(p: UnsafePointer[UInt32], n: Int, q: UnsafePointer[UInt32], m: Int, r: UnsafePointer[UInt32]) -> Int:
    i: Int = 0
    c: Int = 0
    while i < m:
        c = Int(p[i]) - Int(q[i]) + (c >> 30)
        r[i] = c & 1073741823
        i = i + 1
    while i < n:
        c = Int(p[i]) + (c >> 30)
        r[i] = c & 1073741823
        i = i + 1
    return P_mag_trim(r, n)

def P_mag_scale(p: UnsafePointer[UInt32], n: Int, by: Int, add: Int, r: UnsafePointer[UInt32]) -> Int:
    i: Int = 0
    while i < n:
        add = Int(p[i]) * by + add
        r[i] = add & 1073741823
        add = add >> 30
        i = i + 1
    r[n] = add
    return n + 1

def P_mag_part(p: UnsafePointer[UInt32], n: Int, by: Int, r: UnsafePointer[UInt32]) -> Int:
    rest: Int = 0
    while n > 0:
        n = n - 1
        rest = rest * 1073741824 + Int(p[n])
        r[n] = rest // by
        rest = rest % by
    return rest

def P_mag_zero(p: UnsafePointer[UInt32], n: Int) -> Int:
    while n > 0:
        n = n - 1
        p[n] = 0
    return p

def P_mag_copy(p: UnsafePointer[UInt32], n: Int) -> Int:
    r: Int = P_big_digits(n + 1)
    external_call["memcpy", Int](r, p, n * 4)
    return r

def P_mag_row(p: UnsafePointer[UInt32], n: Int, by: Int, r: UnsafePointer[UInt32]) -> Int:
    i: Int = 0
    c: Int = 0
    while i < n:
        c = Int(p[i]) * by + Int(r[i]) + c
        r[i] = c & 1073741823
        c = c >> 30
        i = i + 1
    r[n] = c
    return 0

def P_mag_into(r: UnsafePointer[UInt32], q: UnsafePointer[UInt32], m: Int) -> Int:
    i: Int = 0
    c: Int = 0
    while i < m or c != 0:
        c = Int(r[i]) + c
        if i < m:
            c = c + Int(q[i])
        r[i] = c & 1073741823
        c = c >> 30
        i = i + 1
    return 0

def P_mag_times(p: Int, n: Int, q: Int, m: Int) -> Int:
    if n < m:
        return P_mag_times(q, m, p, n)
    r: Int = P_mag_zero(P_big_digits(n + m + 1), n + m + 1)
    i: Int = 0
    t: Int = 0
    if m < 40:
        while i < m:
            P_mag_row(p, n, P_mag_int(q + 4 * i, 1), r + 4 * i)
            i = i + 1
        return r
    if 2 * m <= n:
        while i < n:
            k: Int = m
            if n - i < m:
                k = n - i
            t = P_mag_times(p + 4 * i, k, q, m)
            P_mag_into(r + 4 * i, t, k + m)
            P_big_free(t)
            i = i + m
        return r
    k = n // 2
    low: Int = P_mag_times(p, k, q, k)
    high: Int = P_mag_times(p + 4 * k, n - k, q + 4 * k, m - k)
    external_call["memcpy", Int](r, low, 8 * k)
    external_call["memcpy", Int](r + 8 * k, high, 4 * (n + m - 2 * k))
    x: Int = P_big_digits(n - k + 1)
    y: Int = P_big_digits(n - k + 1)
    a: Int = P_mag_add(p + 4 * k, n - k, p, k, x)
    b: Int = 0
    if m - k >= k:
        b = P_mag_add(q + 4 * k, m - k, q, k, y)
    else:
        b = P_mag_add(q, k, q + 4 * k, m - k, y)
    t = P_mag_times(x, a, y, b)
    a = P_mag_sub(t, a + b, low, P_mag_trim(low, 2 * k), t)
    a = P_mag_sub(t, a, high, P_mag_trim(high, n + m - 2 * k), t)
    P_mag_into(r + 4 * k, t, a)
    P_big_free(low)
    P_big_free(high)
    P_big_free(x)
    P_big_free(y)
    P_big_free(t)
    return r

def P_mag_shift(p: UnsafePointer[UInt32], n: Int, by: Int, r: UnsafePointer[UInt32]) -> Int:
    whole: Int = by // 30
    by = by % 30
    P_mag_zero(r, whole)
    i: Int = 0
    c: Int = 0
    while i < n:
        c = (Int(p[i]) << by) + (c >> 30)
        r[i + whole] = c & 1073741823
        i = i + 1
    r[n + whole] = c >> 30
    return n + whole + 1

def P_mag_unshift(p: UnsafePointer[UInt32], n: Int, by: Int, r: UnsafePointer[UInt32]) -> Int:
    whole: Int = by // 30
    by = by % 30
    i: Int = whole
    while i < n:
        c: Int = Int(p[i])
        if i + 1 < n:
            c = c + Int(p[i + 1]) * 1073741824
        r[i - whole] = (c >> by) & 1073741823
        i = i + 1
    return P_mag_trim(r, n - whole)

def P_mag_take(u: UnsafePointer[UInt32], v: UnsafePointer[UInt32], m: Int, by: Int) -> Int:
    i: Int = 0
    c: Int = 0
    while i < m:
        c = Int(u[i]) - Int(v[i]) * by + c
        u[i] = c & 1073741823
        c = c >> 30
        i = i + 1
    c = Int(u[m]) + c
    u[m] = c & 1073741823
    return c

def P_mag_divide(u: UnsafePointer[UInt32], n: Int, v: UnsafePointer[UInt32], m: Int, q: UnsafePointer[UInt32]) -> Int:
    j: Int = n - m
    top: Int = Int(v[m - 1])
    next: Int = Int(v[m - 2])
    while j >= 0:
        held: Int = Int(u[j + m]) * 1073741824 + Int(u[j + m - 1])
        d: Int = held // top
        rest: Int = held - d * top
        while rest < 1073741824 and (d > 1073741823 or d * next > rest * 1073741824 + Int(u[j + m - 2])):
            d = d - 1
            rest = rest + top
        at: Int = P_mag_at(u, j)
        if P_mag_take(at, v, m, d) < 0:
            d = d - 1
            P_mag_take(at, v, m, -1)
        q[j] = d
        j = j - 1
    return 0

def P_mag_at(p: Int, i: Int) -> Int:
    return p + 4 * i

def P_bits_of(n: Int) -> Int:
    r: Int = 0
    while n > 65535:
        n = n >> 16
        r = r + 16
    while n > 0:
        n = n >> 1
        r = r + 1
    return r

def P_mag_bits(p: UnsafePointer[UInt32], n: Int) -> Int:
    if n == 0:
        return 0
    return 30 * (n - 1) + P_bits_of(Int(p[n - 1]))

def P_big_divide(a: Int, b: Int, which: Int) -> Int:
    n: Int = P_get(a, 2)
    m: Int = P_get(b, 2)
    p: Int = P_get(a, 3)
    v: Int = P_get(b, 3)
    signs: Int = P_get(a, 1) ^ P_get(b, 1)
    q: Int = P_big_digits(1)
    r: Int = 0
    long: Int = 0
    if P_mag_order(p, n, v, m) < 0:
        r = P_mag_copy(p, n)
        m = n
    elif m == 1:
        long = n
        q = P_big_digits(n + 1)
        r = P_big_digits(1)
        P_mag_scale(r, 0, 1, P_mag_part(p, n, P_mag_int(v, 1), q), r)
    else:
        long = n - m + 1
        by: Int = 30 - P_bits_of(P_mag_int(v + 4 * (m - 1), 1))
        q = P_big_digits(long + 1)
        r = P_big_digits(n + 1)
        P_mag_shift(p, n, by, r)
        t: Int = P_big_digits(m + 1)
        P_mag_shift(v, m, by, t)
        P_mag_divide(r, n, t, m, q)
        P_mag_unshift(r, m, by, r)
        P_big_free(t)
    m = P_mag_trim(r, m)
    if signs == 1 and m > 0:
        if which == 0:
            t = P_big_digits(long + 1)
            long = P_mag_scale(q, long, 1, 1, t)
            q = t
        else:
            t = P_big_digits(P_get(b, 2))
            m = P_mag_sub(v, P_get(b, 2), r, m, t)
            r = t
    if which == 0:
        return P_big_word(P_big_new(signs, long, q))
    return P_big_word(P_big_new(P_get(b, 1), m, r))

def P_big_sum(a: Int, b: Int, flip: Int) -> Int:
    n: Int = P_get(a, 2)
    m: Int = P_get(b, 2)
    p: Int = P_get(a, 3)
    q: Int = P_get(b, 3)
    s: Int = P_get(a, 1)
    t: Int = P_get(b, 1) ^ flip
    c: Int = P_mag_order(p, n, q, m)
    if c < 0:
        c = n
        n = m
        m = c
        c = p
        p = q
        q = c
        c = s
        s = t
        t = c
    r: Int = P_big_digits(n + 1)
    if s == t:
        n = P_mag_add(p, n, q, m, r)
    else:
        n = P_mag_sub(p, n, q, m, r)
    return P_big_word(P_big_new(s, n, r))

def P_whole_add(a: Int, b: Int) -> Int:
    if not P_is_big(a) and not P_is_big(b):
        x: Int = P_num(a)
        y: Int = P_num(b)
        if y >= 0 and x <= 9223372036854775807 - y or y < 0 and x >= -9223372036854775807 - 1 - y:
            return P_int(x + y)
    return P_big_sum(P_big(a), P_big(b), 0)

def P_whole_sub(a: Int, b: Int) -> Int:
    if not P_is_big(a) and not P_is_big(b):
        x: Int = P_num(a)
        y: Int = P_num(b)
        if y <= 0 and x <= 9223372036854775807 + y or y > 0 and x >= -9223372036854775807 - 1 + y:
            return P_int(x - y)
    return P_big_sum(P_big(a), P_big(b), 1)

def P_is_half(x: Int) -> Bool:
    return x < 2147483648 and x > -2147483648

def P_whole_mul(a: Int, b: Int) -> Int:
    if not P_is_big(a) and not P_is_big(b):
        x: Int = P_num(a)
        y: Int = P_num(b)
        if P_is_half(x) and P_is_half(y) or P_fits(x, y):
            return P_int(x * y)
    u: Int = P_big(a)
    v: Int = P_big(b)
    n: Int = P_get(u, 2)
    m: Int = P_get(v, 2)
    if n == 0 or m == 0:
        return ZERO
    return P_big_word(P_big_new(P_get(u, 1) ^ P_get(v, 1), n + m, P_mag_times(P_get(u, 3), n, P_get(v, 3), m)))

def P_fits(x: Int, y: Int) -> Bool:
    if x == 0 or y == 0:
        return True
    if x == -9223372036854775807 - 1 or y == -9223372036854775807 - 1:
        return x == 1 or y == 1
    if x < 0:
        x = 0 - x
    if y < 0:
        y = 0 - y
    return x <= 9223372036854775807 // y

def P_whole_div(a: Int, b: Int, which: Int) -> Int:
    if not P_is_big(a) and not P_is_big(b):
        y: Int = P_num(b)
        if y == -1:
            if which == 1:
                return ZERO
            return P_whole_sub(ZERO, a)
        if which == 1:
            return P_int(P_num(a) % y)
        return P_int(P_num(a) // y)
    return P_big_divide(P_big(a), P_big(b), which)

def P_whole_order(a: Int, b: Int) -> Int:
    if not P_is_big(a) and not P_is_big(b):
        x: Int = P_num(a)
        y: Int = P_num(b)
        if x < y:
            return -1
        if x > y:
            return 1
        return 0
    u: Int = P_big(a)
    v: Int = P_big(b)
    if P_get(u, 1) != P_get(v, 1):
        return P_get(v, 1) - P_get(u, 1)
    c: Int = P_mag_order(P_get(u, 3), P_get(u, 2), P_get(v, 3), P_get(v, 2))
    if P_get(u, 1) == 1:
        return 0 - c
    return c

def P_order(a: Int, b: Int) -> Float64:
    if not P_is_big(a) and not P_is_big(b):
        return _fire_num_cmp(a, b)
    if P_is_whole(P_kind(a)) and P_is_whole(P_kind(b)):
        return Float64(P_whole_order(a, b))
    if P_is_big(b):
        return -P_order(b, a)
    x: Float64 = _fire_float_word(b)
    if x - x != 0.0:
        return -x
    return Float64(P_whole_order(a, P_whole_word(x)))

def P_whole_word(x: Float64) -> Int:
    if P_size(x) < 9.2e18:
        return P_int(P_whole(x))
    w: Int = _fire_num_word(x)
    sign: Int = 0
    if x < 0.0:
        sign = 1
    r: Int = P_whole_lshift(P_int((w & 4503599627370495) + 4503599627370496), ((w >> 52) & 2047) - 1075)
    if sign == 1:
        return P_whole_sub(ZERO, r)
    return r

def P_whole_lshift(a: Int, n: Int) -> Int:
    if a == ZERO:
        return a
    if not P_is_big(a) and n < 62:
        x: Int = P_num(a)
        if x <= 9223372036854775807 >> n and x >= 0 - (9223372036854775807 >> n):
            return P_int(x << n)
    if n > 1099511627776:
        P_error("MemoryError", "")
    u: Int = P_big(a)
    r: Int = P_big_digits(P_get(u, 2) + n // 30 + 1)
    return P_big_word(P_big_new(P_get(u, 1), P_mag_shift(P_get(u, 3), P_get(u, 2), n, r), r))

def P_whole_rshift(a: Int, n: Int) -> Int:
    if not P_is_big(a):
        if n > 63:
            n = 63
        return P_int(P_num(a) >> n)
    if P_get(a, 1) == 1:
        return P_whole_not(P_whole_rshift(P_whole_not(a), n))
    if n >= 30 * P_get(a, 2):
        return ZERO
    r: Int = P_big_digits(P_get(a, 2) + 1)
    return P_big_word(P_big_new(0, P_mag_unshift(P_get(a, 3), P_get(a, 2), n, r), r))

def P_whole_not(a: Int) -> Int:
    return P_whole_sub(P_int(-1), a)

def P_shift_count(b: Int) -> Int:
    if P_is_big(b):
        if P_get(b, 1) == 0:
            return 9223372036854775807
        return -1
    return P_num(b)

def P_mag_twos(p: UnsafePointer[UInt32], n: Int, sign: Int, r: UnsafePointer[UInt32], m: Int) -> Int:
    i: Int = 0
    c: Int = sign
    while i < m:
        d: Int = 0
        if i < n:
            d = Int(p[i])
        if sign == 1:
            d = (1073741823 - d) + c
            c = d >> 30
            d = d & 1073741823
        r[i] = d
        i = i + 1
    return r

def P_mag_bitwise(op: Int, p: UnsafePointer[UInt32], q: UnsafePointer[UInt32], n: Int) -> Int:
    i: Int = 0
    while i < n:
        if op == 0:
            p[i] = Int(p[i]) & Int(q[i])
        elif op == 1:
            p[i] = Int(p[i]) | Int(q[i])
        else:
            p[i] = Int(p[i]) ^ Int(q[i])
        i = i + 1
    return Int(p[n - 1]) >> 29

def P_whole_bits(op: Int, a: Int, b: Int) -> Int:
    u: Int = P_big(a)
    v: Int = P_big(b)
    n: Int = P_get(u, 2)
    if P_get(v, 2) > n:
        n = P_get(v, 2)
    n = n + 1
    p: Int = P_mag_twos(P_get(u, 3), P_get(u, 2), P_get(u, 1), P_big_digits(n), n)
    q: Int = P_mag_twos(P_get(v, 3), P_get(v, 2), P_get(v, 1), P_big_digits(n), n)
    sign: Int = P_mag_bitwise(op, p, q, n)
    P_big_free(q)
    return P_big_word(P_big_new(sign, n, P_mag_twos(p, n, sign, p, n)))

def P_whole_pow(a: Int, b: Int) -> Int:
    if a == ZERO + 1 or a == TRUE or P_shift_count(b) == 0:
        return ZERO + 1
    if not P_truth(a):
        return ZERO
    if P_is_big(b):
        if a != ZERO - 1:
            P_error("MemoryError", "")
        b = P_int(P_mag_int(P_get(b, 3), 1) & 1)
    n: Int = P_num(b)
    if a == ZERO - 1:
        return P_int(1 - 2 * (n & 1))
    if a == ZERO + 2:
        return P_whole_lshift(ZERO + 1, n)
    r: Int = ZERO + 1
    while True:
        if n & 1:
            r = P_whole_mul(r, a)
        n = n >> 1
        if n == 0:
            return r
        a = P_whole_mul(a, a)

def P_whole_pow_mod(a: Int, b: Int, m: Int) -> Int:
    r: Int = P_whole_div(ZERO + 1, m, 1)
    if P_whole_order(b, ZERO) < 0:
        a = P_whole_inverse(a, m)
        b = P_whole_sub(ZERO, b)
    a = P_whole_div(a, m, 1)
    e: Int = P_big(b)
    n: Int = P_mag_bits(P_get(e, 3), P_get(e, 2))
    i: Int = 0
    while i < n:
        if P_mag_int(P_get(e, 3) + 4 * (i // 30), 1) >> i % 30 & 1:
            r = P_whole_div(P_whole_mul(r, a), m, 1)
        i = i + 1
        if i < n:
            a = P_whole_div(P_whole_mul(a, a), m, 1)
    return r

def P_whole_inverse(a: Int, m: Int) -> Int:
    n: Int = P_whole_abs(m)
    x: Int = ZERO + 1
    y: Int = ZERO
    b: Int = n
    a = P_whole_div(a, n, 1)
    while b != ZERO:
        q: Int = P_whole_div(a, b, 0)
        t: Int = P_whole_sub(a, P_whole_mul(q, b))
        a = b
        b = t
        t = P_whole_sub(x, P_whole_mul(q, y))
        x = y
        y = t
    if a != ZERO + 1:
        P_error("ValueError", "base is not invertible for the given modulus")
    return x

def P_whole_abs(a: Int) -> Int:
    if P_whole_order(a, ZERO) < 0:
        return P_whole_sub(ZERO, a)
    if a == TRUE or a == FALSE:
        return P_int(P_num(a))
    return a

def P_scaled(x: Float64, by: Int) -> Float64:
    while by < -1000:
        x = x * external_call["pow", Float64](2.0, -900.0)
        by = by + 900
    return x * external_call["pow", Float64](2.0, Float64(by))

def P_big_leading(w: Int, by: Int) -> Int:
    p: Int = P_get(w, 3)
    n: Int = P_get(w, 2)
    r: Int = P_big_digits(n + 1)
    m: Int = P_mag_unshift(p, n, by, r)
    v: Int = P_mag_int(r, m)
    P_big_free(r)
    if P_mag_low(p, by):
        return v | 1
    return v

def P_mag_low(p: UnsafePointer[UInt32], by: Int) -> Bool:
    i: Int = 0
    while by >= 30:
        if Int(p[i]) != 0:
            return True
        i = i + 1
        by = by - 30
    return by > 0 and Int(p[i]) & ((1 << by) - 1) != 0

def P_big_double(w: Int) -> Float64:
    by: Int = P_mag_bits(P_get(w, 3), P_get(w, 2)) - 56
    x: Float64 = P_too_large()
    if by <= 968:
        x = P_scaled(Float64(P_big_leading(w, by)), by)
    if x - x != 0.0:
        P_error("OverflowError", "int too large to convert to float")
    if P_get(w, 1) == 1:
        return -x
    return x

def P_too_large() -> Float64:
    return 1e308 * 10.0

def P_whole_truediv(a: Int, b: Int) -> Float64:
    if not P_is_big(a) and not P_is_big(b):
        return _fire_int_truediv(P_num(a), P_num(b))
    u: Int = P_big(a)
    v: Int = P_big(b)
    if P_get(u, 2) == 0:
        if P_get(v, 1) == 1:
            return -0.0
        return 0.0
    signs: Int = P_get(u, 1) ^ P_get(v, 1)
    apart: Int = P_mag_bits(P_get(u, 3), P_get(u, 2)) - P_mag_bits(P_get(v, 3), P_get(v, 2))
    x: Float64 = P_too_large()
    if apart < -1100:
        x = 0.0
    elif apart <= 1024:
        by: Int = apart
        if by < -1021:
            by = -1021
        by = by - 55
        x = P_scaled(P_quotient(P_whole_abs(a), P_whole_abs(b), by), by)
    if x - x != 0.0:
        P_error("OverflowError", "integer division result too large for a float")
    if signs == 1:
        return -x
    return x

def P_quotient(a: Int, b: Int, by: Int) -> Float64:
    if by < 0:
        a = P_whole_lshift(a, 0 - by)
    else:
        b = P_whole_lshift(b, by)
    q: Int = P_whole_div(a, b, 0)
    n: Int = P_num(q)
    if P_whole_div(a, b, 1) != ZERO:
        n = n | 1
    if by == -1076 and n < 36028797018963968:
        # What is below the smallest float is rounded here, once.
        low: Int = n & 3
        n = n >> 2
        if low == 3 or low == 2 and n & 1 == 1:
            n = n + 1
        return Float64(n) * 4.0
    return Float64(n)

def P_big_hash(w: Int) -> Int:
    p: Int = P_get(w, 3)
    n: Int = P_get(w, 2)
    h: Int = 0
    while n > 0:
        n = n - 1
        h = ((h & 2147483647) << 30) + (h >> 31) + P_mag_int(p + 4 * n, 1)
        if h >= 2305843009213693951:
            h = h - 2305843009213693951
    if P_get(w, 1) == 1:
        h = 0 - h
        if h == -1:
            return -2
    return h

def P_too_many_digits(n: Int) -> Int:
    if n < 0:
        return P_error("ValueError", "Exceeds the limit (4300 digits) for integer string conversion; use sys.set_int_max_str_digits() to increase the limit")
    t: Int = P_builder()
    P_puts(t, _fire_num_word("Exceeds the limit (4300 digits) for integer string conversion: value has "))
    P_puts(t, P_int_text(n))
    P_puts(t, _fire_num_word(" digits; use sys.set_int_max_str_digits() to increase the limit"))
    return P_raise(_fire_num_word("ValueError"), P_built(t))

def P_big_decimal(w: Int) -> Int:
    n: Int = P_get(w, 2)
    if n > 477:
        P_too_many_digits(-1)
    r: Int = P_big_digits(n + 20)
    m: Int = 0
    while n > 0:
        n = n - 1
        m = P_mag_thousands(r, m, P_mag_int(P_get(w, 3) + 4 * n, 1))
    t: Int = P_builder()
    P_puts(t, P_int_text(P_mag_int(r + 4 * (m - 1), 1)))
    while m > 1:
        m = m - 1
        P_put_nine(t, P_mag_int(r + 4 * (m - 1), 1))
    P_big_free(r)
    if P_load(t, 1) > 4300:
        P_too_many_digits(-1)
    return P_built(t)

def P_put_nine(t: Int, v: Int) -> Int:
    at: Int = P_room(t, 9)
    i: Int = 8
    while i >= 0:
        P_set_byte(P_load(t, 0), at + i, 48 + v % 10)
        v = v // 10
        i = i - 1
    return 0

def P_mag_thousands(r: UnsafePointer[UInt32], m: Int, c: Int) -> Int:
    i: Int = 0
    while i < m:
        c = Int(r[i]) * 1073741824 + c
        r[i] = c % 1000000000
        c = c // 1000000000
        i = i + 1
    while c > 0:
        r[m] = c % 1000000000
        c = c // 1000000000
        m = m + 1
    return m

def P_big_radix(w: Int, by: Int) -> Int:
    p: Int = P_get(w, 3)
    bits: Int = P_mag_bits(p, P_get(w, 2))
    at: Int = (bits + by - 1) // by
    t: Int = P_set_byte(P_bytes(at + 1), at, 0)
    i: Int = 0
    held: Int = 0
    have: Int = 0
    while at > 0:
        if have < by and i < P_get(w, 2):
            held = held + (P_mag_int(p + 4 * i, 1) << have)
            have = have + 30
            i = i + 1
        d: Int = held & ((1 << by) - 1)
        held = held >> by
        have = have - by
        at = at - 1
        if d > 9:
            d = d + 39
        P_set_byte(t, at, 48 + d)
    return t

def P_whole_digits(w: Int, base: Int) -> Int:
    if not P_is_big(w):
        return P_digits(P_num(w), base)
    if base == 10:
        return P_big_decimal(w)
    return P_big_radix(w, P_bits_of(base) - 1)

def P_whole_text(w: Int) -> Int:
    if not P_is_big(w):
        return P_int_text(P_num(w))
    if P_get(w, 1) == 1:
        return P_cat(_fire_num_word("-"), P_big_decimal(w))
    return P_big_decimal(w)

def P_big_parsed(s: Int, i: Int, base: Int, negative: Bool) -> Int:
    n: Int = P_length(s) - i
    if base & (base - 1) != 0:
        k: Int = 0
        at: Int = i
        while P_byte(s, at) == 95 or P_digit_value(P_byte(s, at)) < base:
            if P_byte(s, at) != 95:
                k = k + 1
            at = at + 1
        if k > 4300:
            P_too_many_digits(k)
    r: Int = P_big_digits(n * 6 // 30 + 3)
    m: Int = 0
    part: Int = 0
    scale: Int = 1
    wants: Bool = True
    while P_byte(s, i) != 0:
        d: Int = P_digit_value(P_byte(s, i))
        if P_byte(s, i) == 95 and not wants:
            wants = True
        elif d < base:
            part = part * base + d
            scale = scale * base
            wants = False
        else:
            return UNBOUND
        i = i + 1
        if scale > 16777216 or P_byte(s, i) == 0:
            m = P_mag_trim(r, P_mag_scale(r, m, scale, part, r))
            part = 0
            scale = 1
    if wants:
        return UNBOUND
    if negative:
        return P_big_word(P_big_new(1, m, r))
    return P_big_word(P_big_new(0, m, r))

def P_whole_round(w: Int, places: Int) -> Int:
    if places > 20 and (not P_is_big(w) or places // 10 > P_get(w, 2)):
        return ZERO
    by: Int = P_whole_pow(ZERO + 10, P_int(places))
    r: Int = P_whole_div(w, by, 1)
    low: Int = P_whole_sub(w, r)
    c: Int = P_whole_order(P_whole_add(r, r), by)
    if c > 0 or c == 0 and P_whole_div(P_whole_div(w, by, 0), ZERO + 2, 1) != ZERO:
        return P_whole_add(low, by)
    return low

def P_bit_count(w: Int) -> Int:
    u: Int = P_big(w)
    i: Int = 0
    r: Int = 0
    while i < P_get(u, 2):
        d: Int = P_mag_int(P_get(u, 3) + 4 * i, 1)
        while d > 0:
            r = r + (d & 1)
            d = d >> 1
        i = i + 1
    return P_int(r)

def P_is_little(order: Int) -> Bool:
    if P_kind(order) != 4:
        P_wrong(_fire_num_word("to_bytes() argument 'byteorder' must be str, not "), order, _fire_num_word(""), UNBOUND, _fire_num_word(""))
    if P_same_text(P_text(order), _fire_num_word("little")):
        return True
    if not P_same_text(P_text(order), _fire_num_word("big")):
        P_error("ValueError", "byteorder must be either 'little' or 'big'")
    return False

def P_int_to_bytes(w: Int, length: Int, order: Int, signed: Int) -> Int:
    n: Int = P_index_of(length)
    if n < 0:
        P_error("ValueError", "length argument must be non-negative")
    little: Bool = P_is_little(order)
    u: Int = P_big(w)
    if P_get(u, 1) == 1 and not P_truth(signed):
        P_error("OverflowError", "can't convert negative int to unsigned")
    limit: Int = P_whole_lshift(ZERO + 1, 8 * n)
    if P_truth(signed):
        half: Int = P_whole_rshift(limit, 1)
        if n == 0:
            half = ZERO + 1
        if P_get(u, 1) == 1 and (n == 0 and w != ZERO - 1 or P_whole_order(P_whole_add(w, half), ZERO) < 0) or P_get(u, 1) == 0 and n > 0 and P_whole_order(w, half) >= 0:
            P_error("OverflowError", "int too big to convert")
    if P_get(u, 1) == 0 and P_whole_order(w, limit) >= 0:
        P_error("OverflowError", "int too big to convert")
    if P_get(u, 1) == 1:
        u = P_big(P_whole_add(w, limit))
    v: Int = P_bytes_new(n)
    i: Int = 0
    at: Int = 0
    held: Int = 0
    have: Int = 0
    while i < n:
        if have < 8:
            if at < P_get(u, 2):
                held = held + (P_mag_int(P_get(u, 3) + 4 * at, 1) << have)
                at = at + 1
            have = have + 30
        if little:
            P_set_byte(P_get(v, 2), i, held & 255)
        else:
            P_set_byte(P_get(v, 2), n - 1 - i, held & 255)
        held = held >> 8
        have = have - 8
        i = i + 1
    return v

def P_number_part(w: Int, k: Int, name: String) -> Int:
    if P_among(name, " real ") or k < 3 and P_among(name, " numerator "):
        return P_pos(w)
    if P_among(name, " imag "):
        if k == 3:
            return P_float(0.0)
        return ZERO
    if k < 3 and P_among(name, " denominator "):
        return ZERO + 1
    return UNBOUND

def P_int_from_bytes(o: Int, given: Int, order: Int, signed: Int) -> Int:
    if P_kind(o) == 12 and P_get(o, 1) != 2:
        P_no_method(o, "from_bytes")
    little: Bool = P_is_little(order)
    if P_kind(given) == 4:
        P_error("TypeError", "cannot convert 'str' object to bytes")
    v: Int = P_to_bytes(given)
    n: Int = P_get(v, 1)
    r: Int = P_big_digits(n * 8 // 30 + 2)
    at: Int = 0
    held: Int = 0
    have: Int = 0
    i: Int = 0
    b: Int = 0
    while i < n:
        if little:
            b = P_byte(P_get(v, 2), i)
        else:
            b = P_byte(P_get(v, 2), n - 1 - i)
        held = held + (b << have)
        have = have + 8
        if have >= 30:
            P_mag_zero(r + 4 * at, 1)
            P_mag_scale(r, 0, 1, held & 1073741823, r + 4 * at)
            at = at + 1
            held = held >> 30
            have = have - 30
        i = i + 1
    P_mag_scale(r, 0, 1, held, r + 4 * at)
    w: Int = P_big_word(P_big_new(0, at + 1, r))
    if P_truth(signed) and b > 127:
        return P_whole_sub(w, P_whole_lshift(ZERO + 1, 8 * n))
    return w

def P_wide_range(start: Int, stop: Int, step: Int) -> Int:
    n: Int = ZERO
    if P_whole_order(step, ZERO) > 0:
        if P_whole_order(start, stop) < 0:
            n = P_whole_add(P_whole_div(P_whole_sub(P_whole_sub(stop, start), ZERO + 1), step, 0), ZERO + 1)
    elif P_whole_order(start, stop) > 0:
        n = P_whole_add(P_whole_div(P_whole_sub(P_whole_sub(start, stop), ZERO + 1), P_whole_sub(ZERO, step), 0), ZERO + 1)
    r: Int = P_new(13, 4)
    P_set(r, 1, 0)
    P_set(r, 2, 4611686018427387904)
    if P_whole_order(n, P_int(4611686018427387904)) < 0:
        P_set(r, 2, P_num(n))
    P_set(r, 3, 1)
    return P_set(r, 4, P_push(P_push(P_push(P_push(P_seq(6, 4), start), stop), step), n))

def P_range_word(r: Int, i: Int) -> Int:
    t: Int = P_get(r, 4)
    if t != 0:
        return P_item(t, i)
    if i == 3:
        return P_int(P_range_len(r))
    return P_int(P_get(r, i + 1))

def P_range_size(r: Int) -> Int:
    if P_get(r, 4) != 0 and P_whole_order(P_range_word(r, 3), P_int(9223372036854775807)) > 0:
        P_error("OverflowError", "Python int too large to convert to C ssize_t")
    return P_num(P_range_word(r, 3))

def P_range_element(r: Int, i: Int) -> Int:
    return P_whole_add(P_range_word(r, 0), P_whole_mul(i, P_range_word(r, 2)))

def P_wide_at(r: Int, i: Int) -> Int:
    i = P_index_word(i)
    if not P_is_whole(P_kind(i)):
        P_place(r, i, 1, _fire_num_word(""))
    if P_whole_order(i, ZERO) < 0:
        i = P_whole_add(i, P_range_word(r, 3))
    if P_whole_order(i, ZERO) < 0 or P_whole_order(i, P_range_word(r, 3)) >= 0:
        P_error("IndexError", "range object index out of range")
    return P_range_element(r, i)

def P_wide_in(e: Int, r: Int) -> Bool:
    if P_range_word(r, 3) == ZERO:
        return False
    apart: Int = P_whole_sub(e, P_range_word(r, 0))
    if P_whole_div(apart, P_range_word(r, 2), 1) != ZERO:
        return False
    i: Int = P_whole_div(apart, P_range_word(r, 2), 0)
    return P_whole_order(i, ZERO) >= 0 and P_whole_order(i, P_range_word(r, 3)) < 0

def P_wide_equal(a: Int, b: Int) -> Bool:
    n: Int = P_range_word(a, 3)
    if not P_equal(n, P_range_word(b, 3)):
        return False
    if n == ZERO:
        return True
    return P_equal(P_range_word(a, 0), P_range_word(b, 0)) and (n == ZERO + 1 or P_equal(P_range_word(a, 2), P_range_word(b, 2)))

def P_wide_next(it: Int) -> Int:
    n: Int = P_get(it, 3)
    if n <= 0:
        return STOP
    P_set(it, 3, n - 1)
    a: Int = P_get(it, 2)
    P_set(it, 2, P_whole_add(a, P_get(it, 4)))
    return a

def P_float_ratio(w: Int) -> Int:
    x: Float64 = _fire_float_word(w)
    if x != x:
        P_error("ValueError", "cannot convert NaN to integer ratio")
    if x - x != 0.0:
        P_error("OverflowError", "cannot convert Infinity to integer ratio")
    e: Int = 0
    while x != P_floor_of(x):
        x = x * 2.0
        e = e + 1
    return P_push(P_push(P_seq(6, 2), P_whole_word(x)), P_whole_lshift(ZERO + 1, e))

def P_floor_of(x: Float64) -> Float64:
    if P_size(x) >= 4503599627370496.0:
        return x
    return Float64(Int(x))

def P_int_ratio(w: Int) -> Int:
    return P_push(P_push(P_seq(6, 2), P_pos(w)), ZERO + 1)

'''
