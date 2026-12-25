"""pywebview の窓を開く(ADR-0074 / REQ-103 §3・REQ-104 §3・REQ-105 §2・REQ-106 §2)。

既定は比較の画面(static/compare_tabs.html。タブの行と枠だけを持ち、枠の中が static/compare.html。ADR-0294 / REQ-447)。
そこから設定の窓と一括比較の窓を開く(gui_web/session.py の WebSession)。
設定の画面だけ(static/settings.html)、一括比較の画面だけ(static/batch.html)と、見本のページ(static/sample.html)も単独で開ける。

- 表示部品は pywebview の既定(Windows は WebView2、Mac は WKWebView)。start に gui= を渡さない
- HTTP サーバーを使わない(start の http_server は既定の False のまま)。pywebview はファイルのパスを渡すと
  http_server=False でも内部のサーバーを立てるので、ページは file:// の URL で渡す(webview.util.is_local_url)
- 窓は、比較の画面が 1180×860(最小 800×600)、設定の画面が 960×760、一括比較の画面が 1180×900(最小 800×640。
  どれも今の wx の窓と同じ)、見本が 1180×860(どれも論理の大きさ)。作業領域が取れれば、その中に収めて中央に置く(REQ-95)。
  一括比較の窓も比較の窓の位置によらず作業領域の中央に置く(wx の窓が画面の下にはみ出す点を直す。ADR-0074 決定4)。
  比較の窓と一括比較の窓は文字を選べるようにする(text_select。差分の文字をコピーできるように。pywebview の既定は選べない)。
  作業領域が取れるのは Windows だけ(Screen.frame が WinForms の WorkingArea)。Mac の frame は画面全体なので飛ばす
- Windows で WebView2 が無いと、pywebview は古い IE の部品(mshtml)に切り替わる。そのときは窓を開かずに止める
- 比較の窓へのファイルのドロップと、一括比較の窓へのフォルダとマニフェストのドロップは、読み込みの後に watch_drop で
  印の要素(#drop-anchor)の drop を Python の側で受ける(REQ-110・REQ-115・REQ-205)。dragover と document の drop は
  画面のスクリプト(static/js/drop.js)が止め、ファイルの一覧だけを印の要素へ送る(ADR-0147)。
  一括比較の窓は単独で開いたとき(--batch)も受ける
- AI の窓(static/ai_pane.html。ADR-0160 / REQ-220)は比較の窓の AI の面の「↗」で開く。560×800(最小 360×480)、文字を選べる。
  比較の画面のときだけ WebSession に渡す(--batch・--settings では開かない)
- 「ログを見る」の窓(static/log_view.html。ADR-0248 決定2 / REQ-377)は比較の窓の「ログを見る…」で開く。1180×860(最小 800×600)、
  文字を選べる、作業領域の中央。比較の画面のときだけ WebSession に渡す(--batch・--settings では開かない。起動の引数は無い)。
  ファイルのドロップは、窓の読み込みの後に WebSession が watch_drop で受ける
- Windows の exe で動いているときだけ、start に storage_path として設定のフォルダーの webview を渡す(ADR-0186 決定2。
  WebView2 の作業のデータを、展開したフォルダーの外に作らない)。private_mode は渡さない(既定の真のまま)
- start が戻った後は、ほかの非デーモンのスレッドを合わせて最大2秒待ってから os._exit で終わる(REQ-111。pywebview の
  js_api の呼び出しのスレッドが、窓が閉じた後の evaluate_js で待ち続け、Python の終了処理を止めることがあるため)

- 画面の色(ADR-0189 / REQ-256 §5): 設定ファイルの [gui] theme を run の中で 1 回読み、比較・--settings・見本の窓の url に
  付ける(gui_web/theme.py。light・dark だけ。URL の # の後ろ)。設定・一括比較・AI の窓は WebSession が開くときに付ける

- Windows の exe で画面を開けなかったときは、今の知らせの前に同梱のファイルの抜けを確かめ、欠けていれば展開し直すよう
  知らせる(ADR-0192 / REQ-263。gui_web/bundled_files.py。run の 3 か所の知らせ)
- Windows の exe では、run の最初(import webview の前)に同梱のフォルダーの「インターネットから取った」印を外す。
  欠けが無いのに印が残っていて開けなかったときは、「許可する」で展開し直すよう知らせる(ADR-0196 / REQ-274)

- 動いている間のアイコン(ADR-0246 / REQ-373。gui_web/app_icon.py): start の直前に AppIcon.startup() で設定の
  [gui] character を読み、オンならキャラクター版、オフならピクセル風の画像のパス(Mac は PNG、Windows は .ico)を icon= に渡す。
  画像が無い・ほかの OS なら icon= を渡さない。保存したときの切り替えは WebSession.publish(--settings だけのときは
  SettingsApi の保存の後の口)が AppIcon.follow を呼ぶ

- 窓を作るまでに比較の部品(diff_engine・config_parser・マスキングの表・core.compare。hier_config・pydantic を読む)を読まない
  (ADR-0290)。窓の最初の読み込みの後に、daemon のスレッド(driftpilot-warmup)が warm_up でまとめて読んでおく(start_warmup)

webview は run() の中で読む(このモジュールは pywebview 無しでも読める。テストは偽物に差し替える)。
"""

