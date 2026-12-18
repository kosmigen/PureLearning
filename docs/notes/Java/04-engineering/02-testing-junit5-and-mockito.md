# JUnit 5 与 Mockito 测试

只靠手动启动应用点一遍接口，既难以覆盖边界分支，也无法在重构后快速回归。本文以 **JDK 21 LTS**、**JUnit 5（5.11+）**、**Mockito 5（5.14+）** 与 **Spring Boot 3.4.x** 为基准，梳理 JUnit 5 模块化架构、生命周期与断言、参数化测试、Mockito 存根与交互验证、测试替身选型边界，以及 JaCoCo 覆盖率与测试金字塔。

## JUnit 5 模块架构与构建配置

与单体式的 JUnit 4 不同，JUnit 5 采用平台与引擎分离的三层架构，公式表达为 **JUnit 5 = JUnit Platform + JUnit Jupiter + JUnit Vintage**：

- **JUnit Platform**：定义在 JVM 上启动测试框架的底层基础设施，提供 `TestEngine` SPI（服务提供者接口）、`Launcher` API 以及统一的测试发现与执行协议。IDE、Maven Surefire 与 Gradle 都只对接 Platform，不再各自硬编码不同测试框架的内部类。
- **JUnit Jupiter**：JUnit 5 全新的编程模型与扩展模型（`org.junit.jupiter.*`），包含 `@Test`、`@ParameterizedTest`、`Assertions` 以及基于 `@ExtendWith` 的统一扩展机制，并配套对应的 `junit-jupiter-engine`。
- **JUnit Vintage**：向下兼容引擎，用于在 JUnit Platform 上平滑运行存量 JUnit 3 / JUnit 4 用例，便于老项目渐进迁移；新项目无需引入。

```mermaid
flowchart LR
    IDE["IDE / Maven Surefire / Gradle"] -->|"调用 Launcher API"| PLAT["JUnit Platform"]
    PLAT -->|"SPI 发现 TestEngine"| JUP["JUnit Jupiter Engine"]
    PLAT -->|"SPI 发现 TestEngine"| VIN["JUnit Vintage Engine"]
    PLAT -->|"SPI 发现 TestEngine"| EXT["第三方引擎 (Kotest / jqwik 等)"]
    JUP -->|"执行用例"| T1["JUnit 5 测试类"]
    VIN -->|"兼容执行"| T2["遗留 JUnit 4 测试类"]
```

### Maven 测试依赖与 JDK 21 代理配置

在遵循 [Maven 与项目结构](01-maven-and-project-layout.md) 的工程中，测试依赖统一声明为 `<scope>test</scope>`。`org.junit.jupiter:junit-jupiter` 是官方聚合构件，一次引入 `junit-jupiter-api`、`junit-jupiter-params` 与 `junit-jupiter-engine`。

在 **JDK 21** 下运行 Mockito 5（基于 ByteBuddy inline mock maker）时，由于 JEP 451 开始对运行期动态加载 Java Agent 发出警告，官方建议在 `maven-surefire-plugin` 中通过 `-javaagent` 显式挂载 `byte-buddy-agent`，同时保留 `@{argLine}` 占位符，避免覆盖 JaCoCo 注入的字节码探针参数。

```xml title="pom.xml（测试依赖与 Surefire 插件片段）"
<dependencies>
  <dependency>
    <groupId>org.junit.jupiter</groupId>
    <artifactId>junit-jupiter</artifactId>
    <version>5.11.4</version>
    <scope>test</scope>
  </dependency>
  <dependency>
    <groupId>org.mockito</groupId>
    <artifactId>mockito-core</artifactId>
    <version>5.14.2</version>
    <scope>test</scope>
  </dependency>
  <dependency>
    <groupId>org.mockito</groupId>
    <artifactId>mockito-junit-jupiter</artifactId>
    <version>5.14.2</version>
    <scope>test</scope>
  </dependency>
</dependencies>

<build>
  <plugins>
    <plugin>
      <groupId>org.apache.maven.plugins</groupId>
      <artifactId>maven-dependency-plugin</artifactId>
      <version>3.8.1</version>
      <executions>
        <execution>
          <id>set-agent-properties</id>
          <goals><goal>properties</goal></goals>
        </execution>
      </executions>
    </plugin>
    <plugin>
      <groupId>org.apache.maven.plugins</groupId>
      <artifactId>maven-surefire-plugin</artifactId>
      <version>3.5.2</version>
      <configuration>
        <!-- @{argLine} 保留 JaCoCo 等插件前置注入的 JVM 参数 -->
        <argLine>@{argLine} -javaagent:${net.bytebuddy:byte-buddy-agent:jar}</argLine>
      </configuration>
    </plugin>
  </plugins>
</build>
```

