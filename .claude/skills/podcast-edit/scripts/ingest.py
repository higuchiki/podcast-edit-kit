"""別の場所にある収録の確認と、本人が選んだ素材だけの取り込み。"""
import hashlib
import math
import os
from pathlib import Path
import secrets
import shutil

import programs as p
import sound
import storage
from sound import stop

MEDIA=p.AUDIO | p.VIDEO


def show_for(name):
    shows=p.names()
    if not shows:stop(p.EMPTY)
    if not name and len(shows)==1:name=shows[0]
    if not name:p.ask()
    if p.normalized(name) not in shows:stop('番組名を確認してください。登録済み：'+'、'.join(shows))
    return next(q for q in p.SHOWS.iterdir() if p.normalized(q.name)==p.normalized(name) and not q.is_symlink())


def files(folder):
    if not folder.exists():return []
    if not folder.is_dir():stop(f'「{folder.name}」と同名のファイルがあり、フォルダを作れません。')
    return sorted(p.checked(x) for x in folder.iterdir()
                  if not x.name.startswith('.') and x.suffix.lower() in MEDIA and p.checked(x).is_file())


def prep_time(seconds):
    return ('編集準備の目安は重なりの確認で大きく変わります。別録り3人の4回だけの実績では、4分半の素材で約9〜13分、9分半で約23分でした。'
            '長い回の作業時間は素材の長さに比例しません。'
            '55分の素材では重なりの確認だけで約26〜29分でした。同室ではこの確認はありません。'
            '録り方やMacによって変わります。')


def space(paths,volume,extra=0):
    seconds=movie=video_bytes=count=0
    for src in paths:
        video=src.suffix.lower() in p.VIDEO
        _,fmt=sound.probe(src,'v' if video else 'a')
        try:duration=float(fmt['duration'])
        except (ValueError,KeyError,TypeError):duration=0
        if not math.isfinite(duration) or duration<=0:stop(f'「{src.name}」の長さを確認できません。')
        seconds=max(seconds,duration)
        if video:
            movie=max(movie,duration)
            video_bytes=max(video_bytes,src.stat().st_size)
        else:count+=1
    need=extra+storage.preparation(seconds,max(1,count),seconds if movie else 0,video_bytes)
    free=shutil.disk_usage(volume).free
    retained=extra+storage.retained_size(seconds,max(1,count),seconds if movie else 0)
    print(f'必要な空きの目安　作業中に一時的に約{math.ceil(need/1e8)/10:.1f} GB、終わった後に残るのは約{math.ceil(retained/1e8)/10:.1f} GBです。今の空きは{free//100000000/10:.1f} GBです。',flush=True)
    print(prep_time(seconds))
    if free<need:stop(f'空き容量が不足しています。あと{math.ceil((need-free)/1e6)} MB必要です。素材は変更していません。')
    return need


def stamp(path):
    s=p.checked(path).stat()
    return (str(path),s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)


def copy_all(todo,dest):
    # 収録が空でも作業中の素材を他の処理に渡さない。中断の印が残れば次回も止める。
    episode=dest.parent
    episode.mkdir(exist_ok=True)
    lock=episode/'.取り込み中'
    lock.mkdir()
    fresh=not dest.exists()
    owned=[]
    try:
        if not fresh:p.checked(dest)
        for src,target,identity in todo:
            if stamp(src)!=identity:stop('元の素材が変わりました。取り込みを中止します。')
            if fresh:target=lock/target.name
            with src.open('rb') as source, p.checked(target).open('xb') as out:
                created=os.fstat(out.fileno())
                owned.append((target,created))
                shutil.copyfileobj(source,out,1024*1024)
                out.flush()
                os.fsync(out.fileno())
            if sound.digest(src)!=sound.digest(target) or stamp(src)!=identity:
                stop(f'「{src.name}」の中身が一致しません。取り込みを中止します。')
        if fresh:
            if p.checked(dest).exists():stop('収録場所が変更されました。上書きしません。')
            lock.rename(dest)
            return
    except BaseException:
        if not fresh:
            for path,created in owned:
                if path.exists() and os.path.samestat(path.lstat(),created):
                    path.rename(lock/path.name)
        retire(lock)
        raise
    retire(lock)


