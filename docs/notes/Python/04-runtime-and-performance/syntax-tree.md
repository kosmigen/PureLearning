# 从一行代码到抽象语法树

抽象语法树（AST, Abstract Syntax Tree）是 CPython 编译前端把纯文本源码解析为结构化树形表示的中间产物。本文介绍标准库 `ast` 模块的解析模式、节点读写上下文与行列位置、`NodeVisitor` / `NodeTransformer` 遍历改写、`ast.literal_eval` 安全求值，以及 AST 到字节码的衔接。示例基于 Python 3.14（标准库接口适用于 Python 3.12+）。

## 解析源码与查看 AST 结构

一行 `total = subtotal + tax` 包含一次赋值和一次二元加法。标准库 `ast.parse()` 将源码解析成由节点对象构成的语法树，省略空白、注释和冗余括号，只保留程序语义结构：

```python
import ast

tree = ast.parse("total = subtotal + tax")
statement = tree.body[0]

print(type(tree).__name__)
print(type(statement).__name__)
print(type(statement.value).__name__)
print(type(statement.value.op).__name__)
print(ast.dump(tree, indent=2))
```

输出：

```text
Module
Assign
BinOp
Add
Module(
  body=[
    Assign(
      targets=[
        Name(id='total', ctx=Store())],
      value=BinOp(
        left=Name(id='subtotal', ctx=Load()),
        op=Add(),
        right=Name(id='tax', ctx=Load())))])
```

这里 `subtotal` 和 `tax` 都未曾定义，但 `ast.parse()` 仍然成功执行。语法解析只验证源码是否符合 Python 语法规则，不执行任何语句，也不检查变量在运行期是否存在。若源码语法非法（例如缺少冒号或括号不配对），`ast.parse()` 会直接抛出 `SyntaxError`。

`ast.parse(source, filename="<unknown>", mode="exec")` 支持三种解析模式，对应不同的根节点类型：

| `mode` 参数 | 适用输入 | 根节点类型 | 典型场景 |
| :--- | :--- | :--- | :--- |
| `"exec"`（默认） | 零条或多条完整语句（模块） | `ast.Module` | 静态分析器、代码检查、批量改写源码 |
| `"eval"` | 单个表达式 | `ast.Expression` | 公式解析、受限表达式求值 |
| `"single"` | 单条交互式语句 | `ast.Interactive` | REPL 或调试器输入解析 |

日常分析代码时最常接触的 AST 节点大致分为四类：

| 类别 | 常见节点 | 对应语法示例 |
| :--- | :--- | :--- |
| **语句（`stmt`）** | `Assign`、`AugAssign`、`AnnAssign`、`If`、`For`、`While`、`FunctionDef`、`ClassDef`、`Return`、`Import`、`ImportFrom` | `x = 1`、`x += 1`、`def f(): ...` |
| **表达式（`expr`）** | `BinOp`、`UnaryOp`、`BoolOp`、`Compare`、`Call`、`Attribute`、`Subscript`、`Name`、`Constant` | `a + b`、`fn(x)`、`obj.attr`、`items[0]` |
| **运算符（`operator` 等）** | `Add`、`Sub`、`Mult`、`Div`、`And`、`Or`、`Eq`、`Lt`、`In` | `+`、`-`、`*`、`/`、`and`、`==`、`in` |
| **上下文（`expr_context`）** | `Load`、`Store`、`Del` | 读取变量、赋值目标、`del x` |

## 在语法树中区分读取、写入与位置

同一个变量名出现在赋值号左右两侧时，节点类型都是 `ast.Name`，区别在于 `ctx` 属性（读写上下文）。子类化 `ast.NodeVisitor` 并覆写 `visit_Name`，可以列出源码中所有变量名出现的位置和用途：

```python
import ast


class NameInspector(ast.NodeVisitor):
    def visit_Name(self, node: ast.Name) -> None:
        print(node.lineno, node.col_offset, node.id, type(node.ctx).__name__)


source = "total = 0\ntotal = total + fee"
NameInspector().visit(ast.parse(source))
```

输出：

```text
1 0 total Store
2 0 total Store
2 8 total Load
2 16 fee Load
```

处理节点位置与读写上下文时，有三个容易忽略的细节：

