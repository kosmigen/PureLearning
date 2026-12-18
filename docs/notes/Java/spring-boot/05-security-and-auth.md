# 认证授权与 Spring Security

后端接口一旦对外暴露，就需要可靠回答两个独立问题：发来请求的调用方是谁，以及该身份是否允许对目标资源执行当前操作。本文以 **JDK 21 LTS**、**Spring Boot 3.4.x** 与 **Spring Security 6.4（Jakarta Servlet 6.0 `jakarta.servlet.*`）** 为基准，系统拆解认证与授权边界、`FilterChainProxy` 与 `SecurityFilterChain` Lambda DSL 配置、BCrypt 密码哈希、有状态 Session 与无状态 JWT 的刷新及吊销权衡，以及 `@PreAuthorize` 方法级鉴权与 CSRF、CORS、越权防护实践。

## 认证与授权的概念边界与 HTTP 状态码语义

安全框架中的大量排障困惑源于把**认证（Authentication）**、**授权（Authorization）**与**跨站防护（CSRF）**混为一谈：

- **认证（Authentication，简称 AuthN）**：验证主体的真实身份（“你是谁”），成功后生成包含主体标识（`Principal`）与权限集合（`Collection<? extends GrantedAuthority>`）的 `Authentication` 对象。
- **授权（Authorization，简称 AuthZ）**：基于已确立的身份与上下文属性（路径、HTTP 方法、目标对象归属），判定是否放行本次操作（“你能做什么”）。

当请求被安全层拒绝时，HTTP 状态码与 Spring Security 异常组件的对应关系必须清晰区分：

| 拒绝原因 | 触发异常 | 负责响应的组件 | 标准 HTTP 状态码 | 典型含义 |
| :--- | :--- | :--- | :--- | :--- |
| 未登录、凭据缺失或令牌无效/过期 | `AuthenticationException` | `AuthenticationEntryPoint` | `401 Unauthorized`（或表单登录 `302` 重定向） | 需要重新认证身份 |
| 已登录但缺少所需角色或权限 | `AccessDeniedException` | `AccessDeniedHandler` | `403 Forbidden` | 身份合法，但无权访问目标资源 |
| 写请求缺少或携带无效 CSRF 令牌 | `InvalidCsrfTokenException` / `MissingCsrfTokenException`（`AccessDeniedException` 子类） | `AccessDeniedHandler` | `403 Forbidden` | 请求在进入认证与授权判定前即被 `CsrfFilter` 拦截 |

由于 `CsrfFilter` 在过滤链中位于认证与授权过滤器之前，即便是一个完全未登录的 `POST` 请求，如果服务端开启了 CSRF 防护而客户端漏传 CSRF 令牌，收到的也会是 `403` 而不是 `401`。

## Spring Security 6 过滤器链架构与 SecurityContextHolder

Spring Security 对 Servlet Web 应用的保护完全建立在标准 `jakarta.servlet.Filter` 机制之上，整个请求拦截发生在进入 `DispatcherServlet` 之前（Servlet 与 MVC 分发流程见 [Spring MVC 与 REST API](03-spring-mvc-and-rest-api.md)）。

```mermaid
flowchart LR
    REQ["HTTP 请求"] -->|"Tomcat 过滤链"| DFP["DelegatingFilterProxy"]
    DFP -->|"委托 Spring Bean"| FCP["FilterChainProxy"]
    FCP -->|"按 Order 匹配首条链"| SFC["SecurityFilterChain"]
    SFC --> F1["SecurityContextHolderFilter"]
    F1 --> F2["CorsFilter 与 CsrfFilter"]
    F2 --> F3["认证过滤器 (Bearer / Form / Basic)"]
    F3 --> F4["ExceptionTranslationFilter"]
    F4 --> F5["AuthorizationFilter"]
    F5 -->|"全部通过"| MVC["DispatcherServlet"]
```

这一分层架构中每个核心部件职责明确：

