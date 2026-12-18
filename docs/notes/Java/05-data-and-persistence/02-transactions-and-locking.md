# 事务隔离级别与锁机制

单条 SQL 的原子性不足以保证复杂业务的状态一致：扣减库存与写入借阅记录必须同生共死，并发转账不能在读取余额与落盘之间把钱“凭空变出”或“静默覆盖”。本文以 **JDK 21 JDBC 事务接口**、**MySQL 8.x InnoDB** 与 **PostgreSQL 17** 为基准，系统梳理 ACID 语义与存储引擎实现、并发读异常与四种隔离级别、InnoDB MVCC ReadView 与间隙锁机制、悲观锁与死锁预防、乐观锁 CAS 重试，以及长事务与大事务的工程治理。

## 事务的 ACID 语义与存储引擎保障

数据库事务（Transaction）将一组读写操作打包为不可分割的逻辑工作单元。ACID 四个属性并非全部由单一机制实现，以 MySQL InnoDB 为例，其语义边界与底层组件对应关系如下：

| 属性 | 核心语义 | InnoDB 底层实现机制 |
| :--- | :--- | :--- |
| **A（Atomicity，原子性）** | 事务内全部修改要么一起生效，要么在失败/回滚时彻底撤销 | **Undo Log（回滚日志）**：每次修改前先记下旧版本镜像；执行 `ROLLBACK` 或崩溃恢复时按逆序回放 Undo Log 还原数据 |
| **C（Consistency，一致性）** | 事务前后数据库始终满足完整性约束与业务不变式（如转账总金额不变） | 数据库层依靠主键、唯一索引、外键与 `CHECK` 约束；业务层依靠原子性、隔离性、持久性与正确的应用逻辑共同达成 |
| **I（Isolation，隔离性）** | 并发执行的多个事务彼此看不到对方未完成的中间状态，避免互相干扰 | **MVCC（多版本并发控制）** 处理无锁快照读，**行锁/间隙锁/临键锁** 处理并发写与当前读 |
| **D（Durability，持久性）** | 一旦 `COMMIT` 返回成功，即使随后断电或宕机，已提交数据不会丢失 | **WAL（Write-Ahead Logging）与 Redo Log**：提交时先将物理页变更顺序追加写入 Redo Log 并刷盘（`innodb_flush_log_at_trx_commit=1`），避免随机刷脏页拖慢提交；辅以 Doublewrite Buffer 防止数据页半写损坏 |

在原生 JDBC 中，连接默认处于 `autoCommit = true` 模式，每执行一条 DML 都会隐式提交一个独立事务。需要多条语句共享事务边界时，必须显式关闭自动提交并在异常路径回滚：

```java title="JdbcTransferTemplate.java（原生 JDBC 事务边界与保存点示例）"
import java.math.BigDecimal;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.SQLException;
import java.sql.Savepoint;
import javax.sql.DataSource;

public class JdbcTransferTemplate {
    public void transfer(DataSource ds, long fromId, long toId, BigDecimal amount) throws SQLException {
        try (Connection conn = ds.getConnection()) {
            boolean previousAutoCommit = conn.getAutoCommit();
            conn.setAutoCommit(false);
            try {
                // 主转账逻辑：扣款与入账在同一事务内
                updateBalance(conn, fromId, amount.negate());
                updateBalance(conn, toId, amount);

                // 可选操作（如记录非关键积分）使用 Savepoint，失败时局部回滚不影响主转账
                Savepoint beforeBonus = conn.setSavepoint("before_bonus");
                try {
                    recordBonusPoints(conn, fromId, 10);
                } catch (SQLException bonusEx) {
                    conn.rollback(beforeBonus);
                }
                conn.commit();
            } catch (SQLException ex) {
                conn.rollback();
                throw ex;
            } finally {
                conn.setAutoCommit(previousAutoCommit);
            }
        }
    }

    private void updateBalance(Connection conn, long accountId, BigDecimal delta) throws SQLException {
        String sql = "UPDATE account SET balance = balance + ? WHERE id = ? AND balance + ? >= 0";
        try (PreparedStatement ps = conn.prepareStatement(sql)) {
            ps.setBigDecimal(1, delta);
            ps.setLong(2, accountId);
            ps.setBigDecimal(3, delta);
            if (ps.executeUpdate() != 1) {
                throw new SQLException("余额不足或账户不存在: " + accountId);
            }
        }
    }

    private void recordBonusPoints(Connection conn, long accountId, int points) throws SQLException {
        try (PreparedStatement ps = conn.prepareStatement(
            "INSERT INTO bonus_log (account_id, points) VALUES (?, ?)")) {
            ps.setLong(1, accountId);
            ps.setInt(2, points);
            ps.executeUpdate();
        }
    }
}
```

> 在 Spring Boot 应用中，通常不再手工编写 `setAutoCommit`/`commit`/`rollback`，而是通过声明式 `@Transactional` 或 `TransactionTemplate` 统一管理事务与连接绑定（详见 [数据访问与事务管理](../spring-boot/04-data-access-and-tx.md)）。

## 并发读异常与 SQL 标准四种隔离级别

完全串行执行所有事务虽然不会出现任何并发错误，但吞吐量极低。SQL-92 标准按放宽隔离的程度定义了四个隔离级别，先明确其要限制的并发异常现象：

