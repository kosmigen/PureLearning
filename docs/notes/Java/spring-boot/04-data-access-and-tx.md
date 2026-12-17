# 声明式事务与数据访问

书架上有两本同样的书。读者点了一次借阅，没等到响应，又点了一次。后台收到了两张单号都是 `b-1` 的借阅单。

单号是主键，第二次插入肯定会失败。麻烦在于，插入之前已经执行过一条扣库存的 SQL。两次请求结束后，架上还剩几本书？

## 让第二条 SQL 失败一次

这里特意把库存设成 2。如果只放一本书，第二次请求在扣库存时就会返回 0 行，根本走不到重复插入那一步。

Spring Boot 启动时会为内存 H2 执行 `schema.sql`。服务里用 `JdbcTemplate.update` 拿到受影响的行数，扣到书才登记借阅单。

??? example "展开项目配置 · pom.xml"

    ```xml title="pom.xml"
    <project xmlns="http://maven.apache.org/POM/4.0.0">
      <modelVersion>4.0.0</modelVersion>
      <parent>
        <groupId>org.springframework.boot</groupId>
        <artifactId>spring-boot-starter-parent</artifactId>
        <version>3.5.16</version>
        <relativePath/>
      </parent>
      <groupId>cn.kosmigen</groupId>
      <artifactId>borrow-tx</artifactId>
      <version>1.0.0</version>
      <properties>
        <java.version>21</java.version>
      </properties>
      <dependencies>
        <dependency>
          <groupId>org.springframework.boot</groupId>
          <artifactId>spring-boot-starter-jdbc</artifactId>
        </dependency>
        <dependency>
          <groupId>com.h2database</groupId>
          <artifactId>h2</artifactId>
          <scope>runtime</scope>
        </dependency>
      </dependencies>
      <build>
        <plugins>
          <plugin>
            <groupId>org.springframework.boot</groupId>
            <artifactId>spring-boot-maven-plugin</artifactId>
          </plugin>
        </plugins>
      </build>
    </project>
    ```

```sql title="src/main/resources/schema.sql"
create table book (
    id bigint primary key,
    copies integer not null check (copies >= 0)
);
insert into book values (7, 2);

create table loan (
    request_id varchar(64) primary key,
    book_id bigint not null references book(id)
);
```

```java title="src/main/java/demo/LendingService.java"
package demo;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class LendingService {
    private final JdbcTemplate db;

    public LendingService(JdbcTemplate db) {
        this.db = db;
    }

    @Transactional
    public void borrow(long bookId, String requestId) {
        int rows = db.update("""
                update book set copies = copies - 1
                where id = ? and copies > 0
                """, bookId);
        if (rows != 1) {
            throw new IllegalStateException("没有可借的书");
        }
        db.update("insert into loan(request_id, book_id) values (?, ?)",
                requestId, bookId);
    }
}
```

```java title="src/main/java/demo/Main.java"
package demo;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.JdbcTemplate;

@SpringBootApplication
public class Main {
    public static void main(String[] args) {
        try (var ctx = SpringApplication.run(Main.class, args)) {
            var service = ctx.getBean(LendingService.class);
            var db = ctx.getBean(JdbcTemplate.class);
            service.borrow(7, "b-1");
            try {
                service.borrow(7, "b-1");
            } catch (DuplicateKeyException e) {
                System.out.println("借阅单号重复");
            }
            int copies = db.queryForObject(
                    "select copies from book where id = 7", Integer.class);
            int loans = db.queryForObject(
                    "select count(*) from loan", Integer.class);
            System.out.println("剩余 " + copies + " 本，借阅记录 " + loans + " 条");
        }
    }
}
```

```properties title="src/main/resources/application.properties"
spring.main.banner-mode=off
logging.level.root=WARN
```

```bash
mvn -q clean package
java -jar target/borrow-tx-1.0.0.jar
```

**输出**

```text
借阅单号重复
剩余 1 本，借阅记录 1 条
```

