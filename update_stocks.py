import json
import os
from datetime import datetime, timezone
import yfinance as yf


def get_row(df, candidates):
    if df is None or df.empty:
        return None
    for name in candidates:
        if name in df.index:
            s = df.loc[name].dropna()
            if not s.empty:
                return s
    return None


def safe_float(val, default=0.0):
    try:
        if val is None:
            return default
        f = float(val)
        return default if (f != f) else f
    except Exception:
        return default


def calc_steadiness(net_incomes, fcfs):
    if net_incomes is None or len(net_incomes) == 0:
        return 5.0
    ni_vals = [safe_float(v) for v in net_incomes.sort_index().values]
    fcf_vals = [safe_float(v) for v in fcfs.sort_index().values] if fcfs is not None else []

    pos_ni = sum(1 for v in ni_vals if v > 0) / len(ni_vals)
    pos_fcf = (sum(1 for v in fcf_vals if v > 0) / len(fcf_vals)) if fcf_vals else pos_ni

    drops = 0
    for i in range(1, len(ni_vals)):
        if ni_vals[i - 1] > 0 and ni_vals[i] < ni_vals[i - 1] * 0.75:
            drops += 1
    stability = max(0.0, 1.0 - (drops / max(1, len(ni_vals) - 1)) * 0.6)

    score = (pos_ni * 4.0) + (pos_fcf * 3.0) + (stability * 3.0)
    return round(max(1.0, min(10.0, score)), 1)


