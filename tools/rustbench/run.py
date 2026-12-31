#!/opt/homebrew/bin/python3
"""rustbench runner (docs/rust-parity-performance-plan.md SS6, SS11 Phase 0/1).

Discovers cases under corpus/ (and rustonly/ when present), builds each
side under named profiles, checks checksum equality FIRST (SS6.3), then
times with process-level ABAB interleaving. Writes one JSON under
results/ and prints a markdown table. Numbers without an env record are
never printed (SS6.5).
"""
import argparse
import hashlib
import json
import os
import platform
import re
import shlex
import statistics
import subprocess
import sys
import time
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
HARNESS = os.path.join(HERE, "harness")
BUILD = os.path.join(HERE, "build")
RESULTS = os.path.join(HERE, "results")
PY = "/opt/homebrew/bin/python3" if os.path.exists("/opt/homebrew/bin/python3") else sys.executable

RUST_PROFILES = {
    "debug": ["-C", "opt-level=0", "-C", "debug-assertions=on", "-C", "overflow-checks=on"],
    "R2": ["-C", "opt-level=2", "-C", "codegen-units=1"],
    "R3": ["-C", "opt-level=3", "-C", "codegen-units=1", "-C", "overflow-checks=off"],
    "best": ["-C", "opt-level=3", "-C", "codegen-units=1", "-C", "lto=fat",
             "-C", "panic=abort", "-C", "target-cpu=native", "-C", "overflow-checks=off"],
}
# fire.py forwards -O/-g plus the whitelisted -march/-mcpu/-mtune/-flto/
# -fmath-errno set (flag-forwarding fix); profiles are argv strings, split
# with shlex at the call site. G3n/G3l are the exploratory flag legs --
# the headline stays R3:G3 (release-vs-release, no native/LTO on either side).
FIRE_PROFILES = {"debug": "-O0", "G2": "-O2", "G3": "-O3", "Gs": "-Os",
                 "G3n": "-O3 -march=native -fno-math-errno",
                 "G3l": "-O3 -march=native -fno-math-errno -flto"}


def hash8(*paths):
    h = hashlib.sha256()
    for p in paths:
        with open(p, "rb") as f:
            h.update(f.read())
    return h.hexdigest()[:12]


def run_cmd(argv, cwd=REPO, timeout=1800):
    t0 = time.monotonic()
    try:
        r = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        class R:  # minimal failed-result stand-in
            returncode = -9
            stdout = ""
            stderr = f"timeout after {timeout}s: {argv[:3]}"
        return R(), time.monotonic() - t0
    return r, time.monotonic() - t0


def parse_result(stdout):
    if "RESULT" not in stdout:
        return None
    def field(name, cast, default=None):
        m = re.search(rf"{name}=(-?[\d.]+)", stdout)
        return cast(m.group(1)) if m else default
    batches_m = re.search(r"batches_ns=([\d,]+)", stdout)
    return {
        "checksum": field("checksum", int),
        "ns_per_rep": field("ns_per_rep", float),
        "reps": field("reps", int),
        "batches_ns": [int(x) for x in batches_m.group(1).split(",")] if batches_m else [],
        "allocs_total": field("allocs_total", int, -1),
        "bytes_total": field("bytes_total", int, -1),
    }


def ops_per_rep(manifest, size):
    kind = manifest.get("ops_per_rep", "size")
    return {"size": size, "1": 1}[kind]


def discover(filters):
    cases = []
    for root_name in ("corpus", "rustonly"):
        root = os.path.join(HERE, root_name)
        if not os.path.isdir(root):
            continue
        for dirpath, _dirs, files in os.walk(root):
            for f in sorted(files):
                if f.endswith(".toml"):
                    with open(os.path.join(dirpath, f), "rb") as fh:
                        man = tomllib.load(fh)
                    cid = man["id"]
                    if filters and not any(x in cid for x in filters):
                        continue
                    base = os.path.join(dirpath, f[:-5])
                    man["_rust"] = base + ".rs"
                    man["_fire"] = base + ".mojo"
                    cases.append(man)
    return sorted(cases, key=lambda c: c["id"])


