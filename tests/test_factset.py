"""Tests du module FactSet : lecture de la phrase et cas de panne.
Aucun PDF FactSet n'est stocke ici (contenu protege, depot public) : extraits courts et faux PDF."""
import datetime as dt
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from sources import factset as fs  # noqa: E402

PHRASE = ("Valuation: The forward 12-month P/E ratio for the S&P 500 is 16.6. This P/E ratio is below the "
          "5-year average (19.7) and below the 10-year average (19.1). Earnings Scorecard: ... "
          "On December 10, the bottom-up target price for the S&P 500 was 9,045.40, which was 28.4% above "
          "the closing price of 7,046.57. ... will have a closing price of 9,045.40 in 12 months.")
CLOSES = {dt.date(2026, 12, 9): 7258.07, dt.date(2026, 12, 10): 7046.57, dt.date(2026, 12, 11): 7066.17}


def test_lecture_phrase_standard():
    r = fs.parse_text(PHRASE)
    assert r["statut"] == "ok"
    assert (r["pe"], r["moy5"], r["moy10"]) == (16.6, 19.7, 19.1)
    assert r["clotures_citees"] == [7046.57, 9045.40]


def test_ancienne_formulation():
    t = ("The forward 12-month P/E ratio is 17.1, which is below the 5-year average of 19.8 "
         "and below the 10-year average of 19.1.")
    r = fs.parse_text(t)
    assert (r["statut"], r["pe"], r["moy5"], r["moy10"]) == ("ok", 17.1, 19.8, 19.1)


def test_coupure_de_ligne_dans_la_phrase():
    r = fs.parse_text("The forward\n12-month P/E\nratio for the S&P 500\nis 18.2. This P/E ratio is above the\n"
                      "5-year average (17.9) and above the 10-year average (16.5).")
    assert (r["statut"], r["pe"]) == ("ok", 18.2)


def test_moyennes_absentes():
    r = fs.parse_text("The forward 12-month P/E ratio for the S&P 500 is 16.6. Earnings Scorecard...")
    assert r["statut"] == "ok" and r["pe"] == 16.6 and r["moy5"] is None and r["moy10"] is None


def test_phrase_reformulee_inconnue():
    r = fs.parse_text("Valuation: the index trades at 16.6 times next year's earnings.")
    assert r["statut"] == "illisible"


def test_valeurs_contradictoires():
    r = fs.parse_text("The forward 12-month P/E ratio for the S&P 500 is 16.6. ... "
                      "The forward 12-month P/E ratio for the S&P 500 is 18.9.")
    assert r["statut"] == "ambigu"


def test_texte_vide():
    assert fs.parse_text("")["statut"] == "illisible"


def test_date_du_cours_retrouvee():
    d, c, estimee = fs.date_du_cours(dt.date(2026, 12, 11), [7046.57, 9045.40], CLOSES)
    assert (d, c, estimee) == (dt.date(2026, 12, 10), 7046.57, False)


def test_date_du_cours_estimee_si_aucun_cours_ne_correspond():
    d, c, estimee = fs.date_du_cours(dt.date(2026, 12, 11), [9045.40], CLOSES)
    assert d == dt.date(2026, 12, 10) and estimee is True


def test_dates_candidates_s_arretent_a_la_derniere_edition():
    ds = fs.candidate_dates(dt.date(2026, 12, 15), after=dt.date(2026, 12, 11))
    assert ds == [dt.date(2026, 12, 15), dt.date(2026, 12, 14)]  # pas de week-end, pas avant le 11


# ---- faux serveur HTTP ----
class Resp:
    def __init__(self, code, content=b""):
        self.status_code, self.content = code, content


class FakeSession:
    def __init__(self, head_codes, get_resp=None):
        self.head_codes, self.get_resp, self.heads = head_codes, get_resp, []

    def head(self, url, **kw):
        self.heads.append(url)
        return Resp(self.head_codes.get(url, 404))

    def get(self, url, **kw):
        return self.get_resp


@pytest.fixture(autouse=True)
def sans_pause(monkeypatch):
    monkeypatch.setattr(fs, "PAUSE", 0)


def url(d):
    return fs.url_for(d)


def test_acces_refuse_arrete_tout(tmp_path):
    s = FakeSession({url(dt.date(2026, 12, 15)): 403})
    with pytest.raises(fs.AccesRefuse):
        fs.fetch(dt.date(2026, 12, 15), dt.date(2026, 12, 4), CLOSES, tmp_path, s)
    assert len(s.heads) == 1  # aucune autre tentative apres le refus


def test_pas_de_nouvelle_edition(tmp_path):
    res, msg = fs.fetch(dt.date(2026, 12, 15), dt.date(2026, 12, 11), CLOSES, tmp_path, FakeSession({}))
    assert res is None and msg == "pas de nouvelle edition"


def test_page_html_au_lieu_du_pdf(tmp_path):
    d = dt.date(2026, 12, 11)
    s = FakeSession({url(d): 200}, Resp(200, b"<!DOCTYPE html><html>maintenance</html>" * 5000))
    res, msg = fs.fetch(dt.date(2026, 12, 15), dt.date(2026, 12, 4), CLOSES, tmp_path, s)
    assert res is None and "pas un PDF" in msg


def test_pdf_tronque(tmp_path):
    d = dt.date(2026, 12, 11)
    s = FakeSession({url(d): 200}, Resp(200, b"%PDF-1.7\n" + b"0" * 500))
    res, msg = fs.fetch(dt.date(2026, 12, 15), dt.date(2026, 12, 4), CLOSES, tmp_path, s)
    assert res is None and "trop petit" in msg


def test_pdf_corrompu(tmp_path):
    d = dt.date(2026, 12, 11)
    s = FakeSession({url(d): 200}, Resp(200, b"%PDF-1.7\n" + b"\x00\xff garbage " * 20000))
    res, msg = fs.fetch(dt.date(2026, 12, 15), dt.date(2026, 12, 4), CLOSES, tmp_path, s)
    assert res is None and "lecture du PDF impossible" in msg
    assert not list(tmp_path.glob("*.pdf"))  # fichier temporaire supprime


def test_lecture_qui_bloque(tmp_path, monkeypatch):
    import subprocess
    def trop_long(*a, **kw):
        raise subprocess.TimeoutExpired(cmd="extract", timeout=fs.EXTRACT_TIMEOUT)
    monkeypatch.setattr(fs.subprocess, "run", trop_long)
    text, err = fs.extract_text(tmp_path / "x.pdf")
    assert text is None and "trop longue" in err


BON = {"pe": 16.6, "moy5": 19.7, "moy10": 19.1, "bpa_fwd": 424.49}


def test_controle_valeurs_normales():
    assert fs.controle(BON, {"pe": 17.5, "bpa_fwd": 420.0}) is None


@pytest.mark.parametrize("modif, attendu", [
    ({"pe": 166.0}, "hors de [8 ; 40]"),          # virgule mal lue (16.6 -> 166)
    ({"pe": 1.6}, "hors de [8 ; 40]"),
    ({"moy5": 197.0}, "moy5"),
    ({"pe": 21.0}, "saut"),                       # +26 % en une semaine
    ({"bpa_fwd": 500.0}, "BPA forward"),          # +18 % en une semaine
])
def test_controle_refuse_les_aberrations(modif, attendu):
    assert attendu in fs.controle({**BON, **modif}, {"pe": 16.6, "bpa_fwd": 424.49})
