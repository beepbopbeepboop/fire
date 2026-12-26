"""More of `math`, and `random`, for a program in object words.

Both are the Python of `formal/python_modules.py`, whose text this is a part of.
The sums are CPython's own (`mathmodule.c`): what they say in the last digit
depends on the order they are done in. `random` is its generator (MT19937) from
a seed that is an integer. There is no other seed here: a program that never
gives one is declined, and one that asks for a number first is stopped."""

import random as _random

MATH = """
def modf(x):
    x = _double(x)
    if x - x != 0.0:
        return (copysign(0.0, x), x) if x == x else (x, x)
    whole = float(trunc(x)) if abs(x) < 9007199254740992.0 else x
    return copysign(x - whole, x), copysign(whole, x)
def frexp(x):
    x = _double(x)
    if x == 0.0 or x - x != 0.0:
        return x, 0
    k, m = 0, x
    while abs(m) >= 4294967296.0:
        k, m = k + 32, m / 4294967296.0
    while abs(m) >= 1.0:
        k, m = k + 1, m / 2.0
    while abs(m) < 0.0000000001:
        k, m = k - 32, m * 4294967296.0
    while abs(m) < 0.5:
        k, m = k - 1, m * 2.0
    return m, k
def ldexp(x, i):
    if not isinstance(i, int):
        raise TypeError("Expected an int as second argument to ldexp.")
    x = _double(x)
    if x == 0.0 or x - x != 0.0:
        return x
    if i > 2200:
        raise OverflowError("math range error")
    out = _scaled(x, max(i, -2300))
    if out - out != 0.0:
        raise OverflowError("math range error")
    return out
def fmax(x, y):
    x, y = _double(x), _double(y)
    if x != x or y != y:
        return y if x != x else x
    return x if x > y or x == y and not signbit(x) else y
def fmin(x, y):
    x, y = _double(x), _double(y)
    if x != x or y != y:
        return y if x != x else x
    return x if x < y or x == y and signbit(x) else y
def signbit(x):
    return copysign(1.0, _double(x)) < 0.0
def fsum(seq):
    partials, special, inf_sum = [], 0.0, 0.0
    for x in seq:
        x = _double(x)
        given, i = x, 0
        for y in partials:
            if abs(x) < abs(y):
                x, y = y, x
            hi = x + y
            lo = y - (hi - x)
            if lo:
                partials[i] = lo
                i = i + 1
            x = hi
        partials = partials[:i]
        if x != 0.0:
            if x - x != 0.0:
                if given - given == 0.0:
                    raise OverflowError("intermediate overflow in fsum")
                if given == given:
                    inf_sum = inf_sum + given
                special = special + given
                partials = []
            else:
                partials.append(x)
    if special != 0.0:
        if inf_sum != inf_sum:
            raise ValueError("-inf + inf in fsum")
        return special
    n, hi = len(partials), 0.0
    if n > 0:
        n = n - 1
        hi, lo = partials[n], 0.0
        while n > 0:
            x = hi
            n = n - 1
            y = partials[n]
            hi = x + y
            lo = y - (hi - x)
            if lo != 0.0:
                break
        if n > 0 and (lo < 0.0 and partials[n - 1] < 0.0 or lo > 0.0 and partials[n - 1] > 0.0):
            y = lo * 2.0
            x = hi + y
            if y == x - hi:
                hi = x
    return hi
def _norm(vec):
    largest = 0.0
    for x in vec:
        if x > largest:
            largest = x
    if largest == inf:
        return largest
    for x in vec:
        if x != x:
            return nan
    if largest == 0.0 or len(vec) <= 1:
        return largest
    max_e = frexp(largest)[1]
    if max_e < -1023:
        return 2.2250738585072014e-308 * _norm([x / 2.2250738585072014e-308 for x in vec])
    csum, frac1, frac2 = 1.0, 0.0, 0.0
    for x in vec:
        x = _scaled(x, -max_e)
        hi = x * x
        lo = fma(x, x, -hi)
        total = csum + hi
        frac1, frac2, csum = frac1 + lo, frac2 + (hi - (total - csum)), total
    h = sqrt(csum - 1.0 + (frac1 + frac2))
    hi = -h * h
    lo = fma(-h, h, -hi)
    total = csum + hi
    frac1, frac2, csum = frac1 + lo, frac2 + (hi - (total - csum)), total
    h = h + (csum - 1.0 + (frac1 + frac2)) / (2.0 * h)
    return _scaled(h, max_e)
def hypot(*coordinates):
    return _norm([abs(_double(x)) for x in coordinates])
def dist(p, q):
    p, q = [_double(x) for x in p], [_double(x) for x in q]
    if len(p) != len(q):
        raise ValueError("both points must have the same number of dimensions")
    return _norm([abs(a - b) for a, b in zip(p, q)])
def ulp(x):
    x = abs(_double(x))
    if x - x != 0.0:
        return x
    after = nextafter(x, inf)
    return x - nextafter(x, -inf) if after == inf else after - x
"""

