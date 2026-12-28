import re


def sub(pattern: str, repl: str, src: str) -> str:
    return re.sub(pattern, repl, src)


def main():
    for tp in ['T', 'mut']:
        p = rf'\bSelf\.{re.escape(tp)}\b'
        print(p)
        print(sub(p, 'Int', "a: Self.T, b: Self.mut"))
        q = rf'(?<!\.)\b{re.escape(tp)}\b(?![ \t]*=(?!=))'
        print(q)
        print(sub(q, 'Int', "a: T, mut self, x.mut = T"))
        print([(m.start(), m.end()) for m in re.finditer(rf'\b{re.escape(tp)}\s+(?=\bself\b)', "a: T, mut self")])
        print(rf'\n{tp}\t', f'\n{tp}')
        print(rf'\d\w')
    print(sub(r'(\w+)=(\w+)', r'\2=\1', "a=b c=d"))


main()
