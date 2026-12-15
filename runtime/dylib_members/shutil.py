# Surgical `shutil` member for the monolithic stdlib dylib (see
# `CPYTHON_DYLIB_MODULES` in build_stdlib_dylib.py): argparse's
# `HelpFormatter.__init__` is the only consumer in the link, and only
# for `get_terminal_size().columns`. The host Lib/shutil.py is not
# load-safe here (its toplevel reads `os.stat_result` through a module
# marker), so this minimal source provides just that entry point.
#
# CPython's order is ioctl, then COLUMNS/LINES, then the fallback. The
# compiled world has no ioctl terminal-size binding, and a Python-mode
# `from std.os import getenv` resolves to the missing runtime name
# `mojo_getenv` (a separate locus), so this shim answers the fallback
# directly — the same answer CPython gives off-terminal with
# COLUMNS/LINES unset, which is every harness this dylib serves.

class _TerminalSize(object):
    def __init__(self, columns, lines):
        self.columns = columns
        self.lines = lines


def get_terminal_size(fallback=(80, 24)):
    return _TerminalSize(fallback[0], fallback[1])
