# 美股市场情绪仪表盘

## 运行方式

```bash
python market_sentiment_dashboard.py
```

启动后浏览器打开 http://127.0.0.1:8050

## 更新 AAII 散户情绪数据

AAII 官网有 Cloudflare 反爬保护，脚本无法自动下载，需要手动操作：

1. 用浏览器打开：https://www.aaii.com/files/surveys/sentiment.xls
2. 浏览器会自动下载一个 `sentiment.xls` 文件
3. 把下载的文件重命名为 `aaii_sentiment.xls`
4. 放到脚本所在目录（和 `market_sentiment_dashboard.py` 同一个文件夹）
5. 重新运行脚本即可

> 如果下载时遇到 403 或验证页面，开 VPN 再试。

脚本启动时会打印 `✓ 本地文件 aaii_sentiment.xls: xxx 条` 表示读取成功。如果本地文件不存在或读取失败，会自动 fallback 到 FRED 的密歇根消费者信心指数作为备用（精度不如 AAII）。

AAII 每周四发布新数据，建议每月更新一次文件即可。

## 其他数据源

| 指标 | 来源 | 更新频率 | 自动获取 |
|------|------|---------|---------|
| S&P 500 | FRED (SP500 + NASDAQCOM) | 日 | ✅ |
| VIX | FRED (VIXCLS) | 日 | ✅ |
| VIX 期限结构 | FRED (VIXCLS / VXVCLS) | 日 | ✅ |
| AAII 散户情绪 | AAII 官网 xls | 周 | ❌ 需手动 |
| NAAIM 机构敞口 | NAAIM 官网表格 | 周 | ✅ |
| Margin Debt | FRED (BOGZ1FL663067003Q) | 季 | ✅ |
| CFTC 杠杆基金 | CFTC 官网 zip | 周 | ✅ |
| CNN Fear & Greed | CNN API | 日 | ✅ |
