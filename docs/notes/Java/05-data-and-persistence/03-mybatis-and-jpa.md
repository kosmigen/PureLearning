# MyBatis 与 Spring Data JPA

业务代码操作的是内存里的 Java 对象图，关系数据库存储的是行、列与外键关联。Java 持久化生态围绕这道映射鸿沟分化出两条主流路线：以显式 SQL 为中心的 **MyBatis**，以及以领域实体和对象关系映射（ORM）为中心的 **Spring Data JPA**。本文以 **JDK 21**、**Spring Boot 3.4.x**、**MyBatis 3.5.x（`mybatis-spring-boot-starter` 3.0.x）** 与 **Spring Data JPA 3.4.x（Hibernate ORM 6.6.x + Jakarta Persistence 3.1 `jakarta.persistence.*`）** 为基准，系统拆解两条路线的底层机制、安全与性能边界以及工程选型标准。

## ORM 映射与 SQL 映射两条路线对比

无论是 MyBatis 还是 Spring Data JPA，底层都建立在 `DataSource` 与 JDBC 之上（连接池与 `PreparedStatement` 基础见 [JDBC 与 HikariCP 连接池](01-jdbc-and-connection-pool.md)），并接入 Spring 的声明式事务体系（见 [数据访问与事务管理](../spring-boot/04-data-access-and-tx.md)）。两者的分歧在于框架接管了多少“对象到关系”的自动化职责。

```mermaid
flowchart LR
    A["业务服务层"] -->|"调用 Mapper 接口"| B["MyBatis MapperProxy"]
    A -->|"调用 Repository 接口"| C["Spring Data JPA 代理"]
    B -->|"解析 XML / 注解 SQL"| D["Executor 与 TypeHandler"]
    C -->|"PersistenceContext 脏检查"| E["Hibernate ORM SQL 生成器"]
    D -->|"PreparedStatement"| F["HikariCP DataSource"]
    E -->|"PreparedStatement"| F
    F -->|"JDBC 协议"| G["关系数据库"]
```

- **SQL 映射路线（MyBatis）**：属于半自动持久化框架。开发者直接编写并维护 SQL 语句，框架只自动化完成**入参绑定（`ParameterHandler`）**与**结果集映射（`ResultSetHandler`）**。SQL 文本即执行契约，开发者可以精准控制索引提示、窗口函数、CTE、数据库方言特性以及返回列集合。
- **ORM 路线（Spring Data JPA + Hibernate）**：属于全自动对象关系映射。框架以**持久化上下文（Persistence Context）**为核心，实现工作单元（Unit of Work）模式：追踪托管实体的字段变更（Dirty Checking）、提供事务级一级缓存、延迟加载关联对象，并在提交前按依赖顺序统一生成并刷写（Flush）SQL。Spring Data JPA 再在 JPA 之上叠加 Repository 抽象与派生查询能力。

| 对比维度 | MyBatis（SQL Mapper） | Spring Data JPA（ORM + Repository） |
| :--- | :--- | :--- |
| 核心抽象 | SQL 语句与输入/输出参数映射 | 领域实体（`@Entity`）、聚合与持久化上下文 |
| SQL 生成与可控性 | 完全手写，执行计划透明、调优直接 | 框架按元数据与 JPQL 自动生成，复杂语句需排查生成结果 |
| 状态管理与脏检查 | 无实体生命周期追踪，每次更新显式执行 `UPDATE` | 自动追踪托管实体快照，事务提交时按变更自动生成 `UPDATE` |
| 关联关系与级联 | 靠 `JOIN` SQL 或显式分步查询手动组装 | 原生支持 `@OneToMany`、`@ManyToOne` 导航与级联，但易触发 N+1 |
| 动态条件与复杂报表 | `<if>`/`<choose>`/`<foreach>` 天然适配复杂多表聚合与统计 | 派生查询适合常规 CRUD；复杂多表动态筛选需借助 Criteria / Querydsl 或原生 SQL |
| 表结构演进耦合度 | 改列名或表名需逐条检索并更新对应 SQL 与 `ResultMap` | 改表名/列名只需调整实体映射注解，JPQL 与派生查询通常保持不变 |
| 跨数据库迁移成本 | 较高（易无意混入 MySQL / PostgreSQL 方言函数） | 较低（由 Hibernate `Dialect` 屏蔽分页、序列与函数差异） |

## MyBatis 核心架构与 Mapper 动态代理

### 执行链路与 Spring 集成模型

MyBatis 启动时解析全局配置与 Mapper 映射，在内存中构建唯一的 `SqlSessionFactory`（单例，线程安全）。其中最核心的元数据容器是 `Configuration`，内部注册了全部 `MappedStatement`（每条 `<select>`/`<insert>`/`<update>`/`<delete>` 对应一个实例，以 `namespace.id` 唯一标识）、`TypeHandlerRegistry`（Java 类型与 JDBC 类型双向转换器）以及 `MapperRegistry`。

