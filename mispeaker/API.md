# mispeaker API 接口

这份文档面向需要把告警送到小爱音箱的程序。接口只接受本文定义的 JSON 格式；不兼容企业微信或 Telegram 原生 webhook payload。每个调用程序注册独立的 `app_id` / `app_key`。

## 地址与安全边界

服务默认监听 `0.0.0.0:8898`。Linux 后端地址尚未指定，因此下列 `https://mispeaker.example` 仅是文档占位符，部署时替换为实际地址。公网调用必须通过 HTTPS 反向代理并限制来源；不要把服务端口直接公开到互联网。

`/speak` 使用应用级 HMAC-SHA256 签名。管理端点使用 `.env` 中的 `MANAGEMENT_TOKEN` 作为 Bearer 凭据。N30 Pro 的网页面板默认访问同源路径 `/webhook/speak`；后端目前不提供 CORS，也不会在网页里保存管理令牌或应用密钥。要启用面板，N30 Pro 上的同源代理需要把播报请求转发到 mispeaker 的 `/speak` 并使用专用应用密钥在服务端签名；管理页面请求则由同源代理在服务端加上管理 Bearer。Linux 后端地址和这些代理目标需按实际部署设置，本项目没有预填主机地址。

## 管理 API

所有管理接口都需要：

```http
Authorization: Bearer <MANAGEMENT_TOKEN>
Content-Type: application/json
```

### 注册一个调用程序

```http
POST /admin/apps
```

请求：

```json
{"name":"重要告警转发程序"}
```

`name` 是 1–80 个字符。成功返回 `201`：

```json
{
  "ok": true,
  "app": {
    "app_id": "app_<随机标识>",
    "name": "重要告警转发程序",
    "enabled": true,
    "created_at": "2027-01-02T10:00:00+00:00",
    "app_key": "<仅本次返回的随机密钥>"
  }
}
```

请在创建时把 `app_id` 和 `app_key` 安全交给该调用程序。`app_key` 只在注册响应里明文出现一次；服务端用 Fernet 加密后存入 `auth_store.sqlite3`。列表、开关更新和后续响应均不返回密钥。密钥遗失时，为调用程序另注册一个应用并禁用旧应用。

### 查看已注册程序

```http
GET /admin/apps
```

返回 `app_id`、名称、启用状态和创建时间，不返回任何 `app_key`。

### 设置单应用开关

```http
PATCH /admin/apps/{app_id}
```

请求：

```json
{"enabled":false}
```

`enabled` 必须是 JSON 布尔值。关闭后该应用的签名请求不会触发播报；重新打开即可恢复。

### 设置全局开关

```http
GET /admin/settings
PUT /admin/settings
```

`GET` 返回当前状态；`PUT` 请求示例：

```json
{"speech_enabled":false}
```

全局开关关闭时，任何应用都不能触发播报。新存储初始化时默认开启。全局和单应用状态均持久保存。

## 发送播报

```http
POST /speak
Content-Type: application/json
X-App-Id: <app_id>
X-Timestamp: <Unix 秒时间戳>
X-Nonce: <每次请求随机 nonce>
X-Signature: <64 位小写十六进制 HMAC-SHA256>
```

正文必须是 UTF-8 JSON 对象，`text` 为非空字符串，最多 1000 个 Unicode 字符：

```json
{"text":"主服务不可用，已切换到备用线路。"}
```

### 签名计算

签名输入为**原始 HTTP 正文字节**，不对 JSON 解析、重排或重新序列化。将以下各段用单个 LF（`\n`）连接，正文后不再追加换行：

```text
POST
/speak
<TIMESTAMP 原始十进制文本>
<NONCE 原文>
<原始 HTTP 正文字节>
```

计算：`HMAC-SHA256(key=app_key 的 UTF-8 字节, message=上面的字节串)`，把结果编码为 64 位小写十六进制，放进 `X-Signature`。方法和签名路径固定为大写 `POST` 与 `/speak`；前面同源代理可以用 `/webhook/speak`，但必须原样保留正文和四个 `X-*` 请求头，再把请求转发至后端 `/speak`。

