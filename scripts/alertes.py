"""Ouvre / met a jour / ferme les issues « Source en panne » d'apres data/alertes.json.
Une issue ouverte envoie un mail au proprietaire du depot. Utilise GITHUB_TOKEN (workflow)."""
import json
import os
import sys
from pathlib import Path

import requests

LABEL = "alerte-source"
TITRE = "⚠️ Source en panne : {}"


def main():
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        print("GITHUB_TOKEN / GITHUB_REPOSITORY absents : alertes non publiees (run local ?)")
        return
    api = f"https://api.github.com/repos/{repo}"
    h = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    alertes = json.loads((Path(__file__).resolve().parents[1] / "data" / "alertes.json").read_text(encoding="utf-8"))
    voulues = {TITRE.format(a["source"]): a for a in alertes}

    ouvertes = requests.get(f"{api}/issues", headers=h, params={"labels": LABEL, "state": "open", "per_page": 100},
                            timeout=30).json()
    if not isinstance(ouvertes, list):
        print("lecture des issues impossible :", ouvertes)
        sys.exit(1)
    par_titre = {i["title"]: i for i in ouvertes}

    for titre, a in voulues.items():
        corps = (f"La source **{a['source']}** echoue depuis {a['depuis']} ({a['echecs']} runs de suite).\n\n"
                 f"Dernier message : `{a['message']}`\n\n"
                 "L'ecran affiche la derniere bonne valeur, en gris avec sa date.\n"
                 "Pour corriger a la main : modifier `data/manuel.json` (voir README).\n"
                 "Cette issue se fermera seule quand la source refonctionnera.")
        if titre in par_titre:
            requests.patch(f"{api}/issues/{par_titre[titre]['number']}", headers=h, json={"body": corps}, timeout=30)
            print("issue mise a jour :", titre)
        else:
            requests.post(f"{api}/issues", headers=h, json={"title": titre, "body": corps, "labels": [LABEL]},
                          timeout=30)
            print("issue ouverte :", titre)
    for titre, i in par_titre.items():
        if titre not in voulues:
            requests.post(f"{api}/issues/{i['number']}/comments", headers=h,
                          json={"body": "La source refonctionne : fermeture automatique."}, timeout=30)
            requests.patch(f"{api}/issues/{i['number']}", headers=h, json={"state": "closed"}, timeout=30)
            print("issue fermee :", titre)


if __name__ == "__main__":
    main()
