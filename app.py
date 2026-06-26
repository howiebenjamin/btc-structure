import streamlit as st
import requests
import feedparser
import pandas as pd
from io import StringIO
from urllib.parse import quote_plus
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import re

st.set_page_config(page_title="BTC Market Structure", layout="wide")

st.title("BTC Structure")
st.caption("Market Detective: Who moved Bitcoin today?")

if st.button("Refresh Data"):
    st.cache_data.clear()
    st.rerun()


def safe_get_json(url):
    try:
        r = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        return r.json()
    except Exception as e:
        print(f"JSON ERROR for {url}: {e}")
        return None


def parse_number(text, default=0.0):
    if text is None or str(text).strip() == "":
        return default

    cleaned = (
        str(text)
        .replace(",", "")
        .replace("$", "")
        .replace("%", "")
        .replace("−", "-")
        .strip()
    )

    # Farside sometimes uses parentheses or blank dashes.
    if cleaned.lower() in ["nan", "none", "-", "—", ""]:
        return default

    # Handle accounting negative values like (123.4)
    is_negative = cleaned.startswith("(") and cleaned.endswith(")")
    cleaned = cleaned.replace("(", "").replace(")", "")

    match = re.search(r"[-+]?\d*\.?\d+", cleaned)
    if not match:
        return default

    value = float(match.group())
    return -abs(value) if is_negative else value


@st.cache_data(ttl=900)
def get_etf_flow():
    """Pull latest total BTC ETF flow from Farside.
    Returns 0.0 if the page blocks scraping or the table shape changes.
    """
    try:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/137.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }

        response = requests.get("https://farside.co.uk/btc/", headers=headers, timeout=15)
        response.raise_for_status()
        tables = pd.read_html(StringIO(response.text))

        if not tables:
            return 0.0

        # Pick the first table that has a Total column.
        df = None
        total_col = None
        for table in tables:
            for col in table.columns:
                if "total" in str(col).lower():
                    df = table
                    total_col = col
                    break
            if df is not None:
                break

        if df is None or total_col is None or len(df) == 0:
            return 0.0

        # Use the first row with a parseable Total value.
        for _, row in df.iterrows():
            value = parse_number(row.get(total_col), None)
            if value is not None:
                return float(value)

        return 0.0
    except Exception as e:
        print("ETF ERROR:", e)
        return 0.0


@st.cache_data(ttl=120)
def get_btc_data():
    url = (
        "https://api.coingecko.com/api/v3/simple/price"
        "?ids=bitcoin&vs_currencies=usd&include_24hr_change=true"
    )
    data = safe_get_json(url)
    try:
        btc = data["bitcoin"]
        return float(btc["usd"]), float(btc["usd_24h_change"])
    except Exception:
        # Coinbase fallback: price only.
        price = get_coinbase_spot()
        return price, 0.0


@st.cache_data(ttl=120)
def get_coinbase_spot():
    data = safe_get_json("https://api.coinbase.com/v2/prices/BTC-USD/spot")
    try:
        return float(data["data"]["amount"])
    except Exception:
        return 0.0


@st.cache_data(ttl=120)
def get_okx_spot():
    data = safe_get_json("https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT")
    try:
        return float(data["data"][0]["last"])
    except Exception:
        return 0.0


@st.cache_data(ttl=120)
def get_okx_swap_price():
    data = safe_get_json("https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT-SWAP")
    try:
        return float(data["data"][0]["last"])
    except Exception:
        return 0.0


# Keep old function names so the rest of the app stays simple.
def get_binance_spot():
    return get_okx_spot()


def get_binance_futures_price():
    return get_okx_swap_price()


def get_auto_coinbase_premium():
    coinbase = get_coinbase_spot()
    offshore = get_okx_spot()
    if coinbase > 0 and offshore > 0:
        return ((coinbase - offshore) / offshore) * 100
    return 0.0


def get_auto_basis():
    spot = get_okx_spot()
    futures = get_okx_swap_price()
    if spot > 0 and futures > 0:
        return ((futures - spot) / spot) * 100
    return 0.0


@st.cache_data(ttl=120)
def get_current_oi_proxy():
    # OKX gives current open interest, not prior-day change. We display current level only indirectly.
    data = safe_get_json("https://www.okx.com/api/v5/public/open-interest?instType=SWAP&uly=BTC-USDT")
    try:
        return float(data["data"][0]["oi"])
    except Exception:
        return 0.0


