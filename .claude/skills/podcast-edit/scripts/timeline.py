"""全編の音声・映像から同期後の同一区間を参照し、切れ目の外も残す。"""
import xml.etree.ElementTree as ET
from sound import FPS, ff, probe, stop, save


import re
EDIT=' 編集用'
def project_title(folder):
    name=folder.name
    m=re.search(r'(?:第\s*|[#＃]|\bEP\s*)(\d+)(?:\s*回)?',name,re.I) or re.match(r'^(\d+)(?:回|[ ._-]|$)',name)
    return m[1] if m else name


def time(n):
    return f"{n}/{FPS}s"


def rational(n):
    return dict(OTIO_SCHEMA="RationalTime.1",value=n,rate=FPS)


def span(a,n):
    return dict(OTIO_SCHEMA="TimeRange.1",start_time=rational(a),duration=rational(n))


def video_file(d,zoom,model):
    video = d/"映像のみ.mp4"
    pad=""
    if model:
        pad=f",tpad=start={model['video_pad']}:stop={model['frames']},trim=end_frame={model['frames']},setpts=PTS-STARTPTS"
    ff("-threads","2","-filter_threads","2","-xerror","-i",zoom,"-map","0:v:0","-an","-vf","fps=60,scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1"+pad,
       "-c:v","libx264","-threads","3","-preset","veryfast","-crf","17","-pix_fmt","yuv420p",video)

