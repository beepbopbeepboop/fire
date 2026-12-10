# FORMAL arm64: census of the extended-register words the model still refuses

Part 4 of bugs/hard/FORMAL_arm64_instruction_coverage.md (see its SPLIT line).
Written to be correct whether or not parts 2 and 3 have landed; if they have,
the census pins the post-part-3 set.

## Goal

The extended-register refusal in `formal/arm64_proof_gen.py::_unmodelled_instruction`
(around line 10780) is honest, but nothing pins WHICH (sf, option) combinations
are refused and what each refusal names. This part writes the census as a test:
for every sf in {0, 1} and option in 0..7 with the extended-register class bits
set, the model either has a step row for it, or `_unmodelled_instruction` names
that word's own sf and option. A word the model refuses under a name that does
not state its sf and option is a failure.

This is the census the doc's Remaining 2 allows as the alternative to modelling.
Modelling the 32-bit (sf=0) forms is NOT in this part; it is a coverage gap to
be re-filed as its own easy doc after this census lands.

## Acceptance

- A test enumerates the 16 (sf, option) combinations of the extended-register
  class (ADD, SUB and SUBS/CMP, with Rd and Rn at small fixed values) and
  checks, for each, that it is either modelled or refused with a message that
  names its sf (32-bit / 64-bit) and its option (UXTB..SXTX).
- The modelled set is exactly what the step table covers: 64-bit option 011
  before parts 2-3, plus the parts' options after them. The test derives the
  expected set from the step table rather than hard-coding it, so a row added
  later without a census update fails.

## Done when

New test `test_formal_call_proof_gen.py::TestRegister31::test_extend_census_names_every_refused_option`
(added by this part). Run with:

    python3 -m pytest -q test_formal_call_proof_gen.py -k extend_census

Pointers: `formal/arm64_proof_gen.py::_unmodelled_instruction`; the `_opts` table
there already has the eight option names; the decode fields are
`sf = word >> 31`, `option = (word >> 13) & 0x7`.
