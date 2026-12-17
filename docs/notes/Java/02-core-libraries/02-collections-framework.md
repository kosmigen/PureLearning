# 集合框架与底层结构

“最近阅读”最多保留三篇文章。依次打开 A、B、C，再打开一次 A，接下来打开 D。此时应该淘汰 B，按插入顺序删却会删掉 A。

`LinkedHashMap` 可以按访问顺序维护条目。用这种模式时，读取 A 就会把它移到末尾。此时再删除最前面的条目，删掉的正好是 B。

## `Collection` 与 `Map` 的关系

一篇文章有一串标签，通常用 `Collection<E>` 的子接口来表示。要根据文章编号查标题，就更适合 `Map<K, V>`。下面的箭头从接口指向它的子接口或实现类。

```mermaid
flowchart TB
    subgraph COL["单列集合 Collection 体系"]
        direction TB
        IT["Iterable"] --> C["Collection"]
        C --> SC["SequencedCollection (JDK 21)"]
        C --> SET["Set"]
        C --> Q["Queue"]
        SC --> LIST["List (ArrayList / LinkedList)"]
        SC --> DQ["Deque (ArrayDeque / LinkedList)"]
        Q --> DQ
        Q --> PQ["PriorityQueue"]
        SC --> SSET["SequencedSet (LinkedHashSet)"]
        SET --> SSET
        SET --> HSET["HashSet"]
        SSET --> NSET["SortedSet / NavigableSet (TreeSet)"]
    end

    subgraph MP["键值对 Map 体系"]
        direction TB
        M["Map"] --> HM["HashMap"]
        M --> SM["SequencedMap (JDK 21)"]
        SM --> LHM["LinkedHashMap"]
        SM --> NMAP["SortedMap / NavigableMap (TreeMap)"]
    end
```

### 常用集合实现选型速查

| 实现类 | 底层数据结构 | 典型查询/修改复杂度 | 有序性 | `null` 支持 | 线程安全 |
| :--- | :--- | :--- | :--- | :--- | :---: |
| `ArrayList` | 动态扩容 `Object[]` | 随机访问 `O(1)`，尾部均摊 `O(1)`，中间插删 `O(n)` | 插入顺序 | 允许 | 否 |
| `LinkedList` | 双向链表 `Node<E>` | 头尾 `O(1)`，按索引定位 `O(n)` | 插入顺序 | 允许 | 否 |
| `ArrayDeque` | 循环 `Object[]` | 头尾入队/出队均摊 `O(1)` | FIFO / LIFO | 禁止 `null` | 否 |
| `HashSet` | 基于 `HashMap` 键集 | 增删查均摊 `O(1)` | 无序 | 允许 1 个 `null` | 否 |
| `LinkedHashSet` | 基于 `LinkedHashMap` | 增删查均摊 `O(1)` | 插入顺序 | 允许 1 个 `null` | 否 |
| `TreeSet` | 基于 `TreeMap` 红黑树 | 增删查 `O(log n)` | 键自然/比较器有序 | 自然排序禁止 `null` | 否 |
| `HashMap` | 数组 + 链表 + 红黑树 | 增删查均摊 `O(1)` | 无序 | 允许 1 个 `null` 键、多 `null` 值 | 否 |
| `LinkedHashMap` | `HashMap` + 双向链表 | 增删查均摊 `O(1)` | 插入或访问顺序 | 允许 1 个 `null` 键、多 `null` 值 | 否 |
| `TreeMap` | 红黑树 | 增删查 `O(log n)` | 键自然/比较器有序 | 自然排序禁止 `null` 键 | 否 |

多线程并发读写场景不应直接使用上述非线程安全容器，也不推荐使用过时的全表同步类 `Vector`、`Hashtable` 或 `Stack`，应选用 `java.util.concurrent` 下的并发容器（如 `ConcurrentHashMap`、`CopyOnWriteArrayList`）。

## `ArrayList` 扩容机制与 `LinkedList` 对比

### `ArrayList` 的懒初始化与 1.5 倍扩容

`ArrayList` 内部维护连续数组 `transient Object[] elementData` 与实际元素数量 `int size`。

1. **懒初始化**：调用无参构造 `new ArrayList<>()` 时并不会立刻分配长度为 10 的数组，而是指向共享空数组常量 `DEFAULTCAPACITY_EMPTY_ELEMENTDATA`。直到第一次调用 `add` 时才按默认容量 **10** 分配底层数组，减少大量空集合的内存浪费。
2. 在 OpenJDK 21 中，常规追加触发扩容时，新容量一般取旧容量的约 1.5 倍。一次加入很多元素时还要容纳这批新元素。扩容会分配新数组，并把旧数组里的引用复制过去。
3. 一次要写入一万条记录时，可以用 `new ArrayList<>(10_000)` 预留容量。刚创建的列表仍然是空的，直接 `get(0)` 还会越界。

