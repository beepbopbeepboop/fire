# COMPILE: a deeply nested integer power tower in source exhausts the compiler's memory — compile-time integer evaluation has no magnitude bound at any site

Status: open. Measured 2026-12-08 on branch
work/bug-codegen-unmarked-param-bignum-cmp-2, and identically with that
branch's code changes reverse-applied (master's code): a four-line source
kills `fire.py --dump` with a >8 GB memory breach before producing any
`.ci`. Found while verifying the bignum-param marking fix, whose collector
added a second unbounded constant-evaluation site; it is NOT a regression
of that fix — master's fold path exhausts on the same source.

## What was run

```mojo
def f(a):
    return a < 0


def main():
    print(f((((2 ** 1000) ** 1000) ** 1000) ** 1000))
```

    python3 tools/memslot.py --gb 8 --label x -- python3 fire.py --dump <file>

## What was seen

- `memcap: BREACH 9.6 GB > 8.0 GB ceiling ... killing`, well under the time
  limit; exit 125; no `.ci` produced.
- Master's code (fix reverse-applied), stack pinned with
  `faulthandler.dump_traceback_later`: innermost frame
  `eval_const_int` at `mojo/middle/comptime.py:1874` (`_pw = l ** r`),
  reached from `_eval_const_int_fold` (`mojo/backend_gimple/emit_exprs.py:6082`)
  <- `_lower_binary` (`emit_exprs.py:5089`) <- `lower_call_args` — the
  constant FOLD of the call argument, during lowering.
- Branch code (fix applied), same faulthandler recipe: the breach moves
  EARLIER, into the call-site evidence collector — `_pv_const_int` at
  `mojo/backend_gimple/emit_infra.py:6185` (`return _lv ** _rv`) <-
  `_pv_is_bigint_arg` <- `_pv_collect_bigint` <- `collect_param_value_obs`
  <- `gen_module_impl`. The collector runs before lowering, so on the fixed
  tree this shape never reaches the fold site; both sites are live for
  shapes the other does not see (a tower as a bare statement —
  `x = ((2**1000)**1000)**1000)**1000` — folds without ever touching the
  collector; a tower argument to an annotated or imported callee skips the
  collector and folds).

## Why it grows

Every level's exponent is small (1000), so every per-level cap passes —
but nesting COMPOUNDS: 2^1000 bits -> (2^1000)^1000 = 2^1e6 bits (~125 KB)
-> 2^1e9 bits (~125 MB, computed) -> 2^1e12 bits (~125 GB, exhausts).
`eval_const_int` has NO magnitude cap at any level (`**`, `<<`, `*` chains
all unbounded — the fold's int64 FIT check runs only on the computed
value, after the computation); `_pv_const_int` caps each exponent (2048) /
shift (65536 / 1048576) but not the tower HEIGHT, so its docstring claim
that "no intermediate can grow past a few thousand bits however the
expression is nested" was false — corrected to point here in the same
round that filed this doc.

## What was expected

Compile-time evaluation declines rather than exhausting the machine: a
shape past a magnitude policy answers None, which each site already treats
as "no fold / no evidence" and routes to the ordinary lowering (the runtime
bignum producer). What the runtime then does with a genuinely infeasible
value is the program's own semantics — CPython exhausts on this same tower
too — but the COMPILER must not be the process that dies, and must not die
at dump/build time for shapes it could decline.

## Exact next step

1. Pick ONE magnitude policy for compile-time integer evaluation (the tree
   has no existing bound to reuse). Candidate: decline once the candidate
   value exceeds N bits — measure the largest constant the stdlib actually
   folds first, do not guess N; the policy must leave every real stdlib
   shape folding (a declined fold of a legitimate constant is a performance
   and codegen-shape change, not just a safety net).
2. Apply it at EVERY unbounded site through ONE shared helper (CLAUDE.md:
   no parallel implementations): `eval_const_int`'s arithmetic arms
   (`mojo/middle/comptime.py:1862-1875`), `_pv_const_int`
   (`mojo/backend_gimple/emit_infra.py`), and audit `eval_const`'s other
   numeric arms for the same class.
3. Audit the decline path at each site: fold decline must fall through to
   the runtime producer (already the contract for `2 ** -1`, which declines
   to float); collector decline must mean no-evidence (already the contract
   for past-cap shapes). Confirm no caller treats a declined fold as a hard
   error.
4. Regression: the four-line source above as a case asserting the dump
   COMPLETES under `python3 tools/memslot.py --gb 4 --label x --` (a
   RESOURCE kill or a hang fails the case), plus a milder tower whose value
   the runtime CAN compute, asserted exact at build+run.

Found-by note: the bignum-param collector's docstring named this residual
class ("a constant past `_pv_const_int`'s caps") — the per-level caps
exist, the height bound does not; this doc is the height half. The
verification round that found it (the bignum-param marking fix, branch
work/bug-codegen-unmarked-param-bignum-cmp-2, 2026-12-08) recorded the
measurements in that bug's doc Status; the doc was then deleted once its
named quick test passed, per the tree's fixed-bug convention.
