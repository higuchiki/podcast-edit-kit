"""番号と発言の境界を確認できる一覧。時刻の基準は同期後の全員音声。"""
from pathlib import Path
import csv,re,math
from array import array
import sound

_NUMBERS=r'\d+(?:\s*[〜～~–—\-、,]\s*\d+)*'
_LINE=re.compile(r'(?:第?'+_NUMBERS+r'\s*行目?|行(?:番号)?\s*[:：]?\s*'+_NUMBERS+r'(?:行目)?)')

def has_line(text):
    return bool(_LINE.search(text or ''))

def clean_reason(text,segs=()):
    # 旧版の独立した先頭ラベルだけは外す。文中の参照は名詞句のまま残す。
    if not has_line(text):return text
    label=r'(?:[（(]'+_LINE.pattern+r'[）)]|'+_LINE.pattern+r'(?:[：:、]|\s+))'
    if not segs:
        text=re.sub(r'^\s*'+label+r'\s*(?![にでをはがのとから])(?=\S)', '', text)
    def phrase(m):
        ids=[int(n) for n in re.findall(r'\d+',m[0])]
        if max(ids)>=len(segs):return '該当する発言'
        times=display(segs[ids[0]]['start'])
        if len(ids)>1:times+='〜'+display(segs[ids[-1]]['end'])
        return '発言（'+times+'）'
    return _LINE.sub(phrase,text)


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
    a,b=round(s*sound.FPS)/sound.FPS,round(t*sound.FPS)/sound.FPS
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
    excerpts=[speaker+'「'+part.replace('\n',' ')+'」' for speaker,part in quotations(hits,a,b)]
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


