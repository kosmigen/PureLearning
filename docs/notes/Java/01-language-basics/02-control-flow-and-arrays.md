# 流程控制与数组

分支与循环决定代码的执行路径，数组则决定了定长数据在堆上的内存排布。本文涵盖条件短路求值、`switch` 从传统语句到模式匹配的演进、循环展开与跳转控制、数组内存布局与协变机制，以及 `Arrays` 工具类的常用方法与拷贝语义。示例基于 JDK 21 LTS（模式匹配 `switch` 需要 JDK 21+，其余特性适用于 Java 17+）。

## 条件分支与布尔短路求值

### `if / else` 与悬空 `else`

Java 要求 `if`、`while` 和 `for` 的条件表达式严格为 `boolean` 类型，不会像 C 或 Python 那样将非零整数或非空引用隐式视为真值；例如 `if (count)` 无法通过编译，必须显式写作 `if (count > 0)`。

当嵌套 `if / else` 省略花括号时，语法规定 `else` 总是与离它最近、尚未配对的 `if` 结合（悬空 `else` 问题，JLS §14.9），源码缩进对编译器没有任何约束力。对单行分支同样保留花括号，既能避免视觉误导，也能防止后续新增语句时意外滑出条件块。

### 短路运算符 `&&`、`||` 与非短路 `&`、`|`

逻辑运算符 `&&`（短路与）和 `||`（短路或）从左到右求值，左侧一旦足以决定最终布尔结果，右侧表达式便不再求值：

- `a && b`：当 `a` 为 `false` 时直接返回 `false`，跳过 `b`；
- `a || b`：当 `a` 为 `true` 时直接返回 `true`，跳过 `b`。

`&` 和 `|` 在操作数为整数时执行按位运算，在操作数为 `boolean` 时则执行**非短路逻辑运算**——无论左侧真假如何，两侧都会完整求值。业务代码中应使用 `&&` 与 `||` 进行前置空值或边界守卫（如 `if (text != null && !text.isEmpty())`）；如果确实需要两侧副作用都执行，拆成独立语句比使用 `&` / `|` 更清晰：

```java title="ShortCircuitDemo.java"
public class ShortCircuitDemo {
    private static boolean checkRight(String tag, boolean value) {
        System.out.println("  evaluated: " + tag);
        return value;
    }

    public static void main(String[] args) {
        String input = null;
        if (input != null && input.length() > 0) {
            System.out.println("non-empty");
        } else {
            System.out.println("guarded safely against null");
        }

        System.out.println("short-circuit &&:");
        boolean r1 = false && checkRight("rhs-of-&&", true);
        System.out.println("  result = " + r1);

        System.out.println("non-short-circuit &:");
        boolean r2 = false & checkRight("rhs-of-&", true);
        System.out.println("  result = " + r2);
    }
}
```

输出：

```text
guarded safely against null
short-circuit &&:
  result = false
non-short-circuit &:
  evaluated: rhs-of-&
  result = false
```

## `switch` 的演进：传统语句、表达式与模式匹配

Java 的 `switch` 经历了三个阶段的演进，到 **JDK 21** 已同时具备值返回、空值安全处理与类型解构能力：

| 阶段 | 引入版本 | 核心特性 | 关键约束与改进 |
| :--- | :--- | :--- | :--- |
| 传统 `switch` 语句 | JDK 1–13 | 冒号 `case X:`，支持 `byte`/`short`/`char`/`int`（及包装类）、`enum`、`String` | 漏写 `break` 会触发穿透（Fall-through）；各 `case` 共享同一作用域；遇到 `null` 直接抛 `NullPointerException` |
| `switch` 表达式 | JDK 14（JEP 361） | 箭头语法 `->`、多标签 `case A, B ->`、直接返回值、`yield` 块返回 | 箭头分支不会穿透；每个分支拥有独立作用域；作为表达式时编译器强制检查穷尽性（Exhaustiveness） |
| 模式匹配 `switch` | JDK 21（JEP 441） | 支持任意引用类型、类型模式 `case String s ->`、`when` 守卫条件、`case null` 分支 | 可在同一 `switch` 中显式接管 `null`；配合 `sealed` 密封类可在不写 `default` 时通过穷尽性校验 |

