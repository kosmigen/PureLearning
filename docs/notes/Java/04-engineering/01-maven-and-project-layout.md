# Maven 与项目结构

单个 `.java` 文件可以用 `javac` 直接编译，但实际工程往往包含上百个源码文件、数十个第三方依赖、多环境配置文件以及自动化测试套件。本文以 **JDK 21 LTS**、**Maven 3.9.x** 与 **Spring Boot 3.4.x** 为基准，梳理标准项目目录布局、GAV 坐标与多模块架构、三套构建生命周期、依赖范围与传递依赖仲裁机制，以及 Maven Wrapper 与 Gradle 的工程取舍。

## 标准目录布局与编译产物映射

Maven 的核心设计原则是“约定优于配置”（Convention over Configuration）。只要源码和资源按约定放在固定目录中，编译插件、资源插件、测试框架与 IDE 无需额外声明路径即可协作。

```text
reading-log/
├── pom.xml                           # 项目对象模型：坐标、依赖、插件与构建规则
├── .mvn/
│   ├── maven.config                  # 团队共享的默认命令行参数（如 -T 1C）
│   ├── jvm.config                    # Maven 进程 JVM 参数（如 -Xms512m -Xmx2g）
│   └── wrapper/
│       └── maven-wrapper.properties  # Maven Wrapper 锁定的分发版本
├── mvnw / mvnw.cmd                   # Unix / Windows Wrapper 启动脚本
├── src/
│   ├── main/
│   │   ├── java/                     # 主业务源码（按包路径组织）
│   │   └── resources/                # 主类路径资源（配置、模板、静态数据）
│   └── test/
│       ├── java/                     # 单元测试源码
│       └── resources/                # 仅测试期可见的资源与样本数据
└── target/                           # 全部构建输出目录（不提交到 Git）
    ├── classes/                      # 编译后的主 .class 与复制的主资源
    ├── test-classes/                 # 编译后的测试 .class 与复制的测试资源
    └── reading-log-1.0.0.jar         # 最终打包产物
```

各目录在构建链路中的职责与打包边界如下：

| 目录路径 | 对应生命周期阶段与默认插件 | 输出位置 | 是否打入最终 JAR | 常见误区 |
| :--- | :--- | :--- | :--- | :--- |
| `src/main/java` | `compile`（`maven-compiler-plugin`） | `target/classes` | 是 | 目录层级与 `package` 声明不一致导致类加载失败 |
| `src/main/resources` | `process-resources`（`maven-resources-plugin`） | `target/classes` | 是 | 直接手改 `target/classes` 里的配置，下次 `clean` 被清空 |
| `src/test/java` | `test-compile`（`maven-compiler-plugin`） | `target/test-classes` | 否 | 把被业务代码依赖的工具类误放到 `src/test/java` |
| `src/test/resources` | `process-test-resources`（`maven-resources-plugin`） | `target/test-classes` | 否 | 线上运行所需的证书或模板误放在测试资源目录 |
| `target/` | `clean`（`maven-clean-plugin`）删除重建 | 编译与打包产物 | — | 未写入 `.gitignore` 导致仓库体积膨胀与冲突 |

### 编译目标版本：`--release` 与 `source/target` 的差异

在 JDK 21 项目中配置 `maven-compiler-plugin` 时，应优先设置 `<maven.compiler.release>21</maven.compiler.release>`，而不是老式的 `maven.compiler.source` 与 `maven.compiler.target`。

两者在底层编译机制上有实质差别：只设置 `-source 21 -target 21` 时，若构建机安装的是更高版本 JDK（例如 JDK 25），编译器仍会链接新版本 JDK 的标准库，源码里意外调用了 JDK 25 新增方法时编译仍会通过，部署到 JDK 21 运行环境才会抛出 `NoSuchMethodError`。而 `--release 21` 会同时约束语法版本、字节码主版本号，并切换到 JDK 内置的 `ct.sym` 历史符号表，在编译期直接拦截超出 Java 21 公开 API 范围的调用。

### 最小标准项目与类路径资源验证

下面通过一个只依赖 JDK 21 标准库的示例，观察源码、类路径资源与 JAR 产物之间的对应关系。

```xml title="pom.xml"
<project xmlns="http://maven.apache.org/POM/4.0.0"
         xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
         xsi:schemaLocation="http://maven.apache.org/POM/4.0.0
                             https://maven.apache.org/xsd/maven-4.0.0.xsd">
  <modelVersion>4.0.0</modelVersion>

  <groupId>cn.kosmigen</groupId>
  <artifactId>reading-log</artifactId>
  <version>1.0.0</version>
  <packaging>jar</packaging>

  <properties>
    <maven.compiler.release>21</maven.compiler.release>
    <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
  </properties>

  <build>
    <plugins>
      <plugin>
        <groupId>org.apache.maven.plugins</groupId>
        <artifactId>maven-compiler-plugin</artifactId>
        <version>3.14.0</version>
      </plugin>
    </plugins>
  </build>
</project>
```

