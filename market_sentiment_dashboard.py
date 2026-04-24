"""
美股市场情绪 & 杠杆指标 vs S&P 500 交互式仪表盘
================================================
数据源: FRED / CFTC / CNN / NAAIM / AAII 网页
输出: dashboard.html
"""

import datetime as dt
import io
import time
import traceback
import warnings
import zipfile

import numpy as np
import pandas as pd
import requests
from bs4 import BeautifulSoup
import plotly.graph_objects as go
from plotly.subplots import make_subplots

warnings.filterwarnings("ignore")

END_DATE = dt.date.today()
START_DATE = dt.date(1990, 1, 1)  # 尽可能拉长历史

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/125.0.0.0 Safari/537.36",
}

FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv"


# ── 工具 ─────────────────────────────────────────────────

def fred(series_id):
    """从 FRED 拉 CSV，返回 DatetimeIndex + 'Value' 列"""
    url = f"{FRED_CSV}?id={series_id}&cosd={START_DATE}&coed={END_DATE}"
    r = requests.get(url, timeout=30)
    r.raise_for_status()
    df = pd.read_csv(io.StringIO(r.text))
    df.columns = ["Date", "Value"]
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    df["Value"] = pd.to_numeric(
        df["Value"].astype(str).str.strip().replace(".", np.nan),
        errors="coerce",
    )
    return df.dropna().set_index("Date").sort_index()


# ══════════════════════════════════════════════════════════
#  1. S&P 500  (FRED: SP500)
# ══════════════════════════════════════════════════════════
def fetch_sp500():
    print("[1/9] S&P 500 ...")
    # FRED SP500 日频从 2016 开始，SPASTT01USM661N 月频从 1957 开始
    # 两者拼接：2016 之前用月频真实数据，之后用日频
    try:
        sp_daily = fred("SP500")
        sp_daily.columns = ["SP500"]
    except Exception:
        sp_daily = pd.DataFrame()

    try:
        sp_monthly = fred("SPASTT01USM661N")
        sp_monthly.columns = ["SP500"]
    except Exception:
        sp_monthly = pd.DataFrame()

    if not sp_daily.empty and not sp_monthly.empty:
        early = sp_monthly.loc[sp_monthly.index < sp_daily.index.min()]
        combined = pd.concat([early, sp_daily]).sort_index()
        print(f"   → 日频(2016起 {len(sp_daily)}条) + 月频补齐(1990起 {len(early)}条) = {len(combined)}条")
        return combined

    if not sp_daily.empty:
        return sp_daily
    if not sp_monthly.empty:
        print("   → 仅月频数据可用")
        return sp_monthly

    print("   ⚠ 失败")
    return pd.DataFrame()


def fetch_nasdaq():
    print("[2/9] NASDAQ 综合指数 (FRED) ...")
    try:
        df = fred("NASDAQCOM")
        df.columns = ["NASDAQ"]
        return df
    except Exception as e:
        print(f"   ⚠ 失败: {e}")
        return pd.DataFrame()


# ══════════════════════════════════════════════════════════
#  2. VIX  (FRED: VIXCLS)
# ══════════════════════════════════════════════════════════
def fetch_vix():
    print("[2/8] VIX (FRED) ...")
    try:
        df = fred("VIXCLS")
        df.columns = ["VIX"]
        return df
    except Exception as e:
        print(f"   ⚠ 失败: {e}")
        return pd.DataFrame()


# ══════════════════════════════════════════════════════════
#  3. Put/Call Ratio 代理: VIX 期限结构 (VIXCLS / VIXMID 或 VIX9D)
#     FRED 没有直接的 PCR，用 VIX 短期/长期比值反映恐惧
# ══════════════════════════════════════════════════════════
def fetch_pcr_proxy():
    print("[3/8] VIX 期限结构 (FRED: VIXCLS vs VIX3M 代理 PCR) ...")
    try:
        vix_short = fred("VIXCLS")
        # VIX3M 在 FRED 上是 VXVCLS (3-month VIX)
        # 如果拿不到就用 TEDRATE 或跳过
        try:
            vix_long = fred("VXVCLS")
        except Exception:
            print("   → VXVCLS 不可用，尝试 VXDCLS ...")
            vix_long = fred("VXDCLS")
        merged = vix_short.join(vix_long, lsuffix="_short", rsuffix="_long").dropna()
        merged["PCR_Proxy"] = merged.iloc[:, 0] / merged.iloc[:, 1]
        return merged[["PCR_Proxy"]]
    except Exception as e:
        print(f"   ⚠ 失败: {e}")
        return pd.DataFrame()


