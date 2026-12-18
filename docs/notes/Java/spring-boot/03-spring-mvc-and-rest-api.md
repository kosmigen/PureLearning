# Spring MVC 与 REST API

在 Spring Boot 服务端应用中，外部 HTTP 请求从 TCP 字节流变成强类型的 Java `record`、经过鉴权与参数校验、最终返回标准 JSON 或结构化错误响应，全部由 **Spring Web MVC** 驱动。本文以 **JDK 21**、**Spring Boot 3.4.x**（**Spring Framework 6.2.x**、**Jakarta Servlet 6.0 `jakarta.servlet.*`** 与 **Jakarta Bean Validation 3.0 `jakarta.validation.*`**）为基准，系统梳理 `DispatcherServlet` 完整请求链路、参数绑定与校验、Filter 与 Interceptor 边界、基于 RFC 9457 `ProblemDetail` 的全局异常处理、CORS 跨域以及现代 `RestClient` 声明式 HTTP 调用。

## `DispatcherServlet` 请求分发完整链路

Spring MVC 采用前端控制器（Front Controller）模式：内嵌 Tomcat 收到 HTTP 请求后，先流经 Servlet 容器的 `FilterChain`，再统一交给核心入口 `DispatcherServlet.doDispatch(...)` 协调路由、参数解析、方法调用、消息转换与异常处理。

```mermaid
flowchart TD
    REQ["HTTP 请求到达内嵌 Tomcat"] --> FILTER_IN["Servlet FilterChain 前置逻辑"]
    FILTER_IN --> DS["DispatcherServlet.doDispatch()"]
    DS --> HM["1. HandlerMapping 匹配 HandlerExecutionChain (Handler + Interceptors)"]
    HM --> PRE["2. 正序执行 HandlerInterceptor.preHandle()"]
    PRE -->|"全部返回 true"| HA["3. HandlerAdapter 解析参数、HttpMessageConverter 反序列化并校验"]
    HA --> CTRL["4. 反射调用 @RestController 目标方法"]
    CTRL --> RET["5. HandlerMethodReturnValueHandler + HttpMessageConverter 序列化 JSON"]
    CTRL -->|"或前置参数解析/校验抛出异常"| EX["HandlerExceptionResolver / @RestControllerAdvice 转换为错误响应"]
    RET --> POST["6. 逆序执行 HandlerInterceptor.postHandle()"]
    POST --> AFTER["7. 逆序执行 HandlerInterceptor.afterCompletion()"]
    EX --> AFTER
    AFTER --> FILTER_OUT["Servlet FilterChain 后置清理"]
    FILTER_OUT --> RESP["写回 HTTP 响应"]
```

这条链路中，四个核心策略接口解耦了路由、调用、编解码与错误处理：

| 核心组件接口 | Spring Boot 3.4 常用默认实现 | 职责 |
| :--- | :--- | :--- |
| `HandlerMapping` | `RequestMappingHandlerMapping` | 启动时扫描所有 `@RequestMapping` 映射表，请求到达时根据路径、HTTP 方法、请求头与媒体类型匹配出目标 `HandlerMethod` 及适用的拦截器链 |
| `HandlerAdapter` | `RequestMappingHandlerAdapter` | 屏蔽不同处理器形态差异，协调 `HandlerMethodArgumentResolver`（入参绑定与校验）和 `HandlerMethodReturnValueHandler`（返回值写出） |
| `HttpMessageConverter` | `MappingJackson2HttpMessageConverter`、`StringHttpMessageConverter` | 根据 `Content-Type` 与 `Accept` 头在 HTTP 报文体字节流与 Java 对象之间双向转换（内容协商） |
| `HandlerExceptionResolver` | `ExceptionHandlerExceptionResolver`、`DefaultHandlerExceptionResolver` | 捕获前置参数绑定、校验或控制器内部抛出的异常，路由到 `@RestControllerAdvice` 统一生成 HTTP 错误响应 |

理解这条链路就能立刻解答一个高频困惑：**为什么客户端收到 `400 Bad Request`，调试器却根本进不了 Controller 方法里的断点？** 因为请求体 JSON 词法解析与参数约束校验都发生在第 3 步（`HandlerAdapter` 解析参数阶段），一旦反序列化失败或校验未通过，异常在反射调用第 4 步之前就已经抛出并转入异常处理分支。

## `@RestController` 参数绑定与 Jakarta Validation 校验

`@RestController` 是 `@Controller` 与 `@ResponseBody` 的组合注解，表明该类所有处理方法的返回值均直接交由 `HttpMessageConverter` 写入 HTTP 响应体，而不走 HTML 视图模板解析。

### 常见参数绑定注解与 `ResponseEntity`

