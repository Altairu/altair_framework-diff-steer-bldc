import math
import struct
import time
from typing import Optional
from can_msgs.msg import Frame
from altair_interfaces.msg import VescCommand, VescFeedback
from altair_core.modules.base_module import BaseModulePlugin, register_module

# VESC CAN コマンドID (送信)
CAN_PACKET_SET_DUTY = 0
CAN_PACKET_SET_CURRENT = 1
CAN_PACKET_SET_CURRENT_BRAKE = 2
CAN_PACKET_SET_RPM = 3

# VESC CAN ステータスID (受信)
CAN_PACKET_STATUS_1 = 9   # 0x09: ERPM, Motor Current, Duty
CAN_PACKET_STATUS_4 = 16  # 0x10: Temp FET, Temp Motor, Current In, PID Pos
CAN_PACKET_STATUS_5 = 27  # 0x1B: Tachometer, Vin


def parse_vesc_id(base_id_raw) -> Optional[int]:
    """
    VESC ID (0〜255, 既定 0x64) をパースする。
    "0x64" などの16進表記と "100" の10進表記の双方に対応する。
    """
    raw = str(base_id_raw or "").strip()
    if not raw:
        return None
    try:
        val = int(raw, 0)
        if 0 <= val <= 255:
            return val
    except ValueError:
        try:
            val = int(raw, 16)
            if 0 <= val <= 255:
                return val
        except ValueError:
            return None
    return None


class VescClient:
    """
    VESC (30A 6S FOC互換ESC) 制御用クライアントクラス
    """

    def __init__(self, node, name: str):
        self.node = node
        self.name = name
        self.latest_feedback = VescFeedback()
        self.cmd_pub = node.create_publisher(VescCommand, f"/altair/{name}/cmd", 10)
        self.feedback_sub = node.create_subscription(
            VescFeedback,
            f"/altair/{name}/feedback",
            self._feedback_callback,
            10,
            callback_group=node.callback_group,
        )

    def _feedback_callback(self, msg: VescFeedback):
        self.latest_feedback = msg

    def set_target(self, target: float, mode: Optional[str] = None):
        """目標値を設定する (mode 省略時はモジュール設定の制御モードを使用)"""
        val = float(target)
        if not math.isfinite(val):
            val = 0.0
        msg = VescCommand()
        msg.target = val
        msg.mode = str(mode) if mode else ""
        msg.reset_zero = False
        self.cmd_pub.publish(msg)

    def set_duty(self, duty: float):
        """Duty比を設定する (-0.95〜0.95)"""
        self.set_target(duty, mode="duty")

    def set_current(self, current_a: float):
        """電流指令値 [A] を設定する"""
        self.set_target(current_a, mode="current")

    def set_rpm(self, output_rpm: float):
        """VESC内蔵RPM制御の目標出力軸回転数 [rpm] を設定する"""
        self.set_target(output_rpm, mode="rpm")

    def set_speed(self, output_rpm: float):
        """ホスト側速度PIDの目標出力軸回転数 [rpm] を設定する"""
        self.set_target(output_rpm, mode="speed_pid")

    def set_position(self, deg: float):
        """ホスト側位置PIDの目標出力軸角度 [deg] を設定する"""
        self.set_target(deg, mode="position_pid")

    def set_brake(self, current_a: float):
        """ブレーキ電流 [A] を設定する"""
        self.set_target(current_a, mode="brake")

    def reset_zero(self):
        """多回転累積角度の現在位置を 0° にリセットする"""
        msg = VescCommand()
        msg.target = 0.0
        msg.mode = ""
        msg.reset_zero = True
        self.cmd_pub.publish(msg)

    def stop(self):
        """出力をゼロにして停止する"""
        self.set_target(0.0, mode="current")

    def get_feedback(self) -> VescFeedback:
        """最新のフィードバックメッセージ (VescFeedback) を返す"""
        return self.latest_feedback


