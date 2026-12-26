"""提出場所は回と未受理の番号から決める。受け取ったパスをそのまま開かない。"""
import contextlib,hashlib,json,os,re,stat
from pathlib import Path
import programs
from sound import stop

LIMIT=1024*1024

def relative(o,token):
    if not re.fullmatch('[0-9a-f]{20,64}',token):stop('受付番号を確認してください。')
    def key(path):
        return hashlib.sha256(programs.normalized(str(path)).encode()).hexdigest()[:20]
    return Path('提出用',key(o.show_dir),key(o.episode),token+'.json')

@contextlib.contextmanager
def folder(path,create):
    flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
    with contextlib.ExitStack() as stack:
        fd=os.open(programs.ROOT,flags)
        stack.callback(os.close,fd)
        for part in path.parent.parts:
            if create:
                try:os.mkdir(part,0o700,dir_fd=fd)
                except FileExistsError:pass
            fd=os.open(part,flags,dir_fd=fd)
            stack.callback(os.close,fd)
        yield fd

def announce(o,token):
    path=relative(o,token)
    try:
        with folder(path,True) as fd:
            try:info=os.stat(path.name,dir_fd=fd,follow_symlinks=False)
            except FileNotFoundError:pass
            else:
                if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:stop('提出先にリンクや別形式の項目があります。')
    except OSError:stop('提出用フォルダを開けません。リンクや権限を確認してください。')
    print('提出先 '+path.as_posix())

def receive(o,token):
    path=relative(o,token)
    if o.submit!=token or o.file!=path.as_posix():
        stop('受付番号と提出先が一致しません。この回の提出先を確認してください。')
    try:
        with folder(path,False) as fd:
            with os.fdopen(os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),'rb') as f:
                info=os.fstat(f.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:stop('提出にはリンクのない通常ファイルを使ってください。')
                if info.st_size>LIMIT:stop('提出は1MiBまでです。')
                data=f.read(LIMIT+1)
                if len(data)>LIMIT or len(data)!=info.st_size:stop('提出ファイルの大きさを確認してください。')
    except OSError:stop('提出ファイルを開けません。提出先とリンクの有無を確認してください。')
    try:return json.loads(data.decode('utf-8-sig'))
    except (ValueError,RecursionError):stop('未受理です。提出ファイルのJSONを確認してください。')
