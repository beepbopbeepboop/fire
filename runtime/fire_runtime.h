#pragma once
#include <stdint.h>
#include <stdio.h>
#include <setjmp.h>
#include <stdlib.h>  /* malloc — mojo_bound_method_new below; fire_runtime.c includes this
                       * header before its own <stdlib.h>, so the header must self-provide it. */

/* Milestone D (compiled-generator exception boundary) is the first thing in
 * this project to #include this header from a real .cpp translation unit
 * (gimple_codegen.py's generated generator .cpp calls mojo_exc_type_get/
 * mojo_exc_msg_get/mojo_exc_obj_get/mojo_exc_pending_get/set at the extern
 * "C" `_resume()` boundary — see that .cpp's own preamble). Without this
 * guard, every declaration below gets C++ (mangled) linkage when included
 * from a .cpp file, while fire_runtime.c itself is always compiled as plain
 * C — a real link failure ("symbol not found ... declaration possibly
 * missing 'extern \"C\"'"), found and fixed via this milestone's own
 * required real compile+link+run verification, not just a syntax-only
 * check (test_gimple.py's `-fsyntax-only` .c/.cpp checks never actually
 * link the two together, so this was invisible there). Verified this
 * header is otherwise already valid, unchanged, plain C++ (no `_Bool`-typed
 * declarations, no C-only syntax) before wrapping it wholesale rather than
 * hand-picking a handful of individual redeclarations (which would need to
 * exactly match every attribute of the header's own declaration anyway, or
 * conflict on language linkage — simplest and most robust to make the
 * WHOLE header C-linkage when seen from C++, once, here). */
#ifdef __cplusplus
extern "C" {
#endif

/* Mojo type aliases */
typedef int mojo_int;
typedef float mojo_float;
typedef char* mojo_string;
typedef void* mojo_any;

/* The emitted C spells Mojo's Float16 as `__fp16`, the ARM half-precision
 * keyword (also a Clang builtin on every target). GCC's x86 targets have no
 * `__fp16`, but C23's `_Float16` — available from GCC 12 — is the same IEEE
 * binary16, so give the spelling a definition there. Targets that already
 * have the keyword (ARM/AArch64 GCC, every Clang) are left alone: `__fp16` is
 * a real type there and cannot be redeclared. */
#if !defined(__clang__) && !defined(__ARM_FP16_FORMAT_IEEE) \
    && !defined(__ARM_FP16_FORMAT_ALTERNATIVE) && !defined(__aarch64__) \
    && !defined(__arm__)
#if defined(__FLT16_MANT_DIG__)
typedef _Float16 __fp16;
#else
/* No `_Float16` (GCC < 12): keep the program compiling at single precision
 * rather than failing every Float16 module on an old toolchain. */
typedef float __fp16;
#endif
#endif

/* The signature spelling of Float16. Clang accepts `__fp16` in value
 * positions (locals, casts) on every target, but on non-ARM targets it
 * rejects it in parameter and return position ("parameters cannot have
 * __fp16 type") — measured on x86_64 and riscv64 clang, Apple and Linux
 * triples alike. There `_Float16` is the same IEEE binary16 type and is
 * accepted, provided it exists (`__FLT16_MANT_DIG__`). A typedef of
 * `__fp16` does NOT evade the check — clang tracks the underlying type
 * through the alias — so on those targets the alias must name `_Float16`
 * directly. Everywhere else it names `__fp16`, which there is the real
 * keyword (ARM/AArch64) or already the `_Float16`/`float` fallback above.
 * Function signatures that carry a Float16 by value spell the parameter
 * `mojo_fp16_param_t`; locals and casts keep `__fp16`. */
#if defined(__clang__) && !defined(__aarch64__) && !defined(__arm__) \
    && defined(__FLT16_MANT_DIG__)
typedef _Float16 mojo_fp16_param_t;
#else
typedef __fp16 mojo_fp16_param_t;
#endif

static inline uint8_t mojo_uint8_from_int64(int64_t v) { return (uint8_t)v; }
static inline uint16_t mojo_uint16_from_int64(int64_t v) { return (uint16_t)v; }
static inline uint32_t mojo_uint32_from_int64(int64_t v) { return (uint32_t)v; }
static inline uint64_t mojo_uint64_from_int64(int64_t v) { return (uint64_t)v; }
static inline int8_t mojo_int8_from_int64(int64_t v) { return (int8_t)v; }
static inline int16_t mojo_int16_from_int64(int64_t v) { return (int16_t)v; }
static inline int32_t mojo_int32_from_int64(int64_t v) { return (int32_t)v; }
static inline int64_t mojo_int64_from_int64(int64_t v) { return v; }

/* Generic function pointer type (for storing any function as void*) */
typedef void* (*mojo_func_ptr)(void);
typedef void* mojo_generic_func;

/* Sentinel passed as mojo_cstr_slice/mojo_str_slice/mojo_list_slice's `stop`
 * for an omitted upper bound (`s[start:]`) — must be distinguishable from
 * every real (possibly negative) Python slice index, including a literal
 * `s[:-1]`; this value can never arise from `len(s) + stop` for any real
 * string/list, unlike the previous sentinel of plain -1, which collided
 * with `s[:-1]` itself. Deliberately NOT INT64_MIN: that's only expressible
 * as the compound expression `(-9223372036854775807LL-1)` (see stdint.h),
 * and this sentinel gets inlined directly as a GIMPLE call argument — a
 * compound expression there is invalid (the exact class of bug this
 * project hit once already with the char_replace() macro; see
 * gimple_codegen.py's _char_replace_impl comment). A single literal token
 * avoids that entirely while still being an impossible real index. */
#define MOJO_SLICE_STOP_OMITTED -9223372036854775807LL

/* ── Higher-order function dispatch helpers ──────────────────────────────
 * __GIMPLE functions cannot cast-and-call in a single expression, so
 * we call through these small non-GIMPLE helpers that do the cast.
 * All args/returns are widened to int64_t; callers cast as needed.
 * Declared static inline so they generate no external symbol.           */
/* A CLOSING lambda is materialized as a MojoBoundMethod (fn + a heap env)
   rather than a bare function pointer, because the values it reads from the
   enclosing function have nowhere to live in a plain code address. So every
   one of these dispatches on the callee first: a registered bound method
   re-supplies its env as the leading argument, anything else is the bare
   function pointer it has always been. Doing the check HERE rather than at
   each call site is what lets a closing lambda work everywhere an ordinary
   one does — map/filter/sorted keys, a call straight through
   `_funcptr_*`, and a lambda handed to code this compiler never saw. */
/* ── Bound method values ──────────────────────────────────────────────────
 * A method referenced as a plain VALUE (not called immediately) — `f =
 * self.b`, `readline.set_completer(self.complete)` — needs to carry both
 * the method's C function pointer AND the bound `self` receiver as a single
 * first-class value; a bare function pointer alone (mojo_fnptr_call_N above,
 * used for FREE functions stored as values) has nowhere to keep `self`.
 * gimple_codegen.py's _lower_bound_method_value allocates one of these
 * (fn = the method's real, statically-known C symbol; self = the receiver
 * object pointer already in hand at the reference site) and a later call
 * through the stored value goes through mojo_bound_method_call_N, which
 * re-supplies `self` as the method's implicit first argument — the same
 * "self, then N ordinary args" convention every compiled struct method
 * already uses. See bugs/CODEGEN_bound_method_as_value_not_resolved.md. */
/* A capturing closure's `self` is its environment, and that environment can
   hold the heap boxes of the `{mut}`-captured locals it closes over (a box is
   a separate `malloc` the environment field merely POINTS at, so freeing the
   environment alone would leak it). `boxes`/`nboxes` record those box
   pointers so `mojo_closure_free` can free them with the environment; they are
   NULL/0 for a method-taken-as-a-value and for a closure that captured no box,
   and `mojo_bound_method_add_box` (called from the generated closure
   constructor) appends one box at a time, growing the list. */
typedef struct { void *fn; void *self; void **boxes; int64_t nboxes; } MojoBoundMethod;

/* Real (non-inline) so the single bound-method registry lives in one TU
 * (fire_runtime.c) — mojo_is_bound_method below consults it to tell a
 * `MojoBoundMethod *` value apart from a plain function pointer at a
 * dynamically-dispatched call site (`if c: f = lambda: 1 else: f =
 * self.m; f()`). */
MojoBoundMethod *mojo_bound_method_new(void *fn, void *self);
int mojo_is_bound_method(void *p);
/* Runtime function usable as the `fn` of a bound-method box for a BUILTIN
 * container method referenced as a value (`cb = l.append`):
 * `mojo_bound_method_new((void *)mojo_builtin_list_append, l)` yields a
 * REGISTERED bound method, so a call through the generic dispatch
 * (`mojo_fnptr_call_N` / `mojo_maybe_bound_call_N` -> `mojo_bound_method_
 * call_N`, which calls `bm->fn(bm->self, args)`) appends the argument word
 * to the receiver list — the same slot word a direct `l.append(item)`
 * spelling pushes (`mojo_list_append_int` stores int, pointer and string
 * elements identically). Without a real box, a builtin method value that
 * ESCAPES its creating function (passed as a callback argument, returned,
 * stored) keeps the container pointer itself as the "callable" and the
 * dispatch's bare-fnptr arm jumps into the list's heap allocation (SIGBUS —
 * COMPILE_FAIL_Tools_cases_generator_analyzer-part3-part2, doc deleted with the fix, root
 * cause #6: analyzer.py's `find_stores_in_tokens(stmt.contents, res.append)`). */
int64_t mojo_builtin_list_append(void *self, int64_t item);
/* The `extend` twin of mojo_builtin_list_append, for `x = l.extend;
 * x(other)` on a container whose static type is unknown (see
 * `_mojo_builtin_method_attr` in fire_runtime.c). */
int64_t mojo_builtin_list_extend(void *self, int64_t src);
/* Append one `{mut}` box the environment holds to `bm`, so `mojo_closure_free`
 * frees it with the environment. The list is grown with `realloc` (a `NULL`
 * start is a `malloc`), and `bm` owns it: `mojo_closure_free` frees every box
 * in it, then the list itself. Called only from the generated closure
 * constructor, once per box the environment field points at. */
void mojo_bound_method_add_box(MojoBoundMethod *bm, void *box);

/* ── Variadic callables ───────────────────────────────────────────────────
 * A `lambda *a, **k: ...` (or any function whose real C signature is
 * `(MojoList *, MojoDict *)` rather than N scalars) cannot be called
 * through mojo_fnptr_call_N: that helper is ARITY-based — it casts the
 * callee to `int64_t(*)(int64_t, ...)` and passes the arguments written
 * at the call site positionally. A variadic callee expects them PACKED
 * into a MojoList/MojoDict pair, so the first argument arrives as the
 * integer 4 where a `MojoList *` is wanted and the callee dereferences
 * address 4 — a hard SIGSEGV, not a wrong value.
 *
 * So a variadic callable's VALUE is not a bare function pointer but one
 * of these, which records the signature the call site cannot see. The
 * packing itself stays here in the runtime, which is the only place that
 * knows both the call's arity and the callee's real parameter list — the
 * same reason mojo_fnptr_call_N dispatches on MojoBoundMethod above
 * rather than at each call site.
 *
 *   kind   0 = `*args` only            -> fn(void *self, MojoList *a)
 *          1 = `*args, **kwargs`       -> fn(void *self, MojoList *a, MojoDict *k)
 *          2 = `**kwargs` only         -> fn(void *self, MojoDict *k)
 *   n_fixed  number of ORDINARY leading parameters declared before the
 *           `*args`. Those stay positional (the callee really does take
 *           them as scalars) and are passed straight through; the rest of
 *           the call's arguments are what gets packed into the list.
 *   self    the closure env, or NULL for a non-capturing variadic lambda.
 *   has_env whether the lifted callee actually DECLARES that leading
 *           `self` parameter. It does only when it captures something:
 *           passing `self` to a callee that has no such parameter would
 *           shift every real parameter one slot left, which is a silent
 *           wrong value (a `MojoList *a` parameter receiving the NULL env).
 */
typedef struct { void *fn; void *self; int64_t n_fixed; int64_t kind; int64_t has_env; } MojoVarargFn;

MojoVarargFn *mojo_vararg_fn_new(void *fn, void *self, int64_t n_fixed, int64_t kind,
                                 int64_t has_env);
int mojo_is_vararg_fn(void *p);
int mojo_is_callable_word(int64_t v);
/* Packing entry points. `kw` is the call site's keyword arguments already
 * packed into a MojoDict (NULL when the call site passed none); it is
 * IGNORED unless the callee declares `**kwargs`, so an ordinary call site
 * can use the same helper unconditionally. Real (not inline) because they
 * build the MojoList/MojoDict and dispatch on a runtime-recorded kind —
 * fire_runtime.c is the one TU that has all of those declared. */
int64_t mojo_vararg_call_0(void *fp, void *kw);
int64_t mojo_vararg_call_1(void *fp, void *kw, int64_t a);
int64_t mojo_vararg_call_2(void *fp, void *kw, int64_t a, int64_t b);
int64_t mojo_vararg_call_3(void *fp, void *kw, int64_t a, int64_t b, int64_t c);
int64_t mojo_vararg_call_4(void *fp, void *kw, int64_t a, int64_t b, int64_t c, int64_t d);
int64_t mojo_vararg_call_5(void *fp, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4);
int64_t mojo_vararg_call_6(void *fp, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5);
int64_t mojo_vararg_call_7(void *fp, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5, int64_t _a6);
int64_t mojo_vararg_call_8(void *fp, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5, int64_t _a6, int64_t _a7);

/* The two frees for the two things a bound method can be — `self` belongs to
 * only one of them, so they cannot be one function. `mojo_bound_method_free`
 * is a METHOD taken as a value: the receiver is not ours, only the wrapper,
 * and its `_reg_bound_method` entry MUST be discarded or a later allocation
 * at the same address is dispatched as a bound method (a dangling registry
 * entry, the same shape as the container registries' `_destroy` helpers).
 * `mojo_closure_free` is a CAPTURING LAMBDA, whose `self` is the environment
 * the constructor allocated with it. */
void mojo_bound_method_free(MojoBoundMethod *bm);
void mojo_closure_free(void *bm);
/* The two halves of a bound method, for a caller that needs them apart: a
 * capturing lambda handed to a C ABI that takes a bare function pointer plus
 * a `void *` env (re.sub's regex callback `char *(*)(void *, char *)`) gets
 * (fn, env) and calls `fn(env, ...)` exactly as mojo_bound_method_call_N does. */
static inline void *mojo_bound_method_fn(MojoBoundMethod *bm) { return bm->fn; }
static inline void *mojo_bound_method_self(MojoBoundMethod *bm) { return bm->self; }
/* Variadic-signature query + the packing call the arity-direct
 * `mojo_bound_method_call_N` inlines below route to when the callee
 * registered `*args`/`**kwargs` marker slots (a20n446 locus K):
 * `p.add_argument("inp")` through a dyn receiver reached
 * `mojo_maybe_bound_call_1`, whose direct `(self, a)` call bound the
 * string raw into add_argument's MojoList* pack slot. Routing only
 * vararg rows leaves every other bound call byte-identical.
 *
 * `mojo_bound_method_has_sig` is the defaults twin of that query
 * (a20n467): a registered NON-variadic callee called through
 * `mojo_bound_method_call_N` with FEWER positionals than its arity
 * must still route through `mojo_bound_method_call_kw`, which pads
 * the registered defaults — the arity-direct cast call passed only
 * the given words and left the callee reading register garbage for
 * the rest (`p.parse_args()` bound `args` to garbage instead of the
 * registered `None` box, so `argparse` took the `list(args)` copy
 * arm over a garbage list pointer and matched nothing). Unregistered
 * callees keep the direct call exactly as before. */
int mojo_bound_method_is_vararg(MojoBoundMethod *bm);
int mojo_bound_method_has_sig(MojoBoundMethod *bm);
int64_t mojo_bound_method_call_kw(MojoBoundMethod *bm, void *kw, int64_t n_pos,
                                  int64_t *pos);
static inline int64_t mojo_bound_method_call_0(MojoBoundMethod *bm) {
    if (mojo_bound_method_is_vararg(bm) || mojo_bound_method_has_sig(bm)) return mojo_bound_method_call_kw(bm, (void *)0, 0, (int64_t *)0);
    return ((int64_t (*)(void *))bm->fn)(bm->self);
}
static inline int64_t mojo_bound_method_call_1(MojoBoundMethod *bm, int64_t a) {
    if (mojo_bound_method_is_vararg(bm) || mojo_bound_method_has_sig(bm)) { int64_t _v[1]; _v[0] = a; return mojo_bound_method_call_kw(bm, (void *)0, 1, _v); }
    return ((int64_t (*)(void *, int64_t))bm->fn)(bm->self, a);
}
static inline int64_t mojo_bound_method_call_2(MojoBoundMethod *bm, int64_t a, int64_t b) {
    if (mojo_bound_method_is_vararg(bm) || mojo_bound_method_has_sig(bm)) { int64_t _v[2]; _v[0] = a; _v[1] = b; return mojo_bound_method_call_kw(bm, (void *)0, 2, _v); }
    return ((int64_t (*)(void *, int64_t, int64_t))bm->fn)(bm->self, a, b);
}
static inline int64_t mojo_bound_method_call_3(MojoBoundMethod *bm, int64_t a, int64_t b, int64_t c) {
    if (mojo_bound_method_is_vararg(bm) || mojo_bound_method_has_sig(bm)) { int64_t _v[3]; _v[0] = a; _v[1] = b; _v[2] = c; return mojo_bound_method_call_kw(bm, (void *)0, 3, _v); }
    return ((int64_t (*)(void *, int64_t, int64_t, int64_t))bm->fn)(bm->self, a, b, c);
}
static inline int64_t mojo_bound_method_call_4(MojoBoundMethod *bm, int64_t a, int64_t b, int64_t c, int64_t d) {
    if (mojo_bound_method_is_vararg(bm) || mojo_bound_method_has_sig(bm)) { int64_t _v[4]; _v[0] = a; _v[1] = b; _v[2] = c; _v[3] = d; return mojo_bound_method_call_kw(bm, (void *)0, 4, _v); }
    return ((int64_t (*)(void *, int64_t, int64_t, int64_t, int64_t))bm->fn)(bm->self, a, b, c, d);
}

static inline int64_t mojo_bound_method_call_5(MojoBoundMethod *bm, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4) {
    if (mojo_bound_method_is_vararg(bm) || mojo_bound_method_has_sig(bm)) { int64_t _v[5]; _v[0] = _a0; _v[1] = _a1; _v[2] = _a2; _v[3] = _a3; _v[4] = _a4; return mojo_bound_method_call_kw(bm, (void *)0, 5, _v); }
    return ((int64_t (*)(void *, int64_t, int64_t, int64_t, int64_t, int64_t))bm->fn)(bm->self, _a0, _a1, _a2, _a3, _a4);
}

static inline int64_t mojo_bound_method_call_6(MojoBoundMethod *bm, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5) {
    if (mojo_bound_method_is_vararg(bm) || mojo_bound_method_has_sig(bm)) { int64_t _v[6]; _v[0] = _a0; _v[1] = _a1; _v[2] = _a2; _v[3] = _a3; _v[4] = _a4; _v[5] = _a5; return mojo_bound_method_call_kw(bm, (void *)0, 6, _v); }
    return ((int64_t (*)(void *, int64_t, int64_t, int64_t, int64_t, int64_t, int64_t))bm->fn)(bm->self, _a0, _a1, _a2, _a3, _a4, _a5);
}

static inline int64_t mojo_bound_method_call_7(MojoBoundMethod *bm, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5, int64_t _a6) {
    if (mojo_bound_method_is_vararg(bm) || mojo_bound_method_has_sig(bm)) { int64_t _v[7]; _v[0] = _a0; _v[1] = _a1; _v[2] = _a2; _v[3] = _a3; _v[4] = _a4; _v[5] = _a5; _v[6] = _a6; return mojo_bound_method_call_kw(bm, (void *)0, 7, _v); }
    return ((int64_t (*)(void *, int64_t, int64_t, int64_t, int64_t, int64_t, int64_t, int64_t))bm->fn)(bm->self, _a0, _a1, _a2, _a3, _a4, _a5, _a6);
}

static inline int64_t mojo_bound_method_call_8(MojoBoundMethod *bm, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5, int64_t _a6, int64_t _a7) {
    if (mojo_bound_method_is_vararg(bm) || mojo_bound_method_has_sig(bm)) { int64_t _v[8]; _v[0] = _a0; _v[1] = _a1; _v[2] = _a2; _v[3] = _a3; _v[4] = _a4; _v[5] = _a5; _v[6] = _a6; _v[7] = _a7; return mojo_bound_method_call_kw(bm, (void *)0, 8, _v); }
    return ((int64_t (*)(void *, int64_t, int64_t, int64_t, int64_t, int64_t, int64_t, int64_t, int64_t))bm->fn)(bm->self, _a0, _a1, _a2, _a3, _a4, _a5, _a6, _a7);
}

/* The `double`-returning twin of each `mojo_bound_method_call_N`, for the
 * same reason `mojo_fnptr_call_dN` exists (see its own comment above): a
 * callee whose real return type is `double` comes back in an SSE register,
 * so calling it through the `int64_t` signature above reads whatever the ABI
 * left in the general-purpose one. `mojo_fnptr_call_dN`'s bound-method arm
 * used to call `mojo_bound_method_call_N` and cast the result, so it read
 * that same garbage register while the plain-function arm beside it — the one
 * the comment there describes measuring and fixing — was exact. A CAPTURING
 * lambda is a bound method by construction (its `mojo_bound_method_new`
 * materialization is the only producer), so `def outer(): s = 9.5; return
 * (lambda: s)` then `outer()()` printed a pointer-shaped decimal where the
 * same factory at module scope, whose lambda is a bare `_funcptr_` and so
 * took the plain arm, printed `9.5`. */
static inline double mojo_bound_method_call_d0(MojoBoundMethod *bm) {
    return ((double (*)(void *))bm->fn)(bm->self);
}
static inline double mojo_bound_method_call_d1(MojoBoundMethod *bm, int64_t a) {
    return ((double (*)(void *, int64_t))bm->fn)(bm->self, a);
}
static inline double mojo_bound_method_call_d2(MojoBoundMethod *bm, int64_t a, int64_t b) {
    return ((double (*)(void *, int64_t, int64_t))bm->fn)(bm->self, a, b);
}
static inline double mojo_bound_method_call_d3(MojoBoundMethod *bm, int64_t a, int64_t b, int64_t c) {
    return ((double (*)(void *, int64_t, int64_t, int64_t))bm->fn)(bm->self, a, b, c);
}
static inline double mojo_bound_method_call_d4(MojoBoundMethod *bm, int64_t a, int64_t b, int64_t c, int64_t d) {
    return ((double (*)(void *, int64_t, int64_t, int64_t, int64_t))bm->fn)(bm->self, a, b, c, d);
}










/* run-time classes (`type(name, bases, ns)`): a call on a class handle makes an instance */
/* Calling a metaclass VALUE (`Meta = type; Meta(name, bases, ns)`, a metaclass
   returned from a function, or a run-time class made with `(type,)` bases):
   `mojo_word_is_type_value` is exact identity with the builtin `type` value,
   `mojo_try_type_create3` creates the class when the three words are the
   (string, list, dict) shape (meta 0 = plain `type`), and
   `mojo_class_mark_type_subclass` records at creation that a run-time class
   derives from `type` -- the mark `mojo_classobj_call` keys its
   class-creation arm on. */
int mojo_word_is_type_value(int64_t w);
int mojo_try_type_create3(int64_t name, int64_t bases, int64_t ns, int64_t meta, int64_t *out);
void mojo_class_mark_type_subclass(int64_t cls);
int mojo_is_classobj(int64_t w);
int64_t mojo_classobj_call(int64_t cls, int64_t n, int64_t a0, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5, int64_t a6);
int mojo_instobj_class_lookup(void *obj, char *attr, int64_t *out);
int mojo_is_instobj(int64_t w);

/* The KIND a first-class callable's result carries. A fnptr call's ABI is
 * one int64_t in and out, so a callee returning a Python bool hands back the
 * plain 0/1 word and every consumer prints it as an integer
 * (`twice(lambda b: not b, False)` printed 0, funcs/31). The codegen knows
 * each callable's declared return type where the VALUE is materialized, so it
 * records it here (only the kinds with no int64_t spelling), and the call
 * helpers wrap the result below. 0 means "plain word". */
void mojo_fnptr_retkind_set(void *fp, char kind);
char mojo_fnptr_retkind_of(void *fp);
/* The call helpers' result wrapper (defined in fire_runtime.c, which can see
 * mojo_box_from_bool without a second declaration here). */
int64_t mojo_fpret(void *fp, int64_t r);
/* Trailing-parameter defaults of a compiled function, keyed by its C
 * symbol address. A call through a bare function pointer (`mojo_fnptr_
 * call_N`, `mojo_dyn_call`, `mojo_maybe_bound_call_N`) is ARITY-based: it
 * passes exactly the arguments the call site wrote, so a call that omits
 * trailing defaulted parameters (`w.simplefilter('ignore')` through a
 * module handle, `f(1)` through a stored function value) left the missing
 * slots holding whatever the ABI left in the registers. The defining
 * module registers its defaults at load (`words[i]` is the default word
 * for parameter `n_total - n_words + i`, spelled exactly as a direct
 * call's padding spells it -- a kind-boxed int default is a box, a
 * `= None` default is the None box); `mojo_fnptr_call_padded` extends a
 * short argument list from its callee's row and calls with the full
 * arity. Unregistered callees keep the old call exactly. Bound methods,
 * variadic values, class-object and dataclass-tag words never reach the
 * padded entry (their dispatch arms run first), and neither do the
 * float/double helper families, whose arguments have no word spelling. */
void mojo_fnptr_defaults_register(void *fp, int64_t n_total, int64_t *words, int64_t n_words);
int64_t mojo_fnptr_call_padded(void *fp, int64_t n, int64_t *args);
/* Bound-method SIGNATURES for keyword calls: a call through a bound-method
 * VALUE with keyword arguments (`argparse.ArgumentParser(description=...)`
 * cross-unit, a stored `super(...).__init__` value same-TU) used to drop the
 * packed dict and call `fn(self)` only, so every named parameter read
 * register garbage. The defining module registers each struct method's
 * parameter names and default words at load (`mojo_method_sig_register`, up
 * to 24 parameters excluding the receiver); `mojo_bound_method_call_kw`
 * binds positional words first, then the packed dict by parameter name,
 * then the registered default. An unregistered callee (a closure env, a
 * builtin) is called with exactly the positional words, as before. */
void mojo_method_sig_register(void *fn, int64_t n_params, const char **names,
                              int64_t *defaults, int64_t *has_default);
int64_t mojo_bound_method_call_kw(MojoBoundMethod *bm, void *kw, int64_t n_pos,
                                  int64_t *pos);
static inline int64_t mojo_bound_method_call_kw_0(MojoBoundMethod *bm, void *kw) {
    return mojo_bound_method_call_kw(bm, kw, 0, (int64_t *)0);
}
static inline int64_t mojo_bound_method_call_kw_1(MojoBoundMethod *bm, void *kw, int64_t a) {
    int64_t _v[1]; _v[0] = a;
    return mojo_bound_method_call_kw(bm, kw, 1, _v);
}
static inline int64_t mojo_bound_method_call_kw_2(MojoBoundMethod *bm, void *kw, int64_t a, int64_t b) {
    int64_t _v[2]; _v[0] = a; _v[1] = b;
    return mojo_bound_method_call_kw(bm, kw, 2, _v);
}
static inline int64_t mojo_bound_method_call_kw_3(MojoBoundMethod *bm, void *kw, int64_t a, int64_t b, int64_t c) {
    int64_t _v[3]; _v[0] = a; _v[1] = b; _v[2] = c;
    return mojo_bound_method_call_kw(bm, kw, 3, _v);
}
static inline int64_t mojo_bound_method_call_kw_4(MojoBoundMethod *bm, void *kw, int64_t a, int64_t b, int64_t c, int64_t d) {
    int64_t _v[4]; _v[0] = a; _v[1] = b; _v[2] = c; _v[3] = d;
    return mojo_bound_method_call_kw(bm, kw, 4, _v);
}
static inline int64_t mojo_bound_method_call_kw_5(MojoBoundMethod *bm, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4) {
    int64_t _v[5]; _v[0] = _a0; _v[1] = _a1; _v[2] = _a2; _v[3] = _a3; _v[4] = _a4;
    return mojo_bound_method_call_kw(bm, kw, 5, _v);
}
static inline int64_t mojo_bound_method_call_kw_6(MojoBoundMethod *bm, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5) {
    int64_t _v[6]; _v[0] = _a0; _v[1] = _a1; _v[2] = _a2; _v[3] = _a3; _v[4] = _a4; _v[5] = _a5;
    return mojo_bound_method_call_kw(bm, kw, 6, _v);
}
static inline int64_t mojo_bound_method_call_kw_7(MojoBoundMethod *bm, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5, int64_t _a6) {
    int64_t _v[7]; _v[0] = _a0; _v[1] = _a1; _v[2] = _a2; _v[3] = _a3; _v[4] = _a4; _v[5] = _a5; _v[6] = _a6;
    return mojo_bound_method_call_kw(bm, kw, 7, _v);
}
static inline int64_t mojo_bound_method_call_kw_8(MojoBoundMethod *bm, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5, int64_t _a6, int64_t _a7) {
    int64_t _v[8]; _v[0] = _a0; _v[1] = _a1; _v[2] = _a2; _v[3] = _a3; _v[4] = _a4; _v[5] = _a5; _v[6] = _a6; _v[7] = _a7;
    return mojo_bound_method_call_kw(bm, kw, 8, _v);
}
/* Dataclass construction through a compiled class VALUE (the bare
 * type-tag word a classmethod's `cls` or `type(obj)` carries): the
 * fnptr_call_N / fnptr_call_kw_N helpers below consult these before
 * calling the word as a function pointer -- a tag-range word with a
 * registered builder constructs instead (see fire_runtime.c's
 * dc-construct registry; `cls(**state)` in Lib/_colorize.py). Declared
 * with scalar parameters only: these helpers precede the MojoList /
 * MojoDict typedefs in this header. */
int mojo_dc_construct_registered(int64_t tag);
int64_t mojo_dc_construct_words(int64_t tag, int64_t n,
                                int64_t a0, int64_t a1, int64_t a2, int64_t a3,
                                int64_t a4, int64_t a5, int64_t a6, int64_t a7,
                                void *kw);
static inline int mojo_fp_is_dc_tag(void *fp) {
    return fp && (uintptr_t)fp < (1ULL << 31)
        && mojo_dc_construct_registered((int64_t)(intptr_t)fp);
}
/* Plain compiled-struct construction through a bare type-tag word (no
 * dataclass builder): the tag is in the alloc-by-tag registry the home TU
 * loaded at construct time, and `mojo_tag_construct_words` allocates then
 * binds `__init__` by name through the bound-method signature registry.
 * The fnptr_call_N / fnptr_call_kw_N helpers below consult it after the
 * dc-tag arm and before calling the word as a function pointer (a tag is
 * never an address). */
int mojo_tag_construct_registered(int64_t tag);
int64_t mojo_tag_construct_words(int64_t tag, int64_t n,
                                 int64_t a0, int64_t a1, int64_t a2, int64_t a3,
                                 int64_t a4, int64_t a5, int64_t a6, int64_t a7,
                                 void *kw);
static inline int mojo_fp_is_tag_construct(void *fp) {
    return fp && (uintptr_t)fp < (1ULL << 31)
        && mojo_tag_construct_registered((int64_t)(intptr_t)fp);
}
/* Forward declaration: the call helpers below (and the class-handle unwrap
   the kw family / `mojo_fnptr_call_8` do) ask a class word for its tag;
   the full declaration with its comment sits with the class-table block. */
int64_t mojo_classobj_tag(int64_t w);
/* A struct instance called as a callable dispatches to its type's
 * `__call__` (argparse's `action(parser, namespace, values, option)` in
 * `take_action`): when `word` is a tagged-struct instance whose class
 * defines `__call__`, hands back the bound-method word and returns 1;
 * every other word (a raw fnptr, a small int, an instance without
 * `__call__`) returns 0 and the caller keeps its previous behaviour.
 * Implemented in fire_runtime.c over the cross-TU getattr registry. */
int mojo_instance_callable(int64_t word, int64_t *out_bound);

static inline int64_t mojo_fnptr_call_0(void *fp) {
    if (mojo_is_vararg_fn(fp)) return mojo_fpret(fp, mojo_vararg_call_0(fp, 0));
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_fpret(fp, mojo_classobj_call((int64_t)(intptr_t)fp, 0, 0, 0, 0, 0, 0, 0, 0));
    if (mojo_fp_is_dc_tag(fp)) return mojo_fpret(fp, mojo_dc_construct_words((int64_t)(intptr_t)fp, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0));
    if (mojo_fp_is_tag_construct(fp)) return mojo_fpret(fp, mojo_tag_construct_words((int64_t)(intptr_t)fp, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0));
    if (mojo_is_bound_method(fp)) return mojo_fpret(fp, mojo_bound_method_call_0((MojoBoundMethod *)fp));
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_fpret(fp, mojo_bound_method_call_0((MojoBoundMethod *)_bmw)); }
    return mojo_fpret(fp, mojo_fnptr_call_padded(fp, 0, (int64_t *)0));
}
static inline int64_t mojo_fnptr_call_1(void *fp, int64_t a) {
    if (mojo_is_vararg_fn(fp)) return mojo_fpret(fp, mojo_vararg_call_1(fp, 0, a));
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_fpret(fp, mojo_classobj_call((int64_t)(intptr_t)fp, 1, a, 0, 0, 0, 0, 0, 0));
    if (mojo_fp_is_dc_tag(fp)) return mojo_fpret(fp, mojo_dc_construct_words((int64_t)(intptr_t)fp, 1, a, 0, 0, 0, 0, 0, 0, 0, 0));
    if (mojo_fp_is_tag_construct(fp)) return mojo_fpret(fp, mojo_tag_construct_words((int64_t)(intptr_t)fp, 1, a, 0, 0, 0, 0, 0, 0, 0, 0));
    if (mojo_is_bound_method(fp)) return mojo_fpret(fp, mojo_bound_method_call_1((MojoBoundMethod *)fp, a));
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_fpret(fp, mojo_bound_method_call_1((MojoBoundMethod *)_bmw, a)); }
    { int64_t _v[1]; _v[0] = a; return mojo_fpret(fp, mojo_fnptr_call_padded(fp, 1, _v)); }
}
static inline int64_t mojo_fnptr_call_2(void *fp, int64_t a, int64_t b) {
    if (mojo_is_vararg_fn(fp)) return mojo_fpret(fp, mojo_vararg_call_2(fp, 0, a, b));
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_fpret(fp, mojo_classobj_call((int64_t)(intptr_t)fp, 2, a, b, 0, 0, 0, 0, 0));
    if (mojo_fp_is_dc_tag(fp)) return mojo_fpret(fp, mojo_dc_construct_words((int64_t)(intptr_t)fp, 2, a, b, 0, 0, 0, 0, 0, 0, 0));
    if (mojo_fp_is_tag_construct(fp)) return mojo_fpret(fp, mojo_tag_construct_words((int64_t)(intptr_t)fp, 2, a, b, 0, 0, 0, 0, 0, 0, 0));
    if (mojo_is_bound_method(fp)) return mojo_fpret(fp, mojo_bound_method_call_2((MojoBoundMethod *)fp, a, b));
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_fpret(fp, mojo_bound_method_call_2((MojoBoundMethod *)_bmw, a, b)); }
    { int64_t _v[2]; _v[0] = a; _v[1] = b; return mojo_fpret(fp, mojo_fnptr_call_padded(fp, 2, _v)); }
}
static inline int64_t mojo_fnptr_call_3(void *fp, int64_t a, int64_t b, int64_t c) {
    if (mojo_is_vararg_fn(fp)) return mojo_fpret(fp, mojo_vararg_call_3(fp, 0, a, b, c));
    /* The builtin `type` VALUE called with three arguments is class creation,
       however the value travelled (a local alias, a function return, a
       parameter, a chained callee) -- the compiler only sees the literal
       `type(...)` spelling, so the value reaches here as a plain function
       word. Exact identity with `mojo_type`'s address decides; a word triple
       that is not the (name, bases, namespace) shape keeps the old call. */
    if (mojo_word_is_type_value((int64_t)(intptr_t)fp)) {
        int64_t _created;
        if (mojo_try_type_create3(a, b, c, 0, &_created))
            return mojo_fpret(fp, _created);
    }
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_fpret(fp, mojo_classobj_call((int64_t)(intptr_t)fp, 3, a, b, c, 0, 0, 0, 0));
    if (mojo_fp_is_dc_tag(fp)) return mojo_fpret(fp, mojo_dc_construct_words((int64_t)(intptr_t)fp, 3, a, b, c, 0, 0, 0, 0, 0, 0));
    if (mojo_fp_is_tag_construct(fp)) return mojo_fpret(fp, mojo_tag_construct_words((int64_t)(intptr_t)fp, 3, a, b, c, 0, 0, 0, 0, 0, 0));
    if (mojo_is_bound_method(fp)) return mojo_fpret(fp, mojo_bound_method_call_3((MojoBoundMethod *)fp, a, b, c));
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_fpret(fp, mojo_bound_method_call_3((MojoBoundMethod *)_bmw, a, b, c)); }
    { int64_t _v[3]; _v[0] = a; _v[1] = b; _v[2] = c; return mojo_fpret(fp, mojo_fnptr_call_padded(fp, 3, _v)); }
}
static inline int64_t mojo_fnptr_call_4(void *fp, int64_t a, int64_t b, int64_t c, int64_t d) {
    if (mojo_is_vararg_fn(fp)) return mojo_fpret(fp, mojo_vararg_call_4(fp, 0, a, b, c, d));
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_fpret(fp, mojo_classobj_call((int64_t)(intptr_t)fp, 4, a, b, c, d, 0, 0, 0));
    if (mojo_fp_is_dc_tag(fp)) return mojo_fpret(fp, mojo_dc_construct_words((int64_t)(intptr_t)fp, 4, a, b, c, d, 0, 0, 0, 0, 0));
    if (mojo_fp_is_tag_construct(fp)) return mojo_fpret(fp, mojo_tag_construct_words((int64_t)(intptr_t)fp, 4, a, b, c, d, 0, 0, 0, 0, 0));
    if (mojo_is_bound_method(fp)) return mojo_fpret(fp, mojo_bound_method_call_4((MojoBoundMethod *)fp, a, b, c, d));
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_fpret(fp, mojo_bound_method_call_4((MojoBoundMethod *)_bmw, a, b, c, d)); }
    { int64_t _v[4]; _v[0] = a; _v[1] = b; _v[2] = c; _v[3] = d; return mojo_fpret(fp, mojo_fnptr_call_padded(fp, 4, _v)); }
}

