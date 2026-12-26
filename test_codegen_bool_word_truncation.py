"""bool() of an int64 word whose low 32 bits are zero must be True.

`bool(x)` lowered to `mojo_make_bool((int)x)`, truncating the int64_t word to
32 bits, so any nonzero word whose low 32 bits are zero (2**32, or a heap
address on a 4 GiB boundary) read as False. `if x:` already compared the full
64-bit value, so the two truth-test paths disagreed on the same value.
"""
import subprocess, sys, os


def run_jit(src):
    p = '.tmp/_bool_word_trunc.mojo'
    os.makedirs('.tmp', exist_ok=True)
    with open(p, 'w') as f:
        f.write(src)
    r = subprocess.run([sys.executable, 'fire.py', '--jit', p],
                       capture_output=True, text=True)
    return r.stdout.strip(), r.returncode


def test_bool_of_int64_word_with_zero_low32():
    # 2**32 is nonzero but its low 32 bits are zero: bool() must agree with if.
    src = ('def main():\n'
           '    x = 2**32\n'
           '    if x:\n'
           "        print('if-truthy')\n"
           "    print('bool:', bool(x))\n")
    out, rc = run_jit(src)
    assert rc == 0, out
    assert out == 'if-truthy\nbool: True', repr(out)


def test_bool_of_ordinary_ints_unchanged():
    # The fix must not regress ordinary int truthiness.
    src = ('def main():\n'
           "    print(bool(0), bool(5), bool(-1))\n")
    out, rc = run_jit(src)
    assert rc == 0, out
    assert out == 'False True True', repr(out)


if __name__ == '__main__':
    test_bool_of_int64_word_with_zero_low32()
    print('ok test_bool_of_int64_word_with_zero_low32')
    test_bool_of_ordinary_ints_unchanged()
    print('ok test_bool_of_ordinary_ints_unchanged')
    print('all tests passed')
