"""Explore six fixed synthetic programs. Only replay their pre-recorded line events."""

from hashlib import sha256
import json
from pathlib import Path

from aetheros.workbench.causal_evidence import Profile
from .admission import require
from .admit_runner import fingerprint

PATH = Path(__file__).resolve().parents[2] / "docs/evidence/r5-03/paths.json"
SHA = "afecc23fc20a0d26bad250ca58931525e001bfa333ae440e84091927b425d5a3"
EXAMPLES = {
    "exception": (
        "捕获异常后，为什么仍然失败？",
        "A:9",
        "缺少 count 时，A:3 的 KeyError 已被捕获。A:5 写入零，A:9 的整除在 finally 中再次抛出异常。沿分母的定义回查，能区分这两次异常。",
    ),
    "loop": (
        "循环为何跳过了最后一次加法？",
        "A:7",
        "约定是忽略非正数，遍历结束后再加十。A:7 的 break 使循环提前终止，剩余元素和 else 都被跳过。对照负数走 continue 的正常路径。",
    ),
    "match": (
        "零应该匹配哪个分支？",
        "A:3",
        "只有首项为正数时才应返回它。零和正数走同一路径。对照负数的失配路径，可以把检查范围缩到 A:3 的守卫条件。",
    ),
    "helper": (
        "相同的行轨迹能解释零值丢失吗？",
        "B:2",
        "这里 transform 指向 helper。零、None 和正数都经过同一行。B:2 的 or 同时接收零和 None，只有缺省输入应当使用默认值。",
    ),
    "generator": (
        "没有输出和输出一个空列表有什么差别？",
        "A:6",
        "空输入直接耗尽循环。A:6 仍产生一个空列表，调用方收集后得到 [[]]。期望 [] 表示没有任何产出。",
    ),
    "recursion": (
        "递归调用为什么丢了参数？",
        "A:4",
        "调用方传入的 keep 应一直保留到序列耗尽。A:4 的递归调用只传入缩短后的序列，keep 恢复为默认值。只测默认值发现不了这个问题。",
    ),
}
CASES = {
    "loop": (
        {
            "A": """def scan(values):
    total = 0
    for x in values:
        if x < 0:
            continue
        if x == 0:
            break
        total += x
    else:
        total += 10
    return total"""
        },
        "return scan(x)",
        [[2, 0, 4], [-1, 2]],
        [16, 12],
    ),
    "exception": (
        {
            "A": """def lookup(values):
    try:
        n = values["count"]
    except KeyError:
        n = 0
    else:
        n += 1
    finally:
        n = 10 // n
    return n"""
        },
        "return lookup(x)",
        [{}, {"count": 1}],
        [0, 5],
    ),
    "match": (
        {
            "A": """def first(items):
    match items:
        case [n, *tail] if n >= 0:
            return n
        case _:
            return -1"""
        },
        "return first(x)",
        [[0], [-3], [], [2]],
        [-1, -1, -1, 2],
    ),
    "helper": (
        {
            "A": """def caller(x):
    return transform(x)""",
            "B": """def helper(x=None):
    return x or 5""",
        },
        "return caller(x)",
        [0, None, 3],
        [0, 5, 3],
    ),
    "generator": (
        {
            "A": """def chunks(values):
    parts = []
    alias = parts
    for item in values:
        alias.append(item)
    yield parts"""
        },
        "return list(chunks(x))",
        [[], [3]],
        [[], [[3]]],
    ),
    "recursion": (
        {
            "A": """def terminal(seq, keep=False):
    if not seq:
        return keep
    return terminal(seq[1:])"""
        },
        "return terminal(*x)",
        [[[1, 2], True], [[1], False]],
        [True, False],
    ),
}


def examples():
    raw = PATH.read_bytes()
    require(sha256(raw).hexdigest() == SHA, "different example traces")
    archive = json.loads(raw)
    result = []
    for name, (title, start, lesson) in EXAMPLES.items():
        sources, driver, inputs, expected = CASES[name]
        entry = archive[name]
        require(fingerprint(CASES[name]) == entry["case"], "changed example")
        obs = entry["observations"]
        p = Profile(
            sources, obs, [["value", v] for v in expected], name, aliases={"B": "transform"}
        )
        require(p.failed == [0] and start in p.paths[0], "unexpected example path")
        rows = []
        for index, (arg, v, want) in enumerate(zip(inputs, obs, expected, strict=True)):
            rows.append(
                dict(
                    arg=arg,
                    result=v["value"],
                    expected=want,
                    path=p.paths[index],
                    edges=[p.transitions[index].get(i) for i in range(len(p.paths[index]))],
                    failed=index in p.failed,
                )
            )
        detail = {}
        for site in sorted(set().union(*p.paths)):
            point = p.flow.points[site]
            detail[site] = dict(
                read=list(point.reads),
                write=list(point.writes),
                sources=sorted(p.dependencies.get(site, ())),
                calls=sorted(p.callees.get(site, ())),
                exceptions=sorted(p.exceptions.get(site, ())),
                origin=bool(p.origins.get(site)),
                signals=p.signals[site],
                omitted=p.omitted[site],
            )
        result.append(
            dict(
                key=name,
                title=title,
                lesson=lesson,
                start=start,
                sources=sources,
                driver=driver,
                rows=rows,
                detail=detail,
            )
        )
    return result
