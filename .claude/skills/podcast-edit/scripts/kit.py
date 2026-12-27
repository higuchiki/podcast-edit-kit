#!/usr/bin/env python3
"""ポッドキャスト編集キット。標準ライブラリと ffmpeg だけで動く（文字起こしのみ追加ソフトが要る）。"""
import math, argparse, csv, json, re, shutil, subprocess, sys
from pathlib import Path

sys.dont_write_bytecode = True
import io,contextlib,programs,ingest,assets,sound,storage,sync
from session_core import die,session,display,history,whisper_kind
def missing(o):
    die('この機能は未導入です。追加しますか？')
has_cut=Path(__file__).with_name('cut_engine.py').is_file()
has_quality=Path(__file__).with_name('quality.py').is_file()
if has_cut:
    import guide,reading,review,roundtrip,model_cache,cut_engine
    from cut_engine import transcribe,receive,restore_judgment
    confirmation=guide.Confirmation
else:
    transcribe=receive=restore_judgment=missing
    confirmation=()
def status(o):
    if programs.mode(o.profile)==programs.QUALITY:
        import quality
        return quality.status(o)
    return guide.status(o)

ROOT = Path(__file__).resolve().parents[4]
FPS = sound.FPS


def check(o):
    import resolve_scan
    print("圧縮DRPの補修",resolve_scan.backend()[0])
    print("Python", sys.version.split()[0])
    for t in ("ffmpeg", "ffprobe"):
        print(t, "あり" if shutil.which(t) else "なし")
    if has_cut and (not o.show or programs.mode(programs.profile(ingest.show_for(o.show)))!=programs.QUALITY):
        print(model_cache.status(whisper_kind()))
    import platform
    print('環境',platform.machine(),'Homebrew', 'あり' if shutil.which('brew') else 'なし')


def next_step(o):
    """編集準備の進め方を、指定した回の保存済み記録だけから復元する。"""
    import shlex
    if has_cut:import overlap
    def show(*args):
        print(shlex.join(['python3','-B','.claude/skills/podcast-edit/scripts/kit.py',*map(str,args)]))
    if not o.audio:return show('inspect')
    programs.bind(o)
    folder=programs.location(o.folder)
    d=o.work
    quality=programs.mode(o.profile)==programs.QUALITY
    if not quality and not programs.approved(o):return show('question',folder)
    media=ingest.files(o.folder)
    videos=[f for f in media if f.suffix.lower() in programs.VIDEO]
    measured=sound.read(d/'測定.json') if (d/'測定.json').is_file() else None
    paths=([o.folder/n for n,_ in measured['素材']] if measured else
           [f for f in media if f.suffix.lower() in programs.AUDIO])
    if not paths or any(f not in media for f in paths):return show('inspect',folder)
    audio=[programs.location(f) for f in paths]
    need_video=not measured or (measured.get('同期') or {}).get('video_digest') or (d/'映像のみ.mp4').exists()
    if need_video and len(videos)>1:
        print('録画が複数あります。使用した録画を本人に確認してください。')
        return show('inspect',folder)
    zoom=['--zoom',programs.location(videos[0])] if need_video and videos else []
    if not measured:return show('analyze',*audio,*zoom)
    if quality:
        if (d/'配置.json').exists():return show('status',folder)
        if o.profile.get('Auphonic'):
            import auphonic
            key=auphonic.audio_key(d,programs.room(o.profile),o.config[programs.DENOISE])
            if not auphonic.cached(d,key,len(paths)):return show('cloud-check',*audio)
        return show('export',*audio,*zoom)
    if not (d/'文字起こし.json').exists():
        return show('cloud-check' if o.profile.get('Auphonic') else 'transcribe',*audio)
    progress=reading.load(d)
    if not reading.complete(progress) or progress['字幕版']!=reading.version(d) or set(progress.get('残す行',{}))!=set(review.requests(o.show_dir,sound.read(d/'文字起こし.json'))[1]):
        return show('review',folder)
    if reading.failures.pending(progress,sound.read(d/'判断.json')) is not None:return show('review',folder,'--failure')
    if (d/'編集履歴.json').exists():
        last=history(d)[-1]
        if last.get(reading.STATE)==progress and last.get('判断')==sound.read(d/'判断.json'):
            if o.profile.get('場所')=='別々' and len(paths)>1:
                state=overlap.cached(d)
                if 'moves' not in state:return show('overlap',folder)
                if '## かぶりほどき' not in (d/'一覧.md').read_text():return show('export',*audio,*zoom)
            return show('status',folder)
    return show('export',*audio,*zoom)