# ══════════════════════════════════════════════════════════
#  4. AAII 散户情绪 (网页爬取)
# ══════════════════════════════════════════════════════════
def fetch_aaii():
    """散户情绪: 本地文件 > AAII官网 > FRED UMCSENT"""
    print("[4/8] AAII 散户情绪 ...")

    # 方法1: 读取本地手动下载的文件
    import os
    for local in ["aaii_sentiment.xls", "aaii_sentiment.xlsx", "sentiment.xls", "sentiment.xlsx"]:
        if os.path.exists(local):
            try:
                eng = "xlrd" if local.endswith(".xls") else "openpyxl"
                df = pd.read_excel(local, header=None, skiprows=4, engine=eng)
                df["Date"] = pd.to_datetime(df.iloc[:, 0], errors="coerce")
                df = df.dropna(subset=["Date"])
                bull = pd.to_numeric(df.iloc[:, 1], errors="coerce")
                bear = pd.to_numeric(df.iloc[:, 3], errors="coerce")
                if bull.median() < 1:
                    bull *= 100; bear *= 100
                df["AAII_Spread"] = bull - bear
                df = df.set_index("Date")[["AAII_Spread"]].dropna().sort_index()
                mask = (df.index >= pd.Timestamp(START_DATE)) & (df.index <= pd.Timestamp(END_DATE))
                df = df.loc[mask]
                if not df.empty:
                    print(f"   ✓ 本地文件 {local}: {len(df)} 条")
                    return df
            except Exception as e:
                print(f"   → 本地 {local} 解析失败: {e}")

    # 方法2: AAII 官网直接下载
    for url, eng in [
        ("https://www.aaii.com/files/surveys/sentiment.xls", "xlrd"),
        ("https://www.aaii.com/files/surveys/sentiment.xlsx", "openpyxl"),
    ]:
        try:
            r = requests.get(url, headers=HEADERS, timeout=20)
            if r.status_code != 200 or len(r.content) < 5000:
                continue
            if b"<!DOCTYPE" in r.content[:100]:
                continue  # Cloudflare 拦截
            df = pd.read_excel(io.BytesIO(r.content), header=None, skiprows=4, engine=eng)
            df["Date"] = pd.to_datetime(df.iloc[:, 0], errors="coerce")
            df = df.dropna(subset=["Date"])
            bull = pd.to_numeric(df.iloc[:, 1], errors="coerce")
            bear = pd.to_numeric(df.iloc[:, 3], errors="coerce")
            if bull.median() < 1:
                bull *= 100; bear *= 100
            df["AAII_Spread"] = bull - bear
            df = df.set_index("Date")[["AAII_Spread"]].dropna().sort_index()
            mask = (df.index >= pd.Timestamp(START_DATE)) & (df.index <= pd.Timestamp(END_DATE))
            df = df.loc[mask]
            if not df.empty:
                print(f"   ✓ AAII 官网: {len(df)} 条")
                return df
        except Exception as e:
            print(f"   → {url.split('/')[-1]} 失败: {e}")

    # 方法3: FRED UMCSENT
    print("   → AAII 被 Cloudflare 拦截")
    print("   → 提示: 用浏览器打开 https://www.aaii.com/files/surveys/sentiment.xls")
    print("   →       下载后放到当前目录，命名为 aaii_sentiment.xls，重新运行即可")
    print("   → 使用 FRED 密歇根消费者信心指数 (UMCSENT) 作为备用")
    try:
        df = fred("UMCSENT")
        df.columns = ["AAII_Spread"]
        return df
    except Exception as e:
        print(f"   ⚠ 全部失败: {e}")
        return pd.DataFrame()



