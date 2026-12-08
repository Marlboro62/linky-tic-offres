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

# Les 9 types d'offres et leurs champs de prix obligatoires (€/kWh TTC). Les 8 premiers sont ceux de
# MyElectricalData ; FLEX est propre à ce catalogue (MyElectricalData range l'option Flex en SEASONAL).
TYPES: dict[str, tuple[str, ...]] = {
    "BASE": ("base_price",),
    "HC_HP": ("hc_price", "hp_price"),
    "TEMPO": ("tempo_blue_hc", "tempo_blue_hp", "tempo_white_hc", "tempo_white_hp", "tempo_red_hc", "tempo_red_hp"),
    "EJP": ("ejp_normal", "ejp_peak"),
    "SEASONAL": ("hc_price_summer", "hp_price_summer", "hc_price_winter", "hp_price_winter"),
    "BASE_WEEKEND": ("base_price", "base_price_weekend"),
    "HC_WEEKEND": ("hc_price", "hp_price", "hc_price_weekend", "hp_price_weekend"),
    "HC_NUIT_WEEKEND": ("hc_price", "hp_price", "hc_price_weekend", "hp_price_weekend"),
    # Option Flex d'EDF : catégorie fixée au jour le jour (comme Tempo), pas par saison
    "FLEX": ("flex_normal_hc", "flex_normal_hp", "flex_sobriete_hc", "flex_sobriete_hp", "flex_bonus_hc", "flex_bonus_hp"),
}
# Champs facultatifs reconnus dans une variante
OPTIONNELS = ("peak_day_price",)
LIBELLES_TYPES = {
    "BASE": "Base", "HC_HP": "HC/HP", "TEMPO": "Tempo", "EJP": "EJP", "SEASONAL": "Saisonnier",
    "BASE_WEEKEND": "Base Week-end", "HC_WEEKEND": "HC Week-end", "HC_NUIT_WEEKEND": "HC Nuit & Week-end",
    "FLEX": "Flex",
}
CHAMPS_OFFRE = ("offer_name", "offer_type", "valid_from", "valid_until", "special_conditions", "warning",
                "deprecated", "offer_url", "source", "power_variants")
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


_PAR_PUISSANCE = re.compile(r"^(offre \d+ \(.*?\)), (\d+) kVA : (.*)$", re.S)


def regrouper(messages: list[str]) -> list[str]:
    """Un même message répété pour plusieurs puissances d'une offre devient une seule ligne :
    « offre 5 (Zen Estival), 3, 6, 9 … 36 kVA (9 puissances) : champs ignorés … »."""
    groupes: dict[tuple[str, str], list[str]] = {}
    ordre: list[tuple[str, str] | str] = []
    for m in messages:
        r = _PAR_PUISSANCE.match(m)
        if not r:
            ordre.append(m)
            continue
        cle = (r.group(1), r.group(3))
        if cle not in groupes:
            groupes[cle] = []
            ordre.append(cle)
        groupes[cle].append(r.group(2))
    out = []
    for e in ordre:
        if isinstance(e, str):
            out.append(e)
            continue
        kvas = groupes[e]
        quoi = f"{kvas[0]} kVA" if len(kvas) == 1 else f"{', '.join(kvas)} kVA ({len(kvas)} puissances)"
        out.append(f"{e[0]}, {quoi} : {e[1]}")
    return out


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
        avert += _type_et_nom(ou, str(o.get("offer_name") or ""), t)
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
                           ("tempo_white_hc", "tempo_white_hp"), ("tempo_red_hc", "tempo_red_hp"),
                           ("flex_normal_hc", "flex_normal_hp"), ("flex_sobriete_hc", "flex_sobriete_hp"),
                           ("flex_bonus_hc", "flex_bonus_hp")):
                if isinstance(v.get(hc), (int, float)) and isinstance(v.get(hp), (int, float)) and v[hc] > v[hp]:
                    avert.append(f"{ov} : {hc} plus cher que {hp} (colonnes inversées ?)")
        avert += _incoherences(ou, [v for v in variantes if isinstance(v, dict)], TYPES[t])
    return regrouper(err), regrouper(avert)


