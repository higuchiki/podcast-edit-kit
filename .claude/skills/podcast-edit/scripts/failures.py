"""発言の全員照合。初回の候補提出と、切り口を見た後の回答を区別する。"""
import re,hashlib,json
from pathlib import Path
import review,storage,submissions
from sound import read,stop,digest,FPS

KINDS=('言い直し','口頭の指示','中断','段取り')
STYLE=('足踏み','言葉待ち','脱線','冗長','テンポ','フィラー')

def hints(rows):
    last={}
    for i,t,name,text,*_ in rows:
        clean=review.normal(text)
        if name and name!='不明' and '・' not in name:
            m,s=t.split(':')[-2:]
            at=int(m)*60+float(s)
            if name in last:
                j,prev,earlier=last[name]
                if 0<=at-earlier<=6 and len(clean)>=2 and clean[:2]==prev[:2]:
                    print('言い直しの手がかり（要確認）',j,i,name)
            last[name]=i,clean,at
        if re.search(r'(.{2,10})[、。…\s]+(?:えっと|いや|あの)?[、。…\s]*\1',text):
            print('行内の繰り返し（要確認）',i)

def enabled(show,kind):
    rules={}
    for line in re.sub('<!--.*?-->','',(show/'指示.md').read_text(),flags=re.S).splitlines():
        m=re.fullmatch(r'\s*(?:[-*]\s*)?自動カット[：:]\s*(失敗全部|言い直し|口頭の指示|中断|段取り)\s*[=＝]\s*(切る|候補だけ|切らない)\s*',line)
        if m:rules[m[1]]=m[2]
    return rules.get(kind,rules.get('失敗全部','切る'))=='切る'

def pending(state,items):
    return next((i for i,x in enumerate(items) if x['種類'] in KINDS and str(i) not in state.get('個別確認',{})),None)

def facts(row,segs,m):
    a,b=[round(t*FPS)/FPS for t in row[:2]]
    hit=[i for i,g in enumerate(segs) if g['start']<b and a<g['end']]
    extra=set()
    long_voice=False
    for (file,_),track in zip(m['素材'],m['話者活動']):
        name=Path(file).stem
        def missing(j):
            l,r=max(a,j/10),min(b,(j+1)/10)
            # 持ち込み字幕は先頭が主話者。併記された声はその人の字幕で覆えた時だけ除く。
            return l<r and not any(name==segs[i]['speaker'].split('・')[0] and segs[i]['start']<r and l<segs[i]['end'] for i in hit)
        for x,y in track.get('heard',track['runs']):
            if any(missing(j) for j in range(max(x,int(a*10)),min(y,int(b*10)+1))):
                extra.add(name)
                break
        for x,y in track.get('clear',track['runs']):
            streak=0
            for j in range(max(x,int(a*10)),min(y,int(b*10)+1)):
                streak=streak+1 if missing(j) and j/10>=a and (j+1)/10<=b else 0
                if streak>=15:
                    long_voice=True
                    extra.add(name)
                    break
    for x,y,*rest in m.get('雑音',[]):
        if a<y and x<b:extra.add('雑音候補')
    return a,b,hit,sorted(extra),long_voice