### 底层字节码：`tableswitch` 与 `lookupswitch`

编译期 `javac` 会根据整型 `case` 常量的分布密度选用不同的 JVM 分发指令：

- **`tableswitch`**：当 `case` 常量较为密集（最大值与最小值跨度不大）时，生成连续跳转表，按偏移量直接索引，时间复杂度为 `O(1)`。
- **`lookupswitch`**：当 `case` 常量跨度较大、分布稀疏时，生成按值升序排列的键值表，运行期做二分查找，时间复杂度为 `O(log n)`。
- **`String` 类型的 `switch`**：编译器将其拆为两步——先对 `hashCode()` 做一次整型 `switch`，命中哈希桶后再调用 `equals()` 逐一核对，以正确处理哈希碰撞。

### 箭头表达式、`yield` 与模式匹配语义

在 JDK 21 的模式匹配 `switch` 中，分支排列顺序受编译器**支配性检查（Dominance）**约束：范围更窄的子类模式或带 `when` 守卫的分支必须位于更宽泛的无条件模式之前。例如 `case String s when s.isBlank() ->` 必须写在 `case String s ->` 前面，否则编译器会报支配性错误，阻止不可达分支进入字节码。

为保持历史兼容性，`switch (obj)` 在 `obj == null` 时默认仍抛出 `NullPointerException`。只要在分支中显式写出 `case null ->` 或合并写成 `case null, default ->`，就能安全接管 `null` 输入而不必在外层额外判空。

箭头分支右侧若为单条表达式可直接产出结果；需要多条语句计算返回值时使用代码块 `{ ... yield value; }`。`yield` 是上下文关键字，专门用于向 `switch` 表达式交回分支值：

```java title="ModernSwitchDemo.java"
public class ModernSwitchDemo {
    static int daysInMonth(int year, int month) {
        return switch (month) {
            case 1, 3, 5, 7, 8, 10, 12 -> 31;
            case 4, 6, 9, 11 -> 30;
            case 2 -> {
                boolean leap = (year % 4 == 0 && year % 100 != 0) || (year % 400 == 0);
                yield leap ? 29 : 28;
            }
            default -> throw new IllegalArgumentException("Invalid month: " + month);
        };
    }

    static String describePayload(Object obj) {
        return switch (obj) {
            case null -> "empty(null)";
            case Integer i when i < 0 -> "negative int: " + i;
            case Integer i -> "non-negative int: " + i;
            case String s when s.isBlank() -> "blank string";
            case String s -> "string(len=" + s.length() + "): " + s;
            case int[] arr -> "int[] length=" + arr.length;
            default -> "other(" + obj.getClass().getSimpleName() + ")";
        };
    }

    public static void main(String[] args) {
        System.out.println("2024-02 days: " + daysInMonth(2024, 2));
        System.out.println("2025-02 days: " + daysInMonth(2025, 2));

        Object[] samples = {null, -7, 42, "   ", "JDK 21", new int[]{1, 2, 3}, 3.14};
        for (Object sample : samples) {
            System.out.println("describe -> " + describePayload(sample));
        }
    }
}
```

输出：

```text
2024-02 days: 29
2025-02 days: 28
describe -> empty(null)
describe -> negative int: -7
describe -> non-negative int: 42
describe -> blank string
describe -> string(len=6): JDK 21
describe -> int[] length=3
describe -> other(Double)
```

结合 `sealed` 密封类与 Record 模式实现无 `default` 的穷尽匹配，详见 [接口、枚举与密封类](05-interfaces-and-sealed.md)。

## 循环结构与跳转控制

### 四种循环与增强 `for` 的编译期展开