使用 Spring Boot 3.4.x 时，引入 `spring-boot-starter-test` 会通过 BOM 自动对齐 JUnit Jupiter、Mockito、AssertJ、Hamcrest 与 JSONassert 版本，无需逐个指定版本号。`maven-surefire-plugin` 默认发现名为 `Test*.java`、`*Test.java`、`*Tests.java` 与 `*TestCase.java` 的测试类；运行单个测试方法可使用 `mvn -Dtest='OrderServiceTest#rejectsBlankSku' test`。

## 生命周期、嵌套结构与核心断言

### 测试实例生命周期注解

JUnit Jupiter 默认采用 `Lifecycle.PER_METHOD` 策略：**每个 `@Test` 方法执行前都会实例化一个新的测试类对象**。这一设计防止不同测试方法通过实例字段意外共享可变状态，保证用例间互相隔离。

| 注解 | 默认方法签名要求 | 执行时机 | 典型用途 |
| :--- | :--- | :--- | :--- |
| `@BeforeAll` | `static void`（`PER_CLASS` 下可非静态） | 当前测试类所有用例开始前执行一次 | 初始化昂贵的只读测试资源、解析固定样本文件 |
| `@BeforeEach` | 实例方法 `void` | 每个测试方法运行前执行一次 | 重置内存 Fake、重建被测对象与默认夹具 |
| `@AfterEach` | 实例方法 `void` | 每个测试方法结束后执行（含失败） | 清理临时文件、恢复静态或线程上下文 |
| `@AfterAll` | `static void`（`PER_CLASS` 下可非静态） | 当前测试类所有用例结束后执行一次 | 关闭共享连接、释放外部资源 |
| `@Nested` | 非静态内部类 | 按场景分层组织用例，可拥有独立 `@BeforeEach` | 区分“正常路径”“校验失败”“并发冲突”等场景 |
| `@Tag("slow")` | 类或方法 | 为用例分组，配合 Surefire `-Dgroups` 筛选 | 拆分快速单测与慢速测试 |

JUnit 5 的测试类和测试方法均不必声明为 `public`，推荐使用包级私有（默认访问权限），减少无意义的样板修饰符。只有在确实需要跨测试方法共享只读重资源时，才在类上标注 `@TestInstance(TestInstance.Lifecycle.PER_CLASS)`。

### 核心断言 API 与防错边界

`org.junit.jupiter.api.Assertions` 提供的静态方法在参数顺序上统一为 `(expected, actual)`，第三个可选参数支持传入 `Supplier<String>`，只有断言失败时才会拼接提示文本。

- **分组断言 `assertAll`**：普通顺序断言在第一行失败时就会立即抛出 `AssertionFailedError`，导致后续字段的问题被掩盖。`assertAll` 会依次执行全部可执行块，并把所有失败项汇总到同一个 `MultipleFailuresError` 中。
- **异常断言 `assertThrows`**：断言执行体抛出指定类型（或其子类）的异常，并将捕获到的异常对象返回，便于继续校验错误码或异常消息；如果需要精确匹配类型而非子类，改用 `assertThrowsExactly`。异常处理语义可对照 [异常体系与断言](../01-language-basics/06-exceptions-and-assertions.md)。
- **超时断言 `assertTimeout` vs `assertTimeoutPreemptively`**：前者在测试主线程跑完代码后再检查耗时是否超标，后者会在单独线程中执行并在超时时强制中止。涉及 `ThreadLocal` 上下文或 Spring 声明式事务回滚的测试不应盲目使用 `assertTimeoutPreemptively`，否则子线程无法共享当前线程的事务上下文。

下面以一个订单金额计算器为例，展示 `@Nested`、`@DisplayName`、`assertAll` 与 `assertThrows` 的配合方式（依赖前文 `junit-jupiter:5.11.4`）：

