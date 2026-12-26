"""公開済みの一覧と同じ情報から、読み上げ用の文面を作る。"""
from pathlib import Path
from programs import ROOT, pending, FILLER
from datetime import datetime
import csv, math
from collections import Counter
import choices, review
from sound import FPS, clock_text, read, stop


def span(a,b):
    return f'{clock_text(a/FPS,2)}〜{clock_text(b/FPS,2)}'


def seconds(frames):
    return f'{frames/FPS:.2f}秒'


def union(items):
    end=length=0
    for a,b in sorted((x['a'],x['b']) for x in items):
        length+=max(0,b-max(a,end))
        end=max(end,b)
    return length


def catalog(d):
    state=read(d/'選択.json')
    active=choices.active(state)
    items={}
    for name,group in [('内容の候補','内容'),('間の候補','間'),('雑音候補','雑音')]:
        with (d/(name+'.csv')).open(encoding='utf-8-sig',newline='') as f:
            for row in csv.DictReader(f):
                noise=group=='雑音'
                n=int(row['番号'])
                prefix='雑音' if noise else 'カット'
                label=f'{prefix}{n}番'
                s,t,k,*_=state['一覧'][prefix][n-1]
                a,b=(math.floor(s*FPS),math.ceil(t*FPS)) if noise else (round(s*FPS),round(t*FPS))
                selected=active.get(label,(None,None))[1]=='切る'
                status=row.get('判定') or row['選択']
                if noise and selected:status='切れている'
                category='録音前後' if row['種類'].startswith(('録音前','録音後','個別の録音')) else k if group=='間' else group
                original=row.get('元の長さ（分:秒）',row.get('間の長さ（秒）',row.get('間の長さ（分:秒）','')))
                batch=state.get('直近の一括',{}).get(str(n),'') if not noise else ''
                auto=row.get('理由','').split('。')[0]+'。' if '秒以上の無音なので自動で切りました。' in row.get('理由','') else ''
                items[label]=dict(row,batch=batch,auto=auto,n=n,label=label,group=category,kind=k,a=a,b=b,start=s,end=t,original=original,
                                  selected=selected,status=status)
    return items


def overlap(item,items):
    if item['selected']:return []
    lines=[]
    for x in items.values():
        if not x['selected']:continue
        a,b=max(item['a'],x['a']),min(item['b'],x['b'])
        if a<b:
            lines.append(f"{span(a,b)}（切る前の時刻）は{x['label']}で切れたままです。戻すには「{x['label']}を戻して」。")
    return lines


def detail(x,short=False):
    label=x['label']
    if x['group']=='雑音':
        other=x['ほかの人が発話中（推定）']
        when=clock_text(x['start'],2)
        if x['selected']:when=span(x['a'],x['b'])+'（'+seconds(x['b']-x['a'])+'）'
        return f"{label}　{when}　{x['話者']}・{x['種類']}　確かさ：{x['確かさ']}　ほかの人が発話中（推定） {other}　{x['status']}"
    line=f"{label}　{span(x['a'],x['b'])}（{seconds(x['b']-x['a'])}）　{x['種類']}・{x['status']}"
    if x['original']:
        line+=f"　元の長さ {x['original']}　詰める長さ {clock_text((x['b']-x['a'])/FPS,2)}　{x.get('前の発言','—')} → {x.get('後の発言','—')}"
    if x['group']=='内容':
        first,last=x['消える最初の発言'],x['消える最後の発言']
        line+='　'+first+(' … '+last if first!=last else '')
        if not short and x['理由']:line+='　'+x['理由']
    if x['声の重なり（推定）']!='なし':line+='　'+x['声の重なり（推定）']
    if x.get('小さい声や音あり'):line+='　小さい声や音あり（'+x['小さい声や音あり']+'）'
    if x['auto'] and x['group']!='録音前後':line+='　'+x['auto']
    if x.get('包含関係'):line+='　'+x['包含関係']
    return line


