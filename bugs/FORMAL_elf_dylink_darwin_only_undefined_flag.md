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
- 2026-12-14 (branch `work/a20n263-land-elf-dylink-undefined-flag`; steps 1-2
  LANDED host-independently, doc stays open for step 3 only): the carried
  work was adapt-landed first -- the exec-refusal pin in
  `test_formal_elf_needed_roundtrip.py` (`874d781f0`) and this filing plus
  its part Status (`171632ddc`, `bugs/OPEN_WORK.md` regenerated with
  `tools/formal_doc_index.py --write` against current master) -- and the fix
  itself lands in this commit. `_dylink` now selects the flag by linker:
  `-Wl,-U,<sym>` on Darwin/ld64, `-Wl,--undefined=<sym>` elsewhere, so no
  `-U`-shaped token reaches GNU ld or lld; the `_dylink` docstring and the
  `runtime_dylib` comment say the same, including that `--undefined` is the
  documented safe minimum and not byte-for-byte ld64's hide-a-local-definition
  semantics. The Darwin argv is unchanged in flag and position.
- Pin landed in this commit: `test_formal_elf_dylink_command.py::
  test_force_undefined_follows_the_linker`, next to `test_linux_command_shape`
  and through the same `_on(...)` platform seam. Under `_on('Linux')` with
  `force_undefined=['malloc']` it asserts the exact argv
  (`BASE + OBJS + ['-Wl,--undefined=malloc']`) and that no token is
  `-U`-shaped; under `_on('Darwin')` it asserts `-Wl,-U,malloc` appears
  exactly once, after every object and before `-lSystem`, with no GNU
  spelling on the Mach-O line. On the pre-fix tree the Linux argv was
  `BASE + OBJS + ['-Wl,-U,malloc']`, so both Linux checks fail there.
- Measured this round under `tools/memslot.py --gb 8`, all exit 0:
  `test_formal_elf_dylink_command.py` `38/38 checks passed` (was `33/33`;
  five new checks from the pin above), peak 0.1 GB;
  `test_formal_elf_needed_roundtrip.py` `142/142 checks passed`, peak
  0.0 GB; `test_formal_elf_runtime_run.py` prints the execution-half SKIP
  line then `11/11 checks passed` (host-independent half only), peak
  0.1 GB; `test_formal_elf_runtime_bind.py` prints its SKIP line then
  `0/0 checks passed`, peak 0.0 GB.
- Sole remainder, unchanged: step 3. No Linux x86_64 host exists on this
  worker (`Darwin arm64`, no GNU ld), so Stage A has not been run against a
  real GNU/lld link and the bind test's `5/5` is not claimed -- its SKIP
  above is honest, not a pass. Next step: on a Linux x86_64 runner, run
  `python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py`
  -> `5/5`; paste the verbatim output (host, exit status, any `ld` text)
  into this Status and delete this doc in that same commit, running
  `python3 tools/dangling_doc_refs.py --ratchet` and
  `python3 tools/formal_doc_index.py --write` (this doc is indexed) in that
  commit.
- 2026-12-14 (branch `work/a20n306-formal-elf-dylink-darwin-only`, base
  `8a91c5637`; recheck only, doc kept): Linux avenue re-checked honestly on
  this Darwin arm64 host and none exists -- `docker`, `podman`, `colima`,
  `lima`/`limactl`, `qemu-system-x86_64`/`qemu-aarch64`, `ld.lld` and
  `x86_64-linux-gnu-gcc`/`g++` are all absent from PATH, there is no
  `~/.lima` or `~/.colima` and no docker socket, and the only clang/gcc
  present target `arm64-apple-darwin`. No cross-compile claim is made. The
  `-U` fix (`aa4223885`) is present in `build_stdlib_dylib.py::_dylink`.
  Measured under `tools/memslot.py --gb 8`, all exit 0:
  `test_formal_elf_dylink_command.py` `38/38 checks passed` (peak 0.1 GB);
  `test_formal_elf_runtime_bind.py` prints its macho SKIP line then
  `0/0 checks passed` (peak 0.0 GB) -- an honest skip, not the `5/5` this
  doc needs; `test_formal_elf_runtime_run.py` prints the same SKIP line
  then `11/11 checks passed` (peak 0.0 GB). Dangling-doc ratchet showed 2
  pre-existing over-baseline files unrelated to this doc, unchanged by this
  entry (zero new). Sole remainder unchanged: step 3 on a real Linux
  x86_64 host, exactly
  `python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py`
  -> `5/5`, then paste the verbatim output here, delete this doc in that
  same commit, and run `python3 tools/dangling_doc_refs.py --ratchet` and
  `python3 tools/formal_doc_index.py --write` in that commit.
