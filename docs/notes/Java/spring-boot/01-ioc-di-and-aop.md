# IoC、依赖注入与 AOP

书架首页有两处要显示书名。第一处直接调用 `title(7)`，第二处调用 `label(7)`，它会取出书名再加上“新书”两个字。

在 `title` 上加了访问日志，页面上的两处书名都对，日志却只出现一次。沿着两个方法的调用路径，刚好能看清 Spring 把什么对象交给了书架。

## 书架从哪里拿到目录

`Shelf` 需要一个 `Catalog`。如果在字段上直接写 `new Catalog()`，目录由书架自己创建。改为构造器参数后，书架只说明自己需要什么，由调用方传进来。这种写法叫构造器注入。

Spring 的 IoC 容器负责创建并管理这些对象，交给容器管理的对象叫 Bean。本例中，容器可以在调用 `new Shelf(...)` 之前先给目录加一层代理，借此记录每次从外部发起的书名查询。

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
      <artifactId>book-proxy</artifactId>
      <version>1.0.0</version>
      <properties>
        <java.version>21</java.version>
      </properties>
      <dependencies>
        <dependency>
          <groupId>org.springframework.boot</groupId>
          <artifactId>spring-boot-starter-aop</artifactId>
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

```java title="src/main/java/demo/Catalog.java"
package demo;

import org.springframework.stereotype.Service;

@Service
public class Catalog {
    public String title(long id) {
        return "Java 笔记 " + id;
    }

    public String label(long id) {
        return "新书 " + title(id);
    }
}
```

```java title="src/main/java/demo/Shelf.java"
package demo;

import org.springframework.stereotype.Component;

@Component
public class Shelf {
    private final Catalog catalog;

    public Shelf(Catalog catalog) {
        this.catalog = catalog;
    }

    public void print() {
        System.out.println(catalog.title(7));
        System.out.println(catalog.label(7));
    }
}
```

```java title="src/main/java/demo/TitleLog.java"
package demo;

import org.aspectj.lang.annotation.Aspect;
import org.aspectj.lang.annotation.Before;
import org.springframework.stereotype.Component;

@Aspect
@Component
public class TitleLog {
    @Before("execution(* demo.Catalog.title(..))")
    public void beforeTitle() {
        System.out.println("查询书名");
    }
}
```

```java title="src/main/java/demo/Main.java"
package demo;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

@SpringBootApplication
public class Main {
    public static void main(String[] args) {
        try (var context = SpringApplication.run(Main.class, args)) {
            context.getBean(Shelf.class).print();
        }
    }
}
```

```bash
mvn -q clean package
java -jar target/book-proxy-1.0.0.jar --spring.main.banner-mode=off --logging.level.root=WARN
```

**输出**

```text
查询书名
Java 笔记 7
新书 Java 笔记 7
```

## 第二次查询走了哪条路

| 书架发起的调用 | 代理收到的方法 | 真正执行的方法 | 打印日志 |
| --- | --- | --- | --- |
| `catalog.title(7)` | `title` | `title` | 一次 |
| `catalog.label(7)` | `label` | `label` 内部又调用 `title` | 零次 |

`@Before` 指定的切点只匹配 `demo.Catalog.title`。第一次调用经过代理，通知先执行，随后才执行目标方法。

第二次经过代理时，方法名是 `label`。进入 `Catalog` 内部后，`title(id)` 相当于 `this.title(id)`。这次调用直接落到当前对象上，代理没有机会再检查切点。

如果每次取书名都必须记录日志，可以让 `Shelf` 先调用 `catalog.title(id)`，再把返回的字符串交给专门的方法生成标签。若这条记录本身就是业务规则，直接写在取书名的方法里也很清楚。

## 同一类型有两个实现

把目录抽成接口后，一个实现查数据库，另一个实现查本地文件。若两者都是 Bean，只凭构造参数的类型可能选不出唯一候选。

| 需要表达的选择 | 做法 |
| --- | --- |
| 大部分地方使用数据库目录 | 在默认实现上标 `@Primary` |
| 这个书架固定使用本地目录 | 构造参数用 `@Qualifier("localCatalog")` 指定对应的 Bean |
| 两个来源都要查 | 注入 `List<Catalog>`，由调用方安排查询顺序 |

单个构造器可以省略 `@Autowired`。在普通单元测试里仍能直接 `new Shelf(new Catalog())`，这样会执行书名逻辑，但不会自动装入切面。

## 注意事项

Spring AOP 常用 JDK 接口代理和基于子类的代理。子类代理需要重写被拦截的方法，`private` 和 `final` 方法受此限制。即便改用接口代理，同一个实例里的直接调用仍然不会重新经过代理。

同样的调用路径也会影响 [`@Transactional`](04-data-access-and-tx.md)。排查时先确认调用方拿到的是容器里的哪个对象，再看注解写在了哪个方法上。

## 习题

??? question "习题 1　换掉调用方"

    把启动类里获取 `Shelf` 的一行改成 `new Shelf(new Catalog()).print();`，输出会少哪一行？

    ??? note "参考解答"

        少了“查询书名”。手工创建的 `Catalog` 直接传给了书架，容器没有为它创建代理。

??? question "习题 2　调整切点"

    把 `title(..)` 换成 `*(..)` 会打印几次？

    ??? note "参考解答"

        从书架发起的 `title` 和 `label` 都会匹配，打印两次。`label` 内部的那次调用仍然不会单独触发通知。

??? question "习题 3　挪动拼接逻辑"

    要求两个位置各记录一次查询，又不扩大切点。如何改 `Shelf.print()`？

    ??? note "参考解答"

        保留第一行，把第二行改为 `System.out.println("新书 " + catalog.title(7));`。两个调用都从书架经过代理。

## 参考资料

- [Spring Framework · 构造器注入](https://docs.spring.io/spring-framework/reference/core/beans/dependencies/factory-collaborators.html)
- [Spring Framework · 代理和自调用](https://docs.spring.io/spring-framework/reference/core/aop/proxying.html)
- [Spring Framework · 通知与切点](https://docs.spring.io/spring-framework/reference/core/aop/ataspectj/advice.html)
