# 应用配置与密钥管理

本文介绍 Python 应用中配置与代码的边界划分、多层配置来源的覆盖规则、启动时类型转换与校验、本地 `.env` 文件规范，以及运行期和版本控制中的密钥保护。标准库示例基于 Python 3.14（兼容 Python 3.12+），声明式强类型配置一节依赖第三方包 `pydantic-settings`。

## 配置与代码的边界 { #12-factor-app }

依据 Twelve-Factor App 的配置原则，构建产物本身不应绑定具体部署环境。CI 构建出的同一个 Wheel 或容器镜像，在开发、预发和生产环境中应保持字节级一致；各环境之间的连接地址、超时阈值、并发数和功能开关全部作为外部配置在启动时注入。

```mermaid
flowchart LR
    Build["CI 构建唯一不可变产物\nWheel / Docker Image"] --> Dev["Dev 环境\n注入本地环境变量"]
    Build --> Staging["Staging 环境\n注入预发配置与密钥"]
    Build --> Prod["Prod 环境\n注入生产配置与 Secret"]
```

如果把环境差异写成 `dev_config.py`、`prod_config.py`，再用 `if ENV == "prod":` 分支切换，每新增一个 `qa`、区域集群或临时压测环境，都不得不修改代码并重新构建发布。更稳妥的做法是将环境差异拆解为彼此独立、正交的配置项（如 `DATABASE_URL`、`LOG_LEVEL`、`HTTP_TIMEOUT_SEC`、`ENABLE_TLS`），由部署环境分别赋值。

在模块设计上，配置读取应集中在程序入口，业务函数和类只接收已校验的参数或配置对象，而不在内部直接读取 `os.environ`。这样业务代码不依赖进程全局状态，单元测试也不必反复修改环境变量。

实际项目中可按是否随部署环境变化、是否包含敏感信息，将参数划分为三类：

| 类别 | 典型内容 | 存放位置 |
| :--- | :--- | :--- |
| 代码内常量 | 协议状态码、算法常数、业务状态枚举、路由结构 | Python 源码（如 `constants.py`、`Enum`） |
| 非敏感运行期配置 | 监听端口、日志级别、超时秒数、连接池上限、上游域名、功能开关 | 环境变量、`config.toml`、命令行参数 |
| 敏感凭据与密钥 | 数据库密码、JWT 签名密钥、第三方 API Key、TLS 私钥、Webhook Secret | 平台密钥系统（K8s Secret / Vault / 云密钥管理）或本地未入库的 `.env` |

## 多层配置来源与覆盖顺序 { #_4 }

### 区分缺席、`0` 与空字符串

环境变量读出来总是字符串，命令行参数可能未传入，配置文件也可能显式写着 `0` 或 `False`。合并多层配置时，必须用 `is not None` 判断参数是否出现，不能用 `cli or env_val or file_val` 这种布尔短路写法，否则合法的 `0` 或 `False` 会被当成假值而错误回退到低优先级来源。

```python
from collections.abc import Mapping


def resolve_timeout(
    file_config: Mapping[str, int],
    env: Mapping[str, str],
    cli: int | None,
) -> tuple[int, str]:
    candidates: list[tuple[str, int | str | None]] = [
        ("命令行", cli),
        ("环境变量", env.get("APP_TIMEOUT")),
        ("配置文件", file_config.get("timeout")),
        ("默认值", 5),
    ]
    for source, raw in candidates:
        if raw is not None and raw != "":
            seconds = int(raw)
            if not 0 <= seconds <= 60:
                raise ValueError(f"{source}中的超时超出范围: {seconds}")
            return seconds, source
    raise ValueError("未能解析超时配置")


print(resolve_timeout({"timeout": 10}, {"APP_TIMEOUT": "3"}, None))
print(resolve_timeout({"timeout": 10}, {"APP_TIMEOUT": "3"}, 0))
print(resolve_timeout({"timeout": 10}, {"APP_TIMEOUT": ""}, None))
```

输出：

