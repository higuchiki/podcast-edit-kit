"""保存した採否を変えずに、正とプレビューに共通の切る案を作る。"""
import re,math,failures
import sound
from sound import FPS,STEP,stop,read


from timeline import project_title as title

def silence(files,c):
    args=[v for f in files for v in ('-i',f)]
    graph=''.join(f'[{i}:a]' for i in range(len(files)))+f"amix=inputs={len(files)}:normalize=0,silencedetect=noise={c['無音判定dB']}dB:d=0.1"
    text=sound.ff(*args,'-filter_complex',graph,'-f','null','-').stderr.decode(errors='replace')
    vals=re.findall(r'silence_(start|end):\s*([\d.e+-]+)',text)
    return [[round(float(a),6),round(float(b),6)] for (_,a),(_,b) in zip(vals[::2],vals[1::2])]


def margins(s,t,segs,multi,c):
    before=next((g for g in reversed(segs) if g['start']<s),None)
    after=next((g for g in segs if g['start']>=t-.5),None)
    change=multi and before and after and (before['speaker']!=after['speaker'] or before['speaker'] in ('不明','',None))
    half=c['話者交代で残す秒' if change else '詰めた後に残す秒']/2
    return round(s+max(.08,half),6),round(t-max(.12,half),6)


def digital(a,b,rows,regions,files,dur):
    ends=[(x,y) for x,y,k,*_ in rows if k in ('頭','終わり','尻')]
    if not any(.5<e<dur-.5 and a-.05<=e<=b+.05 for pair in ends+regions for e in pair):return False
    inner=[(max(a,x),min(b,y)) for x,y in regions] if regions else [(a,b)]
    for l,r in ends:
        inner=[part for x,y in inner for part in [(x,min(l,y)),(max(x,r),y)] if part[0]<part[1]]
    for x,y in inner:
        if y<=x:continue
        for p in files:
            pcm=sound.ff('-ss',str(x),'-t',str(y-x),'-i',p,'-ar','48000','-ac','1','-f','f32le','-').stdout
            data=memoryview(pcm).cast('f')
            if any(sum(v*v for v in data[i:i+480])>=1e-9*len(data[i:i+480]) for i in range(0,len(data),480)):return False
    return any(x<y for x,y in inner)


def ends_problem(row,dur,segs,c,meta):
    s,t,k=row[:3]
    head=s<=.5
    if not head and t<dur-1:return '音源の端から離れている'
    if any(min(t,b)-max(s,a)>1 for a,b in meta.get('保護区間',[])):return '残す区間への食い込みが1秒超'
    cue=meta.get('合図位置')
    if cue is not None and abs((t if head else s)-cue)>1:return '合図との差が1秒超'
    if t-s>.3*dur:return '全長の3割超'
    pats=c['冒頭の合図'] if head else c['終わりの合図'][:1]
    text=''.join(w for g in segs for w,a,b in (g.get('words') or [[g['text'],g['start'],g['end']]]) if a>=s and b<=t)
    norm=lambda z:re.sub(r'[\s、。，．,.!?！？「」]','',z)
    if pats and all(re.search(v,norm(text)) for v in pats):return '合図を含む'
    return ''


# 候補のままでも試聴に反映する種類。本人指定と確定済みの「切る」は別扱い。
PREVIEW_KINDS={'無音','頭','終わり','尻'}


def reflect(o,state,rows,segs,c,dur):
    held={}
    for n,r in enumerate(rows,1):
        key=tuple(r[:3])
        meta=o.metadata.get(id(r),{})
        reason=''
        if n in state['採用']:continue
        if r[3]=='戻した':reason='本人が戻した'
        elif key in getattr(o,'empty',set()):continue
        elif meta.get('approved_by') in ('audio_judge_keep','boundary_guard'):reason='機械が取り下げた'
        elif r[2]=='無音' and o.pauses[key[:2]]+1e-6<c['無音_切る秒']:reason='指定した長さ未満'
        elif r[2]=='フィラー' and not c['フィラーを候補に出す']:reason='種類がオフ'
        elif r[2] in failures.KINDS:reason=getattr(o,'failure_hold',{}).get(id(r),'失敗範囲の確認なし')
        elif key in o.quiet or key in o.protected or o.warnings.get(key):reason='声や音を保護'
        elif '雑音候補と重なるため保留' in r[4] or (r[2]=='無音' and '要確認' in r[4]):reason='音を保護'
        elif r[2] in ('頭','尻','終わり') and any(r[0]<b and a<r[1] for a,b in getattr(o,'keep_lines',[])):reason='必ず残す発言と重なる'
        elif r[2] in ('頭','尻','終わり'):reason=ends_problem(r,dur,segs,c,dict(meta,保護区間=o.regions))
        if reason:held[n]=reason
    # 未確認の失敗で従来の無音・端の処理を変えない。失敗どうしの重複は保留。
    protected=[n for n in held if rows[n-1][2] not in failures.KINDS or rows[n-1][3]=="戻した"]
    for n,r in enumerate(rows,1):
        if n in state['採用']:continue
        if tuple(r[:3]) in getattr(o,'empty',set()):continue
        if r[2] in failures.KINDS and n not in held and any(r[0]<other[1] and other[0]<r[1] and other[2] in failures.KINDS and other is not r for other in rows):
            held[n]='別の失敗範囲と重なる'
        if n not in held and any(r[0]<rows[j-1][1] and rows[j-1][0]<r[1] for j in protected):
            held[n]='保護・復元した部分と重なる'
        if n in held:
            if r[3]!='戻した':r[3]='候補'
            r[4]+= '（'+held[n]+'）'
        elif r[2] in failures.KINDS:r[3]='切る'
        elif r[2] in PREVIEW_KINDS and id(r) not in o.targets:r[3]='切る'
    state['反映']=[n for n,r in enumerate(rows,1) if r[3]=='切る']
    state['保留']={str(n):why for n,why in held.items()}
