"""LLM 解析(ADR-0018 / ADR-0019)。差分だけを送り、認証情報を表で伏せ、判定できない行は送らない。

入口(CLI / GUI)が client を組み立てて LlmRequest に入れ、core が analyze を呼ぶ。
core はキーも設定も知らない(ADR-0015 決定5)。openai は client を作るときにだけ読み込む(`llm` extra)。
"""

import importlib
import sys
from types import ModuleType
from typing import TYPE_CHECKING, Any

from driftpilot.llm_analyzer.api_error import ApiErrorText, for_display
from driftpilot.llm_analyzer.anthropic_client import DEFAULT_ANTHROPIC_BASE_URL, AnthropicMessagesClient
from driftpilot.llm_analyzer.approval import ApprovedPromptClient, PromptNotApproved
from driftpilot.llm_analyzer.cli_client import (
    CLAUDE_CODE_CLI,
    CLI_DEFAULT_MODEL,
    CLI_EFFORT_TIMEOUT_SECONDS,
    CLI_EFFORTS,
    CLI_FORMATS,
    CODEX_CLI,
    DEFAULT_CLI_TIMEOUT_SECONDS,
    CliClient,
)
from driftpilot.llm_analyzer.client import (
    LLMClient,
    LLMClientUnavailable,
    LLMConnectionError,
    LLMError,
    LLMResponseError,
    StreamingClient,
    StreamStopped,
    ask_with_deltas,
)
from driftpilot.llm_analyzer.connection_check import (
    CONNECTION_CHECK_PROMPT,
    ConnectionCheckResult,
    ShapedClient,
    send_connection_check,
)
from driftpilot.llm_analyzer.custom_http import (
    CUSTOM_AUTH_NONE,
    CUSTOM_AUTHS,
    CUSTOM_HTTP_JSON,
    CustomHttpJson,
    CustomProblem,
    ShapeNode,
    custom_problem,
)
from driftpilot.llm_analyzer.custom_http_client import CustomHttpJsonClient
from driftpilot.llm_analyzer.follow_up import same_sent_body
from driftpilot.llm_analyzer.openai_http_client import OpenAIApiKeyClient
from driftpilot.llm_analyzer.payload import DeviceCommand, WholeSection
from driftpilot.llm_analyzer.pair_suggestion import (
    MAX_PAIR_NAMES,
    PairReading,
    build_pair_prompt,
    file_name_refused,
    pair_prompt_parts,
    read_pair_answer,
)
from driftpilot.llm_analyzer.prompt import (
    BUILTIN_PROMPT_VERSIONS,
    DEFAULT_PROMPT_TEMPLATE,
    INCIDENT_PROMPT_TEMPLATE,
    PROMPT_MARKS,
    PROMPT_TEMPLATE_MAX_CHARS,
    PROMPT_VERSION,
    STATUS_PROMPT_TEMPLATE,
    check_prompt_template,
    normalize_newlines,
    prompt_version_of,
    template_for,
)
from driftpilot.llm_analyzer.prompt_parts import FILE_NAMES, InstructionEdit, PromptParts
from driftpilot.llm_analyzer.thinking import THINKING_CUT_NOTE, THINKING_MAX_CHARS, ThinkingBuffer
from driftpilot.llm_analyzer.types import (
    DEFAULT_MAX_DIFFS,
    DISABLED,
    LlmAnalysis,
    LlmReason,
    LlmRequest,
    Unsent,
    UnsentShape,
)
from driftpilot.llm_analyzer.wire import (
    AUTH_API_KEY,
    AUTH_BEARER,
    AUTH_HEADERS,
    DEFAULT_WIRE,
    THINKING_OFF,
    THINKING_VALUES,
    ThinkingParam,
    WireOptions,
    json_text,
    parse_json_text,
    wire_problem,
)

if TYPE_CHECKING:  # 型の確かめと、配る形(PyInstaller)が中身をたどるための元の import。実行のときは下の __getattr__ が遅く読む
    from driftpilot.llm_analyzer.analyze import analyze, analyze_whole
    from driftpilot.llm_analyzer.mask_patterns import MASK_PATTERNS, SECRET_WORDS, MaskPattern, masking_fingerprint
    from driftpilot.llm_analyzer.masking import Masker

