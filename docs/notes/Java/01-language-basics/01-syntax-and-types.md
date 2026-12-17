# 基础语法与数据类型

把 7 分钟换算成小时，写下 `double hours = 7 / 60;`，打印出来却是 `0.0`。左边明明是 `double`，小数去哪儿了？

等到给 `hours` 赋值时，右边的除法已经做完了。两个操作数都是 `int`，结果先取整得到 0，随后才转成 `0.0`。把分母改成 `60.0`，除法就会按浮点数计算。

## 源文件结构、类声明与 main 入口

### 编译单元与命名约束

普通的 `.java` 文件里，包名、导入和类型声明按下面的顺序出现。

1. **包声明（`package`）**：可选，最多一条，必须位于所有非注释代码的最前面。包名全小写并按域名反转层级映射磁盘目录（如 `package com.example.order;` 对应 `com/example/order/`）。
2. **导入声明（`import`）**：可选，引入其他包的类型或静态成员。`java.lang.*` 中的类（如 `String`、`System`、`Math`、`Integer`）由编译器自动导入，无需显式书写。
3. **顶层类型声明**：类（`class`）、接口（`interface`）、枚举（`enum`）或记录（`record`）。一个源文件最多只能包含一个 `public` 顶层类型，且该类型的名称必须与文件名完全一致（区分大小写）。

`java.util.List` 和 `java.awt.List` 同名。两个包都用 `*` 导入时，直接写 `List` 会有歧义。单独导入要用的那个类型，或者在使用处写全名即可。

### main 入口与命令行参数

本节的程序都从这个方法开始执行。

```java
public static void main(String[] args)
```

`public` 让启动器可以访问它，`static` 表示不用先创建对象。`void` 表示没有返回值。运行 `java App red blue` 时，`args[0]` 是 `"red"`，`args[1]` 是 `"blue"`。不传参数，拿到的就是长度为 0 的数组。

> 以下示例用 JDK 21 的常规入口方法。这个版本中的实例 `main` 方法仍是预览特性。

### 注释、标识符与上下文关键字

Java 支持三类注释：单行注释 `//`、块注释 `/* ... */`（不可嵌套）以及文档注释 `/** ... */`（供 `javadoc` 工具生成 HTML API 文档）。

标识符可以用字母、下划线或美元符号开头，后面还可以接数字。JDK 9 起，单独的 `_` 是保留关键字。下面是常见的命名习惯。

- **类、接口、枚举、Record**：`PascalCase`（如 `OrderService`）
- **方法、局部变量、实例字段**：`camelCase`（如 `totalAmount`）
- **静态常量（`static final`）**：`UPPER_SNAKE_CASE`（如 `MAX_RETRY_COUNT`）

`var`、`yield`、`record`、`sealed`、`permits`、`when` 等词要结合上下文理解。比如 `var` 可以用来推断局部变量类型，也能当作变量名。下面故意写了一次 `int var = 10;`。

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

**输出**

```text
MAX_RETRY_COUNT = 3
var = 10
area = 12.57
args length = 0
```

## 8 种原始数据类型与默认值

Java 的类型系统分为**原始类型（Primitive Types）**与**引用类型（Reference Types）**。8 种原始类型直接保存数值本身，不继承 `Object`，在局部变量表和操作数栈中按值传递，不存在 `null` 值。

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

关于内存占用与默认值的几条底层规则需要分清。

- **`boolean` 的实际存储**：JVM 规范不提供专门操作单个 `boolean` 的指令。在 HotSpot 虚拟机中，单个 `boolean` 局部变量在栈帧的局部变量表中会被当作 `int`（占用 1 个 4 字节槽位）处理，而 `boolean[]` 数组则按 `byte[]` 的布局每个元素占 **1 字节**。
- **整数字面量默认是 `int`，浮点字面量默认是 `double`**：写 `long n = 3_000_000_000;`（未加 `L`）会编译失败，因为该字面量超出 `int` 上限。写 `float f = 3.14;` 同样会编译失败，必须写 `3.14f`。
- **数字下划线分隔符**：JDK 7+ 允许在数字中间插入 `_` 提升可读性（如 `1_000_000`、`0xCA_FE_BA_BE`），但不能出现在数字首尾、小数点两侧或 `0x`/`L`/`f` 前缀后缀紧邻处。
- **字段默认值 vs 局部变量明确赋值**：类的实例字段、静态字段以及数组元素在分配内存时会自动清零并获得上表中的默认值（引用类型默认为 `null`）；**方法内的局部变量不会获得默认值**，读取未初始化的局部变量会触发编译期错误（JLS §16 明确赋值检查）。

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

