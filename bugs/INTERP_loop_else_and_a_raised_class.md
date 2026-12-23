# INTERP: a loop's `else` is not run, and `raise` of a user's class is not caught

Two programs `python3 fire.py run` answers unlike CPython, found while the
one-line bodies of the parser were compared (2026-12-23). Both are there with
bodies on lines of their own too.

    def main():
        for i in [1]:
            pass
        else:
            print("for else")          # not printed; the same after `while`

    class E(Exception):
        pass
    def f():
        try:
            raise E                    # MojoRaisedException, not caught
        except E:                      # `raise E()` is
            print("e")

- The `else` body: `execute_ForStmt` and `execute_WhileStmt` in
  `myinterpreter.py` have to run `node.else_body` when no `break` ended the loop.
- The class: `execute_RaiseStmt` makes an instance of a host exception class
  only; a user's class has to be called with no arguments first.

Each goes with a case in `test_interp_oracle.py`. The formal backend and its
object words answer both as CPython does.
