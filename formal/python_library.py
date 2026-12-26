"""`heapq`, `bisect` and `time` for a program in object words, as the Python
`formal/python_modules.py` has of a module.

The first two compare and move what CPython's C does, in its order: a program
sees that in the list a heap is and in the operators of its own classes. The
clocks are those of the C library (`clock_gettime_nsec_np`)."""


def _heap(suffix, less) -> str:
    """The functions of one order; `less(a, b)` is the text that asks for it."""
    def listed(name, place=" 1"):
        return f"""    if not isinstance(heap, list):
        raise TypeError(f"{name}{suffix}() argument{place} must be list, not {{type(heap).__name__}}")
"""
    return f"""
def _down{suffix}(heap, start, pos):
    while pos > start:
        parent = (pos - 1) >> 1
        x, y = heap[pos], heap[parent]
        if not {less("x", "y")}:
            return
        heap[pos], heap[parent] = y, x
        pos = parent
def _up{suffix}(heap, pos):
    start, size = pos, len(heap)
    while pos < size >> 1:
        child = 2 * pos + 1
        if child + 1 < size and not {less("heap[child]", "heap[child + 1]")}:
            child = child + 1
        heap[pos], heap[child] = heap[child], heap[pos]
        pos = child
    _down{suffix}(heap, start, pos)
def heappush{suffix}(heap, item, /):
{listed("heappush")}    heap.append(item)
    _down{suffix}(heap, 0, len(heap) - 1)
def heappop{suffix}(heap, /):
{listed("heappop", "")}    if not heap:
        raise IndexError("index out of range")
    last = heap.pop()
    if not heap:
        return last
    first, heap[0] = heap[0], last
    _up{suffix}(heap, 0)
    return first
def heapreplace{suffix}(heap, item, /):
{listed("heapreplace")}    if not heap:
        raise IndexError("index out of range")
    first, heap[0] = heap[0], item
    _up{suffix}(heap, 0)
    return first
def heappushpop{suffix}(heap, item, /):
{listed("heappushpop")}    if not heap or not {less("heap[0]", "item")}:
        return item
    first, heap[0] = heap[0], item
    _up{suffix}(heap, 0)
    return first
def heapify{suffix}(heap, /):
{listed("heapify", "")}    for i in range(len(heap) // 2 - 1, -1, -1):
        _up{suffix}(heap, i)
"""


HEAPQ = """
_none = _Missing()
class _Missing:
    pass
""" + _heap("", lambda a, b: f"{a} < {b}") \
    + _heap("_max", lambda a, b: f"{b} < {a}") + """
def merge(*iterables, key=None, reverse=False):
    heap = []
    for order, it in enumerate(iterables):
        it = iter(it)
        x = next(it, _none)
        if x is not _none:
            heap.append([x if key is None else key(x), -order if reverse else order, x, it])
    if reverse:
        heapify_max(heap)
    else:
        heapify(heap)
    while len(heap) > 1:
        top = heap[0]
        yield top[2]
        x = next(top[3], _none)
        if x is _none:
            if reverse:
                heappop_max(heap)
            else:
                heappop(heap)
            continue
        top[0], top[2] = x if key is None else key(x), x
        if reverse:
            _up_max(heap, 0)
        else:
            _up(heap, 0)
    if heap:
        yield heap[0][2]
        for x in heap[0][3]:
            yield x
def nlargest(n, iterable, key=None):
    return sorted(iterable, key=key, reverse=True)[:n if n > 0 else 0]
def nsmallest(n, iterable, key=None):
    return sorted(iterable, key=key)[:n if n > 0 else 0]
"""


def _bisect(side, goes_on) -> str:
    return f"""
def bisect_{side}(a, x, lo=0, hi=None, *, key=None):
    if lo < 0:
        raise ValueError("lo cannot be negative")
    if hi is None or hi == -1:
        hi = len(a)
    while lo < hi:
        middle = (lo + hi) // 2
        y = a[middle] if key is None else key(a[middle])
        if {goes_on}:
            lo = middle + 1
        else:
            hi = middle
    return lo
def insort_{side}(a, x, lo=0, hi=None, *, key=None):
    a.insert(bisect_{side}(a, x if key is None else key(x), lo, hi, key=key), x)
"""


BISECT = _bisect("left", "y < x") + _bisect("right", "not x < y") + "".join(
    f"""
def {name}(a, x, lo=0, hi=None, *, key=None):
    return {name}_right(a, x, lo, hi, key=key)
""" for name in ("bisect", "insort"))

#: `{name: number of the clock in the C library}`.
_CLOCKS = {"time": 0, "monotonic": 8, "perf_counter": 8, "process_time": 12,
           "thread_time": 16}
TIME = "".join(f"""
def {name}():
    return _nanoseconds({n}) / 1000000000
def {name}_ns():
    return _nanoseconds({n})
""" for name, n in _CLOCKS.items()) + """
def sleep(seconds, /):
    if _real(seconds) < 0:
        raise ValueError("sleep length must be non-negative")
    if seconds != seconds:
        raise ValueError("Invalid value NaN (not a number)")
    _slept(seconds)
"""
NATIVE_TIME = {"_nanoseconds": ("nanoseconds", 1), "_slept": ("slept", 1),
               "_real": ("real_number", 1)}

RUNTIME = r'''
def P_nanoseconds(clock: Int) -> Int:
    return P_int(external_call["clock_gettime_nsec_np", Int](P_num(clock)))

def P_slept(w: Int) -> Int:
    x: Float64 = P_double(w)
    if x > 9223372036.0:
        return P_error("OverflowError", "timestamp out of range for C PyTime_t")
    whole: Int = Int(x)
    t: Int = P_block(2)
    P_store(t, 0, whole)
    P_store(t, 1, Int((x - Float64(whole)) * 1000000000.0))
    external_call["nanosleep", Int32](t, 0)
    return NONE

def P_stopped(why: Int) -> Int:
    P_die(P_text(why))
    return NONE
'''
