# 日期、时间与时区

本文系统梳理 Python 处理日历日期、物理时刻、时区规则与程序计时的标准库方案，涵盖 `datetime` 核心类型、Naive/Aware 模型、`zoneinfo` 地区时区与夏令时处理、ISO 8601 与格式化解析、`calendar` 日历运算，以及 `time` 模块的四类时钟选型。示例基于 Python 3.14（`datetime.UTC` 与完整 ISO 8601 解析自 3.11 起可用，`utcnow()` 自 3.12 起正式弃用）。

本地钟表只反映某个地区的日历读数；要比较两条记录的先后顺序或计算经过时长，必须知道它们分别对应物理时间线上的哪一刻。

看一个直观例子：下面两条记录的本地钟面都是 `2025-11-02 01:30:00`，仅 UTC 偏移不同。统一换算到 UTC 后，它们其实相差整整 1 小时：

```python
from datetime import datetime, timezone

a = datetime.fromisoformat("2025-11-02T01:30:00-04:00")
b = datetime.fromisoformat("2025-11-02T01:30:00-05:00")
for t in (a, b):
    print(t.astimezone(timezone.utc).isoformat())
print("相差秒数:", (b - a).total_seconds())
```

输出：

```text
2025-11-02T05:30:00+00:00
2025-11-02T06:30:00+00:00
相差秒数: 3600.0
```

上述示例直接给出了固定偏移量；如果要安排未来每周某地上午 9 点的周期任务，则必须保存地区时区名（如 `"America/New_York"`），由该地区在对应日期的法定规则动态决定偏移量。

## `datetime` 核心类型与 Aware / Naive 模型 { #naive-aware }

### 四种不可变值对象与算术边界

`datetime` 模块的四个主要类型都是不可变且可哈希的值对象，算术运算会返回新实例：

| 类型 | 语义 | 构造示例 | 常见注意事项 |
| :--- | :--- | :--- | :--- |
| `datetime.date` | 纯公历日期（年、月、日） | `date(2026, 11, 26)`、`date.today()` | 适合生日、法定节假日、财务自然日 |
| `datetime.time` | 一天内的墙上时刻（微秒精度） | `time(14, 30, 0, tzinfo=...)` | 适合每日固定调度时刻（如每天 `09:30`） |
| `datetime.datetime` | 日期 + 时刻（可携带 `tzinfo`） | `datetime.now(UTC)` | `datetime` 继承自 `date`，`isinstance(dt, date)` 为 `True` |
| `datetime.timedelta` | 固定长度的时间跨度 | `timedelta(days=7, hours=2, minutes=30)` | 内部归一化存储 `days`、`seconds`、`microseconds` 三个字段 |

日常编码中，有两处极易疏忽的细节：

1. **区分纯 `date` 与 `datetime`**：由于 `datetime` 是 `date` 的子类，做运行时类型分派时如果先写 `isinstance(x, date)`，会把 `datetime` 也一并匹配进去。需要严格识别纯日期时，应先判断 `datetime` 或检查 `isinstance(x, date) and not isinstance(x, datetime)`（或 `type(x) is date`）。
2. **不要用 `td.seconds` 获取总秒数**：`timedelta` 内部把跨度拆为整数天 `days`（可为负）与不足一天的余数秒 `seconds`（始终在 `0..86399` 之间）。例如 `timedelta(days=1, hours=2, minutes=30).seconds` 等于 `9000`，而不是 `95400`。需要总秒数时一律调用方法 `td.total_seconds()`。

```python
from datetime import UTC, date, datetime, time, timedelta

d = date(2026, 11, 26)
t = time(21, 30, 0)
combined = datetime.combine(d, t, tzinfo=UTC)

print("isinstance(combined, date):", isinstance(combined, date))
print("纯 date 判断:", type(d) is date, type(combined) is date)

span = timedelta(days=1, hours=2, minutes=30)
print(f"days={span.days}, seconds={span.seconds}, total_seconds={span.total_seconds()}")
print("加上跨度:", (combined + span).isoformat())
```

输出：

```text
isinstance(combined, date): True
纯 date 判断: True False
days=1, seconds=9000, total_seconds=95400.0
加上跨度: 2026-11-28T00:00:00+00:00
```

### Naive 与 Aware 区分及 `utcnow()` 的弃用

