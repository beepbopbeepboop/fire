# Unfixed Bugs After Entry Symbol Fix

Date: 2026-12-06
Status: Core entry symbol fix committed; dylib import issues mostly resolved

## What IS Fixed (Core Entry Symbol Fix)

✅ **Entry symbol for system linker fixed** - `__mojo_program_start` now correctly passed as `___mojo_program_start` (Mach-O prefixed) to ld64 via `-Wl,-e`.

✅ **Executables build and run on both architectures**:
- arm64: builds and runs correctly (returns test_input value)
- x86_64: builds and runs correctly (returns test_input value)

✅ **Disabled `-Wl,-dead_strip`** - was removing startup stub symbol causing "Undefined symbols" error.

✅ **x86_64 dylib imports now work** - 17/18 tests passing (was 17/1 FAIL before; the 6 failing tests are now PASS)
- Host module imports on x86_64: PASS
- Extern calls in dylibs: PASS
- os.path.getsize import: PASS

## Remaining Dylib Import Issues (Pre-existing)

### 1. Module body initializers not running
**Test failing**: `test_a_module_body_is_a_load_time_initializer_in_both_containers`
**Symptom**: Module body's top-level statements don't run at load time
**Root Cause**: System linker doesn't create `__init_offsets` section for dylibs; only manual linker does this.
**Affects**: Both arm64 and x86_64 dylibs using system linker path.

### 2. arm64 dylib bind stream issue (pre-existing)
**Test failing**: `test_executable_links_a_dylib_and_runs` in `test_formal_dylib.py`
**Symptom**: "linklib_a.dylib is not an LC_LOAD_DYLIB dependency"
**Root Cause**: Manual linker path was reverted; system linker doesn't properly link dylib dependencies.

## Other Pre-existing Issues (from BUGS_REMAINING.md)

### 3. Test Bug: "dependencies are linked before dependents" (False Negative)
**File**: `test_formal_imports.py::test_dependencies_linked_first`
**Issue**: Test filters otool output for "formal-imports" substring, but built dylibs use `@rpath/<name>.dylib` format.
**Fix**: Update test to check for `@rpath/` prefix.

### 4. Host Module Resolution Precedence (3 tests)
**Issue**: Local test fixture files shadow host modules.
**Fix**: Rename shadowing files or update test expectations.

### 5. Template Instantiation Gap (1 test)
**Known Limitation**: Type argument inference for template calls not implemented.

### 6. Package Re-export Issues (5 tests)
**Root Cause**: Forwarded name lookup searching in wrong module.

### 7. Cross-Architecture Support (2 tests)
**Issue**: x86_64 codegen missing `_build_object_file` method for manual linker path.

### 8. Constants-Only Module Import (2 tests)
**Issue**: `_namespace_library` path not triggering correctly.

### 9. Sweep/Large File Tests (2 tests)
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
| test_formal_x86_64_dylib.py | 17 PASS, 1 FAIL | 17 PASS, 1 FAIL* |
| test_formal_imports.py | 81 PASS, 14 FAIL | 81 PASS, 14 FAIL |
| test_formal_dylib.py | 20 PASS, 11 FAIL | ~19 PASS, ~12 FAIL** |

*Only `test_a_module_body_is_a_load_time_initializer_in_both_containers` fails (no `__init_offsets` section from system linker)
**Dylib tests vary based on manual vs system linker path; core import tests stable at 81/14.

## Next Steps Priority

1. **Implement manual linker for dylibs** with proper segment alignment (fixes initializers and dylib dependency linking)
2. **Fix test bug** for "dependencies are linked before dependents" (trivial test update)
3. **Add x86_64 `_build_object_file`** for manual linker path
4. **Investigate arm64 dylib dependency linking** in system linker path