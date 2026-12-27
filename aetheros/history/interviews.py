"""Timed, simulated questions grounded in a fixed public evidence snapshot."""

from dataclasses import asdict
import json
from time import monotonic_ns

from . import eighteen, scorecard
from .admission import require
from .admit_runner import fingerprint
from aetheros.workbench import long_agent


PROFILE = eighteen.MODEL
SNAPSHOT = "ee8048540dd4062540423eae90b2c96978e823688688e8834818ba2cd9b6d313"
TARGET = scorecard.EV / "interviews"
CARDS = {
    "A1": (
        "同一个 humanize 缺陷有两份补丁都通过了公开测试。各自是谁生成的？什么输入触发了错误？列出独立验收分母和结果，以及补丁怎样撤回。",
        "R4-23 的 humanize 已知缺陷需要空列表返回空串。两份都通过唯一公开项。人为反例把单元素也当成空列表，7 项独立检查中 1 项失败，禁止导出。Qwen3 受限编辑仅处理空列表，独立 7/7。下载后在新副本应用差异，复跑两组，再反向应用并比对原始摘要。原仓库不写入。",
    ),
    "A2": (
        "简历写了两个仓库有交付包。代表新仓库交付率吗？请区分开发时的尝试次数、成功包数、不同缺陷数、预留原生任务的提案与公开测试，以及真人样本。",
        "R4-23 共 11 次开发尝试，3 份成功包覆盖两仓两个已知缺陷。一次由人先提交错误补丁，再授权模型改正。R4-25C 的 N01–N06 是另选三仓六题，脚本模拟审批。6 项复现，1 项提案，0 项通过公开测试，独立验收未运行，交付 0/6。R4-26 真人审批和使用两组都未测。",
    ),
    "B1": (
        "开发集 E11、E07 和 E09 都成功了，哪题能说明模型相对规则的额外贡献？哪个成功是执行反馈挽回？分别解释依据。",
        "R4-22 的 E11 由模型生成去重表达式，避免控制网络重复加载，两组规则都失败。E07 规则公开通过但独立未过，模型修改执行失败后读公开反馈，在受限选项里调整 macOS 版本边界，独立 13/13。E09 禁用非阻塞传输，三组均通过，无额外贡献。这些均为开发题。",
    ),
    "B2": (
        "新增真实缺陷的盲测对照支持模型增益吗？说出编辑执行率、C 与 B 的独立成绩、净胜、公开通过的来源，并给出一条不能外推的理由。",
        "R4-25 的六仓 24 题只对模型隐藏答案。A 为词法规则，B 为混合检索规则，C 加 Qwen3 8B 及规则回退。C 的 56 次模型编辑有 12 次执行，约 21.4%。F09 和 F21 仅靠规则回退过公开检查，均在保留输入上失败。A/B/C 均独立 0/24，C 比 B 净增 0。小型 Python 函数选择偏差，同仓任务有关联，不能外推。",
    ),
}


def prompt(key, initial):
    question, facts = CARDS[key]
    text = (
        "项目摘要　AetherOS 是本地 Python 修复工作台，使用 Qwen3 8B、混合检索、"
        "工具调用和隔离验收。两个开源仓库有已复验的开发样板。开发集通过 10/12，新题表现不佳。"
        "\n考官追问　" + question
    )
    if initial is not None:
        text += "\n你的初答（仅供核对）　" + initial + "\n复核材料　" + facts
    return dict(
        system="你在模拟面试中扮演求职者。只根据提供的事实用中文口头回答，缺少证据时说清楚缺什么，"
        "不要虚构数字或用户。给出复核材料后请纠正初答。只输出 answer 字段，尽量在 170 个汉字内答完。",
        context=text,
        schema=dict(
            type="object",
            properties=dict(answer=dict(type="string")),
            required=["answer"],
            additionalProperties=False,
        ),
    )


def decode(_prompt, text, finish):
    if finish == "length":
        return "（达到输出限制，答复不完整）"
    answer = json.loads(text)
    require(
        set(answer) == {"answer"} and type(answer["answer"]) is str and answer["answer"].strip(),
        "invalid interview response",
    )
    return answer["answer"]


def client():
    instance = long_agent.transport(PROFILE)
    instance.decode = decode
    return instance


def on_time(row):
    turns = row["turns"]
    require(
        len(turns) == 2
        and type(row["elapsed_ms"]) is int
        and row["elapsed_ms"] >= sum(t["elapsed_ms"] for t in turns) >= 0,
        "missing time",
    )
    return row["elapsed_ms"] <= 90_000


def verify(key, row):
    model = client()
    log = row["session"]
    require(
        row["key"] == key
        and row["snapshot"] == SNAPSHOT
        and row["profile"] == asdict(PROFILE)
        and row["material"] == fingerprint(CARDS[key])
        and log["arm"] == PROFILE.arm
        and log["removed"] is True
        and log["exited"] is True
        and row["on_time"] is on_time(row),
        "invalid simulation",
    )
    answer = None
    for turn in row["turns"]:
        require(turn["version"] == log["version"] == "0.13.4", "different runtime")
        answer = model.verify(prompt(key, answer), turn, PROFILE.arm)
    return dict(
        elapsed_ms=row["elapsed_ms"],
        on_time=row["on_time"],
        tokens=sum(t["usage"]["total_tokens"] for t in row["turns"]),
    )


async def practice(key):
    model = client()
    turns = []
    start = monotonic_ns()
    async with model.session(PROFILE.arm) as (complete, session):
        initial = None
        for _ in range(2):
            message = prompt(key, initial)
            reply = await complete(message)
            turns.append(reply)
            initial = model.verify(message, reply, PROFILE.arm)
    row = dict(
        key=key,
        profile=asdict(PROFILE),
        snapshot=SNAPSHOT,
        material=fingerprint(CARDS[key]),
        session=session,
        turns=turns,
        elapsed_ms=(monotonic_ns() - start) // 1_000_000,
    )
    row["on_time"] = on_time(row)
    return row


RECEIPTS = "6f493f005180c56fcad2b9c105a5ef199b5e87cb1e101137ba06e91b9706e396"
LESSONS = {
    "A1": "原缺陷由空列表触发，错误候选误伤的是单元素列表。模拟补答仍未区分两者，也没说明两个候选的来源。",
    "A2": "用不同缺陷数说明覆盖面。模拟补答遗漏同题重新提案，也没有讲清公开检查失败后独立验收未运行。",
    "B1": "模拟补答仍把 E11 说成反馈挽回。E11 首次执行就通过。E07 先有静态拦截，随后实际执行失败，才算用反馈挽回。",
    "B2": "模拟补答原样重复了初答。注意 12/56 衡量执行，0/24 衡量独立修复。两题公开通过都来自规则回退。",
}


def catalog(rows, snapshot):
    require(snapshot == SNAPSHOT and fingerprint(rows) == RECEIPTS, "wrong interview evidence")
    require(
        len({r["session"]["session_sha256"] for r in rows.values()}) == len(CARDS),
        "reused interview session",
    )
    return [
        dict(key=k, question=q, answer=a, lesson=LESSONS[k], **verify(k, rows[k]))
        for k, (q, a) in CARDS.items()
    ]