def lists(d,rows,info,m,pauses,segs,quiet,public):
    content=[];gaps=[]
    for n,r in enumerate(rows,1):
        s,t,k,v,why=r
        a,b=round(s*sound.FPS),round(t*sound.FPS)
        inside=[(round(y*sound.FPS)-round(x*sound.FPS),j) for j,(x,y,*_) in enumerate(rows,1)
                if round(x*sound.FPS)<=a and b<=round(y*sound.FPS) and (round(x*sound.FPS)<a or b<round(y*sound.FPS))]
        owner=f'{public[min(inside)[1]-1]}番の範囲に含まれる' if inside and 'に含まれて' not in v else ''
        mark=quiet.get((s,t),'') if k in ('無音','発話の間') else '' 
        first,last,risk=info[tuple(r[:3])]
        duration=pauses.get((s,t)) if k in ('無音','発話の間') else None
        label=kind_label(m,k,s,t)
        prev,nxt=context(segs,s,t) if duration else ("","")
        item=[public[n-1],v,label,display(s),display(t),duration and round(duration,3),round((round(t*sound.FPS)-round(s*sound.FPS))/sound.FPS,3),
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


def current(rows,keep,total,public=None):
    """保持区間に照らした表示用の判定。印と編集履歴は変更しない。"""
    actual=[]
    if public is None:public=list(range(1,len(rows)+1))
    selected=[(round(r[0]*sound.FPS),round(r[1]*sound.FPS),n)
              for n,r in enumerate(rows,1) if r[3]=='切る']
    for i,(s,t,k,v,why) in enumerate(rows,1):
        a,b=max(0,round(s*sound.FPS)),min(total,round(t*sound.FPS))
        left=sum(max(0,min(y,b)-max(x,a)) for x,y in keep)
        verdict='戻した' if v=='戻した' else '候補'
        if b>a and not left:
            owners=[(y-x,n) for x,y,n in selected if n!=i and x<=a and b<=y
                    and (x<a or b<y or v!='切る' or n<i)]
            verdict=f'{public[max(owners)[1]-1]}番に含まれて切れている' if owners else '切れている' 
        elif 0<left<b-a:
            why='一部は別のカットで切れています。'+why
        actual.append([s,t,k,verdict,why])
    return actual


def excerpt(text,segs,limit=20,before=False):
    if len(text)<=limit:return text
    edge=len(text)-limit if before else limit
    cursor=0
    for g in segs:
        for word,_,_ in g.get('words',[]):
            word=word.strip()
            if not word:continue
            at=text.find(word,cursor)
            if at<0:continue
            cursor=at+len(word)
            if at<edge<cursor:
                edge=at if before else cursor
                break
        if cursor>=edge:break
    if before:return ('…' if edge else '')+text[edge:]
    return text[:edge]+('…' if edge<len(text) else '')


def quotations(segs,start,end):
    # 認識の行境界は語境界とは限らない。同じ人の連続した文だけつなぐ。
    out=[]
    prev=None
    for g in segs:
        if g['start']>=end or g['end']<=start:continue
        text=quote(g,start,end)
        if not text:
            prev=None
            continue
        who=g.get('speaker','')
        if (prev and out[-1][0]==who and 0<=round((g['start']-prev['end'])*sound.FPS)<=12
                and not out[-1][1].endswith(('。','！','？','!','?'))):
            out[-1]=(who,out[-1][1]+text)
        else:out.append((who,text))
        prev=g
    return out


def quote(g,start,end):
    """音と同じフレームで境界を比較する。部分引用を行全文に広げない。"""
    text=g['text']
    a,b=round(start*sound.FPS),round(end*sound.FPS)
    frame=lambda s:round(s*sound.FPS)
    if a>=b or frame(g['start'])>=b or frame(g['end'])<=a:return ''
    if a<=frame(g['start']) and frame(g['end'])<=b:return text.strip()
    words=g.get('words') or []
    if len(words)==1:
        _,s,t=words[0]
        return text.strip() if a<=frame(s)<frame(t)<=b else ''
    if not words:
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


def recording_ranges(model):
    """録音のある標本を巻き込まない側に丸める。"""
    if not model or not model.get('video_digest'):return {},[]
    starts=[x['pad'] for x in model['tracks']]
    ends=[x['pad']+round(x['length']*sound.RATE)+sum(v for _,v in x['changes']) for x in model['tracks']]
    total=model['frames']
    front=min(starts)//sound.STEP
    back=math.ceil(max(ends)/sound.STEP)
    empty={}
    if front:empty['録音前']=(0,front)
    if back<total:empty['録音後']=(back,total)
    mixed=[]
    if min(starts)<max(starts):mixed.append((front,math.ceil(max(starts)/sound.STEP)))
    if min(ends)<max(ends):mixed.append((min(ends)//sound.STEP,back))
    return empty,[(a,b) for a,b in mixed if a<b]


def requests(show,segs=None):
    """実際の文字列の位置を調べる。指定の解釈や音声認識の正否は決めない。"""
    import programs
    doc=programs.safe(show/'指示.md').read_text()
    section=re.search(r'^##\s*必ず残すもの[ \t]*\n(.*?)(?=^#|\Z)',doc,re.M|re.S)
    wanted=[]
    roles=[]
    if section:
        for line in re.sub('<!--.*?-->','',section[1],flags=re.S).splitlines():
            line=line.strip(' -*　')
            if not line or line=='未記入':continue
            if line.startswith('『') and line.endswith('』') and '「' in line:line=line[1:-1]
            # 引用の内部では区切らず、引用と並べて書いた説明も独立した指定にする。
            quoted=[]
            def save_quote(m):
                quoted.append(m[1])
                return f'\0{len(quoted)-1}\0'
            masked=re.sub(r'[「『“"]([^」』”"]+)[」』”"]',save_quote,line)
            for part in re.split(r'[、,，／/；;]|および|及び|それから|そして|(?<=\0)[とや]|[とや](?=[^、,，／/；;]*\0|最後の|最初の|冒頭の|締めの)',masked):
                ids=re.findall(r'\0(\d+)\0',part)
                if ids:
                    wanted.extend(quoted[int(n)] for n in ids)
                    continue
                x=part.strip()
                if not x:continue
                if re.search('あいさつ|挨拶|冒頭|最初|最後|終わり|締め|頭の|紹介|告知|掛け声|かけ声|合図|コーナー|タイトル|オープニング|エンディング|やりとり|くだり|部分|場面|説明|笑い|発言|時間|最終|前置き|決まり文句|名乗り|終盤|終わり方|呼びかけ|自己紹介|始まり|はじめの|あいづち|相づち|本題|キーワード|本編|の話|会話|決めぜりふ|呼び込み|口上|前半|後半|宣伝|セリフ|定番|トーク|質問|返事|お知らせ|クレジット',x):
                    roles.append(x)
                else:wanted.append(x)
    if segs is not None:
        # かぎ括弧つきで保存された説明も、字幕中に実在しない限り行で照合する。
        texts=[normal(g['text']) for g in segs if not g.get('注意')]
        found=[]
        for x in wanted:
            key=normal(x)
            if key and any(key in text for text in texts):found.append(x)
            else:roles.append(x)
        wanted=found
    return list(dict.fromkeys(wanted)),list(dict.fromkeys(roles))


def normal(text):
    import unicodedata
    return re.sub(r'[\W_]+','',unicodedata.normalize('NFKC',text).casefold())


def must_keep(show,config,segs,keep,selected=None):
    wanted,roles=requests(show,segs)
    selected=selected or {}
    norm=normal
    rules=[(x.strip(),False) for x in wanted if norm(x)]
    rules.extend((x,True) for k in ('冒頭の合図','終わりの合図') for x in config[k] if x)
    lines=[]
    def report(a,b):
        a,b=round(a*sound.FPS),round(b*sound.FPS)
        left=sum(max(0,min(y,b)-max(x,a)) for x,y in keep)
        dst=sum(max(0,min(y,a)-x) for x,y in keep)
        mark=('残っています（プレビュー '+sound.clock_text(dst/sound.FPS)+'）' if left and left==b-a else
              '一部が切れています。確認してください' if left else '残っていません。確認してください')
        return '編集用 '+sound.clock_text(a/sound.FPS)+'　'+mark
    for role in roles:
        if role not in selected and segs:
            lines.append('必ず残す「'+role+'」はまだ発言を選んでいません。文章の再確認が必要です。')
            continue
        indices=selected.get(role,[])
        if not indices:
            lines.append('必ず残す「'+role+'」は見つかりません。聴いて確かめてください。')
        for i in indices:
            g=segs[i]
            lines.append(f"必ず残す「{role}」　「{g['text']}」　"+report(g['start'],g['end']))
    for phrase,pattern in dict.fromkeys(rules):
        hits=[]
        for g in segs:
            if g.get('注意'):continue
            text=g['text']
            matches=re.finditer(phrase,text) if pattern else re.finditer(re.escape(norm(phrase)),norm(text))
            for hit in matches:
                if not hit[0]:continue
                l,r=hit.span()
                if pattern:l,r=len(norm(text[:l])),len(norm(text[:r]))
                ws=g.get('words') or []
                if len(ws)>1 and ''.join(norm(w) for w,_,_ in ws)==norm(text):
                    times=[(a,b) for w,a,b in ws for _ in norm(w)]
                    if l>=r:continue
                    a,b=times[l][0],times[r-1][1]
                else:a,b=g['start'],g['end']
                hits.append(report(a,b))
        lines.append('必ず残す「'+phrase+'」　'+(' ／ '.join(dict.fromkeys(hits)) if hits else '見つかりません。聴いて確かめてください。'))
    return lines


def brief_kept(lines):
    grouped={}
    for line in lines:
        title,sep,text=line.partition('」　')
        if not sep:
            grouped.setdefault(line,[])
            continue
        first,*rest=text.split(' ／ 編集用 ')
        grouped.setdefault(title+'」',[]).extend([first]+['編集用 '+s for s in rest])
    result=[]
    for title,items in grouped.items():
        if not items:
            result.append(title)
            continue
        missing=[s for s in items if '残っています（プレビュー ' not in s]
        if not missing:
            result.append(f'{title}は{len(items)}件すべて残っています。')
        else:
            result.append(f'{title}は{len(items)}件中{len(items)-len(missing)}件がすべて残っています。')
            result.extend(title+'　'+s for s in missing)
    return result
