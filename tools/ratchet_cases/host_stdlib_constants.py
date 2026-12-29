# Constants the compiler folds from the host: `stat.S_*` and the `opcode`
# tables. The self-hosted compiler has neither host module.
import opcode
import stat


def main():
    print(stat.S_IRWXG | stat.S_IRWXO, stat.S_IFDIR, stat.S_IFDOOR)
    ops = opcode.opmap
    print(ops['LOAD_FAST'], len(ops))
    special = opcode._specialized_opmap
    print(special['BINARY_OP_ADD_INT'], len(special))


main()