# ══════════════════════════════════════════════════════════
#  5. NAAIM Exposure Index (网页爬取)
# ══════════════════════════════════════════════════════════
def fetch_naaim():
    print("[5/8] NAAIM Exposure Index ...")
    try:
        url = "https://www.naaim.org/programs/naaim-exposure-index/"
        r = requests.get(url, headers=HEADERS, timeout=30)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "lxml")
        tables = soup.find_all("table")
        for table in tables:
            try:
                df = pd.read_html(io.StringIO(str(table)))[0]
                df.columns = df.columns.astype(str).str.strip()
                df["Date"] = pd.to_datetime(df.iloc[:, 0], errors="coerce")
                df = df.dropna(subset=["Date"])
                if df.empty:
                    continue
                # 找 mean 列
                mean_c = [c for c in df.columns if "mean" in c.lower() or "average" in c.lower()]
                if mean_c:
                    df["NAAIM"] = pd.to_numeric(df[mean_c[0]], errors="coerce")
                else:
                    for i in range(1, min(6, len(df.columns))):
                        v = pd.to_numeric(df.iloc[:, i], errors="coerce")
                        if 10 < v.median() < 200:
                            df["NAAIM"] = v
                            break
                if "NAAIM" not in df.columns:
                    continue
                df = df.set_index("Date")[["NAAIM"]].dropna().sort_index()
                mask = (df.index >= pd.Timestamp(START_DATE)) & (df.index <= pd.Timestamp(END_DATE))
                df = df.loc[mask]
                if not df.empty:
                    return df
            except Exception:
                continue
        print("   ⚠ NAAIM 解析失败")
        return pd.DataFrame()
    except Exception as e:
        print(f"   ⚠ 失败: {e}")
        return pd.DataFrame()


# ══════════════════════════════════════════════════════════
#  6. Margin Debt (FRED 季度: BOGZ1FL663067003Q)
# ══════════════════════════════════════════════════════════
def fetch_margin_debt():
    print("[6/8] Margin Debt (FRED) ...")
    try:
        df = fred("BOGZ1FL663067003Q")
        df.columns = ["MarginDebt"]
        return df
    except Exception as e:
        print(f"   ⚠ 失败: {e}")
        return pd.DataFrame()


# ══════════════════════════════════════════════════════════
#  7. CFTC Leveraged Funds 净持仓 (CFTC zip)
# ══════════════════════════════════════════════════════════
def fetch_cftc():
    print("[7/8] CFTC Leveraged Funds ...")
    try:
        frames = []
        for yr in range(END_DATE.year, 2005, -1):  # 从当前年往回拉到2006
            url = f"https://www.cftc.gov/files/dea/history/fut_fin_txt_{yr}.zip"
            print(f"   → 下载 {yr} ...")
            try:
                r = requests.get(url, headers=HEADERS, timeout=120)
                r.raise_for_status()
                with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                    for fn in z.namelist():
                        with z.open(fn) as f:
                            raw = pd.read_csv(f, low_memory=False)
                            frames.append(raw)
                            print(f"     {fn}: {len(raw)} 行")
            except Exception as ex:
                print(f"     {yr} 失败: {ex}")

        if not frames:
            raise ValueError("无法下载")

        df = pd.concat(frames, ignore_index=True)
        df.columns = df.columns.str.strip()

        # 筛选 S&P 500
        nc = [c for c in df.columns if "market" in c.lower() and "name" in c.lower()]
        if not nc:
            nc = [c for c in df.columns if "name" in c.lower()]
        if nc:
            mask = df[nc[0]].str.contains("S&P 500|E-MINI|SP 500", case=False, na=False)
            df = df[mask]
        if df.empty:
            raise ValueError("未找到 S&P 500 合约")

        # 日期
        dc = [c for c in df.columns if "report" in c.lower() and "date" in c.lower()]
        if not dc:
            dc = [c for c in df.columns if "date" in c.lower()]
        df["Date"] = pd.to_datetime(df[dc[0]], errors="coerce")

        # Leveraged Funds
        ll = [c for c in df.columns if "lev" in c.lower() and "long" in c.lower() and "spread" not in c.lower()]
        ls = [c for c in df.columns if "lev" in c.lower() and "short" in c.lower() and "spread" not in c.lower()]
        if not ll or not ls:
            raise ValueError("未找到 Leveraged Funds 列")

        df["LevNet"] = pd.to_numeric(df[ll[0]], errors="coerce") - pd.to_numeric(df[ls[0]], errors="coerce")
        df = df.dropna(subset=["Date", "LevNet"])
        df = df.groupby("Date")["LevNet"].sum().to_frame().sort_index()
        mask = (df.index >= pd.Timestamp(START_DATE)) & (df.index <= pd.Timestamp(END_DATE))
        return df.loc[mask]
    except Exception as e:
        print(f"   ⚠ 失败: {e}")
        traceback.print_exc()
        return pd.DataFrame()


