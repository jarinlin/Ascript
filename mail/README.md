# 邮箱页

本地或 Linux 服务器上的 QQ 邮箱页面。

```bash
python app.py
```

浏览器打开 http://127.0.0.1:8899

- 顶部筛选：重要 / 验证码 / 未读 / 全部
- 搜索：⌘K 或 / 聚焦
- 快捷键：J/K 上下，Enter 打开
- 验证码邮件自动提取并提供复制按钮
- 设置页可配置验证码播报的 API 地址、`app_id`、`app_key`
- 手机宽度自动单栏

授权码加密保存：Windows 用现有 `auth.bin`；Linux 运行 `python3 setup_auth.py`，生成加密的 `auth.bin` 和本机密钥 `auth.key`。详见 [DEPLOY.md](DEPLOY.md)。
