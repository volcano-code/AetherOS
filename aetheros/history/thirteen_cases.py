"""Function-level differential fixtures. Driver snippets run only in the test container."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Case:
    issue: str
    rows: list
    driver: str


CASES = {
    "F01": Case(
        "Detect the better supported UNet prefix among model.diffusion_model. and model.model. "
        "from key counts (first wins ties). Require over five matches, otherwise use model.",
        [[a, b] for a, b in [(0, 1), (1, 9), (9, 1), (8, 8), (5, 0), (5, 5), (2, 6), (6, 5), (10, 4), (0, 0)]],
        """
a,b=x
return unet_prefix_from_state_dict({p+str(i):1 for p,n in zip(
    ('model.diffusion_model.', 'model.model.'),(a,b)) for i in range(n)})
"""),
    "F02": Case(
        "The conditioning percentages are inverted. Keep the caller's start and end, preserving metadata.",
        [[i, a, b] for i, (a, b) in enumerate([(0, 1), (.1, .8), (.5, .5), (.2, .6), (.9, 1),
                                               (.5, .5), (0, .5), (.3, .4), (.8, .8), (.5, .5)])],
        """
i,a,b=x
return set_range(None,[[i,{'tag':i}]],a,b)
"""),
    "F03": Case(
        "Hypertile crashes when only one divisor option is available. Use that option without sampling "
        "an empty range. Preserve the behavior with multiple choices.",
        [[v, m, n] for v, m, n in [(8, 4, 1), (7, 3, 4), (8, 2, 3), (12, 3, 2), (23, 2, 2),
                                   (1, 1, 1), (60, 4, 4), (10, 2, 1), (16, 9, 4), (16, 1, 5)]],
        """
global randint
def randint(low,high,size):
    if high<=low: raise ValueError
    return N(item=lambda:high-1)
return random_divisor(*x)
"""),
    "F04": Case(
        "A missing linked output during validation should give that input a one-element tuple "
        "containing None and continue processing the other inputs.",
        [[k, i] for i, k in enumerate(["a", "b", "ok", "ok", "c", "ok", "d", "e", "ok", "f"])],
        """
k,v=x
cls=N(INPUT_TYPES=lambda:dict(required={'y':None}))
data=get_input_data({'x':[k,0],'y':v},cls,'z',{'ok':[[v]]})
return [type(data['x']).__name__,data] if data else data
"""),
    "F05": Case(
        "An input-less node must execute exactly once with no arguments, including in list mode. "
        "Keep normal batching and interrupts.",
        [[i, i % 3 == 2, i % 2, i % 4 < 2] for i in range(12)],
        """
global nodes
i,has,list_mode,interrupt=x
calls=[]
nodes=N(before_node_execution=lambda:calls.append(1))
obj=N(INPUT_IS_LIST=list_mode,run=lambda **kw:[i,kw])
return [map_node_over_list(obj,{'a':[i,i+1]} if has else {},'run',interrupt),calls]
"""),
    "F06": Case(
        "3D masks already at rank five reach interpolation with an uninitialized variable. "
        "Use the original mask when no reshape is needed.",
        [[r, i+3] for i, r in enumerate([5, 5, 4, 4, 5, 4, 4, 5, 5, 5])],
        """
global torch,comfy
def mask(shape):
    return N(shape=shape,reshape=mask)
torch=N(nn=N(functional=N(interpolate=lambda x,**kw:x)))
comfy=N(utils=N(repeat_to_batch_size=lambda x,n:x.shape))
r,n=x
return reshape_mask(mask((1,)*(r-2)+(n,n+1)),(1,1,1,n,n+1))
"""),
    "F07": Case(
        "None is an empty field. Raise the same Exception as an empty string before stripping or "
        "length validation. Do not change valid strings.",
        [[s, i % 3 != 0, str(i)] for i, s in enumerate(["a", None, None, None, "  ", "ok", "abc", None, "d", None])],
        """
s,strip,name=x
try:
    return validate_string(s,strip,name,1 if strip else None,8)
except Exception as e:
    return [type(e).__name__,str(e)]
"""),
    "F08": Case(
        "Multi-dimensional indexing using a list of slices is deprecated. Support strict tensor "
        "backends requiring a tuple and retain the existing slice bounds.",
        [[i, i % 3 != 2] for i in range(10)],
        """
i,strict=x
class Tensor:
    def __getitem__(self,key):
        if strict and not isinstance(key,tuple): raise TypeError
        return [[s.start,s.stop] for s in key]
return dynamic_slice(Tensor(),[i,2],[3,i+1])
"""),
    "F09": Case(
        "A filename_prefix can include POSIX subdirectories. Determine the numeric suffix position "
        "using just the base name.",
        [[p, i+9] for i, p in enumerate(["dir/x", "deep/name", "abc", "a/b/c", "img", "foo/img",
                                         "x", "a/abc", "id", "sub/long"])],
        """
global filename_prefix
filename_prefix,n=x
return map_filename(filename_prefix.split('/')[-1]+'_'+str(n)+'_z.png')
"""),
    "F10": Case(
        "Several invalid outputs can produce the same failure reason. Report each reason once "
        "in the final error string.",
        [[n, str(i)] for i, n in enumerate([2, 4, 1, 0, 2, 1, 3, 7, 5, 1])],
        """
