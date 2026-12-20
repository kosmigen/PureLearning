# 基础语法与数据类型

本文整理 Java 的源文件结构、原始数据类型与默认值、IEEE 754 浮点与 `BigDecimal` 精确算术、包装类与自动装拆箱、类型转换与整数溢出，以及局部变量类型推断（`var`）。示例基于 JDK 21 LTS（除 `Math.absExact` 为 JDK 15 新增外，其余特性均适用于 Java 11+）。

## 源文件结构、类声明与 `main` 入口

### 编译单元与命名约束

每个 `.java` 源文件都是一个独立的编译单元，顶层声明遵循固定的出现顺序：

1. **包声明（`package`）**：可选，最多一条，必须位于所有非注释代码的最前面。包名全小写并按域名反转层级映射磁盘目录（如 `package com.example.order;` 对应 `com/example/order/`）。
2. **导入声明（`import`）**：可选，用于引入其他包的类型或静态成员。`java.lang.*` 下的类型（如 `String`、`System`、`Math`、`Integer`）由编译器自动导入，无需显式声明。
3. **顶层类型声明**：包括 `class`、`interface`、`enum` 和 `record`。一个源文件最多声明一个 `public` 顶层类型，且其名称必须与文件名完全一致（区分大小写）。

当通过通配符导入（如 `import java.util.*;` 与 `import java.awt.*;`）同时引入同名类型 `List` 时，直接写 `List` 会触发编译期歧义错误。此时应显式单类型导入常用类（`import java.util.List;`），另一类在使用处写全限定名。

### `main` 入口与命令行参数

常规 Java 程序的启动入口签名为：

```java
public static void main(String[] args)
```

`public` 保证 JVM 启动器能够跨包访问入口方法，`static` 允许在未实例化类的前提下直接调用，`void` 表示不通过返回值向操作系统传递退出码（需要自定义退出码时调用 `System.exit(code)`）。命令行传入的参数按空白拆分后依次装入 `args` 数组，例如运行 `java App red blue` 时 `args[0]` 为 `"red"`、`args[1]` 为 `"blue"`；未传参数时 `args` 是长度为 `0` 的空数组，而不是 `null`。

> 在 JDK 21 中，省略类壳和 `static` 的实例 `main` 方法（JEP 445）仍处于预览阶段，生产项目与本文示例统一使用标准静态 `main` 入口。

### 注释、标识符与上下文关键字

Java 提供三种注释形式：单行注释 `//`、不可嵌套的块注释 `/* ... */`，以及供 `javadoc` 提取生成 API 文档的文档注释 `/** ... */`。

标识符区分大小写，首字符可为字母、下划线 `_` 或美元符号 `$`，后续字符还可包含数字（生成代码常用 `$`，业务代码通常避免使用）。自 JDK 9 起，单独的下划线 `_` 被列为保留关键字，不能再作为变量名。常见命名约定如下：

- **类、接口、枚举、Record**：`PascalCase`（如 `OrderService`）
- **方法、局部变量、实例字段**：`camelCase`（如 `totalAmount`）
- **静态常量（`static final`）**：`UPPER_SNAKE_CASE`（如 `MAX_RETRY_COUNT`）

为了保持向后兼容，Java 后期新增的 `var`、`yield`、`record`、`sealed`、`permits`、`when` 等词均设计为**上下文关键字（Contextual Keywords）**——它们仅在特定语法位置生效，在其他位置仍可作为合法标识符。虽然如下例中写成 `int var = 10;` 可以通过编译，实际开发中应避免用上下文关键字命名变量：

```java title="SourceStructureDemo.java"
import static java.lang.Math.PI;

public class SourceStructureDemo {
    private static final int MAX_RETRY_COUNT = 3;

    public static void main(String[] args) {
        int var = 10; // var 是上下文关键字，可作为普通变量名但不推荐
        double radius = 2.0;
        double area = PI * radius * radius;

        System.out.println("MAX_RETRY_COUNT = " + MAX_RETRY_COUNT);
        System.out.println("var = " + var);
        System.out.printf("area = %.2f%n", area);
        System.out.println("args length = " + args.length);
    }
}
```

输出：

