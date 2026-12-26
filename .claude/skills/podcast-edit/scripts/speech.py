"""10msの特徴から話者別に発話を推定。圧縮した字幕の時計は区間ごとに元へ戻す。"""
from pathlib import Path
import math, re, difflib, itertools
import sound

def activity(feats):
    result=[]
    for db,z in feats:
        ref=sorted(db)[int(.95*len(db))]
        threshold=max(sound.floor(db)+8,ref-15)
        flags=[x>threshold and h<.32 for x,h in zip(db,z)]
        active=[sum(flags[i:i+10])>=4 for i in range(0,len(flags),10)]
        result.append(dict(reference=ref,threshold=threshold,runs=list(sound.spans(active))))
    gaps=list(sound.spans(not any(x) for x in zip(*(mask(r,len(feats[0][0])) for r in result))))
    return result,[[a/10,b/10] for a,b in gaps if b-a>=10]

def mask(track,size):
    flags=[False]*math.ceil(size/10)
    for a,b in track['runs']:
        flags[a:b]=[True]*(b-a)
    return flags

def padded(track,seconds):
    out=[]
    for a,b in track['runs']:
        i,j=max(0,a*6-12),min(int(seconds*sound.FPS+1e-6),b*6+18)
        if j<=i:continue
        if out and i<=out[-1][1]:out[-1][1]=j
        else:out.append([i,j])
    return out

def pack(path,track,seconds,folder,n):
    keep=padded(track,seconds)
    if not keep:return None,[]
    raw=folder/f'断片{n}.wav'
    out=folder/f'認識{n}.wav'
    sound.cut(path,raw,keep,False)
    sound.ff('-i',raw,'-af',f"volume={-20-track['reference']}dB,alimiter=limit=0.85:level=false:latency=true",'-ar','16000',out)
    return out,keep

def clean(rows,limit,counts):
    out=[]
    for n,row in enumerate(rows,1):
        a,b=row['start'],row['end']
        if not row['text'].strip() or a==b:
            counts['空または長さ0']+=1
            continue
        if not (-.5<=a<b<=limit+.5 and a<limit and b>0):
            sound.stop(f'字幕{n}件目の時刻が不正です（{sound.clock_text(a,3)}〜{sound.clock_text(b,3)}、音声{sound.clock_text(limit,3)}）。同じ回の字幕か確認してください')
        l,r=max(a,0),min(limit,b)
        counts['端を補正']+=int(l!=a or r!=b)
        words=[[w,max(l,x),min(r,y)] for w,x,y in row['words'] if w.strip() and max(l,x)<min(r,y)]
        out.append(dict(row,start=l,end=r,words=words))
    return out

def recognize(path,kind,prompt):
    if kind=='mlx_whisper':
        import mlx_whisper
        data=mlx_whisper.transcribe(str(path),path_or_hf_repo=recognize.source,
            language='ja',word_timestamps=True,condition_on_previous_text=False,verbose=None,
            compression_ratio_threshold=2.,no_speech_threshold=.5,initial_prompt=prompt)
        return [dict(start=s['start'],end=s['end'],text=s['text'].strip(),
                     words=[[w['word'].strip(),w['start'],w['end']] for w in s.get('words',[])]) for s in data['segments']]
    if kind=='faster_whisper':
        from faster_whisper import WhisperModel
        if not hasattr(recognize,'model'):
            recognize.model=WhisperModel(recognize.source,compute_type='int8',local_files_only=Path(recognize.source).is_dir())
        it,_=recognize.model.transcribe(str(path),language='ja',word_timestamps=True,
                                        condition_on_previous_text=False,initial_prompt=prompt)
        return [dict(start=s.start,end=s.end,text=s.text.strip(),words=[[w.word.strip(),w.start,w.end] for w in s.words or []]) for s in it]
    sound.stop('文字起こしソフトがありません。準備手順か字幕読み込みを確認してください')

def unpack(rows,keep,name):
    mapping=[]
    pos=0
    for a,b in keep:
        mapping.append((pos/sound.FPS,(pos+b-a)/sound.FPS,(a-pos)/sound.FPS))
        pos+=b-a
    for g in rows:
        parts={}
        for word,s,t in g['words'] or [[g['text'],g['start'],g['end']]]:
            # 断片の境界をまたぐ語は重なりが最大の区間だけに置く。
            a,b,shift=max(mapping,key=lambda x:min(x[1],t)-max(x[0],s))
            parts.setdefault(shift,[]).append([word,max(a,s)+shift,min(b,t)+shift])
        for shift,ws in parts.items():
            yield dict(start=ws[0][1],end=ws[-1][2],text=g['text'] if len(parts)==1 else ''.join(w[0] for w in ws),
                       words=ws if g['words'] else [],speaker=name)

def norm(g):
    return re.sub(r'[\W_]+','',g['text']).casefold() or g['text']

def repeats(rows,counts):
    out=[]
    for _,group in itertools.groupby(rows,key=lambda r:(r['speaker'],norm(r))):
        run=[]
        def emit():
            if len(run)<3:
                out.extend(run)
            else:
                counts['反復範囲']+=1
                counts['反復行']+=len(run)
                out.append(dict(run[0],end=max(g['end'] for g in run),text='【聞き取れなかった】',words=[],unclear=True,originals=[dict(g) for g in run]))
        for g in group:
            if run and g['start']>run[-1]['end']+1:
                emit();run=[]
            run.append(g)
        emit()
    return out

def merge(rows,counts):
    out=[]
    for g in sorted(rows,key=lambda x:x['start']):
        match=None
        for h in reversed(out):
            if h['start']<g['start']-30:break
            if h['speaker']==g['speaker'] or h.get('unclear') or g.get('unclear'):continue
            overlap=min(h['end'],g['end'])-g['start']
            if overlap<.6*min(h['end']-h['start'],g['end']-g['start']):continue
            if min(len(norm(h)),len(norm(g)))>=4 and difflib.SequenceMatcher(None,norm(h),norm(g)).ratio()>=.85:
                match=h;break
        if match:
            counts['漏れ重複']+=1
            if g['strength']<=match['strength']:continue
            out.remove(match)
        out.append(g)
    for g in out:g.pop('strength',None)
    return out

def individual(paths,m,folder,kind,prompt,counts):
    import sync
    aligned=sync.materialize(paths,folder/'同期用',m['同期'])
    rows=[]
    for i,(path,track) in enumerate(zip(aligned,m['話者活動'])):
        src,keep=pack(path,track,m['長さ'],folder,i)
        duration=sum(b-a for a,b in keep)/sound.FPS
        counts['認識秒'].append(round(duration,2))
        if not src:continue
        data=clean(recognize(src,kind,prompt),duration,counts)
        db,_=sound.features(path)
        for g in repeats(list(unpack(data,keep,path.stem)),counts):
            a=int(g['start']*100);b=math.ceil(g['end']*100)
            g['strength']=max(db[a:b],default=-120)-track['reference']
            rows.append(g)
    return merge(rows,counts)

def protect(events,rows):
    kept=[];suspect=[]
    for item in events:
        start,end,_,name,*_=item
        own=Path(name).stem
        if any(a<end and start<b for g in rows if own in g['speaker'].split('・')
               for _,a,b in (g['words'] or [['',g['start'],g['end']]])):
            suspect.append(item)
        else:kept.append(item)
    return kept,suspect