Java 提供 `for`、`while`、`do-while` 以及 JDK 5 引入的增强 `for`（for-each）四种循环结构。除 `do-while` 至少执行一次循环体外，其余三种均先评估条件再进入循环体。

增强 `for` 是编译器语法糖，会按遍历目标类型展开为两种不同的字节码结构：

- **遍历数组**：`for (int x : arr)` 展开为缓存数组长度的标准下标循环 `for (int i = 0; i < arr.length; i++)`，无额外对象分配。
- **遍历 `Iterable<T>` 集合**：`for (String s : list)` 展开为基于 `Iterator<String>` 的 `hasNext()` / `next()` 循环。在循环体内直接调用集合自身的 `add` 或 `remove` 会破坏快速失败（fail-fast）迭代器的修改计数，抛出 `ConcurrentModificationException`（详见 [集合框架与底层结构](../02-core-libraries/02-collections-framework.md)）。

增强 `for` 的循环变量保存的是当前元素的值副本（或引用副本），对循环变量重新赋值（如 `n *= 10`）只会改动局部变量本身，不会写回原数组槽位。需要原地更新数组元素或读取下标时，应改用传统索引 `for` 循环。

### `break`、`continue` 与带标签跳转

单层循环中，`break` 终止当前循环，`continue` 跳过本轮剩余语句进入下一次迭代。遇到多层嵌套循环且需要从内层直接跳出外层时，可以在外层循环前声明标签（Label），通过 `break outer;` 或 `continue outer;` 精确控制跳转目标。

带标签的 `break` / `continue` 只能指向包围当前语句的外层循环或语句块，并非 C 语言的任意 `goto`。如果嵌套查找本身是一个独立的子任务，将其抽成辅助方法并在命中后直接 `return` 通常比带标签跳转更易读、也更便于单元测试；当跳出循环后仍需在当前方法内继续使用查找到的坐标或状态时，再考虑使用标签跳转：

```java title="LoopsAndLabelsDemo.java"
import java.util.Arrays;

public class LoopsAndLabelsDemo {
    public static void main(String[] args) {
        int[] nums = {1, 2, 3};
        for (int n : nums) {
            n *= 10; // 只改局部变量，不影响 nums
        }
        System.out.println("after for-each reassign: " + Arrays.toString(nums));

        int[][] grid = {
            {10, 20, 30},
            {40, 55, 60},
            {70, 80, 90}
        };

        int foundRow = -1;
        int foundCol = -1;
        outer:
        for (int r = 0; r < grid.length; r++) {
            for (int c = 0; c < grid[r].length; c++) {
                if (grid[r][c] == 55) {
                    foundRow = r;
                    foundCol = c;
                    break outer;
                }
            }
        }
        System.out.println("found 55 at (" + foundRow + ", " + foundCol + ")");
    }
}
```

输出：

```text
after for-each reassign: [1, 2, 3]
found 55 at (1, 1)
```

## 数组的内存布局与多维数组

### 数组对象结构与连续内存

Java 中的数组是分配在堆上的完整对象，变量保存的是数组引用。执行 `int[] b = a;` 后，两个变量指向同一个数组实例，通过 `b[0]` 修改元素会立即反映在 `a[0]` 上。每个数组对象都带有一个 `final` 字段 `length`（区别于 `String.length()` 方法），一旦创建，数组长度便不可改变。

在 64 位 HotSpot 开启压缩指针（CompressedOops）的常见配置下，数组对象头通常占 **16 字节**（8 B Mark Word + 4 B Klass Pointer + 4 B 数组长度），紧随其后的是连续排列的元素数据区，末尾按 8 字节对齐填充。

原始类型数组（如 `int[]`）将数值直接紧凑存放在数据区内，CPU 缓存局部性好，下标读写为 `O(1)`，每次访问均由 JVM 执行边界校验并在越界时抛出 `ArrayIndexOutOfBoundsException`。引用类型数组（如 `String[]`）的数据区连续存放的是对象引用（压缩指针下每槽 4 字节），目标对象本体分散在堆中其他位置，读取元素时会产生一次间接寻址。