**输出**

```text
byte range   : -128 .. 127
int range    : -2147483648 .. 2147483647
char range   : 0 .. 65535
binaryMask   : 165, worldPop: 8100000000
defaults     : byte=0, int=0, long=0, double=0.0, charCode=0, boolean=false, ref=null
```

## 浮点表示（IEEE 754）与 BigDecimal 精确计算

### 二进制浮点舍入与特殊值

Java 的 `float` 与 `double` 严格遵循 **IEEE 754** 标准。

- `float`（32 位）：1 位符号位 + 8 位指数位 + 23 位尾数位（含隐含前导 1 共 24 位二进制有效精度）。
- `double`（64 位）：1 位符号位 + 11 位指数位 + 52 位尾数位（含隐含前导 1 共 53 位二进制有效精度）。

许多简短的十进制小数无法用有限位二进制小数精确表示。例如十进制 `0.1` 的二进制展开是无限循环小数 `0.0001100110011...`，截断舍入后导致 `0.1 + 0.2` 的结果是 `0.30000000000000004` 而非 `0.3`。

浮点运算与整数运算在异常和特殊值上的表现也截然不同。

- **除零行为**：整数除零（`1 / 0`）抛出 `ArithmeticException`。浮点除零不会抛出异常，而是按 IEEE 754 产生 `Infinity`（`1.0 / 0.0`）、`-Infinity`（`-1.0 / 0.0`）或 `NaN`（`0.0 / 0.0`）。
- **`NaN` 的比较陷阱**：按标准定义，`NaN` 与任何值（包括它自己）用 `==` 比较都返回 `false`，必须使用 `Double.isNaN(x)` 或 `Double.isFinite(x)` 判断。
- **浮点数等值比较**：在科学计算或几何判断中，通常使用容差 `Math.abs(a - b) < 1e-9` 而非直接 `a == b`。

### 金融与精确十进制计算：BigDecimal

涉及金额、汇率、税率、积分结算等不能容忍二进制舍入误差的场景，必须使用 `java.math.BigDecimal`（或统一以最小货币单位“分”存为 `long`）。使用 `BigDecimal` 时有三条关键规则。

1. **优先用 `String` 构造或 `BigDecimal.valueOf(double)`**：`new BigDecimal(0.1)` 会把 `double` 底层已经失真的二进制值原样展开为 55 位小数；`new BigDecimal("0.1")` 直接解析十进制字符串，`BigDecimal.valueOf(0.1)` 内部先调用 `Double.toString(0.1)` 再构造，二者结果精确。
2. **数值比较用 `compareTo`，不用 `equals`**：`BigDecimal.equals` 同时比较**数值与标度（scale）**，因此 `new BigDecimal("1.0").equals(new BigDecimal("1.00"))` 返回 `false`；`compareTo` 只比较数值大小，返回 `0` 表示数值相等。
3. 算 `1 / 3` 时，有限位数写不下精确的十进制结果。直接调用 `divide(divisor)` 会抛出 `ArithmeticException`。如果约定保留两位小数，可以写 `divide(divisor, 2, RoundingMode.HALF_UP)`。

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

**输出**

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

## 包装类型、自动装箱拆箱与 IntegerCache

### 包装类与自动装拆箱的编译期展开

Java 泛型不支持原始类型（如无法写 `List<int>`），且数据库可空列或 JSON 字段需要表达 `null`。因此每种原始类型都对应一个不可变的引用包装类（Wrapper Class）：`Byte`、`Short`、`Integer`、`Long`、`Float`、`Double`、`Character`、`Boolean`。

自 JDK 5 引入自动装箱（Autoboxing）与自动拆箱（Unboxing）后，编译器会在字节码生成阶段自动插入转换调用。

- **装箱**：`Integer x = 100;` 编译等价于 `Integer x = Integer.valueOf(100);`
- **拆箱**：`int y = x;` 编译等价于 `int y = x.intValue();`

