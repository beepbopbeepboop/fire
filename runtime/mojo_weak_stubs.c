/* Auto-generated weak "unavailable in compiled mode" stubs for utility functions.
 *
 * This file provides weak definitions for all utility functions declared in
 * _util_pairs (mojo/backend_gimple/module_gen.py) that are not otherwise
 * implemented in the runtime. These weak definitions allow the stdlib dylib
 * to link successfully even when a function is not fully implemented.
 *
 * DO NOT EDIT MANUALLY - this file is generated from _util_pairs in
 * mojo/backend_gimple/module_gen.py
 */

#include <stdio.h>
#include <stdint.h>
#include "fire_runtime.h"

/* Macro for weak "unavailable in compiled mode" definitions - for non-void return types */
#define WEAK_UNAVAILABLE(ret, name, params) \
    __attribute__((weak)) ret name params \
    { \
        mojo_print((char *)#name ": unavailable in compiled mode"); \
        return (ret)0; \
    }

/* Macro for weak "unavailable in compiled mode" definitions - for void return type */
#define WEAK_UNAVAILABLE_VOID(name, params) \
    __attribute__((weak)) void name params \
    { \
        mojo_print((char *)#name ": unavailable in compiled mode"); \
    }

/* Utility function weak stubs - auto-generated from _util_pairs */

WEAK_UNAVAILABLE(int64_t, iter, (...))
WEAK_UNAVAILABLE(int64_t, next, (...))
WEAK_UNAVAILABLE_VOID( swap, (...))
WEAK_UNAVAILABLE(int64_t, op, (...))
WEAK_UNAVAILABLE(int64_t, U128, (...))
WEAK_UNAVAILABLE(int64_t, Pointer, (...))
WEAK_UNAVAILABLE(int64_t, UnsafePointer, (...))
WEAK_UNAVAILABLE(int64_t, StringSlice, (...))
WEAK_UNAVAILABLE(int64_t, StaticString, (...))
WEAK_UNAVAILABLE(int64_t, __get_mvalue_as_litref, (...))
WEAK_UNAVAILABLE(int64_t, __get_litref_as_mvalue, (...))
WEAK_UNAVAILABLE(int64_t, MojoList_unsafe_ptr, (...))
WEAK_UNAVAILABLE(int64_t, MojoList_unsafe_get, (...))
WEAK_UNAVAILABLE(int64_t, Optional, (...))
WEAK_UNAVAILABLE_VOID( int64_t_init_pointee_move, (...))
WEAK_UNAVAILABLE(_Bool, conforms_to, (int64_t a, int64_t b))
WEAK_UNAVAILABLE(int64_t, Codepoint, (...))
WEAK_UNAVAILABLE(int64_t, stat_result, (...))
WEAK_UNAVAILABLE(int64_t, UInt128, (...))
WEAK_UNAVAILABLE(int64_t, SIMDSize, (...))
WEAK_UNAVAILABLE(int64_t, List, (...))
WEAK_UNAVAILABLE(int64_t, MojoDict__reserved, (...))
WEAK_UNAVAILABLE(int64_t, ord, (...))
WEAK_UNAVAILABLE(int64_t, chr, (...))
WEAK_UNAVAILABLE(int64_t, Span_byte_length, (...))
WEAK_UNAVAILABLE(int64_t, _stat_macos, (...))
WEAK_UNAVAILABLE(int64_t, _getpw_macos, (...))
WEAK_UNAVAILABLE(int64_t, Passwd, (...))
WEAK_UNAVAILABLE(int64_t, create_test_device_context, (...))
WEAK_UNAVAILABLE_VOID( check_write_to, (...))
WEAK_UNAVAILABLE_VOID( _unsupported_mma_op, (...))
WEAK_UNAVAILABLE(int64_t, IntType, (...))
WEAK_UNAVAILABLE(int64_t, Byte, (...))
WEAK_UNAVAILABLE(int64_t, hash, (...))
WEAK_UNAVAILABLE(int64_t, MojoList___contains__, (...))
WEAK_UNAVAILABLE(int64_t, MojoList_get_loaded_kgen_pack, (...))
WEAK_UNAVAILABLE(int64_t, _stat_linux_x86, (...))
WEAK_UNAVAILABLE(int64_t, func, (...))
WEAK_UNAVAILABLE(int64_t, mojo_getenv, (...))
WEAK_UNAVAILABLE(int64_t, mojo_atol, (...))
WEAK_UNAVAILABLE(int64_t, mojo_frexp, (...))
WEAK_UNAVAILABLE_VOID( mojo_abort, (...))
WEAK_UNAVAILABLE(int64_t, Span_as_bytes, (...))
WEAK_UNAVAILABLE(int64_t, Span_get_immutable, (...))
WEAK_UNAVAILABLE(int64_t, _Bool___mlir_i1__, (...))
WEAK_UNAVAILABLE_VOID( sync_parallelize, (...))
WEAK_UNAVAILABLE_VOID( main_func, (...))
WEAK_UNAVAILABLE(int64_t, scalar, (...))
WEAK_UNAVAILABLE(int64_t, Scalar, (...))
WEAK_UNAVAILABLE(int64_t, type_of, (...))
WEAK_UNAVAILABLE(int64_t, align_up, (...))
WEAK_UNAVAILABLE(int64_t, align_down, (...))
WEAK_UNAVAILABLE(int64_t, clamp, (...))
WEAK_UNAVAILABLE_VOID( serialize, (...))
WEAK_UNAVAILABLE(int64_t, slice, (...))
WEAK_UNAVAILABLE(int64_t, _getpw_linux, (...))
WEAK_UNAVAILABLE(int64_t, _lstat_macos, (...))
WEAK_UNAVAILABLE(int64_t, getuid, (...))
WEAK_UNAVAILABLE(int64_t, getgid, (...))
WEAK_UNAVAILABLE(int64_t, getpid, (...))
WEAK_UNAVAILABLE(int64_t, getppid, (...))
WEAK_UNAVAILABLE(int64_t, isatty, (...))
WEAK_UNAVAILABLE(int64_t, sysconf, (...))
WEAK_UNAVAILABLE(int64_t, _log2_ceil, (...))
WEAK_UNAVAILABLE(int64_t, int64_t_unsafe_value, (...))
WEAK_UNAVAILABLE(int64_t, MojoDict_unsafe_ptr, (...))
WEAK_UNAVAILABLE_VOID( _Empty_copy, (...))
WEAK_UNAVAILABLE(int64_t, _get_global_or_null, (...))

/* Additional utility functions that need weak stubs */
