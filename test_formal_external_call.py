#!/usr/bin/env python3
"""`external_call["sym", RetType](args…)` on the formal backends: build, run,
compare with CPython.

`formal/model.py`'s `external_call` section is the design; this is the test of
it. The construct was the terminal refusal behind the largest single family in
the sweep residue (55 stdlib files, `std/os/env.mojo`) and it was refused by
the multi-index text, which is true of the shape and wrong about the mechanism:
`external_call` is a function-like template whose bracket holds a C symbol and
a declared return type, not a coordinate.

Four things are asserted here, and the fourth is the one that was a live bug:

  1. it lowers, and the image computes what CPython computes for the same
     program — the `setenv`/`getenv`/`unsetenv` round trip of `std/os/env.mojo`
     is transcribed here verbatim in shape, and the expected values come from
     `os.environ` in THIS process rather than from a hand-written table;
  2. the C symbol is reached even when the image declares a Mojo function of
     the same name. `env.mojo` defines `getenv`, `setenv` and `unsetenv` over
     the same three C symbols, so this is the shape the terminal file has and
     not a synthetic one;
  3. every shape that is NOT lowerable is refused, on BOTH architectures, with
     the same words — one text in `formal/model.py`, so the two cannot drift;
  4. the return register is put in the shape the DECLARED type says. See the
     MARSHALLING note below on what that is and is not worth here.

    A `printf` format here never contains `\n`, and that is a property of the
    path rather than a style choice: a string literal reaching a format string
    keeps its backslash (measured — `printf("a\nb\n")` writes `a\nb\n` with
    literal backslashes), while `print` builds its own format and does emit a
    real newline. So a case that wants a line break uses `print`, and one that
    wants an exact byte sequence uses `printf` and a substring match.

    python3 test_formal_external_call.py [-v] [case ...]
"""
import argparse
import os
import platform
import subprocess
import sys
import tempfile
from exec_budget import COMPILE_TIMEOUT_S, BudgetExceeded, run_captured  # per-child budgets

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, "fire.py")
BUILD_TIMEOUT = 120

# The variable the env cases read and write, so a run cannot be confused with
# the developer's own environment or with a parallel worker's.
VAR = "FIRE_TEST_EXTCALL"
ABSENT = "FIRE_TEST_EXTCALL_ABSENT"


