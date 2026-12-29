"""人が書き出したプロジェクト。変更箇所だけ置換し、逆置換で原文一致を確認する。"""
import io,re,zipfile,struct
from xml.sax.saxutils import escape
from pathlib import Path
from drp import xml,read,asset,value,blob,uid,mp,pj,rd,ET,seqref,seq0,timemap,parts
from resolve_scan import inspect_data
from sound import stop
import programs

def field(data,name,text):
    tag=name.encode()
    pattern=rb'<'+tag+rb'(?:\s*/>|>[^<]*</'+tag+rb'>)'
    new=b'<'+tag+b'>'+escape(str(text)).encode()+b'</'+tag+b'>'
    out,n=re.subn(pattern,lambda _:new,data)
    if n!=1:stop('補修する部分の '+name+' が一意に読めません。')
    return out

def blocks(data,tag):
    return re.finditer(rb'<'+tag+rb'\b(?![^>]*?/>)[^>]*>.*?</'+tag+rb'>',data,re.S)

def replace(data,edits):
    pieces=[];cursor=0;undo=[];pos=0
    for a,b,new in sorted(edits):
        if a<cursor:stop('変更範囲が重なっています。')
        pieces.extend([data[cursor:a],new])
        pos+=a-cursor
        undo.append((pos,pos+len(new),data[a:b]))
        pos+=len(new)
        cursor=b
    return b''.join(pieces+[data[cursor:]]),undo

def clean_settings(b):
    # 保存先の4項目だけを除去。ほかの設定は順序・値を検算する。
    from resolve_scan import unpack_zstd
    for rec in blocks(b,b'FieldsBlob'):
        raw=rec[0]
        if 'SetupBA'.encode('utf-16-be').hex().encode() not in raw:continue
        block=bytes.fromhex(xml(raw).text)
        old=rd.parse_fieldsblob(block)['SetupBA']
        body=unpack_zstd(old[9:])[0] if old[8]==129 else old[9:]
        pairs=[]
        for n,w,v in rd._pb(body):
            if n==70:continue
            if n==36:
                inner=rd._pbpack([(k,t,x) for k,t,x in rd._pb(v[8:]) if k not in (37,39,40)])
                v=v[:4]+struct.pack('>I',len(inner))+inner
            pairs.append((n,w,v))
        new=rd._pbpack(pairs)
        if new!=body:
            record=old[:4]+struct.pack('>I',1+len(new))+bytes([128])+new
            result=rd.qpatch(block,{'SetupBA':record})
            assert rd.qpatch(result,{'SetupBA':old})==block
            assert list(rd._pb(record[9:]))==pairs
            yield (*rec.span(),field(raw,'FieldsBlob',result.hex()))