真正执行一次数据库操作的入口是 `SqlSession`。原生 `DefaultSqlSession` **非线程安全**，每次请求或事务结束后必须关闭；在 `mybatis-spring-boot-starter` 中，Spring 会注入线程安全的 `SqlSessionTemplate`——它通过 `TransactionSynchronizationManager` 从当前线程上下文中取出与 Spring 事务绑定的 `SqlSession`，将连接生命周期与事务提交/回滚完全委托给 Spring 管理。

一条 Mapper 方法调用在 MyBatis 内部依次流经四个核心对象：

1. **`Executor`**：调度执行入口，负责管理本地缓存（一级缓存）、事务委托，以及简单/复用/批处理三种执行模式（`SIMPLE`、`REUSE`、`BATCH`）。
2. **`StatementHandler`**：创建并准备 JDBC `PreparedStatement`（默认实现 `PreparedStatementHandler`），处理超时与 fetchSize。
3. **`ParameterHandler`**：读取 `BoundSql` 中的参数映射，按 `TypeHandler` 调用 `ps.setString(...)`、`ps.setLong(...)` 等方法完成占位符绑定。
4. **`ResultSetHandler`**：遍历 `ResultSet`，按 `ResultMap` 或自动驼峰映射规则实例化目标对象、record 或嵌套集合。

### Mapper 接口为何不需要手写实现类

项目中只定义了 `interface BookMapper`，却能直接注入调用，其底层依赖 JDK 动态代理（原理见 [反射与注解](../02-core-libraries/07-reflection-and-annotations.md)）：

- 启动扫描 `@Mapper` 或 `@MapperScan` 时，MyBatis 将每个接口包装为 `MapperFactoryBean` 注册进 Spring 容器，底层对应 `MapperRegistry` 中的 `MapperProxyFactory<T>`；
- 当获取 Mapper 实例时，`MapperProxyFactory` 调用 `Proxy.newProxyInstance` 生成实现该接口的代理类，并将所有方法调用转交 `MapperProxy`（实现了 `InvocationHandler`）；
- `MapperProxy` 排除 `Object` 基类方法与接口 `default` 方法后，以接口全限定名 + 方法名定位对应的 `MappedStatement`，通过缓存的 `MapperMethod` 判断命令类型（`SELECT`/`INSERT`/`UPDATE`/`DELETE`）及返回值形态（单对象、集合、Map 或影响行数），再转发给 `SqlSession` 执行。

下面的纯 JDK 21 独立程序用不到百行代码还原了 `MapperProxy` 的动态代理拦截过程，并直观展示 `#{}` 参数绑定与 `${}` 文本拼接在底层 SQL 构造上的截然不同结果：

```java title="MapperProxyDemo.java"
import java.lang.annotation.ElementType;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Method;
import java.lang.reflect.Parameter;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public class MapperProxyDemo {

    @Retention(RetentionPolicy.RUNTIME)
    @Target(ElementType.METHOD)
    @interface SelectSql {
        String value();
    }

    @Retention(RetentionPolicy.RUNTIME)
    @Target(ElementType.PARAMETER)
    @interface Param {
        String value();
    }

    record BoundSql(String sql, List<Object> parameters) {}

    interface BookMapper {
        @SelectSql("SELECT id, title FROM book WHERE category = #{category} AND copies > #{minCopies}")
        BoundSql findSafe(@Param("category") String category, @Param("minCopies") int minCopies);

        @SelectSql("SELECT id, title FROM book WHERE category = '${category}' ORDER BY ${sortColumn}")
        BoundSql findUnsafe(@Param("category") String category, @Param("sortColumn") String sortColumn);
    }

    static final class MiniMapperProxy implements InvocationHandler {
        private static final Pattern DOLLAR_TOKEN = Pattern.compile("\\$\\{(\\w+)}");
        private static final Pattern HASH_TOKEN = Pattern.compile("#\\{(\\w+)}");

        @Override
        public Object invoke(Object proxy, Method method, Object[] args) throws Throwable {
            if (Object.class.equals(method.getDeclaringClass())) {
                return method.invoke(this, args);
            }
            SelectSql annotation = method.getAnnotation(SelectSql.class);
            if (annotation == null) {
                throw new IllegalStateException("未绑定 SQL 声明: " + method.getName());
            }

            Map<String, Object> namedArgs = extractNamedArgs(method, args);

            // 1. 先处理 ${...}：直接文本拼接，不经过占位符转义
            String rawSql = annotation.value();
            Matcher dollarMatcher = DOLLAR_TOKEN.matcher(rawSql);
            StringBuilder afterConcat = new StringBuilder();
            while (dollarMatcher.find()) {
                String name = dollarMatcher.group(1);
                Object val = namedArgs.get(name);
                dollarMatcher.appendReplacement(afterConcat, Matcher.quoteReplacement(String.valueOf(val)));
            }
            dollarMatcher.appendTail(afterConcat);

            // 2. 再处理 #{...}：替换为 JDBC 占位符 ?，并按序收集强类型参数
            List<Object> boundParams = new ArrayList<>();
            Matcher hashMatcher = HASH_TOKEN.matcher(afterConcat.toString());
            StringBuilder preparedSql = new StringBuilder();
            while (hashMatcher.find()) {
                String name = hashMatcher.group(1);
                boundParams.add(namedArgs.get(name));
                hashMatcher.appendReplacement(preparedSql, "?");
            }
            hashMatcher.appendTail(preparedSql);

            return new BoundSql(preparedSql.toString(), List.copyOf(boundParams));
        }

        private Map<String, Object> extractNamedArgs(Method method, Object[] args) {
            Map<String, Object> map = new HashMap<>();
            Parameter[] params = method.getParameters();
            for (int i = 0; i < params.length; i++) {
                Param p = params[i].getAnnotation(Param.class);
                String key = (p != null) ? p.value() : "arg" + i;
                map.put(key, args[i]);
            }
            return map;
        }
    }

    @SuppressWarnings("unchecked")
    static <T> T createMapper(Class<T> mapperInterface) {
        return (T) Proxy.newProxyInstance(
                mapperInterface.getClassLoader(),
                new Class<?>[]{mapperInterface},
                new MiniMapperProxy());
    }

    public static void main(String[] args) {
        BookMapper mapper = createMapper(BookMapper.class);
        String malicious = "java' OR '1'='1";

        BoundSql safe = mapper.findSafe(malicious, 1);
        System.out.println("代理类名: " + mapper.getClass().getName());
        System.out.println("安全绑定 SQL : " + safe.sql());
        System.out.println("绑定参数列表 : " + safe.parameters());

        BoundSql unsafe = mapper.findUnsafe(malicious, "id DESC");
        System.out.println("拼接结果 SQL : " + unsafe.sql());
        System.out.println("拼接参数列表 : " + unsafe.parameters());
    }
}
```

