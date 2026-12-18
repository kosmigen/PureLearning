# Jackson 与参数校验

Web 接口与消息消费者接收的外部数据通常是 JSON 文本，而业务代码操作的是强类型的 Java 对象或 `record`。本文以 **JDK 21**、**Jackson 2.18.x** 与 **Jakarta Bean Validation 3.0（Hibernate Validator 8.x / Spring Boot 3.4 基准）** 为范围，系统梳理 JSON 序列化/反序列化、类型安全边界、常用注解、多态反序列化防护以及声明式参数校验的机制与工程实践。

## 数据绑定与约束校验的两阶段边界

把一条 JSON 请求交到业务层之前，程序需要依次经过**反序列化绑定**与**语义约束校验**两个阶段：

1. **反序列化阶段（Jackson）**：词法解析 JSON 文本，按字段映射与类型转换规则构造目标 Java 对象或 `record`。若 JSON 语法错误、字段类型无法转换或缺少必要构造参数，此阶段即抛出 `JsonProcessingException` 子类异常，根本不会产生目标对象。
2. **校验阶段（Jakarta Bean Validation）**：对象成功创建后，校验器读取字段、访问器或容器元素上的约束注解，收集所有违反规则的 `ConstraintViolation` 集合，交由调用方或 Web 层统一转为结构化错误响应。

```mermaid
flowchart LR
    A["JSON 输入文本"] -->|"JsonParser 词法分词"| B["ObjectMapper 类型绑定"]
    B -->|"语法或类型失败"| C["JsonProcessingException"]
    B -->|"构造 Java 对象 / Record"| D["Jakarta Validator 校验"]
    D -->|"违反约束注解"| E["ConstraintViolation 集合"]
    D -->|"全部通过"| F["进入业务处理"]
```

两阶段分离在数值字段的空值区分上表现得最明显。假设上报接口接收阅读次数 `count`，要求“必填且为正整数”：如果字段声明为基本类型 `int`，客户端漏传 `count` 时 Jackson 会默认填入 `0`，下游既无法分辨“漏传”还是“上报了 0”，`@NotNull` 也会失效。DTO 中表示外部输入的可选或必填标量字段，应优先使用包装类型 `Integer` / `Long` 并组合约束注解。

| JSON 中的 `count` | 绑定到 `int` | 绑定到 `Integer` | 注解 `@NotNull @Positive` 的判定结果 |
| :--- | :--- | :--- | :--- |
| `3` | `3` | `3` | 通过 |
| `0` | `0` | `0` | 校验阶段失败：违反 `@Positive` |
| 字段省略或显式 `null` | `0`（除非开启 `FAIL_ON_NULL_FOR_PRIMITIVES`） | `null` | 校验阶段失败：违反 `@NotNull` |
| `"many"` | 绑定阶段抛 `InvalidFormatException` | 绑定阶段抛 `InvalidFormatException` | 未进入校验阶段 |
| `"3"`（字符串数字） | 默认强转为 `3` | 默认强转为 `3` | 默认通过；关闭字符串强转后在绑定阶段失败 |

除 `@NotNull`、`@NotEmpty`、`@NotBlank` 外，Jakarta Bean Validation 的绝大多数内置约束（如 `@Positive`、`@Min`、`@Size`、`@Pattern`）在值为 `null` 时均判定为合法。缺少 `@NotNull` 会让漏传字段静默通过校验。

## `ObjectMapper` 架构、线程安全与复用

### 内部结构与线程安全前提

`ObjectMapper` 是重对象，内部封装了三类共享基础设施：

- **`JsonFactory` 与 `BufferRecycler`**：负责底层字符/字节流读取与写出，通过缓冲回收池减少高频序列化时的数组分配。
- **`SerializerCache` 与 `DeserializerCache`**：缓存每个目标类经过反射分析、泛型解析和注解扫描后生成的 `JsonSerializer` / `JsonDeserializer` 实例。首次处理某个类耗时较高，后续复用直接命中缓存。
- **`SerializationConfig` 与 `DeserializationConfig`**：保存所有序列化与反序列化特性开关、模块注册表、混入（MixIn）映射与日期格式配置。

因此，**不能在每次 HTTP 请求或循环体内 `new ObjectMapper()`**。反复新建实例会丢失全部反射与编解码器缓存，引发明显的 CPU 毛刺与年轻代 GC 压力。

另一方面，`ObjectMapper` 的线程安全有一个严格前提：**所有配置必须在首次并发读写之前完成，运行期间不再修改实例状态**。Jackson 的序列化与反序列化执行路径均为每次调用创建独立的上下文，读写缓存本身线程安全；但如果在多线程运行期间调用 `mapper.configure(...)`、`mapper.registerModule(...)` 或 `mapper.setDateFormat(new SimpleDateFormat(...))`（`SimpleDateFormat` 本身非线程安全），就会引入竞态条件或不可预测的格式化错误。

### `JsonMapper.builder()` 与轻量读写器