# ── (name, source, expected exit status, expected stdout) ────────────────────
#
# Every expected value below is produced by `expected_stdout()`, which asks
# CPython — the same `os.environ` the C library underneath the image reads.
# That is the point: the reference is not a table someone wrote, it is the
# answer the same program has in the language the image is supposed to agree
# with.
CASES = [
    # ── 1. the env.mojo shapes, transcribed ────────────────────────────────
    # `std/os/env.mojo:26-47`, `50-62` and `65-85`, with
    # `as_c_string_slice().unsafe_ptr()` written as the string it evaluates to
    # on this path (a String IS a bare `char *`). Everything else is the
    # source's own text, including the `Int32(1 if overwrite else 0)` and the
    # `_CPointer[UInt8, UntrackedOrigin[mut=False]]` return type.
    ("env_round_trip",
     "def setenv(var name: String, var value: String,\n"
     "           overwrite: Bool = True) -> Bool:\n"
     "    var status = external_call[\"setenv\", Int32](\n"
     "        name,\n"
     "        value,\n"
     "        Int32(1 if overwrite else 0),\n"
     "    )\n"
     "    return status == 0\n"
     "\n"
     "def unsetenv(var name: String) -> Bool:\n"
     "    return external_call[\"unsetenv\", c_int](name) == 0\n"
     "\n"
     "def getenv(var name: String, default: String = \"\") -> String:\n"
     "    var ptr = external_call[\n"
     "        \"getenv\", _CPointer[UInt8, UntrackedOrigin[mut=False]]\n"
     "    ](name)\n"
     "    if not ptr:\n"
     "        return default\n"
     "    return String(unsafe_from_utf8_ptr=ptr)\n"
     "\n"
     "def main() -> Int32:\n"
     f"    if not setenv(\"{VAR}\", \"hello\", True):\n"
     "        return 1\n"
     f"    printf(\"set=%s|\", getenv(\"{VAR}\"))\n"
     f"    printf(\"absent=%s|\", getenv(\"{ABSENT}\", \"fallback\"))\n"
     f"    if not unsetenv(\"{VAR}\"):\n"
     "        return 2\n"
     f"    printf(\"after=%s|\", getenv(\"{VAR}\", \"gone\"))\n"
     "    return 0\n",
     0, "set=hello|absent=fallback|after=gone|"),

    # The two interesting halves of the same file, separated. `setenv` returns
    # the C `int` status and the source asks `status == 0`; `getenv` returns a
    # `char *` and the source asks `if not ptr`. One case cannot tell you which
    # of the two is right if the other is wrong, and the return REGISTER is the
    # same register for both.
    ("env_setenv_status_is_the_c_int",
     "def main() -> Int32:\n"
     "    var ok = external_call[\"setenv\", Int32](\n"
     f"        \"{VAR}\", \"v\", Int32(1)) == 0\n"
     f"    var bad = external_call[\"setenv\", Int32](\n"
     "        \"bad=name\", \"v\", Int32(1)) == 0\n"
     "    _ = external_call[\"unsetenv\", Int32](\"" + VAR + "\")\n"
     "    printf(\"ok=%d bad=%d\", ok, bad)\n"
     "    return 0\n",
     0, "ok=1 bad=0"),

    # `getenv`'s NULL. The declared return type is a POINTER, so the whole
    # register is the answer and no extension is emitted; the case is here
    # because "the source checks the pointer for null" is the one place a wrong
    # width would turn into a dereference of address 0.
    ("env_getenv_null_is_a_null_pointer",
     "def main() -> Int32:\n"
     "    var p = external_call[\"getenv\", Pointer[UInt8]](\"" + ABSENT + "\")\n"
     "    if not p:\n"
     "        print(\"null\")\n"
     "        return 0\n"
     "    print(\"not null\")\n"
     "    return 1\n",
     0, "null"),

    # A NULLABLE POINTER return, which is what `std/os/env.mojo`'s `getenv` and
    # `std/pwd/*.mojo`'s `getpwuid` declare: `OptionalPointer[…]` and
    # `OpaquePointer[…]` are `std/memory/pointer.mojo`'s names for
    # `Optional[Pointer[…]]`, so at a C BOUNDARY the register holds one address
    # and the C ABI says a null pointer IS the absent answer. Both were refused
    # — "this path has no value of that kind to put in the return register" —
    # which is a claim about the WIDTH of a pointer, and false.
    #
    # It is answered by `model.POINTER_TYPE_CTORS`, where all three of these
    # names are now in, and NOT by a table of their own: at a C BOUNDARY the
    # question is only "is the whole register the answer", and every spelling of
    # a pointer says yes. As a value a MOJO function built, an `Optional`'s tag
    # lives a second frame away from its one-word payload, so `if not ptr:` is
    # not answerable from the word and `Some(null)` is not `None` —
    # `bugs/FORMAL_stdlib_optional_needs_a_representation.md`, and the reason
    # reading through one stays refused. That OTHER question has its own table,
    # `model.NULLABLE_POINTER_UNWRAP_ALIASES`, named for it; the two were one
    # name until `“`NULLABLE_POINTER_ALIASES` is defined twice, and the first definition is dead”` was
    # fixed, and the model's `no_module_level_name_is_bound_twice` case below is
    # what keeps them from becoming one name again.
    #
    # **The spelling here is deliberately argument-free, and that is a
    # limitation rather than a style choice.** Every spelling a real source
    # writes for these two aliases carries two or more type arguments
    # (`OptionalPointer[UInt8, ImmUntrackedOrigin]`, `OpaquePointer[mut=False]`),
    # and a multi-parameter generic application is currently refused EARLIER, as
    # a subscript whose index is a tuple — the wall this doc's own deletion left
    # (it was filed as a bug, fixed, and deleted with its fix), and the same wall
    # `env_round_trip` below is sitting on. So
    # this row pins the classification the moment that wall comes down, and until
    # then it is the only spelling of a nullable pointer this path can be asked
    # about at all. It is a real build-and-run row, not a unit test of the model:
    # a misclassification would leave the register holding whatever was in it,
    # which is a plausible non-zero answer rather than a failure.
    ("opaque_pointer_return_is_one_word",
     "def main() -> Int32:\n"
     "    var p = external_call[\"getenv\", OpaquePointer](\"" + ABSENT + "\")\n"
     "    if not p:\n"
     "        print(\"null\")\n"
     "        return 0\n"
     "    print(\"not null\")\n"
     "    return 1\n",
     0, "null"),

    # ── 2. the C symbol is the C symbol, even when the image says otherwise ──

    # `env.mojo` declares Mojo functions called `getenv`, `setenv` and
    # `unsetenv` and calls the C symbols of the same names inside them. Before
    # the extern path was forced, the bare name was found in the image's own
    # function table and the call branched to the MODULE's `getenv` — which
    # takes an `Int` and returns an `Int`, so the call "succeeded" and the
    # program then read an integer where it had asked for a `char *` and
    # segfaulted dereferencing it. Both halves are asserted: the C symbol's
    # answer, and the Mojo function's own answer reached by its own name.
    ("c_symbol_wins_over_a_local_of_the_same_name",
     "def getenv(n: Int) -> Int:\n"
     "    return n * 10\n"
     "\n"
     "def main() -> Int32:\n"
     f"    var p = external_call[\"getenv\", Pointer[UInt8]](\"{ABSENT}\")\n"
     "    if p:\n"
     "        print(\"C getenv said non-null\")\n"
     "        return 1\n"
     "    printf(\"mojo getenv(4)=%d\", getenv(4))\n"
     "    return 0\n",
     0, "mojo getenv(4)=40"),

    # The same name as a STRUCT, which is the other table a bare name is looked
    # up in before the extern path. `external_call["Pointer", …]` is not a thing
    # any source writes, so the honest version of this case is that the local
    # struct must not capture the C symbol either — asserted by putting the
    # extern call and the struct construction in ONE program, which is the
    # only place the two could collide.
    ("c_symbol_wins_over_a_local_struct_of_the_same_name",
     "struct getenv:\n"
     "    a: Int\n"
     "    b: Int\n"
     "\n"
     "def main() -> Int32:\n"
     f"    var p = external_call[\"getenv\", Pointer[UInt8]](\"{ABSENT}\")\n"
     "    var g = getenv()\n"
     "    g.a = 3\n"
     "    g.b = 4\n"
     "    printf(\"ptr_null=%d sum=%d\", 0 - 1 if p else 1, g.a + g.b)\n"
     "    return 0\n",
     0, "ptr_null=1 sum=7"),

    # A TYPE argument that is ITSELF a two-element bracket. `_CPointer[UInt8,
    # UntrackedOrigin[…]]` is the shape `std/os/env.mojo` declares, and it is
    # the shape the name check walks when it sees a `SubscriptExpr` rooted at a
    # bare name — so it was two independent things going wrong at once and only
    # the outer one is this construct: the inner one is a type the module never
    # declares, there is no local by that spelling, and the answer is not that
    # the program has a bug but that the reader has reached the wrong pass.
    # `env_round_trip` above exercises it inside three functions; it is
    # separated here so a regression names itself.
    ("a_nested_bracket_in_the_type_argument_is_not_a_tuple_index",
     "def main() -> Int32:\n"
     "    var p = external_call[\"getenv\",\n"
     "        _CPointer[UInt8, UntrackedOrigin[mut=False]]\n"
     f"    ](\"{ABSENT}\")\n"
     "    printf(\"ptr_null=%d\", 0 - 1 if p else 1)\n"
     "    return 0\n",
     0, "ptr_null=1"),

    # ── 1b. `std/os/env.mojo` AS IT NOW READS ─────────────────────────────
    #
    # The stdlib renamed `_CPointer` to `OptionalPointer` (measured 2026-10-02:
    # `new-modular`'s `std/` spells `_CPointer` nowhere), which is the same type
    # under a name `POINTER_TYPE_CTORS` had never heard of — so the file that
    # `env_round_trip` above transcribes was REFUSED again, with "this path has
    # no value of that kind to put in the return register" about a one-word
    # nullable address. Two facts about this case, and the second is why it is
    # not the same case with a name swapped in:
    #
    #   1. the declared return type establishes the return REGISTER the same
    #      way `_CPointer` did, so `if not ptr:` reads a null pointer and not an
    #      integer — the null half is `env_getenv_null_is_a_null_pointer` again;
    #   2. `ptr.value()` is `Optional.value()`, the UNWRAP, and NOT a load of
    #      the first byte at that address. That is the half which was silently
    #      WRONG before `model.nullable_pointer_unwrap` existed: measured, with
    #      the previous spelling and nothing else changed,
    #      `String(unsafe_from_utf8_ptr=ptr.value())` BUILDS, RUNS and dies of
    #      SIGSEGV (exit 139) — the image builds a `char *` out of the byte 'h'
    #      (104) and address 104 is not mapped. So a case that asserts only the
    #      register shape would pass on the old lowering's first half and miss
    #      the defect entirely; this one reads the string back, so it cannot.
    #
    # The expected value is `os.environ` in THIS process, the same reference
    # `env_round_trip` uses — and the C library the image reads is the one that
    # put it there.
    ("env_round_trip_with_the_optional_pointer_spelling",
     "def setenv(var name: String, var value: String,\n"
     "           overwrite: Bool = True) -> Bool:\n"
     "    var status = external_call[\"setenv\", Int32](\n"
     "        name, value, Int32(1 if overwrite else 0))\n"
     "    return status == 0\n"
     "\n"
     "def unsetenv(var name: String) -> Bool:\n"
     "    return external_call[\"unsetenv\", c_int](name) == 0\n"
     "\n"
     "def getenv(var name: String, default: String = \"\") -> String:\n"
     "    var ptr = external_call[\n"
     "        \"getenv\", OptionalPointer[UInt8, ImmUntrackedOrigin]\n"
     "    ](name)\n"
     "    if not ptr:\n"
     "        return default\n"
     "    return String(unsafe_from_utf8_ptr=ptr.value())\n"
     "\n"
     "def main() -> Int32:\n"
     f"    if not setenv(\"{VAR}\", \"hello\", True):\n"
     "        return 1\n"
     f"    printf(\"set=%s|\", getenv(\"{VAR}\"))\n"
     f"    printf(\"absent=%s|\", getenv(\"{ABSENT}\", \"fallback\"))\n"
     "    if not unsetenv(\"{}\"):\n".format(VAR) +
     "        return 2\n"
     f"    printf(\"after=%s|\", getenv(\"{VAR}\", \"gone\"))\n"
     "    return 0\n",
     0, "set=hello|absent=fallback|after=gone|"),

    # The same round trip with the stdlib's OWN spelling of every argument —
    # `name.as_c_string_span()` rather than the bare `name` the two cases above
    # write, which is what `std/os/env.mojo:41,45,61,76` says. This is a
    # separate assertion and not a variant of the case above, because the
    # conversion is a DIFFERENT construct and it was refused for a different
    # reason: `as_c_string_span()` builds a `CStringSpan`, and the value-method
    # path had no lowering for it ("is a method call on a value, and this
    # backend lowers only append, clear, close, write … and the string
    # methods").
    #
    # The lowering is the IDENTITY and not a guess: on this path a `String` IS
    # its own address (a literal is NUL-terminated, so its address is its
    # length), and `CStringSpan` is a ONE-FIELD struct whose only field is that
    # pointer, whose value IS its field. So the conversion computes nothing, and
    # a `char *` is what the C callee receives — which is the only way this case
    # can pass: a wrong address here is `setenv` storing the variable under some
    # other name and `getenv` reading back a value nobody set.
    ("env_round_trip_with_the_stdlib_spelling_of_every_argument",
     "def setenv(var name: String, var value: String,\n"
     "           overwrite: Bool = True) -> Bool:\n"
     "    var status = external_call[\"setenv\", Int32](\n"
     "        name.as_c_string_span(), value.as_c_string_span(),\n"
     "        Int32(1 if overwrite else 0))\n"
     "    return status == 0\n"
     "\n"
     "def unsetenv(var name: String) -> Bool:\n"
     "    return external_call[\"unsetenv\", c_int](\n"
     "        name.as_c_string_span()) == 0\n"
     "\n"
     "def getenv(var name: String, default: String = \"\") -> String:\n"
     "    var ptr = external_call[\n"
     "        \"getenv\", OptionalPointer[UInt8, ImmUntrackedOrigin]\n"
     "    ](name.as_c_string_span())\n"
     "    if not ptr:\n"
     "        return default\n"
     "    return String(unsafe_from_utf8_ptr=ptr.value())\n"
     "\n"
     "def main() -> Int32:\n"
     f"    if not setenv(\"{VAR}\", \"hello\", True):\n"
     "        return 1\n"
     f"    printf(\"set=%s|\", getenv(\"{VAR}\"))\n"
     f"    printf(\"absent=%s|\", getenv(\"{ABSENT}\", \"fallback\"))\n"
     "    if not unsetenv(\"{}\"):\n".format(VAR) +
     "        return 2\n"
     f"    printf(\"after=%s|\", getenv(\"{VAR}\", \"gone\"))\n"
     "    return 0\n",
     0, "set=hello|absent=fallback|after=gone|"),

    # ── 3. the declared return type, per kind ─────────────────────────────
    # A 64-bit signed integer is the whole register, so nothing is emitted;
    # a signed 32-bit one is the low half, so the register is extended (see
    # MARSHALLING below); a void one returns nothing at all.
    ("return_kind_64_is_the_whole_register",
     "def main() -> Int32:\n"
     "    var n = external_call[\"strlen\", Int64](\"hello\")\n"
     "    printf(\"n=%d\", n)\n"
     "    return 0 if n == 5 else 1\n",
     0, "n=5"),

    ("return_kind_32_signed_is_compared_as_a_word",
     "def main() -> Int32:\n"
     "    var a = external_call[\"strcmp\", Int32](\"a\", \"b\")\n"
     "    var b = external_call[\"strcmp\", Int32](\"b\", \"a\")\n"
     "    var c = external_call[\"strcmp\", Int32](\"x\", \"x\")\n"
     "    if a != 0 - 1 or b != 1 or c != 0:\n"
     "        printf(\"wrong: %d %d %d\", a, b, c)\n"
     "        return 1\n"
     "    printf(\"%d %d %d\", a, b, c)\n"
     "    return 0\n",
     0, "-1 1 0"),

    # A `NoneType` declared return is `void`: the C prototype has nothing in
    # the return register, so no instruction may be emitted for it and the
    # program must simply carry on. `srand` is libSystem's own
    # `void srand(unsigned)` and is here because a void case needs a symbol
    # that LINKS — the runtime's own `KGEN_CompilerRT_*` void entry points, the
    # other void returns in the corpus, are in a dylib this path does not link
    # by default, and a case that failed to link would be testing the linker.
    ("return_kind_void_returns_nothing",
     "def main() -> Int32:\n"
     "    external_call[\"srand\", NoneType](1)\n"
     "    printf(\"survived\")\n"
     "    return 0\n",
     0, "survived"),

    # A one-element bracket is the reference lowering's `void`
    # (`ret_ct = 'void'` when `len(elems) < 2`), so it is answered the same
    # way rather than refused — the compiler that HAS C types accepts it, and
    # disagreeing with it about the language would be the worse defect.
    ("one_element_bracket_is_void",
     "def main() -> Int32:\n"
     "    var n = external_call[\"strlen\"](\"hello\")\n"
     "    printf(\"n=%d\", n)\n"
     "    return 0\n",
     0, "n=5"),

    # ── 4. a call in ARGUMENT and RETURN position, and a variadic target ──
    # The extern path is the one every other extern call uses, so the argument
    # shapes it has to survive are the corpus's. `snprintf` is the interesting
    # one: it is variadic, so the unnamed arguments go in the area rather than
    # in registers, and the source's own `%lld` reaches printf through it. The
    # malloc/free pair around it is the return-into-a-constructor shape, which
    # is `env.mojo`'s `String(unsafe_from_utf8_ptr=…)` in another guise.
    ("variadic_through_the_unnamed_area",
     "def main() -> Int32:\n"
     "    var buf = String(unsafe_from_utf8_ptr=external_call[\n"
     "        \"malloc\", Pointer[UInt8]](64))\n"
     "    var label = StringSlice(unsafe_from_utf8=\"n=\")\n"
     "    var w = external_call[\"snprintf\", Int64](\n"
     "        buf, 64, \"%s%lld\", label, Int64(42))\n"
     "    printf(\"%s|\", buf)\n"
     "    external_call[\"free\", NoneType](buf)\n"
     "    return 0 if w == 4 else 1\n",
     0, "n=42|"),

    # A C IDENTIFIER THAT BEGINS WITH AN UNDERSCORE, and the only observable
    # difference between `_exit` and `exit` is the one this row is about: POSIX
    # `_exit` terminates WITHOUT flushing open streams, and `exit` flushes them.
    # Both link lines here used to bind `exit` for a program that spelled `_exit`
    # -- the classic bind writer (`formal/macho_linker.py`, since removed) dropped one leading underscore
    # before writing the name dyld looks up, on the reading that the name
    # arriving is the assembler's spelling, which is false of every name this
    # pipeline produces (measured: a program calling `os.path.join` binds
    # `['os_path_join_2dbb98', 'printf']`, neither of them underscore-prefixed).
    # So the image flushed, and the row below is the failure: a program that
    # asked to terminate without flushing printed what it had buffered.
    #
    # `printf` before the call, and NOTHING after it, because `main` cannot
    # return: the whole answer is whether the buffered text survives. stdout is
    # a pipe here (the harness captures it), so it is block-buffered and the
    # flush is the only thing that can put the text out.
    ("c_identifier_beginning_with_an_underscore_binds_that_function",
     "def bail(status: Int) -> Int:\n"
     "    _ = external_call[\"_exit\", Int32](Int32(status))\n"
     "    return 0\n"
     "\n"
     "def main(n: Int) -> Int:\n"
     "    printf(\"flushed\")\n"
     "    return bail(3)\n",
     3, ""),
]


