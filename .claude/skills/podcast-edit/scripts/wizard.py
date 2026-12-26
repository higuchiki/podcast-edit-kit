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

def validate(a):
    for i,x in enumerate(a):
        if not isinstance(x,str) or not x.strip() or '\n' in x or (i<4 and x=='おまかせ'):
            stop('この質問への回答が必要です。')
        if x=='おまかせ':continue
        if i in (0,6) and x not in ('はい','いいえ'):stop('はい・いいえで指定してください。')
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

def run():
    ap=argparse.ArgumentParser()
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
        msg=p.custom_notice(p.SHOWS/name,stage,record=True)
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
    a=state.get('回答',[])
    if o.save:
        if o.answer is not None or o.edit or len(a)!=8:stop('8問の回答と本人の確認が先です。')
        validate(a)
        info={'Auphonic':a[0]=='はい','録り方':a[3],'場所':a[3].split()[-1]}
        if a[1]!='キット内':info['外部']=str(p.external(a[1]))
        settings={}
        if a[5]!='おまかせ':
            settings['無音_切る秒'],settings['詰めた後に残す秒']=map(float,a[5].split())
            settings['無音_候補秒']=settings['無音_切る秒']
        if a[6]!='おまかせ':settings['フィラーを候補に出す']=a[6]=='はい'
        if a[7]!='おまかせ':settings['固有名詞']=[v.strip() for v in a[7].split('、') if v.strip()]
        p.add(a[2],settings,info,None if a[4]=='おまかせ' else a[4])
        state={'前回':a[0]}
        a=[]
    elif o.answer is not None:
        if o.edit is not None:
            if not 1<=o.edit<=len(a):stop('回答済みの番号を指定してください。')
            a[o.edit-1]=o.answer
        elif len(a)<8:a.append(o.answer)
        else:stop('すでに8問回答済みです。')
        validate(a)
        state['回答']=a
    if o.save or o.answer is not None:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf8',dir=p.SHOWS,delete=False) as f:
            json.dump(state,f,ensure_ascii=False)
        os.replace(f.name,draft)
    if o.save:return
    if len(a)>=4:
        config=p.load(p.ROOT/'共通')
        if len(a)>5 and a[5]!='おまかせ':
            config['無音_切る秒'],config['詰めた後に残す秒']=map(float,a[5].split())
        parts=a[3].split()
        pause=p.pause_text(config,parts[1]=='個別' and int(parts[0])>1)
    if len(a)==8:
        if a[0]=='はい':
            print('Auphonicには登録（Google・Apple・メールのいずれか）とAPIキーが必要です。音源を送信します。無料枠は月2時間で、話者別処理は20分未満に限られ、ジングルが付き、改善への音源利用を断れません。20分以上は継続プランか買い切りが必要です。')
        else:print('Mac内で無料で処理します。仕上がりの質は少し劣ることがあります。')
        print(pause)
        for k,v in zip(labels,a):
            if k=='フォルダ' and v!='キット内':
                v=' / '.join(p.Path(v).expanduser().parts[-2:])
            print(k+'　'+v)
        print('この内容で保存してよいですか？')
    else:
        index=len(a)
        if not a and state.get('前回'):print('前の番組の選択は「'+state['前回']+'」です。今回も引き継ぎますか？')
        if index==5:print(pause)
        print(str(index+1)+'／8　'+questions[index]+(' 「おまかせ」でも進めます。' if index>=4 else ''))

if __name__=='__main__':run()
