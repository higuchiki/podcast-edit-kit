"""公開済みの一覧と同じ情報から、読み上げ用の文面を作る。"""
from pathlib import Path
from programs import custom_notice, ROOT, location as local_path, pending, FILLER
from datetime import datetime
import csv, math
from collections import Counter
import choices, review, repair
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
    indices={x:i for i,x in enumerate(choices.numbers(state),1)}
    items={}
    segs=None
    for name,group in [('内容の候補','内容'),('間の候補','間'),('雑音候補','雑音')]:
        with (d/(name+'.csv')).open(encoding='utf-8-sig',newline='') as f:
            for row in csv.DictReader(f):
                noise=group=='雑音'
                if not noise and review.has_line(row.get('理由')):
                    if segs is None:segs=read(d/'文字起こし.json') if (d/'文字起こし.json').exists() else []
                    row['理由']=review.clean_reason(row['理由'],segs)
                n=int(row['番号'])
                prefix='雑音' if noise else 'カット'
                label=f'{prefix}{n}番'
                index=n if noise else indices[n]
                s,t,k,*_=state['一覧'][prefix][index-1]
                a,b=(math.floor(s*FPS),math.ceil(t*FPS)) if noise else (round(s*FPS),round(t*FPS))
                selected=active.get(label,(None,None))[1]=='切る'
                status=row.get('判定') or row['選択']
                if noise and selected:status='切れている'
                category='録音前後' if row['種類'].startswith(('録音前','録音後','個別の録音')) else k if group=='間' else group
                original=row.get('元の長さ（分:秒）',row.get('間の長さ（秒）',row.get('間の長さ（分:秒）','')))
                batch=state.get('直近の一括',{}).get(str(index),'') if not noise else ''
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
    return '原録音（各録音ファイルを開いたときの時刻）　'+'、'.join(k[4:]+' '+v for k,v in x.items() if k.startswith('原録音 '))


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
        if kind=='cut':return x['group']!='雑音' and x['status'].endswith('切れている')
        if kind=='candidate':return x['group']!='雑音' and not cut(x)
        if kind=='restored':return x['group']!='雑音' and x['status']=='戻した'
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
    detail=counts([x for x in rows if cut(x)])
    held=counts([x for x in rows if not cut(x)])
    sounds=counts(noise,'kind')
    return (f'カットは全部で{len(rows)}件。切った{done}件'
            +('（'+detail+'）' if detail else '')
            +f'。候補（切っていない）{len(rows)-done}件'+('（'+held+'）' if held else '')+'。'
            +f'雑音は{len(noise)}件'+('（'+sounds+'）' if sounds else '')+'。')


def location(d):
    folder=str(Path(d.parent.name)/d.name).replace('*','&#42;')
    return f'全部は {folder}/一覧.md を開いて見てください。'


def save_lists(d,overlap_list=None,details=()):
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
    lines.extend(details)
    if overlap_list:lines+=['## かぶりほどき',overlap_list]
    fixes=repair.describe(d)
    if fixes:lines+=['## 補修（時刻はプレビュー、括弧内は編集用）',*fixes]
    (d/'一覧.md').write_text('\n\n'.join(lines)+'\n',encoding='utf8')
    (d/'間の要約.md').write_text(listing(items,'gap',False)+'\n',encoding='utf8')


def status(o):
    d=o.work
    import programs
    mode=programs.mode(o.profile)
    if not (d/'選択.json').is_file():stop('この収録の書き出し結果がありません。')
    if o.kind in ('公開','知らせ','録り直し'):
        import publication
        saved=read(d/'編集履歴.json')[-1]
        print(publication.report(saved.get('区切り.json',{}),saved['選択'],read(d/'文字起こし.json')))
        return
    if getattr(o,'free_version',False):
        title=read(d/'配置.json')['title']
        print(f'開けるかは未確認。Resolve 21.1以降で、まず{title}.drpを読み込んで試す')
        return
    if o.delivery or o.manual_delivery:
        steps=delivery(read(d/'配置.json')['title'],d,o.manual_delivery)
        if mode==programs.CUT:
            steps[1]='声とマスターの効果はありません。試し聴きは平均ミックスです。'
            steps[-(3 if o.manual_delivery else 4)]='デリバーで音量の正規化をオフにして書き出します。同梱の音量調整プリセットは使いません。'
        print('\n\n'.join(steps))
        return
    if o.repair is not None or o.kind in ('repair','補修'):
        if not (d/'補修.json').exists():stop('補修を確認するには書き出し直してください。')
        print('時刻はプレビュー、括弧内は編集用（切る前の長さの版）です。')
        print('\n'.join(repair.describe(d,o.repair)) or '補修の指定・候補はありません。')
        return
    items=catalog(d)
    warning=pending(o)
    if warning:print(warning)
    if o.overrides:
        print('今回だけの設定　'+'、'.join(f'{k}＝{v}' for k,v in o.overrides.items()))
    if o.cut is None and o.noise is None:
        lines=[overview(items)]
        if (d/'補修.json').exists():
            count=sum(x['有効'] for x in read(d/'補修.json')['指定'])
            if count:lines.append(f'適用中の補修は{count}件です。')
        if o.kind in ('all','candidate','候補','content','内容','gap','間','無音','発話の間') and needs_check(items):lines.append(needs_check(items))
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


