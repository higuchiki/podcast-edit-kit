"""同期・仕上げ・録画の固定部分と、選択で変わる部分を分離する。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sound, sync, storage, timeline, shutil

def valid(d,phase,name):
    index=d/f'.生成記録-{phase}.json'
    p=d/name
    return p.is_file() and index.exists() and sound.read(index).get(name)==sound.digest(p)

def needs_audio(paths,d,key):
    return not (valid(d,'音源','音源情報.json') and sound.read(d/'音源情報.json')['key']==key and all(
        valid(d,'音源',f'処理済{i:02d}.wav') for i in range(1,len(paths)+1)))

def prepare(paths,d,m,c,zoom,edited=None,changed=None,mix=True,phase="初回",full_copies=0,verified=False):
    model=m.get('同期')
    video_key=[sound.digest(zoom),model and model['frames'],model and model['video_pad']] if zoom else None
    need_video=zoom and not (valid(d,'映像','録画情報.json') and sound.read(d/'録画情報.json')==video_key
                             and valid(d,'映像','映像のみ.mp4'))
    key=audio_key(d,c)
    need_audio=not verified and needs_audio(paths,d,key)
    duration=m['長さ']
    video_seconds=max(duration,float(sound.probe(zoom,'v')[1]['duration'])) if need_video else 0
    storage.check_space(duration,len(paths),shutil.disk_usage(d).free,video_seconds,
                        zoom.stat().st_size if need_video else 0,phase=phase,
                        aligned=bool(model and not model['unchanged']),masters=need_audio,
                        edited=edited,changed=changed,mix=mix,full_copies=full_copies,denoise=c['ノイズ軽減'],balance=c['話者音量揃え'])
    def video():
        if not zoom:return
        if not need_video:
            print('映像を再利用')
            return
        with storage.stage(d,'映像') as dest:
            timeline.video_file(dest,zoom,model)
            sound.save(dest/'録画情報.json',video_key)
        print('映像を変換')
    def audio():
        if not need_audio:
            print('話者別の処理済み音声を再利用')
            return
        with storage.stage(d,'音源') as dest:
            aligned=sync.materialize(paths,dest.parent/'同期用',model)
            before=sound.masters(aligned,dest,[(0,full_frames(m))],c,m['話者活動'])
            sound.save(dest/'音源情報.json',dict(key=key,before=before))
        print('話者別の音声を処理')
    with ThreadPoolExecutor(max_workers=2) as pool:
        movie=pool.submit(video)
        audio()
        movie.result()


def full_frames(m):
    # 保存済みの秒数は小数6桁。整数の同期尺を優先する。
    return m['同期']['frames'] if m.get('同期') else int(m['長さ']*sound.FPS+0.00002)


def audio_key(d,c):
    m=sound.read(d/'測定.json')
    legacy=int(m['長さ']*sound.FPS+1e-6)
    # 旧版で末尾の1フレームを落とした場合だけ処理済み音声の再利用を解除。
    extra=[full_frames(m)] if legacy!=full_frames(m) else []
    return extra+[sound.digest(d/'測定.json')]+[c[k] for k in ('ノイズ軽減','話者音量揃え','音圧調整','目標ラウドネス','ピーク上限')]


def render(paths,source,d,m,c,keep,reductions,zoom,phase,full,verified=False):
    old=sound.read(source/'再利用.json') if valid(source,'編集','再利用.json') else {}
    runs=[list(x) for x in keep]
    same=old.get('key')==audio_key(source,c) and old.get('keep')==runs
    final=[]
    changed=[]
    for i,p in enumerate(paths,1):
        name=f'話者{i:02d}_{p.stem}.wav'
        if (same and old['reductions'].get(p.name,[])==reductions.get(p.name,[])
                and valid(source,'編集',name)):
            final.append(source/name)
        else:
            changed.append(i-1)
            final.append(d/name)
    remix=bool(changed) or not all(valid(source,'編集',n) for n in ['仕上がり.wav','試し聴き.mp3','判定.json','判定表.md'])
    # 減音の座標は切る前のサンプル。採用したカットは再利用条件に含めない。
    tracks=[]
    copies=[]
    key=audio_key(source,c)
    cache=dict(old.get('full',{})) if old.get('key')==key else {}
    for i,p in enumerate(paths,1):
        master=source/f'処理済{i:02d}.wav'
        spans=sorted(full.get(p.name,[]))
        name=f'減音済{i:02d}.wav'
        if not spans:
            tracks.append(master)
        elif cache.get(name)==spans and valid(source,'編集',name):
            tracks.append(source/name)
        else:
            tracks.append(d/name)
            copies.append((master,d/name,spans))
            cache[name]=spans
    prepare(paths,source,m,c,zoom,sum(b-a for a,b in keep)/sound.FPS,len(changed),remix,phase,len(copies),verified)
    for master,target,spans in copies:
        shutil.copyfile(master,target)
        sound.attenuate(target,spans)
    meta=sound.read(source/'音源情報.json')
    def splice(index):
        dest=final[index]
        sound.cut(source/f'処理済{index+1:02d}.wav',dest,keep,False)
        sound.attenuate(dest,reductions.get(paths[index].name,[]))
    print('切り出し直す話者番号', [n+1 for n in changed])
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(splice,changed))
    if remix:
        mix=d.parent/'合計.wav'
        sound.mix(final,mix)
        total=d/'仕上がり.wav'
        sound.ff('-i',mix,'-c:a','pcm_s24le',total)
        expected=sum(b-a for a,b in keep)*sound.STEP
        for path in final+[total]:
            stream,_=sound.probe(path)
            if int(stream['duration_ts'])!=expected or stream['time_base']!='1/48000':
                sound.stop('計算と音声の長さが一致しません')
        def measure(i):
            if i==len(paths):return sound.stats(total)
            if i in changed:return sound.stats(final[i])
            return old['after'][i]
        with ThreadPoolExecutor(max_workers=2) as pool:
            mp3=pool.submit(sound.ff,'-i',total,'-b:a','128k',d/'試し聴き.mp3')
            after=list(pool.map(measure,range(len(paths)+1)))
            mp3.result()
        if sound.levels(mix)[1]>0:sound.stop('音割れのおそれがあるため前回の結果を保ちました')
        sound.report(d,[p.name for p in paths],meta['before'],after,c['目標ラウドネス'],c['ピーク上限'])
    sound.save(d/'再利用.json',dict(key=meta['key'],keep=runs,reductions=reductions,after=after if remix else old['after'],full=cache))
    return tracks
