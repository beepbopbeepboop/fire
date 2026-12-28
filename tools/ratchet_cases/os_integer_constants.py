# `os.<NAME>` integer constants are folded into the program as literals.
import os


def main():
    print(os.F_OK, os.R_OK, os.W_OK, os.X_OK)
    print(os.SEEK_SET, os.SEEK_CUR, os.SEEK_END)
    print(os.O_RDONLY, os.O_WRONLY, os.O_RDWR, os.O_CREAT, os.O_EXCL, os.O_TRUNC, os.O_APPEND)


main()
