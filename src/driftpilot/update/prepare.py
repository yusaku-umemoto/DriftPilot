"""入れ替えの準備と起動時の掃除(ADR-0188 決定3 / REQ-253 §5・§6・§7)。今の版が行う。

- 入れ替える場所: windows_zip は DriftPilot.exe があるフォルダー(portable_settings_dir() の親)、mac_app は動いている .app
  (sys.executable の 3 つ上)
- 準備のフォルダー: Windows は <場所>\\_update\\<新しい版>\\(同じドライブ)、Mac は ~/Library/Caches/DriftPilot/update/<新しい版>/
- 流れ: 始める前の確かめ → SHA256SUMS.txt と .sig → 署名と一覧(verify_listing) → 配る物 → 大きさと指紋(verify_file)
  → 展開(Windows は zip を new/ へ、Mac は dmg から new/DriftPilot.app へ) → plan.json。
  署名が合わなければ配る物は取ってこない。1 つでも違えば、その後に進まない(展開もしない)
- やめた・失敗したときは準備のフォルダーを消す
- 新しい版の起動(start_applier)は、確かめの窓で「入れ替える」が押されたときだけ画面から呼ぶ
- 展開した後に中身の一覧(manifest.json。全部の項目の指紋・大きさ・リンクの先と plan.json の指紋)を書き、その指紋を
  PreparedUpdate に覚える。起動の直前に照らし直し、指紋は入れ替える側に --manifest-sha256 で渡す(bugfix 2026-12-09。
  一覧そのものは同じフォルダーにあるので、指紋は書き換えられない引数とメモリーで持つ)
- 配る物の名前の版・準備のフォルダー・plan.json の to_version は、確かめ(check)で見た最新の版だけ。一覧の版つきの名前が
  ほかの版を含めば断る(bugfix 2026-12-09)
- 掃除(cleanup_stale)は、配った物で動いているときだけ、10 分より古い準備のフォルダーと控えを消す。消せなくても誤りにしない。
  last-failed.log(ファイル)は消さない。古さは中のいちばん新しい物の時刻で見て、準備している DriftPilot の印
  (preparing.json。準備の側が 60 秒ごとに触り直す)の pid が動いている間は消さない(bugfix B30)。
  入れ替えの途中の記録(swap.json。swap.py)が途中の段か読めないときは、何も消さない。入れ替えが済んだ記録(committed・done)の
  ときと記録が無いときだけ、古い控えと入れる前の置き場を消す(2026-12-16)
- 起動のときの戻し(recover_interrupted)は、記録があるときだけ apply.recover を読んで呼ぶ(記録が無ければ apply を読まない)
- 展開した後に、入れ替える場所のボリュームの空きが、新しい中身の大きさ + 余りより少なければ止める(NotWritableError。2026-12-16)
- 更新できなかったときの知らせの印(failed-notice)は take_failed_notice が起動のときに消して、last-failed.log の場所を返す

取ってくる・展開する・起動する・待つ関数は差し替えられる(テストは偽物。本物のネットワーク・DriftPilot・hdiutil は動かさない)。
sys.executable を読むのは _executable だけ(テストはここを差し替えるか、target を渡す)。
"""

import json
import os
import platform as _platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from driftpilot import __version__
from driftpilot.llm_settings import portable_settings_dir
from driftpilot.messages import UPDATE_NO_ASSET_MAC, update_is_latest, update_no_space, update_not_writable
from driftpilot.update import download as _download
from driftpilot.update import swap as _swap
from driftpilot.update.check import (
    INSTALL_MAC_APP,
    INSTALL_WINDOWS_ZIP,
    STATE_NEWER,
    Asset,
    UpdateStatus,
    install_kind,
    parse_version,
)
from driftpilot.update.errors import (
    ContentError,
    IntegrityError,
    NoAssetError,
    NotNewerError,
    NotWritableError,
    UpdateCancelled,
    UpdateError,
    WrongLocationError,
)
from driftpilot.update.keys import TRUSTED_KEYS
from driftpilot.update.verify import (
    SIG_NAME,
    SUMS_NAME,
    MANIFEST_MAX_BYTES,
    ManifestMismatch,
    compare_manifest,
    listing_versions_match,
    manifest_bytes,
    manifest_entries,
    parse_manifest,
    sha256_bytes,
    verify_file,
    verify_listing,
)