Python 将 `datetime` 与 `time` 分为两类：

- **Naive（无时区感知）**：`dt.tzinfo is None`（或 `dt.tzinfo.utcoffset(dt) is None`），仅代表一个孤立的挂钟读数，无法唯一对应物理时间轴。
- **Aware（有时区感知）**：携带明确的 `tzinfo` 偏移规则，精确锚定唯一物理时刻。Python 禁止将 Naive 与 Aware 直接比较大小或相减，混算会直接抛出 `TypeError`。

自 Python 3.12 起，`datetime.utcnow()` 与 `datetime.utcfromtimestamp()` 被正式标记为弃用并触发 `DeprecationWarning`（计划在后续版本移除）。根源在于它们虽然名字带 `utc`，返回的却是 `tzinfo=None` 的 Naive 对象；而 Python 规定 `.timestamp()` 和 `.astimezone()` 会把 Naive 对象按**当前操作系统本地时区**解析。于是，在东八区（`UTC+8`）机器上调用 `datetime.utcnow().timestamp()`，算出的时间戳会比真实此刻倒退整整 8 小时（28,800 秒）。

```mermaid
flowchart LR
    subgraph Wrong["已弃用写法"]
        W1["datetime.utcnow() 返回 Naive"] --> W2["调用 .timestamp()"]
        W2 --> W3["按本地时区解析，产生 8 小时偏差"]
    end

    subgraph Right["推荐流程"]
        R1["入口获取 datetime.now(UTC)"] --> R2["存储与计算全程保持 Aware UTC"]
        R2 --> R3["展示或按日历切分时 .astimezone(ZoneInfo(...))"]
    end
```

工程上的通用做法是：

- 获取当前时刻统一使用 `datetime.now(UTC)`（`from datetime import UTC`，Python 3.11+ 等价于 `timezone.utc`）；
- 数据库持久化（如 PostgreSQL `TIMESTAMPTZ` 或 UTC 纪元数）、接口传输、后台队列与日志统一保存 Aware UTC，仅在面向用户展示或按特定地区自然日切分账单的边界处再转换为目标地区时区。

```python
from datetime import UTC, datetime, timezone

print("UTC is timezone.utc:", UTC is timezone.utc)
now_utc = datetime.now(UTC)
print("当前 UTC:", now_utc.isoformat(timespec="seconds"))

naive_dt = datetime(2026, 11, 26, 12, 0, 0)
try:
    _ = now_utc - naive_dt
except TypeError as exc:
    print("混算报错:", exc)
```

输出（时间戳随当前系统时刻变化）：

```text
UTC is timezone.utc: True
当前 UTC: 2026-12-16T05:36:22+00:00
混算报错: can't subtract offset-naive and offset-aware datetimes
```

## 地区时区与夏令时：`zoneinfo` { #zoneinfopep-615 }

### IANA 时区名与跨平台 `tzdata` 依赖

Python 3.9 起引入标准库 `zoneinfo`（PEP 615），完整实现了 PEP 495 规范，可直接传给 `datetime(...)` 构造器和 `.astimezone()`，不再需要早期第三方库 `pytz` 专有的 `.localize()` 与 `.normalize()`（直接把 `pytz` 时区传给 `datetime()` 曾导致上海时区出现 1900 年地方平时 `+08:06` 的历史问题）。

使用 `ZoneInfo` 时注意两点：

- **使用标准 IANA 地理标识**：例如 `"Asia/Shanghai"`、`"Asia/Tokyo"`、`"America/New_York"`、`"Europe/London"`、`"UTC"`。不要用固定偏移 `timezone(timedelta(hours=-5))` 替代纽约时区，否则无法自动处理冬令时（`UTC-5`）与夏令时（`UTC-4`）切换及历史法定时间变更。
- **跨平台打包时声明 `tzdata` 依赖**：`zoneinfo` 默认读取操作系统内置的时区库（Linux/macOS 下的 `/usr/share/zoneinfo`），但 Windows 和精简容器镜像（如 Alpine、Distroless）通常没有系统时区文件。在项目依赖中加入官方纯数据包 `tzdata` 后，系统目录缺失时 `zoneinfo` 会自动回退加载该包，避免抛出 `ZoneInfoNotFoundError`。

### `.astimezone(tz)` 与 `.replace(tzinfo=tz)` 的区别

