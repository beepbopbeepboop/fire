# A string held in a mixed-type local is a box; every `re` entry point has to
# take the string out of it.
import re

def pick(flag: bool):
    text = 'alpha beta (void)'
    if flag:
        text = 3
    pat = 'a'
    if flag:
        pat = 4
    return text, pat

def run():
    text = 'alpha beta (void)'
    pat = 'a'
    if len(text) > 100:
        text = 3
        pat = 4
    print(re.sub('beta', 'gamma', text))
    print(re.sub(r'\bzzz\s+(?=\w)', '', text))
    print(re.sub(pat, 'A', text))
    print(re.sub('x', pat, 'x-x'))
    print(re.escape(text))
    print(re.findall(r'\w+', text))
    print(re.findall(pat, text))
    print(re.split(r'\s+', text))
    print(re.split(pat, text))
    print(re.split(r'[:=]', 'a: int = 3', 1)[0].strip())
    head = 'A & B, C | D'
    print([p.strip() for p in re.split(r'[&,|]', head) if p.strip()])
    for w in re.split(r'[^A-Za-z0-9_]+', 'List[Int, x_1]'):
        print(repr(w))
    for m in re.finditer(r'\w+', text):
        print(m.group(0))
    m = re.search(pat, text)
    print(m.group(0) if m else None)
    m = re.match(r'(\w+)', text)
    print(m.group(1) if m else None)
    r = re.compile(r'\w+')
    print(r.findall(text))
    print(r.sub('_', text))

run()
