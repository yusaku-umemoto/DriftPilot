"""比較の中核(ADR-0015)。入口(CLI・GUI)から切り離した処理。一括比較(ADR-0016)は core.batch。

CONFIG_PLATFORMS(利用者が選べる config の系統)は、入口が core からだけ読み込めるように再公開している(GUI の機種の選択肢)。
AUTO_PLATFORM(機種を中身から決める指定 auto。ADR-0151)も同じ。

比較の部品(core.compare・core.config_facts・config_parser・diff_engine。hier_config・pydantic を読む)の名前は、
窓を作るまでに読まないよう、使うときに読む(下の __getattr__。ADR-0290 決定1)。使えば今までと同じ物が返る。
"""

import importlib
import sys
from types import ModuleType
from typing import TYPE_CHECKING, Any

from driftpilot.compare_parts import package_first
from driftpilot.core.batch import (
    KINDS,
    MANIFEST_SCHEMA_VERSION,
    MODES,
    BatchInterrupted,
    BatchProgress,
    BatchSummary,
    Job,
    JobInputError,
    JobResult,
    Manifest,
    ManifestError,
    SideSpec,
    overall_status,
    parse_manifest,
    request_for,
    run_batch,
    whole_outcome,
)
from driftpilot.core.batch_llm import (
    DEFAULT_MAX_TOTAL_DIFFS,
    BatchLlmPreview,
    PreviewJob,
    approved_payloads,
    combined_summary,
    final_results,
    gave_up_count,
    is_failed_with_payload,
    is_sendable,
    llm_preview,
    withhold,
)
from driftpilot.core.compare_all import (
    IN_WHOLE,
    MultiCompareOutcome,
    MultiStatus,
    PairJob,
    PairResult,
    PartnerCandidate,
    Unpaired,
    analyze_all,
    attach_whole_answer,
    compare_all,
    compare_splits,
    pair_devices,
    exclude_pair,
    is_error_output,
    exclude_segment,
    job_pair_results,
    pair_by_hand,
    partner_candidates,
    restore_excluded,
    sendable_outcome,
    sendable_pair,
    unpair,
    wants_all,
    whole_candidates,
    whole_holder,
    whole_pair_results,
    whole_sections,
)
from driftpilot.core.compare_all import overall_status as multi_overall_status
from driftpilot.core.log_view import LogDevice, LogSegment, log_devices
from driftpilot.core.masked_payload import MaskedPayload, masked_all, masked_single
from driftpilot.core.types import (
    SCHEMA_VERSION,
    AutoPlatform,
    Candidate,
    CompareCancelled,
    CompareError,
    CompareOutcome,
    CompareRequest,
    ComparisonExclusion,
    AddedCompares,
    Conversation,
    SideInput,
    SideSegmentation,
    SideSelection,
)
from driftpilot.llm_analyzer import LlmAnalysis, LlmRequest
from driftpilot.raw_keys import (
    ALGORITHMS,
    DEFAULT_RAW_OPTIONS,
    RAW_CONTEXT_DEFAULT,
    RAW_CONTEXT_MAX,
    MAX_PATTERNS,
    NO_DISABLED,
    Algorithm,
    RawDisabled,
    RawOptionProblem,
    RawOptions,
    RawOptionsError,
    Replacement,
    check_raw_options,
    enabled_options,
    options_from_plain,
    options_to_plain,
    prune_disabled,
)

if TYPE_CHECKING:  # 型の確かめと、配る形(PyInstaller)が中身をたどるための元の import。実行のときは下の __getattr__ が遅く読む
    from driftpilot.config_parser.family_hint import AUTO_PLATFORM
    from driftpilot.config_parser.platforms import CONFIG_PLATFORMS
    from driftpilot.core.compare import (
        SHOW_OUTSIDE_TABLE_REASONS,
        STAGES,
        analyze_compared,
        choose_platform,
        config_platform_used,
        llm_inputs,
        request_problem,
        run_compare,
    )
    from driftpilot.core.config_facts import FactsError, FactsOutcome, config_facts
    from driftpilot.diff_engine.raw import RawOptionsRecord
    from driftpilot.diff_engine.raw_moves import RawMove

