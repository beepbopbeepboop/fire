# FORMAL: a list kept in a module variable dies with its frame

A list display is laid out in the frame of the function that evaluates it
(`_emit_list`, both backends). Storing it in a module variable stores that
address, and nothing copies the block or refuses:

    G = [0]
    def deep(n):
        global G
        if n > 0:
            return deep(n - 1)
        G = [7, 8, 9]
        return 0
    def clob(n):
        a = [90, 91, 92, 93, 94, 95, 96, 97]
        if n > 0:
            return clob(n - 1) + a[n % 8]
        return a[0]
    deep(3)
    clob(30)
    print(G[0], G[1], G[2])

prints `90 91 92` on arm64 and `91 92 93` on x86_64; CPython prints `7 8 9`.
A program is right as long as no later call reaches that far down the stack,
which is why the smaller ones pass. Refusing the store would refuse those.

A fix gives the block a home that outlives the call: `malloc`, as the boxes of
`formal/number_words.py` are, for a display (or a dict, a comprehension, a
slice) whose value a function stores in a module variable, or in anything that
one reaches. `_emit_heap_list` in `formal/arm64_codegen.py` is not that: it
calls `heap.list_alloc`, which nothing provides.