注释掉 `@Transactional`，重新打包运行。报错提示没变，最后一行变成了 `剩余 0 本，借阅记录 1 条`。两次实验各自启动一份新的内存数据库，初始库存相同。

## 异常在哪里被捕获

第一次调用正常返回，[Spring 代理](01-ioc-di-and-aop.md)提交事务。第二次调用先把库存从 1 改成 0，随后数据库拒绝重复的主键。`JdbcTemplate` 把异常翻译成 `DuplicateKeyException`，它一路抛出 `borrow`。代理回滚这次调用后，`main` 才会进入 `catch`。

把 `try/catch` 移到 `borrow` 里，只记一行日志就返回，代理看到的便是一次正常返回。数据库是否还允许提交，要看数据库和具体错误。需要回滚时，让异常穿过事务边界，或明确把事务标记为仅回滚。

默认规则下，未处理的 `RuntimeException` 和 `Error` 会触发回滚。若业务约定抛出受检异常 `BookingException` 也要回滚，可以写 `@Transactional(rollbackFor = BookingException.class)`。

## 两个方法都标了事务

假设登记借阅单还要调用另一个 Bean 写审计记录。两处都有事务注解，外层最后抛异常，审计记录还在吗？

| 内层传播方式 | 外层已有事务时 | 外层回滚后 |
| --- | --- | --- |
| `REQUIRED`（默认） | 两个方法加入同一个物理事务 | 一起回滚 |
| `REQUIRES_NEW` | 挂起外层事务，另开独立事务 | 内层已提交的记录仍在 |
| `NESTED` | 在支持保存点的现有事务上建立保存点 | 仍随外层回滚 |

`REQUIRES_NEW` 可能需要再借一个连接。假如十个线程都拿着外层连接，连接池上限也是十，每个线程再申请一次就只能等。采用这种设计前，要算上内层连接的占用，还要检查内层 SQL 会不会等待外层持有的锁。

## 注意事项

在默认的代理模式下，类内部的 `this.borrow(...)` 不会经过代理。把事务标在从外部调用的业务入口上，检查注入进来的对象是否由 Spring 管理。

示例只演示重复写入和回滚。线上若希望重试能拿到上次的成功结果，还得核对单号、读者和书是否匹配。库存已经为 0 时，重复请求甚至可能先走到“没有可借的书”这一分支。

## 习题

??? question "习题 1　换个单号"

    把第二个单号改为 `b-2`，保留事务注解，最后查到什么？

    ??? note "参考解答"

        两次更新都扣到了库存，两个主键也不同。剩余 0 本，借阅记录 2 条。

??? question "习题 2　为什么有时看不到回滚后的值"

    把查询库存的代码放在第二次插入之前，查到 0 就能断定事务没有回滚吗？

    ??? note "参考解答"

        不能。事务可以读到自己尚未提交的修改。让服务方法先退出，再从事务外查最终结果。

??? question "习题 3　明明捕获了异常，为什么提交时还会报错"

    另一个 Bean 的 `REQUIRED` 方法抛出运行时异常，外层捕获后正常返回。共享事务已经被标为仅回滚，提交时会发生什么？

    ??? note "参考解答"

        外层无法再提交这个物理事务，通常会收到 `UnexpectedRollbackException`。先查内层原始异常，确认业务是否允许部分失败，再决定要不要调整事务边界。

## 参考资料

- [Spring Framework · @Transactional](https://docs.spring.io/spring-framework/reference/data-access/transaction/declarative/annotations.html)
- [Spring JDBC · JdbcTemplate](https://docs.spring.io/spring-framework/reference/data-access/jdbc/core.html)
- [Spring Framework · 回滚规则](https://docs.spring.io/spring-framework/reference/data-access/transaction/declarative/rolling-back.html)
- [Spring Framework · 事务传播](https://docs.spring.io/spring-framework/reference/data-access/transaction/declarative/tx-propagation.html)
