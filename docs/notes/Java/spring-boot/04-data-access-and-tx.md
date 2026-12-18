# 声明式事务与数据访问

数据库引擎提供了 ACID 语义与锁机制，但在业务代码中逐处手写 `conn.setAutoCommit(false)`、`commit()` 与 `rollback()` 不仅冗长，还极易在多层服务协作时泄露连接或破坏原子性。本文以 **JDK 21 LTS** 与 **Spring Boot 3.4.x（Spring Framework 6.2 + `jakarta.*`）** 为基准，系统梳理 `PlatformTransactionManager` 抽象与线程资源绑定、`@Transactional` 代理拦截机制、七种传播行为、回滚规则、典型失效场景，以及与 `JdbcClient`、Spring Data JPA、MyBatis 集成时的事务边界设计。数据库层面的 MVCC、隔离级别与锁机制见 [事务隔离级别与锁机制](../05-data-and-persistence/02-transactions-and-locking.md)。

## PlatformTransactionManager 抽象与线程资源绑定

JDBC、JPA、MyBatis 与分布式 JTA 各自有不同的事务 API。Spring 通过 `PlatformTransactionManager` 屏蔽底层持久化技术的差异，使业务代码只面向统一的事务契约编程：

```java
public interface PlatformTransactionManager extends TransactionManager {
    TransactionStatus getTransaction(@Nullable TransactionDefinition definition)
            throws TransactionException;
    void commit(TransactionStatus status) throws TransactionException;
    void rollback(TransactionStatus status) throws TransactionException;
}
```

一次声明式事务的完整生命周期围绕三个核心接口协作：

- **`TransactionDefinition`**：描述事务静态属性，包含传播行为（`propagationBehavior`）、隔离级别（`isolationLevel`）、超时时间（`timeout`）、只读标记（`readOnly`）以及事务名。
- **`TransactionStatus`**：描述当前事务运行时状态，提供 `isNewTransaction()`（是否新建物理事务）、`hasSavepoint()`（是否创建了保存点）、`setRollbackOnly()`（标记仅回滚）与 `isCompleted()` 等查询和控制入口。
- **`PlatformTransactionManager`**：根据 `TransactionDefinition` 决定新建、复用还是挂起物理事务，并返回对应的 `TransactionStatus`。

Spring 生态中常见事务管理器实现及其适用范围如下：

| 事务管理器实现 | 底层资源 | 适用持久化技术 | 关键特性与差异 |
| :--- | :--- | :--- | :--- |
| `JdbcTransactionManager` | JDBC `DataSource` | `JdbcClient`、`JdbcTemplate`、MyBatis | Spring Boot 3.x JDBC 默认自动装配；继承自 `DataSourceTransactionManager`，额外提供数据库异常翻译 |
| `DataSourceTransactionManager` | JDBC `DataSource` | 原生 JDBC、MyBatis | 直接控制 `Connection` 的提交、回滚与 `Savepoint` |
| `JpaTransactionManager` | `jakarta.persistence.EntityManagerFactory` | Spring Data JPA / Hibernate（可同库兼容 JDBC） | 管理 `EntityManager` 与持久化上下文刷写；若绑定同一 `DataSource`，同时向同线程的 JDBC/MyBatis 暴露底层连接 |
| `JtaTransactionManager` | Jakarta Transactions (`UserTransaction`) | 跨多库 / JMS 的 XA 分布式事务 | 协调两阶段提交（2PC），开销较高，微服务场景通常改用最终一致性方案 |
| `R2dbcTransactionManager` | R2DBC `ConnectionFactory` | Spring WebFlux 响应式数据访问 | 实现 `ReactiveTransactionManager`（非 `PlatformTransactionManager`），通过 Reactor `Context` 而非 `ThreadLocal` 传递事务 |

### TransactionSynchronizationManager 如何共享同一连接

同一个 `@Transactional` 服务方法往往会先后调用多个 Repository 或 Mapper，但这些方法签名里并没有传递 `java.sql.Connection`。Spring 实现跨组件共享同一物理连接的关键是 `TransactionSynchronizationManager`，其内部维护了若干 `ThreadLocal` 变量：

- **`resources`（`ThreadLocal<Map<Object, Object>>`）**：以资源工厂为键（例如 `DataSource` 或 `EntityManagerFactory`），以资源包装器为值（`ConnectionHolder` 或 `EntityManagerHolder`）。
- **`synchronizations`（`ThreadLocal<Set<TransactionSynchronization>>`）**：存放注册到当前事务的回调钩子（`beforeCommit`、`afterCommit`、`afterCompletion`）。
- **`currentTransactionReadOnly` / `currentTransactionIsolationLevel` / `actualTransactionActive`**：记录当前线程活跃事务的元状态。

当事务启动时，`JdbcTransactionManager` 从 HikariCP 借出一个 `Connection`，将其关闭自动提交并包装为 `ConnectionHolder` 绑定到当前线程的 `resources` 中。此后同一线程内的 `JdbcClient`、`JdbcTemplate` 或 MyBatis `SqlSessionTemplate` 通过 `DataSourceUtils.getConnection(dataSource)` 获取连接时，会优先命中当前线程已绑定的 `ConnectionHolder`，直到最外层事务提交或回滚后才在 `cleanupAfterCompletion()` 中解绑并归还连接池。

