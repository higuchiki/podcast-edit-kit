"""現在のプレビューの半開区間を使う。境界の右側が次の音。"""
import hashlib,json
import repair,review,assets
from sound import FPS,read,digest,stop,clock_text

def pieces(keep,total):
    prev=pos=0
    for a,b in keep:
        if not prev<=a<b<=total:stop('時刻の対応が壊れています。')
        if prev<a:yield prev,a,pos,False
        yield a,b,pos,True
        pos+=b-a
        prev=b
    if prev<total:yield prev,total,pos,False

def translate(keep,total,mode,start,end):
    if mode not in ('正','プレビュー'):stop('編集用と試し聴き（プレビュー）のどちらの時刻ですか？')
    limit=total if mode=='正' else sum(b-a for a,b in keep)
    if not 0<=start<end<=limit:stop('その版の範囲内で、開始と終了を指定してください。')
    for a,b,p,on in pieces(keep,total):
        if mode=='プレビュー' and not on:continue
        shift=0 if mode=='正' else a-p
        l,r=max(a,start+shift),min(b,end+shift)
        if l<r:yield l,r,p+l-a if on else p,p+r-a if on else p

def neighbours(segs,point,keep,before=False):
    parts=[]
    for a,b in keep:
        l,r=(a,min(b,point)) if before else (max(a,point),b)
        if l>=r:continue
        for g in segs:
            if g.get('注意') and not g.get('unclear'):continue
            if g['end']<=l/FPS or g['start']>=r/FPS:continue
            if len(g.get('words',[]))==1:
                word,x,y=g['words'][0]
                if not l<=round(x*FPS)<round(y*FPS)<=r:continue
            part=review.quote(g,l/FPS,r/FPS)
            if not part:continue
            words=g.get('words') or [(g['text'],g['start'],g['end'])]
            hits=[(round(x*FPS),round(y*FPS)) for _,x,y in words if l<=round(x*FPS)<round(y*FPS)<=r]
            if not hits and len(words)>1:continue
            pos=(hits[-1][1] if before else hits[0][0]) if hits else (r if before else l)
            parts.append((abs(point-pos),review.excerpt(part,[g],32,before)))
    if not parts:return ''
    distance,text=min(parts,key=lambda p:p[0])
    return text if not before or distance<=3*FPS else ''

def reply(segs,end,keep):
    text=neighbours(segs,end,keep)
    return '直後に「'+text+'」が残ります。' if text else ''

def adjusted(segs,keep,total,mode,a,b):
    # カット済みのつなぎ目では、開始と終了を別々の側から引き戻す。
    pairs=[p for p in translate(keep,total,mode,a,b) if p[2]<p[3]]
    if not pairs:return None
    fixed=[a,b]
    for side,t in enumerate((pairs[0][0],pairs[-1][1])):
        options=[]
        for g in segs:
            for _,x,y in g.get('words',[]):
                l,r=round(x*FPS),round(y*FPS)
                if l<t<r:options.extend([l,r])
        if not options:continue
        # 等距離なら指定範囲を狭めず、語を丸ごと含める。
        edge=min(options,key=lambda f:(abs(t-f),-f if side else f))
        edge=max(0,min(total,edge))
        if mode=='プレビュー':edge=sum(max(0,min(edge,r)-l) for l,r in keep)
        fixed[side]=edge
    if fixed[0]>=fixed[1] or fixed==[a,b]:return None
    return tuple(fixed)


def sentence_option(segs,keep,total,mode,a,b):
    # 語へ合わせても、同じ文の端だけが半秒以内残る場合に限定。
    pairs=[p for p in translate(keep,total,mode,a,b) if p[2]<p[3]]
    start,end=pairs[0][0],pairs[-1][1]
    result=[a,b]
    for side,t in enumerate((start,end)):
        for g in segs:
            words=g.get('words',[])
            if not words:continue
            first=round(words[0][1]*FPS)
            for i,(word,_,y) in enumerate(words):
                if i<len(words)-1 and not word.rstrip().endswith(('。','！','？','!','?')):continue
                last=round(y*FPS)
                if first<t<last:
                    edge=(first,last)[side]
                    if abs(edge-t)<=FPS//2 and 0<=edge<=total:
                        if mode=='プレビュー':edge=sum(max(0,min(edge,r)-l) for l,r in keep)
                        result[side]=edge
                if i+1<len(words):first=round(words[i+1][1]*FPS)
    return tuple(result)


def partial_words(segs,l,r):
    return '、'.join(dict.fromkeys(w for g in segs for w,x,y in g.get('words',[])
        if any(round(x*FPS)<t<round(y*FPS) for t in (l,r))))

def stamp(n):return clock_text(n/FPS,3)