```java title="src/test/java/demo/PriceCalculatorTest.java"
package demo;

import java.math.BigDecimal;
import org.junit.jupiter.api.*;

import static org.junit.jupiter.api.Assertions.*;

class PriceCalculatorTest {
    record Quote(BigDecimal subtotal, BigDecimal discount, BigDecimal payable) {}

    static final class PriceCalculator {
        Quote calculate(BigDecimal unitPrice, int quantity, BigDecimal discountRate) {
            if (unitPrice == null || unitPrice.signum() < 0) {
                throw new IllegalArgumentException("单价不能为负");
            }
            if (quantity <= 0 || discountRate.signum() < 0 || discountRate.compareTo(BigDecimal.ONE) > 0) {
                throw new IllegalArgumentException("数量或折扣率非法");
            }
            BigDecimal subtotal = unitPrice.multiply(BigDecimal.valueOf(quantity));
            BigDecimal discount = subtotal.multiply(discountRate);
            return new Quote(subtotal, discount, subtotal.subtract(discount));
        }
    }

    private PriceCalculator calculator;

    @BeforeEach
    void setUp() {
        calculator = new PriceCalculator();
    }

    @Nested
    @DisplayName("正常计价与异常拦截")
    class CalculationBehavior {
        @Test
        void calculatesDiscountedQuote() {
            Quote quote = calculator.calculate(new BigDecimal("100.00"), 3, new BigDecimal("0.20"));
            assertAll("校验完整报价明细",
                () -> assertEquals(0, new BigDecimal("300.00").compareTo(quote.subtotal()), "小计不匹配"),
                () -> assertEquals(0, new BigDecimal("60.00").compareTo(quote.discount()), "折扣额不匹配"),
                () -> assertEquals(0, new BigDecimal("240.00").compareTo(quote.payable()), "实付额不匹配")
            );
        }

        @Test
        void rejectsNegativeUnitPrice() {
            BigDecimal negativePrice = new BigDecimal("-1.00");
            // assertThrows 的 Lambda 内仅保留预期抛异常的单条调用
            IllegalArgumentException ex = assertThrows(
                IllegalArgumentException.class,
                () -> calculator.calculate(negativePrice, 1, BigDecimal.ZERO)
            );
            assertEquals("单价不能为负", ex.getMessage());
        }
    }
}
```

使用 `BigDecimal` 比较数值时，注意 `assertEquals(new BigDecimal("300.0"), new BigDecimal("300.00"))` 会因为 `BigDecimal.equals` 同时比较标度（scale）而失败，工程中通常比较 `compareTo(...) == 0` 或使用 AssertJ 的 `isEqualByComparingTo`。

## 参数化测试（`@ParameterizedTest`）

验证同一规则在不同边界输入下的行为时，如果为每个样本复制一个 `@Test` 方法，测试代码会迅速膨胀；如果在一个 `@Test` 内写 `for` 循环，第一组失败后剩余样本不会执行，且报错不直观。`@ParameterizedTest` 允许以声明式数据源驱动多次独立执行，每组输入在测试报告中都拥有独立条目。

| 参数源注解 | 适用输入形态 | 典型场景 |
| :--- | :--- | :--- |
| `@ValueSource` | 单一基础类型、`String`、`Class` 数组 | 空串、边界数字、单列枚举字符串 |
| `@NullSource` / `@EmptySource` / `@NullAndEmptySource` | `null`、空字符串、空集合/数组 | 配合 `@ValueSource` 覆盖全部空白与缺失输入 |
| `@EnumSource` | 枚举常量（支持 `names` 与 `mode = EXCLUDE`） | 验证状态机中某几类状态允许/禁止流转 |
| `@CsvSource` / `@CsvFileSource` | 多列逗号分隔文本或 CSV 资源文件 | 输入与期望输出一一对应的表格驱动测试 |
| `@MethodSource` | 返回 `Stream<Arguments>` 的静态工厂方法 | 复杂领域对象、集合、Java 21 `record` 组合入参 |

```java title="src/test/java/demo/CouponRuleParameterizedTest.java"
package demo;

import java.math.BigDecimal;
import java.util.stream.Stream;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.*;

import static org.junit.jupiter.api.Assertions.*;

class CouponRuleParameterizedTest {
    record OrderInput(String couponCode, BigDecimal amount, boolean vip) {}

    static boolean isValidCode(String code) {
        return code != null && code.strip().matches("[A-Z0-9]{6,12}");
    }

    @ParameterizedTest(name = "[{index}] 非法券码: ''{0}''")
    @NullAndEmptySource
    @ValueSource(strings = {" ", "\t", "abc123", "SHORT", "TOOLONGCOUPON99"})
    void rejectsInvalidCouponCodes(String rawCode) {
        assertFalse(isValidCode(rawCode));
    }

    @ParameterizedTest(name = "[{index}] 金额={0}, 折扣={1} -> 实付={2}")
    @CsvSource({"100.00, 0.00, 100.00", "100.00, 0.15, 85.00", "250.00, 0.20, 200.00"})
    void calculatesPayableAmount(BigDecimal amount, BigDecimal rate, BigDecimal expected) {
        BigDecimal actual = amount.subtract(amount.multiply(rate));
        assertEquals(0, expected.compareTo(actual));
    }

    @ParameterizedTest
    @MethodSource("vipEligibilityCases")
    void checksVipFreeShipping(OrderInput input, boolean expectedFreeShipping) {
        boolean freeShipping = input.vip() || input.amount().compareTo(new BigDecimal("99.00")) >= 0;
        assertEquals(expectedFreeShipping, freeShipping);
    }

    static Stream<Arguments> vipEligibilityCases() {
        return Stream.of(
            Arguments.of(new OrderInput("SAVE2026", new BigDecimal("20.00"), true), true),
            Arguments.of(new OrderInput("SAVE2026", new BigDecimal("99.00"), false), true),
            Arguments.of(new OrderInput("SAVE2026", new BigDecimal("98.99"), false), false)
        );
    }
}
```

