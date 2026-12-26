"""番号と発言の境界を確認できる一覧。時刻の基準は同期後の全員音声。"""
from pathlib import Path
import csv,re,math
from array import array
import sound

def display(x):
    minutes,tenths=divmod(round(max(0,x)*10),600)
    return f'{minutes}:{tenths/10:04.1f}'

def flag(text):
    s=re.sub(r'[\W_ー〜～っッ]+','',text)
    if not s or re.fullmatch(r'(?:笑い声|笑い|拍手|笑|爆笑|大笑い|[wｗWＷ]+|[あはふへほひハヘフホヒア]{3,})+',s):
        return '笑い・非発言の可能性'
    if re.search(r'(.)\1{4,}',s) or re.fullmatch(r'(.{1,4})\1{3,}',s):
        return '文字の反復'
    return ''

def original(track,t):
    sample=round(t*48000)-track['pad']
    if sample<0:return '録音前'
    for at,delta in track['changes']:
        if sample<at:break
        if delta>0 and sample<at+delta:return '補正の無音'
        sample-=delta
    return display(sample/48000) if sample<=track['length']*48000 else '録音後'

def inspect(row,segs,m):
    s,t,k=row[:3]
    a,b=round(s*30)/30,round(t*30)/30
    hits=[g for g in segs if g['start']<b and g['end']>a]
    words=set()
    sounds=set()
    for g in hits:
        dest=words if not g.get('注意') and any(x<b and a<y for _,x,y in
            (g.get('words') or [('',g['start'],g['end'])])) else sounds
        dest.update(g['speaker'].split('・'))
    for (name,_),track in zip(m['素材'],m['話者活動']):
        if any(x/10<b and a<y/10 for x,y in track['runs']):
            sounds.add(Path(name).stem)
    spoken=words|sounds
    risk=''
    if len(spoken)>1 or '不明' in spoken or (spoken and k in ('無音','発話の間')):
        risk=' ／ '.join(label+'（'+'、'.join(sorted(names))+'）' for label,names in
                       [('字幕の言葉あり',words),('音のみ',sounds-words)] if names)
    if risk and row[3]=='切る':
        row[3]='候補'
        print("番号指定を反映する前の判定：",k,display(s),risk,'確認待ちの候補に変更')
    # リスク判定は従来どおり。表示だけ、丸めた区間に入る文字・語に絞る。
    excerpts=[]
    for g in hits:
        part=quote(g,a,b)
        if part:excerpts.append(g['speaker']+'「'+part.replace('\n',' ')+'」')
    first=excerpts[0] if excerpts else '該当字幕なし'
    last=excerpts[-1] if excerpts else '該当字幕なし'
    return first,last,risk

def times(m,s,t):
    tracks=(m.get('同期') or {}).get('tracks',[])
    return [original(x,s)+'〜'+original(x,t) for x in tracks] or [display(s)+'〜'+display(t)]*len(m['素材'])

def edge(model,s,t):
    if not model or not model.get('video_digest'):return ''
    tracks=model['tracks']
    if s*sound.RATE<min(x['pad'] for x in tracks):return '録音前'
    if t*sound.RATE>max(x['pad']+round(x['length']*sound.RATE)+sum(v for _,v in x['changes']) for x in tracks):
        return '録音後'
    return ''


def recorded(zoom,model,s,t):
    """切る区間のうち、映像の黒い余白を除く。20msごと、左右のどちらかのピークを使う。"""
    offset=model['video_pad']/sound.FPS
    a=max(0,round(s*sound.FPS)/sound.FPS-offset)
    b=round(t*sound.FPS)/sound.FPS-offset
    if b<=a:return False
    raw=sound.ff('-v','error','-xerror','-ss',str(a),'-t',str(b-a),'-i',zoom,
                 '-map','0:a:0','-ac','2','-ar','16000','-f','s16le','-').stdout
    block=320*2
    data=array('h',raw)
    threshold=32768*10**(-45/20)
    hits=0
    for i in range(0,len(data),block):
        samples=data[i:i+block]
        if max(samples)>threshold or min(samples)<-threshold:
            hits+=len(samples)//2
            if hits>=3200:return True
    return False