### 为什么工程中极少选用 `LinkedList`

教科书常以“链表中间插入 `O(1)`、数组移动 `O(n)`”作为对比结论，但该结论忽略了两项现实硬件与内存因素。

- **定位成本与内存放大**：`LinkedList.add(int index, E e)` 必须先从头或尾顺序遍历 `O(n)` 找到节点。而且每个元素都要额外包装成一个 `Node<E>` 对象（在 64 位开启压缩指针的 HotSpot JVM 中，对象头 12B + `item`/`next`/`prev` 三个引用 12B = 24B），比 `ArrayList` 单个 4B 引用高出数倍内存占用，并加大 GC 扫描压力。
- **CPU 缓存局部性（Cache Locality）**：`ArrayList` 的连续数组能高效命中 CPU L1/L2 缓存行，`System.arraycopy` 底层由 SIMD 向量指令加速；`LinkedList` 节点分散在堆内存各处，遍历时频繁触发缓存未命中（Cache Miss）。

因此，**绝大多数列表场景优先选择 `ArrayList`**。需要队列或栈语义时优先选择 `ArrayDeque`。只有已经持有 `ListIterator` 并在遍历途中频繁就地插删节点时，`LinkedList` 才有局部优势。

## `HashMap` 如何存放和查找键值对

先根据键的哈希值选中一个桶。桶里可能没有条目，也可能已经有一串相互冲突的键。下面看 OpenJDK 21 中的 `HashMap.put` 怎么处理这些情况。

### 1. 哈希扰动与 2 的幂容量

计算键落入哪个桶时，`HashMap` 并不直接对数组长度 `n` 取模 `%`，而是先做扰动再按位与。

```java
static final int hash(Object key) {
    int h;
    return (key == null) ? 0 : (h = key.hashCode()) ^ (h >>> 16);
}
// 桶下标计算：
int index = (n - 1) & hash;
```

- 在 OpenJDK 21 中，`HashMap` 的桶数组长度 `n` 是 2 的幂。`(n - 1) & hash` 取出低位作为下标。比如 `n = 16` 时取最低 4 位，范围是 0 到 15。这个写法对负哈希值也会给出非负下标，直接写 `hash % n` 却可能得到负数。
- **高 16 位异或扰动**：当数组长度较小（如 16 或 64）时，`(n - 1) & hash` 只会用到哈希值的最低几位。将高 16 位右移后与低 16 位异或，把高位变化混入低位，能显著降低仅在高位存在差异的键（如相近浮点数或特定编码对象）的桶碰撞率。

### 2. 负载因子、树化与退化阈值

| 参数常量 | 默认值 | 设计原因 |
| :--- | :--- | :--- |
| `DEFAULT_INITIAL_CAPACITY` | `16` | 懒加载首次 `put` 分配的默认桶数组长度 |
| `DEFAULT_LOAD_FACTOR` | `0.75f` | 空间利用率与碰撞概率的平衡点；扩容阈值 `threshold = capacity * loadFactor` |
| `TREEIFY_THRESHOLD` | `8` | `putVal` 向已有 8 个节点的链表再加一个新键时，会尝试树化。更新已有键不增加节点 |
| `MIN_TREEIFY_CAPACITY` | `64` | 桶数组长度不到 64 时，先尝试扩容，把冲突的键分散开 |
| `UNTREEIFY_THRESHOLD` | `6` | 扩容拆分红黑树时，分到一边的节点数不超过 6，就把这一边转回链表。普通删除还会考虑树的形状 |

### 3. `putVal` 写入与扩容高低位拆分

```mermaid
flowchart TD
    S["计算 hash 和桶下标"] --> E{"桶里已有这个键吗？"}
    E -->|"有"| OV["替换旧值并返回"]
    E -->|"没有"| B{"桶的结构"}
    B -->|"空桶"| NEW["放入新节点"]
    B -->|"红黑树"| TP["在树中插入"]
    B -->|"链表"| LP["把新节点接在末尾"]
    LP --> TH{"插入前已有至少 8 个节点？"}
    TH -->|"是"| MC{"数组长度至少 64？"}
    MC -->|"否"| RS["尝试扩容"]
    MC -->|"是"| TF["链表转成红黑树"]
    NEW --> SZ["增加 size，检查是否超过扩容阈值"]
    TP --> SZ
    TH -->|"否"| SZ
    RS --> SZ
    TF --> SZ
```