Jackson 2.10+ 提供了不可变风格的 `JsonMapper.builder()`。初始化阶段一次性声明模块、特性和强转策略后构建单例；局部接口需要不同输出格式（例如美化缩进、特定 `JsonView` 或临时覆盖某项特性）时，应从共享实例派生轻量的无状态 `ObjectReader` / `ObjectWriter`，或通过 `mapper.copy()` 独立配置，而不是改动全局单例。

以下示例演示独立项目所需 Maven 依赖（版本与 Spring Boot 3.4 生态对齐）及线程安全的 `ObjectMapper` 配置方式：

```xml title="pom.xml（依赖片段）"
<dependencies>
  <dependency>
    <groupId>com.fasterxml.jackson.core</groupId>
    <artifactId>jackson-databind</artifactId>
    <version>2.18.2</version>
  </dependency>
  <dependency>
    <groupId>com.fasterxml.jackson.datatype</groupId>
    <artifactId>jackson-datatype-jsr310</artifactId>
    <version>2.18.2</version>
  </dependency>
  <dependency>
    <groupId>org.hibernate.validator</groupId>
    <artifactId>hibernate-validator</artifactId>
    <version>8.0.2.Final</version>
  </dependency>
  <!-- Jakarta Expression Language 实现，用于解析校验消息模板中的参数插值 -->
  <dependency>
    <groupId>org.glassfish.expressly</groupId>
    <artifactId>expressly</artifactId>
    <version>5.0.0</version>
    <scope>runtime</scope>
  </dependency>
</dependencies>
```

```java title="JsonConfig.java"
import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.ObjectWriter;
import com.fasterxml.jackson.databind.SerializationFeature;
import com.fasterxml.jackson.databind.cfg.CoercionAction;
import com.fasterxml.jackson.databind.cfg.CoercionInputShape;
import com.fasterxml.jackson.databind.json.JsonMapper;
import com.fasterxml.jackson.databind.type.LogicalType;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;

public final class JsonConfig {
    private static final ObjectMapper SHARED_MAPPER = buildMapper();
    private static final ObjectWriter PRETTY_WRITER = SHARED_MAPPER.writerWithDefaultPrettyPrinter();

    private JsonConfig() {}

    private static ObjectMapper buildMapper() {
        ObjectMapper mapper = JsonMapper.builder()
                .addModule(new JavaTimeModule())
                // 日期输出为 ISO-8601 字符串而非时间戳数组
                .disable(SerializationFeature.WRITE_DATES_AS_TIMESTAMPS)
                // 对未知字段默认容忍，降低上下游滚动发布耦合
                .disable(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES)
                // 避免基本类型字段在收到 null 时静默变为 0 / false
                .enable(DeserializationFeature.FAIL_ON_NULL_FOR_PRIMITIVES)
                // 序列化时省略 null 字段
                .serializationInclusion(JsonInclude.Include.NON_NULL)
                .build();

        // 严格类型约束：禁止将 JSON 字符串或浮点数隐式强转为整数
        mapper.coercionConfigFor(LogicalType.Integer)
                .setCoercion(CoercionInputShape.String, CoercionAction.Fail)
                .setCoercion(CoercionInputShape.Float, CoercionAction.Fail);
        return mapper;
    }

    public static ObjectMapper shared() {
        return SHARED_MAPPER;
    }

    public static ObjectWriter prettyWriter() {
        return PRETTY_WRITER;
    }
}
```

在 Spring Boot 3.4 中，框架已经自动装配了单例 `ObjectMapper`（默认注册 `JavaTimeModule`、`ParameterNamesModule` 等模块并关闭 `FAIL_ON_UNKNOWN_PROPERTIES`）。如需全局调整，优先注入 `Jackson2ObjectMapperBuilderCustomizer` Bean 或使用 `spring.jackson.*` 属性，避免手动声明 `@Bean ObjectMapper` 覆盖掉 Spring Boot 的默认模块装配。

### 常用全局开关与 `CoercionConfig` 对照

| 配置项 | 默认值 | 作用说明与取舍 |
| :--- | :--- | :--- |
| `DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES` | 原生 `true`（Spring Boot 改为 `false`） | 遇到 DTO 未定义字段是否抛 `UnrecognizedPropertyException`。对外开放 API 或灰度发布场景多设为 `false`；内部严格协议可设为 `true` |
| `SerializationFeature.WRITE_DATES_AS_TIMESTAMPS` | 原生 `true`（Spring Boot 改为 `false`） | 关闭后 `Instant` / `LocalDateTime` 输出为 ISO-8601 字符串，而非毫秒浮点数或整型数组 `[2026, 12, 18]` |
| `DeserializationFeature.FAIL_ON_NULL_FOR_PRIMITIVES` | `false` | 开启后 JSON 传 `null` 给 `int`/`boolean` 等基本类型字段时立即报错，防止误落默认值 `0`/`false` |
| `DeserializationFeature.USE_BIG_DECIMAL_FOR_FLOATS` | `false` | 将无明确目标类型的 JSON 浮点数绑定为 `BigDecimal` 而非 `Double`，避免金额精度损失 |
| `CoercionConfig`（`LogicalType` 级别） | 宽松强转 | 精细控制是否允许 `"123"` 转 `Integer`、`""` 转 `null`、浮点截断转整型，比全局开关更安全 |

