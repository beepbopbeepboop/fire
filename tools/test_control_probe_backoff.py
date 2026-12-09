#!/usr/bin/env python3
"""The daily-free-tier probe cadences: flat 12 h by default, exponential ONLY where a slot
configures probe_backoff (nemotron-ultra's 20 s doubling to a 12 h cap — the owner's, and for now
its alone).

    python3 tools/test_control_probe_backoff.py

A banned daily free tier is asked again on its slot's cadence — the FLAT PROBE_EVERY_S (one word,
twice a day) for every daily tier, except a slot configuring `"probe_backoff": {"base_s", "cap_s"}`,
which retries exponentially: base_s after a refusal, doubling per refusal, capped at cap_s. A tier
whose limit is a burst is ridden out in a minute and keeps working; a spent daily quota converges to
the flat cadence's pace by itself. The probe is injected, so no network and no CLI: the ledger is a
temp file under CONTROL_CTL_DIR and the pool is a fixture."""
import json, os, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import control as C


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    return cond


T0 = 1000000.0
MODEL = "test/backoff-free:free"      # the slot WITH probe_backoff (nemotron's shape)
LEGACY = "test/flat-free:free"        # a daily tier WITHOUT it — the flat cadence stays


class Env:
    def __init__(self, tmp):
        self.ctl = os.path.join(tmp, "ctl")
        os.makedirs(self.ctl, exist_ok=True)
        self.ledger_path = os.path.join(self.ctl, C.LEDGER)
        os.environ["CONTROL_CTL_DIR"] = self.ctl
        self.pool = {"slots": [
            {"name": "daily", "model": MODEL, "count": 1, "kind": "opencode",
             "recover_hours": 24, "class": "easy",
             "probe_backoff": {"base_s": 20, "cap_s": 43200},
             "replenish": {"tz": "UTC", "at": "00:00", "margin_min": 1}},
            {"name": "flat-daily", "model": LEGACY, "count": 1, "kind": "opencode",
             "recover_hours": 24, "class": "easy",
             "replenish": {"tz": "UTC", "at": "00:00", "margin_min": 1}},
            {"name": "plain", "model": "test/plain-model", "count": 1, "kind": "opencode",
             "recover_hours": 2, "class": "easy"},
        ]}
        real = C.load_pool
        C.load_pool = lambda: self.pool
        self._real = real

    def ledger(self):
        return json.load(open(self.ledger_path)) if os.path.exists(self.ledger_path) else {}

    def write_ledger(self, d):
        json.dump(d, open(self.ledger_path, "w"), indent=1)

    def close(self):
        C.load_pool = self._real
        os.environ.pop("CONTROL_CTL_DIR", None)


def run(env, now, answers):
    """probe_free_bans with a scripted probe: answers maps a call count to True/False; every call
    is recorded. Returns (lifted, call_count)."""
    calls = []

    def probe(model):
        calls.append(model)
        return answers[len(calls) - 1] if len(calls) <= len(answers) else False

    lifted = C.probe_free_bans(now=now, probe=probe)
    return lifted, len(calls)


def test_backoff_cadence(tmp):
    env = Env(tmp)
    try:
        env.write_ledger({MODEL: {"until": T0 + 43200, "strikes": 1, "last": T0}})
        # first pass: a fresh ban has no next_probe — it is due at once
        lifted, n = run(env, T0, [False])
        ok = check("a fresh ban is probed at once (no legacy 12 h wait)", n == 1)
        e = env.ledger()[MODEL]
        ok &= check("the first refusal schedules the 20 s retry", e["next_probe"] == T0 + 20)
        ok &= check("the refusal is counted", e["probe_refusals"] == 1)
        # before the wait is up: nothing
        lifted, n = run(env, T0 + 10, [False])
        ok &= check("not due: no probe at +10 s", n == 0)
        # due: second refusal doubles
        lifted, n = run(env, T0 + 20, [False])
        ok &= check("due at +20 s: probed again", n == 1)
        e = env.ledger()[MODEL]
        ok &= check("the wait doubles (20 -> 40)", e["next_probe"] == T0 + 20 + 40)
        ok &= check("refusals accumulate", e["probe_refusals"] == 2)
        # the exponential runs to the cap: 20*2**11 = 40960 (under), 20*2**12 clamps to 43200
        env.write_ledger({MODEL: {"until": T0 + 10**7, "probe_refusals": 11}})
        run(env, T0 + 100, [False])
        w = env.ledger()[MODEL]["next_probe"] - (T0 + 100)
        ok &= check("refusal 12 waits 40960 s (still under the cap)", w == 40960)
        env.write_ledger({MODEL: {"until": T0 + 10**7, "probe_refusals": 12}})
        run(env, T0 + 100, [False])
        w = env.ledger()[MODEL]["next_probe"] - (T0 + 100)
        ok &= check("refusal 13 caps at 12 h", w == C.PROBE_RETRY_CAP_S == 43200)
        return ok
    finally:
        env.close()


