"""60コマのプロジェクトを同梱テンプレートから組み立て、保存した記録と照合する。"""
import struct,re,json,uuid,zipfile,io,copy,zlib,time
from fractions import Fraction
import xml.etree.ElementTree as ET
from pathlib import Path
import sound
import resolve_data as rd
from resolve_data import _pbpack, _pb
mp='MediaPool/Master/MpFolder.xml'
pj='project.xml'
def uid():return str(uuid.uuid4())
def read(p):
    with zipfile.ZipFile(p) as z:return {n:z.read(n) for n in z.namelist()}
def xml(b):return ET.fromstring(re.sub(rb'(<[/]?\w+)::',rb'\1__',b))
def encode(x):
    return b'<?xml version="1.0" encoding="UTF-8"?>\n<!--DbAppVer="21.2.2.0009" DbPrjVer="17"-->\n'+re.sub(rb'(<[/]?\w+)__',rb'\1::',ET.tostring(x,encoding='utf-8')).replace(b' />',b'/>')
def setv(x,t,v):x.find(t).text=str(v)
def blob(x):return bytes.fromhex(x.findtext('FieldsBlob'))
def fields(x):return rd.parse_fieldsblob(blob(x))
def seqref(x):return 'SeqContainer/'+fields(x)['SeqRef']+'.xml'
def value(x):return x.get('DbId')
def extent(frames):return struct.pack('<dd',0,frames/60)
def timemap(frames):
    # 素材の最後のコマの秒。短いままだと、Resolveで範囲を詰めたときに片の前半が欠ける。
    return (b'\x02'+struct.pack('>d',max(0,frames-1)/60)).hex()

def fresh(x):
    a=copy.deepcopy(x)
    ids={value(n):uid() for n in a.iter() if value(n)}
    for n in a.iter():
        if n.tag in ('User','UniqueSequenceId','UniqueMediaPoolItemId') and n.text:ids[n.text]=uid()
    for n in a.iter():
        if value(n):n.set('DbId',ids[value(n)])
        if n.text in ids:n.text=ids[n.text]
        elif n.text and len(n.text)>70 and re.fullmatch('[a-fA-F0-9]+',n.text):
            for before,after in ids.items():
                for enc in ('utf-16-be','utf8'):
                    n.text=n.text.replace(before.encode(enc).hex(),after.encode(enc).hex())
    return a

def model(x):return zlib.decompress(fields(x)['FLStudioModelBA'][4:])
base=read(next((Path(__file__).resolve().parents[4]/'template').glob('*.drp'),Path(__file__).with_name('neutral.drp')))
seq0=next(xml(base[mp]).iter('Sm2Sequence'))
ref=model(seq0)
parts=ET.parse(Path(__file__).with_name('resolve_parts.xml')).getroot()
neutral=json.loads(parts.findtext('Neutral'))
def records(b):return rd._parse_records(b,rd.channel_tables(b)[0]['record_start'])
def mix(labels,cols):
    # 48列の共通表とバスは保持。Mだけ無処理で、それ以外は2人用の列を展開。

    rr,end=records(ref)
    assert len(rr)==len(neutral)
    body=bytearray()
    for (p,key,n,vs),default in zip(rr,neutral):

        if n==48:
            body+=ref[p:p+12+4*n];continue
        assert n==2
        values=[]
        for i,name in enumerate(labels):
            v=default if cols[i] is None else vs[cols[i]]
            if key==0xbc:v=name["name"]
            if key==0x458:v=i
            if key==2:v=int(not labels[i]['enabled'])
            if key in (0xaa,0xb4):v=int(i==0)
            if key==0x13b:v=i
            values.append(v)
        body+=struct.pack('<III',1,key,len(values))
        for v in values:
            if key==188:body+=struct.pack('<I',len(v.encode()))+v.encode()
            else:body+=struct.pack('<i',v)
    b=bytearray(ref[:rr[0][0]]+body+ref[end:])
    struct.pack_into('<I',b,8,len(b)-12)
    recs=rd.current_recs(ref)
    bus=[t for t in recs if t[0]==7]
    for i,name in enumerate(labels):
        if cols[i] is not None:bus.extend(rd.retag(t,i) for t in recs if t[0]==0 and t[1]==cols[i])
    if all(col is None for col in cols):
        # 無処理列と同じEQ・ダイナミクスに戻し、バスの配線と名前は保持。
        defaults={k:v for (_,k,n,_),v in zip(rr,neutral) if n==2}
        table=rd.channel_tables(b)[3]
        for pos,key,n,_ in rd._parse_records(b,table['record_start'])[0]:
            if key in defaults and (key in (5,0x1d,0x334,0x335) or 0xde<=key<=0x121):
                struct.pack_into('<i',b,pos+12,defaults[key])
        bus=[]
    return rd.replace_presets(bytes(b),bus)
