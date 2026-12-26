#!/usr/bin/env python3
"""ポッドキャスト編集キット。標準ライブラリと ffmpeg だけで動く（文字起こしのみ追加ソフトが要る）。"""
import math, argparse, csv, json, re, shutil, subprocess, sys
from pathlib import Path

sys.dont_write_bytecode = True
import io, contextlib, guide, programs
import assets, review, speech, sound, choices, storage, sync
from timeline import export_timeline

ROOT = Path(__file__).resolve().parents[4]
FPS = 30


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


def check(_):
    print("Python", sys.version.split()[0])
    for t in ("ffmpeg", "ffprobe"):
        print(t, "あり" if shutil.which(t) else "なし")
    print("文字起こし", whisper_kind() or "なし（字幕ファイルの読み込みは可）")


def inspect_inputs(o):
    if not o.audio:
        if not programs.names():
            print(programs.EMPTY)
            return
        programs.inventory()
        print('どの番組のどの回ですか？')
        return
    programs.bind(o)
    print('作業先',o.work.relative_to(ROOT))
    for path in sorted(o.folder.iterdir()):
        ext=path.suffix.lower()
        if ext not in programs.AUDIO | programs.VIDEO:continue
        programs.safe(path)
        if not path.is_file():continue
        video=ext in programs.VIDEO
        _,fmt=sound.probe(path,'v' if video else 'a')
        print("録画" if video else "音源",path.relative_to(ROOT),display(float(fmt["duration"])))


def analyze(o):
    paths,d = session(o)
    zoom=Path(o.zoom).resolve() if o.zoom else None
    model=sync.plan(paths,zoom,o.aligned)
    seconds=model["frames"]/FPS if model else max(float(sound.probe(p)[1]["duration"]) for p in paths)
    storage.check_space(seconds,len(paths),shutil.disk_usage(d).free,phase="解析",
                        aligned=bool(model and not model["unchanged"]))
    if (d/"測定.json").exists() and sound.read(d/"測定.json").get("同期")!=model:
        die("前回と同期位置が変わります。字幕や選択を守るため、新しい回で開始してください")
    with storage.stage(d,"解析") as target:
        aligned=sync.materialize(paths,target.parent/"同期用",model)
        sound.prepare(aligned,target,True,paths,model)
        if model:
            message=sync.summary(paths,model)
            (target/"同期結果.md").write_text(message,encoding="utf8")
    if model:
        print(message)


def sec(t):
    p = t.replace(",", ".").split(":")
    return sum(float(x) * 60 ** i for i, x in enumerate(reversed(p)))


def line_counts(d):
    def numbers(name):
        with (d/name).open(encoding="utf8",newline="") as file:
            return [int(row["行"]) for row in csv.DictReader(file,delimiter="\t")]
    all_rows=numbers("文字起こし.tsv")
    visible=numbers("判断用.tsv")
    print(f"本文{len(all_rows)}行、判断用{len(visible)}行、除外{len(all_rows)-len(visible)}行（見出しを除く）")
    for i in range(0,len(visible),100):
        part=visible[i:i+100]
        print(f"判断用の第{i//100+1}区間　行番号{part[0]}〜{part[-1]}（欠番を除く{len(part)}行）")


def transcribe(o):
    paths,d = session(o)
    if (d / "文字起こし.json").exists() and (d / "文字起こし.tsv").exists() and not o.redo:
        line_counts(d)
        print(f"文字起こしは作成済み。次の手順へ進む → {d / '文字起こし.tsv'}（作り直すときだけ --redo）"); return
    m=sound.read(d/"測定.json")
    packed=0 if o.src else sum((b-a)/FPS for track in m["話者活動"] for a,b in speech.padded(track,m["長さ"]))
    storage.check_space(m["長さ"],len(paths),shutil.disk_usage(d).free,phase="字幕",packed=packed,
                        aligned=bool(not o.src and m["同期"] and not m["同期"]["unchanged"]))
    with storage.stage(d,"字幕") as target:
        write_transcript(o,d,target,paths)
    line_counts(d)
    print(f"文字起こし → {d / '文字起こし.tsv'}")


