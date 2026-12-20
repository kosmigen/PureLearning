# 日期时间与正则表达式

本文介绍 Java 标准库处理日期时间与模式匹配的核心工具，涵盖传统 `Date`/`Calendar` 的设计缺陷、`java.time`（JSR-310）类型体系与夏令时边界、`DateTimeFormatter` 的严格解析机制，以及 `java.util.regex` 的预编译、命名捕获组与 NFA 回溯防护。示例基于 JDK 21 LTS（`Matcher.results()` 自 JDK 9 起可用，`Pattern.namedGroups()` 自 JDK 20 起提供）。

时间计算与文本解析往往在边界输入上暴露隐蔽缺陷：跨夏令时的一天既可能是 23 小时也可能是 25 小时，而符合数字位数的日期字符串也未必代表真实存在的日历日期。下面从时间模型与正则引擎机制两方面依次展开。

## 从遗留日期 API 迁移到 `java.time`

### `Date`、`Calendar` 与 `SimpleDateFormat` 的设计缺陷

在维护早期代码或对接遗留接口时，仍然会遇到 `java.util.Date`、`Calendar` 与 `SimpleDateFormat`。这组早期 API 存在多处结构性缺陷：

1. **可变性破坏封装**：`Date` 与 `Calendar` 都是可变对象。领域对象如果把内部 `Date` 引用直接返回给调用方，外部执行 `setTime(...)` 就会篡改原对象状态，调用边界不得不处处做防御性拷贝。
2. **反直觉的字段偏移与命名**：`Date` 内部保存的实际上是自 `1970-01-01T00:00:00Z` 起的毫秒时间戳，却被命名为“日期”。其已废弃构造器的年份从 `1900` 开始偏移，月份从 `0` 开始编号（`0` 代表一月），很容易引入 1 个月的偏差。
3. **隐式依赖默认时区**：`Date.toString()` 会自动按 JVM 默认时区格式化输出，容易让人误以为 `Date` 对象内部携带了时区信息。
4. **`SimpleDateFormat` 线程不安全**：父类 `DateFormat` 内部维护着可变字段 `protected Calendar calendar`。多线程并发复用同一个 `SimpleDateFormat` 实例调用 `format()` 或 `parse()` 时，线程 A 执行 `calendar.setTime(dateA)` 后尚未读完字段，线程 B 就可能执行 `calendar.setTime(dateB)` 覆盖内部状态，导致静默输出错误日期，或者直接抛出 `NumberFormatException`、`ArrayIndexOutOfBoundsException`。

```java title="LegacyDatePitfallDemo.java"
import java.util.Calendar;
import java.util.Date;

public class LegacyDatePitfallDemo {
    @SuppressWarnings("deprecation")
    public static void main(String[] args) {
        // 1. Date 构造器年份从 1900 偏移、月份从 0 开始
        Date legacy = new Date(2025 - 1900, Calendar.MARCH, 15);
        System.out.println("Date year field : " + legacy.getYear() + " (month=" + legacy.getMonth() + ")");

        // 2. Date 是可变对象，外部持有引用即可修改内部状态
        Date alias = legacy;
        alias.setTime(0L);
        System.out.println("Mutated epoch ms: " + legacy.getTime());
    }
}
```

输出：

```text
Date year field : 125 (month=2)
Mutated epoch ms: 0
```

在必须兼容遗留签名而暂时无法移除 `SimpleDateFormat` 的代码中，只能通过每次新建实例或 `ThreadLocal<SimpleDateFormat>` 隔离线程状态。新编写的代码应直接使用 `java.time.format.DateTimeFormatter`，它是不可变对象，可以直接声明为 `static final` 在线程间安全共享。

### JSR-310（`java.time`）的核心设计

JDK 8 引入的 `java.time`（JSR-310）围绕不可变值语义和清晰的领域边界重构了时间处理能力：

- **全面不可变**：所有核心时间类型与格式化器都是 `final` 不可变对象，每次加减或字段调整都返回新实例，无需同步即可跨线程安全共享。
- **机器时间与人类日历分离**：机器时间线统一由连续的 UTC 瞬时点 `Instant` 表达；人类日历则按业务语义拆分为无时区本地日期时间、固定偏移日期时间以及带完整 IANA 时区规则的日期时间。
- **显式时钟抽象**：通过 `java.time.Clock` 抽象当前时间来源。业务组件注入 `Clock` 后，单元测试可以直接传入 `Clock.fixed(...)` 获得可重复的确定性结果，避免直接调用 `Instant.now()` 导致时间逻辑难以测试。

与旧 API 互操作时，建议只在系统边界层做一次性转换：`Date.toInstant()` / `Date.from(instant)`，以及 `Calendar.toInstant()` / `GregorianCalendar.from(zonedDateTime)`。

## `java.time` 核心类型与转换关系

### 核心类型对比与选型

