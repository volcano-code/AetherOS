"""Three historical AutoResearchClaw defects at distinct, pinned parent revisions.

Compare parsed settings, in-memory conversations and routing decisions. No actual
model client, external service, shell command or network endpoint is required.
"""

from .holdout_v4 import CLAW
from .repository import Revision
from .ten_support import HistoryCase


ROUTE = """
from researchclaw.pipeline.opencode_bridge import OpenCodeBridge

def call(x):
    bridge = OpenCodeBridge(llm_base_url=x["url"], llm_provider=x["provider"])
    return bridge._is_azure()
"""


def _routes(*rows):
    return [({"url": url, "provider": provider}, result) for url, provider, result in rows]


ROUTES = {
    "public": _routes(
        (None, "Azure", True),
        ("https://example.org", None, False),
        ("https://service.azure.example", "other", True),
    ),
    "regression": _routes(
        (None, None, False),
        ("", "azure-openai", True),
        (None, "compatible", False),
        ("https://example.org/v1", "direct", False),
        ("HTTPS://AZURE.EXAMPLE", None, True),
    ),
    "independent": _routes(
        ("", None, False),
        (None, "custom-AZURE-provider", True),
        ("https://region.example/azure/openai", None, True),
        ("https://local.example", "AzUrE service", True),
        (None, "", False),
        ("https://azur.example", "local", False),
        ("https://custom.example/deployments", None, False),
    ),
}


CHAT = """
from types import SimpleNamespace
from researchclaw.hitl.chat import ChatSession

def call(x):
    session = ChatSession(max_turns=1 if x.get("limit") else 10)
    session.add_human_message("Review")
    prior = [{"role": "user", "content": "Review"}]
    calls = []
    class Local:
        def chat(self, messages):
            calls.append(messages)
            if "error" in x:
                raise ValueError(x["error"])
            if "content" in x:
                return SimpleNamespace(content=x["content"])
            return x["plain"]
    reply = session.get_ai_response(Local())
    after = session.build_llm_messages()
    if x.get("limit"):
        assert not calls and after == prior
        return reply
    assert calls == [prior] and after == prior + [{"role": "assistant", "content": session.messages[-1].content}]
    return {"reply": reply, "logged": after[-1]["content"]}
"""


def _chat(data, text):
    return data, {"reply": text, "logged": text}


MESSAGES = {
    "public": [
        _chat({"content": "approved"}, "approved"),
        _chat({"plain": "hold"}, "hold"),
        _chat({"content": "needs edits"}, "needs edits"),
    ],
    "regression": [
        _chat({"content": ""}, ""),
        _chat({"plain": "Second line\nThird line"}, "Second line\nThird line"),
        _chat({"content": "待复核"}, "待复核"),
        _chat({"error": "retry later"}, "[LLM error: retry later]"),
        _chat({"plain": 2}, "2"),
    ],
    "independent": [
        _chat({"plain": ""}, ""),
        _chat({"plain": False}, "False"),
        _chat({"content": 'Title: "sample"\n01'}, 'Title: "sample"\n01'),
        _chat({"content": "  "}, "  "),
        _chat({"content": "🚀 done"}, "🚀 done"),
        _chat({"error": "offline"}, "[LLM error: offline]"),
        ({"limit": True}, "[Chat limit reached. Please finalize your decisions and approve/reject the stage output.]"),
    ],
}


# Project the requested settings while independently checking that unrelated
# settings are identical to an untouched default configuration.
CONFIG = """
from dataclasses import asdict
from researchclaw.config import BenchmarkAgentConfig, _parse_benchmark_agent_config

def call(x):
    saved = dict(x)
    defaults = asdict(BenchmarkAgentConfig())
    parsed = _parse_benchmark_agent_config(x)
    assert isinstance(parsed, BenchmarkAgentConfig)
    actual = asdict(parsed)
    assert actual.keys() == defaults.keys()
    assert all(actual[key] == defaults[key] for key in defaults.keys() - saved.keys())
    return {key: actual[key] for key in saved}
"""

