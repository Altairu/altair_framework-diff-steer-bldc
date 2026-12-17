import math
import os
import struct
import sys
import unittest

sys.path.insert(
    0,
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..")),
)
from altair_core.diff_steer_kinematics import DiffSteer3Kinematics, wrap_angle_deg


class TestCanProtocolBytes(unittest.TestCase):
    """CAN_PROTOCOL.md のバイト列仕様を検証するテスト"""

    def test_pwm_byte_examples(self):
        # 1500 us -> DC 05
        self.assertEqual(struct.pack("<HHHH", 1500, 1500, 1500, 1500), b"\xdc\x05" * 4)
        # M1=1700 us (A4 06), M2=1300 us (14 05), M3/M4=1500 us
        self.assertEqual(
            struct.pack("<HHHH", 1700, 1300, 1500, 1500),
            b"\xa4\x06\x14\x05\xdc\x05\xdc\x05",
        )
        # M5/M6 ニュートラル 8バイト固定
        self.assertEqual(
            struct.pack("<HHHH", 1500, 1500, 0, 0),
            b"\xdc\x05\xdc\x05\x00\x00\x00\x00",
        )

    def test_command_bytes(self):
        self.assertEqual(bytes([0x01, 0x0F]), b"\x01\x0f")
        self.assertEqual(bytes([0x02, 0x00]), b"\x02\x00")

    def test_encoder_decode(self):
        deg_raw = struct.pack("<hhhh", 1234, -450, 1800, 0)
        angles = [v / 10.0 for v in struct.unpack("<hhhh", deg_raw)]
        self.assertAlmostEqual(angles[0], 123.4)
        self.assertAlmostEqual(angles[1], -45.0)
        self.assertAlmostEqual(angles[2], 180.0)

        rps_raw = struct.pack("<hhhh", 150, -325, 0, 0)
        speeds = [v / 100.0 for v in struct.unpack("<hhhh", rps_raw)]
        self.assertAlmostEqual(speeds[0], 1.50)
        self.assertAlmostEqual(speeds[1], -3.25)


class TestDiffSteer3Kinematics(unittest.TestCase):
    """3輪差動独立ステアリング運動学のテスト"""

    def setUp(self):
        self.cfg = {
            "chassis": {
                "type": "3_DIFF_STEER",
                "coord_frame": "ros",
                "wheel_diameter_mm": 105.0,
                "turning_diameter_mm": 438.5,
                "steer_gear_ratio": 429.0 / 28.0,
                "drive_gear_ratio": 585.0 / 56.0,
                "steer_kp": 0.01,
                "steer_deadband_deg": 2.0,
                "max_steer_cmd": 0.4,
                "drive_kv": 0.5,
                "max_drive_cmd": 0.6,
                "speed_deadband_m_s": 0.01,
                "cosine_scaling": True,
                "optimize_steer_angle": True,
            }
        }
        self.kin = DiffSteer3Kinematics(self.cfg)

    def test_stop_zero_output(self):
        pwms = self.kin.compute_unit_pwms(0.0, 0.0, 0.0, {"STEER1": 0.0, "STEER2": 0.0, "STEER3": 0.0})
        for name in ("STEER1", "STEER2", "STEER3"):
            self.assertEqual(pwms[name], [0.0, 0.0, 0.0, 0.0])

    def test_forward_x_drive(self):
        # 全輪が0度を向いている状態で前進指令(+X)
        pwms = self.kin.compute_unit_pwms(0.5, 0.0, 0.0, {"STEER1": 0.0, "STEER2": 0.0, "STEER3": 0.0})
        for name in ("STEER1", "STEER2", "STEER3"):
            u1, u2, _, _ = pwms[name]
            # ステア誤差0なので u1 == -u2 (純粋駆動)
            self.assertAlmostEqual(u1, 0.25, places=5)
            self.assertAlmostEqual(u2, -0.25, places=5)

    def test_optimize_steer_angle_flip(self):
        # ステア角が180度(真後ろ)を向いているとき、最短角反転でステアは動かさず逆転駆動する
        pwms = self.kin.compute_unit_pwms(0.5, 0.0, 0.0, {"STEER1": 180.0, "STEER2": -180.0, "STEER3": 180.0})
        u1, u2, _, _ = pwms["STEER1"]
        self.assertAlmostEqual(u1, -0.25, places=5)
        self.assertAlmostEqual(u2, 0.25, places=5)

    def test_saturation_normalization(self):
        # 大きな指令でも [-1.0, 1.0] に収まること
        pwms = self.kin.compute_unit_pwms(5.0, 5.0, 5.0, {"STEER1": 90.0, "STEER2": 90.0, "STEER3": 90.0})
        for name in ("STEER1", "STEER2", "STEER3"):
            self.assertLessEqual(abs(pwms[name][0]), 1.0 + 1e-9)
            self.assertLessEqual(abs(pwms[name][1]), 1.0 + 1e-9)

    def test_forward_kinematics_forward_motion(self):
        # 車輪1回転/秒 = 0.105 * pi m/s。モーター1は +drive_gear_ratio, モーター2は -drive_gear_ratio
        g = self.cfg["chassis"]["drive_gear_ratio"]
        fbs = {
            "STEER1": ([0.0, 0.0, 0.0, 0.0], [g, -g, 0.0, 0.0]),
            "STEER2": ([0.0, 0.0, 0.0, 0.0], [g, -g, 0.0, 0.0]),
            "STEER3": ([0.0, 0.0, 0.0, 0.0], [g, -g, 0.0, 0.0]),
        }
        vx, vy, omega = self.kin.compute_forward_from_units(fbs)
        self.assertAlmostEqual(vx, math.pi * 0.105, places=4)
        self.assertAlmostEqual(vy, 0.0, places=4)
        self.assertAlmostEqual(omega, 0.0, places=4)

    def test_wrap_angle(self):
        self.assertAlmostEqual(wrap_angle_deg(190.0), -170.0)
        self.assertAlmostEqual(wrap_angle_deg(-190.0), 170.0)


if __name__ == "__main__":
    unittest.main()
