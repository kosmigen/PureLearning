# 摘要、随机数与标识符

本文整理 Python 标准库中的内容摘要与口令派生（`hashlib`）、带密钥消息认证（`hmac`）、伪随机与密码学安全随机（`random`、`secrets`）、分布式标识符（`uuid`，含 Python 3.14 新增的 `uuid7`）以及传输编码（`base64`、Hex、`urllib.parse`）。示例基于 Python 3.14（绝大多数用法适用于 Python 3.12+）。

## 内容摘要与口令派生 { #hashlib }

摘要函数将任意长度的字节序列映射到固定长度的输出。校验文件内容时，决定结果的是输入字节序列及其顺序，与每次读取的块大小无关。校验下载产物时，用于对比的期望摘要也必须来自可信渠道——如果文件和校验值同时被替换，单纯比对二者无法识别来源是否被篡改。

### 内置 `hash()` 与 `hashlib` 的区别

内置函数 `hash(obj)` 与标准库 `hashlib` 面向完全不同的问题，不能混用：

| 对比维度 | 内置 `hash(obj)` | `hashlib` 密码学摘要（如 SHA-256、BLAKE2b） |
| :--- | :--- | :--- |
| 用途 | 进程内 `dict` / `set` 哈希表寻址 | 跨进程、跨语言的内容指纹、防篡改校验与签名摘要 |
| 跨进程确定性 | 不确定；受 `PYTHONHASHSEED` 随机种子影响，每次重启进程结果不同（用于防御 HashDoS） | 确定；相同字节序列在任何时间、平台与语言中产出相同结果 |
| 输出与抗碰撞性 | 64 位有符号整数，易构造碰撞，不可用于安全校验 | 256～512 位定长字节，具备抗碰撞与单向性 |

不要将内置 `hash(user_id) % 16` 的结果落盘或用于数据库分片路由——进程重启后 `PYTHONHASHSEED` 变化，同一键会被路由到错误分片。需要跨进程一致的确定性分片哈希时，应改用 `hashlib`，例如 `int.from_bytes(hashlib.blake2b(user_id.encode(), digest_size=8).digest()) % 16`。

### 主流密码学摘要算法选型

`hashlib` 底层复用 OpenSSL 与硬件加速实现（如 SHA-NI）。日常选型可参考下表：

| 算法 | 摘要位数 | 安全状态 | 选型定位 |
| :--- | :---: | :--- | :--- |
| `md5` / `sha1` | 128 / 160 bit | 已存在实用级碰撞攻击 | 不应用于签名、证书或安全校验；仅兼容历史非安全校验和时传入 `usedforsecurity=False` |
| `sha256` / `sha512` | 256 / 512 bit | 安全（NIST SHA-2） | 现代 CPU 普遍硬件加速，生态兼容性最广，适合软件包校验、JWT 与 API 签名 |
| `sha3_256` | 256 bit | 安全（Keccak 海绵结构） | 结构独立于 SHA-2，天然不受长度扩展攻击影响 |
| `blake2b` / `blake2s` | 最高 512 / 256 bit（可自定义 `digest_size`） | 安全 | 软件计算速度快，原生支持密钥模式（`key=`）与域分离标签（`person=`），适合高性能内容去重指纹 |

摘要函数只接收字节类对象（`bytes`、`bytearray`、`memoryview`），字符串需先 `.encode("utf-8")`。`digest()` 返回原始字节，`hexdigest()` 返回便于展示和存储的十六进制字符串：

```python
import hashlib

payload = "Kosmigen-2026-发布包".encode("utf-8")

sha256_obj = hashlib.sha256(payload)
print("SHA-256 字节/hex长度:", len(sha256_obj.digest()), len(sha256_obj.hexdigest()))
print("SHA-256 hex前缀    :", sha256_obj.hexdigest()[:16])

# BLAKE2b 自定义输出字节长度与域分离标签
short_fp = hashlib.blake2b(payload, digest_size=16, person=b"doc-dedup-v1").hexdigest()
print("BLAKE2b-128        :", short_fp, "长度:", len(short_fp))
```

输出：

```text
SHA-256 字节/hex长度: 32 64
SHA-256 hex前缀    : 450065f6a6dc328e
BLAKE2b-128        : 778ede1826ebc1f5e10eec228b6ed3db 长度: 32
```

### 分块更新与 `hashlib.file_digest()`

密码学摘要器维护增量状态：连续调用多次 `update(chunk)` 与一次性传入拼接后的完整字节序列结果完全一致；哪怕仅去掉末尾一个换行符，输入变化就会产出截然不同的摘要。

