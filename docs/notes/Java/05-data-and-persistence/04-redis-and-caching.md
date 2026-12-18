# Redis 与缓存架构

关系数据库擅长持久化与强一致事务，但在高并发读场景下受限于磁盘 I/O 与锁竞争。引入内存缓存能把热点读请求从毫秒级磁盘检索降到亚毫秒级内存访问，但缓存同时引入了副本一致性、失效冲击与分布式协调等工程难题。本文以 **JDK 21**、**Spring Boot 3.4.x**、**Redis 7.x**、**Lettuce 6.x**、**Redisson 3.x** 与 **Caffeine 3.x** 为基准，系统拆解 Java Redis 客户端架构、Cache-Aside 读写机制、穿透/击穿/雪崩防护、双写一致性权衡，以及多级缓存与分布式锁的真实边界。

## Java 客户端架构对比：Lettuce 与 Redisson

在 Spring Boot 3.x 中引入 `spring-boot-starter-data-redis` 时，默认底层驱动是 **Lettuce**（已取代早期基于阻塞 BIO 连接池的 Jedis）；而在需要分布式锁、限流器、布隆过滤器等高级并发原语时，工程中常同时或单独引入 **Redisson**。

### Lettuce 的多路复用连接模型与连接池边界

Lettuce 构建在 **Netty** 异步非阻塞 I/O 事件循环之上。由于 Redis 服务端主命令循环严格按顺序执行请求、且 RESP 协议支持在同一 TCP 连接上流水线发送命令，**单条 Lettuce 物理连接（`StatefulRedisConnection`）天生线程安全，可被应用内成百上千个业务线程并发共享**，大幅减少 TCP 握手与连接槽占用。

Lettuce 对同一条连接提供三种调用视图：

- `sync()`：阻塞等待命令结果，与 Spring `StringRedisTemplate` / `RedisTemplate` 无缝配合；在 JDK 21 虚拟线程下挂起等待响应时不会像传统 BIO 那样长期占用操作系统线程（虚拟线程调度机制见 [虚拟线程](../03-concurrency-and-jvm/04-virtual-threads.md)）；
- `async()`：返回 `RedisFuture<T>`（继承 `CompletionStage`），适合批量流水线并发聚合；
- `reactive()`：集成 Project Reactor，配合 Spring WebFlux 使用。

不过，单条共享连接并非万能。以下四类操作会改变连接级状态或长期阻塞通道，**必须配置独立连接或引入 `commons-pool2` 连接池**（Spring Boot 中设置 `spring.data.redis.lettuce.pool.enabled=true`）：

1. 阻塞式队列/流命令（`BLPOP`、`BRPOP`、`XREAD BLOCK`）；
2. Redis 事务（`MULTI` / `EXEC` / `WATCH`）；
3. 连接级状态切换（如显式 `SELECT db`、修改客户端名）；
4. Pub/Sub 订阅通道（进入订阅态的连接不能复用为普通命令通道）。

此外，绝不要在 Netty 的异步回调（`RedisFuture.thenApply`）里执行慢阻塞 I/O（如查数据库或调用 `sync()`），否则会堵死 Netty EventLoop 线程，拖垮整个客户端的全部命令收发。

### Redisson 的定位与客户端选型对照

Redisson 同样基于 Netty 异步网络层，但定位不是简单的命令封装，而是把 Redis 抽象为一套**分布式 Java 并发与数据结构库**（实现 `java.util.concurrent.locks.Lock`、`Semaphore`、`Map` 等接口），内置基于 Lua 脚本的原子锁、看门狗自动续期（Watchdog）、布隆过滤器 `RBloomFilter`、限流器 `RRateLimiter` 与本地近端缓存。

| 对比维度 | Lettuce（Spring Boot 默认） | Redisson | Jedis（传统客户端） |
| :--- | :--- | :--- | :--- |
| 底层 I/O 模型 | Netty 非阻塞 NIO | Netty 非阻塞 NIO | 传统阻塞 Socket（BIO） |
| 连接线程安全与并发 | 单物理连接多线程共享（阻塞/事务场景再配池） | 内部维护连接池与多路复用通道，异步管理 | 单连接非线程安全，必须依赖 `JedisPool` |
| API 抽象层级 | 贴近原生 Redis 命令，提供同步/异步/响应式三套接口 | 高度封装分布式并发原语与对象（`RLock`、`RBloomFilter` 等） | 贴近原生 Redis 命令，仅同步阻塞 |
| Spring 生态契合度 | 与 `spring-boot-starter-data-redis` 原生零配置集成 | 提供 `redisson-spring-boot-starter`，也可与 Lettuce 共存 | 需在 Starter 中排除 Lettuce 后手动切换 |
| 分布式锁 / 高级组件 | 无内置实现，需自行编写 `SET NX PX` 与 Lua 脚本 | 开箱提供可重入锁、看门狗续期、公平锁、读写锁与布隆过滤器 | 无内置实现 |
| 典型用法 | 常规键值缓存、计数、排行榜、Spring Data Redis 主力 | 分布式互斥锁、防重放、分布式限流与布隆过滤器 | 维护老项目或极简同步脚本 |

### Spring Boot 3.4 中的序列化与依赖配置