```text
(3, '环境变量')
(0, '命令行')
(10, '配置文件')
```

这里同时明确了空字符串的语义：`APP_TIMEOUT=""` 视为未设置并继续回退。不同应用也可以约定空字符串表示“显式清空”或直接作为非法值报错，关键是在入口代码里写清楚，不留给隐式转换。另外，程序可以在启动日志中打印非敏感配置的生效来源，但对密钥字段只记录来源或“已配置”，不要输出原值。

### 五层配置优先级

中大型服务通常同时存在配置文件、环境变量和启动参数。常见且符合直觉的覆盖顺序从高到低为：

```mermaid
flowchart TB
    L1["1. 命令行参数（CLI Flags）— 最高优先级\n例如 --port 9000 --log-level DEBUG"]
    L2["2. 进程环境变量（os.environ）\n由容器编排 / systemd / CI / Shell 注入"]
    L3["3. 本地 .env 文件（仅开发环境）\n提升本地效率，不覆盖已有真实环境变量"]
    L4["4. 结构化配置文件（config.toml / YAML）\n承载复杂嵌套的非敏感策略"]
    L5["5. 代码内安全默认值 — 最低优先级\n仅用于本地启动，不存放生产连接串或弱密钥"]
    L1 --> L2 --> L3 --> L4 --> L5
```

> 加载本地 `.env` 文件时，默认不要覆盖进程里已经存在的真实环境变量（即 `override=False`）。这样即便容器里意外残留了 `.env`，部署平台注入的配置或命令行临时指定的 `APP_LOG_LEVEL=DEBUG` 依然优先生效。

下面仅使用 Python 3.11+ 标准库 `tomllib`、`argparse` 和 `dataclasses` 实现一个 5 层配置合并器：

```python
import argparse
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass


def parse_dotenv(text: str) -> dict[str, str]:
    """解析极简 .env 文本：跳过空行和注释，去除首尾成对引号。"""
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
    # 第 5 层：安全默认值
    host = "127.0.0.1"
    port = 8000
    log_level = "INFO"
    workers = 2

    # 第 4 层：结构化配置文件 config.toml
    if toml_text:
        server_tbl = tomllib.loads(toml_text).get("server", {})
        if "host" in server_tbl:
            host = str(server_tbl["host"])
        if "port" in server_tbl:
            port = int(server_tbl["port"])
        if "log_level" in server_tbl:
            log_level = str(server_tbl["log_level"])
        if "workers" in server_tbl:
            workers = int(server_tbl["workers"])

    # 第 3 层：本地 .env；第 2 层：进程真实环境变量覆盖 .env
    env_layer = parse_dotenv(dotenv_text)
    if environ:
        env_layer.update(environ)

    if env_layer.get("APP_HOST"):
        host = env_layer["APP_HOST"]
    if env_layer.get("APP_PORT"):
        port = int(env_layer["APP_PORT"])
    if env_layer.get("APP_LOG_LEVEL"):
        log_level = env_layer["APP_LOG_LEVEL"]
    if env_layer.get("APP_WORKERS"):
        workers = int(env_layer["APP_WORKERS"])

    # 第 1 层：命令行参数（仅覆盖显式传入的选项）
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--host")
    parser.add_argument("--port", type=int)
    parser.add_argument("--log-level")
    parser.add_argument("--workers", type=int)
    cli_ns = parser.parse_args(argv if argv is not None else [])

    if cli_ns.host is not None:
        host = cli_ns.host
    if cli_ns.port is not None:
        port = cli_ns.port
    if cli_ns.log_level is not None:
        log_level = cli_ns.log_level
    if cli_ns.workers is not None:
        workers = cli_ns.workers

    return ServerConfig(
        host=host,
        port=port,
        log_level=log_level.upper(),
        workers=workers,
    )


cfg = load_layered_config(
    toml_text='[server]\nhost = "0.0.0.0"\nport = 8080\nworkers = 4\n',
    dotenv_text='APP_PORT=8100\nAPP_LOG_LEVEL="warning"\n',
    environ={"APP_PORT": "9000"},
    argv=["--log-level", "debug"],
)
print(cfg)
```

