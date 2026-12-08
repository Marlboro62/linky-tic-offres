import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "outils"))

from catalogue_offres import assembler, avertissements_fusion, comparer, extraire_json, fusionner, grilles, slug, valider  # noqa: E402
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


def base(debut, puissances, prix=0.2001):
    return {"offer_name": "Tarif Bleu", "offer_type": "BASE", "valid_from": debut, "valid_until": None,
            "power_variants": [{"power_kva": k, "subscription_price": 10.0 + k, "base_price": prix} for k in puissances]}


class PuissancesAbsentes(unittest.TestCase):
    """Cas réel (Manus, 8/12/2026) : grille Tarif Bleu Base réduite à 3 et 6 kVA, « puissances en extinction »."""

    TOUTES = [3, 6, 9, 12, 15, 18, 24, 30, 36]

    def test_meme_debut_les_puissances_absentes_restent(self):
        avant = edf(base("2026-08-01", self.TOUTES))
        contribution = edf(base("2026-08-01", [3, 6]))
        d = comparer(avant, contribution)[0]
        self.assertEqual(d["etat"], "identique")  # mêmes prix : rien ne change une fois complétée
        self.assertEqual(d["puissances_reprises"], [9, 12, 15, 18, 24, 30, 36])
        self.assertIn("7 puissance(s) absente(s)", avertissements_fusion([d])[0])
        apres = fusionner(avant, contribution)
        self.assertEqual([v["power_kva"] for v in apres["offers"][0]["power_variants"]], self.TOUTES)

    def test_nouvelle_grille_partielle_reprend_les_anciens_prix(self):
        avant = edf(base("2026-02-01", self.TOUTES))
        apres = fusionner(avant, edf(base("2026-08-01", [3, 6], prix=0.21)))
        ancienne, nouvelle = apres["offers"]
        self.assertEqual(ancienne["valid_until"], "2026-07-31")
        prix = {v["power_kva"]: v["base_price"] for v in nouvelle["power_variants"]}
        self.assertEqual(prix[3], 0.21)
        self.assertEqual(prix[36], 0.2001)  # prix inchangé, reprise de la grille précédente
        self.assertEqual(comparer(avant, edf(base("2026-08-01", [3, 6], prix=0.21)))[0]["etat"], "nouvelle")

    def test_valeur_isolee_et_abonnement_qui_baisse(self):
        o = base("2026-09-15", self.TOUTES, prix=0.1405)
        o["power_variants"][5]["base_price"] = 0.1588  # 18 kVA : erreur de recopie (Zen Estival)
        o["power_variants"][6]["subscription_price"] = 20.0  # 24 kVA moins cher que 18 kVA
        err, avert = valider(edf(o))
        self.assertEqual(err, [])
        self.assertTrue(any("18 kVA : base_price = 0.1588" in a for a in avert), avert)
        self.assertTrue(any("abonnement plus bas à 24 kVA" in a for a in avert), avert)
        # paliers réels (3-6 kVA, puis 9-36 kVA) : pas d'avertissement
        p = base("2026-08-01", self.TOUTES, prix=0.1909)
        for v in p["power_variants"][:2]:
            v["base_price"] = 0.1925
        self.assertFalse([a for a in valider(edf(p))[1] if "recopie" in a])


class Regroupement(unittest.TestCase):
    def test_un_message_par_offre(self):
        o = base("2026-09-15", [3, 6, 9])
        for v in o["power_variants"]:
            v["super_hc_price"] = 0.09
        _, avert = valider(edf(o))
        self.assertEqual(avert, ["offre 1 (Tarif Bleu), 3, 6, 9 kVA (3 puissances) : champs ignorés ['super_hc_price']"])


class Sources(unittest.TestCase):
    def test_la_source_du_fichier_est_gardee_chaque_grille_a_la_sienne(self):
        avant = {**edf(tempo("2025-02-01")), "data_source": "Amorçage MyElectricalData"}
        contribution = {**edf(tempo("2026-08-01", tempo_red_hp=0.75)), "data_source": "https://edf.fr/grille.pdf",
                        "extraction_date": "2026-12-08"}
        apres = fusionner(avant, contribution)
        self.assertEqual(apres["data_source"], "Amorçage MyElectricalData")
        nouvelle = apres["offers"][-1]
        self.assertEqual(nouvelle["source"], "https://edf.fr/grille.pdf (relevé du 2026-12-08)")
        self.assertNotIn("source", apres["offers"][0])
        self.assertNotIn("source", contribution["offers"][0])  # la contribution n'est pas modifiée
        neuf = fusionner(None, {**contribution, "provider_name": "Nouveau"})
        self.assertEqual(neuf["data_source"], "https://edf.fr/grille.pdf")


