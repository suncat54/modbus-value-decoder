#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Modbus 双寄存器数值解码器（纯 Python 标准库，零第三方依赖）。

用途
====
把两个连续的 16 位 Modbus 寄存器按指定字节序重新排列，再解释为
float32（IEEE 754 单精度浮点）、int32（32 位有符号补码）或
uint16（16 位无符号整数），并输出严格 JSON：

    {"raw": [4660, 22136], "datatype": "int32", "byteorder": "ABCD", "value": 305419896}

寄存器顺序与字节序
==================
设两个寄存器为 r0、r1，每个寄存器按高字节在前拆成两个字节：

    r0 = 0xAABB（高字节 A=0xAA，低字节 B=0xBB）
    r1 = 0xCCDD（高字节 C=0xCC，低字节 D=0xDD）

四种字节序按下面的顺序拼成 4 字节，再整体按大端解释：

    ABCD -> A B C D   （大端：高字在前，字内高字节在前）
    CDAB -> C D A B   （字交换：低字在前）
    BADC -> B A D C   （字内字节交换：每个寄存器低字节在前）
    DCBA -> D C B A   （完整小端：低字在前且字内低字节在前）

uint16 只涉及第一个寄存器（r0），与字节序无关；命令行可给 1 个或 2 个寄存器，
给 2 个时第 2 个会被原样保留在 raw 中但不参与计算。

寄存器输入格式
==============
* 每个寄存器取值 0..65535（0x0000..0xFFFF），超出范围直接报错。
* 十六进制：0x4148、0X4148、4148h、4148H，或含字母 A-F 的裸写法（如 ABCD）。
* 十进制：纯数字（如 16712）。注意不带前缀的 4148 默认按十进制解析；
  想按十六进制解析纯数字，请写 0x4148 / 4148h，或加 --base hex。
* --base hex 可强制所有寄存器按十六进制解析，--base dec 强制按十进制解析。

特殊浮点值
==========
RFC 8259 标准 JSON 不允许 NaN / Infinity 字面量。float32 解出非有限值时，
value 字段输出字符串 "NaN"、"Infinity" 或 "-Infinity"，保证输出始终是标准 JSON；
有限值（包括 -0.0）仍输出为 JSON 数字。float32 用 Python float（IEEE 754 双精度）
承载，因此 0.1f 会显示为 0.10000000149011612，这是该单精度值的精确十进制展开。

使用示例
========
    # float32 / ABCD：0x41480000 -> 12.5
    python modbus_value_decoder.py 0x4148 0x0000 -t float32 -b ABCD
    {"raw": [16712, 0], "datatype": "float32", "byteorder": "ABCD", "value": 12.5}

    # float32 / CDAB：同一数值按字交换存放
    python modbus_value_decoder.py 0x0000 0x4148 -t float32 -b CDAB
    {"raw": [0, 16712], "datatype": "float32", "byteorder": "CDAB", "value": 12.5}

    # float32 / DCBA：完整小端存放
    python modbus_value_decoder.py 0x0000 0x4841 -t float32 -b DCBA
    {"raw": [0, 18497], "datatype": "float32", "byteorder": "DCBA", "value": 12.5}

    # int32 / DCBA：0x78563412 -> 2018915346
    python modbus_value_decoder.py 0x1234 0x5678 -t int32 -b DCBA
    {"raw": [4660, 22136], "datatype": "int32", "byteorder": "DCBA", "value": 2018915346}

    # uint16：只解码第一个寄存器，第二个寄存器被忽略
    python modbus_value_decoder.py 0x1234 0x5678 -t uint16
    {"raw": [4660, 22136], "datatype": "uint16", "byteorder": "ABCD", "value": 4660}

    # 十进制输入（16712 == 0x4148）
    python modbus_value_decoder.py 16712 0 -t float32 -b ABCD

    # 纯数字按十六进制解析
    python modbus_value_decoder.py 4148 0000 -t float32 -b ABCD --base hex

    # 非有限浮点值输出为 JSON 字符串
    python modbus_value_decoder.py 0x7F80 0x0000 -t float32
    {"raw": [32640, 0], "datatype": "float32", "byteorder": "ABCD", "value": "Infinity"}

    # 美化输出
    python modbus_value_decoder.py 0x3F80 0x0000 -t float32 -b ABCD --pretty

