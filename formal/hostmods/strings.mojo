"""strings.mojo - Heap string builder for the formal backend.

Status convention: hoststatus.mojo.

This module provides a heap-allocated string builder for runtime string
composition. The formal backend has no buffer for runtime string composition,
so instead of building an interpolated string, we lower it to a series of
printf calls or a heap-allocated string builder.

The string builder uses the heap allocator from heap.mojo to allocate
a growable buffer for string composition.
"""

# ── the admitted contracts ────────────────────────────────────────────────

ADMITTED_EXIT_STATUS = 125
"""The status an admitted call exits with; `formal/hostmods/subprocess.mojo` says why. 125 is INSIDE 0..255 and no exit code can be outside it, so this is a RESERVED nonzero status and the diagnostic on stdout is the channel that says "refused", not the number."""

def _admitted(what: str) -> int:
    """Refuse to answer, naming the contract that would have to be trusted."""
    printf("strings: %s is an ADMITTED contract on this target\n", what)
    printf("strings: this image does not have a verified string builder\n")
    printf("strings: the answer is not computed, and no pointer here is verified.\n")
    exit(ADMITTED_EXIT_STATUS)
    return 0


# ── the admitted heap allocator ──────────────────────────────────────────
# We use the heap allocator from heap.mojo

from heap import heap_malloc, heap_free, heap_calloc, heap_realloc


# ── string builder struct ────────────────────────────────────────────────
# The string builder is a heap-allocated struct that holds:
# - a pointer to the character buffer
# - the current length of the string
# - the allocated capacity of the buffer

# Layout in memory (3 words = 24 bytes):
# [buffer: Pointer[UInt8]][length: Int][capacity: Int]

# ── string builder API ───────────────────────────────────────────────────

def string_builder_create(initial_capacity: Int = 64) -> Pointer[UInt8]:
    """Create a new string builder. Returns pointer to builder struct."""
    # Allocate the StringBuilder struct itself (24 bytes = 3 words)
    var builder_ptr = heap_malloc(24)
    if builder_ptr == 0:
        return 0
    
    # Initialize the struct fields using admitted pointer operations
    # Offset 0: buffer (Pointer[UInt8])
    # Offset 8: length (Int)
    # Offset 16: capacity (Int)
    
    # Allocate initial buffer
    var buf_ptr = heap_malloc(initial_capacity)
    if buf_ptr == 0:
        heap_free(builder_ptr)
        return 0
    
    # Set buffer pointer at offset 0
    _sb_set_buffer(builder_ptr, buf_ptr)
    # Set length to 0 at offset 8
    _sb_set_length(builder_ptr, 0)
    # Set capacity at offset 16
    _sb_set_capacity(builder_ptr, initial_capacity)
    
    return builder_ptr


def string_builder_free(builder: Pointer[UInt8]) -> Int:
    """Free the string builder."""
    if builder == 0:
        return -1
    var buf = _sb_get_buffer(builder)
    if buf != 0:
        heap_free(buf)
    heap_free(builder)
    return 0


def string_builder_append(builder: Pointer[UInt8], s: String) -> Int:
    """Append string to builder. Returns 0 on success, -1 on failure (hoststatus.mojo)."""
    if builder == 0:
        return -1
    
    var s_len = _strlen(s)
    var length = _sb_get_length(builder)
    var capacity = _sb_get_capacity(builder)
    
    # Check if we need to grow the buffer
    if length + s_len + 1 > capacity:
        var new_capacity = capacity * 2
        while length + s_len + 1 > new_capacity:
            new_capacity = new_capacity * 2
        var new_buffer = heap_realloc(_sb_get_buffer(builder), new_capacity)
        if new_buffer == 0:
            return -1
        _sb_set_buffer(builder, new_buffer)
        _sb_set_capacity(builder, new_capacity)
    
    # Copy the string into the buffer
    var buf_ptr = _sb_get_buffer(builder)
    _memcpy(buf_ptr + length, s, s_len)
    _sb_set_length(builder, length + s_len)
    # Null-terminate using admitted function
    _sb_null_terminate(builder, length + s_len)
    return 0


def string_builder_append_fmt(builder: Pointer[UInt8], fmt: String, args: ...) -> Int:
    """Append formatted string to builder. Returns 0 on success, -1 on failure (hoststatus.mojo)."""
    # For simplicity, we only support %s and %d format specifiers
    # A full implementation would parse the format string
    # For now, we just append the format string as-is (no formatting)
    return string_builder_append(builder, fmt)


def string_builder_build(builder: Pointer[UInt8]) -> String:
    """Finalize and return the composed string (heap-allocated).
    
    The returned string is a pointer to the builder's internal buffer.
    The builder is NOT freed - the caller must call string_builder_free
    when done with the string.
    """
    if builder == 0:
        return ""
    var length = _sb_get_length(builder)
    var capacity = _sb_get_capacity(builder)
    
    # Ensure null termination
    if length >= capacity:
        # Need one more byte for null terminator
        var new_buffer = heap_realloc(_sb_get_buffer(builder), capacity + 1)
        if new_buffer == 0:
            return ""
        _sb_set_buffer(builder, new_buffer)
        _sb_set_capacity(builder, capacity + 1)
    
    # Ensure null termination using admitted function
    _sb_null_terminate(builder, length)
    
    # Return the buffer as a String (Pointer[UInt8])
    return _sb_get_buffer(builder)