def spans(tr):
    pos=0
    for x in tr['children']:
        a=x['source_range'];n=a['duration']['value']
        if x['OTIO_SCHEMA'].startswith('Clip'):
            yield pos,n,a['start_time']['value'],Path(x['media_references']['DEFAULT_MEDIA']['target_url'])
        pos+=n
palette={2:'BLUE',4:'CYAN',8:'GREEN',16:'YELLOW',32:'RED',64:'PINK',128:'PURPLE',512:'MAGENTA'}
def markers(t):
    return [dict(name=x['name'],color=x['color'],frame=x['marked_range']['start_time']['value'],duration=x['marked_range']['duration']['value'],note=x.get('note',''),custom_data='') for x in t['markers']]
def lock(project,owner,kind,payload):
    node=ET.SubElement(ET.SubElement(project.find('.//LocableBlobSet'),'Element'),kind+'LockableBlob',DbId=uid())
    ET.SubElement(node,'FieldsBlob').text=rd.lockable_fields_blob(payload).hex()
    ET.SubElement(node,'BlobOwner').text=value(owner)
    ET.SubElement(node,'DbSavedTime').text=seq0.findtext('DbSavedTime')

palette.update({1024:'ROSE',2048:'LAVENDER',4096:'SKY',8192:'MINT',16384:'LEMON',32768:'SAND',65536:'COCOA',131072:'CREAM'})
clipcolors={v:2*i for i,v in enumerate('Green Teal Blue Purple Pink Tan Brown Apricot Beige Chocolate Lime Navy Olive Orange Violet Yellow'.split(),1)}

