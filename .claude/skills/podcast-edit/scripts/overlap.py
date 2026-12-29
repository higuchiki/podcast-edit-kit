"""別録りのかぶり判定。会話の判断は利用中のAIから順に受け、機械検算はこの中で行う。"""
from collections import Counter
import array,copy,hashlib,itertools,json,math,re,secrets,sys
from pathlib import Path
import assets,drp,sound,storage,timeline,submissions
from sound import FPS,stop,read,save,digest

DETECT=dict(voice_db=-42,join_frames=9,overlap_join_frames=36,min_overlap_frames=18,leak_corr=.5)
CHOICE=dict(min_mean_confidence=.55,max_per_episode=4)
MOVE=dict(pad_frames=15,gap_frames=2,max_shift_sec=5,max_residual_sec=.2)
STATE='かぶり判定.json'

def groups(mask,gap,minimum):
    out=[]
    for i,on in enumerate(mask):
        if not on:continue
        if out and i-out[-1][1]<=gap:out[-1][1]=i+1
        else:out.append([i,i+1])
    return [(a,b) for a,b in out if b-a>=minimum]

def envelope(path):
    samples=memoryview(sound.ff('-v','error','-i',path,'-ac','1','-ar','16000','-f','f32le','-').stdout).cast('f')
    out=array.array('d')
    for i in range(0,len(samples)-159,160):
        x=samples[i:i+160].tolist()
        out.append(10*math.log10(sum(map(float.__mul__,x,x))/160+1e-12))
    return out

def cyan(files,names,cut,total):
    """10ms窓で他話者の発話と前後の孤立を照合。音源やカットには書き込まない。"""
    if len(files)<2:return []
    db=[envelope(p) for p in files]
    flags=[bytearray() for _ in names]
    for row in zip(*db):
        peak=max(row)
        for v,x in zip(flags,row):v.append(x>-35 and x>peak-10)
    marks=[]
    def frac(v,a,b):
        q=v[max(0,a):b]
        return sum(q)/len(q) if q else 0
    for j,own in enumerate(flags):
        other=bytearray(map(any,zip(*(flags[:j]+flags[j+1:]))))
        for a,b in groups(own,15,8):
            if b-a>150 or max(db[j][a:b])< -18 or frac(other,a,b)<.7:continue
            if (frac(other,a-100,a)+frac(other,b,b+100))/2<.3:continue
            if max(frac(own,a-100,a),frac(own,b,b+100))>.5:continue
            l=max(0,round((a-10)*.6));r=min(total,round((b+10)*.6))
            if r<=l or any(l<y and x<r for x,y,*_ in cut):continue
            marks.append((l,r-l,'片側ミュート候補 '+names[j]+'　相手に重なる短い声（音は残しています）','Cyan'))
    return sorted(marks)

class Voice:
    def __init__(self,path,words,total):
        self.dc=DETECT
        self.words=words
        self.wav=memoryview(sound.ff('-v','error','-i',path,'-ac','1','-ar','12000','-f','s16le','-').stdout).cast('h')[:total*200]
        self.db=array.array('d')
        for i in range(0,len(self.wav)-199,200):
            x=self.wav[i:i+200].tolist()
            self.db.append(20*math.log10(math.sqrt(sum(map(int.__mul__,x,x))/200)/32768+1e-6))
        self.mask=bytearray(len(self.db))
        for a,b in self.chunks(0,len(self.db)):self.mask[a:b]=bytes([1])*(b-a)

    def chunks(self,a,b,join=None,minlen=3):
        a=max(0,a)
        return [(a+i,a+j) for i,j in groups((x>self.dc['voice_db'] for x in self.db[a:max(a,b)]),
            self.dc['join_frames'] if join is None else join,minlen)]

    def text(self,a,b):
        return ''.join(w for i,j,w in self.words if i<b and j>a)