- **脏写（Dirty Write）**：事务 B 覆盖了事务 A 尚未提交的写入；若 A 回滚，可能连同 B 的修改一起抹掉。主流数据库在任何隔离级别下都通过行排他锁禁止脏写。
- **脏读（Dirty Read）**：事务 B 读取了事务 A 修改但尚未提交的数据，随后 A 回滚，B 拿到了从未在数据库中正式存在过的“脏值”。
- **不可重复读（Non-Repeatable Read）**：事务 B 在同一事务内先后两次读取同一行，期间事务 A 修改并提交了该行，导致 B 两次读出的列值不一致。
- **幻读（Phantom Read）**：事务 B 在同一事务内按相同范围条件查询两次（如 `WHERE status = 'OPEN'`），期间事务 A 插入或删除了符合该条件的新行并提交，导致 B 第二次查询的结果集行数增多或减少。
- **更新丢失（Lost Update）与写偏斜（Write Skew）**：两个事务先各自读取旧值（例如都读到库存 `1` 或值班人数 `2`），再基于旧值在应用层计算并写回；即使在快照隔离下，若修改的是不同行（例如两位值班医生同时看到有 2 人在岗而各自申请请假），提交后仍会打破“至少 1 人值班”的联合业务不变式，必须借助显式行锁或可串行化隔离来防止。

### SQL 标准隔离级别与主流数据库实际行为

SQL 标准只规定了每个隔离级别**最低必须排除的异常**，具体数据库引擎可以提供更强的实现保证：

| 隔离级别（JDBC 常量） | 脏读 | 不可重复读 | 幻读（SQL 标准） | MySQL InnoDB 行为 | PostgreSQL 17 行为 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `READ UNCOMMITTED` (`TRANSACTION_READ_UNCOMMITTED`) | 可能 | 可能 | 可能 | 直接读取最新未提交行版本，线上基本不使用 | 内部自动等同于 `READ COMMITTED`，不发生脏读 |
| `READ COMMITTED` (`TRANSACTION_READ_COMMITTED`) | 禁止 | 可能 | 可能 | 每次快照读新建 ReadView；关闭大多数间隙锁（默认用于很多高并发 OLTP 业务） | **默认级别**；MVCC 读已提交快照 |
| `REPEATABLE READ` (`TRANSACTION_REPEATABLE_READ`) | 禁止 | 禁止 | 可能（标准允许） | **默认级别**；事务内复用首次 ReadView（快照读无幻读）+ Next-Key Lock（当前读防幻读） | 快照隔离，亦不会出现幻读，但并发写同一行直接报序列化错误 `40001` |
| `SERIALIZABLE` (`TRANSACTION_SERIALIZABLE`) | 禁止 | 禁止 | 禁止 | 普通 `SELECT` 隐式转为 `SELECT ... FOR SHARE`（读也加锁，并发极低） | 采用 SSI（可串行化快照隔离），无读锁，检测到读写环路冲突时抛 `40001` 要求重试 |

在 JDBC 中可通过 `conn.setTransactionIsolation(Connection.TRANSACTION_READ_COMMITTED)` 针对单次连接会话调整隔离级别。需注意隔离级别必须在事务开始（执行第一条语句）之前设置，且使用连接池归还连接时应依赖连接池重置机制（如 HikariCP 的 `dirtyBits`，见 [JDBC 与 HikariCP 连接池](01-jdbc-and-connection-pool.md)）避免污染后续借用方。

## MySQL InnoDB MVCC、ReadView 与间隙锁机制

理解 InnoDB 的并发控制，核心是分清**无锁的 MVCC 快照读**与**加锁的当前读**两条路径。

### 行记录隐藏列与 Undo Log 版本链

InnoDB 聚簇索引的每一行记录除了业务列外，还维护着引擎内部隐藏列：

- **`DB_TRX_ID`（6 字节）**：最近一次插入或修改该行记录的事务 ID（全局单调递增）。
- **`DB_ROLL_PTR`（7 字节）**：回滚指针，指向 Undo Log 中该行上一次修改前的历史版本记录。
- **`DB_ROW_ID`（6 字节，可选）**：表未显式定义主键且无非空唯一索引时，InnoDB 自动生成的隐藏聚簇主键。

当多个事务连续修改同一行时，旧版本不会立刻覆盖消失，而是通过 `DB_ROLL_PTR` 串联成一条从新到旧的**版本链**。

### ReadView 结构与可见性判定算法

当事务执行普通 `SELECT`（快照读）时，InnoDB 依据当前活跃事务状态构建一个 **ReadView（一致性视图）**，包含四个字段：

- `m_ids`：生成 ReadView 这一刻，系统中所有**活跃（已启动但未提交）**的读写事务 ID 列表。
- `min_trx_id`：`m_ids` 中的最小事务 ID。
- `max_trx_id`：生成 ReadView 时，系统**预分配给下一个新事务的 ID**（注意不是 `m_ids` 的最大值，而是当前最大已分配 ID 加 1）。
- `creator_trx_id`：创建该 ReadView 的当前事务自身 ID（只读事务为 `0`）。

访问某一行记录时，InnoDB 取出当前版本的 `trx_id = DB_TRX_ID`，按以下流程决定该版本是否对当前事务可见：