import importlib
import os
import platform
import sys
import threading
import time
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import Any

from driftpilot.gui_web import app_icon as app_icon_module
from driftpilot.gui_web import bundled_files
from driftpilot.gui_web import theme as theme_module
from driftpilot.gui_web.bridge import Api, create_window_with_public_api
from driftpilot.gui_web.compare_api import CompareApi
from driftpilot.gui_web.compare_tabs_api import CompareTabsApi
from driftpilot.gui_web.session import WebSession
from driftpilot.gui_web.settings_api import SettingsApi
from driftpilot.gui_web.theme import themed_url, themed_window
from driftpilot.gui_web.voice import VoiceHub
from driftpilot.llm_settings import portable_settings_dir
from driftpilot.messages import (
    COMPARE_TITLE,
    SETTINGS_TITLE,
    gui_web_files_blocked,
    gui_web_files_missing,
    gui_web_start_failed,
    webview2_missing,
)

TITLE = "DriftPilot"
SIZE = (1180, 860)
PAGE = "static/sample.html"
# 比較の画面(REQ-105)。窓の題・大きさ・最小の大きさは wx の比較画面と同じ
COMPARE_SIZE = (1180, 860)
COMPARE_MIN_SIZE = (800, 600)
# 比較の窓のページはタブの行と枠だけ。枠の中が static/compare.html(ADR-0294 決定12 / REQ-447)
COMPARE_PAGE = "static/compare_tabs.html"
# 設定の画面(REQ-104)。窓の題は wx の設定画面と同じ SETTINGS_TITLE
SETTINGS_SIZE = (960, 760)
SETTINGS_PAGE = "static/settings.html"
# 一括比較の画面(REQ-106)。窓の題(BATCH_TITLE)・大きさ・最小の大きさは wx の一括比較画面と同じ
BATCH_SIZE = (1180, 900)
BATCH_MIN_SIZE = (800, 640)
BATCH_PAGE = "static/batch.html"
# AI の窓(ADR-0160 決定2 / REQ-220)。比較の窓の AI の面の「↗」で開く。窓の題は AI_PANE_TITLE。位置と大きさは保存しない
AI_PANE_SIZE = (560, 800)
AI_PANE_MIN_SIZE = (360, 480)
AI_PANE_PAGE = "static/ai_pane.html"
# 「ログを見る」の窓(ADR-0248 決定2 / REQ-377)。比較の窓の「ログを見る…」で開く。窓の題は LOG_VIEW_TITLE。
# 大きさ・最小の大きさは比較の窓と同じ。位置と大きさは保存しない。起動の引数は無い
LOG_VIEW_SIZE = (1180, 860)
LOG_VIEW_MIN_SIZE = (800, 600)
LOG_VIEW_PAGE = "static/log_view.html"
# Windows の WebView2 の表示部品の名前(webview.renderer)。これ以外は WebView2 が無いとみなす
WEBVIEW2 = "edgechromium"
# Windows の exe のときに WebView2 の作業のデータを置く、設定のフォルダーの中のフォルダー(ADR-0186 決定2)
WEBVIEW_STORAGE_DIR = "webview"
# start が戻った後に、ほかの非デーモンのスレッドを待つ時間の合計の上限(秒。REQ-111)と、プロセスを終わらせる関数。
# どちらもテストで差し替える(tests/conftest.py で _exit を何もしない関数にする)
EXIT_WAIT_SECONDS = 2.0
# 音声入力の子を止める処理を、終わるまで待つ時間の上限(秒。ADR-0233 決定2。止めるのは 5 秒+2 秒まで)
VOICE_STOP_WAIT_SECONDS = 8.0
_exit = os._exit