static inline int64_t mojo_fnptr_call_5(void *fp, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4) {
    if (mojo_is_vararg_fn(fp)) return mojo_fpret(fp, mojo_vararg_call_5(fp, 0, _a0, _a1, _a2, _a3, _a4));
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_fpret(fp, mojo_classobj_call((int64_t)(intptr_t)fp, 5, _a0, _a1, _a2, _a3, _a4, 0, 0));
    if (mojo_fp_is_dc_tag(fp)) return mojo_fpret(fp, mojo_dc_construct_words((int64_t)(intptr_t)fp, 5, _a0, _a1, _a2, _a3, _a4, 0, 0, 0, 0));
    if (mojo_fp_is_tag_construct(fp)) return mojo_fpret(fp, mojo_tag_construct_words((int64_t)(intptr_t)fp, 5, _a0, _a1, _a2, _a3, _a4, 0, 0, 0, 0));
    if (mojo_is_bound_method(fp)) return mojo_fpret(fp, mojo_bound_method_call_5((MojoBoundMethod *)fp, _a0, _a1, _a2, _a3, _a4));
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_fpret(fp, mojo_bound_method_call_5((MojoBoundMethod *)_bmw, _a0, _a1, _a2, _a3, _a4)); }
    { int64_t _v[5]; _v[0] = _a0; _v[1] = _a1; _v[2] = _a2; _v[3] = _a3; _v[4] = _a4; return mojo_fpret(fp, mojo_fnptr_call_padded(fp, 5, _v)); }
}

static inline int64_t mojo_fnptr_call_6(void *fp, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5) {
    if (mojo_is_vararg_fn(fp)) return mojo_fpret(fp, mojo_vararg_call_6(fp, 0, _a0, _a1, _a2, _a3, _a4, _a5));
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_fpret(fp, mojo_classobj_call((int64_t)(intptr_t)fp, 6, _a0, _a1, _a2, _a3, _a4, _a5, 0));
    if (mojo_fp_is_dc_tag(fp)) return mojo_fpret(fp, mojo_dc_construct_words((int64_t)(intptr_t)fp, 6, _a0, _a1, _a2, _a3, _a4, _a5, 0, 0, 0));
    if (mojo_fp_is_tag_construct(fp)) return mojo_fpret(fp, mojo_tag_construct_words((int64_t)(intptr_t)fp, 6, _a0, _a1, _a2, _a3, _a4, _a5, 0, 0, 0));
    if (mojo_is_bound_method(fp)) return mojo_fpret(fp, mojo_bound_method_call_6((MojoBoundMethod *)fp, _a0, _a1, _a2, _a3, _a4, _a5));
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_fpret(fp, mojo_bound_method_call_6((MojoBoundMethod *)_bmw, _a0, _a1, _a2, _a3, _a4, _a5)); }
    { int64_t _v[6]; _v[0] = _a0; _v[1] = _a1; _v[2] = _a2; _v[3] = _a3; _v[4] = _a4; _v[5] = _a5; return mojo_fpret(fp, mojo_fnptr_call_padded(fp, 6, _v)); }
}

static inline int64_t mojo_fnptr_call_7(void *fp, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5, int64_t _a6) {
    if (mojo_is_vararg_fn(fp)) return mojo_fpret(fp, mojo_vararg_call_7(fp, 0, _a0, _a1, _a2, _a3, _a4, _a5, _a6));
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_fpret(fp, mojo_classobj_call((int64_t)(intptr_t)fp, 7, _a0, _a1, _a2, _a3, _a4, _a5, _a6));
    if (mojo_fp_is_dc_tag(fp)) return mojo_fpret(fp, mojo_dc_construct_words((int64_t)(intptr_t)fp, 7, _a0, _a1, _a2, _a3, _a4, _a5, _a6, 0, 0));
    if (mojo_fp_is_tag_construct(fp)) return mojo_fpret(fp, mojo_tag_construct_words((int64_t)(intptr_t)fp, 7, _a0, _a1, _a2, _a3, _a4, _a5, _a6, 0, 0));
    if (mojo_is_bound_method(fp)) return mojo_fpret(fp, mojo_bound_method_call_7((MojoBoundMethod *)fp, _a0, _a1, _a2, _a3, _a4, _a5, _a6));
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_fpret(fp, mojo_bound_method_call_7((MojoBoundMethod *)_bmw, _a0, _a1, _a2, _a3, _a4, _a5, _a6)); }
    { int64_t _v[7]; _v[0] = _a0; _v[1] = _a1; _v[2] = _a2; _v[3] = _a3; _v[4] = _a4; _v[5] = _a5; _v[6] = _a6; return mojo_fpret(fp, mojo_fnptr_call_padded(fp, 7, _v)); }
}

static inline int64_t mojo_fnptr_call_8(void *fp, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5, int64_t _a6, int64_t _a7) {
    if (mojo_is_vararg_fn(fp)) return mojo_fpret(fp, mojo_vararg_call_8(fp, 0, _a0, _a1, _a2, _a3, _a4, _a5, _a6, _a7));
    /* A class HANDLE: unwrap to its tag so the construction arms below bind
       the call (a handle is not a code address; `mojo_classobj_call` takes
       at most 7 positionals, so an 8-argument class call goes through the
       tag construction registries like the kw family's unwrapped arms). */
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) fp = (void *)(intptr_t)mojo_classobj_tag((int64_t)(intptr_t)fp);
    if (mojo_fp_is_dc_tag(fp)) return mojo_fpret(fp, mojo_dc_construct_words((int64_t)(intptr_t)fp, 8, _a0, _a1, _a2, _a3, _a4, _a5, _a6, _a7, 0));
    if (mojo_fp_is_tag_construct(fp)) return mojo_fpret(fp, mojo_tag_construct_words((int64_t)(intptr_t)fp, 8, _a0, _a1, _a2, _a3, _a4, _a5, _a6, _a7, 0));
    if (mojo_is_bound_method(fp)) return mojo_fpret(fp, mojo_bound_method_call_8((MojoBoundMethod *)fp, _a0, _a1, _a2, _a3, _a4, _a5, _a6, _a7));
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_fpret(fp, mojo_bound_method_call_8((MojoBoundMethod *)_bmw, _a0, _a1, _a2, _a3, _a4, _a5, _a6, _a7)); }
    { int64_t _v[8]; _v[0] = _a0; _v[1] = _a1; _v[2] = _a2; _v[3] = _a3; _v[4] = _a4; _v[5] = _a5; _v[6] = _a6; _v[7] = _a7; return mojo_fpret(fp, mojo_fnptr_call_padded(fp, 8, _v)); }
}









/* The same dispatch, for a call site that PASSES KEYWORD ARGUMENTS. A
 * callee that declares no `**kwargs` must not see them as a dict (real
 * Python binds them to named parameters), so the packed dict is handed to
 * the vararg path; the bound-method arm binds it by name through the
 * method-signature registry (`mojo_bound_method_call_kw_N` above) and the
 * bare-fnptr arm keeps dropping it, exactly as the pre-keyword helpers did. */
static inline int64_t mojo_fnptr_call_kw_0(void *fp, void *kw) {
    /* A class HANDLE (a static class's `cls`, a class value a dict
     * stored): unwrap to its tag so the construction arms below bind the
     * call exactly as a bare tag spelling always did -- a handle is not a
     * code address, and the padded call at the end would jump to it. */
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) fp = (void *)(intptr_t)mojo_classobj_tag((int64_t)(intptr_t)fp);
    if (mojo_fp_is_dc_tag(fp)) return mojo_dc_construct_words((int64_t)(intptr_t)fp, 0, 0, 0, 0, 0, 0, 0, 0, 0, kw);
    if (mojo_fp_is_tag_construct(fp)) return mojo_tag_construct_words((int64_t)(intptr_t)fp, 0, 0, 0, 0, 0, 0, 0, 0, 0, kw);
    if (mojo_is_vararg_fn(fp)) return mojo_vararg_call_0(fp, kw);
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_kw_0((MojoBoundMethod *)fp, kw);
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_bound_method_call_kw_0((MojoBoundMethod *)_bmw, kw); }
    return mojo_fnptr_call_padded(fp, 0, (int64_t *)0);
}
static inline int64_t mojo_fnptr_call_kw_1(void *fp, void *kw, int64_t a) {
    /* A class HANDLE: unwrap to its tag so the construction arms below bind
       the call (a handle is not a code address; see `mojo_fnptr_call_kw_0`). */
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) fp = (void *)(intptr_t)mojo_classobj_tag((int64_t)(intptr_t)fp);
    if (mojo_fp_is_dc_tag(fp)) return mojo_dc_construct_words((int64_t)(intptr_t)fp, 1, a, 0, 0, 0, 0, 0, 0, 0, kw);
    if (mojo_fp_is_tag_construct(fp)) return mojo_tag_construct_words((int64_t)(intptr_t)fp, 1, a, 0, 0, 0, 0, 0, 0, 0, kw);
    if (mojo_is_vararg_fn(fp)) return mojo_vararg_call_1(fp, kw, a);
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_kw_1((MojoBoundMethod *)fp, kw, a);
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_bound_method_call_kw_1((MojoBoundMethod *)_bmw, kw, a); }
    { int64_t _v[1]; _v[0] = a; return mojo_fnptr_call_padded(fp, 1, _v); }
}
static inline int64_t mojo_fnptr_call_kw_2(void *fp, void *kw, int64_t a, int64_t b) {
    /* A class HANDLE: unwrap to its tag so the construction arms below bind
       the call (a handle is not a code address; see `mojo_fnptr_call_kw_0`). */
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) fp = (void *)(intptr_t)mojo_classobj_tag((int64_t)(intptr_t)fp);
    if (mojo_fp_is_dc_tag(fp)) return mojo_dc_construct_words((int64_t)(intptr_t)fp, 2, a, b, 0, 0, 0, 0, 0, 0, kw);
    if (mojo_fp_is_tag_construct(fp)) return mojo_tag_construct_words((int64_t)(intptr_t)fp, 2, a, b, 0, 0, 0, 0, 0, 0, kw);
    if (mojo_is_vararg_fn(fp)) return mojo_vararg_call_2(fp, kw, a, b);
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_kw_2((MojoBoundMethod *)fp, kw, a, b);
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_bound_method_call_kw_2((MojoBoundMethod *)_bmw, kw, a, b); }
    { int64_t _v[2]; _v[0] = a; _v[1] = b; return mojo_fnptr_call_padded(fp, 2, _v); }
}
static inline int64_t mojo_fnptr_call_kw_3(void *fp, void *kw, int64_t a, int64_t b, int64_t c) {
    /* A class HANDLE: unwrap to its tag so the construction arms below bind
       the call (a handle is not a code address; see `mojo_fnptr_call_kw_0`). */
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) fp = (void *)(intptr_t)mojo_classobj_tag((int64_t)(intptr_t)fp);
    if (mojo_fp_is_dc_tag(fp)) return mojo_dc_construct_words((int64_t)(intptr_t)fp, 3, a, b, c, 0, 0, 0, 0, 0, kw);
    if (mojo_fp_is_tag_construct(fp)) return mojo_tag_construct_words((int64_t)(intptr_t)fp, 3, a, b, c, 0, 0, 0, 0, 0, kw);
    if (mojo_is_vararg_fn(fp)) return mojo_vararg_call_3(fp, kw, a, b, c);
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_kw_3((MojoBoundMethod *)fp, kw, a, b, c);
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_bound_method_call_kw_3((MojoBoundMethod *)_bmw, kw, a, b, c); }
    { int64_t _v[3]; _v[0] = a; _v[1] = b; _v[2] = c; return mojo_fnptr_call_padded(fp, 3, _v); }
}
static inline int64_t mojo_fnptr_call_kw_4(void *fp, void *kw, int64_t a, int64_t b, int64_t c, int64_t d) {
    /* A class HANDLE: unwrap to its tag so the construction arms below bind
       the call (a handle is not a code address; see `mojo_fnptr_call_kw_0`). */
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) fp = (void *)(intptr_t)mojo_classobj_tag((int64_t)(intptr_t)fp);
    if (mojo_fp_is_dc_tag(fp)) return mojo_dc_construct_words((int64_t)(intptr_t)fp, 4, a, b, c, d, 0, 0, 0, 0, kw);
    if (mojo_fp_is_tag_construct(fp)) return mojo_tag_construct_words((int64_t)(intptr_t)fp, 4, a, b, c, d, 0, 0, 0, 0, kw);
    if (mojo_is_vararg_fn(fp)) return mojo_vararg_call_4(fp, kw, a, b, c, d);
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_kw_4((MojoBoundMethod *)fp, kw, a, b, c, d);
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_bound_method_call_kw_4((MojoBoundMethod *)_bmw, kw, a, b, c, d); }
    { int64_t _v[4]; _v[0] = a; _v[1] = b; _v[2] = c; _v[3] = d; return mojo_fnptr_call_padded(fp, 4, _v); }
}

static inline int64_t mojo_fnptr_call_kw_5(void *fp, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4) {
    /* A class HANDLE: unwrap to its tag so the construction arms below bind
       the call (a handle is not a code address; see `mojo_fnptr_call_kw_0`). */
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) fp = (void *)(intptr_t)mojo_classobj_tag((int64_t)(intptr_t)fp);
    if (mojo_fp_is_dc_tag(fp)) return mojo_dc_construct_words((int64_t)(intptr_t)fp, 5, _a0, _a1, _a2, _a3, _a4, 0, 0, 0, kw);
    if (mojo_fp_is_tag_construct(fp)) return mojo_tag_construct_words((int64_t)(intptr_t)fp, 5, _a0, _a1, _a2, _a3, _a4, 0, 0, 0, kw);
    if (mojo_is_vararg_fn(fp)) return mojo_vararg_call_5(fp, kw, _a0, _a1, _a2, _a3, _a4);
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_kw_5((MojoBoundMethod *)fp, kw, _a0, _a1, _a2, _a3, _a4);
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_bound_method_call_kw_5((MojoBoundMethod *)_bmw, kw, _a0, _a1, _a2, _a3, _a4); }
    { int64_t _v[5]; _v[0] = _a0; _v[1] = _a1; _v[2] = _a2; _v[3] = _a3; _v[4] = _a4; return mojo_fnptr_call_padded(fp, 5, _v); }
}

static inline int64_t mojo_fnptr_call_kw_6(void *fp, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5) {
    /* A class HANDLE: unwrap to its tag so the construction arms below bind
       the call (a handle is not a code address; see `mojo_fnptr_call_kw_0`). */
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) fp = (void *)(intptr_t)mojo_classobj_tag((int64_t)(intptr_t)fp);
    if (mojo_fp_is_dc_tag(fp)) return mojo_dc_construct_words((int64_t)(intptr_t)fp, 6, _a0, _a1, _a2, _a3, _a4, _a5, 0, 0, kw);
    if (mojo_fp_is_tag_construct(fp)) return mojo_tag_construct_words((int64_t)(intptr_t)fp, 6, _a0, _a1, _a2, _a3, _a4, _a5, 0, 0, kw);
    if (mojo_is_vararg_fn(fp)) return mojo_vararg_call_6(fp, kw, _a0, _a1, _a2, _a3, _a4, _a5);
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_kw_6((MojoBoundMethod *)fp, kw, _a0, _a1, _a2, _a3, _a4, _a5);
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_bound_method_call_kw_6((MojoBoundMethod *)_bmw, kw, _a0, _a1, _a2, _a3, _a4, _a5); }
    { int64_t _v[6]; _v[0] = _a0; _v[1] = _a1; _v[2] = _a2; _v[3] = _a3; _v[4] = _a4; _v[5] = _a5; return mojo_fnptr_call_padded(fp, 6, _v); }
}

static inline int64_t mojo_fnptr_call_kw_7(void *fp, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5, int64_t _a6) {
    /* A class HANDLE: unwrap to its tag so the construction arms below bind
       the call (a handle is not a code address; see `mojo_fnptr_call_kw_0`). */
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) fp = (void *)(intptr_t)mojo_classobj_tag((int64_t)(intptr_t)fp);
    if (mojo_fp_is_dc_tag(fp)) return mojo_dc_construct_words((int64_t)(intptr_t)fp, 7, _a0, _a1, _a2, _a3, _a4, _a5, _a6, 0, kw);
    if (mojo_fp_is_tag_construct(fp)) return mojo_tag_construct_words((int64_t)(intptr_t)fp, 7, _a0, _a1, _a2, _a3, _a4, _a5, _a6, 0, kw);
    if (mojo_is_vararg_fn(fp)) return mojo_vararg_call_7(fp, kw, _a0, _a1, _a2, _a3, _a4, _a5, _a6);
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_kw_7((MojoBoundMethod *)fp, kw, _a0, _a1, _a2, _a3, _a4, _a5, _a6);
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_bound_method_call_kw_7((MojoBoundMethod *)_bmw, kw, _a0, _a1, _a2, _a3, _a4, _a5, _a6); }
    { int64_t _v[7]; _v[0] = _a0; _v[1] = _a1; _v[2] = _a2; _v[3] = _a3; _v[4] = _a4; _v[5] = _a5; _v[6] = _a6; return mojo_fnptr_call_padded(fp, 7, _v); }
}

static inline int64_t mojo_fnptr_call_kw_8(void *fp, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5, int64_t _a6, int64_t _a7) {
    /* A class HANDLE: unwrap to its tag so the construction arms below bind
       the call (a handle is not a code address; see `mojo_fnptr_call_kw_0`). */
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) fp = (void *)(intptr_t)mojo_classobj_tag((int64_t)(intptr_t)fp);
    if (mojo_fp_is_dc_tag(fp)) return mojo_dc_construct_words((int64_t)(intptr_t)fp, 8, _a0, _a1, _a2, _a3, _a4, _a5, _a6, _a7, kw);
    if (mojo_fp_is_tag_construct(fp)) return mojo_tag_construct_words((int64_t)(intptr_t)fp, 8, _a0, _a1, _a2, _a3, _a4, _a5, _a6, _a7, kw);
    if (mojo_is_vararg_fn(fp)) return mojo_vararg_call_8(fp, kw, _a0, _a1, _a2, _a3, _a4, _a5, _a6, _a7);
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_kw_8((MojoBoundMethod *)fp, kw, _a0, _a1, _a2, _a3, _a4, _a5, _a6, _a7);
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_bound_method_call_kw_8((MojoBoundMethod *)_bmw, kw, _a0, _a1, _a2, _a3, _a4, _a5, _a6, _a7); }
    { int64_t _v[8]; _v[0] = _a0; _v[1] = _a1; _v[2] = _a2; _v[3] = _a3; _v[4] = _a4; _v[5] = _a5; _v[6] = _a6; _v[7] = _a7; return mojo_fnptr_call_padded(fp, 8, _v); }
}









/* The `double`-returning twin of each helper above. A callee whose real
 * return type is `double` cannot be called through an `int64_t (*)(...)`
 * cast and have the value survive: it comes back in an SSE register, not
 * the general-purpose one the `int64_t` return reads, so the bits are
 * whatever the ABI happened to leave there (measured: `d = lambda: 1.5;
 * print(d())` printed 2.1393696074e-314). These are the same helpers with
 * the real return type, so the call is well-typed and the value arrives.
 * The codegen picks them only when it knows the callee returns a double —
 * see `_lower_fnptr_call_value`. */
static inline double mojo_fnptr_call_d0(void *fp) {
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_d0((MojoBoundMethod *)fp);
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_bound_method_call_d0((MojoBoundMethod *)_bmw); }
    return ((double (*)(void))fp)();
}
static inline double mojo_fnptr_call_d1(void *fp, int64_t a) {
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_d1((MojoBoundMethod *)fp, a);
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_bound_method_call_d1((MojoBoundMethod *)_bmw, a); }
    return ((double (*)(int64_t))fp)(a);
}
static inline double mojo_fnptr_call_d2(void *fp, int64_t a, int64_t b) {
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_d2((MojoBoundMethod *)fp, a, b);
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_bound_method_call_d2((MojoBoundMethod *)_bmw, a, b); }
    return ((double (*)(int64_t, int64_t))fp)(a, b);
}
static inline double mojo_fnptr_call_d3(void *fp, int64_t a, int64_t b, int64_t c) {
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_d3((MojoBoundMethod *)fp, a, b, c);
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_bound_method_call_d3((MojoBoundMethod *)_bmw, a, b, c); }
    return ((double (*)(int64_t, int64_t, int64_t))fp)(a, b, c);
}
static inline double mojo_fnptr_call_d4(void *fp, int64_t a, int64_t b, int64_t c, int64_t d) {
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_d4((MojoBoundMethod *)fp, a, b, c, d);
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_bound_method_call_d4((MojoBoundMethod *)_bmw, a, b, c, d); }
    return ((double (*)(int64_t, int64_t, int64_t, int64_t))fp)(a, b, c, d);
}

/* The float-argument twins (`mojo_fnptr_call_fN`) and double-argument
 * twins (`mojo_fnptr_call_DN`) of the word helpers above: a callee whose
 * parameters are `float`/`double` reads them from FP registers, so
 * calling it through the int64_t-word helpers passes whatever the GP
 * registers held — and the call site's own widening truncated each float
 * argument to `(int64_t)` before that. Measured on std.builtin.sort's
 * comparator for `List[Scalar[DType.float32]]`: `cmp_fn(value, elem)`
 * reached `__cmp_fn(float, float)` as truncated ints in GP registers
 * against FP-register parameters, and every comparison answered from
 * garbage. The vararg/classobj arms keep the word conversion (those
 * callees receive packed words by construction); the bound-method and
 * plain arms call with the real float/double signature. */
static inline int64_t mojo_bound_method_call_f1(MojoBoundMethod *bm, float a) {
    return ((int64_t (*)(void *, float))bm->fn)(bm->self, a);
}
static inline int64_t mojo_bound_method_call_f2(MojoBoundMethod *bm, float a, float b) {
    return ((int64_t (*)(void *, float, float))bm->fn)(bm->self, a, b);
}
static inline int64_t mojo_bound_method_call_f3(MojoBoundMethod *bm, float a, float b, float c) {
    return ((int64_t (*)(void *, float, float, float))bm->fn)(bm->self, a, b, c);
}
static inline int64_t mojo_bound_method_call_f4(MojoBoundMethod *bm, float a, float b, float c, float d) {
    return ((int64_t (*)(void *, float, float, float, float))bm->fn)(bm->self, a, b, c, d);
}
static inline int64_t mojo_bound_method_call_D1(MojoBoundMethod *bm, double a) {
    return ((int64_t (*)(void *, double))bm->fn)(bm->self, a);
}
static inline int64_t mojo_bound_method_call_D2(MojoBoundMethod *bm, double a, double b) {
    return ((int64_t (*)(void *, double, double))bm->fn)(bm->self, a, b);
}
static inline int64_t mojo_bound_method_call_D3(MojoBoundMethod *bm, double a, double b, double c) {
    return ((int64_t (*)(void *, double, double, double))bm->fn)(bm->self, a, b, c);
}
static inline int64_t mojo_bound_method_call_D4(MojoBoundMethod *bm, double a, double b, double c, double d) {
    return ((int64_t (*)(void *, double, double, double, double))bm->fn)(bm->self, a, b, c, d);
}

static inline int64_t mojo_fnptr_call_f1(void *fp, float a) {
    if (mojo_is_vararg_fn(fp)) return mojo_fpret(fp, mojo_vararg_call_1(fp, 0, (int64_t)a));
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_fpret(fp, mojo_classobj_call((int64_t)(intptr_t)fp, 1, (int64_t)a, 0, 0, 0, 0, 0, 0));
    if (mojo_is_bound_method(fp)) return mojo_fpret(fp, mojo_bound_method_call_f1((MojoBoundMethod *)fp, a));
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_fpret(fp, mojo_bound_method_call_f1((MojoBoundMethod *)_bmw, a)); }
    return mojo_fpret(fp, ((int64_t (*)(float))fp)(a));
}
static inline int64_t mojo_fnptr_call_f2(void *fp, float a, float b) {
    if (mojo_is_vararg_fn(fp)) return mojo_fpret(fp, mojo_vararg_call_2(fp, 0, (int64_t)a, (int64_t)b));
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_fpret(fp, mojo_classobj_call((int64_t)(intptr_t)fp, 2, (int64_t)a, (int64_t)b, 0, 0, 0, 0, 0));
    if (mojo_is_bound_method(fp)) return mojo_fpret(fp, mojo_bound_method_call_f2((MojoBoundMethod *)fp, a, b));
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_fpret(fp, mojo_bound_method_call_f2((MojoBoundMethod *)_bmw, a, b)); }
    return mojo_fpret(fp, ((int64_t (*)(float, float))fp)(a, b));
}
static inline int64_t mojo_fnptr_call_f3(void *fp, float a, float b, float c) {
    if (mojo_is_vararg_fn(fp)) return mojo_fpret(fp, mojo_vararg_call_3(fp, 0, (int64_t)a, (int64_t)b, (int64_t)c));
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_fpret(fp, mojo_classobj_call((int64_t)(intptr_t)fp, 3, (int64_t)a, (int64_t)b, (int64_t)c, 0, 0, 0, 0));
    if (mojo_is_bound_method(fp)) return mojo_fpret(fp, mojo_bound_method_call_f3((MojoBoundMethod *)fp, a, b, c));
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_fpret(fp, mojo_bound_method_call_f3((MojoBoundMethod *)_bmw, a, b, c)); }
    return mojo_fpret(fp, ((int64_t (*)(float, float, float))fp)(a, b, c));
}
static inline int64_t mojo_fnptr_call_f4(void *fp, float a, float b, float c, float d) {
    if (mojo_is_vararg_fn(fp)) return mojo_fpret(fp, mojo_vararg_call_4(fp, 0, (int64_t)a, (int64_t)b, (int64_t)c, (int64_t)d));
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_fpret(fp, mojo_classobj_call((int64_t)(intptr_t)fp, 4, (int64_t)a, (int64_t)b, (int64_t)c, (int64_t)d, 0, 0, 0));
    if (mojo_is_bound_method(fp)) return mojo_fpret(fp, mojo_bound_method_call_f4((MojoBoundMethod *)fp, a, b, c, d));
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_fpret(fp, mojo_bound_method_call_f4((MojoBoundMethod *)_bmw, a, b, c, d)); }
    return mojo_fpret(fp, ((int64_t (*)(float, float, float, float))fp)(a, b, c, d));
}

static inline int64_t mojo_fnptr_call_D1(void *fp, double a) {
    if (mojo_is_vararg_fn(fp)) return mojo_fpret(fp, mojo_vararg_call_1(fp, 0, (int64_t)a));
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_fpret(fp, mojo_classobj_call((int64_t)(intptr_t)fp, 1, (int64_t)a, 0, 0, 0, 0, 0, 0));
    if (mojo_is_bound_method(fp)) return mojo_fpret(fp, mojo_bound_method_call_D1((MojoBoundMethod *)fp, a));
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_fpret(fp, mojo_bound_method_call_D1((MojoBoundMethod *)_bmw, a)); }
    return mojo_fpret(fp, ((int64_t (*)(double))fp)(a));
}
static inline int64_t mojo_fnptr_call_D2(void *fp, double a, double b) {
    if (mojo_is_vararg_fn(fp)) return mojo_fpret(fp, mojo_vararg_call_2(fp, 0, (int64_t)a, (int64_t)b));
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_fpret(fp, mojo_classobj_call((int64_t)(intptr_t)fp, 2, (int64_t)a, (int64_t)b, 0, 0, 0, 0, 0));
    if (mojo_is_bound_method(fp)) return mojo_fpret(fp, mojo_bound_method_call_D2((MojoBoundMethod *)fp, a, b));
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_fpret(fp, mojo_bound_method_call_D2((MojoBoundMethod *)_bmw, a, b)); }
    return mojo_fpret(fp, ((int64_t (*)(double, double))fp)(a, b));
}
static inline int64_t mojo_fnptr_call_D3(void *fp, double a, double b, double c) {
    if (mojo_is_vararg_fn(fp)) return mojo_fpret(fp, mojo_vararg_call_3(fp, 0, (int64_t)a, (int64_t)b, (int64_t)c));
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_fpret(fp, mojo_classobj_call((int64_t)(intptr_t)fp, 3, (int64_t)a, (int64_t)b, (int64_t)c, 0, 0, 0, 0));
    if (mojo_is_bound_method(fp)) return mojo_fpret(fp, mojo_bound_method_call_D3((MojoBoundMethod *)fp, a, b, c));
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_fpret(fp, mojo_bound_method_call_D3((MojoBoundMethod *)_bmw, a, b, c)); }
    return mojo_fpret(fp, ((int64_t (*)(double, double, double))fp)(a, b, c));
}
static inline int64_t mojo_fnptr_call_D4(void *fp, double a, double b, double c, double d) {
    if (mojo_is_vararg_fn(fp)) return mojo_fpret(fp, mojo_vararg_call_4(fp, 0, (int64_t)a, (int64_t)b, (int64_t)c, (int64_t)d));
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_fpret(fp, mojo_classobj_call((int64_t)(intptr_t)fp, 4, (int64_t)a, (int64_t)b, (int64_t)c, (int64_t)d, 0, 0, 0));
    if (mojo_is_bound_method(fp)) return mojo_fpret(fp, mojo_bound_method_call_D4((MojoBoundMethod *)fp, a, b, c, d));
    { int64_t _bmw; if (mojo_instance_callable((int64_t)(intptr_t)fp, &_bmw)) return mojo_fpret(fp, mojo_bound_method_call_D4((MojoBoundMethod *)_bmw, a, b, c, d)); }
    return mojo_fpret(fp, ((int64_t (*)(double, double, double, double))fp)(a, b, c, d));
}

/* Dynamic dispatch through a value that may be EITHER a MojoBoundMethod*
 * or a plain function pointer — the callee identity isn't known
 * statically (a local branch-joined from `lambda`/free-function and a
 * `self.method` value). A registered bound method re-supplies its
 * receiver via mojo_bound_method_call_N; anything else is a bare fnptr. */
static inline int64_t mojo_maybe_bound_call_0(void *f) {
    if (mojo_is_vararg_fn(f)) return mojo_vararg_call_0(f, 0);
    if (mojo_is_bound_method(f)) return mojo_bound_method_call_0((MojoBoundMethod *)f);
    return mojo_fnptr_call_0(f);
}
static inline int64_t mojo_maybe_bound_call_1(void *f, int64_t a) {
    if (mojo_is_vararg_fn(f)) return mojo_vararg_call_1(f, 0, a);
    if (mojo_is_bound_method(f)) return mojo_bound_method_call_1((MojoBoundMethod *)f, a);
    return mojo_fnptr_call_1(f, a);
}
static inline int64_t mojo_maybe_bound_call_2(void *f, int64_t a, int64_t b) {
    if (mojo_is_vararg_fn(f)) return mojo_vararg_call_2(f, 0, a, b);
    if (mojo_is_bound_method(f)) return mojo_bound_method_call_2((MojoBoundMethod *)f, a, b);
    return mojo_fnptr_call_2(f, a, b);
}
static inline int64_t mojo_maybe_bound_call_3(void *f, int64_t a, int64_t b, int64_t c) {
    if (mojo_is_vararg_fn(f)) return mojo_vararg_call_3(f, 0, a, b, c);
    if (mojo_is_bound_method(f)) return mojo_bound_method_call_3((MojoBoundMethod *)f, a, b, c);
    return mojo_fnptr_call_3(f, a, b, c);
}
static inline int64_t mojo_maybe_bound_call_4(void *f, int64_t a, int64_t b, int64_t c, int64_t d) {
    if (mojo_is_vararg_fn(f)) return mojo_vararg_call_4(f, 0, a, b, c, d);
    if (mojo_is_bound_method(f)) return mojo_bound_method_call_4((MojoBoundMethod *)f, a, b, c, d);
    return mojo_fnptr_call_4(f, a, b, c, d);
}

static inline int64_t mojo_maybe_bound_call_5(void *fp, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4) {
    if (mojo_is_vararg_fn(fp)) return mojo_vararg_call_5(fp, 0, _a0, _a1, _a2, _a3, _a4);
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_classobj_call((int64_t)(intptr_t)fp, 5, _a0, _a1, _a2, _a3, _a4, 0, 0);
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_5((MojoBoundMethod *)fp, _a0, _a1, _a2, _a3, _a4);
    return mojo_fnptr_call_5(fp, _a0, _a1, _a2, _a3, _a4);
}

static inline int64_t mojo_maybe_bound_call_6(void *fp, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5) {
    if (mojo_is_vararg_fn(fp)) return mojo_vararg_call_6(fp, 0, _a0, _a1, _a2, _a3, _a4, _a5);
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_classobj_call((int64_t)(intptr_t)fp, 6, _a0, _a1, _a2, _a3, _a4, _a5, 0);
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_6((MojoBoundMethod *)fp, _a0, _a1, _a2, _a3, _a4, _a5);
    return mojo_fnptr_call_6(fp, _a0, _a1, _a2, _a3, _a4, _a5);
}

static inline int64_t mojo_maybe_bound_call_7(void *fp, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5, int64_t _a6) {
    if (mojo_is_vararg_fn(fp)) return mojo_vararg_call_7(fp, 0, _a0, _a1, _a2, _a3, _a4, _a5, _a6);
    if (mojo_is_classobj((int64_t)(intptr_t)fp)) return mojo_classobj_call((int64_t)(intptr_t)fp, 7, _a0, _a1, _a2, _a3, _a4, _a5, _a6);
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_7((MojoBoundMethod *)fp, _a0, _a1, _a2, _a3, _a4, _a5, _a6);
    return mojo_fnptr_call_7(fp, _a0, _a1, _a2, _a3, _a4, _a5, _a6);
}

static inline int64_t mojo_maybe_bound_call_8(void *fp, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5, int64_t _a6, int64_t _a7) {
    if (mojo_is_vararg_fn(fp)) return mojo_vararg_call_8(fp, 0, _a0, _a1, _a2, _a3, _a4, _a5, _a6, _a7);
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_8((MojoBoundMethod *)fp, _a0, _a1, _a2, _a3, _a4, _a5, _a6, _a7);
    return mojo_fnptr_call_8(fp, _a0, _a1, _a2, _a3, _a4, _a5, _a6, _a7);
}









/* Keyword-argument twin of the mojo_maybe_bound_call_N family, for a local
 * branch-joined from a variadic lambda and something else that is called
 * WITH keywords. Same rule as mojo_fnptr_call_kw_N: the packed dict reaches
 * the vararg path (whose callee declares `**kwargs`), the bound-method arm
 * binds it by name through the signature registry, and the bare-fnptr path
 * drops it. */
