"""補修は頭合わせ後の元フレームで保存。処理済みの原盤には書き込まない。"""
import math,re,statistics
import sound,sync
from sound import FPS,STEP,clock_text,stop,read


def frame(text):
    m=re.fullmatch(r'(\d+):([0-5]\d(?:\.\d+)?)',text)
    if not m:stop('補修時刻は分:秒で指定してください。')
    return round((60*int(m[1])+float(m[2]))*FPS)


def resolve(o,state,paths,previous,total):
    request=getattr(o,'repair',None)
    reset=getattr(o,'reset_repair',None)
    records=[dict(x) for x in state.get('補修',[])]
    if request:
        mode,name,left,right=request
        if mode not in ('プレビュー','正'):stop('どちらのタイムラインの時刻か確認してください。')
        matches=[p.name for p in paths if name in (p.name,p.stem)]
        if len(matches)!=1:stop('補修する話者を1人、音源名で確認してください。')
        if mode=='プレビュー' and not o.before:stop('まず一度書き出してください。')
        ranges=previous if mode=='プレビュー' else [(0,total)]
        a,b=frame(left),frame(right)
        if not 0<=a<b<=sum(y-x for x,y in ranges):stop('補修の開始・終了時刻を確認してください。')
        spans=[]
        pos=0
        for x,y in ranges:
            lo,hi=max(a-pos,0),min(b-pos,y-x)
            if hi>lo:spans.append([x+lo,x+hi])
            pos+=y-x
        records.append(dict(話者=matches[0],範囲=spans,有効=True))
    if reset is not None:
        if not 1<=reset<=len(records) or not records[reset-1]['有効']:stop('有効な補修番号を確認してください。')
        records[reset-1]['有効']=False
    if records:state['補修']=records
    result={}
    for x in records:
        if x['有効']:result.setdefault(x['話者'],[]).extend(x['範囲'])
    for name,spans in result.items():
        merged=[]
        for a,b in sorted(spans):
            if not 0<=a<b<=total:stop('補修範囲が音源外です。')
            if merged and a<=merged[-1][1]:merged[-1][1]=max(merged[-1][1],b)
            else:merged.append([a,b])
        result[name]=merged
    return result


def inspect(raw,processed,name):
    # 10ms窓。背景より10dB上、低めの交差率、処理後が12dB以上低い区間。
    db,z=sound.features(raw)
    after,_=sound.features(processed)
    floor=max(-55,sound.floor(db)+10)
    flags=[v>floor and .012<h<.24 and w<=-48 and v-w>=12 for v,h,w in zip(db,z,after)]
    found=[]
    for a,b in sound.spans(flags):
        if b-a>=12:found.append([b-a,name,a,b])
    return found


def generate(paths,source,d,m,c,total):
    if c.get('_raw'):
        import shutil
        for i in range(1,len(paths)+1):
            shutil.copy2(source/f'処理済{i:02d}.wav',d/f'補修用{i:02d}.wav')
        return dict(音量調整dB=[0]*len(paths),推定数=0,候補=[])
    aligned=sync.materialize(paths,d.parent/'補修同期',m.get('同期'))
    gains=[]
    found=[]
    for i,(p,src) in enumerate(zip(paths,aligned),1):
        master=source/f'処理済{i:02d}.wav'
        out=(d.parent if '_cloud' in c else d)/f'補修用{i:02d}.wav'
        if '_cloud' in c:
            gain=speech_gain(src,master)
        else:
            db,h=sound.features(src)
            post,_=sound.features(master)
            threshold=m['話者活動'][i-1]['threshold']
            ratios=[y-x for x,y,z in zip(db,post,h) if x>threshold and z<.32 and y>-50]
            gain=statistics.median(ratios) if ratios else sound.levels(master)[0]-sound.levels(src)[0]
        gains.append(round(gain,4))
        limit=10**((c['ピーク上限']-.65)/20)
        sound.ff('-i',src,'-map','0:a:0','-af',f'aresample=48000,aformat=channel_layouts=mono,volume={gain}dB,alimiter=limit={limit}:level=false:latency=true,apad=pad_len={STEP-1},atrim=end_sample={total*STEP}','-c:a','pcm_s24le',out)
        with out.open('rb') as f:
            if sound.pcm_data(f)[1]!=total*STEP*3:stop('補修用の長さが一致しません。')
        found.extend(inspect(out,master,p.name))
        if '_cloud' in c:sound.ff('-i',out,'-c:a','flac','-sample_fmt','s32',d/out.with_suffix('.flac').name)
    return dict(音量調整dB=gains,推定数=len(found),候補=sorted(found,key=lambda x:(-x[0],x[2],x[1])))


def blend(file,base,spans):
    # 指定内の両端8msだけを元の本編に滑らかにつなぐ。
    with file.open('r+b') as r,base.open('rb') as b:
        start=sound.pcm_data(r)[0]
        other=sound.pcm_data(b)[0]
        for a,z in spans:
            for pos,reverse in ((a*STEP,False),(z*STEP-384,True)):
                r.seek(start+3*pos)
                b.seek(other+3*pos)
                raw,main=r.read(1152),b.read(1152)
                r.seek(start+3*pos)
                for i in range(384):
                    v=(1-math.cos(math.pi*((383-i) if reverse else i)/383))/2
                    part=slice(3*i,3*i+3)
                    x,y=[int.from_bytes(buf[part],'little',signed=True) for buf in (raw,main)]
                    r.write(round(x*v+y*(1-v)).to_bytes(3,'little',signed=True))


