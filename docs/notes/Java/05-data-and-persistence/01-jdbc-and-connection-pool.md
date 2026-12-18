# JDBC 与 HikariCP 连接池

Java 生态中的所有关系型数据库访问框架（Spring JDBC、MyBatis、Hibernate/JPA）底层都建立在 JDBC 规范之上，而线上高并发场景中真正决定吞吐上限与稳定性的往往是连接池配置与资源生命周期管理。本文以 **JDK 21 LTS（`java.sql` / JDBC 4.3）**、**HikariCP 6.x** 与 **Spring Boot 3.4.x** 为基准，梳理 `DriverManager` 与 SPI 加载机制、`PreparedStatement` 预编译与批处理、`ResultSet` 类型映射与 `try-with-resources` 释放规则，以及 HikariCP 底层实现、核心参数调优与连接泄漏排查。

## JDBC 架构、`DriverManager` 与 SPI 自动加载

JDBC（Java Database Connectivity）由 JDK 标准模块 `java.sql` 定义了一组面向接口的数据库访问协议，而具体网络协议编解码由各数据库厂商提供的驱动程序（如 MySQL Connector/J、PostgreSQL JDBC Driver、H2）在运行期实现。业务层与持久层框架面向接口编程，更换数据库厂商时不必重写连接获取与结果遍历逻辑。

```mermaid
flowchart LR
    APP["业务代码 / 持久层框架"] -->|"getConnection()"| DS["DataSource (HikariCP)"]
    DS -->|"创建物理连接"| DM["DriverManager / Driver"]
    DM -->|"ServiceLoader (TCCL)"| DRV["厂商 JDBC 驱动 (MySQL / PostgreSQL)"]
    DRV -->|"TCP 协议报文"| DB["关系型数据库服务端"]
```

### `DriverManager` 的 SPI 加载与类加载器协作

JDBC 4.0 之后不再需要手动编写 `Class.forName("com.mysql.cj.jdbc.Driver")`。当应用首次调用 `DriverManager.getConnection(url, user, password)` 时，静态初始化流程通过 `java.util.ServiceLoader.load(Driver.class)` 扫描类路径下所有 JAR 包内的 `META-INF/services/java.sql.Driver` 文件，读取实现类全限定名并完成类初始化；驱动类在自身的 `static` 代码块中向 `DriverManager.registerDriver(...)` 注册实例。

这里涉及 JVM 双亲委派模型的一次典型反向委派：`DriverManager` 位于 JDK 核心模块，由启动类加载器（Bootstrap ClassLoader）加载，而第三方驱动 JAR 位于应用类路径，归应用类加载器（AppClassLoader）管理。启动类加载器无法直接可见应用类路径中的驱动类，因此 `ServiceLoader` 借助当前线程的**线程上下文类加载器（Thread Context ClassLoader，TCCL）**完成驱动类加载与实例化（底层加载器层级见 [JVM 内存结构与类加载](../03-concurrency-and-jvm/05-jvm-memory-and-classloading.md)）。

### `DriverManager` 与 `DataSource` 对比

`DriverManager` 只适合脚本、单测或极简演示，生产服务统一通过 `javax.sql.DataSource` 获取连接：

| 对比维度 | `DriverManager` | `javax.sql.DataSource`（以 HikariCP 为代表） |
| :--- | :--- | :--- |
| 连接生命周期 | 每次 `getConnection()` 新建一条物理 TCP 连接，`close()` 直接销毁 | 维护已建立的物理连接池，`getConnection()` 借出、`close()` 归还 |
| 建连开销 | 反复触发 TCP 握手、TLS 协商与数据库鉴权（毫秒至数十毫秒级） | 稳态路径微秒级借出，消除频繁建连对应用与数据库 CPU 的消耗 |
| 配置与解耦 | 调用方需直接传入 URL、用户名、密码 | 连接参数集中托管在容器或配置中心，业务代码只依赖 `DataSource` 接口 |
| 事务与监控 | 无原生连接状态监控与超时排队治理 | 支持 JMX / Micrometer 指标暴露、泄漏栈追踪与 Spring 声明式事务集成 |

`SQLException` 携带三项关键诊断信息：`getSQLState()`（5 位 ANSI SQL 标准状态码，如 `23505` / `23000` 表示唯一约束冲突、`40001` 表示死锁或序列化失败）、`getErrorCode()`（数据库厂商私有错误码，如 MySQL 死锁为 `1213`、锁等待超时为 `1205`）以及链式异常 `getNextException()`。排查数据库异常时，应记录完整 `SQLState` 与 `errorCode`，而非只截取异常消息文本。

## `PreparedStatement` 预编译、防注入与批量写入

### 词法分离与防 SQL 注入

使用 `Statement` 直接拼接用户输入时，外部字符串会参与 SQL 语法解析。例如输入 `' OR '1'='1` 拼入 `WHERE username = '` + input + `'`，会改写整条查询的抽象语法树（AST），使条件恒为真。

`PreparedStatement` 将 SQL 模板结构与参数值分离：语句模板先被解析为固定结构，占位符 `?` 绑定的参数始终只作为标量数据值处理，不会改变原 SQL 的词法与语法结构。

在协议层，`PreparedStatement` 分为**客户端预编译**与**服务端预编译**：

