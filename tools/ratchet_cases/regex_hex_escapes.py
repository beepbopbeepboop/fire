# `\xHH` / `\uHHHH` in a pattern name one character; the compiler's own
# NUL-spelling pattern relies on it.
import re

NUL = re.compile(r'\x00|\\x00')
print(NUL.sub('<N>', 'a_x0011 b\x00c d\\x00e'))
print(re.findall(r'[\x41-\x43]+', 'xxABCDx41'))
print(re.findall(r'\u0041\U00000042', 'u0041 AB'))