def get_auto_oi_change():
    # No reliable free historical OI endpoint here. Keep neutral rather than fake precision.
    return 0.0


def get_market_hours_change():
    try:
        eastern = ZoneInfo("America/New_York")
        now_et = datetime.now(eastern)
        session_start = now_et.replace(hour=9, minute=30, second=0, microsecond=0)
        session_end = now_et.replace(hour=16, minute=0, second=0, microsecond=0)

        if now_et < session_start:
            session_start -= timedelta(days=1)
            session_end -= timedelta(days=1)

        end_time = session_end if now_et > session_end else now_et

        start_utc = session_start.astimezone(ZoneInfo("UTC")).isoformat()
        end_utc = end_time.astimezone(ZoneInfo("UTC")).isoformat()

        url = (
            "https://api.exchange.coinbase.com/products/BTC-USD/candles"
            f"?start={start_utc}&end={end_utc}&granularity=3600"
        )

        data = safe_get_json(url)
        if not data or len(data) < 2:
            return 0.0

        candles = sorted(data, key=lambda x: x[0])
        start_price = float(candles[0][3])
        end_price = float(candles[-1][4])
        return ((end_price - start_price) / start_price) * 100
    except Exception as e:
        print("MARKET HOURS ERROR:", e)
        return 0.0


@st.cache_data(ttl=900)
def get_fear_greed():
    data = safe_get_json("https://api.alternative.me/fng/?limit=1")
    try:
        item = data["data"][0]
        return int(item["value"]), item["value_classification"]
    except Exception:
        return 0, "Unavailable"


@st.cache_data(ttl=120)
def get_mstr_data():
    url = "https://query1.finance.yahoo.com/v8/finance/chart/MSTR?range=1d&interval=1m"
    data = safe_get_json(url)
    try:
        meta = data["chart"]["result"][0]["meta"]
        price = float(meta["regularMarketPrice"])
        previous = float(meta["previousClose"])
        change_pct = ((price - previous) / previous) * 100
        return price, change_pct
    except Exception:
        return 0.0, 0.0


@st.cache_data(ttl=120)
def get_funding():
    data = safe_get_json("https://www.okx.com/api/v5/public/funding-rate?instId=BTC-USDT-SWAP")
    try:
        return float(data["data"][0]["fundingRate"]) * 100
    except Exception:
        return 0.0


def classify_headline(text):
    t = text.lower()

    bullish_words = [
        "inflow", "inflows", "buy", "buys", "bought", "accumulate",
        "rally", "surge", "jumps", "breakout", "short squeeze",
        "approval", "approved", "easing", "rate cut", "dovish",
        "record high", "all-time high", "ath", "institutional demand",
        "etf demand"
    ]

    bearish_words = [
        "outflow", "outflows", "selloff", "sell-off", "plunge", "falls",
        "drops", "slumps", "liquidation", "liquidations", "hack",
        "lawsuit", "delay", "delayed", "higher rates", "hawkish",
        "recession", "risk-off", "crackdown", "ban", "tariff",
        "redemptions", "bearish"
    ]

    bull_hits = sum(1 for w in bullish_words if w in t)
    bear_hits = sum(1 for w in bearish_words if w in t)

    if bull_hits > bear_hits:
        return "Bullish"
    elif bear_hits > bull_hits:
        return "Bearish"
    return "Neutral"


@st.cache_data(ttl=900)
def get_news():
    feeds = [
        ("Google BTC", "bitcoin BTC ETF futures MSTR"),
        ("Google MSTR", "MSTR Strategy bitcoin stock"),
        ("Google Macro", "Federal Reserve rates bitcoin risk assets"),
    ]

    items = []
    for source, query in feeds:
        url = f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-US&gl=US&ceid=US:en"
        parsed = feedparser.parse(url)

        for entry in parsed.entries[:5]:
            title = entry.get("title", "")
            link = entry.get("link", "")
            if not title:
                continue

            items.append({
                "source": source,
                "title": title,
                "link": link,
                "sentiment": classify_headline(title),
            })

    return items[:10]


