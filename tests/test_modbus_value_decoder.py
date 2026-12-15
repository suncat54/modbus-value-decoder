# -*- coding: utf-8 -*-
"""modbus_value_decoder.py 的单元测试（仅使用标准库 unittest）。

运行方式（在 day3 目录下）:
    python -m unittest discover -v
"""

import json
import math
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import modbus_value_decoder as mvd  # noqa: E402

SCRIPT = ROOT / "modbus_value_decoder.py"
BYTEORDERS = ("ABCD", "CDAB", "BADC", "DCBA")


def strict_loads(text):
    """按 RFC 8259 严格解析 JSON：遇到裸 NaN / Infinity 直接报错。"""

    def reject_constant(constant):
        raise ValueError(f"非标准 JSON 常量: {constant}")

    return json.loads(text, parse_constant=reject_constant)


def run_cli(*args):
    """在子进程中运行 CLI，统一使用 UTF-8 管道编码。"""
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(SCRIPT), *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


class TestRegisterParsing(unittest.TestCase):
    """寄存器字面量解析：十进制、十六进制与范围校验。"""

    def test_decimal_and_prefixed_hex(self):
        self.assertEqual(mvd.parse_register("16712"), 0x4148)
        self.assertEqual(mvd.parse_register("0"), 0)
        self.assertEqual(mvd.parse_register("0x4148"), 0x4148)
        self.assertEqual(mvd.parse_register("0X4148"), 0x4148)
        self.assertEqual(mvd.parse_register("0x0000"), 0)
        self.assertEqual(mvd.parse_register("  0xffff  "), 0xFFFF)

    def test_hex_suffix_and_bare_hex_with_letters(self):
        self.assertEqual(mvd.parse_register("4148h"), 0x4148)
        self.assertEqual(mvd.parse_register("4148H"), 0x4148)
        self.assertEqual(mvd.parse_register("ABCD"), 0xABCD)
        self.assertEqual(mvd.parse_register("abcd"), 0xABCD)
        self.assertEqual(mvd.parse_register("F00D"), 0xF00D)
        self.assertEqual(mvd.parse_register("A"), 0x000A)
        # 含字母 B 的裸写法同样按十六进制解析（不是二进制字面量）
        self.assertEqual(mvd.parse_register("0b101"), 0x0B101)

    def test_pure_digits_default_to_decimal(self):
        # 关键消歧规则：4148 默认是十进制 4148，而不是 0x4148
        self.assertEqual(mvd.parse_register("4148"), 4148)
        self.assertNotEqual(mvd.parse_register("4148"), 0x4148)

    def test_explicit_base_overrides_auto_detection(self):
        self.assertEqual(mvd.parse_register("4148", "hex"), 0x4148)
        self.assertEqual(mvd.parse_register("0x4148", "hex"), 0x4148)
        self.assertEqual(mvd.parse_register("4148h", "hex"), 0x4148)
        self.assertEqual(mvd.parse_register("ABCD", "hex"), 0xABCD)
        self.assertEqual(mvd.parse_register("16712", "dec"), 16712)
        self.assertEqual(mvd.parse_register("4148", " AUTO "), 4148)

    def test_valid_boundary_values(self):
        for token, expected in (
            ("0", 0),
            ("00000", 0),
            ("0x0000", 0),
            ("65535", 0xFFFF),
            ("0xFFFF", 0xFFFF),
            ("ffffh", 0xFFFF),
            ("FFFF", 0xFFFF),
        ):
            with self.subTest(token=token):
                self.assertEqual(mvd.parse_register(token), expected)

    def test_out_of_range_values_are_rejected(self):
        for token in ("65536", "99999", "0x10000", "10000h", "12345678", "FFFFFFFF"):
            with self.subTest(token=token):
                with self.assertRaises(mvd.ModbusValueError) as ctx:
                    mvd.parse_register(token)
                self.assertIn("0..65535", str(ctx.exception))

    def test_negative_and_malformed_tokens_are_rejected(self):
        for token in (
            "",
            "   ",
            "-1",
            "-0x1",
            "+1",
            "0x",
            "0xh",
            "h",
            "0x12G",
            "12g",
            "4 148",
            "1.5",
            "0x4148h",
            "_",
        ):
            with self.subTest(token=token):
                with self.assertRaises(mvd.ModbusValueError):
                    mvd.parse_register(token)

    def test_absurdly_long_digit_string_is_rejected_cleanly(self):
        # 超过 Python 3.11+ 默认的 int 字符串位数上限时，也应抛业务异常而不是原生 ValueError
        with self.assertRaises(mvd.ModbusValueError):
            mvd.parse_register("9" * 5000)

    def test_wrong_types_and_bad_base_are_rejected(self):
        with self.assertRaises(mvd.ModbusValueError):
            mvd.parse_register(0x4148)  # 非字符串字面量
        with self.assertRaises(mvd.ModbusValueError):
            mvd.parse_register("4148", 16)  # 非字符串进制
        for bad_base in ("bin", "oct", "BINARY", ""):
            with self.subTest(base=bad_base):
                with self.assertRaises(mvd.ModbusValueError):
                    mvd.parse_register("4148", bad_base)

    def test_forced_decimal_rejects_hex_notation(self):
        for token in ("0x4148", "4148h", "ABCD", "12A"):
            with self.subTest(token=token):
                with self.assertRaises(mvd.ModbusValueError):
                    mvd.parse_register(token, "dec")