def words(x):
    if x['group']=='無音':return f"{(x['b']-x['a'])/FPS:.1f}秒の無音"
    if x['group']!='内容':return x['種類']
    a,b=x['消える最初の発言'],x['消える最後の発言']
    return a+(' … '+b if a!=b else '')


def brief(x,segs=()):
    text=words(x)
    if x['group']=='内容':
        first=x['消える最初の発言']
        excerpt=first.split('「',1)[-1].removesuffix('」')
        parts=[review.quote(g,x['start'],x['end']) for g in segs
               if g['start']<x['end'] and g['end']>x['start'] and not g.get('注意')]
        excerpt=''.join(parts) or (excerpt if '「' in first else '')
        if len(excerpt)<8:
            # ごく短いカットでも、前後を含めた話題と分かるように示す。
            context=[]
            for g in segs:
                if g['end']<=x['start'] or g.get('注意'):continue
                if g['start']>x['end']+3:break
                context.append(review.quote(g,x['start'],g['end']))
                if len(''.join(context))>20:break
            if len(''.join(context))>len(excerpt):
                excerpt=''.join(context)
                text='付近の『'+review.excerpt(excerpt,(g for g in segs if g['end']>x['start']))+'』'
                return x['label']+'（編集用 '+clock_text(x['start'])+text+'）'
        text='『'+review.excerpt(excerpt,(g for g in segs if g['end']>x['start']))+'』' if excerpt else x['種類']
    return x['label']+'（編集用 '+clock_text(x['start'])+'の'+text+'）'


def breakdown(items,total=None):
    # すでに数えたコマを後続の分類から除く。百分の一秒の丸めも累計の差で取る。
    used=[]
    cents=0
    result=[]
    for group in ('内容','録音前後','発話の間','雑音','無音'):
        rows=[x for x in items if x['group']==group and x['selected']]
        if not rows:continue
        used.extend(rows)
        frames=union(used) if total is None else union([dict(x,b=min(total,x['b'])) for x in used if x['a']<total])
        end=round(frames*100/FPS)
        result.append((group,len(rows),end-cents))
        cents=end
    return result


def initial(items,segs):
    out=[]
    rows=sorted(items.values(),key=lambda x:x['a'])
    for x in rows:
        if x['group']=='内容' and cut(x):
            quotes=[text for _,text in review.quotations(segs,x['start'],x['end'])]
            gone=' ／ '.join('「'+q+'」' for q in quotes if q) or words(x)
            reason=x['理由'] or x['種類']
            out.append(f"{x['label']}　{span(x['a'],x['b'])}　{gone}　{x['種類']}（{reason}）")
    if out:out.insert(0,'話の中で切った所（編集用の時刻）')
    return out


