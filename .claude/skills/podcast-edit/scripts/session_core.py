import subprocess,sys,sound,assets
from pathlib import Path
from sound import FPS
def die(m):
    print("エラー:", m); sys.exit(1)


def run(cmd):
    try:
        r = subprocess.run([str(c) for c in cmd], capture_output=True)
    except FileNotFoundError:
        die(f"{cmd[0]} が見つからない（references/準備.md）")
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode:
        die(err[-800:])
    return r.stdout.decode("utf-8", "replace"), err


def session(o):
    paths = [Path(x).resolve() for x in o.audio]
    if len(set(paths)) != len(paths):
        die("同じ音源を複数回指定しています")
    if len({p.parent for p in paths})!=1 or len({p.stem for p in paths})!=len(paths):
        die("全話者を同じ収録フォルダに別々の名前で置いてください")
    d=o.work
    if o.cmd=="analyze":d.mkdir(exist_ok=True)
    if (d/"測定.json").exists():
        if sound.read(d/"測定.json").get("fps")!=FPS:die("旧版の作業先を保護しました。別の回で60コマの準備が必要です。外部処理済みなら枠を再使用する前に相談してください。")
        if sound.read(d/"測定.json")["素材"] != [[p.name,sound.digest(p)] for p in paths]:
            die("前回と素材か順序が違います。新しい回で始めてください")
    elif o.cmd != "analyze":
        die("先に analyze を実行してください")
    return paths,d


def whisper_kind():
    from importlib.util import find_spec
    for m in ("mlx_whisper", "faster_whisper"):
        if find_spec(m):
            return m


def display(t):
    minutes,tenths=divmod(round(t*10),600)
    return f"{minutes}:{tenths/10:04.1f}"


def history(d):
    if not assets.valid(d,'編集','編集履歴.json'):
        if (d/'編集履歴.json').exists() or (d/'選択.json').exists():
            die('編集履歴を確認できません。前の結果を保って停止しました。')
        return []
    entries=sound.read(d/'編集履歴.json')
    if not entries:die('編集履歴が空です。')
    return entries


