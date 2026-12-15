"""Sources lentes (une fois par jour) : FRED (economie US), Bundesbank (Bund 10 ans),
Banque de France Webstat (TEC10 = OAT 10 ans)."""
import csv
import io
import os

import requests

UA = {"User-Agent": "afficheur-marches/1.0"}


# ---------------------------------------------------------------- FRED
def fred_series(series_id):
    """{ 'AAAA-MM': valeur } ; API avec cle si FRED_API_KEY est defini, sinon CSV public."""
    key = os.environ.get("FRED_API_KEY")
    if key:
        r = requests.get("https://api.stlouisfed.org/fred/series/observations", timeout=30, headers=UA,
                         params={"series_id": series_id, "api_key": key, "file_type": "json",
                                 "observation_start": "2015-01-01"})
        r.raise_for_status()
        obs = [(o["date"], o["value"]) for o in r.json()["observations"]]
    else:
        r = requests.get("https://fred.stlouisfed.org/graph/fredgraph.csv", params={"id": series_id},
                         timeout=30, headers=UA)
        r.raise_for_status()
        obs = list(csv.reader(io.StringIO(r.text)))[1:]
    return {d[:7]: float(v) for d, v in obs if v not in ("", ".")}


def glissement(serie, mois):
    """Variation sur un an en %, ou None si le meme mois de l'annee precedente manque
    (ex. octobre 2025, non publie a cause du shutdown)."""
    an_prec = f"{int(mois[:4]) - 1}{mois[4:]}"
    if mois not in serie or an_prec not in serie:
        return None
    return round((serie[mois] / serie[an_prec] - 1) * 100, 1)


def eco_us():
    u, p = fred_series("UNRATE"), fred_series("PAYEMS")
    cpi, core = fred_series("CPIAUCNS"), fred_series("CPILFENS")
    mois = max(u)  # dernier mois publie pour le chomage (publie avec les NFP)
    mois_prec = max(m for m in p if m < mois)
    res = {"mois": mois, "chomage": u[mois],
           "nfp_k": round(p[mois] - p[mois_prec]) if mois in p else None,
           "cpi": glissement(cpi, max(cpi)), "core": glissement(core, max(core)),
           "mois_cpi": max(cpi)}
    notes = []
    if res["cpi"] is None:
        notes.append(f"glissement CPI {res['mois_cpi']} indisponible (mois de l'annee precedente absent)")
    if res["core"] is None:
        notes.append(f"glissement core {max(core)} indisponible")
    return res, notes


# ---------------------------------------------------------------- Taux europeens
def bund10():
    """Rendement 10 ans des titres federaux allemands (Bundesbank, quotidien). [(date, taux)] recents."""
    url = ("https://api.statistiken.bundesbank.de/rest/data/BBSIS/"
           "D.I.ZST.ZI.EUR.S1311.B.A604.R10XX.R.A.A._Z._Z.A")
    r = requests.get(url, params={"lastNObservations": 15, "format": "csv"}, timeout=30,
                     headers={**UA, "Accept": "text/csv"})
    r.raise_for_status()
    out = []
    for line in r.text.splitlines():
        parts = line.split(";")
        if len(parts) >= 2 and parts[0][:4].isdigit() and parts[1] not in (".", ""):
            out.append((parts[0], float(parts[1].replace(",", "."))))
    return sorted(out)


def oat10():
    """TEC10 (taux de l'echeance constante 10 ans, Banque de France, quotidien). Cle Webstat requise."""
    key = os.environ.get("BDF_API_KEY")
    if not key:
        raise RuntimeError("BDF_API_KEY absente")
    r = requests.get("https://webstat.banque-france.fr/api/explore/v2.1/catalog/datasets/observations/records",
                     params={"where": 'series_key="FM.D.FR.EUR.FR2.BB.FRMOYTEC10.HSTA"',
                             "order_by": "time_period_end desc", "limit": 15,
                             "select": "time_period,obs_value"},
                     headers={**UA, "Authorization": f"Apikey {key}"}, timeout=30)
    r.raise_for_status()
    res = r.json().get("results", [])
    if not res:
        raise RuntimeError("Webstat : aucune donnee (cle invalide ?)")
    return sorted((x["time_period"], float(x["obs_value"])) for x in res if x.get("obs_value") is not None)
