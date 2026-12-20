# 集合框架与底层结构

数据结构选型直接决定程序的查找延迟与内存开销。本文梳理 Java 集合框架的 `Collection` 与 `Map` 层次、`ArrayList` 与 `LinkedList` 的底层差异、`HashMap` 分桶与扩容机制、`LinkedHashMap` 与 LRU 缓存、`TreeMap` 排序契约、`ArrayDeque` 循环数组、不可变集合与 `SequencedCollection`，以及 `fail-fast` 迭代器的修改规则。示例基于 JDK 21 LTS（`SequencedCollection` 族接口自 JDK 21 引入，`HashMap.newHashMap` 等容量工厂方法自 JDK 19 引入）。

## 集合层次结构与选型

Java 集合框架按数据组织方式分为 `Collection<E>`（单列元素集合）和 `Map<K, V>`（键值对映射）两套接口体系。下图展示了核心接口与常见实现之间的继承关系（箭头从父接口指向子接口或实现类）：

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

### 常用实现类选型对比

| 实现类 | 底层数据结构 | 典型查询/修改复杂度 | 有序性 | `null` 支持 | 线程安全 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `ArrayList` | 动态扩容 `Object[]` | 随机访问 `O(1)`，尾部均摊 `O(1)`，中间插删 `O(n)` | 插入顺序 | 允许 | 否 |
| `LinkedList` | 双向链表 `Node<E>` | 头尾 `O(1)`，按索引定位 `O(n)` | 插入顺序 | 允许 | 否 |
| `ArrayDeque` | 循环 `Object[]` | 头尾入队/出队均摊 `O(1)` | FIFO / LIFO | 禁止 `null` | 否 |
| `HashSet` | 基于 `HashMap` 键集 | 增删查均摊 `O(1)` | 无序 | 允许 1 个 `null` | 否 |
| `LinkedHashSet` | 基于 `LinkedHashMap` | 增删查均摊 `O(1)` | 插入顺序 | 允许 1 个 `null` | 否 |
| `TreeSet` | 基于 `TreeMap` 红黑树 | 增删查 `O(log n)` | 键自然/比较器有序 | 自然排序禁止 `null` | 否 |
| `HashMap` | 数组 + 链表 + 红黑树 | 增删查均摊 `O(1)` | 无序 | 允许 1 个 `null` 键、多 `null` 值 | 否 |
| `LinkedHashMap` | `HashMap` + 双向链表 | 增删查均摊 `O(1)` | 插入或访问顺序 | 允许 1 个 `null` 键、多 `null` 值 | 否 |
| `TreeMap` | 红黑树 | 增删查 `O(log n)` | 键自然/比较器有序 | 自然排序禁止 `null` 键 | 否 |

多线程并发读写场景不应直接使用上述非线程安全容器，也不推荐使用过时的全表同步类 `Vector`、`Hashtable` 或 `Stack`，应选用 `java.util.concurrent` 包下的并发容器（如 `ConcurrentHashMap`、`CopyOnWriteArrayList`）。

## `ArrayList` 与 `LinkedList` 的底层差异

### `ArrayList` 的懒初始化与扩容策略

`ArrayList` 内部维护连续数组 `transient Object[] elementData` 与实际元素数量 `int size`，其内存分配围绕以下策略展开：

- **懒初始化**：调用无参构造 `new ArrayList<>()` 时不会立即分配长度为 10 的数组，而是复用共享空数组 `DEFAULTCAPACITY_EMPTY_ELEMENTDATA`。直到首次调用 `add` 时才按默认容量 10 分配底层数组，减少大量空列表带来的内存浪费。
- **1.5 倍扩容**：在 OpenJDK 21 中，常规追加触发扩容时，新容量取旧容量的约 1.5 倍（`oldCapacity + (oldCapacity >> 1)`）；批量添加大量元素时则会扩展到足以容纳全部新元素的长度。扩容会分配新数组并通过 `Arrays.copyOf` 将旧数组中的引用搬移过去。
- **预分配容量**：已知大致元素规模时（例如批量写入一万条记录），使用 `new ArrayList<>(10_000)` 可避免中途多次扩容和拷贝。需要注意，构造参数仅预留底层数组空间，列表的逻辑长度 `size` 仍为 0，直接调用 `get(0)` 仍会抛出 `IndexOutOfBoundsException`。

