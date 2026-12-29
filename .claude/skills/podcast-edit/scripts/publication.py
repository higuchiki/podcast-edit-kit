"""公開前の確認と録り直し。記録は回の作業内、選択は本人の回答だけ。"""
from collections import defaultdict
from difflib import SequenceMatcher
import re
import review
from sound import read,stop,FPS

WHY={'個人情報':'住所・連絡先などを本人が公開してよいか',
     '不在者':'その場にいない人の私生活を本人が公表してよいか',
     '取引未発表':'取引先・金額・発表時期が公開できる内容か',
     '内緒':'内緒・使用を控える発言の意図と対象がどこまでか',
     '傷つける表現':'人や会社への強い決めつけで傷つけるおそれがないか',
     '事実不一致':'前後で異なる数字・日付・名前のどちらが正確か'}
DISCLAIMER='0件でも、問題が無いという意味ではないため、公開前にご自身でもお確かめください。'

def hints(rows,start,end):
    # 前の区間も索引に含める。頻出する語だけで候補にはしない。
    index=defaultdict(list)
    texts={}
    def seconds(t):
        m,s=t.split(':')
        return int(m)*60+float(s)
    for j,row in enumerate(rows[:end]):
        text=review.normal(row[3])
        if len(text)<6:continue
        keys=set(text[i:i+4] for i in range(len(text)-3))
        if j>=start:
            possible=set(i for key in keys for i in index[key][-12:])
            pairs=[]
            for i in possible:
                if seconds(row[1])-seconds(rows[i][1])<=15:continue
                same=SequenceMatcher(None,texts[i],text,autojunk=False)
                if same.find_longest_match().size>=6 or same.ratio()>=.65:
                    pairs.append((same.ratio(),i))
            for _,i in sorted(pairs,reverse=True)[:5]:
                print('録り直しの手がかり（未判定）',*rows[i][:4],'↔',*row[:4])
        texts[j]=text
        for key in keys:index[key].append(j)

def collect(o,state,part,rows,segs):
    valid={int(r[0]) for r in part}
    visible={int(r[0]) for r in rows if int(r[0])<=max(valid)}
    def span(s):
        if not re.fullmatch(r'[0-9]+(?:-[0-9]+)?',s):raise ValueError('範囲は行番号または先頭-末尾で指定してください')
        a,*tail=map(int,s.split('-'))
        b=tail[0] if tail else a
        if not (a<=b and a in visible and b in visible) or any(i not in visible for i in range(a,b+1)):
            raise ValueError('読んだ発言の範囲だけ指定してください')
        return [a,b]
    for item in o.notice:
        fields=item.split(':')
        if len(fields) not in (2,3) or fields[1] not in WHY:raise ValueError('知らせの分類を確認してください')
        ab=span(fields[0])
        if ab[1] not in valid:raise ValueError('今回の対象行で終わる知らせを指定してください')
        ref=span(fields[2]) if len(fields)==3 else None
        if fields[1]=='事実不一致' and (not ref or ref[1]>=ab[0]):raise ValueError('食い違う前の発言も指定してください')
        notice=[ab,fields[1],ref]
        entries=state.setdefault('知らせ',[])
        if notice not in entries:entries.append(notice)
    for arg in o.retakes:
        group=[span(x) for x in arg.split(',')]
        if len(group)<2 or group[-1][-1] not in valid:raise ValueError('録り直しは今回の行を含む2回以上を時刻順に指定してください')
        groups=state.setdefault('録り直し',[])
        related=[g for g in groups if any(ab in g for ab in group)]
        if len(related)>1:raise ValueError('別々の組を一緒にできません')
        if related:group=sorted(related[0]+[ab for ab in group if ab not in related[0]])
        if any(segs[b[0]]['start']-segs[a[1]]['end']<=15 for a,b in zip(group,group[1:])):
            raise ValueError('近い言い直しは失敗の個別確認へ進めてください')
        if related:groups[groups.index(related[0])]=group
        else:groups.append(group)

def bounds(ab,segs):
    rows=segs[ab[0]:ab[1]+1]
    return round(min(x['start'] for x in rows)*FPS),round(max(x['end'] for x in rows)*FPS)

def describe(ab,segs):
    a,b=bounds(ab,segs)
    text=' ／ '.join(g['speaker']+'「'+g['text']+'」' for g in segs[ab[0]:ab[1]+1])
    return review.display(a/FPS)+'〜'+review.display(b/FPS)+' '+text

def notice_count(notes):
    return f'出すと困る話の知らせは{len(notes)}件です。'+DISCLAIMER

