#!/usr/bin/env python3
"""
fire.py — the Mojo compiler/interpreter command line.

`fire.py -h` is the one authoritative list of modes, flags and backends. It
used to be duplicated in this docstring, and the copy drifted: it advertised a
`formalbuild` spelling that no longer exists and omitted `dylib` and `run`,
which do — so a second list could only ever mislead whoever read it. Say it
once, where it is maintained.

The name this tool prints in its own usage and error text comes from
`_tool_name()` below, not from a string typed in here: this one program is
invoked as `fire.py`, as `mojoc` (one-step self-host build) and as
`stage2/mojo` (bootstrap stage binaries), and each of those is spelled by the
person running it.
"""

import sys
import os
import re
import subprocess
import shutil
import platform
import threading

# PATH is NOT rewritten here (owner directive 2026-12-13). The previous code hardcoded
# this machine's PATH over the caller's -- a machine-specific hack, not engineering.
# Tools are found from the inherited PATH (shutil.which / find_gcc below). If something
# fails to find python3-config/gcc-15 and you trace it to this removal, fix the lookup
# properly (a PATH-respecting search, explicit configuration, or a clear error) -- do
# not restore the hardcoded PATH.
# os.environ['PATH'] = '/opt/homebrew/bin:/Users/mrs/bin:/opt/local/bin:/opt/local/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:/opt/X11/bin:/Library/Apple/usr/bin'

# Platform detection for cross-platform build support
_IS_DARWIN = platform.system() == 'Darwin'
from build_config import (find_gcc, find_gxx, optional_unit_cc,
                          optional_unit_cc_flags, optional_unit_compile_failed,
                          optional_unit_libs, optional_unit_source,
                          referenced_optional_runtime_units)
_GCC_BIN = find_gcc()
_GXX_BIN = find_gxx()


def _print_dump_traceback():
    """The traceback behind a failed `--dump`, where there is one to print.

    The self-built compiler has no `traceback` module; calling it from the
    handler raised a second error that buried the message just printed."""
    try:
        import traceback
        traceback.print_exc(file=sys.stderr)
    except NotImplementedError:
        pass


def _tool_name() -> str:
    """The name to print when this program names ITSELF — usage, version, errors.

    Read off `sys.argv[0]` rather than spelled out at each print site, because
    the same program is three commands and only the invoker knows which one is
    being run: `python3 fire.py` (the script), `./mojoc` (the one-step
    self-host build) and `stage2/mojo` (the bootstrap stage binaries, compiled
    from this very file). Hardcoding any one of those names made the others
    print a command that does not exist — which is exactly what happened when
    mojo.py became fire.py and `--help` went on advertising `mojo build`.

    Falls back to `fire` when argv[0] carries no usable name (`python3 -c`, an
    embedded `import fire`, a harness that scrubs it), so the text can never
    degrade to an empty string or a bare `-c`.
    """
    argv0 = sys.argv[0] if sys.argv else ''
    name = os.path.splitext(os.path.basename(argv0))[0]
    if not name or name.startswith('-'):
        return 'fire'
    return name


def _usage_text() -> str:
    """`fire.py -h` output: every mode, flag and backend, named by invocation.

    Kept in a function (not a literal at the print site) so it is the one
    place the tool's own name is spelled into prose, and so a test can read it
    without shelling out.
    """
    tool = _tool_name()
    return f"""Usage:
  {tool}                             Interactive REPL (interpreter)
  {tool} --jit                       Interactive REPL (JIT mode, ARM64)
  {tool} repl                        Interactive REPL (explicit, interpreter)
  {tool} repl --jit                  Interactive REPL (explicit, JIT mode)
  {tool} <file.mojo>                 Compile and run (falls back to the interpreter on failure)
  {tool} run <file.mojo>             Run through the interpreter only (myinterpreter.py, no compile attempt)
  {tool} --jit <file.mojo>           JIT compile and execute (ARM64)
  {tool} build <file.mojo>           Compile to executable (same name as file, no extension)
  {tool} build -o <output> <file>    Compile to executable with specified output name
  {tool} build --formal [-o <out>] [-n <int>] <file.mojo>
                                    Formal arm64 build: Mach-O executable + a Lean
                                    proof (checked by default). -n is the X0 value
                                    the entry function is called with (default 10);
                                    it needs --formal.
  {tool} --formal [-n <int>] <file.mojo>
                                    Same, then run it (bare form = build and run)
  {tool} --no-prove <file> [...]     Formal backend only: skip proof generation/checking
  {tool} --check-contracts <file>    Formal backend only: lower every @requires/@ensures
                                    into a run-time check; on `build` it also emits
                                    the f_contract theorems into the proof. A contract
                                    found FALSE stops the build. Without the flag a
                                    false contract is still REPORTED, with the input
                                    that breaks it. On `dylib` the theorem half does
                                    not apply -- that path's contract is derived from
                                    the machine (lib/Contracts.lean), not from a
                                    source model -- so the run-time check and the
                                    reported verdicts are what you get.
  {tool} --backend=arm64 ...         Select the arm64 formal backend (no gimple) [same as --formal]
  {tool} --backend=gimple ...        Select the gimple backend (default)
  {tool} dylib <file.mojo> [...]     Compile library module(s) to a standalone .dylib/.so
  {tool} dylib -o <out> <file> [...] Same, with specified output path
  {tool} dylib --formal -o <out> <f> [...]  One arm64 dylib from N modules, formal codegen;
                                    public fns export as _<module>__<fn> (leading _ = private)
  {tool} --dump <file.mojo>          Generate .tok, .ast, .ci, .pyi files
  {tool} --dump-full <file.mojo>     Generate single .ci with transitive closure (for bootstrap)
  {tool} -v, --version               Show the compiler version (git SHA / release)
  {tool} -h, --help                  Show this help message

Formal backend notes:
  `formalbuild` is gone: it was `build --formal` with a second name, and now
  that --formal covers -o/-n/prove, one spelling does everything.
  Proofs are emitted next to the output (<stem>_proof.lean) and typechecked with
  the Lean version pinned in ./lean-toolchain. Each verdict is cached in the
  content-addressed store (~/.gmojo/cas/proof) keyed on the proof bytes, the
  lib/*.olean bytes and the toolchain, so an unchanged proof is not re-checked
  ("(verified from cache)"). Any of those changing re-runs Lean from scratch.

Codegen flags (may appear anywhere; forwarded to gcc, mixed into the JIT cache key):
  -O0 -O1 -O2 -O3 -Os -Oz -Og      Optimization level (JIT default -Og, build default -O0, dylib default -O2)
  -g -g0 -g1 -g2 -g3               Debug info level (build default -g2; -g3 unsupported by the toolchain's debug linker)
  -march=<v> -mcpu=<v> -mtune=<v>  Target ISA / tuning (e.g. -march=native); forwarded to every gcc compile
  -flto -flto=<n>                  Link-time optimization (also passed at the final link)
  -fmath-errno -fno-math-errno     libm errno semantics (default gcc behaviour is -fmath-errno)
  Anything else gcc-shaped is NOT forwarded: it stays an ordinary argument.
  The formal (arm64/x86_64) backends and `dylib` refuse these flags rather
  than silently dropping them. -ffast-math is deliberately not forwarded:
  it permits reassociation, which changes floating-point results.

Backend selector (may appear anywhere; selects the codegen path):
  --backend=gimple|arm64           gimple = default C/GIMPLE path; arm64 = formal arm64 + Mach-O (no gimple, no driver)

GPU:
  --no-gpu                         Do not auto-offload. A recognised parallel
                                   loop nest gets no synthesised device
                                   kernel. Code MARKED @gpu/@kernel, or reached
                                   through compile_function[...], is still
                                   compiled for the GPU -- this turns off
                                   inference, not the device path."""


# The extra-gcc-flag whitelist `_extract_codegen_flags` forwards: target ISA
# (-march/-mcpu/-mtune), link-time optimization (-flto), and the libm errno
# switch (-fmath-errno/-fno-math-errno). Deliberately NOT -ffast-math (it
# permits FP reassociation -- a different answer, not a faster same one) and
# not a general gcc-flag passthrough (an unlisted -f* would otherwise be
# indistinguishable from a program argument).
_EXTRA_GCC_FLAG_RE = re.compile(
    r'-(?:march|mcpu|mtune)=[\w.+=-]+'
    r'|-flto(?:=\d+)?'
    r'|-f(?:no-)?math-errno'
    r'|-Wno-[\w-]+')


def _extract_codegen_flags(args: list):
    """Pull optimization (-O0/-O1/-O2/-O3/-Os/-Oz/-Og), debug (-g/-g0../-g3)
    and whitelisted extra gcc flags (-march=/-mcpu=/-mtune=/-flto/
    -fmath-errno/-fno-math-errno; see `_EXTRA_GCC_FLAG_RE`) out of an
    argument list.

    Returns (opt_flag, debug_flag, gcc_extra_flags, remaining_args).
    Last -O/-g occurrence wins, so `-O0 -O2` yields -O2; extra flags are
    collected in order (gcc resolves repeated -march/-mcpu itself). The
    literal flag strings are preserved and passed straight to gcc; they are
    also mixed into the JIT/driver cache keys, so -O0 vs -O2, -g vs -g2 and
    -march=native vs its absence never share a cache entry."""
    opt_flag = None
    debug_flag = None
    gcc_extra_flags = []
    remaining = []
    for a in args:
        if re.fullmatch(r'-O[0-3sgz]?', a):
            opt_flag = a
        elif re.fullmatch(r'-g[0-3]?', a):
            debug_flag = a
        elif _EXTRA_GCC_FLAG_RE.fullmatch(a):
            gcc_extra_flags.append(a)
        else:
            remaining.append(a)
    return opt_flag, debug_flag, gcc_extra_flags, remaining


def _extract_diagnostic_format(args: list):
    """Pull --diagnostic-format <text|json> (or --diagnostic-format=<fmt>) out
    of an argument list. Returns (fmt, remaining_args); 'text' is the default.
    The json form is the modular compiler's machine-readable diagnostic
    stream (see myinterpreter.mojo_diagnostic)."""
    fmt = 'text'
    rest = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == '--diagnostic-format' and i + 1 < len(args):
            fmt = args[i + 1]
            i += 2
            continue
        if a.startswith('--diagnostic-format='):
            fmt = a.split('=', 1)[1]
            i += 1
            continue
        rest.append(a)
        i += 1
    if fmt not in ('text', 'json'):
        print(f"error: unknown --diagnostic-format '{fmt}' (expected text or json)",
              file=sys.stderr)
        sys.exit(2)
    return fmt, rest


def _extract_werror(args: list):
    """Pull --Werror / --Wno-error out of an argument list (last wins). Returns
    (werror, remaining_args): warnings the static pass finds are reported as
    errors, and stop the program, under --Werror."""
    werror = False
    rest = []
    for a in args:
        if a == '--Werror':
            werror = True
        elif a == '--Wno-error':
            werror = False
        else:
            rest.append(a)
    return werror, rest


def _extract_use_mlir_diagnostics(args: list, diagnostic_format: str):
    """Pull --use-mlir-diagnostics[=true|false] out of an argument list. There
    is no MLIR layer here, so the flag has no effect on text output, but the
    modular front end rejects the JSON stream combined with it, and so do we:
    `{"kind":"error","message":"--diagnostic-format=json is incompatible with
    --use-mlir-diagnostics=true"}` on stdout/stderr, exit 1 (the spelling is
    the one modular's test/mojo-parser/diagnostic_format.mojo checks)."""
    rest = []
    value = None
    for a in args:
        if a == '--use-mlir-diagnostics':
            value = 'true'
        elif a.startswith('--use-mlir-diagnostics='):
            value = a.split('=', 1)[1]
        else:
            rest.append(a)
    if value not in (None, 'true', 'false'):
        print(f"error: invalid value '{value}' for --use-mlir-diagnostics "
              "(expected true or false)", file=sys.stderr)
        sys.exit(2)
    if value == 'true' and diagnostic_format == 'json':
        print('{"kind":"error","message":"--diagnostic-format=json is incompatible '
              'with --use-mlir-diagnostics=true"}', file=sys.stderr)
        sys.exit(1)
    return rest


def _extract_backend(args: list):
    """Pull --backend=<name> (or --backend <name>) out of an argument list.

    Returns (backend, remaining_args). 'gimple' is the default; 'arm64'
    (aliases: 'formal', 'arm64-formal', 'macho') selects the formal arm64
    codegen path and must never import gimple_codegen / driver. 'x86_64'
    (aliases: 'x86-64', 'amd64') selects the formal x86-64 codegen path, same
    isolation.
    Last occurrence wins."""
    backend = 'gimple'
    remaining = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == '--backend' and i + 1 < len(args):
            backend = args[i + 1]
            i += 2
            continue
        if a.startswith('--backend='):
            backend = a.split('=', 1)[1]
            i += 1
            continue
        remaining.append(a)
        i += 1
    if backend in ('formal', 'arm64-formal', 'macho'):
        backend = 'arm64'
    if backend in ('x86-64', 'amd64'):
        backend = 'x86_64'
    if backend not in ('gimple', 'arm64', 'x86_64'):
        print(f"error: unknown backend '{backend}' "
              f"(expected gimple|arm64|x86_64)", file=sys.stderr)
        sys.exit(2)
    return backend, remaining


def _backend_was_explicit(argv: list) -> bool:
    """Whether argv names a backend at all.

    `--formal` on its own selects the arm64 formal backend, but `--formal
    --backend=x86_64` is a different request, so the flag needs a way to tell
    "no backend named" from "arm64 named explicitly" — both of which arrive
    from _extract_backend as the same string."""
    return any(a == "--backend" or a.startswith("--backend=") for a in argv)