```mermaid
flowchart TD
    START["读取版本链当前节点 (trx_id)"] --> C1{"trx_id == creator_trx_id?"}
    C1 -->|"是：本事务自己修改"| VIS["该版本可见，返回记录"]
    C1 -->|"否"| C2{"trx_id < min_trx_id?"}
    C2 -->|"是：快照前已提交"| VIS
    C2 -->|"否"| C3{"trx_id >= max_trx_id?"}
    C3 -->|"是：快照后才开启"| PREV["不可见，沿 DB_ROLL_PTR 查上一版本"]
    C3 -->|"否：落在 min 与 max 之间"| C4{"trx_id 在 m_ids 列表中?"}
    C4 -->|"是：快照时仍未提交"| PREV
    C4 -->|"否：快照前已提交"| VIS
    PREV -->|"版本链为空"| NONE["记录对当前事务不可见"]
    PREV -->|"存在旧版本"| START
```

**`READ COMMITTED` 与 `REPEATABLE READ` 在 MVCC 上的唯一差异就在于 ReadView 的生成时机**：

- **`READ COMMITTED`**：事务内**每一次普通 `SELECT`** 都会重新生成一个全新的 ReadView。只要其他事务在两次查询之间提交，它的事务 ID 就会从新的 `m_ids` 中移出，因此第二次查询立刻能看到新提交的数据。
- **`REPEATABLE READ`**：仅在事务内**第一次执行普通 `SELECT`** 时生成一次 ReadView，整个事务后续所有普通 `SELECT` 均复用同一个 ReadView，因此始终看到同一时刻的一致性快照。

### 快照读、当前读与 RR 下的“幻影行反弹”

- **快照读（Snapshot Read）**：不带锁子句的普通 `SELECT ... FROM ...`。走 MVCC 版本链，不加任何行锁，读写彼此不阻塞。
- **当前读（Current Read）**：读取记录的**最新已提交版本**并对索引加锁。包括 `SELECT ... FOR UPDATE`、`SELECT ... FOR SHARE`（旧称 `LOCK IN SHARE MODE`），以及所有写操作 `INSERT`、`UPDATE`、`DELETE`。

在 InnoDB 默认的 `REPEATABLE READ` 下，如果事务内**混用快照读与当前读**，仍会观测到意料之外的“幻影行”：

1. 事务 A（`trx_id = 100`）先执行 `SELECT * FROM book WHERE id > 5`（快照读），生成 ReadView（`max_trx_id = 101`），读到 1 行（`id = 7`）。
2. 事务 B（`trx_id = 101`）插入 `id = 8` 并提交。
3. 事务 A 再次执行普通 `SELECT`，因为 `101 >= max_trx_id`，看不到 `id = 8`（快照一致）。
4. 事务 A 接着执行 `UPDATE book SET copies = copies + 1 WHERE id > 5`（当前读），这会命中并修改刚刚 B 提交的 `id = 8`，把 `id = 8` 的 `DB_TRX_ID` 改写为 `100`（A 自己的 ID）。
5. 事务 A 再执行普通 `SELECT`，按照 `trx_id == creator_trx_id` 规则，`id = 8` 突然变得可见，结果集多出了一行。

因此，当事务需要基于查询范围做排他决策并写入时，应从第一条查询起就使用当前读（`SELECT ... FOR UPDATE`），避免中途快照读与当前读混用。

### InnoDB 锁粒度与间隙锁、临键锁

InnoDB 的行级锁是**加在索引记录上，而非物理数据行上**。按作用范围划分，主要有五类锁：

| 锁类型 | 粒度 | 核心作用与兼容关系 |
| :--- | :--- | :--- |
| **意向锁（IS / IX）** | 表级 | 事务在加行级共享锁（S）或排他锁（X）前，先在表上加意向共享锁（IS）或意向排他锁（IX）。用于让表级锁快速感知表内是否已有行锁；**IS 与 IX 之间完全兼容**，不会互相阻塞普通行写 |
| **记录锁（Record Lock）** | 索引单行 | 锁定单条索引记录。若 `UPDATE`/`DELETE` 的 `WHERE` 条件无法命中任何索引，InnoDB 会扫描整个聚簇索引，在 RR 下逐一锁住全表记录与所有间隙，事实退化为表锁 |
| **间隙锁（Gap Lock）** | 索引开区间 `(a, b)` | 锁住两条索引记录之间的空隙，阻止其他事务向该区间 `INSERT` 新行。**仅在 `REPEATABLE READ` 及以上生效**；**两个事务可以同时持有同一区间的 Gap Lock（互相兼容）** |
| **临键锁（Next-Key Lock）** | 左开右闭区间 `(a, b]` | Record Lock 与 Gap Lock 的组合，是 InnoDB 在 RR 隔离级别下当前读的默认加锁单位，用于同时锁住命中的记录及它前面的间隙，防止当前读出现幻读 |
| **插入意向锁（Insert Intention Lock）** | 间隙等待标记 | 事务执行 `INSERT` 时，若目标位置已被其他事务的 Gap Lock 锁住，当前事务进入等待并生成一个插入意向锁；多个不冲突主键的 `INSERT` 之间互不阻塞，但与已存在的 Gap Lock 互斥 |

以 MySQL 8.x 在 RR 下的加锁退化规则为例，假设表中有索引键值 `5, 10, 15`（划分出 `(-∞, 5]`、`(5, 10]`、`(10, 15]`、`(15, +∞)` 四个临键区间）：