class TestInt32Decoding(unittest.TestCase):
    """int32 的四种字节序、补码边界与负数。"""

    def test_all_byte_orders_produce_expected_distinct_values(self):
        expected = {
            "ABCD": 305419896,   # 0x12345678
            "CDAB": 1450709556,  # 0x56781234
            "BADC": 873625686,   # 0x34127856
            "DCBA": 2018915346,  # 0x78563412
        }
        registers = [0x1234, 0x5678]
        self.assertEqual(len(set(expected.values())), 4)

        for order, value in expected.items():
            with self.subTest(order=order):
                result = mvd.decode_registers(registers, "int32", order)
                self.assertEqual(
                    result,
                    {
                        "raw": [0x1234, 0x5678],
                        "datatype": "int32",
                        "byteorder": order,
                        "value": value,
                    },
                )

    def test_twos_complement_boundaries(self):
        cases = (
            ([0x7FFF, 0xFFFF], 2147483647),   # INT32_MAX
            ([0x8000, 0x0000], -2147483648),  # INT32_MIN
            ([0xFFFF, 0xFFFF], -1),
            ([0xFFFF, 0xFFFE], -2),
            ([0x0000, 0x0000], 0),
            ([0x0000, 0x0001], 1),
        )
        for registers, expected in cases:
            with self.subTest(registers=registers):
                result = mvd.decode_registers(registers, "int32", "ABCD")
                self.assertEqual(result["value"], expected)
                self.assertIsInstance(result["value"], int)

    def test_byte_order_also_applies_to_negative_values(self):
        expected = {
            "ABCD": -2,
            "CDAB": -65537,
            "BADC": -257,
            "DCBA": -16777217,
        }
        for order, value in expected.items():
            with self.subTest(order=order):
                result = mvd.decode_registers([0xFFFF, 0xFFFE], "int32", order)
                self.assertEqual(result["value"], value)


