"""contextvars module for formal backend.

This module provides a minimal model of CPython's `contextvars` module for the
formal backend. Only the `ContextVar` type is declared, as a struct with no
fields (the actual implementation is admitted as a host contract).

The formal backend admits `contextvars` as a host module with contracts for
its operations, but the type itself needs to be declared so that code importing
it can type-check.
"""

struct ContextVar:
    """Context variable type — a handle to a context-local value.

    The formal backend does not implement context variable semantics; this
    struct exists only to satisfy type checking for code that declares
    `var x: ContextVar[T]` or uses `ContextVar` in type annotations.
    """
    pass
