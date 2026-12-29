"""字幕、候補、選択の履歴と編集結果。"""
import math,csv,json,re,shutil,secrets
from pathlib import Path
import guide,programs,reading,timeline,repair,assets,review,speech,sound,choices,storage,sync
import publication,failures,standard,model_cache,time_request
from sound import FPS
from session_core import die,session,display,history,whisper_kind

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
        print(f"文字起こしは作成済み。次の手順へ進む → {d / '文字起こし.tsv'}"); return
    m=sound.read(d/"測定.json")
    if not o.src:speech.recognize.source=model_cache.select(whisper_kind(),o.allow_model_download)
    packed=0 if o.src else sum((b-a)/FPS for track in m["話者活動"] for a,b in speech.padded(track,m["長さ"]))
    storage.check_space(m["長さ"],len(paths),shutil.disk_usage(d).free,phase="字幕",packed=packed,
                        aligned=bool(not o.src and m["同期"] and not m["同期"]["unchanged"]))
    with storage.stage(d,"字幕") as target:
        write_transcript(o,d,target,paths)
        sound.save(target/"字幕版.json",secrets.token_hex(16))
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


def map_candidate(x,segs):
    i, j = int(x["開始行"]), int(x["終了行"])
    if i>j:raise ValueError("開始行と終了行が逆順です")
    if not 0 <= i <= j < len(segs):
        raise ValueError("行番号が範囲外")
    p = pos(segs[i], x["開始文字"], False)
    q = pos(segs[j], x["終了文字"], True)
    if (i==j and (q[1]<p[1] or segs[i]['text'].index(x['終了文字'])<segs[i]['text'].index(x['開始文字']))) or q[0]<=p[0]:
        raise ValueError("開始と終了が逆順か、範囲の長さがありません。引用を直してください")
    if x["判定"] not in ("切る","候補") or x["種類"] not in ("言い直し","口頭の指示","中断","段取り","頭","尻","終わり","フィラー","本人指定","足踏み","言葉待ち","脱線","テンポ","冗長"):
        raise ValueError("種類または判定が不正")
    if x["種類"] in ("終わり","尻"):
        last=x.get("最終挨拶行")
        if (type(last) is not int or not 0<=last<i or segs[last].get("注意")
                or segs[last]["end"]>p[0] or not any(not g.get("注意") for g in segs[i:j+1])):
            print("最後の挨拶より後の会話を確認できないため、終わりの候補を除外しました")
            return None
    verdict=x["判定"]
    if verdict=="切る" and x["種類"] in ("頭","尻","終わり"):
        print("番号指定を反映する前の判定：",x["種類"],"は保護のため切る指定を候補に変更。プレビューへの反映は保護条件で決めます")
        verdict="候補"
    if x["種類"] in failures.KINDS:verdict="候補"
    if verdict=="切る" and (float(x.get("確かさ",0))<.8 or x["種類"] in failures.STYLE):
        raise ValueError("確かさ不足または候補専用の種類です。候補に変更してください")
    reason=review.clean_reason(x.get('理由',''),segs)
    return [p[0],q[0],x['種類'],verdict,reason]


def receive(o):
    reading.run(o,history(o.work),map_candidate)


def tc(t):
    f = round(t * FPS)
    return f"{f // FPS // 3600:02d}:{f // FPS // 60 % 60:02d}:{f // FPS % 60:02d}:{f % FPS:02d}"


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
        if entries[-1].get(reading.STATE):reading.write(stage,entries[-1][reading.STATE],entries[-1]['判断'])
        else:sound.save(stage/target.name,entries[-1]['判断'])
    print(f"直前の書き出し時の判断{len(entries[-1]['判断'])}件に戻しました。選択と書き出し結果は変えていません。")