def inspect_inputs(o):
    if o.episode or o.confirm_copy:
        return ingest.run(o)
    names=programs.names()
    if not names:
        print(programs.EMPTY)
        return
    show=ingest.show_for(o.show) if o.show else None
    if not o.audio:
        if show:print('番組',show.name)
        else:programs.inventory()
        print('どの回ですか？' if show or len(names)==1 else 'どの番組のどの回ですか？')
        return
    path=programs.checked(Path(o.audio[0]).expanduser())
    if not any(path.is_relative_to(programs.home(programs.SHOWS/n)) for n in names):
        return ingest.run(o)
    programs.bind(o)
    if show and not show.samefile(o.show_dir):die('指定された番組と素材の番組が違います。')
    print('作業先',programs.location(o.work))
    for base in [o.folder,o.work]:
        if not base.is_dir():continue
        for f in sorted(base.iterdir()):
            if not f.is_symlink() and f.is_file() and f.suffix.lower() in ('.vtt','.srt','.drp','.otio','.fcpxml','.md','.mp3','.wav','.json'):
                if base==o.folder and f.suffix.lower() in programs.AUDIO:continue
                print('ファイル',programs.location(f))
    media=[]
    for path in sorted(o.folder.iterdir()):
        ext=path.suffix.lower()
        if ext not in programs.AUDIO | programs.VIDEO:continue
        programs.checked(path)
        if not path.is_file():continue
        media.append(path)
        video=ext in programs.VIDEO
        _,fmt=sound.probe(path,'v' if video else 'a')
        print("録画" if video else "音源",programs.location(path),display(float(fmt["duration"])))
    if media and not (o.work/'測定.json').exists():ingest.space(media,o.folder)


def analyze(o):
    paths,d = session(o)
    zoom=Path(o.zoom).resolve() if o.zoom else None
    if not (d/'測定.json').exists():ingest.space(paths+([zoom] if zoom else []),d)
    model=sync.plan(paths,zoom,o.aligned)
    if model and programs.mode(o.profile)==programs.CUT:
        for track in model['tracks']:track['gain']=0.
    seconds=model["frames"]/FPS if model else max(float(sound.probe(p)[1]["duration"]) for p in paths)
    if not (d/'測定.json').exists():
        need=storage.preparation(seconds,len(paths),seconds if zoom else 0,zoom.stat().st_size if zoom else 0,
                                 bool(model and not model['unchanged']))
        if shutil.disk_usage(d).free<need:
            die(f'準備には合計{need/1e9:.1f} GBが目安です。あと{math.ceil((need-shutil.disk_usage(d).free)/1e6)} MBの空きが必要です。原本と前の結果は残っています。')
    storage.check_space(seconds,len(paths),shutil.disk_usage(d).free,phase="解析",
                        aligned=bool(model and not model["unchanged"]))
    if (d/"測定.json").exists() and sound.read(d/"測定.json").get("同期")!=model:
        die("前回と同期位置が変わります。字幕や選択を守るため、新しい回で開始してください")
    with storage.stage(d,"解析") as target:
        aligned=sync.materialize(paths,target.parent/"同期用",model)
        sound.prepare(aligned,target,True,paths,model,o.profile.get("Auphonic"),programs.mode(o.profile)==programs.QUALITY)
        if model:
            message=sync.summary(paths,model)
            if o.profile.get("Auphonic"):message=message.replace("全員.wav","全員.flac")
            (target/"同期結果.md").write_text(message,encoding="utf8")
    if model:
        print(message)


