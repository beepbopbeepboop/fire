#!/usr/bin/env python3
"""Integer `SIMD[D, n]` values on the formal backends (`formal/simd_vectors.py`),
built and run on both, with CPython computing every expectation.

The stdlib row is the one the pass was written for: `std/hashlib/_fnv1a.mojo`'s
`_update_with_simd(value: SIMD[_, _])`, instantiated per calling shape, against
the same loop written here.

Run:  python3 test_formal_simd_vectors.py [-v]
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from exec_budget import run_captured
FIRE = os.path.join(HERE, "fire.py")
BACKENDS = ("arm64", "x86_64")
BUILD_TIMEOUT = 600
M64 = (1 << 64) - 1


def fnv1a(lanes, bits, state=0xCBF29CE484222325):
    """`Fnv1a._update_with_simd` over `lanes` of a `bits`-wide dtype."""
    for lane in lanes:
        state = ((state ^ (lane & ((1 << bits) - 1))) * 0x100000001B3) & M64
    return state


def signed(word):
    """A returned `UInt64` prints as its signed reading on this path, which is
    still all 64 bits of it."""
    return "%d\n" % (word - (1 << 64) if word >> 63 else word)


HASH = """from std.hashlib._fnv1a import Fnv1a


def main():
%s
"""


def hash_row(*updates):
    """`(source, expected)` for one hasher fed `updates`, each
    `(mojo argument, lanes, bits)`."""
    body, state = ["    var h = Fnv1a()"], 0xCBF29CE484222325
    for arg, lanes, bits in updates:
        body.append(f"    h._update_with_simd({arg})")
        state = fnv1a(lanes, bits, state)
    body.append("    print(h.finish())")
    return HASH % "\n".join(body), signed(state)


RUNS = [
    ("lanes_length_and_to_bits",
     "def up(value: SIMD[DType.uint32, 4]) -> UInt64:\n"
     "    var acc: UInt64 = 1\n"
     "    comptime for i in range(value.length):\n"
     "        acc = acc * 31 + UInt64(value[i])\n"
     "    return acc\n"
     "def main():\n"
     "    var x = SIMD[DType.uint32, 4](1, 2, 3, 4)\n"
     "    var s = SIMD[DType.int8, 2](200, -1)\n"
     "    var b = s.to_bits()\n"
     "    var z = SIMD[.int16, 4](7)\n"
     "    var c = x\n"
     "    print(x[0], x[3], x.length, up(c))\n"
     "    print(s[0], s[1], b[0], b[1])\n"
     "    print(z[0] + z[3])\n",
     "1 4 4 955331\n-56 -1 200 255\n14\n"),
    ("a_method_of_this_unit_is_instantiated_per_shape",
     "struct H:\n"
     "    var _value: UInt64\n"
     "    def __init__(out self):\n"
     "        self._value = 1\n"
     "    def up(mut self, value: SIMD[_, _]):\n"
     "        var bits = value.to_bits()\n"
     "        comptime for i in range(value.length):\n"
     "            var v = bits[i]\n"
     "            self._value = self._value * 1000 "
     "+ (v >> type_of(v)(0)).cast[.uint64]()\n"
     "        self._value = self._value * 10 "
     "+ UInt64(size_of[value.dtype]())\n"
     "def main():\n"
     "    var h = H()\n"
     "    h.up(SIMD[DType.uint16, 2](5, 6))\n"
     "    h.up(Int64(7))\n"
     "    print(h._value)\n",
     "%d\n" % ((((1 * 1000 + 5) * 1000 + 6) * 10 + 2) * 1000 * 10
               + 7 * 10 + 8)),
    ("the_stdlib_hasher_over_uint32x4",)
    + hash_row(("SIMD[DType.uint32, 4](1, 2, 3, 4)", [1, 2, 3, 4], 32)),
    ("the_stdlib_hasher_over_signed_lanes_and_two_shapes",)
    + hash_row(("SIMD[DType.int32, 4](-1, 2, -3, 4)", [-1, 2, -3, 4], 32),
               ("SIMD[DType.uint64, 2](9, 10)", [9, 10], 64),
               ("Int64(-5)", [-5], 64),
               ("UInt8(200)", [200], 8)),
]

REFUSALS = [
    ("arithmetic_on_a_vector",
     "def main():\n"
     "    var x = SIMD[DType.uint32, 2](1, 2)\n"
     "    var y = x + x\n"
     "    print(y[0])\n",
     "is a SIMD vector"),
    ("printing_a_vector",
     "def main():\n"
     "    var x = SIMD[DType.uint32, 2](1, 2)\n"
     "    print(x)\n",
     "is a SIMD vector"),
    ("a_lane_store",
     "def main():\n"
     "    var x = SIMD[DType.uint32, 2](1, 2)\n"
     "    x[0] = 5\n"
     "    print(x[0])\n",
     "lane is not lowered"),
    ("a_wrong_lane_count",
     "def main():\n"
     "    var x = SIMD[DType.uint32, 4](1, 2)\n"
     "    print(x[0])\n",
     "takes 4 lanes, not 2"),
    ("a_vector_of_another_shape",
     "def f(v: SIMD[DType.uint32, 4]) -> UInt32:\n"
     "    return v[0]\n"
     "def main():\n"
     "    var x = SIMD[DType.uint32, 2](1, 2)\n"
     "    print(f(x))\n",
     "is a vector of shape"),
    ("a_shared_method_name_on_an_unstated_receiver",
     "struct A:\n"
     "    var v: Int\n"
     "    def __init__(out self):\n"
     "        self.v = 1\n"
     "    def up(self, value: SIMD[_, _]) -> Int:\n"
     "        return value.length\n"
     "struct B:\n"
     "    var v: Int\n"
     "    def __init__(out self):\n"
     "        self.v = 2\n"
     "    def up(self, value: Int) -> Int:\n"
     "        return value\n"
     "def f(a) -> Int:\n"
     "    return a.up(3)\n"
     "def main():\n"
     "    var a = A()\n"
     "    print(f(a))\n",
     "the receiver's type is not stated here"),
    ("an_argument_of_unstated_shape",
     "def f(v: SIMD[_, _]) -> Int:\n"
     "    return v.length\n"
     "def g(a) -> Int:\n"
     "    return f(a)\n"
     "def main():\n"
     "    print(g(1))\n",
     "are not stated here"),
]


def build(source, arch, root):
    src, out = os.path.join(root, "p.mojo"), os.path.join(root, "p")
    with open(src, "w") as f:
        f.write(source)
    done = subprocess.run(
        [sys.executable, FIRE, "build", "--formal", "--no-prove",
         f"--backend={arch}", "-o", out, src],
        capture_output=True, text=True, timeout=BUILD_TIMEOUT)
    return done, out


def main():
    verbose = "-v" in sys.argv[1:]
    failed, total = [], 0
    for arch in BACKENDS:
        for name, source, want in RUNS:
            total += 1
            with tempfile.TemporaryDirectory() as root:
                done, out = build(source, arch, root)
                if done.returncode:
                    got = (done.stdout + done.stderr).strip()[-600:]
                else:
                    ran = run_captured([out])
                    got = ran.stdout if not ran.returncode \
                        else f"exit {ran.returncode}: {ran.stdout}"
            if got != want:
                failed.append(f"[{arch}] {name}: want {want!r}, got {got!r}")
            elif verbose:
                print(f"PASS [{arch}] {name}")
        for name, source, needle in REFUSALS:
            total += 1
            with tempfile.TemporaryDirectory() as root:
                done, _ = build(source, arch, root)
            said = done.stdout + done.stderr
            if not done.returncode or needle not in said:
                failed.append(f"[{arch}] {name}: exit {done.returncode}, "
                              f"wanted a refusal naming {needle!r}, got "
                              f"{said.strip()[-600:]!r}")
            elif verbose:
                print(f"PASS [{arch}] {name}")
    for line in failed:
        print("FAIL " + line)
    print(f"{total - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
