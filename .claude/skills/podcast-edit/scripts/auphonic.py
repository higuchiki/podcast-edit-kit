"""送信は明示操作だけ。編集・字幕・再開処理から新しい依頼を作らない。"""
from pathlib import Path
import json,math,os,re,shutil,tempfile,uuid,zipfile
import sound,sync,storage,remote,mastering,programs
from sound import stop,read,digest,clock_text

JOB='Auphonic依頼.json'
CHECK='Auphonic枠確認.json'
META='Auphonic結果.json'


def audio_key(d,room,method):
    # 追加前の受取音声は常にdynamicだったので、その識別子を保つ。
    return [digest(d/'測定.json'),room]+([] if method=='dynamic' else [method])


def payload(title,n,room,method='dynamic'):
    if room not in ('同室','別々'):stop('同じ部屋ですか、別々の場所ですか？')
    if method not in programs.METHODS:stop('Auphonicのノイズ除去の指定を確認してください。')
    track=dict(denoise=True,denoisemethod=method,filtering=True,filtermethod='autoeq',
               levelerstrength=100,compressor='auto',normloudness=True,loudnesstarget=-24,maxpeak=99.0,loudnessmethod='program')
    alg=dict(leveler=True,gate=True,crossgate=room=='同室',normloudness=True,loudnesstarget=-24,
             silence_cutter=False,filler_cutter=False,cough_cutter=False)
    return dict(metadata=dict(title=title),is_multitrack=True,algorithms=alg,
                output_files=[dict(format='tracks',ending='wav.zip')],
                multi_input_files=[dict(id=f'track_{i:02d}',type='multitrack',algorithms=track)
                                   for i in range(1,n+1)])


def quota(client,seconds):
    user=client.api('GET','/user.json')
    credit=float(user['credits'])*3600
    if not math.isfinite(credit) or credit<0:stop('残り枠を確認できません。送信しません。')
    kind=str(user.get('account_type') or user.get('plan') or '').lower()
    paid=kind in ('paid','subscription','recurring','one_time','one-time','purchased') or user.get('is_paid') is True
    free=kind in ('free','trial') or user.get('is_paid') is False
    if user.get('is_free') is True:free=True
    if user.get('is_free') is False and not free:paid=True
    for field in ('one_time_credits','purchased_credits','credits_one_time'):
        if float(user.get(field) or 0)>=seconds/3600:paid=True
    label='有料枠あり' if paid else '無料' if free else '種類不明'
    print(f'Auphonic（{label}）　残り {clock_text(credit)}、今回 {clock_text(seconds)}（分:秒）。')
    if seconds>=1200 and not paid:
        stop('20分以上で有料枠を確認できません。継続プラン・買い切り・Mac内の処理のどれにしますか？')
    if credit<seconds:stop('残り枠が不足しています。継続プラン・買い切り・Mac内の処理のどれにしますか？')
    if not (free or paid):stop('アカウントの種類を確認できません。送信しません。')
    return label


