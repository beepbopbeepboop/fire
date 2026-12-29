# The extern's return-type rewrite: both strings come through `a or f()` and a
# dict value read, which self-built leaves them string boxes.
def csym(recorded, info):
    safe = recorded or info.get('name')
    signature = info['signature']
    s = str(signature)
    n = str(safe)
    at = s.find(n)
    if at >= 0:
        return 'char *' + ' ' + n + s[at + len(n):]
    return s


info = {'name': 'f_d719e0', 'signature': 'int64_t f_d719e0 (char * name)', 'n': 1}
print(csym(None, info))
print(csym('f_d719e0', info))