def concise_changes(changes,items,old,excluded,bulk=None,old_keep=()):
    # 復元された範囲に含まれる解除は一度だけ数える。
    rows=[]
    for label,where,frame in changes:
        x=items.get(label) or old[label]
        if bulk is not None and (x['group']=='雑音' or x['n'] not in bulk or
                not any(a<x['b'] and x['a']<b for a,b in old_keep)):continue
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
    visible=[r for _,r in sorted(result)[:10]]
    lines=[]
    def more(all_count,shown):
        return f'うち表示していないものは{all_count-shown}件。' if all_count>shown else ''
    if bulk is not None:
        lines.append(f'一括で新しく切れたのは{count}件。'+more(count,len(visible)))
    else:
        for prefix in ('カット','雑音'):
            total=sum(r[0].startswith(prefix) for _,r in result)
            shown=sum(r[0].startswith(prefix) for r in visible)
            if total:lines.append(f'{prefix}の変更は{total}件。'+more(total,shown))
    if visible:
        lines.append(table(['番号','切る前の時刻','切った後の位置'],visible))
    protected=sorted((items[f'カット{n}番']['a'],n) for n,reason in excluded.items() if reason!='短い')
    if protected:
        numbers='、'.join(f'{n}番' for _,n in protected)
        lines.append(f'声や音を守るために外した{len(protected)}件（時刻順）　{numbers}。')
    return lines


def message(o,d,source,length,changes,batch,notices,sync_text,must):
    items=catalog(d)
    layout=read(d/'配置.json')
    if getattr(o,'overlap_pending',False):
        text=f'未完了。「{o.episode.name}」は次に kit.py overlap 収録場所 で重なりを確認し、全問の後に再度書き出してください。'
        return text,text
    previous=source/'案内.md'
    if o.before and previous.exists() and previous.read_text().startswith('未完了。'):
        result=summary(o,d,source,length,batch,notices,sync_text,items,layout,must)
        return result,result
    if o.before:
        if getattr(o,'overlap_note',None) and not changes and len(o.history)==1 and (source/'案内.md').is_file():
            if o.overlap_note not in (source/'案内.md').read_text():
                result=summary(o,d,source,length,batch,notices,sync_text,items,layout,must)
                return result,result
        reply=updated(o,d,source,length,changes,batch,notices,items,layout)
        current=summary(o,d,source,length,None,must,sync_text,items,layout,must)
        import publication
        def answers(state):
            return {k:v for k,v in state.get('公開確認',{}).items() if k.startswith('知らせ')}
        changed=answers(o.before)!=answers(read(d/'選択.json'))
        action=getattr(o,'resolve_notice',None) or getattr(o,'use_take',None)
        if action:
            edges=[n for n in notices if '録画' in n and '録音' in n]
            text=o.publish_text
            if action[1]=='戻す' and not changed:
                text=text.replace(publication.notice_count(o.progress.get('知らせ',[]))+'\n','',1)
            reply='\n'.join([text,*edges,reply[reply.rfind('プレビューの長さ '):]])
        elif changed:
            reply+='\n'+o.publish_text
        return reply,reply+'\n\n## 今の全体の案内\n\n'+current
    result=summary(o,d,source,length,batch,notices,sync_text,items,layout,must)
    return result,result