- **客户端预编译**：MySQL Connector/J 默认关闭服务端预编译（`useServerPrepStmts=false`），驱动在客户端对参数做严格类型转义与安全替换后再以文本协议发送，已经能防止 SQL 注入。
- **服务端预编译**：在 MySQL JDBC URL 中显式开启 `useServerPrepStmts=true&cachePrepStmts=true&prepStmtCacheSize=250&prepStmtCacheSqlLimit=2048` 后，驱动会使用二进制协议 `COM_STMT_PREPARE` / `COM_STMT_EXECUTE` 并按连接缓存语句句柄，减少数据库重复解析开销，同时以更紧凑的二进制格式传输数值与时间字段。PostgreSQL JDBC 驱动默认 `prepareThreshold=5`，同一模板执行 5 次后自动升级为服务端命名预编译语句。

### 占位符的语法边界与安全动态 SQL

占位符 `?` **只能出现在标量值的位置**，不能用于表名、列名、排序方向（`ASC`/`DESC`）或变长 `IN (...)` 列表。把 `ORDER BY ?` 绑定字符串 `"views"` 时，数据库会将其按常量字符串排序而非按 `views` 列排序。需要动态排序或动态 `IN` 列表时，必须由应用层通过白名单映射列名并按元素个数生成对应数量的 `?`。

以下纯 JDK 21 程序演示了排序白名单校验与动态 `IN` 占位符的安全拼接：

```java title="SqlSafeBuilderDemo.java"
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

public class SqlSafeBuilderDemo {
    private static final Map<String, String> SORT_COLUMNS = Map.of(
        "popular", "views",
        "recent", "published_at",
        "title", "title"
    );

    record BuiltQuery(String sql, List<Object> params) {}

    static BuiltQuery buildArticleQuery(List<String> categories, String sortKey, boolean asc, int limit) {
        if (categories == null || categories.isEmpty()) {
            throw new IllegalArgumentException("分类列表不能为空");
        }
        if (categories.size() > 100) {
            throw new IllegalArgumentException("单次 IN 查询参数不能超过 100 个");
        }
        String orderColumn = SORT_COLUMNS.get(sortKey);
        if (orderColumn == null) {
            throw new IllegalArgumentException("非法的排序字段: " + sortKey);
        }
        String direction = asc ? "ASC" : "DESC";
        String placeholders = categories.stream()
            .map(ignored -> "?")
            .collect(Collectors.joining(", "));

        String sql = "SELECT id, title, views FROM article WHERE category IN ("
            + placeholders + ") ORDER BY " + orderColumn + " " + direction + " LIMIT ?";

        var params = new java.util.ArrayList<Object>(categories);
        params.add(Math.clamp(limit, 1, 200));
        return new BuiltQuery(sql, List.copyOf(params));
    }

    public static void main(String[] args) {
        BuiltQuery q = buildArticleQuery(List.of("java", "database"), "popular", false, 20);
        System.out.println("SQL   : " + q.sql());
        System.out.println("Params: " + q.params());

        try {
            buildArticleQuery(List.of("java"), "views; DROP TABLE article --", true, 10);
        } catch (IllegalArgumentException e) {
            System.out.println("拦截注入: " + e.getMessage());
        }
    }
}
```

**输出**

```text
SQL   : SELECT id, title, views FROM article WHERE category IN (?, ?) ORDER BY views DESC LIMIT ?
Params: [java, database, 20]
拦截注入: 非法的排序字段: views; DROP TABLE article --
```

### 批量写入 `addBatch()` 与驱动重写优化

在循环中逐条执行 `executeUpdate()` 时，如果保持默认的 `autoCommit = true`，每条语句都要经历一次完整的网络往返（RTT）与一次事务日志刷盘。向数据库写入数千至数万条记录时，应组合以下三项措施：

1. **关闭自动提交并分块提交**：将 `conn.setAutoCommit(false)` 后，每累积 `500`～`1000` 条调用一次 `executeBatch()` 与 `clearBatch()`，并在批次结束时 `commit()`。避免将十万行全部堆进单一批次撑爆客户端内存或触碰 MySQL `max_allowed_packet` 上限。
2. **开启驱动级批量重写参数**：MySQL Connector/J 默认调用 `executeBatch()` 仍按单条 `INSERT` 发送，开启 **`rewriteBatchedStatements=true`** 后，驱动会自动把批量插入合并重写为 `INSERT INTO t(a, b) VALUES (?, ?), (?, ?), ...`，吞吐通常可提升一个数量级。PostgreSQL 驱动对应参数为 `reWriteBatchedInserts=true`。
3. **正确解读返回数组**：`executeBatch()` 返回 `int[]`，各元素可能为影响行数（`>= 0`）、`Statement.SUCCESS_NO_INFO`（`-2`，开启批量重写时常见，表示执行成功但未返回逐行计数）或 `Statement.EXECUTE_FAILED`（`-3`）。单条影响行数可能超过 `Integer.MAX_VALUE` 时改用 `executeLargeBatch()`。