## Mockito 核心机制：Mock、Stub、Verify 与 ArgumentCaptor

### 字节码增强机制与严格模式

Mockito 5 默认启用 **ByteBuddy inline MockMaker**（不再需要旧版的 `mockito-inline` 依赖）。它借助 JVM Instrumentation API 对目标类的字节码做动态转换，使方法调用转交到 Mockito 的拦截器，因此不仅能模拟接口和普通类，也能直接模拟 `final` 类和 `final` 方法（包括 Java 21 `record`，尽管通常不应去模拟纯值对象）。

在 JUnit 5 测试类上标注 `@ExtendWith(MockitoExtension.class)` 后，框架会自动完成三件事：初始化 `@Mock` / `@Spy` / `@Captor` 字段、把模拟对象通过构造器注入 `@InjectMocks` 目标，并默认启用 **`Strictness.STRICT_STUBS`**。严格存根模式会在测试结束时自动检测以下两类隐蔽缺陷：

- 声明了 `when(...)` 却在本次测试中从未被调用的**冗余存根**（`UnnecessaryStubbingException`）；
- 代码实际传入的参数与存根声明的参数不匹配（`PotentialStubbingProblem`），避免因悄悄返回 `null` / `0` 导致难以定位的下游空指针。

### 完整交互示例：Stub、Verify 与 ArgumentCaptor

假设业务类 `OrderService` 在下单时需要依次完成：校验参数、查库存、扣库存并持久化订单；库存不足时必须抛出异常且不能保存订单。

```java title="src/main/java/demo/OrderService.java"
package demo;

import java.math.BigDecimal;

public class OrderService {
    public interface InventoryGateway {
        int queryStock(String sku);
        void reserve(String sku, int quantity);
    }

    public interface OrderRepository {
        void save(OrderRecord record);
    }

    public record OrderRecord(String sku, int quantity, BigDecimal totalAmount, String status) {}

    private final InventoryGateway inventory;
    private final OrderRepository repository;

    public OrderService(InventoryGateway inventory, OrderRepository repository) {
        this.inventory = inventory;
        this.repository = repository;
    }

    public OrderRecord placeOrder(String sku, int quantity, BigDecimal unitPrice) {
        if (sku == null || sku.isBlank() || quantity <= 0) {
            throw new IllegalArgumentException("下单参数非法");
        }
        String normalizedSku = sku.strip();
        if (inventory.queryStock(normalizedSku) < quantity) {
            throw new IllegalStateException("库存不足: " + normalizedSku);
        }
        inventory.reserve(normalizedSku, quantity);
        OrderRecord record = new OrderRecord(
            normalizedSku, quantity, unitPrice.multiply(BigDecimal.valueOf(quantity)), "CREATED"
        );
        repository.save(record);
        return record;
    }
}
```

对应的 Mockito 单元测试演示了打桩（Stubbing）、调用顺序校验（`InOrder`）、零交互校验（`verifyNoInteractions`）以及参数捕获（`ArgumentCaptor`）：

