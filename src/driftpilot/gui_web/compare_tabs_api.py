"""比較の画面のタブの入口(ADR-0294 決定1・2・4・9〜13 / REQ-447)。比較の窓の js_api はこれ。

比較の窓のページ(static/compare_tabs.html)はタブの行と枠だけを持ち、枠(static/compare.html)ごとに 1 つの CompareApi がある。
ここはタブの一覧・今のタブ・呼び出しの振り分け・タブの行の知らせだけを持つ。比較・AI・入力の状態は CompareApi が持つ。

- 画面からの呼び出しは tab_call(タブの番号, 名前, 引数の並び)。呼べる名前は、CompareApi の公開のメソッドから起動のときに
  1 回だけ作る固定の集まり(CALLABLE)だけ。画面から来た文字で属性をたどらない(タブごとの「名前 → メソッド」の表を引くだけ)
- タブの番号は 1 から増やすだけで、使い回さない
- CompareApi には本物の窓の代わりに TabWindow を渡す(知らせにタブの番号が付く)
- WebSession が比較の窓の Python の側に呼ぶ内部の口(_attach・_closed・_on_drop・_load_handoff・_on_settings_change・
  _ai_attached・_ai_detached)は、同じ名前でここが持つ。設定の知らせは全部のタブへ。どれが前に出ているタブかを添える
  (いつも効く設定の保存で比べ直すのは前のタブだけ。ほかのタブは帯を出す。ADR-0294 の 2026-12-25 の追記)
- どのタブで開くかはここだけが決める(REQ-448)。CompareApi は渡された物を自分に入れるだけ
  - フォルダー 2 つのドロップは、組ごとに 1 つのタブ。ほかのドロップは今のタブへ
  - 「比較画面で開く」は、同じ組のタブ → 使っていない空のタブ → 新しいタブの順
  - 「保存した結果を開く…」は、押したタブが空ならそこ、違えば新しいタブ
  - ここがタブを替えたら、窓のページへ tabs.moved を送る(ページは新しい枠へフォーカスを移す)
- ほかのタブの比較を一緒に送る(REQ-449): タブごとの写し(TabRow)を CompareApi から受け取り、名前を付けてほかのタブに配る。
  送る直前の取り直しもここを通る。配るのも取り直すのも、2 つのタブのロックを同時に持たない
- ★ このロックは一覧を触る間だけ持つ。持ったまま CompareApi や窓を呼ばない(CompareApi を作るときを除く。作る間は
  CompareApi はここも窓も呼ばない)
"""

import inspect
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from driftpilot import messages as msg
from driftpilot.batch_io.pairing import Pairing, PairingError, pair_by_name
from driftpilot.core.types import SIDES
from driftpilot.gui_web.bridge import Api, TabWindow, _failure, _guarded, notify
from driftpilot.gui_web.compare_api import CHANGED_EVENT, PANE_COMPARE, CompareApi
from driftpilot.gui_web.drop_order import dropped_paths, order_pair
from driftpilot.gui_web.other_tabs import TabRow
from driftpilot.gui_web.session import WebSession
from driftpilot.gui_web.tab_voice import TabVoices
from driftpilot.gui_web.voice import VoiceHub
from driftpilot.screen_model.batch_model import CompareHandoff, HandedAnswer
from driftpilot.screen_model.compare_tabs import TabFacts, device_names, tab_mark, tab_name, tab_names, tab_title
from driftpilot.screen_model.model import InputReadError, SideSource, read_file

# タブの数の上限(ADR-0294 決定10)
TAB_LIMIT = 20
# タブの行が変わった知らせ(窓のページと AI の窓が受ける)
TABS_EVENT = "tabs.changed"
# Python の側がタブを替えた・確かめを尋ねる・知らせを出す(窓のページが受ける。REQ-448)
MOVED_EVENT = "tabs.moved"
ASK_EVENT = "tabs.ask"
NOTICE_EVENT = "tabs.notice"
# tab_call で呼べる名前(CompareApi の公開のメソッドだけ)
CALLABLE = frozenset(
    name for name, _value in inspect.getmembers(CompareApi, inspect.isfunction) if not name.startswith("_")
)