输出：

```text
ServerConfig(host='0.0.0.0', port=9000, log_level='DEBUG', workers=4)
```

可以看到：`host` 与 `workers` 沿用 TOML 配置文件，`port` 由进程环境变量覆盖 `.env` 中的 `8100`，`log_level` 则由命令行参数覆盖 `.env` 中的 `warning`。

## 启动时校验与强类型建模 { #fail-fast }

### 分散调用 `os.getenv()` 的问题

在各个业务模块里直接调用 `os.getenv()` 会带来三类典型问题：

1. **错误延迟暴露**：缺少必填变量或拼错键名（例如把 `SMTP_HOST` 写成 `SMPT_HOST`）在进程启动与健康检查阶段不会报错，直到低频业务路径执行时才触发异常。
2. **字符串弱类型陷阱**：环境变量的值始终是字符串。Python 中任何非空字符串的布尔值都是 `True`，因此 `bool(os.getenv("SMTP_TLS", "false"))` 永远得到 `True`。
3. **测试隔离困难**：函数隐式依赖全局 `os.environ`，多个测试并发运行时容易互相污染。

```python
print(bool("false"), bool("0"), bool(""))
```

输出：

```text
True True False
```

对应的工程做法是 **Fail-Fast + 不可变强类型对象**：在程序启动入口一次性读取全部配置，完成类型解析、范围检查与跨字段约束校验，并汇总报错后立刻退出；通过校验后将 `frozen=True` 的配置对象传递给各业务组件。

### 零依赖标准库方案

对于轻量级 CLI、基础脚本或希望保持零第三方依赖的项目，可以使用 `dataclass(frozen=True, slots=True)` 配合严格的布尔解析函数和自定义 `Secret` 包装类：

```python
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit


class Secret:
    """敏感字符串包装类：屏蔽 str/repr 中的明文，避免意外打印到日志。"""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        if not value:
            raise ValueError("Secret value cannot be empty")
        self._value = value

    def reveal(self) -> str:
        """仅在传递给数据库驱动或请求头的最外层显式解包。"""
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
    raise ValueError(f"{key} 必须是布尔值 (true/false/1/0)，收到 {raw!r}")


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
            errors.append(f"APP_ENV 必须是 dev/staging/prod，收到 {env_name!r}")

        raw_port = env_map.get("APP_PORT", "8000")
        try:
            port = int(raw_port)
            if not 1 <= port <= 65535:
                errors.append(f"APP_PORT 超出合法范围 1..65535: {port}")
        except ValueError:
            port = 0
            errors.append(f"APP_PORT 必须是整数，收到 {raw_port!r}")

        try:
            debug = parse_strict_bool(env_map.get("APP_DEBUG", "false"), key="APP_DEBUG")
        except ValueError as exc:
            debug = False
            errors.append(str(exc))

        database_url = env_map.get("APP_DATABASE_URL", "").strip()
        if not database_url:
            errors.append("缺少必填项 APP_DATABASE_URL")
        elif urlsplit(database_url).scheme not in {"postgresql", "sqlite", "mysql"}:
            scheme = urlsplit(database_url).scheme
            errors.append(f"APP_DATABASE_URL 协议不受支持: {scheme!r}")

        raw_key = env_map.get("APP_API_KEY", "").strip()
        if not raw_key:
            errors.append("缺少必填项 APP_API_KEY")

        # 跨字段约束：生产环境不允许开启 debug
        if env_name == "prod" and debug:
            errors.append("APP_ENV=prod 时 APP_DEBUG 不能为 true")

        if errors:
            raise ValueError("配置校验失败:\n- " + "\n- ".join(errors))

        return cls(
            env=env_name,
            port=port,
            debug=debug,
            database_url=database_url,
            api_key=Secret(raw_key),
        )


ok = AppSettings.from_environ(
    {
        "APP_ENV": "prod",
        "APP_PORT": "8080",
        "APP_DEBUG": "false",
        "APP_DATABASE_URL": "postgresql://app@db.internal:5432/prod",
        "APP_API_KEY": "sk-live-example-999",
    }
)
print(ok)
print("解包密钥:", ok.api_key.reveal())

try:
    AppSettings.from_environ({"APP_ENV": "prod", "APP_DEBUG": "true", "APP_PORT": "abc"})
except ValueError as exc:
    print(exc)
```

