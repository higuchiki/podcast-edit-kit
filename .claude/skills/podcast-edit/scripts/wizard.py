"""本人の回答だけを下書きにし、一覧の確認後に新規番組を作る。"""
import sys
sys.dont_write_bytecode=True
import argparse,json,math,os,tempfile
import programs as p
from sound import read,stop

draft=p.SHOWS/'.セットアップ.json'
questions=[
    '音の仕上げはどちらにしますか？ ① Auphonicに音源を送る（おすすめ） ② Macの中だけで無料で仕上げる',
    '番組で使うフォルダはどこですか？ 「キット内」か、使いたいフォルダの場所を教えてください（Finderからここに引きずって入れても構いません）。',
    '番組名を教えてください。',
    '何人ですか？ 1人ずつ別ファイルか、Zoom録画があるか、同じ部屋か別々の場所かも教えてください。',
    '必ず残すものはありますか？ 言葉そのものだけ「」で囲み、最初のあいさつなど役割や場所の説明は「」で囲まずに書いてください。','何秒以上の無音を何秒に詰めますか？',
    '「えーと」などを候補に出しますか？（標準は出さない）','よく出る固有名詞はありますか？']
labels=['Auphonic','フォルダ','番組名','録り方','必ず残すもの','無音','フィラー候補','固有名詞']

def validate(a,change=None):
    for i,x in enumerate(a):
        if not isinstance(x,str) or not x.strip() or '\n' in x or (i<4 and x=='おまかせ'):
            stop('この質問への回答が必要です。')
        if x=='おまかせ':continue
        if i in (0,6) and x not in ('はい','いいえ'):stop('はい・いいえで指定してください。')
        if change and i in (1,2):continue
        if i==1 and x!='キット内':
            if not p.Path(x).expanduser().is_absolute():stop('使いたいフォルダをFinderからここに引きずって入れてください。')
            folder=p.external(x)
            for name in p.names():
                base=p.home(p.SHOWS/name)
                if folder.is_relative_to(base) or base.is_relative_to(folder) or folder.samefile(base):
                    stop('ほかの番組と場所が重なります。')
        if i==2:
            p.name_ok(x)
            if p.safe(p.SHOWS/x).exists():stop('同名の番組は上書きできません。')
        if i==3:
            v=x.split()
            if len(v)!=4 or not v[0].isdecimal() or int(v[0])<1 or v[1] not in ('個別','混合') or v[2] not in ('録画あり','録画なし') or v[3] not in ('同室','別々'):
                stop('人数、個別か混合、録画ありか録画なし、同室か別々を指定してください。')
            if a[0]=='はい' and v[1]=='混合':stop('話者別処理には個別の録音が必要です。録り方か最初の回答を確認してください。')
        if i==5:
            try:v=list(map(float,x.split()))
            except ValueError:v=[]
            if len(v)!=2 or not all(map(math.isfinite,v)) or not 0<=v[1]<v[0]:stop('元の秒数と、それより短い残す秒数が必要です。')

def store(path,text):
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf8',dir=path.parent,delete=False) as f:f.write(text)
    os.replace(f.name,path)

