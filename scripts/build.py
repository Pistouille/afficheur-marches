"""
Produit data/marches.json pour l'afficheur (page Marches).

  python scripts/build.py          run rapide (toutes les 15 min) : cours Yahoo ;
  python scripts/build.py --lent   run quotidien : en plus FRED, Bund, OAT, FactSet.

Principe : ne jamais afficher de chiffre faux.
  - chaque valeur passe des controles de vraisemblance ; sinon on garde la derniere bonne
    (data/derniere_valeur_ok.json) avec etat "ancien" ;
  - data/manuel.json remplace une source si un champ y est rempli ;
  - data/etat_sources.json compte les echecs consecutifs ; data/alertes.json liste les sources
    en panne depuis 2 runs (lu par scripts/alertes.py qui ouvre/ferme les issues GitHub).
"""
import argparse
import copy
import datetime as dt
import json
import os
import sys
import tempfile
import traceback
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from sources import factset, macro, yahoo  # noqa: E402

PARIS = ZoneInfo("Europe/Paris")
TAILLE_MAX = 8 * 1024
DEVISE = {"^GSPC": "USD", "EUNK.DE": "EUR", "IEMA.L": "USD"}


def charger(nom, defaut):
    p = DATA / nom
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return copy.deepcopy(defaut)


def ecrire(nom, obj, compact=False):
    txt = json.dumps(obj, ensure_ascii=False, separators=(",", ":") if compact else None,
                     indent=None if compact else 1)
    (DATA / nom).write_text(txt + "\n", encoding="utf-8")
    return txt


def charger_env():
    env = ROOT / ".env"  # en local seulement ; sur GitHub ce sont des secrets
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


class Run:
    def __init__(self, maintenant):
        self.maintenant = maintenant
        self.ok = charger("derniere_valeur_ok.json", {})
        self.etat = charger("etat_sources.json", {})
        self.journal = []

    def succes(self, source):
        self.etat[source] = {"echecs": 0, "message": "", "depuis": None}

    def echec(self, source, message):
        e = self.etat.get(source) or {"echecs": 0, "depuis": None}
        e["echecs"] += 1
        e["message"] = message[:300]
        e["depuis"] = e.get("depuis") or self.maintenant.isoformat(timespec="minutes")
        self.etat[source] = e
        self.journal.append(f"ECHEC {source} : {message}")

    def valider(self, cle, valeur, erreur, source):
        """valeur controlee (erreur = None) -> etat ok et memorisee ; sinon derniere bonne en 'ancien'."""
        if erreur is None and valeur is not None:
            v = {**valeur, "etat": "ok"}
            self.ok[cle] = v
            return v
        if erreur:
            self.echec(source, f"{cle} : {erreur}")
        ancien = self.ok.get(cle)
        if ancien:
            return {**ancien, "etat": "ancien"}
        return {"etat": "erreur"}


def borne(x, lo, hi, nom):
    if x is None:
        return f"{nom} absent"
    if not lo <= x <= hi:
        return f"{nom} = {x} hors de [{lo} ; {hi}]"
    return None


# ------------------------------------------------------------------ blocs
def bloc_marches(run, today):
    """Yahoo : indices, US 10 ans, volatilite, devises et matieres. Renvoie aussi le cours du S&P."""
    try:
        y = yahoo.collecter(today)
        run.succes("yahoo")
    except Exception as e:
        run.echec("yahoo", f"{type(e).__name__}: {e}")
        y = {"indices": [{"nom": n} for n, _, _ in yahoo.INDICES], "autres": {}}

    indices = []
    for x in y["indices"]:
        err = x.get("erreur") or borne(x.get("var_j"), -15, 15, "variation du jour") \
            or borne(x.get("ytd"), -80, 200, "YTD") or (None if x.get("niveau", 0) > 0 else "niveau <= 0")
        if not err and len(x.get("serie_ytd") or []) < 2:
            err = "serie YTD vide"
        v = {k: x.get(k) for k in ("nom", "niveau", "var_j", "ytd", "serie_ytd", "date", "proxy")}
        v["devise"] = DEVISE.get(x.get("ticker"), "")  # perfs dans la devise de cotation
        indices.append({**run.valider(f"indice:{x['nom']}", None if err else v, err, f"yahoo:{x.get('ticker', x['nom'])}"),
                        "nom": x["nom"]})

    a = y["autres"]

    def var_pct(k, lo, hi, nd=2):
        p = a.get(k)
        if not p:
            return run.valider(k, None, "pas de cours", f"yahoo:{yahoo.AUTRES[k]}")
        v = {"niveau": round(p["dernier"], nd), "var_pct": round((p["dernier"] / p["precedent"] - 1) * 100, 2),
             "date": p["heure"]}
        err = borne(v["niveau"], lo, hi, k) or borne(v["var_pct"], -25, 25, f"variation {k}")
        return run.valider(k, v, err, f"yahoo:{yahoo.AUTRES[k]}")

    p = a.get("us10")
    if p:
        v = {"niveau": round(p["dernier"], 3), "var_pb": round((p["dernier"] - p["precedent"]) * 100), "date": p["heure"]}
        us10 = run.valider("us10", v, borne(v["niveau"], -1, 15, "US 10 ans") or borne(v["var_pb"], -60, 60, "var US 10 ans"), "yahoo:^TNX")
    else:
        us10 = run.valider("us10", None, "pas de cours", "yahoo:^TNX")

    spx = next((x for x in y["indices"] if x.get("ticker") == "^GSPC" and x.get("niveau")), None)
    return {
        "indices": indices,
        "us10": us10,
        "vol": {"vix": var_pct("vix", 5, 150, 1), "move": var_pct("move", 20, 400, 0)},
        "devises": {"eurusd": var_pct("eurusd", 0.5, 2.0, 4), "brent": var_pct("brent", 10, 300, 1),
                    "or": var_pct("or", 500, 20000, 0)},
    }, (spx["niveau"], spx["date"]) if spx else (None, None)