这两个方法极易混淆，二者的语义截然不同：

| 方法 | 挂钟读数（年月日时分秒） | 底层物理时刻（Timestamp） | 适用场景 |
| :--- | :--- | :--- | :--- |
| `dt.astimezone(target_tz)` | 按时差自动换算 | 保持不变 | 将已有 Aware 时间转换到另一个时区显示 |
| `dt.replace(tzinfo=target_tz)` | 原样不变 | 改变（或首次赋予物理时刻） | 仅用于为原本就表示该时区挂钟时间的 Naive 输入补上时区 |

```python
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo("Asia/Shanghai")
NEW_YORK = ZoneInfo("America/New_York")

utc_event = datetime(2026, 11, 26, 14, 0, 0, tzinfo=UTC)

# 1. astimezone 保持同一瞬间，换算挂钟显示
cn_event = utc_event.astimezone(SHANGHAI)
ny_event = utc_event.astimezone(NEW_YORK)
print("上海:", cn_event.isoformat(), "| 纽约:", ny_event.isoformat())
print("三者同一时刻:", utc_event == cn_event == ny_event)

# 2. 对 Aware 对象误用 replace 会篡改物理时刻（变成北京时间 14:00，早了 8 小时）
wrong_cn = utc_event.replace(tzinfo=SHANGHAI)
print("误用 replace 偏差秒数:", (utc_event - wrong_cn).total_seconds())

# 3. replace 的正确用法：给已知为北京时间的 Naive 表单输入绑定时区
bound_cn = datetime(2026, 11, 26, 22, 0, 0).replace(tzinfo=SHANGHAI)
print("绑定后与 UTC 相等:", bound_cn == utc_event)
```

输出：

```text
上海: 2026-11-26T22:00:00+08:00 | 纽约: 2026-11-26T09:00:00-05:00
三者同一时刻: True
误用 replace 偏差秒数: 28800.0
绑定后与 UTC 相等: True
```

### 夏令时切换：消失时间（Gap）与重叠时间（`fold`）

中国大陆自 1992 年起不再实行夏令时（全年 `UTC+8`），但北美与欧洲每年有两次时钟跳变。以美国东部 `ZoneInfo("America/New_York")` 在 2026 年的切换为例：

1. **春季拨快（消失时间 Gap）**：2026-03-08 凌晨 `01:59:59`（EST，`UTC-5`）的下一秒直接跳到 `03:00:00`（EDT，`UTC-4`），当地挂钟根本不存在 `02:00..02:59` 这一小时。
2. **秋季回拨（重叠时间 Ambiguous Time）**：2026-11-01 凌晨 `01:59:59`（EDT，`UTC-4`）的下一秒拨回 `01:00:00`（EST，`UTC-5`），`01:00..01:59` 重复经历两次。Python 通过 `fold` 属性（PEP 495）消除歧义：
   - `fold=0`（默认）：表示第一次经过该挂钟时刻（仍为夏令时 EDT，`UTC-4`）；
   - `fold=1`：表示回拨后第二次经过该挂钟时刻（已进入冬令时 EST，`UTC-5`，比 `fold=0` 晚 3600 秒）。

> 在 Python 中，对**同一个 `ZoneInfo` 对象**下的 Aware 实例直接做加减（`dt + timedelta(...)` 或 `dt2 - dt1`），遵循的是**本地挂钟算术**而非物理时间线算术。例如对同一时区的 `fold=1` 与 `fold=0` 直接相减会得到 `0:00:00`。若要计算真实流逝的物理秒数或推算“物理时间 2 小时之后”，必须先把参与运算的 `datetime` 转换到 `UTC` 完成加减，再按需 `.astimezone(tz)` 转回本地时区。