def cut_plan(o,d,segs,m,keep,total,mode,a,b):
    import guide,choices
    def preview(x,y):
        return [p for p in translate(keep,total,mode,x,y) if p[2]<p[3]]
    if not preview(a,b):stop('指定した範囲はすでに切れています。')
    options=[(a,b)]
    near=adjusted(segs,keep,total,mode,a,b)
    if near and preview(*near):
        options.append(near)
        phrase=sentence_option(segs,keep,total,mode,*near)
        if phrase not in options and sum(v-u for _,_,u,v in preview(*phrase))<sum(r-l for l,r in keep):
            options.append(phrase)
    extra=None
    # 直後の独立した発言だけを追加案にする。同じ発言の続きは返事とみなさない。
    end=preview(a,b)[-1][1]
    for l,r in keep:
        if r<=end:continue
        start=max(end,l)
        g=next((g for g in segs if not g.get('注意') and round(g['end']*FPS)>start and round(g['start']*FPS)<r),None)
        if not g:continue
        left,right=round(g['start']*FPS),round(g['end']*FPS)
        if start<=left<right<=r:
            finish=right if mode=='正' else sum(max(0,min(right,t)-s) for s,t in keep)
            if finish>b and (a,finish) not in options and sum(v-u for _,_,u,v in preview(a,finish))<sum(t-s for s,t in keep):
                extra=(a,finish)
                options.append(extra)
        break
    lines=['編集用（切る前の長さの版）とプレビュー（詰めた後）の時刻です。全員分を切ります。']
    actions=[]
    public=choices.numbers(o.before)
    for i,(x,y) in enumerate(options,1):
        parts=preview(x,y)
        spans=[(x,y)] if mode=='正' else [(l,r) for l,r,_,_ in parts]
        actions.append(spans)
        start,end=parts[0][0],parts[-1][1]
        risks=[]
        for n,r in enumerate(o.before['一覧']['カット'],1):
            reason=o.before.get('保留',{}).get(str(n))
            if reason and any(l<round(r[1]*FPS) and round(r[0]*FPS)<h for l,h in spans):
                risks.append(f'カット{public[n-1]}番と重なります。'+reason)
        deleted={}
        for l,r,u,v in parts:
            risk=review.inspect([l/FPS,r/FPS,'本人指定','候補'],segs,m)[2]
            if risk:risks.append('重なりの推定　'+risk)
            for who,q in review.quotations(segs,l/FPS,r/FPS):deleted.setdefault(who,[]).append(q)
            for g in segs:
                if g['start']*FPS>=r or g['end']*FPS<=l:continue
                if not g.get('words') and any(g['start']*FPS<t<g['end']*FPS for t in (l,r)):
                    risks.append('語の時刻がなく文字数による推定です')
            partial=partial_words(segs,l,r)
            if partial:risks.append('途中で切れる語　'+partial)
        original=(stamp(x)+'〜'+stamp(y) if mode=='正' else '、'.join(stamp(l)+'〜'+stamp(r) for l,r,_,_ in parts))
        title='直後の返事も一緒に切る' if (x,y)==extra else ('指定どおり','最も近い語の境目','文の端に残る短い部分も含める')[i-1]
        delta=(y-x)-(b-a)
        def length(f):
            v=f/FPS
            return (f'{v:.1f}' if abs(round(v,1)-v)<.001 else f'{v:.2f}')+'秒'
        change=('＋' if delta>0 else '−' if delta<0 else '±')+length(abs(delta))
        lines.append(f'案{i}　{title}　指定{length(b-a)}→{length(y-x)}（{change}）　編集用 {original} ／ プレビュー {stamp(parts[0][2])}〜{stamp(parts[-1][3])}')
        gone=' ／ '.join((who or '')+'「'+''.join(words)+'」' for who,words in deleted.items()) or '丸ごと消える語はありません'
        lines.append('消える言葉　'+gone+('　'+'、'.join(dict.fromkeys(risks)) if risks else ''))
        prior=neighbours(segs,start,keep,True)
        lines.append(('直前に残る言葉「'+prior+'」' if prior else '直前3秒に残る言葉なし')+'　'+(reply(segs,end,keep) or '直後に残る言葉なし'))
    lines=[line.replace('\n',' ') for line in lines]
    key=[str(o.episode),o.at,actions,lines,keep,o.config,[digest(d/name) for name in ('判断.json','編集履歴.json','文字起こし.json','選択.json','測定.json')]]
    codes=[hashlib.sha256(json.dumps([key,i],sort_keys=True).encode()).hexdigest()[:20] for i in range(len(actions))]
    if not o.accept_time:
        lines.append(('返事だけ残ると何に答えたか分かりにくくなります。' if extra else '')+('どの案で切りますか？ 番号で選んでください。' if len(actions)>1 else 'この内容でよければ「いいよ」と答えてください。'))
        lines.append('内部用　'+'　'.join(f'案{i} 確認番号 {token}' for i,token in enumerate(codes,1)))
        raise guide.Confirmation('\n'.join(lines))
    if o.accept_time not in codes:stop('前の確認と内容が違います。現在の位置を確認し直してください。')
    o.timed=actions[codes.index(o.accept_time)]