1. **唯一索引等值命中**（`WHERE id = 10 FOR UPDATE`）：Next-Key Lock 退化为单条 `id = 10` 的 **Record Lock**，不影响相邻间隙插入。
2. **唯一索引等值未命中**（`WHERE id = 12 FOR UPDATE`）：退化为覆盖 `12` 的 **Gap Lock `(10, 15)`**，禁止其他事务插入 `11`～`14`。
3. **普通非唯一索引等值查询**（`WHERE idx_code = 10 FOR UPDATE`）：向右遍历直到第一个不满足条件的值 `15`，除了锁住所有 `idx_code = 10` 对应的记录及其聚簇索引主键外，还会保留 `(10, 15)` 的 Gap Lock，防止再插入新的 `idx_code = 10`。
4. **范围查询**（`WHERE id >= 10 AND id < 15 FOR UPDATE`）：会锁定命中记录及边界间隙，并发写入落入该范围会被阻塞。

## 悲观锁、死锁成因与工程预防

### 悲观锁与 `NOWAIT` / `SKIP LOCKED`

悲观锁假设并发冲突概率高，在读取数据时即通过 `SELECT ... FOR UPDATE` 抢占排他锁，直至事务提交或回滚才释放。适合热点账户扣款、读后需依据多个字段复杂判断再更新的场景。

MySQL 8.0+ 与 PostgreSQL 还提供了两种实用的非阻塞锁定变体：

- **`SELECT ... FOR UPDATE NOWAIT`**：如果目标行已被其他事务锁定，不等到 `innodb_lock_wait_timeout`（MySQL 默认 50 秒），而是**立即报错返回**（MySQL Error `3572` / PostgreSQL SQLState `55P03`），适合前端快速提示“当前记录正在被编辑，请稍后再试”。
- **`SELECT ... FOR UPDATE SKIP LOCKED`**：自动跳过已被其他事务锁定的行，只锁定并返回未被占用的行。这是用关系型数据库实现轻量任务队列、工单派发、多 Worker 抢占待处理订单的常用写法：

```sql
-- 多个 Worker 并发拉取待派发任务，互不阻塞且绝不重复领取同一行
SELECT id, payload
FROM outbox_event
WHERE status = 'PENDING'
ORDER BY id ASC
LIMIT 10
FOR UPDATE SKIP LOCKED;
```

### 两类典型死锁成因

死锁指两个或多个事务互相持有对方需要的锁并循环等待。InnoDB 默认开启死锁检测（`innodb_deadlock_detect=ON`），检测到环路后会立即回滚 undo 日志量较小的事务，抛出 **MySQL Error `1213`（SQLState `40001`）**。线上最常见两类死锁：

1. **资源交叉加锁（AB-BA 死锁）**：事务 1 先锁 `id = 7` 再申请锁 `id = 9`；与此同时事务 2 先锁 `id = 9` 再申请锁 `id = 7`。只要应用层涉及多行更新（如账户双向转账、批量扣减多件商品库存），未规范加锁次序就必然在高并发下触发。
2. **RR 间隙锁 + 插入意向锁死锁**：在默认 RR 级别下，事务 1 与事务 2 同时执行 `SELECT ... WHERE biz_no = 'X' FOR UPDATE`（该记录尚不存在）。因为 Gap Lock 之间互相兼容，两个事务**同时成功拿到同一区间的 Gap Lock**；紧接着双方发现记录不存在，都去执行 `INSERT INTO ... VALUES ('X', ...)` 申请插入意向锁——事务 1 等待事务 2 释放 Gap Lock，事务 2 等待事务 1 释放 Gap Lock，瞬间形成死锁。

### 死锁排查与四条工程预防手段

排查死锁时，在 MySQL 中执行 `SHOW ENGINE INNODB STATUS` 查看 `LATEST DETECTED DEADLOCK` 段落，或在生产配置 `innodb_print_all_deadlocks=ON` 将全部死锁详情记录到错误日志，重点观察两个事务各自持有的锁类型（`lock_mode X locks rec but not gap` 还是 `locks gap before rec`）及等待的索引。

从工程根源减少死锁的四项措施：

1. **全局统一加锁顺序**：所有涉及多行锁定的 SQL（如双向转账、批量扣库存），在进入数据库前先按主键 ID 升序排列（`SELECT ... WHERE id IN (?, ?) ORDER BY id ASC FOR UPDATE`），彻底打破循环等待条件。
2. **确保条件命中精准索引**：通过 `EXPLAIN` 验证所有 `UPDATE`、`DELETE` 和 `FOR UPDATE` 语句走高选择性索引，消除全表扫描锁冲突。
3. **按需将隔离级别降为 `READ COMMITTED`**：如果业务不依赖整个事务内的可重复快照，也不依赖间隙锁防范围幻读，将 MySQL 隔离级别调整为 RC（同时保持 `binlog_format=ROW`）可以关闭绝大部分 Gap Lock，显著减少高并发插入与范围更新死锁。
4. **缩短持锁时间与收紧锁等待超时**：把 `innodb_lock_wait_timeout` 从默认 50s 调低到 5s～10s，并针对并发死锁错误在事务外层实现有界重试。