在 `src/main/resources/samples/paths.txt` 准备样本数据：

```text title="src/main/resources/samples/paths.txt"
/java/maven
/java/junit5
/java/maven
/about
/java/maven
```

主程序通过类路径读取该资源并统计访问次数：

```java title="src/main/java/demo/ReadingLogApp.java"
package demo;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.List;

public class ReadingLogApp {
    public static List<String> loadPaths(String resourcePath) throws IOException {
        try (InputStream in = ReadingLogApp.class.getResourceAsStream(resourcePath)) {
            if (in == null) {
                throw new IllegalStateException("未在类路径找到资源: " + resourcePath);
            }
            try (var reader = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8))) {
                return reader.lines()
                    .map(String::strip)
                    .filter(line -> !line.isEmpty())
                    .toList();
            }
        }
    }

    public static long countVisits(List<String> paths, String target) {
        return paths.stream().filter(target::equals).count();
    }

    public static void main(String[] args) throws IOException {
        List<String> paths = loadPaths("/samples/paths.txt");
        System.out.println("总记录数 = " + paths.size());
        System.out.println("/java/maven 访问次数 = " + countVisits(paths, "/java/maven"));
    }
}
```

Maven 执行 `mvn -q clean package` 时，底层等价于“编译源码到 `target/classes` → 复制资源到 `target/classes` → 打包为 JAR”。直接使用 JDK 21 工具链还原这一过程并运行验证：

```bash
mkdir -p target/classes
javac --release 21 -d target/classes src/main/java/demo/ReadingLogApp.java
cp -R src/main/resources/* target/classes/
java -cp target/classes demo.ReadingLogApp

jar cf target/reading-log-1.0.0.jar -C target/classes .
jar tf target/reading-log-1.0.0.jar | LC_ALL=C sort
java -cp target/reading-log-1.0.0.jar demo.ReadingLogApp
```

**输出**

```text
总记录数 = 5
/java/maven 访问次数 = 3
META-INF/
META-INF/MANIFEST.MF
demo/
demo/ReadingLogApp.class
samples/
samples/paths.txt
总记录数 = 5
/java/maven 访问次数 = 3
```

`ReadingLogApp.class.getResourceAsStream("/samples/paths.txt")` 以 `/` 开头表示从类路径根目录查找，因此无论类路径指向 `target/classes` 还是 `target/reading-log-1.0.0.jar`，定位逻辑完全一致。普通 `jar` 插件默认不会在 `META-INF/MANIFEST.MF` 中写入 `Main-Class`，所以需要通过 `-cp` 显式指定入口类；可执行 Fat JAR 与清单配置将在 [打包部署与可观测性](05-packaging-and-observability.md) 中展开。

## GAV 坐标、仓库解析与多模块项目

### GAV 坐标与仓库定位规则

每个 Maven 构件由坐标唯一标识，完整形式为 `groupId:artifactId:packaging:classifier:version`，日常引用通常简写为三要素 **GAV**：

- **`groupId`**：组织或项目域名的反向命名，如 `org.springframework.boot`、`cn.kosmigen`。
- **`artifactId`**：具体模块或构件名称，如 `reading-log`、`commerce-order`。
- **`version`**：语义化版本号，分为不可变的正式版（如 `1.2.0`）与开发中的快照版（如 `1.2.0-SNAPSHOT`）。
- **`packaging`**（默认 `jar`）：构件格式，如 `jar`、`war`、`pom`（聚合父模块或 BOM）。
- **`classifier`**（可选）：同一构件的附属产物标识，如 `sources`、`javadoc`、`linux-aarch_64`。

Maven 按固定目录规律将坐标映射为本地仓库（默认 `~/.m2/repository`）和远程仓库的路径：将 `groupId` 中的点号替换为目录分隔符，拼接 `artifactId` 与 `version`。例如 `cn.kosmigen:reading-log:1.0.0` 对应路径 `cn/kosmigen/reading-log/1.0.0/reading-log-1.0.0.jar`。

正式版构件一旦下载到本地仓库，Maven 默认不再重复联网校验；而 `-SNAPSHOT` 版本会按仓库配置的 `updatePolicy`（默认每日一次，或加 `-U` 强制刷新）拉取 `maven-metadata.xml`，比对最新时间戳构建物。正式发布分支不应依赖任何 `-SNAPSHOT` 坐标，否则会破坏构建可重现性。