### 多维数组与锯齿数组

与 C/C++ 中 `int a[3][4]` 占据一整块连续二维内存不同，Java 的多维数组本质上是**“数组的数组”**。执行 `int[][] matrix = new int[3][];` 时，JVM 只分配包含 3 个引用槽位的外层数组（默认元素为 `null`），各行可以按需分配不同长度的一维数组，形成不规则的锯齿数组（Jagged Array）：

```mermaid
flowchart LR
    REF["栈变量 jagged (int[][])"] -->|"引用"| OUTER["堆: 外层数组 int[][] (length=3)"]
    OUTER -->|"index 0"| R0["堆: int[] {1, 2} (length=2)"]
    OUTER -->|"index 1"| R1["堆: int[] {3, 4, 5, 6} (length=4)"]
    OUTER -->|"index 2"| R2["堆: int[] {7} (length=1)"]
```

这种布局意味着访问 `matrix[r][c]` 在底层需要执行两次边界检查与两次内存寻址。遍历第 `r` 行时，内层循环上限应始终写成 `matrix[r].length`，而非假定所有行与 `matrix[0].length` 等长；若某一行尚未初始化仍为 `null`，访问其列元素将抛出 `NullPointerException`。在维度固定的数值计算场景下，把二维坐标 `(r, c)` 拍平为一维数组 `data[r * cols + c]` 可以消除间接寻址并提升缓存命中率。

### 数组协变与 `ArrayStoreException`

Java 数组是**协变（Covariant）**的：既然 `String` 是 `Object` 的子类，`String[]` 也是 `Object[]` 的子类型，允许将 `String[]` 赋给 `Object[]` 变量。为了守住类型安全，数组在运行期保留了组件类型信息（Reified Type），JVM 在每次向引用数组写入元素时都会核对实际写入对象与底层组件类型是否兼容，不兼容则抛出 `ArrayStoreException`：

```java title="ArrayLayoutAndCovarianceDemo.java"
public class ArrayLayoutAndCovarianceDemo {
    public static void main(String[] args) {
        int[] nums = {10, 20, 30};
        int[][] jagged = {
            {1, 2},
            {3, 4, 5, 6},
            {7}
        };

        System.out.println("int[] runtime class    : " + nums.getClass().getName());
        System.out.println("int[][] runtime class  : " + jagged.getClass().getName());
        System.out.println("row lengths            : " + jagged[0].length
                + ", " + jagged[1].length + ", " + jagged[2].length);

        String[] words = new String[2];
        Object[] asObjects = words; // 编译通过：数组是协变的
        asObjects[0] = "ok";
        try {
            asObjects[1] = 123; // 运行期校验失败
        } catch (ArrayStoreException e) {
            System.out.println("array covariance error : " + e.getClass().getSimpleName());
        }
    }
}
```

输出：

```text
int[] runtime class    : [I
int[][] runtime class  : [[I
row lengths            : 2, 4, 1
array covariance error : ArrayStoreException
```

数组在运行期才拦截不兼容写入的缺陷，正是 Java 泛型采用**不变（Invariant）**设计、把类型检查前移到编译期的重要背景，详见 [泛型与类型擦除](../02-core-libraries/01-generics-and-type-erasure.md)。

## `Arrays` 工具类与数组拷贝语义

### `java.util.Arrays` 常用方法

数组类型没有重写 `Object.toString()` 与 `Object.equals()`：直接打印 `int[]` 只会输出类似 `[I@2a139a55` 的类型编码与哈希值，调用 `a.equals(b)` 也等同于引用比较 `a == b`。格式化输出与内容判等应统一通过 `java.util.Arrays` 完成：