TYPES_WEEKEND = ("BASE_WEEKEND", "HC_WEEKEND", "HC_NUIT_WEEKEND")


def _type_et_nom(ou: str, nom: str, t: str) -> list[str]:
    """Type qui contredit le nom de l'offre : erreur fréquente des catalogues et des IA (par exemple « FlexiWatt
    Nuit & Week-end » typée HC_HP, dont le week-end serait compté en heures pleines : MyElectricalData #256)."""
    n = nom.casefold().replace("-", " ")
    avert = []
    if ("week end" in n or "weekend" in n) and t not in (*TYPES_WEEKEND, "FLEX"):  # une option Flex a sa propre grille
        avert.append(f"{ou} : type incohérent avec le nom, qui évoque le week-end, alors que {t} n'a pas de prix "
                     f"week-end (HC_NUIT_WEEKEND, HC_WEEKEND ou BASE_WEEKEND ?)")
    if "flex" in re.findall(r"[^\W\d_]+", n) and t == "SEASONAL":  # le mot « flex » seul, pas « FlexiWatt »
        avert.append(f"{ou} : type incohérent avec le nom : une option Flex se type FLEX (catégorie fixée au jour), pas SEASONAL")
    return avert


def _incoherences(ou: str, variantes: list[dict], champs: tuple[str, ...]) -> list[str]:
    """Erreurs de recopie probables : un prix différent sur une seule puissance alors qu'au moins trois autres
    partagent la même valeur ; un abonnement qui baisse quand la puissance augmente."""
    avert = []
    for champ in champs:
        valeurs = [(v.get("power_kva"), v.get(champ)) for v in variantes if isinstance(v.get(champ), (int, float))]
        comptes: dict = {}
        for _, p in valeurs:
            comptes[p] = comptes.get(p, 0) + 1
        if len(comptes) >= 2 and max(comptes.values()) >= 3:
            majoritaire = max(comptes, key=comptes.get)
            for kva, p in valeurs:
                if comptes[p] == 1:
                    avert.append(f"{ou}, {kva} kVA : {champ} = {p}, alors que {comptes[majoritaire]} puissances ont {majoritaire} (erreur de recopie ?)")
    abos = sorted((v.get("power_kva"), v.get("subscription_price")) for v in variantes
                  if isinstance(v.get("power_kva"), (int, float)) and isinstance(v.get("subscription_price"), (int, float)))
    for (k1, a1), (k2, a2) in zip(abos, abos[1:]):
        if a2 < a1:
            avert.append(f"{ou} : abonnement plus bas à {k2} kVA ({a2}) qu'à {k1} kVA ({a1})")
    return avert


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


def _meme_offre(a: dict, o: dict) -> bool:
    return a["offer_name"].casefold() == str(o["offer_name"]).strip().casefold() and a["offer_type"] == o["offer_type"]


def reference(offres: list[dict], o: dict) -> dict | None:
    """Grille existante que la grille `o` remplace (même début) ou prolonge (grille ouverte précédente)."""
    k = cle_offre(o)
    for a in offres:
        if cle_offre(a) == k:
            return a
    if o.get("valid_from"):
        avant = [a for a in offres if _meme_offre(a, o) and (a.get("valid_from") or "") < o["valid_from"]
                 and (not a.get("valid_until") or a["valid_until"] >= o["valid_from"])]
        if avant:
            return max(avant, key=lambda a: a.get("valid_from") or "")
    return None


def completer(o: dict, ref: dict | None) -> tuple[dict, list[int]]:
    """La grille `o`, complétée des puissances de `ref` qu'elle ne donne pas (prix inchangés).

    Une contribution ne retire jamais une puissance : des clients existants la paient encore, même si elle n'est
    plus proposée à la souscription. Retirer une offre entière passe par "deprecated"."""
    if not ref or not o.get("power_variants"):
        return o, []
    donnees = {v.get("power_kva") for v in o["power_variants"] if isinstance(v, dict)}
    absentes = [v for v in ref.get("power_variants", []) if v["power_kva"] not in donnees]
    if not absentes:
        return o, []
    return {**o, "power_variants": [*o["power_variants"], *copy.deepcopy(absentes)]}, sorted(v["power_kva"] for v in absentes)


