> **2026-12-22: the bug is closed; this file is now the design record for `mojo/tsolve`.** S1-S6 are landed and S4/S5/S6 are on by
> default (fleet probe 312 identical / 0 different / 2 refused; the two refusals are generator companions the Python reference
> refuses alike). It was a bug doc under bugs/focus until then. One check is the owner's by policy, not an agent's:
> `bootstrap-verify` / `make gate` on the default-on tree. The "Status" log below is history, newest entries last.

# GIR: a whole-closure type solver (`mojo/tsolve/`)

Design and staged plan, written 2026-11-24. The first consumer is
the import-cycle back-edge fix (S1; now landed, its record deleted with the fix). The later stages
are the road to one type solver that answers every signature, field and local type in
the program. Unboxed code depends on that: a value can only be emitted unboxed when
something has proved its type.

The GIR rule 2 (self-hostable code) applies to every file
named here.

## 1. Why a solver, and why not the existing inference

Today types come out of about a dozen passes inside `gen_module_impl`
(`_gmp_infer_return_types`, `_gmp_infer_return_types_fixpoint`,
`_gmp_infer_return_types_late`,
`_gmi_apply_call_site_param_evidence`, `_gmp_collect_param_value_obs`, ...). They
run **per module, depth-first, during code generation**, and they write C spellings
into name-keyed dictionaries on `gen`. That has three consequences:

