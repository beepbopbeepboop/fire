"""A keyword argument that skips a defaulted parameter, on a re-exported function."""
import _reexport_kw_module as r


def main():
    r.pair(1, text="int64_t")
    r.pair(2)
    r.pair(3, True, "x")


main()