@register_module("vesc")
class VescModulePlugin(BaseModulePlugin):
    """
    VESC (30A 6S FOC互換ESC) モジュールプラグイン
    """

    def __init__(self, manager_node, module_config: dict):
        super().__init__(manager_node, module_config)
        v_cfg = module_config.get("vesc") or {}
        self.motor_model = str(v_cfg.get("motor_model", "m2006")).lower()
        self.pole_pairs = max(1, int(v_cfg.get("pole_pairs", 7)))
        self.gear_ratio = float(v_cfg.get("gear_ratio", 36.0))
        if abs(self.gear_ratio) < 1e-6:
            self.gear_ratio = 1.0
        self.control_mode = str(v_cfg.get("control_mode", "duty")).lower()
        self.vel_kp = float(v_cfg.get("vel_kp", 0.002))
        self.vel_ki = float(v_cfg.get("vel_ki", 0.0))
        self.vel_kd = float(v_cfg.get("vel_kd", 0.0))
        self.pos_kp = float(v_cfg.get("pos_kp", 2.0))
        self.pos_ki = float(v_cfg.get("pos_ki", 0.0))
        self.pos_kd = float(v_cfg.get("pos_kd", 0.0))
        self.max_speed_rpm = float(v_cfg.get("max_speed_rpm", 100.0))
        self.max_duty = max(0.0, min(0.95, abs(float(v_cfg.get("max_duty", 0.5)))))
        self.duty_ramp_rate = float(v_cfg.get("duty_ramp_rate", 1.5))
        self.max_current = max(0.0, abs(float(v_cfg.get("max_current", 10.0))))
        self.direction = -1.0 if int(v_cfg.get("direction", 1)) < 0 else 1.0

        self.vesc_id = parse_vesc_id(module_config.get("base_id", "0x64"))

        self.target = 0.0
        self.mode_override = ""
        self.force_stop = False
        self.current_duty = 0.0

        # 無限回転用の累積角度管理 (Status 4 電気角ベース [deg])
        self.prev_raw_angle: Optional[float] = None
        self.total_elec_angle = 0.0
        self.elec_angle_offset = 0.0

        # 最新フィードバック値
        self.erpm = 0
        self.motor_rpm = 0.0
        self.output_rpm = 0.0
        self.raw_angle_deg = 0.0
        self.motor_angle_deg = 0.0
        self.angle_deg = 0.0
        self.current_a = 0.0
        self.current_in_a = 0.0
        self.duty_percent = 0.0
        self.temp_fet = 0.0
        self.temp_motor = 0.0
        self.tacho = 0
        self.vin = 0.0
        self.output_cmd = 0.0

        # PID内部状態
        self.vel_integral = 0.0
        self.vel_prev_error = 0.0
        self.pos_integral = 0.0
        self.pos_prev_error = 0.0
        self.last_pid_time: Optional[float] = None

        self.feedback_pub = None

    def setup_ros_interfaces(self):
        cmd_topic = f"/altair/{self.name}/cmd"
        fb_topic = f"/altair/{self.name}/feedback"
        self.create_module_subscription(VescCommand, cmd_topic, self._on_cmd)
        self.feedback_pub = self.create_module_publisher(VescFeedback, fb_topic)

    def reset_pid(self):
        self.vel_integral = 0.0
        self.vel_prev_error = 0.0
        self.pos_integral = 0.0
        self.pos_prev_error = 0.0
        self.last_pid_time = None
        self.current_duty = 0.0

    def stop_immediately(self):
        self.force_stop = True
        self.target = 0.0
        self.output_cmd = 0.0
        self.current_duty = 0.0
        self.reset_pid()

    def _on_cmd(self, msg: VescCommand):
        if msg.reset_zero:
            self.elec_angle_offset = self.total_elec_angle
            self.motor_angle_deg = 0.0
            self.angle_deg = 0.0
            self.reset_pid()
            return

        val = float(msg.target)
        if not math.isfinite(val):
            val = 0.0
        new_mode = (msg.mode or "").strip().lower()
        if new_mode != self.mode_override:
            self.reset_pid()
            self.mode_override = new_mode
        self.force_stop = False
        self.target = val

    def is_manually_active(self) -> bool:
        if self.force_stop:
            return False
        mode = self.mode_override if self.mode_override else self.control_mode
        if mode == "position_pid" and abs(self.angle_deg) > 0.5:
            return True
        return abs(self.target) > 0.0001 or abs(self.current_duty) > 0.0001

    def build_tx_frame(self, now_monotonic: float) -> Optional[Frame]:
        if self.vesc_id is None:
            return None

        if self.last_pid_time is None:
            dt = 0.01
        else:
            dt = max(0.0005, min(0.1, now_monotonic - self.last_pid_time))
        self.last_pid_time = now_monotonic

        if self.force_stop:
            self.current_duty = 0.0
            self.output_cmd = 0.0
            cmd_id = CAN_PACKET_SET_CURRENT
            raw_val = 0
        else:
            mode = self.mode_override if self.mode_override else self.control_mode
            target = self.target * self.direction

            if mode == "duty":
                self.vel_integral = 0.0
                self.pos_integral = 0.0
                d = max(-self.max_duty, min(self.max_duty, target))
                cmd_id = CAN_PACKET_SET_DUTY
                raw_val = int(round(d * 100000.0))
                self.output_cmd = d
            elif mode == "current":
                self.vel_integral = 0.0
                self.pos_integral = 0.0
                c = max(-self.max_current, min(self.max_current, target))
                cmd_id = CAN_PACKET_SET_CURRENT
                raw_val = int(round(c * 1000.0))
                self.output_cmd = c
            elif mode == "brake":
                self.vel_integral = 0.0
                self.pos_integral = 0.0
                b = max(0.0, min(self.max_current, abs(target)))
                cmd_id = CAN_PACKET_SET_CURRENT_BRAKE
                raw_val = int(round(b * 1000.0))
                self.output_cmd = b
            elif mode == "rpm":
                self.vel_integral = 0.0
                self.pos_integral = 0.0
                erpm = target * self.gear_ratio * float(self.pole_pairs)
                cmd_id = CAN_PACKET_SET_RPM
                raw_val = int(round(erpm))
                self.output_cmd = target
            elif mode == "speed_pid":
                self.pos_integral = 0.0
                err = target - self.output_rpm
                deriv = (err - self.vel_prev_error) / dt
                self.vel_prev_error = err
                if abs(self.vel_ki) > 1e-9:
                    max_i = self.max_duty / abs(self.vel_ki)
                    self.vel_integral = max(-max_i, min(max_i, self.vel_integral + err * dt))
                else:
                    self.vel_integral = 0.0
                d = self.vel_kp * err + self.vel_ki * self.vel_integral + self.vel_kd * deriv
                d = max(-self.max_duty, min(self.max_duty, d))
                cmd_id = CAN_PACKET_SET_DUTY
                raw_val = int(round(d * 100000.0))
                self.output_cmd = d
            elif mode == "position_pid":
                pos_err = target - self.angle_deg
                pos_deriv = (pos_err - self.pos_prev_error) / dt
                self.pos_prev_error = pos_err
                max_spd = max(1.0, abs(self.max_speed_rpm))
                if abs(self.pos_ki) > 1e-9:
                    max_pi = max_spd / abs(self.pos_ki)
                    self.pos_integral = max(-max_pi, min(max_pi, self.pos_integral + pos_err * dt))
                else:
                    self.pos_integral = 0.0
                target_rpm = self.pos_kp * pos_err + self.pos_ki * self.pos_integral + self.pos_kd * pos_deriv
                target_rpm = max(-max_spd, min(max_spd, target_rpm))

                vel_err = target_rpm - self.output_rpm
                vel_deriv = (vel_err - self.vel_prev_error) / dt
                self.vel_prev_error = vel_err
                if abs(self.vel_ki) > 1e-9:
                    max_i = self.max_duty / abs(self.vel_ki)
                    self.vel_integral = max(-max_i, min(max_i, self.vel_integral + vel_err * dt))
                else:
                    self.vel_integral = 0.0
                d = self.vel_kp * vel_err + self.vel_ki * self.vel_integral + self.vel_kd * vel_deriv
                d = max(-self.max_duty, min(self.max_duty, d))
                cmd_id = CAN_PACKET_SET_DUTY
                raw_val = int(round(d * 100000.0))
                self.output_cmd = d
            else:
                cmd_id = CAN_PACKET_SET_CURRENT
                raw_val = 0
                self.output_cmd = 0.0

        if not self.force_stop:
            if cmd_id == CAN_PACKET_SET_DUTY:
                if self.duty_ramp_rate > 0.0:
                    max_step = self.duty_ramp_rate * dt
                    delta = max(-max_step, min(max_step, self.output_cmd - self.current_duty))
                    ramped = self.current_duty + delta
                else:
                    ramped = self.output_cmd
                self.current_duty = ramped
                raw_val = int(round(ramped * 100000.0))
                self.output_cmd = ramped
            else:
                self.current_duty = 0.0

        frame = Frame()
        frame.id = ((cmd_id & 0xFF) << 8) | (self.vesc_id & 0xFF)
        frame.is_extended = True
        frame.is_rtr = False
        frame.is_error = False
        frame.dlc = 4
        payload = struct.pack(">i", int(raw_val))
        frame.data = [payload[0], payload[1], payload[2], payload[3], 0, 0, 0, 0]
        return frame

    def handle_can_rx(self, frame: Frame) -> bool:
        if self.vesc_id is None or not frame.is_extended:
            return False
        if (frame.id & 0xFF) != self.vesc_id:
            return False
        if not self.matches_rx_channel(frame):
            return False

        cmd_id = (frame.id >> 8) & 0xFF
        data = bytes(frame.data)
        updated = False

        if cmd_id == CAN_PACKET_STATUS_1 and len(data) >= 8:
            erpm, curr_x10, duty_x1000 = struct.unpack(">ihh", data[:8])
            self.erpm = int(erpm)
            self.motor_rpm = float(erpm) / float(self.pole_pairs)
            self.output_rpm = self.motor_rpm / self.gear_ratio
            self.current_a = float(curr_x10) / 10.0
            self.duty_percent = float(duty_x1000) / 10.0
            updated = True
        elif cmd_id == CAN_PACKET_STATUS_4 and len(data) >= 8:
            t_fet, t_mot, c_in, pid_pos = struct.unpack(">hhhh", data[:8])
            self.temp_fet = float(t_fet) / 10.0
            self.temp_motor = float(t_mot) / 10.0
            self.current_in_a = float(c_in) / 10.0
            angle_deg = float(pid_pos) / 50.0
            self.raw_angle_deg = angle_deg

            if self.prev_raw_angle is not None:
                diff = angle_deg - self.prev_raw_angle
                if diff > 180.0:
                    diff -= 360.0
                elif diff < -180.0:
                    diff += 360.0
                self.total_elec_angle += diff
            self.prev_raw_angle = angle_deg

            rel_elec = self.total_elec_angle - self.elec_angle_offset
            self.motor_angle_deg = rel_elec / float(self.pole_pairs)
            self.angle_deg = self.motor_angle_deg / self.gear_ratio
            updated = True
        elif cmd_id == CAN_PACKET_STATUS_5 and len(data) >= 6:
            tacho, vin_x10 = struct.unpack(">ih", data[:6])
            self.tacho = int(tacho)
            self.vin = float(vin_x10) / 10.0
            updated = True

        if not updated:
            return False

        if self.feedback_pub is not None:
            fb = VescFeedback()
            fb.erpm = int(self.erpm)
            fb.motor_rpm = float(self.motor_rpm)
            fb.output_rpm = float(self.output_rpm)
            fb.raw_angle_deg = float(self.raw_angle_deg)
            fb.motor_angle_deg = float(self.motor_angle_deg)
            fb.angle_deg = float(self.angle_deg)
            fb.current_a = float(self.current_a)
            fb.current_in_a = float(self.current_in_a)
            fb.duty_percent = float(self.duty_percent)
            fb.temp_fet = float(self.temp_fet)
            fb.temp_motor = float(self.temp_motor)
            fb.tacho = int(self.tacho)
            fb.vin = float(self.vin)
            fb.output_cmd = float(self.output_cmd)
            fb.target = float(self.target)
            fb.control_mode = self.mode_override if self.mode_override else self.control_mode
            self.feedback_pub.publish(fb)
        return True