static inline int64_t mojo_maybe_bound_call_kw_0(void *f, void *kw) {
    if (mojo_is_vararg_fn(f)) return mojo_vararg_call_0(f, kw);
    if (mojo_is_bound_method(f)) return mojo_bound_method_call_kw_0((MojoBoundMethod *)f, kw);
    return mojo_fnptr_call_kw_0(f, kw);
}
static inline int64_t mojo_maybe_bound_call_kw_1(void *f, void *kw, int64_t a) {
    if (mojo_is_vararg_fn(f)) return mojo_vararg_call_1(f, kw, a);
    if (mojo_is_bound_method(f)) return mojo_bound_method_call_kw_1((MojoBoundMethod *)f, kw, a);
    return mojo_fnptr_call_kw_1(f, kw, a);
}
static inline int64_t mojo_maybe_bound_call_kw_2(void *f, void *kw, int64_t a, int64_t b) {
    if (mojo_is_vararg_fn(f)) return mojo_vararg_call_2(f, kw, a, b);
    if (mojo_is_bound_method(f)) return mojo_bound_method_call_kw_2((MojoBoundMethod *)f, kw, a, b);
    return mojo_fnptr_call_kw_2(f, kw, a, b);
}
static inline int64_t mojo_maybe_bound_call_kw_3(void *f, void *kw, int64_t a, int64_t b, int64_t c) {
    if (mojo_is_vararg_fn(f)) return mojo_vararg_call_3(f, kw, a, b, c);
    if (mojo_is_bound_method(f)) return mojo_bound_method_call_kw_3((MojoBoundMethod *)f, kw, a, b, c);
    return mojo_fnptr_call_kw_3(f, kw, a, b, c);
}
static inline int64_t mojo_maybe_bound_call_kw_4(void *f, void *kw, int64_t a, int64_t b, int64_t c, int64_t d) {
    if (mojo_is_vararg_fn(f)) return mojo_vararg_call_4(f, kw, a, b, c, d);
    if (mojo_is_bound_method(f)) return mojo_bound_method_call_kw_4((MojoBoundMethod *)f, kw, a, b, c, d);
    return mojo_fnptr_call_kw_4(f, kw, a, b, c, d);
}

static inline int64_t mojo_maybe_bound_call_kw_5(void *fp, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4) {
    if (mojo_is_vararg_fn(fp)) return mojo_vararg_call_5(fp, kw, _a0, _a1, _a2, _a3, _a4);
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_kw_5((MojoBoundMethod *)fp, kw, _a0, _a1, _a2, _a3, _a4);
    return mojo_fnptr_call_kw_5(fp, kw, _a0, _a1, _a2, _a3, _a4);
}

static inline int64_t mojo_maybe_bound_call_kw_6(void *fp, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5) {
    if (mojo_is_vararg_fn(fp)) return mojo_vararg_call_6(fp, kw, _a0, _a1, _a2, _a3, _a4, _a5);
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_kw_6((MojoBoundMethod *)fp, kw, _a0, _a1, _a2, _a3, _a4, _a5);
    return mojo_fnptr_call_kw_6(fp, kw, _a0, _a1, _a2, _a3, _a4, _a5);
}

static inline int64_t mojo_maybe_bound_call_kw_7(void *fp, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5, int64_t _a6) {
    if (mojo_is_vararg_fn(fp)) return mojo_vararg_call_7(fp, kw, _a0, _a1, _a2, _a3, _a4, _a5, _a6);
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_kw_7((MojoBoundMethod *)fp, kw, _a0, _a1, _a2, _a3, _a4, _a5, _a6);
    return mojo_fnptr_call_kw_7(fp, kw, _a0, _a1, _a2, _a3, _a4, _a5, _a6);
}

static inline int64_t mojo_maybe_bound_call_kw_8(void *fp, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5, int64_t _a6, int64_t _a7) {
    if (mojo_is_vararg_fn(fp)) return mojo_vararg_call_8(fp, kw, _a0, _a1, _a2, _a3, _a4, _a5, _a6, _a7);
    if (mojo_is_bound_method(fp)) return mojo_bound_method_call_kw_8((MojoBoundMethod *)fp, kw, _a0, _a1, _a2, _a3, _a4, _a5, _a6, _a7);
    return mojo_fnptr_call_kw_8(fp, kw, _a0, _a1, _a2, _a3, _a4, _a5, _a6, _a7);
}










/* ── Exception stack (for try/except/raise) ──────────────────────────────
 * setjmp is emitted directly in generated functions (see gimple_codegen).
 * mojo_exc_pop / mojo_raise are real functions (no setjmp, safe to wrap). */
#define MOJO_EXC_STACK_MAX 64
extern jmp_buf _mojo_exc_stack[MOJO_EXC_STACK_MAX];
extern int     _mojo_exc_top;
/* Pop the topmost exception frame. */
void mojo_exc_pop(void);
/* Raise (longjmp to current frame). */
void mojo_raise(void);
/* Exception message slot (optional string payload for raise). */
extern char *_mojo_exc_msg;
void        mojo_exc_msg_set(char *msg);
char *mojo_exc_msg_get(void);

/* Exception object slot (for typed exceptions like ReturnValue). */
extern void *_mojo_exc_obj;
void        mojo_exc_obj_set(void *obj);
void *      mojo_exc_obj_get(void);
void *      mojo_exc_obj_or_msg(void);

/* Exception type tag (see fire_runtime.c for the dispatch rationale). */
extern int64_t _mojo_exc_type;
void    mojo_exc_type_set(int64_t type_id);
void    mojo_exc_set_empty(int64_t type_id);
int64_t mojo_exc_type_get(void);
/* Class name for an exception type tag (`type(e).__name__` on a bound
 * exception). `mojo_exc_class_register` adds compiled user classes; unknown
 * tags answer "Exception" rather than the bound message string's "str". */
char *  mojo_exc_type_name(int64_t tag);
void    mojo_exc_class_register(int64_t tag, const char *name);

/* ── Cleanup-thunk registry (doc/OWNERSHIP_MODEL.md, exception-handling
 * option 2) ──────────────────────────────────────────────────────────────
 * `mojo_raise`'s `longjmp` skips every C statement between the raise site
 * and the catching try's `setjmp` — including any `mojo_*_free` call
 * gimple_gen_infra.py's Phase 3 wiring emitted for an owned local, since
 * those live at the function's return/fallthrough points, not on the
 * exception path. This registry is a userland reimplementation of what a
 * real unwinder's landing pads give for free: codegen pushes a thunk right
 * after constructing an owned local eligible for Phase-3 freeing, and
 * cancels it (without invoking) right at the same free call it already
 * emits on the normal path. `mojo_raise` walks and invokes every thunk
 * still live back down to the catching try's checkpoint before it
 * longjmps, so an owned local created here-or-in-a-callee is freed exactly
 * once, on whichever path (normal or exceptional) actually runs. */
extern int _mojo_cleanup_top;
void mojo_cleanup_push_dict(void *p);
void mojo_cleanup_push_list(void *p);
void mojo_cleanup_push_set(void *p);
/* Stack-allocated variants (doc/OWNERSHIP_MODEL.md Phase 6) -- an
 * exception unwinding past this thunk calls `mojo_*_destroy` (buffer-only
 * teardown), never `mojo_*_free` (which would `free()` a stack address). */
void mojo_cleanup_push_dict_stack(void *p);
void mojo_cleanup_push_list_stack(void *p);
void mojo_cleanup_push_set_stack(void *p);
void mojo_cleanup_push_ptr(void *p);   /* a struct instance: unwinding free()s the block */
/* A list that SOLELY owns its string elements (every one freshly allocated by
 * the runtime function that built it) — see mojo_list_free_owned_strs. A
 * list of strings is usually BORROWED, so this is chosen by the owner, never
 * inferred from the list's element type. */
void mojo_cleanup_push_list_strs(void *p);
/* A closure's bound method and its environment are one allocation unit; this
 * is the unwind thunk that frees both (see mojo_closure_free). */
void mojo_cleanup_push_closure(void *p);
/* A class-attribute cell global (see emit_methods._cattr_restore_begin): `slot`
 * is the address of the global and `saved` the cell pointer it held on entry
 * to the function. Unwinding past this thunk writes `saved` back, so a caller
 * whose own class-name reads go through the global gets its cell back even
 * when the exception is caught by a function that never restores it. */
void mojo_cleanup_push_cattr(void **slot, void *saved);
/* Pop the `n` most-recently-pushed thunks WITHOUT invoking them -- call
 * immediately at a point that is itself about to (or just did) free those
 * same `n` locals inline. */
void mojo_cleanup_cancel_n(int64_t n);
/* Python-level frames: sys._getframe / f_back / f_lineno / f_code.co_name for functions the compiler
 * instrumented (see runtime/fire_runtime.c, "Python-level frames"). A frame is a word (0 is None). */
void    mojo_frame_enter(char *name, char *file, int64_t firstlineno);
void    mojo_frame_leave(void);
void    mojo_frame_set_line(int64_t line);
int64_t mojo_getframe(int64_t depth);
int64_t mojo_frame_back(int64_t w);
int64_t mojo_frame_lineno(int64_t w);
int64_t mojo_frame_firstlineno(int64_t w);
char *  mojo_frame_name(int64_t w);
char *  mojo_frame_file(int64_t w);
int64_t mojo_frame_depth(void);
/* Tracebacks: `e.__traceback__` is mojo_traceback(<current depth>); tb_frame / tb_next / tb_lineno read an entry. */
int64_t mojo_traceback(int64_t catcher_depth);
int64_t mojo_tb_frame(int64_t t);
int64_t mojo_tb_next(int64_t t);
int64_t mojo_tb_lineno(int64_t t);
/* Snapshot the current cleanup-stack depth as the level `_mojo_exc_top`
 * (already incremented) should unwind back down to. Call immediately
 * after bumping `_mojo_exc_top` for a new try/except level, before its
 * `setjmp`. */
void mojo_cleanup_checkpoint_save(void);
/* Record the checkpoint for a RUNTIME-pushed level (coroutine pad, gen
 * close pad): the level's unwind must run exactly the `nc` records that
 * sit above the caller's own depth right now (the coroutine body's
 * re-pushed slice records), leaving the caller's own records alone. See
 * the definition's comment in fire_runtime.c. */
void mojo_cleanup_pad_checkpoint(int lvl, int nc);

/* ── Compiled-generator (C++20 coroutine) exception boundary ─────────────
 * A coroutine body can't use setjmp/longjmp directly (the C stack frame
 * that ran setjmp() no longer exists once the coroutine has suspended by
 * returning to its caller once) -- see gimple_codegen.py's _cpp_stmt
 * TryStmt/RaiseStmt lowering. Instead, raise/try/except INSIDE a compiled
 * generator's .cpp body use real C++ exceptions, confined to that one
 * translation unit; an exception that escapes uncaught out of the whole
 * coroutine body is caught once, at the extern "C" `<base>_resume()`
 * boundary (a plain, never-suspended function call, so it's always
 * running on an ordinary live C stack frame), and translated into these
 * SAME mojo_exc_type/msg/obj slots above.
 *
 * `_resume()` still just returns a `_Bool` "did this produce a value"
 * flag, and returning false is otherwise ambiguous between "the generator
 * is genuinely exhausted" and "the generator's body raised, uncaught, and
 * unwound the whole coroutine" -- this flag disambiguates the two. Every
 * ordinary (never-suspended) consumer of a compiled generator's `_resume`
 * (a `for` loop, `next()`, or another generator's own `yield from`
 * delegation loop -- see gimple_codegen.py's _gen_for_generator_iter /
 * next() lowering / _cpp_yield_from) checks this flag immediately after
 * `_resume` reports false, and if set, propagates for real: ordinary
 * GIMPLE C code calls mojo_raise() itself (safe -- that call site was
 * never suspended, so the longjmp only ever crosses ordinary, live C
 * frames); a `yield from` delegation loop re-throws a fresh C++ exception
 * built from these same slots, so the exception keeps propagating as a
 * real C++ exception through any further-nested coroutine frames instead
 * of ever longjmp-ing across one. */
extern int _mojo_exc_pending;
void mojo_exc_pending_set(int v);
int  mojo_exc_pending_get(void);

/* ── List ─────────────────────────────────────────────────────────────────
 * Flat dynamic array of int64_t slots.  Doubles are stored as bit-casts;
 * string pointers are stored as uintptr_t casts (64-bit only).           */
/* Small-buffer storage: `data` points at `inl` (inside the struct itself)
 * until the list outgrows MOJO_LIST_INLINE elements, so a short list — the
 * overwhelmingly common case — never calls malloc, whether the struct lives
 * on the stack (a Phase-6 stack-homed local) or on the heap (mojo_list_new:
 * one allocation instead of two). Invariants every list function relies on:
 *   - `data` is NEVER NULL after init, and `cap >= MOJO_LIST_INLINE`;
 *   - `data == inl` iff the elements are still in the inline buffer, and only
 *     then must the buffer NOT be free()d or realloc()ed — the sole places
 *     that distinguish the two are _list_grow and mojo_list_destroy;
 *   - the struct must not be copied or moved by value while `data == inl`
 *     (the copy's `data` would point into the original). No code does; a
 *     MojoList is only ever used through a `MojoList *`. */
/* Two slots inline: the header was 40 B (a 48-byte malloc class, from 56 in
 * 64), and a three- or four-element list makes ONE table allocation instead
 * of staying inline — the trade the 2026-12-08 footprint census asked for
 * (85M live lists in 64-byte blocks). Every consumer is symbolic in
 * MOJO_LIST_INLINE; nothing hardcodes the number. The `flags` word below
 * takes the header to 48 B — still the same malloc class, no second
 * allocation — because it mirrors the two side registries on the list
 * itself: MOJO_LIST_HAS_KINDS (a per-slot kinds row exists) and
 * MOJO_LIST_IS_TUPLE (the tuple marker is registered). The append hot
 * path must not hash-probe either registry per push (vec_push measured
 * both probes at ~30% of push time), so each is set where its registry
 * entry is created (_kinds_row_for_write / mojo_mark_as_tuple) and
 * cleared at init. The invariant the fast paths rely on is one-sided:
 * a CLEAR bit guarantees no entry (skip the probe); a stale SET bit
 * (after _kinds_forget / mojo_list_unmark_tuple on a live list) merely
 * costs the slow lookup, never a wrong answer. */
#define MOJO_LIST_INLINE 2
#define MOJO_LIST_HAS_KINDS 1
#define MOJO_LIST_IS_TUPLE  2
typedef struct {
    int64_t *data;
    int64_t  len;
    int64_t  cap;
    int64_t  inl[MOJO_LIST_INLINE];
    int32_t  flags;
} MojoList;
/* The tag a lazy range object carries in its first (`data`) slot -- see
 * MojoRange in fire_runtime.c, which aliases these fields. In the header
 * (not only the .c) because the inline accessor below must tell a lazy
 * range from a materialized list without a registry probe. */
#define MOJO_RANGE_MAGIC 0x4D4F4A4F52474E31ULL   /* "MOJORNG1" */

/* Exception object with args (for e.args / StopIteration.value). */
typedef struct { int64_t type; char *msg; MojoList *args; } MojoExc;
char *mojo_str_dup_registered(char *s);
char *mojo_exc_text_new(int64_t type, char *msg, MojoList *args);
/* Release a `mojo_exc_text_new` block (text + header + args list struct, not
 * the list's elements) when codegen has proved the handler's reference is the
 * only one (ownership_destruct.analyze_exc_bindings). A no-op for any pointer
 * that is not such a block. See the definition in fire_runtime.c. */
void mojo_exc_free(char *text);
MojoExc *mojo_exc_new(int64_t type, char *msg, MojoList *args);
/* The exception type tag of a `mojo_exc_text_new` block addressed by the word
 * `w`, or 0 when `w` is not a registered exception text. */
int64_t mojo_exc_text_type(int64_t w);
MojoList *mojo_exc_args(void *obj);

MojoList *mojo_list_new(void);
/* Pack/unpack helpers for the List -> Span conversion of SUB-WORD elements
 * (see emit_resolve._coerce_span_args): a MojoList stores one int64_t WORD
 * per element whatever the Mojo element type, while a Span's pointer
 * arithmetic strides by the ELEMENT's C size. For elements smaller than a
 * word the conversion copies each word slot into a packed buffer (pack),
 * lets the callee work on the packed layout, then copies back (unpack).
 * `mode` selects the slot representation: 0 = integer bits (low bytes,
 * zero-extended back), 1 = signed integer (sign-extended back, so a
 * stored int8_t -1 reads back as the word -1, not 255), 2 = float32
 * whose word slot holds the DOUBLE representation (pack narrows to
 * float, unpack widens back — a byte copy would pack the double's low
 * word, which is zero for every normal float). */
void mojo_pack_list_elems(int64_t *src, void *dst, int64_t n, int64_t elem_size, int64_t mode);
void mojo_unpack_list_elems(void *src, int64_t *dst, int64_t n, int64_t elem_size, int64_t mode);
int mojo_is_registered_list(int64_t addr);
/* Open-file words the runtime handed out (`mojo_open`/`mojo_open_file`/
 * `mojo_open_file_ex`). Positive evidence only, so a `for` over an untyped
 * word can tell a file from a list/dict/set. `mojo_file_lines` materializes
 * its lines (NULL when the word is not a registered file). */
int      mojo_is_registered_file(int64_t addr);
MojoList *mojo_file_lines(int64_t v);
int mojo_boxed_is_str(int64_t v);
int mojo_is_str_box(int64_t v);
int64_t mojo_str_box_word(int64_t v);
int mojo_word_is_text(int64_t v);
/* Register a non-heap string (the codegen's `__rodata` literal pool) so
 * `mojo_boxed_is_str` can tell it from a bare int64_t. See `_reg_str` in the
 * .c for the discriminator this feeds. */
void mojo_str_register(char *s);
/* A codegen-emitted struct type tag (see `_reg_struct_tag`): struct handles
 * are never strings to `mojo_boxed_is_str`. */
void mojo_struct_tag_register(int64_t tag);
/* Alloc-by-tag registry (see fire_runtime.c): a home TU registers its
 * `_alloc_<Struct>` helper for a dict-subclass struct so an importing TU
 * can allocate the tagged subclass struct instead of a bare dict. */
void mojo_register_struct_alloc(int64_t tag, void *fn);
int64_t mojo_struct_alloc_by_tag(int64_t tag);
/* Dict-subclass backing-store registry (see fire_runtime.c): a home TU
 * registers a typed `_data` getter by tag for a dict-subclass struct,
 * so the dict entry points unwrap an erased-word subclass instance
 * (e.g. a cross-TU `Counter`) to its backing MojoDict. */
void mojo_register_dictsub_data(int64_t tag, void *getter);
/* List-subclass backing-store registry (see fire_runtime.c): the list twin
 * of the dict-subclass registry above. A home TU registers a typed `_data`
 * getter by tag for a list-subclass struct, so the word-dispatch entry
 * points unwrap an erased-word subclass instance to its backing MojoList. */
void mojo_register_listsub_data(int64_t tag, void *getter);
/* List-subclass owner registry (see fire_runtime.c): each instance's
 * `_init_<Struct>` registers its hidden `_data` MojoList pointer against the
 * struct's type tag, so a `list`-typed read that unwrapped the instance to its
 * backing list can still answer `isinstance(x, Subclass)` through the runtime.
 * `mojo_listsub_isinst(w, tag)` is that question (1 when the list's owning
 * instance has `tag` or derives from it, 0 for a plain list). */
void mojo_register_listsub_owner(int64_t data, int64_t tag);
int mojo_listsub_isinst(int64_t w, int64_t want);
/* `collections.defaultdict(factory)` backing (see fire_runtime.c):
 * a plain MojoDict plus a factory side table, built here because no
 * TU in the dylib defines the class. */
int64_t mojo_defaultdict_new(int64_t factory);
/* Dataclass-construct-by-tag registry (see fire_runtime.c): a home TU
 * registers its `_mojo_dc_construct_<Struct>` builder so a call through a
 * compiled class VALUE (the bare type-tag word a classmethod's `cls`
 * parameter carries, or `type(obj)`) constructs the tagged struct from
 * positional/keyword arguments instead of calling the tag as a function
 * pointer. */
void mojo_register_dc_construct(int64_t tag, void *fn);
void mojo_register_module_global(const char *mod, const char *name, void *cell, int64_t width);
int64_t mojo_module_global_try_get(const char *mod, const char *name);
int64_t mojo_module_global_try_set(const char *mod, const char *name, int64_t v);
void mojo_struct_set_data_field(void *obj, void *dictv, int64_t word_offset);
/* `==` between two words of unknown kind (see the definition). */
int mojo_word_eq(int64_t a, int64_t b);
/* `a == b` where at least one side is a tagged word: None equals only None,
 * a float box compares numerically with an int, a str box by content. */
int mojo_box_eq(int64_t a, int64_t b);
int mojo_is_registered_dict(int64_t addr);
/* Set-shaped sibling of the list/dict registries — see mojo_set_new. */
int mojo_is_registered_set(int64_t addr);
/* Bytes-shaped sibling of those three, and the one container kind whose
 * absence from `mojo_boxed_is_str`'s exclusions was harmless until now:
 * a `MojoBytes *` is pointer-shaped and is not a list, a dict, a set or a
 * box, so `mojo_boxed_is_str` classified a boxed bytes value as a STRING.
 * Nothing read such a value as a string until `len()` on a polymorphic
 * parameter did (emit_infra._len_of_boxed), where `mojo_strlen` over the
 * bytes object's own bytes answered a length that was right only by the
 * accident that `MojoBytes.len` sits at the same offset as `MojoList.len`.
 * Registered on allocation and NEVER removed: this runtime has no
 * `mojo_bytes_free` (see bugs/PERF_printed_container_repr_leaks_its_cat_
 * buffers.md), so a bytes object's address is never recycled and a stale
 * entry is not possible. */
int mojo_is_registered_bytes(int64_t addr);
/* `list(<a str>)`: one fresh 1-character string per byte — the element type
 * Python's own `for c in s` binds, and what the codegen's string loop
 * (emit_loops.py's `_gen_for_str`) builds with mojo_strlen +
 * mojo_cstr_slice. Byte-wise because that loop is; a code-point-wise split
 * would make the two spellings of the same iteration disagree. */
MojoList *mojo_str_chars(char *s);
/* The MojoList* view of a value whose container KIND is a runtime fact, for
 * a caller that has already ruled out the three registered container kinds:
 * a boxed STRING becomes its characters, and anything else raises
 * `TypeError: object is not iterable` (it used to become an empty list, so
 * `list(5)` printed `[]` and a loop body silently never ran). CPython names
 * the offending type here and this cannot — see the definition. */
MojoList *mojo_iter_boxed_list(int64_t v);
int64_t mojo_re_escape_w(int64_t s);
int64_t mojo_split_dyn(int64_t recv, int64_t arg);   /* pattern.split(s) or str.split(sep) on a word of unknown kind */
int     mojo_is_re_pattern(int64_t w);
int     mojo_is_re_match(int64_t w);
int64_t mojo_re_compile(char *pat, int64_t flags);                      /* handle, 0 if unsupported */
int64_t mojo_re_exec(int64_t h, char *s, int64_t pos, int64_t endpos, int64_t mode);  /* 0 match 1 search 2 fullmatch */
int64_t mojo_re_m_group(int64_t m, int64_t g);
char   *mojo_re_match_repr(int64_t m);   /* repr(m): <re.Match object; span=..., match=...> */
char   *mojo_repr_word(int64_t v);       /* repr() of a word of unknown kind (str quoted, bytes, match, int) */
int64_t mojo_re_m_start(int64_t m, int64_t g);
int64_t mojo_re_m_end(int64_t m, int64_t g);
int64_t mojo_re_getattr(int64_t obj, char *name);
int     mojo_re_getattr_ex(int64_t obj, char *name, int64_t *out);  /* 1 = answered (value may be 0) */
int64_t mojo_listiter_new(MojoList *l);   /* iter(<list>) that escapes into a call: a {list, position} iterator word */
int     mojo_is_listiter(int64_t v);
int64_t mojo_next_word(int64_t w, int has_default, int64_t dflt);   /* next(x[, d]) on a word: a noted generator handle */
int64_t mojo_next_iter_word(int64_t w, int has_default, int64_t dflt);  /* next(iter(word)[, d]) */
int64_t mojo_getitem_word(int64_t w, int64_t i);   /* list element / string character of an unknown-kind word */
void    mojo_chain_extend(MojoList *dst, int64_t src);   /* itertools.chain, one argument */
int64_t mojo_add_words(int64_t a, int64_t b);   /* str+str concatenates, else integer add */
int64_t mojo_floordiv_word(int64_t a, int64_t b); /* a // b, unbounded ints included */
int64_t mojo_mod_word(int64_t a, int64_t b);      /* a % b, Python's sign rule */
/* Unbounded shifts (the compiled shift/div-mod overflow gap, fixed 2026-12-06):
 * `1 << 63` used to reach raw native C `<<` — signed shift overflow is C
 * UB and a count >= 64 is hardware-masked (x86 masks by 63, so `1 << 64`
 * printed 1); CPython answers a bignum. These are the shift-side
 * counterparts of the overflow-checked `+ - *` helpers: plain fast path
 * with round-trip overflow detection, bignum fallback, 'I'-box LHS
 * dispatched to the limb vector, negative count raises ValueError like
 * Python. `mojo_bigint_shl` is also what the __mojo_floordiv INT64_MIN//-1
 * guard returns (2**63). */
int64_t mojo_bigint_shl(int64_t a, int64_t b);    /* a << b as a word/box */
int64_t mojo_shl_word(int64_t a, int64_t b);      /* a << b, kind-dispatched */
int64_t mojo_sar_word(int64_t a, int64_t b);      /* a >> b, kind-dispatched */
int64_t mojo_neg_word(int64_t v);                 /* -x for a word of unknown kind */
/* Bitwise `& | ^ ~` on words of unknown kind (the compiled `& | ^ ~`
 * bignum gap, 2026-12-06): native C on plain words, the limb vector for
 * an 'I' box (Python's infinite two's complement — a negative operand is
 * sign-extended forever, and ~x is -x-1 exactly), a TypeError for a
 * non-int box. `~` cannot be native C on a box WORD either: an 'I' box's
 * `bits` is the limb vector pointer, so `~` must negate and subtract one
 * (or convert) rather than complement the pointer. */
int64_t mojo_and_word(int64_t a, int64_t b);        /* a & b, unbounded ints */
int64_t mojo_or_word(int64_t a, int64_t b);         /* a | b, unbounded ints */
int64_t mojo_xor_word(int64_t a, int64_t b);        /* a ^ b, unbounded ints */
int64_t mojo_bnot_word(int64_t v);                  /* ~v, unbounded ints */
int64_t mojo_sub_words(int64_t a, int64_t b);     /* a - b, unbounded ints included */
int mojo_cmp_word(int64_t a, int64_t b);          /* -1/0/1, unbounded ints included */
/* Python's ordering (`< <= > >=`) for words whose kind is a run-time fact,
 * answering _Bool directly so NaN is False for all four. op: 0='<', 1='<=',
 * 2='>', 3='>=' (the _ORD_CMP_OPS / MOJO_CMP_OP_* encoding). 'I' operands
 * compare exactly — against each other and against a double's exact
 * mantissa*2**e value; 'd' operands keep native double semantics. */
int mojo_cmp_ord(int64_t a, int64_t b, int64_t op);
int64_t mojo_mul_word(int64_t a, int64_t b);     /* str*int repeats (a str box/ptr), else integer mul */
MojoList *mojo_iter_word(int64_t v);   /* list / dict keys / set / str / bytes of a word of unknown kind */
/* Compiled-generator signatures (filled by each unit's constructor) and the
 * live-handle table behind a dynamic call; see the definitions. */
void mojo_gen_sig_register(void *start, void *resume, void *value, void *destroy, int vkind, int np,
                           const char *const *names, int first_kwonly, const int64_t *defaults,
                           const unsigned char *has_default, const unsigned char *is_double);
void mojo_gen_sig_star(void *start, int star, int kwstar);
MojoList *mojo_iter_gen_handle(int64_t w);
int64_t mojo_gen_note(int64_t h, void *start);
int64_t mojo_gen_note_a3(int64_t h, int64_t vkind);   /* 0 int, 1 bool, 2 double, 3 str */
/* One non-raising step's VALUE of a handle registered by mojo_gen_note_a3,
 * read by that kind and BOXED where the word alone cannot carry it (bool,
 * double); an unregistered handle keeps the generic entry point's raw word. */
int64_t mojo_gen_handle_value(int64_t w);
int64_t mojo_gen_default_word(void *start, int64_t idx);
void mojo_gen_throw_set(int64_t hw, int64_t type, char *msg, void *obj);
int mojo_gen_throw_take(int64_t hw, int64_t *type, char **msg, void **obj);
int mojo_gen_cm_is_handle(int64_t w);
int64_t mojo_gen_cm_enter(int64_t w);
void mojo_gen_cm_exit_normal(int64_t w);
void mojo_gen_cm_exit_exc(int64_t w);
int64_t __mojo_gen_throw(int64_t gen, int64_t exc_type, int64_t exc_msg, int64_t exc_obj);
int64_t mojo_dyn_gen_throw(int64_t w, int64_t type, char *msg, void *obj, int64_t *out_yielded);
int64_t mojo_dyn_cm_enter(int64_t w);
void mojo_dyn_cm_exit_normal(int64_t w);
int64_t mojo_dyn_cm_exit_exc(int64_t w);
/* `x in <boxed container>`: resolves list/dict/set at runtime instead of
 * the old hardcoded-false fallback. See mojo_in_dispatch_str's definition. */
int mojo_in_dispatch_str(int64_t container, char *needle);
int mojo_in_dispatch_int(int64_t container, int64_t needle);
/* `needle in <word of unknown kind>`: the container is a TAGGED word (a
 * mixed-return value or a kind-mixed yield), so its kind is a runtime fact.
 * A list/dict/set/str word dispatches through mojo_in_dispatch_int; a float,
 * int or None word has no membership in Python and raises TypeError. */
int mojo_word_contains(int64_t container, int64_t needle);
void mojo_mark_as_tuple(MojoList *l);
void mojo_list_unmark_tuple(MojoList *l);   /* a starred unpack target is a list */
int mojo_is_tuple(MojoList *l);
/* Per-slot element kinds (see the MojoList comment above for why a flat
 * int64_t array cannot carry one). `kinds` is one byte per slot, from
 * 'i' int / 'd' double / 's' bytes / 'p' str / 'l' nested list / 'n' None,
 * and must outlive the list it describes (a `struct` format's compiled
 * field, or a codegen string-pool constant — never a temporary). Passing
 * NULL clears. A list that never had kinds costs one failed probe per
 * read and nothing anywhere else.
 * `mojo_list_slot_kind` answers 'i' for any slot this does not describe,
 * which is the same answer the int accessor would have given.
 * `mojo_list_inherit_kinds` is what every list->list copy calls, so
 * `list(t)` / `t[:]` / `t + t` of a heterogeneous list stay describable. */
void        mojo_list_set_kinds(MojoList *l, const char *kinds);
void        mojo_list_set_kinds_uniform(MojoList *l, char kind);
void        mojo_list_set_kinds_keep(MojoList *l, const char *kinds);
const char *mojo_list_get_kinds(MojoList *l);
char        mojo_list_slot_kind(MojoList *l, int64_t i);
void        mojo_list_inherit_kinds(MojoList *dst, MojoList *src);
/* How to REPR one element of a list, recorded on the VALUE for the same
 * reason the kinds string is: the element's static type is known where the
 * list is built and is unrecoverable later, because a struct-allocated element
 * carries no runtime type tag for `_mojo_dispatch_repr` to find. The codegen
 * emits `mojo_list_set_elem_repr(l, Foo___repr__)` for a literal whose element
 * type is a registered struct, and every repr walker asks
 * `mojo_list_repr_elem` per slot — NULL meaning "this list says nothing", so a
 * list it was never called for reprs exactly as before.
 *
 * The signature is `char *(*)(int64_t)` rather than the struct's own
 * `char *Foo___repr__(Foo *)`: the walkers hold one pointer for a slot they
 * read as an int64_t, and a struct pointer and that word are the same bits.
 * Both spellings of a struct's repr are acceptable here — the user's own
 * `__repr__` when there is one, the generated `_mojo_repr_<Struct>` field dump
 * otherwise — because both are `char *` of one argument wide, and which one
 * CPython would have called is decided where the call site is known.
 * `mojo_list_inherit_kinds` carries it, so `list(t)` / `t[:]` / `t + t` keep it. */
void  mojo_list_set_elem_repr(MojoList *l, void *fn);
char *mojo_list_repr_elem(MojoList *l, int64_t v);
/* The per-slot kind alphabet, as named constants. A MojoList slot is a raw
 * int64_t, so anything that ORDERS a list (mojo_list_sort) or READS one has
 * to be told what a slot holds — comparing the slots as integers orders a
 * list of strings by ADDRESS, which is non-deterministic across runs and
 * different from Python's alphabetical order. The call site passes what its
 * own element-type inference knows; the constants are here so the generated
 * C reads `mojo_list_sort (l, MOJO_KIND_STR, 0, 0)` instead of a bare
 * `'p'`, and so a new kind has one definition. */
#define MOJO_KIND_INT     'i'   /* int64_t. NOT bool and NOT None: both are
                                 * also int64_t, and a slot only says which
                                 * one it is if the byte says so. */