```text
MAX_RETRY_COUNT = 3
var = 10
area = 12.57
args length = 0
```

## 8 种原始数据类型与默认值

Java 将类型划分为**原始类型（Primitive Types）**与**引用类型（Reference Types）**。8 种原始类型直接保存数值本身，不继承 `Object`，在局部变量表与操作数栈中按值传递，也不存在 `null` 状态：

| 类型 | 类别 | 位宽 | 取值范围 | 字段默认值 | 字面量与后缀示例 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `byte` | 有符号整数 | 8 bit（1 B） | `-128` ~ `127`（`-2^7` ~ `2^7 - 1`） | `0` | `byte b = 127;` |
| `short` | 有符号整数 | 16 bit（2 B） | `-32768` ~ `32767`（`-2^15` ~ `2^15 - 1`） | `0` | `short s = 10_000;` |
| `int` | 有符号整数 | 32 bit（4 B） | `-2147483648` ~ `2147483647`（`-2^31` ~ `2^31 - 1`） | `0` | `42`, `0xFF`, `0b1010_0101` |
| `long` | 有符号整数 | 64 bit（8 B） | `-2^63` ~ `2^63 - 1`（约 ±9.22 × 10¹⁸） | `0L` | `10_000_000_000L`（推荐大写 `L`） |
| `float` | IEEE 754 单精度 | 32 bit（4 B） | 约 ±3.40 × 10³⁸（6~7 位有效十进制数字） | `0.0f` | `3.14f`, `1.5e-3F` |
| `double` | IEEE 754 双精度 | 64 bit（8 B） | 约 ±1.79 × 10³⁰⁸（15~17 位有效十进制数字） | `0.0d` | `3.14`, `2.5e10` |
| `char` | 无符号 UTF-16 码元 | 16 bit（2 B） | `0` ~ `65535`（`'\u0000'` ~ `'\uffff'`） | `'\u0000'` | `'A'`, `'中'`, `'\u4E2D'` |
| `boolean` | 布尔逻辑值 | JVM 规范未固定 | `true` 或 `false` | `false` | `true`, `false` |

JVM 字节码指令集中没有专门操作单个 `boolean` 的指令。在 HotSpot 虚拟机中，单个 `boolean` 局部变量在栈帧的局部变量表里按 `int` 处理（占 1 个 4 字节槽位），而 `boolean[]` 数组则按 `byte[]` 的方式编码，每个元素占 **1 字节**。

整数字面量默认类型为 `int`，浮点字面量默认类型为 `double`。因此 `long n = 3_000_000_000;`（超出 `int` 上限却未加 `L` 后缀）和 `float f = 3.14;`（未加 `f` 后缀）都会直接编译失败。JDK 7 起数字字面量支持在数字间插入下划线 `_` 提高可读性（如 `1_000_000`、`0xCA_FE_BA_BE`），但 `_` 不能位于数字首尾、紧邻小数点，也不能紧贴 `0x`、`0b`、`L`、`f` 等前后缀。

> 类的实例字段、静态字段和数组元素在堆上分配时会自动清零并获得上表中的默认值（引用类型为 `null`）；方法内的**局部变量没有默认值**，编译器会依据 JLS §16 执行明确赋值检查（Definite Assignment），读取未初始化的局部变量将直接报编译错误。

```java title="PrimitiveDefaultsDemo.java"
public class PrimitiveDefaultsDemo {
    static byte defaultByte;
    static int defaultInt;
    static long defaultLong;
    static double defaultDouble;
    static char defaultChar;
    static boolean defaultBoolean;
    static String defaultRef;

    public static void main(String[] args) {
        int binaryMask = 0b1010_0101;
        long worldPop = 8_100_000_000L;

        System.out.println("byte range   : " + Byte.MIN_VALUE + " .. " + Byte.MAX_VALUE);
        System.out.println("int range    : " + Integer.MIN_VALUE + " .. " + Integer.MAX_VALUE);
        System.out.println("char range   : " + (int) Character.MIN_VALUE + " .. " + (int) Character.MAX_VALUE);
        System.out.println("binaryMask   : " + binaryMask + ", worldPop: " + worldPop);
        System.out.println("defaults     : byte=" + defaultByte
                + ", int=" + defaultInt
                + ", long=" + defaultLong
                + ", double=" + defaultDouble
                + ", charCode=" + (int) defaultChar
                + ", boolean=" + defaultBoolean
                + ", ref=" + defaultRef);
    }
}
```