JDK 8 对扩容做了两项关键改进。

1. **尾插法替代头插法**：JDK 7 扩容采用链表头插法，多线程并发扩容时容易形成环形链表导致 `get` 死循环；JDK 8 改为保持原顺序的尾插法，消除了死链（但并发写仍会导致元素丢失或覆盖，`HashMap` 依然非线程安全）。
2. **高低位拆分免重算哈希**：当容量从 `oldCap` 翻倍到 `2 * oldCap` 时，掩码仅向左多覆盖一位（即 `oldCap` 对应的那一个二进制位）。因此原有桶 `j` 中的每个节点只有两种去向：
   - `(e.hash & oldCap) == 0`：留在原下标 `j`（`loHead` / `loTail` 链表）；
   - `(e.hash & oldCap) != 0`：移动到新下标 `j + oldCap`（`hiHead` / `hiTail` 链表）。
   整个迁移过程不需要重新计算 `hashCode()`，只需一次按位与即可将单桶均匀拆成两份。

### 4. 容量预估与自定义键契约

JDK 19 起提供了静态工厂方法 `HashMap.newHashMap(int numMappings)`（以及 `HashSet.newHashSet`、`LinkedHashMap.newLinkedHashMap`），能按 `0.75` 负载因子自动计算出恰好容纳 `numMappings` 个元素而不触发扩容的初始容量（等价于早期的 `(int) Math.ceil(expected / 0.75)`）。

自定义对象作为 `HashMap` 的键时必须遵守两条硬约束。

1. **同时正确重写 `equals` 与 `hashCode`**（`record` 类型会自动生成一致的实现）：若 `a.equals(b)` 为 `true`，则 `a.hashCode() == b.hashCode()` 必须成立；
2. **键参与哈希计算的字段应保持不可变**：将键存入 `HashMap` 后再修改其影响 `hashCode()` 的字段，会导致后续查找定位到新桶而找不到旧节点，造成“内存泄漏式”条目滞留。

```java title="HashMapMechanicsDemo.java"
import java.util.HashMap;
import java.util.Map;

public class HashMapMechanicsDemo {
    // 使用 record 保证键字段不可变且 equals/hashCode 一致
    record TenantKey(String region, int id) {}

    public static void main(String[] args) {
        // JDK 19+ 静态工厂：根据预期条目数精确计算底层容量，避免无谓扩容
        Map<TenantKey, String> registry = HashMap.newHashMap(4);
        registry.put(new TenantKey("cn-east", 101), "order-db");
        registry.put(new TenantKey("us-west", 202), "billing-db");

        // 原子化组合查询与更新方法（JDK 8+）
        registry.computeIfAbsent(new TenantKey("eu-central", 303), k -> "audit-db-" + k.id());
        registry.merge(new TenantKey("cn-east", 101), "-primary", String::concat);

        System.out.println("cn-east : " + registry.get(new TenantKey("cn-east", 101)));
        System.out.println("eu      : " + registry.get(new TenantKey("eu-central", 303)));
        System.out.println("size    : " + registry.size());
    }
}
```

**输出**

```text
cn-east : order-db-primary
eu      : audit-db-303
size    : 3
```

## `LinkedHashMap` 与 LRU 缓存实现

`LinkedHashMap` 继承自 `HashMap`，在其静态内部类 `Entry<K,V>` 上增加了 `before` 和 `after` 两个引用，将所有已存入的条目串联成一条全局双向链表。构造参数 `accessOrder` 决定了链表的维护顺序。

- **`accessOrder = false`（默认）**：按**插入顺序**维护链表（重复 `put` 覆盖已有键的值不会改变该键在链表中的位置）。
- **`accessOrder = true`**：按**访问顺序**维护链表。每次调用 `get`、`getOrDefault`、`put`、`replace`、`compute*` 等访问某条目时，都会将该节点移动到双向链表尾部，链表头部自然保持“最久未被访问（Least Recently Used）”的条目。

结合覆写钩子方法 `removeEldestEntry(Map.Entry<K, V> eldest)`（每次插入新节点后回调），只需十余行代码即可构建固定容量的单线程 LRU 缓存。

