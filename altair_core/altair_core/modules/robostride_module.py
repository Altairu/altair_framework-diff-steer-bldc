import math
import struct
from typing import Dict, Optional, Tuple
from can_msgs.msg import Frame
from altair_interfaces.msg import RobStrideCommand, RobStrideFeedback
from altair_core.modules.base_module import BaseModulePlugin, register_module

# RobStride 型番ごとの上限値 (速度[rad/s], トルク[Nm], 電流[A])
ROBOSTRIDE_LIMITS: Dict[str, Tuple[float, float, float]] = {
    "rs00": (33.0, 14.0, 16.0),
    "rs01": (44.0, 17.0, 23.0),
    "rs02": (44.0, 17.0, 23.0),
    "rs03": (20.0, 60.0, 43.0),
    "rs04": (15.0, 120.0, 90.0),
    "rs05": (50.0, 5.5, 11.0),
    "rs06": (50.0, 36.0, 50.0),
}

# run_mode パラメータ値 (index 0x7005)
RUN_MODE_MAP: Dict[str, int] = {
    "mit": 0,
    "pp": 1,
    "speed": 2,
    "current": 3,
    "position": 5,  # CSP 位置制御
    "csp": 5,
}

# パラメータインデックス定義
IDX_RUN_MODE = 0x7005
IDX_IQ_REF = 0x7006
IDX_SPD_REF = 0x700A
IDX_LIMIT_TORQUE = 0x700B
IDX_LOC_REF = 0x7016
IDX_LIMIT_SPD = 0x7017
IDX_LIMIT_CUR = 0x7018

DEFAULT_HOST_ID = 0xFD
POS_MIN_RAD = -4.0 * math.pi
POS_MAX_RAD = 4.0 * math.pi
KP_MIN, KP_MAX = 0.0, 500.0
KD_MIN, KD_MAX = 0.0, 5.0


def parse_robostride_motor_id(base_id_raw) -> Optional[int]:
    """
    RobStride のモーターID (1〜127) をパースする。
    "1"〜"127" の10進指定と "0x01"〜"0x7F" の16進指定の双方に対応する。
    """
    raw = str(base_id_raw or "").strip()
    if not raw:
        return None
    try:
        if raw.lower().startswith("0x"):
            val = int(raw, 16)
        else:
            val = int(raw, 10)
        if 1 <= val <= 127:
            return val
    except ValueError:
        return None
    return None


def _float_to_uint16(val: float, v_min: float, v_max: float) -> int:
    clamped = max(v_min, min(v_max, float(val)))
    return int(round((clamped - v_min) * 65535.0 / (v_max - v_min)))


def _uint16_to_float(val_u16: int, v_min: float, v_max: float) -> float:
    return v_min + (float(val_u16) / 65535.0) * (v_max - v_min)


def get_model_limits(model: str) -> Tuple[float, float, float]:
    """型番に応じた (速度上限[rad/s], トルク上限[Nm], 電流上限[A]) を返す"""
    return ROBOSTRIDE_LIMITS.get(str(model or "rs01").lower(), ROBOSTRIDE_LIMITS["rs01"])


def encode_mit_frame(
    motor_id: int,
    model: str,
    pos_rad: float,
    vel_rad_s: float,
    kp: float,
    kd: float,
    torque_nm: float,
) -> Tuple[int, bytes]:
    """種別1: MIT 運動制御フレームを生成する"""
    v_max, t_max, _ = get_model_limits(model)
    pos_u16 = _float_to_uint16(pos_rad, POS_MIN_RAD, POS_MAX_RAD)
    vel_u16 = _float_to_uint16(vel_rad_s, -v_max, v_max)
    kp_u16 = _float_to_uint16(kp, KP_MIN, KP_MAX)
    kd_u16 = _float_to_uint16(kd, KD_MIN, KD_MAX)
    torque_u16 = _float_to_uint16(torque_nm, -t_max, t_max)

    can_id = (1 << 24) | ((torque_u16 & 0xFFFF) << 8) | (motor_id & 0xFF)
    data = struct.pack(">HHHH", pos_u16, vel_u16, kp_u16, kd_u16)
    return can_id, data


def encode_enable_frame(motor_id: int, host_id: int = DEFAULT_HOST_ID) -> Tuple[int, bytes]:
    """種別3: 有効化フレームを生成する"""
    can_id = (3 << 24) | ((host_id & 0xFFFF) << 8) | (motor_id & 0xFF)
    return can_id, b"\x00" * 8


