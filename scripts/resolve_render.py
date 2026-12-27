#!/usr/bin/env python3
"""DaVinci Resolve（Studio 版）の外部スクリプトで、テンプレートに話者の音声を置いて書き出す。

やること（--confirm を付けたときだけ実行。付けなければ計画を表示して終わる）:
  1. いま開いているプロジェクト名・タイムライン名・ページを記録し、そのプロジェクトを保存する
  2. 同梱の drp を、指定した名前の新しいプロジェクトとして読み込む（同名があれば止まる）
  3. 話者の WAV をメディアプールに読み込み、タイムライン EDIT のトラック「話者1」「話者2」の先頭に置く
  4. 同梱の書き出しプリセット（xml）を読み込み、保存先と名前だけ指定して書き出す
  5. 書き出しの完了を待ち、ジョブを片付けて保存する
  6. 最初に開いていたプロジェクト・タイムライン・ページへ戻す

前提:
  - DaVinci Resolve Studio が起動していて、環境設定 > システム > 一般 の
    外部スクリプト（公式 README の表記は External scripting）が Local になっていること
  - 公式の README は、この外部スクリプトの設定を Studio 版の環境設定として説明している。
    無料版で外部から接続できるかは公式に書かれておらず、作者も確認していない。
    接続できない場合は SKILL.md の「人に頼む3ステップ」で進める
  - Resolve の画面を前面に出したり、クリックしたりはしない（API だけを使う）

使い方:
    python3 scripts/resolve_render.py --project-name "EP001 音声" \\
        --speaker out/speaker1_auphonic.wav --speaker out/speaker2_auphonic.wav \\
        --out-dir ~/Desktop/podcast_export            # まず計画を確認
    （同じコマンドに --confirm を付けて実行）

API で「できない」こと（このスクリプトはやらない）:
  - トラックの EQ・ディエッサー・コンプの値を読む・変える API は無い（設定は drp に入っている）
  - エフェクトごとトラックを複製する API は無い（3人以上は Fairlight ページで人が複製する）
  - 書き出しのノーマライズ（-16 LKFS など）を個別に指定する RenderSettings のキーは無い。
    ノーマライズは同梱プリセット（xml）を ImportRenderPreset で読み込むことで適用する。
    プリセットを読み込めなかったときは、代わりの設定で書き出さずに止まる
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATE_DIR = HERE.parent / "template"
DEFAULT_DRP = TEMPLATE_DIR / "Podcast音声テンプレート_2人.drp"
DEFAULT_PRESET = TEMPLATE_DIR / "書き出しプリセット" / "Podcast_MP3_256k_16LKFS.xml"
TIMELINE_NAME = "EDIT"
TRACK_PREFIX = "話者"
RENDER_TIMEOUT_SEC = 6 * 3600


def die(msg: str, code: int = 1) -> None:
    print(f"[ERROR] {msg}", file=sys.stderr)
    sys.exit(code)


def get_resolve():
    """公式 README の External Interpreters の手順で DaVinciResolveScript を読み込む。"""
    if not os.environ.get("RESOLVE_SCRIPT_API"):
        if sys.platform.startswith("darwin"):
            api = "/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting"
        elif sys.platform.startswith("win"):
            api = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"),
                               "Blackmagic Design", "DaVinci Resolve", "Support", "Developer", "Scripting")
        else:
            api = "/opt/resolve/Developer/Scripting"
    else:
        api = os.environ["RESOLVE_SCRIPT_API"]
    sys.path.append(os.path.join(api, "Modules"))
    try:
        import DaVinciResolveScript as dvr  # type: ignore
    except ImportError as e:
        die(f"DaVinciResolveScript を読み込めません（{e}）。Resolve のインストールと README の環境変数を確認してください")
    resolve = dvr.scriptapp("Resolve")
    if resolve is None:
        die("Resolve に接続できません。Resolve が起動しているか、環境設定 > システム > 一般 の "
            "外部スクリプト（External scripting）が Local になっているかを確認してください。"
            "無料版で接続できない場合は、SKILL.md の「人に頼む3ステップ」で進めてください", 3)
    return resolve


def find_timeline(project, name: str):
    for i in range(1, (project.GetTimelineCount() or 0) + 1):
        tl = project.GetTimelineByIndex(i)
        if tl and tl.GetName() == name:
            return tl
    return None


def speaker_tracks(tl) -> dict[str, int]:
    out = {}
    for i in range(1, (tl.GetTrackCount("audio") or 0) + 1):
        out[tl.GetTrackName("audio", i)] = i
    return out


def wait_render(project, job_id: str) -> dict:
    t0 = time.time()
    last = None
    while True:
        st = project.GetRenderJobStatus(job_id) or {}
        s = st.get("JobStatus")
        pct = st.get("CompletionPercentage")
        if (s, pct) != last:
            print(f"  書き出し: {s} {pct}%")
            last = (s, pct)
        if s in ("Complete", "Failed", "Cancelled"):
            return st
        if time.time() - t0 > RENDER_TIMEOUT_SEC:
            return {"JobStatus": "Timeout"}
        time.sleep(2)


def main() -> None:
    ap = argparse.ArgumentParser(description="テンプレートに話者の音声を置いて書き出す（Resolve Studio・外部スクリプト）")
    ap.add_argument("--project-name", required=True, help="新しく作るプロジェクトの名前（既存と同じなら止まる）")
    ap.add_argument("--speaker", action="append", required=True, type=Path,
                    help="話者の WAV（1本ずつ指定。指定した順に 話者1, 話者2）")
    ap.add_argument("--out-dir", required=True, type=Path, help="書き出し先フォルダ")
    ap.add_argument("--output-name", help="書き出すファイル名（拡張子なし。既定はプロジェクト名）")
    ap.add_argument("--drp", type=Path, default=DEFAULT_DRP)
    ap.add_argument("--preset", type=Path, default=DEFAULT_PRESET)
    ap.add_argument("--keep-preset", action="store_true",
                    help="読み込んだ書き出しプリセットを Resolve に残す（既定は終わったら削除）")
    ap.add_argument("--confirm", action="store_true", help="実行する（付けなければ計画の表示だけ）")
    args = ap.parse_args()

    speakers = [p.expanduser().resolve() for p in args.speaker]
    for p in speakers:
        if not p.is_file():
            die(f"話者の音声が見つかりません: {p}")
    drp, preset = args.drp.expanduser().resolve(), args.preset.expanduser().resolve()
    for p in (drp, preset):
        if not p.is_file():
            die(f"テンプレートが見つかりません: {p}")
    preset_name = preset.stem  # プリセット名＝ファイル名
    out_dir = args.out_dir.expanduser().resolve()
    out_name = args.output_name or args.project_name
    expected = out_dir / f"{out_name}.mp3"
    if expected.exists():
        die(f"同じ名前の書き出しファイルが既にあります（上書きしません）: {expected}")

    resolve = get_resolve()
    pm = resolve.GetProjectManager()
    print(f"接続先: {resolve.GetProductName()} {resolve.GetVersionString()}（Studio: {resolve.IsStudio()}）")

    # --- 元の状態を記録 ---
    orig_proj = pm.GetCurrentProject()
    orig_name = orig_proj.GetName() if orig_proj else None
    orig_tl = orig_proj.GetCurrentTimeline() if orig_proj else None
    orig_tl_name = orig_tl.GetName() if orig_tl else None
    orig_page = resolve.GetCurrentPage()
    existing = pm.GetProjectListInCurrentFolder() or []
    if args.project_name in existing:
        die(f"プロジェクト「{args.project_name}」が既にあります。別の名前を指定してください")
    if len(speakers) > 2:
        die("テンプレートの話者トラックは2本です。3人以上は Fairlight ページでトラックを複製してから、"
            "人の手で置いてください（エフェクトごと複製する API はありません）")
    preset_existed = preset_name in (orig_proj.GetRenderPresetList() if orig_proj else [])

    print("計画:")
    print(f"  いまのプロジェクト: {orig_name}／タイムライン: {orig_tl_name}／ページ: {orig_page}（保存してから進み、最後に戻す）")
    print(f"  新しいプロジェクト: {args.project_name}（{drp.name} から読み込み・現在のプロジェクトフォルダ）")
    for i, p in enumerate(speakers, 1):
        print(f"  {TRACK_PREFIX}{i} ← {p}")
    if preset_existed:
        print(f"  書き出しプリセット: 同名「{preset_name}」が既にあるので、それを使う（同梱 xml と同じとは限らない）")
    else:
        print(f"  書き出しプリセット: {preset.name} を読み込む（終わったら{'残す' if args.keep_preset else '削除する'}）")
    print(f"  書き出し先: {expected}")
    if not args.confirm:
        print("[計画のみ] 実行するには --confirm を付けてください")
        return

    if orig_proj and not pm.SaveProject():
        die("いまのプロジェクトを保存できませんでした。中止します（何も変えていません）")

    job_id = None
    imported_preset = False
    try:
        if not pm.ImportProject(str(drp), args.project_name):
            die("drp を読み込めませんでした（Resolve 21.1 以降か確認してください）")
        proj = pm.LoadProject(args.project_name)
        if not proj:
            die("読み込んだプロジェクトを開けませんでした")
        tl = find_timeline(proj, TIMELINE_NAME)
        if not tl or not proj.SetCurrentTimeline(tl):
            die(f"タイムライン {TIMELINE_NAME} が見つかりません")
        tracks = speaker_tracks(tl)
        start = tl.GetStartFrame()
        mp = proj.GetMediaPool()
        for i, p in enumerate(speakers, 1):
            tname = f"{TRACK_PREFIX}{i}"
            if tname not in tracks:
                die(f"トラック「{tname}」がありません（トラック: {list(tracks)}）")
            items = mp.ImportMedia([str(p)]) or []  # 辞書形式（FilePath だけ）は None が返った（21.2 で実測）
            if len(items) != 1:
                die(f"メディアプールに読み込めませんでした: {p}")
            placed = mp.AppendToTimeline([{"mediaPoolItem": items[0], "mediaType": 2,
                                           "trackIndex": tracks[tname], "recordFrame": start}]) or []
            if not placed:
                die(f"{tname} に置けませんでした（モノラルの WAV か確認してください）: {p.name}")
            got = [it.GetStart() for it in tl.GetItemListInTrack("audio", tracks[tname]) or []]
            if start not in got:
                die(f"{tname} のクリップが先頭（{start}）にありません: {got}")
            print(f"  {tname}: 配置しました（開始フレーム {start}）")
        pm.SaveProject()

        # --- 書き出し設定：同梱プリセットを読み込む ---
        if preset_existed:
            print(f"[WARN] 同名プリセット「{preset_name}」を使います")
        else:
            if not resolve.ImportRenderPreset(str(preset)):
                die("書き出しプリセットを読み込めませんでした。代わりの設定では書き出さずに止めます。"
                    "デリバーページで手動で読み込んでください")
            imported_preset = True
        if not proj.LoadRenderPreset(preset_name):
            die(f"書き出しプリセット「{preset_name}」を選べませんでした")
        out_dir.mkdir(parents=True, exist_ok=True)
        if not proj.SetRenderSettings({"SelectAllFrames": True, "TargetDir": str(out_dir),
                                       "CustomName": out_name}):
            die("保存先・ファイル名を設定できませんでした")
        resolve.OpenPage("deliver")  # エディットページのままだと書き出しが始まらない事例がある
        job_id = proj.AddRenderJob()
        if not job_id:
            die("書き出しジョブを作れませんでした")
        if not proj.StartRendering([job_id]):  # 自分のジョブだけを書き出す
            die("書き出しを開始できませんでした")
        st = wait_render(proj, job_id)
        if st.get("JobStatus") != "Complete":
            die(f"書き出しが完了しませんでした: {st}")
        print(f"書き出し完了: {expected}")
        print("次に確かめる: python3 scripts/measure_loudness.py " + str(expected))
    finally:
        proj = pm.GetCurrentProject()
        if proj and proj.GetName() == args.project_name:
            if job_id:
                proj.DeleteRenderJob(job_id)  # ジョブだけ消す（書き出したファイルは残る）
            if imported_preset and not args.keep_preset:
                proj.DeleteRenderPreset(preset_name)
            pm.SaveProject()
        # --- 元の状態に戻す ---
        if orig_name and orig_name != args.project_name:
            back = pm.LoadProject(orig_name)
            if back and orig_tl_name:
                tl0 = find_timeline(back, orig_tl_name)
                if tl0:
                    back.SetCurrentTimeline(tl0)
            print(f"元のプロジェクトに戻しました: {orig_name}" if back else
                  f"[WARN] 元のプロジェクト「{orig_name}」に戻せませんでした。手で開いてください")
        if orig_page:
            resolve.OpenPage(orig_page)


if __name__ == "__main__":
    main()
