# De HR-keten op het beheerde Lakehouse van OVHcloud

Deze pagina legt de uitkomst vast van spike [#631](https://github.com/ceferonl/polder/issues/631).
De spike zocht uit of het beheerde Lakehouse van OVHcloud onze eigen catalogus Lakekeeper kan vervangen, als Iceberg de standaard van het platform wordt.
Het Lakehouse is een alphadienst met Iceberg-tabellen in een bucket van OVHcloud, Apache Polaris als catalogus en Trino als SQL-engine.
Alleen accounts met een uitnodiging voor de alpha [krijgen toegang](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/lakehouse/lakehouse-concepts).
De metingen zijn van 1 januari 2027, met synthetische data.

## Advies

Het advies is **later**.
De HR-keten draait op de dienst, dus de techniek houdt een overstap niet tegen.
De dienst zelf is nog niet volwassen genoeg, want hij is in alpha, heeft geen openbaar tarief en is niet met OpenTofu aan te maken.
Tot die tijd blijft Lakekeeper in eigen beheer de catalogus voor Iceberg.

Het advies wordt "nu" als aan al deze voorwaarden is voldaan:

- De dienst is uit de alpha en heeft een openbaar tarief.
- Iceberg is de standaard van het platform ([#639](https://github.com/ceferonl/polder/issues/639)).
- Het platform werkt met vaste schema's en een instelbaar technisch schema ([#740](https://github.com/ceferonl/polder/issues/740)).
- Rechten per schema zijn genoeg voor de instelling, of OVHcloud voegt rechten per tabel toe.
  Het platform zelf geeft met Lakekeeper nu alleen rechten op het hele warehouse.
- Het IP-filter van de dienst staat aan, met alleen de adressen van het platform.
- Het lakehouse is als code aan te maken, met een resource in OpenTofu of in een recept met API v2, de beheer-API van OVHcloud.

## Korte uitkomst

- De keten draaide twee keer van brons tot en met platinum, met dezelfde inhoud als de lokale referentie.
- Een geplande run van Dagster slaagde, en de API, de SQL-console en het dashboard gaven dezelfde aantallen.
- Eén stap faalde.
  De catalogus weigert een schema te maken, ook voor de rol Lakehouse Admin.
- De keten had twee omwegen nodig.
  Een omweg is een aanpassing die alleen in de code van de spike staat, en die `src/srdp` nog mist.
- Het leesaccount kon lezen, en de catalogus en de bucket weigerden allebei een schrijfactie.
- Het lakehouse bestond 24 minuten en is daarna met alle data verwijderd.

## Opzet en versies

De spike had twee opzetten, die allebei eerst lokaal draaiden en daarna op OVHcloud.

- **Opzet A** draait losse proeven op de catalogus en daarna de echte ketencode, zonder Dagster-daemon.
- **Opzet B** draait een eigen stack met Dagster, de ODS, de API, de SQL-console en het HR-dashboard.
  Zitadel, Traefik, Kafka, Marquez en OpenMetadata zaten daar niet in.

Beide omgevingen waren een verse installatie.
De containers van de spike draaiden voor beide doelen op `demo-host`, met Compose op rootless Podman.

| Onderdeel | Lokaal | OVHcloud |
|---|---|---|
| Catalogus | Apache Polaris 1.9.1 met PostgreSQL 18 | Apache Polaris, versie onbekend |
| Opslag | Silo `RELEASE.2026-09-03T13-18-01Z`, een lokale S3-server | bucket van de dienst, in Parijs (`eu-west-par`) |
| SQL-engine | geen | Trino op de gedeelde rekenpool, versie onbekend |
| Code van het platform | DuckDB 2.0.1, PyIceberg 0.12.0, dlt 1.34.0, Dagster 1.13.35 en Polars 2.2.0 | dezelfde containers |

De API van OVHcloud noemt geen versie van de dienst.
De spike had drie accounts, met de rol Data Owner om te schrijven, Data Viewer om te lezen en Lakehouse Admin om rollen te vergelijken.
Het IP-filter van het lakehouse stond aan, met één toegestaan adres.

## Uitkomst per stap

### Opzet A

De tijden zijn seconden.

| Stap | OVHcloud | Lokaal | Uitkomst op OVHcloud |
|---|---|---|---|
| Aanmelden bij de catalogus | 0,7 | 0,1 | werkt, zonder de header `Polaris-Realm` |
| Schema maken via de catalogus | 52,2 | 0,2 | faalt met HTTP 403, ook na herhaalde pogingen |
| Schema verwijderen via de catalogus | - | 0,2 | overgeslagen, omdat het maken faalde |
| Acht schema's maken via API v2 | minder dan 27 | - | werkt, en dit is een omweg |
| Tabellen maken in twee schema's | 8,8 | 1,6 | werkt |
| Tabel vervangen, met een nieuwe kolom in één transactie | 3,6 | 0,5 | werkt |
| Versies van een tabel lezen | 1,3 | 0,1 | werkt, met twee versies |
| Laden met dlt | 10,7 | 2,4 | werkt |
| Laden met dlt vanuit een lege map | 5,9 | 1,4 | werkt, want dlt las zijn stand uit het lake |
| Lezen met het leesaccount | 3,1 | 0,3 | werkt |
| Schrijven met het leesaccount via de catalogus | 2,9 | 0,3 | geweigerd met HTTP 403, zoals het hoort |
| Schrijven met het leesaccount in de bucket | 0,5 | - | geweigerd met `ACCESS_DENIED`, zoals het hoort |
| Reset van drie tabellen | 8,6 | 0,7 | werkt |
| Keten, run 1 | 50,4 | 7,8 | werkt met omwegen, 454 rijen in goud en platinum |
| Keten, run 2 na een wijziging in de bron | 39,3 | 6,2 | werkt met omwegen, 455 rijen in goud en platinum |
| `gold.hr_employee` lezen via het SQL-endpoint | 1,9 | - | werkt, 200 rijen, gelijk aan DuckDB |

De lokale opslag heeft één sleutel voor alle accounts, dus de weigering in de bucket is alleen op OVHcloud te meten.
De wijziging in de bron zette de fte van één contract van 0,6 op 1,0, en run 2 nam die over.
De reset verwijderde ook de 9 bestanden van de dlt-tabel.
De 14 bestanden van de tabellen die DuckDB schreef, bleven in de bucket staan, net als lokaal.

De fout bij het maken van een schema was gelijk voor de rollen Data Owner en Lakehouse Admin:

```text
Principal '<account>' [...] is not authorized for op CREATE_NAMESPACE
```

### Opzet B

De tijden zijn seconden, en voor de ODS en de lezers is dat de duur van de controle.

| Stap | OVHcloud | Lokaal | Uitkomst op OVHcloud |
|---|---|---|---|
| Geplande run van `chain_job` via de daemon | 81 | niet vastgelegd | geslaagd, met 12 stappen, 17 assets en 6 checks |
| ODS naast de actuele goudrijen | 2,2 | 0,3 | gelijk, met 21 rijen in `hr_organisation`, 212 in `hr_contract` en 200 in `hr_employee` |
| API | 2,9 | 0,4 | 200 rijen uit `gold.hr_employee` en 21 uit `platinum.fte_per_ou` |
| SQL-console | 2,5 | 0,2 | 200 rijen uit `gold.hr_employee` en 21 uit `platinum.fte_per_ou` |
| HR-dashboard | 1,5 | 0,1 | 21 rijen uit `platinum.fte_per_ou` |

Lokaal slaagden dezelfde stappen met dezelfde aantallen.
Het aantal van het dashboard komt uit een aparte run van het rapport.
De pagina zelf was gezond en toonde cijfers.

### Snelheid

De keten was op OVHcloud ruim zes keer zo traag als lokaal.
De containers draaiden buiten de cloud, dus het netwerk telt in elke stap mee.
De oorzaak van het verschil is niet gemeten, en deze tijden zeggen dus niets over de snelheid van een platform binnen OVHcloud.

## Wat de dienst anders doet

### Indeling van de bucket

Elk lakehouse heeft één eigen bucket, met deze indeling:

```text
s3://<bucket>/<catalogus>/<schema>/<tabel>
```

`ICEBERG_S3_PREFIX` krijgt daarom de naam van de catalogus.
Die instelling bestaat al, dus dit vraagt geen wijziging in de code.
De code van dlt en de reset werken met die prefix.

### Twee omwegen

De omwegen staan in `spikes/ovhcloud-lakehouse/lh_workaround.py`.
[#740](https://github.com/ceferonl/polder/issues/740) beschrijft de wijziging die het platform zelf nodig heeft.

| Verschil | Omweg in de spike | Wijziging in `src/srdp` |
|---|---|---|
| Een schemanaam moet met een letter beginnen, dus API v2 weigert `_lake` met HTTP 400 | het technische schema heet `srdp_lake` | `TECHNICAL_SCHEMA` in `io/lake.py` wordt een instelling, die ook `api/main.py` en `openmetadata/setup.py` lezen |
| De catalogus maakt en verwijdert geen schema's | API v2 maakte de acht schema's vooraf, en een reset verwijdert alleen tabellen en bestanden van dlt | `ensure_schema` en `drop_schemas` in `io/iceberg.py` en `get_open_table_catalog` in `io/lake_dlt.py` werken met schema's die al bestaan |

De weigering van `_lake` door API v2 luidt letterlijk:

```text
Invalid name: use 3 to 63 lowercase letters, digits or underscores, starting with a letter
```

Een eigen rol lost het tweede verschil naar verwachting niet op.
De lijst met rechten in het openbare [schema van API v2](https://eu.api.ovh.com/v2/publicCloud.json) heeft geen recht op schema's.
Een eigen rol is niet geprobeerd.

## Vergelijking met Lakekeeper

De kolom over OVHcloud komt uit de gidsen en van Labs, behalve waar een meting staat.
Labs is de site waarop OVHcloud producten in ontwikkeling beschrijft.

| Punt | Lakehouse van OVHcloud | Lakekeeper in eigen beheer |
|---|---|---|
| Rechten | per lakehouse, catalogus of schema ([toegang](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/lakehouse/lakehouse-manage-access)) | het platform geeft [rechten op het hele warehouse](../04-architecture.md#lakekeeper-and-openfga), met één account om te schrijven en één om te lezen. Rechten per tabel kan Lakekeeper ook, en die zijn alleen [gemeten in spike #389](lakekeeper-rechten.md#lezen-en-weigeren) |
| Login | eigen gebruikers en credentials in het lakehouse ([begrippen](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/lakehouse/lakehouse-concepts)). Via de API vervalt een credential standaard na 90 dagen, dus iemand moet het op tijd vervangen ([toegang](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/lakehouse/lakehouse-manage-access)) | accounts uit Zitadel, met [rollen die ook in Lakekeeper staan](lakekeeper-rechten.md#rollen) |
| Bereikbaarheid | standaard kan elk adres met een geldig credential bij de catalogus, het SQL-endpoint en de bucket. Een [IP-filter](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/lakehouse/lakehouse-network-access) is optioneel, met [hoogstens 32 regels](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/lakehouse/lakehouse-quotas) | Lakekeeper en OpenFGA hebben [geen poort op de host en geen route](../04-architecture.md#lakekeeper-and-openfga). Onze eigen bucket op OVHcloud neemt een geldige sleutel ook van elk adres aan, zolang de voorwaarde op het bronadres uit [#665](https://github.com/ceferonl/polder/issues/665) [nog niet in de policy staat](eu-cloud-checks.md#keuze) |
| S3-sleutel | hoort bij een credential en schrijft alleen als de rol dat mag. De weigering is gemeten op 1 januari 2027 | het platform gebruikt [één sleutel om te schrijven en één om te lezen](../04-architecture.md#lakekeeper-and-openfga). Een leessleutel per tabel is alleen [gemeten in spike #369](lake-op-objectopslag.md#leessleutel-per-tabel) |
| Intrekken | de catalogus weigert direct. De S3-sleutel werkt nog tot 30 minuten, of hooguit 3 minuten met `Revoke all` ([toegang](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/lakehouse/lakehouse-manage-access)) | een eigen S3-sleutel las ongeveer 1540 seconden na het intrekken van het credential nog. Na het verwijderen van de S3-gebruiker weigerde S3 de sleutels binnen 34 en 177 seconden, en in een oefening op dev pas na 993 seconden ([metingen](ovhcloud-s3-toegang.md#een-sleutel-intrekken)) |
| Kosten | opslag en rekentijd, zonder bedrag ([Labs](https://labs.ovhcloud.com/en/lakehouse/)) | de bucket en ruimte in het eigen cluster. Lakekeeper en OpenFGA gebruikten in rust [samen 94 tot 110 MiB](lakekeeper-rechten.md#geheugen-en-beheer), zonder PostgreSQL |
| Regio | alleen Parijs, met drie zones ([Labs](https://labs.ovhcloud.com/en/lakehouse/)) | de regio van het cluster en de bucket. Een run met Iceberg op Kubernetes is [niet getest](../architecture/lakehouse.md#tabelformaat) |
| Onderhoud van tabellen | vijf bewerkingen die OVHcloud draait. Ze staan standaard uit, en de runs kosten geld ([onderhoud](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/lakehouse/lakehouse-table-maintenance)) | het platform heeft [nog geen onderhoud voor Iceberg](lake-op-objectopslag.md#opruimen-op-iceberg). Trino ruimde in spike #369 wel op |
| Exit | open Iceberg-tabellen, met eigen tools te lezen ([tools](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/lakehouse/lakehouse-connect-tools)). De bucket hoort bij de dienst, en wie het lakehouse verwijdert, verwijdert ook de data ([start](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/lakehouse/lakehouse-getting-started)) | open Iceberg-tabellen in een [bucket buiten de catalogus](../04-architecture.md#lakekeeper-and-openfga) |

Vier gevolgen tellen voor de keuze:

- De metadata van Iceberg bevat volledige paden met de naam van de bucket.
  Een verhuizing naar een andere bucket vraagt daarom [naar verwachting herschreven paden](lake-op-objectopslag.md#herstel), bij beide opties.
- Onderhoud dat oude snapshots verwijdert, moet ook de rijen in [het versieregister](../04-architecture.md#limits-of-iceberg) opruimen.
  Het onderhoud van OVHcloud kent dat register niet, dus het platform moet dat dan zelf doen.
- De gedeelde rekenpool [weigert de onderhoudsprocedures van Trino](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/lakehouse/lakehouse-compute-pools), dus onderhoud binnen de dienst vraagt een eigen rekenpool of het betaalde onderhoud van OVHcloud.
- OVHcloud neemt alleen de catalogus, de opslag en de SQL-engine over.
  Inname hoort volgens [Labs](https://labs.ovhcloud.com/en/lakehouse/) niet bij de dienst.

## Polder, Lakehouse en Data Platform

Data Platform is een ander product van OVHcloud, met inname, verwerking, dashboards en rechten in één dienst.
Het is alleen op papier vergeleken, op 1 januari 2027.
De prijzen van Data Platform gelden niet voor het Lakehouse.
De kolom over polder gaat uit van Iceberg met Lakekeeper, en die keuze is nog geen standaard.

| Punt | Polder | Lakehouse van OVHcloud | Data Platform van OVHcloud |
|---|---|---|---|
| Kosten | de clouddiensten, zoals [cluster, gateway, load balancer en Postgres](../architecture/deploy.md#een-omgeving-in-pad-c). Een totaalbedrag is onbekend | opslag en rekentijd ([Labs](https://labs.ovhcloud.com/en/lakehouse/)). Het bedrag is onbekend | opslag € 0,0000274 per GB per uur, queries € 5,47 per TB, en rekentijd € 0,08 per uur voor 1 vCPU met 4 GB ([prijscatalogus](https://eu.api.ovh.com/v1/order/catalog/public/cloud?ovhSubsidiary=NL)) |
| Rechten | [rollen uit Zitadel](../architecture/access.md#rollen) per app, en op het lake [één schrijfaccount en één leesaccount](../04-architecture.md#lakekeeper-and-openfga) voor het hele warehouse | per lakehouse, catalogus of schema ([toegang](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/lakehouse/lakehouse-manage-access)) | rollen per project, met voorwaarden per dataset, tabel en kolom ([policy tags](https://docs.ovhcloud.com/en/guides/public-cloud/data-platform/lakehouse-manager-policy-tags)) |
| Beheer | de instelling rolt zelf uit met [OpenTofu en Flux](../architecture/deploy.md#een-omgeving-in-pad-c). De chart weigert de nachtelijke back-up [bij Iceberg](../architecture/deploy.md#back-up-en-herstel), dus die moet de instelling zelf regelen. Een herstel met Lakekeeper is [niet getest](hersteltest.md#niet-getest) | OVHcloud beheert de bucket en levert de catalogus en de SQL-engine ([begrippen](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/lakehouse/lakehouse-concepts)). De rest van de keten blijft eigen beheer | OVHcloud beheert alles van inname tot app ([overzicht](https://docs.ovhcloud.com/en/guides/public-cloud/data-platform/landing-page-data-platform)) |
| Overstappen | er zijn uitrolpaden voor [meer clouds](../architecture/deploy.md#clouds). Met Iceberg draaide het platform [alleen op Compose](../04-architecture.md#limits-of-iceberg). Een herstel bij een andere aanbieder is [niet getest](hersteltest.md#niet-getest) | de tabellen zijn open, en eigen tools lezen ze ([tools](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/lakehouse/lakehouse-connect-tools)). Een verhuizing is niet getest | data gaat eruit via Trino, Spark of een API, en code via Git of een API. Het eigen formaat van de pijplijnen is niet te exporteren ([overstapbeleid](https://docs.ovhcloud.com/en/guides/account-and-service-management/reversibility/data-platform-reversibility)) |
| Past bij, ons oordeel | een instelling die keten, rechten en cloud zelf wil kiezen, en het beheer kan dragen of inkopen | een instelling die eigen pijplijnen houdt en het beheer van catalogus en opslag wil afstaan, zodra de alpha voorbij is | een instelling die alles van inname tot dashboard als één dienst wil, en accepteert dat het eigen formaat van de pijplijnen niet meeverhuist |

## Aanmaken met code

Met OpenTofu is het lakehouse op 1 januari 2027 niet aan te maken of te verwijderen.
De laatste provider `ovh/ovh`, [versie 2.27.0](https://registry.terraform.io/providers/ovh/ovh/2.27.0) van 9 december 2026, heeft er geen resource voor.
De hoofdtak van de provider en zijn issues noemen het lakehouse ook niet.
[Labs](https://labs.ovhcloud.com/en/lakehouse/) noemt Terraform wel als manier van beheer.

API v2 kan het wel.
De spike maakte het lakehouse met één catalogus en drie accounts in 3 minuten en 4 seconden, met een lokale controle van de referentie erbij.
Het verwijderen duurde 1 minuut en 26 seconden, met het kopiëren van de rapporten en het opruimen van de containers erbij.
Daarna was de lijst van lakehouses leeg.

## Verbruik en kosten

Er is geen tarief gevonden, en [een comment op #631](https://github.com/ceferonl/polder/issues/631#issuecomment-8188914467) noemt de bronnen die zijn nagelopen.
Wat de run heeft gekost, is niet bekend.

- Het verbruik van het project had vlak voor het verwijderen nog geen regel voor het lakehouse.
- Het verbruik van het lakehouse zelf toonde één query op de gedeelde pool, met 10.683 gelezen bytes en 144 milliseconden rekentijd.
  De velden voor rekeneenheden en opgeslagen bytes waren leeg.
- Die cijfers zijn volgens [API v2](https://eu.api.ovh.com/v2/publicCloud.json) een indicatie en niet voor de facturatie bedoeld.

DuckDB en dlt gebruiken geen rekenpool van OVHcloud, want [ze rekenen zelf](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/lakehouse/lakehouse-concepts).

## Video van de run

De video `lakehouse-run-ovh.webm` van opzet B op OVHcloud duurt 80,3 seconden en staat buiten git.

![Beelden uit het begin, het midden en het einde van de video](../demo/images/testrun-ovhcloud-beheerd-lakehouse.jpg)

## Niet getest

- De echte login van de API via Zitadel, want de API van de spike accepteerde één vast token.
- Een eigen rol, en dus ook rechten op één schema.
- Toegang vanaf een adres dat niet in het IP-filter staat.
- Het tabelonderhoud van OVHcloud.
- Een eigen rekenpool.
- Echte hoeveelheden data.
- Het intrekken van een sleutel.
- Een tweede regio, want die is er niet.
- Een verhuizing van de tabellen naar een andere catalogus of bucket.

## De proef herhalen

`just spike-lakehouse-up` maakt een lakehouse dat geld kost.
Vraag de maintainer eerst om akkoord voor een nieuw lakehouse.
De recepten die OVHcloud aanroepen, lezen `ovhcloud-dev.secrets` en `ovhcloud.secrets` in `~/.config/platform/`.
Het eerste bestand geeft toegang tot dev, en met het tweede herkennen en weigeren ze het demoproject.
Stopt een recept met exitcode 75, dan is het nog niet klaar.
Volg dan de melding van het recept, of draai het opnieuw als er geen melding is.
Na een afgebroken `just spike-lakehouse-up` gaat `just spike-lakehouse-up resume` verder.
Een mislukte proef of controle geeft exitcode 0, dus lees altijd de tabel van `just spike-lakehouse-run <doel> report`, met `local` of `ovh` als doel.
Alleen het deel `schemas` geeft wel een foutcode als API v2 de schema's niet maakt.
Breekt een deel halverwege af, dan staan de stappen die niet klaar zijn in die tabel als `fails`, met `did not finish`.

1. Controleer de regio, de rechten en de lijst van lakehouses met `just spike-lakehouse-check`.
2. Draai opzet A lokaal met `just spike-lakehouse-local`, op dezelfde dag (UTC) als de run op OVHcloud.
3. Draai opzet B lokaal met `just spike-lakehouse-stack local up` en `just spike-lakehouse-stack local check`.
4. Maak het lakehouse met `just spike-lakehouse-up`.
5. Draai `just spike-lakehouse-run ovh <deel>` met achtereenvolgens `catalog`, `schemas`, `tables`, `chain1`, `chain2`, `sql` en `report`.
6. Draai opzet B met `just spike-lakehouse-stack ovh up` en `just spike-lakehouse-stack ovh check`.
7. Verwijder het lakehouse, de lokale omgeving en de geheimen met `just spike-lakehouse-destroy`, ook na een fout.
8. Controleer met `just spike-lakehouse-check` dat er geen lakehouse meer is.

`just spike-lakehouse-destroy` verwijdert eerst het lakehouse, en kopieert daarna de rapporten naar `~/.config/platform/ovhcloud-lakehouse-spike-report/`.
Na een proef zonder OVHcloud ruimt `just spike-lakehouse-down` de lokale omgeving op.
Dat recept en `just spike-lakehouse-local start` weigeren zolang er nog een lakehouse bekend is.