def report(progress,state,segs):
    notes=progress.get('知らせ',[])
    groups=progress.get('録り直し',[])
    choices=state.get('公開確認',{})
    lines=['## 公開前に確かめる所（編集用の時刻）',notice_count(notes)]
    for i,(ab,kind,ref) in enumerate(notes,1):
        label=f'知らせ{i}番'
        action=choices.get(label,'未確認')
        lines.append(f'{label}（{action}） {describe(ab,segs)}　{WHY[kind]}。')
        if ref:lines.append('照合先　'+describe(ref,segs))
    if notes:lines.append('「知らせ1番を切って」「知らせ1番は問題ない」「知らせ1番を戻して」のように頼めます。')
    if groups:lines.append('## 録り直し（編集用の時刻）')
    for i,group in enumerate(groups,1):
        label=f'録り直し{i}組'
        take=choices.get(label)
        lines.append(label+'　'+(f'{take}回目を使用中。「{label}を戻して」で全て戻せます。' if take else 'どちらを使いますか？' if len(group)==2 else 'どれを使いますか？'))
        for j,ab in enumerate(group,1):
            lines.append(f'{j}回目　'+describe(ab,segs)[:105])
    return '\n'.join(lines)

def apply(o,state,rows,extra,segs):
    progress=o.progress
    notes=progress.get('知らせ',[])
    groups=progress.get('録り直し',[])
    answers=dict(state.get('公開確認',{}))
    change=getattr(o,'resolve_notice',None) or getattr(o,'use_take',None)
    if change and not o.before:stop('先に書き出して番号を本人に確認してください。')
    if o.before and o.history and o.cmd!='undo':
        old=o.history[-1].get('区切り.json',{})
        if any(old.get(k,[])!=progress.get(k,[]) for k in ('知らせ','録り直し')):
            if change:stop('確認対象が変わりました。先に再出力して新しい番号を確認してください。')
            answers={}
    if change:
        if any(getattr(o,k,None) for k in ('cut','recut','restore','lower','cut_noise','reset_noise','at','repair','shorten','accept_time')):
            stop('公開確認と録り直しの回答は、他の編集指定と分けてください。')
        is_note=bool(o.resolve_notice)
        number,value=change
        if not number.isdecimal() or not 1<=int(number)<=len(notes if is_note else groups):stop('表示された番号を指定してください。')
        i=int(number)
        label=f'知らせ{i}番' if is_note else f'録り直し{i}組'
        if value=='戻す':answers.pop(label,None)
        elif is_note and value in ('切る','済み'):answers[label]=value
        elif not is_note and value.isdecimal() and 1<=int(value)<=len(groups[i-1]):answers[label]=int(value)
        else:stop('知らせは切る・済み・戻す、録り直しは使う回の番号か戻すを指定してください。')
    if notes or groups:state['公開確認']=answers
    else:state.pop('公開確認',None)
    protected=[];selected=[];o.publish_marks=[]
    def add(ab,cut,tag):
        a,b=bounds(ab,segs)
        if b<=a:stop('発言の長さが1コマ未満です。')
        o.publish_marks.append((a,b,tag))
        if cut:
            if any(g['start']<b/FPS-.5/FPS and g['end']>a/FPS+.5/FPS and not ab[0]<=j<=ab[1] for j,g in enumerate(segs)):
                stop('別の発言と重なります。自動で広げず、編集画面で確かめてください。')
            selected.append((a,b))
        else:protected.append((a,b))
    for i,(ab,_,ref) in enumerate(notes,1):
        add(ab,answers.get(f'知らせ{i}番')=='切る',f'確認{i}')
        if ref and not any(ref==other[0] for other in notes):protected.append(bounds(ref,segs))
    for i,group in enumerate(groups,1):
        take=answers.get(f'録り直し{i}組')
        for j,ab in enumerate(group,1):add(ab,take and j!=take,f'録り直し{i}-{j}')
    if any(a<y and x<b for a,b in selected for x,y in protected):
        stop('残す発言と重なります。どちらを残すか確認してください。')
    o.publish_cuts=selected
    o.publish_text=report(progress,state,segs)
    if not o.publish_marks:return
    def intersects(r):
        a,b=[round(t*FPS) for t in r[:2]]
        return any(a<y and x<b for x,y in protected+selected)
    for n,r in enumerate(rows,1):
        if not intersects(r):continue
        if n in state['採用']:stop('公開確認か録り直しと重なります。先に対象の番号を確認してください。')
        if r[3]=='切る':r[3]='候補'
        if n in state['反映']:state['反映'].remove(n)
        state['保留'][str(n)]='公開確認または録り直しの対象'
    if any(intersects(r) for r in extra):stop('雑音の指定が確認対象に重なります。')
    extra.extend([a/FPS,b/FPS,'本人指定','切る','本人の選択'] for a,b in selected)

def joins(o,keep,segs):
    if not o.publish_cuts:return
    remain=[g for g in segs if any(round(g['start']*FPS)<y and x<round(g['end']*FPS) for x,y in keep)]
    lines=['つなぎ目の前後（残った発言）']
    for a,b in sorted(o.publish_cuts):
        left=next((g['text'] for g in reversed(remain) if round(g['end']*FPS)<=a),'冒頭')
        right=next((g['text'] for g in remain if round(g['start']*FPS)>=b),'末尾')
        lines.append(review.display(a/FPS)+'　'+left+' → '+right)
    o.publish_text+='\n'+'\n'.join(lines)
