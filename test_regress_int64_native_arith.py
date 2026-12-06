#!/usr/bin/env python3
"""Regression for BUG-2026-035 (game tree): plain integer arithmetic lowered
through the dynamic boxed-word ops.

Two codegen changes, one soundness rule each:

1. CONSTANT FOLDING (`_lower_binary`): an arithmetic expression whose
   operands are all compile-time ints (`N - 1` over a comptime binding,
   `5 + 3 * 2`, `2 ** 62`) becomes one literal — folded by the shared
   `eval_const_int`, and DECLINED when the value leaves int64 (`3 ** 40`,
   `2 ** 63`), which must keep the bignum producers (arbitrary-precision
   stages 1-2: flow/19's `3 ** 40 % 1000` printed 185 when a fold truncated
   it).

2. FIXED-WIDTH-EVIDENCED NATIVE ARITHMETIC (`_lower_binary_tail`): `+ - *`
   on two operands PROVEN to be plain int64 words — a compile-time constant
   that fits, or a fixed-width-dtype-annotated parameter (`Int64` etc.)
   uncontradicted by the call-site tables — emits native C instead of
   `mojo_add_words`/`mojo_sub_words`/`mojo_mul_word`. The unbounded rule is
   untouched for every unproven site: an unannotated `x = x * 3` loop still
   boxes on overflow (flow/20), because its literal-initialized `x` is
   statically indistinguishable from a fast counter — the annotation is the
   contract.

Each case asserts the emitted shape (dump) AND the computed value (build +
run), so a fold that truncates or a native op on a bignum fails loudly.
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')

# (name, source, expected stdout, dump-must-contain, dump-must-NOT-contain)
CASES = [
    ("comptime_fold", '''\
comptime N: Int = 8192

def f(a: Int64, b: Int64) -> Int64:
    return Int64(a & (N - 1))

def main():
    print(f(8192, 0))
    print(N - 1)
''',
     '0\n8191\n', ['8191LL'], ['mojo_sub_words']),
    ("literal_fold", '''\
def main():
    var x = 5 + 3 * 2
    print(x)
''',
     '11\n', ['11LL'], ['mojo_add_words', 'mojo_mul_word']),
    ("annotated_param_native", '''\
def f(a: Int64, b: Int64) -> Int64:
    return a + b

def g(a: Int64, b: Int64) -> Int64:
    return a * b - 1

def main():
    print(f(2, 3))
    print(g(4, 5))
''',
     '5\n19\n', ['_t1 = a + b'], ['mojo_add_words', 'mojo_mul_word']),
    # The unbounded rule MUST survive: a literal-initialized local looping
    # past 2**63 still boxes (flow/20's shape), and a too-large constant
    # fold is declined, not truncated. (`3 ** 40 % 1000` folds to 801 —
    # the compiler is Python, the intermediate is exact there; the FIT
    # check guards the emitted literal, and `2 ** 63` declines to the
    # bignum producer.)
    ("unbounded_loop_survives", '''\
def main():
    x = 1
    for _ in range(40):
        x = x * 3
    print(x)
    print(3 ** 40 % 1000)
    print(2 ** 63)
    print(2 ** 62 + 2 ** 61)
''',
     '12157665459056928801\n801\n9223372036854775808\n'
     '6917529027641081856\n',
     ['mojo_ipow'],
     []),
    # No evidence -> the dynamic op stays (unannotated params).
    ("unannotated_param_dynamic", '''\
def f(a, b):
    return a + b

def main():
    print(f(2, 3))
''',
     '5\n', ['mojo_add_words'], []),
    # One side evidenced, one not -> the dynamic op stays.
    ("mixed_operand_dynamic", '''\
def f(a: Int64, b) -> Int64:
    return a + b

def main():
    print(f(2, 3))
''',
     '5\n', ['mojo_add_words'], []),
    # An Int64-annotated parameter beside a comptime constant is native.
    ("param_times_comptime", '''\
comptime STRIDE: Int = 16

def f(a: Int64, b: Int64) -> Int64:
    return a * STRIDE

def main():
    print(f(3, 0))
''',
     '48\n', ['a * '], ['mojo_mul_word']),
]


def main():
    tmp = os.path.join(HERE, '.tmp')
    os.makedirs(tmp, exist_ok=True)
    failures = 0
    for name, src, want, must_have, must_not in CASES:
        drv = os.path.join(tmp, f'int_native_{name}.mojo')
        with open(drv, 'w') as fh:
            fh.write(src)
        # Dump for the emission-shape assertions.
        d = subprocess.run([sys.executable, FIRE, '--dump', drv],
                           capture_output=True, text=True, cwd=tmp)
        if d.returncode != 0:
            print(f'FAIL {name}: dump (exit {d.returncode})\n'
                  f'{(d.stdout + d.stderr)[-800:]}')
            failures += 1
            continue
        ci = os.path.join(tmp, os.path.splitext(os.path.basename(drv))[0] + '.ci')
        try:
            c_src = open(ci).read()
        except OSError:
            print(f'FAIL {name}: no .ci at {ci}')
            failures += 1
            continue
        # must_not scans FUNCTION BODIES only (the corpus harness's own
        # scoping): a stub declaration for an uncalled runtime function must
        # not read as "still emits it".
        bodies = []
        for m in re.finditer(r'^(?:int64_t|void|char \*|_Bool|double) \w+ ?\([^\n]*\)\n\{(.*?)\n\}',
                             c_src, re.M | re.S):
            bodies.append(m.group(1))
        body_src = '\n'.join(bodies)
        for frag in must_have:
            if frag not in c_src:
                print(f'FAIL {name}: emitted C lacks {frag!r}')
                failures += 1
        for frag in must_not:
            if re.search(re.escape(frag) + r' ?\(', body_src):
                print(f'FAIL {name}: emitted C still contains {frag!r}')
                failures += 1
        if failures:
            continue
        # Build + run for the value assertions.
        exe = os.path.join(tmp, f'int_native_{name}')
        b = subprocess.run([sys.executable, FIRE, 'build', drv, '-o', exe],
                           capture_output=True, text=True, cwd=tmp)
        if b.returncode != 0 or not os.path.exists(exe):
            print(f'FAIL {name}: build (exit {b.returncode})\n'
                  f'{(b.stdout + b.stderr)[-800:]}')
            failures += 1
            continue
        r = subprocess.run([exe], capture_output=True, text=True)
        if r.returncode != 0 or r.stdout != want:
            print(f'FAIL {name}: stdout {r.stdout!r} (exit {r.returncode}), '
                  f'want {want!r}')
            if r.stderr:
                print(r.stderr[-400:])
            failures += 1
            continue
        print(f'PASS {name}')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())