### `LinkedList` 的定位开销与缓存局部性劣势

按渐近复杂度比较，人们常把“链表中间插入 `O(1)`、数组搬移 `O(n)`”当作选型依据，但在真实硬件与 JVM 内存模型下，`LinkedList` 存在两处明显短板：

- **定位成本与内存放大**：调用 `LinkedList.add(int index, E e)` 前，仍须从头或尾遍历 `O(n)` 定位目标节点；同时每个元素都要额外封装为一个 `Node<E>` 对象（在 64 位开启压缩指针的 HotSpot JVM 中，12B 对象头 + `item`/`next`/`prev` 三个 4B 引用 = 24B），比 `ArrayList` 单个 4B 引用高出数倍内存占用，并增加 GC 扫描负担。
- **CPU 缓存局部性（Cache Locality）**：`ArrayList` 的连续数组对 CPU L1/L2 缓存行友好，`System.arraycopy` 底层由 SIMD 向量指令加速；`LinkedList` 节点分散在堆内存各处，顺序遍历时会频繁触发缓存未命中（Cache Miss）。

因此，列表场景默认优先使用 `ArrayList`，队列与栈场景优先使用 `ArrayDeque`。仅当代码已经持有 `ListIterator` 并在遍历途中频繁就地插删节点时，`LinkedList` 才具备局部优势。

## `HashMap` 底层结构与扩容机制

`HashMap` 通过键的哈希值定位桶下标，在桶内根据冲突程度动态切换链表与红黑树。以下行为以 OpenJDK 21 实现为准。

### 哈希扰动与 2 的幂容量

计算键落入哪个桶时，`HashMap` 不直接对数组长度 `n` 取模 `%`，而是先做高位扰动再按位与：

```java
static final int hash(Object key) {
    int h;
    return (key == null) ? 0 : (h = key.hashCode()) ^ (h >>> 16);
}
// 桶下标计算：
int index = (n - 1) & hash;
```

- **2 的幂长度与非负下标**：`HashMap` 的桶数组长度 `n` 始终保持为 2 的幂，`(n - 1) & hash` 直接截取哈希值的低位作为下标（例如 `n = 16` 时取最低 4 位，落入 `0..15`）。即使 `hashCode()` 为负数，按位与的结果也始终是非负下标，避免了 `hash % n` 产生负数的问题。
- **高 16 位异或扰动**：当数组长度较小（如 16 或 64）时，`(n - 1) & hash` 只用到最低几位。将高 16 位无符号右移后与低 16 位异或，能把高位差异混入低位，降低仅在高位存在变化的键（如相近浮点数或特定编码对象）的桶碰撞率。

### 负载因子、树化与退化阈值

| 参数常量 | 默认值 | 设计原因 |
| :--- | :--- | :--- |
| `DEFAULT_INITIAL_CAPACITY` | `16` | 懒加载首次 `put` 时分配的默认桶数组长度 |
| `DEFAULT_LOAD_FACTOR` | `0.75f` | 空间利用率与冲突概率的折中；扩容阈值 `threshold = capacity * loadFactor` |
| `TREEIFY_THRESHOLD` | `8` | `putVal` 向已有 8 个节点的链表再插入新键时触发树化检查；更新已有键不增加节点 |
| `MIN_TREEIFY_CAPACITY` | `64` | 桶数组长度不足 64 时优先扩容而非树化，先把冲突键分散到更多桶中 |
| `UNTREEIFY_THRESHOLD` | `6` | 扩容拆分红黑树时，分到某一侧的节点数不超过 6 则转回链表；普通删除还会结合树结构判定 |

### `putVal` 写入与扩容高低位拆分

写入流程如下：