```python
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")

# 1. 秋季重叠时间：fold=0 (EDT) vs fold=1 (EST)
t0 = datetime(2026, 11, 1, 1, 30, tzinfo=NY, fold=0)
t1 = datetime(2026, 11, 1, 1, 30, tzinfo=NY, fold=1)
print("fold=0:", t0.tzname(), t0.utcoffset(), "-> UTC:", t0.astimezone(UTC).isoformat())
print("fold=1:", t1.tzname(), t1.utcoffset(), "-> UTC:", t1.astimezone(UTC).isoformat())
print("同 tz 直接相减:", t1 - t0, "| 转 UTC 后相减:", t1.astimezone(UTC) - t0.astimezone(UTC))

# 2. 春季消失时间（Gap）往返检测
non_existent = datetime(2026, 3, 8, 2, 30, tzinfo=NY)
roundtrip = non_existent.astimezone(UTC).astimezone(NY)
print("Gap 往返变化:", non_existent.isoformat(), "->", roundtrip.isoformat())

# 3. 跨越春季拨快点的物理时间加法：01:30 EST 真实流逝 2 小时后是 04:30 EDT
before_spring = datetime(2026, 3, 8, 1, 30, tzinfo=NY)
real_2h_later = (before_spring.astimezone(UTC) + timedelta(hours=2)).astimezone(NY)
print("真实 2 小时后:", real_2h_later.isoformat(), real_2h_later.tzname())
```

输出：

```text
fold=0: EDT -1 day, 20:00:00 -> UTC: 2026-11-01T05:30:00+00:00
fold=1: EST -1 day, 19:00:00 -> UTC: 2026-11-01T06:30:00+00:00
同 tz 直接相减: 0:00:00 | 转 UTC 后相减: 1:00:00
Gap 往返变化: 2026-03-08T02:30:00-05:00 -> 2026-03-08T03:30:00-04:00
真实 2 小时后: 2026-03-08T04:30:00-04:00 EDT
```

## 序列化、格式化与日历计算 { #iso-8601 }

### Unix 时间戳与 ISO 8601

数据交换时要么明确时间戳单位（秒/毫秒/微秒），要么使用带时区偏移的 ISO 8601 字符串：

- **时间戳互转**：`aware_dt.timestamp()` 返回自 `1970-01-01T00:00:00Z` 起的浮点秒数；反序列化时务必调用 `datetime.fromtimestamp(ts, tz=UTC)`（或目标 `ZoneInfo`）。如果省略 `tz`，结果会变成依赖宿主 `TZ` 环境变量的本地 Naive 对象。
- **ISO 8601 解析与输出**：自 Python 3.11 起，`datetime.fromisoformat()` 已升级为完整的 ISO 8601 解析器，原生支持末尾 `'Z'`（如 JavaScript `Date.toISOString()` 的输出）、紧凑写法（`'20261126T134500Z'`）以及任意位小数秒，且 C 层解析速度远快于 `strptime`。输出时可用 `dt.isoformat(timespec="seconds" | "milliseconds")` 精确控制粒度。

```python
from datetime import UTC, datetime

epoch_sec = 1_795_700_000.5
dt_utc = datetime.fromtimestamp(epoch_sec, tz=UTC)
print("时间戳还原:", dt_utc.isoformat(), "| 还原相等:", dt_utc.timestamp() == epoch_sec)

parsed_z = datetime.fromisoformat("2026-11-26T13:45:30.125Z")
parsed_offset = datetime.fromisoformat("2026-11-26T21:45:30.125+08:00")
print("Z 与 +08:00 同一时刻:", parsed_z == parsed_offset)
print("毫秒精度输出:", parsed_z.isoformat(timespec="milliseconds"))
```

输出：

```text
时间戳还原: 2026-11-26T13:33:20.500000+00:00 | 还原相等: True
Z 与 +08:00 同一时刻: True
毫秒精度输出: 2026-11-26T13:45:30.125+00:00
```

### `strftime` 与 `strptime` 常用格式符

对接非 ISO 8601 的日志、外部报文或报表时，使用 `dt.strftime(fmt)` 和 `datetime.strptime(text, fmt)`：

| 格式符 | 含义与范围 | 示例 | 容易混淆之处 |
| :--- | :--- | :--- | :--- |
| `%Y` | 四位公历年份 | `2026` | 跨年 ISO 周历请配 `%G` 而非 `%Y` |
| `%m` | 补零两位月份（`01..12`） | `11` | 注意与分钟 `%M` 的大小写区别 |
| `%d` | 补零两位日期（`01..31`） | `26` | — |
| `%H` | 24 小时制小时（`00..23`） | `21` | 切勿误写为 12 小时制 `%I`（`01..12`） |
| `%M` | 补零两位分钟（`00..59`） | `38` | — |
| `%S` | 补零两位秒数（`00..59`） | `05` | — |
| `%f` | 6 位微秒（`000000..999999`） | `125000` | `strptime` 可自动解析不足 6 位的小数秒（如 3 位毫秒） |
| `%z` | UTC 偏移量（`+HHMM` / `+HH:MM`） | `+0800` | `strptime` 的 `%z` 同时接受 `+0800`、`+08:00` 与 `Z` |
| `%G-%V-%u` | ISO 周历年 - 周数(`01..53`) - 星期(`1..7`) | `2026-48-4` | 年末年初按周汇总必须用 `%G` |