def asset(p,file,folder):
    video=p.suffix=='.mp4'
    x=fresh(parts.find('Sm2MpVideoClip' if video else 'Sm2MpAudioClip'))
    setv(x,'Name',p.name);setv(x,'MpFolder',folder)
    info=sound.probe(file,'v' if video else 'a')[0]
    bt=next(x.iter('BtVideoInfo' if video else 'BtAudioInfo'))
    paths=[(1,2,str(p.parent).encode()),(2,2,p.name.encode())]
    if video:
        frames=int(info['nb_frames'])
        assert Fraction(info['avg_frame_rate'])==60 and (info['width'],info['height'])==(1920,1080),'映像の形式'
        for key in ('Time','Geometry','Proxy','VideoMetadata'):
            patch={'UniqueId':uid()}
            if key=='Time':patch['NumFrames']=frames
            setv(bt,key,rd.qpatch(bytes.fromhex(bt.findtext(key)),patch).hex())
        paths.extend([(3,2,time.ctime(file.stat().st_mtime).encode()),(5,2,b'avc1'),(6,2,p.name.encode()),(7,2,uid().encode()),(13,0,file.stat().st_mtime_ns//1000)])
        flags=16384
    else:
        assert info['channels']==1 and int(info['sample_rate'])==48000,'モノラル48kHzが必要です'
        codec,depth,flags={'pcm_s16le':('Linear PCM',1,32768),'pcm_s24le':('Linear PCM',2,32768),'pcm_f32le':('Linear PCM',3,32768),'flac':('FLAC',1 if info.get('bits_per_raw_sample')=='16' else 2,32778),'mp3':('MP3',3,32776)}[info['codec_name']]
        ticks=int(info['duration_ts'])
        if codec=='MP3':
            raw=sound.call(['ffprobe','-v','error','-select_streams','a:0','-show_entries','packet=duration','-of','csv=p=0',file]).stdout
            ticks=sum(int(t.split(',')[0]) for t in raw.decode().splitlines() if t.split(',')[0].isdigit())
        samples=round(ticks*Fraction(info['time_base'])*48000)
        frames=samples/800
        paths.append((5,2,codec.encode()))
        tracks=rd.list_map_patch(bytes.fromhex(bt.findtext('TracksBA')),dict(UniqueId=uid(),SampleRate=48000,Duration=samples,NumChannels=1,CodecName=codec,BitDepth=depth))
        setv(bt,'TracksBA',tracks.hex())
        updates={'MediaExtents':(12,extent(frames)),'CodecName':(10,codec),'ChannelVecBA':(12,rd.channel_vector(value(bt),1))}
        if depth!=3:updates['BitDepth']=(3,depth)
        def nested(b):
            return _pbpack([(f,w,rd.list_map_edit(v,updates,['BitDepth'] if depth==3 else []) if f==5 else v) for f,w,v in _pb(b)])
        raw=rd.unpack_blob(x.findtext('FieldsBlob'))
        setv(x,'FieldsBlob',rd.pack_blob(_pbpack([(f,w,nested(v) if f==1 else v) for f,w,v in _pb(raw)])))
    setv(bt,'Clip',rd.pack_blob(_pbpack(paths+[(15,0,2),(16,0,100),(18,0,flags)])))
    return x,frames

def plans(d,title,count,config,kinds,single=False):
    for full,name in ((True,title),(False,title+' プレビュー')):
        if single and not full:return
        saved=sound.read(d/(name+'.otio'));t=saved['tracks']
        if t['children'][0]['kind']!='Video':t['children'].insert(0,dict(name='',enabled=True,children=[]))
        for index,tr in enumerate(t['children'][1:]):
            if full and index==count*3:tr['col']=None;continue
            voice=index%count
            tr['col']=voice%2
            tr['base']=10 if tr['name'].endswith('_補修') else [4,30,2,6,8,12][voice]
            tr['colors']={}
            if index//count==1:  # 切る案（_cut）の列は種類ごとの色
                for a,n,_,p in spans(tr):
                    kind=kinds.get((index%count,a))
                    tr['colors'][a]=clipcolors[config.get(kind,'Orange')]
        yield saved['name'],t

def media_metadata(name):
    block=_pbpack([(2,2,_pbpack([(1,0,key),(2,2,val)])) for key,val in [(215,name.encode()),(422,b'')]])
    return _pbpack([(2,2,struct.pack('>II',1000001,len(block))+block)])

def build(plan,d,work,title=None):
    title=title or plan[0][0]
    doc=ET.Element('Project')
    for n in [pj,mp,'Gallery.xml']:doc.append(xml(base[n]))
    project,mpool,gallery=fresh(doc)
    out={'Gallery.xml':encode(gallery)}
    setv(project,'ProjectName',title)
    for x in project.iter('Name'):
        if x.text and x.text.endswith('.Cfg'):x.text=title+'.Cfg'
    handles=project.find('TimelineHandleVec')
    handles[:]=[]
    vec=mpool.find('MediaVec')
    original=vec[0]
    vec[:]=[]
    refs={}
    for title,t in plan:
        tl=fresh(original);clip=tl[0]
        setv(clip,'Name',title);setv(clip,'MpFolder',value(mpool));setv(clip,'UniqueMediaPoolItemId',uid())
        node=next(clip.iter('Sm2Timeline'))
        setv(node,'Name',title)
        ET.SubElement(handles,'Element').text=value(node)
        seq=next(node.iter('Sm2Sequence'));setv(seq,'UniqueSequenceId',uid())

        container=fresh(xml(base[seqref(seq0)]));fileid=value(container)
        audio=container.find('AudioTrackVec');video=container.find('VideoTrackVec')
        labels=t['children'][1:]
        seed=audio[0];audio[:]=[fresh(seed) for tr in labels]
        length=0
        for index,(source,tr) in enumerate(zip(t['children'],list(video)+list(audio))):
            track=tr[0];items=track.find('Items')
            setv(track,'Sequence',value(seq));setv(track,'Flags',0 if source['enabled'] else 2)
            setv(track,'UserDefinedName',source['name'])
            for a,n,offset,p in spans(source):
                assert p.parent==work,'他の回の素材'
                if p not in refs:
                    f=d/p.name if (d/p.name).is_file() else p
                    el,size=asset(p,f,value(mpool))
                    ET.SubElement(vec,'Element').append(el)
                    if index:lock(project,el.find('.//BtAudioInfo'),'BtMetadata',media_metadata(p.name))
                    refs[p]=(value(el),size)
                assert offset>=0 and offset+n<=refs[p][1],p.name+' の長さ不足'
                c=fresh(parts.find('Sm2TiAudioClip' if index else 'Sm2TiVideoClip'))
                ET.SubElement(items,'Element').append(c)
                setv(c,'Name',p.name);setv(c,'MediaRef',refs[p][0]);setv(c,'MediaFilePath',p)
                setv(c,'Start',a);setv(c,'Duration',n);setv(c,'In',offset or '')
                setv(c,'MediaTimemapBA',timemap(refs[p][1]))
                length=max(length,a+n)
                if index:
                    setv(c,'VirtualAudioTrackBA',rd.virtual_audio(bytes.fromhex(c.findtext('VirtualAudioTrackBA')),1).hex())

                    lock(project,c,'Sm2TiItem',bytes([40,source['colors'].get(a,source['base'])]))
        if t['markers']:lock(project,seq,'Sm2Sequence',rd._pbpack([(2,2,rd.encode_markers(markers(t),palette))]))
        setv(seq,'FieldsBlob',rd.qpatch(blob(seq),{'SeqRef':fileid,'FirstAudioOnlyTrack':value(audio[min(1,len(audio)-1)][0]).encode(),'FLStudioModelBA':rd._qcompress(mix(labels,[tr['col'] for tr in labels]))}).hex())
        setv(seq,'MediaExtents',extent(length).hex())
        raw=rd.unpack_blob(clip.findtext('FieldsBlob'))
        setv(clip,'FieldsBlob',rd.pack_blob(raw.replace(struct.pack('<dd',3600,0),extent(length))))
        setv(clip,'VideoMetadata',rd.qpatch(bytes.fromhex(clip.findtext('VideoMetadata')),dict(UniqueId=uid())).hex())
        vec.append(tl)
        out[seqref(seq)]=encode(container)
    out[mp]=encode(mpool);out[pj]=encode(project)
    return out
def verify(data,plan,d,m,title=None):
    roots=[xml(v) for v in data.values()]
    ids=[value(x) for root in roots for x in root.iter() if value(x)]
    assert len(set(ids))==len(ids)
    for root in roots:
        for x in root.iter():
            if x.text and x.tag in ('MpFolder','Sequence','Parent','MpTimelineClip','MediaPool','MediaRef','BlobOwner','pActive') and re.fullmatch('[a-f0-9-]{36}',x.text):
                assert x.text in ids,x.tag
    pr=xml(data[pj]);pool=xml(data[mp])
    refs={};sizes={}
    for el in pool.find('MediaVec'):
        if el[0].tag=='Sm2MpTimelineClip':continue
        p=m/el[0].findtext('Name')
        assert p.parent==m and (p.is_file() or (d/p.name).is_file()),"参照素材の場所"
        raw=rd.unpack_blob(next(el.iter('Clip')).text)
        a=dict((n,v) for n,w,v in rd._pb(raw) if n in [1,2])
        assert Path(a[1].decode())/a[2].decode()==p
        if p.suffix!='.mp4':
            attr=rd.parse_fieldsblob(bytes.fromhex(el[0].findtext('.//TracksBA'))[23:])
            assert attr['SampleRate']==48000 and attr['NumChannels']==1 and attr['Duration']>0,'話者素材の形式'
            assert attr['CodecName']=={'.mp3':'MP3','.wav':'Linear PCM','.flac':'FLAC'}[p.suffix],'話者素材の種類'
            sizes[p]=attr['Duration']/800
        else:sizes[p]=rd.parse_fieldsblob(bytes.fromhex(el[0].findtext('.//Time')))['NumFrames']
        refs[value(el[0])]=p
    assert pr.findtext("CurrentTimelineIndex")=="0" and pr.findtext("ProjectName")==(title or plan[0][0])
    ls={x[0].findtext('BlobOwner'):x[0] for x in pr.find('.//LocableBlobSet')}
    nodes=list(pool.iter('Sm2Timeline'))
    assert [value(x) for x in nodes]==[el.text for el in pr.find('TimelineHandleVec')]
    assert [n.findtext('Name') for n in nodes]==[x[0] for x in plan]
    for node in nodes:
        title=node.findtext('Name');expected=dict(plan)[title]
        seq=next(node.iter('Sm2Sequence'));ct=xml(data[seqref(seq)])
        assert seq.findtext('FrameRate')==seq0.findtext('FrameRate') and struct.unpack('<d',bytes.fromhex(seq.findtext('FrameRate'))[:8])[0]==60
        marks=rd.decode_markers(rd.lockable_payload(blob(ls[value(seq)])),palette) if expected["markers"] else []
        assert marks==markers(expected)
        b=model(seq)
        assert len(b)==struct.unpack_from('<I',b,8)[0]+12
        table=rd.channel_tables(b)
        names=table[0]['names']
        assert names==[t['name'] for t in expected['children'][1:]]
        if all(tr['col'] is None for tr in expected['children'][1:]):
            assert not rd.current_recs(b)
            assert all(table[3]['items'][k]==[0] for k in (0x1d,0x101,0x10c) if k in table[3]['items'])
        else:
            assert table[3]['items']==rd.channel_tables(ref)[3]['items']
            assert [v for v in rd.current_recs(b) if v[0]==7]==[v for v in rd.current_recs(ref) if v[0]==7]
        assert rd.parse_context(b)==rd.parse_context(ref)
        vals=records(b)[0]
        template_records=records(ref)[0]
        assert len(vals)==len(template_records)
        assert b==mix(expected['children'][1:],[x['col'] for x in expected['children'][1:]]),'ミキサーの設定'

        assert len(list(ct.iter("Sm2TiTrack")))==len(expected["children"]),"トラック数"
        for index,(tr,track) in enumerate(zip(ct.iter('Sm2TiTrack'),expected['children'],)):
            name=track['name']
            assert tr.findtext('UserDefinedName')==name and tr.findtext('Sequence')==value(seq)
            assert (tr.findtext('Flags')=='2')==(not track['enabled'])
            if index:
                i=index-1
                assert tr.findtext('SubType')=='1' and table[0]['items'][2][i]==int(not track['enabled'])
                chain=[v[3:] for v in rd.current_recs(b) if v[0]==0 and v[1]==i]
                src=track['col']
                assert chain==([] if src is None else [v[3:] for v in rd.current_recs(ref) if v[0]==0 and v[1]==src])
                for (_,key,n,v),(_,key0,n0,orig),plain in zip(vals,template_records,neutral):
                    assert key==key0
                    if n0==48:assert v==orig
                    elif key not in (0x2,0xaa,0xb4,0x13b,0xbc,0x458):
                        assert v[i]==(plain if src is None else orig[src]),key

            actual=[]
            for item in tr.find('Items'):
                c=item[0];path=Path(c.findtext('MediaFilePath'))
                assert path==refs[c.findtext('MediaRef')]
                assert c.findtext('MediaTimemapBA')==timemap(sizes[path]),'素材の終わりの位置'
                actual.append((int(c.findtext('Start')),int(c.findtext('Duration')),int(c.findtext('In') or 0),path))
                if index:
                    a=rd.parse_fieldsblob(bytes.fromhex(c.findtext('VirtualAudioTrackBA')))
                    assert a['AudioType']==1 and a['ChannelsBA']==struct.pack('>III',2,1,0x4001)
                    code=rd.lockable_payload(blob(ls[value(c)]))
                    assert code==bytes([40,track['colors'].get(actual[-1][0],track['base'])])
            assert actual==list(spans(track)),name


        length=max(a+n for tr in expected['children'] for a,n,_,_ in spans(tr))
        assert seq.findtext('MediaExtents')==extent(length).hex(),'全長'
    assert set(refs.values())=={p for _,e in plan for t in e['children'] for _,_,_,p in spans(t)},'素材一覧'
    return set(refs.values())

def archive(data):
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
        for name in [pj,mp]+[n for n in data if n not in (pj,mp,'Gallery.xml')]+['Gallery.xml']:z.writestr(name,data[name])
    return buf.getvalue()

def export(d,work,title,count,config,kinds,moves=None,*,single=False,raw=False):
    try:
        if not __debug__:raise ValueError('検算には通常モードが必要です')
        if not 1<=count<=6:raise ValueError('話者は1〜6人です')
        plan=list(plans(d,title,count,config,kinds,single))
        if moves:
            import overlap
            plan.append((title+' かぶりほどき',overlap.layout(plan[0][1],sound.read(d/'配置.json'),moves)))
        if raw:
            for _,layout in plan:
                for tr in layout['children'][1:]:tr['col']=None
        data=build(plan,d,work,title)
        path=d/(title+'.drp')
        with path.open('xb') as f:f.write(archive(data))
        result=read(path)
        assert result==data,'保存後に内容が変わりました'
        paths=verify(result,plan,d,work,title)
        from resolve_scan import inspect_data
        inspect_data(result,paths)
    except Exception as e:
        import traceback
        line=traceback.extract_tb(e.__traceback__)[-1]
        sound.stop(f'プロジェクトの作成・検算で停止しました（{line.name} {line.lineno}行、{type(e).__name__} {str(e)[:100]}）。')
