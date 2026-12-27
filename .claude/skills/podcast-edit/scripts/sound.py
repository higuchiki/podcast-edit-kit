"""共通の時刻は60fps、音声は48kHz。候補の検出だけ10ms窓。"""
import statistics, re
from concurrent.futures import ThreadPoolExecutor
import hashlib
import itertools
import json
import math
import subprocess
import wave

FPS, RATE, STEP = 60, 48000, 800


def clock_text(seconds,precision=1):
    unit=10**precision
    m,ticks=divmod(round(abs(seconds)*unit),60*unit)
    return ("-" if seconds<0 else "")+f"{m}:{ticks/unit:0{3+precision}.{precision}f}"


def stop(message):
    raise SystemExit(message)


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def call(args):
    result = subprocess.run(args, capture_output=True)
    if result.returncode:
        stop(result.stderr.decode(errors="replace")[-1500:])
    return result


def ff(*args):
    return call(["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-y", *args])


def probe(path, kind="a"):
    info = json.loads(call(["ffprobe", "-v", "error", "-select_streams", kind,
                            "-show_streams", "-show_format", "-of", "json", path]).stdout)
    if len(info["streams"]) != 1:
        stop(f"{path.name} の対象ストリームが1本ではありません")
    return info["streams"][0], info["format"]


def mix(paths, out, average=False):
    args = [a for p in paths for a in ("-i", p)]
    graph = "".join(f"[{i}:a:0]aformat=sample_rates=48000:channel_layouts=mono[m{i}];"
                    for i in range(len(paths)))
    graph += "".join(f"[m{i}]" for i in range(len(paths)))
    graph += f"amix=inputs={len(paths)}:normalize={int(average)},pan=stereo|c0=c0|c1=c0[out]"
    ff(*args, "-filter_complex", graph, "-map", "[out]", "-c:a", "pcm_f32le", out)


def levels(path):
    err = ff("-i",path,"-vn","-af","ebur128=peak=true:framelog=verbose","-f","null","-").stderr.decode(errors="replace")
    info = re.findall(r"(?:I:|Peak:)\s+([-+.0-9inf]+) (?:LUFS|dBFS)",err)
    if len(info)<2:
        stop("音量の読み取りに失敗："+err[-500:])
    values = list(map(float,info[-2:]))
    if not all(map(math.isfinite, values)):
        stop(f"{path.name} の音量を測れません。無音・極小音・尺を確認してください")
    return values


def features(path):
    data = ff("-v", "error", "-i", path, "-map", "0:a:0", "-ac", "1",
              "-ar", "8000", "-f", "s16le", "-").stdout
    rms, crossings = [], []
    block = memoryview(data).cast("h")
    for i in range(0, len(block)-79, 80):
        x = block[i:i+80].tolist()
        rms.append(10*math.log10(max(1e-12, sum(map(int.__mul__, x, x))/(80*32768**2))))
        crossings.append(sum((a < 0) != (b < 0) for a, b in zip(x, x[1:]))/79)
    if len(rms) < 50:
        stop("音が短すぎます")
    return rms, crossings


