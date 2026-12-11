#!/usr/bin/env python3
"""The self-host probe must not read a REFUSAL as a self-host divergence.

`tools/selfhost_probe.py` compares the reference's `--dump-full` with the
self-hosted binary's on the same program. Some programs in its durable sets are
ones the REFERENCE itself declines to turn into a single `.ci`: a generator
whose definitions live in a companion `.cpp` that the one-string entry point
cannot return makes it exit 1 with "cannot compile this program to a single
.ci: ...". The binary answering the same way is the binary being RIGHT.

The verdict used to be `identical if not diff and rc == 0 else DIFFERENT`, so
that agreement was reported as DIFFERENT, and the triage around it reported a
correct refusal as a self-host crash — how `params/41` was filed as
`GIR_selfhost_worklist-part3`, whose subject turned out to refuse exactly like
the reference (measured on two binaries, one built from this tree's HEAD).

No self-hosted binary is needed here: `classify` is the whole decision, and
every case below is the shape of a real run, recorded from
`tools/pydiff_corpus/params/41_mutable_default_beside_module_global.py`.
One wiring case drives `probe()` itself with a fake binary that refuses the
same way, proving `probe()` feeds the reference's exit/message/artifact into
`classify` (and does not credit a stale `.ci` from a previous probe in the
same work dir to a reference that refuses and writes nothing).
"""
import os
import sys

REPO = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(REPO, 'tools'))

from selfhost_probe import REFUSAL, classify  # noqa: E402

# Measured at HEAD, self-hosted binary `mojoc38 5b762240a`: an uncaught
# RuntimeError whose text is the reference's refusal sentence, then the
# runtime's traceback (no `BACKTRACE signal=`: this is not a crash).
REF_OUT = ('Traceback (most recent call last):\n'
           'RuntimeError: ' + REFUSAL + ': it uses 4 C++20-coroutine generator '
           'symbol(s) (_mojogen_g_destroy, _mojogen_g_resume, _mojogen_g_start, '
           '_mojogen_g_value) whose definitions are in a companion .cpp that '
           'compile_to_gimple cannot return.\n')
SELF_OUT = ('Unhandled exception: RuntimeError: ' + REFUSAL + ': it uses 4 '
            'C++20-coroutine generator symbol(s) (_mojogen_g_destroy, '
            '_mojogen_g_resume, _mojogen_g_start, _mojogen_g_value) whose '
            'definitions are in a companion .cpp that compile_to_gimple cannot '
            'return.\n0   cbce378e 0x00000001069cec30 mojo_raise + 900\n'
            '1   mojoc38 0x00000001060e5d14 '
            'gimple_codegen__refuse_dropped_companion_e253d6 + 2276\n')


def v(ref_rc, ref_out, ref_ci, got_rc, got_out, got_ci, diff):
    return classify(ref_rc, ref_out, ref_ci, got_rc, got_out, got_ci, diff)


def probe_refusal_case(bad: list) -> None:
    """`probe()` on params/41 with a fake binary that refuses identically.

    The reference half is real (`fire.py --dump-full` refuses params/41, see
    `test_params41_reference_refusal.py`); the binary half is a script that
    prints the same refusal to stderr and exits 1, writing no `.ci`. A stale
    `.ci` seeded in the probe work dir must not be credited to the refusing
    reference, and the verdict must come out `refused` (probe exit 0).
    """
    import contextlib
    import io
    import tempfile

    import selfhost_probe

    program = os.path.join(REPO, 'tools', 'pydiff_corpus', 'params',
                           '41_mutable_default_beside_module_global.py')
    if not os.path.isfile(program):
        bad.append('probe wiring: missing corpus program: %s' % program)
        return
    name = os.path.splitext(os.path.basename(program))[0]
    with tempfile.TemporaryDirectory() as out_dir:
        exe = os.path.join(out_dir, 'mojo_selfhost')
        with open(exe, 'w', encoding='utf8') as f:
            f.write('#!/usr/bin/env python3\n'
                    'import sys\n'
                    'sys.stderr.write(%r)\n'
                    'sys.exit(1)\n' % ('Unhandled exception: RuntimeError: ' + REFUSAL + ': it uses '
                                       'symbols in a companion .cpp\n'))
        os.chmod(exe, 0o755)
        work = os.path.join(out_dir, 'probe')
        os.makedirs(work)
        with open(os.path.join(work, name + '.ci'), 'w', encoding='utf8') as f:
            f.write('stale artifact from a previous probe\n')
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = selfhost_probe.probe(out_dir, [program])
        out = buf.getvalue()
    if rc != 0 or 'refused' not in out or 'DIFFERENT' in out:
        bad.append('probe wiring: probe(params/41, fake refusing binary) gave '
                   'rc=%r, output %r; expected rc=0 with verdict refused'
                   % (rc, out.strip()))


def main() -> int:
    cases = [
        # (what, call, expected verdict)
        ('same artifact, both exit 0',
         v(0, '', False, 0, '', False, []), 'identical'),

        # THE case this file exists for: the reference refuses, the binary
        # refuses identically. Agreement, not a divergence.
        ('both refuse params/41 the same way',
         v(1, REF_OUT, False, 1, SELF_OUT, False, []), 'refused'),

        # ... and every way that can stop being true.
        ('the binary COMPILED a program the reference refuses',
         v(1, REF_OUT, False, 0, '', True, []), 'DIFFERENT'),
        ('the binary refused, the reference compiled it',
         v(0, '', True, 1, SELF_OUT, False, []), 'DIFFERENT'),
        ('the binary refused a different way (not the companion check)',
         v(1, REF_OUT, False, 1, 'RuntimeError: something else broke\n', False, []),
         'DIFFERENT'),
        ('the reference failed for another reason and the binary refused',
         v(1, 'RuntimeError: something else broke\n', False, 1, SELF_OUT, False, []),
         'DIFFERENT'),
        # A crash must never be absorbed: the handler exits 128+sig and prints
        # `BACKTRACE signal=`, and a crash before the handler can leave 139.
        ('the binary died with a signal dump',
         v(1, REF_OUT, False, 1, SELF_OUT + 'BACKTRACE signal=11 addr=0x18\n',
           False, []), 'DIFFERENT'),
        ('the binary died with 128+SIGSEGV',
         v(1, REF_OUT, False, 139, SELF_OUT, False, []), 'DIFFERENT'),
        ('both wrote artifacts and they differ',
         v(0, '', True, 0, '', True, ['--- ref', '+++ self']), 'DIFFERENT'),
        # An artifact on either side is not a refusal, however it exited.
        ('both refuse but the binary still wrote a .ci',
         v(1, REF_OUT, False, 1, SELF_OUT, True, []), 'DIFFERENT'),
        ('both refuse but the reference still wrote a .ci',
         v(1, REF_OUT, True, 1, SELF_OUT, False, []), 'DIFFERENT'),
    ]
    bad = []
    for what, got, want in cases:
        if got != want:
            bad.append('%s: classify gave %r, expected %r' % (what, got, want))
    probe_refusal_case(bad)
    if bad:
        for b in bad:
            print('FAIL ' + b)
        return 1
    print('%d classify cases + probe wiring case: ok' % len(cases))
    return 0


if __name__ == '__main__':
    sys.exit(main())
