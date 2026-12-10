# FORMAL libc-symbol test: group_binding opens an `@rpath/` install name as a file

Found 2026-12-09 while checking the sweep probe change against the other formal tests.

## What was run

```
python3 test_formal_libc_symbol.py
```

## What was seen

```
File ".../test_formal_libc_symbol.py", line 454, in group_binding
File ".../test_formal_libc_symbol.py", line 233, in bind_symbols
FileNotFoundError: [Errno 2] No such file or directory:
  '@rpath/os__syscalls.594a31aebeac.3c19f82e1b06.arm64.dylib'
```

The same failure happens on HEAD (`cde7adaf4`), so it predates the 2026-12-09 probe work.

## Why

`bind_symbols(image_path)` opens its argument. `group_binding` passes it an install name taken
straight from the image's LC_LOAD_DYLIB list, which for a formal image is the `@rpath/…` form.
The name is not a path until it is expanded through the image's LC_RPATH entries, and nothing in
this test does that.

The probe already has that expansion: `tools/formal_sweep.py::_expand_install_name`, applied in
`_unresolved_imports`. This test should use it rather than open the name itself.

## Expected

`group_binding` runs to completion on these images, and each `@rpath/` dependency is opened at
the path dyld would open it.

## Exact next step

1. In `test_formal_libc_symbol.py::group_binding`, expand each dependency with
   `tools/formal_sweep._expand_install_name(name, tools.formal_sweep._load_rpaths(image))` before
   handing it to `bind_symbols`, or with `_expand_install_name` moved to `formal/macho_linker.py`
   if the consolidation in the deleted classic-bind-stream note (commit 77ecfa596) (which also moves this
   file's `bind_symbols` onto `chained_imports`) is done first. Prefer the latter: one reader,
   one expansion.
2. Re-run `python3 test_formal_libc_symbol.py` and get it to pass.