# 決まった名前と値(REQ-253 §2・§5・§6)
UPDATE_DIR = "_update"
MAC_CACHE_PARTS = ("Library", "Caches", "DriftPilot", "update")
NEW_DIR = "new"
PLAN_NAME = "plan.json"
MANIFEST_NAME = "manifest.json"  # 展開した中身の一覧(準備のフォルダーの直下。指紋は入れ替える側へ引数で渡す。bugfix 2026-12-09)
FLAG_MANIFEST = "--manifest-sha256"
PLAN_MAX_BYTES = 64 * 1024
APPLIER_READY = "applier-ready"
STARTED_OK = "started-ok"
UPDATE_LOG = "update.log"
LAST_FAILED_LOG = "last-failed.log"
FAILED_NOTICE = "failed-notice"  # 失敗の知らせをまだ出していない印(準備の場所のすぐ下のファイル。掃除は消さない)
PREPARING_MARK = "preparing.json"  # 準備している DriftPilot の印(pid と始めた時刻)。準備の間は定期的に触り直す
PREPARING_MARK_MAX_BYTES = 4096
HEARTBEAT_SECONDS = 60  # 印を触り直す間隔
PREPARING_KEEP_SECONDS = 60 * 60  # 印の pid が動いていて、印をこの時間の中で触っていれば消さない(pid の使い回しの誤りを避ける)
APPLIER_WAIT_SECONDS = 30
APPLIER_POLL_SECONDS = 0.2
STALE_SECONDS = 10 * 60
MAC_ARCH = "arm64"
SUPPORTED_KINDS = (INSTALL_WINDOWS_ZIP, INSTALL_MAC_APP)
VERSION_DIR = re.compile(r"\d+\.\d+\.\d+")
WINDOWS_BACKUP_DIR = re.compile(r"backup-\d+\.\d+\.\d+")
MAC_BACKUP_APP = re.compile(r"\.DriftPilot-\d+\.\d+\.\d+-backup\.app")

# 段(progress の 1 つ目)。画面が進み具合の文にする
STAGE_DOWNLOADING = "downloading"
STAGE_VERIFYING = "verifying"
STAGE_PREPARING = "preparing"

# Windows の新しいプロセスの作り方(今の版と切り離す)。Mac でもテストできるよう、無ければ決まった数を使う
DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)

Progress = Callable[[str, int, int], None]


@dataclass(frozen=True)
class PreparedUpdate:
    """準備ができた更新。plan_path は準備のフォルダーの plan.json。"""

    to_version: str
    kind: str
    target: Path
    staging: Path
    plan_path: Path
    manifest_sha256: str = ""  # 展開した中身の一覧(manifest.json)の指紋。覚えておき、起動の前に照らす(bugfix 2026-12-09)


def _executable() -> str:
    """動いている実行ファイルのパス。sys.executable を読むのはここだけ。"""
    return sys.executable


def install_target(kind: str) -> Path:
    """入れ替える場所。windows_zip は portable_settings_dir() の親、mac_app は sys.executable の 3 つ上(.app)。"""
    if kind == INSTALL_WINDOWS_ZIP:
        portable = portable_settings_dir()
        if portable is None:
            raise NoAssetError
        return portable.parent
    if kind == INSTALL_MAC_APP:
        return Path(_executable()).resolve().parents[2]
    raise NoAssetError


