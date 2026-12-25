# FORMAL: a sequence that may be a list or a tuple writes the wrong IndexError line (part 17)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

A subscript of a sequence that may be a list or a tuple, `def f(xs, i): return
xs[i]` called as `f([1, 2], 1)` and `f((1, 2), 5)`, must end with status 1 and
CPython's last stderr line `IndexError: tuple index out of range` (after
printing `2`). Today `formal/last_words.py::_sequence` returns `None` when the
program contains a tuple and the object is not a literal list/tuple or a known
tuple variable, so the bounds check emits its long formal message instead
("`formal: xs[i] is out of range for this list ...`"). The image must state
CPython's line with the container's kind.

## Acceptance

- The program prints `2`, exits 1, and its last stderr line is
  `IndexError: tuple index out of range` on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part17 -- python3 test_formal_word_said.py raise_sequence_list_or_tuple

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today it prints the long
`formal: xs[i] is out of range for this list ...` message where CPython's last
line is `IndexError: tuple index out of range`.
