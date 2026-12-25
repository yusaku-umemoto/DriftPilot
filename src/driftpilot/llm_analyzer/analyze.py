"""LLM 解析の本体(ADR-0018 決定4・決定5)。core の工程 llm から呼ぶ。

差分(structured / raw / show)は読むだけで書き換えない。回答は LlmAnalysis に入り、比較の判定には使わない。
どの失敗でも例外を外へ出さず、status=skipped と理由を返す(比較は完走する)。
プロバイダの例外の文面は残さない(認証エラーの文面にキーの一部が載ることがあるため)。残すのは種類と状態コードだけ。
"""

import dataclasses
from collections.abc import Callable, Sequence
from datetime import datetime, timezone

from driftpilot import i18n
from driftpilot.diff_engine import CompareResult, RawCompareResult, ShowCompareResult
from driftpilot.llm_analyzer.api_error import ApiErrorText, for_display
from driftpilot.llm_analyzer.approval import ApprovedPromptClient, PromptNotApproved
from driftpilot.llm_analyzer.attachments import Attachment, AttachmentPlan, PickSource, plan_attachments
from driftpilot.llm_analyzer.client import (
    LLMConnectionError,
    LLMResponseError,
    StreamStopped,
    accepts_files,
    ask_with_attachments,
    ask_with_deltas,
)
from driftpilot.llm_analyzer.mask_patterns import masking_fingerprint
from driftpilot.llm_analyzer.masking import Masker, PlainMasker, make_masker, normalize_words
from driftpilot.llm_analyzer.follow_up import check_typed_text, prompt_too_long
from driftpilot.llm_analyzer.question_shape import narrow_for_question, shape_of
from driftpilot.llm_analyzer.other_compare import (
    OVER_DIFFS,
    OVER_FULL,
    OVER_PROMPT,
    OtherBlock,
    build_others,
    over_limit,
    refusal_detail,
)
from driftpilot.llm_analyzer.payload import (
    WHOLE_NAME_OMITTED,
    AfterText,
    DeviceCommand,
    WholeSection,
    build_after_text,
    build_payload,
    pick_body_lines,
    pick_lines,
    whole_body,
)
from driftpilot.llm_analyzer.prompt import (
    OTHERS_VERSION_SUFFIX,
    PROMPT_VERSION,
    QUESTION_PROMPT_TEMPLATE,
    QUESTION_TARGET_NAMES,
    QUESTION_VERSION_SUFFIX,
    WHOLE_DEVICES_VERSION_SUFFIX,
    WHOLE_VERSION_SUFFIX,
    after_text_section,
    build_prompt_span,
    diff_format_text,
    diff_region,
    pdf_pages_note,
    prompt_version_of,
    template_for,
    with_after_text,
    text_attachment_spans,
    text_attachments_section,
    with_extra_instruction,
    with_other_block,
    with_premise,
    with_question_span,
    with_text_attachments,
    with_whole_rules,
)
from driftpilot.llm_analyzer.prompt_parts import ATTACHMENT, DIFF, FULL, OTHER, QUESTION, InstructionEdit, PromptParts
from driftpilot.llm_analyzer.types import LlmAnalysis, LlmReason, LlmRequest, LlmSource
from driftpilot.llm_constants import full_text_limit


# 利用者に見える誤りの文(日本語・英語。REQ-258)。{value!r} は値の repr
_TEXTS_JA = {"max_total_diffs_invalid": "max_total_diffs は 1 以上の整数にしてください: {value!r}"}
_TEXTS_EN = {"max_total_diffs_invalid": "max_total_diffs must be an integer of 1 or more: {value!r}"}
_T = i18n.choose(_TEXTS_JA, _TEXTS_EN)


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def analyze(
    request: LlmRequest,
    *,
    structured: CompareResult | None,
    raw: RawCompareResult | None,
    show: ShowCompareResult | None,
    before_lines: Sequence[str],
    after_lines: Sequence[str],
    before_source: Sequence[str] | None = None,
    after_source: Sequence[str] | None = None,
    show_command: str | None = None,
    platform: str | None = None,
    clock: Callable[[], str] = _now,
) -> LlmAnalysis:
    """差分を伏せて送り、回答を注釈として返す。

    before_lines / after_lines は比較した区間の正規化後の全行(行単位の差分の行番号はこれを指す)。
    before_source / after_source は正規化前の全行で、PEM ブロックの範囲と祖先の行はこちらから求める(省略時は正規化後の行)。
    """
    sources = (before_source, after_source)
    try:
        result = _analyze(request, structured, raw, show, before_lines, after_lines, sources, clock, show_command, platform)
    except Exception as exc:  # noqa: BLE001 - 解析の失敗で比較を止めない(ADR-0018 決定4)
        result = LlmAnalysis(status="skipped", reason="internal_error", detail={"error_type": type(exc).__name__})
    return _marked(request, result)


