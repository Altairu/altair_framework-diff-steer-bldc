import math
import struct
import time
from typing import List
from can_msgs.msg import Frame
from std_msgs.msg import UInt8
from altair_interfaces.msg import MddCommand, MddFeedback
from altair_core.modules.base_module import BaseModulePlugin, register_module


class MddClient:
    """
    MDD (4ch モータドライバ) の制御・フィードバック取得用クライアントクラス
    """
    def __init__(self, node, name: str):
        self.node = node
        self.name = name
        self.latest_feedback = MddFeedback()

        self.cmd_pub = node.create_publisher(MddCommand, f"/altair/{name}/cmd", 10)
        self.reset_enc_pub = node.create_publisher(UInt8, f"/altair/{name}/reset_encoder", 10)
        self.feedback_sub = node.create_subscription(
            MddFeedback,
            f"/altair/{name}/feedback",
            self._feedback_callback,
            10,
            callback_group=node.callback_group,
        )

    def _feedback_callback(self, msg: MddFeedback):
        self.latest_feedback = msg

    def set_targets(self, targets):
        """
        4つのモータの目標値を設定します。
        targets: [m1, m2, m3, m4] (floatの配列。単位はモードに応じる: rps / deg / mm)
        """
        msg = MddCommand()
        padded = list(targets)[:4]
        while len(padded) < 4:
            padded.append(0.0)
        msg.targets = [float(t) for t in padded]
        self.cmd_pub.publish(msg)

    def stop(self):
        """全4chのモータ目標値を0にして即時停止します。"""
        self.set_targets([0.0, 0.0, 0.0, 0.0])

    def reset_encoders(self, mask: int = 0x0F):
        """指定ビットマスクのエンコーダをゼロリセットします (0x0Fで全4ch)。"""
        msg = UInt8()
        msg.data = int(mask) & 0xFF
        self.reset_enc_pub.publish(msg)

    def get_feedback(self) -> MddFeedback:
        """最新のフィードバックメッセージ (MddFeedback) を返します。"""
        return self.latest_feedback


