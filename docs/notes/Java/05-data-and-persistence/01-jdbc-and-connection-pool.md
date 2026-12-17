# JDBC 与 HikariCP 连接池

查询文章阅读量时，`/about` 返回 0，`/missing` 却应该返回 404。前一篇文章确实存在，只是还没人看过。后一篇在表里一行记录都没有。若在查询方法开头写个 `long views = 0`，找不到记录就原样返回，这个区别到接口层便消失了。

JDBC 用 `ResultSet.next()` 告诉调用方有没有下一行。只有它返回 `true`，才轮到 `getLong` 读取这一行里的数字。

## 一条连接查两篇文章

程序使用内存数据库 H2，启动时建表，退出时关闭连接池。把池子限制为一条连接，前一次查询忘了归还，下一次查询马上就能暴露问题。

| 资源 | 负责什么 | 在哪里关闭 |
| --- | --- | --- |
| `HikariDataSource` | 维护数据库连接池 | 程序退出时 |
| `Connection` | 执行 SQL、管理事务 | 本次数据库操作结束时 |
| `PreparedStatement` | 保存带占位符的 SQL，绑定参数 | 执行完这条语句时 |
| `ResultSet` | 逐行读取结果 | 读完结果或提前返回时 |

??? example "展开项目配置 · pom.xml"

    ```xml title="pom.xml"
    <project xmlns="http://maven.apache.org/POM/4.0.0">
      <modelVersion>4.0.0</modelVersion>
      <groupId>cn.kosmigen</groupId>
      <artifactId>article-jdbc</artifactId>
      <version>1.0.0</version>
      <properties>
        <maven.compiler.release>21</maven.compiler.release>
        <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
      </properties>
      <dependencies>
        <dependency>
          <groupId>com.zaxxer</groupId>
          <artifactId>HikariCP</artifactId>
          <version>6.3.3</version>
        </dependency>
        <dependency>
          <groupId>com.h2database</groupId>
          <artifactId>h2</artifactId>
          <version>2.3.232</version>
          <scope>runtime</scope>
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

import com.zaxxer.hikari.HikariConfig;
import com.zaxxer.hikari.HikariDataSource;
import java.sql.SQLException;
import javax.sql.DataSource;

public class Main {
    static long views(DataSource db, String path) throws SQLException {
        String sql = "SELECT views FROM article WHERE path = ?";
        try (var c = db.getConnection();
             var q = c.prepareStatement(sql)) {
            q.setString(1, path);
            try (var rows = q.executeQuery()) {
                if (!rows.next()) {
                    throw new IllegalArgumentException("未收录 " + path);
                }
                return rows.getLong("views");
            }
        }
    }

    public static void main(String[] args) throws SQLException {
        var config = new HikariConfig();
        config.setJdbcUrl("jdbc:h2:mem:articles");
        config.setMaximumPoolSize(1);
        config.setConnectionTimeout(2000);
        try (var db = new HikariDataSource(config)) {
            try (var c = db.getConnection(); var s = c.createStatement()) {
                s.execute("CREATE TABLE article(path VARCHAR PRIMARY KEY, views BIGINT NOT NULL)");
                s.executeUpdate("INSERT INTO article VALUES ('/java', 12), ('/about', 0)");
            }
            System.out.println("/java = " + views(db, "/java"));
            System.out.println("/about = " + views(db, "/about"));
            System.out.println("借出数 = " + db.getHikariPoolMXBean().getActiveConnections());
        }
    }
}
```

```bash
mvn -q compile exec:java
```

**输出**（省略连接池自己的启动和关闭日志）

```text
/java = 12
/about = 0
借出数 = 0
```

查到第一篇文章时，程序在三层资源还打开的情况下执行了 `return`。Java 先求出返回值，再按相反的声明顺序关闭结果集、语句和连接。方法把 12 交给调用方时，连接已经还回池里了。这个顺序也适用于异常退出，详见 [try-with-resources](../01-language-basics/06-exceptions-and-assertions.md)。

对于池化连接，`c.close()` 通常把连接还给池。最后一次 `db.close()` 才关闭整个池。若每个请求都新建一个 `HikariDataSource`，各请求就用不上彼此已经建好的连接。

## 占位符能放在哪里

这条查询中，路径是一个值。`setString(1, path)` 把它绑定到第一个 `?`，哪怕路径中含有单引号，也会按字符串值处理。

排序列属于 SQL 结构。写成 `ORDER BY ?` 并传入字符串 `"views"`，数据库不会替你把字符串解释成列名。允许用户选择排序方式时，可以在应用里列出可用的列。

```java
String column = switch (sort) {
    case "popular" -> "views";
    case "name" -> "path";
    default -> throw new IllegalArgumentException("未知排序方式");
};
String sql = "SELECT path, views FROM article ORDER BY " + column;
```

这里的 `sort` 来自请求。拼接到 SQL 里的两个列名都写在程序中。筛选条件的值仍然通过参数绑定。

## 连接池多大合适

假设服务每秒完成 200 次数据库访问，每次从借出到归还平均是 20 毫秒。稳定运行时，平均有 `200 × 0.020 = 4` 条连接在使用。这个值能帮助估算量级，高峰期的等待还要实测。

把一次耗时 300 毫秒的远程请求移进借用连接的代码块，数据库查询本身一行没变，平均占用却可能变成 64 条。遇到池子排队，可以先把远程调用移到拿连接之前或归还之后，前提是做法符合事务要求。

| 参数 | 含义 |
| --- | --- |
| `maximumPoolSize` | 一个池中空闲和正在使用的连接总数上限 |
| `connectionTimeout` | 从池中借连接最多等多久，单位为毫秒 |
| `maxLifetime` | 物理连接在池里的最长寿命，使用中的连接归还后才会退役 |

## 注意事项

连接获取超时和 SQL 执行超时要分别配置。`connectionTimeout` 管不到已经开始执行的慢查询。还要把每个服务实例的池上限加起来，给数据库的其他客户端留出连接。

本例把 `views` 声明为 `NOT NULL`。若允许 SQL `NULL`，`getLong` 也可能返回 0，要紧接着调用 `wasNull()`，或者使用 `getObject("views", Long.class)` 保留空值。

## 习题

??? question "习题 1　查一篇不存在的文章"

    将第二次查询改成 `views(db, "/missing")`，预期会执行到哪一行？

    ??? note "参考解答"

        `next()` 返回 `false`，程序抛出 `IllegalArgumentException`。此时不会调用 `getLong`，也不会把缺失记录误报成零阅读。

??? question "习题 2　借不到第二条连接"

    如果把两次 `views` 都移到建表的 `try` 内，第一条查询能成功吗？

    ??? note "参考解答"

        池中唯一的连接还在建表代码手里。查询另借连接，约两秒后超时。可提前结束建表的代码块。若要参加同一事务，应让查询方法接收已经借到的连接。

??? question "习题 3　核对容量估算"

    六个实例各开 20 条连接，数据库留给这项服务 100 条。全部打满会怎样？

    ??? note "参考解答"

        理论上限是 120 条，超过预算 20 条。若均分且只有这六个实例，单池最多 16 条。滚动发布期间还要计入新旧实例重叠的时间。

## 参考资料

- [Java SE 21 · JDBC Connection](https://docs.oracle.com/en/java/javase/21/docs/api/java.sql/java/sql/Connection.html)
- [HikariCP · 连接池配置与超时](https://github.com/brettwooldridge/HikariCP)
- [H2 · 内存数据库的生命周期](https://h2database.com/html/features.html)
