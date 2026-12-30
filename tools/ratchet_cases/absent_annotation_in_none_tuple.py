# An absent annotation is the word 0 compiled, which is not found in a tuple
# display holding None: `rt in (None, 'None')` was False for an unannotated
# function, so the self-built compiler refused `async def coro(): pass` as a
# coroutine whose returns disagree (test_async_case.py).
class Fn:
    def __init__(self, return_type):
        self.return_type = return_type


def as_str(v) -> str:
    return v


def is_void(fn) -> bool:
    rt = fn.return_type
    return not rt or as_str(rt) == 'None'


def main():
    for f in [Fn(None), Fn('None'), Fn('int')]:
        print(is_void(f))


main()
