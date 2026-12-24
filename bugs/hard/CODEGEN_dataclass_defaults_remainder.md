SPLIT: CODEGEN_dataclass_defaults_remainder-part1, CODEGEN_dataclass_defaults_remainder-part2, CODEGEN_dataclass_defaults_remainder-part3, CODEGEN_dataclass_defaults_remainder-part4, CODEGEN_dataclass_defaults_remainder-part5, CODEGEN_dataclass_defaults_remainder-part6, CODEGEN_dataclass_defaults_remainder-part7, CODEGEN_dataclass_defaults_remainder-part8

# CODEGEN: dataclass and class-body defaults that are still wrong

Measured 2026-12-22, after omitted dataclass fields began to take their int, float, bool, str,
None, `field(default=)` and `field(default_factory=list/dict/set)` defaults
(`test_codegen_dataclass_defaults.py`). None of these printed the right answer before that either.
"Per file" is the build in which each module is its own object:
`test_codegen_imported_method_none_return.run_per_file`. "Whole program" is `compile_to_gimple`
with `do_imports=True`.

All classes below are `@dataclass class D:` with `x: int` first, unless they say otherwise.

| # | program | CPython | compiled | build |
|---|---|---|---|---|
| 2 | `y: float = 2`, `print(D(1).y)` | `2` | `2.0` | all |
| 3 | `K = 1.25` / `y: float = K`, class in another file | `1.25` | gcc: conflicting types for `_classattr_D__y` | whole program |
| 4 | `y: int = 7`, class in another file, `D.y = 9`, `print(D(1).y)` | `7` | `9` | whole program |
| 7 | `y: float = 2.5`, `print(D.y)` (the class, not an instance) | `2.5` | `0.0` | all |
| 8 | no decorator: `class C:` / `f = 2.5`, `print(C().f)` | `2.5` | `0.0` | all |
| 9 | `import helper` / `helper.D(1)` | works | `NotImplementedError: helper.D: module 'helper' is not compiled into this binary` | per file |
| 10 | class in another file, `print(D(1))`, `D(1) == D(1)` | fields, `True` | `<main.D object>`, `False` | per file |
| 11 | class in another file, `v = d.y` is None passed to an imported function that asks `v is None` | `True` | `False` | per file |
| 12 | `N = [0]`, `def mk(): N[0] += 1; return 40 + N[0]`, `Y = mk()`, `print(Y)` (no dataclass needed) | `41` | `40` | all |

## Causes and next steps

- 2: the field is a C `double`, which has no int. `int | float` and `float | None` fields are the
  tagged word (`types.is_boxed_number_ann`); a plain `float` stays a double for speed, so the
  next step is to let the exact solve (`mojo/tsolve/exact.py`) say which `float` fields ever
  receive an int, and to make only those the word.
- 3, 7, 8: `module_gen._gmp_class_attr_globals` declares a float class attribute `int64_t` and
  initialises nothing. Declare it `double` and add the initialiser; `_init_<S>` then copies it
  (its type equals the field's) and `D.y` reads it.
- 4: `emit_calls._class_attr_rebound` looks at the statements of one unit. In a whole program the
  assignment is in another module's statements, so `_init_D` still copies the class attribute.
- 9: the module-marker constructor path looks for `D.__init__`, and a dataclass has none.
- 10: the importer has no synthesised `__repr__`/`__eq__` of the class.
- 11: the parameter's None is the box in the caller and the word 0 in the callee.
- 12: `return 40 + N[0]` reads the element as it was before `N[0] += 1`; the cause is not looked
  into. It is here because `y: int = mk()` shows it.

## Status

2026-12-22: `float | None`, `__post_init__(self)` and any `default_factory` work in every build
(rows `float_or_none`, `post_init`, `factories` of the test). A `__post_init__` that takes `InitVar`
parameters is still not called (`funcs_shared.has_post_init` answers False for it): the constructor
does not pass an `InitVar` argument on.
