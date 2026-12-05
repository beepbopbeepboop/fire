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
) -> None:
    """Link object files into a Mach-O executable using clang.

    Args:
        obj_files: List of .o file paths to link
        output: Output executable path
        dylibs: List of dicts with 'install_name' and 'symbols' keys
        entry: Entry point symbol name (default: __module_body__)
        arch: Target architecture (arm64 or x86_64)
        runtime_obj: Path to fire_runtime.o (compiled from runtime/fire_runtime.c)
    """
    if dylibs is None:
        dylibs = []

    # Build the clang command
    cmd = ["clang", "-o", output, *obj_files]

    # Add linked dylibs
    for d in dylibs:
        install_name = d["install_name"]
        if install_name.startswith("@rpath/"):
            # For formal dylibs, add -L for the directory and -l for the name
            # The install_name is like @rpath/libfoo.dylib
            # We need to find where it actually is on disk
            lib_name = os.path.basename(install_name)
            if lib_name.startswith("lib") and lib_name.endswith(".dylib"):
                lib_short = lib_name[3:-6]  # strip "lib" and ".dylib"
                # The dylibs are in the same directory as the output
                dylib_dir = os.path.dirname(output)
                cmd.extend(["-L", dylib_dir, "-l", lib_short])
        else:
            # System dylib like libSystem
            cmd.extend(["-l", install_name])

    # Linker flags matching gimple backend
    # -no_pie is deprecated for arm64 on macOS 15+, so we omit it
    # The default is PIE which is fine for our use case
    cmd.extend([
        "-Wl,-dead_strip",       # Remove unused code
        "-Wl,-export_dynamic",   # Export all symbols
        f"-Wl,-e,_{entry}",      # Entry point (Mach-O adds leading _)
    ])

    # Link against libSystem for printf, malloc, etc.
    # This is the macOS equivalent of -lc on Linux
    cmd.extend(["-lSystem"])

    # Add runtime object if provided
    if runtime_obj and os.path.exists(runtime_obj):
        cmd.insert(-len(obj_files) - 1, runtime_obj)  # Insert before obj_files

    # Add framework if needed (for Foundation etc.)
    # cmd.extend(["-framework", "Foundation"])

    # Run clang
    print(f"DEBUG link_with_clang: cmd={' '.join(cmd)}", file=sys.stderr)
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"clang link failed: {result.stderr}")
    # Note: code signing is done by _publish_signed_image in build.py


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


def get_runtime_object_path() -> str:
    """Get the path to the pre-compiled fire_runtime.o, compiling if needed.

    Uses a cached object file in the build directory.
    """
    import hashlib

    # Find the runtime directory
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    runtime_dir = os.path.join(base, "runtime")
    runtime_c = os.path.join(runtime_dir, "fire_runtime.c")

    # Hash the source to detect changes
    with open(runtime_c, "rb") as f:
        source_hash = hashlib.sha256(f.read()).hexdigest()[:16]

    # Cache in ~/.gmojo/runtime_objs/
    cache_dir = os.path.expanduser("~/.gmojo/runtime_objs")
    os.makedirs(cache_dir, exist_ok=True)
    obj_path = os.path.join(cache_dir, f"fire_runtime_{source_hash}.o")

    if not os.path.exists(obj_path):
        cmd = ["clang", "-c", runtime_c, "-o", obj_path, "-O2"]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(f"Failed to compile fire_runtime.c: {result.stderr}")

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