| 注解 | 数据来源 | 典型场景与注意点 |
| :--- | :--- | :--- |
| `@PathVariable` | URI 路径模板占位符（如 `/articles/{id}`） | 定位唯一资源；路径值无法转成目标数值类型时抛出 `MethodArgumentTypeMismatchException` |
| `@RequestParam` | URL 查询字符串或表单字段（`?page=1&size=20`） | 默认 `required = true`；分页、筛选参数建议设 `defaultValue` 或允许为 `null` |
| `@RequestHeader` | HTTP 请求头（如 `Idempotency-Key`、`X-Request-Id`） | 传递幂等键、客户端版本等元信息 |
| `@CookieValue` | HTTP Cookie | 读取浏览器端会话或偏好标识 |
| `@RequestBody` | HTTP 请求正文（由 `HttpMessageConverter` 反序列化） | 每个处理器方法最多使用一次（底层输入流默认只能读取一次）；发送方需声明正确 `Content-Type`，否则返回 `415 Unsupported Media Type` |
| `@ModelAttribute` | 表单键值对或查询参数批量绑定到对象 | 适合多条件组合筛选对象，避免方法签名堆砌十几个 `@RequestParam` |

返回数据时，直接返回 Java `record` 默认产出 `200 OK`；若需要遵循 REST 语义返回 `201 Created` 并附带 `Location` 头、返回 `204 No Content` 或追加自定义响应头，应返回 `ResponseEntity<T>`。

### 两阶段校验与 Spring Boot 3.2+ 方法校验异常变化

引入 `spring-boot-starter-validation` 后，请求体和简单参数均可使用 `jakarta.validation.constraints.*` 进行声明式校验（Jackson 反序列化与校验的两阶段边界详见 [Jackson 与参数校验](../04-engineering/04-json-and-validation.md)）：

```xml title="pom.xml（Web 与校验核心依赖）"
<dependencies>
  <dependency>
    <groupId>org.springframework.boot</groupId>
    <artifactId>spring-boot-starter-web</artifactId>
  </dependency>
  <dependency>
    <groupId>org.springframework.boot</groupId>
    <artifactId>spring-boot-starter-validation</artifactId>
  </dependency>
</dependencies>
```

```java title="ArticleController.java"
package cn.kosmigen.reading.web;

import jakarta.validation.Valid;
import jakarta.validation.constraints.*;
import java.net.URI;
import java.util.List;
import org.springframework.http.ResponseEntity;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.servlet.support.ServletUriComponentsBuilder;

@RestController
@RequestMapping("/api/v1/articles")
public class ArticleController {

    public interface CreateGroup {}
    public interface UpdateGroup {}

    public record CreateArticleRequest(
            @NotBlank @Size(max = 120) String title,
            @NotBlank String author,
            @NotNull @Valid List<@NotBlank String> tags
    ) {}

    public record ArticleResponse(long id, String title, String author, int views) {}

    private final ArticleService articleService;

    public ArticleController(ArticleService articleService) {
        this.articleService = articleService;
    }

    // 路径与查询参数上的约束由 Spring MVC 6.1+ 内置校验器自动检查
    @GetMapping("/{id}")
    public ArticleResponse getById(
            @PathVariable @Positive long id,
            @RequestParam(defaultValue = "20") @Min(1) @Max(100) int previewLines) {
        return articleService.findById(id, previewLines);
    }

    @PostMapping
    public ResponseEntity<ArticleResponse> create(
            @Validated(CreateGroup.class) @Valid @RequestBody CreateArticleRequest request) {
        ArticleResponse created = articleService.create(request);
        URI location = ServletUriComponentsBuilder.fromCurrentRequest()
                .path("/{id}")
                .buildAndExpand(created.id())
                .toUri();
        return ResponseEntity.created(location).body(created);
    }
}
```

校验失败时，区分三类不同阶段产生的异常对编写全局异常处理至关重要：

1. **JSON 语法损坏或字段类型无法转换**（如发送 `{` 或 `"count": "abc"`）：Jackson 反序列化失败，抛出 **`HttpMessageNotReadableException`**。
2. **`@RequestBody` 对象内部约束违规**（如 `title` 为空白字符串）：Spring MVC 抛出 **`MethodArgumentNotValidException`**，内部携带每个出错字段名与错误消息的 `FieldError` 列表。
3. **方法直接参数约束违规**（如 `@PathVariable @Positive long id` 收到 `-1`，或 `@RequestParam @Max(100)` 收到 `500`）：从 **Spring Framework 6.1 / Spring Boot 3.2** 起，Spring MVC 原生内置了方法级校验，不再需要在 Controller 类上额外贴 `@Validated` 触发 AOP 代理，校验失败直接抛出 **`HandlerMethodValidationException`**（而 Service 层类上标注 `@Validated` 触发的 AOP 校验仍抛出 `jakarta.validation.ConstraintViolationException`）。

> 使用 `@RequestBody` 接收外部数值必填项时，DTO 字段应使用包装类型 `Integer` / `Long` 并同时叠加 `@NotNull` 与 `@Positive`；若用基本类型 `int`，JSON 漏传该字段会被 Jackson 静默赋值为 `0`。嵌套对象或集合元素校验必须在对应字段或泛型参数上显式补充 `@Valid`。

## `Filter` vs `HandlerInterceptor` 执行顺序与职责边界