# ══════════════════════════════════════════════════════════
#  8. CNN Fear & Greed (CNN API)
# ══════════════════════════════════════════════════════════
def fetch_fear_greed():
    print("[8/8] CNN Fear & Greed ...")
    try:
        url = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
        r = requests.get(url, headers={
            **HEADERS,
            "Referer": "https://edition.cnn.com/",
            "Accept": "application/json",
        }, timeout=30)
        r.raise_for_status()
        data = r.json()

        if "fear_and_greed_historical" in data:
            hist = data["fear_and_greed_historical"]["data"]
            rows = []
            for item in hist:
                ts, val = item.get("x", 0), item.get("y")
                if ts and val is not None:
                    rows.append({"Date": dt.datetime.fromtimestamp(ts / 1000), "FG": val})
            if rows:
                df = pd.DataFrame(rows).set_index("Date").sort_index()
                mask = (df.index >= pd.Timestamp(START_DATE)) & (df.index <= pd.Timestamp(END_DATE))
                df = df.loc[mask]
                if not df.empty:
                    return df

        if "fear_and_greed" in data:
            s = data["fear_and_greed"].get("score")
            if s:
                return pd.DataFrame([{"Date": pd.Timestamp.now(), "FG": s}]).set_index("Date")

        raise ValueError("解析失败")
    except Exception as e:
        print(f"   ⚠ 失败: {e}")
        return pd.DataFrame()


# ══════════════════════════════════════════════════════════
#  9. High Yield Spread (FRED: BAMLH0A0HYM2)
# ══════════════════════════════════════════════════════════
def fetch_hy_spread():
    print("[9/11] High Yield Spread (FRED) ...")
    try:
        df = fred("BAMLH0A0HYM2")
        df.columns = ["HYSpread"]
        return df
    except Exception as e:
        print(f"   ⚠ 失败: {e}")
        return pd.DataFrame()


# ══════════════════════════════════════════════════════════
#  10. 10Y-2Y 国债利差 (FRED: T10Y2Y)
# ══════════════════════════════════════════════════════════
def fetch_yield_curve():
    print("[10/11] 10Y-2Y 国债利差 (FRED) ...")
    try:
        df = fred("T10Y2Y")
        df.columns = ["T10Y2Y"]
        return df
    except Exception as e:
        print(f"   ⚠ 失败: {e}")
        return pd.DataFrame()


# ══════════════════════════════════════════════════════════
#  11. 初请失业金 (FRED: ICSA)
# ══════════════════════════════════════════════════════════
def fetch_icsa():
    print("[11/11] 初请失业金 (FRED) ...")
    try:
        df = fred("ICSA")
        df.columns = ["ICSA"]
        return df
    except Exception as e:
        print(f"   ⚠ 失败: {e}")
        return pd.DataFrame()


# ══════════════════════════════════════════════════════════
#  可视化
# ══════════════════════════════════════════════════════════