def _in_daemon_thread(job: Callable[[], None]) -> None:
    """機器の名前を裏で求める(大きいログで操作が止まらないように)。"""
    threading.Thread(target=job, name="driftpilot-tab-names", daemon=True).start()


@dataclass(frozen=True)
class _FolderAsk:
    """組が多すぎて「一括比較で開きますか」と尋ねている、落としたフォルダー。場所はここだけに持ち、画面には渡さない。"""

    number: int
    before: Path
    after: Path


def _dropped_folders(event: Any) -> tuple[Path, Path] | None:
    """落とした物がフォルダーちょうど 2 つなら (変更前, 変更後)。違えば None(今のタブの今の処理へ)。"""
    paths = dropped_paths(event)
    if len(paths) != 2 or not all(path.is_dir() for path in paths):
        return None
    return order_pair(*paths)  # 一括比較の窓と同じ決まり


def _read_pairs(pairing: Pairing) -> tuple[list[dict[str, SideSource]], list[str]]:
    """組のファイルを読む。返すのは (読めた組, 読めなかった組の知らせの行)。組は名前の順。"""
    loaded: list[dict[str, SideSource]] = []
    failed: list[str] = []
    for name in pairing.pairs:
        try:
            loaded.append(
                {side: read_file(folder / name) for side, folder in zip(SIDES, (pairing.before_dir, pairing.after_dir))}
            )
        except InputReadError as exc:
            failed.append(f"{name}: {exc}")
    return loaded, failed


def _skipped_body(pairing: Pairing, failed: list[str]) -> str | None:
    """開かなかったファイルの知らせの本文(相手の無いファイルと、読めなかった組)。無ければ None。名前は 1 行に 1 つ。"""
    blocks: list[str] = []
    if pairing.before_only or pairing.after_only:
        lines = [msg.COMPARE_FOLDERS_UNPAIRED]
        for side, names in zip(SIDES, (pairing.before_only, pairing.after_only)):
            if names:
                lines += ["", f"{msg.UNPAIRED_SIDE_LABEL[side]}:", *names]
        blocks.append("\n".join(lines))
    if failed:
        blocks.append("\n".join([msg.COMPARE_FOLDERS_UNREADABLE, "", *failed]))
    return "\n\n".join(blocks) or None


class _Tab:
    """タブ 1 つ。api のほかは、タブの行を描くための値。"""

    def __init__(self, number: int, api: CompareApi) -> None:
        self.number = number
        self.api = api
        self.methods: dict[str, Callable[..., Any]] = {name: getattr(api, name) for name in CALLABLE}
        self.window: TabWindow | None = None
        self.ai_window: TabWindow | None = None
        self.facts = TabFacts()
        # 事実を取った順の番号と、入れた番号(後から取った事実を、前の事実で上書きしない)
        self.taken = 0
        self.applied = 0
        # 機器の名前(求めた元の入力ごと)
        self.names_key: tuple[Any, Any] = (None, None)
        self.before_devices: tuple[str, ...] = ()
        self.after_devices: tuple[str, ...] = ()
        # ほかのタブへ配る、このタブの写し(タブが 2 つ以上のときだけ求める。REQ-449)
        self.row: TabRow | None = None
        # 見た答えの目印と、まだ見ていない返事があるか
        self.seen: tuple[object, ...] | None = None
        self.unread = False