在请求到达 Controller 前后织入横切逻辑（链路追踪 ID、编码、鉴权、日志、限流），开发者常在 Servlet `Filter` 与 Spring MVC `HandlerInterceptor` 之间犹豫。两者处于不同的抽象层，形成嵌套的洋葱包裹结构：

```mermaid
flowchart LR
    C["客户端"] -->|"1"| F["Servlet Filter 前置"]
    F -->|"2"| DS["DispatcherServlet"]
    DS -->|"3"| I["Interceptor.preHandle"]
    I -->|"4"| CTRL["Controller"]
    CTRL -->|"5"| I_POST["Interceptor.postHandle"]
    I_POST -->|"6"| I_AFTER["Interceptor.afterCompletion"]
    I_AFTER -->|"7"| F_OUT["Servlet Filter 后置"]
    F_OUT -->|"8"| C
```

| 对比维度 | Servlet `Filter`（`jakarta.servlet.Filter`） | Spring MVC `HandlerInterceptor` |
| :--- | :--- | :--- |
| 所属规范与容器 | Jakarta Servlet 规范，由 Tomcat / Jetty 等 Web 容器调度 | Spring MVC 框架，运行在 `DispatcherServlet` 内部 |
| 拦截范围 | 拦截所有匹配 URL 的 HTTP 请求，包括静态资源、不存在的 404 路径与安全认证端点 | 仅拦截进入 `DispatcherServlet` 且成功匹配到 `HandlerMapping` 的请求 |
| 访问 MVC 上下文 | 只能拿到原生 `HttpServletRequest` / `HttpServletResponse`，不知道最终由哪个 Controller 方法处理 | `preHandle` / `postHandle` / `afterCompletion` 直接传入 `Object handler`（可强转为 `HandlerMethod` 读取方法与类上的自定义注解） |
| 包装请求与响应流 | 可以用 `ContentCachingRequestWrapper` / `ContentCachingResponseWrapper` 替换并缓存读写流 | 无法替换原始 `HttpServletRequest` 引用 |
| 执行保障与推荐基类 | 推荐继承 `OncePerRequestFilter` 避免内部 `FORWARD`/`ERROR` 派发时重复执行，在 `finally` 中可靠释放 `ThreadLocal` / MDC | `postHandle` 在抛出异常或前面拦截器短路时跳过；`afterCompletion` 仅对之前 `preHandle` 返回 `true` 的拦截器逆序触发 |
| 注册与排序 | `FilterRegistrationBean` 指定 `order` 与 `urlPatterns`（或 `@Component` + `@Order`） | 实现 `WebMvcConfigurer.addInterceptors(...)` 按注册顺序或 `.order(...)` 编排 |

下面的纯 JDK 21 独立程序精确模拟了 Filter 与多个 Interceptor 在三种典型路径（正常放行、`preHandle` 短路拦截、Controller 抛异常）下的回调次序：

