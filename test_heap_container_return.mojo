"""Test heap container return."""
import heap

def make_list() -> Pointer[UInt8]:
    """Return a heap-allocated list."""
    var ptr = heap.heap_malloc(8 + 3 * 8)
    heap.list_count_set(ptr, 0)
    var elements = heap.list_elements_ptr(ptr)
    elements[0] = 1
    elements[1] = 2
    elements[2] = 3
    heap.list_count_set(ptr, 3)
    return ptr

def make_list_v2() -> Pointer[UInt8]:
    """Return a heap-allocated list using list_alloc."""
    var ptr = heap.list_alloc(3)
    heap.list_append(ptr, 1)
    heap.list_append(ptr, 2)
    heap.list_append(ptr, 3)
    return ptr

def make_tuple() -> Pointer[UInt8]:
    """Return a heap-allocated tuple (same layout as list)."""
    var ptr = heap.heap_malloc(8 + 3 * 8)
    heap.list_count_set(ptr, 0)
    var elements = heap.list_elements_ptr(ptr)
    elements[0] = 10
    elements[1] = 20
    elements[2] = 30
    heap.list_count_set(ptr, 3)
    return ptr

def main() -> Int:
    var lst = make_list()
    var count: Int = heap.list_len(lst)
    print("make_list length:", count)
    var e0: Int = heap.list_get(lst, 0)
    var e1: Int = heap.list_get(lst, 1)
    var e2: Int = heap.list_get(lst, 2)
    print("elements:", e0, e1, e2)
    heap.heap_free(lst)
    
    var lst2 = make_list_v2()
    var count2: Int = heap.list_len(lst2)
    print("make_list_v2 length:", count2)
    heap.heap_free(lst2)
    
    var tup = make_tuple()
    var count3: Int = heap.list_len(tup)
    print("make_tuple length:", count3)
    var t0: Int = heap.list_get(tup, 0)
    var t1: Int = heap.list_get(tup, 1)
    var t2: Int = heap.list_get(tup, 2)
    print("elements:", t0, t1, t2)
    heap.heap_free(tup)
    
    return 0