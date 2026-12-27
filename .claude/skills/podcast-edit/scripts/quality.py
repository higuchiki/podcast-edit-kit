"""全編をひとつのタイムラインにする。"""
import assets,timeline,sound,programs,sync,storage
from sound import FPS,read,stop
from delivery import delivery
die=stop

def status(o):
    d=o.work
    mode=programs.mode(o.profile)
    if mode==programs.QUALITY:
        if not (d/'案内.md').is_file():stop('この回の音質処理は終わっていません。')
        print((d/'案内.md').read_text().strip())
        if o.delivery or o.manual_delivery:print(delivery('',d)[4])
        if o.free_version:print('無料版は未確認です。')
        return

def quality_export(o,paths,source,c,zoom):
    if any((o.cut,o.lower,o.at,o.shorten is not None,o.repair,o.reset_repair is not None,o.restore,o.recut,o.cut_noise,o.reset_noise,o.reviewed)):
        die('音質だけの回です。カットを使う場合は用途の変更を頼んでください。')
    m=sound.read(source/'測定.json')
    frames=assets.full_frames(m)
    c['_quality']=True
    assets.prepare(paths,source,m,c,zoom)
    with storage.stage(source,'編集') as d:
        if '_cloud' in c:
            import auphonic
            audio=[]
            for i in range(1,len(paths)+1):
                audio.append(d/f'音声{i:02d}.mp3')
                auphonic.encode(source/f'受取{i:02d}.flac',audio[-1],frames,round(c['MP3再生遅れ秒']*FPS))
        else:audio=[source/f'処理済{i:02d}.wav' for i in range(1,len(paths)+1)]
        timeline.build(d,source,paths,audio,[(0,frames)],frames,[],{'雑音':{}},m,o,[],[],audio,{},c,zoom)
        title=timeline.project_title(o.episode)
        message=f'音質だけを整えました。{o.episode.name}/作業/{title}.drp をResolve 21.1以降で読み込んでください。「{title}」は頭合わせ後の全編で、声とマスターの効果が入っています。'
        if m.get('同期'):message+='\n'+sync.brief(paths,m['同期']).replace('全員.wav','全員.flac' if '_cloud' in c else '全員.wav')
        (d/'案内.md').write_text(message+'\n',encoding='utf8')
    return message