def leak(x,y,a,b):
    # 符号をずらし、1係数64bitの整数乗算で全ラグの相互相関を求める。
    p=x.wav[a*200:b*200];q=y.wav[max(0,a*200-3000):b*200+3000]
    n=len(p);count=len(q)-n+1
    if n<600 or count<=1:return 0.
    def packed(values):
        return int.from_bytes(array.array('Q',(t+32768 for t in values)),'little')
    prod=packed(reversed(p))*packed(q)
    dots=memoryview((prod>>(64*(n-1))).to_bytes(8*len(q),'little')).cast('Q')
    e=sum(v*v for v in p);f=sum(v*v for v in q[:n])
    adj=(sum(p)+sum(q[:n])+32768*n)*32768
    best=0.
    for j in range(count):
        if j:
            l,r=q[j-1],q[j+n-1]
            f+=r*r-l*l;adj+=(r-l)*32768
        best=max(best,abs(dots[j]-adj)/math.sqrt(e*f+1e-9))
        if best>=DETECT['leak_corr']:break
    return best

def candidates(voices,keeps):
    out=[]
    for u,v in itertools.combinations(voices,2):
        x,y=voices[u],voices[v]
        for l,r in keeps:
            both=bytearray(map(int.__and__,x.mask[l:r],y.mask[l:r]))
            for i,j in groups(both,DETECT['overlap_join_frames'],18):
                if sum(both[i:j])<DETECT['min_overlap_frames']:continue
                a,b=l+i,l+j
                if leak(x,y,a,b)>=DETECT['leak_corr']:continue
                out.append(dict(a=a,b=b,pair=[u,v]))
    return [dict(c,no=i) for i,c in enumerate(sorted(out,key=lambda c:c['a']),1)]

def choose(answers, C, cc):
    """2回とも「ずらす」・自信の平均が基準以上の重なり（自信の高い順・上限まで）。戻り値 (選んだもの, 見送ったもの)"""
    by = {c["no"]: c for c in C}
    A = [{int(x["no"]): x for x in ans if int(x.get("no", -1)) in by} for ans in answers]
    picked, passed = [], []
    for no in sorted(set().union(*A)):
        xs = [a[no] for a in A if no in a and a[no].get("choice") != "残す"]
        if not xs:
            continue
        conf = round(sum(float(x.get("confidence") or 0) for x in xs) / len(A), 3)
        row = {**by[no], "confidence": conf, "choices": [x["choice"] for x in xs], "reason": xs[0].get("reason", "")}
        ok = len(xs) == len(A) and all("ずらす" in x["choice"] for x in xs) and conf >= cc["min_mean_confidence"]
        (picked if ok else passed).append(row)
    picked.sort(key=lambda r: -r["confidence"])
    return picked[:cc["max_per_episode"]], passed + picked[cc["max_per_episode"]:]


def _sec(t):
    m = re.findall(r"[\d.]+", str(t))
    return int((float(m[-2]) * 60 + float(m[-1])) * FPS) if len(m) > 1 else None


def _cut_at(v, lo, hi):
    """[lo, hi] で一番静かなフレーム（切る所）"""
    lo, hi = int(max(lo, 0)), int(hi)
    return lo if hi <= lo else lo + min(range(hi-lo+1),key=lambda i:v.db[lo+i])