```java title="LruCacheDemo.java"
import java.util.LinkedHashMap;
import java.util.Map;

public class LruCacheDemo {
    static final class LruCache<K, V> extends LinkedHashMap<K, V> {
        private final int maxEntries;

        LruCache(int maxEntries) {
            // 第三个参数 accessOrder = true 开启按访问顺序重排
            super(Math.max(16, (int) Math.ceil(maxEntries / 0.75f) + 1), 0.75f, true);
            this.maxEntries = maxEntries;
        }

        @Override
        protected boolean removeEldestEntry(Map.Entry<K, V> eldest) {
            return size() > maxEntries;
        }
    }

    public static void main(String[] args) {
        LruCache<String, Integer> cache = new LruCache<>(3);
        cache.put("A", 1);
        cache.put("B", 2);
        cache.put("C", 3);
        System.out.println("init          : " + cache.keySet());

        // 访问 A，使 A 移动到链表尾部（最新访问），B 变为最久未访问
        cache.get("A");
        System.out.println("after get(A)  : " + cache.keySet());

        // 插入 D 触发容量上限，淘汰最久未访问的 B
        cache.put("D", 4);
        System.out.println("after put(D)  : " + cache.keySet());
    }
}
```

**输出**

```text
init          : [A, B, C]
after get(A)  : [B, C, A]
after put(D)  : [C, A, D]
```

> 访问顺序模式的 `LinkedHashMap` 在 `get` 时也可能调整链表。多个线程共用一份缓存时，读取也要考虑同步。还需要过期、容量统计等功能时，可以评估现成的缓存实现。

## `TreeMap`、`TreeSet` 与排序契约

当业务不仅需要键值查找，还需要**按序遍历、前驱/后继邻近查找或区间切片**（如时间窗索引、一致性哈希环）时，应选择基于红黑树的 `TreeMap` 与 `TreeSet`（`TreeSet` 内部直接委托给一个键为元素、值为静态哑对象 `PRESENT` 的 `TreeMap`）。

### `Comparable` 与 `Comparator`

- **`Comparable<T>`（自然排序）**：由元素类自身实现 `compareTo(T other)`，表达该类型的唯一默认顺序（如 `String` 字典序、`Integer` 数值序）。
- **`Comparator<T>`（外部比较器）**：与元素类解耦，按需定义多种排序维度，推荐用 `Comparator.comparing(...).thenComparing(...)` 链式构造，禁止用 `a - b` 做整数比较（存在整数减法溢出风险，应使用 `Integer.compare(a, b)`）。

`TreeMap` 和 `TreeSet` 判定两个键是否“相等”的唯一依据是 **`compareTo(k1, k2) == 0`**（或 `comparator.compare(k1, k2) == 0`），而**不调用 `equals()`**。如果某个 `Comparator` 只按长度比较字符串，那么 `"cat"` 与 `"dog"` 会被 `TreeSet` 视为重复元素导致后者无法存入。设计排序逻辑时，应尽量保持 `compare == 0` 与 `equals` 语义一致，或添加二级决胜键（Tie-breaker）。

```java title="TreeMapNavigableDemo.java"
import java.util.Comparator;
import java.util.NavigableMap;
import java.util.TreeMap;

public class TreeMapNavigableDemo {
    record TaskKey(int priority, String code) {}

    public static void main(String[] args) {
        // 先按优先级升序，优先级相同时按编码字典序作为决胜键，避免误去重
        Comparator<TaskKey> order = Comparator
            .comparingInt(TaskKey::priority)
            .thenComparing(TaskKey::code);

        NavigableMap<TaskKey, String> schedule = new TreeMap<>(order);
        schedule.put(new TaskKey(2, "T-20"), "sync-index");
        schedule.put(new TaskKey(1, "T-11"), "flush-wal");
        schedule.put(new TaskKey(1, "T-05"), "health-check");
        schedule.put(new TaskKey(3, "T-30"), "archive-log");

        System.out.println("ordered keys : " + schedule.keySet());
        System.out.println("first entry  : " + schedule.firstEntry());
        // 区间视图：所有优先级为 1 的任务（左闭右开）
        var p1Range = schedule.subMap(
            new TaskKey(1, ""), true,
            new TaskKey(2, ""), false
        );
        System.out.println("priority 1   : " + p1Range.values());
    }
}
```

**输出**

```text
ordered keys : [TaskKey[priority=1, code=T-05], TaskKey[priority=1, code=T-11], TaskKey[priority=2, code=T-20], TaskKey[priority=3, code=T-30]]
first entry  : TaskKey[priority=1, code=T-05]=health-check
priority 1   : [health-check, flush-wal]
```