def write_transcript(o,d,target,paths):
    m=sound.read(d/"測定.json")
    counts={"空または長さ0":0,"端を補正":0,"反復範囲":0,"反復行":0,"漏れ重複":0,"認識秒":[]}
    segs = []
    if o.src:
        for b in re.split(r"\n\s*\n", Path(o.src).read_text(encoding="utf-8-sig").replace("\r", "")):
            match = re.search(r"([\d:.,]+)\s*-->\s*([\d:.,]+)[^\n]*\n(.+)", b, re.S)
            if match:
                segs.append({"start": sec(match[1]), "end": sec(match[2]), "text": re.sub(r"<[^>]+>|\n", "", match[3]).strip(), "words": []})
        segs=speech.clean(segs,m["長さ"],counts)
        for seg in segs:
            seg["speaker"]=sound.speakers(seg,m["発声窓"])
        segs=speech.repeats(segs,counts)
    else:
        prompt="えー、あの、えっと。"+"、".join(o.config["固有名詞"])
        segs=speech.individual(paths,m,target.parent,whisper_kind(),prompt,counts)
    if not segs:die("有効な字幕がありません。音声と字幕を確認してください")
    sound.save(target/"認識集計.json",counts)
    for g in segs:g["注意"]="反復・要試聴" if g.get("unclear") else review.flag(g["text"])
    sound.save(target/"文字起こし.json",segs)
    for name,filtered in [("文字起こし.tsv",False),("判断用.tsv",True)]:
        with (target/name).open("w",encoding="utf8",newline="") as f:
            w=csv.writer(f,delimiter="\t")
            w.writerow(["行","切る前の時刻","話者（推定）","本文","注意"])
            for i,g in enumerate(segs):
                if filtered and g["注意"]:continue
                w.writerow([i,display(g["start"]),g["speaker"],g["text"],g["注意"]])
    print(f"{len(segs)}行")


def pos(s, sub, tail):
    """本文と時刻に使う語列の両方で一意な引用だけを受け付ける。"""
    field='終了文字' if tail else '開始文字'
    if not isinstance(sub,str) or not sub.strip():raise ValueError(field+'が空です')
    ws = s["words"] or [[s["text"], s["start"], s["end"]]]
    full = "".join(w[0] for w in ws)
    for text in (s['text'],full):
        i=text.find(sub)
        if i<0:raise ValueError(field+'を本文と語の時刻に対応付けられません')
        if text.find(sub,i+1)>=0:
            raise ValueError(field+'が行内に複数回あります。前後を含め、一度だけ現れる長い引用に直してください')
    c = i + len(sub) - 1 if tail else i
    n = 0
    for w, st, en in ws:
        if c < n + len(w):
            if len(ws)==1:return st+(en-st)*((c-n+tail)/len(w)),i
            return (en if tail else st),i
        n+=len(w)


def display(t):
    minutes,tenths=divmod(round(t*10),600)
    return f"{minutes}:{tenths/10:04.1f}"


def tc(t):
    f = round(t * FPS)
    return f"{f // FPS // 3600:02d}:{f // FPS // 60 % 60:02d}:{f // FPS % 60:02d}:{f % FPS:02d}"


def export(o):
    # 成功時に内部ログを混ぜず、公開が完了してから案内を返す。
    log=io.StringIO()
    try:
        with contextlib.redirect_stdout(log):
            message=write_export(o)
    except guide.Confirmation as question:
        print(question)
        raise SystemExit(2)
    except BaseException:
        print(log.getvalue(),end="",file=sys.stderr)
        raise
    print(message)


def history(d):
    if not assets.valid(d,'編集','編集履歴.json'):
        if (d/'編集履歴.json').exists() or (d/'選択.json').exists():
            die('編集履歴を確認できません。前の結果を保って停止しました。')
        return []
    entries=sound.read(d/'編集履歴.json')
    if not entries:die('編集履歴が空です。')
    return entries