## 常用注解与模型映射控制

注解允许在单个类或字段维度覆盖全局 `ObjectMapper` 行为。下表汇总工程中最常用的 Jackson 注解及其生效方向：

| 注解 | 生效阶段 | 核心用途与典型参数 |
| :--- | :--- | :--- |
| `@JsonProperty` | 序列化 + 反序列化 | 重命名 JSON 字段；通过 `access = Access.WRITE_ONLY`（如密码仅反序列化不输出）或 `READ_ONLY` 控制单向可见 |
| `@JsonAlias` | 仅反序列化 | 为字段声明一个或多个历史别名（如 `@JsonAlias({"views", "pv"})`），兼容老客户端输入，输出统一使用主字段名 |
| `@JsonIgnore` | 序列化 + 反序列化 | 忽略单个字段或访问器；若放在 getter/setter 上需注意读写对称性 |
| `@JsonIgnoreProperties` | 类级别 | 批量忽略字段，或用 `ignoreUnknown = true` 在局部 DTO 上忽略未知属性 |
| `@JsonInclude` | 仅序列化 | 控制空值/默认值是否输出：`NON_NULL` 省略 `null`；`NON_ABSENT` 额外省略 `Optional.empty()`；`NON_EMPTY` 再额外省略空字符串与空集合 |
| `@JsonFormat` | 序列化 + 反序列化 | 指定日期时间格式与时区（如 `pattern = "yyyy-MM-dd HH:mm:ss", timezone = "Asia/Shanghai"`），或用 `shape = Shape.STRING` 将长整型/枚举转为字符串 |
| `@JsonValue` | 序列化 + 反序列化 | 标记在枚举或值对象的唯一方法/字段上，序列化时直接输出其返回值（如业务码 `"PAID"`），而非枚举常量名 |
| `@JsonCreator` | 仅反序列化 | 指定反序列化调用的构造器或静态工厂方法（常配合 `@JsonValue` 实现枚举按业务码还原） |
| `@JsonNaming` | 类级别 | 为单个模型指定命名风格，如 `PropertyNamingStrategies.SnakeCaseStrategy.class` |

### 局部更新（PATCH）中的“缺省”与“显式 `null`”

POJO 与 `record` 绑定后，JSON 中“未传该键”与“显式传入 `null`”都会变成 Java 字段的 `null`。在 `PATCH` 局部更新接口中，两者语义不同：未传表示保持原值，显式传 `null` 表示清空字段。遇到这种场景时有两种干净的处理方式：

1. 直接使用树模型 `JsonNode root = mapper.readTree(body)`，通过 `root.has("nickname")` 判断键是否存在、再通过 `root.get("nickname").isNull()` 区分清空与设值；
2. 引入三态包装类型（例如 `jackson-databind-nullable` 提供的 `JsonNullable<T>`），区分 `undefined()`、`of(null)` 和 `of(value)`。

## JDK 21 `Record`、`TypeReference` 与 `JavaTimeModule`

### `Record` 的原生序列化与反序列化

从 Jackson 2.12 开始，框架原生识别 JDK `record` 的规范构造器（Canonical Constructor）与组件访问器，无需无参构造器，也不需要 `getXxx` / `setXxx` 命名。声明在组件上的 `@JsonProperty`、`@JsonAlias`、`@JsonFormat` 以及 Jakarta Validation 注解会自动传播到对应的构造参数与字段上。

`record` 的紧凑构造器会在 Jackson 传入全部组件值构造实例时立即执行，因此可以在其中放轻量的不可变规整逻辑（如字符串 `trim` 或防御性拷贝 `List.copyOf`），把结构化业务校验留给 Jakarta Validation。

### 泛型擦除与 `TypeReference`

由于 Java 泛型在运行期发生类型擦除（参见 [泛型与类型擦除](../02-core-libraries/01-generics-and-type-erasure.md)），直接写 `mapper.readValue(json, List.class)` 时 Jackson 无法得知元素类型，只能把数组里的每个 JSON 对象反序列化为 `LinkedHashMap`。反序列化泛型集合或统一响应包装（如 `ApiResponse<List<ArticleDto>>`）时，必须传入匿名子类 `TypeReference<T>` 或使用 `TypeFactory` 显式构造 `JavaType`：

```java
// 借助匿名子类保留父类字节码签名中的泛型实参
List<ArticleDto> articles = mapper.readValue(json, new TypeReference<List<ArticleDto>>() {});

// 高频动态构造或复用场景可直接缓存 JavaType
JavaType listType = mapper.getTypeFactory()
        .constructCollectionType(List.class, ArticleDto.class);
List<ArticleDto> cachedRead = mapper.readValue(json, listType);
```

### `JavaTimeModule` 与时区边界

