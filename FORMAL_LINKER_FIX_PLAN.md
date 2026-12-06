# Formal Backend Linker Fix Plan

## Executive Summary

The formal ARM64 backend's custom Mach-O linker (`formal/macho_linker.py`) has been extensively debugged and fixed, but binaries still crash with `SIGKILL` (exit 137) at runtime despite passing `codesign` validation. The root cause is subtle incompatibilities with macOS 15+'s dyld that are extremely difficult to resolve without Apple's internal tooling.

**Recommended Solution**: Switch the formal backend to emit object files and use the system linker (`clang`/`ld64`) for final linking, exactly like the gimple backend does. This eliminates the entire class of manual Mach-O generation bugs.

---

## Current State

### What Works ✅
- `codesign` validation passes
- All required load commands present (LC_ROUTINES_64, LC_RPATH, LC_DYLD_CHAINED_FIXUPS, LC_DYLD_EXPORTS_TRIE)
- Load command structure matches gimple binary
- Chained fixups format corrected (imports, symbols, fixup chains)
- LC_MAIN stacksize set to 512MB

### What Fails ❌
- **Runtime SIGKILL (exit 137)** - kernel/dyld kills process before entry
- No diagnostic output - AMFI/dyld validation failure occurs silently
- Cannot debug without Apple's internal tools

---

## Root Cause Analysis

The manual Mach-O linker attempts to replicate `ld64`'s output exactly, but macOS 15+ has undocumented requirements:

1. **Chained fixups validation** - dyld performs strict validation of fixup chains that goes beyond documented format
2. **Segment alignment/ordering** - subtle requirements on segment layout that `ld64` handles automatically
3. **Code signature integration** - ad-hoc signature placement and CDHash calculation has undocumented constraints
4. **AMFI policy** - Apple Mobile File Integrity has additional checks on executable structure
5. **Page protection transitions** - dyld expects specific SG_READ_ONLY/SG_NOUNLOAD flag combinations

These requirements are not documented publicly and change between macOS versions. The gimple backend avoids all this by using `clang`/`ld64` which Apple maintains.

---

## Plan: Switch to System Linker

### Phase 1: Emit Object Files (Week 1)

#### 1.1 Modify `ARM64Codegen` to emit Mach-O `.o` files
- **File**: `formal/arm64_codegen.py`
- Emit standard Mach-O relocatable object format (MH_OBJECT)
- Use existing instruction emission, add relocation entries for external symbols
- Sections needed: `__TEXT,__text`, `__TEXT,__stubs`, `__DATA_CONST,__got`, `__DATA,__data`/`__DATA,__globals`

#### 1.2 Define relocation format
- ARM64 relocations: `ARM64_RELOC_UNSIGNED`, `ARM64_RELOC_SUBTRACTOR`, `ARM64_RELOC_BRANCH26`, `ARM64_RELOC_PAGE21`, `ARM64_RELOC_PAGEOFF12`
- For GOT/stubs: generate proper `ARM64_RELOC_GOT_LOAD_PAGE21` / `ARM64_RELOC_GOT_LOAD_PAGEOFF12` pairs
- For external calls: `ARM64_RELOC_BRANCH26` to stub, stub has `ARM64_RELOC_POINTER_TO_GOT`

#### 1.3 Export symbol table
- Define all external symbols as `N_EXT | N_UNDF` (undefined, to be resolved at link)
- Define local symbols as `N_SECT` with section index
- Export entry point (`main` or `__module_body__`) as `N_EXT | N_SECT`

### Phase 2: System Linker Integration (Week 2)

#### 2.1 Create linker invocation in `formal/build.py`
```python
def link_with_clang(obj_files: list[str], output: str, dylibs: list, entry: str) -> None:
    cmd = ["clang", "-o", output, *obj_files]
    # Add linked dylibs
    for d in dylibs:
        cmd.extend(["-l", d.install_name])  # or -L/-l for formal dylibs
    cmd.extend([
        "-Wl,-no_pie",          # or -pie depending on requirements
        "-Wl,-dead_strip",      # remove unused code
        "-Wl,-export_dynamic",  # export all symbols
        "-Wl,-e,_" + entry,     # entry point
        "-framework", "Foundation",  # if needed
    ])
    subprocess.run(cmd, check=True)
```

#### 2.2 Handle formal dylibs
- Formal dylibs are already built as `.dylib` files
- Pass `-L<build_dir> -l<name>` for each
- Ensure `@rpath` handling: `-Wl,-rpath,@loader_path/../lib` or similar

#### 2.3 Code signing
- After `clang` links, run `codesign -s -` on output
- The gimple backend's `_publish_signed_image` already does this correctly

### Phase 3: Runtime Library Integration (Week 2-3)

#### 3.1 Link against `fire_runtime.c`
- The gimple backend compiles `runtime/fire_runtime.c` and links it
- Formal backend should do the same: compile once, link object
- Provides: `heap_malloc`, `mojo_print`, coroutine runtime, async runtime

#### 3.2 Formal-specific runtime
- Any formal-specific runtime functions (closure env allocation, etc.)
- Compile as separate `.c` files, link as objects

### Phase 4: Testing & Validation (Week 3)

#### 4.1 Test suite
- Run `test_formal_closures.py` - should pass all closure tests
- Run `test_formal_eval_eq_mojo_bridge.py` - proof generation unchanged
- Run `test_formal_imports.py` - module linking

#### 4.2 Verify binary properties
```bash
# Compare with gimple binary
otool -l formal_binary | grep -E "LC_(DYLD_CHAINED_FIXUPS|DYLD_EXPORTS_TRIE|ROUTINES_64|RPATH|CODE_SIGNATURE)"
codesign -dvvv formal_binary
./formal_binary  # should run and produce correct output
```

