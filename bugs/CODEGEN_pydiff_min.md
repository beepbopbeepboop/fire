# CODEGEN: corpus programs in `min/` are WRONG or CRASH (min/max with arguments)

Split from `bugs/mid/GIR_stage5c_none_representation.md`, section E (triage). Not a None
representation problem: the first differing line does not involve `None`.

Reproduce one program: `python3 tools/pydiff.py tools/pydiff_corpus/min/NAME.py --show`.

| verdict | program | first differing line | CPython | compiled |
|---|---|---|---|---|
| WRONG | `minmax_args.py` | 6 | `2.5` | `2` |

Status: open. Next step: for each program, find the first differing construct, and
group the programs by that construct before writing a fix (one fix often covers several rows).