@register_module("mdd")
class MddModulePlugin(BaseModulePlugin):
    """
    MDD (4ch DCモータドライバ) モジュールプラグイン
    """
    def __init__(self, manager_node, module_config: dict):
        super().__init__(manager_node, module_config)
        self.protocol = str(module_config.get("protocol", "bldc_pwm")).strip().lower()
        pwm_cfg = module_config.get("pwm", {})
        self.neutral_us = int(pwm_cfg.get("neutral_us", 1500))
        self.max_pwm_delta_us = max(0, min(500, int(pwm_cfg.get("max_pwm_delta_us", 300))))
        self.send_pwm2 = bool(pwm_cfg.get("send_pwm2", True))
        raw_signs = pwm_cfg.get("motor_signs", [1, 1, 1, 1])
        self.motor_signs = [
            -1.0 if float(raw_signs[i]) < 0 else 1.0
            for i in range(4)
        ] if len(raw_signs) >= 4 else [1.0, 1.0, 1.0, 1.0]

        self.targets = [0.0, 0.0, 0.0, 0.0]
        self.last_cmd_time = 0.0
        self.param_confirmed = False
        self.param_sent_at = 0.0
        self.feedback_cache = {
            "limit_switches": [False, False, False, False],
            "error_code": 0,
            "system_status": 0,
            "angles": [0.0, 0.0, 0.0, 0.0],
            "speeds": [0.0, 0.0, 0.0, 0.0],
        }
        self.feedback_pub = None

    def setup_ros_interfaces(self):
        cmd_topic = f"/altair/{self.name}/cmd"
        fb_topic = f"/altair/{self.name}/feedback"
        reset_topic = f"/altair/{self.name}/reset_encoder"

        self.create_module_subscription(MddCommand, cmd_topic, self._on_cmd)
        self.create_module_subscription(UInt8, reset_topic, self._on_reset_encoder)
        self.feedback_pub = self.create_module_publisher(MddFeedback, fb_topic)

        # ModuleManager 側の互換辞書にも参照を保持
        self.node.mdd_targets[self.name] = self.targets
        self.node.mdd_feedback_cache[self.name] = self.feedback_cache
        self.node.mdd_param_confirmed[self.name] = False
        self.node.mdd_param_sent_at[self.name] = 0.0

    def _on_cmd(self, msg: MddCommand):
        self.targets = [float(t) for t in msg.targets[:4]]
        while len(self.targets) < 4:
            self.targets.append(0.0)
        self.last_cmd_time = time.monotonic()
        self.node.mdd_targets[self.name] = self.targets

    def _on_reset_encoder(self, msg: UInt8):
        """エンコーダリセットコマンドを受信してCANフレームを送信する"""
        mask = int(msg.data) & 0xFF
        if mask == 0:
            mask = 0x0F
        self.node.can_tx_pub.publish(self.build_encoder_reset_frame(mask))

    def target_to_pulse_us(self, target: float, ch_idx: int) -> int:
        """目標値(正規化PWM -1.0..1.0 または直接us指定)を安全なPWMパルス幅[us]に変換する"""
        val = float(target)
        if not math.isfinite(val) or val == 0.0:
            return self.neutral_us

        min_us = max(1000, self.neutral_us - self.max_pwm_delta_us)
        max_us = min(2000, self.neutral_us + self.max_pwm_delta_us)
        sign = self.motor_signs[ch_idx] if 0 <= ch_idx < 4 else 1.0

        if -1.0 <= val <= 1.0:
            pulse = self.neutral_us + int(round(val * sign * self.max_pwm_delta_us))
        elif 900.0 <= val <= 2100.0:
            pulse = int(round(val))
        else:
            pulse = self.neutral_us + int(round(math.copysign(1.0, val) * sign * self.max_pwm_delta_us))

        return max(min_us, min(max_us, pulse))

    def build_encoder_reset_frame(self, mask: int = 0x0F) -> Frame:
        """エンコーダリセットコマンドフレーム (base_id + 0x10) を生成する"""
        frame = Frame()
        frame.header.stamp = self.node.get_clock().now().to_msg()
        frame.header.frame_id = self.can_channel
        frame.id = self.base_id + 0x10
        frame.dlc = 2
        frame.is_extended = False
        frame.is_rtr = False
        frame.data = [0x01, int(mask) & 0xFF, 0, 0, 0, 0, 0, 0]
        return frame

    def build_emergency_stop_frame(self) -> Frame:
        """緊急停止コマンドフレーム (base_id + 0x10) を生成する"""
        frame = Frame()
        frame.header.stamp = self.node.get_clock().now().to_msg()
        frame.header.frame_id = self.can_channel
        frame.id = self.base_id + 0x10
        frame.dlc = 2
        frame.is_extended = False
        frame.is_rtr = False
        frame.data = [0x02, 0x00, 0, 0, 0, 0, 0, 0]
        return frame

    def build_neutral_pwm_frames(self) -> List[Frame]:
        """全チャンネルニュートラル停止(1500us)のPWM指令フレームを生成する"""
        frames: List[Frame] = []
        now_msg = self.node.get_clock().now().to_msg()
        payload1 = struct.pack(
            "<HHHH", self.neutral_us, self.neutral_us, self.neutral_us, self.neutral_us
        )
        f1 = Frame()
        f1.header.stamp = now_msg
        f1.header.frame_id = self.can_channel
        f1.id = self.base_id + 0x20
        f1.dlc = 8
        f1.is_extended = False
        f1.is_rtr = False
        f1.data = list(payload1)
        frames.append(f1)

        if self.send_pwm2:
            payload2 = struct.pack("<HHHH", self.neutral_us, self.neutral_us, 0, 0)
            f2 = Frame()
            f2.header.stamp = now_msg
            f2.header.frame_id = self.can_channel
            f2.id = self.base_id + 0x21
            f2.dlc = 8
            f2.is_extended = False
            f2.is_rtr = False
            f2.data = list(payload2)
            frames.append(f2)

        return frames

    def set_targets_direct(self, targets: List[float]):
        """ModuleManager 内部 (cmd_vel 運動学変換など) から直接目標値を更新する"""
        self.targets = [float(t) for t in targets[:4]]
        while len(self.targets) < 4:
            self.targets.append(0.0)
        self.last_cmd_time = time.monotonic()
        self.node.mdd_targets[self.name] = self.targets

    def build_periodic_tx_frames(self, is_running: bool) -> List[Frame]:
        # 制御実行中(is_running == True)でないときは、不要なバス負荷と上書きを避けるため0x220を送信しない
        if not is_running:
            return []

        now_msg = self.node.get_clock().now().to_msg()
        if self.protocol == "bldc_pwm":
            pulses = [self.target_to_pulse_us(self.targets[i], i) for i in range(4)]
            payload1 = struct.pack("<HHHH", *pulses)
            f1 = Frame()
            f1.header.stamp = now_msg
            f1.header.frame_id = self.can_channel
            f1.id = self.base_id + 0x20
            f1.dlc = 8
            f1.is_extended = False
            f1.is_rtr = False
            f1.data = list(payload1)
            frames = [f1]

            if self.send_pwm2:
                payload2 = struct.pack("<HHHH", self.neutral_us, self.neutral_us, 0, 0)
                f2 = Frame()
                f2.header.stamp = now_msg
                f2.header.frame_id = self.can_channel
                f2.id = self.base_id + 0x21
                f2.dlc = 8
                f2.is_extended = False
                f2.is_rtr = False
                f2.data = list(payload2)
                frames.append(f2)
            return frames

        targets = self.targets
        try:
            targets_int = [max(-32768, min(32767, int(t * 10))) for t in targets]
            payload = struct.pack("<hhhh", *targets_int)
        except Exception as e:
            self.node.get_logger().error(f"MDD目標値の周期エンコード失敗 ({self.name}): {str(e)}")
            return []

        frame = Frame()
        frame.header.stamp = now_msg
        frame.header.frame_id = self.can_channel
        frame.id = self.base_id + 0x20
        frame.dlc = 8
        frame.is_extended = False
        frame.is_rtr = False
        frame.data = list(payload)
        return [frame]

    def handle_can_rx(self, frame: Frame) -> bool:
        if not self.matches_rx_channel(frame):
            return False
        can_id = frame.id
        # A. ステータス返信 (Base ID + 0x30)
        if can_id == (self.base_id + 0x30):
            if frame.dlc < 6:
                return True
            data = bytes(frame.data[:6])
            self.feedback_cache["limit_switches"] = [bool(b) for b in data[0:4]]
            self.feedback_cache["error_code"] = data[4]

            prev_status = self.feedback_cache.get("system_status", 0)
            raw_status = int(data[5])
            self.feedback_cache["system_status"] = raw_status

            if raw_status == 1:
                self.param_confirmed = True
                self.node.mdd_param_confirmed[self.name] = True
            else:
                sent_at = self.node.mdd_param_sent_at.get(self.name, 0.0)
                in_grace_period = (time.monotonic() - sent_at) < 1.5
                if not self.node.is_sending_params and not in_grace_period:
                    if self.node.mdd_param_confirmed.get(self.name, False) or (
                        prev_status == 1 and self.node.is_running
                    ):
                        self.param_confirmed = False
                        self.node.mdd_param_confirmed[self.name] = False
                        self.node.is_running = False
                        for p in self.node.module_plugins.values():
                            if isinstance(p, MddModulePlugin):
                                p.set_targets_direct([0.0, 0.0, 0.0, 0.0])
                        warn_msg = (
                            f"マイコン '{self.name}' ({hex(self.base_id)}) の待機状態へのリセットを検知したため、"
                            f"PC側の制御フラグを安全にリセットしました。"
                        )
                        self.node.get_logger().warning(warn_msg)
                        self.node.publish_ui_log(f"[SYSTEM] {warn_msg}")

            self._publish_feedback()
            return True

        # B. エンコーダ角度 (Base ID + 0x40)
        if can_id == (self.base_id + 0x40):
            if frame.dlc < 8:
                return True
            angles_raw = struct.unpack("<hhhh", bytes(frame.data[:8]))
            self.feedback_cache["angles"] = [float(a) / 10.0 for a in angles_raw]
            self._publish_feedback()
            return True

        # C. エンコーダ回転速度 (Base ID + 0x50)
        if can_id == (self.base_id + 0x50):
            if frame.dlc < 8:
                return True
            speeds_raw = struct.unpack("<hhhh", bytes(frame.data[:8]))
            self.feedback_cache["speeds"] = [float(s) / 100.0 for s in speeds_raw]
            self._publish_feedback()
            return True

        return False

    def _publish_feedback(self):
        if not self.feedback_pub:
            return
        msg = MddFeedback()
        msg.limit_switches = self.feedback_cache["limit_switches"]
        msg.error_code = self.feedback_cache["error_code"]
        msg.system_status = self.feedback_cache["system_status"]
        msg.angles = self.feedback_cache["angles"]
        msg.speeds = self.feedback_cache["speeds"]
        self.feedback_pub.publish(msg)

    @classmethod
    def create_behavior_client(cls, behavior_node, name: str, module_config: dict):
        return MddClient(behavior_node, name)