#define MOJO_KIND_DOUBLE  'd'
#define MOJO_KIND_BYTES   's'
#define MOJO_KIND_STR     'p'
#define MOJO_KIND_LIST    'l'   /* nested container: not totally ordered */
#define MOJO_KIND_NONE    'n'
#define MOJO_KIND_OBJ     'o'   /* an OBJECT word: a local that may hold None
                                 * or any handle (`default = None`, later maybe
                                 * a node). The value model spells that None
                                 * as the NULL word, so the NULL word renders
                                 * as None; any other word is read exactly as
                                 * an 'i' slot is (the int accessor, the
                                 * caller's own dispatch for a handle). */
#define MOJO_KIND_BOOL    'b'   /* a Python bool, 0/1 — the SAME
                                 * int64_t as MOJO_KIND_INT, so only the byte
                                 * separates them. Neither `TypeLattice.
                                 * slot_kind_byte` (which never sees a bool) nor
                                 * any hand-written list literal produces it:
                                 * `mojo_dict_items` is what records it, off
                                 * `_DictSlot.kind == 3`, and it is the only
                                 * producer. See mojo_repr_slot_kind. */
/* A read whose slot index is not known at compile time (`for x in
 * struct.unpack('<if', buf)`, `t[i]`) has to land in ONE C type, and for a
 * heterogeneous list no single accessor is right for every slot. This
 * returns the raw word for every slot that is not a float, and the ADDRESS
 * OF A BOX for a float slot — so the int64_t it returns is the box's, and
 * `mojo_is_boxed` is how a consumer tells the two apart. `mojo_box_double`
 * and `mojo_box_int` read a box (each returns the input unchanged if it is
 * not one), and `mojo_repr_boxed` is the whole resolution in one call for a
 * value that is only going to be printed. Boxes are cached per (list, slot),
 * so a loop boxes each slot once, and the cache is released with the list. */
int64_t     mojo_list_get_boxed(MojoList *l, int64_t i);
/* The CODEGEN's kinded read: every slot as a tagged word, an int slot
 * included (the plain read leaves an int bare). See the definition. */
int64_t     mojo_list_get_boxed_tagged(MojoList *l, int64_t i);
int64_t     mojo_list_get_untyped(MojoList *l, int64_t i);   /* an untyped element: the box, with None/bool unwrapped to their word */
int64_t     mojo_list_get_untyped_keep_none(MojoList *l, int64_t i);   /* as mojo_list_get_untyped, but a None element stays the None box (for == against a box) */
int         mojo_is_boxed(int64_t v);
/* The untyped word derived from a keep-None word: None's box -> 0, a
 * bool box -> its bits, anything else unchanged -- exactly the word
 * mojo_list_get_untyped returns for the same slot, derived from the
 * ONE word mojo_list_get_untyped_keep_none already loaded instead of
 * loading the slot twice. (An out-param pair helper was tried first
 * and rejected by measurement of a different kind: its address-taken
 * temp is an invalid argument to a later GIMPLE call in the same
 * function -- gcc -fgimple refused stdlib's monomorphized Array
 * __init__, `mojo_box_int(_t17)` -- while every probe shape compiled.
 * A word-in/word-out inline has no such temp.) Layout mirror of
 * MojoBox in fire_runtime.c -- keep the two in step. */
typedef struct { uint64_t magic; int64_t bits; char kind; } MojoBoxView;
static inline int64_t mojo_word_untyped_from_keep(int64_t w)
{
    if (mojo_is_boxed(w)) {
        const MojoBoxView *b = (const MojoBoxView *)(intptr_t)w;
        if (b->kind == 'n') return 0;
        if (b->kind == MOJO_KIND_BOOL) return b->bits;
    }
    return w;
}
double      mojo_box_double(int64_t v);
double      mojo_round_ndigits(double x, int64_t nd);   /* round(x, ndigits) of the exact binary value */
int64_t     mojo_box_int(int64_t v);
/* `int(x)` on a word of unknown kind (see mojo_int_of_word's own comment):
 * plain int stays, bare/boxed string parses, double box truncates, None or
 * a container raises TypeError. */
int64_t     mojo_int_of_word(int64_t w);
/* `float(x)` on a word of unknown kind. */
double      mojo_float_of_word(int64_t w);
/* Python's `int(float)`: truncation toward zero while the value fits int64_t,
 * and an EXACT kind-'I' box past ±2^63 (the double decomposed into its
 * integer mantissa and exponent, never saturated — a C `(int64_t)` cast of an
 * out-of-range double is UB and answers INT64_MAX/INT64_MIN on arm64 and
 * x86_64). inf raises OverflowError and NaN ValueError, CPython's two
 * messages verbatim. */
int64_t     mojo_int_of_double(double v);
/* A double that must travel in an int64_t slot beside integers (see
 * `_int64_may_hold_float`): a fresh kind-'d' box, never freed, whose address
 * is the word. mojo_repr_boxed / mojo_box_double read it back. */
int64_t     mojo_box_from_double(double v);
int64_t     mojo_box_from_bool(int64_t v);
/* An integer VALUE as a kind-'v' box (a kind test on a word needs the tag). */
int64_t     mojo_box_int_value(int64_t v);
int64_t     mojo_box_from_str(char *s);      /* a str in a tagged word: a kind-'p' box, renders the string */
int64_t     mojo_box_from_list(MojoList *l); /* a list/tuple in a tagged word: a kind-'l' box, renders the list repr */
int64_t     mojo_box_from_bytes(void *b);    /* a bytes value in a tagged word: kind 's', renders the bytes repr (void*: MojoBytes is declared later in this header) */
/* A STRUCT INSTANCE in a tagged word (the mixed-struct-yield join, see
 * cpp_async._cpp_tag_struct_yield_sites): a kind-'o' box whose bits are the
 * instance pointer. The instance carries its own type tag, so isinstance
 * reads it through mojo_box_ptr_word, never through the box. */
int64_t     mojo_box_from_ptr(int64_t p);
/* The instance pointer a kind-'o' box holds; any other word is returned unchanged. */
int64_t     mojo_box_ptr_word(int64_t w);
int64_t     mojo_box_none(void);             /* None in a tagged word: renders None (one shared box) */
void        mojo_list_append_word(MojoList *l, int64_t w);   /* append a tagged word under the kind it carries */
void        mojo_list_append_str_kinded(MojoList *l, const char *v);   /* a string slot under the 'p' kind */
void        mojo_list_append_double_kinded(MojoList *l, double v, char prior);   /* append a double under kind 'd'; `prior` describes the slots already there */
void        mojo_list_append_kinded(MojoList *l, int64_t v, char kind, char prior);   /* append a word under `kind`; use when a kinds row exists or the slot's kind is not in the value's C type */
/* The result of `+`, `-` or `*` where one operand is a float-possible
 * parameter (see `_float_param_arith` in emit_infra.py): `ires` is the integer
 * answer and `dres` the double answer, both already computed. Returns a fresh
 * double box holding `dres` when either raw operand word is a double box, and
 * `ires` otherwise, so the caller never allocates on the integer path. */
int64_t     mojo_float_arith_select(int64_t a, int64_t b, int64_t ires, double dres);
/* The result of `<`/`<=`/`>`/`>=` where either operand is a float box: `ires`
 * is the integer comparison's `_Bool` answer and `dres` the double one's.
 * Returns `dres` when either raw operand word is a double box, else `ires`. */
int     mojo_float_cmp_select(int64_t a, int64_t b, int ires, int dres);
/* The box's OWN word for every kind that has one — a str/bytes/list box gives
 * back its pointer, a None box the NULL word that IS None in this value model,
 * an int/bool box its integer — and the box itself, unchanged, for a float
 * (which has no int64_t spelling) or for anything that is not a box. What a
 * possibly-boxed slot read becomes when it is BOUND to a name: a local that
 * kept the box answered `is None` false for a None slot and handed every
 * consumer the box's address instead of the value. */
int64_t     mojo_box_word(int64_t v);
/* A word holding a list-subclass instance, read as the list it carries: the
 * instance's `_data` list, or the word unchanged for anything else. See
 * fire_runtime.c's mojo_listsub_word. */
int64_t     mojo_listsub_word(int64_t w);
/* The dict twin of mojo_listsub_word: a word holding a dict-subclass
 * instance, read as the dict it carries (see fire_runtime.c). */
int64_t     mojo_dictsub_word(int64_t w);
/* `x == None` / `x != None` on a possibly-boxed value (a tagged-word None is
 * the one shared kind-'n' box, which `mojo_box_word` unwraps to the NULL word
 * and an int 0 shares that word, so the kind is read from the box itself).
 * Returns 1 only for that box; any other word answers 0, which is what the
 * constant comparison answered before this existed. */
/* `Optional[T]` of a value scalar T: a pointer to a one-word cell holding the
 * value, NULL for None (mojo/middle/types.py `opt_box_ctype_of`). The typedef
 * name carries the payload type for the code generator. */
typedef struct MojoOpt_int64_t MojoOpt_int64_t;
typedef struct MojoOpt_uint64_t MojoOpt_uint64_t;
typedef struct MojoOpt_int32_t MojoOpt_int32_t;
typedef struct MojoOpt_uint32_t MojoOpt_uint32_t;
typedef struct MojoOpt_int16_t MojoOpt_int16_t;
typedef struct MojoOpt_uint16_t MojoOpt_uint16_t;
typedef struct MojoOpt_int8_t MojoOpt_int8_t;
typedef struct MojoOpt_uint8_t MojoOpt_uint8_t;
typedef struct MojoOpt_float MojoOpt_float;
typedef struct MojoOpt_double MojoOpt_double;
typedef struct MojoOpt___fp16 MojoOpt___fp16;
typedef struct MojoOpt__Bool MojoOpt__Bool;
typedef struct MojoOpt_socklen_t MojoOpt_socklen_t;
void *      mojo_opt_some(int64_t bits);
void *      mojo_opt_some_word(int64_t w);   /* a word that may be None */
void *      mojo_opt_some_double(double v);
void *      mojo_opt_some_float_word(int64_t w);
int64_t     mojo_opt_word(void *cell);       /* aborts on None */
/* `opt[]`: the cell, raising `EmptyOptionalError` for None. */
void       *mojo_opt_deref(void *cell);
double      mojo_opt_double(void *cell);     /* aborts on None */
/* `kind` is the payload: 'i' signed, 'u' unsigned, 'd' Float64, 'f' Float32,
 * 'b' Bool. */
char *      mojo_opt_str(void *cell, int kind);      /* "None" or the value */
int         mojo_opt_eq(void *a, void *b, int kind);
/* Mojo's `repr`, with `ctype` naming the payload for the type parameter. */
char *      mojo_opt_repr(void *cell, int kind, const char *ctype);
char *      mojo_repr_mojo_str(const char *s);       /* Mojo's `repr(String)` */
int         mojo_word_is_none(int64_t v);
int         mojo_word_is_bool(int64_t v, int64_t want);   /* `v is True`/`v is False` on a tagged word: a bool box with that payload */
int64_t     mojo_unbox_plain(int64_t v);
int64_t     mojo_box_none_if_null(int64_t v);   /* a container pointer word stored into a box-holding local: NULL (a callee's `return None`) becomes the shared None box, any other word is unchanged */
/* The dual of mojo_box_none_if_null: a word that IS the shared None box
 * (mojo_word_is_none) becomes the bare NULL word that IS None in a
 * REFS-convention field; every other word is unchanged. A field-to-field
 * store copies the word verbatim, so the store converts when the two
 * fields' None conventions differ. */
int64_t     mojo_none_box_to_null(int64_t v);
int64_t     mojo_unbox_ptr(int64_t v);   /* the payload of a possibly-boxed word headed for a pointer-typed struct field (generic setattr) */
/* `mojo_unbox_plain` for a word read out of a kind-carrying container
 * (`mojo_list_get_boxed`), except a None box stays the box so a destructured
 * None still reprs `None` instead of the integer 0. */
int64_t     mojo_unbox_keep_none(int64_t v);
/* `mojo_unbox_keep_none` for a word handed to a CALL: a None or bool box read
 * out of a kind-carrying container stays the box, because it is the only
 * spelling that reprs `None`/`True`/`False`; every other kind flattens as
 * `mojo_unbox_plain` says. A direct literal argument (`f(None, False)`) is
 * boxed by `box_word_value` and keeps its kind this way already, so a spread
 * element (`f(*(None, False))`) must reach the callee as the same box. */
int64_t     mojo_unbox_keep_none_bool(int64_t v);
/* A possibly-boxed operand of a binary operator (`x + 1` on a None received
 * by `x = yield`, or an ordering comparison on a may-be-none word): a None
 * box raises a catchable TypeError, as CPython does, instead of being
 * unwrapped to its word (0) and computed with (or compared as 0). `op` is
 * the operator text ("+", "//", "<", ...); the message wording follows its
 * class -- arithmetic gets CPython's "unsupported operand type(s) for" text,
 * the ordering comparisons (`< <= > >=`) its "'<' not supported between
 * instances of" text. `other` is the type name of the other operand ("int"
 * or "float"); `none_is_left` says which side the None is, for CPython's
 * message order. Any other word is returned unchanged. */
int64_t     mojo_none_arith_guard(int64_t v, const char *op, const char *other, int none_is_left);
/* The same check for a coroutine body, which must not longjmp: a None box
 * marks the TypeError pending (mojo_exc_pending_set) and returns; the
 * generated code rethrows it as a catchable _MojoCppExc. */
int64_t     mojo_none_arith_guard_pending(int64_t v, const char *op, const char *other, int none_is_left);
/* Unary `-` on a possibly-boxed operand: the same check, with CPython's
 * "bad operand type for unary -" message. */
int64_t     mojo_none_unary_guard(int64_t v, const char *op);
/* The pending-flag form of mojo_none_unary_guard. */
int64_t     mojo_none_unary_guard_pending(int64_t v, const char *op);
/* Python truthiness of a word whose kind only the runtime knows (an
 * unannotated parameter, an untyped attribute read): an empty container or
 * string is false, None is false, 0 is false, anything else is true. */
int         mojo_truthy_word(int64_t w);
char       *mojo_repr_boxed(int64_t v);
char       *mojo_repr_struct_word(int64_t v);
/* `id(x)`, as the integer CPython says it is: an interned box holding the
 * word, so every classifier here reads the token as an integer rather than as
 * the container the word happens to point at. See mojo_id's own comment in
 * fire_runtime.c for the failure this prevents. */
int64_t     mojo_id(int64_t x);
void      mojo_list_free(MojoList *l);
/* A list that SOLELY owns its string elements: frees every element as a
 * `char *` and then the list. NOT the default free for a list of strings —
 * `mojo_list_append_str` borrows, so the elements of a list built by
 * `extend`, or read out of a dict, are somebody else's. Only the owner may
 * choose this; see mojo/backend_gimple/emit_infra.py's `_OWNS_STR_ELEMS`. */
void      mojo_list_free_owned_strs(MojoList *l);
/* mojo_list_init/mojo_list_destroy: the in-place halves of mojo_list_new/
 * mojo_list_free, for a stack-declared MojoList (doc/OWNERSHIP_MODEL.md
 * Phase 6) -- init/destroy never touch the MojoList* itself with
 * malloc/free, only its `data` buffer and registry membership. */
void      mojo_list_init(MojoList *l);
void      mojo_list_destroy(MojoList *l);

void    mojo_list_append_int(MojoList *l, int64_t v);
void    mojo_list_append_double(MojoList *l, double v);
void    mojo_list_append_str(MojoList *l, const char *v);
void    mojo_list_append_kinded_int(MojoList *l, int64_t v);
void    mojo_list_append_kinded_none(MojoList *l);
void    mojo_list_append_kinded_bool(MojoList *l, int64_t v);
void    mojo_list_append_kinded_bytes(MojoList *l, int64_t v);

int64_t mojo_list_get_int(MojoList *l, int64_t i);
double  mojo_list_get_double(MojoList *l, int64_t i);
/* Checked twins: an out-of-range EXPLICIT subscript raises a catchable
 * IndexError instead of answering 0 (see the C file for the split, the
 * mirror of mojo_bytes_get_checked). */
int64_t mojo_list_get_int_checked(MojoList *l, int64_t i);
double  mojo_list_get_double_checked(MojoList *l, int64_t i);
/* The checked int read, inlinable: bounds + negative-index normalization
 * in the caller's translation unit, with every other shape (NULL list,
 * out-of-range, lazy range) deferred to mojo_list_get_int_checked,
 * which keeps the exact raise / mojo_range_get semantics. A subscript
 * of a recorded-int list is the hottest read in compiled loops; as an
 * out-of-line call it also blocks the caller's vectorizer (measured:
 * the rustbench index_sum loop paid ~5.7 cycles/element through the
 * call where the inlined load plus native add is the shape gcc
 * auto-vectorizes). Static inline, so no external symbol is generated;
 * the slow path remains mojo_list_get_int_checked. */
static inline int64_t mojo_list_get_int_fast(MojoList *l, int64_t i)
{
    if (__builtin_expect(l && l->data != (int64_t *)(uintptr_t)MOJO_RANGE_MAGIC, 1)) {
        int64_t n = l->len;
        int64_t j = i < 0 ? i + n : i;
        if (__builtin_expect(j >= 0 && j < n, 1)) return l->data[j];
    }
    return mojo_list_get_int_checked(l, i);
}

/* The lenient twin, for loop-INTERNAL reads (the element they load is
 * addressed by a loop-controlled index: for/enumerate/zip tuple reads).
 * Identical semantics to mojo_list_get_int -- NULL and empty answer 0, a
 * lazy range defers, and there is NO bounds check beyond the empty test,
 * so an index past a list shrunk mid-iteration reads the stale slot
 * exactly as the out-of-line lenient form always has -- but the load and
 * the lazy-range test live in the caller's TU, so gcc sees the load
 * instead of an opaque call that probes the range registry (a hash
 * lookup) on every element. The slow path remains mojo_list_get_int. */
static inline int64_t mojo_list_get_int_fast_lenient(MojoList *l, int64_t i)
{
    if (__builtin_expect(l && l->data != (int64_t *)(uintptr_t)MOJO_RANGE_MAGIC, 1)) {
        if (l->len == 0) return 0;
        return l->data[i < 0 ? i + l->len : i];
    }
    return mojo_list_get_int(l, i);
}

/* The int append, inlinable for the capacity-available case. The caller
 * guarantees `v` is a PLAIN word (never a 'v' box needing
 * _int_slot_word's unboxing): the emitter chooses this only for values
 * whose static C type is a non-word fixed-width integer, whose type
 * itself proves no box can be held. Everything else defers to
 * mojo_list_append_int unchanged -- a NULL list, a lazy range (its
 * flags word aliases the range step's low bits, hence the magic test),
 * a list that describes its slots or is tuple-marked (the mirror bits
 * are one-sided: clear guarantees no kinds row / no tuple marker,
 * because rows are created only where HAS_KINDS is set and tuples
 * registered only where IS_TUPLE is set; a stale-set bit merely loses
 * the fast path), and a full list (the one _list_grow call site stays
 * the only grower). Without this, every typed push paid two calls
 * (append_int -> _list_raw_push -> mojo_require_mutable_list) where
 * the Rust Vec push it mirrors is an inlined capacity check + store. */
static inline void mojo_list_append_int_fast(MojoList *l, int64_t v)
{
    if (__builtin_expect(l && l->data != (int64_t *)(uintptr_t)MOJO_RANGE_MAGIC
                         && !(l->flags & (MOJO_LIST_HAS_KINDS | MOJO_LIST_IS_TUPLE))
                         && l->len < l->cap, 1)) {
        l->data[l->len++] = v;
        return;
    }
    mojo_list_append_int(l, v);
}

/* A double travels as its IEEE-754 BITS inside an int64_t — a list slot, a
 * box, or the int64_t the homogenized `mojo_fnptr_call_N` helpers return for
 * a callable value. The one definition of the conversion in each direction.
 * `mojo_double_from_bits` must not be written as a C cast: `(double)bits` is
 * the bits' NUMERIC value, not the double they encode. */
double  mojo_double_from_bits(int64_t bits);
int64_t mojo_double_to_bits(double v);

/* A FLOAT (32-bit) travels the same way: its IEEE-754 bit pattern in the low
 * 32 bits of the word, zero-extended. `mojo_float_from_bits` reads the low 32
 * bits and ignores the rest. `x.to_bits()` / `x._to_bits_signed()` on a float
 * and `bitcast[Float32]` lower through these. */
float   mojo_float_from_bits(int64_t bits);
int64_t mojo_float_to_bits(float v);

/* A NARROW float (`__fp16` = Float16, `__bf16` = BFloat16) travels the same
 * way: its 16-bit IEEE-754 pattern, zero-extended. `x.to_bits()` /
 * `x._to_bits_signed()` on a width-1 Float16 / BFloat16 scalar lower through
 * these. */
int64_t mojo_half_to_bits(mojo_fp16_param_t v);
int64_t mojo_bfloat16_to_bits(__bf16 v);

int64_t mojo_list_len(MojoList *l);

int mojo_list_contains_int(MojoList *l, int64_t v);
int mojo_list_contains_double(MojoList *l, double v);
int mojo_list_contains_str(MojoList *l, char *v);
/* `x in <list>` for an int needle over a str / kind-mixed list: each slot is
 * compared in its own domain (see the definition). */
int mojo_list_contains_mixed_int(MojoList *l, int64_t v);
/* `x in <list>` for a double needle over a str / kind-mixed list (the float
 * counterpart of mojo_list_contains_mixed_int; see the definition). */
int mojo_list_contains_mixed_double(MojoList *l, double v);
/* `x in <list>` when the list's element type is double (codegen-known): the
 * int and double needle forms; see the definitions. */
int mojo_list_contains_int_in_double_list(MojoList *l, int64_t v);
int mojo_list_contains_double_in_double_list(MojoList *l, double v);
/* `x in <list>` for an int64_t needle of unknown kind (str/int/None/float). */
int mojo_list_contains_word(MojoList *l, int64_t w);
/* `None in <list>` for a non-str list: a None slot is the one the kinds
 * row names 'n'. */
int mojo_list_contains_none(MojoList *l);
/* `x in <list>` / `l.index(x)` / `l.count(x)` / `l.remove(x)` for a needle
 * compared BY VALUE (`==`), which is what a CONTAINER needle needs: two
 * tuples/lists are equal by content, not by pointer identity. See the
 * definitions. */
int mojo_list_contains_value(MojoList *l, int64_t v);
int64_t mojo_list_index_value(MojoList *l, int64_t v);
int64_t mojo_list_index_word(MojoList *l, int64_t w);
int64_t mojo_list_count_value(MojoList *l, int64_t v);
void mojo_list_remove_value(MojoList *l, int64_t v);
/* `l.count(x)` — occurrence COUNT, not membership; see each definition.
 * The bytes needle is declared down at the MojoBytes block, which is where
 * that type is first defined. */
int64_t   mojo_list_count_int(MojoList *l, int64_t v);
int64_t   mojo_list_count_double(MojoList *l, double v);
int64_t   mojo_list_count_str(MojoList *l, char *v);
/* `l.count(None)` / `l.index(None)` / `l.remove(None)`: the kinds row names
 * the None slots, because an int 0 shares the word (see the definitions). */
int64_t   mojo_list_count_none(MojoList *l);

/* Item mutation and extra accessors */
void     mojo_list_set_int(MojoList *l, int64_t i, int64_t v);
void     mojo_list_insert_int(MojoList *l, int64_t i, int64_t v);
void     mojo_list_insert_double(MojoList *l, int64_t i, double v);
void     mojo_list_insert_str(MojoList *l, int64_t i, char *v);
void     mojo_list_insert_word(MojoList *l, int64_t i, int64_t w);   /* insert a word under the kind it carries (see mojo_list_insert_int) */
void     mojo_list_set_double(MojoList *l, int64_t i, double v);
void     mojo_list_set_str(MojoList *l, int64_t i, char *v);
void     mojo_list_set_word(MojoList *l, int64_t i, int64_t w);   /* store a word under the kind it carries (see mojo_list_append_word) */
char    *mojo_list_get_str(MojoList *l, int64_t i);
char    *mojo_list_get_str_checked(MojoList *l, int64_t i);
MojoList*mojo_list_slice(MojoList *l, int64_t start, int64_t stop);
/* Extended (with-step) list slice: `lst[a:b:c]` — see the C file for the
 * step==0 convention; step-less slices keep mojo_list_slice. */
MojoList*mojo_list_slice_step(MojoList *l, int has_start, int64_t start,
                              int has_stop, int64_t stop, int64_t step);
void     mojo_list_del_slice(MojoList *l, int64_t start, int64_t stop);
void     mojo_list_splice(MojoList *l, int64_t start, int64_t stop, MojoList *repl,
                          char repl_prior);
void     mojo_list_assign_step(MojoList *l, int has_start, int64_t start,
                               int has_stop, int64_t stop, int64_t step,
                               MojoList *repl);
MojoList*mojo_list_concat(MojoList *a, MojoList *b);
MojoList*mojo_list_repeat(MojoList *l, int64_t n);
void mojo_list_print(MojoList *l);

/* ── String ───────────────────────────────────────────────────────────────*/
typedef struct {
    char    *data;
    int64_t  len;
} MojoStr;

MojoStr    *mojo_str_new(char *s);
void        mojo_str_free(MojoStr *s);
MojoStr    *mojo_str_concat(MojoStr *a, MojoStr *b);
int64_t     mojo_str_len(MojoStr *s);
char *mojo_str_data(MojoStr *s);
int         mojo_str_eq(MojoStr *a, MojoStr *b);
char        mojo_str_char_at(MojoStr *s, int64_t i);
void        mojo_str_print(MojoStr *s);
char       *mojo_char_to_str(char c);
/* `s[i]` on a plain `char *` str, answered from the shared immortal table
 * instead of a fresh two-byte malloc, with the same bounds semantics as
 * `mojo_cstr_slice(s, i, i + 1)` it replaced: a negative index resolves against
 * the length, and an index at or past the end is "". NOT the caller's to free —
 * see mojo_char_at_str's own comment in fire_runtime.c. */
char       *mojo_char_at_str(char *s, int64_t i);
int64_t     mojo_ord(char *s);
/* Builtins as VALUES (`f = ord`), in the word-in/word-out ABI that
 * `mojo_fnptr_call_1` dispatches through. */
int64_t     mojo_ord_w(int64_t v);
int64_t     mojo_chr_w(int64_t v);
int64_t     mojo_float_w(int64_t v);
int64_t     mojo_bool_w(int64_t v);
int64_t     mojo_list_w(int64_t v);
int64_t     mojo_repr_w(int64_t v);
char       *mojo_chr(int64_t code);
/* unicodedata.lookup(name): the character as a str; KeyError for no such name. */
char       *mojo_unicodedata_lookup(char *name);

/* New string operations */
MojoStr    *mojo_str_slice(MojoStr *s, int64_t start, int64_t stop);
char       *mojo_cstr_slice(char *s, int64_t start, int64_t stop);
char       *mojo_cstr_slice_cp(char *s, int64_t start, int64_t stop);
char       *mojo_cstr_slice_step(char *s, int has_start, int64_t start, int has_stop, int64_t stop, int64_t step);
char       *mojo_cstr_slice_n(char *s, int64_t slen, int64_t start, int64_t stop);
int         mojo_cstr_region_eq_n(char *s, int64_t slen, int64_t start, int64_t stop, char *needle);
/* `w[start:stop]` on a WORD of unknown kind: a list, a string or a bytes
 * value, decided by the value itself. See the definition. */
int64_t     mojo_word_slice(int64_t w, int64_t start, int64_t stop);
/* `w[i]` on a word of unknown kind (a tagged mixed-return value/mixed yield):
 * dispatched by the word's kind (list/tuple, str, bytes), box-returning for a
 * float list slot; a float/int/None receiver raises TypeError. */
int64_t     mojo_word_subscript(int64_t w, int64_t i);
/* `w[<str>]` on a word of unknown kind: a registered dict (bare, or behind
 * a box) takes the boxed dict read; every other receiver raises TypeError,
 * because a str key subscripts nothing else in Python. The C++20-coroutine
 * emitter's str-keyed-subscript arm calls this for a subject it has no
 * container type for (`ep['me_key']` on a gdb.Value entry). */
int64_t     mojo_word_subscript_str(int64_t w, char *key);
/* The `MojoList *` / `char *` a TAGGED word holds, for the member-call
 * lowering: a kind-'l' box or a registered list is the list, a kind-'p' box
 * or a bare string is the text. Any other kind raises TypeError instead of
 * reading the box header as the container it is not. */
MojoList   *mojo_word_as_list(int64_t w);
char       *mojo_word_as_text(int64_t w);
char       *mojo_cstr_reverse(char *s);        /* reversed(<str>) */
/* `s[start:stop] == needle` / `!= needle` without ever materializing the
 * slice - see mojo_cstr_region_eq's comment in fire_runtime.c for why this
 * exists (a real, profiled hot path: mojo_compiler.py's own self-hosted
 * tokenizer scanning for a closing triple-quote does exactly this, once per
 * character scanned, and was spending ~90% of total runtime in
 * mojo_cstr_slice's malloc+memcpy just to immediately strcmp-and-discard). */
int         mojo_cstr_region_eq(char *s, int64_t start, int64_t stop, char *needle);
MojoStr    *mojo_str_from_char(char c);
MojoStr    *mojo_str_repeat(MojoStr *s, int64_t n);
int64_t     mojo_str_to_int(MojoStr *s);
double      mojo_str_to_float(MojoStr *s);

/* String method operations on char* */
/* The `[start[, end]]`-window family. Each has a plain 2-argument form for the
 * no-window call site and an `_from` form taking the window, with
 * MOJO_SLICE_STOP_OMITTED meaning "end not given" — the same split the
 * bytes-side search helpers use (see mojo_bytes_find_from below), so a window
 * cannot mean two different things by receiver type. The windows were
 * silently DROPPED before: `s.startswith(p, i)` compared from byte 0, which is
 * how the self-hosted tokenizer's `src.startswith(delim, j)` ended up testing
 * the whole source against a one-character prefix. */
int mojo_str_startswith(char *s, char *prefix);
int mojo_str_startswith_from(char *s, char *prefix, int64_t start, int64_t stop);
/* `s.startswith(p)` / `s.endswith(p)` where `p` is a WORD: a tuple of
 * strings (any of them matches) or a string. See the definitions. */
int mojo_str_startswith_word(char *s, int64_t p);
int mojo_str_endswith_word(char *s, int64_t p);
int mojo_str_endswith(char *s, char *suffix);
int mojo_str_endswith_from(char *s, char *suffix, int64_t start, int64_t stop);
int64_t mojo_str_find(char *s, char *needle);
int64_t mojo_str_find_from(char *s, char *needle, int64_t start, int64_t stop);
int64_t mojo_str_rfind(char *s, char *needle);
int64_t mojo_str_rfind_from(char *s, char *needle, int64_t start, int64_t stop);
int64_t mojo_str_count(char *s, char *sub);
int64_t mojo_str_count_from(char *s, char *sub, int64_t start, int64_t stop);
int mojo_str_isidentifier(char *s);
int mojo_str_isalnum(char *s);
int mojo_str_isdigit(char *s);
int mojo_str_isalpha(char *s);
int mojo_str_isspace(char *s);
int mojo_str_isupper(char *s);
int mojo_str_islower(char *s);
/* The remaining str.isX() predicates CPython defines on `str` but NOT on
 * `bytes` (see mojo_bytes_is's header comment for why the two sets
 * differ). All ten go through ONE kernel (mojo_is_kind in
 * fire_runtime.c) so the str and bytes answers cannot drift apart. */
int mojo_str_istitle(char *s);
int mojo_str_isascii(char *s);
int mojo_str_isprintable(char *s);
int mojo_str_isnumeric(char *s);
int mojo_str_startswith_char(char *s, char c);
int mojo_str_endswith_char(char *s, char c);
/* Codepoint-order comparison of two strs (<0, 0, >0), with the NUL character
 * (modified-UTF-8 C0 80) ordered at codepoint 0 like CPython. */
int mojo_str_cmp(char *a, char *b);
int mojo_cstr_cmp(char *a, char *b);
/* `mojo_cstr_cmp` with ONE side an int64_t slot that holds either a boxed
 * string or a byte code; 0 means equal, as in its twin. See the comment on the
 * definition. */
int mojo_cstr_cmp_word(char *s, int64_t w);
int mojo_str_contains(char *haystack, char *needle);
MojoList *mojo_str_split(char *s, char *sep);
MojoList *mojo_str_splitlines(char *s);
MojoList *mojo_str_splitlines_keep(char *s, int keepends);
MojoList *mojo_str_rsplit(char *s, char *sep, int64_t maxsplit);
MojoList *mojo_str_partition(char *s, char *sep);
MojoList *mojo_str_rpartition(char *s, char *sep);
char *mojo_c_getenv(char *name);

int mojo_truthy_cstr(char *s);
int mojo_pyobject_truthy(int64_t box);
int mojo_pyobject_is_container(int64_t box);
int64_t mojo_pyobject_hash(int64_t box);
/* Hasher: the `hasher` argument of a stdlib `__hash__(mut hasher)`. A word that
   holds a heap state; a scalar's `__hash__(hasher)` folds its value in, and
   `mojo_hasher_finish` reads the result. */
/* A program's own `Hasher` struct, so an erased `Some[Hasher]` argument holding
 * one reaches its `_update_with_simd` / `update`. */
void mojo_hasher_register(int64_t type_tag, void *update_with_simd, void *update);
int64_t mojo_hasher_new(void);
void mojo_hasher_update_int(int64_t hasher, int64_t value);
void mojo_hasher_update_double(int64_t hasher, double value);
void mojo_hasher_update_float(int64_t hasher, float value);
void mojo_hasher_update_bytes(int64_t hasher, const char *data);
int64_t mojo_hasher_finish(int64_t hasher);
char *mojo_pyobject_str(int64_t box);
double mojo_pyobject_box_as_double(int64_t box);
int64_t mojo_pyobject_arith(char op, int64_t a, int64_t b, int a_dbl, int b_dbl);
int64_t mojo_pyobject_truediv(int64_t a, int64_t b, int a_dbl, int b_dbl);
int64_t mojo_pyobject_floordiv(int64_t a, int64_t b, int a_dbl, int b_dbl);
int64_t mojo_pyobject_pow(int64_t a, int64_t b, int a_dbl);
int mojo_pyobject_cmp(char op, int64_t a, int64_t b);
int64_t mojo_strlen(char *s);
int64_t mojo_utf8_codepoint_index(char *s, int64_t byte_offset);
int64_t mojo_utf8_codepoint_to_byte_offset(char *s, int64_t cp_idx);
int64_t mojo_str_codepoint_len(char *s);
char *mojo_char_at_str_cp(char *s, int64_t i);
/* PART 6 (2026-10-23, family S): the first UTF-8 CODE POINT of s, decoded
 * (not its first byte — mojo_ord's byte read answers 0xE0 for "߷" where
 * the real `Codepoint.ord` is 2295; test_iterators pins that equality
 * against the codepoints iterator's decoded value). Same 1/2/3/4-byte
 * sequence shape mojo_str_codepoint_len's non-continuation test counts. */
int64_t mojo_str_first_codepoint(char *s);
char *mojo_platform_system(void);
char *mojo_platform_machine(void);
char *mojo_stdin_read(void);
/* `sys.stdout.write(s)` / `sys.stderr.write(s)` / `sys.stdin.write(s)`.
 * `sys.stdout` is a POSIX fd (1) boxed as an opaque handle — see
 * emit_exprs.py's sys-stream case for why that representation was chosen
 * — so a `.write()` on it has to be resolved against the fd, not against
 * a FILE*. Lowered by ast_rewriter.py's `sys_stdout_write` /
 * `sys_stderr_write` / `sys_stdin_write` rules, which is what the
 * `sys.stdin.read()` rule above already does for reads: there is no
 * Python file-object model here, and without these the call fell through
 * to the generic unknown-method stub, which emitted `int_write(1, s)` —
 * treating the integer 1 as a `FILE *` and faulting inside fputs.
 * `fd` is validated, so a handle that is not 0/1/2 is a no-op rather
 * than a wild write(2). */
void mojo_stream_write(int64_t fd, char *s);

/* ── bytes ──────────────────────────────────────────────────────────────
 * Immutable byte string.  Heap value passed as `MojoBytes *` across the C
 * boundary, exactly like MojoStr/MojoList.  `data` is NOT
 * NUL-significant — it may contain embedded 0 bytes; always use `len`.
 * `data` is over-allocated by one trailing NUL purely so debug prints and
 * accidental char* reads don't run off the end.
 * `readonly` records MUTABILITY, not the view question: 1 for every
 * `bytes` object, 0 for a `bytearray`. It exists because `bytearray`
 * shares this struct, so with nothing in the C type to tell the two
 * apart a `memoryview` built over one could not answer `.readonly`
 * (CPython: True over bytes, False over a bytearray) without guessing.
 * Set once, at construction — every bytearray mutator keeps it 0, and no
 * bytes operation ever flips it back. */
typedef struct {
    uint8_t *data;
    int64_t  len;
    int      readonly;
} MojoBytes;
/* The bytes regex entry points take the bytes OBJECT and read data/len themselves. */
int64_t mojo_re_compile_bytes(MojoBytes *pat, int64_t flags);             /* handle, 0 if unsupported */
int64_t mojo_re_exec_bytes(int64_t h, MojoBytes *s, int64_t pos, int64_t endpos, int64_t mode);

MojoBytes *mojo_bytes_new_lit(const char *data, int64_t len); /* copies `len` bytes */
/* `x in <list of bytes>`: elements are boxed MojoBytes * pointers, so plain
 * mojo_list_contains_int would compare POINTER identity instead of `==`. */
int          mojo_list_contains_bytes(MojoList *l, MojoBytes *v);
int64_t      mojo_list_count_bytes(MojoList *l, MojoBytes *v);
MojoBytes *mojo_bytes_empty(void);
void       mojo_bytes_free(MojoBytes *b);   /* a fresh temp nothing else references */
MojoBytes *mojo_bytes_zeros(int64_t n);
MojoBytes *mojo_bytes_from_list(MojoList *l);      /* list of ints 0-255 */
MojoBytes *mojo_bytes_from_str(char *s, char *encoding, char *errors); /* 'utf-8'/'ascii' */
MojoBytes *mojo_bytes_from_cstr(const char *s);   /* NUL-terminated copy */
int64_t    mojo_bytes_len(MojoBytes *b);
int64_t    mojo_bytes_get(MojoBytes *b, int64_t i); /* -> int 0-255, neg idx ok */
MojoList *mojo_bytes_unpack_list(MojoBytes *b);   /* fresh list of the byte ints */
int64_t    mojo_unpack_target_word(int64_t w);     /* registered bytes -> its unpack list; else w */
/* `b[i]` at an explicit subscript: same read, but an out-of-range index
 * RAISES IndexError rather than answering 0. The lenient form above is
 * kept for the iteration loop, which bounds its own index. */
int64_t    mojo_bytes_get_checked(MojoBytes *b, int64_t i);
int        mojo_bytes_eq(MojoBytes *a, MojoBytes *b);
int        mojo_bytes_word_eq(int64_t w, MojoBytes *b);  /* w == b for a word of unknown static kind */
/* The three-way sibling, for `b'a' < b'b'` and for a bytes ELEMENT of an
 * ordered container. A prefix orders first. */
int        mojo_bytes_cmp(MojoBytes *a, MojoBytes *b);
int        mojo_bytes_truthy(MojoBytes *b);
char      *mojo_bytes_repr(MojoBytes *b);
char      *mojo_set_bytes_slot_repr(const char *s);
void       mojo_bytes_print(MojoBytes *b);
MojoBytes *mojo_bytes_concat(MojoBytes *a, MojoBytes *b);
MojoBytes *mojo_bytes_repeat(MojoBytes *b, int64_t n);
MojoBytes *mojo_bytes_slice(MojoBytes *b, int64_t start, int64_t stop, int64_t step);
int        mojo_bytes_contains(MojoBytes *hay, MojoBytes *needle);
int64_t    mojo_bytes_find(MojoBytes *hay, MojoBytes *needle);
int64_t    mojo_bytes_rfind(MojoBytes *hay, MojoBytes *needle);
/* start/stop use the MOJO_SLICE_STOP_OMITTED sentinel for "not given" and are
 * otherwise Python's clamped [start, end) bounds (negatives count from the
 * end, start > end yields an empty range). */
int64_t    mojo_bytes_find_from(MojoBytes *hay, MojoBytes *needle, int64_t start, int64_t stop);
int64_t    mojo_bytes_rfind_from(MojoBytes *hay, MojoBytes *needle, int64_t start, int64_t stop);
/* index/count of a single byte VALUE (bytes/bytearray `.index(0xNN)`). */
/* find/rfind over a byte VALUE answer -1 when absent; index/rindex are the
 * same search that RAISES ValueError instead. They were one function, which
 * made `b'abc'.index(b'z')` answer -1 with exit 0. */
/* `index`/`rindex`'s failure mode over a BYTES needle: -1 becomes a
 * ValueError, since the search itself is shared with find/rfind. */
int64_t    mojo_index_or_raise(int64_t at, char *detail);
int64_t    mojo_bytes_find_int(MojoBytes *b, int64_t v, int64_t start, int64_t stop);
int64_t    mojo_bytes_rfind_int(MojoBytes *b, int64_t v, int64_t start, int64_t stop);
int64_t    mojo_bytes_index_int(MojoBytes *b, int64_t v, int64_t start, int64_t stop);
int64_t    mojo_bytes_rindex_int(MojoBytes *b, int64_t v, int64_t start, int64_t stop);
int64_t    mojo_bytes_count_int(MojoBytes *b, int64_t v, int64_t start, int64_t stop);
int64_t    mojo_bytes_count(MojoBytes *hay, MojoBytes *needle);
int64_t    mojo_bytes_count_from(MojoBytes *hay, MojoBytes *needle, int64_t start, int64_t stop);
int        mojo_bytes_startswith(MojoBytes *b, MojoBytes *p);
int        mojo_bytes_endswith(MojoBytes *b, MojoBytes *p);
char      *mojo_bytes_decode(MojoBytes *b, char *encoding, char *errors);
char      *mojo_bytes_hex(MojoBytes *b);
char      *mojo_bytes_hash_hexdigest(MojoBytes *b);  /* hashlib(...).hexdigest() backing */
MojoBytes *mojo_bytes_removeprefix(MojoBytes *b, MojoBytes *p);
MojoBytes *mojo_bytes_removesuffix(MojoBytes *b, MojoBytes *p);
MojoBytes *mojo_bytes_title(MojoBytes *b);
MojoBytes *mojo_bytes_capitalize(MojoBytes *b);
MojoBytes *mojo_bytes_swapcase(MojoBytes *b);
MojoBytes *mojo_bytes_ljust(MojoBytes *b, int64_t width, int fill);
MojoBytes *mojo_bytes_rjust(MojoBytes *b, int64_t width, int fill);
MojoBytes *mojo_bytes_center(MojoBytes *b, int64_t width, int fill);
MojoBytes *mojo_bytes_zfill(MojoBytes *b, int64_t width);
/* ljust/rjust/center's `fillchar` resolved to the single byte VALUE it
 * stands for. CPython accepts ONLY a one-byte `bytes` here (`TypeError`
 * otherwise) and this compiler additionally accepts the bare int, so the
 * length check belongs at runtime — the fill expression is not a constant.
 * Passing a wrong length raises TypeError rather than silently padding
 * with the first byte. */
int         mojo_bytes_fill_byte(MojoBytes *fill);
/* partition/rpartition -> a 3-element list of (head, sep, tail). */
MojoList  *mojo_bytes_partition(MojoBytes *b, MojoBytes *sep);
MojoList  *mojo_bytes_rpartition(MojoBytes *b, MojoBytes *sep);
MojoBytes *mojo_bytes_fromhex(char *s);
/* NUL-terminated copy of the bytes' content, for the char*-keyed dict probe
 * path; truncates at an embedded NUL (documented lossiness). */
char      *mojo_bytes_cstr_key(MojoBytes *b);
MojoBytes *mojo_bytes_maketrans(MojoBytes *from, MojoBytes *to);
/* `b.translate(table, delete)`: NULL table keeps every byte, NULL delete
 * removes nothing. */
MojoBytes *mojo_bytes_translate(MojoBytes *b, MojoBytes *table, MojoBytes *delbytes);
/* `b.expandtabs([tabsize])` — the bytes twin of mojo_str_expandtabs; this
 * had no bytes implementation and answered a raw int 0. */
MojoBytes *mojo_bytes_expandtabs(MojoBytes *b, int64_t tabsize);
/* startswith/endswith WITH the optional [start[, end]] window, which was
 * silently ignored when only the prefix/suffix was passed. */
int        mojo_bytes_startswith_from(MojoBytes *b, MojoBytes *p, int64_t start, int64_t stop);
int        mojo_bytes_endswith_from(MojoBytes *b, MojoBytes *p, int64_t start, int64_t stop);
/* The bytes.isX() predicates, selected by `kind` (the MOJO_IS_* codes in
 * fire_runtime.c). `kind` is deliberately restricted to the eight
 * predicates CPython actually defines on `bytes` — isalnum isalpha
 * isascii isdigit islower isspace istitle isupper. `isprintable` and
 * `isnumeric` are `str`-only and reach the kernel through
 * mojo_str_isprintable / mojo_str_isnumeric instead; a `bytes` receiver
 * asking for them is an AttributeError (raised in the backend, matching
 * both CPython and the interpreter reference). */
int        mojo_bytes_is(MojoBytes *b, int kind);
MojoBytes *mojo_bytes_replace(MojoBytes *b, MojoBytes *from, MojoBytes *to);
/* `.replace(old, new, count)` — count < 0 or MOJO_SLICE_STOP_OMITTED replaces
 * every occurrence. */
MojoBytes *mojo_bytes_replace_n(MojoBytes *b, MojoBytes *from, MojoBytes *to, int64_t count);
MojoBytes *mojo_bytes_strip(MojoBytes *b, MojoBytes *chars, int do_left, int do_right);
MojoBytes *mojo_bytes_upper(MojoBytes *b);
MojoBytes *mojo_bytes_lower(MojoBytes *b);
MojoList  *mojo_bytes_split(MojoBytes *b, MojoBytes *sep);
MojoList  *mojo_bytes_rsplit(MojoBytes *b, MojoBytes *sep);
/* A negative maxsplit (including MOJO_SLICE_STOP_OMITTED) means unbounded, and
 * maxsplit == 0 means no split at all; from_right selects rsplit semantics
 * (splitting anchored at the end). */
MojoList  *mojo_bytes_split_max(MojoBytes *b, MojoBytes *sep, int64_t maxsplit, int from_right);
MojoBytes *mojo_bytes_sep_or_none(MojoBytes *coerced, int64_t raw);   /* split/rsplit sep from a word: the None box is NULL (whitespace split) */
MojoList  *mojo_bytes_splitlines(MojoBytes *b);
MojoList  *mojo_bytes_splitlines_keep(MojoBytes *b, int keepends);
MojoBytes *mojo_bytes_join(MojoBytes *sep, MojoList *parts);
MojoBytes *mojo_bytes_copy(MojoBytes *src);   /* bytes(bytearray) — real copy */
MojoBytes *mojo_bytes_reverse(MojoBytes *src);/* reversed(<bytes>) */

/* ── bytearray (mutable; shares the MojoBytes representation) ────────────
 * Every read op (len/index/slice/iter/in/eq/methods) is inherited from
 * the bytes path since the C type is identical. These add mutation. */
MojoBytes *mojo_bytearray_new(void);
MojoBytes *mojo_bytearray_copy(MojoBytes *src);
/* Mark an already-constructed MojoBytes as a bytearray (i.e. clear its
 * `readonly` flag). A separate call rather than a parameter on every
 * constructor because most bytearray sources are built by SHARING a
 * bytes-producing helper (`bytearray(b'x')`, `bytearray("x")`,
 * `bytearray([1,2])` all reuse the immutable ones' code); the flag is a
 * property of the CONSTRUCTOR SPELLING, which only the caller knows. */
MojoBytes *mojo_bytearray_mark(MojoBytes *b);
void       mojo_bytearray_setitem(MojoBytes *b, int64_t i, int64_t v);
void       mojo_bytearray_append(MojoBytes *b, int64_t v);
void       mojo_bytearray_extend(MojoBytes *b, MojoBytes *other);
int64_t    mojo_bytearray_pop(MojoBytes *b, int64_t i); /* i==MOJO_SLICE_STOP_OMITTED -> last */
void       mojo_bytearray_delitem(MojoBytes *b, int64_t i);
void       mojo_bytearray_splice(MojoBytes *b, int64_t start, int64_t stop, MojoBytes *repl);
void       mojo_bytearray_insert(MojoBytes *b, int64_t i, int64_t v);
void       mojo_bytearray_remove(MojoBytes *b, int64_t v);

/* ── memoryview (non-copying 1-D byte view, itemsize 1 / format 'B') ─────*/
/* `readonly` is inherited from the object the view was taken over (a
 * bytes is immutable, a bytearray is not) and is a real field rather
 * than a constant fold: this struct keeps only a raw window, so a view
 * over a bytearray and a view over a bytes are otherwise the same three
 * numbers, and folding `.readonly` to a constant got `memoryview(
 * bytearray(...)).readonly` backwards. `cast()` and slicing carry it. */
typedef struct {
    uint8_t *data;
    int64_t  len;
    int64_t  itemsize;
    int      readonly;
} MojoMemoryView;

MojoMemoryView *mojo_memoryview_new(uint8_t *data, int64_t len, int64_t itemsize);
MojoMemoryView *mojo_memoryview_from_bytes(MojoBytes *b);
int64_t         mojo_memoryview_len(MojoMemoryView *m);
int64_t         mojo_memoryview_get(MojoMemoryView *m, int64_t i);
MojoMemoryView *mojo_memoryview_slice(MojoMemoryView *m, int64_t start, int64_t stop, int64_t step);
MojoBytes      *mojo_memoryview_tobytes(MojoMemoryView *m);
int             mojo_memoryview_eq(MojoMemoryView *m, MojoBytes *b);
char           *mojo_memoryview_hex(MojoMemoryView *m);
MojoMemoryView *mojo_memoryview_cast(MojoMemoryView *m, char *fmt);
char           *mojo_memoryview_repr(MojoMemoryView *m);
/* The descriptive shape attributes. Exact for this representation, which is
 * always 1-D and contiguous; they previously had no lowering at all and
 * printed their own heap address as a decimal. The tuple-valued ones return
 * the SPELLING string, since there is no 1-tuple shape on this side. */
char           *mojo_memoryview_shape_str(MojoMemoryView *m);
char           *mojo_memoryview_strides_str(MojoMemoryView *m);
char           *mojo_memoryview_suboffsets_str(void);
int64_t         mojo_memoryview_ndim(MojoMemoryView *m);
int             mojo_memoryview_c_contiguous(MojoMemoryView *m);
int             mojo_memoryview_f_contiguous(MojoMemoryView *m);
int             mojo_memoryview_contiguous(MojoMemoryView *m);
MojoList       *mojo_memoryview_tolist(MojoMemoryView *m);
int64_t         mojo_memoryview_itemsize(MojoMemoryView *m);
int64_t         mojo_memoryview_nbytes(MojoMemoryView *m);
char           *mojo_memoryview_format(MojoMemoryView *m, char *fmt);
MojoBytes      *mojo_memoryview_obj(MojoMemoryView *m);
int             mojo_memoryview_readonly(MojoMemoryView *m);

/* ── struct module (binary pack / unpack) ───────────────────────────────
 * Format mini-language, a subset of CPython's `struct`:
 *   byte-order prefix  < > = ! @   (@ = native size+align, default)
 *   codes  x b B h H i I l L q Q f d s ? c  with optional leading count
 * A compiled format is an opaque `MojoStructFmt *`. Packed values ARE
 * `MojoBytes` (see CODEGEN_bytes_value_type). GIMPLE cannot pass a mixed
 * int64/double vararg list, so codegen lowers `struct.pack(fmt, a, b, …)`
 * to a `MojoList *` of values (ints via mojo_list_append_int, floats via
 * mojo_list_append_double, `s`/`c` fields as a MojoBytes* pointer stored
 * in an int slot) and calls mojo_struct_pack_list. unpack returns a
 * tuple-marked MojoList (`s`/`c` elements are MojoBytes* pointers in int
 * slots; float codes are doubles; everything else int64).
 * `struct.error` is raised via mojo_struct_raise_error with the tag
 * MOJO_STRUCT_ERROR_TAG (== crc32("struct.error") & 0x7fffffff, matching
 * gimple_gen_infra._exc_type_id). */
#define MOJO_STRUCT_ERROR_TAG 1315445615

typedef struct MojoStructFmt MojoStructFmt;

void            mojo_struct_raise_error(const char *msg);
MojoStructFmt  *mojo_struct_compile(const char *fmt);   /* raises struct.error on a bad format */
int64_t         mojo_struct_calcsize(const char *fmt);
MojoBytes      *mojo_struct_pack_list(const char *fmt, MojoList *values);
MojoList       *mojo_struct_unpack(const char *fmt, MojoBytes *buffer);
MojoList       *mojo_struct_unpack_from(const char *fmt, MojoBytes *buffer, int64_t offset);
void            mojo_struct_pack_into(const char *fmt, MojoBytes *buffer, int64_t offset, MojoList *values);
/* struct.Struct instance API (the handle is the compiled format itself) */
MojoStructFmt  *mojo_struct_new(const char *fmt);
int64_t         mojo_struct_size(MojoStructFmt *f);
char           *mojo_struct_format(MojoStructFmt *f);
MojoBytes      *mojo_struct_pack_h(MojoStructFmt *f, MojoList *values);
MojoList       *mojo_struct_unpack_h(MojoStructFmt *f, MojoBytes *buffer);
MojoList       *mojo_struct_unpack_from_h(MojoStructFmt *f, MojoBytes *buffer, int64_t offset);
void            mojo_struct_pack_into_h(MojoStructFmt *f, MojoBytes *buffer, int64_t offset, MojoList *values);

/* ── subprocess.run ──────────────────────────────────────────────────────
 * Mirrors Python's subprocess.CompletedProcess just enough for this
 * compiler's own build tooling (mojo.py, version.py, compile_stdlib.py, …):
 * a captured returncode/stdout/stderr. `capture_output`/`text` are the only
 * modes exercised by real call sites; `check`-triggered raising and
 * `timeout` enforcement are not implemented (see BACKLOG-CODEGEN.md).    */
typedef struct {
    int64_t returncode;
    char   *out;
    char   *err;
} MojoCompletedProcess;

MojoCompletedProcess *mojo_subprocess_run(MojoList *argv, int64_t capture_output);
int64_t mojo_subprocess_returncode(MojoCompletedProcess *p);
char   *mojo_subprocess_stdout(MojoCompletedProcess *p);
char   *mojo_subprocess_stderr(MojoCompletedProcess *p);

/* ── Dict ─────────────────────────────────────────────────────────────────
 * Open-addressing hash map with string keys and int64_t values.
 * Double and string values are stored as bit-casts / pointer casts.      */
typedef struct {
    char    *key;   /* NULL = empty slot */
    int64_t  val;
    int64_t  seq;   /* insertion order, assigned once when the key is first
                     * added — via mojo_dict_order_indices(), this drives
                     * BOTH generic repr() and real iteration (MojoDictIter,
                     * .keys()/.values()/.items()), matching Python's
                     * insertion-preserving dict guarantee, not raw
                     * hash-slot order. */
    int8_t   kind;  /* what `val` actually holds, needed by consumers that
                     * must re-interpret the untagged slot (runtime dict-keyed
                     * %-formatting): 0 = plain int64_t, 1 = double bit-cast,
                     * 2 = char * pointer, 3 = a Python bool (0/1, which is
                     * the same int64_t as case 0 and so is only separable
                     * because the tag is per SLOT), 4 = a Python `None`
                     * (also int64_t 0, same reason), 5 = a boxed STRUCT
                     * pointer, which the dict renders with the repr function
                     * `val_repr` records on itself (see
                     * mojo_dict_set_val_repr — a struct-allocated value has no
                     * runtime type tag, so the walker has nothing to dispatch
                     * on), 6 = a struct of ANOTHER type, which that one
                     * function cannot describe and which the walker sends to
                     * the generic dispatch. Maintained by the typed setters
                     * below; zero-defaulted everywhere else. */
    int8_t   keykind; /* key DOMAIN, since every key is stored as its own
                     * characters in `key` and matched with strcmp: 0 = a str
                     * key, 1 = a bytes key. Keeps `d[b'x']` and `d['x']` the
                     * two distinct entries Python says they are.
                     * 2 = an INTEGER key: `key` still holds its decimal
                     * string (so iteration, repr, copy and pop see exactly
                     * what they always did), and `ikey` holds the integer,
                     * which is what is hashed and compared. Every key that is
                     * a canonical decimal integer ("5", "-12", never "05" or
                     * "+5") is stored this way whether it arrived as the int 5
                     * or the string "5", so the two remain one key as before
                     * but a lookup by int needs no formatting at all. */
    int8_t   key_from_str; /* keykind == 2 ONLY, and orthogonal to the key
                     * DOMAIN above: 1 when the LAST key write to this slot
                     * came in through a STR-domain key, 0 when it came in as
                     * an integer. CPython stores the key OBJECT, and int and
                     * str hash-equal keys are one entry whose repr follows
                     * whichever key object was inserted LAST (`d[5] = 1;
                     * d["5"] = 2` prints `{'5': 2}`) — but keykind == 2
                     * alone cannot say which spelling was last, because
                     * `_canon_int` canonicalises a STR key into an integer
                     * slot deliberately, so `d["5"]` and `d[5]` stay the one
                     * entry they always were. The generated dict repr reads
                     * this to decide quoted-vs-unquoted; lookup, hashing,
                     * order and pop never do. Maintained by the two setters
                     * (the str-domain path sets 1, `_dict_set_ik` sets 0)
                     * and carried whole by grow/copy/merge like every other
                     * slot field. The quoted spelling itself is not stored:
                     * `_canon_int` accepts only the canonical decimal, which
                     * `mojo_dict_slot_key` already formats from `ikey`.
                     * Zero-defaulted: an integer slot freshly made in this
                     * table prints unquoted, as before. */
    int8_t   keybool; /* keykind == 2 ONLY: the key OBJECT is a Python bool
                     * (True/False), not the integer 1/0 it shares a word
                     * with. The slot cannot recover that from `ikey` — a bool
                     * is an int64_t 1 here too — so the store records it, and
                     * every view that yields the key object (`.keys()`,
                     * `.items()`, the dict's repr, a loop over the dict) asks
                     * this flag: `{True: 'x'}.keys()` was `[1]` without it.
                     *
                     * FIRST WRITE WINS, like CPython's dict: an equal later
                     * key updates the value and leaves the key OBJECT alone,
                     * so `{True: 'a'}` then `d[1] = 'b'` still yields `True`
                     * and the reverse order still yields `1` (verified against
                     * CPython 3.15). Only a FRESH slot sets this; overwrites
                     * leave it, and `_dict_set_ik` sets it only when it
                     * creates the slot.
                     *
                     * Tested with a separate pool of key-text blocks
                     * (`mojo_bool_str_transient` / `_key_is_bool_text`), not a
                     * flag the codegen passes sideways: the key's text is what
                     * the dict layer canonically normalises, so the SAME
                     * channel that already says "this decimal came from an
                     * integer" says "this one came from a bool", and every
                     * setter (literal, subscript, comprehension, update) gets
                     * it with no per-site bookkeeping. Zero-defaulted. */
    int8_t   keyid;   /* Identity-object key provenance. 0 = none. 1 = the key is a
                     * t-string Template identity (the object pointer lives in
                     * `keyobj` as an int64_t word); 2 = a t-string Interpolation
                     * identity. Used for keys that are keyed by pointer identity
                     * (CPython: Template/Interpolation compare by identity) so
                     * readback yields the key OBJECT, not the integer decimal of
                     * its address. The lookup spelling is a sentinel string that
                     * keeps this entry in the str domain (keykind 0) and cannot
                     * collide with a real int or str key. FIRST WRITE WINS like
                     * keybool. Zero-defaulted. */
    int8_t   keyfloat; /* 1 when the key OBJECT was a Python float. The key's
                     * hash/equality domain is unchanged (an integral float
                     * lives in the int domain, keykind 2, so `1.0` and `1`
                     * are one entry; a non-integral float lives in the str
                     * domain as its decimal spelling, keykind 0, like "1.5").
                     * This flag only drives repr: an integral float prints as
                     * `2.0` (not `2`), a non-integral float prints unquoted as
                     * `1.5` (not `'1.5'`). FIRST WRITE WINS like keybool:
                     * only a FRESH slot records it, so `d[1.0]=a; d[1]=b`
                     * keeps the float key object. Zero-defaulted. */
    /* Layout: the six small tags above (`kind`, `keykind`, `key_from_str`,
     * `keybool`, `keyid`, `keyfloat`) are bytes and sit together, so a slot is
     * still 7 words (56 B): every dict carries 8 inline slots, and the
     * whole-closure compile holds millions of dicts that are never freed. */
    int64_t  ikey;    /* the integer, for keykind == 2; otherwise unused */
    void    *repr;    /* kind 6 only: the repr function (int64_t -> char *) of THIS
                     * slot's struct type, recorded by mojo_dict_set_other_struct_repr.
                     * The dict's one recorded function (val_repr) describes kind-5
                     * slots only, so a second struct type otherwise had no repr at
                     * all and printed its address. NULL everywhere else. */
    void    *keyobj;  /* The key OBJECT, for the domains whose key is not its
                     * own text: a tuple (`MojoList *`, keykind 0) or a bytes
                     * value (`MojoBytes *`, keykind 1). `key` stays the entry's
                     * IDENTITY: the `T1...` content key / the bytes characters,
                     * which are hashed, strcmp'd and rendered by `_slot_key`, so
                     * `_dict_find_k`/`_slot_key` and every probe keep working
                     * exactly as they did. This is the OBJECT half, which only
                     * `keys()`/`items()` (and so iteration over them, a sort,
                     * and a repr) hand out — CPython's views yield key OBJECTS,
                     * and a tuple key rendered from its content key was the
                     * `T1100032...` string (containers/16), a bytes key its
                     * un-prefixed TEXT (`['x']` where CPython prints `[b'x']`).
                     * `keykind` says which of the two this pointer is.
                     *
                     * OWNERSHIP: the tuple is OWNED by the slot and is a COPY of
                     * what the store was given (`_dict_note_key_object`): the
                     * store's operand is the caller's tuple — a literal, or a
                     * variable the program still uses (`key = (2, 3); d[key] =
                     * v`) — so taking that pointer would free the program's own
                     * tuple with the slot. Freed with the slot by
                     * `_slot_free_key` and carried whole by grow/copy/merge, like
                     * every other slot field. The BYTES object is SHARED, not
                     * copied: a `MojoBytes` is immutable and this runtime has no
                     * `mojo_bytes_free` at all (its address is never recycled —
                     * see `_reg_bytes`), so taking the store's pointer is both
                     * safe and exactly CPython's keep-the-key-object rule. NULL
                     * for every other key: a list/dict/set key raises
                     * `unhashable type` in `mojo_dict_key_for` before it can
                     * reach a slot. */
} _DictSlot;

/* Value-kind tags for _DictSlot.kind. Kept in the header so generated code
 * never needs them — only runtime internals read/write kind today. */

/* The first slot table lives INSIDE the struct: a dict that stays within
 * MOJO_DICT_INLINE slots (it grows at half full, so up to 4 entries) never
 * allocates a table, and a stack-homed one allocates nothing at all. `slots`
 * points at `inl` until the first growth, after which `inl` is unused and
 * `slots` is a heap table. Anything that frees `slots` must first check
 * `slots != inl`; anything that copies a MojoDict struct by value would leave
 * `slots` pointing into the original and must not. */
#define MOJO_DICT_INLINE 8
typedef struct {
    _DictSlot *slots;
    int64_t    used;
    int64_t    cap;
    int64_t    next_seq;
    _DictSlot  inl[MOJO_DICT_INLINE];
    /* How to render a `kind == 5` value (see _DictSlot.kind). LAST in the
     * struct so every existing field keeps its offset, and NULL when this dict
     * holds no struct value, which is every dict whose values are scalars,
     * strings or containers.
     *
     * Why a function pointer on the VALUE, the same bargain
     * `mojo_list_set_elem_repr` makes and for the same reason: the value's
     * static type is known where the dict is built and is unrecoverable by
     * the time anything walks it. `_mojo_dispatch_repr` needs a runtime type
     * TAG, which a struct-allocated value does not carry (its first word is
     * its first field), and a global address->type registry would go stale the
     * moment a frame is reused — handing a later struct at the same address
     * another struct's repr, and a stale `P *` to the shim below would then be
     * a wild read, not merely a wrong string. Recorded from the compile-time
     * type, on the value, it has neither failure mode. */
    char      *(*val_repr)(int64_t);
    /* Nonzero when this is a Python 3.15 `frozendict` (immutable). Shares the
     * same MojoDict representation and registry as a mutable dict so read
     * operations and type dispatch stay simple; mutating operations must check
     * this flag and raise TypeError/AttributeError as CPython does. Appended
     * so existing field offsets are unchanged. */
    int         frozen;
    /* Dict-owned copies of FRESH `char *` keys handed to `mojo_dict_adopt_key`
     * (a slice, `upper()` or concat key a subscript read consumed). An open-
     * addressed set keyed by content (FNV-1a), `okeys_cap` a power of two and
     * 0 until the first adopt, and freed with the dict in `mojo_dict_destroy`.
     * Appended so existing field offsets are unchanged. */
    char      **okeys;
    int64_t     okeys_cap;
    int64_t     okeys_used;
} MojoDict;

MojoDict   *mojo_dict_new(void);
MojoDict   *mojo_frozendict_new(void);
MojoDict   *mojo_frozendict_from_dict(MojoDict *src);
MojoDict   *mojo_frozendict_copy(MojoDict *d);
MojoDict   *mojo_frozendict_from_pairs(MojoList *pairs);
MojoDict   *mojo_dict_fromkeys(MojoList *keys, int64_t value, int64_t val_kind, char *val_str);
MojoDict   *mojo_frozendict_fromkeys(MojoList *keys, int64_t value, int64_t val_kind, char *val_str);
MojoDict   *mojo_dict_fromkeys_on(MojoDict *self, MojoList *keys, int64_t value, int64_t val_kind, char *val_str);
int         mojo_is_frozen_dict(MojoDict *d);
int64_t     mojo_frozendict_hash(MojoDict *d);
void        mojo_dict_set_frozen(MojoDict *d, int frozen);
void        mojo_frozendict_check_no_mut_method(MojoDict *d, const char *method);
/* `os.environ` as a VALUE (the mapping). The per-key idioms
 * (`os.environ.get(k)`, `os.environ[k]`, `k in os.environ`,
 * `os.environ[k] = v`) are lowered to mojo_c_getenv by ast_rewriter.py
 * and do not go through this; see mojo_environ_dict's own comment in
 * fire_runtime.c for the singleton semantics and the honest, putenv-free
 * scope of writes. Declared HERE rather than beside mojo_c_getenv
 * because it is the first helper to return a container. */
MojoDict   *mojo_environ_dict(void);
/* `sys.modules` as a VALUE (the mapping): a process-wide singleton dict
 * with the dylib's CPython-Lib member modules seeded (null-word values;
 * see mojo_sys_modules' comment in fire_runtime.c). */
MojoDict   *mojo_sys_modules(void);
/* Module objects (see the registry in fire_runtime.c): a compiled module
 * registers per-name get/set accessors over its OWN globals, and
 * `sys.modules[name]` answers a handle whose attribute reads and writes
 * reach those live cells (the `_wm.filters` contract in Lib/_py_warnings.py).
 * `path` is the module's own source file as the compiler resolved it at
 * build time (NULL when no source is known): it is what the handle's repr
 * spells CPython's ` from '<source path>'` qualifier from -- for a compiled
 * module the compile-time source file is the only "loaded from" there ever
 * was. Declared here, with the MojoDict API, because the registry returns
 * one. */
void        mojo_register_module_object(const char *name, const char *path,
                                        int (*get)(char *, int64_t *),
                                        int (*set)(char *, int64_t));
int         mojo_is_module_object(int64_t w);
/* A module NAME read as a value: its registered handle (the word
 * `sys.modules[name]` holds), or 0 for a name no compiled module registered
 * — the marker word the codegen used to emit unconditionally. A module
 * passed to a function, compared (`v is os`) or typed (`type(v)`) is the
 * object, not the integer 0 (the module-as-value gap of the self-host
 * dump-match work's compiled-path gaps). */
int64_t     mojo_module_object(const char *name);
int         _mojo_moduleobj_getattr(void *obj, char *attr, int64_t *out);
int         _mojo_moduleobj_setattr(void *obj, char *attr, int64_t val);
/* `_thread` locks (see mojo_lock_new in fire_runtime.c): the
 * single-threaded runtime's uncontended lock handle. Its method targets
 * (`mojo_lock_acquire` &c.) are reached only through bound methods, so
 * they are deliberately not declared here. */
int64_t     mojo_lock_new(void);
int         mojo_is_lock(int64_t w);
/* `_contextvars.ContextVar` (see mojo_contextvar_new): one live value. */
int64_t     mojo_contextvar_new(char *name);
int         mojo_is_contextvar(int64_t w);
/* `object()` — the no-argument builtin's fresh sentinel (see
 * mojo_object_new in fire_runtime.c): a REGISTERED handle, so the
 * runtime's kind system never mistakes it for a string. */
int64_t     mojo_object_new(void);
int         mojo_is_object_sentinel(int64_t w);
/* `sys.warnoptions` as a VALUE (the list): empty singleton (no -W
 * options are parsed by this launcher). */
MojoList   *mojo_sys_warnoptions(void);
int64_t    *mojo_dict_order_indices(MojoDict *d);
void        mojo_dict_free(MojoDict *d);
/* mojo_dict_init/mojo_dict_destroy: see mojo_list_init/mojo_list_destroy's
 * comment above (same Phase 6 rationale, same shape). */
void        mojo_dict_init(MojoDict *d);
void        mojo_dict_destroy(MojoDict *d);
void        mojo_dict_clear(MojoDict *d);

void        mojo_dict_set_int(MojoDict *d, char *key, int64_t v);
int64_t mojo_gen_call_with(void *start, MojoList *pre, MojoList *a, MojoDict *kw);
/* run-time class attributes (see the definitions): a class is its type tag */
void    mojo_register_getattr_dispatch(int64_t (*fn)(void *, char *));
/* The WRITE side of the same cross-module struct reflection: `fn(obj, attr,
 * val)` returns 1 when it knew the object's runtime type and stored the field
 * (or its dynamic attribute), 0 when it did not. */
void    mojo_register_setattr_dispatch(int (*fn)(void *, char *, int64_t));
/* `obj.attr = val` on a word whose class no single unit names: every module's
 * registered setter in turn, then `mojo_setattr`'s per-object table. */
void    mojo_setattr_any(void *obj, char *attr, int64_t val);
/* struct repr across modules: `fn(word)` is the struct's repr text, or NULL for a word whose type tag it does not know */
void    mojo_register_struct_repr(char *(*fn)(int64_t));
/* struct str across modules: the `str()` twin of the above, asked by `_mojo_dispatch_str` */
void    mojo_register_struct_str(char *(*fn)(int64_t));
char   *mojo_str_struct_word(int64_t v);
/* repr() of a tagged box word, or NULL when the word is not a box */
char   *mojo_repr_box(int64_t v);
int64_t mojo_getattr_any(void *obj, char *attr);   /* obj.attr on a word: struct reflection of any module */
/* getattr(obj, attr, dflt) on a word with a runtime-computed name: a miss yields dflt. */
int64_t mojo_getattr_default(void *obj, char *attr, int64_t dflt);
void    mojo_class_register(int64_t tag, int64_t base_tag, char *name);
void    mojo_class_setattr(int64_t tag, char *name, int64_t word);
void    mojo_register_classattr_reader(int (*fn)(int64_t, char *, int64_t *));
int     mojo_class_hasattr(int64_t tag, char *name);
int64_t mojo_class_getattr(int64_t tag, char *name);                       /* AttributeError when absent */
int64_t mojo_class_getattr_default(int64_t tag, char *name, int64_t dflt);
/* The `__members__` list a desugared `class K(enum.Enum)` registers, or 0 for
 * any other word: the iterable behind `for k in K` when K reaches the loop as
 * a class-as-value (an imported enum class). */
MojoList *mojo_class_members(int64_t w);
void    mojo_class_delattr(int64_t tag, char *name);
/* a class made at run time (`type(name, bases, ns)`): a handle word, see mojo_type_new */
#define MOJO_INSTOBJ_MAGIC 0x4d494e31LL   /* an instance of a run-time class */
#define MOJO_CLASSOBJ_MAGIC 0x4d434f31LL   /* inside the 31-bit range mojo_read_type_tag_safe accepts */
int64_t mojo_type_new(char *name);
/* THE class value of a STATIC class: a shared, registered handle for its type
 * tag (0 for a tag outside the static range). A class word is a heap handle or
 * a builtin-type handle and never a bare integer, so an integer equal to a
 * registered tag cannot be read as the class anywhere a word is asked what it
 * is. Every class-as-value lowering hands this out; `mojo_type_of` answers it
 * for a struct instance. */
int64_t mojo_class_handle(int64_t tag);
void    mojo_type_add_base(int64_t cls, int64_t base);
void    mojo_type_set_meta(int64_t cls, int64_t meta);
void    mojo_type_add_bases_from_list(int64_t cls, MojoList *bases);
void    mojo_type_add_bases_word(int64_t cls, int64_t bases);
int     mojo_is_classobj(int64_t w);
int64_t mojo_rtobj_method_call(int64_t recv, char *name, int64_t n, int64_t a0, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5, int64_t a6);
int     mojo_isinstance_rtclass(int64_t obj, int64_t cls);
int     mojo_struct_isinst(int64_t obj, int64_t want);
int     mojo_isinstance_type(int64_t w);
/* `isinstance(obj, cls)` for a `cls` only the run knows; `obj` a tagged word.
 * 1 without a look at `cls` if a class before it in the tuple was `found`. */
int     mojo_isinstance_word(int64_t obj, int64_t cls, int found);
int     mojo_is_classword(int64_t w);
int     mojo_issubclass_rtclass(int64_t a, int64_t b);
int64_t mojo_type_of(int64_t w);
/* The builtin type HANDLE for a builtin kind name ("int", "str", "list",
 * "tuple", "dict", "set", "bytes", "float", "bool", "NoneType", "type",
 * "bytearray", "frozenset"),
 * 0 when there is no such kind. The word `type(x)` answers for a word of
 * builtin kind (see `mojo_type_of`); the codegen asks for a kind it knows
 * statically. A handle prints as CPython's `<class 'NAME'>` and compares
 * by identity -- one handle per kind. */
int64_t mojo_builtin_type_handle(char *name);
/* CPython's `<class 'NAME'>` text for a class word (builtin type handle, or
 * a class handle -- run-time or a static class's shared `mojo_class_handle`):
 * a fresh block the caller owns, NULL when the word is not a class. A bare
 * integer word is never a class word. */
char *mojo_type_word_repr(int64_t w);
int64_t mojo_classobj_tag(int64_t w);
void    mojo_classobj_setattr(int64_t cls, char *name, int64_t word);
void    mojo_type_fill_from_dict(int64_t cls, MojoDict *ns);
int     mojo_classobj_lookup(void *obj, char *attr, int64_t *out);
int64_t mojo_re_call(int64_t obj, char *name, MojoList *args, MojoDict *kw);
/* `_kw` variants: the key arrives as a raw machine WORD that is either a boxed
 * string pointer or an integer, and the same decision mojo_cstr_or_int_str
 * makes (mojo_boxed_is_str) is made here — but an integer is looked up directly,
 * with no decimal string built and nothing to release. Emitted by codegen for
 * dict operations whose key is an untracked int64_t. */
/* A CONTAINER used as a dict key needs a CONTENT key, not its address: a
 * tuple is the one container Python considers hashable, so `d[(p, mtime)]`
 * must find the entry a previous equal tuple stored. The returned string is
 * MALLOC'd and the caller OWNS it — it is NOT a `_int_str_block` pool block
 * and must not be released through `mojo_cstr_or_int_release`. Every `_kw`
 * entry point below copies or merely reads it, so free it with
 * `mojo_dict_key_free` once that one call returns. Raises for a dict / set
 * key, which Python refuses as unhashable. */
char       *mojo_dict_key_for(int64_t v);
void        mojo_dict_key_free(char *s);
int64_t     mojo_dict_get_int_kw(MojoDict *d, int64_t kw);
double      mojo_dict_get_double_kw(MojoDict *d, int64_t kw);
char       *mojo_dict_get_str_kw(MojoDict *d, int64_t kw);
void        mojo_dict_set_int_kw(MojoDict *d, int64_t kw, int64_t v);
void        mojo_dict_set_double_kw(MojoDict *d, int64_t kw, double v);
void        mojo_dict_set_str_kw(MojoDict *d, int64_t kw, char *v);
/* The bool / None / struct value kinds' twins. Their ABSENCE was not a
 * refusal: `_KW_DICT_FNS` in the codegen tests the function NAME, so a setter
 * with no twin fell through to the plain-char*-key arm and wrote the entry in
 * a different key DOMAIN from the `_kw` read that looks it up. */
void        mojo_dict_set_bool_kw(MojoDict *d, int64_t kw, int64_t v);
void        mojo_dict_set_none_kw(MojoDict *d, int64_t kw);
/* The `_kw` twin of `mojo_dict_set_word`: a BOX-HOLDING value (a mixed struct
 * field read, a mixed-kind local) stored under an integer/content key. The
 * slot's kind is the box's, so the `_kw` read finds the same value the
 * char*-key spelling stores. */
void        mojo_dict_set_word_kw(MojoDict *d, int64_t kw, int64_t w);
void        mojo_dict_set_struct_kw(MojoDict *d, int64_t kw, void *v);
void        mojo_dict_set_other_struct_kw(MojoDict *d, int64_t kw, void *v);
int         mojo_dict_contains_kw(MojoDict *d, int64_t kw);
int64_t     mojo_dict_pop_int_kw(MojoDict *d, int64_t kw, int64_t dflt);
char       *mojo_dict_pop_str_kw(MojoDict *d, int64_t kw, char *dflt);
double      mojo_dict_pop_double_kw(MojoDict *d, int64_t kw, double dflt);
/* The `_kw` twin of the raising boxed pop: the same three key kinds, with the
 * miss-raise (an integer key's miss raises `KeyError: <decimal>`, CPython's
 * own spelling for `{}.pop(5)`). */
int64_t     mojo_dict_pop_boxed_raise_kw(MojoDict *d, int64_t kw);
/* The `_kw` twins of the raising TYPED pop family: the raw slot word on a hit
 * (the typed convention -- no box), the same three key kinds, the miss
 * raising. */
int64_t     mojo_dict_pop_int_raise_kw(MojoDict *d, int64_t kw);
char       *mojo_dict_pop_str_raise_kw(MojoDict *d, int64_t kw);
double      mojo_dict_pop_double_raise_kw(MojoDict *d, int64_t kw);
/* The `_kw` twin of `mojo_dict_del_item`, with the same three key kinds every
 * other twin here dispatches on (see `_kw_kind`). */
void        mojo_dict_del_item_kw(MojoDict *d, int64_t kw);
int64_t     mojo_dict_setdefault_int_kw(MojoDict *d, int64_t kw, int64_t dflt);
char       *mojo_dict_setdefault_str_kw(MojoDict *d, int64_t kw, char *dflt);
int64_t     mojo_dict_setdefault_boxed_kw(MojoDict *d, int64_t kw, int64_t dflt);
int64_t     mojo_dict_setdefault_none_kw(MojoDict *d, int64_t kw);
double      mojo_dict_setdefault_double_kw(MojoDict *d, int64_t kw, double dflt);
int64_t     mojo_dict_setdefault_boxed_double_kw(MojoDict *d, int64_t kw, double dflt);
void        mojo_dict_set_double(MojoDict *d, char *key, double v);
void        mojo_dict_set_bytes_double(MojoDict *d, MojoBytes *key, double v);
void        mojo_dict_set_str(MojoDict *d, char *key, char *v);
/* A Python bool stored as a dict VALUE: same 0/1 int64_t as
 * mojo_dict_set_int, but tagged `_DictSlot.kind == 3` so the dict's repr can
 * still say True/False. Emitted by codegen wherever the stored expression is a
 * Python bool (see `is_python_bool_expr`). */
void        mojo_dict_set_bool(MojoDict *d, char *key, int v);
/* A Python `None` stored as a dict VALUE: also int64_t 0, also only separable
 * from the integer 0 by the per-slot tag, so it gets its own (`kind == 4`).
 * Emitted by codegen wherever the stored expression is a bare `None`; without
 * it every plain `0` in a dict printed as `None`, because the generic value
 * repr answers "None" for a zero word. */
void        mojo_dict_set_none(MojoDict *d, char *key);
/* Float-keyed variants: the key was a Python float (integral or not). The
 * hash/equality domain is unchanged (integral float -> int domain; non-integral
 * -> str domain as decimal), but the slot records keyfloat=1 so repr prints the
 * float spelling (2.0, 1.5) not the int/quoted-str spelling. */
void        mojo_dict_set_floatkey_int(MojoDict *d, char *key, int64_t v);
void        mojo_dict_set_floatkey_double(MojoDict *d, char *key, double v);
void        mojo_dict_set_floatkey_str(MojoDict *d, char *key, char *v);
void        mojo_dict_set_floatkey_bool(MojoDict *d, char *key, int v);
void        mojo_dict_set_floatkey_none(MojoDict *d, char *key);
void        mojo_dict_set_floatkey_word(MojoDict *d, char *key, int64_t w);
void        mojo_dict_set_floatkey_struct(MojoDict *d, char *key, void *obj);
void        mojo_dict_set_floatkey_other_struct_repr(MojoDict *d, char *key, void *obj, void *fn);
/* A BOX-HOLDING word stored as a dict VALUE (stage 5c): a mixed struct field
 * read (`c.s` beside `None`) or a mixed-kind local. The static C type is
 * `int64_t`, so the slot's kind has to come from the box itself — without it
 * `{'k': c.s}` stored the box's address and printed `{'k': 0}` for a field
 * holding `None`. `_dict_slot_boxed` is the inverse read, so `print(d)` and
 * `d['k']` agree with the value the field held. */
void        mojo_dict_set_word(MojoDict *d, char *key, int64_t w);
/* An `int | None` field read off a struct (see the definition in
 * fire_runtime.c for the word-model bound): kind 4 when the word is zero
 * (the field's annotation says the zero may be None), kind 0 otherwise. */
void        mojo_dict_set_opt_int(MojoDict *d, char *key, int64_t v);
void        mojo_dict_set_none_key(MojoDict *d, int64_t v);
void        mojo_dict_set_none_key_int(MojoDict *d, int64_t v);
void        mojo_dict_set_none_key_str(MojoDict *d, char *v);
void        mojo_dict_set_none_key_double(MojoDict *d, double v);
void        mojo_dict_set_none_key_bool(MojoDict *d, int v);
void        mojo_dict_set_none_key_none(MojoDict *d);
void        mojo_dict_set_none_key_struct(MojoDict *d, void *v);
/* The `None`-key store of a BOX-HOLDING value (`d[None] = c.s`), the same
 * by-kind store as `mojo_dict_set_word`. */
void        mojo_dict_set_none_key_word(MojoDict *d, int64_t w);
int64_t     mojo_dict_get_none_key_int(MojoDict *d);
char       *mojo_dict_get_none_key_str(MojoDict *d);
double      mojo_dict_get_none_key_double(MojoDict *d);
int64_t     mojo_dict_slot_kind_none(MojoDict *d);
char       *mojo_dict_repr_slot_none(MojoDict *d);
int64_t     mojo_dict_slot_boxed_none(MojoDict *d);
void        mojo_dict_set_bytes_none_key(MojoDict *d, MojoBytes *key, int64_t v);

/* A STRUCT stored as a dict VALUE: the boxed pointer, tagged `kind == 5` so
 * the dict's repr asks `mojo_dict_repr_val` instead of dispatching on a type
 * tag this value does not have. `mojo_dict_set_val_repr` records the function
 * that answers, and is called by the same store — one setter for the value,
 * one record for how to render it, both decided at the store site where the
 * type is still readable. */
void        mojo_dict_set_struct(MojoDict *d, char *key, void *obj);
/* A struct of a DIFFERENT type than the one `mojo_dict_set_val_repr` was given
 * (kind 6), so the walker sends this slot to the generic dispatch while the
 * kind-5 slots go to the recorded function. */
void        mojo_dict_set_other_struct(MojoDict *d, char *key, void *obj);
/* A struct of another type, with ITS OWN repr function recorded on the slot
 * (kind 6): the walker renders it through mojo_dict_repr_other_slot. */
void        mojo_dict_set_other_struct_repr(MojoDict *d, char *key, void *obj, void *fn);
char       *mojo_dict_repr_other_slot(MojoDict *d, int64_t i, int64_t v);
void        mojo_dict_set_bytes_other_struct_repr(MojoDict *d, MojoBytes *key, void *obj, void *fn);
void        mojo_dict_set_val_repr(MojoDict *d, void *fn);
char       *mojo_dict_repr_val(MojoDict *d, int64_t v);

int64_t     mojo_dict_get_int(MojoDict *d, char *key);
double      mojo_dict_get_double(MojoDict *d, char *key);
char *mojo_dict_get_str(MojoDict *d, char *key);
/* `d[k]`, not `.get(k)`: a bare subscript of an ABSENT key raises a real,
 * catchable KeyError (CPython's behaviour), where the getters above answer
 * their type's zero so `.get`/`setdefault`/`in` can test presence. One slot
 * lookup per read, like the getter; the value conversion is identical. */
int64_t     mojo_dict_subscript_int(MojoDict *d, char *key);
double      mojo_dict_subscript_double(MojoDict *d, char *key);
char *mojo_dict_subscript_str(MojoDict *d, char *key);
int64_t     mojo_dict_subscript_boxed(MojoDict *d, char *key);
char       *mojo_dict_adopt_key(MojoDict *d, char *key);
int64_t     mojo_globals_overflow_get_boxed(MojoDict *ov, char *name);
void        mojo_globals_overflow_merge(MojoDict *dst, MojoDict *ov);
int64_t     mojo_dict_get_int_or(MojoDict *d, char *key, int64_t dflt);
int64_t     mojo_dict_get_or_tagged(MojoDict *d, char *key, int64_t dflt);   /* d.get(key, dflt) on a mixed dict: the entry tagged by kind, or dflt (boxed by its kind) */   /* d.get(key, dflt) on an int-valued dict: the value, or dflt when absent (one lookup) */
int64_t     mojo_dict_subscript_tagged(MojoDict *d, char *key);   /* d[key] with every kind boxed, for an identity test against None */
int64_t     mojo_dict_subscript_bytes_boxed(MojoDict *d, MojoBytes *key);
double      mojo_dict_subscript_bytes_double(MojoDict *d, MojoBytes *key);
char       *mojo_dict_subscript_bytes_str(MojoDict *d, MojoBytes *key);
/* The `d[None]` twins of the three above (keykind 3); an absent entry raises
 * `KeyError: None`. */
int64_t     mojo_dict_subscript_none_boxed(MojoDict *d);
double      mojo_dict_subscript_none_double(MojoDict *d);
char       *mojo_dict_subscript_none_str(MojoDict *d);
/* The `_kw` twins of the four str-key subscripts: the key arrives as a raw
 * machine word (a boxed str pointer, an integer, or a container whose content
 * key must be probed), exactly like `mojo_dict_slot_boxed_kw`. */
int64_t     mojo_dict_subscript_int_kw(MojoDict *d, int64_t kw);
double      mojo_dict_subscript_double_kw(MojoDict *d, int64_t kw);
char       *mojo_dict_subscript_str_kw(MojoDict *d, int64_t kw);
int64_t     mojo_dict_subscript_boxed_kw(MojoDict *d, int64_t kw);
/* `d.get(k)` with no default: the stored value's own word on a hit, the
 * shared None box on a miss (see the C definition's comment). */
int64_t     mojo_dict_get_boxed(MojoDict *d, char *key);
int64_t     mojo_dict_get_boxed_bytes(MojoDict *d, MojoBytes *key);
int64_t     mojo_dict_get_boxed_none(MojoDict *d);
int64_t     mojo_dict_get_boxed_kw(MojoDict *d, int64_t kw);
int64_t     mojo_max_kinded(void *args, int kind);   /* max() of a list by the given element kind (0: the list's own) */
int64_t     mojo_min_kinded(void *args, int kind);
void        mojo_list_append_list_key(MojoList *keys, MojoList *v);   /* a tuple/list sort key, ordered elementwise */
int64_t     mojo_dict_get_int_or_kw(MojoDict *d, int64_t kw, int64_t dflt);   /* the word-key twin of mojo_dict_get_int_or */
int64_t     mojo_dict_get_or_tagged_kw(MojoDict *d, int64_t kw, int64_t dflt);   /* the word-key twin of mojo_dict_get_or_tagged */
int64_t mojo_dict_slot_kind(MojoDict *d, char *key);
char *mojo_dict_repr_slot(MojoDict *d, char *key);
char *mojo_dict_str_slot(MojoDict *d, char *key);
/* The `_kw` twins of the two slot readers and of `mojo_dict_subscript_tagged`
 * above: the key arrives as a raw machine word — the recorded key of a `d[k]`
 * slot read whose key was a word placeholder — and each runs `_kw_kind`'s
 * three-arm dispatch through the char* reader it twins (BUG-2026-032: the
 * char* spellings cast the word to a C string pointer and dereferenced it). */
char *mojo_dict_repr_slot_kw(MojoDict *d, int64_t kw);
char *mojo_dict_str_slot_kw(MojoDict *d, int64_t kw);
int64_t mojo_dict_subscript_tagged_kw(MojoDict *d, int64_t kw);
int64_t mojo_dict_slot_boxed(MojoDict *d, char *key);
int64_t mojo_dict_slot_boxed_kw(MojoDict *d, int64_t kw);
int64_t     mojo_dict_setdefault_int(MojoDict *d, char *key, int64_t dflt);
char       *mojo_dict_setdefault_str(MojoDict *d, char *key, char *dflt);
/* The UNKNOWN-value-domain setdefault: the hit answered by the slot's own
 * boxed kind (a stored None reads as None, a stored 0 does not), the miss
 * inserting `dflt` as the typed spelling does. See the C definition. */
int64_t     mojo_dict_setdefault_boxed(MojoDict *d, char *key, int64_t dflt);
/* No-arg / None-default setdefault: insert None when absent and answer the
 * slot's boxed word (a kind-4 None box on miss, the hit's own kind on hit). */
int64_t     mojo_dict_setdefault_none(MojoDict *d, char *key);
/* Double-default setdefault: insert a double when absent and answer it. */
double      mojo_dict_setdefault_double(MojoDict *d, char *key, double dflt);
/* Unknown-domain double-default setdefault: the hit answered boxed by the
 * slot's own kind, the miss inserting a double and answering its box. */
int64_t     mojo_dict_setdefault_boxed_double(MojoDict *d, char *key, double dflt);
MojoList   *mojo_dict_keys(MojoDict *d);
/* 1 when any key of `d` is not a str key (an int/bool/bytes/None/tuple key
 * domain slot), the `**`-spread key-kind validation the call binders emit
 * before binding anything. See fire_runtime.c. */
int         mojo_dict_has_non_str_key(MojoDict *d);
MojoList   *mojo_dict_values(MojoDict *d);
MojoList   *mojo_dict_items(MojoDict *d);
MojoList   *mojo_dict_items_int(MojoDict *d);
/* Remove and return the last-inserted (key, value) pair as a 2-element tuple.
 * Raises KeyError('popitem(): dictionary is empty') on an empty dict. */
MojoList   *mojo_dict_popitem(MojoDict *d);
void        mojo_dict_update(MojoDict *dst, MojoDict *src);
/* `d.pop(k[, default])` on a str-keyed dict. Three value domains off ONE
 * int64_t slot, and a MISS answers `dflt` rather than 0: only the int spelling
 * existed, so a str-valued dict popped its value as a raw pointer decimal and no
 * default could be expressed at all (bugs/
 * CODEGEN_dict_pop_default_ignored_on_a_miss.md,
 * bugs/CODEGEN_dict_value_accessor_guessed_from_the_default.md). The no-default
 * spelling passes the domain's own absent value (0 / NULL / 0.0). */
int64_t     mojo_dict_pop_int(MojoDict *d, char *key, int64_t dflt);
char       *mojo_dict_pop_str(MojoDict *d, char *key, char *dflt);
double      mojo_dict_pop_double(MojoDict *d, char *key, double dflt);
/* The two RUNTIME-KIND spellings of pop, for a dict whose value kind is only
 * known at run time (a MIXED dict) or whose default is in a different value
 * domain than the slot: `pop_tagged` answers the entry as a tagged word (every
 * kind but a plain int boxed by its own kind) or the caller-boxed default;
 * `pop_boxed` is the no-default spelling, the same boxed word
 * `mojo_dict_get_boxed` answers, and 0 on a miss. */
int64_t     mojo_dict_pop_tagged(MojoDict *d, char *key, int64_t dflt);
int64_t     mojo_dict_pop_boxed(MojoDict *d, char *key);
/* The None-key spellings of the pops above (`d.pop(None, ...)`): the same
 * five shapes probing the None key domain (keykind 3) instead of the str
 * domain, which a `None` key lowered to the int 0 would otherwise hit. */
int64_t     mojo_dict_pop_none_key_int(MojoDict *d, int64_t dflt);
char       *mojo_dict_pop_none_key_str(MojoDict *d, char *dflt);
double      mojo_dict_pop_none_key_double(MojoDict *d, double dflt);
int64_t     mojo_dict_pop_none_key_tagged(MojoDict *d, int64_t dflt);
int64_t     mojo_dict_pop_none_key_boxed(MojoDict *d);
/* `d.pop(key)` with NO default on a dict whose value domain is only known at
 * run time: the miss raises the real catchable KeyError (CPython's no-default
 * pop is an error, not the absent box -- `mojo_dict_pop_boxed` answers 0),
 * and the hit answers the slot's own boxed word, so a stored None reads as
 * None and a stored 0 does not. The three key domains, one family; see the C
 * definition's comment. */
int64_t     mojo_dict_pop_boxed_raise(MojoDict *d, char *key);
int64_t     mojo_dict_pop_bytes_boxed_raise(MojoDict *d, MojoBytes *key);
int64_t     mojo_dict_pop_none_key_boxed_raise(MojoDict *d);
/* `d.pop(key)` with NO default over the TYPED value domains: the miss raises
 * the real catchable KeyError (CPython's no-default pop is an error, not the
 * domain's absent value -- the defaulted spellings above answer their `dflt`,
 * which the codegen used to pad with the domain's own zero), and the hit
 * answers the SAME raw slot word the defaulted spelling answers, so nothing a
 * program that always hits sees changes. Three value domains over each of the
 * three key domains; a container- or struct-valued dict rides the `_int`
 * spelling. See the C definition's comment. */
int64_t     mojo_dict_pop_int_raise(MojoDict *d, char *key);
char       *mojo_dict_pop_str_raise(MojoDict *d, char *key);
double      mojo_dict_pop_double_raise(MojoDict *d, char *key);
int64_t     mojo_dict_pop_bytes_int_raise(MojoDict *d, MojoBytes *key);
char       *mojo_dict_pop_bytes_str_raise(MojoDict *d, MojoBytes *key);
double      mojo_dict_pop_bytes_double_raise(MojoDict *d, MojoBytes *key);
int64_t     mojo_dict_pop_none_key_int_raise(MojoDict *d);
char       *mojo_dict_pop_none_key_str_raise(MojoDict *d);
double      mojo_dict_pop_none_key_double_raise(MojoDict *d);
/* `del d[k]` is CPython's item deletion, not `pop`: an ABSENT key raises the
 * same catchable KeyError `mojo_dict_subscript_*` raises, and a frozen dict
 * raises the item-deletion TypeError. Lowering it to `mojo_dict_pop_int(...,
 * 0)` made a missing key a silent no-op, so a `except KeyError:` handler
 * never ran. */
void        mojo_dict_del_item(MojoDict *d, char *key);
void        mojo_dict_del_item_bytes(MojoDict *d, MojoBytes *key);
MojoDict   *mojo_dict_copy(MojoDict *d);
MojoDict   *mojo_dict_union(MojoDict *a, MojoDict *b);  /* a | b */
MojoDict   *mojo_dict_union_spread(MojoDict *a, MojoDict *b);  /* f(**a, **b) fold: a repeated key raises */
/* Store every (key, value) pair of `pairs` into an EXISTING dict — `d.update([(k,
 * v), ...])`. Each pair's key domain and value kind come from the pair's own
 * kinds row, so an int/bytes/None key and a str/double/bool/None value land in
 * the slot domain and kind their readers need. */
void        mojo_dict_update_pairs(MojoDict *dst, MojoList *pairs);
MojoDict   *mojo_dict_from_pairs(MojoList *pairs);  /* dict(list_of_pairs) */
/* `dst.update(x)` for an `x` whose kind is only known at run time: a mapping
 * copies its entries, any other iterable is walked as (key, value) pairs. */
void        mojo_dict_update_any(MojoDict *dst, int64_t src);
MojoList   *mojo_list_copy(MojoList *l);
int         mojo_list_all(MojoList *l);
int         mojo_list_any(MojoList *l);
/* The same four over a `bytes` object, whose iteration yields INTEGERS.
 * Without these every such call answered the codegen's constant stub. */
int         mojo_bytes_all(MojoBytes *b);
int         mojo_bytes_any(MojoBytes *b);
int64_t     mojo_bytes_sum(MojoBytes *b);
MojoList   *mojo_bytes_reversed_list(MojoBytes *b);
MojoList   *mojo_bytes_sorted_list(MojoBytes *b);
int         mojo_bytes_max(MojoBytes *b);
int         mojo_bytes_min(MojoBytes *b);
int64_t     mojo_list_pop(MojoList *l);
int64_t     mojo_list_pop_at(MojoList *l, int64_t idx);
/* `lst.pop(i)` on a list that describes its own slots: the popped value as
 * the tagged word its kind calls for (a None box stays None, a bool box stays
 * a bool), not the raw slot word. */
int64_t     mojo_list_pop_at_boxed(MojoList *l, int64_t idx);
/* `del lst[i]` — same removal as mojo_list_pop_at, but a different Python
 * operation with a different refusal on a tuple (see its definition). */
int64_t     mojo_list_delitem(MojoList *l, int64_t idx);
void        mojo_list_extend(MojoList *dst, MojoList *src);
/* `l.sort()` in place. `kind` is a MOJO_KIND_* byte for the elements (or for
 * the KEYS, when `keys` is given), or 0 to let the runtime decide from the
 * per-slot kinds and then its own discriminator. `keys` is the parallel key
 * list codegen built for a `key=` call, or NULL. A list with no order (mixed
 * or nested-container elements) is a TypeError here exactly as it is in
 * Python — never a silent no-op, which is what this used to be. */
void        mojo_list_sort(MojoList *l, int kind, int reverse, MojoList *keys);
void        mojo_list_reverse(MojoList *l);
void        mojo_list_clear(MojoList *l);
void        mojo_list_remove_str(MojoList *l, const char *v);
void        mojo_list_remove_int(MojoList *l, int64_t v);
void        mojo_list_remove_double(MojoList *l, double v);
void        mojo_list_remove_none(MojoList *l);
int64_t     mojo_list_index_str(MojoList *l, const char *v);
int64_t     mojo_list_index_int(MojoList *l, int64_t v);
int64_t     mojo_list_index_double(MojoList *l, double v);
int64_t     mojo_list_index_none(MojoList *l);
int64_t     MojoList_index(MojoList *l, int v);

/* Generic Python-object attribute accessor (used by GIMPLE codegen for
 * opaque int nodes) — real per-object dynamic-attribute storage, raises a
 * genuine, catchable AttributeError on a miss. See fire_runtime.c's own
 * doc comment above the definition and bugs/hard/CODEGEN_dynamic_
 * attribute_on_generic_object.md. */
int64_t     mojo_obj_getattr(void *obj, char *attr);
/* 3-arg `getattr(obj, name, default)` support. `_mojo_dispatch_getattr`'s
 * own fallback (mojo_obj_getattr) RAISES AttributeError on a miss, so the
 * caller's default could never be substituted. The compiled lowering of a
 * 3-arg getattr sets `_mojo_getattr_nothrow` around the dispatch call;
 * while it is non-zero mojo_obj_getattr clears `_mojo_getattr_missed`,
 * sets it to 1 and returns 0 on a miss instead of raising. The lowering
 * then selects `default` whenever `_mojo_getattr_missed` is set. Plain int
 * globals (not a wide sentinel constant) so the emitted __GIMPLE stays a
 * bare load/store. */
extern int  _mojo_getattr_nothrow;
extern int  _mojo_getattr_missed;
/* Raises a real AttributeError for attribute `attr` — same runtime call
 * sequence compiled `raise AttributeError(...)` itself lowers to, so a
 * compiled `except AttributeError:` genuinely catches this. Used by
 * mojo_obj_getattr on a miss; also usable directly by any other runtime
 * helper that needs to raise the same typed exception. */
void        mojo_raise_attribute_error(char *attr);
void        mojo_raise_file_not_found(char *path);
/* Raises a real, catchable KeyError for `key` — same mechanism as
 * mojo_raise_attribute_error above (typed via the class-name CRC32 tag),
 * used by runtime dict-keyed %-formatting (mojo_str_format_dict) on a
 * missing key, matching real Python's `"...%(k)s..." % {}` behavior. */
void        mojo_raise_key_error(char *key);
/* The same KeyError for a missing STR key, with the message repr-quoted as
 * CPython's `str(KeyError(k))` is (`'x'`, `"it's"`), and `e.args` the key
 * unquoted. Use this, not mojo_raise_key_error, whenever the key is a str.
 * An INT key goes through mojo_raise_key_error_int and the None key through
 * mojo_raise_key_error_none, so their args hold the int / None themselves. The
 * bare mojo_raise_key_error is for a key whose spelling the caller made and
 * whose type it cannot name (a struct's type name). */
void        mojo_raise_key_error_str(char *key);
void        mojo_raise_key_error_int(int64_t key);
void        mojo_raise_key_error_none(void);
void        mojo_raise_name_error(char *name);
/* Raises a real, catchable TypeError for calling something that is not
 * callable — the same mechanism as mojo_raise_attribute_error /
 * mojo_raise_key_error above (typed via the class-name CRC32 tag).
 * `detail` is the bare message (`str(e)`), e.g. "'str' object is not
 * callable" — the class name appears only in the uncaught form.
 * Used by the codegen for a call on a non-callable
 * attribute of a type whose attribute namespace it models as closed
 * (struct.Struct's `format`/`size`), which it previously answered with a
 * silent 0. */
void        mojo_raise_type_error(char *detail);
/* The leftover-key arm of a `**dict` spread call with no `**kwargs` slot:
 * raises `TypeError: <fname>() got an unexpected keyword argument '<key>'`
 * for the first key left in `left` (non-empty). See fire_runtime.c. */
void        mojo_raise_unexpected_keyword(char *fname, MojoDict *left);
/* Surplus positionals against a fixed-arity callee whose argument count is a
 * run-time fact (a `*args` container of unknown length spread into it):
 * raises `TypeError: <fname>() takes <expected> positional argument(s) but
 * <given> was/were given`, CPython's wording. See fire_runtime.c. */
void        mojo_raise_too_many_positional(char *fname, int64_t expected, int64_t given);
/* A `**dict` spread call that left required parameters unbound: raises
 * `TypeError: <fname>() missing N required <kind> argument(s): ...` naming
 * every entry of `required` (a MojoList of name strings) that `d` does not
 * carry, with CPython's joining. `kind` is "positional" or "keyword-only".
 * The caller tests presence first and calls only on a miss. See fire_runtime.c. */
void        mojo_raise_missing_required(char *fname, char *kind, MojoList *required, MojoDict *d);
/* Raises a real, catchable ValueError for `detail` — the same mechanism and
 * the same tag derivation (crc32("ValueError") & 0x7fffffff) as
 * mojo_raise_attribute_error / mojo_raise_key_error / mojo_raise_type_error
 * above, so a compiled `except ValueError:` catches it. Used where a Python
 * operation rejects its ARGUMENT rather than failing to find something
 * (mojo_bytes_partition's empty separator). */
void        mojo_raise_value_error(char *detail);
/* `OverflowError: <detail>` — the fourth member of the raise_value_error /
 * raise_type_error / ... family, same typed tag (crc32("OverflowError")), so a
 * compiled `except OverflowError:` catches it. Used by `int(float)` for an
 * infinity, and by the range materializer for a bound it cannot represent. */
void        mojo_raise_overflow_error(char *detail);
void        mojo_raise_unpack_error(int64_t expected, int64_t got, int mode);
void        mojo_frame_clear(int64_t w);
int64_t     mojo_frame_get_attr(int64_t w, int64_t id);
void        mojo_frame_set_attr(int64_t w, int64_t id, int64_t v);
void        mojo_frame_del_attr(int64_t w, int64_t id);
void        mojo_exc_value_set(int64_t w);
int64_t     mojo_exc_value_get(void);
void        mojo_frame_set_resuming(int64_t gen);
void        mojo_frame_bind_gen(void);
int64_t     mojo_frame_generator(int64_t w);
int64_t     mojo_frame_for_gen(int64_t gen, int64_t old_word, const char *name, const char *file, int64_t firstlineno, int64_t lineno);
int         mojo_coro_slice_peek(void *snap, const char **name, const char **file, int64_t *first, int64_t *line);
extern int64_t (*_mojo_gen_state_hook)(int64_t);
void        mojo_raise_index_error(char *detail);
/* The codec raisers behind str.encode(codec) / bytes.decode(codec): a
 * character or byte the codec cannot hold, and an unknown codec name. */
void        mojo_raise_unicode_encode_error(char *detail);
void        mojo_raise_unicode_decode_error(char *detail);
void        mojo_raise_lookup_error(char *detail);
/* Raises a real, catchable NotImplementedError for `detail` — the sixth typed
 * raiser, same mechanism and same tag derivation as the five above. */
void        mojo_raise_not_implemented(char *detail);
/* Raises a real, catchable ZeroDivisionError (bare detail "division by
 * zero") — the same mechanism and tag derivation as the raisers above. Reached
 * only through mojo_int_divisor below, which every integer `/`, `%` and `//`
 * lowering routes its divisor through. */
void        mojo_raise_zero_division(void);
/* The codegen's half of that decision, for the ONE case where a silent answer
 * is the wrong one: a call on a module this compile never compiled
 * (`import argparse` + `argparse.ArgumentParser(...)`). That used to answer
 * with the receiver unchanged, so every method on it echoed a module marker
 * back and the program computed with a parser that is not a parser until an
 * unrelated attribute read died naming an attribute of a class the program
 * never built. Raises at the CALL, which is where it becomes true and is
 * catchable. See mojo_module_not_compiled's own comment in fire_runtime.c. */
void        mojo_module_not_compiled(char *module, char *member);
/* Runtime %-style string formatting with a DYNAMIC (non-literal) template:
 *
 *   char *out = mojo_str_format_dict("usage: %(prog)s v%(ver)d", d, _mojo_repr_dict);
 *
 * `fmt` may mix literal text, '%%', and %(key)[flags][width][.prec]conv
 * specs; each spec's value is looked up in `vals` by key at RUNTIME and
 * formatted per the spec, using the slot's kind tag to interpret its
 * untagged int64 storage correctly (%s of an int value prints the decimal
 * number like real Python's str()-conversion, %d of a double truncates,
 * etc.). Missing keys raise a real catchable KeyError. Returns a heap
 * string. The compile-time counterpart (_lower_percent_format) only ever
 * fires when the template is a string LITERAL in the source; this covers
 * the real-world remainder — templates read from data/parameters
 * (`text % dict(prog=...)`, `readme % textvars`). */
/* `tmpl.format(*args, **kwargs)`: `args` / `kwargs` hold WORDS (an int, a
 * string pointer, or a value the caller already rendered to a string).
 * See the definition for the replacement-field subset. */
char       *mojo_str_format_words(char *tmpl, MojoList *args, MojoDict *kwargs);
/* `tmpl.format(*xs)`: append every element of `src` to `dst` as such a word
 * -- an int or a string slot as itself, any other kind rendered with str()
 * from its slot kind, which the list still knows. */
void        mojo_format_words_extend(MojoList *dst, MojoList *src);
/* The walker arguments are `void *`, not function-pointer types: the only
 * legal gimple spelling of a function pointer is a `void *` temp. */
char       *mojo_str_format_dict(char *fmt, MojoDict *vals, void *dict_str);
/* The BYTES twin of `mojo_str_format_dict` is declared after `MojoSet`
 * below (`mojo_bytes_format_dict`): its `set_str` walker parameter needs
 * the type, and this dict section precedes the set section. */
/* `dict_str` is how an UNKEYED spec renders the mapping. CPython's rule is
 * that a non-tuple right operand is consumed by ONE spec, so `'%s' % d` is
 * `str(d)` -- measured on CPython 3.14.7, which prints the dict and does NOT
 * raise (the TypeError is `'%s %s' % d`, "not enough arguments for format
 * string"). A dict's own repr is GENERATED per TU (`_mojo_repr_dict`, which
 * knows every slot's kind and the recorded `val_repr`), so the function
 * travels IN rather than being re-derived here: the same bargain
 * `MojoDict.val_repr` and `mojo_list_set_elem_repr` make, and the reason
 * there is still ONE implementation of "what a dict looks like". NULL is
 * tolerated and degrades to copying the spec through, which is what this
 * function did for every unkeyed spec before and what a caller in a TU with
 * no generated reflection block must get. */
void        mojo_unsupported_iter(const char *type_name);

/* Real `hash(x)` builtin -- see fire_runtime.c's docstring above their
 * definitions. mojo_hash_str for a statically-known string argument,
 * mojo_hash for the generic (statically-opaque-type) fallback. */
int64_t     mojo_hash_str(char *s);
int64_t     mojo_hash(int64_t val);

int         mojo_dict_contains(MojoDict *d, char *key);
int         mojo_dict_contains_none(MojoDict *d);
/* bytes-keyed access — its own key DOMAIN (see _DictSlot.keykind), so
 * `d[b'x']` and `d['x']` stay distinct entries. Keyed by content. */
void        mojo_dict_set_bytes_int(MojoDict *d, MojoBytes *key, int64_t v);
void        mojo_dict_set_bytes_str(MojoDict *d, MojoBytes *key, char *v);
/* The bytes-key twin of mojo_dict_set_bool. */
void        mojo_dict_set_bytes_bool(MojoDict *d, MojoBytes *key, int v);
/* ...and of mojo_dict_set_none. */
void        mojo_dict_set_bytes_none(MojoDict *d, MojoBytes *key);
/* ...and of mojo_dict_set_word: a box-holding value under a bytes key. */
void        mojo_dict_set_bytes_word(MojoDict *d, MojoBytes *key, int64_t w);
/* ...and of mojo_dict_set_struct: same `kind == 5`, same recorded repr. */
void        mojo_dict_set_bytes_struct(MojoDict *d, MojoBytes *key, void *obj);
void        mojo_dict_set_bytes_other_struct(MojoDict *d, MojoBytes *key, void *obj);
int64_t     mojo_dict_get_bytes_int(MojoDict *d, MojoBytes *key);
char       *mojo_dict_get_bytes_str(MojoDict *d, MojoBytes *key);
double      mojo_dict_get_bytes_double(MojoDict *d, MojoBytes *key);
int64_t     mojo_dict_slot_kind_bytes(MojoDict *d, MojoBytes *key);
char       *mojo_dict_repr_slot_bytes(MojoDict *d, MojoBytes *key);
int64_t     mojo_dict_slot_boxed_bytes(MojoDict *d, MojoBytes *key);
int         mojo_dict_contains_bytes(MojoDict *d, MojoBytes *key);
int64_t     mojo_dict_setdefault_bytes_int(MojoDict *d, MojoBytes *key, int64_t dflt);
int64_t     mojo_dict_pop_bytes_int(MojoDict *d, MojoBytes *key, int64_t dflt);
/* str/double siblings of pop_bytes_int — same domain, read back as their own
 * type, and a MISSING key answers the `dflt` the source wrote (the no-default
 * spelling passes 0 / NULL / 0.0, the absent-box convention mojo_dict_get_*
 * already uses; Python's KeyError is not modelled). */
char       *mojo_dict_pop_bytes_str(MojoDict *d, MojoBytes *key, char *dflt);
double      mojo_dict_pop_bytes_double(MojoDict *d, MojoBytes *key, double dflt);
void        mojo_dict_print(MojoDict *d);
int64_t     mojo_dict_len(MojoDict *d);
/* Call a function value with a packed `MojoList *` of positional arguments and a
 * `MojoDict *` of keywords (either may be NULL); see the definition. */
int64_t   mojo_dyn_call(int64_t fn, MojoList *args, MojoDict *kw);
MojoList *mojo_args_extend_word(MojoList *dst, int64_t src);
MojoDict *mojo_kwargs_merge_word(MojoDict *dst, int64_t src);
void        mojo_args_box_double_slots(MojoList *args, MojoDict *kw);   /* double slots -> box words, for a callee whose params are all untyped words (`_word_params`) */
void        mojo_fnval_word_params_register(void *fn);   /* record that a function value's params are all untyped words, so `mojo_dyn_call` boxes its doubles; called by each lifted word-parameter lambda's constructor */

/* Dict iterator — advance, then read key/value via accessor calls.
 * Walks in insertion order (via `order`, from mojo_dict_order_indices()),
 * matching Python's own dict iteration guarantee — NOT raw hash-slot order.
 * `pos` indexes into `order`, not directly into dict->slots. */
typedef struct {
    MojoDict *dict;
    int64_t   pos;      /* index into `order` (-1 = not yet started) */
    int64_t  *order;    /* insertion-order slot indices; NULL if dict empty */
} MojoDictIter;
MojoDictIter  *mojo_dict_iter_new(MojoDict *d);
int            mojo_dict_iter_next(MojoDictIter *it);     /* 1=has entry, 0=done */
char *mojo_dict_iter_key(MojoDictIter *it);
int64_t mojo_dict_iter_key_kind(MojoDictIter *it);
/* The LIST a starless or starred loop TARGET unpacks the current key into: the
 * owned tuple of a tuple key, a FRESH list of the byte ints of a bytes key
 * (`mojo_bytes_unpack_list`), or NULL for every other domain (a str key unpacks
 * into characters on the text path; int/bool/None is a TypeError). A tuple key
 * is filed under the str domain (its `T1...` content key is what `keykind`
 * reports), so this accessor, not the kind, tells a tuple-unpacking target that
 * the item is the tuple. Borrowed for a tuple (the slot owns it); fresh for bytes.
 * Never the MojoBytes itself: a bytes header read as a MojoList is a silent
 * wrong value. */
MojoList *mojo_dict_iter_unpack_list(MojoDictIter *it);
char *mojo_dict_slot_key(MojoDict *d, int64_t i);
/* The key OBJECT of slot `i`, as its repr() — the runtime half of the emitted
 * dict walker, so the emitted C, `.keys()`, `.items()` and the runtime's own
 * pair walker cannot disagree about whether a key is a bool, a bytes value, an
 * integer or text. Always an owned heap string. See its definition. */
char *mojo_dict_slot_key_repr(MojoDict *d, int64_t i);
/* The double twin of that one: the emitted dict repr walks slots by index and
 * a double slot's bits are a pointer-shaped word, so reading one back as an
 * int64_t and handing it to the generic element reader SIGSEGV'd. See
 * mojo_dict_slot_double's own comment in fire_runtime.c. */
double mojo_dict_slot_double(MojoDict *d, int64_t i);
/* The one implementation of "what a dict slot's VALUE looks like", from the
 * (word, kind) pair the store recorded — REPR semantics, always an owned heap
 * string. NULL for the two struct kinds (whose rendering is a property of the
 * dict's `val_repr`, not of the word) and for a kind-0 slot holding a non-zero
 * word, which the caller's generic reader already handles. Consumers: the
 * emitted `_mojo_repr_dict`, `mojo_dict_items`' per-pair value repr, and this
 * file's `_mojo_repr_pairlist`; they all went their own way before, which is
 * why `.items()` of a zero read back as `None` and of a float SIGSEGV'd. */
char *mojo_dict_slot_repr(int64_t v, int64_t kind);
int64_t mojo_dict_iter_key_int(MojoDictIter *it);
int64_t        mojo_dict_iter_val_int(MojoDictIter *it);
double         mojo_dict_iter_val_double(MojoDictIter *it);
char *mojo_dict_iter_val_str(MojoDictIter *it);
void           mojo_dict_iter_free(MojoDictIter *it);

/* ── Set ──────────────────────────────────────────────────────────────────
 * Hash set over int64_t or string values.                                 */
/* 24 B per slot: `tag` and the insertion `seq` sit together as two 4-byte
 * fields, then the two value words. The seq counts a set's DISTINCT
 * elements: 2^31 of them in ONE set would need a >= 96 GB slot table (the
 * table doubles at half full), so the machine runs out of memory long before
 * the counter can wrap, and every set that can exist keeps its exact
 * insertion order. `val_i` and `val_s` are NOT a union despite the tag
 * split: a tag-0 slot holding a TUPLE keeps its content key in `val_s`
 * BESIDE the word in `val_i` (see _set_word_key in the .c), so both are
 * live at once for that one shape, and iteration, repr and the set
 * operations read the word back. */
typedef struct {
    int     tag;   /* -1 = empty, 0 = int, 1 = str, 2 = bytes, 3 = None,
                    * 4 = struct value (val_i is its _SetStructElem *) */
    int32_t seq;   /* insertion order; see mojo_set_order_indices */
    int64_t val_i;
    char   *val_s;
} _SetSlot;

/* As MojoDict: the first table is inside the struct (`slots == inl` until the
 * first growth), so a small set allocates no table. */
#define MOJO_SET_INLINE 8
typedef struct {
    _SetSlot *slots;
    int64_t   used;
    int64_t   cap;
    int64_t   next_seq;
    _SetSlot  inl[MOJO_SET_INLINE];
} MojoSet;

/* The BYTES twin of `mojo_str_format_dict`: `b"%(x)s..." % {b"x": b"a"}`.
 * The template is length-aware (`MojoBytes *`, embedded NULs included), keys
 * are looked up in the BYTES key domain (`b'x'` and `'x'` stay distinct, as
 * CPython's `KeyError: b'x'` requires), `%s`/`%b` splice a bytes-like value
 * raw by length, `%c` is the single-raw-byte conversion of
 * `mojo_percent_c_bytes{,_word}`, and every other conversion renders ASCII
 * then wraps. The result is a fresh `MojoBytes *` -- returning the str
 * formatter's `char *` here was the garbage bug
 * (CODEGEN_bytes_percent_dict_template_garbage): every bytes consumer
 * reinterpreted the char* as a MojoBytes header. `dict_str`/`list_str`/
 * `set_str` are the generated per-TU repr walkers, for `%r`/`%a` of a
 * container value and for an unkeyed `%r` of the mapping itself; any of
 * them may be NULL, degrading that render to the lenient copy-through the
 * str formatter has always had. Both formatters share one parsing/rendering
 * core in fire_runtime.c (`_dict_format_core`), parameterised by mode.
 * Declared here, after `MojoSet`, because the `set_str` parameter needs
 * the type and the dict section above precedes the set section. */
MojoBytes  *mojo_bytes_format_dict(MojoBytes *fmt, MojoDict *vals,
                                    void *dict_str, void *list_str,
                                    void *set_str);
MojoSet *mojo_set_new(void);
/* The shared instance of a parameter's MUTABLE default (`def f(x=[], ...)`):
 * one per function+parameter, created on first use — see its definition for
 * why a per-call container is the wrong answer. `slot` points at the callee's
 * own function-scope static; `kind` is 0 list, 1 dict, 2 set. */
void *mojo_default_container(int64_t *slot, int64_t kind);
void     mojo_set_free(MojoSet *s);
/* mojo_set_init/mojo_set_destroy: see mojo_list_init/mojo_list_destroy's
 * comment above (same Phase 6 rationale, same shape). */
void     mojo_set_init(MojoSet *s);
void     mojo_set_destroy(MojoSet *s);
void     mojo_set_clear(MojoSet *s);

void     mojo_set_add_int(MojoSet *s, int64_t v);
void     mojo_set_add_str(MojoSet *s, char *v);

int      mojo_set_contains_int(MojoSet *s, int64_t v);
int      mojo_set_contains_str(MojoSet *s, char *v);
void     mojo_set_add_bytes(MojoSet *s, MojoBytes *b);
void     mojo_set_add_none(MojoSet *s);
int      mojo_set_contains_none(MojoSet *s);
void     mojo_set_discard_none(MojoSet *s);
int      mojo_set_contains_bytes(MojoSet *s, MojoBytes *b);
MojoBytes *mojo_set_val_bytes(MojoSet *s, int64_t idx);
int64_t  mojo_set_len(MojoSet *s);
MojoSet *mojo_set_union(MojoSet *a, MojoSet *b);
MojoSet *mojo_set_intersection(MojoSet *a, MojoSet *b);
MojoSet *mojo_set_difference(MojoSet *a, MojoSet *b);
/* The set methods whose argument is ANY iterable (`a.union([10, 1])`,
 * `a.issubset(xs)`): the argument is materialized into a set and the operator
 * form above applied; see the definitions. */
MojoSet *mojo_set_from_iterable(int64_t v);
MojoSet *mojo_set_union_iter(MojoSet *a, int64_t v);
MojoSet *mojo_set_intersection_iter(MojoSet *a, int64_t v);
MojoSet *mojo_set_difference_iter(MojoSet *a, int64_t v);
int      mojo_set_is_subset_iter(MojoSet *a, int64_t v);
int      mojo_set_is_superset_iter(MojoSet *a, int64_t v);
int      mojo_set_is_disjoint_iter(MojoSet *a, int64_t v);
MojoSet *mojo_set_copy(MojoSet *s);
void     mojo_set_update(MojoSet *dst, MojoSet *src);
void     mojo_set_discard_int(MojoSet *s, int64_t v);
void     mojo_set_discard_str(MojoSet *s, char *v);
/* `set.remove(x)`: discard when present, CPython's KeyError when absent
 * (discard's documented difference). The codegen had no `remove` lowering and
 * silently dropped the call. */
void     mojo_set_remove_int(MojoSet *s, int64_t v);
void     mojo_set_remove_str(MojoSet *s, char *v);
void     mojo_set_remove_none(MojoSet *s);
void     mojo_set_remove_word(MojoSet *s, int64_t w);
/* A WORD of unknown kind (an `int64_t` the codegen could not type: a
 * value read out of a heterogeneous dict, an untyped loop variable). A
 * word that is soundly a string (`mojo_boxed_is_str`) is the string's own
 * element; anything else is the int element. See the definitions. */
void     mojo_set_add_word(MojoSet *s, int64_t w);
void     mojo_set_add_strword(MojoSet *s, int64_t w);
int      mojo_set_contains_word(MojoSet *s, int64_t w);
void     mojo_set_discard_word(MojoSet *s, int64_t w);

/* ── Struct-valued elements (set tag 4) ────────────────────────────────────
 * A user struct is a set element by VALUE: two instances are the same member
 * when the struct's own `__hash__` values agree and its own `__eq__` says
 * so. The codegen supplies both — `_mojo_struct_eq_<S>` is a typed wrapper
 * around the concrete `__eq__` symbol, `hash` is that struct's own
 * `__hash__` result, and `repr` its element-repr shim (NULL for a struct
 * that gets none). `type` is the struct's NAME and is the element's domain:
 * a probe only ever calls `eq` across slots of the same type, so one type's
 * comparator can never read another type's layout.
 *
 * The eq/repr parameters are `void *` for the same reason
 * `mojo_list_set_elem_repr`'s is: the only legal spelling of a function
 * pointer in this codegen's generated C is the `_funcptr_<name>` static,
 * which is a `void *`. */
void     mojo_set_add_struct(MojoSet *s, void *ptr, int64_t hash,
                             char *type, void *eq, void *repr);
int      mojo_set_contains_struct(MojoSet *s, void *ptr, int64_t hash,
                                  char *type, void *eq);
void     mojo_set_discard_struct(MojoSet *s, void *ptr, int64_t hash,
                                 char *type, void *eq);
void     mojo_set_remove_struct(MojoSet *s, void *ptr, int64_t hash,
                                char *type, void *eq, void *repr);
/* The fresh spelling of the struct element in slot `idx` (`{Tok(...)}` via the
 * element-repr shim, or `<Tok object>` when the struct got no shim). ONE
 * implementation, read by the emitted `_mojo_repr_set`, the boxed-set arm and
 * `mojo_set_print`, so a set of struct values never prints an address. */
char    *mojo_set_struct_slot_repr(MojoSet *s, int64_t idx);

int64_t *mojo_set_order_indices(MojoSet *s);

/* Set iterator. Walks in INSERTION order (mojo_set_order_indices), exactly
 * as MojoDictIter already does, NOT in slot/hash order.
 *
 * This is a determinism requirement, not a nicety. An int slot's hash is
 * derived from the value itself, and the self-hosted compiler routinely
 * stores boxed `char *` STRINGS through the int view (`mojo_set_add_int`
 * on a boxed name) — so those slots hash by heap ADDRESS. Addresses move
 * per run under ASLR, so hash-order iteration made the compiler emit
 * DIFFERENT output for identical input on consecutive runs. Insertion
 * order depends only on the program's own execution, so it is stable. */
typedef struct {
    MojoSet *set;
    int64_t  pos;   /* index into `order` */
    int64_t  n;     /* number of live entries */
    int64_t *order; /* slot indices, insertion-ordered */
} MojoSetIter;
MojoSetIter *mojo_set_iter_new(MojoSet *s);
int          mojo_set_iter_next(MojoSetIter *it);      /* 1=has entry, 0=done */
int64_t      mojo_set_iter_pos(MojoSetIter *it);       /* backing slot idx, or -1 */
int64_t      mojo_set_iter_val_int(MojoSetIter *it);
char *mojo_set_iter_val_str(MojoSetIter *it);
int64_t      mojo_set_iter_val_boxed(MojoSetIter *it);
void         mojo_set_iter_free(MojoSetIter *it);

void     mojo_set_print(MojoSet *s);

/* ── Value equality ─────────────────────────────────────────────────────────
 * `a == b` / `a != b` between two VALUES, as Python defines it — not as C
 * does, where comparing two `MojoList *` is a pointer comparison that answers
 * True only for one object compared with itself. Every convergence test the
 * compiler's own source writes over containers is `while nxt != proven:` with
 * `nxt` and `proven` two separate allocations, so the pointer comparison
 * never fired and the loop never ended
 * (bugs/CODEGEN_container_eq_is_pointer_identity.md). See fire_runtime.c's
 * "`==` / `!=` between values" block for the whole story.
 *
 * `elem` is the element code the CODEGEN knows statically for the container
 * it built — MOJO_EQ_UNKNOWN asks the container's own per-slot kinds instead,
 * which is the only evidence available for an operand erased to int64_t. It is
 * PER SIDE (`ea`, `eb`) because `[1.0] == [1]` is a legitimate program and one
 * code cannot describe both halves of it.
 * Declared here, after all three container types, because unlike every other
 * comparison primitive these three need all of them. */
#define MOJO_EQ_UNKNOWN 0
#define MOJO_EQ_INT     1
#define MOJO_EQ_DOUBLE  2
#define MOJO_EQ_STR     3
#define MOJO_EQ_BYTES   4
#define MOJO_EQ_GENERIC 5
int mojo_list_eq(MojoList *a, MojoList *b, int ea, int eb);
int mojo_dict_eq(MojoDict *a, MojoDict *b, int va, int vb);
int mojo_set_eq(MojoSet *a, MojoSet *b, int ea, int eb);
/* `a == b` for two operands whose static types the codegen could not BOTH
 * resolve — the shape a container handed to an unannotated parameter takes.
 * `elem` describes the side the codegen knew and is applied to both. */
int mojo_value_eq(int64_t a, int64_t b, int elem);

/* ── the ORDERING comparisons, the same story one level up ────────────────
 * `a < b` between two containers used to lower to the same raw POINTER
 * comparison `==` did, so the answer was decided by heap addresses. Unlike
 * `==` this is answerable: CPython orders lists (lexicographic, shorter prefix
 * first) and sets (proper subset). A dict has NO ordering — `{'a':1} < {'b':2}`
 * is a genuine TypeError on 3.14 too — so the dict arm raises instead of
 * inventing an answer, as does any pair of different kinds.
 *
 * The three `mojo_*_cmp` functions return a three-way answer, not a boolean,
 * because the four operators are four folds of ONE comparison and re-deriving
 * the comparison per operator is how the `==` family ended up with several
 * near-identical implementations. `mojo_value_cmp` is mojo_value_eq's
 * ordering twin for the erased-handle shape.
 *
 * UNORDERABLE is not "equal": it is "these have no ordering". For a LIST it is
 * a TypeError, raised at the point it is produced so a comparison CPython
 * refuses does not silently become a False; for a SET it is an ordinary False
 * for all four operators, because a set ordering test is a subset question and
 * "neither is a subset of the other" is a real answer to it.
 *
 * `op` is the operator (MOJO_CMP_OP_*) because the three-way result and the
 * operator are both needed below: the result to fold, and the SPELLING for the
 * TypeError text, which must say the operator the source wrote. It is threaded
 * down rather than reconstructed at each raise so a nested container keeps
 * naming the outermost operator. */
#define MOJO_CMP_UNORDERABLE 2
#define MOJO_CMP_OP_LT 0
#define MOJO_CMP_OP_LE 1
#define MOJO_CMP_OP_GT 2
#define MOJO_CMP_OP_GE 3
int mojo_list_cmp(MojoList *a, MojoList *b, int ea, int eb, int op);
int mojo_set_cmp(MojoSet *a, MojoSet *b, int ea, int eb, int op);
int mojo_value_cmp(int64_t a, int64_t b, int elem, int op);
int mojo_cmp_fold(int c, int op);
/* `mojo_dict_order` was the shape a sibling implementation of this same fix
 * reached for -- a runtime entry point per kind that raises -- and it is
 * deliberately NOT here: the codegen decides the dict refusal at COMPILE time
 * (`_ord_pair_is_refused`, which knows both operands' kinds), so a per-kind
 * raising entry point would be reachable only on the erased route, where the
 * registry cannot say "dict" anyway and `mojo_value_cmp` refuses on the same
 * MOJO_CMP_UNORDERABLE. One refusal, not two.
 */

/* ── Python integration ─────────────────────────────────────────────────*/
void mojo_print(char *str);
void mojo_print_stderr(char *str);
char *mojo_input(char *prompt);

/* `logging`, as a diagnostics shim only (no handlers/records/hierarchy):
 * `getLogger` answers one shared handle, one process-wide level (WARNING by
 * default), `debug`/`info` below it are dropped, `warning` and above go to
 * stderr as `<LEVEL>: <message>`. See the block comment at the definition. */
int64_t mojo_logging_get_logger(char *name);
void    mojo_logging_set_level(int64_t logger, int64_t level);
int64_t mojo_logging_get_level(int64_t logger);
void    mojo_logging_add_handler(int64_t logger, int64_t handler);
void    mojo_logging_remove_handler(int64_t logger, int64_t handler);
void    mojo_logging_emit(int64_t logger, int64_t level, char *msg);

/* Python built-in functions for C strings */
/* Both take the handle at FULL width — a 32-bit `obj` silently truncated
 * every heap pointer past 4 GB and made isinstance(x, list/dict) answer NO
 * for real containers once the self-hosted compile grew past that. See the
 * definition in fire_runtime.c. */
int mojo_isinstance(int64_t obj, int type_id);
int mojo_isinstance_p(int64_t obj, int type_id);
/* Is this word an instance of a class THIS PROGRAM allocated (a codegen
   struct pointer)? The registry's own answer, used where codegen has only a
   bare slot word and must know whether the value's own protocol applies —
   e.g. `len(x)` over a heterogeneous list of class instances. */
int mojo_is_struct_instance(int64_t v);
int64_t mojo_read_type_tag(int64_t addr);
int64_t mojo_read_type_tag_safe(int64_t addr);
char *mojo_str(void *obj);  /* Flexible signature for both int and char* */
/* The compiled generator/coroutine body's untyped-word renderer: int 0 is
 * "0" (mojo_str answers NULL with "None"), a pointer word is its string. */
char *mojo_str_word(void *obj);
char *mojo_repr_int(int64_t obj);
char *mojo_repr_str(char *s);
char *mojo_repr_str_or_none(char *s);
/* str() of a statically `char *` value that may be None: NULL is "None",
 * anything else is the string itself (borrowed, as the identity fold it
 * replaces). See fire_runtime.c. */
char *mojo_cstr_str_or_none(char *s);
/* CPython `ascii()` of an already-repr()-rendered string: non-ASCII code
   points escaped, ASCII bytes copied through. See fire_runtime.c. */
char *mojo_ascii_escape(char *s);
char *mojo_repr_obj(int64_t addr);
char *mojo_repr_from_method(void *method, void *obj);
/* A `String` used as a `Writer`: a writer word backed by memory, and the text
 * written to it (which closes it). */
int64_t mojo_strwriter_open(void);
char *mojo_strwriter_close(int64_t writer);
void mojo_write_sequence_to(int64_t writer, void *element_fn, char *start,
                            char *end, char *sep);
void mojo_fmt_str_int(char *tname, int64_t v, int64_t writer);
void mojo_fmt_repr_int(char *tname, int64_t v, int64_t writer);
void mojo_fmt_str_float(char *tname, int64_t v, int64_t writer);
void mojo_fmt_repr_float(char *tname, int64_t v, int64_t writer);
char *mojo_repr_float32(float f);
char *mojo_str_from_uint(uint64_t v);
void mojo_fmt_str_float32(char *tname, int64_t v, int64_t writer);
void mojo_fmt_repr_float32(char *tname, int64_t v, int64_t writer);
void mojo_fmt_str_uint(char *tname, int64_t v, int64_t writer);
void mojo_fmt_repr_uint(char *tname, int64_t v, int64_t writer);
void mojo_fmt_str_bool(char *tname, int64_t v, int64_t writer);
void mojo_fmt_str_str(char *tname, int64_t v, int64_t writer);
void mojo_fmt_repr_str(char *tname, int64_t v, int64_t writer);
void mojo_fmt_unsupported(char *tname, int64_t v, int64_t writer);
char *mojo_repr_float(double v);
char *mojo_repr_list_doubles(MojoList *l);
char *mojo_repr_list_ints(MojoList *l);
char *mojo_repr_list_bools(MojoList *l);
char *mojo_repr_list_bytes(MojoList *l);
/* A list whose per-slot kinds are known but NOT uniform — a `struct.unpack`
   result for a format mixing int/float/bytes fields. `kinds` is one byte per
   slot: 'i' int, 'd' double, 's' bytes (see mojo_repr_list_kinds). */
char *mojo_repr_list_kinds(MojoList *l, const char *kinds);
/* THE renderer for "a slot of kind `kind` holds the word `v` — what
   does that look like?". One function for every caller that has a kind byte and
   a raw slot, because there were three copies of the answer and they had
   already drifted: `mojo_repr_list_kinds`' own kind switch, the generated
   `_mojo_repr_pair` walker, and the generated `_mojo_repr_dict` value chain.
   Each is now a call, so a seventh value kind is one arm here instead of three.
 *
   `kind` is a MOJO_KIND_* byte. Returns NULL for `kind` values this function
   does not own — MOJO_KIND_INT and anything unrecognised — and
   the caller keeps whatever it did for an int: that is NOT a shrug, it is the
   documented division of labour. A raw int64_t slot can hold a boxed pointer
   (a container, a tagged struct), and telling those apart needs the generated
   dispatch (`_mojo_generic_elem_repr` / `mojo_list_repr_elem`), which lives in
   the generated TU and cannot be called from here.
 *
 * OWNERS its return on every arm, including the two that could be literals
 * (`None`, `True`/`False`): one ownership rule is worth more than two saved
 * allocations on a debug print, and it is why the callers can `free` without
 * having to ask which arm they came from. */
char *mojo_repr_slot_kind(char kind, int64_t v);
/* The MOJO_KIND_* byte for one `_DictSlot.kind`, or 0 when that value kind is
   not one this renderer owns (a plain int, or either struct kind — the
   latter because "how to render it" is the dict's recorded `val_repr`, not the
   slot's kind). The two tag vocabularies exist because they answer different
   questions, `_DictSlot.kind` being "which setter ran" and the alphabet being
   "what is in the word"; this is the one place the two meet. */
char mojo_dict_kind_byte(int64_t dict_kind);
/* Lists of 2-element PAIR lists (enumerate/zip): `[(0, 7), (1, 8)]`. The
   second slot's type is fixed at codegen time, hence one wrapper per
   kind — the raw slot cannot tell an int from a double. */
char *mojo_repr_list_intlists(MojoList *l);
char *mojo_repr_list_pairs(MojoList *l);
char *mojo_repr_list_pairs_s(MojoList *l);
char *mojo_repr_list_pairs_d(MojoList *l);
char *mojo_repr_list_pairs_b(MojoList *l);
/* A list whose elements are inner lists/tuples sharing ONE per-slot kind
   pattern — `[(1.5, 2)]`, `[('a', 0, 1) for i in range(2)]`. `kinds` is that
   pattern, one byte per INNER slot, same alphabet as `mojo_repr_list_kinds`. */
char *mojo_repr_list_slotkinds(MojoList *l, const char *kinds);
char *mojo_bool_to_str(int b);
/* RESTORED, and it has a caller that `nm` on fire_runtime.o cannot see.
 *
 * This was removed as a dead stub whose body is `return 0`.  The
 * zero-caller measurement was taken against the runtime OBJECT, and the
 * caller is not in the runtime at all: gimple_codegen._RUNTIME_FUNCS maps the
 * Mojo builtin `type` to this C function, so any generated C for a module
 * that calls `type(...)` emits a reference to it.  Removing the declaration
 * therefore broke the self-hosted compile of the compiler's own closure:
 *
 *   myinterpreter.py:1750:44: error: 'mojo_type' undeclared here
 *       (not in a function); did you mean '_mojo_type'?
 *
 * "not in a function" is the tell -- the reference is in a DECLARATION, at
 * file scope, not a call, so it is a prototype the imported-symbol extern
 * block emits for a builtin it resolved to this name.
 *
 * The prototype is now `int mojo_type(int obj)` rather than the old variadic
 * form.  An ellipsis with no named parameter before it is a hard error in
 * clang (not a warning), which is what stopped the runtime compiling for the
 * x86-64 dylib.  `int obj` is this header's own convention for "any boxed
 * object" -- see mojo_hasattr and mojo_getattr immediately below -- and it is
 * a real prototype both compilers accept. */
int mojo_type(int obj);
int mojo_hasattr(int obj, char *attr);
int mojo_word_container_hasattr(int64_t w, char *attr);
int mojo_getattr(int obj, char *attr);
/* Real per-object dynamic-attribute storage (see mojo_obj_getattr's own
 * doc comment in fire_runtime.c) — no longer a no-op. */
void mojo_setattr(void *obj, char *attr, int64_t val);
void mojo_delattr(void *obj, char *attr);
/* Function-value attributes: the codegen NOTES every function value it
 * materializes as a word (`mojo_func_note`), which is what lets this runtime
 * tell a function word from any other pointer; `mojo_obj_getattr` then answers
 * CPython's defaults for an attribute-less function (`__doc__`/`__module__`
 * None, `__name__`/`__qualname__` the noted name, `__dict__` an empty dict)
 * and `mojo_setattr`'s existing per-word table carries anything set on it
 * (`functools.wraps`'s `wrapper.__name__ = f.__name__`). */
void        mojo_func_note(int64_t fn, char *name);
int         mojo_func_is_value(int64_t fn);
char       *mojo_func_value_name(int64_t fn);
char *mojo_str_cat(char *a, char *b);
/* `mojo_str_cat` with `a` (which the caller owns) released. Declared here
 * rather than kept file-local because the repr walkers the CODEGEN emits into
 * every generated program are the same N-cat chain and were leaking the same
 * N-1 buffers per printed container; see mojo_str_cat_free's own comment in
 * fire_runtime.c. `b` is untouched, so a shared static on the right is safe. */
char *mojo_str_cat_free(char *a, char *b);
/* A malloc'd copy of `s` the caller owns and may free (NULL reads as ""). See
 * mojo_str_own's comment in fire_runtime.c: the owned-string-accumulator
 * lowering's declaration uses it so the first value is never a static literal. */
char *mojo_str_own(char *s);
char *mojo_str_from_int(int64_t v);
/* The text of a function-value word: `<function NAME at 0x...>`, or CPython's
 * `<class 'NAME'>` when the word is a builtin type handle (`print(int)`).
 * See mojo_func_value_repr's own comment in fire_runtime.c. */
char *mojo_func_value_repr(void *fp, const char *fname);
/* str(float) for a float dict key — see mojo_str_from_double's own comment in
 * fire_runtime.c for why the key has to be materialized as text at all. */
char *mojo_str_from_double(double v);
char *mojo_double_key_str(double v);   /* an integral float keys as its int */
MojoList *mojo_divmod(int64_t a, int64_t b);
int64_t mojo_ipow(int64_t base, int64_t exp);
int64_t mojo_pow_word(int64_t a, int64_t b);        /* a ** b for words that may hold a float */
int64_t mojo_abs_word(int64_t v);                   /* abs(x) for such a word */
int64_t mojo_round_word(int64_t v);                 /* round(x) for such a word: an int */
int64_t mojo_round_ndigits_word(int64_t v, int64_t nd);   /* round(x, nd): the kind of x */
int64_t mojo_pow_mod(int64_t base, int64_t exp, int64_t mod);
char *mojo_hex(int64_t v);
char *mojo_oct(int64_t v);
char *mojo_bin(int64_t v);
char *mojo_int_literal_decimal(char *raw);
char *mojo_path_join(char *base, char *name);
char *mojo_cstr_repeat(char *s, int64_t n);

/* Additional Python builtins */
int64_t mojo_len(int obj);
int64_t mojo_len_word(int64_t v);   /* len() of a word of unknown kind */
void *mojo_range(int64_t start, int64_t stop);
void *mojo_range3(int64_t start, int64_t stop, int64_t step);
/* Lazy range VALUES: `mojo_range`/`mojo_range3` return one of these
 * (behind the same `void *`) when a bound is an unbounded int or the
 * element count does not fit int64_t, instead of a MojoList. The list
 * entry points (len/get/slice/...) recognize the record through
 * `mojo_is_lazy_range` and answer from it exactly; `mojo_range_len`
 * raises CPython's OverflowError when the count does not fit Py_ssize_t,
 * which is what stops a materialization before it builds anything. */
void *mojo_range_lazy(int64_t start, int64_t stop, int64_t step);
int64_t mojo_range_len(void *r);
int64_t mojo_range_get(void *r, int64_t i);
int mojo_is_lazy_range(int64_t w);
char *mojo_range_repr(void *r);   /* fresh heap string; caller frees */
int mojo_range_contains_words(int64_t start, int64_t stop, int64_t step, int64_t v);
int mojo_range_contains_double_words(int64_t start, int64_t stop, int64_t step, double v);
/* Counted range-for with an unbounded-int bound (emit_loops._gen_for_range):
 * decided once per loop entry, then the exact per-step helpers. */
int mojo_range_is_big(int64_t start, int64_t stop, int64_t step);
int mojo_range_big_more(int64_t cur, int64_t stop, int64_t step);
int64_t mojo_range_big_next(int64_t cur, int64_t step);
void *mojo_enumerate(void *iterable);
void *mojo_zip(void *a, void *b);
/* `zip(a,b)` with the two inputs' element kinds known statically (the pair's
   per-slot kinds are exactly ka/kb). */
void *mojo_zip2_kinds(void *a, void *b, char ka, char kb);
/* `zip(a)`: one-slot tuples under element kind ka. */
void *mojo_zip1_kinds(void *a, char ka);
void *mojo_map(void *func, void *iterable);
void *mojo_filter(void *func, void *iterable);
void *mojo_make_list(void);
void *mojo_make_dict(void);
void *mojo_make_set(void);
void *mojo_make_tuple(void);
/* `int(x)` with one argument. A word below 65536 is a numeric argument
 * passed through as a pointer-sized value; anything else is a `char *` and
 * is parsed as CPython's `int(str)` parses it (whitespace, one sign, digits
 * with single underscores between them, NO 0x/0o/0b prefix), raising a
 * catchable ValueError on invalid text. It is `mojo_make_int_base(s, 10)` —
 * see below for the parser. */
int64_t mojo_make_int(char *s);
/* `int(s, base)`: CPython's parse of a str in an explicit base (2..36, or 0
 * for "read the prefix like a literal") -- surrounding whitespace, one sign,
 * single underscores between digits, and the base's own optional 0x/0o/0b
 * prefix. Anything else raises a catchable ValueError with CPython's text. */
int64_t mojo_make_int_base(char *s, int64_t base);
double mojo_make_float(char *s);
int mojo_make_bool(int val);
double mojo_div_double(double a, double b);
float  mojo_div_float(float a, float b);
/* `abs(x)` of a float, as its own runtime entry point rather than an inline
 * sign flip: `x < 0 ? -x : x` answers `-0.0` for `abs(-0.0)`, because -0.0 is
 * not less than 0 (flow/24). fabs() clears the sign bit, which is what
 * CPython's `abs` does and also keeps NaN/inf behaviour. Kept out of the
 * generated C so gcc -fgimple never sees the libc builtin on a computed
 * temp (the same `-fgimple` ICE class the integer `llabs` comment records). */
double mojo_abs_double(double a);
int64_t mojo_abs_int(int64_t a);
/* One argument of a call through a function value: the payload of a
 * tagged word; see the definition. */
int64_t mojo_fnptr_unbox_arg(int64_t w);
/* `type(w).__name__` for a word of unknown kind (static strings). */
char *mojo_box_kind_name(int64_t w);
/* `divmod(a, b)` on FLOATS: the pair `(floor(a / b), a - floor(a / b) * b)`
 * with Python's sign rule for the remainder. The integer entry point below
 * reads its arguments as int64_t, so `divmod(17.5, 5)` answered (3, 2)
 * instead of (3.0, 2.5) (flow/24). */
MojoList *mojo_divmod_double(double a, double b);
int64_t mojo_max(void *args);
int64_t mojo_min(void *args);
int64_t mojo_sum(void *args);
/* The extreme slot as its own kind's word (an int verbatim, every other kind
 * boxed) -- the answer a MIXED list needs, since Python returns the winning
 * argument itself: `max([3, 3.0, 2])` is the int 3. */
int64_t mojo_max_word(void *args);
int64_t mojo_min_word(void *args);
double  mojo_max_double(void *args);
double  mojo_min_double(void *args);
double mojo_sum_double(void *args);
/* `sum(list)` by each slot's runtime kind; the word is an int or a double box.
 * See the definition. */
int64_t mojo_sum_word(MojoList *l);
/* Python bool repr: "True"/"False", not 1/0. */
char *mojo_repr_bool(int b);
char *mojo_repr_list_elem_double(int64_t v);
char *mojo_repr_list_elem_bool(int64_t v);

/* A callable-valued parameter default naming an IMPORTED module's function
 * (`def probe(x, *, g=os.walk)`) — see the block comment on
 * mojo_unavailable_callable in fire_runtime.c for why padding it with 0 was
 * a SIGSEGV and why ONE no-parameter function is the right stub for every
 * arity. `mojo_set_unavailable_callable_name` arms the name the diagnostic
 * prints; the codegen emits it immediately before the call it belongs to.
 * Calling it RAISES a catchable NotImplementedError naming the callable: a 0
 * returned to the caller was indistinguishable from a real 0 the function
 * could have returned, so every number derived from it was wrong with exit 0. */
void    mojo_set_unavailable_callable_name(const char *name);
int64_t mojo_unavailable_callable(void);
void   *mojo_unavailable_callable_ptr(void);
/* An int64_t used as a C string: itself when it is a boxed char*, else its
   decimal string (see mojo_cstr_or_int_str's comment in the .c). */
char *mojo_cstr_or_int_str(int64_t v);
/* `type(x).__name__` for a word of statically unknown kind: the box's kind, a
 * container's registry, a string's provenance, else `fallback` (the caller's
 * struct-tag name). NULL is never answered — see the definition. */
const char *mojo_word_type_name(int64_t w, const char *fallback);
/* The VALUE-parameter twin of the entry above: a word handed to a `char *`
   parameter of a callee that dispatches on the word's kind. A str or a
   registered bytes object comes back as the word itself (borrowed, NOT a
   repr — the callee asks the runtime what it is), the rest as in the entry
   above. See mojo_word_cstr_value's comment in the .c for the glob bytes
   case that motivated it. */
char *mojo_word_cstr_value(int64_t v);
char *mojo_word_str_view(int64_t v);
char *mojo_needle_str(int64_t v);
/* The SAME conversion for a caller that already knows `v` is an integer, so
   the runtime is not asked to guess: mojo_boxed_is_str is a range test and
   misclassifies every positive int64 in [2^31, 2^47) as a pointer, which is
   what turned `d[3000000000] = 1` into a `strcmp` of address 3000000000.
   Transient block, same ownership and same release rule as the entry above. */
char *mojo_int_str_transient(int64_t v);
/* The BOOL twin of the entry above: the same transient decimal block, marked as
 * having come from a BOOL key OBJECT, so the dict layer records
 * `_DictSlot.keybool` and every view yields True/False instead of the integer
 * the two share. Same ownership and release rule as the entry above; the block
 * lives in a pool of its own so the mark cannot be inherited by a later integer
 * key. */
char *mojo_bool_str_transient(int64_t v);
/* `mojo_cstr_or_int_str` for a word used as a DICT KEY: a bool box spells the
 * canonical decimal (its dict key is the integer 1) and is marked bool, a 'v'
 * integer box spells its payload's decimal in the int-key pool, every other
 * word gets `mojo_cstr_or_int_str`'s answer. Same ownership and release rule as
 * that function. Emitted by `_char_to_cstr(..., word_ok=True)`, the flag every
 * dict-key site passes and no print does. */
char *mojo_dict_key_word(int64_t w);
void mojo_cstr_or_int_release(int64_t orig, char *s);
/* `str(v)` for an Int-kinded word: a FRESH heap copy of the conversion, owned
   by the caller (free it once its one use is done). See the .c comment. */
char *mojo_str_word_fresh(int64_t v);
/* `str(v)` for a REFS-ONLY word (stage 5c rule 1): 0 IS None, every other word
   is its own kind's spelling. A FRESH heap copy, owned by the caller. */
char *mojo_word_str_or_none(int64_t v);
char *mojo_str_percent_word(char *fmt, int64_t rhs);
MojoDict *mojo_vars_add_dynattrs(MojoDict *into, void *obj);
void mojo_dict_bind_positional(MojoDict *d, MojoList *args, char *names);
/* The text `print(*xs, sep=SEP)` writes for a run-time-sized `*` spread: each
   element's str() spelling joined by SEP, a FRESH heap string owned by the
   caller (free it after the print). See the .c comment. */
char *mojo_str_spread_list(MojoList *xs, const char *sep);
/* The dict-STORE twin of the release above: same ownership protocol, plus
   the key's SPELLING — a pooled canonical decimal reached the store as an
   INTEGER, so the slot the store just wrote prints its key unquoted, while
   a str key of the same characters prints quoted (one slot, last key object
   wins; see mojo_dict_key_release's comment in the .c). */
void mojo_dict_key_release(MojoDict *d, int64_t orig, char *s);
void *mojo_sorted(void *iterable);
/* sorted(x) with the ELEMENT kind the call site knows (a MOJO_KIND_* byte,
   0 for unknown) — see mojo_list_sort's identical argument. */
void *mojo_sorted_kind(void *iterable, int kind);
/* sorted(x, key=f[, reverse]) — `keys` is the caller's per-element key list. */
MojoList *mojo_sorted_by_keys(MojoList *items, MojoList *keys, int reverse);
/* Reverse in place — used for sorted(x, reverse=True) with no key. */
MojoList *mojo_list_reversed(MojoList *l);
void *mojo_reversed(void *iterable);
MojoList *mojo_list_sorted_str(MojoList *src);
MojoList *mojo_set_sorted(MojoSet *s);
MojoList *mojo_set_to_list(MojoSet *s);  /* insertion order, see fire_runtime.c */
MojoList *mojo_dict_sorted_keys(MojoDict *d);
MojoList *mojo_dict_items_sorted(MojoDict *d);

/* Context manager protocol.
 * `mojo_obj_enter`/`mojo_obj_exit` used to be declared here and were defined
 * nowhere, and nothing called them: `with` lowers to the DEFINING struct's own
 * qualified method symbol (measured in generated C:
 * `std_runtime_tracing_Trace___enter__`, per doc/ABI.md's module-qualified
 * rule), never to a bare `int___enter__`-style dispatch helper. There is
 * nothing left in this section, and that is the correct state — a context
 * manager's entry point is its own `__enter__`, and a table row here saying
 * otherwise is a claim about the ABI that is false. */

/* Call a method by name on an opaque object */
int64_t mojo_obj_call1(int64_t obj, char *method, int64_t arg1);

/* Method stubs for compatibility */
int MojoList_append(MojoList *l, char *v);
int char_join(char *sep, MojoList *items);
int int_items(int obj);

/* Command-line arguments */
void mojo_set_argv(int argc, const char **argv);
MojoList *mojo_get_argv(void);
char *mojo_argv0(void);   /* argv[0] as invoked, for the entry module's __file__ */
void mojo_replace_argv(MojoList *lst);

/* File I/O - opaque handle for Python file objects */
typedef void* MojoFileHandle;

/* mojo_open and mojo_close are ALSO defined by the Mojo stdlib (renamed from
   'open'/'close') under the same two names, which is why this block is guarded
   the way mojo_write's is: a stdlib-mode translation unit defines its own pair
   and must not see a C prototype that would contradict it.

   They were left undeclared for the whole of FORMAL.md phase 2's ceiling 2,
   on the belief that the symbol the dylib exports is a DIFFERENT function from
   one `fire_runtime.c` declares — which is why declaring them needed a decision
   rather than a line. Measured (`bugs/FORMAL_runtime_library_on_the_link_line.md`
   §0.2, and re-measured on this tree): `fire_runtime.c` has `#define USE_PYTHON
   0`, so the definition behind the symbol is the `#else` arm at :452, and BOTH
   arms of that `#if` carry the same C signature. `MojoFileHandle` is
   `typedef void*` (above), so the C pair and the stdlib pair agree on the type
   as well as on the name.

   The declaration is not a formality: `build_stdlib_dylib.runtime_export_entries`
   is the headers' entry points INTERSECTED with the symbols the objects define,
   so a name no header declares is not exported at all. */
#ifndef __MOJO_STDLIB_MODE__
int64_t mojo_write(MojoFileHandle fh, char *data, int64_t len);
MojoFileHandle mojo_open(char *filename, char *mode);
void mojo_close(MojoFileHandle fh);
#endif
/* `mojo_flush` is NOT one of the stdlib-defined pair above -- nothing in
 * the Mojo stdlib defines it -- so it sits outside the guard with
 * `mojo_read`: a stdlib-mode translation unit that lowers a handle's
 * `.flush()` must still see the prototype. */
void mojo_flush(MojoFileHandle fh);
int64_t mojo_read(MojoFileHandle fh, char *buffer, int64_t len);
char *mojo_file_read_all(char *filename);

/* Module function stubs */
void *mojo_parse(char *source);
MojoList *mojo_py_tokenize(char *source);

/* Builtin file I/O - defined in runtime */
int64_t mojo_open_file(char *path);  /* opens a file, returns handle as int64_t */
/* open() with optional mode/newline; newline==NULL means "not provided". */
int64_t mojo_open_file_ex(char *path, char *mode, char *newline);
/* The builtin `open` as a callable VALUE (a `_f=open` parameter default): a
 * variadic callable bound by open()'s Python signature, word `mojo_open_w`. */
int64_t   mojo_open_vf(int64_t path, MojoList *packed, MojoDict *kw);
extern void *mojo_open_w;

/* Wrappers for C library functions that take pointer-to-pointer args.
   Generated GIMPLE code passes int64_t/void* opaque values; these wrappers
   accept void* and forward to the real typed C functions. */
#include <sys/types.h>
static ssize_t _mojo_getdelim(void *lp, void *n, int d, void *f) {
    return getdelim((char **)lp, (size_t *)n, d, (FILE *)f);
}
static ssize_t _mojo_getline(void *lp, void *n, void *f) {
    return getline((char **)lp, (size_t *)n, (FILE *)f);
}
#include <stdarg.h>
/* The C CLOCKS, declared by hand rather than by including <time.h>.
 *
 * This header included only stdint/stdio/setjmp/stdlib, so EVERY C function
 * compiled Mojo can call reached its definition with NO PROTOTYPE in scope --
 * verified by preprocessing this header alone, which declares neither
 * `time_t time(` nor `clock_t clock(`. The backend mints a weak stub for an
 * unregistered name and lets the linker prefer the real libSystem symbol, so
 * the LINK is fine and the CALL is not: an unprototyped call is assumed to
 * return int, which truncates a 64-bit time_t. `time()` still looks right
 * because whole seconds fit in 32 bits until 2038.
 *
 * That finding is real and it is NOT fully fixed here, and the reason is
 * worth recording. The obvious fix -- `#include <time.h>` -- is what this
 * comment originally said, and it breaks the build immediately:
 *
 *   std/time/time.mojo:369: error: conflicting types for 'clock_gettime'
 *
 * because that include also declares `time`, `clock`, `strftime`, `localtime`,
 * `gmtime`, `mktime` and `clock_gettime`, every one of which is in
 * _C_RESERVED_FUNCS and every one of which the stdlib reaches through
 * `external_call` with its own declaration. The module calls
 * `external_call["clock_gettime", Int32](Int32(id), Pointer(to=ts))` and its
 * emitted declaration disagrees with the real
 * `int clock_gettime(clockid_t, struct timespec *)`. That is a genuine bug in
 * the module and it was invisible precisely BECAUSE there was no prototype to
 * disagree with -- the call worked by ABI luck.
 *
 * Fixing it properly means auditing every `external_call` in the stdlib
 * against its real C signature, which is its own project and not something to
 * smuggle in behind a benchmark. So only the two counters actually needed are
 * declared here, with the TRUE prototypes from the SDK headers
 * (`__uint64_t clock_gettime_nsec_np(clockid_t)`, `uint64_t
 * mach_absolute_time(void)`), and `<time.h>` is included only off Apple, where
 * it carries no conflicting declarations.
 *
 * What this buys, measured: `clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)`
 * resolves to real libSystem and is TYPED. Untyped it returned 0 on one read
 * and a real timestamp on the next, because the 64-bit return was read through
 * an implicit `int`. CLOCK_MONOTONIC (6) resolves 1000 ns and cannot time a
 * dispatch honestly; MONOTONIC_RAW (4) resolves 41 ns. Note `time.time_ns`
 * remains unavailable in compiled Mojo -- that is a separate gap; this is the
 * C route around it. */
#if !defined(__APPLE__)
#include <time.h>
#else
/* SIGNED, deliberately, and not because the SDK says so: the SDK prototype is
 * `__uint64_t clock_gettime_nsec_np(clockid_t)`, but the stdlib reaches this
 * symbol through `external_call["clock_gettime_nsec_np", Int64](...)` --
 * std/time/time.mojo:91 -- so the generated translation unit declares it
 * `int64_t (int32_t)`. Declaring it `unsigned long long` here is
 *
 *   error: conflicting types for 'clock_gettime_nsec_np';
 *          have 'int64_t(int32_t)' {aka 'long long int(int)'}
 *   note: previous declaration ... with type 'long long unsigned int(int)'
 *
 * and the ABI is identical either way, so the signedness that AGREES with the
 * only caller in the tree is the one to write. Unregistering the name instead
 * would put it back to an implicit `int` return, which is the bug this whole
 * declaration exists to fix.
 *
 * `mach_absolute_time` is declared signed for the same reason and on the same
 * reasoning; nothing in the stdlib calls it today, so nothing constrains it
 * yet, and consistency is the safer default for a future `external_call`. */
#include <time.h>
#include <stdint.h>
#ifndef clock_gettime_nsec_np
__uint64_t clock_gettime_nsec_np(clockid_t __clock_id);
#endif
long long mach_absolute_time(void);
#endif
static int _mojo_vprintf(char *fmt, void *ap) {
    /* va_list is passed as void* from GIMPLE code; cast is implementation-defined
       but safe on all targets where va_list is a pointer type. */
    return vprintf(fmt, *(va_list *)ap);
}

/* Flattened method stubs for generated GIMPLE code */
char *int_read(int64_t f);
int64_t int_write(int64_t f, char *data);
int64_t int_parse_module(int parser);

/* REPL and string utilities — stdlib-equivalent C implementations */
char *mojo_input(char *prompt);  /* Read line from stdin */
char *input(char *prompt);       /* weak in the runtime; stdlib's overrides it */

char *string_strip(char *str);         /* Strip whitespace */
char *string_lower(char *str);         /* Convert to lowercase */
char *string_upper(char *str);         /* Convert to uppercase */
/* str.casefold / swapcase / title / capitalize — had no lowering at all
 * and answered the unknown-method stub's raw int 0. */
char *mojo_str_casefold(char *str);
char *mojo_str_swapcase(char *str);
char *mojo_str_title(char *str);
char *mojo_str_capitalize(char *str);
char *mojo_str_lstrip(char *str);
char *mojo_str_rstrip(char *str);
char *mojo_str_rstrip_chars(char *str, char *chars);
char *mojo_str_lstrip_chars(char *str, char *chars);
char *mojo_str_rjust(char *s, int64_t width, char *fill);
char *mojo_str_ljust(char *s, int64_t width, char *fill);
char *mojo_str_zfill(char *s, int64_t width);
/* f"{x:spec}" for an int / float / str value: Python's format-spec mini-language. */
char *mojo_fmt_int(int64_t v, char *spec);
char *mojo_percent_int_word(const char *spec, int64_t dyn1, int64_t dyn2, int64_t word);
/* `%c` of a str %-format: a code point rendered as UTF-8, padded by code
 * point; the _str entry point takes a statically-typed char * operand and
 * _word inspects a tagged word's runtime kind. Both return a fresh string. */
char *mojo_percent_c_word(const char *spec, int64_t dyn1, int64_t dyn2, int64_t word);
char *mojo_percent_c_str(const char *spec, int64_t dyn1, int64_t dyn2, char *s);
/* `%c` of a bytes %-format: one raw byte (an int in [0,256) or a single-byte
 * bytes/bytearray), space-padded to the width. The result is a fresh
 * MojoBytes (never a char *, so a NUL byte survives); the _bytes entry point
 * takes a statically-typed MojoBytes * operand and _word inspects a tagged
 * word's runtime kind. */
MojoBytes *mojo_percent_c_bytes(const char *spec, int64_t dyn1, int64_t dyn2, MojoBytes *b);
MojoBytes *mojo_percent_c_bytes_word(const char *spec, int64_t dyn1, int64_t dyn2, int64_t word);
char *mojo_fmt_float(double v, char *spec);
char *mojo_fmt_str(char *s, char *spec);
char *mojo_fmt_word(int64_t v, char *spec);    /* the same for a word of unknown kind */
/* `datetime.date` values as ISO strings (a20n467): there is no `datetime`
 * TU in the dylib and inlining Lib/_pydatetime cascades into the whole
 * Lib closure, so the codegen's date arms answer `date.today()` /
 * `date(y, m, d)` with the ISO spelling — the surface `print`/`str` of a
 * date consumes. Registered strings, like every other runtime-produced
 * `char *` value. */
char *mojo_date_today(void);
char *mojo_date_new(int64_t year, int64_t month, int64_t day);
char *mojo_str_strip_chars(char *str, char *chars);
MojoList *mojo_str_split_n(char *s, char *sep, int64_t maxsplit);
char *mojo_str_sep_or_none(char *coerced, int64_t raw);   /* split/rsplit sep from a word: the None box is NULL (whitespace split) */
char *mojo_str_replace_n(char *s, char *old, char *neu, int64_t count);
char *mojo_str_center(char *s, int64_t width, char *fill);
char *mojo_str_expandtabs(char *str, int tabsize);
char *mojo_str_removeprefix(char *s, char *prefix);
char *mojo_str_removesuffix(char *s, char *suffix);
char *mojo_str_translate(char *s, int64_t table);
char *mojo_str_join(char *sep, MojoList *parts);
/* shlex.join(iterable): space-join, POSIX-quoting each element like CPython's
 * shlex.quote() (a distinct helper from mojo_str_join since shlex.join takes
 * no separator argument at all — see gimple_codegen.py's shlex.join dispatch). */
char *mojo_shlex_join(MojoList *parts);

/* textwrap.dedent(text): see the definition for the exact (CPython 3.14) rule. */
char *mojo_textwrap_dedent(char *text);

/* textwrap.indent(text, prefix): prefix every line whose `line.strip()` is
 * non-empty; see the definition for the exact (CPython 3.14) rule. */
char *mojo_textwrap_indent(char *text, char *prefix);

/* ── SIMD select helper ──────────────────────────────────────────────────
 * Lowers SIMD[_Bool,N].select(a, b) → cond ? a : b for scalar path.   */
static inline int64_t _Bool_select(int64_t cond, int64_t a, int64_t b) {
    return cond ? a : b;
}

/* ── Integer arithmetic helpers ──────────────────────────────────────────
 * Every integer `/`, `%` and `//` divides by the value this returns for its
 * divisor: a zero divisor RAISES ZeroDivisionError (catchable, like Python)
 * instead of reaching the C division, which on arm64 silently answers 0. The
 * raise longjmps out, so the nonzero return is the only value that reaches
 * the division. */
static inline int64_t mojo_int_divisor(int64_t b) {
    if (b == 0) mojo_raise_zero_division();
    return b;
}

/* Lowered floor-division for use in __GIMPLE code. */
static inline int64_t __mojo_floordiv(int64_t a, int64_t b) {
    /* An unbounded int operand: the limb divmod (flow/20's
     * `x // (3 ** 39)`), which also applies Python's floor rule. */
    if (mojo_is_boxed(a) || mojo_is_boxed(b)) return mojo_floordiv_word(a, b);
    /* INT64_MIN // -1 is 2**63 in Python — and C's INT64_MIN / -1 is UB
     * (x86 traps, arm64 answers INT64_MIN): both were silent wrong
     * answers, so the case is routed to the bignum producer first
     * (the compiled shift/div-mod overflow gap, fixed 2026-12-06). Every OTHER
     * b == -1 is plain: a / -1 == -a is defined and the correction below
     * is a no-op (a % -1 == 0), matching Python's a // -1 == -a. */
    if (b == -1 && a == (-0x7FFFFFFFFFFFFFFFLL - 1)) return mojo_bigint_shl(1, 63);
    b = mojo_int_divisor(b);
    int64_t q = a / b;
    return q - (a % b != 0 && (a ^ b) < 0);
}

/* Lowered integer `%` with Python's floor semantics: the result takes the
 * divisor's sign, where C's `%` truncates toward zero. Signed operands only;
 * an unsigned `%` is already floored. */
static inline int64_t __mojo_floormod(int64_t a, int64_t b) {
    if (mojo_is_boxed(a) || mojo_is_boxed(b)) return mojo_mod_word(a, b);
    /* x % -1 is 0 for EVERY x in Python — and C's INT64_MIN % -1 is UB —
     * so the -1 divisor short-circuits before the division
     * (the compiled shift/div-mod overflow gap, fixed 2026-12-06). */
    if (b == -1) return 0;
    b = mojo_int_divisor(b);
    int64_t r = a % b;
    return r + (r != 0 && (r ^ b) < 0) * b;
}

/* ── Python exception type sentinels (bootstrap) ────────────────────────
 * Used as integer tokens when registering exception types in interpreter scope. */
#define Exception          1001
#define BaseException      1002
#define KeyboardInterrupt  1003
#define EOFError           1004
#define ValueError         1005
#define TypeError          1006
#define RuntimeError       1007
#define StopIteration      1008
#define NameError          1009
#define AttributeError     1010
#define IndexError         1011
#define KeyError           1012
#define ImportError        1013
#define FileNotFoundError  1014
#define OverflowError      1015
#define ZeroDivisionError  1016
#define NotImplementedError 1017
#define SystemExit         1018
#define RecursionError     1019

/* ── Interpreter entry points ─────────────────────────────────────────────
 * Declared here because GENERATED code calls them and this header is what
 * generated code sees. Each one is defined by whoever links the image — for
 * `py_tokenize` that is the self-hosted compiler's own compiled
 * `fire_compiler.py` (it is in `reflect._NO_MANGLE_FUNCS` and in
 * `GimpleGen._KNOWN_SIGS` for exactly that reason), NOT this runtime, which
 * is why the runtime dylib's reflection table must not advertise it. A
 * declaration with no definition is fine here and only here: the definition
 * is the linker's business, and the alternative — guessing at one — is a
 * wrong answer rather than a missing one. */

/* Python builtins that appear as function calls */
void setattr(int obj, int attr, int value);  /* setattr builtin */

/* String utility functions for method access */
char *int64_t_basename(char *path);    /* basename() from os.path */
MojoList *mojo_path_parents(char *path);   /* pathlib.Path.parents on the char* path representation */
char *int64_t_splitext(char *path);    /* splitext() from os.path */
char *int64_t_expanduser(char *path);  /* expanduser() from os.path */
char *int64_t_realpath(char *path);    /* Path.resolve()-style realpath (strict=False) */
int int_samefile(char *a, char *b);    /* os.path.samefile: same st_dev/st_ino; raises when a path cannot be stat'ed */
int64_t _char_replace_impl(int64_t s, int64_t old_s, int64_t new_s);
/* str.replace() — macro to suppress implicit int/pointer conversion warnings */
#define char_replace(s, old, new) _char_replace_impl((int64_t)(s), (int64_t)(old), (int64_t)(new))

/* eval() stub — Python's eval() cannot run in C bootstrap; returns first arg unchanged */
int mojo_eval(int expr, MojoDict *globals, MojoDict *locals);

/* Module functions that are imported.
 * `py_tokenize`'s arity must match fire_compiler.py's definition
 * (`py_tokenize(src: str)`) or every --dump-full self-host closure fails
 * with "too many arguments to function 'py_tokenize'; expected 1, have 2"
 * at each of its ~20 call sites, plus a "conflicting types" at the
 * definition. A DEFAULTED parameter still occupies a parameter slot in the
 * lowered C signature and the self-host MATERIALIZES it at every call
 * site, so a defaulted `filename` is an ABI change however invisible it
 * looks at the Python call site. That is why the filename-carrying lexer
 * entry point is a separate function, `py_tokenize_named(src, filename)`,
 * whose arity the codegen derives from its definition like any other's.
 *
 * `py_tokenize_named` is deliberately NOT declared here. It is not in
 * `_NO_OVERLOAD_MANGLE` (only `py_tokenize` is), so generated code would
 * reach it under a mangled name and this bare-name declaration could never
 * be the prototype such a call matched; and nothing calls it from generated
 * code at all -- its callers are Python (formal/build.py, the lexing tests),
 * which get their prototype from the definition. Declaring it would add a
 * fact to this header that nothing checks and nothing could use.
 * test_selfhost.py's `pinned_prototypes_match_their_definitions` checks
 * the `py_tokenize` line below against the source, and test_gimple.py's
 * `handwritten_selfhost_signature_tables_match_the_source` checks this line,
 * `_KNOWN_SIGS` and the source against each other. */
MojoList *py_tokenize(char *source);  /* lexer.tokenize -> list[Token] */
/* Parser is defined as a struct in generated code; no function stub needed */
char *gimple_codegen_compile_to_gimple(char *source, int do_imports, char *filename);  /* compile_to_gimple function */

/* os.path bridge functions (called from compiled module_loader code) */
int int_isdir(int64_t marker, int64_t path);           /* os.path.isdir */
int int_isfile(int64_t marker, int64_t path);          /* os.path.isfile */
double mojo_os_path_getmtime(char *path);             /* os.path.getmtime: seconds (FileNotFoundError when absent) */
int64_t int_abspath(int64_t marker, int64_t path);     /* os.path.abspath */
int64_t int_normpath(int64_t marker, int64_t path);    /* os.path.normpath */
char *int_relpath(char *path, char *start);            /* os.path.relpath (start NULL = cwd) */
int64_t int_dirname(int64_t marker, int64_t path);     /* os.path.dirname */
int int_exists(int64_t marker, int64_t path);          /* os.path.exists */
int64_t int_join(int64_t marker, int64_t base, int64_t part);  /* os.path.join(a, b) */
int64_t int_join_list(int64_t marker, int64_t path_list);      /* os.path.join(*list) */
MojoList *int64_t_path_split(char *path);              /* os.path.split(path) -> [head, tail] */
MojoList *int64_t_path_splitdrive(char *path);         /* os.path.splitdrive(path) -> [drive, tail] */
MojoList *int64_t_path_splitroot(char *path);          /* os.path.splitroot(path) -> [drive, root, tail] */
MojoList *mojo_os_walk(char *top);                      /* os.walk(top) -> list[(str, list, list)] */
int64_t   mojo_os_walk_w(int64_t top);                  /* the same, as a callable VALUE (int64_t ABI) */
int64_t   mojo_os_path_join_w(int64_t a, int64_t b);  /* os.path.<fn> as callable VALUES (int64_t ABI); bytes-aware (see the .c) */
MojoList *mojo_os_path_split_w(int64_t p);            /* os.path.split(p) -> [head, tail]; bytes-aware: a bytes p gives bytes parts */
MojoList *mojo_os_path_splitext_w(int64_t p);         /* os.path.splitext(p) -> [root, ext] for a BYTES p (bytes parts) */
int64_t   mojo_os_path_islink_w(int64_t p);
int64_t   mojo_os_path_isdir_w(int64_t p);
int64_t   mojo_os_path_isfile_w(int64_t p);
int64_t   mojo_os_path_exists_w(int64_t p);
int64_t   mojo_os_path_basename_w(int64_t p);
int64_t   mojo_os_path_dirname_w(int64_t p);
int64_t   mojo_word_slice_step(int64_t w, int has_start, int64_t start, int has_stop, int64_t stop, int64_t step);
MojoList *mojo_list_slice_word(int64_t w, int has_start, int64_t start, int has_stop, int64_t stop, int64_t step);
MojoList *mojo_fnmatch_filter(MojoList *names, int64_t pat);
MojoList *mojo_os_scandir(char *top);            /* os.scandir(top): eager list of DirEntry handles */
int64_t   mojo_fsencode_w(int64_t w);            /* os.fsencode(str or bytes word) -> bytes word */
char     *mojo_str_from_word(int64_t w, char *encoding, char *errors);  /* str(x, enc, errors) for a str-or-bytes word */
int64_t   mojo_dirent_name(int64_t h);            /* DirEntry.name: a str word, or a bytes word for a bytes scandir */
int64_t   mojo_dirent_path(int64_t h);            /* DirEntry.path: likewise */
int64_t   mojo_dirent_is_symlink(int64_t h);      /* DirEntry.is_symlink() */
int64_t   mojo_dirent_is_dir(int64_t h, int64_t follow);   /* DirEntry.is_dir(follow_symlinks=) */
int64_t   mojo_dirent_is_file(int64_t h, int64_t follow);  /* DirEntry.is_file(follow_symlinks=) */
int64_t   mojo_os_stat(int64_t target, int64_t follow, int64_t dir_fd);  /* os.stat -> stat_result handle (failure: pending OSError) */
int64_t   mojo_stat_mode(int64_t h);
int64_t   mojo_stat_dev(int64_t h);
int64_t   mojo_stat_ino(int64_t h);
int64_t   mojo_os_samestat(int64_t a, int64_t b);
int64_t   mojo_s_isdir(int64_t mode);
int64_t   mojo_dirent_stat(int64_t h, int64_t follow);
int64_t   mojo_os_openat(char *name, int64_t flags, int64_t dir_fd);
void      mojo_os_close(int64_t fd);
MojoList *mojo_os_scandir_fd(int64_t fd);
MojoList *mojo_glob(char *pattern);                     /* glob.glob/iglob(pattern) -> list[str] */
int64_t   mojo_glob_w(int64_t pattern);                 /* the same, as a callable VALUE */
MojoList *mojo_listdir(char *path);                    /* os.listdir(path) -> list[str] */
int64_t int_getcwd(int64_t marker);                    /* os.getcwd */

/* Forward declare ModuleLoader (defined in generated code) */
typedef struct ModuleLoader ModuleLoader;

/* Module loader bridge functions (called from compiled module_loader code) */
int int_load_module(ModuleLoader *ml_ptr, char *module_name);                           /* ModuleLoader.load_module */
char *int_get_symbol_type(ModuleLoader *ml_ptr, char *module_name, char *symbol_name);  /* ModuleLoader.get_symbol_type */

/* Parser bridge functions (called from compiled parser code) */
int int__peek(int parser);                      /* Parser._peek method */
int int__advance(int parser);                   /* Parser._advance method */
int int__is_kw(int parser, char *keyword);      /* Parser._is_kw method */
int int__expect(int parser, char *kind);        /* Parser._expect method */
int int__skip_bracketed(int parser);            /* Parser._skip_bracketed method */
int int__parse_type_ann(int parser);            /* Parser._parse_type_ann method */

/* Type checking functions */
int int_is_pointer(int cls, void *type_id);    /* Check if type is pointer */
int int_is_float(int cls, void *type_id);      /* Check if type is float */
int int_is_int(int cls, void *type_id);        /* Check if type is int */
int int_analyze(int obj);                       /* Analyze function */

/* Import function (not used in C, but may be called) */
int int_import_module(int importlib_obj, char *module_name);  /* _python_import wrapper */

/* NOTE: there used to be a bare `int any(void *iterable);` declaration here
 * ("Python builtin any() function"). It was dead: gimple_codegen.py's real
 * any()/all() dispatch (_lower_builtin_all_any) has always emitted
 * mojo_list_any/mojo_list_all instead, never a bare `any` call — grep
 * confirms no caller anywhere in this codebase ever referenced this bare
 * symbol. Worse, being unprefixed (unlike every other runtime export,
 * which uses the mojo_ prefix precisely to avoid this) it collided at the
 * C level with any genuinely compiled Mojo module that defines its OWN
 * top-level `any` function whose overload-mangled C symbol happens to
 * collapse to the literal bare name (e.g. a variadic `def any(*choices):`,
 * which gets no overload suffix — see _overload_suffix/`_func_csym`) —
 * "conflicting types for 'any'" (real repro: Lib/tokenize.py's own
 * `def any(*choices): return group(*choices) + '*'`). Removed rather than
 * re-guarded, since it was never called by anything in the first place. */

/* Python builtin exception classes and types */
/* Exception defined by generated code, not here */

/* ── Regex substitution with callback (for re.sub(pattern, fn, src)) ────── */
/* callback receives (env, matched_substring) and returns replacement string */
char *mojo_re_sub_fn(char *pattern, char *(*callback)(void *, char *), void *env, char *src);
/* re.sub(pattern, repl, src) where repl is a plain replacement string */
char *mojo_re_sub_str(char *pattern, char *repl, char *src);
/* re.escape(p) — backslash-escape regex metacharacters in p */
char *mojo_re_escape(char *s);


/* ── Template strings (PEP 750) ─────────────────────────────────────────────
 * A Template object holds an array of literal strings and an array of
 * Interpolation objects. The number of strings is always interpolations + 1.
 * This mirrors Python 3.16's string.templatelib.Template/Interpolation.
 * 
 * Memory layout: the structs themselves are heap-allocated (malloc). The
 * strings array and interpolations array are also heap-allocated. The caller
 * (generated code) owns the Template and must free it via mojo_template_free.
 * The Interpolation structs are owned by the Template and freed with it. */
typedef struct {
    char **strings;           // Array of string literals (count = interpolations + 1)
    struct MojoTStrInterpolation **interpolations;  // Array of Interpolation pointers
    int64_t count;            // Number of interpolations (strings = count + 1)
} MojoTStrTemplate;

typedef struct MojoTStrInterpolation {
    void *value;              // Evaluated expression value (boxed word)
    char *expression;         // Source text of expression (owned)
    char conversion;          // 'r', 's', 'a', or 0 for none
    char *format_spec;        // Format specifier string (owned, may be empty)
} MojoTStrInterpolation;

/* Template/Interpolation constructors and accessors */
MojoTStrInterpolation *mojo_interpolation_new(void *value, char *expression, char conversion, char *format_spec);
MojoTStrTemplate *mojo_template_new(char **strings, MojoTStrInterpolation **interpolations, int64_t count);
void mojo_template_free(MojoTStrTemplate *t);
char **mojo_template_strings(MojoTStrTemplate *t);
MojoTStrInterpolation **mojo_template_interpolations(MojoTStrTemplate *t);
int64_t mojo_template_count(MojoTStrTemplate *t);
/* `t.strings` / `t.interpolations` / `t.values` as tuple-marked lists, and
 * the `Template(...)` / `Interpolation(...)` repr spellings `print`/`str`/
 * `repr` of a template answer with. */
MojoList *mojo_template_strings_list(MojoTStrTemplate *t);
MojoList *mojo_template_interpolations_list(MojoTStrTemplate *t);
MojoList *mojo_template_values_list(MojoTStrTemplate *t);
/* What iterating `t` gives: its texts that are not empty and its
 * interpolations, in source order. */
MojoList *mojo_template_parts_list(MojoTStrTemplate *t);
/* `a + b`: a new Template over the same Interpolation objects, as CPython's
 * is, so those are shared and freeing both templates is wrong. */
MojoTStrTemplate *mojo_template_concat(MojoTStrTemplate *a, MojoTStrTemplate *b);
char *mojo_interpolation_conversion_str(MojoTStrInterpolation *in);
char *mojo_interpolation_repr(MojoTStrInterpolation *in);
char *mojo_template_repr(MojoTStrTemplate *t);
/* Render a t-string as its interpolated text (Mojo TString rendering):
 * literal parts concatenated with the string form of each value. */
char *mojo_tstring_render_part_int(int64_t v);
char *mojo_tstring_render_part_bool(int64_t v);
char *mojo_tstring_render_part_double(double v);

/* Simplified Template construction from template text and evaluated parts.
 * `{digits}` markers in `template_text` are consumed IN TEXT ORDER: the Nth
 * marker takes values[N] (and the matching expressions/conversions/
 * format_specs entries). The number inside a marker is decoration, not an
 * array index -- the lowering folds some interpolations at compile time, so
 * the surviving markers keep their original numbers while the arrays are
 * compacted. Values with no marker are kept after the literal text, in array
 * order, so the interpolation array is always fully initialized. */
MojoTStrTemplate *mojo_template_build_simple(char *template_text, int64_t count, 
                                          void **values, char **expressions,
                                          char *conversions, char **format_specs);

/* ── Small, bounded regex engine (see fire_runtime.c's own section comment
 * and regex_compile.py for the compile-time parser/emitter; BACKLOG-CODEGEN.md
 * §4f for why this exists) ─────────────────────────────────────────────── */
typedef struct {
    int op;   /* 0=CHAR 1=ANY 2=CLASS 3=CONCAT 4=ALT 5=GROUP 6=REPEAT */
    int a, b, c, d, e, f;
} ReNode;

typedef struct { int lo, hi; } ReRange;
typedef struct { int offset, count; } ReClassInfo;

int mojo_regex_search(const ReNode *prog, const ReRange *ranges, const ReClassInfo *classinfo,
                       int root, int ngroups, const char *text, int64_t text_len, int64_t from_pos,
                       int64_t *out_start, int64_t *out_end, int64_t *gstart, int64_t *gend);
char *mojo_regex_lastgroup(const char **names, int ngroups, const int64_t *gstart);
char *mojo_regex_substr(const char *text, int64_t start, int64_t end);
/* `re.Pattern.split(text)`: the list of pieces between the matches, with each
 * participating capturing group emitted in place (Python's rule). */
MojoList *mojo_regex_split(const ReNode *prog, const ReRange *ranges,
                           const ReClassInfo *classinfo, int root, int ngroups,
                           char *src);
char *mojo_regex_sub_fn(const ReNode *prog, const ReRange *ranges, const ReClassInfo *classinfo,
                         int root, int ngroups,
                         char *(*callback)(void *, char *), void *env, char *src);
char *mojo_regex_sub_str(const ReNode *prog, const ReRange *ranges, const ReClassInfo *classinfo,
                          int root, int ngroups, char *repl, char *src);

/* Heap allocator for the formal backend — wrapper around libc malloc.
 * Exported so the formal backend can allocate closure environments. */
__attribute__((used)) void *heap_malloc(int64_t size);

/* Opt-in allocation census (-DMOJO_ALLOC_CENSUS). Included here, last, so that
   every emitted translation unit that includes this header counts its own
   malloc/free calls against the one census table in fire_runtime.c. The
   runtime's own translation unit defines FIRE_RUNTIME_C_TU and includes the
   census itself, after its system headers. A no-op without the flag. */
#if !defined(FIRE_RUNTIME_C_TU)
#include "fire_alloc_census.h"
#endif

#ifdef __cplusplus
}
#endif

