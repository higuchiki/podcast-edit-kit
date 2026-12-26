"""Resolveのチャンネル表、マーカー、媒体記録。配布時に展開済みの構造を使う。"""
import math,re,struct,zlib
NAMES_ITEM=188
MARK=bytes.fromhex('66886677')
REC_TAIL=412
LOCKABLE_TAG=10001

def unpack_blob(hx):
    b=bytes.fromhex(hx)
    if b[:4]!=struct.pack('>I',2) or len(b)-8!=struct.unpack_from('>I',b,4)[0] or b[8]!=128:
        raise ValueError('未対応の素材情報')
    return b[9:]

def _zstd_decompress(data):
    from resolve_scan import unpack_zstd
    return unpack_zstd(data)[0]


class _R:

    def __init__(self, b):
        self.b, self.o = (b, 0)

    def u32(self):
        v = struct.unpack_from('>I', self.b, self.o)[0]
        self.o += 4
        return v

    def take(self, n):
        v = self.b[self.o:self.o + n]
        self.o += n
        return v

def _qstr(r):
    n = r.u32()
    return None if n == 4294967295 else r.take(n).decode('utf-16-be')

def _qvar(r):
    t = r.u32()
    r.take(1)
    if t == 1:
        return bool(r.take(1)[0])
    if t == 2:
        return struct.unpack('>i', r.take(4))[0]
    if t == 3:
        return r.u32()
    if t == 4:
        return struct.unpack('>q', r.take(8))[0]
    if t == 5:
        return struct.unpack('>Q', r.take(8))[0]
    if t == 6:
        return struct.unpack('>d', r.take(8))[0]
    if t == 10:
        return _qstr(r)
    if t == 12:
        n = r.u32()
        return None if n == 4294967295 else r.take(n)
    if t == 8:
        n = r.u32()
        return {_qstr(r): _qvar(r) for _ in range(n)}
    if t == 9:
        n = r.u32()
        return [_qvar(r) for _ in range(n)]
    if t == 11:
        n = r.u32()
        return [_qstr(r) for _ in range(n)]
    raise ValueError('未対応のQVariant型 %d' % t)

def parse_fieldsblob(b):
    r = _R(b)
    r.u32()
    n = r.u32()
    return {_qstr(r): _qvar(r) for _ in range(n)}

def _parse_records(b, p, stop=None):
    recs = []
    while p + 12 <= len(b):
        t, item, n = struct.unpack_from('<III', b, p)
        if t != 1 or item > 65535 or n == 0 or (n > 4096) or (p + 12 + 4 * n > len(b)):
            break
        if item == NAMES_ITEM:
            vals, q = ([], p + 12)
            try:
                for _ in range(n):
                    ln = struct.unpack_from('<I', b, q)[0]
                    if ln > 1000:
                        raise ValueError
                    vals.append(b[q + 4:q + 4 + ln].decode('utf-8'))
                    q += 4 + ln
            except Exception:
                break
            recs.append((p, item, n, vals))
            p = q
            continue
        recs.append((p, item, n, list(struct.unpack_from('<%di' % n, b, p + 12))))
        p += 12 + 4 * n
        if stop is not None and p >= stop:
            break
    return (recs, p)

def channel_tables(b):
    tables = []
    pat = struct.pack('<II', 1, NAMES_ITEM)
    for m in re.finditer(re.escape(pat), b):
        o = m.start()
        n = struct.unpack_from('<I', b, o + 8)[0]
        if n == 0 or n > 4096:
            continue
        start = None
        for c in range(max(0, o - 32768), o):
            if b[c:c + 4] != b'\x01\x00\x00\x00':
                continue
            it, nn = struct.unpack_from('<II', b, c + 4)
            if nn != n or it > NAMES_ITEM:
                continue
            r, _ = _parse_records(b, c, stop=o + 1)
            if any((x[0] == o for x in r)):
                start = c
                break
        if start is None:
            continue
        recs, _ = _parse_records(b, start)
        names = next((x[3] for x in recs if x[1] == NAMES_ITEM))
        items = {}
        for _, item, _, vals in recs:
            items.setdefault(item, vals)
        if names and names[0].startswith('Bus'):
            for item, vals in _bus_part_a(b, start, n).items():
                items.setdefault(item, vals)
        tables.append({'names': names, 'items': items, 'record_start': start})
    return tables

