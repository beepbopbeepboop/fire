# FORMAL: what a refused Python program's second build does not do

`formal/python_objects.py` compiles a refused `.py` program again with values
that carry their kind, over the runtime in `formal/object_runtime.py`. What it
does not lower leaves the first refusal standing (`_Declined`), or stops the
running program by name.

No program of `tools/pydiff_corpus` needs any of these, which are not lowered
(2026-12-23):

- modules other than `sys` (`stdout`, `stderr`, `maxsize`, `exit`,
  `setrecursionlimit`), `typing`, `dataclasses`, `enum` (`Enum`,
  `IntEnum`, `auto`, `unique`), and those of `formal/python_modules.py` and
  `formal/python_files.py`: `datetime`, `csv`, `io`; of `os` the directories, all
  of `environ` at once and processes; files that are read and written, and `tell`
  and `seek`; `collections.UserDict`; the
  calendar of `time` (`localtime`, `strftime`); `json.dump` and `load`, and
  `cls=` stops; a `namedtuple` whose fields only a run says; a name of `abc` as a
  value and `register`; `random` without a seed or from one that is no integer;
- in `re`: patterns of bytes, `\N{...}`, `re.DEBUG`, a condition on the group it
  is in, and `re.IGNORECASE` for text outside ASCII (each stops by name);
- `async`; inside a function an `Enum`, a dataclass, a class a `case` names and
  `super()` in a class made in a loop; a class of two builtin exceptions with
  attributes or a text of their own, or of two classes that hold a builtin
  (`class C(Counter, OrderedDict)`), which stop by name; a metaclass, a
  subclass of a builtin type, statements in a class body, `__getattr__`,
  `__setattr__`, `__new__`, `__slots__`, `__dict__`, `super` with arguments,
  an attribute set on a function (stops by name);
- a generator expression with two `for`s, `.format` of a string that is no
  literal, `input`, `id`, `vars`, `bytearray`, complex numbers, and `%` of
  bytes;
- names outside ASCII, and encodings other than UTF-8, ASCII and Latin-1.

## Wrong answers that remain

`formal/mixed_kinds.py` finds programs that keep values of several kinds in one
place, which the first build misreads, and they are compiled with object words
first. If this file's gaps refuse such a program, the first build still compiles
it and can print a wrong answer, because the same shape is sometimes right there
and may not be refused. The same holds for a build with proofs and for a `.mojo`
file. A program with imports of its own is made one file first
(`formal/one_source.py`). Closing a gap above closes this for the programs that
need it.

Whether two equal numbers or strings are one object is up to CPython's caches.
`formal/python_identity.py` reads from the source what it can: a copied
variable, equal constants, what an operator makes, the small integers of the
Python that builds. Two equal numbers of other origin (two parameters, two
elements) are not known: a program compiled with object words first takes them
for one object, and one that was refused stops at such an `is`.

What `formal/python_modules.py` has is written in Python, so a wrong argument is
reported in the words of a Python function, later than CPython does where the
original is a class, and the text of the object itself is another one.

## Integers past 64 bits

`formal/object_integers.py` has them, and everything an integer does with them;
the hash and the parts of a range past 64 bits, `sys.set_int_max_str_digits`,
and what `P_num` is still asked of stop by name. The first build has one word
for an integer. It stops by name at an overflow, when the program runs, and it
is the faster of the two, so which one a program gets is decided before
(`formal/wide_integers.py`):

- a constant expression past 64 bits anywhere, or a product or shift under a
  mask of 64 bits, goes to the object words first;
- so does a program that makes such a value within 60,000 steps when it is
  followed from its first statement, over numbers, strings, containers and
  functions of the module. `fact(30)` is found and `fact(10)` is not;
- the rest keep the first build and its stop. That is a value that depends on
  input, on an instance of a class, on an import that is not a file of the
  program, or that comes later than those steps.

Of 3,117 programs (the corpus and what the batches before were tested with)
this moves 20 that do leave the range, and no other.

A build with proofs has only the first way, and a literal past 64 bits still
wraps there (the deleted `FORMAL_a_literal_past_64_bits_wraps.md`).

**The rest, if it is wanted.** The image could hold both programs: the first
one, with its stop replaced by a jump to the second from the start. That is
right only while nothing has left the program, so output would be held back
until the end or until a limit, and a program that has written past it, read
input, or called the system keeps the stop. It costs the size and the build
time of two programs for each one that has unbounded arithmetic. Not begun.

## Memory is never given back

Every block comes from `P_block` and `P_bytes` (`formal/object_runtime.py`) and
one `malloc(8)` in `formal/number_words.py`, and nothing calls `free`. What one
turn of a loop keeps, measured on arm64 with 200000 turns (the peak size, less
that of the same loop with `t = i`):