依赖解析依次经过：**本地仓库 `~/.m2/repository` → `settings.xml` 中的 `<mirror>` 镜像 → 项目或全局配置的私有仓库（Nexus / Artifactory） → Maven Central**。企业内网通常在 `settings.xml` 中配置 `<mirrorOf>*</mirrorOf>` 将所有外部请求统一代理到内部私服，既加速拉取又便于做安全审计。

### POM 继承与多模块聚合

中大型后端服务通常会按职责拆分为多个子模块，例如共享模型、核心业务与对外 Web 入口。多模块项目同时用到两种独立的 POM 关系：**继承（`<parent>`）**与**聚合（`<modules>`）**。

| 维度 | POM 继承（`<parent>`） | POM 聚合（`<modules>`） |
| :--- | :--- | :--- |
| 声明位置 | 子模块 POM 中声明父模块坐标 | 聚合根 POM 中列出子模块相对路径 |
| 根 POM 打包类型 | 必须为 `<packaging>pom</packaging>` | 必须为 `<packaging>pom</packaging>` |
| 核心作用 | 复用 `properties`、`dependencyManagement`、`pluginManagement`、仓库配置 | 让 Reactor 一次命令按依赖拓扑顺序构建多个模块 |
| 方向关系 | 自下而上（子知道父，父不一定知道子） | 自上而下（聚合根知道所有子模块） |
| 能否独立使用 | 可以（如子项目继承外部的 `spring-boot-starter-parent`） | 可以（平铺聚合不同父 POM 的独立项目） |

所有未显式声明 `<parent>` 的 POM 都隐式继承自 Maven 内置的 **Super POM**（定义在 `maven-model-builder` 中），它提供了 `src/main/java` 默认目录、Maven Central 仓库地址以及基础插件绑定。执行 `mvn help:effective-pom` 可以查看当前模块合并 Super POM、父 POM 和所有 profile 后的最终生效配置。

典型的多模块工程目录结构如下：

```text
commerce-platform/
├── pom.xml                  # 聚合根 + 父 POM（packaging = pom）
├── commerce-common/         # 通用值对象、错误码、工具类（无框架强绑定）
│   └── pom.xml
├── commerce-order/          # 订单领域服务（依赖 commerce-common）
│   └── pom.xml
└── commerce-api/            # Spring Boot Web 入口（依赖 commerce-order）
    └── pom.xml
```

根 `pom.xml` 同时承担聚合与继承父级职责：

```xml title="commerce-platform/pom.xml"
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>

  <groupId>cn.kosmigen</groupId>
  <artifactId>commerce-platform</artifactId>
  <version>1.0.0-SNAPSHOT</version>
  <packaging>pom</packaging>

  <modules>
    <module>commerce-common</module>
    <module>commerce-order</module>
    <module>commerce-api</module>
  </modules>

  <properties>
    <maven.compiler.release>21</maven.compiler.release>
    <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
    <spring-boot.version>3.4.5</spring-boot.version>
  </properties>

  <dependencyManagement>
    <dependencies>
      <dependency>
        <groupId>org.springframework.boot</groupId>
        <artifactId>spring-boot-dependencies</artifactId>
        <version>${spring-boot.version}</version>
        <type>pom</type>
        <scope>import</scope>
      </dependency>
      <dependency>
        <groupId>cn.kosmigen</groupId>
        <artifactId>commerce-common</artifactId>
        <version>${project.version}</version>
      </dependency>
      <dependency>
        <groupId>cn.kosmigen</groupId>
        <artifactId>commerce-order</artifactId>
        <version>${project.version}</version>
      </dependency>
    </dependencies>
  </dependencyManagement>
</project>
```

子模块 `commerce-order/pom.xml` 通过 `<parent>` 继承统一配置，引用同仓库兄弟模块时不必重复写版本号：

```xml title="commerce-order/pom.xml"
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>

  <parent>
    <groupId>cn.kosmigen</groupId>
    <artifactId>commerce-platform</artifactId>
    <version>1.0.0-SNAPSHOT</version>
    <relativePath>../pom.xml</relativePath>
  </parent>

  <artifactId>commerce-order</artifactId>

  <dependencies>
    <dependency>
      <groupId>cn.kosmigen</groupId>
      <artifactId>commerce-common</artifactId>
    </dependency>
  </dependencies>
</project>
```

构建多模块项目时，Maven **Reactor** 会扫描 `<modules>` 间的依赖关系构建有向无环图（DAG），自动计算出拓扑构建顺序（`commerce-platform -> commerce-common -> commerce-order -> commerce-api`），若存在循环依赖会立即报错终止。常用 Reactor 局部构建命令如下：

