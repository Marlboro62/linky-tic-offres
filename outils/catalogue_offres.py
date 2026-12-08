"""Catalogue des offres d'électricité : format, validation, fusion des contributions, assemblage.

Bibliothèque sans dépendance (Python 3.11+), partagée entre le dépôt public `linky-tic-offres` et l'add-on
Linky TIC (copie identique : linky_tic/app/linky_tic/catalogue_offres.py ; source : outils/catalogue_offres.py du dépôt).

Format d'un fichier fournisseur (le même que le prompt « Mode IA » de MyElectricalData) :

    {
      "provider_name": "EDF",
      "data_source": "…", "extraction_date": "AAAA-MM-JJ",
      "offers": [
        {"offer_name": "Tempo", "offer_type": "TEMPO", "valid_from": "2026-08-01", "valid_until": null,
         "power_variants": [{"power_kva": 6, "subscription_price": 15.8, "tempo_blue_hc": 0.1356, …}]}
      ]
    }
"""

from __future__ import annotations

import copy
import json
import re
import unicodedata
from datetime import date
from typing import Any

# Les 8 types d'offres et leurs champs de prix obligatoires (€/kWh TTC)
TYPES: dict[str, tuple[str, ...]] = {
    "BASE": ("base_price",),
    "HC_HP": ("hc_price", "hp_price"),
    "TEMPO": ("tempo_blue_hc", "tempo_blue_hp", "tempo_white_hc", "tempo_white_hp", "tempo_red_hc", "tempo_red_hp"),
    "EJP": ("ejp_normal", "ejp_peak"),
    "SEASONAL": ("hc_price_summer", "hp_price_summer", "hc_price_winter", "hp_price_winter"),
    "BASE_WEEKEND": ("base_price", "base_price_weekend"),
    "HC_WEEKEND": ("hc_price", "hp_price", "hc_price_weekend", "hp_price_weekend"),
    "HC_NUIT_WEEKEND": ("hc_price", "hp_price", "hc_price_weekend", "hp_price_weekend"),
}
# Champs facultatifs reconnus dans une variante
OPTIONNELS = ("peak_day_price",)
LIBELLES_TYPES = {
    "BASE": "Base", "HC_HP": "HC/HP", "TEMPO": "Tempo", "EJP": "EJP", "SEASONAL": "Saisonnier",
    "BASE_WEEKEND": "Base Week-end", "HC_WEEKEND": "HC Week-end", "HC_NUIT_WEEKEND": "HC Nuit & Week-end",
}
CHAMPS_OFFRE = ("offer_name", "offer_type", "valid_from", "valid_until", "special_conditions", "warning",
                "deprecated", "offer_url", "power_variants")
PRIX_MAX = 3.0  # €/kWh : au-delà, saisie très probablement fausse
ABONNEMENT_MAX = 500.0  # €/mois


def slug(nom: str) -> str:
    s = unicodedata.normalize("NFKD", nom).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-") or "fournisseur"


def _date(v: Any) -> date | None:
    if v in (None, ""):
        return None
    return date.fromisoformat(str(v)[:10])


def cle_offre(o: dict) -> tuple[str, str, str]:
    """Une grille est identifiée par son nom, son type et sa date de début."""
    return (str(o.get("offer_name", "")).strip().casefold(), str(o.get("offer_type", "")), str(o.get("valid_from") or ""))


def extraire_json(texte: str) -> Any:
    """JSON brut, ou premier bloc ```json … ``` d'un texte (réponse d'IA, corps d'issue GitHub)."""
    t = texte.strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", t, re.S)
    if m:
        t = m.group(1)
    elif not t.startswith("{"):
        debut, fin = t.find("{"), t.rfind("}")
        if debut < 0 or fin < debut:
            raise ValueError("aucun objet JSON trouvé")
        t = t[debut : fin + 1]
    return json.loads(t)


