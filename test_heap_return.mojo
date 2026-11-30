"""Test heap-allocated container returns."""
import heap

def make_list() -> Pointer[UInt8]:
    """Allocate a list on the heap and return it."""
    var ptr = heap.heap_malloc(8 + 10 * 8)  # count + 10 elements
    # Manually initialize the list blob
    var count_ptr: Pointer[Int] = heap.list_count_ptr(ptr)
    count_ptr[0] = 0
    var elements: Pointer[Int] = heap.list_elements_ptr(ptr)
    elements[0] = 1
    elements[1] = 2
    elements[2] = 3
    count_ptr[0] = 3
    return ptr

def main() -> Int:
    var lst = make_list()
    var count_ptr: Pointer[Int] = heap.list_count_ptr(lst)
    var count: Int = count_ptr[0]
    print("List length:", count)
    var elements: Pointer[Int] = heap.list_elements_ptr(lst)
    var e0: Int = elements[0]
    var e1: Int = elements[1]
    var e2: Int = elements[2]
    print("Element 0:", e0)
    print("Element 1:", e1)
    print("Element 2:", e2)
    heap.heap_free(lst)
    return 0