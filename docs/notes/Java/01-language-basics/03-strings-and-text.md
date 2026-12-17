# 字符串与文本处理

编辑器限制文章标题最多 10 个字。输入 `Java📚`，眼睛看到 5 个符号，`length()` 却返回 6。

`String.length()` 数的是 UTF-16 码元。四个拉丁字母各占一个，最后的 📚 占两个。按 `substring(0, 5)` 截取，就会留下半个代理对。

## String 的不可变性与 Compact Strings 底层结构

### 调用 replace 以后，原字符串变了吗？

字符串建好后，内容就固定了。可以从下面几个地方看出来。

1. `String` 类声明为 `final`，不能通过继承来改写它的方法。
2. 构造 `String` 时，即使传入的是可变的 `char[]`，后续修改数组元素也不会改动已经生成的字符串。
3. `title.replace("初稿", "定稿")` 返回替换结果。只调用它，随后直接打印 `title`，仍会看到旧标题。想保留结果，需要写 `title = title.replace("初稿", "定稿");`。

字符串的内容固定下来之后，下面几件事就容易理解了。

- `String` 可以缓存算过的哈希值。把字符串当作 `HashMap` 的键，后续拼接字符串不会改变原来那个键。
- **天然线程安全**：不可变对象可在多线程间自由共享，无需同步锁。
- **支撑字符串常量池**：多个引用可以安全指向常量池中的同一个 `String` 实例，大幅降低堆内存占用。
- **系统调用安全性**：文件路径、网络连接地址、类加载全限定名和权限校验参数都以 `String` 传递，不可变性避免了校验通过后被调用方篡改的风险。

### JDK 9 Compact Strings（JEP 254）

在 JDK 8 及以前，`String` 底层统一使用 `private final char[] value`，每个字符固定占 **2 字节**。但大量真实应用的堆转储统计表明，服务端进程中超过 80% 的字符串仅包含 ASCII 或 ISO-8859-1（Latin-1）字符，每个 `char` 的高 8 位长期全为 `0`，造成近一半字符内存浪费。

从 **JDK 9（JEP 254）** 起，`String` 底层重构为 `byte[] value` 配合 1 字节编码标志 `byte coder`（默认开启 `-XX:+CompactStrings`）。

- **`LATIN1`（`coder == 0`）**：当字符串中所有字符都在 `U+0000` ~ `U+00FF` 范围内时，每个字符只占 **1 字节**。
- **`UTF16`（`coder == 1`）**：只要字符串中出现任意一个超出 `0xFF` 的字符（如中文或 Emoji），整个字符串的 `value` 数组统一按 UTF-16 编码存储，每个码元占 **2 字节**。

```mermaid
flowchart LR
    S1["String 对象: 'hello'"] -->|"coder = LATIN1 (0)"| B1["byte[5]: 'h','e','l','l','o' (5 B)"]
    S2["String 对象: '你好'"] -->|"coder = UTF16 (1)"| B2["byte[4]: 两个 UTF-16 码元 (4 B)"]
    S3["String 对象: 'hi中'"] -->|"含非 Latin-1 字符, 整体 UTF16"| B3["byte[6]: 三个 UTF-16 码元 (6 B)"]
```

同一机制也同步应用于 `StringBuilder` 与 `StringBuffer`（父类 `AbstractStringBuilder` 同样采用 `byte[] value + byte coder`）：初始按 `LATIN1` 分配，当首次追加非 Latin-1 字符时原地膨胀（inflate）为 `UTF16` 字节数组。

## 字符串常量池、`==` 与 `equals` 以及 `intern()`

### 常量池位置、编译期折叠与运行期拼接

HotSpot JVM 维护一个全局哈希表 `StringTable`（即字符串常量池，String Constant Pool）。自 **JDK 7** 起，字符串常量池已从永久代移至 **Java 堆（Heap）** 中，池内不再被引用的字符串可随常规 GC 回收（关于堆与元空间布局，详见 [JVM 内存与类加载机制](../03-concurrency-and-jvm/05-jvm-memory-and-classloading.md)）。

不同创建方式对常量池与对象身份的影响截然不同。

| 写法 | 编译期 / 运行期机制 | 对象位置与引用结果 |
| :--- | :--- | :--- |
| `String s = "java";` | 字面量进入类的运行时常量池，首次加载解析时登记到 `StringTable` | 指向常量池中的唯一规范实例 |
| `"ja" + "va"` | **编译期常量折叠**，`javac` 直接生成单个字面量 `"java"` | 与 `"java"` 指向同一常量池实例 |
| `final String a = "ja"; a + "va"` | `final` 局部变量配合字面量属于编译期常量表达式（JLS §15.29） | 同样在编译期折叠为 `"java"` |
| `String a = "ja"; a + "va"` | 含非 `final` 变量，JDK 9+ 编译为 `invokedynamic` 调用 `StringConcatFactory` | 运行期在堆上新建 `String`，**不自动入池** |
| `new String("java")` | 显式构造 | 新字符串和字面量的内容相同，引用不同。底层存储可以共享 |

