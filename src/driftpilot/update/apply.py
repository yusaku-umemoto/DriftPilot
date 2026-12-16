"""新しい版の DriftPilot が、今の版の中身をその場で入れ替える(ADR-0188 決定3 / REQ-253 §6)。

入口は packaging/gui_main.py の --apply-update <plan.json>(画面は読み込まない)。流れ:

1. plan.json を読み、形と場所と版を確かめる(自分の版が to_version と同じで from_version より新しいこと)。違えば何もしない(2)。
   --manifest-sha256 <指紋> があれば、先に manifest.json をその指紋で、plan.json を manifest の中の指紋で確かめる(bugfix 2026-12-09)
2. 準備のフォルダーに applier-ready を書く(今の版はこれを見てから閉じる)
3. 今の版(pid)が終わるのを 60 秒まで待つ。終わらなければ入れ替えずに記録を残し、古い版を --update-failed で起動して 1
4. (一覧があれば)準備のフォルダーの新しい中身を一覧と照らし直す。違えば入れ替えず、元の版を --update-failed で起動して 1
5. 前の入れ替えの途中の記録(swap.json)が残っていれば、先に進めるか戻す(recover)。片づかなければ入れ替えない
6. 始める前に、入れ替える場所に書けるか・空きが足りるかを確かめる。足りなければ入れ替えず、元の版を --update-failed で起動して 1
7. 入れ替え(2026-12-16。途中で落ちても、古い版か新しい版の丸ごとに戻れる形)。1 つの操作が失敗したら 0.5 秒あけて 10 回まで繰り返す
   a. 記録を copying にする(一時ファイル → fsync → 置き換え。swap.py)
   b. 新しい中身を、同じボリュームの入れる前の置き場に全部写す(元の版にはまだ触らない)
      - windows_zip: 新しい DriftPilot\\ の直下の名前ごとに _update\\incoming-<新しい版>\\ へ写す(判断の記録 1。
        動いている新しい版自身が準備のフォルダーの _internal を開いているので、そこからは名前の変更で移せないため)
      - mac_app: ditto で .app の隣の .DriftPilot-<新しい版>-incoming.app へ写す
   c. 写した物をディスクに書き出し(fsync)、一覧と照らす(一覧が無い前の版の準備なら、準備のフォルダーの中身と照らす)。
      違えば置き場を消して入れ替えない
   d. 記録を committing にしてから、名前の変更だけで入れ替える
      - windows_zip: 名前ごとに「古い物を _update\\backup-<古い版>\\ へ → 置き場の新しい物を元の名前へ」。順は、ほかの名前 →
        _internal → DriftPilot.exe(古い exe を最後まで残す)。settings・_update と、新しい版に無い名前(利用者が置いた物)には触らない
      - mac_app: .app を .DriftPilot-<古い版>-backup.app へ → 置き場の .app を元の名前へ(名前の変更 2 回)
   e. 記録を committed にする
8. 入れ替えた場所の DriftPilot を --update-started <準備のフォルダー>/started-ok で起動する
9. started-ok が 120 秒以内に書かれたら、記録を done にして置き場・控え・記録を消して 0。起動した物が先に終わったら元に戻す。
   動いたまま 120 秒たったら控えと記録(committed)を残して 0(次の起動の掃除が消す)

失敗したときは、記録を rolling-back にして、名前の変更で控えを元の名前に戻し、置き場と記録を消す。記録を last-failed.log に写して、
元の版を --update-failed <last-failed.log> で起動する(1)。起動できなくても次に手で起動したときに知らせが出るよう、
準備の場所に failed-notice の印を書く。一部を戻せなかった控えは backup-keep-… の名前に変えて残し(掃除が消さない)、記録も残す
(次の起動・次の更新でもう一度戻す)。

途中で止まった(電源断・強制終了)ときは、次の起動(packaging/gui_main.py → prepare.recover_interrupted)か次の更新の始めに
recover が記録を読み、committing・committed・done なら進め、copying・rolling-back・読めない記録なら戻す。進められなければ戻し、
戻せなければ進める。どちらもできなければ何も消さずに記録を残す。

記録(update.log)は時刻・段・移した/写した名前・誤りの型と文だけ(設定・キーは扱わないので書かない)。
待つ・起動する・移す・写す・消す・記録を書く関数は差し替えられる(Ops。テストは偽物や、n 回目で止まる物)。
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from driftpilot import __version__
from driftpilot.messages import UPDATE_TEXTS as _T
from driftpilot.update import swap as _swap
from driftpilot.update.check import INSTALL_MAC_APP, INSTALL_WINDOWS_ZIP, install_kind, parse_version
from driftpilot.update.download import APP_BINARY, DITTO, SUBPROCESS_TIMEOUT_SECONDS, ZIP_FORBIDDEN_TOP
from driftpilot.update.prepare import (
    APPLIER_READY,
    CREATE_NEW_PROCESS_GROUP,
    DETACHED_PROCESS,
    FAILED_NOTICE,
    LAST_FAILED_LOG,
    MAC_BACKUP_APP,
    NEW_DIR,
    PLAN_NAME,
    STALE_SECONDS,
    STARTED_OK,
    SUPPORTED_KINDS,
    UPDATE_DIR,
    UPDATE_LOG,
    VERSION_DIR,
    WINDOWS_BACKUP_DIR,
    install_target,
    read_verified_manifest,
    staged_root,
    staging_root,
    verify_staged,
)
from driftpilot.update.verify import ManifestMismatch, compare_manifest, manifest_entries

PLAN_MAX_BYTES = 64 * 1024
OLD_EXIT_WAIT_SECONDS = 60
NEW_START_WAIT_SECONDS = 120
POLL_SECONDS = 0.5
RETRY_TIMES = 10
RETRY_PAUSE_SECONDS = 0.5
EXIT_APPLIED = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2
FLAG_STARTED = "--update-started"
FLAG_FAILED = "--update-failed"
_PLAN_KEYS = ("from_version", "to_version", "kind", "target", "staging", "pid", "key")


class PlanError(ValueError):
    """plan.json が読めない・形や場所や版が合わない(入れ替えない)。"""


@dataclass(frozen=True)
class Plan:
    from_version: str
    to_version: str
    kind: str
    target: Path
    staging: Path
    pid: int
    key: str


# --- 既定の操作(本物) ---


ERROR_ACCESS_DENIED = 5


def _is_alive_windows(
    pid: int, kernel32: Any = None, get_last_error: Callable[[], int] | None = None
) -> bool:
    """Windows: OpenProcess と WaitForSingleObject で確かめる。開けなくても、断られた(ERROR_ACCESS_DENIED)なら動いている扱い。

    kernel32・get_last_error は差し替えられる(テストは偽物)。省くと use_last_error の kernel32 と ctypes.get_last_error。
    """
    if kernel32 is None:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        get_last_error = ctypes.get_last_error  # type: ignore[attr-defined]
    synchronize = 0x00100000
    wait_timeout = 0x00000102
    handle = kernel32.OpenProcess(synchronize, False, pid)
    if not handle:
        # 断られたのはプロセスがあるから(Mac・Linux の PermissionError と同じ扱い)。ほかの誤りは終わった扱い
        return get_last_error is not None and get_last_error() == ERROR_ACCESS_DENIED
    try:
        return kernel32.WaitForSingleObject(handle, 0) == wait_timeout
    finally:
        kernel32.CloseHandle(handle)


def _is_alive(pid: int) -> bool:
    """pid のプロセスが動いているか。Windows は _is_alive_windows、ほかは os.kill(pid, 0)。"""
    if sys.platform.startswith("win"):
        return _is_alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _launch(argv: list[str], cwd: str) -> Any:
    """切り離して起動する(Windows は DETACHED_PROCESS、ほかは start_new_session)。shell は使わない。poll() を持つ物を返す。"""
    options: dict[str, Any] = {
        "cwd": cwd,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if sys.platform.startswith("win"):
        options["creationflags"] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    return subprocess.Popen(argv, **options)


def _move(source: Path, dest: Path) -> None:
    """名前の変更で移す(同じドライブ)。dest が既にあれば誤り。"""
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(dest.name)
    os.rename(source, dest)


def _copy_tree_or_file(source: Path, dest: Path) -> None:
    """Windows の写し方: ファイルは copy2、フォルダーは copytree(copy2。リンクはたどらない)。"""
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(dest.name)
    if source.is_dir() and not source.is_symlink():
        shutil.copytree(source, dest, symlinks=True, copy_function=shutil.copy2)
    else:
        shutil.copy2(source, dest, follow_symlinks=False)


def _ditto(source: Path, dest: Path) -> None:
    """Mac の写し方: ditto(引数の一覧。shell は使わない)。

    時間切れ(SUBPROCESS_TIMEOUT_SECONDS)は subprocess.run が子を止めて TimeoutExpired を上げる。OSError でないので
    繰り返さず、入れ替える側はそのまま元に戻す。
    """
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(dest.name)
    result = subprocess.run(
        [DITTO, str(source), str(dest)], check=False, capture_output=True, timeout=SUBPROCESS_TIMEOUT_SECONDS
    )
    if result.returncode != 0:
        raise OSError(_T["ditto_failed"].format(code=result.returncode))


def _remove(path: Path) -> None:
    """フォルダーは丸ごと、ファイル・リンクはそれだけを消す。無ければ何もしない。"""
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def _now_text() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _make_dir(path: Path) -> None:
    Path(path).mkdir(parents=True, exist_ok=True)


@dataclass
class Ops:
    """差し替えられる操作(OS に頼る呼び出しの薄い層)。copy_in を省くと、入れ方に合う既定(Windows は copy2・copytree、Mac は ditto)。

    Windows の手順も Mac の手順も、ここを差し替えればどちらの OS の上でも試せる(名前の変更・写す・消す・記録を書く・書き出す・起動)。
    """

    is_alive: Callable[[int], bool] = _is_alive
    launch: Callable[[list[str], str], Any] = _launch
    move: Callable[[Path, Path], None] = _move
    copy_in: Callable[[Path, Path], None] | None = None
    remove: Callable[[Path], None] = _remove
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    now: Callable[[], str] = _now_text
    touch: Callable[[Path], None] = field(default=lambda path: os.utime(path))
    make_dir: Callable[[Path], None] = _make_dir
    write_journal: Callable[[Path, bytes], None] = _swap.write_journal
    remove_journal: Callable[[Path], None] = _swap.remove_journal
    sync: Callable[[Path], None] = _swap.sync_tree
    free_bytes: Callable[[Path], int] = _swap.free_bytes
    probe: Callable[[Path], None] = _swap.probe_writable


def _copier(ops: Ops, kind: str) -> Callable[[Path, Path], None]:
    if ops.copy_in is not None:
        return ops.copy_in
    return _copy_tree_or_file if kind == INSTALL_WINDOWS_ZIP else _ditto


# --- plan.json ---


def _same(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def read_plan(path: Path | str, *, version: str = __version__, home: Path | None = None) -> Plan:
    """plan.json を読み、形・場所・版を確かめる。合わなければ PlanError(何も書かない)。"""
    path = Path(path)
    if path.name != PLAN_NAME:
        raise PlanError(_T["plan_name"])
    try:
        with open(path, "rb") as stream:
            data = stream.read(PLAN_MAX_BYTES + 1)
    except OSError:
        raise PlanError(_T["plan_unreadable"]) from None
    return parse_plan(path, data, version=version, home=home)


def parse_plan(path: Path | str, data: bytes, *, version: str = __version__, home: Path | None = None) -> Plan:
    """読んだ plan.json のバイト列(data)の形・場所・版を確かめる。path は plan.json の場所(準備のフォルダーと照らす)。"""
    path = Path(path)
    if path.name != PLAN_NAME:
        raise PlanError(_T["plan_name"])
    if len(data) > PLAN_MAX_BYTES:
        raise PlanError(_T["plan_too_large"])
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise PlanError(_T["plan_not_json"]) from None
    if not isinstance(raw, dict) or not all(key in raw for key in _PLAN_KEYS):
        raise PlanError(_T["plan_missing_field"])
    if not all(isinstance(raw[key], str) for key in _PLAN_KEYS if key != "pid"):
        raise PlanError(_T["plan_type"])
    pid = raw["pid"]
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        raise PlanError("pid")
    kind = raw["kind"]
    if kind not in SUPPORTED_KINDS:
        raise PlanError(_T["plan_kind"])
    old, new, mine = parse_version(raw["from_version"]), parse_version(raw["to_version"]), parse_version(version)
    if old is None or new is None or mine is None or mine != new or not new > old:
        raise PlanError(_T["plan_version"])
    if not VERSION_DIR.fullmatch(raw["to_version"]) or not VERSION_DIR.fullmatch(raw["from_version"]):
        raise PlanError(_T["plan_version_form"])
    target, staging = Path(raw["target"]), Path(raw["staging"])
    if not target.is_absolute() or not staging.is_absolute():
        raise PlanError(_T["plan_location"])
    if not _same(path.parent, staging):
        raise PlanError(_T["plan_location_file"])
    if staging.name != raw["to_version"]:
        raise PlanError(_T["plan_staging_name"])
    if kind == INSTALL_WINDOWS_ZIP:
        if staging.parent.name.casefold() != UPDATE_DIR or not _same(staging.parent.parent, target):
            raise PlanError(_T["plan_staging_location"])
    else:
        if not target.name.endswith(".app") or not _same(staging.parent, staging_root(kind, target, home)):
            raise PlanError(_T["plan_staging_location"])
    return Plan(raw["from_version"], raw["to_version"], kind, target, staging, pid, raw["key"])


# --- 記録 ---


class UpdateLog:
    """準備のフォルダーの update.log に 1 行ずつ書く(時刻・段・名前・誤りの型と文)。書けなくても止めない。

    path が None のときはファイルに書かず、lines にためる(起動のときの戻し。戻したときだけ last-failed.log に書く)。
    """

    def __init__(self, path: Path | None, now: Callable[[], str]) -> None:
        self.path = path
        self._now = now
        self.lines: list[str] = []

    def __call__(self, stage: str, detail: str = "") -> None:
        line = f"{self._now()}\t{stage}\t{detail}".rstrip("\t") + "\n"
        self.lines.append(line)
        if self.path is None:
            return
        try:
            with open(self.path, "a", encoding="utf-8") as stream:
                stream.write(line)
        except OSError:
            pass

    def error(self, stage: str, name: str, exc: BaseException) -> None:
        self(stage, f"{name}\t{type(exc).__name__}: {exc}")


def _retry(ops: Ops, action: Callable[[], None]) -> None:
    """1 つの操作を、失敗したら 0.5 秒あけて 10 回まで繰り返す(ウイルス対策ソフトが一時的につかむため)。"""
    for attempt in range(RETRY_TIMES):
        try:
            action()
            return
        except OSError:
            if attempt == RETRY_TIMES - 1:
                raise
            ops.sleep(RETRY_PAUSE_SECONDS)


# --- 入れ替え(写し終えてから名前の変更だけで入れ替える。途中経過は swap.json。2026-12-16) ---

CRITICAL_LAST = ("_internal", "driftpilot.exe")  # Windows でこの順に最後に入れ替える(小文字で比べる。古い exe を最後まで残す)
RECOVER_NONE = "none"  # 途中の記録が無い
RECOVER_FORWARD = "forward"  # 新しい版の丸ごとにした(か、もうなっていた)
RECOVER_ROLLED_BACK = "rolled-back"  # 古い版の丸ごとに戻した
RECOVER_BUSY = "busy"  # 入れ替える側が動いている(触らない)
RECOVER_STUCK = "stuck"  # 進めることも戻すこともできない(何も消さずに記録を残す)
_NAME_FORBIDDEN = frozenset('/\\:*?"<>|')


class _Stuck(Exception):
    """項目の形が、進める・戻すの途中のどれとも合わない(進められない・戻せない)。"""


def _present(path: Path) -> bool:
    return path.exists() or path.is_symlink()


@dataclass
class _Swap:
    """1 回の入れ替え。記録(swap.json)に書く中身と、場所の計算。

    items は (名前, 古い版にあったか) の並び(入れ替える順)。Mac は .app 1 つ。
    backups は控えの名前の候補(ふつうは 1 つ。戻せなかった控えの名前を変える間だけ 2 つ)。あるものを使う。
    """

    kind: str
    target: Path
    root: Path
    from_version: str
    to_version: str
    items: list[tuple[str, bool]]
    backups: list[str]
    pid: int
    phase: str = ""
    written: bool = False

    @property
    def journal(self) -> Path:
        return self.root / _swap.SWAP_JOURNAL

    @property
    def backup(self) -> Path:
        paths = [_swap.backup_path(self.kind, self.target, self.root, name) for name in self.backups]
        for path in paths:
            if _present(path):
                return path
        return paths[0]

    @property
    def incoming(self) -> Path:
        return _swap.incoming_path(self.kind, self.target, self.root, self.to_version)

    def t(self, name: str) -> Path:
        return self.target / name if self.kind == INSTALL_WINDOWS_ZIP else self.target

    def b(self, name: str) -> Path:
        return self.backup / name if self.kind == INSTALL_WINDOWS_ZIP else self.backup

    def i(self, name: str) -> Path:
        return self.incoming / name if self.kind == INSTALL_WINDOWS_ZIP else self.incoming

    def body(self) -> dict:
        return {
            "format": _swap.JOURNAL_FORMAT,
            "kind": self.kind,
            "from_version": self.from_version,
            "to_version": self.to_version,
            "target": str(self.target),
            "pid": self.pid,
            "phase": self.phase,
            "backups": list(self.backups),
            "items": [[name, had_old] for name, had_old in self.items],
        }


def _commit_order(names: list[str]) -> list[str]:
    """Windows の入れ替える順: ほかの名前(名前の順) → _internal → DriftPilot.exe。"""
    rest = sorted(name for name in names if name.casefold() not in CRITICAL_LAST)
    last = [name for key in CRITICAL_LAST for name in names if name.casefold() == key]
    return rest + last


def _windows_backup(plan: Plan) -> Path:
    return plan.target / UPDATE_DIR / f"backup-{plan.from_version}"


def _mac_backup(plan: Plan) -> Path:
    return plan.target.parent / f".DriftPilot-{plan.from_version}-backup.app"


def _launch_path(plan: Plan) -> Path:
    if plan.kind == INSTALL_WINDOWS_ZIP:
        return plan.target / "DriftPilot.exe"
    return plan.target.joinpath(*APP_BINARY)


def _launch_cwd(plan: Plan) -> str:
    """起動する DriftPilot の作業フォルダー(Windows は入れ替えた場所、Mac は .app の親)。"""
    return str(plan.target.parent if plan.kind == INSTALL_MAC_APP else plan.target)


def _write_phase(sw: _Swap, ops: Ops, phase: str) -> None:
    """段を変えて記録を書く(一時ファイル → fsync → 置き換え)。"""
    sw.phase = phase
    ops.write_journal(sw.journal, _swap.journal_bytes(sw.body()))
    sw.written = True


def _ensure_dir(ops: Ops, path: Path) -> None:
    if not path.is_dir():
        _retry(ops, lambda: ops.make_dir(path))


# --- 1 つの項目を進める・戻す(名前の変更だけ。どこで止まっても、もう一度呼べば続きから進む) ---


def _forward_item(sw: _Swap, ops: Ops, log: UpdateLog, name: str, had_old: bool) -> None:
    """新しい物を元の名前に置く(古い物は控えへ)。もう置いてあれば何もしない。"""
    t, b, i = sw.t(name), sw.b(name), sw.i(name)
    if _present(t) and not _present(i):
        return  # 新しい物が置いてある
    if had_old and _present(t):
        if _present(b) or not _present(i):
            raise _Stuck(name)
        if sw.kind == INSTALL_WINDOWS_ZIP:
            _ensure_dir(ops, sw.backup)
        _retry(ops, lambda: ops.move(t, b))
        log("backup", name)
        if sw.kind == INSTALL_MAC_APP:
            try:
                ops.touch(b)  # 掃除の 10 分を、控えに移した時から数える
            except OSError:
                pass
    if _present(t) or not _present(i):
        raise _Stuck(name)
    _retry(ops, lambda: ops.move(i, t))
    log("place", name)


def _backward_item(sw: _Swap, ops: Ops, log: UpdateLog, name: str, had_old: bool) -> None:
    """古い物を元の名前に戻す(置いた新しい物は置き場へ)。もう戻してあれば何もしない。"""
    t, b, i = sw.t(name), sw.b(name), sw.i(name)
    if not had_old:
        if not _present(t):
            return  # 新しい版だけにある名前は、無いのが古い形
        if _present(i):
            raise _Stuck(name)
        if sw.kind == INSTALL_WINDOWS_ZIP:
            _ensure_dir(ops, sw.incoming)
        _retry(ops, lambda: ops.move(t, i))
        log("rollback-remove", name)
        return
    if _present(t) and not _present(b) and _present(i):
        return  # 古い物のまま(まだ入れ替えていない)
    if _present(t):
        if not _present(b) or _present(i):
            raise _Stuck(name)  # 控えが無い(戻せない)・3 つともある(形が合わない)
        if sw.kind == INSTALL_WINDOWS_ZIP:
            _ensure_dir(ops, sw.incoming)
        _retry(ops, lambda: ops.move(t, i))
        log("rollback-remove", name)
    if not _present(b):
        raise _Stuck(name)
    _retry(ops, lambda: ops.move(b, t))
    log("rollback-restore", name)


def _forward(sw: _Swap, ops: Ops, log: UpdateLog) -> None:
    """全部の項目を入れ替える順に進める。1 つでも進められなければ例外(そこで止まる)。"""
    for name, had_old in sw.items:
        _forward_item(sw, ops, log, name, had_old)


def _backward(sw: _Swap, ops: Ops, log: UpdateLog) -> bool:
    """全部の項目を逆の順に戻す。戻せない項目があっても、ほかは戻す。全部戻せたら真。"""
    ok = True
    for name, had_old in reversed(sw.items):
        try:
            _backward_item(sw, ops, log, name, had_old)
        except (OSError, _Stuck) as exc:
            log.error("rollback-restore", name, exc)
            ok = False
    return ok


def _discard_incoming(sw: _Swap, ops: Ops, log: UpdateLog) -> bool:
    """入れる前の置き場を消す(新しい版の写しだけが入っている)。消せたら(無ければ)真。"""
    incoming = sw.incoming
    if not _present(incoming):
        return True
    try:
        _retry(ops, lambda: ops.remove(incoming))
    except OSError as exc:
        log.error("incoming-removed", incoming.name, exc)
        return False
    log("incoming-removed", incoming.name)
    return True


def _forget(sw: _Swap, ops: Ops, log: UpdateLog) -> bool:
    """記録を消す(入れ替えの途中ではなくなった)。消せたら真。消せなくても止めない(次の起動の戻し・掃除がもう一度見る)。"""
    try:
        ops.remove_journal(sw.journal)
    except OSError as exc:
        log.error("journal-removed", sw.journal.name, exc)
        return False
    return True


def _finish_rollback(sw: _Swap, ops: Ops, log: UpdateLog) -> None:
    """全部戻した後(元の版の丸ごと): 先に記録を消し、それから置き場と(空になった)控えを消す。

    記録を先に消すのは、置き場を消した後に止まると、記録から「戻し終えた」か「新しい物の控えが無い」かを見分けられないため。
    記録を消した後に止まって残った置き場・控えは、記録の無い残りとして掃除と次の更新の始めが消す。
    """
    if not _forget(sw, ops, log):
        return
    _discard_incoming(sw, ops, log)
    backup = sw.backup
    if sw.kind == INSTALL_WINDOWS_ZIP and backup.is_dir() and not backup.is_symlink():
        try:
            if not any(backup.iterdir()):
                _retry(ops, lambda: ops.remove(backup))
        except OSError:
            pass


def _roll_back(plan: Plan, ops: Ops, log: UpdateLog, sw: _Swap) -> bool:
    """元の版の丸ごとに戻す。全部戻せたら真(置き場と記録も消す)。戻せなければ控えを backup-keep-… の名前で残す。"""
    if sw.phase == _swap.PHASE_COPYING:
        # 写している途中(元の版にはまだ触っていない)。記録と置き場を消すだけ
        if _forget(sw, ops, log):
            _discard_incoming(sw, ops, log)
        return True
    try:
        _write_phase(sw, ops, _swap.PHASE_ROLLING_BACK)
    except OSError as exc:
        log.error("journal", _swap.PHASE_ROLLING_BACK, exc)  # 書けなくても戻す
    ok = _backward(sw, ops, log)
    if ok:
        _finish_rollback(sw, ops, log)
    else:
        _keep_backup(plan, ops, log, sw)
    return ok


def _kept_backup_name(plan: Plan, stamp: str, number: int) -> str:
    """戻せなかった控えの名前(掃除と次の更新の始めが消す名前の形から外す)。"""
    extra = "" if number == 1 else f"-{number}"
    if plan.kind == INSTALL_WINDOWS_ZIP:
        return f"backup-keep-{plan.from_version}-{stamp}{extra}"
    return f".DriftPilot-{plan.from_version}-backup-keep-{stamp}{extra}.app"


def _keep_backup(plan: Plan, ops: Ops, log: UpdateLog, sw: _Swap) -> None:
    """元に戻す途中で一部を戻せなかったとき、控えの名前を変えて残し、その場所を記録に書く。

    名前は Windows が _update\\backup-keep-<古い版>-<日時>、Mac が .DriftPilot-<古い版>-backup-keep-<日時>.app。
    掃除(cleanup_stale)は、この名前を消さない。swap.json にも新しい名前を書き(名前を変える間は 2 つとも書く)、
    次の起動・次の更新で、もう一度戻せるようにする。
    """
    backup = sw.backup
    if not _present(backup):
        return
    stamp = "".join(ch for ch in ops.now()[:19] if ch.isascii() and ch.isdigit()) or "0"
    for number in range(1, 100):
        kept = backup.with_name(_kept_backup_name(plan, stamp, number))
        if _present(kept):
            continue
        sw.backups = [backup.name, kept.name]
        try:
            _write_phase(sw, ops, sw.phase)
        except OSError as exc:
            log.error("journal", sw.phase, exc)
        try:
            _retry(ops, lambda kept=kept: ops.move(backup, kept))
        except OSError as exc:
            log.error("backup-kept", str(backup), exc)
            sw.backups = [backup.name]
            return
        sw.backups = [kept.name]
        try:
            _write_phase(sw, ops, sw.phase)
        except OSError as exc:
            log.error("journal", sw.phase, exc)
        log("backup-kept", str(kept))
        return


def _remove_backup(ops: Ops, log: UpdateLog, sw: _Swap) -> None:
    backup = sw.backup
    try:
        ops.remove(backup)
        log("backup-removed", backup.name)
    except OSError as exc:
        log.error("backup-removed", backup.name, exc)  # 次の起動の掃除で消える(記録は done)


def _finish(sw: _Swap, ops: Ops, log: UpdateLog) -> None:
    """新しい版が起動できた後: 記録を done にし、置き場・控え・記録を消す。どれかが消せなくても止めない(掃除が消す)。"""
    try:
        _write_phase(sw, ops, _swap.PHASE_DONE)
    except OSError as exc:
        log.error("journal", _swap.PHASE_DONE, exc)
    if not _discard_incoming(sw, ops, log):
        return
    _remove_backup(ops, log, sw)
    if not _present(sw.backup):
        _forget(sw, ops, log)


def _copy_log(plan: Plan, home: Path | None) -> Path:
    """update.log を last-failed.log に写し、その場所を返す。"""
    last = staging_root(plan.kind, plan.target, home) / LAST_FAILED_LOG
    try:
        shutil.copyfile(plan.staging / UPDATE_LOG, last)
    except OSError:
        pass
    return last


def _write_failed_notice(plan: Plan, home: Path | None) -> None:
    """次に起動した DriftPilot が失敗の知らせを出すための印(準備の場所の failed-notice)。書けなくても止めない。

    --update-failed で起動した DriftPilot も、手で起動した DriftPilot も、起動したときに印を消して知らせを出す
    (prepare.take_failed_notice。packaging/gui_main.py が呼ぶ)。
    """
    try:
        (staging_root(plan.kind, plan.target, home) / FAILED_NOTICE).write_bytes(b"")
    except OSError:
        pass


def _relaunch_old(plan: Plan, ops: Ops, log: UpdateLog, home: Path | None) -> int:
    """記録を写し、知らせの印を書いて、元の版を --update-failed <last-failed.log> で起動する。"""
    last = _copy_log(plan, home)
    _write_failed_notice(plan, home)
    try:
        ops.launch([str(_launch_path(plan)), FLAG_FAILED, str(last)], _launch_cwd(plan))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log.error("relaunch-old", _launch_path(plan).name, exc)
        _copy_log(plan, home)
    return EXIT_FAILED


def _fail(plan: Plan, ops: Ops, log: UpdateLog, sw: _Swap | None, home: Path | None) -> int:
    """元に戻し、記録を写して、元の版を --update-failed <last-failed.log> で起動する。"""
    if sw is not None and sw.written:
        _roll_back(plan, ops, log, sw)
    log("failed")
    return _relaunch_old(plan, ops, log, home)


def _wait(ops: Ops, seconds: float, done: Callable[[], bool]) -> bool:
    deadline = ops.clock() + seconds
    while True:
        if done():
            return True
        if ops.clock() >= deadline:
            return False
        ops.sleep(POLL_SECONDS)


def _new_swap(plan: Plan, ops: Ops, home: Path | None) -> _Swap:
    """これからの入れ替え(項目と、古い版にあったか)。前の残り(記録の無い控えと置き場)は消す。元の版には触らない。"""
    source = staged_root(plan.kind, plan.staging)
    if plan.kind == INSTALL_WINDOWS_ZIP:
        names = [child.name for child in source.iterdir() if child.name.casefold() not in ZIP_FORBIDDEN_TOP]
        if not names:
            raise OSError(_T["no_new_content"])
        items = [(name, _present(plan.target / name)) for name in _commit_order(names)]
        backup = _windows_backup(plan)
    else:
        if not source.is_dir():
            raise OSError(_T["no_new_content"])
        items = [(plan.target.name, _present(plan.target))]
        backup = _mac_backup(plan)
    sw = _Swap(
        plan.kind,
        plan.target,
        staging_root(plan.kind, plan.target, home),
        plan.from_version,
        plan.to_version,
        items,
        [backup.name],
        os.getpid(),
    )
    for leftover in (sw.incoming, backup):
        if _present(leftover):
            _retry(ops, lambda leftover=leftover: ops.remove(leftover))  # 前の失敗の残り(記録が無いので要らない)
    return sw


def _new_size(plan: Plan, entries: list[list] | None) -> int:
    if entries is not None:
        return sum(int(entry[3]) for entry in entries if len(entry) > 3 and entry[1] == "f")
    return _swap.tree_size(staged_root(plan.kind, plan.staging))


def _preflight(plan: Plan, ops: Ops, entries: list[list] | None, home: Path | None) -> str | None:
    """始める前の確かめ。書けない・空きが足りないときは理由の名前(記録に書くだけ)、よければ None。

    書けるかは、名前を変える場所(Windows は入れ替える場所と _update、Mac は .app の親)に試しのファイルを作って見る。
    空きは、新しい中身の大きさ + SPACE_MARGIN_BYTES。空きを調べられないときは止めない(写す途中で足りなくなっても、元の版には
    まだ触っていないので、置き場を消して終わる)。
    """
    places = [plan.target, staging_root(plan.kind, plan.target, home)] if plan.kind == INSTALL_WINDOWS_ZIP else [plan.target.parent]
    for place in places:
        try:
            ops.probe(place)
        except OSError:
            return "not-writable"
    try:
        free = ops.free_bytes(places[0])
        need = _new_size(plan, entries) + _swap.SPACE_MARGIN_BYTES
    except OSError:
        return None
    if free < need:
        return "no-space"
    return None


def _copy_one(ops: Ops, copy_in: Callable[[Path, Path], None], source: Path, dest: Path) -> None:
    def once() -> None:
        try:
            copy_in(source, dest)
        except OSError:
            if _present(dest):
                try:
                    ops.remove(dest)  # 写しかけの物を消してから繰り返す
                except OSError:
                    pass
            raise

    _retry(ops, once)


def _copy_incoming(plan: Plan, ops: Ops, log: UpdateLog, sw: _Swap) -> None:
    """新しい中身を入れる前の置き場に全部写し、ディスクに書き出す(元の版には触らない)。"""
    source = staged_root(plan.kind, plan.staging)
    copy_in = _copier(ops, plan.kind)
    if plan.kind == INSTALL_WINDOWS_ZIP:
        _retry(ops, lambda: ops.make_dir(sw.incoming))
        for name, _had_old in sw.items:
            _copy_one(ops, copy_in, source / name, sw.incoming / name)
            log("copy", name)
    else:
        _copy_one(ops, copy_in, source, sw.incoming)
        log("copy", plan.target.name)
    ops.sync(sw.incoming)


def _verify_incoming(plan: Plan, sw: _Swap, entries: list[list]) -> None:
    """置き場の中身を一覧にし、準備で覚えた一覧(無ければ準備のフォルダーの今の一覧)と同じか照らす。

    Windows は新しい版にある名前だけ、Mac は .app を丸ごと。写す途中に準備のフォルダーを書き換えられても、写し損ねても気づく。
    """
    if plan.kind == INSTALL_WINDOWS_ZIP:
        tops = sorted({str(entry[0]).split("/", 1)[0] for entry in entries})
        actual = manifest_entries(sw.incoming, names=tops)
    else:
        actual = manifest_entries(sw.incoming)
    compare_manifest(entries, actual)


def _load_plan(
    plan_path: Path | str, manifest_sha256: str | None, version: str, home: Path | None
) -> tuple[Plan, list[list] | None]:
    """plan.json を読む。manifest_sha256 があれば、manifest.json と plan.json をその指紋で確かめてから読み、一覧も返す。

    manifest_sha256 が無いのは、一覧を作らない前の版(0.2.14 まで)が準備したとき。そのときは今までどおり plan.json だけで進む。
    """
    if manifest_sha256 is None:
        return read_plan(plan_path, version=version, home=home), None
    path = Path(plan_path)
    if path.name != PLAN_NAME:
        raise PlanError(_T["plan_name"])
    try:
        plan_data, entries = read_verified_manifest(path.parent, manifest_sha256)
    except ManifestMismatch:
        raise PlanError(_T["manifest_mismatch"]) from None
    return parse_plan(path, plan_data, version=version, home=home), entries


def main(
    plan_path: Path | str,
    *,
    manifest_sha256: str | None = None,
    ops: Ops | None = None,
    version: str = __version__,
    home: Path | None = None,
) -> int:
    """入れ替える側の入口。0 は入れ替えた、1 は入れ替えられなかった(元に戻した)、2 は plan.json が合わず何もしなかった。

    manifest_sha256(--manifest-sha256)があれば、manifest.json・plan.json をその指紋で確かめ(合わなければ 2)、
    入れ替える直前に準備のフォルダーの新しい中身を、置き場に写した後にその中身を、一覧と照らす。違えば入れ替えず、
    元の版を --update-failed で起動し直す(bugfix 2026-12-09)。
    """
    try:
        plan, entries = _load_plan(plan_path, manifest_sha256, version, home)
    except PlanError:
        return EXIT_REFUSED
    ops = Ops() if ops is None else ops
    log = UpdateLog(plan.staging / UPDATE_LOG, ops.now)
    log("start", f"{plan.from_version} -> {plan.to_version} ({plan.kind}, key {plan.key})")
    if entries is None:
        log("no-manifest")  # 一覧を作らない前の版が準備した(照らせない)
    try:
        (plan.staging / APPLIER_READY).write_bytes(b"")
    except OSError as exc:
        log.error("ready", APPLIER_READY, exc)
        return EXIT_REFUSED
    log("ready")
    try:
        exited = _wait(ops, OLD_EXIT_WAIT_SECONDS, lambda: not ops.is_alive(plan.pid))
    except Exception as exc:  # noqa: BLE001 - 確かめられないときは入れ替えない
        log.error("wait-old", str(plan.pid), exc)
        exited = False
    if not exited:
        # 入れ替えていない(古い中身のまま)。窓は閉じているので、古い版を失敗の知らせつきで起動し直す
        log("old-still-running", str(plan.pid))
        return _relaunch_old(plan, ops, log, home)
    if entries is not None:
        try:
            verify_staged(plan.kind, plan.staging, entries)  # 入れ替える直前に、準備のフォルダーの中身を照らし直す
        except ManifestMismatch as exc:
            log("manifest-mismatch", exc.first)  # 入れ替えていない(古い中身のまま)
            return _relaunch_old(plan, ops, log, home)
        log("manifest-ok")
    try:
        previous = recover(kind=plan.kind, target=plan.target, home=home, ops=ops, log=log)
    except Exception as exc:  # noqa: BLE001 - 前の途中が片づかなければ入れ替えない
        log.error("previous-swap", "", exc)
        previous = RECOVER_STUCK
    if previous in (RECOVER_STUCK, RECOVER_BUSY):
        log("previous-swap-unresolved", previous)  # 入れ替えていない
        return _relaunch_old(plan, ops, log, home)
    if previous != RECOVER_NONE:
        log("previous-swap", previous)
    reason = _preflight(plan, ops, entries, home)
    if reason is not None:
        log("preflight", reason)  # 入れ替えていない(古い中身のまま)
        return _relaunch_old(plan, ops, log, home)
    sw: _Swap | None = None
    try:
        if entries is None:
            entries = manifest_entries(staged_root(plan.kind, plan.staging))  # 置き場に写し終えたかを照らすため
        sw = _new_swap(plan, ops, home)
        _write_phase(sw, ops, _swap.PHASE_COPYING)
        _copy_incoming(plan, ops, log, sw)
        try:
            _verify_incoming(plan, sw, entries)
        except ManifestMismatch as exc:
            log("placed-mismatch", exc.first)
            raise
        log("placed-ok")
        _write_phase(sw, ops, _swap.PHASE_COMMITTING)
        _forward(sw, ops, log)
        _write_phase(sw, ops, _swap.PHASE_COMMITTED)
    except Exception as exc:  # noqa: BLE001 - どの誤りでも元に戻す
        log.error("swap", "", exc)
        return _fail(plan, ops, log, sw, home)
    started_ok = plan.staging / STARTED_OK
    launch_path = _launch_path(plan)
    try:
        process = ops.launch([str(launch_path), FLAG_STARTED, str(started_ok)], _launch_cwd(plan))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log.error("launch-new", launch_path.name, exc)
        return _fail(plan, ops, log, sw, home)
    log("launched", launch_path.name)
    deadline = ops.clock() + NEW_START_WAIT_SECONDS
    while True:
        if started_ok.exists():
            log("started-ok")
            _finish(sw, ops, log)
            log("done")
            return EXIT_APPLIED
        if process.poll() is not None:
            if started_ok.exists():
                continue
            log("new-exited", str(process.poll()))
            return _fail(plan, ops, log, sw, home)
        if ops.clock() >= deadline:
            log("timeout-keep-backup")  # 控えと記録(committed)は次の起動の掃除で消える
            return EXIT_APPLIED
        ops.sleep(POLL_SECONDS)


# --- 途中で止まった入れ替えを、次の起動か次の更新の始めに片づける ---


def _valid_top_name(name: Any) -> bool:
    if not isinstance(name, str) or not 0 < len(name) <= 255 or name in (".", ".."):
        return False
    if any(ch in _NAME_FORBIDDEN or ord(ch) < 0x20 for ch in name):
        return False
    return name.casefold() not in ZIP_FORBIDDEN_TOP


def _swap_from_journal(raw: dict, kind: str, target: Path, root: Path) -> _Swap | None:
    """読めた記録を確かめて _Swap にする。形・版・場所・名前が合わなければ None(読めない記録と同じ扱い)。"""
    try:
        from_version, to_version = raw.get("from_version"), raw.get("to_version")
        pid, backups, items = raw.get("pid"), raw.get("backups"), raw.get("items")
        if raw.get("kind") != kind or not isinstance(raw.get("target"), str):
            return None
        if not all(isinstance(v, str) and VERSION_DIR.fullmatch(v) for v in (from_version, to_version)):
            return None
        if not _same(Path(raw["target"]), target):
            return None
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
            return None
        if not isinstance(backups, list) or not 1 <= len(backups) <= 2:
            return None
        if not all(_swap.backup_name_ok(kind, name, from_version) for name in backups):
            return None
        if not isinstance(items, list) or not items:
            return None
        parsed: list[tuple[str, bool]] = []
        for item in items:
            if not isinstance(item, list) or len(item) != 2 or not isinstance(item[1], bool):
                return None
            parsed.append((item[0], item[1]))
        names = [name for name, _had_old in parsed]
        if kind == INSTALL_WINDOWS_ZIP:
            if not all(_valid_top_name(name) for name in names) or len({n.casefold() for n in names}) != len(names):
                return None
        elif names != [target.name]:
            return None
        return _Swap(kind, target, root, from_version, to_version, parsed, list(backups), pid, raw["phase"], True)
    except (TypeError, ValueError, AttributeError):
        return None


def _only(paths: list[Path]) -> Path | None | bool:
    """1 つならそれ、無ければ None、2 つ以上なら False(どれか決められない)。"""
    if len(paths) > 1:
        return False
    return paths[0] if paths else None


def _swap_from_folders(kind: str, target: Path, root: Path) -> _Swap | None:
    """記録が読めないとき、置き場と控えの形から、戻すための _Swap を作る(安全な側に倒す)。

    - 控えが無い: 名前の変更はまだ始めていない(控えは committing の後に作る) → 置き場を消すだけ(段は copying)
    - 控えと置き場がある(Mac は .app が無いときも): 入れ替えの途中 → 戻す(段は rolling-back)。項目は控え・置き場・
      準備のフォルダーの新しい中身の名前を合わせたもの
    - 控えだけがある: 入れ替えは済んでいる(掃除が控えを消す) → 記録だけ消す(段は done)
    置き場・控えが 2 つ以上あって決められないときは None(何もしない)。
    """
    if kind == INSTALL_WINDOWS_ZIP:
        children = [c for c in root.iterdir() if c.is_dir() and not c.is_symlink()] if root.is_dir() else []
        incoming = _only([c for c in children if _swap.WINDOWS_INCOMING_DIR.fullmatch(c.name)])
        backup = _only([c for c in children if WINDOWS_BACKUP_DIR.fullmatch(c.name)])
    else:
        parent = target.parent
        children = [c for c in parent.iterdir() if c.is_dir() and not c.is_symlink()] if parent.is_dir() else []
        incoming = _only([c for c in children if _swap.MAC_INCOMING_APP.fullmatch(c.name)])
        backup = _only([c for c in children if MAC_BACKUP_APP.fullmatch(c.name)])
    if incoming is False or backup is False:
        return None
    to_version = _version_in(incoming.name) if incoming else None
    from_version = _version_in(backup.name) if backup else None
    to_version = to_version or from_version or "0.0.0"
    from_version = from_version or to_version
    backups = [backup.name] if backup else [
        f"backup-{from_version}" if kind == INSTALL_WINDOWS_ZIP else f".DriftPilot-{from_version}-backup.app"
    ]
    sw = _Swap(kind, target, root, from_version, to_version, [], backups, 1, _swap.PHASE_COPYING, True)
    if backup is None:
        return sw
    if kind == INSTALL_MAC_APP:
        if incoming is None and _present(target):
            sw.phase = _swap.PHASE_DONE
            return sw
        sw.items = [(target.name, True)]
        sw.phase = _swap.PHASE_ROLLING_BACK
        return sw
    if incoming is None:
        sw.phase = _swap.PHASE_DONE
        return sw
    names: set[str] = set()
    for folder in (backup, incoming, staged_root(kind, root / to_version)):
        try:
            names.update(child.name for child in folder.iterdir())
        except OSError:
            continue
    names = {name for name in names if _valid_top_name(name)}
    sw.items = [
        (name, _present(backup / name) or (_present(target / name) and _present(incoming / name)))
        for name in _commit_order(sorted(names))
    ]
    sw.phase = _swap.PHASE_ROLLING_BACK
    return sw


def _version_in(name: str) -> str | None:
    found = re.search(r"\d+\.\d+\.\d+", name)
    return found.group(0) if found else None


def _busy(sw: _Swap, is_alive: Callable[[int], bool], now: float) -> bool:
    """記録を書いた入れ替える側が動いていて、記録を STALE_SECONDS の中で書いたか(動いている最中は触らない)。"""
    if sw.pid == os.getpid():
        return False
    try:
        if now - sw.journal.stat().st_mtime > STALE_SECONDS:
            return False  # pid の使い回しの誤りを避ける
        return bool(is_alive(sw.pid))
    except Exception:  # noqa: BLE001 - 確かめられなければ動いていない扱い
        return False


def _try_forward(sw: _Swap, ops: Ops, log: UpdateLog) -> bool:
    try:
        _forward(sw, ops, log)
    except (OSError, _Stuck) as exc:
        log.error("recover-forward", "", exc)
        return False
    if sw.phase not in _swap.FINISHED_PHASES:
        try:
            _write_phase(sw, ops, _swap.PHASE_COMMITTED)
        except OSError as exc:
            log.error("journal", _swap.PHASE_COMMITTED, exc)
    return True


def _try_backward(sw: _Swap, ops: Ops, log: UpdateLog) -> bool:
    if sw.phase != _swap.PHASE_ROLLING_BACK:
        try:
            _write_phase(sw, ops, _swap.PHASE_ROLLING_BACK)
        except OSError as exc:
            log.error("journal", _swap.PHASE_ROLLING_BACK, exc)
    if not _backward(sw, ops, log):
        return False
    _finish_rollback(sw, ops, log)
    return True


def _notify_rollback(kind: str, target: Path, home: Path | None, log: UpdateLog) -> None:
    """起動のときに戻したことを、失敗の知らせ(last-failed.log と failed-notice)で伝える。書けなくても止めない。"""
    root = staging_root(kind, target, home)
    try:
        (root / LAST_FAILED_LOG).write_text("".join(log.lines), encoding="utf-8")
        (root / FAILED_NOTICE).write_bytes(b"")
    except OSError:
        pass


def recover(
    *,
    kind: str | None = None,
    target: Path | None = None,
    home: Path | None = None,
    ops: Ops | None = None,
    log: UpdateLog | None = None,
    is_alive: Callable[[int], bool] | None = None,
    now: float | None = None,
    notify: bool = False,
) -> str:
    """入れ替えの途中の記録(swap.json)があれば、古い版か新しい版の丸ごとにする。結果は RECOVER_… の文字。

    - 記録が無い: none(何もしない)
    - 記録を書いた入れ替える側が動いている: busy(何もしない)
    - copying: 置き場を消す(元の版には触っていない) → rolled-back
    - committing・committed・done(新しい側を写し終えて確かめ済み): 進める。進められなければ戻す
    - rolling-back: 戻す。戻せなければ進める
    - 記録が読めない・形が違う: 置き場と控えの形から戻す(_swap_from_folders)。決められなければ stuck
    - どちらもできない: stuck(何も消さずに記録を残す。次の起動・次の更新でもう一度試す)
    notify が真(起動のとき)で戻したときは、失敗の知らせ(last-failed.log・failed-notice)を書く。
    """
    kind = install_kind() if kind is None else kind
    if kind not in SUPPORTED_KINDS:
        return RECOVER_NONE
    target = install_target(kind) if target is None else Path(target)
    root = staging_root(kind, target, home)
    raw = _swap.read_journal(root / _swap.SWAP_JOURNAL)
    if raw is None:
        return RECOVER_NONE
    ops = Ops() if ops is None else ops
    log = UpdateLog(None, ops.now) if log is None else log
    sw = _swap_from_journal(raw, kind, target, root) if isinstance(raw, dict) else None
    from_folders = sw is None
    if sw is None:
        log("recover", "journal-unreadable")
        sw = _swap_from_folders(kind, target, root)
        if sw is None:
            log("recover", RECOVER_STUCK)
            return RECOVER_STUCK
    else:
        if is_alive is None:
            is_alive = ops.is_alive
        if _busy(sw, is_alive, time.time() if now is None else now):
            return RECOVER_BUSY
    log("recover", f"{sw.phase} {sw.from_version} -> {sw.to_version}")
    if sw.phase == _swap.PHASE_COPYING:
        if not _forget(sw, ops, log):
            return RECOVER_STUCK
        _discard_incoming(sw, ops, log)
        outcome = RECOVER_ROLLED_BACK
    elif sw.phase == _swap.PHASE_DONE and from_folders:
        _forget(sw, ops, log)  # 入れ替えは済んでいる。控えは掃除が消す
        outcome = RECOVER_FORWARD
    elif sw.phase in _swap.FORWARD_PHASES and not from_folders:
        if _try_forward(sw, ops, log):
            outcome = RECOVER_FORWARD
        elif _try_backward(sw, ops, log):
            outcome = RECOVER_ROLLED_BACK
        else:
            outcome = RECOVER_STUCK
    else:
        if _try_backward(sw, ops, log):
            outcome = RECOVER_ROLLED_BACK
        elif not from_folders and _try_forward(sw, ops, log):
            outcome = RECOVER_FORWARD
        else:
            outcome = RECOVER_STUCK
    log("recover", outcome)
    if notify and outcome == RECOVER_ROLLED_BACK:
        _notify_rollback(kind, target, home, log)
    return outcome


# --- 起動したときの印(gui_web から呼ぶ) ---


def _valid_staging(folder: Path, kind: str, target: Path | None, home: Path | None) -> bool:
    if not VERSION_DIR.fullmatch(folder.name) or folder.is_symlink() or not folder.is_dir():
        return False
    try:
        target = install_target(kind) if target is None else Path(target)
    except Exception:  # noqa: BLE001 - 入れ替える場所が分からなければ書かない
        return False
    return _same(folder.parent, staging_root(kind, target, home))


def write_started_ok(
    path: Path | str | None, *, kind: str | None = None, target: Path | None = None, home: Path | None = None
) -> bool:
    """名前が started-ok で、親が決まった準備の場所の中の X.Y.Z のフォルダーのときだけ、空のファイルを書く。書いたら真。"""
    if path is None:
        return False
    path = Path(path)
    kind = install_kind() if kind is None else kind
    if path.name != STARTED_OK or kind not in SUPPORTED_KINDS:
        return False
    if not _valid_staging(path.parent, kind, target, home):
        return False
    try:
        path.write_bytes(b"")
    except OSError:
        return False
    return True


def read_failed_log_arg(path: Any) -> str | None:
    """--update-failed の引数。名前が last-failed.log のときだけ、知らせに出す文字として返す(ほかは None)。"""
    if not isinstance(path, str) or not path or any(ord(ch) < 0x20 for ch in path):
        return None
    if Path(path).name != LAST_FAILED_LOG:
        return None
    return path