1. **树的遍历顺序不是运行求值顺序**：在第二行 `total = total + fee` 中，`Assign` 的 `targets` 字段位于 `value` 之前，因此访问器先访问左侧的 `total (Store)`，再访问右侧的 `total (Load)` 和 `fee (Load)`。而在实际执行赋值语句时，解释器会先求值右侧表达式，再将结果绑定到左侧目标。
2. **`col_offset` 是 UTF-8 字节偏移**：`lineno` 与 `end_lineno` 从 1 开始计数，而 `col_offset` 与 `end_col_offset` 从 0 开始按 **UTF-8 字节数**计数。当同一行包含中文或其他非 ASCII 字符时，`col_offset` 与字符串字符下标（`len(line[:i])`）并不一致：

```python
import ast

line = '前缀 = "甲" + name'
tree = ast.parse(line)
for node in ast.walk(tree):
    if isinstance(node, ast.Name):
        byte_slice = line.encode("utf-8")[node.col_offset : node.end_col_offset].decode("utf-8")
        print(node.id, f"bytes=[{node.col_offset}, {node.end_col_offset})", f"text={byte_slice!r}")
```

输出：

```text
前缀 bytes=[0, 6) text='前缀'
name bytes=[17, 21) text='name'
```

3. **复合赋值 `AugAssign` 同时包含隐式读取**：对于 `total += fee`，顶层语句节点是 `AugAssign` 而非 `Assign`。它的 `target` 节点 `Name(id='total', ctx=Store())` 只标记了 `Store`，但在运行期解释器会先读取 `total` 的当前值再执行原地加法并写回。如果静态分析工具只统计 `isinstance(node.ctx, ast.Load)` 的 `Name` 节点，就会漏掉复合赋值目标的这一次读取。

## 遍历与改写语法树

### 遍历方式选择

`ast` 模块提供三种常用遍历接口，按控制粒度递增：

- **`ast.walk(tree)`**：无特定层次顺序地依次产出整棵树的所有后代节点，适合简单的存在性检查或扁平统计（无法直接得知父子关系）。
- **`ast.iter_child_nodes(node)` / `ast.iter_fields(node)`**：分别遍历直接子节点或 `(字段名, 字段值)` 对，适合需要精确控制遍历顺序的自定义递归。
- **`ast.NodeVisitor`**：按节点类名自动分派到 `visit_<ClassName>(self, node)`；未定义对应方法时调用 `generic_visit(node)` 继续深入子节点。

使用 `NodeVisitor` 时，如果覆写了容器或复合节点的 `visit_*` 方法（例如 `visit_Call`、`visit_FunctionDef`），务必在方法内部显式调用 `self.generic_visit(node)`，否则该节点内部的全部子树都不会被访问：

```python
import ast


class CallCollector(ast.NodeVisitor):
    def __init__(self) -> None:
        self.calls: list[str] = []

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name):
            self.calls.append(node.func.id)
        # 继续访问参数中的嵌套调用，例如 outer(inner(x))
        self.generic_visit(node)


tree = ast.parse("result = outer(inner(x), helper(y))")
collector = CallCollector()
collector.visit(tree)
print("收集到的函数调用:", collector.calls)
```

输出：

```text
收集到的函数调用: ['outer', 'inner', 'helper']
```

若去掉上面代码中的 `self.generic_visit(node)`，结果将只剩下 `['outer']`，漏掉参数里的 `inner` 和 `helper`。

### 用 `NodeTransformer` 改写并还原代码

需要在编译前修改语法树（如宏替换、插桩、移除调试语句）时，可继承 `ast.NodeTransformer`。与 `NodeVisitor` 不同，它的 `visit_*` 方法必须返回节点：

- 返回原节点：保持不变；
- 返回新节点（或节点列表，仅限语句列表字段）：替换原节点；
- 返回 `None`：从父节点中删除该节点。

手动构造的新节点缺少 `lineno` 和 `col_offset`，在传给 `compile()` 之前必须调用 `ast.fix_missing_locations(tree)` 从父节点继承补齐位置信息；若想查看改写后的源码，则可使用 `ast.unparse(tree)`：

```python
import ast


class InlineConstants(ast.NodeTransformer):
    def __init__(self, constants: dict[str, object]) -> None:
        self.constants = constants

    def visit_Name(self, node: ast.Name) -> ast.AST:
        if isinstance(node.ctx, ast.Load) and node.id in self.constants:
            return ast.copy_location(ast.Constant(value=self.constants[node.id]), node)
        return node


source = "final_price = base_price * (1 + TAX_RATE)"
tree = ast.parse(source)
transformed = InlineConstants({"TAX_RATE": 0.25}).visit(tree)
ast.fix_missing_locations(transformed)

print("改写后的源码:", ast.unparse(transformed))

namespace = {"base_price": 200}
exec(compile(transformed, "<transformed>", "exec"), namespace)
print("计算结果    :", namespace["final_price"])
```

输出：

