from dataclasses import dataclass
import math
from typing import Dict, List, Tuple


def wrap_angle_deg(angle_deg: float) -> float:
    """角度を [-180, 180) 度の範囲に正規化する"""
    return (float(angle_deg) + 180.0) % 360.0 - 180.0


def clamp(val: float, min_val: float, max_val: float) -> float:
    """値を [min_val, max_val] に制限する"""
    return max(min_val, min(max_val, val))


@dataclass
class DiffSteerUnitConfig:
    """差動独立ステアリング1ユニット分の設定"""
    module: str
    position_deg: float
    steer_offset_deg: float = 0.0
    steer_encoder_index: int = 2
    steer_encoder_sign: float = 1.0
    m1_sign: float = 1.0
    m2_sign: float = 1.0
    steer_mix_sign: float = 1.0
    drive_mix_sign: float = 1.0


class DiffSteer3Kinematics:
    """
    3輪差動独立ステアリング用の逆運動学・順運動学・PWM差動ミキシング計算クラス。
    座標系は ROS REP-103 (前方=+X, 左=+Y, 左旋回=+Z) を基準とする。
    """

    def __init__(self, full_config: dict):
        self.full_config = full_config
        chassis_cfg = full_config.get("chassis", {})

        self.chassis_type: str = str(chassis_cfg.get("type", "3_DIFF_STEER"))
        self.coord_frame: str = str(chassis_cfg.get("coord_frame", "ros")).lower()
        self.wheel_diameter_mm: float = float(chassis_cfg.get("wheel_diameter_mm", 105.0))
        self.turning_diameter_mm: float = float(chassis_cfg.get("turning_diameter_mm", 438.5))
        self.turning_radius_m: float = self.turning_diameter_mm / 2000.0

        # 歯数から再計算したギヤ比を既定値とする
        self.steer_gear_ratio: float = float(chassis_cfg.get("steer_gear_ratio", 429.0 / 28.0))
        self.drive_gear_ratio: float = float(chassis_cfg.get("drive_gear_ratio", 585.0 / 56.0))

        # PWM制御・ステアP追従パラメータ
        self.steer_kp: float = float(chassis_cfg.get("steer_kp", 0.008))
        self.steer_deadband_deg: float = float(chassis_cfg.get("steer_deadband_deg", 2.0))
        self.max_steer_cmd: float = float(chassis_cfg.get("max_steer_cmd", 0.40))
        self.drive_kv: float = float(chassis_cfg.get("drive_kv", 0.50))
        self.max_drive_cmd: float = float(chassis_cfg.get("max_drive_cmd", 0.60))
        self.speed_deadband_m_s: float = float(chassis_cfg.get("speed_deadband_m_s", 0.01))
        self.cosine_scaling: bool = bool(chassis_cfg.get("cosine_scaling", True))
        self.optimize_steer_angle: bool = bool(chassis_cfg.get("optimize_steer_angle", True))

        default_units = [
            {"module": "STEER1", "position_deg": 0.0},
            {"module": "STEER2", "position_deg": -120.0},
            {"module": "STEER3", "position_deg": 120.0},
        ]
        raw_units = chassis_cfg.get("units", default_units)
        self.units: List[DiffSteerUnitConfig] = []
        for item in raw_units:
            self.units.append(
                DiffSteerUnitConfig(
                    module=str(item["module"]),
                    position_deg=float(item.get("position_deg", 0.0)),
                    steer_offset_deg=float(item.get("steer_offset_deg", 0.0)),
                    steer_encoder_index=int(item.get("steer_encoder_index", 2)),
                    steer_encoder_sign=float(item.get("steer_encoder_sign", 1.0)),
                    m1_sign=float(item.get("m1_sign", 1.0)),
                    m2_sign=float(item.get("m2_sign", 1.0)),
                    steer_mix_sign=float(item.get("steer_mix_sign", 1.0)),
                    drive_mix_sign=float(item.get("drive_mix_sign", 1.0)),
                )
            )

    def get_unit_module_names(self) -> List[str]:
        """対象となるMDDモジュール名のリストを返す"""
        return [u.module for u in self.units]

    def compute_unit_pwms(
        self,
        linear_x_m_s: float,
        linear_y_m_s: float,
        angular_z_rad_s: float,
        current_steer_deg_by_module: Dict[str, float],
    ) -> Dict[str, List[float]]:
        """
        機体速度指令と各ユニットの現在ステア角[deg]から、
        各MDDの正規化PWM指令 [u1, u2, 0.0, 0.0] を算出する。
        """
        if self.coord_frame == "altair":
            vx_ros = float(linear_y_m_s)
            vy_ros = -float(linear_x_m_s)
        else:
            vx_ros = float(linear_x_m_s)
            vy_ros = float(linear_y_m_s)
        omega = float(angular_z_rad_s)

        results: Dict[str, List[float]] = {}
        for unit in self.units:
            phi = math.radians(unit.position_deg)
            x_i = self.turning_radius_m * math.cos(phi)
            y_i = self.turning_radius_m * math.sin(phi)

            v_xi = vx_ros - omega * y_i
            v_yi = vy_ros + omega * x_i
            speed_i = math.hypot(v_xi, v_yi)

            if speed_i < self.speed_deadband_m_s:
                results[unit.module] = [0.0, 0.0, 0.0, 0.0]
                continue

            target_deg = math.degrees(math.atan2(v_yi, v_xi))
            raw_enc_deg = float(current_steer_deg_by_module.get(unit.module, 0.0))
            cur_deg = wrap_angle_deg(raw_enc_deg * unit.steer_encoder_sign + unit.steer_offset_deg)
            err_deg = wrap_angle_deg(target_deg - cur_deg)

            drive_dir = 1.0
            if self.optimize_steer_angle and abs(err_deg) > 90.0:
                err_deg = wrap_angle_deg(err_deg + 180.0)
                drive_dir = -1.0

            if abs(err_deg) < self.steer_deadband_deg:
                steer_cmd = 0.0
            else:
                steer_cmd = clamp(self.steer_kp * err_deg, -self.max_steer_cmd, self.max_steer_cmd)

            cos_scale = max(0.0, math.cos(math.radians(err_deg))) if self.cosine_scaling else 1.0
            drive_cmd = clamp(
                self.drive_kv * speed_i * drive_dir * cos_scale,
                -self.max_drive_cmd,
                self.max_drive_cmd,
            )

            u1 = (unit.steer_mix_sign * steer_cmd + unit.drive_mix_sign * drive_cmd) * unit.m1_sign
            u2 = (unit.steer_mix_sign * steer_cmd - unit.drive_mix_sign * drive_cmd) * unit.m2_sign

            peak = max(abs(u1), abs(u2))
            if peak > 1.0:
                u1 /= peak
                u2 /= peak

            results[unit.module] = [u1, u2, 0.0, 0.0]

        return results

    def compute_forward_from_units(
        self, unit_feedbacks: Dict[str, Tuple[List[float], List[float]]]
    ) -> Tuple[float, float, float]:
        """
        各ユニットの (angles_deg, speeds_rps) から順運動学で機体速度を算出する。
        戻り値: (linear_x_m_s, linear_y_m_s, angular_z_rad_s)
        """
        if not self.units:
            return 0.0, 0.0, 0.0

        wheel_circ_m = math.pi * (self.wheel_diameter_mm / 1000.0)
        sum_vx = 0.0
        sum_vy = 0.0
        sum_omega = 0.0
        r_sq = self.turning_radius_m * self.turning_radius_m

        for unit in self.units:
            angles, speeds = unit_feedbacks.get(unit.module, ([0.0, 0.0, 0.0, 0.0], [0.0, 0.0, 0.0, 0.0]))
            enc_idx = unit.steer_encoder_index
            raw_deg = angles[enc_idx] if 0 <= enc_idx < len(angles) else 0.0
            theta_rad = math.radians(
                wrap_angle_deg(raw_deg * unit.steer_encoder_sign + unit.steer_offset_deg)
            )

            rps1 = speeds[0] if len(speeds) > 0 else 0.0
            rps2 = speeds[1] if len(speeds) > 1 else 0.0
            wheel_rps = ((rps1 * unit.m1_sign - rps2 * unit.m2_sign) / 2.0) / self.drive_gear_ratio
            v_i = wheel_rps * wheel_circ_m * unit.drive_mix_sign

            v_xi = v_i * math.cos(theta_rad)
            v_yi = v_i * math.sin(theta_rad)

            sum_vx += v_xi
            sum_vy += v_yi

            if r_sq > 1e-9:
                phi = math.radians(unit.position_deg)
                x_i = self.turning_radius_m * math.cos(phi)
                y_i = self.turning_radius_m * math.sin(phi)
                sum_omega += (x_i * v_yi - y_i * v_xi) / r_sq

        n = float(len(self.units))
        return sum_vx / n, sum_vy / n, sum_omega / n
