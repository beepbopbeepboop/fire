"""Regression/pinning test for AXIOM_CLOSURE — fails if the closure table rots."""
from test_formal_admitted import AXIOM_CLOSURE


def test_axiom_closure_is_pinned_not_stale():
    # Measured 2026-10-05; re-measured 2026-11-06 (sharded library, restored content, step 02).
    # Re-pinned 2026-12-09 to `AXIOM_CLOSURE` in test_formal_admitted.py:
    # Extern 16->26 and ProofLib 324->336 asked/clean after the PEP 750
    # t-string merge (e3a1c653bf) added 22 kernel-checked theorems and no
    # decide site. This file had drifted from the table it pins (8 rows, and
    # no Extern row at all); it is synced so that running it means something.
    # 2026-12-10: X86 175->176 asked/clean with the PEP 750 part-2 merge's
    # `template_new_returns_x86` (a kernel-checked projection, no decide site).
    # 2026-12-14: ProofLibSteps8 6->24 asked, 5->23 reaches (`#print axioms`
    # over the freshly elaborated shard): the 18 `work_step_*_ext_*`
    # extended-register lemmas (rows 86-103), each reaching its own
    # `bv_decide` axioms; closure_only (`cbnz_not_taken`) unchanged.
    # If any module's counts drift, this fails — the table must be
    # re-measured, not widened.
    assert AXIOM_CLOSURE["Contracts"] == (9, 0, 9, 0, 0, 0)
    assert AXIOM_CLOSURE["Extern"] == (28, 1, 27, 0, 0, 0)
    assert AXIOM_CLOSURE["IEEE754"] == (26, 19, 7, 0, 0, 0)
    assert AXIOM_CLOSURE["Peephole"] == (43, 4, 31, 0, 8, 0)
    assert AXIOM_CLOSURE["ProofLib"] == (336, 21, 307, 0, 8, 0)
    assert AXIOM_CLOSURE["Refine"] == (32, 0, 32, 0, 0, 0)
    assert AXIOM_CLOSURE["X86"] == (176, 2, 173, 0, 1, 0)
    assert AXIOM_CLOSURE["work"] == (20, 0, 18, 0, 2, 0)
    assert AXIOM_CLOSURE["Specs"] == (67, 0, 67, 0, 0, 0)
    assert AXIOM_CLOSURE["Scaffold"] == (0, 0, 0, 0, 0, 0)
    assert AXIOM_CLOSURE["ProofLibSteps1"] == (22, 20, 2, 0, 0, 0)
    assert AXIOM_CLOSURE["ProofLibSteps2"] == (11, 9, 0, 0, 2, 0)
    assert AXIOM_CLOSURE["ProofLibSteps3"] == (4, 4, 0, 0, 0, 0)
    assert AXIOM_CLOSURE["ProofLibSteps4"] == (5, 5, 0, 0, 0, 0)
    assert AXIOM_CLOSURE["ProofLibSteps5"] == (4, 4, 0, 0, 0, 0)
    assert AXIOM_CLOSURE["ProofLibSteps6"] == (4, 4, 0, 0, 0, 0)
    assert AXIOM_CLOSURE["ProofLibSteps7"] == (6, 6, 0, 0, 0, 0)
    assert AXIOM_CLOSURE["ProofLibSteps8"] == (24, 23, 0, 0, 1, 0)
    assert AXIOM_CLOSURE["ProofLibSteps"] == (0, 0, 0, 0, 0, 0)
    # Partition check: asked == reaches + clean + text_only + closure_only
    for mod, (asked, reaches, clean, text_only, closure_only, ofrb) in AXIOM_CLOSURE.items():
        assert asked == reaches + clean + text_only + closure_only, \
            f"{mod}: {asked} != {reaches}+{clean}+{text_only}+{closure_only}"
    assert ofrb == 0, "ofReduceBool must be zero everywhere"
