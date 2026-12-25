# CODEGEN: class words print as integers in a list or on their own

`print([type(1), type("a")])` prints two numbers, and `print(object)` prints a
number too. A list of class words is a list of integers to
`mojo_repr_list_kinds`, and the standalone class word has the same fallback,
so neither names the class. CPython prints `<class 'int'>`, `<class 'str'>`,
and `<class 'type'>` (for `object`).

Next step: in the list repr kind walk and the scalar word repr, recognise a
builtin type handle (`mojo_is_builtin_type`) and a class-table tag / class
object (`mojo_is_classobj`, `_class_find`) and render the `<class 'NAME'>`
spelling (`mojo_builtin_type_repr` already has the builtin-handle form; add
the class-table/static-tag sibling rather than duplicating the text).
