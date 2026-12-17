# RobStride モーター制御コマンドメッセージ定義

float64 target          # 目標値 (mit/position: deg, speed: rpm, current: A)
string mode             # 空文字なら設定モードを使用 ("mit", "position", "speed", "current")
float64 kp              # MIT モード用比例ゲイン (0〜500)
float64 kd              # MIT モード用微分ゲイン (0〜5)
float64 torque_ff       # MIT モード用フィードフォワードトルク [Nm]
bool reset_zero         # true の場合、現在位置を 0 rad (ゼロ点) に設定
bool enable             # true: 有効化, false: 無効化/通常制御時は無視