def restore_judgment(o):
    d=o.work
    entries=history(d)
    if not entries:die('復元できる書き出し履歴がありません。')
    target=d/'判断.json'
    expected={}
    if target.exists():
        key=sound.digest(target)
        expected[target.name]=key
        trash=d/'_trash'
        trash.mkdir(exist_ok=True)
        copy=trash/f'判断-{key}.json'
        if not copy.exists():
            with copy.open('xb') as f:f.write(target.read_bytes())
        if sound.digest(copy)!=key:die('変更分の保管を確認できないため停止しました。')
    with storage.stage(d,'編集',expected) as stage:
        sound.save(stage/target.name,entries[-1]['判断'])
    print(f"直前の書き出し時の判断{len(entries[-1]['判断'])}件に戻しました。選択と書き出し結果は変えていません。")


def write_export(o):
    paths,d = session(o)
    o.history=history(d)
    for entry in o.history:
        entry.setdefault('今回だけ',{})
        entry.setdefault('判断条件',{})
    if o.cmd=='undo' and len(o.history)>=2:
        o.overrides=dict(o.history[-2]['今回だけ'])
        o.config=programs.settings(o.folder.parent.parent,saved=o.overrides)
    c=dict(o.config)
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
    if (d/"編集履歴.json").exists() != (d/"選択.json").exists():die("編集履歴か選択が見つかりません。上書きせず停止します")
    if (d/"選択.json").exists() and not assets.valid(d,"編集","選択.json"):
        die("選択が手で変更されています。前の結果を保って停止しました")
    jp=d/"判断.json"
    recovery="直前の書き出し時の判断へ戻すには「判断を復元して」と頼んでください。"
    if not jp.is_file() and o.history:die('判断.json がありません。'+recovery)
    if not jp.is_file():die("判断.json がありません。候補なしは [] と書いてください")
    o.snapshot=sound.read(d/"選択.json") if (d/"選択.json").exists() else None
    o.before=o.snapshot
    try:o.judgment=json.loads(jp.read_text(encoding='utf8'))
    except ValueError:die('判断.json を読めません。'+(recovery if o.history else ''))
    prior=o.history[-1]['判断'] if o.history else []
    def canonical(data):return json.dumps(data,sort_keys=True,ensure_ascii=False)
    if not isinstance(o.judgment,list) or canonical(o.judgment[:len(prior)])!=canonical(prior):
        die("既存の判断は変更せず、新しい候補を末尾に追加してください。"+(recovery if o.history else ''))
    expected={}
    if o.cmd=="undo":
        if len(o.history)<2:die("戻せる変更がありません")
        if o.judgment!=o.history[-1]["判断"]:die("未反映の判断があります。先に書き出してから戻してください")
        o.history.pop()
        o.judgment=o.history[-1]["判断"]
        o.snapshot=o.history[-1]["選択"]
        expected={"判断.json":sound.digest(jp)}
    o.baseline=o.history[-1]['判断条件'] if o.history else {}
    if getattr(o,'reviewed',None) is not None:
        now=programs.conditions(o)
        if o.reviewed!=programs.token(o,now):die("判断条件が変わりました。現在の条件で読み直してください")
        if o.before is not None and any(x.get('判定')!='候補' for x in o.judgment[len(prior):]):
            die("読み直しで追加する範囲は候補だけにしてください")
        o.reread=now!=o.baseline
        o.baseline=now
    elif o.before is None:
        o.baseline=programs.conditions(o)
    with storage.stage(d,"編集",expected) as stage:
        if expected:sound.save(stage/"判断.json",o.judgment)
        summary=render(o,paths,d,stage,c,zoom)
    return summary