注意：`new Integer(100)` 构造器自 JDK 9 起已标记 `@Deprecated(since = "9", forRemoval = true)`，应始终通过 `Integer.valueOf(...)` 或自动装箱获取实例，以便复用缓存。

### 包装类缓存范围与内存关系

`valueOf` 并非每次都在堆上新建对象，整型与字符包装类内置了对象缓存池。

| 包装类 | 缓存区间 | 是否可配置 |
| :--- | :--- | :--- |
| `Byte`、`Short`、`Long` | `[-128, 127]` | 不可配置 |
| `Integer` | `[-128, 127]`（默认） | 可通过 JVM 参数 `-XX:AutoBoxCacheMax=<size>` 调大上限 |
| `Character` | `[0, 127]` | 不可配置 |
| `Boolean` | `Boolean.TRUE` / `Boolean.FALSE` | 固定两个静态单例 |
| `Float`、`Double` | 无缓存 | 每次 `valueOf` 均创建新对象 |

下面的内存示意对比了落在 `IntegerCache` 范围内（`100`）与超出范围（`200`）时的引用指向。

```mermaid
flowchart LR
    subgraph STACK["栈帧局部变量"]
        A["a (Integer)"]
        B["b (Integer)"]
        C["c (Integer)"]
        D["d (Integer)"]
    end
    subgraph HEAP["Java 堆"]
        CACHE["IntegerCache [-128..127] 中缓存的 Integer(100)"]
        OBJ1["新分配堆对象 Integer(200) 实例一"]
        OBJ2["新分配堆对象 Integer(200) 实例二"]
    end
    A -->|"Integer.valueOf(100)"| CACHE
    B -->|"Integer.valueOf(100)"| CACHE
    C -->|"Integer.valueOf(200)"| OBJ1
    D -->|"Integer.valueOf(200)"| OBJ2
```

### 装拆箱的三个高频边界问题

1. **包装类用 `==` 比较引用而非数值**：当两个 `Integer` 均为 `100` 时，`a == b` 因为命中 `IntegerCache` 而偶然为 `true`。换成 `200` 后，`c == d` 立即变为 `false`。包装类判等必须使用 `Objects.equals(x, y)` 或 `x.equals(y)`。而包装类与原始类型用 `==` 比较（如 `c == 200`）时，包装类会自动拆箱为 `int` 按数值比较。
2. **拆箱 `null` 触发 `NullPointerException`**：把值为 `null` 的 `Integer` 赋给 `int` 或参与算术/比较运算，都会在隐式调用 `.intValue()` 时抛空指针异常。更隐蔽的场景出现在三元运算符中：当 `flag ? integerObj : 0` 混合包装类与原始 `int` 时，编译器会把整个三元表达式提升为 `int`，若 `flag` 为 `true` 且 `integerObj` 为 `null`，即使最终要赋给 `Integer` 变量也会先拆箱报错。
3. **循环内的隐式装箱开销**：在热点循环中写成 `Long sum = 0L; for (...) sum += i;`，每次迭代都会执行 `Long.valueOf(sum.longValue() + i)`，超过 `127` 后每次都会在堆上分配新的 `Long` 对象，应改用原始类型 `long sum = 0L;` 累加。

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

**输出**

```text
100 == 100        : true
200 == 200        : false
Objects.equals    : true
Integer(200) == 200: true
unboxing null -> NullPointerException
```

## 类型转换、数值提升与整数溢出

### 隐式拓宽转换与精度丢失边界

当把窄范围数值赋给宽范围类型时，编译器允许**隐式拓宽转换（Widening Primitive Conversion）**，路径如下。

- `byte -> short -> int -> long -> float -> double`
- `char -> int -> long -> float -> double`

`byte` 不能隐式转为 `char`（`byte` 有符号而 `char` 无符号），`short` 与 `char` 之间也不能隐式互转。

即便允许隐式拓宽，**整型转浮点型仍可能丢失精度**：`int` 拥有 31 位数值精度，而 `float` 的有效尾数只有 24 位（精度上限 `16_777_216`）；`long` 拥有 63 位数值精度，而 `double` 的有效尾数只有 53 位（精度上限 `9_007_199_254_740_992`）。因此 `int` 转 `float` 或 `long` 转 `double` 在大整数上会发生舍入误差。