1. **`DelegatingFilterProxy`**：注册到 Servlet 容器中的薄代理过滤器。由于 Servlet 容器本身不理解 Spring IoC 依赖注入，它只负责把请求转发给 Spring 容器中名为 `springSecurityFilterChain` 的 Bean。
2. **`FilterChainProxy`**：真正由 Spring 管理的调度入口，内部持有所有通过 `@Bean` 注册的 `SecurityFilterChain` 列表。收到请求时按 `@Order` 从小到大依次匹配 `securityMatcher(...)`，**只执行第一条匹配的链**。这使得同一应用可以为 `/api/**` 配置无状态 JWT 链（`@Order(1)`），为管理后台 `/admin/**` 配置有状态表单登录链（`@Order(2)`）。
3. **关键内置过滤器顺序**：
   - `SecurityContextHolderFilter`（Spring Security 6 取代旧版 `SecurityContextPersistenceFilter`）：请求进入时按需从 `SecurityContextRepository` 延迟加载安全上下文；请求退出时在 `finally` 块中**强制调用 `SecurityContextHolder.clearContext()`**，避免 Tomcat 线程池复用线程导致用户身份串号。
   - `CorsFilter`：优先处理跨域预检 `OPTIONS` 请求并写入 CORS 响应头，避免预检请求在后续鉴权阶段被拒。
   - `CsrfFilter`：校验写请求（`POST`/`PUT`/`PATCH`/`DELETE`）的 CSRF 令牌。
   - 认证过滤器（如 `UsernamePasswordAuthenticationFilter`、`BearerTokenAuthenticationFilter`、`BasicAuthenticationFilter`）：提取凭据并交由 `AuthenticationManager` 认证，认证通过后显式写入 `SecurityContextHolder`。
   - `ExceptionTranslationFilter`：捕获后置过滤器抛出的 `AuthenticationException` 与 `AccessDeniedException`，分别委托给 `AuthenticationEntryPoint` 和 `AccessDeniedHandler` 生成 401/403 响应。
   - `AuthorizationFilter`（Spring Security 6 取代旧版 `FilterSecurityInterceptor`）：基于 `AuthorizationManager` 执行最终 URL 级授权决策。

### SecurityContextHolder 的线程模型

`SecurityContextHolder` 默认使用 `MODE_THREADLOCAL` 策略将 `SecurityContext` 绑定到当前处理线程。若业务在请求线程内手动创建了新的异步线程或把任务提交到普通 `ExecutorService`，子线程默认读取不到调用方的身份信息。需要跨线程传递身份上下文时，应使用 Spring Security 提供的 `DelegatingSecurityContextExecutor` 或 `DelegatingSecurityContextAsyncTaskExecutor` 包装线程池，而非全局切换为存在线程池残留风险的 `MODE_INHERITABLETHREADLOCAL`。

## SecurityFilterChain Lambda DSL 与认证内部流程

Spring Security 6 彻底移除了 `WebSecurityConfigurerAdapter` 继承式配置与 `.and()` 链式风格，统一要求通过声明 `@Bean SecurityFilterChain` 与 **Lambda DSL** 编写规则。Lambda DSL 让每块安全配置作用域闭合、类型清晰，也便于在同一应用中定义多条独立过滤链。

引入 `org.springframework.boot:spring-boot-starter-web` 与 `org.springframework.boot:spring-boot-starter-security` 后，下面给出一条典型双链配置的思路示例：

```java title="src/main/java/demo/SecurityConfig.java（Spring Boot 3.4 + Spring Security 6.4 Lambda DSL）"
package demo;

import jakarta.servlet.http.HttpServletResponse;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.security.config.Customizer;
import org.springframework.security.config.annotation.method.configuration.EnableMethodSecurity;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.crypto.factory.PasswordEncoderFactories;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.security.web.SecurityFilterChain;

@Configuration
@EnableMethodSecurity
public class SecurityConfig {

    @Bean
    @Order(1)
    SecurityFilterChain apiChain(HttpSecurity http) throws Exception {
        return http
            .securityMatcher("/api/**")
            .cors(Customizer.withDefaults())
            // 纯 Bearer Token 无状态接口不依赖 Cookie 凭据，可关闭 CSRF
            .csrf(csrf -> csrf.disable())
            .sessionManagement(sm -> sm.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
            .authorizeHttpRequests(auth -> auth
                .requestMatchers(HttpMethod.GET, "/api/articles/**").permitAll()
                .requestMatchers(HttpMethod.POST, "/api/articles/*/publish").hasRole("EDITOR")
                .requestMatchers(HttpMethod.DELETE, "/api/articles/*").hasAuthority("article:delete")
                .anyRequest().authenticated())
            .exceptionHandling(ex -> ex
                .authenticationEntryPoint((req, res, e) -> {
                    res.setStatus(HttpServletResponse.SC_UNAUTHORIZED);
                    res.setContentType(MediaType.APPLICATION_JSON_VALUE);
                    res.getWriter().write("{\"error\":\"unauthorized\"}");
                })
                .accessDeniedHandler((req, res, e) -> {
                    res.setStatus(HttpServletResponse.SC_FORBIDDEN);
                    res.setContentType(MediaType.APPLICATION_JSON_VALUE);
                    res.getWriter().write("{\"error\":\"forbidden\"}");
                }))
            .httpBasic(Customizer.withDefaults())
            .build();
    }

    @Bean
    PasswordEncoder passwordEncoder() {
        return PasswordEncoderFactories.createDelegatingPasswordEncoder();
    }
}
```

