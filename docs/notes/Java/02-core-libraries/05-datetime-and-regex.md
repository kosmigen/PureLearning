# 日期时间与正则表达式

预约页面有两个按钮，“明天这个时间”和“24 小时后”。平常点哪个都一样。碰到夏令时切换，它们可能差一个小时。

纽约时间 2024 年 3 月 9 日中午 12 点，按日历加一天是次日 12 点。当地时钟在这期间拨快了一小时，等满 24 小时已经是次日 13 点。

## 从 Date 换到 java.time

### `Date`、`Calendar` 与 `SimpleDateFormat` 的历史问题

有些旧接口还在返回 `Date`，月份却要从 `Calendar` 里取。两者都能修改自身状态，写转换代码时要特别留意下面这些细节。

1. **可变性破坏封装**：`Date` 与 `Calendar` 都是可变对象。领域对象把 `Date` 引用直接返回给调用方后，调用方执行 `setTime(...)` 就能修改原对象状态，必须处处防御性拷贝。
2. **反直觉的字段偏移与命名**：`Date` 内部实际保存的是自 `1970-01-01T00:00:00Z` 起的毫秒时间戳，却命名为“日期”。其废弃构造器的年份从 `1900` 偏移、月份从 `0` 开始（`0` 代表一月），容易造成 1 月偏差。
3. **隐式依赖默认时区**：`Date.toString()` 自动使用 JVM 默认时区格式化，容易让开发者误以为 `Date` 对象携带了时区信息。
4. **`SimpleDateFormat` 线程不安全**：父类 `DateFormat` 内部持有一个可变的共享字段 `protected Calendar calendar`。多个线程并发调用同一个 `SimpleDateFormat` 实例的 `format()` 或 `parse()` 时，线程 A 执行 `calendar.setTime(dateA)` 后尚未读出字段，线程 B 就可能执行 `calendar.setTime(dateB)` 覆盖内部日历状态，轻则静默输出错误年份或日期，重则抛出 `NumberFormatException` 或 `ArrayIndexOutOfBoundsException`。

```java title="LegacyDatePitfallDemo.java"
import java.util.Calendar;
import java.util.Date;

public class LegacyDatePitfallDemo {
    @SuppressWarnings("deprecation")
    public static void main(String[] args) {
        // 1. Date 构造器年份从 1900 偏移、月份从 0 开始
        Date legacy = new Date(2025 - 1900, Calendar.MARCH, 15);
        System.out.println("Date year field : " + legacy.getYear() + " (month=" + legacy.getMonth() + ")");

        // 2. Date 是可变对象，外部持有引用即可篡改内部状态
        Date alias = legacy;
        alias.setTime(0L);
        System.out.println("Mutated epoch ms: " + legacy.getTime());
    }
}
```

**输出**

```text
Date year field : 125 (month=2)
Mutated epoch ms: 0
```

在必须与遗留库对接而不得不使用 `SimpleDateFormat` 的旧代码中，只能通过每次新建实例或 `ThreadLocal<SimpleDateFormat>` 隔离线程状态。

在现代 Java 中，直接用 `java.time.format.DateTimeFormatter` 即可，其实例完全不可变，可以安全声明为 `static final` 跨线程共享。

### JSR-310（`java.time`）的设计原则

JDK 8 引入的 `java.time`（JSR-310）围绕三条清晰边界构建。

- **全面不可变**：所有核心值类型与格式化器都是 `final` 不可变对象，每次加减或调整字段都返回新实例，天然线程安全。
- **机器时间与人类日历分离**：机器时间线用单一连续的 UTC 瞬时点（`Instant`）表达。人类日历按业务需要明确区分“无时区本地日期时间”、“固定偏移日期时间”和“带 IANA 时区规则的日期时间”。
- **显式时钟抽象**：提供 `java.time.Clock` 抽象获取当前时间，业务代码注入 `Clock` 后，单元测试可传入 `Clock.fixed(...)` 获得可重复结果，避免直接调用 `Instant.now()` 导致时间依赖不可测。

与旧 API 互操作时，只应在边界层做一次性转换：`Date.toInstant()` / `Date.from(instant)`，以及 `Calendar.toInstant()` / `GregorianCalendar.from(zonedDateTime)`。

