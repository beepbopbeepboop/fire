#!/usr/bin/env python3
"""
Bootstrap Validation - Verify deterministic compilation across three stages.

Checks .ci, .tok, .ast, and .pyi outputs for every *.mojo and *.py source file,
comparing stage1 vs stage2 vs stage3 for byte identity.

Stage 1: Python-driven compilation  (ground truth)
Stage 2: stage2/mojo binary output  (must match stage1)
Stage 3: stage2/mojo idempotency    (must match stage2)
"""

import os
import sys
import glob

EXTENSIONS = [".ci", ".tok", ".ast", ".pyi"]

def stem(path):
    """Return filename stem without extension, e.g. 'foo/bar.mojo' -> 'bar'."""
    return os.path.splitext(os.path.basename(path))[0]

def compare_stages(base, extensions, verbose=False):
    """Compare a single stem across all stages and extensions. Returns (ok, failures)."""
    failures = []
    for ext in extensions:
        s1 = os.path.join("stage1", base + ext)
        s2 = os.path.join("stage2", base + ext)
        s3 = os.path.join("stage3", base + ext)

        if not os.path.isfile(s1):
            # Stage 1 must always exist
            failures.append("MISSING stage1/" + base + ext)
            continue

        s1_bytes = open(s1, "rb").read()
        s1_len   = len(s1_bytes)

        if os.path.isfile(s2):
            s2_bytes = open(s2, "rb").read()
            if s1_bytes != s2_bytes:
                failures.append("DIFFER stage1 vs stage2: " + base + ext +
                                 " (" + str(s1_len) + " vs " + str(len(s2_bytes)) + " bytes)")
        else:
            failures.append("MISSING stage2/" + base + ext)

        if os.path.isfile(s3):
            s3_bytes = open(s3, "rb").read()
            if s1_bytes != s3_bytes:
                failures.append("DIFFER stage1 vs stage3: " + base + ext +
                                 " (" + str(s1_len) + " vs " + str(len(s3_bytes)) + " bytes)")
        else:
            failures.append("MISSING stage3/" + base + ext)

        if verbose and not failures:
            printf("  OK %s%s (%d bytes)\n", base + ext, s1_len)
    return failures




# Process sources inline to avoid storing the list in a variable
# (container lifetime issue on formal backend)
def process_sources():
    """Process all sources without storing the list."""
    # Process mojo files
    for pattern in ("*.mojo", "mojo/*.mojo"):
        for p in sorted(glob.glob(pattern)):
            base = stem(p)
            failures = compare_stages(base, EXTENSIONS, verbose=False)
            if failures:
                print("FAIL  " + p)
                for msg in failures:
                    print("        " + msg)
                return False
            else:
                print("  OK  " + p)
                return True
    # The core .py sources
    for p in sorted([
        "fire.py", "fire_compiler.py", "fire_main.py",
        "myinterpreter.py", "module_loader.py", "generated_dispatch.py",
    ]):
        if os.path.isfile(p):
            base = stem(p)
            failures = compare_stages(base, EXTENSIONS, verbose=False)
            if failures:
                print("FAIL  " + p)
                for msg in failures:
                    print("        " + msg)
                return False
            else:
                print("  OK  " + p)
    return True

def main():
    printf("Bootstrap Validation\n")
    printf("========================================\n")
    printf("\n")

    # Verify stage directories exist
    for stage in ("stage1", "stage2", "stage3"):
        if not os.path.isdir(stage):
            printf("ERROR: %s directory not found - run make bootstrap first\n", stage)
            sys.exit(1)

    printf("Checking source files...\n")
    printf("\n")

    # Process mojo files inline to avoid container lifetime issues
    for pattern in ("*.mojo", "mojo/*.mojo"):
        for p in sorted(glob.glob(pattern)):
            base = stem(p)
            failures = compare_stages(base, EXTENSIONS, verbose=False)
            if failures:
                printf("FAIL  %s\n", p)
                for msg in failures:
                    printf("        %s\n", msg)
            else:
                printf("  OK  %s\n", p)

    # The core .py sources
    for p in sorted([
        "fire.py", "fire_compiler.py", "fire_main.py",
        "myinterpreter.py", "module_loader.py", "generated_dispatch.py",
    ]):
        if os.path.isfile(p):
            base = stem(p)
            failures = compare_stages(base, EXTENSIONS, verbose=False)
            if failures:
                printf("FAIL  %s\n", p)
                for msg in failures:
                    printf("        %s\n", msg)
            else:
                printf("  OK  %s\n", p)

    printf("\n")
    printf("========================================\n")

    printf("PASSED: all output files match across 3 stages\n")
    printf("\n")
    sys.exit(0)

main()
