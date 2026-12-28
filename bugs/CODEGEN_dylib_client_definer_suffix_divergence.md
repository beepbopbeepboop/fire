# Dylib client links against a mangled name the definer never exports

**Symptom:** every link-mode client that calls `warnings.filterwarnings`
fails to build with

    Undefined symbols: "__py_warnings_filterwarnings_32e796",
    referenced from: __gimple_main ...

while `build/libmojostdlib.arm64.dylib` exports
`__py_warnings_filterwarnings_37cfd8`. Found 2026-12-27 running
`test_stdlib_dylib_lazy_undefined_refs_probes.py::test_p18_builtin_exception_class_tags`
(its dylib-client step, the last third of the test; the test's compile-shape
and synthetic build+run steps pass).

## Measured (2026-12-27, work-12770, master 0ecc5b462)

- The failure is PRE-EXISTING on master: reproduces with the working tree
  reverted to master (`git diff > patch; git apply -R patch`), and with the
  dylib rebuilt from the reverted tree (the currency stamp
  `build/libmojostdlib.arm64.dylib.current` changes with the codegen sources,
  so the rebuild is real, not a stale artifact).
- The DEFINER side is current: `build_stdlib_dylib.compile_module_to_c` on
  CPython 3.15's `Lib/_py_warnings.py` with today's codegen emits
  `__py_warnings_filterwarnings_37cfd8` — the same symbol the dylib exports.
  So the dylib is NOT stale; the CLIENT side computes a different suffix.
- The CLIENT side (a `import warnings; warnings.filterwarnings(...)` program
  compiled in link mode) references `_32e796`. The two suffixes are both
  `overload_suffix_for`-shaped (6 hex digits, emit_funcs.py) but hash
  different parameter-type lists: the definer hashes its own
  `def_pts`; the client resolves the symbol through the import tiers
  (`_func_csym_impl`'s `_overload_suffix(bare_name)` /
  `_home_private_pts_by_name` path, emit_funcs.py:4920-5003).

## Why it matters beyond this test

`filterwarnings` is the entry point every `warnings.filterwarnings(...)`
call in compiled Lib code reaches (the p18 test's own `_setup_defaults`
path, `_py_warnings`' filter machinery). Any link-mode client calling it
fails to LINK — the failure is at build time, loud, but it lands on whoever
calls the function, not on a gate job: the `stdlib-dylib` gate job is
disabled (`bugs/gate-stdlib-dylib.md`, red on master since 74e7e1bd3a) and
does not check client-side symbol resolution against the definer's exports.

## Next step

1. Reproduce the two sides minimally: compile `Lib/_py_warnings.py`
   (definer, suffix 37cfd8) and a one-call client (importer, suffix
   32e796), then diff the parameter-type list each side hashes — the
   definer's `_def_param_ctypes` for `filterwarnings` vs the importer's
   recorded signature for the re-exported name (`warnings.py` re-exports
   from `_py_warnings`, so the client's import entry may carry the
   re-export's view, defaults included or excluded differently).
2. The fix belongs in `_func_csym_impl`'s importer tiers: a re-exported
   name must hash the DEFINER's parameter list (the same rule
   `_home_private_pts_by_name` already implements for a definer-private
   struct parameter — the re-export hop needs the same recording), or the
   client must resolve the symbol from the dylib's export table instead of
   recomputing it.
3. Check whether other re-exported dylib-member functions diverge the same
   way (`nm` the dylib against every client reference in the p17/p18 probes
   and `tools/undef_import_census.py`'s corpus) — `filterwarnings` may be
   the first measured instance of a general re-export mangling gap.

Related (different symptom, same area): `bugs/gate-stdlib-dylib.md` (the
disabled gate job), `bugs/gate-type-string-ratchet.md`.
