# 字符串与文本处理

Java 的文本处理同时涉及不可变对象设计、JVM 内存压缩与 Unicode 编码边界。本文介绍 `String` 的不可变性与 Compact Strings 底层结构、字符串常量池与判等规则、`StringBuilder` 拼接策略、UTF-16 代理对与码点 API，以及文本块（Text Blocks）和区域敏感格式化。示例基于 JDK 21 LTS（文本块与 `formatted` 需要 JDK 15+，默认 UTF-8 字符集自 JDK 18 起生效）。

## `String` 的不可变性与 Compact Strings 底层结构

### 不可变性的实现与设计收益

`String` 对象在创建之后，其字符序列不会再发生变化。这一约束通过多处设计共同保证：`String` 类本身声明为 `final`，禁止子类重写方法破坏语义；底层字符存储数组为 `private final` 且不对外暴露修改接口；接收外部 `char[]` 或 `byte[]` 的构造器会先做防御性拷贝，调用方后续修改原数组不会波及已生成的字符串；`replace`、`substring`、`toLowerCase` 等变换方法均返回新实例，不改动原对象（例如需要保留替换结果时，必须重新赋值 `title = title.replace("初稿", "定稿");`）。

不可变性带来了几项直接收益：

- **哈希值缓存**：`String` 在首次计算 `hashCode()` 后会将结果缓存在内部字段中，作为 `HashMap` 或 `HashSet` 的键时既免去重复计算，也不会因内容变动破坏哈希桶定位。
- **线程安全与常量池复用**：多线程可以无锁共享同一份字符串引用，JVM 也能放心地让多个字面量共用字符串常量池中的唯一实例以压缩堆内存。
- **参数不可篡改**：文件路径、网络主机名、类加载全限定名和权限校验目标都以 `String` 传递，不可变性避免了值在通过校验之后被调用方修改的风险。

### JDK 9 Compact Strings（JEP 254）

在 JDK 8 及以前，`String` 底层统一使用 `private final char[] value`，每个字符固定占用 2 字节。服务端应用的堆转储统计显示，大量字符串仅包含 ASCII 或 ISO-8859-1（Latin-1）字符，每个 `char` 的高 8 位长期全为 `0`，浪费了接近一半的字符数组空间。

自 **JDK 9（JEP 254）** 起，`String` 改为 `byte[] value` 搭配 1 字节编码标志 `byte coder`（默认开启 `-XX:+CompactStrings`）：

- **`LATIN1`（`coder == 0`）**：当所有字符都落在 `U+0000` ~ `U+00FF` 范围内时，每个字符仅占 **1 字节**。
- **`UTF16`（`coder == 1`）**：只要字符串中出现任意一个超过 `0xFF` 的字符（如中文或 Emoji），整个 `value` 数组统一按 UTF-16 存储，每个码元占 **2 字节**。

```mermaid
flowchart LR
    S1["String 对象: 'hello'"] -->|"coder = LATIN1 (0)"| B1["byte[5]: 'h','e','l','l','o' (5 B)"]
    S2["String 对象: '你好'"] -->|"coder = UTF16 (1)"| B2["byte[4]: 两个 UTF-16 码元 (4 B)"]
    S3["String 对象: 'hi中'"] -->|"含非 Latin-1 字符, 整体 UTF16"| B3["byte[6]: 三个 UTF-16 码元 (6 B)"]
```

同一套 `byte[] value + byte coder` 布局也应用于 `StringBuilder` 与 `StringBuffer`（共同父类 `AbstractStringBuilder`）：初始默认按 `LATIN1` 分配，首次追加非 Latin-1 字符时原地膨胀（inflate）为 `UTF16` 字节数组。

## 字符串常量池、`==` 与 `equals` 以及 `intern()`

### 常量池位置、编译期折叠与运行期拼接