- 2026-12-14 (branch `work/a20n321-formal-elf-dylink-darwin-only`, base
  `961928883`; refresh only, doc kept): Linux avenues re-checked on this
  Darwin arm64 host and none exists -- `docker`, `podman`, `colima`,
  `lima`/`limactl`, `qemu-system-x86_64`/`qemu-aarch64`, `ld.lld`,
  `x86_64-linux-gnu-gcc`/`g++`, `aarch64-linux-gnu-gcc`, `orbctl`, `nerdctl`,
  `finch`, `utmctl`, `prlctl` and `multipass` are all absent, there are no
  VM/container apps installed, no Lima/Colima home directories and no docker
  socket, and the only clang/gcc/ld present target `arm64-apple-darwin`.
  No cross-compile claim is made. The `-U` fix `aa4223885` is an ancestor of
  `961928883`. Measured under `tools/memslot.py --gb 8`, all exit 0:
  `test_formal_elf_dylink_command.py` `38/38 checks passed` (peak 0.1 GB);
  `test_formal_elf_runtime_bind.py` prints its macho SKIP line then
  `0/0 checks passed` (peak 0.0 GB) -- an honest skip, not the `5/5` this
  doc needs; `test_formal_elf_runtime_run.py` prints the same SKIP line
  then `11/11 checks passed` (peak 0.0 GB). Dangling-doc ratchet exit 0
  (no file gained a citation). Sole remainder unchanged: step 3 on a real
  Linux x86_64 host, exactly
  `python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py`
  -> `5/5`, then paste the verbatim output here, delete this doc in that
  same commit, and run `python3 tools/dangling_doc_refs.py --ratchet` and
  `python3 tools/formal_doc_index.py --write` in that commit.
- 2026-12-14 (branch `work/a20n340-formal-elf-dylink-darwin-only`, base
  `db613fd63`; refresh only, doc kept): Linux avenues re-checked on this
  Darwin arm64 host and none exists -- `docker`, `podman`, `colima`,
  `lima`/`limactl`, `qemu-system-x86_64`/`qemu-system-aarch64`/
  `qemu-aarch64`/`qemu-x86_64`, `ld.lld`, `x86_64-linux-gnu-gcc`/`g++`,
  `aarch64-linux-gnu-gcc`, `orbctl`, `nerdctl`, `finch`, `utmctl`, `prlctl`
  and `multipass` are all absent, there are no VM/container apps in
  either Applications directory, no Lima/Colima home directories and
  no docker socket, and the only clang/gcc/ld present target
  `arm64-apple-darwin`. No cross-compile claim is made. The `-U` fix
  `aa4223885` is an ancestor of `db613fd63`. Measured under
  `tools/memslot.py --gb 8`, all exit 0:
  `test_formal_elf_dylink_command.py` `38/38 checks passed` (peak 0.1 GB);
  `test_formal_elf_runtime_bind.py` prints its macho SKIP line then
  `0/0 checks passed` (peak 0.0 GB) -- an honest skip, not the `5/5` this
  doc needs; `test_formal_elf_runtime_run.py` prints the same SKIP line
  then `11/11 checks passed` (peak 0.0 GB). Dangling-doc ratchet exit 0
  (no file gained a citation). Sole remainder unchanged: step 3 on a real
  Linux x86_64 host, exactly
  `python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py`
  -> `5/5`, then paste the verbatim output here, delete this doc in that
  same commit, and run `python3 tools/dangling_doc_refs.py --ratchet` and
  `python3 tools/formal_doc_index.py --write` in that commit.