def retire(lock):
    trash=p.checked(lock.parent/'_trash')
    trash.mkdir(exist_ok=True)
    lock.rename(trash/('取り込み-'+secrets.token_hex(8)))


def plan(o):
    show=show_for(o.show)
    base=p.home(show)
    if not o.episode:
        print(f'番組は「{show.name}」です。どの回に入れますか？')
        return
    p.name_ok(o.episode)
    if o.episode in ('収録','作業'):stop('回の名前を指定してください。')
    episode=p.checked(base/o.episode)
    dest=p.checked(episode/'収録')
    if (episode/'.取り込み中').exists():stop('この回には途中の取り込みがあります。素材を確認してください。')
    if files(episode):stop('この回の直下に素材があります。混在を避けるため、回の直下の素材をそのまま使ってください。')
    existing=files(dest)
    if not o.audio:stop('写す素材のファイルかフォルダの場所を指定してください。')
    paths=[p.checked(Path(v).expanduser()) for v in o.audio]
    if len(paths)==1 and paths[0].is_dir():
        folder=paths[0]
        if episode.is_relative_to(folder):stop('元のフォルダの中には回を作れません。')
        paths=files(folder)
    if not paths:stop('指定先の直下に音声・録画がありません。素材のある場所を確認してください。')
    if len({x.parent for x in paths})!=1:stop('別の回の混入を防ぐため、同じ場所の素材を選んでください。')
    if len({p.normalized(x.name).casefold() for x in paths})!=len(paths):stop('同じ名前の素材が複数あります。')
    for name in p.names():
        root=p.home(p.SHOWS/name)
        if paths[0].is_relative_to(root) and paths[0].parent!=dest:
            stop('登録済みの番組・回からは取り込めません。その回の素材を直接指定してください。')
    if episode.is_relative_to(paths[0].parent):stop('元のフォルダ内には書き込みません。')
    if any(v.is_relative_to(episode) and v.parent!=dest for v in paths):
        stop('この回の中の別の場所からは取り込めません。')
    todo=[]
    print(f'番組「{show.name}」　入れる先　{p.location(dest)}')
    for x in paths:
        if not x.is_file() or x.suffix.lower() not in MEDIA or any(ord(c)<32 for c in x.name):
            stop(f'「{x.name}」を音声・録画として確認できません。')
        target=p.checked(dest/x.name)
        identity=stamp(x)
        done=target.exists()
        if done and (not target.is_file() or target.stat().st_size!=identity[3] or sound.digest(target)!=sound.digest(x)):
            stop(f'「{x.name}」と同名で中身が違うため、上書きせず停止しました。')
        print('済み' if done else '写す',x.name,f'{identity[3]:,} バイト')
        if not done:todo.append((x,target,identity))
    if not todo:
        print('取り込み済みです。写し直しません。')
        return
    if (episode/'作業').exists():stop('すでに「作業」があります。素材を追加せず停止しました。')
    if sum(x.suffix.lower() in p.VIDEO for x in existing+[v[0] for v in todo])>1:
        stop('録画が複数あります。同じ回の録画を1本だけ選んでください。')
    volume=dest if dest.exists() else episode if episode.exists() else base
    space(existing+[x for x,_,_ in todo],volume,sum(i[3] for _,_,i in todo))
    token=hashlib.sha256(repr((str(dest),[stamp(x) for x in paths],[stamp(x) for x in existing])).encode()).hexdigest()[:24]
    if not o.confirm_copy:
        print('元の素材を残して、この内容で写してよいですか？')
        print('内部用　確認番号',token)
        return
    if o.confirm_copy!=token:stop('確認した素材や入れる先が変わりました。写す前にもう一度確認してください。')
    copy_all(todo,dest)
    print(f'取り込み済みです。{len(todo)}本を写し、元の素材と中身が一致しました。')


def run(o):
    try:plan(o)
    except OSError as e:stop(f'取り込みを完了できませんでした。保存先と空きを確認してください（エラー番号 {e.errno}）。')