def _bus_part_a(b, before, n):
    recs = _bus_part_a_records(b, before, n)
    out = {}
    for _, item, _, vals in recs:
        out.setdefault(item, vals)
    return out

def _bus_part_a_records(b, before, n):
    pat = struct.pack('<IIIII', 0, 7, 1, 1, n)
    best = None
    for m in re.finditer(re.escape(pat), b[:before]):
        recs, _ = _parse_records(b, m.start() + 8)
        if len(recs) >= 10 and all((x[2] == n for x in recs)):
            best = recs
    return best or []

def _varint(b, i):
    v = s = 0
    while True:
        c = b[i]
        i += 1
        v |= (c & 127) << s
        s += 7
        if c < 128:
            return (v, i)

def _pb(b):
    out, i = ([], 0)
    while i < len(b):
        key, i = _varint(b, i)
        f, wt = (key >> 3, key & 7)
        if wt == 0:
            v, i = _varint(b, i)
        elif wt == 1:
            v, i = (b[i:i + 8], i + 8)
        elif wt == 2:
            n, i = _varint(b, i)
            v, i = (b[i:i + n], i + n)
        elif wt == 5:
            v, i = (b[i:i + 4], i + 4)
        else:
            raise ValueError('wiretype %d' % wt)
        out.append((f, wt, v))
    return out

def _zigzag(n):
    return n << 1 ^ n >> 63

def _unzigzag(v):
    return v >> 1 ^ -(v & 1)

def _vint(n):
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    out.append(n)
    return bytes(out)

def _pbpack(fields):
    out = b''
    for f, w, v in fields:
        out += _vint(f * 8 + w)
        out += _vint(v) if w == 0 else _vint(len(v)) + v if w == 2 else v
    return out

def lockable_payload(fields_blob):
    try:
        d = parse_fieldsblob(fields_blob)
    except Exception:
        return None
    bd = d.get('BlobData')
    if not isinstance(bd, (bytes, bytearray)) or len(bd) < 9:
        return None
    tag, n = struct.unpack_from('>II', bd, 0)
    if tag != LOCKABLE_TAG or n != len(bd) - 8:
        return None
    if bd[8] == 128:
        return bytes(bd[9:])
    if bd[8] == 129:
        return _zstd_decompress(bytes(bd[9:]))
    return None

def lockable_fields_blob(payload):
    bd = struct.pack('>II', LOCKABLE_TAG, len(payload) + 1) + b'\x80' + payload
    key = 'BlobData'.encode('utf-16-be')
    return struct.pack('>II', 1, 1) + struct.pack('>I', len(key)) + key + struct.pack('>IB', 12, 0) + struct.pack('>I', len(bd)) + bd

def decode_markers(payload, colors):
    out = []
    for f, w, v in _pb(payload):
        if (f, w) != (2, 2):
            continue
        for ef, ew, ev in _pb(v):
            if ew != 2 or ef not in (1, 2):
                continue
            e = {}
            for a, b_, c in _pb(ev):
                e.setdefault(a, c)
            if ef == 1:
                pos = e.get(1, 0)
                if not isinstance(pos, int):
                    raise ValueError('unexpected legacy marker position')
                frame = pos
            else:
                pos = e.get(1, b'')
                if not isinstance(pos, bytes):
                    raise ValueError('unexpected marker position')
                frame = _unzigzag(dict(((a, c) for a, b_, c in _pb(pos))).get(1, 0))
            val = e.get(2, b'')
            if len(val) < 8 or struct.unpack_from('>I', val, 4)[0] != len(val) - 8:
                raise ValueError('unexpected marker record')
            body = dict(((a, c) for a, b_, c in _pb(val[8:]))).get(1, b'')
            code, texts, custom = (0, [], '')
            for a, b_, c in _pb(body):
                if a == 1 and b_ == 0:
                    code = c
                elif a == 3 and b_ == 2:
                    texts.append(c.decode('utf-8'))
                elif a == 6 and b_ == 2:
                    custom = c.decode('utf-8')
            if len(texts) != 3:
                raise ValueError('unexpected marker text fields')
            out.append({'frame': frame, 'color': colors.get(code, '未較正(%d)' % code), 'name': texts[2], 'note': texts[0], 'duration': int(texts[1]), 'custom_data': custom})
    return sorted(out, key=lambda m: m['frame'])

