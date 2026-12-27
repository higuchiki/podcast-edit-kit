#!/usr/bin/env python3
"""Auphonic のマルチトラック処理で、話者ごとに前処理した WAV を作る。

Python 標準ライブラリだけで動く（追加インストール不要）。

使い方:
    export AUPHONIC_TOKEN=...   # Auphonic の API キー（値をファイルやログに書かない）
    python3 scripts/auphonic_multitrack.py speaker1.wav speaker2.wav -o out/

    # 送る設定だけ確かめる（API は呼ばない）
    python3 scripts/auphonic_multitrack.py speaker1.wav speaker2.wav -o out/ --dry-run

入力:
    1〜N 本の音声ファイル（1人1ファイル・同じ長さ・同じ開始位置にそろえておく）。
    並べた順に「話者1」「話者2」…になる。

出力:
    out/ に、入力ファイル名の後ろに _auphonic を付けた WAV を入力と同じ順で保存する。
    同じ名前のファイルが既にあれば、上書きせずに止まる。

設定（note 記事と同じ）:
    トラックごと : Noise Reduction ON（Dynamic Denoiser）／Filtering ON（AutoEQ）／
                   Leveler の強さ 100%／Compressor Auto
    全体（マスター）: Adaptive Leveler ON／Adaptive Noise Gate ON／Crossgate ON／
                   Loudness Normalization ON・-24 LUFS

注意（頭のずれ）:
    Auphonic の出力は、条件によって先頭に余分な音が付いて後ろにずれたり、
    尺が入力より長くなったりすることがある。このスクリプトは処理後に
    入力と出力の尺を比べ、差が 0.05 秒を超えたら警告を出す（ffprobe が
    使えるときだけ）。警告が出たら、Resolve に置く前に入力と出力を聴き比べて
    頭の位置を確かめること。
"""
from __future__ import annotations

import argparse
import io
import json
import mimetypes
import os
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from pathlib import Path

API = "https://auphonic.com/api"

# トラックごとの設定（全トラック共通）
TRACK_ALGORITHMS = {
    "denoise": True,
    "denoisemethod": "dynamic",
    "filtering": True,
    "filtermethod": "autoeq",
    "levelerstrength": 100,
    "compressor": "auto",
}

# 全体（マスター）の設定
MASTER_ALGORITHMS = {
    "leveler": True,
    "gate": True,
    "crossgate": True,
    "normloudness": True,
    "loudnesstarget": -24,
}

DURATION_TOLERANCE_SEC = 0.05


def ssl_context() -> ssl.SSLContext:
    """証明書の検証は常に有効。python.org 版の Python で証明書ストアが空のときは
    certifi（入っていれば）か OS の証明書ファイルを読む（検証を切ることはしない）。"""
    ctx = ssl.create_default_context()
    if ctx.cert_store_stats().get("x509_ca", 0) > 0:
        return ctx
    try:
        import certifi  # type: ignore
        ctx.load_verify_locations(certifi.where())
        return ctx
    except ImportError:
        pass
    for path in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
        if os.path.exists(path):
            ctx.load_verify_locations(path)
            break
    return ctx


SSL_CTX = ssl_context()


def die(msg: str, code: int = 1) -> None:
    print(f"[ERROR] {msg}", file=sys.stderr)
    sys.exit(code)


def request(method: str, url: str, token: str, data: bytes | None = None,
            headers: dict | None = None, timeout: int = 60) -> bytes:
    h = {"User-Agent": "resolve-podcast-audio-template"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    # 認証ヘッダーはリダイレクト先に送らない（ダウンロードは署名付き URL へ転送され、
    # 認証ヘッダーが付いたままだと保存先が 400 を返す）
    req.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:500]
        die(f"{method} {url.split('?')[0]} -> HTTP {e.code}: {body}")
    return b""


def api_json(method: str, path: str, token: str, payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else None
    raw = request(method, f"{API}{path}", token, data, headers)
    return json.loads(raw.decode("utf-8")).get("data") or {}


def upload(prod: str, field: str, path: Path, token: str) -> None:
    boundary = uuid.uuid4().hex
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field}"; filename="{path.name}"\r\n'
        f"Content-Type: {mime}\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode()
    body = head + path.read_bytes() + tail
    request("POST", f"{API}/production/{prod}/upload.json", token, body,
            {"Content-Type": f"multipart/form-data; boundary={boundary}"}, timeout=1800)


def duration(path: Path) -> float | None:
    if not shutil.which("ffprobe"):
        return None
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, check=True).stdout.strip()
        return float(out)
    except (subprocess.CalledProcessError, ValueError):
        return None


def credits(token: str) -> float | None:
    try:
        return float(api_json("GET", "/user.json", token).get("credits"))
    except (TypeError, ValueError):
        return None