# 窓が出た後の裏の先読み(ADR-0290 決定3・4)。窓を作るまでに読まなかった比較の部品を、daemon のスレッド 1 本で読んでおく。
# 先読みが済む前に来た操作は、Python の import の仕組みが読み込みの済むのを待たせる(待つ画面は作らない)。
# 先読みの中の例外は握る(窓を閉じない。今はログの口が無いので何も書かない。その部品を使う操作のときに今のエラーの出し方で出る)。
# 窓を閉じるときに待たない(daemon)。テストはスレッドを立てる関数 start_warmup を差し替えて止める
WARMUP_THREAD = "driftpilot-warmup"
WARMUP_MODULES = (
    "hier_config",
    "pydantic",
    "ntc_templates",
    "textfsm",
    "driftpilot.config_parser",
    "driftpilot.diff_engine",
    "driftpilot.llm_analyzer.mask_patterns",
    "driftpilot.llm_analyzer.masking",
    "driftpilot.llm_analyzer.analyze",
    "driftpilot.core.compare",
    "driftpilot.core.config_facts",
    "driftpilot.core.state_summary",
)


def warm_up(modules: tuple[str, ...] | None = None) -> None:
    """比較の部品(WARMUP_MODULES)を 1 つずつ読む。読めない部品があっても例外は出さず、残りを読む。"""
    for name in WARMUP_MODULES if modules is None else modules:
        try:
            importlib.import_module(name)
        except Exception:  # noqa: BLE001 - 先読みは窓を止めない。その部品を使う操作のときに、今のエラーの出し方で出る
            pass


def start_warmup() -> threading.Thread | None:
    """先読み(warm_up)を、名前 WARMUP_THREAD の daemon のスレッド 1 本で始める。スレッドを立てられなくても例外は出さない(None)。"""
    try:
        thread = threading.Thread(target=warm_up, name=WARMUP_THREAD, daemon=True)
        thread.start()
    except Exception:  # noqa: BLE001 - 立てられなくても窓は動く(使うときに読む)
        return None
    return thread


def page_path(page: str = PAGE) -> Path:
    return Path(str(resources.files("driftpilot.gui_web").joinpath(page))).resolve()


def page_url(page: str = PAGE) -> str:
    """ページの file:// の URL(省くと見本のページ)。"""
    return page_path(page).as_uri()


def _primary(screens: list[Any]) -> Any | None:
    """主の画面(WinForms の Screen.Primary)。分からなければ先頭。"""
    for screen in screens:
        if getattr(getattr(screen, "frame", None), "Primary", False) is True:
            return screen
    return screens[0] if screens else None


def work_area(screen: Any, system: str | None = None) -> tuple[int, int, int, int] | None:
    """画面の作業領域 (x, y, 幅, 高さ)。Windows で frame が X・Y・Width・Height を持つときだけ。取れなければ None。"""
    if (system or platform.system()) != "Windows" or screen is None:
        return None
    frame = getattr(screen, "frame", None)
    try:
        x, y, width, height = int(frame.X), int(frame.Y), int(frame.Width), int(frame.Height)
    except (AttributeError, TypeError, ValueError):
        return None
    if width <= 0 or height <= 0:
        return None
    return x, y, width, height


