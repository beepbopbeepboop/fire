#!/bin/bash
# One identity round: build the self-hosted compiler from this tree, smoke it on
# the small programs, compare its `--dump` with the Python compiler's for every
# file, and group the differences.
#
#   tools/identity_round.sh OUT_DIR
#
# Run it in a tree nothing else edits: the build takes ~30 minutes and the
# comparison 1-2 hours, and both read the sources.
set -u
cd "$(dirname "$0")/.." || exit 2
ROOT=$PWD
OUT=${1:?usage: tools/identity_round.sh OUT_DIR}
mkdir -p "$OUT/smoke"
OUT=$(cd "$OUT" && pwd)

# One minute per module against half an hour per build: GIMPLE syntax errors
# first. A module the compiler refuses to dump on its own is not one.
python3 tools/memslot.py --gb 24 --minutes 60 --label identity-gimple -- \
    python3 tools/gimple_check.py > "$OUT/gimple.log" 2>&1
if grep -E "^ .*error:" "$OUT/gimple.log" | grep -vq "dump failed"; then
    echo "GCC REJECTS THE GENERATED C, not building: see $OUT/gimple.log"
    exit 1
fi

SELFHOST_PROBE_DEBUG=1 python3 tools/memslot.py --gb 30 --minutes 120 --label identity-build -- \
    python3 tools/selfhost_probe.py build "$OUT" > "$OUT/build.log" 2>&1 \
    || { echo "BUILD FAILED, see $OUT/build.log"; exit 1; }
EXE=$OUT/mojo_selfhost

bad=0
for src in tools/selfhost_programs/*.mojo; do
    (cd "$OUT/smoke" && MOJO_HOME=$ROOT PYTHONPATH=$ROOT \
        python3 "$ROOT/tools/memcap.py" --limit-gb 8 -- "$EXE" --dump "$ROOT/$src" > last.log 2>&1) \
        || { echo "SMOKE FAILED $src"; bad=1; }
done
[ $bad = 0 ] || exit 1
echo "smoke ok"

# A dump that exits 0 can still be missing whole classes, so compare the small
# programs and the ratchet cases with the Python compiler before the hours-long
# sweep. A mass crash here ends the round: one showed up in 103 files, hours in.
python3 tools/memslot.py --gb 14 --minutes 120 --label identity-early -- \
    python3 tools/ratchet.py files "$EXE" tools/selfhost_programs/*.mojo tools/ratchet_cases/*.py \
    > "$OUT/early.log" 2>&1
echo "early: $(grep -c ' identical ' "$OUT/early.log") identical; differing:"
grep -E ' (DIFFERENT|FAILED) ' "$OUT/early.log"
# A few failures still leave the sweep worth its hours; a mass crash does not.
if [ "$(grep -c ' FAILED ' "$OUT/early.log")" -gt 5 ]; then
    echo "EARLY FAILURES, not sweeping: see $OUT/early.log"
    exit 1
fi

# Reserve what the jobs can use (each dump is capped at ratchet.DUMP_LIMIT_GB) and
# no more: a larger claim sits at the head of the machine's queue and blocks every
# other lane behind it.
JOBS=${IDENTITY_JOBS:-2}
GB=$(python3 -c "import sys; sys.path.insert(0, 'tools'); import ratchet; print($JOBS * ratchet.DUMP_LIMIT_GB)")
python3 tools/memslot.py --gb "$GB" --minutes 600 --label identity-files -- \
    python3 tools/ratchet.py files "$EXE" -j "$JOBS" --timeout 1800 --update > "$OUT/files.log" 2>&1
tail -3 "$OUT/files.log"
python3 tools/ratchet.py diffs --top 80 > "$OUT/diffs.txt"
head -40 "$OUT/diffs.txt"