# ── the shapes that must be REFUSED, identically on both backends ───────────
#
# `refuse:` is the same contract `test_formal_run.py` uses: the build must fail
# AND the message must contain the needle, on arm64 AND on x86-64. Every one of
# these used to be refused too — by the tuple-index text, which named a
# two-dimensional index that was not there. The needles below are the
# construct-specific sentences, so a case also fails if the message regresses
# to the old misdiagnosis.
REFUSALS = [
    # A template used as a VALUE. The bracket is not a container, so there is
    # nothing to read; before this the name-placement pass answered instead
    # ("`external_call` has no home"), which is true of that pass and useless
    # to a reader holding a file that is not missing a variable.
    ("refuse_value_use",
     "def main(n: Int) -> Int:\n"
     "    var s = external_call[\"strlen\", Int32]\n"
     "    return 0\n",
     "is applied as a value"),

    # A symbol that is not a string literal. This shape IS in the stdlib
    # (`std/sys/info.mojo` binds the name in a `comptime` parameter), and a
    # branch to a symbol read out of a register is a call to wherever that
    # register pointed.
    ("refuse_non_literal_symbol",
     "def main(n: Int) -> Int:\n"
     "    var s = external_call[n, Int32](\"x\")\n"
     "    return 0\n",
     "is not a string literal"),

    # A third bracket element. The reference lowering accepts one
    # (`("name", RetType, *ParamTypes)`) because C's own prototype states the
    # parameter types; this path has no parameter types to marshal with, so
    # taking the first two and dropping the rest would build a call that is not
    # the one the source wrote.
    ("refuse_three_elements",
     "def main(n: Int) -> Int:\n"
     "    var s = external_call[\"sym\", Int32, Int32](\"x\")\n"
     "    return 0\n",
     "applies the external_call template with 3 arguments"),

    # A return type this path has no value kind for. The width of what comes
    # back in the register is what the declaration establishes, and a
    # `Scalar[dtype]` or a `c_double` establishes none: dropping or inventing
    # bits is a number the source never wrote.
    ("refuse_unmodellable_return_type",
     "def main(n: Int) -> Int:\n"
     "    var s = external_call[\"sym\", Scalar[dtype]](x)\n"
     "    return 0\n",
     "has no value of that kind to put in the return register"),

    # The same for a float, which is a real and very common declared return
    # (`c_double` is `Float64`). Named separately because the repair differs
    # from the generic case's: a `double` comes back in another register, which
    # is read only for the functions of `model.C_DOUBLE_FUNCTIONS`.
    ("refuse_float_return_type",
     "def main(n: Int) -> Int:\n"
     "    var s = external_call[\"strtod\", c_double](\"1.5\")\n"
     "    return 0\n",
     "declares its return type as c_double"),
    ("refuse_pow_as_an_integer",
     "def main(n: Int) -> Int:\n"
     "    var s = external_call[\"pow\", Int](2.0, 3.0)\n"
     "    return 0\n",
     "declares its return type as Int"),
    ("refuse_pow_of_an_integer",
     "def main(n: Int) -> Int:\n"
     "    var s = external_call[\"pow\", Float64](2.0, n)\n"
     "    return 0\n",
     "not known to be a Float64"),
    ("refuse_pow_of_one",
     "def main(n: Int) -> Int:\n"
     "    var s = external_call[\"pow\", Float64](2.0)\n"
     "    return 0\n",
     "takes 2 C doubles and this call passes 1"),

    # A multi-element subscript on a VALUE is still refused, and by the SAME
    # shared text as before this construct existed. The control matters: the
    # change taught the reader about `external_call` and must not have taught it
    # to lower tuple indices into a list.
    ("refuse_data_multi_index_still_refused",
     "def main(n: Int) -> Int:\n"
     "    a = [10, 20, 30]\n"
     "    i = 1\n"
     "    j = 2\n"
     "    return a[i, j]\n",
     "is a subscript whose index is a tuple"),

    # A `String` -> `char *` conversion on a receiver this path cannot establish
    # to be a string. The needle is the CONVERSION's sentence and not the
    # pointer-bounded one, which is the distinction: `as_c_string_span()` computes
    # nothing (its answer IS the receiver's address), so a reader told "add it to
    # the string table" would be sent to a table of methods that read the
    # receiver's bytes. And the reason it must stay refused is that the identity
    # is only true of a `char *` — on an integer it hands a C callee the integer.
    ("refuse_a_c_string_conversion_of_a_word",
     "def main(n: Int) -> Int:\n"
     "    var k = 7\n"
     "    var p = external_call[\"strlen\", Int64](\n"
     "        k.as_c_string_span())\n"
     "    printf(\"%d\", p)\n"
     "    return 0\n",
     "converts a string to a `char *`, and its receiver"),
]