```java title="FilterInterceptorPipelineDemo.java"
import java.util.ArrayList;
import java.util.List;

public class FilterInterceptorPipelineDemo {

    record HttpRequest(String path, String token) {}

    interface FilterChain {
        void doFilter(HttpRequest request) throws Exception;
    }

    interface ServletFilter {
        void doFilter(HttpRequest request, FilterChain chain) throws Exception;
    }

    interface HandlerInterceptor {
        default boolean preHandle(HttpRequest request) { return true; }
        default void postHandle(HttpRequest request) {}
        default void afterCompletion(HttpRequest request, Exception ex) {}
    }

    @FunctionalInterface
    interface ControllerHandler {
        void handle(HttpRequest request) throws Exception;
    }

    static void dispatch(
            HttpRequest request,
            List<ServletFilter> filters,
            List<HandlerInterceptor> interceptors,
            ControllerHandler controller) {
        // 递归构建 Servlet FilterChain，最内层进入 DispatcherServlet
        FilterChain dispatcher = req -> executeDispatcher(req, interceptors, controller);
        FilterChain head = dispatcher;
        for (int i = filters.size() - 1; i >= 0; i--) {
            ServletFilter current = filters.get(i);
            FilterChain next = head;
            head = req -> current.doFilter(req, next);
        }
        try {
            head.doFilter(request);
        } catch (Exception ex) {
            System.out.println("  [容器兜底捕获] " + ex.getMessage());
        }
    }

    private static void executeDispatcher(
            HttpRequest request,
            List<HandlerInterceptor> interceptors,
            ControllerHandler controller) throws Exception {
        int lastPassedIndex = -1;
        Exception dispatchException = null;
        try {
            // 1. 正序执行 preHandle
            for (int i = 0; i < interceptors.size(); i++) {
                if (!interceptors.get(i).preHandle(request)) {
                    return; // 短路，直接进入 finally 逆序触发已通过拦截器的 afterCompletion
                }
                lastPassedIndex = i;
            }
            // 2. 调用目标 Controller
            controller.handle(request);
            // 3. 仅在无异常时逆序执行 postHandle
            for (int i = interceptors.size() - 1; i >= 0; i--) {
                interceptors.get(i).postHandle(request);
            }
        } catch (Exception ex) {
            dispatchException = ex;
            throw ex;
        } finally {
            // 4. 仅对 preHandle 返回 true 的拦截器逆序执行 afterCompletion
            for (int i = lastPassedIndex; i >= 0; i--) {
                interceptors.get(i).afterCompletion(request, dispatchException);
            }
        }
    }

    public static void main(String[] args) {
        List<ServletFilter> filters = List.of(
                (req, chain) -> {
                    System.out.println("  [Filter-TraceId] 进入，绑定 MDC");
                    try {
                        chain.doFilter(req);
                    } finally {
                        System.out.println("  [Filter-TraceId] 退出，清理 MDC");
                    }
                }
        );

        List<HandlerInterceptor> interceptors = new ArrayList<>();
        interceptors.add(new HandlerInterceptor() {
            @Override public boolean preHandle(HttpRequest r) {
                System.out.println("  [Interceptor-1-Log] preHandle -> true");
                return true;
            }
            @Override public void postHandle(HttpRequest r) {
                System.out.println("  [Interceptor-1-Log] postHandle");
            }
            @Override public void afterCompletion(HttpRequest r, Exception ex) {
                System.out.println("  [Interceptor-1-Log] afterCompletion (ex=" + (ex == null ? "none" : ex.getMessage()) + ")");
            }
        });
        interceptors.add(new HandlerInterceptor() {
            @Override public boolean preHandle(HttpRequest r) {
                boolean allowed = "valid-token".equals(r.token());
                System.out.println("  [Interceptor-2-Auth] preHandle -> " + allowed);
                return allowed;
            }
            @Override public void postHandle(HttpRequest r) {
                System.out.println("  [Interceptor-2-Auth] postHandle");
            }
            @Override public void afterCompletion(HttpRequest r, Exception ex) {
                System.out.println("  [Interceptor-2-Auth] afterCompletion");
            }
        });

        ControllerHandler controller = req -> {
            System.out.println("  [Controller] 处理 " + req.path());
            if ("/articles/fail".equals(req.path())) {
                throw new IllegalStateException("数据库超时");
            }
        };

        System.out.println("=== 场景 1：正常放行 ===");
        dispatch(new HttpRequest("/articles/7", "valid-token"), filters, interceptors, controller);

        System.out.println("\n=== 场景 2：Interceptor-2 preHandle 返回 false 短路 ===");
        dispatch(new HttpRequest("/articles/7", "bad-token"), filters, interceptors, controller);

        System.out.println("\n=== 场景 3：Controller 抛出异常 ===");
        dispatch(new HttpRequest("/articles/fail", "valid-token"), filters, interceptors, controller);
    }
}
```

**输出**

```text
=== 场景 1：正常放行 ===
  [Filter-TraceId] 进入，绑定 MDC
  [Interceptor-1-Log] preHandle -> true
  [Interceptor-2-Auth] preHandle -> true
  [Controller] 处理 /articles/7
  [Interceptor-2-Auth] postHandle
  [Interceptor-1-Log] postHandle
  [Interceptor-2-Auth] afterCompletion
  [Interceptor-1-Log] afterCompletion (ex=none)
  [Filter-TraceId] 退出，清理 MDC

=== 场景 2：Interceptor-2 preHandle 返回 false 短路 ===
  [Filter-TraceId] 进入，绑定 MDC
  [Interceptor-1-Log] preHandle -> true
  [Interceptor-2-Auth] preHandle -> false
  [Interceptor-1-Log] afterCompletion (ex=none)
  [Filter-TraceId] 退出，清理 MDC

=== 场景 3：Controller 抛出异常 ===
  [Filter-TraceId] 进入，绑定 MDC
  [Interceptor-1-Log] preHandle -> true
  [Interceptor-2-Auth] preHandle -> true
  [Controller] 处理 /articles/fail
  [Interceptor-2-Auth] afterCompletion
  [Interceptor-1-Log] afterCompletion (ex=数据库超时)
  [Filter-TraceId] 退出，清理 MDC
  [容器兜底捕获] 数据库超时
```

在真实 Spring MVC 中还有一个细节：如果 Controller 抛出的异常已经被 `@RestControllerAdvice`（`HandlerExceptionResolver`）正常捕获并转换成了错误响应，那么后续 `afterCompletion` 收到的 `ex` 参数会是 `null`；只有未被任何异常解析器消化的异常才会传递到 `afterCompletion`。

工程职责分工应尽量清晰：
- **放在 `Filter`（继承 `OncePerRequestFilter`）**：TraceId / MDC 日志上下文初始化与清理（见 [SLF4J、Logback 与 MDC 日志](../04-engineering/03-logging-slf4j-and-logback.md)）、字符编码、CORS 预检处理、Spring Security 安全认证过滤链，以及需要重复读取请求体的包装器。
- **放在 `HandlerInterceptor`**：需要检查控制器方法或类上自定义注解的逻辑（如接口版本检查、业务租户上下文校验、基于方法维度的审计或限流计数）。