```mermaid
flowchart TD
    S["计算 hash 和桶下标"] --> E{"桶里已有该键？"}
    E -->|"是"| OV["替换旧值并返回"]
    E -->|"否"| B{"桶结构"}
    B -->|"空桶"| NEW["写入新节点"]
    B -->|"红黑树"| TP["插入红黑树"]
    B -->|"链表"| LP["尾插新节点"]
    LP --> TH{"插入前已有至少 8 个节点？"}
    TH -->|"是"| MC{"数组长度至少 64？"}
    MC -->|"否"| RS["触发扩容"]
    MC -->|"是"| TF["链表转为红黑树"]
    NEW --> SZ["递增 size，检查扩容阈值"]
    TP --> SZ
    TH -->|"否"| SZ
    RS --> SZ
    TF --> SZ
```

JDK 8 对扩容逻辑做了两处调整：

1. **尾插法替代头插法**：JDK 7 扩容采用链表头插法，多线程并发扩容时可能形成环形链表导致 `get` 死循环；JDK 8 改为保持原顺序的尾插法，消除了死链风险（但并发写入仍会造成元素覆盖或丢失，`HashMap` 依然非线程安全）。
2. **高低位拆分免重算哈希**：当桶数组容量从 `oldCap` 翻倍到 `2 * oldCap` 时，掩码仅向左多覆盖一位（即 `oldCap` 对应的那个二进制位）。原桶 `j` 中的每个节点只有两种去向：
   - `(e.hash & oldCap) == 0`：留在原下标 `j`（`loHead` / `loTail` 链表）；
   - `(e.hash & oldCap) != 0`：移动到新下标 `j + oldCap`（`hiHead` / `hiTail` 链表）。
   整个迁移过程不需要重新调用 `hashCode()`，仅凭一次按位与即可将单桶拆成两份。

### 容量预估与键对象的不可变契约

JDK 19 起新增了静态工厂方法 `HashMap.newHashMap(int numMappings)`（以及 `HashSet.newHashSet`、`LinkedHashMap.newLinkedHashMap`），能够根据 `0.75` 的负载因子直接算出恰好容纳 `numMappings` 个条目而不触发扩容的初始容量，省去手写 `(int) Math.ceil(expected / 0.75)` 的换算。

自定义类型作为 `HashMap` 的键时，需要遵守以下约定：