| 方法 | 适用对象与复杂度 | 使用要点 |
| :--- | :--- | :--- |
| `Arrays.toString(a)` / `Arrays.deepToString(a)` | 一维 / 多维数组，`O(n)` | 二维及以上数组需用 `deepToString`，否则内层仍打印地址哈希 |
| `Arrays.equals(a, b)` / `Arrays.deepEquals(a, b)` | 一维 / 多维内容判等，`O(n)` | 逐元素比较内容，多维数组需使用 `deepEquals` |
| `Arrays.compare(a, b)` / `Arrays.mismatch(a, b)` | 字典序比较 / 找首个不同下标（JDK 9+），`O(n)` | 两个数组完全相同时 `mismatch` 返回 `-1` |
| `Arrays.sort(a)` | 原始类型用 **Dual-Pivot Quicksort**（平均 `O(n log n)`，不稳定）；对象用 **TimSort**（最坏 `O(n log n)`，稳定） | 原地排序；大数组可选用 `Arrays.parallelSort`（ForkJoin 并行归并） |
| `Arrays.binarySearch(a, key)` | 要求数组已升序排列，`O(log n)` | 未命中时返回 `-(insertionPoint) - 1`，判存在应写 `idx >= 0` 而非 `idx != -1` |
| `Arrays.fill(a, val)` / `Arrays.setAll(a, gen)` | 批量填充固定值或按下标函数生成，`O(n)` | 用 `fill` 填充可变对象引用时，所有槽位会共享同一个实例 |

### `Arrays.asList` 的视图语义与原始数组边界

`Arrays.asList("a", "b")` 返回的是 `Arrays` 内部实现的定长 `List` 视图，直接代理底层数组。调用 `set` 会同步改写原数组，而调用 `add` 或 `remove` 会抛出 `UnsupportedOperationException`。需要可增删列表时应写成 `new ArrayList<>(Arrays.asList(...))`，需要不可变列表时则优先使用 `List.of(...)`。

另一个容易踩坑的地方是传入原始类型数组。由于泛型可变参数 `T...` 只能匹配引用类型，对 `int[] data = {1, 2, 3};` 调用 `Arrays.asList(data)` 不会把元素逐个装箱拆开，而是把整个 `int[]` 当成单个元素，得到长度为 `1` 的 `List<int[]>`。将原始数组转为包装类列表应使用 `Arrays.stream(data).boxed().toList()`。

### 数组拷贝方式与浅拷贝、深拷贝

Java 提供三种标准数组复制方式：

- **`System.arraycopy(src, srcPos, dest, destPos, length)`**：JVM 内置原生方法（intrinsic），底层执行高效内存块复制，源数组与目标数组区间重叠时也能保证搬移结果正确，是 `ArrayList` 扩容和 `Arrays.copyOf` 的底层实现。
- **`Arrays.copyOf(original, newLength)` 与 `Arrays.copyOfRange(original, from, to)`**：自动分配新数组并调用 `System.arraycopy`，长度扩展部分补默认值；`copyOfRange` 采用左闭右开区间 `[from, to)`。
- **`arr.clone()`**：为任意一维原始数组或对象数组创建等长副本。

上述三种方式都只执行**浅拷贝**。对一维原始类型数组（如 `int[]`），槽位中保存的就是数值本身，拷贝后的副本与原数组完全隔离；但对二维数组（`int[][]`）或可变对象数组（如 `StringBuilder[]`），浅拷贝只复制外层引用槽位，内层每一行数组或可变元素依然共享。若需要保存独立快照，必须逐行复制内层数组或逐元素克隆：