使用 `RedisTemplate<Object, Object>` 时，默认序列化器为 `JdkSerializationRedisSerializer`。它会写出二进制魔数前缀、体积臃肿、命令行无法排查且耦合 Java 类包名与 `serialVersionUID`，同时存在反序列化安全隐患。工程中应优先使用 `StringRedisTemplate`（配合 Jackson 显式序列化为 JSON 字符串，配置细节见 [Jackson 与参数校验](../04-engineering/04-json-and-validation.md)），或为自定义 `RedisTemplate` 配置 `StringRedisSerializer` + `GenericJackson2JsonRedisSerializer`（或定制 `Jackson2JsonRedisSerializer`）：

```xml title="pom.xml（Spring Data Redis + Caffeine + Redisson 依赖片段）"
<dependencies>
  <dependency>
    <groupId>org.springframework.boot</groupId>
    <artifactId>spring-boot-starter-data-redis</artifactId>
  </dependency>
  <dependency>
    <groupId>com.github.ben-manes.caffeine</groupId>
    <artifactId>caffeine</artifactId>
  </dependency>
  <!-- 仅在需要分布式锁、布隆过滤器等并发原语时按需引入 -->
  <dependency>
    <groupId>org.redisson</groupId>
    <artifactId>redisson-spring-boot-starter</artifactId>
    <version>3.43.0</version>
  </dependency>
</dependencies>
```

```yaml title="application.yml（Lettuce 超时与基础连接配置）"
spring:
  data:
    redis:
      host: 127.0.0.1
      port: 6379
      timeout: 500ms
      connect-timeout: 500ms
      lettuce:
        shutdown-timeout: 200ms
```

将命令超时设为明确的短值（如 `300ms`～`500ms`）非常关键：缓存的目标是加速，一旦 Redis 出现网络黑洞，无限制阻塞等待会让 Tomcat / 虚拟线程堆积，反过来拖垮整个应用服务。

## Cache-Aside 旁路缓存读写流程

在常见缓存架构模式中，业务应用几乎全部首选 **Cache-Aside（旁路缓存）**，因为它让应用程序直接掌控序列化格式、失效策略与数据库事务边界：

| 缓存模式 | 读写职责划分 | 工程适用性 |
| :--- | :--- | :--- |
| Cache-Aside（旁路缓存） | 应用自行协调缓存与数据库：读未命中时回源并回填，写库成功后删除缓存 | Java 微服务最常用，控制粒度清晰，不依赖特定缓存插件 |
| Read-Through / Write-Through | 应用只读写缓存层，由缓存提供者同步穿透加载或同步写回数据库 | 适合与单表结构强绑定的场景，但难以表达跨表事务与复杂聚合 DTO |
| Write-Behind（异步回写） | 写操作先落缓存并立即返回，由后台批量异步刷入数据库 | 极高写吞吐（如点赞计数、浏览量），但宕机有丢数据风险，不适合交易核心数据 |

Cache-Aside 的完整读路径与写路径如下：

```mermaid
flowchart LR
    subgraph ReadPath["读路径"]
        R1["读请求 key"] -->|"1. GET key"| R2["Redis 缓存"]
        R2 -->|"命中"| R3["直接返回结果"]
        R2 -->|"未命中"| R4["查询数据库"]
        R4 -->|"2. SET key val EX ttl"| R2
        R4 -->|"返回数据"| R3
    end

    subgraph WritePath["写路径"]
        W1["写请求"] -->|"1. 开启事务并更新"| W2["关系数据库"]
        W2 -->|"2. 事务提交后 DEL key"| W3["Redis 缓存"]
    end
```

实现 Cache-Aside 时必须守住三个基础工程规范：

1. **写入值与 TTL 必须原子执行**：使用 `SET key value EX 300`（`StringRedisTemplate.opsForValue().set(key, json, Duration.ofSeconds(300))`），绝不拆分成先 `SET` 再 `EXPIRE` 两条命令，防止两条命令之间进程退出留下永不过期的僵尸键。
2. **区分“键不存在”与“Redis 故障超时”**：键不存在时 `get()` 返回 `null`，正常回源数据库；但遇到 `RedisCommandTimeoutException` 或连接拒绝时，**不能直接无限制降级穿透数据库**，应记录告警指标并经由本地限流器或熔断器控制回源流量，防止缓存故障演变成数据库宕机。
3. **规范键命名并防范 BigKey 与 HotKey**：键名采用冒号分层（如 `catalog:book:detail:7`），便于按前缀做容量分析；单个 String 值建议控制在 `10 KiB` 以内，Hash / List / Set 元素数控制在 `5000` 以内，避免读取或删除大键阻塞 Redis 单线程主循环（大键清理使用非阻塞 `UNLINK` 替代 `DEL`）。

## 缓存穿透、击穿与雪崩应对

高并发下回源流量突然压垮数据库，通常归因于三类经典缓存失效异常：

| 异常类型 | 触发机理 | 流量特征 | 主流防护方案 | 引入的代价 |
| :--- | :--- | :--- | :--- | :--- |
| 缓存穿透（Penetration） | 请求持续查询数据库与缓存中均不存在的数据 | 大量随机或非法 ID（如负数、不存在的 UUID），缓存命中率为 0 | 缓存短期空标记 + 前置布隆过滤器 + 接口参数合法性拦截 | 空标记占内存且新增时需主动清理；布隆过滤器有可控误判且不支持直接删除 |
| 缓存击穿（Breakdown） | 单个极高并发的热点键在过期瞬间失效 | 突发流量集中在单一热键，瞬时并发全打到数据库同一行 | 进程内 Singleflight / 分布式互斥锁（双重检查）或逻辑过期异步重建 | 互斥锁增加等待延迟；逻辑过期会短暂返回旧值 |
| 缓存雪崩（Avalanche） | 大批键同时过期，或 Redis 实例/集群整体不可用 | 短时间内大面积键集体未命中，数据库 QPS 全面飙升 | 基础 TTL 叠加随机抖动；Redis 高可用集群 + 本地缓存兜底 + 回源限流熔断 | 架构复杂度与内存成本上升 |