`jackson-databind` 核心包不内置 `java.time.*` 的编解码器。如果只引入 `jackson-databind` 去序列化 `Instant` 或 `LocalDateTime`，会触发 `InvalidDefinitionException: Java 8 date/time type not supported by default`。必须同时完成两件事：

1. 引入 `jackson-datatype-jsr310` 并注册 `new JavaTimeModule()`（或调用 `mapper.findAndRegisterModules()` 自动发现 SPI 模块）；
2. 关闭 `SerializationFeature.WRITE_DATES_AS_TIMESTAMPS`，否则 `LocalDateTime` 会被序列化为 `[2026, 12, 18, 9, 30, 0]` 这样的整数数组，`Instant` 会变成带小数秒的时间戳数字。

在跨时区系统中，对外接口时间优先使用带绝对时间语义的 `Instant` 或 `OffsetDateTime`（参见 [日期时间与正则表达式](../02-core-libraries/05-datetime-and-regex.md)）。若确实要用 `@JsonFormat` 格式化 `Instant` / `Date`，务必显式填写 `timezone` 参数，因为 Jackson 的默认时区为 `UTC` 而非 JVM 所在机器的默认时区。

```java title="ArticlePayloadExample.java"
import com.fasterxml.jackson.annotation.JsonAlias;
import com.fasterxml.jackson.annotation.JsonCreator;
import com.fasterxml.jackson.annotation.JsonFormat;
import com.fasterxml.jackson.annotation.JsonProperty;
import com.fasterxml.jackson.annotation.JsonValue;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.Instant;
import java.time.LocalDate;
import java.util.List;

public class ArticlePayloadExample {

    public enum PublishStatus {
        DRAFT("draft"),
        PUBLISHED("published");

        private final String code;

        PublishStatus(String code) {
            this.code = code;
        }

        @JsonValue
        public String code() {
            return code;
        }

        @JsonCreator
        public static PublishStatus fromCode(String raw) {
            for (PublishStatus value : values()) {
                if (value.code.equalsIgnoreCase(raw)) {
                    return value;
                }
            }
            throw new IllegalArgumentException("未知状态码: " + raw);
        }
    }

    public record ArticleSummary(
            @JsonFormat(shape = JsonFormat.Shape.STRING) long id,
            String title,
            @JsonProperty("viewCount") @JsonAlias("views") Integer viewCount,
            PublishStatus status,
            LocalDate publishDate,
            @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss", timezone = "Asia/Shanghai")
            Instant updatedAt
    ) {}

    public static List<ArticleSummary> parseList(ObjectMapper mapper, String json) throws Exception {
        return mapper.readValue(json, new TypeReference<>() {});
    }
}
```

对于上述 `ArticleSummary` 模型，输入兼容旧字段 `"views"` 的示例 JSON 与重新序列化后的输出格式如下（示例报文，非终端实测输出）：

```json title="示例输入 JSON（兼容旧字段 views）"
[{"id":"9007199254740993","title":"JDK 21 Engineering","views":42,"status":"published","publishDate":"2026-12-18","updatedAt":"2026-12-18 09:30:00"}]
```

```json title="示例输出 JSON（统一使用 viewCount 且 id 保持字符串）"
[{"id":"9007199254740993","title":"JDK 21 Engineering","viewCount":42,"status":"published","publishDate":"2026-12-18","updatedAt":"2026-12-18 09:30:00"}]
```

`id` 加上 `@JsonFormat(shape = JsonFormat.Shape.STRING)` 后以字符串输出，避免超过 IEEE 754 双精度安全整数上限 `2^53 - 1`（`9007199254740991`）的雪花 ID 在浏览器 JavaScript 中发生末位精度丢失。

## 多态类型序列化与反序列化安全

当字段或集合元素声明为接口/抽象基类（如多种支付方式、不同事件载荷）时，JSON 中需要携带判别字段指明具体子类型。

### 显式白名单：配合 JDK 21 `sealed interface`

安全且易演进的做法是使用 `@JsonTypeInfo(use = Id.NAME)` 搭配 `@JsonSubTypes` 显式列出允许的逻辑类型名，不再把 Java 全限定类名暴露给外部报文。在 JDK 21 中，将其与密封接口（参见 [接口、抽象类与密封类型](../01-language-basics/05-interfaces-and-sealed.md)）结合，既能在编译期穷举模式匹配，又能在反序列化期封闭子类型集合：

```java title="PaymentMethod.java"
import com.fasterxml.jackson.annotation.JsonSubTypes;
import com.fasterxml.jackson.annotation.JsonTypeInfo;

@JsonTypeInfo(
        use = JsonTypeInfo.Id.NAME,
        include = JsonTypeInfo.As.PROPERTY,
        property = "type"
)
@JsonSubTypes({
        @JsonSubTypes.Type(value = PaymentMethod.CardPayment.class, name = "card"),
        @JsonSubTypes.Type(value = PaymentMethod.BankTransfer.class, name = "transfer")
})
public sealed interface PaymentMethod permits PaymentMethod.CardPayment, PaymentMethod.BankTransfer {
    record CardPayment(String last4, String network) implements PaymentMethod {}
    record BankTransfer(String iban, String reference) implements PaymentMethod {}
}
```