配置规则时需牢记两条细节：

- **声明顺序即匹配优先级**：`authorizeHttpRequests` 自上而下逐条匹配，一旦命中即停止。必须把更具体的路径写在前面，宽泛兜底规则（`anyRequest().authenticated()` 或更严格的 `anyRequest().denyAll()`）放在最后。若将 `/api/articles/**` 的 `permitAll()` 误写在 `POST /api/articles/*/publish` 之前，发布接口会被提前放行。
- **`hasRole` 与 `hasAuthority` 的前缀差异**：`hasRole("EDITOR")` 会自动拼接 `ROLE_` 前缀，实际校验权限集合中是否存在 `ROLE_EDITOR`；`hasAuthority("article:delete")` 则执行逐字精确匹配。当权限模型采用细粒度 RBAC 权限码（如 `order:refund`、`article:publish`）时，统一使用 `hasAuthority` 更清晰。

### 用户名密码认证的内部协作链

当认证过滤器收集到用户名与明文密码构造出未认证的 `UsernamePasswordAuthenticationToken` 后，会交给 `AuthenticationManager`（默认实现 `ProviderManager`），其再遍历注册的 `AuthenticationProvider`（默认 `DaoAuthenticationProvider`）：

1. 调用业务实现的 `UserDetailsService.loadUserByUsername(username)` 查询账户记录（含密码哈希、启用/锁定状态、权限列表）；
2. 调用 `PasswordEncoder.matches(rawPassword, encodedPassword)` 验证密码；
3. 校验账户状态（未禁用、未过期、未锁定），成功后返回 `authenticated = true` 的新 `Authentication` 对象，并自动调用 `eraseCredentials()` 抹除内存中的明文密码。

## BCrypt 密码哈希与 PasswordEncoder 演进

密码存储的底线是**单向不可逆且能抵御离线暴力破解**。即便对 MD5 或 SHA-256 加上随机盐，现代 GPU 集群每秒仍可完成数十亿次哈希试算。工程上必须使用专为口令设计的自适应慢哈希算法（BCrypt、Argon2id、scrypt 或 PBKDF2）。

### BCrypt 的密文结构与工作因子

Spring Security 默认使用的 `BCryptPasswordEncoder` 生成的 60 字符密文采用自描述格式：

```text
$2a$10$N9qo8uLOickgx2ZMRZoMyeIjZAgcfl7p92ldGxad68LJZdL17lhWy
└┬┘ └┬┘└──────────┬──────────┘└─────────────┬─────────────┘
版本 强度   22 字符 Base64 盐值        31 字符哈希主体
```

- **内嵌 128-bit 随机盐**：每次调用 `encode("secret")` 都会重新生成安全随机盐并直接编码在密文中，数据库无需另开 `salt` 列。同一明文两次哈希的结果完全不同，彩虹表与“横向撞库比对相同密码”全部失效。
- **可调计算成本（Strength / Cost）**：`10` 表示执行 `2^10 = 1024` 轮密钥扩展（Spring Security 默认强度为 `10`，生产环境常调至 `10～12`，使单次验证耗时落在 `100～250ms` 区间——对合法登录几乎无感，但将离线暴力破解成本提高数个数量级）。
- **72 字节截断边界**：原生 BCrypt 算法在底层仅处理明文 UTF-8 编码后的前 72 字节（超过部分会被截断）。若系统允许超长助记词口令，应对口令长度设置明确上限（如 64 字节）或优先选用没有长度截断限制且抗 GPU/ASIC 内存硬化的 **Argon2id**（`Argon2PasswordEncoder.defaultsForSpringSecurity_v5_8()`）。

### DelegatingPasswordEncoder 平滑升级算法

`PasswordEncoderFactories.createDelegatingPasswordEncoder()` 会在密文头部写入算法标识，例如 `{bcrypt}$2a$10$...` 或 `{argon2}$argon2id$...`。它的工程价值在于**无缝算法迁移**：老用户库里存着 `{bcrypt}`，新算法切换为 `{argon2}` 时，老用户仍能正常登录；只要同时实现 `UserDetailsPasswordService.updatePassword(UserDetails, String newPassword)`，Spring Security 会在老用户下次成功登录验证明文的瞬间，自动用新算法重新哈希并更新数据库密文。

## Session 有状态认证 vs JWT 无状态令牌与刷新吊销权衡

Web 与 API 服务在维持登录态时，主要在**服务端有状态 Session** 与 **无状态 JWT（JSON Web Token）** 之间做架构取舍：