## `java.time` 核心类型与转换关系

### 核心类型对比与选型

| 类型 | 内部表示 | 是否含偏移或时区 | 典型工程场景 |
| :--- | :--- | :--- | :--- |
| `Instant` | 秒（`long`）+ 纳秒（`int`），UTC 时间线 | 隐含 UTC（`Z`） | 事件发生时间戳、审计日志、过期截止时刻、缓存 TTL |
| `LocalDate` | 年、月、日 | 无 | 生日、账单日、节假日、自然日统计 |
| `LocalTime` | 时、分、秒、纳秒 | 无 | 每日营业起止时间、定时提醒挂钟时刻 |
| `LocalDateTime` | `LocalDate` + `LocalTime` | 无 | 仅在单一约定语境下的本地展示时间；不适合跨时区精确表达同一瞬间 |
| `OffsetDateTime` | `LocalDateTime` + `ZoneOffset`（如 `+08:00`） | 固定偏移，无夏令时规则 | REST/JSON 接口传输、数据库 `TIMESTAMP WITH TIME ZONE` 映射 |
| `ZonedDateTime` | `LocalDateTime` + `ZoneOffset` + `ZoneId`（如 `Asia/Shanghai`） | 完整 IANA 时区与夏令时规则 | 跨时区日程排期、需要按当地夏令时推算未来挂钟时刻的场景 |

选择时区标识时应区分 `ZoneOffset` 与 `ZoneId`。

- `ZoneOffset`（如 `ZoneOffset.UTC`、`ZoneOffset.ofHours(8)`）只记录相对 UTC 的静态偏移量，不包含历史或未来的夏令时切换规则。
- `ZoneId`（如 `ZoneId.of("America/New_York")`）引用完整的 IANA 时区数据库（tzdata），能够查出某地在任意年份的偏移与夏令时跳变点。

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

**输出**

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

`LocalDate.of(2025, 1, 31).plusMonths(1)` 会自动钳位到当月最后一天 `2025-02-28` 而不会溢出到 3 月。

两个处于不同时区的 `ZonedDateTime` 只要源自同一 `Instant`，调用 `toInstant().equals(...)` 为 `true`，但直接调用 `shanghaiTime.equals(newYorkTime)` 会返回 `false`（因为 `ZonedDateTime.equals` 同时比较时区和本地时间，比较先后应使用 `isEqual`、`isBefore` 或转成 `Instant`）。

## 时间间隔：`Duration` vs `Period` 与夏令时边界

### `Duration`、`Period` 与 `ChronoUnit` 的分工

| 抽象 | 计量基准 | 内部字段 | 适用对象 | 典型用途 |
| :--- | :--- | :--- | :--- | :--- |
| `Duration` | 机器时间（精确物理时长） | `long seconds` + `int nanos` | `Instant`、`LocalTime`、`LocalDateTime`、`ZonedDateTime` | 超时控制、耗时统计、固定 24 小时延迟 |
| `Period` | 人类日历概念 | `int years`、`int months`、`int days` | `LocalDate`、`LocalDateTime`、`ZonedDateTime` | 会员按月续费、按“次日 9 点”排期 |
| `ChronoUnit.between` | 单一单位总数 | 返回 `long` | 所有兼容 `Temporal` | 计算两个日期相差的**总天数**、总小时数 |

下面两种计算都用到了“天”，但结果取决于要表达的含义。

1. **把 `Period.between(start, end).getDays()` 当成总天数**：`Period.between(2025-01-01, 2025-03-05)` 的结果是 `P2M4D`（2 个月零 4 天），`getDays()` 只取“日”分量 `4`，而不是总天数 `63`。求总天数必须用 `ChronoUnit.DAYS.between(start, end)`。
2. **混淆跨夏令时时的 `Period.ofDays(1)` 与 `Duration.ofDays(1)`**：
   - `zdt.plus(Period.ofDays(1))` 表示“日历上的明天同一挂钟时刻”（如次日 09:00），在春季拨快 1 小时的夏令时切换日实际只经过 **23 小时**，在秋季拨慢 1 小时日则经过 **25 小时**。
   - `zdt.plus(Duration.ofDays(1))` 严格沿物理时间线推进 **24 小时**（86400 秒），跨越春季夏令时后本地挂钟会变成 10:00。

