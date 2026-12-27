#!/usr/bin/env python3
"""書き出した音声のラウドネス（Integrated LUFS）とトゥルーピーク（dBTP）を測り、目標と照合する。

ffmpeg の loudnorm フィルター（解析のみ）を使う。Python 標準ライブラリだけで動く。

使い方:
    python3 scripts/measure_loudness.py export.mp3
    python3 scripts/measure_loudness.py a.wav b.wav --info          # 合否を出さず値だけ（前処理後の確認など）
    python3 scripts/measure_loudness.py youtube.mp3 --target -14 --max-peak -1.0

既定の目標（同梱の書き出しプリセットの値）:
    Integrated -16 LUFS ±1 ／ True Peak -2.0 dBTP 以下

終了コード: 0＝全部合格（--info のときは常に0）／1＝不合格あり／2＝測定できないファイルあり
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys


def measure(path: str) -> dict | None:
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-i", path,
           "-af", "loudnorm=print_format=json", "-f", "null", "-"]
    res = subprocess.run(cmd, capture_output=True, text=True)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", res.stderr, re.S)
    if not m:
        return None
    d = json.loads(m.group(0))
    try:
        return {"I": float(d["input_i"]), "TP": float(d["input_tp"]), "LRA": float(d["input_lra"])}
    except (KeyError, ValueError):
        return None


def duration(path: str) -> float | None:
    if not shutil.which("ffprobe"):
        return None
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=nw=1:nk=1", path], capture_output=True, text=True).stdout.strip()
    try:
        return float(out)
    except ValueError:
        return None


def main() -> None:
    ap = argparse.ArgumentParser(description="Integrated LUFS / True Peak を測って合否を出す")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--target", type=float, default=-16.0, help="目標 Integrated（LUFS）。既定 -16")
    ap.add_argument("--tolerance", type=float, default=1.0, help="許容幅（±LU）。既定 1")
    ap.add_argument("--max-peak", type=float, default=-2.0, help="True Peak の上限（dBTP）。既定 -2.0")
    ap.add_argument("--info", action="store_true", help="合否を出さず値だけ表示")
    args = ap.parse_args()

    if not shutil.which("ffmpeg"):
        print("[ERROR] ffmpeg が見つかりません。インストールしてください", file=sys.stderr)
        sys.exit(2)

    worst = 0
    if not args.info:
        print(f"目標: {args.target:+.1f} LUFS ±{args.tolerance:.1f} ／ True Peak {args.max_peak:+.1f} dBTP 以下")
    for f in args.files:
        r = measure(f)
        if r is None:
            print(f"[ERROR] 測れませんでした: {f}")
            worst = max(worst, 2)
            continue
        dur = duration(f)
        dur_s = f"{dur:.2f}s" if dur is not None else "?"
        line = f"I {r['I']:+.1f} LUFS ／ TP {r['TP']:+.1f} dBTP ／ LRA {r['LRA']:.1f} LU ／ 尺 {dur_s}"
        if args.info:
            print(f"{line}  {f}")
            continue
        ok_i = abs(r["I"] - args.target) <= args.tolerance
        ok_tp = r["TP"] <= args.max_peak
        verdict = "合格" if (ok_i and ok_tp) else "不合格"
        notes = []
        if not ok_i:
            notes.append("ラウドネスが目標から外れています")
        if not ok_tp:
            notes.append("ピークが上限を超えています")
        print(f"[{verdict}] {line}  {f}" + (f"（{'・'.join(notes)}）" if notes else ""))
        if verdict == "不合格":
            worst = max(worst, 1)
    sys.exit(worst)


if __name__ == "__main__":
    main()
