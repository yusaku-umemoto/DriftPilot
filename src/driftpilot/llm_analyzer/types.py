"""LLM 解析の要求と結果の型(ADR-0018 決定4〜7、ADR-0019 決定5)。

結果(LlmAnalysis)は CompareOutcome の別のフィールドに入る注釈で、差分の件数も内容も変えない。
送らなかった行は件数と行頭の形だけを持ち、値は持たない。記号(`<secret:N>`)と値の対応表は持たない。
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from driftpilot import i18n
from driftpilot.llm_analyzer.client import LLMClient
from driftpilot.llm_analyzer.prompt_parts import InstructionEdit, PromptParts

if TYPE_CHECKING:  # api_error は redact → payload → types を読む(循環を避けて型の注記だけ)
    from driftpilot.llm_analyzer.api_error import ApiErrorText
    from driftpilot.llm_analyzer.attachments import Attachment, AttachmentPlan
    from driftpilot.llm_analyzer.other_compare import OtherBlock, OtherCompares

# 値の元は driftpilot.llm_constants(画面のラベル「1 組あたり（既定 100 件）」も同じ値から作る。ADR-0167)
from driftpilot.llm_constants import DEFAULT_MAX_DIFFS, DEFAULT_MAX_PROMPT_CHARS, is_prompt_chars



@dataclass(frozen=True)
class SentCompare:
    """会話に足した別の比較 1 つ(REQ-449)。name は送った形の名前、diffs は送った差分の件数、full は全文も送ったか。"""

    name: str
    diffs: int
    full: bool


LlmStatus = Literal["done", "skipped"]
# 未実施の理由。分岐には status を使い、reason は表示用(docs/notes/req-13-core.md の列挙の区分)
LlmReason = Literal[
    "disabled",  # LLM 解析を頼まれていない
    "dry_run",  # 送信内容の確認だけ(送らない)
    "no_diff",  # 差分が無い(LLM を呼ばない)
    "no_structured_diff",  # 構造化比較が動いて 0 件(順番の違いなど)。行の差分はあっても送らない(ADR-0080 決定3)
    "nothing_to_send",  # 差分はあるが、送れる行が1件も無い(すべて判定不能)
    "no_api_key",  # API キーが無い
    "client_unavailable",  # 接続の実装が使えない(openai が入っていない)
    "not_configured",  # モデルが設定されていない
    "placeholder_base_url",  # 接続先に書き換える目印(<リソース名> など)が残っている(REQ-100 §5)
    "cli_not_found",  # CLI の形式で、CLI のプログラムが見つからない(REQ-102)
    "connection_error",  # 通信できない(タイムアウトを含む)
    "api_error",  # プロバイダがエラーを返した、または回答の形が違う
    "internal_error",  # 伏せる処理などの想定外の失敗(比較は止めない)
    # 一括比較の2段の送信(ADR-0031)。どれも送っていない
    "not_approved",  # 送信前の確認で送らないことにした(チェックを外した・「送らない」を選んだ)
    "changed_after_approval",  # 送ろうとした内容が、確認で承認した内容と違った
    "gave_up",  # API の失敗が続いたため、残りの組では呼ばなかった(ADR-0031 決定7)
    "over_total_limit",  # 送る差分の合計が全体の上限を超えた(ADR-0031 決定4)
    "cancelled",  # 送る前に中止した。transmitted が真なら、送った後に答えの途中で中止した(ADR-0157)
    "compare_failed",  # 比較の結果が失敗の組。送る内容ができていても送らない(REQ-27 §A-8b)
    "platform_conflict",  # 機種が自動で、変更前と変更後の判定が違った。送らない(ADR-0151 決定2)
    # 機種に Si-R を指定して、中身が FortiGate か Cisco 系と判定された。送らない(ADR-0161 の追記。REQ-222)。
    # core が送る文を作らずに結果へ直接入れるので、UnavailableReason には無い
    "platform_not_sir",
    # 「差分＋全文を送る」で、変更後の全文か全体が上限を超えた。全文も差分も送っていない(ADR-0158 決定5)
    "full_text_too_long",
    # 全文を付けないときも、送る文(ひな形・差分・前提)が設定の上限(max_prompt_chars)を超えた。何も送っていない
    # (ADR-0259 の追記 2026-12-09。detail の max_prompt_chars に使った上限)
    "prompt_too_long",
    # 毎回付ける前提の文に、伏せる対象か送れない行がある。送る文を作らず、送っていない(ADR-0172 決定4)。
    # core が送る文を作らずに結果へ直接入れるので、UnavailableReason には無い
    "premise_refused",
    # 比較の窓で全部の組をまとめて1回で送った。答えは本文の最初の組の行にある(ADR-0152 決定7。保存と出力の形だけで使う)
    "in_whole",
    # 添付のある送信が、承認の照合(ApprovedPromptClient の approved_attachments)を通っていなかった。送っていない
    # (添付は確認で見せてから送る。ADR-0276 決定5。REQ-411)
    "attachments_unconfirmed",
]
# client を作れない・渡さないときの理由(LlmRequest.unavailable)。not_approved と gave_up は一括比較が組ごとに入れ、
# compare_failed は skip_failed の要求で比較が失敗したときに core が入れる。
# platform_conflict は機種が自動で両側の判定が違ったときに core が入れる(ADR-0151 決定2)
UnavailableReason = Literal[
    "no_api_key",
    "client_unavailable",
    "not_configured",
    "placeholder_base_url",
    "cli_not_found",
    "not_approved",
    "gave_up",
    "compare_failed",
    "platform_conflict",
]
# whole は比較の窓で全部の組をまとめて1回で送った解析(ADR-0152 決定3)
LlmSource = Literal["structured", "raw", "show", "whole"]
UnsentKind = Literal["line", "pem_block"]
# 質問の節の「対象」の種類(REQ-312。名前は prompt.QUESTION_TARGET_NAMES)
QuestionTarget = Literal["structured", "show", "raw", "whole"]
_QUESTION_TARGETS = ("structured", "show", "raw", "whole")


# 利用者に見える誤りの文(日本語・英語。REQ-258)。鍵の組と差し込みの名前は両方で同じ。{value!r} は値の repr
_TEXTS_JA = {
    "max_diffs_invalid": "max_diffs は 1 以上の整数にしてください: {value!r}",
    "max_prompt_chars_invalid": "max_prompt_chars は 100,000 以上 2,000,000 以下の整数にしてください",
    "prompt_template_invalid": "prompt_template が使えません: {problem}",
    "extra_instruction_invalid": "extra_instruction は空でない文字列にしてください",
    "premise_invalid": "premise は空でない {max_chars} 文字以下の文字列にしてください",
    "no_client_reason": "client が無いときは unavailable に理由を入れてください",
    "instruction_edit_invalid": "instruction_edit は InstructionEdit にしてください",
    "question_invalid": "question は空でない文字列にしてください",
    "question_with_extra": "question と extra_instruction は同時に指定できません",
    "question_target_invalid": "question があるときは question_target を structured・show・raw・whole のどれかにしてください",
    "prefer_source_invalid": "prefer_source は structured か raw にしてください",
    "category_invalid": "category は空でない文字列にしてください",
    "raw_lines_invalid": "raw_lines は question があるときに、1 以上の整数か None の 2 つ組(少なくとも 1 つは整数)にしてください",
    "skip_structured_invalid": "skip_structured は question があるときに、0 以上の整数の空でない tuple にしてください",
    "skip_raw_invalid": "skip_raw は question があるときに、0 以上の整数の空でない tuple にしてください",
    "attachments_invalid": "attachments は Attachment の tuple にしてください",
    "attachment_target_invalid": "attachment_target は送り先の形の名前（空でない文字列）か None にしてください",
    "on_attachments_invalid": "on_attachments は呼び出せる物にしてください",
}
_TEXTS_EN = {
    "max_diffs_invalid": "max_diffs must be an integer of 1 or more: {value!r}",
    "max_prompt_chars_invalid": "max_prompt_chars must be an integer from 100,000 to 2,000,000",
    "prompt_template_invalid": "prompt_template cannot be used: {problem}",
    "extra_instruction_invalid": "extra_instruction must be a non-empty string",
    "premise_invalid": "premise must be a non-empty string of at most {max_chars} characters",
    "no_client_reason": "When there is no client, give the reason in unavailable",
    "instruction_edit_invalid": "instruction_edit must be an InstructionEdit",
    "question_invalid": "question must be a non-empty string",
    "question_with_extra": "question and extra_instruction cannot be given together",
    "question_target_invalid": "When question is given, question_target must be one of structured, show, raw and whole",
    "prefer_source_invalid": "prefer_source must be structured or raw",
    "category_invalid": "category must be a non-empty string",
    "raw_lines_invalid": (
        "raw_lines must be given with question, as a pair of integers (1 or more) or None, with at least one integer"
    ),
    "skip_structured_invalid": "skip_structured must be given with question, as a non-empty tuple of integers (0 or more)",
    "skip_raw_invalid": "skip_raw must be given with question, as a non-empty tuple of integers (0 or more)",
    "attachments_invalid": "attachments must be a tuple of Attachment",
    "attachment_target_invalid": "attachment_target must be the name of a destination format (a non-empty string) or None",
    "on_attachments_invalid": "on_attachments must be callable",
}
_T = i18n.choose(_TEXTS_JA, _TEXTS_EN)


@dataclass(frozen=True)
class LlmRequest:
    """入口が組み立てて core に渡す。client を作れなかったときは unavailable に理由を入れる。

    core は設定もキーも読まない(ADR-0015 決定5)。client は入口が作ったものをそのまま使う。
    """

    client: LLMClient | None = None
    unavailable: UnavailableReason | None = None
    max_diffs: int = DEFAULT_MAX_DIFFS
    # 送る文全体の上限(設定の [llm].max_prompt_chars。ADR-0259)。全文の上限は、ここから余白を引いた値。範囲は llm_constants
    max_prompt_chars: int = DEFAULT_MAX_PROMPT_CHARS
    dry_run: bool = False
    extra_secret_words: tuple[str, ...] = ()
    # 比較の結果が失敗(status=error)なら送らない(compare_failed)。一括比較の送る段で使う(REQ-27 §A-8b)
    skip_failed: bool = False
    # 指示文のひな形(利用者ごとの設定ファイルの [llm].prompt_template。None なら既定の文。ADR-0075)
    prompt_template: str | None = None
    # 利用者が解析の前に打った文(比較の画面の AI の面。REQ-206 / ADR-0148 決定6)。指示文の後ろに見出しを付けて足す。
    # None なら足さない(CLI・一括比較・wx・自動送信は足さない)。入口が check_typed_text で確かめてから入れる
    extra_instruction: str | None = None
    # 変更後の全文も送る(比較の窓の「差分＋全文を送る」。ADR-0158)。偽なら今と同じ文。CLI・一括比較・wx・自動送信は付けない。
    # show の比較でも足す(ADR-0182 決定2)
    include_after_text: bool = False
    # 秘密語を伏せて送る(比較の窓の AI の面の「秘密語を伏せて送る」。ADR-0270 決定2)。偽なら何も止めずに送る(PlainMasker。ADR-0287)。
    # CLI・一括比較・wx・自動送信は真のまま
    mask_secrets: bool = True
    # 利用者が毎回付ける前提の文(llm-premise.txt。ADR-0172)。None なら付けない。入口が設定から入れ(build_request)、
    # core が check_typed_text で確かめてから、指示文と打った文の間に入れる。表示しない(中身を repr に出さない)
    premise: str | None = field(default=None, repr=False)
    # 届いたところから答えの文字を受け取る(比較の窓。ADR-0157 決定5)。None なら今の ask で最後にまとめて受け取る。
    # 比べるとき・表示するときには使わない
    on_delta: Callable[[str], None] | None = field(default=None, compare=False, repr=False)
    # 届いたところから AI の考えの文字を受け取る(比較の窓。ADR-0169 決定1)。接続が streams_thinking を持つときだけ届く。
    # 比べるとき・表示するときには使わない。結果(LlmAnalysis)には入れない
    on_thinking: Callable[[str], None] | None = field(default=None, compare=False, repr=False)
    # API が返したエラーの文と待つ秒を受け取る(比較の窓の AI の面と CLI の compare --llm の標準エラー。ADR-0168 決定5)。
    # 利用者の秘密の語でもう一度掃除した後の値(api_error.for_display)だけが届く。結果(LlmAnalysis)には入れない
    on_api_error: "Callable[[ApiErrorText], None] | None" = field(default=None, compare=False, repr=False)
    # 組み立てた送る文を、指示・差分・全文の部分に区切って受け取る(比較の窓の送信前の確認。REQ-266)。
    # 比べるとき・表示するときには使わない。結果(LlmAnalysis)には入れない。受け取り口の失敗は握りつぶす
    on_prompt_parts: "Callable[[PromptParts], None] | None" = field(default=None, compare=False, repr=False)
    # 送信前の確認で直した部分(指示・質問・差分・全文。この1回の送信だけ。REQ-266・REQ-431)。None なら承認した文をそのまま送る(今と同じ)。
    # 直した差分・全文はマスキングの判定に通さず、打ったまま送る(ADR-0284 決定3)。表示しない(中身を repr に出さない)
    instruction_edit: InstructionEdit | None = field(default=None, repr=False)
    # 表示中の差分への質問(比較の窓・AI の窓。REQ-312 / ADR-0218 決定1〜4)。None なら今と同じ文。
    # question は利用者の質問の文(入口が check_typed_text で確かめてから入れる。表示しない)。あれば最初から入っている
    # 「質問」のひな形で送り(prompt_template は使わない)、extra_instruction とは同時に持てない
    question: str | None = field(default=None, repr=False)
    # 送る差分の種類(payload.source_of の prefer)。None なら今の決まり
    prefer_source: Literal["structured", "raw"] | None = None
    # 構造化差分をこのカテゴリだけにして送る(構造化比較のタブでカテゴリを絞っているとき)
    category: str | None = field(default=None, repr=False)
    # 質問の節の「対象」の名前の種類(prompt.QUESTION_TARGET_NAMES の鍵)
    question_target: QuestionTarget | None = None
    # 行の差分の質問の対象を 1 行だけにする(REQ-366 §6)。(変更前の行番号, 変更後の行番号)で、1 から数える。
    # 片側が無い行(削除・追加)はその側が None。question があるときだけ使える。None なら今と同じ(表示中の差分全部)
    raw_lines: tuple[int | None, int | None] | None = field(default=None, repr=False)
    # 表示中の差分への質問で送らない構造化差分の位置(REQ-389。構造化比較の表で隠した行)。structured.diffs の番号で、
    # show を表で比べたときは show.diffs の番号(0 から数える)。question があるときだけ使える。None なら今と同じ(送らないものは無い)
    skip_structured: tuple[int, ...] | None = field(default=None, repr=False)
    # 表示中の差分への質問で送らない行の差分の位置(REQ-391。単純比較の表で印の列の絞り込みで隠した行)。raw.diffs の番号
    # (show の結果なら show.raw.diffs の番号。0 から数える)。question があるときだけ使える。None なら今と同じ(送らないものは無い)
    skip_raw: tuple[int, ...] | None = field(default=None, repr=False)
    # 参考のファイルの添付(比較の窓の AI の面。ADR-0276 / REQ-411)。名前・中身を repr に出さない。空なら今と同じ。
    # 送り先に送れる物だけをファイルのまま接続の口に渡し、文字の添付も伏せずに送る文に入れる(analyze。見えない文字の行と PEM の塊だけは送らない)。
    # 添付があるときは、承認の照合(ApprovedPromptClient の approved_attachments)を通らない送信はしない(attachments_unconfirmed)
    attachments: tuple["Attachment", ...] = field(default=(), repr=False)
    # 添付の送り先の形(wire・cli_client の定数。llm_settings.build_request が settings.api_format から入れる)。
    # None(外の実装・client_factory を渡したとき)は、文字の添付だけ送れる扱い
    attachment_target: str | None = None
    # 送る前の確認に出す材料(AttachmentPlan: 送るファイル・文字の添付・送らない添付の名前と理由の種類)を受け取る。
    # 添付があるときだけ、on_prompt_parts と同じ所で呼ぶ。比べるとき・表示するときには使わない。受け取り口の失敗は握りつぶす
    on_attachments: "Callable[[AttachmentPlan], None] | None" = field(default=None, compare=False, repr=False)
    # ほかのタブの比較(REQ-449 / ADR-0294 決定4)。None なら今と同じ文。値・名前を repr に出さない
    others: "OtherCompares | None" = field(default=None, repr=False)
    # 組み立てた別の比較の節と集計を受け取る(送る前の確認と保存に使う)。受け取り口の失敗は握りつぶす
    on_others: "Callable[[OtherBlock], None] | None" = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        from driftpilot.llm_analyzer.attachments import Attachment  # attachments が client を読むため、使うときに読む

        if not isinstance(self.attachments, tuple) or any(not isinstance(item, Attachment) for item in self.attachments):
            raise ValueError(_T["attachments_invalid"])  # 文に中身を入れない
        if self.attachment_target is not None and (not isinstance(self.attachment_target, str) or not self.attachment_target):
            raise ValueError(_T["attachment_target_invalid"])
        if self.on_attachments is not None and not callable(self.on_attachments):
            raise ValueError(_T["on_attachments_invalid"])
        if self.skip_raw is not None:
            skip = self.skip_raw
            ok = (
                self.question is not None
                and isinstance(skip, tuple)
                and len(skip) >= 1
                and all(type(n) is int and n >= 0 for n in skip)
            )
            if not ok:
                raise ValueError(_T["skip_raw_invalid"])  # 文に中身を入れない
        if self.skip_structured is not None:
            skip = self.skip_structured
            ok = (
                self.question is not None
                and isinstance(skip, tuple)
                and len(skip) >= 1
                and all(type(n) is int and n >= 0 for n in skip)
            )
            if not ok:
                raise ValueError(_T["skip_structured_invalid"])  # 文に中身を入れない
        if self.raw_lines is not None:
            pair = self.raw_lines
            ok = (
                self.question is not None
                and isinstance(pair, tuple)
                and len(pair) == 2
                and all(n is None or (type(n) is int and n >= 1) for n in pair)
                and any(n is not None for n in pair)
            )
            if not ok:
                raise ValueError(_T["raw_lines_invalid"])  # 文に中身を入れない
        if self.question is not None:
            if not isinstance(self.question, str) or not self.question.strip():
                raise ValueError(_T["question_invalid"])  # 文に中身を入れない
            if self.extra_instruction is not None:
                raise ValueError(_T["question_with_extra"])
            if self.question_target not in _QUESTION_TARGETS:
                raise ValueError(_T["question_target_invalid"])
        elif self.question_target is not None and self.question_target not in _QUESTION_TARGETS:
            raise ValueError(_T["question_target_invalid"])
        if self.prefer_source is not None and self.prefer_source not in ("structured", "raw"):
            raise ValueError(_T["prefer_source_invalid"])
        if self.category is not None and (not isinstance(self.category, str) or not self.category):
            raise ValueError(_T["category_invalid"])
        if self.instruction_edit is not None and not isinstance(self.instruction_edit, InstructionEdit):
            # 文に中身を入れない
            raise ValueError(_T["instruction_edit_invalid"])
        # 無制限の経路を作らない(0 や負の数を受け付けない)
        if type(self.max_diffs) is not int or self.max_diffs < 1:
            raise ValueError(_T["max_diffs_invalid"].format(value=self.max_diffs))
        if not is_prompt_chars(self.max_prompt_chars):
            raise ValueError(_T["max_prompt_chars_invalid"])  # 文に値を入れない
        if self.prompt_template is not None:
            from driftpilot.llm_analyzer.prompt import check_prompt_template  # prompt がこのモジュールを読むため

            problem = check_prompt_template(self.prompt_template)
            if problem is not None:
                # 文にひな形の中身を入れない(理由の種類だけ)
                raise ValueError(_T["prompt_template_invalid"].format(problem=problem))
        if self.extra_instruction is not None and (
            not isinstance(self.extra_instruction, str) or not self.extra_instruction.strip()
        ):
            # 文に中身を入れない
            raise ValueError(_T["extra_instruction_invalid"])
        if self.premise is not None:
            # 上限は追加の質問の1つの上限と同じ値(premise.PREMISE_MAX_CHARS。core は premise を読まないので follow_up から取る)
            from driftpilot.llm_analyzer.follow_up import MAX_QUESTION_CHARS  # follow_up がこのモジュールを読むため

            if not isinstance(self.premise, str) or not self.premise.strip() or len(self.premise) > MAX_QUESTION_CHARS:
                # 文に中身を入れない
                raise ValueError(_T["premise_invalid"].format(max_chars=MAX_QUESTION_CHARS))
        if not self.dry_run and self.client is None and self.unavailable is None:
            raise ValueError(_T["no_client_reason"])


@dataclass(frozen=True)
class UnsentShape:
    """送らなかった行の形1つ。shape は行頭から最初の秘密語までで、値を含まない。

    kind が pem_block のときは、shape はブロックの開始行の形、count はブロック数、lines はブロックの行数の合計。
    """

    kind: UnsentKind
    scope: str
    shape: str
    count: int
    lines: int


@dataclass(frozen=True)
class Unsent:
    """送らなかったものの記録。

    lines:         送らなかった差分の行数(PEM ブロックの中の差分の行を含む)
    context_lines: 差分の前後の文脈・親の見出しのうち、送らなかった行数
    blocks:        送らなかった PEM ブロックの数
    shapes:        形ごとの件数(表に足す候補。ADR-0019 決定6)
    """

    lines: int = 0
    context_lines: int = 0
    blocks: int = 0
    shapes: list[UnsentShape] = field(default_factory=list)


@dataclass(frozen=True)
class LlmAnalysis:
    """LLM 解析の結果。status=skipped のときは reason に理由がある(黙って省略しない)。

    payload は送る内容(マスク後)。transmitted は実際に送ろうとしたか(dry_run や未実施では False)。
    detail はエラーの種類と HTTP の状態コードだけで、プロバイダの文面は持たない(キーの一部が載ることがあるため)。
    nondeterministic は常に True(同じ入力でも同じ回答にならない)。
    """

    status: LlmStatus
    reason: LlmReason | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    model: str | None = None
    asked_at: str | None = None
    nondeterministic: bool = True
    answer: str | None = None
    transmitted: bool = False
    payload: str | None = None
    source: LlmSource | None = None
    diff_total: int | None = None
    sent_diffs: int | None = None
    max_diffs: int | None = None
    truncated: bool = False
    unsent: Unsent | None = None
    masking_fingerprint: str | None = None
    secret_words: list[str] | None = None
    prompt_version: str | None = None
    # 秘密語を伏せて送る文を作ったか(ADR-0281 決定3)。伏せずに送る選択(LlmRequest.mask_secrets が偽。ADR-0270 決定2)で
    # 作った解析だけ偽。偽の答え・最初の依頼・やり取りは伏せる HTML の出力に入れない。保存には偽のときだけ書く(無ければ真)
    mask_secrets: bool = True
    # 伏せていない添付を付けて送ったか(REQ-423。ADR-0276 の追記 2026-12-12)。文字の添付の節を送る文に入れた・ファイルのままの
    # 添付を渡す形を作った解析だけ真(送らなかった結果も真。伏せる側に寄せる)。真の答え・最初の依頼・やり取りは伏せる HTML の出力に
    # 入れない。真偽だけで、添付の名前・数・SHA-256 は持たない。保存には真のときだけ書く(無ければ偽)
    attachments_sent: bool = False


DISABLED = LlmAnalysis(status="skipped", reason="disabled")
