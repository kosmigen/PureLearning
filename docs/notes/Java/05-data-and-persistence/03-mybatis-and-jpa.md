# MyBatis 与 Spring Data JPA

借书页面要列出还有库存的书，按编号升序排，只显示书名。用 SQL 写，条件是 `copies > 0`。换成 Spring Data JPA，这个条件也可以直接写进仓库的方法名。

把两种查询放到同一个程序里，能看出一个容易忽略的区别。即便打印的书名一模一样，两边从数据库取回的列也可能不同。

## 两种查询共用一张表

`Book` 映射到 `book` 表。Spring Data JPA 负责写入三本书并按条件查询实体，MyBatis 使用同一个 `DataSource`，执行一条只取书名的 SQL。用到的 Spring Boot 启动方式见[认识 Spring Boot](../spring-boot/intro.md)。

| 文件 | 作用 |
| --- | --- |
| `Book.java` | 用 `@Id` 标出主键，定义实体和表之间的映射 |
| `BookRepository.java` | 由 Spring Data 根据方法名构造查询 |
| `BookMapper.java` | 用 `@Select` 指定 SQL 和参数 |
| `Main.java` | 先保存数据，再分别查询，最后关闭上下文 |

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
      <artifactId>book-query</artifactId>
      <version>1.0.0</version>
      <properties>
        <java.version>21</java.version>
      </properties>
      <dependencies>
        <dependency>
          <groupId>org.springframework.boot</groupId>
          <artifactId>spring-boot-starter-data-jpa</artifactId>
        </dependency>
        <dependency>
          <groupId>com.h2database</groupId>
          <artifactId>h2</artifactId>
          <scope>runtime</scope>
        </dependency>
        <dependency>
          <groupId>org.mybatis</groupId>
          <artifactId>mybatis</artifactId>
          <version>3.5.19</version>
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

```java title="src/main/java/demo/Book.java"
package demo;

import jakarta.persistence.Entity;
import jakarta.persistence.Id;

@Entity
public class Book {
    @Id
    private Long id;
    private String title;
    private int copies;

    protected Book() {}

    public Book(long id, String title, int copies) {
        this.id = id;
        this.title = title;
        this.copies = copies;
    }

    public String getTitle() { return title; }
}
```

```java title="src/main/java/demo/BookRepository.java"
package demo;

import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;

public interface BookRepository extends JpaRepository<Book, Long> {
    List<Book> findByCopiesGreaterThanOrderByIdAsc(int min);
}
```

```java title="src/main/java/demo/BookMapper.java"
package demo;

import java.util.List;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

public interface BookMapper {
    @Select("SELECT title FROM book WHERE copies > #{min} ORDER BY id")
    List<String> titles(@Param("min") int min);
}
```

```java title="src/main/java/demo/Main.java"
package demo;

import java.util.List;
import javax.sql.DataSource;
import org.apache.ibatis.mapping.Environment;
import org.apache.ibatis.session.Configuration;
import org.apache.ibatis.session.SqlSessionFactoryBuilder;
import org.apache.ibatis.transaction.jdbc.JdbcTransactionFactory;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

@SpringBootApplication
public class Main {
    public static void main(String[] args) {
        try (var context = SpringApplication.run(Main.class, args)) {
            var books = context.getBean(BookRepository.class);
            books.saveAll(List.of(new Book(1, "算法", 2),
                    new Book(2, "操作系统", 0), new Book(3, "数据库", 1)));
            var titles = books.findByCopiesGreaterThanOrderByIdAsc(0)
                    .stream().map(Book::getTitle).toList();
            System.out.println("JPA = " + titles);

            var env = new Environment("demo", new JdbcTransactionFactory(),
                    context.getBean(DataSource.class));
            var config = new Configuration(env);
            config.addMapper(BookMapper.class);
            var factory = new SqlSessionFactoryBuilder().build(config);
            try (var session = factory.openSession()) {
                var mapper = session.getMapper(BookMapper.class);
                System.out.println("MyBatis = " + mapper.titles(0));
            }
        }
    }
}
```

