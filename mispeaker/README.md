# mispeaker

小爱音箱 Pro 的轻量语音提醒服务。调用程序使用独立 `app_id` / `app_key` 和 HMAC-SHA256 签名发送 JSON；管理 API 负责注册程序并控制全局、单应用启播开关。

接口、签名格式、Python 调用样例和错误码见 [API.md](API.md)。不兼容企业微信或 Telegram 原生 webhook payload；需要把选定告警送到音箱的程序按通用 API 文档调用。

## 项目结构

```text
app.py              服务入口
setup_auth.py       首次 Xiaomi 账号认证与音箱选择
setup_admin.py      初始化/迁移管理令牌与应用密钥存储
config.py           环境变量、配置文件与小米密码加解密
auth_store.py       应用凭据、启播策略、防重放与限流状态
http_api.py         HTTP 路由、HMAC 验证与管理接口
speech_queue.py     有界内存 FIFO 与单消费者串行播报
speaker.py          小米云登录与 TTS
devices.py          Pro 设备筛选
API.md              接口文档
requirements.txt    直接依赖的精确版本
requirements.lock   运行依赖和传递依赖的完整版本锁
tests/              单元测试
```

## 安装和初始化

需要 Python 3.10 或更高版本。在项目目录创建虚拟环境并安装锁定依赖：

```bash
python -m venv .venv
```

Windows PowerShell：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe setup_auth.py
```

Linux：

```bash
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python setup_auth.py
```

首次运行 `setup_auth.py` 会隐藏输入小米密码、登录小米云并选择名称含 `Pro` 的设备；它加密保存小米密码，并生成管理令牌和应用密钥加密密钥。新生成的管理令牌只在创建时显示一次。

现有安装无需重新登录小米云，只运行一次：

```bash
python setup_admin.py
```

此命令初始化 `MANAGEMENT_TOKEN` 与 `APP_STORE_KEY`。如果 `.env` 里已有旧 `API_TOKEN`，会将它迁移为管理令牌并从 `.env` 删除旧变量；新创建的令牌只显示一次。`auth_store.sqlite3` 保存加密后的应用密钥和持久化开关、nonce、限流状态。
初始化脚本会校验现存应用记录能否由 `APP_STORE_KEY` 解密；数据库存在但密钥缺失或不匹配时会停止，避免锁住已注册应用。

## 启动与测试

```bash
python app.py
python -m unittest discover -s tests -v
```

服务默认监听 `0.0.0.0:8898`。对外提供 API 前，应按实际环境设置 HTTPS 反向代理、网络访问限制和读取/连接/速率保护。Linux 后端主机地址尚未配置；本项目不假设其 IP 或域名。

## 串行播报队列

`POST /speak` 在入队前同步完成签名、时间窗、nonce、防重放、文本、全局/单应用开关和每应用每分钟限流校验；通过后立即返回 `202` 和 `queue_id`、`queue_position`、`queue_size`。单个后台消费者按 FIFO 串行调用 TTS。`queue_size` 只计算等待中的任务，不包含正在播报的任务；`queue_position` 会把正在播报的任务计入前序位置。完整字段、签名及错误码见 [API.md](API.md)。

默认最多等待 50 条，队列满时返回 `503 queue_full`。可在现有 `config.json` 中设置下列可选值（不要用此片段覆盖已有配置）：

```json
{
  "max_queue_size": 50,
  "speech_retry_delay_seconds": 2.0,
  "speech_gap_base_seconds": 1.5,
  "speech_gap_per_char_seconds": 0.22,
  "speech_gap_min_seconds": 2.0,
  "speech_gap_max_seconds": 15.0
}
```

TTS 失败后最多重试一次，默认等 2 秒；成功后按 `clamp(1.5 + 字符数 × 0.22, 2.0, 15.0)` 秒等待，避免立即发送下一条导致上一条被截断。消费者执行每条任务及重试前都会复查全局和单应用开关。队列仅保存在内存，进程重启会丢弃尚未播报的任务。收到 `SIGINT` 或 `SIGTERM` 时，服务最多排空队列 10 秒，超时则清空尚在等待的任务并退出。

## 播报日志

成功入队的播报会记录到 `auth_store.sqlite3` 的 `speech_logs` 表，现有数据库启动时自动建表。初始状态为 `queued`，结束后更新为 `spoken`、`skipped` 或 `failed`，跳过和失败会记录简短原因。只保留最新 1000 条；服务重启时，遗留的 `queued` 记录会标记为 `skipped`。日志写入失败不影响正常播报。可在 `mispeaker.html` 的「播报日志」中查看，或调用 `GET /admin/logs`。功能启用前的播报没有历史记录。

管理端 `GET /admin/settings` 额外返回只读 `queue_size` 和 `speaking`，用于展示等待数量和当前播报状态。

`requirements.txt` 固定直接依赖，部署使用 `requirements.lock` 固定运行及传递依赖。依赖升级前应复查漏洞公告。`.env`、`config.json`、`.mi.token`、`auth_store.sqlite3*` 均为私有文件，已由 `.gitignore` 排除，不要分享或提交。