## `ArrayDeque`：现代栈与队列的默认实现

`ArrayDeque` 底层使用**循环数组 `Object[] elements`** 配合头指针 `head` 与尾指针 `tail` 实现双端队列，通过取模回绕索引（`inc` / `dec`）在数组首尾均摊 `O(1)` 完成入队和出队。在 JDK 21 中，其默认初始数组长度为 16。容量不足触发 `grow` 时，当前容量小于 64 约按 2 倍扩张（`oldCapacity + 2`），大于等于 64 时按 1.5 倍（`+ oldCapacity >> 1`）增长。

- **替代遗留 `Stack`**：`java.util.Stack` 继承自过时的全方法同步类 `Vector`，不仅单线程下锁开销无谓，还暴露了按索引随意修改的破坏栈封装的方法。官方 Javadoc 明确建议用 `Deque<E> stack = new ArrayDeque<>()` 配合 `push` / `pop` / `peek` 实现栈。
- **优于 `LinkedList` 做队列**：无节点包装开销，缓存命中率显著更高。
- **唯一约束**：`ArrayDeque` 禁止存入 `null`（因为 `poll()` / `peek()` 用返回 `null` 表示队列为空）。

```java title="ArrayDequeDemo.java"
import java.util.ArrayDeque;
import java.util.Deque;

public class ArrayDequeDemo {
    public static void main(String[] args) {
        // 作为 LIFO 栈使用
        Deque<String> stack = new ArrayDeque<>();
        stack.push("frame-1");
        stack.push("frame-2");
        stack.push("frame-3");
        System.out.println("stack pop  : " + stack.pop() + ", peek=" + stack.peek());

        // 作为 FIFO 队列使用
        Deque<String> queue = new ArrayDeque<>();
        queue.offerLast("req-1");
        queue.offerLast("req-2");
        queue.offerLast("req-3");
        System.out.println("queue poll : " + queue.pollFirst() + ", rest=" + queue);
    }
}
```

**输出**

```text
stack pop  : frame-3, peek=frame-2
queue poll : req-1, rest=[req-2, req-3]
```

## 不可变集合与 JDK 21 `SequencedCollection`

### JDK 9+ 不可变工厂方法与旧式“只读视图”的差异

JDK 9（JEP 269）引入了 `List.of`、`Set.of`、`Map.of`（最多 10 对键值）、`Map.ofEntries`（任意数量），JDK 10 补充了 `List.copyOf`、`Set.copyOf`、`Map.copyOf`。它们返回的集合不仅拒绝修改，在内存布局上也经过紧凑优化（例如 1～2 个元素的 `List.of` 直接存成字段而不分配数组）。开发者常将其与 `Arrays.asList` 及 `Collections.unmodifiableList` 混淆，三者语义截然不同。

| 创建方式 | 允许 `add`/`remove` | 允许 `set` 修改元素 | 允许 `null` 元素 | 底层源集合/数组变更时是否受影响 |
| :--- | :---: | :---: | :---: | :--- |
| `Arrays.asList(a, b)` | 否（抛 UOE） | 是 | 是 | 是（直接包装原数组，双向联动） |
| `Collections.unmodifiableList(src)` | 否（抛 UOE） | 否（抛 UOE） | 视 `src` 而定 | 是（只读视图，修改 `src` 会透传） |
| `List.of(a, b)` / `List.copyOf(src)` | 否（抛 UOE） | 否（抛 UOE） | 否（抛 NPE） | 否（真正独立不可变；若 `src` 已是不可变则直接复用不拷贝） |

`Set.of` 和 `Map.of` 在传入重复元素或重复键时会直接抛出 `IllegalArgumentException`，并且为了防止业务代码意外依赖其迭代顺序，JVM 每次启动会对 `Set.of`/`Map.of` 的迭代偏移加入随机盐（Salt）。

### JDK 21 `SequencedCollection` 统一首尾契约（JEP 431）

在 JDK 21 之前，不同有序集合获取首尾元素的 API 高度割裂：`List` 用 `get(0)` 和 `get(size() - 1)`，`Deque` 用 `getFirst()`/`getLast()`，`SortedSet` 用 `first()`/`last()`，`LinkedHashSet` 甚至没有直接取末尾元素的方法。

JDK 21 引入了三个接口。