# ── MARSHALLING: what the return extension is and is not worth here ─────────
#
# `EXTERN_RETURN_INTS` puts `(bits, signed)` on the declared return, and the
# backends extend the return register to it. It is worth being precise about
# what that buys, because the obvious justification is FALSE on both of these
# ISAs: a narrow register WRITE zero-extends, so the value that arrives is
# `zero_extend(low N bits)` — not "whatever the callee left in the top half".
# What the extension actually does is convert a zero-extended narrow value into
# the SIGN-extended value a signed declared type means, and those are different
# numbers: `zero_extend(0xFFFFFFFF)` is 4294967295 and `sign_extend(0xFFFFFFFF)`
# is -1.
#
# MEASURED on this host: every libSystem symbol reachable from the corpus
# (`strcmp`, `atoi`, `memcmp`, `strcasecmp` were each built both ways) already
# hands back a sign-extended 64-bit word, so the emitted instruction is a no-op
# for all of them TODAY. It is kept anyway, and the reason is the paragraph
# above: a value model may not take its correctness from one libc's internal
# choice about a register the ABI leaves unspecified, and the answer to match is
# the reference lowering's — `emit_exprs.py::_lower_external_call` emits
# `extern int32_t setenv();` and lets C's typed assignment do this conversion.
#
# So `return_kind_32_signed_is_compared_as_a_word` above is a test of the
# VALUE, not of the instruction, and it would pass with the extension removed.
# That is a real limitation of testing through libSystem and it is stated here
# rather than left for the next reader to discover.


def build_formal(src, out, backend=None):
    """`fire.py build --formal --no-prove`, as a (returncode, output) pair."""
    cmd = [sys.executable, FIRE, "build", "--formal", "--no-prove", "-o", out]
    if backend:
        cmd.append(f"--backend={backend}")
    cmd.append(src)
    p = subprocess.run(cmd, capture_output=True, text=True,
                       timeout=BUILD_TIMEOUT, cwd=HERE)
    return p.returncode, (p.stderr or p.stdout or "")


def run_case(name, source, want_exit, want_stdout, tmpdir, verbose):
    src = os.path.join(tmpdir, name + ".mojo")
    with open(src, "w") as f:
        f.write(source)
    out = os.path.join(tmpdir, name)
    rc, text = build_formal(src, out)
    if rc != 0:
        return False, text.strip()[-400:]
    if not os.path.isfile(out):
        return False, "build reported success but wrote no binary"
    run = run_captured([out])
    if run.returncode != want_exit:
        return False, (f"exit status {run.returncode}, expected {want_exit}"
                       + (f"; stdout: {run.stdout.strip()[:120]}"
                          if run.stdout.strip() else ""))
    if want_stdout is not None:
        # `""` means "printed NOTHING", and it cannot be left to the `in` test
        # below: every string contains the empty string, so the one row that
        # needs the assertion most (an `_exit` that must not flush) would pass
        # on a flushed image. Spelled as its own case rather than as a
        # convention on the value, because `""` is otherwise the most natural
        # way to write "I do not care" and this file has rows that mean that.
        if want_stdout == "":
            if run.stdout != "":
                return False, (f"stdout {run.stdout.strip()[:160]!r}, expected "
                               f"nothing at all")
        elif want_stdout not in run.stdout:
            return False, (f"stdout {run.stdout.strip()[:160]!r} does not "
                           f"contain {want_stdout!r}")
    if verbose:
        print(f"      stdout={run.stdout.strip()[:60]!r} exit={run.returncode}")
    return True, ""


# `KGEN_CompilerRT_GetArgV` fills a span of (pointer, byte length) pairs, the
# layout of the `Span[StaticString]` that `std.sys.arg.argv` hands it. The
# bytes go out through write(2), after a flush, so the test reads the pointer
# and the length and nothing else.
GET_ARGV = """\
struct ArgList:
    var data: Int
    var size: Int
    def __init__(out self, data: Int, size: Int):
        self.data = data
        self.size = size

struct Ref:
    var text: Int
    var size: Int
    def __init__(out self, text: Int, size: Int):
        self.text = text
        self.size = size

def main():
    var raw = ArgList(0, 0)
    external_call["KGEN_CompilerRT_GetArgV", NoneType](Pointer(to=raw))
    print(raw.size)
    external_call["fflush", Int](0)
    for i in range(1, raw.size):
        var ref_ = Ref(0, 0)
        external_call["memcpy", Int](Pointer(to=ref_), raw.data + 16 * i, 16)
        external_call["write", Int](1, ref_.text, ref_.size)
        external_call["write", Int](1, "|", 1)
"""