def bloc_taux_eur(run, lent, today):
    if not lent and "bund10" in run.ok:  # sources quotidiennes : reprises telles quelles entre deux runs lents
        return {k: {**run.ok[k], "etat": "ok"} for k in ("bund10", "oat10", "oat_bund_pb") if k in run.ok}
    res = {}
    try:
        b = macro.bund10()
        run.succes("bundesbank")
    except Exception as e:
        run.echec("bundesbank", f"{type(e).__name__}: {e}")
        b = []
    try:
        o = macro.oat10()
        run.succes("webstat")
    except Exception as e:
        run.echec("webstat", f"{type(e).__name__}: {e}")
        o = []

    def taux(cle, serie, source):
        if len(serie) < 2:
            return run.valider(cle, None, "moins de 2 observations", source)
        (d0, v0), (d1, v1) = serie[-2], serie[-1]
        v = {"niveau": v1, "var_pb": round((v1 - v0) * 100), "date": d1}
        if d1 < today.isoformat():
            v["note"] = "donnee quotidienne de la veille"
        return run.valider(cle, v, borne(v1, -1, 15, cle) or borne(v["var_pb"], -60, 60, f"var {cle}"), source)

    res["bund10"] = taux("bund10", b, "bundesbank")
    res["oat10"] = taux("oat10", o, "webstat")
    communs = sorted(set(dict(b)) & set(dict(o)))
    if len(communs) >= 2:
        bd, od = dict(b), dict(o)
        e1 = round((od[communs[-1]] - bd[communs[-1]]) * 100)
        e0 = round((od[communs[-2]] - bd[communs[-2]]) * 100)
        v = {"niveau": e1, "var_pb": e1 - e0, "date": communs[-1]}
        res["oat_bund_pb"] = run.valider("oat_bund_pb", v, borne(e1, -100, 500, "ecart OAT-Bund"), "webstat")
    else:
        res["oat_bund_pb"] = run.valider("oat_bund_pb", None, "pas de date commune Bund/OAT", "webstat")
    return res


def bloc_eco_us(run, lent):
    if not lent and "eco_us" in run.ok:
        return {**run.ok["eco_us"], "etat": "ok"}
    try:
        v, notes = macro.eco_us()
        run.succes("fred")
    except Exception as e:
        return run.valider("eco_us", None, f"{type(e).__name__}: {e}", "fred")
    err = borne(v["chomage"], 2, 15, "chomage") or borne(v["nfp_k"], -2000, 2000, "NFP")
    for k in ("cpi", "core"):
        if v[k] is not None:
            err = err or borne(v[k], -3, 15, k)
    if notes:
        v["notes"] = notes  # trou de donnees (ex. octobre 2025) : valeur nulle, l'ecran affiche « - »
    return run.valider("eco_us", v, err, "fred")