`X-Timestamp` 必须是规范十进制 Unix 秒，服务器接受当前时间前后 300 秒内的请求。`X-Nonce` 每次请求都必须不同，长度 16–128，只能含 ASCII 字母、数字、`_`、`-`。每个有效 nonce 都会持久化记录并拒绝重放；已签名的无效正文也会消耗 nonce，因此修正正文后需换一个 nonce 和签名。

### Python 调用示例

```python
import hashlib
import hmac
import json
import secrets
import time
import urllib.request

BASE_URL = "https://<你的实际后端地址>"  # 不要把占位符原样使用
APP_ID = "<注册时返回的 app_id>"
APP_KEY = "<注册时返回的 app_key>"  # 从安全的密钥存储读取，不写进源码

body = json.dumps(
    {"text": "主服务不可用，已切换到备用线路。"},
    ensure_ascii=False,
    separators=(",", ":"),
).encode("utf-8")
timestamp = str(int(time.time()))
nonce = secrets.token_urlsafe(18)
message = (
    b"POST\n/speak\n"
    + timestamp.encode("ascii") + b"\n"
    + nonce.encode("ascii") + b"\n"
    + body
)
signature = hmac.new(APP_KEY.encode("ascii"), message, hashlib.sha256).hexdigest()
request = urllib.request.Request(
    BASE_URL + "/speak",
    data=body,
    method="POST",
    headers={
        "Content-Type": "application/json",
        "X-App-Id": APP_ID,
        "X-Timestamp": timestamp,
        "X-Nonce": nonce,
        "X-Signature": signature,
    },
)
with urllib.request.urlopen(request, timeout=45) as response:
    print(response.status, response.read().decode("utf-8"))
```

不要在 URL、日志、告警文本或源码仓库中放入 `app_key`。每个调用程序使用独立凭据；不要让多个程序共享同一 `app_id` / `app_key`。

## 常见响应

所有 JSON 响应都带 `ok`。主要错误：

| HTTP | `error` | 含义 |
|---|---|---|
| 400 | `invalid_json` / `text_is_required` / `text_must_be_a_string` | JSON 或正文不符合格式 |
| 401 | `unauthorized` | 应用不存在，或认证头/签名无效 |
| 401 | `invalid_timestamp` | 时间戳超出 ±300 秒 |
| 403 | `app_disabled` | 此应用的播报开关关闭 |
| 403 | `speech_disabled` | 全局启播开关关闭 |
| 409 | `replay_detected` | nonce 已使用 |
| 413 | `body_too_large` / `text_too_long` | 请求体或文本超限 |
| 429 | `rate_limited` | 此应用超过每分钟 10 次；附带 `Retry-After` 秒数 |
| 503 | `speech_busy` / `server_busy` | 音箱正在处理另一条播报，或连接数已满 |
| 502 | `speech_failed` | 已通过 API 校验，但小米云/TTS 调用失败 |

服务最多同时处理 16 个连接，阻塞请求体读取空闲超时为 5 秒。有效请求的 nonce、防重放记录、每应用限流窗口、全局开关和应用开关保存在 SQLite；单音箱播报锁以短租约方式跨进程协调。播报不会排队。

## 初始化管理凭据

首次完成小米账号设置后，`.env` 应包含 `MANAGEMENT_TOKEN`、`APP_STORE_KEY` 和 `MI_KEY`。新安装运行 `setup_auth.py` 会生成管理令牌；现有安装可单独运行 `setup_admin.py`，它会把旧 `API_TOKEN` 迁移为管理令牌（如存在），或在缺少时生成管理令牌，并初始化应用密钥加密存储。新生成的管理令牌只在生成时显示一次。

`.env`、`config.json`、`.mi.token` 和 `auth_store.sqlite3*` 都是私有文件，不要提交或发送。丢失 `APP_STORE_KEY` 后，数据库内的应用密钥无法解密；应先停服并做好受保护备份，再进行密钥恢复/迁移。
初始化脚本会校验 `APP_STORE_KEY` 是否能解密现存应用记录。若数据库已存在但密钥缺失或不匹配，脚本会停止，而不是生成新密钥覆盖配置；请恢复原密钥后再继续。