计算大文件（镜像、模型权重、归档包）摘要时，Python 3.11+ 提供 `hashlib.file_digest(fileobj, digest)`。它在 C 层管理缓冲并按需释放 GIL，省去手写分块循环且吞吐更高，要求传入二进制可读流（`"rb"` 或 `io.BytesIO`）：

```python
import hashlib
import io
from pathlib import Path
import tempfile

# 1. 分块 update 与单次计算等价，末尾字节变化则摘要不同
data = "记录\n".encode("utf-8")
h = hashlib.sha256()
for start in range(0, len(data), 2):
    h.update(data[start : start + 2])

print("分块一致  :", h.digest() == hashlib.sha256(data).digest())
print("去换行一致:", h.digest() == hashlib.sha256(data.rstrip()).digest())

# 2. hashlib.file_digest 计算大文件与内存流摘要
with tempfile.TemporaryDirectory() as tmp:
    artifact = Path(tmp) / "weights.bin"
    artifact.write_bytes(b"model-layer-weights-" * 10_000)

    with artifact.open("rb") as f:
        file_hex = hashlib.file_digest(f, "sha256").hexdigest()
    print("文件摘要一致:", file_hex == hashlib.sha256(artifact.read_bytes()).hexdigest())

mem_hex = hashlib.file_digest(io.BytesIO(b"hello"), "blake2b").hexdigest()
print("内存流一致  :", mem_hex == hashlib.blake2b(b"hello").hexdigest())
```

输出：

```text
分块一致  : True
去换行一致: False
文件摘要一致: True
内存流一致  : True
```

### 口令安全存储：随机盐与密钥派生（KDF）

保存用户密码不能直接计算 `hashlib.sha256(password.encode()).hexdigest()`：

1. **彩虹表查表**：缺少每用户独立的随机盐（Salt）时，相同明文密码产出相同哈希，数据库泄露后可被预计算表批量反查。
2. **GPU 并行暴力破解**：SHA-256 的设计目标是高吞吐，单张消费级显卡每秒可尝试数十亿次，即使加盐，短密码或常见口令也会被迅速跑穿。

存储用户口令应使用**每用户独立随机盐（至少 16 字节）+ 专门设计的慢速密钥派生函数（KDF）**：

- **`hashlib.scrypt`（标准库零依赖推荐）**：内存硬化（Memory-hard）算法，通过成本参数 `n`、`r`、`p` 和 `maxmem` 同时消耗 CPU 与连续内存带宽，削弱 GPU/ASIC 的并行优势。
- **`hashlib.pbkdf2_hmac`（合规兼容常用）**：通过高轮次迭代（OWASP 建议 `sha256` 至少 `600_000` 次）拖慢暴力尝试。若项目允许第三方依赖，也常选用 `argon2-cffi`（Argon2id）。

将算法名、成本参数、盐值与派生密钥打包为自描述存储串，便于后续升级参数而不破坏旧账户验证：

```python
import base64
import hashlib
import hmac
import secrets


def hash_password(
    password: str,
    *,
    n: int = 2**14,
    r: int = 8,
    p: int = 1,
) -> str:
    """使用 16 字节随机盐与 scrypt 生成自描述口令存储串。"""
    salt = secrets.token_bytes(16)
    derived_key = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        maxmem=32 * 1024 * 1024,
        dklen=32,
    )
    salt_b64 = base64.b64encode(salt).decode("ascii")
    dk_b64 = base64.b64encode(derived_key).decode("ascii")
    return f"scrypt:{n}:{r}:{p}:{salt_b64}:{dk_b64}"


def verify_password(password: str, stored_record: str) -> bool:
    """解析自描述口令记录并以恒定时间比较校验口令。"""
    algo, n_s, r_s, p_s, salt_b64, dk_b64 = stored_record.split(":")
    if algo != "scrypt":
        raise ValueError(f"不支持的算法: {algo!r}")

    salt = base64.b64decode(salt_b64)
    expected_dk = base64.b64decode(dk_b64)
    candidate_dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=int(n_s),
        r=int(r_s),
        p=int(p_s),
        maxmem=32 * 1024 * 1024,
        dklen=len(expected_dk),
    )
    return hmac.compare_digest(candidate_dk, expected_dk)


rec1 = hash_password("Correct-Horse-Battery-Staple!")
rec2 = hash_password("Correct-Horse-Battery-Staple!")
print("两次加盐结果不同:", rec1 != rec2)
print("正确口令校验    :", verify_password("Correct-Horse-Battery-Staple!", rec1))
print("错误口令校验    :", verify_password("Wrong-Password", rec1))

# 对照：PBKDF2-HMAC-SHA256 调用方式
pbkdf2_dk = hashlib.pbkdf2_hmac("sha256", b"my-pass", secrets.token_bytes(16), iterations=600_000)
print("PBKDF2 派生字节数:", len(pbkdf2_dk))
```