```properties title="src/main/resources/application.properties"
spring.datasource.url=jdbc:h2:mem:books
spring.jpa.hibernate.ddl-auto=create-drop
spring.main.banner-mode=off
logging.level.root=WARN
```

```bash
mvn -q clean package
java -jar target/book-query-1.0.0.jar
```

**输出**

```text
JPA = [算法, 数据库]
MyBatis = [算法, 数据库]
```

编号 2 的书没有库存。JPA 方法名中的 `CopiesGreaterThan` 对应 `copies > ?`，`OrderByIdAsc` 指定按主键升序排列。如果漏掉排序条件，两次查询恰好同序也不能作为测试依据。

## 从结果反查 SQL

在启动命令最后加上 `--spring.jpa.show-sql=true`，能看到 Hibernate 生成的语句。仓库方法返回 `List<Book>`，需要构造实体。Java 在 `stream().map(Book::getTitle)` 里丢掉了其他属性，数据库此前已经把那些列发过来了。

MyBatis 直接查询 `title`。`#{min}` 使用参数绑定，底层对应 [JDBC 的占位符](01-jdbc-and-connection-pool.md)。若需要动态排序，仍应由程序把受支持的排序选项映射为列名，避免直接拼接请求内容。

这个差别来自查询的写法。Spring Data JPA 也可以只取书名。比如给 `BookRepository` 增加一个返回字符串的 JPQL 查询。

```java
@org.springframework.data.jpa.repository.Query(
        "select b.title from Book b where b.copies > :min order by b.id")
List<String> titles(@org.springframework.data.repository.query.Param("min") int min);
```

JPQL 里的 `Book` 指实体类，`b.copies` 指它的属性。以后把表名改成 `library_book`，同步调整实体的映射后，这条 JPQL 仍可沿用。Mapper 里的原生 SQL 则需要改表名。

## 同一个数据源和同一个事务

示例先调用 `saveAll`，仓库方法返回后再开 MyBatis 会话。这里没有外层事务，保存操作已经提交，另一个连接可以读到这三本书。

手动创建的 `JdbcTransactionFactory` 自己管理 JDBC 事务。即便两边共用数据源，也不能据此假设它们共用一次提交。要在同一笔业务里混用两种写法，需先确认事务管理器、连接绑定和刷写时机，再用回滚测试验证。

## 注意事项

`create-drop` 会在建表和关闭时处理表结构。这里只给一次性的 H2 内存库使用。

如果列表还要显示每本书的作者，注意观察 SQL 条数。一次查出 N 本书、循环里又按需查 N 次作者，就是常说的 N+1。列表只需要书名和作者名，可以先试一次连接查询配合投影，核对 SQL 和返回的行数。

## 习题

??? question "习题 1　至少两册"

    把两处参数从 0 改为 1，会留下哪本书？

    ??? note "参考解答"

        只剩《算法》。条件是严格大于 1，《数据库》恰好只有一册。

??? question "习题 2　改成大于等于"

    如果参数本身就是最低库存 1，应如何改写？

    ??? note "参考解答"

        仓库方法改用 `CopiesGreaterThanEqual`，Mapper 条件改为 `copies >= #{min}`。两个入口都传 1。

??? question "习题 3　查不到和没库存"

    书名没有出现在可借列表里，可以确定书目不存在吗？

    ??? note "参考解答"

        不能。先用主键查询，例如 `books.findById(2L)`。这里可以找到《操作系统》，只是副本数为 0。

## 参考资料

- [MyBatis · SqlSession 与 Mapper](https://mybatis.org/mybatis-3/java-api.html)
- [MyBatis · 输入参数和结果映射](https://mybatis.org/mybatis-3/sqlmap-xml.html)
- [Spring Data JPA · 查询方法](https://docs.spring.io/spring-data/jpa/reference/jpa/query-methods.html)
- [Spring Data JPA · 仓库事务](https://docs.spring.io/spring-data/jpa/reference/jpa/transactions.html)
