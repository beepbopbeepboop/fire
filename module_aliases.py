"""The ONE table of public module-name aliases this tree honours.

Some public module spellings do not exist as source in the Mojo stdlib
checkout this compiler is built against, yet programs (and the Modular test
corpus) import them. `max.gpu.host` is the GPU host surface Modular publishes;
the checked-out stdlib moved that package to `max` and no longer carries
`std.gpu.host` at all (its own parser emits `unable to locate module 'gpu'`
for the old spelling). This tree keeps a host-side stand-in for the surface
under the canonical `std.gpu.host` name, so the alias belongs here rather
than in either engine's resolver:

  * `fire_compiler.py` applies it while PARSING an import, so both paths —
    `fire.py run` (the interpreter) and `fire.py <file>` (the compiled
    backend) — see the canonical name. One spelling in the AST is what keeps
    module qualifiers and the interpreter/compiled-path shims identical;
  * `module_loader.py` maps the canonical name to the compiled path's shim
    source (see `_HOST_SHIM_SOURCES` there), which is what makes the compiled
    backend able to inline a real definition instead of reporting
    `unable to locate module`.

Deliberately a LEAF module (no imports from this project), like
`stdlib_path.py`: it is imported by the parser, which the self-hosted build
compiles, so it must not drag anything else into that closure.
"""

# Public spelling -> the module this tree implements it as.
MODULE_ALIASES = {
    # Modular's public GPU host package. The interpreter's
    # `_MojoDeviceContext`/`DeviceBuffer`/`GPUInfo` shims and the compiled
    # path's `runtime/host_shims/std_gpu_host.mojo` are all keyed on the
    # canonical spelling below.
    'max.gpu.host': 'std.gpu.host',
    # The per-architecture descriptor submodule (`A100`, `GPUInfo`). Its own
    # canonical name, not a prefix rewrite: the table is exact spellings only,
    # so `max.gpu.host` above does not reach `max.gpu.host.info`.
    'max.gpu.host.info': 'std.gpu.host.info',
}


def canonical_module_name(module_name: str) -> str:
    """`module_name` with a public alias resolved, else unchanged.

    Exact spellings only: a relative import (`from .max.gpu.host import x`)
    names a sibling package, not Modular's public module, and must not be
    rewritten."""
    if module_name in MODULE_ALIASES:
        return MODULE_ALIASES[module_name]
    return module_name
