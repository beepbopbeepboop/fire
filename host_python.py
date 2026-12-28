"""Where the host CPython lives, answered the same way by the Python compiler
and the self-hosted one.

Kept free of repo imports, so `tools/ratchet_cases/host_stdlib_dir.py` can
build it on its own."""
import subprocess


def _python3_stdlib_dir() -> str:
    """The stdlib directory of the `python3` on PATH, or '' when there is no
    `python3` or it cannot answer."""
    try:
        r = subprocess.run(
            ['python3', '-c', 'import sysconfig; print(sysconfig.get_path("stdlib"))'],
            capture_output=True, text=True)
        if r.returncode != 0:
            return ''
        return r.stdout.strip()
    except Exception:
        return ''


# At most one element, the answer of `host_stdlib_dir` (which may be '').
_host_stdlib_cache: list = []


def host_stdlib_dir() -> str:
    """The host CPython's standard library directory, or ''. One answer per
    process.

    Under CPython this is the running interpreter's own `sysconfig` answer.
    `sysconfig` is not compiled into the self-hosted binary (the call raises
    there), so that binary asks the `python3` on PATH instead."""
    # `len`, not `not`: compiled, `not` on a module-level list is a NULL test.
    if len(_host_stdlib_cache) == 0:
        found = ''
        try:
            import sysconfig
            found = sysconfig.get_path('stdlib')
        except Exception:
            found = _python3_stdlib_dir()
        _host_stdlib_cache.append(found or '')
    return _host_stdlib_cache[0]
