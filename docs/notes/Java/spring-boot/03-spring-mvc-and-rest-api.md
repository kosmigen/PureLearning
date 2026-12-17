# Spring MVC 与 REST API

阅读量上报接口收到 `{"count":2}` 时，给 7 号文章加两次阅读。收到 `{"count":0}` 时拒绝请求。若客户端发来的内容只有一个左花括号，服务器也返回 400，调试器却始终进不了控制器方法。

这两种 400 发生在请求处理的不同阶段。先把请求体读成 Java 对象，才轮得到参数校验。两步都通过之后，Spring MVC 才会调用控制器方法。

## 给 7 号文章增加阅读量

示例只存这一篇文章，初始阅读量为 100。路由里的 `id` 标明文章，JSON 里的 `count` 表示新增次数。项目使用 [Jackson 与 Jakarta Validation](../04-engineering/04-json-and-validation.md)，测试用 MockMvc 发送请求。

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
      <artifactId>reading-web</artifactId>
      <version>1.0.0</version>
      <properties>
        <java.version>21</java.version>
      </properties>
      <dependencies>
        <dependency>
          <groupId>org.springframework.boot</groupId>
          <artifactId>spring-boot-starter-web</artifactId>
        </dependency>
        <dependency>
          <groupId>org.springframework.boot</groupId>
          <artifactId>spring-boot-starter-validation</artifactId>
        </dependency>
        <dependency>
          <groupId>org.springframework.boot</groupId>
          <artifactId>spring-boot-starter-test</artifactId>
          <scope>test</scope>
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

```java title="src/main/java/demo/Main.java"
package demo;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

@SpringBootApplication
public class Main {
    public static void main(String[] args) {
        SpringApplication.run(Main.class, args);
    }
}
```

```java title="src/main/java/demo/ReadingController.java"
package demo;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Positive;
import java.util.concurrent.atomic.AtomicInteger;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

@RestController
@RequestMapping("/articles/{id}/readings")
public class ReadingController {
    record Increment(@NotNull @Positive Integer count) {}
    record Total(long id, int views) {}

    private final AtomicInteger views = new AtomicInteger(100);

    @PostMapping
    Total add(@PathVariable("id") long id, @Valid @RequestBody Increment body) {
        if (id != 7) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND);
        }
        return new Total(id, views.addAndGet(body.count()));
    }
}
```

```java title="src/test/java/demo/ReadingControllerTest.java"
package demo;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.test.web.servlet.MockMvc;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@WebMvcTest(ReadingController.class)
class ReadingControllerTest {
    @Autowired MockMvc mvc;

    @Test
    void countsOnlyValidRequests() throws Exception {
        String path = "/articles/{id}/readings";
        for (String bad : new String[]{"{", "{}", "{\"count\":0}"}) {
            mvc.perform(post(path, 7).contentType("application/json").content(bad))
                    .andExpect(status().isBadRequest());
        }
        String body = "{\"count\":2}";
        mvc.perform(post(path, 99).contentType("application/json").content(body))
                .andExpect(status().isNotFound());
        mvc.perform(post(path, 7).contentType("application/json").content(body))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.views").value(102));
    }
}
```

```properties title="src/main/resources/application.properties"
server.address=127.0.0.1
server.port=0
spring.mvc.problemdetails.enabled=true
```

在项目目录执行 `mvn test`。一条测试里连续发了五个请求，最后断言 102，顺便检查前面的错误请求有没有影响计数。

| 请求内容 | HTTP 状态 | 请求停在哪一步 |
| --- | ---: | --- |
| 7 号文章，只有 `{` | 400 | 消息转换器无法解析 JSON |
| 7 号文章，`{}` | 400 | `count` 为空 |
| 7 号文章，`{"count":0}` | 400 | 违反 `@Positive` |
| 99 号文章，`{"count":2}` | 404 | 进入方法后发现文章不存在 |
| 7 号文章，`{"count":2}` | 200 | 返回当前的阅读总数 |

## 对照一次真正的 HTTP 请求

```bash
mvn -q package
java -jar target/reading-web-1.0.0.jar
```

在另一个终端执行以下命令，将示例端口替换为启动日志里的实际端口。

```bash
curl -sS -H 'Content-Type: application/json' -d '{"count":2}' http://127.0.0.1:53127/articles/7/readings
```

**首次成功请求的响应体**

```json
{"id":7,"views":102}
```

运行测试时的控制器和新进程里的控制器各自有一份计数器。第二次执行同一条 curl，结果就变成了 104。结束实验用 Ctrl+C 关闭进程。

## 为什么进入不了断点

`@PathVariable` 先把路径里的文本转成 `long`。`@RequestBody` 让消息转换器按请求的 `Content-Type` 读取正文，绑定失败时常见 `HttpMessageNotReadableException`。再往后，`@Valid` 触发校验，本例中失败会产生 `MethodArgumentNotValidException`。

如果要给调用方返回统一的字段错误列表，可以在 `@RestControllerAdvice` 中分别处理这两种异常。前者可能连字段名都没有，后者能从绑定结果取得具体字段。项目开启了 [Problem Details](https://docs.spring.io/spring-framework/reference/web/webmvc/mvc-ann-rest-exceptions.html) 支持，客户端可以按状态码和约定字段处理失败。

## 注意事项

这个 POST 每执行一次就会增加计数。请求已经写入但响应在途中丢失时，客户端自动重试会再加一次。若同一批上报只能计入一次，可以为批次分配 ID，用数据库唯一约束去重，把登记批次和更新计数放进[同一笔事务](04-data-access-and-tx.md)。

示例里的 `AtomicInteger` 只保存当前进程内的状态，重启就恢复为 100。

## 习题

??? question "习题 1　参数不对还是文章不存在"

    给 99 号文章提交 `{"count":0}`，会返回哪一个状态码？

    ??? note "参考解答"

        400。参数校验在方法执行前完成，控制器还没有机会判断文章编号。

??? question "习题 2　漏掉 Content-Type"

    请求体仍然是 JSON，但请求声明为 `text/plain`，默认能绑定成 `Increment` 吗？

    ??? note "参考解答"

        这组默认转换器没有把纯文本读成该 Record 的配置，通常得到 415。发送方应使用 `application/json`。

??? question "习题 3　验证第二次上报"

    在同一测试末尾再次向 7 号文章提交同一份 `body`，应该断言多少？

    ??? note "参考解答"

        104。这个接口把每次成功的 POST 都算作一批新记录，尚未按批次去重。

## 参考资料

- [Spring MVC · 请求体和校验](https://docs.spring.io/spring-framework/reference/web/webmvc/mvc-controller/ann-methods/requestbody.html)
- [Spring MVC · 错误响应](https://docs.spring.io/spring-framework/reference/web/webmvc/mvc-ann-rest-exceptions.html)
- [Spring Test · MockMvc](https://docs.spring.io/spring-framework/reference/testing/mockmvc.html)