输出：

```text
byte range   : -128 .. 127
int range    : -2147483648 .. 2147483647
char range   : 0 .. 65535
binaryMask   : 165, worldPop: 8100000000
defaults     : byte=0, int=0, long=0, double=0.0, charCode=0, boolean=false, ref=null
```

## 浮点表示（IEEE 754）与 `BigDecimal` 精确计算

### 二进制浮点舍入与特殊值

Java 的 `float` 与 `double` 遵循 **IEEE 754** 浮点标准：

- `float`（32 位）：1 位符号位 + 8 位指数位 + 23 位尾数位（加上规格化隐含前导 1，提供 24 位二进制有效精度）。
- `double`（64 位）：1 位符号位 + 11 位指数位 + 52 位尾数位（提供 53 位二进制有效精度）。

分母含有质因数 `5` 的十进制小数无法用有限位二进制精确表示。例如十进制 `0.1` 的二进制展开是无限循环小数 `0.0001100110011...`，截断到 52 位尾数后必然带入微小舍入误差，所以 `0.1 + 0.2` 的结果是 `0.30000000000000004` 而非 `0.3`。科学计算或几何判断中通常以容差 `Math.abs(a - b) < 1e-9` 替代直接 `a == b`。

浮点运算对除零和异常值的处理与整数不同：整数除零（`1 / 0`）会抛出 `ArithmeticException`，而浮点除零不会抛出异常，按 IEEE 754 产出 `Infinity`（`1.0 / 0.0`）、`-Infinity`（`-1.0 / 0.0`）或 `NaN`（`0.0 / 0.0`）。按照规范，`NaN` 与任何值（包括它自己）执行 `==` 均返回 `false`，检查特殊浮点值应调用 `Double.isNaN(x)` 或 `Double.isFinite(x)`。

### 使用 `BigDecimal` 进行精确十进制计算

金额、汇率、税率和积分结算这类不能容忍二进制舍入误差的场景，应使用 `java.math.BigDecimal`（或者统一以最小货币单位“分”存为 `long`）。

构造 `BigDecimal` 时应优先传入字符串 `new BigDecimal("0.1")`，或在已知来源为 `double` 时调用 `BigDecimal.valueOf(double)`。直接调用 `new BigDecimal(0.1)` 会把 `double` 底层已经失真的二进制近似值原样展开成 55 位小数；`BigDecimal.valueOf(0.1)` 内部先通过 `Double.toString(0.1)` 转成规范字符串再构造，结果更符合十进制预期。两者在标度（scale）上仍有细微差别：`new BigDecimal("0.10")` 会保留 2 位小数标度，而 `BigDecimal.valueOf(0.10)` 在传入 `double` 时末尾的 `0` 已经丢失，因此金额的显示精度与舍入时机应在业务规则中显式约定。

比较两个 `BigDecimal` 的数值大小应使用 `compareTo(...) == 0`，而不是 `equals`。`BigDecimal.equals` 会同时核对数值和标度，因此 `new BigDecimal("1.0").equals(new BigDecimal("1.00"))` 返回 `false`，而 `compareTo` 只比较数值本身，返回 `0`（同样地，将 `BigDecimal` 放进 `HashMap` 键或 `HashSet` 时，标度不同会导致它们被视为不同键）。

执行除法时，若商是无限循环小数（如 `100.00 / 3`），无舍入参数的 `divide(divisor)` 会抛出 `ArithmeticException`。调用除法应显式指定保留小数位与舍入模式，例如 `divide(divisor, 2, RoundingMode.HALF_UP)` 或传入 `MathContext`：