class TestFloat32Decoding(unittest.TestCase):
    """普通 float32 数值与字节序重排。"""

    def test_common_float_values(self):
        cases = (
            ([0x3F80, 0x0000], 1.0),
            ([0xBF80, 0x0000], -1.0),
            ([0x3FC0, 0x0000], 1.5),
            ([0x4148, 0x0000], 12.5),
            ([0x4B18, 0x9680], 10000000.0),
        )
        for registers, expected in cases:
            with self.subTest(registers=registers):
                result = mvd.decode_registers(registers, "float32", "ABCD")
                self.assertEqual(result["value"], expected)
                self.assertIsInstance(result["value"], float)

    def test_fractional_value_keeps_exact_float32_value(self):
        # 0x3DCCCCCD 是最接近 0.1 的 float32，展开成 double 后并非精确的 0.1
        value = mvd.decode_registers([0x3DCC, 0xCCCD], "float32", "ABCD")["value"]
        self.assertEqual(value, 0.10000000149011612)
        self.assertNotEqual(value, 0.1)
        self.assertEqual(mvd.to_json({"value": value}), '{"value": 0.10000000149011612}')

    def test_same_12_5_encoded_in_each_byte_order(self):
        encodings = {
            "ABCD": [0x4148, 0x0000],
            "CDAB": [0x0000, 0x4148],
            "BADC": [0x4841, 0x0000],
            "DCBA": [0x0000, 0x4841],
        }
        for order, registers in encodings.items():
            with self.subTest(order=order):
                result = mvd.decode_registers(registers, "float32", order)
                self.assertEqual(result["value"], 12.5)
                self.assertEqual(result["raw"], registers)
                self.assertEqual(result["datatype"], "float32")
                self.assertEqual(result["byteorder"], order)

    def test_same_registers_give_four_different_floats(self):
        expected = {
            "ABCD": 5.690456613903524e-28,
            "CDAB": 68189266378752.0,
            "BADC": 1.3641087548421638e-07,
            "DCBA": 1.7378244361449504e34,
        }
        values = []
        for order in BYTEORDERS:
            value = mvd.decode_registers([0x1234, 0x5678], "float32", order)["value"]
            self.assertEqual(value, expected[order])
            values.append(value)
        self.assertEqual(len(set(values)), 4)


class TestIEEE754Boundaries(unittest.TestCase):
    """IEEE 754 单精度浮点边界：零、无穷、NaN、最大有限值、正规/次正规数。"""

    def value_of(self, registers):
        return mvd.decode_registers(registers, "float32", "ABCD")["value"]

    def test_positive_and_negative_zero(self):
        pos = self.value_of([0x0000, 0x0000])
        neg = self.value_of([0x8000, 0x0000])
        self.assertEqual(pos, 0.0)
        self.assertEqual(neg, 0.0)
        self.assertEqual(math.copysign(1.0, pos), 1.0)
        self.assertEqual(math.copysign(1.0, neg), -1.0)

    def test_negative_zero_survives_json_serialization(self):
        result = mvd.decode_registers([0x8000, 0x0000], "float32", "ABCD")
        text = mvd.to_json(result)
        self.assertIn('"value": -0.0', text)
        loaded = strict_loads(text)
        self.assertEqual(loaded["value"], 0.0)
        self.assertEqual(math.copysign(1.0, loaded["value"]), -1.0)

    def test_positive_and_negative_infinity(self):
        self.assertEqual(self.value_of([0x7F80, 0x0000]), "Infinity")
        self.assertEqual(self.value_of([0xFF80, 0x0000]), "-Infinity")

    def test_quiet_negative_and_signaling_nan_all_map_to_nan_string(self):
        for registers in ([0x7FC0, 0x0000], [0xFFC0, 0x0000], [0x7F80, 0x0001]):
            with self.subTest(registers=registers):
                self.assertEqual(self.value_of(registers), "NaN")

    def test_max_finite_float32(self):
        self.assertEqual(self.value_of([0x7F7F, 0xFFFF]), 3.4028234663852886e38)
        self.assertEqual(self.value_of([0xFF7F, 0xFFFF]), -3.4028234663852886e38)
        self.assertTrue(math.isfinite(self.value_of([0x7F7F, 0xFFFF])))

    def test_min_positive_and_negative_normal(self):
        self.assertEqual(self.value_of([0x0080, 0x0000]), 1.1754943508222875e-38)
        self.assertEqual(self.value_of([0x8080, 0x0000]), -1.1754943508222875e-38)

    def test_min_positive_and_negative_subnormal(self):
        self.assertEqual(self.value_of([0x0000, 0x0001]), 1.401298464324817e-45)
        self.assertEqual(self.value_of([0x8000, 0x0001]), -1.401298464324817e-45)

    def test_max_subnormal_is_just_below_min_normal(self):
        max_subnormal = self.value_of([0x007F, 0xFFFF])
        min_normal = self.value_of([0x0080, 0x0000])
        self.assertEqual(max_subnormal, 1.1754942106924411e-38)
        self.assertLess(max_subnormal, min_normal)
        self.assertAlmostEqual(min_normal - max_subnormal, 1.401298464324817e-45, delta=1e-50)

    def test_nonfinite_values_are_encoded_as_standard_json_strings(self):
        for registers, expected in (
            ([0x7F80, 0x0000], "Infinity"),
            ([0xFF80, 0x0000], "-Infinity"),
            ([0x7FC0, 0x0000], "NaN"),
            ([0xFFC0, 0x0000], "NaN"),
            ([0x7F80, 0x0001], "NaN"),
        ):
            with self.subTest(registers=registers):
                result = mvd.decode_registers(registers, "float32", "ABCD")
                text = mvd.to_json(result)
                self.assertIn(f'"value": "{expected}"', text)

                # 关键：用拒绝 NaN/Infinity 常量的解析器也能正常读出，证明是标准 JSON
                loaded = strict_loads(text)
                self.assertEqual(
                    loaded,
                    {
                        "raw": registers,
                        "datatype": "float32",
                        "byteorder": "ABCD",
                        "value": expected,
                    },
                )

    def test_special_values_in_non_abcd_byte_order(self):
        # +Infinity 的小端字节序存放：ABCD=7F800000, CDAB=00007F80, BADC=807F0000, DCBA=0000807F
        encodings = {
            "ABCD": [0x7F80, 0x0000],
            "CDAB": [0x0000, 0x7F80],
            "BADC": [0x807F, 0x0000],
            "DCBA": [0x0000, 0x807F],
        }
        for order, registers in encodings.items():
            with self.subTest(order=order):
                result = mvd.decode_registers(registers, "float32", order)
                self.assertEqual(result["value"], "Infinity")

    def test_float32_results_are_finite_python_floats_when_expected(self):
        for registers in ([0x7F7F, 0xFFFF], [0x0080, 0x0000], [0x0000, 0x0001], [0x0000, 0x0000]):
            with self.subTest(registers=registers):
                value = self.value_of(registers)
                self.assertIsInstance(value, float)
                self.assertTrue(math.isfinite(value))


