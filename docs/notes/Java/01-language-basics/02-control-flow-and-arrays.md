# 流程控制与数组

电影院的座位表用 `boolean[][]` 表示，`false` 代表空位。从第一排开始找，找到一个就停。要是只在内层循环里写 `break`，走到下一排还会再找一次。

如果这个方法只负责找座位，找到后直接 `return` 就够了。如果还要接着处理选中的座位，可以给外层循环加标签。两种写法都需要先弄清楚循环从哪一行继续。

## 条件分支与布尔短路求值

### if / else 与悬空 else

`if` 括号里需要一个布尔值。想判断还有没有空位，可以写 `if (freeSeats > 0)`。如果 `freeSeats` 是整数，直接写 `if (freeSeats)` 会编译失败。

省略花括号时，`else` 会和离它最近、还没配对的 `if` 结合。缩进对编译器没有影响。遇到嵌套的条件判断，把两层花括号都写出来更容易读。

### 短路运算符 `&&`、`||` 与非短路 `&`、`|`

逻辑运算符 `&&`（短路与）和 `||`（短路或）从左到右求值，一旦左侧足以决定最终布尔结果，右侧表达式直接跳过、不会执行。

- `a && b`：当 `a` 为 `false` 时，不再求值 `b`；
- `a || b`：当 `a` 为 `true` 时，不再求值 `b`。

`&` 和 `|` 在操作数为整数时是按位运算，在操作数为 `boolean` 时则是**非短路逻辑运算**——无论左侧结果如何，两侧都会被完整求值。生产代码中几乎总应使用 `&&` 与 `||` 进行前置空值或边界守卫（如 `if (text != null && !text.isEmpty())`），仅在明确需要两侧副作用都执行时才考虑 `&` / `|`（更推荐拆分为独立语句表达意图）。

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

**输出**

```text
guarded safely against null
short-circuit &&:
  result = false
non-short-circuit &:
  evaluated: rhs-of-&
  result = false
```

## switch 的演进：传统语句、表达式与模式匹配

Java 的 `switch` 经历了三个阶段的演进，到 **JDK 21** 已成为兼具值返回、空值安全与类型解构能力的现代分支结构。

| 阶段 | 引入版本 | 核心特性 | 关键约束与改进 |
| :--- | :--- | :--- | :--- |
| 传统 `switch` 语句 | JDK 1–13 | 冒号 `case X:`，支持 `byte`/`short`/`char`/`int`（及包装类）、`enum`、`String` | 忘记 `break` 会触发穿透（Fall-through）；各 `case` 共享同一作用域；遇到 `null` 直接抛 `NullPointerException` |
| `switch` 表达式 | JDK 14（JEP 361） | 箭头语法 `->`、多标签 `case A, B ->`、直接返回值、`yield` 块返回 | 箭头分支**不会穿透**；每个分支拥有独立作用域；作为表达式时编译器强制要求**穷尽性（Exhaustiveness）** |
| 模式匹配 `switch` | JDK 21（JEP 441） | 支持任意引用类型、类型模式 `case String s ->`、`when` 守卫条件、`case null` 分支 | 支持在同一 `switch` 中显式处理 `null`；配合 `sealed` 密封类可在不写 `default` 的情况下通过穷尽性校验 |

### 底层字节码：`tableswitch` 与 `lookupswitch`

编译期 `javac` 会根据整数 `case` 标签的稀疏程度选择不同的 JVM 指令。

- **`tableswitch`**：当 `case` 常量比较密集（最大值与最小值跨度不大）时，生成连续跳转表，按偏移量索引，时间复杂度 `O(1)`。
- **`lookupswitch`**：当 `case` 常量跨度很大、分布稀疏时，生成按值排序的键值表，运行时做二分查找，时间复杂度 `O(log n)`。
- **`String` 类型的 `switch`**：编译器先对字符串 `hashCode()` 做一次整型 `switch`，命中桶后再用 `equals()` 逐一核对以处理哈希冲突。

### 箭头表达式、`yield` 与 `when` 守卫规则

在 JDK 21 的模式匹配 `switch` 中，有三条必须掌握的语义规则。

