# Verdediging tegen aanvallen met AI-agents (AOF)

Een Agentic Offensive Framework (AOF) is software waarmee AI-agents zelfstandig een hele aanval uitvoeren, van verkenning tot misbruik.
Deze notitie legt de [briefing van de Cloud Security Alliance (CSA)](https://cloudsecurityalliance.org/artifacts/aof) en vergelijkbare adviezen naast ons platform, voor [#670](https://github.com/ceferonl/polder/issues/670).

## Kort antwoord

De adviezen vragen vooral bekende beveiliging die sneller werkt.
Volgens [CISA](https://www.cisa.gov/news-events/alerts/2026/11/30/defending-against-malicious-use-agentic-offensive-frameworks) gebruikt een AOF dezelfde technieken en kwetsbaarheden als andere aanvallers, met meer snelheid en op grotere schaal.
Ons platform is het sterkst in de login en in aparte sleutels per dienst.
Het is zwak in alles wat snel moet gaan, zoals een kwetsbaarheid vinden, een aanval zien en ingrijpen.

Van de 20 maatregelen van de CSA is er geen helemaal gedekt.
Er zijn 16 een gat, 3 horen bij de instelling en 1 is niet van toepassing.
Bij de meeste gaten ligt een deel er al, want een maatregel telt pas als gedekt wanneer hij op Compose en op Kubernetes bestaat.
Van de 20 extra maatregelen uit andere bronnen zijn er 3 gedekt en 11 een gat, 5 horen bij de instelling en 1 is niet van toepassing.

Dit zijn de belangrijkste gaten:

1. **Niemand krijgt een bericht.** Er zijn geen alertregels voor een aanval, en er is geen ontvanger voor alerts.
2. **Een nieuwe kwetsbaarheid in een image vinden we alleen bij een release.** De geplande scan staat uit, en een termijn voor patches ontbreekt.
3. **Er is geen draaiboek voor een incident.** Alleen het vervangen van een gelekte S3-sleutel is geoefend.
4. **Binnen het lakehouse is weinig afgescheiden.** Niet elke app vraagt een rol, en uitgaand verkeer heeft daar geen grens.
5. **Onze eigen AI-agents hebben geen regel voor tekst van buiten.** De plannen voor de MCP-server hebben die regel wel.
6. **De pentest met AI-agents keek tot nu toe alleen van buiten.** Hij liep nooit tegen OVHcloud dev. De instructies vragen nu ook naar sporen in de logs, en daarmee is nog geen run gedaan.

Het [advies per gat](#advies-per-gat) noemt voor elk gat wat we nu doen, later doen of accepteren.

## Scope en werkwijze

Dit is een vergelijking op papier, op commit `696c4181`.
De limiet op inlogpogingen uit [#725](https://github.com/ceferonl/polder/issues/725) kwam daarna op `main`, en is hier wel verwerkt.
Alle bronnen zijn gelezen op 1 januari 2027.
Voor deze notitie is niets aangevallen, gescand of getest.
Waar "getest" staat, gaat het om een bestaande test in de repository of om een eerder vastgelegde meting.
Een instelling in de repository bewijst niet dat een draaiende omgeving haar heeft.

"Compose" is de stack met Docker Compose, die ook op de demo-host draait.
"Kubernetes" is de Helm chart met de uitrol op OVHcloud.
Van de omgevingen dev, stage en prod heeft [alleen dev live gedraaid](../security.md#least-privilege).

De briefing van de CSA is een concept, en de nummers kunnen in een volgende versie verschuiven.
De praktijklessen erin komen van [anonieme deelnemers aan een overleg](https://cloudsecurityalliance.org/artifacts/aof) en zijn niet gemeten.
De briefing valt onder [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/), en de omschrijvingen hieronder zijn onze eigen samenvatting.

## Initiatieven

De leesdatum van elke rij is 1 januari 2027.
De vetgedrukte korte naam komt terug in de tabellen met maatregelen.

| Uitgever en bron | Soort document | Datum | Licentie | Relevantie voor ons | Gelezen |
|---|---|---|---|---|---|
| **CSA**, [briefing over AOF's](https://cloudsecurityalliance.org/artifacts/aof) | Strategische briefing, **DRAFT v0.83**, met 21 risico's en 20 maatregelen | 24 november 2026 | CC BY-NC 4.0 | Basis van de vergelijking | 2027-01-01, volledig |
| **FRAF**, [Frontier Ready Assessment Framework](https://cloudsecurityalliance.org/artifacts/frontier-ready-assessment-framework) van de CSA | Volwassenheidsmodel 1.0, met 12 categorieën en 5 niveaus | 8 oktober 2026 | Alle rechten voorbehouden | Delen zijn bruikbaar als checklist. Het model meet een organisatie en geen platform | 2027-01-01, de relevante rijen van de openbare editie |
| **CISA**, [alert over AOF's](https://www.cisa.gov/news-events/alerts/2026/11/30/defending-against-malicious-use-agentic-offensive-frameworks) | Alert van de Amerikaanse overheid | 30 november 2026, bijgewerkt op 15 december | Niet vermeld | Maatregelen voor blootstelling, detectie en respons | 2027-01-01 |
| **FBI**, [FLASH over ARTEX](https://www.ic3.gov/CSA/2026/261113.pdf) en [PSA](https://www.ic3.gov/PSA/2026/PSA261205) | Waarschuwing met maatregelen | 13 november en 5 december 2026 | Gewone auteursrechtregels (FLASH) | Gaat verder op API's, geheimen en automatisch testen | 2027-01-01 |
| **UK**, [NCSC-UK over bekende zwakheden](https://www.ncsc.gov.uk/blogs/familiar-weaknesses-exploited-faster-defending-against-agentic-cyber-attacks) en [het vervolg](https://www.ncsc.gov.uk/blogs/major-step-change-in-ais-offensive-cyber-capability-demands-response) | Blogs met advies | 24 november en 1 december 2026 | OGL v3.0 | Het duidelijkst over vergeten diensten, limieten en lokmiddelen | 2027-01-01 |
| **NL**, [CTI-rapport van NCSC-NL](https://www.ncsc.nl/artificial-intelligence-ai/ai-gestuurde-frameworks-voor-offensieve-doeleinden-versnellen) | Dreigingsrapport met handelingsperspectief | 27 november 2026 | CC0 | Nederlands advies over AOF's | 2027-01-01 |
| **NL**, [NCSC-NL over de financiële sector](https://www.ncsc.nl/nieuws/cyberdreiging-voor-nederlandse-financiele-sector) | Nieuwsbericht met maatregelen | 30 december 2026 | CC0 | Geldt volgens het NCSC ook buiten die sector | 2027-01-01 |
| AIVD, MIVD, NCTV en andere, [gezamenlijke verklaring](https://www.ncsc.nl/artificial-intelligence-ai/statement-ai-versnelt-de-dreiging-nu-handelen-is-noodzakelijk) | Verklaring voor bestuurders | 24 september 2026 | CC0 op ncsc.nl | Basismaatregelen, zonder AOF's te noemen | 2027-01-01 |
| **ENISA**, [technisch advies](https://www.enisa.europa.eu/sites/default/files/2026-12/ENISA_Technical_Advisory_Defending_Against_AI_Threats_draft.pdf) | **Concept** 4.1, in openbare consultatie | December 2026 | CC BY 4.0 | Maatregelen met prioriteit en meetpunten | 2027-01-01 |
| **CERT-EU**, [over ARTEX](https://cert.europa.eu/blog/from-penetration-testing-to-cyber-threat-beware-of-artex) en [over deuren sluiten](https://cert.europa.eu/blog/close-the-doors-before-the-break) | Blogs met advies | 5 november en 16 december 2026 | CC BY 4.0 | Concrete termijn voor patches | 2027-01-01 |
| **BSI**, [paper over AOF's](https://www.bsi.bund.de/SharedDocs/Downloads/DE/BSI/KI/Offensive-agentische-KI_261115.pdf?__blob=publicationFile&v=2) en [advies van juni](https://www.bsi.bund.de/SharedDocs/Cybersicherheitswarnungen/DE/2026/2026-262788-1032.pdf?__blob=publicationFile) | Duits overheidsadvies | 26 november en 22 juni 2026 | Niet vermeld | Strengste termijn voor patches, en bewaren van logs | 2027-01-01 |
| **FR**, [nota van het C4](https://cert.cyber.gouv.fr/uploads/CERTFR-2026-CTI-011.pdf) met ANSSI, en [lessen over datalekken](https://cert.cyber.gouv.fr/uploads/CERTFR-2026-CTI-008.pdf) | Dreigingsnota en handreiking | 21 december en 20 oktober 2026 | Etalab 2.0 | Afsluiten van internet, en een getal voor logs | 2027-01-01, de tweede deels |
| **CH**, [NCSC Zwitserland](https://www.bacs.admin.ch/en/26-ki-agenten-1-en) | Nieuwsbericht | 24 november 2026 | Niet vermeld | Termijn van 24 uur voor kritieke patches | 2027-01-01 |
| **IT**, [ACN](https://www.acn.gov.it/portale/w/impiego-di-agenti-di-ia-in-campagne-di-compromissione-automatizzate) | Bulletin | 23 november 2026 | Niet gevonden | Uitgaand verkeer en limieten per functie | 2027-01-01 |
| **CA**, [Canadees Cyber Centre](https://www.cyber.gc.ca/en/news-events/cyber-threat-actors-increasingly-use-automated-ai-enabled-tools-cyber-attacks) en [bulletin](https://www.cyber.gc.ca/en/guidance/cyber-threat-bulletin-agentic-artificial-intelligence-accelerating-cyber-attacks) | Advies en dreigingsbulletin | 21 november en 25 oktober 2026 | Niet-commercieel, met bronvermelding | Controleren of een herstel echt af is | 2027-01-01 |
| SURF, [artikel voor instellingen](https://sec.surf.nl/ai-versnelt-cyberaanvallen-is-jouw-instelling-voorbereid/) | Artikel | 28 oktober 2026 | Niet nagegaan | Gericht op onderwijs, met basismaatregelen en zonder AOF's te noemen | 2027-01-01 |
| OWASP, [Top 10 for Agentic Applications](https://genai.owasp.org/wp-content/uploads/2026/11/OWASP-Top-10-for-Agentic-Applications-2026-12.6-1-1.pdf) | Risicolijst, versie 2026 | December 2025 | CC BY-SA 4.0 | Checklist voor onze eigen agents | 2027-01-01 |
| MITRE, [ATLAS](https://github.com/mitre-atlas/atlas-data) | Kennisbank met technieken, versie 2026.12 | 23 december 2026 | Apache 2.0 | Vaste namen voor bevindingen over agents | 2027-01-01, het databestand |
| CSA, [MAESTRO](https://cloudsecurityalliance.org/blog/2025/02/06/agentic-ai-threat-modeling-framework-maestro) | Methode voor een dreigingsmodel | 6 februari 2025 | Niet vermeld | Hooguit één keer, bij het ontwerp van de MCP-server | 2027-01-01 |
| MCP-project, [specificatie](https://modelcontextprotocol.io/specification/2026-07-28) | Protocol met beveiligingsadvies | 28 juli 2026 | Gaat van MIT naar Apache 2.0, documentatie CC BY 4.0 | Eisen aan de geplande MCP-server | 2027-01-01 |
| OWASP, [gids voor MCP-servers](https://genai.owasp.org/resource/a-practical-guide-for-secure-mcp-server-development/) | Praktische gids 1.0 | 16 februari 2026 | CC BY-SA 4.0 | Minimumeisen aan de geplande MCP-server | 2027-01-01 |

Deze bronnen waren niet of maar deels te lezen:

- Het [Australische advies](https://www.cyber.gov.au/advisory/recent-experiences-of-ai-enabled-offensive-security-tools) weigerde elke aanvraag, en telt daarom niet mee.
- De [uitgebreide editie van het FRAF](https://cloudsecurityalliance.org/artifacts/frontier-ready-assessment-framework) is alleen voor leden, en daarin staat de tekst achter de verwijzingen van de CSA.
- Het Flash-rapport achter het [bericht van NCSC-NL van 30 december](https://www.ncsc.nl/nieuws/cyberdreiging-voor-nederlandse-financiele-sector) was niet te openen.
- De pagina van [Z-CERT](https://z-cert.nl/actueel/nieuws/artex-ai) weigerde de aanvraag.

## De 20 maatregelen van de CSA

Elke maatregel krijgt één oordeel:

- `gedekt`: gebouwd en getest op Compose en op Kubernetes.
- `gat`: de maatregel ontbreekt geheel of voor een deel.
- `voor de instelling`: de organisatie die het platform beheert, moet dit regelen.
- `niet van toepassing`: het platform heeft het onderdeel niet.

Verschillen Compose en Kubernetes, dan telt het slechtste van de twee.
De kolom "Andere bronnen" is onze eigen lezing van de documenten hierboven.
ENISA gebruikt de briefing van de CSA [als bron](https://www.enisa.europa.eu/sites/default/files/2026-12/ENISA_Technical_Advisory_Defending_Against_AI_Threats_draft.pdf), dus ENISA is geen onafhankelijke bevestiging.
De links naar het bewijs staan [onder de tabellen](#bewijs-per-thema).

| # | Maatregel | Andere bronnen | Compose | Kubernetes | Oordeel |
|---|---|---|---|---|---|
| 1 | Laat een AI-agent die alleen mag lezen elke melding als eerste beoordelen | NL, CERT-EU, ENISA | Er zijn geen meldingen | Twee alertregels, alleen over certificaten | `voor de instelling` |
| 2 | Plaats lokmiddelen met een alarm | UK, NL, ENISA | Niet gevonden | Niet gevonden | `gat` |
| 3 | Sluit de ingangen van de belangrijkste toepassingen af | Alle elf | Eén ingang met login, en niet elke app vraagt een rol | Zelfde login, met de beheerroutes op een privé-ingang | `gat` |
| 4 | Zoek en vervang gelekte sleutels, en houd een lijst van machine-accounts bij | FBI, NL, CERT-EU, ENISA | Scan op geheimen en een lijst van geheimen, zonder draaiboek | Zelfde, met een geoefend draaiboek voor één soort sleutel | `gat` |
| 5 | Beveilig de eigen AI-agents | FBI, NL, CERT-EU, ENISA | Geldt voor beide, want de agents werken buiten het platform | Zie Compose | `gat` |
| 6 | Draai zelf gecontroleerd een AOF, met een langzame run ernaast | FBI, UK, CERT-EU, ENISA, BSI, CH | Getest met Strix, zonder langzame run | Nooit een doel | `gat` |
| 7 | Bewaak het verbruik van AI-diensten | ENISA | Het platform gebruikt geen AI-dienst | Zelfde | `niet van toepassing` |
| 8 | Keur vooraf goed welke ingrepen zonder overleg mogen | CISA, FBI, NL, CERT-EU, ENISA, CA | Geen lijst gevonden | Geen lijst gevonden | `gat` |
| 9 | Houd een register van goedgekeurde tests bij | Geen gevonden | Verslag per pentest, zonder register vooraf | Geen | `gat` |
| 10 | Bescherm de beveiligingstools zelf, en test ze onder druk | CISA, ENISA | Vaste versies en een rol op Grafana, niet onder druk getest | Zelfde, met netwerkregels op dev. Logs alleen in het cluster | `gat` |
| 11 | Ken elke koppeling van derden, en test of je haar kunt intrekken | FBI, CERT-EU, ENISA, BSI, CA | Geen overzicht of test gevonden | Geen overzicht of test gevonden | `gat` |
| 12 | Zet detectie op elke host (EDR), en beperk koppelingen met SaaS | FBI, CERT-EU, BSI, CA | Geen EDR in de opzet | Geen EDR in de opzet | `voor de instelling` |
| 13 | Ruim een inbraak volledig op: bewijs, intrekken, herbouwen, hertesten | CISA, FBI, CERT-EU, ENISA, CA | Hertest van bevindingen, geen stappen voor bewijs | Herbouw getest, geen stappen voor bewijs | `gat` |
| 14 | Regel vooraf toegang tot AI-modellen voor een onderzoek, met een reserve | Geen gevonden | Hoort bij het team dat incidenten afhandelt | Zelfde | `voor de instelling` |
| 15 | Zet grenzen om kritieke toepassingen, en weiger uitgaand verkeer standaard | CISA, ENISA, BSI, IT, CA | Aparte netwerken, zonder grens voor uitgaand verkeer | Grens getest in de integratielaag, niet in `srdp` | `gat` |
| 16 | Werk toe naar patchen zonder handwerk, met een beveiligingscontrole door AI op nieuwe code | Alle behalve FBI, vooral over snelheid | Scan bij een release, geen geplande scan | Zelfde, en Flux haalt een vastgelegde versie op | `gat` |
| 17 | Bewaar logs lang genoeg om maanden terug te kijken | UK, BSI, FR, CA | 7 dagen | 7 dagen op dev | `gat` |
| 18 | Bereid herstel voor na vernieling | UK, NL, ENISA, BSI, IT, CA | Geen back-up | Twee keer getest met PostgreSQL in het cluster, niet met de beheerde database | `gat` |
| 19 | Begrens de schade van automatische acties | ENISA | Afgeschermde containers, geen beleid dat dit afdwingt | Planbewaking getest, geen toelatingsbeleid | `gat` |
| 20 | Herken en blokkeer misbruik terwijl het gebeurt | CERT-EU, BSI, FR | Niet gevonden | Niet gevonden | `gat` |

## Maatregelen van CISA en NCSC-UK die de CSA niet noemt

De CSA noemt deze maatregelen niet als een van haar 20, en raakt sommige wel in de tekst.
De laatste drie rijen komen uit de Nederlandse en de andere adviezen.

| # | Maatregel | Bronnen | Compose | Kubernetes | Oordeel |
|---|---|---|---|---|---|
| E1 | Dwing een tweede factor af (MFA) die bestand is tegen phishing | CISA, UK, CERT-EU, ENISA, CA. De andere, behalve FBI, vragen MFA zonder die eis | Niet afgedwongen in de configuratie | Zelfde | `gat` |
| E2 | Geef elk account en elke dienst alleen de nodige rechten | CISA, UK, FBI, NL, BSI en andere | Schrijven en lezen gescheiden en getest, niet elke app vraagt een rol | Zelfde, met een S3-sleutel per dienst op dev | `gat` |
| E3 | Bewaar logs op een aparte, beschermde plek | CISA, NL, BSI | In de stack zelf | In het cluster zelf | `gat` |
| E4 | Waarschuw bij pieken in verkeer en bij uitgezette beveiliging | CISA, UK, NL, FR, IT, CA | Geen regels | Geen regels hiervoor | `gat` |
| E5 | Let op afwijkend uitgaand verkeer | CISA, IT, CA | Niet zichtbaar | Alleen in een tijdelijke buffer, gemeten op een proefcluster | `gat` |
| E6 | Schrijf en oefen een incidentplan, ook voor het veiligstellen van bewijs | CISA, UK, NL, BSI, CA | Niet gevonden | Alleen voor een S3-sleutel | `gat` |
| E7 | Wijs aan wie mag ingrijpen, ook buiten kantoortijd | CISA, NL, CERT-EU, CA | Hoort bij de beheerder | Zelfde | `voor de instelling` |
| E8 | Patch op volgorde van risico, binnen een vaste termijn | CISA, UK, CERT-EU, ENISA, BSI, CH | Geen termijn gevonden | Geen termijn gevonden | `gat` |
| E9 | Weet wat op internet staat, en wie ervoor zorgt | UK, FBI, NL, ENISA, BSI | Tabel met apps en rollen, geen lijst per omgeving | Zelfde | `voor de instelling` |
| E10 | Geef alleen ingelogde gebruikers toegang tot een dienst | UK, FBI | Gebouwd en getest | Gebouwd en getest | `gedekt` |
| E11 | Laat foutmeldingen weinig vertellen | UK, FBI, CERT-EU, CA | Onderdeel van de pentest, geen eigen regel of test gevonden | Geen eigen regel of test gevonden | `gat` |
| E12 | Zet een controle tegen bots op registratie en andere doelwitten | UK, NL | Geen open registratie | Zelfde | `niet van toepassing` |
| E13 | Beperk verzoeken per account, token of sessie | UK, FBI, NL, FR, IT | Limiet per abonnement op de gateway, en per adres bij het inloggen | Zelfde, en de limiet bij het inloggen is op dev gemeten | `gat` |
| E14 | Beheers wie een account kan maken | UK, NL | Zelfregistratie uit, getest | Zelfde | `gedekt` |
| E15 | Houd geheimen tegen voordat ze in de repository komen | UK | Controle voor de commit en in CI | Zelfde repository | `gedekt` |
| E16 | Haal verouderde systemen van internet | UK, BSI | Gaat over de andere systemen van de instelling | Zelfde | `voor de instelling` |
| E17 | Herzie oude risicoanalyses, en volg een basisnorm | UK | Hoort bij de organisatie, zie [#664](https://github.com/ceferonl/polder/issues/664) | Zelfde | `voor de instelling` |
| E18 | Publiceer API-beschrijvingen en netwerkinformatie alleen als dat nodig is | NL | Openbaar in de repository | Zelfde | `gat` |
| E19 | Zorg dat je een systeem snel van internet kunt halen | CERT-EU, BSI, FR, IT, CA | Geen stappen gevonden | Geen stappen gevonden | `gat` |
| E20 | Deel meldingen en kenmerken van aanvallen | NL, CERT-EU | Hoort bij de organisatie | Zelfde | `voor de instelling` |

## Bewijs per thema

### Ingangen en login

- Traefik is de openbare ingang van de apps, en die staan [achter de login](../security.md#who-can-sign-in) (3, E10).
  De OEAPI en de gateway controleren zelf een token.
- Een test controleert in de chart [welke paden de login overslaan](../../tests/deploy/test_chart.py), en voor Compose bestaan [tests op de routes](../../tests/deploy/test_compose_access.py) (E10).
- De [rollentabel](../architecture/access.md#rollen) noemt ook de apps die alleen de login vragen, en [#677](https://github.com/ceferonl/polder/issues/677) geeft elke app een rol (3, E2).
- Op OVHcloud staan de beheerroutes [alleen op de private Traefik](../architecture/deploy.md#invarianten), wat een test bewaakt (3).
- De API van Kubernetes accepteert daar alleen [adressen op een lijst](../../deploy/opentofu/ovhcloud/lakehouse/modules/cluster/main.tf) (3).
- Op een nieuwe installatie staat zelfregistratie [uit op beide doelen](../architecture/access.md#invarianten), met een test (E14).
  Met een koppeling aan Entra kan [elk account van die tenant](../security.md#who-can-sign-in) een gebruiker worden.
- MFA staat alleen als uitgangspunt in een [voorgestelde ADR](../adr/0014-ingress-and-login.md) (E1).
- De gateway staat [60 aanroepen per minuut per abonnement](../../scripts/gravitee_setup.py) toe, met een [test op het plan](../../tests/deploy/test_gravitee_setup.py) (E13).
  Op dev gelden op de gateway ook limieten per adres, en die zijn [live gemeten](integratielaag-op-dev.md#limieten).
- Traefik beperkt [de inlogpogingen per adres](../security.md#limit-on-login-attempts), op Compose en in de chart (3, E13).
  Die limiet is gemeten op de demo-host, en op 2 januari 2027 op dev met twee clients met een ander adres ([#725](https://github.com/ceferonl/polder/issues/725)).

### Sleutels en koppelingen

- [`deploy/secrets.toml`](../../deploy/secrets.toml) noemt de geheimen van het platform, zonder eigenaar of verloopdatum (4).
- De lijst dekt niet elke koppeling, zoals de toegang van beheerders tot de cloud (11).
- De controle op geheimen draait [voor elke commit](../../.pre-commit-config.yaml) en [in CI](../../.github/workflows/ci.yml) (4, E15).
- Tests bewaken dat apps op beide doelen [geen schrijfsleutel krijgen](../architecture/access.md#invarianten) (E2).
- Het [draaiboek voor een gelekte S3-sleutel](../12-leaked-s3-key.md#status) is één keer live geoefend, op dev en voor één dienst (4, E6).
- Voor het client secret van Entra bestaan [stappen om het te vervangen](zitadel-entra.md#het-client-secret-vervangen), en voor andere gelekte geheimen is geen draaiboek gevonden (4, 11).

### Netwerk en containers

- Elke namespace van de integratielaag [weigert standaard uitgaand verkeer](../architecture/deploy.md#invarianten), op twee beheernamespaces na, en een test bewaakt dat (15).
  De uitzondering voor de namespace `integration` [is nog breed](../../deploy/gitops/clusters/ovhcloud/integration-dev/network/networkpolicies.yaml).
- In de namespace `srdp` [ontbreken regels tussen de diensten](../security.md#security-by-deployment-target), en voor uitgaand verkeer is geen regel gevonden (15).
- Compose [kan geen netwerkbeleid of toelatingsbeleid afdwingen](../architecture/deploy.md#afgewezen-aanpakken) (15, 19).
- De meeste containers draaien [met een alleen-lezen bestandssysteem en zonder extra rechten](../security.md#least-privilege) (19).
- De [planbewaking](../architecture/deploy.md#invarianten) stopt een wijziging die opslag, cluster, netwerk of database verwijdert, wat is getest (19).

### Patches

- Een release [scant elk eigen image](../../.github/workflows/platform-release.yml) en stopt op een kritieke kwetsbaarheid met een fix (16).
- De dagelijkse scan en Renovate [staan uit](../../DEMO-CHANGES.md), omdat hun workflows naar het register van SRDP publiceren (16).
  [Security](../security.md#code-and-image-scanning) noemt per controle of hij hier draait.
- GitHub [meldt kwetsbare Python-pakketten](../security.md#code-and-image-scanning), en dat geldt niet voor basisimages of images van derden (16).
- Een pull request controleert alleen [de dependencies van de wijziging](../../.github/workflows/lighthouse-vuln-scan.yml), zonder vast schema (16).
- Een termijn of een spoedroute is niet gevonden in `docs/` en [`SECURITY.md`](../../SECURITY.md) (E8).
- Geen workflow laat AI een wijziging op beveiliging nakijken, en Strix heeft de code [één keer gescand](../security.md#penetration-test) (16).
- Flux installeert de chart alleen [met een geldige handtekening](../../deploy/gitops/lakehouse/base/helmchart.yaml), en kijkt elk halfuur naar een nieuwe versie (16).

### Logs en alerts

- Loki en Prometheus bewaren [7 dagen](../architecture/deploy.md#startpagina-en-monitoring), op Compose en op dev (17).
- Dev heeft [twee alertregels](../06-deployment.md#alerts) over certificaten, en niemand krijgt een bericht (1, E4).
- Compose [levert geen alertregels mee](../../config/prometheus/prometheus.yml) (1, E4).
- Op dev bereiken alleen vaste diensten [Prometheus en Loki](../06-deployment.md#pad-c-monitoring-on-dev), wat is gemeten (10).
- Een kopie van de logs buiten het cluster en bescherming tegen wissen zijn [bekende gaten](eu-cloud-checks.md#later), en [#727](https://github.com/ceferonl/polder/issues/727) werkt object lock op logs uit (10, E3).
- Hubble toont netwerkstromen, en [zonder export](eu-cloud-checks.md#netwerkverkeer) blijven die alleen in een buffer (E5).

### Herstel

- Het platform was na verlies van het hele cluster [twee keer binnen 19 minuten weer bruikbaar](hersteltest.md#uitkomst) (13, 18).
- Die test gebruikte PostgreSQL in het cluster, en een omgeving met de beheerde database is [niet getest](hersteltest.md#niet-getest) (18).
- De Compose-stack heeft [geen back-up](../architecture/deploy.md#bekende-valkuilen) (18).

### Eerdere pentests

- [Security](../security.md#penetration-test) beschrijft één scan van de code en drie afgeronde runs op de demo-host (6, 9).
- De [instructies](../../deploy/pentest/strix-instructions.md) vragen ook naar geheimen en interne details in antwoorden en fouten (E11).
- Een run [test eerdere bevindingen opnieuw](../security.md#penetration-test) (13).

## 1. Overlap tussen de bronnen

De elf uitgevers met maatregelen tegen AOF's zijn het eens over de basis.
Alle elf willen minder ingangen op internet.
Tien van de elf noemen snel patchen, en ook tien noemen een tweede factor bij het inloggen.
Ook minste rechten en centrale logs komen bij bijna elke bron terug.

Twee maatregelen vonden wij alleen bij de CSA.
Dat zijn het register van goedgekeurde tests (9) en vooraf geregelde toegang tot AI-modellen (14).
Ook de langzame run naast een gewone test (6) staat in onze lezing alleen daar.
De CSA noemt op haar beurt MFA, limieten op verzoeken en korte foutmeldingen niet als maatregel.

Op één punt spreken de bronnen elkaar tegen.
[NCSC-UK](https://www.ncsc.gov.uk/blogs/familiar-weaknesses-exploited-faster-defending-against-agentic-cyber-attacks) vindt blokkeren per IP-adres vaak niet effectief, omdat agents van adres wisselen.
[NCSC-NL](https://www.ncsc.nl/nieuws/cyberdreiging-voor-nederlandse-financiele-sector) adviseert een limiet per adres, per apparaat en per account samen.
Beide willen een limiet per account.

## 2. Dekking op Compose en Kubernetes

- **Openbare ingangen.** De login voor elke app is gebouwd en getest.
  Een limiet op inlogpogingen is er ook, en die is op dev gemeten in [#725](https://github.com/ceferonl/polder/issues/725).
  Open blijft een rol per app ([#677](https://github.com/ceferonl/polder/issues/677)).
- **Sleutels en serviceaccounts.** Lezen en schrijven zijn gescheiden, en op dev heeft elke dienst [een eigen S3-sleutel](../architecture/access.md#aparte-sleutels-voor-schrijven-en-lezen).
  Een verloopdatum ontbreekt, en alleen voor de S3-sleutel is het vervangen geoefend.
  Issue [#665](https://github.com/ceferonl/polder/issues/665) bindt die sleutels aan het adres van de omgeving.
- **Uitgaand verkeer.** De integratielaag heeft een geteste grens, en het lakehouse en Compose hebben er geen.
  Filteren van uitgaand verkeer is ook een [voorwaarde voor echte data](../adr/0021-ovhcloud-production-deployment.md).
- **Tempo van patches.** Repareren ging snel, en vinden is het zwakke punt.
  Op 1 januari 2027 stopte een release op een kritieke kwetsbaarheid, en [de fix](https://github.com/ceferonl/polder/pull/721) stond binnen een kwartier op `main`.
  De scan vond die kwetsbaarheid alleen omdat er een release liep.
- **Logs.** Zeven dagen is te kort voor een aanval die laat opvalt.
  Van de gelezen bronnen noemt alleen [CERT-FR](https://cert.cyber.gouv.fr/uploads/CERTFR-2026-CTI-008.pdf) een getal, en dat is minstens zes maanden.
  Ons eigen [voorstel](eu-cloud-checks.md#bewaartermijn-van-logs) is 12 maanden voor auditlogs.
- **Herstel.** Het herstel op Kubernetes is twee keer bewezen, met een andere database dan de opzet voor productie gebruikt.

De bronnen geven verschillende termijnen voor een kritieke patch op een systeem aan internet:

| Bron | Termijn |
|---|---|
| [BSI](https://www.bsi.bund.de/SharedDocs/Cybersicherheitswarnungen/DE/2026/2026-262788-1032.pdf?__blob=publicationFile) | Binnen enkele uren |
| [NCSC-UK](https://www.ncsc.gov.uk/blogs/major-step-change-in-ais-offensive-cyber-capability-demands-response) | Uren in plaats van dagen |
| [CERT-EU](https://cert.europa.eu/blog/close-the-doors-before-the-break) en [NCSC Zwitserland](https://www.bacs.admin.ch/en/26-ki-agenten-1-en) | Eén dag |
| [ENISA](https://www.enisa.europa.eu/sites/default/files/2026-12/ENISA_Technical_Advisory_Defending_Against_AI_Threats_draft.pdf), concept | Besluit op dezelfde dag, maatregel binnen 24 tot 48 uur |
| [CISA, BOD 26-04](https://www.cisa.gov/news-events/directives/bod-26-04-prioritizing-security-updates-based-risk) | 3 dagen bij het hoogste risico, verplicht voor Amerikaanse federale diensten |

Een termijn alleen is niet genoeg.
Het [Franse C4](https://cert.cyber.gouv.fr/uploads/CERTFR-2026-CTI-011.pdf) zag bij één kwetsbaarheid de eerste pogingen 13,5 uur na de patch, volgens onze berekening uit de tijden in de nota.
Daarom horen ook minder ingangen en een manier om snel af te sluiten bij de verdediging.

## 3. Detectie en ingrijpen

### Zouden wij een snelle aanval zien?

Nee, op het moment zelf zien wij zo'n aanval niet.
Wie achteraf zoekt, vindt binnen zeven dagen een deel van de sporen.
Dit volgt uit de configuratie, en niemand heeft het met een aanval getest.

| Teken van een aanval | Compose met monitoring | Kubernetes op dev |
|---|---|---|
| Veel geweigerde verzoeken, of een scan van veel paden | Achteraf in [het access log van Traefik](../../config/traefik/traefik.yml) | Aantallen per statuscode, en regels van oauth2-proxy. Het access log staat [uit in de chart](../../deploy/kubernetes/srdp-chart/values.yaml) |
| Een nieuwe bestemming voor uitgaand verkeer | Niet zichtbaar | Niet zichtbaar in de monitoring |
| Veel leesacties op het lake | Niet nagegaan | Niet zichtbaar, want het [access log van de opslag](../architecture/deploy.md#startpagina-en-monitoring) staat uit |
| Een bericht aan een beheerder | Geen | Geen |

Snelheid is juist een goed kenmerk om op te letten.
[NCSC-NL](https://www.ncsc.nl/artificial-intelligence-ai/ai-gestuurde-frameworks-voor-offensieve-doeleinden-versnellen) adviseert een alarm op een abnormaal tempo, en het [Franse C4](https://cert.cyber.gouv.fr/uploads/CERTFR-2026-CTI-011.pdf) noemt snel geschakelde acties een van de beste signalen.
Daarvoor zijn het access log op Kubernetes, enkele regels ([#732](https://github.com/ceferonl/polder/issues/732)) en een ontvanger ([#726](https://github.com/ceferonl/polder/issues/726)) genoeg als eerste stap.

### Zijn lokmiddelen zinvol?

Ja, nadat er een ontvanger voor alerts is.
Een lokmiddel is een sleutel of account dat niemand hoort te gebruiken, zodat elk gebruik verdacht is.
Volgens [NCSC-UK](https://www.ncsc.gov.uk/blogs/familiar-weaknesses-exploited-faster-defending-against-agentic-cyber-attacks) geeft dat een betrouwbaar alarm.
De CSA meldt goede ervaringen zonder cijfers, en [verwacht zelf](https://cloudsecurityalliance.org/artifacts/aof) dat het effect afneemt als de frameworks zich aanpassen.
Een lokmiddel mag volgens [ENISA](https://www.enisa.europa.eu/sites/default/files/2026-12/ENISA_Technical_Advisory_Defending_Against_AI_Threats_draft.pdf) nooit toegang geven tot productie.
Zonder ontvanger merkt niemand het alarm, dus dit komt na [#726](https://github.com/ceferonl/polder/issues/726).

### Welke acties kan een beheerder vooraf goedkeuren?

De CSA en haar eigen FRAF spreken elkaar hier tegen.
De [briefing](https://cloudsecurityalliance.org/artifacts/aof) laat bestuurders vooraf instemmen met ingrepen tot en met het uitzetten van productie.
Het [FRAF](https://cloudsecurityalliance.org/artifacts/frontier-ready-assessment-framework) staat dat alleen toe voor acties die terug te draaien zijn, het werk niet verstoren, buiten de organisatie niet opvallen en geen wettelijke verantwoording vragen.
Eén account uitschakelen telt daar niet als verstoring.
Ons voorstel is het FRAF te volgen voor de beheerder, en voor ingrepen op het hele platform een mandaat van de instelling te vragen.

| Actie | Terug te draaien | Hier getest |
|---|---|---|
| Een gebruiker deactiveren in Zitadel | Ja | Deels. Met de sessie in de cookie, van vóór Valkey, [bleef een bewaarde sessie van de apps daarna werken](zitadel-entra.md#hoe-lang-toegang-blijft), tot hooguit 12 uur |
| De S3-sleutel van één dienst vervangen | Nee, de dienst werkt verder met een nieuwe sleutel | Ja, [één keer op dev](../12-leaked-s3-key.md#do-not-only-revoke-the-credential). Het recept duurde 66 seconden, en de controle tot S3 de oude sleutel blijvend weigerde ruim 24 minuten |
| Alle sessies van de apps beëindigen met een herstart van Valkey | Nee, iedereen gaat opnieuw langs Zitadel, zonder wachtwoord zolang die sessie loopt | Ja, [in een proef op de demo-host](zitadel-entra.md#hoe-lang-toegang-blijft). Na de herstart kwam de browser zonder wachtwoord terug |
| De openbare gateway los van de rest afsluiten | Ja | Deels. Zonder bestemming gaf de gateway 503 en [bleef de API bereikbaar](integratielaag-op-dev.md#token-en-paden), op dev |
| Een dienst isoleren met een netwerkregel | Ja | Deels. De techniek werkt [in een proef](eu-cloud-checks.md#netwerkverkeer), en niet als stap bij een incident |
| Een ander geheim intrekken, zoals een databasewachtwoord | Nee | Niet getest als ingreep |
| Het hele platform van internet halen | Ja | Niet getest als ingreep, en vraagt een mandaat |
| Terugzetten vanaf een back-up | Nee, wijzigingen na de back-up verdwijnen | Ja, [twee keer](hersteltest.md#uitkomst), zonder beheerde database. Vraagt een mandaat |

## 4. Onze eigen agents

Wij bouwen en testen met AI-agents, en [AGENTS.md](../../AGENTS.md) geeft ze veel ruimte.
Een agent voert een taak uit zonder tussentijdse goedkeuring, maakt zelf issues en pull requests, en voegt zijn eigen pull request samen als alle controles groen zijn.
Hij maakt ook demogeheimen aan, en die mogen nooit in een chat, commit, log, issue of pull request komen.
Dat past bij een demo met alleen synthetische data, en de controle op prod komt terug met [#178](https://github.com/ceferonl/polder/issues/178).

Een misleide agent gebruikt de rechten die hij al heeft.
Hij kan dan verkeerde code schrijven, of een geheim lezen dat binnen zijn bereik ligt.
De [OWASP-lijst](https://genai.owasp.org/wp-content/uploads/2026/11/OWASP-Top-10-for-Agentic-Applications-2026-12.6-1-1.pdf) zet dit risico bovenaan, en behandelt daarom alle tekst die een agent leest als onbetrouwbaar.
Een beveiligingsbedrijf beschrijft [een voorval](https://www.mitiga.io/blog/poisoned-coding-test-ai-agent-attack) waarin verborgen instructies in een repository een agent inloggegevens voor de cloud lieten versturen, en dat verhaal is niet onafhankelijk bevestigd.
In AGENTS.md staat nog geen regel dat tekst van buiten data is en geen opdracht.

Deze korte checklist geldt voor elke agent die wij gebruiken:

| Maatregel | Bij ons | Bron |
|---|---|---|
| Behandel tekst van buiten als data, ook uit een webpagina, een dependency of een log | Geen regel, komt in [#734](https://github.com/ceferonl/polder/issues/734) | [OWASP](https://genai.owasp.org/wp-content/uploads/2026/11/OWASP-Top-10-for-Agentic-Applications-2026-12.6-1-1.pdf), ASI01 |
| Vertrouw in een onbewaakte run alleen bekende auteurs | Geen regel in AGENTS.md, komt in [#734](https://github.com/ceferonl/polder/issues/734) | [GitHub](https://docs.github.com/en/copilot/concepts/agents/cloud-agent/risks-and-mitigations), dat alleen gebruikers met schrijfrechten een agent laat starten |
| Geef een onbewaakte run alleen de rechten en geheimen voor die taak | Niet beschreven, komt in [#734](https://github.com/ceferonl/polder/issues/734) | [OWASP](https://genai.owasp.org/wp-content/uploads/2026/11/OWASP-Top-10-for-Agentic-Applications-2026-12.6-1-1.pdf), ASI03 |
| Draai een onbewaakte run in een afgesloten omgeving met beperkt uitgaand verkeer | Niet nagegaan op de machines zelf | [Anthropic](https://code.claude.com/docs/en/sandbox-environments) |
| Beoordeel instructiebestanden en hooks zoals code | Ze staan in git en gaan door een pull request | [OWASP](https://genai.owasp.org/wp-content/uploads/2026/11/OWASP-Top-10-for-Agentic-Applications-2026-12.6-1-1.pdf), ASI04 |
| Leg vast hoe je agents stopt en hun toegang intrekt | Niet gevonden, komt in [#733](https://github.com/ceferonl/polder/issues/733) | [OWASP](https://genai.owasp.org/wp-content/uploads/2026/11/OWASP-Top-10-for-Agentic-Applications-2026-12.6-1-1.pdf), ASI10 |

### De geplande MCP-server

Een MCP-server geeft een AI-agent via een vast protocol toegang tot tools of data.
De [roadmap](roadmap.md#6-er-komt-een-nieuwe-manier-om-het-lake-te-lezen-of-te-beheren) noemt er twee soorten, een platform-API voor agents en een server die data alleen leest.
Er is niets van gebouwd.
De uitwerking in [#678](https://github.com/ceferonl/polder/issues/678) heeft al goede voorwaarden.
Afnemers en beheer krijgen aparte servers, de API controleert de rol, schrijfacties komen in een log, en de tekst van een ticket is onbetrouwbaar.

Alleen lezen is niet genoeg, want een server kan dan nog steeds data lekken.
Voeg daarom bij de bouw deze eisen toe:

- Accepteer alleen een token dat voor deze server is uitgegeven, en geef het [niet door aan een andere dienst](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization).
- Dwing rechten af in de datalaag, met de rol van de gebruiker.
- Bied een paar smalle tools aan, en [geen tool die willekeurige SQL uitvoert](https://github.com/OWASP/MCP-Security-Testing-Guide/blob/main/04.%20Secure%20MCP%20Development.md).
- Zet een [limiet op aanroepen](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) en op de grootte van een antwoord.
- Log elke aanroep met gebruiker, tool en dataset, zoals de [gids van OWASP](https://genai.owasp.org/resource/a-practical-guide-for-secure-mcp-server-development/) vraagt.

Hoe een agent van buiten inlogt, staat in #678 nog open.

## 5. Zelf testen

Strix dekt een deel van het [advies van de CSA](https://cloudsecurityalliance.org/artifacts/aof) om zelf een AOF te draaien.
Het hulpmiddel test met AI-agents, net als een AOF.
Er was [één scan van de code, en daarna drie afgeronde runs](../security.md#penetration-test) tegen de Compose-stack op de demo-host, met synthetische data.
OVHcloud dev was nooit een doel.
Er liep geen langzame run naast, en er is niet gemeten of een aanval een spoor in de logs achterliet.

De [instructies](../../deploy/pentest/strix-instructions.md) vragen sinds [#735](https://github.com/ceferonl/polder/issues/735) ook naar deze onderwerpen, elk met een doel, een grens en het gevraagde bewijs:

- het verband tussen kleine bevindingen, en de tijd die een aanval kost;
- de sporen in de logs, met een tijdlijn die naast Loki te leggen is;
- het beëindigen van toegang tijdens de test;
- het gedrag van de limieten, binnen een vast maximum;
- ingangen die niemand verwacht.

Twee onderwerpen vragen een ruimere scope en blijven uit zonder akkoord van de maintainer.
Dat zijn een start van binnen, alsof een dienst al is overgenomen ([#751](https://github.com/ceferonl/polder/issues/751)), en de gateway en het portal op OVHcloud dev ([#752](https://github.com/ceferonl/polder/issues/752)).
[Security](../security.md#topics-of-a-run) beschrijft hoe dat akkoord werkt en hoe je een run [naast de logs legt](../security.md#compare-a-run-with-the-logs).

[NCSC-NL](https://www.ncsc.nl/artificial-intelligence-ai/ai-gestuurde-frameworks-voor-offensieve-doeleinden-versnellen) waarschuwt om hulpmiddelen van aanvallers, zoals ARTEX, niet zomaar los te laten.
Er is ook [een ARTEX-image met een achterdeur](https://cloudsecurityalliance.org/artifacts/aof) verspreid.

### Andere hulpmiddelen

Strix blijft de basis, en een tweede pentester met AI voegt nu niets toe.
Wij hebben geen van de andere hulpmiddelen gedraaid, dus dit oordeel komt uit hun documentatie.

| Hulpmiddel | Wat het toevoegt aan Strix | Advies |
|---|---|---|
| [ZAP](https://github.com/zaproxy/zaproxy) | Een webscan met vaste regels, zodat een bekende fout opvalt als hij terugkomt | `later doen`, in [#749](https://github.com/ceferonl/polder/issues/749) |
| [Kubescape](https://github.com/kubescape/kubescape) | Een controle op de configuratie van het draaiende cluster. De chart kan Trivy ook scannen, met `scans.yml` van SRDP, en die workflow staat hier uit | `later doen`, in [#750](https://github.com/ceferonl/polder/issues/750) |
| [Nuclei](https://github.com/projectdiscovery/nuclei) | Weinig, want het zit [al in de sandbox van Strix](https://docs.strix.ai/tools/overview.md) | niet |
| [Prowler](https://github.com/prowler-cloud/prowler) | Een controle van het [Public Cloud-project via OpenStack](https://docs.prowler.com/user-guide/providers/openstack/getting-started-openstack.md). Voor Kubernetes gaat de helft van de controles over de control plane, die OVHcloud beheert, en code en images scant het met Trivy | één keer proberen, in [#750](https://github.com/ceferonl/polder/issues/750) |
| [CAI](https://github.com/aliasrobotics/cai) | Niets, want de repository is sinds 28 augustus 2026 gearchiveerd | niet |
| [PentestGPT](https://github.com/GreyDGL/PentestGPT) | Weinig, want het richt zich vooral op oefenopdrachten | niet |

Een langzame run naast de gewone run doen wij later.
Hij laat zien of een alert ook een trage aanval opmerkt, en zulke alerts bestaan pas na [#726](https://github.com/ceferonl/polder/issues/726) en [#732](https://github.com/ceferonl/polder/issues/732).

### Hoe vaak testen

Geen bron noemt een frequentie die voor ons verplicht is.

| Bron | Wat de bron vraagt | Voor wie |
|---|---|---|
| [DORA, artikel 24 en 26](https://eur-lex.europa.eu/eli/reg/2022/2554/oj/eng) | Elk jaar een passende test van kritieke systemen, en elke drie jaar een test op basis van dreigingen | Verplicht voor financiële instellingen, en de test om de drie jaar alleen als de toezichthouder hen aanwijst |
| [PCI SSC, gids voor pentests](https://listings.pcisecuritystandards.org/documents/Penetration-Testing-Guidance-v1_1.pdf), paragraaf 2.6 | Minstens elk jaar en na elke grote wijziging | Verplicht voor wie kaartgegevens verwerkt. De gids hoort bij een oudere versie van PCI DSS |
| [CIS Control 18](https://cas.docs.cisecurity.org/en/latest/source/Controls18/), onderdeel 18.2 en 18.5 | Minstens elk jaar, van buiten en van binnen | Advies |
| [NIST SP 800-115](https://nvlpubs.nist.gov/nistpubs/Legacy/SP/nistspecialpublication800-115.pdf), paragraaf 5.2 | Elk jaar kan genoeg zijn, met vaker een lichtere scan | Advies |
| [NIST SP 800-53](https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-53r5.pdf), CA-8 | De organisatie kiest de frequentie zelf | Verplicht voor de Amerikaanse overheid |
| [NCSC-UK](https://www.ncsc.gov.uk/guidance/penetration-testing) | Geen getal. Een test zegt alleen iets over de dag van de test, en er gaat vaak een jaar of meer voorbij | Advies |

Het [rapport van NCSC-NL](https://www.ncsc.nl/artificial-intelligence-ai/ai-gestuurde-frameworks-voor-offensieve-doeleinden-versnellen) noemt geen frequentie voor een pentest.
Het raadt wel aan om het eigen netwerk continu te scannen, en om alerts in te stellen op de snelheid van gedrag.

NIST SP 800-115 vraagt de testers ook om een logboek met elke stap.
De organisatie kan hun acties dan onderscheiden van die van een echte aanvaller, en daarom vraagt een run van ons om een tijdlijn.

**Onze keuze.**
Wij testen na een reeks beveiligingswijzigingen, voor een release die een instelling gaat gebruiken, en minstens elk half jaar.
[Security](../security.md#when-we-repeat-a-test) noemt de momenten met de modus per moment.
Het halve jaar is een eigen keuze en geen advies uit een bron.

## Advies per gat

De nummers verwijzen naar de tabellen met maatregelen.
Een gat met meer onderdelen kan in meer rijen staan.

### Nu doen

| Gat | Advies | Reden | Waar |
|---|---|---|---|
| Geplande scan, termijn en spoedroute voor patches (16, E8) | `nu doen` | Een nieuwe kwetsbaarheid in een image valt nu alleen op bij een release | [#731](https://github.com/ceferonl/polder/issues/731) |
| Access log in de chart, en regels voor een snelle aanval (E4) | `nu doen` | Zonder log en regels valt een aanval op Kubernetes niet op | [#732](https://github.com/ceferonl/polder/issues/732) |
| Ontvanger voor alerts (E4) | `nu doen` | Elke regel en elk lokmiddel hangt hiervan af | [#726](https://github.com/ceferonl/polder/issues/726) |
| Draaiboek met vooraf goedgekeurde acties, bewijs, afsluiten, sessies en andere geheimen dan de S3-sleutel (4, 8, 11, 13, E6, E19) | `nu doen` | Bij een aanval van uren is er geen tijd om dit te bedenken | [#733](https://github.com/ceferonl/polder/issues/733) |
| Register van goedgekeurde tests (9) | `nu doen` | Een beheerder kan een test dan onderscheiden van een aanval | [#733](https://github.com/ceferonl/polder/issues/733) |
| Regels voor onze eigen agents (5, 19) | `nu doen` | De agents werken nu al zelfstandig | [#734](https://github.com/ceferonl/polder/issues/734) |
| Ontbrekende onderwerpen in de pentest, foutmeldingen en de sporen van een test (6, E11) | `nu doen` | De instructies vragen nu om een tijdlijn en om een meting van het ingrijpen. De eerste run daarmee volgt in [#707](https://github.com/ceferonl/polder/issues/707) | [#735](https://github.com/ceferonl/polder/issues/735) |
| Een rol op elke app, en regels voor inkomend verkeer in `srdp` (3, 15, E2) | `nu doen` | Een overgenomen account of dienst komt dan minder ver | [#677](https://github.com/ceferonl/polder/issues/677) |
| Limiet op inlogpogingen per adres, met de controle op dev (3, E13) | `nu doen` | Hij is gebouwd, en op 2 januari 2027 ook op dev gemeten | [#725](https://github.com/ceferonl/polder/issues/725) |

### Later

Moment 3 van de roadmap is het moment waarop [een instelling het platform in productie neemt](roadmap.md#3-een-instelling-neemt-het-platform-in-productie).

| Gat | Advies | Reden | Waar |
|---|---|---|---|
| MFA afdwingen (E1) | `later` | De tweede factor hangt af van de accounts die de instelling gebruikt | Roadmap, moment 3 |
| Grens voor uitgaand verkeer in `srdp`, en een smallere regel in `integration` (15) | `later` | Het is een voorwaarde voor echte data, en vraagt een lijst van bestemmingen per dienst | Roadmap, moment 3 |
| Lokmiddelen met een alarm (2) | `later` | Eerst moet er een ontvanger zijn | Roadmap, moment 3, na [#726](https://github.com/ceferonl/polder/issues/726) |
| Misbruik herkennen terwijl het gebeurt (20) | `later` | Het vraagt een extra component en iemand die de meldingen leest | Roadmap, moment 3 |
| Zelftoets met delen van het FRAF | `later` | De instelling moet meedoen, want het model meet een organisatie | Roadmap, moment 3 |
| Logs langer bewaren, buiten het cluster en beschermd (10, 17, E3) | `later` | Met synthetische data is zeven dagen genoeg. Een proef onder druk heeft pas zin in die opzet | Staat op de roadmap, moment 3, met [#727](https://github.com/ceferonl/polder/issues/727) voor object lock |
| Auditlogs en netwerkstromen uit Hubble (E5) | `later` | Zij tonen achteraf wie iets las en waar verkeer heen ging | Staat op de roadmap, moment 3 |
| Herstel van de beheerde PostgreSQL, en een kopie buiten het cluster (18) | `later` | Het geteste herstel gebruikte een andere database | Staat op de roadmap, moment 3 |
| Geheimen met een verloopdatum (4) | `later` | Een gelekt geheim werkt dan korter | Staat op de roadmap, moment 3 |
| Toelatingsbeleid met een tool zoals Kyverno (19) | `later` | Het telt pas echt als anderen manifesten aanleveren | Staat op de roadmap, [moment 4](roadmap.md#4-een-tweede-instelling-of-een-extern-team-komt-op-hetzelfde-platform) |
| Goedkeuring door een mens voor prod (5, 19) | `later` | Nodig voordat prod echte data of gebruikers krijgt | [#178](https://github.com/ceferonl/polder/issues/178) |

### Accepteren

| Gat | Advies | Reden | Waar |
|---|---|---|---|
| Geen back-up op Compose (18) | `accepteren` | De demo heeft alleen synthetische data, en is opnieuw op te bouwen | [Bekende valkuilen](../architecture/deploy.md#bekende-valkuilen) |
| Openbare API-beschrijving en architectuur (E18) | `accepteren` | De repository is met opzet open source, en [#506](https://github.com/ceferonl/polder/issues/506) bepaalt de grens | [#506](https://github.com/ceferonl/polder/issues/506) |
| Geen vaste beveiligingscontrole door AI op elke wijziging (16) | `accepteren` | De controles in CI en de herhaalde pentest dekken een deel, en een extra controle kost bij elke wijziging tijd en geld | Deze notitie |
| Geen limiet per account bij het inloggen (E13) | `accepteren` | Met een blokkade per account kan een ander een collega buitensluiten, zoals [#725](https://github.com/ceferonl/polder/issues/725) afweegt | Deze notitie |
| Geen EDR op de hosts (12, `voor de instelling`) | `accepteren` | Dit hoort bij de instelling die de hosts beheert | Deze notitie |

### Delen van het FRAF die bij ons passen

Het [FRAF](https://cloudsecurityalliance.org/artifacts/frontier-ready-assessment-framework) gaat over een organisatie met een eigen beveiligingsprogramma.
Voor een platformteam passen vooral de categorieën over de softwareketen, kwetsbaarheden, netwerk, identiteit, detectie en herstel.
Volgens de CSA kost een zelftoets met de openbare editie ongeveer een halfuur.
Geef daarbij geen totaalniveau op, want daarvoor is de editie voor leden nodig.

## Relatie met NIS2 (#664)

[#664](https://github.com/ceferonl/polder/issues/664) maakt een tabel met de tien maatregelen uit artikel 21, lid 2, van NIS2.
Dat issue kan de kolommen met bewijs uit de twee tabellen en [het bewijs per thema](#bewijs-per-thema) hergebruiken, vooral voor toegang, patches, logs, incidenten, leveranciers en herstel.
Het kan ook de rijen met `voor de instelling` overnemen als begin van de lijst die de instelling zelf regelt.
Deze notitie koppelt de maatregelen niet aan NIS2, en zegt niets over conformiteit.

## Wat onbekend blijft

- Of ZAP en Kubescape op deze stack werken zonder aanpassingen, want ze zijn niet gedraaid.
- Welke voorwaarden OVHcloud aan een pentest op Managed Kubernetes stelt, want die staan in het contract of volgen op verzoek.
- Welke sporen een echte aanval in onze logs achterlaat, want dat is nooit gemeten.
- Of het access log op de demo-host het echte adres van een client toont.
- Hoelang de kwetsbaarheid uit [PR #721](https://github.com/ceferonl/polder/pull/721) al bekend was voordat de release stopte.
- Hoe de beheer-VM's van OVHcloud hun updates krijgen, want dat is voor deze notitie niet onderzocht.
- Welke rechten en afscherming de agents op de machines zelf hebben, want alleen de repository is gelezen.
- Of SURFcert een waarschuwing over AOF's aan leden heeft gestuurd, want in openbare bronnen is niets gevonden.
- Of er een nieuwere versie van de CSA-briefing is dan v0.83.