def make_move(it, c, V, keeps, mc):
    """AI の答え1件 → 動かし方 dict。だめな理由があれば ValueError（案に入れない）。
    型A：{type, who, w:[a,b]（言葉のクリップ）, s:[b,c] か [c,a]（入れ替える自分の無音）, d}
    型B：{type, who, other, x（動かす人を切る素材フレーム）, z（相手を切る素材フレーム）, d}"""
    labs = list(V)
    m = next((x for x in labs if x == it.get("mover")), None)
    s, p = _sec(it.get("word_start")), _sec(it.get("place_after_end"))
    if m is None or s is None or p is None:
        raise ValueError("答えに人・時刻がない")
    o = next(x for x in labs if x != m)
    vm, vo, PAD = V[m], V[o], mc["pad_frames"]
    snap = lambda v, f, side: min((q[side] for q in v.chunks(f - 400, f + 400)), key=lambda x: abs(x - f), default=f)  # noqa: E731
    s, p = snap(vm, s, 0), snap(vo, p, 1)
    k = next((k for k in keeps if k[0] <= s < k[1]), None)
    if not k or not k[0] < p <= k[1]:
        raise ValueError("カットをまたぐ")
    if abs(s - c["a"]) > 600:
        raise ValueError("動かす言葉が重なりから離れすぎている")
    ph = next((q for q in vm.chunks(s - 5, min(s + 1200, k[1]), join=18) if q[1] > s), None)   # 続けて動く声（0.3秒未満の切れ目はつなぐ）
    if not ph:
        raise ValueError("動かす声が見つからない")
    q = ph[1]
    prev = max([e for _, e in vm.chunks(s - 400, s) if e <= s], default=s - PAD)
    x = _cut_at(vm, max(s - PAD, prev, k[0]), s - 1) if s - 1 > max(prev, k[0]) else max(prev, k[0])
    ov0 = sum(max(0, min(q, e) - max(s, b)) for b, e in vo.chunks(s - 900, q + 900))
    if str(it.get("scope", "")).startswith("一"):
        nx = min([b for b, _ in vm.chunks(q, q + 400) if b >= q], default=q + 2 * PAD)
        y = min(_cut_at(vm, q, min(q + PAD, nx - 1, k[1] - 1)) + 1, k[1])
        gap = min([b for b, _ in vo.chunks(p, p + 400) if b >= p], default=p + 120) - p
        d = int(round(p + max(0, min((gap - (q - s)) / 2, 12)) - s))
        hole = [y, y + d] if d > 0 else [x + d, x]
        if d == 0 or hole[0] < k[0] or hole[1] > k[1]:
            raise ValueError("動かす先がカットをまたぐ")
        if vm.chunks(*hole, minlen=1):
            raise ValueError("動かす先に自分の別の言葉がある")
        mv = {"type": "A", "who": m, "other": o, "w": [x, y], "s": hole, "d": d}
        own = [[s + d, q + d]]
        rest = vo.chunks(s + min(d, 0) - 900, q + max(d, 0) + 900)
    else:
        d = p + mc["gap_frames"] - s
        if d <= 0:
            raise ValueError("後ろへ送る形になっていない")
        nx = min([b for b, _ in vo.chunks(p, p + 600) if b >= p], default=p + 2 * PAD)
        z = min(_cut_at(vo, p, min(p + PAD, nx - 1, k[1] - 1)) + 1, k[1])
        if z <= x:
            raise ValueError("先の人の言葉の終わりが、動かす言葉より前")
        mv = {"type": "B", "who": m, "other": o, "x": x, "z": z, "d": d}
        own = [[s + d, q + d]]
        rest = [[b + (d if b >= z else 0), e + (d if b >= z else 0)] for b, e in vo.chunks(s - 900, q + 900)]
    ov1 = sum(max(0, min(q1, e) - max(s1, b)) for s1, q1 in own for b, e in rest)
    if abs(d) > mc["max_shift_sec"] * FPS:
        raise ValueError(f"動かす量が大きすぎる（{d / FPS:+.2f}秒）")
    if ov0 <= 0 or (mv["type"] == "A" and ov1 > mc["max_residual_sec"] * FPS) or ov1 >= ov0:
        # 送る型は、先の人が言い終えた後の元からの重なり（次の相づち等）が残ってよい。減っていれば可
        raise ValueError(f"動かしても重なりが減らない（{ov0 / FPS:.2f}→{ov1 / FPS:.2f}秒）")
    if mv["type"] == "B" and max(0, p - (s + d)) > 0:
        raise ValueError("先の人の言葉が終わる前に始まる")
    for lab, f in cut_points(mv):
        if k[0] < f < k[1] and in_voice(V[lab], f):
            raise ValueError(f"切る所（{lab} {mmss(f)}）が声の途中")
    return {**mv, "no": c["no"], "voice": [s, q], "after_voice_end": p, "words": vm.text(s, q)[:40], "place_after": vo.text(p - 60, p)[-12:],
            "overlap_before": ov0, "overlap_after": ov1, "confidence": c["confidence"], "reason": it.get("reason") or c["reason"]}


