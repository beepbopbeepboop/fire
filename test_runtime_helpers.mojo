import runtime_helpers
import heap

def main():
    # Test formal heap list functions
    var lst = runtime_helpers.mojo_list_alloc(10)
    if lst == 0:
        print("FAIL: allocation failed")
        return 1
    
    # Append some values
    runtime_helpers.mojo_list_append(lst, 10)
    runtime_helpers.mojo_list_append(lst, 20)
    runtime_helpers.mojo_list_append(lst, 30)
    
    # Check length
    var len = runtime_helpers.mojo_list_len(lst)
    print("Length:", len)
    
    # Get elements
    var e0 = runtime_helpers.mojo_list_get(lst, 0)
    var e1 = runtime_helpers.mojo_list_get(lst, 1)
    var e2 = runtime_helpers.mojo_list_get(lst, 2)
    print("Element 0:", e0)
    print("Element 1:", e1)
    print("Element 2:", e2)
    
    # Clear and check
    runtime_helpers.mojo_list_clear(lst)
    var len_after = runtime_helpers.mojo_list_len(lst)
    print("Length after clear:", len_after)
    
    # Free
    runtime_helpers.mojo_list_free(lst)
    
    return 0