### `==` 与 `equals` 判等规则

- **`==`** 比较的是两个引用是否指向堆中的**同一个对象地址**，绝不能用来判断业务字符串内容是否相等。
- **`equals(Object)`** 先检查引用是否相同，再校验类型、`coder` 与字节数组长度，最后逐字节比对内容。
- **`Objects.equals(a, b)`** 在两侧都可能为 `null` 时提供空安全比较。或者将已知非空常量放在左侧（`"OK".equals(status)`）。
- 忽略大小写比较用 `equalsIgnoreCase`（注意仅适用于常规 ASCII/简单映射，涉及土耳其语等区域敏感大小写应指定 `Locale`）。与 `StringBuilder` / `CharSequence` 跨类型比对内容可用 `contentEquals`。

### `intern()` 的工作方式与使用边界

调用 `s.intern()` 时。

- 如果 `StringTable` 中已存在与 `s` 内容相等的字符串，直接返回池中的规范引用；
- 如果不存在，在 JDK 7+ 中 `StringTable` 直接登记当前堆对象 `s` 的引用（不再复制整个对象），并返回 `s` 本身。

读到一个订单号就调一次 `intern()`，如果几乎没有重复值，查表的开销往往省不回来。字符串判等直接用 `equals`，不用先入池。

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

**输出**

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

## 字符串拼接与可变缓冲：StringBuilder 与 StringBuffer

### 为什么循环内用 `+` 会退化为二次复杂度

单行表达式 `String msg = "user=" + id + ", role=" + role;` 可以放心直接写 `+`：从 JDK 9 起，`javac` 会将其编译为单条 `invokedynamic` 指令（调用 `StringConcatFactory.makeConcatWithConstants`），运行期直接预计算总字节长度并一次性分配目标 `byte[]`，比手写 `StringBuilder` 更紧凑。

但在**循环体内**反复执行 `res = res + item;` 时，编译器无法跨循环迭代合并缓冲区：第 `k` 次迭代都必须分配新数组并把前面已累加的全部字符复制一遍，总拷贝字符数为 `1 + 2 + ... + n`，时间复杂度退化为 `O(n^2)`，同时制造大量短命垃圾数组。循环拼接必须使用 `StringBuilder` 或 `StringJoiner`。

### `String`、`StringBuilder`、`StringBuffer` 与 `StringJoiner` 对比

| 类型 | 可变性 | 线程安全 | 扩容策略 | 典型使用场景 |
| :--- | :--- | :--- | :--- | :--- |
| `String` | 不可变 | 天然线程安全 | 不可扩容 | 常量、方法参数、Map 键、单行 `+` 表达式 |
| `StringBuilder` | 可变 | 非线程安全 | 默认容量 16，扩容为 `oldCapacity * 2 + 2` | 单线程循环拼接、动态 SQL/文本构造（首选） |
| `StringBuffer` | 可变 | 方法级 `synchronized` | 默认容量 16，扩容为 `oldCapacity * 2 + 2` | 历史遗留 API 兼容，新代码很少直接使用 |
| `StringJoiner` / `String.join` | 可变 / 静态方法 | 非线程安全 | 内部基于 `String[]` 延迟汇总 | 带分隔符、前后缀的列表拼装（如 CSV、`IN (...)`） |

`StringBuffer` 之所以在现代 Java 中很少被选用，是因为它在每个 `append` 方法上加了监视器锁：在方法局部变量场景下纯属无谓同步开销。

而在真正的多线程共享场景中，单次 `append` 的锁也无法保证多次 `append` 构成的复合写入操作具备原子性，通常仍需在更高业务层次同步或改为每线程独立构造再汇总。

当能够大致估算最终文本长度时，使用带初始容量的构造器 `new StringBuilder(expectedCapacity)` 可以避免多次扩容与数组拷贝。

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

**输出**

```text
StringBuilder : #jdk21 | #jvm | #gc
String.join   : jdk21, jvm, gc
StringJoiner  : ["jdk21", "jvm", "gc"]
```

## Unicode、UTF-16 编码与码点（Code Point）处理

### `char` 是 UTF-16 码元，不是完整 Unicode 字符

Java 诞生时 Unicode 仍停留在 16 位定长编码（UCS-2），因此 `char` 被设计为 16 位无符号整数（`0x0000` ~ `0xFFFF`）。随着 Unicode 扩展到 21 位（`U+0000` ~ `U+10FFFF`，超过 110 万个码位），UTF-16 演进为变长编码。

