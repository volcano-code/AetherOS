"""Reviewable black-box adapters. ENTRY is supplied by the resolver during search."""

from .thirteen_cases import Case

CASES = {
    "C01": Case(
        "Code agent JSON parsing sometimes returns arrays or scalar values and later dictionary operations fail. Only decoded objects are usable. Treat other JSON as absent, including fenced responses.",
        [
            "[1,2]",
            "true",
            '{"a": 1}',
            "123",
            '"ok"',
            "[]",
            "{}",
            'reply {"count": 2}',
            "no data",
            "\x60\x60\x60json\n[3]\n\x60\x60\x60",
            "0",
            "false",
        ],
        "return ENTRY(x)",
    ),
    "C02": Case(
        "Flux conditioning raises KeyError if the optional pooled output is missing. Encoding ADM should return None when absent and preserve a supplied output.",
        [
            {},
            {"size": 5},
            {"pooled_output": 4},
            {"data": 0},
            {"n": 1},
            {"value": []},
            {"pooled_output": 0},
            {"pooled_output": None},
            {"pooled_output": [2, 3]},
            {"pooled_output": False},
        ],
        "return ENTRY(N(),**x)",
    ),
    "C03": Case(
        "Frontend manager rejects a version string with a leading v on the release tag. Accept such numeric tags while preserving their spelling, plain numbers and latest.",
        [
            "team/ui@v0.0.1",
            "dev/app@v12.10.7",
            "foo/web@latest",
            "a/b@v1.0.0",
            "a/b@7.8.9",
            "c/proj@v9.8.0",
            "team/ui@1.0.0",
            "x/abc-d@v2.10.11",
            "demo/gui@latest",
            "team/ui@v1.2.4",
        ],
        """
global argparse
import argparse
return ENTRY(None,x)
""",
    ),
    "C04": Case(
        "File extension filtering hides all files when the list of extensions is empty. An empty filter should allow every file. Keep sorted results and case insensitive matching.",
        [
            [["b", "a"], []],
            [["x.jpg"], []],
            [["a.png", "b"], [".png"]],
            [[], []],
            [["c.bin", "a.pth"], []],
            [["A.JSON"], [".json"]],
            [["a", "a"], []],
            [[".doc"], []],
            [["index.htm", "foo.HTML"], [".html"]],
            [["x"], [".png"]],
        ],
        "return ENTRY(*x)",
    ),
    "C05": Case(
        "When callers append to the filename list for a folder, later lookups include their changes. Reading file names must not expose mutable cache storage.",
        [
            [v, hit, append]
            for v in (["a"], [], ["x", "b"])
            for hit in (True, False)
            for append in (True, False)
        ],
        """
global cached_filename_list_,get_filename_list_,filename_list_cache
files,hit,append=x
entry=(list(files),{},0)
filename_list_cache={'demo':entry} if hit else {}
cached_filename_list_=lambda folder:filename_list_cache.get(folder)
get_filename_list_=lambda folder:entry
out=ENTRY('demo')
if append:out.append('extra')
return [out,ENTRY('demo')]
""",
    ),
    "C06": Case(
        "Looking up the full path of a filename under an unknown folder name raises KeyError. A missing folder should give the same absent result as a missing file.",
        [
            ["unknown", "a.png"],
            ["tmp", "b"],
            ["models", "found"],
            ["z", "found"],
            ["models", "other"],
            ["", "abc"],
            ["models", "dir/found"],
            ["files", "c"],
            ["preview", ""],
            ["models", "absent"],
        ],
        """
global folder_names_and_paths,os
import posixpath
folder_names_and_paths={'models':(['/data'],set())}
os=N(path=N(join=posixpath.join,relpath=posixpath.relpath,isfile=lambda path:path=='/data/found'))
return ENTRY(*x)
""",
    ),
}