### 布隆过滤器的空间与误判特性

当攻击者用海量随机不存在的 ID 发起穿透攻击时，单纯“缓存空对象”会把 Redis 内存迅速塞满（即使空键只有 60 秒 TTL）。此时需要在查缓存之前架设**布隆过滤器（Bloom Filter）**。

布隆过滤器由一个长度为 $m$ 比特的位数组和 $k$ 个独立哈希函数组成：写入元素时把 $k$ 个哈希映射到的位置全部置 `1`；查询时只要任意一位为 `0`，该元素**100% 不存在**，直接拦截返回；若 $k$ 位全为 `1`，则元素“大概率存在”，存在可控的误判率（False Positive）$p$：

$$
m \approx -\frac{n \ln p}{(\ln 2)^2}, \qquad k \approx \frac{m}{n} \ln 2
$$

代入典型规模即可直观感受其空间效率：存放 $n = 100$ 万个有效 ID、允许 $1\%$（`0.01`）误判率时，每个元素仅需约 `9.58 bit`，总位图约 `1.14 MiB`（采用 `k = 7` 个哈希函数），即可拦下 99% 的恶意穿透请求。使用布隆过滤器需记住一条硬边界：**标准布隆过滤器不支持删除元素**（将某位清零会误伤共享该比特的其他元素），业务删除记录后需容忍少量漏过（由后续空值缓存兜底）并定期异步重建位图，或换用支持删除的 Cuckoo Filter。在分布式环境中，可直接借助 Redis Stack 的 `BF.ADD`/`BF.EXISTS` 模块或 Redisson `RBloomFilter`。

### 互斥锁 Singleflight、逻辑过期与随机 TTL 抖动

针对热点键击穿，有两条互补思路：

- **强一致取向（Singleflight + 互斥锁）**：单机内使用 `ConcurrentHashMap<String, CompletableFuture<V>>` 将同一时刻对同一热键的并发回源折叠成 1 次查询，其余线程等待同一个 `Future` 结果；跨多实例则在此基础上叠加分布式互斥锁，抢到锁后执行**双重检查（Double-Check）**再回源，避免排队线程重复查库。
- **低延迟取向（逻辑过期）**：对极核心热点键不设置物理过期时间（或设置很长的兜底 TTL），把 `expireAt` 写入 JSON 载荷中。读取线程发现 `now > expireAt` 时，不阻塞等待，立即返回当前旧数据，同时以非阻塞 `tryLock` 异步提交一个后台任务刷新缓存。这种方式消除了热点过期时的长尾延迟毛刺，代价是允许刷新窗口内读到短暂旧值。

下面这个纯 JDK 21 独立程序无需外部 Redis 进程，直接用标准库演示布隆过滤器拦截穿透、JDK 21 虚拟线程下的 Singleflight 击穿合并（16 个并发请求仅回源查库 1 次）以及随机 TTL 抖动防雪崩：