def normalize_0_100(series):
    """Min-Max 归一化到 0-100（基于传入的 series 范围）"""
    mn, mx = series.min(), series.max()
    if mx == mn:
        return series * 0 + 50
    return (series - mn) / (mx - mn) * 100


# ══════════════════════════════════════════════════════════
#  Dash 交互式应用
# ══════════════════════════════════════════════════════════

from dash import Dash, dcc, html, Input, Output

# 全局数据存储
DATA = {}

COLORS = {
    "S&P 500": "#1f77b4",
    "NASDAQ": "#ff6600",
    "VIX (高=恐惧)": "#ff7f0e",
    "VIX期限结构 (高=恐惧)": "#2ca02c",
    "CNN Fear & Greed": "#e377c2",
    "AAII Bull-Bear Spread": "#d62728",
    "NAAIM 机构敞口": "#9467bd",
    "Margin Debt": "#8c564b",
    "CFTC 杠杆基金净持仓": "#17becf",
    "HY Spread (高=恐惧)": "#e74c3c",
    "10Y-2Y 利差": "#3498db",
    "初请失业金 (高=恶化)": "#95a5a6",
}

LINE_STYLES = {
    "S&P 500": dict(width=2.5),
    "NASDAQ": dict(width=2, dash="dash"),
    "VIX (高=恐惧)": dict(width=1.5),
    "VIX期限结构 (高=恐惧)": dict(width=1.2, dash="dot"),
    "CNN Fear & Greed": dict(width=1.8),
    "AAII Bull-Bear Spread": dict(width=1.5),
    "NAAIM 机构敞口": dict(width=1.5),
    "Margin Debt": dict(width=2, dash="dashdot"),
    "CFTC 杠杆基金净持仓": dict(width=1.5),
    "HY Spread (高=恐惧)": dict(width=1.5),
    "10Y-2Y 利差": dict(width=1.5, dash="dash"),
    "初请失业金 (高=恶化)": dict(width=1.2, dash="dot"),
}


def build_figure(start_dt, end_dt):
    """根据选定日期范围，重新归一化并构建图表"""
    fig = go.Figure()

    for name, series in DATA.items():
        # 按日期范围截取
        mask = (series.index >= pd.Timestamp(start_dt)) & (series.index <= pd.Timestamp(end_dt))
        sliced = series[mask]
        if sliced.empty:
            continue

        # 在当前范围内重新归一化
        if name == "CNN Fear & Greed":
            norm = sliced  # 本身就是 0-100
        else:
            norm = normalize_0_100(sliced)

        fig.add_trace(go.Scatter(
            x=sliced.index, y=norm, name=name,
            line={**LINE_STYLES.get(name, dict(width=1.5)), "color": COLORS.get(name, "#333")},
            hovertemplate=f"{name}: %{{customdata:.2f}}<br>归一化: %{{y:.1f}}<extra></extra>",
            customdata=sliced,
        ))

    # 参考线
    fig.add_hline(y=80, line_dash="dash", line_color="rgba(0,200,0,0.3)", line_width=1,
                  annotation_text="贪婪区 (80)", annotation_position="top right",
                  annotation_font_size=10, annotation_font_color="green")
    fig.add_hline(y=20, line_dash="dash", line_color="rgba(200,0,0,0.3)", line_width=1,
                  annotation_text="恐惧区 (20)", annotation_position="bottom right",
                  annotation_font_size=10, annotation_font_color="red")
    fig.add_hline(y=50, line_dash="solid", line_color="rgba(128,128,128,0.2)", line_width=1)

    fig.update_layout(
        title=dict(
            text=f"📈 美股市场情绪 & 杠杆指标 (归一化 0-100)  |  {start_dt} ~ {end_dt}",
            font=dict(size=16)),
        height=650,
        template="plotly_white",
        hovermode="x unified",
        legend=dict(
            orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5,
            font=dict(size=11)),
        yaxis=dict(title="归一化值 (0=最低, 100=最高)", range=[-5, 105]),
        xaxis=dict(title="日期", range=[str(start_dt), str(end_dt)]),
        margin=dict(l=60, r=30, t=100, b=50),
    )
    return fig