def signal_label(value, positive_threshold, negative_threshold, bullish_when_positive=True):
    if bullish_when_positive:
        if value >= positive_threshold:
            return "🟢 Bullish"
        elif value <= negative_threshold:
            return "🔴 Bearish"
        return "🟡 Neutral"
    else:
        if value >= positive_threshold:
            return "🔴 Bearish"
        elif value <= negative_threshold:
            return "🟢 Bullish"
        return "🟡 Neutral"


def build_market_detective(
    btc_change,
    etf_flow,
    oi_change,
    coinbase_premium,
    funding,
    basis,
    market_hours_change,
    mstr_change,
    bull_news,
    bear_news,
):
    suspects = {
        "Institutional Hedging": {"score": 25, "evidence": []},
        "Spot / U.S. Buying": {"score": 25, "evidence": []},
        "Short Covering": {"score": 15, "evidence": []},
        "Long Liquidation": {"score": 15, "evidence": []},
        "Macro / Risk-Off": {"score": 15, "evidence": []},
        "Retail / Momentum": {"score": 5, "evidence": []},
    }

    if btc_change < 0 and market_hours_change < 0:
        suspects["Institutional Hedging"]["score"] += 15
        suspects["Institutional Hedging"]["evidence"].append(
            "BTC is weak, especially during U.S. market hours."
        )

    if btc_change < 0 and coinbase_premium >= 0:
        suspects["Institutional Hedging"]["score"] += 15
        suspects["Institutional Hedging"]["evidence"].append(
            "BTC is down, but Coinbase premium is not negative, which argues against heavy U.S. spot selling."
        )

    if oi_change > 0 and btc_change < 0:
        suspects["Institutional Hedging"]["score"] += 20
        suspects["Institutional Hedging"]["evidence"].append(
            "Open interest is rising while BTC is falling."
        )

    if coinbase_premium > 0:
        suspects["Spot / U.S. Buying"]["score"] += 15
        suspects["Spot / U.S. Buying"]["evidence"].append(
            "Coinbase is trading at a premium versus offshore pricing."
        )

    if etf_flow > 0:
        suspects["Spot / U.S. Buying"]["score"] += 12
        suspects["Spot / U.S. Buying"]["evidence"].append(
            "ETF flow is positive."
        )
    elif etf_flow < 0:
        suspects["Macro / Risk-Off"]["score"] += 8
        suspects["Macro / Risk-Off"]["evidence"].append(
            "ETF flow is negative."
        )

    if mstr_change > btc_change:
        suspects["Spot / U.S. Buying"]["score"] += 10
        suspects["Spot / U.S. Buying"]["evidence"].append(
            "MSTR is outperforming BTC, suggesting equity-market demand is not completely broken."
        )

    if bull_news > bear_news:
        suspects["Spot / U.S. Buying"]["score"] += 10
        suspects["Spot / U.S. Buying"]["evidence"].append(
            "News flow is more bullish than bearish."
        )

    if btc_change > 0 and funding < 0:
        suspects["Short Covering"]["score"] += 25
        suspects["Short Covering"]["evidence"].append(
            "BTC is rising while funding is negative, which can indicate shorts under pressure."
        )

    if btc_change > 0 and oi_change < 0:
        suspects["Short Covering"]["score"] += 25
        suspects["Short Covering"]["evidence"].append(
            "BTC is rising while open interest is falling."
        )

    if btc_change < 0 and funding > 0.02:
        suspects["Long Liquidation"]["score"] += 20
        suspects["Long Liquidation"]["evidence"].append(
            "BTC is falling after funding became positive."
        )

    if btc_change < -2:
        suspects["Long Liquidation"]["score"] += 10
        suspects["Long Liquidation"]["evidence"].append("BTC is down sharply on the day.")

    if bear_news > bull_news:
        suspects["Macro / Risk-Off"]["score"] += 15
        suspects["Macro / Risk-Off"]["evidence"].append("Bearish headlines outnumber bullish headlines.")

    if btc_change < 0 and mstr_change < btc_change:
        suspects["Macro / Risk-Off"]["score"] += 15
        suspects["Macro / Risk-Off"]["evidence"].append(
            "MSTR is underperforming BTC, suggesting broader risk pressure."
        )

    if btc_change > 1.5 and funding > 0:
        suspects["Retail / Momentum"]["score"] += 20
        suspects["Retail / Momentum"]["evidence"].append("BTC is rising and funding is positive.")

    if btc_change > 0 and oi_change > 0:
        suspects["Retail / Momentum"]["score"] += 15
        suspects["Retail / Momentum"]["evidence"].append("BTC is rising while open interest is increasing.")

    total = sum(v["score"] for v in suspects.values())

    ranked = sorted(
        [
            {
                "name": name,
                "probability": round((data["score"] / total) * 100),
                "evidence": data["evidence"],
            }
            for name, data in suspects.items()
        ],
        key=lambda x: x["probability"],
        reverse=True,
    )

    return ranked


