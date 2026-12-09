# CODEGEN: `CacheEntry.name` reads back as garbage bytes in the compiled `Tools/cases_generator` analyzer

**Status: open. Found 2026-12-09 while running `test_analyzer_build.py`
(the acceptance for `bugs/CODEGEN_globals_subscript_store_new_module_global.md`).
The analyzer only reaches this output after the captured-Optional None fix on
this branch (`test_nonlocal_optional_none.py`); before it the run raised in
`check_escaping_calls` and never printed. So this is not known to be a
regression, only a symptom that was previously unreachable.**

## What was run

    python3 test_analyzer_build.py

with the analyzer copy built by `fire.py build` (CPython's
`Tools/cases_generator/analyzer.py` from `/Users/mrs/net/Python-3.14.6`, on a
branch that carries the nonlocal-Optional fix). The compiled binary exits 0.
Its stdout on `Python/bytecodes.c` is compared with CPython's.

## What was seen

The compiled analyzer's output has 56 lines that differ from CPython's
(2892 lines each). Every difference is the same field: a `CacheEntry` name
inside a cache-effect line, printed by `CacheEntry.__str__` as
`f"{self.name}/{self.size}"`. CPython prints the cache name, the compiled
binary prints bytes that are not UTF-8:

    CPython:   ( value True --  value True) counter/1
    compiled:  ( value True --  value True) ���\x1b/1

The `/size` part is correct on every line, and so is everything else in the
file. The names are never garbled in the same line as a correct size; each
garbled name is the entire `name` field.

`test_analyzer_build.py` then fails on the UTF-8 decode of the compiled output
(its `text=True` run) before it reaches the byte comparison, so the failure
shows up as `UnicodeDecodeError`, not as a diff.

## What was expected

The same bytes as CPython: `counter`, `descr`, `version`, `type_version`, ...
(the CACHE-entry names from `Python/bytecodes.c`).

## Where the name comes from

`tools/cases_generator/analyzer.py:421`:

    return [CacheEntry(i.name, int(i.size)) for i in caches]

`i` is a `parser.InputEffect` whose `name` is the token text parsed from the
`CACHE(...)` declarations in `bytecodes.c`. The name is copied into a dataclass
field and formatted later, which means the `char *` it points at is either
freed or overwritten before the print. The garble has the look of a dangling
pointer into a buffer that has since been reused (four bytes of noise, then
`/size`), not of a bad copy.

## Exact next step

1. Minimal repro: a module with a list of frozen dataclasses whose `str`
   field is taken from a parsed token text, built in one function and
   printed in another after the source buffer has gone out of scope (or
   after a list reallocation). Compile with `fire.py build` and compare to
   CPython. The first shape that garbles is the bug.
2. If the minimal shape does not reproduce, reduce `analyzer.py` itself:
   copy it to a scratch dir, keep `analyze_caches` and the `CacheEntry`
   printing, and bisect the parser path that produces `InputEffect.name`
   (`parser.py`'s cache-effect construction). The copy is cheap to build
   (`fire.py build`, under the 8 GB memslot).
3. The done test is `python3 test_analyzer_build.py` exits 0 with the
   byte-identical comparison. Then delete this doc and the
   `CODEGEN_globals_subscript_store_new_module_global` doc in the same commit.

## Notes

- The reproduction, printed against CPython, is the diff of
  `CPython analyzer.py bytecodes.c` vs the built `analyzer-bin bytecodes.c`.
  The 56 differing lines are all in the CacheEntry name field.
- A separate defect found in the same investigation (membership of a
  frozen-dataclass value in a set compared identity, not value) is FIXED
  (`test_dataclass_value_eq_set_membership.py`). Its effect on this analyzer
  output was checked by a patched copy and did not explain these lines; with
  the fix the analyzer now builds, exits 0 and reaches this byte comparison,
  which is why this doc's reproducer is `test_analyzer_build.py`.