```java title="ArticleBatchWriter.java（需 JDBC 驱动与 DataSource）"
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.SQLException;
import java.util.List;
import javax.sql.DataSource;

public class ArticleBatchWriter {
    public record ArticleRow(String path, String title, long views) {}

    private static final int BATCH_SIZE = 500;
    private static final String INSERT_SQL =
        "INSERT INTO article (path, title, views) VALUES (?, ?, ?)";

    public void insertAll(DataSource dataSource, List<ArticleRow> rows) throws SQLException {
        try (Connection conn = dataSource.getConnection()) {
            boolean originalAutoCommit = conn.getAutoCommit();
            conn.setAutoCommit(false);
            try (PreparedStatement ps = conn.prepareStatement(INSERT_SQL)) {
                int buffered = 0;
                for (ArticleRow row : rows) {
                    ps.setString(1, row.path());
                    ps.setString(2, row.title());
                    ps.setLong(3, row.views());
                    ps.addBatch();
                    if (++buffered == BATCH_SIZE) {
                        ps.executeBatch();
                        ps.clearBatch();
                        buffered = 0;
                    }
                }
                if (buffered > 0) {
                    ps.executeBatch();
                }
                conn.commit();
            } catch (SQLException ex) {
                conn.rollback();
                throw ex;
            } finally {
                conn.setAutoCommit(originalAutoCommit);
            }
        }
    }
}
```

> 若批量写入失败并进入 `catch` 分支，务必在 `finally` 中恢复 `autoCommit` 标志，或依赖连接池代理的归还重置机制，防止后续借用该连接的查询意外停留在手动提交模式。

## `ResultSet` 类型映射、流式读取与资源释放

### 游标行为、空值陷阱与现代时间类型

`ResultSet` 内部维护指向当前行的游标，刚返回时位于**第一行之前**，必须先调用 `next()` 推进游标。`next()` 返回 `false` 表示结果集为空或已读完，这一语义用于区分“记录不存在”与“记录存在但字段值为 0”。

读取可能为 SQL `NULL` 的数值列时，JDBC 基本类型方法存在隐蔽陷阱：调用 `rs.getLong("views")` 或 `rs.getInt("age")` 遇到 `NULL` 时会返回 `0`，`rs.getBoolean(...)` 会返回 `false`。排查或保留空值语义有两种安全写法：

- 紧接在 `getLong(...)` 后立即调用 `rs.wasNull()` 判断刚才读取的列是否为 SQL `NULL`；
- 直接使用 JDBC 4.2+ 推荐的泛型读取方法 `rs.getObject("views", Long.class)`，列为 `NULL` 时直接返回 `null`。

常见 SQL 类型与 Java 21 类型的推荐映射如下：

| SQL 类型 | 推荐 Java 类型 | JDBC 读取方法 | 应避免的做法与原因 |
| :--- | :--- | :--- | :--- |
| `BIGINT` / `INT`（可空） | `Long` / `Integer` | `rs.getObject("col", Long.class)` | 直接 `getLong` 无法区分 `NULL` 与 `0` |
| `DECIMAL` / `NUMERIC` | `BigDecimal` | `rs.getBigDecimal("amount")` | `getDouble` 产生二进制浮点舍入误差 |
| `DATE` / `TIME` | `LocalDate` / `LocalTime` | `rs.getObject("d", LocalDate.class)` | 遗留 `java.sql.Date` 可变且混杂时区 |
| `TIMESTAMP`（无时区） | `LocalDateTime` | `rs.getObject("ts", LocalDateTime.class)` | `java.sql.Timestamp` 隐式依赖 JVM 默认时区 |
| `TIMESTAMPTZ`（带时区） | `OffsetDateTime` / `Instant` | `rs.getObject("ts", OffsetDateTime.class)` | 字符串截取会丢弃偏移量信息（见 [日期时间](../02-core-libraries/05-datetime-and-regex.md)） |
| `VARCHAR` / `TEXT` | `String` | `rs.getString("title")` | 按列序号 `getString(1)` 读列，调整 `SELECT` 列顺序易悄悄错位 |

### 大结果集防 OOM：分页与流式游标

在 MySQL Connector/J 中，普通 `executeQuery()` 默认会把服务端返回的**全部结果行一次性读入 JVM 堆内存**，导出数十万行数据时极易触发 `OutOfMemoryError`。遇到大数据量扫描时，优先按主键游标分页（`WHERE id > ? ORDER BY id LIMIT 1000`）；若确实需要单条语句逐行流式消费，需针对数据库显式启用流式模式：

- **MySQL**：创建 `TYPE_FORWARD_ONLY`、`CONCUR_READ_ONLY` 的语句，并设置 `ps.setFetchSize(Integer.MIN_VALUE)`（流式逐行读取，读完前该连接不能执行其他语句），或在 JDBC URL 中配置 `useCursorFetch=true` 配合正数 `fetchSize`（如 `1000`）使用服务端临时游标。
- **PostgreSQL**：必须先设置 `conn.setAutoCommit(false)`，再设置正数 `ps.setFetchSize(1000)`，驱动才会分批从服务端拉取行。

### `try-with-resources` 逆序关闭与异常抑制

`Connection`、`PreparedStatement` 和 `ResultSet` 均实现 `AutoCloseable`。按 `Connection` → `PreparedStatement` → `ResultSet` 的顺序在 `try (...)` 中声明后，无论代码块正常 `return` 还是中途抛出异常，编译器都会按**相反顺序**依次关闭 `ResultSet`、`PreparedStatement` 和 `Connection`（完整语法规则见 [异常与断言](../01-language-basics/06-exceptions-and-assertions.md)）。

