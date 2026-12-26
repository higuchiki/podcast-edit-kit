"""プロジェクト内の文字列と入れ子の保存記録を検査する。"""
import re,zlib
from xml.sax.saxutils import escape

def backend():
    try:
        from compression import zstd
        return '標準',zstd
    except ImportError:
        import ctypes as c
        # Homebrewの既知の場所だけを見る。作業先のライブラリはロードしない。
        for root in ('/opt/homebrew','/usr/local'):
            try:
                lib=c.CDLL(root+'/opt/zstd/lib/libzstd.1.dylib')
                buf=[c.c_void_p,c.c_size_t]
                for key,args,ret in [('findFrameCompressedSize',buf,c.c_size_t),
                                     ('decompressBound',buf,c.c_ulonglong),
                                     ('decompress',buf+buf,c.c_size_t),
                                     ('isError',[c.c_size_t],c.c_uint)]:
                    f=getattr(lib,'ZSTD_'+key)
                    f.argtypes=args
                    f.restype=ret
                return 'Homebrew zstd',lib
            except (OSError,AttributeError):
                continue
        return 'なし（圧縮DRPの補修時のみ必要）',None

def unpack_zstd(b):
    kind,lib=backend()
    if not lib:raise ValueError('圧縮DRPの補修には zstd が必要です。準備手順を確認してください。')
    if kind=='標準':
        obj=lib.ZstdDecompressor()
        raw=obj.decompress(b,max_length=67108865)
        if not obj.eof:raise ValueError('圧縮記録が不完全か大きすぎます')
        return raw,len(b)-len(obj.unused_data)
    import ctypes
    size=lib.ZSTD_findFrameCompressedSize(b,len(b))
    if lib.ZSTD_isError(size):raise ValueError('圧縮記録が不完全です')
    cap=lib.ZSTD_decompressBound(b,size)
    if cap>67108864:raise ValueError('圧縮記録が大きすぎます')
    out=ctypes.create_string_buffer(cap)
    n=lib.ZSTD_decompress(out,cap,b,size)
    if lib.ZSTD_isError(n):raise ValueError('圧縮記録を復元できません')
    return out[:n],size

def layers(b,stats,depth=0):
    if depth>12:raise ValueError('入れ子が深すぎます')
    compressed=[]
    for m in re.finditer(rb'(?<![0-9a-fA-F])[0-9a-fA-F]{16,}(?![0-9a-fA-F])',b):
        if len(m[0])%2:continue
        stats['hex']+=1
        yield from layers(bytes.fromhex(m[0].decode()),stats,depth+1)
    for m in re.finditer(rb'\x78[\x01\x5e\x9c\xda]|\x28\xb5\x2f\xfd',b):
        if m[0][0]==120:
            try:raw=zlib.decompress(b[m.start():])
            except zlib.error:continue
            stats['zlib']+=1
        else:
            raw,size=unpack_zstd(b[m.start():])
            compressed.append((m.start(),m.start()+size))
            stats['zstd']+=1
        yield from layers(raw,stats,depth+1)
    # 圧縮フレーム内にはパスの断片もある。復元後の完全な値を上で調べる。
    for a,end in reversed(compressed):b=b[:a]+b[end:]
    yield b

def inspect_data(data,paths=(),private=()):
    stats=dict(hex=0,zlib=0,zstd=0)
    from resolve_data import _pbpack
    allowed={b'>'+escape(str(p)).encode()+b'<' for p in paths}
    allowed.update(_pbpack([(1,2,str(p.parent).encode()),(2,2,p.name.encode())]) for p in paths)
    encodings=('utf-8','utf-16-le','utf-16-be')
    roots=['/' + x + '/' for x in ('Users','Volumes','private','home','var','tmp','Library','Applications','opt','usr')]
    tokens=[x.encode(enc) for enc in encodings for x in roots+list(private)]
    masks=sorted(allowed,key=len,reverse=True)
    for name,b in data.items():
        for layer in layers(b,stats):
            if allowed:
                for v in masks:
                    layer=layer.replace(v,b'')
            if any(t in layer for t in tokens) or re.search(rb'[a-zA-Z0-9_.+%-]@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}',layer.replace(b'\0',b'')):
                raise ValueError('素材以外の保存先または個人情報を検出 '+name)
    return stats