def apply(file,patch,spans,keep):
    # 仕上がりの各つなぎ目には既存の8msフェードを維持する。
    with file.open('r+b') as dest,patch.open('rb') as src:
        out=sound.pcm_data(dest)[0]
        start=sound.pcm_data(src)[0]
        offset=0
        for l,r in keep:
            for a,b in spans:
                x,y=max(l,a)*STEP,min(r,b)*STEP
                if x>=y:continue
                dest.seek(out+3*(offset+x-l*STEP))
                src.seek(start+3*x)
                while x<y:
                    n=min(48000,y-x)
                    buf=bytearray(src.read(3*n))
                    if len(buf)!=3*n:stop('補修用の音が不足しています。')
                    for j in list(range(max(0,l*STEP+384-x)))+list(range(max(0,r*STEP-384-x),n)):
                        sl=slice(3*j,3*j+3)
                        gain=min(x+j-l*STEP,r*STEP-1-x-j)/384
                        buf[sl]=round(int.from_bytes(buf[sl],'little',signed=True)*gain).to_bytes(3,'little',signed=True)
                    dest.write(buf)
                    x+=n
            offset+=(r-l)*STEP


def describe(d,number=None,short=False):
    data=read(d/'補修.json')
    keep=read(d/'区間.json')['keep']
    def stamp(a,b):
        return clock_text(a,2)+'〜'+clock_text(b,2)
    def show(a,b):
        parts=[]
        pos=0
        for l,r in keep:
            if a<r and b>l:parts.append(stamp((pos+max(a,l)-l)/FPS,(pos+min(b,r)-l)/FPS))
            pos+=r-l
        return ('、'.join(parts) or 'カット内')+'（編集用 '+stamp(a/FPS,b/FPS)+'）'
    rows=data['指定']
    if number is not None and not 1<=number<=len(rows):stop('補修番号を確認してください。')
    lines=[]
    for n,x in enumerate(rows,1):
        if number is not None and n!=number:continue
        lines.append(f"補修{n}番　{x['話者']}　"+('適用' if x['有効'] else '戻した')+'　'+'、'.join(show(a,b) for a,b in x['範囲']))
    if number is not None:return lines
    if short:lines=[]
    if data['推定数']:
        rows=data['候補']
        lines.append(f"補修の候補は{data['推定数']}件です。声が小さく削られたかもしれない所です。音からの推定なので、聴いて確かめてください。")
        if short and len(rows)>3:lines.append('長い順に3件を示します。残りは一覧.mdにあります。')
        if not short and len(rows)<data['推定数']:lines.append('以前の出力で記録された分のみ表示します。')
        for _,name,a,b in (rows[:3] if short else rows):
            lines.append(name+'　'+show(a*FPS/100,b*FPS/100))
    return lines


def lock_outside(old_file,new_file,keep,old,new):
    """補修だけの変更ではミックスの再測定で指定外の標本が変わらないようにする。"""
    changes=set()
    for name in set(old)|set(new):
        changes.update(set(map(tuple,old.get(name,[]))) ^ set(map(tuple,new.get(name,[]))))
    with old_file.open('rb') as src,new_file.open('r+b') as out:
        offset,size=sound.pcm_data(src)
        start,n=sound.pcm_data(out)
        if size!=n or n!=6*STEP*sum(b-a for a,b in keep):stop('前回の仕上がりと長さが違います。')
        def restore(a,b):
            src.seek(offset+a*6)
            out.seek(start+a*6)
            left=(b-a)*6
            while left>0:
                buf=src.read(min(left,1048576))
                if not buf:stop('仕上がりの音を確認してください。')
                out.write(buf)
                left-=len(buf)
        pos=0
        for a,b in keep:
            cur=a
            for l,r in sorted(changes):
                if r<=cur or l>=b:continue
                if l>cur:restore((pos+cur-a)*STEP,(pos+l-a)*STEP)
                cur=min(b,r)
            if cur<b:restore((pos+cur-a)*STEP,(pos+b-a)*STEP)
            pos+=b-a


def speech_gain(raw,processed):
    # 既に頭合わせ・受信位置の検査済み。Resolveの再生遅れはここに入れない。
    def windows(path):
        buf=sound.ff('-i',path,'-ac','1','-ar','16000','-f','f32le','-').stdout
        samples=memoryview(buf).cast('f')
        for i in range(0,len(samples)-319,320):
            block=samples[i:i+320].tolist()
            yield 10*math.log10(max(1e-12,sum(map(float.__mul__,block,block))/320))
    values=[p-r for r,p in zip(windows(raw),windows(processed)) if p>=-45 and r>=-80]
    if len(values)<50:stop('補修用の音量を合わせる話し声が1秒に届きません。受取音を残して止めます。')
    return round(statistics.median(values),1)
