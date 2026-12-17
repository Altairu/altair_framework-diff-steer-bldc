# VESC モーター フィードバック情報メッセージ定義

int32 erpm              # 電気角回転数 [ERPM]
float64 motor_rpm       # モーター軸回転数 [rpm]
float64 output_rpm      # 出力軸回転数 [rpm]
float64 raw_angle_deg   # 生電気角 [deg]
float64 motor_angle_deg # モーター軸累積角度 [deg]
float64 angle_deg       # 出力軸累積角度 [deg]
float64 current_a       # モーター電流 [A]
float64 current_in_a    # 入力電流 [A]
float64 duty_percent    # Duty [%]
float64 temp_fet        # FET温度 [°C]
float64 temp_motor      # モーター温度 [°C]
int32 tacho             # タコメータカウント
float64 vin             # 入力電圧 [V]
float64 output_cmd      # 現在の出力指令値
float64 target          # 現在の目標値
string control_mode     # 現在の制御モード