> `%b` / `%a` 等英文缩写依赖当前进程的 C Locale 设置，在协议解析中尽量使用纯数字格式。此外，自 Python 3.13 起，用 `strptime` 解析含月日但不含年份的字符串（如 `"02-29"`）会发出 `DeprecationWarning`（因默认年份 1900 非闰年，解析 2 月 29 日会失败），解析前应显式补齐年份。

```python
from datetime import datetime

numeric_ts = "2026-11-26 21:38:05 +08:00"
dt = datetime.strptime(numeric_ts, "%Y-%m-%d %H:%M:%S %z")
print("解析结果:", dt.isoformat(), "| 偏移秒数:", dt.utcoffset().total_seconds())
print("自定义格式:", dt.strftime("%Y/%m/%d %H:%M:%S"))
```

输出：

```text
解析结果: 2026-11-26T21:38:05+08:00 | 偏移秒数: 28800.0
自定义格式: 2026/11/26 21:38:05
```

### `calendar` 模块的闰年与月末计算

由于公历每月天数在 28 到 31 天之间浮动，`timedelta` 不提供 `months=` 或 `years=` 参数，也不能简单用 30 天代替一个月。涉及闰年与月末边界时使用标准库 `calendar`：

- `calendar.isleap(year)`：判断闰年（四年一闰、百年不闰、四百年再闰）。
- `calendar.leapdays(y1, y2)`：返回左闭右开区间 `[y1, y2)` 内的闰年个数。
- `calendar.monthrange(year, month)`：返回 `(first_weekday, num_days)`，第一项为当月 1 日星期几（`0` 表示周一，`6` 表示周日），第二项为该月总天数。

```python
import calendar
from datetime import date

print("2024 闰年:", calendar.isleap(2024), "| 2026 闰年:", calendar.isleap(2026))
print("[2020, 2026) 闰年数:", calendar.leapdays(2020, 2026))


def end_of_month(d: date) -> date:
    _, last_day = calendar.monthrange(d.year, d.month)
    return d.replace(day=last_day)


print("2026-02 月末:", end_of_month(date(2026, 2, 10)))
print("2024-02 月末:", end_of_month(date(2024, 2, 10)))
```

输出：

```text
2024 闰年: True | 2026 闰年: False
[2020, 2026) 闰年数: 2
2026-02 月末: 2026-02-28
2024-02 月末: 2024-02-29
```

## 耗时测量与单调时钟：`time` { #time }

记录业务事件的发生时间使用带时区的 `datetime`；而测量代码执行耗时、控制超时截止时间或做限流计算时，应根据是否单调、是否计入阻塞等待来选择 `time` 模块的时钟源：

| 时钟函数（及 `_ns` 纳秒版） | 单调不回退 | 包含 `sleep` / I/O 等待 | 零点基准 | 适用场景 |
| :--- | :---: | :---: | :--- | :--- |
| `time.time()` / `time_ns()` | 否（受校时影响） | 是 | Unix Epoch（`1970-01-01Z`） | 获取现实日历时间戳；不要用于测耗时或设超时 |
| `time.monotonic()` / `monotonic_ns()` | 是 | 是 | 未定义（仅差值有意义） | 超时控制（Deadline）、任务调度、限流器、缓存 TTL |
| `time.perf_counter()` / `perf_counter_ns()` | 是 | 是 | 未定义（仅差值有意义） | 微基准测试、接口与查询端到端耗时统计 |
| `time.process_time()` / `process_time_ns()` | 是 | 否（仅 CPU 周期） | 进程启动累计 CPU 时间 | 纯算法 CPU 开销评估，排除 `sleep` 与网络阻塞 |