### 夏令时的两类特殊边界

在使用 `ZonedDateTime.of(localDateTime, zoneId)` 构造带时区时间时，夏令时切换会引发两类特殊情况。

- **春季跳变（Gap / 缺失时刻）**：时钟向前拨快 1 小时，本地表盘上有一整小时从未存在过（例如 `America/New_York` 在 `2025-03-09` 的 `02:00` 直接跳至 `03:00`）。传入 `02:30` 时，`ZonedDateTime.of` 自动按偏移差向前推进到 `03:30-04:00`。
- **秋季回拨（Overlap / 重复时刻）**：时钟向后拨慢 1 小时，同一本地挂钟时刻会出现两次（例如 `America/New_York` 在 `2025-11-02` 的 `01:30` 先经历 `-04:00`，一小时后再次经历 `-05:00`）。`ZonedDateTime.of` 默认选取较早偏移（`withEarlierOffsetAtOverlap()`），业务需要第二次出现时刻时应显式调用 `withLaterOffsetAtOverlap()`。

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

**输出**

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

### 常用模式字母陷阱

`DateTimeFormatter` 的模式字母区分大小写，有几组字符差异容易在跨年或接口联调时埋下隐患。

| 易混字母 | 实际含义 | 常见误用后果 |
| :--- | :--- | :--- |
| `YYYY` vs `yyyy` / `uuuu` | `Y` 为周年（week-based-year），`y` 为纪元年，`u` 为有符号历法年 | `2025-12-31`（周三）在 `Locale.US` 下属于 2026 年第一周，`YYYY-MM-dd` 会输出 `2026-12-31` |
| `HH` vs `hh` | `H` 为 0–23 小时，`h` 为 1–12 小时（需配合 `a` 上下午） | 下午 `14:00` 用 `hh:mm` 会丢掉 PM 变成 `02:00` |
| `MM` vs `mm` | `M` 为月，`m` 为分 | 把日期写成 `yyyy-mm-dd` 会把分钟当月份输出 |
| `DD` vs `dd` | `D` 为年中第几天（1–366），`d` 为月中第几天（1–31） | 2 月 1 日用 `DD` 会输出 `32` |

### `ResolverStyle` 与严格日期校验

`DateTimeFormatter` 默认使用 `ResolverStyle.SMART` 解析外部字符串。`SMART` 模式遇到某月不存在的日期（如 `2025-02-30`）时，不会抛出异常，而是静默回退到该月最后一天 `2025-02-28`。

如果业务需要严格拒绝非法日期（如用户输入校验、外部对账文件解析），应显式设置 `.withResolverStyle(ResolverStyle.STRICT)`，并把年份占位符写成 `uuuu`（在 `STRICT` 模式下，单独使用 `yyyy` 而未指定纪元 `G` 会因缺少时代信息而解析失败）。