1. **An answer exists only after its module has been compiled.** When modules import
   each other in a cycle, the importer runs first and cannot see the answer.
   The self-host closure has one import cycle of 76 of its 107 modules (measured
   2026-11-24 with a Tarjan pass over `fire.py`'s imports), so this is the normal case.
2. **Running the existing inference "early" is not pure.** Measured 2026-11-24 (probe
   described in the extern-return-types doc): calling `gen._infer_return_type` on a
   definer's `FunctionDef` from the importer gave the right answer for 29 of 32
   functions, but it changed the generated C of the whole closure. `_tN` temps,
   `bb_N` labels and `_slit_N` pool entries shifted, adding 1,369 lines. The engine
   allocates while it infers, so it cannot be used as an oracle.
3. **There is no single answer to audit.** The same fact (the return type of `f`) is
   recomputed by three passes plus `gen_func`, with "last writer wins".

A solver fixes all three. It runs once, before any code generation, over the
whole closure. It is pure: it reads ASTs and produces a table. It has one answer
per symbol, built from a lattice with a stated join.

## 2. The three IR forms

All in a new package `mojo/tsolve/`. Every file follows the self-hostable-code rule: plain
classes, every field annotated in `__init__`, no closures, no lambdas, no `re`, no
tuple unpacking, no `getattr`, no generators. `mojo/tsolve` must not import
`gimple_codegen` or anything in `mojo/backend_gimple/`. It may import `fire_compiler`
for the AST node classes. The one exception is `lower.py` (§2.4), which takes `gen` as
a parameter and calls only `gen._resolve_type`.

### 2.1 `sty.py`: source-level types (the lattice)

```
class STy:
    def __init__(self, kind: str, name: str, args: list):
        self.kind: str = kind     # see KINDS
        self.name: str = name     # class name when kind == 'struct', else ''
        self.args: list = args    # list/set: [elem]; dict: [key, val]; tuple: slots
        self.key: str = ...       # canonical spelling, e.g. 'list[str]', 'struct:Token'
```

`KINDS = bot none bool int float str list tuple dict set struct func dyn`.

- `bot` means no information yet. It is the solver's starting value and the identity
  of `join`.
- `dyn` means conflicting or unknowable. It is the top of the lattice and lowers to the
  boxed word.
- Constructors: module constants `BOT NONE BOOL INT FLOAT STR FUNC DYN`, plus
  `list_of(e)`, `set_of(e)`, `dict_of(k, v)`, `tuple_of(slots)` and `struct_of(name)`.
  Each one returns an interned instance (a module dict keyed by `key`), so equality is
  `a.key == b.key`.
- `join(a, b)` is the only place two types are combined. The rules, in order:
  1. If `a` is `bot`, the result is `b`. If `b` is `bot`, it is `a`. Equal keys give `a`.
     The identity is for a variable's STATE ("nothing arrived yet"). An operand that
     EVALUATES to `bot` is an unknown VALUE flowing in, and the term waits for it rather
     than answering with the other operands alone (§2.3, "unknown joins wait", 2026-12-09).
  2. `none` joined with `str`, `list`, `tuple`, `dict`, `set` or `struct` gives the
     other side, because every pointer is nullable in the C representation. `none`
     joined with anything else gives `dyn`.
  3. Two values of the same container kind join elementwise. Tuples of different
     arity give `list_of(join of all slots)`. A `tuple` joined with a `list` gives
     `list_of(join of elements)`.
  4. `int` joined with `float` gives `float`: Python's numeric promotion, taken
     when the S2 shadow measurement showed the backend emitting `double` for
     both corpus rows that reach this join (see Status 2026-12-09). Everything
     else gives `dyn`. That includes `bool` with `int` and `bool` with `float`.
- `cap(t)` limits nesting to depth 3 (deeper `args` become `dyn`). `join` applies it,
  so the lattice has finite height and the solver terminates.
- `from_annotation(text, class_names)`: parses an annotation string into an STy.
  `int Int Int64 → INT`, `float Float64 → FLOAT`, `bool Bool → BOOL`,
  `str String StringLiteral → STR`, `None → NONE`, `list/List[X]`, `dict/Dict[K, V]`,
  `set/Set[X]`, `tuple/Tuple[...]`, `Optional[X]` and `X | None` (that is `join(X, NONE)`).
  A name in `class_names` gives `struct_of(name)`. Anything else gives `DYN`. It splits
  on top-level commas with a small hand-written scanner, not `re`.

### 2.2 `summary.py`: the constraint IR

A function body is summarized as **flows**, written `term → var`, meaning the value
of the term may reach the variable. The flows are flow-insensitive: statement order
and control flow are ignored. That is deliberate. It is what keeps the summarizer
small and the solver monotone.

```
class Term:                      # an expression whose type the solver evaluates
    op: str        # const | var | call | method | field | elem | slot | dval | join | narrow
    ty: STy        # const
    var: int       # var
    name: str      # call: callee FuncKey; method/field: member name; slot: index; narrow: class
    args: list     # sub-terms (receiver first for method/field/elem/slot/dval)

class Flow:
    src: Term
    dst: int       # TVar id

class FnSummary:
    key: str              # FuncKey: abspath + '\x1f' + 'f' or 'Cls.m'
    params: list[int]     # TVar per parameter (self included for methods)
    param_names: list[str]
    ret: int              # TVar
    annotated_ret: bool   # True: ret is pinned to the annotation (no inference)
    decidable: bool       # False for overload sets, generators, async defs, nested defs

class ClassSummary:
    name: str; path: str
    bases: list[str]
    fields: dict[str, int]          # field name -> TVar
    methods: dict[str, FnSummary]

class Program:
    vars: list[STy]                 # the solution, indexed by TVar id
    pinned: list[bool]              # annotated: flows into it are ignored
    flows: list[Flow]
    fns: dict[str, FnSummary]       # FuncKey -> summary
    classes: dict[str, ClassSummary]  # class name -> summary (first definition wins;
                                      # a second same-named class marks both 'dyn')
    field_index: dict[str, list[int]] # field name -> every class's TVar for it
```

`FuncKey` is a path plus a name. It is not a module qualifier, because the
qualifier spelling drifts between importer and definer, and `_PUBLISHED_DEF_PTS`
uses the path for the same reason (see its comment in `mojo/middle/funcs_shared.py`).

### 2.3 `summarize.py` (AST to Program) and `solve.py` (Program to solution)

`summarize_closure(root_path, root_stmts, load) -> Program`.

`load(module_ref, importer_path)` returns `(abspath, stmts)` or None. The compiler's
`load` must resolve and parse exactly as `_compile_imported_module` does
(`imports.resolve_source`, then `Parser(py_tokenize(src)).parse_module()`, then
`ast_rewriter.rewrite`). Factor that parse into one helper,
`funcs_shared.parse_module_file(path)`, and call it from both places. Do not keep two
copies.

The summarizer walks the closure breadth-first from the root, following
`ImportStmt`/`FromImportStmt` at any depth, including imports inside functions. That
is the same closure `do_imports` compiles. Per module it records a name environment,
`name → FuncKey | class name | module path | global TVar`, from top-level `def`,
`class`, `X = ...` and the import statements. Module globals are TVars too.

Rules for statements, all producing flows:

| statement | flows |
|---|---|
| parameter `p: T` | `const(from_annotation(T))` → p, and p pinned |
| parameter default `p=e` | `term(e)` → p |
| `self` in a method of class C | `const(struct_of(C))` → self, pinned |
| `x = e`, `x: T = e`, walrus | `term(e)` → x (with an annotation: const and pinned) |
| `a, b = e` | `slot(e, i)` → i-th name |
| `for x in e` | `elem(e)` → x |
| `with e as x`, `except E as x` | `const(DYN)` → x |
| `return e` / bare `return` | `term(e)` / `const(NONE)` → ret |
| body can fall off the end | `const(NONE)` → ret (fall-off = last statement is not `return`/`raise`) |
| `self.f = e` in a method | `term(e)` → class field f |
| class-level `f: T` | `const(T)` → field f, pinned |
| call `f(a0, a1, k=a2)` to a resolved FuncKey | `term(ai)` → param i (by position, keywords by name). A `*`/`**` SPREAD is not an argument: its operand is evaluated and contributes no flow, and a spread ends positional assignment (`f(*a, x)` puts `x` at an arity only the run time knows) — see Status 2026-12-09 |

Inside the then-branch of `if isinstance(n, C):`, an `IdentExpr` `n` summarizes as
`narrow(C)`. That evaluates to `struct_of(C)` when C is a closure class, else `dyn`.
This is the only flow-sensitive rule.

Expressions map to terms:

| expression | term |
|---|---|
| `IntLiteral`, `FloatLiteral`, `BoolLiteral`, `NoneLiteral` | const INT / FLOAT / BOOL / NONE |
| `StringLiteral`, f-strings, `%` with a string left operand | const STR |
| `ListExpr`, `SetExpr`, `DictExpr`, `TupleExpr` | const containers; element terms joined via `join` terms; empty gives `list_of(BOT)` etc. |
| `BinaryOp` `+ - * // %` | `join(left, right)`; `*` is the `mul` term: repetition keeps the repeated operand's type when the solver proves it a `str`/`list`/`tuple` (a `str` times an int, either way round), else the operands' join (2026-12-09) |
| `BinaryOp` `/` | FLOAT |
| `and` / `or` | `join(left, right)` |
| `CompareChain`, `not`, `in`, `is` | BOOL |
| `UnaryOp -`/`+` | the operand |
| `TernaryExpr` | `join(then, else)` |
| `IdentExpr` | `var` (local, param, global), or `const(FUNC)` for a function name |
| `MemberExpr` on a module alias | that module's global or function |
| `MemberExpr` otherwise | `field(receiver, name)` |
| `SubscriptExpr` with a `SliceExpr` index | the container term |
| `SubscriptExpr` with an int literal | `slot(container, i)` |
| `SubscriptExpr` otherwise | `elem(container)` (`elem` of a dict is its value; of a str is STR) |
| `LambdaExpr` | const FUNC |
| call of a closure function | `call(FuncKey, args)` |
| call of a closure class | `const(struct_of(C))`, with args flowing to `C.__init__` params |
| `obj.m(args)` | `method(obj, m, args)` |
| builtins | the table below |
| anything else | const DYN |

**Unknown joins wait (2026-12-09).** Every join the solver EVALUATES — the `join` term
(arithmetic, `and`/`or`, the ternary, `min`/`max`, `getattr` with a default), the
`mul` term when neither side is a determinate repetition operand, the
container contents of a list/set/dict literal, the field-name unanimity join over a
`dyn` receiver, and `dict.get`'s value-or-default — WAITS (`bot`) when an operand
evaluates to `bot`: an unknown operand means "a value of unknown type flows here", and
joining it away answers with the resolved operands alone, which under-approximates. The
answer waits because a variable only grows: when evidence resolves the unknown, the
re-queued flow answers it (the 4.2d principle, applied where the lattice's bot identity
cannot be). One exception, the existing append rule: growing a RESOLVED container with an
unknown element widens the element to `dyn` (`append`/`add`/`extend`/`setitem` agree),
because the container's kind and resolved element are facts the term must not drop.
Before this rule `x // y if y else None` with no call-site evidence answered `none` →
`void`, and an import-cycle back-edge froze that `void` (Status 2026-12-09).

Builtin calls: `str repr format chr ''.join → STR`; `int len ord hash id → INT`;
`float → FLOAT`; `bool isinstance hasattr callable any all → BOOL`;
`list(x) sorted(x) → list_of(elem(x))` (no argument: `list_of(BOT)`);
`tuple(x) → list_of(elem(x))`; `set(x) → set_of(elem(x))`;
`dict(x) → x` (no argument: `dict_of(BOT, BOT)`); `min/max/abs → join(args)`;
`range → list_of(INT)`; `getattr(o, 'lit', d) → join(field(o, 'lit'), d)`.

`solve.py`: `solve(program) -> None`, which fills `program.vars`. It is a worklist:

1. Seed: every non-pinned var is BOT, and every pinned var holds its constant.
2. For each flow, evaluate `src` and set `vars[dst] = join(vars[dst], value)`. When the
   value changes, queue every flow whose `src` reads `dst`. Each flow records the
   vars it read during evaluation in `depends: dict[int, list[int]]` (var → flow ids).
3. Term evaluation:
   - `method`: on `struct_of(C)`, look up `C.m`, walking `bases`. The result is its
     `ret` var. The first time a given call-site term resolves to `C.m`, add arg → param
     flows — keyed by the term, not the flow, because every method term is also the src of
     a flow into one shared variable nothing reads (`Program.discarded_var`): a call whose
     value is discarded (a bare statement, a `print(...)` argument) is evaluated anyway,
     so its arguments still flow, and a term read by several flows flows them once. This
     is the only place flows are created during solving. On a `str`
     receiver use the str-method table (`strip lstrip rstrip replace lower upper
     join format → STR`, `startswith endswith isdigit ... → BOOL`,
     `split splitlines → list_of(STR)`, `find index count → INT`). On `list`:
     `pop → elem`, `copy → same`. On `dict`: `get → join(val, default)`,
     `pop setdefault → val`, `keys → list_of(key)`, `values → list_of(val)`,
     `items → list_of(tuple_of([key, val]))`, `copy → same`. Anything else gives DYN.
   - `field`: on `struct_of(C)`, the field var (walking `bases`). When the receiver
     is BOT or DYN, join every class's var for that field name (`field_index`).
     That is the "field name is unanimous" rule the backend already applies.
   - `elem`, `slot`, `dval`: read the container's `args`.
4. Stop at the fixpoint. Assert iterations ≤ 64 × number of flows, so a lattice bug
   cannot hang the compiler.

Determinism: modules in BFS order, flows in creation order, a FIFO worklist with a
`queued` bitmap. Two runs must produce identical `vars`; a unit test checks it.

### 2.4 `lower.py`: STy to C (the lowering pass)

`ret_ctype(gen, sty) -> str` is the only STy-to-C mapping:

| STy | C |
|---|---|
| `bot`, `none` | `void` |
| `bool` | `_Bool` |
| `int`, `func`, `dyn` | `int64_t` |
| `float` | `double` |
| `str` | `char *` |
| `list`, `tuple` | `MojoList *` (an unannotated tuple is a runtime tuple, see `_body_builds_struct_tuple`) |
| `dict` / `set` | `MojoDict *` / `MojoSet *` |
| `struct` C | `gen._resolve_type(C)` (it knows the struct's emitted C name) |

A `none` RETURN is the one row the lattice cannot settle alone: the backend spells
a function that never produces a value `void`, and one whose `return` produces
Python's `None` the boxed word (measured; and it never ADOPTS `void`). So
`Solution.ret_ctype` lowers a solved `none` by the SHAPE its return sites allow
(`FnSummary.none_shape`, `lower.none_ret_ctype`) — `void` for a fall-off or bare
`return`, the boxed word for `return None` — and claims nothing when the sites do
not decide it. The row above is the mapping once the answer is claimed.

When GIR stage 4 (one type vocabulary) lands, this returns a `mojo.ir.types.Type`
instead of a string. That changes this file only.

### 2.5 The query API (`mojo/tsolve/__init__.py`)

```
class Solution:
    def ret_ctype(self, gen, path: str, name: str) -> str | None
        # None unless the function is in the closure, decidable, and UNANNOTATED
    def ret_sty(self, path: str, name: str) -> STy | None     # tools and tests
def solve_closure(root_path: str, root_stmts: list, load) -> Solution
```

## 3. Stages

Each stage is shippable on its own and has its own acceptance test.

- **S1: the solver and its first consumer.** §2 in full, plus the integration in
  the import-cycle back-edge fix (landed). The solver's answer is used only for a
  return type an importer needs before its definer has analyzed. Everything else
  still comes from the existing passes, so C output is unchanged for any program
  without an import cycle.
- **S2: shadow report.** `tools/tsolve_report.py <root.py> <dump.ci>` compares the
  solver's lowered return type with the definition the backend emitted, for every
  unannotated free function and method. It prints agreement and the disagreeing
  rows. Disagreements are worked down by adjusting `join`, the builtin tables, or
  the summarizer, each with a unit test. Track the number in this doc's Status.
- **S3: returns come from the solver.** Once S2 agreement is 100% on the pydiff
  corpus and the self-host closure, delete `_gmp_infer_return_types` and
  `_gmp_infer_return_types_late` (`_gmp_infer_unannotated_function_returns` was
  deleted 2026-12-10, see Status). `_gmp_infer_return_types_fixpoint` is NOT a
  return-type pass (it infers `_return_elem_types`, the element types of returned
  containers) and is out of S3's scope. `_home_def_return_types` is then seeded
  from the solution at module start. Oracle: `tools/c_oracle.py check` identical.
- **S4: parameters and the overload hash.** The solver already computes parameter
  types (call-site flows). Make `overload_suffix_for` read the solved parameter
  ctypes, so both halves of a mangled symbol come from one computation. That deletes
  `_PUBLISHED_DEF_PTS`, `_home_def_param_types` and the call-site evidence passes
  (`_gmi_apply_call_site_param_evidence`, `_gmp_collect_param_value_obs`, the
  struct/scalar observation passes).
- **S5: class layouts.** Field types come from `ClassSummary.fields`. That deletes
  the field inference in `_gmp_register_struct_fields` and the hand-written
  self-host tables in `_gmp_selfhost_ast_layouts` (see
  the `MojoList * + double` lowering fix `52e02dc2d`).
- **S6: locals and unboxing.** Expose `local_sty(fn, name)`. A local whose solved
  type is a scalar or a concrete container is declared with that C type; only `dyn`
  stays a boxed word. This is the performance stage. It replaces the name-keyed
  side tables (`_elem_types`, `_boxed_vals`, `_dyn_word_vals`, ...) that
  the GIR diagnosis counts.

## 4. Tests (`test_tsolve.py`, registered in the `check` bucket, `tiny`)

Pure unit tests, with no compile:
- the `join` table, row by row, including the `none`-pointer rule and `cap`;
- `from_annotation` over every row of §2.1;
- the summarizer on small source strings (parse with `fire_compiler`), checking the flows;
- the solver on mutual recursion across two modules (`a.f` returns `b.g()`, `b.g`
  returns `[a.f()]`, with a fixpoint at depth 3), a method through `self`, field-name
  unanimity, isinstance narrowing, tuple returns, `None`-or-`str`, an annotation
  beating a flow, and a call into a class constructor;
- determinism: solving twice gives identical `vars`;
- `ret_ctype` over every row of §2.4.

## Done when

The doc is the roadmap for `mojo/tsolve` and is deleted only when S6 lands;
until then each stage has its own acceptance, in order:

- **S1 (landed):** `python3 test_import_cycle_sigs.py` passes — an import-cycle
  back-edge gets the solver's return type, output matches python, no conflicts;
  its second case (2026-12-09) also proves a definition reached through a `*`
  spread does not freeze the spread's container type; its third case (2026-12-09)
  also proves a `join` with an unknown operand does not answer `void` for the
  back-edge to freeze.
- **S2:** the shadow report agrees with the backend on BOTH corpora it names,
  with CONFLICT = 0 (the report's exit code is the gate):
  `python3 tools/tsolve_report.py --corpus tools/pydiff_corpus` (no artifact
  needed; it generates each program's C in process), and the self-host closure
  report `python3 tools/tsolve_report.py fire.py stage1/fire.ci` (the
  `tsolve-report` check job runs it whenever the bootstrap artifact exists).
  The unit rows behind both live in `python3 test_tsolve.py`.
- **S3:** on the solver path (`do_imports=True`), returns come from the
  solution (the four `_gmp_infer_return_types*` passes are deleted on that
  path); on the no-import path, the measurement pass
  `_gmp_infer_return_types` provides return types. `tools/c_oracle.py check`
  is identical on the solver path. (Decision: Option A — keep measurement on
  no-import path; solver answers on solver path. Recommended per
  2026-12-10 "Decision needed" entry.)
- **S4-S6:** as specified in §3, each with its own acceptance test. Their solver-side queries
  (`Solution.param_ctype`, `field_ctype`, `local_ctype`) and shadow reports
  (`tools/tsolve_report.py --params|--fields|--locals`) landed 2026-12-11; the backend ADOPTION
  of S4, S5 and S6 exists behind `FIRE_TSOLVE_PARAMS=1` / `FIRE_TSOLVE_FIELDS=1` / `FIRE_TSOLVE_LOCALS=1`, all default off (Status 2026-12-12 and 2026-12-12 S5/S6).

## Status

- 2026-11-24: designed. Nothing implemented. S1 is specified together with its
  consumer: the import-cycle back-edge fix (landed; its record deleted with the fix).
- 2026-12-06: S1 complete (solver + import-cycle back-edge fix). S2 shadow report
  tool `tools/tsolve_report.py` created and registered in `check` bucket. First
  run shows 1 MATCH, 1 MISMATCH (cas.py:lookup char* vs int64_t), 2748 SOLVER ONLY,
  5266 BACKEND ONLY over self-host closure.
  - The MISMATCH is a `refined` disagreement: solver correctly infers `char *` for
    `cas.lookup` (ternary of annotated `str` and `None`), but backend boxes both
    branches to `int64_t`. This is a backend weakness, not a solver bug.
  - Solver correctness verified on test cases: ternary `str | None -> str`,
    `os.path.exists -> bool`, `path_for -> str`, etc. all correct.
  - Next: work down disagreements by running shadow report on pydiff corpus
    and stdlib, categorize all disagreements, fix any solver bugs, document
    refined cases.
- 2026-12-08: S2 shadow report made usable. The 2026-12-06 numbers (1 MATCH, 5,266 BACKEND ONLY) were the
  matcher's, not the solver's: it matched only symbols ending in a six-hex overload id, split
  `qual_name_hash` with `rsplit('_', 2)` (wrong for any name holding an underscore), ignored methods
  (`Class.m` -> `Class_m`) and prototypes, and counted global getters and registration stubs as "backend
  only". `tools/tsolve_report.py` now strips the overload id as a suffix, tries every dotted suffix of the
  module name as the qualifier, maps methods, reads prototypes (with or without `extern`), lets overloads
  sharing a base match if any agrees, and counts generated symbols and never-compiled modules apart
  (`tools/tsolve_report.py [-v] fire.py stage1/fire.ci`, unit-tested in `test_tsolve.py::ShadowReportMatching`).
  On `stage1/fire.ci`: **MATCH 1,610, MISMATCH 221, SOLVER ONLY 7, NOT EMITTED 925** (92% of the 1,831
  comparable rows agree; `NOT EMITTED` is whole modules the solver follows through nested imports that the
  backend closure never compiled, e.g. `myinterpreter.py`, `formal/*`).
  - One solver bug found and fixed by the first readable report: `s[a:b]` was `dyn` (the parser hands a
    slice over as a `SliceExpr` with `obj`), so every function returning a string slice came out
    `int64_t`. It now has its container's type, a tuple slice the list of its slots
    (`slice` op in `summarize`/`solve`; `test_tsolve.py::Slices`).
  - The 221 mismatches, by (solver -> backend): `char *` -> `int64_t` 50, `int64_t` -> `char *` 37,
    `void` -> `int64_t` 28, `int64_t` -> `MojoList *` 24, `MojoList *` -> `int64_t` 14, `_Bool` -> `int64_t` 13,
    `MojoDict *` -> `int64_t` 8, `int64_t` -> `double` 6, then single digits of struct pointers.
    Where the BACKEND says `int64_t` (about 120 rows) the solver is the precise one (`refined`, the backend
    boxes); where the SOLVER says `int64_t` (`dyn`) and the backend a concrete type (about 80 rows, e.g.
    `MojoInstance.__str__`, `_constraint_text`, `_attr_close_match`, `_elem_stored`, the `emit_calls`
    splat binders) the solver lacks precision and these are the S2 work list: each is a `dyn` the summarizer or
    a builtin table does not resolve (a method call returning `str(...)`, a conditional `None`/`str`
    through an attribute call, a callee in another module returning a list).
  - `tools/tsolve_report.py --explain fire.py "<module.py>:<Name>"` prints each return site of a function with the
    term and what it evaluated to (the `dyn` sub-term is expanded), which is how the list below was triaged. A second solver
    fix came out of it: `'a' + x` / `'ab' * n` is a `str` whatever `x` is (it must be one or the expression raises), but
    the summarizer joined the operands, so `'calling ' + n.func.name` was `dyn` (MATCH 1,613, MISMATCH 218).
    Triage of the other `dyn` rows with the tool: they are mostly CORRECT answers the backend erases. `_elem_stored`
    returns a `Type` struct or a `str` (join of two pointer kinds = `dyn`; the backend says `char *`);
    `_ParamFlow._sources_ok` returns `bool` or a `str` reason (the backend calls that `char *`, a bool as a pointer);
    `_constraint_text` returns `e.name`/`e.member` of an unannotated `e` (the field name is declared in classes of different
    types, so unanimity fails and `dyn` is the honest answer; the backend uses its own one-type guess). So the 80-odd
    "solver `dyn`, backend concrete" rows are not a precision backlog to chase one by one; they are the places where the
    backend's erasure and the solver disagree, and they belong in the S3 decision (adopt the solver's `dyn`/boxed word) rather
    than in solver patches.
  - Next: take that list in order, fixing `join`/builtin tables/summarizer with a unit test each, and re-run the
    report; track MATCH/MISMATCH here. The S3 gate (100% on the pydiff corpus and the self-host closure) needs
    the `refined` class decided first: either the report treats solver-precise/backend-boxed as agreement,
    or S3 lands with the backend adopting the solver's type.
- 2026-12-08 (later): the S3 agreement rule is decided and the report enforces it. A solver/backend difference is one of
  `refined` (the backend boxed the type to `int64_t`, or erased a class instance to `char *`: the solver is the precise side),
  `erased` (the solver says `dyn`, the honest join of unlike kinds or a failed field-name unanimity, where the backend picked a
  pointer type), `entry` (`main` returns `int` whatever the source says) or `conflict` (both sides concrete and different:
  one is wrong). **S3's gate is CONFLICT = 0** (the report now exits 1 on any conflict), and `refined`/`erased` are the S3
  landings themselves: the backend adopts the solver's type, or the function returns the boxed word. On `stage1/fire.ci`
  (the self-host closure): MATCH 1,613, **CONFLICT 0**, REFINED 141, ENTRY 1, ERASED 76, SOLVER ONLY 7, NOT EMITTED 925.
  The four conflicts the first classification showed were not disagreements: `main` (`int`), and three class instances
  (`STy *`, `Ex *`) the backend returns as `char *`.
  - Remaining S2 work: (1) the 7 solver rows in compiled modules with no symbol (`close`/`write`/`free` methods of
    `myinterpreter.py` classes and `_Solver.read`: methods the backend names differently or inlines); (2) the same report on
    the pydiff corpus (the S3 gate names both corpora; only the self-host closure is covered); (3) the 925 `NOT EMITTED` rows
    need a dump that compiles those modules to be compared at all.
  - S3 can start on the 141 `refined` rows (the first function whose return the backend takes from the solver, under
    `tools/c_oracle.py check`), since the gate it names is met on the corpus measured.
- 2026-12-09: **S3 first landing** (`3d1092df7`). `emit_funcs._adopt_solver_refinement`, called from `_record_home_def_return_type`
  (which the three inference passes and `gen_func` all go through), makes the backend take the solver's return ctype when the
  row is `refined` (the backend measured the boxed word, the solver knows a pointer or `_Bool`) for an unannotated function the
  solver knows; `weak`, `conflict`, annotated and unsolved rows keep the measured type. The ledger counts `adopted`
  (`FIRE_TSOLVE_LEDGER=<file>`). Checked: `test_tsolve.py` 106/106 (`AdoptRefinement`), `compile_stdlib.py` FAILED 0,
  `build_stdlib_dylib.py` 0 skips (all CAS hits, so it does not exercise this), the stage-1/stage-2-cc rebuild 4/4 with the
  compiled compiler dumping `module_shared.py`/`emit_funcs.py` clean, and a two-module build whose `str | None` returns
  (`helper.pick`) are adopted and print what CPython prints, while an int-valued dict lookup stays `dyn`.
  - Remaining for S3: the 76 `erased` rows (the solver says `dyn`, the backend a pointer: the function must return the boxed
    word, which changes every caller and so needs the whole-closure `bootstrap-verify` byte-identity run, not yet done on this
    change); then deleting `_gmp_infer_return_types*` once the closure's `adopted` + `same` covers every unannotated function.
    `tools/tsolve_report.py` against a fresh `stage1/fire.ci` gives the new REFINED count (it should drop toward 0).
  - S4-S6 not started (S4 adoption: see Status 2026-12-12).

- 2026-12-08 (S2, second corpus): the report now covers the pydiff corpus — the S3 gate's second corpus — as
  `python3 tools/tsolve_report.py --corpus tools/pydiff_corpus`: each program's C translation unit is generated
  in process (no gcc, no dump artifact), solved, matched and classified by the SAME tally as the single-dump mode
  (one `tally_matches`/`print_summary`, not a parallel count). On all 292 corpus programs, 0 compile/solve errors:
  **MATCH 284, CONFLICT 0** (the gate), REFINED 8, ENTRY 275, ERASED 14, SOLVER ONLY 0, NOT EMITTED 0. The first
  run had 8 SOLVER ONLY rows and one real precision gap; both are fixed below, each with a unit test in
  `test_tsolve.py` (`DiscardedCalls`, `ShadowReportMatching`).
  - **Solver fix — a discarded method call now flows its arguments.** A method's arg→param flows are made when the
    solver EVALUATES the `method` term, and the solver only evaluates flow sources — so a call whose value goes
    nowhere (a bare statement, a `print(...)` argument) was never evaluated and its arguments never flowed:
    `print(c.open(42))` left `open`'s param `bot`, a field written from it stayed `none` where the honest answer
    is the join with the argument's type (`classes/03`'s `Connection.close` came out `void`, the backend `int64_t`;
    `classes/41`'s bare `c.open(42)` the same). Every method term is now the src of a flow into one shared variable
    nothing reads (`Program.discarded_var`), so it is always evaluated; the solve-time resolution key moved from
    (flow, method) to (call-site term, method) so a term read by both its sink flow and a real flow flows its
    arguments exactly once. §2.3 step 3 updated to match.
  - **Report fix — the backend's `_safe_name` rename.** The backend emits a C keyword or reserved C function under a
    `mojo_`-prefixed name (`_func_csym`/`_struct_method_csym` call `mojo.middle.types._safe_name`): a method `remove` is
    `Cls_mojo_remove`, a free function `double` is `mojo_double` (+ overload id). The matcher tried only the plain
    spelling, so every such row was SOLVER ONLY — all 8 corpus rows were this class (`Connection.open`,
    `Inventory.remove`, `double`, `remainder`, `rename`, ...). `symbol_variants` now offers the renamed spelling
    too, importing the backend's own `_safe_name` (the one source of truth, not a copy of its frozensets) — which is
    what lets the matcher follow later renames with no code change: when the five names whose `mojo_<name>` the
    runtime itself owns (`read`/`write`/`open`/`close`/`strlen`, fire_runtime.c) moved to `mojo_fn_<name>`
    (84f36c73e), only the tsolve tests' expected symbols needed updating.
  - **Parser fix — a weak collision stub is not an emitted return type.** The `#ifndef _MOJO_STUB_<name>` preamble
    declares `T name(...);` for names the program does NOT define (a collision guard; 83% of the corpus's old
    BACKEND ONLY rows). The parser recorded it, which could FALSE-match a solver row for a module the dump never
    compiled (the row belongs to a not-emitted module and must stay SOLVER ONLY). `...`-parameter declarations are
    now skipped; BACKEND ONLY over the corpus fell 24,819 → 3,505, the remainder verified as synthesized symbols
    (runtime externs like `copysign`/`getpid`, the `_gimple_main`/`_toplevel` wrappers, `main_func`) — no row names
    a function the corpus defines.
  - The 8 REFINED and 14 ERASED corpus rows were triaged with `--explain`: none is a solver bug. The refined rows
    are the backend boxing (S3 adopts the solver's type); the erased rows are honest joins the backend erased to a
    pointer (mixed-type lists like `Queue.dequeue`, closure factories like `make_greeter`, int∪float). Two rows
    (`flow/35`'s `scaled`: `n * SCALE` with `SCALE = 2.5`; `min/true_division_truncates`'s `g`: `x = 9; x /= 2`)
    are the measurement §2.1 rule 4 asks for — the backend says `double` where the lattice's `join(int, float) =
    dyn` says `dyn`; changing that rule is a lattice decision with its own test, reserved to S2→S3, not a patch
    smuggled in here.
  - Remaining S2 work, updated: (1) the self-host closure's 7 SOLVER ONLY rows were the same rename class
    (`close`/`write`/`free`/`read` are all reserved names) — the matcher fix covers them, but confirming needs
    `stage1/fire.ci`, a bootstrap artifact this lane may not build; the `tsolve-report` check job prints the
    report whenever the artifact exists. (2) done — this entry. (3) the 925 `NOT EMITTED` rows still need a dump
    that compiles those modules. S3 can still start on the self-host closure's 141 `refined` rows.
- 2026-12-09: the S2→S3 lattice decision reserved above is taken: `join(int, float)` is now
  `float` (§2.1 rule 4, `mojo/tsolve/sty.py::join`, the one place the rule lives). The measurement
  §2.1 asked for is in: on the pydiff corpus the backend emits `double` for both rows that reach
  this join — `flow/35`'s `scaled` (`n * SCALE`, `SCALE = 2.5`) and `min/true_division_truncates`'s
  `g` (`x = 9; x /= 2`) — where the lattice answered `dyn`/boxed. Both are the Python meaning of
  the programs, so this is the lattice correcting itself, not chasing the backend. Corpus report
  after: **MATCH 286, CONFLICT 0** (the gate), ERASED 14 → 12, REFINED 8 — exactly those two rows
  flip, `--explain` on each corpus file now prints `ret=float`. Unit rows in `test_tsolve.py`
  (`JoinTable.test_int_joined_with_float_is_float`, `IntFloatPromotion` with both corpus shapes,
  a mixed ternary and an `int | float` annotation; three pre-existing expectations that pinned
  the old `dyn` — the isinstance-tuple narrowing, `int + float`, and a nested-unpack slot whose
  `int` fall-through now joins to `float` — updated to the promoted answer). `bool` joins are
  unchanged: `bool` with `int` or `float` is still `dyn`.
  - S3 next step, unchanged: the first `refined` row's return taken from the solver under
    `tools/c_oracle.py check`, then the four `_gmp_infer_return_types*` passes deleted in favour
    of seeding `_home_def_return_types` from the solution. The self-host half of the S2 gate
    (the 7 renamed SOLVER ONLY rows, the 925 NOT EMITTED) still waits on a bootstrap dump.
- 2026-12-09 (S2): a spread argument is not an argument — the summarizer bug behind a wrong
  FROZEN return type. §2.3's rule is "`*args`/`**kw` ignored", but the parser puts a spread in
  the same `e.args` list as the positional expressions (`UnaryOp` with op `*`/`**`), and the
  summarizer flowed every entry as one positional argument. So the spread got a parameter of its
  own, every later positional moved up by one, and the type that flowed was the CONTAINER's.
  `def pick(first, second): return first` called `pick(*xs)` with `xs = [1, 2]` was explained as
  `list[int]` where it returns `int`: a wrong concrete answer, not an imprecise one. S1 makes
  that answer the definition's return ctype (`emit_funcs._early_return_decision` freezes it), so
  a three-module cycle with `call_it` returning `pick(*xs)` emitted `MojoList *` for an
  `int64_t` word and SIGSEGV'd inside `_mojo_repr_list` (python prints `1`).
  - Fix: one `_Summarizer._call_arguments` builds every call shape's arguments (`_call` used to
    build the list three times and pass raw `e.args` to builtins). A spread's operand is still
    evaluated (a call inside it keeps its flows); the spread itself flows nowhere, a `*` ends
    positional assignment, and keyword arguments stay by name. The helper returns a `_CallArgs`
    (plain class; no tuple unpacking, per the self-hostable-code rule).
  - Tests: `test_tsolve.py::SpreadArguments` (six rows; three fail before the fix — the star, the
    double-star, and a positional after the star), and `test_import_cycle_sigs.py` grew a second
    case, the cycle above: it fails before the fix with exit 139 and `early a.call_it MojoList *`,
    and passes after (output matches python, no container frozen, no conflict/weak).
  - Measurement: `python3 tools/tsolve_report.py --corpus tools/pydiff_corpus` — **MATCH 287
    (was 286), CONFLICT 0** (the gate), ERASED 12 → 11. The row is
    `funcs/28_star_double_star_unpack.py:label`, whose `label("n", **{"tail": "t"})` call put the
    dict's type into `sep`; it now answers `str` (all three parameters get it by position or
    default). The other spread-shaped corpus rows (`wrap`/`describe` in `params/20`,
    `repeat_text` in `params/04`) stay ERASED because their remaining `dyn` is the arithmetic
    join (`(text + sep) * count`, `text * times`: `str * int` is still `join`), not the spread.
  - Deliberately not done: flowing `elem(xs)` to the parameters a known-length spread could fill
    would be a sound over-approximation and would decide `pick(*xs)` again, but it is a change to
    the §2.3 rule (its own test), not part of making the implementation match it.
- 2026-12-09: **an absorbed unknown froze `void` at a back-edge — a miscompile, fixed.** An
  import-cycle probe (`op_div(x, y): return x // y if y else None`, called from the cycled
  module through `a.op_div(*xs)`, so no call-site evidence reaches `x`/`y`): the `join` term
  evaluated `join(bot, NONE)` to `none` — the lattice's bot identity absorbed the unknown
  operand — the answer lowered to `void`, and `_early_return_decision` (which has no
  disagreement check) froze it: the ledger recorded `early a.op_div void` and
  `conflict a.op_div early=void measured=int64_t`, the definition was emitted returning
  nothing, and the caller read a zero word: **the compiled program printed `0` where python
  prints `3`** (the same program without the cycle prints `3`: the measured `int64_t` stands
  whenever the solver does not answer). The `has_bot_return` guard (4.3) exists to refuse
  such an answer; the absorption hid it from the guard.
  - Fix (§2.3 "unknown joins wait"): wherever an EVALUATED `bot` meets a join the answer
    WAITS — the `join` term (`solve.py::ev`), `join_all` (list/set literal contents,
    `elem_of` of a tuple), a dict literal's key/value contents, the field-name unanimity
    join over a `dyn` receiver, and `dict.get`'s value-or-default. Growing a RESOLVED
    container with an unknown element widens the element to `dyn` instead — the `append`
    rule of f783d429a, now shared by `add`/`extend`/`setitem` through `_grown`. A wait is
    resolved by evidence (a variable only grows; the re-queued flow answers it), and a
    declined answer is exactly what `ret_sty`/`why_none` already handle (`bot`/`bot-return`
    → no answer → the backend's measured type stands).
  - Tests: `test_tsolve.py::UnknownJoinsWait` (11 rows; 7 fail before the fix — the op_div
    ternary answered `none`, an unknown-and-str ternary answered `str`, `[v, None]` answered
    `list[none]`, `xs[0] = v` answered `list[int]`, `d.get("a")` over unknown contents
    answered `none`, `getattr(o, "m", 5)` answered `int`, field unanimity answered `int`
    across a class whose field is unknown; the other 4 rows pin that evidence resolves a
    wait to the answer the absorption used to guess). `test_import_cycle_sigs.py` grew its
    third case (`voidfreeze`): before the fix it fails (output `0` vs `3`, the `conflict`
    line, the frozen `early a.op_div void`), after it passes with the ledger reading
    `undecided a.op_div reason=bot`. Both files green after: 138/138 unit, cycle PASS.
  - Measurement: `python3 tools/tsolve_report.py --corpus tools/pydiff_corpus` —
    **CONFLICT 0** (the gate) holds; MATCH 292 → 285, REFINED 3 → 2, TOTAL SOLVER
    582 → 574. The 8 declined rows are functions whose old answers were guesses over an
    unknown operand (`int` where it may be a float, `str`/`none` where the unknown
    dominates); their backend symbols are now counted BACKEND ONLY / GENERATED (+8), which
    is the honest "the solver has no answer" accounting. The `op_div` REFINED-`void` row is
    gone; the remaining REFINED-`void` row (`params/39:sort_and_return`,
    `return items.sort()`) is the next bug, filed below.
  - Fixed: the backend lowering a None literal in a direct `return` / tuple-literal
    slot / list-literal element to `0LL` / a raw address instead of `mojo_box_none()`,
    printing `0` / an address where python prints `None` (no cycle involved, the
    reference path, so it dominated that probe's output) — fixed by
    `_lower_NoneLiteral` (`mojo/backend_gimple/emit_exprs.py`) for the literal
    itself, and by seeding box-holding globals in the Phase 1.7 pre-pass
    (`_gmp_seed_box_global_names`, `mojo/backend_gimple/module_gen.py`) so a
    toplevel box global reads as a box from function bodies lowered before it;
    pinned by `test_gimple_none_literal_unboxed_positions.py`. The other half of the
    `void` problem — a RESOLVED `none` answer (a function with an explicit `return`
    whose value is None) still lowering to `void` and
    freezing at a back-edge, a `conflict` ledger row against the measured `int64_t` (the S1
    acceptance "no conflicts" is violable), with the report mislabelling the row REFINED
    ("S3 adopts the solver's") although the backend never adopts `void`
    (`_return_disagreement(void, int64_t)` = conflict) — was fixed on 2026-12-09: a solved
    `none` is lowered by the SHAPE its return sites allow (`void` for a fall-off or bare
    `return`, the boxed word for `return None`), and is not claimed at all when the sites
    do not decide it (`FnSummary.none_shape`, `Solution.ret_ctype`,
    `lower.none_ret_ctype`; pinned by `test_tsolve.py::NoneReturnShapes` and
    `test_import_cycle_sigs.py`'s fourth case).

### 2026-12-10
`mojo/tsolve/*` now compiles module by module like the rest of the closure (see
the fresh-operand free census (commit history, 2026-12-08) Status 2026-12-10). The `AttributeError: key`
crash in the self-hosted binary is believed to come from importers not knowing `STy`'s fields;
`py_class_init_fields` now gives them the layout. Not re-run in a built binary yet. S3 erased rows and
S4-S6 unchanged.

### Branch S3 record (2026-12-09 to 2026-12-10, carried from `work/bug-mid-gir-type-solver-2`)
- 2026-12-09 (S3 erased: planning round, no code landed). The next S3 step is the `erased` class: the solver
  says `dyn` (boxed word) and the backend emits a pointer, so the definition must return the word. Measured on
  this branch: `python3 tools/tsolve_report.py -v --corpus tools/pydiff_corpus` exit 0, MATCH 289, CONFLICT 0,
  REFINED 0, ERASED 8, ENTRY 276, SOLVER ONLY 0, NOT EMITTED 0, TOTAL SOLVER 573. The 8 ERASED rows:
  `classes/11_queue_class.py:Queue.dequeue` (`char *`), `classes/25_getitem_method.py:Pair.__getitem__`
  (`char *`), `params/29_return_type_by_path.py:type_name` (`char *`), and five closure factories returning
  `MojoBoundMethod *`: `funcs/01 make_greeter`, `funcs/02 make_counter`, `funcs/03 make_adder`,
  `funcs/04 make_accumulator`, `params/28 compose`. The closure-wide count (76 at the 2026-12-09 entry above)
  is not re-measured: `stage1/fire.ci` is absent in this worktree, so it needs the owner's bootstrap artifact.
- 2026-12-09 (S3 erased: implementation guide, no code landed). Erased adoption cannot be a one-line ctype change
  like `refined` (`emit_funcs._adopt_solver_refinement`). The ctype is only half of it: a function whose return is
  the boxed word must box each arm by kind, and that machinery already exists for a DIFFERENT trigger, the
  "mixed return" widening inference records per body. The pieces, all read on this branch:
  - `mojo/middle/infra_infer.py:3655` `_infer_return_type_core` widens a body to `int64_t` and records it in
    `gen._mixed_return_bodies` (keyed by `gimple_exprtypes._nid(body)`, the bare list address).
  - `mojo/middle/funcs_shared.py:1719` `body_returns_mixed_word(gen, body)` is the shared entry point that records it.
  - `mojo/backend_gimple/emit_stmts.py:4311` `_is_mixed_return` (reads the body set) and `:4330`
    `_box_mixed_return_arm` (boxes each arm: `_Bool` `b`, `double` `d`, `char *` `p`, `MojoList *` `l`, ...);
    `_gen_stmt_ReturnStmt` (`:4527`) applies it at `:4861`.
  - `mojo/backend_gimple/module_gen.py:~22760` builds `self._ret_may_hold_mixed` (the NAME set call sites read),
    from `_note_mixed_return` over `_fn_by_name` and the `_gmi_*` lifted tables, so a call emitted before its
    definition still sees the widening.
  - Readers of the body set: `emit_funcs.py:5265` and `:7008`, `emit_exprs.py:7841`, `module_gen.py:20436`.
  So erased adoption is: for an unannotated function where the solver says the boxed word and the measured
  type is a pointer or `_Bool` (`_return_disagreement == 'erased'`, to be given its own kind), (1) add the body
  to `_mixed_return_bodies` BEFORE any return site is emitted, (2) add the name to `_ret_may_hold_mixed`, and
  (3) let `_record_home_def_return_type` store `int64_t`. Step (1) is the ordering risk: the decision has to be
  taken where the body is first seen by the inference passes, not in `_record_home_def_return_type`, which runs
  after some call sites are already emitted. The decision belongs in `_infer_return_type_core` (it already widens
  for mixed arms) and needs the solver answer there, which the solver can give by function key, not by body.
  Tests that prove it: `test_tsolve.py` (a `MixedErased` case: the corpus `Queue.dequeue` shape compiles and its
  caller prints what python prints), and the pydiff corpus `tools/tsolve_report.py --corpus` ERASED count falling
  8 -> 0 with CONFLICT 0. The change alters the C signature of every erased function and so every caller: its
  acceptance is `tools/c_oracle.py check` and the closure `bootstrap-verify` byte-identity run, neither of which a
  light worker runs. So this lands as the owner's/integrator's gate, not as a quick-test commit.
  - Decision needed (the one the report already names): is the erased return the boxed word for every
    pointer-measured definition whose solver row is `dyn`, or only when every return site is a boxable value?
    Reading (a) matches the report's classifier text ("S3 returns the boxed word"); reading (b) keeps the
    closure factories on their pointer and erases only the `char *` pair. Recommendation: (a), because the
    solver's `dyn` is the honest answer and a pointer ctype over it is the disagreement S3 exists to remove.
  - Implementation plan (for the next round):
    1. `emit_funcs._adopt_solver_refinement`: add an `erased` arm. When the solver row is `dyn` (its ctype
       `int64_t`) and `measured` is `_is_boxable_ctype`, return `int64_t` and log `adopted ... solver=dyn`.
       Keep the `refined` arm and the `weak`/`conflict`/annotated/unsolved returns unchanged. The gating
       call is `_return_disagreement(solver, measured)`, so `erased` needs its own predicate, not a new value
       in `_return_disagreement` (that function is the shared lattice the ledger reads).
    2. Body emission: `gen_func` sets `gen.func_ret_type` from the adopted type (emit_funcs.py:5050,
       `_gen_struct_method` at 6789). With a word return, `emit_stmts.py` must box a pointer `return x` to the
       word. Check the boxing arm near emit_stmts.py:4715-4730 and the bare-return path at 4564; the
       multi-kind (`_multi_kind_return_funcs`) and boxed-container (`_word_is_boxed_container`) branches
       already handle a word return, so the erased pointer should take the plain `mojo_box_word` route.
    3. Callers: a call site reads the callee's recorded return ctype (`_home_def_return_types`). Those callers
       must unbox the word where they used the pointer (the `MojoBoundMethod *` call `make_adder(2)(3)` and
       `Queue.dequeue`'s uses in the corpus). This is the part a quick test cannot clear on its own.
  - Tests that prove it (none exist yet):
    - `test_tsolve.py::ErasedAdoption`: a two-module import-cycle program whose back-edge calls
      `make_adder`/`compose` and uses the result; the ledger reads `adopted ... solver=... measured=MojoBoundMethod *`
      (or the dyn spelling), and the program's stdout equals CPython's. Before the change this test must
      fail (the ledger line is absent) and after it pass.
    - `python3 tools/tsolve_report.py --corpus tools/pydiff_corpus`: CONFLICT 0 must hold, ERASED must fall
      from 8 to 0, and MATCH must rise by the same count. Any drop in MATCH is a regression to explain.
    - Named heavy checks for the owner or integrator, NOT run here: `compile_stdlib.py` (FAILED `U` must not
      rise), `build_stdlib_dylib.py` (`skip` count must not rise), and `bootstrap-verify` (the stage trees stay
      byte-identical). The closure's erased rows (76) move with it and need `stage1/fire.ci` to measure.
  - Not done in this round: no code change. The branch is 165 commits behind master (master already has
    `01179824f`, `79f190599`, `ad0348049`, `6daccaed9`, `17a1de787`); the integrator will reconcile that.
- 2026-12-10: **S3 erased landed for FREE functions (partial; methods remain).** The planning entry above is
  carried out for a free function the solver answers `dyn` whose backend measure is a pointer or `_Bool`:
  - `emit_funcs._solver_erased_word` is the one decision (solver row `dyn`, measured boxable). It is read in three
    places that must agree: `_adopt_solver_refinement` (new `body=` argument, the `erased` arm: returns `int64_t`
    and marks the body in `_mixed_return_bodies`), `_record_home_def_return_type`'s FROZEN branch (an early
    back-edge freeze of the word is no longer a `weak` row: the definer returns the word too), and
    `module_gen`'s `_note_mixed_return` (adds the body and the bare name to `_ret_may_hold_mixed`, so call sites
    unbox). The return emitter boxes each arm through the existing mixed-return path (a closure arm travels as its
    raw word, which `mojo_box_word` passes through).
  - Why it mattered: before this change an import-cycle closure factory froze `int64_t` at the back-edge
    and the definer measured `MojoBoundMethod *`: the ledger read `weak a.make_adder early=int64_t measured=...`
    (a solver-lost-a-type row, which must be 0) while the program happened to print the right answer.
  - Tests: `test_tsolve.py::ErasedAdoption` (the import-cycle closure factory: output matches python, the ledger
    reads `adopted a.make_adder solver=dyn measured=MojoBoundMethod *`, no `weak`/`conflict` line; and a method keeps
    its pointer). Run: `ErasedAdoption` + `AdoptRefinement` + `MethodAdoption` 7/7 OK; full `test_tsolve.py` 160/160 OK;
    `test_import_cycle_sigs.py` PASS. Corpus: `python3 tools/tsolve_report.py --corpus tools/pydiff_corpus`:
    **CONFLICT 0** (the gate), MATCH 289 → 295, ERASED 8 → 2 (`classes/11 Queue.dequeue`, `classes/25
    Pair.__getitem__`, both methods), TOTAL SOLVER 573 (unchanged).
  - NOT done, and the next step: (1) METHODS. A method's call sites are keyed by `Cls.m`, not by the bare name
    `_ret_may_hold_mixed` holds, so the method site (`_gen_struct_method`, which calls `_adopt_solver_refinement`
    without a `body`) still keeps the pointer. The next round needs the method call sites that read a method's
    return ctype to unbox a word where they read the pointer (`emit_calls`' method path), keyed by `Cls.m`, then pass
    `body=` at the method site and add its key to the same set. This is the `Queue.dequeue` / `Pair.__getitem__` pair.
    (2) The ACCEPTANCE the doc names for the whole-closure erased count (the 76 `erased` rows measured on
    `stage1/fire.ci`) and `bootstrap-verify`'s byte identity were not run here (heavy; integrator's). The
    `c_oracle check` is expected to differ for every erased function (the C signature changed) and must be
    re-baselined by the owner, not compared as identical. (3) Deleting the four `_gmp_infer_return_types*` passes in S3
    still waits on (1) and (2).
- 2026-12-10 (S3 erased for METHODS: planning round, no code landed). Measured: a one-class probe
  (`Queue.dequeue`: `if not items: return "<empty>"` / `return self.items.pop(0)`, the corpus `classes/11` shape)
  run through `python3 tools/tsolve_report.py -v --corpus <dir>` gives
  `ERASED: main.py:Queue.dequeue solver=int64_t backend(Queue_dequeue)=char *` (solver `dyn`, backend pointer), and
  `python3 fire.py build` of the same program prints exactly what `python3 main.py` prints (`<empty>`, `a`, `2`,
  `<empty>`), with no `adopted`/`weak`/`conflict` ledger line. So the same-module shape is correct today; the change
  is a signature change, not a fix of a visible output. (A `fire.py build` of a one-file probe took several minutes
  of wall time here; run it backgrounded.)
  The next step is the method twin of the free-function `erased` arm. Four pieces, in the order they must land:
  1. **Pre-pass (the ordering point).** `module_gen._gmp_collect_boxed_return_names` (module_gen.py:17730; called at
     :23987, before any body is emitted) already walks `all_structs_for_methods`. Add there, for each unannotated,
     non-overloaded method `Cls.m` whose solver row is `dyn`: the same `_solver_erased_word(self, 'Cls.m', measured)`
     decision, then `_mark_erased_body(self, body)` and add `Cls_m` to `_ret_may_hold_mixed`. The measured type must be
     the one the definer computes: `_gen_struct_method` (emit_funcs.py:6815-6834) calls
     `gen._infer_return_type(node.body, node)` after seeding `var_types` from `_infer_local_var_types`, and a bare
     `_infer_return_type(body)` (what the free-function branch uses) may not match it for a `self.field` return. Share
     one helper between the pre-pass and the definer rather than letting two inferences decide the same thing.
  2. **Definer.** `emit_funcs._gen_struct_method` (line 6832): pass `body=node.body` to `_adopt_solver_refinement`
     so the `erased` arm (emit_funcs.py:2740) applies; it already keys `Cls.m`, which is what the solver uses
     (`summary.func_key`). The forward declaration (Phase 2b) reads `func_return_types[bare_key]`, which this sets.
  3. **Call sites in this unit.** `emit_methods.py:11430` already marks a method result boxed and tagged when
     `Cls_m` is in `_ret_may_hold_mixed`; step 1 supplies the name. No change needed there beyond confirming it runs
     for the `Cls_m` key (the bare key, not the mangled one, is the one an in-file method has).
  4. **Cross-module callers: NOT YET VERIFIED, and the reason this is not landed.** An importer that calls an imported
     class's method reads the return from the definer's published/measured ctype (`_home_def_return_type_of`, and the
     declared-return path `emit_methods._imported_method_declared_ret` at emit_methods.py:10541). Its
     `_ret_may_hold_mixed` only holds names of its own unit, so unless it also marks the method it reads a definer's
     tagged word as a `char *` and prints an address. The free-function analogue is handled in
     `funcs_shared.register_module_member_value` (funcs_shared.py:1930: it re-derives the definer's body and adds the
     symbol). The method needs the same re-derivation, keyed by the definer's `Cls.m` body. First step of the next
     round: write the two-module probe (`a.py` defines the class, `b.py` calls `a.Queue().dequeue()` and prints the
     result) and read which path the importer's call takes before writing the fix.
  Tests that prove it (none exist yet; add to `test_tsolve.py` next to `ErasedAdoption`):
    - `ErasedMethod` (single module): the Queue probe above; the ledger reads
      `adopted Queue.dequeue solver=dyn measured=char *`, no `weak`/`conflict` line, stdout equals python's.
    - `ErasedMethodCrossModule` (two modules): the importer prints the same as python, with the importer's own
      call marked boxed (a probe of `obj.m()` where the method returns an int on one arm and a str on the other).
    - `python3 tools/tsolve_report.py --corpus tools/pydiff_corpus`: CONFLICT 0 (the gate), ERASED 2 -> 0
      (`classes/11 Queue.dequeue`, `classes/25 Pair.__getitem__`), MATCH rises by the same count. A MATCH drop is a
      regression to explain. The corpus run generates C in process: run it under `memslot --gb 8`, not bare.
  Named heavy checks for the integrator, NOT run here: `compile_stdlib.py` (FAILED `U` must not rise),
  `build_stdlib_dylib.py` (`skip` must not rise), `bootstrap-verify` (stage trees byte-identical).
  Recommendation: land steps 1-3 and the two-module test in ONE round, because step 1 without step 4 is a miscompile
  for any importer of an erased method. The `Pair.__getitem__` row is a dunder method reached from subscript syntax
  (`p[0]`); whether that lowering goes through `emit_methods`' named-method path is NOT yet read, so check it as a
  separate item in step 3.
- 2026-12-10 (S3 erased for METHODS, round 2: measurement, no adoption landed). The step-4 probe the
  2026-12-10 entry asked for was run, and it blocks step 4 on a separate bug. Both probes are `Queue.dequeue`
  (`if not self.items: return "<empty>"` / `return self.items.pop(0)`), built with `fire.py build` under
  `tools/memslot.py --gb 8` (peak 0.9 GB each, ~7 minutes wall):
  - Same module (`.tmp` probe `sm`: `Queue` defined in `main.py`): the binary prints `a`, `2`, `<empty>`,
    identical to `python3 main.py`. Ledger summary `adopted=0`: today the method keeps its pointer, as expected.
  - Cross module (`a.py` defines `Queue`, `main.py` does `import a; a.Queue()`): the BUILD succeeds, but the binary
    aborts with exit 134 before printing anything, `___BUG_IN_CLIENT_OF_LIBMALLOC_POINTER_BEING_FREED_WAS_NOT_ALLOCATED`
    in `mojo_set_add_str` called from `_toplevel`. It reproduces with a str-only list (no `add(2)`), so it is not the
    mixed-type return. Ledger `adopted=0`. Filed as a CODEGEN bug (fixed 2026-12-10;
    the abort and its root cause are in the round-4 entry below).
  Consequence for this doc: the method erasure (steps 1-3) cannot be landed safely on its own. Step 1 without
  step 4 changes the callee's C return to the word, and an importer reads `Queue_dequeue` back as an untagged
  `int64_t`, which prints the raw integer. The importer side (step 4) is therefore the first thing to build, and
  its end-to-end check is blocked by the bad free above until that bug is fixed (or the probe is written to avoid
  the imported class's module-level code). Recommended order for the next round: (a) fix the import abort in its own
  doc; (b) then build step 4 (importer marks an imported `Cls.m` whose definer body is in the definer's
  `_mixed_return_bodies` set, via the `register_module_member_value` pattern, keyed by the C symbol); (c) then steps
  1-3 in the same commit as the `ErasedMethodCrossModule` test. Quick test for (b) and (c) is the two-module probe above.
- 2026-12-10 (S3 methods, round 3: the blocker's root cause localized; no solver code landed). The recommended
  first item, "fix the import abort", was re-probed. The abort is NOT a set literal hoisted from `a.py`. It is
  triggered by the method NAME `add`: with `add` renamed to `push` the same two-module program builds and prints
  python's output (`.tmp/probe2`). The cause is that `q = a.Queue()` is typed as a scalar word (the module-marker
  `int64_t`), so `q.add(...)` takes the int-word receiver arm and coerces `q` to `MojoSet *`. The full write-up
  is the round-2 entry above; the root cause and its fix are in the round-4 entry below.
  Consequence for this doc, unchanged: steps 1-3 (erasure) still need step 4 (importer side) in the same round,
  and the cross-module test must not use a method named `add`/`get`/`pop`/`count`/`copy` (those reach the int-word
  dispatch list) until the constructor typing in the CODEGEN doc is fixed. The `ErasedMethodCrossModule` probe
  should use `push`/`take`. The rest of the step-4 plan stands.
- 2026-12-10 (S3 methods, round 4: **the import abort is fixed — the method-erasure blocker is gone**).
  Root cause: a module global bound to an imported class CONSTRUCTOR was declared `int64_t`.
  `mojo/middle/resolve_shared.py::_module_attr_call_return_type` is `_quick_type`'s answer for the
  callee shape `mod.member(...)`, and it resolved module FUNCTIONS only (`_home_def_return_type_of`).
  A class member fell through to `_quick_type`'s `int64_t` default, so `_gmh_phase17_value_type` (and
  every other estimator consumer — a function return, a list element, an inferred local) typed
  `q = a.Queue()` as the boxed word, and the `_root_toplev` field for `q` was emitted
  `int64_t q;` even though the constructor itself lowered correctly (`_alloc_Queue()` +
  `a_Queue___init__`). `q.add("a")` then read a WORD receiver; `emit_methods._lower_method_call`'s
  int-word container arm (`method in ('add', 'discard')`) coerced it to `MojoSet *` by the method
  NAME and emitted `mojo_set_add_str` on a `Queue *`, freeing a pointer that was never a set
  (exit 134, `___BUG_IN_CLIENT_OF_LIBMALLOC_POINTER_BEING_FREED_WAS_NOT_ALLOCATED`).
  - Fix: one arm in `_module_attr_call_return_type`. When the alias's member is a CLASS of the module
    it names — `funcs_shared.module_member_is_struct`, the same test `_lower_method_call`'s
    qualified-constructor arm uses — the answer is that class's registered C name with ` *`, spelled
    by the lowering's own `funcs_shared._ctor_cname_via_module` (so a class that collided with a
    same-named one in another module still matches what the constructor constructs). The global is
    now `Queue * q;`, the calls are `a_Queue_add(_t3, ...)`, and the program prints `a`, `b`,
    `<empty>` like CPython. The arm is deliberately in the shared estimator, not in the global scan:
    the same `mod.Class(...)` callee reached from a function return, a list literal or a local gets
    the same answer.
  - Tests: `test_import_class_name_collision.py` (the registered `import-class-name-collision` job)
    grew a second case, `module_attr_global`, which is exactly the `.tmp/xm` Queue program from round 2.
    Before the fix it FAILS (`output '' , python gives 'a\nb\n<empty>\n'`, exit 134); after it PASSES,
    and the pre-existing `collision` case still passes. `test_module_global_attr_read.py` also PASS
    (it exercises the module-global read path this estimator feeds). Both run under
    `tools/memslot.py --gb 8`.
  - Consequence for this doc: recommended order item (a) is DONE. Item (b), step 4 (the importer marks
    an imported `Cls.m` whose definer body is in `_mixed_return_bodies`, via the
    `register_module_member_value` pattern, keyed by the C symbol), and item (c), steps 1-3 plus the
    `ErasedMethodCrossModule` test, are now unblocked and are the next round's work.
  - The round-3 caveat NARROWS rather than disappears: a receiver whose type is GENUINELY dyn (a join
    of two different class pointers, so no constructor types it) still reaches the int-word container
    arm by method name and aborts (`x = pick(True)` over `Box`/`Bag`, then `x.add("z")` → exit 134
    where python prints `Box.add`). FIXED 2026-12-11: a container-named method on a dyn word local now
    splits on the run-time kind (`emit_methods._lmc_dyn_word_container_split`), pinned by
    `test_import_class_name_collision.py` cases `dyn_join_method` and `dyn_join_set`. The
    avoid-`add`/`get`/`pop` advice for dyn receivers no longer applies.
  - Corpus: `python3 tools/tsolve_report.py --corpus tools/pydiff_corpus` (under
    `memslot --gb 8`): **CONFLICT 0** (the gate), MATCH 295, ERASED 2, TOTAL SOLVER 573 —
    unchanged from the free-function entry above, so the constructor typing moved no corpus row.
  - Not run here (heavy; owner/integrator): the whole-closure erased count (76 on `stage1/fire.ci`),
    `bootstrap-verify`, `compile_stdlib.py`, `build_stdlib_dylib.py`.
- 2026-12-10 (S3 erased for METHODS: partial, landed. Dunders excluded.) Steps 1-4 of the round-4 plan, for
  NAMED methods (`obj.m()`), in one change:
  - Definer and pre-pass share one measurement and one predicate: `emit_funcs.method_measured_ret` (the
    seeded `_infer_return_type` `_gen_struct_method` always ran) and `emit_funcs.method_erased_word` (solver
    `dyn` + measured boxable, `_solver_erased_word`). `module_gen._gmp_collect_boxed_return_names` decides
    every unannotated, non-overloaded method BEFORE any body or call site is emitted: it marks the body
    (`_mark_erased_body`), adds the bare key and the qualified C symbol to `_ret_may_hold_mixed`, and publishes
    `int64_t` into `func_return_types` (`_publish_erased_method_return`).
  - Step 4, the importer side: the same pre-pass loops over `_imported_struct_home`. The definer's solver row
    is read by its FILE (`_parsed_import(home)[0]`, the `path=` argument of `_solver_erased_word`), its body is
    measured in the importer's instance, and the qualified symbol (`a_Queue_dequeue`, what `_lower_method_call`
    names the call by) is recorded. The importer's call site then tags its result (emit_methods' existing check)
    and `mojo_repr_boxed` prints it by its tag.
  - `_gen_struct_method` passes `body=` to `_adopt_solver_refinement` (the erased arm), so the definer returns
    the word and boxes each arm.
  - DUNDERS ARE NOT ERASED (`emit_funcs.method_erasable`). A protocol dunder is reached by its operator, and the
    operator lowering takes the callee's MEASURED type for the expression it produces:
    `emit_methods._lower_struct_subscript_dunder` returns `(int64_t, _tN)`, and the consumer casts it to the
    `char *` the inference gave `p[0]`, so `print(p[0])` prints an address (measured on `classes/25_getitem_method`
    when the erasure was applied to `Pair.__getitem__`; the tag is on `_tN` and is lost at the cast). So
    `Pair.__getitem__` keeps its pointer. Next step for it (NOT done): make the subscript expression's static type
    the word when the callee is tagged (`_infer_expr_type` for a SubscriptExpr on a struct with `__getitem__`
    must answer the erased word, not the measured pointer, and `emit_calls`' struct-subscript caller must keep the
    tag). Same consumer audit applies to every other protocol dunder (`__len__`, `__iter__`, `__str__`, operators).
  - Tests: `test_tsolve.py::MethodErasable` (named methods erasable, dunders not) and
    `test_tsolve.py::ErasedMethodAdoption` (two modules: `a.Queue` with `push`/`dequeue`, `main.py` prints three
    dequeues; the ledger reads `adopted Queue.dequeue solver=dyn measured=char *`, no `weak`/`conflict`, output
    equal to python's). Before the change no `adopted` line exists, so the test fails there; after it passes.
    Run under `memslot --gb 8`: `test_tsolve.py` 162/162 OK (about 3 minutes, the one build is the cost),
    `test_import_cycle_sigs.py` PASS, `test_import_class_name_collision.py` PASS, `test_module_global_attr_read.py`
    PASS.
  - Measured: `python3 tools/tsolve_report.py --corpus tools/pydiff_corpus`: **CONFLICT 0**, MATCH 295 -> 296,
    ERASED 2 -> 1 (the remaining row is `Pair.__getitem__`, the dunder above), TOTAL SOLVER 573. The corpus C
    (`compile_to_gimple`, do_imports=True) for all 294 programs, before and after on the HEAD tree: byte-identical
    for 292 programs; the 2 that change are `classes/11_queue_class.py` (`Queue.dequeue` now returns the word; its
    fire.py build prints exactly what python prints, 12 lines) and `classes/25_getitem_method.py` (the dunder
    signature change is reverted by the exclusion, so this file is now identical too).
  - NOT run here (heavy, integrator's): `compile_stdlib.py` (FAILED `U` must not rise), `build_stdlib_dylib.py`
    (`skip` must not rise), `bootstrap-verify` (stage trees byte-identical), and the whole-closure erased count
    (`stage1/fire.ci`). The separate-compile path (`do_imports=False`, e.g. `fire dylib`) does not resolve an
    imported class constructor at all (`a.Queue() -- raises: module not compiled`, dynamic dispatch), so the
    importer-side erasure does not reach it and nothing there changes; its definer compiles to `char *` with no
    solver, consistently. Not verified beyond that reading.
- 2026-12-10 (S3 erased for `__getitem__`: partial, landed. The corpus's last ERASED row is gone.) The
  2026-12-10 entry above excluded every protocol dunder because the operator lowering read the callee's measured
  pointer. `__getitem__` is the one dunder whose lowering is now audited, so it is erasable on its own:
  - `emit_funcs._ERASABLE_DUNDERS = {'__getitem__'}`; `method_erasable` is now "named method, or a dunder in that
    set". `__len__`, `__str__`, the operators keep their measured pointer (no corpus row needs them).
  - `emit_methods._lower_struct_subscript_dunder`: when the `__getitem__` key (bare `Cls_m` or qualified C symbol)
    is in `_ret_may_hold_mixed`, the read takes `int64_t` as its ctype (overriding the candidate's measured
    `ret_type`, which the signature pass records from the inference and would otherwise win) and tags its result
    boxed+tagged, as `emit_methods`' named-method path does. The consumer then renders it by kind:
    `mojo_print(mojo_repr_boxed(_tN))`; `p[0] == "left"` compares through `mojo_box_word` (which unwraps a str box
    to its pointer).
  - Tests: `test_tsolve.py::MethodErasable` (named methods and `__getitem__` erasable; `__len__`, `__str__` not);
    `test_tsolve.py::ErasedGetitemAdoption` (single module, the `Pair` probe: the ledger reads
    `adopted Pair.__getitem__ solver=dyn measured=char *`, no `weak`/`conflict`, and the binary's stdout equals
    python's). Before the change no `adopted` line is written for the dunder (`method_erasable` was False, so the
    body was not passed), so the ledger assertion fails; after it passes.
  - Run (under `tools/memslot.py --gb 8`): `test_tsolve.py` 163/163 OK; `ErasedGetitemAdoption` + `MethodErasable` OK.
    The probe `tools/pydiff_corpus/classes/25_getitem_method.py` built with `fire.py build` prints exactly what
    `python3 main.py` prints (the same 12 lines).
  - Measured: `python3 tools/tsolve_report.py --corpus tools/pydiff_corpus`: **CONFLICT 0** (the gate), MATCH
    296 -> 297, **ERASED 1 -> 0**, TOTAL SOLVER 573. Corpus C (`compile_to_gimple`, `do_imports=True`) changes only
    for the programs that define an erasable `__getitem__` with a `dyn` row (the `classes/25` file).
  - NOT done, and the next step: (1) the S3 Done-when is still open: delete the four `_gmp_infer_return_types*`
    passes (they must be unused once every erasure is solver-driven; this needs a survey of their remaining callers
    first). (2) The erased rows of the WHOLE closure (76 on `stage1/fire.ci`) and `bootstrap-verify`'s byte identity
    are heavy and the integrator's. (3) `compile_stdlib.py` (FAILED `U` must not rise) and `build_stdlib_dylib.py`
    (`skip` must not rise) are the integrator's: `__getitem__` is now erased in every stdlib class whose solver row is
    `dyn` (e.g. a container's `__getitem__` that returns a value on one arm and raises or returns another kind on
    the other), so a stdlib regression, if any, will be in exactly those classes. (4) The other protocol dunders
    (`__len__`, `__str__`, `__iter__`, `__next__`, the operators) keep the measured pointer; each needs its own
    consumer audit the same way before it is added to `_ERASABLE_DUNDERS`. Until a corpus row or a stdlib class
    shows one, that audit is not forced.
- 2026-12-10 (S3 return passes: one deleted, byte-identical; one measured to matter). Read and measured:
  - The four `_gmp_infer_return_types*` names are NOT four copies of one pass. `_gmp_infer_return_types_fixpoint`
    (module_gen.py, call in `gen_module_impl`) infers `_return_elem_types` and `_passthrough_param_idx` to a fixpoint;
    it is not a return-type measurement and stays (see the S3 bullet above, now corrected).
  - `_gmp_infer_unannotated_function_returns` and `_gmp_infer_return_types_late` were the same measurement with the
    same parameter binding (`_inferred_param_types`, scratch copy of `var_types`), and `late` is a strict superset
    (it also sets `current_func_name` and binds closure value locals). **Landed:** `_gmp_infer_unannotated_function_returns`
    is deleted with its call; `_gmp_infer_return_types_late` (later call site, which already re-records every unannotated
    function, so it overwrites the earlier entry) is the one measurement left. `tools/c_oracle.py check`: all 294 corpus
    programs and all 35 coroutine programs generate identical C and C++ companions to the pre-change base (`87fff2682`).
    `test_gimple_module_passes.py`'s pinned-pass table lost its row for the deleted function.
  - **Not landed: deleting `_gmp_infer_return_types` (the first call site).** Tried, measured, reverted: the oracle reports
    4 of 294 programs changed (`flow/36_bool_function_combine.py`, `funcs/30_dispatch_dict_by_string.py`,
    `min/bool_print.py`, `params/40_dispatch_table_of_defs.py`). The C diff (dumped in process, base vs without the pass):
    top-level locals bound to a call of a function returning `bool` are typed `int64_t` instead of `_Bool`
    (`positive` in `check_all_*`, `r` in `_gimple_main` of `min/bool_print.py`), and a call to a `char *`-or-int dispatch
    function is printed through `mojo_repr_boxed`/`free` instead of `mojo_cstr_or_int_str`/`mojo_cstr_or_int_release`. So the
    first pass is what publishes the return ctype that top-level code (lowered before the late pass runs) reads. It is the
    load-bearing one.
  - **Next step (the S3 deletion's real precondition):** seed `self.func_return_types` for every unannotated free function and
    method from the solver answer BEFORE the top-level typing that reads it, instead of from the first measurement. Concretely:
    1. Find the top-level reader that needs the early answer (the `_gimple_main` local typing reached from the statement loop
       after `gen_module_impl`'s first pass). Probe: with the first pass removed, print `self.func_return_types` for
       `check_all_*`/`run_*` at that reader; the expected value is the solver's (`bool` → `_Bool`, `char * | int` → boxed word).
    2. Publish the solver's answer at the first pass's position (a new `_gmp_seed_solver_return_types(self, all_functions)` that
       uses `_solver_erased_word`/`_adopt_solver_refinement`'s rows, or the `Solution.ret_ctype` the report already reads), for
       the functions where the solver is not `dyn`/`weak`. Keep the measured type for the rest. This is the S3 "seeded from the
       solution at module start" step; it is not a re-measure.
    3. Oracle: `python3 tools/c_oracle.py check -j 4` under `tools/memslot.py --gb 8` (about 1 minute; base cached). The four
       programs above are the acceptance rows; any other changed program is a regression to explain.
    4. Only then delete `_gmp_infer_return_types`'s call and body. Its `_gmh_is_foreign_main` skip and
       `_gmi_scan_imported_global_homes` side effect must be kept (the scan moves to the seeding pass).
  - Quick tests run for the landed deletion: `test_gimple_module_passes.py` is RED on HEAD and after, for reasons not in this
    change: `gen_module_impl` is 9465 lines at HEAD against its 8679 ratchet, `_gmp_class_attr_reader_arms` is called from two
    sites, and 193 lines are movable (the pass-ratchet red that was fixed 2026-12-11; see `git log -- test_gimple_module_passes.py`). Its failure count is unchanged
    by this edit. `test_tsolve.py` is not touched by the change.
- 2026-12-10 (S3 `_gmp_infer_return_types` deletion: planning round. Measured. The planned seeding step cannot
  supply the four acceptance rows as written, the straight move of the late pass is not byte-identical, and the
  remaining choice is a decision. Nothing deleted; no code change lands.)
  - Baseline: `python3 tools/c_oracle.py base` at `c95d13186`, cached (294 programs + 35 coroutine).
  - **Measurement A (the deletion alone).** Removing only the call `gen_module_impl` makes to
    `_gmp_infer_return_types` changes exactly 4 of 294 corpus programs and 0 of 35 coroutine programs:
    `flow/36_bool_function_combine.py`, `funcs/30_dispatch_dict_by_string.py`, `min/bool_print.py`,
    `params/40_dispatch_table_of_defs.py`. These are the four acceptance rows the previous entry names. Top-level
    code (`_gimple_main`'s `r = is_pos(3)` and the like) reads `func_return_types` before the late pass runs.
  - **Measurement B (the planned seed does nothing on this path).** A seed pass placed where the call was (it calls
    `_gmi_scan_imported_global_homes`, skips `_gmh_is_foreign_main`, and sets `func_return_types[name]` to
    `sol.ret_ctype(...)` for each unannotated non-generator free function the solver answers) gives the SAME four
    rows as A. Reason: `gimple_codegen._run_pipeline` builds `gen._tsolve` only under `if do_imports or link_mode:`,
    and `tools/c_oracle.py` compiles every corpus program with `do_imports=False`, so `gen._tsolve` is None and the
    seed returns at its first guard. The S2 `CONFLICT 0` report is `do_imports=True`; it says nothing about this path.
  - **Measurement C (forcing the solver into the no-import path, reverted).** Making `_run_pipeline` always build
    `gen._tsolve` changes **16 of 294** corpus programs and **1 of 35** coroutine programs: `classes/11`, `classes/13`,
    `classes/25`, `classes/28`, `flow/12`, `funcs/01`-`04`, `funcs/30`, `params/05`, `params/12`, `params/28`,
    `params/29`, `params/37`, `params/40`; cpp `generators/10_captured_closure.py`. Ledger lines for three of them
    (`FIRE_TSOLVE_LEDGER`): `funcs/03` `adopted .make_adder solver=dyn measured=MojoBoundMethod *` (a
    closure-returning function erased to the boxed word); `params/12` `adopted .first_word solver=char * measured=int64_t`;
    `classes/11` `adopted Queue.dequeue solver=dyn measured=char *`. So adoption on the no-import path is a behaviour
    change in both directions, not a refactor, and has never been checked against python output there. The
    `make_adder` erasure is the first reading to check: `lower.ret_ctype` maps `func` to the boxed word, so a closure
    that was a `MojoBoundMethod *` is now boxed.
  - **Measurement D (probe C: the late pass moved to the first pass's position, the first pass deleted, nothing else
    changed).** `c_oracle.py check`: **1 of 294** differs (`params/20_passthrough_helper.py`), 0 of 35 coroutine.
    The diff: `wrap(text, *args, **kwargs)`, which returns `describe(...)` (defined AFTER it), is `char *` in the base
    and `int64_t` in the probe (its prototype, its definition, and a `_t20` local). The late pass is therefore not
    order-free: in the base, the first sweep has set `describe`'s return type by the time the late sweep reads
    `wrap`'s callee; the probe runs the late sweep alone, so `wrap` sees an unset callee. Reverted.
  - **Decision needed.** Each option is a complete plan:
    - **(A) Keep the measurement on the no-import path; the solver answers wherever it runs.** The S3 Done-when
      ("the four passes are deleted, returns come from the solution") is then reworded to match: the solver is the answer
      on the solver path, and the measurement stays where no solver runs. No output change. Recommended unless the owner
      wants the solver on every path.
    - **(B) The solver on every path (Measurement C).** This is a 17-program review plus a re-baseline of the oracle.
      Each changed program's binary must print what python prints (`python3 main.py` against `fire.py build`, as the
      `classes/11` and `classes/25` entries did). `funcs/03` first, because a closure erased to the boxed word is the
      reading most likely to be wrong. Also check that `_tsolve` is sound when the compile passes no filename.
  - **Next step (for whichever option is chosen):** under (B) the first measurement can only be deleted after its
    order-dependence is removed (Measurement D). The variant to test is running the late sweep TWICE at the first
    position, since the sweep is a fixpoint over the function list; accept it only if `c_oracle.py check` is identical
    on 294 + 35 (`tools/memslot.py --gb 8`, about 10 s). Keep `_gmi_scan_imported_global_homes` (idempotent; the late
    call's own comment says so) and `_gmh_is_foreign_main` wherever the pass moves to. Under (A), record the rows above
    in the Done-when and close S3 on the solver path.
- 2026-12-10 (LAND of `work/bug-mid-gir-type-solver-2`, the 16 branch commits, onto master.) Assessed first:
  - **Its own tests fail on master and pass on the branch.** `test_tsolve.py` on master: 148 tests OK. The branch's
    file (163 tests) on master: 11 failures and 2 errors, all in the new `Repetition`, `MethodAdoption`,
    `ErasedAdoption`, `ErasedMethodAdoption`, `ErasedGetitemAdoption`, `MethodErasable` cases. On the merged tree: 163/163 OK
    (343 s, `memslot --gb 8`). `test_import_cycle_sigs.py` and `test_import_class_name_collision.py`: PASS on the merged tree.
  - **Master already had the solved-`none` shape fix** (`01179824f`, reworked for self-host typing as `_ret_kind_or_empty`
    and typed `.kind` reads). Kept master's text in every overlapping hunk of `mojo/tsolve/__init__.py`,
    `mojo/tsolve/summarize.py`, `test_import_cycle_sigs.py`, and this doc. The branch's `ret_sty`/`t.kind` form was dropped
    because master deliberately replaced it.
  - **Taken from the branch:** `mul_of`/`_repeated` (repetition keeps the repeated operand's type; typed to match master's
    `join_all`), the S3 erased-row adoption (`_solver_erased_word`, `_adopt_solver_refinement`, methods, `__getitem__`,
    `mod.Class(...)` typing), the deletion of `_gmp_infer_unannotated_function_returns` (byte-identical on the branch's
    corpus measurement), the `tools/suite.py` `import-class-name-collision` dependency list.
  - **Not changed by the merge:** `test_gimple_module_passes.py` is RED on master with the same 3 failures (`gen_module_impl`
    9554/8679 lines), and RED on the merged tree with 9565/8679 and the same 3 failures. The branch removed one pinned row
    (28 pinned against master's 29). The pass-ratchet red it references was fixed 2026-12-11 (`git log -- test_gimple_module_passes.py`).
  - **Still open, unchanged by this landing:** the S3 `_gmp_infer_return_types` deletion decision (A vs B, the
    "Decision needed" entry above). The merge does not take either option; it lands the branch's state as it stood.
  - **Not verified here:** the stdlib compile (`compile_stdlib.py`, `build_stdlib_dylib.py`) and `make check` on the merged
    tree. The integrator gates it.
- 2026-12-10 (S3 `_gmp_infer_return_types` deletion, round 2: the fixpoint is NOT the fix; measured and reverted.
  No code lands.) Tried the order-independence step the previous entry proposed as "run the late sweep TWICE at the
  first position": first pass deleted, `_gmi_scan_imported_global_homes` kept, `_gmp_infer_return_types_late` run to a
  fixpoint (until `func_return_types` stops changing, capped at 4) at the first pass's position, late call removed from
  its old site. `c_oracle.py check` (base 65dc90ee46ba, cached): **1 of 294** differs, `params/20_passthrough_helper.py`
  (the Measurement D row), 0 of 35 coroutine. The fixpoint did not change it. Trace of that program (per sweep, and in the
  base's own two passes):
  - Base: after the first pass `describe='char *'`, `wrap='int64_t'`; after the late pass `wrap='char *'`.
  - Probe: sweep 0 and sweep 1 both give `describe='int64_t'`, `wrap='int64_t'`. The fixpoint terminates at once because
    sweep 1 publishes nothing new, so the `char *` in the emitted C comes from a LATER pass, not from the sweep.
  - Cause (measured by the difference, not by reading a probe of `_inferred_param_types`): `describe(text, sep=":", count=1)`
    returns `(text + sep) * count`, which is `char *` only when `text` and `sep` are typed. In the base, the late sweep runs
    AFTER pass 2b and the multi-kind rounds, which type the parameters; moved to the first pass's position it runs before
    them, so `text`/`sep` are untyped and `describe` comes out `int64_t`. Repeating the sweep cannot supply types that a
    later pass has not computed yet. So the order-dependence is not "one sweep is too few"; it is that the return sweep is
    not a prefix of the pipeline it needs.
  - Consequence for the deletion decision: the first pass cannot be removed by moving the late sweep forward (the probe above),
    and cannot be removed by keeping the late sweep where it is (Measurement A: the four top-level rows read
    `func_return_types` before it runs). Both options in "Decision needed" remain the only two. The fixpoint helper is reverted
    (saved as `.tmp/experiment_fixpoint.patch`, not committed).
  - Next step, unchanged in substance: decide (A) keep the measurement on the no-import path or (B) make the solver answer every
    path (Measurement C), then for (B) the first pass's answer must be the solver's at the seed point, not a moved measurement.
    A worker that picks (B) should start by reading which pass 2b/multi-kind output `describe`'s param types depend on, because
    that is what a seed would have to reproduce.
- 2026-12-17 (S3 decision recorded): **Option A chosen** — keep the measurement pass
  `_gmp_infer_return_types` on the no-import path; the solver answers on the solver path
  (`do_imports=True`). This matches the current code behavior (the pass is still called at
  `module_gen.py:25158` when `not (do_imports or link_mode)`). The S3 acceptance criteria
  above has been updated accordingly. No code change required; this formally resolves the
  "Decision needed" entry from 2026-12-10. Verification: `compile_stdlib.py` PASS (610/0),
  `test_tsolve.py` PASS (220/0), `c_oracle check` identical on solver path.
- 2026-12-11 (S4-S6 foundations: solver queries, shadow reports, measurements. The backend adoptions are NOT done.)
  The S3 pattern is applied to the other three tables, in the same order (query, then shadow, then adopt), and
  the first two are landed for all three:
  - **Queries (`mojo/tsolve/__init__.py`, `lower.value_ctype`).** `Solution.param_count/param_names/param_claimable/
    param_sty/param_ctype(gen, path, name, i)` (S4; `self` of a method is parameter 0), `field_names/field_sty/
    field_ctype(gen, cls, field)` (S5), `local_names/local_sty/local_ctype(gen, path, name, local)` (S6; a method is
    `Cls.m`). Every ctype goes through `lower.value_ctype`, which is `ret_ctype` except that `bot` and `none` are NOT
    claimed (`''`: a stored value is never `void`, and a `none`-only value is a pointer or the word by the backend's
    own rule). A parameter is claimable only when the function is decidable and the source does not state its type:
    an annotation, `*args`/`**kw` and a classmethod's `cls` are `FnSummary.param_declared`; an annotated field is
    pinned and `field_sty` answers None for it, and a field of an AMBIGUOUS class (two closure classes of one name)
    answers None. `FnSummary.local_vars` (name -> TVar, filled by `_predeclare`) is the one new summarizer record.
    Self-hosting style kept (typed reads, `in` before index, no tuple unpack, no `getattr`; `SelfHostable` passes).
  - **Shadow reports (`tools/tsolve_report.py`).** `--params`, `--fields`, `--locals`, each as `<root.py> <dump.ci>` or
    `--corpus <dir>` (C generated in process, no gcc, no artifact). They reuse the S2 matcher
    (`match_solver_to_backend` gained an `agree=` argument; `signature_agrees`, `locals_agree`) and one per-value
    classifier, `classify_param`: `match`, `refined` (backend boxed it to `int64_t` or erased a class to `char *`),
    `erased` (solver `dyn`/`func`), `captured` (a closure-captured scalar the backend keeps as `T *`), `conflict`.
    Unit rows: `test_tsolve.py::SolvedParameters`, `SolvedFields`, `SolvedLocals`, `ParameterAndLayoutReports`
    (the parsers, the matcher agreement rules, the classifier, and a real file solved into signatures, layouts and
    locals). `python3 test_tsolve.py` is the gate for them.
  - **Measured on `tools/pydiff_corpus` (295 programs, 0 compile/solve errors, under `memslot --gb 8`, 0.1 GB, ~13 s each):**
    - S4 parameters (`--params --corpus`): 284 functions have a claimed parameter. **MATCH 249, CONFLICT 0, REFINED 35,
      ERASED 0**, no arity mismatch, none unmatched. The 35 REFINED rows are all `int64_t` in the backend where the solver names a type: mostly `MojoList *` and class pointers (`Node.__init__`, `same_cell`, `rebind`), a few `_Bool`, `char *` and one `double` (`flow/13:divide`). The first run is already at CONFLICT 0, which is the S2 gate for parameters.
    - S5 fields (`--fields --corpus`): **MATCH 91, CONFLICT 0, REFINED 5** (the `next`/`head`/`left`/`right`/`root`
      links of the linked-list and tree classes: the backend declares the class pointer `int64_t`), **ERASED 5**
      (`Node.value`, `Box.value`, `Point.x`, `Pair.second`, `Light.state`: solver `dyn`, backend `char *`), MISSING 0.
    - S6 locals (`--locals --corpus`): **MATCH 127, CONFLICT 4, REFINED 9, ERASED 8, CAPTURED 2, MISSING 3**. The 4
      CONFLICT rows are one class, and it is a backend weakness, not a solver bug: a `for x in items` loop variable over an
      UNTYPED parameter container (`min/none_print.py:find x`, `params/14:add_all n`, `params/22:evens_only x`,
      `funcs/04:run_all v`) is declared `char *` by the backend where the solver proves `int` from the call sites. S6
      cannot declare these locals unboxed until the element read of an erased container is told its element type, so the
      report's gate for S6 is "CONFLICT is exactly this class", not zero.
  - **Why no adoption landed (the decisions, with the readings).**
    1. S4 is not "make `overload_suffix_for` read the solved list" as one edit. Both halves of a symbol (the definition
       and every call site, cross-module included) already come from ONE function, `funcs_shared._param_ctype` through
       `_signature_ctypes`, but its answer is the end of a chain of name-keyed registries
       (`_inferred_param_types`, `_coro._CALLSITE_PARAM_KINDS`, `_param_container_types`, the default-literal rule,
       `param_aug_rebinding_ctype`, `untyped_param_mixed_kinds`, the `_home_def_param_types` store, the published
       `_PUBLISHED_DEF_PTS`). The solver answers by `(definer path, Cls.m)`, `_param_ctype` is handed a `FunctionDef`
       and a bare name. The importer's node is a re-parse (`parse_module_file` is not cached), so node identity cannot
       carry the key; the definer path has to come from the same place `_solver_adoption` gets it (`method_definer_ret`).
    2. The adoption point is therefore the `refined` arm at the END of `_param_ctype`'s inference and BEFORE its two
       late overrides (`param_aug_rebinding_ctype`, `untyped_param_mixed_kinds`: both box to `int64_t` on purpose and
       must still win): for an unannotated parameter whose current answer is `int64_t` and whose solver claim is a
       pointer/`_Bool`/`double`, return the solver's, with a ledger line like S3's (`adopted <fn>#<i> solver=<T>`), the
       same decision function called by the definer, the importer's snapshot loop (`_imported_def_pts`) and the
       published store, so no side can disagree (the lesson of `test_enum_desugar.py`'s imported-module case).
    3. It is gated by the solver's presence, which exists only under `do_imports`/link mode (`gen._tsolve`), so the
       oracle (`tools/c_oracle.py`, `do_imports=False`), `compile_stdlib.py` and `build_stdlib_dylib.py` do not exercise
       it at all. Its real acceptance is therefore the in-process corpus run (`--params --corpus`: REFINED must fall
       35 -> 0 with CONFLICT 0), `tools/pydiff.py` over the 35 rows' programs (stdout equal to CPython), and
       `bootstrap-verify` for the self-host closure: the last is the owner's, so the adoption was not attempted
       without a way to see the whole-closure effect.
    4. `_PUBLISHED_DEF_PTS`/`_home_def_param_types` and the call-site evidence passes can be deleted only after the
       adoption's own ledger shows `adopted` + `same` covering every unannotated parameter on the self-host closure
       (`--params <fire.py> stage1/fire.ci` against a fresh dump), the S3 deletion rule.
    5. S5: the same shape. The reader is `_gmp_register_struct_fields` (and the hand tables in
       `_gmp_selfhost_ast_layouts`); the `refined`/`erased` rows above are the first adoptions (class-pointer links
       and the `dyn` fields). A field's C type is read by EVERY access emitter and by the layout of every importer, so
       the first field adoption must be the one class-pointer link the corpus shows (`Node.next`), checked with
       `tools/pydiff.py classes/12_linked_list_nodes.py` and its tree/list siblings.
    6. S6: `local_ctype` is the query the declaration emitter (`_declare_var`, first-declaration-wins, seeded from
       `_infer_local_var_types`) would read. Its precondition is the CONFLICT class above (the element type of an
       erased container), plus `captured`: a nonlocal scalar keeps its cell.
  - Next step (executable without re-investigating): implement decision 2 for S4 behind `FIRE_TSOLVE_PARAMS=1`
    (default off), run `--params --corpus` (expect REFINED 35 -> 0, CONFLICT 0), then `tools/pydiff.py` on the
    35 programs, then turn it on by default and hand `bootstrap-verify` to the owner. Then S5's `Node.next` link, then S6.
  - Verified this round: `python3 test_tsolve.py`, `compile_stdlib.py` FAILED line and `build_stdlib_dylib.py` skip
    count (numbers in the commit message of the landing); the three corpus reports above. NOT run: `make gate`,
    `bootstrap-verify`, the self-host closure reports (no `stage1/fire.ci` in this worktree).

### 2026-12-12 (S4 adoption landed behind `FIRE_TSOLVE_PARAMS=1`, default OFF)
- **What landed.** `funcs_shared._solver_param_adoption(gen, pname, node, measured, struct_name)`: for an UNANNOTATED
  parameter whose backend answer is the boxed word `int64_t`, take `Solution.param_ctype` when it is a pointer, `_Bool` or
  `double` (the `refined` arm; the solver never overrides a concrete backend type). Guards: the flag is exactly `1`, a solver
  exists (`gen._tsolve`: link mode / `do_imports`), the solver knows the function by `(definer path, key)` (`Cls.m` for a method,
  else the bare name), and the parameter has the same name at the same index and the same arity in the solver's summary and in
  the node. One ledger line per parameter: `adopted <key>#<i> solver=<ctype> measured=int64_t`.
  Call sites of the decision, all BEFORE the two late overrides (`param_aug_rebinding_ctype`, `untyped_param_mixed_kinds`), which
  still win: `_param_ctype`; `_signature_ctypes`' `_msig_ct` table arm (it bypasses `_param_ctype`); the method-body seeding in
  `emit_funcs._gen_struct_method`. The class of a method reaches `_param_ctype` through `gen._tsolve_param_struct`, set by
  `_signature_ctypes`, `module_gen._gmp_register_method_sigs` and the module-level seeding loop; the DEFINER's file reaches it
  for an importer's snapshot (`_home_signature_ctypes`) through `gen._tsolve_param_path`, because the importer's node is a re-parse.
  `cas.compile_key`/`stdlib_compile_key` fold in `tsp:1` when the flag is on (absent when off: every existing key is unchanged), so
  a flagged compile is never served from an unflagged cache line.
- **Measured (`tools/tsolve_report.py --params --corpus tools/pydiff_corpus`, 296 programs, 0 errors):** flag off MATCH 250,
  REFINED 35, CONFLICT 0; flag on MATCH 278, REFINED 7, CONFLICT 0. The 7 left are all METHOD parameters
  (`Record.__init__ #5`, `Printer.render #3`, `Printer.count_calls #1`, `Node.__init__ #2` x2, `Pair.__init__ #1`,
  `QueryBuilder.from_table #1`): the table is adopted (`func_param_types` holds `char *`), then `_gen_struct_method` declares the
  parameter `int64_t` because `_param_box_names` (stage 5c: a call site passes `None`/a bool, or a mixed field store) marks it
  boxed. That is the backend's deliberate box, and the solver (which joins `None` into the pointer type) cannot see it, so these 7
  are NOT a defect of the adoption; closing them needs the solver to say "may be `None`" (a nullable bit on `STy`), not another hook.
- **Tests.** `test_tsolve.py::AdoptParameters`: the decision on a fake solver (refines each of `char *`/`MojoList *`/`_Bool`/`double`,
  one ledger line, flag off or empty keeps the measured type, only an `int64_t` measured is refined, a different function/arity/name
  keeps it) and an end-to-end case that generates C for a small program twice and requires `find(items, target)`'s
  first parameter to change from `int64_t` to `MojoList *` with the flag and not without.
- **Checked.** Flag OFF: generated C for all 296 corpus programs is byte-identical to the previous tip (sha256 of each `compile_to_gimple(do_imports=True)` output, tree root normalized). Flag ON: `FIRE_TSOLVE_PARAMS=1 python3 tools/pydiff.py` over the 28 programs behind the 35 REFINED rows: OK 28/28 (stdout and exit code equal to CPython). `compile_stdlib.py` FAILED 0 (0 expected, 0 unexpected); `build_stdlib_dylib.py` 0 `skip` lines; `python3 test_tsolve.py` 201 tests OK. The stdlib steps do not exercise the flag (no solver in `do_imports=False`).
- **Not done (what remains of S4).** (1) `bootstrap-verify` for the self-host
  closure (the owner's); only then flip the default on. (2) The importer side of a METHOD of another module is NOT wired and NOT measured: `_home_signature_ctypes`
  names the definer's file for free functions only, and the corpus is single-file, so a cross-module class's method signature is
  typed by the importer through paths that do not set `_tsolve_param_struct`; under the flag the definer may adopt where the
  importer does not (a `char *` vs `int64_t` prototype mismatch would be the symptom). Needs a two-module test before the default flips. (3) Deleting
  `_PUBLISHED_DEF_PTS`, `_home_def_param_types` and the call-site evidence passes (decision 4 above). S5 and S6 untouched.

### 2026-12-12 (S5 field and S6 local adoption landed behind `FIRE_TSOLVE_FIELDS=1` / `FIRE_TSOLVE_LOCALS=1`, default OFF)
- **What landed.** Same safe style as S4 (typed locals, truthiness not `is None`, `_str_eq` for runtime strings, real defs).
  - S5: `funcs_shared._solver_field_adoption(gen, cname, fname, measured)` is the decision (a field the backend declared
    `int64_t` takes `Solution.field_ctype` when that is a pointer; `_Bool`/`double` fields keep the backend's answer because
    `struct_bool_fields` and the print path are not solver-owned). The hook is `module_gen._gmp_adopt_solver_fields`, called once
    right after `_gmp_order_struct_fields_base_first`, i.e. after every field-typing pass, so it sees the final measured type. It
    skips deliberately boxed fields (`struct_boxed_fields`), bool and array fields, annotated fields and collision-renamed classes.
  - S6: `funcs_shared._solver_local_adoption(gen, func, types)` post-processes the result of `_infer_local_var_types`
    (`resolve_shared`): a local the backend boxed to `int64_t` takes the solver's pointer ctype. The function must have the same
    parameter names in the same order as the solver's summary (else it is not the function the solver means), a method (`self`
    first) is claimed only when its class is known, and a parameter is never a local. The method pre-passes in `module_gen`
    (four `_infer_local_var_types(m)` sites, run before `_current_struct_name` is set) go through `_infer_method_locals`, which names
    the class via `_tsolve_param_struct` (the S4 mechanism).
  - `cas._tsolve_params_key` folds `tsf:1` / `tsl:1` (next to S4's `tsp:1`) into the compile keys, only when the flag is on.
  - `tools/tsolve_report.py` field parser: a self-referential member is emitted `struct Node * next;`, which the layout regex
    missed (the report would have called an adopted `Node.next` MISSING); fixed.
- **Tests (`test_tsolve.py::AdoptFieldsAndLocals`, 10 rows).** The two decisions on a fake solver (refine, ledger once, flag off/empty,
  only a boxed word, only a pointer, unknown field, parameter/double/unknown locals, a function with other parameters); an end-to-end
  program whose `Node.next` field is `int64_t` by default and `struct Node * next` with `FIRE_TSOLVE_FIELDS=1`, and whose `total`
  local `cur` is `Node *` only with `FIRE_TSOLVE_LOCALS=1`; default generated C is byte-identical with the flags unset or `0`; the
  flags are part of the compile key. `python3 test_tsolve.py`: 209 tests OK.
- **Measured (`tools/tsolve_report.py --fields|--locals --corpus tools/pydiff_corpus`, 296 programs, 0 errors).**
  Fields: flag off MATCH 91 / REFINED 5 / CONFLICT 0; flag on **MATCH 96, REFINED 0, CONFLICT 0**, MISSING 0 (ERASED 5 unchanged: the
  `dyn` fields stay the backend's pointer).
  Locals: flag off MATCH 127 / CONFLICT 4 / REFINED 9; flag on **MATCH 131, CONFLICT 4, REFINED 5** (CONFLICT is still exactly the
  4-row erased-container loop-variable class, by design; REFINED 5 left: loop variables `for k in d` the backend never puts in the
  inferred-locals table, and `g x` which is `double`, deliberately not adopted).
- **Checked.** Flags unset: all 296 corpus programs generate byte-identical C to the previous tip (sha256 of each program's C against wt-main's tip, tree root normalized: 0 differ). All three flags on: 296/296 generate, 0 errors; 29 programs change.
  `tools/pydiff.py` on those 29 programs (stdout and exit code against CPython): flags off OK 29/29, all three flags on OK 29/29.
  `compile_stdlib.py` FAILED 0 (0 expected, 0 unexpected) and `build_stdlib_dylib.py` 0 `skip` lines, both run with all three flags
  set (they have no solver, `do_imports=False`, so they prove the flags are inert and the key suffix harmless, not the adoption).
- **Default stays OFF for all of S4/S5/S6.** Evidence missing for flipping S4 (and so for deleting this doc):
  (1) `bootstrap-verify` and the self-host closure `--params|--fields|--locals <fire.py> stage1/fire.ci` reports are the owner's
  (no artifact here); (2) the importer side of a METHOD of another module under S4 is still not wired or measured (the definer may
  adopt where an importer does not: a prototype mismatch); the corpus is single-file, so it cannot see it; (3) S5's fields are read
  by every importer's layout, same single-file blind spot; (4) the 7 S4 METHOD-parameter rows needing a nullable bit on `STy`;
  (5) S6 loop variables over an erased container (the 4 CONFLICT rows) are not typed. S3's erased rows and the deletions in
  decision 4 are unchanged.
- **Next step.** Write a two-module test (a class defined in `a.py`, its methods/fields used from `main.py`) with all three flags on and
  compare prototypes/layouts against CPython via `link mode`; then the owner's `bootstrap-verify` with the flags on; then flip.

### 2026-12-13 (S4/S5/S6 cross-module: the importer side of a METHOD wired and measured; branch `work/a20n44-gir-type-solver`)
- **What the probe found (the 2026-12-12 items (2)/(3), measured, not assumed).** A two-module
  program (`a.Node` with `link`/`find_in`/`sum_chain`/`sum_two`/`chain_total`, `main.py` importing
  `a`, compiled `do_imports=True` with all three flags on) showed: S5's field adopted
  (`struct Node * next`), S6's locals adopted in BOTH the definer's methods and the importer's
  free function, S4's free-function parameter adopted — but NO method parameter adopted in the
  emitted definition or prototype, although the ledger read `adopted Node.sum_two#1 solver=Node *
  measured=int64_t`. Two distinct causes, both instrumented (wrapper traces on
  `_solver_param_adoption`/`_gen_struct_method`/`param_boxed_names`):
  1. **Definer:** `_param_box_names` was EMPTY for these methods (not the deliberate stage-5c box),
     and the Pass 2b-bis table (`_mangled_signature_ctypes`) DID hold the adopted `Node *`. The
     table `_gen_struct_method`'s hardcoded-params arm reads, `func_param_types[Cls_m]`, was
     written by the registration loop in `module_gen` (the `_mipt`/`_param_ctype` loop after
     `_gmp_refresh_signature_ctypes`) calling `_param_ctype` with NO struct context, so
     `_solver_param_key` missed `Cls.m` and recorded `int64_t` — which then won in the definition.
  2. **Importer:** every importer-side signature pass answered at its own file (`_current_filename`
     is the root's in the root gen; temp gens carry the definer's, which is why cause 1 was the
     definer-side half), where `Node.sum_two` is not defined. The free-function twin names the
     definer's file (`_home_signature_ctypes`/`_tsolve_param_path`); methods had no snapshot, so
     their passes could not name it.
- **What landed (all behind the existing flags, default OFF unchanged).**
  - `mojo/backend_gimple/module_gen.py`, that registration loop: the `_param_ctype` arm now sets
    `_tsolve_param_struct` (try/finally, mirroring `_infer_method_locals`), and the usage-inferred
    `_mipt` arm now passes through `funcs_shared._solver_param_adoption` — the same decision
    `_signature_ctypes`' `_msig_ct` arm makes. `tools/suite.py`: the `tsolve` job's cache-key
    `extra` gains `module_gen.py`/`funcs_shared.py`, so a backend-only change re-runs it.
  - `mojo/middle/funcs_shared.py`: `_solver_struct_hint` (extracted from `_solver_param_key`) and
    `_solver_param_lookup`, which falls back to the unique defining path when the caller's file
    does not define the key; the adoption's existing parameter name/index/arity match still has
    to agree, so a same-named other function cannot be adopted by accident.
  - `mojo/tsolve/__init__.py`: `Solution.path_of(name)` — the unique path defining `Cls.m` or a
    bare name, `''` when zero or several files define it (index built once in `__init__`).
- **Tests (`test_tsolve.py::AdoptCrossModule`, 5 rows).** `path_of` on a real two-file solve
  (definer answers, unknown answers `''`, a second file defining the same `Node.sum_two` makes
  it `''`); the decision from an importer-side fake (adopts by unique path incl. the bare-name
  route, flag-off and ambiguous keep `int64_t`); generated C with all flags on vs off (method
  parameters adopted in BOTH definition and prototype for `sum_two`/`link`, `struct Node * next`,
  `Node * cur` locals in definer and importer); and the flagged program compiled with
  `gcc -fgimple` + `runtime/fire_runtime.c` printing exactly what CPython prints. Before the fix
  the C rows read `int64_t start`/`int64_t other` in definition and prototype while the ledger
  claimed adoption.
- **Checked.** `AdoptCrossModule` 5/5, `AdoptParameters` + `AdoptFieldsAndLocals` green;
  flags-off generated C for the probe program is **byte-identical** to the pre-change tree
  (baseline worktree at the branch base, paths normalized). Corpus report
  (`tools/tsolve_report.py --corpus tools/pydiff_corpus`, flags off): **CONFLICT 0**, exit 0.
  `python3 tools/suite.py stdlib` under `MEMLIMIT_GB=8`: `stdlib-syntax` PASS (`stdlib-dylib`
  remains DISABLED on its own doc). Full `test_tsolve.py`: 210/214 — the 4 failures are the
  pre-existing `fire.py build` e2e rows (`MethodAdoption`, `ErasedAdoption`,
  `ErasedMethodAdoption`, `ErasedGetitemAdoption`), whose binaries abort at dyld load
  (`_typing_Literal` not found) because the stdlib dylib is red on master (that job is disabled
  on its doc); reproduced identically at the unchanged branch base for
  `ErasedMethodAdoption`, so not this change — the new cross-module run row deliberately uses
  the dylib-free gcc+runtime path instead.
- **Still open (unchanged in kind).** (1) Flipping the three defaults still waits on the owner's
  `bootstrap-verify` with the flags on and the self-host closure `--params|--fields|--locals`
  reports (no artifact here). (2) The 7 S4 METHOD-parameter rows that `_param_box_names`
  deliberately boxes still need the nullable bit on `STy`. (3) S6's 4 CONFLICT locals rows (loop
  variables over an erased container) are still untyped. (4) The S3 `_gmp_infer_return_types`
  deletion decision (A vs B) is still open. Cross-module `fire.py build` (link mode through the
  dylib) end-to-end for the flagged program is blocked by the same red dylib and should be
  re-run once it is green; the generated-C + gcc rows above cover definition/prototype/layout
  agreement and stdout in the meantime. This doc is NOT deleted: S6 has not landed by default.

### 2026-12-15 (lane a20n451: census + S6 loop targets land behind `FIRE_TSOLVE_LOCALS=1`)
- **Census (ancestry vs this lane's base `88064436c`).** `git merge-base --is-ancestor`
  answers YES for every prerequisite named at claim time: GIR part6 a20n441 closing
  commit `a27cfa1e8` (land `f241b5602`), part2-part3 a20n443 closing commit `0fc68eebc`
  (land `88064436c`, this base), part4-part3-part3-part3 a20n442 closing commit
  `eeb3582ba` (land `80470b92a`), and the parent context commit `788a8e2d0`
  (`_mo_obj_name` hoist + `TypeLattice.is_int64`). No prerequisite is missing.
- **Current corpus measurements on this tree** (`tools/tsolve_report.py --corpus
  tools/pydiff_corpus`, 297 programs, 0 errors, under `memslot --gb 8`): returns
  MATCH 301, **CONFLICT 0, REFINED 0, ERASED 0** (the S2 corpus gate now also reads
  REFINED/ERASED 0, because the S3 erased adoptions landed); params flag-off MATCH 252 /
  REFINED 35 / CONFLICT 0, flag-on REFINED 5 (not the 7 of 2026-12-13: `Record.__init__ #5`,
  `Printer.render #3`, `Printer.count_calls #1`, `Pair.__init__ #1`, `Node.__init__ #2`);
  fields flag-off MATCH 91 / REFINED 5 / ERASED 5, flag-on REFINED 0; locals flag-off
  MATCH 127 / CONFLICT 4 / REFINED 9, flag-on (before this locus) MATCH 143 / CONFLICT 0 /
  REFINED 5. The 4 flag-off CONFLICT rows are SCHEDULED (they follow the parameter
  adoption: with `FIRE_TSOLVE_PARAMS=1` the container parameter is `MojoList *` and the
  loop target reads as the solver's `int`).
- **What landed (S6 loop targets, plain list loops only).** A `for` target is not in the
  inferred-locals dict `_solver_local_adoption` post-processes
  (`_infer_local_var_types` never records a ForStmt target), so the `--locals` REFINED
  rows for dict-key loops (`params/15` `show_labels.k`/`sum_counts.k`, `params/23`
  `invert.k`) stayed `int64_t` even with the flag on.
  `funcs_shared._solver_loop_target_ctype` is the same decision
  `_solver_local_adoption` makes (same guards: flag, solver, same parameter
  names/order, a method's `self` only under its `Cls.m` key, never a parameter,
  pointer answers only, one `adopted-loop` ledger line), asked by
  `emit_loops._gen_for_list` only for a plain (non-tuple, non-shared-arm) loop whose
  element type is unknown and whose iterable has no runtime kinds row, no
  dict-items pair record and no callable-element record. The answer is seeded as
  the iterable's element type (`_elem_put`) so the target's declaration and its
  read accessor (`mojo_list_get_str` for a `char *` answer) agree.
  `tools/suite.py`'s `tsolve` cache key gains `emit_loops.py`.
- **Measured.** `--locals --corpus` with all three flags on: MATCH 143 -> 146,
  **REFINED 5 -> 2, CONFLICT 0** (the survivors are `containers/20 group key`, a
  TUPLE-unpack target — out of this locus's plain-loop scope — and
  `min/true_division_truncates g x`, a `double` local the adoption deliberately
  never takes). `params/23` and `containers/20` built with `gcc -fgimple` + runtime
  print exactly what CPython prints with the flag on. `params/15` misprints the
  dict VALUES as pointer decimals on BOTH flag states through that same gcc harness
  (`a -> 4298565520` off, `a -> 4298008216` on; keys themselves print correctly) — a
  pre-existing string-as-address shape on this tree, reproduced unchanged with the
  flag off, so it is not this locus; it sits in the `ec65f01d9c` merge-resolution set
  owned by lane a20n446 (test_gimple baseline 499 passed / 19 failed) and is recorded
  here as that external block for the `params/15` run row only (its declaration row
  above is measured and moves).
- **Tests.** `test_tsolve.py::AdoptLoopLocals` (4 rows: the decision on a fake
  solver incl. flag-off/parameter/other-parameters keep-the-word, generated C
  declaring `char * k;` for both loop shapes — over the `keys` local and inline
  over `sorted(...)` — only with the flag, and the flagged program built with
  gcc+runtime printing what CPython prints). `AdoptLoopLocals` +
  `AdoptParameters` + `AdoptFieldsAndLocals` + `AdoptCrossModule` green (22 tests
  incl. the 4 new).
- **Still open.** (1) Flipping the three defaults (needs the closure evidence:
  self-host `--params|--fields|--locals` reports + a from-tree fleet build probe;
  in flight on this lane). (2) The 5 S4 method-parameter REFINED rows (nullable
  bit on `STy`). (3) The tuple-unpack loop target (`group key`) and the other
  loop families (dict/set/str/range targets go through their own emitters).
  (4) The S3 `_gmp_infer_return_types` deletion decision (A vs B). (5) The
  `--locals` MISSING rows (two `except ... as e`, one `_Bool` local the backend
  does not declare under that name) and the 2 CAPTURED rows (by design).

### 2026-12-15 (lane a20n451: S4 prototype wiring + adoption narrowing; corpus runtime harness)
- **What the runtime harness found (the first runtime evidence for S4).** Every
  prior S4 measurement was signature TEXT (`--params` parses C declarations) or
  `tools/pydiff.py`, whose path has no solver at all (`compile_to_gimple_with_cpp`
  defaults `do_imports=False`, and `_run_pipeline` builds `gen._tsolve` only
  under `do_imports`/`link_mode`) — so the flags were inert there. A do_imports=True
  harness over all 297 pydiff programs (compile flags off vs on, gcc-build both,
  run vs CPython) found, with the wider adoption rule: prototype/definition
  conflicts (`min/none_print`, `params/14`: gcc "conflicting types for 'find_...'")
  and wrong answers exit 0 (`flow/13` printed `3.0` for `7 // 2`; `params/32`
  read `show=False` as True; `params/35` lost a `(None, ...)` slot).
- **Prototype wiring (the conflict).** `_gmp_emit_func_prototypes`' inferred-params
  arm and `_gmp_fix_funcparam_ptr_types` bypass `_param_ctype`, so the forward
  declaration and `func_param_types` stayed `int64_t` while the definition adopted
  the solver's pointer. Both arms now ask the same
  `funcs_shared._solver_param_adoption` decision (the Dec-13 method-registration
  fix's free-function twin; the method arms were already wired).
- **Adoption narrowing (the wrong answers), each measured:**
  - `_Bool`/`double` answers are no longer taken (S5/S6 were already
    pointer-only). A `double` answer can be the lattice's int⊔float promotion
    over mixed call sites — not an ABI (`divide(7, 2)` beside `divide(7.0, 0)`).
  - A stage-5c boxed parameter (`gen._param_box_names`: bool/None literal or
    default at a call site, or a body contradiction) is never refined: callers
    box its arguments by kind, so a refined declaration receives the box's
    address as the value (`params/32`: `mojo_box_from_bool(0)` passed to a
    `_Bool` parameter read True).
  - A tuple-kind answer (`Solution.param_kind`, new) is not taken: declaring a
    runtime-tuple parameter `MojoList *` changes its subscript readers to the
    plain element accessors and loses per-slot boxed reads (`params/35`).
- **Measured after the fix.** Full-corpus do_imports=True runtime harness (297
  programs × flags off/on, run per theme): **0 regressions**, 1 improvement
  (`classes/12_linked_list_nodes` WRONG→OK, the S5 field adoption), every other
  program identical-in-kind (both correct, or both wrong the same pre-existing
  way — the both-wrong set is the tree's existing corpus state on this path,
  incl. `params/15`'s dict-value misprint recorded in the census entry).
  `--params --corpus` flags on: MATCH 278, CONFLICT 0, REFINED 9 (the 5
  stage-5c-boxed method rows + `divide #0` double + `maybe_print #1` _Bool +
  `first_of #0` tuple + `set_flag #0` _Bool — all deliberate non-adoptions
  above). `--locals` flags on unchanged from the census locus (REFINED 2).
  Returns corpus unchanged: CONFLICT 0 / REFINED 0 / ERASED 0.
- **Tests.** `AdoptParameters` grew the narrowing rows (bool/double/tuple/boxed
  keep the word; pointer refines) and a gcc build+run row for the `find`
  program (prototype regex + stdout == CPython; it gcc-fails before the wiring
  fix). Full `test_tsolve.py`: 220 tests, 1 failure —
  `ErasedMethodAdoption` (prints pointer addresses for `a`/`b`), reproduced
  IDENTICALLY at the unchanged base `88064436c` in a detached baseline
  worktree, so it is the pre-existing a20n446 string-as-address set (parent
  baseline: test_gimple 499 passed / 19 failed), not this locus.
  `test_import_cycle_sigs.py` PASS. `compile_stdlib.py` FAILED 0 (0 expected,
  0 unexpected). `build_stdlib_dylib.py` exits 1 with 1 `skip` (host
  python3.15 `warnings.py` gcc errors) and an ld fixup on `__mojo_repr_dict`:
  that job was DISABLED for the then-open gate red (since re-enabled), and every
  change here is inert on its no-solver path.
- **Still open.** (1) Flipping the three defaults (evidence now: corpus runtime
  0 regressions + reports above; the closure half — self-host reports + fleet
  build probe — is next on this lane). (2) The 9 deliberate REFINED param rows
  (nullable bit / promotion provenance for the double case). (3) Tuple-unpack
  loop targets. (4) The S3 deletion decision (A vs B).

### 2026-12-15 (lane a20n451: S4/S5/S6 defaults FLIPPED ON; fleet probe pending at commit time)
- **What flipped.** `_tsolve_flag` is now "on unless exactly `0`" (was "on only
  at exactly `1`"), so S4/S5/S6 adoption is the default wherever a solver exists
  (link mode / `do_imports`); `FIRE_TSOLVE_PARAMS=0` / `_FIELDS=0` / `_LOCALS=0`
  still turn each off (the corpus harness's off arm). `cas._tsolve_params_key`
  folds the markers unless the switch is `0`, so a default-on compile never
  collides with a pre-flip cache entry (no `--no-cache` needed or used).
  Test helper `_with_flag`'s `''` now sets explicit `0` (every caller is a
  tsolve switch); `AdoptParameters._generate(False)` sets `0`;
  `test_flag_off_is_the_measured_type` pins unset≡on.
- **Evidence at flip time.** Corpus runtime harness (previous entry): 0
  regressions over 297 programs at flags-on, 1 improvement. Corpus reports
  flags-on: returns CONFLICT 0 / REFINED 0 / ERASED 0; params CONFLICT 0 /
  REFINED 9 (all deliberate exclusions); fields REFINED 0; locals CONFLICT 0 /
  REFINED 2. Self-host closure reports against a fresh reference dump of
  `fire.py` (generated this lane under `memslot --gb 30`, peak 14.7 GB):
  returns MATCH 1,849 / CONFLICT 3 (three host-`contextlib` dunders:
  solver `void` vs backend `_Bool`/`int64_t`) / REFINED 4 / ERASED 17;
  params MATCH 3,107 / CONFLICT 13 / REFINED 821 / ERASED 219; fields MATCH
  1,022 / CONFLICT 1 (`Scope.nonlocals`) / REFINED 49 / ERASED 98; locals MATCH
  18,976 / CONFLICT 39 / REFINED 2,115 / ERASED 1,920. Every CONFLICT row is
  both-concrete by construction, so no adoption touches it (adoptions refine
  only a measured `int64_t`); the REFINED rows are the flip's closure effect
  and are exactly what the fleet build + probe below must prove sound at
  closure scale.
- **Checked.** `AdoptParameters` + `AdoptFieldsAndLocals` + `AdoptCrossModule` +
  `AdoptLoopLocals` 24/24 (one test needed PARAMS pinned off: with S4 on by
  default, `cur = n` infers `Node *` from the adopted parameter before S6 is
  consulted). `compile_stdlib.py` FAILED 0 (0 expected, 0 unexpected).
  `test_import_cycle_sigs.py` PASS.
- **Fleet probe: PENDING at this commit** (from-tree `selfhost_probe build`
  under `memslot --gb 30`, then `probe` identical verdicts; recorded in the
  follow-up entry — if the probe diverges, this flip is reverted by a
  follow-up commit with the divergence named, not defended).
- **Still open.** (1) The 9 deliberate REFINED param rows + closure CONFLICT
  rows (13 params / 39 locals / 3 returns / 1 field) — solver precision, not
  adoption wiring. (2) Tuple-unpack loop targets (`group key`) and the other
  loop families. (3) The S3 `_gmp_infer_return_types` deletion decision
  (A vs B) and the `_gmp_infer_return_types_late` measurement that remains on
  the no-solver path. (4) The two `--locals` CAPTURED rows and the MISSING
  rows. This doc is NOT deleted: S3's deletion decision and S6's remaining
  loop families are still open, and S6 "lands" by default only once the fleet
  probe below reads identical.

### 2026-12-15 (lane a20n451: the flip is REVERTED — closure dump bisect, measured)
- **Fleet build FAILED at defaults-on.** From-tree
  `tools/memslot.py --gb 30 -- tools/selfhost_probe.py build <dir>` on the
  flipped tree (commit `4beb62475`): gcc rejects the closure C with 18 errors —
  int-conversion assignments (`Solution *`/`MojoDict *`/`MojoList *` against
  `int64_t` slots: `emit_resolve.py:1312`, `emit_funcs.py:2849`ff,
  `funcs_shared.py:825`, `module_gen.py:23478`, `elab_intu.py:1689`), a lifted
  closure signature conflict (`closures.py:336`), and prototype/definition
  conflicts (`myinterpreter.py:9307`/`fire.py:1298 jit_compile_and_execute`).
- **Bisect (reference dump of `fire.py` + `gcc -fgimple -fsyntax-only` per
  switch-off, same tree): all-off 0 errors (clean) · params=0 17 · fields=0 4 ·
  locals=0 16 · all-on 18.** Per flag: FIELDS drives the layout
  int-conversions (struct field types adopted in the root gen's view disagree
  with the views imported-module temp gens computed without the solver — e.g.
  `GimpleGen._tsolve` read as `Solution *` on one side, stored as `int64_t` on
  the other); PARAMS drives the lifted-closure conflict, the
  `jit_compile_and_execute` prototype conflicts and `elab_intu.py:1689`
  (signature tables the definition-side adoption does not reach — the Dec-13
  wiring pattern, more arms); LOCALS adds the `coro.py:1391` elem-read
  mismatch. The corpus runtime harness (0 regressions) does not generalize to
  the closure: shapes it lacks (lifted closures, temp-gen layouts, multi-module
  signature snapshots) are exactly the failing ones.
- **Revert.** `_tsolve_flag`/`cas._tsolve_params_key` and the test helpers are
  back to exactly-`1` semantics (this commit); loci 1–2 (loop targets,
  prototype wiring, narrowing) stay — they are flag-gated and corpus-proven
  under opt-in. Defaults are OFF again. Re-flipping needs, in order: (1) field
  layout agreement across temp gens (build the solver before compiling imports,
  or adopt layouts only in the defining module's gen and share the result);
  (2) the remaining PARAMS bypass arms (lifted-closure env signatures,
  `jit_compile_and_execute`'s snapshot path); (3) the LOCALS elem-read arm —
  each proven by a closure-dump+gcc cycle, then the fleet build.
- **Checked after revert.** `Adopt*` classes 24/24. The all-off bisect dump is
  gcc-clean on this tree (0 errors) — the reverted default's code path. A fresh
  fleet build + probe at the reverted default is queued next on this lane; its
  verdict is recorded in a further entry.

### 2026-12-15 (lane a20n451: fleet build at reverted default — link failure is pre-existing at base)
- **Fleet build at the reverted default FAILED at link**, `tools/memslot.py
  --gb 30 -- tools/selfhost_probe.py build <dir>` on this tree (HEAD
  `3af89d2e8`): `ld: Undefined symbols for architecture arm64` —
  `__mojo_dispatch_getattr/setattr/asdict/fields/is_dataclass/shallow_copy`,
  `__mojo_repr_dict/list/set`, `__mojo_elem_repr_*` referenced from `fire.o`,
  definitions absent. No binary, so no probe verdict can be taken on this base.
- **Identical failure at the unchanged base.** The same fleet build in a
  detached worktree at base `88064436c` (a20n443 land) failed at link with the
  **byte-identical undefined-symbol set** (diff of the extracted symbol lists:
  empty). So the link failure is pre-existing at this base on this machine —
  external to this lane's loci (all flag-gated and inert at the reverted
  default; the all-off closure dump is gcc-clean, above) — in the same
  merge-regression territory as the parent baseline's a20n446-owned
  string-as-address set (test_gimple 499 passed / 19 failed at claim time) and
  the stdlib-dylib `__mojo_repr_dict` fixup error recorded earlier.
- **Disposition.** Loci 1–2 stand (census, S6 loop targets, S4 prototype wiring
  + narrowing — flag-gated, corpus-runtime-proven under opt-in, targeted tests
  green). The flip is reverted with the bisect evidence above. Re-flip needs
  (1) a linkable base (a20n446 set resolved and landed into this worktree's
  base), then (2)–(4) the per-flag closure fixes named in the revert entry,
  each proven by dump+gcc, then the fleet build + `identical` probe. This doc
  stays open with those named blockers; nothing here is deleted.

- 2026-12-20: **No solver work this round; status unchanged.** S1/S2 stand as recorded above; S4/S5/S6 remain default-off and
  open with the blockers named in the disposition above. The self-host corpus work of this period (311 of 314 programs identical
  between the self-hosted binary and the Python reference, see `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`) ran with the solver flags at
  their default (off), so it neither depends on nor validates S4/S5/S6. What works: the solver, the shadow report, the flag-gated
  loci. What does not: the re-flip (needs a linkable base, then the per-flag closure fixes, then the fleet build and an `identical`
  probe). One caution for the re-flip: the compiled compiler's quirks (None as word 0, module-level constants, untyped `.attr`, boxed
  tuple-unpack targets) are listed in `doc/SELFHOST_DIVERGENCE_WORKFLOW.md`; any new solver-fed table read in `mojo/middle` or
  `mojo/backend_gimple` should be written to avoid them.

### 2026-12-21 (S4/S5 closure-clean; S6 has one measured residue; defaults still OFF)
Method: `tools/tsolve_closure_bisect.py <dir> off|all|params|fields|locals` (reference dump of the self-host
closure with the switch set, then `gcc -fgimple -fsyntax-only`, one verdict line per config; run it under
`tools/memslot.py`, ~10 min and ~15 GB per config) and `tools/ref_ci_regress.py <probe_dir>` (re-dumps the
314 probe programs on the reference path and requires byte-identity with the stored `.ref`).
Gcc errors in the closure at this tree: `off` 0 · `fields` **0** · `params` **0** (was 2) ·
`locals` 1 · `all` **1** (was 17 on 2026-12-20 morning). Reference output with every switch OFF is
byte-identical on all 314 programs; `compile_stdlib.py` `FAILED: 0 (0 expected, 0 unexpected)`.
What landed (each found by trace, not guess):
- **S5, field layout across units.** `_selfhost_register_gimplegen` pre-seeds `struct_field_types['GimpleGen']`
  as `int64_t` BEFORE the solver exists; every unit compiled nested under `gimple_codegen`'s import
  (emit_funcs, funcs_shared, emit_resolve) typed `gen._tsolve` as the word while the root typedef got
  `Solution *` 100 units later (unit-start trace, `GG._tsolve=int64_t` at the first unit, adoption at
  unit 126). `gimple_codegen._selfhost_adopt_seeded_gimplegen_fields` now adopts right after the solver is
  built; a class-typed field is spelled `Cls *` by `funcs_shared._solver_field_class_pointer` because
  `value_ctype` -> `_resolve_type` answers the word for a class whose unit has not registered yet.
- **S4, importer vs definer.** (1) `_home_signature_ctypes` and the import-registration snapshot now seed the
  definer's boxed-parameter set (`_seed_home_boxed_params`), and `_solver_param_adoption` never refines a
  `= None` default (the definition's boxing analysis reads its own call sites, an importer cannot) — the
  `jit_compile_and_execute(..., gcc_extra_flags=None)` prototype/definition conflict.
**What remains (S6, one gcc error):** `closures.py:336` `find_re_sub_callbacks`: prototype says
`MojoList *`, definition `int64_t`. Measured: with `FIRE_TSOLVE_LOCALS=1` the lifted closure is emitted a
second time and `_infer_param_types(_find_re_sub_callbacks)` returns `{}` on that pass, because its
call-evidence lookup `gen._inferred_param_types['_walk_ast']['node']` is `None` (row present, slot gone)
though the first pass read `MojoList *`. NOT a fix: falling back to `func_param_types[callee]` changed
nothing; falling back to `emit_funcs._effective_param_types` (the callee as this unit calls it) fixed
nothing and added four overload-suffix mismatches (`scope_walk`, `register_named`,
`gmi_check_scalar_rebind`, `restore_home_boxed_params`) because it gives importer and definer different
evidence — do not retry either. Next step: find who removes the `node` slot of the imported callee's row
between the two emissions (the second emission itself is only reached with the locals switch; trace
`_inferred_param_types['_walk_ast']` writes with `GIR_TRACE_T10`), or make the lifted-closure definition and
prototype read ONE recorded answer (`ci.inferred_params`, written at `emit_loops.py` ~5609 when the first
emission declares it) instead of recomputing on the second emission.
Then, in order: flip nothing until `all` is 0 here, then the fleet build (`tools/selfhost_probe.py build`) with
the switches on by default, probe `identical` over the 314 corpus, then the default flip.

### 2026-12-21, later (closure bisect is blind to refusals; default flip measured on the self-host binary: NOT greener yet)
**Closure bisect was wrong, now fixed.** `gcc -fsyntax-only` cannot see a REFUSED unit: the compiler prints
`# ERROR: compiling imported module ...` and the dump keeps only an `extern` stub, which type-checks.
`tools/tsolve_closure_bisect.py` now counts those lines (`errors=N (refused units: M)`). With it, `all` first
showed one refusal that the earlier "0 errors" had hidden: `module_shared._gmi_collect_return_values`,
`'_is' ... a name bound to a container or pointer value (IfStmt *) ... also to a tagged generator word`.
Cause: S6 adopted a pointer for the ANNOTATED local `_is: IfStmt = _st` ahead of the annotated store. Fixed on
master (`_solver_local_adoption` skips a local the function annotates, as `VarDecl` or as
`AssignStmt.type_ann`). Reproduces only in LINK mode with P+L together (`fire.py build` of an importer of
`mojo.middle.module_shared`, 17 min, `--gb 20`); a single-file `--dump-full` does not, which is why the closure
bisect missed it. After both fixes `all` is `errors=0 (refused units: 0)`.
**Default flip, measured (branch `gir-r6`, commit 1df6f278f, NOT on master).** `_tsolve_flag` ON unless `=0`,
`cas._tsolve_params_key` names the OFF switches, tests use an explicit `0`; `test_tsolve.py` 220/220,
`compile_stdlib.py` `FAILED: 0`, corpus pydiff (297 programs) OK 297 with the switches off AND on. Fleet build + probe:
- sh54 (flip + annotated fixes): 169 identical, 144 DIFFERENT, mostly SIGSEGV in
  `literal_bindings.scope_index(fd=0)`: callers `module_gen.py:346` / `:27402` and `coro.py:9648` tested the
  `(call, enc)` tuple-slot enclosing def with `is not None` (a compiled None is not the None `is not None`
  recognises; line 14006 already documents it).
- sh55 (+ `isinstance(enc, FunctionDef)` at those sites, commit 42013b46e on `gir-r6`): **249 identical, 63
  DIFFERENT, 0 crashes** (master flags-off: 312 + 2 refused). First divergence, smallest program
  (`funcs_13_sort_objects_key`): the lifted lambda `main_lambda_8 (Item * it)` is `int64_t it` in the binary
  (`sorted(items, key=lambda it: it.name)`; its siblings `.weight` are fine).
  **It is not a runtime flag effect**: the sh55 binary run with `FIRE_TSOLVE_{PARAMS,FIELDS,LOCALS}=0` in every
  combination still emits `int64_t`, and the reference gives `Item *` with every combination. So the binary was
  COMPILED differently by the adoption (some compiler function's parameter/field/local type changed and now
  misreads a value), exactly the self-host class `doc/SELFHOST_DIVERGENCE_WORKFLOW.md` describes.
**Next step (do not guess; two untraced guesses cost two builds):** (1) bisect WHICH switch at BUILD time causes
it: three fleet builds (`FIRE_TSOLVE_PARAMS=1` only, `..._FIELDS=1` only, `..._LOCALS=1` only, the others
`=0`), probe each on `funcs_13_sort_objects_key`, one at a time; (2) with the guilty switch known, diff the
closure dump flags-off vs flags-on (`tools/tsolve_closure_bisect.py` writes `off.ci`/`all.ci`; the ledger
`FIRE_TSOLVE_LEDGER=<file>` lists each adoption) for the compiler function whose parameter/field/local ctype
changed and that the lambda-parameter decision in `emit_calls._lower_LambdaExpr` /
`infra_infer._infer_param_types` reads; (3) trace that decision with `GIR_TRACE_T*` and `selfhost_gate_trace.py`.
The `gir-r6` branch holds the flip and the `scope_index` fix; merge it only when the fleet probe is 312 + 2.

### 2026-12-22 (S4/S5/S6 now default ON on master; fleet probe 312 identical / 0 different / 2 refused)

- **What landed.** `funcs_shared._tsolve_flag` defaults ON unless the env var is `0` (`cas._tsolve_params_key` names the OFF
  switches). Fleet build + probe on the merged tree (`sh67`): **312 identical, 0 different, 2 refused, 0 crashes**, equal to the
  flags-off master (312 + 2). `compile_stdlib.py` `FAILED: 0`; `test_tsolve.py` 226 OK.
- **The guards that got it there** (each found by trace-first, `doc/SELFHOST_DIVERGENCE_WORKFLOW.md`):
  1. `is not None` on a tuple-slot / `FunctionDef` word is always true in the compiled compiler: `isinstance` instead
     (`scope_index(0)` segfaults, 144 programs).
  2. A local bound to `None` (plain or tuple-assign) is not adopted: the None box word cast to `char *` made
     `if in_str:` always true, so the compiled parser never split `a; b` (`Unexpected SEMICOLON`) and the class table was empty.
  3. Container-kind locals keep the word (principled; no measured effect). Annotated locals (`VarDecl`, `AssignStmt.type_ann`) are skipped.
  4. A class-pointer LOCAL or FIELD is adopted only for a class defined in the same file: `GimpleGen._tsolve: Solution`
     (another module's class) made `emit_funcs`, which compiles before `Solution`'s module registers, lower every
     `sol.knows(...)` to a bare `Solution_knows` weak stub ("unavailable in compiled mode"), so the self-hosted solver
     answered nothing and annotated returns came out `int64_t` (60, then 15 programs). Two paths: `_solver_field_adoption`
     AND the `GimpleGen` seed `_solver_field_class_pointer` — the first alone changed nothing (sh66).
  5. Lifted-closure memo `gen._lifted_param_memo`; closure bisect counts `# ERROR:` refused units (gcc `-fsyntax-only` is blind to them).
- **Detector for this class.** `grep -c '= Solution_knows (' <build>/work/.fire.build/fire.ci` must be 0; and
  `grep 'unavailable in compiled mode' fire.ci | grep Solution` must be empty.
- **Landed since (same day, each proven by a fleet build+probe at 312/0/2):** the TEMP-TRACE lines are stripped (`tools/strip_temp_trace.py`;
  the first strip regressed to 266/46 until `annotated_return_ctype`'s `fn_node` was annotated `FunctionDef`); the redundant `29b3a817b`
  `use_ok` hack is removed (the `emit_funcs` every-param override and the `module_gen` preamble lines); the quirks are in
  `doc/SELFHOST_DIVERGENCE_WORKFLOW.md`.
- **Remaining before this doc is deleted:** `bootstrap-verify` / `make gate` on the default-ON tree (owner's call, per CLAUDE.md).

### 2026-12-22 (TEMP-TRACE strip regresses the fleet: a latent layout-dependent miscompile)

- `tools/strip_temp_trace.py` removes every `# TEMP-TRACE` block (420 lines, 13 files; helpers `_tNw`/`_tN_trace` whole). The
  stripped tree compiles (`compile_stdlib.py` FAILED: 0) and is byte-identical in the reference, but the self-hosted fleet
  (`sh68`) goes from 312 identical to **266 identical / 46 different / 2 refused**: annotated-return functions get `int64_t`
  where the reference has `char *`/`MojoList *` (`classes_26`'s `check(obj)`, `containers_01/05/06/11/14/18`, ...). The `Solution`
  stub detector is clean (0 bare calls, same stub set as `sh67`), so it is NOT the earlier class.
- So the trace lines are load-bearing by accident (their presence or absence changes which code the compiled compiler gets
  right): a bug that depends on source layout/shape, not on the lines' behaviour (they are env-gated, never executed).
  The strip is stashed (`git stash list`: `strip-temp-trace-regresses-266-46`), NOT committed. The traces stay on master.
- **Next:** diff the generated C of `sh67` vs `sh68` for one function the strip changes (`selfhost_cdiff.py` between the two
  built `fire.ci`, not against the reference) to find which compiler function's lowering moved, then trace-first as in
  `doc/SELFHOST_DIVERGENCE_WORKFLOW.md`. Only after that can the strip land.
