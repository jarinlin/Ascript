# mispeaker

小爱音箱 Pro 的轻量语音提醒服务。调用程序使用独立 `app_id` / `app_key` 和 HMAC-SHA256 签名发送 JSON；管理 API 负责注册程序并控制全局、单应用启播开关。

接口、签名格式、Python 调用样例和错误码见 [API.md](API.md)。不兼容企业微信或 Telegram 原生 webhook payload；需要把选定告警送到音箱的程序按通用 API 文档调用。

## 项目结构

```text
app.py              服务入口
setup_auth.py       首次 Xiaomi 账号认证与音箱选择
setup_admin.py      初始化/迁移管理令牌与应用密钥存储
config.py           环境变量、配置文件与小米密码加解密
auth_store.py       应用凭据、启播策略、防重放、限流和跨进程播报锁
http_api.py         HTTP 路由、HMAC 验证与管理接口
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

`requirements.txt` 固定直接依赖，部署使用 `requirements.lock` 固定运行及传递依赖。依赖升级前应复查漏洞公告。`.env`、`config.json`、`.mi.token`、`auth_store.sqlite3*` 均为私有文件，已由 `.gitignore` 排除，不要分享或提交。
