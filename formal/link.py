"""System linker (clang/ld64) invocation for the formal backend.

Replaces the manual Mach-O linker by emitting object files and using
the system linker for final linking, exactly like the gimple backend does.
"""

import os
import subprocess
import sys
import tempfile
from typing import List, Optional


def link_with_clang(
    obj_files: List[str],
    output: str,
    dylibs: List[dict] = None,
    entry: str = "__module_body__",
    arch: str = "arm64",
    runtime_obj: str = None,
    data_base: int = None,
) -> None:
    """Link object files into a Mach-O executable using clang.

    Args:
        obj_files: List of .o file paths to link
        output: Output executable path
        dylibs: List of dicts with 'install_name', 'path', and 'symbols' keys
        entry: Entry point symbol name (default: __module_body__)
        arch: Target architecture (arm64 or x86_64)
        runtime_obj: Path to fire_runtime.o (compiled from runtime/fire_runtime.c)
    """
    if dylibs is None:
        dylibs = []

    # Build the clang command
    if arch == "arm64":
        cmd = ["clang", "-arch", "arm64", "-o", output, *obj_files]
    else:
        cmd = ["clang", "-arch", "x86_64", "-o", output, *obj_files]
    # The runtime object goes in with the other objects, BEFORE any of the
    # multi-word `-Wl` groups below: a `-Wl,-segaddr __DATA <addr>` group split
    # by an object file makes ld read that file as the segment name
    # ("-segaddr: not a hexadecimal number").
    if runtime_obj and os.path.exists(runtime_obj):
        cmd.append(runtime_obj)
    else:
        cmd.append(get_runtime_object_path(arch))

    # Add linked dylibs
    rpath_dirs = set()
    for d in dylibs:
        install_name = d["install_name"]
        dylib_path = d.get("path")
        # Formal dylibs have a 'path' field pointing to the actual dylib file
        # System dylibs only have an install_name (like "libSystem" or "System")
        if dylib_path and os.path.exists(dylib_path):
            # Formal dylib: link directly against the dylib file
            cmd.append(dylib_path)
            # Add rpath so the executable can find the dylib at runtime
            rpath_dirs.add(os.path.dirname(dylib_path))
        else:
            # System dylib like libSystem
            cmd.extend(["-l", install_name])

    # Add rpath for formal dylibs so they can be found at runtime
    for rpath_dir in rpath_dirs:
        cmd.extend(["-Wl,-rpath", rpath_dir])

    # Linker flags matching gimple backend
    cmd.extend([
        # "-Wl,-dead_strip",       # Remove unused code -- DISABLED: breaks entry point symbol resolution
        "-Wl,-export_dynamic",   # Export all symbols
        f"-Wl,-e,{entry}",       # Entry point (symbol name as-is, no extra underscore)
    ])
    # The formal codegen emits addresses as ABSOLUTE values biased for
    # `TEXT_BASE`/`GLOBALS_VM` (x86-64 `_lea_abs`, the `string_cells` stores,
    # the call stubs), which a position-independent image defeats: under ASLR
    # every such address points outside the mapped image and the program dies
    # with SIGBUS on its first data reference. A non-PIE image has no slide,
    # which is the layout the code was emitted for; the caller also re-emits at
    # the address `__text` actually lands at (`macho_text_vmaddr`), because
    # ld64's header size is not the codegen's `extern_entry_offset`.
    cmd.append("-Wl,-no_pie")
    if arch == "arm64":
        # ld64 automatically ad-hoc signs every arm64 image it produces, and
        # that signature covers the (random) LC_UUID -- so re-deriving the uuid
        # from the image bytes (`macho._stamp_content_uuid`) would hash the
        # linker's own random signature, and two builds of one input would
        # still differ. The publish step signs the finished file
        # (`build._publish_signed_image`), so the linker's copy is not needed.
        cmd.append("-Wl,-no_adhoc_codesign")
    if data_base is not None:
        # The module-global data image is emitted into the object's __data;
        # place the segment at the address every slot access was computed
        # from (`build.globals_base`). Without this the segment lands after
        # __TEXT at an address no emitted instruction knows.
        # `-segaddr __DATA <addr>` is three argv words; clang's `-Wl,a,b,c`
        # passes them as flags, so each goes through its own `-Wl,`.
        cmd.extend(["-Wl,-segaddr", "-Wl,__DATA", "-Wl," + hex(data_base)])
        _keep_data_section_root(cmd)

    # Note: libSystem is automatically linked by macOS linker for undefined symbols
    # like getrlimit, printf, etc. Explicit -lSystem causes duplicate library warning.
    # The runtime object file already has the necessary undefined references.


    # Add framework if needed (for Foundation etc.)
    # cmd.extend(["-framework", "Foundation"])

    # Run clang
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"clang link failed: {result.stderr}")
    # Note: code signing is done by _publish_signed_image in build.py


