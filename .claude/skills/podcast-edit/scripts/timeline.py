"""全編の音声・映像から同期後の同一区間を参照し、切れ目の外も残す。"""
import xml.etree.ElementTree as ET
from sound import FPS, ff, probe, stop, save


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
    ff("-threads","2","-filter_threads","2","-xerror","-i",zoom,"-map","0:v:0","-an","-vf","fps=30,scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1"+pad,
       "-c:v","libx264","-threads","3","-preset","veryfast","-crf","17","-pix_fmt","yuv420p",video)

def export_timeline(d, audio, keep, marks, zoom, shift, dest, model=None, colors=None):
    total = sum(b-a for a,b in keep)
    root = ET.Element("fcpxml",version="1.8")
    sub = ET.SubElement
    res = sub(root,"resources")
    sub(res,"format",id="r1",name="FFVideoFormat1080p30",frameDuration=time(1),width="1920",height="1080")
    project = sub(sub(sub(root,"library"),"event",name="編集"),"project",name="編集")
    seq = sub(project,"sequence",format="r1",duration=time(total),tcStart="0s",tcFormat="NDF",
              audioLayout="stereo",audioRate="48k")
    spine = sub(seq,"spine")
    tracks, sources = [], []
    if zoom:
        if shift is None:
            stop("音声の0秒に対応する映像の秒数を設定してください")
        video = dest/"映像のみ.mp4"
        count = int(probe(video,"v")[0]["nb_frames"])
        offset = round(shift*FPS)
        if keep[0][0]+offset<0 or keep[-1][1]+offset>count:
            stop("残す区間の映像が不足。ずれの符号・録画の長さを確認し、足りなければ音声だけで再実行")
        sources.append((video,count,"Video"))
    for p in audio:
        stream,_=probe(p)
        count,rest=divmod(int(stream["duration_ts"]),48000//FPS)
        if stream["time_base"]!="1/48000" or rest or count<keep[-1][1] or (model and count!=model["frames"]):
            stop("全編の音声の長さを確認してください")
        sources.append((p,count,"Audio"))
    for i,(path,length,kind) in enumerate(sources):
        attr = dict(hasVideo="1",format="r1") if kind=="Video" else dict(hasAudio="1",audioSources="1",audioChannels="1",audioRate="48000")
        sub(res,"asset",id=f"a{i}",name=path.name,src=(dest/path.name).as_uri(),start="0s",duration=time(length),**attr)
        tracks.append(dict(OTIO_SCHEMA="Track.1",kind=kind,name=path.stem,children=[]))
    cur = 0
    for a,b in keep:
        n = b-a
        parent = None
        for i,(path,length,kind) in enumerate(sources):
            src = a+offset if kind=="Video" else a
            extra = dict(lane=str(-i)) if i else {}
            if kind=="Audio":
                extra["audioRole"]="dialogue"
            clip = sub(spine if i==0 else parent,"asset-clip",ref=f"a{i}",name=path.name,
                       offset=time(anchor if i else cur),start=time(src),duration=time(n),**extra)
            if i==0:
                parent,anchor = clip,src
            media = dict(OTIO_SCHEMA="ExternalReference.1",target_url=str((dest/path.name).absolute()),available_range=span(0,length))
            tracks[i]["children"].append(dict(OTIO_SCHEMA="Clip.2",name=path.name,media_references={"DEFAULT_MEDIA":media},
                                               active_media_reference_key="DEFAULT_MEDIA",
                                               source_range=span(src,n),markers=[]))
        for frame,label in marks:
            if cur<=frame<cur+n:
                t = anchor+frame-cur
                sub(parent,"marker",start=time(t),duration=time(1),value=label)
        cur += n
    (d/"編集.fcpxml").write_bytes(b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n'+ET.tostring(root,encoding="utf-8"))
    # Resolveは同じフレームの印を上書きする。元位置を予約して隣の空きだけ使う。
    reserved={f for f,_ in marks}
    markers={}
    for (frame,label),color in zip(marks,colors or ["YELLOW"]*len(marks)):
        pos=frame
        if pos in markers:
            pos=next((x for x in (frame+1,frame-1) if 0<=x<total and x not in reserved and x not in markers),None)
            if pos is None:
                markers[frame]["name"]+=" ／ "+label
                continue
        markers[pos]=dict(OTIO_SCHEMA="Marker.2",name=label,color=color,marked_range=span(pos,1))
    save(d/"編集.otio",dict(OTIO_SCHEMA="Timeline.1",name="編集",global_start_time=rational(0),
                         tracks=dict(OTIO_SCHEMA="Stack.1",children=tracks,markers=[markers[f] for f in sorted(markers)])))
