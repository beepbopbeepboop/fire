# The self-built compiler decodes `\N{...}` with its own runtime's lookup.
import unicodedata

NAMES = ["BULLET", "bullet", "Latin Small Letter A", "CJK UNIFIED IDEOGRAPH-4E00",
         "HANGUL SYLLABLE GA", "SNOWMAN", "GRINNING FACE", "LATIN CAPITAL LETTER GHA",
         "LINE FEED", "NULL", "NBSP", "NO-BREAK SPACE", "ZWJ", "BYTE ORDER MARK",
         "VS1", "VS16", "VS17", "VS256", "vs20", "CARRIAGE RETURN", "DELETE",
         "no such name", "<control-000A>", "VS257", "VS0", "", "BULLET "]


def main():
    for name in NAMES:
        try:
            ch = unicodedata.lookup(name)
            print(name, ord(ch), len(ch))
        except KeyError as e:
            print(name, "KeyError", e)
    print("\N{BULLET} \N{LINE FEED}|\N{EN DASH}")


def imported_inside_the_function():
    import unicodedata
    print(unicodedata.lookup("SNOWMAN"))


main()
imported_inside_the_function()
