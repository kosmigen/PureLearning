# Maven 与项目结构

把 `Main.java` 交给同事，他用 `javac` 就能编译。过几天，程序要读 JSON、连数据库、跑单元测试。现在光给一份源码还不够，他得知道用哪些库、各用哪个版本，测试用的库要不要一起打进包。

Maven 项目把这些约定写进 `pom.xml`。一次构建从读取这份项目描述开始。先用一个只依赖 JDK 的小程序，看看 Maven 到底把源码编译到了哪里。

## 从一份访问记录开始

在空目录 `reading-log` 下建两个文件。命令都在含有 `pom.xml` 的目录执行。用 `mvn -v` 可以看到 Maven 实际使用的 JDK，这里的示例用 JDK 21 和 Maven 3.9。

```text
reading-log/
├── pom.xml
└── src/main/java/demo/Main.java
```

??? example "展开项目配置 · pom.xml"

    ```xml title="pom.xml"
    <project xmlns="http://maven.apache.org/POM/4.0.0">
      <modelVersion>4.0.0</modelVersion>
      <groupId>cn.kosmigen</groupId>
      <artifactId>reading-log</artifactId>
      <version>1.0.0</version>
      <properties>
        <maven.compiler.release>21</maven.compiler.release>
        <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
      </properties>
      <build>
        <plugins>
          <plugin>
            <groupId>org.apache.maven.plugins</groupId>
            <artifactId>maven-compiler-plugin</artifactId>
            <version>3.14.1</version>
          </plugin>
        </plugins>
      </build>
    </project>
    ```

项目的坐标是 `cn.kosmigen:reading-log:1.0.0`。前两项分别是组织标识和模块名，最后一项是版本。省略 `packaging` 时，默认生成 JAR。`maven.compiler.release` 设成 21，编译器会按 Java 21 的语言规则和公开 API 检查源码。

```java title="src/main/java/demo/Main.java"
package demo;

import java.util.List;

public class Main {
    static long count(List<String> paths, String target) {
        return paths.stream().filter(target::equals).count();
    }

    public static void main(String[] args) {
        var paths = List.of("/java", "/about", "/java");
        System.out.println("阅读次数 = " + count(paths, "/java"));
    }
}
```

```bash
mvn -q clean package
java -cp target/classes demo.Main
java -cp target/reading-log-1.0.0.jar demo.Main
```

**输出**

```text
阅读次数 = 2
阅读次数 = 2
```

第一次运行直接从 `target/classes` 找到 `demo/Main.class`。第二次从 JAR 中读取同一个类。可以执行 `jar tf target/reading-log-1.0.0.jar`，在条目里找到 `demo/Main.class`。

如果此时直接执行 `java -jar`，启动器还不知道入口类。上面两条命令都显式传了 `demo.Main`。[打包部署与可观测性](05-packaging-and-observability.md) 会把入口写入清单。

## 目录名决定了哪些文件参加构建

| 文件放在哪里 | Maven 默认如何处理 |
| --- | --- |
| `src/main/java` | 编译到 `target/classes` |
| `src/main/resources` | 复制到主类路径，保留相对路径 |
| `src/test/java` | 编译到 `target/test-classes`，供测试运行 |
| `src/test/resources` | 放在测试类路径，适合放测试数据 |
| `target` | 存放生成物，执行 `clean` 时可以删掉重建 |

例如，程序要读取 `/samples/paths.txt` 这份类路径资源，源文件应放在 `src/main/resources/samples/paths.txt`。如果只把它放进 `target/classes`，本机暂时能读到，下一次干净构建就丢了。

## 一条命令会执行哪些步骤

`clean` 和 `package` 属于不同的生命周期。前者先清理上次的产物，后者让默认生命周期从开头执行到打包阶段。去掉 `-q`，日志里能看到各阶段实际调用的插件目标。

| 执行到哪一步 | 当前这个 JAR 项目已完成的工作 |
| --- | --- |
| `compile` | 处理主资源，编译主代码 |
| `test` | 额外编译并运行单元测试 |
| `package` | 额外生成 JAR |
| `verify` | 执行配置在集成测试和校验阶段的目标 |
| `install` | 把构件及 POM 放进本机 Maven 仓库，供其他项目解析 |

`mvn package` 不需要在前面再写一遍 `compile test`。不过，项目里还没有测试类，即使日志最后写着 `BUILD SUCCESS`，也没人核对过 `count` 的返回值。下一篇会给这类方法[补上测试](02-testing-junit5-and-mockito.md)。

## 加入依赖后，版本由谁决定

应用直接依赖 A 和 B，A 又依赖 C 的 1.0 版，B 通过 D 间接依赖 C 的 2.0 版。没有额外的版本管理时，Maven 优先选择离当前项目更近的声明。这次从 A 到 C 的路径短，选中 1.0。路径同样长时，先声明的那条路径优先。

在自己的项目里可以先看 `mvn dependency:tree`。遇到运行时的 `NoSuchMethodError`，尤其要核对实际装入的库版本。直接依赖、父 POM 或导入的 BOM 都可能影响解析结果。

- `dependencies` 声明当前模块要用的库。
- `dependencyManagement` 统一版本和范围等默认值。只在这里列出一个库，模块还用不上它。
- `test` 范围的依赖只参加测试编译和运行。`runtime` 依赖在主代码编译时不可用，适合只通过标准接口调用的数据库驱动。

## 注意事项

IDE 能运行、命令行却提示 `release version 21 not supported`，先对照 `mvn -v` 和 `java -version`。Maven 进程用的 JDK 可能跟终端上直接调用的不同。项目如果还配置了 Toolchains，也要核对编译器实际来自哪套 JDK。

初次构建需要下载插件和依赖。把本机缓存清空再重试通常只会让下一次构建多下载一遍。遇到解析失败，先看第一条失败的构件坐标和仓库地址。

## 习题

??? question "习题 1　改包名后从哪里启动"

    把源码的包名改为 `demo.report`，同时移动到对应目录。写出新的启动命令。

    ??? note "参考解答"

        重新执行 `mvn -q clean package`，再执行 `java -cp target/classes demo.report.Main`。类路径仍指向包目录的上一级。

??? question "习题 2　丢失的样本"

    把样本放在 `src/test/resources`，测试可以读取。为什么交给同事的 JAR 里找不到它？

    ??? note "参考解答"

        默认 JAR 打包主输出目录。测试资源进了 `target/test-classes`。若它是程序运行所需的资源，移到 `src/main/resources` 并重新构建。

??? question "习题 3　只编译，不跑测试"

    改了测试类后执行 `mvn compile`，测试源码的拼写错误会被发现吗？

    ??? note "参考解答"

        默认阶段还没走到 `test-compile`。执行 `mvn test-compile` 可以单独检查测试编译，执行 `mvn test` 还会运行测试。

## 参考资料

- [Apache Maven · 默认目录结构](https://maven.apache.org/guides/introduction/introduction-to-the-standard-directory-layout.html)
- [Apache Maven · 构建生命周期](https://maven.apache.org/guides/introduction/introduction-to-the-lifecycle.html)
- [Apache Maven · 依赖传递和版本仲裁](https://maven.apache.org/guides/introduction/introduction-to-dependency-mechanism.html)