HotSpot JVM 内部维护着一张全局哈希表 `StringTable`（字符串常量池，String Constant Pool）。自 **JDK 7** 起，`StringTable` 已从永久代迁入 **Java 堆（Heap）**，池中不再被引用的字符串可以随常规 GC 回收（堆与元空间布局见 [JVM 内存与类加载机制](../03-concurrency-and-jvm/05-jvm-memory-and-classloading.md)）。

不同字符串构造方式在编译期和运行期产生的对象身份有所不同：

| 写法 | 编译期 / 运行期机制 | 对象位置与引用结果 |
| :--- | :--- | :--- |
| `String s = "java";` | 字面量进入类的运行时常量池，首次解析时登记到 `StringTable` | 指向常量池中的规范实例 |
| `"ja" + "va"` | 编译期常量折叠，`javac` 直接合并为单个字面量 `"java"` | 与 `"java"` 指向同一常量池实例 |
| `final String a = "ja"; a + "va"` | 字面量初始化的 `final` 局部变量满足编译期常量表达式条件（JLS §15.29） | 同样在编译期折叠为 `"java"` |
| `String a = "ja"; a + "va"` | 含非 `final` 变量，JDK 9+ 编译为 `invokedynamic` 调用 `StringConcatFactory` | 运行期在堆上新建 `String`，不自动入池 |
| `new String("java")` | 显式调用构造器 | 在堆上新建独立 `String` 对象（引用不同，底层 `value` 数组可与字面量共享） |

### `==` 与 `equals` 判等规则

`==` 只比较两个引用是否指向堆上的同一个对象地址，判断字符串内容相等应始终使用 `equals`（先做引用短路，再校验类型、`coder`、数组长度并逐字节比对）。当两侧都可能为 `null` 时，推荐调用空安全的 `Objects.equals(a, b)`，或将已知非空常量放在左侧（`"OK".equals(status)`）。

忽略大小写比较可使用 `equalsIgnoreCase`，但该方法仅按固定 Unicode 大小写映射处理，涉及土耳其语等区域敏感转换时应结合显式 `Locale` 规范化。若需要把 `String` 与 `StringBuilder` 或其他 `CharSequence` 直接比对内容，可使用 `contentEquals`。

### `intern()` 的工作方式与适用边界

调用 `s.intern()` 时，JVM 会先查询 `StringTable`：若池中已存在内容相等的字符串，直接返回池中的规范引用；若不存在，JDK 7+ 会直接将当前堆对象 `s` 的引用登记入池（不再复制对象）并返回 `s` 本身。

`intern()` 只在“总数量极大、但去重后唯一值集合有限”的场景（如国家码、枚举标签、固定配置键）中能显著节省堆内存。如果对订单号、请求 UUID 这类几乎不重复的动态字符串频繁调用 `intern()`，不仅省不下内存，还会拉长 `StringTable` 哈希链并加重 GC 扫描负担。普通业务逻辑中判断字符串相等直接用 `equals` 即可，不必为使用 `==` 而主动入池。

下面的示例对比了常量折叠、运行期拼接、显式构造与 `intern()` 后的引用关系：

```java title="StringPoolAndEqualityDemo.java"
import java.util.Objects;

public class StringPoolAndEqualityDemo {
    public static void main(String[] args) {
        String literal = "java21";
        String folded = "java" + "21";

        final String finalPrefix = "java";
        String finalFolded = finalPrefix + "21";

        String varPrefix = "java";
        String runtimeConcat = varPrefix + "21";
        String explicitNew = new String("java21");

        System.out.println("literal == folded        : " + (literal == folded));
        System.out.println("literal == finalFolded   : " + (literal == finalFolded));
        System.out.println("literal == runtimeConcat : " + (literal == runtimeConcat));
        System.out.println("literal == explicitNew   : " + (literal == explicitNew));
        System.out.println("literal.equals(runtime)  : " + literal.equals(runtimeConcat));
        System.out.println("literal == runtime.intern: " + (literal == runtimeConcat.intern()));
        System.out.println("Objects.equals(null, s)  : " + Objects.equals(null, literal));

        // 首次出现于堆上的动态字符串，intern() 会直接将当前堆引用登记入池
        String fresh = new StringBuilder("kosmi").append("gen").toString();
        System.out.println("fresh == fresh.intern()  : " + (fresh == fresh.intern()));
    }
}
```