涉及英文月份缩写（如 `MMM`）或星期名称解析时，还必须显式传入 `Locale.ROOT` 或 `Locale.ENGLISH`，避免服务器系统区域变更导致解析报错。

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
    private static final DateTimeFormatter STRICT_FMT =
            DateTimeFormatter.ofPattern("uuuu-MM-dd").withResolverStyle(ResolverStyle.STRICT);

    public static void main(String[] args) {
        LocalDate yearEnd = LocalDate.of(2025, 12, 31);
        System.out.println("YYYY (week-year): " + yearEnd.format(WEEK_YEAR_TRAP));
        System.out.println("yyyy (calendar) : " + yearEnd.format(NORMAL_YEAR));

        // 默认 SMART 模式会把 2025-02-30 修正为 2025-02-28
        LocalDate smartParsed = LocalDate.parse("2025-02-30", SMART_FMT);
        System.out.println("SMART parse 2/30: " + smartParsed);

        try {
            LocalDate.parse("2025-02-30", STRICT_FMT);
        } catch (DateTimeParseException e) {
            System.out.println("STRICT rejected : " + e.getMessage());
        }
    }
}
```

**输出**

```text
YYYY (week-year): 2026-12-31
yyyy (calendar) : 2025-12-31
SMART parse 2/30: 2025-02-28
STRICT rejected : Text '2025-02-30' could not be parsed: Invalid date 'FEBRUARY 30'
```

> 标准 ISO-8601 格式无需手写模式串，直接使用内置常量 `DateTimeFormatter.ISO_INSTANT`、`ISO_LOCAL_DATE`、`ISO_OFFSET_DATE_TIME` 即可，既减少拼写错误又保留完整纳秒与偏移精度。

## 正则表达式：`Pattern`、`Matcher` 与高效用法

Java 正则由 `java.util.regex.Pattern` 和 `java.util.regex.Matcher` 提供，底层是支持反向引用、环视与占有量词的 **NFA（非确定有限自动机）回溯引擎**。关于字符串底层的 UTF-16 与 Unicode 码点表示，可结合 [字符串与文本处理](../01-language-basics/03-strings-and-text.md) 理解。若需按 Unicode 字符类（如 `\p{L}`、`\w` 包含非 ASCII 字母）匹配，可在编译时启用 `Pattern.UNICODE_CHARACTER_CLASS` 标志。

### 预编译与线程安全分工

- `Pattern` 编译后是**不可变且线程安全**的，包含编译后的状态机节点树。在热点循环或请求处理路径中，必须将其缓存为 `private static final Pattern`。
- `String.matches(regex)`、`String.replaceAll(regex, repl)` 每次调用都会内部执行 `Pattern.compile(regex)`（仅 `String.split` 对单字符非元字符有快速路径），在高频路径中会制造大量短命对象和额外 CPU 开销。
- `Matcher` 持有当前匹配游标与捕获组位置数组，是**有状态且非线程安全**的。每次匹配通过 `pattern.matcher(input)` 获取新实例（或在单线程循环中调用 `matcher.reset(nextInput)` 复用）。

### `matches()`、`lookingAt()` 与 `find()` 语义对比

| 方法 | 匹配范围 | 游标行为 | 典型用途 |
| :--- | :--- | :--- | :--- |
| `matches()` | 强制匹配**整个**输入序列（等价于隐式加 `\A...\z`） | 失败也会尝试覆盖全串 | 整串格式校验（如工号、版本号） |
| `lookingAt()` | 必须从索引 `0` 开始匹配，允许尾部有剩余字符 | 只检查前缀 | 词法分析器按前缀切分 Token |
| `find()` | 从当前位置向后搜索任意子串匹配 | 每次调用推进到下一个匹配 | 日志字段抽取、全文扫描替换 |

### 命名捕获组、流式提取与安全转义

- **命名捕获组 `(?<name>...)`**：相比按编号 `group(1)` 取值，命名组在增删前置分组后不会错位。非提取分组应写作 `(?:...)` 以减少捕获数组写入。自 **JDK 20** 起，`Pattern.namedGroups()` 和 `MatchResult.namedGroups()` 直接返回组名到索引的不可变映射。
- **JDK 9+ 流式接口**：`matcher.results()` 返回 `Stream<MatchResult>`，`matcher.replaceAll(mr -> ...)` 支持用 Lambda 按每次匹配结果动态计算替换内容。
- **字面量与替换串转义**：把用户输入的普通文本拼进正则前，用 `Pattern.quote(literal)` 包裹。替换文本可能包含 `$` 或 `\`（会被识别为捕获组引用 `$1`）时，必须用 `Matcher.quoteReplacement(replacement)` 转义，否则可能抛出 `IndexOutOfBoundsException` 或 `IllegalArgumentException`。

```java title="RegexPatternMatcherDemo.java"
import java.util.List;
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
                    .sorted(java.util.Map.Entry.comparingByValue())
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

**输出**

```text
level=WARN, service=order-api, ms=342
namedGroups=[level=1, service=2, ms=3]
matches()   : false
lookingAt() : true -> id=10
results()   : [id:10, retry:3, timeout:500]
safe replace: price=$99.50
```

`namedGroups()` 返回组名和编号的映射。这里按编号排序后再打印，避免把映射的遍历顺序当成正则里的分组顺序。