| 类型 | 内部表示 | 是否含偏移或时区 | 典型工程场景 |
| :--- | :--- | :--- | :--- |
| `Instant` | 秒（`long`）+ 纳秒（`int`），UTC 时间线 | 隐含 UTC（`Z`） | 事件时间戳、审计日志、过期截止时刻、缓存 TTL |
| `LocalDate` | 年、月、日 | 无 | 生日、账单日、节假日、自然日统计 |
| `LocalTime` | 时、分、秒、纳秒 | 无 | 每日营业起止时间、定时提醒挂钟时刻 |
| `LocalDateTime` | `LocalDate` + `LocalTime` | 无 | 仅在单一约定语境下的本地展示时间；不适合跨时区表达同一物理瞬间 |
| `OffsetDateTime` | `LocalDateTime` + `ZoneOffset`（如 `+08:00`） | 固定偏移，无夏令时规则 | REST/JSON 接口传输、数据库 `TIMESTAMP WITH TIME ZONE` 映射 |
| `ZonedDateTime` | `LocalDateTime` + `ZoneOffset` + `ZoneId`（如 `Asia/Shanghai`） | 完整 IANA 时区与夏令时规则 | 跨时区日程排期、需要按当地夏令时推算未来挂钟时刻的场景 |

选择时区标识时需要区分 `ZoneOffset` 与 `ZoneId`：

- `ZoneOffset`（如 `ZoneOffset.UTC`、`ZoneOffset.ofHours(8)`）只记录相对 UTC 的静态偏移量，不包含历史或未来的夏令时切换规则。
- `ZoneId`（如 `ZoneId.of("America/New_York")`）引用完整的 IANA 时区数据库（tzdata），能够查出某地在任意年份的实际偏移量与夏令时切换点。

### 类型间转换路径

```mermaid
flowchart LR
    I["Instant (UTC 时间戳)"] -->|"atZone(ZoneId)"| Z["ZonedDateTime (带时区规则)"]
    I -->|"atOffset(ZoneOffset)"| O["OffsetDateTime (带固定偏移)"]
    Z -->|"toInstant()"| I
    O -->|"toInstant()"| I
    Z -->|"toOffsetDateTime()"| O
    Z -->|"toLocalDateTime()"| LDT["LocalDateTime (无时区)"]
    O -->|"toLocalDateTime()"| LDT
    LDT -->|"atZone(ZoneId)"| Z
    LDT -->|"atOffset(ZoneOffset)"| O
    LDT -->|"toLocalDate() / toLocalTime()"| LD["LocalDate / LocalTime"]
```

下面的示例演示如何借助固定 `Clock` 生成 `Instant`，并在多时区挂钟时间、固定偏移时间以及日历调节器之间转换：

```java title="DateTimeCoreDemo.java"
import java.time.Clock;
import java.time.DayOfWeek;
import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.LocalTime;
import java.time.OffsetDateTime;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.time.ZonedDateTime;
import java.time.temporal.TemporalAdjusters;

public class DateTimeCoreDemo {
    public static void main(String[] args) {
        // 1. 固定时钟保证测试与示例输出确定
        Clock fixedClock = Clock.fixed(Instant.parse("2025-06-15T08:30:00Z"), ZoneOffset.UTC);
        Instant now = Instant.now(fixedClock);

        // 2. 机器时间戳转换为不同时区的挂钟时间
        ZoneId shanghai = ZoneId.of("Asia/Shanghai");
        ZoneId newYork = ZoneId.of("America/New_York");
        ZonedDateTime shanghaiTime = now.atZone(shanghai);
        ZonedDateTime newYorkTime = now.atZone(newYork);
        OffsetDateTime apiTimestamp = now.atOffset(ZoneOffset.ofHours(8));

        // 3. 不可变算术与日期调节器
        LocalDate invoiceDate = LocalDate.of(2025, 1, 31);
        LocalDate nextMonth = invoiceDate.plusMonths(1);
        LocalDate nextMonday = invoiceDate.with(TemporalAdjusters.next(DayOfWeek.MONDAY));
        LocalDateTime meeting = LocalDateTime.of(invoiceDate, LocalTime.of(14, 0));

        System.out.println("Instant (UTC)  : " + now);
        System.out.println("Shanghai       : " + shanghaiTime);
        System.out.println("New York       : " + newYorkTime);
        System.out.println("OffsetDateTime : " + apiTimestamp);
        System.out.println("Same instant?  : " + shanghaiTime.toInstant().equals(newYorkTime.toInstant()));
        System.out.println("1/31 + 1 month : " + nextMonth);
        System.out.println("Next Monday    : " + nextMonday);
        System.out.println("Meeting (local): " + meeting);
    }
}
```

输出：

```text
Instant (UTC)  : 2025-06-15T08:30:00Z
Shanghai       : 2025-06-15T16:30+08:00[Asia/Shanghai]
New York       : 2025-06-15T04:30-04:00[America/New_York]
OffsetDateTime : 2025-06-15T16:30+08:00
Same instant?  : true
1/31 + 1 month : 2025-02-28
Next Monday    : 2025-02-03
Meeting (local): 2025-01-31T14:00
```

`LocalDate.of(2025, 1, 31).plusMonths(1)` 会自动钳位到当月最后一天 `2025-02-28`，不会溢出到 3 月。

此外，两个处于不同时区的 `ZonedDateTime` 只要源自同一 `Instant`，调用 `toInstant().equals(...)` 或 `isEqual(...)` 都会返回 `true`；但直接调用 `shanghaiTime.equals(newYorkTime)` 会返回 `false`，因为 `ZonedDateTime.equals` 同时比较本地时间、偏移量和 `ZoneId`。判断先后顺序或同一瞬间应使用 `isEqual`、`isBefore`、`isAfter` 或统一转为 `Instant`。