- `mvn -pl commerce-order -am test`：只构建 `commerce-order` 及其上游依赖（`-am` = `--also-make`，先构建 `commerce-common`）。
- `mvn -pl commerce-common -amd test`：改动底层模块后，同时回归测试所有下游受影响模块（`-amd` = `--also-make-dependents`）。
- `mvn -T 1C clean verify`：按每个 CPU 核心开启 1 个线程并行构建无依赖关系的子模块。

## 三套生命周期、阶段与插件目标绑定

Maven 本身并不直接执行编译、测试或打包，它是一个**生命周期编排引擎**。所有具体动作都由插件（Plugin）中的目标（Goal / Mojo）完成，通过将插件目标绑定到生命周期的某个阶段（Phase）来驱动构建。

Maven 内置三套彼此独立的生命周期：

1. **`clean` 生命周期**：负责清理上次构建残留，包含 `pre-clean` → `clean` → `post-clean`。
2. **`default` 生命周期**：负责项目的校验、编译、测试、打包与发布，涵盖 `validate` → `compile` → `test-compile` → `test` → `package` → `verify` → `install` → `deploy` 等 23 个有序阶段。
3. **`site` 生命周期**：负责生成和发布项目站点文档与报表，包含 `pre-site` → `site` → `post-site` → `site-deploy`。

同一生命周期内，命令行指定的目标阶段会自动按顺序执行其之前的所有阶段；跨生命周期则各自独立，因此 `mvn clean package` 会先运行 `clean` 生命周期至 `clean` 阶段，再运行 `default` 生命周期从 `validate` 到 `package` 阶段。

```mermaid
flowchart LR
    subgraph CLEAN["clean 生命周期"]
        C1["pre-clean"] --> C2["clean"] --> C3["post-clean"]
    end

    subgraph DEFAULT["default 生命周期 (JAR 打包默认绑定)"]
        D1["validate"] --> D2["compile"]
        D2 --> D3["test-compile"]
        D3 --> D4["test"]
        D4 --> D5["package"]
        D5 --> D6["verify"]
        D6 --> D7["install"]
        D7 --> D8["deploy"]
    end

    P1["maven-clean-plugin:clean"] -.->|"绑定"| C2
    P2["maven-compiler-plugin:compile"] -.->|"绑定"| D2
    P3["maven-surefire-plugin:test"] -.->|"绑定"| D4
    P4["maven-jar-plugin:jar"] -.->|"绑定"| D5
    P5["maven-failsafe-plugin:verify"] -.->|"绑定"| D6
    P6["maven-install-plugin:install"] -.->|"绑定"| D7
```

不同 `<packaging>` 类型决定 `default` 生命周期的默认插件绑定表：例如 `jar` 在 `package` 阶段绑定 `maven-jar-plugin:jar`，`war` 绑定 `maven-war-plugin:war`，而 `pom` 类型在 `compile` 与 `package` 阶段均无默认编译或打包目标。

### 生命周期阶段、直接调用插件目标与跳过测试的差异

日常构建中容易混淆以下三组命令的行为边界：

| 命令写法 | 实际执行范围 | 常见误用与后果 |
| :--- | :--- | :--- |
| `mvn test` | 从 `validate` 依次执行到 `test` 阶段 | 完整编译主代码与测试代码并运行单元测试，见 [JUnit 5 与 Mockito 测试](02-testing-junit5-and-mockito.md) |
| `mvn surefire:test` | 仅调用 `surefire` 插件的 `test` 目标，不触发前置阶段 | 刚修改源码未重新编译时，跑的是 `target/` 里的旧 `.class` 文件 |
| `mvn package -DskipTests` | 编译主代码与测试代码，但不运行单元测试 | 保留测试编译校验，打包耗时短，常用于本地快速验证 |
| `mvn package -Dmaven.test.skip=true` | 同时跳过测试代码编译与测试运行 | 若其他模块依赖当前模块的 `test-jar` 产物，会导致下游构建失败 |

> 单元测试（默认由 `maven-surefire-plugin` 在 `test` 阶段执行）与集成测试（默认由 `maven-failsafe-plugin` 在 `integration-test` / `verify` 阶段执行）分开绑定，是为了让 `mvn test` 保持秒级反馈，而涉及容器启动或外部数据库的集成测试只在 `mvn verify` 阶段触发。

### `<plugins>` 与 `<pluginManagement>`