```java title="src/test/java/demo/OrderServiceTest.java"
package demo;

import java.math.BigDecimal;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.*;
import org.mockito.junit.jupiter.MockitoExtension;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
class OrderServiceTest {
    @Mock private OrderService.InventoryGateway inventory;
    @Mock private OrderService.OrderRepository repository;
    @InjectMocks private OrderService orderService;
    @Captor private ArgumentCaptor<OrderService.OrderRecord> recordCaptor;

    @Test
    void reservesStockAndSavesNormalizedOrder() {
        when(inventory.queryStock("SKU-100")).thenReturn(10);

        var result = orderService.placeOrder("  SKU-100 ", 2, new BigDecimal("49.50"));

        // 1. 校验调用先后顺序：必须先锁库存，再保存订单
        InOrder inOrder = inOrder(inventory, repository);
        inOrder.verify(inventory).queryStock("SKU-100");
        inOrder.verify(inventory).reserve("SKU-100", 2);
        inOrder.verify(repository).save(recordCaptor.capture());

        // 2. 用 ArgumentCaptor 检查实际传给仓储对象的全部字段
        var saved = recordCaptor.getValue();
        assertAll(
            () -> assertEquals("SKU-100", saved.sku()),
            () -> assertEquals(2, saved.quantity()),
            () -> assertEquals(0, new BigDecimal("99.00").compareTo(saved.totalAmount())),
            () -> assertEquals("CREATED", saved.status()),
            () -> assertEquals(saved, result)
        );
    }

    @Test
    void failsWithoutReservingOrSavingWhenStockInsufficient() {
        when(inventory.queryStock("SKU-100")).thenReturn(1);
        var ex = assertThrows(IllegalStateException.class,
            () -> orderService.placeOrder("SKU-100", 3, new BigDecimal("49.50")));
        assertEquals("库存不足: SKU-100", ex.getMessage());
        verify(inventory, never()).reserve(anyString(), anyInt());
        verifyNoInteractions(repository);
    }

    @Test
    void propagatesFailureWhenReserveThrows() {
        when(inventory.queryStock("SKU-100")).thenReturn(5);
        // void 方法无法放入 when(...)，改用 doThrow(...).when(...)
        doThrow(new RuntimeException("库存服务超时")).when(inventory).reserve("SKU-100", 2);
        assertThrows(RuntimeException.class,
            () -> orderService.placeOrder("SKU-100", 2, new BigDecimal("49.50")));
        verifyNoInteractions(repository);
    }
}
```

### Mockito 三个高频细节

1. **参数匹配器不可与裸值混用**：如果方法调用中有一个参数用了 `any()`、`anyString()` 等匹配器，同一调用的**所有其余参数**都必须用匹配器包裹（字面量用 `eq(...)`），例如 `verify(inventory).reserve(eq("SKU-100"), anyInt())`，否则会抛出 `InvalidUseOfMatchersException`。
2. **`verify` 校验粒度的选择**：需要确认特定方法恰好调用一次用 `verify(mock).foo()`；确认某次调用完全未发生用 `never()`；确认整个协作者对象没有任何方法被调用（例如参数校验失败分支绝不碰数据库）用 `verifyNoInteractions(mock)`。对日志、埋点等非业务关键调用，避免滥用 `verifyNoMoreInteractions`，以免增加脆弱性。
3. **`@Spy` 部分模拟的陷阱**：`spy(realObj)` 包装的是真实实例，未打桩的方法会执行真实逻辑。对 Spy 打桩时如果写成 `when(spyList.get(0)).thenReturn("x")`，Java 会先求值参数 `spyList.get(0)` 并立即触发真实方法调用（空列表直接抛 `IndexOutOfBoundsException`）。对 Spy 必须使用 `doReturn("x").when(spyList).get(0)`。工程上若频繁需要 Spy 被测类自身的方法，通常说明该类职责过重，应拆分协作者。

## 纯单元测试边界与测试替身选型

“Mock”在日常交流中常被泛化，但 Gerard Meszaros 在《xUnit Test Patterns》中明确区分了五种测试替身（Test Doubles），各自适用于不同边界：

| 替身类型 | 定义与行为特征 | 典型实现方式 | 适用场景与维护成本 |
| :--- | :--- | :--- | :--- |
| **Dummy** | 仅用于填充参数列表，运行期不会被实际调用 | `null` 或空的匿名实现 | 满足构造器/签名要求，成本最低 |
| **Stub** | 为特定调用返回预设固定值，不检验调用细节 | `when(...).thenReturn(...)` 或静态实现 | 隔离只读外部依赖（汇率查询、配置开关） |
| **Fake** | 带有精简但真实可用实现的轻量替身 | 内存 `HashMap` 仓储、嵌入式 H2、`Clock.fixed` | 存在多步状态流转（扣库存、幂等表），比写一堆 `when` 更抗重构 |
| **Spy** | 记录真实调用的参数与次数，供事后断言 | 手工记录列表或 Mockito `@Spy` | 验证邮件/审计通知发送记录 |
| **Mock** | 预先设定调用期望并验证交互是否按约定发生 | Mockito `@Mock` + `verify` | 验证与外部副作用边界的协议交互（如支付扣款仅调用一次） |

### 状态验证优先于行为验证

过度使用 Mockito 是大型 Java 项目测试套件难以维护的常见原因：把值对象、领域模型、内部工具类全部 mock，再对每个私有协作步骤写满 `verify`，会导致测试直接锁死内部实现细节。一旦代码做等价重构（例如把两次查询合并成一次批量查询），业务输出完全没变，几十个单元测试却集体失败。

纯单元测试应坚持以下边界划分：