```java title="CacheGuardDemo.java"
import java.nio.charset.StandardCharsets;
import java.util.BitSet;
import java.util.Map;
import java.util.Random;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.zip.CRC32;

public class CacheGuardDemo {

    static final class SimpleBloomFilter {
        private final BitSet bits;
        private final int bitSize;
        private final int hashCount;

        SimpleBloomFilter(int bitSize, int hashCount) {
            this.bitSize = bitSize;
            this.hashCount = hashCount;
            this.bits = new BitSet(bitSize);
        }

        void add(String key) {
            int[] hashes = twoHashes(key);
            for (int i = 0; i < hashCount; i++) {
                int idx = Math.floorMod(hashes[0] + i * hashes[1], bitSize);
                bits.set(idx);
            }
        }

        boolean mightContain(String key) {
            int[] hashes = twoHashes(key);
            for (int i = 0; i < hashCount; i++) {
                int idx = Math.floorMod(hashes[0] + i * hashes[1], bitSize);
                if (!bits.get(idx)) {
                    return false;
                }
            }
            return true;
        }

        private int[] twoHashes(String key) {
            byte[] bytes = key.getBytes(StandardCharsets.UTF_8);
            CRC32 crc = new CRC32();
            crc.update(bytes);
            int h1 = (int) crc.getValue();
            int h2 = key.hashCode() * 31 + 17;
            return new int[]{h1, h2};
        }
    }

    record CacheEntry(String value, long ttlSeconds) {}

    static final class GuardedBookCache {
        private final SimpleBloomFilter bloom = new SimpleBloomFilter(1024, 5);
        private final Map<String, String> db = Map.of(
                "book:7", "Java 并发实践",
                "book:8", "数据库内核原理"
        );
        private final ConcurrentHashMap<String, CacheEntry> cache = new ConcurrentHashMap<>();
        private final ConcurrentHashMap<String, CompletableFuture<String>> inFlight = new ConcurrentHashMap<>();
        private final AtomicInteger dbQueries = new AtomicInteger();
        private final AtomicInteger bloomRejected = new AtomicInteger();
        // 生产环境应使用 ThreadLocalRandom.current()；此处固定种子便于复现错峰 TTL
        private final Random random = new Random(2026L);

        GuardedBookCache() {
            db.keySet().forEach(bloom::add);
        }

        String get(String key) {
            if (!bloom.mightContain(key)) {
                bloomRejected.incrementAndGet();
                return null;
            }
            CacheEntry hit = cache.get(key);
            if (hit != null) {
                return hit.value();
            }

            // Singleflight：同键并发未命中时只允许一个线程回源，其余线程复用同一个 Future
            CompletableFuture<String> created = new CompletableFuture<>();
            CompletableFuture<String> existing = inFlight.putIfAbsent(key, created);
            if (existing != null) {
                return existing.join();
            }

            try {
                // 双重检查：防止排队期间前一个加载者已写回缓存
                CacheEntry recheck = cache.get(key);
                if (recheck != null) {
                    created.complete(recheck.value());
                    return recheck.value();
                }
                String value = loadFromDb(key);
                long jitteredTtl = 300L + random.nextInt(61); // 基础 300s + [0, 60]s 随机抖动
                if (value != null) {
                    cache.put(key, new CacheEntry(value, jitteredTtl));
                }
                created.complete(value);
                return value;
            } catch (RuntimeException e) {
                created.completeExceptionally(e);
                throw e;
            } finally {
                inFlight.remove(key, created);
            }
        }

        private String loadFromDb(String key) {
            dbQueries.incrementAndGet();
            try {
                Thread.sleep(30); // 模拟数据库查询耗时
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
            return db.get(key);
        }

        long cachedTtl(String key) {
            CacheEntry entry = cache.get(key);
            return entry == null ? -1L : entry.ttlSeconds();
        }

        int dbQueryCount() { return dbQueries.get(); }
        int bloomRejectedCount() { return bloomRejected.get(); }
    }

    public static void main(String[] args) throws InterruptedException {
        var service = new GuardedBookCache();

        // 1. 穿透拦截：连续查询不存在的键
        for (int i = 100; i < 105; i++) {
            service.get("book:" + i);
        }

        // 2. 击穿防护：16 个虚拟线程同时请求刚失效的热点键 book:7
        int concurrency = 16;
        CountDownLatch ready = new CountDownLatch(concurrency);
        CountDownLatch start = new CountDownLatch(1);
        AtomicInteger matchedResponses = new AtomicInteger();

        try (var executor = Executors.newVirtualThreadPerTaskExecutor()) {
            for (int i = 0; i < concurrency; i++) {
                executor.submit(() -> {
                    ready.countDown();
                    try {
                        start.await();
                    } catch (InterruptedException e) {
                        Thread.currentThread().interrupt();
                        return;
                    }
                    if ("Java 并发实践".equals(service.get("book:7"))) {
                        matchedResponses.incrementAndGet();
                    }
                });
            }
            ready.await();
            start.countDown();
        }
        int loadsAfterBurst = service.dbQueryCount();

        // 3. 写入另一键，观察错峰 TTL
        service.get("book:8");

        System.out.println("布隆过滤器拦截次数 : " + service.bloomRejectedCount());
        System.out.println("16 并发命中成功数  : " + matchedResponses.get() + " / " + concurrency);
        System.out.println("book:7 实际查库数  : " + loadsAfterBurst);
        System.out.println("book:7 随机 TTL(s) : " + service.cachedTtl("book:7"));
        System.out.println("book:8 随机 TTL(s) : " + service.cachedTtl("book:8"));
    }
}
```

编译运行（JDK 21）：

```bash
javac CacheGuardDemo.java && java CacheGuardDemo
```

```text
布隆过滤器拦截次数 : 5
16 并发命中成功数  : 16 / 16
book:7 实际查库数  : 1
book:7 随机 TTL(s) : 349
book:8 随机 TTL(s) : 339
```

16 个并发虚拟线程在同一时刻涌向失效的热点键 `book:7`，只有首个插入 `inFlight` 占位 `CompletableFuture` 的线程访问了数据库，其余 15 个线程共享同一次查询结果，且 `book:7` 与 `book:8` 的 TTL 自动错开在不同秒级窗口。多实例集群部署时，单机 Singleflight 能把每个节点的回源并发压到至多 1 次，通常已足以保护数据库；若节点数量达数十上百个，再在回源处叠加分布式互斥锁即可。

## 数据库与缓存双写一致性权衡

只要同一份数据同时存在数据库和 Redis 两处副本，且不在同一个分布式事务协议下提交，就不存在零代价的绝对强一致。工程中需要理解不同顺序的竞态窗口，再根据业务容忍度选择合适的补偿机制。

### 为什么优先“删缓存”而非“更新缓存”

写库时直接把新值 `SET` 进 Redis 存在两个缺陷：

1. **并发写乱序覆盖**：写请求 A 先改库为 `v1`，写请求 B 后改库为 `v2` 并先刷缓存为 `v2`，随后网络延迟的 A 才把 `v1` 写进缓存，导致数据库是 `v2` 而缓存长期停留在 `v1`。
2. **无效写入浪费**：对写多读少或由多表聚合拼接而成的缓存 DTO，每次单字段修改都同步重算并序列化写缓存，但可能直到过期都无人读取；删除键属于惰性失效，下次有人真正读取时才按需重建。

