# Formal ARM64 Codegen — Analysis & Plan

## Current State (from `nohup.out` formal sweep)

| Metric | Value |
|--------|-------|
| Files swept | 1,796 (1,544 repo + 252 stdlib) |
| **Codegen coverage** | **21.8%** (289 / 1,328 answerable) |
| PASS | 289 |
| Built with admitted contracts | 3 |
| CODEGEN (in-file refusal) | 397 |
| CODEGEN/DEPENDENCY (dep refusal) | 639 |
| BACKEND-CRASH | 44 |
| NOT-ANSWERABLE (host import, unresolved, target-limit) | ~220 |
| TOOL (timeouts, driver errors) | 204 |

### Top Refusal Families (CODEGEN)
1. **other refusal** — 175 (unclassified, no row in ranking tables)
2. **a builtin this path does not lower** — 103
3. **string composition has no buffer** — 66
4. **method call on a value** — 10
5. **unsupported construct (parse error)** — 8

### Top Dependency Failures (CODEGEN/DEPENDENCY)
| Module | Count | Root Cause |
|--------|-------|------------|
| `subprocess.mojo` | 307 | Returns frame address (14 args > ABI budget) |
| `types.py` | 141 | Wide receiver stored in `p.pointee` (lifetime) |
| `_io.mojo` | 49 | Module exports nothing (only constants) |
| `std.builtin.rebind` | 11 | Callee not exported |
| `std.collections.string.string_span` | 11 | Callee not exported |
| `builtin_slice.mojo` | 9 | Optional[Int] has no `None` word |
| `std.os` | 9 | Callee not exported |
| `std.ffi` | 8 | Callee not exported |
| `global_ctypes.py` | 7 | Builtin not lowered |
| `std.memory` | 7 | Callee not exported |

### Backend Crashes (44 files)
**Single root cause**: `formal.monomorph.MonomorphError` on comptime specializations of `sqrt[SIMD[dtype,width], 1]` and `count_leading_zeros[SIMD[dtype,width], 1]`. Both backends already lower these through `mojo/middle/comptime.specialization_args`, so demanding an instantiation here would duplicate bodies.

---

## Architecture Review

### Shared Model (`formal/model/`) — ~13 modules
**This IS the shared value model** — the one thing the two backends must agree on:
- `values.py` — container layouts, blob formats, comparison logic
- `calls.py` — calling convention, argument ordering, comptime params
- `types.py` — BLOB_TYPE_CTORS, type constructors
- `builtins.py` — lowering of builtin functions
- `strings.py` — string representation, interpolation buffer
- `frames.py`, `layout.py`, `structs.py` — stack frame layout
- `cfg.py`, `methods.py`, `init.py`, `eh.py`, `module.py` — CFG, methods, init, exceptions, module-level

**Key insight**: The model is already factored correctly. The backends only differ in:
- Instruction encoders (`formal/arm64.py` vs `formal/x86_64.py`)
- Register allocation / calling convention (`arm64_codegen.py` vs `x86_64_codegen.py`)
- Proof generation (`arm64_proof_gen.py` vs `x86_64_proof_gen.py`)

### What Would Be "Replication" (and isn't needed)
- ❌ Reimplementing the parser/AST — `fire_compiler.py` is single source
- ❌ Reimplementing type inference — `formal/type_vocab.py` is shared
- ❌ Reimplementing container layouts — `formal/model/values.py` is shared
- ❌ Reimplementing calling convention logic — `formal/model/calls.py` is shared
- ❌ Reimplementing monomorphization — `formal/monomorph.py` is shared

### What IS Per-Backend (and must be)
- ✅ ARM64 instruction encoders (1,179 lines in `formal/arm64.py`)
- ✅ ARM64 codegen visitor (large, but maps AST → ARM64 instructions)
- ✅ ARM64 Lean proof generation (`formal/arm64_proof_gen.py`)
- ✅ ARM64 register allocation (callee-saved X19–X28, spill strategy)

The x86-64 backend has the exact same structure. The "cost of two compilers" is the cost of two **instruction selectors**, not two compilers.

---

## Prioritized Plan

### Phase 1: Fix the Blocker Crash (44 files, 1 root cause)
**File**: `formal/monomorph.py`
**Issue**: Comptime specializations of `sqrt` and `count_leading_zeros` for SIMD are being demanded as boundary symbols when they're already lowered via `specialization_args`.
**Fix**: Detect this pattern in monomorph and allow the call to proceed without demanding a boundary instantiation. The call keeps its brackets; local machinery answers it.