以下纯 JDK 21 程序用 `ReentrantLock` 直观演示了“按资源 ID 严格升序加锁”如何在高并发双向转账中彻底消除 AB-BA 死锁并保持总资金守恒（锁实现细节见 [JUC 锁与并发集合](../03-concurrency-and-jvm/02-juc-locks-and-collections.md)）：

```java title="LockOrderTransferDemo.java"
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.locks.ReentrantLock;

public class LockOrderTransferDemo {
    static final class Account {
        final long id;
        long balance;
        final ReentrantLock lock = new ReentrantLock();

        Account(long id, long balance) {
            this.id = id;
            this.balance = balance;
        }
    }

    static boolean transfer(Account from, Account to, long amount) {
        if (from.id == to.id || amount <= 0) {
            throw new IllegalArgumentException("非法转账参数");
        }
        // 统一按账户 ID 升序加锁，打破循环等待条件（等价于 SQL 中按主键 ORDER BY id 锁定）
        Account first = from.id < to.id ? from : to;
        Account second = from.id < to.id ? to : from;

        first.lock.lock();
        try {
            second.lock.lock();
            try {
                if (from.balance < amount) {
                    return false;
                }
                from.balance -= amount;
                to.balance += amount;
                return true;
            } finally {
                second.lock.unlock();
            }
        } finally {
            first.lock.unlock();
        }
    }

    public static void main(String[] args) throws InterruptedException {
        Account acc7 = new Account(7L, 1000L);
        Account acc9 = new Account(9L, 1000L);
        int rounds = 500;
        var done = new CountDownLatch(2);

        try (var pool = Executors.newFixedThreadPool(2)) {
            pool.execute(() -> {
                for (int i = 0; i < rounds; i++) {
                    transfer(acc7, acc9, 1L);
                }
                done.countDown();
            });
            pool.execute(() -> {
                for (int i = 0; i < rounds; i++) {
                    transfer(acc9, acc7, 1L);
                }
                done.countDown();
            });
            done.await();
        }

        System.out.println("完成双向并发转账轮次: " + (rounds * 2));
        System.out.println("账户 7 余额: " + acc7.balance);
        System.out.println("账户 9 余额: " + acc9.balance);
        System.out.println("总资金守恒: " + (acc7.balance + acc9.balance));
    }
}
```

**输出**

```text
完成双向并发转账轮次: 1000
账户 7 余额: 1000
账户 9 余额: 1000
总资金守恒: 2000
```

## 乐观锁、条件更新（CAS）与重试策略

### 版本号 CAS 与条件原子更新

乐观锁假设多数读取不会立刻撞上并发写，读取阶段不持有数据库行锁，而在最终更新时利用单条 `UPDATE` 语句的原子行锁做 Compare-And-Swap（CAS），并严格检查 `executeUpdate()` 返回的影响行数：

- **通用版本号乐观锁**：在表上增加 `version BIGINT NOT NULL DEFAULT 0` 列。先读出实体与 `version = v`，修改后提交：

```sql
UPDATE sales_order
SET status = 'PAID', paid_at = NOW(), version = version + 1
WHERE id = ? AND version = ?;
```

若 `executeUpdate()` 返回 `1`，说明提交期间无人修改该行；若返回 `0`，说明其他事务已经抢先递进了版本号，当前修改失败，需重新读取最新数据并决定重试或返回冲突提示（HTTP `409 Conflict`）。使用 MyBatis 或 Spring Data JPA 时，也可以交由框架的乐观锁插件或 `@Version` 自动拼装该条件（见 [MyBatis 与 Spring Data JPA](03-mybatis-and-jpa.md)）。

- **业务条件原子更新（扣减类场景优先）**：对库存扣减、优惠券核销、余额消费等数值操作，如果套用通用 `version` 字段，100 个用户同时抢购 100 件商品时，同一毫秒内只有 1 个人能匹配旧 `version`，其余 99 人全部无谓失败重试。改为直接在 `WHERE` 条件中约束业务边界即可大幅提高并发成功率：

```sql
-- 无需先查 version，单条 SQL 依靠行锁串行扣减并防超卖
UPDATE sku_stock
SET available = available - ?
WHERE sku_id = ? AND available >= ?;
```

### 悲观锁与乐观锁的工程选型对比

| 维度 | 悲观锁（`SELECT ... FOR UPDATE`） | 乐观锁（版本号 / 条件 CAS） |
| :--- | :--- | :--- |
| 锁持有时机 | 从读取开始持锁直到事务提交 | 仅在最终 `UPDATE` 执行瞬间持有行锁 |
| 读多写少场景 | 额外锁开销且容易引发锁等待链 | 几乎零锁竞争，吞吐高 |
| 极端写热点（高冲突） | 排队串行执行，成功率稳定（需控制队列长度） | 通用版本号方案会产生大量无效重试与 CPU 空转；条件原子更新则表现良好 |
| 跨用户交互（编辑表单） | 严禁在用户思考的几分钟内持数据库行锁 | 极适合：表单携带 `version` 隐藏字段提交，冲突时提示刷新合并 |
| 失败与重试成本 | 可能触发死锁回滚，需从事务入口重试 | 冲突时由应用层显式捕获影响行数 `0` 并重试或报错 |

### 可重试并发异常分类与有界重试实现

