# 认证授权与 Spring Security

编辑已经登录，打开文章一切正常，点发布却收到 403。把账号换成另一个编辑还是 403。查到最后，前端换了提交方式，漏传了 CSRF 令牌。

这类问题只看状态码很难分辨。让同一个编辑提交两次，唯一的区别是带不带令牌。再保留令牌，把编辑换成读者。下面用五个请求把这几种情况分开。

## 哪些请求能发布文章

认证解决“当前用户是谁”，授权决定“这个用户能做什么”。如果浏览器会自动附带 Cookie 等凭据，还要考虑其他站点诱使浏览器发起请求的风险，即跨站请求伪造（CSRF）。

以下是一个测试项目。`Main` 只提供测试启动配置，用 `mvn test` 运行，不需要启动服务器或准备账号。规则按声明顺序匹配，最后一条拒绝其余请求。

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
      <artifactId>publish-test</artifactId>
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
          <artifactId>spring-boot-starter-security</artifactId>
        </dependency>
        <dependency>
          <groupId>org.springframework.boot</groupId>
          <artifactId>spring-boot-starter-test</artifactId>
          <scope>test</scope>
        </dependency>
        <dependency>
          <groupId>org.springframework.security</groupId>
          <artifactId>spring-security-test</artifactId>
          <scope>test</scope>
        </dependency>
      </dependencies>
      <build>
        <plugins>

        </plugins>
      </build>
    </project>
    ```

```java title="src/main/java/demo/Main.java"
package demo;

import org.springframework.boot.autoconfigure.SpringBootApplication;

@SpringBootApplication
public class Main {}
```

```java title="src/main/java/demo/ArticleController.java"
package demo;

import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;

@RestController
public class ArticleController {
    @GetMapping("/articles/7")
    String read() {
        return "Java 笔记";
    }

    @PostMapping("/articles/7/publish")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void publish() {
        // 只测试谁能进入这个方法，省去入库操作。
    }
}
```

```java title="src/main/java/demo/AccessConfig.java"
package demo;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpMethod;
import org.springframework.security.config.Customizer;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.web.SecurityFilterChain;

@Configuration
public class AccessConfig {
    @Bean
    SecurityFilterChain access(HttpSecurity http) throws Exception {
        return http.authorizeHttpRequests(rules -> rules
                .requestMatchers(HttpMethod.GET, "/articles/7").permitAll()
                .requestMatchers(HttpMethod.POST, "/articles/7/publish")
                    .hasRole("EDITOR")
                .anyRequest().denyAll())
            .httpBasic(Customizer.withDefaults())
            .build();
    }
}
```

```java title="src/test/java/demo/PublishTest.java"
package demo;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.context.annotation.Import;
import org.springframework.test.web.servlet.MockMvc;

import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@WebMvcTest(ArticleController.class)
@Import(AccessConfig.class)
class PublishTest {
    @Autowired MockMvc mvc;
    static final String PUBLISH = "/articles/7/publish";

    @Test void publicArticle() throws Exception {
        mvc.perform(get("/articles/7")).andExpect(status().isOk());
    }

    @Test void anonymous() throws Exception {
        mvc.perform(post(PUBLISH).with(csrf()))
            .andExpect(status().isUnauthorized());
    }

    @Test void reader() throws Exception {
        mvc.perform(post(PUBLISH).with(user("lin").roles("READER")).with(csrf()))
            .andExpect(status().isForbidden());
    }

    @Test void editorWithoutToken() throws Exception {
        mvc.perform(post(PUBLISH).with(user("lin").roles("EDITOR")))
            .andExpect(status().isForbidden());
    }

