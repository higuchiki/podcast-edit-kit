"""頭合わせ後の話者の活動区間。"""
import sound,math
def activity(feats):
    result=[]
    for db,z in feats:
        ref=sorted(db)[int(.95*len(db))]
        threshold=max(sound.floor(db)+8,ref-15)
        flags=[x>threshold and h<.32 for x,h in zip(db,z)]
        active=[sum(flags[i:i+10])>=4 for i in range(0,len(flags),10)]
        # 10ms単位の強い有声音を100ms単位で記録。通常の活動判定と独立。
        audible=max(-55,sound.floor(db)+8)
        heard=[max(db[i:i+10])>=audible for i in range(0,len(db),10)]
        gate=max(-38,threshold,ref-12)
        strong=[x>=gate and h<.22 for x,h in zip(db,z)]
        voice=[sum(strong[i:i+10])>=6 for i in range(0,len(db),10)]
        result.append(dict(reference=ref,threshold=threshold,runs=list(sound.spans(active)),
                           clear=list(sound.spans(voice)),clear_db=gate,heard=list(sound.spans(heard))))
    gaps=list(sound.spans(not any(x) for x in zip(*(mask(r,len(feats[0][0])) for r in result))))
    return result,[[a/10,b/10] for a,b in gaps if b-a>=10]

def mask(track,size):
    flags=[False]*math.ceil(size/10)
    for a,b in track['runs']:
        flags[a:b]=[True]*(b-a)
    return flags

def padded(track,seconds):
    out=[]
    for a,b in track['runs']:
        i,j=max(0,a*6-12),min(int(seconds*sound.FPS+1e-6),b*6+18)
        if j<=i:continue
        if out and i<=out[-1][1]:out[-1][1]=j
        else:out.append([i,j])
    return out