def cut_points(mv):
    """この案で新しく切る所 [(話者, 素材フレーム)]"""
    if mv["type"] == "A":
        return [(mv["who"], f) for f in sorted({*mv["w"], *mv["s"]})]
    return [(mv["who"], mv["x"]), (mv["other"], mv["z"])]


def in_voice(v, f):
    """素材フレーム f で切ると声の途中になるか（切れ目の両隣のフレームがどちらも声）"""
    return 0 < f < len(v.db) and v.db[f - 1] > v.dc["voice_db"] and v.db[f] > v.dc["voice_db"]


def span(mv):
    """案が触る素材の範囲（案どうしが重ならないかを見る）"""
    f = [x for _, x in cut_points(mv)] + mv["voice"] + [mv["after_voice_end"]]
    return min(f), max(f)



def _split(rows, f):
    out = []
    for r in rows:
        if r["s"] < f < r["e"]:
            out += [{**r, "e": f}, {**r, "s": f, "rec": r["rec"] + f - r["s"]}]
        else:
            out.append(dict(r))
    return out


def apply_moves(rows, moves):
    """編集用の並び rows に案を反映した並び。型A＝言葉と隣の無音の入れ替え、型B＝x／z から後ろを d 送る"""
    out = {lab: [dict(r) for r in rs] for lab, rs in rows.items()}
    for mv in moves:
        for lab, f in cut_points(mv):
            out[lab] = _split(out[lab], f)
        if mv["type"] == "A":
            (w0, w1), (s0, s1) = mv["w"], mv["s"]
            back = -(w1 - w0) if mv["d"] > 0 else (w1 - w0)
            for r in out[mv["who"]]:
                if w0 <= r["s"] and r["e"] <= w1:
                    r["rec"] += mv["d"]
                elif s0 <= r["s"] and r["e"] <= s1:
                    r["rec"] += back
        else:
            for lab, f in ((mv["who"], mv["x"]), (mv["other"], mv["z"])):
                for r in out[lab]:
                    if r["s"] >= f:
                        r["rec"] += mv["d"]
    return out



def ct_mapper(moves):
    """正の位置 → かぶりほどき版の位置（送る所より後ろは送った分だけ後ろ）"""
    th = [(min(m["x"], m["z"]), m["d"]) for m in moves if m["type"] == "B"]
    return lambda f: f + sum(d for t, d in th if f >= t)



def voice_set(w,meta):
    rows=read(w/'文字起こし.json')
    out={}
    for src in meta['sources']:
        name=src['label']
        words=[]
        for g in rows:
            if g.get('注意') or g['speaker']!=name:continue
            for text,a,b in g['words'] or [(g['text'],g['start'],g['end'])]:
                words.append((round(a*FPS),round(b*FPS),text))
        out[name]=Voice(w/src['file'],words,meta['frames'])
    return out

def usable(t,total,count):
    mask=bytearray(total)
    for tr in t['children'][1:1+count]:
        for a,n,_,_ in drp.spans(tr):
            for i in range(a,a+n):mask[i]+=1
    return groups((n==count for n in mask),0,1)

def safe_moves(state,how,voices,keeps,total):
    chosen=[];skips=[]
    for i,c in enumerate(state['picked'],1):
        try:
            item=next((h for h in how if h['q']==i),None)
            if not item:raise ValueError('移動先なし')
            if item.get('choice')=='残す':raise ValueError('残す判断：'+item['reason'])
            pair={lab:voices[lab] for lab in c['pair']}
            move=make_move(item,c,pair,keeps,MOVE)
            a,b=span(move)
            if b>=total or not any(l<=a and b<=r for l,r in keeps):
                raise ValueError('切る案・補修・終端に重なる')
            if any(v.chunks(a,b,minlen=1) for lab,v in voices.items() if lab not in pair):
                raise ValueError('ほかの話者の声に重なる')
            if any(a<=q and p<=b for p,q in map(span,chosen)):raise ValueError('ほかの案と重なる')
            if move['type']=='B' and any(in_voice(v,move['z']) for lab,v in voices.items() if lab not in pair):
                raise ValueError('ほかの人の声の途中')
            chosen.append(move)
        except (ValueError,OverflowError,IndexError) as err:skips.append([c['no'],str(err)])
    return sorted(chosen,key=lambda m:m['voice'][0]),skips

