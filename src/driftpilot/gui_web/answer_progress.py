"""比較の窓の「届いている途中の答え・残した考え・API のエラー」を持つ部品(REQ-404 / ADR-0265 決定1・3)。

compare_api.py の CompareApi から、値と処理を出したもの。利用者に見える動き・返す JSON の形・知らせ(PARTIAL_EVENT)の
中身と順番・番号の進み方・ロックの順番は変えない。

- AnswerProgress が持つ値は 8 つだけ: _stream・_partial・_thinking・_api_error・_api_error_sink と、
  番号 3 つ(_partial_revision・_thinking_revision・_api_error_revision)。窓・ロック・時計の差し替え口は持たない
- ロックは窓(CompareApi)が取る。AnswerProgress の操作は、どれも窓のロックの中で呼ばれる前提で、この部品はロックを取らない
- AnswerStream(要求の on_delta・on_thinking)と ApiErrorSink(要求の on_api_error)は、ワーカーのスレッドから呼ばれる。
  窓に触る所(閉じている途中か・画面に知らせる・窓のロックの中で受け取る)は、作るときに渡す関数で行う。
  文字は流れの小さなロックの中でため、painted を呼ぶのはその小さなロックの外
- 番号は戻さない。reset は値だけを起動したときに戻し、番号は変えない(画面は前より小さい番号の知らせを捨てるため。REQ-388)
- 途中の答え・考え・エラーの文は、ログ・例外の文・repr に出さない
- compare_api・session・webview は読まない。文は messages から読む
"""

import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

from driftpilot.llm_analyzer import THINKING_CUT_NOTE, ApiErrorText, ThinkingBuffer
from driftpilot.llm_analyzer.api_error import looks_like_context_limit
from driftpilot.llm_analyzer.client import StreamStopped
from driftpilot.llm_analyzer.types import LlmAnalysis
from driftpilot.messages import (
    COMPARE_API_ERROR_NOTE,
    COMPARE_API_ERROR_TITLE,
    COMPARE_PARTIAL_STOPPED,
    CONTEXT_LENGTH_HINT,
)
from driftpilot.screen_model.model import answer_blocks, llm_screen_lines

# 届いたところまでの答えの知らせ(ADR-0157 決定5)。static/js/compare.js が受け、最後の左の吹き出しに描く
PARTIAL_EVENT = "compare.partial"
# 途中の答えを知らせる間隔の下限(秒)。時計はテストで差し替える
STREAM_PAINT_SECONDS = 0.15
_clock = time.monotonic
# 途中の答えをどこに描くか(最初の解析の答えか、追加の質問の答えか)
TARGET_ANALYSIS, TARGET_FOLLOW_UP = "analysis", "follow_up"


class _Cancellable(Protocol):
    """止める印を持つもの(CompareWorker の cancel_requested・追加の質問の _Asking の cancelled)。"""

    @property
    def cancel_requested(self) -> bool: ...


class _Asked(Protocol):
    @property
    def cancelled(self) -> bool: ...


def thinking_dict(text: str, cut: bool) -> dict[str, Any] | None:
    """考えの形 {text, cut, cut_note}(判断の記録 1: 断り書きの文は THINKING_CUT_NOTE だけ。切っていなければ None)。"""
    if not text:
        return None
    return {"text": text, "cut": cut, "cut_note": THINKING_CUT_NOTE if cut else None}


def done_thought(thought: dict[str, Any] | None, llm: LlmAnalysis | None) -> dict[str, Any] | None:
    """全部の答えが結果に入ったときだけ考えを残す(AI 解析が done のとき。失敗・中止・送らなかったときは None)。"""
    if thought is None or llm is None or llm.status != "done":
        return None
    return thought