输出：

```text
AppSettings(env='prod', port=8080, debug=False, database_url='postgresql://app@db.internal:5432/prod', api_key=Secret('**********'))
解包密钥: sk-live-example-999
配置校验失败:
- APP_PORT 必须是整数，收到 'abc'
- 缺少必填项 APP_DATABASE_URL
- 缺少必填项 APP_API_KEY
- APP_ENV=prod 时 APP_DEBUG 不能为 true
```

一次性收集并输出所有配置错误，比每修一个再重启看下一个报错高效得多。

### 声明式方案：`pydantic-settings`

当 Web 服务或后台 Worker 的配置字段达到数十个，且包含多层嵌套结构时，手工编写解析逻辑会迅速膨胀。现代 Python 项目普遍使用基于 Pydantic v2 的 `pydantic-settings`（安装命令：`uv add pydantic-settings`），它内置环境变量前缀映射、嵌套分隔符、`.env` 读取、`SecretStr` 脱敏与跨字段校验：

```python
# 需安装第三方依赖：uv add pydantic-settings
from typing import Literal

from pydantic import BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseModel):
    host: str = "localhost"
    port: int = Field(default=5432, ge=1, le=65535)
    name: str = "app"
    user: str = "postgres"
    password: SecretStr  # repr / str / model_dump_json 均输出 '**********'
    ssl_mode: Literal["disable", "require", "verify-full"] = "require"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="APP_",          # 只读取 APP_ 前缀，避免与系统环境变量重名
        env_nested_delimiter="__",  # APP_DB__HOST 映射到 settings.db.host
        env_file=".env",            # 存在 .env 时自动加载，真实 os.environ 始终优先
        env_file_encoding="utf-8",
        extra="ignore",             # 忽略未声明的杂项变量；严格场景可设为 "forbid"
        frozen=True,                # 实例化后禁止修改
    )

    env: Literal["dev", "staging", "prod"] = "dev"
    debug: bool = False
    http_timeout_sec: float = Field(default=10.0, gt=0.0, le=120.0)
    db: DatabaseSettings
    jwt_secret: SecretStr

    @model_validator(mode="after")
    def enforce_production_rules(self) -> "Settings":
        if self.env == "prod":
            if self.debug:
                raise ValueError("生产环境 debug 必须为 False")
            if self.db.ssl_mode == "disable":
                raise ValueError("生产环境 db.ssl_mode 不能为 disable")
        return self


# 运行时所需环境变量示例：
# APP_ENV=prod
# APP_DB__HOST=db.internal
# APP_DB__PORT=5432
# APP_DB__PASSWORD=real-prod-password
# APP_JWT_SECRET=real-jwt-signing-key
#
# settings = Settings()
# raw_pwd = settings.db.password.get_secret_value()
```

`pydantic-settings` 还支持 `secrets_dir="/run/secrets"`，可直接读取 Docker Secrets 或 Kubernetes CSI 卷挂载的独立密钥文件，不需要把明文塞进进程环境变量。

## 本地环境文件与平台注入 { #env }

Python 解释器本身不会自动读取 `.env` 文件，它只是本地开发工具（如 `pydantic-settings`、`python-dotenv` 或 `uv run --env-file .env`）采用的约定。使用 `.env` 时应落实三点规范：

1. **在 `.gitignore` 中忽略所有真实环境文件**：

```gitignore
# 本地真实配置与密钥文件，不提交到版本库
.env
.env.local
.env.*.local
```