def encode_markers(markers, colors):
    codes = {v: k for k, v in colors.items()}
    entries = []
    for m in sorted(markers, key=lambda m: m['frame']):
        if m['color'] not in codes:
            raise ValueError('unknown marker color: %s' % m['color'])
        body = [(1, 0, codes[m['color']]), (3, 2, m.get('note', '').encode('utf-8')), (3, 2, str(int(m.get('duration', 1))).encode()), (3, 2, m.get('name', '').encode('utf-8'))]
        if m.get('custom_data'):
            body.append((6, 2, m['custom_data'].encode('utf-8')))
        inner = _pbpack([(1, 2, _pbpack(body))])
        val = struct.pack('>II', 2, len(inner)) + inner
        pos = _zigzag(int(m['frame']))
        entries.append((2, 2, _pbpack([(1, 2, _pbpack([(1, 0, pos)]) if pos else b''), (2, 2, val)])))
    return _pbpack(entries)

def _locate_model(blob):
    r = _R(blob)
    r.u32()
    n = r.u32()
    for _ in range(n):
        k = _qstr(r)
        t = struct.unpack_from('>I', blob, r.o)[0]
        if k == 'FLStudioModelBA':
            assert t == 12, t
            lo = r.o + 5
            ln = struct.unpack_from('>I', blob, lo)[0]
            return (lo, lo + 4, ln)
        _qvar(r)
    return None

def _qcompress(raw):
    return struct.pack('>I', len(raw)) + zlib.compress(raw, 9)

def chunks(b):
    out = []
    for m in re.finditer(re.escape(MARK), b):
        p = m.start()
        if p + 12 > len(b):
            continue
        v, ln = struct.unpack_from('<II', b, p + 4)
        if v != 1 or p + 12 + ln > len(b):
            continue
        name = b[p - 36:p - 4].split(b'\x00')[0].decode('latin1') if p >= 36 else ''
        out.append({'pos': p, 'len': ln, 'end': p + 12 + ln, 'name': name})
    return out

def _chunk(b, name):
    c = [x for x in chunks(b) if x['name'] == name]
    return c[0] if c else None

def parse_context(b):
    c = _chunk(b, 'EffectContext')
    pl = b[c['pos'] + 12:c['end']]
    n = struct.unpack_from('<I', pl, 0)[0]
    p, ents = (4, [])
    for _ in range(n):
        k, m = struct.unpack_from('<II', pl, p)
        ents.append((k, list(struct.unpack_from('<%dI' % m, pl, p + 8))))
        p += 8 + 4 * m
    assert p == len(pl), 'EffectContext の長さ不一致'
    return (c, ents)

def split_records(pl):
    ver, n = struct.unpack_from('<II', pl, 0)
    assert ver == 5, ver
    p, out = (8, [])
    for _ in range(n):
        ln = 12 + struct.unpack_from('<I', pl, p + 4)[0] + REC_TAIL
        out.append(pl[p:p + ln])
        p += ln
    assert p == len(pl), 'EffectPresets の長さ不一致 %d/%d' % (p, len(pl))
    return out

def split_recs(pl):
    return split_records(pl)

def retag(rec, col):
    return bytes([0, col, 0, rec[3]]) + rec[4:]

def replace_presets(b, recs):
    c = _chunk(b, 'EffectPresets')
    assert c, 'EffectPresets が無い drp は未対応'
    allr = sorted(recs, key=lambda r: (r[3], r[1], r[0]))
    body = struct.pack('<II', 5, len(allr)) + b''.join(allr)
    delta = len(body) - c['len']
    b = b[:c['pos'] + 8] + struct.pack('<I', len(body)) + body + b[c['end']:]
    root = struct.unpack_from('<I', b, 8)[0]
    b = b[:8] + struct.pack('<I', root + delta) + b[12:]
    assert struct.unpack_from('<I', b, 8)[0] == len(b) - 12, 'ルート長不一致'
    return b