# 比較の部品(diff_engine → hier_config・pydantic、config_parser、マスキングの表)を読む名前は、初めて使うときに読む(ADR-0290 決定1)。
# 名前 → それを持つ部品。GUI は窓を作るまでこの名前を使わない。使えば今までと同じ物が返る
_LAZY: dict[str, str] = {
    "analyze": "analyze",
    "analyze_whole": "analyze",
    "MASK_PATTERNS": "mask_patterns",
    "SECRET_WORDS": "mask_patterns",
    "MaskPattern": "mask_patterns",
    "masking_fingerprint": "mask_patterns",
    "Masker": "masking",
}


def __getattr__(name: str) -> Any:
    """遅く読む名前(_LAZY)を、初めて使うときに部品から読んで、このパッケージの名前として置く。"""
    module_name = _LAZY.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(f"{__name__}.{module_name}"), name)
    if name != "analyze":  # analyze は下の _Package の性質が返す(部品の名前と同じなので、置いても部品に上書きされる)
        globals()[name] = value
    return value


class _Package(ModuleType):
    """`analyze` は部品(analyze.py)の名前でも関数の名前でもある。部品が先に読まれても、この名前は関数を返す。

    部品を読み終えると import の仕組みが、このパッケージの `analyze` に部品を置こうとする。それを受け取らず(何もしない)、
    読むときは必ず関数を返す(今までは、部品を読んだ後に関数を結んでいたので、いつも関数だった)。
    """

    @property
    def analyze(self) -> Any:
        return importlib.import_module(f"{__name__}.analyze").analyze

    @analyze.setter
    def analyze(self, value: Any) -> None:
        pass


sys.modules[__name__].__class__ = _Package

__all__ = [
    "AUTH_API_KEY",
    "AUTH_BEARER",
    "AUTH_HEADERS",
    "BUILTIN_PROMPT_VERSIONS",
    "CLAUDE_CODE_CLI",
    "CLI_DEFAULT_MODEL",
    "CLI_EFFORTS",
    "CLI_EFFORT_TIMEOUT_SECONDS",
    "CLI_FORMATS",
    "CODEX_CLI",
    "CONNECTION_CHECK_PROMPT",
    "CUSTOM_AUTHS",
    "CUSTOM_AUTH_NONE",
    "CUSTOM_HTTP_JSON",
    "DEFAULT_ANTHROPIC_BASE_URL",
    "DEFAULT_CLI_TIMEOUT_SECONDS",
    "DEFAULT_MAX_DIFFS",
    "DEFAULT_PROMPT_TEMPLATE",
    "DEFAULT_WIRE",
    "DISABLED",
    "FILE_NAMES",
    "INCIDENT_PROMPT_TEMPLATE",
    "MASK_PATTERNS",
    "MAX_PAIR_NAMES",
    "PROMPT_MARKS",
    "PROMPT_TEMPLATE_MAX_CHARS",
    "PROMPT_VERSION",
    "SECRET_WORDS",
    "STATUS_PROMPT_TEMPLATE",
    "THINKING_CUT_NOTE",
    "THINKING_MAX_CHARS",
    "THINKING_OFF",
    "THINKING_VALUES",
    "AnthropicMessagesClient",
    "ApiErrorText",
    "ApprovedPromptClient",
    "CliClient",
    "ConnectionCheckResult",
    "CustomHttpJson",
    "CustomHttpJsonClient",
    "CustomProblem",
    "InstructionEdit",
    "LLMClient",
    "LLMClientUnavailable",
    "LLMConnectionError",
    "LLMError",
    "LLMResponseError",
    "LlmAnalysis",
    "LlmReason",
    "LlmRequest",
    "MaskPattern",
    "Masker",
    "OpenAIApiKeyClient",
    "PairReading",
    "PromptNotApproved",
    "PromptParts",
    "ShapeNode",
    "ShapedClient",
    "StreamStopped",
    "StreamingClient",
    "ThinkingBuffer",
    "ThinkingParam",
    "Unsent",
    "UnsentShape",
    "DeviceCommand",
    "WholeSection",
    "WireOptions",
    "analyze",
    "analyze_whole",
    "ask_with_deltas",
    "build_pair_prompt",
    "check_prompt_template",
    "custom_problem",
    "file_name_refused",
    "for_display",
    "json_text",
    "masking_fingerprint",
    "normalize_newlines",
    "pair_prompt_parts",
    "parse_json_text",
    "prompt_version_of",
    "read_pair_answer",
    "same_sent_body",
    "send_connection_check",
    "template_for",
    "wire_problem",
]