2. **在仓库中维护 `.env.example` 模板**：列出全部必需键名、说明和安全的本地占位值，供协作者执行 `cp .env.example .env` 后填入个人测试凭据：

```dotenv
# 复制本文件为 .env 并填入本地开发值，不要提交真实 .env
APP_ENV=dev
APP_DEBUG=true
APP_DB__HOST=127.0.0.1
APP_DB__PORT=5432
APP_DB__PASSWORD=change-me-local-only
APP_JWT_SECRET=dev-only-replace-with-32-byte-random-string
```

3. **生产环境由部署平台原生注入，不打包或上传 `.env` 文件**：

| 部署形态 | 生产配置与密钥注入方式 | 安全要点 |
| :--- | :--- | :--- |
| Kubernetes | `Secret` 对象 + External Secrets Operator 或 CSI 卷挂载 | 不把明文 Secret 清单提交进 Git；高敏感密钥优先通过内存卷挂载到 `/run/secrets/` |
| Docker / Compose | 运行期 `-e` / `--env-file`（宿主机受控路径）或 Docker Secrets 文件挂载 | 不要在 `Dockerfile` 里 `COPY .env .`，也不要在 `ENV` / `ARG` 中写入密码（镜像层会永久保留记录） |
| Serverless / 边缘平台 | Cloudflare Workers Secrets（`wrangler secret put`）、AWS Secrets Manager / SSM Parameter Store | 平台运行期加密注入，部署日志与控制台自动遮蔽 |
| 企业密钥中心 | HashiCorp Vault、GCP Secret Manager、AWS KMS | 支持动态短生命周期数据库凭据和定期轮换 |

### 环境变量与 `_FILE` 密钥文件约定

环境变量足以满足多数 Web 服务，但子进程默认会继承父进程的完整环境变量，且 `docker inspect`、进程监控工具或崩溃转储中的 `/proc/<pid>/environ` 可能暴露明文。

对安全要求更高的服务，可以支持 `_FILE` 成对约定（例如 `APP_DB_PASSWORD_FILE=/run/secrets/db_password`）：启动时从内存临时文件系统读取密钥并去掉末尾换行符。若调用方同时提供了 `APP_DB_PASSWORD` 和 `APP_DB_PASSWORD_FILE`，应在启动阶段报错拒绝歧义配置，防止排查时无法确定哪份密码生效。

## 减少敏感数据暴露与泄露处置 { #_5 }

### 运行期日志与连接串脱敏

即使代码中没有硬编码密码，以下三类操作仍会把密钥写入日志或监控系统：

- 启动时直接打印完整配置对象（未用 `SecretStr` 或脱敏类包装）；
- 将带有用户名密码的数据库连接串原样写进重试或告警日志；
- 异常监控工具（如 Sentry）上报调用栈局部变量时带出包含密钥的字典。

除使用 `SecretStr` / `Secret` 封装独立密钥外，输出 DSN 或带鉴权信息的 URL 前应统一替换密码部分。下面使用标准库 `urllib.parse` 实现连接串脱敏（兼容 IPv6 主机地址的方括号）：

```python
from urllib.parse import urlsplit, urlunsplit


def redact_url_credentials(url: str) -> str:
    """将 URL 或数据库连接串中的密码替换为 ***，用于安全日志输出。"""
    parts = urlsplit(url)
    if parts.password is None:
        return url

    host = parts.hostname or ""
    if ":" in host:  # IPv6 字面量需要保留方括号
        host = f"[{host}]"
    port_suffix = f":{parts.port}" if parts.port is not None else ""
    user_prefix = f"{parts.username}:***@" if parts.username is not None else "***@"
    safe_netloc = f"{user_prefix}{host}{port_suffix}"
    return urlunsplit((parts.scheme, safe_netloc, parts.path, parts.query, parts.fragment))


raw_dsn = "postgresql://svc_user:P@ssw0rd_99@db.internal:5432/orders?sslmode=require"
print(redact_url_credentials(raw_dsn))
print(redact_url_credentials("https://api.example.com/v1/health"))
```