def _marked(request: LlmRequest, result: LlmAnalysis) -> LlmAnalysis:
    """伏せずに送る要求(ADR-0270 決定2)の結果に、伏せていない印(mask_secrets=False)を付ける(ADR-0281 決定3)。

    送らなかった結果にも付ける(伏せる側に寄せる)。伏せる要求の結果はそのまま(印は既定の真)。
    """
    return result if request.mask_secrets else dataclasses.replace(result, mask_secrets=False)


def single_template_source(structured: CompareResult | None, show: ShowCompareResult | None) -> LlmSource | None:
    """1 組の比較で、ひな形を選ぶ「差分の種類」。show の構造化の比較を送るときだけ "show"、ほかは None(ADR-0146 決定6)。

    送る差分の種類は payload.source_of と同じ条件(構造化比較が無く、show の構造化の比較がある)で見る。
    _analyze と、比較の窓が「欄に入れる本文」を決めるときの共通の判定(別の決め方を作らない。REQ-410)。
    """
    if structured is None and show is not None and show.method in ("structured", "both"):
        return "show"
    return None


def whole_template_source(
    request: LlmRequest,
    sections: Sequence[WholeSection],
    unchanged: Sequence[str | DeviceCommand | None] = (),
) -> LlmSource | None:
    """まとめての比較で、ひな形を選ぶ「差分の種類」。本文に入れた組が全部 show のときだけ "show"、ほかは None(ADR-0152 決定5)。

    _analyze_whole と同じ引数で伏せる部品を作り、本文に入る組を決める(送る文は作らない。REQ-410)。
    """
    masker = make_masker(normalize_words(request.extra_secret_words), request.mask_secrets)
    whole = whole_body(sections, masker, request.max_diffs, unchanged=unchanged)
    return _whole_template_source(whole.kinds)


def _whole_template_source(kinds: Sequence[object]) -> LlmSource | None:
    """本文に入れた組の種類が全部 show なら "show"。種類は組の種類で見る(テンプレートが無く単純比較に戻った show の組も show)。"""
    return "show" if kinds and all(kind == "show" for kind in kinds) else None


