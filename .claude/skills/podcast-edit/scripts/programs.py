"""収録フォルダを起点に、番組と回を一意に決める。"""
from pathlib import Path
import json
import math
import unicodedata
from sound import stop, digest, read
import hashlib

ROOT = Path(__file__).resolve().parents[4]
SHOWS = ROOT/'番組'
TEMPLATE = '_テンプレート'
AUDIO = {'.wav','.m4a','.mp3','.aif','.aiff','.flac','.ogg'}
VIDEO = {'.mov','.mp4','.mkv','.webm','.m4v'}
SCHEMA = {
    '番組名':str, '無音_切る秒':float, '無音_候補秒':float, '詰めた後に残す秒':float,
    'フィラーを候補に出す':bool, '目標ラウドネス':float, 'ピーク上限':float,
    'ノイズ軽減':bool, '話者音量揃え':bool, '音圧調整':bool, '映像の開始秒':float, '固有名詞':list,
}


def normalized(name):
    return unicodedata.normalize('NFC',name)


def name_ok(name):
    if (not name.strip() or name.startswith('.') or any(c in name for c in '/\\:\n\r\t\0')
            or normalized(name) in (TEMPLATE,'_trash','_archive')):
        stop('番組名を確認してください。_テンプレートは編集用の番組ではありません。')


def safe(p):
    p=p.absolute()
    if not p.is_relative_to(ROOT) or '..' in p.parts:
        stop('キット内の番組名と回を指定してください。')
    for q in (p,*p.parents):
        if q==ROOT:break
        if q.is_symlink():stop('リンクを使わず、同じ回の収録フォルダを指定してください。')
    return p


def names():
    return sorted(normalized(p.name) for p in safe(SHOWS).iterdir() if p.is_dir()
                  and not p.is_symlink() and not p.name.startswith('.')
                  and normalized(p.name) not in (TEMPLATE,'_trash','_archive')
                  and (p/'設定.json').is_file())


EMPTY = '番組がまだありません。「新しい番組を追加して。名前は○○。第 1 回の収録フォルダも作って」のように、番組の名前を入れて頼んでください。'


def ask():
    shows=names()
    if not shows:stop(EMPTY)
    stop('番組の一覧　'+''.join(f'「{n}」' for n in shows)+'。どの番組のどの回ですか？')


def validate(values,label):
    if not isinstance(values,dict):stop(f'{label} の全体を項目と値の組にしてください。')
    for k,v in values.items():
        if k not in SCHEMA:stop(f'{label} の「{k}」は知らない項目です。')
        typ=SCHEMA[k]
        if typ is float:
            ok=type(v) in (int,float) and math.isfinite(v)
            if k=='映像の開始秒' and v is None:ok=True
        else:
            ok=type(v) is typ and (typ is not list or all(type(x) is str for x in v))
        if not ok:
            kind={str:'文字列',bool:'true または false',float:'数値',list:'文字列の配列'}[typ]
            stop(f'{label} の「{k}」は{kind}で指定してください。')
        if k in ('無音_切る秒','無音_候補秒','詰めた後に残す秒') and v<0:
            stop(f'{label} の「{k}」は0以上にしてください。')
    return values


def load(folder):
    path=safe(folder/'設定.json')
    label=path.relative_to(ROOT)
    try:
        return validate(json.loads(path.read_text(encoding='utf-8-sig')),label)
    except (ValueError,OSError) as err:
        stop(f'{label} を読めません。{err}')


def settings(show,once=None,display=False,saved=None):
    name_ok(show.name)
    if show.parent!=SHOWS or not show.is_dir():ask()
    common=load(ROOT/'共通')
    for k in SCHEMA:
        if k not in common:stop(f'共通/設定.json に「{k}」がありません。')
    local=load(show)
    if normalized(local.get('番組名',''))!=normalized(show.name):
        stop(f'{show.relative_to(ROOT)}/設定.json の「番組名」をフォルダ名と同じにしてください。')
    if not safe(show/'指示.md').is_file():stop(f'{show.name} の指示.md がありません。')
    try:
        override=validate(json.loads(once),'今回だけ') if once is not None else {}
    except ValueError as err:stop(f'今回だけの設定を読めません。{err}')
    if '番組名' in override:stop('今回だけの指定で番組名は変更できません。')
    if saved is not None:
        override={**validate(saved,'今回だけ.json'),**override}
        if '番組名' in override:stop('今回だけ.json の番組名は指定できません。')
        saved.update(override)
    result={**common,**local,**override}
    if display:
        print('番組　'+show.name)
        for k,v in result.items():
            source='今回だけ' if k in override else '番組' if k in local else '共通'
            print(f'{k}　{json.dumps(v,ensure_ascii=False)}（{source}）')
    return result


def add(name):
    name_ok(name)
    dest=safe(SHOWS/name)
    if dest.exists() or any(s.casefold()==normalized(name).casefold() for s in names()):
        stop('同名の番組がすでにあります。上書きしません。')
    template=SHOWS/TEMPLATE
    cfg=load(template)
    cfg['番組名']=name
    # テンプレートのコメント行は新番組の指示に持ち込まない。
    source=safe(template/'指示.md').read_text(encoding='utf8')
    text=''.join(line for line in source.splitlines(True) if not line.startswith('<!-- 記入例'))
    try:dest.mkdir()
    except FileExistsError:stop('同名の番組がすでにあります。上書きしません。')
    with (dest/'設定.json').open('x',encoding='utf8') as f:
        f.write(json.dumps(cfg,ensure_ascii=False,indent=2)+'\n')
    with (dest/'指示.md').open('x',encoding='utf8') as f:f.write(text)
    print(f'番組/{name}/ に設定.json と指示.md を作りました。')