def build_rust(manifest, profile):
    key = hash8(manifest["_rust"], os.path.join(HARNESS, "bench_pre.rs"),
                os.path.join(HARNESS, "bench_post.rs"))
    outdir = os.path.join(BUILD, manifest["id"], f"rust-{profile}-{key}")
    binp = os.path.join(outdir, "bin")
    if os.path.exists(binp):
        return binp, 0.0, ""
    os.makedirs(outdir, exist_ok=True)
    src = os.path.join(outdir, "case.rs")
    with open(src, "w") as out:
        for p in (os.path.join(HARNESS, "bench_pre.rs"), manifest["_rust"],
                  os.path.join(HARNESS, "bench_post.rs")):
            out.write(open(p).read() + "\n")
    argv = ["rustc", "--edition", "2021", "-o", binp, src] + RUST_PROFILES[profile]
    r, dt = run_cmd(argv)
    if r.returncode != 0:
        return None, dt, (r.stderr or r.stdout)[-2000:]
    return binp, dt, ""


def build_fire(manifest, profile):
    key = hash8(manifest["_fire"], os.path.join(HARNESS, "bench_fire_main.py"))
    outdir = os.path.join(BUILD, manifest["id"], f"fire-{profile}-{key}")
    binp = os.path.join(outdir, "bin")
    if os.path.exists(binp):
        return binp, 0.0, ""
    os.makedirs(outdir, exist_ok=True)
    src = os.path.join(outdir, "case.py")
    with open(src, "w") as out:
        out.write(open(manifest["_fire"]).read())
        out.write("\n")
        out.write(open(os.path.join(HARNESS, "bench_fire_main.py")).read())
    argv = ([PY, os.path.join(REPO, "fire.py"), "build"]
            + shlex.split(FIRE_PROFILES[profile]) + ["-o", binp, src])
    r, dt = run_cmd(argv)
    if r.returncode != 0 or not os.path.exists(binp):
        return None, dt, ((r.stderr or "") + (r.stdout or ""))[-2000:]
    return binp, dt, ""


def calibrate_ghz():
    """macOS cycles_est calibration (plan SS6.4 gold tier is Linux perf)."""
    src = os.path.join(HARNESS, "calibrate.rs")
    outdir = os.path.join(BUILD, "_calibrate")
    os.makedirs(outdir, exist_ok=True)
    binp = os.path.join(outdir, "calibrate")
    if not os.path.exists(binp):
        subprocess.run(["rustc", "-O", "-o", binp, src], check=True, capture_output=True)
    r = subprocess.run([binp], capture_output=True, text=True)
    try:
        iters_per_sec_ghz = float(r.stdout.strip())
        return iters_per_sec_ghz * 4.0  # ASSUMED 4-cycle LCG multiply latency (SS6.4)
    except ValueError:
        return None