def _keep_data_section_root(cmd: list) -> None:
    """Append the `-u` that keeps this image's `__mojodata` section.

    The formal codegen addresses its `__DATA` slot words with absolute
    immediates and page deltas (a non-PIE contract), so the object carries NO
    relocation into the data section and `-dead_strip` has no reason to keep
    it. Measured on `def deep(n)`, whose whole data is the reserved stack-floor
    words: the linked image had no `__mojodata` section at all, the guard's
    load read whatever the runtime object had left at that address, and a
    runaway recursion went back to being a bare SIGSEGV. `-u` names the
    section's start symbol as an undefined reference, which roots its atom.
    """
    from formal import model as M
    from formal.macho_object import macho_symbol_name
    cmd.append("-Wl,-u," + macho_symbol_name(M.DATA_START_SYMBOL))

def compile_runtime_object(runtime_dir: str = None) -> str:
    """Compile fire_runtime.c to an object file.

    Returns the path to the compiled .o file.
    """
    if runtime_dir is None:
        # Find the runtime directory relative to this file
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        runtime_dir = os.path.join(base, "runtime")

    runtime_c = os.path.join(runtime_dir, "fire_runtime.c")
    if not os.path.exists(runtime_c):
        raise FileNotFoundError(f"fire_runtime.c not found at {runtime_c}")

    # Compile to object file in a temp location
    with tempfile.NamedTemporaryFile(suffix=".o", delete=False) as f:
        obj_path = f.name

    cmd = ["clang", "-c", runtime_c, "-o", obj_path, "-O2"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        os.unlink(obj_path)
        raise RuntimeError(f"Failed to compile fire_runtime.c: {result.stderr}")

    return obj_path


def get_runtime_object_path(arch: str = "arm64", for_dylib: bool = False) -> str:
    """Get the path to the pre-compiled fire_runtime.o, compiling if needed.

    Uses a cached object file in the build directory.
    
    If `for_dylib` is True, compiles without constructor functions (which would
    otherwise be collected into the dylib's __init_offsets section by the linker).
    """
    import hashlib

    # Find the runtime directory
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    runtime_dir = os.path.join(base, "runtime")
    runtime_c = os.path.join(runtime_dir, "fire_runtime.c")

    # Every file the runtime includes is part of the object, so the key is the
    # runtime's own fingerprint and not the one .c file.
    import cas
    source_hash = hashlib.sha256(
        f"{cas.runtime_fingerprint()} {arch} {for_dylib}".encode()
    ).hexdigest()[:16]

    # Cache in ~/.gmojo/runtime_objs/
    cache_dir = os.path.expanduser("~/.gmojo/runtime_objs")
    os.makedirs(cache_dir, exist_ok=True)
    suffix = "_dylib" if for_dylib else ""
    obj_path = os.path.join(cache_dir, f"fire_runtime_{arch}{suffix}_{source_hash}.o")

    if not os.path.exists(obj_path):
        # On macOS arm64, the default architecture is arm64, so we don't need -arch
        # On macOS x86_64 (Rosetta), we need -arch x86_64
        # On Linux, we don't need -arch
        if sys.platform == "darwin" and arch == "x86_64":
            cmd = ["clang", "-arch", "x86_64", "-c", runtime_c, "-o", obj_path, "-O2"]
        else:
            cmd = ["clang", "-c", runtime_c, "-o", obj_path, "-O2"]
        # For dylibs, disable constructor functions to prevent them from being
        # collected into the dylib's __init_offsets section
        if for_dylib:
            cmd.insert(-1, "-DNO_CONSTRUCTORS=1")
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(f"Failed to compile fire_runtime.c for {arch}: {result.stderr}")

    return obj_path


def build_executable_from_objects(
    obj_files: List[str],
    output: str,
    dylibs: List[dict] = None,
    entry: str = "__module_body__",
    arch: str = "arm64",
) -> bytes:
    """High-level function to link objects and return the signed binary.

    Returns the binary bytes for verification.
    """
    runtime_obj = get_runtime_object_path()
    link_with_clang(obj_files, output, dylibs, entry, arch, runtime_obj)

    with open(output, "rb") as f:
        return f.read()


def link_dylib_with_clang(
    obj_files: List[str],
    output: str,
    dylibs: List[dict] = None,
    install_name: str = "",
    arch: str = "arm64",
    runtime_obj: str = None,
    exports: list = None,
    mod_init_addrs: list = None,
    mod_init_syms: list = None,
    data_base: int = None,
) -> None:
    """Link object files into a Mach-O dylib using clang.

    Args:
        obj_files: List of .o file paths to link
        output: Output dylib path
        dylibs: List of dicts with 'install_name', 'path', and 'symbols' keys
        install_name: The dylib's install name (e.g., @rpath/libfoo.dylib)
        arch: Target architecture (arm64 or x86_64)
        runtime_obj: Path to fire_runtime.o (compiled from runtime/fire_runtime.c)
        exports: List of exported symbols (each dict has 'symbol' key with Mach-O name)
        mod_init_addrs: List of module initializer addresses
    """
    if dylibs is None:
        dylibs = []
    if exports is None:
        exports = []
    if mod_init_addrs is None:
        mod_init_addrs = []
    if mod_init_syms is None:
        mod_init_syms = []

    # Build the clang command for dylib
    if arch == "arm64":
        cmd = ["clang", "-arch", "arm64", "-dynamiclib", "-o", output, *obj_files]
    else:
        cmd = ["clang", "-arch", "x86_64", "-dynamiclib", "-o", output, *obj_files]
    # See the executable twin: the runtime object goes in with the objects,
    # before any multi-word `-Wl` group. In the dylib path the dependency
    # dylibs are appended after it; argument order is irrelevant to ld as long
    # as flags stay whole.
    if runtime_obj and os.path.exists(runtime_obj):
        cmd.append(runtime_obj)
    else:
        cmd.append(get_runtime_object_path(arch, for_dylib=True))

    # Set the install name
    if install_name:
        cmd.extend(["-install_name", install_name])

    # Add linked dylibs
    rpath_dirs = set()
    for d in dylibs:
        dylib_path = d.get("path")
        if d.get("forward"):
            # The back edge of an import cycle: bound at load time, against
            # whatever image of the process defines it.
            cmd.extend(f"-Wl,-U,_{sym}" for sym in sorted(d.get("symbols")))
        elif dylib_path and os.path.exists(dylib_path):
            # Formal dylib: link directly against the dylib file
            cmd.append(dylib_path)
            # Add rpath so the dylib can find its dependencies at runtime
            rpath_dirs.add(os.path.dirname(dylib_path))
        else:
            # System dylib like libSystem
            install = d.get("install_name", "")
            if install:
                cmd.extend(["-l", install])

    # Add rpath for formal dylibs so they can be found at runtime
    for rpath_dir in rpath_dirs:
        cmd.extend(["-Wl,-rpath", rpath_dir])

    # Create exported symbols list file
    # We need to export only the module's symbols, not runtime symbols
    export_symbols = []
    for exp in exports:
        symbol = exp.get("symbol")
        if symbol:
            # The symbol in the object file has a leading underscore added by macho_symbol_name
            # But the export trie expects the C name (without leading underscore)
            # The linker's -exported_symbols_list expects the symbol names as they appear
            # in the object file (with leading underscore for C symbols)
            from formal.macho_object import macho_symbol_name
            export_symbols.append(macho_symbol_name(symbol))
    
    # Also export the module initializer(s) if present. An
    # `-exported_symbols_list` entry MUST be a symbol the object defines, and
    # the names are not all `__module_body__`: a library built from several
    # sources has one body per source (`__module_body__`, then
    # `__module_body____ov2`, ...) and the floor initializer has its own label.
    # `info["mod_init_syms"]` is the list `info["mod_init_addrs"]` was built
    # from, so the two cannot disagree. Exporting them is also what keeps
    # `-dead_strip` from removing the bodies: the address array is data, so the
    # linker sees no reference to the code.
    if mod_init_addrs:
        from formal.macho_object import macho_symbol_name as _msn
        if mod_init_syms:
            for _mis in mod_init_syms:
                export_symbols.append(_msn(_mis))
        else:
            export_symbols.append("__module_body__")
    
    # Write exported symbols list to a temp file
    import tempfile
    with tempfile.NamedTemporaryFile(mode='w', suffix='.exports', delete=False) as f:
        exports_file = f.name
        for sym in sorted(set(export_symbols)):
            f.write(sym + "\n")
    
    try:
        # Linker flags: export only the specified symbols
        cmd.extend([
            # "-Wl,-dead_strip",       # Remove unused code -- DISABLED: breaks entry point symbol resolution
            "-Wl,-exported_symbols_list," + exports_file,
        ])
        # NOT `-no_pie`. A dylib is never MH_PIE in either form, and dyld slides
        # it regardless; its code is re-emitted at the __text address this link
        # measured (`build._text_actual`), not at a fixed one. The flag did
        # real damage here: with `-no_pie` ld64 places a dylib's `__got` in
        # `__DATA` instead of `__DATA_CONST` (measured: identical header flags,
        # identical __TEXT vmaddr 0, the GOT segment alone differs), so a
        # library that calls out lost the read-only GOT that `ld` gives the
        # same object (test_formal_dylib.py, "the dylib's mach header flags and
        # stub/GOT metadata match ld").
        if arch == "arm64":
            # ld64 automatically ad-hoc signs every arm64 image it produces,
            # and that signature covers the (random) LC_UUID -- so re-deriving
            # the uuid from the image bytes (`macho._stamp_content_uuid`) would
            # hash the linker's own random signature, and two builds of one
            # input would still differ. The publish step signs the finished
            # file (`build._publish_signed_image`), so this copy is not needed.
            cmd.append("-Wl,-no_adhoc_codesign")
        if data_base is not None:
            # `-segaddr __DATA <addr>` is three argv words; clang's `-Wl,a,b,c`
            # passes them as flags, so each goes through its own `-Wl,`.
            cmd.extend(["-Wl,-segaddr", "-Wl,__DATA", "-Wl," + hex(data_base)])
        _keep_data_section_root(cmd)


        # Note: For dylibs, we don't set an entry point (-e flag)
        # Module initializers are handled via __init_offsets section

        # Run clang
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(f"clang link failed: {result.stderr}")
    finally:
        try:
            os.unlink(exports_file)
        except OSError:
            pass