## 时间间隔：`Duration`、`Period` 与夏令时边界

### `Duration`、`Period` 与 `ChronoUnit` 的分工

| 抽象 | 计量基准 | 内部字段 | 适用对象 | 典型用途 |
| :--- | :--- | :--- | :--- | :--- |
| `Duration` | 机器时间（精确物理时长） | `long seconds` + `int nanos` | `Instant`、`LocalTime`、`LocalDateTime`、`ZonedDateTime` | 超时控制、耗时统计、固定 24 小时延迟 |
| `Period` | 人类日历概念 | `int years`、`int months`、`int days` | `LocalDate`、`LocalDateTime`、`ZonedDateTime` | 会员按月续费、按“次日 9 点”排期 |
| `ChronoUnit.between` | 单一单位总数 | 返回 `long` | 所有兼容 `Temporal` | 计算两个日期相差的总天数、总小时数 |

涉及“天”的间隔计算时，有两处容易混淆的语义：

1. **`Period.between(start, end).getDays()` 不是总天数**：`Period.between(2025-01-01, 2025-03-05)` 的结果是 `P2M4D`（2 个月零 4 天），`getDays()` 只取其中的“日”分量 `4`，而不是总天数 `63`。统计总天数应调用 `ChronoUnit.DAYS.between(start, end)`。
2. **跨夏令时场景下的 `Period.ofDays(1)` 与 `Duration.ofDays(1)`**：
   - `zdt.plus(Period.ofDays(1))` 表示日历上的“明天同一挂钟时刻”（例如次日 `09:00`）。在春季拨快 1 小时的夏令时切换日实际只经过 **23 小时**，在秋季拨慢 1 小时日则经过 **25 小时**。
   - `zdt.plus(Duration.ofDays(1))` 严格沿物理时间线推进 **24 小时**（86,400 秒）。跨越春季夏令时切换后，本地挂钟会顺延为 `10:00`。

### 夏令时跳变与重复时刻处理

使用 `ZonedDateTime.of(localDateTime, zoneId)` 将无时区挂钟时间绑定到实行夏令时的地区时，切换窗口会产生两类特殊时刻：

- **春季跳变（Gap / 缺失时刻）**：时钟向前拨快 1 小时，本地表盘上有一整小时从未出现过（例如 `America/New_York` 在 `2025-03-09` 的 `02:00` 直接跳至 `03:00`）。传入不存在的 `02:30` 时，`ZonedDateTime.of` 会按跳变跨度向前推进至 `03:30-04:00`。
- **秋季回拨（Overlap / 重复时刻）**：时钟向后拨慢 1 小时，同一本地挂钟时刻会在当天出现两次（例如 `America/New_York` 在 `2025-11-02` 的 `01:30` 先经历夏令时 `-04:00`，一小时后再次经历标准时 `-05:00`）。`ZonedDateTime.of` 默认选取较早偏移（`withEarlierOffsetAtOverlap()`）；如果业务需要第二次出现的时刻，应显式调用 `withLaterOffsetAtOverlap()`。

```java title="DurationPeriodDstDemo.java"
import java.time.Duration;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.Period;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.time.temporal.ChronoUnit;

public class DurationPeriodDstDemo {
    public static void main(String[] args) {
        // 1. Period.getDays() 只返回“日”字段，不是总天数
        LocalDate start = LocalDate.of(2025, 1, 1);
        LocalDate end = LocalDate.of(2025, 3, 5);
        Period period = Period.between(start, end);
        long totalDays = ChronoUnit.DAYS.between(start, end);

        System.out.println("Period         : " + period);
        System.out.println("period.getDays : " + period.getDays());
        System.out.println("total days     : " + totalDays);

        // 2. 跨夏令时：Period.ofDays(1) 保持挂钟时刻，Duration.ofDays(1) 严格加 24 小时
        ZoneId ny = ZoneId.of("America/New_York");
        ZonedDateTime beforeSpringDst = ZonedDateTime.of(2025, 3, 8, 9, 0, 0, 0, ny);
        ZonedDateTime plusPeriod = beforeSpringDst.plus(Period.ofDays(1));
        ZonedDateTime plusDuration = beforeSpringDst.plus(Duration.ofDays(1));

        System.out.println("Before DST     : " + beforeSpringDst);
        System.out.println("+Period(1 day) : " + plusPeriod + " (elapsed "
                + Duration.between(beforeSpringDst, plusPeriod).toHours() + "h)");
        System.out.println("+Duration(24h) : " + plusDuration + " (elapsed "
                + Duration.between(beforeSpringDst, plusDuration).toHours() + "h)");

        // 3. 春季跳变缺失时刻（Gap）与秋季回拨重复时刻（Overlap）
        ZonedDateTime springGap = ZonedDateTime.of(LocalDateTime.of(2025, 3, 9, 2, 30), ny);
        ZonedDateTime fallEarlier = ZonedDateTime.of(LocalDateTime.of(2025, 11, 2, 1, 30), ny);
        ZonedDateTime fallLater = fallEarlier.withLaterOffsetAtOverlap();

        System.out.println("Spring Gap 2:30: " + springGap);
        System.out.println("Fall earlier   : " + fallEarlier);
        System.out.println("Fall later     : " + fallLater);
    }
}
```