def bloc_per(run, lent, today, spx, spx_date, closes):
    """PER forward 12 mois : FactSet (hebdo) pour le BPA forward implicite et les moyennes,
    puis PER en direct = cours actuel du S&P 500 / BPA forward."""
    fs_prev = run.ok.get("factset")
    if lent or not fs_prev:
        derniere = dt.date.fromisoformat(fs_prev["date_edition"]) if fs_prev else None
        try:
            with tempfile.TemporaryDirectory() as tmp:
                res, msg = factset.fetch(today, derniere, closes, tmp)
            run.journal.append(f"factset : {msg}")
            if res:
                err = factset.controle(res, fs_prev)
                if err:
                    run.echec("factset", err)
                else:
                    run.ok["factset"] = {k: res[k] for k in ("pe", "moy5", "moy10", "bpa_fwd", "cloture", "date_cours",
                                                             "date_cours_estimee", "date_edition", "source", "phrase")}
                    # moyennes absentes dans la phrase : on garde les precedentes (elles bougent peu)
                    for k in ("moy5", "moy10"):
                        if run.ok["factset"][k] is None and fs_prev:
                            run.ok["factset"][k] = fs_prev.get(k)
                    run.succes("factset")
            elif msg != "pas de nouvelle edition":
                run.echec("factset", msg)
            else:
                run.succes("factset")
        except factset.AccesRefuse as e:
            run.echec("factset", f"acces refuse ({e}) : arret sans contournement")
        except Exception as e:
            run.echec("factset", f"{type(e).__name__}: {e}")

    f = dict(run.ok.get("factset") or {})
    manuel = charger("manuel.json", {}).get("per") or {}
    if manuel:  # surcharge a la main (ex. BPA forward corrige depuis l'appli GitHub)
        f.update({k: v for k, v in manuel.items() if v not in (None, "")})
        f["manuel"] = True
    if not f.get("bpa_fwd") or not spx:
        return {"etat": "erreur"}
    v = {"type": "forward 12 mois", "valeur": round(spx / f["bpa_fwd"], 1), "date": spx_date,
         "pe_factset": f.get("pe"), "moy5": f.get("moy5"), "moy10": f.get("moy10"), "bpa_fwd": f["bpa_fwd"],
         "date_edition": f.get("date_edition"), "date_cours": f.get("date_cours"),
         "date_cours_estimee": f.get("date_cours_estimee"), "manuel": f.get("manuel", False)}
    err = borne(v["valeur"], 8, 50, "PER") or borne(v["moy5"], 10, 40, "moy5") or borne(v["moy10"], 10, 40, "moy10")
    out = run.valider("per", v, err, "per")
    age = (today - dt.date.fromisoformat(v["date_edition"])).days if v.get("date_edition") else 999
    if out["etat"] == "ok" and age > 10:
        out["etat"] = "ancien"  # pas de nouvelle edition FactSet depuis plus de 10 jours
    if age > 21:
        run.echec("factset_fraicheur", f"derniere edition FactSet lue : {v.get('date_edition')} ({age} jours)")
    else:
        run.succes("factset_fraicheur")
    return out


def surcharges(out):
    """data/manuel.json : un champ rempli remplace la source (hors PER, traite a part)."""
    man = charger("manuel.json", {})
    for bloc, champs in man.items():
        if bloc in ("per", "_aide") or not isinstance(champs, dict):
            continue
        cible = out
        for part in bloc.split("."):
            cible = cible.setdefault(part, {})
        for k, v in champs.items():
            if v not in (None, ""):
                cible[k] = v
                cible["manuel"] = True


# ------------------------------------------------------------------ principal
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lent", action="store_true", help="interroge aussi les sources quotidiennes")
    args = ap.parse_args()
    charger_env()
    DATA.mkdir(exist_ok=True)
    maintenant = dt.datetime.now(PARIS).replace(second=0, microsecond=0)
    today = maintenant.date()
    run = Run(maintenant)

    marches, (spx, spx_date) = bloc_marches(run, today)
    closes = {}
    try:  # historique de clotures pour dater le P/E FactSet
        import yfinance as yf
        h = yf.Ticker("^GSPC").history(period="1mo")["Close"]
        closes = {d.date(): float(v) for d, v in h.items()}
    except Exception as e:
        run.journal.append(f"historique S&P indisponible : {e}")

    out = {
        "genere": maintenant.isoformat(),
        "indices": marches["indices"],
        "taux": {"us10": marches["us10"], **bloc_taux_eur(run, args.lent, today)},
        "vol": marches["vol"],
        "devises": marches["devises"],
        "eco_us": bloc_eco_us(run, args.lent),
        "per": bloc_per(run, args.lent, today, spx, spx_date, closes),
    }
    surcharges(out)

    # taille : < 8 Ko pour l'ESP32 ; on raccourcit les series si besoin
    txt = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
    for n in (45, 30):
        if len(txt.encode()) <= TAILLE_MAX:
            break
        for x in out["indices"]:
            s = x.get("serie_ytd") or []
            if len(s) > n:
                x["serie_ytd"] = [s[round(k * (len(s) - 1) / (n - 1))] for k in range(n)]
        txt = json.dumps(out, ensure_ascii=False, separators=(",", ":"))

    # n'ecrit marches.json que si une donnee a change (sinon pas de commit inutile)
    ancien = charger("marches.json", {})
    sans_date = lambda d: {k: v for k, v in d.items() if k != "genere"}  # noqa: E731
    if sans_date(ancien) != sans_date(json.loads(txt)):
        ecrire("marches.json", out, compact=True)
        run.journal.append(f"marches.json ecrit ({len(txt.encode())} octets)")
    else:
        run.journal.append("aucune donnee changee")
    ecrire("derniere_valeur_ok.json", run.ok)
    ecrire("etat_sources.json", run.etat)
    alertes = [{"source": s, "message": e["message"], "depuis": e["depuis"], "echecs": e["echecs"]}
               for s, e in sorted(run.etat.items()) if e.get("echecs", 0) >= 2]
    ecrire("alertes.json", alertes)
    for line in run.journal:
        print(line)
    print(f"{len(alertes)} alerte(s)")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