def _analyze(
    request, structured, raw, show, before_lines, after_lines, sources, clock, show_command, platform=None
) -> LlmAnalysis:
    words = normalize_words(request.extra_secret_words)
    masker = make_masker(words, request.mask_secrets)  # 伏せずに送る選択(ADR-0270 決定2)
    # 使用中が既定で show の比較なら「状態の確認」の本文で送る(ADR-0146 決定6)。送らないときの版も同じ決まりで決める。
    # 送る差分の種類は payload.source_of と同じ条件(構造化比較が無く、show の構造化の比較がある)で先に見る
    show_compare = single_template_source(structured, show) == "show"
    question = request.question
    if question is not None:
        # 表示中の差分への質問(REQ-312)。使用中のプロンプトと「状態の確認」への入れ替えは使わず、質問のひな形で送る
        template = QUESTION_PROMPT_TEMPLATE
        version = PROMPT_VERSION + QUESTION_VERSION_SUFFIX
        structured, raw, show = narrow_for_question(structured, raw, show, shape_of(request))
    else:
        template = template_for(request.prompt_template, "show" if show_compare else None)
        version = prompt_version_of(template)
    common = {
        "max_diffs": request.max_diffs,
        "masking_fingerprint": masking_fingerprint().digest,
        "secret_words": list(words),
        "prompt_version": version if request.others is None else version + OTHERS_VERSION_SUFFIX,
    }
    payload = build_payload(
        structured=structured,
        raw=raw,
        show=show,
        before_lines=before_lines,
        after_lines=after_lines,
        before_source=sources[0],
        after_source=sources[1],
        masker=masker,
        max_diffs=request.max_diffs,
        include_after_text=request.include_after_text,
        show_command=show_command,
        platform=platform,
        prefer=request.prefer_source,
    )
    reason: LlmReason
    if payload is None:
        # 行の差分はあるが、構造化比較が動いて 0 件(順番の違いなど)なら送らない(ADR-0080 決定3)。
        # 行の差分を選んで聞いたとき(prefer が raw)は、行の差分が無いだけなので no_diff
        found_raw = raw is not None and raw.diffs and request.prefer_source != "raw"
        reason = "no_structured_diff" if found_raw else "no_diff"
        return LlmAnalysis(status="skipped", reason=reason, diff_total=0, sent_diffs=0, **common)
    built = {
        "source": payload.source,
        "diff_total": payload.diff_total,
        "sent_diffs": payload.sent_diffs,
        "truncated": payload.truncated,
        "unsent": payload.unsent,
        **common,
    }
    if payload.sent_diffs == 0:
        return LlmAnalysis(status="skipped", reason="nothing_to_send", **built)
    if (refused := _premise_refusal(request, words, built)) is not None:
        return refused
    prompt, diff_start, diff_end = build_prompt_span(
        source=payload.source,
        body=payload.body,
        diff_total=payload.diff_total,
        max_diffs=request.max_diffs,
        truncated=payload.truncated,
        unsent_lines=payload.unsent.lines,
        template=template,
    )
    # 差分の範囲(直せる。全文・質問の範囲もこの後に足す。REQ-266・REQ-431)。以降の文は後ろに足すだけなので、この位置は動かない
    spans = [(*diff_region(prompt, diff_start, diff_end), DIFF)]
    after_text = payload.after_text  # show の比較でも足す(ADR-0182 決定2)
    if after_text is not None:
        # 変更後の全文(ADR-0158 決定4・5)。上限を超えたら全文も差分も送らない(切り詰めない。送信前の確認にも進まない)
        # 上限は設定の送る文全体の上限から決まる(ADR-0259)。使った全文の上限は detail に残す(画面の文が使った数を出すため。版は上げない)
        full_limit = full_text_limit(request.max_prompt_chars)
        too_long = {"max_full_text_chars": full_limit}
        if len(after_text.body) > full_limit:
            return LlmAnalysis(status="skipped", reason="full_text_too_long", detail=too_long, **built)
        prompt = with_after_text(prompt, after_text)
        if prompt_too_long(prompt, request.max_prompt_chars):
            return LlmAnalysis(status="skipped", reason="full_text_too_long", detail=too_long, **built)
        spans.append((len(prompt) - len(after_text_section(after_text)), len(prompt), FULL))
    block: OtherBlock | None = None
    own_diffs, own_full = payload.sent_diffs, 0 if after_text is None else len(after_text.body)
    if request.others is not None:
        # ほかのタブの比較(REQ-449)。自分の差分と全文の後ろに、同じ masker で作る
        block, prompt, span, refused = _add_others(request, masker, prompt, built, own_diffs=own_diffs, own_full=own_full)
        if refused is not None:
            return refused
        spans.append((*span, OTHER))
    # 文字の添付(ADR-0276 決定4)は全文の節の後ろ、前提の前に入れる。下の長さの確かめは添付を入れる前の文で今までどおりに行い、
    # 添付を入れた後の全体を最後にもう一度見る
    extra = (
        pick_lines(
            structured=structured,
            raw=raw,
            show=show,
            before_lines=before_lines,
            after_lines=after_lines,
            masker=masker,
            max_diffs=request.max_diffs,
            before_source=sources[0],
            after_source=sources[1],
            show_command=show_command,
            prefer=request.prefer_source,
        )
        if request.attachments
        else ()
    )  # 手元でページを選ぶ材料にだけ足す単純比較の行(送る文には入れない)
    attachment_plan = _attachment_plan(request, _pick_source(request, payload.body, extra))
    attachment_items = _attachment_items(attachment_plan)
    before_attachments = prompt
    # 毎回付ける前提の文(ADR-0172 決定2)。全文の節の後ろ、打った文の前。送らない1回目にも入る(確認の全文と照合に同じ文が出る)
    prompt = with_premise(prompt, request.premise)
    if after_text is not None and request.premise is not None and prompt_too_long(prompt, request.max_prompt_chars):
        # 全文を付けたときは、前提を足した後の全体ももう一度見る(超えれば全文も差分も送らない)
        return LlmAnalysis(
            status="skipped",
            reason="full_text_too_long",
            detail={"max_full_text_chars": full_text_limit(request.max_prompt_chars)},
            **built,
        )
    if after_text is None and (refused := _too_long(request, prompt, built)) is not None:
        # 全文を付けないときも、ひな形・差分・前提だけで上限を超えたら送らない(ADR-0259 の追記 2026-12-09。確認にも進まない)。
        # 打った文・質問を足した後の長さは、今までどおり呼ぶ側(画面)が確かめる
        return refused
    if attachment_items:
        with_attachments = with_text_attachments(before_attachments, attachment_items)
        section = text_attachments_section(attachment_items)
        # 直せない範囲(伏せずに送る添付。添付ごとに 1 つ。REQ-431)
        spans += [(a, b, ATTACHMENT) for a, b in text_attachment_spans(attachment_items, len(with_attachments) - len(section))]
        prompt = with_premise(with_attachments, request.premise)
        if (refused := _too_long(request, prompt, built)) is not None:
            # 添付と前提を足した後が上限を超えたら、全文があるときもないときも送らない(添付の節は作ったので印は付ける)
            return _attachments_marked(attachment_plan, _with_others_detail(refused, block, own_diffs, own_full))
    # 利用者が解析の前に打った文(REQ-206)。前提の後ろに置く。送らない1回目にも入るので、送信前の確認の全文と送る直前の照合に同じ文が出る
    prompt = with_extra_instruction(prompt, request.extra_instruction)
    # 表示中の差分への質問の節(REQ-312)。前提の後ろ。extra_instruction とは同時に持たない。後ろに足すだけ。質問の文だけを QUESTION の部分(直せる)に区切る(REQ-431)
    if question is not None:
        prompt, asked = with_question_span(prompt, question, _question_target_name(request, masker))
        if asked is not None:
            spans.append((asked[0], asked[1], QUESTION))  # 質問の文だけの範囲(送る文を作るときに記録した位置。REQ-431)
    if block is not None and (refused := _too_long(request, prompt, built)) is not None:
        # 打った文・質問を足した後が上限を超えた。足したタブの件数と文字数を添えて送らない(REQ-449 §5)
        return _attachments_marked(attachment_plan, _with_others_detail(refused, block, own_diffs, own_full))
    return _send(request, prompt, built, clock, spans, attachment_plan)