```mermaid
flowchart LR
    CALL["调用方 Bean"] -->|"调用业务方法"| PROXY["AOP 事务代理"]
    PROXY -->|"getTransaction / commit / rollback"| TM["PlatformTransactionManager"]
    TM -->|"绑定与清理 ConnectionHolder"| TSM["TransactionSynchronizationManager (ThreadLocal)"]
    PROXY -->|"反射执行目标方法"| SVC["目标 Service 实例"]
    SVC -->|"执行 SQL"| DAO["JdbcClient / MyBatis / JPA"]
    DAO -->|"DataSourceUtils 获取线程绑定连接"| TSM
    TM -->|"借用与归还物理连接"| POOL["HikariCP DataSource"]
```

## @Transactional 代理拦截机制与底层还原

`@Transactional` 本身只是元数据标记，真正赋予它事务语义的是 Spring AOP 基础设施（代理创建流程详见 [IoC、依赖注入与 AOP](01-ioc-di-and-aop.md)）。Spring Boot 自动装配启用声明式事务后，容器会注册三个协同组件：

1. **`AnnotationTransactionAttributeSource`**：解析类与方法上的 `@Transactional`（兼容 `jakarta.transaction.Transactional`），将注解属性封装为 `TransactionAttribute` 并按方法缓存。方法级配置覆盖类级配置。
2. **`BeanFactoryTransactionAttributeSourceAdvisor`**：切面通知器，在 Bean 初始化后检查类或其任意 `public` 方法是否标注了 `@Transactional`，匹配则为其生成代理对象（Spring Boot 默认 `spring.aop.proxy-target-class=true`，优先使用 CGLIB 子类代理）。
3. **`TransactionInterceptor`**：方法拦截器，核心逻辑位于父类 `TransactionAspectSupport.invokeWithinTransaction(...)`：先依据 `TransactionAttribute` 调用 `createTransactionIfNecessary` 开启或加入事务，再执行 `invocation.proceedWithInvocation()`；若目标方法抛出异常，调用 `completeTransactionAfterThrowing` 按回滚规则决定回滚或提交；若正常返回，调用 `commitTransactionAfterReturning` 提交事务；最后在 `finally` 中恢复线程绑定的事务上下文。

下面的纯 **JDK 21** 独立程序不依赖任何第三方库，用动态代理和 `ThreadLocal` 还原 `TransactionInterceptor` 与 `TransactionSynchronizationManager` 的协作过程，并对比运行时异常、受检异常、`rollbackFor` 与同类自调用四种执行路径：