def create_app():
    app = Dash(__name__)

    # 表格样式 & 数据
    TH = {"padding": "8px 10px", "textAlign": "left", "backgroundColor": "#f0f0f0",
          "borderBottom": "2px solid #ccc", "fontWeight": "bold"}
    TD = {"padding": "6px 10px", "borderBottom": "1px solid #eee", "verticalAlign": "top"}

    INDICATOR_INFO = [
        ("S&P 500", "#1f77b4",
         "美股大盘基准指数，反映市场整体走势",
         "RSI<30 或跌幅>20% 进入技术性熊市",
         "RSI>70 或连续创新高时注意回调风险"),
        ("NASDAQ", "#ff6600",
         "纳斯达克综合指数，科技股权重大，波动比标普大",
         "跌幅>25% 或远离200日均线（超跌反弹机会）",
         "涨幅远超标普时注意风格切换风险"),
        ("VIX 恐慌指数", "#ff7f0e",
         "S&P 500 期权隐含波动率。VIX 高 = 恐惧",
         "VIX>30 恐惧，>40 极度恐慌（往往是底部）",
         "VIX<15 市场自满（警惕回调）"),
        ("VIX 期限结构", "#2ca02c",
         "短期VIX / 长期VIX。>1 表示短期恐惧高于长期（倒挂）",
         ">1.0 期限倒挂，市场恐慌加剧",
         "<0.85 市场极度平静，可能酝酿风险"),
        ("CNN Fear & Greed", "#e377c2",
         "CNN 综合情绪指数 (0-100)，融合 7 个子指标",
         "<25 极度恐惧（经典反向买入信号）",
         ">75 极度贪婪（考虑减仓或对冲）"),
        ("AAII Bull-Bear", "#d62728",
         "散户看涨% - 看跌%。正=偏乐观，负=偏悲观",
         "Spread < -20% 散户极度悲观（反向买入）",
         "Spread > +20% 散户极度乐观（反向卖出）"),
        ("NAAIM 机构敞口", "#9467bd",
         "基金经理平均股票仓位 (0-200%)，>100% 表示用了杠杆",
         "<50% 机构大幅减仓（恐惧/机会）",
         ">100% 机构加杠杆做多（风险累积）"),
        ("Margin Debt", "#8c564b",
         "保证金债务总额（季度），反映整体杠杆水平",
         "同比下降>20% 去杠杆恐慌",
         "同比增长>30% 或持续创新高，杠杆过热"),
        ("CFTC 杠杆基金", "#17becf",
         "对冲基金在 S&P 500 期货的净多/空头寸（周频）",
         "净空头极端高位（机构过度看空→可能见底）",
         "净多头极端高位（机构过度看多→警惕回调）"),
        ("HY Spread", "#e74c3c",
         "高收益债(垃圾债)与国债的利差，信用风险温度计。高=恐惧",
         "利差 > 6% 信用恐慌（往往对应市场底部）",
         "利差 < 3% 市场极度乐观（风险被低估）"),
        ("10Y-2Y 利差", "#3498db",
         "10年期-2年期国债利差。倒挂(负值)是衰退经典领先指标",
         "深度倒挂 < -0.5% 衰退概率极高",
         "利差 > 1.5% 经济扩张期，风险偏好高"),
        ("初请失业金", "#95a5a6",
         "每周初次申请失业金人数 (ICSA)，就业市场健康度",
         "突破 30万+ 就业恶化信号",
         "< 20万 就业市场极强（经济过热风险）"),
    ]

    def _row(name, color, desc, oversold, overbought):
        return html.Tr([
            html.Td(name, style={**TD, "fontWeight": "bold", "color": color}),
            html.Td(desc, style=TD),
            html.Td(oversold, style={**TD, "color": "#c0392b"}),
            html.Td(overbought, style={**TD, "color": "#27ae60"}),
        ])

    # 计算全局日期范围
    all_dates = []
    for s in DATA.values():
        if not s.empty:
            all_dates.extend([s.index.min(), s.index.max()])
    global_min = min(all_dates).date() if all_dates else START_DATE
    global_max = max(all_dates).date() if all_dates else END_DATE

    app.layout = html.Div([
        html.Div([
            html.Div([
                html.Label("起始日期:", style={"marginRight": "8px", "fontWeight": "bold"}),
                dcc.DatePickerSingle(
                    id="start-date",
                    date=global_min,
                    min_date_allowed=global_min,
                    max_date_allowed=global_max,
                    display_format="YYYY-MM-DD",
                    style={"marginRight": "20px"},
                ),
                html.Label("结束日期:", style={"marginRight": "8px", "fontWeight": "bold"}),
                dcc.DatePickerSingle(
                    id="end-date",
                    date=global_max,
                    min_date_allowed=global_min,
                    max_date_allowed=global_max,
                    display_format="YYYY-MM-DD",
                    style={"marginRight": "20px"},
                ),
            ], style={"display": "flex", "alignItems": "center", "marginRight": "20px"}),
            html.Div([
                html.Button("6个月", id="btn-6m", n_clicks=0, style={"marginRight": "5px"}),
                html.Button("1年", id="btn-1y", n_clicks=0, style={"marginRight": "5px"}),
                html.Button("2年", id="btn-2y", n_clicks=0, style={"marginRight": "5px"}),
                html.Button("5年", id="btn-5y", n_clicks=0, style={"marginRight": "5px"}),
                html.Button("10年", id="btn-10y", n_clicks=0, style={"marginRight": "5px"}),
                html.Button("20年", id="btn-20y", n_clicks=0, style={"marginRight": "5px"}),
                html.Button("全部", id="btn-all", n_clicks=0),
            ]),
        ], style={
            "display": "flex", "alignItems": "center", "justifyContent": "center",
            "padding": "15px", "backgroundColor": "#f8f9fa", "borderBottom": "1px solid #ddd",
            "flexWrap": "wrap", "gap": "10px",
        }),
        dcc.Graph(id="main-chart", style={"height": "65vh"}),

        # ── 指标说明 ──
        html.Div([
            html.H3("📖 指标说明 & 超买超卖参考",
                     style={"marginBottom": "10px", "color": "#333"}),
            html.Table([
                html.Thead(html.Tr([
                    html.Th("指标", style=TH),
                    html.Th("含义", style=TH),
                    html.Th("超卖/恐惧 (买入机会)", style={**TH, "color": "#c0392b"}),
                    html.Th("超买/贪婪 (风险区)", style={**TH, "color": "#27ae60"}),
                ])),
                html.Tbody([_row(*r) for r in INDICATOR_INFO]),
            ], style={"width": "100%", "borderCollapse": "collapse",
                       "fontSize": "13px", "border": "1px solid #ddd"}),
            html.P(
                "💡 单一指标不可靠，多个指标同时指向极端值时信号最强。"
                "例如 VIX>35 + AAII<-20 + F&G<20 共振 → 强烈逆向买入信号。",
                style={"marginTop": "12px", "color": "#666",
                       "fontSize": "13px", "fontStyle": "italic"}),
        ], style={"padding": "20px 30px", "backgroundColor": "#fafafa",
                   "borderTop": "2px solid #eee"}),
    ], style={"fontFamily": "Arial, sans-serif"})

    @app.callback(
        [Output("main-chart", "figure"),
         Output("start-date", "date"),
         Output("end-date", "date")],
        [Input("start-date", "date"),
         Input("end-date", "date"),
         Input("btn-6m", "n_clicks"),
         Input("btn-1y", "n_clicks"),
         Input("btn-2y", "n_clicks"),
         Input("btn-5y", "n_clicks"),
         Input("btn-10y", "n_clicks"),
         Input("btn-20y", "n_clicks"),
         Input("btn-all", "n_clicks")],
    )
    def update_chart(start_date, end_date,
                     n6m, n1y, n2y, n5y, n10y, n20y, nall):
        from dash import ctx
        trigger = ctx.triggered_id

        sd = pd.Timestamp(start_date).date() if start_date else global_min
        ed = pd.Timestamp(end_date).date() if end_date else global_max

        if trigger == "btn-6m":
            sd = global_max - dt.timedelta(days=180)
            ed = global_max
        elif trigger == "btn-1y":
            sd = global_max - dt.timedelta(days=365)
            ed = global_max
        elif trigger == "btn-2y":
            sd = global_max - dt.timedelta(days=730)
            ed = global_max
        elif trigger == "btn-5y":
            sd = global_max - dt.timedelta(days=1825)
            ed = global_max
        elif trigger == "btn-10y":
            sd = global_max - dt.timedelta(days=3650)
            ed = global_max
        elif trigger == "btn-20y":
            sd = global_max - dt.timedelta(days=7300)
            ed = global_max
        elif trigger == "btn-all":
            sd = global_min
            ed = global_max

        if sd < global_min:
            sd = global_min

        fig = build_figure(str(sd), str(ed))
        return fig, sd, ed

    return app