- **`SequencedCollection<E>`**：统一提供 `getFirst()`、`getLast()`、`addFirst(E)`、`addLast(E)`、`removeFirst()`、`removeLast()` 与 `reversed()`。`List`、`Deque`、`SequencedSet` 均继承自该接口。
- **`SequencedSet<E>`**：`LinkedHashSet`、`SortedSet`/`TreeSet` 实现该接口，调用 `addFirst`/`addLast` 添加已存在元素时会将其移动到首尾。
- **`SequencedMap<K, V>`**：`LinkedHashMap`、`SortedMap`/`TreeMap` 实现该接口，提供 `firstEntry()`、`lastEntry()`、`pollFirstEntry()`、`pollLastEntry()`、`putFirst`/`putLast` 与 `reversed()`。

其中 `reversed()` 返回的是**与原集合共享底层数据的反向视图**（`O(1)` 构造，不拷贝元素），对视图的修改会直接反映到原集合上（不可变集合的 `reversed()` 则同样不可变）。

```java title="SequencedCollectionsDemo.java"
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.SequencedCollection;
import java.util.SequencedMap;

public class SequencedCollectionsDemo {
    public static void main(String[] args) {
        SequencedCollection<String> steps = new ArrayList<>(List.of("parse", "validate", "execute"));
        steps.addFirst("init");
        steps.addLast("cleanup");
        System.out.println("first    : " + steps.getFirst());
        System.out.println("last     : " + steps.getLast());
        System.out.println("reversed : " + steps.reversed());

        // reversed() 是实时视图：对反向视图的操作直接影响原集合
        steps.reversed().removeFirst(); // 等价于移除原集合末尾的 "cleanup"
        System.out.println("after rv : " + steps);

        SequencedMap<String, Integer> stages = new LinkedHashMap<>();
        stages.put("s1", 10);
        stages.put("s2", 20);
        stages.putFirst("s0", 5); // JDK 21：直接插入到 LinkedHashMap 头部
        System.out.println("map head : " + stages.firstEntry() + ", tail : " + stages.lastEntry());
        System.out.println("map rev  : " + stages.reversed());
    }
}
```

**输出**

```text
first    : init
last     : cleanup
reversed : [cleanup, execute, validate, parse, init]
after rv : [init, parse, validate, execute]
map head : s0=5, tail : s2=20
map rev  : {s2=20, s1=10, s0=5}
```

## `fail-fast` 迭代器与遍历安全修改

`ArrayList`、`HashMap` 等非并发集合内部维护一个结构修改计数器 `protected transient int modCount`（每次增删元素或扩容使其递增）。创建迭代器时，迭代器记录快照 `expectedModCount = modCount`。此后每次调用 `next()` 或 `remove()` 前都会校验 `modCount == expectedModCount`，一旦不一致便立即抛出 `ConcurrentModificationException`（即 **fail-fast 快速失败**机制）。

需要明确的是，`fail-fast` 机制依赖非 `volatile` 的 `modCount`，**仅用于尽最大努力及早暴露单线程误用或并发修改 Bug，不能作为多线程正确性保证**。甚至在单线程下，增强 `for` 循环中删除 `ArrayList` 的倒数第二个元素时，由于下一次 `hasNext()` 判断 `cursor == size` 直接返回 `false` 退出了循环，反而不会触发异常，容易埋下隐蔽逻辑错误。

遍历时安全删除元素有三种规范写法。

1. **使用 `Collection.removeIf(Predicate)`**（JDK 8+ 推荐，对 `ArrayList` 内部采用位图一次原地压缩，时间复杂度 `O(n)`，避免反复数组搬移）；
2. **显式使用 `Iterator.remove()`**（迭代器会同步更新 `expectedModCount`）；
3. **倒序按索引删除**（仅适用于随机访问的 `List`）。

```java title="FailFastAndRemovalDemo.java"
import java.util.ArrayList;
import java.util.ConcurrentModificationException;
import java.util.Iterator;
import java.util.List;

public class FailFastAndRemovalDemo {
    public static void main(String[] args) {
        // 反例：增强 for 底层使用 Iterator，直接调用 list.remove 触发 fail-fast
        List<String> broken = new ArrayList<>(List.of("ok", "expired", "ok", "expired"));
        try {
            for (String item : broken) {
                if ("expired".equals(item)) {
                    broken.remove(item);
                }
            }
        } catch (ConcurrentModificationException e) {
            System.out.println("caught   : " + e.getClass().getSimpleName());
        }

        // 正确方式 1：Iterator.remove()
        List<String> byIter = new ArrayList<>(List.of("ok", "expired", "pending", "expired"));
        Iterator<String> it = byIter.iterator();
        while (it.hasNext()) {
            if ("expired".equals(it.next())) {
                it.remove();
            }
        }
        System.out.println("iterator : " + byIter);

        // 正确方式 2：removeIf（ArrayList 内部 O(n) 批量压缩）
        List<String> byRemoveIf = new ArrayList<>(List.of("ok", "expired", "pending", "expired"));
        byRemoveIf.removeIf("expired"::equals);
        System.out.println("removeIf : " + byRemoveIf);
    }
}
```