### Phase 2: Fix the Top Dependency Chain (unlocks ~500+ files)
**Root**: `types.py` wide receiver lifetime (141 deps) → `fire_compiler.py` / `gimple_codegen.py` / `mojo/middle/types.py`
**Fix**: In `formal/model/types.py`, the receiver of a multi-field struct (`Type`) is stored in `p.pointee`, outliving its frame. Options:
1. Change to two-word tagged representation (like `OPTIONAL_TWO_WORD`)
2. Add cross-module accessor for module-level Type constants
3. Store by value (copy) instead of by reference

**Root**: `_io.mojo` exports nothing (49 deps) → module-level constants only
**Fix**: Implement "module nothing binds a concrete name from needs no library" rule in `formal/build.py` — importer reads constant directly.

**Root**: `subprocess.mojo` returns frame address (307 deps) → 14 args > 6 register ABI budget
**Fix**: Either (a) reduce args, or (b) return struct fields instead of object (same program, followable lifetime).

### Phase 3: Fix Top In-File Refusals (unlocks ~200 files)
| Family | Count | Fix Location |
|--------|-------|--------------|
| other refusal | 175 | Add rows to `_REFUSAL_FAMILIES` in `formal_sweep.py` + implement in `arm64_codegen.py` |
| builtin not lowered | 103 | `formal/model/builtins.py` + `arm64_codegen.py` emitters |
| string composition no buffer | 66 | `formal/model/strings.py` — add interpolation buffer or lower to `printf` |
| method call on value | 10 | `formal/model/builtins.py` — add method to receiver table |

### Phase 4: Host Module Admissions (188 files → 42 in reach)
Already done for: `concurrent`, `concurrent.futures`, `ctypes`, `subprocess`, `threading` → now `built-with-admitted-contracts`
**In reach** (42 files): `bisect`, `datetime`, `difflib`, `fractions`, `heapq`, `inspect`, `resource`, `types`, `uuid`
**Action**: Implement Mojo-side models in `formal/hostmods/` for these 9 modules.

### Phase 5: Optional[T] Two-Word Representation
**Root**: `builtin_slice.mojo` and `Optional[Int]` (9+ deps)
**Fix**: Implement `OPTIONAL_TWO_WORD` in `formal/model.py` — tagged `{tag, payload}` where `Optional[T]` is address of pair. Recorded as "not a one-line change" with 3 measured reasons.

### Phase 6: Template Argument Inference for Bare Calls (123 files measured)
**Root**: `FormatStruct(…)` and `dealloc(…)` called without type brackets
**Bug doc**: `bugs/FORMAL_a_bare_call_to_a_template_whose_type_arguments_are_inferrable.md`
**Fix**: Infer type arguments from declared types (annotations, `x^`, `self.f`, declared return) at call sites in `formal/monomorph.py`.

### Phase 7: Exception Handling
**Current**: `formal` has no exception unwinder — `try`/`except` refused
**Fix**: Implement DWARF EH tables in `formal/arm64_codegen.py` + `formal/model/eh.py` (shared). x86-64 needs same.

### Phase 8: Generators (`yield`)
**Current**: Generator functions refused
**Fix**: Implement generator state machine lowering in `formal/model/` + both backends.

---

## Recommended Execution Order

```
Week 1-2: Phase 1 (crash) + Phase 2 (types.py, _io.mojo, subprocess.mojo)
Week 3-4: Phase 3 (builtin lowering, string buffer, method calls)
Week 5:   Phase 4 (hostmods for 9 in-reach modules)
Week 6:   Phase 5 (Optional two-word) + Phase 6 (template inference)
Week 7-8: Phase 7 (EH) + Phase 8 (generators)
```

## Expected Coverage After Each Phase

| Phase | Est. Coverage | Files Unlocked |
|-------|--------------|----------------|
| Baseline | 21.8% | — |
| 1 (crash) | ~24% | +44 |
| 2 (deps) | ~45% | +400-500 |
| 3 (in-file) | ~55% | +150-200 |
| 4 (hostmods) | ~60% | +42 |
| 5-6 (Optional, templates) | ~70% | +123 |
| 7-8 (EH, generators) | ~80% | Remaining |

## Key Principle: Don't Replicate the Compiler

The formal model **already** factors out everything that must be shared:
- AST: `fire_compiler.py` (single source)
- Type inference: `formal/type_vocab.py`
- Value model: `formal/model/` (13 modules)
- Monomorphization: `formal/monomorph.py`
- Build orchestration: `formal/build.py`, `formal/imports.py`

What you write per backend is **only** instruction selection. The x86-64 backend proves this architecture works — it has the same structure and ~100% of the same model imports.

The arm64 backend is ~60% implemented (instruction encoders complete, codegen visitor partial, proof gen partial). The work is completing the visitor, not building a second compiler.