输出：

```text
postgresql://svc_user:***@db.internal:5432/orders?sslmode=require
https://api.example.com/v1/health
```

### 提交前与推送前密钥扫描

仅靠人工复查难以彻底避免误提交，应在本地和远端同时部署自动拦截：

- **本地 `pre-commit` 钩子**：在 `.pre-commit-config.yaml` 中接入 `gitleaks` 或 `detect-secrets`，在 `git commit` 阶段扫描高熵字符串、常见云厂商密钥前缀和私钥头（如 `-----BEGIN PRIVATE KEY-----`）：

```yaml
# .pre-commit-config.yaml 片段
repos:
  - repo: https://github.com/gitleaks/gitleaks
    rev: v8.23.3
    hooks:
      - id: gitleaks
```

- **远端仓库 Push Protection**：在 GitHub / GitLab 等代码托管平台开启 Secret Scanning 与 Push Protection。即使本地使用了 `git commit --no-verify` 跳过钩子，服务端仍会在 `git push` 时拒绝包含已知厂商 Token 格式的提交。

### 密钥泄露后的应急处置

> 仅执行 `git revert` 或新提交一次删除密码，不能修复泄露。Git 历史是追加式的，旧提交中的明文仍保留在 `git log -p` 和远端对象库中；公开仓库推送的常见云密钥往往在几秒到几十秒内就会被自动化爬虫抓取。

一旦确认真实凭据进入 Git 提交或外部日志，按以下顺序处置：

1. **吊销并轮换密钥（首要步骤）**：立即在对应云平台、数据库或第三方服务侧作废已泄露凭据，签发新密钥并下发重启服务。只要旧凭据失效，泄露内容即失去利用价值。
2. **审计影响范围**：核对泄露时间窗口内的访问日志、账单用量与权限变更记录，确认是否存在未授权调用。
3. **清理仓库历史（善后措施）**：若需要从私有仓库抹除残留历史，使用 `git filter-repo`（替代已废弃的 `git filter-branch`）清除对应文件或替换敏感字符串并强制推送，再通知所有协作者重新克隆。清理历史只能作为善后，不能替代第一步的密钥轮换。

## 习题