**输出**

```text
caught   : ConcurrentModificationException
iterator : [ok, pending]
removeIf : [ok, pending]
```

## 注意事项

访问顺序模式下，在遍历 `entrySet()` 时再调 `map.get(key)` 可能改变迭代顺序。当前条目的值直接从 `entry.getValue()` 取即可。

还有一个容易漏掉的细节。`containsKey` 可以判断文章是否在记录里，但不会把它移到最近访问的位置。

## 习题

??? question "习题 1　定位 `HashMap` 可变键隐患与三种只读列表的语义差异"

    阅读以下代码片段，回答两个问题。

    ```java
    // 场景 A
    class MutableKey {
        String id;
        MutableKey(String id) { this.id = id; }
        @Override public int hashCode() { return id.hashCode(); }
        @Override public boolean equals(Object o) {
            return o instanceof MutableKey other && id.equals(other.id);
        }
    }
    Map<MutableKey, String> map = new HashMap<>();
    MutableKey k = new MutableKey("A");
    map.put(k, "payload");
    k.id = "B";
    // 问题 1：此时 map.get(k)、map.get(new MutableKey("A"))、map.size() 各自返回什么？

    // 场景 B
    List<String> origin = new ArrayList<>(List.of("x", "y"));
    List<String> view = Collections.unmodifiableList(origin);
    List<String> snapshot = List.copyOf(origin);
    origin.add("z");
    // 问题 2：此时 view 与 snapshot 的内容分别是什么？
    ```

    ??? note "参考解答"

        1. **场景 A**：
           - `map.get(k)` 返回 `null`：因为 `k.id` 改为 `"B"` 后，`k.hashCode()` 变化，查找落入 `"B"` 对应的桶，找不到原条目（即便恰好哈希碰撞落入同一桶，原桶节点的 `key` 指针指向的就是 `k` 自身，`k == e.key` 偶然命中，但正常情况下落在不同桶返回 `null`）；
           - `map.get(new MutableKey("A"))` 返回 `null`：虽然按 `"A"` 定位到了原来的桶，但桶里存放的节点 `key` 的 `id` 已经变成 `"B"`，`equals` 返回 `false`；
           - `map.size()` 仍然是 `1`：条目既查不到也删不掉，滞留在哈希表中形成事实上的内存泄漏。因此 **`HashMap` 的键必须不可变**（或仅使用不可变字段参与 `hashCode`/`equals`）。
        2. **场景 B**：
           - `view` 的内容变为 `[x, y, z]`，因为 `Collections.unmodifiableList` 仅套了一层禁止写操作的包装视图，底层依然直接引用 `origin`；
           - `snapshot` 的内容保持 `[x, y]`，因为 `List.copyOf` 在源集合可变时会做一次防御性拷贝，生成真正独立的不可变列表。

