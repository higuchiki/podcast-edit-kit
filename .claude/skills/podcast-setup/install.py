"""固定コミットの配布表に従って、検査済みのファイルだけを反映する。"""
import argparse,hashlib,json,os,re,sys,tempfile,unicodedata,urllib.request,urllib.parse
from pathlib import Path,PurePosixPath
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
MANIFEST='.claude/skills/podcast-setup/files.json'
STATE='.claude/skills/podcast-setup/installed.json'
REMOTE='https://raw.githubusercontent.com/higuchiki/podcast-edit-kit/'
def read(p):
    return json.loads(p.read_text(encoding='utf8'))
def sha(data):
    return hashlib.sha256(data).hexdigest()
def fetch(commit,name):
    with urllib.request.urlopen(REMOTE+commit+'/'+urllib.parse.quote(name),timeout=60) as response:
        if not response.geturl().startswith(REMOTE+commit+'/'):raise ValueError('取得先が変わりました')
        return response.read()
def target(name):
    p=PurePosixPath(name)
    if p.is_absolute() or '..' in p.parts or str(p)!=name or '\\' in name or not p.parts:raise ValueError('配布表のパスが不正です')
    if p.parts[0]=='番組' and p.parts[:2]!=('番組','_テンプレート'):raise ValueError('番組のデータは変更しません')
    dst=ROOT/p
    for item in [dst,*dst.parents]:
        if item==ROOT:break
        if item.is_symlink():raise ValueError('リンクには書き込めません')
    return dst
def install(commit,choice,upgrade=False,migrate=False):
    if not re.fullmatch('[0-9a-f]{40}',commit):raise ValueError('40桁のコミットを指定してください')
    state=target(STATE)
    previous=read(state) if state.exists() else {}
    raw=fetch(commit,MANIFEST)
    catalog=json.loads(raw)
    files=catalog['files']
    if not isinstance(catalog['version'],int) or not files:raise ValueError('配布表が不正です')
    if previous.get('commit')==commit and sha(raw)!=previous.get('manifest'):
        raise ValueError('固定した版の配布表と一致しません')
    groups=set(catalog['choices'][choice])
    if previous:
        if (previous['version']!=catalog['version'] or previous['commit']!=commit) and not upgrade:
            raise ValueError('版が違います。導入済みの全機能を同じ版にそろえてよいですか？')
        groups.update(previous['groups'])
    elif target('.claude/skills/podcast-edit/scripts/kit.py').exists():
        if not migrate:raise ValueError('一式が入っています。両方の機能を同じ版へ移してよいですか？')
        groups.update(catalog['choices']['音質＋カット'])
    chosen={n:v['sha256'] for n,v in files.items() if v['group'] in groups}
    if not chosen or not groups<=set(v['group'] for v in files.values()):raise ValueError('配布表が不完全です')
    if set(previous.get('files',{}))-set(chosen):raise ValueError('旧版にだけあるファイルがあります。別フォルダへの移行が必要です')
    names=set()
    plan={}
    expected={}
    for name,digest in chosen.items():
        dst=target(name)
        key=unicodedata.normalize('NFC',name).casefold()
        if key in names or name in (STATE,MANIFEST):raise ValueError('配布表に重複があります')
        names.add(key)
        if dst.exists():
            if not dst.is_file():raise ValueError('同名フォルダがあります')
            current=sha(dst.read_bytes())
            if name.startswith('番組/'):continue
            if name.startswith('共通/') and (name!='共通/判断基準.md' or current!=files[name].get('previous')):continue
            if current==digest:continue
            if current!=previous.get('files',{}).get(name) and not (not previous and migrate and current in (files[name].get('legacy'),files[name].get('previous'))):
                raise ValueError('変更済みのファイルを保護しました。'+name)
        expected[name]=current if dst.exists() else None
        plan[name]=digest
    receipt=dict(manifest=sha(raw),version=catalog['version'],commit=commit,groups=sorted(groups),files=chosen)
    # 取得中は利用先を変更しない。書込みの失敗時は反映済みの分だけ逆順で戻す。
    with tempfile.TemporaryDirectory(dir=ROOT.parent,prefix='.setup-') as tmp:
        stage=Path(tmp)
        def put(name,b):
            p=stage/'new'/name
            p.parent.mkdir(parents=True,exist_ok=True)
            with p.open('xb') as f:f.write(b)
        for name,digest in plan.items():
            payload=fetch(commit,name)
            if sha(payload)!=digest:raise ValueError('照合不一致 '+name)
            put(name,payload)
            if sha((stage/'new'/name).read_bytes())!=digest:raise ValueError('保存後の照合不一致')
        put(MANIFEST,raw)
        put(STATE,json.dumps(receipt,ensure_ascii=False,indent=2).encode())
        for name,prior_hash in expected.items():
            dst=target(name)
            if (sha(dst.read_bytes()) if dst.exists() else None)!=prior_hash:
                raise ValueError('取得中に保存先が変わりました')
        done=[]
        created=[]
        try:
            for name in [*plan,MANIFEST,STATE]:
                dst=target(name)
                for folder in reversed(dst.parents):
                    if ROOT in folder.parents and not folder.exists():
                        folder.mkdir()
                        created.append(folder)
                prior=stage/'before'/name
                if dst.exists():
                    prior.parent.mkdir(parents=True,exist_ok=True)
                    import shutil
                    shutil.copy2(dst,prior)
                done.append((name,dst,prior))
                os.replace(stage/'new'/name,dst)
        except BaseException:
            for name,dst,prior in reversed(done):
                if prior.exists():os.replace(prior,dst)
                elif dst.exists():os.replace(dst,stage/'new'/name)
            for i,folder in enumerate(reversed(created)):
                if not any(folder.iterdir()):os.replace(folder,stage/('empty'+str(i)))
            raise
    print('導入確認',catalog['version'],*sorted(groups),len(chosen),'点')
def main():
    p=argparse.ArgumentParser()
    p.add_argument('--commit')
    p.add_argument('--install',choices=['セットアップ','音質だけ','カットだけ','音質＋カット'])
    p.add_argument('--upgrade',action='store_true')
    p.add_argument('--migrate',action='store_true')
    o=p.parse_args()
    state=target(STATE)
    if not o.install:
        defaults=target('共通/利用.json')
        default=read(defaults)['用途'] if defaults.exists() else '音質＋カット'
        print('何に使いますか？ ① 音質だけ　② カットだけ　③ 音質＋カット（初期値は'+default+'）')
        if state.exists():print('導入済み　'+'、'.join(read(state)['groups']))
        return
    commit=o.commit or (read(state)['commit'] if state.exists() else '')
    install(commit,o.install,o.upgrade,o.migrate)
if __name__=='__main__':
    try:main()
    except (KeyError,ValueError,OSError) as e:sys.exit('導入を中止しました。'+str(e))