与依赖管理类似，`<build><plugins>` 会直接在当前模块及子模块中激活插件；`<build><pluginManagement>` 仅用于集中锁定插件版本和公共参数，不会强制所有子模块运行该插件。未锁定插件版本时，不同版本的 Maven Super POM 可能解析出不同版本的 `maven-compiler-plugin` 或 `maven-surefire-plugin`，因此团队父 POM 应将核心插件版本统一固定在 `<pluginManagement>` 中。

## 依赖范围（Scope）与传递规则

依赖的 `<scope>` 控制两件事：该 JAR 出现在哪些阶段的类路径（Classpath）上，以及当当前模块被其他项目依赖时，该依赖是否会继续向下传递。

| Scope | 主代码编译 | 测试编译与运行 | 主程序运行 | 是否打入 Fat JAR / WAR | 传递性 | 典型依赖示例 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `compile`（默认） | 是 | 是 | 是 | 是 | 传递 | `slf4j-api`、`jackson-databind`、`guava` |
| `provided` | 是 | 是 | 由容器/JDK 提供 | WAR 放 `WEB-INF/lib-provided`（容器部署时忽略）；普通 JAR/Shade 不打入 | 不传递 | `jakarta.servlet-api`、`lombok`（编译期注解处理器） |
| `runtime` | 否 | 是 | 是 | 是 | 传递（以 `runtime`） | `mysql-connector-j`、`postgresql`、`logback-classic` |
| `test` | 否 | 是 | 否 | 否 | 不传递 | `junit-jupiter`、`mockito-core`、`assertj-core` |
| `system` | 是 | 是 | 需手动提供本地路径 | 否 | 不传递 | 已不推荐使用，破坏跨机可移植性 |
| `import` | — | — | — | — | 仅展开 BOM 管理表 | 仅用于 `<dependencyManagement>` 引入 `<type>pom</type>` 的 BOM |

理解 `compile`、`provided`、`runtime` 三者的架构边界，能直接改善模块解耦质量：

- **面向接口编程用 `compile` + `runtime` 分离**：业务代码只依赖抽象门面或标准规范（如 `org.slf4j:slf4j-api` 或 JDK 内置 `java.sql.*`），具体实现（如 `ch.qos.logback:logback-classic` 或 `com.mysql:mysql-connector-j`）设为 `<scope>runtime</scope>`。这样主源码一旦误导入 Logback 或 MySQL 驱动的内部类，编译阶段就会直接报错拦截。具体场景可对照 [SLF4J、Logback 与 MDC 日志](03-logging-slf4j-and-logback.md) 与 [JDBC 与数据库连接池](../05-data-and-persistence/01-jdbc-and-connection-pool.md)。
- **避免 `provided` 误用导致 `ClassNotFoundException`**：对于传统打成 WAR 部署到独立 Tomcat 的应用，`jakarta.servlet-api` 由外部容器提供，应设为 `provided`。而 Spring Boot 内嵌 Servlet 容器时，`spring-boot-starter-web` 默认以 `compile` 引入 `tomcat-embed-core`，只有当打包成可部署外部容器的 WAR 时才将 `spring-boot-starter-tomcat` 改为 `provided`。

## 传递依赖仲裁与 BOM 版本管理

项目直接声明的依赖往往自身又依赖其他库，层层展开后形成依赖图。当同一 `groupId:artifactId` 通过多条路径引入不同版本时，就会出现菱形依赖冲突。

```mermaid
flowchart TD
    APP["应用模块 my-app"] -->|"路径长度 1"| A["模块 A"]
    APP -->|"路径长度 1"| B["模块 B"]
    APP -->|"路径长度 1"| E["模块 E"]
    A -->|"路径长度 2"| C1["commons-io 2.11.0"]
    B -->|"路径长度 2"| D["模块 D"]
    D -->|"路径长度 3"| C2["commons-io 2.18.0"]
    E -->|"路径长度 2"| C3["commons-io 2.16.1"]
```

### Maven 仲裁的两条确定性规则

与很多人直觉认为“选最高版本”相反，Maven 的默认依赖仲裁严格遵循以下两条规则：

1. **最近定义优先（Nearest Definition Wins）**：从当前 POM 出发按广度优先遍历计算路径长度，路径最短的版本胜出。上图中 `my-app -> A -> commons-io:2.11.0` 路径长度为 2，而 `my-app -> B -> D -> commons-io:2.18.0` 路径长度为 3，因此版本更低的 `2.11.0` 压倒了 `2.18.0`。
2. **第一声明优先（First Declaration Wins）**：当多条路径长度相同时，按当前 POM 中 `<dependencies>` 的**先后声明顺序**决定，先出现的路径胜出。上图中 `A` 和 `E` 到 `commons-io` 的路径长度均为 2，若 `<dependencies>` 中 `A` 排在 `E` 之前，最终进入类路径的就是 `2.11.0`。

