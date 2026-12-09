"""Host-side stand-in for Modular's GPU host surface, on the COMPILED path.

Modular publishes this surface as `max.gpu.host` (an alias of the canonical
`std.gpu.host` spelling this tree uses; see `module_aliases.py` and
`module_loader.py`'s `_HOST_SHIM_SOURCES`). The Mojo stdlib checkout this
compiler is built against moved that package into `max`, so there is no
`std/gpu` source to compile — this file is the compiled backend's stand-in,
the counterpart of the interpreter's `_MojoDeviceContext` / `DeviceBuffer`
shims in `myinterpreter.py`.

SCOPE: this tree has no GPU device backend, so constructing a DeviceContext
is supported and touching a device is not — the launch entry points
(`enqueue_function`, `compile_function`) deliberately do not exist here, so
using them is a compile error rather than a silent no-op. That is part 3's
work (MAX host runtime), not part 3a's; part 3a's contract is only that the
`max.gpu.host` import RESOLVES and the host types are constructible.

Supported spellings on the compiled path: `from max.gpu.host import NAME`
and the plain `import max.gpu.host as m` + `m.NAME`. The compiled backend
inlines a shim source in both forms (a host shim is in-tree source, keyed
by `module_loader.host_shim_source`, not a stdlib-dylib member), so field
stores and methods are the real definitions either way.
"""


struct DeviceContext:
    """Host-side context handle. `device_id` is recorded but no device is
    opened; there is no accelerator in this tree."""

    var device_id: Int

    def __init__(out self, device_id: Int = 0):
        self.device_id = device_id

    def name(self) -> String:
        """The context's human-readable name, as the interpreter's
        `_MojoDeviceContext.name` reports it."""
        return "CPU (simulated, no GPU backend)"

    def synchronize(self):
        """No device work can be outstanding, so this is a no-op."""
        pass


struct DeviceBuffer:
    """Host-side stand-in for a device allocation. Only the requested size is
    recorded: nothing is transferred, because there is no device to transfer
    to."""

    var size: Int

    def __init__(out self, size: Int = 0):
        self.size = size
