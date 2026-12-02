struct Point:
    var x: Int
    var y: Int

    def set_x(self, v: Int):
        self.x = v

    def get_x(self) -> Int:
        return self.x

    def get_y(self) -> Int:
        return self.y

def main(n) -> Int:
    var p = Point()
    p.set_x(3)
    p.set_x(4)
    return p.get_x() + p.get_y()
