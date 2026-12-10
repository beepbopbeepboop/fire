# FORMAL linker: LC_RPATH is written as the literal string `@rpath`, which names no directory

Found 2026-12-09 while teaching `tools/formal_sweep.py` to expand `@rpath/` install names through
the image's own LC_RPATH entries.

## What was seen

`formal/macho_linker.py` (the dylib-link emitter, around lines 1452-1470) writes one LC_RPATH per
dependency, and one for libSystem, with the path set to the literal string `"@rpath"`:

```python
rpath = "@rpath"
rpath_name = rpath.encode("utf-8") + b"\0"
...
patch(o + 0, "<I", RPATH_CMD)
```

So an emitter-built image's rpath list is `["@rpath", "@rpath"]`. That is not a directory, and
`@rpath/<name>` searched through it names no file.

The command ID was also wrong (`0x1C`, without the `LC_REQ_DYLD` bit). That part is fixed in the
2026-12-09 probe commit by correcting the one shared constant `RPATH_CMD` to `0x8000001C`. The
path string was left as it was, because the correct value is a design decision, not a constant.

## Expected

An emitter-built image's LC_RPATH names a directory a dependency is actually installed in (the
formal-imports directory the import machinery writes the dylibs into), so that `@rpath/<name>`
resolves through it the way dyld's own search does.

## Exact next step

1. Decide where the emitter should point the rpath: the formal-imports directory the dependency
   is written into (which is per-build), or `@loader_path/…` relative to the image. Record the
   choice in `formal/macho_linker.py`'s comment beside the emitter.
2. Make the emitter write that path. Add a test next to `test_formal_dylib.py` that builds an
   image with one `dylibs` entry and asserts `_load_rpaths(image)` contains a path under which
   the dependency file exists. It must fail before the change.
3. `tools/formal_sweep.py::_expand_install_name` already searches LC_RPATH entries in order; no
   probe change should be needed once the entry is real.