四类时钟都提供对应的 `_ns()` 整数版本（Python 3.7+）。由于 64 位 `float` 只有 53 bit 有效尾数，在大时间戳上直接返回浮点数会丢失纳秒低位精度；使用 `_ns()` 返回的任意精度 `int`（`1 ms = 1_000_000 ns`，`1 s = 1_000_000_000 ns`）可以消除浮点舍入误差。

下面同时执行一段纯 CPU 运算和 30 毫秒 `sleep`，对比 `perf_counter_ns` 与 `process_time_ns` 的读数差异：

```python
import time

wall_start = time.perf_counter_ns()
cpu_start = time.process_time_ns()

checksum = sum(i * i for i in range(50_000))
time.sleep(0.03)  # 阻塞挂起 30 ms，线程让出 CPU

wall_ms = (time.perf_counter_ns() - wall_start) / 1_000_000
cpu_ms = (time.process_time_ns() - cpu_start) / 1_000_000
print(f"checksum={checksum} | 端到端耗时: {wall_ms:.2f} ms | 纯 CPU 耗时: {cpu_ms:.2f} ms")
```

输出（因宿主机负载略有波动）：

```text
checksum=41665416675000 | 端到端耗时: 33.42 ms | 纯 CPU 耗时: 2.18 ms
```

可以看到端到端耗时包含了 30 ms 的 `sleep` 等待，而 `process_time_ns` 只统计了进程实际占用 CPU 的时间。

## 习题

??? question "习题 1：实现夏令时本地时间状态诊断器 `classify_local_time`"

    编写函数 `classify_local_time(naive_dt: datetime, tz: ZoneInfo) -> str`，判断用户输入的本地无时区时间 `naive_dt` 在指定时区 `tz` 中属于哪种状态：

    1. `"nonexistent"`：落在春季拨快形成的消失时间窗口（Gap）内；
    2. `"ambiguous"`：落在秋季回拨形成的重叠时间窗口内（同一挂钟时间出现两次）；
    3. `"normal"`：常规唯一合法时刻。

    ??? note "参考解答"

        按 PEP 495 的判别方法：先以 `fold=0` 绑定时区并经由 UTC 往返转换回 `tz`，如果挂钟读数不再等于原 `naive_dt`，说明落在消失区间；否则比较 `fold=0` 与 `fold=1` 的 `utcoffset()`，两者不同即表示重叠时间。

        ```python
        from datetime import UTC, datetime
        from zoneinfo import ZoneInfo


        def classify_local_time(naive_dt: datetime, tz: ZoneInfo) -> str:
            if naive_dt.tzinfo is not None:
                raise ValueError("Expected a naive datetime")

            dt0 = naive_dt.replace(tzinfo=tz, fold=0)
            dt1 = naive_dt.replace(tzinfo=tz, fold=1)

            roundtrip = dt0.astimezone(UTC).astimezone(tz)
            if roundtrip.replace(tzinfo=None) != naive_dt:
                return "nonexistent"
            if dt0.utcoffset() != dt1.utcoffset():
                return "ambiguous"
            return "normal"


        ny = ZoneInfo("America/New_York")
        sh = ZoneInfo("Asia/Shanghai")
        cases = [
            (datetime(2026, 3, 8, 2, 30), ny),
            (datetime(2026, 11, 1, 1, 30), ny),
            (datetime(2026, 6, 15, 10, 0), ny),
            (datetime(2026, 3, 8, 2, 30), sh),
        ]
        for dt, tz in cases:
            print(dt, tz.key, "->", classify_local_time(dt, tz))
        ```

        输出：

        ```text
        2026-03-08 02:30:00 America/New_York -> nonexistent
        2026-11-01 01:30:00 America/New_York -> ambiguous
        2026-06-15 10:00:00 America/New_York -> normal
        2026-03-08 02:30:00 Asia/Shanghai -> normal
        ```

