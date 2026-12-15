"""Tests des controles, de la derniere bonne valeur et des calculs economiques (sans reseau)."""
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build  # noqa: E402
from sources import macro  # noqa: E402

# Extrait de reponse FRED (CPIAUCNS, indices non desaisonnalises) avec le trou d'octobre 2025
CPI = {"2025-09": 324.800, "2025-11": 324.122, "2026-09": 336.940, "2026-10": 337.511, "2026-11": 336.040}


def test_glissement_annuel():
    assert macro.glissement(CPI, "2026-11") == 3.7
    assert macro.glissement(CPI, "2026-09") == 3.7


def test_glissement_octobre_2026_indisponible():
    assert macro.glissement(CPI, "2026-10") is None


def test_bornes():
    assert build.borne(4.0, 2, 15, "chomage") is None
    assert "hors" in build.borne(40.0, 2, 15, "chomage")
    assert "absent" in build.borne(None, 2, 15, "chomage")


def run_vide(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "DATA", tmp_path)
    return build.Run(dt.datetime(2026, 12, 15, 17, 0))


def test_valeur_valide_memorisee(tmp_path, monkeypatch):
    r = run_vide(tmp_path, monkeypatch)
    v = r.valider("vix", {"niveau": 25.2}, None, "yahoo:^VIX")
    assert v["etat"] == "ok" and r.ok["vix"]["niveau"] == 25.2


def test_valeur_aberrante_remplacee_par_la_derniere_bonne(tmp_path, monkeypatch):
    r = run_vide(tmp_path, monkeypatch)
    r.valider("vix", {"niveau": 25.2, "date": "2026-12-15T16:00"}, None, "yahoo:^VIX")
    v = r.valider("vix", {"niveau": 2520.0}, "vix = 2520 hors de [5 ; 150]", "yahoo:^VIX")
    assert v == {"niveau": 25.2, "date": "2026-12-15T16:00", "etat": "ancien"}
    assert r.etat["yahoo:^VIX"]["echecs"] == 1


def test_sans_historique_etat_erreur(tmp_path, monkeypatch):
    r = run_vide(tmp_path, monkeypatch)
    assert r.valider("move", None, "pas de cours", "yahoo:^MOVE") == {"etat": "erreur"}


def test_alerte_apres_deux_echecs(tmp_path, monkeypatch):
    r = run_vide(tmp_path, monkeypatch)
    r.echec("fred", "timeout")
    r.echec("fred", "timeout")
    assert r.etat["fred"]["echecs"] == 2
    r.succes("fred")
    assert r.etat["fred"]["echecs"] == 0


def test_ytd_repart_a_zero_au_nouvel_an():
    import pandas as pd
    from sources import yahoo
    j = pd.Series([100.0, 101.0, 102.0], index=pd.to_datetime(["2026-12-29", "2026-12-30", "2026-12-31"]))
    # 1er janvier (ferie) : dernier cours = cloture du 31/12 -> YTD 0 et courbe plate a 2 points
    ytd, serie = yahoo.serie_ytd(j, 102.0, dt.date(2027, 1, 1))
    assert ytd == 0.0 and serie == [0.0, 0.0]
    # 4 janvier : premiere seance de 2027, base = cloture du 31/12/2026
    j2 = pd.concat([j, pd.Series([104.04], index=pd.to_datetime(["2027-01-04"]))])
    ytd, serie = yahoo.serie_ytd(j2, 104.04, dt.date(2027, 1, 4))
    assert ytd == 2.0 and serie[0] == 0.0 and serie[-1] == 2.0