def window_geometry(screens: list[Any], system: str | None = None, size: tuple[int, int] = SIZE) -> dict[str, int]:
    """create_window に渡す大きさと位置。作業領域が取れれば、幅と高さをその中に収めて中央に置く。

    単位は pywebview の Screen と同じ論理の大きさ(pywebview 自身の中央寄せと同じ計算)。
    作業領域が取れなければ大きさだけを返す(位置は pywebview の既定で画面の中央)。
    """
    width, height = size
    area = work_area(_primary(screens), system)
    if area is None:
        return {"width": width, "height": height}
    x, y, area_width, area_height = area
    width, height = min(width, area_width), min(height, area_height)
    return {"width": width, "height": height, "x": x + (area_width - width) // 2, "y": y + (area_height - height) // 2}


def uses_legacy_engine(system: str, renderer: str | None) -> bool:
    """Windows で WebView2 ではない表示部品(WebView2 Runtime が無い)になったか。"""
    return system == "Windows" and renderer != WEBVIEW2


# ドロップの印の要素(static/compare.html・batch.html の <div id="drop-anchor" hidden>。REQ-205 / ADR-0147 決定2)
DROP_ANCHOR = "#drop-anchor"


def watch_drop(window: Any, on_drop: Callable[[Any], None]) -> None:
    """比較の窓と一括比較の窓の印の要素(#drop-anchor)の drop を Python の側で受ける(REQ-110・REQ-115・REQ-205 / ADR-0147)。

    窓の読み込みの後(window.events.loaded)に呼ぶ。document の事象には登録しない(pywebview は事象のたびに事象の物を
    文字にするので、document に登録すると画面全体が文字になる)。dragover と document の drop は static/js/drop.js が
    既定の動きと親への伝わりを止め、ファイルの一覧だけを持つ新しい事象を印の要素へ送る。その事象は作り物なので、
    ここでは既定の動きを止めず、on_drop をそのまま登録する。pywebview は drop の事象の dataTransfer.files に
    pywebviewFullPath を足し、事象ごとに別のスレッドで on_drop を呼ぶ。

    印の要素が取れなければ登録しない(窓を落とさない)。DOM は読み込みのたびに登録を空にするので、読み込みのたびに
    登録し直しても二重には呼ばれない。
    """
    anchor = window.dom.get_element(DROP_ANCHOR)
    if anchor is None:
        return
    anchor.events.drop += on_drop


def _kill_running_cli() -> None:
    """LLM の CLI の子を止める口(cli_client.kill_running)があれば呼ぶ。無い・例外が出ても何もしない。"""
    try:
        from driftpilot.llm_analyzer import cli_client

        kill_running = getattr(cli_client, "kill_running", None)
        if callable(kill_running):
            kill_running()
    except Exception:  # noqa: BLE001 - 終わる処理を止めない
        pass


def _finish(code: int) -> None:
    """全部の窓が閉じた後に、プロセスを必ず終わらせる(REQ-111 §2)。

    ① ほかの非デーモンのスレッドを合わせて最大 EXIT_WAIT_SECONDS 秒待つ(保存の途中の呼び出しを終わらせるため)
    ② 標準出力と標準エラーを flush する(窓だけの配る形では None のことがある)
    ③ _exit(code)

    ① の前に、動いている LLM の CLI の子を止める(B29。cli_client に kill_running があるときだけ。失敗しても終わるのは止めない)
    """
    _kill_running_cli()
    deadline = time.monotonic() + EXIT_WAIT_SECONDS
    current, main = threading.current_thread(), threading.main_thread()
    for thread in threading.enumerate():
        if thread is current or thread is main or thread.daemon or not thread.is_alive():
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        thread.join(remaining)
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        try:
            stream.flush()
        except (OSError, ValueError):  # 閉じた流れ。終わるのを止めない
            pass
    _exit(code)


def _bundle_notice() -> str | None:
    """Windows の exe で同梱のファイルが欠けているとき、または印が残っているときの知らせ(ADR-0192・ADR-0196)。

    欠けの確かめが先。欠けが無く、固定の一覧のどれかに「インターネットから取った」印が残っていれば、その知らせ。
    どちらも無い・確かめない・確かめで例外が出たら None。

    例外は握りつぶす(確かめのせいで今の知らせが出ないことが無いように)。
    """
    try:
        missing = bundled_files.missing_bundled_files()
        if missing:
            return gui_web_files_missing(bundled_files.windows_name(missing[0]), len(missing) - 1)
        marked = bundled_files.marked_bundled_files()
        if marked:
            return gui_web_files_blocked(bundled_files.windows_name(marked[0]))
        return None
    except Exception:  # noqa: BLE001
        return None


def run(
    sample: bool = False,
    settings: bool = False,
    batch: bool = False,
    report: Callable[[str], None] | None = None,
    launch: dict[str, Any] | None = None,
) -> int:
    """窓を開き、閉じたら 0。表示部品が使えない・WebView2 が無ければ案内を出して 2。

    案内の文は report に渡す(省くと標準エラー。gui_web.print_error。REQ-107 §4)。

    start が戻った後は _finish でプロセスを終わらせる(REQ-111。_exit を差し替えたテストでは 0 を返す)。

    省くと比較の画面。sample なら見本のページ、settings なら設定の画面だけ、batch なら一括比較の画面だけ
    (設計側の確かめのため。比較の窓が無いので「比較画面で開く」は押せない)。

    launch は更新の後の起動(REQ-253 §7): {"notice": 知らせの文, "started_marker": started-ok のパスか None}。
    比較の画面と一括比較の画面の WebSession に渡す(gui_web.main が --update-started・--update-failed のときだけ渡す)。
    """
    # Windows の exe では、pywebview を読む前に同梱のフォルダーの印を外す(ADR-0196)。外せたかは利用者に関係ない。
    # 例外は握りつぶす(外す処理のせいで起動を止めない)
    try:
        bundled_files.unblock_bundled_files()
    except Exception:  # noqa: BLE001
        pass

    import webview

    from driftpilot.gui_web import print_error

    tell = report or print_error
    try:
        screens = list(webview.screens)  # 表示部品の初期化もここで起きる(webview.renderer が決まる)
    except Exception as exc:  # noqa: BLE001 - pythonnet・pyobjc の抜けは様々な例外になる。型名だけを添える
        tell(_bundle_notice() or gui_web_start_failed(type(exc).__name__))
        return 2
    if uses_legacy_engine(platform.system(), webview.renderer):
        tell(_bundle_notice() or webview2_missing())
        return 2
    # 画面の色(ADR-0189)。最初に開く窓の url に付ける(light・dark だけ。system は付けない)。
    # 設定・一括比較・AI の窓を WebSession が開くときは、そのつど読む(settings_window など元の url のまま渡す)
    theme = theme_module.current_theme()
    settings_window = {"url": page_url(SETTINGS_PAGE), **window_geometry(screens, size=SETTINGS_SIZE)}
    batch_window = {
        "url": page_url(BATCH_PAGE),
        "min_size": BATCH_MIN_SIZE,
        "text_select": True,
        **window_geometry(screens, size=BATCH_SIZE),
    }
    ai_window = {
        "url": page_url(AI_PANE_PAGE),
        "min_size": AI_PANE_MIN_SIZE,
        "text_select": True,
        **window_geometry(screens, size=AI_PANE_SIZE),
    }
    log_view_window = {
        "url": page_url(LOG_VIEW_PAGE),
        "min_size": LOG_VIEW_MIN_SIZE,
        "text_select": True,
        **window_geometry(screens, size=LOG_VIEW_SIZE),
    }
    voice: VoiceHub | None = None
    app_icon = app_icon_module.AppIcon(webview_module=webview)  # 動いている間のアイコン(REQ-373)
    launch_args = (
        {}
        if launch is None
        else {"launch_notice": launch.get("notice"), "started_marker": launch.get("started_marker")}
    )
    # 窓に渡す js_api は、公開のメソッドだけを持つ入れ物に包む(B11。pywebview は _ で始まる名前・点の名前も呼べるため)
    create_window = create_window_with_public_api(webview.create_window)
    try:
        if sample:
            create_window(
                TITLE, url=themed_url(page_url(PAGE), theme), js_api=Api(), **window_geometry(screens, size=SIZE)
            )
        elif settings:
            api = SettingsApi()
            window = create_window(SETTINGS_TITLE, js_api=api, **themed_window(settings_window, theme))
            api._attach(window)  # 知らせ(送っている最中)と「閉じる」に使う
            # 保存できたら動いている間のアイコンを切り替える(WebSession が無いので、ここで直接つなぐ。REQ-373)
            api._set_publish(lambda kinds, origin=None: app_icon.follow([window]))
            # 窓の上の × で閉じたときも「更新する」の準備を止めて捨てる(REQ-253 §5)。偽の窓に events が無くても動く
            events = getattr(window, "events", None)
            if events is not None and hasattr(events, "closed"):
                events.closed += api._on_closed
        elif batch:
            session = WebSession(
                create_window=create_window,
                settings_window=settings_window,
                batch_window=batch_window,
                watch_drop=watch_drop,
                app_icon=app_icon,
                **launch_args,
            )
            session.open_batch()  # 比較の窓をつながないので「比較画面で開く」は押せない
        else:
            # 設定の窓と一括比較の窓は、比較の画面の「設定…」「一括比較…」で同じ create_window で開く(start の後でも呼べる)。
            # 一括比較の窓のドロップは、WebSession が窓の読み込みの後に watch_drop で受ける。
            # AI の窓(ADR-0160)も同じ create_window で開く。ドロップは受けない(画面の drop.js が既定の動きを止めるだけ)
            session = WebSession(
                create_window=create_window,
                settings_window=settings_window,
                batch_window=batch_window,
                watch_drop=watch_drop,
                ai_window=ai_window,
                log_view_window=log_view_window,
                app_icon=app_icon,
                **launch_args,
            )
            # 音声入力(ADR-0233)。比較の画面のときだけ持つ。子の起動・止めるのは hub(窓を閉じる処理は待たせない)
            voice = VoiceHub()
            # 比較の窓の js_api はタブの入口(ADR-0294 / REQ-447)。タブごとの CompareApi は入口が作る
            compare = CompareTabsApi(session, voice=voice, make_api=CompareApi)
            window = create_window(
                COMPARE_TITLE,
                url=themed_url(page_url(COMPARE_PAGE), theme),
                js_api=compare,
                min_size=COMPARE_MIN_SIZE,
                text_select=True,
                **window_geometry(screens, size=COMPARE_SIZE),
            )
            session.attach_compare(compare, window)  # 知らせ・閉じる・ファイルのダイアログと、閉じたら設定・一括比較の窓も閉じる
            # ファイルのドロップは、読み込みの後に Python の側で受ける(画面のスクリプトからパスを受け取る口は作らない)
            # 最初の読み込みの後(窓が出た後)に、比較の部品の先読みを 1 回だけ始める(ADR-0290 決定3)
            warmed: list[bool] = []

            def on_loaded() -> None:
                if not warmed:
                    warmed.append(True)
                    start_warmup()
                watch_drop(window, compare._on_drop)

            window.events.loaded += on_loaded
    except Exception as exc:  # noqa: BLE001 - 窓を開く前の想定外の例外。型名だけを添えて案内して終わる
        if voice is not None:
            voice.close()
        tell(_bundle_notice() or gui_web_start_failed(type(exc).__name__))
        return 2
    try:
        # gui= と http_server= は渡さない(既定のまま)。Windows の exe のときだけ、WebView2 の作業のデータを
        # 設定のフォルダーの webview の中に置く(ADR-0186 決定2)。private_mode は渡さない(既定の真のまま)。
        # フォルダーが作れないときは pywebview が WebViewException を出し、下の「画面を開けない」の扱いに乗る
        # icon= は画像があるときだけ渡す(キャラクターがオンならキャラクター版、オフならピクセル風。REQ-373)
        start_args: dict[str, Any] = {}
        portable = portable_settings_dir()
        if portable is not None:
            start_args["storage_path"] = str(portable / WEBVIEW_STORAGE_DIR)
        icon = app_icon.startup()
        if icon is not None:
            start_args["icon"] = icon
        webview.start(**start_args)
    except webview.WebViewException as exc:
        if voice is not None:
            voice.close()
        tell(_bundle_notice() or gui_web_start_failed(type(exc).__name__))
        return 2
    if voice is not None:
        # 音声入力の子を止める処理(窓を閉じたときに始まっている)が終わるのを、最大 VOICE_STOP_WAIT_SECONDS 秒待つ。窓はもう無い
        voice.shutdown(VOICE_STOP_WAIT_SECONDS)
    _finish(0)
    return 0