global nodes,validate_inputs
n,reason=x
nodes=N(NODE_CLASS_MAPPINGS={'A':N(OUTPUT_NODE=True)})
validate_inputs=lambda p,o:(False,'bad'+reason+(str(int(o)%2) if n>=5 else ''))
ok,error=validate_prompt({str(i):dict(class_type='A') for i in range(n)})
return [ok,sorted(line.strip() for line in error.splitlines())]
"""),
    "F11": Case(
        "A pending task can lack an output attribute. Return None in that case, otherwise preserve "
        "the first video URL when present.",
        [[i, i % 3] for i in range(12)],
        """
i,k=x
return get_video_url_from_task_status(N(id=i) if k==0 else N(output=[] if k==1 else ['url'+str(i)]))
"""),
    "F12": Case(
        "When candidates is None and promptFeedback is None or has no blockReason, "
        "raise ValueError instead of AttributeError or NotImplementedError. Preserve blocked responses.",
        [[i, i % 4] for i in range(12)],
        """
i,k=x
fb=None if k==0 else N(blockReason=k==3,blockReasonMessage=str(i))
cs=[N(content=N(parts=[N(text=str(i))]))] if k==2 else None
return [p.text for p in get_parts_by_type(N(candidates=cs,promptFeedback=fb),'text')]
"""),
    "F13": Case(
        "The fallback quality report is overconfident. Recommend revise in all cases. "
        "For positive thresholds reduce the score by two before clipping, otherwise use five.",
        [8, 4, 0, -2, 1, 3.5, 7.25, 10, 11, 20],
        """
global _utcnow_iso
_utcnow_iso=lambda:'fixed'
r=_default_quality_report(x)
return [r['score_1_to_10'],r['verdict'],r['criteria']]
"""),
    "F14": Case(
        "Human-readable status labels must be uppercase and hyphenated for all multiword statuses.",
        ["needs_review", "in_progress", "ok", "not_checked", "not_found", "a_b_c", "blocked", "x_y",
         "pending", "already-done"],
        """
header=dict(extraction_path='p',not_checked_count=0,package_fingerprint='abc')
check=dict(status=x,location='',id='i',family='A',signal_class='test',detail='d')
return render_human(dict(header=header,checks=[check])).splitlines()[-1]
"""),
    "F15": Case(
        "Include per_class failures as task.class_name.metric after aggregate failures. Missing status "
        "means measured. Skip pending tasks.",
        [[s, a, b] for s in [None, "measured", "pending"] for a in [False, True] for b in [False, True]],
        """
s,a,b=x
t=dict(task_name='job',aggregate_metric=dict(passed=a,metric='avg'),
       per_class=[dict(class_name='alpha',metric='recall',passed=b)])
if s: t['status']=s
return failed_tasks(dict(per_task=[t]))
"""),
    "F16": Case(
        "Only nonempty string manifest IDs may appear in the constraint index. Skip malformed IDs.",
        [1, "", "a", False, 7, [], ["x"], None, "m", "0", {}],
        """
global _iter_dicts
_iter_dicts=lambda xs:[i for i in xs or [] if isinstance(i,dict)]
return list(_build_manifest_constraint_index([{'manifest_id':x}]))
"""),
    "F17": Case(
        "Malformed claim entries should be skipped. Include only nonempty string claim IDs in the index.",
        [1, 2, "a", "", False, [], ["a"], True, None, "ok", {}, 3.5],
        """
global _iter_dicts
_iter_dicts=lambda xs:[i for i in xs or [] if isinstance(i,dict)]
c=x if isinstance(x,(list,dict)) else {'claim_id':x}
return sorted(_build_manifest_index([dict(manifest_id='m',claims=[c,{'claim_id':'z'}])])['m'])
"""),
    "F18": Case(
        "YAML frontmatter must support CRLF and a closing fence at EOF. Raise FrontmatterError for "
        "an unterminated opening fence or non-mapping data.",
        ["---\nx: 1", "---\n[]\n---\n", "plain", "---\na: b\n---\nbody", "---\na: 1\n---",
         "---\r\na: b\r\n---\r\n", "---\na", "---\n1\n---\n", "hi", "---\nx: 2\n---\n"],
        """
global yaml,FrontmatterError
FrontmatterError=type('FrontmatterError',(Exception,),{})
def load(s):
    if not s: return None
    if ':' not in s: return json.loads(s) if s!='a' else s
    k,v=s.split(':',1)
    return {k:v.strip()}
yaml=N(safe_load=load,YAMLError=ValueError)
return parse_frontmatter(N(read_text=lambda **kw:x))
"""),
    "F19": Case(
        "List subclasses must receive converted items too. Keep ignoring non-lists and unmatched keys.",
        [[i, i % 4] for i in range(12)],
        """
global formatter
formatter=lambda x:str(x)
i,k=x
items=type('Items',(list,),{})() if k<2 else ([] if k==2 else ())
return [handle_converted_lists(i,'b' if i==8 else 'a',[[('a',items)]]),items]
"""),
    "F20": Case(
        "The SDK no longer wraps output items in root. Read type and content directly from the item. "
        "Keep TypeError when no message is available.",
        [[i, i % 4] for i in range(12)],
        """
i,k=x
items=[N(type='meta')] if k==0 else ([] if k==1 else [N(type='message',content=[i])])
return get_message_content_from_response(None,N(output=items))
"""),
}
