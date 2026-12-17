#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
3輪差動独立ステアリング 実機初動・極性確認用 Behavior
安全な低出力PWMで MDD1 -> MDD2 -> MDD3 の順に M1単体 / M2単体 / 同相 / 逆相 を確認します。
"""

import os
import sys
import rclpy

sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "altair_core"))
from altair_core.base_behavior import AltairBehavior


class DiffSteerUnitTestBehavior(AltairBehavior):
    def on_init(self):
        self.unit_names = ["STEER1", "STEER2", "STEER3"]
        self.mdds = [self.get_module(n) for n in self.unit_names]
        self.test_pwm = 0.15
        self.step_sec = 1.0
        self.unit_idx = 0
        self.phase = 0  # 0:M1単体, 1:M2単体, 2:同相(ステア), 3:逆相(駆動), 4:停止待機
        self.set_state("TEST")
        for mdd in self.mdds:
            mdd.reset_encoders(0x0F)
        self.get_logger().info("極性確認テストを開始します。機体を浮かせて実行してください。")

    def loop(self):
        if self.state == "DONE":
            return

        if self.elapsed_in_state() >= self.step_sec:
            fb = self.mdds[self.unit_idx].get_feedback()
            self.get_logger().info(
                f"[{self.unit_names[self.unit_idx]} phase={self.phase}] "
                f"angles={[round(a, 1) for a in fb.angles[:3]]}, "
                f"speeds={[round(s, 2) for s in fb.speeds[:3]]}"
            )
            self.mdds[self.unit_idx].stop()
            self.phase += 1
            if self.phase > 4:
                self.phase = 0
                self.unit_idx += 1
                if self.unit_idx >= len(self.mdds):
                    self.set_state("DONE")
                    self.get_logger().info("全ユニットの極性確認テストが完了しました。")
                    return
            self.set_state(f"TEST_U{self.unit_idx}_P{self.phase}")

        mdd = self.mdds[self.unit_idx]
        p = self.test_pwm
        if self.phase == 0:
            mdd.set_targets([p, 0.0, 0.0, 0.0])
        elif self.phase == 1:
            mdd.set_targets([0.0, p, 0.0, 0.0])
        elif self.phase == 2:
            mdd.set_targets([p, p, 0.0, 0.0])
        elif self.phase == 3:
            mdd.set_targets([p, -p, 0.0, 0.0])
        else:
            mdd.stop()


def main(args=None):
    rclpy.init(args=args)
    behavior = DiffSteerUnitTestBehavior("diff_steer_unit_test")
    behavior.run(rate_hz=50.0)


if __name__ == "__main__":
    main()