```java title="ArraysUtilityAndCopyDemo.java"
import java.util.Arrays;
import java.util.List;

public class ArraysUtilityAndCopyDemo {
    public static void main(String[] args) {
        int[] sorted = {10, 20, 30, 40};
        int hit = Arrays.binarySearch(sorted, 30);
        int miss = Arrays.binarySearch(sorted, 25);
        int insertionPoint = -miss - 1;
        System.out.println("hit index = " + hit + ", miss = " + miss + ", insertAt = " + insertionPoint);

        int[] raw = {1, 2, 3};
        List<int[]> trapped = Arrays.asList(raw);
        List<Integer> boxed = Arrays.stream(raw).boxed().toList();
        System.out.println("Arrays.asList(int[]) size = " + trapped.size() + ", boxed = " + boxed);

        int[][] origin = {{1, 2}, {3, 4}};
        int[][] shallow = Arrays.copyOf(origin, origin.length);
        int[][] deep = new int[origin.length][];
        for (int i = 0; i < origin.length; i++) {
            deep[i] = Arrays.copyOf(origin[i], origin[i].length);
        }

        origin[0][0] = 99;
        System.out.println("origin  : " + Arrays.deepToString(origin));
        System.out.println("shallow : " + Arrays.deepToString(shallow));
        System.out.println("deep    : " + Arrays.deepToString(deep));
    }
}
```

输出：

```text
hit index = 2, miss = -3, insertAt = 2
Arrays.asList(int[]) size = 1, boxed = [1, 2, 3]
origin  : [[99, 2], [3, 4]]
shallow : [[99, 2], [3, 4]]
deep    : [[1, 2], [3, 4]]
```

与支持原地改写的 `char[]` 不同，`String` 在构造时会隔离外部字符数组并保持不可变，其底层结构与编码细节见 [字符串与文本处理](03-strings-and-text.md)。

## 习题

??? question "习题 1：用 JDK 21 模式匹配 `switch` 重构多分支类型分发"

    编写方法 `formatCommand(Object cmd)`，使用 JDK 21 模式匹配 `switch` 表达式按以下规则返回规范化文本，且不触发 `NullPointerException`：

    1. `null` 返回 `"NOOP"`；
    2. 空白字符串（`isBlank()` 为 `true`）返回 `"EMPTY_TEXT"`，其余字符串返回 `"TEXT:" + s.trim()`；
    3. 正整数 `Integer` 返回 `"RETRY:" + n`，`<= 0` 的整数返回 `"INVALID_COUNT"`；
    4. 其他类型返回 `"UNSUPPORTED:" + cmd.getClass().getSimpleName()`。

    同时说明为什么带 `when` 守卫的 `case String s when s.isBlank()` 不能写在无守卫 `case String s` 之后。

    ??? note "参考解答"

        无守卫的 `case String s` 会匹配任意非空 `String` 实例。若它排在 `case String s when s.isBlank()` 之前，后者永远无法到达，编译器会报支配性错误（Dominated pattern），因此带守卫的分支必须前置：

        ```java title="SwitchRefactorExercise.java"
        public class SwitchRefactorExercise {
            static String formatCommand(Object cmd) {
                return switch (cmd) {
                    case null -> "NOOP";
                    case String s when s.isBlank() -> "EMPTY_TEXT";
                    case String s -> "TEXT:" + s.trim();
                    case Integer n when n > 0 -> "RETRY:" + n;
                    case Integer n -> "INVALID_COUNT";
                    default -> "UNSUPPORTED:" + cmd.getClass().getSimpleName();
                };
            }

            public static void main(String[] args) {
                Object[] inputs = {null, "  \t ", " ping ", 3, 0, 2.5};
                for (Object in : inputs) {
                    System.out.println(formatCommand(in));
                }
            }
        }
        ```

        输出：

        ```text
        NOOP
        EMPTY_TEXT
        TEXT:ping
        RETRY:3
        INVALID_COUNT
        UNSUPPORTED:Double
        ```