def floor(db):
    return round(sorted(db)[len(db)//10], 1)


def spans(flags):
    i = 0
    for value, group in itertools.groupby(flags):
        j = i + sum(1 for _ in group)
        if value:
            yield i, j
        i = j


def detect(paths,check_offset=True):
    feats = [features(p) for p in paths]
    active = []
    for db, _ in feats:
        # 大きな環境音が続く場合も無音の判定を甘くしない。
        threshold = min(-40, max(-66, floor(db)+10))
        active.append([x > threshold for x in db])
    sil = [[a/100, b/100] for a,b in spans(not any(x) for x in zip(*active)) if b-a >= 50]
    events = []
    # 共通のかぶり音が強い場合だけ、音量変化の一致を補助検査に使う。
    for (i,(left,_)),(j,(right,_)) in itertools.combinations(enumerate(feats) if check_offset else [],2):
        n = min(len(left),len(right),6000)
        if n < 500:
            continue
        def envelope(db):
            base = floor(db[:n])
            values = [max(0,x-base-8) for x in db[:n]]
            mean = sum(values)/n
            return [x-mean for x in values]
        x,y = envelope(left),envelope(right)
        norm = math.sqrt(sum(v*v for v in x)*sum(v*v for v in y))
        if norm < n*4:
            continue
        def score(lag):
            return sum(map(float.__mul__,x[max(0,lag):],y[max(0,-lag):]))/norm
        top,lag = max((score(t),t) for t in range(-100,101))
        if abs(lag)>=4 and top>.85 and top-score(0)>.15:
            stop(f"{paths[i].name} と {paths[j].name} の音量変化に約{abs(lag)/100}秒のずれの疑い。自動補正せず停止")
    speech = {}
    for idx, (db, z) in enumerate(feats):
        background = floor(db)
        # 話者ごとの上位5%付近を声の基準とし、孤立した山形の高域音だけを救済。
        reference = sorted(db)[int(len(db)*.95)]
        nose_min = max(background+21, min(-50, max(-58,reference-26)))
        # 話し続ける区間では下位10%も声になる。変動のある大きな音では下限を抑える。
        gate_db = max(background+12,min(-42,reference-19))
        if reference-background>=4:
            gate_db = min(-40,gate_db)
        voiced = [x > gate_db and h < .22
                  for x,h in zip(db,z)]
        speech[paths[idx].name] = list(spans(voiced))
        gate = active[idx]
        for a,b in spans(gate):
            n = b-a
            if n > 65 or a < 12 or b+12 > len(db) or any(gate[a-12:a]+gate[b:b+12]):
                continue
            peak = max(db[a:b])
            hf = sum(z[a:b])/n
            weak_nose = (20<=n<=55 and hf>=.56 and peak>=nose_min
                         and max(db[a+n//4:b-n//4])>=peak-2
                         and max(db[a],db[b-1])<peak-8)
            if peak < max(-50, background+18) and not weak_nose:
                continue
            if n <= 4 and hf >= .30:
                kind, confidence = "リップノイズ", "中"
            elif 12 <= n <= 65 and hf >= .53 and db[a] < peak-5 and db[b-1] < peak-5:
                kind, confidence = "鼻すすり", "低"
            elif 9 <= n <= 48 and .26 <= hf < .53 and max(db[a:a+4]) >= peak-3 and db[b-1] < peak-6:
                kind, confidence = "咳払い", "低"
            else:
                continue
            overlap = any(any(g[max(0,a-4):b+4]) for j,g in enumerate(active) if j != idx)
            events.append([a/100, b/100, kind, paths[idx].name, confidence,
                           "この話者だけ音を下げる候補" if overlap else "聴いて確認", round(hf, 2)])
    from activity import activity
    return sil, sorted(events), speech, activity(feats)


def speakers(seg, windows):
    """有声音らしい10ms窓で集計。重複と単なる話者交代を区別。"""
    a,b = round(seg["start"]*100),round(seg["end"]*100)
    hits = {}
    for name,ranges in windows.items():
        ticks = set()
        for s,t in ranges:
            if s>=b:
                break
            if t>a:
                ticks.update(range(max(a,s),min(b,t)))
        if len(ticks)>=min(14,max(5,(b-a)//5)):
            hits[name.rsplit(".",1)[0]]=ticks
    if not hits:
        return "不明"
    main = max(hits,key=lambda k:len(hits[k]))
    shared = [k for k in hits if k!=main and len(hits[k]&hits[main])>=6]
    if shared:
        return "・".join([main]+shared)
    if any(len(hits[k])>.6*len(hits[main]) for k in hits if k!=main):
        return "不明"
    return main


def verify(paths, confirmed):
    starts, clocks, lengths = [], [], []
    for path in paths:
        stream, fmt = probe(path)
        starts.append(float(stream.get("start_time", fmt.get("start_time", 0))))
        lengths.append(float(stream.get("duration") or fmt["duration"]))
        ref = fmt.get("tags", {}).get("time_reference")
        if ref is not None:
            clocks.append(int(ref)/int(stream["sample_rate"]))
    for label, values in [("長さ", lengths), ("開始時刻", starts), ("録音時計", clocks)]:
        if values and max(values)-min(values) >= 1/FPS-1e-9:
            stop(f"{label}が1フレーム以上違う疑い。自動補正せず停止 {list(map(clock_text,values))}")
    if len(paths)>1 and confirmed is not True:
        stop("録音開始が同じか確認してください。先頭の無音を消した素材は使えません。")
    return min(lengths)


def prepare(paths, d, confirmed, originals, model, cloud=False, quality=False):
    duration = verify(paths, confirmed)
    if quality:
        import activity as activity_source
        tracks,_=activity_source.activity([features(p) for p in paths])
        sil,events,speech,pauses=[],[],{},[]
    else:sil, events, speech, (tracks, pauses) = detect(paths,model is None)
    mix(paths, d/"全員.wav", True)
    lufs, tp = levels(d/"全員.wav")
    if cloud:ff('-i',d/'全員.wav','-c:a','flac','-sample_fmt','s32',d/'全員.flac')
    if cloud:(d/'全員.wav').rename(d.parent/'合成用.wav')
    m = {"fps":FPS,"長さ":duration, "LUFS":lufs, "ピーク":tp, "無音":sil, "雑音":events, "発声窓":speech,
         "話者活動":tracks,"発話の間":pauses,"同期":model,"素材":[[p.name,digest(p)] for p in originals]}
    save(d/"測定.json", m)
    if quality:return
    print(f"{clock_text(duration)} / 全員の平均ミックス {lufs} LUFS / 静かな区間 {len(sil)} / 雑音候補 {len(events)}")


def cut(path, out, keep, denoise, pad_tail=False):
    # 48kHz afftdn の遅延25msを末尾パディングと対で相殺。
    filters = "aresample=48000,aformat=channel_layouts=mono"
    if denoise:
        filters += ",apad=pad_len=1200,afftdn=nr=5:nf=-50,atrim=start_sample=1200"
    if pad_tail:filters+=f",apad=pad_len={STEP-1}"
    cmd = ["ffmpeg","-nostdin","-v","error","-i",path,"-map","0:a:0","-af",filters,
           "-f","s24le","-"]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc, wave.open(str(out),"wb") as w:
        w.setparams((1,3,RATE,0,"NONE","NONE"))
        pos = 0
        for a,b in keep:
            start, end = a*STEP, b*STEP
            while pos < end:
                take = min(48000, (start if pos < start else end)-pos)
                data = bytearray(proc.stdout.read(3*take))
                if len(data) != 3*take:
                    stop(f"{path.name} の実際の長さが不足。同期を確認してください")
                if pos >= start:
                    for k in itertools.chain(range(min(take,max(0,start+384-pos))),
                                             range(max(0,end-384-pos),take)):
                        gain = min(pos+k-start,end-1-pos-k)/384
                        s = slice(k*3,k*3+3)
                        data[s] = round(int.from_bytes(data[s],"little",signed=True)*gain).to_bytes(3,"little",signed=True)
                    w.writeframesraw(data)
                pos += take
        for block in iter(lambda: proc.stdout.read(1048576), b""):
            pos += len(block)//3
        if proc.wait():
            stop("音声の変換に失敗")
    return pos


def volume(src, dest, gain, codec="pcm_f32le"):
    ff("-i", src, "-af", f"volume={gain}dB", "-c:a", codec, dest)


def background_examples(db,noise,keep=None):
    # 正の0.5秒間隔に窓を固定する。前のカットの長さで窓をずらさない。
    if keep:
        anchors=[]
        offset=0
        for a,b in keep:
            for tick in range(((a+29)//30)*30,b-29,30):
                pos=round((offset+tick-a)*100/FPS)
                block=sorted(db[pos:pos+50])
                if len(block)!=50 or abs(block[25]-noise)>3:continue
                if not anchors or pos-anchors[-1]>=150:anchors.append(pos)
                if len(anchors)==5:break
            if len(anchors)==5:break
            offset+=b-a
        if anchors:return [(i+25)/100 for i in anchors]
    # 従来の単独10msの最小差はカットで順位が少し動くだけで遠くへ飛んだ。
    # 0.5秒ごとの中央値が代表値に近い部分を近接箇所ごとにまとめる。
    regions=[]
    for i in range(0,len(db),50):
        block=sorted(db[i:i+50])
        if len(block)<25 or abs(block[len(block)//2]-noise)>3:continue
        if regions and i-regions[-1][1]<=100:regions[-1][1]=i+len(block)
        else:regions.append([i,i+len(block)])
    if not regions:return [min(range(len(db)),key=lambda i:abs(db[i]-noise))//100]
    return [round((a+b)/200,2) for a,b in sorted(sorted(regions,key=lambda p:p[0]-p[1])[:5])]


def stats(path,keep=None):
    db,_ = features(path)
    ordered=sorted(db)
    noise = floor(db)
    voice = round(ordered[int(.95*len(db))],1)
    # 聴く位置は実際の編集後の音から選び、表の値の根拠と区別する。
    quiet = background_examples(db,noise,keep)
    loud = db.index(max(db))
    return [*levels(path),noise,voice,loud//100,quiet]


def pcm_data(f):
    if f.read(4)!=b"RIFF":
        stop("処理済みのWAV形式を確認してください")
    f.seek(12)
    while True:
        tag=f.read(4)
        size=int.from_bytes(f.read(4),"little")
        if tag==b"data":
            break
        if not tag:
            stop("音声データがありません")
        f.seek(size+size%2,1)
    return f.tell(),size


def attenuate(path, ranges):
    """ffmpeg出力の24bitモノラルPCMを区間内だけ変更。音量測定・利得決定の後に適用。"""
    if not ranges:
        return
    with path.open("r+b") as f:
        start,size=pcm_data(f)
        for a,b in ranges:
            if not 0<=a<b<=size//3:
                stop("減音区間が音声の範囲外です")
            f.seek(start+a*3)
            buf=bytearray(f.read((b-a)*3))
            fade=min(240,(b-a)//2)
            for j in range(b-a):
                edge=min(j,b-a-1-j,fade)
                gain=1-(1-10**(-18/20))*(1-math.cos(math.pi*edge/max(1,fade)))/2
                part=slice(3*j,3*j+3)
                v=int.from_bytes(buf[part],"little",signed=True)
                buf[part]=round(v*gain).to_bytes(3,"little",signed=True)
            f.seek(start+a*3)
            f.write(buf)


def masters(paths, d, keep, c, tracks):
    if c.get('_raw'):
        # 原音には切り口のフェードもリミッターも適用しない。
        raw=[]
        for i,path in enumerate(paths,1):
            out=d/f'処理済{i:02d}.wav'
            ff('-i',path,'-map','0:a:0','-af',f'aresample=48000,aformat=channel_layouts=mono,apad=pad_len={STEP-1},atrim=end_sample={keep[0][1]*STEP}','-c:a','pcm_s24le',out)
            raw.append(out)
        mix(raw,d.parent/'前.wav',True)
        return [stats(x) for x in raw+[d.parent/'前.wav']]
    import mastering
    tmp = d.parent/"測定用"
    tmp.mkdir(exist_ok=True)
    raw, balanced, final = [], [], []
    def render(pair):
        i,path=pair
        src=tmp/f"元{i}.wav"
        length=cut(path,src,keep,False,pad_tail=True)
        clean=src
        if c["ノイズ軽減"]:
            clean=tmp/f"軽減{i}.wav"
            if cut(path,clean,keep,True,pad_tail=True)!=length:
                stop("ノイズ処理で尺が変化しました")
        if c["話者音量揃え"]:
            processed=tmp/f"発話{i}.wav"
            mastering.balance(clean,processed,tracks[i-1],keep)
            clean=processed
        return src,clean,levels(clean),path,length
    with ThreadPoolExecutor(max_workers=2) as pool:
        cleaned=list(pool.map(render,enumerate(paths,1)))
    lengths=[x[-1] for x in cleaned]
    reference=-20 if c["音圧調整"] else statistics.median(x[2][0] for x in cleaned)
    peaks=[]
    for i,(src,clean,(loudness,peak),path,length) in enumerate(cleaned,1):
        raw.append(src)
        gain=reference-loudness if c["話者音量揃え"] else 0
        balanced.append(tmp/f"調整{i}.wav")
        volume(clean,balanced[-1],gain)
        peaks.append(peak+gain)
        final.append(d/f"処理済{i:02d}.wav")
    if max(lengths)-min(lengths)>=STEP:
        stop(f"実サンプル数が違います。自動補正せず停止 {lengths}")
    mix(raw,tmp/"前.wav")
    mix(balanced,tmp/"調整.wav")
    loud, peak = levels(tmp/"調整.wav")
    target = c["目標ラウドネス"]
    ceiling = c["ピーク上限"]
    gain = target-loud if c["音圧調整"] else 0
    if not c["音圧調整"] and max(peaks+[peak])>0:
        stop("話者音声が音割れするため停止。音圧調整を有効にしてください")
    mastering.limit(balanced,final,[gain]*len(paths),ceiling,c["音圧調整"])
    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(stats,raw+[tmp/"前.wav"]))


def background_ok(absolute, gap, loss):
    return absolute<=-60 or (absolute<=-50 and gap>=30 and (gap>=36 or loss<=3))


def report(d,names,before,after,target,ceiling):
    rows,checks=[],[]
    def add(name,x,y,unit,ok,why,sec):
        where="、".join(clock_text(t) for t in sec) if isinstance(sec,list) else clock_text(sec)
        rows.append([name,f"{x:.2f}",f"{y:.2f}",unit,"合格" if ok else "要確認",why,"—" if ok else where])
        if not ok:
            checks.append(f"切った後の時刻 {where}　{name}を確認してください。")
    for name,x,y in zip(names,before,after):
        add(name+" 声の大きさ",x[0],y[0],"LUFS",abs(y[0]-target+3)<=4,
            "左右に同じ音を置くと約3増えるため目標−3の前後4が目安",y[4])
        add(name+" ピーク",x[1],y[1],"dBTP",y[1]<=ceiling,f"音割れに備え、指定上限{ceiling}以下",y[4])
    def spread(data):
        values=[r[0] for r in data[:-1]]
        return max(values)-min(values)
    add("話者間の差",spread(before),spread(after),"LU",spread(after)<=2,
        "交代しても聞きやすいよう2以内が目安。小さい人の声を確認",min(after[:-1],key=lambda v:v[0])[4])
    add("全体の音量",before[-1][0],after[-1][0],"LUFS",abs(after[-1][0]-target)<=1,
        f"設定目標{target}の前後1。外れたら大きな音を確認",after[-1][4])
    add("全体のピーク",before[-1][1],after[-1][1],"dBTP",after[-1][1]<=ceiling,
        f"音割れに備え、指定上限{ceiling}以下",after[-1][4])
    noise_ok=True
    for name,x,y in zip(names+["全体"],before,after):
        g0,g1=round(x[3]-x[2],1),round(y[3]-y[2],1)
        loss=round(g0-g1,1)
        ok=background_ok(y[2],g1,loss)
        noise_ok &= ok
        why=("十分小さいため差の変化は判定外" if y[2]<=-60 else
             "声から十分離れています" if ok else "静かな所で持続音が目立つか確認")
        add(name+" 背景音",x[2],y[2],"dBFS",ok,why,y[5])
        add(name+" 声と背景音の差",g0,g1,"dB",ok,
            f"差が広いほど静か。処理後の差の変化 {(-loss):+.1f} dB（背景音と合わせて判定）",y[5])
    delta=round(after[-1][0]-target,1)
    if abs(delta)>1:
        checks.append(f"切った後の時刻 {clock_text(after[-1][4])}　目標より{abs(delta):.1f}だけ{'小さい' if delta<0 else '大きい'}です。音圧調整を有効にし、突出した音を確認して作り直してください。")
    if spread(after)>2:
        checks.append(f"切った後の時刻 {clock_text(after[-1][4])}　声の差が目安を{spread(after)-2:.1f}上回ります。話者音量揃えを有効にし、小さい人の録音を確認してください。")
    if after[-1][1]>ceiling:
        checks.append(f"切った後の時刻 {clock_text(after[-1][4])}　大きな音が上限を{after[-1][1]-ceiling:.1f}超えています。ピーク上限を下げて作り直してください。")
    title="仕上がりの音を確認してください。" if checks else "仕上がりの音量は目標どおりです。"
    summary=[("声の大きさはそろっています。" if spread(after)<=2 else "話者によって声の大きさに差があります。") if len(names)>1 else "話者は1人です。",
             "全体の音量は目標内です。" if abs(after[-1][0]-target)<=1 else "全体の音量は目標から外れています。",
             "音割れを避ける余裕があります。" if all(y[1]<=ceiling for y in after) else "大きな音に注意してください。",
             "背景音は数値上、目立ちにくい大きさです。" if noise_ok else "背景音が目立つ可能性があります。"]
    save(d/"判定.json",dict(names=names,before=before,after=after,rows=rows,summary=summary,checks=checks))
    actions=list(dict.fromkeys(x.replace("声と背景音の差","背景音") for x in checks))
    actions=[x.replace(' 背景音を確認してください。','の背景の音が大きめです。聴いて、気になれば直してください。') for x in actions]
    if not actions:actions=["試し聴きで切り口を確認してください。"]
    md=["# "+title,""]+["- "+x for x in actions]+[
        "","## 詳細","","".join(summary),"",
        "項目 | 処理前 | 処理後 | 単位 | 判定 | 理由 | 切った後の時刻",
        "---|---:|---:|---|---|---|---"]
    md+=[" | ".join(v.replace("|","／") for v in row) for row in rows]
    md+=["","処理前は同期した全編、処理後は編集後の音声です。話者別はモノラル、全体は左右に同じ音を置いた仕上がり.wav。音量とピークはffmpegの測定値です。",
         "背景音と声の目安は、10ミリ秒ごとの音の強さを小さい順に並べた10%と95%の位置（8kHz換算）。差は同じ尺度の声から背景音を引いた値です。両方を同じだけ上げても差は変わりません。",
         "背景音の判定はすべて目安。十分小さい−60以下は合格。それより大きいときは、静かな部分を守るため−50以下かつ声との差30以上。差が36未満なら相対的な悪化も3以内に抑えます。差が十分あれば小さな変動を問題にしません。",
         "無音が長いと背景音を過小評価し、話し続けると過大評価します。背景音の時刻は、代表値に近い静かな区間から長い順に最大5か所を選んだ試聴例です。編集で全体の音の分布と位置が変わると、選ぶ場所も変わります。声がこもる時はノイズ軽減を切って比べてください。"]
    (d/"判定表.md").write_text("\n".join(md)+"\n",encoding="utf8")
    print(title,*actions)