这一机制是线上遇到 `NoSuchMethodError`、`NoClassDefFoundError` 或 `AbstractMethodError` 的常见根源：模块 `D` 编译时依赖 `commons-io 2.18.0` 的新方法，但运行时被路径更短的旧版本 `2.11.0` 挤掉，JVM 类加载器（见 [JVM 内存结构与类加载](../03-concurrency-and-jvm/05-jvm-memory-and-classloading.md)）加载了缺少该方法的旧类定义，触发链接期错误。

### BOM 与 `<dependencyManagement>` 的覆盖优先级

解决传递依赖版本冲突不应靠调整 `<dependencies>` 的书写顺序，因为顺序极其脆弱。工程上推荐按以下优先级治理：

1. **导入 BOM（Bill of Materials）或在 `<dependencyManagement>` 中显式锁定版本**：声明在 `<dependencyManagement>` 中的版本号（包括通过 `<scope>import</scope>` 导入的 BOM，如 `spring-boot-dependencies`、`junit-bom`、`jackson-bom`）对所有**传递依赖**具有最高仲裁优先级，直接覆盖任意深度的传递版本号，且不会把未用到的依赖强行拉入当前模块。
2. **局部 `<exclusions>` 排除冲突传递依赖**：当某个第三方库带入了不需要的实现（例如旧库传递引入了 `commons-logging` 或 `log4j` 导致日志桥接冲突），可在该 `<dependency>` 内使用 `<exclusions>` 精确剔除。
3. **库作者使用 `<optional>true</optional>`**：编写公共 SDK 或 Starter 时，对仅在特定开关下用到的第三方适配依赖标记 `<optional>true</optional>`，阻断其向使用方传递。

```xml title="同时导入多个 BOM 并排除冲突传递依赖示例"
<dependencyManagement>
  <dependencies>
    <!-- 放在前面的 BOM 在同名构件冲突时优先 -->
    <dependency>
      <groupId>org.springframework.boot</groupId>
      <artifactId>spring-boot-dependencies</artifactId>
      <version>3.4.5</version>
      <type>pom</type>
      <scope>import</scope>
    </dependency>
    <dependency>
      <groupId>org.junit</groupId>
      <artifactId>junit-bom</artifactId>
      <version>5.11.4</version>
      <type>pom</type>
      <scope>import</scope>
    </dependency>
  </dependencies>
</dependencyManagement>

<dependencies>
  <dependency>
    <groupId>com.example</groupId>
    <artifactId>legacy-sdk</artifactId>
    <version>2.3.0</version>
    <exclusions>
      <exclusion>
        <groupId>commons-logging</groupId>
        <artifactId>commons-logging</artifactId>
      </exclusion>
    </exclusions>
  </dependency>
</dependencies>
```

> 使用 `<scope>import</scope>` 引入 `spring-boot-dependencies` 后，项目不再需要把 `spring-boot-starter-parent` 设为 `<parent>`，从而可以把 `<parent>` 留给公司统一的基线父 POM；唯一差异是插件默认配置（如 `spring-boot-maven-plugin` 的 `repackage` 执行绑定）需在父 POM 中显式声明，相关机制详见 [自动装配与条件注解](../spring-boot/02-auto-configuration.md)。

### 依赖诊断与 CI 防线

排查依赖冲突与冗余时，常用以下命令和插件：

```bash
# 完整打印传递树并展示被仲裁省略（omitted for conflict / duplicate）的节点
mvn dependency:tree -Dverbose -Dincludes=commons-io:commons-io

# 静态分析字节码：找出“已声明但未使用”以及“已使用但未直接声明（依赖传递）”的库
mvn dependency:analyze
```

为了把版本降级风险拦截在合入代码之前，可在父 POM 中配置 `maven-enforcer-plugin` 并启用 `requireUpperBoundDeps` 规则：只要传递依赖树中某个被选中的版本低于树内其他节点要求的更高版本，构建直接失败并打印冲突路径。

```xml title="在父 POM 中启用依赖上界检查"
<plugin>
  <groupId>org.apache.maven.plugins</groupId>
  <artifactId>maven-enforcer-plugin</artifactId>
  <version>3.5.0</version>
  <executions>
    <execution>
      <id>enforce-dependencies</id>
      <goals>
        <goal>enforce</goal>
      </goals>
      <configuration>
        <rules>
          <requireJavaVersion>
            <version>[21,)</version>
          </requireJavaVersion>
          <requireUpperBoundDeps/>
        </rules>
      </configuration>
    </execution>
  </executions>
</plugin>
```