def render(o,paths,source,d,c,zoom):
    for n in ("測定.json", "文字起こし.json"):
        if not (source / n).exists():
            die(f"{n} がない。先に analyze と transcribe を実行する")
    m = json.loads((source / "測定.json").read_text(encoding="utf-8"))
    segs = json.loads((source / "文字起こし.json").read_text(encoding="utf-8"))
    m["雑音"],suspect=speech.protect(m["雑音"],segs)
    sound.save(d/"言葉かもしれない.json",suspect)
    dur, rows, bad = m["長さ"], [], []
    for x in o.judgment:
        try:
            i, j = int(x["開始行"]), int(x["終了行"])
            if i>j:raise ValueError("開始行と終了行が逆順です")
            if not 0 <= i <= j < len(segs):
                raise ValueError("行番号が範囲外")
            p = pos(segs[i], x["開始文字"], False)
            q = pos(segs[j], x["終了文字"], True)
            if (i==j and (q[1]<p[1] or segs[i]['text'].index(x['終了文字'])<segs[i]['text'].index(x['開始文字']))) or q[0]<=p[0]:
                raise ValueError("開始と終了が逆順か、範囲の長さがありません。引用を直してください")
            if x["判定"] not in ("切る","候補") or x["種類"] not in ("言い直し","口頭の指示","中断","段取り","頭","尻","終わり","フィラー","本人指定","足踏み","言葉待ち","脱線"):
                raise ValueError("種類または判定が不正")
            if x["種類"] in ("終わり","尻"):
                last=x.get("最終挨拶行")
                if (type(last) is not int or not 0<=last<i or segs[last].get("注意")
                        or segs[last]["end"]>p[0] or not any(not g.get("注意") for g in segs[i:j+1])):
                    print("最後の挨拶より後の会話を確認できないため、終わりの候補を除外しました")
                    continue
            verdict=x["判定"]
            if verdict=="切る" and x["種類"] in ("頭","尻","終わり"):
                print("番号指定を反映する前の判定：",x["種類"],"は保護のため切る指定を候補に変更。番号で依頼された時だけ切ります")
                verdict="候補"
            if verdict=="切る" and (float(x.get("確かさ",0))<.8 or x["種類"] in ("フィラー","足踏み","言葉待ち","脱線")):
                raise ValueError("確かさ不足または候補専用の種類です。候補に変更してください")
            rows.append([p[0],q[0],x["種類"],verdict,x.get("理由","")])
        except (KeyError, ValueError, TypeError) as e:
            bad.append((x, e))
    if bad:
        for x,e in bad:
            print("写せなかった候補:",e,json.dumps(x,ensure_ascii=False))
        die("判断を直してください。今回の書き出しは中止")
    # 切り口を、すぐ近くの無音の中へ寄せる（語の時刻のずれを吸収）
    for r in rows:
        if r[2] in ("本人指定","尻","終わり"):
            continue
        for s, t in m["無音"]:
            if s <= r[1] <= t or (r[1] < s <= r[1]+.6 and not any(g["start"] < s and g["end"] > r[1] for g in segs)):
                r[1] = max(s, t - (0.5 if r[2] == "頭" else 0.15)); break
        if r[2] == "頭":
            r[0] = 0.0
    half = c["詰めた後に残す秒"] / 2
    pauses={}
    for kind,ranges in [("無音",m["無音"]),("発話の間",m["発話の間"])]:
        for s,t in ranges:
            if t-s<max(c["無音_候補秒"],2*half+.1):continue
            if kind=="発話の間" and any(r[2]=="無音" and r[0]<t and s<r[1] for r in rows):continue
            a,b=s+half,t-(max(.5,half) if s==0 else half)
            if b<=a:continue
            pauses[(a,b)]=t-s
            auto=kind=="無音" and t-s>=c["無音_切る秒"]
            rows.append([a,b,kind,"切る" if auto else "候補","無音の中央を詰める" if kind=="無音" else "息や小さな声を聴いて判断"])
    info={}
    if pauses and assets.needs_audio(paths,source,assets.audio_key(source,c)):
        assets.prepare(paths,source,m,c,zoom,phase='初回' if not o.before else '変更')
    quiet=review.quiet_voices(source,paths,pauses) if pauses else {}
    o.quiet={}
    o.pauses=pauses
    o.protected=set()
    o.edges=set()
    def edge_message(k,s,t):
        before=review.kind_label(m,k,s,t)=='録音前'
        where='個別の録音がまだ無い' if before else '個別の録音が終わっている'
        return f'この部分は、今の編集では声が出ません（{where}ため）。声はZoom録画にだけあります。残すには元の録画の音が必要です。' 
    o.warnings={}
    for row in rows:
        if not 0 <= row[0] < row[1] <= dur+.1:
            die("候補の時刻が不正。字幕と残す秒数を確認してください")
        if row[2]=="無音" and any(g["start"]<row[1] and row[0]<g["end"] for g in segs):
            row[3],row[4] = "候補","字幕と重なるため要確認"
        if row[3]=="切る" and any(a<row[1] and row[0]<b for a,b,*_ in m["雑音"]+suspect):
            row[3],row[4] = "候補","雑音候補と重なるため保留"
        key=tuple(row[:3])
        if review.kind_label(m,row[2],row[0],row[1])!=row[2]:o.edges.add(key)
        if zoom and key in o.edges:
            if review.recorded(zoom,m['同期'],row[0],row[1]):
                o.protected.add(key)
                row[3:]=['候補',edge_message(row[2],row[0],row[1])]
            else:
                row[4]='Zoom録画の音は判定基準未満です。' 
        if row[2] in ('無音','発話の間') and key[:2] in quiet:
            o.quiet[key]=quiet[key[:2]]
            row[3]='候補'
        info[key]=review.inspect(row,segs,m)
        o.warnings[key]=info[key][-1]
        if row[2] not in ("無音","発話の間") and segs and (row[0]<=segs[0]["start"] or row[1]>=segs[-1]["end"]):
            if row[3]=="切る":print("番号指定を反映する前の判定：冒頭・末尾にかかるため候補に変更")
            row[3]="候補"
    rows.sort(key=lambda r:(r[2]=="発話の間",r[0],r[1]))
    previous_keep=sound.read(source/'区間.json')['keep'] if o.before else [(0,assets.full_frames(m))]
    # 旧版で既に切れていた自動無音は、各履歴でも本人指定として残す。
    if o.quiet:
        for old in [e['選択'] for e in o.history]+[o.snapshot]:
            if not old:continue
            for n,r in enumerate(old['一覧']['カット'],1):
                if tuple(r[:3]) in o.quiet and r[3]=='切る':
                    if n not in old['戻す'] and n not in old['採用']:
                        old['採用'].append(n)
                        old['採用'].sort()
                    r[3]='候補'
    o.confirmation=lambda n,r: guide.Confirmation(guide.confirm(n,r,info[tuple(r[:3])],previous_keep,o.quiet.get(tuple(r[:3])),tuple(r[:3]) in o.protected))
    state,extra=choices.resolve(o,source,rows,m,segs)
    cuts=sorted(rows+extra)
    total = assets.full_frames(m)
    keep,cur = [],0
    for s,t,_,v,_ in cuts:
        if v=="切る":
            a0,b0 = max(0,round(s*FPS)), min(total,round(t*FPS))
            if b0<=a0:
                die("カットが1フレーム未満。判断を確認してください")
            if a0>cur:
                keep.append((cur,a0))
            cur = max(cur,b0)
    if cur<total:
        keep.append((cur,total))
    if not keep:
        die("残る区間がありません")
    actual=review.current(rows,keep,total)
    for n,r in enumerate(actual,1):
        if r[2]=='無音' and rows[n-1][3]=='切る' and n not in state['採用']:
            r[4]=f"{c['無音_切る秒']:g}秒以上の無音なので自動で切りました。"+r[4]
    review.lists(d,actual,info,m,pauses,segs,quiet)
    (d / "ラベル.txt").write_text("".join(f"{s:.3f}\t{t:.3f}\t{v}:{review.kind_label(m,k,s,t)}\n" for s, t, k, v, _ in actual), encoding="utf-8")
    length = sum(t-s for s,t in keep)
    def edited(t):
        f = round(t*FPS)
        return min(length-1,sum(max(0,min(f,b)-a) for a,b in keep))
    changes,batch=choices.notice(o,state,rows,extra,edited,length,total)
    reductions=choices.intervals(m,state,keep)
    colors=["YELLOW" if v=="切る" else "BLUE" if k in ("無音","発話の間") else "RED" for _,_,k,v,_ in rows]
    marks=[(edited(s),f"カット{n} {v}：{review.kind_label(m,k,s,t)}") for n,(s,t,k,v,_) in enumerate(rows,1)]
    for i,(s,t,k,v,_) in enumerate(actual):
        if 'に含まれて' in v or (v=='切れている' and rows[i][3]!='切る'):
            marks[i]=(edited(s),f"カット{i+1} {v}：{review.kind_label(m,k,s,t)}")
            colors[i]="YELLOW"
    for i,r in enumerate(rows):
        if tuple(r[:3]) in o.quiet:
            frame,label=marks[i]
            marks[i]=(frame,label+'（小さい声や音あり）')
    with (d/"雑音候補.csv").open("w",encoding="utf-8-sig",newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["番号","選択","種類","話者","切る前の開始","切る前の終了","切った後の時刻","確かさ","ほかの人が発話中（推定）","頼み方",*["原録音 "+p for p,_ in m["素材"]]])
        for n,(s,t,k,name,conf,action,hf) in enumerate(m["雑音"],1):
            frame = edited(s)
            selected=state["雑音"].get(str(n),"未選択")
            overlap="だけ" in action
            spoken=any(g["start"]<math.ceil(t*FPS)/FPS and g["end"]>math.floor(s*FPS)/FPS for g in segs)
            request=f"雑音{n}番を下げて"
            if not overlap and not spoken:
                request+=f" ／ 発言がなければ「雑音{n}番を切って」"
            if selected!="未選択":
                request=f"雑音{n}番を戻して"
            writer.writerow([n,selected,k,name,display(s),display(t),display(frame/FPS),conf,
                             "はい" if overlap else "不明" if spoken else "いいえ",request,*review.times(m,s,t)])
            colors.append("GREEN")
            marks.append((frame,f"雑音{n} {name} {k} {selected} {action}"))
    sound.save(d/"雑音詳細.json",[{"番号":i,"ゼロ交差率":row[-1]} for i,row in enumerate(m["雑音"],1)])
    edl,rec = ["TITLE: EDIT","FCM: NON-DROP FRAME",""],0
    for n,(s,t) in enumerate(keep,1):
        edl += [f"{n:03d}  AX       AA    C        {tc(s/FPS)} {tc(t/FPS)} {tc(rec/FPS)} {tc((rec+t-s)/FPS)}",f"* FROM CLIP NAME: 全員.wav",""]
        rec += t-s
    (d/"編集.edl").write_text("\n".join(edl),encoding="utf8")
    model=m.get("同期")
    phase="undo" if o.cmd=="undo" else "変更" if o.before else "初回"
    full=choices.intervals(m,state,[(0,total)])
    audio=assets.render(paths,source,d,m,c,keep,reductions,zoom,phase,full,verified=bool(pauses))
    export_timeline(d,audio,keep,marks,zoom,c["映像の開始秒"],source,model,colors)
    sound.save(d/"区間.json",dict(keep=keep,frames=length,markers=marks,reductions=reductions,changes=changes))
    sound.save(d/"選択.json",state)
    sound.save(d/'今回だけ.json',o.overrides)
    sound.save(d/'判断条件.json',o.baseline)
    current={"判断":o.judgment,"選択":state,"今回だけ":o.overrides,"判断条件":o.baseline}
    # 旧版の自動判定の見直しだけでは、本人の操作履歴を1回増やさない。
    if o.protected:
        for entry in o.history:
            for r in entry['選択']['一覧']['カット']:
                if tuple(r[:3]) in o.protected:r[3]='候補'
    # 一括の説明だけが変わったときは、取り消しの対象を増やさない。
    if (o.history and o.history[-1]['判断']==o.judgment and not changes and o.shorten is not None
            and o.history[-1]['今回だけ']==o.overrides and o.history[-1]['判断条件']==o.baseline):
        previous=o.history[-1]['選択']
        if {k:v for k,v in state.items() if k!='直近の一括'}=={k:v for k,v in previous.items() if k!='直近の一括'}:
            o.history[-1]=current
    if not o.history or o.history[-1]!=current:o.history.append(current)
    sound.save(d/"編集履歴.json",o.history)
    notes=[]
    pending=programs.pending(o,o.baseline)
    if pending:notes.append(pending)
    elif o.before and getattr(o,'reviewed',None) and o.reread:
        added=len(rows)-len(o.before['一覧']['カット'])
        notes.append(f'今の条件で文章を読み直しました。候補の追加は{added}件です。')
    if o.overrides:
        notes.append('今回だけの設定　'+'、'.join(f'{k}＝{json.dumps(v,ensure_ascii=False)}' for k,v in o.overrides.items())+'。')
    elif getattr(o,'clear_once',False):notes.append('今回だけの設定を解除しました。')
    changed={label for label,_,_ in changes}
    if any(k=="頭" and (f"カット{i}番" in changed or (not (source/"案内.md").exists() and v=="切れている"))
           for i,(_,_,k,v,_) in enumerate(actual,1)):
        notes.append(review.first_remaining(segs,keep))
    for i,(s,t,k,v,_) in enumerate(rows,1):
        if (s,t,k) not in o.protected:continue
        old=o.before
        if old and i<=len(old['一覧']['カット']) and old['一覧']['カット'][i-1][3]=='切る' and i not in old['採用']+old['戻す'] and v=='候補':
            if actual[i-1][3]=='候補':
                notes.append(f'カット{i}番は前の自動カットを解除し、候補に戻しました。')
            else:
                notes.append(f'カット{i}番の自動指定は解除しましたが、ほかのカットで切れたままです。')
        if not old or not (source/'一覧.md').exists() or f'カット{i}番' in changed or (o.cmd=='export' and not changes):
            where='始まる前' if review.kind_label(m,k,s,t)=='録音前' else '終わった後'
            notes.append(f'カット{i}番は個別の録音が{where}です。{edge_message(k,s,t)}')
    guide.save_lists(d)
    message=guide.message(o,d,source,length,changes,batch,notes,sync.brief(paths,model))
    (d/"案内.md").write_text(message+"\n",encoding="utf8")
    return message


