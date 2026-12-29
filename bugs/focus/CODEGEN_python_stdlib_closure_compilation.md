SPLIT: CODEGEN_python_stdlib_closure_compilation-part1, the part 2 guarded `except ImportError` imports (fixed; its doc was deleted), the part 3 metaclass-value `type(name, bases, namespace)` call (fixed; its doc was deleted), the part 4 container-and-tagged-word local refusal (fixed: a name bound to a container and to a tagged generator word is a box-holding local; its doc was deleted)

# CODEGEN: no Python stdlib module is compiled into a linked binary

**Status 2026-12-29 (polymorphic struct receiver landed):** a parameter that
receives two struct classes and calls methods on them is no longer refused; it
stays the boxed word and dispatches on the object's tag, and structs that reach
it are heap objects (a frame-built one has no readable tag, which was the wrong
answer the 2026-12-24 lane measured). Pinned by
`test_regression_polymorphic_struct_param.py`. The 2026-12-24 boxing guide
below is done. `email._header_value_parser` now stops at its next refusal, the
`MimeParameters.params` generator. Reduced:

    from operator import itemgetter
    class L(list):
        @property
        def params(self):
            params = {}
            for token in self:
                name = token.strip()
                if name not in params:
                    params[name] = []
                params[name].append((len(token), token))
            for name, parts in params.items():
                parts = sorted(parts, key=itemgetter(0))
                yield name, len(parts)

Three separate things in the C++ generator emitter, found by changing one at a
time: `sorted(..., key=)` refuses a `parts` typed `int64_t`
(`mojo/backend_gimple/cpp_core.py`; `mojo_iter_word` lists such a word);
`itemgetter(0)` is an unresolved callee there; and with a literal
`lambda p: p[0]` instead, the emitted C++ calls `.append` on the word
`mojo_dict_get_int` returns, so `params[name] = []` must give the dict a list
value type in that emitter.

**Status 2026-12-24 (investigation, this lane; no code landed):** reproduced
the tokenlist/polymorphic-struct-param locus on this checkout with the system
Python `email._header_value_parser` (`compile_to_gimple_with_cpp(src,
do_imports=False)`). Exact refusal (pre): `RuntimeError polymorphic struct
parameter 'tokenlist' in '_find_mime_parameters' used as method receiver:
types ContentDisposition *, ContentType * have no single C signature` (raised
at `mojo/backend_gimple/module_gen.py::_gmp_struct_params_from_observations`).
Tried the smallest box-the-param slice (stop raising, leave param as default
int64_t boxed word, record in `_polymorphic_struct_params`): this clears the
polymorphic refusal and the module advances to the next refusal
(`params`: `sorted(..., key=...) is only supported for a list-typed iterable
in a compiled generator/coroutine body (got 'int64_t')` — `parts` is typed
int64_t). But the naive boxing is NOT safe as-is: a minimal polymorphic
dispatch repro (`use(x)` receiving `A`/`B` structs, both defining `get()`)
compiled but ran wrong (`print(use(a)); print(use(b))` produced `0, 20`
instead of `10, 20`; same-shape with B first produced `0, 10`). The change was
reverted (no code landed). Root cause of the miscompile is in the boxed-param
dynamic method dispatch path (the generated `use` takes `int64_t`, routes
through `mojo_is_struct_instance` + `_mojo_dispatch_getattr`/`mojo_maybe_bound_call_0`),
not in this refusal site; fixing the refusal safely requires making that
dispatch correct for polymorphic struct receivers. Separately confirmed: the
`params` generator's `parts`-typed-as-int64_t is triggered by name collision
(`def params` shadows local `params = {}`) — renaming the function to `g`
makes `parts` infer as `MojoList *` and the sorted+key compiles (isolated
minimal repro). Verification while the experiment was applied (then reverted):
`compile_stdlib.py -j8` 610/0 (0 unexpected), `build_stdlib_dylib.py` rc0,
254 modules, 0 skipped, export 1351/1352 (1 lazy undefined
`HelpFormatter._iter_indented_subactions`). No code change remains in tree.

**Status 2026-12-24 (partial code change, this lane):** `_local_value_type`
in `mojo/middle/resolve_shared.py` now seeds the container kind for a local
bound from a field read (`payload = self._payload`) from the field's own C
type in `gen.struct_field_types` (instead of the declared `int64_t`
fallback), so a `payload` local bound from a `MojoBytes *` field is typed
`MojoBytes *` in the module-pass scratch. This is the bpayload
declaration-agreement fix: the declaration-feeding pass and the emit-time
container kind now agree for field-sourced locals. Verified:
`compile_stdlib.py` 610/0 (0 unexpected), `build_stdlib_dylib.py` rc0 (254
modules, 0 skipped). The email module is not in this checkout's stdlib,
so the bpayload refusal itself cannot be re-measured here; the U count
did not increase. Remaining bpayload work: field-read locals whose struct
scope is not active at `_infer_local_var_types` time (free functions reading
a field of a parameter).

tokenlist locus (untouched code): `_find_mime_parameters`'s `tokenlist`
param is a polymorphic struct (`ContentDisposition *` / `ContentType *`).
The refusal is `polymorphic struct parameter ... used as method receiver:
types ... have no single C signature`. Next step: box the param (treat as
int64_t word) so it can hold either struct, then dispatch method calls
through `_mojo_dispatch_*`. Requires `_param_container_types`-style routing
to reach ordinary (non-coro) bodies; today it's only populated from coroutine
bodies (`_mojo_coro_param_container_kinds`). Concrete change: in
`_infer_method_locals`/`_infer_local_var_types`, when a param's type is a
polymorphic struct (multiple candidate structs), record it in
`_param_container_types` under a sentinel kind ('polymorphic') so the
emitter boxes it instead of picking one C signature. Blast radius: re-run
compile_stdlib.py (U count must not increase).

### 2026-12-24 planning round: tokenlist polymorphic-param boxing implementation guide

Goal: make `email._header_value_parser._find_mime_parameters` compile standalone
so `tokenlist` can be `ContentDisposition *` or `ContentType *` without a single
C signature.

Implementation plan:
1. Detection: in `mojo/backend_gimple/module_gen.py::_infer_param_types` (the
   loop around line 11987), when a param has multiple struct-pointer candidate
   types, instead of raising `polymorphic struct parameter`, record the param
   name in a new per-function set `_polymorphic_struct_params` on the gen, and
   skip the single-type assignment (so the param stays the int64_t box).
2. Routing: in `mojo/middle/resolve_shared.py::_infer_local_var_types_core`,
   seed the param's container kind as 'polymorphic' in
   `gen._param_container_types[func][param]` (mirror the coroutine path in
   `mojo/middle/coro.py::_mark_coro_param_elem_kinds`) so ordinary (non-coro)
   bodies see it. Today `_param_container_types` is only populated from
   coroutine bodies.
3. Emitting: in `mojo/backend_gimple/emit_methods.py::_lower_method_call` and
   `emit_calls.py`, when a method call's receiver is a param recorded as
   'polymorphic', dispatch through `_mojo_dispatch_<method>` (the existing
   getattr table) instead of a direct struct method, boxing/unboxing the word.
   Decline (old refusal) if the method is not in the dispatch table.
4. Verification: compile `email/_header_value_parser.py` standalone with
   `compile_to_gimple_with_cpp` (do_imports=False) — must reach a clean refusal
   or successful compile; run `compile_stdlib.py` (U count must not increase);
   run `build_stdlib_dylib.py` (rc0, 0 skipped).

**Status 2026-12-24 (investigation, this lane):** the `_lmc_file_handle`
`write_string` fix landed in the linked_list round (commit 1fa1a3e6a)
benefits stdlib writers too. For the bpayload locus: the refusal is
`cannot coerce MojoList * to MojoBytes *` at `email/message.py:323`
(`bpayload = payload`). The declaration-feeding pass types `payload` from
the declared `int64_t` field (→ MojoBytes* container kind at emit time)
while the module-pass scratch types `bpayload` MojoList* from container
usage; the two disagree. Next concrete step: in
`mojo/middle/resolve_shared.py::_infer_local_var_types_core`, seed the
container kind for a local bound from a field read (`payload = self._payload`)
from the field's emit-time container kind (already in
`gen.struct_field_types`/`_container_param_types`) rather than from the
declared `int64_t` fallback. Requires identifying the field-read
assignment site in `_infer_local_var_types_core` (the `MemberExpr` RHS
arm) and consulting `gen._param_container_types`/`gen.struct_field_types`
there. Blast radius: re-run `compile_stdlib.py` to check the U count.
The email module is not in this checkout's stdlib, so verification is
via the `test_codegen_mixed_kind_local.py` pin family and the
`compile_stdlib.py` U count (which must not increase).

**Status 2026-12-15 (a20n503 fix, this lane's ONE locus: the
`_mojo_dup` dylib-load wall FIXED; umbrella remainders
bpayload/tokenlist/mock/headerregistry/yield-delegate untouched —
doc stays for them).** Correction to the census entry below: this
branch's base is `39536758b`, not `f753ddc71` (main-tree HEAD when
the repro ran); `39536758b..f753ddc71` touches only `formal/*`
(measured, 7 files), none of the backend files named here, so the
census mechanism is identical on both.

- **Root cause (two halves, both measured in the io TU):**
  (1) `_func_mangleable` (`emit_funcs.py`) returned False at its
  `_LIBC_DECLARED` short-circuit before the signature tier — and
  in a per-file TU the `_imported_def_pts`/`_imported_src_def_pts`
  tiers above it are unpopulated (store probed empty: no
  `_register_sym` snapshot runs on the per-file path; the src tier
  answers only for overloaded names), so the importer emitted the
  `_safe_name` base `mojo_dup`. (2) The `_NEEDS_SELF_EXTERN` libc
  pin (`emit_infra.py`) overwrote the recorded param types with
  `['int']`, so even a mangled name would hash `_0197ef` against
  the definition's `_9f63a2` (`['int64_t']` probed via
  `overload_suffix_for`), and would declare the mangled symbol
  `int ...(int)` against its `int64_t ...(int64_t)` definition.