## `@RestControllerAdvice` 全局异常处理与 RFC 9457 `ProblemDetail`

如果不做统一异常拦截，Spring Boot 默认将未捕获异常转发到 `/error` 端点，且容易因环境配置差异泄露内部异常类名或堆栈信息，前端与调用方也很难编写一致的错误处理逻辑。

### RFC 9457 `ProblemDetail` 规范

Spring Framework 6 与 Spring Boot 3 原生支持 **RFC 9457**（原 RFC 7807）HTTP API 错误详情标准，响应的 `Content-Type` 为 `application/problem+json`，约定五个标准成员并支持任意扩展属性：

| 字段 | 类型 | 含义 |
| :--- | :--- | :--- |
| `type` | URI 字符串 | 标识具体错误类型的稳定参考地址（默认 `about:blank`） |
| `title` | 字符串 | 面向人类的简短错误摘要（同类错误通常保持不变） |
| `status` | 整数 | 与 HTTP 响应一致的状态码（如 `400`、`404`、`409`） |
| `detail` | 字符串 | 针对本次具体请求的错误说明，不暴露内部 SQL 或代码栈 |
| `instance` | URI 字符串 | 本次出错请求的资源路径（Spring 默认填充请求 URI） |
| 扩展属性 | 任意 JSON | 如 `code`（业务错误码）、`errors`（字段校验错误数组）、`traceId`（排障追踪号） |

在 `application.yml` 中配置 `spring.mvc.problemdetails.enabled: true` 后，Spring MVC 自身抛出的标准异常（400、404、405、415 等）会自动按 `ProblemDetail` 格式输出。

### 生产级 `@RestControllerAdvice` 实现

将全局异常处理器继承自 `ResponseEntityExceptionHandler` 可以复用 Spring MVC 对所有内置异常（如 `HttpMediaTypeNotSupportedException`、`MissingServletRequestParameterException`）的标准 RFC 9457 处理，只需按需覆写特定异常并补充业务异常与兜底处理：

```java title="GlobalExceptionHandler.java"
package cn.kosmigen.reading.web;

import java.net.URI;
import java.util.List;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.slf4j.MDC;
import org.springframework.http.*;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.context.request.WebRequest;
import org.springframework.web.method.annotation.HandlerMethodValidationException;
import org.springframework.web.servlet.mvc.method.annotation.ResponseEntityExceptionHandler;

@RestControllerAdvice
public class GlobalExceptionHandler extends ResponseEntityExceptionHandler {
    private static final Logger log = LoggerFactory.getLogger(GlobalExceptionHandler.class);

    record FieldViolation(String field, String message) {}

    // 1. 业务领域异常：资源不存在 -> 404
    @ExceptionHandler(ArticleNotFoundException.class)
    public ProblemDetail handleNotFound(ArticleNotFoundException ex) {
        ProblemDetail problem = ProblemDetail.forStatusAndDetail(HttpStatus.NOT_FOUND, ex.getMessage());
        problem.setType(URI.create("https://api.kosmigen.cn/problems/article-not-found"));
        problem.setTitle("文章不存在");
        problem.setProperty("code", "ARTICLE_NOT_FOUND");
        attachTraceId(problem);
        return problem;
    }

    // 2. @RequestBody 对象字段校验失败 -> 400 + 字段明细
    @Override
    protected ResponseEntity<Object> handleMethodArgumentNotValid(
            MethodArgumentNotValidException ex, HttpHeaders headers, HttpStatusCode status, WebRequest request) {
        ProblemDetail problem = ProblemDetail.forStatusAndDetail(HttpStatus.BAD_REQUEST, "请求参数校验未通过");
        problem.setType(URI.create("https://api.kosmigen.cn/problems/validation-failed"));
        problem.setTitle("参数校验失败");
        List<FieldViolation> violations = ex.getBindingResult().getFieldErrors().stream()
                .map(err -> new FieldViolation(err.getField(), err.getDefaultMessage()))
                .toList();
        problem.setProperty("errors", violations);
        attachTraceId(problem);
        return ResponseEntity.status(status).headers(headers).body(problem);
    }

    // 3. Spring MVC 6.1+ 路径/查询参数方法校验失败 -> 400
    @Override
    protected ResponseEntity<Object> handleHandlerMethodValidationException(
            HandlerMethodValidationException ex, HttpHeaders headers, HttpStatusCode status, WebRequest request) {
        ProblemDetail problem = ProblemDetail.forStatusAndDetail(HttpStatus.BAD_REQUEST, "请求路径或查询参数不合法");
        problem.setType(URI.create("https://api.kosmigen.cn/problems/parameter-validation-failed"));
        problem.setTitle("参数校验失败");
        attachTraceId(problem);
        return ResponseEntity.status(status).headers(headers).body(problem);
    }

    // 4. JSON 格式损坏或类型不匹配 -> 400（不透传底层 Jackson 内部堆栈）
    @Override
    protected ResponseEntity<Object> handleHttpMessageNotReadable(
            HttpMessageNotReadableException ex, HttpHeaders headers, HttpStatusCode status, WebRequest request) {
        ProblemDetail problem = ProblemDetail.forStatusAndDetail(HttpStatus.BAD_REQUEST, "请求体 JSON 格式错误或字段类型不匹配");
        problem.setType(URI.create("https://api.kosmigen.cn/problems/malformed-json"));
        problem.setTitle("无法解析请求体");
        attachTraceId(problem);
        return ResponseEntity.status(status).headers(headers).body(problem);
    }

    // 5. 未预期的系统异常兜底 -> 500（服务端记全量堆栈，客户端仅返回脱敏提示与 traceId）
    @ExceptionHandler(Exception.class)
    public ProblemDetail handleUnexpected(Exception ex) {
        log.error("Unhandled server exception", ex);
        ProblemDetail problem = ProblemDetail.forStatusAndDetail(HttpStatus.INTERNAL_SERVER_ERROR, "服务暂时不可用，请稍后重试");
        problem.setType(URI.create("https://api.kosmigen.cn/problems/internal-error"));
        problem.setTitle("系统内部错误");
        attachTraceId(problem);
        return problem;
    }

    private void attachTraceId(ProblemDetail problem) {
        String traceId = MDC.get("traceId");
        if (traceId != null && !traceId.isBlank()) {
            problem.setProperty("traceId", traceId);
        }
    }
}
```