```java title="TxProxyMechanismDemo.java"
import java.lang.annotation.ElementType;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.LinkedHashMap;
import java.util.Map;

public class TxProxyMechanismDemo {

    @Retention(RetentionPolicy.RUNTIME)
    @Target(ElementType.METHOD)
    @interface MyTransactional {
        boolean rollbackOnChecked() default false;
    }

    static final class AuditException extends Exception {
        AuditException(String message) { super(message); }
    }

    // 模拟数据库表与支持回滚的物理连接
    static final class FakeDatabase {
        private final Map<String, Integer> committed = new LinkedHashMap<>();

        FakeDatabase() {
            committed.put("book-7", 2);
        }

        FakeConnection openConnection() {
            return new FakeConnection(committed);
        }

        int stock(String key) {
            return committed.getOrDefault(key, 0);
        }
    }

    static final class FakeConnection {
        private final Map<String, Integer> committed;
        private Map<String, Integer> txBuffer;
        private boolean inTx;

        FakeConnection(Map<String, Integer> committed) {
            this.committed = committed;
        }

        void begin() {
            this.txBuffer = new LinkedHashMap<>(committed);
            this.inTx = true;
        }

        void deduct(String key, int delta) {
            Map<String, Integer> target = inTx ? txBuffer : committed;
            target.put(key, target.getOrDefault(key, 0) - delta);
        }

        void commit() {
            committed.clear();
            committed.putAll(txBuffer);
            inTx = false;
            txBuffer = null;
        }

        void rollback() {
            inTx = false;
            txBuffer = null;
        }
    }

    // 模拟 TransactionSynchronizationManager：把连接绑定到当前线程
    static final class TxSyncManager {
        private static final ThreadLocal<FakeConnection> HOLDER = new ThreadLocal<>();

        static void bind(FakeConnection conn) { HOLDER.set(conn); }
        static FakeConnection current(FakeDatabase db) {
            FakeConnection conn = HOLDER.get();
            return conn != null ? conn : db.openConnection();
        }
        static void clear() { HOLDER.remove(); }
    }

    interface LendingService {
        void borrowAndFailRuntime(String bookId);
        void borrowAndFailChecked(String bookId) throws AuditException;
        void borrowAndFailCheckedWithRollback(String bookId) throws AuditException;
        void outerCallsSelfBypassingProxy(String bookId);
    }

    static final class LendingServiceImpl implements LendingService {
        private final FakeDatabase db;

        LendingServiceImpl(FakeDatabase db) { this.db = db; }

        @Override
        @MyTransactional
        public void borrowAndFailRuntime(String bookId) {
            TxSyncManager.current(db).deduct(bookId, 1);
            throw new IllegalStateException("重复借阅单号");
        }

        @Override
        @MyTransactional
        public void borrowAndFailChecked(String bookId) throws AuditException {
            TxSyncManager.current(db).deduct(bookId, 1);
            throw new AuditException("外部审计归档失败");
        }

        @Override
        @MyTransactional(rollbackOnChecked = true)
        public void borrowAndFailCheckedWithRollback(String bookId) throws AuditException {
            TxSyncManager.current(db).deduct(bookId, 1);
            throw new AuditException("外部审计归档失败");
        }

        @Override
        public void outerCallsSelfBypassingProxy(String bookId) {
            // 类内部通过 this 直接调用，不会经过外部代理对象
            this.borrowAndFailRuntime(bookId);
        }
    }

    static LendingService createTxProxy(FakeDatabase db, LendingService target) {
        InvocationHandler handler = (proxy, method, args) -> {
            Method targetMethod = target.getClass()
                .getMethod(method.getName(), method.getParameterTypes());
            MyTransactional tx = targetMethod.getAnnotation(MyTransactional.class);
            if (tx == null) {
                return invokeTarget(target, targetMethod, args);
            }
            FakeConnection conn = db.openConnection();
            conn.begin();
            TxSyncManager.bind(conn);
            try {
                Object result = invokeTarget(target, targetMethod, args);
                conn.commit();
                return result;
            } catch (Throwable ex) {
                boolean shouldRollback = (ex instanceof RuntimeException || ex instanceof Error)
                    || tx.rollbackOnChecked();
                if (shouldRollback) {
                    conn.rollback();
                    System.out.println("  [TxProxy] 捕获 " + ex.getClass().getSimpleName() + " -> 回滚事务");
                } else {
                    conn.commit();
                    System.out.println("  [TxProxy] 捕获受检异常 " + ex.getClass().getSimpleName() + " -> 默认仍提交事务");
                }
                throw ex;
            } finally {
                TxSyncManager.clear();
            }
        };
        return (LendingService) Proxy.newProxyInstance(
            LendingService.class.getClassLoader(),
            new Class<?>[]{LendingService.class},
            handler
        );
    }

    private static Object invokeTarget(Object target, Method method, Object[] args) throws Throwable {
        try {
            return method.invoke(target, args);
        } catch (InvocationTargetException e) {
            throw e.getTargetException();
        }
    }

    public static void main(String[] args) {
        FakeDatabase db = new FakeDatabase();
        LendingService service = createTxProxy(db, new LendingServiceImpl(db));

        System.out.println("初始库存: " + db.stock("book-7"));

        try {
            service.borrowAndFailRuntime("book-7");
        } catch (RuntimeException ignored) {}
        System.out.println("1) 抛出 RuntimeException 后库存: " + db.stock("book-7"));

        try {
            service.borrowAndFailCheckedWithRollback("book-7");
        } catch (AuditException ignored) {}
        System.out.println("2) 受检异常 + rollbackFor 后库存: " + db.stock("book-7"));

        try {
            service.borrowAndFailChecked("book-7");
        } catch (AuditException ignored) {}
        System.out.println("3) 受检异常(默认规则) 后库存: " + db.stock("book-7"));

        try {
            service.outerCallsSelfBypassingProxy("book-7");
        } catch (RuntimeException ignored) {}
        System.out.println("4) 同类自调用绕过代理后库存: " + db.stock("book-7"));
    }
}
```

**运行输出**（JDK 21）：

```text
初始库存: 2
  [TxProxy] 捕获 IllegalStateException -> 回滚事务
1) 抛出 RuntimeException 后库存: 2
  [TxProxy] 捕获 AuditException -> 回滚事务
2) 受检异常 + rollbackFor 后库存: 2
  [TxProxy] 捕获受检异常 AuditException -> 默认仍提交事务
3) 受检异常(默认规则) 后库存: 1
4) 同类自调用绕过代理后库存: 0
```

上述输出直接解释了 Spring 声明式事务最容易产生误解的两个现象：第 3 步抛出受检异常时，虽然调用栈中断了，但代理默认把受检异常视为可提交的业务分支，先前扣减的库存被真正提交；第 4 步 `outerCallsSelfBypassingProxy` 没有标注事务，内部通过 `this` 调用 `borrowAndFailRuntime` 绕过了代理，导致既没有开启事务也没有回滚，扣减操作以自动提交方式直接落地。

## 七种事务传播行为与重点深度解析

传播行为（`Propagation`）定义了**当一个事务方法调用另一个事务方法时，内层方法如何复用、隔离或拒绝外层事务**。Spring 定义了七种标准传播级别：