# `pop.aligned_alloc` is the standard library's one allocator. An alignment
# below a pointer's, and a size that is not a multiple of it, are both what
# Darwin's `aligned_alloc` answers NULL for.
ALIGNED_ALLOC = """\
def grab(size: Int, alignment: Int) -> Int:
    var p: Int = __mlir_op.`pop.aligned_alloc`[_type=__mlir_type.index](
        alignment.__mlir_index__(), size.__mlir_index__())
    return p

def give(p: Int):
    __mlir_op.`pop.aligned_free`(p)

def main():
    var bad = 0
    for a in [1, 8, 16, 64, 4096]:
        for n in [0, 1, 3, 100]:
            var p = grab(n, a)
            if p == 0 or p % a != 0:
                bad += 1
            external_call["memset", Int](p, 7, n)
            give(p)
    print(bad)
"""

# The untaken arms name functions nothing defines, so they are compiled by no
# target or the build fails.
GPU_BRANCHES = """\
from std.sys import is_gpu, is_nvidia_gpu

def f(x: Int) -> Int:
    comptime if is_gpu() and x > 0:
        return metal_print(x)
    elif not is_nvidia_gpu():
        return x + 1
    else:
        return metal_print(x)

def main():
    comptime if is_gpu():
        nothing_here()
    print(f(3))
"""

OWN_GPU_PREDICATE = """\
def is_gpu() -> Bool:
    return True

def main():
    comptime if is_gpu():
        print(1)
    else:
        print(2)
"""

# A double goes in a vector register, behind a buffer and a size as well.
PRINTF_FAMILY_DOUBLES = """\
def show(x: Float64):
    var b: UnsafePointer[UInt8] = malloc(64)
    snprintf(b, 64, "%.17g|%d|%.3f", x, 5, x)
    printf("%s\\n", b)
    external_call["sprintf", Int32](b, "%.*g %s", 4, x, "after")
    printf("%s\\n", b)

def main():
    show(0.1)
    show(-2.5)
"""

# The addresses `sscanf` stores through are its unnamed arguments.
SSCANF = """\
def main():
    var p: UnsafePointer[Int] = external_call["malloc", UnsafePointer[Int]](16)
    var n: Int = external_call["sscanf", Int32]("12 -7", "%lld %lld", p, p + 1)
    printf("%d %d %d\\n", n, p[0], p[1])
"""

# The dead arm's call is in a LIBRARY and names an imported template, which has
# no boundary symbol of its own (`std.sys.intrinsics.readfirstlane`'s shape).
GPU_BRANCH_IN_A_LIBRARY = {
    "gpu_lib_tmpl.mojo": """\
def rf[T: AnyType](v: Int) -> Int:
    return v + 100
""",
    "gpu_lib.mojo": """\
from std.sys import is_amd_gpu
from gpu_lib_tmpl import rf

def g(v: Int) -> Int:
    comptime if is_amd_gpu():
        return rf(v)
    return v + 1
""",
    "main": """\
from gpu_lib import g

def main():
    print(g(1))
""",
}

# (name, source, arguments, stdout) -- built and RUN on both architectures.
BOTH_ARCH_CASES = [
    ("compiler_rt_get_argv", GET_ARGV, ["one", "two words", "", "\u00e9"],
     "5\none|two words||\u00e9|"),
    ("compiler_rt_get_argv_no_arguments", GET_ARGV, [], "1\n"),
    ("dialect_aligned_alloc_is_aligned", ALIGNED_ALLOC, [], "0\n"),
    ("gpu_target_branches_are_not_compiled", GPU_BRANCHES, [], "4\n"),
    ("a_files_own_is_gpu_is_its_own", OWN_GPU_PREDICATE, [], "1\n"),
    ("gpu_branch_in_a_library_is_not_asked", GPU_BRANCH_IN_A_LIBRARY, [],
     "2\n"),
    ("printf_family_doubles", PRINTF_FAMILY_DOUBLES, [],
     "0.10000000000000001|5|0.100\n0.1 after\n-2.5|5|-2.500\n-2.5 after\n"),
    ("sscanf_stores_through_its_arguments", SSCANF, [], "2 12 -7\n"),
]


def run_both_arches(name, source, argv, want_stdout, tmpdir, verbose):
    # A dict is a program of several files; its "main" entry is the one built.
    files = source if isinstance(source, dict) else {"main": source}
    src = os.path.join(tmpdir, name + ".mojo")
    for filename, text in files.items():
        with open(src if filename == "main"
                  else os.path.join(tmpdir, filename), "w") as f:
            f.write(text)
    for backend in ("arm64", "x86_64"):
        out = os.path.join(tmpdir, f"{name}.{backend}")
        rc, text = build_formal(src, out, backend=backend)
        if rc != 0:
            return False, f"[{backend}] {text.strip()[-400:]}"
        run = run_captured([out] + argv)
        if run.returncode != 0 or run.stdout != want_stdout:
            return False, (f"[{backend}] exit {run.returncode}, stdout "
                           f"{run.stdout!r}, expected {want_stdout!r}")
    return True, ""


def run_refusal(name, source, needle, tmpdir, verbose):
    src = os.path.join(tmpdir, name + ".mojo")
    with open(src, "w") as f:
        f.write(source)
    for backend in ("arm64", "x86_64"):
        rc, text = build_formal(src, os.path.join(tmpdir, f"{name}.{backend}"),
                                backend=backend)
        if rc == 0:
            return False, (f"--backend={backend} BUILT a construct that has no "
                           f"representation (expected a refusal naming "
                           f"{needle!r}); the binary is the real answer here")
        if needle not in text:
            return False, (f"--backend={backend} refused, but not with the "
                           f"expected words {needle!r}: {text.strip()[-300:]}")
    if verbose:
        print(f"      refused identically on arm64 and x86-64: {needle!r}")
    return True, ""


# ── the VARIADIC calling convention, checked against the platform ────────────
#
# On Apple arm64 a variadic argument is NOT passed in an argument register: the
# caller reserves an area and the i-th unnamed argument goes at offset 8*(i-1)
# from SP as it stands at the call. `formal/model.py`'s `VARIADIC_LIBC` is where
# a callee is recorded as variadic and how many of its arguments are named, and
# `arm64_codegen`'s `_emit_variadic_area` lays the area out from it.
#
# **A table is only as good as its last audit, and being wrong here is the worst
# outcome on this path**: a callee that reads its third argument out of the area
# and is called without one reads `[sp]` — whatever the caller had there — and
# answers from it. No crash, no refusal, a plausible number. Measured, with
# `fcntl` missing from the table: `fcntl(fd, F_SETFD, FD_CLOEXEC)` returned 0
# (success) and changed nothing, and `fcntl(fd, F_GETFL)` reported 192 where
# CPython reports 4. With `asprintf` recorded as having ONE named argument when
# it has two, the emitter wrote the format POINTER into `[sp+0]` — the slot the
# first variadic value is read from — and left the value itself in X2.
#
# So both directions are checked against the platform's own headers, read out of
# clang's preprocessed output rather than out of a second copy of the answer:
#
#   * every symbol this path can reach that the headers declare `...`-variadic is
#     in the table, with the header's named count — the direction that was
#     broken (`fcntl`, `ioctl` absent; `asprintf` wrong);
#   * every entry in the table IS `...`-variadic in those headers, with that
#     count — the direction that catches an entry asserting a convention the
#     callee does not have, which is how the `v*` family came to claim an
#     unnamed area for a function whose last parameter is a `va_list`.
#
# The vocabulary is derived, not written down: `model.FRAME_C_VALUE_CALLS` is
# the model's own list of C entry points this path reaches by bare name, and the
# `external_call["sym", …]` literals are harvested from this repository's Mojo
# and test sources. A new extern call to a variadic callee therefore fails here
# rather than answering from `[sp]`.
HEADERS = """
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/utsname.h>
#include <sys/select.h>
#include <sys/wait.h>
#include <sys/mman.h>
#include <sys/uio.h>
#include <sys/resource.h>
#include <dirent.h>
#include <signal.h>
#include <syslog.h>
#include <err.h>
"""