输出：

```text
两次加盐结果不同: True
正确口令校验    : True
错误口令校验    : False
PBKDF2 派生字节数: 32
```

## 带密钥的消息认证 { #hmac }

通信双方共享密钥时，可用 HMAC 验证消息完整性与来源真实性。需要注意，消息认证码只防篡改和伪造，不加密消息本身，也不隐藏明文内容。

### `hmac` 与长度扩展攻击防护

校验 Webhook 回调或内部接口请求签名时，不要用简单拼接 `hashlib.sha256(secret + body)`。SHA-256 等基于 Merkle–Damgård 结构的哈希函数存在长度扩展攻击（Length Extension Attack）：攻击者即使不知道 `secret`，也能在已有消息和摘要后追加任意数据并推算出合法的新摘要。

标准做法是使用 RFC 2104 定义的 `hmac` 模块，通过内外两层异或填充密钥消除长度扩展风险：

- 流式增量更新：`mac = hmac.new(secret_key, msg=None, digestmod=hashlib.sha256)`；
- 单次 C 路径计算：`hmac.digest(secret_key, msg, "sha256")`。

### 恒定时间比较与 `hmac.compare_digest()`

比对计算出的期望签名与请求携带的签名时，不要直接使用 `==`。常规 `str` / `bytes` 比较在遇到首个不等字节时就会短路返回，造成微小的时间差；攻击者通过大量采样统计响应时间分布，有可能逐字节推断出正确签名（时序侧信道攻击）。

```mermaid
flowchart LR
    subgraph Unsafe["普通 == 短路比较"]
        U1["第 0 字节不等 -> 立即返回 False"]
        U2["前 15 字节相等、第 16 字节不等 -> 耗时略长"]
        U3["多次统计耗时分布可逐字节推断签名"]
        U1 --> U2 --> U3
    end

    subgraph Safe["hmac.compare_digest(a, b)"]
        S1["对全部字节逐一异或累积，无提前分支退出"]
        S2["错在任意位置的比较耗时基本恒定"]
        S1 --> S2
    end
```

`hmac.compare_digest(a, b)` 要求两参数同为 `bytes`（或同为纯 ASCII `str`），长度相等时会完整扫描所有字节而不提前退出。生产中的 Webhook 验签通常还会将时间戳纳入签名输入并校验时间窗，防止攻击者重放历史合法请求：

```python
import hashlib
import hmac
import time


def sign_webhook_payload(secret: bytes, timestamp: int, raw_body: bytes) -> str:
    """签发带时间戳绑定的 Webhook 签名（格式 v1=<hex>）。"""
    signing_input = f"{timestamp}.".encode("ascii") + raw_body
    digest_hex = hmac.new(secret, signing_input, hashlib.sha256).hexdigest()
    return f"v1={digest_hex}"


def verify_webhook_request(
    secret: bytes,
    timestamp: int,
    raw_body: bytes,
    signature_header: str,
    *,
    now_epoch: int,
    tolerance_seconds: int = 300,
) -> bool:
    """校验时间戳窗口并以恒定时间比较验证签名。"""
    if abs(now_epoch - timestamp) > tolerance_seconds:
        return False
    if not signature_header.isascii():
        return False

    expected = sign_webhook_payload(secret, timestamp, raw_body)
    return hmac.compare_digest(expected, signature_header)


webhook_secret = b"whsec_live_9f8e7d6c5b4a3210"
now_ts = int(time.time())
body = b'{"event":"invoice.paid","amount":2900}'
valid_sig = sign_webhook_payload(webhook_secret, now_ts, body)

print("合法请求:", verify_webhook_request(webhook_secret, now_ts, body, valid_sig, now_epoch=now_ts))
tampered = b'{"event":"invoice.paid","amount":9900}'
print("篡改载荷:", verify_webhook_request(webhook_secret, now_ts, tampered, valid_sig, now_epoch=now_ts))
print("过期重放:", verify_webhook_request(webhook_secret, now_ts - 600, body, valid_sig, now_epoch=now_ts))
```

输出：

```text
合法请求: True
篡改载荷: False
过期重放: False
```

## 可复现随机与密码学安全随机 { #randomsecrets }

模拟实验、抽样和测试需要可固定种子复现的随机序列，应使用独立的 `random.Random(seed)`；而会话令牌、API Key、验证码和密码重置链接必须不可预测，应使用 `secrets`。

### `random`（PRNG）与 `secrets`（CSPRNG）对比

