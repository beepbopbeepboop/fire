"""runtime_helpers — formal-compatible replacements for gimple runtime functions.

The gimple runtime's MojoList functions (mojo_list_len, mojo_list_get, 
mojo_list_append, etc.) expect the gimple runtime's MojoList C struct layout,
which is incompatible with the formal backend's heap list implementation.

This module provides formal-compatible versions that work with the formal
backend's heap list layout (see formal/hostmods/heap.mojo).
"""

# ── the admitted contracts ────────────────────────────────────────────────

ADMITTED_EXIT_STATUS = 125
"""The status an admitted call exits with; `formal/hostmods/subprocess.mojo` says why. 125 is INSIDE 0..255 and no exit code can be outside it, so this is a RESERVED nonzero status and the diagnostic on stdout is the channel that says "refused", not the number."""

def _admitted(what: str) -> int:
    """Refuse to answer, naming the contract that would have to be trusted."""
    printf("runtime_helpers: %s is an ADMITTED contract on this target\n", what)
    printf("runtime_helpers: this image does not have a verified runtime helper\n")
    printf("runtime_helpers: the answer is not computed, and no pointer here is verified.\n")
    exit(ADMITTED_EXIT_STATUS)
    return 0


from heap import list_alloc, list_len, list_get, list_append, heap_free


# ── Formal heap list replacements for gimple runtime functions ─────────────

@admitted("the length of the formal heap list is the 64-bit count word at byte offset 0 of the blob")
def mojo_list_len(ptr: Pointer[UInt8]) -> Int:
    """Get length of formal heap list.
    
    Replaces gimple runtime's mojo_list_len which expects gimple's MojoList*.
    This version works with formal's heap list layout:
    [count_ptr: Pointer[Int]][elements_ptr: Pointer[Int]]
    """
    return list_len(ptr)


@admitted("element index is the 64-bit word at byte offset 8 plus 8 times index of the blob")
def mojo_list_get(ptr: Pointer[UInt8], index: Int) -> Int:
    """Get element from formal heap list.
    
    Replaces gimple runtime's mojo_list_get which expects gimple's MojoList*.
    """
    return list_get(ptr, index)


@admitted("value is stored at the element slot named by the count word, and the count word is incremented by one")
def mojo_list_append(ptr: Pointer[UInt8], value: Int) -> Int:
    """Append to formal heap list.
    
    Replaces gimple runtime's mojo_list_append which expects gimple's MojoList*.
    """
    return list_append(ptr, value)


@admitted("a blob of 8 plus 8 times capacity bytes whose count word at byte offset 0 is 0")
def mojo_list_alloc(capacity: Int) -> Pointer[UInt8]:
    """Allocate new formal heap list.
    
    Replaces gimple runtime's mojo_list_alloc which allocates gimple's MojoList*.
    """
    return list_alloc(capacity)


@admitted("the blob is deallocated through libc free, and this answers 0")
def mojo_list_free(ptr: Pointer[UInt8]) -> Int:
    """Free formal heap list.
    
    Replaces gimple runtime's mojo_list_free which frees gimple's MojoList*.
    """
    return heap_free(ptr)


# ── Additional helpers ─────────────────────────────────────────────────────

@admitted("the blob stores no capacity word, so this answers the sentinel -1")
def mojo_list_capacity(ptr: Pointer[UInt8]) -> Int:
    """Get capacity of formal heap list."""
    # Formal heap list layout: [count_ptr][elements_ptr]
    # elements_ptr points to an array with capacity elements
    # We can't directly get capacity from the formal heap list,
    # but we can infer it if needed. For now, return a sentinel.
    return -1


@admitted("the 64-bit count word at byte offset 0 is set to 0, and this answers 0")
def mojo_list_clear(ptr: Pointer[UInt8]) -> Int:
    """Clear formal heap list (set count to 0)."""
    var count_ptr = _ptr_to_int_ptr(ptr)
    count_ptr[0] = 0
    return 0


@admitted("the same address, read as 64-bit signed integer words")
def _ptr_to_int_ptr(ptr: Pointer[UInt8]) -> Pointer[Int]:
    """Convert Pointer[UInt8] to Pointer[Int]."""
    return _admitted("_ptr_to_int_ptr")


# ── Compatibility aliases ──────────────────────────────────────────────────

# These provide the exact same names as the gimple runtime exports,
# so existing code using `mojo_list_len` etc. will work without changes.
# The formal backend will resolve these through the host module system.

# Note: The actual gimple runtime functions have different signatures
# (they take MojoList* which is a single pointer to a struct with
# inline flexible array). Our versions take Pointer[UInt8] which is
# the formal heap list pointer. The difference is handled by the
# formal backend's type system - when a call to mojo_list_len is
# resolved through the host module, it uses this signature.