- **Fix:** the signature tier in `_func_mangleable` now outranks
  the libc short-circuit for a name whose import entry names a
  real defining module (a signature naming no module still keeps
  the plain libc name; pure libc names are unchanged); the
  `emit_infra` pin applies only when the name will NOT mangle
  (`_func_mangleable` now, or the export evidence — signature from
  a real named module — that the mangle gate below will read),
  and the signature-sanitize skip keys off the same `_pin_applies`.
  Covers the dup2 twin (`std/testing/assert_aborts.mojo`) and the
  rest of the libc-named wrapper family by the same tiers.
- **Pin:** `test_libc_dup_wrapper_mangling.py` (registered
  `libc-dup-wrapper-mangling`, tiny/check): compiles `_libc.mojo`,
  `io.mojo` and `assert_aborts.mojo` per-file and requires
  definition + mangled extern + mangled call to agree, with no
  bare `mojo_dup (` call or `_funcptr_mojo_dup` slot. Pre-fix the
  io TU emitted exactly those orphans (probed verbatim); post-fix
  PASS.
- **Verified (memslot gb8, cached path):** written-kwarg control
  prints `x`, rc0 (pre-fix rc134 dyld `_mojo_dup`); `nm -u` on the
  rebuilt dylib clean of `_mojo_dup*` (only libc `_dup`/`_dup2`
  remain undefined); `build_stdlib_dylib.py` **rc0, 254 modules,
  0 skipped** (export 1351/1352, same 1 lazy undefined;
  cas hits=14 misses=2 — genuine rebuild of the changed TUs, no
  `--no-cache`); `test_gimple.py` **529 passed / 3 failed** vs a
  fresh disposable-worktree base run at `39536758b` of **528/4** —
  the 3 failures are verbatim-identical pre-existing base failures
  (`int_dispatch_on_struct_ordinary_path`,
  `every_ast_mutation_site_invalidates_the_walk_memo`,
  `callable_return_type_survives_its_carrier`), i.e. Δ0 new
  failures (the 4th base failure, `flagged_re_compile_*`, passed
  in the fix run); header scan **81 passed / 21 failed / 102
  checks, byte-identical at the disposable-worktree base run** —
  the 21 are pre-existing quoted-figure drifts (FORMAL/build
  texts vs `runtime_abi()`), Δ0, and no runtime header changed
  here so no `--fix` is owed; `rt_sigs` regen byte-identical.
  `test_suite.py`'s full self-test TIMED OUT queued behind fleet
  55 GB sweeps (20 min memcap kill, no verdict — recorded, not
  claimed); registry validation instead via `tools/suite.py
  --list`: pin listed `[check,gate]`, mem tiny, in the 218-test
  check bucket, registry loads clean.

**Status 2026-12-15 (a20n503 census, this lane's ONE locus: the
`_mojo_dup` dylib-load wall; umbrella remainders
bpayload/tokenlist/mock/headerregistry/yield-delegate are other
lanes'/future scope and are NOT touched here). Census on HEAD
`f753ddc71`; repro reproduced verbatim pre-fix; mechanism isolated
to `_func_mangleable`'s tier order; fix next.**

- **Repro (measured this lane, memslot gb8):** written-kwarg control
  `def label(name, sep="", tail=""): return name + sep + tail` +
  `print(label(name="x"))`: `fire.py build` rc0 (peak 1.1 GB) but
  the exe aborts pre-main — `dyld: symbol not found in flat
  namespace '_mojo_dup'`, rc134 (CPython prints `x`). Identical to
  a20n500's measurement at `9569ee8ce` (CAS cleared there by a
  genuine `--no-cache` rebuild; no cache suspicion carried here).
- **Dylib census (`nm build/libmojostdlib.arm64.dylib`):**
  DEFINED `T _std_sys__libc_mojo_dup_9f63a2` and
  `T _std_sys__libc_mojo_dup2_2dbb98` (the `std.sys._libc` wrappers,
  `@inline(.always)` `external_call["dup", c_int]` bodies in the
  host Mojo stdlib); UNDEFINED `_dup`, `_dup2` (libc — correct)
  AND `_mojo_dup`, `_mojo_dup2` (orphans — the wall). No source at
  HEAD spells `mojo_dup` (`git grep` over py/c/h/mofo empty): the
  orphan is minted dynamically by `_safe_name('dup') -> 'mojo_dup'`
  (`mojo/middle/types.py:3072-3073`, `dup` ∈ `_C_RESERVED_FUNCS`).
- **Mechanism (three spellings for one imported name):** in an
  importer TU (measured callers: `std/io/io.mojo:45,78` imports and
  calls `dup`; `std/testing/assert_aborts.mojo:28,150` likewise
  `dup2`), `_func_csym('dup')` answers the UNMANGLED base
  `mojo_dup` because `_func_mangleable` (`emit_funcs.py:4861`)
  returns False at its `_LIBC_DECLARED` short-circuit BEFORE the
  `_imported_def_pts`/`_imported_src_def_pts` tiers (4874-4877)
  that would have recognised the real imported Mojo definition.
  The definition TU answers the mangled
  `std_sys__libc_mojo_dup_9f63a2` (its local-def tier at 4859
  fires first), and the importer extern (`emit_infra.py:1963-1968`
  `_NEEDS_SELF_EXTERN` pin + 2007 mangle gate) declares plain libc
  `int dup (int)`. Call, extern and definition therefore name
  three different symbols; only the call's spelling is defined
  nowhere, and dyld's flat namespace aborts every exe linking the
  dylib before `main`.
