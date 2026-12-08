"""Valide tous les fichiers fournisseurs et assemble catalogue.json (lu par l'add-on Linky TIC).

    python outils/construire.py            # écrit catalogue.json
    python outils/construire.py --verifier # échoue si un fichier est invalide ou si catalogue.json n'est pas à jour
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from catalogue_offres import assembler, slug, valider  # noqa: E402

RACINE = Path(__file__).resolve().parent.parent
CATALOGUE = RACINE / "catalogue.json"


def charger() -> list[dict]:
    fichiers, erreurs = [], []
    for p in sorted((RACINE / "fournisseurs").glob("*.json")):
        f = json.loads(p.read_text(encoding="utf-8"))
        err, _ = valider(f)
        erreurs += [f"{p.name} : {e}" for e in err]
        if p.stem != slug(f.get("provider_name", "")):
            erreurs.append(f"{p.name} : le fichier doit s'appeler {slug(f.get('provider_name', ''))}.json")
        fichiers.append(f)
    if erreurs:
        print("\n".join(erreurs))
        raise SystemExit(1)
    return fichiers


def contenu(fichiers: list[dict], genere_le: str) -> str:
    return json.dumps(assembler(fichiers, genere_le), ensure_ascii=False, separators=(",", ":")) + "\n"


def main() -> None:
    fichiers = charger()
    if "--verifier" in sys.argv:
        actuel = json.loads(CATALOGUE.read_text(encoding="utf-8")) if CATALOGUE.exists() else {}
        attendu = contenu(fichiers, actuel.get("genere_le", ""))
        if not CATALOGUE.exists() or CATALOGUE.read_text(encoding="utf-8") != attendu:
            print("catalogue.json n'est pas à jour : lancez python outils/construire.py")
            raise SystemExit(1)
        print(f"OK : {len(fichiers)} fournisseurs, {sum(len(f['offers']) for f in fichiers)} grilles")
        return
    CATALOGUE.write_text(contenu(fichiers, datetime.now(timezone.utc).replace(microsecond=0).isoformat()), encoding="utf-8")
    print(f"catalogue.json : {len(fichiers)} fournisseurs, {sum(len(f['offers']) for f in fichiers)} grilles")


if __name__ == "__main__":
    main()
