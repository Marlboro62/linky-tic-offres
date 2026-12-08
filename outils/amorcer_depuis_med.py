"""Amorçage unique du catalogue depuis le catalogue public de MyElectricalData.

    python outils/amorcer_depuis_med.py offres_med.json fournisseurs_med.json

Entrées : réponses de https://www.v2.myelectricaldata.fr/api/energy/offers?include_history=true
et https://www.v2.myelectricaldata.fr/api/energy/providers (publiques, sans identifiants).
Les grilles de MyElectricalData sont des lignes (une par puissance) : elles sont regroupées par
fournisseur, nom, type et période de validité. Les dates UTC deviennent des dates de Paris.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent))
from catalogue_offres import OPTIONNELS, TYPES, cle_offre, normaliser_offre, slug, trier_offres, valider  # noqa: E402

PARIS = ZoneInfo("Europe/Paris")
RACINE = Path(__file__).resolve().parent.parent


def jour(v: str | None) -> str | None:
    if not v:
        return None
    return datetime.fromisoformat(v).astimezone(PARIS).date().isoformat()


def main(chemin_offres: str, chemin_fournisseurs: str) -> None:
    offres = json.loads(Path(chemin_offres).read_text(encoding="utf-8"))["data"]
    noms = {f["id"]: f["name"] for f in json.loads(Path(chemin_fournisseurs).read_text(encoding="utf-8"))["data"]}
    groupes: dict[tuple, dict] = {}
    for l in offres:
        t = l["offer_type"]
        if t not in TYPES or l.get("power_kva") is None or l["provider_id"] not in noms:
            continue
        cle = (noms[l["provider_id"]], l["name"].strip(), t, jour(l.get("valid_from")), jour(l.get("valid_to")))
        g = groupes.setdefault(cle, {"offer_name": cle[1], "offer_type": t, "valid_from": cle[3], "valid_until": cle[4],
                                     "power_variants": {}, "offer_url": l.get("offer_url")})
        kva = int(l["power_kva"])
        if kva in g["power_variants"]:
            continue  # doublon de la base d'origine : la première ligne est gardée
        v = {"power_kva": kva, "subscription_price": float(l["subscription_price"])}
        complet = True
        for champ in (*TYPES[t], *OPTIONNELS):
            if l.get(champ) is not None:
                v[champ] = float(l[champ])
            elif champ in TYPES[t]:
                complet = False
        if complet:
            g["power_variants"][kva] = v
    par_fournisseur: dict[str, list] = defaultdict(list)
    for (fournisseur, *_), g in groupes.items():
        if not g["power_variants"]:
            continue
        g["power_variants"] = list(g["power_variants"].values())
        if not g["offer_url"]:
            del g["offer_url"]
        par_fournisseur[fournisseur].append(normaliser_offre(g))
    # Doublons de la base d'origine (même nom, type et début, fins différentes) : la grille encore ouverte,
    # sinon celle qui finit le plus tard, est gardée
    for fournisseur, liste in par_fournisseur.items():
        retenues: dict = {}
        for o in liste:
            k = cle_offre(o)
            a = retenues.get(k)
            if a is None or (a.get("valid_until") and (not o.get("valid_until") or o["valid_until"] > a["valid_until"])):
                retenues[k] = o
        par_fournisseur[fournisseur] = list(retenues.values())
    dossier = RACINE / "fournisseurs"
    aujourd_hui = datetime.now(PARIS).date().isoformat()
    for fournisseur, liste in sorted(par_fournisseur.items()):
        fichier = {
            "provider_name": fournisseur,
            "data_source": "Amorçage depuis le catalogue communautaire public de MyElectricalData (myelectricaldata.fr)",
            "extraction_date": aujourd_hui,
            "offers": trier_offres(liste),
        }
        err, _ = valider(fichier)
        if err:
            raise SystemExit(f"{fournisseur} : {err}")
        (dossier / f"{slug(fournisseur)}.json").write_text(json.dumps(fichier, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"{fournisseur} : {len(fichier['offers'])} grilles")


if __name__ == "__main__":
    main(*sys.argv[1:3])
