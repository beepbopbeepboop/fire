from glob import glob
from os import getcwd
import heap

fn main():
    var cwd = getcwd()
    var pattern = heap.string_concat(cwd, "/*.mojo")
    var files = glob(pattern)
    print(len(files))