序列化 `new PaymentMethod.CardPayment("4242", "VISA")` 会产出 `{"type":"card","last4":"4242","network":"VISA"}`。外部报文无法通过篡改 `type` 字段实例化白名单以外的任何类。

### 反序列化安全风险与防护措施

历史上大量高危 Jackson CVE 均源于开启了**基于类名的全局多态反序列化**（如 `Id.CLASS`、`Id.MINIMAL_CLASS` 或已废弃的 `mapper.enableDefaultTyping()`）。当应用反序列化不可信 JSON 时，攻击者可在 `@class` 字段中指定类路径上存在危险构造器或 setter 副作用的类（Gadget Chain），进而触发 JNDI 远程加载或任意代码执行。

生产环境必须遵守三条反序列化安全基线：

1. **禁止对不可信外部输入使用 `Id.CLASS` 或 `enableDefaultTyping()`**，业务协议统一采用 `@JsonTypeInfo(use = Id.NAME)` + `@JsonSubTypes`。
2. **内部缓存/消息场景确需动态类型信息（如 Redis 泛型序列化）时**，改用 `activateDefaultTyping(PolymorphicTypeValidator, ...)` 并显式配置包前缀白名单，绝不使用 `LaissezFaireSubTypeValidator`：

```java
PolymorphicTypeValidator ptv = BasicPolymorphicTypeValidator.builder()
        .allowIfSubType("cn.kosmigen.order.dto.")
        .allowIfSubType("java.util.ArrayList")
        .build();

ObjectMapper cacheMapper = JsonMapper.builder()
        .activateDefaultTyping(ptv, ObjectMapper.DefaultTyping.NON_FINAL)
        .build();
```

3. **限制输入结构规模防止资源耗尽（DoS）**：Jackson 2.15+ 内置了 `StreamReadConstraints`（默认限制嵌套深度 1000、数字长度 1000、单字符串长度 20,000,000 字符），面向公网的网关服务可以通过 `JsonFactory.builder().streamReadConstraints(...)` 进一步收紧嵌套深度与字符串上限。

## Jakarta Bean Validation 核心机制与扩展

### 规范分层、线程安全与反射原型

Jakarta Bean Validation 3.0 定义了 `jakarta.validation.*` 标准 API（Spring Boot 3.x / JDK 21 全面采用 `jakarta.*` 命名空间，不再使用旧的 `javax.validation.*`），Hibernate Validator 8.x 是其参考实现。

与 `ObjectMapper` 类似，`ValidatorFactory` 与 `Validator` 实例**均为线程安全且构建开销较高**。非 Spring 环境下应在应用启动时创建单例 `ValidatorFactory` 并在退出时关闭，切忌每次校验都调用 `Validation.buildDefaultValidatorFactory()`。

在底层实现上，校验引擎启动后通过反射扫描目标类的字段、getter 与 `RecordComponent` 元数据并缓存约束描述符（参见 [反射与注解](../02-core-libraries/07-reflection-and-annotations.md)）。下面用一段不依赖任何第三方库的纯 JDK 21 程序，演示校验框架读取 `Record` 组件注解并收集违规路径的最小原理：

```java title="RecordConstraintDemo.java"
import java.lang.annotation.ElementType;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;
import java.lang.reflect.RecordComponent;
import java.util.ArrayList;
import java.util.List;

public class RecordConstraintDemo {

    @Retention(RetentionPolicy.RUNTIME)
    @Target(ElementType.RECORD_COMPONENT)
    @interface NotBlank {}

    @Retention(RetentionPolicy.RUNTIME)
    @Target(ElementType.RECORD_COMPONENT)
    @interface Positive {}

    record PageMetric(@NotBlank String path, @Positive Integer count) {}

    static List<String> validate(Record target) throws ReflectiveOperationException {
        List<String> violations = new ArrayList<>();
        for (RecordComponent component : target.getClass().getRecordComponents()) {
            Object value = component.getAccessor().invoke(target);
            String name = component.getName();
            if (component.isAnnotationPresent(NotBlank.class)) {
                if (!(value instanceof String s) || s.isBlank()) {
                    violations.add(name + ": 不能为空白字符串");
                }
            }
            if (component.isAnnotationPresent(Positive.class)) {
                // 遵循 Bean Validation 约定：数值范围约束本身对 null 放行，必填需叠加 @NotNull
                if (value instanceof Number n && n.longValue() <= 0) {
                    violations.add(name + ": 必须为正整数");
                }
            }
        }
        return violations;
    }

    public static void main(String[] args) throws Exception {
        var samples = List.of(
                new PageMetric("/notes/java", 12),
                new PageMetric("   ", 0),
                new PageMetric("/notes/java", null)
        );
        for (PageMetric sample : samples) {
            List<String> errors = validate(sample);
            System.out.println(sample + " -> " + (errors.isEmpty() ? "通过" : errors));
        }
    }
}
```

编译并运行：

