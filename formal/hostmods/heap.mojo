"""heap.mojo - Heap allocator for the formal backend.

Status convention: hoststatus.mojo.

This module provides a simple heap allocator using libc's malloc/free.
On the formal path, all values are single 64-bit words in frame scratch,
which is reclaimed on function return. For containers that need to outlive
their creating function (returned containers, global state), we need a
heap allocator.

This module uses ADMITTED contracts because the formal target cannot
verify the correctness of malloc/free - it assumes the host libc provides
correct implementations.
"""

# ── the admitted contracts ────────────────────────────────────────────────

ADMITTED_EXIT_STATUS = 125
"""The status an admitted call exits with; `formal/hostmods/subprocess.mojo` says why. 125 is INSIDE 0..255 and no exit code can be outside it, so this is a RESERVED nonzero status and the diagnostic on stdout is the channel that says "refused", not the number."""

def _admitted(what: str) -> int:
    """Refuse to answer, naming the contract that would have to be trusted."""
    printf("heap: %s is an ADMITTED contract on this target\n", what)
    printf("heap: this image does not have a verified heap allocator\n")
    printf("heap: the answer is not computed, and no pointer here is verified.\n")
    exit(ADMITTED_EXIT_STATUS)
    return 0


# ── the heap allocator ────────────────────────────────────────────────────

def malloc(size: Int) -> Pointer[UInt8]:
    """Allocate `size` bytes from the heap.

    ADMITTED: the formal target uses the host's libc malloc.
    The returned pointer is valid until freed with `free()`.
    Returns 0 (null) on allocation failure.
    """
    return _malloc_admitted(size)


def free(ptr: Pointer[UInt8]) -> Int:
    """Free a heap allocation.

    ADMITTED: the formal target uses the host's libc free.
    Returns 0 on success (hoststatus.mojo). Behavior is undefined if `ptr` was not
    returned by `malloc()`, `calloc()`, or `realloc()`.
    """
    return _free_admitted(ptr)


def calloc(count: Int, size: Int) -> Pointer[UInt8]:
    """Allocate `count * size` bytes, zero-initialized.

    ADMITTED: the formal target uses the host's libc calloc.
    Returns 0 (null) on allocation failure.
    """
    return _calloc_admitted(count, size)


def realloc(ptr: Pointer[UInt8], size: Int) -> Pointer[UInt8]:
    """Resize a heap allocation.

    ADMITTED: the formal target uses the host's libc realloc.
    Returns 0 (null) on allocation failure; original pointer is unchanged.
    """
    return _realloc_admitted(ptr, size)


# ── admitted implementations ──────────────────────────────────────────────

@admitted("a block of at least size bytes, writable, valid until freed, and NULL when the request cannot be satisfied")
def _malloc_admitted(size: Int) -> Pointer[UInt8]:
    """Libc malloc - allocate uninitialized memory."""
    return _admitted("malloc")


@admitted("libc free deallocates a block from malloc, calloc or realloc and returns nothing; this model answers 0")
def _free_admitted(ptr: Pointer[UInt8]) -> Int:
    """Libc free - deallocate memory."""
    return _admitted("free")


@admitted("a block of count times size bytes, all zeroed, and NULL when the request cannot be satisfied")
def _calloc_admitted(count: Int, size: Int) -> Pointer[UInt8]:
    """Libc calloc - allocate zero-initialized memory."""
    return _admitted("calloc")


@admitted("a resize of the block in place or elsewhere, preserving the first min(old, new) bytes, and NULL when the request cannot be satisfied")
def _realloc_admitted(ptr: Pointer[UInt8], size: Int) -> Pointer[UInt8]:
    """Libc realloc - resize allocation."""
    return _admitted("realloc")


# ── memory utilities ──────────────────────────────────────────────────────

def memset(ptr: Pointer[UInt8], value: Int, size: Int) -> Pointer[UInt8]:
    """Fill memory with a byte value. ADMITTED: uses libc memset."""
    return _memset_admitted(ptr, value, size)


def memcpy(dest: Pointer[UInt8], src: Pointer[UInt8], size: Int) -> Pointer[UInt8]:
    """Copy memory. ADMITTED: uses libc memcpy."""
    return _memcpy_admitted(dest, src, size)


@admitted("size bytes filled with the low 8 bits of value, returning the pointer")
def _memset_admitted(ptr: Pointer[UInt8], value: Int, size: Int) -> Pointer[UInt8]:
    return _admitted("memset")


@admitted("size bytes copied from src to dest, returning dest")
def _memcpy_admitted(dest: Pointer[UInt8], src: Pointer[UInt8], size: Int) -> Pointer[UInt8]:
    return _admitted("memcpy")


# ── wrapper functions for formal backend export ───────────────────────────
# The formal backend does not export C library symbols (malloc, free, etc.)
# These wrappers provide the same functionality with names that will be exported.

