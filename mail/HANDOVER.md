# 邮箱页交接
- 位置: C:\Users\LINTIAN\Desktop\mail\ (index.html + app.py + setup_auth.py + auth.bin)
- 运行: python app.py -> http://127.0.0.1:8899
- QQ IMAP 只读, 长连接 5s NOOP 轮询, 授权码 DPAPI 加密 auth.bin (勿动)
- 前端 Apple Mail/Liquid Glass v3 定版, 无感刷新保留滚动, 搜索含中文 IME
- 功能: 星标/已读/归档/删除/回复/转发/写邮件/垃圾邮件/来源筛选/验证码提取
- 改 index.html 刷新生效; 改 app.py 需重启
- 删无用文件 a-card/b-dark/c-editorial/README