def _extract_gpu_flags(args: list):
    """Pull `--no-gpu` out of an argument list.

    Returns (auto_gpu, remaining_args).

    WHAT IT TURNS OFF, precisely: the INFERENCE that synthesises a device
    kernel for a recognised parallel loop nest
    (`mojo/middle/offload.py`, increment 3 of doc/GPU_OFFLOAD_PLAN.html). A
    function that already carries `@gpu`/`@kernel`, or that is reached through
    `compile_function[...]`/`enqueue_function[...]`, is STILL a device
    function under `--no-gpu`. That is the contract: the flag turns off
    guessing, not the device path, and the two mechanisms cannot overlap
    because `offload.synthesise_module` already skips explicitly-marked
    functions.

    Why it needs to exist at all: auto-offload fires on ordinary Python with
    no marker, so without an opt-out a user who wants their loop on the host
    has no way to say so -- and "it ran slower and I cannot tell why" is not
    an acceptable answer to a compiler that moved their code.
    """
    auto_gpu = True
    remaining = []
    for a in args:
        if a == '--no-gpu':
            auto_gpu = False
        else:
            remaining.append(a)
    return auto_gpu, remaining


_ACCELERATOR_NVIDIA_RE = re.compile(r'(?:nvidia:)?sm_\d+[a-z]*')


def _accelerator_gpu_target(value: str) -> str:
    """Map a Modular `--target-accelerator` value onto a `--gpu-target` name.

    `nvidia:sm_<n>[a-z]*` and the bare `sm_<n>[a-z]*` spelling both select the
    NVIDIA path. The architecture number is validated but does not yet reach
    the PTX `.target` line (the emitter fixes it); that is part 4-5 scope.
    Anything else is refused by name: AMDGPU has no codegen here, and silently
    falling back to Metal would be a different program than the one asked for.
    """
    if _ACCELERATOR_NVIDIA_RE.fullmatch(value):
        return 'nvidia'
    if value.startswith(('amdgpu:', 'gfx')):
        print(f"error: --target-accelerator '{value}': AMDGPU codegen is not "
              f"implemented (only nvidia:sm_<n>)", file=sys.stderr)
    else:
        print(f"error: unknown --target-accelerator '{value}' "
              f"(expected nvidia:sm_<n>[a-z]* or sm_<n>[a-z]*)", file=sys.stderr)
    sys.exit(2)


def _extract_gpu_target(args: list):
    """Pull the GPU target out of an argument list.

    Accepts `--gpu-target <name>` / `--gpu-target=<name>` (metal|nvidia) and the
    Modular spelling `--target-accelerator <v>` / `--target-accelerator=<v>`,
    wherever it appears relative to the input file. Both spellings are one
    pass, so the last occurrence wins across them.

    Returns (gpu_target, accelerator_given, remaining_args). 'metal' is the
    default; 'nvidia' selects the NVIDIA PTX codegen path. `accelerator_given`
    records that the Modular spelling was used, so a mode that cannot honour a
    target (`run`, `dump`) can refuse it rather than quietly ignore it.
    """
    gpu_target = 'metal'
    accelerator_given = False
    remaining = []
    i = 0
    while i < len(args):
        a = args[i]
        if a in ('--gpu-target', '--target-accelerator') and i + 1 < len(args):
            value = args[i + 1]
            i += 2
        elif a.startswith(('--gpu-target=', '--target-accelerator=')):
            value = a.split('=', 1)[1]
            i += 1
        else:
            remaining.append(a)
            i += 1
            continue
        if a.startswith('--target-accelerator'):
            accelerator_given = True
            gpu_target = _accelerator_gpu_target(value)
        else:
            gpu_target = value
    if gpu_target not in ('metal', 'nvidia'):
        print(f"error: unknown gpu-target '{gpu_target}' "
              f"(expected metal|nvidia)", file=sys.stderr)
        sys.exit(2)
    return gpu_target, accelerator_given, remaining


_EMIT_KINDS = ('asm',)


def _extract_emit(args: list):
    """Pull `--emit <kind>` / `--emit=<kind>` out of an argument list.

    Returns (emit_kind_or_None, remaining_args). `asm` is the only kind: the
    NVIDIA PTX text, written to stdout by `build`. Any other kind is refused by
    name, never mapped onto a host binary.
    """
    emit = None
    remaining = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == '--emit' and i + 1 < len(args):
            emit = args[i + 1]
            i += 2
            continue
        if a.startswith('--emit='):
            emit = a.split('=', 1)[1]
            i += 1
            continue
        remaining.append(a)
        i += 1
    # Truthiness, not `is not None`: in the self-hosted binary an untyped None is the erased
    # word 0, which `is not None` takes for a value (`unknown --emit ''`).
    if emit and emit not in _EMIT_KINDS:
        print(f"error: unknown --emit '{emit}' (expected one of: "
              f"{', '.join(_EMIT_KINDS)})", file=sys.stderr)
        sys.exit(2)
    return emit, remaining


def _emit_nvidia_asm(src: str, input_file: str, auto_gpu: bool) -> None:
    """Write the PTX for every device kernel and exported function in
    `input_file` to stdout.

    Uses the NVIDIA emitter (`emit_nvidia.emit_kernel`) over the same
    classification the module pipeline uses (`device_select.classify_functions`).
    A device kernel emits as a `.visible .entry`; an `@export` non-kernel
    function -- the library shape a cross-compile targets, e.g.
    `op_with_unsupported_type_error.mojo` -- emits as a device `.func`
    (`kernel=False`), so its uses are refused (or emitted) by the device
    emitter instead of the file being turned away as kernel-free. A kernel
    a `compile_info[..., target=<NVIDIA descriptor>]` names (the
    `compile_offload_bundle_order.mojo` shape) also emits as a `.visible
    .entry`: naming it there IS the cross-compile request, and the
    classification does not see it (it is target-agnostic; see
    `device_select.nvidia_compile_info_kernels`). The NVIDIA refusals for
    such requests run first, in mangled-name order, exactly as the module
    pipeline's pre-pass runs them -- before this change this path never
    ran them, so a refused kernel was silently omitted (or the file turned
    away as kernel-free) instead of diagnosed. The program is parsed,
    never run, and no binary is produced. Exits 2 when the file has
    neither or one of them has no PTX lowering.
    """
    from fire_compiler import py_tokenize_named, Parser
    from fire_compiler import FunctionDef
    from mojo.backend_gimple import device_select, emit_nvidia
    from mojo.backend_gimple import device_glue_nvidia
    stmts = Parser(py_tokenize_named(src, input_file)).with_filename(input_file).parse_module()
    try:
        device_select.validate_nvidia_compile_info(stmts)
    except RuntimeError as e:
        # The refusals verbatim, one `constraint failed: ...` line per
        # kernel in mangled-name order -- the same lines the build and
        # interpreter paths print for this file.
        print(str(e), file=sys.stderr)
        sys.exit(2)
    kinds = device_select.classify_functions(stmts)
    exported = device_select.exported_functions(stmts)
    ci_kernels = device_select.nvidia_compile_info_kernels(stmts)
    device_jobs = []
    ci_jobs = []
    exported_jobs = []
    for s in stmts:
        if not isinstance(s, FunctionDef):
            continue
        if kinds.get(str(s.name)) == device_select.DEVICE \
                or str(s.name) in ci_kernels:
            if str(s.name) in ci_kernels \
                    and kinds.get(str(s.name)) != device_select.DEVICE:
                ci_jobs.append((s, True))
            else:
                device_jobs.append((s, True))
        elif str(s.name) in exported:
            exported_jobs.append((s, False))
    # `compile_info[..., target=<NVIDIA>]` requests are bundled in
    # mangled-name order (the diagnostic pre-pass above runs them that
    # way); keep `@gpu`/exported functions in source order.
    ci_jobs.sort(key=lambda item: str(item[0].name))
    jobs = device_jobs + ci_jobs + exported_jobs
    if not jobs:
        print(f"error: --emit asm: {input_file} has no GPU kernels or "
              "exported functions to emit", file=sys.stderr)
        sys.exit(2)
    try:
        ptx = [emit_nvidia.emit_kernel(k, kernel=kr) for k, kr in jobs]
    except emit_nvidia.NvidiaUnsupported as e:
        print(f"error: --emit asm: {e}", file=sys.stderr)
        sys.exit(2)
    # One PTX module, not one module per function: `ptx_module` joins the
    # parts with the shared preamble emitted once (see
    # `device_glue_common.join_module`).
    sys.stdout.write(device_glue_nvidia.ptx_module(ptx) + '\n')


# The only sanitizer `--sanitize` names. Anything else is refused by name.
_SANITIZERS = ('address',)


def _extract_sanitize(args: list):
    """Pull `--sanitize <v>` (or `--sanitize=<v>`) out of an argument list.

    Returns (sanitize, remaining_args); sanitize is '' when the flag is
    absent. A missing or unrecognised value is an error here, exit 2, naming
    the value: this flag must never be taken as an input filename (it used to
    be, and the failure was `Error reading --sanitize`) or silently ignored."""
    # '' (not None) when absent: an untyped None is the erased word 0 in the self-hosted binary,
    # which `is not None` takes for a value (it died at startup with `unknown --sanitize ''`).
    sanitize = ''
    given = False
    remaining = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == '--sanitize':
            if i + 1 >= len(args) or args[i + 1].startswith('-'):
                print(f"error: --sanitize needs a value "
                      f"(one of: {', '.join(_SANITIZERS)})", file=sys.stderr)
                sys.exit(2)
            sanitize = args[i + 1]
            given = True
            i += 2
            continue
        if a.startswith('--sanitize='):
            sanitize = a.split('=', 1)[1]
            given = True
            i += 1
            continue
        remaining.append(a)
        i += 1
    if given and sanitize not in _SANITIZERS:
        print(f"error: unknown --sanitize '{sanitize}' "
              f"(the only sanitizer supported is: {', '.join(_SANITIZERS)})",
              file=sys.stderr)
        sys.exit(2)
    return sanitize, remaining


def _extract_formal_flags(args: list):
    """`--formal`, `--no-prove`, `--check-contracts`, `--loop-invariants`,
    `--opt`, and the rest.

    `--check-contracts` asks for the host contracts' assumption TEXT rather
    than their count; `--opt` turns on `formal/peephole.py`, the verified
    peephole pass. Both are off by default and both defaults are deliberate.
    `--loop-invariants` turns on the DISCHARGE half of
    `formal/loop_invariants.py`; its synthesis half runs either way and is
    published in the build result, because it costs no tool and a loop with no
    derivable invariant is a fact about the source.
    For `--opt` the reason is that every rewrite the pass performs is licensed
    by a theorem in `lib/Peephole.lean` saying the machine model is unchanged,
    but a proved rewrite is only as good as the pass's ability to decide the
    rewrite's side conditions, and the flag is how the corpus and the
    differential fuzzer are run both ways so the OUTPUT can be compared.
    `bugs/FORMAL_peephole_rules_without_proofs.md` has what is enabled and what
    is not.
    """
    formal = False
    prove = True
    check_contracts = False
    loop_invariants = False
    opt = False
    remaining = []
    for a in args:
        if a == '--formal':
            formal = True
        elif a in ('--no-prove', '--no-proof'):
            prove = False
        elif a == '--check-contracts':
            check_contracts = True
        elif a == '--loop-invariants':
            loop_invariants = True
        elif a == '--opt':
            opt = True
        else:
            remaining.append(a)
    return formal, prove, check_contracts, loop_invariants, opt, remaining


def _pop_flag_value(argv: list, flag: str):
    """Remove `flag <value>` from argv in place; return the value, or None.

    One implementation of the `-o <out>` shape for both `build` and `dylib`,
    rather than the same four lines of index/pop copied into each.
    """
    if flag in argv:
        i = argv.index(flag)
        if i + 1 < len(argv):
            value = argv[i + 1]
            del argv[i:i + 2]
            return value
    return None


def _first_input_index(argv: list) -> int:
    """Index of the first argument that is an input file, else len(argv)."""
    return next((i for i in range(1, len(argv))
                 if argv[i].endswith(('.mojo', '.py')) or
                 os.path.isfile(argv[i])), len(argv))


def _pop_test_input(argv: list):
    """Pop the formal backend's `-n <int>` (the entry function's ARGUMENTS).

    Only from the CLI's own portion of the command line: `-n` is consumed when
    it appears before the input file, and left alone when it appears after it,
    so `fire --formal -n 5 prog.mojo` sets the entry argument while
    `fire --formal prog.mojo -n 5` still hands -n to prog (everything after the
    input file is the program's argv). A bare `-n` with no value, or a
    non-integer one, is a usage error.

    **One value per parameter, and the comma is the separator.**  `-n 5` is
    what this has always meant and is unchanged -- the whole of every program in
    `formal/examples`, whose entry points take one argument.  `-n 5,7` supplies
    two, which is what a `def main(n: Int, m: Int)` needs: the startup stub
    materializes one word per value into the argument registers in order
    (`formal/model.py::entry_arg_values` pads a short list with the `0` those
    registers already hold), and the proof's concrete run test is stated against
    the same list.  Before this, a two-parameter entry point could only be given
    its first argument from the command line, and the second register held
    `argv` -- the model said `0` and the binary said a pointer.
    """
    argv = sys.argv
    first_file = _first_input_index(argv)
    if '-n' not in argv[1:first_file]:
        return None
    i = argv.index('-n', 1, first_file)
    if i + 1 >= len(argv):
        print(f"{_tool_name()}: -n requires an integer argument", file=sys.stderr)
        sys.exit(2)
    raw = argv[i + 1]
    del argv[i:i + 2]
    try:
        vals = [int(part) for part in raw.split(',')]
    except ValueError:
        print(f"{_tool_name()}: -n expects an integer or a comma-separated "
              f"list of them, got {raw!r}", file=sys.stderr)
        sys.exit(2)
    if len(vals) == 1:
        return vals[0]
    if not vals:
        print(f"{_tool_name()}: -n expects at least one integer, got {raw!r}",
              file=sys.stderr)
        sys.exit(2)
    return vals