如果查询主体抛出异常，随后自动关闭资源时再次抛出异常，`try-with-resources` 会把原异常保留为主异常，把关闭阶段的新异常通过 `addSuppressed()` 挂载到主异常上，不会像传统 `finally` 手工关闭那样掩盖真正的失败原因。以下纯 JDK 21 示例直观演示了这一关闭顺序与异常抑制机制：

```java title="JdbcResourceLifecycleDemo.java"
import java.sql.SQLException;

public class JdbcResourceLifecycleDemo {
    static class PooledConn implements AutoCloseable {
        @Override
        public void close() {
            System.out.println("3. 归还 Connection 到连接池（不关闭底层 TCP）");
        }
    }

    static class PreparedStmt implements AutoCloseable {
        @Override
        public void close() {
            System.out.println("2. 关闭 PreparedStatement 游标句柄");
        }
    }

    static class FaultyResultSet implements AutoCloseable {
        void readRow() throws SQLException {
            throw new SQLException("读取数据超时", "HYT00", 1205);
        }

        @Override
        public void close() throws SQLException {
            System.out.println("1. 尝试关闭 ResultSet（网络已断开）");
            throw new SQLException("关闭结果集时连接已重置", "08S01", 0);
        }
    }

    public static void main(String[] args) {
        try (var conn = new PooledConn();
             var stmt = new PreparedStmt();
             var rs = new FaultyResultSet()) {
            rs.readRow();
        } catch (SQLException primary) {
            System.out.println("主异常: " + primary.getMessage() + " [SQLState=" + primary.getSQLState() + "]");
            for (Throwable sup : primary.getSuppressed()) {
                System.out.println("被抑制异常: " + sup.getMessage());
            }
        }
    }
}
```

**输出**

```text
1. 尝试关闭 ResultSet（网络已断开）
2. 关闭 PreparedStatement 游标句柄
3. 归还 Connection 到连接池（不关闭底层 TCP）
主异常: 读取数据超时 [SQLState=HYT00]
被抑制异常: 关闭结果集时连接已重置
```

## 连接池工作原理与 HikariCP 底层设计

### 连接借出、探活、归还与退役闭环

连接池维护一组预热的物理数据库连接，通过拦截代理对象的 `close()` 方法把“关闭连接”转化为“重置状态并归还池中”。完整的连接流转如下：

```mermaid
flowchart TD
    REQ["业务线程调用 getConnection()"] -->|"优先查 ThreadLocal 缓存"| BAG["ConcurrentBag 获取空闲连接"]
    BAG -->|"无空闲且未达上限"| CREATE["异步创建新物理连接"]
    BAG -->|"已达上限"| WAIT["handoffQueue 等待 (上限 connectionTimeout)"]
    WAIT -->|"超时无连接"| ERR["抛出 SQLTransientConnectionException"]
    BAG -->|"拿到空闲连接"| CHECK{"距上次使用 > 500ms?"}
    CHECK -->|"否，直接跳过探活"| PROXY["返回 HikariProxyConnection"]
    CHECK -->|"是，执行 isValid() 探活"| VALID{"连接有效?"}
    VALID -->|"是"| PROXY
    VALID -->|"否，驱逐死连接"| BAG
    CREATE --> PROXY
    PROXY -->|"业务结束调用 close()"| RESET["清理未关闭语句、回滚脏状态并归还"]
    RESET -->|"寿命超过 maxLifetime?"| RETIRE["后台关闭物理连接并补充新连接"]
    RESET -->|"未超期"| BAG
```

### HikariCP 高性能的四项底层实现

Spring Boot 自 2.x 以来将 HikariCP 作为默认连接池（Spring Boot 3.4 默认集成 HikariCP 6.x），其在极小代码体量下保持低延迟的关键在于四项数据结构与字节码优化：

1. **无锁并发容器 `ConcurrentBag`**：连接条目用 `PoolEntry` 包装，通过原子 CAS 切换状态（`NOT_IN_USE`、`IN_USE`、`REMOVED`、`RESERVED`）。借连接时按三级路径查找：
   - 先查当前线程的 `ThreadLocal<List<Object>>`（`threadList`），优先复用本线程刚归还的连接，完全无全局锁竞争；
   - 若未命中，扫描全局 `CopyOnWriteArrayList`（`sharedList`）中处于空闲状态的条目；
   - 若全忙，则在 `SynchronousQueue`（`handoffQueue`）上限时等待，一旦其他线程归还连接便直接“交接”给等待线程，避免重新扫描与惊群效应。