| 对比维度 | `random` 模块（PRNG） | `secrets` 模块（CSPRNG） |
| :--- | :--- | :--- |
| 底层机制 | MT19937 梅森旋转算法（内部状态仅 624 个 32 位整数） | 操作系统密码学熵源（`os.urandom`） |
| 安全性 | 观测足够输出即可推算内部状态，不能用于保密值 | 不可预测，适合身份凭证与密钥材料 |
| 可复现性 | 支持传入 `seed` 精确复现序列 | 不支持设种子 |
| 典型场景 | 数据集划分洗牌、蒙特卡洛仿真、模拟分流 | API Key、Session / CSRF 令牌、验证码、加密盐与 IV |

### `random` 独立实例与抽样方法

需要固定种子复现结果时，不要调用模块级 `random.seed(42)`。模块级函数共享同一个进程全局状态，在工具函数里重置全局种子会连带影响同一进程内的重试抖动（Retry Jitter）或其他并发任务。应创建彼此隔离的 `random.Random(seed)` 实例：

- `rng.choice(seq)`：从非空序列等概率抽取 1 个元素；
- `rng.choices(population, weights=..., k=n)`：有放回抽样，支持权重 `weights` 或累积权重 `cum_weights`；
- `rng.sample(population, k=n)`：无放回抽样，选出的 `k` 个元素互不重复，不修改原序列；
- `rng.shuffle(mutable_seq)`：基于 Fisher–Yates 算法原地打乱列表，返回 `None`。

```python
import random

rng_a = random.Random(2026)
rng_b = random.Random(2026)

items = ["alpha", "beta", "gamma", "delta", "epsilon"]
sample_a = rng_a.sample(items, k=3)
sample_b = rng_b.sample(items, k=3)
print("无放回抽样一致:", sample_a == sample_b, sample_a)

routed = rng_a.choices(["stable_v1", "canary_v2"], weights=[90, 10], k=100)
print("灰度抽样计数  :", routed.count("stable_v1"), routed.count("canary_v2"))

deck = [1, 2, 3, 4, 5]
rng_a.shuffle(deck)
print("原地洗牌结果  :", deck)
```

输出：

```text
无放回抽样一致: True ['alpha', 'gamma', 'delta']
灰度抽样计数  : 90 10
原地洗牌结果  : [4, 1, 2, 3, 5]
```

### `secrets` 安全令牌与无偏采样

生成密钥、会话 ID 或验证码时，使用 `secrets` 的四个常用接口：

- `secrets.token_bytes(nbytes=32)`：返回原始随机字节，适合 AES/HMAC 密钥与口令盐；
- `secrets.token_hex(nbytes=32)`：返回十六进制字符串，注意参数是**字节数**而非字符数（1 字节对应 2 个十六进制字符，例如 `token_hex(16)` 产出 32 字符、128 bit 熵）；
- `secrets.token_urlsafe(nbytes=32)`：返回去除 `=` 填充的 URL 安全 Base64 字符串（每 3 字节编码为 4 字符，`token_urlsafe(24)` 产出 32 字符、192 bit 熵）；
- `secrets.randbelow(n)` 与 `secrets.choice(seq)`：内部采用拒绝采样消除取模偏差，保证等概率分布。

```python
import secrets
import string

# 带固定前缀的 192-bit API Key（便于密钥泄漏扫描识别）
api_key = f"ksm_live_{secrets.token_urlsafe(24)}"
hex_session = secrets.token_hex(16)  # 16 字节 -> 32 个十六进制字符
otp_code = f"{secrets.randbelow(1_000_000):06d}"

# 包含大小写字母、数字和符号的 16 位随机初始密码
alphabet = string.ascii_letters + string.digits + "!@#%^&*"
while True:
    temp_pwd = "".join(secrets.choice(alphabet) for _ in range(16))
    if (
        any(c.islower() for c in temp_pwd)
        and any(c.isupper() for c in temp_pwd)
        and any(c.isdigit() for c in temp_pwd)
        and any(c in "!@#%^&*" for c in temp_pwd)
    ):
        break

print("api_key 长度    :", len(api_key), "前缀:", api_key[:9])
print("hex_session 长度:", len(hex_session))
print("otp_code 合法   :", len(otp_code) == 6 and otp_code.isdigit())
print("temp_pwd 长度   :", len(temp_pwd))
```

输出：

```text
api_key 长度    : 41 前缀: ksm_live_
hex_session 长度: 32
otp_code 合法   : True
temp_pwd 长度   : 16
```

## 标识符与传输编码 { #uuid }

需要区分两次独立事件时，即使载荷相同也应分配不同标识符；需要识别内容是否重复时，应使用内容摘要；标识符本身只负责区分对象，不代表访问权限。

### UUIDv4、UUIDv5 与 Python 3.14 新增 UUIDv7

