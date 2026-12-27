---
name: podcast-setup
description: ポッドキャスト編集キットの初期設定、番組追加、用途の変更、機能追加。
---
# はじめに
すべて日本語。安全上の拒否では中止。本人が保存先を決める前に取得しない。既存のキットを複製しない。GitHubのmainのコミットをAPIで一度確認し、以後は同じ40桁のSHAを使う。初回に読み込んだこの手順のSHAを引き継ぐ。新規の場合は指定先に空のキットフォルダを作り、以下はその直下で行う。Python 3.9以上の導入が必要な場合は許可を取る。git・ghは不要。

1. 初回だけ、同じSHAの `https://raw.githubusercontent.com/higuchiki/podcast-edit-kit/SHA/.claude/skills/podcast-setup/` の files.json を読み、install.py を一時的にメモリ上で取得して files の同じ相対パスの sha256 と一致した場合だけ、空のキット内の `.claude/skills/podcast-setup/install.py` に新規保存する。未確認のプログラムを実行しない。次に `python3 -B .claude/skills/podcast-setup/install.py --commit SHA --install セットアップ`。まだ他の機能は取らない。第20版からの移行は本人が両方を同じ版に更新することに同意したときのみ、元のキットにこの導入用ファイルだけを同じ手順で新規保存し、上の命令の末尾に --migrate を付ける。既存番組は再質問しない。改変済みのプログラムで止まったら上書きしない。
2. 新規の番組では `python3 -B .claude/skills/podcast-setup/install.py` の最初の質問を本人に伝えて待つ。導入済み一覧は内部用。取得を中断したら同じ版で導入をやり直し、機能導入後に質問を中断した場合は手元の セットアップ.md に従う。機能追加なら番組と希望を確認し、足りない機能の取得を希望するか聞く。
3. 本人の許可後だけ `python3 -B .claude/skills/podcast-setup/install.py --install "選んだ用途"`。取得は保存済みの版に固定。更新時は同じ命令に --commit SHA を追加し、版違いが出たら全機能をそろえてよいか聞き、同意があったときだけ --upgrade を足す。失敗したら先に進まない。
4. 手元の セットアップ.md を最後まで読む。新規は既に答えた用途を wizard.py の最初の回答として渡す。取得に同意しなければ追加せず終了。番組の設定や作業は導入プログラムで書き換えない。