def _header_variadic_map():
    """`({symbol: named counts}, {every declared symbol})`, or None.

    Read out of `clang -E`, so both answers are the platform's and not a second
    copy of the table's own. The second set is what makes the "is this entry
    even variadic" direction checkable at all: the first map holds only the
    symbols with a `...`, so absence from it is ambiguous between "not variadic"
    and "not in these headers", and only the full set tells the two apart.

    Returns None when clang is not available, which the caller turns into a
    FAILURE naming the reason rather than a silent pass: a skipped check of the
    one table whose wrong entries are silent wrong answers is the failure mode
    this file exists to prevent.
    """
    import re
    import shutil
    import tempfile
    clang = shutil.which("clang")
    if clang is None:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "hdr.c")
        with open(src, "w") as f:
            f.write(HEADERS)
        r = subprocess.run([clang, "-E", "-P", src], capture_output=True,
                           text=True, timeout=COMPILE_TIMEOUT_S)
        if r.returncode != 0:
            return None
        text = r.stdout
    # A declaration wraps over lines, so the whitespace is collapsed before the
    # declarator is matched; a parameter list containing `...` is the fact.
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"\s+", " ", text)
    variadic, declared = {}, set()
    for m in re.finditer(r"([A-Za-z_][A-Za-z_0-9]*)\s*\(([^(){}]*)\)", text):
        name, params = m.group(1), m.group(2)
        declared.add(name)
        if "..." not in params:
            continue
        named = [x.strip() for x in params.split("...")[0].split(",")
                 if x.strip() and x.strip() != "void"]
        if named:
            variadic.setdefault(name, set()).add(len(named))
    return variadic, declared


def _reachable_c_symbols():
    """Every C symbol this repository can call, harvested rather than listed.

    Two sources and no third: `model.FRAME_C_VALUE_CALLS`, which is the model's
    own answer to "is this name a C library entry point this path reaches", and
    the `external_call["sym", …]` literals in this repository's own sources,
    which is where a new C call is written. Both are read, not maintained here,
    so this cannot fall behind the code it is checking.
    """
    import glob
    import re
    import formal.model as M
    names = set(M.FRAME_C_VALUE_CALLS) | set(M.VARIADIC_LIBC)
    literal = re.compile(r'external_call\["([A-Za-z_][A-Za-z_0-9]*)"')
    paths = glob.glob(os.path.join(HERE, "formal", "**", "*.mojo"),
                      recursive=True)
    paths += glob.glob(os.path.join(HERE, "test_formal_*.py"))
    paths += glob.glob(os.path.join(HERE, "formal", "**", "*.py"),
                       recursive=True)
    for p in paths:
        try:
            with open(p, errors="replace") as f:
                names.update(literal.findall(f.read()))
        except OSError:
            continue
    return names


# ── the model reader, without a build ──────────────────────────────────────
#
# `external_call_spec` is a decision three call sites and two architectures
# read, so its cases are worth holding without paying a build each. These parse
# a source string the same way the backends do, so a change in the parser that
# reshapes the bracket shows up here rather than as a mysterious None.
def _module_level_names_bound_twice(path):
    """`["NAME (lines 1, 2)", …]` — every module-level name `path` binds twice.

    An `ast` walk of the module's own top level, counting assignments, `def`s
    and `class`es. It reads the SOURCE rather than the imported module on
    purpose: the whole failure is that the SECOND binding is what every reader
    gets, so asking the imported module "what is this name" cannot see it —
    `getattr` returns one value however many times it was assigned.
    """
    import ast
    import collections
    lines = collections.defaultdict(list)
    with open(path) as f:
        tree = ast.parse(f.read(), path)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            lines[node.name].append(node.lineno)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    lines[t.id].append(node.lineno)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target,
                                                           ast.Name):
            lines[node.target.id].append(node.lineno)
    return [f"{name} (lines {', '.join(str(n) for n in sorted(where))})"
            for name, where in sorted(lines.items()) if len(where) > 1]