分布式系统常用 128 位 UUID（RFC 9562）替代中心化自增整数主键，避免分库协调和可枚举的顺序 ID。传统 `uuid.uuid4()` 完全随机，用作关系型数据库聚簇索引主键时会引发频繁的 B+ 树随机页分裂。**Python 3.14** 在标准库 `uuid` 中正式加入了 RFC 9562 定义的 `uuid.uuid7()`（以及 `uuid6()`、`uuid8()`）：

```text
UUIDv7 128-bit 位布局 (RFC 9562):
 0                   1                   2                   3
 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|                           unix_ts_ms                          |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|          unix_ts_ms           |  ver  |       rand_a          |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|var|                        rand_b                             |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|                            rand_b                             |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
* 高 48 bit: Unix 毫秒级时间戳（按创建时间字典序单调递增）
* ver (4 bit): 版本号 0111 (7)    * var (2 bit): 变体位 10
* 其余 74 bit: 单调计数与安全随机位（防同毫秒内并发碰撞）
```

| UUID 版本 | 标准库函数 | 生成方式与有序性 | 适用场景 |
| :--- | :--- | :--- | :--- |
| UUIDv4 | `uuid.uuid4()` | 122 位密码学随机，无序 | 外部公开资源 ID、Trace ID、不依赖有序索引的对象键 |
| UUIDv7（Python 3.14+） | `uuid.uuid7()` | 48 位毫秒时间戳 + 74 位单调/随机位，按时间递增 | PostgreSQL / MySQL 分布式表主键（顺序追加 B+ 树、支持按 ID 做时间范围游标） |
| UUIDv5 | `uuid.uuid5(ns, name)` | 命名空间 UUID + 名称的 SHA-1 确定性散列 | 幂等去重键（相同输入始终算出相同 UUID） |

> `uuid7` 的高 48 位直接编码了毫秒级 Unix 时间戳（可通过 `u.time` 读取）。如果业务不希望外部用户推断记录的精确创建时间，可以采用双标识策略：内部数据库聚簇主键用 `uuid7`，对外公开的 API 标识列使用独立的 `uuid4` 或随机令牌。

```python
import sys
import time
import uuid

u4 = uuid.uuid4()
print("UUIDv4 版本/字节数:", u4.version, len(u4.bytes))

id1 = uuid.uuid5(uuid.NAMESPACE_URL, "https://kosmigen.com/notes/python")
id2 = uuid.uuid5(uuid.NAMESPACE_URL, "https://kosmigen.com/notes/python")
print("UUIDv5 确定性     :", id1 == id2, id1)

if sys.version_info >= (3, 14):
    first_u7 = uuid.uuid7()
    time.sleep(0.002)
    second_u7 = uuid.uuid7()
    print(
        "UUIDv7 单调递增   :",
        first_u7 < second_u7,
        first_u7.bytes < second_u7.bytes,
        str(first_u7) < str(second_u7),
    )
    print("UUIDv7 毫秒差 >= 1:", second_u7.time - first_u7.time >= 1)
```

输出：

```text
UUIDv4 版本/字节数: 4 16
UUIDv5 确定性     : True a826c586-62f0-5b3b-b5ba-b9accd41c9c6
UUIDv7 单调递增   : True True True
UUIDv7 毫秒差 >= 1: True
```

### `base64`（标准与无填充 Base64url）与 Hex

Base64 和十六进制编码用于把二进制字节表示为可安全传输的 ASCII 文本，任何知道编码方式的人都能直接还原，不具备保密性。

- **标准 Base64 vs URL 安全 Base64**：标准字母表包含 `+` 和 `/`，放入 URL 路径或查询串会被误解析为路径分隔符或空格。`base64.urlsafe_b64encode` 将 `+`、`/` 替换为 `-` 和 `_`。
- **无填充 Base64url（JWT / OAuth PKCE 规范）**：Base64 末尾的 `=` 填充符在 URL 查询参数中与键值分隔符冲突，通常在编码时剥离末尾 `=`，解码前按 `(-len(token) % 4)` 自动补回。
- **严格校验**：`base64.b64decode(s, validate=True)` 会拒绝混入非字母表字符的脏输入（默认 `validate=False` 会静默丢弃非法字符）。
- **Hex 编解码**：内置 `bytes.hex()` 与 `bytes.fromhex()`（忽略空白分隔符），体积膨胀为 200%（Base64 约 133%），但全由 `0-9a-f` 构成，便于肉眼核对。

