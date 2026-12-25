"""Public symptoms and isolated observation adapters, never sent as code to a model."""

from .thirteen_cases import Case

CASES = {
    "E01": Case(
        "Text tokenization encodes an end marker as ordinary characters and misses the start marker. Use start and end token IDs from the encoder vocabulary around each encoded text. Preserve zero padding for single strings and batches.",
        ["a", "ab", "", ["a", "b"], "cat", "dog", "red", "blue", ["test", ""], "xyz"],
        """
global torch,_tokenizer
_tokenizer=N(encoder={'<|startoftext|>':101,'<|endoftext|>':102},encode=lambda t:[ord(c) for c in t])
class Result(list):
    def __setitem__(self,pos,values):
        self[pos[0]][pos[1]]=values
torch=N(long=int,zeros=lambda n,m,dtype:Result([[0]*m for _ in range(n)]),tensor=list)
return ENTRY(x,22)
""",
    ),
    "E02": Case(
        "An invalid YAML frontmatter block is reported as missing. Distinguish malformed metadata with the malformed sentinel and diagnostic text. Preserve the body on valid mappings and keep unmarked content unchanged.",
        ["[", "{", "plain", "[]", "[1]", '{"name":"doc"}', "missing", '"txt"', "[2,", '{"x":3}'],
        r"""
global yaml,RE_FRONTMATTER,_SENTINEL_MALFORMED
RE_FRONTMATTER=re.compile(r"^---\n(.*?)\n---\n(.*)$",re.DOTALL)
_SENTINEL_MALFORMED=object()
yaml=N(safe_load=json.loads,YAMLError=ValueError)
fm,body=ENTRY(x if x in ('plain','missing') else '---\n'+x+'\n---\nnotes')
return ['invalid' if fm is _SENTINEL_MALFORMED else fm,body]
""",
    ),
    "E03": Case(
        "The constraint violation finding can have a null or empty rationale, breaking the report schema. Fall back to the existing default on empty or non-string judge explanations. Bound long explanations to 2000 characters including the truncation marker.",
        [None, "", "ok", 0, False, ["a"], "fine", {}, 25, 2001, 2100],
        """
global DRIFT_RULE_VERSION,_bounded_judge_rationale
DRIFT_RULE_VERSION='1'
def bound(s):
    if not isinstance(s,str):return ''
    suffix='…[truncated]'
    return s if len(s)<=2000 else s[:2000-len(suffix)]+suffix
_bounded_judge_rationale=bound
s='x'*x if type(x) is int and x>2000 else x
result=ENTRY(sentence={'sentence_text':'sample'},judge_result={'rationale':s},scoped_manifest_id='m',finding_id='f',judge_model='local',now_iso='today')
r=result["rationale"]
return [len(r),r[-40:]] if isinstance(r,str) else r
""",
    ),
    "E04": Case(
        "Decision parsing silently defaults to proceed on a missing verdict. Return None when the text contains no explicit decision keyword. Keep valid decisions unchanged.",
        [
            "",
            "No verdict",
            "PIVOT",
            "## Decision\n",
            "uncertain",
            "REFINE",
            "PROCEED",
            "## Decision\nREFINE",
            "later",
            "  ",
        ],
        "return ENTRY(x)",
    ),
    "E05": Case(
        "Metaclaw bridge configuration ignores warning lessons by default. The lesson to skill minimum severity should default to warning. Preserve explicit overrides and the max skills per run.",
        [[k, n] for k in (None, "critical", "error", "warning", "info") for n in (1, 4)]
        + [[None, 2], [None, 8]],
        """
global MetaClawBridgeConfig,MetaClawPRMConfig,MetaClawLessonToSkillConfig
MetaClawBridgeConfig=MetaClawPRMConfig=MetaClawLessonToSkillConfig=N
data=dict(max_skills_per_run=x[1])
if x[0] is not None:data['min_severity']=x[0]
result=ENTRY({'lesson_to_skill':data}).lesson_to_skill
return [result.min_severity,result.max_skills_per_run]
""",
    ),
    "E06": Case(
        "OpenAlex works show arXiv category codes as journal venues. Drop codes consisting of at least two lowercase ASCII letters then a dot and two uppercase letters. Preserve real venue names and trim whitespace.",
        [
            "cs.LG",
            "stat.ML",
            "Science",
            "cs.AI",
            "math.AG",
            " X ",
            "",
            "a.BC",
            "bio.XY",
            "JMLR",
            "CS.LG",
            "  econ.EM ",
        ],
        """
global Paper,_reconstruct_abstract
Paper=N
_reconstruct_abstract=lambda _: ''
return ENTRY({'title':'paper','primary_location':{'source':{'display_name':x}}}).venue
""",
    ),
    "E07": Case(
        "Black image workaround for macOS attention dtype upcasting expires on version 16. Apply it to every macOS release from 14.5 onward. Preserve the explicit override and the non-macOS path.",
        [
            [v, b]
            for v in ([16, 0], [16, 2], [15, 1], [14, 4], [14, 5], [17, 0], None, [18, 1])
            for b in (False, True)
        ],
        """
global args,torch,mac_version
args=N(force_upcast_attention=x[1])
torch=N(float16="half",float32="single")
mac_version=lambda:tuple(x[0]) if x[0] else None
return ENTRY()
""",
    ),
    "E08": Case(
        "Rotary embeddings get an extra singleton dimension on query and key tensors. Cosine and sine are already broadcast ready in the frequency pair. Keep both rotate half calculations without expanding dimensions.",
        [[i, i + 1, c, s] for i in range(1, 6) for c, s in ((1, 0), (0, 1))],
        """
global rotate_half
rotate_half=lambda v:-v
class Column:
    def __init__(self,value,expanded=False):self.value,self.expanded=value,expanded
    def unsqueeze(self,axis):
        assert axis==1
        return Column(self.value,True)
    def __rmul__(self,v):return Column(self.value*v,self.expanded)
    def __add__(self,other):return Column(self.value+other.value,self.expanded or other.expanded)
    def array(self):return [[self.value]] if self.expanded else [self.value]
return [t.array() for t in ENTRY(x[0],x[1],list(map(Column,x[2:])))]
""",
    ),
    "E09": Case(
        "Device memory transfers are unreliable in non-blocking mode. The support check should conservatively disable non-blocking transfers across all devices, including CPU and CUDA. Keep MPS disabled.",
        ["cpu", "cuda:0", "mps", "cuda:1", "cuda:3", "xpu", "mps:0", "cpu:1", "xpu:1", "cuda:2"],
        """
global is_device_mps
is_device_mps=lambda d:d.startswith('mps')
return ENTRY(x)
""",
    ),
    "E10": Case(
        "Sampling omits the original conditioning arguments when forwarding to the cfg function. Supply cond and the effective uncond as keyword arguments. When the scale-one optimization is active use the suppressed value.",
        [[i, a, b] for i in (1, 2, 4) for a in (False, True) for b in ("warm", "cold")],
        """
global math,calc_cond_batch,cfg_function
import math
calc_cond_batch=lambda *args:[3,4]
cfg_function=lambda *args,**kw:[kw['cond'],kw['uncond']]
return ENTRY(None,0,0,'negative',x[2],x[0],{'disable_cfg1_optimization':x[1]})
""",
    ),
    "E11": Case(
        "Additional models for low VRAM conditioning load the same control network more than once if shared across positive and negative inputs. Deduplicate control nets before calling get_models. Preserve extra gligen models.",
        [
            [a, b]
            for a, b in [
                ([1], [1]),
                ([2, 2], [2]),
                ([1], [2]),
                ([3, 1], [1]),
                ([], [1]),
                ([2], [2, 3]),
                ([4, 4], []),
                ([], []),
                ([1, 2], [1, 2]),
                ([2, 3], []),
            ]
        ],
        """
global get_models_from_cond
class Net(int):
    def get_models(self):return [int(self)]
get_models_from_cond=lambda v,k:list(map(Net,v)) if k=='control' else [(0,10)]
return sorted(ENTRY(*x))
""",
    ),
    "E12": Case(
        "Mochi text encoder passes the requested runtime dtype over the stored T5 dtype, breaking quantized weights. Prefer dtype_t5 when non-null. Otherwise retain the requested dtype and preserve quantization metadata.",
        [[a, b] for a in ("fp16", "fp8", None) for b in ("fp32", "half", None, "fp8")],
        """
global MochiT5XXL
MochiT5XXL=N
result=ENTRY(x[0],'meta')(dtype=x[1])
return [result.dtype,result.model_options]
""",
    ),
}
