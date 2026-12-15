# Modbus 双寄存器数值解码器

一个零第三方依赖的纯 Python CLI 工具：把两个 16 位 Modbus 寄存器按指定字节序重新排列，再解码为
`float32`（IEEE 754 单精度）、`int32`（32 位有符号补码）或 `uint16`，输出标准 JSON。

```text
$ python modbus_value_decoder.py 0x4148 0x0000 -t float32 -b ABCD
{"raw": [16712, 0], "datatype": "float32", "byteorder": "ABCD", "value": 12.5}
```

- 仅使用标准库：`argparse` / `json` / `math` / `re` / `struct` / `unittest`
- 输出固定四个字段：`raw`、`datatype`、`byteorder`、`value`，顺序固定
- 输出为严格 RFC 8259 JSON（`allow_nan=False`），非有限浮点值用 JSON 字符串表示
- 支持 4 种字节序、3 种数据类型、十六进制/十进制输入与输入校验
- 带 54 个单元测试，覆盖 IEEE 754 边界（±0、±Infinity、NaN、最大有限值、最小正规数、次正规数）

## 快速开始

在 `day3` 目录下执行（Python 3.8+，已在 Python 3.13.14 验证）：

```bash
# float32 / ABCD：0x41480000 -> 12.5
python modbus_value_decoder.py 0x4148 0x0000 -t float32 -b ABCD
# {"raw": [16712, 0], "datatype": "float32", "byteorder": "ABCD", "value": 12.5}

# 同一数值 12.5 的其他三种字节序存放方式
python modbus_value_decoder.py 0x0000 0x4148 -t float32 -b CDAB
# {"raw": [0, 16712], "datatype": "float32", "byteorder": "CDAB", "value": 12.5}

python modbus_value_decoder.py 0x4841 0x0000 -t float32 -b BADC
# {"raw": [18497, 0], "datatype": "float32", "byteorder": "BADC", "value": 12.5}

python modbus_value_decoder.py 0x0000 0x4841 -t float32 -b DCBA
# {"raw": [0, 18497], "datatype": "float32", "byteorder": "DCBA", "value": 12.5}

# int32 / DCBA：0x78563412 -> 2018915346
python modbus_value_decoder.py 0x1234 0x5678 -t int32 -b DCBA
# {"raw": [4660, 22136], "datatype": "int32", "byteorder": "DCBA", "value": 2018915346}

# uint16：只解码第一个寄存器；给两个寄存器时第二个只保留在 raw 中
python modbus_value_decoder.py 0x1234 0x5678 -t uint16
# {"raw": [4660, 22136], "datatype": "uint16", "byteorder": "ABCD", "value": 4660}

# 十进制输入（16712 == 0x4148）
python modbus_value_decoder.py 16712 0 -t float32 -b ABCD
# {"raw": [16712, 0], "datatype": "float32", "byteorder": "ABCD", "value": 12.5}

# 纯数字强制按十六进制解析
python modbus_value_decoder.py 4148 0000 -t float32 -b ABCD --base hex
# {"raw": [16712, 0], "datatype": "float32", "byteorder": "ABCD", "value": 12.5}

# 非有限浮点值输出为 JSON 字符串
python modbus_value_decoder.py 0x7F80 0x0000 -t float32
# {"raw": [32640, 0], "datatype": "float32", "byteorder": "ABCD", "value": "Infinity"}

# 美化输出（2 空格缩进）
python modbus_value_decoder.py 0x3F80 0x0000 -t float32 -b ABCD --pretty
```

不传 `-t` / `-b` 时默认使用 `float32` / `ABCD`。

## 字节序规则

设两个寄存器为 `r0 = 0xAABB`、`r1 = 0xCCDD`，按高字节在前拆成 `A B` 和 `C D` 四个字节：

| 字节序 | 拼成的 4 字节 | 含义 |
| --- | --- | --- |
| `ABCD` | `A B C D` | 大端：高字在前，字内高字节在前 |
| `CDAB` | `C D A B` | 字交换：低字在前，字内高字节在前 |
| `BADC` | `B A D C` | 字内字节交换：每个寄存器低字节在前 |
| `DCBA` | `D C B A` | 完整小端：低字在前且字内低字节在前 |