def run_bin(binp, size, seed, timeout=300):
    try:
        r = subprocess.run([binp, str(size), str(seed)], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, f"timeout after {timeout}s running {binp} size={size}"
    if r.returncode != 0:
        return None, f"exit {r.returncode}: {(r.stderr or r.stdout)[-1000:]}"
    res = parse_result(r.stdout)
    if res is None:
        return None, f"no RESULT line: {r.stdout[-500:]}"
    return res, ""


def run_fire_once(binp, size, seed, reps, timeout=300):
    """One Fire binary run at fixed reps; returns (seconds, parsed|None, err)."""
    t0 = time.monotonic()
    try:
        r = subprocess.run([binp, str(size), str(seed), str(reps)],
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return time.monotonic() - t0, None, f"timeout after {timeout}s reps={reps}"
    wall = time.monotonic() - t0
    if r.returncode != 0:
        return wall, None, f"exit {r.returncode}: {(r.stderr or r.stdout)[-800:]}"
    return wall, parse_result(r.stdout), ""


def calibrate_fire(binp, size, seed):
    """Runner-driven calibration (compiled clocks unavailable, SS6.1 note):
    baseline = median wall at reps=0 (startup+setup); double reps until
    (wall-baseline) >= 0.2s. Returns (reps, baseline_s, err).

    Exhaustion is an ERROR, never a silently huge reps: the pre-sink
    harness calibrated to 2^31 at ~0s because gcc had deleted the dead
    timed loop (phase1-canary bogus WIN). A live loop at 1024 ops/rep
    needs at most a few million reps for 0.2s; hitting the cap means
    the timed work is not happening (dead loop / closed form)."""
    bases = []
    for _ in range(3):
        wall, res, err = run_fire_once(binp, size, seed, 0)
        if res is None:
            return 0, 0.0, err or "fire reps=0 run failed"
        bases.append(wall)
    baseline = statistics.median(bases)
    reps = 1
    while reps < (1 << 31):
        wall, res, err = run_fire_once(binp, size, seed, reps)
        if res is None:
            return 0, baseline, err
        if wall - baseline >= 0.2:
            return reps, baseline, ""
        reps *= 2
    return 0, baseline, (
        f"calibration exhausted at reps>={reps} with wall-baseline<0.2s "
        "(timed loop dead/closed-formed? harness sink missing?)")


def spread_pct(values):
    if len(values) < 3:
        return 0.0
    s = sorted(values)
    med = statistics.median(values)
    if med == 0:
        return 0.0
    return (s[int(0.9 * (len(s) - 1))] - s[int(0.1 * (len(s) - 1))]) / med * 100.0


def verdict(ratio):
    if ratio is None:
        return "BLOCKED"
    if ratio <= 0.95:
        return "WIN"
    if ratio <= 1.05:
        return "PARITY"
    if ratio <= 1.25:
        return "LOSE"
    return "LOSE-BIG"


def env_record():
    def ver(argv):
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=30)
            return (r.stdout or r.stderr).splitlines()[0] if (r.stdout or r.stderr) else "?"
        except Exception as e:  # noqa: BLE001
            return f"unavailable: {e}"
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO,
                            capture_output=True, text=True).stdout.strip()
    return {
        "date": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "git_commit": commit,
        "rustc": ver(["rustc", "--version"]),
        "gcc": ver(["/opt/local/bin/gcc-mp-15", "--version"]) if os.path.exists("/opt/local/bin/gcc-mp-15") else ver(["gcc", "--version"]),
        "python": sys.version.split()[0],
        "machine": platform.machine(),
        "platform": platform.platform(),
        "loadavg_at_start": list(os.getloadavg()),
        "rust_profiles": RUST_PROFILES,
        "fire_profiles": FIRE_PROFILES,
        "ghz_calibration_est": calibrate_ghz(),
        "ghz_assumption": "LCG dependent mul-add chain, assumed 4 cycles/iter; cycles_est only",
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cases", nargs="*", default=[], help="substring filters on case id")
    ap.add_argument("--rust-profiles", default="R3")
    ap.add_argument("--fire-profiles", default="G3")
    ap.add_argument("--headline", default="R3:G3")
    ap.add_argument("--procs", type=int, default=5)
    ap.add_argument("--sizes", nargs="*", type=int, default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    rust_profiles = args.rust_profiles.split(",")
    fire_profiles = args.fire_profiles.split(",")
    cases = discover(args.cases)
    if not cases:
        print("no cases matched", file=sys.stderr)
        return 2
    env = env_record()
    ghz = env["ghz_calibration_est"]
    print(f"# {len(cases)} cases; rust={rust_profiles} fire={fire_profiles} "
          f"ghz_est={ghz} load={env['loadavg_at_start']}", flush=True)

    rows = []
    for man in cases:
        sizes = args.sizes or man["sizes"]
        seed = man.get("seed", 12648430)
        for size in sizes:
            bins = {}
            errs = {}
            for prof in rust_profiles:
                b, dt, err = build_rust(man, prof)
                bins[("rust", prof)] = (b, dt)
                if err:
                    errs[("rust", prof)] = err
                print(f"build {man['id']} rust-{prof} size={size}: {'OK' if b else 'FAIL'} {dt:.1f}s", flush=True)
            for prof in fire_profiles:
                b, dt, err = build_fire(man, prof)
                bins[("fire", prof)] = (b, dt)
                if err:
                    errs[("fire", prof)] = err
                print(f"build {man['id']} fire-{prof} size={size}: {'OK' if b else 'FAIL'} {dt:.1f}s", flush=True)

            # Correctness first (SS6.3): one run each, headline pair.
            checks = {}
            for side, prof in bins:
                b, _dt = bins[(side, prof)]
                if not b:
                    continue
                if side == "fire":
                    _w, res, err = run_fire_once(b, size, seed, 0)
                else:
                    res, err = run_bin(b, size, seed)
                checks[(side, prof)] = res["checksum"] if res else None
                if err:
                    errs[(side, prof)] = err
            ref = checks.get(("rust", args.headline.split(":")[0]))
            row = {"id": man["id"], "size": size, "equiv": man.get("equiv"),
                   "op": man.get("op"), "checksums": {f"{s}-{p}": v for (s, p), v in checks.items()},
                   "build_s": {f"{s}-{p}": round(dt, 2) for (s, p), (_b, dt) in bins.items()},
                   "errors": {f"{s}-{p}": e for (s, p), e in errs.items()}}
            hr, hf = args.headline.split(":")
            correct = ref is not None and checks.get(("fire", hf)) == ref
            row["correct_headline"] = correct
            if not correct:
                row["verdict"] = "BLOCKED"
                rows.append(row)
                print(f"  CORRECTNESS/BLOCKED {man['id']} checks={checks}", flush=True)
                continue

            # Timing: ABAB interleaved process replication (SS6.1).
            samples = {k: [] for k in bins}
            allocs = {}
            fire_b, _dt = bins[("fire", hf)]
            fire_reps, fire_base, ferr = (0, 0.0, "no fire binary")
            if fire_b:
                fire_reps, fire_base, ferr = calibrate_fire(fire_b, size, seed)
                if ferr:
                    errs[("fire", hf)] = "calibration: " + ferr
                else:
                    print(f"  fire calibration {man['id']}@{size}: reps={fire_reps} baseline={fire_base:.3f}s", flush=True)
            row["fire_timing"] = {"method": "runner-process", "reps": fire_reps, "baseline_s": fire_base}
            for _rep in range(args.procs):
                for side, prof in [("rust", hr), ("fire", hf)]:
                    b, _dt = bins[(side, prof)]
                    if side == "fire":
                        if not fire_reps:
                            continue
                        wall, res, err = run_fire_once(b, size, seed, fire_reps)
                        if res:
                            ns_op = (wall - fire_base) * 1e9 / fire_reps / ops_per_rep(man, size)
                            if ns_op <= 0:
                                # wall <= baseline: the timed work did not
                                # happen (dead loop) -- never let it score
                                # as a WIN.
                                errs[(side, prof)] = (
                                    f"non-positive timed delta wall={wall:.3f}s "
                                    f"baseline={fire_base:.3f}s reps={fire_reps} "
                                    "(dead timed loop?)")
                                continue
                            samples[(side, prof)].append(ns_op)
                        elif err:
                            errs[(side, prof)] = err
                        continue
                    res, err = run_bin(b, size, seed)
                    if res:
                        samples[(side, prof)].append(res["ns_per_rep"] / ops_per_rep(man, size))
                        allocs[prof] = (res["allocs_total"] / max(res["reps"] * 9, 1),
                                        res["bytes_total"] / max(res["reps"] * 9, 1))
                    elif err:
                        errs[(side, prof)] = err
            stats = {}
            for k, vals in samples.items():
                if vals:
                    stats[k] = {"ns_per_op_median": statistics.median(vals),
                                "spread_pct_p90_p10": spread_pct(vals),
                                "procs": vals}
                    if ghz and k[0] == "rust":
                        stats[k]["cycles_est_per_op"] = stats[k]["ns_per_op_median"] * ghz
            row["stats"] = {f"{s}-{p}": v for (s, p), v in stats.items()}
            row["rust_allocs_per_rep"] = {p: a for p, a in allocs.items()}
            if ("rust", hr) in stats and ("fire", hf) in stats:
                ratio = stats[("fire", hf)]["ns_per_op_median"] / stats[("rust", hr)]["ns_per_op_median"]
                row["ratio_fire_over_rust"] = ratio
                row["verdict"] = verdict(ratio)
                if ghz:
                    row["cycles_est_delta_per_op"] = (stats[("fire", hf)]["ns_per_op_median"]
                                                      - stats[("rust", hr)]["ns_per_op_median"]) * ghz
            else:
                row["verdict"] = "BLOCKED"
            rows.append(row)
            print(f"  {row.get('verdict')} {man['id']}@{size} "
                  f"ratio={row.get('ratio_fire_over_rust')} stats={list(stats)}", flush=True)

    out = args.out or os.path.join(
        RESULTS, f"{time.strftime('%Y%m%d')}-{env['git_commit']}-{platform.machine()}.json")
    with open(out, "w") as f:
        json.dump({"env": env, "headline": args.headline, "rows": rows}, f, indent=1)
    print(f"\nwrote {out}")
    print("\n| case | size | verdict | rust ns/op | fire ns/op | ratio | Δcyc_est/op |")
    print("|---|---|---|---|---|---|---|")
    for r in rows:
        st = r.get("stats", {})
        rn = next((v["ns_per_op_median"] for k, v in st.items() if k.startswith("rust-")), None)
        fn = next((v["ns_per_op_median"] for k, v in st.items() if k.startswith("fire-")), None)
        def fmt(x):
            return "—" if x is None else f"{x:.3f}"
        print(f"| {r['id']} | {r['size']} | {r.get('verdict')} | {fmt(rn)} | {fmt(fn)} | "
              f"{fmt(r.get('ratio_fire_over_rust'))} | {fmt(r.get('cycles_est_delta_per_op'))} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
