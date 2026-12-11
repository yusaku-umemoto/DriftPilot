"""署名と指紋を確かめる(ADR-0188 決定4 / REQ-253 §3)。

- SHA256SUMS.txt: 1 行に「小文字の 16 進 64 桁・空白 2 つ・ファイルの名前」。行の終わりは LF、ASCII
- SHA256SUMS.txt.sig: SHA256SUMS.txt のバイト列そのままへの Ed25519 の署名 64 バイトを base64 にした 1 行(末尾の改行は 1 つまで)
- 確かめる順は「署名 → 一覧に名前がある → 大きさ → 指紋」。verify_listing(署名と一覧)と verify_file(大きさと指紋)で守る。
  1 つでも違えば、その後に進まない
- 一覧の版つきの名前は、全部が取り込む版と同じでなければ断る(listing_versions_match。bugfix 2026-12-09)
- 展開した後の中身の一覧(manifest)を作って照らす部品(manifest_entries・manifest_bytes・parse_manifest・compare_manifest。
  bugfix 2026-12-09。prepare と apply が使う)

cryptography は verify_signature の中で読む(入っていなくても画面や CLI を読み込むところでは落ちない。
入っていないことは selfcheck の「署名の確かめ」の行で分かる)。
"""

import base64
import binascii
import hashlib
import json
import os
import re
import stat as stat_module
from collections.abc import Mapping
from pathlib import Path

from driftpilot.update.errors import IntegrityError, SignatureError
from driftpilot.update.keys import TRUSTED_KEYS

SUMS_NAME = "SHA256SUMS.txt"
SIG_NAME = "SHA256SUMS.txt.sig"
SIGNATURE_BYTES = 64
_LINE = re.compile(r"[0-9a-f]{64}  [A-Za-z0-9._-]+")
_READ_CHUNK = 1024 * 1024


def _signature_bytes(sig: bytes) -> bytes:
    """.sig の中身を 64 バイトの署名にする。形が違えば SignatureError。"""
    if not isinstance(sig, (bytes, bytearray)):
        raise SignatureError
    data = bytes(sig)
    if data.endswith(b"\n"):
        data = data[:-1]
    try:
        text = data.decode("ascii")
        raw = base64.b64decode(text, validate=True)
    except (UnicodeDecodeError, binascii.Error, ValueError):
        raise SignatureError from None
    if len(raw) != SIGNATURE_BYTES:
        raise SignatureError
    return raw


def verify_signature(sums: bytes, sig: bytes, keys: Mapping[str, bytes] = TRUSTED_KEYS) -> str:
    """keys のどれかの鍵で署名が合えば、その鍵の名前を返す(並びの順に確かめる)。合わなければ SignatureError。

    keys は「名前 → 公開の鍵の 32 バイト」(テストは一時の鍵を渡す)。cryptography が無いときも SignatureError。
    """
    raw = _signature_bytes(sig)
    if not isinstance(sums, (bytes, bytearray)):
        raise SignatureError
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        raise SignatureError from None
    for name, public in keys.items():
        try:
            key = Ed25519PublicKey.from_public_bytes(bytes(public))
        except (ValueError, TypeError):
            continue
        try:
            key.verify(raw, bytes(sums))
        except InvalidSignature:
            continue
        return name
    raise SignatureError


def parse_sums(sums: bytes) -> dict[str, str]:
    """SHA256SUMS.txt を「名前 → 指紋」にする。空・空の行・同じ名前の 2 行・形の違う行・CR・最後の LF が無い、は IntegrityError。"""
    if not isinstance(sums, (bytes, bytearray)) or not sums:
        raise IntegrityError
    try:
        text = bytes(sums).decode("ascii")
    except UnicodeDecodeError:
        raise IntegrityError from None
    if not text.endswith("\n"):
        raise IntegrityError
    found: dict[str, str] = {}
    for line in text[:-1].split("\n"):
        if _LINE.fullmatch(line) is None:
            raise IntegrityError
        digest, name = line[:64], line[66:]
        if name in found:
            raise IntegrityError
        found[name] = digest
    return found