| 对比维度 | 有状态 Session（配合 Spring Session Redis） | 无状态 JWT（Access Token + Refresh Token） |
| :--- | :--- | :--- |
| 凭证形态与大小 | 仅 32 字节左右不透明随机 Session ID（Cookie） | Base64URL 编码的 Header.Payload.Signature（常达 400B～1.5KB） |
| 服务端存储 | 依赖集中存储（如 Redis，见 [Redis 缓存](../05-data-and-persistence/04-redis-and-caching.md)） | 访问校验阶段理论上零存储，靠密码学签名自验证 |
| 跨服务 / 跨域共享 | 需共享 Session 存储或通过网关统一鉴权 | 天然支持多微服务/移动端/跨域名无共享存储验签（RS256/ES256 + JWKS） |
| 即时吊销与强制下线 | 极易：删除 Redis 中对应 Key 立即失效 | 困难：已签发的 Access Token 在 `exp` 到期前天生有效，需额外机制补救 |
| 信息泄露风险 | 客户端仅见随机 ID，无法反推任何业务字段 | Payload 仅为 Base64URL 编码而非加密，任何持有者都可明文解码 |
| CSRF 暴露面 | 使用 Cookie 传递时必须开启 CSRF 与 `SameSite` | 放在 `Authorization: Bearer` 头时浏览器不会自动附带，免受 CSRF |

### JWT 结构与纯 JDK 21 验签原理还原

JWT 由点号分隔的三段 Base64URL 字符串组成：`Header.Payload.Signature`。**能解码 Payload 读出 `sub` 和 `role`，绝不代表令牌可信**——服务端必须按严格顺序验证算法白名单、密码学签名与时间声明（`exp`/`nbf`/`iss`/`aud`）。

下面的纯 **JDK 21** 独立程序使用标准库 `javax.crypto.Mac`（`HmacSHA256`）与常量时间比较 `MessageDigest.isEqual` 演示 HS256 令牌的签发与验证流程，直观展示篡改载荷、过期令牌与 `alg: none` 算法降级如何被拦截：

```java title="JwtHmacVerifierDemo.java"
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.Base64;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

public class JwtHmacVerifierDemo {
    private static final Base64.Encoder B64_ENC = Base64.getUrlEncoder().withoutPadding();
    private static final Base64.Decoder B64_DEC = Base64.getUrlDecoder();
    private static final Pattern EXP_PATTERN = Pattern.compile("\"exp\":(\\d+)");
    private static final Pattern SUB_PATTERN = Pattern.compile("\"sub\":\"([^\"]+)\"");
    private static final Pattern ROLE_PATTERN = Pattern.compile("\"role\":\"([^\"]+)\"");

    static String signHs256(String headerJson, String payloadJson, byte[] secret) throws Exception {
        String header = B64_ENC.encodeToString(headerJson.getBytes(StandardCharsets.UTF_8));
        String payload = B64_ENC.encodeToString(payloadJson.getBytes(StandardCharsets.UTF_8));
        String signingInput = header + "." + payload;
        byte[] sig = hmacSha256(signingInput, secret);
        return signingInput + "." + B64_ENC.encodeToString(sig);
    }

    static String verifyHs256(String token, byte[] secret, Instant now) throws Exception {
        String[] parts = token.split("\\.");
        if (parts.length != 3) {
            return "REJECT: 格式非法（必须包含 3 段）";
        }
        String headerJson = new String(B64_DEC.decode(parts[0]), StandardCharsets.UTF_8);
        // 严格限定签名算法白名单，防御 alg:none 降级攻击
        if (!headerJson.contains("\"alg\":\"HS256\"")) {
            return "REJECT: 不被允许的签名算法 header=" + headerJson;
        }
        byte[] expectedSig = hmacSha256(parts[0] + "." + parts[1], secret);
        byte[] actualSig = B64_DEC.decode(parts[2]);
        // 使用常量时间比较，防止签名验证的时序侧信道攻击
        if (!MessageDigest.isEqual(expectedSig, actualSig)) {
            return "REJECT: 签名校验失败（令牌被篡改或密钥不匹配）";
        }
        String payloadJson = new String(B64_DEC.decode(parts[1]), StandardCharsets.UTF_8);
        long exp = Long.parseLong(extract(EXP_PATTERN, payloadJson));
        if (now.getEpochSecond() >= exp) {
            return "REJECT: 令牌已过期 exp=" + exp;
        }
        return "ALLOW: sub=" + extract(SUB_PATTERN, payloadJson)
            + ", role=" + extract(ROLE_PATTERN, payloadJson);
    }

    private static byte[] hmacSha256(String data, byte[] secret) throws Exception {
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(secret, "HmacSHA256"));
        return mac.doFinal(data.getBytes(StandardCharsets.UTF_8));
    }

    private static String extract(Pattern pattern, String text) {
        Matcher m = pattern.matcher(text);
        if (!m.find()) {
            throw new IllegalArgumentException("缺少声明字段: " + pattern);
        }
        return m.group(1);
    }

    public static void main(String[] args) throws Exception {
        byte[] secret = "demo-256-bit-signing-key-keep-in-vault!".getBytes(StandardCharsets.UTF_8);
        Instant now = Instant.parse("2026-06-01T10:00:00Z");
        String header = "{\"alg\":\"HS256\",\"typ\":\"JWT\"}";

        // 1. 合法令牌（未过期）
        String validPayload = "{\"sub\":\"lin\",\"role\":\"ROLE_READER\",\"exp\":"
            + now.plusSeconds(900).getEpochSecond() + "}";
        String validToken = signHs256(header, validPayload, secret);
        System.out.println("1) 合法令牌 -> " + verifyHs256(validToken, secret, now));

        // 2. 攻击者篡改 Payload 尝试垂直提权，保留原签名
        String[] segs = validToken.split("\\.");
        String forgedPayload = B64_ENC.encodeToString(
            validPayload.replace("ROLE_READER", "ROLE_EDITOR").getBytes(StandardCharsets.UTF_8));
        String tamperedToken = segs[0] + "." + forgedPayload + "." + segs[2];
        System.out.println("2) 篡改载荷 -> " + verifyHs256(tamperedToken, secret, now));

        // 3. 签名正确但已过期的令牌
        String expiredPayload = "{\"sub\":\"lin\",\"role\":\"ROLE_EDITOR\",\"exp\":"
            + now.minusSeconds(60).getEpochSecond() + "}";
        String expiredToken = signHs256(header, expiredPayload, secret);
        System.out.println("3) 过期令牌 -> " + verifyHs256(expiredToken, secret, now));

        // 4. alg:none 降级攻击载荷
        String noneHeader = B64_ENC.encodeToString("{\"alg\":\"none\",\"typ\":\"JWT\"}".getBytes(StandardCharsets.UTF_8));
        String noneToken = noneHeader + "." + forgedPayload + ".fake";
        System.out.println("4) 算法降级 -> " + verifyHs256(noneToken, secret, now));
    }
}
```