def export(o):
    # 成功時に内部ログを混ぜず、公開が完了してから案内を返す。
    log=io.StringIO()
    try:
        with contextlib.redirect_stdout(log):
            message=write_export(o)
    except confirmation as question:
        print(question)
        raise SystemExit(2)
    except BaseException:
        print(log.getvalue(),end="",file=sys.stderr)
        raise
    if getattr(o,'custom_tip',None):
        programs.custom_notice(o.show_dir,'初回編集',record=True)
    print(message)


def write_export(o):
    paths,d = session(o)
    if (d/'区間.json').exists() and not (d/'配置.json').exists():die('旧版の30コマの作業先です。番号と補修位置を守るため上書きしません。新しい回で準備してください。')
    o.history=history(d)
    for entry in o.history:
        entry.setdefault('今回だけ',{})
        entry.setdefault('判断条件',{})
    if o.cmd=='undo' and len(o.history)>=2:
        o.overrides=dict(o.history[-2]['今回だけ'])
        o.config=programs.settings(o.show_dir,saved=o.overrides)
    c=dict(o.config)
    if programs.mode(o.profile)==programs.CUT:
        c.update(_raw=True,ノイズ軽減=False,話者音量揃え=False,音圧調整=False)
    if o.profile.get('Auphonic'):
        c['_cloud']=programs.room(o.profile)
    zoom=Path(o.zoom).resolve() if o.zoom else None
    model=sound.read(d/"測定.json").get("同期")
    if model:
        if model["video_digest"]:
            if not zoom or not zoom.is_file() or sound.digest(zoom)!=model["video_digest"]:
                die("同期に使った同じZoom録画を指定してください")
            c["映像の開始秒"]=0
        elif zoom:
            die("録画を使う場合は録画付きで最初から解析してください")

    if zoom:
        if c["映像の開始秒"] is None:
            die("録画のずれを設定してください")
    if programs.mode(o.profile)==programs.QUALITY:
        from quality import quality_export
        return quality_export(o,paths,d,c,zoom)
    return cut_engine.finish(o,paths,d,c,zoom)
p = argparse.ArgumentParser()
s = p.add_subparsers(dest="cmd", required=True)
q=s.add_parser("check")
q.add_argument("--show")
q.set_defaults(f=check)
q=s.add_parser("next")
q.add_argument("audio",nargs="*")
q.set_defaults(f=next_step)
q=s.add_parser("inspect")
q.add_argument("--show")
q.add_argument("--episode")
q.add_argument("--confirm-copy")
q.add_argument("audio",nargs="*")
q.set_defaults(f=inspect_inputs)
for name,fn in [('question',programs.question),('review',receive)]:
    q=s.add_parser(name)
    q.add_argument('audio',nargs='*')
    q.add_argument('--once')
    q.add_argument('--clear-once',action='store_true')
    if name=='review':
        q.add_argument('--file')
        q.add_argument('--submit')
        q.add_argument('--add',action='store_true')
        q.add_argument('--notice',action='append',default=[])
        q.add_argument('--retakes',action='append',default=[])
        q.add_argument('--failure',action='store_true')
        q.add_argument('--head',choices=['候補','なし'])
        q.add_argument('--carry',default='')
    q.set_defaults(f=fn)