## Maven Wrapper（mvnw）与 Gradle 核心对比

### 用 Maven Wrapper 锁定团队构建环境

团队成员本机与 CI 容器中安装的全局 `mvn` 版本往往不一致（例如有人用 3.6.3、有人用 3.9.9），可能导致插件解析行为差异甚至构建失败。Maven 官方提供的 **Maven Wrapper** 将所需 Maven 版本写进代码仓库：

```bash
# 在项目根目录生成 mvnw、mvnw.cmd 与 .mvn/wrapper/maven-wrapper.properties
mvn wrapper:wrapper -Dmaven=3.9.9
```

将 `mvnw`、`mvnw.cmd` 和 `.mvn/wrapper/maven-wrapper.properties` 提交到 Git 后，任何开发者或 CI 节点只需执行 `./mvnw clean verify`，脚本会自动检测并按需下载校验指定版本的 Maven 分发包。搭配 `.mvn/maven.config`（固定构建参数）和 `.mvn/jvm.config`（固定构建堆内存），可以消除绝大多数环境差异。

### Maven 与 Gradle 核心机制对比

Java 生态中另一主流构建工具是 Gradle（支持 Groovy DSL 与 Kotlin DSL `build.gradle.kts`）。两者定位与底层机制存在明显差异：

| 对比维度 | Maven 3.9（含 `mvnd`） | Gradle 8.x |
| :--- | :--- | :--- |
| 构建描述模型 | 声明式 XML（`pom.xml`），结构严格统一 | 编程式 DSL（Kotlin / Groovy），构建脚本本身是可执行代码 |
| 执行模型 | 固定三套生命周期 + 插件目标绑定 | 基于输入输出声明的动态任务有向无环图（Task DAG） |
| 增量构建与缓存 | 默认按模块重新编译打包；`mvnd`（Maven Daemon）可消除 JVM 冷启动开销 | 内置精细的任务输入/输出指纹校验、本地/远程 Build Cache 与配置缓存 |
| 依赖冲突默认策略 | 最近定义优先 + 第一声明优先（可能选中旧版本） | 默认选择依赖图中的**最高版本**，并支持 `strictly` / `force` 约束 |
| 扩展与定制成本 | 编写自定义 Mojo 插件需独立打成插件项目 | 可在 `buildSrc` 或 Convention Plugins 中直接用 Kotlin 编写构建逻辑 |
| 大型仓库与生态定位 | 规范约束强、可读性稳定，适合标准后端微服务与企业内网体系 | 适合多语言/Android、超大单体多模块（数十至上百模块）以及高度定制化构建 |

工程选型中，如果团队以标准 Spring Boot 微服务为主、模块数在几到几十个之间，追求所有成员打开 `pom.xml` 即可一眼看懂依赖和构建流程，Maven 搭配 `mvnw` 与 `mvnd` 维护成本最低；若仓库模块规模庞大、CI 增量构建耗时成为瓶颈，或需要复杂的跨平台代码生成与多产物打包，Gradle 的增量任务图和远程构建缓存能带来显著收益。

## 习题

??? question "习题 1：判断传递依赖仲裁结果并给出治理方案"

    某项目的 `pom.xml` 依次声明了以下三个直接依赖（均无 `<dependencyManagement>` 干预）：

    1. `lib-alpha:1.0` → 依赖 `lib-json:2.14.0`
    2. `lib-beta:1.0` → 依赖 `lib-http:1.0` → 依赖 `lib-json:2.18.2`
    3. `lib-gamma:1.0` → 依赖 `lib-json:2.17.1`

    问题：
    1. 最终打包进入类路径的 `lib-json` 是哪个版本？为什么？
    2. 运行时调用 `lib-http` 的代码抛出 `NoSuchMethodError`，可能原因是什么？
    3. 不修改直接依赖声明顺序，如何稳妥地将 `lib-json` 统一锁定到 `2.18.2`？

    ??? note "参考解答"

        1. 最终选中的版本是 **`2.14.0`**。按最近定义优先原则，路径长度为 2 的两条路径（`lib-alpha -> lib-json:2.14.0` 与 `lib-gamma -> lib-json:2.17.1`）优先于路径长度为 3 的 `2.18.2`；两条等长路径再按第一声明优先原则，`lib-alpha` 在 `<dependencies>` 中排在 `lib-gamma` 之前，因此 `2.14.0` 胜出。
        2. `lib-http:1.0` 编译时针对 `lib-json:2.18.2`，调用了在 `2.14.0` 中尚不存在的方法签名。运行时类路径里只有 `2.14.0`，JVM 链接解析该方法时即抛出 `NoSuchMethodError`。
        3. 在当前项目或父 POM 的 `<dependencyManagement>` 中显式声明 `lib-json:2.18.2`（或导入包含该版本的 BOM），即可覆盖所有传递路径中的版本声明；同时可在 CI 中启用 `maven-enforcer-plugin` 的 `<requireUpperBoundDeps/>`，防止后续升级再次出现隐式版本回退。

