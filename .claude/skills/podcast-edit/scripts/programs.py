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
DENOISE='Auphonicのノイズ除去'
METHODS=('dynamic','static','speech_isolation')
SCHEMA = {
    '話者交代で残す秒':float,'無音判定dB':float,'MP3再生遅れ秒':float,
    'クリップ色':dict,'印の色':dict,'冒頭の合図':list,'終わりの合図':list,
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
    if len(shows)==1:stop(f'番組は「{shows[0]}」です。回を指定してください。別の場所の素材なら取り込み先の回を指定してください。')
    stop('番組の一覧　'+''.join(f'「{n}」' for n in shows)+'。どの番組のどの回ですか？')


def validate(values,label):
    if not isinstance(values,dict):stop(f'{label} の全体を項目と値の組にしてください。')
    for k,v in values.items():
        if k=='片側ミュート候補':
            if not str(label).startswith('番組/') or type(v)!=bool:
                stop(f'{label} の「片側ミュート候補」は番組の設定だけで true または false を指定してください。')
            continue
        if k==DENOISE:
            if not str(label).startswith('番組/') or v not in METHODS:
                stop(f'{label} の「{DENOISE}」は番組の設定で dynamic、static、speech_isolation のいずれかを指定してください。')
            continue
        if k not in SCHEMA:stop(f'{label} の「{k}」は知らない項目です。')
        typ=SCHEMA[k]
        if typ is dict:
            if type(v)!=dict or not all(k1 and isinstance(v1,str) and v1 in 'Teal Violet Orange Blue Red Pink Purple Tan Sand Yellow Cyan Green Magenta White Black Brown Rose Lavender Navy Olive Lime Apricot Beige Chocolate'.split() for k1,v1 in v.items()):
                stop(f'{label} の「{k}」は種類名と色名の組で指定してください。')
            continue
        if typ is float:
            ok=type(v) in (int,float) and math.isfinite(v)
            if k=='映像の開始秒' and v is None:ok=True
        else:
            ok=type(v) is typ and (typ is not list or all(type(x) is str for x in v))
        if not ok:
            kind={str:'文字列',bool:'true または false',float:'数値',list:'文字列の配列'}[typ]
            stop(f'{label} の「{k}」は{kind}で指定してください。')
        if k in ('冒頭の合図','終わりの合図'):
            import re
            try:
                for pat in v:re.compile(pat)
            except re.error:stop(f'{label} の「{k}」の合図を確認してください。')
        if (k=='MP3再生遅れ秒' and not 0<=v<=1) or (k=='無音判定dB' and not -100<=v<0):stop(f'{label} の「{k}」が範囲外です。')
        if k in ('話者交代で残す秒','無音_切る秒','無音_候補秒','詰めた後に残す秒') and v<0:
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
    for k,v in {'話者交代で残す秒':1.,'無音判定dB':-35,'クリップ色':{},'印の色':{},'冒頭の合図':[],'終わりの合図':[]}.items():common.setdefault(k,v)
    for k in SCHEMA:
        if k not in common:stop(f'共通/設定.json に「{k}」がありません。')
    local=load(show)
    local.setdefault("片側ミュート候補",False)
    if profile(show).get('Auphonic'):local.setdefault(DENOISE,'dynamic')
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
    for k in ('クリップ色','印の色'):
        result[k]={**common[k],**local.get(k,{}),**override.get(k,{})}
    if display:
        print('番組　'+show.name)
        for k,v in result.items():
            source='今回だけ' if k in override else '番組' if k in local else '共通'
            print(f'{k}　{json.dumps(v,ensure_ascii=False)}（{source}）')
    return result


def add(name,options=None,info=None,keep=None):
    name_ok(name)
    dest=safe(SHOWS/name)
    if dest.exists() or any(s.casefold()==normalized(name).casefold() for s in names()):
        stop('同名の番組がすでにあります。上書きしません。')
    template=SHOWS/TEMPLATE
    cfg=load(template)
    cfg['番組名']=name
    cfg.update(options or {})
    if info and info.get('Auphonic'):cfg.setdefault(DENOISE,'dynamic')
    # テンプレートのコメント行は新番組の指示に持ち込まない。
    source=safe(template/'指示.md').read_text(encoding='utf8')
    text=''.join(line for line in source.splitlines(True) if not line.startswith('<!-- 記入例'))
    if info:
        parts=text.split('未記入\n')
        parts[0]+=info['録り方']+'\n'
        parts[1]+=(keep or '未記入')+'\n'
        text=parts[0]+parts[1]+'未記入\n'.join(parts[2:])
    try:dest.mkdir()
    except FileExistsError:stop('同名の番組がすでにあります。上書きしません。')
    with (dest/'設定.json').open('x',encoding='utf8') as f:
        f.write(json.dumps(cfg,ensure_ascii=False,indent=2)+'\n')
    with (dest/'指示.md').open('x',encoding='utf8') as f:f.write(text)
    if info:
        with (dest/'利用.json').open('x',encoding='utf8') as f:json.dump(info,f,ensure_ascii=False,indent=2)
    print(f'番組/{name}/ に設定.json と指示.md を作りました。')


def location(path):
    return path.relative_to(ROOT) if path.is_relative_to(ROOT) else path


def checked(p):
    if '..' in p.parts:stop('親をさかのぼる指定は使えません。')
    p=p.absolute()
    for part in (p,*p.parents):
        if part.is_symlink():stop('リンクは使えません。実際の場所を指定してください。')
    return p


def external(path):
    p=checked(Path(path).expanduser())
    if not p.is_dir() or p.is_relative_to(ROOT) or ROOT.is_relative_to(p):
        stop('キットと重ならない、既存の番組フォルダを指定してください。')
    return p


QUALITY,CUT,BOTH=MODES=('音質だけ','カットだけ','音質＋カット')

def mode(info):
    v=info.get('用途',BOTH)
    if v not in MODES:stop('用途は音質だけ、カットだけ、音質＋カットから選んでください。')
    return v

def profile(show):
    p=safe(show/'利用.json')
    if not p.exists():return {}
    data=read(p)
    if type(data.get('Auphonic'))!=bool:
        stop('番組の利用.json を確認してください。')
    if mode(data)==CUT:data['Auphonic']=False
    return data


def room(info):
    parts=str(info.get('録り方','')).split()
    place=info.get('場所')
    if (len(parts)!=4 or not parts[0].isdecimal() or place not in ('同室','別々') or parts[-1]!=place):
        stop('録り方を確認してください。何人で、1人ずつ別ファイルですか？ 録画はありますか？ 同じ部屋ですか、別々の場所ですか？')
    return place


def home(show):
    path=profile(show).get('外部')
    return external(path) if path else show


def locate(values,folder_ok=False):
    if not values:ask()
    dirs=set()
    for value in values:
        p=checked(Path(value).expanduser())
        if folder_ok and p.is_dir():folder=p
        elif p.is_file() and p.suffix.lower() in AUDIO:folder=p.parent
        elif not p.exists():stop(f'「{p.name}」が見つかりません。収録場所にある音源の名前を確認してください。')
        else:stop(f'「{p.name}」は対応する音声ファイルではありません。混合音なら全員の声が入った音源を1本指定してください。')
        dirs.add(folder)
    if len(dirs)!=1:stop('別の番組・回の音源が混ざっています。1回ずつ指定してください。')
    folder=dirs.pop()
    matches=[]
    for name in names():
        show=SHOWS/name
        base=home(show)
        if folder.parent==base:matches.append((show,folder))
        if folder.name=='収録' and folder.parent.parent==base:matches.append((show,folder.parent))
    if not matches:ask()
    if len(matches)!=1:stop('番組の指定が重複しています。')
    show,episode=matches[0]
    if (episode/'.取り込み中').exists():stop('この回には途中の取り込みがあります。素材を確認してください。')
    if episode.name.startswith('.') or episode.name in ('_trash','_archive','作業','収録'):
        stop('回の名前を確認してください。')
    def media(path):
        if not path.is_dir():return False
        return any(p.suffix.lower() in AUDIO|VIDEO for p in path.iterdir())
    nested=checked(episode/'収録')
    if media(nested):
        if media(episode):stop('回の直下と収録の両方に素材があります。混在を確認してください。')
        folder=nested
    return folder,show,episode


def bind(o):
    folder,o.show_dir,o.episode=locate(o.audio,True)
    o.profile=profile(o.show_dir)
    if o.cmd in ('analyze','transcribe','export','undo') or o.cmd.startswith('cloud-'):
        mixed='混合' in o.profile.get('録り方','').split()
        inputs=[checked(Path(v).expanduser()) for v in o.audio]
        if any(v.is_dir() for v in inputs):
            if len(inputs)!=1:stop('収録場所と音声ファイルを一緒に指定せず、音源だけを指定してください。')
            if not mixed:stop('フォルダが指定されています。個別録音は各音声ファイルをいつもと同じ順で指定してください。')
            inputs=[checked(v) for v in folder.iterdir() if v.suffix.lower() in AUDIO and checked(v).is_file()]
        if mixed and len(inputs)!=1:
            stop(f'混合音の音源が{len(inputs)}本です。全員の声が入った音声ファイルを1本指定してください。')
        o.audio=[str(v) for v in inputs]
    if o.cmd=='repair-import':o.incoming=o.src;o.src=None
    for field,label,types in [('zoom','録画',VIDEO),('src','字幕',{'.vtt','.srt'})]:
        value=getattr(o,field,None)
        if value:
            p=checked(Path(value))
            if not p.is_file() or p.resolve().parent!=folder or p.suffix.lower() not in types:
                stop(f'{label}は音源と同じ番組・回の収録フォルダから指定してください。')
    o.folder=folder
    o.work=checked(o.episode/'作業')
    if o.work.exists() and (not o.work.is_dir() or any(p.is_symlink() for p in o.work.rglob('*'))):
        stop('この回の作業先を確認してください。リンクは使えません。')
    # 回の開始時の用途を固定する。旧版の了解記録は両方を使用した回。
    if o.work.exists() and any(o.work.iterdir()):
        snapshot=o.work/'用途.json'
        if snapshot.is_file():
            saved=read(snapshot)
            if saved.get('回')!=normalized(str(location(o.episode))) or type(saved.get('Auphonic'))!=bool:stop('回の用途記録を確認してください。')
            o.profile=dict(o.profile,用途=mode(saved),Auphonic=saved['Auphonic'] and mode(saved)!=CUT)
        else:o.profile=dict(o.profile,用途=BOTH,Auphonic=o.profile.get('音質希望',o.profile.get('Auphonic',False)))
        marker=o.work/'出演者の了解.json'
        try:owned=approved(o)
        except ValueError:owned=False
        if not owned:
            stop('同名の「作業」がこの回のキットの物と確認できません。上書きせず停止します。')
        if any(p.is_file() and p.stat().st_nlink!=1 for p in o.work.rglob('*')):
            stop('作業内にリンクがあります。')
    if (o.work/'この回はMac内.json').exists():
        if read(o.work/'この回はMac内.json')!={'回':str(o.episode),'選択':'Mac内'}:stop('この回の音声処理の指定を確認してください。')
        o.profile=dict(o.profile,Auphonic=False)
    saved=o.work/'今回だけ.json'
    o.overrides=read(saved) if saved.exists() else {}
    if getattr(o,'clear_once',False):o.overrides={}
    o.config=settings(o.show_dir,getattr(o,'once',None),o.cmd=='settings',o.overrides)
    if o.profile.get('Auphonic'):o.config.setdefault(DENOISE,'dynamic')
    if o.cmd=='settings':
        print('この回の用途　'+mode(o.profile))
        if mode(o.profile)==CUT:print('音質の設定値はこの回では無効です。外部送信・ノイズ軽減・話者音量揃え・音圧調整は使いません。')
    if o.cmd=='settings' and mode(o.profile)!=CUT and (o.profile.get('Auphonic') or (o.work/'この回はMac内.json').exists()):
        print('音声処理　'+('Auphonic' if o.profile['Auphonic'] else 'この回はMac内'))
    if o.cmd=='settings' and (o.work/'選択.json').exists():
        note=pending(o)
        if note:print(note)


def show_settings(o):
    if o.show is not None:
        if o.audio:stop('番組名か収録場所のどちらか一方を指定してください。')
        name_ok(o.show)
        settings(safe(SHOWS/o.show),o.once,True)
        print('番組の用途　'+mode(profile(SHOWS/o.show)))
    else:bind(o)


def inventory():
    for name in names():
        folders=sorted(p.name for p in home(SHOWS/name).iterdir() if p.is_dir() and not p.is_symlink()
                       and not p.name.startswith('.') and ((p/'収録').is_dir() and not (p/'収録').is_symlink() or any(f.suffix.lower() in AUDIO for f in p.iterdir())))
        print(name+'　'+('、'.join(folders) or '収録のある回はまだありません'))

FILLER='フィラーを候補に出す'


CUSTOM_TIP='過去の編集プロジェクトか完成音源を読ませると、番組に合わせられます。'


def custom_notice(show,stage,record=False):
    """番組別の案内履歴。設定や文章の判断条件には含めない。"""
    if stage not in ('セットアップ','初回編集','辞退','対応済み'):stop('案内の種類を確認してください。')
    def flag(kind):return safe(show/('.カスタマイズ案内-'+kind))
    if any(flag(k).exists() for k in (stage,'辞退','対応済み')):return ''
    if record:
        try:
            with flag(stage).open('x',encoding='utf8') as f:f.write(stage+'\n')
        except FileExistsError:return ''
    return CUSTOM_TIP if stage in ('セットアップ','初回編集') else ''


def consent_record(o):
    return {'回':normalized(str(location(o.episode))), '出演者全員の了解':'了解済み'}


def remember(o):
    if not o.work.exists() or not any(o.work.iterdir()):
        o.work.mkdir(exist_ok=True)
        if '用途' not in o.profile:return
        with (o.work/'用途.json').open('x',encoding='utf8') as f:
            json.dump(dict(回=normalized(str(location(o.episode))),用途=mode(o.profile),Auphonic=bool(o.profile.get('Auphonic'))),f,ensure_ascii=False)

def approved(o):
    if mode(o.profile)==QUALITY:return (o.work/'用途.json').is_file()
    path=o.work/'出演者の了解.json'
    return path.is_file() and read(path)==consent_record(o)


def consent(o):
    if o.answer!='了解済み':stop('この回について本人から「了解済み」と返事があるまで進めません。')
    remember(o)
    if not approved(o):
        path=o.work/'出演者の了解.json'
        if path.exists():stop('別の回の了解記録か内容の異なる記録があります。上書きしません。')
        with path.open('x',encoding='utf8') as f:
            json.dump(consent_record(o),f,ensure_ascii=False)
    print('この回の出演者全員の了解を記録しました。')


def pause_text(config,multi):
    def length(k):
        half=config[k]/2
        return max(.08,half)+max(.12,half)
    normal=length('詰めた後に残す秒')
    change=length('話者交代で残す秒')
    detail=f'通常は合計{normal:g}秒、話者の交代を検出した所は合計{change:g}秒' if multi else f'話者を区別せず前後に合計{normal:g}秒'
    return f'{config["無音_切る秒"]:g}秒以上の無音を自動で詰めるときは、{detail}残します。'

def question(o):
    if approved(o):
        print('この回は了解済みです。')
        return
    multi=sum(p.suffix.lower() in AUDIO and p.is_file() for p in o.folder.iterdir())>1
    fillers='「えーと」などは候補だけ出します。' if o.config[FILLER] else '「えーと」などは候補に出しません。'
    intro='文字起こしはこのMacで行います。'
    if o.profile.get('Auphonic'):intro+='Auphonicへの音声送信は別に確認します。'
    print(f'「{o.episode.name}」の文字起こしの文章をAIに渡すことは、出演者全員に了解済みですか？'
          +intro+pause_text(o.config,multi)+fillers+'了解済みなら「了解済み」と答えてください。')


def conditions(o):
    # 音の仕上げや無音判定は書き出し時に反映。文章の判断に使う入力だけを照合する。
    return {'共通の判断基準':digest(safe(ROOT/'共通/判断基準.md')),
            '番組の指示':digest(safe(o.show_dir/'指示.md')),
            '判断用の文章':digest(o.work/'判断用.tsv'),
            '文字起こし':digest(o.work/'文字起こし.json'),
            FILLER:o.config[FILLER]}


def token(o,now):
    raw=json.dumps([str(location(o.folder)),now],sort_keys=True)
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
