# CODEGEN: corpus programs in `strings/` are WRONG or CRASH (str formatting and repr (percent, named format, quotes, containers))

Split from `bugs/mid/GIR_stage5c_none_representation.md`, section E (triage). Not a None
representation problem: the first differing line does not involve `None`.

Reproduce one program: `python3 tools/pydiff.py tools/pydiff_corpus/strings/NAME.py --show`.

| verdict | program | first differing line | CPython | compiled |
|---|---|---|---|---|
| WRONG | `12_percent_repr_float.py` | 15 | `Hi` | `HX` |
| WRONG | `15_str_repr_ints.py` | 11 | `100000000000000000000` | `7766279631452241920` |
| WRONG | `18_repr_string_quotes.py` | 11 | `'\x00'` | `''` |
| WRONG | `19_repr_containers.py` | 9 | `{1: 'one', '1': 1}` | `{'1': 1}` |
| WRONG | `33_int_from_str.py` | 16 | `99999999999999999999` | `7766279631452241919` |

Status: open, re-measured 2026-12-02 (`python3 tools/pydiff.py tools/pydiff_corpus`): 5 programs
in this theme still differ (WRONG 5). Two CRASH rows closed this round:

- `14_str_format_named.py` (CRASH): the runtime `str.format` engine had no INDEXED/ATTRIBUTE
  field support. `{0[0]}` parsed the bracket text as decimal digits ("Replacement index out of
  range"), `{o.real}` had no attribute arm, and a nested spec (`{w:{f}}`) stopped at the inner
  brace. `_fmt_field_value` now resolves `name[key]` (list by index, dict by key) and
  `.real`/`.imag`/`.numerator`/`.denominator`, `_fmt_expand_spec` expands a nested replacement
  before the spec is applied, and `_format_arg_word` passes a list as a kind-'l' box (a dict as
  its registered pointer) so `{0[...]}` can reach the container instead of its `str()` text.
- `20_tuple_repr.py` (WRONG): `type(t).__name__` said `list` for a tuple, and
  `make_pair(0, "") == (0, "")` was False. The `__name__` arm now asks the runtime tuple
  registry for a container-typed name read; `mojo_list_eq` consults a HETEROGENEOUS per-slot
  kinds row in preference to the call site's single element-type code (which is the joined
  `char *` for a tuple mixing an int and a str, so slot 0 compared by strcmp).

The remaining five are the big-int/overflow class (15, 33), NUL-in-string repr (18), the
int-vs-str dict key domain (19), and a `%`-format float rendering bug (12) — each its own
construct, all recorded in the table above.

## 2026-12-02 round: 35 OK -> 36 OK

`12_percent_repr_float` closed: `%c` accepts a ONE-CHARACTER STRING as well as an
integer code, and the string operand was read as an integer, so
`"%c%c" % (72, "i")` printed `Hx` (the pointer's low byte) where CPython prints
`Hi`. A str operand is the character itself; a width applies to it as text, so
the spec's conversion becomes `s`.

Remaining four are the doc's known classes, each with its measured first
difference: `15`, `33` arbitrary-precision integers (only values above 2^63
differ), `18` a NUL inside a C string (`repr('\x00')` truncates), `19` the
int-vs-str dict key DOMAIN (`{1: 'one', '1': 1}` aliases, the two-sided change
`CODEGEN_dict_iteration_yields_key_text.md` describes).

## 2026-12-03: `18` closed — repr of a NUL-containing string LITERAL

`repr("\x00")` printed `''`: a NUL cannot travel in a C string at all, so
every runtime repr read a truncated string. The text is a compile-time
constant, so `_lc_repr` folds exactly that case to CPython's own repr
(`_python_repr_text`: quote choice, backslash/quote/`\n\r\t`, `\xNN` for other
non-printables), with the backslash doubled before `_c_escape` so the interned
C text really contains the six characters `'\x00'` instead of a raw NUL (the
first attempt produced C `'\000'` and printed `'`). Every other literal still
uses the runtime's quoting, which was already exact.

Remaining: `15`/`33` are the arbitrary-precision rows (see
`CODEGEN_arbitrary_precision.md` — `3 ** 40` wraps, `int("9"*30)` wraps), and
`19_repr_containers` is the int-vs-str DICT KEY DOMAIN: the runtime stores
every key as text and canonicalizes a decimal-looking key into its integer
slot (`_canon_int`, `keykind 2`), so `{1: "one", "1": 1}` collapses to one
entry. Making a str key never canonicalize changes `d[5]`/`d["5"]` for the
compiler's own dicts, which is the two-sided change the containers round left
for an owner-level bootstrap check; the codegen would have to pass the key's
domain (an int key is an int slot by construction) rather than let the runtime
guess from the text.


`19_repr_containers`'s int-vs-str key domain was APPROVED by the owner
(2026-12-03) with the explicit "we run the bootstrap after" condition. The
implementation plan is in this doc: the runtime stops canonicalizing a
decimal-looking str key into the integer slot, and the codegen passes the key's
DOMAIN (an int key is an integer slot by construction) through a per-dict
pending-domain marker before the store/get, so `{1: 'one', '1': 1}` keeps two
entries while `d[5]` keeps hitting the integer it stored. Every int-keyed
store/get site (about six) must be converted; a missed site is a silent miss,
which is why it is its own round with a bootstrap run after.


## 2026-12-03 (owner-approved): `19` closed — the int/str key domain

`{1: 'one', '1': 1}` kept collapsing into `{'1': 1}`: every key is stored as
text, and `_dict_find_k` canonicalized ANY canonically-decimal text into the
integer slot (`keykind 2`), so the str key "1" and the int key 1 were one entry.

The runtime now decides the domain from the key's ORIGIN, with no codegen
change: every int key is formatted by `mojo_int_str_transient`, whose blocks
come from the transient pool (`_int_str_block`), and those blocks are recorded;
a str key is a literal/heap string and never one. `_dict_find_k` and
`_dict_set_raw` canonicalize only a key whose text IS a pool block, so
`d[5]` is the integer slot, `d["5"]` is a str slot, both round-trip, and
`{1: 'one', '1': 1}` keeps two entries (strings/19 OK; the whole corpus is
287 OK / 1 WRONG here, `flow/20` needing the checked-arithmetic branch).
`d[5]` and `d["5"]` are now DIFFERENT keys, which is CPython's rule and the
behaviour change the owner approved with a post-landing bootstrap run.