2. **定制 `FastList` 追踪 `Statement`**：每次在连接上创建 `PreparedStatement` 都需要挂到集合里以便 `close()` 时清理。HikariCP 用 `FastList` 替代 JDK `ArrayList`，省去 `get(index)` 冗余边界检查，并将 `remove(Object)` 改为从数组尾部反向扫描——因为绝大多数代码遵循后打开先关闭（LIFO）顺序，末尾命中时间复杂度为 `O(1)`。
3. **Javassist 字节码轻量代理**：HikariCP 在构建期用 Javassist 直接生成 `HikariProxyConnection`、`HikariProxyPreparedStatement` 等代理类，减少运行期反射调用与中间包装对象分配。代理对象用位掩码 `dirtyBits` 记录当前借出期间是否改动过 `autoCommit`、`readOnly`、`transactionIsolation` 或 `networkTimeout`，归还时仅重置发生过变化的属性，跳过不必要的网络往返。
4. **高频复用免探活窗口**：传统连接池开启 `testOnBorrow` 会让每次借连接都多发一次 `SELECT 1`。HikariCP 使用 JDBC 4 原生 `Connection.isValid(validationTimeout)` 探活，且内置 `500ms` 旁路窗口（`aliveBypassWindowMs`）：距离上次使用不足 `500ms` 的活跃连接直接跳过探活，兼顾高吞吐与死链识别。

## HikariCP 核心参数调优、容量估算与泄漏检测

### 独立 Maven 依赖与生产配置模板

在非 Spring Boot 项目中使用 HikariCP 时，引入连接池、目标数据库驱动与 SLF4J 实现即可（若使用 Spring Boot 3.4，`spring-boot-starter-jdbc` 已自动传递对应版本）：

```xml title="pom.xml（依赖片段，与 Spring Boot 3.4 生态对齐）"
<dependencies>
  <dependency>
    <groupId>com.zaxxer</groupId>
    <artifactId>HikariCP</artifactId>
    <version>6.2.1</version>
  </dependency>
  <dependency>
    <groupId>com.mysql</groupId>
    <artifactId>mysql-connector-j</artifactId>
    <version>9.1.0</version>
    <scope>runtime</scope>
  </dependency>
  <dependency>
    <groupId>org.slf4j</groupId>
    <artifactId>slf4j-api</artifactId>
    <version>2.0.16</version>
  </dependency>
</dependencies>
```

以下是面向 MySQL 8.x 的生产级 `HikariDataSource` 编程式配置与等价的 Spring Boot 3.4 YAML 配置（按实际库容量调整上限）：

```java title="DataSourceFactory.java（编程式配置）"
import com.zaxxer.hikari.HikariConfig;
import com.zaxxer.hikari.HikariDataSource;

public final class DataSourceFactory {
    private DataSourceFactory() {}

    public static HikariDataSource createMysqlPool(String jdbcUrl, String user, String password) {
        HikariConfig config = new HikariConfig();
        config.setPoolName("order-service-pool");
        config.setJdbcUrl(jdbcUrl);
        config.setUsername(user);
        config.setPassword(password);

        // 连接数：官方推荐固定池大小（minimumIdle 与 maximumPoolSize 一致）
        config.setMaximumPoolSize(20);
        config.setMinimumIdle(20);

        // 超时与生命周期（毫秒）
        config.setConnectionTimeout(3_000);       // 借连接最多等 3s，快速失败防雪崩
        config.setValidationTimeout(2_000);       // 探活超时必须小于 connectionTimeout
        config.setKeepaliveTime(300_000);         // 空闲连接每 5 分钟保活，防止中间防火墙静默掐断
        config.setMaxLifetime(1_500_000);         // 25 分钟强制退役，须小于 MySQL wait_timeout
        config.setLeakDetectionThreshold(10_000); // 借出超过 10s 未还打印借出点调用栈 WARN

        // MySQL 驱动级性能与网络超时参数
        config.addDataSourceProperty("connectTimeout", "3000");
        config.addDataSourceProperty("socketTimeout", "15000");
        config.addDataSourceProperty("cachePrepStmts", "true");
        config.addDataSourceProperty("prepStmtCacheSize", "250");
        config.addDataSourceProperty("prepStmtCacheSqlLimit", "2048");
        config.addDataSourceProperty("useServerPrepStmts", "true");
        config.addDataSourceProperty("rewriteBatchedStatements", "true");

        return new HikariDataSource(config);
    }
}
```

```yaml title="application.yml（Spring Boot 3.4 对应配置）"
spring:
  datasource:
    url: jdbc:mysql://db.internal:3306/orders?connectTimeout=3000&socketTimeout=15000&rewriteBatchedStatements=true
    username: ${DB_USER}
    password: ${DB_PASSWORD}
    hikari:
      pool-name: order-service-pool
      maximum-pool-size: 20
      minimum-idle: 20
      connection-timeout: 3000
      validation-timeout: 2000
      keepalive-time: 300000
      max-lifetime: 1500000
      leak-detection-threshold: 10000
```

### 核心参数详解与取值边界

