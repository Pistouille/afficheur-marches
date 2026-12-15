"""Cours Yahoo Finance (yfinance) : indices, taux US 10 ans, volatilite, devises, matieres.

Deux telechargements groupes par run :
  - journalier sur l'annee (cloture de la veille, base YTD, serie YTD) ;
  - 15 minutes sur 5 jours (dernier cours et son heure).
"""
import datetime as dt
import math
import time

import pandas as pd
import yfinance as yf

PARIS = "Europe/Paris"

INDICES = [
    # nom affiche, ticker, proxy (None si indice officiel)
    ("MSCI Europe", "EUNK.DE", "ETF iShares Core MSCI Europe EUR (Acc), Xetra : dividendes reinvestis"),
    ("S&P 500", "^GSPC", None),
    ("MSCI EM", "IEMA.L", "ETF iShares MSCI EM USD (Acc), Londres : dividendes reinvestis"),
]
AUTRES = {"us10": "^TNX", "vix": "^VIX", "move": "^MOVE", "eurusd": "EURUSD=X", "brent": "BZ=F", "or": "GC=F"}


def _clean(s):
    s = s.dropna()
    return s[~s.index.duplicated(keep="last")]


def telecharger(today, tickers=None):
    tickers = tickers or [t for _, t, _ in INDICES] + list(AUTRES.values())
    start = dt.date(today.year - 1, 12, 15)  # quelques jours avant le 1er janvier pour la base YTD
    daily = yf.download(tickers, start=start, interval="1d", auto_adjust=False, progress=False,
                        group_by="ticker", threads=True)
    intra = yf.download(tickers, period="5d", interval="15m", auto_adjust=False, progress=False,
                        group_by="ticker", threads=True)
    return daily, intra


def point(daily, intra, ticker, today):
    """Dernier cours, heure, cloture precedente et serie journaliere d'un ticker. None si indisponible."""
    try:
        d = _clean(daily[ticker]["Close"])
    except KeyError:
        return None
    if d.empty:
        return None
    try:
        i = _clean(intra[ticker]["Close"])
    except KeyError:
        i = pd.Series(dtype=float)
    if not i.empty:
        last, t_last = float(i.iloc[-1]), i.index[-1]
    else:
        last, t_last = float(d.iloc[-1]), d.index[-1]
    t_last = pd.Timestamp(t_last)
    t_last = (t_last.tz_localize("UTC") if t_last.tzinfo is None else t_last).tz_convert(PARIS)
    # cloture precedente = derniere cloture journaliere d'une seance anterieure a celle du dernier cours
    seance = pd.Timestamp(i.index[-1] if not i.empty else d.index[-1]).date()
    prev = d[[pd.Timestamp(x).date() < seance for x in d.index]]
    if prev.empty or not math.isfinite(last):
        return None
    return {"dernier": last, "heure": t_last.strftime("%Y-%m-%dT%H:%M"), "precedent": float(prev.iloc[-1]),
            "journalier": d}


def serie_ytd(journalier, dernier, today, n=60):
    """Performance en % depuis la derniere cloture de l'annee precedente, ~n points."""
    base_s = journalier[[pd.Timestamp(x).date().year < today.year for x in journalier.index]]
    if base_s.empty:
        return None, None
    base = float(base_s.iloc[-1])
    an = journalier[[pd.Timestamp(x).date().year == today.year for x in journalier.index]]
    vals = [float(v) for v in an.values] + [dernier]
    if len(vals) > n:  # sous-echantillonnage regulier en gardant le dernier point
        step = (len(vals) - 1) / (n - 1)
        vals = [vals[round(k * step)] for k in range(n)]
    perf = [round((v / base - 1) * 100, 2) for v in vals]
    return round((dernier / base - 1) * 100, 2), [0.0] + perf


def collecter(today):
    """Renvoie {"indices": [...], "autres": {cle: point}} ; les controles sont faits par build.py."""
    daily, intra = telecharger(today)
    tous = [t for _, t, _ in INDICES] + list(AUTRES.values())
    # Yahoo omet parfois un ticker dans un telechargement groupe : on retente ceux-la un par un
    seuls = {}
    for t in tous:
        if point(daily, intra, t, today) is None:
            time.sleep(2)
            try:
                seuls[t] = telecharger(today, [t, "^GSPC"])  # 2 tickers : garde le format groupe par ticker
            except Exception:
                pass

    def pt(t):
        p = point(daily, intra, t, today)
        if p is None and t in seuls:
            p = point(*seuls[t], t, today)
        return p

    indices = []
    for nom, t, proxy in INDICES:
        p = pt(t)
        if not p:
            indices.append({"nom": nom, "ticker": t, "proxy": proxy, "erreur": "pas de cours"})
            continue
        ytd, serie = serie_ytd(p["journalier"], p["dernier"], today)
        indices.append({"nom": nom, "ticker": t, "proxy": proxy, "niveau": round(p["dernier"], 2),
                        "var_j": round((p["dernier"] / p["precedent"] - 1) * 100, 2),
                        "ytd": ytd, "serie_ytd": serie, "date": p["heure"]})
    autres = {}
    for k, t in AUTRES.items():
        p = pt(t)
        if p:
            p.pop("journalier")
            autres[k] = p
    return {"indices": indices, "autres": autres}
