"""Traite une contribution déposée en issue GitHub (formulaire « Contribution d'offres »).

    python outils/contribution.py verifier corps.md   # vérifie, écrit le rapport (Markdown) sur la sortie
    python outils/contribution.py appliquer corps.md  # vérifie puis fusionne dans fournisseurs/<fournisseur>.json

Le corps de l'issue contient le nom du fournisseur et le JSON des offres (bloc ```json).
Code de sortie 1 si la contribution est invalide.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from catalogue_offres import avertissements_fusion, comparer, extraire_json, fusionner, slug, valider  # noqa: E402

RACINE = Path(__file__).resolve().parent.parent
ETATS = {"nouvelle": "🆕 nouvelle grille", "mise_a_jour": "✏️ mise à jour", "identique": "= identique", "fin": "⛔ fin de validité"}


def section(corps: str, titre: str) -> str | None:
    """Contenu d'une section « ### titre » du formulaire d'issue (jusqu'à la section suivante)."""
    m = re.search(rf"###\s*{titre}\s*\n(.*?)(?=\n###\s|\Z)", corps, re.S)
    if not m:
        return None
    texte = m.group(1).strip()
    return texte if texte and texte != "_No response_" else None


def lire(corps: str) -> tuple[str | None, dict]:
    fournisseur = section(corps, "Fournisseur")
    fournisseur = fournisseur.splitlines()[0].strip() if fournisseur else None
    data = extraire_json(corps)
    # La « Source des prix » de l'issue (liens vers les grilles officielles) prime sur le data_source du JSON
    source = section(corps, "Source des prix")
    if source and isinstance(data, dict):
        data["data_source"] = " ; ".join(l.strip() for l in source.splitlines() if l.strip())
    return fournisseur or data.get("provider_name"), data


def rapport(corps: str) -> tuple[bool, str, dict | None]:
    try:
        fournisseur, data = lire(corps)
    except ValueError as e:
        return False, f"❌ JSON illisible : {e}", None
    err, avert = valider(data, fournisseur_attendu=fournisseur)
    lignes = [f"## Vérification de la contribution : {data.get('provider_name', '?')}", ""]
    if err:
        lignes += ["❌ **Contribution invalide**", ""] + [f"- {e}" for e in err[:50]]
    else:
        lignes += ["✅ **Format valide**", ""]
        chemin = RACINE / "fournisseurs" / f"{slug(data['provider_name'])}.json"
        existant = json.loads(chemin.read_text(encoding="utf-8")) if chemin.exists() else None
        if existant is None:
            lignes += ["🆕 Nouveau fournisseur dans le catalogue.", ""]
        lignes += ["| Offre | Début | Fin | Puissances | Reprises de la grille existante | Effet |", "|---|---|---|---|---|---|"]
        differences = comparer(existant, data)
        for d in differences:
            reprises = ", ".join(map(str, d["puissances_reprises"])) + " kVA" if d["puissances_reprises"] else "—"
            lignes.append(f"| {d['offre']} | {d['valid_from'] or '—'} | {d['valid_until'] or '—'} | {d['puissances']} | {reprises} | {ETATS[d['etat']]} |")
        avert = avertissements_fusion(differences) + avert
    if avert:
        lignes += ["", "⚠️ **Avertissements**", ""] + [f"- {a}" for a in avert[:50]]
    lignes += ["", "_Un modérateur relit les prix avec la source, puis ajoute l'étiquette `validé` : une branche est alors préparée automatiquement._"]
    return not err, "\n".join(lignes), (None if err else data)


def main() -> None:
    action, chemin = sys.argv[1], sys.argv[2]
    ok, texte, data = rapport(Path(chemin).read_text(encoding="utf-8"))
    print(texte)
    if not ok:
        raise SystemExit(1)
    if action == "appliquer":
        chemin_f = RACINE / "fournisseurs" / f"{slug(data['provider_name'])}.json"
        existant = json.loads(chemin_f.read_text(encoding="utf-8")) if chemin_f.exists() else None
        resultat = fusionner(existant, data)
        chemin_f.write_text(json.dumps(resultat, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
