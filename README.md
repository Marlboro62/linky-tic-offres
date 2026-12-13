# Linky TIC · catalogue des offres d'électricité

Catalogue **collectif et public** des offres d'électricité en France : fournisseurs, offres, puissances, abonnements et prix du kWh TTC, avec l'historique des grilles.

Il alimente l'add-on Home Assistant **Linky TIC**, qui calcule vos coûts à partir de la TIC du Linky : choix de votre offre (fournisseur, offre, puissance), prix et abonnement datés, bilan mensuel. Chaque add-on télécharge `catalogue.json` une fois par jour.

## Contenu

| Chemin | Rôle |
|---|---|
| `fournisseurs/<fournisseur>.json` | Les offres d'un fournisseur (fichier modifié par les contributions) |
| `catalogue.json` | Tous les fournisseurs, assemblés par `outils/construire.py` (ne pas modifier à la main) |
| `outils/catalogue_offres.py` | Format, validation, fusion des contributions (sans dépendance) |
| `outils/contribution.py` | Traitement d'une contribution déposée en issue |
| `outils/amorcer_depuis_med.py` | Amorçage initial depuis le catalogue de MyElectricalData |

### Format

Le même que le « mode IA » de MyElectricalData, ce qui permet d'échanger les JSON entre les deux projets :

```json
{
  "provider_name": "EDF",
  "data_source": "grille tarifaire PDF du site officiel",
  "extraction_date": "2026-12-08",
  "offers": [
    {
      "offer_name": "Tempo",
      "offer_type": "TEMPO",
      "valid_from": "2026-08-01",
      "valid_until": null,
      "power_variants": [
        { "power_kva": 6, "subscription_price": 15.8,
          "tempo_blue_hc": 0.1356, "tempo_blue_hp": 0.1654, "tempo_white_hc": 0.1536,
          "tempo_white_hp": 0.1921, "tempo_red_hc": 0.1615, "tempo_red_hp": 0.7295 }
      ]
    }
  ]
}
```

Il existe neuf types d'offres, chacun avec ses champs de prix obligatoires :
- `BASE` (`base_price`) ;
- `HC_HP` (`hc_price`, `hp_price`) ;
- `TEMPO` (six prix `tempo_<couleur>_<hc|hp>`) ;
- `EJP` (`ejp_normal`, `ejp_peak`) ;
- `SEASONAL` (`hc_price_summer`, `hp_price_summer`, `hc_price_winter`, `hp_price_winter`) ;
- `BASE_WEEKEND` (`base_price`, `base_price_weekend`) ;
- `HC_WEEKEND` et `HC_NUIT_WEEKEND` (`hc_price`, `hp_price`, `hc_price_weekend`, `hp_price_weekend`) ;
- `FLEX` : option Flex d'EDF, dont la catégorie (Normal, Sobriété, Bonus) est fixée au jour le jour, comme Tempo (six prix `flex_<normal|sobriete|bonus>_<hc|hp>`).

Les huit premiers types sont ceux de MyElectricalData. `FLEX` est propre à ce catalogue : MyElectricalData range l'option Flex en `SEASONAL`, ce qui ne reflète pas son fonctionnement au jour et ne laisse pas de place aux jours Bonus. L'offre « Zen Week-End – Option Flex » amorcée depuis MyElectricalData est encore en `SEASONAL` : elle passera en `FLEX` par une contribution qui apportera ses six prix.

Les règles communes à tous les types :
- tous les prix sont TTC, en €/kWh, avec 6 décimales ;
- l'abonnement `subscription_price` est TTC, en €/mois ;
- une grille est identifiée par son nom, son type et sa date de début `valid_from`. Une nouvelle grille ferme la précédente la veille de son début.
- une contribution ne retire jamais une puissance : une grille qui en omet reprend celles de la grille existante avec leurs prix, car les clients existants les paient encore. Pour retirer une offre entière, on la renvoie avec `"deprecated": true` et sa `valid_until`.

## Contribuer

**Depuis l'add-on**
1. Ouvrez l'onglet **Offres**, choisissez le fournisseur, puis cliquez sur **Mode IA**.
2. Copiez le prompt dans votre IA. Il contient déjà les offres connues, pour ne récupérer que les nouveautés.
3. Collez le JSON obtenu, puis cliquez sur **Vérifier**.
4. Cliquez sur **Proposer au catalogue commun** : une issue préremplie s'ouvre sur ce dépôt, à soumettre avec votre compte GitHub.

**À la main** : ouvrez une issue avec le formulaire **Contribution d'offres** et collez le JSON.

**Ce qui se passe ensuite**
1. Une Action vérifie le JSON (types, champs, prix plausibles, différences avec le catalogue) et répond en commentaire.
2. Un modérateur relit les prix avec la source, puis ajoute l'étiquette `validé`.
3. Une Action fusionne la contribution sur une branche `contribution-<n>` et donne le lien de la pull request.
4. Une fois la pull request fusionnée, tous les add-ons reçoivent les nouveaux prix dans la journée.

## Vérifier en local

```
python -m unittest discover -s tests
python outils/construire.py --verifier
```

## Source des données

Le catalogue a été amorcé le 8 décembre 2026 à partir du catalogue communautaire public de [MyElectricalData](https://myelectricaldata.fr) (offres et historique des grilles), dont il reprend le format. Merci à ses contributeurs. Les ajouts suivants viennent des contributions de ce dépôt.

Les prix sont donnés à titre indicatif. Seule la grille officielle du fournisseur fait foi.

## Licence

Les données de ce dépôt sont publiées sous licence [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.fr). Vous pouvez les utiliser, les copier et les adapter, y compris commercialement, à condition de citer **Marlboro62 / linky-tic-offres** et d'indiquer les modifications éventuelles.