输出：

```text
literal == folded        : true
literal == finalFolded   : true
literal == runtimeConcat : false
literal == explicitNew   : false
literal.equals(runtime)  : true
literal == runtime.intern: true
Objects.equals(null, s)  : false
fresh == fresh.intern()  : true
```

## 字符串拼接与可变缓冲：`StringBuilder` 与 `StringBuffer`

### 单行拼接优化与循环拼接复杂度

单条表达式中的 `+` 拼接（例如 `String msg = "user=" + id + ", role=" + role;`）无需手动改写为 `StringBuilder`。自 JDK 9 起，`javac` 会将其编译为单条 `invokedynamic` 指令并交由 `StringConcatFactory.makeConcatWithConstants` 处理，运行期预先算出总字节长度与目标 `coder`，一次性分配最终 `byte[]`，比手写 `StringBuilder` 更紧凑。

但在循环体内反复执行 `res = res + item;` 时，编译器无法跨迭代复用缓冲区：第 `k` 次迭代都要分配新数组并重新复制前面已经累加的全部字符，总复制量达到 `1 + 2 + ... + n`，时间复杂度退化为 `O(n^2)`，同时制造大量短命中间数组。循环拼接必须使用 `StringBuilder`、`StringJoiner` 或 `String.join`。

### `String`、`StringBuilder`、`StringBuffer` 与 `StringJoiner` 对比

| 类型 | 可变性 | 线程安全 | 扩容策略 | 典型使用场景 |
| :--- | :--- | :--- | :--- | :--- |
| `String` | 不可变 | 天然线程安全 | 不可扩容 | 常量、方法参数、Map 键、单行 `+` 表达式 |
| `StringBuilder` | 可变 | 非线程安全 | 默认容量 16，扩容为 `oldCapacity * 2 + 2` | 单线程循环拼接、动态文本构造（首选） |
| `StringBuffer` | 可变 | 方法级 `synchronized` | 默认容量 16，扩容为 `oldCapacity * 2 + 2` | 历史遗留 API 兼容，新代码很少直接使用 |
| `StringJoiner` / `String.join` | 可变 / 静态方法 | 非线程安全 | 内部基于 `String[]` 延迟汇总 | 带分隔符、前后缀的列表拼装（如 CSV、`IN (...)`） |

`StringBuffer` 在现代代码中很少选用，原因在于它对每个 `append` 方法单独加监视器锁：在方法局部变量场景下纯属无谓开销；在真正的多线程共享场景下，单次 `append` 的锁也无法保证多步连续写入的原子性，仍需要在更高业务层级同步，或改为各线程独立构造再汇总。

如果能够大致估算结果长度，使用 `new StringBuilder(expectedCapacity)` 预设容量可以避免多次扩容与数组拷贝：

```java title="StringBuilderAndJoinDemo.java"
import java.util.List;
import java.util.StringJoiner;

public class StringBuilderAndJoinDemo {
    public static void main(String[] args) {
        List<String> tags = List.of("jdk21", "jvm", "gc");

        StringBuilder sb = new StringBuilder(32);
        for (int i = 0; i < tags.size(); i++) {
            if (i > 0) {
                sb.append(" | ");
            }
            sb.append('#').append(tags.get(i));
        }
        System.out.println("StringBuilder : " + sb);

        String joined = String.join(", ", tags);
        System.out.println("String.join   : " + joined);

        StringJoiner sj = new StringJoiner(", ", "[", "]");
        for (String tag : tags) {
            sj.add("\"" + tag + "\"");
        }
        System.out.println("StringJoiner  : " + sj);
    }
}
```

输出：