```java title="FloatingAndBigDecimalDemo.java"
import java.math.BigDecimal;
import java.math.RoundingMode;

public class FloatingAndBigDecimalDemo {
    public static void main(String[] args) {
        System.out.println("0.1 + 0.2 = " + (0.1 + 0.2));
        System.out.println("1.0 / 0.0 = " + (1.0 / 0.0));
        double nan = 0.0 / 0.0;
        System.out.println("nan == nan: " + (nan == nan) + ", isNaN: " + Double.isNaN(nan));

        BigDecimal fromDouble = new BigDecimal(0.1);
        BigDecimal fromString = new BigDecimal("0.1");
        BigDecimal fromValueOf = BigDecimal.valueOf(0.1);
        System.out.println("new BigDecimal(0.1)  = " + fromDouble);
        System.out.println("new BigDecimal(\"0.1\")= " + fromString);
        System.out.println("valueOf(0.1)         = " + fromValueOf);

        BigDecimal a = new BigDecimal("1.0");
        BigDecimal b = new BigDecimal("1.00");
        System.out.println("1.0 equals 1.00    : " + a.equals(b));
        System.out.println("1.0 compareTo 1.00 : " + a.compareTo(b));

        BigDecimal total = new BigDecimal("100.00");
        BigDecimal share = total.divide(new BigDecimal("3"), 2, RoundingMode.HALF_UP);
        System.out.println("100.00 / 3 (HALF_UP) = " + share);
    }
}
```

输出：

```text
0.1 + 0.2 = 0.30000000000000004
1.0 / 0.0 = Infinity
nan == nan: false, isNaN: true
new BigDecimal(0.1)  = 0.1000000000000000055511151231257827021181583404541015625
new BigDecimal("0.1")= 0.1
valueOf(0.1)         = 0.1
1.0 equals 1.00    : false
1.0 compareTo 1.00 : 0
100.00 / 3 (HALF_UP) = 33.33
```

## 包装类型、自动装箱拆箱与缓存池

### 包装类与编译期装拆箱展开

Java 泛型不支持原始类型（无法写 `List<int>`），数据库可空列或 JSON 字段也需要表达 `null`，因此每种原始类型都对应一个不可变的引用包装类：`Byte`、`Short`、`Integer`、`Long`、`Float`、`Double`、`Character`、`Boolean`。

自 JDK 5 引入自动装箱（Autoboxing）和自动拆箱（Unboxing）后，编译器会在字节码生成阶段自动补全转换调用：

- 装箱：`Integer x = 100;` 编译为 `Integer x = Integer.valueOf(100);`
- 拆箱：`int y = x;` 编译为 `int y = x.intValue();`

包装类的公有构造器（如 `new Integer(100)`）自 JDK 9 起已标记 `@Deprecated(since = "9", forRemoval = true)`，应始终通过 `valueOf(...)` 或自动装箱获取实例以复用内部缓存。

### 包装类缓存范围与内存关系

调用 `valueOf` 时，整型与字符包装类会先查内部缓存池，仅在超出缓存范围时才在堆上分配新对象：

| 包装类 | 缓存区间 | 是否可配置 |
| :--- | :--- | :--- |
| `Byte`、`Short`、`Long` | `[-128, 127]` | 不可配置 |
| `Integer` | `[-128, 127]`（默认） | 可通过 JVM 参数 `-XX:AutoBoxCacheMax=<size>` 调大上限 |
| `Character` | `[0, 127]` | 不可配置 |
| `Boolean` | `Boolean.TRUE` / `Boolean.FALSE` | 固定两个静态单例 |
| `Float`、`Double` | 无缓存 | 每次 `valueOf` 均创建新对象 |

下图对比了落在 `IntegerCache` 范围内（`100`）与超出范围（`200`）时的对象引用关系：

```mermaid
flowchart LR
    subgraph STACK["栈帧局部变量"]
        A["a (Integer)"]
        B["b (Integer)"]
        C["c (Integer)"]
        D["d (Integer)"]
    end
    subgraph HEAP["Java 堆"]
        CACHE["IntegerCache [-128..127] 缓存的 Integer(100)"]
        OBJ1["新分配堆对象 Integer(200) 实例一"]
        OBJ2["新分配堆对象 Integer(200) 实例二"]
    end
    A -->|"Integer.valueOf(100)"| CACHE
    B -->|"Integer.valueOf(100)"| CACHE
    C -->|"Integer.valueOf(200)"| OBJ1
    D -->|"Integer.valueOf(200)"| OBJ2
```

