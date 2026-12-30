SPLIT: CODEGEN_python_stdlib_closure_compilation-part1, the part 2 guarded `except ImportError` imports (fixed; its doc was deleted), the part 3 metaclass-value `type(name, bases, namespace)` call (fixed; its doc was deleted), the part 4 container-and-tagged-word local refusal (fixed: a name bound to a container and to a tagged generator word is a box-holding local; its doc was deleted)

# CODEGEN: parts of the CPython stdlib closure still do not compile

The umbrella: a compiled program that imports Python stdlib modules should
get compiled modules. `argparse`, `_colorize`, `warnings` and a `shutil`
subset are members of the stdlib dylib (`build_stdlib_dylib.py::
CPYTHON_DYLIB_MODULES`); other modules go through the inline closure route,
which refuses the modules below. Earlier history (rounds 1-7, the 2026-12
entries) is in this file's git log.

## Status 2026-12-30

Measured standalone (`compile_to_gimple_with_cpp`, `do_imports=False`, host
Python 3.15 `Lib/`).

Fixed since the last entry, pinned by
`test_regression_stdlib_closure_shapes.py`:

- `email.message` and `email._header_value_parser` compile and pass `gcc -c`
  (the `params` generator, `itemgetter` keys, `bpayload`, the derived struct
  re-typing `_payload`, inherited `__str__`, `super().value`).
- `*args`/`**kw` spreads and surplus positionals into a method's pack,
  `Kind(other)` for a list subclass, a `@property` generator, required
  keyword-only coroutine parameters, and keyword calls to coroutines keeping
  declared defaults.

Also compiling clean standalone: `pdb`, `tarfile`, `http.client`,
`statistics`, `random`, `runpy`, `argparse`, `re`, `gettext`, `shutil`.

## Open

0. **A compiled `argparse` program builds and links, then
   `add_argument` raises** `shutil.get_terminal_size: module 'shutil' is not
   compiled into this binary` (same on master before this round; `fire.py
   build` of a five-line parser). `HelpFormatter.__init__` does a local
   `import shutil`; the dylib holds the shim
   (`runtime/dylib_members/shutil.py`, `_shutil_get_terminal_size_815e8f`)
   but the `argparse` TU lowers the call as an uncompiled-module marker
   (`emit_methods.py::_uncompiled_module_marker`). Next step: in a TU that is
   itself a dylib member, resolve a call on another member to that member's
   symbol (`funcs_shared.module_member_function_csym`, padding the callee's
   defaults), as value reads such as `_colorize.decolor` already do. User
   programs' `shutil` calls must stay loud (`test_link_mode.py`'s two marker
   tests).

1. **`email.headerregistry`** refuses `HeaderRegistry.__getitem__`'s
   `type('_' + cls.__name__, (cls, self.base_class), {})`: a class created at
   run time from two class VALUES. Needs run-time class creation with runtime
   bases; `_reconstruct` and `_unstructured_header` at line 255 go with it.
2. **`unittest.mock`** refuses: the nested generators `_iter_side_effect` /
   `_readline_side_effect` read the enclosing `_state` / `handle` (no capture
   model for them); `_execute_mock_call` calls `_Call(...)`, unresolved, and
   awaits in a shape the stack-switch backend does not handle; `patched`
   calls a parameter with a non-word argument.
3. **`asyncio.base_events`** refuses 17 async functions. Stack-switch backend:
   "await in an unhandled shape", and keyword-only parameters whose default is
   an imported constant (`socket.SOCK_STREAM`, `subprocess.PIPE`;
   `coro.py::_default_is_faithful_literal`). C++ backend: unresolved
   `OSError` / `bytearray` / `dict` callees and `*`-unpacked arguments.
4. **A `str` default on an unannotated generator / coroutine parameter** that
   the call omits arrives as the pointer's decimal digits
   (`def gen(a, tag='t')`; `list(gen(1))` prints an address). Annotating
   `tag: str` or passing it works. The parameter is typed as a word in the
   lowered body while the default is padded as a raw `char *`.
5. **The whole closure link** has not been re-measured since 2026-12-05 (the
   inline build of the c-analyzer entry took over 50 minutes and reported 158
   imported-module errors, all stdlib). The two directions recorded then
   still stand: compile the closure, or make more modules dylib members.

## Re-measure

    python3 fire.py build -o .tmp/out/cam_real \
        Tools/c-analyzer/c_analyzer/__main__.py \
        > cam_real.log 2>&1
    grep -c '^# ERROR: compiling imported module' cam_real.log

Run from a real CPython checkout (`imports.cpython_lib_root` looks for
`Lib/os.py` above the entry file).