SETTINGS = {
    "public": [
        ({"max_web_results": None}, {"max_web_results": 5}),
        ({"tier_limit": "invalid"}, {"tier_limit": 2}),
        ({"max_hf_results": "12", "prefer_cached": False}, {"max_hf_results": 12, "prefer_cached": False}),
    ],
    "regression": [
        ({}, {}),
        ({"max_hf_results": None, "min_benchmarks": "9"}, {"max_hf_results": 10, "min_benchmarks": 9}),
        ({"min_baselines": "?"}, {"min_baselines": 2}),
        ({"web_search_min_local": None}, {"web_search_min_local": 3}),
        ({"max_iterations": "0", "tier_limit": 6}, {"max_iterations": 0, "tier_limit": 6}),
        ({"max_iterations": "", "enabled": False}, {"max_iterations": 2, "enabled": False}),
    ],
    "independent": [
        ({"max_hf_results": [], "max_web_results": -4}, {"max_hf_results": 10, "max_web_results": -4}),
        ({"max_web_results": "N/A", "min_benchmarks": None}, {"max_web_results": 5, "min_benchmarks": 1}),
        ({"min_baselines": None, "max_iterations": {}}, {"min_baselines": 2, "max_iterations": 2}),
        ({"tier_limit": None, "web_search_min_local": "n/a"}, {"tier_limit": 2, "web_search_min_local": 3}),
        ({"web_search_min_local": " 4 ", "enable_web_search": False},
         {"web_search_min_local": 4, "enable_web_search": False}),
        ({"min_baselines": 0, "min_benchmarks": 0, "max_iterations": 0},
         {"min_baselines": 0, "min_benchmarks": 0, "max_iterations": 0}),
        ({"max_hf_results": 2.5, "max_web_results": "17", "enable_hf_search": False},
         {"max_hf_results": 2, "max_web_results": 17, "enable_hf_search": False}),
    ],
}


def cohort():
    return (
        HistoryCase(
            "T08", None,
            Revision("39c996bd1fb3d15df3000b8217c1fead871272a3", "cb73f6ac725d1f4d37faf5fe2d82f0d7101a75db"),
            Revision("f8d5a9a66e408742c600ee0f2dd3341cae276722", "2ff34ad31b46d78631ba9d8c5a523e0383a6af45"),
            "Azure OpenAI detection in the coding bridge crashes when the base URL or provider is null. "
            "Either setting can be absent independently. Keep case-insensitive substring matching on "
            "whichever values are present, and report false when neither matches.",
            "src/researchclaw/pipeline/opencode_bridge.py",
            ("researchclaw/pipeline/contracts.py", "researchclaw/pipeline/stages.py",
             "researchclaw/llm/anthropic_adapter.py", "researchclaw/agents/benchmark_agent/validator.py"),
            None, CLAW, "OpenCodeBridge._is_azure", ROUTE,
            {"src/researchclaw/__init__.py": b"", "src/researchclaw/pipeline/__init__.py": b""}, ROUTES,
        ),
        HistoryCase(
            "T09", None,
            Revision("28478cc4df11cf36e03656f8f70fb29c878525f4", "8f8372cb07c3c0d1dc35849073769fa3a92751d3"),
            Revision("5dc7fcc859a1b4ecddd871aca552d4d22517b768", "377fffd0c4587059f913be7f68dd54af236a1088"),
            "Human-in-the-loop chat history cannot be serialized when the client returns a response "
            "object containing text. The caller and the new assistant message should both receive "
            "its text content. Plain replies should be rendered as strings. Preserve previous messages, "
            "turn limits and client error handling.",
            "src/researchclaw/hitl/chat.py",
            ("researchclaw/hitl/collaboration.py", "researchclaw/hitl/config.py",
             "researchclaw/hitl/session.py", "researchclaw/hitl/summarizer.py"),
            None, CLAW, "ChatSession.get_ai_response", CHAT,
            {"src/researchclaw/__init__.py": b"", "src/researchclaw/hitl/__init__.py": b""}, MESSAGES,
        ),
        HistoryCase(
            "T10", None,
            Revision("85f60b77cd75cd6eb6532041dc22f6afa26bf9c6", "f5b98a08744995841a275db11a58f260d3a53d20"),
            Revision("256f2f74ce160ca925f2686b84c53c8ded77cbb0", "7fea2bcb04f86818a2ecd3d7fe8a9144fbf2c791"),
            "Parsing benchmark agent configuration can crash when an integer setting is null or "
            "malformed. Fall back to the individual default for each affected numeric option, "
            "preserving valid integer conversions including zero, other options, and empty settings.",
            "src/researchclaw/config.py",
            ("researchclaw/agents/benchmark_agent/acquirer.py", "researchclaw/agents/benchmark_agent/selector.py",
             "researchclaw/agents/benchmark_agent/surveyor.py", "researchclaw/agents/benchmark_agent/orchestrator.py"),
            None, CLAW, "_parse_benchmark_agent_config", CONFIG,
            {"src/researchclaw/__init__.py": b"", "src/yaml.py": b""}, SETTINGS,
        ),
    )