def layout(main,meta,moves):
    """正から独立した複製上で、全素材フレームを一度ずつ配置する。"""
    t=copy.deepcopy(main)
    sources=meta['sources'];count=len(sources);total=meta['frames']
    names=[s['label'] for s in sources]
    rows={name:[] for name in names}
    for j,tr in enumerate(t['children'][1:-1]):
        for a,n,start,path in drp.spans(tr):
            rows[names[j%count]].append(dict(s=a,e=a+n,rec=a,track=j,path=path,start=start,
                color=tr['colors'].get(a,tr['base'])))
        tr['children']=[];tr['colors']={}
    # 送る型では対話に参加していない人と映像も、先の人の切れ目で後ろへ送る。
    rows=apply_moves(rows,moves)
    for m in moves:
        if m['type']!='B':continue
        for name in names:
            if name in (m['who'],m['other']):continue
            rows[name]=_split(rows[name],m['z'])
            for row in rows[name]:
                if row['s']>=m['z']:row['rec']+=m['d']
    end=total+sum(m['d'] for m in moves if m['type']=='B')
    for i,name in enumerate(names):
        cursor=0
        for r in sorted(rows[name],key=lambda r:r['s']):
            assert r['s']==cursor and r['e']>cursor and r['track']%count==i,'かぶり版の素材欠落・重複'
            cursor=r['e']
        assert cursor==total
        last=0
        for r in sorted(rows[name],key=lambda r:r['rec']):
            a,b,j=r['s'],r['e'],r['track']
            assert r['rec']>=last and r['rec']+b-a<=end,'かぶり版の位置'
            last=r['rec']+b-a
            tr=t['children'][j+1]
            offset=sources[i]['offset'] if r['path'].suffix=='.mp3' else 0
            timeline.put(tr,r['rec'],timeline.clip(r['path'],total+offset,a+offset,b-a),b-a)
            tr['colors'][r['rec']]=r['color']
        assert last==end
    video=t['children'][0]
    shifts=[m for m in moves if m['type']=='B']
    if video['children'] and shifts:
        a,n,start,p=next(drp.spans(video))
        size=video['children'][0]['media_references']['DEFAULT_MEDIA']['available_range']['duration']['value']
        video['children']=[]
        l=delta=0
        for m in shifts+[dict(z=total,d=0)]:
            r=m['z']
            timeline.put(video,l+delta,timeline.clip(p,size,start+l,r-l),r-l)
            l=r;delta+=m['d']
    for tr in t['children']:tr.pop('_end',None)
    mapper=ct_mapper(moves)
    used=set()
    for mark in t['markers']:
        field=mark['marked_range']['start_time']
        field['value']=mapper(field['value']);used.add(field['value'])
    for i,m in enumerate(moves,1):
        at=m['voice'][0]
        r=next(r for r in rows[m['who']] if r['s']<=at<r['e'])
        new=r['rec']+at-r['s']
        f=min(new,mapper(at-1)+1)
        dur=max(new+m['voice'][1]-at-f,1)
        while f in used:f+=1
        assert f<end,'かぶりの印の空き不足'
        used.add(f)
        note=f"{m['who']} {m['d']/FPS:+.2f}秒。{m['reason']}。重なり {m['overlap_before']/FPS:.2f}→{m['overlap_after']/FPS:.2f}秒"
        t['markers'].append(dict(name=f'かぶりほどき {i}',note=note[:200],color='GREEN',marked_range=timeline.span(f,min(end-f,dur))))
    t['markers'].sort(key=lambda m:m['marked_range']['start_time']['value'])
    return t

