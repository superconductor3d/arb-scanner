#!/usr/bin/env python3
"""Paper-trading arbitrage scanner: Kalshi vs Polymarket public prices.
No accounts, no orders, no money. Writes data.json for the website."""
import json, re, time, urllib.error, urllib.request, datetime, math

STOP = set("will the a an in on of to be by at for and or is are this that with from before after during win wins winner".split())

def get(url):
    for attempt, wait in enumerate([0, 5, 15, 30, 60]):
        if wait: time.sleep(wait)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "arb-scanner-paper/1.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 4: raise

def tokens(s):
    return set(w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in STOP and len(w) > 1)

def kalshi_fee(p):  # per contract, general taker rate
    return math.ceil(0.07 * p * (1 - p) * 10000) / 10000 if 0 < p < 1 else 0

def fetch_kalshi():
    out, cursor = [], ""
    for _ in range(30):
        url = "https://external-api-read.kalshi.com/trade-api/v2/markets?limit=1000&status=open&mve_filter=exclude"
        if cursor: url += "&cursor=" + cursor
        d = get(url); time.sleep(0.35)
        for m in d.get("markets", []):
            if m.get("mve_collection_ticker"): continue
            try:
                ya, na = float(m["yes_ask_dollars"]), float(m["no_ask_dollars"])
            except Exception: continue
            if not (0 < ya < 1 and 0 < na < 1): continue
            title = (m.get("title") or "").strip()
            sub = (m.get("yes_sub_title") or "").strip()
            label = title + ((" — " + sub) if sub and sub.lower() not in title.lower() else "")
            out.append({"venue": "Kalshi", "title": label, "match_text": title + " " + sub,
                        "yes_ask": ya, "no_ask": na, "close": m.get("close_time"),
                        "ticker": m.get("ticker"), "event": m.get("event_ticker"), "volume": float(m.get("volume_fp") or 0), "liquidity": float(m.get("liquidity_dollars") or 0)})
        cursor = d.get("cursor") or ""
        if not cursor: break
    return out

def fetch_poly():
    out = []
    for offset in range(0, 6000, 100):
        try: d = get(f"https://gamma-api.polymarket.com/markets?limit=100&offset={offset}&active=true&closed=false&order=volume24hr&ascending=false")
        except Exception: break
        if not d: break
        for m in d:
            try:
                prices = [float(x) for x in json.loads(m["outcomePrices"])]
                yes_ask = float(m.get("bestAsk") or prices[0])
                best_bid = float(m.get("bestBid") or prices[0])
                no_ask = round(1 - best_bid, 4)
            except Exception: continue
            if not (0 < yes_ask < 1 and 0 < no_ask < 1): continue
            out.append({"venue": "Polymarket", "title": m.get("question", ""),
                        "match_text": m.get("question", ""), "yes_ask": yes_ask, "no_ask": no_ask,
                        "close": m.get("endDate"), "slug": m.get("slug"), "spread": float(m.get("spread") or 0),
                        "liquidity": float(m.get("liquidityNum") or m.get("liquidity") or 0),
                        "volume": float(m.get("volume24hr") or 0)})
    return out