1. **分支顺序与支配性检查（Dominance）**：范围更窄或带 `when` 守卫的 `case` 必须写在更宽泛的无条件父类模式之前。例如 `case String s when s.isBlank() ->` 必须位于 `case String s ->` 之前，否则编译器报支配性错误，避免不可达分支。
2. **`null` 处理语义**：默认情况下 `switch (obj)` 在 `obj == null` 时仍抛出 `NullPointerException`（保持历史兼容）。只要显式写出 `case null ->` 或合并写法 `case null, default ->`，就能在分支内安全接管 `null`。
3. **块分支用 `yield` 返回值**：箭头右侧若只有单条表达式直接写出即可。需要多条语句计算结果时用 `{ ... yield value; }`。`yield` 是上下文关键字，仅用于 `switch` 表达式产值。

关于 `sealed` 密封类与 Record 模式在 `switch` 中的穷尽解构，详见 [接口、枚举与密封类](05-interfaces-and-sealed.md)。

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

**输出**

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

## 循环结构与跳转控制

### 四种循环与增强 for 的编译期展开

Java 提供四种循环语句：`for`、`while`、`do-while` 以及 JDK 5 引入的增强 `for`（for-each）。其中 `do-while` 至少执行一次循环体，其余三种均先判断条件再进入循环体。

增强 `for` 是编译器语法糖，根据遍历目标不同展开为两种字节码结构。

- **遍历数组**：`for (int x : arr)` 编译期展开为带局部长度缓存的标准下标循环 `for (int i = 0; i < arr.length; i++)`，无额外对象分配。
- **遍历 `Iterable<T>` 集合**：`for (String s : list)` 编译期展开为 `Iterator<String> it = list.iterator(); while (it.hasNext()) { ... }`。在增强 `for` 中直接调用集合的 `add` / `remove` 会破坏快速失败迭代器（fail-fast）的修改计数并抛出 `ConcurrentModificationException`（详见 [集合框架与底层结构](../02-core-libraries/02-collections-framework.md)）。

一个常见误区是在增强 `for` 中试图修改数组槽位的值：循环变量 `x` 只是数组元素的值副本（或引用副本），执行 `x = x * 2` 只会改写局部变量，**不会回写原数组**。需要原地修改数组元素或访问下标时，应使用传统索引 `for` 循环。

### break、continue 与带标签跳转

在单层循环中，`break` 立即结束当前循环，`continue` 跳过本轮剩余语句进入下一次迭代。当存在多层嵌套循环且需要从内层直接跳出外层循环时，Java 允许在循环语句前定义标签（Label），使用 `break outer;` 或 `continue outer;` 跳转。

- 带标签的 `break` / `continue` 只能指向包围它的外层循环或语句块，不是 C 语言的任意 `goto`。
- 在如果嵌套查找逻辑较为独立，将双层循环抽取为独立辅助方法并直接 `return`，通常比带标签跳转更易读、也更便于单元测试。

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

**输出**

```text
after for-each reassign: [1, 2, 3]
found 55 at (1, 1)
```

## 数组的内存布局与多维数组

### 数组对象结构与连续内存

创建 `int[] a = new int[3];` 时，数组对象包含三个 `int` 元素，变量 `a` 保存数组引用。执行 `int[] b = a;` 后，两者指向同一份数组，修改 `b[0]` 也就改变了 `a[0]`。

- 任何数组对象都包含一个 `final` 长度字段 `length`（不是方法，与 `String.length()` 区分），创建后长度不可改变。
- 在 HotSpot 64 位开启压缩指针（CompressedOops）的常见配置下，数组对象头通常占 **16 字节**（8B Mark Word + 4B Klass Pointer + 4B 数组长度），紧随其后是连续排列的元素数据区并按 8 字节对齐填充。
- **原始类型数组（如 `int[]`）**把原始值直接连续存放在数据区内，内存紧凑且 CPU 缓存命中率高，下标访问为严格的 `O(1)`，越界时 JVM 自动插入边界检查并抛出 `ArrayIndexOutOfBoundsException`。
- **引用类型数组（如 `String[]`）**的数据区连续存放的是对象引用（压缩指针下每槽 4 字节），实际对象分散在堆中其他位置，访问元素会产生一次间接解引用。

### 多维数组：数组的数组（锯齿数组）

与 C/C++ 中 `int a[3][4]` 占据一整块连续二维内存不同，Java 的多维数组本质上是**“数组的数组”**。`int[][] matrix = new int[3][];` 只先分配包含 3 个引用的外层数组（初始每个槽位为 `null`），随后每行可以独立分配不同长度的一维数组，形成不规则的锯齿数组（Jagged Array）。

```mermaid
flowchart LR
    REF["栈变量 jagged (int[][])"] -->|"引用"| OUTER["堆: 外层数组 int[][] (length=3)"]
    OUTER -->|"index 0"| R0["堆: int[] {1, 2} (length=2)"]
    OUTER -->|"index 1"| R1["堆: int[] {3, 4, 5, 6} (length=4)"]
    OUTER -->|"index 2"| R2["堆: int[] {7} (length=1)"]
```