def valider(fichier: Any, *, fournisseur_attendu: str | None = None) -> tuple[list[str], list[str]]:
    """(erreurs, avertissements) d'un fichier fournisseur ou d'une contribution."""
    err: list[str] = []
    avert: list[str] = []
    if not isinstance(fichier, dict):
        return ["le JSON doit être un objet"], []
    nom = str(fichier.get("provider_name") or "").strip()
    if not nom:
        err.append("provider_name manquant")
    elif fournisseur_attendu and nom.casefold() != fournisseur_attendu.strip().casefold():
        err.append(f"provider_name « {nom} » au lieu de « {fournisseur_attendu} »")
    offres = fichier.get("offers")
    if not isinstance(offres, list):
        return err + ["offers doit être une liste"], avert
    vues: set[tuple] = set()
    for i, o in enumerate(offres):
        ou = f"offre {i + 1} ({o.get('offer_name', '?') if isinstance(o, dict) else '?'})"
        if not isinstance(o, dict):
            err.append(f"{ou} : doit être un objet")
            continue
        if not str(o.get("offer_name") or "").strip():
            err.append(f"{ou} : offer_name manquant")
        t = o.get("offer_type")
        if t not in TYPES:
            err.append(f"{ou} : offer_type « {t} » inconnu (types : {', '.join(TYPES)})")
            continue
        try:
            d1, d2 = _date(o.get("valid_from")), _date(o.get("valid_until"))
        except ValueError:
            err.append(f"{ou} : date invalide (format AAAA-MM-JJ)")
            continue
        if d1 and d2 and d2 < d1:
            err.append(f"{ou} : valid_until avant valid_from")
        k = cle_offre(o)
        if k in vues:
            err.append(f"{ou} : grille en double (même nom, type et valid_from)")
        vues.add(k)
        if o.get("warning"):
            avert.append(f"{ou} : {o['warning']}")
        variantes = o.get("power_variants")
        if not isinstance(variantes, list) or not variantes:
            if not o.get("deprecated"):
                err.append(f"{ou} : power_variants vide")
            continue
        puissances: set = set()
        for v in variantes:
            if not isinstance(v, dict):
                err.append(f"{ou} : variante invalide")
                continue
            kva = v.get("power_kva")
            ov = f"{ou}, {kva} kVA"
            if not isinstance(kva, (int, float)) or not 1 <= kva <= 250 or int(kva) != kva:
                err.append(f"{ou} : power_kva « {kva} » invalide")
                continue
            if kva in puissances:
                err.append(f"{ov} : puissance en double")
            puissances.add(kva)
            ab = v.get("subscription_price")
            if not isinstance(ab, (int, float)) or not 0 <= ab <= ABONNEMENT_MAX:
                err.append(f"{ov} : subscription_price manquant ou hors limites")
            for champ in TYPES[t]:
                p = v.get(champ)
                if not isinstance(p, (int, float)):
                    err.append(f"{ov} : {champ} manquant")
                elif not 0 < p <= PRIX_MAX:
                    err.append(f"{ov} : {champ} = {p} hors limites (€/kWh TTC)")
            inconnus = set(v) - {"power_kva", "subscription_price", *TYPES[t], *OPTIONNELS}
            if inconnus:
                avert.append(f"{ov} : champs ignorés {sorted(inconnus)}")
            for hc, hp in (("hc_price", "hp_price"), ("hc_price_summer", "hp_price_summer"),
                           ("hc_price_winter", "hp_price_winter"), ("tempo_blue_hc", "tempo_blue_hp"),
                           ("tempo_white_hc", "tempo_white_hp"), ("tempo_red_hc", "tempo_red_hp")):
                if isinstance(v.get(hc), (int, float)) and isinstance(v.get(hp), (int, float)) and v[hc] > v[hp]:
                    avert.append(f"{ov} : {hc} plus cher que {hp} (colonnes inversées ?)")
    return err, avert


def normaliser_offre(o: dict) -> dict:
    """Garde les seuls champs connus, arrondit les prix (6 décimales) et les abonnements (2), trie les puissances."""
    t = o["offer_type"]
    out = {k: o[k] for k in CHAMPS_OFFRE if k in o and k != "power_variants" and o[k] not in (None, "", False)}
    out["offer_name"] = str(o["offer_name"]).strip()
    out["valid_from"] = o.get("valid_from") or None
    out["valid_until"] = o.get("valid_until") or None
    variantes = []
    for v in o.get("power_variants") or []:
        n = {"power_kva": int(v["power_kva"]), "subscription_price": round(float(v["subscription_price"]), 2)}
        for champ in (*TYPES[t], *OPTIONNELS):
            if isinstance(v.get(champ), (int, float)):
                n[champ] = round(float(v[champ]), 6)
        variantes.append(n)
    out["power_variants"] = sorted(variantes, key=lambda v: v["power_kva"])
    return out


