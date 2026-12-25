# FORMAL: a module dict's computed-key room ignores a call made in a bounded loop

## Goal

A module dict whose computed-key store (`D[i] = i`) is made inside a helper that
is called from a bounded `for` loop still stops at runtime after 256 pairs.
Part 12 made `formal/module_variables.py::note_room` count the trip count of a
loop that lexically encloses the store, but `_walk_loop_trips` resets the
multiplier to 1 at every `FunctionDef` (its "a function is its own scope"
branch), so the loop around the call is lost. This program prints `300` on
CPython and exits 0; the typed first build stops with exit 1:

    D = {}

    def put(i):
        global D
        D[i] = i

    for i in range(300):
        put(i)
    print(len(D))

The same failure occurs when the caller loop lives inside another function
(`def go(): for i in range(300): put(i)`).

## Acceptance

- The program above prints `300` and exits 0 on arm64 and x86_64.
- A review probe on worktree `work-12265` (branch at `82de9aa2f`) measured
  `printed '' (exit 1), want CPython's '300' (exit 0)` on both architectures
  via `test_formal_structs_asked.py::_run`.

## Next step

Decide how room accounts for bounded call loops: either propagate a callee's
computed-store needs to calls inside a bounded range loop (counting the trip
count at the call site and unioning/adding it into the callee's store site), or
reserve enough room from the callers' loop trip counts. Then add a case beside
`module_dict_many_keys` in `test_formal_structs_asked.py` and run it under
`python3 tools/memslot.py --gb 8 --label <name> -- python3 test_formal_structs_asked.py <case>`
on both architectures.