/* csv.reader as a callable value for compiled code (tabled foreign callable).
 * Returns a list of rows, each row a MojoList* of string fields. */
int64_t   mojo_csv_reader_vf(int64_t lines_word, MojoList *packed, MojoDict *kw);
extern void *mojo_csv_reader_w;

/* Round a double to the nearest value of a float8 format, ties to even. The
 * format is the four numbers of mojo/middle/float8_dtype.FLOAT8_FORMATS:
 * exponent bits, mantissa bits, bias, and kind (0 ieee, 1 fn, 2 fnuz,
 * 3 ue8m0). Overflow past the largest finite value is inf (ieee), NaN (fn,
 * fnuz); an ue8m0 saturates to its largest power of two. */
double mojo_f8_round(double x, int ebits, int mbits, int bias, int kind);

/* A float8 scalar travelling in a TAGGED word: a box whose bits are its double
 * value and whose kind byte names the format ('A'..'F', in float8_dtype's
 * FLOAT8_FORMATS order; 'G' is an unknown spelling). The interpreter's
 * `_MojoFloat8Value` lowers to this in the self-hosted compiler. */
int64_t     mojo_box_from_f8(double v, const char *spelling);
int         mojo_is_f8_box(int64_t v);
const char *mojo_f8_spelling(int64_t v);

/* CPU lowering of `llvm_intrinsic[...]` (emit_calls._lower_llvm_intrinsic): integer
 * bit operations at an explicit width w (8, 16, 32 or 64). Results are masked to w
 * bits, as the intrinsic's own type is w bits wide. */
int64_t mojo_fshl(int64_t a, int64_t b, int64_t s, int64_t w);
int64_t mojo_fshr(int64_t a, int64_t b, int64_t s, int64_t w);
int64_t mojo_ctpop(int64_t x, int64_t w);
int64_t mojo_ctlz(int64_t x, int64_t w);
int64_t mojo_cttz(int64_t x, int64_t w);
int64_t mojo_bswap(int64_t x, int64_t w);
int64_t mojo_usub_sat(int64_t a, int64_t b, int64_t w);
/* A llvm_intrinsic with no CPU lowering, reached at run time: prints its name and
 * exits nonzero. Never returns, so no value is ever read from it. */
void mojo_unsupported_intrinsic(const char *name);