class CompareTabsApi(Api):
    """比較の窓から呼べるメソッド(window.pywebview.api.<名前>)。REQ-103 の app_info・messages も使える。

    session は窓をまたいで共有する門(WebSession)。voice は音声入力(省くと無し)。run_names は機器の名前を求める仕事を
    動かす関数(省くと裏のスレッド。テストはその場で動かす)。api_args は CompareApi にそのまま渡す(テストの設定の場所など)。
    """

    def __init__(
        self,
        session: WebSession,
        *,
        voice: VoiceHub | None = None,
        run_names: Callable[[Callable[[], None]], None] = _in_daemon_thread,
        make_api: Callable[..., CompareApi] = CompareApi,
        **api_args: Any,
    ) -> None:
        self._session = session
        self._make_api = make_api
        self._api_args = api_args
        self._run_names = run_names
        self._lock = threading.RLock()
        self._tabs: list[_Tab] = []
        self._next_number = 1
        self._current = 0
        self._window: Any = None
        self._ai_window: Any = None
        self._revision = 0
        self._sent: tuple[list[dict[str, Any]], int] | None = None
        self._closing = False
        self._rows_revision = 0  # ほかのタブへ配った一覧の番号(古い一覧で上書きしないため)
        # フォルダー 2 つのドロップを扱っている途中と、尋ねている組(どちらかの間は、次のフォルダーを受けない)
        self._opening = False
        self._ask: _FolderAsk | None = None
        self._next_ask = 1
        self._voices = None if voice is None else TabVoices(voice, self._voice_broadcast)
        with self._lock:
            self._new_tab()

    # --- 画面から呼ぶメソッド ---

    def tabs(self) -> dict[str, Any]:
        """タブの一覧と今のタブ。"""
        return _guarded(self._tabs_reply)

    def add_tab(self) -> dict[str, Any]:
        """「＋」。空のタブを足して、そのタブに移る。上限なら足さない。"""
        return _guarded(self._add_tab)

    def select_tab(self, number: Any) -> dict[str, Any]:
        return _guarded(self._select_tab, number)

    def close_tab(self, number: Any, confirmed: Any = False) -> dict[str, Any]:
        """「×」。結果か AI の会話があれば、1 回目は確かめ(confirm)を返し、閉じない。最後の 1 つを閉じたら空のタブが 1 つ残る。"""
        return _guarded(self._close_tab, number, confirmed)

    def answer_folders(self, number: Any, yes: Any) -> dict[str, Any]:
        """「一括比較で開きますか」の答え。number は尋ねた番号。yes が真なら一括比較の窓にフォルダーを入れて開く(比べない)。"""
        return _guarded(self._answer_folders, number, yes)

    def tab_call(self, number: Any, name: Any, args: Any) -> dict[str, Any]:
        """タブ number の CompareApi の公開のメソッド name を、引数の並び args で呼ぶ。"""
        return _guarded(self._tab_call, number, name, args)

    # --- WebSession と app が呼ぶ内部の口 ---

    def _attach(self, window: Any) -> None:
        with self._lock:
            self._window = window
            for tab in self._tabs:
                self._attach_window(tab)

    def _closed(self) -> None:
        """比較の窓が閉じた。全部のタブの比較と AI を止め、音声入力の子を止める。"""
        with self._lock:
            self._closing = True
            tabs = list(self._tabs)
        for tab in tabs:
            if tab.window is not None:
                tab.window._close_tab()
        for tab in tabs:
            tab.api._closed()
        if self._voices is not None:
            self._voices.close()

    def _on_drop(self, event: Any) -> None:
        try:
            folders = _dropped_folders(event)
            if folders is not None:
                self._open_folders(*folders)
                return
        except Exception:  # noqa: BLE001 - 事象のスレッドの例外は画面に届かないので、文面を出さない知らせにする
            self._send_notice(msg.COMPARE_DROP_TITLE, msg.gui_web_call_failed())
            return
        tab = self._current_tab()
        if tab is None:
            return
        tab.api._on_drop(event)
        self._refresh(tab.number)

    def _load_handoff(self, handoff: CompareHandoff, answer: HandedAnswer | None = None) -> bool | str:
        """一括比較の「比較画面で開く」。比較の窓を前に出すなら True。タブの上限で開けなければ、その文を返す。"""
        if self._closing:
            return False
        if handoff.pair is not None:
            for tab in self._tab_list():
                if not tab.api._same_pair(handoff.pair):
                    continue
                self._move_to(tab)
                if tab.api._revisit_handoff(handoff, answer):
                    self._refresh(tab.number)
                    return True
                loaded = tab.api._load_handoff(handoff, answer)
                self._refresh(tab.number)
                return loaded
        unused = self._unused_tab()
        if unused is not None:
            loaded = unused.api._load_handoff(handoff, answer, only_unused=True)
            if loaded is not None:
                self._move_to(unused)
                return loaded
        with self._lock:
            if self._closing:
                return False
            if len(self._tabs) >= TAB_LIMIT:
                return msg.COMPARE_TABS_LIMIT.format(limit=TAB_LIMIT)
            tab = self._new_tab(activate=False)
        self._attach_ai(tab)
        self._move_to(tab)
        loaded = tab.api._load_handoff(handoff, answer)
        self._refresh(tab.number)
        return loaded

    def _on_settings_change(self, change: Any) -> None:
        with self._lock:
            tabs = list(self._tabs)
            front = self._current  # 知らせが届いた時に前に出ているタブ
        for tab in tabs:
            try:
                tab.api._on_settings_change(change, front=tab.number == front)
            except Exception:  # noqa: BLE001 - 1 つのタブの失敗で、ほかのタブへの知らせを止めない
                pass

    def _ai_attached(self, window: Any) -> None:
        """AI の窓を開いた。全部のタブに「別ウィンドウに出している」と伝える。"""
        with self._lock:
            self._ai_window = window
            tabs = list(self._tabs)
        for tab in tabs:
            self._attach_ai(tab)
        self._publish()

    def _ai_detached(self) -> None:
        with self._lock:
            self._ai_window = None
            tabs = list(self._tabs)
        for tab in tabs:
            tab.api._ai_detached()
            self._refresh(tab.number)

    def _tab_api(self, number: Any) -> CompareApi | None:
        """AI の窓の口が使う。無い番号は None。"""
        tab = self._find(number)
        return None if tab is None else tab.api

    def _refresh(self, number: int) -> None:
        """タブの事実を取り直し、名前や印が変わっていれば知らせる(ロックの外で呼ぶ)。"""
        tab = self._find(number)
        if tab is None or self._closing:
            return
        with self._lock:
            tab.taken += 1
            taken = tab.taken
        try:
            facts = tab.api._tab_facts()
        except Exception:  # noqa: BLE001 - タブの行のために操作を止めない
            return
        self._take_row(tab)
        with self._lock:
            if tab not in self._tabs or taken < tab.applied:
                return
            tab.applied = taken
            tab.facts = facts
            if tab.number == self._current or facts.answer is None:
                tab.seen, tab.unread = facts.answer, False
            elif facts.answer != tab.seen:
                tab.unread = True
            job = self._names_job(tab)
        if job is not None:
            self._run_names(job)
        self._publish()

    # --- 中で使う ---

    def _find(self, number: Any) -> _Tab | None:
        if type(number) is not int:
            return None
        with self._lock:
            return next((tab for tab in self._tabs if tab.number == number), None)

    def _current_tab(self) -> _Tab | None:
        return self._find(self._current)

    def _tab_list(self) -> list[_Tab]:
        with self._lock:
            return list(self._tabs)

    def _unused_tab(self) -> _Tab | None:
        """使っていない空のタブ。今のタブが空ならそれ、違えば左から最初の空のタブ。無ければ None。"""
        current = self._current_tab()
        tabs = self._tab_list()
        if current is not None:
            tabs.insert(0, current)
        return next((tab for tab in tabs if tab.api._unused()), None)

    def _move_to(self, tab: _Tab) -> None:
        """Python の側からタブを替える(ロックの外で呼ぶ)。タブを選んだときと同じ扱いをして、窓のページにフォーカスを移させる。"""
        previous = self._current_tab()
        if previous is tab:
            self._refresh(tab.number)
            return
        if previous is not None:
            self._leave(previous)
        with self._lock:
            if tab not in self._tabs or self._closing:
                return
            self._current = tab.number
        if previous is not None:
            previous.api._voice_cancel_recording()  # タブを替えたら録音と直しを取り消す
        self._refresh(tab.number)
        self._publish()
        self._send_page({"type": MOVED_EVENT})

    def _send_page(self, event: dict[str, Any]) -> None:
        """窓のページへ知らせる(ロックの外で呼ぶ)。閉じた窓への知らせの失敗は捨てる。"""
        window = self._window
        if window is None or self._closing:
            return
        try:
            notify(window, event)
        except Exception:  # noqa: BLE001 - 閉じた窓への知らせの失敗は捨てる
            pass

    def _send_notice(self, title: str, body: str) -> None:
        self._send_page({"type": NOTICE_EVENT, "title": title, "body": body, "ok": msg.DIALOG_OK})

    def _open_folders(self, before: Path, after: Path) -> None:
        """フォルダー 2 つを、組ごとのタブで開く(REQ-448 §2)。扱っている途中と尋ねている間に落ちた分は受けない。"""
        with self._lock:
            if self._closing or self._opening or self._ask is not None:
                return
            self._opening = True
        try:
            self._open_pairs(before, after)
        finally:
            with self._lock:
                self._opening = False

    def _open_pairs(self, before: Path, after: Path) -> None:
        try:
            pairing = pair_by_name(before, after)
        except PairingError as exc:
            self._send_notice(msg.BATCH_SETUP_FAILED_TITLE, str(exc))
            return
        count = len(pairing.pairs)
        if count == 0:
            self._send_notice(msg.COMPARE_DROP_TITLE, msg.COMPARE_DROP_FOLDER)
            return
        reused = self._unused_tab()
        with self._lock:
            over = self._tabs_after(count, reused) > TAB_LIMIT
        if over:
            self._ask_batch(before, after, count)
            return
        loaded, failed = _read_pairs(pairing)
        if loaded and not self._open_loaded(loaded, count):
            self._ask_batch(before, after, count)
            return
        body = _skipped_body(pairing, failed)
        if body is not None:
            self._send_notice(msg.COMPARE_FOLDERS_SKIPPED_TITLE, body)

    def _tabs_after(self, count: int, reused: _Tab | None) -> int:
        """ロックの中で呼ぶ。count 組を開いた後のタブの数。最初の組を入れる空のタブ reused は、増えないので数えない。"""
        return count + len(self._tabs) - (1 if reused is not None and reused in self._tabs else 0)

    def _open_loaded(self, loaded: list[dict[str, SideSource]], count: int) -> bool:
        """読んだ組をタブに入れて、最初の組のタブを出す。開いた後のタブが 20 を超えるなら、1 つも開かず False。"""
        reused = self._unused_tab()
        with self._lock:
            if self._closing:
                return True
            if self._tabs_after(count, reused) > TAB_LIMIT:
                return False
            tabs = [reused] if reused is not None and reused in self._tabs else []
            added = [self._new_tab(activate=False) for _ in range(len(loaded) - len(tabs))]
            tabs += added
        for tab in added:
            self._attach_ai(tab)
        first: _Tab | None = None
        for tab, sources in zip(tabs, loaded):
            if not tab.api._load_pair(sources):
                with self._lock:  # 読む間に空のタブが使われた
                    if self._closing or len(self._tabs) >= TAB_LIMIT:
                        continue
                    tab = self._new_tab(activate=False)
                self._attach_ai(tab)
                tab.api._load_pair(sources)
            self._refresh(tab.number)
            first = first or tab
        if first is not None:
            self._move_to(first)
        return True

    def _ask_batch(self, before: Path, after: Path, count: int) -> None:
        with self._lock:
            ask = _FolderAsk(self._next_ask, before, after)
            self._next_ask += 1
            self._ask = ask
        self._send_page(
            {
                "type": ASK_EVENT,
                "id": ask.number,
                "title": msg.COMPARE_FOLDERS_TITLE,
                "body": msg.COMPARE_FOLDERS_OVER.format(count=count, limit=TAB_LIMIT),
                "yes": msg.DIALOG_YES,
                "no": msg.COMPARE_TAB_CLOSE_CONFIRM_NO,
            }
        )

    def _answer_folders(self, number: Any, yes: Any) -> dict[str, Any]:
        with self._lock:
            ask = self._ask
            if ask is None or type(number) is not int or number != ask.number or self._closing:
                return _failure(msg.gui_web_call_failed())
            self._ask = None
        if yes is not True or self._session._open_batch_folders(ask.before, ask.after):
            return {"ok": True}
        notice = {"title": msg.COMPARE_FOLDERS_TITLE, "body": msg.COMPARE_FOLDERS_BATCH_FAILED, "ok": msg.DIALOG_OK}
        return {"ok": True, "notice": notice}

    def _open_saved(self, tab: _Tab, args: list[Any]) -> dict[str, Any]:
        """tab の「保存した結果を開く…」(REQ-448 §4)。tab が使っていない空のタブならそこに、違えば新しいタブに出す。

        返すのは、押したタブの今の状態(新しいタブの枠は自分で状態を読む)。
        """
        if len(args) != 1:
            return _failure(msg.gui_web_call_failed())

        def full() -> dict[str, Any]:
            limit = {
                "title": msg.COMPARE_OPEN_FAILED_TITLE,
                "body": msg.COMPARE_TABS_LIMIT.format(limit=TAB_LIMIT),
                "ok": msg.DIALOG_OK,
            }
            return {**tab.api._state_for(PANE_COMPARE), "notice": limit}

        if not tab.api._unused() and len(self._tab_list()) >= TAB_LIMIT:
            return full()  # 選ばせる前に確かめる
        reply, loaded = tab.api._pick_saved(args[0])
        if loaded is None:
            tab.api._notify_other(PANE_COMPARE)
            return reply
        target = tab
        if not tab.api._show_saved(loaded, only_unused=True):
            with self._lock:
                if self._closing:
                    return _failure(msg.gui_web_call_failed())
                if len(self._tabs) >= TAB_LIMIT:
                    target = None
                else:
                    target = self._new_tab(activate=False)
            if target is None:
                return full()
            self._attach_ai(target)
            target.api._show_saved(loaded)
            # AI の窓があると、結果を入れる前に新しい枠ができて空の状態を読むことがある。入れた後に読み直させる
            target.api._changed()
        self._move_to(target)
        tab.api._notify_other(PANE_COMPARE)
        return tab.api._state_for(PANE_COMPARE)

    def _new_tab(self, activate: bool = True) -> _Tab:
        """ロックの中で呼ぶ。空のタブを足す。activate なら今のタブにする。"""
        number = self._next_number
        self._next_number += 1
        voice = None if self._voices is None else self._voices.tab()
        tab = _Tab(number, self._make_api(self._session, voice=voice, **self._api_args))
        tab.api._others_source = self._other_rows_of
        if self._window is not None:
            self._attach_window(tab)
        self._tabs.append(tab)
        if activate:
            self._current = number
        return tab

    def _attach_window(self, tab: _Tab) -> None:
        tab.window = TabWindow(self._window, tab.number, self._on_sent)
        tab.api._attach(tab.window)

    def _attach_ai(self, tab: _Tab) -> None:
        """ロックの外で呼ぶ。AI の窓が開いていれば、tab につなぐ。"""
        window = self._ai_window
        if window is None:
            return
        tab.ai_window = TabWindow(window, tab.number)
        tab.api._ai_attached(tab.ai_window)
        if self._ai_window is None:
            tab.api._ai_detached()  # つなぐ間に閉じた

    def _on_sent(self, number: int, event: dict[str, Any]) -> None:
        if event.get("type") == CHANGED_EVENT:
            self._refresh(number)

    def _voice_broadcast(self, _destination: str, payload: dict[str, Any]) -> None:
        """音声入力の状態と音量。比較の窓(窓のページが全部の枠へ渡す)と AI の窓へ、タブの番号を付けずに 1 回ずつ。"""
        for window in (self._window, self._ai_window):
            if window is None:
                continue
            try:
                notify(window, payload)
            except Exception:  # noqa: BLE001 - 閉じた窓への知らせの失敗は捨てる
                pass

    def _names_job(self, tab: _Tab) -> Callable[[], None] | None:
        """ロックの中で呼ぶ。入力が変わっていれば、機器の名前を求める仕事を返す。"""
        key = (tab.facts.before, tab.facts.after)
        if key == tab.names_key:
            return None
        tab.names_key = key
        tab.before_devices = tab.after_devices = ()
        if key == (None, None):
            return None

        def job() -> None:
            try:
                before, after = (() if source is None else device_names(source.text) for source in key)
            except Exception:  # noqa: BLE001 - 名前が分からなければファイルの名前のまま
                return
            with self._lock:
                if tab not in self._tabs or tab.names_key is not key:
                    return
                tab.before_devices, tab.after_devices = before, after
            self._publish()

        return job

    def _compose(self) -> tuple[dict[str, Any], bool]:
        """ロックの中で呼ぶ。今のタブの行の形と、前に作った物から変わったか。"""
        names = tab_names(
            [(tab_name(tab.facts, tab.after_devices, tab.before_devices), tab.facts) for tab in self._tabs]
        )
        entries = []
        for tab, name in zip(self._tabs, names):
            mark = tab_mark(tab.facts, tab.unread)
            entries.append(
                {
                    "id": tab.number,
                    "name": name,
                    "title": tab_title(name, tab.facts),
                    "mark": None if mark is None else {"kind": mark.kind, "text": mark.text},
                    "close_label": msg.COMPARE_TAB_CLOSE_LABEL.format(name=name),
                    "heading": msg.COMPARE_TAB_AI_HEADING.format(name=name),
                }
            )
        changed = (entries, self._current) != self._sent
        if changed:
            self._sent = (entries, self._current)
            self._revision += 1
        return {"tabs": entries, "current": self._current, "revision": self._revision}, changed

    def _take_row(self, tab: _Tab) -> None:
        """ロックの外で呼ぶ。tab の写しを取り直す。タブが 1 つだけのときは求めない(ほかに配る先が無い)。"""
        with self._lock:
            several = len(self._tabs) > 1
        try:
            tab.row = tab.api._other_row() if several else None
        except Exception:  # noqa: BLE001 - 一覧のために操作を止めない
            tab.row = None

    def _push_rows(self) -> None:
        """ロックの外で呼ぶ。全部のタブに、ほかのタブの一覧(番号・名前・写し)を配り、変わったタブに読み直させる。"""
        with self._lock:
            if self._closing or self._sent is None:
                return
            tabs = list(self._tabs)
        if len(tabs) > 1:
            for tab in tabs:
                if tab.row is None:
                    self._take_row(tab)
        with self._lock:
            if self._closing or self._sent is None:
                return
            tabs = list(self._tabs)
            self._rows_revision += 1
            revision = self._rows_revision
            names = {entry["id"]: entry["name"] for entry in self._sent[0]}
            rows = [(tab.number, names[tab.number], tab.row) for tab in tabs if tab.row is not None and tab.number in names]
        for tab in tabs:
            if tab.api._set_other_rows(revision, tuple(row for row in rows if row[0] != tab.number)):
                tab.api._changed()

    def _other_rows_of(self, numbers: tuple[int, ...]) -> dict[int, TabRow]:
        """送る直前の取り直し(CompareApi がロックの外で呼ぶ)。閉じたタブは入れない。"""
        found: dict[int, TabRow] = {}
        for number in numbers:
            tab = self._find(number)
            if tab is not None:
                found[number] = tab.api._other_row()
        return found

    def _publish(self) -> dict[str, Any]:
        """タブの行の形を返し、変わっていれば窓へ知らせる(ロックの外で呼ぶ。知らせの順が入れ替わっても、番号で古い物を捨てられる)。"""
        with self._lock:
            state, changed = self._compose()
            windows = [w for w in (self._window, self._ai_window) if w is not None] if changed else []
            if self._closing:
                windows = []
        for window in windows:
            try:
                notify(window, {"type": TABS_EVENT, **state})
            except Exception:  # noqa: BLE001 - 閉じた窓への知らせの失敗は捨てる
                pass
        self._push_rows()
        return state

    def _tabs_reply(self) -> dict[str, Any]:
        return {"ok": True, **self._publish()}

    def _leave(self, tab: _Tab) -> None:
        """今のタブから移る前に呼ぶ。ここまでの返事は見たことにする。"""
        self._refresh(tab.number)

    def _add_tab(self) -> dict[str, Any]:
        previous = self._current_tab()
        if previous is not None:
            self._leave(previous)
        with self._lock:
            if self._closing:
                return _failure(msg.gui_web_call_failed())
            if len(self._tabs) >= TAB_LIMIT:
                return _failure(msg.COMPARE_TABS_LIMIT.format(limit=TAB_LIMIT))
            tab = self._new_tab()
        if previous is not None:
            previous.api._voice_cancel_recording()  # タブを替えたら録音と直しを取り消す
        self._attach_ai(tab)
        self._refresh(tab.number)
        return self._tabs_reply()

    def _select_tab(self, number: Any) -> dict[str, Any]:
        tab = self._find(number)
        if tab is None:
            return _failure(msg.gui_web_call_failed())
        previous = self._current_tab()
        if previous is not tab:
            if previous is not None:
                self._leave(previous)
            with self._lock:
                self._current = tab.number
            if previous is not None:
                previous.api._voice_cancel_recording()
            self._refresh(tab.number)
        return self._tabs_reply()

    def _close_tab(self, number: Any, confirmed: Any) -> dict[str, Any]:
        tab = self._find(number)
        if tab is None:
            return _failure(msg.gui_web_call_failed())
        if confirmed is not True and tab.api._tab_facts().needs_confirm:
            self._refresh(tab.number)
            state = self._publish()
            name = next((entry["name"] for entry in state["tabs"] if entry["id"] == tab.number), "")
            confirm = {
                "title": msg.COMPARE_TAB_CLOSE_CONFIRM_TITLE,
                "body": msg.COMPARE_TAB_CLOSE_CONFIRM_BODY.format(name=name),
                "yes": msg.COMPARE_TAB_CLOSE_CONFIRM_YES,
                "no": msg.COMPARE_TAB_CLOSE_CONFIRM_NO,
            }
            return {"ok": True, "confirm": confirm, **state}
        added: _Tab | None = None
        with self._lock:
            if tab not in self._tabs or self._closing:
                return _failure(msg.gui_web_call_failed())
            index = self._tabs.index(tab)
            self._tabs.remove(tab)
            for window in (tab.window, tab.ai_window):
                if window is not None:
                    window._close_tab()
            if not self._tabs:
                added = self._new_tab()
            elif self._current == tab.number:
                self._current = self._tabs[min(index, len(self._tabs) - 1)].number  # 右隣。無ければ左隣
        self._retire(tab)
        if added is not None:
            self._attach_ai(added)
        self._refresh(self._current)
        return self._tabs_reply()

    def _retire(self, tab: _Tab) -> None:
        """閉じたタブの後始末。比較と AI を止め(窓を閉じるときと同じ処理)、門の見張りを外し、入力・結果・会話を捨てる。"""
        api = tab.api
        try:
            api._closed()
        finally:
            self._session.unwatch(api)
        api._forget()
        tab.methods.clear()
        tab.facts = TabFacts()
        tab.row = None
        tab.names_key = (None, None)
        self._session.gate_changed(api)  # 番が来るタブを動かす

    def _tab_call(self, number: Any, name: Any, args: Any) -> dict[str, Any]:
        tab = self._find(number)
        if tab is None or not isinstance(name, str) or name not in CALLABLE or not isinstance(args, list):
            return _failure(msg.gui_web_call_failed())
        method = tab.methods.get(name)
        if method is None:  # 閉じている途中
            return _failure(msg.gui_web_call_failed())
        try:
            if name == "open_result":
                return self._open_saved(tab, args)
            return method(*args)
        finally:
            self._refresh(tab.number)
