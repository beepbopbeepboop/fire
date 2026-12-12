# CODEGEN: leftover `DBG` prints in emit_infra.py pollute the compiler's stdout on every compile

`mojo/backend_gimple/emit_infra.py` carries FOUR unconditional debug prints in the
boxed-parameter call-annotation path (all added by the same snapshot commit):

- :12972 `print('DBG entry ' + ...)` — fires for every reached call, even with nothing
  to annotate (names=0 dflt=0 boxeddflt=0);
- :13067 `print('DBG slot ' + ...)` — per omitted/fixed slot;
- :13088 `print('DBG pdef ' + ...)` — per default-expression shape;
- :13090 `print('DBG boxed ' + ...)` — per boxed-value comparison.

They fire during CODEGEN of any program whose calls reach that path, so they land in the
COMPILER's stdout — every `fire.py build` and `fire.py --jit` invocation prints them (one
`test_gir_selfhost_worklist_part8_part1.py` run leaked 91 DBG lines and still passed: its
assertions read the EXECUTABLE's stdout, but `--jit` merges compile and run into one
captured stdout, which is where the tests below go red).

## What was run (2026-12-11, work-10349, on the merged part2-part4 tree; the print is
pre-existing on master and the merge did not touch emit_infra.py)

    python3 test_dict_spread_missing_required.py
    python3 fire.py --jit .tmp/dbg_probe.mojo        # def f(a): return a; print(f(1))
    python3 fire.py build -o .tmp/dbg_probe.exe .tmp/dbg_probe.mojo 2>&1 | grep -c "DBG entry"

## What was seen

- `test_dict_spread_missing_required.py`: 10/15 agree. ALL 5 failures are the `fire --jit`
  rows, each the program's CORRECT output with `DBG entry ...` line(s) appended, e.g.
  `kwonly_present / fire --jit: exit 0, stdout '4\nDBG entry g names=0 dflt=0 boxeddflt=0',
  expected '4'`. The engine behaviour itself is right (`fire run` rows pass; the missing-required
  TypeErrors carry CPython's exact text).
- `test_dict_spread_unexpected_key.py`: 5/6, same shape (`spread / fire --jit` carries the
  extra `DBG entry f ...` line after the correct TypeError text).
- `test_dict_spread_method_call.py`: 6/12, every `fire --jit` row carries the extra lines
  (incl. `DBG entry C_m ...`); every `fire run` row passes.
- `test_gir_selfhost_worklist_part8_part1.py` PASSES (3 tests OK) but leaks 91 DBG lines
  (`DBG entry`/`DBG slot`/`DBG pdef`/`DBG boxed`) into its captured compile output — the
  four prints are not only `DBG entry`.
- `fire.py --jit` on a one-line program prints `DBG entry f names=0 dflt=0 boxeddflt=0`
  before the program's own output.
- `fire.py build` leaks them into the build's stdout too (grep count 1 for the same program;
  every `.tmp/item2_*.bld.log` of that session contains it). Build-based tests that only
  check the build's return code and the EXECUTABLE's stdout do not see it — which is why
  `test_gir_selfhost_worklist_part2_part4.py`'s compiler half passes while the tests above
  are red.

## What was expected

- `test_dict_spread_missing_required.py` 15/15, `test_dict_spread_unexpected_key.py` 6/6,
  `test_dict_spread_method_call.py` 12/12 (they are coverage for the binder's
  missing-required / unexpected-keyword raises, added by 74fd6702d / 4ebebc1a7).
- No debug output from the compiler: `fire.py build`/`--jit` stdout carries only what the
  build/run itself means to print.

## Where it comes from

Added by cf3221f99 ("Self-host fixes from three agents (snapshot): crash fixes, None-RHS
temp drift, funcs/params signature drift") — leftover instrumentation lines, not gated
diagnostics: nothing reads them, no env var guards them. `DBG entry` sits between the
boxed-defaults merge and the `if not _names: return arg_pairs` early-out, so it fires even
when there is nothing to annotate. The three tests above are NOT registered in
tools/suite.py, so the gate has never seen this red; the prints postdate the tests
(4ebebc1a7 < cf3221f99), so they have been red on master since the snapshot landed.

## Exact next step

Delete the four print lines at `mojo/backend_gimple/emit_infra.py` :12972, :13067, :13088,
:13090 (pure debug residue; no behaviour depends on them), then:

    python3 tools/memslot.py --gb 8 --label x -- python3 test_dict_spread_missing_required.py
    python3 tools/memslot.py --gb 8 --label x -- python3 test_dict_spread_unexpected_key.py
    python3 tools/memslot.py --gb 8 --label x -- python3 test_dict_spread_method_call.py

expect 15/15, 6/6, 12/12. Also re-run the stdout-comparing compile tests around it
(`test_gir_selfhost_worklist_part8_part1.py` and the part8/part9 family) — they compare the
EXECUTABLE's stdout and pass with the prints present, but their captured compile output is
polluted; if any test was PINNING a DBG line, that pin is part of the same residue and goes
with it.