??? question "习题 2　扩展 `LinkedHashMap` 实现带命中统计的 LRU 缓存"

    基于 `LinkedHashMap` 编写一个 `StatsLruCache<K, V>` 类。

    1. 构造器接收最大容量 `capacity`（要求 `capacity > 0`），开启访问顺序模式并在超出容量时自动淘汰最久未访问条目；
    2. 提供 `V lookup(K key)` 方法查询值并统计 `hits`（命中次数）与 `misses`（未命中次数），提供 `putValue(K key, V value)` 写入条目（忽略 `null` 值或明确拒绝）；
    3. 演示容量为 2 时依次写入 `k1`、`k2`，查询 `k1`、`k3`，再写入 `k3`，输出最终键顺序（从最旧到最新）、命中次数与未命中次数。

    ??? note "参考解答"

        ```java title="Ex2StatsLruCache.java"
        import java.util.LinkedHashMap;
        import java.util.List;
        import java.util.Map;
        import java.util.Objects;

        public class Ex2StatsLruCache {
            static final class StatsLruCache<K, V> {
                private final LinkedHashMap<K, V> delegate;
                private int hits;
                private int misses;

                StatsLruCache(int capacity) {
                    if (capacity <= 0) {
                        throw new IllegalArgumentException("capacity must be > 0");
                    }
                    this.delegate = new LinkedHashMap<>(16, 0.75f, true) {
                        @Override
                        protected boolean removeEldestEntry(Map.Entry<K, V> eldest) {
                            return size() > capacity;
                        }
                    };
                }

                public V lookup(K key) {
                    V val = delegate.get(key);
                    if (val != null) {
                        hits++;
                    } else {
                        misses++;
                    }
                    return val;
                }

                public void putValue(K key, V value) {
                    Objects.requireNonNull(value, "value must not be null");
                    delegate.put(key, value);
                }

                public List<K> keysOldestFirst() {
                    return List.copyOf(delegate.keySet());
                }

                public int hits() { return hits; }
                public int misses() { return misses; }
            }

            public static void main(String[] args) {
                StatsLruCache<String, String> cache = new StatsLruCache<>(2);
                cache.putValue("k1", "v1");
                cache.putValue("k2", "v2");

                System.out.println("lookup k1 : " + cache.lookup("k1")); // 命中，k1 移至尾部
                System.out.println("lookup k3 : " + cache.lookup("k3")); // 未命中
                cache.putValue("k3", "v3");                              // 淘汰 k2

                System.out.println("keys      : " + cache.keysOldestFirst());
                System.out.println("stats     : hits=" + cache.hits() + ", misses=" + cache.misses());
            }
        }
        ```

        **输出**

        ```text
        lookup k1 : v1
        lookup k3 : null
        keys      : [k1, k3]
        stats     : hits=1, misses=1
        ```

??? question "习题 3　利用 `TreeMap` 与 `SequencedMap` 实现有序排行榜与区间查询"

    用 `record Player(String name, int score)` 表示一名玩家的成绩。请用这些记录做一个排行榜。

    1. 使用 `TreeMap`（以 `SequencedMap` 或 `NavigableMap` 承接）按 `score` **降序**排列，分数相同时按 `name` **升序**排列，值为玩家段位字符串；
    2. 演示如何取出排名最高与最低的条目（使用 JDK 21 `firstEntry()` / `lastEntry()`），以及借助 `reversed()` 输出从低到高的完整排名；
    3. 使用 `subMap` 筛选出分数在 `[80, 95]` 闭区间内的所有玩家名称。

    ??? note "参考解答"

        ```java title="Ex3Leaderboard.java"
        import java.util.Comparator;
        import java.util.NavigableMap;
        import java.util.TreeMap;

        public class Ex3Leaderboard {
            record Player(String name, int score) {}

            public static void main(String[] args) {
                Comparator<Player> rankOrder = Comparator
                    .comparingInt(Player::score).reversed()
                    .thenComparing(Player::name);

                NavigableMap<Player, String> board = new TreeMap<>(rankOrder);
                board.put(new Player("Alice", 95), "Diamond");
                board.put(new Player("Bob", 88), "Gold");
                board.put(new Player("Carol", 95), "Diamond");
                board.put(new Player("Dave", 76), "Silver");
                board.put(new Player("Eve", 80), "Gold");

                System.out.println("top    : " + board.firstEntry());
                System.out.println("bottom : " + board.lastEntry());
                System.out.println("asc    : " + board.reversed().keySet());

                // 降序排列下，fromKey 是上限边界 (95, ""), toKey 是下限边界 (80, "\uffff")
                var slice = board.subMap(
                    new Player("", 95), true,
                    new Player("\uffff", 80), true
                );
                System.out.println("80..95 : " + slice.keySet().stream().map(Player::name).toList());
            }
        }
        ```

        **输出**

        ```text
        top    : Player[name=Alice, score=95]=Diamond
        bottom : Player[name=Dave, score=76]=Silver
        asc    : [Player[name=Dave, score=76], Player[name=Eve, score=80], Player[name=Bob, score=88], Player[name=Carol, score=95], Player[name=Alice, score=95]]
        80..95 : [Alice, Carol, Bob, Eve]
        ```

## 参考资料

- [Java SE 21 Documentation — The Collections Framework](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/doc-files/coll-overview.html)
- [OpenJDK JEP 431: Sequenced Collections](https://openjdk.org/jeps/431)
- [OpenJDK JEP 269: Convenience Factory Methods for Collections](https://openjdk.org/jeps/269)
- [Java SE 21 API — `java.util.HashMap`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/HashMap.html)
- [Java SE 21 API — `java.util.ArrayDeque`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/ArrayDeque.html)
- [Java SE 21 API — `java.util.SequencedCollection`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/SequencedCollection.html)