class TestUint16Decoding(unittest.TestCase):
    """uint16：只取第一个寄存器，忽略第二个寄存器与字节序。"""

    def test_single_register(self):
        cases = (([0x0000], 0), ([0x1234], 4660), ([0xFFFF], 65535), ([0x8000], 32768))
        for registers, expected in cases:
            with self.subTest(registers=registers):
                result = mvd.decode_registers(registers, "uint16", "ABCD")
                self.assertEqual(result["raw"], registers)
                self.assertEqual(result["value"], expected)
                self.assertIsInstance(result["value"], int)

    def test_two_registers_uses_first_and_preserves_raw(self):
        result = mvd.decode_registers([0x1234, 0x5678], "uint16", "ABCD")
        self.assertEqual(
            result,
            {
                "raw": [0x1234, 0x5678],
                "datatype": "uint16",
                "byteorder": "ABCD",
                "value": 0x1234,
            },
        )

    def test_byte_order_does_not_change_uint16_value(self):
        for order in BYTEORDERS:
            with self.subTest(order=order):
                result = mvd.decode_registers([0xABCD, 0x1234], "uint16", order)
                self.assertEqual(result["value"], 0xABCD)
                self.assertEqual(result["raw"], [0xABCD, 0x1234])
                self.assertEqual(result["byteorder"], order)

    def test_second_register_does_not_leak_into_value(self):
        first = mvd.decode_registers([0x00FF, 0x0000], "uint16", "ABCD")["value"]
        second = mvd.decode_registers([0x00FF, 0xFFFF], "uint16", "ABCD")["value"]
        self.assertEqual(first, 255)
        self.assertEqual(second, 255)