def write_xml(d,title,tracks,marks,total,file=None):
    # 無音の主ストーリーに各レーンを接続。空きは接続を作らず表す。
    from pathlib import Path
    sub=ET.SubElement
    root=ET.Element("fcpxml",version="1.8")
    res=sub(root,"resources")
    sub(res,"format",id="r1",name="FFVideoFormat1080p60",frameDuration=time(1),width="1920",height="1080")
    project=sub(sub(sub(root,"library"),"event",name=title),"project",name=title)
    seq=sub(project,"sequence",format="r1",duration=time(total),tcStart="0s",tcFormat="NDF",audioLayout="stereo",audioRate="48k")
    parent=sub(sub(seq,"spine"),"gap",name=title,start="0s",offset="0s",duration=time(total))
    ids={}
    lane=0
    for track in tracks:
        video=track['kind']=='Video'
        if not video:lane-=1
        pos=0
        for clip in track['children']:
            r=clip['source_range']
            n=r['duration']['value']
            if clip['OTIO_SCHEMA']=='Clip.2':
                ref=clip['media_references']['DEFAULT_MEDIA']
                path=Path(ref['target_url'])
                if path not in ids:
                    ids[path]='a'+str(len(ids))
                    attr=dict(hasVideo="1",format="r1") if video else dict(hasAudio="1",audioSources="1",audioChannels="1",audioRate="48000")
                    sub(res,'asset',id=ids[path],name=path.name,src=path.as_uri(),start="0s",
                        duration=time(ref['available_range']['duration']['value']),**attr)
                sub(parent,'asset-clip',ref=ids[path],name=track['name'],lane=str(1 if video else lane),offset=time(pos),
                    start=time(r['start_time']['value']),duration=time(n),enabled='1' if track['enabled'] and clip.get('enabled',True) else '0')
            pos+=n
        if pos>total:stop('タイムラインの長さが一致しません。')
    for frame,label in marks:sub(parent,'marker',start=time(frame),duration=time(1),value=label)
    (d/((file or title)+'.fcpxml')).write_bytes(b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n'+ET.tostring(root,encoding="utf-8"))



def mono(tr):
    if tr.get('kind')!='Audio':return
    tr.setdefault('metadata',{}).setdefault('Resolve_OTIO',{})['Audio Type']='Mono'
    for c in tr['children']:
        if c['OTIO_SCHEMA'].startswith('Clip.'):
            c.setdefault('metadata',{}).setdefault('Resolve_OTIO',{})['Channels']=[
                {'Source Channel ID':0,'Source Track ID':0}]


def clip(path,count,start,n):
    if start<0 or start+n>count:stop('タイムラインの素材範囲が不足しています。')
    ref=dict(OTIO_SCHEMA='ExternalReference.1',target_url=str(path.absolute()),available_range=span(0,count))
    item=dict(OTIO_SCHEMA='Clip.2',name=path.name,media_references={'DEFAULT_MEDIA':ref},
              active_media_reference_key='DEFAULT_MEDIA',source_range=span(start,n),markers=[])
    return item


def track(name,kind='Audio',enabled=True):
    return dict(OTIO_SCHEMA='Track.1',name=name,enabled=enabled,kind=kind,children=[])


def put(tr,pos,item,n):
    if item is None:return
    last=tr.get('_end',0)
    if pos<last:stop('同じトラックで音が重なっています。')
    if pos>last:tr['children'].append(dict(OTIO_SCHEMA='Gap.1',source_range=span(0,pos-last)))
    tr['children'].append(item)
    tr['_end']=pos+n


def save_pair(d,title,tracks,marks,total,name=None):
    # 同じ位置の印は統合し、すべての番号を保持。
    merged={}
    occupied={f for f,_,_,_ in marks}
    for f,n,label,color in marks:
        if f in merged and (merged[f]['color']!=color.upper() or label.startswith('確認') or merged[f]['name'].startswith('確認')):
            # 詰めた結果同じコマに集まった異色の印だけ、近くの空きへ。
            for delta in range(1,total):
                free=next((x for x in (f+delta,f-delta) if 0<=x<total and x not in occupied),None)
                if free is not None:
                    occupied.add(free)
                    f=free
                    n=min(n,total-f)
                    break
        if f in merged:
            merged[f]['name']+=' ／ '+label
            merged[f]['marked_range']['duration']['value']=max(n,merged[f]['marked_range']['duration']['value'])
        else:merged[f]=dict(OTIO_SCHEMA='Marker.2',name=label,color=color.upper(),marked_range=span(f,n))
    for tr in tracks:
        tr.pop('_end',None)
        mono(tr)
    stack=dict(OTIO_SCHEMA='Stack.1',children=tracks,markers=[merged[x] for x in sorted(merged)])
    save(d/(title+'.otio'),dict(OTIO_SCHEMA='Timeline.1',name=name or title,global_start_time=rational(0),tracks=stack))
    write_xml(d,name or title,tracks,[(x,y['name']) for x,y in merged.items()],total,title)


# 演出の候補は採否を色で示さず、印の文面に現在の状態を残す。
EXTRA_MARKS={'足踏み':'Purple','言葉待ち':'Purple','脱線':'Purple','冗長':'Purple','テンポ':'Purple','発話の間':'Magenta'}
NOISE_MARK='Red'


def build(d,source,paths,audio,keep,total,rows,state,m,o,marks,colors,fix,patches,c,zoom):
    if not c.get('_quality'):import review
    title=project_title(o.episode)
    delay=round(c['MP3再生遅れ秒']*FPS)
    main=[];preview=[];labels=[];sources=[]
    if zoom:
        p=source/'映像のみ.mp4'
        count=int(probe(p,'v')[0]['nb_frames'])
        shift=round(c['映像の開始秒']*FPS)
        for out,parts in ((main,[(0,total)]),(preview,keep)):
            tr=track(p.stem,'Video')
            pos=0
            for a,b in parts:
                put(tr,pos,clip(p,count,a+shift,b-a),b-a)
                pos+=b-a
            out.append(tr)
    cut=[]
    public=state.get('表示番号',range(1,len(rows)+1))
    for n,(s,t,k,v,reason) in enumerate(rows,1):
        a,b=max(0,round(s*FPS)),min(total,round(t*FPS))
        target=o.targets.get(id(rows[n-1]))
        proposed=v=='切る' or (target and str(n) not in state['保留'])
        if proposed:cut.append((a,b,k,target if v!='切る' else None))
        label='切る案' if proposed else '戻した' if v=='戻した' else '未採用'
        text=f"カット{public[n-1]} {label}：{review.kind_label(m,k,s,t)}　{reason}"
        if getattr(o,'publish_marks',[]):text=text.split('　',1)[0]
        color=EXTRA_MARKS.get(k,c['印の色'].get(k,'Blue') if proposed else 'Yellow')
        if b>a:labels.append((a,b-a,text,color))
        marks[n-1]=(marks[n-1][0],text)
        colors[n-1]=color
    for n,(s,t,k,name,_,action,_) in enumerate(m['雑音'],1):
        import math
        a,b=math.floor(s*FPS),min(total,math.ceil(t*FPS))
        selected=state['雑音'].get(str(n),'未選択')
        if selected=='切る':cut.append((a,b,k,None))
        colors[len(rows)+n-1]=NOISE_MARK
        labels.append((a,b-a,f'雑音{n} {name} {k} {selected} {action}',NOISE_MARK))
    for a,b,label in getattr(o,'publish_marks',[]):
        labels.append((a,b-a,label,'Yellow'))
        where=sum(max(0,min(a,r)-l) for l,r in keep)
        marks.append((min(sum(r-l for l,r in keep)-1,where),label))
        colors.append('Yellow')
    cut.extend((a,b,'本人指定',None) for a,b in getattr(o,'publish_cuts',[]))
    kinds={}
    cuts_out={True:[],False:[]};repairs_out={True:[],False:[]}
    for i,path in enumerate(paths):
        base=source/audio[i].name
        offset=delay if base.suffix=='.mp3' else 0
        repair=source/fix[i].name
        ranges=patches.get(path.name,[])
        sources.append(dict(label=path.stem,file=base.name,original=f"補修用{i+1:02d}."+("flac" if base.suffix==".mp3" else "wav"),raw=repair.name,offset=offset))
        for full,out in ((True,main),(False,preview)):
            voice=track(path.stem)
            removed=track(path.stem+'_cut',enabled=False)
            patched=track(path.stem+'_補修')
            pos=0
            for left,right in ([(0,total)] if full else keep):
                bounds={left,right}
                for a,b,*_ in ranges+cut:
                    if left<a<right:bounds.add(a)
                    if left<b<right:bounds.add(b)
                points=sorted(bounds)
                for a,b in zip(points,points[1:]):
                    hits=[(min(b,r)-max(a,l),k) for l,r,k,target in cut if (target is None or target==path.name) and l<=a<r]
                    patch=any(l<=a<r for l,r in ranges)
                    tr=removed if hits else patched if patch else voice
                    if full and hits:kinds[i,a]=max(hits)[1]
                    if full or not hits:
                        chosen=clip(repair,total,a,b-a) if patch else clip(base,total+offset,a+offset,b-a)
                        put(tr,pos,chosen,b-a)
                    pos+=b-a
            out.append(voice)
            cuts_out[full].append(removed)
            repairs_out[full].append(patched)
    if c.get('_quality'):
        save_pair(d,title,main,[],total)
        save(d/'配置.json',dict(title=title,frames=total,fps=FPS,sources=sources))
        import drp
        drp.export(d,source.absolute(),title,len(paths),{}, {},single=True)
        return
    # 編集用もプレビューも、全話者の声・_cut・_補修を空でも同じ順に残す。
    for full,out in ((True,main),(False,preview)):out.extend(cuts_out[full]+repairs_out[full])
    main.append(track('M'))
    import overlap
    if c.get('片側ミュート候補'):
        suggestions=overlap.cyan(audio,[p.stem for p in paths],cut,total)
        labels.extend(suggestions)
        for a,n,label,col in suggestions:
            pos=0
            for l,r in keep:
                if l<=a and a+n<=r:
                    marks=marks+[(pos+a-l,label)]
                    colors=colors+[col]
                    break
                pos+=r-l
    save_pair(d,title,main,labels,total,title+EDIT)
    save_pair(d,title+' プレビュー',preview,[(x,1,label,col) for (x,label),col in zip(marks,colors)],sum(b-a for a,b in keep))
    save(d/'配置.json',dict(title=title,frames=total,fps=FPS,sources=sources))
    import drp
    moves=None
    if getattr(o,'profile',{}).get('場所')=='別々' and len(paths)>1:
        moves=overlap.current(source,d,dict(title=title,sources=sources))
        o.overlap_pending="moves" not in overlap.cached(source)
        overlap.display(o,source,d,dict(title=title,frames=total,sources=sources),keep,moves)
        if moves:o.overlap_note=getattr(o,'overlap_note','')+f'「{title} かぶりほどき」に{len(moves)}か所の移動を緑の印で示しました。'
    drp.export(d,source.absolute(),title,len(paths),c.get("クリップ色",{}),kinds,moves,raw=c.get('_raw',False))
