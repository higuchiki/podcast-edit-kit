"""今回の生成物を専用領域で完成させてから同じボリューム上で公開する。"""
from pathlib import Path
import math
import os
import shutil
import tempfile
from contextlib import contextmanager
from sound import read, save, stop, digest


def estimate(seconds,count,video_seconds=0,video_bytes=0,*,phase="初回",aligned=True,
             packed=None,masters=True,changed=None,edited=None,mix=True,full_copies=0,repair=False,denoise=True,balance=True):
    # 旧完成品は既に空き容量から引かれている。差し戻しは同一ボリュームの
    # ハードリンク。旧版を解放する前提にはせず、新旧のうち追加分だけを積む。
    samples=48000*seconds
    sync_bytes=4*count*samples if aligned else 0
    if phase=="解析":
        peak=sync_bytes+8*samples
    elif phase=="字幕":
        # 発話断片は48kHz 24bit、認識用は16kHz 16bit。持込字幕は両方不要。
        peak=sync_bytes+(count*seconds if packed is None else packed)*176000
    else:
        # 映像は可変圧縮。元の3倍と毎秒1MBの大きい方を目安にする。
        video=max(3*video_bytes,1000000*video_seconds)
        retained=work=0
        if masters:
            retained=3*count*samples
            work=sync_bytes+retained+samples*(16+count*(3+3*denoise+4*balance+4))
            if balance:work+=1200*seconds*count
        # 固定処理用の一時領域は編集音声を切り出す前に閉じる。
        duration=seconds if edited is None else edited
        tracks=count if changed is None else changed
        splice=duration*(48000*3*tracks+(48000*14+16000)*mix)
        peak=video+max(work,retained+splice+3*samples*full_copies+(sync_bytes if repair else 0))
    # WAVヘッダ、字幕・表・履歴、ファイルシステムの差の余裕。
    return math.ceil(peak*1.10)+64000000


def retained_size(seconds,count,video_seconds=0):
    # 話者別3組の24bit音声、全体音声と試聴用。映像の平均は3人55分の使用量から概算。
    return seconds*(48000*(9*count+14)+16000)+video_seconds*230000


def preparation(seconds,count,video_seconds=0,video_bytes=0,aligned=True):
    # 残る音声の実サイズ上限と、作成中のピークは重複して足さない。
    retained=retained_size(seconds,count,video_seconds)
    peak=max(estimate(seconds,count,phase='解析',aligned=aligned),
             estimate(seconds,count,phase='字幕',aligned=aligned)+seconds*384000,
             estimate(seconds,count,video_seconds,video_bytes,aligned=aligned)+seconds*384000)
    return math.ceil(max(peak,retained*1.1)/1e8)*100000000


def check_space(seconds,count,free,video_seconds=0,video_bytes=0,**options):
    needed=estimate(seconds,count,video_seconds,video_bytes,**options)
    label=options.get("phase","初回")
    amount=math.ceil(needed/1e8)/10
    if free<needed:
        stop(f"{label}の空き容量が不足しています。あと{math.ceil((needed-free)/1e6)} MB必要です（必要な空き目安{amount:.1f} GB）。原本と前の結果を残して停止しました。")

    return needed


@contextmanager
def stage(dest, phase, expected=None):
    # ユーザーの作業先全体は掃除しない。今回作った専用ディレクトリだけが対象。
    with tempfile.TemporaryDirectory(prefix=".podcast-",dir=dest) as folder:
        tmp=Path(folder)
        generated=tmp/"出力"
        generated.mkdir()
        yield generated
        publish(generated,dest,phase,expected)


def publish(src,dest,phase,expected=None):
    index=f".生成記録-{phase}.json"
    old=read(dest/index) if (dest/index).exists() else {}
    old.update(expected or {})
    files=sorted(src.iterdir())
    if any(not p.is_file() or p.is_symlink() for p in files):
        stop("出力先の形式を確認してください")
    # 一覧などに手で加えた変更を、再生成で失わない。
    for p in files:
        existing=dest/p.name
        if existing.exists() and (not existing.is_file() or old.get(p.name)!=digest(existing)):
            stop(f"{p.name} に別の内容があります。上書きせず停止しました。")
    save(src/index,{**old,**{p.name:digest(p) for p in files}})
    files.append(src/index)
    rollback=src.parent/"差し戻し"
    rollback.mkdir()
    done=[]
    try:
        for p in files:
            target=dest/p.name
            if target.exists():
                # 元の内容を保ったまま、今回限りの復旧用リンクを作る。
                os.link(target,rollback/p.name)
            os.replace(p,target)
            done.append(p)
    except BaseException:
        for p in reversed(done):
            prior=rollback/p.name
            if prior.exists():
                os.replace(prior,dest/p.name)
            else:
                os.replace(dest/p.name,p)
        raise