# ══════════════════════════════════════════════════════════
#  主流程
# ══════════════════════════════════════════════════════════

def main():
    print(f"{'='*55}")
    print(f"  美股市场情绪 & 杠杆指标仪表盘")
    print(f"  {START_DATE} ~ {END_DATE}")
    print(f"{'='*55}\n")

    sp   = fetch_sp500()
    nq   = fetch_nasdaq()
    vix  = fetch_vix()
    pcr  = fetch_pcr_proxy()
    aaii = fetch_aaii()
    naaim = fetch_naaim()
    margin = fetch_margin_debt()
    cftc = fetch_cftc()
    fg   = fetch_fear_greed()
    hy   = fetch_hy_spread()
    yc   = fetch_yield_curve()
    icsa = fetch_icsa()

    print(f"\n{'─'*40}")
    print("  数据概况")
    print(f"{'─'*40}")
    items = {"S&P 500": sp, "NASDAQ": nq, "VIX": vix, "PCR代理": pcr, "AAII": aaii,
             "NAAIM": naaim, "MarginDebt": margin, "CFTC": cftc, "F&G": fg,
             "HY Spread": hy, "10Y-2Y": yc, "ICSA": icsa}
    ok = 0
    for name, df in items.items():
        if df.empty:
            print(f"  ✗ {name}: 无数据")
        else:
            print(f"  ✓ {name}: {len(df)} 条 ({df.index.min().date()} ~ {df.index.max().date()})")
            ok += 1
    print(f"\n  成功 {ok}/{len(items)}")

    # 存入全局 DATA（Series 格式）
    global DATA
    if not sp.empty:    DATA["S&P 500"] = sp["SP500"]
    if not nq.empty:    DATA["NASDAQ"] = nq["NASDAQ"]
    if not vix.empty:   DATA["VIX (高=恐惧)"] = vix["VIX"]
    if not pcr.empty:   DATA["VIX期限结构 (高=恐惧)"] = pcr["PCR_Proxy"]
    if not fg.empty:    DATA["CNN Fear & Greed"] = fg["FG"]
    if not aaii.empty:  DATA["AAII Bull-Bear Spread"] = aaii["AAII_Spread"]
    if not naaim.empty: DATA["NAAIM 机构敞口"] = naaim["NAAIM"]
    if not margin.empty: DATA["Margin Debt"] = margin["MarginDebt"]
    if not cftc.empty:  DATA["CFTC 杠杆基金净持仓"] = cftc["LevNet"]
    if not hy.empty:    DATA["HY Spread (高=恐惧)"] = hy["HYSpread"]
    if not yc.empty:    DATA["10Y-2Y 利差"] = yc["T10Y2Y"]
    if not icsa.empty:  DATA["初请失业金 (高=恶化)"] = icsa["ICSA"]

    if not DATA:
        print("\n❌ 无有效数据")
        return

    print("\n🚀 启动 Dash 应用 ...")
    print("   浏览器打开 http://127.0.0.1:8050")
    print("   按 Ctrl+C 停止\n")

    app = create_app()
    app.run(debug=False, port=8050)


if __name__ == "__main__":
    main()