def test_answer_lifts_at_once(tmp):
    env = Env(tmp)
    try:
        env.write_ledger({MODEL: {"until": T0 + 43200, "strikes": 1, "last": T0,
                                  "probe_refusals": 3, "next_probe": T0 + 80}})
        lifted, n = run(env, T0 + 80, [True])
        ok = check("the answering tier is lifted", lifted == [MODEL] and n == 1)
        e = env.ledger()[MODEL]
        ok &= check("the ban ends at the answer", e["until"] == T0 + 80)
        ok &= check("the backoff state is reset", "next_probe" not in e and e["probe_refusals"] == 0)
        # and after lifting it is not probed again while the ban is expired
        lifted, n = run(env, T0 + 100, [True])
        ok &= check("a lifted (expired) ban is not probed", n == 0)
        return ok
    finally:
        env.close()


def test_backoff_is_unique_to_configured_slots(tmp):
    """The owner's scoping (2026-12-08): the exponential cadence belongs to the slot that configures
    probe_backoff — nemotron-ultra's, and for now its alone. Every other daily tier keeps the flat
    12 h cadence, doubling never."""
    env = Env(tmp)
    try:
        env.write_ledger({LEGACY: {"until": T0 + 10**7}})
        run(env, T0, [False])
        e = env.ledger()[LEGACY]
        ok = check("a daily tier WITHOUT probe_backoff keeps the flat cadence",
                    e["next_probe"] == T0 + C.PROBE_EVERY_S)
        run(env, T0 + C.PROBE_EVERY_S, [False])
        e = env.ledger()[LEGACY]
        ok &= check("and it does NOT double — still flat after a second refusal",
                    e["next_probe"] == T0 + 2 * C.PROBE_EVERY_S)
        env.write_ledger({MODEL: {"until": T0 + 10**7}})
        run(env, T0, [False])
        ok &= check("the configured slot starts at base_s, not the flat window",
                    env.ledger()[MODEL]["next_probe"] == T0 + 20)
        return ok
    finally:
        env.close()


def test_scope(tmp):
    env = Env(tmp)
    try:
        other = "test/plain-model"
        env.write_ledger({MODEL: {"until": T0 + 43200}, LEGACY: {"until": T0 + 43200},
                          other: {"until": T0 + 43200}, "test/gone-model": {"until": T0 + 43200}})
        lifted, n = run(env, T0, [False, False])
        ok = check("both daily tiers are probed; the non-daily one is not", n == 2)
        ok &= check("a model removed from the pool loses its ledger row",
                    "test/gone-model" not in env.ledger())
        ok &= check("a non-daily banned model is left to its window", other in env.ledger())
        env.write_ledger({MODEL: {"until": T0 - 1}})
        lifted, n = run(env, T0, [True])
        ok &= check("an expired ban is not probed (it is availability, not a ban)", n == 0)
        return ok
    finally:
        env.close()


def main():
    ok = True
    with tempfile.TemporaryDirectory() as tmp:
        ok &= test_backoff_cadence(tmp)
        ok &= test_answer_lifts_at_once(tmp)
        ok &= test_backoff_is_unique_to_configured_slots(tmp)
        ok &= test_scope(tmp)
    print("all passed" if ok else "FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())