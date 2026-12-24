"""Historical defects. Each driver runs solely inside the offline test backend."""

from .thirteen_cases import Case

CASES = {
    "G01": Case(
        "References without an arxiv_id must skip resolution like manual entries. Preserve valid lookups.",
        [
            [i, a, m]
            for i, (a, m) in enumerate(
                [
                    (None, 0),
                    ("", 0),
                    ("1", 0),
                    ("3", 1),
                    (None, 1),
                    ("2", 0),
                    ("", 0),
                    (None, 0),
                    ("8", 0),
                    ("10", 0),
                ]
            )
        ],
        """
global _cached_verdict,_query_form,_resolve_arxiv_id_then_title
i,key,manual=x
log=[]
_query_form=lambda **kw: kw
def _cached_verdict(**kw):
    log.append(kw['citation_key'])
    return bool(i%2)
entry=dict(citation_key=str(i),obtained_via='manual' if manual else 'index')
if key is not None: entry['arxiv_id']=key
return [resolve_arxiv_unmatched(entry,None),log]
""",
    ),
    "G02": Case(
        "Any reference match must trigger the advisory. Low-scoring matches currently disappear.",
        [[i, v] for i, v in enumerate([0.1, 0.2, None, 0.8, 0.5, 0.9, 0.4, None, 0, 0.7])],
        """
global normalize,REFERENCE_PATTERNS,THRESHOLD
i,v=x
THRESHOLD=.5
normalize=lambda s:s
REFERENCE_PATTERNS=[] if v is None else [N(regex=re.compile('risk'),score=v,label='l',pattern_id=str(i))]
r=analyze_framing('risk')
return [r['trigger_advisory'],r['matched_pattern_ids'],r['matched_pattern_labels']]
""",
    ),
    "G03": Case(
        "Non-dictionary condition rows in experiment summaries should be skipped without dropping valid comparisons.",
        [
            [v, n]
            for v, n in [
                (None, 1),
                ("bad", 4),
                ({}, 1),
                ([], 1),
                (True, 3),
                (2, 4),
                ({}, 4),
                ("x", 1),
                (None, 5),
                ({}, 2),
            ]
        ],
        """
bad,v=x
def metrics(a):return {'metrics':{'score_mean':a}}
s={'baseline':metrics(3),'incomplete':bad,'proposed':metrics(v)}
return [a.split(':')[0] for a in _detect_result_contradictions({'condition_summaries':s})]
""",
    ),
    "G04": Case(
        "An empty weight selection should have no dtype (None), including unmatched prefixes.",
        [
            [n, p]
            for n, p in [
                (0, ""),
                (3, "missing"),
                (2, "a"),
                (3, "b"),
                (4, "x"),
                (0, "z"),
                (6, ""),
                (8, "b"),
                (1, "b"),
                (9, "a"),
            ]
        ],
        """
n,p=x
return weight_dtype({('b' if i%3==1 else 'a')+str(i):N(dtype=i%2) for i in range(n)},p)
""",
    ),
    "G05": Case(
        "Nvidia detection must return a boolean even when CUDA is absent or the CPU is selected.",
        [[s, v] for s in ["gpu", "cpu", "other"] for v in [None, "12", "13", ""]],
        """
global CPUState,cpu_state,torch
cpu_state,v=x
CPUState=N(GPU='gpu')
torch=N(version=N(cuda=v))
return is_nvidia()
""",
    ),
    "G06": Case(
        "Seeded CPU noise reuses the initial noise stream. Advance the CPU seed by one without changing GPU or unseeded calls.",
        [[d, v] for d in ["cpu", "cuda"] for v in [0, 1, None, 5, 21, 89]],
        """
global torch
d,seed=x
class Generator:
    def __init__(self,device): self.seed=None
    def manual_seed(self,v): self.seed=v
torch=N(device=lambda v:v,Generator=Generator,randn=lambda *a,**kw:getattr(kw['generator'],'seed',None))
return default_noise_sampler(N(device=d,size=lambda:1,dtype='f',layout='l'),seed)(1,2)
""",
    ),
    "G07": Case(
        "CPU mode must never probe or synchronize accelerators. Keep XPU and CUDA execution working.",
        [[s, i, c] for s in [True, False] for i in [False, True] for c in [True, False]],
        """
global is_intel_xpu,cpu_mode,torch
cpu,intel,cuda=x
calls=[]
cpu_mode=lambda:cpu
is_intel_xpu=lambda:intel
torch=N(xpu=N(synchronize=lambda:calls.append('xpu')),
        cuda=N(is_available=lambda:calls.append('probe') or cuda,synchronize=lambda:calls.append('cuda')))
synchronize()
return calls
""",
    ),
    "G08": Case(
        "On AMD hosts CPU device arguments must return False without querying GPU properties.",
        [[d, n] for d in ["cpu", "gpu", "other"] for n in [0, 2, 4, 8]],
        """
global is_amd,is_device_cpu,torch,cpu_mode
cpu_mode=lambda:False
d,n=x
def props(device):
    if device=='cpu': raise RuntimeError
    return N(gcnArchName='gfx1100' if device=='gpu' else 'unknown')
is_amd=lambda:True
is_device_cpu=lambda v:v=='cpu'
torch=N(cuda=N(get_device_properties=props))
return amd_min_version(d,n)
""",
    ),
    "G09": Case(
        "MPS text encoder loading needs to stay on the offload device even when free memory appears sufficient.",
        [[d, n] for d in ["mps", "cuda", "cpu"] for n in [2, 3, 1, 4, 10]],
        """
global is_device_mps,get_free_memory,mps_mode
mps_mode=lambda:False
d,n=x
is_device_mps=lambda v:v=='mps'
get_free_memory=lambda v:(8 if v!='cpu' else 4)*2**30
return text_encoder_initial_device(d,'cpu',n*2**30)
""",
    ),
    "G10": Case(
        "A broadcast mask with singleton axis 1 must stay intact on later chunks. Slice non-singletons normally.",
        [[n, i] for i in [2, 3, 0, 1] for n in [1, 5, 0]],
        """
global mask,query_chunk_size,q_tokens
n,i=x
class Mask:
    shape=(2,n,1)
    def __getitem__(self,key):return list(range(n))[key[1]]
mask=Mask() if n else None
query_chunk_size=2
q_tokens=5
r=get_mask_chunk(i)
return list(range(n)) if r is mask and mask is not None else r
""",
    ),
    "G11": Case(
        "Temporal overlap is capped at one even for large tiles. It must be at least one and at most half the compressed tile.",
        [
            [n, o, c]
            for n, o, c in [
                (64, 8, 2),
                (32, 4, 2),
                (8, 2, 2),
                (8, 1, 4),
                (64, 20, 4),
                (16, 2, 2),
                (6, 5, 1),
                (128, 16, 2),
                (32, 1, 1),
                (64, 0, 2),
            ]
        ],
        """
n,o,c=x
v=N(temporal_compression_decode=lambda:c,spacial_compression_decode=lambda:8,
    decode_tiled=lambda *a,**kw:N(shape=(1,),kw=kw))
img,=decode(None,v,{'samples':1},512,temporal_size=n,temporal_overlap=o)
return [img.kw['tile_t'],img.kw['overlap_t']]
""",
    ),
    "G12": Case(
        "UniPC short schedules choose too high a solver order. Reserve two timestep entries and cap order at three.",
        [[n, last] for last in [0, 0.1] for n in [3, 4, 5, 6, 9, 12]],
        """
global SigmaConvert,model_wrapper,UniPC
n,last=x
class Schedule(list):
    def clone(self): return Schedule(self)
SigmaConvert=lambda:N(marginal_alpha=lambda _:1)
model_wrapper=lambda *a,**kw:None
UniPC=lambda *a,**kw:N(sample=lambda *a,**kw:kw['order'])
return sample_unipc(N(predict_eps_sigma=None),1,None,Schedule([1]*(n-1)+[last]),None,False)
""",
    ),
}