输出：

```text
Period         : P2M4D
period.getDays : 4
total days     : 63
Before DST     : 2025-03-08T09:00-05:00[America/New_York]
+Period(1 day) : 2025-03-09T09:00-04:00[America/New_York] (elapsed 23h)
+Duration(24h) : 2025-03-09T10:00-04:00[America/New_York] (elapsed 24h)
Spring Gap 2:30: 2025-03-09T03:30-04:00[America/New_York]
Fall earlier   : 2025-11-02T01:30-04:00[America/New_York]
Fall later     : 2025-11-02T01:30-05:00[America/New_York]
```

## `DateTimeFormatter` 格式化、解析与严格校验

### 易混淆的模式字母

`DateTimeFormatter` 的模式字母严格区分大小写，以下几组符号在跨年或接口联调时常被写错：

| 易混字母 | 实际含义 | 常见误用后果 |
| :--- | :--- | :--- |
| `YYYY` vs `yyyy` / `uuuu` | `Y` 为周年（week-based-year），`y` 为纪元年，`u` 为有符号历法年 | `2025-12-31`（周三）在 `Locale.US` 下属于 2026 年第一周，`YYYY-MM-dd` 会输出 `2026-12-31` |
| `HH` vs `hh` | `H` 为 0–23 小时，`h` 为 1–12 小时（需配合 `a` 上下午） | 下午 `14:00` 用 `hh:mm` 会丢掉 PM 变成 `02:00` |
| `MM` vs `mm` | `M` 为月，`m` 为分 | 把日期写成 `yyyy-mm-dd` 会把分钟当成月份输出 |
| `DD` vs `dd` | `D` 为年中第几天（1–366），`d` 为月中第几天（1–31） | 2 月 1 日用 `DD` 会输出 `32` |

### `ResolverStyle` 与严格日期校验

`DateTimeFormatter` 默认采用 `ResolverStyle.SMART` 解析外部字符串。遇到当月不存在的日期（如 `2025-02-30`）时，`SMART` 模式不会报错，而是静默回退到该月最后一天 `2025-02-28`。

当业务需要严格拒绝非法日期（如用户输入校验、外部对账文件解析）时，应显式配置 `.withResolverStyle(ResolverStyle.STRICT)`，并注意以下两处规则：

- **无纪元日期使用 `uuuu` 而非 `yyyy`**：`yyyy` 对应 `YEAR_OF_ERA`（纪元内年份）。在 `ResolverStyle.STRICT` 下，如果模式串中只写了 `yyyy-MM-dd` 而未指定纪元字段 `G`（AD/BC），解析器无法唯一确定时代，连合法日期 `2025-06-15` 也会解析失败；改用表示有符号公历年的 `uuuu-MM-dd` 即可正常解析并严格校验大小月与闰年。
- **固定语言环境**：模式串包含英文月份缩写（`MMM`）或星期名称（`EEE`）时，应显式传入 `Locale.ROOT` 或 `Locale.ENGLISH`，避免部署环境默认区域变更引发解析异常。

```java title="FormatterAndStrictModeDemo.java"
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeParseException;
import java.time.format.ResolverStyle;
import java.util.Locale;

public class FormatterAndStrictModeDemo {
    private static final DateTimeFormatter WEEK_YEAR_TRAP =
            DateTimeFormatter.ofPattern("YYYY-MM-dd", Locale.US);
    private static final DateTimeFormatter NORMAL_YEAR =
            DateTimeFormatter.ofPattern("yyyy-MM-dd", Locale.US);
    private static final DateTimeFormatter SMART_FMT =
            DateTimeFormatter.ofPattern("uuuu-MM-dd").withResolverStyle(ResolverStyle.SMART);
    private static final DateTimeFormatter STRICT_UUUU =
            DateTimeFormatter.ofPattern("uuuu-MM-dd").withResolverStyle(ResolverStyle.STRICT);
    private static final DateTimeFormatter STRICT_YYYY =
            DateTimeFormatter.ofPattern("yyyy-MM-dd").withResolverStyle(ResolverStyle.STRICT);

    public static void main(String[] args) {
        LocalDate yearEnd = LocalDate.of(2025, 12, 31);
        System.out.println("YYYY (week-year): " + yearEnd.format(WEEK_YEAR_TRAP));
        System.out.println("yyyy (calendar) : " + yearEnd.format(NORMAL_YEAR));

        // 默认 SMART 模式会把 2025-02-30 修正为 2025-02-28
        LocalDate smartParsed = LocalDate.parse("2025-02-30", SMART_FMT);
        System.out.println("SMART parse 2/30: " + smartParsed);

        try {
            LocalDate.parse("2025-02-30", STRICT_UUUU);
        } catch (DateTimeParseException e) {
            System.out.println("STRICT uuuu 2/30: " + e.getMessage());
        }

        // STRICT 模式下仅用 yyyy 而未指定纪元 G，合法日期也会因缺少时代信息失败
        try {
            LocalDate.parse("2025-06-15", STRICT_YYYY);
        } catch (DateTimeParseException e) {
            System.out.println("STRICT yyyy 6/15: " + e.getMessage());
        }
    }
}
```

输出：

