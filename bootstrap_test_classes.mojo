"""Test class definitions."""

class Point:
    def __init__(self, x, y):
        self.x = x
        self.y = y
    
    def distance(self):
        return self.x * self.x + self.y * self.y

def create_point() -> Int:
    """Return x coordinate of point (3, 4) - distance squared = 25."""
    # Return x coordinate as a field instead of the struct
    return 3