拼好的 4 字节再整体按大端解释为 `float32` 或 `int32`。

以寄存器 `[0x1234, 0x5678]`、类型 `int32` 为例，四种字节序的结果互不相同：

| 字节序 | 4 字节 | 十六进制值 | 十进制结果 |
| --- | --- | --- | --- |
| `ABCD` | `12 34 56 78` | `0x12345678` | `305419896` |
| `CDAB` | `56 78 12 34` | `0x56781234` | `1450709556` |
| `BADC` | `34 12 78 56` | `0x34127856` | `873625686` |
| `DCBA` | `78 56 34 12` | `0x78563412` | `2018915346` |

`uint16` 是单个 16 位寄存器，不涉及字节重排：始终取第一个寄存器，字节序参数会被校验但不影响结果。

## 寄存器输入格式

每个寄存器必须是 `0..65535`（`0x0000..0xFFFF`）内的整数，超出范围报错。

| 写法 | `--base auto`（默认）下的含义 |
| --- | --- |
| `16712`、`0`、`65535` | 十进制（纯数字一律按十进制） |
| `0x4148`、`0X4148`、`0xffff` | 十六进制（`0x` 前缀） |
| `4148h`、`4148H`、`ffffh` | 十六进制（`h` 后缀） |
| `ABCD`、`abcd`、`F00D` | 十六进制（含 `A-F` 字母的裸写法） |

**为什么 `4148` 不当作十六进制？** 纯数字存在歧义，自动猜测会把想输入十进制 `4148` 的人静默算错。
因此自动模式坚持“纯数字 = 十进制”。要把纯数字当十六进制，请写 `0x4148` / `4148h`，或加 `--base hex`。
`--base hex` / `--base dec` 可强制指定整条命令的输入进制。

## 命令行参数

| 参数 | 说明 |
| --- | --- |
| `REGISTER ...` | 位置参数。`float32` / `int32` 必须正好 2 个；`uint16` 接受 1 个或 2 个（只解码第 1 个） |
| `-t, --type, --datatype {float32,int32,uint16}` | 数据类型，默认 `float32`，大小写不敏感 |
| `-b, --byteorder, --byte-order, --order {ABCD,CDAB,BADC,DCBA}` | 字节序，默认 `ABCD`，大小写不敏感 |
| `--base {auto,hex,dec}` | 寄存器字面量进制，默认 `auto` |
| `-p, --pretty` | 2 空格缩进美化 JSON；默认输出紧凑单行 |
| `-V, --version` | 显示版本号并退出 |
| `-h, --help` | 显示帮助并退出 |

### 输出与退出码

- 成功：`0`，JSON 对象打印到 **stdout**（单个对象，不是数组）。
- 失败：`2`，stdout 为空；**stderr** 输出 `{"error": "..."}`，不打印 traceback。
- 参数错误（未知选项、非法类型/字节序、寄存器个数不对等）同样以 `{"error": "..."}` 输出到 stderr。

```text
$ python modbus_value_decoder.py 0x10000 0x0000
{"error": "寄存器值超出 16 位无符号整数范围 0..65535: '0x10000'（按十六进制解析为 65536）"}
$ echo $?
2
```

## JSON 输出契约

字段顺序固定为：

```json
{"raw": [16712, 0], "datatype": "float32", "byteorder": "ABCD", "value": 12.5}
```

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `raw` | JSON 数组，元素为整数 | 规范化后的输入寄存器值列表（如 `"0x4148"` 变成 `16712`） |
| `datatype` | 字符串 | 规范化为小写的 `float32` / `int32` / `uint16` |
| `byteorder` | 字符串 | 规范化为大写的 `ABCD` / `CDAB` / `BADC` / `DCBA` |
| `value` | 数字或字符串 | `int32` / `uint16` 为 JSON 整数；`float32` 有限值为 JSON 数字；非有限值为下表的字符串 |

### float32 特殊值与边界

