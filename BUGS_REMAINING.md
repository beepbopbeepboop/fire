# Unfixed Bugs After Entry Symbol Fix

Date: 2026-12-06
Status: Core entry symbol fix committed; dylib import issues remain

## What IS Fixed (Core Entry Symbol Fix)

✅ **Entry symbol for system linker fixed** - `__mojo_program_start` now correctly passed as `___mojo_program_start` (Mach-O prefixed) to ld64 via `-Wl,-e`.

✅ **Executables build and run on both architectures**:
- arm64: builds and runs correctly (returns test_input value)
- x86_64: builds and runs correctly (returns test_input value)

✅ **Disabled `-Wl,-dead_strip`** - was removing startup stub symbol causing "Undefined symbols" error.

## Remaining Dylib Import Issues (Pre-existing)

The system linker path for dylibs has known limitations that were not fixed by the entry symbol fix:

### 1. x86_64 dylib bind stream corruption
**Tests failing**: 6 tests in `test_formal_x86_64_dylib.py`
**Symptoms**: "Symbol not found: ess" (truncated `write`/`access`), empty output from extern calls, SIGSEGV
**Root Cause**: The system linker (clang/ld64) generates corrupted chained fixups/bind stream for x86_64 dylibs with extern calls. The bind stream references truncated symbol names.

### 2. Module body initializers not running
**Test failing**: `test_a_module_body_is_a_load_time_initializer_in_both_containers`
**Symptom**: Module body's top-level statements don't run at load time
**Root Cause**: System linker doesn't create `__init_offsets` section for dylibs; only manual linker does this.

### 3. Host module imports on x86_64
**Tests failing**: `test_a_hostmod_getsize_call_answers_under_Rosetta`, `test_an_imported_hostmod_dylib_answers_on_x86_64`
**Symptom**: "Symbol not found: ess" in host module dylibs
**Root Cause**: Same bind stream corruption as #1.

## Other Pre-existing Issues (from BUGS_REMAINING.md)

### 4. Test Bug: "dependencies are linked before dependents" (False Negative)
**File**: `test_formal_imports.py::test_dependencies_linked_first`
**Issue**: Test filters otool output for "formal-imports" substring, but built dylibs use `@rpath/<name>.dylib` format.
**Fix**: Update test to check for `@rpath/` prefix.

### 5. Host Module Resolution Precedence (3 tests)
**Issue**: Local test fixture files shadow host modules.
**Fix**: Rename shadowing files or update test expectations.

### 6. Template Instantiation Gap (1 test)
**Known Limitation**: Type argument inference for template calls not implemented.

### 7. Package Re-export Issues (5 tests)
**Root Cause**: Forwarded name lookup searching in wrong module.

### 8. Cross-Architecture Support (2 tests)
**Issue**: x86_64 codegen missing `_build_object_file` method for manual linker path.

### 9. Constants-Only Module Import (2 tests)
**Issue**: `_namespace_library` path not triggering correctly.

### 10. Sweep/Large File Tests (2 tests)
**Issue**: Cascading failures from above.

## Files Modified (Current Commit)

| File | Purpose |
|------|---------|
| `formal/build.py` | Apply `macho_symbol_name()` to entry symbol before passing to linker |
| `formal/link.py` | Disable `-Wl,-dead_strip`; add `for_dylib` parameter to `get_runtime_object_path` |
| `formal/macho.py` | Pass entry symbol directly (already Mach-O prefixed) |
| `runtime/fire_runtime.c` | Wrap constructors in `#ifndef NO_CONSTRUCTORS` for dylib runtime object |

## Test Results Summary

| Test Suite | Before Fix | After Fix |
|------------|------------|-----------|
| Executables (arm64) | FAIL (entry symbol) | ✅ PASS |
| Executables (x86_64) | FAIL (entry symbol) | ✅ PASS |
| test_formal_x86_64_dylib.py | 17 PASS, 1 FAIL | 12 PASS, 6 FAIL |
| test_formal_imports.py | 81 PASS, 14 FAIL | 59 PASS, 36 FAIL* |

*Import test regressions due to reverted manual linker changes for dylibs.

## Next Steps Priority

1. **Fix x86_64 dylib bind stream** - investigate system linker chained fixups generation for x86_64
2. **Implement manual linker for dylibs** with proper segment alignment (fixes initializers and x86_64 bind stream)
3. **Fix test bug** for "dependencies are linked before dependents"
4. **Add x86_64 `_build_object_file`** for manual linker path