| in the loop | bytes a turn |
|---|---|
| arithmetic on ints below 2**49 and floats, `f(a, b)`, `x, y = y, x`, a dict's get and store of a key it has | 0 |
| a method call, `s[1]`, `s + "x"` | 16 |
| a guarded block, an int past 2**49 | 32 |
| `for j in range(3)`, `str(i)` | 48 |
| a loop over a list, a lambda | 64 |
| a tuple, a list or a slice of 3, a call with a keyword | 81 |
| `for c in s` of 3 characters | 113 |
| an f-string, a new object of one field | 129-146 |
| a comprehension of 3, `split` into 3, `",".join` of 2 | 161-194 |
| a `sum` of a generator, `sorted`, `raise` and `except` | 225-242 |
| a generator of the program's own, 3 values | 306 |
| a dict display of one key | 452 |

So a loop of 10**7 turns that makes one tuple in each ends at 0.8 GB. Whole
programs: 100000 steps of a 3 body simulation and 500000 counted words 91 MB,
`json` of 20000 records and back (1.3 MB of text) 392 MB, `re` over a log of
5000 lines 414 MB.

**What can free it safely: a collector that marks and sweeps, moves nothing and
reads the stack conservatively.** The other two that were weighed:

- *Counts of references* need a call at every copy and every end of a variable,
  in the text of every program and in every function of the runtime, where one
  that is missed is a use after `free`. They would also cost where nothing is
  allocated today, and leave cycles.
- *A region for each call*, freed when it returns, needs to know what gets out,
  and arguments are kept in lists, dicts, cells and generators everywhere. It
  would not help a loop at the top of a program either.

A collector needs nothing of the program's text. How it would be made:

1. **Blocks.** `P_block` and `P_bytes` take theirs from chunks of 1 MB, aligned
   to that, each for one size (16, 32, 48, 64, 96, 128, 192, 256, 384, 512
   bytes), from a list of the free ones; a larger block has a chunk of its own.
   In front of a chunk: its size, whether its blocks hold words or bytes (those
   of `P_bytes` are never read), and a mark for each block. A table finds the
   chunk of an address by its upper bits, or says that there is none.
2. **What is a pointer.** A word `w` is taken for one if `w`, `w - OBJECT` or
   `w - TEXT` is inside a block, at its beginning or not: the loops over a table
   hold an address in the middle of one. A number that looks like an address
   keeps a block alive, which is harmless, since nothing is ever moved. No list
   of the kinds and their fields has to be right for that.
3. **Where to begin.** The blocks of `P_globals()`, `P_state()` and the table of
   literals and the cells of `number_words`, named in the text the program is
   made of (`_Program.text`); and the stack, from the frame of the collector to
   `pthread_get_stackaddr_np`. A register that a call preserves is on the stack
   or in a `_setjmp` buffer the collector fills first. The buffers of handlers
   are in blocks that `P_state()` reaches and are read like any other: they hold
   what the registers of a frame were when its guarded block was entered.
4. **When.** At a new block, when what was handed out since the last time is
   more than what was alive then, and at least 64 MB. A program that uses less
   never collects, and for the others each byte alive is read at most once for
   each byte handed out.
5. **What a program sees of it.** Nothing: there is no `__del__`, `weakref`,
   `gc` or `id` here, and a hash made from an address stays right. A generator
   left inside a `try` must be reachable from the state, so that `P_finish` still
   reports it; that is the one list to check.

**What it would cost.** One new file of some 300 lines (`formal/object_memory.py`)
in the language of the runtime; the two functions and the names of the roots are
its only hooks. The time is an estimate, nothing of this is built: an allocation
from a list of free blocks is not slower than `malloc`, and reading 100 MB of
live blocks is about 0.1 s, once for each 100 MB handed out, so 5 to 15 % for a
program that keeps that much and makes garbage all the time, and next to nothing
for one that keeps little. Every image in object words changes; no image with a
proof does, because those are never in object words.

**How to test it.** The danger is a block that is freed while something uses it.

- A build option that collects at each 1st, 7th or 100th allocation and fills
  what it frees with a pattern that is no word (`0xdb`). The corpora and every
  test of programs in object words have to print the same under it, on both
  architectures. A root that was missed shows there every time.
- The table above as a test: 10**6 turns of each line stay under 100 MB.
- A list that contains itself, lists in lists 10**6 deep (the marking keeps a
  list of what is left to do, it must not call itself), one block of 1 GB, a value
  that only a register holds across a guarded block, generators dropped half
  way, and closures in cycles.
