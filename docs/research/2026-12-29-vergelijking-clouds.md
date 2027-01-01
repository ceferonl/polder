# Vergelijking van de clouds en advies per onderdeel (#351)

Deze notitie vergelijkt de testruns op Azure en Scaleway met OVHcloud, en geeft per onderdeel een advies.
Een gedeeld developer platform staat erbij als vergelijking op papier, uit [de notitie van #343](2026-12-24-vergelijking-developer-platform.md), want daar is geen testrun.

## Kern

- Het lakehouse en de integratielaag draaiden op 27 december 2026 met een groene testset op Azure en Scaleway.
- Azure heeft geen S3-API.
  De testrun gebruikte daar Garage in het cluster, en productie vraagt een backend op Blob ([#690](https://github.com/ceferonl/polder/issues/690)).
- Een beheerde PostgreSQL zonder superuser vroeg op elke cloud een aanpassing, en daarna werkte zij.
  Op OVHcloud raakte die aanpassing alleen de monitoring.
- Na een herstart van een codeserver kent de webserver van Dagster de nieuwe assets niet ([#692](https://github.com/ceferonl/polder/issues/692)).
- Zitadel blijft de login en Strimzi is de standaard voor Kafka.
  Entra ID is op Azure en Scaleway niet getest.
- Een developer platform is alleen op papier beoordeeld.

## Wat er gedraaid heeft

| Run | Regio | Kubernetes | Testset | PR |
|---|---|---|---|---|
| [Azure, lakehouse, 24 december 2026](../demo/testrun-azure.md#uitkomst-van-de-testrun-van-24-december-2026) | `swedencentral` | 1.35.10 | 14 van 14 | [#452](https://github.com/ceferonl/polder/pull/452) |
| [Azure, integratielaag, 27 december 2026](../demo/testrun-azure.md#uitkomst-van-de-testrun-van-27-december-2026) | `swedencentral` | 1.35.10 | 20 groen, 3 overgeslagen | [#657](https://github.com/ceferonl/polder/pull/657) |
| [Scaleway, lakehouse, 24 december 2026](../demo/testrun-scaleway.md#uitkomst-van-de-testrun-van-24-december-2026) | `nl-ams` | 1.37.4 | 14 van 14 | [#456](https://github.com/ceferonl/polder/pull/456) |
| [Scaleway, integratielaag, 27 december 2026](../demo/testrun-scaleway.md#uitkomst-van-de-testrun-van-27-december-2026) | `nl-ams` | 1.37.4 | 20 groen, 3 overgeslagen | [#652](https://github.com/ceferonl/polder/pull/652) |
| [OVHcloud, integratielaag op dev, 25 december 2026](../reference/integratielaag-op-dev.md#test-van-de-keten-op-25-december-2026) | RBX | 1.35.11 | keten getest met de `padd-*`-recepten | [`integratielaag-op-dev.md`](../reference/integratielaag-op-dev.md) |

Elke run op Azure en Scaleway was een verse installatie.
Op dev bij OVHcloud was de integratielaag op 25 december 2026 een verse installatie, en het lakehouse kreeg die dag een upgrade.
De versies van Kubernetes en PostgreSQL verschillen per run.
PostgreSQL was 18 op Azure, 17 op Scaleway en 18.7 op dev bij OVHcloud.
Azure en Scaleway zijn na de run afgebroken.

De kolom OVHcloud steunt op losse metingen.
Het hele profiel `integratie` van de testset heeft daar niet gedraaid.
Naast de keten op dev zijn dit die metingen.

- Dev is op 27 december 2026 als [verse installatie](../reference/integratielaag-op-dev.md#verse-installatie-met-de-publieke-ingang-op-27-december-2026) in RBX gebouwd, met Kubernetes 1.35.11.
  Die dag slaagde ook de [login met Entra ID](../reference/zitadel-entra.md).
- Het netwerk en de ingang van dev zijn op 23 en 24 december 2026 [gemeten](../reference/ovhcloud-lakehouse.md#metingen-op-dev), met Kubernetes 1.35.11.
  Dat was een nieuwe installatie met daarna upgrades.
- Het uitgaande verkeer van dev is op 23 december 2026 [gemeten](../reference/ovhcloud-netwerkproeven.md), op de draaiende omgeving.
- Dev kreeg op 25 december 2026 [andere S3-sleutels](../06-deployment.md#pad-c-one-s3-key-per-service), als upgrade van chart `0.1.0-rc.9` naar `0.1.0-rc.11`.
- De monitoring en de secrets van dev zijn op 25 december 2026 [gemeten](../06-deployment.md#pad-c-monitoring-on-dev), met Kubernetes 1.35.11.
  De monitoring was een verse installatie.
- De [hersteltest](../reference/hersteltest.md) van 24 en 25 december 2026 liep op een verse installatie in GRA11, met Kubernetes 1.36.6 en PostgreSQL in het cluster.

De oordelen in de tabellen betekenen dit.

- "Werkte" is zonder aanpassing aan het platform.
- "Omweg" is met een aanpassing of een vervanger.
- "Faalde" is rood in de laatste meting.
- "Niet getest" is geen meting.
- "Op papier" is geen testrun.

## Onderdelen

| Onderdeel | OVHcloud | Azure | Developer platform (op papier) | Scaleway | Advies |
|---|---|---|---|---|---|
| Kubernetes en nodes | Werkte. De keten draaide op Managed Kubernetes. | Werkte. Alles paste op vijf nodes `Standard_D4s_v6` in AKS. | Op papier. Een namespace met een quotum, en elke container heeft een limiet nodig. | Werkte. Kapsule op drie nodes `PRO2-S`. | Beheerd cluster van de provider, met amd64-nodes zonder gedeelde processor. `DEV1-L` was op 27 december 2026 te traag voor het lakehouse, en de integratielaag is op `DEV1-L` niet getest. |
| Netwerk en toegang tot de Kubernetes-API | Werkte. Publieke API met een IP-restrictie, en een operatorroute via de mesh. | Werkte. Publieke API met een lijst van IP-reeksen. | Op papier. Het platform levert het netwerk en de inlog. | Werkte. Een ACL op de API, en een Public Gateway voor uitgaand verkeer. | Per provider. Een lijst met adressen is genoeg voor een test, een mesh voor productie. |
| Ingang en load balancer | Werkte. Publieke Traefik achter een load balancer. | Werkte. Een vast IP-adres via twee annotaties op Traefik. | Op papier. De gedeelde ingang vraagt de klasse als waarde in de chart. | Werkte. De cloud controller maakt de load balancer. | Traefik uit de chart op een eigen cluster. Op een gedeeld cluster de ingang van het platform ([#691](https://github.com/ceferonl/polder/issues/691)). |
| DNS en certificaten | Werkte. Een eigen zone met external-dns en Let's Encrypt. Dev kreeg de certificaten na een herstart van Traefik. | Werkte. Een zone bij OVHcloud en Let's Encrypt. | Op papier. Het platform regelt beide. | Werkte. Let's Encrypt op een `sslip.io`-domein, zonder external-dns. | Let's Encrypt via Traefik, en een zone die de instelling kiest. |
| PostgreSQL | Werkte. De beheerder van de beheerde PostgreSQL maakt rollen en databases. De aanpassing voor de monitoring staat bij Monitoring. | Omweg. Zonder superuser waren `setup.pgOptions` en `setup.templateSql` nodig. | Op papier. Een operator zoals CloudNativePG, met een superuser. | Omweg. Zonder superuser zet een `postRenderer` `createrole_self_grant`. | De beheerde PostgreSQL van de provider, met `setup.pgOptions` en waar nodig `setup.templateSql`. |
| Objectopslag | Werkte. Object Storage met de S3-API. | Omweg. Garage in het cluster, want Azure heeft geen S3-API. | Op papier. De S3-API in het cluster, met `url_style` op `path`. | Werkte. Een bucket met de S3-API. | De S3-dienst van de provider. Op Azure een backend op Blob ([#690](https://github.com/ceferonl/polder/issues/690)), want Garage met één replica past niet bij productie. |
| Secrets | Werkte. OKMS Secret Manager met External Secrets. | Werkte. Key Vault met workload identity. | Op papier. Versleuteld in Git of in een secret manager. | Werkte. Secret Manager met een IAM-applicatie. | De kluis van de provider met External Secrets, en workload identity waar die er is. |
| Uitrol | Werkte. Flux uit git. | Omweg. Helm vanaf de machine van de beheerder, zonder GitOps-leaf. | Op papier. Een gedeelde Flux of Argo CD. | Werkte. Flux uit git. | Flux, met een map per cloud. Helm vanaf een machine alleen voor een test. |
| OpenTofu en state | Werkte. De state staat in een bucket. | Omweg. De state is een lokaal bestand. | Op papier. Een tenant bouwt geen cluster. | Werkte. De bootstrap maakt een state-bucket. | Een map per cloud, met de state in een bucket. |
| Images | Werkte. Chart en images komen uit `ghcr.io`. | Omweg. De projectimages kwamen uit de platformrelease, en `azure-up` verpakte de chart uit de branch. | Op papier. Het platform heeft vaak een eigen registry met een cache. | Werkte. Images uit `ghcr.io`. | `ghcr.io` op elke cloud. |
| Login | Werkte. Zitadel met Entra ID als upstream-IdP. | Werkte. Zitadel in de testset, zonder Entra ID. | Op papier. Zitadel draait in de namespace. | Werkte. Zitadel in de testset, zonder Entra ID. | Zitadel, met Entra ID als upstream-IdP. |
| Dagster, dlt, Marquez, API en dashboard | Omweg. De webserver toonde oude sensoren tot een reload met de hand. De rest werkte zonder aanpassing. Het dashboard is niet getest. | Omweg. Het recept herstart de webservers van Dagster. De rest werkte zonder aanpassing. Het dashboard is niet getest. | Op papier. De chart draait ze in de namespace. | Omweg. Het recept herstart de webservers van Dagster. De rest werkte zonder aanpassing. Het dashboard is niet getest. | De chart, zonder verschil per cloud. De afwijking van de webserver is op elke cloud gelijk ([#692](https://github.com/ceferonl/polder/issues/692)). |
| Kafka | Omweg. De beheerde Kafka kent geen rechten op consumer groups, dus de testset is ingesteld om die controle over te slaan. | Werkte. Strimzi in het cluster van het lakehouse. | Op papier. Een gedeeld cluster met rechten per gebruiker. | Werkte. Strimzi met drie brokers. | Strimzi als standaard. Beheerde Kafka is een keuze van de instelling na een aparte proef. |
| Kafka Connect met Debezium | Werkte. Een eigen Connect met mTLS. | Werkte. De CDC-events kwamen aan. | Op papier. Connect draait als Deployment in de namespace. | Werkte. De CDC-keten was groen. | Zelf draaien uit de chart. |
| Camel en Gravitee | Werkte. SOAP-bericht, CSV-levering en gateway. | Werkte. SOAP-bericht, CSV-levering en gateway. | Op papier. Beide draaien zelf in de namespace. | Werkte. SOAP-bericht, CSV-levering en gateway. | Zelf draaien uit de charts. |
| Gold-ODS | Werkte. In de hersteltest hadden gold en de ODS bij de back-up evenveel medewerkers en contracten. | Werkte. De ODS was gelijk aan gold. | Op papier. Niet uitgewerkt. | Werkte. De ODS was gelijk aan gold. | Een database op dezelfde beheerde PostgreSQL. |
| Monitoring | Omweg. Alle targets stonden op `up`, met `pgMonitor` uit, dus zonder de grootte van de databases en de WAL. | Niet getest. De monitoring van de integratielaag stond uit. | Op papier. Metrics en logs zijn centraal. | Niet getest. De monitoring van de integratielaag stond uit. | De eigen stack. Voor productie buiten OVHcloud is een uitrol per provider nodig. |

## Koppelingen

De adressen, de logins en de certificaten staan in [Koppelingen per omgeving](../demo/testrun-azure.md#koppelingen-per-omgeving) voor Azure en in [Koppelingen van de integratielaag](../demo/testrun-scaleway.md#koppelingen-van-de-integratielaag) voor Scaleway.

| Koppeling | OVHcloud | Azure | Developer platform (op papier) | Scaleway |
|---|---|---|---|---|
| Internet naar de ingang | Werkte. De API antwoordde publiek met een certificaat van Let's Encrypt. | Werkte. De certificaten in de testset waren geldig. | Op papier. Een `Ingress` met de klasse van het platform. | Werkte. Via de load balancer. |
| Internet naar de gateway en de portal | Werkte. Gemeten op dev op 27 december 2026. | Niet getest. De gateway heeft geen publieke route. | Op papier. Gravitee staat achter de gedeelde ingang. | Niet getest. De gateway heeft geen publieke route. |
| Nodes naar internet | Werkte. Het uitgaande verkeer van dev ging via de eigen gateway. | Werkte. De installatie haalde images en certificaten op. | Op papier. Vaak dicht, met een regel per bestemming. | Werkte. Via de Public Gateway. |
| Beheerder naar de Kubernetes-API | Werkte. Via de IP-restrictie en via de mesh. | Werkte. Via de lijst met IP-reeksen. | Op papier. Inloggen met OIDC. | Werkte. Via de ACL, die het recept bijwerkt na een nieuw IP-adres. |
| External Secrets naar de kluis | Werkte. Alle ExternalSecrets van de monitoring waren gesynchroniseerd. | Werkte. Key Vault met een federated credential, zonder wachtwoord of token. | Op papier. Niet uitgewerkt. | Werkte. Met de provider `scaleway`. |
| Setup, Dagster, Marquez en Zitadel naar PostgreSQL | Werkte. Beheerde PostgreSQL met `verify-full`. | Omweg. `setup.pgOptions` en `setup.templateSql`. | Op papier. Een andere host, beheerrol en CA. | Omweg. `createrole_self_grant` via een `postRenderer`. |
| Dagster naar de objectopslag (schrijven) | Werkte. De job `chain_job` slaagde. | Omweg. Garage in het cluster. | Op papier. Een S3-gebruiker met schrijfrecht. | Werkte. Met de sleutel van de schrijfapplicatie. |
| Apps naar de objectopslag (lezen) | Werkte. `just padc-s3-key-check dev` slaagde. | Omweg. Garage in het cluster, en een app kon niet schrijven. | Op papier. Een tweede S3-gebruiker met leesrecht. | Werkte. Met de sleutel van de leesapplicatie. |
| Apps naar de catalogus | Werkte. `just entra-check dev` las de tabelnamen via de API. | Werkte. De testset las data en een app kon niet schrijven. | Op papier. Dezelfde rol, als er een superuser is. | Werkte. Met de rol `ducklake_reader`. |
| oauth2-proxy naar Zitadel | Werkte. De login slaagde op dev. | Werkte. OIDC op het eigen domein. | Op papier. Niet uitgewerkt. | Werkte. De login ging naar Zitadel. |
| Zitadel naar Entra ID | Werkte. Getest op dev op 23 en 27 december 2026. | Niet getest. De IdP was niet ingericht. | Op papier. Uitgaand verkeer naar Entra ID vraagt vaak een eigen regel. | Niet getest. De login met Entra ID zat niet in de run. |
| Dagster naar Marquez | Werkte. Marquez had 17 jobs in de hersteltest. | Werkte. De lineage stond in Marquez. | Op papier. Niet uitgewerkt. | Werkte. De lineage stond in Marquez. |
| Debezium naar de HR-bron | Werkte. Een wijziging in de bron kwam in het CSV-bestand. | Werkte. De CDC-events kwamen aan. | Op papier. Logische replicatie, en de rol vraagt een superuser. | Werkte. De CDC-keten was groen. |
| Kafka Connect naar Kafka | Werkte. Met mTLS naar de beheerde Kafka. | Werkte. Met mTLS naar Strimzi. | Op papier. Met mTLS per gebruiker. | Werkte. Met mTLS naar Strimzi. |
| Dagster naar Kafka | Werkte. De run las de wijziging via CDC. | Werkte. De CDC-keten en de levering van UC3 waren groen. | Op papier. Met mTLS per gebruiker. | Werkte. De CDC-keten en de levering van UC3 waren groen. |
| Camel en UC3 naar Kafka | Werkte. SOAP-bericht en CSV-levering. | Werkte. SOAP-bericht en CSV-levering. | Op papier. Met mTLS per gebruiker. | Werkte. SOAP-bericht en CSV-levering. |
| Toegangscontrole van Kafka | Faalde. De groepscontrole was rood op 25 december 2026, de andere twee controles groen. De testset is sinds PR [#578](https://github.com/ceferonl/polder/pull/578) ingesteld om die controle over te slaan ([#552](https://github.com/ceferonl/polder/issues/552)). | Werkte. De controle in de testset was groen. | Op papier. Vraagt een recht per consumer group. | Werkte. De controle in de testset was groen. |
| UC3 naar de gateway | Werkte. UC3 leverde 200 medewerkers. | Werkte. De levering van UC3 was groen. | Op papier. Niet uitgewerkt. | Werkte. De levering van UC3 was groen. |
| UC3 naar PostgreSQL | Werkte. De tweede levering bevatte alleen de wijziging. | Werkte. De levering van UC3 was groen. | Op papier. Niet uitgewerkt. | Werkte. De levering van UC3 was groen. |
| Gateway naar de OEAPI | Werkte. 200 met een token en 401 zonder. | Werkte. De gateway gaf OEAPI v2. | Op papier. Binnen de namespace verandert niets. | Werkte. De gateway gaf OEAPI v2. |
| Gold naar de ODS | Werkte. In de hersteltest hadden gold en de ODS bij de back-up evenveel rijen. | Werkte. De ODS was gelijk aan gold. | Op papier. Niet uitgewerkt. | Werkte. De ODS was gelijk aan gold. |
| Gravitee naar PostgreSQL | Werkte. Gravitee gebruikte 20 verbindingen. | Werkte. De gateway draaide op de beheerde PostgreSQL. | Op papier. Niet uitgewerkt. | Werkte. De gateway draaide op de beheerde PostgreSQL. |
| Metrieken naar Prometheus | Omweg. Alle targets stonden op `up`, met `pgMonitor` uit, dus zonder de grootte van de databases en de WAL. | Niet getest. De monitoring van de integratielaag stond uit. | Op papier. Een eigen stack is grotendeels dubbel. | Niet getest. De monitoring van de integratielaag stond uit. |

## Afwijkingen en hun plek

| Afwijking | Gezien op | Plek | Reden | Issue |
|---|---|---|---|---|
| Azure heeft geen S3-API. | Azure | kern | De opslag van het lake kent alleen lokaal en S3. | [#690](https://github.com/ceferonl/polder/issues/690) |
| De webserver van Dagster kent nieuwe assets niet. | Azure, Scaleway en dev bij OVHcloud | kern | Het gedrag hangt niet van de cloud af. | [#692](https://github.com/ceferonl/polder/issues/692) |
| De klasse van de ingang en de route naar Zitadel staan vast op Traefik. | Developer platform (op papier) | kern | Een gedeeld cluster heeft een eigen ingang. | [#691](https://github.com/ceferonl/polder/issues/691) |
| De beheerder van PostgreSQL is geen superuser. | OVHcloud, Azure en Scaleway | kern | Opgelost met `setup.pgOptions` en `setup.templateSql`, dus er staat geen apart issue open. Op OVHcloud staat `monitoring.postgresExporter.pgMonitor` uit, waardoor enkele metrieken ontbreken. | [#401](https://github.com/ceferonl/polder/issues/401) |
| Niet elke container had een limiet voor CPU en geheugen. | Developer platform (op papier) | kern | Een quotum weigert pods zonder limiet. Het issue is gesloten. | [#410](https://github.com/ceferonl/polder/issues/410) |
| Niet elk Kafka-topic had een `cleanup.policy`. | Developer platform (op papier) | kern | Een gedeeld cluster kan `compact` als standaard hebben. Het issue is gesloten. | [#409](https://github.com/ceferonl/polder/issues/409) |
| De leaf van Scaleway zet `createrole_self_grant` nog via een `postRenderer`. | Scaleway | deployment per provider | De leaf kan `setup.pgOptions` gebruiken. | geen |
| De IAM-policy en de bucket policy moeten beide toestaan. | Scaleway | deployment per provider | Dit is het rechtenmodel van Scaleway. | geen |
| API-sleutels krijgen een einddatum, en `settings` vervangt de standaard van de database. | Scaleway | deployment per provider | Dit is gedrag van de API van Scaleway. | geen |
| Workload identity, een vast IP-adres en een CA-bundel. | Azure | deployment per provider | Elke cloud regelt dit anders. | geen |
| De afbraak verwijdert eerst de ExternalSecrets. | Scaleway | deployment per provider | Anders blijven namespaces op `Terminating` staan. | geen |
| De monitoring van de integratielaag staat uit buiten OVHcloud. | Azure en Scaleway | deployment per provider | De uitrol van de monitoring bestaat alleen voor OVHcloud. | geen |
| De gateway en de portal hebben buiten OVHcloud geen publieke route. | Azure en Scaleway | deployment per provider | [#444](https://github.com/ceferonl/polder/issues/444) maakte de route alleen voor dev bij OVHcloud. | geen |
| Azure heeft geen Flux-leaf, en de state van OpenTofu is een lokaal bestand. | Azure | deployment per provider | De stack is gebouwd voor testruns. | geen |
| De chart kwam uit de branch in plaats van uit `ghcr.io`. | Azure | deployment per provider | Het recept `azure-up` verpakt de chart zelf, en de gepubliceerde chart is op Azure niet getest. | geen |
| De beheerde Kafka kent geen rechten op consumer groups of heeft één login per cluster. | OVHcloud (gemeten) en Scaleway (op papier) | instelling | De keuze voor beheerde Kafka bepaalt welke rechten er zijn. | geen |
| Regio, type node, quotum en budget. | Azure en Scaleway | instelling | Ze hangen af van het contract van de instelling. | geen |
| Entra ID of een andere upstream-IdP. | OVHcloud | instelling | Zitadel blijft de uitgever van de tokens. | geen |
| Zone en domein. | Alle runs | instelling | De instelling houdt haar eigen naam. | geen |

## Gekozen opzet tegen de metingen

### Opslag

Geen meting spreekt de keuze voor een backend op Blob tegen, en geen meting onderbouwt haar.
Op Azure draaide alleen Garage, en `abfss://` is niet getest.
Iceberg wordt de standaard ([#639](https://github.com/ceferonl/polder/issues/639)), dus [#690](https://github.com/ceferonl/polder/issues/690) bepaalt eerst voor welk formaat de backend komt.

### Login

De testruns lieten Zitadel zonder wijziging werken.
Entra ID als upstream-IdP is alleen op OVHcloud en op Compose getest.

### Kafka

Strimzi was op Azure en Scaleway groen, ook voor de toegangsregels.
Dev bij OVHcloud gebruikt beheerde Kafka, door een [keuze van de maintainer](../reference/kafka-keuzes.md#de-keuze-voor-dev) om het quotum en het beheer.
De betrouwbaarheid was in de metingen gelijk, met de kanttekening dat de uitval van een node bij de beheerde Kafka niet gemeten is.
Op een developer platform kan een team Strimzi niet zelf installeren, dus daar is de gedeelde Kafka de eerste keuze.

### PostgreSQL

[De notitie van #343](2026-12-24-vergelijking-developer-platform.md#ducklake-en-postgresql) vraagt een PostgreSQL met een superuser.
Beide testruns werkten zonder superuser.
Ook dev bij OVHcloud heeft geen superuser, en daar mist de monitoring daardoor de grootte van de databases en de WAL.

## Gebruik door een instelling

De exit-test ([#179](https://github.com/ceferonl/polder/issues/179)) en het aanbod voor instellingen kunnen deze verdeling gebruiken.

Deze onderdelen verhuizen mee zonder wijziging.

- De images uit `ghcr.io`.
- De charts.
  Op Azure is de gepubliceerde chart niet getest.
- De vaste namen van de Secrets en de toegang tot de opslag via de S3-API, behalve op Azure.
- De testset, met een eigen domein en eigen serviceaccounts.
  Dit is alleen op Azure en Scaleway getoond.

Deze onderdelen moeten per provider opnieuw.

- OpenTofu voor het cluster, het netwerk, de database, de opslag en de kluis.
- De koppeling van External Secrets aan de kluis.
- De instellingen voor PostgreSQL zonder superuser.
- De uitrol met Flux, de publieke route van de gateway en de monitoring.

De instelling kiest deze punten.

- De regio, het type node, het quotum en het budget.
- De upstream-IdP, zoals Entra ID.
- De zone en het domein.
- Strimzi of beheerde Kafka.

## Niet getest

- De login met Entra ID op Azure en Scaleway.
- `abfss://`.
- De gepubliceerde chart van de platformrelease op Azure.
- Het hele profiel `integratie` van de testset op OVHcloud.
- De beheerde Kafka van Azure en Scaleway.
- Een developer platform.
- Een upgrade op Azure of Scaleway, anders dan de tweede run van een recept.
- Een run van langer dan een dag op Azure of Scaleway.
- Het HR-dashboard in de testruns, want de testset controleert het niet.
- Iceberg op Kubernetes in de testruns.

Voor [Exoscale](2026-12-24-verkenning-exoscale.md), [IONOS](2026-12-24-verkenning-ionos-cloud.md), [Open Telekom Cloud](2026-12-24-verkenning-open-telekom-cloud.md) en [Vancis](2026-12-24-verkenning-vancis.md) zijn er alleen verkenningen op papier.