无论采用乐观锁还是悲观锁，面对死锁（`SQLState 40001` / `40P01` / MySQL `1213`）、锁等待超时或版本号冲突，重试都必须遵守三条原则：

1. **区分可重试异常与业务/约束异常**：唯一索引冲突（PostgreSQL `23505` / MySQL `1062`）、外键约束失败或参数校验错误重试一万次也不会成功，必须直接快速失败。
2. **从事务最外层完整重跑**：死锁回滚会撤销整个事务，重试必须重新开启事务、重新读取最新数据并重新计算，绝不能在已损坏的连接或旧快照上重试单条 SQL。
3. **设定最大次数并确认无不可逆外部副作用**：重试上限通常为 `3`～`5` 次，每次间隔加入短退避与抖动，且事务块内不得包含发短信、扣外部渠道款等不可回滚调用。

以下纯 JDK 21 示例展示了基于 `SQLState` 与乐观锁异常分类的有界重试骨架：

```java title="OptimisticRetryDemo.java"
import java.sql.SQLException;
import java.util.concurrent.atomic.AtomicInteger;

public class OptimisticRetryDemo {
    static final class OptimisticLockException extends RuntimeException {
        OptimisticLockException(String message) {
            super(message);
        }
    }

    @FunctionalInterface
    interface TxWork<T> {
        T execute() throws SQLException;
    }

    static boolean isRetryable(Throwable ex) {
        if (ex instanceof OptimisticLockException) {
            return true;
        }
        if (ex instanceof SQLException sqlEx) {
            String state = sqlEx.getSQLState();
            int vendorCode = sqlEx.getErrorCode();
            // SQLState 40001: 序列化失败/MySQL 死锁；40P01: PostgreSQL 死锁；MySQL 1213/1205
            return "40001".equals(state)
                || "40P01".equals(state)
                || vendorCode == 1213
                || vendorCode == 1205;
        }
        return false;
    }

    static <T> T runWithRetry(int maxAttempts, TxWork<T> work) throws SQLException {
        for (int attempt = 1; attempt <= maxAttempts; attempt++) {
            try {
                return work.execute();
            } catch (SQLException | OptimisticLockException ex) {
                if (!isRetryable(ex) || attempt == maxAttempts) {
                    throw ex;
                }
                System.out.println("第 " + attempt + " 次遇到并发冲突，准备重试: " + ex.getMessage());
            }
        }
        throw new IllegalStateException("不可达分支");
    }

    public static void main(String[] args) throws SQLException {
        // 场景 1：模拟版本号 CAS 冲突两次后在第 3 次提交成功
        AtomicInteger counter = new AtomicInteger();
        String result = runWithRetry(4, () -> {
            int n = counter.incrementAndGet();
            if (n < 3) {
                throw new OptimisticLockException("影响行数为 0 (version 已变化)");
            }
            return "订单状态更新成功 (version=3)";
        });
        System.out.println("场景 1 结果: " + result);

        // 场景 2：唯一索引冲突 (SQLState 23505) 属于业务约束错误，不重试直接失败
        try {
            runWithRetry(4, () -> {
                throw new SQLException("duplicate key value violates unique constraint", "23505", 0);
            });
        } catch (SQLException ex) {
            System.out.println("场景 2 快速失败: SQLState=" + ex.getSQLState() + ", msg=" + ex.getMessage());
        }
    }
}
```

**输出**

```text
第 1 次遇到并发冲突，准备重试: 影响行数为 0 (version 已变化)
第 2 次遇到并发冲突，准备重试: 影响行数为 0 (version 已变化)
场景 1 结果: 订单状态更新成功 (version=3)
场景 2 快速失败: SQLState=23505, msg=duplicate key value violates unique constraint
```

## 长事务与大事务的工程危害

在生产数据库事故中，长时间不提交的**长事务**与单次修改几十万行的**大事务**远比单个慢查询更具破坏力，往往会引发连锁雪崩：

1. **Undo Log 持续膨胀与 Purge 停滞**：只要系统中存在一个在 2 小时前开启、一直未提交的 ReadView，InnoDB 的后台 Purge 线程就无法回收这 2 小时内任何被更新或删除记录的历史版本（因为该老事务随时可能按旧快照读到它们）。结果是 Undo 表空间暴涨、Buffer Pool 被历史版本塞满，并且所有并发查询都要沿着极长的版本链逐节点回溯，导致整库 RT 直线恶化。
2. **行锁与元数据锁（MDL）长时间阻塞**：长事务不仅久占行锁导致写请求堆积，还会持有表的共享元数据锁（MDL Read Lock）。一旦运维在此时执行在线加字段或建索引的 DDL（需申请 MDL Write Lock），DDL 会被长事务卡住，紧接着之后到达的**所有普通读写请求又会被排队的 DDL 卡住**，几秒钟内拖垮整张表的全部访问。
3. **连接池被占死**：一个未提交的事务在结束前必须独占其绑定的物理 JDBC 连接。少量长事务就能把原本健康的 HikariCP 连接池打满，使无关接口全线报 `connectionTimeout`。
4. **主从复制延迟与巨量回滚**：MySQL 只有在事务提交时才会把完整 Binlog 落盘并同步给从库；单事务更新 50 万行会造成从库秒级乃至分钟级复制延迟，且一旦中途失败回滚，恢复耗时可能数倍于正向执行时间。

