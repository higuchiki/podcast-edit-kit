import json
SCREEN='画面の言葉は版によって少し違うことがあります。'
def edit_name(title,folder):
    # 前の版で作った回は、ファイルに残る名前をそのまま案内する。
    p=folder/(title+'.otio')
    return json.loads(p.read_text(encoding='utf8'))['name'] if title and p.is_file() else title+' 編集用'
def delivery(title,folder,manual=False):
    if manual:
        scope='映像と音声の全列' if (folder/'映像のみ.mp4').is_file() else '全員の音声の列'
        route=[f'メディアプールで「{edit_name(title,folder)}」（切る前の長さの版）を右クリック→「タイムラインを複製」。複製をダブルクリックして開きます。',
               f'「_cut」（切る案を置く、音の出ない列）にある音は、そのままでは間として残ります。残す音は同じ人の元の列へ戻します。詰める範囲は{scope}で取り除き、後ろを前に寄せます。']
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

