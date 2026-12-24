# INTERP: a class of the program inherits nothing from a class of a Python module

`python3 fire.py run` keeps the classes of the program (`MojoClass`) apart from
those the host's Python has. A base of the second kind is evaluated in
`execute_StructDef` (`python_bases` in `myinterpreter.py`) and then used only if
it is an exception or the class has keyword arguments. Its methods are not
found, by the instance or by `super()` (found 2026-12-23):

    from string import Template
    class T(Template):
        def substitute(self, **kw):
            return "<" + super().substitute(**kw) + ">"
    print(T("a $x").substitute(x=1))      # AttributeError, CPython: <a 1>

The same goes for a class from a `.py` module beside the program.

Next step: when `python_bases` holds a class that is not `object`, a Protocol
or an exception, make a host class with `types.new_class`, as the branch for
keyword arguments already does, with the program's methods as functions that
call the interpreter, and let `_MojoSuper` go on in its `__mro__`. The case
belongs in `test_interp_oracle.py`.
