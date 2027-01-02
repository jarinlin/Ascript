# 项目进度

## 2027-01-02

### 已完成
- 本地邮箱页可运行：`python app.py` → http://127.0.0.1:8899
- 前端已拆分：`index.html` + `src/assets/mail.css` + `src/assets/mail.js`
- 快捷键与手机端列表/正文切换已可用
- 分页、全库搜索、已发送、归档、链接、抄送和附件发信
- 验证码识别后可推送到 mispeaker，设置页可配置 API 地址、`app_id`、`app_key`

### 本次：Linux 授权码加密保存
- Linux 不再把授权码明文写入 `config.json`
- `python3 setup_auth.py` 会生成加密的 `auth.bin` 和本机密钥 `auth.key`
- 若旧配置里还有明文 `auth_code`，Linux 启动时会自动改成加密保存并删除该字段
- Windows 继续使用现有 DPAPI `auth.bin`
- 部署说明已改到 `DEPLOY.md`

### 验收
- Linux 加密格式本地加解密通过，密文中不含明文授权码
- Windows 仍能加载现有授权码
- 现有 `auth.bin` 未被改写

### 放到服务器前
- 按 `DEPLOY.md` 在 Linux 上重新运行 `setup_auth.py`
- 同时保留 `auth.bin` 和 `auth.key`
- 公网访问前设置 `host` 和 `token`

### 未做
- HTML 原文渲染、草稿箱、开机自启
- 未部署到服务器
