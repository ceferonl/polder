# EU-cloudanalyse naast ons platform op OVHcloud

Deze notitie legt de [EU-cloudanalyse van Dataminded](https://datamindedbe.github.io/demo-eu-cloud-analysis/) naast ons platform op OVHcloud, voor [#619](https://github.com/ceferonl/polder/issues/619).
Zij geeft per check een oordeel met bewijs, en per gat een advies.
De keuze voor beheerde Kubernetes met een beheerde database, objectopslag en IAM staat vast.

## Uitkomst

Dataminded geeft OVHcloud het oordeel "Go with conditions", in het rapport van 24 december 2026.
De antwoorden hieronder volgen de zeven kernvragen van [#619](https://github.com/ceferonl/polder/issues/619).
De metingen van deze spike zijn van 27 december 2026, met synthetische data, provider `ovh/ovh` 2.27.0 en DuckDB 2.0.1.
Eigen metingen uit eerder werk staan er met een link naar hun bron.
De metingen van deze spike aan S3 liepen in `RBX` (Roubaix), en die aan Kubernetes en PostgreSQL in `EU-WEST-PAR` (Parijs).

### 1. Dekking

Van de 94 checks zijn er 21 gedekt en 53 een gat, en 20 zijn niet van toepassing.
Een check is alleen gedekt als ons platform het onderdeel heeft of gebruikt.
Dat OVHcloud een functie aanbiedt, is daarvoor niet genoeg.
43 van de 94 checks heeft niemand getest, ook Dataminded niet, en 11 daarvan gaan over serverless.
De kolom "Getest door" in [de tabel](#alle-checks) toont welke dat zijn.

- **Nu.** 4 gaten vragen nu werk. [#640](https://github.com/ceferonl/polder/issues/640) gaat over het versleutelen van de state van OpenTofu, en raakt twee van die gaten. [#665](https://github.com/ceferonl/polder/issues/665) bindt S3-sleutels aan het adres van de omgeving. [#667](https://github.com/ceferonl/polder/issues/667) maakt het budgetalert per project met OpenTofu.
- **Later.** 35 gaten kunnen wachten tot er echte data komt of tot het platform in productie gaat. De grootste groep gaat over logs.
- **Accepteren.** 14 gaten accepteren we, omdat alleen OVHcloud ze kan oplossen, omdat ze met synthetische data weinig risico geven, of omdat onze opzet het onderdeel niet of nauwelijks nodig heeft.

### 2. Audit en netwerk

Achteraf is te zien welke S3-gebruiker een object las, en Hubble toont welke pod met welk adres sprak.
Op ons platform bewaren we geen van beide.

- **Werkt.** Het access log van S3 bevatte alle 80 van de 80 aanvragen, met het eerste logobject na ongeveer 18 minuten. In Parijs stond Hubble al aan, met Kubernetes 1.35.11 en Cilium 1.18.17. Ook een NetworkPolicy werkte.
- **Omweg.** Het access log noemt een dienst en geen persoon. Een log van netwerkstromen vraagt een eigen export en opslag, want OVHcloud beheert Cilium en levert geen flow logs. Zonder export houdt Cilium de stromen alleen in een buffer met een vaste grootte.
- **Faalt.** Het access log, Hubble en de NetworkPolicy gaven geen fout.
- **Niet getest.** De export van Hubble, het aan- of uitzetten van Hubble met `CiliumNodeConfig`, en Logs Data Platform.

Zie [Audit en netwerk](#audit-en-netwerk).

### 3. S3-toegang

S3 Sentinel valt af.
Voor nu kiezen we een sleutel per dienst met een voorwaarde op het bronadres.
Later past Versity als proxy, met Lakekeeper dat per tabel een tijdelijke sleutel uitdeelt.

- **Werkt.** Buiten het toegestane adres weigert S3 een sleutel met HTTP 403. Versity v1.12.0 en Multistore v0.8.0 geven tijdelijke sleutels per laag, die werken met DuckDB en DuckLake. Ook via S3 Sentinel werkten DuckDB en DuckLake.
- **Omweg.** Lakekeeper v0.15.3 werkt via Versity, als Lakekeeper de regio `us-east-1` krijgt en Versity elke regio toelaat. Een nieuwe vaste sleutel vraagt een herstart van Versity.
- **Faalt.** S3 Sentinel, commit `845e67b`, liet list, copy en batch-delete op een andere laag door. De voorwaarde op het adres houdt de eigenaar van de bucket niet tegen. Een `COPY` die langer duurt dan zijn tijdelijke sleutel breekt af. Remote signing met Lakekeeper [werkt met PyIceberg en faalt met DuckDB 2.0.1](ovhcloud-s3-toegang.md#uitkomst-per-route), en is daarom nu geen optie.
- **Niet getest.** DuckLake met een voorwaarde op het bronadres, het bronadres binnen één regio en de snelheid van een proxy binnen OVHcloud. Ook Lakekeeper met S3 Sentinel is niet getest, want S3 Sentinel viel af op `layers`.

Zie [S3-toegang](#s3-toegang).

### 4. Secrets

Wachtwoorden, S3-sleutels, tokens en de kubeconfig komen in de state van OpenTofu.
Dat geldt ook voor de private sleutels van TLS, de client secrets van OAuth, de waarden in Secret Manager en de `user_data` van een VM.
Dat blijkt uit het schema van de provider, en er is geen state gelezen.

- **Werkt.** Hier is niets gemeten dat het gat dicht.
- **Omweg.** Versleutel de hele state met OpenTofu, zoals [#640](https://github.com/ceferonl/polder/issues/640) beschrijft. De `user_data` die OVHcloud bij een VM bewaart, valt daarbuiten.
- **Faalt.** De provider heeft geen enkel write-only argument, dus een geheim buiten de state houden kan met deze resources niet.
- **Niet getest.** Wat External Secrets doet als een versie verloopt, want daarvoor is een OKMS-domein nodig en dat is niet gemaakt.

Zie [Secrets](#secrets).

### 5. PostgreSQL in Parijs

De twee nodes van PostgreSQL 18 met het plan Production stonden in verschillende zones.
Dat is te controleren en niet af te dwingen.

- **Werkt.** Versie 2 van de API noemt de zone per node, en gaf `eu-west-par-a` en `eu-west-par-c`.
- **Omweg.** Onze module gebruikt een resource zonder zone, dus de controle vraagt een aparte aanroep van de API.
- **Faalt.** De provider heeft geen invoer om de zones te kiezen.
- **Niet getest.** Een failover, en een tweede database om de spreiding te bevestigen.

Zie [PostgreSQL in Parijs](#postgresql-in-parijs).

### 6. Soevereiniteit

Deze vraag is alleen met documenten beantwoord, gelezen op 27 december 2026.

- **Klopt.** Aiven beheert de databases en is subverwerker, ook van buiten de EU. Back-ups van Parijs gaan standaard ook naar Gravelines.
- **Klopt deels.** De bronnen van OVHcloud spreken elkaar tegen over ISO 27001 voor Databases en OKMS. Eén tabel noemt beide wel.
- **Klantsleutel.** S3 met een sleutel uit OKMS werkte bij Dataminded niet, en OVHcloud schrijft dat SSE-KMS ontbreekt. Met SSE-C stuurt de klant zelf een sleutel mee.
- **Voor ADR 0021.** De verwerkersovereenkomst bevat een meldplicht en bezwaar bij verzoeken van overheden, met uitzonderingen. De ADR vond daar geen bron voor. De plaats van back-ups is nu bekend, en die van metadata en logs niet.
- **Niet getest.** Een eigen proef met een klantsleutel. De certificaten zelf zijn niet gelezen.

Zie [Soevereiniteit](#soevereiniteit).

### 7. Composable Data Stack

We nemen niets over van v0.16.0.
Dit is een vergelijking op papier, en het hulpmiddel is niet uitgevoerd.

- **Werkt.** Volgens de documentatie levert één profiel zowel Compose als een Helm chart, en die twee zijn dan gelijk.
- **Omweg.** Wij moeten daarvoor elke dienst als module herschrijven. Een eigen test op diensten en images kan hetzelfde signaal geven, en die is nog niet gebouwd.
- **Faalt.** Het hulpmiddel vergelijkt geen bestaande Compose-bestanden met een bestaande chart.
- **Niet getest.** Alles, want de vraag was alleen een vergelijking op papier.

Zie [Composable Data Stack](#composable-data-stack).

## Versies en regio's

| Onderdeel | Versie of regio |
|---|---|
| Rapport van Dataminded | 24 december 2026, met tests tot en met 23 december |
| Regio van Dataminded | `EU-WEST-PAR` (Parijs), met drie zones |
| Regio van onze omgeving dev | `RBX-A` (Roubaix), met één zone |
| Metingen aan S3 | 27 december 2026, regio `RBX`, met synthetische data |
| Metingen in Parijs | 27 december 2026, regio `EU-WEST-PAR`, met een nieuw cluster en een nieuwe database |
| Kubernetes in Parijs | 1.35.11, plan Standard, met één node `b3-8` in `eu-west-par-a` |
| Cilium in Parijs | 1.18.17 |
| PostgreSQL in Parijs | 18, plan Production, met twee nodes `b3-8` |
| Kubernetes op dev | 1.35.11, plan Standard |
| OpenTofu | 1.13.13 |
| Provider `ovh/ovh` | 2.27.0 |
| DuckDB | 2.0.1 |
| boto3 | 1.43.117 |
| fakes3pp | v5.2.0 |
| Versity S3 Gateway | v1.12.0 |
| Multistore | v0.8.0 |
| S3 Sentinel | commit `845e67b`, 26 april 2026 |
| Lakekeeper | v0.15.3 |
| Zitadel | v4.11.1 |
| Metingen aan S3-proxy's | 27 december 2026, werkstation buiten OVHcloud met een bucket in `RBX` |
| Composable Data Stack | v0.16.0 |

Alle webbronnen in deze notitie zijn gelezen op 27 december 2026.
De pagina van Dataminded kan veranderen, en daarom staat de uitgelezen tabel in `spikes/eu-cloud-checks/checks.json`.

## De proeven opnieuw draaien

De code staat in `spikes/eu-cloud-checks/`, en de recepten lezen de accounts uit `~/.config/platform/`.
De proeven maken echte resources op OVHcloud, en die kosten geld.
Draai de recepten in deze volgorde:

1. `just spike-eu-cloud-budget` controleert het budgetalert van het project, en maakt er een als het ontbreekt.
2. `just spike-eu-cloud-run storage` maakt de buckets en de S3-gebruikers en draait de metingen aan S3.
   Draai na ongeveer een uur `just spike-eu-cloud-run storage access-log-check`, want de eerste logs komen later.
3. `just spike-eu-cloud-run proxy` draait de afvaltests van de drie S3-proxy's.
   Een vervolgtest heeft een eigen stap, zoals `just spike-eu-cloud-run proxy versity:lakekeeper`.
   Draai `versity:rotation` als laatste, want daarna kan `access-log-start` pas weer na een opruiming en een nieuwe start.
4. `just spike-eu-cloud-run paris up` maakt het cluster en de database in Parijs.
5. `just spike-eu-cloud-run paris` draait de metingen in Parijs.
6. `just spike-eu-cloud-destroy` ruimt alles op en controleert of er iets overblijft.
   Draai dit recept een tweede keer als het stopt omdat een subnet nog in gebruik is.
   Dat gebeurde in deze spike één keer, en de tweede keer slaagde.

Het opruimen kan de lijst met IAM-policies van het account niet beoordelen, en meldt die daarom als niet gecontroleerd.

## Alle checks

De tabel volgt de volgorde van de analyse.
`must`, `should` en `could` zijn de niveaus van Dataminded.
De kolom "Bevinding" vat samen wat Dataminded vond, en de kolommen erna zijn ons oordeel.
De regelnummers in deze notitie gelden voor commit `f0f2130e`.
"Getest door" noemt wie het onderdeel uit de check in de praktijk zag.
Dataminded telt mee als het de check zelf getest of deels getest noemt.
"Wij" telt een eigen meting, ook als die niet voor deze check was opgezet.
"Wij" telt ook een onderdeel dat bij ons draait en de vraag van de check beantwoordt, ook als het antwoord een gat is.
Een functie die wij missen, telt niet als test.
Een vast token, een vaste sleutel of een pull-secret in plaats van een ontbrekende identiteit telt ook niet als test van die identiteit.

Wij draaien geen applicaties op VM's of serverless.
Wel beheren we drie soorten VM's: [Headscale](../architecture/access.md#toegang-voor-operators), Atlantis en een mesh-router per omgeving.
Elf van de 14 checks voor VM's raken zo'n beheer-VM en hebben een eigen oordeel.
De andere drie en de 11 checks voor serverless zijn niet van toepassing.
De analyse heeft ook 20 checks voor andere soorten serverless.
Die vallen onder dezelfde motivering als de andere serverless-checks en staan niet in de tabel.

| Check | Onderdeel | Bevinding | Oordeel | Bewijs | Getest door | Advies |
|---|---|---|---|---|---|---|
| NET-01 Private object storage (should) | platform | Een bucket weigert geen verkeer op netwerk, want `aws:SourceVpc` geeft `NotImplemented`. Privétoegang is niet getest. (getest, 2026-12-22) | gat | De bucketmodule zet geen netwerkregel: `deploy/opentofu/ovhcloud/lakehouse/modules/storage-per-service/main.tf:85-119`. OVHcloud heeft een [privé-endpoint](https://docs.ovhcloud.com/en/guides/storage-and-backup/object-storage/s3-private-endpoint) in bèta, en dat is niet getest. | Dataminded | later |
| NET-02 Hybrid connectivity (should) | platform | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | gat | Er is geen verbinding met het netwerk van een instelling. OVHcloud had bij het ontwerp geen client-VPN en alleen een alfa van IPsec: `docs/adr/0021-ovhcloud-production-deployment.md:80-82`. | niemand | later |
| NET-03 Flow logs (must) | platform | Geen enkele resource van provider 2.27.0 biedt flow logs. Alleen de load balancer stuurt zijn eigen logs door. (getest, 2026-12-23) | gat | De module voor het netwerk legt geen verkeer vast: `deploy/opentofu/ovhcloud/lakehouse/modules/network/main.tf:1-42`. Hubble stond in [onze proef in Parijs](#netwerkverkeer) al aan en toonde een stroom van een pod. Export en opslag van die stromen hebben we niet. | beide | later |
| IAM-01 Fine-grained resource permissions (must) | platform | Een S3-gebruiker met een policy leest en schrijft alleen in zijn eigen bucket. (getest, 2026-12-22) | gedekt | Elke dienst heeft een eigen gebruiker met rechten op zijn lagen: `deploy/opentofu/ovhcloud/lakehouse/modules/storage-per-service/main.tf:85-119`. Gemeten met boto3 en DuckDB: `docs/reference/ovhcloud-s3-toegang.md:26`. | beide | - |
| IAM-02 Temporary object storage credentials (must) | platform | `AssumeRole` geeft HTTP 400, dus tijdelijke sleutels bestaan niet. (getest, 2026-12-22) | gat | Onze eigen meting geeft dezelfde uitkomst: `docs/reference/ovhcloud-s3-toegang.md:22-31`. Een proxy kan wel tijdelijke sleutels geven, zie [de vergelijking](#tijdelijke-sleutels-via-een-s3-proxy). Wij draaien er geen. | beide | later |
| IAM-03 Federation for workloads (OIDC) (should) | platform | OIDC voor workloads is aangevraagd en niet beantwoord. (documentatie, 2026-12-19) | gat | External Secrets gebruikt daarom een vast token: `deploy/opentofu/ovhcloud/lakehouse/access/main.tf:340-344`. Zie ook `docs/adr/0021-ovhcloud-production-deployment.md:87`. | niemand | accepteren |
| IAM-04 CI identity (should) | platform | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | gat | De CI tekent images met een kortlevende OIDC-identiteit: `.github/workflows/images.yml:226-234`. De uitrol gebruikt vaste sleutels op de VM van Atlantis, omdat OVHcloud geen OIDC kent: `docs/adr/0021-ovhcloud-production-deployment.md:83-87`. | niemand | accepteren |
| IAM-05 Source-IP conditions (should) | platform | Een S3-policy op bron-IP weigert een ander adres en laat het eigen adres toe. (getest, 2026-12-22) | gat | Onze policy heeft alleen een conditie op `s3:prefix`: `deploy/opentofu/ovhcloud/lakehouse/modules/storage-per-service/main.tf:102-109`. [Onze meting](#s3-toegang) bevestigt dat zo'n voorwaarde werkt, behalve voor de eigenaar van de bucket. Issue [#665](https://github.com/ceferonl/polder/issues/665) voegt haar toe. | beide | nu |
| IAM-06 Audit trail (must) | platform | Het lezen van secrets, sleutelgebruik en API-aanroepen staan in een log. Het access log van de objectopslag bleef 7 minuten leeg. (getest, 2026-12-22) | gat | De repo zet geen access log aan: `deploy/opentofu/ovhcloud/lakehouse/modules/storage-per-service/main.tf:43-48`. In [onze proef](#access-log-van-de-objectopslag) werkte het log wel, met alle 80 aanvragen erin en het eerste logobject na ongeveer 18 minuten. | beide | later |
| IAM-07 Federation for people (single sign-on) (should) | platform | SAML met Entra ID, ADFS, Okta of Google Workspace werkt voor het account van OVHcloud. (documentatie, 2026-12-23) | gat | Gebruikers van het platform loggen in via Zitadel en Entra: `docs/architecture/access.md:51-72`. Voor het account van OVHcloud noemt het ontwerp SAML en richt de repo het niet in: `docs/adr/0021-ovhcloud-production-deployment.md:87`. | niemand | later |
| IAM-08 Central guardrails (should) | platform | Een policy kan acties verbieden, en geen instellingen zoals een openbare bucket. (documentatie, 2026-12-23) | gat | Een eigen planbewaking stopt het verwijderen van opslag en netwerk: `docs/architecture/deploy.md:238-240`. Een centrale verbiedende policy ontbreekt. | niemand | accepteren |
| SEC-01 No secrets in state (must) | platform | Provider 2.27.0 heeft geen write-only argumenten, dus wachtwoorden en S3-sleutels staan in de state. (getest, 2026-12-22) | gat | De modules maken zulke resources: `deploy/opentofu/ovhcloud/lakehouse/modules/postgres/main.tf:34-39` en `deploy/opentofu/ovhcloud/lakehouse/modules/storage-per-service/main.tf:79-83`. Onze meting van het providerschema staat onder [Secrets](#secrets). Issue [#640](https://github.com/ceferonl/polder/issues/640) gaat over het versleutelen van de state. | beide | nu |
| SEC-02 Secret rotation and expiry (should) | platform | Een versie kan vanzelf verlopen. Een melding vooraf is niet gevonden. (getest, 2026-12-21) | gat | Het vervangen van een S3-sleutel is een recept: `docs/architecture/access.md:171-178`. Een verloopdatum of vaste rotatie is er niet. | Dataminded | later |
| SEC-03 Per-secret access (should) | platform | Een policy op één secret werkt, en een ander secret geeft HTTP 404. (getest, 2026-12-21) | gat | Onze lezer heeft rechten per secretdomein: `deploy/opentofu/ovhcloud/lakehouse/access/main.tf:346-355`. De twee domeinen scheiden wel het dataplatform en de integratielaag: `deploy/opentofu/ovhcloud/lakehouse/access/main.tf:307-318`. | Dataminded | later |
| ENC-01 Object storage encrypted at rest (must) | platform | Een nieuw object meldt standaard geen versleuteling. Met `PutBucketEncryption` en `AES256` wel. (getest, 2026-12-22) | gat | De bucketmodule zet geen versleuteling: `deploy/opentofu/ovhcloud/lakehouse/modules/storage-per-service/main.tf:43-48`. [Onze meting](#versleuteling-van-de-bucket) geeft dezelfde uitkomst als die van Dataminded. | beide | later |
| ENC-02 Block storage encrypted at rest (must) | platform | Een volume is standaard niet versleuteld. Eén instelling in Terraform zet LUKS aan. (getest, 2026-12-22) | gat | De chart kiest geen StorageClass: `deploy/kubernetes/srdp-chart/values.yaml:844`. In [onze proef in Parijs](#volumes-in-kubernetes) was de standaardklasse niet versleuteld, en de twee klassen met `-luks` wel. | beide | later |
| ENC-03 Database encrypted at rest (must) | platform | Volgens de FAQ zijn de volumes en de back-ups versleuteld. De voorwaarden zijn daar onduidelijk over. (documentatie, 2026-12-22) | gat | De [beveiliging van Databases](https://docs.ovhcloud.com/en/guides/public-cloud/databases/concepts-security-overview) noemt LUKS voor de volumes en AES-256 voor de back-ups van elke database, dus ook die uit `deploy/opentofu/ovhcloud/lakehouse/modules/postgres/main.tf:5-32`. De [Public Cloud-voorwaarden](https://contract.eu.ovhapis.com/1.0/pdf/Conditions_particulieres_OVH_Stack-IE.pdf) spreken dat tegen, zie [PostgreSQL in Parijs](#postgresql-in-parijs). | niemand | later |
| ENC-04 Encryption in transit (must) | platform | PostgreSQL weigert een verbinding zonder TLS. (getest, 2026-12-21) | gedekt | Elke dienst controleert het certificaat van de database met `verify-full`: `deploy/kubernetes/srdp-chart/values-padc.yaml:15-16`. Dev gebruikt deze waarden: `deploy/gitops/lakehouse/base/helmchart.yaml:22`. | beide | - |
| ENC-05 Customer-managed keys (should) | platform | S3 met een OKMS-sleutel geeft `NotImplemented`, en een volume met een eigen sleutel is in Parijs geweigerd. (getest, 2026-12-21) | gat | OVHcloud bevestigt dat SSE-KMS ontbreekt en dat SSE-C werkt: [S3-compatibiliteit](https://docs.ovhcloud.com/en/guides/storage-and-backup/object-storage/s3-s3-compliancy). Wij gebruiken geen eigen sleutels: `deploy/opentofu/ovhcloud/lakehouse/modules/storage-per-service/main.tf:43-48`. | Dataminded | accepteren |
| ENC-06 Key manager (should) | platform | Versleutelen, ontsleutelen en blokkeren werken. Roteren vraagt een nieuwe sleutel. (getest, 2026-12-21) | niet van toepassing | Wij gebruiken OKMS alleen als Secret Manager en maken er geen sleutels voor data in: `docs/architecture/access.md:120-128`. | Dataminded | - |
| ENC-07 Data unreadable for the provider (should) | platform | De sleutels zijn van OVHcloud zelf, en confidential computing is een alfa. (documentatie, 2026-12-23) | gat | Het ontwerp legt vast dat klantsleutels voor cluster en database niet aangetoond zijn: `docs/adr/0021-ovhcloud-production-deployment.md:296-300`. | niemand | accepteren |
| OBS-01 Alerts and dashboards as code (must) | platform | De provider heeft geen resource voor alertregels en dashboards. (getest, 2026-12-22) | gedekt | Onze regels staan als code in `deploy/gitops/clusters/ovhcloud/dev/apps/monitoring/srdp-values.yaml:34-58`, en de dashboards in `config/grafana/dashboards/`. | beide | - |
| OBS-02 Log storage and retention (should) | platform | Logs Data Platform bewaart logs 14 dagen tot 1 jaar doorzoekbaar, en tot 10 jaar in een archief. (documentatie, 2026-12-22) | gat | Onze Loki bewaart 7 dagen: `deploy/gitops/clusters/ovhcloud/dev/apps/monitoring/srdp-values.yaml:20-22`. De roadmap noemt een langere termijn: `docs/reference/roadmap.md:74`. | wij | later |
| OBS-03 Log querying (should) | platform | Graylog en OpenSearch doorzoeken de logs. (documentatie, 2026-12-22) | gedekt | Grafana en Loki draaien op dev: `docs/architecture/deploy.md:154-159`. | wij | - |
| OBS-04 Metrics storage and querying (should) | platform | OVHcloud heeft geen beheerde opslag voor eigen metrics. (documentatie, 2026-12-22) | gedekt | Prometheus draait op dev op het platform zelf: `deploy/gitops/clusters/ovhcloud/dev/apps/monitoring/srdp-values.yaml:32-33` en `docs/architecture/deploy.md:159`. | wij | - |
| OBS-05 Logs and metrics of managed services (should) | platform | Logs van beheerde diensten gaan per abonnement naar Logs Data Platform. Metrics komen alleen van een endpoint. (documentatie, 2026-12-22) | gat | Een eigen exporter leest PostgreSQL: `deploy/gitops/clusters/ovhcloud/dev/apps/monitoring/srdp-values.yaml:59-62`. De logs van de beheerde diensten halen we niet op, en het endpoint op poort 9273 is niet getest: `docs/architecture/deploy.md:160-161`. | wij | later |
| OBS-06 Alerting (should) | platform | Alleen alerts op logs, met een e-mail. (documentatie, 2026-12-22) | gat | Alertregels bestaan, maar er draait geen Alertmanager: `docs/06-deployment.md:2344-2357`. De ontvanger staat op de roadmap: `docs/reference/roadmap.md:72`. | wij | later |
| OBS-07 Logs protected against deletion (should) | platform | Een losse regel is niet te wissen, maar een hele stream met zijn archief wel. (documentatie, 2026-12-23) | gat | Het [archief van Logs Data Platform](https://docs.ovhcloud.com/en/guides/manage-and-operate/observability/logs-data-platform/archive-cold-storage) verdwijnt met de stream. Geen bucket in de repo zet [object lock](https://docs.ovhcloud.com/en/guides/storage-and-backup/object-storage/s3-managing-object-lock), ook de back-upbucket niet: `deploy/opentofu/ovhcloud/modules/backup-bucket/main.tf:34-43`. Object lock is in deze spike geprobeerd, en de uitkomst volgt later: [Object lock op logs](#object-lock-op-logs). | wij | later |
| OBS-08 Log replication (should) | platform | De documentatie noemt geen kopie van de logs in een tweede regio. (documentatie, 2026-12-23) | gat | Loki draait in het cluster en heeft geen kopie erbuiten. Opslag van logs op S3 staat op de roadmap: `docs/reference/roadmap.md:74`. | niemand | later |
| OPS-01 Terraform coverage (must) | platform | Alle 20 kernresources bestaan in provider 2.27.0. (deels getest, 2026-12-22) | gedekt | OpenTofu maakt cluster, netwerk, opslag en database: `deploy/opentofu/ovhcloud/lakehouse/envs/dev/main.tf:43-111`. Een plan na de wijziging gaf `No changes`: `docs/reference/ovhcloud-lakehouse.md:466`. | beide | - |
| OPS-02 Region coverage (must) | platform | Parijs heeft drie zones en elke vereiste dienst. (getest, 2026-12-22) | gedekt | Dev draait in Roubaix met elke dienst die wij gebruiken: `docs/architecture/deploy.md:121-124` en `docs/reference/ovhcloud-lakehouse.md:446-467`. Roubaix heeft één zone, en drie zones zijn een gat onder DAT-01. | beide | - |
| OPS-03 Service level agreements (should) | platform | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | gat | PostgreSQL heeft op het plan `discovery` van dev geen SLA: `deploy/opentofu/ovhcloud/lakehouse/envs/dev/main.tf:105` en de [Public Cloud-voorwaarden](https://contract.eu.ovhapis.com/1.0/pdf/Conditions_particulieres_OVH_Stack-IE.pdf). Een eigen norm voor beschikbaarheid ontbreekt. | niemand | later |
| OPS-04 Cost per project and product (should) | platform | De API geeft kosten per project en product per periode, en niet per dag. (getest, 2026-12-21) | gat | Elke omgeving heeft een eigen project, en het ontwerp noemt een budgetalert per project: `docs/adr/0021-ovhcloud-production-deployment.md:47-48` en `docs/adr/0021-ovhcloud-production-deployment.md:137`. Dat alert is een handmatige stap in het runbook en staat niet in OpenTofu: `docs/06-deployment.md:38-41`. De provider heeft er de resource `ovh_cloud_project_alerting` voor, en issue [#667](https://github.com/ceferonl/polder/issues/667) voegt haar toe. | Dataminded | nu |
| OPS-05 Support (should) | platform | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | gat | Standard support is inbegrepen, en hogere niveaus kosten extra: `docs/reference/ovhcloud-programmas.md:91-98`. Een testticket is niet verstuurd. | niemand | later |
| SOV-01 Legal exposure (must) | platform | Een Canadese rechter beval de overdracht van data in Frankrijk, het Verenigd Koninkrijk en Australië. De uitkomst is onbekend. (documentatie, 2026-12-23) | gat | Het ontwerp komt tot hetzelfde oordeel: `docs/adr/0021-ovhcloud-production-deployment.md:276-286`. | niemand | accepteren |
| SOV-02 Certifications (must) | platform | De pagina's over naleving noemen Databases en OKMS in geen enkele scope. (documentatie, 2026-12-22) | gat | Een andere pagina van OVHcloud noemt beide wel: [certificeringen per dienst](https://docs.ovhcloud.com/en/guides/account-and-service-management/account-information/security-certifications). Wij hebben het certificaat zelf niet gelezen, zoals `docs/adr/0021-ovhcloud-production-deployment.md:359` ook vaststelt. | niemand | later |
| SOV-03 EU-only operations and support (should) | platform | Canadese en Britse dochters en Aiven kunnen op afstand meewerken aan elke dienst. (documentatie, 2026-12-23) | gat | De [lijst van subverwerkers](https://contract.eu.ovhapis.com/1.0/pdf/OVH_Sub_processors-IE.pdf) en de [Public Cloud-voorwaarden](https://contract.eu.ovhapis.com/1.0/pdf/Conditions_particulieres_OVH_Stack-IE.pdf) bevestigen dit. Echte data vraagt een nieuw besluit: `docs/adr/0021-ovhcloud-production-deployment.md:168-182`. | niemand | accepteren |
| SOV-04 Exit friendly (should) | platform | De interfaces zijn open, en de voorwaarden van januari 2025 regelen geen overstap. (documentatie, 2026-12-23) | gat | De stack heeft ook uitrolpaden voor Compose en andere clouds: `docs/architecture/deploy.md:100-106`. Het geteste herstel liep twee keer op OVHcloud zelf: `docs/reference/hersteltest.md:31-35`. Een herstel met managed PostgreSQL en een herstel op Kubernetes van een andere aanbieder zijn niet getest: `docs/reference/hersteltest.md:198` en `docs/reference/hersteltest.md:203`. | wij | later |
| SOV-05 EU control (must) | platform | OVHcloud is Frans, met een meerderheid bij de familie Klaba. (documentatie, 2026-12-23) | gedekt | Het ontwerp noemt dezelfde familie als eigenaar met een ander percentage: `docs/adr/0021-ovhcloud-production-deployment.md:338`. | niemand | - |
| SOV-06 Data residency (must) | platform | De data blijft op de gekozen plek. Voor accountdata, metadata en logs is niets gevonden. (documentatie, 2026-12-23) | gat | Dev staat in Roubaix: `docs/architecture/deploy.md:124`. Waar metadata en logs staan, is ook voor ons open: `docs/adr/0021-ovhcloud-production-deployment.md:340`. | niemand | later |
| SOV-07 Contract for regulated clients (should) | platform | Er is een addendum voor de bankenregels van EBA en ACPR. (documentatie, 2026-12-23) | niet van toepassing | Een onderwijsinstelling valt niet onder de bankenregels van de EBA en de ACPR uit de [analyse van Dataminded](https://datamindedbe.github.io/demo-eu-cloud-analysis/). De voorwaarden voor echte data staan in `docs/adr/0021-ovhcloud-production-deployment.md:168-182`. | niemand | - |
| ORC-01 Managed workflow orchestrator (should) | platform | De dienst van OVHcloud is OpenStack Mistral, voor infrastructuur. (documentatie, 2026-12-19) | gedekt | Dagster is onze eigen orchestrator, en een run van de HR-keten slaagde op OVHcloud: `docs/reference/hersteltest.md:20`. | wij | - |
| ORC-02 Event trigger from object storage (should) | platform | `PutBucketNotificationConfiguration` geeft `NotImplemented`. (getest, 2026-12-22) | gat | Dagster start levering uit Kafka met een sensor die zelf kijkt: `src/srdp/delivery/delivery_sensor.py:191-196`. Een event uit de bucket heeft geen stroom nodig. | Dataminded | accepteren |
| DAT-01 Availability zones (must) | platform | Parijs en Milaan hebben drie zones. De spreiding van nodes is niet getest. (deels getest, 2026-12-21) | gat | Onze clusters staan in een regio met één zone, en uitval is niet getest: `docs/architecture/deploy.md:123-125`. | Dataminded | later |
| DAT-02 Object storage: S3 compatibility (must) | platform | Multipart, presigned URL's, kopiëren en batch-delete werken. (deels getest, 2026-12-22) | gedekt | DuckDB, PyIceberg, Trino, Flink, dlt, boto3 en Polars zijn door ons getest: `docs/reference/lake-op-objectopslag.md:202-230`. | beide | - |
| DAT-03 SQL database: backup and restore (must) | platform | Een herstel naar een nieuwe dienst duurde 8,1 minuten, en die laat eerst geen enkel IP toe. (getest, 2026-12-21) | gat | Ons herstel is alleen getest met PostgreSQL in het cluster: `docs/reference/hersteltest.md:37` en `docs/reference/hersteltest.md:198`. | Dataminded | later |
| DAT-04 SQL database: point-in-time restore (should) | platform | Herstel naar een tijdstip bestaat, met 14 dagen op het geteste plan. (getest, 2026-12-21) | gat | Wij hebben dit niet getest: `docs/reference/hersteltest.md:201`. | Dataminded | later |
| DAT-05 SQL database: high availability and lifecycle (must) | platform | Twee nodes in Parijs, waarbij de API één zone toonde. Een failover is niet getest. (deels getest, 2026-12-21) | gat | Het plan `discovery` op dev heeft één node, en de module noemt geen zone: `deploy/opentofu/ovhcloud/lakehouse/modules/postgres/main.tf:1-22` en `deploy/opentofu/ovhcloud/lakehouse/envs/dev/main.tf:105`. In [onze proef in Parijs](#zones-van-de-nodes) stonden de twee nodes van het plan Production in twee zones. Een failover is niet getest. | beide | later |
| DAT-06 Object storage: copy in a second region (should) | platform | Asynchrone replicatie naar een andere regio bestaat, zonder RPO. (documentatie, 2026-12-23) | gat | De bucket van het lake heeft geen replicatie of versiebeheer: `deploy/opentofu/ovhcloud/lakehouse/modules/storage-per-service/main.tf:43-48`. De nachtelijke kopie werkt niet met managed PostgreSQL: `docs/architecture/deploy.md:167-171`. | niemand | later |
| DAT-07 Object storage: versioning, lifecycle and object lock (should) | platform | Versiebeheer, levenscyclus en object lock werken. (getest, 2026-12-22) | gat | De back-upbucket heeft versiebeheer en een levenscyclus: `deploy/opentofu/ovhcloud/modules/backup-bucket/main.tf:34-72`. Een regel voor onvoltooide uploads zet onze code niet, terwijl OVHcloud die [wel uitvoert](lake-op-objectopslag.md#afgebroken-uploads). Object lock gebruiken we niet, zie [Object lock op logs](#object-lock-op-logs). | beide | later |
| DAT-08 Object storage: conditional writes (should) | platform | Een tweede schrijfactie op dezelfde key geeft `PreconditionFailed`. (getest, 2026-12-22) | gedekt | De vergrendeling van de state steunt hierop: `deploy/opentofu/ovhcloud/lakehouse/envs/dev/versions.tf:36-37`. Een tweede plan tijdens een apply stopte met `412 PreconditionFailed`: `docs/adr/0020-ovhcloud-reference-deployment.md:104-105`. | beide | - |
| DAT-09 SQL database: copy in a second region (should) | platform | Back-ups van Parijs gaan ook naar Gravelines. Een herstel daar is niet getest. (getest, 2026-12-21) | gat | Voor Roubaix is Gravelines de standaard volgens de [back-ups van Databases](https://docs.ovhcloud.com/en/guides/public-cloud/databases/backups). De module legt de regio's niet vast: `deploy/opentofu/ovhcloud/lakehouse/modules/postgres/main.tf:5-32`. | Dataminded | later |
| DAT-10 NoSQL database (could) | platform | Beheerde MongoDB bestaat. (documentatie, 2026-12-23) | niet van toepassing | Het platform gebruikt PostgreSQL en DuckLake en heeft geen NoSQL-database nodig: `docs/architecture/deploy.md:117-120`. | niemand | - |
| DAT-11 Object storage: storage tiers (should) | platform | Vijf opslagklassen, met een levenscyclus in Terraform. (documentatie, 2026-12-23) | gat | De bucketmodule kiest geen klasse: `deploy/opentofu/ovhcloud/lakehouse/modules/storage-per-service/main.tf:43-48`. Het lake is met synthetische data klein. | niemand | accepteren |
| CMP-01 Private networking (must) | mks | Een pod op een private node bereikte PostgreSQL over het privénetwerk. (getest, 2026-12-22) | gedekt | Onze nodes hebben geen publiek netwerk: `deploy/opentofu/ovhcloud/lakehouse/modules/cluster/main.tf:9-15`. De database is alleen via de vRack bereikbaar: `docs/adr/0021-ovhcloud-production-deployment.md:104`. Dev draait met die database: `docs/reference/ovhcloud-lakehouse.md:454`. | beide | - |
| CMP-02 Fixed egress IP (should) | mks | Verkeer van een pod gaat naar buiten via het adres van de gateway. (getest, 2026-12-22) | gedekt | De gateway geeft één vast adres: `deploy/opentofu/ovhcloud/lakehouse/modules/network/main.tf:31-42`. Met alleen dat adres in de API-restrictie werden de nodes `Ready`: `docs/reference/ovhcloud-lakehouse.md:450`. In [Parijs](#netwerkverkeer) zag S3 voor een pod het adres van de gateway. | beide | - |
| CMP-04 Public ingress (must) | mks | Een publieke load balancer werkt. TLS eindigt in een eigen ingress. (deels getest, 2026-12-22) | gedekt | Onze load balancer stuurt verkeer naar Traefik, en dev heeft certificaten van Let's Encrypt: `docs/reference/ovhcloud-lakehouse.md:451-456`. | beide | - |
| CMP-05 Secret integration (must) | mks | External Secrets leest een secret uit OKMS. (getest, 2026-12-22) | gedekt | External Secrets leest elk pad elk uur: `deploy/gitops/lakehouse/ovhcloud/externalsecrets.yaml:10`. De paden bleven gelijk na een herbouw van dev: `docs/reference/ovhcloud-lakehouse.md:478-480`. | beide | - |
| CMP-06 Attached workload identity (should) | mks | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | gat | OVHcloud geeft een pod geen eigen identiteit, dus External Secrets krijgt een token: `deploy/opentofu/ovhcloud/lakehouse/access/main.tf:340-344`. | niemand | accepteren |
| CMP-07 Registry pull without credentials (should) | mks | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | gat | Onze eigen images zijn openbaar: `docs/architecture/deploy.md:133`. Voor `dhi.io` heeft het cluster een pull-secret: `deploy/gitops/clusters/ovhcloud/dev/apps/monitoring/srdp-values.yaml:17-19`. | niemand | accepteren |
| CMP-09 Logs and telemetry (must) | mks | Logs van pods en metrics vragen een eigen agent. (documentatie, 2026-12-22) | gedekt | Op dev draait per cluster een agent met node-exporter: `docs/architecture/deploy.md:154-159`. De termijn is een gat onder OBS-02. | wij | - |
| CMP-10 Network reliability (should) | mks | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | gat | Niets in de repo meet de betrouwbaarheid van het clusternetwerk. De metingen van #323 gaan over de operator-mesh: `docs/11-operator-mesh.md:334-340`. | niemand | accepteren |
| CMP-11 Production ready (must) | mks | Algemeen beschikbaar, met 99,99% SLA in regio's met drie zones. (documentatie, 2026-12-22) | gedekt | Wij draaien het plan Standard: `deploy/opentofu/ovhcloud/lakehouse/modules/cluster/main.tf:7`. Dev is daarop vernietigd en opnieuw opgebouwd: `docs/reference/ovhcloud-lakehouse.md:474-476`. De API van Kubernetes op een nieuw cluster in Parijs was in de eerste 45 minuten meermaals niet beschikbaar, zie [de meting](#volumes-in-kubernetes). | wij | - |
| CMP-12 Cluster operations (must) | mks | Versies 1.32 tot en met 1.36, met automatisch schalen in één zone. (deels getest, 2026-12-22) | gat | Schalen staat aan: `deploy/opentofu/ovhcloud/lakehouse/modules/cluster/main.tf:18-32`. Op dev past geen extra node binnen het quotum, en een upgrade van MKS is niet live getest: `docs/11-operator-mesh.md:36-37` en `docs/reference/ovhcloud-lakehouse.md:458`. | beide | later |
| CMP-13 Kubernetes secrets encrypted at rest (should) | mks | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | gedekt | OVHcloud versleutelt etcd en noemt secrets apart: [architectuur van MKS](https://docs.ovhcloud.com/en/guides/public-cloud/containers-orchestration/managed-kubernetes/understanding-mks-architecture). Dat geldt voor elk cluster, dus ook voor `deploy/opentofu/ovhcloud/lakehouse/modules/cluster/main.tf:2-16`. | niemand | - |
| CMP-14 Spot capacity (could) | mks | Geen spotcapaciteit voor node pools gevonden. (documentatie, 2026-12-23) | niet van toepassing | Dev heeft hooguit drie kleine nodes: `deploy/opentofu/ovhcloud/lakehouse/envs/dev/main.tf:57-62`. | niemand | - |
| CMP-15 Custom node image (could) | mks | OVHcloud beheert het image van de node. (documentatie, 2026-12-23) | niet van toepassing | Het platform vraagt geen eigen image of kernelinstelling voor de node: `deploy/opentofu/ovhcloud/lakehouse/modules/cluster/main.tf:18-32`. | niemand | - |
| CMP-16 GPU nodes (could) | mks | GPU's bestaan, maar waren in de EU niet te krijgen voor het testaccount. (getest, 2026-12-23) | niet van toepassing | Geen onderdeel van het platform gebruikt een GPU, en de nodes zijn van het type `b3-8`: `deploy/opentofu/ovhcloud/lakehouse/envs/dev/main.tf:57-62`. | Dataminded | - |
| CMP-20 Encrypted boot disks (should) | mks | Een node pool heeft geen instelling voor de schijf, en de documentatie noemt geen versleuteling. (documentatie, 2026-12-23) | gat | De resource voor de node pool kent alleen type en aantallen: `deploy/opentofu/ovhcloud/lakehouse/modules/cluster/main.tf:18-32`. | niemand | accepteren |
| CMP-01 Private networking (must) | vm | Een VM bereikte PostgreSQL over het privénetwerk. (getest, 2026-12-23) | gedekt | De mesh-router heeft alleen een privé-adres: `deploy/opentofu/ovhcloud/lakehouse/modules/mesh-router/main.tf:67-82`. Hij werkt op dev: `docs/11-operator-mesh.md:30-34`. Headscale en Atlantis hebben met opzet een publiek adres, omdat de hub geen netwerkpad naar een omgeving heeft: `docs/reference/ovhcloud-lakehouse.md:10-12`. | beide | - |
| CMP-02 Fixed egress IP (should) | vm | Een VM zonder publiek adres gaat naar buiten via de gateway. (getest, 2026-12-23) | gat | De mesh-router gaat via het vaste adres van de gateway naar buiten: `deploy/opentofu/ovhcloud/lakehouse/modules/network/main.tf:31-42`. Een nieuwe VM van Atlantis krijgt een ander adres, en de operator past dan de toegangslijst van de API aan: `docs/06-deployment.md:537`. | beide | later |
| CMP-04 Public ingress (must) | vm | Een load balancer publiceert de VM. Een certificaat beheren we zelf. (deels getest, 2026-12-23) | gedekt | Headscale en Atlantis hebben een eigen publiek adres en een DNS-record, zonder load balancer: `deploy/opentofu/ovhcloud/lakehouse/hub/mesh.tf:171-192` en `deploy/opentofu/ovhcloud/lakehouse/hub/atlantis.tf:461-495`. Beide kregen een certificaat van Let's Encrypt: `docs/reference/ovhcloud-lakehouse.md:467` en `docs/06-deployment.md:544`. | beide | - |
| CMP-05 Secret integration (must) | vm | De VM leest een secret met een sleutel die wij erop zetten. (getest, 2026-12-23) | gat | De mesh-router krijgt zijn sleutel voor de mesh via cloud-init: `deploy/opentofu/ovhcloud/lakehouse/modules/mesh-router/templates/cloud-init.yaml.tftpl:21-23`. Die staat daardoor als `user_data` in de state: `deploy/opentofu/ovhcloud/lakehouse/modules/mesh-router/main.tf:76`. Issue [#640](https://github.com/ceferonl/polder/issues/640) gaat over het versleutelen van de state, en niet over de `user_data` die OVHcloud bij de VM bewaart. Bij Headscale en Atlantis bevat cloud-init geen geheim: `deploy/opentofu/ovhcloud/lakehouse/hub/templates/cloud-init.yaml.tftpl:1-37` en `deploy/opentofu/ovhcloud/lakehouse/hub/templates/atlantis-cloud-init.yaml.tftpl:3-4`. | beide | nu |
| CMP-06 Attached workload identity (should) | vm | Een VM krijgt geen identiteit van OVHcloud. (documentatie, 2026-12-23) | gat | De VM van Atlantis gebruikt daarom vaste sleutels, gescheiden per omgeving en per rol: `docs/adr/0021-ovhcloud-production-deployment.md:83-87`. De mesh-router gebruikt een sleutel van Headscale: `deploy/opentofu/ovhcloud/lakehouse/modules/mesh-router/templates/cloud-init.yaml.tftpl:21-23`. | niemand | accepteren |
| CMP-09 Logs and telemetry (must) | vm | Logs vragen een eigen agent, en metrics hebben geen beheerde opslag. (documentatie, 2026-12-23) | gat | De agent draait per cluster: `docs/architecture/deploy.md:159`. De opzet van Headscale, Atlantis en de mesh-router bevat geen agent: `deploy/opentofu/ovhcloud/lakehouse/hub/templates/cloud-init.yaml.tftpl:29-37`, `deploy/opentofu/ovhcloud/lakehouse/hub/templates/atlantis-cloud-init.yaml.tftpl:108-118` en `deploy/opentofu/ovhcloud/lakehouse/modules/mesh-router/templates/cloud-init.yaml.tftpl:49-55`. | niemand | later |
| CMP-10 Network reliability (should) | vm | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | gat | Op 23 december liep ongeveer één op de vijf verbindingen via de mesh-router vast door de hypervisor. Op twee andere hypervisors gaven 200 aanroepen geen time-out: `docs/11-operator-mesh.md:334-340`. Een doorlopende meting is er niet. | wij | later |
| CMP-11 Production ready (must) | vm | Algemeen beschikbaar, met 99,99% SLA per maand. (documentatie, 2026-12-23) | gedekt | Headscale, Atlantis en de mesh-router zijn gewone instances uit OpenTofu: `deploy/opentofu/ovhcloud/lakehouse/hub/mesh.tf:160-184`, `deploy/opentofu/ovhcloud/lakehouse/hub/atlantis.tf:448-485` en `deploy/opentofu/ovhcloud/lakehouse/modules/mesh-router/main.tf:68-93`. Ze zijn live uitgerold: `docs/reference/ovhcloud-lakehouse.md:467` en `docs/06-deployment.md:539-544`. | wij | - |
| CMP-14 Spot capacity (could) | vm | Geen spotcapaciteit gevonden. (documentatie, 2026-12-23) | niet van toepassing | Wij draaien geen applicaties op VM's of serverless. De beheer-VM's (Headscale, Atlantis en de mesh-router) raakt deze check niet: ze blijven draaien, en een spot-VM kan wegvallen. | niemand | - |
| CMP-16 GPU nodes (could) | vm | Actuele GPU's waren in Parijs niet op voorraad. (getest, 2026-12-23) | niet van toepassing | Wij draaien geen applicaties op VM's of serverless. De beheer-VM's (Headscale, Atlantis en de mesh-router) raakt deze check niet: ze draaien geen rekenwerk voor een GPU, en Headscale en Atlantis hebben het type `d2-2`: `deploy/opentofu/ovhcloud/lakehouse/hub/mesh.tf:83` en `deploy/opentofu/ovhcloud/lakehouse/hub/atlantis.tf:454`. | Dataminded | - |
| CMP-17 Automatic scaling and replacement (should) | vm | Er is geen groep die instances schaalt of vervangt. (documentatie, 2026-12-23) | gat | Geen van de drie soorten vervangt zichzelf. Headscale is een enkel punt van uitval: `docs/architecture/access.md:89-90`. Atlantis en de mesh-router vervangt een operator met OpenTofu: `docs/06-deployment.md:534-537` en `docs/11-operator-mesh.md:309-315`. Een vervanging van Headscale staat op de roadmap: `docs/reference/roadmap.md:69`. | niemand | later |
| CMP-18 Custom VM image (should) | vm | Een eigen image in RAW of QCOW2 kan. (documentatie, 2026-12-23) | niet van toepassing | Wij draaien geen applicaties op VM's of serverless. De beheer-VM's (Headscale, Atlantis en de mesh-router) raakt deze check niet: ze starten uit het standaardimage van Debian 12: `deploy/opentofu/ovhcloud/lakehouse/hub/mesh.tf:82`, `deploy/opentofu/ovhcloud/lakehouse/hub/atlantis.tf:455` en `deploy/opentofu/ovhcloud/lakehouse/modules/mesh-router/main.tf:33`. | niemand | - |
| CMP-19 Automated OS patching (should) | vm | Patches van het besturingssysteem zijn voor de klant. (documentatie, 2026-12-23) | gat | Bij Headscale is een nieuwe versie handwerk op de VM: `docs/11-operator-mesh.md:543-545`. Een nieuwe versie van Atlantis of Tailscale vervangt de VM van Atlantis: `docs/06-deployment.md:498`. Bij de mesh-router vervangt elke wijziging van cloud-init de VM: `deploy/opentofu/ovhcloud/lakehouse/modules/mesh-router/main.tf:60-65`. Een vast ritme voor updates van het besturingssysteem staat niet in het ontwerp. | niemand | later |
| CMP-20 Encrypted boot disks (should) | vm | Een VM die start van een volume met LUKS heeft versleutelde schijven. Voor een lokale schijf noemt de documentatie niets. (getest, 2026-12-23) | gat | De drie soorten starten uit een image en kiezen geen volume, dus ze krijgen een lokale schijf: `deploy/opentofu/ovhcloud/lakehouse/hub/mesh.tf:160-173`, `deploy/opentofu/ovhcloud/lakehouse/hub/atlantis.tf:448-463` en `deploy/opentofu/ovhcloud/lakehouse/modules/mesh-router/main.tf:68-82`. | Dataminded | later |
| CMP-01 Private networking (must) | serverless | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | niet van toepassing | Wij draaien geen applicaties op VM's of serverless. | niemand | - |
| CMP-02 Fixed egress IP (should) | serverless | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | niet van toepassing | Wij draaien geen applicaties op VM's of serverless. | niemand | - |
| CMP-03 Private ingress (should) | serverless | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | niet van toepassing | Wij draaien geen applicaties op VM's of serverless. | niemand | - |
| CMP-04 Public ingress (must) | serverless | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | niet van toepassing | Wij draaien geen applicaties op VM's of serverless. | niemand | - |
| CMP-05 Secret integration (must) | serverless | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | niet van toepassing | Wij draaien geen applicaties op VM's of serverless. | niemand | - |
| CMP-06 Attached workload identity (should) | serverless | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | niet van toepassing | Wij draaien geen applicaties op VM's of serverless. | niemand | - |
| CMP-07 Registry pull without credentials (should) | serverless | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | niet van toepassing | Wij draaien geen applicaties op VM's of serverless. | niemand | - |
| CMP-08 Job reliability (should) | serverless | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | niet van toepassing | Wij draaien geen applicaties op VM's of serverless. | niemand | - |
| CMP-09 Logs and telemetry (must) | serverless | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | niet van toepassing | Wij draaien geen applicaties op VM's of serverless. | niemand | - |
| CMP-10 Network reliability (should) | serverless | Niet beoordeeld door Dataminded. (niet beoordeeld, 2026-12-19) | niet van toepassing | Wij draaien geen applicaties op VM's of serverless. | niemand | - |
| CMP-11 Production ready (must) | serverless | Een alfa in Parijs die nog niet open is. (documentatie, 2026-12-19) | niet van toepassing | Wij draaien geen applicaties op VM's of serverless. | niemand | - |

## Audit en netwerk

### Auditlogs van beheerde diensten

Logs Data Platform is de logdienst van OVHcloud, en beheerde diensten sturen hun logs daar met een abonnement naartoe.
In `deploy/opentofu/ovhcloud/` staat daar nu niets voor.

| Bron | Wat erin staat | Resource in provider 2.27.0 |
|---|---|---|
| [Kubernetes](https://docs.ovhcloud.com/en/guides/public-cloud/containers-orchestration/managed-kubernetes/forwarding-audit-logs) | gebruiker, bronadres, actie en object. Van Secrets en ConfigMaps alleen de metadata | `ovh_cloud_project_kube_log_subscription` |
| [PostgreSQL](https://docs.ovhcloud.com/en/guides/public-cloud/databases/logs-to-customers) | servicelogs, en geen volledig log van alle query's | `ovh_cloud_project_database_log_subscription` |
| [OKMS](https://docs.ovhcloud.com/en/guides/manage-and-operate/kms/logs) | bronadres, identiteit, actie, resource en status | niet gevonden, alleen via console en API |
| [Account, IAM en API](https://docs.ovhcloud.com/en/guides/manage-and-operate/iam/logs-forwarding) | logins, API-aanroepen en besluiten van policies | `ovh_me_logs_audit_log_subscription`, `ovh_me_api_log_subscription` en `ovh_iam_log_subscription` |
| [Objectopslag](https://docs.ovhcloud.com/en/guides/manage-and-operate/observability/logs-data-platform/service-logs) | staat niet op de lijst van Logs Data Platform | geen, want alleen het access log in een bucket bestaat |

De bestemming is een stream, en die maakt OpenTofu met `ovh_dbaas_logs_output_graylog_stream`.
De resource vraagt een titel en een beschrijving, en regelt ook de termijn en het archief.

**Termijn.**
Een stream is [14 dagen, 1 maand, 3 maanden of 1 jaar](https://docs.ovhcloud.com/en/guides/manage-and-operate/observability/logs-data-platform/introduction) doorzoekbaar, en die keuze ligt daarna vast.
Een archief blijft 1, 2, 5 of 10 jaar staan.

**Bescherming.**
Niemand kan een losse regel wissen of wijzigen.
Wie de stream verwijdert, verwijdert ook [de archieven](https://docs.ovhcloud.com/en/guides/manage-and-operate/observability/logs-data-platform/archive-cold-storage).
Volgens artikel 5.4.2 van de [voorwaarden](https://contract.eu.ovhapis.com/1.0/pdf/contract_partLogsDataPlatform-we.pdf) maakt OVHcloud geen back-up van de inhoud.
Een beheerder kan het auditlog daar dus wissen.
Een kopie naar een vergrendelde bucket is een richting, die eerst [een eigen test](#object-lock-op-logs) vraagt.

**Export.**
Een archief is per dag op te halen met een tijdelijke URL uit de API, of met het hulpmiddel `ldp-archive-mirror`.

**Prijs.**
Volgens de [prijslijst van OVHcloud](https://eu.api.ovh.com/1.0/order/catalog/public/logs?ovhSubsidiary=FR) is de eerste GB per maand gratis.
Daarna kost een GB € 0,99 per maand, en vanaf 101 GB € 0,39.
Het archief kost € 0,10 per GB per maand, of € 0,01 in de klasse Public Cloud Archive.
Alle bedragen zijn exclusief btw.
Het doorsturen van accountlogs is gratis.

PostgreSQL logt trage query's boven 1 seconde en foute query's, [met de waarden erin](https://docs.ovhcloud.com/en/guides/public-cloud/databases/concepts-security-overview).
Met echte data staan er dan persoonsgegevens in het log.
Twee instellingen beperken dat: `pg.log_min_duration_statement` op `-1` en `pg.log_error_verbosity` op `TERSE`.

### Access log van de objectopslag

Het [access log](https://docs.ovhcloud.com/en/guides/storage-and-backup/object-storage/s3-server-access-logging) noemt de S3-gebruiker, het adres, de actie, de key en de status.
Bij ons is de S3-gebruiker een dienst, dus het log noemt geen persoon.
Het log komt in een bucket in dezelfde regio.
De gids zegt niets over een doelbucket met object lock.
De resource `ovh_cloud_storage_object_bucket` heeft geen attribuut voor logging.

Voor de meting kregen twee buckets een access log, één met een gewone doelbucket en één met een doelbucket met object lock.
Daarna deden vier S3-gebruikers elk 20 aanvragen.
Na ruim een uur is het log gecontroleerd op de request-ID's van die aanvragen.
Dit zijn alle regels van de start en van de controle:

```text
RESULT {"part": "storage", "subject": "logs-plain", "case": "access-log instelling", "outcome": "werkt", "detail": "logging van bucket data: HTTP 200"}
RESULT {"part": "storage", "subject": "reader_a", "case": "access-log aanvragen op data", "outcome": "werkt", "detail": "20 van 20 aanvragen gelukt, met request-ID"}
RESULT {"part": "storage", "subject": "reader_b", "case": "access-log aanvragen op data", "outcome": "werkt", "detail": "20 van 20 aanvragen gelukt, met request-ID"}
RESULT {"part": "storage", "subject": "logs-locked", "case": "access-log instelling", "outcome": "werkt", "detail": "logging van bucket proxy: HTTP 200"}
RESULT {"part": "storage", "subject": "proxy_1", "case": "access-log aanvragen op proxy", "outcome": "werkt", "detail": "20 van 20 aanvragen gelukt, met request-ID"}
RESULT {"part": "storage", "subject": "owner", "case": "access-log aanvragen op proxy", "outcome": "werkt", "detail": "20 van 20 aanvragen gelukt, met request-ID"}
RESULT {"part": "storage", "subject": "logs-plain", "case": "access-log volledigheid", "outcome": "werkt", "detail": "alle 40 aanvragen staan in het log; eerste logobject 1066 s na de instelling, gemeten na 3675 s"}
RESULT {"part": "storage", "subject": "logs-plain", "case": "access-log requester", "outcome": "werkt met omweg", "detail": "het log noemt niet in elke regel een bekend ID, en geeft elk van 2 gebruikers een eigen ID"}
RESULT {"part": "storage", "subject": "logs-locked", "case": "access-log volledigheid", "outcome": "werkt", "detail": "alle 40 aanvragen staan in het log; eerste logobject 1067 s na de instelling, gemeten na 3671 s"}
RESULT {"part": "storage", "subject": "logs-locked", "case": "access-log requester", "outcome": "werkt met omweg", "detail": "het log noemt niet in elke regel een bekend ID, en geeft elk van 2 gebruikers een eigen ID"}
```

- **Volledigheid.** Alle 80 van de 80 aanvragen stonden in het log, 40 per bucket.
  Ook de doelbucket met object lock ontving het log.
- **Vertraging.** Het eerste logobject kwam ongeveer 18 minuten na het aanzetten.
  Per regel zat er 3 tot 25 minuten tussen de aanvraag en het logobject.
  Bij de controle was de nieuwste regel 43 minuten oud.
  Aanvragen van een latere proef stonden er nog niet in, en of die de bucket hebben bereikt, is niet vastgesteld.
  Noem een ontbrekende regel dus niet te snel verloren.
- **Gebruiker.** Het log noemt de S3-gebruiker, in de vorm `<nummer>:user-<naam>`.
  De uitkomst is `werkt met omweg`, omdat de controle die ID's vooraf niet kende.
  Met de hand vergeleken was de naam in alle 80 regels gelijk aan de gebruikersnaam in de API van OVHcloud.
  Bij ons hoort die gebruiker bij een dienst, dus het log wijst geen persoon aan.
- **Geweigerde aanvragen.** Die staan ook in het log, met HTTP 403 `AccessDenied`.

Dit is één meting, in één regio en met weinig verkeer.

### Object lock op logs

Object lock op een bucket met logs is in deze spike geprobeerd.
De uitwerking volgt later, en de code van die proef staat niet in de repository.
Deze notitie geeft er daarom geen oordeel over.

Een vergrendelde bucket voor logs is een richting.
Die vraagt eerst een eigen test in de gekozen opzet.

### Netwerkverkeer

OVHcloud biedt geen flow logs voor het privénetwerk of de gateway.
In een tijdelijk cluster in Parijs zijn daarom Hubble, een NetworkPolicy en het uitgaande adres gemeten.
Het cluster had één node, zonder publiek adres.

**Hubble.**
Hubble is het onderdeel van Cilium dat netwerkstromen laat zien.
De proef maakte verkeer van een pod naar S3, en zocht die stroom daarna met `hubble observe` op de node.

```text
RESULT {"part": "paris", "subject": "cilium", "case": "hubble", "outcome": "werkt", "detail": "Hubble stond al aan, de instelling zelf is niet gemeten: hubble observe toont spike/hubble-client naar <ip>, poort 443, FORWARDED"}
```

- Hubble stond in dit nieuwe cluster al aan, in de configuratie die OVHcloud bij het cluster levert.
- OVHcloud beheert Cilium.
  Een klant kan het [alleen aanpassen met `CiliumNodeConfig`](https://docs.ovhcloud.com/en/guides/public-cloud/containers-orchestration/managed-kubernetes/customizing-cilium), en moet daarna de DaemonSet `cilium` herstarten.
  Zo'n object kan Hubble per node aan- of uitzetten.
  Het was hier niet nodig, dus die instelling is niet gemeten.
- De geleverde configuratie noemt geen bestand voor de export van stromen.
  Zonder dat bestand staat de [export van Hubble](https://docs.cilium.io/en/v1.18/observability/hubble/configuration/export/) uit.
  Cilium houdt de stromen dan alleen in [een buffer met een vaste grootte](https://docs.cilium.io/en/v1.18/cmdref/cilium-agent/).
  Voor een auditlog moet je de export en de opslag dus zelf regelen, en dat is niet gemeten.

**NetworkPolicy.**
Een client maakte verbinding met een server in dezelfde namespace, eerst zonder policy en daarna met een policy die alles weigert.

```text
RESULT {"part": "paris", "subject": "cilium", "case": "network-policy", "outcome": "werkt", "detail": "verbinding zonder policy, time-out met de policy, en weer verbinding na het verwijderen; geblokkeerd na 0 s, terug na 0 s"}
```

"0 s" betekent dat de eerste poging al de nieuwe uitkomst gaf.
Een NetworkPolicy werkt ook op dev, zoals [de metingen van 24 december](ovhcloud-lakehouse.md#24-december-operatorroute) laten zien.

**Uitgaand adres.**
Een pod in Parijs las een object uit de bucket in `RBX`.
De policy van `reader_a` liet eerst alleen het adres van de gateway toe, en daarna alleen een ander adres.
`reader_b` had geen voorwaarde op het adres en diende als controle.
Dit zijn alle regels van de tweede run:

```text
RESULT {"part": "paris", "subject": "reader_b", "case": "egress-ip controle", "outcome": "werkt", "detail": "de pod leest het testobject zonder adresvoorwaarde: HTTP 200"}
RESULT {"part": "paris", "subject": "reader_a", "case": "egress-ip adres van de gateway", "outcome": "werkt", "detail": "policy met alleen het adres van de gateway, 46 s na de apply, reader_a: HTTP 200, reader_b zonder adresvoorwaarde: HTTP 200"}
RESULT {"part": "paris", "subject": "reader_a", "case": "egress-ip ander adres", "outcome": "werkt", "detail": "policy met alleen een ander adres, 58 s na de apply, reader_a: HTTP 403 AccessDenied, reader_b zonder adresvoorwaarde: HTTP 200"}
```

- S3 in `RBX` zag voor deze pod in Parijs dus het adres van de gateway.
  Het verkeer ging tussen twee regio's.
  Een cluster in dezelfde regio als de bucket is niet gemeten.
- De eerste run gaf dezelfde uitkomsten, na 3 seconden voor het toelaten en 44 seconden voor het weigeren.
  Die run eindigde met een fout bij het opruimen, omdat de API van het cluster even geen antwoord gaf.
- Die tijden bevatten ook het starten van de pod, en mogelijk een moment waarop het cluster geen antwoord gaf.
  Ze meten dus niet hoe snel een policy ingaat.
- De proef gebruikte één pod op één node.

## S3-toegang

OVHcloud heeft geen STS, en [onze eerdere meting](ovhcloud-s3-toegang.md) en die van Dataminded komen daarin overeen.
Een sleutel per dienst blijft daarom de basis.

Dataminded toonde dat een S3-policy een sleutel aan een bronadres kan binden.
Onze policy's doen dat nog niet.
Onze eigen meting bevestigt dat voor een gebruiker die geen eigenaar van de bucket is.

In de proef hadden `reader_a` en `owner` een policy met `aws:SourceIp`, en `reader_b` had die voorwaarde niet.
Eerst stond het eigen adres in de policy, en daarna een ander adres.
Hieronder staan 9 van de 27 regels.
Weggelaten zijn het schrijven van de testbestanden en de regels die voor dezelfde gebruiker hetzelfde tonen met een andere bewerking.
Ook de regels van `reader_b` en `owner` binnen het toegestane adres zijn weggelaten, want die geven allemaal HTTP 200.

```text
RESULT {"part": "storage", "subject": "reader_a", "case": "source-ip get binnen allowed_cidrs", "outcome": "werkt", "detail": "HTTP 200"}
RESULT {"part": "storage", "subject": "reader_a", "case": "source-ip weigering gaat in", "outcome": "werkt", "detail": "67 s na de apply, eerste meting na 2 s, met get, put, list"}
RESULT {"part": "storage", "subject": "reader_b", "case": "source-ip get buiten allowed_cidrs", "outcome": "werkt", "detail": "HTTP 200"}
RESULT {"part": "storage", "subject": "reader_a", "case": "source-ip get buiten allowed_cidrs", "outcome": "werkt", "detail": "geweigerd buiten allowed_cidrs: HTTP 403 AccessDenied"}
RESULT {"part": "storage", "subject": "owner", "case": "source-ip get buiten allowed_cidrs", "outcome": "werkt", "detail": "de regel klopt, de eigenaar komt er 305 s na de weigering van reader_a nog in: HTTP 200"}
RESULT {"part": "storage", "subject": "reader_a", "case": "source-ip put buiten allowed_cidrs", "outcome": "werkt", "detail": "geweigerd buiten allowed_cidrs: HTTP 403 AccessDenied"}
RESULT {"part": "storage", "subject": "reader_a", "case": "source-ip list buiten allowed_cidrs", "outcome": "werkt", "detail": "geweigerd buiten allowed_cidrs: HTTP 403 AccessDenied"}
RESULT {"part": "storage", "subject": "reader_a", "case": "source-ip read_parquet buiten allowed_cidrs", "outcome": "werkt", "detail": "geweigerd buiten allowed_cidrs: HTTP 403 AccessDenied"}
RESULT {"part": "storage", "subject": "reader_a", "case": "source-ip toestemming gaat in", "outcome": "werkt", "detail": "62 s na de apply, eerste meting na 2 s, met get, put, list"}
```

- Buiten het toegestane adres krijgt de sleutel HTTP 403 `AccessDenied` op get, put en list met boto3, en op `read_parquet` met DuckDB.
- De weigering ging 67 seconden na de `tofu apply` in, en de toestemming kwam na 62 seconden terug.
  Dat is één meting per richting, met ongeveer 5 seconden tussen de pogingen.
- De eigenaar van de bucket kwam er 305 seconden na de weigering van `reader_a` nog in, terwijl zijn policy in dezelfde apply was gewijzigd.
  In deze proef hield een voorwaarde op het adres in een `Allow` de eigenaar dus niet tegen.
  Een expliciete `Deny` is niet getest.
  Geef een dienst daarom nooit de sleutel van de eigenaar.
- De proef wijzigde de policy.
  Het adres van de client bleef gelijk.

OVHcloud heeft sinds kort een [privé-endpoint](https://docs.ovhcloud.com/en/guides/storage-and-backup/object-storage/s3-private-endpoint) voor objectopslag, in bèta en zonder SLA.
Een policy met `aws:SourceVpce` maakt dat endpoint de enige weg naar de bucket.
Het is gratis, haalt 500 Mbps en bestaat ook in Roubaix en Parijs.
Provider 2.27.0 heeft er de resource `ovh_cloud_private_endpoint` voor.
Dataminded testte `aws:SourceVpc` en noemt dit endpoint niet, en wij hebben het ook niet getest.

### Tijdelijke sleutels via een S3-proxy

Een S3-proxy staat tussen de diensten en de bucket, en houdt als enige de vaste sleutel van OVHcloud.
Een dienst wisselt een token van Zitadel bij de proxy in voor een tijdelijke sleutel, met de rechten van één rol.
Wij hebben drie proxy's gedraaid en vergeleken met vier andere routes.
De lagen waren in de proef prefixen in één bucket, net als op dev.

| Route | Tijdelijkheid | Rechten per laag | DuckDB en DuckLake | Audit | Waarde van een gelekte sleutel | Beheer |
|---|---|---|---|---|---|---|
| Versity v1.12.0 | Werkt. Een sleutel van 15 minuten is daarna geweigerd. Heeft ook `AssumeRole`, dat Lakekeeper nodig heeft | Werkt voor get, put, list, copy en batch-delete | Beide werken | Het log noemt de tijdelijke sleutel-ID bij de aanvraag, en de gebruiker niet | Eén laag tot het einde van de sleutel, en alleen via de proxy | Een eigen dienst in het datapad, met `versity-iam` ernaast. Die tweede dienst bewaart gebruikers, rollen en sleutels in een eigen volume. Apache-2.0, 14 releases in een jaar en 5 sinds 1 september |
| Multistore v0.8.0 | Werkt, met `AssumeRoleWithWebIdentity` en zonder `AssumeRole` | Werkt voor dezelfde vijf | Beide werken | Het log noemt bij de aanvraag geen gebruiker, en bij een toegestane aanvraag geen resultaat | Eén laag tot het einde van de sleutel, en volgens de opzet alleen via de proxy | Een eigen dienst in het datapad. MIT, 16 releases in een jaar en 1 sinds 1 september |
| S3 Sentinel, commit `845e67b` | Geeft tijdelijke sleutels met `AssumeRoleWithWebIdentity`. Het verlopen is niet getest, want `layers` faalde | Get en put zijn geweigerd. List, copy en batch-delete lukten op een andere laag | Beide werken | Niet getest, want `layers` faalde | Meer dan één laag, want list, copy en batch-delete zijn niet per laag te beperken | Een eigen dienst in het datapad, met OPA ernaast. MIT, 1 release in een jaar en 0 sinds 1 september |
| fakes3pp v5.2.0, alleen gelezen | `AssumeRoleWithWebIdentity`, op papier | Een policy per rol, op papier | DuckLake kan niet opruimen, want `DeleteObject` ontbreekt | Het log noemt de sleutel-ID, op papier | Niet getest | Een eigen dienst in het datapad. AGPL-3.0, 9 releases in een jaar en 3 sinds 1 september |
| Sleutel per dienst, zoals nu op pad C | Geen. De sleutel geldt tot de gebruiker is vervangen | Werkt voor de objecten, volgens [de meting per laag](ovhcloud-s3-toegang.md#een-sleutel-per-laag). Op pad C kan elke dienst wel [de bestandsnamen van alle lagen](../architecture/access.md#bekende-valkuilen) opvragen | Beide werken | Het [access log](#access-log-van-de-objectopslag) van OVHcloud noemt de S3-gebruiker, dus de dienst. Wij zetten dat log nog niet aan | De lagen van die dienst, vanaf elk adres. [Vervangen](../architecture/access.md#een-gelekte-s3-sleutel-op-pad-c-vervangen) vraagt een nieuwe gebruiker | Geen extra dienst. OpenTofu maakt de gebruikers |
| Sleutel per dienst met bron-IP | Als hierboven | Als hierboven | `read_parquet` is gemeten. DuckLake met deze voorwaarde is niet getest | Als hierboven. Een weigering staat er ook in | Niets buiten het toegestane adres, voor een gebruiker die geen eigenaar is | Geen extra dienst. De policy krijgt één voorwaarde, die bij een nieuw adres mee moet |
| Remote signing met Lakekeeper v0.15.3 | De engine krijgt geen S3-sleutel | Per tabel, via de catalogus | [PyIceberg werkt, DuckDB 2.0.1 niet](ovhcloud-s3-toegang.md#uitkomst-per-route). DuckLake gebruikt Lakekeeper niet | Niet gemeten | Er is bij de engine geen S3-sleutel om te lekken | Lakekeeper in elk geval, en het lake op Iceberg |

[fakes3pp v5.2.0](https://github.com/VITObelgium/fakes3pp/releases/tag/v5.2.0) is niet gedraaid.
In de code van die versie komt `DeleteObject` niet voor, en `DeleteObjects` dus ook niet.
DuckLake heeft die nodig om oude bestanden op te ruimen.

De kolom over een gelekte sleutel gaat alleen over de S3-sleutel.
Een dienst achter een proxy houdt ook een blijvend secret van Zitadel, en dat geeft steeds nieuwe tijdelijke sleutels.
Bij remote signing houdt de dienst een login op de catalogus.

De aantallen releases tellen van 27 december 2025 tot en met 27 december 2026, en vanaf 1 september 2026.
De bron is de GitHub API, gelezen op 27 december 2026, zonder de losse releases van de Helm-chart van fakes3pp.
Bij Multistore schrijven de makers in de README dat het project experimenteel is en dat interfaces kunnen veranderen.

#### Keuze

**Nu: een sleutel per dienst, met een voorwaarde op het bronadres.**
De sleutels per dienst draaien al, en [Toegang](../architecture/access.md#aparte-sleutels-voor-schrijven-en-lezen) beschrijft ze.
Een omgeving heeft [één vast uitgaand adres](ovhcloud-lakehouse.md#projecten-en-netwerk), en de meting hierboven toont dat OVHcloud een sleutel daarbuiten weigert.
Zo verliest een gelekte sleutel buiten het platform zijn waarde, zonder dat er een dienst bij komt.
De voorwaarde staat nog niet in onze policy.
"Nu" noemt hier de route die we kiezen.
Issue [#665](https://github.com/ceferonl/polder/issues/665) wijzigt de policy.

In [de meting in Parijs](#netwerkverkeer) zag S3 voor een pod het adres van de gateway.
Dat cluster stond in `EU-WEST-PAR` en de bucket in `RBX`, terwijl onze eigen omgeving beide in Roubaix heeft.

Twee metingen gaan daarom nog aan de wijziging vooraf:

- Het bronadres dat S3 ziet vanuit een cluster in dezelfde regio als de bucket.
- Of DuckLake met deze voorwaarde schrijft, leest en opruimt.

De route heeft drie grenzen:

- Pods achter dezelfde gateway delen naar verwachting één adres, dus de voorwaarde scheidt diensten niet van elkaar.
- De sleutel van de eigenaar van de bucket valt erbuiten, zoals de meting laat zien.
- `just padc-s3-key-check` draait op de computer van de operator, dus die controle heeft dan een toegestaan adres nodig.

**Later: Versity als proxy, met Lakekeeper dat per tabel een sleutel uitdeelt.**
Met DuckLake geeft een proxy een sleutel per laag, en die scheiding hebben we met de sleutels per dienst al grotendeels.
De proxy past daarom pas bij het moment waarop het lake op Iceberg staat, zoals [de roadmap](roadmap.md) het noemt, en waarop een sleutel per dienst te ruim is.
Versity haalde alle harde tests, weigerde een vervalste handtekening en heeft als enige van de drie `AssumeRole`.
Daarmee gaf Lakekeeper in de proef een sleutel uit die de eigen tabel las.
Met die sleutel waren schrijven naast de tabel, silver lezen en silver opsommen geweigerd.

De route heeft ook kosten en risico's:

- Er komen twee diensten bij die beschikbaar moeten blijven, de proxy en `versity-iam`.
  De proxy houdt de vaste sleutel van de bucket, en die hoort dan ook een voorwaarde op het bronadres te krijgen.
  `versity-iam` heeft eigen state, die in de back-up moet.
- De gebruikte onderdelen zijn jong.
  De losse IAM-dienst bestaat sinds [v1.8.0](https://github.com/versity/versitygw/releases/tag/v1.8.0) van 4 september 2026.
  `AssumeRole` bestaat sinds [v1.12.0](https://github.com/versity/versitygw/releases/tag/v1.12.0) van 7 december 2026, 20 dagen voor de test.
- GitHub toont op 27 december 2026 [13 beveiligingsmeldingen](https://github.com/versity/versitygw/security/advisories), waarvan 12 sinds juli 2026.
  Eén is kritiek en drie zijn hoog.
  De drie meldingen van 8 december zijn opgelost in v1.12.0, de geteste versie.
  Snel bijwerken hoort dus bij het beheer.

Kijk eerst opnieuw als OVHcloud zelf STS levert of als DuckDB remote signing ondersteunt, want dan is de proxy misschien niet nodig.

#### Afvaltests

Een kandidaat valt af op `duckdb`, `ducklake`, `layers` of `expiry`.
`forged-signature` en `audit` tellen mee in de keuze.
Dit zijn alle regels van de drie kandidaten, op de drie regels na die voor S3 Sentinel alleen "niet getest, want afgevallen op `layers`" melden.

```text
RESULT {"part": "proxy", "subject": "versity", "case": "duckdb", "outcome": "werkt", "detail": "1000 rijen geschreven met COPY en gelezen met read_parquet"}
RESULT {"part": "proxy", "subject": "versity", "case": "ducklake", "outcome": "werkt", "detail": "som 6 en na het opruimen 6, verwacht 6; bestanden op OVHcloud van 4 naar 1"}
RESULT {"part": "proxy", "subject": "versity", "case": "layers", "outcome": "werkt", "detail": "geweigerd: get HTTP 403 AccessDenied, put HTTP 403 AccessDenied, list HTTP 403 AccessDenied, copy HTTP 403 AccessDenied, batch-delete HTTP 200 met AccessDenied per key; op brons lukken alle vijf"}
RESULT {"part": "proxy", "subject": "versity", "case": "forged-signature", "outcome": "werkt", "detail": "geweigerd: HTTP 403 SignatureDoesNotMatch"}
RESULT {"part": "proxy", "subject": "versity", "case": "audit", "outcome": "faalt", "detail": "GetObject (toegestaan) mist gebruiker; PutObject (toegestaan) mist gebruiker; GetObject (geweigerd) mist gebruiker; bij de aanvraag staat wel de tijdelijke sleutel-ID; de gebruiker staat wel los in het log, in een regel zonder key of request-ID"}
RESULT {"part": "proxy", "subject": "versity", "case": "expiry", "outcome": "werkt", "detail": "na 960 s geweigerd: boto3 HTTP 403 InvalidAccessKeyId, DuckDB HTTP 403 InvalidAccessKeyId; dezelfde verbinding van DuckDB gaat verder met een nieuwe sleutel"}
RESULT {"part": "proxy", "subject": "multistore", "case": "duckdb", "outcome": "werkt", "detail": "1000 rijen geschreven met COPY en gelezen met read_parquet"}
RESULT {"part": "proxy", "subject": "multistore", "case": "ducklake", "outcome": "werkt", "detail": "som 6 en na het opruimen 6, verwacht 6; bestanden op OVHcloud van 4 naar 1"}
RESULT {"part": "proxy", "subject": "multistore", "case": "layers", "outcome": "werkt", "detail": "geweigerd: get HTTP 403 AccessDenied, put HTTP 403 AccessDenied, list HTTP 403 AccessDenied, copy HTTP 403 AccessDenied, batch-delete HTTP 200 met AccessDenied per key; op brons lukken alle vijf"}
RESULT {"part": "proxy", "subject": "multistore", "case": "forged-signature", "outcome": "werkt", "detail": "geweigerd: HTTP 403 SignatureDoesNotMatch"}
RESULT {"part": "proxy", "subject": "multistore", "case": "audit", "outcome": "faalt", "detail": "GetObject (toegestaan) mist gebruiker, resultaat; PutObject (toegestaan) mist gebruiker, resultaat; GetObject (geweigerd) mist gebruiker; de gebruiker staat wel los in het log, in een regel zonder key of request-ID"}
RESULT {"part": "proxy", "subject": "multistore", "case": "expiry", "outcome": "werkt", "detail": "na 960 s geweigerd: boto3 HTTP 403 ExpiredToken, DuckDB HTTP 403 ExpiredToken; dezelfde verbinding van DuckDB gaat verder met een nieuwe sleutel"}
RESULT {"part": "proxy", "subject": "s3sentinel", "case": "duckdb", "outcome": "werkt", "detail": "1000 rijen geschreven met COPY en gelezen met read_parquet"}
RESULT {"part": "proxy", "subject": "s3sentinel", "case": "ducklake", "outcome": "werkt", "detail": "som 6 en na het opruimen 6, verwacht 6; bestanden op OVHcloud van 4 naar 1"}
RESULT {"part": "proxy", "subject": "s3sentinel", "case": "layers", "outcome": "faalt", "detail": "gelukt op zilver: list HTTP 200, copy HTTP 200, batch-delete HTTP 200; geweigerd: get HTTP 403 AccessDenied, put HTTP 403 AccessDenied; OPA krijgt van S3 Sentinel geen prefix van een lijst, geen bron van een kopie en geen keys van een batch-delete, dus geen policy kan die per laag weigeren"}
```

- **Versity.** `audit` is `faalt`, omdat het access log de tijdelijke sleutel-ID noemt en niet de gebruiker.
  Het log van de IAM-dienst noemt de gebruiker wel, maar toont van de sleutel-ID alleen het begin.
- **Multistore.** `audit` is `faalt`, omdat de gebruiker alleen in een losse regel staat, zonder key of request-ID.
  De documentatie noemt een eigen middleware in Rust als plek voor zo'n log, en die hebben wij niet gebouwd.
- **S3 Sentinel.** `layers` is `faalt`, omdat OPA de gebruiker, de actie, de bucket en één key krijgt.
  Een policy ziet dus geen prefix van een lijst, geen bron van een kopie en geen keys van een batch-delete.
  De [README](https://github.com/nclaeys/s3sentinel/blob/845e67b66c5666ca4cafa3b038d7c8504d251ad3/README.md) geeft daar geen omweg voor.
  Onze opzet zette de optionele instelling `JWT_AUDIENCE` niet, dus de proxy controleerde de doelgroep van het token niet.
  Volgens [dezelfde README](https://github.com/nclaeys/s3sentinel/blob/845e67b66c5666ca4cafa3b038d7c8504d251ad3/README.md#client-side-sigv4-signature-validation) controleert de proxy de handtekening van een aanvraag bewust niet.
  De maker geeft als reden dat het token de vertrouwensgrens is, en niet de handtekening van AWS.

#### Vervolgtests van Versity

Alleen de gekozen proxy kreeg vervolgtests.
Dit zijn alle regels.

```text
RESULT {"part": "proxy", "subject": "versity", "case": "lakekeeper", "outcome": "werkt met omweg", "detail": "het warehouse van Lakekeeper, de Iceberg-tabel in DuckDB lukken met een tijdelijke sleutel voor één tabel; naast de tabel schrijven HTTP 403 AccessDenied, zilver lezen HTTP 403 AccessDenied, zilver opsommen HTTP 403 AccessDenied; ook met een ruime rol geweigerd, dus de session policy van Lakekeeper beperkt zelf; omweg: regio us-east-1 in Lakekeeper, want de STS van Versity kent geen andere, en --allow-any-region op de proxy (https://github.com/versity/versitygw/blob/v1.12.0/cmd/versitygw/main.go)"}
RESULT {"part": "proxy", "subject": "versity", "case": "lakekeeper-log", "outcome": "werkt", "detail": "DuckDB las 1 keer een databestand, volgens het log van de proxy steeds met een tijdelijke sleutel"}
RESULT {"part": "proxy", "subject": "versity", "case": "outage-proxy", "outcome": "werkt", "detail": "toegang dicht gedurende 40 s, elke aanvraag mislukte meteen: dezelfde lezing: 22 keer geen antwoord; nieuwe write: 22 keer geen antwoord; zilver: 22 keer geen antwoord; 2.0 s na de start werkt alles weer met dezelfde sleutel"}
RESULT {"part": "proxy", "subject": "versity", "case": "outage-iam", "outcome": "werkt", "detail": "toegang dicht gedurende 40 s, dezelfde lezing lukte nog tot 1.6 s na de stop (één meting: de proxy hergebruikt een besluit zolang als --iam-standalone-policy-cache-ttl, standaard 5 s, en de stop valt ergens in die tijd): dezelfde lezing: 189 keer HTTP 500 InternalError; nieuwe write: 196 keer HTTP 500 InternalError; zilver: 189 keer HTTP 500 InternalError, 8 keer HTTP 403 AccessDenied; 0.6 s na de start werkt alles weer met dezelfde sleutel"}
RESULT {"part": "proxy", "subject": "versity", "case": "throughput", "outcome": "werkt", "detail": "1024 MB, 3 keer; schrijven in MB/s: direct 6 (6 tot 6), via de proxy 6 (5 tot 6), dus 90% van direct; op schijf 2380; lezen in MB/s: direct 24 (21 tot 26), via de proxy 25 (21 tot 27), dus 104% van direct; op schijf 17128"}
RESULT {"part": "proxy", "subject": "versity", "case": "geheugen", "outcome": "werkt", "detail": "versity vooraf 16 MiB, hoogste meting tijdens de overdracht 142 MiB, met een meting per 1 s; versity-iam vooraf 17 MiB, hoogste meting tijdens de overdracht 16 MiB, met een meting per 1 s"}
RESULT {"part": "proxy", "subject": "versity", "case": "long-run-copy", "outcome": "faalt", "detail": "de COPY breekt af met HTTP 403 InvalidAccessKeyId; gestart 30 s voor het einde van de sleutel, gestopt 136 s erna; met een verse sleutel duurt hij 174 s; onvoltooide uploads: 1; op OVHcloud is geen object zichtbaar"}
RESULT {"part": "proxy", "subject": "versity", "case": "long-run-writes", "outcome": "werkt", "detail": "met nieuwe sleutels lukken alle 41 writes in één verbinding; zonder nieuwe sleutel lukken 30 writes, en na het einde geen van 10 (10 keer HTTP 403 InvalidAccessKeyId)"}
RESULT {"part": "proxy", "subject": "versity", "case": "rotation", "outcome": "werkt", "detail": "de wissel met herstart: 1 van 15 mislukt binnen 1.7 s (1 keer geen antwoord); na de wissel: 0 van 21 mislukt; het verwijderen van de oude sleutel: 0 van 166 mislukt; met alleen de nieuwe sleutel: 0 van 24 mislukt; de client herhaalt niets, en de proxy leest zijn sleutel alleen bij de start"}
```

- **Lakekeeper.** Lakekeeper vroeg met `AssumeRole` een sleutel, en DuckDB maakte en las daarmee een Iceberg-tabel.
  Die sleutel mocht niets naast de tabel schrijven, en niets van silver lezen of opsommen.
  Dat bleef zo toen de rol zelf de hele bucket mocht gebruiken, dus de policy die Lakekeeper meestuurt beperkt zelf.
  Lakekeeper kent één regio voor S3 en STS, en de STS van Versity accepteert alleen `us-east-1`.
  Daarom staat in Lakekeeper `us-east-1` en op de proxy `--allow-any-region`.
- **Storing.** Zonder de proxy of zonder de IAM-dienst blijft de toegang dicht.
  Na het stoppen van de IAM-dienst lukte dezelfde lezing nog 1,6 seconde, door de cache van de proxy.
  Dat is één meting, en de cache duurt standaard hoogstens 5 seconden.
  Een tijdelijke sleutel werkte niet rechtstreeks op OVHcloud.
- **Snelheid.** De internetlijn van het werkstation bepaalde de snelheid, met ongeveer 6 MB/s schrijven en 24 MB/s lezen.
  Schrijven via de proxy was in alle drie de rondes trager, en lezen was even snel.
  Wat de proxy binnen OVHcloud haalt, is niet gemeten.
  Het geheugen van de proxy kwam niet boven 142 MiB.
- **Lange `COPY`.** Een `COPY` die langer duurt dan zijn sleutel, mislukt.
  De meting startte 30 seconden voor het einde van de sleutel, en de `COPY` brak af op een aanvraag van na dat einde.
  Er was geen half bestand zichtbaar, en er bleef één onvoltooide upload achter.
  Vraag dus vooraf een sleutel die langer geldt dan de langste write.
  OVHcloud voert een levenscyclusregel voor onvoltooide uploads uit, volgens [een meting](lake-op-objectopslag.md#afgebroken-uploads) in `GRA`.
  In `RBX` is dat niet gemeten.
  Een eigen opruimjob is met die regel niet nodig, maar onze OpenTofu-code zet haar nog op geen enkele bucket.
- **Kleine writes.** Eén verbinding van DuckDB ging 20 minuten door met elke 10 minuten een nieuw secret.
- **Rotatie.** De proxy leest de vaste sleutel van OVHcloud alleen bij de start, dus een nieuwe sleutel vraagt een herstart.
  In die herstart mislukte 1 van 15 writes, zonder herhaling door de client.
  Tijdens en na het verwijderen van de oude S3-gebruiker mislukte geen write.
  De oude sleutel gaf na 87 seconden HTTP 403 `AccessDenied`.
  Dat kan ook door de verwijderde policy komen, dus het bewijst niet dat OVHcloud de sleutel zelf niet meer kent.

De metingen aan de proxy's zijn van 27 december 2026.
Elke vervolgtest liep één keer, en alleen `throughput` herhaalt de overdracht drie keer.
De proxy en de runner draaiden in containers op één werkstation buiten OVHcloud, met de echte bucket in `RBX`.
De afvaltests liepen zonder de instelling `--allow-any-region`.
Daarna zijn `layers` en `forged-signature` met die instelling herhaald, met dezelfde uitkomst, en alle vervolgtests liepen ermee.

### Versleuteling van de bucket

Dit zijn alle regels van de tweede run.
De eerste run sloeg het geval met `AES256` over, door een fout in onze eigen code.

```text
RESULT {"part": "storage", "subject": "owner", "case": "encryption nieuw object", "outcome": "faalt", "detail": "S3 meldt geen versleuteling voor dit object"}
RESULT {"part": "storage", "subject": "owner", "case": "encryption AES256 als standaard", "outcome": "werkt", "detail": "ServerSideEncryption is AES256, vooraf: geen"}
RESULT {"part": "storage", "subject": "owner", "case": "encryption klantsleutel", "outcome": "niet getest", "detail": "EU_CLOUD_SPIKE_OKMS_KEY_ID is leeg"}
RESULT {"part": "storage", "subject": "owner", "case": "encryption standaard hersteld", "outcome": "werkt", "detail": "teruggelezen: de standaard van de bucket is weer zoals vooraf"}
```

- Zonder standaard op de bucket meldt S3 geen versleuteling voor een nieuw object.
  Dat zegt niet hoe de schijven van OVHcloud de data bewaren.
- Met `AES256` als standaard meldt een nieuw object `AES256`.
  Daarna is de oude instelling teruggezet en teruggelezen.
- De klantsleutel is niet getest, zie ENC-05 bij [de verschillen](#verschillen-met-onze-metingen).

De uitkomst komt overeen met die van Dataminded.
Het nieuwe object zonder standaard is in beide runs gemeten, met dezelfde uitkomst.
Het geval met `AES256` is één keer gemeten.
Voor ENC-01 betekent dit dat onze code de versleuteling zelf moet aanzetten.

## Secrets

### Geheimen in de state

De provider `ovh/ovh` 2.27.0 heeft geen enkel write-only argument.
Een geheim dat een resource maakt of ontvangt, komt daarom altijd in de state.
De lijst hieronder komt uit `tofu providers schema -json`, voor de types die `lakehouse` en `integration` gebruiken.
Er is geen state gelezen.

| Type | Geheim attribuut |
|---|---|
| `ovh_cloud_project_database_postgresql_user` | `password` |
| `ovh_cloud_project_database_user` | `password` |
| `ovh_cloud_project_kube` | `kubeconfig`, `kubeconfig_attributes` |
| `ovh_cloud_project_user` | `password` |
| `ovh_cloud_project_user_s3_credential` | `secret_access_key` |
| `ovh_cloud_instance` | `user_data` |
| `ovh_me_api_oauth2_client` | `client_secret` |
| `ovh_me_identity_user` | `password` |
| `ovh_me_identity_user_token` | `token` |
| `ovh_okms_secret`, als resource en als data source | `version.data` en `data` |
| `ovh_cloud_project_database_kafka_user_access`, een data source | `key` |
| `random_password` | `result`, `bcrypt_hash` |
| `kubernetes_secret_v1` | `data`, `binary_data` |
| `tls_private_key` | alle attributen met de private sleutel |
| `tls_cert_request`, `tls_self_signed_cert` | `private_key_pem` |
| `tls_locally_signed_cert` | `ca_private_key_pem` |

`helm_release` heeft ook gevoelige attributen, en onze code vult die niet.
`terraform_remote_state` staat zonder gevoelig attribuut in het schema.
In een proef met verzonnen waarden kwam een gevoelige output van de ene root toch leesbaar in de state van de andere root.

De providers `kubernetes`, `helm` en `tls` hebben wel write-only argumenten.
Voor de types van OVHcloud helpt dat niet, dus versleuteling van de hele state is de oplossing.
[#640](https://github.com/ceferonl/polder/issues/640) beschrijft dat, voor de state en de planbestanden.
OVHcloud bewaart de `user_data` van een VM ook bij de VM zelf, en daar verandert #640 niets aan.

### Verlopen en toegang

Een versie in Secret Manager kan vanzelf verlopen.
Wat External Secrets dan doet, is niet gemeten, want daarvoor is een OKMS-domein nodig en dat is niet gemaakt.
OVHcloud kan toegang per secret geven, en onze lezers hebben nu toegang per secretdomein.

## Volumes in Kubernetes

De proef in Parijs maakte per StorageClass een volume van 10 GiB, en las in de API van OVHcloud of het versleuteld was.
`faalt` betekent hier dat het volume niet versleuteld is.
Dit zijn alle regels van de tweede run:

```text
RESULT {"part": "paris", "subject": "mks", "case": "volume StorageClasses", "outcome": "werkt", "detail": "standaard: csi-cinder-high-speed-gen2; aanwezig: csi-cinder-high-speed (Delete), csi-cinder-high-speed-gen2 (Delete), csi-cinder-high-speed-gen2-luks (Delete), csi-cinder-high-speed-luks (Delete)"}
RESULT {"part": "paris", "subject": "csi-cinder-high-speed", "case": "volume versleuteld", "outcome": "faalt", "detail": "type HIGH_SPEED, niet versleuteld volgens encryption.enabled in API v2"}
RESULT {"part": "paris", "subject": "csi-cinder-high-speed-gen2", "case": "volume versleuteld", "outcome": "faalt", "detail": "type HIGH_SPEED_GEN2, niet versleuteld volgens encryption.enabled in API v2"}
RESULT {"part": "paris", "subject": "csi-cinder-high-speed-gen2-luks", "case": "volume versleuteld", "outcome": "werkt", "detail": "type HIGH_SPEED_GEN2, versleuteld volgens encryption.enabled in API v2"}
RESULT {"part": "paris", "subject": "csi-cinder-high-speed-luks", "case": "volume versleuteld", "outcome": "werkt", "detail": "type HIGH_SPEED, versleuteld volgens encryption.enabled in API v2"}
```

- De standaardklasse `csi-cinder-high-speed-gen2` is niet versleuteld, en `csi-cinder-high-speed` ook niet.
- `csi-cinder-high-speed-gen2-luks` en `csi-cinder-high-speed-luks` zijn wel versleuteld.
- Onze chart kiest standaard geen klasse, dus een volume krijgt de standaardklasse van het cluster: `deploy/kubernetes/srdp-chart/values.yaml:844`.
  De overlay voor Kafka op OVHcloud noemt `csi-cinder-high-speed` bij naam: `deploy/kubernetes/kafka-profile/overlays/ovhcloud/patch-nodepool.yaml:12`.
  Wie versleutelde volumes wil, moet dus zelf een klasse met `-luks` kiezen.

De eerste run stopte na de eerste klasse.
Het volume daarvan was toen nog niet weg, en onze proef maakt dan geen nieuw volume.
Het verdween ongeveer 13 minuten na de PVC.
In de eerste 45 minuten van dit ene nieuwe cluster was de API van Kubernetes meermaals niet beschikbaar.
Van 53 controles in ongeveer negen minuten mislukten er 19, en de langste onderbreking duurde minstens ongeveer twee minuten.
De oorzaak is niet vastgesteld.
De proef wacht nu langer, en de tweede run ruimde alle vier de volumes op.

## PostgreSQL in Parijs

- In Parijs zet OVHcloud de twee nodes van het plan Production in [twee zones](https://docs.ovhcloud.com/en/guides/public-cloud/databases/postgresql-concept-high-availability).
  Dataminded zag in de API maar één zone, en wij zagen er twee, zie [de meting](#zones-van-de-nodes).
- De replicatie is asynchroon, dus een failover kan de laatste transacties kosten.
  Volgens OVHcloud duurt een failover ongeveer een minuut.
- Back-ups van Parijs en van Roubaix gaan standaard ook naar [Gravelines](https://docs.ovhcloud.com/en/guides/public-cloud/databases/backups).
  Alle drie de regio's liggen in Frankrijk.
  Met `backups.regions` kan een klant de kopie in een andere regio kiezen of uitzetten.
- Back-ups blijven 2 dagen staan bij Discovery, 14 dagen bij Production en 30 dagen bij Advanced.
- Het plan Discovery heeft geen SLA.
  De [voorwaarden](https://contract.eu.ovhapis.com/1.0/pdf/Conditions_particulieres_OVH_Stack-IE.pdf) geven Production 99,9% in één zone en 99,95% in meer zones.

Over versleuteling spreken de bronnen elkaar tegen.
De [beveiligingspagina](https://docs.ovhcloud.com/en/guides/public-cloud/databases/concepts-security-overview) noemt LUKS voor de volumes en AES-256 voor de back-ups.
De voorwaarden zeggen dat OVHcloud de inhoud van een database "not specifically encrypted" bewaart, en noemen verderop een sleutel die bij het verwijderen vervalt.
ENC-03 is daarom een gat, tot OVHcloud de versleuteling schriftelijk bevestigt.

### Zones van de nodes

Versie 2 van de API noemt per node de zone, in het veld `currentState.nodes[].location.availabilityZone`.

```text
RESULT {"part": "paris", "subject": "postgresql", "case": "database-zones", "outcome": "werkt", "detail": "2 nodes, zones: eu-west-par-c, eu-west-par-a"}
```

Dit is één meting aan één database.
Een failover is niet getest.

OpenTofu kan de zones controleren en niet afdwingen.
In provider 2.27.0 hebben `ovh_cloud_project_database` en `ovh_cloud_managed_database` alleen een regio als invoer.
Alleen `ovh_cloud_managed_database` geeft de zone per node terug, als uitvoer.
Onze module gebruikt `ovh_cloud_project_database`, dus daar vraagt de controle een aparte aanroep van de API.

## Soevereiniteit

### Aiven

De contracten hieronder zijn de Engelse versies voor Ierland.
Welke versie voor een Nederlandse instelling geldt, is niet uitgezocht.

Aiven beheert de databases voor OVHcloud, en is daarmee subverwerker.
Volgens bijlage 4 van de [voorwaarden voor Public Cloud](https://contract.eu.ovhapis.com/1.0/pdf/Conditions_particulieres_OVH_Stack-IE.pdf) van 18 november 2026 kunnen Aiven Oy, Aiven Deutschland, Aiven Canada en Aiven UK data verwerken.
Dat gebeurt na uitdrukkelijke toestemming van de klant.
De verwerking loopt op afstand vanuit de EU, Canada, Israël, Argentinië, Nieuw-Zeeland en Japan.
Dezelfde bijlage waarschuwt dat Aiven bij het vRack van de database kan.

De [pagina over HDS](https://docs.ovhcloud.com/en/guides/account-and-service-management/account-information/hds-garanties) van februari 2025 noemt alleen Canada en het Verenigd Koninkrijk.
Zij zegt ook dat de toegang via een bastion van OVHcloud loopt.
De voorwaarden zijn nieuwer, dus die lijst van landen telt.

### Toegang vanuit Canada

De [lijst van subverwerkers](https://contract.eu.ovhapis.com/1.0/pdf/OVH_Sub_processors-IE.pdf) van 16 oktober 2025 noemt de Canadese en de Britse dochter voor alle diensten, waar die ook draaien.
Alleen SecNumCloud en Trusted Cloud zijn uitgezonderd.
Artikel 6.2 van de [verwerkersovereenkomst](https://contract.eu.ovhapis.com/1.0/pdf/OVH_Data_Protection_Agreement-IE.pdf) staat verwerking op afstand toe voor beveiliging en onderhoud.
De HDS-pagina zegt voor Kubernetes, objectopslag en logs dat er geen toegang van buiten de EER is.
Die pagina gaat over het gecertificeerde aanbod, dus of dat ook voor ons account geldt, is niet gevonden.

Dezelfde overeenkomst regelt verzoeken van overheden.
Volgens artikel 4.2 spant OVHcloud zich in om een verzoek vooraf aan de klant te melden, als de wet dat toestaat.
Volgens artikel 4.3 maakt het bezwaar tegen een verzoek van buiten Europa, met uitzonderingen.
[ADR 0021](../adr/0021-ovhcloud-production-deployment.md) noemt zo'n meldplicht als iets wat de score zou verhogen, en vond er toen geen bron voor.

### Certificaten

OVHcloud spreekt zichzelf tegen over de scope van ISO 27001.

- De [pagina over naleving](https://www.ovhcloud.com/en/compliance/iso-27001-27017-27018/) noemt Databases en OKMS niet, en dat is de bron van Dataminded.
- De [tabel per dienst](https://docs.ovhcloud.com/en/guides/account-and-service-management/account-information/security-certifications) van 2 juni 2026 geeft voor beide "yes" bij ISO 27001, 27017, 27018 en 27701.
- De [productpagina van OKMS](https://www.ovhcloud.com/en/identity-security-operations/key-management-service/) noemt ISO 27001 ook.

Het certificaat zelf en de verklaring van toepasselijkheid zijn niet gelezen, want die geeft OVHcloud op aanvraag.

### Plaats van logs en metadata

Voor de plaats van accountdata, metadata en systeemlogs is geen bron gevonden.
De voorwaarden zeggen wel dat OVHcloud de systeemlogs van Databases 12 maanden bewaart.

## Composable Data Stack

[Composable Data Stack v0.16.0](https://codeberg.org/composable-data-stack/composable-data-stack/releases/tag/v0.16.0) bouwt een dataplatform uit modules met contracten, onder Apache-2.0.
De vraag was of zo'n contract kan bewaken dat Compose en Kubernetes gelijk blijven.

Dat kan alleen voor een stack die er zelf uit komt.
Eén profiel levert met `cds render` de Compose-bestanden of een Helm chart, en daardoor zijn die twee gelijk.
`cds validate` controleert het profiel per doel.
Het hulpmiddel vergelijkt geen bestaande Compose-bestanden met een bestaande chart.

Voor ons weegt het volgende tegen:

- Wij moeten dan elke dienst als module herschrijven, en onze Compose-bestanden en chart vervallen.
- Er is een module voor Dagster, en Zitadel en DuckLake komen in de repository niet voor.
- De [documentatie](https://codeberg.org/composable-data-stack/composable-data-stack/src/tag/v0.16.0/docs/kubernetes.md) richt de Helm chart op lokale clusters en ontwikkelclusters.
- Ook daar gaan verschillen mee, zoals de poorten van de host en `pids_limit`.

**Advies: niet overnemen.**
Een eigen test die de lijst van diensten en images in Compose en de chart vergelijkt, geeft hetzelfde signaal zonder nieuw hulpmiddel.
Dat is een idee uit dit onderzoek en nog niet gebouwd.

## Bewaartermijn van logs

BIO2 geeft geen vast aantal maanden voor logbestanden.
Maatregel 8.15.04 vraagt een termijn op basis van risico, met een aanvaller die lang binnen is als scenario.
Maatregel 8.18.02 vraagt een halfjaar voor het gebruik van systeemhulpmiddelen.
Maatregel 5.28.01 vraagt minimaal drie jaar voor alles rond een incident.
De bron is [Staatscourant 2026, 7416](https://zoek.officielebekendmakingen.nl/stcrt-2026-7416.pdf).

Dit is ons voorstel:

| Soort log | Termijn | Reden |
|---|---|---|
| Audit: S3-toegang, Kubernetes, PostgreSQL, OKMS, login en API-toegang | 12 maanden, beschermd tegen wissen | Ruim boven het halfjaar, en lang genoeg voor een inbraak die laat opvalt |
| Applicatielogs en netwerkstromen | 30 dagen | Genoeg voor een storing. Nu is het 7 dagen |
| Kopie van de relevante logs bij een (vermoedelijk) incident | 3 jaar, op een aparte plek | BIO2 5.28.01 |

- Logs Data Platform kan 12 maanden bewaren en exporteren, maar een beheerder kan de hele stream wissen.
  Een kopie buiten Logs Data Platform is daarom nodig.
- Voor de bescherming tegen wissen is een vergrendelde bucket een richting.
  Die vraagt eerst [een eigen test in de gekozen opzet](#object-lock-op-logs).
- Een levenscyclusregel wist het gewone auditlog na 12 maanden, omdat het persoonsgegevens kan bevatten.
  Object lock vraagt versiebeheer, dus de regel moet ook oude versies en verwijdermarkeringen wissen.
  Dit is niet getest.
- Bij een (vermoedelijk) incident kopieert een beheerder de relevante logs vóór die tijd naar een aparte plek.
  Alleen die kopie blijft 3 jaar, en de levenscyclusregel raakt haar niet.
- Een incident dat pas na 12 maanden opvalt, heeft geen auditlog meer.
  Dat is een restrisico.
- De instelling stelt de termijn uiteindelijk zelf vast.
  Of BIO2 voor een hogeschool geldt, is niet uitgezocht.

## Verschillen met onze metingen

De tabel noemt ook verschillen met onze eigen documenten en met die van OVHcloud.
Voor ENC-01 en ENC-02 gaven onze metingen dezelfde uitkomst als die van Dataminded.

| Check | Dataminded | Wat wij vonden | Stand |
|---|---|---|---|
| ENC-05 | S3 met een OKMS-sleutel geeft `NotImplemented` | [ADR 0021](../adr/0021-ovhcloud-production-deployment.md) noemt klantsleutels voor objectopslag. OVHcloud schrijft dat [SSE-C werkt en SSE-KMS niet](https://docs.ovhcloud.com/en/guides/storage-and-backup/object-storage/s3-s3-compliancy) | Onbeslist, want de enige meting is die van Dataminded. Een eigen proef vraagt een OKMS-domein, en dat is niet gemaakt. Op papier spreken de bronnen elkaar niet tegen. Een klant stuurt bij [SSE-C](https://docs.ovhcloud.com/en/guides/storage-and-backup/object-storage/s3-encrypt-your-objects-with-sse-c) zijn sleutel met elke aanvraag mee, zonder OKMS |
| IAM-06 | Het access log bleef 7 minuten leeg en telt als "faalt" | OVHcloud noemt [ongeveer een uur](https://docs.ovhcloud.com/en/guides/storage-and-backup/object-storage/s3-server-access-logging) tot de eerste logs. In [onze meting](#access-log-van-de-objectopslag) kwam het eerste logobject na ongeveer 18 minuten, en stonden alle 80 van de 80 aanvragen in het log | Opgelost. Het access log werkt, en 7 minuten wachten was in onze meting te kort |
| IAM-02 | S3 Sentinel is de omweg voor tijdelijke sleutels | In [onze test](#afvaltests) liet S3 Sentinel list, copy en batch-delete op een andere laag door. Versity en Multistore weigerden die | Nieuw. De omweg bestaat, en wij kiezen er een andere proxy voor |
| IAM-05 | Een policy op bron-IP weigert een ander adres | [Onze meting](#s3-toegang) bevestigt dat voor een gewone gebruiker. De eigenaar van de bucket kwam er nog in | Aanvulling. Een expliciete `Deny` is niet getest |
| NET-03 | Hubble is een omweg die de klant zelf draait | In [ons cluster in Parijs](#netwerkverkeer) stond Hubble al aan. Alleen de export en de opslag vragen eigen werk | Opgelost voor een nieuw cluster met Cilium 1.18.17. De export is niet getest |
| DAT-05 | De API toonde één zone voor twee nodes, terwijl de documentatie er twee belooft | [Onze meting](#zones-van-de-nodes) toonde twee zones, via versie 2 van de API | Onbeslist. Het zijn twee metingen aan twee databases, en welke versie van de API Dataminded las, is niet bekend. Controleer de zones dus per database |
| CMP-11 voor MKS | Algemeen beschikbaar, met 99,99% SLA volgens de documentatie | De API van Kubernetes was op [ons nieuwe cluster](#volumes-in-kubernetes) in de eerste 45 minuten meermaals niet beschikbaar | Eén cluster, en de oorzaak is niet vastgesteld. Dit zegt niets over de SLA op langere termijn |
| SOV-02 | Databases en OKMS staan in geen enkele scope | Een andere pagina van OVHcloud noemt beide wel | Op papier opgelost. Het certificaat zelf is niet gelezen |
| NET-01 | Een bucket weigert geen verkeer op netwerk | Volgens OVHcloud kan een [privé-endpoint](https://docs.ovhcloud.com/en/guides/storage-and-backup/object-storage/s3-private-endpoint) in bèta dat, met `aws:SourceVpce` | Nieuw en niet getest |
| SOV-05 | De familie Klaba heeft ongeveer 81% van de aandelen en stemmen | ADR 0021 noemt 74,54% van de stemmen, uit een andere bron | Beide geven een meerderheid. Het verschil is niet uitgezocht |

## Advies per gat

"Nu" is een kleine stap die uit een gemaakte keuze volgt en niet op echte data wacht.
"Later" betekent vóór echte data of vóór productie, zoals [de roadmap](roadmap.md) die momenten indeelt.

### Nu

- SEC-01 en CMP-05 voor VM's: versleutel de state en de planbestanden, zoals [#640](https://github.com/ceferonl/polder/issues/640) beschrijft.
  Daar valt ook de kopie van `user_data` in de state onder, met de sleutel van de mesh-router.
  De `user_data` die OVHcloud bij de VM bewaart, valt erbuiten.
- IAM-05: laat de S3-sleutels per dienst alleen toe vanaf het adres van de gateway, zoals [#665](https://github.com/ceferonl/polder/issues/665) beschrijft.
  Dat issue begint met de twee metingen die [de keuze](#keuze) noemt.
- OPS-04: maak het budgetalert per project met OpenTofu, zoals [#667](https://github.com/ceferonl/polder/issues/667) beschrijft.
  Dat volgt uit [ADR 0021](../adr/0021-ovhcloud-production-deployment.md), en provider 2.27.0 heeft er de resource `ovh_cloud_project_alerting` voor.

### Later

- IAM-06 en OBS-05: zet de auditlogs van Kubernetes, PostgreSQL, OKMS en het account aan, en het access log van de bucket.
- OBS-02, OBS-07 en OBS-08: bewaar logs volgens [de termijnen](#bewaartermijn-van-logs), met een kopie buiten het cluster.
  Een vergrendelde bucket is een richting die eerst [een eigen test](#object-lock-op-logs) vraagt.
- OBS-06: geef Alertmanager een ontvanger.
- NET-03: gebruik [Hubble](#netwerkverkeer) voor netwerkstromen, en regel de export en de opslag.
- NET-01: kijk opnieuw naar het privé-endpoint als het uit bèta is.
- NET-02: kies een verbinding met het netwerk van de instelling zodra een bron daar staat.
- IAM-02: voer Versity met Lakekeeper in zodra het lake op Iceberg staat en een sleutel per dienst te ruim is, zoals [de keuze](#keuze) beschrijft.
- IAM-07: koppel het account van OVHcloud aan Entra ID voordat meer mensen beheerder worden.
- SEC-02 en SEC-03: geef secrets een verloopdatum en beperk de lezer tot de secrets die hij nodig heeft.
- ENC-01 en ENC-02: zet versleuteling van de bucket en een StorageClass met LUKS in de code.
- ENC-03: vraag OVHcloud om een schriftelijke bevestiging dat de volumes en de back-ups van Databases versleuteld zijn.
- OPS-03 en OPS-05: spreek een norm voor beschikbaarheid af en kies een supportniveau dat daarbij past.
- SOV-02 en SOV-06: vraag OVHcloud om het certificaat met zijn scope, en om de plaats van logs en metadata.
- SOV-04: oefen een herstel met managed PostgreSQL en een herstel op Kubernetes van een andere aanbieder, en vraag naar de voorwaarden bij een overstap.
- DAT-01 en DAT-05: kies voor productie een regio met drie zones en het plan Production.
- DAT-03, DAT-04 en DAT-09: oefen een herstel van managed PostgreSQL, ook naar een tijdstip en vanuit de tweede regio, en leg de regio's van de back-up vast.
- DAT-06 en DAT-07: geef de bucket van het lake versiebeheer en een kopie in een andere regio.
  Zet op elke bucket ook een levenscyclusregel die [onvoltooide uploads](lake-op-objectopslag.md#afgebroken-uploads) afbreekt.
- CMP-12 voor MKS: vraag een hoger quotum en test een upgrade van Kubernetes.
- CMP-09 en CMP-10 voor VM's: neem de beheer-VM's en de verbinding via de mesh mee in de monitoring.
- CMP-02 voor VM's: geef Atlantis een adres dat een nieuwe VM overleeft.
- CMP-17 en CMP-19 voor VM's: leg een vast ritme voor updates vast, en vervang Headscale door een beheerde dienst of een opzet met hoge beschikbaarheid.
- CMP-20 voor VM's: start de beheer-VM's van een volume met LUKS.

### Accepteren

- IAM-03, IAM-04, CMP-06 voor MKS en CMP-06 voor VM's: OVHcloud heeft geen OIDC voor workloads, dus een vast token of een vaste sleutel blijft nodig.
- IAM-08: de planbewaking vangt de zwaarste fouten af.
- ENC-05 en ENC-07: OVHcloud biedt geen eigen sleutels voor database en objectopslag via OKMS, en geen data die voor OVHcloud onleesbaar is.
- SOV-01 en SOV-03: voor synthetische data is dit goed genoeg. Echte data vraagt een nieuw besluit van de instelling.
- ORC-02: de keten heeft geen event uit de bucket nodig.
- DAT-11: goedkopere opslagklassen leveren bij deze hoeveelheid data weinig op.
- CMP-07 voor MKS: alleen `dhi.io` vraagt een pull-secret, en onze eigen images zijn openbaar.
- CMP-10 voor MKS: niets meet dit nu. Met synthetische data is een meting nog niet nodig.
- CMP-20 voor MKS: OVHcloud beheert de schijf van de node. Bewaar er daarom geen data op die moet blijven.

## Niet getest

- Een S3-policy met een expliciete `Deny` op het bronadres, en toegang vanaf een echt ander adres.
- Versleuteling van een bucket met een eigen sleutel uit OKMS.
- De metingen aan S3 in een andere regio dan `RBX`.
- Versity en Multistore met meer dan één gebruiker tegelijk, en in een opzet met hoge beschikbaarheid.
- De snelheid van een S3-proxy binnen het netwerk van OVHcloud.
- `forged-signature`, `audit` en `expiry` bij S3 Sentinel, omdat `layers` daar faalde.
  Over de handtekening zegt de README zelf dat de proxy die niet controleert.
- Lakekeeper met S3 Sentinel, omdat S3 Sentinel afviel op `layers`.
- De sleutel van Lakekeeper op een tweede Iceberg-tabel in hetzelfde warehouse.
- Het bronadres dat S3 ziet vanuit een cluster in dezelfde regio als de bucket.
- DuckLake met een voorwaarde op het bronadres, en een S3-proxy met een vaste sleutel die zo'n voorwaarde heeft.
- Hubble met geweigerde stromen, met export en met een eigen `CiliumNodeConfig`.
- Het uitgaande adres en een NetworkPolicy in Parijs met meer dan één node of in een andere zone.
- Het gedrag van External Secrets bij een verlopen secret is niet getest, want er is geen OKMS-domein gemaakt.
- Logs Data Platform is alleen uit documentatie, contract en prijslijst bekend.
- Het privé-endpoint voor objectopslag is niet getest.
- Composable Data Stack en fakes3pp zijn gelezen en niet uitgevoerd.
- De certificaten van OVHcloud zijn niet gelezen.
- Een failover van PostgreSQL en een testticket bij support vallen buiten deze spike.