class AnswerStream:
    """要求の on_delta(ADR-0157 決定5)。届いた文字をため、STREAM_PAINT_SECONDS に1回まで画面に知らせる。

    止める条件(比較の中止・質問の中止・窓を閉じている途中)なら StreamStopped を出す(接続が読むのをやめる)。
    文字はこの小さなロックの中でため、知らせは painted(stream, 答えの文字, 考えの形)がロックの外で送る。
    closing は「窓を閉じている途中か」を返す関数(ロックを取らずに読む)。
    worker・asking は始めた後に窓がロックの中で入れる。ためた文字は text で読む(ログ・例外・repr には入れない)。

    thinking は要求の on_thinking(ADR-0169)。考えの文字を ThinkingBuffer にため(見えない文字を外し、上限で切る)、
    答えと同じ STREAM_PAINT_SECONDS の決まりで知らせる(考えだけが届いている間も)。考えの文は thinking_view で読む。
    """

    def __init__(
        self,
        target: str,
        *,
        closing: Callable[[], bool],
        painted: Callable[["AnswerStream", str, dict[str, Any] | None], None],
    ) -> None:
        self.target = target
        self.worker: _Cancellable | None = None
        self.asking: _Asked | None = None
        self._closing = closing
        self._painted_call = painted
        self._lock = threading.Lock()
        self._text = ""
        self._thinking = ThinkingBuffer()
        self._changes = 0  # 答えの文字・考えの文字・切った印が変わった回数
        self._painted = 0  # 前に知らせたときの変わった回数
        self._painted_at: float | None = None

    def __repr__(self) -> str:
        return f"AnswerStream(target={self.target!r})"

    @property
    def text(self) -> str:
        with self._lock:
            return self._text

    def thinking_view(self) -> dict[str, Any] | None:
        """考えの形 {text, cut, cut_note}。cut_note は切ったときだけ THINKING_CUT_NOTE(ほかは None)。考えが無ければ None。"""
        with self._lock:
            return thinking_dict(self._thinking.text, self._thinking.cut)

    def _paint(self) -> tuple[str, dict[str, Any] | None] | None:
        """小さなロックの中で呼ぶ。知らせる時なら (答えの文字, 考えの形) を返し、知らせた印を進める。ほかは None。"""
        now = _clock()
        if self._changes > self._painted and (
            self._painted_at is None or now - self._painted_at >= STREAM_PAINT_SECONDS
        ):
            self._painted = self._changes
            self._painted_at = now
            return self._text, thinking_dict(self._thinking.text, self._thinking.cut)
        return None

    def stop_requested(self) -> bool:
        worker, asking = self.worker, self.asking
        return (
            (worker is not None and worker.cancel_requested)
            or (asking is not None and asking.cancelled)
            or self._closing()
        )

    def __call__(self, delta: str) -> None:
        if self.stop_requested():
            raise StreamStopped()
        with self._lock:
            if delta:
                self._text += delta
                self._changes += 1
            paint = self._paint()
        if paint is not None:
            self._painted_call(self, *paint)

    def thinking(self, delta: str) -> None:
        """要求の on_thinking(ADR-0169 決定4)。止める条件なら StreamStopped。足したら答えと同じ間隔で知らせる。"""
        if self.stop_requested():
            raise StreamStopped()
        with self._lock:
            before = (len(self._thinking), self._thinking.cut)
            self._thinking.add(delta)
            if (len(self._thinking), self._thinking.cut) != before:
                self._changes += 1
            paint = self._paint()
        if paint is not None:
            self._painted_call(self, *paint)


class ApiErrorSink:
    """要求の on_api_error(ADR-0168 決定5)。掃除した後のエラーの文と秒を、received(sink, error)に渡す。

    received は窓のロックの中で今の受け取り口かを確かめて持たせる関数(ワーカーのスレッドから、窓のロックの外で呼ぶ)。
    target は "analysis"(解析)か "follow_up"(追加の質問)。文はログ・例外・repr に入れない。
    """

    def __init__(self, target: str, *, received: Callable[["ApiErrorSink", ApiErrorText], None]) -> None:
        self.target = target
        self._received = received

    def __repr__(self) -> str:
        return f"ApiErrorSink(target={self.target!r})"

    def __call__(self, error: ApiErrorText) -> None:
        self._received(self, error)


