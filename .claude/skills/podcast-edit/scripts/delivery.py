import json
SCREEN='画面の言葉は版によって少し違うことがあります。'
def edit_state(title,folder):
    # 前の版で作った回は、ファイルに残る名前と _cut の音の有無に合わせて案内する。
    p=folder/(title+'.otio')
    if not title or not p.is_file():return title+' 編集用',True
    t=json.loads(p.read_text(encoding='utf8'))
    return t['name'],all(x['enabled'] for x in t['tracks']['children'] if x['name'].endswith('_cut'))
def delivery(title,folder,manual=False):
    if manual:
        scope='映像と音声の全列' if (folder/'映像のみ.mp4').is_file() else '全員の音声の列'
        name,heard=edit_state(title,folder)
        if heard:cut=f'「_cut」（切る案を置く列）の音も鳴ります。残す所はそのままで構いません。切る所は{scope}で同じ範囲を取り除き、後ろを前に寄せます。切ってよい所を詰めずに書き出すと、その音が完成品に入ります。'
        else:cut=f'「_cut」（切る案を置く、音の出ない列）にある音は、そのままでは間として残ります。残す音は同じ人の元の列へ戻します。詰める範囲は{scope}で取り除き、後ろを前に寄せます。'
        route=[f'メディアプールで「{name}」（切る前の長さの版）を右クリック→「タイムラインを複製」。複製をダブルクリックして開きます。',
               cut]
    else:
        route=[f'メディアプールで「{title} プレビュー」を右クリック→「タイムラインを複製」。複製をダブルクリックし、聴いて書き出します。']
    return [
        'DaVinci Resolve 21.1以降が必要です。',
        '試し聴き.mp3 は確認用です。完成品はResolveで声の仕上げを通して書き出します。',
        f'Resolveのプロジェクトマネージャーで「読み込み」を選び、番組フォルダ内の「{folder.parent.name}/{folder.name}/{title}.drp」を開きます。',
        *route,
        'デリバー（書き出し画面）→左上のレンダー設定「…」→プリセットを読み込み→キットの「template → 書き出しプリセット」にある Podcast_MP3_256k_16LKFS.xml を選択。保存先と名前を決め、レンダーキューに追加→すべてレンダー。',
        'Resolveの手直しはキットに戻りません。作り直す前に別名で保存してください。',
        *([] if manual else ['手で仕上げたい時は聞いてください。']),SCREEN
    ]

