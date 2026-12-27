# FORMAL: a module variable rebound inside top-level control flow is read as its pre-rebound value

## Goal

`formal/true_division.py::_Source` scans a library's TOP-LEVEL statements
only. A module variable rebound inside top-level control flow — `if`, `for`,
`while`, `try` at the module's top level — is invisible to it: the name keeps
its first binding, and a copy of a function that reads it (`texts`, landed
2026-12-26 in 0acaab20d for the part-2 shape of the word-does-not-say family)
or a caller that inlines it (`constants`, the same scan on master) carries the
PRE-rebound value. The program then prints a plausible wrong answer where
CPython prints the module's final value.

What was run, what was seen, what was expected — both programs built with
`formal.first_build` and run on arm64 and x86_64 (via
`test_formal_word_said.py::_run`, which compares against CPython):

1. `lib.py`:
   ```python
   WORDS = ["a"]


   def use(s):
       return s + WORDS[0]


   if True:
       WORDS = ["b"]
   ```
   `p.py`: `from lib import use` / `print(use("x"))`.
   Seen: `xa` on both architectures. Expected CPython's `xb`.

2. The same shape with a NUMBER, which predates `texts` — `constants` has the
   same top-level-only scan on master:
   ```python
   N = 1


   def use(s):
       return s + str(N) + "!"


   if True:
       N = 2
   ```
   Seen: `x1!` on both architectures. Expected CPython's `x2!`.

A rebind at the top level with no control flow (`WORDS = ["a"]` …
`WORDS = ["b"]`, both plain top-level assignments) is seen and fails closed —
the name is dropped, the copy refuses and the build gives way, which prints an
address rather than CPython's answer (the give-way build has no correct
answer for a string it was not told about). That shape is not wrong-valued
but is still not right, and a sound fix should make it right too.

## Acceptance

- Both programs above print CPython's answer (`xb`, `x2!`) on both
  architectures, or refuse the build loudly instead of printing a value the
  module does not hold.

## Done when

Add the two programs as cases of `test_formal_word_said.py` (they are the
`library_text_module_var` shape plus a top-level `if` rebind, and the numeric
`constants` twin), then run the one quick test:

    python3 tools/memslot.py --gb 8 --label rebind -- python3 test_formal_word_said.py library_text_module_var_rebound library_number_module_var_rebound

It ends `formal word said: PASS=4 FAIL=0` for the two cases and exits 0.

## Next step

In `_Source.__init__`, for every top-level statement that is neither a
`FunctionDef`/`StructDef` nor a tracked `AssignStmt`, collect the names it can
rebind outside its own bodies — the targets of `AssignStmt`, `AugAssignStmt`,
`ForStmt`, `WithStmt`, `DeleteStmt` and import statements found inside it,
without descending into nested `FunctionDef`/`StructDef`/`LambdaExpr` bodies,
whose bindings are local — and drop those names from `constants` and `texts`
(fail closed, like the sequential rebind already does). That alone turns the
two programs above from a wrong value into a refusal. Then decide the
deterministic half: a rebind whose control flow the source states plainly
(`if True:`) can be tracked as the last binding in source order, which makes
those programs print CPython's answer; a rebind whose condition this unit
cannot read (`if FLAG:`) has no single value and must stay a refusal — and
note that today's refusal path (`layout.give_way`) prints an address rather
than erroring, so check what a loud refusal takes before promising one in the
Acceptance.