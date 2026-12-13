#!/usr/bin/env python3
"""Scratch recorder (not a test): per-shape bound-vs-declined ON THE BINARY.

Runs the self-hosted binary's --dump-full on each of the 28 shapes from
test_gir_selfhost_worklist_part2_part4_part3.py and classifies the emitted
.ci by its runtime markers:
  - binder (_try_lower_call_with_dict_spreads) fills via mojo_dict_pop_*
  - decline (_expand_sole_spread_into_fixed_slots _kwp read) fills via
    mojo_dict_get_* and packs positionals via mojo_args_extend_word
A shape whose dump carries extend_word + get_* (and no pop_*) took the
decline path on the binary; pop_* without extend_word took the binder.
"""
import importlib.util
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    't', os.path.join(HERE, 'test_gir_selfhost_worklist_part2_part4_part3.py'))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

BIN = sys.argv[1]
all_programs = dict(mod.PROGRAMS)
all_programs.update(mod.DECLINE_PROGRAMS)
with tempfile.TemporaryDirectory(dir='/private/var/folders/bt/pjzl0n_w8xn64y008k907xch0000gs/T/opencode') as d:
    for name, src in all_programs.items():
        path = os.path.join(d, name + '.mojo')
        with open(path, 'w') as f:
            f.write(src)
        r = subprocess.run([BIN, '--dump-full', path], cwd=d,
                           capture_output=True, text=True)
        ci_path = os.path.join(d, name + '.ci')
        ci = open(ci_path).read() if os.path.isfile(ci_path) else ''
        has_pop = 'mojo_dict_pop_' in ci
        has_get = 'mojo_dict_get_' in ci
        has_ext = 'mojo_args_extend_word' in ci
        has_reg = 'mojo_is_registered_dict' in ci
        has_union = 'mojo_dict_union_spread' in ci
        if r.returncode != 0:
            verdict = 'BINARY-RC=%d' % r.returncode
        elif has_ext and has_get and not has_pop:
            verdict = 'DECLINE (extend+get, no pop)'
        elif has_pop and not has_ext:
            verdict = 'BINDER (pop, no extend)'
        else:
            verdict = 'AMBIG pop=%s get=%s ext=%s' % (has_pop, has_get, has_ext)
        print('%-42s rc=%d %-38s reg=%s union=%s ci=%dB' % (
            name, r.returncode, verdict, has_reg, has_union, len(ci)))
        if r.returncode != 0:
            print('   stderr tail:', (r.stderr or '').strip().splitlines()[-1:] )