```bash
javac RecordConstraintDemo.java && java RecordConstraintDemo
```

```text
PageMetric[path=/notes/java, count=12] -> 通过
PageMetric[path=   , count=0] -> [path: 不能为空白字符串, count: 必须为正整数]
PageMetric[path=/notes/java, count=null] -> 通过
```

输出直观展示了第三条样本中 `count = null` 绕过 `@Positive` 的现象。真实的 Hibernate Validator 在此基础上增加了约束组合、类级别跨字段校验、级联图遍历、分组过滤、元数据缓存与 EL 消息插值。

### 常用约束注解与级联校验

| 类别 | 常用注解 | 适用类型与校验语义 |
| :--- | :--- | :--- |
| 空值与空白 | `@NotNull` / `@Null` | 仅检查引用是否为 `null`（不检查内容） |
| 长度与非空 | `@NotEmpty` | 非 `null` 且长度/元素个数大于 0；**允许纯空白字符串 `"   "`** |
| 非空白文本 | `@NotBlank` | 仅适用于 `CharSequence`；非 `null` 且 `trim()` 后长度大于 0 |
| 数值边界 | `@Min`、`@Max`、`@DecimalMin`、`@Positive`、`@PositiveOrZero`、`@Digits(integer, fraction)` | 对 `null` 放行；金额精度校验推荐 `@DecimalMin("0.01")` + `@Digits` |
| 集合与文本格式 | `@Size(min, max)`、`@Pattern(regexp)`、`@Email` | 限制字符串/集合/数组长度或正则匹配；对 `null` 放行 |
| 日期时间 | `@Past`、`@PastOrPresent`、`@Future`、`@FutureOrPresent` | 支持 `java.time.*`（基于 `ClockProvider`，单元测试可替换固定时钟） |
| 级联与容器元素 | `@Valid` | 触发嵌套对象及容器内部元素的递归校验 |

批处理请求或嵌套订单结构中，校验“集合本身”与校验“集合元素”相互独立。Java 8+ 支持在泛型类型实参位置书写注解，例如：

```java
public record BatchImportRequest(
        @NotBlank String source,
        @NotEmpty @Size(max = 500)
        List<@NotNull @Valid OrderLine> lines
) {}
```

上述声明同时约束：`lines` 本身不能为 `null` 且元素个数在 `1..500` 之间；列表内每个元素都不能为 `null`；每个 `OrderLine` 内部声明的约束也会递归执行，违规路径会自动表现为 `lines[2].quantity` 这样的索引形式。

### 分组校验与 `@GroupSequence`

当同一个 DTO 复用于“新建”和“更新”接口时，字段约束往往不同（如新建时 `id` 必须为 `null`，更新时 `id` 必填）。可以定义空标记接口作为校验分组：

```java title="UserCommand.java"
import jakarta.validation.GroupSequence;
import jakarta.validation.constraints.Email;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Null;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.groups.Default;

public class UserCommand {
    public interface OnCreate extends Default {}
    public interface OnUpdate extends Default {}

    public interface BasicCheck {}
    public interface FormatCheck {}

    // 按顺序执行：BasicCheck 全部通过后才执行 FormatCheck，避免空值或超长文本触发昂贵正则
    @GroupSequence({BasicCheck.class, FormatCheck.class})
    public interface OrderedCheck {}

    public record Request(
            @Null(groups = OnCreate.class, message = "创建时不能指定 ID")
            @NotNull(groups = OnUpdate.class, message = "更新时必须提供 ID")
            Long id,

            @NotBlank(groups = {Default.class, BasicCheck.class})
            String username,

            @NotBlank(groups = BasicCheck.class)
            @Email(groups = FormatCheck.class)
            @Pattern(regexp = "^[a-zA-Z0-9._%+-]+@company\\.com$", groups = FormatCheck.class)
            String corporateEmail
    ) {}
}
```

这里有两个关键细节：

- `OnCreate` 继承 `Default` 后，调用 `validator.validate(req, OnCreate.class)` 时不仅会检查 `groups = OnCreate.class` 的约束，也会一并执行所有未显式声明 `groups` 的默认约束；如果未继承 `Default`，则必须同时传入 `OnCreate.class, Default.class`。
- 在 Spring MVC 控制器中，标准注解 `@Valid` 不支持指定分组，需要改用 Spring 提供的 `@Validated(UserCommand.OnUpdate.class)`（控制器全局异常映射详见 [Spring MVC 与 REST API](../spring-boot/03-spring-mvc-and-rest-api.md)）。

### 自定义 `ConstraintValidator`（单字段与跨字段校验）

当内置注解无法表达业务规则（例如起止日期合法性 `startDate <= endDate`，或者多个字段的互斥条件）时，可以定义类级别约束注解与对应的 `ConstraintValidator`：