### 判等、空值拆箱与循环装箱开销

由于 `IntegerCache` 的存在，两个值为 `100` 的 `Integer` 用 `==` 比较会返回 `true`，换成 `200` 却变成 `false`——`==` 在两个引用类型之间始终比较对象地址，包装类按值判等应使用 `Objects.equals(x, y)` 或 `x.equals(y)`。而包装类与原始类型用 `==` 比较（如 `c == 200`）时，包装类会自动拆箱为 `int` 再按数值比较。

对值为 `null` 的包装对象执行拆箱会直接抛出 `NullPointerException`。除了显式赋值和算术运算，三元运算符里也很容易踩中这一问题：当 `flag ? integerObj : 0` 混用包装类 `Integer` 和原始类型 `int` 时，依据 JLS §15.25.2，整个三元表达式的结果类型会提升为 `int`。如果 `flag` 为 `true` 且 `integerObj` 为 `null`，即便最终要赋给 `Integer` 变量，JVM 也会先调用 `integerObj.intValue()` 拆箱从而抛出空指针异常。

在热点循环中同样需要留意隐式装箱的堆分配开销。例如写成 `Long sum = 0L; for (...) sum += i;`，每轮迭代都会展开为 `Long.valueOf(sum.longValue() + i)`，超过 `127` 后每次累加都会在堆上分配新的 `Long` 实例，应改用原始类型 `long sum = 0L;` 累加。

下面的示例演示了缓存范围内外的引用比较、混合原始类型比较以及拆箱 `null` 的结果：

```java title="BoxingAndCacheDemo.java"
import java.util.Objects;

public class BoxingAndCacheDemo {
    public static void main(String[] args) {
        Integer a = 100;
        Integer b = 100;
        Integer c = 200;
        Integer d = 200;

        System.out.println("100 == 100        : " + (a == b));
        System.out.println("200 == 200        : " + (c == d));
        System.out.println("Objects.equals    : " + Objects.equals(c, d));
        System.out.println("Integer(200) == 200: " + (c == 200));

        Integer nullable = null;
        try {
            int unboxed = nullable;
            System.out.println(unboxed);
        } catch (NullPointerException e) {
            System.out.println("unboxing null -> " + e.getClass().getSimpleName());
        }
    }
}
```

输出：

```text
100 == 100        : true
200 == 200        : false
Objects.equals    : true
Integer(200) == 200: true
unboxing null -> NullPointerException
```

## 类型转换、数值提升与整数溢出

### 隐式拓宽转换与精度丢失

将窄范围类型赋给宽范围类型时，编译器允许执行**隐式拓宽转换（Widening Primitive Conversion）**：

- `byte -> short -> int -> long -> float -> double`
- `char -> int -> long -> float -> double`

因为 `byte`、`short` 有符号而 `char` 无符号，三者之间不能隐式互转，必须显式强转。

允许隐式拓宽并不代表没有精度损失：`int` 拥有 31 位数值精度，而 `float` 的有效尾数只有 24 位（连续整数精度上限 `16_777_216`）；`long` 拥有 63 位数值精度，而 `double` 的有效尾数只有 53 位（上限 `9_007_199_254_740_992`）。大整数隐式拓宽为浮点类型时会发生静默舍入。

### 缩窄转换、二元数值提升与复合赋值

从宽类型转为窄类型必须写强制类型转换（Narrowing Primitive Conversion）。整型缩窄直接保留低位二进制补码并丢弃高位；浮点转整型则向零截断小数部分，超出目标范围时饱和截断为目标类型的 `MAX_VALUE` 或 `MIN_VALUE`。

在算术运算中，右侧表达式的类型在赋值之前就已经确定，并按**二元数值提升（Binary Numeric Promotion，JLS §5.6）**规则决定运算宽度：若任一操作数为 `double`、`float` 或 `long`，另一操作数依次提升至相同类型；否则所有操作数（包括 `byte`、`short`、`char`）统一提升为 `int`。日常代码中常见以下几种表现：

