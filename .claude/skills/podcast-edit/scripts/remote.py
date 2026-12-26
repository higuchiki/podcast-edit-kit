"""Auphonic専用。認証はキーチェーンから読み、転送・ログには渡さない。"""
import sys
sys.dont_write_bytecode=True
import ctypes as ct
from ctypes.util import find_library
import getpass
import http.client
import json
import ssl
import uuid
import re
import shutil
from urllib.parse import urlsplit,parse_qs
from sound import stop

SERVICE=b'podcast-edit-kit.auphonic'
ACCOUNT=b'default'
HOST='auphonic.com'


def keychain(new=None):
    if sys.platform!='darwin':stop('macOSのキーチェーンが必要です。')
    lib=ct.CDLL(find_library('Security'))
    args=(None,len(SERVICE),SERVICE,len(ACCOUNT),ACCOUNT)
    if new is not None:
        if not re.fullmatch(rb'[!-~]+',new):stop('APIキーの入力を確認してください。')
        if lib.SecKeychainAddGenericPassword(*args,len(new),new,None):
            stop('保存できません。既存の登録またはキーチェーンの許可を確認してください。')
        return
    size=ct.c_uint32()
    data=ct.c_void_p()
    if lib.SecKeychainFindGenericPassword(*args,ct.byref(size),ct.byref(data),None):
        stop('キーチェーンでAPIキーを確認できません。本人がセットアップ手順で登録してください。')
    try:return ct.string_at(data,size.value).decode('ascii')
    finally:lib.SecKeychainItemFreeContent(None,data)


def register():
    if not sys.stdin.isatty() or not sys.stderr.isatty():stop('本人のターミナルで入力してください。')
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter('error',getpass.GetPassWarning)
        keychain(getpass.getpass('Auphonic APIキー（非表示）: ').encode())
    print('キーチェーンに登録しました。')


def endpoint(url,signed=False):
    u=urlsplit(url)
    if (u.scheme!='https' or not u.hostname or u.username is not None or u.port not in (None,443)
            or u.fragment or '\\' in url or not u.path.startswith('/') or u.path.startswith('//')):
        stop('転送先の形式を確認できません。')
    if signed:
        keys={k.lower() for k in parse_qs(u.query)}
        if not keys.intersection({'signature','x-amz-signature','x-goog-signature','sig','token'}):
            stop('転送先の署名を確認できません。')
    elif u.hostname!=HOST:stop('Auphonic以外の宛先には送信できません。')
    return u.hostname,u.path+('?'+u.query if u.query else '')


def verified_context():
    try:
        context=ssl.create_default_context()
        if context.cert_store_stats()['x509_ca']==0:
            context.load_verify_locations(cafile='/etc/ssl/cert.pem')
        return context
    except OSError:
        stop('証明書を読み込めないため、通信を開始できません。')


def rejected(status):
    if status in (401,403):stop('認証に失敗しました。登録とアクセス権を確認してください。')
    if status in (408,504):stop('通信が時間切れになりました。再送せず状態を確認してください。')
    stop('Auphonicが処理の受付を拒否しました。再送せず状態を確認してください。')


class Client:
    def __init__(self):
        self._key=keychain()
        if not self._key:stop('APIキーが未登録です。')

    def request(self,method,url,body=None,headers=None,out=None,signed=False):
        try:
            return self._request(method,url,body,headers,out,signed)
        except ssl.SSLCertVerificationError:
            stop('証明書を検証できないため、通信を停止しました。')
        except TimeoutError:
            stop('通信が時間切れになりました。再送せず状態を確認してください。')
        except (OSError,http.client.HTTPException):
            stop('通信が正常に完了しませんでした。再送せず状態を確認してください。')

    def _request(self,method,url,body,headers,out,signed):
        host,path=endpoint(url,signed)
        h=dict(headers or {})
        if not signed:h['Authorization']='Bearer '+self._key
        conn=http.client.HTTPSConnection(host,timeout=1800 if out or headers else 60,
                                         context=verified_context())
        try:
            conn.request(method,path,body=body,headers=h)
            response=conn.getresponse()
            if out and not signed and response.status in (301,302,303,307,308):
                return self.request('GET',response.getheader('Location',''),out=out,signed=True)
            if not 200<=response.status<300:rejected(response.status)
            if out:
                with out.open('xb') as f:shutil.copyfileobj(response,f)
                return
            doc=json.loads(response.read().decode())
            status=int(doc.get('status_code',200))
            if doc.get('error_code') or status>=400:rejected(status)
            return doc.get('data') or {}
        finally:conn.close()

    def api(self,method,path,data=None):
        body=None if data is None else json.dumps(data).encode()
        return self.request(method,'https://auphonic.com/api'+path,body,{'Content-Type':'application/json'} if body else None)

    def upload(self,prod,track,path):
        boundary=uuid.uuid4().hex
        head=(f'--{boundary}\r\nContent-Disposition: form-data; name="{track}"; filename="{track}.wav"\r\n'
              'Content-Type: audio/wav\r\n\r\n').encode()
        tail=f'\r\n--{boundary}--\r\n'.encode()
        def parts():
            yield head
            with path.open('rb') as f:
                yield from iter(lambda:f.read(1024*1024),b'')
            yield tail
        self.request('POST',f'https://auphonic.com/api/production/{prod}/upload.json',parts(),
                     {'Content-Type':'multipart/form-data; boundary='+boundary,
                      'Content-Length':str(len(head)+path.stat().st_size+len(tail))})

    def download(self,url,path):
        self.request('GET',url,out=path)


if __name__=='__main__':
    try:register()
    except Exception:stop('キーを保存できませんでした。本人のターミナルで確認してください。')
