"""1回の提示につき1区間だけを受理。字幕・判断条件が変われば再開番号は無効。"""
import failures,publication
import csv,secrets,hashlib,submissions
import assets,programs,storage,review
from sound import save,read,stop,digest

STATE='区切り.json'
LOG='確認済み.md'
J='判断.json'


def version(d):
    p=d/'字幕版.json'
    return read(p) if p.exists() else ''


def load(d):
    if not (d/STATE).exists():return None
    if not all(assets.valid(d,'編集',name) for name in (STATE,LOG)):
        stop('区切り記録が変わっています。手で編集せず確認してください。')
    return read(d/STATE)


def write(stage,state,items):
    save(stage/J,items)
    save(stage/STATE,state)
    lines=['# 区切りごとの確認','']
    for i,r in enumerate(state['受付'],1):
        lines.append(f"- 第{i}区間　行{r['先頭']}〜{r['末尾']}　{r['件数']}件　確認済み"+r['備考'])
    (stage/LOG).write_text('\n'.join(lines)+'\n',encoding='utf8')


def complete(state):
    return state and not state['受付番号'] and len(state['受付'])==state['区間数']


def gate(o,entries):
    d=o.work
    state=load(d)
    if not complete(state):stop('未確認の区切りがあります。区切りの確認を終えてから書き出してください。')
    if not assets.valid(d,'編集',J):stop('判断.json が受け取り時と違います。手で変更せず、判断を復元してください。')
    now=programs.conditions(o)
    old=state['条件']
    if state['字幕版']!=version(d) or any(old[k]!=now[k] for k in ('文字起こし','判断用の文章')):
        stop('字幕を作り直したため、第1区間から確認してください。')
    if old==now and o.cmd=='export' and set(review.requests(o.show_dir,read(d/'文字起こし.json'))[1])!=set(state.get('残す行',{})):
        stop('必ず残すものに、発言を選ぶ必要がある説明があります。区切りごとの確認を再開してください。')
    previous=entries[-1].get(STATE) if entries else None
    if old!=now and previous!=state:
        stop('確認中に条件が変わりました。今の設定で第1区間から確認してください。')
    if getattr(o,'reviewed',None) and o.reviewed!=programs.token(o,old):
        stop('確認番号が一致しません。区切りの確認を再開してください。')
    if entries and old==now and previous!=state and o.cmd=='export':
        o.reviewed=programs.token(o,old)
    return state


def show(o,state,rows,items):
    if complete(state):
        print('全区間の結果を受け取りました。'+('review --failure で失敗の範囲を1件ずつ確認してください。未確認のままでは書き出せません。' if failures.pending(state,items) is not None else '書き出せます。'))
        return
    n=len(state['受付'])
    offset=n*100
    part=rows[offset:offset+100]
    print(f"第{n+1}区間／全{state['区間数']}区間　対象行 {part[0][0]}〜{part[-1][0]}　受付番号 {state['受付番号']}")
    submissions.announce(o,state["受付番号"])
    for role in state.get("残す行",{}):
        print("必ず残す説明　"+role)
    if state.get("残す行"):
        print('各説明に該当する対象行を選び、説明ごとに {"必ず残す":"説明の全文","行":[行番号]} を配列に追加。該当しない区間も行を空配列にして提出。')
    existing=[f"{x['開始行']}〜{x['終了行']}行 {x['種類']}" for x in items
              if x['開始行']<=int(part[-1][0]) and x['終了行']>=int(part[0][0])]
    if existing:print('登録済み（再提出不要）　'+'、'.join(existing))
    if n==0:
        print('冒頭の掛け声より前に準備のやりとりがありますか？ 必ず検討し、該当すれば掛け声を残して「頭」の候補にしてください。')
    elif state['受付'][-1]['備考']:print('前の区間'+state['受付'][-1]['備考'])
    publication.hints(rows,offset,offset+len(part))
    print('公開前の確認と録り直しも検討。該当時だけ --notice または --retakes を同じ提出に追加。')
    failures.hints(rows[max(0,offset-2):offset+102])
    for i,row in enumerate(rows[max(0,offset-2):offset+102],max(0,offset-2)):
        print('対象' if offset<=i<offset+100 else '前後',*row,sep='\t')