def _add_others(
    request: LlmRequest, masker: Masker, prompt: str, built: dict, *, own_diffs: int, own_full: int
) -> tuple[OtherBlock, str, tuple[int, int], LlmAnalysis | None]:
    """ほかのタブの比較の節を足す(REQ-449 §4・§5)。返すのは (作った節, 足した文, 節の位置, 送らないときの結果)。

    1 つでも足せない(送れる行が無い・合わせた件数・全文・文全体が上限を超える)なら、何も送らない(切り詰めない)。
    理由は今ある種類で、detail の others に足したタブごとの件数と文字数を入れる。
    """
    assert request.others is not None
    block = build_others(masker, request.others)
    added, span = with_other_block(prompt, block.text)
    kind = over_limit(
        block, request.others, own_diffs=own_diffs, own_full_chars=own_full, max_prompt_chars=request.max_prompt_chars
    )
    if kind is None and prompt_too_long(with_premise(added, request.premise), request.max_prompt_chars):
        kind = OVER_PROMPT
    if kind is not None:
        reasons: dict[str, tuple[LlmReason, dict]] = {
            OVER_DIFFS: ("over_total_limit", {}),
            OVER_FULL: ("full_text_too_long", {"max_full_text_chars": full_text_limit(request.max_prompt_chars)}),
            OVER_PROMPT: ("prompt_too_long", {"max_prompt_chars": request.max_prompt_chars}),
        }
        reason, limit = reasons.get(kind, ("nothing_to_send", {}))
        detail = {**limit, "others": refusal_detail(kind, block, own_diffs=own_diffs, own_full_chars=own_full)}
        return block, added, span, LlmAnalysis(status="skipped", reason=reason, detail=detail, **built)
    if request.on_others is not None:
        try:
            request.on_others(block)
        except Exception:  # noqa: BLE001 - 受け取り口の失敗で比較を止めない
            pass
    return block, added, span, None


def _with_others_detail(result: LlmAnalysis, block: OtherBlock | None, own_diffs: int, own_full: int) -> LlmAnalysis:
    """ほかのタブを足した文が長すぎた結果に、足したタブごとの集計を入れる(block が無ければそのまま)。"""
    if block is None:
        return result
    detail = refusal_detail(OVER_PROMPT, block, own_diffs=own_diffs, own_full_chars=own_full)
    return dataclasses.replace(result, detail={**(result.detail or {}), "others": detail})


def _question_target_name(request: LlmRequest, masker: Masker) -> str:
    """質問の節の「対象」の名前(ADR-0218 決定4)。カテゴリの名前は判定(masker.judge)を通し、送れなければ省略の文にする。"""
    kind = request.question_target
    if kind == "structured" and request.category is not None:
        judged = masker.judge(request.category, ())
        name = judged.text if judged.text is not None else WHOLE_NAME_OMITTED
        return QUESTION_TARGET_NAMES["structured_category"].format(name=name)
    return QUESTION_TARGET_NAMES[kind]


def _too_long(request: LlmRequest, prompt: str, built: dict) -> LlmAnalysis | None:
    """送る文(打った文・質問を足す前)が設定の上限(max_prompt_chars)を超えたら送らない結果。超えなければ None(ADR-0259 の追記)。

    dry_run でも同じに止める(全文の上限と同じ。確認に進まない)。detail は使った上限だけ。
    """
    if not prompt_too_long(prompt, request.max_prompt_chars):
        return None
    return LlmAnalysis(
        status="skipped", reason="prompt_too_long", detail={"max_prompt_chars": request.max_prompt_chars}, **built
    )