```text
YYYY (week-year): 2026-12-31
yyyy (calendar) : 2025-12-31
SMART parse 2/30: 2025-02-28
STRICT uuuu 2/30: Text '2025-02-30' could not be parsed: Invalid date 'FEBRUARY 30'
STRICT yyyy 6/15: Text '2025-06-15' could not be parsed: Unable to obtain LocalDate from TemporalAccessor: {MonthOfYear=6, DayOfMonth=15, YearOfEra=2025},ISO of type java.time.format.Parsed
```

> 标准 ISO-8601 格式无需手写模式串，直接使用内置常量 `DateTimeFormatter.ISO_INSTANT`、`ISO_LOCAL_DATE`、`ISO_OFFSET_DATE_TIME` 即可，既能减少拼写失误，又能保留完整纳秒和偏移精度。

## 正则表达式：`Pattern`、`Matcher` 与常用模式

Java 正则由 `java.util.regex.Pattern` 和 `java.util.regex.Matcher` 提供，底层是支持反向引用、环视与占有量词的 **NFA（非确定有限自动机）回溯引擎**。字符串底层的 UTF-16 与 Unicode 码点细节可参考 [字符串与文本处理](../01-language-basics/03-strings-and-text.md)。默认情况下 `\d`、`\w`、`\s` 只覆盖 ASCII 范围；若需要按完整 Unicode 字符类别（如让 `\w` 包含非 ASCII 字母）匹配，可在编译时启用 `Pattern.UNICODE_CHARACTER_CLASS` 标志。

### 预编译与线程安全分工

- `Pattern` 编译后是不可变且线程安全的，内部保存编译后的状态机节点树。在热点循环或请求处理路径中，应将其缓存为 `private static final Pattern`。
- `String.matches(regex)` 和 `String.replaceAll(regex, repl)` 每次调用都会在内部重新执行 `Pattern.compile(regex)`（仅 `String.split` 对单个非元字符分隔符有快速路径），在高频调用下会持续产生短命对象和额外 CPU 开销。
- `Matcher` 保存当前匹配游标与捕获组起止索引，是有状态且非线程安全的。每次匹配通过 `pattern.matcher(input)` 获取新实例，或在单线程循环中调用 `matcher.reset(nextInput)` 复用。

### `matches()`、`lookingAt()` 与 `find()` 语义对比

| 方法 | 匹配范围 | 游标行为 | 典型用途 |
| :--- | :--- | :--- | :--- |
| `matches()` | 要求匹配整个输入序列（等价于隐式加 `\A...\z`） | 失败也会尝试覆盖全串 | 整串格式校验（如工号、版本号） |
| `lookingAt()` | 必须从索引 `0` 开始匹配，允许尾部保留剩余字符 | 只检查前缀 | 词法分析器按前缀切分 Token |
| `find()` | 从当前位置向后搜索任意子串匹配 | 每次调用推进到下一处命中 | 日志字段抽取、全文扫描替换 |

### 命名捕获组、流式提取与安全转义

编写可维护的正则提取与替换代码时，可以善用以下能力：