- **赋值前的整数截断与溢出**：`double hours = 7 / 60;` 会先按 `int` 做整除得到 `0`，赋值时再拓宽为 `0.0`，需要把分母写成 `60.0` 或显式强转 `(double) 7 / 60`。同理，若 `seconds` 为 `int`，`long millis = seconds * 1000;` 仍按 32 位 `int` 相乘，数值较大时会先溢出再拓宽；写成 `seconds * 1000L` 才能让乘法提升到 `long` 执行。
- **窄整型算术的编译检查**：`byte b1 = 10, b2 = 20; byte b3 = b1 + b2;` 无法编译，因为 `b1 + b2` 已提升为 `int`。
- **复合赋值的隐式缩窄**：与上面相反，`b1 += 200;` 可以直接通过编译。依据 JLS §15.26.2，复合赋值 `E1 op= E2` 等价于 `E1 = (T1)((E1) op (E2))`，内含一次隐式强制缩窄转换，超出范围时会静默回绕而不报错。

### 整数补码溢出与精确算术

Java 整型算术默认按二进制补码静默回绕（Wrap-around），不抛出溢出异常。`Integer.MAX_VALUE + 1` 会回绕为 `Integer.MIN_VALUE`（`-2147483648`）；同样地，`Math.abs(Integer.MIN_VALUE)` 的返回值依然是 **`-2147483648`**，因为 32 位有符号整数的最大正值是 `2^31 - 1`，无法容纳 `+2^31`。

在计费、库存扣减、偏移量计算等对溢出敏感的场景下，应优先调用 `Math` 提供的精确算术方法：`Math.addExact`、`Math.subtractExact`、`Math.multiplyExact`、`Math.toIntExact` 以及 `Math.absExact`（JDK 15+），一旦溢出即刻抛出 `ArithmeticException`：

```java title="ConversionAndOverflowDemo.java"
public class ConversionAndOverflowDemo {
    public static void main(String[] args) {
        double wrongHours = 7 / 60;
        double rightHours = 7 / 60.0;
        System.out.println("7 / 60 -> " + wrongHours + ", 7 / 60.0 -> " + rightHours);

        int bigInt = 16_777_217; // 2^24 + 1
        float asFloat = bigInt;
        System.out.println("bigInt = " + bigInt + ", asFloat -> int = " + (int) asFloat);

        byte b = 10;
        b += 200; // 等价于 b = (byte) (b + 200)，即 (byte) 210 -> -46
        System.out.println("byte 10 += 200 -> " + b);

        System.out.println("MAX_VALUE + 1  -> " + (Integer.MAX_VALUE + 1));
        System.out.println("abs(MIN_VALUE) -> " + Math.abs(Integer.MIN_VALUE));

        try {
            Math.addExact(Integer.MAX_VALUE, 1);
        } catch (ArithmeticException e) {
            System.out.println("addExact -> " + e.getMessage());
        }
    }
}
```

输出：

```text
7 / 60 -> 0.0, 7 / 60.0 -> 0.11666666666666667
bigInt = 16777217, asFloat -> int = 16777216
byte 10 += 200 -> -46
MAX_VALUE + 1  -> -2147483648
abs(MIN_VALUE) -> -2147483648
addExact -> integer overflow
```

## 局部变量类型推断（`var`）及其边界

JDK 10（JEP 286）引入 `var` 简化局部变量的冗余类型声明。`var` 属于**编译期静态类型推断**，而非动态类型：编译器根据右侧初始化表达式在编译期确定精确类型，生成的 `.class` 字节码与显式声明完全相同，后续也不能再向该变量赋给不兼容类型的值。

| 场景 | 是否允许使用 `var` | 说明 |
| :--- | :--- | :--- |
| 带初始化表达式的局部变量 | 允许 | `var names = List.of("a", "b");` |
| 传统 `for` 索引与增强 `for` 变量 | 允许 | `for (var entry : map.entrySet())` |
| `try-with-resources` 资源变量 | 允许 | `try (var reader = Files.newBufferedReader(path))` |
| Lambda 形参（JDK 11+） | 允许 | `(var x, var y) -> x + y`，便于添加 `@NonNull` 等注解 |
| 类字段、方法参数、方法返回值 | **禁止** | 公共 API 契约必须显式写出类型 |
| 未初始化或初始化为 `null` 的局部变量 | **禁止** | `var x;`、`var y = null;` 缺乏可推断的目标类型 |
| 数组初始化简写与 Lambda / 方法引用目标 | **禁止** | `var a = {1, 2};`、`var f = x -> x + 1;` 无法唯一推断类型 |

