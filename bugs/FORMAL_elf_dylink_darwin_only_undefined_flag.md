# FORMAL ELF: the Linux arm of `_dylink` passes GNU ld a Darwin-only `-U`, so the runtime dylib cannot be built on Linux

## What I ran, and what it showed

Found while working `bugs/FORMAL_elf_runtime_not_built-part4-part2-part2-part2-part2.md`
(the computed-case exec contingency), whose Linux leaf cannot be reached until the
runtime dylib builds. No Linux host is available on this worker, so the finding is
from the produced ARGV plus the linker's own option table; both are quoted below.

`build_stdlib_dylib.py::runtime_dylib` always asks for one forced-undefined symbol
(`build_stdlib_dylib.py:2836`):

```
subprocess.run(_dylink(cc, staged, objs, undefined=False, link_driver=cxx,
                       install_name='@rpath/' + name, arch=arch,
                       force_undefined=['malloc']), check=True)
```

and `_dylink` appends that flag OUTSIDE its `platform.system()` branch
(`build_stdlib_dylib.py:2698-2700`), so both arms get it:

```python
    if force_undefined:
        for sym in force_undefined:
            result.append('-Wl,-U,' + sym)
```

Demonstrated on this host with the test file's own host seam
(`mock.patch.object(platform, 'system', ...)`, exactly as
`test_formal_elf_dylink_command.py::_on` does), calling `_dylink` the way
`runtime_dylib` does:

```
$ python3 .tmp/demo_u_flag.py
Darwin ['g++', '-dynamiclib', '-install_name', '@rpath/libmojostdlib.x86_64.deadbeef.so', '-o', '/build/libmojostdlib.x86_64.deadbeef.so', '-arch', 'x86_64', '/build/fire_runtime.o', '/build/mojo_reflect.o', '-Wl,-U,malloc', '-lSystem']
Linux  ['g++', '-shared', '-fPIC', '-o', '/build/libmojostdlib.x86_64.deadbeef.so', '/build/fire_runtime.o', '/build/mojo_reflect.o', '-Wl,-U,malloc']
```

`-Wl,-U,malloc` reaches the linker as `-U malloc`, and **GNU ld has no `-U`
option**. Verified against the binutils source (`ld/lexsup.c`, fetched
2026-12-14): the `ld_options[]` table (line 100) declares the short options
`a A b c d e E f F g G h i I l L m M n N o O q r R s S t T u v V w x X y Y` --
`u` (`-u symbol`, "force symbol to be undefined") and `Ur` are there, `U` is
not, and no long option name starts with `U` except `"Ur"`. An option that
matches neither falls to `case '?'`, whose `default:` is
`fatal (_("%P: use the --help option for usage information\n"))` (lines
831-860). So the link dies with `ld: unrecognized option '-U'` and
`collect2: error: ld returned 1 exit status`.

LLVM `lld`'s ELF driver is the same: `lld/ELF/Options.td` defines `-u`
(`Alias<undefined>`) and no `-U`. Those are the two linkers `toolchain_for`'s
`gcc`/`clang` candidates reach on Linux, and neither accepts this argv.

## What I expected

The runtime dylib links on a Linux x86_64 host, and `formal/build.py::runtime_library`
hands the ELF image the library it needs — which is what the umbrella doc
`bugs/hard/FORMAL_elf_runtime_not_built.md` records as landed (part 3,
`f240fbe91`, "the runtime is built by the host toolchain into the host
container"). `-U symbol` is a **ld64 (Darwin)** flag whose purpose is to keep
`malloc` resolving from libSystem instead of a local definition; its spelling
and its semantics are Mach-O's, and the ELF arm cannot inherit it.

## Why nobody saw it

`test_formal_elf_dylink_command.py` is the file that exists to chase exactly
this class of "a Linux-only argv regression that only a real Linux run would
show". It reaches the Linux arm, but **every one of its `_dylink` calls leaves
`force_undefined` at its default `None`**, so `test_linux_command_shape`'s
`cmd[5:] == OBJS` check is green on an argv that no caller with a runtime dylib
ever produces. Measured this round: `test_formal_elf_dylink_command.py` prints
`33/33 checks passed`, and `grep -n force_undefined test_formal_elf_dylink_command.py`
finds nothing.

Consequence on a Linux host: `formal/elf.py`-format builds of any program that
calls a `mojo_*` helper (i.e. the whole formal-ELF programme) fail in Stage A
before an image exists — `runtime_dylib` raises `CalledProcessError` from
`subprocess.run(..., check=True)`, `runtime_library` propagates it, and the
run harness's own first check
("`compile_formal(fmt="elf")` on a Linux host returns an image") fails. That
failure would read as "the ELF runtime is not built", which is the umbrella
bug's own title, and it is why it belongs here rather than in the exec-refusal
part of the chain.

## Exact fix

1. In `_dylink` (`build_stdlib_dylib.py:2698`), move the flag under the
   container it belongs to:

   ```python
   if force_undefined:
       if platform.system() == 'Darwin':
           for sym in force_undefined:
               result.append('-Wl,-U,' + sym)
       else:
           for sym in force_undefined:
               result.append('-Wl,--undefined=' + sym)
   ```

   `--undefined=symbol` is GNU ld's documented spelling for "enter the symbol
   as undefined" (manual, `-u symbol` / `--undefined=symbol`) and is what pulls
   libc's definition onto a `-shared` link. It is not a byte-for-byte
   equivalent of ld64's `-U`: GNU ld offers no switch that makes a *locally
   defined* symbol invisible, so if the ELF arm's real requirement is "a
   runtime object must not shadow libc's `malloc`", that is a separate
   decision (documented option: do not define it, or link `-Bsymbolic`
   deliberately) and the `--undefined=` spelling is the safe minimum that
   keeps the link working. Decide it in the fix's commit message; do not leave
   `-U` on the Linux argv either way.

2. Add the pin that would have caught it, in
   `test_formal_elf_dylink_command.py` next to `test_linux_command_shape`:
   under `_on('Linux')`, call
   `bsd._dylink(DRIVER, OUT, OBJS, force_undefined=['malloc'])` and check the
   returned argv carries no `-U`-shaped token, carries exactly one
   `-Wl,--undefined=malloc` (or whatever step 1 lands), and that the Darwin
   arm under `_on('Darwin')` still carries `-Wl,-U,malloc`. That test fails on
   today's tree and passes after step 1 — the same shape as the rest of the
   file.

3. Then re-run the umbrella's Stage A on a Linux x86_64 host
   (`test_formal_elf_runtime_bind.py` -> `5/5`), which is the first leaf the
   umbrella doc names, before the two execution leaves.

## Status

- Filed 2026-12-14 by `bug-formal-elf-runtime-not-built-part4-p-6` (worktree
  `work-10930`, branch `work/bug-formal-elf-runtime-not-built-part4-p-6`) while
  working `FORMAL_elf_runtime_not_built-part4-part2-part2-part2-part2`. NOT
  fixed here: `build_stdlib_dylib.py` and the parent umbrella doc are held by a
  live external claim (`a20n195-formal-elf-runtime-not-built`,
  `bug:FORMAL_elf_runtime_not_built`), and worker rule 5 forbids editing
  another worker's claimed area. No code changed by this filing.
- Not verified by a real Linux link: this host is `Darwin arm64` with no
  `docker`/`podman`/`colima`/`lima`/`qemu` and no GNU ld. The evidence is the
  argv (measured, above) and the linker's option table (quoted, above); the
  first Linux run will show `ld: unrecognized option '-U'` in the
  `CalledProcessError` text, which is the confirmation to paste here.