def staging_root(kind: str, target: Path, home: Path | None = None) -> Path:
    """準備のフォルダーを置く場所(この中に <新しい版>/ を作る)。"""
    if kind == INSTALL_WINDOWS_ZIP:
        return Path(target) / UPDATE_DIR
    return (Path.home() if home is None else Path(home)).joinpath(*MAC_CACHE_PARTS)


def last_failed_log(kind: str, target: Path, home: Path | None = None) -> Path:
    """失敗のときに記録を写す場所(Windows は <場所>\\_update\\last-failed.log、Mac は準備の場所の last-failed.log)。"""
    return staging_root(kind, target, home) / LAST_FAILED_LOG


def applier_executable(kind: str, staging: Path) -> Path:
    """準備のフォルダーの新しい版の実行ファイル(入れ替える側として起動する)。"""
    if kind == INSTALL_WINDOWS_ZIP:
        return Path(staging) / NEW_DIR / "DriftPilot" / "DriftPilot.exe"
    return Path(staging) / NEW_DIR / _download.APP_NAME / Path(*_download.APP_BINARY)


def _find(assets: tuple[Asset, ...], name: str) -> Asset | None:
    for asset in assets:
        if asset.name == name:
            return asset
    return None


def _is_mac_wrong_place(target: Path) -> bool:
    text = str(target)
    return text.startswith("/Volumes/") or "AppTranslocation" in text


def _check_writable(kind: str, target: Path) -> None:
    """入れ替える場所に書けるか。Windows は _update を作り、その中に試しのフォルダーを作って消す。Mac は .app の親に試しのファイル。"""
    try:
        if kind == INSTALL_WINDOWS_ZIP:
            root = Path(target) / UPDATE_DIR
            root.mkdir(exist_ok=True)
            probe = Path(tempfile.mkdtemp(prefix=".probe-", dir=root))
            probe.rmdir()
        else:
            with tempfile.NamedTemporaryFile(prefix=".driftpilot-probe-", dir=Path(target).parent):
                pass
    except OSError:
        raise NotWritableError(update_not_writable(str(target))) from None


@dataclass(frozen=True)
class _Assets:
    package: Asset
    sums: Asset
    sig: Asset
    version: str = ""  # 確かめ(check)で見た最新の版を X.Y.Z の形にしたもの


def check_can_start(status: UpdateStatus, kind: str, target: Path, *, machine: str) -> _Assets:
    """始める前に止める場合を、次の順に確かめる。止めるときは UpdateError の子を上げる。

    1. 今の版より新しいか(NotNewerError) 2. Mac で /Volumes/ の下・AppTranslocation か(WrongLocationError)
    3. Mac で arm64 か(NoAssetError の Mac の文) 4. 配る物・SHA256SUMS.txt・.sig が名前のとおりあるか(NoAssetError)
    5. 大きさの上限(IntegrityError) 6. 書けるか(NotWritableError)
    """
    if kind not in SUPPORTED_KINDS:
        raise NoAssetError
    current = parse_version(__version__)
    latest = parse_version(status.latest)
    if status.state != STATE_NEWER or current is None or latest is None or latest <= current:
        raise NotNewerError(update_is_latest(__version__))
    if kind == INSTALL_MAC_APP:
        if _is_mac_wrong_place(Path(target)):
            raise WrongLocationError
        if machine != MAC_ARCH:
            raise NoAssetError(UPDATE_NO_ASSET_MAC)
    version = ".".join(str(part) for part in latest)
    package = _find(status.assets, _download.asset_name(kind, version))
    sums = _find(status.assets, SUMS_NAME)
    sig = _find(status.assets, SIG_NAME)
    if package is None or sums is None or sig is None:
        raise NoAssetError
    for asset, limit in (
        (package, _download.ASSET_MAX_BYTES),
        (sums, _download.SUMS_MAX_BYTES),
        (sig, _download.SIG_MAX_BYTES),
    ):
        if asset.size <= 0 or asset.size > limit:
            raise IntegrityError
    _check_writable(kind, Path(target))
    return _Assets(package, sums, sig, version)