当客户端提交空白 `title` 时，接口返回 HTTP `400 Bad Request` 与 `Content-Type: application/problem+json`，响应体格式示例：

```json
{
  "type": "https://api.kosmigen.cn/problems/validation-failed",
  "title": "参数校验失败",
  "status": 400,
  "detail": "请求参数校验未通过",
  "instance": "/api/v1/articles",
  "errors": [
    { "field": "title", "message": "must not be blank" }
  ],
  "traceId": "9f8c2a1b4d7e"
}
```

## CORS 跨域配置与 `RestClient` 声明式 HTTP 调用

### CORS 跨域与预检请求

浏览器的同源策略要求协议、域名、端口完全一致，否则前端 JavaScript 无法读取跨源响应。当请求携带 `Authorization`、`Content-Type: application/json` 或使用 `PUT` / `DELETE` 方法时，浏览器会先发送一个 `OPTIONS` **预检请求（Preflight）**，询问服务端是否允许该来源、方法与请求头。

Spring Boot 中配置 CORS 有三个层级：
1. **`@CrossOrigin`**：标注在单个 Controller 类或方法上，只适合局部临时放行。
2. **`WebMvcConfigurer.addCorsMappings(...)`**：全局 MVC 路由级配置，但在引入 Spring Security 后容易因为执行顺序靠后而失效。
3. **`CorsConfigurationSource` Bean（生产推荐）**：既可由 Spring MVC 复用，也能直接对接 [Spring Security](05-security-and-auth.md) 的 `http.cors(Customizer.withDefaults())`，确保安全链在认证拦截之前先通过 `CorsFilter` 放行合法的 `OPTIONS` 预检请求。

```java title="CorsConfig.java"
package cn.kosmigen.reading.config;

import java.time.Duration;
import java.util.List;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.cors.CorsConfiguration;
import org.springframework.web.cors.CorsConfigurationSource;
import org.springframework.web.cors.UrlBasedCorsConfigurationSource;

@Configuration(proxyBeanMethods = false)
public class CorsConfig {

    @Bean
    public CorsConfigurationSource corsConfigurationSource() {
        CorsConfiguration config = new CorsConfiguration();
        // 允许携带 Cookie 或 Authorization 凭据时，绝不能设置 allowedOrigins("*")
        config.setAllowedOrigins(List.of("https://app.kosmigen.cn", "http://localhost:5173"));
        config.setAllowedMethods(List.of("GET", "POST", "PUT", "DELETE", "OPTIONS"));
        config.setAllowedHeaders(List.of("Authorization", "Content-Type", "X-Request-Id"));
        config.setExposedHeaders(List.of("Location", "X-Trace-Id"));
        config.setAllowCredentials(true);
        config.setMaxAge(Duration.ofHours(1));

        UrlBasedCorsConfigurationSource source = new UrlBasedCorsConfigurationSource();
        source.registerCorsConfiguration("/api/**", config);
        return source;
    }
}
```

如果 `allowCredentials` 设为 `true` 同时把 `allowedOrigins` 配成 `"*"`，Spring 会直接抛出 `IllegalArgumentException`（浏览器 CORS 规范同样禁止该组合）；若确实需要通配子域名，应使用 `setAllowedOriginPatterns(List.of("https://*.kosmigen.cn"))`。

### `RestClient` 与 `@HttpExchange` 声明式 HTTP 客户端

在 Spring Boot 3.2+（Spring Framework 6.1+）中，官方推出了现代同步流畅客户端 **`RestClient`**，用于替代处于维护模式的 `RestTemplate`。在 JDK 21 虚拟线程环境下，开发者无需为了高并发外调被迫引入 `spring-boot-starter-webflux` 改写响应式代码，使用 `RestClient` 即可保持同步代码的清晰可读与高吞吐。

