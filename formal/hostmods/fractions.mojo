"""fractions.mojo - the `fractions` module for the formal backend.

This module provides the `Fraction` class for rational number arithmetic.
On the formal path, `Fraction` is ADMITTED because rational arithmetic
requires arbitrary-precision integers which this target cannot represent
as a single 64-bit word.
"""

# ── the admitted Fraction class ─────────────────────────────────────────────

struct Fraction:
    """`fractions.Fraction`: rational number represented as numerator/denominator.

    ADMITTED: the formal target represents all values as a single 64-bit word.
    A Fraction requires arbitrary-precision numerator and denominator which
    cannot fit in one word. The operations are admitted.
    """
    var numerator: int
    var denominator: int

    def __init__(self, numerator: int = 0, denominator: int = 1):
        self.numerator = numerator
        self.denominator = denominator

    def __str__(self) -> str:
        # Use printf instead of f-string since there's no string buffer
        printf("%d/%d", self.numerator, self.denominator)
        return ""

    def __repr__(self) -> str:
        # Use printf instead of f-string
        printf("Fraction(%d, %d)", self.numerator, self.denominator)
        return ""

    @admitted("rational addition")
    def __add__(self, other: Fraction) -> Fraction:
        return _admitted("Fraction.__add__")

    @admitted("rational subtraction")
    def __sub__(self, other: Fraction) -> Fraction:
        return _admitted("Fraction.__sub__")

    @admitted("rational multiplication")
    def __mul__(self, other: Fraction) -> Fraction:
        return _admitted("Fraction.__mul__")

    @admitted("rational division")
    def __truediv__(self, other: Fraction) -> Fraction:
        return _admitted("Fraction.__truediv__")

    @admitted("rational floor division")
    def __floordiv__(self, other: Fraction) -> int:
        return _admitted("Fraction.__floordiv__")

    @admitted("rational modulo")
    def __mod__(self, other: Fraction) -> Fraction:
        return _admitted("Fraction.__mod__")

    @admitted("rational power")
    def __pow__(self, other: int) -> Fraction:
        return _admitted("Fraction.__pow__")

    @admitted("rational negation")
    def __neg__(self) -> Fraction:
        return _admitted("Fraction.__neg__")

    @admitted("rational absolute value")
    def __abs__(self) -> Fraction:
        return _admitted("Fraction.__abs__")

    @admitted("rational comparison")
    def __eq__(self, other: Fraction) -> bool:
        return _admitted("Fraction.__eq__")

    @admitted("rational comparison")
    def __lt__(self, other: Fraction) -> bool:
        return _admitted("Fraction.__lt__")

    @admitted("rational comparison")
    def __le__(self, other: Fraction) -> bool:
        return _admitted("Fraction.__le__")

    @admitted("rational comparison")
    def __gt__(self, other: Fraction) -> bool:
        return _admitted("Fraction.__gt__")

    @admitted("rational comparison")
    def __ge__(self, other: Fraction) -> bool:
        return _admitted("Fraction.__ge__")

    @admitted("convert to float")
    def __float__(self) -> float:
        return _admitted("Fraction.__float__")

    @admitted("convert to int")
    def __int__(self) -> int:
        return _admitted("Fraction.__int__")

    @admitted("limit denominator")
    def limit_denominator(self, max_denominator: int = 1000000) -> Fraction:
        return _admitted("Fraction.limit_denominator")

    @admitted("get numerator and denominator")
    def as_integer_ratio(self) -> (int, int):
        return _admitted("Fraction.as_integer_ratio")

    @admitted("create Fraction from float")
    def from_float(cls, value: float) -> Fraction:
        return _admitted("Fraction.from_float")

    @admitted("create Fraction from decimal")
    def from_decimal(cls, value) -> Fraction:
        return _admitted("Fraction.from_decimal")

    @admitted("greatest common divisor")
    def gcd(a: int, b: int) -> int:
        return _admitted("fractions.gcd")

# ── the admitted contract ────────────────────────────────────────────────────

ADMITTED_EXIT_STATUS = 125
"""The status an admitted call exits with; `formal/hostmods/subprocess.mojo` says why. 125 is INSIDE 0..255 and no exit code can be outside it, so this is a RESERVED nonzero status and the diagnostic on stdout is the channel that says "refused", not the number."""

def _admitted(what: str, *args) -> int:
    """Refuse to answer, naming the contract that would have to be trusted."""
    printf("fractions: %s is an ADMITTED contract on this target\n", what)
    printf("fractions: this image does not support arbitrary-precision rationals\n")
    printf("fractions: not computed, and no number here is a rational.\n")
    exit(ADMITTED_EXIT_STATUS)
    return 0

def _admitted_binop(what: str) -> auto:
    printf("fractions: %s is an ADMITTED contract on this target\n", what)
    printf("fractions: this image does not support arbitrary-precision rationals\n")
    printf("fractions: not computed, and no number here is a rational.\n")
    exit(ADMITTED_EXIT_STATUS)
    return 0

# Re-export for the module namespace
# The Fraction struct and its methods are all admitted