**运行输出**（JDK 21）：

```text
1) 合法令牌 -> ALLOW: sub=lin, role=ROLE_READER
2) 篡改载荷 -> REJECT: 签名校验失败（令牌被篡改或密钥不匹配）
3) 过期令牌 -> REJECT: 令牌已过期 exp=1780307940
4) 算法降级 -> REJECT: 不被允许的签名算法 header={"alg":"none","typ":"JWT"}
```

生产环境绝不应手写正则解析 JWT，而应引入 `org.springframework.boot:spring-boot-starter-oauth2-resource-server`（底层基于 Nimbus JOSE+JWT），并优先采用 **RS256 / ES256 非对称签名**（认证中心持有私钥签发，各业务微服务仅通过 JWKS 公钥端点验签，无需在多处分发对称密钥）：

```java title="JwtResourceServerConfig.java（Spring Boot 3.4 OAuth2 Resource Server 关键片段）"
package demo;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationConverter;
import org.springframework.security.oauth2.server.resource.authentication.JwtGrantedAuthoritiesConverter;
import org.springframework.security.web.SecurityFilterChain;

@Configuration
public class JwtResourceServerConfig {

    @Bean
    SecurityFilterChain jwtChain(HttpSecurity http) throws Exception {
        return http
            .csrf(csrf -> csrf.disable())
            .sessionManagement(sm -> sm.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
            .authorizeHttpRequests(auth -> auth
                .requestMatchers("/actuator/health/**").permitAll()
                .anyRequest().authenticated())
            .oauth2ResourceServer(oauth2 -> oauth2
                .jwt(jwt -> jwt.jwtAuthenticationConverter(jwtAuthenticationConverter())))
            .build();
    }

    private JwtAuthenticationConverter jwtAuthenticationConverter() {
        var grantedConverter = new JwtGrantedAuthoritiesConverter();
        grantedConverter.setAuthoritiesClaimName("roles");
        grantedConverter.setAuthorityPrefix("ROLE_");

        var jwtConverter = new JwtAuthenticationConverter();
        jwtConverter.setJwtGrantedAuthoritiesConverter(grantedConverter);
        return jwtConverter;
    }
}
```

### 双令牌刷新机制与吊销权衡