- In that build: what is marked and what is free add up to the chunks after each
  collection.

Cheap before any of it: the 128 texts of one ASCII character made once, as
`s[i]` and `for c in s` keep 16 bytes for each character read, and the arguments
of a method call, 16 bytes, in the frame of the caller.

## Where each would go

- **Another module.** Its Python goes into `SOURCES` of
  `formal/python_modules.py`, as `formal/python_collections.py` and
  `formal/python_numbers.py` do it, and what has to be a function of the runtime
  into `NATIVE`. A class that has to pass for a builtin holds one (`HELD`,
  `BASE`).
- **What an exception still lacks.** The texts that are not known to be
  CPython's (`P_inexact`) stop a program that asks for one; so do keyword
  arguments, `add_note` and `__cause__` (a cause is
  evaluated and checked, and not kept). A recursion too
  deep crashes as before, so a handler of `RecursionError` is refused, and the
  typed operations' own stop on an overflow cannot be caught.
- **A generator left inside a `try` or `with`.** CPython closes it when the last
  reference goes; nothing here counts references, so such a program stops at
  its end and says so (`P_finish`). A `yield` after an operand it may change is
  refused (`_Lift`), and so is a generator expression with two `for`s.
Each goes with a case in `test_formal_python_objects.py`, both architectures,
and the programs it unlocks in `tools/pydiff_formal_ok.txt`.

## Done when

- `python3 tools/memslot.py --gb 8 --label bytes-splitlines -- python3 test_formal_python_objects.py -v bytes_splitlines` passes (bytes.splitlines lowered in object words). Met 2026-12-25; this doc stays open for the rest of the gap list below, so it is not deleted.

## Status

**2026-12-25 — `math.gamma` and `math.lgamma` are lowered.** `math.gamma(x)`
and `math.lgamma(x)` are exposed as native libm calls (`tgamma`/`lgamma`)
through `formal/python_modules.py` `NATIVE` and `P_math_gamma`/`P_math_lgamma`
in `formal/object_runtime.py`. Poles (non-positive integers, including `-0.0`)
and `gamma(-inf)` raise `ValueError: expected a noninteger or positive
integer, got ...`; overflow raises `OverflowError: math range error`; `inf` and
`nan` propagate. `tgamma`, `lgamma`, and `trunc` (used for lgamma's integer
pole check) are registered in `formal/model/layout.py` `C_DOUBLE_FUNCTIONS` so
the formal compiler accepts the `external_call` return type. The case is
`math_gamma_lgamma` of `test_formal_python_objects.py`, both architectures.

**2026-12-25 — `math.sumprod` is lowered.** `math.sumprod(p, q)` returns the
sum of the pairwise products of `p` and `q`, raising ValueError when the two
are not the same length, and is defined in Python in `SOURCES["math"]` of
`formal/python_modules.py`. The case is `math_sumprod` of
`test_formal_python_objects.py`, both architectures.

**2026-12-25 — `bytes.splitlines()` is lowered.** The object words lower
`bytes.splitlines([keepends])` through `P_bytes_splitlines` in
`formal/object_runtime.py`, called directly for the bytes kind (not through
the latin-string bridge, which would split on unicode line boundaries that
bytes does not). CPython's bytes line boundaries are `\n`, `\r` and `\r\n`
only; `\v`, `\f`, `\x1c`-`\x1e` and `\x85` are not separators for bytes. The
case is `bytes_splitlines` of `test_formal_python_objects.py`, both
architectures.

**2026-12-24 — a slice removed or put into, a step and all, is lowered.**
`del xs[a:b:c]` and `xs[a:b:c] = …` reach `P_delete_slice` and
`P_replace_slice` of `formal/object_runtime.py`, with CPython's answers: the
positions of the slice and the step of it, the ValueError of a size that does
not match an extended slice, the step of zero, the TypeError of a kind that
has no such operation, and the `__delitem__` and `__setitem__` of a class,
which is given the slice itself. The typed path lowers neither a step nor a
removal, so these are the object words' own. A program of several kinds in one
place that needs one of them is no longer refused by them and answered by the
first build, which reads a word of one kind for another's — the wrong answer
of the first section above, closed for the programs that need a slice. The
cases are `slice_removed`, `slice_replaced`, `slice_methods`,
`slice_of_several_kinds` and `slice_stop_0` to `slice_stop_8` of
`test_formal_python_objects.py`, both architectures.

What the typed path itself answered for a `del` of a tuple's or a range's
slice or element was a wrong answer of its own (a tuple's header corrupted,
a range's start/stop/step words overwritten as a list header); the typed
path now refuses a non-list base in `formal/model/values.py::del_refusal`.
The rest of the list above stands.