- **命名捕获组 `(?<name>...)`**：相比按编号 `group(1)` 取值，命名组在增删前置分组后不会错位；不需要提取内容的分组应写作非捕获组 `(?:...)`，以减少捕获数组写入。自 **JDK 20** 起，`Pattern.namedGroups()` 与 `MatchResult.namedGroups()` 直接返回组名到分组编号的不可变映射。
- **JDK 9+ 流式接口**：`matcher.results()` 返回 `Stream<MatchResult>`，适合与 Stream 管道组合；`matcher.replaceAll(mr -> ...)` 允许传入 Lambda，根据每次命中结果动态计算替换值。
- **字面量与替换串转义**：将外部普通文本拼入正则模式前，应使用 `Pattern.quote(literal)` 包裹，防止 `.`、`[` 等字符被当成元字符。替换文本中若可能出现 `$` 或 `\`（会被解释为反向引用，如 `$1`），必须先用 `Matcher.quoteReplacement(replacement)` 转义，否则可能抛出 `IndexOutOfBoundsException` 或 `IllegalArgumentException`。

```java title="RegexPatternMatcherDemo.java"
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public class RegexPatternMatcherDemo {
    // 预编译并作为不可变常量复用
    private static final Pattern LOG_PATTERN = Pattern.compile(
            "^(?<level>INFO|WARN|ERROR)\\s+\\[(?<service>[a-z0-9-]+)]\\s+latency=(?<ms>\\d+)ms$");
    private static final Pattern TOKEN_PATTERN = Pattern.compile("(?<key>[a-z]+)=(?<val>\\d+)");

    public static void main(String[] args) {
        String line = "WARN [order-api] latency=342ms";
        Matcher logMatcher = LOG_PATTERN.matcher(line);
        if (logMatcher.matches()) {
            System.out.println("level=" + logMatcher.group("level")
                    + ", service=" + logMatcher.group("service")
                    + ", ms=" + logMatcher.group("ms"));
            var byNumber = LOG_PATTERN.namedGroups().entrySet().stream()
                    .sorted(Map.Entry.comparingByValue())
                    .toList();
            System.out.println("namedGroups=" + byNumber);
        }

        // matches() / lookingAt() / find() 语义对比
        String text = "id=10, retry=3, timeout=500";
        Matcher m = TOKEN_PATTERN.matcher(text);
        System.out.println("matches()   : " + m.matches());
        System.out.println("lookingAt() : " + m.lookingAt() + " -> " + m.group());

        // JDK 9+ results() 流式提取所有命名捕获组
        List<String> pairs = TOKEN_PATTERN.matcher(text).results()
                .map(r -> r.group("key") + ":" + r.group("val"))
                .toList();
        System.out.println("results()   : " + pairs);

        // 替换串包含 $ 时用 Matcher.quoteReplacement 防止被当成反向引用
        String template = "price=AMOUNT";
        String price = "$99.50";
        String replaced = Pattern.compile("AMOUNT")
                .matcher(template)
                .replaceAll(Matcher.quoteReplacement(price));
        System.out.println("safe replace: " + replaced);
    }
}
```

输出：

```text
level=WARN, service=order-api, ms=342
namedGroups=[level=1, service=2, ms=3]
matches()   : false
lookingAt() : true -> id=10
results()   : [id:10, retry:3, timeout:500]
safe replace: price=$99.50
```

`namedGroups()` 返回的映射不保证按分组声明顺序迭代，上例按编号排序后再输出，便于与模式串中的分组位置一一对照。

## NFA 回溯机制与 ReDoS 防护

### 灾难性回溯的触发原理

NFA 引擎遇到贪婪量词或分支时，会先尽可能多地吞并字符；当后续模式失配时，再逐步退回已匹配的字符尝试其他切分方案。如果模式中存在**嵌套量词**（如 `(a+){1,20}`、`([a-z0-9]+)+`）或**重叠多选分支**（如 `(a|aa)+`），同一段前缀就会对应大量等价切分路径。输入在末尾失配时，引擎会穷举这些组合，触发灾难性回溯（Catastrophic Backtracking / ReDoS），单次请求就能占满 CPU 核心。

```mermaid
flowchart TD
    IN["输入: 'aaa...a!' (末尾失配)"] -->|"贪婪吞并全部 'a'"| S1["尝试匹配末尾 'b' 失败"]
    S1 -->|"存在嵌套量词或重叠分支"| BT["退回 1 个 'a' 并重新划分分组"]
    BT -->|"穷举全部拆分组合"| EXP["访问次数按 O(2^n) 或 O(n^2) 暴增"]
    S1 -->|"使用占有量词 a++ 或原子组 (?>...)"| FAIL["禁止回溯, 立即返回 false (O(n))"]
```

JDK 9 及之后版本（含 JDK 21）在 `Pattern` 内部对简单无上限重复（`+` / `*`）加入了基于位置记录的去重优化，使纯 `^(a+)+b$` 的最坏时间复杂度从指数级 `O(2^n)` 降为二次多项式级 `O(n^2)`。不过，只要模式包含**有界重复次数**（如 `^(a+){1,20}b$`）或**反向引用**（如 `^(a+)+\1b$`），依然会触发指数级 `O(2^n)` 回溯；而且即便是 `O(n^2)`，面对数万字符的恶意输入同样足以拖垮服务端线程。

下面通过自定义的 `CountingCharSequence` 统计 JDK 21 下不同正则写法的实际字符访问次数：

```java title="RegexBacktrackingDemo.java"
import java.util.regex.Pattern;

public class RegexBacktrackingDemo {
    private static final Pattern BOUNDED_NESTED = Pattern.compile("^(a+){1,20}b$");
    private static final Pattern UNBOUNDED_NESTED = Pattern.compile("^(a+)+b$");
    private static final Pattern ATOMIC = Pattern.compile("^(?>a+){1,20}b$");
    private static final Pattern POSSESSIVE = Pattern.compile("^a++b$");

    static final class CountingCharSequence implements CharSequence {
        private final String delegate;
        private long accessCount;

        CountingCharSequence(String delegate) { this.delegate = delegate; }
        long accessCount() { return accessCount; }
        @Override public int length() { return delegate.length(); }
        @Override public String toString() { return delegate; }
        @Override public CharSequence subSequence(int s, int e) { return delegate.subSequence(s, e); }

        @Override
        public char charAt(int index) {
            accessCount++;
            return delegate.charAt(index);
        }
    }

    static void measure(String label, Pattern pattern, String input) {
        CountingCharSequence seq = new CountingCharSequence(input);
        boolean matched = pattern.matcher(seq).matches();
        System.out.printf("%-22s matched=%-5s charAtCalls=%d%n",
                label, matched, seq.accessCount());
    }

