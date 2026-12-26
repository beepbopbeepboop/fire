# FORMAL: a raise of a container held in a name writes no last line

Found while fixing the literal case, a container written in the `raise` itself
(`raise ValueError([1, 2])`, which now writes its line on both architectures).
From the same hard parent, `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md`,
whose "a container in it" refusal this is the named half of.

## What runs and what is seen

    xs = [1, 2]
    raise ValueError(xs)

Built with `python3 -m formal.first_build arm64|x86_64 out p.py`, the program
exits 1 with NOTHING on stderr. CPython's last line is `ValueError: [1, 2]`.
The literal form, `raise ValueError([1, 2])`, is correct on both architectures
(the quick test `raise_message_container`), so only the name differs.

The same holds for `flags = [True, False]; raise ValueError(flags)` and for a
tuple or dict held in a name.

## Why

`spelled_out` / `shown_containers.py` renders a container's text at compile
time, from the type inference, so the raise value becomes a string. For a
`print(xs)` the inference knows the elements (`{int}`) and the rewrite succeeds.
For `raise ValueError(xs)` the inference records the elements as
`{int, top}` (`frozenset({'int', 'top'})` for `xs`): an exception's argument is
treated as a value that escapes, so its elements are unknown. `Shown.function`
then returns None, the rewrite declines, and `last_words._words` refuses the
container with `print() of a IdentExpr is refused ...`, which the raise path
swallows (no line, status 1).

## Expected

The last stderr line is CPython's `ValueError: [1, 2]` (and `ValueError: [True,
False]` for the bool list), on both architectures, status 1, stdout as before.

## What was tried and why it was not kept

An emitter loop for the raise line (the x86-64 `print` container stream, sent to
stderr with `dprintf(2, ...)`, the blob address taken from the pushed word, and an
arm64 port of that loop) rendered the literal and nested forms correctly on both
architectures. It was NOT kept: for a name it reads the plan's element kind,
which is `int` for a bool list (the `ValueKinds` list kind has no bool element),
so `flags = [True, False]` printed `ValueError: [1, 0]` on both architectures, a
plausible wrong answer where the honest answer is no line. Any fallback that
renders a container's elements from `ValueKinds` has this gap; the source rewrite
does not, because its inference does know bools.

## Next step

Make the inference treat the argument of an exception constructor in a `raise`
as NOT escaping for its element kinds, so `Shown.function` can name the
elements. The place to look is `formal/true_division.py` (where a call's
arguments become `top`; the `raise` value is walked by `_everything`). Acceptance
check: a `raise ValueError(xs)` for `xs = [1, 2]` and for `xs = [True, False]`
gives CPython's line on both architectures, and `print(xs)` for the same names
is unchanged (`formal/shown_containers.py`'s rewrite still applies).

Only if that inference change cannot be made without breaking the other
escaping uses, fall back to the emitter loop, and then only for elements whose
kind is certain (not bool), refusing a bool list rather than printing its 1s
and 0s.

## Quick test

    python3 tools/memslot.py --gb 8 --label raise-named -- python3 test_formal_word_said.py raise_message_bool_name_container

(That case is not in `test_formal_word_said.py` yet: it fails today, and it is
added with the inference change so the file stays green until then.)