# -----------------------------
# DATA LOAD
# -----------------------------
btc_price, btc_change = get_btc_data()
fear_value, fear_label = get_fear_greed()
mstr_price, mstr_change = get_mstr_data()
funding = get_funding()

coinbase_premium = get_auto_coinbase_premium()
basis = get_auto_basis()
oi_change = get_auto_oi_change()
market_hours_change = get_market_hours_change()
etf_flow = get_etf_flow()

news_items = get_news()
bull_news = sum(1 for n in news_items if n["sentiment"] == "Bullish")
bear_news = sum(1 for n in news_items if n["sentiment"] == "Bearish")
neutral_news = sum(1 for n in news_items if n["sentiment"] == "Neutral")

# -----------------------------
# TOP
# -----------------------------
c1, c2, c3, c4 = st.columns(4)
c1.metric("BTC", f"${btc_price:,.0f}", f"{btc_change:.2f}%")
c2.metric("MSTR", f"${mstr_price:,.2f}", f"{mstr_change:.2f}%")
c3.metric("Fear & Greed", f"{fear_value}", fear_label)
c4.metric("Funding", f"{funding:.4f}%")

# -----------------------------
# SIGNALS
# -----------------------------
st.divider()
st.subheader("Signals")

s1, s2, s3, s4, s5, s6 = st.columns(6)

s1.metric("ETF Flow", f"${etf_flow:,.0f}M", signal_label(etf_flow, 250, -250))
s2.metric("Coinbase Premium", f"{coinbase_premium:.3f}%", signal_label(coinbase_premium, 0.10, -0.10))
s3.metric("Funding", f"{funding:.4f}%", signal_label(funding, 0.03, -0.01, bullish_when_positive=False))
s4.metric("OI 24h Proxy", f"{oi_change:.2f}%", "🔴 Rising" if oi_change > 1 else "🟢 Falling" if oi_change < -1 else "🟡 Flat")
s5.metric("U.S. Hours", f"{market_hours_change:.2f}%", signal_label(market_hours_change, 0.50, -0.50))
s6.metric("Basis Proxy", f"{basis:.3f}%", "🔴 Rich" if basis > 1.0 else "🟢 Cheap" if basis < 0.20 else "🟡 Normal")

# -----------------------------
# MARKET DETECTIVE
# -----------------------------
ranked = build_market_detective(
    btc_change=btc_change,
    etf_flow=etf_flow,
    oi_change=oi_change,
    coinbase_premium=coinbase_premium,
    funding=funding,
    basis=basis,
    market_hours_change=market_hours_change,
    mstr_change=mstr_change,
    bull_news=bull_news,
    bear_news=bear_news,
)

top = ranked[0]

st.divider()
st.subheader("Market Detective")
st.metric("Most Likely Driver", top["name"], f"{top['probability']}% confidence")

if top["name"] == "Institutional Hedging":
    st.warning("Today's move looks most consistent with BTC being used as a hedge or short leg.")
elif top["name"] == "Spot / U.S. Buying":
    st.success("Today's move looks most consistent with real spot/U.S. demand.")
elif top["name"] == "Short Covering":
    st.success("Today's move looks most consistent with shorts being forced to cover.")
elif top["name"] == "Long Liquidation":
    st.error("Today's move looks most consistent with longs being flushed out.")
elif top["name"] == "Macro / Risk-Off":
    st.error("Today's move looks most consistent with broader risk-off pressure.")
else:
    st.info("Today's move looks most consistent with speculative momentum.")

st.write("Evidence:")
if top["evidence"]:
    for e in top["evidence"]:
        st.write(f"✓ {e}")
else:
    st.write("No strong evidence cluster yet.")

st.subheader("Suspect Ranking")
for suspect in ranked:
    st.write(f"**{suspect['name']}** — {suspect['probability']}%")
    st.progress(suspect["probability"] / 100)

# -----------------------------
# WHY SECTION
# -----------------------------
st.divider()
st.subheader("Why?")

