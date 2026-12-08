if (b >= -9007199254740992LL && b <= 9007199254740992LL) return 1;
/* Slow path: exact comparison via _bi_cmp_double — `b` IS the
 * bigint word (a plain word: the helper runs `_bi_of_word` on
 * it and minted the vector itself). The first spelling of this
 * line passed an intermediate `MojoBigInt *` to the `int64_t`
 * parameter — a hard -Wint-conversion error under gcc-15 that
 * broke every runtime build, and a cast would have been wrong
 * too: the helper re-words its arguments through `_bi_of_word`. */
int c = _bi_cmp_double(b, a);
_bi_free(bi);
return c == 0;