单纯签发有效期长达 7 天的 JWT 是高危反模式：令牌一旦泄露或用户修改密码，服务端在 7 天内毫无办法。生产 JWT 架构普遍采用**双令牌（Access Token + Refresh Token）**：

1. **短生命周期 Access Token（5～15 分钟）**：携带最小必要声明（`sub`、`roles`、`jti`、`exp`），仅存于前端内存，通过 `Authorization: Bearer` 发起业务请求。
2. **长生命周期 Refresh Token（7～30 天）**：不透明高熵随机串，服务端存其 SHA-256 哈希于数据库/Redis，浏览器端写入 `HttpOnly; Secure; SameSite=Strict; Path=/api/auth/refresh` Cookie（脚本无法读取，防 XSS 窃取）。
3. **Refresh Token 轮换（Rotation）与重放检测**：每次用旧 Refresh Token 换取新 Access Token 时，服务端立即作废旧 Refresh Token 并签发新一对令牌。若服务端检测到某个**已被作废**的旧 Refresh Token 再次出现，意味着令牌被盗用重放，立即吊销该用户的整个令牌家族强制重新登录。
4. **即时吊销的现实权衡**：
   - 若业务要求主动登出、封禁账号或修改密码后**秒级踢下线**，可以在 Redis 中维护短期 `jti` 黑名单（TTL 设为 Access Token 剩余有效期），或在 Redis 缓存 `user:{id}:tokenVersion` 与令牌内的 `ver` 声明比对。
   - **架构反思**：一旦每个业务请求都必须查一次 Redis 才能放行，JWT“无状态零外部查询”的优势已基本消失。对于纯浏览器前端对接自家单体或网关后端的业务（例如企业后台、常规 Web 应用），**Spring Session + Redis + `HttpOnly; Secure; SameSite=Lax` Cookie** 反而更简单、吊销更彻底、浏览器端 XSS 暴露面也小于把令牌放进 `localStorage`。

## 方法级权限控制 @PreAuthorize 与常见 Web 安全防护

### @PreAuthorize 与对象级方法鉴权

URL 级规则适合粗粒度路径保护，但难以表达“只能修改自己创建的文章”或“只能审批金额小于 10 万的报销单”。在配置类上启用 `@EnableMethodSecurity` 后（Spring Security 6 取代了旧版 `@EnableGlobalMethodSecurity`，默认开启 `prePostEnabled = true`），即可在 Service 方法上使用 SpEL 表达式：

```java title="ArticleService.java（方法级权限控制与对象归属校验）"
package demo;

import org.springframework.security.access.prepost.PostAuthorize;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.stereotype.Service;

@Service
public class ArticleService {
    private final ArticleRepository repo;

    public ArticleService(ArticleRepository repo) {
        this.repo = repo;
    }

    public record Article(long id, String authorId, String title, boolean published) {}

    @PreAuthorize("hasRole('EDITOR') or #authorId == authentication.name")
    public void updateDraft(long articleId, String authorId, String newTitle) {
        repo.updateTitle(articleId, authorId, newTitle);
    }

    // 返回后再校验目标对象归属，非本人且非管理员无法读取私密草稿
    @PostAuthorize("returnObject.published() or returnObject.authorId() == authentication.name or hasRole('ADMIN')")
    public Article getArticle(long articleId) {
        return repo.findByIdOrThrow(articleId);
    }
}
```

方法级安全同样基于 Spring AOP 动态代理实现（代理机制详见 [IoC、依赖注入与 AOP](01-ioc-di-and-aop.md)）：**同类内部通过 `this.updateDraft(...)` 自调用会绕过 `@PreAuthorize` 检查**，这一点与 `@Transactional` 失效规律完全一致。

### CSRF、CORS 与越权防护要点

- **CSRF（跨站请求伪造）开关边界**：
  - 凡是依赖浏览器自动携带凭据（Session Cookie、Cookie 承载的 JWT 或 HTTP Basic 浏览器缓存）的接口，**不可关闭 CSRF**。对于前后端分离 SPA 若使用 Cookie 认证，应配置 `CookieCsrfTokenRepository.withHttpOnlyFalse()` 让前端可读 `XSRF-TOKEN` Cookie 并在请求头回传 `X-XSRF-TOKEN`，配合 Spring Security 6 默认的 `XorCsrfTokenRequestAttributeHandler` 防御 BREACH 压缩侧信道攻击，同时给认证 Cookie 加上 `SameSite=Lax`（或 `Strict`）作为纵深防御。
  - 只有纯通过 `Authorization: Bearer <token>` 请求头认证、服务端不读取任何 Cookie 凭据的无状态 API，才适合显式调用 `.csrf(csrf -> csrf.disable())`。