??? question "习题 2：利用 `Arrays.binarySearch` 的返回值实现有序数组插入"

    给定已按升序排列的 `int[] sorted` 与待插入值 `int target`，编写方法 `insertSorted(int[] sorted, int target)`，返回一个长度加 1 的新升序数组（若 `target` 已存在则允许插在命中位置）。要求直接利用 `Arrays.binarySearch` 的返回值计算插入下标，并用 `System.arraycopy` 完成两段复制。

    ??? note "参考解答"

        `Arrays.binarySearch` 命中时返回非负下标 `idx`，未命中时返回 `-(insertionPoint) - 1`，因此插入位置可统一写为 `pos = (idx >= 0) ? idx : (-idx - 1)`：

        ```java title="SortedInsertExercise.java"
        import java.util.Arrays;

        public class SortedInsertExercise {
            static int[] insertSorted(int[] sorted, int target) {
                int idx = Arrays.binarySearch(sorted, target);
                int pos = (idx >= 0) ? idx : (-idx - 1);

                int[] result = new int[sorted.length + 1];
                System.arraycopy(sorted, 0, result, 0, pos);
                result[pos] = target;
                System.arraycopy(sorted, pos, result, pos + 1, sorted.length - pos);
                return result;
            }

            public static void main(String[] args) {
                int[] base = {10, 20, 30, 40};
                System.out.println("insert 25 -> " + Arrays.toString(insertSorted(base, 25)));
                System.out.println("insert 5  -> " + Arrays.toString(insertSorted(base, 5)));
                System.out.println("insert 50 -> " + Arrays.toString(insertSorted(base, 50)));
                System.out.println("insert 20 -> " + Arrays.toString(insertSorted(base, 20)));
            }
        }
        ```

        输出：

        ```text
        insert 25 -> [10, 20, 25, 30, 40]
        insert 5  -> [5, 10, 20, 30, 40]
        insert 50 -> [10, 20, 30, 40, 50]
        insert 20 -> [10, 20, 20, 30, 40]
        ```

??? question "习题 3：安全深拷贝包含 `null` 行的锯齿数组"

    给定可能包含 `null` 行的二维数组 `int[][] matrix = {{1, 2}, null, {3, 4, 5}};`，直接调用 `matrix[i].clone()` 会在遇到 `null` 行时抛出 `NullPointerException`。编写工具方法 `deepCopy(int[][] matrix)` 完成安全深拷贝，验证修改副本元素后原数组不受影响，并用 `Arrays.deepEquals` 检查修改前后的状态变化。

    ??? note "参考解答"

        先处理外层矩阵为 `null` 的输入，循环遍历每行时仅在非 `null` 分支调用 `Arrays.copyOf` 复制内层数组：

        ```java title="JaggedDeepCopyExercise.java"
        import java.util.Arrays;

        public class JaggedDeepCopyExercise {
            static int[][] deepCopy(int[][] matrix) {
                if (matrix == null) {
                    return null;
                }
                int[][] copy = new int[matrix.length][];
                for (int i = 0; i < matrix.length; i++) {
                    if (matrix[i] != null) {
                        copy[i] = Arrays.copyOf(matrix[i], matrix[i].length);
                    }
                }
                return copy;
            }

            public static void main(String[] args) {
                int[][] original = {{1, 2}, null, {3, 4, 5}};
                int[][] cloned = deepCopy(original);

                System.out.println("equal before mutate: " + Arrays.deepEquals(original, cloned));
                cloned[2][0] = 999;
                System.out.println("equal after mutate : " + Arrays.deepEquals(original, cloned));
                System.out.println("original           : " + Arrays.deepToString(original));
                System.out.println("cloned             : " + Arrays.deepToString(cloned));
            }
        }
        ```

        输出：

        ```text
        equal before mutate: true
        equal after mutate : false
        original           : [[1, 2], null, [3, 4, 5]]
        cloned             : [[1, 2], null, [999, 4, 5]]
        ```

## 参考资料

- [The Java Language Specification, Java SE 21: Chapter 10 (Arrays)](https://docs.oracle.com/javase/specs/jls/se21/html/jls-10.html)
- [The Java Language Specification, Java SE 21: Chapter 14 (Blocks, Statements, and Patterns)](https://docs.oracle.com/javase/specs/jls/se21/html/jls-14.html)
- [JEP 361: Switch Expressions](https://openjdk.org/jeps/361)
- [JEP 441: Pattern Matching for `switch`](https://openjdk.org/jeps/441)
- [JDK 21 API: `java.util.Arrays`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/Arrays.html)