### 先更新数据库、再删除缓存，还是先删缓存、再更新数据库

- **先删缓存、再更新数据库（不推荐）**：删完缓存后、数据库尚未更新或提交之前，任何并发读请求都会立即未命中并从数据库读回旧值重新填进缓存，概率极高。所谓“延迟双删”（写完后 sleep 几百毫秒再删一次）本质上依赖猜测读耗时，既拉长接口延迟又无法在 GC 停顿或慢查询下提供确定性保证。
- **先更新数据库、再删除缓存（推荐默认方案）**：仅在极端交错下可能产生旧值回填——读请求 A 缓存未命中并查出旧值，在回填 Redis 前发生长时间暂停，期间写请求 B 完成更新数据库并删除了缓存，之后 A 恢复执行把旧值写进 Redis。由于数据库读操作通常比写操作快得多，这个时间窗口极窄，且缓存 TTL 会最终收口。

### 事务提交前删缓存的隐蔽陷阱与异步补偿

即使采用了“先更新 DB、再删缓存”，若把 `redis.delete(key)` 直接写在 `@Transactional` 方法体末尾，**删除动作仍发生在数据库 `COMMIT` 之前**（事务生命周期见 [数据访问与事务管理](../spring-boot/04-data-access-and-tx.md)）：

| 时刻 | 写事务 B（`@Transactional`） | 并发读请求 A（`READ COMMITTED`） |
| :--- | :--- | :--- |
| 1 | `UPDATE book SET title = '修订版' WHERE id = 7`（未提交） | |
| 2 | 在方法内提前调用 `redis.del("book:7")` | |
| 3 | | 缓存未命中，读库拿到已提交的旧值 `'初稿'`，写回 Redis |
| 4 | 事务 B 执行 `COMMIT` | |

最终 Redis 里再次被填回旧值。正确做法是将删除缓存绑定到事务的 **`AFTER_COMMIT`** 回调阶段（例如通过 Spring 事件机制发布 `BookUpdatedEvent`，在 `@TransactionalEventListener(phase = TransactionPhase.AFTER_COMMIT)` 中执行删键）。

如果还必须防范“`COMMIT` 成功但 Redis 网络抖动导致删键失败”：

- **应用层可靠重试（Outbox 模式）**：在同一个数据库事务里向本地事件表写入一条待失效记录，后台轮询或消息队列消费并幂等执行 `DEL`，直到成功；
- **订阅数据库 Binlog（如 Canal / Debezium）**：由独立的变更数据捕获（CDC）进程监听 MySQL Binlog / PostgreSQL WAL，异步消费并删除对应 Redis 键，彻底把缓存维护从业务写事务中解耦。

> 如果某项业务要求“用户改完立刻刷新必须绝对看到最新值”（例如支付状态、权限吊销），不要强行用复杂缓存同步去模拟强一致，直接将该读路径绕过缓存查主库，或仅对写作者本人设置短暂的“读主库”粘性标记。

## Caffeine 与 Redis 多级缓存

当单个热点键 QPS 达到每秒数万甚至十万级时，即使 Redis 单操作只需 `0.3ms`，网络带宽、序列化 CPU 与单分片 QPS 上限也会成为瓶颈。此时在 JVM 进程内叠加一层 **Caffeine** 作为 L1 本地缓存，与 Redis（L2 分布式缓存）组成多级缓存架构：

```mermaid
flowchart LR
    A["业务请求"] -->|"1. 查 L1 本地缓存"| B["Caffeine JVM 堆内"]
    B -->|"命中 (纳秒级)"| C["返回结果"]
    B -->|"未命中"| D["2. 查 L2 Redis 缓存"]
    D -->|"命中 (毫秒级)"| E["回填 L1 (短 TTL)"]
    E --> C
    D -->|"未命中"| F["3. 回源数据库"]
    F -->|"回填 L2 + L1"| C
    W["节点写库提交"] -->|"删 L2 并广播失效"| P["Redis Pub/Sub"]
    P -.->|"通知所有实例 invalidate(key)"| B
```

### Caffeine 的淘汰算法与配置红线

Caffeine 基于 **W-TinyLFU（Window TinyLFU）** 淘汰策略：新写入条目先进入极小的 Window 队列过滤突发扫描流量，再借助 4-bit Count-Min Sketch 频率草图与主分段 LRU 竞争晋升，在同等内存下命中率显著高于传统 LRU，且并发读写通过无锁缓冲队列批处理元数据，避免传统 `Collections.synchronizedMap(new LinkedHashMap<>(...))` 的全局锁竞争。

在 JVM 堆内使用 Caffeine 必须明确配置两道红线，否则缓存会随流量增长直接撑爆老年代堆内存并触发频繁 Full GC（内存与 GC 影响见 [GC 与 JVM 调优](../03-concurrency-and-jvm/06-gc-and-jvm-tuning.md)）：

1. **必须设置 `maximumSize` 或 `maximumWeight`**：严格限制 L1 最大条目数或估算字节权重；
2. **必须设置较短的 `expireAfterWrite`**：作为多节点失效通知丢失时的最终一致性兜底（如 10～60 秒）。

下面展示结合 Caffeine L1 与 `StringRedisTemplate` L2 的典型两级缓存服务结构：