def fetch_company(entry):
    symbol = entry["ticker"]
    sector = entry["sector"]
    t = yf.Ticker(symbol)
    info = t.info or {}

    price = safe_float(info.get("currentPrice") or info.get("regularMarketPrice") or info.get("previousClose"))
    pbv = safe_float(info.get("priceToBook"), 1.0)
    pe = safe_float(info.get("trailingPE"), 0.0)

    raw_div = safe_float(info.get("trailingAnnualDividendYield"))
    if raw_div > 0:
        div_yield = round(raw_div * 100, 2)
    else:
        dy = safe_float(info.get("dividendYield"))
        div_yield = round(dy * 100 if 0 < dy < 0.25 else dy, 2)

    inc = t.financials
    bs = t.balance_sheet
    cf = t.cashflow

    ni_row = get_row(inc, ["Net Income", "Net Income Common Stockholders"])
    rev_row = get_row(inc, ["Total Revenue", "Operating Revenue"])
    ebit_row = get_row(inc, ["EBIT", "Operating Income"])
    int_row = get_row(inc, ["Interest Expense", "Interest Expense Non Operating"])

    eq_row = get_row(bs, ["Stockholders Equity", "Total Stockholder Equity", "Common Stock Equity"])
    debt_row = get_row(bs, ["Total Debt", "Long Term Debt And Capital Lease Obligation"])
    cash_row = get_row(bs, ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments"])

    ocf_row = get_row(cf, ["Operating Cash Flow", "Total Cash From Operating Activities"])
    capex_row = get_row(cf, ["Capital Expenditure", "Capital Expenditures"])
    fcf_row = get_row(cf, ["Free Cash Flow"])

    if fcf_row is None and ocf_row is not None:
        fcf_row = (ocf_row - capex_row.abs()) if capex_row is not None else ocf_row

    roe_vals = []
    if ni_row is not None and eq_row is not None:
        for dt in ni_row.index:
            if dt in eq_row.index and safe_float(eq_row[dt]) > 0:
                roe_vals.append((safe_float(ni_row[dt]) / safe_float(eq_row[dt])) * 100)
    avg_roe = round(sum(roe_vals) / len(roe_vals), 1) if roe_vals else round(safe_float(info.get("returnOnEquity")) * 100, 1)

    roic_vals = []
    if ebit_row is not None and eq_row is not None:
        for dt in ebit_row.index:
            if dt in eq_row.index:
                eq = safe_float(eq_row[dt])
                debt = safe_float(debt_row[dt]) if (debt_row is not None and dt in debt_row.index) else 0.0
                cash = safe_float(cash_row[dt]) if (cash_row is not None and dt in cash_row.index) else 0.0
                inv_cap = eq + debt - cash
                if inv_cap > 0:
                    roic_vals.append(((safe_float(ebit_row[dt]) * 0.80) / inv_cap) * 100)
    avg_roic = round(sum(roic_vals) / len(roic_vals), 1) if roic_vals else round(avg_roe * 0.8, 1)

    margin_vals = []
    if ebit_row is not None and rev_row is not None:
        for dt in ebit_row.index:
            if dt in rev_row.index and safe_float(rev_row[dt]) > 0:
                margin_vals.append((safe_float(ebit_row[dt]) / safe_float(rev_row[dt])) * 100)
    op_margin = round(sum(margin_vals) / len(margin_vals), 1) if margin_vals else round(safe_float(info.get("operatingMargins")) * 100, 1)

    fcf_conv = 75.0
    if fcf_row is not None and ni_row is not None:
        total_ni = sum(safe_float(v) for v in ni_row.values)
        total_fcf = sum(safe_float(v) for v in fcf_row.values)
        if total_ni > 0:
            fcf_conv = round(max(0.0, min(140.0, (total_fcf / total_ni) * 100)), 0)

    debt_yrs = 2.0
    if debt_row is not None and fcf_row is not None:
        latest_debt = safe_float(debt_row.iloc[0])
        latest_cash = safe_float(cash_row.iloc[0]) if cash_row is not None else 0.0
        net_debt = latest_debt - latest_cash
        avg_fcf = sum(safe_float(v) for v in fcf_row.values) / len(fcf_row)
        if net_debt <= 0:
            debt_yrs = 0.0
        elif avg_fcf > 0:
            debt_yrs = round(min(15.0, net_debt / avg_fcf), 1)
        else:
            debt_yrs = 10.0

    int_cov = 10.0
    if ebit_row is not None and int_row is not None:
        ebit_latest = safe_float(ebit_row.iloc[0])
        int_latest = abs(safe_float(int_row.iloc[0]))
        if int_latest > 0:
            int_cov = round(max(0.0, min(50.0, ebit_latest / int_latest)), 1)
        elif ebit_latest > 0:
            int_cov = 35.0

    steady = calc_steadiness(ni_row, fcf_row)
    implied_yield_on_book = round((avg_roe / pbv), 1) if pbv > 0 else 0.0

    return {
        "ticker": symbol.replace(".BK", ""),
        "yahooSymbol": symbol,
        "name": info.get("shortName") or symbol.replace(".BK", ""),
        "sector": sector,
        "price": round(price, 2),
        "pbv": round(pbv, 2),
        "pe": round(pe, 1),
        "divYield": div_yield,
        "roe": avg_roe,
        "roic": avg_roic,
        "opMargin": op_margin,
        "fcfConv": fcf_conv,
        "debtYrs": debt_yrs,
        "intCov": int_cov,
        "steady": steady,
        "impliedYieldOnBook": implied_yield_on_book,
        "tailwind": entry.get("tailwind", 7),
        "shield": entry.get("shield", 7),
        "thesis": entry.get("thesis", "")
    }


def main():
    with open("watchlist_config.json", "r", encoding="utf-8") as f:
        cfg = json.load(f)

    results = []
    for item in cfg["stocks"]:
        try:
            print(f"Fetching {item['ticker']}...")
            results.append(fetch_company(item))
        except Exception as e:
            print(f"Failed {item['ticker']}: {e}")

    os.makedirs("data", exist_ok=True)
    payload = {
        "updatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "stocks": results
    }
    with open("data/stocks.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    print(f"Saved {len(results)} Thai stocks to data/stocks.json")


if __name__ == "__main__":
    main()