def original_times(x):
    return '原録音　'+'、'.join(k[4:]+' '+v for k,v in x.items() if k.startswith('原録音 '))


def by_length(x):
    return (x['a']-x['b'],x['n'])


def confidence(x):
    return ({'高':0,'中':1,'低':2}.get(x['確かさ'],3),x['n'])


GROUPS=('無音','発話の間','録音前後','内容')


def counts(rows,field='group'):
    counted=Counter(x[field] for x in rows)
    keys=(*GROUPS,'雑音') if field=='group' else counted
    return '、'.join(f'{k}{counted[k]}件' for k in keys if counted[k])


def table(headers,records):
    def line(fields):
        return '| '+' | '.join(str(v).replace('|','&#124;').replace('\n',' ').replace('*','&#42;') for v in fields)+' |'
    return '\n'.join([line(headers),line(['---']*len(headers)),*(line(r) for r in records)])


def rows_table(rows,full=False):
    parts=[]
    for noise in (False,True):
        subset=[x for x in rows if (x['group']=='雑音')==noise]
        if not subset:continue
        headers=['番号','切る前の時刻','種類','状態']
        if noise:headers+=['話者','確かさ','ほかの人が発話中（推定）']
        else:headers+=['元の長さ','詰める長さ','発言・重なり','小さい声や音あり','包含関係']
        if full and not noise:headers+=['直近の一括','一括で外した理由','切った後の時刻（つなぎ目）']
        if full:headers+=['各録音の時刻']
        data=[]
        for x in subset:
            when=span(x['a'],x['b'])
            if noise and not x['selected']:when=clock_text(x['start'],2)+'〜'+clock_text(x['end'],2)
            record=[x['label'],when,x['種類'],x['status']]
            if noise:
                record+=[x['話者'],x['確かさ'],x['ほかの人が発話中（推定）']]
            else:
                length=clock_text((x['b']-x['a'])/FPS,2)
                if x['group']=='内容':
                    a,b=x['消える最初の発言'],x['消える最後の発言']
                    remarks=a+(' … '+b if a!=b else '')
                    if full and x['理由']:remarks+='　'+x['理由']
                else:
                    remarks=x.get('前の発言','—')+' → '+x.get('後の発言','—')
                    if x['group']=='録音前後':remarks+='　'+x['理由']
                    elif x['auto']:remarks+='　'+x['auto']
                risk=x['声の重なり（推定）']
                if risk!='なし':remarks+='　'+risk
                record+=[x['original'] or length,length,remarks,x.get("小さい声や音あり") or "—",x.get("包含関係") or "—"]
                if full:
                    result=x['batch']
                    record+=['詰めた' if result=='詰めた' else '外した' if result else '—',
                             result if result and result!='詰めた' else '—',x['joint']]
            if full:record.append(original_times(x))
            data.append(record)
        parts.append(table(headers,data))
    return '\n\n'.join(parts)


def listing(items,kind,all_rows):
    kind={'切れている':'cut','候補':'candidate','間':'gap','発話の間':'gap','内容':'content',
          '雑音':'noise','戻した':'restored','無音':'silence','録音前後':'edge'}.get(kind,kind)
    titles={'cut':'切れている所','candidate':'カット候補','gap':'発話の間','noise':'雑音',
            'content':'内容','restored':'戻した所','silence':'無音','edge':'録音前後','all':'カット一覧'}
    def match(x):
        if kind=='all':return x['group']!='雑音'
        if kind=='cut':return x['status'].endswith('切れている')
        if kind=='candidate':return x['group']!='雑音' and not cut(x)
        if kind=='restored':return x['status']=='戻した'
        if kind in titles:return x['group']==titles[kind]
        return x['種類']==kind
    rows=[x for x in items.values() if match(x)]
    title=titles.get(kind,kind)
    if kind not in titles and not rows:return '該当する種類はありません。'
    if not rows:return f'{title}は0件です。'
    rows.sort(key=(lambda x:x['n']) if kind=='all' else confidence if kind=='noise' else by_length)
    summary=f'{title} {len(rows)}件（'+counts(rows,'kind' if kind=='noise' else 'group')+'）'
    if kind=='cut':summary+='。重複を除いて合計'+seconds(union(rows))
    lines=[summary+'。']
    if all_rows:return lines[0]
    if len(rows)>10:
        lines.append(('確かさ' if kind=='noise' else '長さ')+'の上位10件です。')
        rows=rows[:10]
    lines.append(rows_table(rows,all_rows))
    for x in rows:
        if x['status']=='戻した':
            lines.extend(x['label']+'のうち'+msg for msg in overlap(x,items))
    return '\n\n'.join(lines)