class Flex(unittest.TestCase):
    def test_type_flex(self):
        prix = {"flex_normal_hc": 0.1595, "flex_normal_hp": 0.2142, "flex_sobriete_hc": 0.2142, "flex_sobriete_hp": 0.7467,
                "flex_bonus_hc": 0.1300, "flex_bonus_hp": 0.1595}
        o = {"offer_name": "Zen Week-End - Option Flex", "offer_type": "FLEX", "valid_from": "2026-09-15", "valid_until": None,
             "power_variants": [{"power_kva": 6, "subscription_price": 15.86, **prix}]}
        self.assertEqual(valider(edf(o)), ([], []))
        manque = {**o, "power_variants": [{"power_kva": 6, "subscription_price": 15.86, **{k: v for k, v in prix.items() if "bonus" not in k}}]}
        self.assertTrue(any("flex_bonus_hc manquant" in e for e in valider(edf(manque))[0]))
        inverse = {**o, "power_variants": [{"power_kva": 6, "subscription_price": 15.86, **prix, "flex_bonus_hc": 0.2}]}
        self.assertTrue(any("flex_bonus_hc plus cher que flex_bonus_hp" in a for a in valider(edf(inverse))[1]))


class TypeEtNom(unittest.TestCase):
    """MyElectricalData #256 : « FlexiWatt Nuit & Week-end » typée HC_HP, week-end compté en heures pleines."""

    def hc_hp(self, nom, type_="HC_HP", **extra):
        return {"provider_name": "Enercoop", "offers": [{"offer_name": nom, "offer_type": type_, "valid_from": "2026-08-01",
                "valid_until": None, "power_variants": [{"power_kva": 6, "subscription_price": 9.0, "hc_price": 0.17,
                                                         "hp_price": 0.30, **extra}]}]}

    def test_week_end_type_hc_hp(self):
        _, avert = valider(self.hc_hp("FlexiWatt Nuit & Week-end"))
        self.assertTrue(any("évoque le week-end" in a for a in avert), avert)
        _, avert = valider(self.hc_hp("FlexiWatt Nuit & Week-end", "HC_NUIT_WEEKEND", hc_price_weekend=0.17, hp_price_weekend=0.17))
        self.assertFalse([a for a in avert if "incohérent" in a])
        self.assertFalse([a for a in valider(self.hc_hp("FlexiWatt Nuit"))[1] if "incohérent" in a])

    def test_option_flex_en_saisonnier(self):
        o = {"offer_name": "Zen Week-End - Option Flex", "offer_type": "SEASONAL", "valid_from": "2026-09-15", "valid_until": None,
             "power_variants": [{"power_kva": 6, "subscription_price": 15.86, "hc_price_summer": 0.1595, "hp_price_summer": 0.2142,
                                 "hc_price_winter": 0.2142, "hp_price_winter": 0.7467}]}
        avert = " | ".join(valider(edf(o))[1])
        self.assertIn("se type FLEX", avert)
        self.assertIn("évoque le week-end", avert)

    def test_catalogue_enercoop_corrige(self):
        f = json.loads((Path(__file__).resolve().parent.parent / "fournisseurs" / "enercoop.json").read_text(encoding="utf-8"))
        flexi = [o for o in f["offers"] if o["offer_name"] == "FlexiWatt Nuit & Week-end"]
        self.assertEqual({o["offer_type"] for o in flexi}, {"HC_NUIT_WEEKEND"})
        for o in flexi:
            for v in o["power_variants"]:
                self.assertEqual(v["hc_price_weekend"], v["hc_price"])
                self.assertEqual(v["hp_price_weekend"], v["hc_price"])


class Contribution(unittest.TestCase):
    def test_corps_d_issue(self):
        corps = ("### Fournisseur\n\nEDF\n\n### Source des prix\n\nhttps://exemple.fr\n\n### JSON des offres\n\n```json\n"
                 + json.dumps(edf(tempo("2027-02-01", tempo_red_hp=0.8))) + "\n```\n")
        ok, texte, data = rapport(corps)
        self.assertTrue(ok, texte)
        self.assertEqual(data["data_source"], "https://exemple.fr")  # la source de l'issue prime
        self.assertIn("nouvelle grille", texte)
        self.assertIn("| Reprises de la grille existante |", texte)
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