编译运行（JDK 21）：

```bash
javac MapperProxyDemo.java && java MapperProxyDemo
```

```text
代理类名: $Proxy0
安全绑定 SQL : SELECT id, title FROM book WHERE category = ? AND copies > ?
绑定参数列表 : [java' OR '1'='1, 1]
拼接结果 SQL : SELECT id, title FROM book WHERE category = 'java' OR '1'='1' ORDER BY id DESC
拼接参数列表 : []
```

从输出可以看出：`findSafe` 中包含单引号与逻辑运算符的恶意输入被完整隔离在 `parameters` 参数槽内，数据库驱动将其视为普通字符串字面量，不会改变 SQL 语法树；而 `findUnsafe` 中的 `${category}` 在编译 SQL 之前就完成了字符串展开，成功把 `WHERE` 子句改写成恒真条件。

### 参数绑定与文本拼接的安全边界

MyBatis 内部将包含 `${}` 的语句标记为 `DynamicSqlSource`，在每次执行时先经由 `TextSqlNode` 对 `${}` 做 OGNL 文本替换，再将结果交由 `SqlSourceBuilder` 把 `#{}` 转换为 `?`。两者边界明确：

| 占位符形式 | 处理阶段 | 底层机制 | SQL 注入风险 | 允许使用场景 |
| :--- | :--- | :--- | :--- | :--- |
| `#{param}` | 参数绑定阶段 | 替换为 `?`，通过 `PreparedStatement` + `TypeHandler` 传值 | 无（驱动层隔离数据与语法） | 所有值条件、`INSERT`/`UPDATE` 列值、`LIMIT`/`OFFSET` 参数 |
| `${param}` | 动态 SQL 解析阶段 | 原样拼接到 SQL 文本中 | **极高**（不可信输入直接导致注入） | 仅限 JDBC 语法不允许用 `?` 的结构位置：动态表名/分表后缀、动态排序列名与方向 |

即便是动态排序或分表场景，也必须先在 Java 代码层做**严格白名单映射**，把客户端枚举或约定键转换为受控常量字符串后再传给 `${}`，绝不能直接透传请求参数：

```java
// 白名单映射：客户端只能传 "created_at" 或 "copies"，未知值一律回退默认列
private static final Map<String, String> ALLOWED_SORT_COLUMNS = Map.of(
        "created_at", "b.created_at",
        "copies", "b.copies",
        "id", "b.id"
);

public String resolveOrderBy(String sortKey, boolean asc) {
    String column = ALLOWED_SORT_COLUMNS.getOrDefault(sortKey, "b.id");
    return column + (asc ? " ASC" : " DESC");
}
```

### 动态 SQL 与 `ResultMap` 实践

在 Spring Boot 3.4 项目中使用 MyBatis 时，需引入适配 Spring Boot 3 的 Starter（`3.0.x` 对应 Jakarta 与 Spring Framework 6）：

```xml title="pom.xml（MyBatis 依赖片段）"
<dependency>
  <groupId>org.mybatis.spring.boot</groupId>
  <artifactId>mybatis-spring-boot-starter</artifactId>
  <version>3.0.4</version>
</dependency>
```

当查询条件多变、涉及多表连接或需要映射到不可变 `record` / 嵌套对象时，XML 映射文件比长串 `@Select` 注解更易维护。下面示例展示 `<sql>` 列复用、`<where>`、`<if>`、`<foreach>` 与 `<resultMap>` 映射的完整用法：

```java title="BookMapper.java"
package demo.mybatis;

import java.util.List;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;

@Mapper
public interface BookMapper {
    List<BookWithAuthor> searchBooks(@Param("query") BookSearchQuery query);

    int batchUpdateCopies(@Param("ids") List<Long> ids, @Param("delta") int delta);
}
```