| 传播行为 | 外层已有事务时 | 外层无事务时 | 物理连接占用 | 典型适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| `REQUIRED`（默认） | 加入外层同一物理事务 | 新建一个物理事务 | 1 条连接 | 绝大多数核心业务编排（同提交、同回滚） |
| `REQUIRES_NEW` | 挂起外层事务，另开独立物理事务 | 新建一个物理事务 | 同时占用 2 条连接 | 审计日志、幂等流水号发放、外层失败仍须持久化的记录 |
| `NESTED` | 在当前物理事务上建立 JDBC `Savepoint` | 新建一个物理事务 | 1 条连接 | 批量处理或可选子步骤（子步骤失败局部回滚，外层可降级继续） |
| `SUPPORTS` | 加入外层事务 | 以非事务方式执行 | 0 或 1 条 | 纯查询方法，有事务时顺带复用读视图，无事务时不额外开事务 |
| `NOT_SUPPORTED` | 挂起外层事务，以非事务方式执行 | 以非事务方式执行 | 视查询而定 | 长时间只读报表或外部调用，避免拖住外层数据库事务 |
| `MANDATORY` | 加入外层事务 | 抛出 `IllegalTransactionStateException` | 1 条连接 | 底层内部服务，强制要求必须由上层业务开启事务才能调用 |
| `NEVER` | 抛出 `IllegalTransactionStateException` | 以非事务方式执行 | 0 条 | 严禁在事务上下文中运行的操作（如特定 DDL 或防长事务校验） |

工程中 95% 以上的场景围绕 `REQUIRED`、`REQUIRES_NEW` 与 `NESTED` 三种行为展开，它们在回滚范围与物理连接上的差异如下：

```mermaid
flowchart TD
    OUT["外层事务 T1 (连接 C1)"] -->|"REQUIRED"| REQ["共享 T1 (连接 C1): 任一方回滚则整体回滚"]
    OUT -->|"REQUIRES_NEW"| NEW["挂起 T1, 新建独立 T2 (连接 C2): 双方提交与回滚互相独立"]
    OUT -->|"NESTED"| NEST["T1 内建立 Savepoint S1 (连接 C1): 内层回滚仅退至 S1, 外层回滚一并撤销"]
```

### REQUIRED 与 UnexpectedRollbackException

在 `REQUIRED` 下，外层方法与内层方法对应两个逻辑事务，但共享**同一个物理事务与同一条 JDBC 连接**。一个高频线上故障是：内层 `REQUIRED` 方法抛出未捕获的 `RuntimeException`，外层 `try/catch` 吞掉该异常并试图继续提交主流程。

实际执行过程如下：

1. 内层代理拦截到 `RuntimeException`，由于它不是物理事务的创建者，不能直接向数据库发送 `ROLLBACK`，而是在共享的 `ConnectionHolder` 上把全局回滚标记置为 `rollbackOnly = true`，随后继续向上抛出异常。
2. 外层方法捕获了该异常，误以为已妥善处理，正常返回。
3. 外层代理准备提交物理事务时，检查发现底层事务已被标记为 `globalRollbackOnly`，于是强制执行数据库 `ROLLBACK`，并向调用方抛出 `UnexpectedRollbackException: Transaction silently rolled back because it has been marked as rollback-only`。

如果业务上确实允许某个子步骤失败而主流程继续提交，内层方法就不应使用 `REQUIRED`，而应视是否需要独立持久化分别改用 `NESTED`（仅撤销子步骤）或 `REQUIRES_NEW`（独立事务，失败回滚不影响外层）。

### REQUIRES_NEW 的挂起开销与连接池耗尽死锁

外层事务调用 `REQUIRES_NEW` 时，Spring 会调用 `suspend()` 将外层 `ConnectionHolder` 暂时移出 `ThreadLocal` 保存在 `SuspendedResourcesHolder` 中，再向 HikariCP 申请一条**全新的物理连接**开启内层事务。内层提交或回滚并归还连接后，Spring 再调用 `resume()` 恢复外层连接绑定。

这种机制隐藏着两个生产风险：

- **连接池耗尽死锁（Connection Pool Starvation）**：假设连接池 `maximumPoolSize = 10`，高并发瞬间有 10 个工作线程都进入外层 `@Transactional` 方法，各自持有一条连接；随后 10 个线程同时调用内层 `REQUIRES_NEW` 方法申请第 2 条连接。此时池内连接已全部借出，每个线程都在等待其他人归还连接才能继续推进，最终全部阻塞直至 `connectionTimeout` 触发 `SQLTransientConnectionException`。使用 `REQUIRES_NEW` 时，连接池容量必须严格大于并发外层活跃事务数的峰值，更稳妥的做法是把审计或异步通知移到事务提交之后执行。
- **同表行锁自死锁**：外层事务如果先更新或 `SELECT ... FOR UPDATE` 锁住了某一行，紧接着挂起自己并在内层 `REQUIRES_NEW` 中尝试修改同一行，由于内层是独立数据库会话，它会无限期等待外层释放锁，而外层又在等待内层返回，最终触发数据库锁等待超时（MySQL `Lock wait timeout exceeded`）。

### NESTED 与保存点限制

`NESTED` 复用外层同一条物理连接，通过 JDBC `Connection.setSavepoint()` 创建局部保存点，因此不会增加连接池压力，也不会与外层发生行锁冲突：

- 内层抛出异常且被外层捕获时，数据库执行 `ROLLBACK TO SAVEPOINT`，仅撤销内层写入，外层仍可继续执行并提交。
- 外层最终发生回滚时，整个物理事务连同之前内层成功执行的语句一并回滚。