- **基本多文种平面（BMP，`U+0000` ~ `U+FFFF`）**：涵盖 ASCII、拉丁字母、常见汉字，每个码点占 **1 个 `char`**（1 个 UTF-16 码元）。
- **增补平面（Supplementary Planes，`U+10000` ~ `U+10FFFF`）**：涵盖生僻汉字（如 `𠮷` `U+20BB7`）、数学符号与绝大多数 Emoji（如 `😀` `U+1F600`），每个码点必须由 **2 个连续 `char`** 组成的**代理对（Surrogate Pair）**表示：高代理项（`0xD800` ~ `0xDBFF`）在前，低代理项（`0xDC00` ~ `0xDFFF`）在后。

这直接导致三类面向 `char` 的经典 API 在遇到增补字符时出现偏差。

| API | 计量单位 | 对 `"𠮷"`（`U+20BB7`）的结果 | 风险说明 |
| :--- | :--- | :--- | :--- |
| `s.length()` | UTF-16 码元数（`char` 数） | 返回 `2` | 并非真实字符数，用来限制昵称长度会把 Emoji 算作 2 个字 |
| `s.charAt(0)` | 单个 UTF-16 码元 | 返回孤立的高代理项 `0xD842` | 无法独立表示原字符，输出为乱码 `?` |
| `s.substring(0, 1)` | 按 `char` 下标切分 | 截断代理对，产生非法孤立代理字符 | 写入 UTF-8 数据库或 JSON 序列化时可能损坏数据 |

### 正确的码点遍历、截断与 UTF-8 编解码

处理包含 Emoji 或生僻字的文本时，应使用基于码点（Code Point）的 API。

- **统计码点数**：`s.codePointCount(0, s.length())`
- **按码点流式遍历**：`s.codePoints()`（返回 `IntStream`，元素为完整 `int` 码点，配合 `Character.toString(cp)` 转回单字符字符串）
- **按码点安全定位下标**：`s.offsetByCodePoints(0, count)` 计算前 `count` 个码点对应的精确 `char` 偏移量，再交给 `substring(0, endIndex)`。

此外，如果业务需要处理由零宽连接符（ZWJ `U+200D`）或组合变音符号拼成的复合 Emoji（如家庭表情、国旗），单个用户可见符号（字素簇 Grapheme Cluster）可能包含多个码点，此时需借助 `java.text.BreakIterator.getCharacterInstance()` 按字素边界切分。

关于字符与字节转换：自 **JDK 18（JEP 400）** 起，Java 将默认字符集统一锁定为 **UTF-8**，消除了 Windows（GBK/CP1252）与 Linux/macOS（UTF-8）之间无参 `getBytes()` / `new String(bytes)` 行为不一致的历史顽疾。尽管如此，生产代码仍建议显式传入 `StandardCharsets.UTF_8`，让编码契约一目了然。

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

**输出**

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

### JDK 15 文本块（JEP 378）与缩进剥离规则

编写多行 SQL、JSON 或 HTML 片段时，传统双引号字符串充斥着 `\n` 与 `\"` 转义，极难阅读。**JDK 15（JEP 378）** 正式引入文本块（Text Blocks），使用三引号 `"""` 包裹，开头的 `"""` 后必须紧跟换行符。

编译器会在编译期自动对文本块执行三步规范化处理（运行期零额外开销，最终仍作为普通字符串字面量入池）。

