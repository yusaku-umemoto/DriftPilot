"""比較をワーカースレッドで実行する(ADR-0022 決定7)。wx を読まない。

進捗と中断は core の口(run_compare の on_progress / should_cancel。ADR-0015 決定6)をそのまま使う。GUI 用の口は作らない。
結果・中断・想定外の例外は、注入した post で画面側へ返す。画面は wx.CallAfter を渡し(ウィジェットに触るのはメインスレッドだけ)、
テストは同期の関数を渡す。
"""

import threading
from collections.abc import Callable
from typing import Any

from driftpilot.core import CompareCancelled, CompareOutcome, CompareRequest, LlmRequest
from driftpilot.core.batch import run_compare
from driftpilot.llm_analyzer import ConnectionCheckResult, LLMClient, send_connection_check

Post = Callable[..., Any]


def deliver(
    post: Post,
    callback: Callable[[Any], None],
    value: Any,
    on_failed: Callable[[BaseException], None] | None,
) -> None:
    """ワーカーのスレッドの最後に、結果を post で画面へ返す(B26)。

    返す処理(post が同期で呼ぶコールバック)が想定外の例外を出したら、on_failed があればそれで知らせ直す
    (画面が門を返し、実行中でなくする道)。知らせ直しも失敗したら捨てる(スレッドの中で消さずに上げても、受ける人がいない)。
    """
    try:
        post(callback, value)
    except Exception as exc:  # noqa: BLE001 - 完了の処理の失敗で、門を持ったまま止まらないようにする
        if on_failed is None:
            return
        try:
            post(on_failed, exc)
        except Exception:  # noqa: BLE001 - 知らせ直しの失敗は捨てる
            pass


class RunGate:
    """比較画面と一括比較画面で、同時に走らせないための門(ADR-0029 決定9)。メインスレッドからだけ触る。

    走らせる画面が acquire で門を取り、終わったら release で返す。門が変わるたびに、登録した画面へ知らせる
    (相手の画面の実行ボタンを押せなくする・押せるように戻す)。
    """

    def __init__(self) -> None:
        self._owner: object | None = None
        self._listeners: list[Callable[[], None]] = []

    @property
    def owner(self) -> object | None:
        return self._owner

    def free_for(self, who: object) -> bool:
        """who が走らせてよいか(誰も走らせていないか、who 自身が走らせている)。"""
        return self._owner is None or self._owner is who

    def acquire(self, who: object) -> bool:
        if not self.free_for(who):
            return False
        changed = self._owner is None
        self._owner = who
        if changed:
            self._notify()
        return True

    def release(self, who: object) -> None:
        if self._owner is who:
            self._owner = None
            self._notify()

    def subscribe(self, listener: Callable[[], None]) -> None:
        self._listeners.append(listener)

    def unsubscribe(self, listener: Callable[[], None]) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()


# AI へ同時に送れる数(全部の接続を合わせて。ADR-0294 決定5)。設定の画面には出さない。CLI の形式はこのうち同時に 1 つまで
AI_SEND_LIMIT = 3

TURN_STARTED = "started"
TURN_QUEUED = "queued"
TURN_REFUSED = "refused"


class AiTicket:
    """AI の枠の札(RunSlots.enter_ai / swap_to_ai が作る)。取れたら granted が真になり、待つ側(ワーカーのスレッド)が起きる。

    待ちは threading.Event だけ(時間では待たない)。中止・閉じる・返す(RunSlots.release / abandon)では、取れないまま起こす。
    """

    def __init__(self, who: object, cli: bool) -> None:
        self.who = who
        self.cli = cli
        self.granted = False
        self._event = threading.Event()

    def wait(self) -> bool:
        """取れるか、取らずに起こされる(中止・閉じる)まで待つ。取れたら True。ロックを持たずに呼ぶ。"""
        self._event.wait()
        return self.granted

    def wake(self) -> None:
        self._event.set()


