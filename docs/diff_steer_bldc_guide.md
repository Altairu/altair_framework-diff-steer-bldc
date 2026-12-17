# 3輪差動独立ステアリング BLDC PWM ガイド

本ドキュメントでは、`CAN_PROTOCOL.md` の BLDC PWM 仕様に対応した `altair_framework` の構成と、Ubuntu 26.04 環境での起動手順を説明します。

## ギヤ比と機体パラメータ

`modules_config.json` の初期値には、提示された歯数から再計算したギヤ比を設定しています。

* 1段目: 14T から 33T (減速比 `33 / 14 = 2.3571`)
* 2段目: 12T から 78T (減速比 `78 / 12 = 6.5`)
* ステア減速比: `(33 / 14) * (78 / 12) = 429 / 28 ≈ 15.3214` (メモ値 20.43 と異なるため再計算値を採用)
* リングギヤからタイヤ: `(18 / 66) * (45 / 18) = 15 / 22 ≈ 0.6818`
* タイヤトータル減速比: `(429 / 28) * (15 / 22) = 585 / 56 ≈ 10.4464` (メモ値 13.93 と異なるため再計算値を採用)
* 車輪径: `105.0 mm` / 旋回直径: `438.5 mm`

## 座標系と MDD 配置

ROS REP-103 に準拠し、ロボット上方向 (12時) を前方 `+X`、左方向を `+Y`、反時計回りを `+Z` としています。

* `STEER1` (`0x200`): `0.0 deg` (前輪 / 上)
* `STEER2` (`0x204`): `-120.0 deg` (右後輪 / 右下)
* `STEER3` (`0x208`): `+120.0 deg` (左後輪 / 左下)

各基板のエンコーダは `ENC0 = M1`、`ENC1 = M2`、`ENC2 = ステア軸` として扱います。

## CAN プロトコル対応

`type: "bldc_pwm"` のユニット (`STEER1`〜`STEER3`) に対しては、旧 PID パラメータ設定 (`0x200..0x203`) や旧モード設定 (`0x210`) を送信しません。Web UI 上でも専用の `BLDC PWM` カードとして表示され、M1/M2 PWM スライダー、停止ボタン、エンコーダリセットボタン、PWM 安全設定、ENC3 (Steer) ハイライト表示が利用できます。

* `base_id + 0x10`: コマンド送信 (`[0x01, mask]` でエンコーダリセット、`[0x02, 0x00]` で緊急停止)
* `base_id + 0x20`: PWM 指令 M1〜M4 (`<HHHH` uint16 LE, `1000..2000 us`, `1500` が停止)
* `base_id + 0x21`: PWM 指令 M5〜M6 (`<HHHH` uint16 LE, 未使用時は `1500, 1500, 0, 0`)
* `base_id + 0x30`, `0x40`, `0x50`: ステータス、エンコーダ角度 (`0.1 deg`)、エンコーダ速度 (`0.01 rps`)

初動安全のため、`modules_config.json` では `max_pwm_delta_us: 300` (1200〜1800 us) に制限しています。

## Ubuntu 26.04 でのビルドと起動

```bash
git clone https://github.com/Altairu/altair_framework-diff-steer-bldc.git
cd altair_framework-diff-steer-bldc
chmod +x build.sh run_standalone.sh run_nuc.sh run_operator.sh run_rviz.sh
./build.sh --clean
```

### シミュレータでの動作確認

```bash
./run_standalone.sh --sim
```

### 実機での起動

```bash
./run_standalone.sh
```

Web UI (`http://localhost:8000/`) から Start Control を押すと、ニュートラル PWM (`1500 us`) を送信して全 MDD の応答を確認します。極性確認には `user_behaviors/diff_steer_unit_test.py`、ゲームパッド操縦には `user_behaviors/diff_steer_teleop.py` を使用してください。