- **CORS（跨域资源共享）安全配置**：
  - 在 Spring Security 中启用 `.cors(Customizer.withDefaults())` 并注册 `CorsConfigurationSource` Bean，明确白名单允许的来源域名、方法与请求头。
  - **禁止同时设置 `allowCredentials(true)` 与 `allowedOrigins("*")`**：浏览器会直接拒绝该响应，Spring Security 也会在启动/运行期报错。需要携带凭证跨域时必须显式枚举可信前端域名（如 `https://app.example.com`），或在受控子域下使用 `allowedOriginPatterns(List.of("https://*.example.com"))`。
- **水平越权（BOLA / IDOR）与垂直越权防护**：
  - **垂直越权防护**：绝不从请求体 JSON 接收 `role`、`isAdmin` 等权限字段直接绑定到领域实体（防止 Mass Assignment 批量赋值攻击），输入模型统一使用只包含允许修改字段的独立请求 `record`。
  - **水平越权防护**：不要信任客户端在 URL 或参数里传来的 `userId`（例如 `GET /api/users/1002/orders`）。始终通过 `@AuthenticationPrincipal` 或 `SecurityContextHolder.getContext().getAuthentication().getName()` 获取服务端已验证的当前主体 ID，并在数据查询 SQL 中强制追加归属条件（`WHERE id = :orderId AND owner_id = :currentUserId`）。

> 在编写自动化安全测试时，使用 `spring-security-test` 的 `MockMvc` 配合 `with(user(...))` 或 `@WithMockUser` 可以快速验证路径规则与角色边界，但这些工具直接伪造了已认证的 `SecurityContext`，跳过了真实密码校验与 JWT 验签流程。上线前还需单独针对登录入口与真实签发令牌编写端到端测试（测试分层详见 [测试切片、Actuator 与部署](06-testing-actuator-and-deploy.md)）。

## 习题

??? question "习题 1：匿名 POST 请求期望 401 却返回 403 的原因分析"

    某 Spring Boot 3.4 应用使用默认开启 CSRF 的 `SecurityFilterChain`，并配置了 `httpBasic(Customizer.withDefaults())` 与 `.requestMatchers(HttpMethod.POST, "/articles/*/publish").hasRole("EDITOR")`。在 `MockMvc` 测试中编写如下匿名请求断言：

    ```java
    mvc.perform(post("/articles/7/publish"))
        .andExpect(status().isUnauthorized()); // 期望 401，实际收到 403
    ```

    请解释为何未登录请求返回了 `403 Forbidden` 而非 `401 Unauthorized`，以及测试与生产中分别应如何正确处理。

    ??? note "参考解答"

        1. **根因分析**：在 Spring Security 过滤器链顺序中，`CsrfFilter` 位于认证过滤器（`BasicAuthenticationFilter`）和 `AuthorizationFilter` 之前。上述 `POST` 请求属于受 CSRF 保护的状态变更方法，且未携带有效 CSRF 令牌，因此请求在 `CsrfFilter` 阶段就抛出 `MissingCsrfTokenException`（属于 `AccessDeniedException` 子类），由 `AccessDeniedHandler` 直接返回 `403 Forbidden`，根本没有到达后续判断匿名身份触发 `401` 的流程。
        2. **正确处理**：
           - **测试中**：如果该接口确实面向浏览器 Cookie 会话并需要保留 CSRF 防护，测试匿名访问被拒时应附带 `.with(csrf())`（`mvc.perform(post("/articles/7/publish").with(csrf()))`），这样请求穿过 `CsrfFilter` 后才会命中授权检查并由 `AuthenticationEntryPoint` 返回 `401`；同时单独保留一条“已登录编辑不带 CSRF 令牌返回 403”的用例验证 CSRF 生效。
           - **生产中**：若该接口属于无状态纯 Bearer Token REST API 且不读取 Cookie 凭据，应在对应 API `SecurityFilterChain` 中显式关闭 CSRF 并设置 `SessionCreationPolicy.STATELESS`。