将 `var` 与菱形运算符 `<>` 混用时容易丢掉泛型参数：写成 `var list = new ArrayList<>();` 后，左右两侧都没有给出元素类型，编译器只能回退推断为 `ArrayList<Object>`。使用 `var` 时，右侧应显式提供类型实参 `new ArrayList<String>()`，或使用带参静态工厂如 `List.of("a", "b")`。

此外，`var` 能够保留传统语法无法直接书写的**不可命名类型（Non-denotable Types）**。例如将匿名子类赋给 `var summary = new Object() { int count = 1; };` 后，当前方法内可以直接访问 `summary.count`。在日常编码中，`var` 更适合右侧已清晰暴露类型的场景（如构造器、工厂方法或集合入口）；如果右侧只是 `load()` 这类看不出返回类型的调用，显式写出类型通常比 `var` 更利于阅读：

```java title="VarInferenceDemo.java"
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

public class VarInferenceDemo {
    public static void main(String[] args) {
        var scores = Map.of("Alice", 95, "Bob", 88);
        var names = new ArrayList<String>(List.of("Alice", "Bob"));

        for (var name : names) {
            System.out.println(name + " -> " + scores.get(name));
        }

        // var 保留匿名子类型，方法局部可直接访问新增字段
        var summary = new Object() {
            final int count = scores.size();
            final String label = "students";
        };
        System.out.println(summary.label + ": " + summary.count);
    }
}
```

输出：

```text
Alice -> 95
Bob -> 88
students: 2
```

流程控制与数组内存模型见 [流程控制与数组](02-control-flow-and-arrays.md)。

## 习题

??? question "习题 1：定位三元运算符中的隐式拆箱空指针陷阱"

    分析下面两段代码在运行时的行为差异，说明为什么片段 A 会抛出 `NullPointerException`，并给出安全的改写方式。

    ```java
    boolean useCache = true;
    Integer cachedValue = null;

    // 片段 A
    Integer resultA = useCache ? cachedValue : 0;

    // 片段 B
    Integer resultB = useCache ? cachedValue : Integer.valueOf(0);
    ```

    ??? note "参考解答"

        - **片段 A 抛出 `NullPointerException`**：根据 JLS §15.25.2 的三元条件表达式类型规则，当两个分支分别是包装类 `Integer` 和原始类型 `int`（字面量 `0`）时，整个表达式的类型会提升为原始类型 `int`。运行时走 `true` 分支，JVM 先对 `cachedValue` 执行自动拆箱 `cachedValue.intValue()`，因 `cachedValue` 为 `null` 立即抛出 `NullPointerException`，尚未走到向 `resultA` 装箱的步骤。
        - **片段 B 正常返回 `null`**：两个分支都是引用类型 `Integer`，表达式整体类型为 `Integer`，不发生拆箱，`resultB` 直接得到 `null`。

        安全改写取决于业务语义：若需要保留 `null`，保证三元表达式两侧类型一致（均用 `Integer`）；若希望在 `null` 时回退默认值 `0`，使用 `Objects.requireNonNullElse(cachedValue, 0)`：

        ```java title="TernaryUnboxingFix.java"
        import java.util.Objects;

        public class TernaryUnboxingFix {
            public static void main(String[] args) {
                Integer cachedValue = null;
                Integer fallback = Objects.requireNonNullElse(cachedValue, 0);
                System.out.println("fallback = " + fallback);
            }
        }
        ```

        输出：

        ```text
        fallback = 0
        ```