def _premise_refusal(request: LlmRequest, words: Sequence[str], built: dict) -> LlmAnalysis | None:
    """前提の文が空か長すぎれば、送る文を作らずに返す結果(ADR-0172 決定4)。無い・送れるなら None。

    確かめは空と長さの上限だけ(check_typed_text。ADR-0287 決定1b。秘密語では止めない)。dry_run でも同じに止める(確認にも進まない)。
    payload は入れず、detail は理由の種類だけ(前提の中身は入れない)。
    """
    if request.premise is None:
        return None
    refused = check_typed_text(request.premise)  # 空と長さだけ(ADR-0287 決定1b)。words は呼び出し側との互換のために残す
    if refused is None:
        return None
    return LlmAnalysis(status="skipped", reason="premise_refused", detail={"refused": refused}, **built)


def _pick_source(request: LlmRequest, body: str, extra: Sequence[str] = ()) -> PickSource | None:
    """100 ページを超える PDF のページを選ぶ材料(ADR-0288 決定2)。送る差分の本文の行と、質問(無ければ打った文)。全文は使わない。

    添付が無ければ None(計算しない)。区切りの行(=== … ===)は材料にしない。
    extra は、送る差分が構造化のときに足す、同じ比較の単純比較の差分の行(payload.pick_lines。手元の材料だけで、送る文には入れない)。
    先に置く(コマンドの形の行なので)。
    """
    if not request.attachments:
        return None
    lines = (*extra, *pick_body_lines(body))  # 変わった行だけ(文脈の行・見出し・親の行は材料にしない)
    return PickSource(lines, request.question if request.question is not None else request.extra_instruction)


def _attachment_plan(request: LlmRequest, pick_from: PickSource | None = None) -> AttachmentPlan:
    """添付を、送り先に合わせて files・texts・refused に分ける(ADR-0276 決定3)。添付が無ければ空の計画。

    接続が添付の口を持つかは client で見る。dry_run(送らない確認の 1 回目)と client が無いときは、送り先の形(attachment_target)
    だけで見る(送る 2 回目と同じ分け方になる)。
    pick_from があれば、100 ページを超える PDF は、差分の行と質問で選んだページだけの PDF にする(ADR-0288。ページを選べないときは refused)。
    """
    if not request.attachments:
        return AttachmentPlan()
    client = request.client
    accepts = True if request.dry_run or client is None else accepts_files(client)
    return plan_attachments(request.attachments, request.attachment_target, accepts_files=accepts, pick_from=pick_from)


def _attachment_name(name: str) -> str:
    """文字の添付の名前。そのまま出す(伏せない。ADR-0276 の追記 2026-12-12)。見えない文字を含む名前だけ省略の文にする。"""
    return name if name.isprintable() else WHOLE_NAME_OMITTED


def pages_notes(files: Sequence[Attachment]) -> list[str]:
    """送るファイルのうち、選んだページだけの PDF の対応の 1 行(ADR-0288 決定4)。files の順。名前に見えない文字があれば省略の文にする。"""
    return [
        pdf_pages_note(_attachment_name(item.name), item.pick.original_pages, item.pick.pages)
        for item in files
        if item.pick is not None
    ]


def _attachment_items(plan: AttachmentPlan) -> list[tuple[str, AfterText]]:
    """文字の添付を、伏せずに送る行にする(ADR-0276 の追記 2026-12-12。差分と同じ masker は使わない)。

    伏せない判定(PlainMasker。ADR-0270 決定2 と同じ道)で変更後の全文と同じ道を通すので、秘密語の行もそのまま入り、
    記号の番号(`<secret:N>`)は使わない(差分・全文の番号は添付が無いときと同じ)。見えない文字の行・PEM ブロックも
    止めずにそのまま送る(ADR-0287。添付もマスキングの有無を問わず何も止めない。送らなかった行数は 0 になるので見出しに添えない)。
    """
    items: list[tuple[str, AfterText]] = []
    for item, note in zip(plan.picked, pages_notes(plan.files), strict=True):
        # 選んだページだけの PDF の対応の 1 行(ADR-0288 決定4)。文字の添付の前(files の順)。同じ「添付」の節に入れる
        items.append((_attachment_name(item.name), AfterText(note, 1, 0)))
    for item in plan.texts:
        lines = (item.text or "").splitlines()  # 比較の入力と同じ行の分け方
        items.append(
            (_attachment_name(item.name), build_after_text(before_lines=(), after_lines=lines, masker=PlainMasker()))
        )
    return items


def _attachments_marked(plan: AttachmentPlan | None, result: LlmAnalysis) -> LlmAnalysis:
    """伏せていない添付を付けて送った(作った)結果に印(attachments_sent=True)を付ける(ADR-0281 決定3 と同じ扱い)。

    文字の添付の節を入れた・ファイルのままの添付を渡す(渡す形を作った)ときに真。送らなかった結果(dry_run など)にも付ける
    (伏せる側に寄せる。_marked と同じ)。印は真偽だけで、名前・数・SHA-256 は持たない。
    """
    if plan is None or not (plan.files or plan.texts):
        return result
    return dataclasses.replace(result, attachments_sent=True)