def _tell(progress: Progress | None, stage: str, done: int = 0, total: int = 0) -> None:
    if progress is not None:
        progress(stage, done, total)


def _check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise UpdateCancelled


# --- 準備している印(B30。別に起動した DriftPilot の掃除が、準備の途中・確かめの窓の待ちの間に消さないように) ---

_heartbeats: dict[str, threading.Event] = {}
_heartbeats_lock = threading.Lock()


def write_preparing_mark(staging: Path, pid: int, now: float | None = None) -> Path:
    """準備のフォルダーに印(pid と始めた時刻)を書く。"""
    mark = Path(staging) / PREPARING_MARK
    body = {"pid": pid, "started": time.time() if now is None else now}
    mark.write_text(json.dumps(body) + "\n", encoding="utf-8")
    return mark


def start_heartbeat(staging: Path, interval: float = HEARTBEAT_SECONDS) -> threading.Event:
    """印を interval 秒ごとに触り直す裏の糸を始め、止める印(Event)を返す。

    取り込み・確かめ・展開と、確かめの窓の答えを待つ間ずっと触る。印が無くなった(準備のフォルダーを消した)・
    止める印が立った・DriftPilot が終わったときに止まる。印を作り直すことはしない(os.utime だけ)。
    """
    mark = Path(staging) / PREPARING_MARK
    stop = threading.Event()
    key = str(Path(staging))
    with _heartbeats_lock:
        old = _heartbeats.pop(key, None)
        if old is not None:
            old.set()
        _heartbeats[key] = stop

    def beat() -> None:
        while not stop.wait(interval):
            try:
                os.utime(mark)
            except OSError:
                break
        with _heartbeats_lock:
            if _heartbeats.get(key) is stop:
                del _heartbeats[key]

    threading.Thread(target=beat, name="driftpilot-update-heartbeat", daemon=True).start()
    return stop


def stop_heartbeat(staging: Path) -> None:
    """その準備のフォルダーの印を触り直す糸を止める(無ければ何もしない)。"""
    with _heartbeats_lock:
        stop = _heartbeats.pop(str(Path(staging)), None)
    if stop is not None:
        stop.set()


