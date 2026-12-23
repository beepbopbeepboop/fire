# CODEGEN: link mode mixes up two classes of one name when one is imported

Found 2026-12-22, once the stdlib dylib linked here again and ordinary
`fire.py build` took the link-mode path. Both shapes fail the same way on
de55ec717. CPython is the oracle.

## 1. Two imported dataclasses of one name: a default of the wrong class

`a.py` has `@dataclass class K: x: int = 1; y: float = 0.5`; `b.py` has
`@dataclass class K: name: str = "b"; x: float = 9.5; z: int = 4`.

```python
import a
from b import K
k = K()
print(k.name, k.x, k.z)     # CPython: b 9.5 4    built program: b b 4
```

## 2. An aliased import beside a local class of the same name: does not link

```python
from h import K as Q        # h.K has __init__(self, a, b=2.5) and tot()
class K:
    def __init__(self):
        self.z = 1
print(Q(1.5).tot(), K().z)  # CPython: 4.0 1      ld: symbol(s) not found
```

## 3. Related: an inherited method's float result prints as an int

`class Mine(Base)` in the main file, `Base` imported, `get` returning
`self.w * 2`, `twice` returning `self.get() * 2`: `Mine(0.5).twice()` prints `2`
where CPython prints `2.0`.

## Next step

The names a link-mode unit uses for closure classes come from
`_gmp_assign_struct_cnames` (`mojo/backend_gimple/module_gen.py`). Read the generated
C of shape 1 for the field defaults looked up under the bare name `K`, and of shape 2
for the undefined symbol. `test_import_class_name_collision.py` is where the cases go.
