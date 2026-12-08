import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "outils"))

from catalogue_offres import assembler, comparer, extraire_json, fusionner, grilles, slug, valider  # noqa: E402
from contribution import rapport  # noqa: E402

TEMPO_6 = {"power_kva": 6, "subscription_price": 15.8, "tempo_blue_hc": 0.1356, "tempo_blue_hp": 0.1654,
           "tempo_white_hc": 0.1536, "tempo_white_hp": 0.1921, "tempo_red_hc": 0.1615, "tempo_red_hp": 0.7295}


def edf(*offres):
    return {"provider_name": "EDF", "offers": list(offres)}


def tempo(debut, fin=None, **prix):
    return {"offer_name": "Tempo", "offer_type": "TEMPO", "valid_from": debut, "valid_until": fin,
            "power_variants": [{**TEMPO_6, **prix}]}


class Validation(unittest.TestCase):
    def test_offre_valide(self):
        self.assertEqual(valider(edf(tempo("2026-08-01"))), ([], []))

    def test_erreurs(self):
        o = tempo("2026-08-01")
        del o["power_variants"][0]["tempo_red_hp"]
        err, _ = valider(edf(o, {"offer_name": "X", "offer_type": "MAGIQUE", "power_variants": []}))
        self.assertTrue(any("tempo_red_hp manquant" in e for e in err))
        self.assertTrue(any("MAGIQUE" in e for e in err))
        err, _ = valider(edf(tempo("2026-08-01", tempo_blue_hc=18.5)))
        self.assertTrue(any("hors limites" in e for e in err))
        err, _ = valider(edf(tempo("2026-08-01", "2026-01-01")))
        self.assertTrue(any("valid_until avant" in e for e in err))
        err, _ = valider(edf(tempo("2026-08-01"), tempo("2026-08-01")))
        self.assertTrue(any("double" in e for e in err))
        self.assertTrue(valider(edf(tempo("2026-08-01")), fournisseur_attendu="Engie")[0])

    def test_hc_plus_cher_que_hp_avertit(self):
        _, avert = valider(edf(tempo("2026-08-01", tempo_blue_hc=0.2)))
        self.assertTrue(any("inversées" in a for a in avert))


class Fusion(unittest.TestCase):
    def test_nouvelle_grille_ferme_la_precedente(self):
        avant = edf(tempo("2025-02-01"))
        apres = fusionner(avant, edf(tempo("2026-08-01", tempo_red_hp=0.75)))
        self.assertEqual([(o["valid_from"], o["valid_until"]) for o in apres["offers"]],
                         [("2025-02-01", "2026-07-31"), ("2026-08-01", None)])
        self.assertEqual(comparer(avant, edf(tempo("2026-08-01")))[0]["etat"], "nouvelle")
        self.assertEqual(comparer(apres, edf(tempo("2026-08-01", tempo_red_hp=0.75)))[0]["etat"], "identique")
        self.assertEqual(comparer(apres, edf(tempo("2026-08-01", tempo_red_hp=0.76)))[0]["etat"], "mise_a_jour")

    def test_offre_retiree(self):
        avant = edf(tempo("2025-02-01"))
        apres = fusionner(avant, edf({"offer_name": "Tempo", "offer_type": "TEMPO", "valid_until": "2026-12-31", "deprecated": True}))
        self.assertEqual(apres["offers"][0]["valid_until"], "2026-12-31")

    def test_historique_par_puissance(self):
        cat = assembler([fusionner(edf(tempo("2025-02-01")), edf(tempo("2026-08-01", tempo_red_hp=0.75)))], "x")
        g = grilles(cat, "edf", "tempo", "TEMPO", 6)
        self.assertEqual([x["tempo_red_hp"] for x in g], [0.7295, 0.75])
        self.assertEqual(grilles(cat, "EDF", "Tempo", "TEMPO", 9), [])


class Contribution(unittest.TestCase):
    def test_corps_d_issue(self):
        corps = ("### Fournisseur\n\nEDF\n\n### Source des prix\n\nhttps://exemple.fr\n\n### JSON des offres\n\n```json\n"
                 + json.dumps(edf(tempo("2027-02-01", tempo_red_hp=0.8))) + "\n```\n")
        ok, texte, data = rapport(corps)
        self.assertTrue(ok, texte)
        self.assertIn("nouvelle grille", texte)
        ok, texte, _ = rapport(corps.replace("### Fournisseur\n\nEDF", "### Fournisseur\n\nEngie"))
        self.assertFalse(ok)

    def test_extraire_json_d_une_reponse_d_ia(self):
        texte = "**Résumé :**\n- Tempo (TEMPO) : 1 puissance\n\n```json\n{\"provider_name\": \"EDF\", \"offers\": []}\n```"
        self.assertEqual(extraire_json(texte)["provider_name"], "EDF")
        self.assertEqual(slug("Priméo Énergie"), "primeo-energie")


class CatalogueDuDepot(unittest.TestCase):
    def test_fichiers_valides(self):
        racine = Path(__file__).resolve().parent.parent
        for p in (racine / "fournisseurs").glob("*.json"):
            f = json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(valider(f)[0], [], p.name)
            self.assertEqual(p.stem, slug(f["provider_name"]))


if __name__ == "__main__":
    unittest.main()
