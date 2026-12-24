# INTERP: the `else` of a `try` is not run, and `raise` of a user's class is not caught

Two programs `python3 fire.py run` answers unlike CPython, found while the
one-line bodies of the parser were compared (2026-12-23). Both are there with
bodies on lines of their own too.

    def main():
        try:
            pass
        except ValueError:
            pass
        else:
            print("try else")          # not printed

    class E(Exception):
        pass
    def f():
        try:
            raise E                    # MojoRaisedException, not caught
        except E:                      # `raise E()` is
            print("e")

- The `else` body: `_execute_try_stmt_inner` in `myinterpreter.py` has to run
  `node.else_body` when the body raised nothing.
- The class: `execute_RaiseStmt` makes an instance of a host exception class
  only; a user's class has to be called with no arguments first.

Each goes with a case in `test_interp_oracle.py`. The formal backend and its
object words answer both as CPython does.
