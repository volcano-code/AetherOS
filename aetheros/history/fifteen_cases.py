"""Reviewed public adapters for isolated function evaluation, never sent to the model."""

from .thirteen_cases import Case

CASES = {
    "B01": Case(
        "The CLI HITL adapter crashes with TypeError rendering a horizontal rule on Windows. It should use terminal size with a fallback of 80 columns and never draw wider than 80.",
        [22, 90, 1, 17, 64, 79, 80, 81, 140, None],
        """
global shutil
shutil=N(get_terminal_size=lambda fallback:N(columns=x if x is not None else fallback[0]))
return ENTRY()
""",
    ),
    "B02": Case(
        "Validate a passport from YAML. A missing literature_corpus field is silently accepted and non-mapping documents crash. Both must return a validation error. An explicit empty list is valid.",
        [
            {},
            {"title": "x"},
            {"literature_corpus": []},
            7,
            [],
            ["item"],
            "abc",
            {"a": 0},
            {"literature_corpus": 1},
            {"literature_corpus": [{}]},
        ],
        """
global yaml,_safe_load_yaml,_build_validator
import io
yaml=N(safe_load=lambda stream:x)
_safe_load_yaml=lambda path:(x,None)
_build_validator=lambda schema:N(iter_errors=lambda e:[])
class Path:
    def __str__(self):return 'passport'
    def open(self,*a,**kw):return io.StringIO('')
return len(ENTRY(Path(),{}))
""",
    ),
    "B03": Case(
        "OOM classification crashes when torch has no AcceleratorError. An out of memory message on a runtime error should be recognized regardless of case and unrelated failures must be false.",
        [
            [False, "bad", 0],
            [False, "out of memory", 0],
            [True, "other", 2],
            [False, "bad", 2],
            [False, "Out Of Memory", 5],
            [True, "OUT OF MEMORY", 0],
            [True, "x", 5],
            [True, "cuda out of memory", 7],
            [False, "shape", 1],
            [True, "oom", 1],
        ],
        """
global torch,ACCELERATOR_ERROR,OOM_EXCEPTION,discard_cuda_async_error
torch=N(AcceleratorError=RuntimeError) if x[0] else N()
ACCELERATOR_ERROR=RuntimeError
OOM_EXCEPTION=MemoryError
discard_cuda_async_error=lambda:None
exc=RuntimeError(x[1])
exc.error_code=x[2]
return ENTRY(exc)
""",
    ),
    "B04": Case(
        "Forcing patch weights on a loaded model raises TypeError during the reload decision. Reload only if forced and the lowvram patch counter reports a positive number.",
        [
            [True, 1],
            [True, 0],
            [False, 1],
            [True, 2],
            [False, 0],
            [True, 8],
            [False, 9],
            [True, 3],
            [False, 2],
            [True, 100],
        ],
        """
return ENTRY(N(model=N(lowvram_patch_counter=lambda:x[1])),x[0])
""",
    ),
    "B05": Case(
        "Flux tokenizer fails with AttributeError converting a token weight pair back into text. It should decode using its CLIP L tokenizer.",
        [
            [v, w]
            for v, w in [
                (7, 1),
                (9, 2),
                (0, 1),
                (3, 0),
                (4, -1),
                (9, 1),
                (77, 2),
                (8, 3),
                (1, 1),
                (999, 1),
            ]
        ],
        """
return ENTRY(N(clip_l=N(untokenize=lambda pair:'L:'+str(pair))),x)
""",
    ),
    "B06": Case(
        "Memory required for a loaded model is wrong after a device move. Compare the requested device with the actual loaded device, not a stale cached device. Return zero only when it is already resident.",
        [
            [a, b, c, n]
            for a, b, c, n in [
                (0, 1, 1, 20),
                (0, 1, 0, 40),
                (1, 1, 1, 30),
                (0, 0, 1, 60),
                (1, 0, 1, 100),
                (1, 0, 0, 60),
                (2, 1, 0, 10),
                (0, 2, 2, 50),
                (0, 1, 0, 9),
                (1, 0, 2, 70),
            ]
        ],
        """
a,b,c,n=x
return ENTRY(N(model=N(current_device=a,current_loaded_device=lambda:b),model_memory=lambda:n),c)
""",
    ),
}