```java title="DateRangeValid.java"
import jakarta.validation.Constraint;
import jakarta.validation.Payload;
import java.lang.annotation.*;

@Documented
@Constraint(validatedBy = DateRangeValidator.class)
@Target({ElementType.TYPE, ElementType.ANNOTATION_TYPE})
@Retention(RetentionPolicy.RUNTIME)
public @interface DateRangeValid {
    String message() default "结束日期不能早于开始日期";
    Class<?>[] groups() default {};
    Class<? extends Payload>[] payload() default {};
    int maxSpanDays() default 365;
}
```

```java title="DateRangeValidator.java"
import jakarta.validation.ConstraintValidator;
import jakarta.validation.ConstraintValidatorContext;
import jakarta.validation.constraints.NotNull;
import java.time.LocalDate;
import java.time.temporal.ChronoUnit;

@DateRangeValid(maxSpanDays = 90)
record ReportQuery(@NotNull LocalDate startDate, @NotNull LocalDate endDate) {}

public class DateRangeValidator implements ConstraintValidator<DateRangeValid, ReportQuery> {
    private int maxSpanDays;

    @Override
    public void initialize(DateRangeValid annotation) {
        // 仅缓存不可变的注解配置，切忌保存任何请求级可变状态
        this.maxSpanDays = annotation.maxSpanDays();
    }

    @Override
    public boolean isValid(ReportQuery value, ConstraintValidatorContext context) {
        if (value == null || value.startDate() == null || value.endDate() == null) {
            // 空值交由字段级 @NotNull 负责，避免重复报错
            return true;
        }
        String error = null;
        if (value.endDate().isBefore(value.startDate())) {
            error = "结束日期不能早于开始日期";
        } else if (ChronoUnit.DAYS.between(value.startDate(), value.endDate()) > maxSpanDays) {
            error = "查询跨度不能超过 " + maxSpanDays + " 天";
        }
        if (error != null) {
            context.disableDefaultConstraintViolation();
            context.buildConstraintViolationWithTemplate(error)
                    .addPropertyNode("endDate")
                    .addConstraintViolation();
            return false;
        }
        return true;
    }
}
```

通过 `disableDefaultConstraintViolation()` 并将违规节点挂到 `endDate` 属性上，前端可以直接按字段名定位错误提示，而不必解析顶层对象级错误。

> 在自定义消息插值时，切勿把用户输入的原始字符串直接拼进 `buildConstraintViolationWithTemplate(userInput)`，因为校验器默认会使用 EL 引擎求值消息模板中的 `${...}` 表达式，直接拼接用户输入会导致表达式注入（EL Injection）。动态参数应通过 `HibernateConstraintValidatorContext.addMessageParameter(...)` 安全传入。

## 边界与工程实践取舍

1. **DTO 拆分优先于复杂分组**：当创建、更新与部分修补接口的字段集合差异较大时，直接定义独立的请求 `record`（如 `CreateOrderRequest`、`UpdateOrderAddressRequest`）通常比在同一个大类上叠加四五个分组注解更清晰、更难误放字段。
2. **明确校验分层，不在 `ConstraintValidator` 中塞入慢 IO**：参数校验层只处理无外部状态依赖的格式、范围和对象内跨字段不变式；涉及数据库唯一性检查、账户余额或远程库存查询的业务规则应放在应用服务层（配合事务与数据库唯一索引兜底），避免在校验阶段隐藏隐式数据库连接和并发竞态。
3. **区分全量错误收集与快速失败（`failFast`）**：面向交互式表单的 REST 接口保持默认的“全量校验”，一次性返回所有字段错误以减少用户往返；面向高吞吐内部网关或批处理过滤的场景，可以在构造 `ValidatorFactory` 时通过 Hibernate Validator 开启 `failFast(true)` 遇到首个违规即终止。
4. **金额与大整数精度防线**：涉及金融金额的字段统一使用 `BigDecimal` 并在反序列化时避免经由 `double` 中转；超过 `2^53 - 1` 的雪花 `long` ID 对外返回前端时统一转为字符串输出。

## 习题

??? question "习题 1：`ObjectMapper` 并发修改配置的风险与改造"

    某服务在工具类中缓存了一个静态 `ObjectMapper` 单例，导出报表接口为了输出美化格式和带中文日期格式，在请求处理线程内写出了以下代码：

    ```java
    public String exportJson(Report report) throws JsonProcessingException {
        ObjectMapper mapper = JsonHolder.MAPPER;
        mapper.enable(SerializationFeature.INDENT_OUTPUT);
        mapper.setDateFormat(new SimpleDateFormat("yyyy-MM-dd HH:mm:ss"));
        return mapper.writeValueAsString(report);
    }
    ```

    指出这段代码在并发环境下存在的两个问题，并给出线程安全的改法。

    ??? note "参考解答"

        1. **两个并发问题**：
           - **污染全局配置**：`mapper.enable(SerializationFeature.INDENT_OUTPUT)` 和 `mapper.setDateFormat(...)` 直接修改了全局单例的 `SerializationConfig`，导致同一进程内其他所有 API 响应也变成缩进输出和自定义日期格式，并可能与并发读操作产生可见性竞态。
           - **`SimpleDateFormat` 非线程安全**：`SimpleDateFormat` 内部维护可变的 `Calendar` 字段；即使 Jackson 在部分场景会克隆传入的 `DateFormat`，在每次请求中重复调用 `setDateFormat` 修改共享配置依然存在线程安全隐患且破坏配置不可变前提。
        2. **线程安全改法**：
           - 优先在模型字段上使用 `java.time.*`（配合 `JavaTimeModule`）和 `@JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss", timezone = "Asia/Shanghai")`；
           - 需要局部美化输出时，使用不可变、线程安全的 `ObjectWriter`（初始化时派生并复用）：

        ```java
        private static final ObjectWriter REPORT_WRITER = JsonHolder.MAPPER
                .writerWithDefaultPrettyPrinter();

        public String exportJson(Report report) throws JsonProcessingException {
            return REPORT_WRITER.writeValueAsString(report);
        }
        ```

