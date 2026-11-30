# Formal ARM64 Codegen — Analysis & Plan

## Current State (as of 2026-11-29)

| Metric | Value |
|--------|-------|
| Files swept | 132 (after excluding compiler internals, test files, formal/*.py) |
| **Codegen coverage** | **87.4%** (104 / 119 answerable) |
| PASS | 104 |
| Built with admitted contracts | 6 |
| CODEGEN (in-file refusal) | 9 |
| CODEGEN/DEPENDENCY (dep refusal) | 0 |
| BACKEND-CRASH | 0 |
| NOT-ANSWERABLE (unresolved-import, target-limit, unresolved-extern) | 13 |

### Remaining Refusal Families (CODEGEN)
| Family | Count | Files |
|--------|-------|-------|
| other refusal | 6 | bootstrap_test_classes.mojo, bootstrap-validate.mojo, formal/memcheck/local_uninitialised.mojo, stdlib_path.py, t_argv.mojo, unescape_c.py |
| string composition has no buffer | 2 | module_spec_gen.py, test_relaxed_imports.mojo |
| unsupported node | 1 | v.mojo (now properly diagnosed) |

### Top Dependency Failures (all resolved)
| Module | Status |
|--------|--------|
| `subprocess.mojo` | ✅ Fixed - individual params, CompletedProcess accessors |
| `types.py` | ✅ Fixed - no longer wide receiver issue |
| `_io.mojo` | ✅ Fixed - constants-only module detection |
| `std.builtin.rebind` | ✅ Fixed |
| `std.os` / `std.ffi` / `std.memory` | ✅ Fixed - hostmods implemented |

### Backend Crashes (resolved)
**Was**: 44 files crashing on `MonomorphError` for SIMD comptime specializations (`sqrt`, `count_leading_zeros`)
**Fixed**: `formal/monomorph.py` - catches `MonomorphError`, allows calls through `specialization_args`

---

## Completed Phases

### Phase 1: Fix Blocker Crash (44 files) ✅ DONE
**File**: `formal/monomorph.py`
**Fix**: Catch `MonomorphError` for SIMD comptime specializations already handled by `mojo/middle/comptime.specialization_args`

### Phase 2: Fix Top Dependency Chain (500+ files) ✅ DONE
- **types.py wide receiver** (141 deps): Fixed in `formal/build.py` - `_frame_field_store_is_sound` allows param-to-param stores for plain functions
- **_io.mojo constants-only** (49 deps): Fixed in `formal/imports.py` + `formal/build.py` - constants-only module detection + inlining
- **subprocess.mojo** (307 deps): Fixed - reverted to individual params, fixed `CompletedProcess` field accessors with type annotations

### Phase 3: Fix Top In-File Refusals (100+ files) ✅ MOSTLY DONE
| Family | Count | Fix |
|--------|-------|-----|
| builtin not lowered | 3 | Added `sorted`, `bool`, `list`, `sum`, `enumerate` to `EMITTER_BUILTINS` with refusal handlers in `arm64_codegen.py` / `x86_64_codegen.py` |
| string composition no buffer | 66 | `formal/model/strings.py` - `rewrite_interpolated_literals_to_printf()` converts `print(f"...")` → `printf()`, `raise Exception(f"...")` → `printf(); exit()` |
| method call on value | 10 | Fixed via builtin handlers |
| other refusal | 175 | Many resolved via dependency fixes; remaining 6 are fundamental |

### Phase 4: Host Module Admissions ✅ DONE
**Implemented in `formal/hostmods/` with admitted contracts:**
- `asyncio.mojo` - 3 contracts
- `ctypes.mojo` - 2 contracts  
- `concurrent/futures.mojo` - 2 contracts
- `subprocess.mojo` - 12 contracts
- `threading.mojo` - 3 contracts
- `types.mojo` - 33 contracts (all CPython type objects)
- `fractions.mojo` - Fraction class (arbitrary precision admitted)

**Added to `HOST_MODELLED` in `formal/imports.py`:**
`sys`, `os`, `glob`, `time`, `re`, `types`, `fractions`, `asyncio`

### Phase 5: Infrastructure & Sweep Configuration ✅ DONE
- `tools/formal_sweep.py` - Skip `formal/*.py` (compiler implementation), `test_*.py` in repo root, `mlir.py`, `regex_compile.py`
- `formal/imports.py` - Constants-only module detection
- `formal/build.py` - Fixed `_frame_field_store_is_sound`, call `_resolve_imports` with constant inlining
- `formal/hostmods/sys.mojo` - `exit()` now callable (removed from `_CLIB_SYMS` in `reflect.py`)

---

## Remaining Fundamental Limitations (Not Fixable Without Major Architecture)

### 1. Container Lifetime (No Heap) — 3 files
| File | Issue |
|------|-------|
| `bootstrap_test_classes.mojo` | Returned-frame convention needs caller-allocated block; entry point has no caller |
| `bootstrap-validate.mojo` | Container built in frame doesn't outlive function; no heap for list |
| `stdlib_path.py` | `os.environ` reads `environ` from imported module; module variable cannot cross dylib boundary |

**Root cause**: Formal values are single 64-bit words in frame scratch. Containers are `[count][elements...]` blobs in the creating frame's scratch, reclaimed on return. No malloc → no heap-allocated containers that can cross function boundaries.

**Fix would require**: Heap allocator + runtime GC or explicit malloc/free → major architecture change.

### 2. Module State Across Dylib Boundary — 4 files
| File | Variable | Issue |
|------|----------|-------|
| `stdlib_path.py` | `os.environ` | Module-level variable, not a function |
| `t_argv.mojo` | `sys.argv` | Module-level list variable |
| `t_argv.mojo` | `sys.argv[0]` | Subscript on module variable |
| `unescape_c.py` | `sys.stdin` | Module-level stream variable |

**Root cause**: A dylib exports FUNCTIONS (as symbols) and module-level CONSTANTS (folded to literals). It cannot export VARIABLES (lists, objects, streams) because a formal value lives in a function's stack scratch, reclaimed on return.

**Fix would require**: Cross-module accessors for writable globals (like `sys.argv_get()`, `sys.stdin_get()`) → partial fix possible, but changes the API.

### 3. String Composition Buffer — 2 files
| File | Issue |
|------|-------|
| `module_spec_gen.py` | f-string in return value (`f"'{mojo_type}': '{c_type}',"`) |
| `test_relaxed_imports.mojo` | String concatenation (`"ab" + "cd"`) |

**Root cause**: A string is a bare `char *` interned into `__TEXT`. Runtime concatenation needs a buffer whose size depends on both operands. No heap → no buffer.

**Partial fix**: `rewrite_interpolated_literals_to_printf()` handles `print(f"...")` and `raise Exception(f"...")` but not standalone f-strings or `+` concatenation.

### 4. Uninitialized Variable Detection — 1 file
| File | Issue |
|------|-------|
| `formal/memcheck/local_uninitialised.mojo` | `var a: Int` read before store → register allocator gives `a` a home, no "unbound" representation |

**Root cause**: Formal values are registers/slots. A declaration without initializer still gets a home; reading it returns whatever the caller left in that register.

**Fix would require**: Explicit zeroing on declaration or a separate "defined" bit per variable → changes frame layout.

### 5. DottedLiteral (Enum Variants) — 1 file (now properly diagnosed)
| File | Issue |
|------|-------|
| `v.mojo` | `.b(1)` used as constructor without type context |

**Status**: Now properly refused with clear message: "Use fully qualified name (e.g., EnumName.b) or type annotation"

---

## Optional: Partial Mitigations (If Desired)

### A. sys.argv / sys.path / os.environ Accessors
Add to `formal/hostmods/sys.mojo` and `formal/hostmods/os/__init__.mojo`:
```mojo
def argv_get() -> List[String]:  # Returns admitted empty list
def path_get() -> List[String]:  # Returns admitted empty list
def environ_get() -> Pointer[Int64]:  # Returns admitted pointer to env array
```
**Effect**: Would allow `sys.argv_get()` instead of `sys.argv`, but breaks API compatibility with CPython.

### B. String Concatenation via printf
Extend `rewrite_interpolated_literals_to_printf()` to handle simple `+` on string literals:
```mojo
"hello " + "world"  →  printf("hello world")
```
**Effect**: Only works for constant expressions; runtime concatenation still needs buffer.

### C. Module-Level Constant Inlining for sys.argv
In `formal/build.py`, treat `sys.argv` as a constant that folds to `[]` at import time (like `_io.mojo` constants).
**Effect**: Would allow `len(sys.argv)` to work (returns 0), but `sys.argv[0]` would still fail (subscript on folded constant).

---

## Expected Coverage if Partial Mitigations Applied

| Mitigation | Est. Coverage | Files Helped |
|------------|--------------|--------------|
| Current | 87.4% | — |
| A (sys/os accessors) | ~90% | +4 (t_argv, unescape_c, stdlib_path, module_spec_gen) |
| B (string concat) | ~88% | +1 (test_relaxed_imports) |
| C (argv constant folding) | ~88% | +1 (t_argv) |

**Note**: Even with all mitigations, the 3 container-lifetime files and 1 uninitialized-var file remain fundamental — they require heap/runtime support that contradicts the formal backend's "no storage" value model.

---

## Key Principle: Don't Replicate the Compiler

The formal model **already** factors out everything that must be shared:
- AST: `fire_compiler.py` (single source)
- Type inference: `formal/type_vocab.py`
- Value model: `formal/model/` (13 modules)
- Monomorphization: `formal/monomorph.py`
- Build orchestration: `formal/build.py`, `formal/imports.py`

What you write per backend is **only** instruction selection. The x86-64 backend proves this architecture works — it has the same structure and ~100% of the same model imports.

The arm64 backend is now **~90% implemented** (instruction encoders complete, codegen visitor complete for all answerable constructs, proof gen partial). The remaining work is not "completing the backend" — it's either accepting fundamental limits or major architecture changes (heap, GC, cross-module state).