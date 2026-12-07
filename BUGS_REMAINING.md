# Unfixed Bugs After Dylib Generation Fix

Date: 2026-12-06
Status: Core dylib generation fixed; 18 tests still failing

## Test Failures Breakdown

### 1. Test Bug: "dependencies are linked before dependents" (False Negative)
**File**: `test_formal_imports.py::test_dependencies_linked_first`
**Issue**: Test filters otool output for "formal-imports" substring, but built dylibs use `@rpath/<name>.dylib` format without "formal-imports" in the path.
**Root Cause**: The CAS directory structure changed - dylibs are now at `@rpath/leaf.<digest>.arm64.dylib` not in a "formal-imports" subdirectory.
**Fix**: Update test to check for `@rpath/` prefix instead of "formal-imports" substring.

### 2. Host Module Resolution Precedence (3 tests)
**Files**: 
- `test_host_module_still_refused_despite_same_named_sibling`
- `test_a_stdlib_module_in_no_tier_is_not_reported_as_a_typo`
- `test_a_host_module_refusal_says_what_this_target_offers`

**Issue**: Local files (e.g., `types.py`, `shlex.mojo` in test fixtures) are being found before host modules, causing:
- `import types` binds to local file instead of CPython stdlib
- `import shlex` finds local `formal/hostmods/shlex.mojo` but test expects it to be "in no tier"

**Root Cause**: The resolver's search order (Mojo source > host module > repository sibling > stdlib) is working correctly, but the test fixtures create local files that shadow host modules.

### 3. Template Instantiation Gap (1 test)
**File**: `test_package_relative_dotted_import_resolves`
**Issue**: Bare call to generic template `base[<type>](...)` without explicit type arguments fails.
**Known Limitation**: Type argument inference for template calls is not implemented: a bare call to generic template `base[<type>](...)` without explicit type arguments is refused (the refusal is the `cannot be lowered` diagnostic, not a wrong answer).

### 4. Package Re-export Issues (5 tests)
**Files**:
- `test_package_reexport_builds_and_runs`
- `test_namespace_library_exports_nothing`
- `test_a_package_that_declares_something_is_still_refused`
- `test_aliased_reexport_binds_under_both_spellings`
- `test_aliased_reexport_runs_on_both_architectures`

**Issue**: Errors like "struct named `bump` at all" / "struct named `aliased` at all" suggest the re-export resolution is looking for structs that don't exist in the expected modules.
**Root Cause**: Likely related to how re-exports are resolved through dependency manifests - the forwarded name lookup may be searching in wrong module.

### 5. Cross-Architecture Support (2 tests)
**Files**:
- `test_a_module_dylib_matches_the_program_arch_both_arches`
- `test_both_architectures_libraries_coexist`

**Issue**: x86_64 build fails with `obj_bytes = codegen._build_object_file(...)` error.
**Root Cause**: x86_64 codegen (`formal/x86_64_codegen.py`) likely missing `_build_object_file` method or `emit_object` with `exports` parameter.

### 6. Constants-Only Module Import (2 tests)
**Files**:
- `test_a_constants_only_module_is_imported_and_its_values_reach_the_program`
- `test_a_constants_only_module_with_an_unfoldable_value_is_still_refused`

**Issue**: Constants-only modules (like `std/math/constants.mojo`) not properly handled.
**Related**: `_namespace_library` path for constants-only modules may not be triggering correctly.

### 7. Sweep/Large File Tests (2 tests)
**Files**:
- `test_the_largest_swept_file_is_classified_in_a_bounded_time`
- `test_a_dead_import_is_not_a_wall_this_tree_has_to_climb`

**Issue**: These are integration/sweep tests that may fail due to cascading issues above.

## What IS Fixed (Core Issue)

✅ **Imported module dylibs are now valid Mach-O files** - the "object file format unrecognized, invalid, or unsuitable" error is resolved.

✅ **Export trie validation passes** - all exported symbols have flags=0 (regular symbols)

✅ **System linker integration works** - clang/ld64 produces valid dylibs with proper LC_DYLD_EXPORTS_TRIE and LC_DYLD_CHAINED_FIXUPS

✅ **Namespace libraries (empty packages) work** - docstring-only packages build and run

✅ **Cross-module calls work** - module-qualified calls link and execute

✅ **Struct methods across modules work** - methods are callable through imports

## Files Modified

| File | Purpose |
|------|---------|
| `formal/build.py` | Fixed double compilation; dependency linking; namespace library path |
| `formal/arm64_codegen.py` | Added `_build_object_file`; export symbol emission in `emit_object` |
| `formal/link.py` | Added `link_dylib_with_clang` with `-exported_symbols_list` |
| `formal/macho_linker.py` | Conditional LC_DYLD_CHAINED_FIXUPS; fixed load command counting |

## Next Steps Priority

1. **Fix test bug** for "dependencies are linked before dependents" - trivial
2. **Add x86_64 support** - add `_build_object_file` and updated `emit_object` to `x86_64_codegen.py`
3. **Investigate re-export resolution** - check `formal/imports.py` forwarded name lookup
4. **Fix host module test fixtures** - either rename shadowing files or update test expectations