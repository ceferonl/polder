# Roadmap: later werk en het moment waarop het nodig is

Deze roadmap is de enige plek voor werk dat nu niet nodig is, en zegt wanneer het aan de beurt komt.
Wat het platform nu doet, staat in [de gebiedsdocumenten](../architecture/README.md).

## Overzicht

De roadmap is ingedeeld op het moment dat het werk nodig maakt, en noemt geen datums.
Het kan zijn dat een later moment eerder komt.

1. [OVHcloud verhoogt het quotum](#1-ovhcloud-verhoogt-het-quotum). Stage en prod krijgen een eigen project, met een eigen integratielaag.
2. [Een eerste klant tekent of betaalt](#2-een-eerste-klant-tekent-of-betaalt). Het Startup Program geeft tegoed en hulp in het eerste jaar.
3. [Een instelling neemt het platform in productie](#3-een-instelling-neemt-het-platform-in-productie). Het platform krijgt wat een demo niet nodig heeft, zoals herstel, bewaking, beschikbaarheid en toegang per rol.
4. [Een tweede instelling of een extern team komt op hetzelfde platform](#4-een-tweede-instelling-of-een-extern-team-komt-op-hetzelfde-platform). Teams delen één platform zonder elkaar te raken.
5. [Een tweede domein, zoals onderwijsdata, komt op hetzelfde lakehouse](#5-een-tweede-domein-zoals-onderwijsdata-komt-op-hetzelfde-lakehouse). Een tweede domein staat los van HR.
6. [Er komt een nieuwe manier om het lake te lezen of te beheren](#6-er-komt-een-nieuwe-manier-om-het-lake-te-lezen-of-te-beheren). Andere tools lezen het lake met dezelfde rechten en definities, of een beheerde dienst neemt de catalogus over.
7. [Een voorwaarde uit de spike met OpenLakeForge treedt in](#7-een-voorwaarde-uit-de-spike-met-openlakeforge-treedt-in). Onderdelen van OpenLakeForge vullen een gat dat dan pas telt.

[Volledig Europees](#volledig-europees) is een richting naast deze momenten, voor een instelling die daarvoor kiest.

## Zo werkt de roadmap

- Een regel verwijst naar een gesloten issue met de uitwerking, of naar een notitie als er nog geen uitwerking is.
- Komt het moment, dan gaat het issue weer open en verdwijnt de regel.
- Een regel zonder issue krijgt pas dan een issue.
- Een onderwerp zonder eigen moment staat onder moment 3.
- Werk met een vaste datum of een lopende vraag bij een ander blijft een open issue, want een roadmap waarschuwt niet op tijd.

De regels voor de labels staan in [Labels](../developer/labels.md#later-work).

## 1. OVHcloud verhoogt het quotum

De eerste twee onderwerpen staan al in open issues, in de milestone "Vervolg: gescheiden omgevingen na uitbreiding bij OVHcloud".
Het antwoord van OVHcloud staat in #264.

| Onderwerp | Wat het oplevert | Uitwerking |
|---|---|---|
| Stage en prod in een eigen project | Een test raakt productie niet | De genoemde milestone |
| Integratielaag met managed Kafka in stage en prod | Verwijderde records verdwijnen ook daar uit Gold en de API | #280 |
| Een geteste upgrade van Kubernetes, met ruimte voor een extra node | Een upgrade in productie is dan geen eerste keer | [CMP-12 voor MKS in de EU-cloudanalyse](eu-cloud-checks.md#later) |

## 2. Een eerste klant tekent of betaalt

| Onderwerp | Wat het oplevert | Uitwerking |
|---|---|---|
| OVHcloud Startup Program aanvragen | Tegoed en hulp van een engineer in het eerste jaar. Deelnemen kan maar één keer, dus te vroeg aanvragen kost het tegoed | #318 en [de programma's van OVHcloud](ovhcloud-programmas.md) |

## 3. Een instelling neemt het platform in productie

Deze lijst volgt de richting stabiel en beheerd.
Die richting kiest per onderdeel de meest gangbare oplossing, en waar het kan een beheerde dienst.

| Onderwerp | Wat het oplevert | Uitwerking |
|---|---|---|
| Beheerde Harbor als registry voor het cluster | Een nieuwe pod start ook als een publieke registry uitvalt of een image verdwijnt | #439 |
| Eén schakelaar voor hoge beschikbaarheid | De API, de hub en de login blijven werken als één node uitvalt. Dat vraagt een cluster met meer nodes, en bij voorkeur meer zones | #411 |
| cert-manager op OVHcloud, en daarna meer pods voor de publieke Traefik | De publieke hosts blijven bereikbaar als één pod of node uitvalt. Nu bewaart Traefik de certificaten op een volume dat maar één node kan gebruiken | #674 |
| DuckLake eruit, nadat Iceberg de standaard is geworden (#639) | Eén tabelformaat om te bouwen, te testen en te beheren | [de spikes met tabelformaten](tabelformaten.md) |
| Versity als S3-proxy met Lakekeeper, dat per tabel een tijdelijke sleutel uitdeelt, zodra het lake op Iceberg staat en een sleutel per dienst te ruim is | Een gelekte sleutel opent één tabel, tot hij verloopt. Kijk eerst of OVHcloud dan STS heeft of DuckDB remote signing ondersteunt | [IAM-02 in de EU-cloudanalyse](eu-cloud-checks.md#keuze) |
| Het privé-endpoint voor objectopslag van OVHcloud, zodra het uit bèta is | Een bucket weigert dan volgens OVHcloud al het verkeer van buiten het eigen netwerk | [NET-01 in de EU-cloudanalyse](eu-cloud-checks.md#later) |
| Secrets met een verloopdatum, en een lezer die alleen zijn eigen secrets kan lezen | Een gelekt secret of token geeft minder toegang, en minder lang | [SEC-02 en SEC-03 in de EU-cloudanalyse](eu-cloud-checks.md#later) |
| Versleuteling van de bucket en een StorageClass met LUKS in de code | Nieuwe objecten en volumes staan bij OVHcloud als versleuteld gemeld | [ENC-01 en ENC-02 in de EU-cloudanalyse](eu-cloud-checks.md#later) |
| Een historietabel voor de vorige stand van het rapport | De vorige stand hangt niet meer af van de opslag van de tabel en van de bewaartermijn van het lake | [het dashboard van HR](../architecture/hr.md#het-dashboard) |
| De ODS met alleen de velden die een afnemer leest, of eerder als een koppeling een nieuw veld vraagt | Er staan minder persoonsgegevens buiten het lake, en de ODS kan per veld groeien | #708 |
| De lagen hernoemen naar `raw`, `cleansed`, `canonical` en `marts`, zodra de usecases van de demo de metaalnamen niet meer voorschrijven | De naam van een laag zegt wat erin staat. Hernoemen raakt ook het Kafka-topic, de S3-rechten en de data in brons | #708 |
| Een sandbox met alleen synthetische data, in een eigen catalogus of omgeving, zodra iemand een experiment wil doen | Een experiment raakt de lagen en echte data niet | #708 |
| Eén ontsluitingslaag, ook voor SaaS, webhooks en bestanden | Elke bron wordt één keer ontsloten voor lakehouse, servicebus en API | [wat niet gebouwd is](ontsluitingslaag.md#wat-niet-gebouwd-is) |
| Een eigen integratiecluster per omgeving op een andere cloud dan OVHcloud | De integratielaag staat ook daar los van het lakehouse, met Strimzi als standaard en managed Kafka als keuze van de instelling na een aparte proef. Dit volgt na de live runs van de opzet met één cluster, in #523 en #541 | #351 en [de integratielaag op een andere cloud](../architecture/integration.md#integratielaag-op-een-andere-cloud) |
| Objectopslag op Azure Blob in de kern, als een instelling op Azure in productie gaat | Het lake staat dan in de opslag van de provider in plaats van in Garage in het cluster | #690 en [de vergelijking van de clouds](../research/2026-12-29-vergelijking-clouds.md) |
| De klasse van de ingang als waarde in de chart en Zitadel via een `Ingress`, als een instelling het platform op een gedeeld cluster zet | Het platform gebruikt de ingang van dat cluster | #691 en [de vergelijking met een developer platform](../research/2026-12-24-vergelijking-developer-platform.md) |
| Flink van Kafka tot en met Silver, zodra Gold binnen seconden actueel moet zijn en het lake op Iceberg staat | De wachttijd van de batch verdwijnt | [wanneer Flink wel past](kafka-keuzes.md#wanneer-wel) |
| APISIX als gateway, zodra de portal uit een ander product komt | Een lichtere gateway met de configuratie als bestand in git | [de afgewezen aanpakken van integratie](../architecture/integration.md#afgewezen-aanpakken) |
| Apicurio Registry met JSON Schema en de regel `BACKWARD` | Een brekende wijziging valt op voordat een afnemer stukgaat | [het advies voor productie](kafka-keuzes.md#advies-voor-productie) |
| Een subdomein van de instelling, met een delegatie naar de DNS van het platform | Gebruikers herkennen de naam, en de instelling houdt hem bij een andere leverancier | #171 en [omgeving, regio en domein](../architecture/deploy.md#omgeving-regio-en-domein) |
| Een regio met drie zones, zoals Parijs, en managed PostgreSQL met het plan Production | De dienst kan de uitval van een datacenter overleven. In [een proef in Parijs](eu-cloud-checks.md#zones-van-de-nodes) stonden de twee databasenodes in twee zones, en een failover is niet getest | [DAT-01 en DAT-05 in de EU-cloudanalyse](eu-cloud-checks.md#later) en [omgeving, regio en domein](../architecture/deploy.md#omgeving-regio-en-domein) |
| De nachtelijke kopie buiten het cluster aan, de geheimen apart bewaard en elk jaar een hersteltest | Het platform komt ook terug na het verlies van het hele cluster | [het advies van de hersteltest](hersteltest.md#advies) |
| Een geoefend herstel van managed PostgreSQL, ook naar een tijdstip en vanuit de tweede regio, met de regio's van de back-up vast in de code | Het herstel van de beheerde database is bewezen. De hersteltest gebruikte PostgreSQL in het cluster | [DAT-03, DAT-04 en DAT-09 in de EU-cloudanalyse](eu-cloud-checks.md#later) en [niet getest in de hersteltest](hersteltest.md#niet-getest) |
| Versiebeheer op de bucket van het lake, een kopie in een andere regio, en op elke bucket een levenscyclusregel die onvoltooide uploads afbreekt | Een gewist bestand is terug te halen, het lake overleeft de uitval van een regio, en resten van uploads kosten geen opslag | [DAT-06 en DAT-07 in de EU-cloudanalyse](eu-cloud-checks.md#later) |
| Een herstel op Kubernetes van een andere aanbieder, en duidelijkheid over de voorwaarden bij een overstap | De instelling weet dat zij bij OVHcloud weg kan | [SOV-04 in de EU-cloudanalyse](eu-cloud-checks.md#later) |
| Pseudoniemen voor analisten in Gold | Zie het issue | #474 |
| Een beheerde dienst voor de operatortoegang, of Headscale met hoge beschikbaarheid | Operators kunnen erbij als één VM uitvalt | [CMP-17 voor VM's in de EU-cloudanalyse](eu-cloud-checks.md#later) en [toegang voor operators](../architecture/access.md#toegang-voor-operators) |
| Beheer-VM's met een vast ritme voor updates, een schijf met LUKS en een adres voor Atlantis dat een nieuwe VM overleeft | De VM's blijven bij, en een nieuwe Atlantis vraagt geen wijziging in de toegangslijst van de API | [CMP-02, CMP-19 en CMP-20 voor VM's in de EU-cloudanalyse](eu-cloud-checks.md#later) |
| Het account van OVHcloud gekoppeld aan Entra ID, voordat meer mensen beheerder worden | Beheerders loggen in met het account van de instelling | [IAM-07 in de EU-cloudanalyse](eu-cloud-checks.md#later) |
| Een verbinding met het netwerk van de instelling, zodra een bron daar staat | Het platform leest die bron zonder publieke ingang | [NET-02 in de EU-cloudanalyse](eu-cloud-checks.md#later) |
| Rollen afgeleid uit groepen in Entra ID | Wie uit dienst gaat, verliest de toegang zonder handwerk in Zitadel | [rollen uit groepen in Entra](zitadel-entra.md#rollen-uit-groepen-in-entra) |
| OpenMetadata met rollen uit Zitadel, datacontracten en asset checks | Data stewards zoeken en beschrijven data zonder Dagster | [wat nog ontbreekt in de datacatalogus](datacatalogus.md#wat-nog-ontbreekt) |
| Monitoring op stage en prod, op de beheer-VM's en op de verbinding via de mesh, met een ontvanger voor Alertmanager en met tracing | Een storing is zichtbaar voordat een afnemer belt | [OBS-06, en CMP-09 en CMP-10 voor VM's in de EU-cloudanalyse](eu-cloud-checks.md#later) en [de alerts bij deployment](../06-deployment.md#alerts) |
| Metrics van de beheerde Postgres via het endpoint van OVHcloud op poort 9273, en kubelet-certificaten van een CA | De metrics zijn volledig zonder rol in de database, en de agent controleert met welke node hij praat. Het endpoint is alleen uit de [gids](https://docs.ovhcloud.com/en/guides/public-cloud/databases/service-metrics-with-prometheus.md) bekend | [Postgres-metrics op OVHcloud](../06-deployment.md#postgres-metrics-on-ovhcloud) |
| Metrics en logs op S3 volgens de voorgestelde bewaartermijnen, met een kopie buiten het cluster en dashboards voor servicebus en platform samen | Een beheerder kan een storing of inbraak ook later nog onderzoeken. Een vergrendelde bucket is een richting die eerst een eigen test vraagt | [OBS-02, OBS-07 en OBS-08 in de EU-cloudanalyse](eu-cloud-checks.md#bewaartermijn-van-logs) en [startpagina en monitoring](../architecture/deploy.md#startpagina-en-monitoring) |
| Auditlogs van Kubernetes, PostgreSQL, OKMS en het account van OVHcloud, en het access log van de bucket | Achteraf is te zien welk account of welke dienst iets las of wijzigde | [IAM-06 en OBS-05 in de EU-cloudanalyse](eu-cloud-checks.md#later) |
| Export en opslag van de netwerkstromen uit Hubble | Achteraf is te zien welke pod met welk adres sprak | [NET-03 in de EU-cloudanalyse](eu-cloud-checks.md#later) |
| Een tweede factor bij het inloggen (MFA) afdwingen, in elk geval voor beheerders en daarnaast voor de accounts die de instelling kiest | Een gestolen wachtwoord is niet genoeg om binnen te komen | [het advies uit de AOF-notitie](aof-verdediging.md#later) |
| Een grens voor uitgaand verkeer in de namespace `srdp`, en een smallere uitzondering in `integration` | Een overgenomen dienst kan geen data naar een onbekend adres sturen | [het advies uit de AOF-notitie](aof-verdediging.md#later) |
| Lokmiddelen met een alarm, zoals een nep-sleutel, zodra alerts een ontvanger hebben (#726) | Een aanvaller die rondkijkt, verraadt zichzelf | [het advies uit de AOF-notitie](aof-verdediging.md#later) |
| Misbruik herkennen en blokkeren terwijl het gebeurt, zodra iemand de meldingen leest | Een aanval stopt eerder dan bij onderzoek achteraf | [het advies uit de AOF-notitie](aof-verdediging.md#later) |
| Een zelftoets met delen van het volwassenheidsmodel van de CSA, samen met de instelling | De instelling ziet welke maatregelen zij zelf nog moet regelen | [delen die bij ons passen](aof-verdediging.md#delen-van-het-fraf-die-bij-ons-passen) |
| Een norm voor beschikbaarheid, met een supportniveau dat daarbij past | De instelling weet welke uitval zij accepteert en hoe snel er hulp is | [OPS-03 en OPS-05 in de EU-cloudanalyse](eu-cloud-checks.md#later) |
| Schriftelijke antwoorden van OVHcloud over de versleuteling van Databases, de scope van het certificaat en de plaats van logs en metadata | Het besluit over echte data steunt op bewijs, waar de bronnen elkaar nu tegenspreken of zwijgen | [ENC-03, SOV-02 en SOV-06 in de EU-cloudanalyse](eu-cloud-checks.md#later) |
| Een koppelstap met directe test voor een echte bron, en een kolom voor herkomst zodra echte en synthetische rijen samenkomen | Een fout in de koppeling blijkt voor de eerste run, en testdata is te herkennen | [les 13 uit #446](../research/2026-12-24-datavloot-en-open-source-platforms.md#wat-wij-ervan-leren) |
| De validator van SURF op de OEAPI, zodra een instelling aansluit op SURFeduhub | Een afwijking van de OEAPI blijkt voor de aansluiting. Of de validator OEAPI v6 kent, is niet nagegaan | [les 16 uit #446](../research/2026-12-24-datavloot-en-open-source-platforms.md#wat-wij-ervan-leren) |
| Kaoto als kijkvenster op de Camel-routes, zodra een beheerder ze wil volgen zonder YAML te lezen | Een route is als plaat te zien. Of Kaoto onze Java-beans toont, is niet nagegaan | [les 16 uit #446](../research/2026-12-24-datavloot-en-open-source-platforms.md#wat-wij-ervan-leren) |

## 4. Een tweede instelling of een extern team komt op hetzelfde platform

De uitwerking van deze drie onderwerpen staat in [de vergelijking met een gedeeld developer platform](../research/2026-12-24-vergelijking-developer-platform.md).

| Onderwerp | Wat het oplevert | Uitwerking |
|---|---|---|
| Een sjabloon per tenant, met namespace, quotum, rechten en netwerkregels | Een team kan de andere teams op het cluster niet verdringen of bereiken | Nog geen issue |
| Beleid met een tool zoals Kyverno | Een fout in de manifesten van een ander valt op voordat hij schade doet | Nog geen issue |
| Inloggen via een onderwijsfederatie | Gebruikers van meer instellingen en gasten loggen in met hun eigen account | Nog geen issue |

## 5. Een tweede domein, zoals onderwijsdata, komt op hetzelfde lakehouse

| Onderwerp | Wat het oplevert | Uitwerking |
|---|---|---|
| `hr-seed reset` verwijdert alleen de tabellen en de dlt-state van HR | Een reset van HR laat de tabellen van het andere domein staan | #460 |
| Een commando dat een nieuw project aanmaakt, met een versietag en een lockbestand | Een nieuw domein begint niet als kopie van een voorbeeld | [ADR-0011](../adr/0011-project-onboarding-and-extension.md) en [les 11 uit #446](../research/2026-12-24-datavloot-en-open-source-platforms.md#wat-wij-ervan-leren) |

## 6. Er komt een nieuwe manier om het lake te lezen of te beheren

Elk onderwerp heeft een eigen moment, en Quack on Demand en de MCP-server voor data zijn kandidaten uit #446.

| Onderwerp | Wat het oplevert | Uitwerking |
|---|---|---|
| [Quack on Demand](https://github.com/starlake-ai/qod), zodra SQL-clients direct op het lake moeten lezen en de catalogus tijdelijke toegang tot de opslag uitgeeft | Rechten per tabel, rij en kolom boven het lake, zonder eigen bouw | De reden dat het nu afvalt staat in #630 |
| Cube als semantische laag, zodra een tweede afnemer dezelfde definities nodig heeft | Elke BI-tool gebruikt dezelfde definitie. Cube leest de ODS voor de actuele stand, en Trino op Iceberg als ook historie nodig is | [de spikes met een semantische laag](semantische-laag.md) |
| Een platform-API voor agents, met `consumer-mcp`, `devops-mcp`, skills en een kleine UI, zodra #677 klaar is en een team of een externe afnemer het platform met een agent wil gebruiken | Een afnemer vindt datasets zonder toegang tot de data, en een beheerder bedient het platform met een agent | #678 |
| Data bevragen via een MCP-server die alleen leest, zodra rechten per gebruiker op de data werken | Een agent ziet alleen wat de gebruiker mag zien | [les 15 uit #446](../research/2026-12-24-datavloot-en-open-source-platforms.md#wat-wij-ervan-leren) |
| Het beheerde Lakehouse van OVHcloud in plaats van Lakekeeper, zodra die dienst uit de alpha is met een openbaar tarief, Iceberg de standaard is (#639) en een instelling ervoor kiest | OVHcloud beheert dan de catalogus en de opslag van het lake. De HR-keten draaide er al op, met twee omwegen die nog in het platform moeten | #740 en [de spike](ovhcloud-beheerd-lakehouse.md) |

## 7. Een voorwaarde uit de spike met OpenLakeForge treedt in

Elk onderwerp heeft een eigen moment, en de redenen staan in [het advies van spike #602](openlakeforge.md#advies-per-onderdeel).

| Onderwerp | Wat het oplevert | Uitwerking |
|---|---|---|
| Projectcode uitrollen als vaste revisie, zodra een team dat wil zonder een release van het hele platform | Een wijziging in projectcode staat sneller op een omgeving | Nog geen issue |
| Geheugen per run naast de limiet tonen, zodra runs op Kubernetes tegen hun limiet lopen en Prometheus het verbruik per pod bewaart | Een limiet volgt uit gemeten verbruik | Nog geen issue |

## Volledig Europees

Voor later werk zijn er twee richtingen, [stabiel en beheerd](#3-een-instelling-neemt-het-platform-in-productie) en volledig Europees.
Volledig Europees kiest per onderdeel software van een Europese maker, met open broncode en weinig lock-in.
Een instelling kan de richtingen per onderdeel mengen.

De scores komen van [EU Sovereignty Score](https://eusovereigntyscore.eu/nl), opgehaald op 23 december 2026.
Drie deelscores tellen hier mee, elk van 0 tot 100.

- **J** is de jurisdictie van de maker en zijn eigenaren.
- **L** is de vrijheid van lock-in.
- **B** is de soevereiniteit van broncode en runtime.

Een kandidaat past als J 100 is en L en B elk minstens 80 zijn.
Die grens is onze eigen keuze.
De deelscores voor dataresidentie en sleutels laten wij weg, omdat wij de software zelf draaien.

| Onderwerp | Europese kandidaat | J / L / B | Past | Wat het vraagt of kost |
|---|---|---|---|---|
| Dataplatform als geheel | [Stackable](https://eusovereigntyscore.eu/nl/vendors/stackable), Duitsland | 100 / 90 / 100 | Ja | Dekt op papier van onze stack alleen Kafka en Trino, en vraagt Kubernetes. Het advies is Stackable [niet als basis te nemen](kafka-keuzes.md#waarom-stackable-afviel) |
| Engine en tabelformaat | [DuckDB](https://eusovereigntyscore.eu/nl/vendors/duckdb) met DuckLake, Nederland | 100 / 100 / 100 | Ja | Dit draait nu al, en DuckLake heeft geen eigen score. Apache Iceberg scoort 10 / 80 / 65, omdat de stichting Amerikaans is |
| Catalogus van de tabellen | Lakekeeper, Duitsland | Geen score | Onbekend | Alleen nodig bij Iceberg, en een keuze per deploy sinds #382. Apache Polaris scoort 10 / 80 / 65 |
| Opslag | [Garage](https://eusovereigntyscore.eu/nl/vendors/garage), Frankrijk | 100 / 95 / 100 | Ja | Zit al in SRDP. In productie beheert de instelling dan zelf de opslag en de back-up |
| PostgreSQL | [PostgreSQL](https://eusovereigntyscore.eu/nl/vendors/postgresql-selfhost), zelf gehost | 100 / 100 / 100 | Ja | Back-up en herstel worden eigen werk. De operator CloudNativePG scoort 10 / 80 / 65 |
| Ontsluiting van bronnen | [dlt](https://eusovereigntyscore.eu/nl/vendors/dlthub), Duitsland | 100 / 70 / 90 | Net niet | Dit draait nu al. Voor CDC is geen Europese vervanger van Debezium (10 / 80 / 65) gevonden |
| Orkestratie | [Kestra](https://eusovereigntyscore.eu/nl/vendors/kestra), Frankrijk | 100 / 80 / 90 | Ja | Kent geen assets zoals Dagster (10 / 80 / 75), dus alle pijplijnen moeten om |
| Broker | Apache Kafka via Stackable, Duitsland | 100 / 90 / 100 voor Stackable | Ja, voor de leverancier | De code van Kafka blijft van een Amerikaanse stichting en scoort 10 / 80 / 75. Stackable [valt af als basis](kafka-keuzes.md#waarom-stackable-afviel) |
| Integratie-engine | [Frank!Framework](https://eusovereigntyscore.eu/nl/vendors/frank-framework), Nederland | 100 / 95 / 100 | Ja | Heeft onderdelen voor Kafka, SFTP en SOAP. Pad D kiest Apache Camel (10 / 80 / 65), dus de koppelingen van #98 en #103 moeten dan om |
| Gateway | [Otoroshi](https://eusovereigntyscore.eu/nl/vendors/otoroshi), Frankrijk | 100 / 100 / 100 | Ja | Controleert JWT's tegen een externe login, en de portal is een apart product, Daikoku. Gravitee scoort 10 / 60 / 65 |
| Berichtschema's | Karapace van Aiven, Finland | Geen score | Onbekend | Open broncode, met ondersteuning voor Avro, JSON Schema en Protobuf. Aiven als bedrijf scoort 70 / 60 / 35 |
| Inlogdienst | [Zitadel](https://eusovereigntyscore.eu/nl/vendors/zitadel), Zwitserland | 100 / 100 / 90 | Ja | Dit draait nu al |
| Bron van de accounts | [Nubus](https://eusovereigntyscore.eu/nl/vendors/nubus) van Univention, Duitsland | 100 / 95 / 100 | Ja | Vervangt Entra ID (10 / 40 / 15), en dat besluit gaat over de hele instelling. Zolang Entra ID blijft, staat Zitadel ertussen |
| Datacatalogus | [EntryScape Catalog](https://eusovereigntyscore.eu/nl/vendors/entryscape-catalog), Zweden | 100 / 80 / 100 | Ja | Beschrijft datasets volgens DCAT-AP, en lineage uit de pijplijn is niet nagegaan. OpenMetadata scoort 10 / 80 / 75 |
| Monitoring | [Prometheus](https://eusovereigntyscore.eu/nl/vendors/prometheus), Europese gemeenschap | 100 / 95 / 100 | Ja | Voor dashboards is geen passende kandidaat gevonden. Grafana, Loki en Alloy scoren 10 / 60 / 65, en [het deploymentdocument](../architecture/deploy.md#startpagina-en-monitoring) legt uit waarom de demo ze toch gebruikt |
| Kubernetes | [Gardener](https://eusovereigntyscore.eu/nl/vendors/gardener), Duitsland, of [K3s](https://eusovereigntyscore.eu/nl/vendors/k3s) van SUSE, Luxemburg | 100 / 95 / 100 en 100 / 80 / 100 | Ja | De instelling of een partner beheert de clusters zelf |
| Cloud | [OVHcloud](https://eusovereigntyscore.eu/nl/vendors/ovhcloud), Frankrijk | 100 / 60 / 55 | Nee | Europees met gesloten software, en met open software erop blijft een overstap mogelijk. Hetzner en Aruba Cloud hebben dezelfde totaalscore van 75 |
| Code en images | [Forgejo](https://eusovereigntyscore.eu/nl/vendors/forgejo) met [Woodpecker CI](https://eusovereigntyscore.eu/nl/vendors/woodpecker-ci), Duitsland | 100 / 95 / 100 en 100 / 85 / 100 | Ja | Vervangt GitHub. Lighthouse ondersteunt Forgejo nog niet, zoals [een spike in lighthouse](https://github.com/CorneeldH/lighthouse/issues/1123) beschrijft |
| Secrets | Geen kandidaat gevonden | Geen | Nee | OpenBao is open en zelf te draaien, en scoort 10 / 80 / 65. De secret manager van STACKIT is Duits en gesloten, en scoort 100 / 40 / 55 |
| Semantische laag | Geen kandidaat gevonden | Geen | Nee | Cube scoort 10 / 80 / 75. Definities als views in DuckDB of PostgreSQL vermijden een extra product |

### Welk risico telt

De maintainer accepteert Dagster, Kafka en Debezium als keuze, ook met een lage score voor jurisdictie.
Alle drie hebben een Apache 2.0-licentie en draaien op eigen servers.
Een versie die wij al gebruiken, blijft onder die licentie beschikbaar.
Het risico zit in nieuwe versies en in de images.

| Onderdeel | Wie erachter zit | Risico op een andere licentie | Terugval |
|---|---|---|---|
| Kafka | Apache Software Foundation | Laag, want geen bedrijf bezit het project | Ondersteuning van een Europese partij, zoals Stackable |
| Debezium | Commonhaus Foundation | Laag, om dezelfde reden | Periodiek ophalen met dlt, zonder verwijderde records |
| Dagster | Dagster Labs. Prefect kondigde in juli 2026 de overname aan | Hoger, want één bedrijf bepaalt de koers | Een fork als die er komt, en anders Airflow of Kestra |

GitHub is een ander soort risico.
Dat is een dienst die een ander beheert, dus een fork of een oude versie helpt niet.

### Hoe je de scores leest

De twee richtingen botsen vooral bij beheerde diensten.
Een beheerde dienst van een Europese cloud scoort goed op jurisdictie en laag op lock-in en broncode.
Volledig Europees betekent dus meer zelf beheren, of ondersteuning inkopen bij de maker, zoals bij Stackable.

De J van 10 bij Apache- en CNCF-projecten volgt uit het land van de stichting.
De site geeft die score ook als je de software zelf in Europa draait.
De broncode blijft dan open en vrij te gebruiken.

EU Sovereignty Score is een private catalogus van Accans B.V. en geen keurmerk.
Een aanbesteding vraagt een eigen toets, bijvoorbeeld met het instrument van DICTU.
[ADR-0021](../adr/0021-ovhcloud-production-deployment.md) past dat instrument toe op de diensten van OVHcloud.

Van de Europese kandidaten draaien nu DuckDB met DuckLake, dlt, PostgreSQL en Zitadel in de demo.
Lakekeeper is getest in spike #94 en is een keuze per deploy (#382).
De andere kandidaten zijn alleen op papier vergeleken.