def sha256_file(path: Path | str) -> str:
    """ファイルの SHA-256(小文字の 16 進)。1 MiB ずつ読む。"""
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while chunk := stream.read(_READ_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def verify_listing(sums: bytes, sig: bytes, name: str, keys: Mapping[str, bytes] = TRUSTED_KEYS) -> tuple[str, str]:
    """署名を確かめてから一覧を読み、name の指紋を返す: (合った鍵の名前, 期待する指紋)。

    署名が合わなければ一覧を読まない(SignatureError)。一覧に name が無ければ IntegrityError。
    """
    key = verify_signature(sums, sig, keys)
    digests = parse_sums(sums)
    if name not in digests:
        raise IntegrityError
    return key, digests[name]


def listing_versions_match(sums: bytes, version: str) -> bool:
    """一覧の版つきの配る物(DriftPilot-X.Y.Z-…)の版が、全部 version と同じか(bugfix 2026-12-09)。

    署名は一覧のバイト列にかかり、配る物の名前に版が入っている。sign_release.py は版のそろった一覧しか作らないので、
    ほかの版の名前が混じる一覧は、別の版の一覧を使い回したものとして断る。版なしの名前(other.txt など)は見ない。
    """
    pattern = re.compile(r"DriftPilot-(\d+\.\d+\.\d+)-[A-Za-z0-9._-]+")
    for name in parse_sums(sums):
        match = pattern.fullmatch(name)
        if match is not None and match.group(1) != version:
            return False
    return True


# --- 準備のフォルダーの中身の一覧(manifest。bugfix 2026-12-09) ---
#
# 準備で署名と指紋を確かめてから、入れ替えるまでの間に、準備のフォルダーの中身を書き換えられないように、
# 展開した後の全部の項目(フォルダー・ファイルの指紋と大きさ・シンボリックリンクの先)を一覧にして覚え、
# 新しい版を起動する直前・入れ替える直前・写した後に照らし直す。

MANIFEST_FORMAT = 1
MANIFEST_MAX_BYTES = 16 * 1024 * 1024
MANIFEST_MAX_ENTRIES = 200_000


class ManifestMismatch(IntegrityError):
    """準備のフォルダーの中身が、準備で確かめた時の一覧と違う。first は最初に違った項目の名前(記録に書くだけ)。"""

    def __init__(self, first: str = "") -> None:
        super().__init__()
        self.first = first


def _entry_of(path: Path, rel: str) -> list:
    info = path.lstat()
    mode = info.st_mode
    is_junction = getattr(path, "is_junction", None)
    if stat_module.S_ISLNK(mode) or (is_junction is not None and is_junction()):
        return [rel, "l", os.readlink(path)]
    if stat_module.S_ISDIR(mode):
        return [rel, "d"]
    if stat_module.S_ISREG(mode):
        return [rel, "f", sha256_file(path), info.st_size]
    raise ManifestMismatch(rel)  # ほかの種類(FIFO・デバイスなど)は配る物に無い


def manifest_entries(root: Path | str, names: list[str] | None = None) -> list[list]:
    """root の下の全部の項目を [名前, 種類, …] の並びにする(名前は root からの / 区切り。名前の順)。

    種類は d(フォルダー)・f(ファイル。指紋と大きさ)・l(シンボリックリンク・Windows のジャンクション。リンクの先の文字)。
    リンクはたどらない。names を渡すと、root のすぐ下のその名前だけを見る(Windows の入れ替えた場所。settings などは見ない)。
    無い名前・読めない項目は ManifestMismatch。
    """
    root = Path(root)
    entries: list[list] = []
    try:
        tops = sorted(child.name for child in root.iterdir()) if names is None else sorted(names)
    except OSError:
        raise ManifestMismatch(root.name) from None
    stack: list[tuple[Path, str]] = [(root / name, name) for name in reversed(tops)]
    while stack:
        path, rel = stack.pop()
        try:
            entry = _entry_of(path, rel)
        except ManifestMismatch:
            raise
        except OSError:
            raise ManifestMismatch(rel) from None
        entries.append(entry)
        if len(entries) > MANIFEST_MAX_ENTRIES:
            raise ManifestMismatch(rel)
        if entry[1] == "d":
            try:
                children = sorted(child.name for child in path.iterdir())
            except OSError:
                raise ManifestMismatch(rel) from None
            stack.extend((path / name, f"{rel}/{name}") for name in reversed(children))
    entries.sort(key=lambda item: item[0])
    return entries


def manifest_bytes(entries: list[list], plan_sha256: str) -> bytes:
    """一覧を決まった形の JSON のバイト列にする(同じ中身なら同じバイト列)。plan.json の指紋も入れる。"""
    body = {"format": MANIFEST_FORMAT, "plan_sha256": plan_sha256, "entries": entries}
    return json.dumps(body, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("ascii")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_manifest(data: bytes, expected_sha256: str) -> tuple[str, list[list]]:
    """manifest のバイト列の指紋が expected_sha256 と同じときだけ読み、(plan.json の指紋, 一覧) を返す。違えば ManifestMismatch。"""
    if (
        not isinstance(expected_sha256, str)
        or re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None
        or len(data) > MANIFEST_MAX_BYTES
        or sha256_bytes(data) != expected_sha256
    ):
        raise ManifestMismatch("manifest")
    try:
        body = json.loads(data.decode("ascii"))
    except (UnicodeDecodeError, ValueError):
        raise ManifestMismatch("manifest") from None
    if (
        not isinstance(body, dict)
        or body.get("format") != MANIFEST_FORMAT
        or not isinstance(body.get("plan_sha256"), str)
        or not isinstance(body.get("entries"), list)
    ):
        raise ManifestMismatch("manifest")
    return body["plan_sha256"], body["entries"]


def compare_manifest(expected: list[list], actual: list[list]) -> None:
    """2 つの一覧が同じか。違えば、最初に違った項目の名前を持つ ManifestMismatch。"""
    if expected == actual:
        return
    for want, got in zip(expected, actual):
        if want != got:
            raise ManifestMismatch(str(want[0]) if want else "")
    longer = expected if len(expected) > len(actual) else actual
    raise ManifestMismatch(str(longer[min(len(expected), len(actual))][0]))


def verify_file(path: Path | str, release_size: int, digest: str) -> None:
    """大きさが Release の size と同じか(違えば指紋を計算しない)、指紋が同じかを確かめる。違えば IntegrityError。"""
    try:
        size = Path(path).stat().st_size
    except OSError:
        raise IntegrityError from None
    if size != release_size:
        raise IntegrityError
    try:
        actual = sha256_file(path)
    except OSError:
        raise IntegrityError from None
    if actual != digest:
        raise IntegrityError
