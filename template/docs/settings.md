# 設定値の一覧

テンプレート（`template/Podcast音声テンプレート_2人.drp`）と書き出しプリセット（`template/書き出しプリセット/Podcast_MP3_256k_16LKFS.xml`）に入っている値、および前処理（Auphonic）の値です。出典は配布 ZIP 同梱の README と note 記事です。

**値は出発点です。** ある1本の収録で詰めた値なので、声や録音環境が変われば、ちょうどいい値も変わります。自分の素材で書き出して測り、耳で聴いて調整してください。

## 前処理（Auphonic・マルチトラック）

| 場所 | 設定 |
|---|---|
| トラックごと（全員共通） | Noise Reduction ON（Dynamic Denoiser）／Filtering ON（AutoEQ）／Leveler の強さ 100%／Compressor Auto |
| 全体（マスター） | Adaptive Leveler ON／Adaptive Noise Gate ON／Crossgate ON／Loudness Normalization ON・−24 LUFS |
| 出力 | Individual Tracks（話者ごとのトラック）を WAV で |

- 1人あたり −24 LUFS 前後になる設定です。DaVinci Resolve に入れる段階では、まだ大きくしません。
- レベラーは Auphonic でかけるので、Resolve 側ではレベラーを使いません（二重にかけると声が平たく聞こえやすくなります）。
- API で使うときのパラメータ名は `scripts/auphonic_multitrack.py` の `TRACK_ALGORITHMS`・`MASTER_ALGORITHMS` にあります。

### 出力の頭のずれに注意

Auphonic の出力は、条件によって先頭に余分な音が付いて後ろにずれたり、尺が入力より長くなったりすることがあります。話者ごとのトラックを先頭合わせで並べる前に、入力と出力の尺がそろっているか、頭の位置が合っているかを確かめてください。`scripts/auphonic_multitrack.py` は処理後に尺を比べ、0.05 秒を超えて違えば警告を出します（ffprobe が必要）。

## 話者のトラック（話者1・話者2 共通・設定済み）

処理の順番：EQ → De-Esser → Dynamics

| 場所 | 設定 |
|---|---|
| EQ（トラック内蔵） | Fire、HP 160 Hz／12 dB/oct、他バンドOFF、出力 0 dB |
| De-Esser（純正 Fairlight FX） | 7 kHz、狭帯域、50%、中速、S音のみ OFF |
| Dynamics（トラック内蔵） | Comp ON、しきい値 −21 dB、Ratio 3:1、Knee 6、Mix 0、Attack 4 ms、Hold 0、Release 134 ms、Makeup +6.7 dB。Expander／Gate／Limiter OFF |
| Pan | ON、中央、前100F、回転 0 |
| フェーダー | 0 dB |
| トラック形式 | モノラル |

## マスター（Bus 1・設定済み）

処理の順番：Vocal Channel → Limiter

| 場所 | 設定 |
|---|---|
| Vocal Channel（純正 Fairlight FX） | HP／EQ OFF、Comp ON、しきい値 −20 dB、Ratio 2:1、Response 0.10、Gain +4.8 dB |
| Limiter（純正 Fairlight FX） | Input +3.4 dB、Ceiling −1.2 dBTP、Release 190.55 ms、Soft／S-C OFF |
| Bus 内蔵 Dynamics | OFF（内蔵 Dynamics を使うとリミッターの後ろで音量が上がる並びになるため、Vocal Channel → Limiter を別に挿している） |
| フェーダー | 0 dB |

第三者製のプラグインは使っていません。

## 書き出しプリセット（Podcast_MP3_256k_16LKFS.xml）

| 項目 | 設定 |
|---|---|
| 書き出す内容 | 音声のみ |
| 形式 | MP3、44.1 kHz、256 kbps |
| 書き出す音声 | Bus 1（ステレオ） |
| オーディオのノーマライズ | ON → 規格に合わせて最適化 → ITU-R BS.1770-4 |
| ターゲットラウドネス | −16 LKFS |
| ターゲットピーク | −2.0 dBTP |
| 保存先 | 空欄（自分の環境で指定する） |

- LKFS と LUFS は同じものと考えて大丈夫です。
- マスターのリミッターの Ceiling（−1.2 dBTP）はミックスの段階で割れないための上限、書き出しのターゲットピーク（−2.0 dBTP）は最終ファイルの上限で、別々の設定です。
- 書き出したファイルは、もう一度ラウドネスとピークを測って確かめてください（`scripts/measure_loudness.py`）。目安は −16 LUFS ±1、True Peak −2.0 dBTP 以下（±1 は Apple Podcasts の要件 −16 LKFS ±1 に合わせた目安）。

## 各段の音量の目安（作者の収録・Auphonic で前処理して測った値）

| 段 | Integrated（LUFS） |
|---|---|
| 処理なし（全部 OFF） | 約 −24.7 |
| ＋EQ | 約 −24.5 |
| ＋ディエッサー | 約 −24.6 |
| ＋トラックのコンプ | 約 −20.5 |
| ＋マスターのコンプ | 約 −18.5 |
| ＋リミッター | 約 −15.7 |

最後に、書き出しのノーマライズで −16 にそろえます。

測った条件：話者1人だけを鳴らす（もう1人はミュート）／30秒の区間／測りたい段より後ろのエフェクトは OFF、書き出しのノーマライズも OFF／書き出したファイルの Integrated を測る。自分の素材で確かめるときは、プロジェクトを複製して同じ条件で書き出してください（テンプレートそのものは変えずに済みます）。

## ハマりポイント（作者の収録で測ったもの）

- Dynamics の Mix は 0。100 にすると原音が足されて約 6 dB 大きくなった
- Audio Pan が OFF のままだと音量が約 3 dB 変わった。ON にして中央にする

## 配信先ごとの基準

| 配信先 | 基準 |
|---|---|
| Apple Podcasts | −16 LKFS（±1）、ピーク −1 dB 以下（Apple の公式要件） |
| Spotify | −14 LUFS（音楽向けの公式ヘルプ。大きすぎる音は下げられる） |
| YouTube | 公式の数値は非公開。−14 LUFS 前後で再生音量がそろえられていると広く言われている |

YouTube 用だけ書き出し設定のターゲットラウドネスを −14 にして別に書き出すのが確実です（ピークは −1 dBTP 以下を目安に、書き出したファイルを測って確かめる）。測るときは `python3 scripts/measure_loudness.py <ファイル> --target -14 --max-peak -1.0`。

## 作成環境

DaVinci Resolve Studio 21.1.1／macOS で作成。DaVinci Resolve 21.1 以降が必要です（それより古い版では開けません）。無料版・Windows では実機確認をしていません。空のプロジェクトなので、完成音のラウドネスを保証するものではありません。