def encode_stop_frame(
    motor_id: int, host_id: int = DEFAULT_HOST_ID, clear_fault: bool = False
) -> Tuple[int, bytes]:
    """種別4: 停止フレームを生成する (clear_fault=True で故障クリア)"""
    can_id = (4 << 24) | ((host_id & 0xFFFF) << 8) | (motor_id & 0xFF)
    data = bytes([1 if clear_fault else 0]) + b"\x00" * 7
    return can_id, data


def encode_zero_frame(motor_id: int, host_id: int = DEFAULT_HOST_ID) -> Tuple[int, bytes]:
    """種別6: ゼロ点設定フレームを生成する"""
    can_id = (6 << 24) | ((host_id & 0xFFFF) << 8) | (motor_id & 0xFF)
    data = bytes([1]) + b"\x00" * 7
    return can_id, data


def encode_param_write_u8(
    motor_id: int, index: int, value: int, host_id: int = DEFAULT_HOST_ID
) -> Tuple[int, bytes]:
    """種別18: u8 パラメータ書き込みフレームを生成する"""
    can_id = (18 << 24) | ((host_id & 0xFFFF) << 8) | (motor_id & 0xFF)
    data = struct.pack("<HBB B 3x", index & 0xFFFF, 0, 0, value & 0xFF)
    return can_id, data


def encode_param_write_f32(
    motor_id: int, index: int, value: float, host_id: int = DEFAULT_HOST_ID
) -> Tuple[int, bytes]:
    """種別18: float32 パラメータ書き込みフレームを生成する"""
    can_id = (18 << 24) | ((host_id & 0xFFFF) << 8) | (motor_id & 0xFF)
    data = struct.pack("<HBBf", index & 0xFFFF, 0, 0, float(value))
    return can_id, data


def decode_feedback_frame(can_id: int, data: bytes, model: str) -> Optional[dict]:
    """
    種別2: フィードバックフレームをデコードする。
    返り値は motor_id, fault, mode_state, position_rad, position_deg,
    velocity_rad_s, torque_nm, temperature を含む dict。
    """
    comm_type = (can_id >> 24) & 0x1F
    if comm_type != 2 or len(data) < 8:
        return None
    motor_id = (can_id >> 8) & 0xFF
    fault = (can_id >> 16) & 0x3F
    mode_state = (can_id >> 22) & 0x03

    pos_u16, vel_u16, torque_u16, temp_u16 = struct.unpack(">HHHH", data[:8])
    v_max, t_max, _ = get_model_limits(model)
    pos_rad = _uint16_to_float(pos_u16, POS_MIN_RAD, POS_MAX_RAD)
    vel_rad_s = _uint16_to_float(vel_u16, -v_max, v_max)
    torque_nm = _uint16_to_float(torque_u16, -t_max, t_max)
    temperature = float(temp_u16) / 10.0

    return {
        "motor_id": motor_id,
        "fault": fault,
        "mode_state": mode_state,
        "position_rad": pos_rad,
        "position_deg": math.degrees(pos_rad),
        "velocity_rad_s": vel_rad_s,
        "torque_nm": torque_nm,
        "temperature": temperature,
    }


class RobStrideClient:
    """
    RobStride モーター (RS00〜RS06) 制御用クライアントクラス
    """

    def __init__(self, node, name: str):
        self.node = node
        self.name = name
        self.latest_feedback = RobStrideFeedback()
        self.cmd_pub = node.create_publisher(RobStrideCommand, f"/altair/{name}/cmd", 10)
        self.feedback_sub = node.create_subscription(
            RobStrideFeedback,
            f"/altair/{name}/feedback",
            self._feedback_callback,
            10,
            callback_group=node.callback_group,
        )

    def _feedback_callback(self, msg: RobStrideFeedback):
        self.latest_feedback = msg

    def set_target(
        self,
        target: float,
        mode: Optional[str] = None,
        kp: float = 0.0,
        kd: float = 0.0,
        torque_ff: float = 0.0,
    ):
        """目標値を設定する (mode 省略時はモジュール設定の制御モードを使用)"""
        val = float(target)
        if not math.isfinite(val):
            val = 0.0
        msg = RobStrideCommand()
        msg.target = val
        msg.mode = str(mode) if mode else ""
        msg.kp = float(kp)
        msg.kd = float(kd)
        msg.torque_ff = float(torque_ff)
        msg.reset_zero = False
        msg.enable = True
        self.cmd_pub.publish(msg)

    def set_mit(self, deg: float, kp: float = 20.0, kd: float = 1.0, torque_ff: float = 0.0):
        """MIT モードで目標角度 [deg]・ゲイン・フィードフォワードトルクを設定する"""
        self.set_target(deg, mode="mit", kp=kp, kd=kd, torque_ff=torque_ff)

    def set_speed(self, rpm: float):
        """速度モードの目標回転数 [rpm] を設定する"""
        self.set_target(rpm, mode="speed")

    def set_position(self, deg: float):
        """位置モード (CSP) の目標角度 [deg] を設定する"""
        self.set_target(deg, mode="position")

    def set_current(self, current_a: float):
        """電流モードの目標電流 [A] を設定する"""
        self.set_target(current_a, mode="current")

    def reset_zero(self):
        """現在位置を 0 rad (ゼロ点) に設定する"""
        msg = RobStrideCommand()
        msg.target = 0.0
        msg.mode = ""
        msg.reset_zero = True
        msg.enable = True
        self.cmd_pub.publish(msg)

    def enable(self):
        """モーターを有効化する"""
        msg = RobStrideCommand()
        msg.target = 0.0
        msg.mode = ""
        msg.reset_zero = False
        msg.enable = True
        self.cmd_pub.publish(msg)

    def stop(self):
        """出力をゼロにして停止する"""
        msg = RobStrideCommand()
        msg.target = 0.0
        msg.mode = "current"
        msg.reset_zero = False
        msg.enable = False
        self.cmd_pub.publish(msg)

    def get_feedback(self) -> RobStrideFeedback:
        """最新のフィードバックメッセージ (RobStrideFeedback) を返す"""
        return self.latest_feedback