def signature(w,d,meta):
    h=hashlib.sha256(repr((DETECT,CHOICE,MOVE)).encode())
    for name in [meta['title']+'.otio','配置.json','文字起こし.json']+[s['file'] for s in meta['sources']]:
        p=d/name if (d/name).is_file() else w/name
        raw=p.read_bytes()
        if name==meta['title']+'.otio':
            # タイムラインの名前と _cut の音の有無だけの違いで、前の版の判定をやり直させない。
            label=lambda s:('"name": '+json.dumps(s,ensure_ascii=False)).encode()
            raw=raw.replace(label(meta['title']+timeline.EDIT),label(meta['title']),1)
            raw=re.sub(rb'(_cut",\s*"enabled": )true',rb'\1false',raw)
        h.update(hashlib.sha256(raw).hexdigest().encode())
    return h.hexdigest()

def cached(w):
    if not (w/STATE).exists():return {}
    if not assets.valid(w,'かぶり',STATE):stop('かぶり判定の記録が変わっています。')
    return read(w/STATE)

def current(w,d,meta):
    cache=cached(w)
    if not cache or signature(w,d,meta)!=cache['key']:return None
    return cache.get('moves') if cache.get('方式')==2 or cache.get('moves') else None

PAGE=8
PAGE_BYTES=4800

def substantive(text):
    text=re.sub(r'[\W_]+','',text)
    return len(text)>=3 and not re.fullmatch(r'(?:うん+|うーん|はい|ええ|へえ|ああ|なるほど|そうそう|そうですね|そうだね|たしかに|確かに|わかる|そうなんだ|そうなんですね|あー|ふん|ほう|はは)+',text)

def begin(key,items,voices):
    selected=[]
    for c in items:
        a,b=c['a'],c['b']
        if len(items)>300 and not all(substantive(voices[n].text(a,b)) for n in c['pair']):continue
        context={}
        for name,v in voices.items():
            # 発話が重なる部分の前後は最も近い発言を各1つ残す。
            chunks=v.chunks(a-900,b+900)
            before=[x for x in chunks if x[1]<=a]
            after=[x for x in chunks if x[0]>=b]
            middle=[x for x in chunks if x[0]<b and a<x[1]]
            if middle:middle=[(middle[0][0],middle[-1][1])]
            context[name]=[[l/FPS,r/FPS,v.text(l,r)[:60]] for l,r in before[-1:]+middle+after[:1]]
        selected.append(dict(c,context=context))
    state=dict(key=key,items=selected,answers=[],partial=[],方式=2,全件=len(items))
    if not selected:state['moves']=[]
    return state

def question(c,j):
    return json.dumps(dict(問=j,no=c['no'],話者=c['pair'],範囲=[c['a']/FPS,c['b']/FPS],文脈=c['context']),ensure_ascii=False,separators=(',',':'))

def page(state):
    how=bool(state.get('picked'))
    start=len(state.get('how',[])) if how else len(state['partial'])
    rows=[]
    size=0
    for c in (state['picked'] if how else state['items'])[start:start+PAGE]:
        size+=len(question(c,start+len(rows)+1).encode())+1
        if rows and size>PAGE_BYTES:break
        rows.append(c)
    return rows

STALE='編集が変わったため、判定し直していません。必要なら「かぶりを見直して」と頼んでください。'

def display(o,w,d,meta,keep,moves):
    # 判定の適用は current の完全一致だけ。以下は以前の確認箇所を案内するための照合。
    state=cached(w)
    if not state:return
    index='かぶり照合.json'
    def basis(folder,layout):
        files=['文字起こし.json']+[s['file'] for s in layout['sources']]
        return [state['key'],layout['frames'],[s['label'] for s in layout['sources']],
                [digest(folder/f if (folder/f).is_file() else w/f) for f in files]]
    if state.get('方式')!=2 or 'moves' not in state:
        o.overlap_note=o.overlap_list=STALE
        return
    if moves is not None:
        save(d/index,basis(d,meta))
        valid=None
    else:
        prior=read(w/index) if (w/index).exists() and assets.valid(w,'編集',index) else None
        if not prior or prior[0]!=state['key']:
            old=read(w/'配置.json')
            prior=basis(w,old) if signature(w,w,old)==state['key'] else None
            if prior:save(d/index,prior)
        valid=set()
        if prior and prior==basis(d,meta):
            count=len(meta['sources'])
            spans=usable(next(drp.plans(d,meta['title'],count,{},{}))[1],meta['frames'],count)
            valid={c['no'] for c in state['items'] if any(a<=c['a'] and c['b']<=b for a,b in spans)}
    o.overlap_note=summary(state,keep,False,valid)
    o.overlap_list=summary(state,keep,True,valid)