```xml title="src/main/resources/mapper/BookMapper.xml"
<?xml version="1.0" encoding="UTF-8" ?>
<!DOCTYPE mapper PUBLIC "-//mybatis.org//DTD Mapper 3.0//EN"
        "https://mybatis.org/dtd/mybatis-3-mapper.dtd">
<mapper namespace="demo.mybatis.BookMapper">

  <sql id="bookColumns">
    b.id AS book_id, b.title AS book_title, b.copies AS book_copies,
    a.id AS author_id, a.name AS author_name
  </sql>

  <resultMap id="BookWithAuthorMap" type="demo.mybatis.BookWithAuthor">
    <id property="id" column="book_id"/>
    <result property="title" column="book_title"/>
    <result property="copies" column="book_copies"/>
    <association property="author" javaType="demo.mybatis.AuthorBrief">
      <id property="id" column="author_id"/>
      <result property="name" column="author_name"/>
    </association>
  </resultMap>

  <select id="searchBooks" resultMap="BookWithAuthorMap">
    SELECT <include refid="bookColumns"/>
    FROM book b
    INNER JOIN author a ON a.id = b.author_id
    <where>
      <if test="query.titleKeyword != null and query.titleKeyword != ''">
        AND b.title LIKE CONCAT('%', #{query.titleKeyword}, '%')
      </if>
      <if test="query.minCopies != null">
        AND b.copies &gt;= #{query.minCopies}
      </if>
      <if test="query.authorIds != null and query.authorIds.size() > 0">
        AND b.author_id IN
        <foreach collection="query.authorIds" item="aid" open="(" separator="," close=")">
          #{aid}
        </foreach>
      </if>
    </where>
    ORDER BY ${query.safeOrderBy}
    LIMIT #{query.limit} OFFSET #{query.offset}
  </select>

  <update id="batchUpdateCopies">
    UPDATE book
    SET copies = copies + #{delta}
    WHERE id IN
    <foreach collection="ids" item="id" open="(" separator="," close=")">
      #{id}
    </foreach>
    AND copies + #{delta} &gt;= 0
  </update>
</mapper>
```

编写动态 SQL 与 `ResultMap` 时有四个高频工程细节：

1. **防御 `<foreach>` 空集合与超大集合**：若 `ids` 为空，直接渲染会生成语法错误的 `WHERE id IN ()`；若 `ids` 包含上万个元素，会触发数据库参数上限或慢查询。调用 Mapper 前应在 Service 层短路空列表，并按 500～1000 条分批执行。
2. **模糊查询避免直接拼接通配符**：使用 `CONCAT('%', #{keyword}, '%')` 或在 Java 层拼好前后缀再传入 `#{pattern}`，并按需转义用户输入中的 `%` 与 `_`。
3. **一对多 `<collection>` 映射不要直接叠加 `LIMIT` 分页**：主表联结明细表后，一条主记录会展开成多行结果集，数据库 `LIMIT 10` 截断的是联表后的明细行数，导致合并后的主记录数少于 10 条。一对多分页应拆为两步：先分页查出主表 ID 列表，再用 `WHERE id IN (...)` 批量查询主从明细。
4. **审慎看待 MyBatis 内置缓存**：一级缓存作用域为单次 `SqlSession`（在 Spring 中无事务时每次查询都会关闭会话而失效；有事务时若长事务内被其他服务改库会产生脏读，高并发场景常将 `local-cache-scope` 设为 `statement`）。二级缓存按 Mapper `namespace` 隔离，多表联查在另一个 Mapper 更新关联表时**不会自动失效**，生产中应关闭二级缓存，改在应用层使用集中式缓存（见 [Redis 与缓存架构](04-redis-and-caching.md)）。

## Spring Data JPA 核心机制与实体生命周期

Spring Boot 3.4 引入 `spring-boot-starter-data-jpa` 后默认集成 **Hibernate ORM 6.6** 与 **Jakarta Persistence 3.1**（所有注解与接口均位于 `jakarta.persistence.*`）。

```xml title="pom.xml（Spring Data JPA 依赖片段）"
<dependency>
  <groupId>org.springframework.boot</groupId>
  <artifactId>spring-boot-starter-data-jpa</artifactId>
</dependency>
```

### 实体四态生命周期与脏检查

理解 JPA 的第一步是把“内存里的实体对象”和“数据库里的行”区分开来。一个实体在 `EntityManager` 视角下处于四种状态之一：

```mermaid
flowchart LR
    T["Transient 瞬态"] -->|"persist / save 新对象"| M["Managed 托管态"]
    M -->|"detach / clear / 事务结束"| D["Detached 游离态"]
    D -->|"merge 返回新托管副本"| M
    M -->|"remove / delete"| R["Removed 删除态"]
    R -->|"commit / flush"| X["数据库行已删除"]
```