| 参数 | 默认值 | 作用机制 | 生产调优与常见误区 |
| :--- | :--- | :--- | :--- |
| `maximumPoolSize` | `10` | 池内空闲与借出连接总上限 | 并非越大越好；需结合数据库 CPU 核数、单次 SQL 耗时及总实例数计算 |
| `minimumIdle` | 同 `maximumPoolSize` | 保持的最小空闲连接数 | HikariCP 建议维持默认（固定池），避免突发流量时临时建连拉高毛刺 |
| `connectionTimeout` | `30000` ms | 池满时调用线程等待借出连接的最长时间 | 30s 过长易拖垮 Web 线程池，线上接口通常收紧至 `2000`～`5000` ms |
| `maxLifetime` | `1800000` ms（30 min） | 物理连接在池中的最长寿命（内置随机抖动防同时过期） | **必须比数据库 `wait_timeout` 及云 LB/NAT 空闲超时至少短 30～60 秒**；正在使用中的连接归还后才退役 |
| `keepaliveTime` | `0`（关闭） | 后台定期校验空闲连接的间隔（启用时至少 `30000` ms） | 建议设为 `maxLifetime` 的 1/5～1/3（如 5 min），防止云厂商防火墙悄悄断开长空闲连接 |
| `idleTimeout` | `600000` ms（10 min） | 多余空闲连接的回收等待时间 | 仅当 `minimumIdle < maximumPoolSize` 时生效；固定池模式下会被忽略 |
| `validationTimeout` | `5000` ms | `isValid()` 探活超时时间 | 必须严格小于 `connectionTimeout`，建议 `1000`～`2500` ms |
| `leakDetectionThreshold` | `0`（关闭） | 单次借出未归还的告警阈值（最小 `2000` ms） | 建议设为正常最慢查询/事务的 2～3 倍；仅打印 `WARN` 堆栈，**不会强行回收或中断连接** |

### 容量估算：硬件并发公式与利特尔法则

线上常见误区是“应用开了 200 个工作线程，就把 `maximumPoolSize` 设成 200”。数据库服务器 CPU 核数有限，超过最佳并发度后，大量活跃连接只会加剧锁争用、CPU 上下文切换与磁盘 I/O 队列排队，吞吐反而下降。评估连接池大小可从两个维度交叉验证：

1. **数据库硬件并发上限**：HikariCP 与 PostgreSQL 社区给出的经验起点是 `connections = (core_count * 2) + effective_spindle_count`。对于现代 NVMe SSD 数据库（16 核），整个数据库集群能同时高效推进的活跃查询通常只在几十条量级。
2. **应用吞吐与利特尔法则（Little's Law）**：在稳态下，平均并发占用连接数满足 `L = λ × W`，其中 `λ` 为每秒数据库操作次数（QPS），`W` 为单次借出到归还的平均持有时间（秒）。例如单实例每秒执行 200 次查询，每次持连接 15 ms，平均并发连接仅需 `200 × 0.015 = 3` 条，池子配 `10`～`20` 即可从容吸收抖动。如果把一次耗时 300 ms 的外部 HTTP 调用塞进了事务代码块，`W` 瞬间放大到 315 ms，所需并发连接数飙升至 `63` 条，即使 SQL 本身耗时未变，连接池也会立刻排满超时。
3. **多实例与滚动发布总预算约束**：必须核算所有服务实例之和：

```text
单实例 maximumPoolSize × (常规实例数 + 滚动发布峰值新增实例数) + 定时任务/运维预留 < 数据库 max_connections
```

如果数据库分配给某微服务的上限是 200 条连接，服务常态部署 8 个实例且滚动发布时最多并发 10 个实例，单实例 `maximumPoolSize` 上限应不超过 `18`，留出 20 条余量给管理与监控连接。

### 四类超时边界与连接泄漏排查

`connectionTimeout` 只管“借到连接之前的等待”，管不到已经开始执行的慢 SQL。生产系统必须分层配置四类超时：

| 超时层级 | 配置位置 | 防护目标 |
| :--- | :--- | :--- |
| 借连接超时 | HikariCP `connectionTimeout` | 防止池耗尽时请求线程无限排队 |
| TCP 建连超时 | JDBC URL `connectTimeout` | 防止数据库宕机或安全组丢包时建连挂死 |
| 网络读写超时 | JDBC URL `socketTimeout` | 防止半开 TCP 连接或数据库僵死导致线程永久阻塞在 `socketRead0` |
| SQL 执行超时 | `Statement.setQueryTimeout(sec)` / DB `max_execution_time` | 限制单条失控慢查询持续占用数据库 CPU 与行锁 |

开启 `leakDetectionThreshold` 后，一旦某段代码借出连接超过阈值仍未调用 `close()`，日志会出现类似记录：

```text
WARN com.zaxxer.hikari.pool.ProxyLeakTask - Connection leak detection triggered for com.mysql.cj.jdbc.ConnectionImpl@5f2050f6 on thread http-nio-8080-exec-12, stack trace follows
java.lang.Exception: Apparent connection leak detected
    at com.zaxxer.hikari.HikariDataSource.getConnection(HikariDataSource.java:100)
    at cn.kosmigen.order.OrderRepository.findPending(OrderRepository.java:42)
```

该堆栈指向的是**借出连接的代码行**，而非后续使用位置。排查时沿着该调用点检查是否漏写 `try-with-resources`、是否在事务内嵌套了外部网络 I/O，或是否发生了慢 SQL 阻塞。在生产可观测体系中，应持续采集 HikariCP 暴露给 Micrometer 的核心指标：`hikaricp_connections_active`（借出数）、`hikaricp_connections_pending`（排队等待数）、`hikaricp_connections_timeout_total`（超时次数）与 `hikaricp_connections_acquire_seconds`（借出耗时分位数），一旦 `pending > 0` 持续上升即提前告警（指标接入方式见 [打包部署与可观测性](../04-engineering/05-packaging-and-observability.md)）。