def summary(o,d,source,length,batch,notices,sync_text,items,layout,must):
    multi=len(layout['sources'])>1
    active=[x for x in items.values() if x['selected']]
    lines=[f'「{o.episode.name}」編集の準備ができました。プレビュー（間を詰めた確認用）の長さは'+clock_text(length/FPS)+'です。',
           '編集用は切る前の長さで手仕上げする版、プレビューは間を詰めた版です。']
    if getattr(o,'confirmed',[]):
        lines.append('\n## 自動で切った失敗（編集用の時刻）')
        segs=read(source/'文字起こし.json')
        for n,r in o.confirmed:
            a,b=[round(t*FPS) for t in r[:2]]
            quotes=' ／ '.join(f'{who}「{word}」' for who,word in review.quotations(segs,a/FPS,b/FPS))
            lines.append(f'カット{n}番　{span(a,b)}　{r[2]}　{quotes}　「カット{n}番を戻して」で復元できます。'+(' 字幕に出ない音あり。聴いて確かめる。' if id(r) in o.sound_checks else ''))
    if getattr(o,'publish_text',None):lines.append('\n'+o.publish_text)
    if getattr(o,'editor',[]):
        lines.append('\n## 編集する人が決める所（プレビューに残しています）')
        lines.extend(f'カット{n}番　{span(round(r[0]*FPS),round(r[1]*FPS))}　{r[2]}' for n,r in o.editor)
    if must:lines.extend(['\n## 必ず残すもの\n',*must])
    lines.append('\n## 聴いて決める所\n')
    risks=needs_check(items)
    if risks:lines.append(risks)
    if getattr(o,'overlap_note',None):lines.extend(['## かぶりほどき',o.overlap_note])
    lines.extend(n for n in notices if n not in must and n!=getattr(o,'overlap_note',None))
    if batch:lines.append(batch)
    for x in items.values():
        if x['group']=='録音前後' and 'Zoom録画' in x['理由']:
            for h in items.values():
                if h['kind']=='頭' and x['a']<h['b'] and h['a']<x['b'] and x['status']==h['status']=='候補':
                    lines.append(x['label']+'は頭の'+h['label']+'と重なります。')
    report=next(p for p in (d/'判定表.md',source/'判定表.md') if p.exists())
    checks=report.read_text(encoding='utf8').split('## 詳細')[0].strip().replace('試し聴き ','切った後の時刻 ')
    # 引き継ぎ時は旧版の判定表が再利用される。
    checks=checks.replace('# 合格','# 仕上がりの音量は目標どおりです。').replace('# 要確認','# 仕上がりの音を確認してください。')
    checks=checks.replace(' 背景音を確認してください。','の背景の音が大きめです。聴いて、気になれば直してください。')
    lines.append(checks.removeprefix('# '))
    title=layout['title']
    folder=str(Path(source.parent.name)/source.name).replace('*','&#42;')
    lines.extend(['\n## 次にすること\n',
        f'Resolve 21.1以降のプロジェクトマネージャーで「読み込み」を選び、「{folder}/{title}.drp」を開きます。',
        f'すぐ聴くには「{title} プレビュー」、手で仕上げるには「{title} 編集用」を開きます。',
        '試し聴き.mp3 は確認用です。完成品はResolveで声の仕上げを通します。「書き出し方を教えて」と頼んでください。'])
    if getattr(o,'profile',{}).get('用途')=='カットだけ':
        lines[-1]='声とマスターは効果なしです。補修用は同期後の原音と同じです。雑音は指定した所だけ下げます。書き出し時は音量の正規化をオフにしてください。'
    o.custom_tip=custom_notice(o.show_dir,'初回編集') if not o.before or ((source/'案内.md').is_file() and (source/'案内.md').read_text().startswith('未完了。')) else ''
    if o.custom_tip:lines.append(o.custom_tip)
    parts=breakdown(active,layout['frames'])
    count=overview(items)
    short=sum(p[2] for p in parts)/100
    if getattr(o,'publish_cuts',None):
        short=(layout['frames']-length)/FPS
        count=f'知らせ・録り直しの指定で切った範囲は{len(o.publish_cuts)}件です。'
    lines.extend(['\n## プレビューの集計\n',count+f' 重なりを除く短縮は合計{short:.2f}秒です。'])
    if multi or getattr(o,'zoom',None):lines.append(sync_text.splitlines()[0].split('全員.wav')[0].replace('同期済みの素材を使いました。','頭を合わせた素材を使いました。'))
    fixes=repair.describe(d,short=True)
    if fixes:lines.append(fixes[0])
    lines.append(f'今回の案内は {folder}/案内.md です。切った所の番号と詳しい結果は {folder}/一覧.md にあります。')
    if batch:lines.append('小さい声は見落とすことがあります。試し聴き.mp3で切り口を確認してください。')
    lines.append(SCREEN)
    return '  \n'.join(lines).replace('  \nDaVinci Resolve 21.1', '\n\nDaVinci Resolve 21.1')

SCREEN='画面の言葉は版によって少し違うことがあります。'

from delivery import delivery

def needs_check(items):
    entries=[]
    for x in items.values():
        if x['status']!='候補':continue
        risk=x.get('声の重なり（推定）','なし')
        why=x.get('理由','')
        if x.get('小さい声や音あり'):reason='小さい声や音があります'
        elif risk not in ('','なし'):reason='別の声や音が重なる可能性があります'
        elif any(w in why for w in ('保護','要確認','録画にだけ','保留')):reason=why.split('。')[0][:55]
        else:continue
        first=x.get('消える最初の発言') or x.get('前の発言','')
        last=x.get('消える最後の発言') or x.get('後の発言','')
        quote=first if first==last and len(first)<=46 else ' … '.join(v for v in (first[:22],last[-22:]) if v)
        detail='　'.join(v for v in (why or x.get('種類',''),quote,'注意　'+reason if reason not in why else '') if v)
        entries.append(f"{x['label']}　編集用 {clock_text(x['a']/FPS,2)}から{seconds(x['b']-x['a'])}　{detail}")
    return ('切る前に確認する候補（編集用は切る前の時刻）\n'+'\n'.join(entries)) if entries else ''


