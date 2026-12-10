"""Host-side stand-in for Modular's per-architecture GPU descriptor submodule,
on the COMPILED path: `from max.gpu.host.info import A100`.

The counterpart of the interpreter's `_MOJO_A100` / `_MojoGPUInfo` in
`myinterpreter.py` (keep the two in step). `module_aliases.py` canonicalises
`max.gpu.host.info` to `std.gpu.host.info`, and `module_loader.py`'s
`_HOST_SHIM_SOURCES` maps that name to this file, so both the from-import and
the plain-import spellings inline this real definition.

SCOPE: this names the NVIDIA target `compile_offload_bundle_order` passes to
`compile_info[..., target=A100.target]`. It describes a target; it does not
compile for one. There is no accelerator in this tree.
"""


struct GPUTarget:
    """The vendor and architecture a compile target names. Renders as
    `vendor:arch`, e.g. `nvidia:sm_80`."""

    var vendor: String
    var arch: String

    def __init__(out self, vendor: String, arch: String):
        self.vendor = vendor
        self.arch = arch

    def __str__(self) -> String:
        return self.vendor + ":" + self.arch


struct GPUInfo:
    """A named GPU descriptor: its name, its programming API, and the target
    it compiles for."""

    var name: String
    var api: String
    var target: GPUTarget

    def __init__(out self, name: String, api: String, target: GPUTarget):
        self.name = name
        self.api = api
        self.target = target


var A100 = GPUInfo("A100", "cuda", GPUTarget("nvidia", "sm_80"))
