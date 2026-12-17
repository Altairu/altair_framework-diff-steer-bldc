#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
3輪差動独立ステアリング用 ゲームパッド操縦 Behavior
"""

import os
import sys
import rclpy

sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "altair_core"))
from altair_core.base_behavior import AltairBehavior


class DiffSteerTeleopBehavior(AltairBehavior):
    def on_init(self):
        self.mdds = [self.get_module("STEER1"), self.get_module("STEER2"), self.get_module("STEER3")]
        self.deadzone = 0.12
        self.max_linear_m_s = 0.8
        self.max_omega_rad_s = 1.5
        self.slow_scale = 0.4
        self._prev_reset_btn = False
        self.get_logger().info("3輪差動独立ステアリング操縦Behaviorを初期化しました。")

    def _apply_deadzone(self, val: float) -> float:
        if abs(val) < self.deadzone:
            return 0.0
        return val

    def loop(self):
        # ボタン0押下で全MDDのエンコーダをリセット
        reset_btn = self.gamepad.get_button(0)
        if reset_btn and not self._prev_reset_btn:
            for mdd in self.mdds:
                mdd.reset_encoders(0x0F)
            self.get_logger().info("全MDDのエンコーダをリセットしました。")
        self._prev_reset_btn = reset_btn

        # ボタン4(L1)押下中は低速モード
        scale = self.slow_scale if self.gamepad.get_button(4) else 1.0

        # REP-103: 前進=+X, 左移動=+Y, 左旋回=+Z
        ax_y = -self._apply_deadzone(self.gamepad.get_axis(0))
        ax_x = -self._apply_deadzone(self.gamepad.get_axis(1))
        ax_w = -self._apply_deadzone(self.gamepad.get_axis(2))

        vx = ax_x * self.max_linear_m_s * scale
        vy = ax_y * self.max_linear_m_s * scale
        omega = ax_w * self.max_omega_rad_s * scale

        self.chassis.publish_cmd_vel(vx, vy, omega)


def main(args=None):
    rclpy.init(args=args)
    behavior = DiffSteerTeleopBehavior("diff_steer_teleop")
    behavior.run(rate_hz=50.0)


if __name__ == "__main__":
    main()
