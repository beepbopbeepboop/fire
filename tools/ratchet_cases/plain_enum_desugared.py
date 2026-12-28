from enum import Enum

class Rg(Enum):
    A = 0
    B = 1

def main():
    print(Rg.A.value, Rg.B.name, len(list(Rg)))

main()