需特别注意持久化框架兼容性：`JdbcTransactionManager` 与 `DataSourceTransactionManager` 完整支持 `NESTED`；而 **`JpaTransactionManager` 默认不支持 `NESTED`**（调用会直接抛出 `NestedTransactionNotSupportedException`），因为 Hibernate 的持久化上下文（一级缓存）无法在 JDBC 回滚到保存点后同步把内存中的托管实体状态精准回退到保存点快照。

## 默认回滚规则、rollbackFor 与编程式事务

### 默认回滚策略与异常匹配深度

Spring 的 `DefaultTransactionAttribute.rollbackOn(Throwable ex)` 默认规则非常明确：**仅对 `RuntimeException` 与 `Error` 触发回滚，对受检异常（Checked `Exception`）默认提交**。这一设计沿袭自早期 EJB 规范——认为受检异常属于可恢复的业务预期分支，而未受检异常代表程序错误或基础设施故障。

但在实际业务开发中，诸如 `IOException`、文件归档失败或自定义的受检业务异常往往意味着整个事务必须回滚。工程上普遍建议显式声明回滚范围：

```java
@Transactional(rollbackFor = Exception.class)
public void confirmOrder(long orderId) throws InventorySyncException {
    // 任意 Exception（含受检异常）与 Error 均触发回滚
}
```

当同时配置 `rollbackFor` 与 `noRollbackFor` 时，`RuleBasedTransactionAttribute` 并非按书写顺序匹配，而是按**继承树中与实际抛出异常的距离（深度）**决定胜负——匹配更具体子类的规则优先。例如声明 `rollbackFor = Exception.class, noRollbackFor = CouponExpiredException.class` 时，抛出 `CouponExpiredException` 不会触发回滚，而其他异常依然回滚。

### 使用 TransactionTemplate 实现细粒度编程式事务

声明式 `@Transactional` 粒度绑定在方法级别。当一个业务方法内部既包含耗时的外部 HTTP 调用（或大文件解析），又包含短暂的数据库写入时，把整个方法标上 `@Transactional` 会制造长事务并长期霸占数据库连接。相比硬拆出一个仅为挂载注解而存在的辅助 Service，使用 Spring 内置的 `TransactionTemplate`（线程安全，Spring Boot 已自动装配）往往更清晰直观：

```java title="OrderCheckoutService.java（编程式事务缩小锁与连接持有时间）"
package demo;

import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

@Service
public class OrderCheckoutService {
    private final PaymentGatewayClient paymentClient;
    private final OrderRepository orderRepository;
    private final TransactionTemplate txTemplate;

    public OrderCheckoutService(
            PaymentGatewayClient paymentClient,
            OrderRepository orderRepository,
            TransactionTemplate txTemplate) {
        this.paymentClient = paymentClient;
        this.orderRepository = orderRepository;
        this.txTemplate = txTemplate;
    }

    public String checkout(long orderId) {
        // 1. 事务外执行远程支付网关调用，不占用数据库连接
        String receiptNo = paymentClient.charge(orderId);

        // 2. 仅在本地落库阶段开启短事务
        return txTemplate.execute(status -> {
            int updated = orderRepository.markPaid(orderId, receiptNo);
            if (updated != 1) {
                // 不抛异常时也可显式标记仅回滚
                status.setRollbackOnly();
                return "ALREADY_PROCESSED";
            }
            orderRepository.insertPaymentLog(orderId, receiptNo);
            return "PAID";
        });
    }
}
```

如果 `txTemplate.execute(...)` 内部抛出未捕获的 `RuntimeException` 或 `Error`，`TransactionTemplate` 会自动回滚并重新抛出异常；如需在无返回值场景简化代码，可使用 `txTemplate.executeWithoutResult(status -> ...)`。

## 事务失效的典型场景与排查清单

线上出现“代码明明写了 `@Transactional`，报错后数据库却只写入了一半”时，绝大多数根因落在以下六类机制边界上：

| 失效场景 | 底层机制根因 | 修复方案 |
| :--- | :--- | :--- |
| **方法不是 `public`**（或 `final` / `static`） | `AbstractFallbackTransactionAttributeSource` 默认跳过非 `public` 方法；CGLIB 无法覆写 `final` / `static` 方法 | 事务入口方法保持 `public` 且非 `final` / 非 `static` |
| **同类内部自调用（`this.foo()`）** | 直接调用目标对象自身，完全绕过外部 AOP 代理 | 拆分为独立协作 Bean（首选），或用 `TransactionTemplate` 显式开启事务 |
| **异常被 `try/catch` 吞掉** | 代理拦截器只在异常穿透方法边界时才进入回滚逻辑 | 重新抛出异常、包装为运行时异常，或调用 `TransactionAspectSupport.currentTransactionStatus().setRollbackOnly()` |
| **抛出受检异常未配 `rollbackFor`** | 默认仅回滚 `RuntimeException` 与 `Error` | 显式标注 `@Transactional(rollbackFor = Exception.class)` |
| **跨线程或 `@Async` 异步执行** | `TransactionSynchronizationManager` 依赖 `ThreadLocal`，新线程与虚拟线程无法继承绑定连接 | 将数据库写入留在主事务线程，异步逻辑放到事务提交后再触发 |
| **非容器管理对象 / 错配事务管理器 / 非事务引擎** | 手动 `new` 出的实例未经代理；多数据源未指定 `transactionManager`；MySQL 使用 MyISAM 引擎 | 通过依赖注入获取 Bean；多库指定 `@Transactional("orderTxManager")`；确保表引擎为 InnoDB |