def new_background(actions,previous):
    def who(line):
        return line.rsplit('　',1)[-1].split('の背景の音が大きめ')[0]
    old={who(a) for a in previous.split('## 詳細')[0].splitlines() if 'の背景の音が大きめ' in a}
    return [a for a in actions if 'の背景の音が大きめ' in a and who(a) not in old]


def updated(o,d,source,length,changes,batch,notes,items,layout):
    state=read(d/'選択.json')
    lines=[]
    old_items=catalog(source)
    segs=read(source/'文字起こし.json')
    def describe(x):return brief(x,segs)
    if o.cmd=='undo':lines.append('直前の変更を取り消しました。')
    if batch:
        lines.append(batch)
        lines.extend(concise_changes(changes,items,{},{o.public[n-1]:v for n,v in o.excluded.items()},{o.public[n-1] for n in o.bulk},read(source/'区間.json')['keep']))
    else:
        for label,where,frame in changes[:10]:
            x=items.get(label)
            if not x:
                lines.append(describe(old_items[label])+'のカットを取り消しました。')
                continue
            action={'つなぎ目':'を切りました','減音開始':'の音を下げました','復元位置':'を戻しました'}[where]
            lines.append(describe(x)+action+'（プレビュー '+clock_text(frame/FPS,2)+'）。')
        if len(changes)>10:lines.append(f'変更は全{len(changes)}件。ここに表示していない{len(changes)-10}件は一覧にあります。')
    for n in o.restore:
        x=items['カット%d番'%o.public[n-1]]
        lines.extend(overlap(x,items))
    changed={c[0] for c in changes}
    for label,x in old_items.items():
        if label not in items and label not in changed:
            lines.append(describe(x)+'の候補追加を取り消しました。')
    for label,x in items.items():
        if label not in old_items and label not in changed:
            lines.append(describe(x)+('を戻したまま登録しました。' if x['status']=='戻した' else 'を候補に追加しました。'))
    for n,x in enumerate(state.get('補修',[]),1):
        before=o.before.get('補修',[])
        if n>len(before) or x!=before[n-1]:lines.append(f"補修{n}番（{x['話者']}）を"+('適用しました。' if x['有効'] else '戻しました。'))
    previous=(source/'案内.md').read_text() if (source/'案内.md').exists() else ''
    for note in notes:
        if note and note==getattr(o,'overlap_note',None):
            from overlap import STALE
            if STALE in note and note not in previous:
                missing=next((line for line in note.splitlines() if '照合できません' in line),'')
                lines.append('かぶりほどき　'+missing+STALE)
            continue
        if note and note in previous and (note==getattr(o,'overlap_note',None) or (note.startswith('必ず残す「') and (changes or o.cmd=='undo' or o.restore or o.cut or o.recut) and not getattr(o,'reread',False))):continue
        if note.startswith('今回だけの設定') and not (getattr(o,'once',None) or getattr(o,'clear_once',False)):continue
        if note:lines.append(note)
    if changes:
        old_risks=set(needs_check(old_items).splitlines())
        new_risks=[line for line in needs_check(items).splitlines()[1:] if line not in old_risks]
        if new_risks:lines.extend(['新しく確認が必要な所',*new_risks])
    report=d/'判定表.md'
    if report.exists():
        actions=report.read_text().split('## 詳細')[0].splitlines()
        prior=source/'判定表.md'
        lines.extend(new_background(actions,prior.read_text() if prior.exists() else previous))
    if not lines:
        asked=o.cut+o.recut+o.restore
        lines.append('指定済みのため変更なし。'+'、'.join(f'カット{o.public[n-1]}番' for n in asked) if asked else '同じ条件で書き出しました。')
    lines.append(f"プレビューの長さ {clock_text(length/FPS)}。\nResolveで前の版を開いている場合は、新しい「{layout['title']}.drp」を読み込み直してください。\n同じ名前のプロジェクトが残っている場合は、別の名前を付けて読み込んでください。")
    path=Path(source.parent.name)/source.name
    lines.append(f'全体は {path}/案内.md、一覧は {path}/一覧.md です。')
    answer='\n'.join(lines)
    return answer.replace('編集用 ','編集用（切る前の長さの版） ',1) if '編集用 ' in answer else answer