def trier_offres(offres: list[dict]) -> list[dict]:
    return sorted(offres, key=lambda o: (o["offer_name"].casefold(), o["offer_type"], o.get("valid_from") or ""))


def comparer(existant: dict | None, contribution: dict) -> list[dict]:
    """Ce que la contribution change : une ligne par offre (nouvelle, mise_a_jour, identique, fin)."""
    actuelles = {cle_offre(o): o for o in (existant or {}).get("offers", [])}
    resultat = []
    for o in contribution.get("offers", []):
        k = cle_offre(o)
        a = actuelles.get(k)
        libelle = f"{o.get('offer_name')} ({LIBELLES_TYPES.get(o.get('offer_type'), o.get('offer_type'))})"
        if o.get("deprecated") and not o.get("power_variants"):
            etat = "fin"
        elif a is None:
            etat = "nouvelle"
        elif normaliser_offre(a) == normaliser_offre(o):
            etat = "identique"
        else:
            etat = "mise_a_jour"
        resultat.append({"offre": libelle, "valid_from": o.get("valid_from"), "valid_until": o.get("valid_until"),
                         "puissances": len(o.get("power_variants") or []), "etat": etat})
    return resultat


def fusionner(existant: dict | None, contribution: dict) -> dict:
    """Applique une contribution validée au fichier du fournisseur.

    - grille nouvelle (nom + type + valid_from inconnus) : ajoutée ;
    - grille connue : remplacée ;
    - offre « deprecated » sans variantes : la grille ouverte de même nom et type reçoit sa valid_until.
    """
    res = copy.deepcopy(existant) if existant else {"provider_name": contribution["provider_name"], "offers": []}
    offres = {cle_offre(o): o for o in res.get("offers", [])}
    for o in contribution.get("offers", []):
        if o.get("deprecated") and not o.get("power_variants"):
            for a in offres.values():
                if a["offer_name"].casefold() == str(o["offer_name"]).strip().casefold() and a["offer_type"] == o["offer_type"] and not a.get("valid_until"):
                    a["valid_until"] = o.get("valid_until") or date.today().isoformat()
                    a["deprecated"] = True
            continue
        # Une nouvelle grille ferme la précédente grille ouverte de la même offre, la veille de son début
        if o.get("valid_from"):
            for a in offres.values():
                if (a["offer_name"].casefold() == str(o["offer_name"]).strip().casefold() and a["offer_type"] == o["offer_type"]
                        and not a.get("valid_until") and (a.get("valid_from") or "") < o["valid_from"]):
                    a["valid_until"] = date.fromordinal(date.fromisoformat(o["valid_from"]).toordinal() - 1).isoformat()
        offres[cle_offre(o)] = normaliser_offre(o)
    res["offers"] = trier_offres([normaliser_offre(o) for o in offres.values()])
    for k in ("data_source", "extraction_date"):
        if contribution.get(k):
            res[k] = contribution[k]
    return res


def assembler(fichiers: list[dict], genere_le: str) -> dict:
    """Catalogue complet (catalogue.json), lu par l'add-on."""
    fournisseurs = []
    for f in sorted(fichiers, key=lambda f: f["provider_name"].casefold()):
        fournisseurs.append({"provider_name": f["provider_name"], "slug": slug(f["provider_name"]),
                             "data_source": f.get("data_source"), "offers": trier_offres(f["offers"])})
    return {"version": 1, "genere_le": genere_le, "fournisseurs": fournisseurs}


def grilles(catalogue: dict, fournisseur: str, offre: str, type_: str, puissance: int) -> list[dict]:
    """Historique des grilles d'une offre pour une puissance, de la plus ancienne à la plus récente :
    [{"valid_from", "valid_until", "subscription_price", prix…}]."""
    out = []
    for f in catalogue.get("fournisseurs", []):
        if f["provider_name"].casefold() != fournisseur.casefold():
            continue
        for o in f["offers"]:
            if o["offer_name"].casefold() != offre.casefold() or o["offer_type"] != type_:
                continue
            for v in o["power_variants"]:
                if v["power_kva"] == puissance:
                    out.append({"valid_from": o.get("valid_from"), "valid_until": o.get("valid_until"), **v})
    return sorted(out, key=lambda g: g["valid_from"] or "")
