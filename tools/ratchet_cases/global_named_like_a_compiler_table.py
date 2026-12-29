# A user global sharing its name with one of the compiler's own set tables is
# an ordinary dict: it was declared with the table's type and refused.
_CMP_OPS = {"<=": "le", "<": "lt"}


def op(k):
    if k in _CMP_OPS:
        return _CMP_OPS[k]
    return "?"


print(op("<"), op("x"), len(_CMP_OPS))