def run(o,entries,validate):
    d=o.work
    if not (d/'判断用.tsv').is_file():stop('先に文字起こしを用意してください。')
    with (d/'判断用.tsv').open(encoding='utf8',newline='') as f:
        rows=list(csv.reader(f,delimiter='\t'))[1:]
    now=programs.conditions(o)
    state=load(d)
    previous=entries[-1]['判断'] if entries else []
    expected={}
    jp=d/J
    if jp.exists():
        expected[J]=digest(jp)
        if not assets.valid(d,'編集',J) and (state or not entries or read(jp)!=previous):
            stop('判断.json が受け取り記録と違います。手で変更せず、判断を復元してください。')
    if state:expected[STATE]=digest(d/STATE)
    roles=review.requests(o.show_dir,read(d/'文字起こし.json'))[1]
    migrate=bool(state and state['条件']==now and state['字幕版']==version(d) and set(roles)!=set(state.get('残す行',{})))
    if migrate:items_before=read(jp)
    if not state or state['条件']!=now or state['字幕版']!=version(d) or set(roles)!=set(state.get('残す行',{})):
        if o.submit or o.add:stop('字幕か条件が変わりました。区切りをもう一度表示してください。')
        if not state and entries and (d/LOG).exists():
            # 旧版で手書きされた控えは保存し、新しい受理記録には数えない。
            key=digest(d/LOG)
            trash=d/'_trash'
            trash.mkdir(exist_ok=True)
            copy=trash/f'確認済み-{key}.md'
            if not copy.exists():
                with copy.open('xb') as f:f.write((d/LOG).read_bytes())
            if digest(copy)!=key:stop('旧版の確認記録を保管できません。')
            expected[LOG]=key
        state={'条件':now,'字幕版':version(d),'受付':[],'区間数':(len(rows)+99)//100,
               '受付番号':secrets.token_hex(12) if rows else ''}
        if roles:state['残す行']={x:[] for x in roles}
        with storage.stage(d,'編集',expected) as stage:write(stage,state,items_before if migrate else previous)
        if not rows:print('対象行は0件です。')
    items=read(jp)
    if (o.notice or o.retakes) and (not o.submit or o.add or o.failure):stop('知らせ・録り直しは区間の提出時だけ指定してください。')
    if getattr(o,'failure',False):return failures.check(o,state,items,validate,write)
    if not o.submit and not o.add:
        show(o,state,rows,items)
        return
    token=state['受付番号']
    if o.add:
        if not entries or not complete(state):stop('全区間を確認して書き出した後に、本人指定を追加してください。')
        token=hashlib.sha256((digest(jp)+digest(d/STATE)+'本人指定').encode()).hexdigest()[:24]
        if not o.submit:
            print('本人指定の受付番号 '+token)
            submissions.announce(o,token)
            return
    if not token or token!=o.submit:
        stop('この受付番号は無効または受け取り済みです。現在の区間を再表示してください。')
    n=len(state['受付'])
    part=rows[n*100:n*100+100]
    try:
        batch=submissions.receive(o,token)
        if not isinstance(batch,list):raise ValueError('候補配列か空配列を渡してください')
        segs=read(d/'文字起こし.json')
        visible={int(r[0]) for r in rows}
        if o.add and not batch:raise ValueError('本人指定の範囲が必要です')
        if not o.add and state.get('残す行'):
            answers=[x for x in batch if isinstance(x,dict) and '必ず残す' in x]
            roles=state['残す行']
            if len(answers)!=len(roles) or {x['必ず残す'] for x in answers}!=set(roles):
                raise ValueError('必ず残す説明ごとに行を提出してください')
            valid={int(r[0]) for r in part}
            for answer in answers:
                indices=answer['行']
                if not isinstance(indices,list) or any(type(i)!=int or i not in valid for i in indices):
                    raise ValueError('必ず残す行は今回の対象行から選んでください')
            batch=[x for x in batch if x not in answers]
        for x in batch:
            if not isinstance(x,dict):raise ValueError('候補の形式を確認してください')
            i,j=x['開始行'],x['終了行']
            if type(i)!=int or type(j)!=int or i not in visible or j not in visible:raise ValueError('判断対象外の行です')
            if o.add:
                if x['種類']!='本人指定':raise ValueError('追加は本人指定だけです')
            elif not (int(part[0][0])<=j<=int(rows[min(len(rows),n*100+102)-1][0]) and i<=int(part[-1][0])):
                raise ValueError('この区間の候補ではありません')
            elif i<int(rows[max(0,n*100-2)][0]) and not state['受付'][-1].get('持ち越し'):
                raise ValueError('前の区間から持ち越していない範囲です')
            if entries and not o.add and x['判定']!='候補':raise ValueError('読み直しの追加は候補だけです')
            if '対象話者' in x and (x['判定']!='候補' or x['対象話者'] not in [p for p,_ in read(d/'測定.json')['素材']]):
                raise ValueError('対象話者は候補にのみ、音源のファイル名で指定してください')
            if review.has_line(x.get('理由')):
                raise ValueError('理由に行番号があります。範囲と判定を変えず、理由だけを行番号なしで書き直してください')
            validate(x,segs)
        if not o.add and n==0:
            head=any(x['種類']=='頭' for x in batch+items)
            if o.head!=('候補' if head else 'なし'):raise ValueError('冒頭を検討し、頭の候補の有無を指定してください')
        if o.notice or o.retakes:publication.collect(o,state,part,rows,segs)
    except (ValueError,TypeError,KeyError,IndexError) as exc:
        if not o.add:show(o,state,rows,items)
        hint=str(exc)
        if 'が行内に複数回' in hint:
            hint=hint.split('が行内')[0]+'を前後の言葉も含めて一度だけ現れる引用に直してください'
        elif isinstance(exc,KeyError):hint=f'「{exc.args[0]}」の項目を補ってください'
        elif '対応付け' in hint:hint=hint.split('を本文')[0]+'を本文と語の両方にある引用に直してください'
        elif isinstance(exc,(TypeError,IndexError)):hint='この区間の候補を指定の項目名と型で書き直してください'
        stop(f'AI用・未受理です。{hint}。')
    if not o.add:
        if state.get('残す行'):
            for x in answers:state['残す行'][x['必ず残す']].extend(sorted(set(x['行'])))
        note=('　冒頭：'+o.head if not n else '')+('　持ち越し：'+o.carry if o.carry else '')
        state['受付'].append({'先頭':part[0][0],'末尾':part[-1][0],'件数':len(batch),'備考':note,'持ち越し':bool(o.carry)})
        state['受付番号']=secrets.token_hex(12) if n+1<state['区間数'] else ''
    with storage.stage(d,'編集',expected) as stage:write(stage,state,items+batch)
    if o.add:print('本人指定を追加しました。')
    else:show(o,state,rows,items+batch)