- **只隔离架构边界（I/O 与非确定性源）**：数据库仓储、HTTP/RPC 客户端、消息队列、文件系统、随机数以及系统时间（`java.time.Clock`，参见 [日期时间与正则表达式](../02-core-libraries/05-datetime-and-regex.md)）。
- **不模拟自己拥有的纯内存领域对象与值对象**：`record`、DTO、价格计算策略、集合容器直接构造真实对象参与测试。
- **通过构造器注入获得天然可测试性**：避免在业务方法内部直接 `new HttpClient()` 或调用静态 `Instant.now()`，将端口接口与 `Clock` 通过构造器传入。

下面的纯 JDK 21 示例不引入任何测试框架，展示如何通过**内存 Fake + 固定 `Clock`**对核心结账逻辑进行确定性的状态验证：

```java title="FakeCheckoutDemo.java"
import java.math.BigDecimal;
import java.time.*;
import java.util.*;

public class FakeCheckoutDemo {
    interface InventoryPort {
        int available(String sku);
        void deduct(String sku, int quantity);
    }

    record OrderReceipt(String sku, int quantity, BigDecimal total, Instant createdAt) {}

    static final class OrderCheckoutService {
        private final InventoryPort inventory;
        private final Clock clock;

        OrderCheckoutService(InventoryPort inventory, Clock clock) {
            this.inventory = inventory;
            this.clock = clock;
        }

        OrderReceipt checkout(String sku, int quantity, BigDecimal unitPrice) {
            if (quantity <= 0) throw new IllegalArgumentException("购买数量必须为正数: " + quantity);
            if (inventory.available(sku) < quantity) throw new IllegalStateException("库存不足: " + sku);
            inventory.deduct(sku, quantity);
            BigDecimal total = unitPrice.multiply(BigDecimal.valueOf(quantity));
            return new OrderReceipt(sku, quantity, total, Instant.now(clock));
        }
    }

    // 手工内存 Fake：实现真实状态转移，不依赖网络与数据库
    static final class InMemoryInventory implements InventoryPort {
        private final Map<String, Integer> stocks;

        InMemoryInventory(Map<String, Integer> initialStocks) {
            this.stocks = new HashMap<>(initialStocks);
        }

        @Override public int available(String sku) { return stocks.getOrDefault(sku, 0); }
        @Override public void deduct(String sku, int qty) { stocks.put(sku, available(sku) - qty); }
    }

    public static void main(String[] args) {
        var fakeInventory = new InMemoryInventory(Map.of("BOOK-21", 5));
        var fixedClock = Clock.fixed(Instant.parse("2026-06-01T08:30:00Z"), ZoneOffset.UTC);
        var service = new OrderCheckoutService(fakeInventory, fixedClock);

        OrderReceipt receipt = service.checkout("BOOK-21", 2, new BigDecimal("59.50"));
        System.out.println("订单回执 = " + receipt);
        System.out.println("扣减后库存 = " + fakeInventory.available("BOOK-21"));

        try {
            service.checkout("BOOK-21", 4, new BigDecimal("59.50"));
        } catch (IllegalStateException ex) {
            System.out.println("预期异常 = " + ex.getMessage());
            System.out.println("异常后库存保持 = " + fakeInventory.available("BOOK-21"));
        }
    }
}
```

**输出**

```text
订单回执 = OrderReceipt[sku=BOOK-21, quantity=2, total=119.00, createdAt=2026-06-01T08:30:00Z]
扣减后库存 = 3
预期异常 = 库存不足: BOOK-21
异常后库存保持 = 3
```

无论内部先查再扣还是通过其他辅助方法扣减，测试只关心外部可观测结果（订单回执金额、固定时间戳、扣减后剩余库存以及异常分支不误扣库存），重构成本显著低于满屏交互 `verify`。

## JaCoCo 覆盖率指标与测试金字塔

### JaCoCo 底层字节码插桩与核心指标

**JaCoCo（Java Code Coverage）** 默认采用 **On-the-fly 插桩模式**：在 `mvn test` 启动测试 JVM 时挂载 `jacocoagent`，在类加载阶段动态改写业务类的字节码，向每个基本块（Basic Block）插入布尔探针数组（`$jacocoData`）。测试结束时 JVM 关闭钩子将探针状态落盘为 `target/jacoco.exec`，再由 `report` 目标映射回源码生成 HTML/XML 报告。

| 覆盖率指标 | 统计粒度 | 工程判断价值 |
| :--- | :--- | :--- |
| **指令覆盖率（Instruction）** | 单条 JVM 字节码指令 | 最细粒度，不受源码换行格式影响 |
| **分支覆盖率（Branch）** | `if`、`switch`、三元运算符与短路逻辑运算的真假路径 | 最具缺陷发现价值，直接暴露漏测的 `else` 与边界条件 |
| **行覆盖率（Line）** | 源码可执行行（只要该行至少执行一条指令即算覆盖） | 直观易读，但容易掩盖单行内多个逻辑分支未全走的情况 |
| **圈复杂度（Complexity）** | 独立线性路径数 | 识别过度复杂的“上帝方法”，指导拆分重构 |

