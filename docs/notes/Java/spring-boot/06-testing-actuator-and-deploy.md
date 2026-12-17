# 测试切片、Actuator 与部署

把阅读接口从 `/reading` 改成 `/readings`，忘记通知前端。新版本部署后，健康检查一直返回 `UP`，首页上的阅读量却消失了。

健康检查并不知道前端还在请求哪个地址。这个项目留两条测试，一条按前端约定读取阅读量，另一条从真实端口访问管理端点。改错路径时，只有第一条会失败。

## 哪些代码需要跟着测试一起启动

| 想验证的行为 | 可以从哪种测试开始 |
| --- | --- |
| 字符串解析、价格计算、边界条件 | 普通 [JUnit 测试](../04-engineering/02-testing-junit5-and-mockito.md) |
| 请求映射、参数绑定、响应 JSON | `@WebMvcTest` 和 `MockMvc` |
| 实体映射、仓库查询 | `@DataJpaTest`，留意测试数据库和实际数据库的差异 |
| 容器启动、端口、管理端点 | `@SpringBootTest(webEnvironment = RANDOM_PORT)` |

测试切片只装配一部分上下文。比如 `@WebMvcTest` 默认不会加载普通的 `@Service`。如果控制器需要查询服务，可以提供测试替身，数据库查询再单独测。

## 两条测试各管一件事

Actuator 提供健康检查等运维端点。示例只通过 HTTP 暴露 `health`，并把监听地址限制在本机。`server.port=0` 让系统分配端口，测试通过 `@LocalServerPort` 读取实际端口。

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
      <artifactId>reading-health</artifactId>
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
          <artifactId>spring-boot-starter-actuator</artifactId>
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

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class ReadingController {
    record Summary(int views) {}

    @GetMapping("/reading")
    Summary reading() {
        return new Summary(12);
    }
}
```

```properties title="src/main/resources/application.properties"
server.address=127.0.0.1
server.port=0
management.endpoints.web.exposure.include=health
management.endpoint.health.show-details=never
```

```java title="src/test/java/demo/ReadingWebTest.java"
package demo;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.test.web.servlet.MockMvc;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@WebMvcTest(ReadingController.class)
class ReadingWebTest {
    @Autowired MockMvc mvc;

    @Test void viewsAreNumeric() throws Exception {
        mvc.perform(get("/reading"))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.views").value(12));
    }
}
```

```java title="src/test/java/demo/RunningAppTest.java"
package demo;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.boot.test.web.server.LocalServerPort;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.boot.test.context.SpringBootTest.WebEnvironment.RANDOM_PORT;

@SpringBootTest(webEnvironment = RANDOM_PORT)
class RunningAppTest {
    @LocalServerPort int port;
    @Autowired TestRestTemplate http;

    @Test void healthIsVisibleButEnvIsNot() {
        String base = "http://127.0.0.1:" + port + "/actuator/";
        var health = http.getForEntity(base + "health", String.class);
        assertThat(health.getStatusCode().value()).isEqualTo(200);
        assertThat(health.getBody()).contains("\"UP\"");
        var env = http.getForEntity(base + "env", String.class);
        assertThat(env.getStatusCode().value()).isEqualTo(404);
    }
}
```

在 `pom.xml` 所在目录执行 `mvn clean verify`。Maven 先跑测试，再打出可执行的 JAR。下面只摘出测试汇总。

```text
Tests run: 2, Failures: 0, Errors: 0, Skipped: 0
```

试着只改 `@GetMapping` 的路径，再执行 `mvn test`。`ReadingWebTest` 收到 404，`RunningAppTest` 仍然通过。改回原路径后重新构建。

## 拿打好的包再试一次

```bash
java -jar target/reading-health-1.0.0.jar
```

在启动日志里找到 `Tomcat started on port`。另开一个终端，把下面的端口换成日志里的数字。

```bash
base=http://127.0.0.1:53127
curl -fsS "$base/actuator/health"; echo
curl -fsS "$base/reading"; echo
curl -sS -o /dev/null -w '%{http_code}\n' "$base/actuator/env"
```

**输出**（健康状态正常时）

```text
{"status":"UP"}
{"views":12}
404
```

这里没有配置 Spring Security。`env` 没有映射到 HTTP，所以返回 404。实际服务若另有过滤器或网关，访问受限路径也可能先得到 401 或 403。检查完用 Ctrl+C 结束本地进程。

## 部署时留一个退路

假设同一台机器上有反向代理。可以让旧版继续服务，新版带着 `--server.port=18081` 在空闲的本机端口启动。先直接检查新版的健康状态和业务响应，再切换代理的目标端口，从用户实际访问的域名复查一次。这样还能发现代理转发时多加、少加了一层路径的问题。

保留旧包和与之配套的配置。若新版本写入了旧版读不了的数据，单纯把流量切回去仍会出错。涉及表结构变化时，可以先添加兼容字段，等旧实例退出、数据完成迁移后再删除旧字段。

## 注意事项

- 示例的回环地址只允许本机访问。容器里的 `127.0.0.1` 属于该容器的网络环境，部署前要核对代理或探针实际从哪里访问。
- 健康检查的结果取决于已注册的健康指示器。访问一个固定返回 12 的接口，也无法证明真实数据库能查询文章。上线检查应选择一条无副作用、能覆盖关键依赖的请求。
- 用随机端口发真实 HTTP 请求时，测试方法和服务器在不同线程执行。给测试加 `@Transactional` 并不会自动撤销服务端已经提交的写入。

## 习题

??? question "习题 1　只跑一条测试"

    改了 JSON 字段名，想先检查控制器的约定，执行哪条命令？

    ??? note "参考解答"

        运行 `mvn -Dtest=ReadingWebTest test`。若把 `views` 改成 `count`，原来的 JSON 路径断言会失败。

??? question "习题 2　健康检查通过，页面仍然 404"

    直接请求服务的 `/reading` 正常，经域名访问时返回 404，先核对哪里？

    ??? note "参考解答"

        对照客户端实际 URL、代理匹配规则和上游收到的路径。先确认 404 是代理返回的，还是应用收到改写后的 URL 才返回的。

??? question "习题 3　管理端口改了"

    把管理端口单独设成 `management.server.port=0`，集成测试里的地址应该怎么改？

    ??? note "参考解答"

        管理服务会另选端口。用 `@LocalManagementPort` 注入管理端口来查健康状态，业务请求继续用 `@LocalServerPort`。

## 参考资料

- [Spring Boot 3.5 · 测试应用与测试切片](https://docs.spring.io/spring-boot/3.5/reference/testing/spring-boot-applications.html)
- [Spring Boot 3.5 · Actuator 端点](https://docs.spring.io/spring-boot/3.5/reference/actuator/endpoints.html)
- [Spring Boot Maven Plugin · 可执行归档](https://docs.spring.io/spring-boot/3.5/maven-plugin/packaging.html)