```java title="TwoLevelBookCache.java"
package demo.cache;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.github.benmanes.caffeine.cache.Cache;
import com.github.benmanes.caffeine.cache.Caffeine;
import java.time.Duration;
import java.util.Optional;
import java.util.concurrent.ThreadLocalRandom;
import org.springframework.data.redis.core.StringRedisTemplate;

public class TwoLevelBookCache {
    private static final String NULL_SENTINEL = "__NULL__";
    private static final String INVALIDATE_CHANNEL = "cache:invalidate:book";

    private final Cache<Long, Optional<BookDto>> l1Cache;
    private final StringRedisTemplate redis;
    private final ObjectMapper objectMapper;
    private final BookLoader dbLoader;

    public interface BookLoader {
        Optional<BookDto> loadById(Long id);
    }

    public record BookDto(Long id, String title, int copies) {}

    public TwoLevelBookCache(StringRedisTemplate redis, ObjectMapper objectMapper, BookLoader dbLoader) {
        this.redis = redis;
        this.objectMapper = objectMapper;
        this.dbLoader = dbLoader;
        this.l1Cache = Caffeine.newBuilder()
                .maximumSize(10_000)
                .expireAfterWrite(Duration.ofSeconds(30))
                .recordStats()
                .build();
    }

    public Optional<BookDto> getBook(Long id) {
        // 1. 先读 L1 Caffeine；未命中时原子触发 loadFromL2OrDb（同键内置并发合并）
        return l1Cache.get(id, this::loadFromL2OrDb);
    }

    private Optional<BookDto> loadFromL2OrDb(Long id) {
        String key = redisKey(id);
        String cached = redis.opsForValue().get(key);
        if (NULL_SENTINEL.equals(cached)) {
            return Optional.empty();
        }
        if (cached != null) {
            return Optional.of(deserialize(cached));
        }

        Optional<BookDto> loaded = dbLoader.loadById(id);
        if (loaded.isEmpty()) {
            // 空标记短 TTL 防止反复穿透
            redis.opsForValue().set(key, NULL_SENTINEL, Duration.ofSeconds(60));
            return Optional.empty();
        }
        long ttl = 300L + ThreadLocalRandom.current().nextLong(61L);
        redis.opsForValue().set(key, serialize(loaded.get()), Duration.ofSeconds(ttl));
        return loaded;
    }

    // 事务提交后调用：删除 L2、清理本机 L1 并广播给集群其他实例
    public void evictAfterCommit(Long id) {
        redis.delete(redisKey(id));
        l1Cache.invalidate(id);
        redis.convertAndSend(INVALIDATE_CHANNEL, String.valueOf(id));
    }

    // Redis Pub/Sub 监听器收到消息后调用，清理当前节点 L1 副本
    public void onInvalidateMessage(String bookIdText) {
        l1Cache.invalidate(Long.valueOf(bookIdText));
    }

    private String redisKey(Long id) {
        return "catalog:book:detail:" + id;
    }

    private String serialize(BookDto dto) {
        try {
            return objectMapper.writeValueAsString(dto);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("序列化缓存对象失败", e);
        }
    }

    private BookDto deserialize(String json) {
        try {
            return objectMapper.readValue(json, BookDto.class);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("反序列化缓存对象失败", e);
        }
    }
}
```

多节点 L1 一致性需要权衡：Redis Pub/Sub 是“发后即忘”的轻量广播，节点网络闪断或重启期间会错过消息，因此绝不能去掉 L1 的短 `expireAfterWrite` 兜底；若需要可靠投递失效事件，可改用 Redis Streams 或 Kafka/RocketMQ 广播消费组。另外，`Caffeine.get(key, loader)` 内部已自带按 key 粒度的同步加载合并，相当于天然附带了进程内 Singleflight 能力。

## Redis 分布式锁的实现原理与安全边界

单机 JVM 内的 `ReentrantLock` 无法协调多个微服务实例（见 [JUC 锁与并发集合](../03-concurrency-and-jvm/02-juc-locks-and-collections.md)）。借助 Redis 实现分布式互斥锁时，必须同时满足**原子加锁、持有者校验释放与租约续期**三个条件。

### 原子加锁与 Lua 脚本安全解锁

最简化的原生 Redis 分布式锁由两条原子操作组成：

1. **加锁**：执行单条命令 `SET lock:order:9001 <uuid-token> NX PX 30000`。
   - `NX` 保证键不存在时才写入（互斥）；
   - `PX 30000` 设置 30 秒租约自动过期，防止持有者进程崩溃造成永久死锁；
   - 值必须为本次加锁生成的唯一随机令牌（如 UUID + 线程标识），绝不能写入固定常量 `"1"`。
2. **解锁**：释放锁时不能在客户端拆成 `if (token.equals(redis.get(k))) redis.del(k)` 两步——如果在 `get` 比对成功之后、发出 `del` 之前客户端发生 GC STW 停顿，此时锁刚好超时过期并被节点 B 获取，醒来后的节点 A 执行 `del` 就会**误删节点 B 的锁**。必须使用 Redis 服务端单线程原子执行的 Lua 脚本：

```lua title="unlock.lua（原子校验持有者并释放锁）"
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("DEL", KEYS[1])
else
    return 0
end
```

### Redisson `RLock` 与 Watchdog 自动续期机制

手动维护重入计数与续期定时器很容易出错。Redisson 的 `RLock` 将锁结构存为 Redis Hash（键为锁名，field 为 `clientUUID:threadId`，value 为重入次数），所有加锁、重入、续期与释放均以 Lua 脚本原子执行：