命令行退出码：0 表示成功；2 表示参数或输入非法（错误以 JSON 写入 stderr）。
不传 -t / -b 时默认使用 float32 / ABCD。
"""

from __future__ import annotations

import argparse
import json
import math
import re
import struct
import sys
from typing import Any, Dict, Iterable, List, Optional

__version__ = "1.0.0"

# 支持的数据类型与字节序（也是输出中 datatype / byteorder 的规范写法）
DATATYPES = ("float32", "int32", "uint16")
BYTEORDERS = ("ABCD", "CDAB", "BADC", "DCBA")
INPUT_BASES = ("auto", "hex", "dec")

# 以 ABCD 顺序排列的原始字节为基准，各字节序取字节的下标
_BYTE_INDEX = {
    "ABCD": (0, 1, 2, 3),
    "CDAB": (2, 3, 0, 1),
    "BADC": (1, 0, 3, 2),
    "DCBA": (3, 2, 1, 0),
}

_HEX_RE = re.compile(r"^[0-9A-Fa-f]+$")
_DEC_RE = re.compile(r"^[0-9]+$")


class ModbusValueError(ValueError):
    """寄存器输入、数据类型、字节序或寄存器个数不合法。"""


def parse_register(token: str, base: str = "auto") -> int:
    """把一个寄存器字面量解析为 0..65535 的整数。

    参数:
        token: 寄存器字面量，如 "16712"、"0x4148"、"4148h"、"ABCD"。
        base:  "auto"（默认，自动识别）、"hex"（强制十六进制）或 "dec"（强制十进制）。

    返回:
        0..65535 之间的整数。

    异常:
        ModbusValueError: 字面量无法解析或超出 16 位范围。
    """
    if not isinstance(token, str):
        raise ModbusValueError(f"寄存器值必须是字符串，实际为 {type(token).__name__}")
    if not isinstance(base, str):
        raise ModbusValueError(f"进制参数必须是字符串，实际为 {type(base).__name__}")

    base_name = base.strip().lower()
    if base_name not in INPUT_BASES:
        raise ModbusValueError(
            f"不支持的进制 {base!r}（可选: {', '.join(INPUT_BASES)}）"
        )

    text = token.strip()
    if not text:
        raise ModbusValueError("寄存器值不能为空")

    lower = text.lower()
    radix: int
    digits: str

    if base_name == "dec":
        if not _DEC_RE.fullmatch(text):
            raise ModbusValueError(
                f"十进制寄存器值只能包含数字 0-9: {token!r}"
            )
        radix, digits = 10, text

    elif base_name == "hex":
        if lower.startswith("0x"):
            body = text[2:]
        elif lower.endswith("h") and len(text) > 1:
            body = text[:-1]
        else:
            body = text
        if not body or not _HEX_RE.fullmatch(body):
            raise ModbusValueError(
                f"十六进制寄存器值只能包含 0-9、A-F（可带 0x 前缀或 h 后缀）: {token!r}"
            )
        radix, digits = 16, body

    else:  # auto
        if lower.startswith("0x"):
            body = text[2:]
            if not body or not _HEX_RE.fullmatch(body):
                raise ModbusValueError(
                    f"0x 后需要 1 位以上十六进制数字（0-9、A-F）: {token!r}"
                )
            radix, digits = 16, body
        elif (
            lower.endswith("h")
            and len(text) > 1
            and _HEX_RE.fullmatch(text[:-1])
        ):
            radix, digits = 16, text[:-1]
        elif _DEC_RE.fullmatch(text):
            # 纯数字默认按十进制，避免 4148 被误当成 0x4148
            radix, digits = 10, text
        elif _HEX_RE.fullmatch(text):
            # 含 A-F 的裸写法不可能是十进制，按十六进制处理
            radix, digits = 16, text
        else:
            raise ModbusValueError(
                f"无法识别的寄存器值 {token!r}：十进制如 16712，"
                "十六进制如 0x4148、4148h 或 ABCD"
            )

    try:
        value = int(digits, radix)
    except ValueError as exc:
        # 例如 Python 3.11+ 对超长整数字面量有位数上限，这里统一转成业务异常
        raise ModbusValueError(f"寄存器值过长或无法解析: {token!r}") from exc
    if value > 0xFFFF:
        hint = ""
        if base_name == "auto" and radix == 10:
            hint = "；若想按十六进制解析，请加 0x 前缀或使用 --base hex"
        raise ModbusValueError(
            f"寄存器值超出 16 位无符号整数范围 0..65535: {token!r}"
            f"（按{'十六进制' if radix == 16 else '十进制'}解析为 {value}）{hint}"
        )
    return value


def decode_registers(
    registers: Iterable[int],
    datatype: str = "float32",
    byteorder: str = "ABCD",
) -> Dict[str, Any]:
    """解码寄存器序列并返回可直接序列化为 JSON 的字典。

    参数:
        registers: 整数序列。float32 / int32 必须正好 2 个寄存器；
                   uint16 接受 1 个或 2 个寄存器（只取第 1 个）。
        datatype:  "float32"、"int32" 或 "uint16"（忽略大小写与首尾空白）。
        byteorder: "ABCD"、"CDAB"、"BADC" 或 "DCBA"（忽略大小写与首尾空白）。

    返回:
        {"raw": [...], "datatype": "...", "byteorder": "...", "value": ...}
        value 为 int（int32 / uint16）或 JSON 安全的 float / 字符串（float32）。
    """
    if isinstance(datatype, str):
        dt = datatype.strip().lower()
    else:
        raise ModbusValueError(
            f"数据类型必须是字符串，实际为 {type(datatype).__name__}"
        )
    if dt not in DATATYPES:
        raise ModbusValueError(
            f"不支持的数据类型 {datatype!r}（可选: {', '.join(DATATYPES)}）"
        )

    if isinstance(byteorder, str):
        bo = byteorder.strip().upper()
    else:
        raise ModbusValueError(
            f"字节序必须是字符串，实际为 {type(byteorder).__name__}"
        )
    if bo not in BYTEORDERS:
        raise ModbusValueError(
            f"不支持的字节序 {byteorder!r}（可选: {', '.join(BYTEORDERS)}）"
        )

    if isinstance(registers, (str, bytes, bytearray)):
        raise ModbusValueError("寄存器参数必须是整数序列，例如 [0x4148, 0x0000]")
    try:
        regs: List[int] = list(registers)
    except TypeError as exc:
        raise ModbusValueError(
            "寄存器参数必须是整数序列，例如 [0x4148, 0x0000]"
        ) from exc

    for index, reg in enumerate(regs):
        # bool 是 int 的子类，这里显式排除，避免 True / False 被当作 1 / 0
        if isinstance(reg, bool) or not isinstance(reg, int):
            raise ModbusValueError(
                f"第 {index + 1} 个寄存器必须是整数，实际为 {reg!r}"
            )
        if not 0 <= reg <= 0xFFFF:
            raise ModbusValueError(
                f"第 {index + 1} 个寄存器超出 16 位无符号整数范围 0..65535: {reg!r}"
            )

    if dt == "uint16":
        if len(regs) not in (1, 2):
            raise ModbusValueError(
                "uint16 需要 1 个或 2 个寄存器（只解码第 1 个），"
                f"实际收到 {len(regs)} 个"
            )
        value: Any = regs[0]
    else:
        if len(regs) != 2:
            raise ModbusValueError(
                f"{dt} 需要正好 2 个 16 位寄存器，实际收到 {len(regs)} 个"
            )

        # 先按 r0 高字节、r0 低字节、r1 高字节、r1 低字节得到 ABCD 顺序
        abcd = struct.pack(">HH", regs[0], regs[1])
        ordered = bytes(abcd[i] for i in _BYTE_INDEX[bo])

        if dt == "int32":
            # 大端 + 有符号 32 位补码
            value = struct.unpack(">i", ordered)[0]
        else:
            raw_float = struct.unpack(">f", ordered)[0]
            if math.isnan(raw_float):
                value = "NaN"
            elif math.isinf(raw_float):
                value = "Infinity" if raw_float > 0 else "-Infinity"
            else:
                value = raw_float

    return {
        "raw": regs,
        "datatype": dt,
        "byteorder": bo,
        "value": value,
    }


def to_json(result: Dict[str, Any], pretty: bool = False) -> str:
    """把解码结果序列化为严格 JSON 文本（禁止 NaN / Infinity 裸字面量）。"""
    if pretty:
        return json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2)
    return json.dumps(result, ensure_ascii=True, allow_nan=False)


class _CLIArgumentParser(argparse.ArgumentParser):
    """让 argparse 的参数错误也走统一的 JSON 错误输出。"""

    def error(self, message: str) -> None:  # type: ignore[override]
        raise ModbusValueError(message)


def build_parser() -> argparse.ArgumentParser:
    """构造命令行参数解析器。"""
    parser = _CLIArgumentParser(
        prog="modbus_value_decoder.py",
        description=(
            "将两个 16 位 Modbus 寄存器按指定字节序解码为 float32 / int32 / uint16，"
            "并输出标准 JSON。"
        ),
        epilog=(
            "使用示例:\n"
            "  python modbus_value_decoder.py 0x4148 0x0000 -t float32 -b ABCD\n"
            "  python modbus_value_decoder.py 0x0000 0x4148 -t float32 -b CDAB\n"
            "  python modbus_value_decoder.py 0x0000 0x4841 -t float32 -b DCBA\n"
            "  python modbus_value_decoder.py 0x1234 0x5678 -t int32 -b DCBA\n"
            "  python modbus_value_decoder.py 0x1234 0x5678 -t uint16\n"
            "  python modbus_value_decoder.py 16712 0 -t float32 -b ABCD\n"
            "  python modbus_value_decoder.py 4148 0000 -t float32 --base hex\n"
            "  python modbus_value_decoder.py 0x7F80 0x0000 -t float32 --pretty\n"
            "\n"
            "退出码: 0 成功；2 参数或输入非法（错误以 JSON 写入 stderr）。\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        add_help=False,
    )
    parser.add_argument(
        "registers",
        nargs="*",
        metavar="REGISTER",
        help=(
            "16 位寄存器值，范围 0..65535。float32 / int32 必须正好 2 个；"
            "uint16 接受 1 个或 2 个（只解码第 1 个）。"
        ),
    )
    parser.add_argument(
        "-t",
        "--type",
        "--datatype",
        dest="datatype",
        type=lambda s: s.strip().lower(),
        choices=DATATYPES,
        default="float32",
        help="数据类型：float32、int32 或 uint16（默认: float32）。",
    )
    parser.add_argument(
        "-b",
        "--byteorder",
        "--byte-order",
        "--order",
        dest="byteorder",
        type=lambda s: s.strip().upper(),
        choices=BYTEORDERS,
        default="ABCD",
        help="字节序：ABCD、CDAB、BADC 或 DCBA（默认: ABCD；uint16 忽略此参数）。",
    )
    parser.add_argument(
        "--base",
        type=lambda s: s.strip().lower(),
        choices=INPUT_BASES,
        default="auto",
        help=(
            "寄存器字面量的进制（默认: auto）。auto 下 0x 开头或 h 结尾为十六进制，"
            "纯数字为十进制，含 A-F 的裸写法为十六进制。"
        ),
    )
    parser.add_argument(
        "-p",
        "--pretty",
        action="store_true",
        help="以 2 空格缩进美化 JSON（默认输出紧凑单行）。",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version="%(prog)s " + __version__,
        help="显示版本号并退出。",
    )
    parser.add_argument(
        "-h",
        "--help",
        action="help",
        help="显示帮助信息并退出。",
    )
    return parser


def _emit_error(message: str) -> int:
    """把错误信息作为标准 JSON 写到 stderr，返回退出码 2。"""
    print(json.dumps({"error": message}, ensure_ascii=False), file=sys.stderr)
    return 2


def main(argv: Optional[List[str]] = None) -> int:
    """命令行入口：解析参数、解码寄存器并打印 JSON。"""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        registers = [
            parse_register(token, base=args.base) for token in args.registers
        ]
        result = decode_registers(registers, args.datatype, args.byteorder)
    except ModbusValueError as exc:
        return _emit_error(str(exc))

    try:
        output = to_json(result, pretty=args.pretty)
    except (TypeError, ValueError) as exc:  # 理论上不会触发，作为最后一道防线
        return _emit_error(f"结果无法序列化为标准 JSON: {exc}")

    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
