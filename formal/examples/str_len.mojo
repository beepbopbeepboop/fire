# `len` over a string literal: the length is a byte count the image stores
# next to the characters, so the call is a load and an add rather than
# arithmetic. (Binary `a + b` on two strings is lowered onto the runtime
# string buffer; this example pins the length read over a literal.)
def str_len(n):
    a = "hello"
    return len(a)