```java title="OrderLockService.java（Redisson RLock 规范用法）"
import java.util.concurrent.TimeUnit;
import org.redisson.api.RLock;
import org.redisson.api.RedissonClient;

public class OrderLockService {
    private final RedissonClient redisson;

    public OrderLockService(RedissonClient redisson) {
        this.redisson = redisson;
    }

    public void runWithExclusiveLock(String orderNo, Runnable task) throws InterruptedException {
        RLock lock = redisson.getLock("lock:order:" + orderNo);
        // leaseTime 传 -1（或不传 leaseTime）才会启用 Watchdog 自动续期
        boolean acquired = lock.tryLock(2, -1, TimeUnit.SECONDS);
        if (!acquired) {
            throw new IllegalStateException("获取分布式锁超时: " + orderNo);
        }
        try {
            task.run();
        } finally {
            // 仅当当前线程仍持有该锁时释放，避免业务超时后抛 IllegalMonitorStateException
            if (lock.isHeldByCurrentThread()) {
                lock.unlock();
            }
        }
    }
}
```

使用 Redisson Watchdog 时有一个极高频的误区：**只有在不显式指定 `leaseTime`（或传 `-1`）时，Watchdog 才会激活**（默认租约 `lockWatchdogTimeout = 30s`，每隔 `10s` 通过 Netty 时间轮检查锁仍被当前线程持有则重置过期时间为 30s）。一旦调用了 `lock.tryLock(2, 10, TimeUnit.SECONDS)` 传入正数 `leaseTime`，Watchdog 将不会启动，10 秒后无论业务是否执行完毕锁都会强制过期释放。

### 分布式锁的真实一致性边界

即便完美实现了 Lua 解锁与 Watchdog 续期，基于 Redis 的分布式锁在分布式系统层面依然有两道物理边界：

1. **主从异步复制丢锁**：Redis 主从复制默认异步。客户端 A 在主节点加锁成功，主节点还没把这条写命令同步给从节点就发生宕机；哨兵或集群将从节点提升为新主后，新主上没有这把锁，客户端 B 随即成功加锁，出现两个节点同时进入临界区。
2. **进程长停顿（GC STW / 网络分区）突破租约**：即使引入多节点多数派加锁算法（Redlock），也仍依赖各节点本地时钟速率单调性，在极端长 STW 暂停期间锁依然可能过期，节点 A 恢复后仍会带着过期认知继续向数据库发写请求。

因此，工程上必须清晰区分分布式锁的两类用途：

- **效率优化（Efficiency）**：防止缓存击穿重复回源、避免定时任务多实例重复触发、减少上游接口重复计算。这类场景偶尔多执行一次只多耗费一点算力，Redis 分布式锁（如 Redisson `RLock`）性价比极高。
- **正确性保障（Correctness）**：扣减库存防超卖、资金入账防重复、幂等下单防双写。**绝不能仅靠 Redis 分布式锁兜底**，必须在存储层配合数据库唯一索引、条件更新（`WHERE copies >= ?`）、乐观锁版本号或单调递增的 **Fencing Token**（存储层拒绝比已见最大令牌更旧的写入请求）做最终防线（数据库锁与并发控制见 [事务隔离级别与锁机制](02-transactions-and-locking.md)）。

## 习题

??? question "习题 1：`@Transactional` 事务内删除缓存为何仍会产生脏数据？"

    某图书编辑服务按“先改库、再删缓存”编写了更新方法：

    ```java
    @Transactional
    public void renameBook(Long id, String newTitle) {
        bookRepository.updateTitle(id, newTitle);
        redisTemplate.delete("catalog:book:detail:" + id);
    }
    ```

    测试发现在高并发读取期间，即使执行成功，Redis 里偶尔还是会长时间残留旧书名。请逐步还原触发该现象的并发时序，并给出两种工程改进方案。

    ??? note "参考解答"

        1. **并发时序还原**：
           - 时刻 1：写事务 B 执行 `UPDATE` 将标题改为 `newTitle`，但此时整个 `@Transactional` 方法尚未返回，数据库事务**未提交**；
           - 时刻 2：写事务 B 在事务提交前就调用 `redisTemplate.delete(...)` 清空了缓存；
           - 时刻 3：并发读请求 A 发现缓存未命中，立即查询数据库。在 `READ COMMITTED` 或 `REPEATABLE READ` 隔离级别下，A 读到的是未受事务 B 影响的**旧书名**，并顺手将其以 300 秒 TTL 写回 Redis；
           - 时刻 4：写事务 B 正常提交 `COMMIT`，此时数据库已是 `newTitle`，但 Redis 里刚被 A 填回了旧书名。
        2. **两种改进方案**：
           - **方案 A（绑定 `AFTER_COMMIT` 回调）**：不在事务体内直接删缓存，而是通过 `ApplicationEventPublisher` 发布领域事件，在 `@TransactionalEventListener(phase = TransactionPhase.AFTER_COMMIT)` 监听器中执行 `redisTemplate.delete(...)`，确保删缓存一定发生在数据库提交之后，并对删除失败记录告警或异步重试。
           - **方案 B（事务发件箱 / CDC Binlog 异步删缓存）**：在同事务内写入 Outbox 失效消息表（或订阅 MySQL Binlog / PostgreSQL WAL），由独立消费者异步幂等删除 Redis 键，既确保提交后才失效，又把 Redis 抖动与重试从写事务主路径彻底解耦。