```python
import base64


def b64url_encode_nopad(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode_nopad(token: str) -> bytes:
    padding = "=" * (-len(token) % 4)
    return base64.urlsafe_b64decode(token + padding)


tricky = b"\xfb\xff\xfe\x01"
std_b64 = base64.b64encode(tricky).decode("ascii")
compact = b64url_encode_nopad(tricky)

print("标准 Base64  :", std_b64)
print("无填充 b64url:", compact, "还原:", b64url_decode_nopad(compact) == tricky)

try:
    base64.b64decode("YWJj@GVm", validate=True)
except ValueError as err:
    print("严格校验拒绝 :", err)

print("Hex 编解码   :", tricky.hex(), bytes.fromhex("fb ff fe 01") == tricky)
```

输出：

```text
标准 Base64  : +//+AQ==
无填充 b64url: -__-AQ 还原: True
严格校验拒绝 : Only base64 data is allowed
Hex 编解码   : fbfffe01 True
```

### `urllib.parse` 安全构造 URL 路径与查询串

不要用 f-string 直接将外部变量拼进 URL（例如 `f"https://api.example.com/items/{item_id}?tag={tag}"`）：若 `tag` 包含 `&` 会注入额外查询键，包含 `#` 会把后续参数截断成前端锚点。应使用 `urllib.parse` 区分路径段转义与查询参数编码：

- **单个路径段使用 `quote(val, safe="")`**：`quote` 的默认参数是 `safe="/"`（不转义斜杠），若动态路径段中含 `"a/b"` 或 `"../admin"` 会破坏路径层级；传入 `safe=""` 可将 `/` 严格编码为 `%2F`。
- **查询字典使用 `urlencode(params, doseq=True)`**：自动转义键与值，`doseq=True` 将列表值展开为重复键（如 `tag=stdlib&tag=security`）。
- **解析查询串使用 `urlsplit()` + `parse_qs(qs, keep_blank_values=True)`**（返回 `dict[str, list[str]]`）或保序元组列表 `parse_qsl()`。

```python
from urllib.parse import parse_qs, quote, urlencode, urlsplit, urlunsplit

raw_repo_id = "org/sub project#1"
safe_segment = quote(raw_repo_id, safe="")

query_params = {
    "q": "python & rust=fast",
    "tag": ["stdlib", "security"],
    "empty": "",
}
encoded_query = urlencode(query_params, doseq=True)

full_url = urlunsplit(
    ("https", "api.kosmigen.com", f"/v1/repos/{safe_segment}/issues", encoded_query, "")
)
print("完整 URL:", full_url)

parsed = urlsplit(full_url)
print("还原查询:", parse_qs(parsed.query, keep_blank_values=True))
```

输出：

```text
完整 URL: https://api.kosmigen.com/v1/repos/org%2Fsub%20project%231/issues?q=python+%26+rust%3Dfast&tag=stdlib&tag=security&empty=
还原查询: {'q': ['python & rust=fast'], 'tag': ['stdlib', 'security'], 'empty': ['']}
```

## 习题

??? question "习题 1：基于 `hashlib.file_digest` 实现目录完整性清单（`SHA256SUMS`）生成与校验"

    编写两个函数，用于软件包发布或数据集同步时的完整性核验：

    1. `generate_manifest(root_dir: Path) -> str`：递归扫描 `root_dir` 下所有普通文件（跳过 `SHA256SUMS` 自身），按 POSIX 相对路径排序，使用 `hashlib.file_digest(f, "sha256")` 计算摘要，每行输出 `"<sha256_hex>  <posix_rel_path>"`。
    2. `verify_manifest(root_dir: Path, manifest_text: str) -> list[str]`：逐行核对文件是否在 `root_dir` 内存在且摘要匹配（用 `hmac.compare_digest` 比较），返回所有缺失、越界或摘要不匹配的相对路径列表。

    ??? note "参考解答"

        使用 `rglob("*")` 收集普通文件并转为 `relative_to(root_dir).as_posix()` 排序；校验时先用 `resolve()` 与 `is_relative_to()` 防止清单中的恶意相对路径越出目录，再用 `file_digest` 计算当前摘要并与期望值做恒定时间比对：

        ```python
        import hashlib
        import hmac
        from pathlib import Path
        import tempfile


        def generate_manifest(root_dir: Path) -> str:
            entries: list[tuple[str, str]] = []
            for path in root_dir.rglob("*"):
                if not path.is_file() or path.name == "SHA256SUMS":
                    continue
                rel_posix = path.relative_to(root_dir).as_posix()
                with path.open("rb") as f:
                    hex_digest = hashlib.file_digest(f, "sha256").hexdigest()
                entries.append((rel_posix, hex_digest))

            entries.sort(key=lambda item: item[0])
            return "".join(f"{digest}  {rel}\n" for rel, digest in entries)


        def verify_manifest(root_dir: Path, manifest_text: str) -> list[str]:
            root_resolved = root_dir.resolve()
            corrupted: list[str] = []
            for raw_line in manifest_text.splitlines():
                if not (line := raw_line.strip()):
                    continue
                expected_hex, rel_posix = line.split("  ", maxsplit=1)
                target = (root_resolved / rel_posix).resolve()
                if not target.is_relative_to(root_resolved) or not target.is_file():
                    corrupted.append(rel_posix)
                    continue
                with target.open("rb") as f:
                    actual_hex = hashlib.file_digest(f, "sha256").hexdigest()
                if not hmac.compare_digest(actual_hex, expected_hex):
                    corrupted.append(rel_posix)
            return corrupted


        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp)
            (pkg / "bin").mkdir()
            (pkg / "README.md").write_text("v1.0 release\n", encoding="utf-8")
            (pkg / "bin" / "app.py").write_text("print('ok')\n", encoding="utf-8")

            manifest = generate_manifest(pkg)
            print("篡改前异常文件:", verify_manifest(pkg, manifest))

            (pkg / "bin" / "app.py").write_text("print('changed')\n", encoding="utf-8")
            (pkg / "README.md").unlink()
            print("篡改后异常文件:", verify_manifest(pkg, manifest))
        ```

        输出：

        ```text
        篡改前异常文件: []
        篡改后异常文件: ['README.md', 'bin/app.py']
        ```