- **Transient（瞬态）**：通过 `new Book(...)` 创建，未关联任何持久化上下文，数据库无对应记录。
- **Managed（托管态）**：通过 `findById()`、`getReferenceById()`、`persist()` 或 JPQL 查询进入当前事务的持久化上下文（即一级缓存）。此时 Hibernate 会为实体保存一份初始属性快照。**在事务边界内修改托管实体的任意字段，无需再显式调用 `repository.save()`**；事务提交前（或执行相关查询前）触发 Flush，Hibernate 自动对比当前字段与快照，只对有变化的实体生成 `UPDATE` SQL。
- **Detached（游离态）**：事务提交关闭 `EntityManager` 或手动调用 `detach()`/`clear()` 后，实体变为游离态。修改游离对象的字段不会同步到数据库；访问其未初始化的 `LAZY` 关联属性会立即抛出 `LazyInitializationException`。调用 `merge(detached)` 会先按主键从数据库加载（或查一级缓存）托管副本，把游离对象的字段拷贝过去并返回新的托管实例，原游离引用本身**不会**变成托管态。
- **Removed（删除态）**：对托管实体调用 `remove()` 或 `delete()` 后标记为待删除，Flush 时发出 `DELETE` 语句。

> 在 Spring Boot 中，`spring.jpa.open-in-view` 默认值为 `true`（启动日志常出现告警）。它会把 `EntityManager` 的生命周期从 Service 事务一直拉长到整个 HTTP 视图渲染结束，导致在 Controller 序列化 JSON 时悄然触发数据库连接占用与隐蔽的懒加载查询。生产环境应显式配置 `spring.jpa.open-in-view=false`，同时把 `spring.jpa.hibernate.ddl-auto` 设为 `validate` 或 `none`（表结构变更交由 Flyway / Liquibase 管理）。

### `save()` 的内部语义与实体设计细节

`SimpleJpaRepository.save(S entity)` 并非总是执行 `INSERT`，其内部逻辑等价于：

```java
if (entityInformation.isNew(entity)) {
    entityManager.persist(entity);
    return entity;
} else {
    return entityManager.merge(entity);
}
```

当实体主键采用数据库自增（`GenerationType.IDENTITY`）或序列（`GenerationType.SEQUENCE`）时，新建对象的 `id` 为 `null`，`isNew()` 返回 `true`，直接走 `persist()`。但若业务采用**客户端预分配主键**（如雪花 ID 或 UUID 在构造时已填入 `id`），默认 `isNew()` 会因为 `id != null` 返回 `false`，导致每次新增都走 `merge()`——Hibernate 会先发一条无意义的 `SELECT` 查库，发现不存在后再发 `INSERT`，吞吐直接减半。解决办法是让实体实现 `Persistable<ID>`（维护 `@Transient boolean isNew` 并在 `@PostLoad`/`@PostPersist` 置为 `false`），或引入 `@Version` 乐观锁字段（版本号为 `null` 时识别为新实体）。

此外，编写 `@Entity` 类时还有两项易被忽视的约束：

1. **慎用 Lombok `@Data` 标注实体**：`@Data` 生成的 `equals`/`hashCode` 会包含所有可变字段与关联集合，把实体放入 `Set` 后一旦生成自增主键或修改字段就会破坏哈希桶定位；生成的 `toString()` 访问双向关联字段还会触发意外懒加载甚至引发 `StackOverflowError`。实体推荐只保留显式 getter/setter，并按业务自然键或代理安全的 `Hibernate.getClass(this)` 实现 `equals`/`hashCode`。
2. **所有 `@ManyToOne` 与 `@OneToOne` 必须显式指定 `FetchType.LAZY`**：JPA 规范定义 `@OneToMany` / `@ManyToMany` 默认为 `LAZY`，但 **`@ManyToOne` 和 `@OneToOne` 默认为 `EAGER`**。只要不改写默认值，查任何一条 `Book` 记录都会强行附带加载其 `Author`，即便业务根本不需要作者信息。

### 派生查询、JPQL 与 `record` 投影

Spring Data JPA 允许在接口中按约定命名方法，启动时 `PartTreeJpaQuery` 会将方法名解析为语法树并校验属性路径拼写：

```java title="BookEntityAndRepo.java"
package demo.jpa;

import jakarta.persistence.Entity;
import jakarta.persistence.FetchType;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.JoinColumn;
import jakarta.persistence.ManyToOne;
import jakarta.persistence.Table;
import java.util.List;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

@Entity
@Table(name = "book")
public class Book {
    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    private String title;
    private int copies;

    @ManyToOne(fetch = FetchType.LAZY, optional = false)
    @JoinColumn(name = "author_id")
    private Author author;

    protected Book() {}

    public Long getId() { return id; }
    public String getTitle() { return title; }
    public int getCopies() { return copies; }
    public Author getAuthor() { return author; }
}

// JDK 21 record 作为只读 DTO 投影
public record BookSummary(Long id, String title, String authorName) {}

public interface BookRepository extends JpaRepository<Book, Long> {
    // 1. 派生查询：适合 1~3 个简单条件
    List<Book> findByCopiesGreaterThanOrderByIdAsc(int minCopies);

    // 2. JPQL + record 构造器投影：只查展示所需的 3 列，绕过持久化上下文快照开销
    @Query("""
            select new demo.jpa.BookSummary(b.id, b.title, a.name)
            from Book b
            join b.author a
            where b.copies > :minCopies
            """)
    Page<BookSummary> findAvailableSummaries(@Param("minCopies") int minCopies, Pageable pageable);
}
```

