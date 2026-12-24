# The result of a function value has the wrong number kind

Found 2026-12-23; both print the same before `3abfcddb7`. Exit 0, no message.

1. A lambda whose body is `/` of its parameter, in a generator:

   ```python
   def gen():
       h = lambda x: x / 2
       r = h(5)
       yield r          # CPython 2.5, compiled 2
       yield r + 1      # CPython 3.5, compiled 3
   for v in gen():
       print(v)
   ```

   The yield kind of `r` is not found, so `r` is an integer slot. `coro._yield_kind` types a
   lambda's body without its parameters (`_lambda_ret_kind`), and does not say that `/` is a
   float whatever its operands are. `yield (lambda: 1.5)()`-like bodies are right.
   Next step: answer `d` for a `/` in `coro._yield_kind` when no operand can be an object
   with its own `__truediv__`, and compare the generator runner before and after.

2. A list of functions with different results:

   ```python
   def half(x):
       return x / 2
   fs = [half, abs]
   print(fs[1](-3))     # CPython 3, compiled 3.0
   ```

   The list records one result type, the one of its first function, and every call through it
   is read as a `double` (`_callable_ret_types` in `emit_calls._lower_fnptr_call_value`). `[float,
   ord, len]` is right (`float_of_a_string` in `test_codegen_float_function_value.py`), so
   the join is only missing for some elements. Next step: record a result type for the list only
   when every element has it; a call of unknown type already keeps the box and its kind.