| 4 字节（ABCD 顺序） | IEEE 754 含义 | 输出 `value` |
| --- | --- | --- |
| `00000000` | `+0.0` | `0.0` |
| `80000000` | `-0.0` | `-0.0`（保留负号） |
| `7F800000` | `+Infinity` | `"Infinity"` |
| `FF800000` | `-Infinity` | `"-Infinity"` |
| `7FC00000` / `FFC00000` / `7F800001` | 静默 NaN / 负 NaN / 信号 NaN | `"NaN"` |
| `7F7FFFFF` | 最大有限值 | `3.4028234663852886e+38` |
| `00800000` | 最小正正规数 | `1.1754943508222875e-38` |
| `007FFFFF` | 最大正次正规数 | `1.1754942106924411e-38` |
| `00000001` | 最小正次正规数 | `1.401298464324817e-45` |

- RFC 8259 标准 JSON 没有 `NaN` / `Infinity` 字面量，因此非有限值统一编码为 JSON 字符串，
  保证任何严格 JSON 解析器都能读取；需要数值时可据字符串还原特殊值语义。
- `-0.0` 是合法 JSON 数字，原样输出并通过 `math.copysign` 可检测负号。
- float32 结果由 Python `float`（IEEE 754 双精度）承载，展示的是该单精度值的精确十进制展开。
  例如 `0x3DCCCCCD`（最接近 `0.1` 的 float32）输出 `0.10000000149011612`，不会做 7 位有效数字的截断。
- 所有 NaN（含不同符号位与负载）都归并为字符串 `"NaN"`，不保留位模式。

## 作为库使用

```python
from modbus_value_decoder import (
    ModbusValueError,
    decode_registers,
    parse_register,
    to_json,
)

regs = [parse_register("0x4148"), parse_register("0x0000")]
result = decode_registers(regs, datatype="float32", byteorder="ABCD")
print(result["value"])       # 12.5
print(to_json(result))       # 严格 JSON 文本

try:
    decode_registers([0x4148], "float32", "ABCD")
except ModbusValueError as exc:
    print("输入不合法:", exc)  # float32 需要正好 2 个 16 位寄存器，实际收到 1 个
```

- `parse_register(token, base="auto") -> int`：解析一个寄存器字面量。
- `decode_registers(registers, datatype="float32", byteorder="ABCD") -> dict`：返回四字段字典，
  其中 `value` 已做 JSON 安全转换（非有限浮点为字符串）。
- `to_json(result, pretty=False) -> str`：严格 JSON 序列化（`allow_nan=False`）。

## 运行测试

在 `day3` 目录下：

```bash
python -m unittest discover -v
```

预期 `Ran 54 tests ... OK`。测试仅使用标准库 `unittest`，其中 CLI 用例通过子进程真实调用脚本，
校验 stdout 严格符合 JSON、stderr 错误结构与 0/2 退出码。

覆盖范围：

- 寄存器解析：十进制、`0x` 前缀、`h` 后缀、裸十六进制、进制强制、越界、负数、畸形输入、超长数字串
- int32：四种字节序、补码上下界、负数随字节序变化
- float32：常规值、精确单精度展开、四种字节序表示 `12.5`
- IEEE 754 边界：±0、±Infinity、静默/负/信号 NaN、最大有限值、最小正规数、最大/最小次正规数
- uint16：单/双寄存器、取第一个寄存器、忽略字节序、`raw` 保留全部输入
- 参数校验与输出契约：字段顺序、类型规范化、非法类型/字节序/寄存器个数/元素类型
- CLI：默认参数、显式参数、`--base hex`、`--pretty`、非有限值、`-0.0`、错误 JSON 与退出码、帮助与版本

## 目录结构

```text
day3/
├── modbus_value_decoder.py            # 主程序（解码逻辑 + 库接口 + CLI）
├── tests/
│   ├── __init__.py
│   └── test_modbus_value_decoder.py   # 54 个单元测试
├── LICENSE                            # MIT
├── .gitignore / .gitattributes
└── README.md
```

## 已知边界

- 只支持 32 位及以下的 `float32` / `int32` / `uint16`，不支持 `float64`、`int16`、`uint32`、`int64` 或字节/字符串类型。
- 只做离线数值解码，不连接设备、不解析 Modbus TCP/RTU 报文、不计算 CRC。
- float32 不做十进制舍入或有效位截断；显示较长是单精度值精确展开的正常现象。
- NaN 不区分静默/信号，也不保留符号位和负载。
- 无状态、无配置文件、无网络访问，适合直接嵌入脚本管道。

## License

[MIT](LICENSE) © 2026 day3
