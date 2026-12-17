# 事务隔离级别与锁机制

图书馆只剩最后一本书。A 和 B 几乎同时查了库存，两人都读到 1。即使数据库从来不让人读到未提交的数据，这两次查询照样都能成立。

麻烦出在借书时。若应用根据刚才读到的 1 算出新库存 0，然后两次执行 `SET copies = 0`，库存看上去没错，借阅记录却可能有两条。

## 两次查询之间有一次提交

用两个 JDBC 连接分别代表 A 和 B。两个事务在时间上重叠，操作顺序由主程序安排。这样每次运行都能让 A 在 B 的两次查询之间提交，无须靠 `sleep` 猜时间。

??? example "展开项目配置 · pom.xml"

    ```xml title="pom.xml"
    <project xmlns="http://maven.apache.org/POM/4.0.0">
      <modelVersion>4.0.0</modelVersion>
      <groupId>cn.kosmigen</groupId>
      <artifactId>last-copy</artifactId>
      <version>1.0.0</version>
      <properties>
        <maven.compiler.release>21</maven.compiler.release>
        <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
      </properties>
      <dependencies>
        <dependency>
          <groupId>com.h2database</groupId>
          <artifactId>h2</artifactId>
          <version>2.3.232</version>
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

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;

public class Main {
    static int remaining(Connection c) throws SQLException {
        try (var q = c.prepareStatement("SELECT copies FROM book WHERE id = 7");
             var rows = q.executeQuery()) {
            if (!rows.next()) throw new SQLException("缺少图书 7");
            return rows.getInt(1);
        }
    }

    static int borrow(Connection c) throws SQLException {
        String sql = "UPDATE book SET copies = copies - 1 WHERE id = 7 AND copies > 0";
        try (var q = c.prepareStatement(sql)) {
            return q.executeUpdate();
        }
    }

    public static void main(String[] args) throws SQLException {
        String url = "jdbc:h2:mem:library";
        try (var a = DriverManager.getConnection(url);
             var b = DriverManager.getConnection(url)) {
            try (var s = a.createStatement()) {
                s.execute("CREATE TABLE book(id INT PRIMARY KEY, copies INT CHECK(copies >= 0))");
                s.executeUpdate("INSERT INTO book VALUES (7, 1)");
            }
            for (var c : new Connection[]{a, b}) {
                c.setTransactionIsolation(Connection.TRANSACTION_READ_COMMITTED);
                c.setAutoCommit(false);
            }
            try {
                System.out.println("A 最初读到 " + remaining(a));
                System.out.println("B 最初读到 " + remaining(b));
                System.out.println("A 更新行数 " + borrow(a));
                a.commit();
                System.out.println("B 再次读到 " + remaining(b));
                System.out.println("B 更新行数 " + borrow(b));
                b.commit();
            } catch (SQLException e) {
                a.rollback();
                b.rollback();
                throw e;
            }
        }
    }
}
```

```bash
mvn -q compile exec:java
```

**输出**

```text
A 最初读到 1
B 最初读到 1
A 更新行数 1
B 再次读到 0
B 更新行数 0
```

B 在同一个事务中对同一行读了两次，值从 1 变成 0。这叫**不可重复读**。第二次读到的 0 已经由 A 提交，整个过程没有脏读。

决定借书是否成功的是 `executeUpdate()` 返回的行数。B 就算省掉第二次 `SELECT`，执行条件更新时也改不到那一行。业务代码只有在影响行数为 1 时才应该插入借阅记录，并把两项操作放在同一事务中。

## 隔离级别限制了哪些现象

| 现象 | 借书系统里的例子 |
| --- | --- |
| 脏读 | A 把库存改成 0，B 读到了 0，随后 A 回滚 |
| 不可重复读 | B 两次读取同一本书，中间 A 提交了库存变更 |
| 幻读 | B 两次按“有库存”查询，中间 A 插入了一本满足条件的新书，第二次查询多出一行 |
| 序列化异常 | 多个已提交事务合起来的结果，按任何先后次序串行执行都得不到 |

SQL 标准对隔离级别给出了最低要求。读已提交排除脏读，可重复读还要排除不可重复读，可串行化要求成功提交的事务可以按某种串行顺序解释。

具体数据库可以提供更强的保证。例如 [PostgreSQL 17](https://www.postgresql.org/docs/17/transaction-iso.html) 的读未提交与读已提交行为相同，其可重复读也能避免幻读。示例跑的是 H2，修改隔离级别后的输出要结合所用数据库判断。

## 什么时候先加行锁

只扣减一个库存，条件更新已经足够。若要先读取图书状态、核对借阅限制，再根据几列数据决定如何修改，可以在事务里执行锁定读。

```sql
SELECT copies FROM book WHERE id = 7 FOR UPDATE;
```

在支持这条语法的数据库中，另一个事务要更新同一行，通常得等持锁事务提交或回滚。普通快照读是否等待，取决于具体数据库和隔离级别。

若把上例改成 A 先加锁，随后主线程同步执行 B 的冲突更新，再回头提交 A，程序会卡在 B 那一行。A 的提交还在同一个线程后面排着。要观察真实的等待过程，可以打开两个数据库会话，先在 A 中加锁，再在 B 中执行更新，最后回 A 提交。

## 注意事项

条件更新返回 0 也可能是图书编号不存在。接口需要区分“书目不存在”和“已借完”时，应单独约定查询和返回规则。

两个事务互相等锁时，数据库可能中止其中一个。重试要从事务开始处重新读取和判断。事务里若已经发出了通知，重试还可能重复发送，通常将待发送的事件和借阅记录一起写入数据库，再由独立任务投递。

## 习题

??? question "习题 1　回滚最后一本书的借阅"

    把 `a.commit()` 换成 `a.rollback()`，B 再次查询和更新各得到什么？

    ??? note "参考解答"

        库存恢复为 1。B 读到 1，更新行数也为 1。A 当时的更新行数虽然为 1，回滚后没有留下修改。

??? question "习题 2　移除库存条件"

    去掉 `AND copies > 0` 后，第二次扣减会留下负数吗？

    ??? note "参考解答"

        本例建表时有 `CHECK(copies >= 0)`，B 尝试写入 -1 时会违反约束。A 已经提交，之后在异常处理中调用 `a.rollback()` 也不能撤销那笔提交。

??? question "习题 3　一次借两本不同的书"

    两个事务分别要锁定 7 号和 9 号书。一个先锁 7，另一个先锁 9，会有什么后果？

    ??? note "参考解答"

        若双方都持有第一把锁再等待第二把锁，就形成循环等待。可以让所有借书路径都按编号递增的次序取锁，缩短持锁时间，并处理数据库报告的并发失败。

## 参考资料

- [PostgreSQL 17 · 事务隔离](https://www.postgresql.org/docs/17/transaction-iso.html)
- [PostgreSQL 17 · 行锁与死锁](https://www.postgresql.org/docs/17/explicit-locking.html)
- [H2 · SELECT 与 UPDATE](https://h2database.com/html/commands.html)
- [JDBC · 提交、回滚与隔离级别](https://docs.oracle.com/en/java/javase/21/docs/api/java.sql/java/sql/Connection.html)