## 虚拟线程配合与常见工程陷阱

在 JDK 21 中启用虚拟线程（参见 [虚拟线程与结构化并发](../03-concurrency-and-jvm/04-virtual-threads.md)）后，单台 JVM 可以轻松承载数万个并发请求，但后端数据库的物理连接承载能力并未因此放大。使用虚拟线程访问数据库时有两条边界：

- **不要为了迎合虚拟线程数量去盲目调大 `maximumPoolSize`**：HikariCP 的连接池此时天然扮演“数据库连接信号量”的角色，把数万个虚拟线程节流到数据库能承受的几十条并发连接上，避免压垮数据库。
- **升级驱动避免载体线程固定（Pinning）**：老版本 JDBC 驱动内部大量使用 `synchronized` 保护网络 I/O，JDK 21 下会固定载体平台线程降低并发度；MySQL Connector/J 9.x 与 PostgreSQL JDBC 42.7+ 已将关键同步路径替换为 `ReentrantLock`，配合虚拟线程前应确认驱动版本。

日常编写 JDBC 与配置连接池时，还需留意以下高频问题：

1. **按请求创建 `HikariDataSource`**：`HikariDataSource` 应作为全局单例在应用启动时初始化、退出时关闭；若在方法内反复 `new HikariDataSource(config)`，不仅失去复用意义，还会迅速泄漏后台 Housekeeping 线程与数据库句柄。
2. **连接池死锁（Pool Starvation Deadlock）**：当单个线程先借出连接 A（例如开启外层事务），在尚未释放连接 A 时又在同一线程内向同一个连接池申请连接 B（例如 Spring `REQUIRES_NEW` 传播行为，详见 [数据访问与事务管理](../spring-boot/04-data-access-and-tx.md)），如果所有并发线程都持有 1 条连接并等待第 2 条，池就会陷入全员互等直至全部 `connectionTimeout`。避免方式是杜绝同一池内嵌套借连接，或为独立事务拆出单独连接池并保证池容量满足 `Tn × (Cm - 1) + 1`（`Tn` 为最大并发线程数，`Cm` 为单线程同时持有的最大连接数）。
3. **偶发 `Communications link failure` / `Broken pipe`**：绝大多数原因是 `maxLifetime` 大于数据库 `wait_timeout` 或云厂商 NAT 网关空闲断开时间，或者未配置 `keepaliveTime`。调短 `maxLifetime` 并启用 `keepaliveTime` 即可消除。
4. **遗漏事务边界导致连接长时间空闲占用**：关闭 `autoCommit` 执行查询后既不提交也不关闭连接，不仅占死连接池名额，还会演变为拖垮数据库的长事务（详见 [事务隔离级别与锁机制](02-transactions-and-locking.md)）。

## 习题

??? question "习题 1：排查单线程嵌套借连接导致的连接池饥饿"

    某服务使用单一 `HikariDataSource`，配置 `maximumPoolSize = 4`、`connectionTimeout = 2000`。接口处理方法 `handleOrder()` 在外层 `try (Connection c1 = ds.getConnection())` 中执行扣减逻辑，同时在内部调用审计方法 `writeAudit()`，而 `writeAudit()` 没有复用 `c1`，而是再次调用 `ds.getConnection()` 借取第二条连接。

    1. 当同时到达 4 个并发请求且均刚拿到外层 `c1` 时，会发生什么现象？
    2. 如果不能减少外层并发，如何从架构和代码两个层面彻底消除这一问题？

    ??? note "参考解答"

        1. **现象**：4 个并发线程各自持有 1 条外层连接 `c1`，此时连接池 4 条连接已全部借出。紧接着 4 个线程同时进入 `writeAudit()` 申请第 2 条连接，全部阻塞在 HikariCP 的 `handoffQueue` 上等待彼此释放 `c1`，形成典型的**连接池饥饿死锁（Pool Starvation Deadlock）**。约 2 秒后，全部线程抛出 `SQLTransientConnectionException: Connection is not available, request timed out after 2000ms`。
        2. **解决方案**：
           - **同事务复用（首选）**：若审计记录与业务数据需要同提交同回滚，将 `c1` 传入 `writeAudit(Connection conn)`，单线程全程只占 1 条连接。
           - **解耦为先释后借或独立连接池**：若审计记录要求即使主业务回滚也要落盘（类似 `REQUIRES_NEW` 语义），应在主事务外层调用，或在确实需要嵌套独立事务时为审计写入配置独立的 `HikariDataSource`；若受限必须共用同一连接池，根据公式 `poolSize >= Tn * (Cm - 1) + 1`，当并发上限 `Tn = 4`、单线程最多同时持有 `Cm = 2` 条连接时，池大小至少需要 `5` 条才能打破全员死锁。