def build_payload(title: str, n: int) -> dict:
    return {
        "is_multitrack": True,
        "metadata": {"title": title},
        "algorithms": MASTER_ALGORITHMS,
        "output_files": [{"format": "tracks", "ending": "wav.zip"}],
        "multi_input_files": [
            {"id": f"track_{i:02d}", "type": "multitrack", "algorithms": TRACK_ALGORITHMS}
            for i in range(1, n + 1)
        ],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Auphonic multitrack -> speaker WAVs")
    ap.add_argument("inputs", nargs="+", type=Path, help="話者ごとの音声（話者1, 話者2, ... の順）")
    ap.add_argument("-o", "--out-dir", required=True, type=Path, help="出力先フォルダ")
    ap.add_argument("--title", default="podcast-multitrack", help="Auphonic 上のプロダクション名")
    ap.add_argument("--poll", type=int, default=15, help="完了確認の間隔（秒）")
    ap.add_argument("--dry-run", action="store_true", help="送る設定を表示するだけ（API を呼ばない）")
    ap.add_argument("--resume", metavar="UUID",
                    help="作成済みプロダクションの完了待ち・ダウンロードだけやり直す（再処理しない）")
    args = ap.parse_args()

    inputs = [p.expanduser().resolve() for p in args.inputs]
    for p in inputs:
        if not p.is_file():
            die(f"入力が見つかりません: {p}")
    out_dir = args.out_dir.expanduser().resolve()
    targets = [out_dir / f"{p.stem}_auphonic.wav" for p in inputs]
    if len({t.name for t in targets}) != len(targets):
        die("入力ファイル名（拡張子を除く）が重複しています。名前を変えてください")
    for t in targets:
        if t.exists():
            die(f"出力先に同じ名前のファイルがあります（上書きしません）: {t}")

    payload = build_payload(args.title, len(inputs))
    print("送る設定:")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if args.dry_run:
        print("[DRY-RUN] API は呼んでいません")
        return

    token = os.environ.get("AUPHONIC_TOKEN", "").strip()
    if not token:
        die("環境変数 AUPHONIC_TOKEN が空です。API キーは環境変数で渡してください", 2)

    before = credits(token)
    if args.resume:
        prod = args.resume
        print(f"プロダクション（再開）: {prod}")
    else:
        prod = api_json("POST", "/productions.json", token, payload).get("uuid")
        if not prod:
            die("プロダクションを作れませんでした")
        print(f"プロダクション: {prod}（ダウンロードで失敗したら --resume {prod} でやり直せます）")

        for i, p in enumerate(inputs, 1):
            print(f"アップロード中 話者{i}: {p.name}")
            upload(prod, f"track_{i:02d}", p, token)

        api_json("POST", f"/production/{prod}/start.json", token)
        print("処理を開始しました。完了を待ちます…")
    while True:
        data = api_json("GET", f"/production/{prod}.json", token)
        status = data.get("status_string", "")
        print(f"  状態: {status}")
        if status == "Done":
            break
        if status in ("Error", "Failed"):
            die(f"Auphonic の処理が失敗しました: {data.get('error_message') or status}")
        time.sleep(args.poll)

    url = next((f.get("download_url") for f in data.get("output_files", [])
                if f.get("format") == "tracks" and f.get("download_url")), None)
    if not url:
        die("話者別トラックの ZIP が見つかりません")
    print("話者別トラックの ZIP をダウンロード中…")
    raw = request("GET", url, token, timeout=1800)

    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        members = sorted(n for n in z.namelist() if n.lower().endswith(".wav"))
        if len(members) != len(inputs):
            die(f"ZIP 内の WAV の本数（{len(members)}）が入力（{len(inputs)}）と違います: {members}")
        # ZIP 内の名前はトラック ID（track_01.wav, track_02.wav …）。ID で対応させ、
        # 見つからないときだけ名前の並び順で対応させる。
        mapping: dict[int, str] = {}
        for i in range(len(inputs)):
            tid = f"track_{i + 1:02d}"
            mapping[i] = next((m for m in members if Path(m).stem == tid), members[i])
        out_dir.mkdir(parents=True, exist_ok=True)
        for i, t in enumerate(targets):
            with z.open(mapping[i]) as src, open(t, "xb") as dst:
                shutil.copyfileobj(src, dst)
            print(f"話者{i + 1}: {mapping[i]} -> {t}")

    for p, t in zip(inputs, targets):
        din, dout = duration(p), duration(t)
        if din is None or dout is None:
            print(f"[INFO] 尺の比較はスキップ（ffprobe なし）: {t.name}")
            continue
        diff = dout - din
        mark = "OK" if abs(diff) <= DURATION_TOLERANCE_SEC else "WARN"
        print(f"[{mark}] 尺 入力 {din:.3f}s / 出力 {dout:.3f}s（差 {diff:+.3f}s）: {t.name}")
        if mark == "WARN":
            print("       頭のずれの可能性があります。Resolve に置く前に入力と聴き比べてください")

    after = credits(token)
    if before is not None and after is not None:
        print(f"Auphonic クレジット残量: {before:.4f} -> {after:.4f} 時間（この実行での変化 {before - after:.4f} 時間）")
    used = (data.get("used_credits") or {}).get("combined")
    if used is not None:
        print(f"このプロダクションの消費クレジット（Auphonic の記録）: {used} 時間")
    print("完了")


if __name__ == "__main__":
    main()
