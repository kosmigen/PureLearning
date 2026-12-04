# 应用配置分层与密钥安全管理

当一个 Python 服务从本地开发机走向预发（Staging）和生产环境（Production），代码里的数据库地址、对象存储桶、重试超时、日志级别和第三方 API 密钥都会随之变化。如果缺乏系统化的配置架构，项目很快就会退化成三类高危现场：

- 代码里充斥 `if env == "prod": ... elif env == "dev": ...` 的硬编码分支；
- 四十个模块里零散写着 `os.getenv("DB_PORT")`，某个变量名拼错直到凌晨三点触发冷门分支才线上爆炸；
- 数据库密码或访问令牌被随手打印到日志、捕获进异常栈，甚至被误提交进 Git 历史。

本节围绕 **12-Factor 配置原则、工业级多层优先级、启动期快速失败与强类型校验、`.env` 边界以及密钥全生命周期防泄露**，构建一套可直接复用到生产环境的配置治理体系。

---

## 12-Factor App 配置分离原则：一份产物，多处部署

[The Twelve-Factor App](https://12factor.net/config) 第三条确立了现代云原生应用最核心的配置铁律：**严格分离配置与代码（Strict separation of config from code）**。

它的检验标准极其简单粗暴：**如果今天把你的代码仓库立刻开源（设为 Public），是否会泄露任何内部密钥、数据库密码或环境拓扑？如果答案是“会”，说明你的配置和代码还没有彻底解耦。**

### 同一份不可变产物跨越全环境

```mermaid
flowchart LR
    Build["CI 构建唯一不可变产物\nWheel / Docker Image"] --> Dev["Dev 环境\n注入本地环境变量"]
    Build --> Staging["Staging 环境\n注入预发配置与密钥"]
    Build --> Prod["Prod 环境\n注入生产配置与 Secret"]
```

- **反模式（环境名分支硬编码）**：在代码里维护 `dev_config.py`、`staging_config.py`、`prod_config.py`，靠 `if ENV == "prod":` 切换连接串。一旦新增一个 `qa`、`eu-prod` 或临时压测环境，你竟然得**改代码、重新打包发布**！
- **正模式（正交独立配置项）**：构建出来的同一个 Wheel 或 Docker 镜像在 `dev`、`staging`、`prod` 中**字节级完全一致**。环境差异全部拆解为相互正交的独立开关（如 `DATABASE_URL`、`LOG_LEVEL`、`HTTP_TIMEOUT_SEC`、`ENABLE_TLS`），在部署启动时由外部运行环境注入。

### 什么属于代码常量，什么属于运行期配置？

| 归类 | 典型示例 | 存放位置 |
| :--- | :--- | :--- |
| **代码内常量（不随部署环境改变）** | 协议状态码、算法数学常数、业务状态机枚举、API 路由结构 | Python 源码模块（如 `constants.py`、`Enum`） |
| **结构化非敏感配置（随环境或策略变化）** | 监听端口、日志级别、超时秒数、连接池上限、上游域名、功能灰度开关 | 环境变量 / `config.toml` / 启动参数 |
| **敏感凭证与密钥（严禁入库）** | 数据库密码、JWT 签名密钥、第三方 API Key、TLS 私钥、Webhook Secret | 运行期密钥注入（K8s Secret / Vault / Cloudflare Secrets）或本地被忽略的 `.env` |

---

## 工业级多层配置优先级金字塔

真实工程往往不是单一配置源，而是**多层配置源按确定优先级逐层覆盖合并**。行业通用且最符合直觉的优先级金字塔（从高到低）如下：

```mermaid
flowchart TB
    L1["1. 命令行参数（CLI Flags）—— 最高优先级\n例如 --port 9000 --log-level DEBUG"]
    L2["2. 进程环境变量（os.environ）\n由容器编排 / systemd / CI / Shell 注入"]
    L3["3. 本地 .env 文件（仅限开发环境）\n提升本地开发效率，绝不覆盖已存在的真实环境变量"]
    L4["4. 结构化配置文件（config.toml / YAML）\n承载复杂嵌套的非敏感策略（路由表、重试阶梯）"]
    L5["5. 代码内安全默认值（Safe Defaults）—— 最低优先级\n仅用于本地安全启动，绝不放生产连接串或弱密钥"]
    L1 --> L2 --> L3 --> L4 --> L5
```

!!! warning "关键覆盖顺序：`os.environ` 必须高于 `.env`"
    在加载本地 `.env` 文件时，**默认绝不要覆盖进程里已经存在的真实环境变量**（即 `override=False`）。这样即使容器里不小心残留了某个 `.env` 文件，运维平台或命令行临时传入的 `LOG_LEVEL=DEBUG uv run app` 也总能可靠生效。

下面用纯标准库（`tomllib` + `argparse` + `os.environ`）实现一个完整的多层配置合并器，清晰展示 5 层来源的精确覆盖链：

```python
import argparse
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass


def parse_dotenv(text: str) -> dict[str, str]:
    """极简 .env 解析器：忽略空行与注释，剥离首尾匹配引号。"""
    result: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        result[key] = value
    return result


@dataclass(frozen=True, slots=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"
    workers: int = 2


def load_layered_config(
    *,
    toml_text: str = "",
    dotenv_text: str = "",
    environ: Mapping[str, str] | None = None,
    argv: Sequence[str] | None = None,
) -> ServerConfig:
    # 第 5 层：代码内安全默认值
    merged: dict[str, object] = {
        "host": "127.0.0.1",
        "port": 8000,
        "log_level": "INFO",
        "workers": 2,
    }

    # 第 4 层：结构化配置文件 config.toml
    if toml_text:
        server_tbl = tomllib.loads(toml_text).get("server", {})
        for field in ("host", "port", "log_level", "workers"):
            if field in server_tbl:
                merged[field] = server_tbl[field]

    # 第 3 层：本地 .env 文件（仅补充，后面会被第 2 层真实环境变量覆盖）
    env_layer = parse_dotenv(dotenv_text)
    # 第 2 层：进程真实环境变量（覆盖 .env）
    if environ:
        env_layer.update(environ)

    env_map = {
        "APP_HOST": ("host", str),
        "APP_PORT": ("port", int),
        "APP_LOG_LEVEL": ("log_level", str),
        "APP_WORKERS": ("workers", int),
    }
    for env_key, (field, caster) in env_map.items():
        if env_key in env_layer and env_layer[env_key] != "":
            merged[field] = caster(env_layer[env_key])

    # 第 1 层：命令行参数（最高优先级，仅覆盖用户显式传入的选项）
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--host")
    parser.add_argument("--port", type=int)
    parser.add_argument("--log-level")
    parser.add_argument("--workers", type=int)
    cli_ns = parser.parse_args(argv if argv is not None else [])

    for field in ("host", "port", "log_level", "workers"):
        cli_val = getattr(cli_ns, field)
        if cli_val is not None:
            merged[field] = cli_val

    return ServerConfig(
        host=str(merged["host"]),
        port=int(merged["port"]),  # type: ignore[arg-type]
        log_level=str(merged["log_level"]).upper(),
        workers=int(merged["workers"]),  # type: ignore[arg-type]
    )


cfg = load_layered_config(
    toml_text='[server]\nhost = "0.0.0.0"\nport = 8080\nworkers = 4\n',
    dotenv_text='APP_PORT=8100\nAPP_LOG_LEVEL="warning"\n',
    environ={"APP_PORT": "9000"},  # 真实环境变量击败 .env 的 8100
    argv=["--log-level", "debug"],  # CLI 击败 .env 的 warning
)
assert cfg == ServerConfig(host="0.0.0.0", port=9000, log_level="DEBUG", workers=4)
```

---

## 启动期“快速失败（Fail-Fast）”与强类型配置模型

### 为什么到处散落 `os.getenv()` 是定时炸弹？

```python
# 反面教材：千万不要把 os.getenv 散落在各个业务模块里！
import os


def send_invoice_email():
    # 隐患 1：拼错了变量名（SMPT -> SMTP），平时不触发，发账单时才炸！
    host = os.getenv("SMPT_HOST")
    # 隐患 2：os.getenv 永远返回 str | None，忘记转 int 或 bool("false") 恒为 True！
    port = os.getenv("SMTP_PORT", "587")
    use_tls = bool(os.getenv("SMTP_TLS", "false"))  # BUG: bool("false") == True!
```

上述反模式有三大顽疾：

1. **延迟引爆**：缺失必填项或拼写错误不会在进程启动部署健康检查时暴露，而是在业务低频路径执行时把线上请求打挂。
2. **弱类型陷阱**：环境变量本质全都是字符串，最经典的坑就是 **`bool("false")` 和 `bool("0")` 在 Python 中求值都是 `True`**（任何非空字符串皆为真值）。
3. **测试困难**：全局散落的 `os.environ` 隐式依赖使单元测试难以并行隔离。

**正确架构（Fail-Fast + 不可变强类型 + 依赖注入）**：在程序启动的唯一入口（Composition Root）一次性完成所有配置项的读取、类型转换、约束校验与冻结（`frozen=True`），**只要缺少任意必填项或格式非法，启动阶段立刻抛出明确汇总错误并退出**；通过校验后，将不可变的 `Settings` 对象显式传给需要它的业务服务。

### 方案一：零第三方依赖的标准库强类型方案（`dataclass(frozen=True)`）

对于极简 CLI、基础设施工具或追求零第三方依赖的库，用标准库 `dataclass(frozen=True, slots=True)` 配合严格的布尔/范围校验与脱敏包装类即可写出非常健壮的配置层：

```python
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit


class Secret:
    """零依赖敏感字符串包装器：防止 repr/str 意外将明文打印到日志与异常栈。"""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        if not value:
            raise ValueError("Secret value cannot be empty")
        self._value = value

    def reveal(self) -> str:
        """仅在真正传递给数据库驱动或认证头的最边缘位置显式解包。"""
        return self._value

    def __repr__(self) -> str:
        return "Secret('**********')"

    def __str__(self) -> str:
        return "**********"


def parse_strict_bool(raw: str, *, key: str) -> bool:
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{key} must be a boolean (true/false/1/0), got {raw!r}")


@dataclass(frozen=True, slots=True)
class AppSettings:
    env: str
    port: int
    debug: bool
    database_url: str
    api_key: Secret

    @classmethod
    def from_environ(cls, env_map: Mapping[str, str]) -> "AppSettings":
        errors: list[str] = []

        env_name = env_map.get("APP_ENV", "dev").strip().lower()
        if env_name not in {"dev", "staging", "prod"}:
            errors.append(f"APP_ENV must be dev/staging/prod, got {env_name!r}")

        try:
            port = int(env_map.get("APP_PORT", "8000"))
            if not (1 <= port <= 65535):
                errors.append(f"APP_PORT out of range 1..65535: {port}")
        except ValueError:
            port = 0
            errors.append(f"APP_PORT must be an integer, got {env_map.get('APP_PORT')!r}")

        try:
            debug = parse_strict_bool(env_map.get("APP_DEBUG", "false"), key="APP_DEBUG")
        except ValueError as exc:
            debug = False
            errors.append(str(exc))

        database_url = env_map.get("APP_DATABASE_URL", "").strip()
        if not database_url:
            errors.append("APP_DATABASE_URL is required")
        elif urlsplit(database_url).scheme not in {"postgresql", "sqlite", "mysql"}:
            errors.append(f"APP_DATABASE_URL has unsupported scheme: {urlsplit(database_url).scheme!r}")

        raw_key = env_map.get("APP_API_KEY", "").strip()
        if not raw_key:
            errors.append("APP_API_KEY is required")

        # 跨字段安全护栏：生产环境严禁开启 debug 模式
        if env_name == "prod" and debug:
            errors.append("APP_DEBUG cannot be true when APP_ENV=prod")

        if errors:
            raise ValueError("Invalid configuration:\n- " + "\n- ".join(errors))

        return cls(
            env=env_name,
            port=port,
            debug=debug,
            database_url=database_url,
            api_key=Secret(raw_key),
        )


# 1. 合法配置：快速通过并自动脱敏
ok = AppSettings.from_environ(
    {
        "APP_ENV": "prod",
        "APP_PORT": "8080",
        "APP_DEBUG": "false",
        "APP_DATABASE_URL": "postgresql://app@db.internal:5432/prod",
        "APP_API_KEY": "sk-live-super-secret-999",
    }
)
assert ok.debug is False
assert ok.api_key.reveal() == "sk-live-super-secret-999"
assert "super-secret" not in repr(ok)
assert "super-secret" not in str(ok.api_key)

# 2. 非法配置：启动期一次性暴露全部问题（Fail-Fast）
try:
    AppSettings.from_environ({"APP_ENV": "prod", "APP_DEBUG": "true", "APP_PORT": "abc"})
except ValueError as exc:
    msg = str(exc)
    assert "APP_PORT" in msg and "APP_DATABASE_URL" in msg and "APP_API_KEY" in msg
    assert "APP_DEBUG cannot be true" in msg
else:
    raise AssertionError("Expected ValueError for invalid settings")
```

### 方案二：现代 Python 生态主力 `pydantic-settings`（`BaseSettings`）

在中大型 Web 服务（FastAPI / Starlette / Worker）中，手工编写几十个字段的解析与嵌套映射较为繁琐。社区最主流的标准方案是 **`pydantic-settings`**（独立安装：`uv add pydantic-settings`），它基于 Pydantic v2 提供开箱即用的环境变量绑定、嵌套前缀映射、`.env` 加载、自动类型转换、`SecretStr` 脱敏与跨字段校验：

!!! note "第三方依赖说明"
    以下代码片段依赖第三方包 **`pydantic-settings`**（可通过 `uv add pydantic-settings` 安装），展示其在真实生产项目中的标准写法。

```python
# 需要安装第三方库：uv add pydantic-settings
from typing import Literal

from pydantic import BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseModel):
    host: str = "localhost"
    port: int = Field(default=5432, ge=1, le=65535)
    name: str = "app"
    user: str = "postgres"
    password: SecretStr  # 自动脱敏：repr()/str()/model_dump_json() 均显示为 '**********'
    ssl_mode: Literal["disable", "require", "verify-full"] = "require"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="APP_",               # 仅读取 APP_ 前缀的环境变量，避免与系统变量冲突
        env_nested_delimiter="__",       # 用双下划线映射嵌套模型：APP_DB__HOST -> settings.db.host
        env_file=".env",                 # 本地存在 .env 时自动读取；真实 os.environ 始终优先于 .env
        env_file_encoding="utf-8",
        extra="ignore",                  # 忽略 .env 中未声明的杂项变量（严格模式可设为 "forbid"）
        frozen=True,                     # 启动加载后彻底不可变，防止运行期被意外篡改
    )

    env: Literal["dev", "staging", "prod"] = "dev"
    debug: bool = False
    http_timeout_sec: float = Field(default=10.0, gt=0.0, le=120.0)
    db: DatabaseSettings
    jwt_secret: SecretStr

    @model_validator(mode="after")
    def enforce_production_guardrails(self) -> "Settings":
        if self.env == "prod":
            if self.debug:
                raise ValueError("debug must be False in production")
            if self.db.ssl_mode == "disable":
                raise ValueError("db.ssl_mode cannot be 'disable' in production")
        return self


# 对应需要注入的环境变量示例：
# APP_ENV=prod
# APP_DB__HOST=db.internal
# APP_DB__PORT=5432
# APP_DB__PASSWORD=real-prod-password
# APP_JWT_SECRET=real-jwt-signing-key
#
# settings = Settings()
# raw_pwd = settings.db.password.get_secret_value()  # 仅在建立连接的最边缘位置显式取出明文
```

`pydantic-settings` 还内置支持 **`secrets_dir="/run/secrets"`**：在 Docker Swarm 或 Kubernetes 中通过加密卷把密钥挂载为独立文件（例如 `/run/secrets/app_jwt_secret`）时，无需将密钥暴露在进程环境变量里，即可自动读取进强类型字段！

---

## `.env` 文件的正确定位、边界与工程红线

`.env` 文件经常被误解和误用。请牢记它的**唯一正当定位**：**本地开发环境的人体工程学便利工具，绝不是生产环境的密钥存储方案。**

### 仓库中的 `.env` 卫生规范

1. **`.gitignore` 必须第一时间拦截所有真实 `.env` 文件**：
   ```gitignore
   # 真实本地环境配置与密钥文件（严禁提交！）
   .env
   .env.local
   .env.*.local
   ```
2. **必须提交不含任何真实密钥的 `.env.example` 模板文件**：
   把应用所需的全部环境变量键名、类型说明和安全的本地占位值写进 `.env.example` 并提交到 Git。新同事拉完仓库只需 `cp .env.example .env` 再填入个人测试令牌即可跑通：
   ```dotenv
   # 复制本文件为 .env 并填入本地开发值（严禁提交真实 .env）
   APP_ENV=dev
   APP_DEBUG=true
   APP_DB__HOST=127.0.0.1
   APP_DB__PORT=5432
   APP_DB__PASSWORD=change-me-local-only
   APP_JWT_SECRET=dev-only-replace-with-32-byte-random-string
   ```
3. **生产环境不放 `.env` 文件，由部署平台原生注入**：

| 部署形态 | 生产密钥与配置注入方式 | 工程安全要点 |
| :--- | :--- | :--- |
| **Kubernetes** | `Secret` 对象 + External Secrets Operator（对接云厂商密钥管家）或 CSI 挂载卷 | 避免将明文 Secret YAML 提交进 Git；优先通过 tmpfs 挂载到 `/run/secrets/` |
| **Docker / Compose** | 运行期 `-e` / `--env-file`（宿主机受保护路径）或 Docker Secrets 文件挂载 | **绝对禁止**在 `Dockerfile` 里 `COPY .env .` 或在 `ENV` / `ARG` 中写死密码（镜像层永久留痕！） |
| **Serverless / 边缘计算** | Cloudflare Workers Secrets（`wrangler secret put`）、AWS Secrets Manager / SSM Parameter Store | 运行期加密注入，部署日志与控制台界面自动掩码不可回读 |
| **企业密钥中心** | HashiCorp Vault、GCP Secret Manager、AWS KMS | 支持动态短生命周期数据库凭据（Dynamic Secrets）与自动定期轮换 |

!!! tip "环境变量 vs 挂载密钥文件（`_FILE` 约定）"
    虽然环境变量足以满足绝大多数应用，但子进程默认会继承父进程的环境变量，且某些容器诊断工具（如 `docker inspect` 或崩溃转储中的 `/proc/<pid>/environ`）可能意外暴露明文环境变量。对极高安全等级的服务，建议支持“文件挂载密钥”（例如 `APP_DB__PASSWORD_FILE=/run/secrets/db_password` 或 `pydantic-settings` 的 `secrets_dir`），从内存临时文件系统读取后即刻丢弃文件句柄。

---

## 密钥与敏感信息全生命周期防泄露规范

防止密钥泄露不能只靠“提醒开发者小心”，而要构建**运行期脱敏 + 提交前拦截 + 泄露后止血**三道工程防线。

### 防线一：运行期日志、序列化与异常栈脱敏

哪怕你没有把密码写进代码，下面三种日常操作依然会让密钥瞬间涌入 ELK / Datadog / Sentry 日志平台：

1. 启动时写 `logger.info("Starting with config: %s", settings)` —— 如果没用 `SecretStr` 或自定义脱敏类，所有密码立刻明文落盘。
2. 直接把带鉴权信息的完整数据库连接串（`postgresql://admin:s3cr3t@db.prod:5432/app`）写进重试告警日志。
3. 异常上报工具（如 Sentry）自动抓取调用栈局部变量时，将包含明文密钥的局部字典原样上传。

除了使用 `SecretStr` / `Secret` 封装所有密钥字段外，对包含用户名密码的 DSN 连接串也应统一做脱敏格式化：

```python
from urllib.parse import urlsplit, urlunsplit


def redact_url_credentials(url: str) -> str:
    """将 URL / 数据库连接串中的密码部分脱敏为 ***，安全用于日志输出。"""
    parts = urlsplit(url)
    if parts.password is None:
        return url

    host = parts.hostname or ""
    if ":" in host:  # IPv6 字面量需保留方括号
        host = f"[{host}]"
    port_suffix = f":{parts.port}" if parts.port is not None else ""
    user_prefix = f"{parts.username}:***@" if parts.username is not None else "***@"
    safe_netloc = f"{user_prefix}{host}{port_suffix}"
    return urlunsplit((parts.scheme, safe_netloc, parts.path, parts.query, parts.fragment))


raw_dsn = "postgresql://svc_user:P@ssw0rd_99@db.internal:5432/orders?sslmode=require"
safe_dsn = redact_url_credentials(raw_dsn)
assert safe_dsn == "postgresql://svc_user:***@db.internal:5432/orders?sslmode=require"
assert "P@ssw0rd_99" not in safe_dsn

# 不含密码的普通 URL 保持原样不变
public_url = "https://api.example.com/v1/health"
assert redact_url_credentials(public_url) == public_url
```

### 防线二：提交前与推送前自动密钥扫描（Shift-Left Gate）

人总会犯错，必须在敏感凭证离开本机之前用自动化钩子直接拦下：

- **本地 `pre-commit` 钩子**：在 `.pre-commit-config.yaml` 中接入 **`gitleaks`** 或 **`detect-secrets`**，每次 `git commit` 自动扫描暂存区是否包含高熵字符串、AWS Access Key、GitHub PAT、私钥头（`-----BEGIN PRIVATE KEY-----`）等模式：
  ```yaml
  # .pre-commit-config.yaml 片段
  repos:
    - repo: https://github.com/gitleaks/gitleaks
      rev: v8.23.3
      hooks:
        - id: gitleaks
  ```
- **远端仓库保护（GitHub Secret Scanning & Push Protection）**：在托管平台开启 Push Protection，即便开发者本地绕过了钩子（例如 `git commit --no-verify`），服务端也会在 `git push` 阶段直接拒绝携带已知厂商 Token 格式的推送。

### 防线三：密钥一旦泄露的正确应急响应（轮换优先，绝不只靠 `git revert`）

!!! danger "血泪教训：仅执行 `git revert` 或再提交一次删除密码，等于完全没修复！"
    很多人不小心把 API Key 推到远端后，第一反应是删掉密码再 `git commit && git push` 或 `git revert`。这完全无济于事：
    1. Git 的设计本质是追加式历史，旧 Commit 里的明文密钥依然永久躺在 `git log -p` 和远端对象库中；
    2. 对于公开仓库，互联网上的自动化爬虫平均在**几秒到几十秒内**就能扫走新推送的 AWS / OpenAI / GitHub 密钥！

一旦发现任何真实密钥进入过 Git 提交或暴露在外部日志中，必须立即按以下顺序处置：

1. **第一步（最高优先级，秒级执行）：吊销旧密钥并轮换新密钥（Revoke & Rotate）**——立刻在对应云平台或数据库侧作废已泄露凭证，签发全新密钥并通过生产密钥系统下发重启。只要旧密钥失效，泄露的密文就彻底变成废纸。
2. **第二步：审计排查（Audit）**——核对泄露时间窗口内的访问日志、账单用量与权限变更记录，确认是否已发生未授权调用或横向渗透。
3. **第三步（辅助善后）：清理仓库历史（可选）**——如果必须清除私有仓库历史残留，使用 **`git filter-repo`**（而非早已废弃的 `git filter-branch`）彻底抹除目标文件或替换敏感字符串并强制推送，同时通知所有协作者重新克隆。**切记：清理历史只是善后，永远不能替代第一步的密钥轮换！**

---

## 练习与实战

### 练习 1：实现支持“密钥文件（`_FILE`）”与强脱敏的配置加载器

在容器生产环境中，常见的安全约定是支持成对环境变量：若设置了 `APP_DB_PASSWORD_FILE`（指向挂载的密钥文件路径，如 `/run/secrets/db_password`），则读取该文件内容并去除末尾换行符；否则回退读取 `APP_DB_PASSWORD`；如果两者都未设置或文件不存在，则在启动期抛出清晰的 `ValueError`。

请你用纯标准库编写函数 `load_secret_from_env(name: str, env: Mapping[str, str]) -> Secret`，并处理以下边界情况：
1. 若同时设置了 `name` 和 `f"{name}_FILE"`，抛出 `ValueError` 拒绝歧义配置；
2. 若文件存在但内容去除空白后为空，抛出 `ValueError`；
3. 返回的 `Secret` 对象在 `str()`、`repr()` 中均不泄露明文，只有调用 `.reveal()` 才返回真实密钥。

??? success "点击查看答案与解析"
    拒绝“同时提供明文变量与 `_FILE` 变量”的歧义配置，是防止运维排查时搞不清到底哪份密码生效的重要工程细节：

    ```python
    import tempfile
    from collections.abc import Mapping
    from pathlib import Path


    class Secret:
        __slots__ = ("_value",)

        def __init__(self, value: str) -> None:
            self._value = value

        def reveal(self) -> str:
            return self._value

        def __repr__(self) -> str:
            return "Secret('**********')"

        def __str__(self) -> str:
            return "**********"


    def load_secret_from_env(name: str, env: Mapping[str, str]) -> Secret:
        file_key = f"{name}_FILE"
        direct_val = env.get(name)
        file_path_str = env.get(file_key)

        if direct_val and file_path_str:
            raise ValueError(f"Ambiguous config: set either {name} or {file_key}, not both")

        if file_path_str:
            secret_path = Path(file_path_str)
            if not secret_path.is_file():
                raise ValueError(f"Secret file referenced by {file_key} not found: {secret_path}")
            content = secret_path.read_text(encoding="utf-8").strip()
            if not content:
                raise ValueError(f"Secret file referenced by {file_key} is empty: {secret_path}")
            return Secret(content)

        if direct_val and direct_val.strip():
            return Secret(direct_val.strip())

        raise ValueError(f"Missing required secret: set {name} or {file_key}")


    with tempfile.TemporaryDirectory() as tmp:
        secret_file = Path(tmp) / "db_password"
        secret_file.write_text("ultra-secret-pw\n", encoding="utf-8")

        # 1. 通过 _FILE 加载
        s1 = load_secret_from_env("APP_DB_PASSWORD", {"APP_DB_PASSWORD_FILE": str(secret_file)})
        assert s1.reveal() == "ultra-secret-pw"
        assert "ultra-secret" not in repr(s1) and "ultra-secret" not in str(s1)

        # 2. 同时设置两者时快速失败
        try:
            load_secret_from_env(
                "APP_DB_PASSWORD",
                {"APP_DB_PASSWORD": "a", "APP_DB_PASSWORD_FILE": str(secret_file)},
            )
        except ValueError as exc:
            assert "Ambiguous" in str(exc)
        else:
            raise AssertionError("Expected ValueError on ambiguous secret sources")
    ```

### 练习 2：编写 `.env.example` 与配置 Schema 的一致性 CI 检查器

团队项目迭代半年后，经常出现代码里新增了 3 个必填环境变量，但大家忘了同步更新 `.env.example`，导致新同事按模板复制启动时报错。

请编写一个标准库校验函数 `check_env_example_sync(required_keys: set[str], example_text: str) -> list[str]`：
1. 解析 `.env.example` 中的所有键名；
2. 找出 `required_keys` 中漏写在 `.env.example` 的键名；
3. 同时检查 `.env.example` 中是否疑似误填了真实密钥前缀（例如以 `sk-live-`、`ghp_`、`AKIA` 开头的危险值），返回所有问题告警列表。

??? success "点击查看答案与解析"
    把这类检查作为一条单元测试放进 `tests/test_config.py`，就能在 CI 阶段永久杜绝文档模板漂移和样例密钥误入库：

    ```python
    SUSPICIOUS_PREFIXES = ("sk-live-", "ghp_", "AKIA", "-----BEGIN ")


    def check_env_example_sync(required_keys: set[str], example_text: str) -> list[str]:
        declared: dict[str, str] = {}
        issues: list[str] = []

        for lineno, raw_line in enumerate(example_text.splitlines(), start=1):
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip("'\"")
            declared[key] = val

            for prefix in SUSPICIOUS_PREFIXES:
                if val.startswith(prefix):
                    issues.append(f"Line {lineno}: {key} looks like a real secret ({prefix}...)")

        missing = sorted(required_keys - declared.keys())
        for key in missing:
            issues.append(f"Missing required key in .env.example: {key}")

        return issues


    required = {"APP_ENV", "APP_DATABASE_URL", "APP_JWT_SECRET"}

    bad_example = """
    APP_ENV=dev
    APP_JWT_SECRET=sk-live-real-leaked-key
    """
    problems = check_env_example_sync(required, bad_example)
    assert len(problems) == 2
    assert any("APP_DATABASE_URL" in p for p in problems)
    assert any("looks like a real secret" in p for p in problems)

    good_example = """
    APP_ENV=dev
    APP_DATABASE_URL=postgresql://dev:change-me@localhost:5432/app
    APP_JWT_SECRET=change-me-local-only
    """
    assert check_env_example_sync(required, good_example) == []
    ```

### 练习 3：为日志字典编写递归敏感字段脱敏器

假设你的服务在启动或处理 Webhook 请求时，需要把一个嵌套字典（可能包含多层嵌套 `dict` 与 `list`）格式化为安全日志。编写函数 `redact_mapping(obj: object) -> object`：
- 凡是字典键名（忽略大小写）包含 `"password"`、`"secret"`、`"token"`、`"api_key"`、`"authorization"` 之一，将其值替换为 `"***REDACTED***"`；
- 递归处理嵌套 `dict` 与 `list`，且**不原地修改**原始输入字典；
- 对普通非敏感字段原样保留。

??? success "点击查看答案与解析"
    纯函数递归构造新副本，避免修改业务正在使用的原始数据结构，同时在日志落盘前彻底抹去任意深度的敏感键值：

    ```python
    SENSITIVE_KEYWORDS = ("password", "secret", "token", "api_key", "authorization")


    def _is_sensitive_key(key: str) -> bool:
        lowered = key.lower()
        return any(word in lowered for word in SENSITIVE_KEYWORDS)


    def redact_mapping(obj: object) -> object:
        if isinstance(obj, dict):
            return {
                k: "***REDACTED***" if _is_sensitive_key(str(k)) else redact_mapping(v)
                for k, v in obj.items()
            }
        if isinstance(obj, list):
            return [redact_mapping(item) for item in obj]
        return obj


    payload = {
        "service": "billing",
        "db": {"host": "db.internal", "db_password": "p1", "port": 5432},
        "headers": [
            {"Authorization": "Bearer abc123", "User-Agent": "acme/1.0"},
            {"X-Api_Key": "k-999"},
        ],
    }

    safe = redact_mapping(payload)
    assert safe == {
        "service": "billing",
        "db": {"host": "db.internal", "db_password": "***REDACTED***", "port": 5432},
        "headers": [
            {"Authorization": "***REDACTED***", "User-Agent": "acme/1.0"},
            {"X-Api_Key": "***REDACTED***"},
        ],
    }
    # 验证未原地修改原始 payload
    assert payload["db"]["db_password"] == "p1"
    ```
