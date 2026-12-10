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
`_gmp_infer_unannotated_function_returns`, `_gmp_infer_return_types_late`,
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
  corpus and the self-host closure, delete `_gmp_infer_return_types`,
  `_gmp_infer_return_types_fixpoint`, `_gmp_infer_unannotated_function_returns` and
  `_gmp_infer_return_types_late`. `_home_def_return_types` is then seeded from the
  solution at module start. Oracle: `tools/c_oracle.py check` identical.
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
- **S3:** the four `_gmp_infer_return_types*` passes are deleted, returns come
  from the solution, and `tools/c_oracle.py check` is identical.
- **S4-S6:** as specified in §3, each with its own acceptance test.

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
  - S4-S6 not started.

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
  - **Report fix — the backend's `_safe_name` rename.** The backend emits a C keyword or reserved C function as
    `mojo_<name>` (`_func_csym`/`_struct_method_csym` call `mojo.middle.types._safe_name`): a method `open` is
    `Cls_mojo_open`, a free function `double` is `mojo_double` (+ overload id). The matcher tried only the plain
    spelling, so every such row was SOLVER ONLY — all 8 corpus rows were this class (`Connection.open`,
    `Inventory.remove`, `double`, `remainder`, `rename`, ...). `symbol_variants` now offers the renamed spelling
    too, importing the backend's own `_safe_name` (the one source of truth, not a copy of its frozensets).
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
  - Filed, not fixed here: `bugs/CODEGEN_none_literal_unboxed_positions.md` — the backend
    lowers a None literal in a direct `return` / tuple-literal slot / list-literal element
    to `0LL` / a raw address instead of `mojo_box_none()`, printing `0` / an address where
    python prints `None`; no cycle involved (the reference path), so it dominates that
    probe's output. `bugs/GIR_type_solver_freeze_void.md` — a RESOLVED `none` answer (a
    function with an explicit `return` whose value is None) still lowers to `void` and
    freezes at a back-edge: a `conflict` ledger row against the measured `int64_t` (the S1
    acceptance "no conflicts" is violable), and the report mislabels the row REFINED
    ("S3 adopts the solver's") when the backend never adopts `void`
    (`_return_disagreement(void, int64_t)` = conflict).
- 2026-12-09 (S2 work-down): **repetition is not a join — `str * int` answers `str`.** The
  summarizer joined the operands of every `*`, so `text * times` with `text` a str VARIABLE
  (the literal rule in `summarize` already knew `'ab' * n` is a str) answered `dyn`: three
  ERASED corpus rows (`params/04:repeat_text`, `params/20:describe` and, through its call,
  `wrap`). Fix: `*` (and `*=`) build a `mul` term (`summarize`), evaluated in `solve.mul_of`
  — a determinate repeated operand (`str`/`list`/`tuple`) with an `int`/`bool`/`bot`
  multiplier keeps its type (a tuple answers the list of its joined slots, its arity being
  multiplied by an unknown factor); a determinate side decides alone, as the literal rule
  does; with no determinate side a `bot` operand waits and anything else is the operands'
  join (numeric promotion included, `int * float` still `float`).
  - Tests: `test_tsolve.py::Repetition` (9 rows; 7 fail before — the two corpus shapes,
    annotated either way round, `(text + sep) * count`, a str times an unknown/bool
    multiplier, list repetition, tuple repetition, `*=`; numeric multiplication and the
    unknown-operand decline pin unchanged behaviour). `test_tsolve.py` 147/147.
  - Measurement: `python3 tools/tsolve_report.py --corpus tools/pydiff_corpus` —
    **MATCH 285 → 288, CONFLICT 0** (the gate), ERASED 11 → 8, TOTAL SOLVER unchanged (574):
    exactly the three repetition rows flip, no row is gained or lost. The 8 remaining ERASED
    rows are honest `dyn`s (mixed-type queue items, closure factories, `type(v).__name__`);
    the 2 REFINED rows are the `void` freeze filed above and `BinaryTree._insert`, a METHOD
    the S3 adoption (free functions only, through `_record_home_def_return_type`) does not
    reach yet.
  - Not measured here: the self-host closure (no dump this lane may build) — `mul` only
    refines `dyn` to the type Python produces, so the closure ledger should shed `erased`
    rows the same way; S3's remaining work is unchanged (the `erased` adoption to the boxed
    word, deleting the four `_gmp_infer_return_types*` passes).
- 2026-12-09 (S3, methods): the adoption reaches methods. `emit_funcs._gen_struct_method` (the definition of an
  UNANNOTATED, non-overloaded method) now calls `_adopt_solver_refinement` under the solver's `Cls.m` key, so a method
  whose backend-measured return is the boxed word takes the solver's `char *`/`_Bool` like a free function does. The
  helper takes the solver's key and a ledger label separately (`solver_name`, `label`) instead of assuming a free name.
  Probe: `class Cache` with `where(self, key): return self.path if key else None` builds, prints what CPython prints,
  and the ledger has `adopted Cache.where solver=char * measured=int64_t`. Test: `test_tsolve.py::MethodAdoption`
  (build + run + ledger line). Limits: the test checks the ledger, not the emitted C, because the pre-fix binary
  prints the same output (the boxed word still prints correctly at this call site). Overloaded methods keep the measured
  answer. The prototype is taken from the same inference pass, so this is verified only by the probe build, not by the
  closure; the self-host `bootstrap-verify` byte-identity run has not been done for this change. The 2 REFINED rows
  of the corpus report that were methods (`BinaryTree._insert`) should now be adopted: re-run
  `python3 tools/tsolve_report.py --corpus tools/pydiff_corpus` to confirm (not run here: a corpus sweep is the integrator's).
  Remaining S3: the `erased` rows, and deleting the four `_gmp_infer_return_types*` passes.
  - Verified 2026-12-09 on `work/bug-gir-type-solver` (the two commits above, not rebased): `python3 test_tsolve.py`
    148/148 OK (under `memslot --gb 8`), and `python3 tools/tsolve_report.py --corpus tools/pydiff_corpus` gives
    **MATCH 289, CONFLICT 0** (the gate), REFINED 1, ERASED 8, SOLVER ONLY 0. The remaining REFINED row is
    `params/39_sorted_copy_vs_inplace.py:sort_and_return` (`return items.sort()`, solver `void`, backend `int64_t`):
    this branch predates `01179824f` on master, which lowers a solved `none` by its return shape, so that row is
    resolved there; the report's `classify_mismatch` label is fixed there too. The method-adoption row
    (`BinaryTree._insert`) is no longer REFINED, as this commit predicted.
  - Branch state: `master` has 62 commits this branch lacks, and the solver files diverged (master has the
    `none_shape` lowering and the unknown-join wait; this branch has the `mul` term and the method adoption). The
    two branch commits are not on master (`git cherry`), so the integrator must reconcile them on landing.
    Remaining S3 work (the `erased` adoption to the boxed word, deleting the four `_gmp_infer_return_types*`
    passes) needs a whole-closure `bootstrap-verify` run and is not quick-testable here.
