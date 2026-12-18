# 万象城影院预售监控（猫眼数据源）

监控万象影城（桂林万象城IMAX激光店，猫眼影院 id `27885`）的预售排片：《沙丘3》一开预售就发邮件到你的 QQ 邮箱。

只依赖 Python 标准库（3.7+）。

## 本地运行

```powershell
# 看当前排片 / 建立基线
python mixc_presale_monitor.py --cinema-id 27885 --movie 沙丘 --once

# 常驻监控（每 5 分钟）
python mixc_presale_monitor.py --cinema-id 27885 --movie 沙丘 --interval 300
```

邮件配置放在 `mixc_config.json`（参考 `mixc_config.example.json`），QQ 邮箱需使用授权码而非登录密码。

## GitHub Actions 部署

`.github/workflows/mixc-monitor.yml` 每 5 分钟运行一次，已看过的场次用 Actions cache 保存。

1. 在 GitHub 建一个仓库并推上去
2. 仓库 Settings → Secrets and variables → Actions，添加：
   - `MAIL_USER`：`1687883102@qq.com`
   - `MAIL_PASS`：QQ 邮箱授权码
3. 在 Actions 页面启用工作流，可手动 Run workflow 测试一次