??? question "习题 2：JWT 泄露或修改密码后的即时吊销方案权衡"

    某系统最初为了“纯无状态”给所有用户签发有效期 7 天的 JWT Access Token，存放在浏览器 `localStorage` 中。安全审计提出三项高危整改要求：（1）降低 XSS 窃取令牌的长期危害；（2）用户点击“退出所有设备”或重置密码后，旧令牌必须立即失效；（3）多微服务架构下仍希望大部分普通请求减少重复查库开销。请给出完整的架构改造方案，并说明不同取舍的代价。

    ??? note "参考解答"

        1. **防 XSS 窃取与缩小泄露窗口**：
           - 停止将长期凭证存入 `localStorage`（页面任意第三方脚本注入 XSS 即可直接读取）。
           - 拆分为短生命周期 **Access Token（5～10 分钟，仅存前端内存变量）** + 长生命周期 **Refresh Token（存入 `HttpOnly; Secure; SameSite=Strict` Cookie，且限定 `Path=/api/auth/refresh`）**，并开启 **Refresh Token Rotation** 与重放检测。
        2. **修改密码 / 退出全部设备即时失效**：
           - 在用户表增加整型字段 `token_version`（默认 1），签发 Access Token 时将其写入自定义声明 `ver`，并在 Redis 中以极轻量的 `user:{id}:tv` 缓存当前版本号。
           - 用户改密或全端登出时，自增数据库与 Redis 中的 `token_version` 并清除该用户所有 Refresh Token 记录。
           - 业务网关（或共享认证过滤器）在验证 JWT 签名通过后，从 Redis 读取 `user:{id}:tv` 与令牌中的 `ver` 对比，不一致即返回 `401`。
        3. **权衡与替代选项**：
           - 引入 Redis 校验 `token_version`（或 `jti` 黑名单）本质上使系统变成了“半有状态”，增加了网关对 Redis 的可用性依赖（需配置本地短缓存或明确降级策略）。
           - 如果全部客户端均为浏览器应用且都在统一网关之后，直接采用 **BFF 模式 + Spring Session Redis + `HttpOnly` Cookie** 往往比维护双 JWT + 黑名单/版本号更简洁且安全性更高。

??? question "习题 3：水平越权（IDOR）代码审计与修复"

    以下订单取消接口已配置 Spring Security 要求用户登录，且在 Controller 上标注了 `@PreAuthorize("hasRole('USER')")`：

    ```java
    @PostMapping("/api/orders/{orderId}/cancel")
    @PreAuthorize("hasRole('USER')")
    public ResponseEntity<Void> cancelOrder(
            @PathVariable long orderId,
            @RequestParam long userId) {
        orderService.cancel(orderId, userId);
        return ResponseEntity.noContent().build();
    }
    ```

    指出这段代码存在的两个严重安全漏洞，并给出不依赖前端自报身份的修复实现。

    ??? note "参考解答"

        1. **两个安全漏洞**：
           - **水平越权（IDOR / BOLA）**：`@PreAuthorize("hasRole('USER')")` 只校验了调用方具备普通用户角色，却直接信任了客户端提交的 `@RequestParam long userId` 与 `orderId`。任何已登录的普通用户 A 都可以抓包把 `orderId` 和 `userId` 改成用户 B 的值，从而取消他人订单。
           - **信息泄露与探测风险**：即便后端只在业务层查订单后对比，如果对“订单不存在”返回 `404` 而对“订单属于他人”返回 `403`，攻击者可借此遍历枚举平台有效订单号（高敏业务中通常统一返回 `404` 或使用不可预测的随机 ID）。
        2. **修复实现**：
           - 移除请求参数中的 `userId`，改用 `@AuthenticationPrincipal`（如 `Jwt` 或自定义 `UserPrincipal`）从服务端可信的 `SecurityContext` 中提取当前登录用户 ID；
           - 在数据访问层将归属校验直接写入原子 SQL 条件：
             ```sql
             UPDATE orders SET status = 'CANCELLED'
             WHERE id = :orderId AND owner_id = :currentUserId AND status = 'PENDING'
             ```
           - 若受影响行数为 0，结合业务返回 `404` 或状态冲突 `409`，杜绝任何绕过归属校验修改他人数据的可能。

## 参考资料

- [Spring Security 6.4 · Servlet Architecture & FilterChainProxy](https://docs.spring.io/spring-security/reference/6.4/servlet/architecture.html)
- [Spring Security 6.4 · Authorize HTTP Requests](https://docs.spring.io/spring-security/reference/6.4/servlet/authorization/authorize-http-requests.html)
- [Spring Security 6.4 · Method Security (@PreAuthorize)](https://docs.spring.io/spring-security/reference/6.4/servlet/authorization/method-security.html)
- [Spring Security 6.4 · Password Storage & DelegatingPasswordEncoder](https://docs.spring.io/spring-security/reference/6.4/features/authentication/password-storage.html)
- [Spring Security 6.4 · OAuth 2.0 Resource Server JWT](https://docs.spring.io/spring-security/reference/6.4/servlet/oauth2/resource-server/jwt.html)
- [Spring Security 6.4 · Cross Site Request Forgery (CSRF)](https://docs.spring.io/spring-security/reference/6.4/servlet/exploits/csrf.html)
