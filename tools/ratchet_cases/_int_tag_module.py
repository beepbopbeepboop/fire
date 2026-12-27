def tag_of(name: str) -> int:
    h = 0
    i = 0
    while i < len(name):
        h = (h * 31 + ord(name[i])) & 0x7FFFFFFF
        i += 1
    return h