def main():
    kal, poly = fetch_kalshi(), fetch_poly()
    for m in kal + poly: m["_tok"] = tokens(m["match_text"])
    # index polymarket by token for speed
    idx = {}
    for i, p in enumerate(poly):
        for t in p["_tok"]: idx.setdefault(t, []).append(i)
    rows = []
    for k in kal:
        cand = {}
        for t in k["_tok"]:
            for i in idx.get(t, []): cand[i] = cand.get(i, 0) + 1
        best, best_score = None, 0
        for i, shared in cand.items():
            p = poly[i]
            union = len(k["_tok"] | p["_tok"]) or 1
            score = shared / union
            contain = shared / max(1, min(len(k["_tok"]), len(p["_tok"])))
            kn = set(t for t in k["_tok"] if any(c.isdigit() for c in t))
            pn = set(t for t in p["_tok"] if any(c.isdigit() for c in t))
            if contain < 0.85 or shared < 4 or (kn and pn and kn != pn): continue
            if score > best_score: best, best_score = p, score
        if not best or best_score < 0.55: continue
        p = best
        # Combo A: Kalshi YES + Polymarket NO ; Combo B: Polymarket YES + Kalshi NO
        a = k["yes_ask"] + kalshi_fee(k["yes_ask"]) + p["no_ask"]
        b = p["yes_ask"] + k["no_ask"] + kalshi_fee(k["no_ask"])
        total, combo = (a, "Kalshi YES + Polymarket NO") if a <= b else (b, "Polymarket YES + Kalshi NO")
        def _dt(x):
            try: return datetime.datetime.fromisoformat(str(x).replace("Z","+00:00"))
            except Exception: return None
        kd,pd=_dt(k["close"]),_dt(p["close"])
        date_gap_h=abs((kd-pd).total_seconds())/3600 if kd and pd else 99999
        liquid = k.get("volume",0) > 100 and p.get("volume",0) > 100
        rows.append({
            "kalshi_title": k["title"], "poly_title": p["title"], "match_score": round(best_score, 2),
            "kalshi_yes": k["yes_ask"], "kalshi_no": k["no_ask"],
            "poly_yes": p["yes_ask"], "poly_no": p["no_ask"],
            "combo": combo, "total_cost": round(total, 4), "edge": round(1 - total, 4),
            "verdict": ("CHECK RULES" if (1-total) >= 0.02 and best_score >= 0.9 and date_gap_h <= 48 and liquid else "not proven"),
            "date_gap_hours": round(date_gap_h,1), "kalshi_close": k["close"], "poly_close": p["close"],
            "kalshi_volume": k.get("volume",0), "poly_volume24h": p.get("volume",0),
            "close": k["close"], "ticker": k["ticker"], "slug": p["slug"]})
    rows.sort(key=lambda r: -r["edge"])
    # de-dupe same polymarket slug keeping best edge
    seen, dedup = set(), []
    for r in rows:
        if r["slug"] in seen: continue
        seen.add(r["slug"]); dedup.append(r)
    # Kalshi multi-outcome: only events Kalshi flags mutually_exclusive, using
    # the event's own nested market list (complete outcome set). Exactly one
    # YES pays $1, so buying YES on every outcome under $1 after fees is locked.
    event_arbs=[]; cursor=""
    for _ in range(40):
        url="https://external-api-read.kalshi.com/trade-api/v2/events?limit=200&status=open&with_nested_markets=true"
        if cursor: url+="&cursor="+cursor
        try: d=get(url)
        except Exception: break
        for e in d.get("events",[]):
            if not e.get("mutually_exclusive"): continue
            ms=[m for m in e.get("markets",[]) if m.get("status") in ("active","open",None)]
            asks=[]
            for m in ms:
                try: asks.append(float(m["yes_ask_dollars"]))
                except Exception: asks=[]
                if not asks or not (0<asks[-1]<1): asks=[];break
            if len(asks)<3 or len(asks)>40: continue
            total=sum(a+kalshi_fee(a) for a in asks)
            if total<1.02:
                event_arbs.append({"event":e.get("event_ticker"),"title":e.get("title"),
                  "outcomes":len(asks),"total_cost":round(total,4),"edge":round(1-total,4),
                  "titles":[(m.get("yes_sub_title") or m.get("title") or "") for m in ms][:15],
                  "legs":[{"ticker":m.get("ticker"),"yes_ask":float(m["yes_ask_dollars"])} for m in ms],
                  "verdict":("CHECK RULES" if total<=0.98 and any(
                    (lambda t: ("someone else" in t or "field" in t or t.strip() in ("other","none of the above","any other person","other person"))
                     and "no other" not in t and "no person" not in t)((m.get("yes_sub_title") or "").lower())
                    for m in ms) else "not proven — outcome list may be incomplete")})
        cursor=d.get("cursor") or ""
        if not cursor: break
    event_arbs.sort(key=lambda r:-r["edge"])
    # Crypto cross-exchange: same coin, buy at lowest ask, sell at highest bid.
    # Public tickers only. Net edge subtracts 2.0% round-trip fees (Coinbase/Gemini taker + transfer).
    crypto=[]
    coins=["BTC","ETH","SOL","XRP","DOGE","ADA","LTC","LINK","AVAX","DOT"]
    quotes={c:[] for c in coins}
    def add(venue,coin,bid,ask):
        try:
            bid,ask=float(bid),float(ask)
            if bid>0 and ask>0: quotes[coin].append({"venue":venue,"bid":bid,"ask":ask})
        except Exception: pass
    for c in coins:
        try:
            d=get(f"https://api.exchange.coinbase.com/products/{c}-USD/ticker"); add("Coinbase",c,d["bid"],d["ask"])
        except Exception: pass
        try:
            d=get(f"https://api.kraken.com/0/public/Ticker?pair={c}USD"); r=list(d["result"].values())[0]; add("Kraken",c,r["b"][0],r["a"][0])
        except Exception: pass
        try:
            d=get(f"https://www.bitstamp.net/api/v2/ticker/{c.lower()}usd/"); add("Bitstamp",c,d["bid"],d["ask"])
        except Exception: pass
        try:
            d=get(f"https://api.gemini.com/v1/pubticker/{c.lower()}usd"); add("Gemini",c,d["bid"],d["ask"])
        except Exception: pass
    for c,qs in quotes.items():
        if len(qs)<2: continue
        buy=min(qs,key=lambda x:x["ask"]); sell=max(qs,key=lambda x:x["bid"])
        gross=(sell["bid"]-buy["ask"])/buy["ask"]; net=gross-0.020
        crypto.append({"coin":c,"buy_venue":buy["venue"],"buy_ask":buy["ask"],
          "sell_venue":sell["venue"],"sell_bid":sell["bid"],"gross_pct":round(gross*100,3),
          "net_pct":round(net*100,3),"venues":len(qs),
          "verdict":("CHECK RULES" if net>=0.002 and buy["venue"]!=sell["venue"] else "not proven")})
    crypto.sort(key=lambda r:-r["net_pct"])
    data = {"generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "kalshi_markets": len(kal), "poly_markets": len(poly),
            "matched": len(dedup), "arbs_found": sum(1 for r in dedup if r["verdict"] == "CHECK RULES"),
            "rows": dedup, "event_arbs": event_arbs, "crypto": crypto,
            "kalshi_board": sorted(
                ({"title": k["title"], "yes_ask": k["yes_ask"], "no_ask": k["no_ask"],
                  "total": round(k["yes_ask"] + kalshi_fee(k["yes_ask"]) + k["no_ask"] + kalshi_fee(k["no_ask"]), 4),
                  "ticker": k["ticker"], "close": k["close"]} for k in kal if k["volume"] > 100),
                key=lambda r: r["total"])[:30]}
    # Automated PAPER trader: enters only CHECK RULES deals, $1000 bankroll,
    # max 10% per deal. Probability rule: locked-edge deals only, because a
    # researched guess still loses at the market price. No real money/orders.
    import os
    paper={"bankroll":1000.0,"positions":[],"closed":[]}
    if os.path.exists("paper.json"):
        try: paper=json.load(open("paper.json"))
        except Exception: pass
    seen={x["id"] for x in paper["positions"]+paper["closed"]}
    now=datetime.datetime.now(datetime.timezone.utc).isoformat()
    def enter(pid,label,edge_pct):
        if pid in seen or edge_pct<=0: return
        stake=round(min(paper["bankroll"]*0.10,100.0),2)
        if stake<1: return
        paper["bankroll"]=round(paper["bankroll"]-stake,2)
        paper["positions"].append({"id":pid,"label":label,"stake":stake,
          "expected_profit":round(stake*edge_pct,2),"entered_at":now,"status":"open-paper"})
    for r in dedup:
        if r["verdict"]=="CHECK RULES": enter("x-"+str(r["ticker"])+str(r["slug"]),r["combo"]+" | "+r["kalshi_title"],r["edge"]/r["total_cost"])
    for r in event_arbs:
        if r["verdict"]=="CHECK RULES": enter("e-"+str(r["event"]),"Multi-outcome | "+str(r["title"]),r["edge"]/r["total_cost"])
    for r in crypto:
        if r["verdict"]=="CHECK RULES": enter("c-"+r["coin"]+"-"+now[:13],f"Crypto {r['coin']} {r['buy_venue']}->{r['sell_venue']}",r["net_pct"]/100)
    data["paper"]={"bankroll":paper["bankroll"],"open_positions":len(paper["positions"]),
      "expected_profit_open":round(sum(x["expected_profit"] for x in paper["positions"]),2),
      "positions":paper["positions"][-50:]}
    with open("paper.json","w") as f: json.dump(paper,f,indent=1)
    with open("data.json", "w") as f: json.dump(data, f, indent=1)
    print(f"Kalshi {len(kal)} Polymarket {len(poly)} matched {len(dedup)} arbs {data['arbs_found']}")
    for r in dedup[:5]: print(r["edge"], r["combo"], "|", r["kalshi_title"][:70], "||", r["poly_title"][:70])

if __name__ == "__main__":
    main()