对于只读查询接口，优先采用 DTO 投影（`record` 构造器表达式或闭式接口投影），并在 Service 方法上标注 `@Transactional(readOnly = true)`。这样做有两重收益：SQL 只传输必要列而不是 `SELECT` 全表字段；Hibernate 跳过托管实体快照拷贝与 Dirty Checking 扫描，内存与 CPU 开销明显下降。当查询条件超过 3 个且动态组合多变时，不要继续拼写极长的方法名，改用 JPQL `@Query`、`Specification`（Criteria API）或 Querydsl。

## N+1 查询问题与解法边界

### N+1 问题的触发机理

假设数据库中有 20 位作者（`Author`），每位作者通过 `@OneToMany(mappedBy = "author", fetch = FetchType.LAZY)` 关联多本图书（`Book`）。业务代码在事务内执行：

```java
List<Author> authors = authorRepository.findAll(); // 发出 1 条 SQL 查出 20 位作者
for (Author author : authors) {
    // 每次循环首次访问懒加载集合，各触发 1 条 SELECT * FROM book WHERE author_id = ?
    System.out.println(author.getName() + ": " + author.getBooks().size());
}
```

一次列表请求实际向数据库发送了 `1 + 20 = 21` 条 SQL。如果主表页大小为 100，每次请求就放大为 101 次数据库网络往返，连接池迅速耗尽。更隐蔽的情况是：**即使把关联改为 `FetchType.EAGER`，执行 JPQL `SELECT a FROM Author a` 时依然会触发 N+1**——Hibernate 先执行 JPQL 查出所有主实体，再为每个实体逐条补发 `SELECT` 满足 `EAGER` 语义。

### 四种主流解法与陷阱边界

```java title="AuthorRepository.java"
package demo.jpa;

import java.util.List;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.EntityGraph;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface AuthorRepository extends JpaRepository<Author, Long> {

    // 解法 1：JPQL JOIN FETCH（Hibernate 6 自动对根实体去重）
    @Query("select a from Author a left join fetch a.books where a.country = :country")
    List<Author> findWithBooksByCountry(@Param("country") String country);

    // 解法 2：@EntityGraph 声明式按需抓取，复用派生查询
    @EntityGraph(attributePaths = {"books"})
    List<Author> findByCountry(String country);

    // 解法 3（分页安全）：两阶段查询——第一阶段仅分页查主表 ID
    @Query("select a.id from Author a where a.country = :country")
    Page<Long> findIdsByCountry(@Param("country") String country, Pageable pageable);

    // 第二阶段按本页 ID 一次 JOIN FETCH 装载关联集合
    @Query("select a from Author a left join fetch a.books where a.id in :ids")
    List<Author> findWithBooksByIdIn(@Param("ids") List<Long> ids);
}
```

| 解法 | 生成的 SQL 形态 | 适用场景 | 关键陷阱与边界 |
| :--- | :--- | :--- | :--- |
| JPQL `JOIN FETCH` | 单条 `INNER/LEFT JOIN` SQL | 非分页场景、只需抓取单一集合或多对一关联 | 叠加 `Pageable` 对一对多集合分页会触发**内存分页**；同时 `JOIN FETCH` 两个 `List` 集合会抛 `MultipleBagFetchException` 且产生笛卡尔积 |
| `@EntityGraph` | 单条 `LEFT OUTER JOIN` SQL | 同一实体在不同接口需抓取不同关联路径，避免手写重复 JPQL | 底层仍是连接抓取，受与 `JOIN FETCH` 完全相同的分页和笛卡尔积约束 |
| `@BatchSize(size = 50)` / 全局 `default_batch_fetch_size` | `1 + ceil(N / 50)` 条 `WHERE fk IN (?, ...)` | 通用兜底方案，安全兼容一对多分页与多层嵌套关联 | 属于全局或实体级行为，无法按单个接口精确关闭；批大小过大可能影响执行计划 |
| 两阶段 ID 分页 / DTO 投影 | 2 条 SQL（分页查 ID + `IN` 联查）或 1 条扁平投影 SQL | 带分页的列表页、高并发只读详情与报表 | 两阶段查询需在应用层按第一阶段 ID 顺序重排；DTO 投影返回非托管对象，不适用于后续要依赖脏检查写回的场景 |

当对 `@OneToMany` 集合使用 `JOIN FETCH` 或 `@EntityGraph` 且方法签名带有 `Pageable` 时，Hibernate 无法在 SQL 中准确施加 `LIMIT/OFFSET`（因为主表一行可能对应多行明细），会输出警告：

```text
HHH90003004: firstResult/maxResults specified with collection fetch. In memory pagination was about to be applied
```

此时数据库会把满足 `WHERE` 条件的**全表联结结果**全部传输到 JVM 堆内存，再由 Hibernate 在内存里切片，极易引发 OOM。遇到一对多分页需求时，应当采用上表中的“两阶段 ID 分页”或直接针对明细表维度做扁平 DTO 投影。

