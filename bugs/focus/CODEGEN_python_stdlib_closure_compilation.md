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

## Status 2026-12-30 (second round)

Landed, each pinned in `test_regression_stdlib_closure_shapes.py`: an omitted
argument's literal default types a generator parameter; objects made inside a
dylib member print through their own `__repr__`/`__str__`, str values in their
lists are quoted; `obj.__dict__` on a statically known struct lists `setattr`
attributes; a `%` template with two or more conversions spreads a tuple held in
an unknown word; a str arm beside a container-literal arm returns the tagged
word; `type(name, bases, {})` takes `name`/`bases` from parameters, so
`email.headerregistry` compiles through `gcc -c` (compile only: its `str`
subclass `BaseHeader` with `__new__` has not been run).

## Status 2026-12-31

Nested generators that capture and escape now compile in `mock_open`'s shape
(`test_regression_stdlib_closure_shapes.py`, `closure-generators-late-bound`
and `closure-generator-star-params`): a capture bound once further down
(`coro.py::_late_binding_stmt`; the closure is built after that binding and
nothing before it may mention the generator), `*args` / `**kwargs` on an
escaping generator (`mojo_gen_sig_star`), delegation to a later-defined sibling
(`_order_callees_first`), and in coroutine bodies an attribute, method call or
iteration on an object held in a list slot (`cpp_core.py::
_cpp_is_unknown_object_method_call`). Compile and reduced-program evidence
only: `unittest.mock` itself still refuses the two async functions below, so it
has not reached `gcc -c`.

Still unbuilt from the old plan: a capture REBOUND after the `def` (it needs
read-at-resume, i.e. a generator environment), and a `def` below the top level
of the enclosing function with a late binding.

## Open

0. **What argparse programs can still hit.** In a `repr` made inside the dylib,
   a bool stored through an int slot prints `0`/`1` (`required=0`,
   `add_help=1`) and `formatter_class` prints `<class 'HelpFormatter'>`
   without `argparse.`. `obj.__dict__` on a receiver of unknown type (a
   namespace from `parse_args`) raises `AttributeError` (`vars(obj)` works):
   it needs each unit's `_mojo_dispatch_asdict` registered with the runtime
   the way repr hooks are (`mojo_register_struct_repr`). A comprehension over
   the result of an untyped identity function types its elements int, so a
   str list prints addresses. A bound generator method taken from an unknown
   receiver (`f = mk().g`) raises `AttributeError`. A closure or function
   mixing a str with a container that is not a literal in the `return` is
   still `char *`.
2. **`unittest.mock`** refuses two async functions (`mock_open`'s two generators
   compile since 2026-12-31):
   - `_execute_mock_call` calls `_Call(...)`, a same-module class the
     coroutine body cannot construct, then awaits an arbitrary awaitable.
   - `patched` passes a non-word argument through a callable parameter.
3. **`asyncio.base_events`** refuses 17 async functions. The blocker shared by
   most is that a compiled `await` accepts only `asyncio.sleep`, `sock_recv`
   and a same-module compiled async function; base_events awaits futures,
   `run_in_executor`, `tasks.gather`, `self.sock_connect(...)` and other
   modules' coroutines. That needs one await-of-an-awaitable-object protocol
   (a future or coroutine handle carried in a word, resumed by the scheduler)
   before the smaller items are worth doing: a keyword-only default that is an
   imported constant (`coro.py::_default_is_faithful_literal`; reproduces in a
   user program with `kind=socket.SOCK_STREAM`), bare `return` in the C++
   backend, `OSError`/`bytearray`/`dict` callees and `*`-unpacked arguments in
   coroutine bodies.
5. **The whole closure link** (re-measured 2026-12-30, host CPython 3.15.2):
   the inline build of the c-analyzer entry did not finish. `tools/memslot.py
   --gb 14` killed it at the memory ceiling after 66 minutes on a loaded
   machine, with 66 imported-module errors reported by then (a partial count,
   not comparable with the 158 of 2026-12-05); one of them is `zipfile`
   (`ZipExtFile._read1`: `data` bound to both `MojoBytes *` and a tagged
   generator word). The two directions stand: compile the closure, or make
   more modules dylib members.

## Re-measure

    python3 fire.py build -o .tmp/out/cam_real \
        Tools/c-analyzer/c_analyzer/__main__.py \
        > cam_real.log 2>&1
    grep -c '^# ERROR: compiling imported module' cam_real.log

Run from a real CPython checkout (`imports.cpython_lib_root` looks for
`Lib/os.py` above the entry file).