RANDOM = """
class Random:
    def __init__(self, x=None):
        self._state = None
        self.gauss_next = None
        if x is not None:
            self.seed(x)
    def seed(self, a=None):
        if type(a) is not int:
            _stop("random.seed of anything but an integer is not lowered on this path")
        key, a = [], abs(a)
        while a or not key:
            key.append(a & 0xffffffff)
            a = a >> 32
        mt = [19650218]
        for i in range(1, 624):
            mt.append((1812433253 * (mt[i - 1] ^ (mt[i - 1] >> 30)) + i) & 0xffffffff)
        i, j = 1, 0
        for k in range(624):
            mt[i] = ((mt[i] ^ ((mt[i - 1] ^ (mt[i - 1] >> 30)) * 1664525)) + key[j] + j) & 0xffffffff
            i, j = i + 1, j + 1
            if i >= 624:
                mt[0] = mt[623]
                i = 1
            if j >= len(key):
                j = 0
        for k in range(623):
            mt[i] = ((mt[i] ^ ((mt[i - 1] ^ (mt[i - 1] >> 30)) * 1566083941)) - i) & 0xffffffff
            i = i + 1
            if i >= 624:
                mt[0] = mt[623]
                i = 1
        mt[0] = 0x80000000
        self._state = mt
        self._at = 624
        self.gauss_next = None
    def _word(self):
        mt = self._state
        if mt is None:
            _stop("a random number without a seed is not lowered on this path")
        if self._at == 624:
            for k in range(624):
                y = (mt[k] & 0x80000000) | (mt[(k + 1) % 624] & 0x7fffffff)
                mt[k] = mt[(k + 397) % 624] ^ (y >> 1) ^ (0x9908b0df if y & 1 else 0)
            self._at = 0
        y = mt[self._at]
        self._at += 1
        y = y ^ (y >> 11)
        y = y ^ ((y << 7) & 0x9d2c5680)
        y = y ^ ((y << 15) & 0xefc60000)
        return y ^ (y >> 18)
    def random(self):
        a = self._word() >> 5
        return (a * 67108864.0 + (self._word() >> 6)) * (1.0 / 9007199254740992.0)
    def getrandbits(self, k):
        if k < 0:
            raise ValueError("number of bits must be non-negative")
        if k > 62:
            _stop("a random number past 62 bits is not lowered on this path")
        out, at = 0, 0
        while k > 0:
            word = self._word()
            out = out | ((word >> (32 - k) if k < 32 else word) << at)
            k, at = k - 32, at + 32
        return out
    def _randbelow(self, n):
        k = n.bit_length()
        r = self.getrandbits(k)
        while r >= n:
            r = self.getrandbits(k)
        return r
    def randrange(self, start, stop=None, step=1):
        istart = _index(start)
        if stop is None:
            if step != 1:
                raise TypeError("Missing a non-None stop argument")
            if istart > 0:
                return self._randbelow(istart)
            raise ValueError("empty range for randrange()")
        width, istep = _index(stop) - istart, _index(step)
        if istep == 1:
            if width > 0:
                return istart + self._randbelow(width)
            raise ValueError(f"empty range in randrange({start}, {stop})")
        if istep == 0:
            raise ValueError("zero step for randrange()")
        n = (width + istep + (1 if istep < 0 else -1)) // istep
        if n <= 0:
            raise ValueError(f"empty range in randrange({start}, {stop}, {step})")
        return istart + istep * self._randbelow(n)
    def randint(self, a, b):
        a, b = _index(a), _index(b)
        if b < a:
            raise ValueError(f"empty range in randint({a}, {b})")
        return a + self._randbelow(b - a + 1)
    def choice(self, seq):
        if not len(seq):
            raise IndexError("Cannot choose from an empty sequence")
        return seq[self._randbelow(len(seq))]
    def shuffle(self, x):
        for i in reversed(range(1, len(x))):
            j = self._randbelow(i + 1)
            x[i], x[j] = x[j], x[i]
    def sample(self, population, k, *, counts=None):
        if isinstance(population, (dict, set, frozenset)):
            raise TypeError("Population must be a sequence.  For dicts or sets, use sorted(d).")
        n = len(population)
        if counts is not None:
            ends = _sums(counts)
            if len(ends) != n:
                raise ValueError("The number of counts does not match the population")
            total = ends.pop() if ends else 0
            if type(total) is not int:
                raise TypeError("Counts must be integers")
            if total < 0:
                raise ValueError("Counts must be non-negative")
            return [population[_place(ends, s, len(ends))] for s in self.sample(range(total), k)]
        if not 0 <= k <= n:
            raise ValueError("Sample larger than population or is negative")
        result, setsize = [None] * k, 21
        if k > 5:
            power = 1
            while power < k * 3:
                power = power * 4
            setsize = setsize + power
        if n <= setsize:
            pool = list(population)
            for i in range(k):
                j = self._randbelow(n - i)
                result[i] = pool[j]
                pool[j] = pool[n - i - 1]
        else:
            selected = set()
            for i in range(k):
                j = self._randbelow(n)
                while j in selected:
                    j = self._randbelow(n)
                selected.add(j)
                result[i] = population[j]
        return result
    def choices(self, population, weights=None, *, cum_weights=None, k=1):
        n = len(population)
        if cum_weights is None:
            if weights is None:
                return [population[int(self.random() * n)] for i in range(k)]
            cum_weights = _sums(weights)
        elif weights is not None:
            raise TypeError("Cannot specify both weights and cumulative weights")
        if len(cum_weights) != n:
            raise ValueError("The number of weights does not match the population")
        total = cum_weights[-1] + 0.0
        if total <= 0.0:
            raise ValueError("Total of weights must be greater than zero")
        if total - total != 0.0:
            raise ValueError("Total of weights must be finite")
        return [population[_place(cum_weights, self.random() * total, n - 1)] for i in range(k)]
    def uniform(self, a, b):
        return a + (b - a) * self.random()
    def triangular(self, low=0.0, high=1.0, mode=None):
        u = self.random()
        if mode is None:
            c = 0.5
        elif high == low:
            return low
        else:
            c = (mode - low) / (high - low)
        if u > c:
            u, c, low, high = 1.0 - u, 1.0 - c, high, low
        return low + (high - low) * _sqrt(u * c)
    def normalvariate(self, mu=0.0, sigma=1.0):
        while True:
            u1 = self.random()
            u2 = 1.0 - self.random()
            z = NV_MAGICCONST * (u1 - 0.5) / u2
            if z * z / 4.0 <= -_log(u2):
                return mu + z * sigma
    def gauss(self, mu=0.0, sigma=1.0):
        z = self.gauss_next
        self.gauss_next = None
        if z is None:
            x2pi = self.random() * TWOPI
            g2rad = _sqrt(-2.0 * _log(1.0 - self.random()))
            z = _cos(x2pi) * g2rad
            self.gauss_next = _sin(x2pi) * g2rad
        return mu + z * sigma
    def lognormvariate(self, mu, sigma):
        return _exp(self.normalvariate(mu, sigma))
    def expovariate(self, lambd=1.0):
        return -_log(1.0 - self.random()) / lambd
def _sums(numbers):
    out = []
    for x in numbers:
        out.append(out[-1] + x if out else x)
    return out
def _place(ends, x, high):
    low = 0
    while low < high:
        middle = (low + high) // 2
        if x < ends[middle]:
            high = middle
        else:
            low = middle + 1
    return low
_inst = Random()
""" + "".join(f"{n} = {getattr(_random, n)!r}\n" for n in (
    "NV_MAGICCONST", "TWOPI")) + "".join(
        f"def {name}({given}):\n    return _inst.{name}({handed or given})\n"
        for name, given, handed in (
            ("seed", "a=None", "a"), ("random", "", ""),
            ("getrandbits", "k", ""), ("randrange",
                                       "start, stop=None, step=1",
                                       "start, stop, step"),
            ("randint", "a, b", ""), ("choice", "seq", ""),
            ("shuffle", "x", ""), ("uniform", "a, b", ""),
            ("sample", "population, k, *, counts=None",
             "population, k, counts=counts"),
            ("choices", "population, weights=None, *, cum_weights=None, k=1",
             "population, weights, cum_weights=cum_weights, k=k"),
            ("triangular", "low=0.0, high=1.0, mode=None", "low, high, mode"),
            ("normalvariate", "mu=0.0, sigma=1.0", "mu, sigma"),
            ("gauss", "mu=0.0, sigma=1.0", "mu, sigma"),
            ("lognormvariate", "mu, sigma", ""),
            ("expovariate", "lambd=1.0", "lambd")))

