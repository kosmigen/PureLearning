# Redis 与缓存架构

编辑把《Java 初稿》改成了《Java 修订版》。后台刷新后已经能看到新书名，读者打开详情页，标题却还是旧的。两边查的都是 7 号书，区别在于详情页先读了一次 Redis。

这类读法叫 [Cache-Aside](https://learn.microsoft.com/en-us/azure/architecture/patterns/cache-aside)。应用负责在缓存没有命中时查询数据源，并把结果写回缓存。数据源后来发生变化，Redis 并不会自动知道。

## 把旧标题留在缓存里

用一个 `HashMap` 代替书目表，Redis 里只存 7 号书的标题。程序在改名之后故意读一次旧缓存，再删除键，观察第三次读取走哪条路径。

在专用的本地 Redis 实例上运行。示例使用 Redis 7.4.7 和 Lettuce 6.6.0。已有独立测试实例时，设置 `DEMO_REDIS_URI` 指向它即可。若装有 Docker，可以在当前终端临时启动一个容器，让 Docker 分配本机端口。

```bash
container=$(docker run --rm -d -p 127.0.0.1::6379 redis:7.4.7)
export DEMO_REDIS_URI="redis://$(docker port "$container" 6379/tcp)"
```

??? example "展开项目配置 · pom.xml"

    ```xml title="pom.xml"
    <project xmlns="http://maven.apache.org/POM/4.0.0">
      <modelVersion>4.0.0</modelVersion>
      <groupId>cn.kosmigen</groupId>
      <artifactId>title-cache</artifactId>
      <version>1.0.0</version>
      <properties>
        <maven.compiler.release>21</maven.compiler.release>
        <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
      </properties>
      <dependencies>
        <dependency>
          <groupId>io.lettuce</groupId>
          <artifactId>lettuce-core</artifactId>
          <version>6.6.0.RELEASE</version>
        </dependency>
        <dependency>
          <groupId>org.slf4j</groupId>
          <artifactId>slf4j-simple</artifactId>
          <version>2.0.18</version>
          <scope>runtime</scope>
        </dependency>
      </dependencies>
      <build>
        <plugins>
          <plugin>
            <groupId>org.apache.maven.plugins</groupId>
            <artifactId>maven-compiler-plugin</artifactId>
            <version>3.14.1</version>
          </plugin>
          <plugin>
            <groupId>org.codehaus.mojo</groupId>
            <artifactId>exec-maven-plugin</artifactId>
            <version>3.5.0</version>
            <configuration><mainClass>demo.Main</mainClass></configuration>
          </plugin>
        </plugins>
      </build>
    </project>
    ```

```java title="src/main/java/demo/Main.java"
package demo;

import io.lettuce.core.RedisClient;
import io.lettuce.core.api.sync.RedisCommands;
import java.util.HashMap;
import java.util.Map;
import java.util.UUID;

public class Main {
    static String title(RedisCommands<String, String> redis,
                        Map<Long, String> books, String key) {
        String cached = redis.get(key);
        if (cached != null) return "缓存 " + cached;

        String value = books.get(7L);
        if (value == null) return "未收录";
        redis.setex(key, 60, value);
        return "回源 " + value;
    }

    public static void main(String[] args) {
        String uri = System.getenv("DEMO_REDIS_URI");
        if (uri == null) throw new IllegalArgumentException("请指定本地实验实例");
        var client = RedisClient.create(uri);
        var books = new HashMap<Long, String>();
        books.put(7L, "Java 初稿");
        String key = "demo:" + UUID.randomUUID() + ":book:7:title";
        try (var connection = client.connect()) {
            var redis = connection.sync();
            try {
                System.out.println(title(redis, books, key));
                books.put(7L, "Java 修订版");
                System.out.println(title(redis, books, key));
                redis.del(key);
                System.out.println(title(redis, books, key));
            } finally {
                redis.del(key);
            }
        } finally {
            client.shutdown();
        }
    }
}
```

```bash
mvn -q compile exec:java
```

**输出**（三次读取在 60 秒内完成）

```text
回源 Java 初稿
缓存 Java 初稿
回源 Java 修订版
```

第二次调用在 `redis.get(key)` 命中后直接返回，连 `books.get` 都没执行。第三次读取之前删除了键，程序才重新去书目表里找。每次运行用新的键名，结束时只清理本次创建的键。若前面启动了临时容器，在同一终端执行 `docker stop "$container"` 即可收尾。

## 改名时为什么通常先提交再删缓存

如果先删缓存，再提交书名变更，另一次请求可能恰好在中间读到旧书名，顺手又把它填回 Redis。写事务提交后，这份旧值仍会留在缓存里。

先提交再删键可以缩小这个时间窗口，仍然有一种顺序值得在测试中单独安排。

| 时刻 | 读请求 A | 改名请求 B |
| --- | --- | --- |
| 1 | 缓存未命中，查到初稿，尚未写缓存 | |
| 2 | | 提交新书名，删缓存 |
| 3 | 把先前读到的初稿写入缓存 | |

如果业务容许短时间显示旧标题，过期时间可以限制这次回填的影响。若改名后必须立即读到新值，改名者的下一次查询可以直读主库，或按明确的版本规则决定是否接受某次回填。删除失败还需要重试，重要变更可在数据库事务里一并写下待处理的失效事件。

## 三种不同的回源高峰

| 观察到的现象 | 先查什么 | 可尝试的处理 |
| --- | --- | --- |
| 请求反复查询不存在的编号 | 空结果有没有缓存 | 缓存短期空标记，新建书目时失效 |
| 一本热门书的键刚过期，大批请求同时查询它 | 同一个键有没有多个加载者 | 合并同键加载，获得加载权后再读一次缓存 |
| 一批书在同一秒过期 | 批量预热是否用了相同的到期时间 | 在允许的范围内分散过期时间，限制并发回源 |

这三种现象通常分别叫缓存穿透、击穿和雪崩。若整台 Redis 不可用，分散过期时间帮不上忙，应用还得为回源设置超时和容量上限。

## 注意事项

`setex` 在一次命令中写入值和有效期。用 `SET key value EX 60` 也能表达这个操作。分成先写入、再设置过期时间两条命令，进程若在中间退出，就可能留下长期不过期的键。

示例只演示命中和失效，所以连接失败时直接报错。真实服务应当区分“键不存在”和“缓存服务超时”。把所有超时都当成普通未命中，会在 Redis 出故障时把全部请求转交数据库。

## 习题

??? question "习题 1　删除哪一次写入"

    注释掉第三次查询前的 `del`，其他代码保持原样。第三行会是什么？

    ??? note "参考解答"

        键未过期时仍然是“缓存 Java 初稿”。最后 `finally` 里的删除发生在打印之后。

??? question "习题 2　空值也要过期"

    书目不存在时若缓存一个空标记，后来新建了这本书，为什么还可能查不到？

    ??? note "参考解答"

        读取命中空标记后不会回源。应在创建事务提交后删除对应键，并给空标记设置较短有效期。

??? question "习题 3　两个实例一起加载"

    如果两个应用实例各用一把本地锁合并请求，同一时刻最多还有几个加载者？

    ??? note "参考解答"

        每个实例对同一键最多一个，两个实例仍可能同时回源。需要跨实例协调时要另外处理持有者标识、超时和过期后的旧写入。

## 参考资料

- [Microsoft · Cache-Aside 模式](https://learn.microsoft.com/en-us/azure/architecture/patterns/cache-aside)
- [Redis · Lettuce Java 客户端](https://redis.io/docs/latest/develop/clients/lettuce/)
- [Redis · SET 与 EX 选项](https://redis.io/docs/latest/commands/set/)
- [Redis · EXPIRE](https://redis.io/docs/latest/commands/expire/)
- [Docker · 端口映射与容器生命周期](https://docs.docker.com/reference/cli/docker/container/run/)
