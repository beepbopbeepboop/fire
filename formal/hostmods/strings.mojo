"""strings.mojo - Heap string builder for the formal backend.

This module provides a heap-allocated string builder for runtime string
composition. The formal backend has no buffer for runtime string composition,
so instead of building an interpolated string, we lower it to a series of
printf calls or a heap-allocated string builder.

The string builder uses the heap allocator from heap.mojo to allocate
a growable buffer for string composition.
"""

# ── the admitted heap allocator ──────────────────────────────────────────
# We use the heap allocator from heap.mojo

from heap import heap_malloc, heap_free, heap_calloc, heap_realloc


# ── string builder struct ────────────────────────────────────────────────
# The string builder is a heap-allocated struct that holds:
# - a pointer to the character buffer
# - the current length of the string
# - the allocated capacity of the buffer

struct StringBuilder:
    var buffer: Pointer[UInt8]
    var length: Int
    var capacity: Int

    # Default constructor - fields are zero-initialized
    # Use string_builder_create to properly initialize


# ── string builder API ───────────────────────────────────────────────────

def string_builder_create(initial_capacity: Int = 64) -> Pointer[UInt8]:
    """Create a new string builder. Returns pointer to builder struct."""
    # Allocate the StringBuilder struct itself
    var builder_ptr = heap_malloc(24)  # 3 * 8 bytes for buffer, length, capacity
    if builder_ptr == 0:
        return 0
    
    var builder = builder_ptr.cast[Pointer[StringBuilder]]()
    # Manually initialize fields since we can't use __init__
    builder[0].buffer = heap_malloc(initial_capacity)
    builder[0].length = 0
    builder[0].capacity = initial_capacity
    return builder_ptr.cast[Pointer[UInt8]]()


def string_builder_free(builder: Pointer[UInt8]) -> Int:
    """Free the string builder."""
    if builder == 0:
        return -1
    var builder_struct = builder.cast[Pointer[StringBuilder]]()
    var sb = builder_struct[0]
    if sb.buffer != 0:
        heap_free(sb.buffer)
    heap_free(builder)
    return 0


def string_builder_append(builder: Pointer[UInt8], s: String) -> Int:
    """Append string to builder. Returns 0 on success, -1 on failure."""
    if builder == 0:
        return -1
    var builder_struct = builder.cast[Pointer[StringBuilder]]()
    var sb = builder_struct[0]
    
    # Get the string length
    var s_len = _strlen(s)
    
    # Check if we need to grow the buffer
    if sb.length + s_len + 1 > sb.capacity:
        var new_capacity = sb.capacity * 2
        while sb.length + s_len + 1 > new_capacity:
            new_capacity = new_capacity * 2
        var new_buffer = heap_realloc(sb.buffer, new_capacity)
        if new_buffer == 0:
            return -1
        sb.buffer = new_buffer
        sb.capacity = new_capacity
    
    # Copy the string into the buffer
    var buf_ptr = sb.buffer
    var len_val = sb.length
    _memcpy(buf_ptr + len_val, s, s_len)
    sb.length = len_val + s_len
    # Null-terminate using pointer arithmetic
    var end_ptr = buf_ptr + new_len
    end_ptr[0] = 0
    return 0


def string_builder_append_fmt(builder: Pointer[UInt8], fmt: String, args: ...) -> Int:
    """Append formatted string to builder. Returns 0 on success, -1 on failure."""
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
    var builder_struct = builder.cast[Pointer[StringBuilder]]()
    var sb = builder_struct[0]
    
    # Ensure null termination
    if sb.length >= sb.capacity:
        # Need one more byte for null terminator
        var new_buffer = heap_realloc(sb.buffer, sb.capacity + 1)
        if new_buffer == 0:
            return ""
        sb.buffer = new_buffer
        sb.capacity = sb.capacity + 1
    
    # Ensure null termination using pointer arithmetic
    var buf = sb.buffer
    var end_ptr = buf + sb.length
    end_ptr[0] = 0
    
    # Return the buffer as a String (Pointer[UInt8])
    return buf.cast[String]()


def string_builder_get_length(builder: Pointer[UInt8]) -> Int:
    """Get the current length of the string in the builder."""
    if builder == 0:
        return 0
    var builder_struct = builder.cast[Pointer[StringBuilder]]()
    return builder_struct[0].length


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


# ── helper functions ─────────────────────────────────────────────────────

def _strlen(s: String) -> Int:
    """Get the length of a NUL-terminated string."""
    var len = 0
    var p = s.cast[Pointer[UInt8]]()
    while p[len] != 0:
        len = len + 1
    return len


def _memcpy(dest: Pointer[UInt8], src: String, n: Int) -> Pointer[UInt8]:
    """Copy n bytes from src to dest."""
    var src_ptr = src.cast[Pointer[UInt8]]()
    var i = 0
    while i < n:
        dest[i] = src_ptr[i]
        i = i + 1
    return dest


def _memmove(dest: Pointer[UInt8], src: Pointer[UInt8], n: Int) -> Pointer[UInt8]:
    """Move n bytes from src to dest (handles overlapping)."""
    var i = 0
    if src < dest:
        # Copy backwards to avoid overwriting
        i = n
        while i > 0:
            i = i - 1
            dest[i] = src[i]
    else:
        # Copy forwards
        while i < n:
            dest[i] = src[i]
            i = i + 1
    return dest


# ── helper functions to avoid MemberExpr subscript issues ────────────────

def _get_buffer(builder: Pointer[UInt8]) -> Pointer[UInt8]:
    """Get the buffer pointer from a StringBuilder."""
    var builder_struct = builder.cast[Pointer[StringBuilder]]()
    return builder_struct[0].buffer


def _get_length(builder: Pointer[UInt8]) -> Int:
    """Get the length from a StringBuilder."""
    var builder_struct = builder.cast[Pointer[StringBuilder]]()
    return builder_struct[0].length


def _set_length(builder: Pointer[UInt8], length: Int) -> Int:
    """Set the length in a StringBuilder."""
    var builder_struct = builder.cast[Pointer[StringBuilder]]()
    builder_struct[0].length = length
    return 0


def _get_capacity(builder: Pointer[UInt8]) -> Int:
    """Get the capacity from a StringBuilder."""
    var builder_struct = builder.cast[Pointer[StringBuilder]]()
    return builder_struct[0].capacity


def _set_capacity(builder: Pointer[UInt8], capacity: Int) -> Int:
    """Set the capacity in a StringBuilder."""
    var builder_struct = builder.cast[Pointer[StringBuilder]]()
    builder_struct[0].capacity = capacity
    return 0


def _get_buffer_ptr(builder: Pointer[UInt8]) -> Pointer[UInt8]:
    """Get the buffer pointer from a StringBuilder."""
    var builder_struct = builder.cast[Pointer[StringBuilder]]()
    return builder_struct[0].buffer


def _set_buffer_ptr(builder: Pointer[UInt8], ptr: Pointer[UInt8]) -> Int:
    """Set the buffer pointer in a StringBuilder."""
    var builder_struct = builder.cast[Pointer[StringBuilder]]()
    builder_struct[0].buffer = ptr
    return 0