def repair(path,d,meta,identify):
    if not __debug__:stop('通常モードで検算してください。')
    with zipfile.ZipFile(path) as origin:
        names=origin.namelist()
        if len(names)!=len(set(names)):stop('同名の記録があります。')
    src=read(path)
    pool=xml(src[mp])
    mapping={value(t):t.findtext('Name') for file,b in src.items() if file.endswith('MpFolder.xml') for t in xml(b).iter('Sm2MpAudioClip')}
    edits={k:[] for k in src}
    added={};targets={};allowed=set();sizes={}
    seed=parts.findtext('Sm2TiAudioClip/MediaTimemapBA')
    for file,b in src.items():
        if not file.startswith('SeqContainer/') or not file.endswith('.xml'):continue
        for tr in blocks(b,b'Sm2TiTrack'):
            label=xml(tr[0]).findtext('UserDefinedName') or ''
            if not label.endswith('_補修'):continue
            for item in blocks(tr[0],b'Sm2TiAudioClip'):
                c=xml(item[0]);url=c.findtext('MediaFilePath')
                if any(programs.normalized(str(d/i[k]))==programs.normalized(url) for i in meta['sources'] for k in ('raw','original')):continue
                row=identify(url,d,meta['sources'],label[:-3])
                if mapping.get(c.findtext('MediaRef'))!=row['file']:stop('参照先と話者の音源が一致しません。')
                p=d/row['original']
                start=int(c.findtext('In') or 0)-row['offset']
                length=int(c.findtext('Duration'))
                if not 0<=start<start+length<=meta['frames']:stop('補修範囲が元音源の外です。')
                if p not in added:
                    ref,size=asset(p,p,value(pool))
                    if size!=meta['frames']:stop('補修用の音声の長さが違います。')
                    added[p]=ref;allowed.add(p)
                change=dict(Name=p.name,MediaFilePath=str(p),MediaRef=value(added[p]),In=start)
                # 前の版の値と、差し替え前の素材の長さのままの値だけを直す。速さを変えた片は触らない。
                f=d/row['file']
                if f not in sizes:sizes[f]=timemap(asset(f,f,value(pool))[1])
                if c.findtext('MediaTimemapBA') in (seed,sizes[f]):change['MediaTimemapBA']=timemap(meta['frames'])
                new=item[0]
                for key,v in change.items():new=field(new,key,v)
                if value(c) in targets:stop('補修する部分のIDが重複しています。')
                targets[value(c)]=change
                edits[file].append((tr.start()+item.start(),tr.start()+item.end(),new))
    if not targets:return 0,b''
    # 書き出し元の XML で想定外の配置があれば部分的な処理をしない。
    actual={value(c) for k,b in src.items() if k.startswith('SeqContainer/') and k.endswith('.xml')
            for tr in xml(b).iter('Sm2TiTrack') if (tr.findtext('UserDefinedName') or '').endswith('_補修')
            for c in tr.iter('Sm2TiAudioClip') if c.findtext('MediaFilePath') not in
            {str(d/i[key]) for i in meta['sources'] for key in ('raw','original')}}
    assert actual==set(targets),'補修対象数'
    for file,b in src.items():
        if file.endswith('MpFolder.xml'):
            for seq in xml(b).iter('Sm2Sequence'):
                if any(value(x) in targets for x in xml(src[seqref(seq)]).iter('Sm2TiAudioClip')):
                    if seq.findtext('FrameRate')!=seq0.findtext('FrameRate'):stop('60コマの回を指定してください。')
    def insert(key,end,buf):
        if src[key].count(end)!=1:stop('保存先の構造が異なります。')
        a=src[key].index(end)
        edits[key].append((a,a,buf))
    insert(mp,b'</MediaVec>',b''.join(b'<Element>'+ET.tostring(v,encoding='utf8',xml_declaration=False)+b'</Element>' for v in added.values()))
    edits[pj].extend(clean_settings(src[pj]))
    missing=set(targets)
    for lock in blocks(src[pj],b'Sm2TiItemLockableBlob'):
        node=xml(lock[0]);owner=node.findtext('BlobOwner')
        if owner not in targets:continue
        missing.remove(owner)
        payload=rd.lockable_payload(blob(node))
        if payload is None:stop('補修する部分の色が読めません。')
        rest=[(n,w,v) for n,w,v in rd._pb(payload) if n!=5]
        new=rd._pbpack(rest+[(5,0,10)])
        patched=rd.qpatch(blob(node),{'BlobData':rd.parse_fieldsblob(rd.lockable_fields_blob(new))['BlobData']})
        edits[pj].append((*lock.span(),field(lock[0],'FieldsBlob',patched.hex())))
    if missing:
        data=ET.Element('Entries')
        for owner in sorted(missing):
            node=ET.SubElement(ET.SubElement(data,'Element'),'Sm2TiItemLockableBlob',DbId=uid())
            ET.SubElement(node,'FieldsBlob').text=rd.lockable_fields_blob(bytes([40,10])).hex()
            ET.SubElement(node,'BlobOwner').text=owner
            ET.SubElement(node,'DbSavedTime').text='0'
        insert(pj,b'</LocableBlobSet>',b''.join(ET.tostring(x) for x in data))
    buf=io.BytesIO();undo={}
    with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
        for k,b in src.items():
            out,undo[k]=replace(b,edits[k])
            z.writestr(k,out)
    result=read(io.BytesIO(buf.getvalue()))
    assert result.keys()==src.keys()
    for k,data in result.items():
        assert replace(data,undo[k])[0]==src[k],'指定外の変更'
    changed={value(x):x for k,data in result.items() if k.startswith('SeqContainer/') and k.endswith('.xml') for x in xml(data).iter('Sm2TiAudioClip') if value(x) in targets}
    assert set(changed)==set(targets)
    locks={n.findtext('BlobOwner'):n for n in xml(result[pj]).iter('Sm2TiItemLockableBlob')}
    for owner,item in changed.items():
        assert all(item.findtext(k)==str(v) for k,v in targets[owner].items())
        assert [v for n,w,v in rd._pb(rd.lockable_payload(blob(locks[owner]))) if n==5]==[10]
    # 入力の曲や保存設定は本人の物。新しく足した素材と変更した片を検査する。
    inspect_data({'追加素材':b''.join(ET.tostring(x,encoding='utf-8') for x in added.values())},allowed)
    for item in changed.values():
        assert Path(item.findtext('MediaFilePath')) in allowed
    # 本人が追加した音楽も実際に配置された素材としてのみ許可する。
    allowed.update(Path(x.text) for k,b in result.items() if k.startswith('SeqContainer/') and k.endswith('.xml')
                   for x in xml(b).iter('MediaFilePath') if x.text)
    inspect_data(result,allowed)
    return len(targets),buf.getvalue()
