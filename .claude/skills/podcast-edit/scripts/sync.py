"""収録時計の対応を、音量包絡と短い波形の一致から推定する。"""
from array import array
import math
import statistics
from sound import ff, stop, probe, RATE, FPS, STEP
from pathlib import Path

HZ=2000
ENV=50
median=statistics.median


def decode(path):
    return array("f",ff("-v","error","-i",path,"-map","0:a:0","-af","highpass=f=100",
                        "-ar",str(HZ),"-ac","1","-f","f32le","-").stdout)


def envelope(x):
    step=HZ//ENV
    db=[]
    for i in range(0,len(x)-step+1,step):
        y=x[i:i+step].tolist()
        db.append(10*math.log10(max(1e-24,sum(map(float.__mul__,y,y))/step)))
    return db


def ncc(x,y):
    """全ラグの正規化相互相関。整数の畳み込みを使う。1桁32bitで桁上がりを防ぐ。"""
    n=len(x)
    if n<4 or len(y)<n:
        return []
    limit=min(500,math.isqrt((2**32-1)//n)//2)
    def scale(a):
        mid=sum(a)/len(a)
        factor=limit/max(1e-20,max(a)-mid,mid-min(a))
        return array("I",(round((v-mid)*factor)+limit for v in a))
    a,b=scale(x),scale(y)
    sx=sum(a)
    vx=sum(i*i for i in a)-sx*sx/n
    if vx<=0:
        return []
    a.reverse()
    product=int.from_bytes(a.tobytes(),"little")*int.from_bytes(b.tobytes(),"little")
    dots=array("I",product.to_bytes(4*(n+len(b)),"little"))
    sy=sum(b[:n]); sq=sum(i*i for i in b[:n])
    result=[]
    for j in range(len(b)-n+1):
        if j:
            u,v=b[j-1],b[j+n-1]
            sy+=v-u
            sq+=v*v-u*u
        vy=sq-sy*sy/n
        result.append((dots[j+n-1]-sx*sy/n)/math.sqrt(vx*vy) if vy>0 else 0.)
    return result


def contour(db):
    top=sorted(db)[int(.95*len(db))]
    return [max(-32,min(8,x-top)) for x in db]


def coarse(ref,src):
    # src の位置 t に対応する ref の位置は t + lag。
    x,y=contour(src),contour(ref)
    n=min(30*ENV,len(x)//4,len(y)//4)
    if n<ENV:
        return []
    # 大幅に長い録画には収録前後の待ち時間があり得る。探索だけ拡張し、
    # 採否は同じ3帯域の波形と時計差で検証する。
    width=max(min(180*ENV,max(ENV*8,len(y)//3)),abs(len(y)-len(x)))
    out=[]
    for j in range(min(24,max(6,len(x)//n))):
        a=round((len(x)-n)*(j+.5)/min(24,max(6,len(x)//n)))
        lo=max(0,a-width)
        scores=ncc(x[a:a+n],y[lo:a+n+width])
        if not scores or max(x[a:a+n])<-15:
            continue
        k=max(range(len(scores)),key=scores.__getitem__)
        out.append(((a+n/2)/ENV,(k+lo-a)/ENV,scores[k]))
    return out


def peaks(db):
    # 分散した窓を使い、話者が静かな時間帯は候補を無理に作らない。
    n=min(60,len(db)//15)
    if n<10:
        return []
    energies=[(sum(db[j:j+n])/n,j) for j in range(0,len(db)-n+1,max(1,n//3))]
    top=sorted(v for v,_ in energies)[int(.93*len(energies))]
    chosen=[]
    for value,j in sorted(energies,reverse=True):
        if value<top-14:
            break
        if all(abs(j-old)>=max(n,len(db)//120) for old in chosen):
            chosen.append(j)
        if len(chosen)>=60:
            break
    return sorted((j*(HZ//ENV),n) for j in chosen)


def refine(ref,src,db,approx,radius):
    out=[]
    for a,n in peaks(db):
        n*=HZ//ENV
        center=a+round(approx*HZ)
        lo=max(0,center-round(radius*HZ))
        if center+n<0 or lo>=len(ref):
            continue
        scores=ncc(src[a:a+n],ref[lo:center+n+round(radius*HZ)])
        if not scores:
            continue
        scores=list(map(abs,scores))
        k=max(range(len(scores)),key=scores.__getitem__)
        second=max(scores[:max(0,k-20)]+scores[k+21:]+[0.])
        out.append(((a+n/2)/HZ,(k+lo-a)/HZ,scores[k],second))
    return out


def estimate(ref,src,ref_db,db):
    """ref_seconds = source_seconds + lag + slope * source_seconds."""
    points=coarse(ref_db,db)
    if not points:
        return None
    duration=min(len(src),len(ref))/HZ
    radius=max(.16,min(2.,duration*.0005+.12))
    group=max(([q for q in points if abs(q[1]-p[1])<radius] for p in points),
              key=lambda g:sum(max(0,p[2]) for p in g))
    has_focus=len(group)>=3 and median(p[2] for p in group)>=.22
    focus=median(p[1] for p in group) if has_focus else 0.
    matches=refine(ref,src,db,focus,radius)
    strong=[(t,l,q) for t,l,q,b in matches if q>=.30 and q-b>.035]
    if not has_focus:
        # 全員ミックスで包絡が隠れるときだけ、同じ位置の波形そのものを厳密に照合。
        # 長さ一致だけを同期根拠にはしない。3区間で共通の山が必要。
        strong=[(t,l,q) for t,l,q,b in matches if q>=.98 and q-b>.01 and abs(l)<.0003]
        if len(strong)<.7*len(matches):
            return None
    if len(strong)<5:
        return None
    def fit(points):
        slopes=[(b-a)/(u-t) for t,a,_ in points for u,b,_ in points if u-t>duration*.23]
        if not slopes:
            return None
        slope=median(slopes)
        return median(l-t*slope for t,l,q in points),slope
    line=fit(strong)
    if not line:
        return None
    lag,slope=line
    good=[p for p in strong if abs(p[1]-lag-slope*p[0])<=.038]
    if len(good)<max(5,.70*len(strong)) or not fit(good):
        return None
    lag,slope=fit(good)
    if abs(slope)>0.0004 or abs(slope)*duration>1.8:
        return None
    if abs(slope)*duration<.006:
        lag,slope=median(p[1] for p in good),0.
    if abs(lag)<.0003:
        lag=0.
    start=max(0,-lag)
    end=min(len(src)/HZ,(len(ref)/HZ-lag)/(1+slope))
    bands=[]
    for j in range(3):
        band=[p for p in good if j<=(p[0]-start)*3/(end-start)<j+1]
        if not band:
            return None
        errors=[l-lag-t*slope for t,l,q in band]
        if abs(median(errors))>.022:
            return None
        bands.append(dict(time=round(max(band,key=lambda p:p[2])[0],3),
                          count=len(band),residual_ms=round(1000*median(errors),2)))
    return dict(lag=lag,slope=slope,windows=len(good),bands=bands,
                confidence="高" if len(good)>=12 and min(b["count"] for b in bands)>=2 else "中",
                points=[[t,l,round(q,4)] for t,l,q in good])


def adjustments(db,slope):
    """時計差は静かな位置での無音挿入・短縮だけで補う。波形の伸縮はしない。"""
    seconds=len(db)/ENV
    count=math.ceil(abs(slope)*seconds/.010)
    if not count:
        return []
    ordered=sorted(db)
    threshold=min(ordered[int(len(db)*.95)]-17,ordered[len(db)//10]+9)
    quiet=[i for i in range(3,len(db)-3) if max(db[i-2:i+3])<=threshold]
    changes=[]
    last=0
    for j in range(count):
        center=(j+.5)*seconds/count
        at=min(quiet,key=lambda i:abs(i/ENV-center),default=None)
        if at is None or abs(at/ENV-center)>.46*seconds/count:
            stop("時計のずれを安全に直せる静かな間がありません。音声の位置を確認してください。")
        desired=round((j+1)*seconds/count*slope*RATE)
        changes.append([round(at/ENV*RATE),desired-last])
        last=desired
    return changes


def plan(paths,zoom=None,confirmed=False):
    from sound import digest
    durations=[]
    for path in paths:
        stream,fmt=probe(path)
        durations.append(float(stream.get("duration") or fmt["duration"]))
    if confirmed and not zoom and max(durations)-min(durations)<1/FPS:
        # 旧版の同期済み入力指定だけに適用。自動判定の失敗時には使わない。
        return None
    ref=decode(zoom or paths[0])
    rd=envelope(ref)
    offset=0.
    video_length=0.
    if zoom:
        vs,vfmt=probe(zoom,"v")
        audio,_=probe(zoom)
        offset=float(audio.get("start_time",0))-float(vs.get("start_time",0))
        video_length=float(vs.get("duration") or vfmt["duration"])
        if abs(len(ref)/HZ-float(audio.get("duration") or vfmt["duration"]))>.25:
            stop("録画の音声を最後まで読めません。ファイルを確認してください。")
    tracks=[]
    for i,path in enumerate(paths):
        x=ref if not zoom and i==0 else decode(path)
        if abs(len(x)/HZ-durations[i])>.25:
            stop(f"{path.name} の音声を最後まで読めません。")
        db=rd if x is ref else envelope(x)
        if x is ref:
            fit=dict(lag=0.,slope=0.,confidence="基準",points=[],bands=[],windows=0)
        else:
            fit=estimate(ref,x,rd,db)
            if fit is None:
                if zoom:
                    stop(f"{path.name} と録画の音が全編で一致しません。同じ回のZoom録画か確認してください。")
                stop("共通の音から録音位置を確かめられません。Zoom録画を入れてください。")
        fit["lag"]+=offset
        fit["changes"]=adjustments(db,fit["slope"])
        fit["length"]=len(x)/HZ
        fit["gain"]=0.
        # 極小floatは整数化する前に、最大値にも余裕を持たせて持ち上げる。
        voice=sorted(db)[int(len(db)*.95)]
        if voice < -37:
            import re
            log=ff("-i",path,"-vn","-af","volumedetect","-f","null","-").stderr
            peaks_db=re.findall(rb"max_volume:\s*(-?[\d.]+)",log)
            if peaks_db:
                fit["gain"]=round(max(0,min(-26-voice,-6-float(peaks_db[-1]),60)),2)
        tracks.append(fit)
    # 最も早い素材を0秒にする。映像の前後にも必要な分だけ黒を足す。
    origin=math.floor(min([0.]+[p["lag"] for p in tracks])*FPS)/FPS
    end=video_length-origin
    for p in tracks:
        p["pad"]=round((p["lag"]-origin)*RATE)
        end=max(end,p["length"]+(p["pad"]+sum(v for _,v in p["changes"]))/RATE)
    unchanged=(max(durations)-min(durations)<1/RATE and abs(end-max(durations))<1/FPS
               and all(not p["pad"] and not p["changes"] and not p["gain"] for p in tracks))
    return dict(tracks=tracks,frames=math.ceil(end*FPS-1e-7),video_pad=round(-origin*FPS),unchanged=unchanged,
                video_digest=digest(zoom) if zoom else "",audio_start=offset)


def align(path,out,track,frames):
    """ストリームを順にコピー。変更の単位は常に48kHzのサンプル。"""
    import subprocess
    source=["ffmpeg","-nostdin","-v","error","-xerror","-i",path,"-map","0:a:0","-af",
            f"aresample=48000,aformat=channel_layouts=mono,volume={track['gain']}dB","-f","f32le","-"]
    target=["ffmpeg","-nostdin","-v","error","-f","f32le","-ar","48000","-ac","1","-i","-",
            "-c:a","pcm_f32le","-f","wav",out]
    with subprocess.Popen(source,stdout=subprocess.PIPE) as inp, subprocess.Popen(target,stdin=subprocess.PIPE) as dest:
        written=pos=0
        def silence(n):
            nonlocal written
            while n>0:
                chunk=min(n,RATE)
                dest.stdin.write(bytes(chunk*4))
                written+=chunk
                n-=chunk
        def copy(until):
            nonlocal pos,written
            while pos<until:
                block=inp.stdout.read(4*min(RATE,until-pos))
                if not block:
                    break
                pos+=len(block)//4
                keep=min(len(block)//4,frames*STEP-written)
                dest.stdin.write(block[:4*keep])
                written+=keep
        silence(track["pad"])
        for at,delta in track["changes"]:
            copy(at)
            if pos!=at:
                stop("途中の補正位置まで音声を読めません。")
            if delta>=0:
                silence(delta)
            else:
                pos+=len(inp.stdout.read(-4*delta))//4
        copy(10**14)
        if inp.wait() or abs(pos/RATE-track["length"])>.002:
            stop("元の音声を最後まで読めません。")
        silence(frames*STEP-written)
        dest.stdin.close()
        if dest.wait():
            stop("同期音声を作成できません。")


def materialize(paths,folder,model):
    if not model or model["unchanged"]:
        return paths
    folder.mkdir()
    result=[]
    for p,t in zip(paths,model["tracks"]):
        dest=folder/p.name
        align(p,dest,t,model["frames"])
        result.append(dest)
    return result


def summary(paths,model):
    lines=["録画の音に合わせました。" if model["video_digest"] else "最初の音声を基準にしました。"]
    for path,t in zip(paths,model["tracks"]):
        lag=t["lag"]
        direction="遅く" if lag>0 else "早く"
        message=f"約{abs(lag):.3f}秒{direction}始まったため位置を合わせました。" if abs(lag)>.0005 else "開始位置は同じです。"
        lines.append(f"- {path.stem}　{message} 一致の確かさ「{t['confidence']}」")
        if t["changes"]:
            lines.append("  途中のずれは静かな間で補正しました。")
        if t["gain"]:
            lines.append(f"  小さい録音を作業用に{t['gain']} dB上げました。")
        if t["bands"]:
            times=[]
            for band in t["bands"]:
                sec=int(t["pad"]/RATE+band["time"]*(1+t["slope"]))
                times.append(f"{sec//60}:{sec%60:02d}")
            lines.append("  カット前の全員.wavで確認　"+"、".join(times))
    return "\n".join(lines)+"\n"


def brief(paths,model):
    if not model:return "同期済みの素材を使いました。"
    lines=["録画に合わせました。全員.wavで確認" if model["video_digest"] else "最初の音声に合わせました。全員.wavで確認"]
    for p,t in zip(paths,model["tracks"]):
        lag=t["lag"]
        shift=f"{abs(lag):.3f}秒"+("後ろへ" if lag>0 else "前へ") if abs(lag)>.0005 else "移動なし"
        times=[]
        for band in t["bands"]:
            m,s=divmod(int(t["pad"]/RATE+band["time"]*(1+t["slope"])),60)
            times.append(f"{m}:{s:02d}")
        lines.append(f"{p.stem}　{shift}　"+"、".join(times))
    return "\n".join(lines)