def current_recs(b):
    c = _chunk(b, 'EffectPresets')
    return split_recs(b[c['pos'] + 12:c['end']]) if c else []

def vint(n):
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    out.append(n)
    return bytes(out)

def pbpack(fields):
    out = b''
    for f, w, v in fields:
        out += vint(f * 8 + w)
        out += vint(v) if w == 0 else vint(len(v)) + v if w == 2 else v
    return out

def pack_blob(payload):
    return (struct.pack('>II', 2, len(payload) + 1) + b'\x80' + payload).hex()

def qstr(value):
    b = value.encode('utf-16-be')
    return struct.pack('>I', len(b)) + b

def qpatch(blob, updates):
    r = _R(blob)
    version, n = (r.u32(), r.u32())
    out = blob[:8]
    found = set()
    for _ in range(n):
        start = r.o
        key = _qstr(r)
        pos = r.o
        typ = struct.unpack_from('>I', blob, pos)[0]
        _qvar(r)
        if key not in updates:
            out += blob[start:r.o]
            continue
        found.add(key)
        val = updates[key]
        enc = {2: lambda: struct.pack('>i', val), 3: lambda: struct.pack('>I', val), 4: lambda: struct.pack('>q', val), 6: lambda: struct.pack('>d', val), 10: lambda: qstr(val), 12: lambda: struct.pack('>I', len(val)) + val}
        if typ not in enc:
            raise ValueError('unsupported QVariant: ' + key)
        out += blob[start:pos + 5] + enc[typ]()
    if found != set(updates) or r.o != len(blob):
        raise ValueError('unexpected QVariantMap shape')
    return out

def list_map_patch(blob, updates):
    if len(blob) < 23 or blob[:19] != bytes.fromhex('00000001000000010000000200300000000c00'):
        raise ValueError('only single audio stream supported')
    size = struct.unpack_from('>I', blob, 19)[0]
    if size != len(blob) - 23:
        raise ValueError('bad audio map length')
    data = qpatch(blob[23:], updates)
    return blob[:19] + struct.pack('>I', len(data)) + data

def qedit(blob, updates, remove=()):
    r = _R(blob)
    version, count = (r.u32(), r.u32())
    entries = {}
    for _ in range(count):
        start = r.o
        key = _qstr(r)
        _qvar(r)
        if key in entries:
            raise ValueError('duplicate Qt key')
        entries[key] = blob[start:r.o]
    if version != 1 or r.o != len(blob):
        raise ValueError('unexpected Qt map')
    for key in remove:
        entries.pop(key, None)
    for key, (typ, value) in updates.items():
        enc = {2: lambda: struct.pack('>i', value), 3: lambda: struct.pack('>I', value), 10: lambda: qstr(value), 12: lambda: struct.pack('>I', len(value)) + value}
        entries[key] = qstr(key) + struct.pack('>IB', typ, 0) + enc[typ]()
    return struct.pack('>II', 1, len(entries)) + b''.join((entries[k] for k in sorted(entries, reverse=True)))

def qmap(updates):
    return qedit(struct.pack('>II', 1, 0), updates)

def list_map_edit(blob, updates, remove=()):
    list_map_patch(blob, {})
    data = qedit(blob[23:], updates, remove)
    return blob[:19] + struct.pack('>I', len(data)) + data

def channel_vector(ref, channels):
    return qmap({str(i): (12, qmap(dict({'MediaRef': (10, ref)}, **{'ChannelIdx': (2, i)} if i else {}))) for i in range(channels)})

def virtual_audio(blob, channels):
    return qpatch(blob, {'ChannelsBA': struct.pack('>II', 2, channels) + b''.join((struct.pack('>I', 16385 + i) for i in range(channels))), 'AudioType': 1 if channels == 1 else 0})
