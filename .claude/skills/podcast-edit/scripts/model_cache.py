"""音声認識の手元のファイルだけを確認する。照会では通信しない。"""
import json,os,struct
from pathlib import Path
from sound import stop

MLX='mlx-community/whisper-large-v3-turbo'
FAST='large-v3-turbo'

def repo(kind):
    if kind=='mlx_whisper':return MLX
    if kind=='faster_whisper':
        from faster_whisper import utils
        name=getattr(utils,'_MODELS',{}).get(FAST)
        if not name:stop('この文字起こしソフトの取得先を確認できません。字幕を指定してください。')
        return name
    return None

def complete(path,kind):
    try:
        config=json.loads((path/'config.json').read_text())
        if not isinstance(config,dict) or not config:return False
        if kind=='faster_whisper':
            return (path/'model.bin').stat().st_size>100_000_000 and (path/'tokenizer.json').stat().st_size>0
        p=path/'weights.safetensors'
        if not p.exists():
            import zipfile
            p=path/'weights.npz'
            return p.stat().st_size>100_000_000 and zipfile.is_zipfile(p)
        with p.open('rb') as f:
            n=struct.unpack('<Q',f.read(8))[0]
            if n>16_000_000:return False
            header=json.loads(f.read(n))
        end=max(v['data_offsets'][1] for k,v in header.items() if k!='__metadata__')
        return end>100_000_000 and p.stat().st_size==8+n+end
    except (OSError,ValueError,TypeError,KeyError,AttributeError,IndexError,struct.error):
        return False

def local(kind):
    name=repo(kind)
    if not name:return None
    home=Path(os.getenv('HF_HOME',Path(os.getenv('XDG_CACHE_HOME',Path.home()/'.cache'))/'huggingface')).expanduser()
    hub=Path(os.getenv('HF_HUB_CACHE',os.getenv('HUGGINGFACE_HUB_CACHE',home/'hub'))).expanduser()
    base=hub/('models--'+name.replace('/','--'))
    folder=base/'snapshots'
    ref=base/'refs/main'
    preferred=ref.read_text().strip() if ref.is_file() else ''
    for p in sorted(folder.glob('*'),key=lambda p:p.name!=preferred):
        if p.is_dir() and complete(p,kind):return str(p)
    return None

def question(kind):
    return f'文字起こし用の Whisper large-v3-turbo（約1.6GB）がまだありません。Hugging Face の {repo(kind)} から取得してよいですか？'

def status(kind):
    if not kind:return '文字起こしの道具がありません。字幕を使う場合は不要です。'
    return '文字起こしの準備はできています。' if local(kind) else question(kind)

def select(kind,allowed=False):
    if not kind:stop(status(kind))
    path=local(kind)
    if path:return path
    if not allowed:stop(question(kind))
    return repo(kind) if kind=='mlx_whisper' else FAST