### 显式缩窄转换、二元提升与复合赋值

将宽类型转为窄类型必须写强制类型转换（Narrowing Primitive Conversion），整型缩窄会直接保留低位二进制补码并丢弃高位，浮点转整型则会向零截断小数部分（超范围时饱和截断到目标类型的 `MAX_VALUE` 或 `MIN_VALUE`）。

在算术表达式中，`byte`、`short`、`char` 参与任何二元运算（如 `+`、`-`、`*`）时都会先执行**二元数值提升（Binary Numeric Promotion）**，统一提升为 `int`。

- `byte b1 = 10, b2 = 20; byte b3 = b1 + b2;` 无法通过编译，因为 `b1 + b2` 的类型是 `int`。
- 但 `b1 += 200;` 却能编译通过。根据 JLS §15.26.2，复合赋值 `E1 op= E2` 等价于 `E1 = (T1)((E1) op (E2))`，其中隐含了一次强制缩窄转换，导致溢出时不会报错，而是静默回绕。

### 整数补码溢出与安全算术

Java 整型运算默认采用二进制补码静默回绕（Wrap-around），不抛出溢出异常。

- `Integer.MAX_VALUE + 1` 会回绕为 `Integer.MIN_VALUE`（`-2147483648`）。
- `Math.abs(Integer.MIN_VALUE)` 依然等于 **`-2147483648`**（负数），因为正数最大值 `2^31 - 1` 无法表示 `+2^31`，直接取反溢出回自身。

在计费、库存扣减、数组下标计算等对溢出敏感的代码中，应优先使用 `Math` 提供的精确算术方法：`Math.addExact`、`Math.subtractExact`、`Math.multiplyExact`、`Math.toIntExact` 与 `Math.absExact`（JDK 15+），溢出时立即抛出 `ArithmeticException`。