def kind_label(m,kind,start,end):
    if kind in ('無音','発話の間'):
        return edge(m.get('同期'),start,end) or kind
    return kind


def context(segs,s,t):
    def snippet(g,tail):
        if not g:return '—'
        text=g['text'].replace('\n',' ')
        if len(text)>18:text='…'+text[-17:] if tail else text[:17]+'…'
        return g['speaker']+'「'+text+'」'
    before=max((g for g in segs if g['end']<=s and not g.get('注意')),key=lambda g:g['end'],default=None)
    after=min((g for g in segs if g['start']>=t and not g.get('注意')),key=lambda g:g['start'],default=None)
    return snippet(before,True),snippet(after,False)


def quiet_voices(d,paths,pauses):
    """処理済みの48kHzモノラル24bit PCM。20msのRMSが−45dBFSを超えた窓を話者別に数える。"""
    result={}
    block=sound.RATE//50
    # 32bitに広げた標本の二乗和でRMSを比較。20ms未満の端数は数えない。
    limit=block*(2**31)**2*10**(-45/10)
    for n,path in enumerate(paths,1):
        with (d/f'処理済{n:02d}.wav').open('rb') as f:
            base,size=sound.pcm_data(f)
            for s,t in pauses:
                a,b=(round(u*sound.FPS)*sound.STEP for u in (s,t))
                if not 0<=a<b<=size//3:sound.stop('間の範囲と処理済み音声の長さを確認してください')
                f.seek(base+a*3)
                hit=0
                for i in range(a,b-block+1,block):
                    raw=f.read(block*3)
                    if len(raw)!=block*3:sound.stop('処理済み音声が途中で終わっています')
                    # 下位にゼロを足し、符号付き32bitに広げる（Macはリトルエンディアン）。
                    wide=bytearray(block*4)
                    for j in range(3):wide[j+1::4]=raw[j::3]
                    samples=memoryview(wide).cast('i')
                    if sum(x*x for x in samples)>limit:
                        if not hit:first=i
                        hit+=1
                        if hit>=10:
                            result.setdefault((s,t),[]).append(path.stem+' '+sound.clock_text(first/sound.RATE,2))
                            break
    return {k:'、'.join(v) for k,v in result.items()}


