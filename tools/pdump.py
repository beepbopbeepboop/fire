#!/usr/bin/env python3
"""Dump the generated C for one pydiff corpus program.

    python3 tools/pdump.py tools/pydiff_corpus/funcs/06_lambda_in_variable.py [-o build/x.c]

A local inspection aid for the pydiff buckets: it calls the same entry point
`tools/pydiff.py` compiles through (`compile_to_gimple_with_cpp` with the
filename, so Python scoping rules apply), writes the C, and reports whether a
companion .cpp was produced.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('path')
    ap.add_argument('-o', default=None)
    args = ap.parse_args()
    from gimple_codegen import compile_to_gimple_with_cpp
    src = open(args.path).read()
    c_code, cpp_code = compile_to_gimple_with_cpp(src, filename=args.path)
    name = os.path.splitext(os.path.basename(args.path))[0]
    out = args.o or os.path.join('build', name + '.gen.c')
    os.makedirs(os.path.dirname(out) or '.', exist_ok=True)
    with open(out, 'w') as f:
        f.write(c_code)
    print(f'wrote {out} ({len(c_code)} bytes)')
    if cpp_code.strip():
        cout = out[:-2] + '.cpp'
        with open(cout, 'w') as f:
            f.write(cpp_code)
        print(f'wrote {cout} ({len(cpp_code)} bytes, companion C++ path)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