    public static void main(String[] args) {
        String in16 = "a".repeat(16) + "!";
        String in18 = "a".repeat(18) + "!";
        String in200 = "a".repeat(200) + "!";

        measure("bounded nested n=16", BOUNDED_NESTED, in16);
        measure("bounded nested n=18", BOUNDED_NESTED, in18);
        measure("atomic group n=18", ATOMIC, in18);
        measure("unbounded n=200", UNBOUNDED_NESTED, in200);
        measure("possessive n=200", POSSESSIVE, in200);
    }
}
```

输出：

```text
bounded nested n=16    matched=false charAtCalls=196606
bounded nested n=18    matched=false charAtCalls=786430
atomic group n=18      matched=false charAtCalls=21
unbounded n=200        matched=false charAtCalls=40401
possessive n=200       matched=false charAtCalls=202
```

输入长度仅从 16 增加到 18，有界嵌套量词的 `charAt` 调用次数就扩大为原来的 4 倍（`196606` 增至 `786430`，符合 `O(2^n)` 增长）；而改用原子组或占有量词后，访问次数严格与输入长度保持线性关系。

### 消除歧义与匹配超时控制

在服务端安全使用正则表达式，通常需要从模式设计、输入边界和工具选型几个层面一起把关：

1. **消除歧义结构**：让相邻片段匹配互斥字符集（例如用 `"[^"]*"` 替代 `".*"`，用 `[a-z0-9]+(?:-[a-z0-9]+)*` 替代 `([a-z0-9]+-?)+`），从根源上消除同一字符被多个量词重复切分的可能。
2. **使用占有量词与原子组**：在确定已匹配前缀无需退让时，使用占有量词（`++`、`*+`、`?+`）或原子组 `(?>...)`，锁定当前匹配并丢弃回溯点。
3. **限制输入规模并选用专用解析器**：对接口入参先校验最大长度再送入正则引擎。JSON、HTML、URL 以及日期时间等结构化文本应直接交给专用解析器处理。例如日志中的 `2024-02-30` 可以通过 `\d{4}-\d{2}-\d{2}` 这类正则校验，但它并不是合法日历日期，最终能否作为日期入库仍需交给处于 `ResolverStyle.STRICT` 模式的 `DateTimeFormatter` 来判断。
4. **补充匹配超时兜底**：`Matcher` 本身不提供超时参数。针对不可信或动态配置的正则，可以通过自定义 `CharSequence` 在 `charAt()` 中按固定步长检查截止时间，超时即抛出异常中止匹配。需要注意，这种做法只能在字符访问检查点中断回溯，无法拦截模式编译耗时或极深递归引发的栈溢出，不能替代对正则复杂度和输入长度的事先约束。

```java title="TimeoutRegexDemo.java"
import java.util.regex.Pattern;

public class TimeoutRegexDemo {
    static final class TimedCharSequence implements CharSequence {
        private final CharSequence delegate;
        private final long deadlineNanos;
        private int steps;

        TimedCharSequence(CharSequence delegate, long deadlineNanos) {
            this.delegate = delegate;
            this.deadlineNanos = deadlineNanos;
        }

        static TimedCharSequence ofMillis(CharSequence s, long timeoutMs) {
            return new TimedCharSequence(s, System.nanoTime() + timeoutMs * 1_000_000L);
        }

        @Override public int length() { return delegate.length(); }
        @Override public String toString() { return delegate.toString(); }

        @Override
        public char charAt(int index) {
            if ((++steps & 1023) == 0 && System.nanoTime() > deadlineNanos) {
                throw new IllegalStateException("Regex evaluation timed out");
            }
            return delegate.charAt(index);
        }

        @Override
        public CharSequence subSequence(int start, int end) {
            return new TimedCharSequence(delegate.subSequence(start, end), deadlineNanos);
        }
    }

    public static void main(String[] args) {
        Pattern risky = Pattern.compile("^(a+){1,26}b$");
        try {
            risky.matcher(TimedCharSequence.ofMillis("a".repeat(26) + "!", 5)).matches();
        } catch (IllegalStateException e) {
            System.out.println("aborted: " + e.getMessage());
        }
    }
}
```

输出：

```text
aborted: Regex evaluation timed out
```

## 习题

??? question "习题 1：排查跨年账单日期跳变与并发格式化错乱"

    某对账服务中存在如下遗留代码：

    ```java
    private static final SimpleDateFormat FMT = new SimpleDateFormat("YYYY-MM-dd");

    String formatBillDate(Date date) {
        return FMT.format(date);
    }
    ```

    线上在 2025 年 12 月 31 日凌晨出现两个故障：高并发下部分账单日期出现串号或抛出 `ArrayIndexOutOfBoundsException`；即使在单线程下运行，2025 年 12 月 31 日也被格式化成了 `2026-12-31`。请分别说明成因，并给出基于 `java.time` 的修正写法。

    ??? note "参考解答"

        1. **并发异常与日期串号成因**：`SimpleDateFormat` 内部维护可变的 `Calendar` 实例，声明为 `static final` 并在多线程间共享后，多个线程交替执行 `calendar.setTime(...)` 与字段读取，导致状态相互覆盖甚至破坏内部数组边界。
        2. **跨年变成 `2026-12-31` 成因**：模式字母 `YYYY` 表示周年（week-based-year）而非普通历法年。2025 年 12 月 31 日在对应周历规则下归属 2026 年第一周，因此被格式化为 `2026-12-31`。
        3. **修正方案**：改用不可变且线程安全的 `DateTimeFormatter`，使用 `uuuu-MM-dd`（或 `yyyy-MM-dd`）并配合 `LocalDate` / `ZonedDateTime`：

        ```java
        private static final DateTimeFormatter BILL_DATE_FMT =
                DateTimeFormatter.ofPattern("uuuu-MM-dd");

        String formatBillDate(LocalDate date) {
            return date.format(BILL_DATE_FMT);
        }
        ```

