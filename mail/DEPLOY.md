# 邮箱页部署说明

本程序是零依赖的 Python 3 服务：IMAP 收取 QQ 邮箱，浏览器打开页面收发邮件。识别到验证码后，可按 mispeaker 接口把播报推到 webhook。

## 授权码加密保存

授权码不明文写在 `config.json` 里。

| 环境 | 保存方式 |
|---|---|
| Windows 本机 | `auth.bin`，Windows DPAPI 加密，仅当前用户可解密 |
| Linux 服务器 | `auth.bin` + `auth.key`，用本机密钥加密 |

Windows 上现有的 `auth.bin` 可以继续用，不要拿到 Linux 上。Linux 必须在服务器上重新执行：

```bash
python3 setup_auth.py
```

按提示粘贴 QQ 邮箱 IMAP 授权码。脚本会生成：

- `auth.key`：本机密钥
- `auth.bin`：加密后的授权码

这两个文件权限都是 `600`。缺任何一个都无法解密。备份时要一起备份，且不要发给别人。

如果旧配置里还有明文 `auth_code`，Linux 启动时会自动改成加密保存，并从 `config.json` 删除该字段。

`config.json` 仍可能包含 webhook 密钥，权限保持 `600`，不要提交到公开仓库。

## 服务器准备

1. 安装 Python 3.9 或更高版本。
2. 把项目目录放到例如 `/opt/mail`。需要这些文件：
   - `app.py`
   - `auth_store.py`
   - `setup_auth.py`
   - `index.html`
   - `src/assets/mail.css`
   - `src/assets/mail.js`
   - `config.json`
3. 不要上传 Windows 上的 `auth.bin`。
4. 确认服务器能访问 `imap.qq.com:993` 和 `smtp.qq.com:465`。

```bash
cd /opt/mail
cp config.example.json config.json
chmod 600 config.json
python3 setup_auth.py
chmod 600 auth.bin auth.key
```

然后编辑 `config.json`，至少改好 `email`、`host`、`token`。示例：

```json
{
  "email": "你的QQ邮箱",
  "host": "0.0.0.0",
  "port": 8899,
  "token": "一串足够长的访问令牌",
  "page_size": 40,
  "webhook_url": "",
  "webhook_app_id": "",
  "webhook_app_key": ""
}
```

公网或局域网访问时：

- `host` 设为 `0.0.0.0`
- `token` 必须设置。打开页面时使用 `http://服务器地址:8899/?token=你的令牌`

未设置 `token` 时，任何能访问该端口的人都可以读信、发信。

## 启动

前台运行：

```bash
cd /opt/mail
python3 app.py
```

看到 `授权码:已加载` 后再打开页面。

systemd 示例 `/etc/systemd/system/mail-viewer.service`：

```ini
[Unit]
Description=QQ mail viewer
After=network.target

[Service]
Type=simple
WorkingDirectory=/opt/mail
ExecStart=/usr/bin/python3 /opt/mail/app.py
Restart=always
RestartSec=3
User=www-data

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now mail-viewer
sudo systemctl status mail-viewer
```

运行用户需要对 `/opt/mail` 有读写权限，因为程序会写 `config.json`、`state.json`，Linux 上还会读写 `auth.bin` 和 `auth.key`。

## 验证码播报

页面左侧或手机顶部打开 **设置**，填写：

- API 地址：mispeaker 服务根地址，或完整的 `/speak` 地址
- `app_id`
- `app_key`

保存后可点 **测试播报**。之后只要新邮件识别出验证码，后端会推送：

```text
收到一个验证码为：xxxxxx，再次复述收到验证码：xxxxxx
```

签名方式与 mispeaker 文档一致：`POST /speak`，请求头带 `X-App-Id`、`X-Timestamp`、`X-Nonce`、`X-Signature`。这三项也可以事先写进 `config.json` 的 `webhook_url`、`webhook_app_id`、`webhook_app_key`。

程序启动后的第一轮拉信只记录已有邮件，不会把历史验证码全部播报一遍。之后新到且未读、并识别出验证码的邮件才会推送。

## 更新与排查

- 改 `index.html` 或 `src/assets` 后刷新页面即可。
- 改 `app.py` 或 `auth_store.py` 后需要重启服务。
- 日志出现 `授权码:未加载`：重新运行 `setup_auth.py`，并确认 `auth.bin`、`auth.key` 都在，且运行用户能读取。
- 页面提示需要访问令牌：URL 加上 `?token=`。
- 验证码没有播报：检查设置是否保存、mispeaker 是否返回 202、该应用是否超过每分钟 10 次。