q=s.add_parser("settings")
q.add_argument("audio",nargs="*")
q.add_argument("--show")
q.add_argument("--once")
q.set_defaults(f=programs.show_settings)
q=s.add_parser("add-show")
q.add_argument("name")
q.set_defaults(f=lambda o:programs.add(o.name))
q=s.add_parser("consent")
q.add_argument("audio",nargs="+")
q.add_argument("--answer",required=True)
q.set_defaults(f=programs.consent)
q=s.add_parser("restore-judgment")
q.add_argument("audio",nargs="+")
q.set_defaults(f=restore_judgment)
q=s.add_parser('repair-import')
q.add_argument('audio',nargs='+')
q.add_argument('--from',dest='src',required=True)
q.set_defaults(f=roundtrip.run if has_cut else missing)
q=s.add_parser("status")
q.add_argument("--zoom")
q.add_argument("audio",nargs="*")
group=q.add_mutually_exclusive_group()
group.add_argument('--delivery',action='store_true')
group.add_argument('--manual-delivery',action='store_true')
group.add_argument('--free-version',action='store_true')
group.add_argument("--kind",default="cut")
group.add_argument("--cut",type=int)
group.add_argument("--noise",type=int)
group.add_argument("--repair",type=int)
q.add_argument("--all",action="store_true")
q.set_defaults(f=status)
for n, f in (("undo",export),("analyze", analyze), ("transcribe", transcribe), ("export", export)):
    q = s.add_parser(n); q.add_argument("audio",nargs="*"); q.set_defaults(f=f)
    if n=="transcribe":q.add_argument("--once")
    if n == "analyze":
        q.add_argument("--aligned",action="store_true")
        q.add_argument("--zoom")
    if n in ("export","undo"):
        q.add_argument("--zoom")
        q.set_defaults(shorten=None,cut=[],confirm_overlap=[],lower=[],cut_noise=[],reset_noise=[],restore=[],recut=[])
    if n=="export":
        overrides=q.add_mutually_exclusive_group()
        overrides.add_argument('--once')
        overrides.add_argument('--clear-once',action='store_true')
        publication_choice=q.add_mutually_exclusive_group()
        publication_choice.add_argument('--resolve-notice',nargs=2)
        publication_choice.add_argument('--use-take',nargs=2)
        q.add_argument('--keep-failures',action='store_true')
        q.add_argument('--reviewed')
        q.add_argument("--shorten",type=float)
        q.add_argument('--at',nargs=4,metavar=('操作','基準','開始','終了'))
        q.add_argument('--speaker')
        q.add_argument('--accept-time')
        fix=q.add_mutually_exclusive_group()
        fix.add_argument("--repair",nargs=4,metavar=("時計","話者","開始","終了"))
        fix.add_argument("--reset-repair",type=int)
        for flag in ("--cut","--confirm-overlap","--lower","--cut-noise","--reset-noise","--restore","--recut"):
            q.add_argument(flag,nargs="+",type=int,default=[])
    if n == "transcribe":
        q.add_argument("--from", dest="src")
        q.add_argument("--redo", action="store_true")
        q.add_argument("--allow-model-download",action="store_true")
def cloud(o):
    import auphonic
    paths,d=session(o)
    auphonic.handle(o,paths,d)


for name in ('cloud-check','cloud-send','cloud-resume','cloud-local'):
    q=s.add_parser(name)
    q.add_argument('audio',nargs='+')
    if name in ('cloud-send','cloud-local'):q.add_argument('--answer',required=True)
    q.set_defaults(f=cloud)
q=s.add_parser('overlap')
q.add_argument('audio',nargs='+')
q.add_argument('--file')
q.add_argument('--submit')
def overlap_review(o):
    import overlap
    overlap.run(o)
q.set_defaults(f=overlap_review)
o = p.parse_args()
if o.cmd in ('review','overlap') and bool(o.submit)!=bool(o.file):
    die('受付番号と提出ファイルを一緒に指定してください。')
if o.cmd.startswith("cloud-") or o.cmd in ("overlap","repair-import","question","consent","restore-judgment","review","status","analyze","transcribe","export","undo"):
    programs.bind(o)
    mode=programs.mode(o.profile)
    if (mode!=programs.QUALITY and not has_cut) or (mode!=programs.CUT and not has_quality):missing(o)
    if mode==programs.CUT and o.cmd.startswith('cloud-'):die('カットだけの回は外部送信を使いません。')
    if mode==programs.QUALITY:
        if getattr(o,'resolve_notice',None) or getattr(o,'use_take',None):die('カット編集を追加しますか？')
        if o.cmd=='analyze':programs.remember(o)
        elif o.cmd not in ('status','export') and not o.cmd.startswith('cloud-'):die('音質だけの回です。カット編集を追加しますか？')
        elif not programs.approved(o):die('先に頭合わせを行ってください。')
    elif o.cmd not in ("question","consent") and not programs.approved(o):
        die("この回の出演者全員の了解が未記録です。本人に確認してください。")
o.f(o)