def lists(d,rows,info,m,pauses,segs,quiet):
    content=[];gaps=[]
    for n,r in enumerate(rows,1):
        s,t,k,v,why=r
        a,b=round(s*30),round(t*30)
        inside=[(round(y*30)-round(x*30),j) for j,(x,y,*_) in enumerate(rows,1)
                if round(x*30)<=a and b<=round(y*30) and (round(x*30)<a or b<round(y*30))]
        owner=f'{min(inside)[1]}番の範囲に含まれる' if inside and 'に含まれて' not in v else ''
        mark=quiet.get((s,t),'') if k in ('無音','発話の間') else '' 
        first,last,risk=info[tuple(r[:3])]
        duration=pauses.get((s,t)) if k in ('無音','発話の間') else None
        label=kind_label(m,k,s,t)
        prev,nxt=context(segs,s,t) if duration else ("","")
        item=[n,v,label,display(s),display(t),duration and round(duration,3),round((round(t*30)-round(s*30))/30,3),
              first,last,risk or 'なし',why,*times(m,s,t),prev,nxt,mark,owner]
        (gaps if duration else content).append(item)
    gaps.sort(key=lambda r:-r[5])
    for filename,items in [('内容の候補',content),('間の候補',gaps)]:
        with (d/(filename+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.writer(f)
            w.writerow(['番号','判定','種類','切る前の開始','切る前の終了','元の長さ（分:秒）','詰める長さ（分:秒）',
                        '消える最初の発言','消える最後の発言','声の重なり（推定）','理由',*['原録音 '+p for p,_ in m['素材']],'前の発言','後の発言','小さい声や音あり','包含関係'])
            for r in items:
                gap=sound.clock_text(r[5],2) if r[5] is not None else ''
                w.writerow([*r[:5],gap,sound.clock_text(r[6],2),*r[7:]])


def current(rows,keep,total):
    """保持区間に照らした表示用の判定。印と編集履歴は変更しない。"""
    actual=[]
    selected=[(round(r[0]*sound.FPS),round(r[1]*sound.FPS),n)
              for n,r in enumerate(rows,1) if r[3]=='切る']
    for i,(s,t,k,v,why) in enumerate(rows,1):
        a,b=max(0,round(s*sound.FPS)),min(total,round(t*sound.FPS))
        left=sum(max(0,min(y,b)-max(x,a)) for x,y in keep)
        verdict='戻した' if v=='戻した' else '候補'
        if b>a and not left:
            owners=[(y-x,n) for x,y,n in selected if n!=i and x<=a and b<=y
                    and (x<a or b<y or v!='切る' or n<i)]
            verdict=f'{max(owners)[1]}番に含まれて切れている' if owners else '切れている' 
        elif 0<left<b-a:
            why='一部は別のカットで切れています。'+why
        actual.append([s,t,k,verdict,why])
    return actual


def quote(g,start,end):
    """音と同じフレームで境界を比較する。部分引用を行全文に広げない。"""
    text=g['text']
    a,b=round(start*sound.FPS),round(end*sound.FPS)
    frame=lambda s:round(s*sound.FPS)
    if a>=b or frame(g['start'])>=b or frame(g['end'])<=a:return ''
    if a<=frame(g['start']) and frame(g['end'])<=b:return text.strip()
    words=g.get('words') or []
    if len(words)<=1:
        # 語時刻なしの字幕では、判断の時刻への写像と同じ文字数按分。
        left,right=(words[0][1:] if words else (g['start'],g['end']))
        if not text or right<=left:return ''
        step=(right-left)/len(text)
        edges=[frame(left+i*step) for i in range(len(text)+1)]
        return ''.join(c for c,s,t in zip(text,edges,edges[1:]) if a<=s and t<=b and s<b and t>a).strip()
    included=[i for i,(word,s,t) in enumerate(words)
              if word.strip() and a<=frame(s)<b and a<frame(t)<=b]
    if not included:return ''
    lo,hi=included[0],included[-1]
    # 本文に繰り返しがあっても前から対応を取る。欠落時は範囲外を引用しない。
    spans=[]
    cursor=0
    for token,_,_ in words:
        token=token.strip()
        at=text.find(token,cursor)
        if at<0:return ''
        cursor=at+len(token)
        spans.append((at,cursor))
    first=spans[lo-1][1] if lo else 0
    last=spans[hi][1] if hi+1<len(words) else len(text)
    return text[first:last].strip()


def first_remaining(segs,keep):
    """両端をまたぐ語を除外し、時刻は試し聴きの先頭から数える。"""
    elapsed=0
    unknown=''
    for a,b in keep:
        start,end=a/sound.FPS,b/sound.FPS
        hits=[]
        for g in segs:
            if g['end']<=start or g['start']>=end:continue
            unclear=g.get('unclear') or g['text'].strip(' 【】「」')=='聞き取れなかった'
            if g.get('注意') and not unclear:continue
            words=g.get('words') or [(g['text'],g['start'],g['end'])]
            part=[(w,s) for w,s,t in words if start<=s<t<=end and w.strip()]
            if part:
                excerpt=quote(g,start,end)
                if excerpt:hits.append((part[0][1],excerpt,unclear))
        for at,text,unclear in sorted(hits,key=lambda hit:hit[0]):
            when=display(elapsed/sound.FPS+at-start)
            if unclear:
                if not unknown:unknown=f'最初に残る発言（切った後の時刻 {when}）は聞き取れなかったため、'
                continue
            if unknown:return unknown+f'次に読める発言（切った後の時刻 {when}）は「{text}」です。'
            return f'最初に残る発言（切った後の時刻 {when}）「{text}」'
        elapsed+=b-a
    return unknown+'次に読める発言も確認できません。' if unknown else '最初に残る発言は字幕から確認できません。'