??? question "习题 1：实现支持 `_FILE` 约定的安全密钥加载器"

    容器环境常用成对环境变量传递密钥：若设置了 `APP_DB_PASSWORD_FILE`（指向挂载文件路径，如 `/run/secrets/db_password`），则读取文件内容并去除首尾空白；否则回退读取 `APP_DB_PASSWORD`。

    请用标准库实现 `load_secret_from_env(name: str, env: Mapping[str, str]) -> Secret`，满足：

    1. 同时设置 `name` 和 `f"{name}_FILE"` 时抛出 `ValueError` 拒绝歧义；
    2. 文件不存在或去除空白后为空时抛出 `ValueError`；
    3. 返回的 `Secret` 对象在 `str()` 和 `repr()` 中不暴露明文，只有调用 `.reveal()` 才返回原值。

    ??? note "参考解答"

        同时拒绝明文变量与 `_FILE` 变量共存，可避免运维排查时误判生效来源：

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
                raise ValueError(f"配置歧义：只能设置 {name} 或 {file_key} 其中之一")

            if file_path_str:
                secret_path = Path(file_path_str)
                if not secret_path.is_file():
                    raise ValueError(f"{file_key} 指向的文件不存在: {secret_path}")
                content = secret_path.read_text(encoding="utf-8").strip()
                if not content:
                    raise ValueError(f"{file_key} 指向的文件为空: {secret_path}")
                return Secret(content)

            if direct_val and direct_val.strip():
                return Secret(direct_val.strip())

            raise ValueError(f"缺少必填密钥：请设置 {name} 或 {file_key}")


        with tempfile.TemporaryDirectory() as tmp:
            secret_file = Path(tmp) / "db_password"
            secret_file.write_text("ultra-secret-pw\n", encoding="utf-8")

            s = load_secret_from_env("APP_DB_PASSWORD", {"APP_DB_PASSWORD_FILE": str(secret_file)})
            print("掩码:", s, "| 解包:", s.reveal())

            try:
                load_secret_from_env(
                    "APP_DB_PASSWORD",
                    {"APP_DB_PASSWORD": "plain", "APP_DB_PASSWORD_FILE": str(secret_file)},
                )
            except ValueError as exc:
                print("歧义拦截:", exc)
        ```

        输出：

        ```text
        掩码: ********** | 解包: ultra-secret-pw
        歧义拦截: 配置歧义：只能设置 APP_DB_PASSWORD 或 APP_DB_PASSWORD_FILE 其中之一
        ```

??? question "习题 2：编写 `.env.example` 与配置项的一致性检查器"

    项目演进过程中，新增的必填环境变量容易漏写进 `.env.example`，或者有人不小心把真实密钥填进了示例文件。请用标准库实现 `check_env_example_sync(required_keys: set[str], example_text: str) -> list[str]`：

    1. 解析 `.env.example` 中的所有键值对；
    2. 找出 `required_keys` 中漏写的键名；
    3. 检查值是否以常见真实密钥前缀（如 `sk-live-`、`ghp_`、`AKIA`、`-----BEGIN `）开头，返回全部问题列表。

    ??? note "参考解答"

        可以将此检查放进 `tests/test_config.py`，在 CI 阶段自动拦截模板漂移与样例密钥误入库：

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
                        issues.append(f"Line {lineno}: {key} 疑似包含真实密钥 ({prefix}...)")

            for key in sorted(required_keys - declared.keys()):
                issues.append(f".env.example 缺少必填项: {key}")

            return issues


        required = {"APP_ENV", "APP_DATABASE_URL", "APP_JWT_SECRET"}
        bad_example = """
        APP_ENV=dev
        APP_JWT_SECRET=sk-live-example-leaked-key
        """
        for item in check_env_example_sync(required, bad_example):
            print(item)
        ```

        输出：

        ```text
        Line 3: APP_JWT_SECRET 疑似包含真实密钥 (sk-live-...)
        .env.example 缺少必填项: APP_DATABASE_URL
        ```

??? question "习题 3：编写递归敏感字段脱敏函数"

    服务在记录结构化配置或 Webhook 负载前，需要对任意深度的嵌套 `dict` 与 `list` 做敏感字段脱敏。请实现 `redact_mapping(obj: object) -> object`：

    1. 字典键名（忽略大小写）包含 `"password"`、`"secret"`、`"token"`、`"api_key"`、`"authorization"` 之一时，其值替换为 `"***REDACTED***"`；
    2. 递归处理嵌套 `dict` 和 `list`，且不原地修改原始输入对象；
    3. 非敏感字段原样保留。

    ??? note "参考解答"

        通过递归返回新容器，既能清理多层嵌套中的敏感键值，又不影响业务代码继续使用原对象：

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
        print("脱敏后:", safe)
        print("原值未变:", payload["db"]["db_password"])
        ```

        输出：

        ```text
        脱敏后: {'service': 'billing', 'db': {'host': 'db.internal', 'db_password': '***REDACTED***', 'port': 5432}, 'headers': [{'Authorization': '***REDACTED***', 'User-Agent': 'acme/1.0'}, {'X-Api_Key': '***REDACTED***'}]}
        原值未变: p1
        ```

## 参考资料

- [The Twelve-Factor App: III. Config](https://12factor.net/config)
- [Python 官方文档 — `tomllib` 解析 TOML](https://docs.python.org/3/library/tomllib.html)
- [Python 官方文档 — `os.environ` 进程环境变量](https://docs.python.org/3/library/os.html#os.environ)
- [Pydantic Settings 官方文档](https://docs.pydantic.dev/latest/concepts/pydantic_settings/)
- [git-filter-repo 官方仓库](https://github.com/newren/git-filter-repo)