def finish(o,paths,d,c,zoom):
    if (d/"編集履歴.json").exists() != (d/"選択.json").exists():die("編集履歴か選択が見つかりません。上書きせず停止します")
    if (d/"選択.json").exists() and not assets.valid(d,"編集","選択.json"):
        die("選択が手で変更されています。前の結果を保って停止しました")
    o.progress=reading.gate(o,o.history)
    jp=d/"判断.json"
    recovery="直前の書き出し時の判断へ戻すには「判断を復元して」と頼んでください。"
    if not jp.is_file() and o.history:die('判断.json がありません。'+recovery)
    if not jp.is_file():die("区切りを確認してください")
    o.snapshot=sound.read(d/"選択.json") if (d/"選択.json").exists() else None
    o.before=o.snapshot
    counter='発行番号.json'
    o.issued=max(choices.numbers(o.before),default=0) if o.before else 0
    if (d/counter).exists():
        if not assets.valid(d,'編集',counter):die('発行番号の記録が変わっています。')
        o.issued=max(o.issued,sound.read(d/counter))
    try:o.judgment=json.loads(jp.read_text(encoding='utf8'))
    except ValueError:die('判断.json を読めません。'+(recovery if o.history else ''))
    prior=o.history[-1]['判断'] if o.history else []
    def canonical(data):return json.dumps(data,sort_keys=True,ensure_ascii=False)
    if not isinstance(o.judgment,list) or canonical(o.judgment[:len(prior)])!=canonical(prior):
        die("既存の判断は変更せず、新しい候補を末尾に追加してください。"+(recovery if o.history else ''))
    expected={}
    if o.cmd=='export' and failures.pending(o.progress,o.judgment) is not None:
        if not o.keep_failures:
            die('未確認の失敗があります。書き出さず、review --failure で個別確認を続けてください。')
        expected={reading.STATE:sound.digest(d/reading.STATE),reading.J:sound.digest(jp)}
        checks=o.progress.setdefault('個別確認',{})
        for i,x in enumerate(o.judgment):
            if x['種類'] in failures.KINDS:
                checks.setdefault(str(i),dict(判断='候補',根拠='本人指定で確認を省略'))
    if o.cmd=="undo":
        if len(o.history)<2:die("戻せる変更がありません")
        if o.judgment!=o.history[-1]["判断"]:die("未反映の判断があります。先に書き出してから戻してください")
        o.history.pop()
        o.progress=o.history[-1].get(reading.STATE) or o.progress
        o.judgment=o.history[-1]["判断"]
        o.snapshot=o.history[-1]["選択"]
        expected={"判断.json":sound.digest(jp)}
    if getattr(o,'repair',None):
        if o.at or o.speaker:die('補修は一つずつ指定してください。')
        mode,o.speaker,left,right=o.repair
        o.repair=None
        o.at=['補修',mode,left,right]
    if getattr(o,'at',None):time_request.plan(o,d,paths)
    elif getattr(o,'accept_time',None) or getattr(o,'speaker',None):die('操作と時刻の基準を確認してください。')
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
        if expected:reading.write(stage,o.progress,o.judgment)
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
    o.targets={}
    o.metadata={}
    role_lines=o.progress.get('残す行',{})
    o.keep_lines=[(segs[i]['start'],segs[i]['end']) for indices in role_lines.values() for i in indices]
    o.checked={id(x):o.progress.get('個別確認',{}).get(str(i),{}) for i,x in enumerate(o.judgment)}
    o.required=[review.normal(t) for t in review.requests(o.show_dir,segs)[0]]
    o.same_rules=o.progress['条件']==programs.conditions(o)
    o.regions=list(o.keep_lines)
    phase='初回' if not o.before else '変更'
    masters=source
    if '_cloud' in c:
        import auphonic
        assets.audio_key(source,c)
        storage.check_space(dur,len(paths),shutil.disk_usage(source).free,phase=phase,masters=True)
        masters=d.parent/'処理中'
        auphonic.decode(paths,source,masters,m,c)
    elif assets.needs_audio(paths,source,assets.audio_key(source,c)):
        assets.prepare(paths,source,m,c,zoom,phase=phase)
    files=[masters/f'処理済{i:02d}.wav' for i in range(1,len(paths)+1)]
    m['無音']=standard.silence(files,c)

    for x in o.judgment:
        try:
            row=map_candidate(x,segs)
            if row:
                o.metadata[id(row)]=x
                for l,r in x.get('保護区間',[]):
                    if not 0<=l<r<=dur:raise ValueError('保護区間が範囲外です')
                    o.regions.append((l,r))
                if '合図位置' in x and not 0<=x['合図位置']<=dur:raise ValueError('合図位置が範囲外です')
                if x.get('対象話者'):
                    if x['対象話者'] not in [p.name for p in paths] or row[3]!='候補':
                        die('対象話者は候補にのみ、音源のファイル名で指定してください。')
                    o.targets[id(row)]=x['対象話者']
                rows.append(row)
        except (KeyError, ValueError, TypeError) as e:
            bad.append((x, e))
    if bad:
        for x,e in bad:
            print("写せなかった候補:",e,json.dumps(x,ensure_ascii=False))
        die("判断を直してください。今回の書き出しは中止")
    # 切り口を、すぐ近くの無音の中へ寄せる（語の時刻のずれを吸収）
    for r in rows:
        if r[2] in failures.KINDS or r[2] in ("本人指定","尻","終わり","頭"):
            continue
        for s, t in m["無音"]:
            if s <= r[1] <= t or (r[1] < s <= r[1]+.6 and not any(g["start"] < s and g["end"] > r[1] for g in segs)):
                r[1] = max(s, t - (0.5 if r[2] == "頭" else 0.15)); break
        if r[2] == "頭":
            r[0] = 0.0

    time_request.include(o,rows)
    pauses={}
    silence_ranges=[]
    o.origins={}
    known={tuple(r[:3]) for r in (o.snapshot or {}).get('一覧',{}).get('カット',[])}
    registered={tuple(v) for v in (o.snapshot or {}).get('元の間',{}).values()}
    empty,o.partial=review.recording_ranges(m.get('同期'))
    o.empty=set()
    for label,(left,right) in empty.items():
        a,b=left/FPS,right/FPS
        key=(a,b,'無音')
        o.empty.add(key)
        pauses[a,b]=b-a
        rows.append([a,b,'無音','切る',label+'で全員の個別録音がないため自動で切りました。'])
        # 旧版の端の番号・採否を維持する。端に付けていた余白だけを外す。
        origin=next((src for src in registered if review.kind_label(m,src[2],src[0],src[1])==label and src[2]=='無音'),key)
        o.origins[key]=origin
    for kind,ranges in [("無音",m["無音"]),("発話の間",m["発話の間"])]:
        for s,t in ranges:
            if any(s*FPS<y and x<t*FPS for x,y in empty.values()):
                if (s,t,kind) not in registered or (s,t,kind) in o.origins.values():continue
            if (s,t,kind) not in registered and t-s+1e-6<min(c["無音_候補秒"],c["無音_切る秒"]):continue
            if kind=="発話の間" and any(l<t and s<r for l,r in silence_ranges):continue
            a,b=standard.margins(s,t,segs,len(paths)>1,c)
            if b-a<.1-1e-8:continue
            if kind=='無音' and (a,b,kind) not in known and standard.digital(a,b,rows,o.regions,files,dur):continue
            if kind=='無音':silence_ranges.append((s,t))
            o.origins[(a,b,kind)]=(s,t,kind)
            pauses[(a,b)]=t-s
            auto=kind=="無音" and t-s>=c["無音_切る秒"]
            rows.append([a,b,kind,"切る" if auto else "候補","無音の中央を詰める" if kind=="無音" else "息や小さな声を聴いて判断"])
    info={}
    quiet=review.quiet_voices(masters,paths,pauses) if pauses else {}
    o.quiet={}
    o.pauses=pauses
    o.protected=set()
    o.edges=set()
    edge_notes={}
    for a,b in o.partial:
        edge_notes[a]=f'編集用 {sound.clock_text(a/FPS,2)}〜{sound.clock_text(b/FPS,2)} は一部の人だけ録音があるため自動では切りません。'
        if zoom and review.recorded(zoom,m['同期'],a/FPS,b/FPS):
            edge_notes[a]+='録画にはこの間も音があります。個別録音にない声を使うには元の録画の音が必要です。'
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
        if key in o.empty:
            row[3]='切る'
            info[key]=('該当字幕なし','該当字幕なし','')
            o.warnings[key]=''
            continue
        if any(row[0]*FPS<b and a<row[1]*FPS for a,b in o.partial):
            row[3]='候補'
            row[4]+='（一部の人だけ録音あり）'
        if row[2] in ('無音','発話の間') and key[:2] in quiet:
            o.quiet[key]=quiet[key[:2]]
            row[3]='候補'
        info[key]=review.inspect(row,segs,m)
        o.warnings[key]=info[key][-1]
        if '一部の人だけ録音あり' in row[4]:
            o.warnings[key]=info[key][-1] or '一部の人だけ録音あり'
            info[key]=(*info[key][:2],o.warnings[key])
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
    o.confirmation=lambda n,r: guide.Confirmation(guide.confirm(n,r,info[tuple(r[:3])],previous_keep,o.quiet.get(tuple(r[:3])),tuple(r[:3]) in o.protected)+'\n'+time_request.reply(segs,round(r[1]*FPS),previous_keep))
    state,extra=choices.resolve(o,source,rows,m,segs)
    o.sound_checks=set()
    o.failure_hold={id(r):failures.reason(o,o.metadata[id(r)],r,segs,m,c) for r in rows if r[2] in failures.KINDS}
    standard.reflect(o,state,rows,segs,c,dur)
    publication.apply(o,state,rows,extra,segs)
    o.confirmed=[(o.public[n-1],r) for n,r in enumerate(rows,1) if r[2] in failures.KINDS and r[3]=='切る' and n not in state['採用']]
    o.editor=[(o.public[n-1],r) for n,r in enumerate(rows,1) if r[2] in failures.STYLE and r[3]=='候補']
    patches=repair.resolve(o,state,paths,previous_keep,assets.full_frames(m))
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
    publication.joins(o,keep,segs)
    sound.save(d/'発行番号.json',max([o.issued]+o.public))
    actual=review.current(rows,keep,total,o.public)
    for n,r in enumerate(actual,1):
        if tuple(r[:3]) not in o.empty and r[2]=='無音' and rows[n-1][3]=='切る' and state['一覧']['カット'][n-1][3]=='切る' and n not in state['採用']:
            r[4]=f"{c['無音_切る秒']:g}秒以上の無音なので自動で切りました。"+r[4]
    review.lists(d,actual,info,m,pauses,segs,quiet,o.public)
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
            colors.append("Blue" if selected=="切る" else "Yellow")
            marks.append((frame,f"雑音{n} {name} {k} {selected} {action}"))
    sound.save(d/"雑音詳細.json",[{"番号":i,"ゼロ交差率":row[-1]} for i,row in enumerate(m["雑音"],1)])
    edl,rec = ["TITLE: EDIT","FCM: NON-DROP FRAME",""],0
    for n,(s,t) in enumerate(keep,1):
        edl += [f"{n:03d}  AX       AA    C        {tc(s/FPS)} {tc(t/FPS)} {tc(rec/FPS)} {tc((rec+t-s)/FPS)}",f"* FROM CLIP NAME: 全員.wav",""]
        rec += t-s
    if o.profile.get("Auphonic"):edl=[line.replace("全員.wav","全員.flac") for line in edl]
    (d/"編集.edl").write_text("\n".join(edl),encoding="utf8")
    model=m.get("同期")
    phase="undo" if o.cmd=="undo" else "変更" if o.before else "初回"
    full=choices.intervals(m,state,[(0,total)])
    audio,fix=assets.render(paths,source,d,m,c,keep,reductions,zoom,phase,full,patches,state,masters,verified=True)
    timeline.build(d,source,paths,audio,keep,total,rows,state,m,o,marks,colors,fix,patches,c,zoom)
    sound.save(d/"区間.json",dict(keep=keep,frames=length,markers=marks,reductions=reductions,changes=changes))
    sound.save(d/"選択.json",state)
    sound.save(d/'今回だけ.json',o.overrides)
    sound.save(d/'判断条件.json',o.baseline)
    current={reading.STATE:o.progress,"判断":o.judgment,"選択":state,"今回だけ":o.overrides,"判断条件":o.baseline}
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
    time_request.coalesce(o,state)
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
    if any(k=="頭" and (f"カット{o.public[i-1]}番" in changed or (not (source/"案内.md").exists() and v=="切れている"))
           for i,(_,_,k,v,_) in enumerate(actual,1)):
        notes.append(review.first_remaining(segs,keep))
    if edge_notes or o.empty:
        notes.extend(edge_notes.values())
        for i,(a,b,k,v,_) in enumerate(rows,1):
            if (a,b,k) not in o.empty:continue
            notice='録画にはこの間も音があり、声を使うには元の録画の音が必要です。' if review.recorded(zoom,model,a,b) else '録画に声があれば、使うには元の録画の音が必要です。'
            notes.append(f'カット{o.public[i-1]}番（{review.kind_label(m,k,a,b)}）は個別の録音がなく、'+notice)
    all_must=review.must_keep(o.show_dir,o.config,segs,keep,role_lines)
    must=review.brief_kept(all_must)
    if not o.before or not changes:notes.extend(must)
    else:notes.extend(x for x in must if '切れています' in x or '残っていません' in x or '見つかりません' in x)
    if not o.before:
        removable=[]
        for n,path in enumerate(paths,1):
            f=d/f'話者{n:02d}_{path.stem}.wav'
            if f.is_file():removable.append(f'{f.name}（{f.stat().st_size/1e6:.1f} MB）')
        if removable:cleanup=('編集を終えたら片付けてもよい中間音声は '+ '、'.join(removable)+' です。変更時に作り直せます。ほかのファイルは残してください。')
    if getattr(o,"overlap_note",None):notes.append(o.overlap_note)
    from programs import pause_text
    details=['## 編集の内訳',pause_text(o.config,len(paths)>1)]
    if all_must:details.extend(['## 必ず残すもの（全件）',*all_must])
    details.extend(guide.initial(guide.catalog(d),segs))
    if model:details.extend(['## 録音合わせ',sync.brief(paths,model)])
    guide.save_lists(d,getattr(o,'overlap_list',None),details)
    if not o.before and removable:(d/'片付け.md').write_text(cleanup+'\n',encoding='utf8')
    message,saved=guide.message(o,d,source,length,changes,batch,notes,sync.brief(paths,model),must)
    if o.profile.get("Auphonic"):
        message=message.replace("全員.wav","全員.flac")
        saved=saved.replace("全員.wav","全員.flac")
    (d/"案内.md").write_text(saved+"\n",encoding="utf8")
    return message


