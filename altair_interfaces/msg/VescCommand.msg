# VESC モーター制御コマンドメッセージ定義

float64 target          # 目標値 (duty: -0.95〜0.95, current/brake: A, rpm/speed_pid: 出力軸rpm, position_pid: 出力軸deg)
string mode             # 空文字なら設定モードを使用 ("duty", "current", "rpm", "speed_pid", "position_pid", "brake")
bool reset_zero         # true の場合、累積角度原点を 0 deg にリセット
