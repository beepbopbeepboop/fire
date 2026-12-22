/* fire_compiler_rt.h -- the entry points of Modular's compiler runtime that
 * the Mojo stdlib calls by name through `external_call`, as fire defines them.
 *
 * Kept out of fire_runtime.h on purpose: generated C includes that header and
 * also writes its own prototype for every `external_call`, with argument types
 * taken from the call, and a second declaration there could contradict it. */
#ifndef FIRE_COMPILER_RT_H
#define FIRE_COMPILER_RT_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* What std/sys/arg.mojo's `Span[StaticString]` is in memory. `Span` declares
 * `_data` then `_len`, a count of elements. `StaticString` is a `StringSpan`
 * holding one `Span[Byte]`, so an element is a pointer and a count of bytes,
 * with no terminator promised. */
typedef struct { const char *data; int64_t len; } FireStringRef;
typedef struct { const FireStringRef *data; int64_t len; } FireArgVList;

/* Writes the process's arguments through `result`, a FireArgVList. The storage
 * behind it is never freed or changed: the span's origin is static. */
void KGEN_CompilerRT_GetArgV(void *result);

#ifdef __cplusplus
}
#endif
#endif