??? question "习题 2：处理秋季夏令时回拨的排期与重复时刻"

    以 `America/New_York` 时区为例，2025 年 11 月 2 日 `02:00` 会将时钟回拨 1 小时至 `01:00`（夏令时结束）：

    1. 从 `2025-11-01T09:00` 开始，分别加上 `Period.ofDays(1)` 与 `Duration.ofDays(1)`，结果挂钟时间和实际物理耗时各是多少？
    2. 给定无时区本地时间 `2025-11-02T01:30`，如何分别得到当天第一次与第二次到达该挂钟时刻对应的 UTC `Instant`？

    ??? note "参考解答"

        1. `plus(Period.ofDays(1))` 保持本地挂钟时刻为次日 `09:00-05:00`，因为跨过了秋季回拨，实际流逝 **25 小时**；`plus(Duration.ofDays(1))` 严格增加 **24 小时**，本地挂钟变为 `08:00-05:00`。
        2. 使用 `withEarlierOffsetAtOverlap()` 与 `withLaterOffsetAtOverlap()` 分别取得第一次与第二次出现的时刻：

        ```java title="Exercise2DstDemo.java"
        import java.time.Duration;
        import java.time.LocalDateTime;
        import java.time.Period;
        import java.time.ZoneId;
        import java.time.ZonedDateTime;

        public class Exercise2DstDemo {
            public static void main(String[] args) {
                ZoneId ny = ZoneId.of("America/New_York");
                ZonedDateTime base = ZonedDateTime.of(2025, 11, 1, 9, 0, 0, 0, ny);
                ZonedDateTime byPeriod = base.plus(Period.ofDays(1));
                ZonedDateTime byDuration = base.plus(Duration.ofDays(1));

                System.out.println("byPeriod   : " + byPeriod + " ("
                        + Duration.between(base, byPeriod).toHours() + "h)");
                System.out.println("byDuration : " + byDuration + " ("
                        + Duration.between(base, byDuration).toHours() + "h)");

                LocalDateTime overlapLocal = LocalDateTime.of(2025, 11, 2, 1, 30);
                ZonedDateTime first = ZonedDateTime.of(overlapLocal, ny).withEarlierOffsetAtOverlap();
                ZonedDateTime second = first.withLaterOffsetAtOverlap();
                System.out.println("earlier UTC: " + first.toInstant());
                System.out.println("later   UTC: " + second.toInstant());
            }
        }
        ```

        输出：

        ```text
        byPeriod   : 2025-11-02T09:00-05:00[America/New_York] (25h)
        byDuration : 2025-11-02T08:00-05:00[America/New_York] (24h)
        earlier UTC: 2025-11-02T05:30:00Z
        later   UTC: 2025-11-02T06:30:00Z
        ```

??? question "习题 3：重构存在回溯隐患的标签校验正则"

    某系统使用正则 `^([a-z0-9]+[-.]?)+$` 校验形如 `core.http-client` 或 `v.21` 的服务标签。请指出该正则在合法性校验与性能两方面的问题，并改写为支持命名捕获组（提取可选 `.` 前后的 `ns` 和 `name`）、禁止连续分隔符且线性时间匹配的预编译 `Pattern`。

    ??? note "参考解答"

        原正则存在两处问题：

        - **语义过宽**：允许以 `-` 或 `.` 结尾（如 `core.`），也允许出现多个 `.`（如 `a.b.c`）。
        - **回溯风险**：`([a-z0-9]+[-.]?)+` 中的 `[-.]?` 可省略，导致相邻的 `[a-z0-9]+` 形成重叠嵌套；遇到非法末尾字符时会在长字母数字串上触发二次级回溯。

        改写思路是将分隔符 `.` 和 `-` 从可选变为必选前缀，使相邻片段字符类互斥，再配合占有量词 `++` / `*+` 禁止回溯：

        ```java title="Exercise3SafeTagDemo.java"
        import java.util.regex.Matcher;
        import java.util.regex.Pattern;

        public class Exercise3SafeTagDemo {
            // 消除嵌套量词，用互斥字符类 + 占有量词保证线性时间
            private static final Pattern SAFE_TAG = Pattern.compile(
                    "^(?<ns>[a-z][a-z0-9]*+)(?:\\.(?<name>[a-z0-9]++(?:-[a-z0-9]++)*+))?$");

            public static void main(String[] args) {
                String[] samples = {"core.http-client", "v.21", "bad..tag", "a".repeat(30) + "!"};
                for (String s : samples) {
                    Matcher m = SAFE_TAG.matcher(s);
                    if (m.matches()) {
                        System.out.println(s + " -> ns=" + m.group("ns") + ", name=" + m.group("name"));
                    } else {
                        System.out.println(s + " -> INVALID");
                    }
                }
            }
        }
        ```

        输出：

        ```text
        core.http-client -> ns=core, name=http-client
        v.21 -> ns=v, name=21
        bad..tag -> INVALID
        aaaaaaaaaaaaaaaaaaaaaaaaaaaaaa! -> INVALID
        ```

## 参考资料

- [JDK 21 API: `java.time` Package](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/time/package-summary.html)
- [JDK 21 API: `DateTimeFormatter`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/time/format/DateTimeFormatter.html)
- [JDK 21 API: `java.util.regex.Pattern`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/regex/Pattern.html)
- [JDK 21 API: `java.util.regex.Matcher`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/regex/Matcher.html)
- [JSR 310: Date and Time API](https://jcp.org/en/jsr/detail?id=310)