@register_module("robostride")
class RobStrideModulePlugin(BaseModulePlugin):
    """
    RobStride モーター (RS00〜RS06) モジュールプラグイン
    """

    def __init__(self, manager_node, module_config: dict):
        super().__init__(manager_node, module_config)
        rs_cfg = module_config.get("robostride") or {}
        self.motor_model = str(rs_cfg.get("motor_model", "rs01")).lower()
        if self.motor_model not in ROBOSTRIDE_LIMITS:
            self.motor_model = "rs01"
        self.control_mode = str(rs_cfg.get("control_mode", "speed")).lower()
        if self.control_mode not in ("mit", "position", "speed", "current"):
            self.control_mode = "speed"

        self.motor_id = parse_robostride_motor_id(module_config.get("base_id", "1"))
        self.host_id = DEFAULT_HOST_ID

        self.target = 0.0
        self.mode_override = ""
        self.kp = 20.0
        self.kd = 1.0
        self.torque_ff = 0.0
        self.force_stop = False
        self.enabled = False
        self.active_run_mode: Optional[int] = None

        # 最新フィードバック値
        self.position_rad = 0.0
        self.position_deg = 0.0
        self.velocity_rad_s = 0.0
        self.torque_nm = 0.0
        self.temperature = 0.0
        self.fault = 0
        self.mode_state = 0
        self.online = False

        self.feedback_pub = None

    def setup_ros_interfaces(self):
        cmd_topic = f"/altair/{self.name}/cmd"
        fb_topic = f"/altair/{self.name}/feedback"
        self.create_module_subscription(RobStrideCommand, cmd_topic, self._on_cmd)
        self.feedback_pub = self.create_module_publisher(RobStrideFeedback, fb_topic)

    def _publish_can(self, can_id: int, data: bytes):
        if self.motor_id is None:
            return
        frame = Frame()
        frame.header.stamp = self.manager_node.get_clock().now().to_msg()
        frame.header.frame_id = self.can_channel
        frame.id = can_id
        frame.is_extended = True
        frame.is_rtr = False
        frame.is_error = False
        frame.dlc = len(data)
        padded = list(data[:8]) + [0] * max(0, 8 - len(data))
        frame.data = padded
        self.manager_node.can_tx_pub.publish(frame)

    def _ensure_initialized(self, desired_mode: str):
        if self.motor_id is None:
            return
        run_mode_val = RUN_MODE_MAP.get(desired_mode, RUN_MODE_MAP["speed"])
        if not self.enabled or self.active_run_mode != run_mode_val:
            # 起動時は run_mode と上限値を書き込み、有効化 (種別3) を送る
            v_max, _, i_max = get_model_limits(self.motor_model)
            cid, data = encode_param_write_u8(self.motor_id, IDX_RUN_MODE, run_mode_val, self.host_id)
            self._publish_can(cid, data)
            cid_spd, data_spd = encode_param_write_f32(self.motor_id, IDX_LIMIT_SPD, v_max, self.host_id)
            self._publish_can(cid_spd, data_spd)
            cid_cur, data_cur = encode_param_write_f32(self.motor_id, IDX_LIMIT_CUR, i_max, self.host_id)
            self._publish_can(cid_cur, data_cur)
            cid_en, data_en = encode_enable_frame(self.motor_id, self.host_id)
            self._publish_can(cid_en, data_en)
            self.active_run_mode = run_mode_val
            self.enabled = True

    def stop_immediately(self):
        self.force_stop = True
        self.target = 0.0
        if self.motor_id is not None:
            # 停止は current 0 を送ったあとに種別4 を送る
            cid_iq, data_iq = encode_param_write_f32(self.motor_id, IDX_IQ_REF, 0.0, self.host_id)
            self._publish_can(cid_iq, data_iq)
            cid_stop, data_stop = encode_stop_frame(self.motor_id, self.host_id, clear_fault=False)
            self._publish_can(cid_stop, data_stop)
        self.enabled = False

    def _on_cmd(self, msg: RobStrideCommand):
        if self.motor_id is None:
            return
        if msg.reset_zero:
            cid, data = encode_zero_frame(self.motor_id, self.host_id)
            self._publish_can(cid, data)
            return
        if not msg.enable:
            self.stop_immediately()
            return

        val = float(msg.target)
        if not math.isfinite(val):
            val = 0.0
        new_mode = (msg.mode or "").strip().lower()
        if new_mode:
            self.mode_override = new_mode
        self.kp = float(msg.kp) if math.isfinite(msg.kp) else 0.0
        self.kd = float(msg.kd) if math.isfinite(msg.kd) else 0.0
        self.torque_ff = float(msg.torque_ff) if math.isfinite(msg.torque_ff) else 0.0
        self.force_stop = False
        self.target = val

        mode = self.mode_override if self.mode_override else self.control_mode
        self.send_control_command(mode)

    def send_control_command(self, mode: Optional[str] = None):
        """現在の目標値とモードに従って CAN フレームを送信する"""
        if self.motor_id is None or self.force_stop:
            return
        active_mode = (mode or self.mode_override or self.control_mode).lower()
        self._ensure_initialized(active_mode)

        if active_mode == "mit":
            pos_rad = math.radians(self.target)
            cid, data = encode_mit_frame(
                self.motor_id, self.motor_model, pos_rad, 0.0, self.kp, self.kd, self.torque_ff
            )
            self._publish_can(cid, data)
        elif active_mode == "position":
            pos_rad = math.radians(self.target)
            cid, data = encode_param_write_f32(self.motor_id, IDX_LOC_REF, pos_rad, self.host_id)
            self._publish_can(cid, data)
        elif active_mode == "speed":
            # rpm -> rad/s
            vel_rad_s = self.target * (2.0 * math.pi / 60.0)
            cid, data = encode_param_write_f32(self.motor_id, IDX_SPD_REF, vel_rad_s, self.host_id)
            self._publish_can(cid, data)
        elif active_mode == "current":
            cid, data = encode_param_write_f32(self.motor_id, IDX_IQ_REF, self.target, self.host_id)
            self._publish_can(cid, data)

    def handle_can_rx(self, frame: Frame) -> bool:
        if self.motor_id is None or not frame.is_extended:
            return False
        if not self.matches_rx_channel(frame):
            return False
        comm_type = (frame.id >> 24) & 0x1F
        rx_motor_id = (frame.id >> 8) & 0xFF
        if comm_type != 2 or rx_motor_id != self.motor_id:
            return False

        decoded = decode_feedback_frame(frame.id, bytes(frame.data), self.motor_model)
        if decoded is None:
            return False

        self.position_rad = decoded["position_rad"]
        self.position_deg = decoded["position_deg"]
        self.velocity_rad_s = decoded["velocity_rad_s"]
        self.torque_nm = decoded["torque_nm"]
        self.temperature = decoded["temperature"]
        self.fault = decoded["fault"]
        self.mode_state = decoded["mode_state"]
        self.online = True

        if self.feedback_pub is not None:
            fb_msg = RobStrideFeedback()
            fb_msg.position_rad = float(self.position_rad)
            fb_msg.position_deg = float(self.position_deg)
            fb_msg.velocity_rad_s = float(self.velocity_rad_s)
            fb_msg.torque_nm = float(self.torque_nm)
            fb_msg.temperature = float(self.temperature)
            fb_msg.fault = int(self.fault)
            fb_msg.mode_state = int(self.mode_state)
            fb_msg.online = True
            self.feedback_pub.publish(fb_msg)

        return True

    @classmethod
    def create_behavior_client(cls, behavior_node, name: str, module_config: dict):
        _ = module_config
        return RobStrideClient(behavior_node, name)
