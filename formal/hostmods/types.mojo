"""types.mojo - the `types` module for the formal backend.

This module provides type objects for built-in types, similar to CPython's `types` module.
On the formal path, these are ADMITTED because they are type objects that have no
runtime representation - they are compile-time type descriptors.
"""

# ── the admitted type objects ────────────────────────────────────────────────
# These are ADMITTED because they are compile-time type descriptors with no
# runtime representation. The formal model cannot represent them as values,
# but they exist at compile time for type annotations and isinstance checks.

@admitted("type object for built-in functions")
def BuiltinFunctionType() -> auto:
    """`types.BuiltinFunctionType`: the type of built-in functions like `len`."""
    return _admitted("types.BuiltinFunctionType")

@admitted("type object for built-in methods")
def BuiltinMethodType() -> auto:
    """`types.BuiltinMethodType`: the type of built-in methods like `list.append`."""
    return _admitted("types.BuiltinMethodType")

@admitted("type object for C API capsules")
def CapsuleType() -> auto:
    """`types.CapsuleType`: the type of Capsule objects."""
    return _admitted("types.CapsuleType")

@admitted("type object for cell objects")
def CellType() -> auto:
    """`types.CellType`: the type of closure cell objects."""
    return _admitted("types.CellType")

@admitted("type object for class method descriptors")
def ClassMethodDescriptorType() -> auto:
    """`types.ClassMethodDescriptorType`: the type of class method descriptors."""
    return _admitted("types.ClassMethodDescriptorType")

@admitted("type object for code objects")
def CodeType() -> auto:
    """`types.CodeType`: the type of code objects."""
    return _admitted("types.CodeType")

@admitted("type object for coroutines")
def CoroutineType() -> auto:
    """`types.CoroutineType`: the type of coroutine objects."""
    return _admitted("types.CoroutineType")

@admitted("type object for dynamic class attributes")
def DynamicClassAttribute() -> auto:
    """`types.DynamicClassAttribute`: the type of dynamic class attributes."""
    return _admitted("types.DynamicClassAttribute")

@admitted("type object for ellipsis")
def EllipsisType() -> auto:
    """`types.EllipsisType`: the type of `Ellipsis`."""
    return _admitted("types.EllipsisType")

@admitted("type object for frame locals proxies")
def FrameLocalsProxyType() -> auto:
    """`types.FrameLocalsProxyType`: the type of frame locals proxies."""
    return _admitted("types.FrameLocalsProxyType")

@admitted("type object for frame objects")
def FrameType() -> auto:
    """`types.FrameType`: the type of frame objects."""
    return _admitted("types.FrameType")

@admitted("type object for functions")
def FunctionType() -> auto:
    """`types.FunctionType`: the type of user-defined functions."""
    return _admitted("types.FunctionType")

@admitted("type object for generators")
def GeneratorType() -> auto:
    """`types.GeneratorType`: the type of generator objects."""
    return _admitted("types.GeneratorType")

@admitted("type object for generic aliases")
def GenericAlias() -> auto:
    """`types.GenericAlias`: the type of generic aliases like `list[int]`."""
    return _admitted("types.GenericAlias")

@admitted("type object for getset descriptors")
def GetSetDescriptorType() -> auto:
    """`types.GetSetDescriptorType`: the type of getset descriptors."""
    return _admitted("types.GetSetDescriptorType")

@admitted("type object for lambda functions")
def LambdaType() -> auto:
    """`types.LambdaType`: the type of lambda functions."""
    return _admitted("types.LambdaType")

@admitted("type object for lazy imports")
def LazyImportType() -> auto:
    """`types.LazyImportType`: the type of lazy imports."""
    return _admitted("types.LazyImportType")

@admitted("type object for mapping proxies")
def MappingProxyType() -> auto:
    """`types.MappingProxyType`: the type of mapping proxies."""
    return _admitted("types.MappingProxyType")

@admitted("type object for member descriptors")
def MemberDescriptorType() -> auto:
    """`types.MemberDescriptorType`: the type of member descriptors."""
    return _admitted("types.MemberDescriptorType")

@admitted("type object for method descriptors")
def MethodDescriptorType() -> auto:
    """`types.MethodDescriptorType`: the type of method descriptors."""
    return _admitted("types.MethodDescriptorType")

@admitted("type object for methods")
def MethodType() -> auto:
    """`types.MethodType`: the type of bound methods."""
    return _admitted("types.MethodType")

@admitted("type object for method wrappers")
def MethodWrapperType() -> auto:
    """`types.MethodWrapperType`: the type of method wrappers like `__enter__`."""
    return _admitted("types.MethodWrapperType")

@admitted("type object for modules")
def ModuleType() -> auto:
    """`types.ModuleType`: the type of modules."""
    return _admitted("types.ModuleType")

@admitted("type object for None")
def NoneType() -> auto:
    """`types.NoneType`: the type of `None`."""
    return _admitted("types.NoneType")

@admitted("type object for NotImplemented")
def NotImplementedType() -> auto:
    """`types.NotImplementedType`: the type of `NotImplemented`."""
    return _admitted("types.NotImplementedType")

@admitted("type object for simple namespaces")
def SimpleNamespace() -> auto:
    """`types.SimpleNamespace`: the type of simple namespace objects."""
    return _admitted("types.SimpleNamespace")

@admitted("type object for traceback objects")
def TracebackType() -> auto:
    """`types.TracebackType`: the type of traceback objects."""
    return _admitted("types.TracebackType")

@admitted("type object for union types")
def UnionType() -> auto:
    """`types.UnionType`: the type of union types like `int | str`."""
    return _admitted("types.UnionType")

@admitted("type object for wrapper descriptors")
def WrapperDescriptorType() -> auto:
    """`types.WrapperDescriptorType`: the type of wrapper descriptors."""
    return _admitted("types.WrapperDescriptorType")

# ── the admitted functions ────────────────────────────────────────────────────

@admitted("get the original bases of a class")
def get_original_bases(cls) -> auto:
    """`types.get_original_bases(cls)`: returns the original bases of a class."""
    return _admitted("types.get_original_bases", cls)

@admitted("create a new class dynamically")
def new_class(name: str, bases: tuple, kwds: dict = {}, exec_body=None) -> auto:
    """`types.new_class(name, bases, kwds, exec_body)`: creates a new class."""
    return _admitted("types.new_class", name, bases, kwds, exec_body)

@admitted("prepare a class namespace")
def prepare_class(name: str, bases: tuple, kwds: dict = {}) -> auto:
    """`types.prepare_class(name, bases, kwds)`: prepares a class namespace."""
    return _admitted("types.prepare_class", name, bases, kwds)

@admitted("resolve base classes")
def resolve_bases(bases: tuple) -> auto:
    """`types.resolve_bases(bases)`: resolves base classes."""
    return _admitted("types.resolve_bases", bases)

# ── the admitted contract ────────────────────────────────────────────────────

ADMITTED_EXIT_STATUS = 125
"""The status an admitted call exits with."""

def _admitted(what: str, *args) -> int:
    """Refuse to answer, naming the contract that would have to be trusted."""
    printf("types: %s is an ADMITTED contract on this target\n", what)
    printf("types: this image does not have these type objects; the answer is\n")
    printf("types: not computed, and no number here is a type object.\n")
    exit(ADMITTED_EXIT_STATUS)
    return 0

@admitted("type object for built-in functions")
def BuiltinFunctionType() -> auto:
    return _admitted("types.BuiltinFunctionType")

# Re-export the admitted type objects with @admitted decorator for each
# The above definitions are all admitted and exit with ADMITTED_EXIT_STATUS