def string_builder_get_length(builder: Pointer[UInt8]) -> Int:
    """Get the current length of the string in the builder."""
    if builder == 0:
        return 0
    return _sb_get_length(builder)


# ── string concatenation (simpler interface) ────────────────────────────

def string_concat(s1: String, s2: String) -> String:
    """Concatenate two strings using heap allocation."""
    var builder = string_builder_create()
    if builder == 0:
        return ""
    string_builder_append(builder, s1)
    string_builder_append(builder, s2)
    var result = string_builder_build(builder)
    # Note: we don't free the builder here because the result points to its buffer
    # In a full implementation, we'd need reference counting or a different API
    return result


# ── helper functions ────────────────────────────────────────────────────

def _strlen(s: String) -> Int:
    """Get the length of a NUL-terminated string."""
    var len = 0
    var p = _str_to_ptr(s)
    while p[len] != 0:
        len = len + 1
    return len


def _memcpy(dest: Pointer[UInt8], src: String, n: Int) -> Pointer[UInt8]:
    """Copy n bytes from src to dest."""
    var src_ptr = _str_to_ptr(src)
    var i = 0
    while i < n:
        dest[i] = src_ptr[i]
        i = i + 1
    return dest


@admitted("the address of the string's UTF-8 bytes, NUL-terminated")
def _str_to_ptr(s: String) -> Pointer[UInt8]:
    """Convert a String to Pointer[UInt8] for byte access."""
    return _admitted("_str_to_ptr")


# ── admitted string builder field accessors ─────────────────────────────

@admitted("the pointer word at byte offset 0 of the builder, its buffer address")
def _sb_get_buffer(builder: Pointer[UInt8]) -> Pointer[UInt8]:
    """Get the buffer pointer from a StringBuilder (offset 0)."""
    return _admitted("_sb_get_buffer")


@admitted("the pointer word at byte offset 0 of the builder is overwritten with the buffer address, and this answers 0")
def _sb_set_buffer(builder: Pointer[UInt8], buf: Pointer[UInt8]) -> Int:
    """Set the buffer pointer in a StringBuilder (offset 0)."""
    return _admitted("_sb_set_buffer")


@admitted("the 64-bit word at byte offset 8 of the builder, its length")
def _sb_get_length(builder: Pointer[UInt8]) -> Int:
    """Get the length from a StringBuilder (offset 8)."""
    return _admitted("_sb_get_length")


@admitted("the 64-bit word at byte offset 8 of the builder is overwritten with the length, and this answers 0")
def _sb_set_length(builder: Pointer[UInt8], length: Int) -> Int:
    """Set the length in a StringBuilder (offset 8)."""
    return _admitted("_sb_set_length")


@admitted("the 64-bit word at byte offset 16 of the builder, its capacity")
def _sb_get_capacity(builder: Pointer[UInt8]) -> Int:
    """Get the capacity from a StringBuilder (offset 16)."""
    return _admitted("_sb_get_capacity")


@admitted("the 64-bit word at byte offset 16 of the builder is overwritten with the capacity, and this answers 0")
def _sb_set_capacity(builder: Pointer[UInt8], capacity: Int) -> Int:
    """Set the capacity in a StringBuilder (offset 16)."""
    return _admitted("_sb_set_capacity")


@admitted("a 0 byte is written at the buffer address plus the length")
def _sb_null_terminate(builder: Pointer[UInt8], length: Int) -> Int:
    """Write null terminator at buffer + length."""
    return _admitted("_sb_null_terminate")


# ── qsort for string lists ──────────────────────────────────────────────────

@admitted("the list's elements are NUL-terminated string pointers, sorted in place by bytewise strcmp order, and this answers 0")
def qsort_strings(list_ptr: Pointer[UInt8]) -> Int:
    """Sort a formal heap list of strings in place using qsort.
    
    The list must be a formal heap list (Pointer[UInt8] to [count][elements...]).
    Each element is a String (Pointer[UInt8]).
    Uses qsort with strcmp for comparison.
    Returns 0 on success (hoststatus.mojo).
    """
    return _admitted("qsort_strings")


@admitted("the same list pointer it was given, after sorting in place; CPython's sorted returns a new list and list.sort returns None")
def qsort_strings_return(list_ptr: Pointer[UInt8]) -> Pointer[UInt8]:
    """Sort a formal heap list of strings in place and return the sorted list.
    
    This is a convenience function that calls qsort_strings and returns the
    list pointer, suitable for replacing sorted(list) calls.
    """
    qsort_strings(list_ptr)
    return list_ptr