??? question "习题 2：级联校验与约束注解对 `null` / 空白字符的行为判定"

    给定如下 `record` 定义：

    ```java
    record Item(@NotBlank String sku, @Positive Integer qty) {}

    record BatchRequest(
            @NotEmpty String requestId,
            @NotEmpty List<@NotNull @Valid Item> items
    ) {}
    ```

    判断下面四条 JSON 经过默认配置的 Jackson 反序列化与 Jakarta Bean Validation 校验后的具体结果（绑定失败、校验通过还是违反哪些约束）：

    1. `{"requestId": "   ", "items": [{"sku": "A1", "qty": 2}]}`
    2. `{"requestId": "req-1", "items": [{"sku": "A1"}]}`
    3. `{"requestId": "req-2", "items": [null]}`
    4. `{"requestId": "req-3", "items": [{"sku": "A1", "qty": "two"}]}`

    ??? note "参考解答"

        1. **校验通过**。`requestId` 使用的是 `@NotEmpty` 而不是 `@NotBlank`，长度为 3 的纯空格字符串满足 `@NotEmpty`；若要拒绝纯空白字符，应改为 `@NotBlank`。
        2. **校验通过**。`qty` 省略后 Jackson 绑定为 `null`，而 `@Positive` 对 `null` 默认放行；若业务要求 `qty` 必填，必须叠加 `@NotNull`。
        3. **校验阶段失败**。外层 `items` 非空满足 `@NotEmpty`，但容器类型参数上的 `@NotNull` 检查出第 0 个元素为 `null`，产生路径为 `items[0]` 的约束违规。
        4. **反序列化绑定阶段失败**。`"two"` 无法转换为 `Integer`，Jackson 在 `readValue` 时即抛出 `InvalidFormatException`，根本不会进入 Jakarta Validation 阶段。

??? question "习题 3：多态反序列化安全隐患与密封类型改造"

    某支付回调处理器为了反序列化多种通知对象，对接收公网回调的 `ObjectMapper` 配置了：

    ```java
    mapper.activateDefaultTyping(
            LaissezFaireSubTypeValidator.instance,
            ObjectMapper.DefaultTyping.NON_FINAL
    );
    ```

    并在基类上不做任何子类型限制。请说明该配置存在的安全漏洞原理，并写出在 JDK 21 下兼顾多态建模与安全性的改造思路。

    ??? note "参考解答"

        1. **漏洞原理**：`LaissezFaireSubTypeValidator.instance` 允许反序列化类路径上的任意非 final 类，结合 `DefaultTyping.NON_FINAL` 后，攻击者可以在公网 JSON 报文中注入任意带类名的数组/属性结构（指向依赖库中带有危险构造器、setter 或反序列化副作用的 Gadget 类），绕过业务基类约束触发远程代码执行或敏感资源访问。
        2. **JDK 21 安全改造思路**：
           - 立即移除面向公网 `ObjectMapper` 的 `activateDefaultTyping` 配置；
           - 将回调模型定义为 `sealed interface CallbackEvent permits ...`，明确枚举全部合法子类型；
           - 在基接口上使用 `@JsonTypeInfo(use = JsonTypeInfo.Id.NAME, include = JsonTypeInfo.As.PROPERTY, property = "eventType")` 与 `@JsonSubTypes` 绑定逻辑名称到具体 `record` 实现类；
           - 结合 `StreamReadConstraints` 限制请求 JSON 的最大嵌套深度与单字段长度，并配合回调签名验签确认消息来源可信。

## 参考资料

- [FasterXML Jackson Databind Documentation](https://github.com/FasterXML/jackson-databind)
- [FasterXML Jackson Polymorphic Deserialization & Security Guide](https://github.com/FasterXML/jackson-databind/wiki/Polymorphic-Deserialization)
- [Jakarta Bean Validation 3.0 Specification](https://jakarta.ee/specifications/bean-validation/3.0/jakarta-bean-validation-spec-3.0.html)
- [Hibernate Validator 8.0 Reference Documentation](https://docs.jboss.org/hibernate/validator/8.0/reference/en-US/html_single/)
- [Spring Boot 3.4 Reference: JSON (Jackson) and Validation](https://docs.spring.io/spring-boot/reference/features/json.html)