def record(path,value,first=False):
    if first:
        with path.open('x',encoding='utf8') as f:
            json.dump(value,f,ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        return
    with tempfile.NamedTemporaryFile(dir=path.parent,mode='w',encoding='utf8',delete=False) as f:
        json.dump(value,f,ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name,path)


def cached(d,key,count):
    import assets
    return (assets.valid(d,'外部音声',META) and read(d/META)['key']==key and
            all(assets.valid(d,'外部音声',f'受取{i:02d}.flac') for i in range(1,count+1)))


def check_signal(src,dst):
    # 頭・中・終盤で十分強い箇所を抽出。包絡のずれと波形の対応を両方確認。
    x,y=sync.decode(src),sync.decode(dst)
    a,b=sync.envelope(x),sync.envelope(y)
    n=min(len(a),len(b))
    if n<50:stop('音が短く対応を確認できません。')
    floor=max(a)-30
    tested=0
    for k in range(3):
        lo,hi=k*n//3,(k+1)*n//3
        # 変化の大きい部分を優先し、無音だけの区間は使わない。
        indices=[i for i in range(max(1,lo),hi) if a[i]>floor]
        if not indices:continue
        center=max(indices,key=lambda i:abs(a[i]-a[i-1]))
        start=max(0,center-50)
        end=min(n,center+51)
        left=max(0,start-25)
        env=sync.ncc(a[start:end],b[left:end+25])
        if env and max(env)>.65 and max(env)>env[start-left]+.09 and abs(env.index(max(env))+left-start)>1:
            stop('話者か音の位置が合いません。受け取った音は使いません。')
        pos=max(0,min(n*40-1200,center*40-400))
        l=max(0,pos-160)
        corr=sync.ncc(x[pos:pos+1200],y[l:pos+1360])
        if not corr or max(corr)<.32 or max(corr[max(0,pos-l-40):pos-l+41])<max(corr)-.06:
            stop('話者または音の位置を照合できません。元の録音を確認してください。')
        tested+=1
    if not tested:stop('話者を確認できる音がありません。')


def unpack(archive,raw,dest,frames):
    with zipfile.ZipFile(archive) as z:
        files=[p for p in z.infolist() if p.filename.lower().endswith('.wav')]
        if len(files)!=len(raw) or {Path(f.filename).name for f in files}!={p.name for p in raw}:
            stop('話者の本数か識別名が一致しません。')
        for i,p in enumerate(raw,1):
            member=next(f for f in files if Path(f.filename).name==p.name)
            if member.file_size>frames*sound.STEP*16+1048576:stop('受取音声の容量が想定を超えました。')
            source=dest.parent/f'受信{i}.wav'
            with z.open(member) as f,source.open('xb') as g:shutil.copyfileobj(f,g)
            with source.open('rb') as f:header=f.read(12)
            if header[:4] not in (b'RIFF',b'RF64') or header[8:]!=b'WAVE':
                stop('受け取った音はWAV形式ではありません。')
            st,_=sound.probe(source)
            if st['channels']!=1 or not st['codec_name'].startswith('pcm_'):
                stop('話者別のモノラルWAVを確認できません。')
            if abs(float(st['duration'])-frames/sound.FPS)>1/48000:
                stop('受け取った音の長さが違います。ジングルなどの有無を確認してください。音は切らずに停止しました。')
            destfile=dest/f'受取{i:02d}.flac'
            sound.ff('-i',source,'-ar','48000','-c:a','flac','-sample_fmt','s32',destfile)
            if int(sound.probe(destfile)[0]['duration_ts'])!=frames*sound.STEP:
                stop('受取音声のサンプル数が合いません。')
            check_signal(p,destfile)


def handle(o,paths,d):
    try:_run(o,paths,d)
    except SystemExit as e:
        stop(str(e)+'\nMac内の処理へ自動では切り替えません。どうしますか？')
    except Exception:
        stop('通信・認証・結果の確認に失敗しました。再送せず、依頼があれば状態を確認してください。Mac内の処理へは切り替えていません。どうしますか？')


def _run(o,paths,d):
    import assets
    if not o.profile.get('Auphonic'):stop('この番組はMac内の処理です。')
    if o.cmd=='cloud-local':
        if o.answer!='Mac内':stop('本人がこの回はMac内での処理を選んだ場合だけ変更できます。')
        record(d/'この回はMac内.json',{'回':str(o.episode),'選択':'Mac内'},True)
        print('この回だけMac内で処理します。送信済みの依頼は取り消されません。')
        return
    room=programs.room(o.profile)
    method=o.config[programs.DENOISE]
    if len(paths)!=int(o.profile['録り方'].split()[0]):stop('録音本数と登録人数が違います。')
    if not assets.valid(d,'解析','測定.json'):stop('解析結果を確認してください。')
    m=read(d/'測定.json')
    key=audio_key(d,room,method)
    job=d/JOB
    check=d/CHECK
    if cached(d,key,len(paths)):
        print('この回の受取音声を再利用します。再送はありません。')
        return
    # 完了した依頼だけを世代の境界にする。途中で切断しても同じ依頼に戻る。
    generation=None
    if (d/META).exists():
        if not assets.valid(d,'外部音声',META):stop('前回の受取記録を確認できません。再送しません。')
        previous_key=read(d/META)['key']
        if previous_key[0]!=key[0]:stop('前回から素材か同期が変わりました。送信しません。')
        if previous_key!=key:
            generation=digest(d/META)
            job=d/f'Auphonic再依頼-{generation}.json'
    answer='再送了解済み' if generation else '了解済み'
    frames=assets.full_frames(m)
    duration=max(m['長さ'],frames/sound.FPS)
    if job.exists():
        if o.cmd!='cloud-resume':stop('依頼記録があります。再送せず、状態確認だけを行ってください。')
        state=read(job)
        if state['key']!=key or state['了解']!=answer or state['回']!=str(o.episode):
            stop('送信時の回または素材と一致しません。')
    elif o.cmd=='cloud-resume':stop('この回の送信記録がありません。')
    elif o.cmd=='cloud-check':
        kind=quota(remote.Client(),duration)
        if check.exists():
            previous=read(check)
            if not isinstance(previous,dict) or previous.get('episode')!=str(o.episode):
                stop('既存の枠確認記録の内容が違います。上書きしません。')
        record(check,dict(key=key,kind=kind,episode=str(o.episode),generation=generation),not check.exists())
        if generation:
            print(f'録り方またはノイズ除去の設定が変わりました。現在は{room}、ノイズ除去は{method}です。送り直すと再び枠を使います。出演者全員の了解を得て再送してよいですか？ よければ「再送了解済み」と答えてください。')
            return
        print('この回の全員の音源をAuphonicに送り、枠を使います。出演者全員の送信の了解を得て、今回の処理を開始してよいですか？ よければ「了解済み」と答えてください。')
        return
    elif (o.answer!=answer or not check.is_file() or read(check).get('key')!=key
          or read(check).get('generation')!=generation or read(check).get('episode')!=str(o.episode)):
        if generation:stop('再送すると再び枠を使います。先に今回の枠を確認し、本人の再送の了解を得てください。')
        stop('先に今回の枠を確認して、送信について本人の明答を得てください。')
    storage.check_space(duration,len(paths),shutil.disk_usage(d).free,phase='初回',aligned=True)
    with storage.stage(d,'外部音声') as dest:
        aligned=sync.materialize(paths,dest.parent/'同期',m.get('同期'))
        raw=[]
        for i,path in enumerate(aligned,1):
            target=dest.parent/f'track_{i:02d}.wav'
            sound.cut(path,target,[(0,frames)],False,pad_tail=True)
            raw.append(target)
        client=remote.Client()
        if o.cmd=='cloud-send':
            if quota(client,duration)!=read(check)['kind']:stop('契約状況が変わりました。残り枠を再確認してください。')
            state=dict(key=key,回=str(o.episode),了解=o.answer,title='episode-'+uuid.uuid4().hex)
            if generation and digest(d/META)!=generation:stop('受取結果が変わりました。再送しません。')
            record(job,state,True)
            created=client.api('POST','/productions.json',payload(state['title'],len(raw),room,method))
            prod=created.get('uuid')
            if not valid_id(prod):stop('依頼番号が不明です。状態を確認してください。')
            state['uuid']=prod
            record(job,state)
            for path in raw:client.upload(prod,path.stem,path)
            client.api('POST',f'/production/{prod}/start.json')
        elif 'uuid' not in state:
            listing=client.api('GET','/productions.json')
            matches=[v for v in listing if v.get('metadata',{}).get('title',v.get('title'))==state['title']]
            if len(matches)!=1 or not valid_id(matches[0].get('uuid')):stop('依頼の有無が不明です。Auphonicの画面で確認してください。')
            state['uuid']=matches[0]['uuid']
            record(job,state)
        prod=state['uuid']
        if not valid_id(prod):stop('依頼番号を確認できません。')
        data=client.api('GET',f'/production/{prod}.json')
        if data.get('uuid',prod)!=prod or data.get('metadata',{}).get('title',state['title'])!=state['title']:
            stop('依頼と結果の対応を確認できません。')
        status=data.get('status_string')
        if status in ('Error','Failed'):stop('Auphonicの処理が失敗しました。')
        if status!='Done':
            print('依頼は完了していません。再送せず、後で状態を確認してください。')
            return
        links=[f.get('download_url') for f in data['output_files'] if f.get('format')=='tracks']
        if len(links)!=1 or not links[0]:stop('話者別の結果を確認できません。')
        archive=dest.parent/'tracks.zip'
        client.download(links[0],archive)
        unpack(archive,raw,dest,frames)
        sound.mix(raw,dest.parent/'前.wav')
        sound.save(dest/META,dict(key=key,依頼=state['title'],before=[sound.stats(p) for p in raw+[dest.parent/'前.wav']]))
    print('話者別の音声の対応・長さ・位置を確認して保存しました。')


def valid_id(value):
    return isinstance(value,str) and bool(re.fullmatch('[a-zA-Z0-9_-]{1,100}',value))


def decode(paths,source,d,m,c):
    # 受取後の音量を保持。編集中だけ24bit PCMに展開し、配布MP3を再圧縮しない。
    key=audio_key(source,c['_cloud'],c[programs.DENOISE])
    if not cached(source,key,len(paths)):stop('確認済みの受取音声がありません。再送せず停止します。')
    d.mkdir()
    for i in range(1,len(paths)+1):
        sound.ff('-i',source/f'受取{i:02d}.flac','-c:a','pcm_s24le',d/f'処理済{i:02d}.wav')


def encode(src,out,frames,pad):
    sound.ff('-i',src,'-af',f'apad=pad_len={pad*sound.STEP}','-ac','1','-ar','48000','-c:a','libmp3lame','-b:a','256k',out)
    st,_=sound.probe(out)
    if (st['codec_name'],int(st['bit_rate']),int(st['sample_rate']),int(st['channels']))!=('mp3',256000,48000,1):
        stop('MP3の形式が違います。')
    result=sound.ff('-i',out,'-map','0:a','-f','framecrc','-').stdout.splitlines()
    size=sum(int(line.split(b',')[3]) for line in result if not line.startswith(b'#'))
    if size!=(frames+pad)*sound.STEP:stop('MP3の復号後の長さが違います。')
    check_signal(src,out)