def _attachments_confirmed(client: object) -> bool:
    """送る client が、添付の承認の照合(approved_attachments)を通っているか。"""
    return isinstance(client, ApprovedPromptClient) and client.approved_attachments is not None


def _send(
    request: LlmRequest,
    prompt: str,
    built: dict,
    clock: Callable[[], str],
    spans: Sequence[tuple[int, int, str]] = (),
    attachment_plan: AttachmentPlan | None = None,
) -> LlmAnalysis:
    """_send_prompt の結果に、添付の印(attachments_sent)を付ける(送らなかった結果にも付ける)。"""
    return _attachments_marked(attachment_plan, _send_prompt(request, prompt, built, clock, spans, attachment_plan))


def _send_prompt(
    request: LlmRequest,
    prompt: str,
    built: dict,
    clock: Callable[[], str],
    spans: Sequence[tuple[int, int, str]] = (),
    attachment_plan: AttachmentPlan | None = None,
) -> LlmAnalysis:
    """送る段(1組の解析と、全部の組をまとめた解析で共有する)。dry_run・client なし・承認と違う・中止・接続の失敗を同じ形にする。

    built は結果に入れる件数などの値(source・diff_total・sent_diffs・truncated・unsent と共通の値)。
    spans は送る文の中の区切る範囲(始まり, 終わり, 種類)。送信前の確認で指示・質問・差分・全文を直せるようにするために使う(REQ-266・REQ-431)。
    attachment_plan は添付の分け方(ADR-0276。REQ-411)。添付が無ければ None か空で、今の送り方のまま。
    """
    plan = attachment_plan or AttachmentPlan()
    parts = PromptParts.from_spans(prompt, spans)
    if request.on_prompt_parts is not None:
        try:
            request.on_prompt_parts(parts)
        except Exception:  # noqa: BLE001 - 受け取り口の失敗で比較を止めない
            pass
    if request.on_attachments is not None and request.attachments:
        try:
            request.on_attachments(plan)  # 送る前の確認に出す材料(送る物・送らない物の名前と理由の種類)
        except Exception:  # noqa: BLE001 - 受け取り口の失敗で比較を止めない
            pass
    if request.dry_run:
        return LlmAnalysis(status="skipped", reason="dry_run", payload=prompt, **built)
    client = request.client
    if client is None:
        return LlmAnalysis(status="skipped", reason=request.unavailable, payload=prompt, **built)
    model = _model_name(client)
    if request.attachments and not _attachments_confirmed(client):
        # 添付のある送信は、承認の照合(確認で見せたファイルの SHA-256)を通ったときだけ送る(ADR-0276 決定5)
        return LlmAnalysis(status="skipped", reason="attachments_unconfirmed", model=model, payload=prompt, **built)
    edit = request.instruction_edit
    if edit is not None:
        # 直した部分で送る(REQ-266 §3・REQ-431 §4)。組み立て直した文が確認に出した文と1字でも違えば(前提や差分が変わった)送らない。
        # 送る文は、画面から受け取った直せる部分(指示・質問・差分・全文)をつないだ文。直した差分・全文は、マスキングの判定に通さず
        # 打ったまま送る(ADR-0284 決定3)。組み立て直した差分は、照合(shown と同じか)にだけ使う
        composed = _compose_edit(parts, prompt, edit)
        if composed is None:
            return LlmAnalysis(status="skipped", reason="changed_after_approval", model=model, payload=prompt, **built)
        prompt = composed
    asked_at = clock()
    api_text = None  # API が返したエラーの文と秒(結果には入れず、on_api_error にだけ渡す。ADR-0168 決定5)
    try:
        # on_delta があり接続が流せるなら、届いたところから渡す(ADR-0157)。答えに入るのは全部届いた文字だけ
        if plan.files:
            answer = ask_with_attachments(client, prompt, plan.files, request.on_delta, request.on_thinking)
        else:
            answer = ask_with_deltas(client, prompt, request.on_delta, request.on_thinking)
    except PromptNotApproved:
        # 承認した内容と違うため、送る前に止めた(送っていない)
        return LlmAnalysis(status="skipped", reason="changed_after_approval", model=model, payload=prompt, **built)
    except StreamStopped:
        # 答えが届いている途中で中止した。途中の文字は答えに入れない(ADR-0157 決定3・決定8)
        return LlmAnalysis(
            status="skipped", reason="cancelled", model=model, asked_at=asked_at, transmitted=True, payload=prompt, **built
        )
    except LLMConnectionError as exc:
        reason, detail = "connection_error", {"error_type": type(exc).__name__}
    except LLMResponseError as exc:
        reason, detail = "api_error", {"error_type": type(exc).__name__, "status_code": exc.status_code}
        api_text = getattr(exc, "api_error", None)
    except Exception as exc:  # noqa: BLE001 - 入口が渡した実装の想定外の例外も、比較を止めない
        reason, detail = "api_error", {"error_type": type(exc).__name__}
    else:
        if not isinstance(answer, str):
            reason, detail = "api_error", {"error_type": "InvalidAnswer"}
        else:
            return LlmAnalysis(
                status="done", model=model, asked_at=asked_at, answer=answer, transmitted=True, payload=prompt, **built
            )
    _tell_api_error(request, api_text)
    return LlmAnalysis(
        status="skipped", reason=reason, detail=detail, model=model, asked_at=asked_at, transmitted=True, payload=prompt, **built
    )