## 回溯过多时，匹配为什么会变慢

### NFA 回溯爆炸的触发原理

NFA 引擎在遇到量词或分支时，会先贪婪尝试匹配。若后续模式在某个字符处失败，引擎就会逐步“吐出”前面匹配过的字符，尝试其他拆分组合。如果一个正则中存在**嵌套量词**（如 `(a+){1,20}`、`([a-z0-9]+)+`）或**重叠多选分支**（如 `(a|aa)+`），同一段前缀存在大量等价切分方式，遇到末尾失配的输入时会引发灾难性回溯（Catastrophic Backtracking / ReDoS），单次匹配就能占满整个 CPU 核心。

```mermaid
flowchart TD
    IN["输入: 'aaa...a!' (末尾失配)"] -->|"贪婪吞并全部 'a'"| S1["尝试匹配末尾 'b' 失败"]
    S1 -->|"存在嵌套量词或重叠分支"| BT["退回 1 个 'a' 并重新划分分组"]
    BT -->|"穷举全部拆分组合"| EXP["访问次数按 O(2^n) 或 O(n^2) 暴增"]
    S1 -->|"使用占有量词 a++ 或原子组 (?>...)"| FAIL["禁止回溯, 立即返回 false (O(n))"]
```

在 JDK 9+（含 JDK 21）中，`Pattern` 内部对简单无上限循环（`+` / `*`）引入了基于位置集合的访问去重优化，使得纯 `^(a+)+b$` 从指数级 `O(2^n)` 降为二次多项式级 `O(n^2)`。但只要涉及**有界重复次数**（如 `^(a+){1,20}b$`）或**反向引用**（如 `^(a+)+\1b$`），依然会触发纯指数级 `O(2^n)` 回溯。即使降为 `O(n^2)`，面对数万字符的恶意输入同样足以造成服务端拒绝服务。

下面通过自定义的 `CountingCharSequence` 精确统计 JDK 21 中不同写法的字符访问次数。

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

**输出**

```text
bounded nested n=16    matched=false charAtCalls=196606
bounded nested n=18    matched=false charAtCalls=786430
atomic group n=18      matched=false charAtCalls=21
unbounded n=200        matched=false charAtCalls=40401
possessive n=200       matched=false charAtCalls=202
```

长度仅从 16 增加到 18，有界嵌套量词的字符访问次数就精准翻了 4 倍（`196606 -> 786430`，符合 `O(2^n)` 增长）。而改为原子组或占有量词后，访问次数严格与输入长度线性同步。

### 限制输入和匹配时间

1. **消除歧义结构**：尽量让相邻片段匹配**互斥字符集**（例如用 `"[^"]*"` 替代 `".*"`，用 `[a-z0-9]+(?:-[a-z0-9]+)*` 替代 `([a-z0-9]+-?)+`），从根源上消除同一字符被多个量词重复切分的可能。
2. **善用占有量词与原子组**：在确定无需回退已匹配前缀时，使用占有量词（`++`、`*+`、`?+`）或原子组 `(?>...)`，锁定匹配结果并放弃回溯栈。
3. **控制输入规模与选对工具**：对接口参数先校验最大长度再执行正则；JSON、HTML、URL、日期时间等结构化文本直接交给专用解析器（如 `DateTimeFormatter`、`java.net.URI`、JSON 解析库），不手写复杂正则硬解析。
4. `Matcher` 没有超时参数。下例在 `charAt()` 中顺便检查截止时间，只能在代码经过检查点时中断。它管不到模式编译、栈耗尽等情况。先限制输入和模式的复杂度。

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

**输出**

```text
aborted: Regex evaluation timed out
```

## 注意事项

日志里像 `2024-02-30` 这样的文本能匹配四位年、两位月、两位日的正则表达式。它能不能作为日期保存，还得交给严格模式下的日期解析器判断。

解析不带纪元的公历日期时可以用 `uuuu-MM-dd`。采用 `yyyy` 时得到的是纪元内年份，严格模式下缺少纪元信息可能无法解析成 `LocalDate`。

## 习题

