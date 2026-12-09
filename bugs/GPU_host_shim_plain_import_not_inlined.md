# GPU: a plain `import` of an in-tree host-shim module is not inlined (compiled path)

## Symptom

On the COMPILED path, a plain module import of a host-shim module
(`import max.gpu.host as mgh` / `import std.gpu.host as gh`) does not compile
the shim's source into the binary, so attribute access on the module handle
is refused at run time:

    $ python3 fire.py build -o /tmp/p .tmp/probe_plain2.mojo   # built, exit 0
    $ /tmp/p
    Unhandled exception: NotImplementedError: std.gpu.host.DeviceContext:
    module 'std.gpu.host' is not compiled into this binary

The same file with the from-import spelling is fully correct — the struct's
field store and its method are the real definitions:

    from max.gpu.host import DeviceContext, DeviceBuffer
    def main():
        ctx = DeviceContext(7)
        print('id', ctx.device_id)     # id 7
        print('name', ctx.name())      # name CPU (simulated, no GPU backend)

That is the entire acceptance surface of part 3a (the Modular cases import
`from max.gpu.host import DeviceContext`), which is why this is filed
separately rather than blocking it.

## What this is NOT

Not a silent value. The runtime deliberately raises the "not compiled into
this binary" NotImplementedError for an attribute read on an uncompiled
module marker (`runtime/fire_runtime.c:17234`, reached via
`mojo/backend_gimple/emit_methods.py`'s `_uncompiled_module_marker`),
so nothing is wrong-answered. Before `ModuleLoader.can_resolve_module_path`
was told that a host shim is a LOCAL source module (not a stdlib-dylib
member), the same program instead raised a confusing
`AttributeError: device_id` off `_mojo_dispatch_getattr`.

## Repro

```
cat > /tmp/plain.mojo <<'EOF'
import max.gpu.host as mgh

def main():
    ctx = mgh.DeviceContext(7)
    print('id', ctx.device_id)
EOF
python3 tools/memslot.py --gb 8 --label x -- \
  python3 fire.py build -o /tmp/p /tmp/plain.mojo
/tmp/p        # NotImplementedError, exit 1
```

`import std.gpu.host as gh` behaves identically (the parser canonicalises
`max.gpu.host` to `std.gpu.host` — `module_aliases.py`).

## Root cause (measured)

Two sites assume "module under `std*`/`test*` == it has a dylib or a
module_loader export table behind it", which is false for a host-shim source
in this repo (`module_loader._HOST_SHIM_SOURCES`, resolved to
`runtime/host_shims/std_gpu_host.mojo`):

1. `_inline_bare_import_struct` (`mojo/backend_gimple/emit_resolve.py`,
   the `_path.startswith(STDLIB_PATH) or _path.startswith(TEST_PATH)` guard)
   returns before `_classify_unresolved_export`, so no struct/function from
   the shim is registered and `_link_inline_modules` never gets the module.
2. The aliased-dotted-import arm of `_register_link_imports`
   (`emit_resolve.py`, `if '.' not in _im_m or _im_pair[1]: continue`) skips
   an aliased import on the assumption "the alias names the submodule
   directly, which `_register_sym` already resolves" — true only when
   `imports.resolve`/`load_module` actually finds exports, which is not the
   case for a shim.

The local-project analogue (`import helper_mod as hm` next to the entry
file) works end to end, because neither guard fires for a path outside
`STDLIB_PATH`/`TEST_PATH`.

## Exact next step

Make "host shim" a first-class origin rather than a stdlib-lookalike, in the
same place the resolver already asks:

- add `module_loader.host_shim_source(module_name) -> str | None` (returns
  `_HOST_SHIM_SOURCES.get(module_name)`), so callers can test the origin
  without string-prefix guessing;
- in `_inline_bare_import_struct`, keep the stdlib/test skip ONLY when
  `host_shim_source(_mod)` is None (a shim is in-tree source — the function's
  own docstring says a local project sibling must be inlined; this is the
  same class);
- in `_register_link_imports`' aliased-dotted arm, when `_exp2` is empty and
  `host_shim_source(_im_m)` is not None, add `_im_m` to
  `gen._link_inline_modules` exactly like the non-aliased branch below it.

Then pin it with a case next to
`test_regress_gpu_offload_validation_modular_part1.py`'s
`test_compiled_path_resolves_max_gpu_host`: build a program with
`import max.gpu.host as mgh` / `mgh.DeviceContext(7)` and require `id 7`.
