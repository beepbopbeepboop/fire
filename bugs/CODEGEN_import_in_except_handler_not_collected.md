# CODEGEN: an import inside an `except` handler is never collected as a closure import

Found while fixing the guarded-import part of
`bugs/hard/CODEGEN_python_stdlib_closure_compilation.md` (2026-12-08).

## What is wrong

The do_imports closure collector (`mojo/middle/module_shared.py::_collect_import_modules_rec`)
and the link-mode scan (`mojo/backend_gimple/emit_resolve.py::_register_link_imports`
`scan`) both walk only `TryStmt.body`. The `except` handlers, `else` and
`finally` arms are never walked, so a module imported only there is never
added to the closure and never compiled.

Measured shape:

    try:
        import nosuchmod_xyz
    except ImportError:
        import localmod          # a sibling .mojo module

`localmod` is not in the closure, so it is not compiled into the binary.

## Why it still matters after the guarded-import fix

`module_gen.gen_module_impl`'s marker pre-registration now walks handler
bodies (`module_shared.module_level_import_stmts`), so `localmod` is a
registered module marker. Its call sites therefore hit
`_uncompiled_module_marker`, which raises the loud
`module 'localmod' is not compiled into this binary` marker, instead of the
silent `0` passthrough. That is the correct direction, but the real answer is
to compile `localmod`.

## Expected

An import inside an `except` / `else` / `finally` arm of a module-level `try`
is collected exactly like one in the body. Its guard status is the OUTER
guard only: a handler runs after the body's exception is caught, so the
`try`'s own handlers do not guard an import in that handler.

## Next step

In `_collect_import_modules_rec` (module_shared.py) and `scan` (emit_resolve.py),
the `TryStmt` arm should also recurse into each handler's `body`, the
`else_body` and the `finally_body`, passing `_guarded` (the outer value), not
`_guarded or try_guards_import(...)`. Then add a regression test next to
`test_import_missing_module_diagnostic.py` (a sibling module imported only in
an `except` arm must compile and its call must link and run). Expect the
stdlib-syntax / stdlib-dylib gates to move: an `except` arm import of a real
missing module will now be refused where it used to be ignored, which is
correct only if the handler-body import is genuinely unguarded.