> 排查同类自调用时，不建议开启 `exposeProxy = true` 并调用 `AopContext.currentProxy()`，这种写法会让业务代码强耦合 Spring AOP 运行时状态且难以编写普通单元测试。优先拆分出职责清晰的下级服务，或在原地使用 `TransactionTemplate`。

## 与 JdbcClient、JPA、MyBatis 集成及事务边界设计

### Spring Boot 3.4 中的 JdbcClient 事务示例

Spring Framework 6.1（Spring Boot 3.2+）新增了流式 JDBC 客户端 **`JdbcClient`**（`org.springframework.jdbc.core.simple.JdbcClient`），保留了 `JdbcTemplate` 无 ORM 黑盒、SQL 完全可控的优点，同时用统一流式 API 替代了位置参数与命名参数分离的繁琐写法，并原生支持将查询结果直接映射为 Java `record`。

引入 `org.springframework.boot:spring-boot-starter-jdbc` 与数据库驱动（如 `org.postgresql:postgresql` 或测试用 `com.h2database:h2`）后，Spring Boot 3.4 会自动装配 HikariCP `DataSource`、`JdbcClient` 与 `JdbcTransactionManager`：

```java title="src/main/java/demo/LendingService.java（Spring Boot 3.4 JdbcClient + 声明式事务）"
package demo;

import java.util.Optional;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class LendingService {
    private final JdbcClient jdbcClient;

    public LendingService(JdbcClient jdbcClient) {
        this.jdbcClient = jdbcClient;
    }

    public record BookSummary(long id, String title, int copies) {}

    @Transactional(readOnly = true)
    public Optional<BookSummary> findBook(long bookId) {
        return jdbcClient.sql("select id, title, copies from book where id = :id")
            .param("id", bookId)
            .query(BookSummary.class)
            .optional();
    }

    @Transactional(rollbackFor = Exception.class, timeout = 5)
    public void borrow(long bookId, String requestId) {
        int affected = jdbcClient.sql("""
                update book set copies = copies - 1
                where id = :id and copies > 0
                """)
            .param("id", bookId)
            .update();
        if (affected != 1) {
            throw new IllegalStateException("库存不足或图书不存在: " + bookId);
        }
        // 若 requestId 重复触发主键冲突，JdbcClient 翻译为 DuplicateKeyException 并触发整笔事务回滚
        jdbcClient.sql("insert into loan(request_id, book_id) values (:reqId, :bookId)")
            .param("reqId", requestId)
            .param("bookId", bookId)
            .update();
    }
}
```

### 与 JPA、MyBatis 协同的三个关键配置

1. **生产环境显式关闭 Open Session in View（OSIV）**：
   Spring Boot 引入 `spring-boot-starter-data-jpa` 时，`spring.jpa.open-in-view` 默认值为 **`true`**（启动日志会打印 `WARN` 提示）。OSIV 会注册 `OpenEntityManagerInViewInterceptor`，将 `EntityManager` 与底层数据库连接一直持有到整个 HTTP 请求完成（包括 Controller 序列化 JSON 与慢网络写回客户端），既容易掩盖懒加载触发的隐式 N+1 SQL，也会在突发流量或慢客户端场景下迅速耗尽 HikariCP 连接池。生产项目应在 `application.yml` 中关闭它，并改用显式 DTO 投影或 `JOIN FETCH`：

   ```yaml title="src/main/resources/application.yml"
   spring:
     jpa:
       open-in-view: false
   ```

2. **MyBatis 的事务接入机制**：
   引入 `mybatis-spring-boot-starter` 后，Spring 注入的是线程安全的 `SqlSessionTemplate`。每次执行 Mapper 方法时，它都会通过 `TransactionSynchronizationManager` 检查当前线程是否已存在与 `JdbcTransactionManager` 绑定的事务连接，因此 `JdbcClient` 与 MyBatis 可以在同一个 `@Transactional` 方法中无缝共享原子提交与回滚。
3. **慎在同一写事务中混用 JPA 与直接 SQL**：
   当 JPA 实体修改了字段但尚未 `flush()` 时，同事务内的 `JdbcClient` 或 MyBatis 读不到未刷盘的新值；反过来，直接 SQL 修改了数据库行也不会通知 Hibernate 一级缓存（详细原理与规避方式见 [MyBatis 与 Spring Data JPA](../05-data-and-persistence/03-mybatis-and-jpa.md)）。

### 生产级事务边界设计准则

设计服务层事务边界时，应始终围绕**缩短锁与连接持有时间**和**保证跨系统副作用一致**两个目标：