| HTTP 客户端 | 编程模型 | 所属依赖 | 工程选型定位 |
| :--- | :--- | :--- | :--- |
| `RestClient`（Spring 6.1+） | 同步阻塞、流畅链式 API | `spring-boot-starter-web` 内置 | **Spring Boot 3.4 同步微服务调用首选**，天然配合虚拟线程与 `HttpServiceProxyFactory` |
| `RestTemplate` | 同步阻塞、重载方法繁杂 | `spring-boot-starter-web`（维护模式） | 仅维护历史存量代码，新项目不推荐 |
| `WebClient` | 非阻塞响应式（Reactor `Mono` / `Flux`） | `spring-boot-starter-webflux` | 全栈响应式服务或需要背压/流式 SSE 推送的场景 |
| JDK `java.net.http.HttpClient` | 原生同步/异步 | JDK 11+ 标准库（见 [网络编程与 HttpClient](../02-core-libraries/06-networking-and-http.md)） | 无 Spring 依赖的基础库，或作为 `RestClient` 的底层传输引擎 |

推荐注入 Spring Boot 自动配置好的 `RestClient.Builder`（它已预装 Jackson 转换器与 Micrometer 链路追踪拦截器），显式配置底层连接与读取超时，再通过 `@HttpExchange` 生成声明式客户端接口：

```java title="InventoryClientConfig.java"
package cn.kosmigen.reading.client;

import java.net.http.HttpClient;
import java.time.Duration;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpStatusCode;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.support.RestClientAdapter;
import org.springframework.web.service.annotation.*;
import org.springframework.web.service.invoker.HttpServiceProxyFactory;

record StockResponse(String sku, int available) {}
record ReserveRequest(String orderId, int quantity) {}

@HttpExchange("/api/v1/inventory")
public interface InventoryClient {
    @GetExchange("/{sku}")
    StockResponse getStock(@PathVariable String sku);

    @PostExchange("/{sku}/reserve")
    StockResponse reserve(@PathVariable String sku, @RequestBody ReserveRequest request);
}

@Configuration(proxyBeanMethods = false)
public class InventoryClientConfig {

    @Bean
    public InventoryClient inventoryClient(RestClient.Builder builder) {
        HttpClient jdkClient = HttpClient.newBuilder()
                .connectTimeout(Duration.ofSeconds(2))
                .build();
        JdkClientHttpRequestFactory requestFactory = new JdkClientHttpRequestFactory(jdkClient);
        requestFactory.setReadTimeout(Duration.ofSeconds(5));

        RestClient restClient = builder
                .baseUrl("https://inventory.internal.kosmigen.cn")
                .requestFactory(requestFactory)
                .defaultHeader("X-Client-App", "reading-service")
                .defaultStatusHandler(HttpStatusCode::is5xxServerError, (req, res) -> {
                    throw new UpstreamUnavailableException("库存服务异常: HTTP " + res.getStatusCode().value());
                })
                .build();

        HttpServiceProxyFactory factory = HttpServiceProxyFactory
                .builderFor(RestClientAdapter.create(restClient))
                .build();
        return factory.createClient(InventoryClient.class);
    }
}
```

配置外部 HTTP 客户端时，务必同时设置**连接超时（`connectTimeout`）**与**读取超时（`readTimeout`）**。JDK 原生与部分底层客户端默认没有有限读取超时，一旦下游网络黑洞或进程假死，未设超时的请求将永久占住调用线程与连接资源，引发级联雪崩。

## 习题

??? question "习题 1：四种 4xx 响应对应的分发阶段与异常类型"

    针对本文的 `ArticleController`（包含 `@GetMapping("/{id}") getById(@PathVariable @Positive long id, ...)` 与 `@PostMapping create(@Valid @RequestBody CreateArticleRequest request)`），分别收到以下四个 HTTP 请求，请写出每个请求返回的 HTTP 状态码、触发的 Spring 异常类名，以及是否会进入控制器方法体内部：

    1. `POST /api/v1/articles`，`Content-Type: application/json`，Body 为 `{"title": "Spring",`（缺右花括号）
    2. `POST /api/v1/articles`，`Content-Type: application/json`，Body 为 `{"title": "   ", "author": "Alice", "tags": ["java"]}`
    3. `GET /api/v1/articles/-5`
    4. `POST /api/v1/articles`，`Content-Type: text/plain`，Body 为 `{"title": "Spring", "author": "Alice", "tags": ["java"]}`

    ??? note "参考解答"

        四个请求都**不会进入**控制器方法体内部：

        1. **`400 Bad Request` / `HttpMessageNotReadableException`**：JSON 文本词法不完整，Jackson `MappingJackson2HttpMessageConverter` 在读取请求体阶段直接报错。
        2. **`400 Bad Request` / `MethodArgumentNotValidException`**：反序列化成功构造出 `CreateArticleRequest`，但随后 `@Valid` 触发校验，发现 `title` 违反 `@NotBlank`。
        3. **`400 Bad Request` / `HandlerMethodValidationException`**（Spring Framework 6.1+ / Spring Boot 3.2+ 默认行为）：`-5` 成功绑定为 `long`，但在调用控制器前由内置方法校验器判定违反 `@Positive`（若路径传入 `/articles/abc`，则更早一步在类型转换时抛出 `MethodArgumentTypeMismatchException`）。
        4. **`415 Unsupported Media Type` / `HttpMediaTypeNotSupportedException`**：没有任何 `HttpMessageConverter` 支持将 `text/plain` 转为 `CreateArticleRequest` 对象。

