SPLIT: CODEGEN_python_stdlib_closure_compilation-part1, the part 2 guarded `except ImportError` imports (fixed; its doc was deleted), the part 3 metaclass-value `type(name, bases, namespace)` call (fixed; its doc was deleted), the part 4 container-and-tagged-word local refusal (fixed: a name bound to a container and to a tagged generator word is a box-holding local; its doc was deleted)

# CODEGEN: parts of the CPython stdlib closure still do not compile

The umbrella: a compiled program that imports Python stdlib modules should
get compiled modules. `argparse`, `_colorize`, `warnings` and a `shutil`
subset are members of the stdlib dylib (`build_stdlib_dylib.py::
CPYTHON_DYLIB_MODULES`); other modules go through the inline closure route,
which refuses the modules below. Earlier history (rounds 1-7, the 2026-12
entries) is in this file's git log.

## Status 2026-12-30

Compiled `argparse` runs: parsing, sub-parsers, `print_help`/`print_usage`/
`format_usage` and `textwrap` match CPython from a user program or one of its
sibling modules (`test_link_mode.py::
test_dylib_member_argparse_runs_from_a_sibling_module`). `textwrap` is now a
dylib member, and calls from one member into another, or from a program into a
member that is not a tree-local shim, resolve to the member's symbols
(`emit_resolve.py::_dylib_member_link_target`); `shutil` calls in user code
stay loud. The defects found on the way (spreads into constructors and class
values, `%` with a run-time template or tuple, `vars()` of `setattr`
attributes, `sys.stdout` passed as a value, class-body references to earlier
class attributes) are fixed with it.

Previously fixed, pinned by `test_regression_stdlib_closure_shapes.py`:
`email.message` and `email._header_value_parser` compile and pass `gcc -c`.
Also compiling clean standalone (`compile_to_gimple_with_cpp`,
`do_imports=False`, host Python 3.15 `Lib/`): `pdb`, `tarfile`,
`http.client`, `statistics`, `random`, `runpy`, `argparse`, `re`, `gettext`,
`shutil`.

## Open

0. **What argparse programs can still hit.** `print()` of a parser or action
   object made in the dylib prints its address. An attribute read on a
   namespace whose name is also a field of some dylib class (`ns.items`, after
   `_Section.items`) takes that field's static type and prints pointers: the
   unique-field-name typing of an unknown receiver. `obj.__dict__` does not
   list `setattr` attributes (`vars(obj)` does). A non-literal `%` operand of
   unknown kind spreads a tuple only for `%s`/`%r` of a call result or a
   list-typed name. A closure returning either a `str` or a tuple of them is
   typed `char *`.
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
4. **A `str` default on an unannotated generator parameter of a method or of
   an imported function**: `list(C().g(1))` for `def g(self, a, tag='m'):
   yield tag` prints an address (`[4299716888]`). The body reads the string
   correctly (`print(tag)` inside is right) and a same-module plain function is
   right: the defect is the yield KIND. No call site types `tag`, so it is a
   word and the generator's element type is `int`, so `list()` appends it with
   `mojo_list_append_int`. Next step: a yield of an unannotated word parameter
   must reach the consumer as a word of run-time kind (`append_word`).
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