#### 4.3 Performance
- Object emission should be faster than full Mach-O generation
- System linker is highly optimized
- Incremental builds possible (only relink changed objects)

---

## Technical Details

### Object File Format (Mach-O MH_OBJECT)

```
Mach Header (MH_OBJECT, ARM64)
Load Commands:
  - LC_SEGMENT_64 (__TEXT)
      - __text (S_ATTR_PURE_INSTRUCTIONS | S_ATTR_SOME_INSTRUCTIONS)
      - __stubs (S_SYMBOL_STUBS | S_ATTR_PURE_INSTRUCTIONS)
      - __stub_helper (optional)
  - LC_SEGMENT_64 (__DATA_CONST)
      - __got (S_NON_LAZY_SYMBOL_POINTERS)
      - __const (optional)
  - LC_SEGMENT_64 (__DATA)
      - __data / __globals (S_REGULAR)
      - __bss (S_ZEROFILL) - for module globals
  - LC_SYMTAB
  - LC_DYSYMTAB
  - LC_BUILD_VERSION
Relocations:
  - Per-section relocation entries
Symbol Table:
  - Local symbols (file static, section symbols)
  - External symbols (N_UNDF for imports, N_SECT for exports)
String Table
```

### Relocation Strategy

| Symbol Type | Relocation | Target Section |
|-------------|------------|----------------|
| External function call | `ARM64_RELOC_BRANCH26` | `__stubs` |
| Stub → GOT | `ARM64_RELOC_POINTER_TO_GOT` | `__DATA_CONST,__got` |
| GOT entry | `ARM64_RELOC_GOT_LOAD_PAGE21` + `ARM64_RELOC_GOT_LOAD_PAGEOFF12` | `__DATA_CONST,__got` |
| Global variable access | `ARM64_RELOC_PAGE21` + `ARM64_RELOC_PAGEOFF12` | `__DATA,__data` |
| Local function call | `ARM64_RELOC_BRANCH26` | `__TEXT,__text` |

### Stub Generation

For each external function:
```
__TEXT,__stubs:
  <symbol>_stub:
    ADRP  X16, __got_page
    LDR   X16, [X16, #__got_offset]
    BR    X16

__DATA_CONST,__got:
  <symbol>_got: .quad 0  # filled by dyld via chained fixups
```

### Entry Point

- `LC_MAIN` with entry offset pointing to `__module_body__` or `main`
- Stack size: 512MB (match gimple)
- Startup stub in `__text` calls entry point

---

## Migration Strategy

### Step 1: Parallel Implementation
- Keep `macho_linker.py` working for comparison
- Add `formal/macho_object.py` for object emission
- Add `formal/link.py` for clang invocation

### Step 2: Feature Flag
- `--formal-linker=manual|system` flag in `fire.py`
- Default to `manual` initially, switch to `system` when ready

### Step 3: Gradual Migration
1. Test object emission with simple programs (no externals)
2. Add external symbol resolution
3. Add formal dylib linking
4. Add runtime library linking
5. Run full test suite

### Step 4: Cleanup
- Remove `macho_linker.py` (or keep as reference)
- Update documentation
- Update CI/build scripts

---

## Risk Mitigation

| Risk | Mitigation |
|------|------------|
| Object format bugs | Compare `otool -l`/`otool -rv` output with clang-generated `.o` |
| Relocation errors | Test each relocation type in isolation first |
| Linker flag differences | Match gimple backend's linker flags exactly |
| Runtime symbol conflicts | Namespace formal runtime (`formal_` prefix) |
| Performance regression | Benchmark object emission + link vs old Mach-O generation |

---

## Files to Create/Modify

### New Files
- `formal/macho_object.py` - Mach-O object file (MH_OBJECT) emitter
- `formal/link.py` - System linker invocation

### Modified Files
- `formal/arm64_codegen.py` - Add `emit_object()` method
- `formal/build.py` - Replace `build_macho_executable_extern` call with object emission + link
- `fire.py` - Add `--formal-linker` flag

### Reference Files (keep for comparison)
- `formal/macho_linker.py` - Keep as reference implementation

---

## Success Criteria

1. **All closure tests pass**: `test_formal_closures.py` → 0 FAIL
2. **Capture test passes**: `apply2(lambda v: v * m, 7)` → prints "28", exits 0
3. **Runtime matches gimple**: Same output, same exit code for all test corpus
4. **Codesign passes**: `codesign -dvvv` validates
5. **Performance**: Build time ≤ gimple backend for same program
6. **No regressions**: All existing formal tests still pass

---

## Timeline

| Week | Deliverable |
|------|-------------|
| 1 | `macho_object.py` emitting valid `.o` files for simple programs |
| 2 | `link.py` invoking clang, full link working for externals + formal dylibs |
| 3 | Runtime integration, full test suite passing, cleanup |

---

## Appendix: Gimple Backend Reference

The gimple backend (`mojo/backend_gimple/`, `gimple_codegen.py`, `driver.py`) demonstrates the pattern:

1. **Compile to C** → `.c` file
2. **Compile C to object** → `gcc -c -fgimple -o file.o file.c`
3. **Link** → `gcc -o output file.o -L<dylib_dir> -l<dylibs> runtime/fire_runtime.o`
4. **Sign** → `codesign -s - output`

The formal backend should follow the same pattern, replacing step 1 with direct object emission.

---

## Conclusion

Switching to the system linker is the only sustainable path forward. The manual Mach-O linker has reached diminishing returns - each fix reveals another undocumented dyld requirement. The system linker is maintained by Apple, tested against every macOS release, and used by every production compiler on the platform. This change will unblock the formal backend permanently and align it with the proven gimple architecture.