    @Test void editor() throws Exception {
        mvc.perform(post(PUBLISH).with(user("lin").roles("EDITOR")).with(csrf()))
            .andExpect(status().isNoContent());
    }
}
```

**测试结果**（省略耗时和日志）

```text
Tests run: 5, Failures: 0, Errors: 0, Skipped: 0
```

| 请求 | 身份 | CSRF 令牌 | 结果 |
| --- | --- | --- | --- |
| 看文章 | 匿名 | 无 | 200 |
| 发布 | 匿名 | 有效 | 401 |
| 发布 | 读者 | 有效 | 403 |
| 发布 | 编辑 | 无 | 403 |
| 发布 | 编辑 | 有效 | 204 |

## 匿名请求为什么也要带令牌

可以把 `anonymous()` 中的 `.with(csrf())` 去掉再跑一次。测试断言期望 401，实际会得到 403。请求在 CSRF 检查时已经被拒绝，没走到后面的授权判断。

测试中保留令牌，才能单独观察认证入口的行为。这里显式启用了 HTTP Basic，匿名访问受保护资源会收到 401。使用表单登录的浏览器应用常见的响应是重定向到登录页。

`roles("EDITOR")` 给测试用户添加了 `ROLE_EDITOR` 权限，正好配合 `hasRole("EDITOR")`。如果数据库里直接存的是 `article:publish` 这样的权限名，可以用 `hasAuthority("article:publish")` 做精确匹配。

## 登录环节还要单独测

`user("lin")` 把已认证的用户放进测试请求。即便项目的密码校验配置有误，这五条测试也可能全部通过。接入真实账号后，还应验证正确凭据、错误凭据和已停用账号的登录结果。密码用 `PasswordEncoder` 的自适应单向算法保存，传输凭据时使用 HTTPS。

若认证改由 OAuth 2.0 资源服务器处理，客户端传入的 Bearer Token 也要经过验证。以 JWT 为例，资源服务器需要验证签名、签发方、时间条件，并按业务要求配置受众校验。还要确认令牌里的 scope 如何映射成权限。能读出令牌中的用户名，并不足以证明它可信。

## 注意事项

公开阅读只放行了指定的 GET 路径。假如把 `/articles/**` 全部放行写在最前面，发布接口也会先匹配这条规则。保留读者发布失败的测试，调整路径时就能及早发现误放行。

这个例子里所有编辑都可以发布第 7 篇文章。遇到“只能发布自己栏目的文章”，还要结合文章归属做对象级授权，不能信任客户端自报的栏目或作者。

## 习题

??? question "习题 1　发布成功能证明登录正常吗"

    五条测试通过后，把登录页的密码输错，为什么仍可能发现新问题？

    ??? note "参考解答"

        测试使用了现成的身份，未经过实际的凭据验证流程。登录测试应走项目真实的认证入口。

??? question "习题 2　检查无效令牌"

    保留编辑身份，把有效令牌换成错误令牌，如何断言？

    ??? note "参考解答"

        使用 `.with(csrf().useInvalidToken())`，断言 `status().isForbidden()`。这样还可以和完全没提交令牌的情况分开。

??? question "习题 3　换成精确权限名"

    将 `hasRole("EDITOR")` 改成 `hasAuthority("EDITOR")` 后，原来的编辑测试会怎样？

    ??? note "参考解答"

        得到 403。现有测试用户拥有 `ROLE_EDITOR`，精确匹配需要写 `hasAuthority("ROLE_EDITOR")`，或同步修改授予用户的权限。

## 参考资料

- [Spring Security · HTTP 请求授权](https://docs.spring.io/spring-security/reference/6.5/servlet/authorization/authorize-http-requests.html)
- [Spring Security · HTTP Basic](https://docs.spring.io/spring-security/reference/6.5/servlet/authentication/passwords/basic.html)
- [Spring Security · MockMvc 测试用户](https://docs.spring.io/spring-security/reference/6.5/servlet/test/mockmvc/authentication.html)
- [Spring Security · 测试 CSRF](https://docs.spring.io/spring-security/reference/6.5/servlet/test/mockmvc/csrf.html)
- [Spring Security · 密码存储](https://docs.spring.io/spring-security/reference/6.5/features/authentication/password-storage.html)
- [Spring Security · JWT 资源服务器](https://docs.spring.io/spring-security/reference/6.5/servlet/oauth2/resource-server/jwt.html)