??? question "习题 1　排查跨年账单日期跳变与并发格式化错乱"

    某对账服务同时存在两处遗留代码。

    ```java
    private static final SimpleDateFormat FMT = new SimpleDateFormat("YYYY-MM-dd");

    String formatBillDate(Date date) {
        return FMT.format(date);
    }
    ```

    线上在 2025 年 12 月 31 日凌晨出现两个故障：高并发下部分账单日期出现串号或抛出 `ArrayIndexOutOfBoundsException`。即使单线程运行，2025 年 12 月 31 日也被格式化成了 `2026-12-31`。请分别说明成因，并给出基于 `java.time` 的修正写法。

    ??? note "参考解答"

        1. **并发异常与日期串号成因**：`SimpleDateFormat` 内部维护可变的 `Calendar` 实例，声明为 `static final` 并在多线程间共享后，多个线程交替调用 `calendar.setTime(...)` 与读取日历字段，导致状态相互覆盖甚至破坏内部数组边界。
        2. **跨年变成 `2026-12-31` 成因**：模式字母 `YYYY` 表示**周年（week-based-year）**而非普通历法年。2025 年 12 月 31 日属于下一年第一周的一部分，因此被格式化为 `2026-12-31`。
        3. **修正方案**：改用不可变且线程安全的 `DateTimeFormatter`，使用 `uuuu-MM-dd`（或 `yyyy-MM-dd`）并配合 `LocalDate` / `ZonedDateTime`：

        ```java
        private static final DateTimeFormatter BILL_DATE_FMT =
                DateTimeFormatter.ofPattern("uuuu-MM-dd");

        String formatBillDate(LocalDate date) {
            return date.format(BILL_DATE_FMT);
        }
        ```

??? question "习题 2　处理秋季夏令时回拨的排期与重复时刻"

    以 `America/New_York` 时区为例，2025 年 11 月 2 日 `02:00` 会将时钟回拨 1 小时至 `01:00`（夏令时结束）。

    1. 从 `2025-11-01T09:00` 开始，分别加上 `Period.ofDays(1)` 与 `Duration.ofDays(1)`，结果挂钟时间和实际物理耗时各是多少？
    2. 给定无时区本地时间 `2025-11-02T01:30`，如何分别得到当天第一次与第二次到达该挂钟时刻对应的 UTC `Instant`？

    ??? note "参考解答"

        1. `plus(Period.ofDays(1))` 保持本地挂钟时刻为次日 `09:00-05:00`，因为跨过了秋季回拨，实际流逝 **25 小时**；`plus(Duration.ofDays(1))` 严格增加 **24 小时**，因此本地挂钟变为 `08:00-05:00`。
        2. 使用 `withEarlierOffsetAtOverlap()` 与 `withLaterOffsetAtOverlap()` 明确消解重叠时刻：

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

        **输出**

        ```text
        byPeriod   : 2025-11-02T09:00-05:00[America/New_York] (25h)
        byDuration : 2025-11-02T08:00-05:00[America/New_York] (24h)
        earlier UTC: 2025-11-02T05:30:00Z
        later   UTC: 2025-11-02T06:30:00Z
        ```

??? question "习题 3　重构存在回溯隐患的标签校验正则"

    某系统用正则 `^([a-z0-9]+[-.]?)+$` 校验形如 `core.http-client` 或 `v.21` 的服务标签。请指出该正则在合法性与性能两方面的问题，并改写为支持命名捕获组（提取可选 `.` 前后的 `ns` 和 `name`）、禁止连续分隔符且线性时间匹配的预编译 `Pattern`。

    ??? note "参考解答"

        原正则存在两处缺陷。
        - **语义过宽**：允许以 `-` 或 `.` 结尾（如 `core.`），且允许出现多个 `.`（如 `a.b.c`）。
        - **回溯风险**：`([a-z0-9]+[-.]?)+` 中的 `[-.]?` 可省略，导致相邻的 `[a-z0-9]+` 发生重叠嵌套，遇非法末尾字符时在大量字母数字上产生二次级回溯。

        改写思路是将分隔符 `.` 和 `-` 从可选变成必选前缀分隔，使相邻片段字符类互斥，并配合占有量词 `++` / `*+` 禁止回溯。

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

        **输出**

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