if top["name"] == "Institutional Hedging":
    st.write(
        "Bitcoin weakness appears more consistent with derivatives hedging than outright spot selling. "
        "The key tells are U.S.-hours weakness, neutral-to-positive Coinbase premium, and no strong evidence of panic funding."
    )
elif top["name"] == "Spot / U.S. Buying":
    st.write(
        "Spot demand appears to be the main driver. Positive ETF flow, Coinbase premium, MSTR strength, or bullish news are supporting the read."
    )
elif top["name"] == "Short Covering":
    st.write(
        "The rally appears to be driven by short covering. Price is rising while funding or positioning is not confirming aggressive new long demand."
    )
elif top["name"] == "Long Liquidation":
    st.write(
        "The selloff appears to be driven by long liquidation. Price is falling after leverage conditions became less supportive."
    )
elif top["name"] == "Macro / Risk-Off":
    st.write(
        "The move appears tied to broader risk-off pressure, especially if bearish macro headlines are dominating and MSTR is weak."
    )
else:
    st.write(
        "The market appears momentum-driven. Price strength and positive funding can suggest speculative positioning is entering."
    )

# -----------------------------
# SCORE
# -----------------------------
score = 50

if etf_flow > 500:
    score += 20
elif etf_flow > 250:
    score += 15
elif etf_flow < -500:
    score -= 20
elif etf_flow < -250:
    score -= 15

if funding < 0 and btc_change > 0:
    score += 10
elif funding < 0 and btc_change < 0:
    score -= 5
elif funding > 0.03:
    score -= 10

if oi_change < 0 and btc_change > 0:
    score += 15
elif oi_change > 0 and btc_change < 0:
    score -= 15
elif oi_change > 0 and btc_change > 0:
    score += 5
elif oi_change < 0 and btc_change < 0:
    score -= 10

if coinbase_premium > 0.10:
    score += 10
elif coinbase_premium < -0.10:
    score -= 10

if mstr_change > btc_change:
    score += 5
elif mstr_change < btc_change:
    score -= 5

if market_hours_change < -1 and etf_flow >= 0 and oi_change > 0:
    score -= 10

if basis > 1.0:
    score -= 5
elif basis < 0.20 and btc_change > 0:
    score += 5

if fear_value >= 80:
    score -= 5
elif fear_value <= 25 and btc_change > 0:
    score += 5

if bull_news >= bear_news + 3:
    score += 5
elif bear_news >= bull_news + 3:
    score -= 5

score = max(0, min(100, score))

st.divider()
st.subheader("Market Structure Score")
st.metric("Score", f"{score}/100")

if score >= 75:
    st.success("Bullish: spot demand and/or short covering appear supportive.")
elif score >= 55:
    st.info("Constructive: market structure is modestly positive.")
elif score >= 40:
    st.warning("Neutral/Mixed: avoid forcing a trade.")
else:
    st.error("Weak: hedging, outflows, or new shorts may be pressuring BTC.")

# -----------------------------
# NEWS
# -----------------------------
st.divider()
st.subheader("News Tape")

n1, n2, n3 = st.columns(3)
n1.metric("Bullish", bull_news)
n2.metric("Bearish", bear_news)
n3.metric("Neutral", neutral_news)

for item in news_items[:6]:
    if item["sentiment"] == "Bullish":
        st.success(f"🟢 {item['source']}: [{item['title']}]({item['link']})")
    elif item["sentiment"] == "Bearish":
        st.error(f"🔴 {item['source']}: [{item['title']}]({item['link']})")
    else:
        st.info(f"🟡 {item['source']}: [{item['title']}]({item['link']})")

# -----------------------------
# TRADE READ
# -----------------------------
st.divider()
st.subheader("MSTR Trade Read")

if top["name"] in ["Spot / U.S. Buying", "Short Covering"] and score >= 60:
    st.success("Bias: Be careful selling calls too aggressively. Upside risk is elevated.")
elif top["name"] == "Institutional Hedging":
    st.warning("Bias: Covered calls can make sense, but avoid assuming BTC is fundamentally weak.")
elif top["name"] in ["Long Liquidation", "Macro / Risk-Off"]:
    st.error("Bias: Covered calls make more sense here. Structure is weak.")
else:
    st.info("Bias: Mixed setup. Do not force the trade.")
