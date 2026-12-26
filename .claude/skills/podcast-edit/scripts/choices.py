"""一覧を作成した時点の番号と区間を結び、更新時の誤適用を防止する。"""
import math
from sound import clock_text, FPS, RATE, STEP, read, save, stop


def resolve(o,d,rows,m,segs):
    # 同じ区間と種類は同じ番号。採否・説明・表示順を識別子に含めない。
    previous=o.snapshot or {"一覧":{"カット":[],"雑音":[]},"戻す":[],"採用":[],"雑音":{}}
    ordered=[]
    pending=list(rows)
    for key in previous["一覧"]["カット"]:
        item=next((r for r in pending if r[:3]==key[:3]),None)
        if item is None:
            stop("登録済みの区間が変わりました。判断を直接削らず、番号で戻してください")
        ordered.append(item)
        pending.remove(item)
    rows[:]=ordered+pending
    catalog={"カット":[r[:4] for r in rows],"雑音":[r[:4] for r in m["雑音"]]}
    if o.snapshot and previous["一覧"]["雑音"]!=catalog["雑音"]:
        stop("字幕または雑音の区間が変わったため、番号を付け替えずに停止しました")
    state=dict(previous,一覧=catalog,雑音=dict(previous["雑音"]))
    plus=set(o.cut+o.recut)
    minus=set(o.restore)
    if plus&minus:stop("同じ番号の復元とカットは同時にできません")
    if any(not 1<=n<=len(ordered) for n in plus|minus):
        stop("前回の一覧にある番号を指定してください")
    if o.shorten is not None:
        if not math.isfinite(o.shorten) or o.shorten<=0:stop("間の秒数を確認してください")
        o.bulk=set()
        kinds=[]
        o.excluded={}
        for n,r in enumerate(rows,1):
            if r[2] not in ("無音","発話の間") or n in plus|minus:continue
            if n in previous["採用"] or (r[3]=="切る" and n not in previous["戻す"]):continue
            kinds.append("録音前後" if tuple(r[:3]) in o.edges else r[2])
            if o.pauses[tuple(r[:2])]+1e-8<o.shorten:
                o.excluded[n]='短い'
            elif tuple(r[:3]) in o.quiet:
                o.excluded[n]='小さい声や音'
            elif tuple(r[:3]) in o.protected:
                o.excluded[n]='録画に音あり'
            elif o.warnings.get(tuple(r[:3])):
                o.excluded[n]='言葉の重なり' if '字幕の言葉あり' in o.warnings[tuple(r[:3])] else '小さい声や音' 
            else:o.bulk.add(n)
        o.breakdown="、".join(f"{k}{kinds.count(k)}件" for k in ("無音","発話の間","録音前後") if k in kinds)
        plus.update(o.bulk)
        state['直近の一括']={**{str(n):'詰めた' for n in o.bulk},
                           **{str(n):reason for n,reason in o.excluded.items()}}
    removed=(set(previous["戻す"])|minus)-plus
    selected=(set(previous["採用"])|plus)-minus
    for n,r in enumerate(rows,1):
        caution=o.warnings.get(tuple(r[:3]))
        if n in plus and (caution or tuple(r[:3]) in o.quiet or tuple(r[:3]) in o.protected) and n not in o.confirm_overlap:
            raise o.confirmation(n,r)
        if n in removed:r[3]="戻した"
        elif n in selected:r[3]="切る"
    state.update(戻す=sorted(removed),採用=sorted(selected))
    requested=o.lower+o.cut_noise+o.reset_noise
    if len(set(requested))!=len(requested):
        stop("同じ雑音番号が重複しています")
    for n in requested:
        if not 1<=n<=len(m["雑音"]):
            stop(f"雑音{n}番がありません")
        if n in o.reset_noise:
            state["雑音"].pop(str(n),None)
        else:
            state["雑音"][str(n)]="下げる" if n in o.lower else "切る"
    additions=[]
    for key,v in state["雑音"].items():
        n=int(key)
        if not 1<=n<=len(m["雑音"]) or v not in ("下げる","切る"):
            stop("選択.jsonの雑音指定を確認してください")
        a,b,k,name,_,action,_=m["雑音"][n-1]
        if v=="切る":
            s,t=math.floor(a*FPS)/FPS,math.ceil(b*FPS)/FPS
            if "だけ" in action or any(g["start"]<t and g["end"]>s for g in segs):
                stop(f"雑音{n}番は他の音や字幕と重なります。該当話者だけ下げてください")
            additions.append([s,t,f"雑音{n} {k}","切る","本人の指定"])
    return state,additions


def intervals(m,state,keep):
    result={}
    for key,v in state["雑音"].items():
        if v!="下げる":
            continue
        s,t,_,name,*_=m["雑音"][int(key)-1]
        a,b=round(s*RATE),round(t*RATE)
        dst=0
        for start,end in keep:
            lo,hi=max(a,start*STEP),min(b,end*STEP)
            if lo<hi:
                shift=dst-start*STEP
                result.setdefault(name,[]).append([lo+shift,hi+shift])
            dst+=(end-start)*STEP
    return result

def active(state):
    if not state:return {}
    result={}
    for n,(a,b,kind,v) in enumerate(state["一覧"]["カット"],1):
        if n in state["採用"] or (v=="切る" and n not in state["戻す"]):
            result[f"カット{n}番"]=(a,v if n not in state["採用"] else "切る")
    for key,v in state["雑音"].items():
        a=state["一覧"]["雑音"][int(key)-1][0]
        result[f"雑音{key}番"]=(math.floor(a*FPS)/FPS if v=="切る" else a,v)
    return result


def notice(o,state,rows,extra,edited,length,total):
    old,new=active(o.before),active(state)
    lines=[]
    for label in dict.fromkeys([*old,*new]):
        if old.get(label)==new.get(label):continue
        start,action=new.get(label,old.get(label))
        where="つなぎ目" if label in new and action=="切る" else "減音開始" if label in new else "復元位置"
        lines.append((label,where,edited(start)))
    summary=""
    if o.shorten is not None:
        # 一括選択を除いたカットの和集合との差。既に切った部分を二重に数えない。
        end=used=0
        for a,b in sorted((round(r[0]*FPS),min(total,round(r[1]*FPS)))
                          for n,r in enumerate(rows+extra,1) if r[3]=="切る" and n not in o.bulk):
            used+=max(0,b-max(a,end))
            end=max(end,b)
        count=len(o.bulk)
        detail=f"（{o.breakdown}）" if o.breakdown else ""
        reasons=['小さい声や音','言葉の重なり','短い']
        if '録画に音あり' in o.excluded.values():reasons.append('録画に音あり')
        breakdown='、'.join(f'{why}{list(o.excluded.values()).count(why)}件' for why in reasons)
        summary=(f"一括対象は全{count+len(o.excluded)}件{detail}。カット指定は{count}件、短縮は{clock_text((total-used-length)/FPS,2)}。"
                 f"外したのは{len(o.excluded)}件（{breakdown}）。短い間は指定の{o.shorten:g}秒未満です。")
    return lines,summary