def summary(state,keep=None,full=False,valid=None):
    seen=len(state['items'])
    total=state['全件']
    reasons=Counter()
    checks={}
    if seen and len(state['answers'])==2:
        by=[{r['no']:r for r in turn} for turn in state['answers']]
        chosen={r['no'] for r in state['picked']}
        for c in state['items']:
            n=c['no']
            if n in chosen:continue
            votes=[turn[n] for turn in by]
            move=sum('ずらす' in v['choice'] for v in votes)
            if move==0:reason='両方とも移動不要'
            elif move==1:reason='2回の判断が不一致'
            elif round(sum(v['confidence'] for v in votes)/2,3)<CHOICE['min_mean_confidence']:reason='確かさ不足'
            else:reason='1回に動かす件数を超えた'
            reasons[reason]+=1
            if move:checks[n]=reason
    for n,why in state.get('skips',[]):
        if why.startswith('残す判断：'):
            reasons['そのまま残すことを選択']+=1
        else:
            reasons['安全に動かせない']+=1
            checks[n]='安全に動かせない'
    moved=len(state['moves'])
    if moved:first=f'かぶりほどき版の対象が決まりました。移動は{moved}件です。'
    else:
        why=('安全に動かせると判断できた所がない' if checks else
             '確認の対象になる重なりがない' if not seen else '動かす必要のある所がなかった')
        first='かぶりほどき版は作っていません。'+why+'ためです。'
    lines=[first,f'重なり{total}件のうち{seen}件を文字と時刻から判定しました。音は聴いていません。']
    if total>seen:lines.append(f'両方に相づち以外の3文字以上の言葉がない{total-seen}件を対象から外しました。')
    if valid is not None:
        skipped=len(checks.keys()-valid)
        checks={i:r for i,r in checks.items() if i in valid}
        lines=[STALE,'前の判定は文字と時刻によるもので、音は聴いていません。']
        if moved:lines.append('前のかぶりほどき版の移動は今回の版には適用していません。')
        if skipped:lines.append(f'前の確認箇所のうち{skipped}件は今の配置で照合できません。')
        reasons.clear()
    if checks:
        lines.append(f'聴いて確認してほしい所は{len(checks)}件です。編集用は切る前、プレビューは詰めた後の時刻です。')
        for c in sorted((r for r in state['items'] if r['no'] in checks),key=lambda r:r['a'])[:None if full else 3]:
            a,b=c['a'],c['b']
            clock=lambda x:sound.clock_text(x/FPS,2)
            preview=lambda x:sum(max(0,min(x,r)-l) for l,r in keep) if keep is not None else x
            x,y=preview(a),preview(b)
            at=clock(x)+'〜'+clock(y) if x<y else 'カット内（つなぎ目 '+clock(x)+'）'
            lines.append(f"編集用 {clock(a)}〜{clock(b)} ／ プレビュー {at}　{checks[c['no']]}")
        if not full and len(checks)>3:lines.append('続きは同じ回の「作業/一覧.md」にあります。')
    if reasons and full:lines.append('動かさなかった理由　'+'、'.join(f'{r} {n}件' for r,n in reasons.items()))
    return '\n'.join(lines)

def prompt(o,state):
    if 'moves' in state:
        file=o.work/'区間.json'
        print(summary(state,read(file)['keep'] if file.exists() else None))
        print('判定終了。同じ素材と録画指定で書き出してください。')
        return
    q=state.get('picked')
    start=len(state.get('how',[])) if q else len(state['partial'])
    rows=page(state)
    print('受付',state['token'],'動かし方' if q else f"場所選び {len(state['answers'])+1}/2",
          f"{start+1}〜{start+len(rows)}件目／全{len(q or state['items'])}件")
    submissions.announce(o,state['token'])
    for j,c in enumerate(rows,start+1):print(question(c,j))

