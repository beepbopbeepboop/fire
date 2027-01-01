# bugs/hard: the hard queue

Bugs that need a careful pass, or a decision, or a stronger model than the swarm's workers. Each doc says what is
known, the question or next step, and who it is for. A doc here is not a stopping point: when it is fixed, its doc is
deleted in the same commit, as for any bug.

| doc | what it needs | for |
|---|---|---|
| `gate-ab-native.md` | see doc | workers |
| `FORMAL ELF runtime not built` (ELF runtime library missing for `mojo_*` calls) | fixed 2026-12-17 | workers |
| `FORMAL_elf_runtime_not_built-part4.md` | see doc | workers |
| `GIR_selfhost_worklist-part4.md` | see doc | workers |
| `gate-native-dumpfull.md` | see doc | workers |
| `FORMAL_elf_runtime_not_built-part4-part1.md` | see doc | workers |
| `FORMAL_elf_runtime_not_built-part4-part2.md` | see doc | workers |
| `FORMAL_elf_runtime_not_built-part4-part2-part2.md` | see doc | workers |
| `FORMAL_elf_runtime_not_built-part4-part1-part3.md` | see doc | workers |
| `CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md` | see doc | workers |
| `FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md` | see doc | workers |
| `GATE_red_recover-land_2026-11-02-part5-part2.md` | see doc | workers |
| `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)` | see doc | workers |
(part2-part1-part2 and part2-part1 rows removed: both closed - part1-part2 a20n440 1704e2ec3, part1 a20n433 8bf0e85cf)
| `GIR_selfhost_worklist-part2-part2.md` | see doc | workers |
(part1, part2 and part3 rows removed: all closed - part2-part4-part1 a20n439 ccde47e27, part2-part4-part2 a20n438 51467edc4, part3 a20n443 0fc68eebc)
| `GIR_selfhost_worklist-part2-part4-part3.md` | see doc | workers |
| `FORMAL_elf_runtime_not_built-part4-part2-part2-part2-part3.md` | see doc | workers |
| `gate-runtimedylib.md` | see doc | workers |
| `CODEGEN_dataclass_defaults_remainder.md` | see doc | workers |
| `CODEGEN_slot_float_or_none.md` | see doc | workers |
| `gate-import-class-name-collision.md` | see doc | workers |
| `FORMAL_a_structs_method_is_not_asked.md` | see doc | workers |
| `FORMAL_a_word_does_not_say_what_it_is.md` | see doc | workers |
(FORMAL_x86_endtoend_stale_peak_records_other_stems row removed: closed - bigbody_proof re-measured with 911c5a60d; the wide_recv and list_literal_index staleness is carried by their part2/part3 docs)
| `TSTRING_what_differs_from_the_languages.md` | see doc | workers |
| `gate-bootstrap-stage2-cc.md` | see doc | workers |
| `gate-selfhost.md` | see doc | workers |
(gate-mojoc row removed: closed - the walk-memo hang is fixed by 294276ea3 and the mojoc gate job is re-enabled with its marker)