因此访问 `matrix[r][c]` 在底层会执行两次数组边界检查与两次内存寻址。

如果某一行未初始化仍为 `null`，访问 `matrix[r][0]` 会抛出 `NullPointerException`。在高性能数值计算中，如果矩阵维度固定，常把二维坐标 `(r, c)` 拍平为一维数组 `data[r * cols + c]` 以获得连续内存局部性。

### 数组协变与 ArrayStoreException

Java 数组是**协变（Covariant）**的：因为 `String` 是 `Object` 的子类，所以 `String[]` 也是 `Object[]` 的子类型。为了在运行期守住类型安全，JVM 在每次向引用数组写入元素时都会校验实际元素类型是否兼容数组底层的组件类型（Reified Type），不兼容则抛出 `ArrayStoreException`。这也是后续 Java 泛型选择**不变（Invariant）**设计的重要历史背景，详见 [泛型与类型擦除](../02-core-libraries/01-generics-and-type-erasure.md)。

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

**输出**

```text
int[] runtime class    : [I
int[][] runtime class  : [[I
row lengths            : 2, 4, 1
array covariance error : ArrayStoreException
```

## Arrays 工具类与数组拷贝语义

### `java.util.Arrays` 常用方法

直接打印 `int[]` 会得到类似 `[I@2a139a55` 的字符串，末尾是哈希值的十六进制表示。看一维数组内容用 `Arrays.toString`，看嵌套数组用 `Arrays.deepToString`。

| 方法 | 适用对象与算法复杂度 | 容易忽略的地方 |
| :--- | :--- | :--- |
| `Arrays.toString(a)` / `Arrays.deepToString(a)` | 一维 / 多维数组，`O(n)` | 二维及以上数组必须用 `deepToString`，否则内层仍打印地址哈希 |
| `Arrays.equals(a, b)` / `Arrays.deepEquals(a, b)` | 一维 / 多维内容判等，`O(n)` | 数组自身未重写 `Object.equals`，`a.equals(b)` 等价于 `a == b` |
| `Arrays.compare(a, b)` / `Arrays.mismatch(a, b)` | 字典序比较 / 找首个不同下标（JDK 9+），`O(n)` | 完全相同时 `mismatch` 返回 `-1` |
| `Arrays.sort(a)` | 原始类型用 **Dual-Pivot Quicksort**（平均 `O(n log n)`，不稳定）；对象用 **TimSort**（最坏 `O(n log n)`，稳定） | 原地排序；超大数据量可用 `Arrays.parallelSort`（ForkJoin 并行归并） |
| `Arrays.binarySearch(a, key)` | **前提：数组已升序排列**，`O(log n)` | 未命中时返回 `-(insertionPoint) - 1`，判断是否存在应写 `idx >= 0` 而非 `idx != -1` |
| `Arrays.fill(a, val)` / `Arrays.setAll(a, gen)` | 批量填充固定值或按下标函数生成，`O(n)` | 用 `fill` 填充可变对象引用时，所有槽位会指向同一个对象实例 |

### `Arrays.asList` 的两个常见陷阱

1. **返回定长视图，不支持增删**：`Arrays.asList("a", "b")` 返回的是 `Arrays` 私有静态内部类，底层直接代理原数组。调用 `set` 会同步修改原数组，而调用 `add` / `remove` 会抛出 `UnsupportedOperationException`。
2. **传入原始类型数组不会自动装箱拆散**：`int[] data = {1, 2, 3};` 传入 `Arrays.asList(data)` 后，由于泛型参数 `T...` 只能匹配引用类型，整个 `int[]` 被当作单个元素，返回的是长度为 `1` 的 `List<int[]>`，而不是 `List<Integer>`。需要转换时应使用 `Arrays.stream(data).boxed().toList()`。

### 数组拷贝方式与浅拷贝 / 深拷贝

Java 复制数组主要有三种标准方式。

- `System.arraycopy(src, srcPos, dest, destPos, length)`：JVM 原生内置方法（intrinsic），底层直接执行高效内存块拷贝，支持源数组与目标数组重叠时的安全搬移，是 `ArrayList` 扩容和 `Arrays.copyOf` 的底层实现。
- `Arrays.copyOf(original, newLength)` 与 `Arrays.copyOfRange(original, from, to)`：自动分配新数组并调用 `System.arraycopy`，超长部分补默认值，`copyOfRange` 采用左闭右开区间 `[from, to)`。
- `arr.clone()`：对一维原始数组与对象数组均可快速创建等长新数组，但只做**浅拷贝**。