def locate(values,folder_ok=False):
    if not values:ask()
    dirs=set()
    for value in values:
        p=safe(Path(value))
        if folder_ok and p.is_dir():folder=p
        elif p.is_file() and p.suffix.lower() in AUDIO:folder=p.parent
        else:stop('収録フォルダの話者別音声を指定してください。')
        if folder.name!='収録' or folder.parent.parent.parent!=SHOWS:ask()
        name_ok(folder.parent.parent.name)
        if folder.parent.name.startswith('.') or folder.parent.name in ('_trash','_archive'):
            stop('回の名前を確認してください。')
        dirs.add(folder.resolve())
    if len(dirs)!=1:stop('別の番組・回の音源が混ざっています。1回ずつ指定してください。')
    return dirs.pop()


def bind(o):
    folder=locate(o.audio,o.cmd in ('inspect','settings','status','question','review','consent','restore-judgment'))
    for field,label,types in [('zoom','録画',VIDEO),('src','字幕',{'.vtt','.srt'})]:
        value=getattr(o,field,None)
        if value:
            p=safe(Path(value))
            if not p.is_file() or p.resolve().parent!=folder or p.suffix.lower() not in types:
                stop(f'{label}は音源と同じ番組・回の収録フォルダから指定してください。')
    o.folder=folder
    o.work=safe(folder.parent/'作業')
    if o.work.exists() and (not o.work.is_dir() or any(p.is_symlink() for p in o.work.rglob('*'))):
        stop('この回の作業先を確認してください。リンクは使えません。')
    saved=o.work/'今回だけ.json'
    o.overrides=read(saved) if saved.exists() else {}
    if getattr(o,'clear_once',False):o.overrides={}
    o.config=settings(folder.parent.parent,getattr(o,'once',None),o.cmd=='settings',o.overrides)
    if o.cmd=='settings' and (o.work/'選択.json').exists():
        note=pending(o)
        if note:print(note)


def show_settings(o):
    if o.show is not None:
        if o.audio:stop('番組名か収録場所のどちらか一方を指定してください。')
        name_ok(o.show)
        settings(safe(SHOWS/o.show),o.once,True)
    else:bind(o)


def inventory():
    for name in names():
        folders=sorted(p.name for p in (SHOWS/name).iterdir() if p.is_dir() and not p.is_symlink()
                       and not p.name.startswith('.') and (p/'収録').is_dir() and not (p/'収録').is_symlink())
        print(name+'　'+('、'.join(folders) or '収録のある回はまだありません'))

FILLER='フィラーを候補に出す'


def consent_record(o):
    return {'回':normalized(str(o.folder.parent.relative_to(ROOT))), '出演者全員の了解':'了解済み'}


def approved(o):
    path=o.work/'出演者の了解.json'
    return path.is_file() and read(path)==consent_record(o)


def consent(o):
    if o.answer!='了解済み':stop('この回について本人から「了解済み」と返事があるまで進めません。')
    o.work.mkdir(exist_ok=True)
    if not approved(o):
        path=o.work/'出演者の了解.json'
        if path.exists():stop('別の回の了解記録か内容の異なる記録があります。上書きしません。')
        with path.open('x',encoding='utf8') as f:
            json.dump(consent_record(o),f,ensure_ascii=False)
    print('この回の出演者全員の了解を記録しました。')


def question(o):
    if approved(o):
        print('この回は了解済みです。')
        return
    secs=o.config['無音_切る秒']
    fillers='「えーと」などは候補だけにします。' if o.config[FILLER] else '「えーと」などは候補に出しません。'
    print('音源や映像は送らず、このMacで文字にします。文字起こしの文章をAIに送ることは、出演者全員に了解済みですか？'
          f'　長さをもとに自動で詰めるのは、確認の必要がない{secs:g}秒以上の無音だけです。発話の間は候補にとどめます。'
          +fillers+'個別の録音の前後にZoom録画の音がある場合も自動では切りません。了解済みなら「了解済み」と、残したい間などの希望があれば一緒に教えてください。')


def conditions(o):
    # 音の仕上げや無音判定は書き出し時に反映。文章の判断に使う入力だけを照合する。
    return {'共通の判断基準':digest(safe(ROOT/'共通/判断基準.md')),
            '番組の指示':digest(safe(o.folder.parent.parent/'指示.md')),
            '判断用の文章':digest(o.work/'判断用.tsv'),
            '文字起こし':digest(o.work/'文字起こし.json'),
            FILLER:o.config[FILLER]}


def token(o,now):
    raw=json.dumps([str(o.folder.relative_to(ROOT)),now],sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def previous(o):
    p=o.work/'判断条件.json'
    return read(p) if p.exists() else {}


def pending(o,baseline=None):
    if baseline is None:baseline=previous(o)
    now=conditions(o)
    changes=[k for k,v in now.items() if baseline.get(k)!=v]
    if not changes:return ''
    reason=('前回の判断から「'+'」「'.join(changes)+'」が変わりました。' if baseline else
            '前回の判断時の設定や指示を確認できません。')
    return (reason+'今の条件で文章をまだ読み直していません。'
            +('フィラーも今の条件ではまだ探していません。' if now[FILLER] else '')
            +'「今の設定を反映して」と頼むと、文章を読み直し、追加の候補を探します。')


def review_request(o):
    if not (o.work/'判断用.tsv').exists():stop('先に文字起こしを用意してください。')
    current=conditions(o)
    if (o.work/'選択.json').exists():print(pending(o) or '判断時の条件と一致しています。')
    print('確認番号',token(o,current))