- **Window census (negatives measured, not assumed):** the
  briefed introducing range `1cf9c3fa6..9569ee8ce` is
  empty/reversed — `9569ee8ce` is an ANCESTOR of `1cf9c3fa6`
  (`merge-base --is-ancestor`), so that window claim is refuted as
  stated. a20n490's commits `5eb5747c7`/`58554b424` (the
  `fire_coro_gen.c` candidate) contain no dup/pipe/close emission
  (diff grep: only the word "closed") — refuted as the textual
  source. Parent2 `b051cb759` is a docs-only move (3 files under
  `bugs/x86/`), no code. The `_LIBC_DECLARED` short-circuit
  predates the window (present since the `f785141ef` restructure);
  `47c861504` (2026-11-15, stdlib-dylib part 8) added the
  `_imported_def_pts` tier BELOW it, leaving the libc pre-emption
  in place. `emit_funcs.py`/`emit_calls.py`/`emit_infra.py` have
  zero commits in `9569ee8ce..f753ddc71`, so the wall stands
  unchanged on current master. The exact commit that first
  exposed the orphan in a built dylib is not isolated (a20n493's
  absent-at-base verdict was measured against its own base's
  generated references, not this dylib's); the mechanism above
  needs no introducing commit to fix.
- **Fix locus (next, this lane):** move the `_LIBC_DECLARED`
  short-circuit in `_func_mangleable` below the
  `_imported_def_pts`/`_imported_src_def_pts` tiers (keeping it
  above the final `imported_symbols`-signature tier): a name with
  a real recorded Mojo home definition mangles to the definition's
  symbol in importer TUs too; a pure libc name with no home
  definition still answers False and keeps its plain spelling.
  Single implementation site (`gimple_codegen.py:6218` delegates
  to `emit_funcs._func_mangleable`). Pin: control prints `x`,
  `nm -u` clean of `_mojo_dup*`, dylib rc0/0-skips.

**Status 2026-12-15 (tenth entry, a20n482 census): open — census on
base `7495aba32`; ec65/prototype/ctor ancestry verified, the
`_is_instance` annotation (`126e6bd29`, lane a20n470) is NOT an
ancestor; every recorded remainder re-measured verbatim
reference-side (table below); one closable crash locus found in
`asyncio.base_events` (presence-set `Instr`+str), fix next.**
Ancestry (`git merge-base --is-ancestor <sha> HEAD`, HEAD
`7495aba32`): `f08ffd1dd` (ec65 family) YES; `c4450e721`
(prototype-spelling) YES; `ac0b60267` (a20n470 registration-ctor
locus, landed via the interim lands) YES; `126e6bd29` (a20n470
`Interpreter._is_instance` `class_name: str` annotation, the
commit that clears the 7-error gb30 gcc wall) **NO** — it sits on
`work/a20n470-gir-selfhost-compiled-output-d`, in flight in that
lane, so the `_is_instance` int-conversion ×7 wall is expected
present at this HEAD; the sole gb30 fleet-form build measurement
and its precise verdict are recorded in the closing addendum to
this entry (no shape is claimed `identical` on this base).

Reference-side census (memslot gb8; per-module standalone
`compile_to_gimple_with_cpp(src, do_imports=False, filename=<host
stdlib path>)`, host Python 3.15 stdlib; "REFUSE" = the compiler's
own `RuntimeError` naming the shape, "CRASH" = a bare Python
exception escaping the honest-refusal channel):

| remainder | verdict on `7495aba32` (verbatim) |
|---|---|
| `bpayload` (`email/message.py`) | REFUSE, unchanged: `'bpayload' (in MIMEPart_get_payload, line 323): a name bound to a container or pointer value (container value of C type 'MojoBytes *') elsewhere in this function and also to a tagged generator word here cannot also hold a value of another C type` |
| `tokenlist` (`email/_header_value_parser.py`) | REFUSE, unchanged: `polymorphic struct parameter 'tokenlist' in '_find_mime_parameters' used as method receiver: types ContentDisposition *, ContentType * have no single C signature` |
| `email.headerregistry` | REFUSE, unchanged: `cannot compile module: 3-argument type(name, bases, namespace) creates a class at run time … unless the bases are a literal tuple/list and the namespace a dict of string keys (bug:CODEGEN_enum_runtime_class_creation)` |
| `unittest.mock` | REFUSE, unchanged multi-shape list: nested generators `_iter_side_effect`/`_readline_side_effect` reading enclosing `_state` (no capture model); `_execute_mock_call`: unresolved callee `_Call(...)` in a coroutine body; `patched`: callable-parameter `func` call with a non-word/str/container argument |
| `asyncio.base_events` | **CRASH (new locus, closable):** bare `TypeError: unsupported operand type(s) for +: 'Instr' and 'str'` at `mojo/backend_gimple/cpp_core.py:11263` (`_cps_assign_stmt` self-field arm: `_cpp_assign_line(...) + (f" {_pset}" …)` — the IR-stage-7 conversion of the old f-string line reintroduced the crash round 2 (`d8a831532`) had fixed with the aug-assign twin's `_ln.note` form at `cpp_core.py:12102`; the `TypeError` is not `_UnsupportedGeneratorShape`, so it escapes the refusal catch at `module_gen.py:28727` as a bare crash instead of a named fallback). Minimal repros measured: an async generator-method and a sync generator-method on a struct, each assigning a minted (presence-tracked, not `__init__`-assigned) field, under `coro.pinned('cpp')` — both crash at the same line pre-fix |
| yield-delegate (round-2 leftover) | No wrong-value reproduction on this base for the reconstructed shapes: build+run vs CPython PASS on the default (stack-switch) backend for 5 shapes (struct-list delegate then struct yield; struct yield then delegate; int delegate + struct yield, both orders, `isinstance`-dispatching consumer; append-built struct delegate); under `coro.pinned('cpp')` all 5 are honestly REFUSED (`gen: yields instances of two different structs, which is only compiled when every consumer is a for loop…`). Scoped claim: the round-2 exact shape was never pinned in-tree, so this covers the reconstructed shapes only |

Controls: `pdb.py` standalone OK (5,166,537 bytes of C — the
seventh entry's mapping-pattern gate holds); `tarfile.py` OK
(2,979,416 bytes). Binary-side verdicts for every row above are
the sole gb30 build's to give (closing addendum); the reference
compiler's own output is what the table measures.

Next, in order: (1) the presence-set `Instr.note` fix at
`cpp_core.py:11263` with a cpp-pinned minted-field pin (red
pre-fix, green post-fix), then re-measure `asyncio.base_events`
past the crash (next honest gate named, not forced); (2) the
sole gb30 fleet-form build (`tools/memslot.py --gb 30 --minutes
240 -- tools/selfhost_probe.py build <ABS>`), recording the
`_is_instance` wall precisely if `126e6bd29` is still absent;
(3) baselines: `test_gimple.py` fresh delta vs 529/0 at
`27deb359c`, `build_stdlib_dylib.py` rc0/0-skips (cached gb8),
`tools/suite.py stdlib-syntax` exit 0. `bpayload`, `tokenlist`,
`unittest.mock`, `email.headerregistry` stay honest refusals —
none is forced this round.

**Closing addendum to the tenth entry (a20n482, commits
`74116aa49` census + `568e7bcb9` locus): partial progress landed;
doc stays.** The closable census locus is fixed:
`_cps_assign_stmt`'s self-field arm (`cpp_core.py:11263`) now sets
the presence-set suffix on the IR instruction's `note`, mirroring
the aug-assign twin (`cpp_core.py:12102`) — the form round 2
landed in `d8a831532` and the IR stage-7 merge dropped. Pin
`test_cpp_minted_field_presence_assign.py` (registered
`cpp-minted-field-presence-assign`, tiny/check): cpp-pinned
generator-method and async-method minted-field stores carry
`self->y = 42;` + the `__mojo_present[0] |=` suffix, and the
generator shape builds+runs to CPython's `False`/`42`/`True`
(hasattr across the store); red pre-fix verified by stripping the
fix (bare `TypeError` at the same line), green post-fix.
Standalone aftermath measured: `asyncio/base_events.py` no longer
crashes — it reaches its honest multi-shape `RuntimeError`
refusal naming 17 async functions (unresolved `OSError(...)`/
`bytearray(...)`/`dict(...)` callees in coroutine bodies, awaits
of callees this backend has not compiled, `*`/`**`-unpack call
arguments, bare `return`s in async functions). That async family
is the remainder for `base_events`; not forced here.

Baselines on this tree (memslot throughout, cached path, no
`--no-cache`): `test_gimple.py` **529 passed / 0 failed** (Δ0 vs
the 529/0 at `27deb359c`); `build_stdlib_dylib.py` **rc0, 254
modules, 0 skipped** (export table 1351/1352, the same 1 lazy
undefined `HelpFormatter._iter_indented_subactions`; peak
3.4 GB); `tools/suite.py stdlib-syntax` **PASS, exit 0** (peak
4.5 GB). New pin green; suite registry lists it in check/gate.

Sole gb30 fleet-form build MEASURED at HEAD `568e7bcb9`
(`tools/memslot.py --gb 30 --minutes 240 -- tools/selfhost_probe.py
build <ABS>`): **BUILD_RC=1, peak 17.0 GB, no binary produced**
(linker never ran; output dir empty). The gcc census is exact:
**exactly 7 error diagnostics, every one**
`passing argument 3 of 'myinterpreter_Interpreter__is_instance'
makes pointer from integer without a cast [-Wint-conversion]` at
`myinterpreter.py:4706` (×2), `:4752`, `:4775` (×3), `:6061` —
zero other gcc errors. `126e6bd29` (a20n470's `class_name: str`
annotation) re-verified NOT an ancestor of this HEAD, so the wall
is lane a20n470's in-flight locus, corroborated identically by
a20n469/a20n472/a20n473/a20n477/a20n479; probes on a built binary
were unrunnable and no shape is claimed `identical` here. (The
build process survived a server restart in the memslot queue and
completed under its original admission; measured once, at this
HEAD's code.)

Disposition: **open, doc stays — full Done-when not met.**
Remaining, in order: (1) when `126e6bd29` or its equivalent lands
on master, re-run the sole gb30 build at the new HEAD; if it links
rc0, probe trivial + corpus on that binary (the registration-ctor
locus `ac0b60267` is already an ancestor here, so the ninth
entry's DIFFERENT family has its fix in-tree — measure, do not
assume) and re-measure this census table binary-side; (2)
`bpayload` declaration agreement; (3) `tokenlist` polymorphic
struct param; (4) `unittest.mock` gates, the `base_events` async
family above, `email.headerregistry` 3-arg `type()`; (5)
yield-delegate on the cpp backend (default-backend shapes pass;
cpp honestly refuses — see census row). Umbrella deletion only
when every remainder compiles standalone AND the gb30 build links
with probes run.

**Status 2026-12-15 (ninth entry, a20n464): open — the 233-symbol
`GimpleGen *`/`void *` conflicting-types block cleared; sole gb30
self-host build LINKS (first binary on a post-ec65 base); probe
trivial still DIFFERENT on a separate registration-ctor locus (below).**
Commit `5a2ef4b60`. Locus (measured by a20n459 @f780077b9: sole gb30
build BUILD_RC=1, peak 17.2 GB, linker never ran, 415 conflicting-types
errors / 233 unique symbols, every one a first-parameter
`GimpleGen *` (prototype/definition) vs `void *` (importer extern)
spelling mismatch; zero ec65-family errors):

- **Root cause:** a20n446 locus D's foreign-pointer rewrite in
  `_gmp_emit_imported_symbol_stubs` (`module_gen.py`, `a39b3261e`):
  when `_sym_rec is None` it rewrites every Capitalized `*` type not
  in THIS gen's `_struct_typedef_texts` to `void *` — correct for
  per-file dylib TUs (definition+typedef elsewhere), but temp_gens of
  a whole-program INLINE compile have `emit_struct_defs=False` and an
  EMPTY `_struct_typedef_texts` (typedefs are emitted by the root
  gen), so in the self-host TU it rewrote all 233 not-yet-declared
  `GimpleGen *` first parameters to `void *` while the definitions
  in the same TU spell `GimpleGen *`.
- **Baseline:** parent2 `b051cb759` applied
  `_gmp_spell_home_struct_pts` in the stubs pass (home structs →
  `void *`, then `_upgrade_home_struct_params` re-spells annotated
  ones `struct Name *` under `do_imports`); `GimpleGen` is not a home
  struct of `emit_infra`, so it was never rewritten there. The ec65
  wholesale `module_gen.py` rewrite dropped those two applications;
  locus D re-added a broader rewrite whose guard misfires inline.
  ec65 alone did not introduce the divergence (no locus-D block at
  `ec65f01d9c`); locus D's guard did.
- **Fix:** gate the rewrite on `not self.do_imports` — the
  `_def_in_this_tu` switch the neighboring code already uses. Inline,
  the definition's spelling is valid C in this TU (its typedef is
  emitted here); per-file, locus D behavior is unchanged.
- **Pre-fix generated-C evidence (own gb24 reference `--dump-full
  fire.py`, 292 MB TU, peak 15.0 GB):** `_emit_cf_6b5e66` forward-decl
  (line 1407154) and definition (4220953) spell `GimpleGen *`;
  importer extern (1425315) spells `(void * gen, …)`. `GimpleGen`
  typedef at TU line 3287, first use 8195.

Verified (memslot, cached path, no `--no-cache`):
**sole gb30 fleet-form build rc0, peak 17.4 GB, `mojo_selfhost`
linked** (before: rc1, 415 conflicting-types errors, 0 binary);
pin `test_inline_extern_home_struct_spelling.py` 3/3 (pre-fix FAIL
on inline `(void *, char *)`, post-fix PASS; per-file `void *`
preserved); locus-D warnings pin still 3/3 (per-file TU gcc-clean);
`test_gimple.py` **517 passed / 0 failed** (Δ0 vs master 517/0);
`build_stdlib_dylib.py` **rc0, 254 modules, 0 skipped** (export
table 1351/1352, same 1 lazy undefined as the eighth entry).

**Measured and left — next locus, external (compiled-output family,
`the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`):** probe of the trivial
program on the new binary is `DIFFERENT` (29 diff lines, rc0,
utf8-ok): the binary's dump omits exactly the registration-ctor
family (`__mojo_register_getattr_<mod>`, `__mojo_register_str_pool_`,
`__mojo_register_classes_`, `__mojo_register_classattr_reader_` +
`_mojo_classattr_read`) that the reference emits, while emitting the
unconditional dispatch definitions (`_mojo_dispatch_getattr`) and
the ungated `__mojo_register_method_sigs_` ctor (classful probe:
binary 2 `__mojo_register` mentions vs reference 10, same shape).
All omitted families gate on `_emit_reg = emit_registration_functions
and not _ctor_no_mangle` (module_gen sites 2965/19895/20276/21376/
21450/21514/31745); the locus-C snapshot `_ctor_no_mangle =
set(no_mangle)` (`gimple_codegen.py:1130`, a20n446) is the prime
suspect for evaluating differently in the compiled `__init__` —
disjoint from this round's extern-spelling gate (no shared data or
code path), so recorded, not fixed here. Next step for that lane:
instrument which conjunct fails in the binary (debug build +
breakpoint on the `_emit_reg` computation, or a temporary
`--dump-full` stderr trace), fix at the snapshot/construction site,
rebuild gb30, re-probe trivial + corpus. No shape is claimed
`identical` on this base.

Umbrella remainder unchanged: `bpayload` (resume item 1), `tokenlist`,
`unittest.mock`/`asyncio.base_events`/`email.headerregistry`,
round-2 yield-delegate runtime defect. Doc stays.

**Status 2026-12-15 (eighth entry, a20n446): open — the ec65f01d9c
regression family cleared; dylib builds rc0 from scratch, test_gimple
515/0.** Branch `work/a20n446-codegen-python-stdlib-closure`, commits
`5fe576079` (A+B), `b563ef100` (C), `a39b3261e` (D), `b1931a1a9` (E+C
correction), `dab15d191` (F), `67729ba58` (G), `410600d2f` (H),
`c0fd599b9` (I), `a3bbd591d` (J), `80b430963` (K), `824001f31` (pin
shape). Root cause (parent bisect, confirmed in-tree): integrator
merge `ec65f01d9c` took eaec095e1's rewritten `module_gen.py`
wholesale, dropping parent2 `b051cb759` fixes; later merges dropped
more a20n427 hunks (`8d6ab5205`). Owner repro (215 skipped, warnings
gcc errors, argparse undefined dispatch/virt symbols, ld fixup
error) reproduced verbatim in-worktree, then fixed locus by locus:

- **A** `_mo_obj_name/_mo_obj_safe/_mo_acc_emitted` bound only inside
  the module-globals block, read after it: 213 modules skipped with
  UnboundLocalError. Init restored verbatim (present at
  `bb634ad82^1` and `bb634ad82`, measured in temp worktrees; deleted
  by eaec095e1's rewrite lineage). Pin
  `test_dylib_no_globals_module_object.py`.
- **B+H** module-global registry: dead `TypeLattice.is_int64` term
  (never existed; master 788a8e2d0 later added the predicate —
  merge keeps both, P2's rule needs no term), then ec65's
  capitalized-only narrowing restored to P2's all-non-double rule
  (lowercase cells like `_py_warnings._lock` must register).
- **C** registration gates read the MUTATED `_extra_no_mangle` set
  (coro body names pollute it), suppressing every static
  dispatch/virt/repr definition for generator-bearing modules.
  Snapshot `_ctor_no_mangle` at construction; dispatch block rides
  `emit_struct_defs` (temp gens carry False), constructors gated
  inside. Pin in `test_reflection_dispatch_registration_gate.py`.
- **D** imported-symbol externs spelled invalid C per-file:
  `(..., int64_t)` mid-list sentinel truncated at `...`; foreign
  `WarningMessage *` spelled `void *` unless typedef'd/defined
  in-TU. Pin `test_dylib_warnings_extern_spelling.py`.
- **E** string-pool registration ctor body empty (register loop
  dropped): strings in word slots repr'd as raw addresses. Loop
  restored from P2. Pin `test_str_pool_registration_ctor.py`.
- **F** `_ctor_sym` candidate order/sanitization restored from P2.
- **G** `param_default_int_tested_names` union + imported-callee
  re-apply sweep restored (omitted `lineno=0` padded bare word;
  `filterwarnings` raised at dylib load).
- **I** `_mojo_getattr_<S>` `__getattr__` tail (8d6ab5205) restored
  (`_ColorlessTheme.reset`).
- **J** vararg method-sig rows (`849` marker) + runtime
  `mojo_bound_method_call_kw` packing restored (8d6ab5205).
- **K** dyn bound calls (`mojo_bound_method_call_0..8`) route
  vararg callees through the packing call via new
  `mojo_bound_method_is_vararg`; rt_sigs regenerated, header
  census --fix (1237 total), header scan 102/0.

Verified (memslot gb8, cached path, no --no-cache):
`python3 build_stdlib_dylib.py` **rc0, 254 modules, 0 skipped**
(baseline 215 skipped + link fail), export table 1351/1352
(1 lazy undefined: `HelpFormatter._iter_indented_subactions`);
`tools/suite.py stdlib-syntax` **exit 0** (peak 4.4 GB);
`test_gimple.py` **515 passed / 0 failed** (baseline
788a8e2d0: 499/19 — failure set emptied, not just held);
header scan **102/0**; all new pins green.

Measured and left (next sequence): the argparse cross-unit factory
pin (`test_argparse_argumentparser_cross_unit_runs`) now gets past
construction, `reset` getattr, and vararg packing, and dies at
`ValueError: unknown action 0` in `_pop_action_class` (registry
lookup miss — a20n447 round-14 locus, probes p17-p21). Self-host
fleet-form link undefined-dispatch family (a20n448 relay) is the
same per-file emission gate as C; not re-run here (no-bootstrap
lane rule). Umbrella remainder unchanged: `bpayload` (resume
item 1), `tokenlist`, `unittest.mock`/`asyncio.base_events`/
`email.headerregistry`, round-2 yield-delegate runtime defect.

**Status 2026-12-13 (seventh entry, resume a20n96): open — partial fix
landed (resume item 2: the `pdb` mapping-pattern gate cleared on both
paths).** Branch `work/a20n96-codegen-python-stdlib-closure`: doc move
`def72ee3e`, fix `23bf69e86`.

- **Compiled path** (`mojo/backend_gimple/emit_stmts.py`
  `_match_mapping_dict`/`_match_mapping_value`, intercepted before the
  formal model's mapping-pattern refusal exactly as class patterns
  are): `case {"k": sub}:` gates on `isinstance(subj, dict)`
  (skipped when statically dict-typed), presence-tests each literal
  key, and tests each value against its sub-pattern — bare capture,
  literal/value equality, class test `str(x)`/`list(x)`/`int()` with
  optional capture, nested mapping. Captures copy only on the
  fallthrough past every test. Duplicate captures refuse with
  CPython's `multiple assignments to name 'n' in pattern`;
  unsupported sub-shapes (sequence sub-pattern, `**rest`, class
  pattern with kwargs/multi-arg) refuse by name.
- **Interpreter** (`myinterpreter.py` `_match_mapping_pattern` +
  arms in `execute_MatchStmt`/`_match_if_pattern`): bindings are
  collected atomically and defined only on a full match. Previously
  a mapping pattern fell to equality-eval and read capture names as
  undeclared variables.
- **Declaration check** (`unknown_decl_check.py`): a `DictExpr` in
  binding position binds every name inside its pairs (mirrors the
  Tuple/List arm), so mapping captures no longer report as unknown
  declarations.
- **CPython semantics measured and pinned**: a pattern that fails
  part-way binds nothing (a pre-bound name keeps its value); a
  guard failure KEEPS the bindings. Both twins match CPython on
  both, including the guard-leak case.
- **`pdb.py` standalone now compiles** (`compile_to_gimple_with_cpp`,
  `do_imports=False`, 7,842,651 bytes of C) — previously it stopped
  at `_PdbServer`'s mapping patterns. The single-`.ci`
  `compile_to_gimple` still refuses companion symbols by design
  (API boundary, not a codegen gate). Scope: the cpp
  generator-body match emitter (`_cpp_match_stmt`) and the formal
  path still refuse mapping patterns by name; ordinary gimple
  bodies and the interpreter lower them.

Measured this round and left refused/named:

- **(1) `bpayload` — passes still disagree on master, not forced.**
  `email/message.py` standalone still refuses `MIMEPart_get_payload`
  line 323 (`MojoBytes *` declaration vs tagged word), verbatim.
  The declaration-feeding scratch still types the `payload` copy
  from the `int64_t` field while emission sees the tagged word; the
  named next step is unchanged (plumb payload's emit-time container
  kind into the module-pass scratch, land only with build+run
  subclass `get_payload` decode pins). `tokenlist` refusal
  reproduces verbatim, unchanged.

Verified: `test_match_mapping_pattern.py` 12/12 (5 programs x
interpreter+compiled vs CPython, + 2 refusals);
`test_codegen_mixed_kind_local.py` 12/12; **cold
`compile_stdlib.py -j8`: PASSED 610, FAILED 0 (0 expected,
0 unexpected)**; suite `stdlib` exit 0 (`stdlib-syntax` PASS,
`stdlib-dylib` DISABLED pre-existing); `test_unknown_decl_check`
ok; `test_match_class_pattern_kind` PASS.

**Regressions measured vs the park record (not this change):** the
mixed-yield subset runs 50/53 here AND identically at untouched
base `85ae1244f` (baseline worktree): `generator_tuple_yield_hole_only_param_and_receiver`
(compiled `None` vs CPython `a`), `generator_nested_gen_capture_index`
and `generator_nested_gen_capture_plain_outer` (emitted cpp calls
`lst.index(x)` on a `MojoList *` — the round-6 typed-list cpp arm
is absent). The park record measured 53/53 on the round-7 tree, so
a landing between `cf4aa5a36` and `85ae1244f` regressed these;
bisecting them is the next round's first target. Also:
`test_match_class_pattern_positional`'s link-mode compiled half
crashes in host-py3.15 stdlib-dylib global init (argparse colorize)
identically at base; its interpreter half passes both.

Remaining, in order: (0) bisect the 3 mixed-yield regressions
above; (1) `bpayload` declaration agreement (locus above);
(3) `tokenlist`; (4) `unittest.mock`/`asyncio.base_events`/
`email.headerregistry`; (5) the round-2 yield-delegate runtime
defect.

**Status 2026-12-13 (sixth entry): open — partial fix landed (the pdb
dropper was a kwarg on an awaited async-method call, not registration
order).** Bisecting the verbatim `Pdb` class toward the full module
isolated the minimal ingredient: `await pdb.set_trace_async(...,
commands=X)` in the same async function as the `Pdb(...)` construction.
Two loci chained: `_is_async_method_call` (coro.py) refused ANY kwargs
on an awaited async-method call, pushing the function off stack-switch
onto the cpp path, where a kwarg-bearing struct ctor refuses by design
(`cpp_core` ctor arm takes no kwargs) — reported as the ctor being
"unresolved". Keyword-only parameters ride in `fn.params` itself and
`<base>_start` carries their slots, so the restriction is lifted; and
the generator-method padding loop in `emit_methods` now binds kwargs
by NAME (its free-function twin in emit_calls already did), where it
previously popped values in dict order into the next free slot
(`obj.m(commands='yo')` landed in the first omitted positional).
Verified genuine oracles: awaited kwarg method calls (positional +
kwarg-only + default shapes) and the pdb-shaped
`Pdb(mode=..., commands=...)` + awaited `set_trace_async` path run to
CPython's answers; mixed-kind 12/12, mixed-yield subset 53/53 (new
kwarg pins); cold `compile_stdlib.py -j8` PASSED 610 FAILED 0 (U=0),
peak 3.1 GB. Suite `stdlib` attempted: queued 47 min inside suite
admission without spawning, killed; direct cold run is the same script.

`pdb.py` standalone now stops at its NEXT gate, measured: mapping
patterns in `_PdbServer` (`case {"message": str(), "type": str()}:`,
line 2759) — the parser reads the pattern as a dict display and the
match lowering refuses honestly. Match-pattern support is the named
remaining pdb feature. (3) `bpayload` unchanged from the fifth entry —
the bytes-conflict flip fires only in passes whose scratch already
types `payload` as a container; the declaration-feeding pass still
types it from the declared `int64_t` field, and that disagreement is
the recorded blocker. (3) `tokenlist` unchanged: the plumbing above
routes proven-container dispatch in emitted bodies; it does not give
`_infer_param_types` a single signature for a polymorphic struct param.

**Status 2026-12-13 (fifth entry): open — partial fix landed (nested
GENERATOR captures type by proven container kind; `.index`/`.count`/
`remove` dispatch on typed list receivers in cpp bodies).**

- **Nested-generator captures** (`cpp_async._enclosing_scope_with_locals`
  + `coro._lower_escaping_generators`): a capture threaded into a nested
  generator frame was typed from the widened inferred table (`int64_t`)
  even when its container kind was proven, so `.index`/`.count`
  dispatched through the runtime getattr table and raised
  `AttributeError` at run time. The scope now overrides widened words
  with proven kinds (`_param_container_types`, the body's own marked
  container/str params), captures take `list`/`dict`/`str` annotations
  from call-site-literal evidence recomputed at lift time
  (`_container_param_callsites`, `_str_param_callsites`, single-literal
  binders — the scan registries do not exist yet when the lift runs), and
  the moved generator's own parameters take unanimous literal kinds from
  its direct calls. Param, tuple, local, and plain-outer escaping shapes
  all run to CPython's answers now.
- **Typed list receivers in cpp bodies** (`cpp_core`): `.index`/`.count`/
  `.remove` on a `MojoList *` local/parameter had no arm and fell to a
  literal C++ member call (invalid on a pointer). They now lower through
  the same runtime helpers as the plain path, needle domain from the
  needle's inferred ctype, `index` wrapped in `mojo_index_or_raise`.

Verified: mixed-kind 12/12; mixed-yield subset 51/51 (new genuine
oracles: nested-gen param/tuple/local captures, plain-outer escaping
capture); **cold `compile_stdlib.py -j8`: PASSED 610, FAILED 0
(0 expected, 0 unexpected)**, peak 2.8 GB. Suite `stdlib` attempted: queued 47 min
inside suite admission without ever spawning, then killed; the direct
cold run is the same script to completion.

Remaining, measured this round:

- **(3) `bpayload` — plumbing attempted, passes still disagree, recorded
  precise.** Bytes now counts as a container kind in the pre-pass
  conflict set (a bytes+list name conflicts in the return-typing passes),
  but the declaration-feeding module pass still answers `MojoBytes *` for
  `bpayload`: its scratch types `payload` from the declared `int64_t`
  field (no container kind contributed by the copy), while emission-time
  seeding types `payload` `MojoList *` from container usage. The missing
  observation is payload's emit-time container kind inside the module-pass
  scratch; `_scan_container_elems` does not supply it for a
  field-bound local (its evidence is literals/appends/subscripts in the
  body), and the emit-time refinement that does type it `MojoList *`
  (receiver-usage seeding in gen_func) has no pre-pass counterpart.
  Admission stays refused; scan-only admission would box into the
  `MojoBytes *` slot.
- **(4) `pdb` dropper — bisected to full-module context, upstream
  ingredient not isolated.** Verbatim `Pdb` class + async caller
  compiles; minimal 2-base/qualified-super shapes compile. In the full
  module `Pdb.__init__` never registers a callable ctor (some other
  `Pdb` method/class-attr shape upstream drops it to prototype-only via
  the per-method transactional fallback), so `cpp_core`'s
  unresolved-callee fallthrough fires. Next bisect axis: grow the
  verbatim class method-by-method toward the full class body.
- `tokenlist`, `unittest.mock`, `asyncio.base_events`: unchanged.

**Status 2026-12-13 (fourth entry): open — partial fix landed (nested
captures route by proven container kind; bare container yields print
correctly).** Round-5 loci, each bisected on minimal repros first:

- **Nested-capture `.index()`** (`emit_methods._lower_method_call`): a
  lifted nested def reads captures as `_env.<name>` words; dispatch now
  resolves the enclosing coro body's proven container kind by name
  containment (`_param_container_types` keyed by the outer body, whose
  name prefixes the lifted name) and seeds the receiver temp's element
  type from the outer body's `_param_elem_types`. Coro-body LOCALS
  captured by nested defs had no record at all: module_gen's collect pass
  now folds `_scan_container_elems` locals of every coro body into
  `_param_elem_types[body]`, and `_lower_list_method`'s needle override
  seeds from the same table for `_env`/identifier receivers. Parameter
  captures, tuple captures, local-literal captures, and aliases all run
  to CPython's answers now. Still refused: a nested GENERATOR capturing a
  container (`AttributeError: index` at runtime — the cpp nested-generator
  path's capture typing is a separate locus, named).
- **Bare container yield** (`coro._generator_value_kind` + `_KIND_CTYPE`):
  a bare list name yielded the ELEMENT kind (`char *` slot, header bytes
  printed as text). It now takes a `list` kind — the `dict` kind's twin:
  `MojoList *` slot, `(MojoList *)` unbox arm in the trampoline, mixed
  list+scalar shapes take the tagged word. Param, local, and tuple
  containers print correctly; mixed list/int/str yields run boxed.

Verified: `test_codegen_mixed_kind_local.py` 12/12;
`run_mixed_yield_kind_tests` subset 49/49 (new genuine oracles:
nested-capture index, bare container yield, mixed list yields);
**cold `compile_stdlib.py -j8`: PASSED 610, FAILED 0 (0 expected,
0 unexpected)**, peak 2.9 GB. Suite `stdlib` attempted: queued 48 min
inside suite admission without ever spawning, then killed; the direct
cold run is the same script to completion.

Measured and left refused/named:

- **(3) `bpayload` declaration boxing — attempted, still unsound.**
  Bytes is now a container kind in the pre-pass conflict set
  (`resolve_shared._infer_local_var_types_core`), so a bytes+list name
  conflicts in SOME passes — but the declaration-feeding pass
  (`_inferred_var_types['Sub_get_payload']`) still answers `MojoBytes *`:
  its scratch types `payload` from the declared `int64_t` field, so the
  copy contributes no container kind there, while emission-time seeding
  types `payload` `MojoList *` from container usage. The two passes
  disagree on the copy's kind; the declaration follows the former.
  Missing observation: the pre-pass would need payload's emit-time
  container kind (from `_scan_container_elems`-style usage seeding of
  the enclosing body), which is exactly the round-5 locals fold — but
  that fold keys locals of CORO bodies only, and `get_payload` is an
  ordinary method. Recorded; scan-only admission would box into the
  `MojoBytes *` slot and dispatch `decode` on box bits.
- **(4) `pdb` first gate, measured**: `cpp_core._cpx_call_expr`'s
  unresolved-callee fallthrough for `Pdb(...)` in `set_trace_async`. NOT
  reproduced by minimal shapes (2-base class, qualified super-`__init__`
  calls, and the verbatim `Pdb` class + async caller all compile) — the
  ctor registration is lost only in full-module context (some other
  `Pdb` method/class-attr shape upstream drops `__init__` to
  prototype-only). Locus named; upstream dropper not bisected.
- (2b) `tokenlist`, `unittest.mock`, `asyncio.base_events`: unchanged
  from the third entry.

**Status 2026-12-13 (third entry): open — partial fix landed (`.index()`
inside generator bodies reads correctly; container defaults pad with
their real cells).** The round-3 `.index()` defect had a three-link
chain, each measured on a minimal reproducer first:

- **Receiver routing** (`emit_methods._lower_method_call`): a coro-body
  list parameter crosses as an `int64_t` word (a LIST kind is deliberately
  not seeded into `_actual_types` — enumerate), and `.index`/`.count`
  fell into the name-guess's str arm, searching the list header bytes as
  text. Dispatch now consults the proven container kind in
  `_param_container_types[current body]` (recorded by
  `_mark_coro_param_elem_kinds`, folded by module_gen) before the guess,
  with one-hop alias resolution through the cached bindings table, and
  seeds the coerced temp's element type.
- **Needle domain** (`_list_needle_as_elem_domain`, applied in the
  `remove`/`index`/`count` arms): a bare-identifier word needle over a
  receiver whose element type is proven `char *` takes the str compare
  (cast from the word), instead of the int pointer-identity compare.
  Literal/expression needles keep their own proven domain.
- **Evidence completeness** (`mojo/middle/coro.py`): tuple displays now
  get the same `('list', elem)` literal kind list displays get
  (`_literal_kind`); an omitted argument records its default's literal
  kind as an observation (spread-free calls only); an identity-forwarded
  recursive argument (`self._find_body(subpart, preferencelist)`) is
  skipped as evidence instead of poisoning the unanimous contract with
  a permanent hole (`_forwarded_param_arg_ids`, mirroring
  `_list_narrowed_recursive_args`).

Found on the way (the email `get_body(prefs=(...))` chain needed it):
**container defaults arrived as None.** Tuple defaults were never
registered for a shared cell (registration took List/Dict/Set only) and
method defaults were never registered at all — both now register
(`module_gen._gmi_register_mutable_default_cells`: TupleExpr arm +
StructDef method walk with struct-tagged cell names), so padding reads
the one def-time object, as `params/06` established for lists.

Verified, all genuine build-and-run oracles vs CPython (both twins run
to completion): index on list/tuple/int sites, via alias, via local
literal, count, the full email `_find_body` selection shape, struct-part
recursion, free/method tuple+list defaults — `test_codegen_mixed_kind_local.py`
12/12, `run_mixed_yield_kind_tests` subset 46/46 (genuine pins replace
round 3's compile-only email pin); **cold `compile_stdlib.py -j8`:
PASSED 610, FAILED 0 (0 expected, 0 unexpected)**, peak 3.0 GB. Suite
`stdlib` attempted: queued 47 min inside suite admission without ever
spawning on the saturated fleet, then killed; the direct cold run is
the same script to completion.

Still refused/named, measured this round:

- **`.index()` via a nested-def capture still reads 7 for 1** (`def h():
  return lst.index(x)` inside a generator): the capture parameter's
  container evidence does not reach the lifted nested function's
  dispatch. Separate locus (closure-capture typing), named.
- **Bare container-yield print**: `yield lst` (list param) prints garbage
  bytes — `_yield_kind`'s bare-name list arm answers the ELEMENT kind, so
  the slot is `char *`. Named; tuple yields (email's shape) unaffected.
- **(2a) `email.message` `bpayload`**: still refused, by design. Minimal
  repro (subclass inherits `get_payload`, `_payload` field-typed list by
  its stores): `cannot coerce MojoList * to MojoBytes *` at the same
  line-323 store. Admission needs the declared slot flipped to the box
  by the pre-pass confidence rule, which today keys on a confident
  scalar beside the container — the payload copy's word is not confident,
  so the slot stays `MojoBytes *` and scan-only admission would box into
  a pointer slot and dispatch `decode` on box bits. Recorded unsound.
- **(2b) `email._header_value_parser` `tokenlist`**: unchanged locus
  (`module_gen._infer_param_types` raise). Boxing the param needs the
  proven-container routing above to reach ordinary (non-coro) bodies —
  ordinary params are typed by inference, so a polymorphic struct param
  there has no `_param_container_types` entry to consult. Not forced.
- **(2c) first gates, measured standalone**: `pdb` — `set_trace_async`:
  unresolved callee `Pdb(...)` in a coroutine body. `unittest.mock` —
  `_readline_side_effect`: nested generator capturing enclosing `_state`
  (no capture model); `_execute_mock_call`: unresolved callee `_Call(...)`
  in a coroutine body; `patched`: sync `with` in an async body (only
  no-op guards supported). `asyncio.base_events` — `async with` manager
  whose `__aenter__`/`__aexit__` are not compiled (stack-switch lowering).

**Status 2026-12-13 (second entry): open — partial fix landed (the
`_find_body` polymorphic-parameter gate cleared; email.message's next gate
and the `.index()`-in-generator emission defect named).** Three loci, each
measured on a minimal reproducer first (`mojo/middle/coro.py`):

- **Call-receiver exemption** (`_ambiguous_yielded_params`): a conflicted
  param that appears in a yield value only as the receiver of a member
  access (`preferencelist.index(subtype)`) never sets the slot's kind — the
  access result does. The scan's `passed_through` already exempted such
  calls' ARGUMENTS; the receiver is the same fact on the other side.
- **Hole-only bare-tuple-element admission**: `_classify` now records
  `_CALLSITE_PARAM_HOLE_ONLY` — params whose every observing call site was
  a hole (`kinds == {None}`), i.e. no site proved ANY scalar kind. A bare
  tuple element of such a param crosses in the pointer-bits word slot
  `_generator_tuple_slots` gives an unknown-kind element (the same slot a
  `'list:<elem>'` element crosses in), and there is no proven kind for it
  to misread. A direct yield of the same param, and any PROVEN disagreement
  (int site vs str site), stay refused — pinned by
  `generator_tuple_element_proven_disagreement_refused`.
- **Method-recursion self-delegation** (`_is_self_delegation`): only the
  bare-name spelling (`yield from find(...)`) counted; `yield from
  self._find_body(...)` delegated to None and read as a non-tuple yield
  beside tuple yields ("mixed tuple / non-tuple"). `self.`/`cls.` receivers
  with the same member name now count as self-delegation.

Verified: `test_codegen_mixed_kind_local.py` 10/10;
`run_mixed_yield_kind_tests` subset 42/42 (new pins:
`generator_tuple_yield_hole_only_param_and_receiver` (compile pin),
`generator_tuple_yield_receiver_param_only` (oracle),
`generator_tuple_element_proven_disagreement_refused`);
**cold `compile_stdlib.py -j8`: PASSED 610, FAILED 0 (0 expected,
0 unexpected)**, peak 3.0 GB. Suite `stdlib` attempted honestly: queued
47 min inside suite admission on a saturated machine without ever being
spawned, then killed; the direct cold run above is the same script to
completion (round-1 entry has the earlier RESOURCE-cap history).

Measured this round and left refused/named, NOT admitted:

- **`.index()` inside a generator body returns wrong values** (reads 2/7
  for indexes 0/1; deterministic per binary). Ordinary functions are
  correct; `count`/`len`/`upper` yields are correct; via-local is equally
  wrong, so the defect is the call's lowering in coro bodies (param
  container typing at `_start` unpacking is the suspect locus), not the
  yield crossing. Pre-existing: the sole-site shape compiles identically
  at the round-2 base (both gates above are inert there). This blocks
  runtime correctness of `_find_body` consumers even where admission now
  succeeds — the email-shape pin above is compile-only for exactly this
  reason. Next round's first target.
- **`email/message.py` next gate**: `MIMEPart_get_payload` /
  `EmailMessage_get_payload` refuse `bpayload = payload` (line 323) — the
  round-1 container-vs-tagged refusal for a copy of a dyn local bound from
  a mixed field read, in subclass compiles of the inherited method (the
  base-class compile's decl is `char *` and passes that store). The scan
  mirror (bound-from-mixed-field-read) is identifiable, but the declared
  slot stays `MojoBytes *` (pre-pass confidence rule), so admission without
  declaration-side boxing risks a wrong runtime — left refused.
- **`email/_header_value_parser`**: unchanged refusal, locus
  `module_gen._infer_param_types`'s polymorphic-struct-parameter raise
  (`tokenlist`: `ContentDisposition *`/`ContentType *`). Boxing the param
  as a word needs the same dynamic-dispatch soundness the `.index()`
  defect above shows is not there yet; not forced.

**Status 2026-12-13: open — partial fix landed (`tarfile` compiles
standalone; the bytes-join / mixed-container / yield-delegate typing
gates below).** What landed, gate by gate on tarfile reproducers:

- **Presence-set crash** (`cpp_core._cps_assign_stmt`): the `self.field`
  store built `[_cpp_assign_line(...)] + (f" {_pset}" ...)` — list + str,
  a hard `TypeError` escaping as a bare crash. Now `_ln.note` like the
  aug-assign twin.
- **Bytes-join typing**: `_quick_type` and `_infer_simple_expr_ctype`
  answered a bytes-receiver `join` as word/`char *`; both now answer
  `MojoBytes *`, so a list local rebound to `b"".join(t)` enters
  `mixed_container_locals` as the box it is instead of refusing
  `MojoBytes * -> MojoList *` at the store (`_Stream._read` shape).
- **Slice-of-mixed-local typing**: `_quick_type`'s slice arms (`SliceExpr`
  and slice-indexed `SubscriptExpr`) answer the box word for a name
  bound to two container kinds (inline scan, reentrancy-guarded) —
  the priming container type declared the slice result wrongly;
  `_infer_return_type_with_locals` now also installs `_cur_func_body`
  for its window so the scan sees this function's bindings.
- **Yield-delegate typing**: `yield from self.<field>` with no recorded
  element type contributed a guessed `char *`; it now contributes the
  word, struct-pointer yields join it into the tagged-word promise,
  and field element types seed from `self.<field>.append(x)` sites at
  the generator-unit scan (assignment-tracked), with struct-pointer
  element types returned verbatim instead of collapsed to `int64_t`
  (`_yield_from_delegate_ctype` threads `known_structs`).

Verified: `test_codegen_mixed_kind_local.py` 10/10 (new pin:
list-rebound-to-bytes-join-then-sliced, oracle vs CPython);
mixed-yield-kind subset of `test_gimple_generator_runner.py` PASS;
**cold `compile_stdlib.py -j8`: FAILED 0 (0 expected, 0 unexpected)**,
610 modules; `tools/suite.py stdlib` PASS.

Standalone re-survey (per-module `do_imports=False`): `tarfile` now
OK; previously-clean set unchanged (`http.client`,
`multiprocessing.shared_memory`, `random`, `argparse`, `re`, `enum`,
`runpy`, `getopt`, `quopri`, `shutil`, `gettext`, `pydoc`, `bisect`,
`operator`). Correction: `statistics` was listed clean in the
2026-12-12 survey but refuses at baseline 3f25927fe too (nested
generator `count_positive` capturing enclosing locals — capture-model
gate, pre-existing, not a regression this round).

Still refused standalone, each a named family for a later round:
`email.message` (`_find_body`: yielded locals `part`/`preferencelist`
whose call sites disagree on one static type — the polymorphic
parameter typing gate), `email.headerregistry` (3-argument `type()`
with non-literal bases/namespace — runtime class creation),
`email._header_value_parser` (polymorphic struct parameter
`tokenlist`), `pdb` (unresolved `Pdb(...)` callee + generator in
coroutine bodies), `unittest.mock` (unresolved `next(...)`/`_Call(...)`
callees, sync `with` in async body), `asyncio.base_events` (many async
shapes: returned-type consistency, bare returns, callee param
binding, awaits of uncompiled callees). Also measured this round and
left refused rather than miscompiled: `yield from self.<field>`
beside a struct-pointer yield compiles (tagged-word join) but its
consumer loop reads wrong values (`yield_from_field_beside_struct_yield`
shape: compiled total 0 vs CPython 6) — the delegate emission under a
struct-join promise is the remaining runtime defect in that shape;
the survey-compile verdict above does not cover it.

**Status 2026-12-12 (second entry): open — partial fix landed (two more
`tagged_mixed_name` producer shapes: a default-`None` parameter read through
a copy/`iter()`, and a word-needing ternary); the umbrella closure project
remains.** The part-4 container-and-tagged-word refusal still fired for
names whose tagged binding came from a producer the static scan
(`mojo/backend_gimple/emit_infra.py::tagged_mixed_name`) did not count,
while the emit side marked the temp bind-tagged — the scan and its producers
had drifted apart. What landed:

- **Copy / `iter(x)` of an unannotated `= None`-default parameter.**
  `_reset_func` seeds such a parameter's read temp bind-tagged
  (`_cur_default_none_params`), and `iter()` is the identity on its argument
  (`_lc_iter`), so both spellings are tagged bindings. Measured on
  Lib/http/client.py's `_send_output`: `chunks` bound to a generator-method
  call, to `iter(message_body)` and to `(message_body,)` met the refusal
  against the `MojoList *` the tuple binding declared. `http/client.py`
  (12 closure lines in the 2026-12-05 count) now compiles standalone
  (1,284,715 bytes of C, plain path).
- **Word-needing ternary.** `_lower_TernaryExpr` marks the result
  bind-tagged when `_ternary_arms_need_word` answers True (or a `None` arm
  joins to a word); the scan now asks the same question. The predicate moved
  from `emit_exprs.py` to `emit_infra.py` so the lowering and the scan ask
  ONE function and cannot drift. The scan's cheap exit gained the per-body
  ternary flag the `_local_bindings_table` walk already computed. Measured
  on Lib/multiprocessing/shared_memory.py's `encoded_value`
  (`value.encode(_encoding) if isinstance(value, str) else value` beside a
  `MojoBytes *` declaration): the module now compiles standalone
  (317,999 bytes of C).

Verified: 3 new oracle cases + 4 new predicate probes in
`test_codegen_mixed_kind_local.py` (9/9 cases, all probes PASS, compiled
output byte-identical to CPython); `compile_stdlib.py` direct run
**PASSED: 610, FAILED: 0 (0 expected, 0 unexpected)** at `-j8`, peak
1.4 GB — `U=0`, no `EXPECTED_FAILURES` change. (The `stdlib` suite bucket's
`stdlib-syntax` job at its stock `-j<ncpu>`/tiny-ceiling config was
RESOURCE-capped at 550/610 passed, 0 failed, on a saturated machine; the
direct run above is the same script to completion.)

Standalone re-survey this round (per-module `do_imports=False` compiles of
the 2026-12-05 top-refusal modules): `random`, `argparse`, `re`, `enum`,
`runpy`, `getopt`, `quopri`, `shutil`, `gettext` (cpp), `statistics` (cpp),
`pydoc`, `bisect`, `operator` — all clean. Still refused standalone, each a
named family for a later round: `email.message` (generator `_find_body`
yield-kind gate — the untyped-parameter call-site typing gate below),
`email.headerregistry` (3-argument `type()` with non-literal bases/
namespace), `email._header_value_parser` (polymorphic struct parameter
`tokenlist`: `ContentDisposition *`/`ContentType *` have no single C
signature), `tarfile` (one site: `cannot coerce MojoBytes * to MojoList *`
at Lib/tarfile.py:563 in `_Stream__read` — the smallest named next target),
`pdb` (async `set_trace_async`), `unittest.mock` (generator + async
functions), `asyncio.base_events` (`async with` on an uncompiled manager).
The full inline closure build was not re-measured (still >50 min; the
generator-method/iter shapes above are the measured per-module evidence).

**Status 2026-12-12: open — partial fix landed (the `gettext._tokenize`
dynamic-`re` wall); the umbrella closure project remains.** What landed:

- **Run-time `re` in C++ generator bodies** (`mojo/backend_gimple/cpp_core.py`,
  mirroring the plain path's `emit_methods._lower_re_dynamic_call` /
  `_lower_re_module_call`): pattern-receiver methods and module-`re` calls
  (`compile`/`match`/`search`/`fullmatch`/`findall`/`finditer`/`escape`)
  lower to `mojo_re_compile`/`mojo_re_call`/`mojo_re_exec` instead of the
  scalar `0` stub; `finditer`/`findall` drive an indexed loop over the
  returned `MojoList *`; match-attribute reads go through `mojo_re_getattr`;
  `re.<FLAG>` literals fold to their values. `cpp_async.py` no longer claims
  `re.finditer`/`findall` loops as delegatable generator calls.
- **`global NAME` writes in coroutine bodies** land on the module-globals
  field (`_<mod>_globals.<name>`) the bare-name read arm already resolves
  to — Lib/gettext's lazy `global _token_pattern; _token_pattern =
  re.compile(...)` idiom now compiles and reads back across calls.
- **Match attributes in the runtime** (`runtime/fire_runtime.c`):
  `mojo_re_getattr` answers `lastgroup`/`lastindex`/`pos`/`endpos`/`re`.
  A new presence-flag form, `mojo_re_getattr_ex`, separates "answered the
  word 0" (`pos == 0`, a pattern's `flags`/`groups == 0`) from "absent" —
  `mojo_obj_getattr`'s old nonzero test read those as `AttributeError`;
  present-but-None `lastgroup`/`lastindex` return the shared None box.
- **VERBOSE in the runtime regex engine** (`runtime/fire_re_engine.inc`,
  new `FRE_X` = flag 64): layout whitespace and `#` comments are skipped
  outside character sets; `(?x)`/`(?-x:...)` inline groups work. The engine
  documented itself "(?x)-less" — Lib/gettext's plural-form pattern
  (`re.VERBOSE|re.DOTALL`) matched nothing at all before this.
- **Yield-kind typing** (`mojo/middle/exprtypes.py`): non-struct
  `m.group(...)` types as `char *`, `lastgroup`/`lastindex` reads type as
  `char *`/`int64_t`; body-bound locals take their assignment RHS type in
  the yield-kind scan; a module-global-map miss now falls through to the
  member arms instead of returning None (it preempted `mo.lastgroup`).

Verified: per-module `gettext.py` compiles with real lowering (lazy global
pattern with flags `64 | 16`, finditer loop, `mo.group(kind)`, both
`co_yield`s); 8 new oracle cases `cpp_generator_re_*` in
`test_gimple_generator_runner.py` (35/35 with their neighbours in
`run_mixed_yield_kind_tests`); `test_runtime_re.py` extended (VERBOSE
engine rows, 58/58; program layer now prints `lastgroup`/`lastindex`/
`pos`/`endpos` and a VERBOSE search) PASS; `stdlib-syntax` PASS;
`stdlib-dylib` ratchet PASS (0 modules skipped, dylib loads).

Still refused (pre-existing, not `re`-specific): a method call on an
untyped parameter whose call sites disagree on the receiver type
(`yield mo.group(0)` with `mo` an untyped param) — the call-site typing
gate, unchanged by this round.

Remaining: the rest of the 158-refusal families (measured 2026-12-05; not
re-measured this round — the full inline closure build exceeds 50 min and
surfaces the separate C++ companion family, e.g.
`mojo_class_getattr(...).get(val)` on an `int64_t` receiver in enum
generators, `mojo_getattr_any(f, "_waiters").remove(...)` in
asyncio/concurrent). Next round: re-measure with the commands below and
work the next family (`random`, 19 lines, is the largest single-module
cluster).

**Status 2026-12-05: open, not started — a feature project, not a defect in
any one module.**

This is the end-to-end wall the c-analyzer work ended at. The c-analyzer's
own compile/link bug is fixed (its `COMPILE_FAIL` doc is deleted): the
corpus binary `.tmp/out/cam1` is a valid linked executable, and the
real-checkout entry compiles with **0 errors in `c_analyzer/*`,
`c_common/*`, `c_parser/*`**. What stops the binary is that **no Python
stdlib module is compiled into it at all**. The entry point's first
statement is `argparse.ArgumentParser(...)`, and the binary exits 1 at

    NotImplementedError: argparse.ArgumentParser: module 'argparse' is not
    compiled into this binary

(`argparse` also pulls `gettext` -> `shutil` -> the rest of the closure).

## Measured

The honest reproduction needs the entry under a real CPython checkout.
`imports.cpython_lib_root` walks the entry file's ancestors for `Lib/os.py`,
and this repo's own `Lib/` has no `os.py`, so a `.tmp/ca` corpus build can
never see the host Python stdlib. From its home:

    python3 fire.py build -o .tmp/out/cam_real \
        Tools/c-analyzer/c_analyzer/__main__.py

Result: **0 errors in any c-analyzer module**; **158
`# ERROR: compiling imported module` lines, all in Python stdlib modules**;
the build did not finish inside 50 minutes.

Top refusal counts from that log:

| module(s) | lines |
|---|---|
| `random` | 19 |
| `runpy` | 14 |
| `http.client` | 12 |
| `email.message` / `email.headerregistry` / `email._header_value_parser` | 12 each |
| `tarfile` | 10 |
| `multiprocessing.*` (`.streams`, `.shared_memory`, `.resource_tracker`, `.managers`, `resource_tracker`) | 28 total |
| `java`, `setuptools`, `unittest.mock`, `getopt`, `asyncio.base_events`, `re`, `pydoc`, `pdb` | 2-6 each |

Representative shapes (each is a codegen family, not a one-off):

- `unable to locate module 'java'` / `'setuptools'` — an import of a module
  that is simply absent from the host; a module-missing policy, not codegen.
- `import of 'warn' is ambiguous: ... two different sibling modules that
  both define a free function named 'warn'` — FIXED (try/except import
  alternation: a handler's re-import of a name the try body binds statically
  is dead code; regression `test_import_try_except_arm_alternation.py`).
- `3-argument type(name, bases, namespace) creates a class at run time` —
  the runtime-class-creation feature, already implemented for the literal
  and `type`-metaclass arms, not for a metaclass VALUE
  (`NamedTupleMeta`/`_TypedDictMeta`).
- `a name bound to a container or pointer value (MojoBytes *) elsewhere in
  this function and also to a tagged generator word here cannot also hold a
  value of another C type` — one-C-type-per-local vs a mixed-kind word.
- C++ link-inline units also fail for some (`mojo_getattr_any(f,
  "_waiters").remove(...)` on an `int64_t` receiver in `asyncio`).

## Two directions, and they are different projects

1. **Compile the closure.** Work the 158 refusals down. They cluster into a
   handful of shared shapes (runtime class creation, tagged mixed-kind
   names, container-vs-pointer slots, platform-absent modules, import-arm
   alternation), so this is a sequence of codegen families, not 158
   independent bugs. It is a multi-round project, and it is the direction
   that makes the compiler generally useful on Python source. The sibling
   docs for the individual families live in `bugs/` (`CODEGEN_*`).
2. **Provide a compiled `argparse` subset.** Far smaller end-to-end: the
   corpus's own CLI surface is small (see
   `Tools/c-analyzer/c_analyzer/__main__.py`), so `ArgumentParser`,
   `add_argument`, `add_subparsers` and `parse_args` could be implemented
   in the dialect or linked as a shim. It makes the c-analyzer binary RUN
   without compiling the rest of the stdlib, but it does not advance the
   general closure and can diverge from real `argparse`. Choose this only
   if "the c-analyzer runs" is the goal rather than "the compiler can build
   Python programs".

Neither direction is a c-analyzer codegen fix.
The c-analyzer-side status lives in its per-part commits and the pinned
consumer tests (`test_c_analyzer_plan_shapes_pinned.py` plus the two
per-part pins `test_parse_table_consumer_runtime.py` and
`test_filter_forward_consumer_runtime.py`); the async-with gap found on the same path (`async with` lowered as a sync
`with` on the stack-switch backend) is fixed: see `coro.py::_eligible_async_gen`.

## Re-measure

    python3 fire.py build -o .tmp/out/cam_real \
        Tools/c-analyzer/c_analyzer/__main__.py \
        > cam_real.log 2>&1
    grep -c '^# ERROR: compiling imported module' cam_real.log
    grep '^# ERROR' cam_real.log \
      | sed -E "s/.*module '([^']+)'.*/\1/" | sort | uniq -c | sort -rn

Progress is a falling refusal count with **0 c-analyzer errors**, and the
first target is `argparse` (with `gettext`/`shutil`), because the entry
cannot run until `argparse.ArgumentParser(...)` resolves.

## PARKED 2026-12-13 — cold-resume state record

Owner parked this claim 2026-12-13. This section is the complete resume
record; everything above it (six dated Status entries, rounds 1–7) is the
detailed history and stays authoritative for measurements. Resume here.

**Where:** worktree `work/a20c-6-codegen`,
branch `work/a20c-6-codegen`, claim `a20c-6-codegen` (do not release/renew
without owner direction). Base: master HEAD at branch creation
`cf4aa5a36`. Tree was CLEAN at park time (last commit `64390a25b`); the
only uncommitted change at park time is this doc move + this section.

**Commits on the branch (oldest first):**

- `3f25927fe` — round 1: `tagged_mixed_name` counts default-`None`-param
  copies/`iter()` and word-ternaries as tagged bindings
  (`emit_infra.py`); `_ternary_arms_need_word` moved emit_exprs→emit_infra.
  `http/client.py` + `multiprocessing/shared_memory.py` compile standalone.
- `d8a831532` — round 2 (sibling session, accepted): tarfile compiles
  standalone (presence-set crash `cpp_core._cps_assign_stmt`; bytes-join
  typing in `_quick_type`/`_infer_simple_expr_ctype`; slice-of-mixed-local
  typing; yield-delegate struct elems). Also recorded there: a
  yield-from-field-beside-struct-yield shape compiles but reads wrong
  (named runtime defect, still open — see fifth entry below).
- `583db37a8` — round 3: `_find_body` gate cleared at three loci in
  `coro.py` (call-receiver exemption, hole-only bare-tuple-element
  admission via new `_CALLSITE_PARAM_HOLE_ONLY`, `self.`/`cls.`
  self-delegation in `_is_self_delegation`).
- `ab2ac1f2f` — round 4: `.index()` in generator bodies fixed (receiver
  routing by proven container kind in `emit_methods`, needle-domain
  override `_list_needle_as_elem_domain`, tuple-literal kinds in
  `_literal_kind`, default-evidence + identity-forwarding in the
  call-site scan); container defaults pad real shared cells (tuple +
  method registration in `module_gen`).
- `826bb35fd` — round 5: nested-def captures route by proven container
  kind (enclosing-body `_param_container_types` resolution by name
  containment, coro-body locals folded at collect); bare container yield
  prints correctly (`list` kind twin of `dict` in `coro.py`:
  `_KIND_CTYPE`, `_generator_value_kind`, trampoline unbox arm, async
  shims).
- `63c5e4a40` — round 6: nested-GENERATOR captures type by proven kind
  (`cpp_async._enclosing_scope_with_locals` overrides + coro
  `_container_param_callsites`/`_str_param_callsites`/
  `_container_capture_kind` + moved-generator own-param literal kinds);
  typed-list `index`/`count`/`remove` arms in `cpp_core`.
- `64390a25b` — round 7: pdb dropper fixed (`_is_async_method_call`
  kwargs restriction lifted in `coro.py`; generator-method kwargs bind
  by name in `emit_methods._lmc_generator_method`).

**Measured evidence at park (all genuine both-twins-run oracles unless
noted):** mixed-kind pins 12/12 (`test_codegen_mixed_kind_local.py`);
mixed-yield subset 53/53 (`run_mixed_yield_kind_tests`); cold
`compile_stdlib.py -j8` PASSED 610 / FAILED 0 (U=0) in rounds 5–7
(peak 2.8–3.1 GB). `tools/suite.py stdlib` was attempted every round
3–7 and never spawned (fleet saturation; 47–48 min queued inside suite
admission each time, killed by exact pid) — the direct cold run is the
same script to completion; suite PASS is UNVERIFIED for rounds 3–7
(round 2 reported suite PASS on a lighter fleet). Standalone-clean
modules at last survey: tarfile, http.client,
multiprocessing.shared_memory, random, argparse, re, enum, runpy,
getopt, quopri, shutil, gettext (cpp), pydoc, bisect, operator.
(`statistics` correction in round-2 entry stands: refuses at base too,
nested-generator capture gate, pre-existing.)

**Unverified caveats:** (a) a mid-round-7 harness daemon stop rolled
`cpp_async.py`/`cpp_core.py`/`module_gen.py` back to HEAD; round-6
equivalents were already committed there, and the nested-gen matrix +
pdb gate were re-verified on the restored tree before the final commit —
but the 53/53 subset and cold-610 runs of round 7 were measured on the
pre-rollback tree (functionally superset-identical for those paths).
Re-run subset + cold sweep on resume before trusting them blindly.
(b) No full inline closure build was ever re-measured (still >50 min);
all closure progress evidence is per-module standalone compiles.

**Remaining items, in resume order (loci from the Status entries above):**

1. **`bpayload` declaration agreement** (`email/message.py`
   `MIMEPart_get_payload`/`EmailMessage_get_payload` line 323 store):
   module-pass scratch types `payload` from its declared `int64_t`
   field (copy contributes no container kind) while emission-time
   seeding types it `MojoList *` from container usage; declaration
   follows the former (`MojoBytes *`), so the copy store refuses.
   Next step: plumb the emit-time container observation into the
   module-pass scratch for exactly this shape (dyn local bound from a
   mixed field read and used as a container), land only with
   build+run pins (subclass `get_payload` decode on real bytes walks).
   Bytes-as-container-kind in the pre-pass conflict set is already in
   (round 5) and fires only where the scratch already sees both kinds.
2. **`pdb.py` mapping-pattern `case`** (`_PdbServer`, line 2759+):
   parser reads pattern as dict display; match lowering refuses
   honestly. Needs mapping-pattern lowering in the match emitter.
   (The `Pdb(...)` ctor gate above it is FIXED — round-7 entry.)
3. **`tokenlist` polymorphic struct param**
   (`email/_header_value_parser.py`, `module_gen._infer_param_types`
   raise): needs proven-container routing for ordinary-body params or
   a boxed-param representation with proven dispatch soundness.
4. **`unittest.mock` first gates**: nested generator capturing `_state`
   (capture model), unresolved `_Call(...)` in `_execute_mock_call`,
   sync `with` in async `patched`. **`asyncio.base_events`**: `async
   with` on an uncompiled manager. **`email.headerregistry`**: 3-arg
   `type()` runtime class creation (separate feature; do not force).
5. **Round-2 leftover**: `yield from self.<field>` beside a
   struct-pointer yield compiles (tagged-word join) but consumer reads
   wrong values (compiled 0 vs CPython 6) — delegate emission under a
   struct-join promise. **Round-5 leftover**: nested GENERATOR capture
   via cpp nested path was fixed round 6; the remaining named item is
   the round-2 yield-delegate runtime defect only.

**Blockers:** none technical for resume; fleet saturation is the only
recurring friction (suite admission starves; direct cold
`compile_stdlib.py -j8` is the accepted fallback per rounds 3–7).
