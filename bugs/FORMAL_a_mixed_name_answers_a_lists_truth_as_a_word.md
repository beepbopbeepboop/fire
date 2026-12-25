# FORMAL: a name whose paths mix a list with a struct or a word answers the list's truth as the word's

**Area:** the value join in `formal/operators.py` (`_join`) and the truth
machines that read it (`formal/paths.py`'s kind/dispatch, `formal/operators.py`'s
`Rewriter.truth`). Filed 2026-12-25 while reviewing the struct-or-word fix
(1c3144516, which deleted its part6 doc); the review's A/B below shows this bug
is **pre-existing on master, not caused by that fix** — the fix strictly
improved the three-way program and left the list side as it was.

## Goal

A bare list name answers `if v:` correctly (`v = []` prints `0`, `v = [1]`
prints `1`), but a name that holds a list on one path **and** a struct or a
number on another answers the list's truth as the word's: `[]` comes out true.

### 1. Two-way: a struct on one path, a list on the other

    class R:
        def __init__(self, n):
            self.n = n

        def __bool__(self):
            return self.n > 3

    def f(k):
        if k:
            v = R(1)
        else:
            v = []
        return 1 if v else 0

    print(f(1), f(0))

CPython prints `0 0`. The typed build (`formal.first_build`, arm64) prints
`0 1` — identically on master and on 1c3144516 (A/B: master's
`formal/operators.py` + `formal/paths.py` swapped in, same program, same
answer), because `_join(Obj, Items)` answers None on both and nothing in the
fix's new branches fires here.

### 2. Three-way: a struct, a word and a list on three paths

    def f(k):
        if k == 1:
            v = R(1)
        elif k == 2:
            v = 5
        else:
            v = []          # or [1, 2]
        return 1 if v else 0

    print(f(1), f(2), f(3))

| `v`'s third path | CPython | master | 1c3144516 |
|---|---|---|---|
| `[1, 2]` | `0 1 1` | `1 1 1` | `0 1 1` ✓ |
| `[]` | `0 1 0` | `1 1 1` | `0 1 1` ✗ |

(arm64; the `[]` row also wrong on x86_64 — `0 1 1`. Every run exited 0.)
The fix repaired the struct path (that is its part6 job) and left the list
path answering the word's truth, where master answered it the same wrong way.

## What is known of the mechanism (measured, not guessed)

Instrumented build of program 1 (logging `_join`, `Scope.name`,
`truth_chooses`, `chosen`, `Rewriter.truth`):

* `of(v)` is **None**: `_join(Obj(R), Items(WORD))` falls through to
  `return a if a is b else None`. `truth_chooses(None)` is False, so
  `formal/paths.py` writes no dispatch for this name.
* A later round's `Rewriter.truth` rewrites the condition `v` to
  `R___bool__(v)` — the struct's method is asked of whatever `v` holds, and
  the `[]` path's answer (`1`) is what that rewrite leaves behind. The exact
  final lowering of the list path was not pinned down.
* In program 2 (three-way) `of(v)` is the fix's new `Mixed`: its `_join`
  branch answers `Mixed(structs)` for `Mixed + Items`, **dropping the list
  side**, so `formal/paths.py`'s dispatch is generated and its truth fallback
  `return a0 != 0` (`chosen`) compares the list's word raw — non-zero for
  `[]`, so true. The list binding also writes a *list* of numbers
  (`kind`'s `_LISTS` branch) into the name's kind variable, which the
  dispatch then compares against a struct's number.
* Where a **bare** list name (`of` = `Items`) gets its correct truth is not
  known: neither machine above answers it (both leave an `Items` held alone),
  so it lives in the condition/word-truth lowering or the runtime. Finding it
  is the first step below.

## Acceptance

- Program 1 prints `0 0` on both architectures.
- Program 2 prints `0 1 1` with `v = [1, 2]` and `0 1 0` with `v = []`, on
  both architectures.
- Bare list names keep printing CPython's answer (`v = []` → `0`,
  `v = [1]` → `1`) — no regression there.

## Done when

The two/three-way programs are cases of a quick test built the way
`test_formal_structs_asked.py` builds its cases (`formal.first_build` on
arm64 and x86_64, stdout compared against CPython) and that test ends
`PASS` with `FAIL=0` for them; e.g. cases added to that file's `PROGRAMS`
table (its docstring scopes it to the struct-method doc's parts, so a narrow
new `test_*.py` beside it is equally fine), run as

    python3 tools/memslot.py --gb 8 --label mixed-list-truth -- python3 <test file> <case ...>

## Next step

1. Find the bare-list truth machine: grep how a condition lowers when `of` is
   `Items` (`formal/build.py`'s ternary/if-condition paths, the runtime's
   word-truth for a list word). Bare `v = []` → `0` proves one exists; the
   instrumented runs above prove neither `formal/paths.py` nor
   `Rewriter.truth` is it.
2. Then answer the list side per path for a mixed name, either by extending
   that machine to a held of None/`Mixed` with a list side (the dispatch
   fallback in `chosen` and the `Rewriter.truth` rewrite must answer the list
   by its length, not by its word), or by making `_join` refuse the list side
   (`Mixed + Items`/`Tuple` → None) so the name is left to whatever answers
   bare words — but note program 1 shows refusal alone does not fix the list
   path, so the first half is required either way.
3. Add the regression cases named in Done when; program 2 with `[1, 2]` must
   keep printing `0 1 1` (1c3144516's fix must not regress).