class TestContractAndValidation(unittest.TestCase):
    """输出字段契约、大小写规范化与非法输入。"""

    def test_output_keys_order_and_normalization(self):
        result = mvd.decode_registers([0x1234, 0x5678], " INT32 ", " dcba ")
        self.assertEqual(
            list(result.keys()), ["raw", "datatype", "byteorder", "value"]
        )
        self.assertEqual(result["datatype"], "int32")
        self.assertEqual(result["byteorder"], "DCBA")
        self.assertEqual(result["value"], 2018915346)
        self.assertIsInstance(result["raw"], list)

    def test_raw_is_a_fresh_list_not_the_callers_list(self):
        registers = [0x4148, 0x0000]
        result = mvd.decode_registers(registers)
        self.assertEqual(result["raw"], [0x4148, 0x0000])
        self.assertIsNot(result["raw"], registers)
        registers[0] = 0
        self.assertEqual(result["raw"], [0x4148, 0x0000])

    def test_json_contract_and_key_order(self):
        result = mvd.decode_registers([0x4148, 0x0000], "float32", "ABCD")
        text = mvd.to_json(result)
        self.assertEqual(
            text,
            '{"raw": [16712, 0], "datatype": "float32", "byteorder": "ABCD", "value": 12.5}',
        )
        self.assertEqual(strict_loads(text), result)

    def test_invalid_datatype(self):
        for datatype in ("float64", "int16", "uint32", "double", "", "float"):
            with self.subTest(datatype=datatype):
                with self.assertRaises(mvd.ModbusValueError):
                    mvd.decode_registers([0, 0], datatype, "ABCD")
        with self.assertRaises(mvd.ModbusValueError):
            mvd.decode_registers([0, 0], None, "ABCD")

    def test_invalid_byteorder(self):
        for byteorder in ("ACBD", "BIG", "little", "ABCDE", ""):
            with self.subTest(byteorder=byteorder):
                with self.assertRaises(mvd.ModbusValueError):
                    mvd.decode_registers([0, 0], "float32", byteorder)
        with self.assertRaises(mvd.ModbusValueError):
            mvd.decode_registers([0, 0], "float32", None)

    def test_wrong_register_count(self):
        for datatype in ("float32", "int32"):
            for registers in ([], [0x4148], [0x4148, 0x0000, 0x0000]):
                with self.subTest(datatype=datatype, registers=registers):
                    with self.assertRaises(mvd.ModbusValueError):
                        mvd.decode_registers(registers, datatype, "ABCD")
        for registers in ([], [0x0001, 0x0002, 0x0003]):
            with self.subTest(datatype="uint16", registers=registers):
                with self.assertRaises(mvd.ModbusValueError):
                    mvd.decode_registers(registers, "uint16", "ABCD")

    def test_invalid_register_elements(self):
        bad_sequences = (
            [True, 0x0000],          # bool 不应被当作 1
            [0x0000, False],
            [-1, 0x0000],
            [0x0000, 0x10000],
            [1.0, 0x0000],
            ["0x4148", 0x0000],
            [None, 0x0000],
        )
        for registers in bad_sequences:
            with self.subTest(registers=registers):
                with self.assertRaises(mvd.ModbusValueError):
                    mvd.decode_registers(registers, "int32", "ABCD")

    def test_non_sequence_registers_rejected(self):
        for bad in (None, 123, "0x4148", b"\x41\x48"):
            with self.subTest(bad=bad):
                with self.assertRaises(mvd.ModbusValueError):
                    mvd.decode_registers(bad, "uint16", "ABCD")

    def test_accepts_tuple_and_generator_registers(self):
        self.assertEqual(
            mvd.decode_registers((0x4148, 0x0000), "float32", "ABCD")["value"], 12.5
        )
        self.assertEqual(
            mvd.decode_registers((r for r in (0x4148, 0x0000)), "float32", "ABCD")["value"],
            12.5,
        )