??? question "习题 2：结合 `uuid7`、无填充 Base64url 与 HMAC 实现无状态会话令牌"

    实现格式为 `<payload_b64url>.<sig_b64url>` 的自校验令牌：

    1. `issue_session_token(secret, user_id, ttl_ms, *, now_ms=None) -> str`：使用 `uuid.uuid7()`（低于 3.14 回退 `uuid4`）生成令牌 ID `jti`，将 `{"uid": user_id, "jti": str(jti), "exp_ms": issued_ms + ttl_ms}` 编码为无填充 Base64url 作为载荷段，再对载荷段 ASCII 字节计算 `HMAC-SHA256` 并编码为无填充 Base64url 作为签名段。
    2. `verify_session_token(secret, token, *, now_ms) -> dict | None`：先用 `hmac.compare_digest` 验签，通过后再反序列化 JSON 并校验 `now_ms < exp_ms`；任何格式错误、验签失败或过期均返回 `None`。

    ??? note "参考解答"

        认证处理的关键顺序是**先验签、后反序列化**：未通过 `hmac.compare_digest` 校验之前不调用 `json.loads` 解析不可信输入：

        ```python
        import base64
        import hmac
        import json
        import secrets
        import sys
        import time
        import uuid


        def _b64u_enc(raw: bytes) -> str:
            return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


        def _b64u_dec(text: str) -> bytes:
            pad = "=" * (-len(text) % 4)
            return base64.urlsafe_b64decode(text + pad)


        def issue_session_token(
            secret: bytes,
            user_id: str,
            ttl_ms: int,
            *,
            now_ms: int | None = None,
        ) -> str:
            if sys.version_info >= (3, 14):
                jti_obj = uuid.uuid7()
                issued_ms = jti_obj.time if now_ms is None else now_ms
            else:
                jti_obj = uuid.uuid4()
                issued_ms = int(time.time() * 1000) if now_ms is None else now_ms

            claims = {"uid": user_id, "jti": str(jti_obj), "exp_ms": issued_ms + ttl_ms}
            payload_b64 = _b64u_enc(
                json.dumps(claims, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            )
            sig = hmac.digest(secret, payload_b64.encode("ascii"), "sha256")
            return f"{payload_b64}.{_b64u_enc(sig)}"


        def verify_session_token(secret: bytes, token: str, *, now_ms: int) -> dict | None:
            if token.count(".") != 1 or not token.isascii():
                return None
            payload_b64, sig_b64 = token.split(".", maxsplit=1)

            expected_sig = _b64u_enc(hmac.digest(secret, payload_b64.encode("ascii"), "sha256"))
            if not hmac.compare_digest(sig_b64, expected_sig):
                return None

            try:
                claims = json.loads(_b64u_dec(payload_b64).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return None

            if not isinstance(claims, dict) or now_ms >= int(claims.get("exp_ms", 0)):
                return None
            return claims


        key = secrets.token_bytes(32)
        base_ms = 1_795_700_000_000
        tok = issue_session_token(key, "usr_42", ttl_ms=60_000, now_ms=base_ms)

        parsed = verify_session_token(key, tok, now_ms=base_ms + 10_000)
        print("有效期内:", parsed["uid"] if parsed else None)
        print("过期校验:", verify_session_token(key, tok, now_ms=base_ms + 60_000))
        tampered = tok[:-2] + ("AA" if not tok.endswith("AA") else "BB")
        print("篡改校验:", verify_session_token(key, tampered, now_ms=base_ms + 1_000))
        ```

        输出：

        ```text
        有效期内: usr_42
        过期校验: None
        篡改校验: None
        ```