```text
StringBuilder : #jdk21 | #jvm | #gc
String.join   : jdk21, jvm, gc
StringJoiner  : ["jdk21", "jvm", "gc"]
```

## Unicode、UTF-16 编码与码点处理

### `char`、UTF-16 码元与代理对

Java 早期设计时 Unicode 仍停留在 16 位定长编码（UCS-2），因此 `char` 被定义为 16 位无符号整数（`0x0000` ~ `0xFFFF`）。随后 Unicode 扩展至 21 位（`U+0000` ~ `U+10FFFF`，超过 110 万个码位），UTF-16 随之演进为变长编码：

- **基本多文种平面（BMP，`U+0000` ~ `U+FFFF`）**：涵盖 ASCII、拉丁字母和常用汉字，每个码点占 **1 个 `char`**（1 个 UTF-16 码元）。
- **增补平面（Supplementary Planes，`U+10000` ~ `U+10FFFF`）**：涵盖生僻汉字（如 `𠮷` `U+20BB7`）、部分数学符号以及绝大多数 Emoji（如 `😀` `U+1F600`），每个码点由 **2 个连续 `char`** 组成的**代理对（Surrogate Pair）**表示：高代理项（`0xD800` ~ `0xDBFF`）在前，低代理项（`0xDC00` ~ `0xDFFF`）在后。

面向 `char` 设计的传统 API 以 UTF-16 码元为计量单位，在遇到增补平面字符时会与直观“字符数”产生偏差：

| API | 计量单位 | 对 `"𠮷"`（`U+20BB7`）的结果 | 风险说明 |
| :--- | :--- | :--- | :--- |
| `s.length()` | UTF-16 码元数（`char` 数） | 返回 `2` | 用作昵称或标题长度校验时，会把单个 Emoji 算作 2 个字符 |
| `s.charAt(0)` | 单个 UTF-16 码元 | 返回孤立的高代理项 `0xD842` | 无法独立表示原字符，显示为替换符号或 `?` |
| `s.substring(0, 1)` | 按 `char` 下标切分 | 截断代理对，留下非法孤立代理码元 | 写入 UTF-8 数据库或 JSON 序列化时可能损坏文本 |

### 码点遍历、安全截断与 UTF-8 编解码

处理可能包含 Emoji 或生僻字的文本时，应使用基于 Unicode 码点（Code Point）的 API：

- **统计码点数**：`s.codePointCount(0, s.length())`
- **按码点流式遍历**：`s.codePoints()` 返回 `IntStream`，产出完整 `int` 码点，配合 `Character.toString(cp)` 还原为单字符字符串
- **按码点安全截断**：先用 `codePointCount` 检查实际码点数，再用 `s.offsetByCodePoints(0, count)` 计算前 `count` 个码点对应的 `char` 结束下标，最后交给左闭右开的 `substring(0, endIndex)`

> 有些屏幕可见符号由多个码点组合而成，例如“基础字母 + 组合重音标记”或通过零宽连接符（ZWJ `U+200D`）拼装的家庭、国旗等复合 Emoji。按码点截断仍可能拆分这些组合序列；若业务需要严格按用户可见字形（字素簇，Grapheme Cluster）计数或截断，应借助 `java.text.BreakIterator.getCharacterInstance()` 按字素边界切分。

关于字符与字节数组互转：自 **JDK 18（JEP 400）** 起，Java 将默认字符集统一设定为 **UTF-8**，消除了 Windows（GBK/CP1252）与 Linux/macOS（UTF-8）下无参 `getBytes()` / `new String(bytes)` 行为不一致的问题。即便如此，涉及文件、网络或协议编解码的生产代码仍建议显式传入 `StandardCharsets.UTF_8`，让编码约定保持清晰：

