# CODEGEN: an exception as a value is its text, so nothing can ask for its class

The gimple backend raises a builtin exception, and one of a class derived from
one, as a type tag and a message. What `except .. as e` and `x = KeyError("k")`
bind is the message, a `char *`. All of these are False, silently, where CPython
says True (measured 2026-12-23, `fire.py build` without `--formal`):

    try:
        raise KeyError("k")
    except Exception as e:
        isinstance(e, KeyError)     # with the class named or in a variable
        type(e) is KeyError
    x = ValueError("q")
    isinstance(x, ValueError)

`raise x`, where `x` is such a variable and not the name of the handler, raises
the text without its class: `except RuntimeError` does not take it.

`mojo_exc_text_new` (`runtime/fire_runtime.c`) already allocates a header before
the message, with the arguments in it.

Next step: put the type tag in that header, and give the runtime one function
from a word to that tag, which checks that the word is a registered exception
text. `_isinstance_word` and the lowering of `type(e)` and `raise x` then ask
it; the subclass test is the one the handlers use. The cases belong in
`test_isinstance_class_value.py`.

## Smaller things seen beside it

- `print([type(1), type("a")])` prints two numbers: a list of class words is a
  list of integers to `mojo_repr_list_kinds`. `print(object)` prints a number
  too.
- `MOJO_CORO=cpp` (`mojo/backend_gimple/cpp_core.py`, its own `isinstance`) takes
  the class by its spelling, so inside a coroutine compiled that way
  `isinstance(x, cls)` with a variable is False. The default lowering is right.