在 `pom.xml` 中配置 `jacoco-maven-plugin`，可在 `mvn verify` 阶段自动生成报告并设置最低覆盖率门禁：

```xml title="pom.xml（JaCoCo 覆盖率报告与门禁片段）"
<plugin>
  <groupId>org.jacoco</groupId>
  <artifactId>jacoco-maven-plugin</artifactId>
  <version>0.8.12</version>
  <executions>
    <execution>
      <id>prepare-agent</id>
      <goals><goal>prepare-agent</goal></goals>
    </execution>
    <execution>
      <id>report</id>
      <phase>test</phase>
      <goals><goal>report</goal></goals>
    </execution>
    <execution>
      <id>check-threshold</id>
      <phase>verify</phase>
      <goals><goal>check</goal></goals>
      <configuration>
        <rules>
          <rule>
            <element>BUNDLE</element>
            <limits>
              <limit>
                <counter>BRANCH</counter>
                <value>COVEREDRATIO</value>
                <minimum>0.75</minimum>
              </limit>
            </limits>
          </rule>
        </rules>
      </configuration>
    </execution>
  </executions>
</plugin>
```

> 覆盖率指标只能证明“代码被执行过”，不能证明“断言有效”。一个没有任何 `assert` 的测试也能跑出 90% 行覆盖率。因此不应盲目追求 100% 覆盖率，更应把 DTO、自动生成代码从统计中排除，重点确保核心领域规则的分支覆盖，并在高风险计费/风控模块辅以变异测试（如 PIT / Pitest）检验断言质量。

### 测试金字塔与各层职责分工

纯单元测试速度快但有天然盲区：它无法验证 SQL 语法是否正确、索引是否生效、事务传播和回滚边界是否符合预期，也无法覆盖 Spring MVC 序列化与权限过滤器链。健康的工程测试体系通常遵循**测试金字塔**结构分层覆盖：

```mermaid
flowchart TB
    E2E["端到端测试 E2E (少量: 关键业务主链路, 分钟级)"]
    INT["集成与切片测试 (适量: @WebMvcTest / @DataJpaTest / Testcontainers, 秒级)"]
    UNIT["纯单元测试 (底座: JUnit 5 + Mockito/Fake, 毫秒级, 零容器启动)"]
    E2E -->|"依赖更少外部环境"| INT
    INT -->|"反馈更快、定位更准"| UNIT
```

| 测试层级 | 常用工具与注解 | 典型耗时 | 核心验证目标 |
| :--- | :--- | :--- | :--- |
| **纯单元测试** | JUnit 5 + Mockito / 手工 Fake | 毫秒级（单类 < 50 ms） | 领域规则、状态机流转、边界与异常分支 |
| **Spring 切片测试** | `@WebMvcTest`、`@JsonTest`、`@DataJpaTest` | 百毫秒至数秒 | 控制器路由校验、JSON 序列化、单层仓储 SQL |
| **集成测试** | `@SpringBootTest` + Testcontainers | 秒至数十秒 | 真实数据库事务回滚、连接池、缓存与跨组件协作 |
| **端到端 / 契约测试** | Playwright、RestAssured、Spring Cloud Contract | 数十秒至分钟级 | 跨服务核心下单/支付链路与接口契约兼容 |

Spring 切片测试、真实数据库事务验证与容器化集成测试将在 [数据访问、事务与审计](../spring-boot/04-data-access-and-tx.md) 与 [测试、Actuator 与生产部署](../spring-boot/06-testing-actuator-and-deploy.md) 中进一步展开。

## 习题

??? question "习题 1：识别 `assertThrows` 假阳性与缺失的交互验证"

    阅读以下测试代码，指出其中两处会掩盖真实缺陷的设计问题，并写出修复后的断言与验证代码。

    ```java
    @Test
    void rejectsInvalidOrder() {
        assertThrows(IllegalArgumentException.class, () -> {
            BigDecimal price = new BigDecimal("not-a-number"); // 准备数据
            orderService.placeOrder("SKU-1", -2, price);
        });
    }
    ```

    ??? note "参考解答"

        存在两处典型缺陷：
        1. **`assertThrows` 范围过大导致假阳性**：`new BigDecimal("not-a-number")` 在准备参数阶段就抛出了 `NumberFormatException`（它是 `IllegalArgumentException` 的子类），`assertThrows` 直接捕获并通过测试，导致 `orderService.placeOrder(...)` 根本没有执行。
        2. **缺少对异常消息和零副作用的验证**：即使 `placeOrder` 真的抛出了异常，若业务代码误将 `repository.save(...)` 或 `inventory.reserve(...)` 写在了参数校验之前，只查异常的测试依然会通过。

        修复方式：把所有准备语句移出 Lambda，精确校验异常消息，并验证下游协作者零交互：

        ```java
        @Test
        void rejectsNegativeQuantityWithoutSideEffects() {
            BigDecimal price = new BigDecimal("10.00");

            IllegalArgumentException ex = assertThrows(
                IllegalArgumentException.class,
                () -> orderService.placeOrder("SKU-1", -2, price)
            );
            assertEquals("下单参数非法", ex.getMessage());
            verifyNoInteractions(inventory, repository);
        }
        ```