class RunSlots:
    """比較の順番・AI の送信の枠・一括比較の門をまとめた共有の門(ADR-0294 決定5・13・14)。

    - 比較(区切り・比べる)は、全部の持ち主を通して同時に 1 つ。ほかが比較中なら列に入り、入った順に番が来る
    - AI の送信は、AI_SEND_LIMIT まで同時に取れる。CLI の形式は CLI どうしで同時に 1 つ(CLI も数に入る)。
      枠が空いていなければ札を作って待つ。順は入った順だが、CLI の枠が空かず先頭が待っているときは、後ろの CLI でない札が先に取れる
    - 送る文を作る段(何も送らない)は何も取らないが、「動いている」には数える
    - 一括比較は、誰も動いていないときだけ取れる。一括比較が持つ間は、比較も枠も取れない

    自分の Lock だけを持ち、ロックの中から外を呼ばない。番が来たときに呼ぶ関数は pending_turns で取り出し、呼ぶ側がロックの外で呼ぶ。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._batch: object | None = None
        self._compare: object | None = None
        self._queue: list[tuple[object, Callable[[], None]]] = []
        self._turns: list[tuple[object, Callable[[], None]]] = []  # 番が来た(呼ぶのはロックの外)
        self._holders: list[AiTicket] = []
        self._waiting: list[AiTicket] = []
        self._previews: list[object] = []

    # --- 一括比較の口(RunGate と同じ意味) ---

    def _others_busy(self, who: object) -> bool:
        return (
            (self._compare is not None and self._compare is not who)
            or any(item is not who for item, _turn in self._queue)
            or any(t.who is not who for t in self._holders)
            or any(t.who is not who for t in self._waiting)
            or any(item is not who for item in self._previews)
        )

    def free_for(self, who: object) -> bool:
        """who が走らせてよいか(一括比較が who か空きで、who 以外は誰も動いていない)。"""
        with self._lock:
            if self._batch is not None:
                return self._batch is who
            return not self._others_busy(who)

    def acquire(self, who: object) -> bool:
        """一括比較の門を取る。誰も動いていないときだけ取れる(who 自身が持っているときも True)。"""
        with self._lock:
            if self._batch is who:
                return True
            if self._batch is not None or self._others_busy(who):
                return False
            self._batch = who
            return True

    @property
    def owner(self) -> object | None:
        """一括比較の持ち主 → 比較の持ち主 → 最初の AI の枠の持ち主 → 送る文を作る段の持ち主 → None。"""
        with self._lock:
            if self._batch is not None:
                return self._batch
            if self._compare is not None:
                return self._compare
            if self._holders:
                return self._holders[0].who
            return self._previews[0] if self._previews else None

    def batch_running(self, who: object) -> bool:
        """who 以外の一括比較が門を持っているか(比較の窓の「押せる・押せない」に使う)。"""
        with self._lock:
            return self._batch is not None and self._batch is not who

    # --- 比較の順番 ---

    def begin_compare(self, who: object, on_turn: Callable[[], None]) -> str:
        """比較の門を取る。TURN_STARTED(取れた)・TURN_QUEUED(列に入った。番が来たら on_turn を呼ぶ)・TURN_REFUSED(一括比較が持っている)。"""
        with self._lock:
            if self._batch is not None:
                return TURN_REFUSED
            if self._compare is who:
                return TURN_STARTED
            if self._compare is None:
                self._compare = who
                return TURN_STARTED
            self._queue = [(item, turn) for item, turn in self._queue if item is not who]
            self._queue.append((who, on_turn))
            return TURN_QUEUED

    def leave_compare_queue(self, who: object) -> None:
        """列(と、番が来て呼ばれるのを待っている状態)から外す。持っている比較の門も返し、次へ渡す。"""
        with self._lock:
            self._queue = [(item, turn) for item, turn in self._queue if item is not who]
            self._turns = [(item, turn) for item, turn in self._turns if item is not who]
            if self._compare is who:
                self._compare = None
                self._advance_compare()

    def _advance_compare(self) -> None:
        if self._compare is None and self._queue:
            who, turn = self._queue.pop(0)
            self._compare = who
            self._turns.append((who, turn))

    def pending_turns(self) -> list[tuple[object, Callable[[], None]]]:
        """番が来た窓の (持ち主, 呼ぶ関数) を取り出す(取り出すと空になる)。呼ぶのはロックの外。"""
        with self._lock:
            turns, self._turns = self._turns, []
            return turns

    # --- 送る文を作る段 ---

    def preview_hold(self, who: object) -> bool:
        """送る文を作る段を登録する(何も取らない。待たない)。一括比較が持っているときは False。"""
        with self._lock:
            if self._batch is not None:
                return False
            if who not in self._previews:
                self._previews.append(who)
            return True

    # --- AI の枠 ---

    def _can_grant(self, ticket: AiTicket) -> bool:
        if len(self._holders) >= AI_SEND_LIMIT:
            return False
        return not (ticket.cli and any(held.cli for held in self._holders))

    def _grant_waiting(self) -> None:
        for ticket in list(self._waiting):
            if len(self._holders) >= AI_SEND_LIMIT:
                break
            if self._can_grant(ticket):
                self._waiting.remove(ticket)
                self._holders.append(ticket)
                ticket.granted = True
                ticket.wake()

    def _new_ticket(self, who: object, cli: bool) -> AiTicket:
        ticket = AiTicket(who, cli)
        self._waiting.append(ticket)
        self._grant_waiting()
        return ticket

    def enter_ai(self, who: object, cli: bool) -> AiTicket | None:
        """AI の枠を取るか、札を作って列に入る(待たない)。一括比較が持っているときは None。"""
        with self._lock:
            if self._batch is not None:
                return None
            return self._new_ticket(who, cli)

    def swap_to_ai(self, who: object, cli: bool) -> AiTicket:
        """比較の門を返して AI の札を作るまでを 1 回のロックで行う(間に一括比較が入れない)。"""
        with self._lock:
            if self._compare is who:
                self._compare = None
                self._advance_compare()
            return self._new_ticket(who, cli)

    def abandon(self, ticket: AiTicket) -> None:
        """札で待つのをやめる(中止・閉じる)。まだ待っていれば列から外し、待っている側を取れないまま起こす。
        もう取れた札は何もしない(送り始めた要求は止められない。枠は release が返す)。"""
        with self._lock:
            if ticket in self._waiting:
                self._waiting.remove(ticket)
                ticket.wake()

    # --- 返す ---

    def release(self, who: object) -> None:
        """who の持ち物と待ちを全部返す(比較・枠・札・送る文を作る段・一括比較・列)。比較を返したら列の先頭へ渡す(間に一括比較が入れない)。"""
        with self._lock:
            if self._batch is who:
                self._batch = None
            self._queue = [(item, turn) for item, turn in self._queue if item is not who]
            self._turns = [(item, turn) for item, turn in self._turns if item is not who]
            if self._compare is who:
                self._compare = None
                self._advance_compare()
            self._previews = [item for item in self._previews if item is not who]
            for ticket in [t for t in self._waiting if t.who is who]:
                self._waiting.remove(ticket)
                ticket.wake()
            self._holders = [t for t in self._holders if t.who is not who]
            self._grant_waiting()


class CompareWorker:
    """1回の比較。start() で始め、cancel() で中断を頼む(工程の境目で止まる。LLM の通信中は止まらない)。"""

    def __init__(
        self,
        request: CompareRequest,
        *,
        llm: LlmRequest | None,
        post: Post,
        on_progress: Callable[[str], None],
        on_done: Callable[[CompareOutcome], None],
        on_cancelled: Callable[[CompareCancelled], None],
        on_failed: Callable[[BaseException], None],
        runner: Callable[..., CompareOutcome] = run_compare,
        before_llm: Callable[[], bool] | None = None,
    ) -> None:
        self.request = request
        self.llm = llm
        self._post = post
        self._on_progress = on_progress
        self._on_done = on_done
        self._on_cancelled = on_cancelled
        self._on_failed = on_failed
        self._runner = runner
        self._before_llm = before_llm
        self._cancel = threading.Event()
        self._thread = threading.Thread(target=self._run, name="driftpilot-compare", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def cancel_requested(self) -> bool:
        return self._cancel.is_set()

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    def _progress(self, stage: Any) -> None:
        """工程に入ったことを知らせる。AI の工程に入るときは、先に before_llm(AI の枠を待つ)を呼び、偽なら中止の道で終える。"""
        if stage == "llm" and self._before_llm is not None and not self._before_llm():
            raise CompareCancelled(stage)
        self._post(self._on_progress, stage)

    def _run(self) -> None:
        try:
            outcome = self._runner(
                self.request,
                llm=self.llm,
                on_progress=self._progress,
                should_cancel=self._cancel.is_set,
            )
        except CompareCancelled as exc:
            deliver(self._post, self._on_cancelled, exc, self._on_failed)
        except Exception as exc:  # noqa: BLE001 - スレッドの中で消さずに画面へ返す
            deliver(self._post, self._on_failed, exc, None)
        else:
            deliver(self._post, self._on_done, outcome, self._on_failed)


class ConnectionCheckWorker:
    """設定画面の「AI 接続テスト」(REQ-35 §3)。1回だけ送り、結果の分類を post で返す。中断の口は無い(1回の通信だけ)。"""

    def __init__(
        self,
        client: LLMClient,
        *,
        post: Post,
        on_done: Callable[[ConnectionCheckResult], None],
        on_failed: Callable[[BaseException], None],
        sender: Callable[[LLMClient], ConnectionCheckResult] = send_connection_check,
    ) -> None:
        self._client = client
        self._post = post
        self._on_done = on_done
        self._on_failed = on_failed
        self._sender = sender
        self._thread = threading.Thread(target=self._run, name="driftpilot-llm-check", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    def _run(self) -> None:
        try:
            result = self._sender(self._client)
        except Exception as exc:  # noqa: BLE001 - スレッドの中で消さずに画面へ返す
            deliver(self._post, self._on_failed, exc, None)
        else:
            deliver(self._post, self._on_done, result, self._on_failed)