def _sorry_note(result) -> str:
    """The proof's sorry count, or "" when there is nothing to say.

    `formal/build.py` has computed this and put it in the result dict since the
    census existed, and NOTHING read it: `proof_sorries` had exactly two
    references tree-wide, both the assignment. So a proof carrying a thousand
    admitted `sorry`s printed exactly the same two lines as a proof with none,
    and "the proof checked" read as though it meant "the proof is sound". The
    number is already in hand at both call sites as `n_sorries`, so surfacing it
    costs one line and closes the last step of a chain that was otherwise fully
    built.

    Printed only when NON-ZERO. A zero is the expected case, and putting it on
    every line is how the line that matters gets trained away. The count is
    Lean-reported ("declaration uses sorry") rather than a textual count, so it
    does not move for a tactic alternative that merely lost — see
    `formal/lean.py`'s own note on why the textual count is a count of
    hypothetical holes.
    """
    n = result.get("proof_sorries")
    if not n:
        return ""
    n_str = str(n)
    sorry_str = ("  [" + n_str + " declaration(s) ADMITTED a sorry - the file typechecks,"
                 + " it is not a proof]")
    return sorry_str


def _trust_note(result) -> str:
    """The ADMITTED HOST CONTRACTS this build rests on, or "" when it rests on none.

    The `sorry` count above says HOW MUCH is admitted; this says WHAT, which is
    the part a reader cannot reconstruct.  `proof_sorries` is a number whose
    meaning depends on the file, and the file is not printed: a build reporting
    "3 declarations ADMITTED a sorry" could be three CFG leaves in this file's
    own control flow or three `@admitted` contracts about a second process, and
    those are not remotely the same claim.  So the names and their assumptions go
    on the line.

    Printed on its OWN line, after `Built:`, rather than appended to `Proof:`,
    and that is not cosmetic.  `Proof:` is about the generated Lean file, and it
    is printed only when proofs ran; the sweep builds with `--no-prove` and its
    files still rest on these contracts, so a note attached to `Proof:` would
    vanish for exactly the files whose classification depends on it.  It is also
    why this reads `result["admitted"]`, which `formal/build.py` fills
    unconditionally, rather than something computed here.

    A contract whose summary carries an `error` — the closure walk failed, which
    `formal/build.py`'s `_admitted_summary` catches rather than let a build
    succeed with a note it could not write — is printed as the error it is.  The
    alternative is an empty list, which reads as "this build trusts nothing
    about the host", and that is precisely the claim that would be false.
    """
    admitted = result.get("admitted") or []
    if not admitted:
        return ""
    lines = []
    for c in admitted:
        if c.get("error"):
            lines.append(f"  {c.get('name')} - COULD NOT BE READ: {c['error']}")
        elif c.get("assumes"):
            lines.append(f"  {c.get('name')} - assumes of the host: {c['assumes']}")
        else:
            src = c.get("source") or "unknown"
            ln = c.get("line") if c.get("line") else 0
            lines.append("  %s - (no assumption text; see %s:%d)" % (c.get("name"), src, ln))
    head = ("trust: " + str(len(admitted)) + " admitted host contract(s) - a claim of "
            "trust, not a proof:")
    return "\n".join([head] + lines)