def cut(x):
    return x['status'].endswith('切れている')


def overview(items):
    rows=[x for x in items.values() if x['group']!='雑音']
    noise=[x for x in items.values() if x['group']=='雑音']
    done=sum(map(cut,rows))
    detail=counts(rows)
    sounds=counts(noise,'kind')
    return (f'カットは全部で{len(rows)}件（切れている{done}・候補{len(rows)-done}）。'
            +('内訳は'+detail+'。' if detail else '')
            +f'雑音は{len(noise)}件'+('（'+sounds+'）' if sounds else '')+'。')


def location(d):
    folder=str(d.relative_to(ROOT)).replace('*','&#42;')
    return f'全部は {folder}/一覧.md を開いて見てください。'


def save_lists(d):
    items=catalog(d)
    data=read(d/'区間.json')
    rows=sorted(items.values(),key=lambda x:(x['start'],x['n']))
    for x in rows:
        frame=min(data['frames']-1,sum(max(0,min(x['a'],b)-a) for a,b in data['keep']))
        x['joint']=clock_text(frame/FPS,2) if cut(x) else '—'
    stamp=datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')
    lines=[f"書き出し日時 {stamp}　仕上がりの長さ {clock_text(data['frames']/FPS)}",overview(items)]
    for title in ('切れている所','候補','雑音'):
        group=[x for x in rows if ('雑音' if x['group']=='雑音' else '切れている所' if cut(x) else '候補')==title]
        lines+=['## '+title,rows_table(group,True) if group else '0件です。']
        for x in group:
            if x['status']=='戻した':lines.extend(x['label']+'のうち'+msg for msg in overlap(x,items))
    (d/'一覧.md').write_text('\n\n'.join(lines)+'\n',encoding='utf8')
    (d/'間の要約.md').write_text(listing(items,'gap',False)+'\n',encoding='utf8')


def status(o):
    d=o.work
    if not (d/'選択.json').is_file():stop('この収録の書き出し結果がありません。')
    items=catalog(d)
    warning=pending(o)
    if warning:print(warning)
    if o.overrides:
        print('今回だけの設定　'+'、'.join(f'{k}＝{v}' for k,v in o.overrides.items()))
    if o.cut is None and o.noise is None:
        lines=[overview(items)]
        if o.kind!='all':
            answer=listing(items,o.kind,o.all)
            if answer=='該当する種類はありません。':
                if o.kind=='フィラー' and not o.config[FILLER]:
                    answer='フィラーは今の設定では探す対象に入っていません。'
                elif warning:answer='この種類は今の条件ではまだ探していません。'
                else:answer='この種類で登録された候補は0件です。'
            lines.append(answer)
        if o.all or o.kind=='all' or len(items)>10:lines.append(location(d))
        print('\n\n'.join(lines))
        return
    label=f'カット{o.cut}番' if o.cut is not None else f'雑音{o.noise}番'
    if label not in items:stop('指定の番号はこの収録の一覧にありません。')
    x=items[label]
    lines=['切る前の時刻です。',detail(x),original_times(x)]
    if x['group']=='録音前後':lines.append(x['理由'])
    lines.extend(overlap(x,items))
    if x['group']=='雑音' and not x['selected']:lines.append(x['頼み方'])
    if x['selected']:
        if 'に含まれて' in x['status']:
            lines.append('この番号だけを戻しても、含んでいるカットを戻すまで音は戻りません。')
        else:lines.append(f'戻すには「{label}を戻して」。')
    print('\n'.join(lines))