def _compose_edit(parts: PromptParts, prompt: str, edit: InstructionEdit) -> str | None:
    """組み立て直した文(prompt)が確認に出した文(edit.shown)と同じなら、直せる部分(指示・質問・差分・全文)をつないだ文。違う・つなげないときは None。"""
    if prompt != edit.shown:
        return None
    try:
        return parts.compose(edit.parts)
    except ValueError:
        return None


def _tell_api_error(request: LlmRequest, api_text: object) -> None:
    """except の外で、利用者の秘密の語でもう一度掃除した文と秒を on_api_error に渡す(ADR-0168 決定3・5)。

    渡す先が無い・掃除して何も残らないときは呼ばない。呼んだ関数の例外は握りつぶす(解析の結果は変えない)。
    """
    if request.on_api_error is None or not isinstance(api_text, ApiErrorText):
        return
    shown = for_display(api_text, request.extra_secret_words)
    if shown is None:
        return
    try:
        request.on_api_error(shown)
    except Exception:  # noqa: BLE001 - 受け取り口の失敗で比較を止めない
        pass


def analyze_whole(
    request: LlmRequest,
    sections: Sequence[WholeSection],
    *,
    max_total_diffs: int,
    unchanged: Sequence[str | DeviceCommand | None] = (),
    clock: Callable[[], str] = _now,
) -> LlmAnalysis:
    """全部の組を1つの文にして1回で送る(比較の窓のまとめての比較。ADR-0152 決定3〜6・決定9)。

    sections は送ってよい組(比較の失敗・選択待ち・機種の判定の食い違いは呼ぶ側が外す)。unchanged は両側があって
    差分の無かった組のコマンド(最後の行に名前だけを載せる)。伏せる記号の表は全部の組で1つ(Masker を1つだけ作る)。
    送った件数の和が max_total_diffs を超えたら送らない(over_total_limit。数え方は core.batch_llm.llm_preview と同じ)。
    analyze と同じく、どの失敗でも例外を外へ出さない。結果の source は whole。
    """
    return analyze_whole_sent(request, sections, max_total_diffs=max_total_diffs, unchanged=unchanged, clock=clock)[0]


def analyze_whole_sent(
    request: LlmRequest,
    sections: Sequence[WholeSection],
    *,
    max_total_diffs: int,
    unchanged: Sequence[str | DeviceCommand | None] = (),
    clock: Callable[[], str] = _now,
) -> tuple[LlmAnalysis, tuple[int, ...]]:
    """analyze_whole と同じ解析と、送る文の本文に入れた組の sections の位置(送る文ができなかったときは空)。"""
    if type(max_total_diffs) is not int or max_total_diffs < 1:
        raise ValueError(_T["max_total_diffs_invalid"].format(value=max_total_diffs))
    try:
        analysis, sent = _analyze_whole(request, sections, max_total_diffs, unchanged, clock)
    except Exception as exc:  # noqa: BLE001 - 解析の失敗で比較を止めない(ADR-0018 決定4)
        analysis, sent = LlmAnalysis(status="skipped", reason="internal_error", detail={"error_type": type(exc).__name__}), ()
    return _marked(request, analysis), sent