def _formal_executable(input_file: str, output, test_input: int, prove: bool,
                       run_it: bool, link_dylibs=None, arch: str = "arm64",
                       check_contracts: bool = False,
                       loop_invariants: bool = False,
                       opt: bool = False) -> int:
    """The one formal executable path: `fire build --formal` and bare
    `fire --formal <file>` both land here, and nothing else builds one.

    `run_it` is the only difference between them, and it mirrors the gimple
    split exactly: `build` compiles and stops, a bare filename compiles and
    runs. The entry function's return value becomes the process exit status,
    which is what makes a formal build runnable at all (see
    macho_linker.executable_entry_offset for why it used not to be).
    """
    _fb = _load_formal_build()
    try:
        result = _fb.compile_formal(input_file, output=output,
                                    test_input=test_input,
                                    prove=prove, check=prove,
                                    arch=arch,
                                    check_contracts=check_contracts,
                                    loop_invariants=loop_invariants,
                                    link_dylibs=list(link_dylibs or []),
                                    opt=opt)
        if result.get("peephole"):
            fired = ", ".join(f"{k}×{v}" for k, v
                              in sorted(result["peephole"].items()))
            print(f"peephole: {fired}")
    except _fb.FormalBuildError as e:
        print(f"build: {e}", file=sys.stderr)
        # A build can COMPUTE an answer and then refuse, and the refusal used
        # to swallow it — `--loop-invariants` on a program the machine proof
        # generator refuses printed nothing at all, which is most of the
        # programs `formal/loop_examples/` holds.  The notes ride on the
        # exception (`formal/build.py::FormalBuildError.notes`).
        for note in getattr(e, "notes", ()) or ():
            print(f"build: {note}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"build: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc(file=sys.stderr)
        return 1
    print(f"Built: {result['path']}  [{result.get('backend', arch)}]")
    trust = _trust_note(result)
    if trust:
        print(trust)
    contracts = _contract_note(result, check_contracts)
    if contracts:
        print(contracts)
    loops = _loop_note(result, loop_invariants)
    if loops:
        print(loops)
    if result.get("proof_path"):
        cached = " (verified from cache)" if result.get("proof_cached") else ""
        print(f"Proof: {result['proof_path']}{cached}{_sorry_note(result)}")
    if not run_it:
        return 0
    argv = _formal_run_argv(result["path"], arch)
    try:
        completed = subprocess.run(argv)
    except OSError as e:
        print(f"build: cannot run {result['path']}: {e}", file=sys.stderr)
        return 1
    return completed.returncode


def _contract_note(result: dict, checked: bool) -> str:
    """What this build's SOURCE-LANGUAGE CONTRACTS said, as one printed block.

    Printed ALWAYS, including when the build did not check them, and that is
    the point.  A contract in the source is a claim about the program; a build
    that silently ignored it would be indistinguishable from a build of a file
    that promised nothing, and this project has measured what that costs four
    times over (a `sorry` over a false statement, a `Total` that was false for
    every dylib, a `fun n => n` spec that typechecked for a function computing
    `n * 3`).

    A REFUTED verdict reaches this function in the default build (it is a
    failure only under `--check-contracts`, where `_search_contracts` raises
    first), so a REFUTED line here is a promise this build found FALSE and
    named the input for. UNKNOWN is printed for the same reason and with the
    same weight: an undecided contract is not a passing one.
    """
    entries = list(result.get("contracts") or [])
    if not entries:
        return ""
    lines = []
    for e in entries:
        head = f"contract {e['name']}: {e['status'].upper()}"
        extra = ""
        if "counterexample_inputs" in e:
            extra = f" at {e['counterexample_inputs']}"
            lines.append("  %s %s %s" % (head, extra, e.get("why", "")))
    # The mode line is DERIVED from the entries, not from the flag alone.  A
    # flag says what was asked for and the entries say what was done, and on
    # the library path the two differ -- `dylib --formal --check-contracts`
    # checks at run time and emits no theorem -- so a line derived from the flag
    # would claim "and in the proof" for a path that wrote none.
    partial = False
    for _e in entries:
        if _e.get("status") == "not-applicable":
            partial = True
            break
    if not checked:
        mode = ("NOT checked in the image; pass --check-contracts for that, "
                "which also makes a REFUTED one fail the build. The search "
                "below runs either way, so a false promise is reported on "
                "every build")
    elif partial:
        mode = ("checked in the image; a REFUTED one fails the build. The "
                "theorem half does not apply on this path -- the row below "
                "says why")
    else:
        mode = ("checked in the image and in the proof; a REFUTED one fails "
                "the build")
    return (f"contracts: {len(entries)} declared ({mode}):\n"
            + "\n".join(lines))


def _loop_note(result: dict, checked: bool) -> str:
    """What this build's LOOPS are and what was derived for them, as one block.

    Printed ALWAYS, including when the build did not discharge the
    obligations, because the SYNTHESIS costs no tool and a build that said
    nothing about a loop it had already analysed is a build that reads exactly
    like a build of a file with no loops.  Every status is UNKNOWN without
    `--loop-invariants`, and that is the honest answer rather than a passing
    one: `PROVED` can only be reached by the ladder closing a named theorem,
    which means a `lean` run, which means the flag.

    The block names each loop's FAMILY and each obligation's role, because the
    useful question about a loop layer is "what does it do for a MIN SCAN", and
    a single verdict per file cannot answer it.
    """
    rows = list(result.get("loop_invariants") or [])
    if not rows:
        return ""
    lines = []
    for r in rows:
        head = f"loop {r['loop']} of `{r['fn']}`: {r['status'].upper()}"
        bits = [f"[{r['family']}]"]
        if r.get("invariant"):
            bits.append(f"invariant `{r['invariant']}`")
        else:
            bits.append("no affine invariant")
        if r.get("variant"):
            bits.append(f"variant `{r['variant']}`")
        else:
            bits.append("no decreasing affine variant")
        if r.get("precondition"):
            bits.append(f"precondition `{r['precondition']}`")
        joined = "; ".join(bits)
        closed = len(r.get("discharged") or [])
        total = len(r.get("obligations") or [])
        lines.append("  %s - %s; %d/%d obligation(s) closed by the ladder" % (head, joined, closed, total))
        for ob in r.get("obligations") or []:
            if ob["status"] != "proved":
                lines.append("      %s - %s: %s" % (ob.get("status", "").upper(), ob.get("name"), ob.get("detail")))
    if checked:
        mode = "discharged with the ladder"
    else:
        mode = "SYNTHESISED only - pass --loop-invariants to discharge the obligations with the ladder, which costs one lean run per source. Every status below is UNKNOWN until then, and UNKNOWN is not a pass"
    return "loop invariants: %d loop(s) (%s):\n" % (len(rows), mode) + "\n" + "\n".join(lines)


def _formal_run_argv(path: str, arch: str) -> list:
    """How to execute a formal binary for `arch` on this host.

    An x86-64 binary on Apple Silicon needs Rosetta 2, which is what
    `arch -x86_64` asks the kernel for — the same thing a `clang -arch
    x86_64` binary needs, and the reason the x86-64 path emits Mach-O rather
    than ELF on macOS. Everywhere else the binary is native."""
    if arch == "x86_64" and sys.platform == "darwin":
        return ["arch", "-x86_64", path]
    return [path]


def _load_formal_build():
    """Resolve formal.build WITHOUT a static `from formal.build import ...`.

    gen_module's find_imports AST-walk (`_collect_import_modules`) collects
    every ImportStmt/FromImportStmt at ANY nesting depth into the do_imports
    transitive closure — function-local ones included — so a static import of
    formal.build drags formal/arm64_proof_gen.py and formal/build.py into
    fire.py's self-host compile (test_selfhost compiles fire.py itself with
    do_imports=True). That closure does not build: gcc rejects
    formal/build.py's call to generate_arm64_proof with -Wint-conversion (a
    wrong C signature left behind after formal.arm64_proof_gen's own compile
    raises `cannot coerce MojoDict * to MojoSet *`), failing test_selfhost
    (regression found 2026-09-23; HEAD fire.py had no formal imports and
    self-hosted clean).

    `importlib.import_module` is invisible to that AST walk — the module
    name is a string argument, not an import node — while resolving
    identically under python3: the same escape hatch emit_infra uses to
    keep elaborate.py/comptime.py (never GIMPLE-clean) out of the
    self-host closure (see its comptime-evaluation comment). Under the
    compiled self-hosted binary the formal path is never exercised by
    test_selfhost (the binary is deliberately not run), so importlib's
    inlined runtime resolving 'formal.build' at call time is untested
    there — same status as before this fix, when the path did not
    link at all."""
    import importlib as _importlib
    try:
        return _importlib.import_module('formal.build')
    except TypeError as e:
        # Python < 3.10 (PEP 604 annotations like 'str | None') raises TypeError
        # at definition-time import; formal/arm64_proof_gen.py also needs 3.12+.
        raise ImportError(
            "formal.build requires Python 3.12+ (PEP 604 / PEP 701); "
            "this interpreter raised TypeError: " + str(e)
        ) from e


def _parse_arm64_module(src: str, filename: str) -> list:
    """Parse source with fire_compiler for the arm64 backend path."""
    from fire_compiler import py_tokenize_named, Parser
    return Parser(py_tokenize_named(src, filename)).with_filename(filename).parse_module()


def _main_entry_args(main_def):
    """The arguments `fire.py run` passes when it invokes `main` itself: one
    `0` per parameter that has NO default, and nothing for the rest.

    The compiled path's C `main()` wrapper does the same thing for the same
    reason — it renames `def main(...)` to `_gimple_main` and calls
    `_gimple_main(0, 0, ...)` (`mojo/backend_gimple/emit_funcs.py`, "Generate C
    wrapper for main"), because a bare `main()` call cannot satisfy a signature
    that declares parameters. This is the interpreter half of that convention,
    and it was MISSING: `fire.py` invoked `main()` with no arguments at all, so
    a program declaring the extremely common `def main(n):` had `n` bound to
    nothing. That was invisible while `myinterpreter.py`'s `_invoke` bound an
    unsupplied parameter to `None` — which it did until `MojoFunction._invoke`
    made it the arity error CPython already raised, so the gap surfaced as
    eight red cases in `test_nonlocal.py` the moment that landed. Every one of
    them was a `def main(n):` whose body never reads `n`, so the programs are
    correct and the entry point was the thing that had to change.
    `test_runtime_diff.py`'s `main_takes_a_parameter` is the case that reads
    `n`, because the eight could not tell a `0` from a `None`.

    Two deliberate differences from the compiled wrapper, both of them cases
    where the interpreter can be right and the wrapper cannot:

      * a parameter WITH a default keeps it here (`def main(args=None)` sees
        `None`, which is what the source says), while the wrapper passes `0`
        for every parameter unconditionally because it has no way to spell a
        default expression in a C call site;
      * `*args` / `**kwargs` catch-alls take no positional at all, which the
        wrapper's `len(param_strs)` would get wrong for the same reason.

    `0` is the value because it is what the compiled path passes and because
    this repository's `def main(n):` convention reads `n` as an argument count
    — a program that wants the real count reads `sys.argv`, which both paths
    give it.
    """
    from fire_compiler import IntLiteral
    from myinterpreter import Interpreter
    defaults = getattr(main_def, 'param_defaults', None) or {}
    out = []
    for param in Interpreter._extract_param_names(main_def):
        # `_extract_param_names` keeps the stars (`*rest`, `**kw`); neither
        # takes a positional, and a bare `*` separator is not a name at all.
        if param.startswith('*'):
            continue
        if param in defaults:
            continue
        out.append(IntLiteral(value=0))
    return out


def _calls_main(stmts, IfStmt, ExprStmt, CallExpr, IdentExpr):
    """Does this statement list call `main()` anywhere reachable at module
    scope — including the extremely common Python idiom
    `if __name__ == '__main__': main()`? A first version of this check only
    looked for a *bare* top-level `main()` call, so fire.py's own
    `if __name__ == '__main__': main()` guard wasn't recognized as already
    having called it — main() got invoked once by that guard executing
    normally, then a second time by the auto-invoke fallback below,
    printing everything twice. Recurses into if/elif/else bodies (that
    covers the idiom; deeper nesting inside a loop or function call is
    deliberately not chased — main() is a module-scope entry point, not
    something reasonably called from inside a loop body)."""
    for s in stmts:
        if (isinstance(s, ExprStmt) and isinstance(s.value, CallExpr)
                and isinstance(s.value.func, IdentExpr) and s.value.func.name == 'main'):
            return True
        if isinstance(s, IfStmt):
            if _calls_main(s.then_body, IfStmt, ExprStmt, CallExpr, IdentExpr):
                return True
            for _cond, body in (s.elifs or []):
                if _calls_main(body, IfStmt, ExprStmt, CallExpr, IdentExpr):
                    return True
            if s.else_body and _calls_main(s.else_body, IfStmt, ExprStmt, CallExpr, IdentExpr):
                return True
    return False


def _format_error_message(e):
    """The top-level error text for an uncaught interpreter exception:
    str(e), plus — for the exception types CPython 3.15's improved error
    messages extend (AttributeError, ModuleNotFoundError, a `from X import
    Y` ImportError, NameError) — the 3.15-style suggestion, computed at
    PRINT time from the fields the exception carries (myinterpreter's
    error_suggestion_suffix, mirroring CPython's Lib/traceback.py
    `_compute_suggestion_error` for all four branches). This is how an
    uncaught `x.push(4)` reads `... no attribute 'push'. Did you mean
    '.append'?` exactly as CPython 3.15 prints it; an exception caught in
    user code never goes through here and stays plain, the same
    caught-plain/uncaught-suggested split CPython measures."""
    from myinterpreter import error_suggestion_suffix, raised_value_text
    raised = raised_value_text(e)
    if raised is not None:
        return raised
    msg = str(e)
    suffix = error_suggestion_suffix(e)
    if suffix:
        msg = msg + suffix
    return msg


def _is_build_failure(exc):
    """True for driver.BuildFailed: a step of the link-mode build itself failed
    (its final link, or an optional runtime unit). Such a failure is the answer
    for `build` and `run`; falling back to another pipeline would replace it.
    `sys.modules` rather than `import driver`: this is only asked about an
    exception raised from driver, so the module is already loaded."""
    driver_mod = sys.modules.get('driver')
    return driver_mod is not None and isinstance(exc, driver_mod.BuildFailed)


def _is_user_diagnostic(exc):
    """True for an exception that IS the program's compile error (a
    RuntimeError whose text is a modular-style `error: ...` diagnostic, with or
    without a leading `file:line:col:`), as opposed to the compiler failing to
    handle the program. The first must be reported and stop the build; the
    second may fall back to another path."""
    if not isinstance(exc, RuntimeError):
        return False
    text = str(exc).lstrip()
    return text.startswith('error:') or ': error: ' in text.split('\n', 1)[0]


def static_gate(src_code, filename, werror=False):
    """Declaration-level diagnostics the modular compiler reports before
    compiling anything (see myinterpreter.static_module_diagnostics): print them
    and return True when any is an error, so `build`/the bare compile-and-run
    path stop exactly as `run` does. A source that does not parse is left to
    the compiler's own error."""
    try:
        from fire_compiler import py_tokenize, Parser
        from myinterpreter import static_module_diagnostics
        stmts = Parser(py_tokenize(src_code)).with_filename(filename or "<stdin>").parse_module()
        text, errors = static_module_diagnostics(stmts, filename, src_code, werror)
    except Exception:
        return False
    if text is not None:
        print(text, file=sys.stderr)
    return bool(errors)


def interpret_and_execute(src_code, filename=None, argv=None, diagnostic_format='text',
                          werror=False):
    """Runs the interpretation in a worker thread with a large native stack.

    Deep *Mojo-level* recursion (e.g. a recursive-descent parser written in
    Mojo, interpreted here) fans out into many nested Python frames per Mojo
    call (eval_expr -> eval_CallExpr -> invoke -> _invoke -> execute -> ...),
    so it exhausts the OS thread's real C stack well before any Python-level
    counter does. Since CPython 3.12 that hard C-stack limit is enforced
    independently of `sys.setrecursionlimit` (raising `RecursionError: Stack
    overflow (used ... kB)` right at the OS stack's real ceiling) — so
    raising the recursion limit alone, tried previously, did nothing; the
    thread's actual stack has to be made bigger.
    """
    exit_code = []
    # Real Python modules the interpreted script imports (argparse, etc.)
    # read the real sys.argv directly, bypassing myinterpreter.py's
    # _SysProxy (which only intercepts the script's own `sys` binding).
    # Left unpatched, real sys.argv still holds fire.py's own leftover
    # CLI state (e.g. after popping the "run" subcommand it looks like
    # [fire.py, <script path>]), so argparse.parse_args() would bind
    # the script's own path to the first declared positional instead of
    # correctly erroring out on a missing required argument.
    old_argv = sys.argv

    def _run():
        try:
            sys.argv = argv if argv is not None else [filename or "<stdin>"]
            from fire_compiler import py_tokenize, Parser, FunctionDef, IfStmt, ExprStmt, CallExpr, IdentExpr
            from myinterpreter import Interpreter, mojo_diagnostic, static_module_diagnostics
            tokens = py_tokenize(src_code)
            stmts = Parser(tokens).with_filename(filename or "<stdin>").parse_module()
            interpreter = Interpreter(filename=filename, argv=argv)
            # Declaration-level errors the modular compiler reports before
            # anything runs (all of them, in source order).
            static_diag, static_errors = static_module_diagnostics(
                stmts, filename, src_code, werror)
            if static_diag is not None:
                print(static_diag, file=sys.stderr)
            if static_errors:
                exit_code.append(1)
                return
            if filename:
                # Where CPython looks first for what the program imports. Not
                # earlier: this tree's own modules are loaded by now.
                sys.path.insert(0, os.path.dirname(os.path.realpath(filename)))
            for stmt in stmts:
                interpreter.execute(stmt)

            # Real Mojo programs don't call main() themselves — `def main():` is
            # the entry point and gets invoked automatically (like C's main), the
            # same way the compiled path (gimple_codegen) wires it up. Scripts
            # written in the Python-style dialect (explicit `main()` call at file
            # scope, or guarded by `if __name__ == '__main__':`) already ran it
            # above, so only auto-invoke when nothing already called it.
            has_main_def = any(isinstance(s, FunctionDef) and s.name == 'main' for s in stmts)
            already_called = _calls_main(stmts, IfStmt, ExprStmt, CallExpr, IdentExpr)
            if has_main_def and not already_called:
                main_def = next(s for s in stmts
                                if isinstance(s, FunctionDef) and s.name == 'main')
                interpreter.eval_expr(CallExpr(func=IdentExpr(name='main'),
                                               args=_main_entry_args(main_def)))
        except SystemExit as e:
            # A worker thread swallows SystemExit silently instead of ending
            # the process — a Mojo script's exit() builtin (mapped to
            # sys.exit(), see myinterpreter.py's `exit=sys.exit`) needs its
            # code carried back out to the main thread to actually exit.
            # Goes through str(e) rather than e.code: this file is itself
            # one of the self-hosted-compiled sources, and that compiler
            # has no field table for builtin exception attributes (only
            # for user-defined struct fields) — e.code fails to compile
            # ("request for member 'code' in something not a structure or
            # union"), while str(e)/.lstrip()/.isdigit() are ordinary
            # string operations it already handles elsewhere in this file.
            text = str(e)
            exit_code.append(int(text) if text.lstrip('-').isdigit() else 0)
        except Exception as e:
            base_msg = str(e)
            msg = _format_error_message(e)
            tb_lines = None
            # An unknown declaration in Mojo source is a diagnostic, not a
            # crash: print the modular-format block (file:line:col, the
            # source line, the caret) and no Python traceback.
            from myinterpreter import mojo_diagnostic
            diag = mojo_diagnostic(e, filename, src_code, diagnostic_format)
            if diag is not None:
                print(diag, file=sys.stderr)
                exit_code.append(1)
                return
            # CPython 3.11+'s traceback module generates AttributeError suggestions
            # from the exception's `name` and `obj` attributes. We set these in
            # _tag_attribute_error for our own suggestion logic, but we don't
            # want the traceback module to use them (we print our own suggestion
            # in the "Error:" line). So we temporarily remove them before printing
            # the traceback.
            _saved_name = getattr(e, 'name', None)
            _saved_obj = getattr(e, 'obj', None)
            _saved_self_obj = getattr(e, 'self_obj', None)
            if _saved_name is not None:
                delattr(e, 'name')
            if _saved_obj is not None:
                delattr(e, 'obj')
            if _saved_self_obj is not None:
                delattr(e, 'self_obj')
            if msg != base_msg:
                # A 3.15 suggestion was appended — CPython prints it on the
                # exception's own final line, so the traceback's last line
                # must carry the same text (on a 3.15 host CPython's own
                # traceback module may have already appended one; replacing
                # the whole line keeps the `Error:` line and this one
                # agreeing whatever host is running us).
                import traceback
                tb_lines = traceback.format_exception(e)
                if tb_lines:
                    tb_lines.pop()
                    tb_lines.append(f"{type(e).__name__}: {msg}\n")
            print(f"Error: {msg}", file=sys.stderr)
            import traceback
            if tb_lines is None:
                traceback.print_exc(file=sys.stderr)
            else:
                for line in tb_lines:
                    print(line, end='', file=sys.stderr)
            # An uncaught interpreter exception is a failed run, not a
            # successful one — without this, the worker thread finishes
            # "normally" after swallowing the exception, exit_code stays
            # empty, and the process below falls through to a bare return
            # (exit 0) despite the traceback just printed to stderr. Callers
            # (Makefiles checking $?, CI) saw a script crash reported as PASS.
            exit_code.append(1)
        finally:
            sys.argv = old_argv

    old_limit = sys.getrecursionlimit()
    sys.setrecursionlimit(max(old_limit, 1_000_000))
    # The big-stack worker thread is a CPython-hosting workaround: deep
    # *Mojo-level* recursion fans out into many nested Python frames per
    # Mojo call, exhausting the OS thread's real C stack (see docstring).
    # In the self-hosted compiled binary none of that applies — recursion
    # is native frames — and worse, this codegen has no threading support
    # at all: `threading.Thread(...)`/`.start()` lower to the generic
    # int64_t module-placeholder stubs, so the target NEVER runs and the
    # whole interpretation silently did nothing (rc 0, no output). Probe
    # whether a spawned thread actually executes its target; if not (the
    # compiled case), run _run() inline on the caller's stack instead.
    def _threading_runs_target():
        try:
            done = []
            probe = threading.Thread(target=lambda: done.append(1))
            probe.start()
            probe.join()
            return bool(done)
        except Exception:
            return False
    if _threading_runs_target():
        threading.stack_size(1024 * 1024 * 1024)
        t = threading.Thread(target=_run)
        t.start()
        t.join()
    else:
        _run()
    sys.setrecursionlimit(old_limit)
    if exit_code:
        sys.exit(exit_code[0])

def run_jit_repl(opt_flag=None, debug_flag=None, gcc_extra_flags=None):
    """Interactive REPL for Mojo code using JIT compilation."""
    from jit.arm64 import ARM64JIT

    jit = ARM64JIT(opt_flag=opt_flag, debug_flag=debug_flag,
                   gcc_extra_flags=gcc_extra_flags)
    print("Mojo JIT REPL - type 'exit' or 'quit' to exit")
    print("(Note: Each expression is independently compiled)")
    print()

    while True:
        try:
            line = input(">>> ")
            if not line.strip():
                continue
            if line.lower() in ('exit', 'quit'):
                break

            try:
                # Wrap the expression in a function and call it
                # Check if line is a print call - if so, just execute it directly
                if line.strip().startswith('print('):
                    wrapped_code = f"""def _repl_expr():
    {line}

_repl_expr()
"""
                else:
                    wrapped_code = f"""def _repl_expr():
    result = {line}
    print(result)

_repl_expr()
"""
                jit.compile_and_execute(wrapped_code)
            except Exception as e:
                print("Error:", e)

        except KeyboardInterrupt:
            print("\nInterrupt")
            break
        except EOFError:
            print()
            break

    jit.cleanup()

def run_repl():
    """Interactive REPL for Mojo code."""
    try:
        from fire_compiler import py_tokenize, Parser
        from myinterpreter import Interpreter
    except ImportError as e:
        print(f"Error: Could not import interpreter components: {e}")
        return

    interpreter = Interpreter(filename=None, argv=['<stdin>'])
    print("Mojo REPL - type 'exit' or 'quit' to exit")
    print()

    while True:
        try:
            # Read
            line = input(">>> ")
            if not line.strip():
                continue
            if line.lower() in ('exit', 'quit'):
                break

            # Eval
            try:
                tokens = py_tokenize(line)
                stmts = Parser(tokens).parse_module()

                # Print results for expressions
                for stmt in stmts:
                    result = interpreter.execute(stmt)
                    # If it's an expression statement with a result, print it
                    if result is not None and not isinstance(result, str):
                        print(result)
            except Exception as e:
                print("Error:", _format_error_message(e))

        except KeyboardInterrupt:
            print("\nInterrupt")
            break
        except EOFError:
            print()
            break

def jit_compile_and_execute(input_file: str, src: str, opt_flag=None, debug_flag=None,
                            program_args=None, auto_gpu=True, gcc_extra_flags=None):
    """JIT compile and execute Mojo source code for ARM64.
    
    Returns True on success, False on failure.
    """
    jit = None
    try:
        from jit.arm64 import ARM64JIT
        jit = ARM64JIT(opt_flag=opt_flag, debug_flag=debug_flag, auto_gpu=auto_gpu,
                       gcc_extra_flags=gcc_extra_flags)
        return bool(jit.compile_and_execute(src, filename=input_file, program_args=program_args))
    except Exception as e:
        print(f"JIT error: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc(file=sys.stderr)
        return False
    finally:
        # The JIT's scratch dir (mojo_jit_*) is removed here: the REPL path
        # (run_jit_repl) already calls cleanup() after its loop; a one-shot
        # JIT run used to leak the directory per invocation.
        if jit is not None:
            jit.cleanup()

def link_executable(objs, exe_file, extra_ldflags=None, cxx=False):
    """Run the final link step for an executable — factored out of
    build_executable so the exact link-driver-selection logic is reusable by
    any caller linking in a non-gcc-compiled object (e.g. a C++-derived
    generator-coroutine object from the coroutine codegen path — see
    build_config.find_gxx()'s docstring; not yet produced by any real build,
    this milestone is toolchain plumbing only).

    cxx=True selects g++ (find_gxx()) as the link driver instead of gcc for
    just this invocation. Every individual .c/.ci compile step upstream is
    unaffected — only the final link driver choice changes. Defaults to
    cxx=False (gcc), so build_executable's ordinary all-C link is unchanged."""
    driver = _GXX_BIN if cxx else _GCC_BIN
    # fire_runtime.c uses math functions (pow, rint, nearbyint, floor, fmod, etc.)
    # so -lm is always needed when linking with the Mojo runtime.
    ldflags = ['-lm'] + list(extra_ldflags or [])
    link_cmd = [driver, "-o", exe_file] + list(objs) + ldflags
    return subprocess.run(link_cmd, capture_output=True, text=True)


def build_executable(input_file: str, src: str, output: str = None,
                     opt_flag: str = None, debug_flag: str = None,
                     quiet: bool = False, gcc_extra_flags=None,
                     auto_gpu: bool = True, gpu_target: str = "metal") -> bool:
    """Compile Mojo source to executable using GIMPLE codegen.

    **Every intermediate goes in a scratch directory this call OWNS, beside the
    artifact and removed on both returns.** That is a change: the five
    intermediates (the generated `.ci`, the module `.o`, the runtime `.o`, the
    generator `.cpp` and its `.o`, plus the coro/async/optional-unit objects)
    used to be named after the input file's basename in the PROCESS's working
    directory, and only a caller who passed `work_dir` got them anywhere else.
    `fire.py build` did not, so building one file left up to five files in
    wherever the user happened to be standing — measured, `python3
    test_py314_full.py` from the repository root leaves
    `grammar_snippet_gen.cpp` there, and two such files were committed before
    `.gitignore` covered the pattern.

    The collision half is the one that was a wrong ANSWER rather than litter:
    two builds of two modules that share a basename (`a/gen.py` and
    `b/gen.py`) both wrote `gen.ci`, `gen.o` and `gen_gen.cpp` into one shared
    directory with no lock, and `tools/suite.py` runs jobs `-j18` from a common
    checkout. The directory is derived from `output` — the path the caller asked
    for — so two builds with two outputs cannot meet, and it is DETERMINISTIC
    rather than a `mkdtemp`, so a given input and output still compile the same
    bytes (the `.ci` path reaches the binary through `-g3`'s debug info, and a
    random directory there would make every build of the same program a
    different binary).

    With no `output` the executable is the input's basename in the CWD, so the
    scratch is `./.<stem>.build` and is still removed: the litter is gone
    whether or not `-o` was passed.

    `work_dir` is GONE rather than kept as an override, because a parameter with
    one meaning in three call sites and a second meaning in the fourth is how the
    fourth got this wrong — and its two callers (`jit/arm64.py`,
    `test_module_cache.py`) both passed a `TemporaryDirectory`, which is exactly
    what the default now is.
    """
    stem = os.path.splitext(os.path.basename(input_file))[0] or 'main'
    # Resolved BEFORE the scratch directory: with no `output` the executable IS
    # the stem, in the CWD, and the scratch goes beside it.
    exe_file = output if output else stem
    scratch = os.path.join(os.path.dirname(os.path.abspath(exe_file)),
                           f".{stem}.build")
    try:
        os.makedirs(scratch, exist_ok=True)
    except OSError as e:
        print(f"Error building: cannot create the build directory "
              f"{scratch}: {e}", file=sys.stderr)
        return False
    basename = os.path.join(scratch, stem)
    # Default to a debuggable unoptimized build; -O*/-g* on the command line override.
    # -ftrivial-auto-var-init=zero: matches Makefile's stage2/mojo build (see
    # its own comment there for the full story) — the generated .ci reads
    # some `char *` locals before every codegen path has assigned them (a
    # real self-hosted metadata-dict/AST-field type-inference gap). Without
    # this flag GCC leaves such a read as uninitialized-stack garbage, a
    # flaky SIGSEGV whenever the resulting binary runs its OWN compiled
    # codegen (MOJO_NO_SHIM=1) — e.g. `mojoc` built via this same
    # build_executable path (Makefile's `mojoc` target), which had no
    # hardening flag at all before this fix and crashed on even a trivial
    # `def main(): print(42)` under MOJO_NO_SHIM=1. Zero-init makes the read
    # well-defined (NULL), which the codegen's own `_ptr_slot_in_range`
    # guard already treats as "no known type" and falls back on safely.
    cg_flags = [opt_flag or "-O0", debug_flag or "-g2", "-ftrivial-auto-var-init=zero"]
    # Whitelisted extra gcc flags (-march=native, -flto, -fno-math-errno, ...):
    # forwarded to every compile below. The -flto subset must ALSO reach the
    # final link (an -flto compile linked without -flto just links the
    # unoptimized fat objects' fallbacks), so it is split out for link_executable.
    _lto_link_flags = [f for f in (gcc_extra_flags or []) if f.startswith('-flto')]
    if gcc_extra_flags:
        cg_flags += list(gcc_extra_flags)
    try:
        import gimple_codegen

        # Resolve paths relative to mojo-reference directory
        script_dir = os.path.dirname(os.path.abspath(__file__))
        runtime_dir = os.path.join(script_dir, 'runtime')
        runtime_src = os.path.join(runtime_dir, 'fire_runtime.c')

        # Generate GIMPLE code (output C code, compile with -fgimple)
        # do_imports=True: inline transitive closure for a standalone binary
        #
        # Milestone B (C++20-coroutine generator codegen): a module that
        # mentions `yield` at all MIGHT contain a generator this codegen can
        # now compile natively (gimple_codegen.compile_to_gimple_with_cpp) —
        # cheaply pre-screened by module_may_have_supported_generator so the
        # overwhelmingly common case (no `yield` anywhere) keeps using the
        # existing CAS-cached compile_to_gimple_cached path completely
        # unchanged. cpp_code is '' whenever there's no ACTUAL supported
        # generator (module mentions `yield` but it's an unsupported shape,
        # or a false-positive textual match) — same single-.o build below.
        cpp_code = ''
        sibling_cpp_objs = []
        _async_rt_needed: list = []
        if gimple_codegen.module_may_have_supported_generator(src, filename=input_file):
            c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
                src, do_imports=True, filename=input_file,
                link_objects_out=sibling_cpp_objs,
                async_runtime_out=_async_rt_needed,
                auto_gpu=auto_gpu, gpu_target=gpu_target)
        else:
            c_code = gimple_codegen.compile_to_gimple_cached(
                src, do_imports=True, filename=input_file, auto_gpu=auto_gpu, gpu_target=gpu_target)
        ci_file = basename + ".ci"
        with open(ci_file, "w") as f:
            f.write(c_code)

        # Get Python include directory
        py_cflags = subprocess.run(
            ["python3-config", "--cflags"],
            capture_output=True, text=True, check=True
        ).stdout.strip().split()

        # Compile to object file with -fgimple for GIMPLE code generation
        o_file = f"{basename}.o"
        # py_cflags (from python3-config) includes -Wall; -Wno-* flags must come AFTER -Wall to take effect
        compile_cmd = [_GCC_BIN] + cg_flags + ["-fgimple", "-I", runtime_dir] + py_cflags + (gcc_extra_flags or []) + ["-c", "-o", o_file, "-x", "c", ci_file]
        result = subprocess.run(compile_cmd, capture_output=True, text=True)
        if result.returncode != 0:
            print(f"Compilation failed: {result.stderr}", file=sys.stderr)
            return False

        # Compile runtime
        runtime_o = f"{basename}_runtime.o"
        runtime_cmd = [_GCC_BIN] + cg_flags + ["-I", runtime_dir] + py_cflags + (gcc_extra_flags or []) + ["-c", "-o", runtime_o, runtime_src]
        result = subprocess.run(runtime_cmd, capture_output=True, text=True)
        if result.returncode != 0:
            print(f"Runtime compilation failed: {result.stderr}", file=sys.stderr)
            return False

        # Milestone B: this module contains at least one supported generator
        # — compile its companion .cpp (Milestone A's g++ plumbing) into its
        # OWN object file and link it in alongside the ordinary -fgimple .o
        # (Milestone A's link_executable(cxx=True) selects g++ as the final
        # link driver so the C++ runtime/coroutine-support symbols resolve;
        # every individual .c/.ci compile step above is completely
        # unaffected — cxx=True only changes the driver for this final link).
        # Otherwise (the overwhelming common case) extra_objs/cxx_link stay
        # at their defaults and this is byte-for-byte the pre-Milestone-B
        # single-.o build.
        extra_objs = []
        cxx_link = False
        if cpp_code:
            cpp_file = f"{basename}_gen.cpp"
            with open(cpp_file, "w") as f:
                f.write(cpp_code)
            gen_o = f"{basename}_gen.o"
            cpp_cmd = ([_GXX_BIN] + cg_flags +
                       ["-std=c++20", "-I", runtime_dir, "-c", "-o", gen_o, cpp_file])
            result = subprocess.run(cpp_cmd, capture_output=True, text=True)
            if result.returncode != 0:
                print(f"Generator (.cpp) compilation failed: {result.stderr}", file=sys.stderr)
                return False
            extra_objs = [gen_o]
            cxx_link = True

        # The 4th coroutine-code source (see
        # _compile_imported_module's capture in gimple_gen_resolve.py):
        # transitively-imported sibling modules' own top-level generator/
        # async functions. Their coroutine units were already compiled to
        # CAS-cached objects during generation above; the client .o's .c
        # side references their __mojogen_<mod>_<fn>_* symbols, so without
        # linking them the build dies with undefined symbols exactly as if
        # no companion unit existed (bugs/
        # COMPILE_FAIL_Tools_cases_generator_parser.md — lexer.py's
        # tokenize(), reached only through parsing.py's own `import lexer`,
        # never by this root module). Each is a g++-compiled object, so
        # their presence requires a C++-aware final link for the same
        # reason a non-empty companion .cpp does above.
        for sibling_obj in sibling_cpp_objs:
            if sibling_obj not in extra_objs:
                extra_objs.append(sibling_obj)
                cxx_link = True

        # Step B (compiled-path async/await codegen): the generated
        # .c/.ci preamble includes <fire_async_runtime.h> exactly when
        # gimple_codegen's async pre-pass actually compiled at least one
        # `async def` (see GimpleGen.gen_module's
        # "if self._supported_async:" preamble block) — a reliable
        # textual proxy for "does this build need Step A's scheduler
        # linked in", same cheap-textual-check spirit as
        # module_may_have_supported_generator's own pre-scan, just
        # applied to the ALREADY-GENERATED C instead of the raw source
        # (no separate flag threaded out of gen_module needed). Compiled
        # with g++ (same toolchain as the generator .cpp unit, and for
        # the same reason: real C++20 coroutines), linked in as its own
        # object file alongside fire_runtime.o and the generator/async
        # .cpp unit's own object.
        #
        # This block used to sit inside `if cpp_code:` and test only the
        # ROOT module's C. That misses a sibling async unit: when the
        # root module has no generator of its own (`cpp_code` empty, no
        # header in its C) but a transitively-imported module contributed
        # a cpp_async sibling object, that object references
        # `mojo_async_schedule_ready` / `mojo_dyn_async_register` /
        # `mojo_dyn_async_lookup` / `mojo_dyn_async_unregister` — all
        # defined in runtime/fire_async_runtime.cpp — and the link died
        # with them undefined (measured on the self-host build:
        # undefined symbols from a CAS cpp_async sibling object).
        # driver.py's link-mode path checks its own module's C at top
        # level for the same reason; here the sibling objects are the
        # other place the reference can come from, so their presence
        # admits the runtime too. Linking it when no sibling actually
        # references it costs one extra object file and nothing else.
        if 'fire_async_runtime.h' in c_code or sibling_cpp_objs:
            async_rt_src = os.path.join(runtime_dir, 'fire_async_runtime.cpp')
            async_rt_o = f"{basename}_async_runtime.o"
            art_cmd = ([_GXX_BIN] + cg_flags +
                       ["-std=c++20", "-I", runtime_dir, "-c", "-o", async_rt_o, async_rt_src])
            result = subprocess.run(art_cmd, capture_output=True, text=True)
            if result.returncode != 0:
                print(f"Async runtime compilation failed: {result.stderr}", file=sys.stderr)
                return False
            extra_objs.append(async_rt_o)
            cxx_link = True

        # A3 stack-switch coroutine runtime (doc/COROUTINE.html): the
        # generated .c calls __mgco_<g>_* / __mojo_coro_* / __mojo_gen_*
        # whenever gimple_gen_coro lowered a generator this way. Compile +
        # link the small runtime (Layer 1 shim + Layer 2 + arch Layer 3).
        #
        # The mixed-backend `asyncio.run` bridge is part of the same runtime
        # and must trigger it too: `asyncio.run(f())` over a C++20-lowered
        # async def rewrites to calls to __mojo_async_run_gen /
        # __mojo_gen_retval (coro.py's asyncio.run rewrite), and
        # fire_coro_gen.c holds the only implementations that can drive a
        # C++-coroutine handle (dyn-ops registry + scheduler pointers;
        # __mojo_async_run_gen's mixed-backend branch). Without the two
        # names below in the trigger set the runtime is never linked, the
        # unknown-name path's weak "unavailable in compiled mode" stub for
        # the same calls is then the ONLY definition in the link, and a weak
        # definition satisfies the executable's own references at static
        # link — so the program prints "<name>: unavailable in compiled
        # mode", returns 0 and exits 0: a silent wrong answer (measured on
        # the variadic case of test_asyncio_run_module_scope_regress.py
        # through this pipeline, the shape gate 288caa85c6 fell back to).
        # With the runtime linked, its strong definitions win over the weak
        # stubs at link time.
        if ('__mgco_' in c_code or '__mojo_coro_yield_i' in c_code
                or '__mojo_gen_throw' in c_code
                or '__mojo_async_run_gen' in c_code
                or '__mojo_gen_retval' in c_code):
            import target_arch as _ta
            # The file is chosen by the target arch AND the host's container:
            # the aarch64 switch is Mach-O, so an ELF host takes the portable
            # unit (target_arch.coro_ctx_source; same decision as the dylib
            # build, which is why it is not spelled out here).
            _arch_src = _ta.coro_ctx_source()
            for _cs in ('fire_coro_gen.c', 'fire_coro.c', 'fire_async_sched.c', _arch_src):
                _co = f"{basename}_{os.path.splitext(_cs)[0]}.o"
                _cc = [_GCC_BIN, *cg_flags, '-I', runtime_dir] + py_cflags + (gcc_extra_flags or []) + ['-c', '-o', _co,
                       os.path.join(runtime_dir, _cs)]
                _r = subprocess.run(_cc, capture_output=True, text=True)
                if _r.returncode != 0:
                    print(f"coro runtime compile failed ({_cs}): {_r.stderr}", file=sys.stderr)
                    return False
                extra_objs.append(_co)

        # Link executable with CPython runtime. `exe_file` was resolved at the
        # top, before the scratch directory: with no `output` it is the stem in
        # the CWD, NOT `basename`, which now lives in the scratch directory.
        # Get Python library path
        try:
            configdir = subprocess.run(
                ["python3-config", "--configdir"],
                capture_output=True, text=True, check=True
            ).stdout.strip()
            # Find the Python dylib/so by glob — version-agnostic
            import glob
            ext = "dylib" if _IS_DARWIN else "so"
            matches = glob.glob(os.path.join(configdir, f"libpython3*.{ext}"))
            if not matches:
                # Fall back to parent lib dir
                lib_dir = os.path.dirname(configdir)
                while lib_dir and lib_dir != os.path.dirname(lib_dir):
                    matches = glob.glob(os.path.join(lib_dir, f"libpython3*.{ext}"))
                    if matches:
                        break
                    lib_dir = os.path.dirname(lib_dir)
            py_lib = matches[0] if matches else ""

            py_ldflags = [f"-L{configdir}", "-ldl", py_lib, "-lm"]
            if _IS_DARWIN:
                py_ldflags.append("-framework")
                py_ldflags.append("CoreFoundation")
        except:
            py_ldflags = []

        # 512MB main-thread stack (default is 8MB) -- same flag/rationale as
        # driver.py's link-mode path: the self-hosted compiler's own regex
        # engine and generic AST walkers (_walk_ast_into) are deeply
        # CPS-recursive, and an 8MB stack overflows (SIGSEGV, no diagnostic)
        # partway through a real MOJO_NO_SHIM=1 --dump-full self-compile.
        # `fire.py build` links via THIS path (build_executable), not
        # driver.py's, so it needs its own copy of the flag.
        if _IS_DARWIN:
            py_ldflags += ['-Wl,-stack_size,0x20000000']
        else:
            py_ldflags += ['-Wl,-z,stacksize=536870912']

        # Optional runtime units (build_config's registry -- see
        # build_config.py's own header, where the bug is described).
        # runtime/ holds
        # six C units and only fire_runtime.c was in a build path, while the
        # headers of the other four are `#include`d into EVERY generated TU
        # (module_gen.py's preamble) and all their signatures sit in
        # gimple_codegen._KNOWN_SIGS. So a program calling mojo_sqlite3_open
        # saw a prototype, compiled clean, and died at link with
        # `Undefined symbols ... _mojo_sqlite3_open`. Same probe as the three
        # blocks above -- does the generated C reference this unit's
        # namespace? -- and for the same reason: a program that never
        # mentions sqlite must not drag libsqlite3 onto its link line. After
        # py_ldflags is built, because the link libraries join it.
        for _unit in referenced_optional_runtime_units(c_code, runtime_dir):
            _u_src = optional_unit_source(_unit, runtime_dir)
            _u_o = f"{basename}_{_unit}_rt.o"
            # Per-unit compiler and flags, not the build-wide gcc: the Metal
            # unit is Objective-C (the generated .ci is gimple C, so this is
            # the only place Metal can be reached) and needs clang + ARC. The
            # ordinary C units take the default path unchanged.
            _u_cc = optional_unit_cc(_unit) or _GCC_BIN
            _u_c = [_u_cc] + cg_flags + optional_unit_cc_flags(_unit) + [
                "-I", runtime_dir] + py_cflags + (gcc_extra_flags or []) + [
                "-c", "-o", _u_o, _u_src]
            _r = subprocess.run(_u_c, capture_output=True, text=True)
            if _r.returncode != 0:
                print(optional_unit_compile_failed(_unit, _u_src, _r.stderr),
                      file=sys.stderr)
                return False
            extra_objs.append(_u_o)
            py_ldflags += optional_unit_libs(_unit)

        result = link_executable([o_file, runtime_o] + extra_objs, exe_file,
                                 py_ldflags + _lto_link_flags, cxx=cxx_link)
        if result.returncode != 0:
            print(f"Linking failed: {result.stderr}", file=sys.stderr)
            return False

        # Make executable
        os.chmod(exe_file, 0o755)
        if not quiet:
            print(f"Built: {exe_file}")
        return True

    except Exception as e:
        print(f"Error building: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc(file=sys.stderr)
        return False

    finally:
        # Every `return False` above lands here too, which is the point: a
        # failed build that kept its scratch would be the same litter this
        # function just stopped doing, and a sweep's failures are most of its
        # builds. `ignore_errors` because a scratch we cannot delete must not
        # turn a successful build into a failed one — the caller has its answer
        # either way, and the directory is named `.`+stem+`.build` so what is
        # left is visible and attributable.
        # `FIRE_KEEP_BUILD_SCRATCH=1` keeps it, so a build that fails at the gcc step leaves its
        # `<stem>.ci` to read (the error names a line of that file, which is gone otherwise).
        # Put `-o` under a durable directory when using it: `/tmp` is cleared about daily.
        if not os.environ.get('FIRE_KEEP_BUILD_SCRATCH'):
            shutil.rmtree(scratch, ignore_errors=True)


def closure_has_stub_definition(c_code):
    """True when a generated `.ci` artifact defines a weak "unavailable in
    compiled mode" stub: a function whose definition line carries the
    `mojo_print ((char *)"<name>: unavailable in compiled mode` body.

    The match is on a stub DEFINITION, not on the bare phrase. The phrase also
    appears as text in every closure that contains this file (its own string
    literals land in the artifact's `_slit_N` string pool) and in embedded
    docstrings; neither is a stub a call can reach. Every emitter writes a stub
    as one line that begins with `__attribute__((weak))`, which is what the
    `.*` anchors on, and a `_slit` or docstring line has no such prefix. One
    regex search is a single pass over the artifact and does not split it into
    a 120 MB line list."""
    return re.search(
        r'__attribute__\(\(weak\)\).*mojo_print ?\(\(char \*\)"[^"\n]*: '
        r'unavailable in compiled mode', c_code) is not None


def main():
    # Pull -O*/-g* codegen flags and --backend out of argv first so they
    # may appear anywhere. backend selects the codegen path: 'gimple'
    # (default) vs 'arm64' (formal arm64 codegen + Mach-O, no gimple).
    opt_flag, debug_flag, gcc_extra_flags, rest = _extract_codegen_flags(sys.argv[1:])
    backend_explicit = _backend_was_explicit(sys.argv[1:])
    backend, rest = _extract_backend(rest)
    formal, prove, check_contracts, loop_invariants, opt, rest = \
        _extract_formal_flags(rest)
    # --no-gpu: turn off auto-offload of recognised parallel loop nests. Marked
    # @gpu/@kernel code is unaffected. Extracted here, alongside the other
    # flags, so it is stripped from argv before `program_args = sys.argv[2:]`
    # and never reaches the executed program as an argument of its own.
    auto_gpu, rest = _extract_gpu_flags(rest)
    gpu_target, accelerator_given, rest = _extract_gpu_target(rest)
    emit, rest = _extract_emit(rest)
    sanitize, rest = _extract_sanitize(rest)
    diagnostic_format, rest = _extract_diagnostic_format(rest)
    rest = _extract_use_mlir_diagnostics(rest, diagnostic_format)
    werror, rest = _extract_werror(rest)
    if formal and not backend_explicit:
        # --formal alone means the arm64 formal backend, but an explicit
        # --backend wins: `build --formal --backend=x86_64` is how the x86-64
        # path is asked for, and it must not be silently rewritten here.
        backend = 'arm64'
    if sanitize and backend in ('arm64', 'x86_64'):
        # The formal backends do not run through driver.compile_program at
        # all, so the flag would do nothing. Refuse by name rather than
        # silently produce an unsanitized image.
        print(f"error: --sanitize {sanitize} is supported only by the gimple "
              f"backend; the {backend} backend has no sanitizer instrumentation",
              file=sys.stderr)
        sys.exit(2)
    if gcc_extra_flags and backend in ('arm64', 'x86_64'):
        # Same shape: the formal backends emit their own machine code and
        # never invoke gcc, so -march/-flto/... would be silently dropped.
        # Refuse by name; the flags are a gimple-backend (gcc) feature.
        print(f"error: extra gcc flags ({' '.join(gcc_extra_flags)}) are "
              f"supported only by the gimple backend; the {backend} backend "
              f"does not invoke gcc", file=sys.stderr)
        sys.exit(2)
    sys.argv = [sys.argv[0]] + rest

    # --target-accelerator and --emit choose what `build` produces. Every other
    # mode runs or dumps on the host and would silently ignore them, which is
    # the quiet host run these spellings exist to replace, so refuse them.
    if (accelerator_given or bool(emit)) and sys.argv[1:2] != ['build']:
        print(f"{_tool_name()}: --target-accelerator and --emit apply to `build` "
              "only; other modes run on the host", file=sys.stderr)
        sys.exit(2)

    # `--emit asm` writes PTX text and never a binary, so a sanitizer on the
    # same line would instrument nothing: refuse the combination instead of
    # answering an ASan request with an unsanitized artifact.
    if sanitize and emit:
        print(f"error: --sanitize {sanitize} cannot be combined with "
              f"--emit {emit}: --emit produces no binary to instrument",
              file=sys.stderr)
        sys.exit(2)

    # No arguments: run REPL
    if len(sys.argv) < 2:
        if sanitize:
            print(f"error: --sanitize {sanitize} applies to a compiled build; "
                  "the REPL has no AddressSanitizer", file=sys.stderr)
            sys.exit(2)
        run_repl()
        return

    # Check for help
    if sys.argv[1] in ('-v', '--version', 'version'):
        try:
            from version import version
            print(f"{_tool_name()} {version()}")
        except Exception:
            print(f"{_tool_name()} unknown")
        return

    if sys.argv[1] in ('-h', '--help', 'help'):
        print(_usage_text())
        return

    # Check for repl command
    if sys.argv[1] == 'repl':
        if sanitize:
            print(f"error: --sanitize {sanitize} applies to a compiled build; "
                  "the REPL has no AddressSanitizer", file=sys.stderr)
            sys.exit(2)
        # Check if --jit flag is present for JIT REPL
        if '--jit' in sys.argv:
            sys.argv.remove('--jit')
            run_jit_repl(opt_flag, debug_flag, gcc_extra_flags)
        else:
            run_repl()
        return

    # Check for JIT flag
    jit = '--jit' in sys.argv
    if jit:
        sys.argv.remove('--jit')
        # If --jit is the only argument, run JIT REPL
        if len(sys.argv) < 2:
            if sanitize:
                print(f"error: --sanitize {sanitize} applies to a compiled "
                      "build; the REPL has no AddressSanitizer",
                      file=sys.stderr)
                sys.exit(2)
            run_jit_repl(opt_flag, debug_flag, gcc_extra_flags)
            return

    # Check for run command — explicitly selects the interpreter (myinterpreter.py),
    # bypassing the default's compile-then-run attempt via driver.compile_program.
    # Real Mojo's own `mojo run <file>` also "builds and executes" rather than
    # interpreting (there's no separate interpreter in real Mojo) — but this
    # project has two real implementations (compiled and interpreted) worth
    # comparing directly, so `run` here means "run through the interpreter" and
    # `build`/the bare-filename default mean "run through the compiler".
    run_interp = False
    if sys.argv[1] == 'run':
        run_interp = True
        sys.argv.pop(1)

    if sanitize and (run_interp or jit):
        # Both select a path with no compiled client at all (the interpreter,
        # and the JIT's own in-process compile), so instrumenting either is
        # not what this flag does. Refuse rather than silently ignore it.
        where = '`run` uses the interpreter' if run_interp else '--jit compiles in-process'
        print(f"error: --sanitize {sanitize} instruments a compiled build; "
              f"{where}, which has no AddressSanitizer", file=sys.stderr)
        sys.exit(2)

    # Check for build command
    build = False
    build_output = None
    build_link_dylibs = []
    if sys.argv[1] == 'build':
        build = True
        sys.argv.pop(1)
        build_output = _pop_flag_value(sys.argv, '-o')
        # Formal libraries this program links against: `fire build --formal
        # --link-dylib <path>`, repeatable. Each library's export manifest
        # says which bare callee names it exports and under what symbol, so a
        # cross-module call becomes a real dependency instead of a BL against
        # a symbol nothing defines (which builds, then dies in dyld at launch).
        build_link_dylibs = []
        while '--link-dylib' in sys.argv:
            i = sys.argv.index('--link-dylib')
            if i + 1 >= len(sys.argv):
                print(f"{_tool_name()} build: --link-dylib needs a .dylib path",
                      file=sys.stderr)
                sys.exit(2)
            build_link_dylibs.append(sys.argv[i + 1])
            del sys.argv[i:i + 2]

    # --sanitize is carried into driver.compile_program, which serves `build`
    # and the bare compile-and-run. Every other compile command below
    # (dylib/precompile) or a --dump-full pass would drop it silently.
    if sanitize and not build:
        _cmd = sys.argv[1] if len(sys.argv) > 1 else ''
        if _cmd in ('precompile', 'dylib') or '--dump-full' in sys.argv:
            print(f"error: --sanitize {sanitize} applies to `build` or a bare "
                  f"compile-and-run, not `{_cmd or '--dump-full'}`; no "
                  "sanitized artifact was produced", file=sys.stderr)
            sys.exit(2)

    # -n is the formal backend's entry-argument flag (the X0 value the startup
    # stub hands the entry function). Take it from the CLI's own portion of the
    # command line — before the input file — and reject it on the gimple
    # backend, where there is no such stub and it would silently do nothing.
    if not formal and '-n' in sys.argv[1:_first_input_index(sys.argv)]:
        print(f"{_tool_name()}: -n is the formal backend's entry-argument flag "
              "(X0) and requires --formal", file=sys.stderr)
        sys.exit(2)
    formal_test_input = _pop_test_input(sys.argv)

    # precompile: parse a package directory and write a .mojoc signature
    # artifact (no codegen/compilation). Used by the mojoc import diagnostics
    # path to carry signatures across a source-deleted boundary.
    if sys.argv[1] == 'precompile':
        sys.argv.pop(1)
        pre_out = _pop_flag_value(sys.argv, '-o')
        pre_inputs = [a for a in sys.argv[1:] if not a.startswith('-')]
        if not pre_inputs or pre_out is None:
            print(f"{_tool_name()} precompile: usage: precompile <pkg-dir> -o <out>.mojoc",
                  file=sys.stderr)
            sys.exit(2)
        from mojo.middle import mojoc_artifact
        mojoc_artifact.write_artifact(pre_inputs[0], pre_out)
        return

    # Check for dylib command: compile one or more .mojo LIBRARY modules
    # (no main()/top-level entry point needed — same "library module" shape
    # every stdlib file already compiles as) into a single, standalone,
    # self-contained shared library (.dylib on macOS, .so elsewhere),
    # callable directly from C/C++ via its plain C ABI. This is exactly
    # build_stdlib_dylib.build() — already used internally to compile the
    # whole stdlib as one dylib — exposed as a first-class command instead
    # of only being reachable by hand-importing build_stdlib_dylib.py. See
    # driver.compile_dylib's own docstring for the full design. Takes
    # multiple input files (unlike `build`, which takes exactly one) so
    # several library modules can be bundled into one output dylib.
    if sys.argv[1] == 'dylib':
        sys.argv.pop(1)
        dylib_output = _pop_flag_value(sys.argv, '-o')
        dylib_inputs = sys.argv[1:]
        if formal_test_input is not None:
            print("%s dylib --formal: -n does not apply - a dylib has no entry stub to pass an argument to" % _tool_name(), file=sys.stderr)
            sys.exit(2)
        if not dylib_inputs:
            print(f"{_tool_name()} dylib: at least one .mojo file is required",
                  file=sys.stderr)
            sys.exit(1)
        # `--backend` is a GLOBAL flag, extracted above, and this command never
        # read it: `compile_formal_dylib` defaults to `arch="arm64"` and the
        # proof generator is arm64-only, so `dylib --formal --backend=x86_64`
        # built an ARM64 image and printed `Built:` -- measured 2026-10-03 on
        # `def triple(n): return n * 3`, both files `Mach-O 64-bit dynamically
        # linked shared library arm64`.  That is the silent-wrong-answer shape,
        # and it is worse on this command than elsewhere because the whole
        # subject is a PER-EXPORT contract: a reader measuring the x86-64
        # boundary (bugs/FORMAL_dylib_export_loops_and_frame_bounds.md §OPUS-6)
        # would get an arm64 answer and conclude "the same argument applies",
        # which is precisely the hypothesis the document says must not be
        # assumed.  So refuse it, and name what is missing.
        #
        # The `--formal` in the condition is what makes the sentence below TRUE.
        # This guard used to fire on the `--backend` value alone, so it also fired
        # for `dylib --no-prove --backend=x86_64` — and its own diagnostic ends
        # "For a x86_64 library without a contract, drop --formal: `dylib
        # --no-prove` is that", which is the command already running. Measured on
        # `master` at `77b24183`:
        #
        #   $ fire.py dylib --no-prove --backend=x86_64 -o zz.dylib m.mojo
        #   fire dylib --formal: x86_64 has no per-export contract ... drop
        #   --formal: `dylib --no-prove` is that.                      [exit 2]
        #
        # and the second guard took `--no-prove --backend=arm64` too, so there
        # was NO command line that produced an x86-64 formal library at all, only
        # the python call behind one (`formal.build.compile_formal_dylib`). A
        # consumer of a dylib is exactly who cannot use that.
        if formal and backend not in ('gimple', 'arm64'):
            print(f"{_tool_name()} dylib --formal: {backend} has no per-export "
                  f"contract, so there is nothing --formal could prove. Two "
                  f"separate things, and keeping them apart is the point: the "
                  f"IMAGE for {backend} builds (arch is honoured by the code "
                  f"generator), while the CONTRACT is arm64-only -- its "
                  f"emitter is formal/arm64_proof_gen.py "
                  f"(generate_dylib_proof) and `DylibExport` in "
                  f"lib/ProofLib.lean is stated over the arm64 machine "
                  f"(arm64_go_exit, arm64_step, arm64_runs). So this is a "
                  f"missing GENERATOR, not a missing request. For a "
                  f"{backend} library without a contract, drop --formal: "
                  f"`dylib --no-prove` is that. For the x86-64 PROGRAM path, "
                  f"which does have a generator "
                  f"(formal/x86_64_proof_gen.py), use "
                  f"`build --formal --backend=x86_64`.",
                  file=sys.stderr)
            sys.exit(2)
        # A `--backend` on this command names a FORMAL library's architecture,
        # and there is nothing else it could mean: without `--formal` this
        # command is the gimple/C path, which compiles through gcc for the
        # HOST's architecture and has no `--backend` at all. So the refusal that
        # used to sit here -- "`--backend=arm64` without `--formal` is refused,
        # because 'the gimple path for arm64' is right by coincidence on an arm64
        # host and silently wrong on any other" -- was refusing the one reading
        # of the flag that was left, and it fired for `--backend=x86_64` too, so
        # no command line produced an x86-64 formal library at all. Measured on
        # `master` at `77b24183`, both exits 2 with a message contradicting the
        # flag that was passed:
        #
        #   $ fire.py dylib --no-prove --backend=x86_64 -o zz.dylib m.mojo
        #   fire dylib --formal: x86_64 has no per-export contract ... For a
        #   x86_64 library without a contract, drop --formal: `dylib
        #   --no-prove` is that.                                    <-- the command
        #
        # The branch above is what that sentence promises, and it now delivers.
        dylib_arch = 'arm64' if backend == 'gimple' else backend
        if formal or backend != 'gimple':
            _fb = _load_formal_build()
            try:
                result = _fb.compile_formal_dylib(
                    dylib_inputs, output=dylib_output, arch=dylib_arch,
                    prove=prove, check=prove,
                    check_contracts=check_contracts,
                    loop_invariants=loop_invariants)
            except Exception as e:
                print(f"formal dylib: {e}", file=sys.stderr)
                sys.exit(1)
            print(f"Built: {result['path']}")
            contracts = _contract_note(result, check_contracts)
            if contracts:
                print(contracts)
            if result.get("proof_path"):
                cached = " (verified from cache)" if result.get("proof_cached") else ""
                print(f"Proof: {result['proof_path']}{cached}{_sorry_note(result)}")
            sys.exit(0)
        if gcc_extra_flags:
            # build_stdlib_dylib's flag/key plumbing does not take extra gcc
            # flags yet; refusing beats silently building without them.
            print(f"error: extra gcc flags ({' '.join(gcc_extra_flags)}) are "
                  f"not supported by the dylib build yet", file=sys.stderr)
            sys.exit(2)
        import driver
        rc = driver.compile_dylib(dylib_inputs, output=dylib_output, opt_flag=opt_flag)
        sys.exit(rc)

    if sys.argv[1] == 'formalbuild':
        # Removed rather than aliased: `build --formal` is the same code path
        # (see _formal_executable), so there is nothing left to forward to.
        tool = _tool_name()
        print(f"{tool} formalbuild: removed. Use: {tool} build --formal "
              "[-n <int>] [-o <out>] <file.mojo>", file=sys.stderr)
        sys.exit(2)

    dump_full = '--dump-full' in sys.argv
    dump = '--dump' in sys.argv
    dump_serial = '--serial' in sys.argv
    # Strip flags from sys.argv so input_file = sys.argv[1] works.
    # sys.argv.remove() is broken in the compiled binary (list method
    # dispatch fails), so rebuild the list instead -- via an explicit
    # imperative loop, NOT a list comprehension (`[a for a in sys.argv
    # if a not in (...)]`): a real, ASan-couldn't-catch, lldb-couldn't-
    # catch, lookslikeUB bug (2026-09-20) where the flag's POSITION in
    # argv determined whether this crashed (`--dump file.mojo` crashed
    # ~75% of runs; `file.mojo --dump` never did) -- reproducible only
    # under a genuinely raw, uninstrumented run, never under lldb or
    # AddressSanitizer (both changed memory layout enough to avoid
    # whatever this reads). Never fully root-caused at the instruction
    # level; rewriting the filter as a plain loop sidesteps it, matching
    # this project's established fallback for comprehension-shaped
    # self-hosted bugs elsewhere (see gimple_gen_infra.py's own history
    # of comprehension/generator-narrowing gaps).
    if dump_full or dump:
        _filtered_argv = []
        for a in sys.argv:
            if a not in ('--dump-full', '--dump', '--serial'):
                _filtered_argv.append(a)
        sys.argv = _filtered_argv

    if len(sys.argv) < 2:
        run_repl()
        return

    input_file = sys.argv[1]
    # Everything after the input file is the executed program's own argv,
    # not a fire.py flag — keep it isolated from fire.py's own CLI parsing.
    program_args = sys.argv[2:]

    # Bootstrap case: if interpreting a .py file with 'repl' next arg,
    # modify sys.argv so the interpreted code will run repl on next main() call
    if input_file.endswith('.py') and len(sys.argv) > 2 and sys.argv[2] == 'repl':
        sys.argv = [sys.argv[0], 'repl']

    try:
        with open(input_file) as f:
            src = f.read()
        # Strictly UTF-8 (a coding cookie is not honoured). The self-built text
        # read keeps any bytes, so decode them once more.
        src.encode('utf-8').decode('utf-8')
    except UnicodeDecodeError:
        print(f"compile_to_gimple failed: {input_file}: the source is not "
              f"valid UTF-8", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Error reading {input_file}: {e}", file=sys.stderr)
        # Nonzero: this used to `return`, i.e. exit 0, so every caller that
        # shells out to fire.py (make targets, CI, the formal sweep) saw a
        # *successful* build of a file that was never read — a missing input
        # silently "passed".
        sys.exit(1)

    # If JIT requested, compile and execute
    if jit:
        ok = jit_compile_and_execute(input_file, src, opt_flag, debug_flag,
                                     program_args, auto_gpu=auto_gpu,
                                     gcc_extra_flags=gcc_extra_flags)
        sys.exit(0 if ok else 1)

    # If build requested, compile to executable. backend='arm64' routes through
    # formal.build (no driver, no gimple); 'gimple' uses the module-cache system
    # (link mode + per-import dylibs + CAS + reflection) with inline fallback.
    if build:
        if backend != 'gimple' and (accelerator_given or bool(emit)):
            print(f"{_tool_name()} build: --target-accelerator and --emit need the "
                  f"gimple backend, not --backend={backend}", file=sys.stderr)
            sys.exit(2)
        if emit:
            # `--emit asm`: the device kernels' PTX on stdout. Never a binary,
            # and never a run: the program is parsed and its kernels emitted.
            if gpu_target != 'nvidia':
                print(f"{_tool_name()} build: --emit asm needs an NVIDIA target "
                      "(--target-accelerator nvidia:sm_<n>)", file=sys.stderr)
                sys.exit(2)
            _emit_nvidia_asm(src, input_file, auto_gpu)
            sys.exit(0)
        if backend in ('arm64', 'x86_64'):
            sys.exit(_formal_executable(
                input_file, build_output,
                10 if formal_test_input is None else formal_test_input,
                prove, run_it=False, link_dylibs=build_link_dylibs,
                arch=backend, check_contracts=check_contracts,
                loop_invariants=loop_invariants, opt=opt))

        if static_gate(src, input_file, werror):
            sys.exit(1)
        try:
            import driver
            rc = driver.compile_program(
                input_file, src, output=build_output, run=False,
                opt_flag=opt_flag, debug_flag=debug_flag, auto_gpu=auto_gpu,
                gpu_target=gpu_target, sanitize=sanitize,
                gcc_extra_flags=gcc_extra_flags)
        except Exception as e:
            if _is_build_failure(e):
                # The link-mode build ran and its own step failed (a link, or
                # an optional runtime unit). That is the build's answer. A
                # second pipeline linking the same output path would be a
                # different binary reported as success.
                print(e, file=sys.stderr)
                sys.exit(1)
            if _is_user_diagnostic(e):
                print(f"Error building: {e}", file=sys.stderr)
                sys.exit(1)
            # An internal driver exception (not a build step's failure): the
            # inline pipeline may still build the program. Say so, with the
            # primary failure, so the fallback's `Built:` is not the only news.
            print(f"warning: link-mode build raised {type(e).__name__}: {e}; "
                  "trying the inline pipeline", file=sys.stderr)
            rc = None
        if rc is None:
            if sanitize:
                # build_executable is a DIFFERENT pipeline with no sanitizer
                # support; falling back would answer an ASan request with a
                # plain binary, which is the silent-wrong-answer shape.
                print(f"error: --sanitize {sanitize} build failed; refusing "
                      "to fall back to an unsanitized build", file=sys.stderr)
                sys.exit(1)
            success = build_executable(input_file, src, output=build_output,
                                       opt_flag=opt_flag, debug_flag=debug_flag,
                                       auto_gpu=auto_gpu, gpu_target=gpu_target,
                                       gcc_extra_flags=gcc_extra_flags)
            rc = 0 if success else 1
        sys.exit(rc)

    # If --dump-full requested, generate single .ci with transitive closure (for bootstrap).
    # arm64 backend has no gimple .ci — skip gimple entirely (no import).
    if dump_full:
        basename = os.path.splitext(os.path.basename(input_file))[0]
        if backend == 'arm64':
            # arm64 formal backend: no gimple .ci artifact. Emit a small
            # listing so callers still get a backend-specific .ci-shaped file.
            stmts = _parse_arm64_module(src, input_file)
            funcs = [s.name for s in stmts if type(s).__name__ == 'FunctionDef']
            with open(basename + ".ci", "w") as f:
                f.write(f"# arm64 backend dump-full\n")
                func_str = ", ".join(funcs) if funcs else "(none)"
                f.write("# functions: " + func_str + "\n")
            print("✓ Generated " + basename + ".ci (arm64 backend listing)", file=sys.stderr)
            return
        import gimple_codegen
        _companion_out = []
        c_code = gimple_codegen.compile_to_gimple_parallel_frozen(
            src, do_imports=True, filename=input_file, auto_gpu=auto_gpu, gpu_target=gpu_target,
            companion_out=_companion_out)
        f_out = open(basename + ".ci", "w")
        f_out.write(c_code)
        f_out.close()
        print("✓ Generated " + basename + ".ci", file=sys.stderr)
        # The closure may contain C++20-coroutine units (the contextlib
        # host shim's nested async callbacks) whose definitions live in a
        # companion .cpp the single-.ci entry cannot inline -- the .ci
        # carries extern declarations for them, so bootstrap's stage2 link
        # (`make stage2/mojo`) compiles this sidecar with g++ and links it
        # beside the .ci. Written beside the .ci under the link-mode
        # companion's own name; removed when this dump produced none, so a
        # stale sidecar from an earlier dump in this directory can never be
        # linked into a closure that no longer references it.
        _companion_text = _companion_out[0] if _companion_out else ''
        _companion_path = basename + "_gen.cpp"
        if _companion_text.strip():
            _cf = open(_companion_path, "w")
            _cf.write(_companion_text)
            _cf.close()
            print("✓ Generated " + _companion_path, file=sys.stderr)
        elif os.path.exists(_companion_path):
            os.unlink(_companion_path)
        # A weak "unavailable in compiled mode" stub is the emitter's
        # by-design degrade for a call it cannot lower. It is invisible in the
        # artifact's verdict: the dump exits 0 and prints only the line above,
        # while every CALLER of the dump (bootstrap's stage2/stage3 binaries
        # above all) links against the stub and reads its `0`. So the one
        # place that knows the artifact also knows this, and says it: the
        # bootstrap jobs' `reject=CLOSURE_INCOMPLETE` matches this line.
        if closure_has_stub_definition(c_code):
            print("closure: " + basename + ".ci carries an unavailable in "
                  "compiled mode stub", file=sys.stderr)
        return

    # If --dump requested, generate .tok, .ast, .ci, .pyi files
    if dump:
        basename = os.path.splitext(os.path.basename(input_file))[0]
        # Each artifact below is independently best-effort (one failing
        # shouldn't stop the others from being generated), but a failure is
        # a real bug, not just diagnostic noise — track it so the process
        # exits nonzero instead of always reporting success. Callers that
        # want to keep going across many files (e.g. the Makefile's stage2/
        # stage3 dump loops) collect these failures across the whole run
        # and fail at the end, rather than stopping after the first file.
        any_failed = False
        try:
            # gimple_codegen is only imported for the gimple backend; arm64
            # never touches it (and never imports driver either).
            gimple_codegen = None
            if backend != 'arm64':
                import gimple_codegen

            # Tokenize ONCE and reuse for both .tok and .ast: these used to
            # call py_tokenize(src) independently, each re-running the full
            # O(source length) tokenizer pass over the same source a second
            # time for no reason (confirmed via a real call-count profile
            # while chasing the stage2-bootstrap performance blowup - see
            # doc/PLAN.md - self-hosted --dump of fire.py itself was making
            # tens of millions of calls into runtime allocators for a ~900KB
            # file; this was one concrete, provable contributor, though not
            # the whole story). Parsing (.ast) still gets its own try/except
            # so a parse failure doesn't take .tok down with it.
            try:
                from fire_compiler import py_tokenize
                tokens = py_tokenize(src)
            except Exception as e:
                print("Warning: Could not generate .tok: " + str(e), file=sys.stderr)
                print("Warning: Could not generate .ast: " + str(e), file=sys.stderr)
                any_failed = True
                tokens = None

            if tokens is not None:
                try:
                    # Format tokens for consistent output (fire_compiler.format_token:
                    # a typed top-level function, so the self-hosted binary reads
                    # `tok.kind` as the string it is).
                    from fire_compiler import format_token
                    formatted = [format_token(t) for t in tokens]
                    with open(basename + ".tok", "w") as f:
                        f.write("[" + ", ".join(formatted) + "]")
                except Exception as e:
                    print("Warning: Could not generate .tok: " + str(e), file=sys.stderr)
                    any_failed = True

                try:
                    from fire_compiler import Parser
                    ast = Parser(tokens).with_filename(input_file).parse_module()
                    with open(basename + ".ast", "w") as f:
                        f.write(repr(ast))
                except Exception as e:
                    print("Warning: Could not generate .ast: " + str(e), file=sys.stderr)
                    any_failed = True

            # Generate C intermediate (with transitive imports)
            # NOTE: call compile_to_gimple directly — compile_to_gimple_cached
            # imports cas.py which depends on CPython stdlib (hashlib, subprocess)
            # that the compiled binary can't run.
            # arm64 backend: skip gimple .ci entirely (no gimple_codegen import).
            if backend != 'arm64':
                try:
                    c_code = gimple_codegen.compile_to_gimple(
                        src, do_imports=False, filename=input_file,
                        auto_gpu=auto_gpu, gpu_target=gpu_target)
                except Exception as e:
                    print("compile_to_gimple failed: " + str(e), file=sys.stderr)
                    _print_dump_traceback()
                    c_code = ''
                    any_failed = True
                with open(basename + ".ci", "w") as f:
                    f.write(c_code)
            else:
                # arm64 formal backend: .ci is a small function listing, not C.
                try:
                    stmts = _parse_arm64_module(src, input_file)
                    funcs = [s.name for s in stmts if type(s).__name__ == 'FunctionDef']
                    with open(basename + ".ci", "w") as f:
                        f.write(f"# arm64 backend dump\n")
                        func_str = ", ".join(funcs) if funcs else "(none)"
                    f.write("# functions: " + func_str + "\n")
                except Exception as e:
                    print("arm64 .ci generation failed: " + str(e), file=sys.stderr)
                    _print_dump_traceback()
                    any_failed = True

            # Generate Python interface stub
            with open(basename + ".pyi", "w") as f:
                f.write("# Type stubs for " + basename + "\n")

        except Exception as e:
            print("Error generating dump files: " + str(e), file=sys.stderr)
            _print_dump_traceback()
            any_failed = True
        if any_failed:
            sys.exit(1)
        return

    # `fire run <file>`: force the interpreter, no compile attempt at all.
    if run_interp:
        interpret_and_execute(src, filename=input_file, argv=[input_file] + program_args,
                          diagnostic_format=diagnostic_format, werror=werror)
        return

    # Default for a .mojo program: compile and run it through the module-cache
    # system (link mode + per-import dylibs + CAS + reflection). Fall back to the
    # interpreter if it can't produce a binary. arm64 backend: build via
    # formal.build only — never import driver/gimple (codesign may still
    # block execution; that is deferred).
    if input_file.endswith('.mojo'):
        if backend in ('arm64', 'x86_64'):
            # Bare `fire --formal f.mojo` (and `fire --backend=arm64 f.mojo`)
            # compile AND run, exactly like a bare `fire f.mojo` on the gimple
            # backend; `fire build --formal` compiles and stops. The x86_64
            # image is a Mach-O and runs under Rosetta (see
            # _formal_run_argv).
            sys.exit(_formal_executable(
                input_file, None,
                10 if formal_test_input is None else formal_test_input,
                prove, run_it=True, arch=backend,
                check_contracts=check_contracts,
                loop_invariants=loop_invariants, opt=opt))
        if static_gate(src, input_file, werror):
            sys.exit(1)
        try:
            import driver
            rc = driver.compile_program(
                input_file, src, run=True, opt_flag=opt_flag,
                debug_flag=debug_flag, program_args=program_args,
                auto_gpu=auto_gpu, sanitize=sanitize,
                gcc_extra_flags=gcc_extra_flags)
        except Exception as e:
            if _is_build_failure(e):
                print(e, file=sys.stderr)
                sys.exit(1)
            if _is_user_diagnostic(e):
                print(f"Error: {e}", file=sys.stderr)
                sys.exit(1)
            if sanitize:
                # Interpreting instead would answer an ASan run request with
                # an uninstrumented execution.
                print(f"Error: {e}", file=sys.stderr)
                sys.exit(1)
            print(f"driver error, interpreting instead: {e}", file=sys.stderr)
            rc = None
        if rc is not None:
            sys.exit(rc)
        if sanitize:
            print(f"error: --sanitize {sanitize} build failed; refusing to "
                  "interpret instead", file=sys.stderr)
            sys.exit(1)

    # Otherwise interpret as Mojo
    interpret_and_execute(src, filename=input_file, argv=[input_file] + program_args,
                          diagnostic_format=diagnostic_format, werror=werror)

if __name__ == '__main__':
    main()