??? question "习题 3：构建带 HMAC 预签名的限时下载链接（Presigned URL）"

    结合 `urllib.parse`、`hmac` 与 `secrets` 实现两个函数：

    1. `create_presigned_url(base_url, object_key, secret, expires_at) -> str`：逐段用 `quote(seg, safe="")` 转义 `object_key`，附加 8 字节十六进制随机数 `nonce`、过期时间戳 `expires`，以及对 `f"GET\n{full_path}\n{expires}\n{nonce}"` 计算的 HMAC-SHA256 签名 `sig`。
    2. `validate_presigned_url(url, secret, *, now_epoch) -> bool`：解析路径与查询参数，校验未过期并使用 `hmac.compare_digest` 核对签名（修改路径或篡改 `expires` 均须失败）。

    ??? note "参考解答"

        将 HTTP 方法、规范路径、`expires` 和 `nonce` 按固定分隔符拼成规范签名串，使路径与过期时间绑定到同一 HMAC 摘要上；任何参数篡改都会导致服务端重算出的摘要不匹配：

        ```python
        import hashlib
        import hmac
        import secrets
        from urllib.parse import parse_qs, quote, urlencode, urlsplit, urlunsplit


        def _compute_url_sig(secret: bytes, path: str, expires: str, nonce: str) -> str:
            canonical = f"GET\n{path}\n{expires}\n{nonce}".encode("utf-8")
            return hmac.new(secret, canonical, hashlib.sha256).hexdigest()


        def create_presigned_url(
            base_url: str,
            object_key: str,
            secret: bytes,
            expires_at: int,
        ) -> str:
            base = urlsplit(base_url)
            escaped_segments = [quote(seg, safe="") for seg in object_key.strip("/").split("/")]
            full_path = base.path.rstrip("/") + "/" + "/".join(escaped_segments)

            expires_str = str(expires_at)
            nonce = secrets.token_hex(8)
            sig = _compute_url_sig(secret, full_path, expires_str, nonce)

            query = urlencode({"expires": expires_str, "nonce": nonce, "sig": sig})
            return urlunsplit((base.scheme, base.netloc, full_path, query, ""))


        def validate_presigned_url(url: str, secret: bytes, *, now_epoch: int) -> bool:
            parts = urlsplit(url)
            qs = parse_qs(parts.query, keep_blank_values=True)
            try:
                expires_str = qs["expires"][0]
                nonce = qs["nonce"][0]
                provided_sig = qs["sig"][0]
                expires_int = int(expires_str)
            except (KeyError, IndexError, ValueError):
                return False

            if now_epoch > expires_int or not provided_sig.isascii():
                return False

            expected_sig = _compute_url_sig(secret, parts.path, expires_str, nonce)
            return hmac.compare_digest(provided_sig, expected_sig)


        storage_secret = secrets.token_bytes(32)
        signed_url = create_presigned_url(
            "https://cdn.kosmigen.com/private",
            "2026/报告 #1 & 附件.pdf",
            storage_secret,
            expires_at=2_000_000_000,
        )

        print("有效链接:", validate_presigned_url(signed_url, storage_secret, now_epoch=1_999_999_900))
        print("过期链接:", validate_presigned_url(signed_url, storage_secret, now_epoch=2_000_000_001))
        tampered = signed_url.replace("expires=2000000000", "expires=2000001000")
        print("篡改过期:", validate_presigned_url(tampered, storage_secret, now_epoch=1_999_999_900))
        ```

        输出：

        ```text
        有效链接: True
        过期链接: False
        篡改过期: False
        ```

## 参考资料

- [Python 官方文档：`hashlib` — 安全哈希与消息摘要](https://docs.python.org/3/library/hashlib.html)
- [Python 官方文档：`hmac` — 基于密钥的消息认证](https://docs.python.org/3/library/hmac.html)
- [Python 官方文档：`secrets` — 生成用于管理秘密的安全随机数](https://docs.python.org/3/library/secrets.html)
- [Python 官方文档：`random` — 生成伪随机数](https://docs.python.org/3/library/random.html)
- [Python 官方文档：`uuid` — RFC 9562 UUID 对象（含 `uuid7`）](https://docs.python.org/3/library/uuid.html)
- [Python 官方文档：`base64` 与 `urllib.parse`](https://docs.python.org/3/library/urllib.parse.html)