class AnswerProgress:
    """届いているところまでの答え・全部届いた後に残す考え・API が返したエラーの文を持つ(窓のロックの中でだけ触る)。"""

    def __init__(self) -> None:
        # 番号(増え続ける。reset では戻さない。画面は前より小さい番号の知らせを捨てる)
        self._partial_revision = 0
        self._thinking_revision = 0
        self._api_error_revision = 0
        self._stream: AnswerStream | None = None
        self._partial: dict[str, Any] | None = None
        self._thinking: dict[str, Any] | None = None
        self._api_error: dict[str, Any] | None = None
        self._api_error_sink: ApiErrorSink | None = None
        self.reset()

    # --- 値の入れ替え ---

    def reset(self) -> None:
        """値だけを起動したときに戻す。番号は変えない。

        届いたところまでの答え(ADR-0157 決定5〜7): 今読んでいる流れ・画面に出す途中の答え。
        全部の答えが届いた後に残す考え(ADR-0169 決定4): {"text", "cut", "cut_note", "target", "revision"}。保存しない。
        API が返したエラーの文(ADR-0168 決定5): {"text", "retry_after", "target"}(掃除した後の文。保存しない)と、
        今の送信の受け取り口(これ以外から届いたものは捨てる)。
        """
        self._stream = None
        self._partial = None
        self._thinking = None
        self._api_error = None
        self._api_error_sink = None

    def advance_for_clear(self) -> None:
        """クリアのとき、途中の答えの番号とエラーの番号を 1 つずつ進める(考えの番号は進めない。今と同じ)。"""
        self._partial_revision += 1
        self._api_error_revision += 1

    def begin(self, stream: AnswerStream, sink: ApiErrorSink | None = None) -> None:
        """送信を始めたとき、stream を今の流れにする。sink があれば今の受け取り口にする。"""
        self._stream = stream
        if sink is not None:
            self._api_error_sink = sink

    # --- 途中の答え ---

    def clear_partial(self) -> None:
        """途中の答えを消し、読んでいる流れの知らせを捨てる(番号を進める。古い知らせは画面が捨てる)。"""
        if self._partial is not None or self._stream is not None:
            self._partial = None
            self._stream = None
            self._partial_revision += 1

    def keep_stopped(self, stream: AnswerStream) -> None:
        """中止したとき、ためた文字か考えがあれば「中止しました」の注記を付けて残す(保存しない)。無ければ消す。"""
        if self._stream is not stream:
            return  # もう消した(次の送信・入力を変えた)
        self._stream = None
        self._partial_revision += 1
        text = stream.text
        thought = stream.thinking_view()
        if not text and thought is None:
            self._partial = None
            return
        self._partial = {
            "revision": self._partial_revision,
            "blocks": answer_blocks(text) if text else [],
            "target": stream.target,
            "stopped": True,
            "note": COMPARE_PARTIAL_STOPPED,
            "thinking": thought,
        }

    def painted(
        self, stream: AnswerStream, text: str, thinking: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        """届いたところまでの答えと考えを持ち、画面への知らせ(PARTIAL_EVENT)の dict を返す。今の流れでなければ None。

        thinking は考えの形 {text, cut, cut_note} か None(ADR-0169 決定4)。答えの文字がまだ無いときの blocks は []。
        """
        if self._stream is not stream:
            return None  # 消した後に届いた文字は出さない
        self._partial_revision += 1
        blocks = answer_blocks(text) if text else []
        self._partial = {
            "revision": self._partial_revision,
            "blocks": blocks,
            "target": stream.target,
            "stopped": False,
            "note": None,
            "thinking": thinking,
        }
        return {
            "type": PARTIAL_EVENT,
            "revision": self._partial_revision,
            "blocks": blocks,
            "target": stream.target,
            "thinking": thinking,
        }

    # --- 残した考え ---

    def clear_thinking(self) -> None:
        """全部届いた後に残した考えを消す(ADR-0169 決定4・6)。

        消したときは途中の答えの番号も進める(画面がこの view を古いとみなさず、折りたたみを外すため)。
        """
        if self._thinking is not None:
            self._thinking = None
            self._partial_revision += 1

    def keep_thinking(self, thought: dict[str, Any] | None, target: str) -> None:
        """全部の答えが結果ややり取りに入ったとき、流れの考えを残す(無ければ消す)。番号を進める。"""
        if thought is None:
            self._thinking = None
            return
        self._thinking_revision += 1
        self._thinking = {**thought, "target": target, "revision": self._thinking_revision}

    # --- API のエラー ---

    def clear_api_error(self) -> None:
        """API が返したエラーの文を消し、受け取り口を外す(後から届いたものは捨てる)。"""
        self._api_error = None
        self._api_error_sink = None

    def set_api_error(self, error: ApiErrorText | None, target: str) -> None:
        """掃除した後の文と秒を持つ(文も秒も無ければ消す)。入れるたびに番号を進める。"""
        if error is None or (error.message is None and error.retry_after is None):
            self._api_error = None
            return
        self._api_error_revision += 1
        self._api_error = {"text": error.message, "retry_after": error.retry_after, "target": target}

    def receive_api_error(self, sink: ApiErrorSink, error: ApiErrorText) -> None:
        """要求の on_api_error から。今の受け取り口でなければ捨てる(消した後・次の送信を始めた後に届いたもの)。"""
        if self._api_error_sink is not sink:
            return
        self.set_api_error(error, sink.target)

    def api_error_view(self) -> dict[str, Any] | None:
        """view の api_error(AI の面の折りたたみ)。文が無ければ null。"""
        error = self._api_error
        if error is None or not error["text"]:
            return None
        text = error["text"]
        if looks_like_context_limit(text):
            # AI が「送る文が長すぎる」と断ったとき、誤りの文の後ろに 1 行足す(ADR-0259 決定6。欄は改行を残して出す)
            text = f"{text}\n{CONTEXT_LENGTH_HINT}"
        return {
            "title": COMPARE_API_ERROR_TITLE,
            "text": text,
            "note": COMPARE_API_ERROR_NOTE,
            "revision": self._api_error_revision,
        }

    def rate_limit_lines(self, llm: LlmAnalysis | None) -> list[str] | None:
        """解析が 429 で、API が待つ秒を返していれば、その秒を出した AI の面の行。ほかは None(今の行のまま)。"""
        error = self._api_error
        if llm is None or llm.status == "done" or error is None:
            return None
        if error["target"] != TARGET_ANALYSIS or error["retry_after"] is None:
            return None
        return llm_screen_lines(llm, retry_after=error["retry_after"])

    # --- 読むだけ ---

    @property
    def stream(self) -> AnswerStream | None:
        return self._stream

    @property
    def partial_revision(self) -> int:
        return self._partial_revision

    def current_thought(self) -> dict[str, Any] | None:
        """今の流れの考えの形。流れが無ければ None。"""
        stream = self._stream
        return stream.thinking_view() if stream is not None else None

    def has_anything(self) -> bool:
        """消せるものが残っているか(途中の答え・今の流れ・残した考え・API のエラーの文)。"""
        return (
            self._partial is not None
            or self._stream is not None
            or self._thinking is not None
            or self._api_error is not None
        )

    def showing_partial(self) -> bool:
        """途中の答えが出ているか(出ている間は AI の面のクルクルを出さない)。"""
        return self._partial is not None

    def partial_view(self) -> dict[str, Any] | None:
        return dict(self._partial) if self._partial is not None else None

    def thinking_view(self) -> dict[str, Any] | None:
        return dict(self._thinking) if self._thinking is not None else None

    # --- 比べる・出す ---

    def __eq__(self, other: object) -> bool:
        """5 つの値で比べる(流れと受け取り口は同じ物かで比べる)。番号は比べない(新しい窓と同じかの確かめ用。REQ-388)。"""
        if not isinstance(other, AnswerProgress):
            return NotImplemented
        return (
            self._stream is other._stream
            and self._api_error_sink is other._api_error_sink
            and self._partial == other._partial
            and self._thinking == other._thinking
            and self._api_error == other._api_error
        )

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        """番号と「値があるか」だけを出す(答え・考え・エラーの文は出さない)。"""
        return (
            f"AnswerProgress(partial_revision={self._partial_revision}, thinking_revision={self._thinking_revision}, "
            f"api_error_revision={self._api_error_revision}, stream={self._stream is not None}, "
            f"partial={self._partial is not None}, thinking={self._thinking is not None}, "
            f"api_error={self._api_error is not None}, sink={self._api_error_sink is not None})"
        )