## 选型判断标准与共存边界

### 何时选 MyBatis，何时选 Spring Data JPA

工程选型不必二选一走极端，应结合团队 SQL 习惯、领域复杂度与表结构约束做理性权衡：

| 评估维度 | 优先选择 MyBatis（或 MyBatis-Plus） | 优先选择 Spring Data JPA |
| :--- | :--- | :--- |
| 查询特征 | 多表复杂聚合、统计报表、窗口函数、动态多条件筛选、深度索引调优 | 以聚合根/实体为中心的常规 CRUD、清晰的对象图读写 |
| 表结构历史 | 遗留数据库（缺少外键、联合主键繁杂、宽表或反范式冗余设计） | 新建业务库、表结构规范且与领域模型边界一致 |
| 分库分表与批量操作 | 需要精准控制分片键路由、原生批量 `INSERT ... ON DUPLICATE KEY UPDATE` | 常规单库或标准读写分离；大批量写需额外配置 `hibernate.jdbc.batch_size` 且受 `IDENTITY` 主键限制 |
| 团队经验与排查成本 | 团队熟悉 SQL 优化与执行计划，希望所写即所执行 | 团队熟悉 Hibernate 生命周期、延迟加载、缓存与锁机制，能避开隐蔽 N+1 |

### 同一服务内混用 JPA 与 MyBatis 的事务一致性陷阱

不少项目采用“写操作或常规实体用 JPA、复杂报表查询用 MyBatis”的混合架构（CQRS 风格）。两者共用同一个 `DataSource` 时，**千万不要默认它们在同一事务内共享视图**：

1. **事务管理器必须统一**：Spring Boot 自动装配 `JpaTransactionManager` 时，它能够同时管理底层 JDBC `Connection` 供 `SqlSessionTemplate` 参与同一事务。切忌手动另建独立 `DataSourceTransactionManager` 或使用 `JdbcTransactionFactory`，否则两边各自持有不同连接，无法原子回滚（事务传播与隔离细节见 [事务隔离级别与锁机制](02-transactions-and-locking.md)）。
2. **Persistence Context 延迟刷写导致“读不到自己刚改的数据”**：如果在同一个 `@Transactional` 方法里先通过 JPA 修改了 `book.setCopies(0)`，Hibernate 默认把 `UPDATE` 暂存在一级缓存直到提交前才 Flush。此时立刻调用 MyBatis 查询同一张 `book` 表，MyBatis 直接走 JDBC 查库，拿到的依然是旧库存。解决方式是在切换至 MyBatis 查询前显式调用 `entityManager.flush()`。
3. **MyBatis 绕过 JPA 一级缓存导致“JPA 读到过期缓存”**：反过来，如果同一事务里先用 JPA 加载了 `Book(id=1)`，随后用 MyBatis 执行 `UPDATE book SET copies = 0 WHERE id = 1`，JPA 一级缓存里的 `Book` 实例并不会感知数据库已变，继续 `findById(1L)` 仍会命中旧对象，甚至在事务提交时用旧状态覆盖数据库。此时必须在 MyBatis 写入前/后调用 `entityManager.clear()`，或者更彻底地——**在架构约定上禁止同一个写事务内交叉修改同一张表**，将 JPA 与 MyBatis 按用例隔离在不同事务边界中。

## 习题

??? question "习题 1：MyBatis 排序注入修复与 `<foreach>` 边界排查"

    某后台列表接口使用 MyBatis 编写了以下 XML 查询：

    ```xml
    <select id="listBooks" resultType="demo.Book">
      SELECT * FROM book
      WHERE status = #{status}
      AND id IN
      <foreach collection="ids" item="id" open="(" separator="," close=")">
        #{id}
      </foreach>
      ORDER BY ${sortField} ${sortDir}
    </select>
    ```

    指出这段 SQL 在安全性、健壮性与可维护性上存在的三个隐患，并给出修复方案。

    ??? note "参考解答"

        1. **SQL 注入风险（`${sortField}` 与 `${sortDir}`）**：如果直接把前端传入的排序字段名和方向透传给 `${}`，攻击者可构造子查询或布尔盲注载荷。
           - **修复**：在 Java 层定义固定白名单 `Map<String, String>` 校验排序列，将排序方向限定为枚举或布尔值映射出的常量 `"ASC"` / `"DESC"`，再把受控常量传入 Mapper。
        2. **空集合与超大集合故障（`<foreach>`）**：当 `ids` 为空列表时，SQL 会渲染为 `AND id IN ()` 直接触发数据库语法异常；当 `ids` 元素数达到上万级时可能触发数据库参数限制或索引退化。
           - **修复**：用 `<if test="ids != null and ids.size() > 0">` 包裹条件（或业务要求必须命中 `ids` 时，在 Service 层判断为空直接返回 `List.of()` 不访问数据库），并对超大集合按 500～1000 分批查询。
        3. **`SELECT *` 耦合与冗余传输**：新增大文本列或重构表结构时会无意识拉取无用字段并引发列映射错位。
           - **修复**：用 `<sql id="baseColumns">` 显式列出所需字段并在 `<select>` 中通过 `<include>` 引用。