```java title="ConversionAndOverflowDemo.java"
public class ConversionAndOverflowDemo {
    public static void main(String[] args) {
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

**输出**

```text
bigInt = 16777217, asFloat -> int = 16777216
byte 10 += 200 -> -46
MAX_VALUE + 1  -> -2147483648
abs(MIN_VALUE) -> -2147483648
addExact -> integer overflow
```

## 局部变量类型推断（var）及其边界

JDK 10（JEP 286）引入 `var` 用于简化冗长的局部变量声明。`var` 是**编译期静态类型推断**，而非动态类型：编译器根据右侧初始化表达式在编译期确定精确静态类型，生成的 `.class` 字节码与显式写出类型完全一致，变量声明后不可再赋给不兼容类型的值。

| 场景 | 是否允许使用 `var` | 说明 |
| :--- | :--- | :--- |
| 带初始化表达式的局部变量 | 允许 | `var names = List.of("a", "b");` |
| 传统 `for` 索引与增强 `for` 变量 | 允许 | `for (var entry : map.entrySet())` |
| `try-with-resources` 资源变量 | 允许 | `try (var reader = Files.newBufferedReader(path))` |
| Lambda 形参（JDK 11+） | 允许 | `(var x, var y) -> x + y`，便于加注解如 `@NonNull var x` |
| 类字段、方法参数、方法返回值 | **禁止** | 公共 API 契约必须显式声明类型 |
| 未初始化或初始化为 `null` 的局部变量 | **禁止** | `var x;`、`var y = null;` 缺乏可推断的目标类型 |
| 数组初始化简写与 Lambda / 方法引用目标 | **禁止** | `var a = {1, 2};`、`var f = x -> x + 1;` 无法唯一推断类型 |

使用 `var` 时有两个容易忽略的类型推断细节。

1. **与菱形运算符 `<>` 组合**：写 `var list = new ArrayList<>();` 时，两侧都没有类型实参，编译器只能回退推断为 `ArrayList<Object>`，丢失了泛型安全约束。若使用 `var`，右侧必须显式写出类型实参 `new ArrayList<String>()`，或使用带参静态工厂如 `List.of("a", "b")`。
2. **不可命名类型（Non-denotable Types）的保留**：当右侧是匿名内部类（如 `var box = new Object() { int count = 1; };`）时，`var` 会保留该匿名子类型，允许在当前方法内直接访问 `box.count`。

`var names = new ArrayList<String>();` 能直接看出元素类型。若右边只有 `load()`，要跳到方法声明才知道返回值是什么，这时把类型写出来更好读。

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

**输出**

```text
Alice -> 95
Bob -> 88
students: 2
```

继续阅读流程控制与数组内存模型，见 [流程控制与数组](02-control-flow-and-arrays.md)。

## 注意事项

假如 `seconds` 是 `int`，写成 `long millis = seconds * 1000;`，乘法仍可能先溢出。改成 `seconds * 1000L` 就能让乘法按 `long` 计算。

碰到金额还要多看一步。`new BigDecimal("0.10")` 保留两位小数，`BigDecimal.valueOf(0.10)` 已经没法从 `double` 里找回末尾的 0。金额要显示几位、什么时候舍入，都要单独约定。

## 习题

??? question "习题 1　定位三元运算符中的隐式拆箱空指针陷阱"

    分析下面两段代码在运行时的行为差异，说明为什么第一段代码会抛出 `NullPointerException`，并给出安全的改写方式。

    ```java
    boolean useCache = true;
    Integer cachedValue = null;

    // 片段 A
    Integer resultA = useCache ? cachedValue : 0;

    // 片段 B
    Integer resultB = useCache ? cachedValue : Integer.valueOf(0);
    ```

    ??? note "参考解答"

        - **片段 A 抛出 `NullPointerException`**：根据 JLS §15.25.2 的三元条件表达式类型规则，当两个分支一个是包装类 `Integer`、另一个是原始类型 `int`（字面量 `0`）时，整个三元表达式的结果类型会提升为原始类型 `int`。运行时走 `true` 分支，JVM 会先对 `cachedValue` 执行自动拆箱 `cachedValue.intValue()`，由于 `cachedValue` 为 `null`，立即抛出 `NullPointerException`，根本还没来得及装箱回 `resultA`。
        - **片段 B 正常返回 `null`**：两个分支都是引用类型 `Integer`，表达式整体类型为 `Integer`，不触发拆箱，因此 `resultB` 直接获得 `null`。

        安全改写方式取决于业务语义：若期望保留 `null`，确保三元表达式两侧类型一致（均用 `Integer`）。若期望 `null` 时回退到默认值 `0`，使用 `Objects.requireNonNullElse(cachedValue, 0)`。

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

        **输出**

        ```text
        fallback = 0
        ```

??? question "习题 2　使用 BigDecimal 实现无精度损失的订单折后结算"

    某商品单价为 `"19.90"` 元，购买数量为 `3` 件，享受 `85` 折（折扣系数 `"0.85"`），最终应付金额保留 2 位小数（四舍五入 `RoundingMode.HALF_UP`）。请编写完整程序计算应付金额，并判断该金额在数值上是否等于 `"50.75"`（注意不能错误使用 `equals` 比较不同标度的 `BigDecimal`）。

    ??? note "参考解答"

        全程使用字符串构造 `BigDecimal`，乘法结束后用 `setScale(2, RoundingMode.HALF_UP)` 定标，并用 `compareTo` 比较数值。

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

        **输出**

        ```text
        rawTotal  = 50.7450
        payable   = 50.75
        equals    = false
        sameValue = true
        ```

??? question "习题 3　修复二分查找中点计算的整数溢出并处理安全累加"

    在二分查找中，如果数组长度很大（例如 `low = 1_500_000_000`、`high = 2_000_000_000`），写成 `int mid = (low + high) / 2;` 会发生什么？请写出两种不会溢出的正确中点计算公式，并演示如何用 `Math.addExact` 显式拦截普通整数相加溢出。

    ??? note "参考解答"

        `1_500_000_000 + 2_000_000_000 = 3_500_000_000` 超出 `Integer.MAX_VALUE`（`2_147_483_647`），`low + high` 溢出回绕为负数 `-794_967_296`，再除以 2 得到 `-397_483_648`，用作数组下标会直接抛出 `ArrayIndexOutOfBoundsException`。

        两种防溢出写法。
        1. `low + (high - low) / 2`（要求 `high >= low >= 0`）；
        2. `(low + high) >>> 1`（无符号右移 1 位，把 32 位溢出的符号位当作最高数值位右移，同样适用于非负下标，这也是 JDK `Arrays.binarySearch` 的源码实现）。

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

        **输出**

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