p = argparse.ArgumentParser()
s = p.add_subparsers(dest="cmd", required=True)
s.add_parser("check").set_defaults(f=check)
q=s.add_parser("inspect")
q.add_argument("audio",nargs="*")
q.set_defaults(f=inspect_inputs)
for name,fn in [('question',programs.question),('review',programs.review_request)]:
    q=s.add_parser(name)
    q.add_argument('audio',nargs='*')
    q.add_argument('--once')
    q.add_argument('--clear-once',action='store_true')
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
q=s.add_parser("status")
q.add_argument("--zoom")
q.add_argument("audio",nargs="*")
group=q.add_mutually_exclusive_group()
group.add_argument("--kind",default="cut")
group.add_argument("--cut",type=int)
group.add_argument("--noise",type=int)
q.add_argument("--all",action="store_true")
q.set_defaults(f=guide.status)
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
        q.add_argument('--reviewed')
        q.add_argument("--shorten",type=float)
        for flag in ("--cut","--confirm-overlap","--lower","--cut-noise","--reset-noise","--restore","--recut"):
            q.add_argument(flag,nargs="+",type=int,default=[])
    if n == "transcribe":
        q.add_argument("--from", dest="src")
        q.add_argument("--redo", action="store_true")
o = p.parse_args()
if o.cmd in ("question","consent","restore-judgment","review","status","analyze","transcribe","export","undo"):
    programs.bind(o)
    if o.cmd not in ("question","consent") and not programs.approved(o):
        die("この回の出演者全員の了解が未記録です。本人に確認してください。")
o.f(o)