??? question "习题 2：诊断 Mockito `Spy` 越界异常与参数匹配器报错"

    以下两段测试代码在运行时分别抛出 `IndexOutOfBoundsException` 与 `InvalidUseOfMatchersException`，请分析原因并给出修正写法：

    ```java
    // 片段 A
    List<String> spyList = spy(new ArrayList<>());
    when(spyList.get(0)).thenReturn("first");

    // 片段 B
    verify(inventory).reserve("SKU-100", anyInt());
    ```

    ??? note "参考解答"

        - **片段 A 原因**：`spyList` 包装的是真实空列表。执行 `when(spyList.get(0))` 时，Java 必须先求值参数表达式 `spyList.get(0)`，直接触发真实 `ArrayList.get(0)` 从而抛出 `IndexOutOfBoundsException`。
          **修正**：对 Spy 打桩改用 `doReturn("first").when(spyList).get(0);`，绕过真实方法调用。
        - **片段 B 原因**：Mockito 要求同一次方法调用中，只要使用了任意一个参数匹配器（`anyInt()`），其余所有参数也必须使用匹配器，不能直接混写原始字面量 `"SKU-100"`。
          **修正**：将裸值用 `eq(...)` 包裹：`verify(inventory).reserve(eq("SKU-100"), anyInt());`。

??? question "习题 3：消除静态时间依赖，让过期校验代码可测"

    下面这段优惠券校验代码直接调用 `LocalDate.now()`，导致单元测试在不同日期运行结果不稳定：

    ```java
    boolean isValid(Coupon coupon) {
        return !LocalDate.now().isAfter(coupon.validUntil());
    }
    ```

    请在不引入 Mockito 静态方法 mock 的前提下，使用 JDK 标准库 `java.time.Clock` 重构该类，并给出验证“到期当天有效、次日失效”的完整 JDK 21 可运行程序。

    ??? note "参考解答"

        通过构造器注入 `java.time.Clock`（生产环境注入 `Clock.systemDefaultZone()`，测试环境注入 `Clock.fixed(...)`），即可用纯状态验证稳定覆盖任意日期与跨午夜边界，无需动用脆弱的静态方法 mock：

        ```java title="CouponExpiryDemo.java"
        import java.time.*;

        public class CouponExpiryDemo {
            record Coupon(String code, LocalDate validUntil) {}

            static final class CouponValidator {
                private final Clock clock;
                CouponValidator(Clock clock) { this.clock = clock; }
                boolean isValid(Coupon coupon) { return !LocalDate.now(clock).isAfter(coupon.validUntil()); }
            }

            public static void main(String[] args) {
                var coupon = new Coupon("SPRING26", LocalDate.of(2026, 6, 30));
                var onLastDay = new CouponValidator(Clock.fixed(Instant.parse("2026-06-30T15:00:00Z"), ZoneOffset.UTC));
                var nextDay = new CouponValidator(Clock.fixed(Instant.parse("2026-07-01T00:00:01Z"), ZoneOffset.UTC));
                System.out.println("2026-06-30 是否有效 = " + onLastDay.isValid(coupon));
                System.out.println("2026-07-01 是否有效 = " + nextDay.isValid(coupon));
            }
        }
        ```

        **输出**

        ```text
        2026-06-30 是否有效 = true
        2026-07-01 是否有效 = false
        ```

## 参考资料

- [JUnit 5 User Guide — Official Documentation](https://junit.org/junit5/docs/current/user-guide/)
- [Mockito Framework — Javadoc & Reference](https://javadoc.io/doc/org.mockito/mockito-core/latest/org/mockito/Mockito.html)
- [JaCoCo — Maven Plugin Documentation](https://www.jacoco.org/jacoco/trunk/doc/maven.html)
- [Apache Maven Surefire Plugin — Using JUnit 5 Platform](https://maven.apache.org/surefire/maven-surefire-plugin/examples/junit-platform.html)
- [Martin Fowler — Mocks Aren't Stubs](https://martinfowler.com/articles/mocksArentStubs.html)