class Confirmation(Exception):
    pass


def confirm(n,row,info,keep,quiet=None,zoom=False):
    first,last,risk=info
    a,b=round(row[0]*FPS),round(row[1]*FPS)
    fresh=sum(max(0,min(y,b)-max(x,a)) for x,y in keep)
    if zoom:
        extra=f'小さい声や音があります（{quiet}）。\n' if quiet else ''
        if risk:extra+=f'重なり（推定）　{risk}\n消える最初の発言　{first}\n消える最後の発言　{last}\n'
        return (f'カット{n}番で消える範囲（切る前の時刻）は{span(a,b)}です。新しく消えるのは{seconds(fresh)}です。\n'
                f'{extra}この部分の声はZoom録画にだけあります。元の録画を聴いて、切ってよければ『いいよ』と答えてください。')
    if quiet:
        overlap=f'重なり（推定）　{risk}\n' if risk else ''
        return (f'カット{n}番（切る前の時刻 {span(a,b)}）の範囲は{seconds(b-a)}です。新しく消えるのは{seconds(fresh)}です。\n'
                f'消える最初の発言　{first}\n消える最後の発言　{last}\n{overlap}'
                f'小さい声や音があります（{quiet}、切る前の時刻）。聴いて、よければ『いいよ』と答えてください。')
    return (f"カット{n}番（切る前の時刻 {span(a,b)}）の範囲は{seconds(b-a)}です。新しく消えるのは{seconds(fresh)}です。\n"
            f"消える最初の発言　{first}\n消える最後の発言　{last}\n重なる話者（推定）　{risk}\n"
            "切ってよければ『いいよ』と答えてください。")


def initial(items):
    def priority(x):
        if x['auto']:return 0
        if x['group']=='内容':return 1
        if x['group']=='録音前後' or x.get('小さい声や音あり'):return 2
        if x['group']=='雑音':return 4
        return 3
    rows=sorted(items.values(),key=lambda x:(priority(x),confidence(x)[0] if x['group']=='雑音' else 0,x['start']))
    if not rows:return []
    records=[]
    for x in rows[:10]:
        if x['group']=='雑音':
            note=f"{x['話者']}、確かさ：{x['確かさ']}、ほかの人が発話中（推定） {x['ほかの人が発話中（推定）']}"
        elif x['group']=='内容':
            a,b=x['消える最初の発言'],x['消える最後の発言']
            note=a+(' … '+b if a!=b else '')
        else:
            note=x['auto'] or ('小さい声や音あり　'+x['小さい声や音あり'] if x.get('小さい声や音あり') else x['理由'])
        when=span(x['a'],x['b'])
        if x['group']=='雑音' and not x['selected']:when=clock_text(x['start'],2)+'〜'+clock_text(x['end'],2)
        records.append([x['label'],when,x['種類'],x['status'],note])
    return [table(['番号','切る前の時刻','種類','状態','確認すること'],records),f'残り{max(0,len(rows)-10)}件。全件は一覧.mdにあります。']


def concise_changes(changes,items,old,excluded):
    # 復元された範囲に含まれる解除は一度だけ数える。
    rows=[]
    for label,where,frame in changes:
        x=items.get(label) or old[label]
        rows.append((x['a'],-x['b'],label,where,frame))
    result=[]
    end=-1
    for a,neg_b,label,where,frame in sorted(rows):
        if where=='復元位置' and label.startswith('カット'):
            if -neg_b<=end:continue
            end=-neg_b
        detail=where+' '+clock_text(frame/FPS,2)
        if label in items and where=='復元位置':
            remains=overlap(items[label],items)
            if remains:detail+='　'+remains[0]
        result.append((a,[label,span(a,-neg_b),detail]))
    count=len(result)
    for n,reason in excluded.items():
        if reason=='小さい声や音':
            x=items[f'カット{n}番']
            result.append((x['a'],[x['label'],span(x['a'],x['b']),'対象外　'+reason+' '+x.get('小さい声や音あり','')]))
    lines=[f'変更は{count}件です。'+(f'表示しない残り{len(result)-10}件は一覧.mdで確認してください。' if len(result)>10 else '')]
    if result:
        lines.append(table(['番号','切る前の時刻','切った後の位置・対象外の理由'],[r for _,r in sorted(result)[:10]]))
    return lines