??? question "习题 2：多拦截器短路与异常下的生命周期回调"

    系统注册了一个 `TraceFilter` 和三个依次排序的拦截器 `InterceptorA`、`InterceptorB`、`InterceptorC`。如果某次请求中 `InterceptorA.preHandle` 返回 `true`，`InterceptorB.preHandle` 返回 `false`（直接写出 403 响应），请按精确执行顺序列出此次请求会触发的全部方法。若 `InterceptorA/B/C` 的 `preHandle` 全部返回 `true`，但 Controller 抛出一个被 `@RestControllerAdvice` 捕获并返回 404 的业务异常，那么三个拦截器的 `postHandle` 和 `afterCompletion` 各自会怎样执行？

    ??? note "参考解答"

        - **情况一（`InterceptorB.preHandle` 返回 `false` 短路）**：
          1. `TraceFilter.doFilter`（前置）
          2. `InterceptorA.preHandle`（返回 `true`）
          3. `InterceptorB.preHandle`（返回 `false`，短路，不再执行 `InterceptorC.preHandle` 与 Controller）
          4. `InterceptorA.afterCompletion`（只对此前 `preHandle` 返回 `true` 的拦截器逆序调用，所有 `postHandle` 均跳过，`InterceptorB` 自身的 `afterCompletion` 也不执行）
          5. `TraceFilter.doFilter`（`finally` 后置清理）
        - **情况二（Controller 抛异常并被 `@RestControllerAdvice` 捕获处理）**：
          - 三个拦截器的 `postHandle` **全部跳过不执行**；
          - 三个拦截器的 `afterCompletion` **按逆序执行**（`C -> B -> A`），但由于异常已被 `ExceptionHandlerExceptionResolver` 消化转换为 404 响应，传入 `afterCompletion(req, res, handler, ex)` 的 `ex` 参数为 **`null`**。

??? question "习题 3：引入 Spring Security 后 CORS 预检失败与 `RestClient` 超时改造"

    某前后端分离项目原先在 `WebMvcConfigurer.addCorsMappings` 中配置了允许 `https://app.kosmigen.cn` 携带 Cookie 跨域访问，运行正常。接入 Spring Security 要求接口携带 `Authorization: Bearer ...` 后，浏览器发出 `POST /api/v1/articles` 前的 `OPTIONS` 预检请求开始直接返回 `401 Unauthorized`。请解释原因并说明如何修复；同时说明为何不能把 `allowedOrigins` 设为 `"*"`。

    ??? note "参考解答"

        - **预检返回 401 的原因**：浏览器发出的 `OPTIONS` 预检请求不会携带 `Authorization` 凭据头，而 Spring Security 的过滤器链运行在 Servlet `Filter` 层，执行时机远早于进入 `DispatcherServlet` 后的 `WebMvcConfigurer` CORS 处理。如果未将 CORS 接入 Security 过滤链，预检请求会先被安全过滤器拦截并直接返回 401。
        - **修复方式**：定义全局 `CorsConfigurationSource` Bean，并在 Spring Security 配置中启用 `http.cors(Customizer.withDefaults())`，使 `CorsFilter` 在认证过滤器之前识别并放行合法来源的 `OPTIONS` 预检请求。
        - **为何禁用 `"*"`**：当 `allowCredentials(true)` 时，W3C Fetch / CORS 规范禁止响应头返回 `Access-Control-Allow-Origin: *`，以防止任意恶意第三方网站携带受害者的 Cookie 或凭据跨站读取受保护接口数据。服务端必须显式枚举可信源或通过 `allowedOriginPatterns` 精准限制。

## 参考资料

- [Spring Framework 6.2: Spring Web MVC](https://docs.spring.io/spring-framework/reference/web/webmvc.html)
- [Spring Framework 6.2: Error Responses & RFC 9457 Problem Details](https://docs.spring.io/spring-framework/reference/web/webmvc/mvc-ann-rest-exceptions.html)
- [Spring Framework 6.2: Validation in Spring MVC](https://docs.spring.io/spring-framework/reference/web/webmvc/mvc-controller/ann-validation.html)
- [Spring Framework 6.2: CORS Support](https://docs.spring.io/spring-framework/reference/web/webmvc-cors.html)
- [Spring Framework 6.2: REST Clients (`RestClient` & HTTP Interface)](https://docs.spring.io/spring-framework/reference/integration/rest-clients.html)
- [RFC 9457: Problem Details for HTTP APIs](https://www.rfc-editor.org/rfc/rfc9457.html)