```java title="UnicodeCodePointDemo.java"
import java.nio.charset.StandardCharsets;

public class UnicodeCodePointDemo {
    public static void main(String[] args) {
        String text = "A中𠮷😀";

        System.out.println("text              : " + text);
        System.out.println("UTF-16 char length: " + text.length());
        System.out.println("Unicode codePoints: " + text.codePointCount(0, text.length()));
        System.out.println("UTF-8 byte length : " + text.getBytes(StandardCharsets.UTF_8).length);

        System.out.println("each code point:");
        text.codePoints().forEach(cp ->
            System.out.printf("  U+%04X -> %s (charCount=%d)%n",
                cp, Character.toString(cp), Character.charCount(cp))
        );

        // 安全截取前 3 个码点："A中𠮷"
        int endIndex = text.offsetByCodePoints(0, 3);
        System.out.println("safe prefix(3)    : " + text.substring(0, endIndex));
    }
}
```

输出：

```text
text              : A中𠮷😀
UTF-16 char length: 6
Unicode codePoints: 4
UTF-8 byte length : 12
each code point:
  U+0041 -> A (charCount=1)
  U+4E2D -> 中 (charCount=1)
  U+20BB7 -> 𠮷 (charCount=2)
  U+1F600 -> 😀 (charCount=2)
safe prefix(3)    : A中𠮷
```

## 文本块（Text Blocks）与字符串格式化

### 文本块语法与编译期缩进剥离

书写多行 SQL、JSON 或 HTML 片段时，传统双引号字面量需要频繁转义 `\n` 与 `\"`。**JDK 15（JEP 378）** 正式引入文本块（Text Blocks），使用三引号 `"""` 包裹，且起始 `"""` 后必须紧跟换行符。

编译器会在编译期对文本块执行三步规范化处理，最终生成与普通字符串字面量无异的常量池条目，运行期零额外开销：

1. **统一换行符**：将源码中的 `\r\n` 和 `\r` 统一转换为 `\n`。
2. **剥离附带缩进（Incidental Whitespace）**：计算所有非空白行以及**结束 `"""` 所在行**中最靠左的缩进列号，将其作为公共缩进前缀从每一行左侧剥除。将结束 `"""` 单独向左移动，即可整体为正文保留期望的前导缩进；如果结束 `"""` 紧跟在最后一行内容末尾，则仅以各内容行的最小缩进为准，且结果末尾不带换行符。
3. **移除行尾空白并解析转义**：默认剥除每行末尾多余空格，同时支持两个文本块专用转义符——行尾反斜杠 `\` 用于抑制当前换行（源码折行、运行期保持单行），`\s` 转义为单个空格并阻止其之前的尾部空格被剥除（用于定宽对齐）。

### 格式化、`Locale` 与现代常用方法

字符串格式化主要通过静态方法 `String.format(Locale, pattern, args...)` 与 JDK 15 新增的实例方法 `template.formatted(args...)` 完成，后者配合文本块链式调用尤为顺手。常用占位符包括 `%s`（字符串）、`%d`（十进制整数）、`%.2f`（两位小数浮点）、`%n`（平台无关换行符）及位置索引 `%1$s`。

`formatted(...)` 与未指定区域参数的 `String.format(...)` 都会使用当前 JVM 默认 `Locale`。在德语、法语等区域设置下，`%.2f` 会把小数点格式化为逗号（`12,34`），破坏 JSON 或 CSV 结构。面向机器解析的文本应显式传入 `Locale.ROOT`。

JDK 11 起补充了一批遵循 Unicode 空白定义的常用方法，与历史方法存在明显区别：

- **`isBlank()` 与 `isEmpty()`**：`isEmpty()` 仅检查 `length() == 0`；`isBlank()` 在字符串全由空白字符组成（包括半角空格、制表符和全角空格 `\u3000`）时即返回 `true`。
- **`strip()` / `stripLeading()` / `stripTrailing()` 与 `trim()`**：`trim()` 只移除码位 `<= U+0020` 的 ASCII 控制字符与半角空格，无法去掉中文全角空格 `\u3000`；`strip()` 基于 `Character.isWhitespace` 识别全部 Unicode 空白字符，新代码应优先选用 `strip()`。
- **`lines()`、`repeat(n)`、`indent(n)`、`transform(fn)`**：分别用于按行产出 `Stream<String>`、重复文本、统一调整各行缩进，以及把字符串接入链式转换函数。

```java title="TextBlockAndFormatDemo.java"
import java.util.Locale;

