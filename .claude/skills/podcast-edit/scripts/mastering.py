"""話者ごとの緩い減音と、全トラック共通のピーク制御。"""
from array import array
import math
import sound, activity as speech

def envelope(track,keep,file):
    # 300Hzなら1フレームがちょうど5点。発声前200ms・後300msは等倍。
    n=keep[-1][1]*5
    gain=array('f',[.20])*(n+301)
    for a,b in speech.padded(track,keep[-1][1]/sound.FPS):
        i,j=5*a,5*b
        gain[i:j]=array('f',[1])*(j-i)
        for k in range(1,46):
            v=.6+.4*math.cos(math.pi*k/45)
            if i>=k:gain[i-k]=max(gain[i-k],v)
            gain[j+k-1]=max(gain[j+k-1],v)
    with file.open('wb') as f:
        for a,b in keep:gain[5*a:5*b].tofile(f)
        (array('f',[gain[n-1]])*300).tofile(f)

def balance(src,out,track,keep):
    control=out.with_suffix('.f32')
    envelope(track,keep,control)
    # 突発音だけを抑えてから、無音を除外するEBU測定で声をそろえる。
    graph=('[1:a]aresample=48000[g];[0:a][g]amultiply,'
           f"volume={-20-track['reference']}dB,alimiter=limit=0.36:level=false:latency=true:release=100")
    sound.ff('-i',src,'-f','f32le','-ar','300','-ac','1','-i',control,'-filter_complex',graph,'-c:a','pcm_f32le',out)

def limit(paths,final,gains,ceiling,enabled):
    # 合計と各人を同時に監視する。合計用の補助チャンネルは保存しない。
    n=len(paths)
    args=[v for path in paths for v in ('-i',path)]
    graph=''.join(f'[{i}:a]volume={g}dB,aformat=channel_layouts=mono[x{i}];' for i,g in enumerate(gains))
    layout=f'{n+1}C'
    graph+=''.join(f'[x{i}]' for i in range(n))
    graph+=f'amerge=inputs={n},pan={layout}|'
    graph+='|'.join(f'c{i}=c{i}' for i in range(n))+f'|c{n}='+'+'.join(f'c{i}' for i in range(n))
    if enabled:
        graph+=f',aresample=96000,alimiter=limit={10**((ceiling-.65)/20)}:level=false:latency=true:release=100,aresample=48000'
    graph+=f',asplit={n}'+''.join(f'[s{i}]' for i in range(n))
    for i,path in enumerate(final):
        graph+=f';[s{i}]pan=mono|c0=c{i}[o{i}]'
    outputs=[v for i,path in enumerate(final) for v in ('-map',f'[o{i}]','-c:a','pcm_s24le',path)]
    sound.ff(*args,'-filter_complex',graph,*outputs)