??? question "习题 2：核算多实例连接池上限与 `maxLifetime` 故障"

    某线上 MySQL 8.4 数据库的 `max_connections = 300`、`wait_timeout = 600`（秒），需要为订单服务预留 240 条连接（其余 60 条留给报表查询与运维管理）。订单服务常态部署 6 个实例，滚动发布采用“先扩容 2 个新实例、就绪后再缩容旧实例”的策略。当前服务配置如下：

    - `maximumPoolSize = 40`
    - `maxLifetime = 1800000`（30 分钟）
    - `keepaliveTime = 0`

    请指出当前配置存在的两处生产隐患，并给出合理的修改数值。

    ??? note "参考解答"

        1. **滚动发布期间触发 `Too many connections`**：常态 6 个实例上限为 `6 × 40 = 240`，看似刚好等于预算；但在滚动发布扩容瞬间会同时存在 `6 + 2 = 8` 个实例，理论连接上限达到 `8 × 40 = 320`，不仅超出 240 条预算，还会直接打满整个数据库的 `max_connections = 300`，导致新实例启动失败或运维无法连库。修复：按峰值 8 个实例均分 240 条预算，将单实例 `maximumPoolSize` 下调至 `30`（更稳妥可结合实际 QPS 压测结果下调至 `20`～`25`）。
        2. **低峰期偶发 `Broken pipe` / `Communications link failure`**：数据库 `wait_timeout = 600s`（10 分钟），而连接池 `maxLifetime = 1800s`（30 分钟）且未开启保活。夜间空闲超过 10 分钟后，MySQL 服务端已主动断开底层 TCP，但 HikariCP 仍认为连接未到期；次日首个请求若刚好在非探活窗口或复用到半开连接便会报错。修复：将 `maxLifetime` 调至比 `wait_timeout` 短至少 60 秒，例如 `540000` ms（9 分钟）或 `480000` ms（8 分钟），并开启 `keepaliveTime = 180000` ms（3 分钟）定期保活空闲连接。

??? question "习题 3：修复含注入风险、空值误判与性能瓶颈的 JDBC DAO 方法"

    审阅下面这段用于查询和批量写入的 JDBC 代码，指出其中的 4 处缺陷，并写出修复后的实现：

    ```java
    public long findViews(DataSource ds, String path, String orderBy) throws SQLException {
        Connection c = ds.getConnection();
        Statement st = c.createStatement();
        ResultSet rs = st.executeQuery(
            "SELECT views FROM article WHERE path = '" + path + "' ORDER BY " + orderBy);
        if (rs.next()) {
            return rs.getLong("views");
        }
        c.close();
        return 0;
    }
    ```

    ??? note "参考解答"

        **4 处核心缺陷**：
        1. **SQL 注入风险**：`path` 和 `orderBy` 直接字符串拼接进 `Statement`，攻击者可注入任意条件或子句。
        2. **严重的连接泄漏**：未使用 `try-with-resources`，当 `rs.next()` 为 `true` 提前 `return` 或 `executeQuery` 抛出 `SQLException` 时，`ResultSet`、`Statement` 与 `Connection` 全部不会关闭，迅速耗尽连接池。
        3. **无法区分“记录不存在”与“列值为 `NULL` / `0`”**：无匹配行时返回 `0`，且 `views` 列为 SQL `NULL` 时 `rs.getLong()` 也静默返回 `0`。
        4. **资源层次未解耦**：直接用 `Statement` 无法复用预编译执行计划。

        **修复后的写法**（返回 `OptionalLong` 或可空 `Long`，使用 `PreparedStatement`、排序列白名单与嵌套 `try-with-resources`）：

        ```java
        import java.sql.Connection;
        import java.sql.PreparedStatement;
        import java.sql.ResultSet;
        import java.sql.SQLException;
        import java.util.Optional;
        import javax.sql.DataSource;

        public class SafeArticleDao {
            public Optional<Long> findViews(DataSource ds, String path, String sortKey) throws SQLException {
                String orderColumn = switch (sortKey) {
                    case "views" -> "views";
                    case "published" -> "published_at";
                    default -> throw new IllegalArgumentException("非法排序字段: " + sortKey);
                };
                String sql = "SELECT views FROM article WHERE path = ? ORDER BY " + orderColumn + " DESC LIMIT 1";
                try (Connection conn = ds.getConnection();
                     PreparedStatement ps = conn.prepareStatement(sql)) {
                    ps.setString(1, path);
                    try (ResultSet rs = ps.executeQuery()) {
                        if (!rs.next()) {
                            return Optional.empty();
                        }
                        // getObject(..., Long.class) 保留 SQL NULL 语义，不静默转为 0
                        return Optional.ofNullable(rs.getObject("views", Long.class));
                    }
                }
            }
        }
        ```

## 参考资料

- [Java SE 21 API — `java.sql` Module (JDBC 4.3)](https://docs.oracle.com/en/java/javase/21/docs/api/java.sql/module-summary.html)
- [HikariCP — Configuration & Essential Knobs](https://github.com/brettwooldridge/HikariCP#gear-configuration-knobs-baby)
- [HikariCP Wiki — About Pool Sizing](https://github.com/brettwooldridge/HikariCP/wiki/About-Pool-Sizing)
- [MySQL Connector/J 9.1 Developer Guide — Configuration Properties](https://dev.mysql.com/doc/connector-j/en/connector-j-reference-configuration-properties.html)
- [PostgreSQL JDBC Driver Documentation — Issuing a Query & Fetch Size](https://jdbc.postgresql.org/documentation/query/)
- [Spring Boot 3.4 Reference — Configure a DataSource](https://docs.spring.io/spring-boot/reference/data/sql.html#data.sql.datasource)