```text
改写后的源码: final_price = base_price * (1 + 0.25)
计算结果    : 250.0
```

## 安全解析与受限求值

处理来自配置文件或外部输入的 Python 字面量文本时，不要使用内置 `eval()`——它会在当前上下文中执行任意表达式和函数调用。标准库提供的 `ast.literal_eval()` 会先解析 AST，再仅允许求值安全字面量（字符串、字节串、数字、元组、列表、字典、集合、布尔值、`None` 以及简单的一元正负号和复数加减），遇到函数调用或变量访问直接抛出 `ValueError`：

```python
import ast

config = ast.literal_eval("{'retries': 3, 'ports': (80, 443), 'enabled': True}")
print(config["retries"], config["ports"])

try:
    ast.literal_eval("__import__('os').system('echo hacked')")
except ValueError as exc:
    print("已拦截非字面量:", exc)
```

输出（CPython 3.14）：

```text
3 (80, 443)
已拦截非字面量: malformed node or string on line 1: Call(func=Attribute(value=Call(func=Name(...), args=[Constant(...)], keywords=[]), attr='system', ctx=Load()), args=[Constant(value='echo hacked', kind=None)], keywords=[])
```

如果业务需要支持简单算术表达式（例如配置规则中的 `"60 * 60 * 24"`），但又不能开放任意代码执行，可以结合 `ast.parse(..., mode="eval")` 与白名单运算符实现受限求值器：

```python
import ast
import operator

BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def safe_calc(expr: str) -> int | float:
    tree = ast.parse(expr, mode="eval")

    def eval_node(node: ast.AST) -> int | float:
        if isinstance(node, ast.Expression):
            return eval_node(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        if isinstance(node, ast.UnaryOp) and type(node.op) in UNARY_OPS:
            return UNARY_OPS[type(node.op)](eval_node(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in BIN_OPS:
            return BIN_OPS[type(node.op)](eval_node(node.left), eval_node(node.right))
        raise ValueError(f"不支持的表达式节点: {type(node).__name__}")

    return eval_node(tree)


print(safe_calc("60 * 60 * 24 - 10"))
```

输出：

```text
86390
```

> 若开放幂运算 `**` 或移位运算 `<<`，恶意输入如 `9 ** 9 ** 9` 仍可能耗尽 CPU 与内存；面向不可信输入时应对运算符集合、数值大小和语法树深度同时设限。

## 从语法树到代码对象与字节码

`compile()` 既可以直接接收源码字符串，也可以直接接收 `ast.AST` 对象，将其编译为代码对象（`Code Object`），随后用 `dis.dis()` 查看对应的字节码指令：

```python
import dis

for expr in ("total = subtotal + tax", "total = subtotal - tax", "total += tax"):
    print(f"=== {expr} ===")
    code = compile(expr, "<demo>", "exec")
    dis.dis(code)
```

把三条语句的 AST 与 CPython 3.14 字节码对照观察，可以看到结构与指令的对应关系：

- **`total = subtotal + tax` 与 `total = subtotal - tax`**：两者的顶层 `Assign` 和左右两侧的 `Name` 节点完全一致，只是 `BinOp.op` 从 `Add` 变为 `Sub`；在字节码中，两者都生成加载变量、`BINARY_OP` 和存储指令，区别在于 `BINARY_OP` 的操作码参数从 `(+)` 变为 `(-)`。
- **`total += tax`**：顶层语句从 `Assign` 变为 `AugAssign`；字节码先读取 `total` 与 `tax`，再执行就地运算 `BINARY_OP (+=)`，最后写回 `total`。

具体的字节码指令名称和数量会随 CPython 版本变化，阅读时优先关注数据的读取来源、运算语义和写回位置。关于 AST 之后如何经过符号表分析、控制流图优化最终生成字节码并在虚拟机中执行，见[字节码与虚拟机](01-bytecode-and-vm.md)。

## 习题

