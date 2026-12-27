# CODEGEN: annotated global bignum store from another function writes a local shadow

**Seen on:** `work/bug-gate-pydiff-ratchet` (2026-12-26), while running
`python3 test_regress_int64_native_arith.py`.

## Symptom

`test_regress_int64_native_arith.py` case `annotated_global_bignum_other_fn`
fails: it prints `1` but expects `1267650600228229401496703205377`.

Minimal repro (from that case):

```python
var g_int: Int64 = 0

def poison():
    g_int = 2 ** 100

def bump() -> Int64:
    g_int = g_int + 1
    return g_int

def main():
    poison()
    print(bump())
```

CPython / expected output: `1267650600228229401496703205377`
Compiled gimple output: `1`

## What I saw

The generated C for `poison()` stores the boxed bignum into a function-local
`g_int` instead of `_root_globals.g_int`:

```c
_t3 = mojo_ipow (_t1, _t2);
_t4 = mojo_box_word (_t3);
g_int = _t4;   /* local shadow, not _root_globals.g_int */
```

`bump()` reads/writes `_root_globals.g_int` (still 0), so it returns 1.

## Reproduce

    python3 tools/memslot.py --gb 8 --label one -- python3 - <<'PY'
    import sys, os, subprocess
    sys.path.insert(0, '.'); sys.path.insert(0, 'tools')
    import test_gimple_runner as R
    src = r'''
    var g_int: Int64 = 0
    def poison():
        g_int = 2 ** 100
    def bump() -> Int64:
        g_int = g_int + 1
        return g_int
    def main():
        poison()
        print(bump())
    '''
    exe = R.compile_mojo_to_gimple_exe(src, filename='reg.mojo')
    r = subprocess.run([exe], capture_output=True, text=True)
    print(r.stdout)
    os.unlink(exe)
    PY

## Next step

Find why the module-global store in `poison()` is lowered to a local when the
stored value is a bignum (`2 ** 100`) / boxed word; compare with the non-bignum
global-store path and the `annotated_global_bignum_reader_first` case.