??? question "习题 2：区分 `provided`、`runtime` 与 `compile` 范围的常见故障"

    某多模块项目包含基础库 `app-core` 和可执行服务 `app-worker`（`app-worker` 依赖 `app-core`）。开发者在 `app-core` 的 `pom.xml` 中将 `mysql-connector-j` 设为 `runtime`，将 `slf4j-api` 设为 `compile`，却误将 `logback-classic` 设为了 `provided`（且 `app-worker` 未单独声明 `logback-classic`）。回答以下问题：

    1. 在 `app-core` 业务代码里直接 `import com.mysql.cj.jdbc.Driver;` 会发生在哪个阶段报错？为什么这样配置反而有助于架构解耦？
    2. `app-worker` 打包运行后，为什么日志没有任何输出，且控制台出现 SLF4J 未找到日志实现的提示？应如何修正？

    ??? note "参考解答"

        1. 会在 **`compile` 阶段**报错（找不到符号）。`runtime` 范围的依赖不加入主代码编译类路径，只加入测试和运行类路径，从编译器层面强制业务代码仅面向标准 `java.sql.*` / `javax.sql.DataSource` 接口编程，避免耦合具体数据库驱动实现。
        2. `provided` 范围的依赖**不会向下传递**，且表达的是“由外部运行容器（如独立 Tomcat）提供”。`app-core` 将 `logback-classic` 设为 `provided` 后，`app-worker` 无法通过传递依赖获得它，打包产物里自然缺失 Logback 实现，导致 SLF4J 运行时退化为 `NOPLogger` 静默丢弃日志。正确做法是：`app-core` 类库只依赖 `slf4j-api`（不强绑具体日志实现），由最终部署单元 `app-worker` 将 `logback-classic` 以 `<scope>runtime</scope>` 引入（或通过 Spring Boot Starter 统一引入）。

??? question "习题 3：多模块项目跳过测试参数踩坑分析"

    多模块仓库包含 `common` 和 `order` 两个模块。`common` 通过 `maven-jar-plugin` 的 `test-jar` 目标打包了一份测试夹具（`common-1.0.0-tests.jar`），供 `order` 的单元测试以 `<type>test-jar</type><scope>test</scope>` 复用。

    开发者在本地执行 `mvn clean package -Dmaven.test.skip=true` 后构建正常，但紧接着在 `order` 模块单独执行 `mvn test` 却提示找不到 `common` 的测试夹具类。请解释原因并给出正确的本地打包命令。

    ??? note "参考解答"

        `-Dmaven.test.skip=true` 会同时跳过**测试源码编译（`test-compile`）**和**测试运行**，连带跳过 `test-jar` 产物的生成（即便生成也为空包）；而且 `package` 阶段不会将产物安装到本地仓库 `~/.m2/repository`。随后在 `order` 子目录单独执行 `mvn test` 时，Maven 无法从本地仓库解析到包含最新夹具类的 `common-1.0.0-tests.jar`。

        正确做法是：
        1. 若只想跳过执行测试但保留测试编译和 `test-jar` 打包，使用 `-DskipTests` 替代 `-Dmaven.test.skip=true`；
        2. 在多模块根目录使用 Reactor 命令执行安装或联调测试，例如 `mvn -pl order -am test`（Reactor 会在内存构建上下文中直接把 `common` 的编译产物和 `test-jar` 暴露给 `order`，无需反复 `install`）。

## 参考资料

- [Apache Maven — Introduction to the Standard Directory Layout](https://maven.apache.org/guides/introduction/introduction-to-the-standard-directory-layout.html)
- [Apache Maven — Introduction to the Build Lifecycle](https://maven.apache.org/guides/introduction/introduction-to-the-lifecycle.html)
- [Apache Maven — Introduction to the Dependency Mechanism](https://maven.apache.org/guides/introduction/introduction-to-dependency-mechanism.html)
- [Apache Maven Wrapper — Official Documentation](https://maven.apache.org/wrapper/)
- [Gradle User Manual — Migrating Builds From Apache Maven](https://docs.gradle.org/current/userguide/migrating_from_maven.html)
- [Spring Boot 3.4 Reference — Using the Maven Plugin and Dependency Management](https://docs.spring.io/spring-boot/maven-plugin/using.html)