??? question "习题 2：实现跨年安全的自然月加减函数 `add_months`"

    订阅扣款系统需要计算“基准日期增减 `months` 个自然月”后的日期，当原日期的日号超出目标月最大天数时（例如 `2026-01-31` 加 1 个月），应自动钳位到目标月最后一天（`2026-02-28`）。

    请仅用标准库编写 `add_months(base: date, months: int) -> date`，支持正数、零和负数跨多年偏移。

    ??? note "参考解答"

        把 `(year, month)` 换算成 0 起始的总月份序号，加上 `months` 后通过 `divmod(total_month_idx, 12)` 一次算出目标年份和月份（对负数跨年同样成立），再用 `calendar.monthrange` 将日号钳位到目标月天数上限。

        ```python
        import calendar
        from datetime import date


        def add_months(base: date, months: int) -> date:
            total_month_idx = base.year * 12 + (base.month - 1) + months
            target_year, rem_month = divmod(total_month_idx, 12)
            target_month = rem_month + 1
            _, max_day = calendar.monthrange(target_year, target_month)
            return date(target_year, target_month, min(base.day, max_day))


        samples = [
            (date(2026, 1, 31), 1),
            (date(2024, 1, 31), 1),
            (date(2026, 11, 15), 3),
            (date(2026, 3, 31), -1),
            (date(2026, 1, 10), -13),
        ]
        for base, offset in samples:
            print(f"{base} + ({offset:+d}m) = {add_months(base, offset)}")
        ```

        输出：

        ```text
        2026-01-31 + (+1m) = 2026-02-28
        2024-01-31 + (+1m) = 2024-02-29
        2026-11-15 + (+3m) = 2027-02-15
        2026-03-31 + (-1m) = 2026-02-28
        2026-01-10 + (-13m) = 2024-12-10
        ```

??? question "习题 3：基于 `time.monotonic_ns` 与可注入时钟实现令牌桶限流器"

    实现单机内存令牌桶类 `TokenBucket`：

    - `__init__(self, rate_per_sec: float, capacity: float, clock_ns=time.monotonic_ns)`：每秒补充 `rate_per_sec` 个令牌，最大容量为 `capacity`（初始满桶）；默认使用 `time.monotonic_ns` 抵御系统校时，同时允许传入自定义 `clock_ns` 便于确定性测试；
    - `allow(self, cost: float = 1.0) -> bool`：先按流逝的单调纳秒数线性补充令牌（不超过 `capacity`），余额足够则扣减并返回 `True`，否则不扣减直接返回 `False`。

    ??? note "参考解答"

        把时钟源作为可注入参数后，生产环境默认受单调时钟保护，测试时只需手动递增虚拟纳秒计数即可验证限流恢复逻辑，无需调用 `time.sleep`。

        ```python
        from collections.abc import Callable
        import time


        class TokenBucket:
            def __init__(
                self,
                rate_per_sec: float,
                capacity: float,
                clock_ns: Callable[[], int] = time.monotonic_ns,
            ) -> None:
                if rate_per_sec <= 0 or capacity <= 0:
                    raise ValueError("rate_per_sec and capacity must be positive")
                self._rate = rate_per_sec
                self._capacity = float(capacity)
                self._tokens = float(capacity)
                self._clock_ns = clock_ns
                self._last_ns = self._clock_ns()

            def allow(self, cost: float = 1.0) -> bool:
                now_ns = self._clock_ns()
                elapsed_sec = max(0, now_ns - self._last_ns) / 1_000_000_000
                self._last_ns = now_ns

                self._tokens = min(self._capacity, self._tokens + elapsed_sec * self._rate)
                if self._tokens >= cost:
                    self._tokens -= cost
                    return True
                return False


        fake_now = [1_000_000_000]
        bucket = TokenBucket(rate_per_sec=2.0, capacity=3.0, clock_ns=lambda: fake_now[0])
        print("初始连续 4 次:", [bucket.allow() for _ in range(4)])

        fake_now[0] += 500_000_000  # 推进 0.5 秒，补充 1 个令牌
        print("0.5 秒后连续 2 次:", [bucket.allow() for _ in range(2)])
        ```

        输出：

        ```text
        初始连续 4 次: [True, True, True, False]
        0.5 秒后连续 2 次: [True, False]
        ```

## 参考资料

- [datetime — Basic date and time types](https://docs.python.org/3/library/datetime.html)
- [zoneinfo — IANA time zone support](https://docs.python.org/3/library/zoneinfo.html)
- [calendar — General calendar-related functions](https://docs.python.org/3/library/calendar.html)
- [time — Time access and conversions](https://docs.python.org/3/library/time.html)
- [PEP 495 – Local Time Disambiguation](https://peps.python.org/pep-0495/)
- [PEP 615 – Support for the IANA Time Zone Database in the Standard Library](https://peps.python.org/pep-0615/)