#: What of `math` and `random` is a function of the runtime, as
#: `formal/python_modules.py` has it in `NATIVE`.
NATIVE_MATH = {"nextafter": ("math_nextafter", 2), "fma": ("math_fma", 3),
               "remainder": ("math_remainder", 2), "_scaled": ("math_scaled", 2)}
NATIVE_RANDOM = {"_sqrt": ("math_sqrt", 1), "_log": ("math_log", 1),
                 "_cos": ("math_cos", 1), "_sin": ("math_sin", 1),
                 "_exp": ("math_exp", 1), "_index": ("whole_number", 1),
                 "_stop": ("stop", 1)}


#: In the words of `formal/object_runtime.py`.
RUNTIME = r'''
def P_math_nextafter(a: Int, b: Int) -> Int:
    x: Float64 = P_double(P_real_number(a))
    y: Float64 = P_double(P_real_number(b))
    return P_float(external_call["nextafter", Float64](x, y))

def P_math_remainder(a: Int, b: Int) -> Int:
    x: Float64 = P_double(P_real_number(a))
    y: Float64 = P_double(P_real_number(b))
    return P_math_two(x, y, external_call["remainder", Float64](x, y))

def P_math_fma(a: Int, b: Int, c: Int) -> Int:
    x: Float64 = P_double(P_real_number(a))
    y: Float64 = P_double(P_real_number(b))
    z: Float64 = P_double(P_real_number(c))
    r: Float64 = external_call["fma", Float64](x, y, z)
    if r != r and x == x and y == y and z == z:
        P_error("ValueError", "invalid operation in fma")
    if r - r != 0.0 and x - x == 0.0 and y - y == 0.0 and z - z == 0.0:
        P_error("OverflowError", "overflow in fma")
    return P_float(r)

def P_math_scaled(a: Int, by: Int) -> Int:
    x: Float64 = P_double(a)
    n: Int = P_num(by)
    i: Int = 0
    # As the C library does it: only the last product may be rounded.
    while i < 2 and n > 1023:
        x = x * external_call["pow", Float64](2.0, 1023.0)
        n = n - 1023
        i = i + 1
    while i < 2 and n < -1022:
        x = x * external_call["pow", Float64](2.0, -969.0)
        n = n + 969
        i = i + 1
    if n > 1023:
        n = 1023
    if n < -1022:
        n = -1022
    return P_float(x * external_call["pow", Float64](2.0, Float64(n)))

def P_stop(w: Int) -> Int:
    P_die(P_text(w))
    return NONE
'''
