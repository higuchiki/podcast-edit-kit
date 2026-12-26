"""Resolveから書き出した写しの補修する部分だけを置換する。外部参照を開かない。"""
import zipfile,json,xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from urllib.parse import urlsplit,unquote
import assets,programs,timeline,sound
from sound import FPS,read,stop


def identify(url,d,items,label=None):
    if not isinstance(url,str):stop('補修する部分の素材パスがありません。')
    if url.startswith('file:'):
        parts=urlsplit(url)
        if parts.netloc not in ('','localhost'):stop('ローカル素材を指定してください。')
        url=unquote(parts.path)
    matches=[x for x in items if programs.normalized(str(d/x['file']))==programs.normalized(url)]
    if len(matches)!=1:stop('同じ回の処理済み音声を確認できません。')
    x=matches[0]
    if label and programs.normalized(label)!=programs.normalized(x['label']):stop('補修トラックと音声の話者が違います。')
    phase='音源' if x['file'].startswith('処理済') else '編集'
    if not assets.valid(d,phase,x['file']) or not assets.valid(d,'編集',x['original']):stop('補修素材が変わっています。')
    return x


def otio(path,d,meta):
    obj=read(path)
    count=0
    for tr in obj['tracks']['children']:
        name=tr.get('name','')
        if not name.endswith('_補修'):continue
        for c in tr['children']:
            if not c['OTIO_SCHEMA'].startswith('Clip.'):continue
            if c.get('media_references'):
                ref=c['media_references'][c.get('active_media_reference_key','DEFAULT_MEDIA')]
            else:ref=c['media_reference']
            url=ref.get('target_url')
            if any(str(d/i['raw'])==url or str(d/i['original'])==url for i in meta['sources']):continue
            x=identify(url,d,meta['sources'],name[:-3])
            r=c['source_range']
            a=r['start_time'];b=r['duration']
            if a['rate']!=FPS or b['rate']!=FPS or c.get('effects') and any('Time' in e.get('OTIO_SCHEMA','') for e in c['effects']):
                stop('60コマの等速の補修する部分だけに対応しています。')
            start=a['value']-x['offset']
            if not 0<=start<start+b['value']<=meta['frames']:stop('補修する部分が元音源の範囲外です。')
            a['value']=start
            ref.update(target_url=str(d/x['original']),available_range=timeline.span(0,meta['frames']))
            c.setdefault('metadata',{}).setdefault('Resolve_OTIO',{})['Channels']=[{'Source Channel ID':0,'Source Track ID':0}]
            tr.setdefault('metadata',{}).setdefault('Resolve_OTIO',{})['Audio Type']='Mono'
            count+=1
    return count,json.dumps(obj,ensure_ascii=False,indent=2).encode()


def xml(path,d,meta):
    tree=ET.parse(path,parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
    root=tree.getroot()
    res=root.find('resources')
    ids={e.get('id'):e for e in res}
    count=0
    for c in root.iter('asset-clip'):
        label=next((s[:-3] for s in (c.get('name',''),c.get('audioRole','').split('.')[-1]) if s.endswith('_補修')),None)
        if not label:continue
        if c.find('timeMap') is not None:stop('速度変更した部分には対応していません。')
        old=ids[c.get('ref')]
        media=old.find('media-rep')
        url=old.get('src') if media is None else media.get('src')
        if any((d/i[k]).as_uri()==url for i in meta['sources'] for k in ('original','raw')):continue
        x=identify(url,d,meta['sources'],label)
        f=lambda s:Fraction(s.rstrip('s'))*FPS
        a=f(c.get('start','0s'))-f(old.get('start','0s'))-x['offset']
        b=f(c.get('duration'))
        if not 0<=a<a+b<=meta['frames']:stop('補修する部分が元音源の範囲外です。')
        ident='repair'+str(count)
        while ident in ids:ident+='x'
        new=ET.SubElement(res,'asset',id=ident,name=x['original'],start='0s',duration=timeline.time(meta['frames']),
                          hasAudio='1',audioSources='1',audioChannels='1',audioRate='48000')
        ids[ident]=new
        uri=(d/x['original']).as_uri()
        if media is None:new.set('src',uri)
        else:ET.SubElement(new,'media-rep',kind='original-media',src=uri)
        c.set('ref',ident)
        c.set('start',str(a/FPS)+'s')
        c.set('name',label+'_補修 Pink')
        count+=1
    return count,b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n'+ET.tostring(root,encoding='utf8',xml_declaration=False)


def run(o):
    d=o.work
    path=programs.checked(Path(o.incoming))
    if path.parent!=d or path.suffix.lower() not in ('.drp','.otio','.fcpxml') or not path.is_file():
        stop('同じ回の作業直下に、別名で書き出したDRPまたは予備のOTIOを置いてください。')
    if not assets.valid(d,'編集','配置.json'):stop('この版で書き出した配置記録が必要です。')
    meta=read(d/'配置.json')
    try:
        if path.suffix.lower()=='.drp':
            import drp_repair
            count,buf=drp_repair.repair(path,d,meta,identify)
        else:count,buf=(otio if path.suffix.lower()=='.otio' else xml)(path,d,meta)
    except ValueError as e:stop(f"補修の検査を通りませんでした。{str(e)[:100]}")
    except (AssertionError,zipfile.BadZipFile,ET.ParseError,KeyError,TypeError,AttributeError,ZeroDivisionError):
        stop('補修トラック名・素材・時刻が読めません。元の編集は変えていません。')
    if not count:stop('未処理の「話者名_補修」に移した音がありません。トラック名が残るDRPで確認してください。')
    for n in range(1,10000):
        out=d/(path.stem+f' 補修-{n:02}'+path.suffix)
        try:
            with out.open('xb') as f:f.write(buf)
            break
        except FileExistsError:continue
    else:stop('保存先を確認してください。')
    if out.read_bytes()!=buf:stop("保存後の補修結果が一致しません。読み込まないでください。")
    print(f'補修した{count}か所を {out.name} に書き出しました。元の編集を残し、別名で読み込んで確認してください。')