def heap_malloc(size: Int) -> Pointer[UInt8]:
    """Allocate `size` bytes from the heap (exportable wrapper)."""
    return malloc(size)


def heap_free(ptr: Pointer[UInt8]) -> Int:
    """Free a heap allocation (exportable wrapper)."""
    return free(ptr)


def heap_calloc(count: Int, size: Int) -> Pointer[UInt8]:
    """Allocate `count * size` bytes, zero-initialized (exportable wrapper)."""
    return calloc(count, size)


def heap_realloc(ptr: Pointer[UInt8], size: Int) -> Pointer[UInt8]:
    """Resize a heap allocation (exportable wrapper)."""
    return realloc(ptr, size)


# ── low-level pointer operations (admitted) ───────────────────────────────

@admitted("the same address, read as 64-bit signed integer words")
def _ptr_to_int_ptr(ptr: Pointer[UInt8]) -> Pointer[Int]:
    """Convert a Pointer[UInt8] to Pointer[Int] for count access."""
    return _admitted("_ptr_to_int_ptr")


@admitted("the address plus offset bytes")
def _ptr_add(ptr: Pointer[UInt8], offset: Int) -> Pointer[UInt8]:
    """Add an offset (in bytes) to a pointer."""
    return _admitted("_ptr_add")


@admitted("the address plus offset 64-bit elements of 8 bytes each")
def _int_ptr_add(ptr: Pointer[Int], offset: Int) -> Pointer[Int]:
    """Add an offset (in elements) to an int pointer."""
    return _admitted("_int_ptr_add")


# ── list blob helpers ─────────────────────────────────────────────────────

def list_count_ptr(ptr: Pointer[UInt8]) -> Pointer[Int]:
    """Get the count pointer from a list blob."""
    return _ptr_to_int_ptr(ptr)


def list_elements_ptr(ptr: Pointer[UInt8]) -> Pointer[Int]:
    """Get the elements pointer from a list blob (offset 8 bytes = 1 word)."""
    var count_ptr = _ptr_to_int_ptr(ptr)
    return _int_ptr_add(count_ptr, 1)


def list_get(ptr: Pointer[UInt8], index: Int) -> Int:
    """Get an element from a list blob."""
    var elements = list_elements_ptr(ptr)
    return elements[index]


def list_set(ptr: Pointer[UInt8], index: Int, value: Int) -> Int:
    """Set an element in a list blob."""
    var elements = list_elements_ptr(ptr)
    elements[index] = value
    return 0


def list_append(ptr: Pointer[UInt8], value: Int) -> Int:
    """Append an element to a list blob."""
    var count_ptr = _ptr_to_int_ptr(ptr)
    var count = count_ptr[0]
    var elements = list_elements_ptr(ptr)
    elements[count] = value
    count_ptr[0] = count + 1
    return 0


def list_len(ptr: Pointer[UInt8]) -> Int:
    """Get the length of a list blob."""
    var count_ptr = _ptr_to_int_ptr(ptr)
    return _list_count_get(count_ptr)


def list_count_get(ptr: Pointer[UInt8]) -> Int:
    """Get the count from a list blob."""
    var count_ptr = _ptr_to_int_ptr(ptr)
    return _list_count_get(count_ptr)


def list_count_set(ptr: Pointer[UInt8], value: Int) -> Int:
    """Set the count in a list blob."""
    var count_ptr = _ptr_to_int_ptr(ptr)
    _list_count_set(count_ptr, value)
    return 0


def list_alloc(capacity: Int) -> Pointer[UInt8]:
    """Allocate a list blob on the heap with given element capacity.
    
    Returns a pointer to a heap-allocated [count][elements...] blob.
    The blob is initialized with count = 0.
    """
    # List blob layout: [count: Int][elements...]
    var total_bytes = 8 + capacity * 8  # count + elements
    var ptr = heap_malloc(total_bytes)
    if ptr != 0:
        # Initialize count to 0
        list_count_set(ptr, 0)
    return ptr


@admitted("the 64-bit signed word the count pointer addresses, the list's count")
def _list_count_get(count_ptr: Pointer[Int]) -> Int:
    """Get the count value from a count pointer."""
    return _admitted("_list_count_get")


@admitted("the 64-bit signed word the count pointer addresses is overwritten with value, and this answers 0")
def _list_count_set(count_ptr: Pointer[Int], value: Int) -> Int:
    """Set the count value in a count pointer."""
    return _admitted("_list_count_set")


# ── string concatenation ────────────────────────────────────────────────

def string_concat(s1: String, s2: String) -> String:
    """Concatenate two strings using heap allocation."""
    return _string_concat_admitted(s1, s2)


# ── admitted implementations ────────────────────────────────────────────

@admitted("a newly allocated NUL-terminated UTF-8 string of s1 followed by s2, aliasing neither")
def _string_concat_admitted(s1: String, s2: String) -> String:
    return _admitted("_string_concat")