1. **一致的 `equals` 与 `hashCode`**：若 `a.equals(b)` 为 `true`，则 `a.hashCode() == b.hashCode()` 必须成立（`record` 会自动生成一致的实现）。
2. **哈希字段保持不可变**：将键存入 `HashMap` 后再修改参与 `hashCode()` 计算的字段，后续查找会落到新桶中而找不到原条目，导致该条目既查不到也删不掉，形成滞留内存。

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

        // 组合查询与更新方法（JDK 8+）
        registry.computeIfAbsent(new TenantKey("eu-central", 303), k -> "audit-db-" + k.id());
        registry.merge(new TenantKey("cn-east", 101), "-primary", String::concat);

        System.out.println("cn-east : " + registry.get(new TenantKey("cn-east", 101)));
        System.out.println("eu      : " + registry.get(new TenantKey("eu-central", 303)));
        System.out.println("size    : " + registry.size());
    }
}
```

输出：

```text
cn-east : order-db-primary
eu      : audit-db-303
size    : 3
```

## `LinkedHashMap` 与 LRU 缓存

`LinkedHashMap` 继承自 `HashMap`，在其条目节点 `Entry<K, V>` 上额外维护 `before` 与 `after` 两个指针，将所有条目串联成一条双向链表。构造参数 `accessOrder` 决定链表的排序规则：

- **`accessOrder = false`（默认）**：按**插入顺序**维护链表，重复 `put` 覆盖已有键的值不会改变该条目在链表中的位置。
- **`accessOrder = true`**：按**访问顺序**维护链表。调用 `get`、`getOrDefault`、`put`、`replace`、`compute*` 等方法访问某条目时，该节点会被移至链表尾部，链表头部自然保持最久未被访问（Least Recently Used）的条目。

配合覆写钩子方法 `removeEldestEntry(Map.Entry<K, V> eldest)`（每次插入新节点后回调），即可用少量代码实现固定容量的单线程 LRU 缓存：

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

输出：

```text
init          : [A, B, C]
after get(A)  : [B, C, A]
after put(D)  : [C, A, D]
```

> 在访问顺序模式（`accessOrder = true`）下，`get()` 会调整双向链表并递增结构修改计数 `modCount`：多线程共享缓存时读操作也需要同步；遍历 `entrySet()` 时若再调用 `map.get(key)` 还会触发 `ConcurrentModificationException`，读取当前值应直接使用 `entry.getValue()`。另外，`containsKey()` 只判断键是否存在，不会把对应条目移到最近访问的位置。若业务还需要过期时间、权重淘汰或高并发读写，建议选用专门的缓存库。

## `TreeMap`、`TreeSet` 与排序契约

当业务除了键值查询外，还需要**按序遍历、前驱/后继邻近查找或区间视图**（如时间窗索引、一致性哈希环）时，可选用基于红黑树的 `TreeMap` 与 `TreeSet`（`TreeSet` 内部委托给一个键为元素、值为静态占位对象 `PRESENT` 的 `TreeMap`）。

### `Comparable` 与 `Comparator`

- **`Comparable<T>`（自然排序）**：由元素类自身实现 `compareTo(T other)`，定义该类型的默认顺序（如 `String` 的字典序、`Integer` 的数值序）。
- **`Comparator<T>`（外部比较器）**：与元素类解耦，按需组合多个排序维度。推荐使用 `Comparator.comparing(...).thenComparing(...)` 链式构造，避免用 `a - b` 比较整数（存在减法溢出风险，应改用 `Integer.compare(a, b)` 或 `Comparator.comparingInt`）。

`TreeMap` 和 `TreeSet` 判断两个键是否相等的唯一依据是 **`compareTo(k1, k2) == 0`**（或 `comparator.compare(k1, k2) == 0`），而**不会调用 `equals()`**。例如若只按长度比较字符串，`"cat"` 与 `"dog"` 会被 `TreeSet` 视作同一元素导致后者无法存入。定义排序规则时应尽量与 `equals` 保持一致，或在主排序键相同时附加二级决胜键（Tie-breaker）。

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

输出：

```text
ordered keys : [TaskKey[priority=1, code=T-05], TaskKey[priority=1, code=T-11], TaskKey[priority=2, code=T-20], TaskKey[priority=3, code=T-30]]
first entry  : TaskKey[priority=1, code=T-05]=health-check
priority 1   : [health-check, flush-wal]
```

## `ArrayDeque` 与栈、队列实现

`ArrayDeque` 底层采用**循环数组 `Object[] elements`** 配合头指针 `head` 和尾指针 `tail` 实现双端队列，通过取模回绕索引在数组首尾均摊 `O(1)` 完成入队和出队。在 JDK 21 中，其默认初始数组长度为 16；触发扩容时，当前容量小于 64 约按 2 倍增长（增加 `oldCapacity + 2`），大于等于 64 时按 1.5 倍增长（增加 `oldCapacity >> 1`）。

- **替代遗留 `Stack`**：`java.util.Stack` 继承自全方法同步的 `Vector`，既带来了单线程下的锁开销，又暴露了按索引随意修改的方法，破坏栈的封装语义。官方 Javadoc 建议使用 `Deque<E> stack = new ArrayDeque<>()` 配合 `push` / `pop` / `peek` 实现栈。
- **优于 `LinkedList` 做队列**：没有链表节点包装开销，连续数组带来更好的 CPU 缓存命中率。
- **禁止存入 `null`**：`poll()` 与 `peek()` 使用返回值 `null` 表示队列为空，因此写入 `null` 会直接抛出 `NullPointerException`。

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

输出：

```text
stack pop  : frame-3, peek=frame-2
queue poll : req-1, rest=[req-2, req-3]
```

## 不可变集合与 `SequencedCollection`

### 不可变工厂方法与只读视图的差异

JDK 9（JEP 269）引入了 `List.of`、`Set.of`、`Map.of`（最多 10 对键值）与 `Map.ofEntries`（任意数量），JDK 10 补充了 `List.copyOf`、`Set.copyOf` 与 `Map.copyOf`。它们在拒绝修改的同时，也在内存布局上做了紧凑优化（例如 1 到 2 个元素的 `List.of` 直接用字段保存，不分配内部数组）。它们与 `Arrays.asList`、`Collections.unmodifiableList` 在可写性、`null` 约束以及是否隔离底层源数据上存在明确区别：

| 创建方式 | 允许 `add`/`remove` | 允许 `set` 修改元素 | 允许 `null` 元素 | 底层源集合/数组变更时是否受影响 |
| :--- | :--- | :--- | :--- | :--- |
| `Arrays.asList(a, b)` | 否（抛 UOE） | 是 | 是 | 是（直接包装原数组，双向联动） |
| `Collections.unmodifiableList(src)` | 否（抛 UOE） | 否（抛 UOE） | 视 `src` 而定 | 是（只读视图，修改 `src` 会透传） |
| `List.of(a, b)` / `List.copyOf(src)` | 否（抛 UOE） | 否（抛 UOE） | 否（抛 NPE） | 否（真正独立不可变；若 `src` 已是不可变则直接复用不拷贝） |

`Set.of` 与 `Map.of` 遇到重复元素或重复键时会直接抛出 `IllegalArgumentException`。为了防止调用方意外依赖其遍历顺序，JVM 每次启动还会为它们的迭代偏移加入随机盐（Salt）。

### `SequencedCollection` 与首尾操作契约

在 JDK 21 之前，不同有序集合访问首尾元素的 API 并不统一：`List` 用 `get(0)` 与 `get(size() - 1)`，`Deque` 用 `getFirst()` / `getLast()`，`SortedSet` 用 `first()` / `last()`，`LinkedHashSet` 甚至没有直接取末尾元素的方法。

JDK 21（JEP 431）新增了三个有序集合接口以统一首尾操作：

- **`SequencedCollection<E>`**：统一提供 `getFirst()`、`getLast()`、`addFirst(E)`、`addLast(E)`、`removeFirst()`、`removeLast()` 与 `reversed()`；`List`、`Deque` 与 `SequencedSet` 均继承自该接口。
- **`SequencedSet<E>`**：`LinkedHashSet` 与 `SortedSet`/`TreeSet` 实现该接口；对 `LinkedHashSet` 调用 `addFirst`/`addLast` 传入已存在元素时，会将其移动到对应端。
- **`SequencedMap<K, V>`**：`LinkedHashMap` 与 `SortedMap`/`TreeMap` 实现该接口，提供 `firstEntry()`、`lastEntry()`、`pollFirstEntry()`、`pollLastEntry()`、`putFirst`、`putLast` 与 `reversed()`。

其中 `reversed()` 返回的是与原集合共享底层数据的**反向视图**（`O(1)` 构造，不拷贝元素），对反向视图的增删会直接反映到原集合上（不可变集合的 `reversed()` 则同样保持不可变）：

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

输出：

```text
first    : init
last     : cleanup
reversed : [cleanup, execute, validate, parse, init]
after rv : [init, parse, validate, execute]
map head : s0=5, tail : s2=20
map rev  : {s2=20, s1=10, s0=5}
```

## `fail-fast` 迭代器与遍历安全修改

`ArrayList`、`HashMap` 等非并发集合内部维护一个结构修改计数器 `protected transient int modCount`，每次增删元素或扩容都会递增。创建迭代器时，迭代器保存快照 `expectedModCount = modCount`；此后每次调用 `next()` 或 `remove()` 前都会校验两者是否相等，一旦发现外部修改了集合结构便立即抛出 `ConcurrentModificationException`，即 **fail-fast（快速失败）**机制。

`fail-fast` 依赖非 `volatile` 的 `modCount`，只用于尽早暴露单线程误用或并发修改 Bug，不能当作多线程正确性保障。即使在单线程中，若在增强 `for` 循环里直接调用 `list.remove(...)` 删掉 `ArrayList` 的倒数第二个元素，下一次 `hasNext()` 判断 `cursor == size` 返回 `false` 后会直接退出循环，既不抛异常又会跳过最后一个元素。

遍历过程中安全删除元素应选用以下做法：

1. **使用 `Collection.removeIf(Predicate)`**：JDK 8+ 推荐写法，对 `ArrayList` 内部采用位图一次原地压缩，时间复杂度 `O(n)`，避免每删一个元素就整体前移一次数组。
2. **显式调用 `Iterator.remove()`**：由迭代器自身执行删除并同步更新 `expectedModCount`。
3. **倒序按索引删除**：仅适用于支持随机访问的 `List`。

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

输出：

```text
caught   : ConcurrentModificationException
iterator : [ok, pending]
removeIf : [ok, pending]
```

## 习题

??? question "习题 1：定位 `HashMap` 可变键隐患与只读列表的语义差异"

    阅读以下代码片段并回答两个问题：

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
           - `map.get(k)` 返回 `null`：`k.id` 改为 `"B"` 后 `k.hashCode()` 随之改变，查询会落到 `"B"` 对应的桶，通常无法命中原节点（仅在极少数恰好碰撞到同一桶时，因节点键引用就是 `k` 自身才可能偶然命中）；
           - `map.get(new MutableKey("A"))` 返回 `null`：虽然定位到原来的桶，但桶中已有键对象的 `id` 已经变成 `"B"`，`equals` 返回 `false`；
           - `map.size()` 仍为 `1`：条目既查不到也无法按常规键删除，长期滞留在哈希表中。因此 `HashMap` 的键对象应保持不可变（或仅由不可变字段参与 `hashCode`/`equals`）。
        2. **场景 B**：
           - `view` 的内容变为 `[x, y, z]`，因为 `Collections.unmodifiableList` 只是套了一层禁止写入的包装视图，底层仍指向 `origin`；
           - `snapshot` 的内容保持 `[x, y]`，因为 `List.copyOf` 在源集合可变时会做一次防御性拷贝，生成独立的不可变列表。

??? question "习题 2：基于 `LinkedHashMap` 实现带命中统计的 LRU 缓存"

    编写一个 `StatsLruCache<K, V>` 类：

    1. 构造器接收最大容量 `capacity`（要求 `capacity > 0`），开启访问顺序模式并在超出容量时自动淘汰最久未访问的条目；
    2. 提供 `V lookup(K key)` 方法查询值并统计 `hits`（命中次数）与 `misses`（未命中次数），提供 `putValue(K key, V value)` 写入条目（拒绝 `null` 值）；
    3. 演示容量为 2 时依次写入 `k1`、`k2`，查询 `k1`、`k3`，再写入 `k3`，输出最终键顺序（从最旧到最新）、命中次数与未命中次数。

    ??? note "参考解答"

        通过组合而非直接暴露 `LinkedHashMap` 子类，可以把底层可变的 `Map` 方法隐藏起来，保证所有访问都经过统计入口：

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

        输出：

        ```text
        lookup k1 : v1
        lookup k3 : null
        keys      : [k1, k3]
        stats     : hits=1, misses=1
        ```

??? question "习题 3：利用 `TreeMap` 与 `SequencedMap` 实现有序排行榜与区间查询"

    用 `record Player(String name, int score)` 表示玩家成绩，构建一个排行榜程序：

    1. 使用 `TreeMap`（以 `NavigableMap` 承接）按 `score` **降序**排列，分数相同时按 `name` **升序**排列，值为玩家段位字符串；
    2. 取出排名最高与最低的条目（使用 `firstEntry()` / `lastEntry()`），并借助 `reversed()` 输出从低到高的完整排名；
    3. 使用 `subMap` 筛选出分数在 `[80, 95]` 闭区间内的所有玩家名称。

    ??? note "参考解答"

        在降序排列的 `TreeMap` 中，`subMap(fromKey, fromInclusive, toKey, toInclusive)` 的左边界 `fromKey` 对应分数的上限，右边界 `toKey` 对应分数的下限；二级键 `name` 分别取最小空串 `""` 与高位哨兵 `"\uffff"` 以包含同分边界上的全部玩家：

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

                // 降序排列下，fromKey 是上限边界 (95, "")，toKey 是下限边界 (80, "\uffff")
                var slice = board.subMap(
                    new Player("", 95), true,
                    new Player("\uffff", 80), true
                );
                System.out.println("80..95 : " + slice.keySet().stream().map(Player::name).toList());
            }
        }
        ```

        输出：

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