def run():
    ap=argparse.ArgumentParser()
    ap.add_argument('--change',metavar='番組')
    ap.add_argument('--answer')
    ap.add_argument('--edit',type=int)
    ap.add_argument('--save',action='store_true')
    ap.add_argument('--finish',metavar='番組')
    ap.add_argument('--custom',nargs=2,metavar=('番組','段階'))
    o=ap.parse_args()
    if o.finish is not None or o.custom:
        if o.finish is not None and o.custom:stop('完了の案内は単独で指定してください。')
        name,stage=(o.finish,'セットアップ') if o.finish is not None else o.custom
        p.name_ok(name)
        if o.answer is not None or o.edit is not None or o.save or stage=='初回編集':
            stop('カスタマイズの案内は単独で指定してください。')
        if p.normalized(name) not in p.names():stop('登録した番組を指定してください。')
        msg='' if p.mode(p.profile(p.SHOWS/name))==p.QUALITY else p.custom_notice(p.SHOWS/name,stage,record=True)
        if o.finish is not None:
            print(f'「{name}」のセットアップが終わりました。素材は番組の回のフォルダに自分で入れるか、素材の場所と回の名前を伝えて取り込みを頼めます。')
        if msg:print(msg)
        if o.finish is not None:
            print('次からは、Claude Code（またはCodex）でこのフォルダを開いてから頼んでください：')
            print(p.ROOT)
            print(f'「{name}の次の回を編集準備して」')
        return
    p.safe(draft)
    state=read(draft) if draft.exists() else {}
    if o.change:
        p.name_ok(o.change)
        if p.normalized(o.change) not in p.names():stop('登録した番組を指定してください。')
        if state.get('変更')!=o.change:
            if state.get('回答') or '用途' in state:stop('進行中の質問を先に終えてください。')
            info=p.profile(p.SHOWS/o.change)
            state={'変更':o.change,'元':info}
    change=state.get('変更')
    old=state.get('元',{})
    mode=state.get('用途')
    if state.get('回答') and not mode:
        mode=state['用途']=p.BOTH
        state['回答']={str(i):v for i,v in enumerate(state['回答'])}
    answers=state.setdefault('回答',{})
    if o.edit==0:
        if o.answer is None:stop('用途を指定してください。')
        mode=None
    if o.save and (o.answer is not None or o.edit is not None):stop('保存は単独で指定してください。')
    if not mode and o.answer is not None:
        if o.edit not in (None,0):stop('用途を先に指定してください。')
        common=p.mode(read(p.safe(p.ROOT/'共通/利用.json')))
        mode=state['用途']=common if o.answer=='おまかせ' else p.mode({'用途':o.answer})
        if (mode!=p.CUT and not p.Path(__file__).with_name('quality.py').exists()) or (mode!=p.QUALITY and not p.Path(__file__).with_name('cut_engine.py').exists()):
            stop('未導入の機能があります。追加しますか？')
        o.answer=None
    asked=list(range(1 if mode==p.CUT else 0,4 if mode==p.QUALITY else 8))
    if change:
        asked=[i for i in asked if (i==0 and not old.get('音質回答済',p.mode(old)!=p.CUT)) or
               (i>=4 and not old.get('カット回答済',p.mode(old)!=p.QUALITY))]
    if mode and o.answer is not None:
        if o.edit is not None:
            i=o.edit-1
            if i not in asked or str(i) not in answers:stop('回答済みの番号を指定してください。')
        else:
            i=next((i for i in asked if str(i) not in answers),None)
            if i is None:stop('回答済みです。')
        answers[str(i)]=o.answer
    missing=[i for i in asked if str(i) not in answers]
    a=['はい' if old.get('音質希望',old.get('Auphonic')) else 'いいえ',old.get('外部','キット内'),change,old.get('録り方')]+['おまかせ']*4
    for i in asked:
        if str(i) in answers:a[i]=answers[str(i)]
    if mode==p.CUT:a[0]='いいえ'
    if mode:validate(a[:missing[0] if missing else 8],change)
    if o.save:
        if not mode or missing or o.answer is not None or o.edit is not None:stop(f'{len(asked)}問の回答と本人の確認が先です。')
        info=dict(old,用途=mode,Auphonic=a[0]=='はい',録り方=a[3],場所=a[3].split()[-1])
        if change and p.mode(old)!=p.CUT:info.update(音質回答済=True,音質希望=old.get('Auphonic',False))
        if change and p.mode(old)!=p.QUALITY:info['カット回答済']=True
        if mode!=p.CUT:info.update(音質回答済=True,音質希望=info['Auphonic'])
        if mode!=p.QUALITY:info['カット回答済']=True
        if a[1]!='キット内':info['外部']=str(p.external(a[1]))
        settings={}
        if a[5]!='おまかせ':
            settings['無音_切る秒'],settings['詰めた後に残す秒']=map(float,a[5].split())
            settings['無音_候補秒']=settings['無音_切る秒']
        if a[6]!='おまかせ':settings['フィラーを候補に出す']=a[6]=='はい'
        if a[7]!='おまかせ':settings['固有名詞']=[v.strip() for v in a[7].split('、') if v.strip()]
        if change:
            show=p.safe(p.SHOWS/change)
            if p.profile(show)!=old:stop('設定が変わっています。確認してください。')
            files={'利用.json':json.dumps(info,ensure_ascii=False,indent=2)}
            if settings:files['設定.json']=json.dumps({**p.load(show),**settings},ensure_ascii=False,indent=2)
            if a[4]!='おまかせ':
                text=p.safe(show/'指示.md').read_text()
                part='## 必ず残すもの\n'
                if text.count(part)!=1:stop('指示.md の必ず残すものの見出しを確認してください。')
                files['指示.md']=text.replace(part,part+'\n'+a[4]+'\n').replace(a[4]+'\n\n未記入\n',a[4]+'\n',1)
            for name,text in reversed(list(files.items())):
                store(p.safe(show/name),text)
            print(change+'の用途を変更しました。作業済みの回はそのままです。')
        else:p.add(a[2],settings,info,None if a[4]=='おまかせ' else a[4])
        state={'前回':a[0]} if mode!=p.CUT else {}
    if o.save or mode or change:store(draft,json.dumps(state,ensure_ascii=False))
    if o.save:return
    if not mode:
        default=p.mode(old if change else read(p.safe(p.ROOT/'共通/利用.json')))
        print('何に使いますか？ ① 音質だけ　② カットだけ　③ 音質＋カット（'+('現在' if change else '初期値')+'は'+default+'）')
        return
    if change:print('変更する番組　'+change)
    if not missing or missing[0]==5:
        config=p.load(p.ROOT/'共通')
        if a[5]!='おまかせ':config['無音_切る秒'],config['詰めた後に残す秒']=map(float,a[5].split())
        parts=a[3].split()
        pause=p.pause_text(config,parts[1]=='個別' and int(parts[0])>1)
    if not missing:
        print('用途　'+mode)
        if a[0]=='はい':
            print('Auphonicには登録（Google・Apple・メールのいずれか）とAPIキーが必要です。音源を送信します。無料枠は月2時間で、話者別処理は20分未満に限られ、ジングルが付き、改善への音源利用を断れません。20分以上は継続プランか買い切りが必要です。')
        elif mode!=p.CUT:print('Mac内で無料で処理します。仕上がりの質は少し劣ることがあります。')
        if mode==p.CUT:print("音質調整や外部送信は行いません。")
        if 5 in asked:print(pause)
        for i in asked:
            k,v=labels[i],a[i]
            if k=='フォルダ' and v!='キット内':
                v=' / '.join(p.Path(v).expanduser().parts[-2:])
            print(k+'　'+v)
        print('この内容で保存してよいですか？')
    else:
        index=missing[0]
        if index==0 and state.get('前回'):print('前の番組の選択は「'+state['前回']+'」です。今回も引き継ぎますか？')
        if index==5:print(pause)
        print((str(index+1)+'／8　' if mode==p.BOTH and not change else str(index+1)+'　')+questions[index]+(' 「おまかせ」でも進めます。' if index>=4 else ''))

if __name__=='__main__':run()