??? question "习题 1：准确统计源码中的变量读取与写入"

    下面这段源码包含普通赋值、复合赋值和删除语句：

    ```python
    count = 1
    count += step
    result = count * 2
    del step
    ```

    编写一个函数 `collect_name_access(source: str) -> dict[str, set[str]]`，返回 `{"reads": ..., "writes": ..., "deletes": ...}`，要求正确计入 `AugAssign` 左侧目标的隐式读取（即 `count` 同时出现在 `reads` 和 `writes` 中）。

    ??? note "参考解答"

        仅检查 `Name.ctx` 会漏掉 `AugAssign.target` 的隐式读取，因此在 `visit_AugAssign` 中单独记录 `target`（若为 `ast.Name`）即可：

        ```python
        import ast


        def collect_name_access(source: str) -> dict[str, set[str]]:
            reads: set[str] = set()
            writes: set[str] = set()
            deletes: set[str] = set()

            class AccessVisitor(ast.NodeVisitor):
                def visit_AugAssign(self, node: ast.AugAssign) -> None:
                    if isinstance(node.target, ast.Name):
                        reads.add(node.target.id)
                    self.generic_visit(node)

                def visit_Name(self, node: ast.Name) -> None:
                    if isinstance(node.ctx, ast.Load):
                        reads.add(node.id)
                    elif isinstance(node.ctx, ast.Store):
                        writes.add(node.id)
                    elif isinstance(node.ctx, ast.Del):
                        deletes.add(node.id)

            AccessVisitor().visit(ast.parse(source))
            return {"reads": reads, "writes": writes, "deletes": deletes}


        sample = """\
        count = 1
        count += step
        result = count * 2
        del step
        """
        for kind, names in collect_name_access(sample).items():
            print(f"{kind:7s}: {sorted(names)}")
        ```

        输出：

        ```text
        reads  : ['count', 'step']
        writes : ['count', 'result']
        deletes: ['step']
        ```

??? question "习题 2：静态检测源码中的危险内置函数调用"

    使用 `ast.NodeVisitor` 编写 `find_unsafe_calls(source: str, banned: set[str]) -> list[tuple[int, str]]`，找出源码中所有直接调用 `banned` 集合内函数名（如 `{"eval", "exec"}`）的行号和函数名，并确保能检测出嵌套在参数或条件表达式内部的调用。

    ??? note "参考解答"

        关键点在于检查 `Call.func` 为 `ast.Name` 的同时，不要忘记调用 `self.generic_visit(node)` 以继续遍历函数参数与嵌套表达式：

        ```python
        import ast


        def find_unsafe_calls(source: str, banned: set[str]) -> list[tuple[int, str]]:
            findings: list[tuple[int, str]] = []

            class UnsafeCallFinder(ast.NodeVisitor):
                def visit_Call(self, node: ast.Call) -> None:
                    if isinstance(node.func, ast.Name) and node.func.id in banned:
                        findings.append((node.lineno, node.func.id))
                    self.generic_visit(node)

            UnsafeCallFinder().visit(ast.parse(source))
            return findings


        sample = """\
        def run(cmd):
            data = str(eval(cmd))
            if data:
                exec("x = 1")
            return data
        """
        print(find_unsafe_calls(sample, {"eval", "exec"}))
        ```

        输出：

        ```text
        [(2, 'eval'), (4, 'exec')]
        ```

??? question "习题 3：用 `NodeTransformer` 移除模块中的 `print` 调用语句"

    使用 `ast.NodeTransformer` 编写 `strip_print_statements(source: str) -> str`，删除顶层或函数体内作为独立语句出现的 `print(...)` 调用（即 `ast.Expr` 且其 `value` 是对 `print` 的调用），保留其他语句，并用 `ast.unparse()` 返回清理后的源码。

    ??? note "参考解答"

        在 `NodeTransformer` 中对 `ast.Expr` 返回 `None` 即可将该语句从所在 `body` 列表中移除（注意不能把 `function` 的 `body` 删成空列表，若可能为空需补上 `ast.Pass()`）：

        ```python
        import ast


        class StripPrint(ast.NodeTransformer):
            def visit_Expr(self, node: ast.Expr) -> ast.AST | None:
                if (
                    isinstance(node.value, ast.Call)
                    and isinstance(node.value.func, ast.Name)
                    and node.value.func.id == "print"
                ):
                    return None
                return node


        def strip_print_statements(source: str) -> str:
            tree = ast.parse(source)
            cleaned = StripPrint().visit(tree)
            ast.fix_missing_locations(cleaned)
            return ast.unparse(cleaned)


        sample = """\
        def compute(x, y):
            print("debug:", x, y)
            total = x + y
            return total
        """
        print(strip_print_statements(sample))
        ```

        输出：

        ```text
        def compute(x, y):
            total = x + y
            return total
        ```

## 参考资料

- [Python 官方文档：`ast` — 抽象语法树](https://docs.python.org/3/library/ast.html)
- [Python 官方文档：Built-in Functions — `compile()`](https://docs.python.org/3/library/functions.html#compile)
- [Python 官方文档：`dis` — Python 字节码反汇编器](https://docs.python.org/3/library/dis.html)
- [PEP 617 — New PEG parser for CPython](https://peps.python.org/pep-0617/)