### 生产治理清单

- **严格剥离事务内的非数据库 I/O**：严禁在事务中调用外部 HTTP/RPC 接口、发邮件、上传对象存储或执行耗时文件解析。需要“业务落库后可靠通知下游”时，采用**本地消息表（Transactional Outbox）**模式：在同一事务内写入业务行与待发事件行，事务提交后再由异步轮询或 CDC 组件（如 Debezium）投递消息。
- **大批量写操作拆分为游标分批提交**：数据归档、历史订正按主键范围切分为每批 `500`～`2000` 行独立事务提交（`WHERE id > last_id ORDER BY id LIMIT 1000`），批间加入短休眠把负载与复制延迟平滑摊开。
- **避免对纯查询盲目开启长事务**：不需要跨多条 SQL 一致性快照的只读查询直接以自动提交模式执行，防止意外打开长期活跃的 ReadView。
- **线上持续巡检长事务**：在 MySQL 监控系统中定时检查 `information_schema.innodb_trx`，对持续时间超过阈值（例如 `> 30s`）的未提交事务及时告警定位：

```sql
SELECT trx_id, trx_state, trx_started, trx_mysql_thread_id, trx_rows_modified, trx_query
FROM information_schema.innodb_trx
WHERE TIMESTAMPDIFF(SECOND, trx_started, NOW()) > 30
ORDER BY trx_started ASC;
```

## 习题

??? question "习题 1：手工推演 InnoDB 在 RC 与 RR 下的 ReadView 可见性"

    表 `account(id PRIMARY KEY, balance INT)` 中初始记录 `(id=1, balance=100)`，其 `DB_TRX_ID = 50`（已提交）。现有三个并发事务按如下时间线执行：

    - `t1`：事务 A（`trx_id = 100`）开启，执行 `SELECT balance FROM account WHERE id = 1`；
    - `t2`：事务 B（`trx_id = 101`）开启，执行 `UPDATE account SET balance = 200 WHERE id = 1`（尚未提交）；
    - `t3`：事务 C（`trx_id = 102`）开启，执行 `SELECT balance FROM account WHERE id = 1`；
    - `t4`：事务 B 提交；
    - `t5`：事务 A 再次执行 `SELECT balance FROM account WHERE id = 1`，事务 C 也再次执行普通 `SELECT`；
    - `t6`：事务 A 执行 `UPDATE account SET balance = balance + 10 WHERE id = 1`，随后再执行一次普通 `SELECT`。

    分别分析在 MySQL InnoDB 的 **`READ COMMITTED`** 与 **`REPEATABLE READ`** 隔离级别下，`t3`、`t5` 和 `t6` 最后一次 `SELECT` 各自读到的 `balance` 值，并说明原因。

    ??? note "参考解答"

        - **`t3` 时刻（事务 C 首次查询）**：此时事务 B（`101`）尚未提交，处于活跃列表 `m_ids` 中（`m_ids = [100, 101, 102]`）。记录最新版本的 `DB_TRX_ID = 101` 在 `m_ids` 内，因此无论 RC 还是 RR，事务 C 均判定 `balance = 200` 不可见，沿 `DB_ROLL_PTR` 回溯到 `DB_TRX_ID = 50`（`< min_trx_id`），读到 **`100`**。
        - **`t5` 时刻（事务 B 已提交）**：
          - 在 **`READ COMMITTED`** 下，事务 A 与 C 都会在 `t5` 重新生成新的 ReadView，此时 `101` 已不在 `m_ids` 中且 `< max_trx_id`，因此事务 A 和事务 C 均读到 **`200`**。
          - 在 **`REPEATABLE READ`** 下，事务 A 复用 `t1` 时的 ReadView（`max_trx_id = 101`，判定 `101 >= 101` 不可见），事务 C 复用 `t3` 时的 ReadView（`101` 仍在 `t3` 的 `m_ids` 中，不可见），因此事务 A 和事务 C 均继续读到 **`100`**。
        - **`t6` 时刻（事务 A 执行 `UPDATE` 后的查询）**：`UPDATE` 属于**当前读**，不会看快照，而是直接读取最新已提交版本 `200`，加排他锁并将其改为 **`210`**，同时把该行的 `DB_TRX_ID` 改写为 `100`（A 自己的 ID）。随后事务 A 再做普通 `SELECT` 时，命中 `trx_id == creator_trx_id` 规则，因此在 RC 和 RR 下事务 A 最终都会读到 **`210`**。

