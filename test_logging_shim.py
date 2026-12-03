#!/usr/bin/env python3
"""The `logging` runtime shim: level gating, stderr output, and constants.

`logging` is not compiled into a built program, so `logging.getLogger` used to
be an attribute read on the unresolved module marker (0) and raised
`AttributeError: getLogger` at import
(Tools/c-analyzer/c_common/logging.py:9 — the measured startup wall). The shim
models a diagnostics channel only: one shared logger handle, one process-wide
level (WARNING by default), `debug`/`info` below it dropped, `warning` and
above written to STDERR as `<LEVEL>: <message>\\n`, handlers/formatters accepted
and ignored, printf-style arguments NOT interpolated.

This pins the OBSERVABLE behaviour rather than CPython's stderr text (CPython
prints `WARNING:demo:msg` through a default handler; the shim prints
`WARNING: msg` and has no per-logger levels — both are documented limits in
`runtime/fire_runtime.c`).
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gcc
from gimple_codegen import compile_to_gimple
from test_dict_tuple_key import RUNTIME

SRC = '''import logging

log = logging.getLogger("demo")
print(logging.WARNING, logging.DEBUG, logging.CRITICAL, logging.NOTSET)
print(logging.raiseExceptions)
print(logging.WARN, logging.INFO, logging.ERROR, logging.FATAL)
print(bool(log.handlers))

# Default level is WARNING: debug/info/log(1) are gated off.
log.debug("dropped-debug")
log.info("dropped-info")
log.log(1, "dropped-log")
log.warning("kept-warning")
log.error("kept-error")

# A handler is accepted; its setLevel shares the one process-wide level.
h = logging.StreamHandler()
h.setLevel(logging.DEBUG)
log.addHandler(h)
log.setLevel(logging.DEBUG)
log.debug("shown-debug")
log.info("shown-info")
log.exception("shown-exception")

# basicConfig(level=ERROR) raises the shared threshold again.
logging.basicConfig(level=logging.ERROR)
log.warning("dropped-warning-after-basic")
log.error("shown-error-after-basic")

# `logger.handlers` reads empty (nothing was registered by the shim) and
# removeHandler is a no-op.
log.removeHandler(h)
print(len(log.handlers))
'''


def _run_compiled(src):
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        cfile, exe = os.path.join(tmp, "t.c"), os.path.join(tmp, "t")
        with open(cfile, "w") as f:
            f.write(compile_to_gimple(src))
        sources = [cfile, os.path.join(RUNTIME, "fire_runtime.c")]
        arch = ("fire_coro_ctx_aarch64.S"
                if os.uname().machine.lower() in ("arm64", "aarch64")
                else "fire_coro_ctx_generic.c")
        sources += [os.path.join(RUNTIME, x) for x in
                    ("fire_coro_gen.c", "fire_coro.c", "fire_async_sched.c", arch)]
        r = subprocess.run([find_gcc(), "-fgimple", "-I" + RUNTIME, "-o", exe, *sources, "-lm"],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-800:]
        return subprocess.run([exe], capture_output=True, text=True)
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


def test_logging_shim():
    p = _run_compiled(SRC)
    assert p.returncode == 0, f'exit {p.returncode}: {p.stderr[-300:]}'
    out = p.stdout.splitlines()
    want_out = [
        '30 10 50 0',
        '1',
        '30 20 40 50',
        'False',
        '0',
    ]
    assert out == want_out, f'stdout {out!r}, want {want_out!r}'
    err = [l for l in p.stderr.splitlines() if l.strip()]
    want_err = [
        'WARNING: kept-warning',
        'ERROR: kept-error',
        'DEBUG: shown-debug',
        'INFO: shown-info',
        'ERROR: shown-exception',
        'ERROR: shown-error-after-basic',
    ]
    assert err == want_err, f'stderr {err!r}, want {want_err!r}'
    # The gated calls must not leak anywhere.
    for dropped in ('dropped-debug', 'dropped-info', 'dropped-log',
                    'dropped-warning-after-basic'):
        assert dropped not in p.stderr and dropped not in p.stdout, \
            f'gated message {dropped!r} was emitted'


if __name__ == "__main__":
    test_logging_shim()
    print("PASS")
