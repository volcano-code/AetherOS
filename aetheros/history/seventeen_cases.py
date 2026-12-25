"""Reporter scenarios for real parent snapshots. Fixtures run only in the isolated runner."""

from .thirteen_cases import Case

CASES = {
    "D01": Case(
        "Building the experiment command breaks the bare python launcher alias by adding the working directory. Keep that alias unchanged, but still make relative interpreter paths absolute. Preserve the unbuffered option and script.",
        [
            [p, f]
            for p in ["python", "bin/python", "/opt/bin/python", "venv/py", "./py"]
            for f in ["a.py", "b.py", "dir/c.py"]
        ],
        """
global Path
from pathlib import PurePosixPath
class Path(PurePosixPath):
    @classmethod
    def cwd(cls):return cls('/job')
return ENTRY(N(config=N(python_path=x[0])),Path(x[1]))
""",
    ),
    "D02": Case(
        "Mark read fails loading corpus citation keys from a YAML passport. JSON files still work. Handle YAML and empty documents without dropping valid citation keys.",
        [[k, fmt] for k in ("one", "two", "three", "four") for fmt in ("yaml", "json", "empty")],
        r"""
global yaml
import io
key,fmt=x
obj={'literature_corpus':[{'citation_key':key},{}]}
raw={'yaml':'literature_corpus:\n  - citation_key: '+key+'\n  - {}','json':json.dumps(obj),'empty':''}[fmt]
yaml=N(safe_load=lambda f:obj if f.read() else None)
return sorted(ENTRY(N(open=lambda **kw:io.StringIO(raw))))
""",
    ),
    "D03": Case(
        "Image tiles produce far too many grid coordinates when overlap is high. Each stride should be at least one quarter of its tile dimension, rounded to the nearest integer. Keep edge alignment on both axes.",
        [
            [12, 8, 8, 8, 7],
            [8, 14, 8, 8, 8],
            [16, 8, 8, 8, 0],
            [16, 10, 12, 10, 12],
            [8, 12, 8, 8, 7],
            [18, 12, 14, 12, 13],
            [12, 8, 8, 8, 2],
            [20, 12, 10, 12, 5],
            [8, 8, 8, 8, 3],
            [13, 8, 8, 8, 8],
        ],
        "return ENTRY(*x)",
    ),
    "D04": Case(
        "CLIP vision image encoding passes a single three-dimensional image as a batch of rows to the processor. Supply a one-element list for a single image and leave already batched tensors unchanged.",
        [
            [4, 5, 3],
            [6, 8, 3],
            [2, 4, 5, 3],
            [1, 1, 3],
            [7, 9, 3],
            [3, 4, 5, 3],
            [9, 5, 3],
            [1, 8, 8, 3],
            [2, 3, 3],
            [4, 2, 2, 3],
        ],
        """
global torch
class Image:
    shape=x
    def __rmul__(self,n):return self
    def round(self):return self
    def int(self):return self
torch=N(clip=lambda value,a,b:value)
def process(images,return_tensors):
    return {'wrapped':isinstance(images,list),'shape':(images[0] if isinstance(images,list) else images).shape}
return ENTRY(N(processor=process,model=lambda **kw:kw),Image())
""",
    ),
    "D05": Case(
        "Printing the torch device name crashes on older CUDA versions where the allocator backend query is unavailable. Show the usual name and separator with a blank backend in that case. Preserve other device descriptions.",
        [
            [name, backend]
            for name in ("cuda:0", "cuda:1", "cpu", "cuda:2", "mps")
            for backend in (None, "native")
        ],
        """
global torch
name,backend=x
class Device:
    type=name.split(':')[0]
    def __str__(self):return name
def allocator():
    if backend is None:raise AttributeError()
    return backend
torch=N(cuda=N(get_device_name=lambda d:'GPU',get_allocator_backend=allocator))
return ENTRY(Device())
""",
    ),
    "D06": Case(
        "File info from the user manager has created and modified times in fractional seconds. Clients expect integer timestamps in milliseconds, truncated rather than rounded. Preserve the relative path and size.",
        [
            [1.25, 2.5],
            [0.7778, 1.3335],
            [0.0, 0.0],
            [3.5, 7.9],
            [1.23456, 0.0019],
            [80.0, 32.0],
            [17.125, 3.75],
            [0.0021, 0.9001],
            [5.4321, 9.8765],
            [1700000000.25, 1234.5],
        ],
        """
global os
import posixpath
os=N(sep='/',path=N(relpath=posixpath.relpath,getsize=lambda _:30,getmtime=lambda _:x[0],getctime=lambda _:x[1]))
return ENTRY('/root/sub/file','/root')
""",
    ),
    "D07": Case(
        "Zeroing conditioning fails when metadata contains a null pooled output. Preserve missing or null pooled data, zero real tensors and keep unrelated metadata intact.",
        [[i, k] for i in range(1, 5) for k in ("null", "absent", "tensor")],
        """
global torch
def zeros(v):
    if v is None:raise TypeError()
    return 0
torch=N(zeros_like=zeros)
v,kind=x
data={'tag':v}
if kind!='absent':data['pooled_output']=None if kind=='null' else v+1
return ENTRY(None,[[v,data]])
""",
    ),
    "D08": Case(
        "Splitting an image with alpha returns opacity instead of a transparency mask. Fully opaque and RGB images should have zero mask, transparent pixels should have one. Keep RGB channels intact.",
        [1.0, 0.0, 0.5, None, 0.25, 0.75, 0.125, 0.875, 0.375, 0.625],
        """
global torch
class Pixel:
    shape=(1,1,3 if x is None else 4)
    def __getitem__(self,key):return ([1,2,3]+([] if x is None else [x]))[key[-1]]
torch=N(ones_like=lambda v:1.0,stack=lambda items:items[0])
return ENTRY(None,[Pixel()])
""",
    ),
    "D09": Case(
        "Image alpha channel adjustment copies the last source color into a newly padded destination channel. Padded pixels must be fully opaque regardless of source color. Keep the equal-channel and trimming paths unchanged.",
        [
            [4, 3, 0.2],
            [4, 3, 0.5],
            [3, 3, 0.2],
            [4, 3, 0.0],
            [3, 4, 0.85],
            [4, 3, 0.75],
            [4, 4, 0.3],
            [4, 3, 0.8],
            [4, 3, 1.0],
            [4, 3, 0.125],
        ],
        """
global torch
class Channels:
    def __init__(self,data):self.data=data;self.shape=(len(data),)
    def __getitem__(self,key):
        v=self.data[key[-1]]
        return Channels(v) if isinstance(v,list) else v
    def __setitem__(self,key,v):self.data[key[-1]]=v
torch=N(nn=N(functional=N(pad=lambda a,p:Channels(a.data+[0.0]))))
a,b=ENTRY(Channels([0.4]*x[0]),Channels([x[2]]*x[1]))
return a.data,b.data
""",
    ),
    "D10": Case(
        "The DDIM scheduler stalls when more steps are requested than available sigma samples. Always advance at least one position while keeping the reversed schedule and final zero.",
        [[3, 5], [4, 6], [8, 4], [5, 9], [4, 4], [6, 8], [4, 2], [7, 15], [8, 2], [6, 3]],
        """
global torch
torch=N(FloatTensor=lambda v:v)
class Sigmas:
    calls=0
    def __len__(self):return x[0]
    def __getitem__(self,i):
        self.calls+=1
        if self.calls>x[0]:raise RuntimeError('no progress')
        return i
return ENTRY(N(model_sampling=N(sigmas=Sigmas())),x[1])
""",
    ),
}
