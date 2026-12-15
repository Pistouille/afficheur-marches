"""
PER forward 12 mois du S&P 500 d'apres FactSet Earnings Insight (rapport hebdomadaire public).

Phrase lue dans le PDF :
  « The forward 12-month P/E ratio for the S&P 500 is 16.6. This P/E ratio is below
    the 5-year average (19.7) and below the 10-year average (19.1). »
et, pour dater le P/E, le cours de cloture cite (« closing price of 7,046.57 »).

Dates distinguees :
  date_edition : jour de publication du rapport ;
  date_cours   : cloture sur laquelle FactSet a calcule le P/E (en general la veille) ;
  le PER « en direct » = prix actuel / BPA forward implicite (cloture citee / P/E publie).

Problemes geres (jamais de valeur inventee, jamais de contournement d'un refus d'acces) :
  - pas d'edition recente (vacances) : on remonte jusqu'a 28 jours ;
  - 403 / 429 : arret immediat, l'appelant garde la derniere bonne valeur ;
  - reponse 200 qui n'est pas un PDF (page HTML) : signature %PDF + taille minimale ;
  - PDF corrompu : pdfplumber puis pypdf en secours ;
  - lecture qui bloque : extraction dans un sous-processus limite a 60 s ;
  - texte vide ou phrase reformulee : plusieurs formulations, sinon statut « illisible » ;
  - plusieurs valeurs differentes : statut « ambigu » ;
  - valeurs aberrantes : controlees par l'appelant (bornes + saut maximal).
"""
import datetime as dt
import re
import subprocess
import sys
import time
from pathlib import Path

import requests

BASE = ("https://advantage.factset.com/hubfs/Website/Resources%20Section/Research%20Desk/"
        "Earnings%20Insight/EarningsInsight_{}.pdf")
UA = "afficheur-marches/1.0 (usage personnel, 1 requete par jour)"
PAUSE = 1.0
MIN_PDF_BYTES = 100_000
EXTRACT_TIMEOUT = 60

NUM = r"(\d{1,2}\.\d)"
# Formulations connues (FactSet varie legerement la phrase selon les annees)
RX_PE = [
    re.compile(r"forward\s+12[-\s]month\s+P/?E\s+ratio\s+(?:for\s+the\s+S&P\s*500\s+)?(?:is|was)\s+" + NUM, re.I),
    re.compile(r"S&P\s*500\s+is\s+trading\s+at\s+a\s+forward\s+12[-\s]month\s+P/?E\s+(?:ratio\s+)?of\s+" + NUM, re.I),
]
RX_AVG5 = re.compile(r"5[-\s]year\s+average\s*(?:of\s*)?\(?\s*" + NUM, re.I)
RX_AVG10 = re.compile(r"10[-\s]year\s+average\s*(?:of\s*)?\(?\s*" + NUM, re.I)
RX_CLOSE = re.compile(r"closing\s+price\s+of\s+(\d{1,2},?\d{3}\.\d{2})", re.I)


class AccesRefuse(Exception):
    """403/429 : on s'arrete sans contourner."""


def candidate_dates(today, after=None, days=28):
    """Jours ouvres du plus recent au plus ancien (on s'arrete a la premiere edition trouvee),
    sans remonter avant la derniere edition deja lue."""
    out = []
    for k in range(days + 1):
        d = today - dt.timedelta(days=k)
        if after and d <= after:
            break
        if d.weekday() < 5:
            out.append(d)
    return out


def url_for(d):
    return BASE.format(d.strftime("%m%d%y"))


def http_status(url, session):
    r = session.head(url, timeout=30, allow_redirects=True, headers={"User-Agent": UA})
    time.sleep(PAUSE)
    if r.status_code in (403, 429):
        raise AccesRefuse(f"{r.status_code} sur {url}")
    return r.status_code


def download(url, path, session):
    r = session.get(url, timeout=60, headers={"User-Agent": UA})
    time.sleep(PAUSE)
    if r.status_code in (403, 429):
        raise AccesRefuse(f"{r.status_code} sur {url}")
    if r.status_code != 200:
        return f"HTTP {r.status_code}"
    data = r.content
    if not data.startswith(b"%PDF"):
        return "la reponse n'est pas un PDF (page HTML ?)"
    if len(data) < MIN_PDF_BYTES:
        return f"PDF trop petit ({len(data)} octets), probablement tronque"
    Path(path).write_bytes(data)
    return None


def extract_text(path, max_pages=12):
    """Texte des premieres pages, dans un sous-processus limite en temps."""
    try:
        r = subprocess.run([sys.executable, __file__, "--extract", str(path), str(max_pages)],
                           capture_output=True, timeout=EXTRACT_TIMEOUT)
    except subprocess.TimeoutExpired:
        return None, f"lecture du PDF trop longue (> {EXTRACT_TIMEOUT} s)"
    if r.returncode != 0:
        return None, "lecture du PDF impossible : " + r.stderr.decode("utf-8", "replace").strip()[-200:]
    return r.stdout.decode("utf-8", "replace"), None