- **事务边界落在应用服务（Service）层**：Controller 只负责参数绑定、鉴权与响应转换（见 [Spring MVC 与 REST API](03-spring-mvc-and-rest-api.md)）；Repository 只负责单次数据访问；由 Service 协调多步写入的原子边界。
- **只读查询加 `@Transactional(readOnly = true)`**：在 JPA/Hibernate 中，`readOnly = true` 会将持久化上下文切换为 `FlushMode.MANUAL` 并跳过实体加载时的脏检查快照复制，减少内存分配与提交阶段全量脏扫描；同时向 JDBC 驱动传递只读标记，便于读写分离路由组件将请求导向只读副本。
- **为事务配置合理的 `timeout`**：避免慢查询或锁等待把工作线程与连接池无限期拖死，并配合连接池与数据库语句超时形成多层兜底（连接池调优见 [JDBC 与 HikariCP 连接池](../05-data-and-persistence/01-jdbc-and-connection-pool.md)）。
- **外部通知与异步任务放到事务提交之后**：如果在 `@Transactional` 方法结束前直接发送消息队列（Kafka/RabbitMQ）或提交 `@Async` 任务（原理见 [线程池与异步编程](../03-concurrency-and-jvm/03-executors-and-async.md)），可能出现两种事故：事务随后回滚却已发出消息，或消费者/异步线程跑得比数据库 `COMMIT` 更快而查不到新写入的数据。借助 Spring 的事件机制与 `@TransactionalEventListener` 可以把通知严格推迟到物理事务提交之后：

```java title="OrderEventFlow.java（提交后再发布异步通知）"
package demo;

import org.springframework.context.ApplicationEventPublisher;
import org.springframework.scheduling.annotation.Async;
import org.springframework.stereotype.Component;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.event.TransactionPhase;
import org.springframework.transaction.event.TransactionalEventListener;

public class OrderEventFlow {

    public record OrderPaidEvent(long orderId, String receiptNo) {}

    @Service
    public static class OrderService {
        private final ApplicationEventPublisher events;

        public OrderService(ApplicationEventPublisher events) {
            this.events = events;
        }

        @Transactional(rollbackFor = Exception.class)
        public void completePayment(long orderId, String receiptNo) {
            // 1. 执行本地数据库状态更新与流水入库...
            // 2. 仅发布领域事件，不在此处直连消息队列
            events.publishEvent(new OrderPaidEvent(orderId, receiptNo));
        }
    }

    @Component
    public static class OrderPaidNotifier {
        @Async
        @TransactionalEventListener(phase = TransactionPhase.AFTER_COMMIT)
        public void onOrderPaid(OrderPaidEvent event) {
            // 只有主事务物理提交成功后才会触发；若主事务回滚，本方法根本不会执行
            // 此处安全执行发送邮件、推送 MQ 或触发下游对账
        }
    }
}
```

> 若在 `AFTER_COMMIT` 监听器内部还需要写入数据库，必须为其标注 `@Transactional(propagation = Propagation.REQUIRES_NEW)`（且搭配 `@Async` 或确保开启新事务）。因为 `AFTER_COMMIT` 触发时外层事务资源尚未完全清理，默认 `REQUIRED` 会加入一个已经提交结束的上下文导致后续写入无法提交。对于不能丢失的强一致消息，仍需在主事务内同库写入本地消息表（Transactional Outbox），再由后台中继任务可靠投递。

## 习题

??? question "习题 1：REQUIRED 内层抛异常被捕获为何依然触发 UnexpectedRollbackException"

    `OrderService.createOrder()` 标注了 `@Transactional`，内部调用了另一个 Bean `CouponService.deduct()`（同样标注了默认的 `@Transactional`）。业务约定“核销优惠券失败时只记录告警，不影响主订单继续创建”，于是开发者写出了如下代码：

    ```java
    @Transactional(rollbackFor = Exception.class)
    public void createOrder(OrderCmd cmd) {
        orderRepo.insert(cmd);
        try {
            couponService.deduct(cmd.couponId());
        } catch (RuntimeException ex) {
            log.warn("优惠券核销失败，按原价继续下单", ex);
        }
    }
    ```

    实际运行中，`couponService.deduct` 抛出了 `IllegalStateException`，日志确实打印了告警，但 `createOrder` 退出时却抛出 `UnexpectedRollbackException`，主订单也被回滚。请解释根因，并对比改用 `NESTED` 与 `REQUIRES_NEW` 两种修复方案的适用边界。

    ??? note "参考解答"

        1. **根因分析**：`deduct` 采用默认传播行为 `REQUIRED`，因此与 `createOrder` 共享同一个物理事务。当 `deduct` 抛出未捕获的 `IllegalStateException` 穿过其事务代理时，`TransactionInterceptor` 将共享的底层事务标记为 `globalRollbackOnly = true`。尽管外层 `createOrder` 用 `try/catch` 吞掉了异常并正常返回，外层代理在提交物理事务时检测到 `rollbackOnly` 标记，只能强制执行回滚并抛出 `UnexpectedRollbackException`。
        2. **方案对比**：
           - **改用 `Propagation.NESTED`**（底层为 JDBC/MyBatis 且数据库支持保存点）：复用同一物理连接，在进入 `deduct` 前创建 JDBC `Savepoint`。`deduct` 失败时仅回滚到保存点，不会污染外层事务状态；且若外层后续发生其他异常回滚，优惠券扣减也会随之整体撤销。注意 `JpaTransactionManager` 默认不支持 `NESTED`。
           - **改用 `Propagation.REQUIRES_NEW`**（或使用 JPA 时的可行方案）：挂起外层连接并开启独立事务，`deduct` 失败仅回滚自身，不影响外层。但若 `deduct` 成功提交而外层订单随后失败回滚，优惠券已被扣减无法随外层自动撤销，需要额外补偿逻辑；同时高并发下必须评估双连接占用带来的连接池耗尽风险。
           - **更稳妥的设计**：先在方法内部通过业务返回值或受检校验避免在预期分支抛出触发回滚的异常，或者给 `deduct` 显式配置 `noRollbackFor`（前提是异常前未执行不可逆写操作）。

