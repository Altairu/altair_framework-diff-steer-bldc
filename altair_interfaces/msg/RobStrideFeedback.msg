# RobStride モーター フィードバック情報メッセージ定義

float64 position_rad    # 回転角度 [rad]
float64 position_deg    # 回転角度 [deg]
float64 velocity_rad_s  # 回転速度 [rad/s]
float64 torque_nm       # トルク [Nm]
float64 temperature     # モーター温度 [°C]
uint8 fault             # 故障ビット (bit21-16)
uint8 mode_state        # 動作モード状態 (bit23-22)
bool online             # オンライン状態
