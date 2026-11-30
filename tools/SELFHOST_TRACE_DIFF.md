# Finding the first difference between the Python compiler and a self-hosted binary

The compiler is Python source that is also compiled to C by itself
(`fire.py --dump-full fire.py` -> `fire.ci` -> `stage2/mojo`). The two should
behave identically. When the binary crashes, raises `KeyError`, or emits
different C, the question is always the same: **where does the compiled run
first disagree with the Python run?** Reading code for the cause is slow; a
first-difference log answers it in one run.

## The method

1. Run the same input through both compilers with tracing on.
2. Compare the two streams; the first step that differs is the coordinate.
3. Read the text both sides logged at that step. The cause is whatever
   differs in it, or in the step just before it.
4. Add a log line at a finer spot, rebuild, and repeat until the first
   difference is a single expression. Then fix that expression.

## The tool

    tools/selfhost_trace_diff.py INPUT.py --binary PATH/TO/stage2/mojo

- Runs `python3 fire.py --dump INPUT.py` (reference) and `BINARY --dump
  INPUT.py` (native), each in its own scratch directory so their `--dump`
  artifacts do not collide.
- Sets `MOJO_TRACE=1` (hash stream) and `MOJO_TRACE_TEXT=1` (text sidecar).
- Prints the first step where the hash streams differ, with the text each
  side logged there and `--context N` steps either side.
- Exit status: `0` identical, `1` first divergence found, `2` a run could not
  be started or wrote no trace (so nothing was compared).
- `--keep` keeps the scratch directories (run logs, raw streams).

The binary must be built from a closure that contains the trace hooks. An
older binary writes no trace and the tool says so (exit 2) instead of
reporting a match.

## What is logged

`determinism_trace.note()` advances an iota plus a rolling hash and writes
`<iota> <hash>` to `MOJO_TRACE_FILE`. With `MOJO_TRACE_TEXT=1`,
`determinism_trace.note_text()` also appends `<iota> <text>` to
`MOJO_TRACE_TEXT_FILE`. The hook sites are in
`mojo/backend_gimple/emit_resolve.py` (every emitted value and call result).

Log CONTENT, never addresses: feed `note()` values equal across the two runs
(a string's characters, a length, a tag). An address makes every step differ
and hides the real divergence.

To trace another spot, call `_dtrace.note_text(entropy, text)` there; guard
expensive text with `_dtrace.text_enabled()`.

Pitfalls that make a compiled run differ from Python, and that the log will
surface as a first difference:

- `d.get(k)` returns the shared None box (a non-zero word) for a missing key
  in the compiled binary, so `if not x` / `x is None` misbehave. Use
  `k in d` then `d[k]`.
- A bare subscript or iteration on an untyped word can be lowered as a list
  read. Wrap with `_as_dict` / `_as_list` / `_as_str` where the compiled path
  keeps no static type.
- Module-level `re.finditer` loops must lower to a list (see
  `emit_methods._lower_re_module_call`).

## Bisecting by unit (when the first difference is not obvious)

If the divergence is not at a single hook, narrow to a unit first. Build the
compiler's `.py` modules as separate objects and link a mix: some units from
one build, the rest from the other, then binary-search which unit's swap
changes the result. That narrows the failure to one unit; the trace log then
finds the exact spot inside it. This needs per-module link-mode builds
(`driver.compile_program` link mode) and is not wired into this tool yet.

## Typical session

    # 1. build the self-hosted binary from the current tree
    env PYTHONPATH=. python3 fire.py --dump-full fire.py      # writes fire.ci
    gcc -O0 -fgimple ... -o stage2/mojo -x c fire.ci -x none runtime/*.c ...

    # 2. find the first difference on the failing input
    tools/selfhost_trace_diff.py module_loader.py --binary stage2/mojo

    # 3. add a finer note_text() at the reported spot, rebuild, rerun
