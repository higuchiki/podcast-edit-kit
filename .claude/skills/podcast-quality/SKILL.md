---
name: podcast-quality
description: 音質だけの回の編集準備、または音質＋カットの音声送信。
---
# 音質の準備

日本語で質問と結果だけ伝える。原本不変。拒否時は即停止。画面操作や公開をしない。音声送信は下の了解後だけ。鍵はキーチェーンのみ。未導入の機能を頼まれたら追加するか聞き、了承後だけ podcast-setup に従う。

「音質＋カット」の回は podcast-edit の手順を使い、送信時だけこの文書の送信手順を使う。「カットだけ」は送信しない。

## 音質だけ

キット直下の .claude/skills/podcast-edit/references/準備.md を確認。文字起こし用の道具・モデルを入れない。文章の了解は聞かない。ファイル名がAIに渡る。下の取り込み・番組確定手順を使い、収録場所で kit.py inspect。必要な空きと目安を伝える。途中再開は `python3 -B .claude/skills/podcast-edit/scripts/kit.py next 収録場所`。
1. `python3 -B .claude/skills/podcast-edit/scripts/kit.py analyze 音源…`。録画があれば `--zoom "録画の場所"` を末尾に付ける。複数なら先に選んでもらう。同期の失敗を迂回しない。
2. Auphonicを選んだときだけ下の手順で送信。送信が済んだ依頼は再発注しない。
3. `python3 -B .claude/skills/podcast-edit/scripts/kit.py export 音源…` に同じ録画指定を付ける。出力をそのまま伝える。書き出し案内は `python3 -B .claude/skills/podcast-edit/scripts/kit.py status 収録場所 --delivery`。音質だけではカット・補修・文字起こしはしない。

## 取り込みと番組の確定

必ずキット直下の `.claude/skills/podcast-edit/references/取り込み.md` を全文読み、番組と回を確定する。ここでも手順にある命令だけを1本ずつ実行する。

## Auphonicの送信手順

対象の番組の 利用.json で Auphonic が true で、settings の音声処理が Auphonic のときだけ。キーは本人が セットアップ.md の方法で登録する。AIは鍵を求めない。

録り方が未記入・不一致なら本人に確認する。推測せず、答えに従って番組の 利用.json の「録り方」と「場所」（同室／別々）をそろえる。

1. `python3 -B .claude/skills/podcast-edit/scripts/kit.py cloud-check 音源…`。再利用の表示なら送信なしで進む。依頼記録があれば3へ。残り枠と今回の長さを含む質問をそのまま伝えて待つ。文字起こしへの了解は流用しない。
2. 本人がこの回の音声送信について明確に「了解済み」と答えた時だけ `python3 -B .claude/skills/podcast-edit/scripts/kit.py cloud-send 音源… --answer 了解済み` を一度だけ実行。設定変更後の再送は、枠を再び使う旨を含む質問に本人が「再送了解済み」と明答したときだけ `--answer 再送了解済み` に替える。前回の返事を流用しない。無応答・中断でも再送しない。
3. 結果不明・処理中は `python3 -B .claude/skills/podcast-edit/scripts/kit.py cloud-resume 音源…` で状態と結果だけを確認。完了前は時間を空け、連続照会しない。検証成功まで編集を書き出さない。失敗・不足は表示を伝えて本人に選んでもらう。勝手な切替、再発注、分割、ジングル削除、アカウント切替、出力を手本にした調整は禁止。
4. 本人が明確に「この回はMac内」を選んだときだけ `python3 -B .claude/skills/podcast-edit/scripts/kit.py cloud-local 音源… --answer Mac内` で記録し、同じ回で通常のMac内処理に進む。既に開始した処理や消費した枠は取り消せないことも伝える。