def comparer(existant: dict | None, contribution: dict) -> list[dict]:
    """Ce que la contribution change : une ligne par offre (nouvelle, mise_a_jour, identique, fin),
    avec les puissances absentes de la contribution qui seront reprises de la grille existante."""
    actuelles = list((existant or {}).get("offers", []))
    resultat = []
    for o in contribution.get("offers", []):
        libelle = f"{o.get('offer_name')} ({LIBELLES_TYPES.get(o.get('offer_type'), o.get('offer_type'))})"
        ref = reference(actuelles, o) if o.get("offer_type") in TYPES else None
        complete, reprises = completer(o, ref)
        meme_debut = ref is not None and cle_offre(ref) == cle_offre(o)
        if o.get("deprecated") and not o.get("power_variants"):
            etat = "fin"
        elif not meme_debut:
            etat = "nouvelle"
        elif normaliser_offre(ref)["power_variants"] == normaliser_offre(complete)["power_variants"] and (
                not o.get("valid_until") or o.get("valid_until") == ref.get("valid_until")):
            # mêmes puissances et mêmes prix : un simple « warning » ou commentaire ne change rien au calcul
            etat = "identique"
        else:
            etat = "mise_a_jour"
        resultat.append({"offre": libelle, "valid_from": o.get("valid_from"), "valid_until": o.get("valid_until"),
                         "puissances": len(o.get("power_variants") or []), "etat": etat, "puissances_reprises": reprises,
                         "reference": (ref.get("valid_from") or "origine") if ref else None})
    return resultat


def avertissements_fusion(differences: list[dict]) -> list[str]:
    return [f"{d['offre']} : {len(d['puissances_reprises'])} puissance(s) absente(s) ({', '.join(map(str, d['puissances_reprises']))} kVA), "
            f"reprise(s) de la grille du {d['reference']} avec leurs prix actuels"
            for d in differences if d.get("puissances_reprises")]


def fusionner(existant: dict | None, contribution: dict) -> dict:
    """Applique une contribution validée au fichier du fournisseur.

    - grille nouvelle (nom + type + valid_from inconnus) : ajoutée ; elle ferme la grille ouverte précédente
      la veille de son début ;
    - grille connue (même début) : remplacée ;
    - dans les deux cas, les puissances absentes de la contribution sont reprises de la grille existante ;
    - offre « deprecated » sans variantes : la grille ouverte de même nom et type reçoit sa valid_until.
    """
    res = copy.deepcopy(existant) if existant else {"provider_name": contribution["provider_name"], "offers": []}
    offres = {cle_offre(o): o for o in res.get("offers", [])}
    # La source vaut pour les seules grilles de la contribution : elle est portée par chacune d'elles,
    # sans remplacer celle du fichier (qui décrit les autres grilles)
    source = " ".join(x for x in (str(contribution.get("data_source") or "").strip(),
                                  f"(relevé du {contribution['extraction_date']})" if contribution.get("extraction_date") else "") if x)
    for o in contribution.get("offers", []):
        if source and not o.get("source"):
            o = {**o, "source": source}
        if o.get("deprecated") and not o.get("power_variants"):
            for a in offres.values():
                if _meme_offre(a, o) and not a.get("valid_until"):
                    a["valid_until"] = o.get("valid_until") or date.today().isoformat()
                    a["deprecated"] = True
            continue
        o, _ = completer(o, reference(list(offres.values()), o))
        if o.get("valid_from"):
            for a in offres.values():
                if _meme_offre(a, o) and not a.get("valid_until") and (a.get("valid_from") or "") < o["valid_from"]:
                    a["valid_until"] = date.fromordinal(date.fromisoformat(o["valid_from"]).toordinal() - 1).isoformat()
        offres[cle_offre(o)] = normaliser_offre(o)
    res["offers"] = trier_offres([normaliser_offre(o) for o in offres.values()])
    if not existant:  # nouveau fournisseur : la source de la contribution décrit tout le fichier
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