def prepare_update(
    status: UpdateStatus,
    *,
    cancel: threading.Event | None = None,
    progress: Progress | None = None,
    kind: str | None = None,
    target: Path | None = None,
    pid: int | None = None,
    home: Path | None = None,
    keys: Mapping[str, bytes] = TRUSTED_KEYS,
    download: Callable[..., Any] = _download.download,
    extract_zip: Callable[[Path, Path], Any] = _download.extract_zip,
    copy_app_from_dmg: Callable[[Path, Path], Any] = _download.copy_app_from_dmg,
    machine: str | None = None,
    free_bytes: Callable[[Path], int] = _swap.free_bytes,
) -> PreparedUpdate:
    """取ってきて確かめ、展開し、plan.json を書く(REQ-253 §5)。

    段が変わるたびに progress(段, 取れたバイト数, 全体のバイト数) を呼ぶ。段は downloading・verifying・preparing。
    例外(「やめる」を含む)のときは準備のフォルダーを消してから上げ直す。UpdateError でない思いがけない例外は ContentError。
    展開した後、入れ替える場所のボリュームの空き(free_bytes)が足りなければ NotWritableError(空きが足りない文)。
    """
    kind = install_kind() if kind is None else kind
    if kind not in SUPPORTED_KINDS:
        raise NoAssetError
    target = install_target(kind) if target is None else Path(target)
    machine = _platform.machine() if machine is None else machine
    found = check_can_start(status, kind, target, machine=machine)
    version = found.version  # 確かめで見た最新の版(X.Y.Z)。配る物の名前・準備のフォルダー・plan.json はこの版だけを使う
    staging = staging_root(kind, target, home) / version
    try:
        if staging.exists():
            stop_heartbeat(staging)
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        write_preparing_mark(staging, os.getpid() if pid is None else pid)
        start_heartbeat(staging)
        package = found.package
        _tell(progress, STAGE_DOWNLOADING, 0, package.size)
        sums_path = download(found.sums.browser_download_url, staging / SUMS_NAME, found.sums.size, cancel=cancel)
        sig_path = download(found.sig.browser_download_url, staging / SIG_NAME, found.sig.size, cancel=cancel)
        _check_cancel(cancel)
        _tell(progress, STAGE_VERIFYING, 0, package.size)
        sums_data = Path(sums_path).read_bytes()
        key, digest = verify_listing(sums_data, Path(sig_path).read_bytes(), package.name, keys)
        if not listing_versions_match(sums_data, version):
            raise IntegrityError  # ほかの版の一覧の使い回し(bugfix 2026-12-09)
        _tell(progress, STAGE_DOWNLOADING, 0, package.size)
        package_path = download(
            package.browser_download_url,
            staging / package.name,
            package.size,
            cancel=cancel,
            progress=lambda done: _tell(progress, STAGE_DOWNLOADING, done, package.size),
        )
        _check_cancel(cancel)
        _tell(progress, STAGE_VERIFYING, package.size, package.size)
        verify_file(package_path, package.size, digest)
        _check_cancel(cancel)
        _tell(progress, STAGE_PREPARING, package.size, package.size)
        new = staging / NEW_DIR
        if kind == INSTALL_WINDOWS_ZIP:
            extract_zip(Path(package_path), new)
        else:
            new.mkdir()
            copy_app_from_dmg(Path(package_path), new / _download.APP_NAME)
        _check_cancel(cancel)
        _check_space(kind, target, staging, free_bytes)
        plan = {
            "from_version": __version__,
            "to_version": version,
            "kind": kind,
            "target": str(target),
            "staging": str(staging),
            "pid": os.getpid() if pid is None else pid,
            "key": key,
        }
        plan_path = staging / PLAN_NAME
        plan_data = (json.dumps(plan, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        plan_path.write_bytes(plan_data)
        # 展開した中身の一覧を作って覚える(入れ替える直前までに書き換えられていないかを照らすため)
        manifest = manifest_bytes(manifest_entries(staged_root(kind, staging)), sha256_bytes(plan_data))
        (staging / MANIFEST_NAME).write_bytes(manifest)
        manifest_sha256 = sha256_bytes(manifest)
    except BaseException as exc:
        stop_heartbeat(staging)
        shutil.rmtree(staging, ignore_errors=True)
        if isinstance(exc, (UpdateError, UpdateCancelled)) or not isinstance(exc, Exception):
            raise
        raise ContentError from None
    return PreparedUpdate(version, kind, target, staging, plan_path, manifest_sha256)


def _check_space(kind: str, target: Path, staging: Path, free_bytes: Callable[[Path], int]) -> None:
    """入れ替える場所のボリュームに、新しい中身をもう 1 つ写す空きがあるか(入れ替える側は、写し終えてから名前を変える)。

    Windows は入れ替える場所、Mac は .app の親で見る。空きを調べられないときは止めない(入れ替える側がもう一度確かめる)。
    """
    place = Path(target) if kind == INSTALL_WINDOWS_ZIP else Path(target).parent
    try:
        free = free_bytes(place)
        need = _swap.tree_size(staged_root(kind, staging)) + _swap.SPACE_MARGIN_BYTES
    except OSError:
        return
    if free < need:
        raise NotWritableError(update_no_space(str(place)))


def staged_root(kind: str, staging: Path) -> Path:
    """一覧(manifest)を作る・照らす根。Windows は new/DriftPilot、Mac は new/DriftPilot.app。"""
    if kind == INSTALL_WINDOWS_ZIP:
        return Path(staging) / NEW_DIR / _download.ZIP_ROOT
    return Path(staging) / NEW_DIR / _download.APP_NAME


def _read_limited(path: Path, limit: int) -> bytes:
    with open(path, "rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ManifestMismatch(path.name)
    return data


def read_verified_manifest(staging: Path, manifest_sha256: str) -> tuple[bytes, list[list]]:
    """manifest.json の指紋が manifest_sha256 と同じで、plan.json の指紋が manifest に書いたものと同じときだけ、
    (plan.json のバイト列, 一覧) を返す。違えば・読めなければ ManifestMismatch。
    """
    try:
        manifest = _read_limited(Path(staging) / MANIFEST_NAME, MANIFEST_MAX_BYTES)
        plan_data = _read_limited(Path(staging) / PLAN_NAME, PLAN_MAX_BYTES)
    except OSError:
        raise ManifestMismatch(MANIFEST_NAME) from None
    plan_sha256, entries = parse_manifest(manifest, manifest_sha256)
    if sha256_bytes(plan_data) != plan_sha256:
        raise ManifestMismatch(PLAN_NAME)
    return plan_data, entries


def verify_staged(kind: str, staging: Path, entries: list[list]) -> None:
    """準備のフォルダーの新しい中身を一覧にし直し、entries と同じか照らす。違えば ManifestMismatch。"""
    compare_manifest(entries, manifest_entries(staged_root(kind, staging)))


def discard(prepared: PreparedUpdate | None) -> None:
    """準備のフォルダーを消す(確かめの窓の「やめる」と、新しい版が始まらなかったとき)。消せなくても誤りにしない。"""
    if prepared is not None:
        stop_heartbeat(prepared.staging)
        shutil.rmtree(prepared.staging, ignore_errors=True)


def start_applier(
    prepared: PreparedUpdate,
    *,
    popen: Callable[..., Any] = subprocess.Popen,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    timeout: float = APPLIER_WAIT_SECONDS,
) -> bool:
    """準備のフォルダーの新しい版を --apply-update <plan.json> で起動し、applier-ready が書かれるのを待つ(0.2 秒ごと、30 秒まで)。

    書かれたら真。起動できない・先に終わった・時間切れは偽(時間切れのときは起動したものを止める)。
    今の版と切り離して起動する(Windows は DETACHED_PROCESS、Mac は start_new_session)。shell は使わない。

    起動の直前に、準備で覚えた一覧の指紋(manifest_sha256)で manifest.json・plan.json・新しい中身を照らし直し、
    違えば起動せずに偽(bugfix 2026-12-09)。指紋は --manifest-sha256 で入れ替える側にも渡す(入れ替える直前にも照らす)。
    """
    argv = [str(applier_executable(prepared.kind, prepared.staging)), "--apply-update", str(prepared.plan_path)]
    if prepared.manifest_sha256:
        try:
            _plan_data, entries = read_verified_manifest(prepared.staging, prepared.manifest_sha256)
            verify_staged(prepared.kind, prepared.staging, entries)
        except ManifestMismatch:
            return False
        argv += [FLAG_MANIFEST, prepared.manifest_sha256]
    options: dict[str, Any] = {
        "cwd": str(prepared.staging),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if prepared.kind == INSTALL_WINDOWS_ZIP:
        options["creationflags"] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    try:
        process = popen(argv, **options)
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    ready = prepared.staging / APPLIER_READY
    deadline = clock() + timeout
    while True:
        if ready.exists():
            return True
        if process.poll() is not None:
            return ready.exists()
        if clock() >= deadline:
            try:
                process.kill()
            except Exception:  # noqa: BLE001 - 止められなくても、入れ替える側は今の版が閉じるのを待って諦める
                pass
            return False
        sleep(APPLIER_POLL_SECONDS)


def _stale_candidates(kind: str, target: Path, home: Path | None) -> list[Path]:
    found: list[Path] = []
    root = staging_root(kind, target, home)
    if root.is_dir():
        for child in root.iterdir():
            if child.is_symlink() or not child.is_dir():
                continue
            if VERSION_DIR.fullmatch(child.name) or (
                kind == INSTALL_WINDOWS_ZIP
                and (WINDOWS_BACKUP_DIR.fullmatch(child.name) or _swap.WINDOWS_INCOMING_DIR.fullmatch(child.name))
            ):
                found.append(child)
    if kind == INSTALL_MAC_APP and Path(target).parent.is_dir():
        for child in Path(target).parent.iterdir():
            if (
                MAC_BACKUP_APP.fullmatch(child.name) or _swap.MAC_INCOMING_APP.fullmatch(child.name)
            ) and child.is_dir() and not child.is_symlink():
                found.append(child)
    return found


def _newest_time(path: Path) -> float:
    """フォルダーと、そのすぐ下の物の、いちばん新しい更新の時刻(中のファイルへの追記はフォルダーの時刻を変えないため)。"""
    newest = path.lstat().st_mtime
    for child in path.iterdir():
        try:
            newest = max(newest, child.lstat().st_mtime)
        except OSError:
            continue
    return newest


def _held_by_live_preparer(path: Path, now: float, is_alive: Callable[[int], bool]) -> bool:
    """印(preparing.json)の pid が動いていて、印を PREPARING_KEEP_SECONDS の中で触っているか(準備している最中)。"""
    mark = path / PREPARING_MARK
    try:
        if mark.is_symlink() or not mark.is_file():
            return False
        if now - mark.lstat().st_mtime > PREPARING_KEEP_SECONDS:
            return False
        with open(mark, "rb") as stream:
            data = json.loads(stream.read(PREPARING_MARK_MAX_BYTES + 1).decode("utf-8"))
        pid = data.get("pid") if isinstance(data, dict) else None
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0 or pid == os.getpid():
            return False
        return bool(is_alive(pid))
    except Exception:  # noqa: BLE001 - 印が読めなければ、時刻だけで決める
        return False


def cleanup_stale(
    *,
    kind: str | None = None,
    target: Path | None = None,
    home: Path | None = None,
    now: float | None = None,
    is_alive: Callable[[int], bool] | None = None,
) -> list[Path]:
    """配った物で動いているときだけ、10 分より古い準備のフォルダーと控えを消す。消したものを返す。

    入れ替えの途中の記録(swap.json)が途中の段(copying・committing・rolling-back)か読めないときは、何も消さない
    (次の起動・次の更新で進めるか戻すのに要る)。入れ替えが済んだ記録(committed・done)のときは、古い控えと置き場を消し、
    それが無くなったら記録も消す。記録が無いときは今までどおり(この手順は控えを作る前に記録を書き、控えを消した後に記録を消す)。

    古さは、フォルダーとそのすぐ下の物のいちばん新しい更新の時刻で見る。準備している DriftPilot の印(preparing.json)の
    pid が動いていて、印を 60 分の中で触っていれば、古くても消さない(準備の側は印を 60 秒ごとに触り直す)。
    消すのは、準備の場所の X.Y.Z のフォルダー、Windows の _update の backup-X.Y.Z・incoming-X.Y.Z、Mac の .app の隣の
    .DriftPilot-X.Y.Z-backup.app・.DriftPilot-X.Y.Z-incoming.app だけ。ファイル(last-failed.log・swap.json など)と、
    戻せなかった控え(backup-keep-…)は消さない。
    消せなくても誤りにしない。is_alive は pid が動いているかを確かめる関数(省くと apply._is_alive)。
    """
    kind = install_kind() if kind is None else kind
    if kind not in SUPPORTED_KINDS:
        return []
    now = time.time() if now is None else now
    if is_alive is None:
        from driftpilot.update.apply import _is_alive as is_alive  # apply は prepare を読むので、ここで読む
    removed: list[Path] = []
    try:
        target = install_target(kind) if target is None else Path(target)
        journal = staging_root(kind, target, home) / _swap.SWAP_JOURNAL
        state = _swap.journal_state(journal)
        if state == _swap.STATE_IN_PROGRESS:
            return []  # 入れ替えの途中(か、記録が読めない)。控えも置き場も消さない
        candidates = _stale_candidates(kind, target, home)
    except (OSError, UpdateError):
        return []
    for path in candidates:
        try:
            if now - _newest_time(path) <= STALE_SECONDS:
                continue
        except OSError:
            continue
        if _held_by_live_preparer(path, now, is_alive):
            continue
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            removed.append(path)
    if state == _swap.STATE_FINISHED:
        _forget_finished_journal(kind, target, home, journal)
    return removed


def _forget_finished_journal(kind: str, target: Path, home: Path | None, journal: Path) -> None:
    """済んだ記録が指す控えと置き場が無くなっていれば、記録を消す。"""
    body = _swap.read_journal(journal)
    if not isinstance(body, dict) or body.get("phase") not in _swap.FINISHED_PHASES:
        return
    root = staging_root(kind, target, home)
    names = body.get("backups") if isinstance(body.get("backups"), list) else []
    to_version = body.get("to_version")
    paths = [_swap.backup_path(kind, target, root, name) for name in names if isinstance(name, str) and name]
    if isinstance(to_version, str) and VERSION_DIR.fullmatch(to_version):
        paths.append(_swap.incoming_path(kind, target, root, to_version))
    if any(path.exists() or path.is_symlink() for path in paths):
        return
    try:
        _swap.remove_journal(journal)
    except OSError:
        pass


def recover_interrupted(*, kind: str | None = None, target: Path | None = None, home: Path | None = None) -> str:
    """起動のとき、入れ替えの途中の記録(swap.json)があれば、古い版か新しい版の丸ごとにする(apply.recover)。

    記録が無ければ何もせず none を返す(apply を読まない。起動を重くしない)。戻したときは失敗の知らせの印を書く
    (この後の take_failed_notice が知らせを出す)。配った物で動いているときだけ。例外は上げない(error を返す)。
    """
    try:
        kind = install_kind() if kind is None else kind
        if kind not in SUPPORTED_KINDS:
            return "none"
        target = install_target(kind) if target is None else Path(target)
        journal = staging_root(kind, target, home) / _swap.SWAP_JOURNAL
        if not journal.exists() and not journal.is_symlink():
            return "none"
        from driftpilot.update.apply import recover  # apply は prepare を読むので、ここで読む

        return recover(kind=kind, target=target, home=home, notify=True)
    except Exception:  # noqa: BLE001 - 戻せなくても起動は止めない(記録は残るので、次の起動・次の更新でまた試す)
        return "error"


def take_failed_notice(
    *, kind: str | None = None, target: Path | None = None, home: Path | None = None
) -> str | None:
    """失敗の知らせの印(failed-notice)があれば消し、last-failed.log の場所を返す(無ければ None)。

    入れ替える側が、更新できなかったときに書く。--update-failed で起動し直せなかったときも、次に手で起動したときに
    知らせを出すため(packaging/gui_main.py が起動のときに呼ぶ)。配った物で動いているときだけ。例外は上げない。
    """
    try:
        kind = install_kind() if kind is None else kind
        if kind not in SUPPORTED_KINDS:
            return None
        target = install_target(kind) if target is None else Path(target)
        root = staging_root(kind, target, home)
        flag = root / FAILED_NOTICE
        if flag.is_symlink() or not flag.is_file():
            return None
        flag.unlink()
        return str(root / LAST_FAILED_LOG)
    except Exception:  # noqa: BLE001 - 知らせを出せなくても起動は止めない
        return None