??? question "习题 2：Spring Data JPA 一对多分页与 N+1 改造"

    实体 `Author` 拥有 `@OneToMany(mappedBy = "author", fetch = FetchType.LAZY) List<Book> books` 和 `@OneToMany(mappedBy = "author", fetch = FetchType.LAZY) List<Article> articles`。开发者为了消除列表页的 N+1 问题，写出了如下仓库方法：

    ```java
    @Query("select a from Author a left join fetch a.books left join fetch a.articles")
    Page<Author> findAllWithDetails(Pageable pageable);
    ```

    该方法在运行期会依次暴露出哪两个严重问题？请给出生产可用的替代查询方案。

    ??? note "参考解答"

        1. **两个严重问题**：
           - **`MultipleBagFetchException` 与笛卡尔积爆炸**：Hibernate 禁止在同一条 SQL 中同时 `JOIN FETCH` 两个以上未排序的 `List`（Bag）集合，会直接抛出 `MultipleBagFetchException`。即便把类型改为 `Set` 绕过异常，假设一位作者有 50 本书和 100 篇文章，联表结果也会膨胀为 `50 × 100 = 5000` 行，严重消耗网络与内存。
           - **集合抓取叠加分页触发内存分页**：`JOIN FETCH` 一对多集合再传 `Pageable` 会触发 `HHH90003004` 警告，Hibernate 丢弃 SQL `LIMIT`，把全表联结结果加载进 JVM 内存后再切片，数据量稍大就会引发 GC 抖动甚至 OOM。
        2. **生产替代方案**：
           - 第一步：分页仅查询主表 ID（`select a.id from Author a order by a.id`，走 SQL `LIMIT/OFFSET`）；
           - 第二步：若只需展示统计数或摘要，直接按本页 ID 集合做聚合或扁平 DTO 投影；若确需装配完整双集合对象图，拆成两条按本页 ID 的 `JOIN FETCH` 查询（在同一事务持久化上下文中先查 `a.books`，再查 `a.articles`，Hibernate 会自动把两条查询结果合并到同一批托管 `Author` 实例上），或者直接配置 `@BatchSize(size = 50)` 分批加载。

??? question "习题 3：同事务混用 JPA 与 MyBatis 的读写不一致分析"

    某服务在同一个 `@Transactional` 方法中先用 JPA 调价，紧接着用 MyBatis 统计该分类下的商品均价：

    ```java
    @Transactional
    public BigDecimal updatePriceAndAvg(Long bookId, BigDecimal newPrice, String category) {
        Book book = bookRepository.findById(bookId).orElseThrow();
        book.setPrice(newPrice);
        return bookMapper.avgPriceByCategory(category);
    }
    ```

    线上发现返回的均价依然是改价前的旧值，但事务提交后数据库里的价格确实已更新为 `newPrice`。请解释根因，并说明如果在 `bookMapper.avgPriceByCategory` 之后紧接着又调用了 `bookMapper.discountAll(category)` 且最后再次 `bookRepository.findById(bookId)`，还会遇到什么问题？

    ??? note "参考解答"

        1. **均价读到旧值的根因**：`book` 处于 JPA 托管态，调用 `book.setPrice(newPrice)` 仅修改了内存对象属性，Hibernate 默认按延迟刷写（Write-Behind）策略等到事务提交（或触发相关 JPQL 查询）时才发出 `UPDATE`。执行原生 MyBatis `avgPriceByCategory` 不会触发 JPA 的自动 Flush，因此 MyBatis 经由 JDBC 查到的是数据库里尚未刷新的旧价格。
           - **修复**：在调用 `bookMapper` 之前显式执行 `entityManager.flush()`（或 `bookRepository.saveAndFlush(book)`），把内存变更提前刷写到当前事务的数据库视图中。
        2. **后续混用引发的反向脏读问题**：如果 MyBatis 执行了 `discountAll(category)` 直接修改了数据库行，JPA 一级缓存（Persistence Context）对此毫不知情。紧接着再次调用 `bookRepository.findById(bookId)` 时，JPA 会直接命中一级缓存返回旧的 `Book` 实例，不仅拿到未打折的旧价格，若后续又修改了其他字段，提交时脏检查甚至可能把旧价格覆盖回数据库。
           - **修复**：在 MyBatis 直接修改数据库后调用 `entityManager.clear()` 清空一级缓存；更佳的工程实践是同一写事务内只使用单一持久化访问通道，不交叉读写同一张表。

## 参考资料

- [MyBatis 3 Reference · Mapper XML Files](https://mybatis.org/mybatis-3/sqlmap-xml.html)
- [MyBatis 3 Reference · Dynamic SQL](https://mybatis.org/mybatis-3/dynamic-sql.html)
- [Spring Data JPA Reference Documentation](https://docs.spring.io/spring-data/jpa/reference/jpa/query-methods.html)
- [Hibernate ORM 6.6 User Guide](https://docs.jboss.org/hibernate/orm/6.6/userguide/html_single/Hibernate_User_Guide.html)
- [Jakarta Persistence 3.1 Specification](https://jakarta.ee/specifications/persistence/3.1/)