def _extract_main(path, max_pages):
    """Execute dans le sous-processus : pdfplumber, puis pypdf si echec."""
    text, errs = "", []
    try:
        import pdfplumber
        with pdfplumber.open(path) as p:
            text = "\n".join((pg.extract_text() or "") for pg in p.pages[:max_pages])
    except Exception as e:  # PDF corrompu, structure inattendue...
        errs.append(f"pdfplumber: {type(e).__name__}: {e}")
    if len(text.strip()) < 200:
        try:
            from pypdf import PdfReader
            rd = PdfReader(path)
            text = "\n".join((pg.extract_text() or "") for pg in rd.pages[:max_pages])
        except Exception as e:
            errs.append(f"pypdf: {type(e).__name__}: {e}")
    if len(text.strip()) < 200:
        sys.stderr.write("texte vide ou illisible. " + " | ".join(errs))
        sys.exit(2)
    sys.stdout.buffer.write(text.encode("utf-8"))


def parse_text(text):
    """Extrait P/E, moyennes et cloture citee. Fonction pure (testee par pytest)."""
    t = re.sub(r"\s+", " ", text.replace("’", "'"))
    pes, first = set(), None
    for rx in RX_PE:
        for m in rx.finditer(t):
            pes.add(m.group(1))
            first = first or m
    if not pes:
        return {"statut": "illisible", "detail": "phrase du P/E forward introuvable (formulation changee ?)"}
    phrase = t[first.start(): first.start() + 220]
    if len(pes) > 1:
        return {"statut": "ambigu", "detail": f"plusieurs P/E differents : {sorted(pes)}", "phrase": phrase}
    a5 = RX_AVG5.search(phrase)
    a10 = RX_AVG10.search(phrase)
    closes = {c.replace(",", "") for c in RX_CLOSE.findall(t)}
    return {
        "statut": "ok",
        "pe": float(pes.pop()),
        "moy5": float(a5.group(1)) if a5 else None,
        "moy10": float(a10.group(1)) if a10 else None,
        # plusieurs « closing price » possibles (dont l'objectif a 12 mois) : tri fait par date_du_cours
        "clotures_citees": sorted(float(c) for c in closes),
        "phrase": phrase,
    }


def date_du_cours(edition, clotures_citees, closes_by_date):
    """Date de la cloture utilisee par FactSet : celle dont le niveau correspond exactement a un
    cours cite dans le rapport. Sinon, jour de bourse precedant l'edition (signale comme estime)."""
    before = sorted((d for d in closes_by_date if d < edition), reverse=True)
    for d in before[:7]:
        for c in clotures_citees:
            if abs(closes_by_date[d] - c) < 0.05:
                return d, c, False
    if before:
        return before[0], closes_by_date[before[0]], True
    return None, cloture_citee, True


def controle(res, precedent=None):
    """Controles de vraisemblance. Renvoie un message d'erreur, ou None si tout est plausible.
    precedent : dernier resultat valide (pour refuser un saut brutal d'une edition a l'autre)."""
    if not 8 <= res["pe"] <= 40:
        return f"P/E forward {res['pe']} hors de [8 ; 40]"
    for k in ("moy5", "moy10"):
        if res.get(k) is not None and not 10 <= res[k] <= 40:
            return f"{k} = {res[k]} hors de [10 ; 40]"
    if precedent and precedent.get("pe"):
        saut = abs(res["pe"] / precedent["pe"] - 1)
        if saut > 0.15:
            return f"P/E {precedent['pe']} -> {res['pe']} (saut de {saut:.0%} en une edition)"
    if res.get("bpa_fwd") and precedent and precedent.get("bpa_fwd"):
        saut = abs(res["bpa_fwd"] / precedent["bpa_fwd"] - 1)
        if saut > 0.10:
            return f"BPA forward {precedent['bpa_fwd']} -> {res['bpa_fwd']} (saut de {saut:.0%})"
    return None


def fetch(today, derniere_edition, closes_by_date, workdir, session=None):
    """Cherche une edition plus recente que derniere_edition et la lit.
    Renvoie (resultat | None, message). None = rien de nouveau ou echec (l'appelant garde l'ancien)."""
    session = session or requests.Session()
    for d in candidate_dates(today, after=derniere_edition):
        url = url_for(d)
        code = http_status(url, session)  # peut lever AccesRefuse
        if code != 200:
            continue
        pdf = Path(workdir) / f"EarningsInsight_{d.strftime('%m%d%y')}.pdf"
        err = download(url, pdf, session)
        if err:
            return None, f"edition du {d} : {err}"
        try:
            text, err = extract_text(pdf)
        finally:
            pdf.unlink(missing_ok=True)
        if err:
            return None, f"edition du {d} : {err}"
        res = parse_text(text)
        if res["statut"] != "ok":
            return None, f"edition du {d} : {res['statut']} ({res.get('detail', '')})"
        dc, close, estimee = date_du_cours(d, res["clotures_citees"], closes_by_date)
        if not close:
            return None, f"edition du {d} : cours de cloture introuvable"
        res.update({"date_edition": d.isoformat(), "date_cours": dc.isoformat() if dc else None,
                    "date_cours_estimee": estimee, "cloture": close,
                    "bpa_fwd": round(close / res["pe"], 2), "source": url})
        return res, f"edition du {d} lue"
    return None, "pas de nouvelle edition"


if __name__ == "__main__" and len(sys.argv) >= 3 and sys.argv[1] == "--extract":
    _extract_main(sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 12)