def message(o,d,source,length,changes,batch,notices,sync_text):
    items=catalog(d)
    first=not o.before
    inherited=not first and o.cmd=='export' and (not (source/'一覧.md').exists() or not any(
        (o.cut,o.recut,o.restore,o.lower,o.cut_noise,o.reset_noise,o.shorten)))
    compact=not first and (o.cmd=='undo' or bool(batch or o.restore or o.reset_noise or getattr(o,'clear_once',False)) or len(changes)>10)
    old_keep=read(source/'区間.json')['keep'] if o.before and (source/'区間.json').exists() else []
    active=[x for x in items.values() if x['selected']]
    title='編集の準備ができました。' if first else '直前の変更を取り消しました。' if o.cmd=='undo' else '書き出しました。'
    if inherited:title='前の選択を引き継いで書き出しました。'
    lines=[title+'仕上がりは'+clock_text(length/FPS)+'です。']
    if first:lines.append(sync_text.replace('同期済みの素材を使いました。','頭を合わせた素材を使いました。'))
    lines.append(overview(items))
    if first or inherited:
        lines.append(f'重複を除いて{seconds(union(active))}短くなりました。')
    automatic=[x for x in active if x['auto']]
    def was_present(x):
        return any(a<x['b'] and x['a']<b for a,b in old_keep)
    if first and automatic:
        lines.append(automatic[0]['auto']+f"（{len(automatic)}件）")
    if not first:
        new=sum(was_present(x) for x in automatic)
        if automatic:lines.append(f"無音の自動カットは今回新しく切れた所が{new}件、前から切れている所が{len(automatic)-new}件です。")
        if not any(was_present(x) for x in active):lines.append('今回新しく切れた所はありません。')
    if inherited and not compact:
        def numbers(values):
            return '、'.join(f'{i}番' for i in sorted(map(int,values))) or 'なし'
        state=read(d/'選択.json')
        lowered=numbers(k for k,v in state['雑音'].items() if v=='下げる')
        lines.append(f"下げてある雑音　{lowered}。戻してあるカット指定　{numbers(state['戻す'])}。")
    changed_labels={label for label,_,_ in changes}
    for x in (() if compact else items.values()):
        if x.get('小さい声や音あり') and (x['label'] in changed_labels or (inherited and x['status'].endswith('切れている'))):
            lines.append(f"{x['label']}（{x['status']}）に小さい声や音があります。切る前の時刻は{x['小さい声や音あり']}です。")
        if not batch and not first and 'に含まれて' in x['status']:
            lines.append(x['label']+'は'+x['status']+'ため、単独では戻せません。')
        if x['group']=='録音前後' and 'Zoom録画' in x['理由'] and '必要' in x['理由'] and (first or inherited or o.restore):
            for h in items.values():
                if h['kind']!='頭' or x['a']>=h['b'] or x['b']<=h['a']:continue
                if x['status']=='候補' and h['status']=='候補':
                    relation='の中にあります' if h['a']<=x['a'] and h['b']>=x['b'] else 'と一部重なります'
                    lines.append(f"{x['label']}は頭の{h['label']}{relation}。")
    if batch:lines.append(batch)
    if compact:
        old=catalog(source) if any(label not in items for label,_,_ in changes) else {}
        lines.extend(concise_changes(changes,items,old,getattr(o,'excluded',{})))
    lines.extend(notices)
    requests=[]
    bulk=getattr(o,'bulk',set())
    if o.before and not changes and not compact:
        added=[x['label'] for x in items.values() if x['group']!='雑音' and x['n']>len(o.before['一覧']['カット'])]
        if added:
            lines.append('候補に追加しました。'+'、'.join(added))
            for label in added:
                x=items[label]
                risk=x['声の重なり（推定）']
                if x['kind']=='本人指定' and x['status']=='候補' and risk!='なし':
                    info=(x['消える最初の発言'],x['消える最後の発言'],risk)
                    lines.append(confirm(x['n'],(x['start'],x['end']),info,old_keep))
                    requests.append('いいよ')
    for label,where,frame in ([] if compact else changes):
        x=items.get(label)
        if not x:
            lines.append(f'追加前の状態に戻しました。切った後の時刻・復元位置 {review.display(frame/FPS)}')
            continue
        old_present=any(a<x['b'] and x['a']<b for a,b in old_keep)
        if first or (label.startswith('カット') and x['n'] in bulk):continue
        if 'に含まれて' in x['status']:
            if x['selected']:
                lines.append(f'{label}の指定を追加しました。切った後の時刻・つなぎ目 {review.display(frame/FPS)}')
            elif where=='復元位置':
                lines.append(f'{label}の指定を解除しました。切った後の時刻・つなぎ目 {review.display(frame/FPS)}')
                lines.extend(overlap(x,items))
            continue
        if label.startswith('雑音'):
            action={'下げる':'の音を下げました','切れている':'を切りました','未選択':'を元に戻しました'}[x['status']]
        else:
            action='を切りました' if x['selected'] else 'のカット指定を解除しました'
        if x['selected'] and o.before and not old_present:
            action='の指定を追加しました。すでに切れているため長さは変わりません'
        lines.append(f'{label}{action}。切った後の時刻・{where} {review.display(frame/FPS)}')
        if where=='復元位置':
            remaining=overlap(x,items)
            lines.extend(remaining)
            if not remaining:requests.append('直前の変更を取り消して' if o.cmd!='undo' else '候補を見せて')
            elif not requests:requests.append('いま切れている所を見せて')
        if x['selected'] or x['status']=='下げる':requests.append(f'{label}を戻して')
    if not changes and not batch and not first:
        lines.append('適用中のカットと減音に変更はありません。')
    report=next(p for p in (d/'判定表.md',source/'判定表.md') if p.exists())
    checks=report.read_text(encoding='utf8').split('## 詳細')[0].strip().replace('試し聴き ','切った後の時刻 ')
    # 引き継ぎ時は旧版の判定表が再利用される。
    checks=checks.replace('# 合格','# 仕上がりの音量は目標どおりです。').replace('# 要確認','# 仕上がりの音を確認してください。')
    checks=checks.replace(' 背景音を確認してください。','の背景の音が大きめです。聴いて、気になれば直してください。')
    if first or checks.startswith('# 仕上がりの音を'):lines.append(checks.removeprefix('# '))
    if first:
        lines.extend(initial(items))
        lines.append('Resolveには「編集.otio」を読み込んでください。')
        candidate=next((x for x in items.values() if x['group']=='雑音' and x['status']=='未選択'),None)
        if candidate:requests=[candidate['label']+'を下げて']
        elif not requests:
            other=next((x for x in items.values() if x['status']=='候補' and x['kind'] not in ('頭','尻','終わり') and x['group']!='録音前後'),None)
            if other:requests.append(other['label']+'を見せて')
    if requests and requests[0]!='いいよ':lines.append(f'次は「{requests[0]}」と頼めます。')
    folder=str(source.relative_to(ROOT)).replace('*','&#42;')
    lines.append(f'今回の案内は {folder}/案内.md です。'+location(source))
    if batch:lines.append('小さい声は見落とすことがあります。試し聴き.mp3で切り口を確認してください。')
    return '\n\n'.join(lines)
