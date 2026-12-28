def build(cls: str, ordered: list):
    lines = []
    lines.append('%s__members = [%s]' % (cls, ', '.join('%s__%s' % (cls, n) for n in ordered)))
    lines += ['def %s__lookup(v) -> %s:' % (cls, cls)]
    return '\n'.join(lines)

def main():
    for i in range(3):
        print(build("Rg" + str(i), ["A", "B"]))

main()