def plan(o,d,paths):
    import guide
    if not o.before:stop('先に一度書き出してください。')
    if any((o.cut,o.recut,o.restore,o.lower,o.reset_noise,o.cut_noise,o.confirm_overlap,o.shorten is not None,o.once,o.clear_once,o.reviewed,o.repair,o.reset_repair)):
        stop('時刻での変更は単独で指定してください。')
    if not assets.valid(d,'編集','区間.json'):stop('区間の記録を確認してください。')
    keep=read(d/'区間.json')['keep']
    m=read(d/'測定.json')
    total=assets.full_frames(m)
    segs=read(d/'文字起こし.json')
    op,mode,left,right=o.at
    a,b=repair.frame(left),repair.frame(right)
    if op=='切る':
        if o.speaker:stop('時刻でのカットは全員分です。話者を指定せずに確認してください。')
        return cut_plan(o,d,segs,m,keep,total,mode,a,b)
    pairs=list(translate(keep,total,mode,a,b))
    lines=['編集用（切る前の長さの版）と試し聴き・プレビュー（前に詰めた後）の位置です。']
    if o.speaker and op!='補修':stop('話者だけを切る操作ではありません。全員を切るか確認してください。')
    spans=[(a,b)] if mode=='正' else [(l,r) for l,r,_,_ in pairs]
    if op=='戻す':
        targets=[]
        items=guide.catalog(d)
        for x in items.values():
            if not x['selected']:continue
            l,r=x['a'],min(x['b'],total)
            # 試聴側では削除区間に長さがない。つなぎ目を含む指定だけ受ける。
            p=sum(max(0,min(l,t)-s) for s,t in keep)
            if not (l<b and a<r if mode=='正' else a<=p<b or p==b==sum(t-s for s,t in keep)):continue
            targets.append(x['label'])
            (o.reset_noise if x['group']=='雑音' else o.restore).append(x['n'])
        if not targets:stop('その範囲に切れ目がありません。編集用の時刻か番号で指定してください。')
        lines.append('指定にかかる次の番号を範囲全体で戻します。'+'、'.join(targets))
        pairs=[]
        for label in targets:
            x=items[label]
            pairs.extend(translate(keep,total,'正',x['a'],min(total,x['b'])))
    elif op=='補修':
        names=[p.name for p in paths if o.speaker in (p.name,p.stem)]
        if len(names)!=1:stop('補修する話者を1人指定してください。')
        o.repair=[mode,names[0],left,right]
        lines.append(names[0]+' のこの部分を処理前の音に戻します。')
    else:stop('切る・戻す・補修のどれかを指定してください。')
    for l,r,u,v in pairs:
        first,last,risk=review.inspect([l/FPS,r/FPS,'本人指定','候補'],segs,m)
        when=stamp(u)+'〜'+stamp(v) if u<v else 'カット済み（つなぎ目 '+stamp(u)+'）'
        lines.append(f'編集用 {stamp(l)}〜{stamp(r)} ／ プレビュー {when}　'+first[:48]+(' … '+last[:48] if last!=first else ''))
        if risk:lines.append('重なりの推定　'+risk)
    key=[str(o.episode),o.at,o.speaker,lines,keep,o.config,[digest(d/name) for name in ('判断.json','編集履歴.json','文字起こし.json','選択.json','測定.json')]]
    code=hashlib.sha256(json.dumps(key,sort_keys=True).encode()).hexdigest()[:20]
    if not o.accept_time:
        raise guide.Confirmation('\n'.join(lines+['この内容でよければ「いいよ」と答えてください。','確認番号 '+code]))
    if o.accept_time!=code:stop('前の確認と内容が違います。現在の位置を確認し直してください。')

def include(o,rows):
    o.timed_ids=set()
    for a,b in (o.snapshot or {}).get('指定時刻',[])+getattr(o,'timed',[]):
        row=next((r for r in rows if r[:3]==[a/FPS,b/FPS,'本人指定']),None)
        if not row:
            row=[a/FPS,b/FPS,'本人指定','候補','本人が時刻を確認']
            rows.append(row)
        if (a,b) in getattr(o,'timed',[]):o.timed_ids.add(id(row))

def coalesce(o,state):
    # 本人指定の候補だけを足して、その番号だけを続けて採用した場合。
    if len(o.history)<2 or not o.cut or o.cmd!='export':return
    base,mid=o.history[-2:]
    if mid['判断']!=o.judgment or base['判断']!=o.judgment[:len(base['判断'])]:return
    add=o.judgment[len(base['判断']):]
    if not add or any(x['種類']!='本人指定' or x['判定']!='候補' for x in add):return
    start=len(base['選択']['一覧']['カット'])
    new=mid['選択']['一覧']['カット'][start:]
    if len(new)!=len(add) or any(r[2]!='本人指定' for r in new) or set(o.cut)!=set(range(start+1,start+1+len(new))):return
    if any(base[k]!=mid[k] for k in ('今回だけ','判断条件')) or mid['今回だけ']!=o.overrides:return
    for key in ('採用','戻す','雑音','補修','指定時刻','直近の一括'):
        if base['選択'].get(key)!=mid['選択'].get(key):return
        if key!='採用' and state.get(key)!=mid['選択'].get(key):return
    if base['選択']['一覧']['カット']!=mid['選択']['一覧']['カット'][:start]:return
    if set(state['採用'])==set(mid['選択']['採用'])|set(o.cut):o.history.pop()
