#!/usr/bin/env python3
"""cmd_enqueue takes meta TWO ways, and both must work.

    python3 tools/test_control_enqueue_meta.py

The CLI --meta flag is a JSON STRING; the in-process callers hand the queued item's meta as a
DICT straight through the Namespace — integrate.py's proof review (C.depth_meta(...)) and
bounce's re-queue (the DEPTH_KEYS rebuild). json.loads on a dict is a TypeError that takes the
whole land() pass down with it: measured 2026-12-08, seven crashed passes and five hours with no
landings while master moved only on the controller's own commits. This test pins all three forms:
dict passes through, string parses, absent means {}."""
import argparse, json, os, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import control as C


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    return cond


def enqueue(tmp, name, meta):
    ns = argparse.Namespace(name=name, claim=["bug:CODEGEN_x"], task="do the work", task_file=None,
                            file=[], base="master", needs=[], pool=None, only=False, cls="easy",
                            meta=meta)
    C.cmd_enqueue(ns)
    return json.load(open(os.path.join(C.qdir(), name + ".json")))


def main():
    ok = True
    with tempfile.TemporaryDirectory() as tmp:
        ctl = os.path.join(tmp, "ctl")
        os.makedirs(ctl, exist_ok=True)
        prev = os.environ.get("CONTROL_CTL_DIR")
        os.environ["CONTROL_CTL_DIR"] = ctl
        try:
            item = enqueue(tmp, "t-dict-meta", {"rescue": "bug-x-attempt", "merge_depth": 2})
            ok &= check("the in-process DICT meta passes through untouched",
                        item["meta"] == {"rescue": "bug-x-attempt", "merge_depth": 2})
            item = enqueue(tmp, "t-string-meta", '{"base_s": 20}')
            ok &= check("the CLI JSON STRING meta parses", item["meta"] == {"base_s": 20})
            item = enqueue(tmp, "t-no-meta", None)
            ok &= check("absent meta means {}", item["meta"] == {})
            item = enqueue(tmp, "t-empty-string", "")
            ok &= check("an empty string means {}", item["meta"] == {})
        finally:
            if prev is None:
                os.environ.pop("CONTROL_CTL_DIR", None)
            else:
                os.environ["CONTROL_CTL_DIR"] = prev
    print("all passed" if ok else "FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())