对于一维原始类型数组（如 `int[]`），元素本身就是值，浅拷贝后的新数组与原数组完全独立。但对于**二维数组（`int[][]`）或可变对象数组（如 `StringBuilder[]`）**，上述三种方式都只复制最外层的引用槽位，内层行数组或对象仍然共享，修改内层状态会同时影响原数组与副本。深拷贝需要显式逐行或逐元素克隆。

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

**输出**

```text
hit index = 2, miss = -3, insertAt = 2
Arrays.asList(int[]) size = 1, boxed = [1, 2, 3]
origin  : [[99, 2], [3, 4]]
shallow : [[99, 2], [3, 4]]
deep    : [[1, 2], [3, 4]]
```

同一个 `char[]` 可以修改，拿它构造出来的字符串却不会跟着变。这个区别在[字符串与文本处理](03-strings-and-text.md)里接着看。

## 注意事项

最后一排可能比其他排少两个座位。遍历第 `row` 排时用 `seats[row].length`，用第一排的长度就有可能越界。

用 `seats.clone()` 留一份选座前的记录也有问题。外层数组虽然换了，里面每一排仍是同一个数组。想保留当时的状态，需要把每一排也复制出来。

## 习题

??? question "习题 1　用 JDK 21 模式匹配 switch 重构多分支类型分发"

    编写方法 `formatCommand(Object cmd)`，使用 JDK 21 模式匹配 `switch` 表达式按以下规则返回规范化文本，且不出现 `NullPointerException`。

    1. `null` 返回 `"NOOP"`；
    2. 空白字符串（`isBlank()` 为 `true`）返回 `"EMPTY_TEXT"`，其余字符串返回 `"TEXT:" + s.trim()`；
    3. 正整数 `Integer` 返回 `"RETRY:" + n`，`<= 0` 的整数返回 `"INVALID_COUNT"`；
    4. 其他类型返回 `"UNSUPPORTED:" + cmd.getClass().getSimpleName()`。

    并说明为什么带 `when` 守卫的 `case String s when s.isBlank()` 不能写在无守卫 `case String s` 之后。

    ??? note "参考解答"

        `case String s` 会匹配任意非空 `String` 对象。如果它排在 `case String s when s.isBlank()` 前面，后者永远无法到达，触发编译器**支配性错误（Dominated pattern）**。因此更具体的守卫分支必须前置。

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

        **输出**

        ```text
        NOOP
        EMPTY_TEXT
        TEXT:ping
        RETRY:3
        INVALID_COUNT
        UNSUPPORTED:Double
        ```

??? question "习题 2　利用 Arrays.binarySearch 的返回值实现有序数组插入"

    给定已按升序排列的 `int[] sorted` 与待插入值 `int target`，编写方法 `insertSorted(int[] sorted, int target)`，返回一个长度加 1 的新升序数组（若 `target` 已存在则允许插在命中位置）。要求直接利用 `Arrays.binarySearch` 的返回值定位插入下标，并用 `System.arraycopy` 完成两段复制。

    ??? note "参考解答"

        当 `Arrays.binarySearch` 命中时返回非负下标 `idx`。未命中时返回 `-(insertionPoint) - 1`，还原插入点公式为 `pos = (idx >= 0) ? idx : (-idx - 1)`。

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

        **输出**

        ```text
        insert 25 -> [10, 20, 25, 30, 40]
        insert 5  -> [5, 10, 20, 30, 40]
        insert 50 -> [10, 20, 30, 40, 50]
        insert 20 -> [10, 20, 20, 30, 40]
        ```

??? question "习题 3　安全深拷贝包含 null 行的锯齿数组"

    给定一个可能包含 `null` 行的二维数组 `int[][] matrix = {{1, 2}, null, {3, 4, 5}};`，如果直接写 `matrix[i].clone()` 会在遇到 `null` 行时抛出 `NullPointerException`。请编写工具方法 `deepCopy(int[][] matrix)` 完成安全深拷贝，并验证修改副本元素后原数组保持不变，且 `Arrays.deepEquals` 能正确反映拷贝前后的状态变化。

    ??? note "参考解答"

        深拷贝外层数组前先处理整个矩阵为 `null` 的情况，循环内对每行判断非 `null` 后再调用 `Arrays.copyOf`。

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

        **输出**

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