class TestCLI(unittest.TestCase):
    """通过真实子进程调用 CLI，检查参数、JSON 输出、错误与退出码。"""

    def assert_success(self, proc):
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertEqual(proc.stderr, "")
        loaded = strict_loads(proc.stdout)
        self.assertEqual(
            list(loaded.keys()), ["raw", "datatype", "byteorder", "value"]
        )
        return loaded

    def test_defaults_are_float32_abcd(self):
        proc = run_cli("0x4148", "0x0000")
        loaded = self.assert_success(proc)
        self.assertEqual(
            loaded,
            {
                "raw": [16712, 0],
                "datatype": "float32",
                "byteorder": "ABCD",
                "value": 12.5,
            },
        )
        self.assertEqual(proc.stdout.count("\n"), 1)  # 默认紧凑单行

    def test_float32_explicit_options(self):
        proc = run_cli(
            "0x4148", "0x0000", "--type", "float32", "--byteorder", "ABCD"
        )
        loaded = self.assert_success(proc)
        self.assertEqual(loaded["value"], 12.5)
        self.assertEqual(loaded["datatype"], "float32")
        self.assertEqual(loaded["byteorder"], "ABCD")

    def test_cdab_badc_dcba_on_cli(self):
        cases = (
            ("CDAB", "0x0000", "0x4148"),
            ("BADC", "0x4841", "0x0000"),
            ("DCBA", "0x0000", "0x4841"),
        )
        for order, r0, r1 in cases:
            with self.subTest(order=order):
                proc = run_cli(r0, r1, "-t", "float32", "-b", order)
                loaded = self.assert_success(proc)
                self.assertEqual(loaded["value"], 12.5)
                self.assertEqual(loaded["byteorder"], order)

    def test_int32_on_cli(self):
        proc = run_cli("0x1234", "0x5678", "-t", "int32", "-b", "DCBA")
        loaded = self.assert_success(proc)
        self.assertEqual(
            loaded,
            {
                "raw": [4660, 22136],
                "datatype": "int32",
                "byteorder": "DCBA",
                "value": 2018915346,
            },
        )

    def test_uint16_on_cli_with_one_or_two_registers(self):
        one = run_cli("0x1234", "-t", "uint16")
        self.assertEqual(
            self.assert_success(one),
            {
                "raw": [4660],
                "datatype": "uint16",
                "byteorder": "ABCD",
                "value": 4660,
            },
        )

        two = run_cli("0x1234", "0x5678", "-t", "uint16", "-b", "DCBA")
        self.assertEqual(
            self.assert_success(two),
            {
                "raw": [4660, 22136],
                "datatype": "uint16",
                "byteorder": "DCBA",
                "value": 4660,
            },
        )

    def test_decimal_hex_and_forced_hex_base(self):
        decimal = run_cli("16712", "0", "-t", "float32", "-b", "ABCD")
        self.assertEqual(self.assert_success(decimal)["value"], 12.5)
        self.assertEqual(self.assert_success(decimal)["raw"], [16712, 0])

        # 纯数字 4148 在 auto 下是十进制，数值并非 12.5
        auto = run_cli("4148", "0000", "-t", "float32", "-b", "ABCD")
        self.assertEqual(self.assert_success(auto)["raw"], [4148, 0])
        self.assertNotEqual(self.assert_success(auto)["value"], 12.5)

        forced = run_cli("4148", "0000", "-t", "float32", "-b", "ABCD", "--base", "hex")
        self.assertEqual(self.assert_success(forced)["raw"], [0x4148, 0])
        self.assertEqual(self.assert_success(forced)["value"], 12.5)

    def test_case_insensitive_options_on_cli(self):
        proc = run_cli("0x4148", "0x0000", "-t", "FLOAT32", "-b", "abcd")
        loaded = self.assert_success(proc)
        self.assertEqual(loaded["datatype"], "float32")
        self.assertEqual(loaded["byteorder"], "ABCD")
        self.assertEqual(loaded["value"], 12.5)

    def test_nonfinite_values_on_cli_are_standard_json_strings(self):
        cases = (
            ("0x7F80", "0x0000", "Infinity"),
            ("0xFF80", "0x0000", "-Infinity"),
            ("0x7FC0", "0x0000", "NaN"),
            ("0xFFC0", "0x0001", "NaN"),
            ("0x7F80", "0x0001", "NaN"),
        )
        for r0, r1, expected in cases:
            with self.subTest(expected=expected, registers=(r0, r1)):
                proc = run_cli(r0, r1, "-t", "float32", "-b", "ABCD")
                loaded = self.assert_success(proc)
                self.assertEqual(loaded["value"], expected)
                self.assertIsInstance(loaded["value"], str)
                self.assertIn(f'"value": "{expected}"', proc.stdout)

    def test_negative_zero_on_cli(self):
        proc = run_cli("0x8000", "0x0000", "-t", "float32", "-b", "ABCD")
        loaded = self.assert_success(proc)
        self.assertIn('"value": -0.0', proc.stdout)
        self.assertEqual(math.copysign(1.0, loaded["value"]), -1.0)

    def test_ieee_boundary_values_on_cli(self):
        cases = (
            ("0x7F7F", "0xFFFF", 3.4028234663852886e38),
            ("0x0080", "0x0000", 1.1754943508222875e-38),
            ("0x0000", "0x0001", 1.401298464324817e-45),
            ("0x007F", "0xFFFF", 1.1754942106924411e-38),
        )
        for r0, r1, expected in cases:
            with self.subTest(registers=(r0, r1)):
                loaded = self.assert_success(run_cli(r0, r1, "-t", "float32"))
                self.assertEqual(loaded["value"], expected)

    def test_pretty_output_is_indented_and_still_valid_json(self):
        proc = run_cli("0x1234", "0x5678", "-t", "int32", "-b", "CDAB", "--pretty")
        loaded = self.assert_success(proc)
        self.assertEqual(loaded["value"], 1450709556)
        self.assertTrue(proc.stdout.startswith('{\n  "raw": [\n'))
        self.assertIn('\n  "datatype": "int32"', proc.stdout)
        self.assertGreater(proc.stdout.count("\n"), 4)

    def test_input_errors_return_2_with_json_on_stderr_and_empty_stdout(self):
        bad_invocations = (
            ("0x10000", "0x0000"),                 # 寄存器超范围
            ("ZZZZ", "0x0000"),                    # 无法识别
            ("0x4148",),                           # float32 少一个寄存器
            ("0x4148", "0x0000", "0x0000"),        # float32 多一个寄存器
            (),                                    # 没有寄存器
            ("0x4148", "0x0000", "-t", "float64"), # 不支持的类型
            ("0x4148", "0x0000", "-b", "ACBD"),    # 不支持的字节序
            ("0x4148", "0x0000", "--base", "bin"), # 不支持的进制
            ("0x4148", "0x0000", "--unknown"),     # 未知选项
            ("0x1234", "0x5678", "0x9ABC", "-t", "uint16"),  # uint16 寄存器过多
        )
        for args in bad_invocations:
            with self.subTest(args=args):
                proc = run_cli(*args)
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(proc.stdout, "")
                self.assertNotIn("Traceback", proc.stderr)
                error = strict_loads(proc.stderr)
                self.assertEqual(list(error.keys()), ["error"])
                self.assertTrue(error["error"])

    def test_help_and_version(self):
        help_proc = run_cli("--help")
        self.assertEqual(help_proc.returncode, 0)
        self.assertEqual(help_proc.stderr, "")
        for expected in ("float32", "int32", "uint16", "ABCD", "CDAB", "BADC", "DCBA", "使用示例"):
            self.assertIn(expected, help_proc.stdout)

        version_proc = run_cli("--version")
        self.assertEqual(version_proc.returncode, 0)
        self.assertEqual(version_proc.stderr, "")
        self.assertEqual(version_proc.stdout.strip(), "modbus_value_decoder.py 1.0.0")


if __name__ == "__main__":
    unittest.main(verbosity=2)