??? question "习题 2：诊断 RR 下未命中索引与间隙锁引发的线上锁故障"

    某订单表 `orders(id BIGINT PRIMARY KEY, order_no VARCHAR(64) UNIQUE, user_id BIGINT, status VARCHAR(16))` 在 MySQL 8.4 默认 RR 隔离级别下运行，`user_id` 列上尚未建索引。运维先后收到两类告警：

    1. 客服后台按用户批量取消草稿订单：`UPDATE orders SET status = 'CANCELLED' WHERE user_id = 888 AND status = 'DRAFT'`，该语句执行期间，其他无关用户的下单与支付全线超时；
    2. 两个并发支付回调线程对同一笔尚未入库的流水号执行幂等检查：`SELECT id FROM orders WHERE order_no = 'PAY-999' FOR UPDATE`，发现记录不存在后各自执行 `INSERT INTO orders(order_no, ...) VALUES ('PAY-999', ...)`，高并发下频繁抛出 `Deadlock found when trying to get lock`。

    请分别解释两个故障的底层锁机制，并给出修复方案。

    ??? note "参考解答"

        1. **故障一（无索引导致全表锁）**：`user_id` 与 `status` 均无索引，`UPDATE` 只能全表扫描聚簇索引。在 RR 隔离级别下，InnoDB 会对扫描过的每一条聚簇索引记录及其间隙全部加上 Next-Key Lock（即使部分行不满足条件，在事务提交前也不释放锁或受限于优化策略仍大面积加锁），导致整张表的其他用户读写与插入全部阻塞。**修复**：为 `(user_id, status)` 建立联合索引，使 `UPDATE` 仅锁定该用户对应的极少数索引记录；若一次取消行数仍较多，改为先查主键列表再分批按主键更新。
        2. **故障二（间隙锁 + 插入意向锁死锁）**：唯一索引 `order_no = 'PAY-999'` 查询未命中，RR 下两个事务都会在覆盖 `'PAY-999'` 的区间上加上 Gap Lock；因为 Gap Lock 彼此兼容，两事务均成功拿到锁。随后两事务各自执行 `INSERT` 申请插入意向锁，均需等待对方释放 Gap Lock，立刻触发死锁。**修复**：不要用 `SELECT ... FOR UPDATE` 预先检查不存在的行再插入，直接依赖 `order_no` 上的 `UNIQUE` 唯一约束执行 `INSERT`（或 `INSERT IGNORE`），捕获唯一冲突异常（MySQL `1062` / SQLState `23000`）作为幂等已存在分支处理；如业务整体允许，也可将库隔离级别调整为 `READ COMMITTED` 减少 Gap Lock 冲突。

??? question "习题 3：设计高并发下单扣库存与下游通知的并发控制方案"

    某电商下单接口需完成三个步骤：① 扣减商品 SKU 库存（不能超卖）；② 写入订单主表与明细表；③ 向用户发送短信通知并推送消息到 MQ 触发物流履约。

    请回答：
    1. 扣减库存为何优先推荐 `UPDATE sku SET stock = stock - ? WHERE id = ? AND stock >= ?` 而不是“先查 `version` 再按 `version` 乐观锁更新”？如果同一订单要同时扣减 3 个不同 SKU，如何防止死锁？
    2. 为什么不能直接在数据库事务提交之前调用短信接口或发送 MQ 消息？应如何设计才能同时保证数据库落盘与下游通知最终一致？

    ??? note "参考解答"

        1. **条件原子更新优于通用版本号乐观锁**：热点秒杀场景下数百个请求同时扣减同一 SKU，若使用 `WHERE id = ? AND version = ?`，同一时刻只有 1 个请求成功，其余请求哪怕库存依然充足也会因为版本号变动全部失败重试，造成严重 CPU 与数据库连接浪费；而 `WHERE id = ? AND stock >= ?` 只要剩余库存足够，所有并发更新依托 InnoDB 单行排他锁依次原子扣减且不会产生无谓失败。若一笔订单需扣减多个 SKU，在执行循环扣减前必须**先按 `sku_id` 升序排序**，确保所有并发订单都以相同顺序获取行锁，彻底消除 AB-BA 交叉死锁。
        2. **禁止在事务内调用外部短信与 MQ**：第一，外部网络调用耗时不可控（数十毫秒至数秒），会迅速拉长事务持续时间，引发连接池耗尽、行锁堆积与 Undo Log 膨胀；第二，外部通知无法随数据库 `ROLLBACK` 撤回——若先发了短信和 MQ，随后数据库提交失败或遇到死锁回滚重试，就会出现“订单不存在但用户收到成功短信、物流提前发货”的严重不一致。**正确设计**：采用**本地消息表（Transactional Outbox）**，在同一个本地数据库事务内完成“扣减库存 + 写订单 + 写入 `outbox_event(status='PENDING')`”；事务提交后，由独立后台任务（结合 `SELECT ... FOR UPDATE SKIP LOCKED`）或 Binlog CDC（如 Debezium）扫描已提交事件可靠投递至 MQ 与短信服务，并在消费端保证幂等。

## 参考资料

- [MySQL 8.4 Reference Manual — InnoDB Locking and Transaction Model](https://dev.mysql.com/doc/refman/8.4/en/innodb-locking-transaction-model.html)
- [MySQL 8.4 Reference Manual — InnoDB Multi-Versioning (MVCC)](https://dev.mysql.com/doc/refman/8.4/en/innodb-multi-versioning.html)
- [MySQL 8.4 Reference Manual — InnoDB Locking (Record, Gap, Next-Key Locks)](https://dev.mysql.com/doc/refman/8.4/en/innodb-locking.html)
- [PostgreSQL 17 Documentation — Transaction Isolation](https://www.postgresql.org/docs/17/transaction-iso.html)
- [PostgreSQL 17 Documentation — Explicit Locking & Deadlocks](https://www.postgresql.org/docs/17/explicit-locking.html)
- [Java SE 21 API — `java.sql.Connection` (Transaction Isolation & Savepoints)](https://docs.oracle.com/en/java/javase/21/docs/api/java.sql/java/sql/Connection.html)