def _analyze_whole(request, sections, max_total_diffs, unchanged, clock) -> tuple[LlmAnalysis, tuple[int, ...]]:
    words = normalize_words(request.extra_secret_words)
    masker = make_masker(words, request.mask_secrets)  # 伏せずに送る選択(ADR-0270 決定2)
    whole = whole_body(sections, masker, request.max_diffs, unchanged=unchanged)
    # 使用中が既定で、本文に入れた組の種類が全部 show なら「状態の確認」の本文(ADR-0152 決定5・ADR-0146 決定6)。
    # 種類は組の種類で見る(テンプレートが無く単純比較に戻った show の組も show。差分の形式 sources では見ない)
    all_show = _whole_template_source(whole.kinds) == "show"
    if request.question is not None:
        # 表示中の差分への質問(REQ-312)。質問のひな形で送る(全部 show でも「状態の確認」にしない)
        template = QUESTION_PROMPT_TEMPLATE
        version = PROMPT_VERSION + QUESTION_VERSION_SUFFIX
    else:
        template = template_for(request.prompt_template, "show" if all_show else None)
        version = prompt_version_of(template)
    common = {
        "max_diffs": request.max_diffs,
        "masking_fingerprint": masking_fingerprint().digest,
        "secret_words": list(words),
        "prompt_version": version
        + WHOLE_VERSION_SUFFIX
        + (WHOLE_DEVICES_VERSION_SUFFIX if whole.devices else "")
        + (OTHERS_VERSION_SUFFIX if request.others is not None else ""),
    }
    built = {
        "source": "whole",
        "diff_total": whole.diff_total,
        "sent_diffs": whole.sent_diffs,
        "truncated": whole.truncated,
        "unsent": whole.unsent,
        **common,
    }
    reason: LlmReason
    if not whole.sent:
        # 送る本文が無い(名前だけでは送らない。決定9)。理由は1組の解析と同じ種類
        if whole.found:
            return LlmAnalysis(status="skipped", reason="nothing_to_send", **built), ()
        reason = "no_structured_diff" if whole.structured_zero else "no_diff"
        return LlmAnalysis(status="skipped", reason=reason, diff_total=0, sent_diffs=0, **common), ()
    if whole.sent_diffs > max_total_diffs:
        # 全体の上限を超えたら1件も送らない(ADR-0031 決定4。打ち切って一部だけ送ることはしない)
        return LlmAnalysis(status="skipped", reason="over_total_limit", **built), ()
    if (refused := _premise_refusal(request, words, built)) is not None:
        return refused, ()
    prompt, diff_start, diff_end = build_prompt_span(
        source=whole.sources[0],
        body=whole.body,
        diff_total=whole.diff_total,
        max_diffs=request.max_diffs,
        truncated=whole.truncated,
        unsent_lines=whole.unsent.lines,
        template=template,
        diff_format=diff_format_text(whole.sources),
        sent_range=whole.sent_range,
        omitted=whole.omitted,
    )
    # 答える内容の決まりは送る文に入れる(確認の全文に出る)。見え方の決まり(LOOK_RULES)は本物の client が後ろに足す。
    # 前提の文(ADR-0172 決定2)は WHOLE_RULES の後ろ、打った文の前
    spans = [(*diff_region(prompt, diff_start, diff_end), DIFF)]  # 差分の範囲(直せる)。以降は後ろに足すだけ(REQ-266・REQ-431)
    prompt = with_whole_rules(prompt, whole.devices)
    block: OtherBlock | None = None
    if request.others is not None:
        block, prompt, span, refused = _add_others(
            request, masker, prompt, built, own_diffs=whole.sent_diffs, own_full=0
        )
        if refused is not None:
            return refused, ()
        spans.append((*span, OTHER))
    # 文字の添付(ADR-0276 決定4)は WHOLE_RULES の後ろ、前提の前
    extra = tuple(
        line
        for number in whole.sent
        for line in pick_lines(
            structured=sections[number].structured,
            raw=sections[number].raw,
            show=sections[number].show,
            before_lines=sections[number].before_lines,
            after_lines=sections[number].after_lines,
            masker=masker,
            max_diffs=request.max_diffs,
            before_source=sections[number].before_source,
            after_source=sections[number].after_source,
            show_command=sections[number].show_command,
            prefer=request.prefer_source,
        )
    ) if request.attachments else ()
    attachment_plan = _attachment_plan(request, _pick_source(request, whole.body, extra))
    attachment_items = _attachment_items(attachment_plan)
    if attachment_items:
        with_attachments = with_text_attachments(prompt, attachment_items)
        section = text_attachments_section(attachment_items)
        # 直せない範囲(伏せずに送る添付。添付ごとに 1 つ。REQ-431)
        spans += [(a, b, ATTACHMENT) for a, b in text_attachment_spans(attachment_items, len(with_attachments) - len(section))]
        prompt = with_attachments
    prompt = with_premise(prompt, request.premise)
    if (refused := _too_long(request, prompt, built)) is not None:
        # まとめての比較も、打った文・質問を足す前の文が上限を超えたら送らない(ADR-0259 の追記 2026-12-09)。添付も数える
        return _attachments_marked(attachment_plan, _with_others_detail(refused, block, whole.sent_diffs, 0)), ()
    prompt = with_extra_instruction(prompt, request.extra_instruction)
    if request.question is not None:
        prompt, asked = with_question_span(prompt, request.question, _question_target_name(request, masker))
        if asked is not None:
            spans.append((asked[0], asked[1], QUESTION))
    if block is not None and (refused := _too_long(request, prompt, built)) is not None:
        return _attachments_marked(attachment_plan, _with_others_detail(refused, block, whole.sent_diffs, 0)), ()
    return _send(request, prompt, built, clock, spans, attachment_plan), whole.sent


def _model_name(client) -> str | None:
    try:
        name = client.model_name
    except Exception:  # noqa: BLE001
        return None
    return name if isinstance(name, str) else None