def model_cases():
    """`[(name, actual, expected)]` for the shared reader.

    Deliberately not raising on a mismatch: the runner compares and reports, so
    one wrong expectation prints what it got instead of aborting the suite.
    """
    import fire_compiler as F
    import formal.build as B
    import formal.model as M

    def spec(src):
        stmts = B.parse_module(src, "<model_cases>")
        for fn in B._extract_functions(stmts):
            for node in M.iter_nodes(fn.body):
                if isinstance(node, F.CallExpr) \
                        and M.is_external_call_template(node.func):
                    return M.external_call_spec(node.func)
        return None

    def why(src):
        got = spec(src)
        return None if got is None else got[2]

    def deref_shape(src):
        """`dereference_lowering`'s SHAPE for the `.value()` in `src`, or None.

        The shape and not the width, because the two answers this needs to tell
        apart are `load` and `identity` — a nullable pointer's `value()` is
        `Optional.value()` (the unwrap, and the receiver IS the pointer) and a
        plain pointer's is a load at the pointee's width. Both put a word in the
        same register, so only the shape says which program was lowered.
        """
        stmts = B.parse_module(src, "<model_cases>")
        for fn in B._extract_functions(stmts):
            for node in M.iter_nodes(fn.body):
                if isinstance(node, F.CallExpr) \
                        and isinstance(node.func, F.MemberExpr) \
                        and node.func.member in M.DEREFERENCE_TRY_NAMES:
                    how, _why = M.dereference_lowering(fn, node.func.obj, {},
                                                       {}, {})
                    return None if how is None else how[0]
        return None

    def result_value_kind(src):
        """`external_call_result_value_kind` for the call in `src`, or None.

        A DIFFERENT question from `spec`'s return kind: what the word HOLDS
        rather than what the register means. `EXTERN_RETURN_WORD` is a 64-bit
        integer and a pointer alike, so the value kind cannot be read off it —
        which is why `var ptr = external_call["getenv", _CPointer[UInt8, …]]`
        used to bind `ptr` to the "a word is an integer" default and refuse
        `String(unsafe_from_utf8_ptr=ptr)`.
        """
        stmts = B.parse_module(src, "<model_cases>")
        for fn in B._extract_functions(stmts):
            for node in M.iter_nodes(fn.body):
                if isinstance(node, F.CallExpr) \
                        and M.is_external_call_template(node.func):
                    return M.external_call_result_value_kind(node)
        return None

    def annotation_base_name_of(text):
        return M.annotation_base_name(text)

    out = []
    # The corpus's own three shapes, with the return type each one declares.
    out.append(("spec_setenv_int32",
                spec('def f(s):\n    return external_call["setenv", Int32]'
                     '(s, s, s)\n'),
                ("setenv", (32, True), None)))
    out.append(("spec_getenv_pointer",
                spec('def f(s):\n    return external_call["getenv", '
                     '_CPointer[UInt8, UntrackedOrigin[mut=False]]](s)\n'),
                ("getenv", M.EXTERN_RETURN_WORD, None)))
    # …and the VALUE kind of the same call, which is the question the
    # `env_round_trip` regression was about: a byte-pointer return is
    # POINTER_KIND (string-shaped, with a NULL-test truthiness), a wider pointee
    # and an integer both answer None — the conservative direction that leaves
    # the `_value_kind` default exactly where it was — and a declared String is
    # STR_KIND. Asserted here rather than only through a build-and-run row so a
    # regression names the table instead of a SIGSEGV in an unrelated case.
    out.append(("result_value_kind_getenv_is_a_char_pointer",
                result_value_kind(
                    'def f(s):\n    return external_call["getenv", '
                    '_CPointer[UInt8, UntrackedOrigin[mut=False]]](s)\n'),
                M.POINTER_KIND))
    out.append(("result_value_kind_int_is_none",
                result_value_kind(
                    'def f(n):\n    return external_call["strlen", Int64](n)\n'),
                None))
    out.append(("result_value_kind_wide_pointee_is_none",
                result_value_kind(
                    'def f(s):\n    return external_call["sym", '
                    'Pointer[Int32]](s)\n'),
                None))
    out.append(("result_value_kind_declared_string_is_str",
                result_value_kind(
                    'def f(s):\n    return external_call["sym", String](s)\n'),
                M.STR_KIND))
    # A declared `void *` is an OPAQUE HANDLE, and it is a DIFFERENT kind from a
    # `char *` on purpose: the two are one word alike, and the operations are
    # not alike — a `void *` may be NULL-tested, stored and passed back to C, and
    # may NOT be printed, indexed or measured (`cfg.py`'s OPAQUE_HANDLE_KIND
    # comment carries that table). This is what let `_ctype_is_word` admit a
    # `void *` RETURN (2026-11-30, the sqlite3 handle): the admission is safe
    # only because the value model can tell the two pointer kinds apart, so both
    # spellings the type reader accepts are pinned here. `None`/`NoneType` is
    # how Mojo writes the pointee of a `void *` (there is no `void` type), which
    # is why the bare spelling is accepted beside the `Pointer[...]` one.
    out.append(("result_value_kind_void_pointer_is_an_opaque_handle",
                result_value_kind(
                    'def f(s):\n    return external_call["sqlite3_open", '
                    'Pointer[NoneType]](s)\n'),
                M.OPAQUE_HANDLE_KIND))
    # …and the BARE `NoneType` spelling is the VOID return, NOT a handle: it is
    # how `external_call` says the callee returns nothing, and reading it as an
    # OPAQUE HANDLE (or as a word, in `external_call_return_kind`) claims a
    # return register value the callee never wrote. That regression is
    # `spec_void`'s, one row per function so neither can come back alone.
    out.append(("result_value_kind_bare_none_type_is_not_a_handle",
                result_value_kind(
                    'def f(s):\n    return external_call["abort", '
                    'NoneType](s)\n'),
                None))
    out.append(("return_kind_void_pointer_is_a_word",
                M.external_call_return_kind("void *"),
                M.EXTERN_RETURN_WORD))
    out.append(("return_kind_bare_none_type_is_still_void",
                M.external_call_return_kind("NoneType"),
                M.EXTERN_RETURN_VOID))
    out.append(("opaque_handle_kind_is_not_a_pointer_kind",
                M.is_opaque_handle_kind(M.POINTER_KIND)
                or M.is_opaque_handle_kind(M.INT_KIND),
                False))
    # THE SAME C FUNCTION, SPELLED THE WAY `std/os/env.mojo:78` SPELLS IT NOW
    # (measured 2026-10-02: `_CPointer` appears nowhere in `new-modular`'s
    # `std/`), and the alias family around it.  Each of those names is
    # `= Pointer[…]` or `= Optional[Pointer[…]]` in `memory/pointer.mojo:133-211`
    # and is a `comptime` type ALIAS this path reads by NAME rather than
    # resolving — a declared return type is a type EXPRESSION and the alias is a
    # module-level `comptime` binding, so the name is the whole of the evidence.
    # `getenv` returns `char *`, which is one word with 0 meaning None (the same
    # answer `_CPointer` already gave for it), and `env.mojo`'s own `if not ptr:`
    # is what reads it; `external_call_return_kind`'s own docstring says a
    # pointer "is an address, so `word`, and it needs no pointee", so the return
    # register is the address in every case.
    for spelling in ("OptionalPointer[UInt8, ImmUntrackedOrigin]",
                     "MutPointer[UInt8, MutUntrackedOrigin]",
                     "ImmPointer[UInt8, ImmUntrackedOrigin]",
                     "OpaquePointer[MutUntrackedOrigin]"):
        out.append((f"return_kind_{annotation_base_name_of(spelling)}_is_a_word",
                    M.external_call_return_kind(spelling),
                    M.EXTERN_RETURN_WORD))
    out.append(("spec_getenv_optional_pointer",
                spec('def f(s):\n    return external_call["getenv", '
                     'OptionalPointer[UInt8, ImmUntrackedOrigin]](s)\n'),
                ("getenv", M.EXTERN_RETURN_WORD, None)))
    # …and the LOAD half, which would be a WRONG ANSWER rather than a refusal if
    # the alias's parameter order were read wrongly: the `//` in the alias
    # declaration separates the keyword-only `mut` from the positional `T`, so
    # the pointee is the first POSITIONAL type argument.  The four call sites in
    # the tree agree, and the second and third spellings are
    # `std/memory/memory.mojo:477` and `std/pwd/_linux.mojo:48`.
    out.append(("optional_pointer_pointee_is_the_first_positional_arg",
                M.pointee_args("OptionalPointer[UInt8, ImmUntrackedOrigin]"),
                ["UInt8", "ImmUntrackedOrigin"]))
    out.append(("optional_pointer_keyword_mut_is_not_the_pointee",
                M.pointee_args("OptionalPointer[mut=True, NoneType, "
                               "MutAnyOrigin]"),
                ["NoneType", "MutAnyOrigin"]))
    out.append(("spec_void",
                spec('def f():\n    external_call["abort", NoneType]()\n'),
                ("abort", M.EXTERN_RETURN_VOID, None)))
    out.append(("spec_one_element_is_void",
                spec('def f():\n    external_call["abort"]()\n'),
                ("abort", M.EXTERN_RETURN_VOID, None)))
    # The C aliases `std/ffi` declares, read by name because a declared return
    # type is a type EXPRESSION and the alias is a module-level comptime
    # binding this path does not resolve to its target.
    out.append(("spec_c_int_is_32_signed",
                spec('def f(s):\n    return external_call["unsetenv", c_int](s)\n'),
                ("unsetenv", (32, True), None)))
    out.append(("spec_c_ssize_t_is_64",
                spec('def f():\n    return external_call["write", c_ssize_t]'
                     '(1, 1, 1)\n'),
                ("write", (64, True), None)))
    # The refusals, as a truthiness: each is "some sentence", and which
    # sentence is pinned by the `refuse:` builds above rather than by a string
    # that would have to be kept in two places.
    out.append(("spec_float_is_refused",
                bool(why('def f(s):\n'
                         '    return external_call["strtod", c_double](s)\n')),
                True))
    out.append(("spec_three_elements_refused",
                bool(why('def f(s):\n'
                         '    return external_call["sym", Int32, Int32](s)\n')),
                True))
    out.append(("spec_non_literal_symbol_refused",
                bool(why('def f(n):\n'
                         '    return external_call[n, Int32]("s")\n')),
                True))
    out.append(("not_a_template", spec('def f(a):\n    return a[1, 2]\n'), None))
    # The one entry `EXTERN_RETURN_INTS` and `POINTEE_WIDTHS` disagree about,
    # and the reason they are two tables: a declared `Int` is Mojo's Int64,
    # while a LOAD of an `Int` pointee is C's four-byte `int`.
    out.append(("return_kind_int_is_64_not_4",
                M.external_call_return_kind("Int"), (64, True)))
    out.append(("return_kind_pointer_is_a_word",
                M.external_call_return_kind("UnsafePointer[Int8, mut=False]"),
                M.EXTERN_RETURN_WORD))
    out.append(("return_kind_unknown_is_none",
                M.external_call_return_kind("Some[Thing]"), None))
    # The `value()` half, which is a DIFFERENT question from the return register
    # and the one that was silently wrong: a nullable pointer's `.value()` is
    # `Optional.value()` — the unwrap, so the receiver IS the pointer — while a
    # plain pointer's is a load at the pointee's width. Same spelling, same
    # register, two different programs.
    out.append(("value_on_a_nullable_pointer_is_the_unwrap",
                deref_shape('def f(s):\n'
                            '    var p = external_call["getenv", '
                            'OptionalPointer[UInt8, ImmUntrackedOrigin]](s)\n'
                            '    return p.value()\n'),
                "identity"))
    out.append(("value_on_a_plain_pointer_is_a_load",
                deref_shape('def f(s):\n'
                            '    var p = external_call["getenv", '
                            'Pointer[UInt8]](s)\n'
                            '    return p.value()\n'),
                "load"))
    # The two questions the nullable aliases answer, asserted SEPARATELY, which
    # is what the fix that split them was: the return register is one word for
    # every spelling of a nullable pointer (the C ABI's own answer — a null
    # pointer IS the absent answer, there is no tag in a second register), and
    # `.value()` on one of them is the UNWRAP rather than a load of its first
    # byte. One name answered both before
    # (`“`NULLABLE_POINTER_ALIASES` is defined twice, and the first definition is dead”`), so the two
    # tables had to be read together and the dead first one won.
    out.append(("nullable_alias_is_one_word_at_a_c_boundary",
                [M.external_call_return_kind(spelling)
                 for spelling in ("OptionalPointer[UInt8, ImmUntrackedOrigin]",
                                  "OpaquePointer[MutUntrackedOrigin]",
                                  "_CPointer[UInt8, ImmUntrackedOrigin]")],
                [M.EXTERN_RETURN_WORD] * 3))
    out.append(("every_nullable_unwrap_alias_is_a_pointer_spelling",
                sorted(n for n in M.NULLABLE_POINTER_UNWRAP_ALIASES
                       if n not in M.POINTER_TYPE_CTORS),
                []))
    out.append(("the_two_nullable_tables_are_named_for_their_question",
                (hasattr(M, "NULLABLE_POINTER_ALIASES"),
                 M.NULLABLE_POINTER_UNWRAP_ALIASES),
                (False, ("OptionalPointer", "_CPointer"))))
    # The general form of the same defect, over the model source itself. A
    # module-level name bound twice is a SILENT shadowing: the first definition
    # is unreachable, the second answers, and a reader who edits the first gets
    # a green run and no behaviour change. Two instances were here when this
    # case was written — `NULLABLE_POINTER_ALIASES` (the one this file's
    # `external_call_return_kind` cases above are about) and
    # `function_value_refusal`, which had two different sentences for one
    # refusal and spoke the second. Both are gone.
    #
    # All THREE files, and the other two joined the list when the instances in
    # them were deleted rather than when this case was written:
    # `formal/imports.py`'s `HOST_MODULES` was bound twice with the second
    # binding one term wider, which read as "`HOST_ADMITTED` is deliberately
    # OUTSIDE the set" — the opposite of what the file says — and
    # `formal/build.py`'s `_expr_spelling` was an alias over a second local
    # implementation that shadowed it. So this case reads every file the doc
    # named, and the comment above it no longer has to say it reads one.
    # `formal/model.py` is the package `formal/model/` now, so the model arm
    # reads every file in it: a name bound twice in any of them is the same
    # silent shadowing, in whichever file it happens to live.
    _model_dir = os.path.join(HERE, "formal", "model")
    _model_files = [os.path.join(_model_dir, f)
                    for f in sorted(os.listdir(_model_dir)) if f.endswith(".py")]
    for _path in _model_files + [os.path.join(HERE, "formal", "build.py"),
                                 os.path.join(HERE, "formal", "imports.py")]:
        _stem = os.path.basename(_path)[:-3]
        if os.path.dirname(_path) == _model_dir:
            _stem = "model_" + ("package" if _stem == "__init__" else _stem)
        out.append((f"no_module_level_name_is_bound_twice_in_{_stem}",
                    _module_level_names_bound_twice(_path), []))
    # The variadic calling convention, in BOTH directions, against the platform's
    # own headers. See the section comment above for why this is here and what
    # each direction is protecting against; the short version is that a missing
    # entry and a wrong entry are both a plausible wrong ANSWER, never a
    # refusal, because the callee reads `[sp]`.
    variadic, declared = _header_variadic_map() or (None, None)
    if variadic is None:
        no_clang = ("no clang on PATH: the variadic table cannot be checked "
                    "against the platform's headers, and an unchecked table is "
                    "the exact failure this case exists for")
        out.append(("variadic_table_matches_the_platform_headers",
                    no_clang, no_clang))
        out.append(("variadic_table_covers_every_reachable_callee",
                    no_clang, no_clang))
    else:
        # Direction 1: every entry IS a `...`-variadic callee, and says the
        # right number of named arguments. `asprintf` was the wrong count (1 for
        # 2) and the five `v*` entries were not variadic at all — both are in
        # this direction, and both were silent wrong answers at a call site.
        wrong = sorted(
            f"{name}: the table says {M.VARIADIC_LIBC[name]} named, the "
            f"headers say {sorted(variadic[name])}"
            for name in sorted(set(M.VARIADIC_LIBC) & set(variadic))
            if variadic[name] != {M.VARIADIC_LIBC[name]})
        wrong += sorted(
            f"{name}: the table claims a variadic tail and the headers "
            f"declare no `...` for it"
            for name in sorted(set(M.VARIADIC_LIBC) - set(variadic))
            if name in declared)
        out.append(("variadic_table_matches_the_platform_headers",
                    wrong, []))
        # Direction 2: every C symbol this path can reach that the platform
        # declares variadic is IN the table. `fcntl` and `ioctl` were both
        # missing, and both are names `FRAME_C_VALUE_CALLS` already listed as
        # reachable — so the vocabulary was not the hard part and the table was
        # the only thing that was out of date.
        uncovered = sorted(
            f"{name} ({sorted(variadic[name])} named, per the headers)"
            for name in sorted(_reachable_c_symbols())
            if name in variadic and name not in M.VARIADIC_LIBC)
        out.append(("variadic_table_covers_every_reachable_callee",
                    uncovered, []))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("cases", nargs="*", help="subset of case names")
    args = ap.parse_args()

    if platform.machine() not in ("arm64", "aarch64"):
        print(f"SKIP: the arm64 formal image only runs on an arm64 host, "
              f"this is {platform.machine()}")
        return 0

    model = model_cases()
    passed = failed = 0
    everything = ([(c[0], "run") for c in CASES]
                  + [(c[0], "refuse") for c in REFUSALS]
                  + [(c[0], "both") for c in BOTH_ARCH_CASES]
                  + [(name, "model") for name, _a, _e in model])
    known = {c[0] for c in everything}
    selected = [c for c in everything if not args.cases or c[0] in args.cases]
    if args.cases and len(selected) != len(args.cases):
        missing = set(args.cases) - known
        if missing:
            print(f"ERROR: unknown case(s): {sorted(missing)}", file=sys.stderr)
            return 2

    with tempfile.TemporaryDirectory() as tmpdir:
        for name, kind in selected:
            try:
                if kind == "model":
                    actual, expected = next((a, e) for n, a, e in model
                                            if n == name)
                    ok = actual == expected
                    detail = "" if ok else f"got {actual!r}, expected {expected!r}"
                elif kind == "both":
                    case = next(c for c in BOTH_ARCH_CASES if c[0] == name)
                    ok, detail = run_both_arches(*case, tmpdir, args.verbose)
                elif kind == "refuse":
                    src, needle = next((c[1], c[2]) for c in REFUSALS
                                       if c[0] == name)
                    ok, detail = run_refusal(name, src, needle, tmpdir,
                                             args.verbose)
                else:
                    source, want_exit, want_stdout = next(
                        (c[1], c[2], c[3]) for c in CASES if c[0] == name)
                    ok, detail = run_case(name, source, want_exit, want_stdout,
                                          tmpdir, args.verbose)
            except (subprocess.TimeoutExpired, BudgetExceeded):
                ok, detail = False, "timed out"
            except Exception as e:      # unexpected: report, do not mask
                ok, detail = False, f"{type(e).__name__}: {e}"
                if args.verbose:
                    import traceback
                    traceback.print_exc()
            if ok:
                passed += 1
                print(f"  PASS  {name}")
            else:
                failed += 1
                print(f"  FAIL  {name}: {detail}")

    print(f"\nexternal_call: PASS={passed} FAIL={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