# 名前 → それを持つ部品。使うときに読んで、このパッケージの名前として置く
_LAZY: dict[str, str] = {
    "AUTO_PLATFORM": "driftpilot.config_parser.family_hint",
    "CONFIG_PLATFORMS": "driftpilot.config_parser.platforms",
    "SHOW_OUTSIDE_TABLE_REASONS": "driftpilot.core.compare",
    "STAGES": "driftpilot.core.compare",
    "analyze_compared": "driftpilot.core.compare",
    "choose_platform": "driftpilot.core.compare",
    "config_platform_used": "driftpilot.core.compare",
    "llm_inputs": "driftpilot.core.compare",
    "request_problem": "driftpilot.core.compare",
    "run_compare": "driftpilot.core.compare",
    "FactsError": "driftpilot.core.config_facts",
    "FactsOutcome": "driftpilot.core.config_facts",
    "config_facts": "driftpilot.core.config_facts",
    "RawOptionsRecord": "driftpilot.diff_engine.raw",
    "RawMove": "driftpilot.diff_engine.raw_moves",
}


def __getattr__(name: str) -> Any:
    """遅く読む名前(_LAZY)を、初めて使うときに部品から読んで、このパッケージの名前として置く。"""
    module_name = _LAZY.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    package_first(module_name)  # 先読みと同時でも行き詰まらないよう、パッケージから先に読む(compare_parts)
    value = getattr(importlib.import_module(module_name), name)
    if name != "config_facts":  # config_facts は下の _Package の性質が返す(部品の名前と同じなので、置いても部品に上書きされる)
        globals()[name] = value
    return value


class _Package(ModuleType):
    """`config_facts` は部品(core/config_facts.py)の名前でも関数の名前でもある。部品が先に読まれても、この名前は関数を返す。

    部品を読み終えると import の仕組みが、このパッケージの `config_facts` に部品を置こうとする。それを受け取らず(何もしない)、
    読むときは必ず関数を返す(今までは、部品を読んだ後に関数を結んでいたので、いつも関数だった)。
    """

    @property
    def config_facts(self) -> Any:
        return importlib.import_module(f"{__name__}.config_facts").config_facts

    @config_facts.setter
    def config_facts(self, value: Any) -> None:
        pass


sys.modules[__name__].__class__ = _Package

__all__ = [
    "IN_WHOLE",
    "ALGORITHMS",
    "AUTO_PLATFORM",
    "CONFIG_PLATFORMS",
    "DEFAULT_MAX_TOTAL_DIFFS",
    "DEFAULT_RAW_OPTIONS",
    "RAW_CONTEXT_DEFAULT",
    "RAW_CONTEXT_MAX",
    "MAX_PATTERNS",
    "NO_DISABLED",
    "KINDS",
    "MANIFEST_SCHEMA_VERSION",
    "MODES",
    "SCHEMA_VERSION",
    "SHOW_OUTSIDE_TABLE_REASONS",
    "STAGES",
    "AutoPlatform",
    "BatchInterrupted",
    "BatchLlmPreview",
    "BatchProgress",
    "BatchSummary",
    "Candidate",
    "CompareCancelled",
    "CompareError",
    "CompareOutcome",
    "CompareRequest",
    "ComparisonExclusion",
    "AddedCompares",
    "Conversation",
    "FactsError",
    "FactsOutcome",
    "Job",
    "JobInputError",
    "JobResult",
    "LlmAnalysis",
    "LlmRequest",
    "LogDevice",
    "LogSegment",
    "Manifest",
    "MaskedPayload",
    "ManifestError",
    "MultiCompareOutcome",
    "MultiStatus",
    "PairJob",
    "PairResult",
    "PartnerCandidate",
    "PreviewJob",
    "Algorithm",
    "RawMove",
    "RawDisabled",
    "RawOptionProblem",
    "RawOptions",
    "RawOptionsError",
    "RawOptionsRecord",
    "Replacement",
    "SideInput",
    "SideSegmentation",
    "SideSelection",
    "SideSpec",
    "Unpaired",
    "analyze_all",
    "analyze_compared",
    "approved_payloads",
    "attach_whole_answer",
    "check_raw_options",
    "enabled_options",
    "choose_platform",
    "combined_summary",
    "compare_all",
    "compare_splits",
    "pair_devices",
    "config_facts",
    "config_platform_used",
    "final_results",
    "gave_up_count",
    "is_failed_with_payload",
    "is_sendable",
    "job_pair_results",
    "llm_inputs",
    "llm_preview",
    "log_devices",
    "masked_all",
    "masked_single",
    "multi_overall_status",
    "options_from_plain",
    "options_to_plain",
    "prune_disabled",
    "overall_status",
    "exclude_pair",
    "is_error_output",
    "exclude_segment",
    "pair_by_hand",
    "partner_candidates",
    "parse_manifest",
    "request_for",
    "restore_excluded",
    "request_problem",
    "run_batch",
    "run_compare",
    "sendable_outcome",
    "sendable_pair",
    "unpair",
    "wants_all",
    "whole_candidates",
    "whole_holder",
    "whole_outcome",
    "whole_pair_results",
    "whole_sections",
    "withhold",
]