??? question "习题 2：高并发商品详情页的缓存异常诊断与方案选型"

    某大促活动期间，商品详情服务出现以下三种不同监控现象，请分别指出对应哪一类缓存异常，并给出针对性治理方案：

    1. 凌晨 00:00:00 整点，10 万个预先批量导入缓存的活动商品同时过期，数据库 CPU 瞬间飙升至 100%。
    2. 某款限量秒杀商品（QPS 5 万）的缓存键在 00:15:00 过期，一秒内数据库针对同一条主键的查询暴增至数千次。
    3. 攻击者使用脚本按每秒 2 万次请求随机扫描 `skuId = -9999999` 到 `-1` 的商品详情，Redis 命中率跌至不足 5%，数据库频繁执行全空查询。

    ??? note "参考解答"

        1. **现象 1：缓存雪崩（集中过期型）**。
           - **治理**：预热和日常回填写入缓存时，在基础 TTL 上叠加随机抖动（例如 `3600 + random(0, 600)` 秒），把过期时间打散在 10 分钟窗口内；核心接口补充 L1 本地缓存兜底与数据库回源限流保护。
        2. **现象 2：缓存击穿（单一热点键失效）**。
           - **治理**：对秒杀爆款这类极热点只读详情采用**逻辑过期**（Redis 物理永不过期或超长兜底 TTL，载荷内嵌 `expireAt`，到期时直接返回旧值并异步抢占互斥锁刷新）；或者采用**进程内 Singleflight + 分布式互斥锁（双重检查）**将并发回源合并为极少数查询，同时在应用内叠加 Caffeine L1 本地缓存分担单键热点压力。
        3. **现象 3：缓存穿透（查询不存在的键）**。
           - **治理**：首先在接口/网关校验层直接拦截明显非法参数（如 `skuId <= 0`，直接返回 400/404）；其次对合法格式但可能不存在的 ID，前置**布隆过滤器**（如 Redis Stack `BF.EXISTS` 或 Redisson `RBloomFilter`）拦截 99% 以上无效请求；对漏过布隆过滤器的少量不存在键，写入较短 TTL（如 30～60 秒）的空标记对象，并在商品新建上架后及时更新布隆过滤器与删除空标记。

??? question "习题 3：Redisson 分布式锁的 Watchdog 失效与安全边界分析"

    某库存扣减服务编写了如下加锁代码：

    ```java
    RLock lock = redissonClient.getLock("lock:sku:" + skuId);
    if (lock.tryLock(1, 5, TimeUnit.SECONDS)) {
        try {
            deductStockInDb(skuId, count); // 偶发慢 SQL 耗时 8 秒
        } finally {
            lock.unlock();
        }
    }
    ```

    当 `deductStockInDb` 偶发耗时 8 秒时，这段代码会产生哪三个具体问题？如果仅把 `tryLock(1, 5, ...)` 改成 `tryLock(1, -1, ...)` 并修正 `finally` 释放逻辑，能否保证高并发下库存绝对不超卖？

    ??? note "参考解答"

        1. **耗时 8 秒时暴露的三个问题**：
           - **Watchdog 未生效导致锁提前释放**：`tryLock` 显式传入了正数 `leaseTime = 5`，Redisson 不会启动看门狗自动续期。5 秒后锁在 Redis 中自动过期，另一个请求立刻拿到同一把锁并并发进入临界区，互斥保护失效。
           - **无条件 `unlock()` 抛出异常**：8 秒后当前线程结束业务，进入 `finally` 直接调用 `lock.unlock()`；由于锁已过期（或已被其他线程持有），Redisson 会抛出 `IllegalMonitorStateException` 覆盖或干扰原有执行结果。
           - **业务超时与无兜底条件更新叠加超卖风险**：两个线程并发执行 `deductStockInDb` 时，若数据库里只是简单的“先查再设新值”而没有原子条件约束，就会出现库存超卖。
        2. **改成 `leaseTime = -1` 后能否绝对防超卖**：
           - **不能保证绝对不超卖**。将 `leaseTime` 改为 `-1` 并在 `finally` 中判断 `if (lock.isHeldByCurrentThread()) lock.unlock()`，确实修复了正常长耗时任务下的提前过期和误解锁问题；但 Redis 主从异步复制切换仍可能丢锁，进程遭遇超过 30 秒的极端 GC STW 或网络分区时 Watchdog 同样无法续期。
           - **最终防线**：库存扣减属于**正确性保障**场景，必须在数据库层采用带条件的原子更新（`UPDATE sku SET stock = stock - ? WHERE id = ? AND stock >= ?`）或版本号乐观锁/唯一幂等流水表兜底，Redis 分布式锁只作为前置排队降压手段。

## 参考资料

- [Redis Documentation · Commands (`SET`, `DEL`, `UNLINK`)](https://redis.io/docs/latest/commands/set/)
- [Lettuce Reference Guide](https://redis.github.io/lettuce/user-guide/connecting-redis/)
- [Redisson Documentation · Distributed Locks and Synchronizers](https://redisson.org/docs/data-and-services/locks-and-synchronizers/)
- [Spring Data Redis Reference Documentation](https://docs.spring.io/spring-data/redis/reference/)
- [Caffeine GitHub Wiki · Eviction & Design](https://github.com/ben-manes/caffeine/wiki/Efficiency)