1. **统一换行符**：将源码中的 `\r\n` 和 `\r` 统一转为 `\n`。
2. **剥离附带缩进（Incidental Whitespace）**：找出所有非空白行以及**结束 `"""` 所在行**中最靠左的缩进列号，将其作为公共前缀从每一行左侧剥除。把结束 `"""` 单独向左移动，就能整体为文本块保留期望的前导缩进。若结束 `"""` 紧跟最后一行内容末尾，则只看各内容行的最小缩进且末尾不含换行符。
3. **移除每行尾部空白并解析转义**：默认剥除每行末尾多余空格，同时新增两个文本块专用转义符：
   - 行尾反斜杠 `\`：抑制当前行的换行符（用于源码折行、运行期保持单行）；
   - `\s`：转义为单个空格并阻止其之前的尾部空格被剥除（用于定宽对齐文本）。

### 格式化、`Locale` 与现代常用方法

Java 提供两套常用格式化入口：静态方法 `String.format(Locale, pattern, args...)` 与 JDK 15 新增的实例方法 `template.formatted(args...)`，后者与文本块链式配合尤为自然。常用占位符包括 `%s`（字符串）、`%d`（十进制整数）、`%.2f`（保留两位小数浮点）、`%n`（平台无关换行符）及位置索引 `%1$s`。

需要注意的区域化边界：`formatted(...)` 和无 `Locale` 参数的 `String.format(...)` 都依赖当前 JVM 默认 `Locale`。

在德语、法语等默认区域下，`%.2f` 会把小数点渲染为逗号（`12,34`），破坏 JSON 或 CSV 格式。生成面向机器解析的文本时应显式使用 `String.format(Locale.ROOT, ...)`。

此外，JDK 11 起补充了一批更符合 Unicode 语义的字符串方法，应注意与旧方法的区别。

- **`isBlank()` vs `isEmpty()`**：`isEmpty()` 仅检查 `length() == 0`；`isBlank()` 在字符串仅含空白字符（包括空格、制表符、全角空格 `\u3000`）时即返回 `true`。
- **`strip()` / `stripLeading()` / `stripTrailing()` vs `trim()`**：`trim()` 只剥离码位 `<= U+0020` 的 ASCII 控制字符与半角空格，**无法移除中文全角空格 `\u3000`**；`strip()` 基于 `Character.isWhitespace` 识别全部 Unicode 空白字符，现代代码应优先使用 `strip()`。
- **`lines()`、`repeat(n)`、`indent(n)`、`transform(fn)`**：分别用于按行返回 `Stream<String>`、重复字符串、统一调整每行缩进，以及把字符串喂给函数式流水线。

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

**输出**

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

继续阅读类、对象与 Record 建模，见 [面向对象与 Record](04-oop-classes-and-objects.md)。

若需学习正则表达式与日期时间格式化，见 [日期时间与正则表达式](../02-core-libraries/05-datetime-and-regex.md)。

## 注意事项

要取前五个码点，可以先用 `codePointCount` 检查长度，再用 `offsetByCodePoints(0, 5)` 算出 `substring` 的结束下标。两个下标都从 0 开始，后者不包含在截取结果里。

一个带重音的字母有时由基本字母和组合标记组成。按码点截断仍可能把它们分开。若限制的是屏幕上看见的字符数，还要按字素簇划分。

## 习题

??? question "习题 1　推演字符串常量池与 `intern()` 的引用比较结果"

    不借助 IDE，先手动推演下面 5 个 `boolean` 表达式在 JDK 21 下的打印结果，再核对原因。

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
        2. `s1 == s3` 为 `false`：`part` 是普通非 `final` 局部变量，`"hel" + part` 在运行期通过 `StringConcatFactory` 创建新的堆对象，不入常量池。
        3. `s1 == s4` 为 `true`：`finalPart` 是以字面量初始化的 `final` 局部变量，满足 JLS §15.29 编译期常量表达式条件，`"hel" + finalPart` 在编译期折叠为 `"hello"`。
        4. `s1 == s5` 为 `false`。`new String("hello")` 得到了新对象，内容相等可以用 `s1.equals(s5)` 验证。
        5. `s1 == s3.intern()` 为 `true`：常量池中已存在 `"hello"`，`s3.intern()` 返回池中已有引用 `s1`。

??? question "习题 2　编写不破坏代理对的按码点安全截断函数"

    编写静态方法 `truncateByCodePoints(String text, int maxCodePoints)`。
    - 若 `text` 为 `null`，直接返回 `null`；
    - 若 `maxCodePoints < 0`，抛出 `IllegalArgumentException`；
    - 若 `text` 的总码点数不超过 `maxCodePoints`，原样返回 `text`；
    - 否则返回前 `maxCodePoints` 个完整 Unicode 码点并追加 `"..."`，确保不会把增补字符（如 `𠮷` 或 `😀`）截成孤立代理项。

    ??? note "参考解答"

        使用 `codePointCount` 判断实际码点数量，用 `offsetByCodePoints` 将码点计数安全映射为 UTF-16 `char` 索引后再 `substring`。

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

        **输出**

        ```text
        max 3 -> Hi😀...
        max 4 -> Hi😀𠮷...
        max 8 -> Hi😀𠮷Java
        ```

??? question "习题 3　排查 `trim()` 清理失败与文本块缩进错位"

    某数据清洗工具收到用户输入 `"\u3000  alice@example.com \u3000"`，原代码使用 `raw.trim()` 清理后发现两端仍残留空白。同时开发者用文本块生成缩进为 2 个空格的 YAML 片段，但实际输出没有任何前导空格。

    ```java
    String yaml = """
      user: %s
      active: true
      """.formatted("alice");
    ```

    请解释两处问题的原因，并给出修正后的完整代码。

    ??? note "参考解答"

        1. `\u3000` 是全角表意空格，码位大于 `U+0020`。`String.trim()` 只去除码位 `<= U+0020` 的字符，因此无法清除 `\u3000`。应改用支持完整 Unicode 空白字符定义的 `String.strip()`。
        2. 文本块以“所有非空行与结束 `"""` 中的最左缩进列”作为剥离基准。原代码中结束 `"""` 与 `user:` 左对齐，因此这两列空格都被视为附带缩进而被剥光。将结束 `"""` 向左移 2 列，即可为内容保留 2 个前导空格：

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

        **输出**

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