??? question "习题 2：REQUIRES_NEW 引发的连接池耗尽死锁推演"

    某服务配置 HikariCP `maximumPoolSize = 16`、`connectionTimeout = 3000ms`，Tomcat 工作线程上限为 `200`。接口 `POST /loans` 进入 `LoanService.apply()`（`@Transactional`），在处理中途调用 `AuditService.record()`（`@Transactional(propagation = Propagation.REQUIRES_NEW)`）。

    压测时并发仅上升到 20，服务即出现大量 `SQLTransientConnectionException: Connection is not available, request timed out after 3000ms`，而数据库 CPU 与慢查询均处于低负载。请说明故障发生的精确过程，并给出至少两种工程改造方案。

    ??? note "参考解答"

        1. **故障过程**：20 个请求同时进入 `LoanService.apply()`，前 16 个线程各自从 HikariCP 借走 1 条物理连接，连接池瞬间占满（剩余 0 条空闲连接）。这 16 个线程执行到 `AuditService.record()` 时，由于传播行为是 `REQUIRES_NEW`，Spring 挂起它们各自持有的外层连接（**不归还连接池**）并再次向池中申请第 2 条连接。此时 16 个线程全部持有 1 条连接并在等待第 2 条连接，互相死等且没有任何线程能释放连接，直到 3000ms 超时全部报错。
        2. **改造方案**：
           - **解耦审计写入时机（推荐）**：将审计记录改为在主事务外写入——通过 `@TransactionalEventListener(phase = TransactionPhase.AFTER_COMMIT)` 配合 `@Async` 异步入库，或用 `TransactionTemplate` 拆分为两个顺序执行的独立短事务（先提交主业务释放连接，再开新事务写审计，或写失败时在 `catch` 块里单独写失败审计）。这样单个线程在任意时刻最多只占用 1 条连接。
           - **若确需同步双连接**：必须保证 `maximumPoolSize > 并发进入该方法的最大线程数 × 2`（例如用信号量或独立舱壁限流把进入外层事务的并发上限压低到连接池容量的一半以下），但这只是防御性止血，架构上仍应优先消除嵌套双连接占用。

??? question "习题 3：事务内发起异步任务导致查询不到新建记录"

    某下单接口在 `@Transactional` 方法中先调用 `orderRepo.save(order)` 插入新订单，紧接着在方法末尾调用 `notificationService.sendReceiptAsync(order.getId())`（该方法标注了 `@Async`，会在独立线程池中根据 `orderId` 重新查库拼装小票内容）。上线后偶发出现异步线程报 `OrderNotFoundException`，重试一次又能查到。请指出问题根因并给出修复方式。

    ??? note "参考解答"

        1. **根因分析**：`orderRepo.save(order)` 写入的行在当前事务真正 `COMMIT` 之前对其他数据库会话不可见（在 `READ COMMITTED` 及以上隔离级别下，其他连接读不到未提交数据；且 JPA 在方法返回前可能尚未 `flush`）。`@Async` 将任务丢入另一条线程执行，该线程无法继承原线程 `ThreadLocal` 中的事务连接，只能开启新的数据库连接去查库。只要异步线程调度得比主线程 `TransactionInterceptor` 提交事务更快，就会查不到刚插入的订单，形成典型的竞态条件。
        2. **修复方式**：
           - 在主事务方法中不直接调用 `@Async` 方法，改为通过 `ApplicationEventPublisher.publishEvent(new OrderCreatedEvent(order.getId()))` 发布领域事件；
           - 在监听器方法上同时标注 `@Async` 与 `@TransactionalEventListener(phase = TransactionPhase.AFTER_COMMIT)`，确保物理事务真正提交落盘后才派发异步任务；
           - 若事件对可靠性有强要求（防进程宕机丢事件），改用本地消息表（Transactional Outbox）随订单在同一个事务内落库，由定时轮询或 CDC 投递到消息队列。

## 参考资料

- [Spring Framework 6.2 · Transaction Management](https://docs.spring.io/spring-framework/reference/data-access/transaction.html)
- [Spring Framework 6.2 · Declarative Transaction Management & @Transactional](https://docs.spring.io/spring-framework/reference/data-access/transaction/declarative/annotations.html)
- [Spring Framework 6.2 · Transaction Propagation](https://docs.spring.io/spring-framework/reference/data-access/transaction/declarative/tx-propagation.html)
- [Spring Framework 6.2 · JdbcClient API](https://docs.spring.io/spring-framework/reference/data-access/jdbc/core.html#jdbc-JdbcClient)
- [Spring Boot 3.4 · Working with SQL Databases](https://docs.spring.io/spring-boot/3.4/reference/data/sql.html)