??? question "习题 2：使用 `BigDecimal` 实现无精度损失的订单折后结算"

    某商品单价为 `"19.90"` 元，购买数量为 `3` 件，享受 `85` 折（折扣系数 `"0.85"`），最终应付金额保留 2 位小数（四舍五入 `RoundingMode.HALF_UP`）。编写完整程序计算应付金额，并判断该金额在数值上是否等于 `"50.750"`（区分 `equals` 与 `compareTo` 的结果）。

    ??? note "参考解答"

        全程使用字符串或整数构造 `BigDecimal`，乘法结束后通过 `setScale(2, RoundingMode.HALF_UP)` 定标，并用 `compareTo` 比较数值大小：

        ```java title="OrderSettlementDemo.java"
        import java.math.BigDecimal;
        import java.math.RoundingMode;

        public class OrderSettlementDemo {
            public static void main(String[] args) {
                BigDecimal unitPrice = new BigDecimal("19.90");
                BigDecimal quantity = BigDecimal.valueOf(3);
                BigDecimal discount = new BigDecimal("0.85");

                BigDecimal rawTotal = unitPrice.multiply(quantity).multiply(discount);
                BigDecimal payable = rawTotal.setScale(2, RoundingMode.HALF_UP);
                BigDecimal expected = new BigDecimal("50.750");

                System.out.println("rawTotal  = " + rawTotal);
                System.out.println("payable   = " + payable);
                System.out.println("equals    = " + payable.equals(expected));
                System.out.println("sameValue = " + (payable.compareTo(expected) == 0));
            }
        }
        ```

        输出：

        ```text
        rawTotal  = 50.7450
        payable   = 50.75
        equals    = false
        sameValue = true
        ```

??? question "习题 3：修复二分查找中点计算的整数溢出并拦截加法溢出"

    在二分查找中，当数组下标很大（例如 `low = 1_500_000_000`、`high = 2_000_000_000`）时，写成 `int mid = (low + high) / 2;` 会发生什么？给出两种防溢出的中点计算公式，并演示如何用 `Math.addExact` 显式拦截普通整数相加溢出。

    ??? note "参考解答"

        `1_500_000_000 + 2_000_000_000 = 3_500_000_000` 超出 `Integer.MAX_VALUE`（`2_147_483_647`），`low + high` 溢出回绕为负数 `-794_967_296`，再除以 `2` 得到 `-397_483_648`，用作数组下标会抛出 `ArrayIndexOutOfBoundsException`。

        两种防溢出写法：

        1. `low + (high - low) / 2`（适用于 `high >= low >= 0`）；
        2. `(low + high) >>> 1`（无符号右移 1 位，将溢出进入符号位的最高位当作数值位右移，同样适用于非负下标，也是 JDK `Arrays.binarySearch` 的实现方式）。

        ```java title="SafeMidpointDemo.java"
        public class SafeMidpointDemo {
            public static void main(String[] args) {
                int low = 1_500_000_000;
                int high = 2_000_000_000;

                int brokenMid = (low + high) / 2;
                int safeMid1 = low + (high - low) / 2;
                int safeMid2 = (low + high) >>> 1;

                System.out.println("brokenMid = " + brokenMid);
                System.out.println("safeMid1  = " + safeMid1);
                System.out.println("safeMid2  = " + safeMid2);

                try {
                    Math.addExact(low, high);
                } catch (ArithmeticException e) {
                    System.out.println("addExact caught: " + e.getMessage());
                }
            }
        }
        ```

        输出：

        ```text
        brokenMid = -397483648
        safeMid1  = 1750000000
        safeMid2  = 1750000000
        addExact caught: integer overflow
        ```

## 参考资料

- [The Java Language Specification, Java SE 21: Chapter 3 (Lexical Structure)](https://docs.oracle.com/javase/specs/jls/se21/html/jls-3.html)
- [The Java Language Specification, Java SE 21: Chapter 4 (Types, Values, and Variables)](https://docs.oracle.com/javase/specs/jls/se21/html/jls-4.html)
- [The Java Language Specification, Java SE 21: Chapter 5 (Conversions and Contexts)](https://docs.oracle.com/javase/specs/jls/se21/html/jls-5.html)
- [JDK 21 API: `java.math.BigDecimal`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/math/BigDecimal.html)
- [JEP 286: Local-Variable Type Inference (`var`)](https://openjdk.org/jeps/286)