def check(o,state,items,validate,write):
    d=o.work
    if not state or state['受付番号'] or len(state['受付'])!=state['区間数']:stop('先に全区間を確認してください')
    i=pending(state,items)
    if i is None:
        if o.submit:stop('受け取り済みです')
        print('失敗の個別確認は完了です。書き出せます。')
        return
    if o.add or o.head or o.carry:stop('個別確認は単独で指定してください')
    segs=read(d/'文字起こし.json')
    m=read(d/'測定.json')
    x=items[i]
    a,b,hit,extra,long_voice=facts(validate(x,segs),segs,m)
    checkfiles={n:digest(d/n) for n in ['区切り.json','判断.json']}
    token=hashlib.sha256(json.dumps([checkfiles,digest(d/'測定.json'),i]).encode()).hexdigest()[:24]
    if not o.submit:
        print('失敗の個別確認',x['種類'],review.display(a),review.display(b),'受付番号',token)
        submissions.announce(o,token)
        print('字幕外の音の検出',extra or 'なし','範囲内の行',hit)
        before=[j for j,g in enumerate(segs) if g['end']<=a][-2:]
        after=[j for j,g in enumerate(segs) if g['start']>=b][:3]
        for j in before+hit+after:
            g=segs[j]
            print('範囲内' if j in hit else '前' if j in before else '後',j,g['speaker'],g['start'],g['end'],g['text'],g.get('注意',''))
            if j in hit:print('消える部分',j,review.quote(g,a,b) or '文字なし')
        print('聴く人向けか収録の都合か？ 消える全員の言葉に本題の情報があるか？ 後の発言は省いても通じるか？ 音はプログラムが判定します。')
        return
    ans=submissions.receive(o,token)
    if not isinstance(ans,dict) or ans.get('判断') not in ('切る','候補','狭める'):stop('未受理です。切る／候補／狭めるを指定してください')
    if ans['判断']=='狭める':
        if (d/'編集履歴.json').exists():stop('登録済みの範囲は候補に留めてください')
        try:
            new=dict(x)
            for key in ('開始行','終了行','開始文字','終了文字'):new[key]=ans[key]
            if not all(type(new[k])==int for k in ('開始行','終了行')):raise ValueError
            left,right=validate(new,segs)[:2]
            l,r=validate(x,segs)[:2]
            if not l<=left<right<=r or (l,r)==(left,right):raise ValueError
        except (KeyError,TypeError,ValueError,IndexError):stop('未受理です。内側の一意な引用で指定してください')
        items[i]=new
    else:
        if ans['判断']=='切る':
            end=ans.get('再開行')
            if (not hit or ans.get('失敗行')!=hit or not all(type(n)==int for n in ans['失敗行'])
                or ans.get('収録都合') is not True or ans.get('本題あり') is not False or ans.get('後が通じる') is not True
                or type(end)!=int or not 0<=end<len(segs) or segs[end]['start']<b or segs[end].get('注意')
                or not isinstance(ans.get('根拠'),str) or not ans['根拠'].strip()):
                stop('未受理です。全員の行・収録都合・本題の有無・後の文のつながり・再開行と根拠を確認してください。')
        state.setdefault('個別確認',{})[str(i)]=ans
    with storage.stage(d,'編集',checkfiles) as stage:write(stage,state,items)
    print('次は review --failure で1件確認してください。' if pending(state,items) is not None else '失敗の個別確認は完了です。書き出せます。')

def reason(o,x,row,segs,m,c):
    ans=o.checked.get(id(x),{})
    if ans.get('判断')!='切る' or not o.same_rules:return '失敗範囲の確認なし・保留'
    if not enabled(o.show_dir,x['種類']):return '番組の指示で候補のみ'
    if x.get('対象話者') or '一部の人だけ録音あり' in row[4]:return '録音範囲を保護'
    a,b,hit,extra,long_voice=facts(row,segs,m)
    if not hit or hit!=ans.get('失敗行'):return '消える発言が変化'
    if any(a<y and l<b for l,y in o.regions):return '必ず残す区間'
    for i in hit:
        g=segs[i]
        if g.get('注意') or re.search('笑い声|爆笑|[（(]笑',g['text']):return '笑い・不明な発言'
        if g['start']<a-.5/FPS or g['end']>b+.5/FPS:
            ws=g.get('words',[])
            if len(ws)<2 or i not in (x['開始行'],x['終了行']) or (g['start']<a-.5/FPS and i!=x['開始行']) or (g['end']>b+.5/FPS and i!=x['終了行']) or any(s<a-.5/FPS<t-.5/FPS or s+.5/FPS<b<t-.5/FPS for _,s,t in ws):
                return '切り口をまたぐ発言'
        if any(p and p in review.normal(g['text']) for p in o.required) or any(re.search(p,g['text']) for p in c['冒頭の合図']+c['終わりの合図'] if p):return '必ず残す言葉'
    if long_voice:return '字幕にない声が続くため保留'
    j=ans['再開行']
    if j>=len(segs) or segs[j]['start']<b or segs[j].get('注意'):return '本題の再開が不明'
    if x['種類']=='中断' and not 3<=b-a<=240:return '中断の長さを確認'
    if x['種類']=='口頭の指示' and b-a>600:return '指示の範囲を確認'
    if x['種類']=='言い直し':
        if '不明' in (segs[j]['speaker'],segs[hit[0]]['speaker']):return '言い直した話者が不明'
        if b-a>30 or segs[j]['start']-b>15 or not set(segs[j]['speaker'].split('・')).intersection(segs[hit[0]]['speaker'].split('・')):return '成功した言い直しが不明'
    if extra and hasattr(o,'sound_checks'):o.sound_checks.add(id(row))
    return ''