public class TextBlockAndFormatDemo {
    public static void main(String[] args) {
        String json = """
                {
                  "service": "%s",
                  "port": %d,
                  "healthy": %b
                }
                """.formatted("order-api", 8080, true);
        System.out.print(json);

        String singleLine = """
                SELECT id, name \
                FROM users \
                WHERE active = 1""";
        System.out.println("singleLine : " + singleLine);

        String padded = """
                A \s
                BB\s""";
        padded.lines().forEach(line ->
            System.out.println("padded line: [" + line + "] len=" + line.length())
        );

        String rootDecimal = String.format(Locale.ROOT, "%.2f", 1234.5);
        String deDecimal = String.format(Locale.GERMANY, "%.2f", 1234.5);
        System.out.println("ROOT=" + rootDecimal + ", GERMANY=" + deDecimal);

        String withIdeographicSpace = "\u3000Java 21\u3000";
        System.out.println("trim()  -> [" + withIdeographicSpace.trim() + "]");
        System.out.println("strip() -> [" + withIdeographicSpace.strip() + "]");
        System.out.println("isEmpty=" + "\u3000".isEmpty() + ", isBlank=" + "\u3000".isBlank());
    }
}
```

输出：

```text
{
  "service": "order-api",
  "port": 8080,
  "healthy": true
}
singleLine : SELECT id, name FROM users WHERE active = 1
padded line: [A  ] len=3
padded line: [BB ] len=3
ROOT=1234.50, GERMANY=1234,50
trim()  -> [　Java 21　]
strip() -> [Java 21]
isEmpty=false, isBlank=true
```

类、对象与 Record 建模见 [面向对象与 Record](04-oop-classes-and-objects.md)；正则表达式与日期时间格式化见 [日期时间与正则表达式](../02-core-libraries/05-datetime-and-regex.md)。

## 习题

??? question "习题 1：推演字符串常量池与 `intern()` 的引用比较结果"

    不借助 IDE，手动推演下面 5 个 `boolean` 表达式在 JDK 21 下的输出结果，并说明各自对应的编译期或运行期原因。

    ```java
    String s1 = "hello";
    String s2 = "hel" + "lo";
    String part = "lo";
    String s3 = "hel" + part;
    final String finalPart = "lo";
    String s4 = "hel" + finalPart;
    String s5 = new String("hello");

    System.out.println(s1 == s2);
    System.out.println(s1 == s3);
    System.out.println(s1 == s4);
    System.out.println(s1 == s5);
    System.out.println(s1 == s3.intern());
    ```

    ??? note "参考解答"

        5 行结果依次为 `true`、`false`、`true`、`false`、`true`：

        1. `s1 == s2` 为 `true`：`"hel" + "lo"` 在编译期常量折叠为 `"hello"`，直接复用常量池中的同一实例。
        2. `s1 == s3` 为 `false`：`part` 是非 `final` 局部变量，`"hel" + part` 在运行期通过 `StringConcatFactory` 创建新的堆对象，不入常量池。
        3. `s1 == s4` 为 `true`：`finalPart` 是以字面量初始化的 `final` 局部变量，满足 JLS §15.29 编译期常量表达式条件，`"hel" + finalPart` 在编译期折叠为 `"hello"`。
        4. `s1 == s5` 为 `false`：`new String("hello")` 显式分配了新的 `String` 实例，引用与常量池对象不同（内容相等需用 `s1.equals(s5)` 比较）。
        5. `s1 == s3.intern()` 为 `true`：常量池中已存在 `"hello"`，`s3.intern()` 返回池中已有引用 `s1`。

??? question "习题 2：编写不破坏代理对的按码点安全截断函数"

    编写静态方法 `truncateByCodePoints(String text, int maxCodePoints)`：

    - 若 `text` 为 `null`，直接返回 `null`；
    - 若 `maxCodePoints < 0`，抛出 `IllegalArgumentException`；
    - 若 `text` 的总码点数不超过 `maxCodePoints`，原样返回 `text`；
    - 否则返回前 `maxCodePoints` 个完整 Unicode 码点并追加 `"..."`，确保不会将增补字符（如 `𠮷` 或 `😀`）截成孤立代理项。

    ??? note "参考解答"

        先通过 `codePointCount` 判断实际码点数量，再用 `offsetByCodePoints` 将码点计数转换为精确的 UTF-16 `char` 下标后调用 `substring`：

        ```java title="SafeTruncateExercise.java"
        public class SafeTruncateExercise {
            static String truncateByCodePoints(String text, int maxCodePoints) {
                if (maxCodePoints < 0) {
                    throw new IllegalArgumentException("maxCodePoints must be >= 0");
                }
                if (text == null) {
                    return null;
                }
                int total = text.codePointCount(0, text.length());
                if (total <= maxCodePoints) {
                    return text;
                }
                int endIndex = text.offsetByCodePoints(0, maxCodePoints);
                return text.substring(0, endIndex) + "...";
            }

            public static void main(String[] args) {
                String sample = "Hi😀𠮷Java";
                System.out.println("max 3 -> " + truncateByCodePoints(sample, 3));
                System.out.println("max 4 -> " + truncateByCodePoints(sample, 4));
                System.out.println("max 8 -> " + truncateByCodePoints(sample, 8));
            }
        }
        ```

        输出：

        ```text
        max 3 -> Hi😀...
        max 4 -> Hi😀𠮷...
        max 8 -> Hi😀𠮷Java
        ```

??? question "习题 3：排查 `trim()` 清理失败与文本块缩进错位"

    某数据清洗工具收到输入 `"\u3000  alice@example.com \u3000"`，原代码使用 `raw.trim()` 清理后两端仍残留空白。同时开发者用文本块生成带 2 个前导空格的 YAML 片段，实际输出却没有任何前导缩进：

    ```java
    String yaml = """
      user: %s
      active: true
      """.formatted("alice");
    ```

    请解释两处问题的原因，并给出修正后的完整程序。

    ??? note "参考解答"

        1. `\u3000` 是全角表意空格，码位大于 `U+0020`。`String.trim()` 只去除码位 `<= U+0020` 的字符，无法清除 `\u3000`，应改用支持完整 Unicode 空白字符定义的 `String.strip()`。
        2. 文本块以所有非空白行与结束 `"""` 所在行中的最左缩进列作为剥离基准。原代码中结束 `"""` 与 `user:` 左对齐，因此这两列空格全部被当作附带缩进剥离；将结束 `"""` 向左移 2 列，即可为内容保留 2 个前导空格：

        ```java title="StripAndTextBlockExercise.java"
        public class StripAndTextBlockExercise {
            public static void main(String[] args) {
                String raw = "\u3000  alice@example.com \u3000";
                String clean = raw.strip();

                String yaml = """
                          user: %s
                          active: true
                        """.formatted(clean);

                System.out.println("clean: [" + clean + "]");
                System.out.print(yaml);
            }
        }
        ```

        输出：

        ```text
        clean: [alice@example.com]
          user: alice@example.com
          active: true
        ```

## 参考资料

- [JDK 21 API: `java.lang.String`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/String.html)
- [JDK 21 API: `java.lang.StringBuilder`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/StringBuilder.html)
- [JEP 254: Compact Strings](https://openjdk.org/jeps/254)
- [JEP 378: Text Blocks](https://openjdk.org/jeps/378)
- [JEP 400: UTF-8 by Default](https://openjdk.org/jeps/400)
