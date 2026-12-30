# A stored field-bearing exception raised later keeps its class, message and instance.
class Refused(Exception):
    def __init__(self, msg):
        super().__init__(msg)
        self.code = 7

def main():
    errs = []
    for k in [1, 2]:
        try:
            if k == 1:
                raise Refused("first refusal " + str(k))
            raise RuntimeError("second " + str(k))
        except Exception as e:
            errs.append(e)
    try:
        e0 = errs[0]
        raise e0
    except Exception as z:
        print("got", z)

main()

def inner():
    try:
        raise Refused("again")
    except Exception as e:
        raise e

try:
    inner()
except Refused as r:
    print("typed", r.code, r)
