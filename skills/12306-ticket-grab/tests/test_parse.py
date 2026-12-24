#!/usr/bin/env python3
"""离线解析测试：python3 tests/test_parse.py（不联网）"""
import importlib.util
import pathlib
import sys

spec = importlib.util.spec_from_file_location(
    "t12306", pathlib.Path(__file__).parent.parent / "bin" / "12306.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

# 构造一条 59 字段的 result（字段位置与 2026-12-24 实测一致，secretStr 用假值）
f = [""] * 59
f[0] = "FAKE_SECRET"
f[1], f[2], f[3] = "预订", "240000G53106", "G531"
f[6], f[7], f[8], f[9], f[10], f[11] = "VNP", "AOH", "06:08", "12:04", "05:56", "Y"
f[13], f[16], f[17], f[35] = "20261225", "01", "13", "9MOO"
f[26], f[30], f[31], f[32] = "无", "无", "14", "6"
t = mod.parse_result("|".join(f), {"VNP": "北京南", "AOH": "上海虹桥"})
assert t["train_code"] == "G531" and t["from_station"] == "北京南"
assert t["seats"] == {"wz": "无", "ze": "无", "zy": "14", "swz": "6"}, t["seats"]
assert "FAKE_SECRET" not in str(t), "secretStr 不得出现在输出里"
assert mod.seat_available("有") and mod.seat_available("14")
assert not mod.seat_available("无") and not mod.seat_available("")
assert mod.parse_seats("二等座,zy") == ["ze", "zy"]
print("ok")