def accept(state,rows):
    how=bool(state.get('picked'))
    field='q' if how else 'no'
    start=len(state.get('how',[]))
    expected=set(range(start+1,start+1+len(page(state)))) if how else {c['no'] for c in page(state)}
    if not isinstance(rows,list) or len(rows)!=len(expected):raise ValueError
    for r in rows:
        if not isinstance(r,dict) or type(r[field])!=int or r[field] not in expected or not isinstance(r.get('reason',''),str):raise ValueError
        expected.remove(r[field])
        if not how:
            if r['choice'] not in ('残す','ずらす','片方を消す','ずらす＋片方を消す','両方切る') or type(r['confidence']) not in (float,int) or not 0<=r['confidence']<=1:raise ValueError
        elif r.get('choice')=='残す' or ('mover' not in r and r.get('reason','').strip()):
            if not r['reason'].strip() or any(k in r for k in ('mover','scope','word_start','place_after_end')):raise ValueError
            r['choice']='残す'
        elif r['scope'] not in ('一言','送る') or r['mover'] not in state['picked'][r['q']-1]['pair'] or any(not re.fullmatch(r'\d+:[0-5]\d(?:\.\d+)?',r[k]) for k in ('word_start','place_after_end')):raise ValueError
    if how:
        state.setdefault('how',[]).extend(rows)
        return len(state['how'])==len(state['picked'])
    state['partial'].extend(rows)
    if len(state['partial'])==len(state['items']):
        state['answers'].append(state['partial'])
        state['partial']=[]
        if len(state['answers'])==2:
            state['picked'],_=choose(state['answers'],state['items'],CHOICE)
            if not state['picked']:state['moves']=[]
    return False

def run(o):
    w=o.work
    if o.profile.get('場所')!='別々':stop('かぶりほどきは別々の場所で収録した回に限ります。')
    if not assets.valid(w,'編集','配置.json') or not assets.valid(w,'字幕','文字起こし.json'):stop('先にこの回を書き出してください。')
    meta=read(w/'配置.json')
    if len(meta['sources'])<2:stop('話者が2人以上の回で使います。')
    name=meta['title']+'.otio'
    if not assets.valid(w,'編集',name):stop('編集用の記録が変わりました。')
    for s in meta['sources']:
        if not assets.valid(w,'音源' if s['file'].startswith('処理済') else '編集',s['file']):stop('話者の音声を再確認してください。')
    key=signature(w,w,meta)
    state=cached(w)
    keeps=usable(next(drp.plans(w,meta['title'],len(meta['sources']),{},{}))[1],meta['frames'],len(meta['sources']))
    if o.submit:
        if state.get('方式')!=2 or state.get('key')!=key or 'moves' in state or state.get('token')!=o.submit:stop('古い判定です。現在の区切りを取り直してください。')
        rows=submissions.receive(o,state['token'])
        from review import has_line
        if any(isinstance(x,dict) and isinstance(x.get('reason'),str) and has_line(x['reason']) for x in rows):
            stop('未受理です。行番号を使わず理由だけを書き直して、同じ区切りを再提出してください。')
        try:how=accept(state,rows)
        except (ValueError,TypeError,KeyError):stop('この区切りの全番号を1回ずつ提出してください。動かし方には各問の指定か残す理由が必要です。未受理です。')
        if how:
            state['moves'],state['skips']=safe_moves(state,state['how'],voice_set(w,meta),keeps,meta['frames'])
    elif state.get('key')==key and state.get('方式')==2:
        return prompt(o,state)
    else:
        voices=voice_set(w,meta)
        state=begin(key,candidates(voices,keeps),voices)
    state['token']=secrets.token_hex(10)
    with storage.stage(w,'かぶり') as stage:save(stage/STATE,state)
    prompt(o,state)
