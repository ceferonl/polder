# Demovideo's

Deze pagina beschrijft de zes end-to-end video's van [#447](https://github.com/ceferonl/polder/issues/447), video 7 over de integratielaag op dev (#105) en video 8 over de destroy van dev (#387).
Ze noemt de eisen aan elke video, de controles tijdens de opname en per video het recept met de voorwaarden.
[Opname en presentatie](opname.md) beschrijft de oudere opname `demo-keten.webm` van `just demo-record`.

## Eisen aan elke video

- De ondertitels zijn Nederlands en staan in een los `.srt`-bestand met dezelfde naam als de video.
  Ze staan niet in het beeld gebrand.
- De ondertitels staan bij het afspelen aan.
  De `.webm` heeft een Nederlands ondertitelspoor dat standaard aanstaat, en de kijkpagina zet hetzelfde spoor aan.
- Video 1, 2 en 3 tonen aan het begin een schema van de onderdelen of de stappen.
  Bij elk deel komt het schema terug, met het huidige deel in oranje.
- Video 1 zet in de uitvoer een kader om de waarde die de wijziging laat zien.
- Een ondertitel heeft hooguit 2 regels van 42 tekens en hooguit 17 tekens per seconde.
- Een ondertitel staat 1 tot 7 seconden in beeld.
- Een ondertitel duurt minstens een halve seconde langer dan het hoogste van `woorden / 2,5` en `tekens / 13`.
- Het EU-icoon "AI" met de tekst `Gemaakt met AI` staat van het eerste tot het laatste beeld rechtsboven.
- Beeld en ondertitels tonen geen secret, IP-adres, e-mailadres, account-ID of bedrag.
- Alle gegevens zijn fictief.

## Waar de bestanden staan

Elke opname krijgt een eigen map `~/.local/share/platform/opname/<YYYYMMDD-HHMMSS>/` met mode 700, op de machine die opneemt.

| Bestand | Inhoud |
|---|---|
| `<naam>.webm` | De video, 1280 bij 720 pixels, zonder geluid |
| `<naam>.srt` | De ondertitels |
| `<naam>.html` | De kijkpagina, die de video in een browser afspeelt met de ondertitels aan |
| `begin.png`, `midden.png`, `einde.png` | Drie beelden uit de video |
| `ondertitels.md` | Per ondertitel de duur en de toets aan de grenzen |
| `rapport.txt` | Omgeving, commit, datum, duur en per segment de controle |
| `record.log` | Het logbestand van de opname |

De kijkpagina werkt alleen als de `.webm` in dezelfde map staat.
Elke video krijgt een kijkpagina, ook de video's 4 tot en met 8 en die van de hersteltest.
De opnames in de tabellen op deze pagina zijn ouder en hebben geen kijkpagina en geen ondertitelspoor.

Geen video is gepubliceerd.
De maintainer beslist of een video publiek wordt.

## Hoe een opname zichzelf controleert

- De opname start met een nagemaakt geheim op een pagina, en stopt als de controle dat geheim niet vindt.
- Tijdens het filmen leest een scan elke 500 ms de tekst en de invulvelden van de pagina.
- De scan zoekt de geheimen die de opname kent, en e-mailadressen, IP-adressen, account-ID's en bedragen.
  Hij slaat alleen het verborgen veld `$ACTION_KEY` over.
  De loginpagina van Zitadel zet daar een formuliersleutel in die op een account-ID lijkt.
- Zit er meer dan 2 seconden tussen twee volledige scans, dan stopt de opname van video 2.
  De opnames van video 1, 3, 4, 5, 6, 7 en 8 filmen dat segment opnieuw, hooguit twee keer, en stoppen daarna ook.
- Na het samenvoegen controleert de opname de video en de gegevens over het bestand op de bekende geheimen.
  Ze controleert de ondertitels, de kijkpagina, `rapport.txt` en `record.log` ook op de persoonsgegevens en accountgegevens.
- De opname stopt als een ondertitel buiten de grenzen valt of niet in zijn segment past.
- De opname stopt als video 1 langer dan 360 seconden is, of een andere video langer dan 180 seconden.
- De scènes op het platform controleren een deel van wat de ondertitels zeggen, en de opname stopt als zo'n controle faalt.

| Scène van video 1 | Controle |
|---|---|
| DP-1 | Contract `100042-1` heeft in goud één geldige versie, met fte 0,6. |
| DP-2 | Het commando meldt dat contract `100042-1` fte 1,0 kreeg. |
| DP-3 | De run eindigt in `SUCCESS`, en de getoonde duur komt uit Dagster. |
| DP-4 | Brons en zilver bevatten de oude en de nieuwe fte, en in goud geldt 1,0. |
| GW-3 | Het antwoord bevat alleen medewerker `100042`, met fte 1,0. |
| SB-1 | Het nieuwste event is de update naar fte 1,0, na de create met 0,6. |
| SB-3 | De dead letter heeft het run-id van DP-3 en noemt vijf pogingen. |
| SB-4 | De replay eindigt met exitcode 0, en de CSV van de run heeft een `.done`-bestand en medewerker `100042` met fte 1,0. |
| ML-2 | Beide lijnen stijgen na de start van de run van 0 naar 1. |

Video 1 neemt vóór de eerste scène buiten beeld een foto van de lineage in Marquez.
De foto staat onder het schema, van het beeld van Marquez tot en met het herstel.
Een kader staat om de knopen van het huidige deel, voor brons, zilver, goud, de API en het bestand.
Het beeld van Marquez zelf en deel 2, met de bron en het logboek, hebben geen kader in de foto.
De scan leest geen tekst in een afbeelding, dus de opname scant de pagina vóór en na de foto.

| Controle van de foto | Eis |
|---|---|
| Marquez | Brons, zilver, goud, de API en het bestand hebben elk minstens één knoop, en elke knoop valt binnen de uitsnede. |

Behalve bij DP-3 zet de opname een kader alleen bij het verwachte aantal treffers, en stopt ze bij een ander aantal.

| Scène van video 1 | Kader om | Aantal treffers |
|---|---|---|
| DP-1 | De cel met 0,6 | 1 |
| DP-2 | `fte 1.0` in de uitvoer | 1 |
| SB-1 | De cel met 1,0 | 1 |
| DP-4, brons en zilver | De cel met 0,6 en de cel met 1,0 | 1 per waarde |
| DP-4, goud | De cel met 1,0 | 1 |
| GW-3 | `"fte": 1.0` in het antwoord | 1 |
| SB-4 | `1.0` in de regel uit het CSV-bestand | 1 |

DP-3 zet ook een kader om de tekst `Success` van de run, zonder de treffers te tellen.

| Scène van video 2 | Controle |
|---|---|
| Login | De knop van Microsoft en daarna het invulveld van Microsoft verschijnen. |
| Startpagina | Na het inloggen verschijnt minstens één kaart. |
| Run | De tag `Every 10 minutes` verschijnt, en de job had in de laatste 30 minuten een geslaagde run. |
| API | Het antwoord heeft een geslaagde status en minstens één medewerker. |
| Zonder mesh | De browser meldt `ERR_NAME_NOT_RESOLVED`. |
| Met mesh | De pagina toont een actieve knop `Reload`. |

De titelpagina, de knip, de schema's en de slotpagina zijn eigen pagina's van de opname, zonder controle.
Geen controle toetst de volgende uitspraken uit de ondertitels van video 1.

- Alle gegevens zijn fictief.
- Het platform krijgt elke wijziging uit het logboek van de database.
- Marquez tekent die weg zelf, van links naar rechts.
- Een ander systeem krijgt de wijziging ook als bestand.
- De storing is met opzet gemaakt, en de ontvanger staat later weer aan.
- Door de levering apart te zetten raakt er niets kwijt.
- Een beheerder ziet de storing terug in Grafana.
- De groene piek in Grafana is de mislukte levering.

Geen controle toetst de volgende uitspraken uit de ondertitels van video 2.

- Het platform draait in de cloud van OVHcloud.
- Alle gegevens zijn fictief.
- Het invullen is geknipt omdat er een e-mailadres staat.
- De startpagina opent alle onderdelen.
- Het inloggen gebeurt met het account van de instelling.
- De schedule van de keten staat aan.
- De schedule heeft de getoonde run gestart.
  Een run die iemand met de hand start, slaagt ook voor de controle.
- Alleen wie de rol `hr-reader` heeft, krijgt het antwoord van de API.
- Dagster beheren kan alleen via de mesh.
- De onderdelen hangen samen zoals het schema laat zien.

De scan leest geen afbeeldingen, canvassen, gesloten shadow roots of tekst uit CSS.
Ze mist ook een waarde die alleen tussen twee volledige scans in beeld staat, en dat kan bijna 2 seconden duren.
Bekijk daarom na elke opname de hele video voordat iemand anders hem krijgt.

## Video 1: de hele HR-keten op de demo-host

Het bestand heet `video-1-hr-keten`.
De video volgt de wijziging van contract `100042-1` van de bron tot het CSV-bestand bij de ontvanger.
De ontvanger staat tijdens de levering met opzet uit, zodat het bericht op de dead-letter-topic komt.
Daarna start de ontvanger weer en levert een replay het bestand alsnog af.
De scènes dragen de namen uit [het draaiboek](draaiboek.md), in deze volgorde: DP-1, DP-2, DP-3, SB-1, DP-4, GW-3, SB-3, SB-4 en ML-2.
De video begint met een schema van de weg van een wijziging, en daarna met dezelfde weg in Marquez.
De weg in het schema loopt van de bron via het logboek, brons, zilver en goud naar de API en het bestand.
Zeven delen beginnen elk met dat schema: de beginstand, de wijziging in de bron, de drie lagen, de API, de levering met de storing, het herstel en het terugzien van de storing.
Vóór de storing waarschuwt het beeld dat de ontvanger met opzet uit staat.
De video eindigt met het schema, met alle onderdelen in oranje.

### Voorwaarden

- De voorwaarden van [Opname en presentatie](opname.md#voorwaarden) gelden ook hier.
- De kijkgebruiker `demo-viewer` bestaat, zoals [Opname en presentatie](opname.md#eenmalig-na-elke-verse-stack) beschrijft.
- De kijkgebruiker heeft de rol `platform-admin`, want de video opent Dagster, de SQL-console, Marquez en Grafana.
  Geef de rol met `just demo-host-run demo-record-viewer`, ook aan een bestaande kijkgebruiker.
- Er is geen demo bezig of in voorbereiding, want het recept wist de demodata en stopt de ontvanger enkele minuten.

### Opnemen

De opname duurt ongeveer een kwartier.

1. Rol de commit met de opnamecode uit.
   Dit commando neemt ook de lease.

   ```bash
   just demo-host-up 9
   ```

2. Verleng de lease.

   ```bash
   just demo-host-claim 120
   ```

3. Open in Marquez de dataset `ducklake.gold.hr_employee` met "Depth" op 3.
   Het adres is `https://marquez.<domein>`.
4. Controleer dat geen oude job in de graaf de naam van een instelling draagt.
   Staat er zo'n naam, neem dan niet op en geef de lease vrij met stap 8.
5. Neem de video op.

   ```bash
   just demo-host-run demo-record-full
   ```

6. Zet de demodata terug.

   ```bash
   just demo-host-run hr-seed reset
   just demo-host-run hr-seed init
   just demo-host-run uc3-reset
   ```

7. Controleer dat `uc3-sftp-receiver` draait en dat `chain_schedule` aanstaat.
8. Geef de lease vrij.

   ```bash
   just demo-host-release
   ```

Doe de stappen 6 tot en met 8 ook als de opname is mislukt.
Het recept start de ontvanger en `uc3-camel` na een fout zelf weer, en zet de schedule terug.
Na een fout verwijdert het ook de hele map van de opname.
Na een replay die langer duurde dan zijn limiet, kan de container `srdp-uc3-replay` achterblijven.
Controleer dat met `docker ps -a --filter name=srdp-uc3-replay`.

### Wat afwijkt van de live demo

- DP-2, GW-3, SB-3 en SB-4 tonen een nagemaakte terminalpagina met echte uitvoer.
  Het script doet de actie van het getoonde commando buiten beeld en past het getoonde filter zelf toe.
  Alleen bij SB-3 en SB-4 draait het daarvoor het `just`-recept.
- Het wachten op de ketenrun, de dead letter en de replay is geknipt.
  De ondertitels noemen de echte duur van de run.
- De foto van Marquez in het schema is vóór de wijziging genomen.
- Grafana toont de laatste 15 minuten.
  Daarin staat ook de geslaagde levering uit de voorbereiding, als gele lijn.
- Marquez kan ook jobs met een oude naam tonen, omdat de stack oude lineage bewaart.

### Opnames

| Omgeving | Commit | Datum | Duur | Bestandsnaam |
|---|---|---|---|---|
| Demo-host, Compose | `94465538` | 2026-12-25 | 172,3 s | `video-1-hr-keten.webm` en `.srt` |

Ondertitel 17 is na de opname gecorrigeerd in het `.srt`-bestand en in `ondertitels.md`.
De eerste tekst noemde een onjuiste duur voor de vijf pogingen.
De beelden zijn ongewijzigd.
Deze opname toont nog de scène ML-1, en de schema's en kaders komen in de volgende opname.

![Begin, midden en einde van video 1](images/video-1.jpg)

## Video 2: het platform bij OVHcloud gebruiken

Het bestand heet `video-2-platform-ovhcloud`.
De video toont de Entra-login, de startpagina, de laatste run van de HR-keten en een antwoord van de API.
Daarna toont hij dat het beheeradres van Dagster zonder de mesh niet bestaat, en met de mesh wel.
De video begint met een schema met de HR-keten, de weg van een gebruiker en de weg van een beheerder.
Elk deel begint met dat schema: inloggen, de HR-keten, gegevens opvragen en beheren via de mesh.
Vóór de foutmelding zonder mesh waarschuwt het beeld dat die met opzet komt.
Daarna komt het schema nog een keer, vóór de stap met de mesh.
De video eindigt met het schema, met alle onderdelen in oranje.
De HR-keten draait op dev, en de video noemt dat in de ondertitels.
De video knipt het invullen van het e-mailadres en het wachtwoord weg.

### Voorwaarden

- Dev draait, en de job `chain_job` had in de laatste 30 minuten een geslaagde run.
- De opname werkt alleen op `dev`, en het recept weigert elke andere omgeving.
  De ondertitels noemen `dev`, en stage en prod hebben nog geen beheeradres in de mesh.
- `~/.config/platform/entra-user.secrets` bestaat met mode 600, zoals voor [`entra-check`](../reference/zitadel-entra.md).
- Het account heeft de rollen `hr-reader` en `platform-admin` en heeft één keer eerder ingelogd.
  Geen recept geeft het account `platform-admin`, dus [geef die rol zelf](../security.md#give-an-administrator-access) en trek hem na de opname weer in.
- De machine heeft de toegang tot de hub die `just padc-mesh-probe` vraagt.
- `uv`, `just`, `ffmpeg`, `ffprobe`, `certutil`, `git`, `tailscale`, `tailscaled`, `tofu`, `jq`, `curl` en `ssh` staan geïnstalleerd.
- Poort 1055 op `localhost` is vrij.
- De variabelen `DEBUG` en `PWDEBUG` zijn leeg.
- Een apply van de hub vraagt toegang tot de API van OVHcloud.
  Maak daarvoor een tijdelijk service-account met een IAM-policy met einddatum en alleen de nodige acties.
  [`secrets.sh.example` van de hub](https://github.com/ceferonl/polder/blob/main/deploy/opentofu/ovhcloud/lakehouse/hub/secrets.sh.example) noemt die acties.

### Opnemen

De gebruiker `probe` heeft vast toegang tot het beheeradres zolang de mesh alleen omgevingen met synthetische data bedient.
Staat `probe` al in `TF_VAR_operators`, doe dan alleen stap 6.

1. Maak het tijdelijke service-account met zijn policy.
   Zet de keys `OVH_CLIENT_ID` en `OVH_CLIENT_SECRET` in `~/.config/platform/ovhcloud-hub.secrets`.
2. Voeg `probe` toe aan `TF_VAR_operators` in hetzelfde bestand.
3. Draai `just padc-hub-plan -exclude=ovh_iam_policy.dns`.
4. Controleer dat het plan alleen `terraform_data.headscale_files` vervangt.
   Soms vervangt het door een andere wijziging ook `terraform_data.atlantis_files` of `terraform_data.atlantis_env`.
   Sluit die resources dan uit met `-exclude` en draai het plan opnieuw.
   Wijzigt het plan iets anders, stop dan en pas het niet toe.
5. Draai `just padc-hub-apply`.
6. Neem de video op.

   ```bash
   just demo-record-platform dev
   ```

7. Verwijder `probe` uit `TF_VAR_operators`.
8. Herhaal de stappen 3 tot en met 5.
9. Verwijder daarna het service-account, de policy en de twee regels met de keys.

Heb je `probe` voor de opname toegevoegd, doe de stappen 7 tot en met 9 dan ook als de opname is mislukt.

[Het runbook van de mesh](../11-operator-mesh.md#reach-the-atlantis-ui) beschrijft de toegang van `probe`.

Het recept maakt voor de opname een eigen meshsessie met `scripts/padc-mesh-session.sh`.
De sessie verwijdert na afloop de node, de gebruiker `probe` en de sleutel, ook na een fout.
Na een fout verwijdert de opname ook haar hele map.

De commit in het beeld is die van de werkkopie die opneemt.
De chartversie komt uit de GitOps-map van de omgeving in die werkkopie.

### Bekende beperking

De opname stopt als er meer dan 2 seconden tussen twee volledige scans zit.
Dat kan gebeuren als de machine die opneemt te weinig vrij geheugen heeft.
Neem dan opnieuw op wanneer de machine rustig is.

### Opnames

| Omgeving | Commit | Datum | Duur | Bestandsnaam |
|---|---|---|---|---|
| OVHcloud dev, chart `0.1.0-rc.5` | `1659cd67` | 2026-12-25 | 96,1 s | `video-2-platform-ovhcloud.webm` en `.srt` |
| OVHcloud dev na de herbouw op `platform.cefero.nl` (#358), chart `0.1.0-rc.15` | `058615de` | 2026-12-27 | 144,5 s | `video-2-platform-ovhcloud.webm` en `.srt` |
| OVHcloud dev na de upgrade (#672), chart `0.1.0-rc.18` | `c40af50d` | 2026-12-29 | 141,2 s | `video-2-platform-ovhcloud.webm` en `.srt` |

De opname van 27 december toont het schema en de aankondiging van de foutmelding.
De afbeelding hieronder komt uit de opname van 25 december.

![Begin, midden en einde van video 2](images/video-2.jpg)

## Een video in stappen opnemen

De video's 3, 4, 5, 6, 7 en 8 volgen werk met lange wachttijden, soms van uren.
De opname filmt daarom per aanroep één stap en sluit daarna af.
De opname leest alleen, en de beheerder doet zelf elke stap die iets wijzigt.
Video 7 is de uitzondering, want haar stappen `uc3` en `soap` draaien zelf een controle op dev.

- De eerste stap van een video maakt een nieuwe map voor de opname.
  Elke volgende stap gaat verder in de nieuwste map van die video.
- Draai de eerste stap niet nog eens zonder `retake`, want dan begint er een nieuwe opname.
  Het recept meldt dat met `A new recording starts in folder <map>`, en waarschuwt als de vorige opname nog niet af is.
  Ging dat per ongeluk, verwijder dan de nieuwe map die de melding noemt.
  Anders gaan de volgende stappen verder in die map, en mist `finish` de eerdere stappen.
- Een stap die mislukt, verwijdert alleen zijn eigen bestanden.
  De andere stappen blijven staan, en de stap kan opnieuw.
- Met `retake` als laatste argument filmt het recept een stap opnieuw.
  De oude beelden van die stap verdwijnen pas als de nieuwe klaar zijn.
- De opname weigert de log van een recept dat vóór haar eerste stap startte.
- `finish` maakt de video en weigert dat zolang er een stap ontbreekt.
  Een optionele stap, zoals `cluster` van video 8, mag ontbreken, en `finish` meldt dat in de log.
  Draai `finish` na een `retake` opnieuw.
  Mislukt een herhaalde `finish`, dan kan ook de eerdere video weg zijn.
  De losse beelden blijven dan staan.

In de map van de opname staan daardoor twee extra onderdelen.

| Bestand | Inhoud |
|---|---|
| `manifest.json` | De stappen die al gefilmd zijn, met hun ondertitels |
| `scenes/` | De losse beelden, waar het AI-label nog niet in staat |

`finish` laat beide staan.
Verwijder ze met de hand nadat je de hele video hebt bekeken.

## Video 3: van pull request tot draaiend platform

Het bestand heet `video-3-pr-tot-platform`.
De video volgt één pull request op dev.
Hij toont eerst de oude intervallen van Flux op het cluster, en daarna de wijziging en het plan van Atlantis.
Dan volgen de apply, de merge en de nieuwe intervallen op het cluster.
De video begint met een schema van vijf stappen: voorstel, plan, uitvoeren, samenvoegen en bijgewerkt.
Elke stap begint met dat schema.
Vóór het plan noemt de ondertitel de tijd sinds het voorstel.
Het slot noemt de totale tijd van voorstel tot bijgewerkt platform.
Het schema van het slot noemt per stap de tijd sinds het voorstel.

De pull request wijzigt twee bestanden.

| Bestand | Wijziging | Wie voert het uit |
|---|---|---|
| `deploy/opentofu/ovhcloud/lakehouse/envs/dev/main.tf` | `sync_interval = "1m"` in de module `flux` | Atlantis, vóór de merge |
| `deploy/gitops/clusters/ovhcloud/dev/apps/external-dns-values.yaml` | `spec.interval: 10m` bij beide HelmReleases | Flux, na de merge |

### Voorwaarden

- Dev draait, met `flux2-sync` op `2m` en `external-dns-ingress` op `30m`.
- `~/.config/platform/kubeconfig-padc-dev.yaml` geeft leestoegang tot dev.
  Zet `SRDP_KUBECONFIG` als het bestand ergens anders staat.
- `gh` is ingelogd en mag de repository lezen.
  De browser logt niet in bij GitHub.
- `uv`, `just`, `ffmpeg`, `ffprobe`, `certutil`, `git`, `gh` en `kubectl` staan geïnstalleerd.
- De variabelen `DEBUG` en `PWDEBUG` zijn leeg.
- Niemand anders merget tijdens de laatste twee stappen naar `main`.

### Opnemen

In de voorbeelden is `<pr>` het nummer van de pull request.
De opname opent, wijzigt en merget zelf niets.
Geef elke stap met een nummer hetzelfde nummer, want de opname controleert dat niet.

1. Film de oude intervallen.

   ```bash
   just demo-record-change before
   ```

2. Open de pull request met de twee wijzigingen uit de tabel.
   Merge hem in stap 6 binnen ongeveer een uur na het openen.
   De video toont de totale tijd namelijk in hele minuten.
3. Wacht op het plan van Atlantis en film de wijziging met het plan.
   Atlantis moet `Plan: 0 to add, 2 to change, 0 to destroy.` antwoorden.

   ```bash
   just demo-record-change plan <pr>
   ```

4. Geef in een comment het commando `atlantis apply -d deploy/opentofu/ovhcloud/lakehouse/envs/dev`.
5. Wacht op het antwoord en film de apply.

   ```bash
   just demo-record-change apply <pr>
   ```

6. Merge de pull request met een squash en film de status.

   ```bash
   just demo-record-change merge <pr>
   ```

7. Wacht tot Flux de merge-commit heeft toegepast en film het cluster meteen.

   ```bash
   just demo-record-change after <pr>
   ```

   Dat duurt hooguit enkele minuten.
   Is Flux nog niet zo ver, dan stopt de stap en kan hij opnieuw.
8. Maak de video en bekijk hem.

   ```bash
   just demo-record-change finish
   ```

Film een stap opnieuw met `retake` als derde argument, zoals `just demo-record-change plan <pr> retake`.
De stap `before` heeft geen nummer, dus geef daar een leeg tweede argument.

```bash
just demo-record-change before "" retake
```

Een `retake` van `before` kan niet meer na de apply, want dan staat het nieuwe interval op het cluster.
Een `retake` van `after` kan niet meer na een volgende merge naar `main`, want dan staat `apps` op een andere commit.

### Controles per scène

Elke stap doet een deel van de controles voordat de browser start.
`before` leest dan alleen het cluster, `plan` en `merge` lezen alleen GitHub, en `apply` en `after` lezen beide.
De toegevoegde regels, de getoonde comments en het label `Merged` controleert de stap daarna op de pagina zelf.

| Scène | Controle |
|---|---|
| Oude intervallen | `flux2-sync` staat op `2m` en `external-dns-ingress` op `30m`, en beide zijn `Ready`. |
| Wijziging | Het eerste bestand heeft één toegevoegde regel met `sync_interval = "1m"`, en het tweede heeft er twee met `interval: 10m`. |
| Plan | Het nieuwste antwoord van Atlantis op een plan gaat alleen over de map van dev, bevat geen fout en noemt 0, 2 en 0. |
| Apply | Het nieuwste antwoord op een apply gaat alleen over de map van dev, bevat geen fout en meldt `apply of dev finished` of `Apply complete!`. Vóór dat antwoord staat een comment met alleen `atlantis apply`, zonder map of met `-d` en de map van dev. |
| Nieuw interval | `flux2-sync` staat op `1m` en is `Ready`. |
| Merge | De pull request is gemerged, en GitHub toont het label `Merged`. |
| Merge-commit | Kustomization `apps` staat op de merge-commit en op `1m`, en is `Ready`. |
| Nieuwe controle | `external-dns-ingress` staat op `10m` en is `Ready`. |

Elke tijd komt uit GitHub en Flux, en telt vanaf het openen van de pull request.

| Tijd | Tot | Waar in de video |
|---|---|---|
| Plan | De comment met het plan | De ondertitel vóór het plan en het schema van het slot |
| Uitvoeren | Het antwoord op de apply | Het schema van het slot |
| Samenvoegen | De merge | Het schema van het slot |
| Bijgewerkt | De eerste geslaagde run van `apps` met de merge-commit, uit `status.history` | Het schema en de ondertitel van het slot |

De stappen `apply` en `after` gebruiken het laatste plan van vóór het antwoord op de apply.
De opname stopt als het plan, het antwoord op de apply, de merge en de run van `apps` niet in die volgorde liggen.

Flux telt een nieuwe commit bij de vorige run als de manifests van `apps` gelijk bleven.
De eerste run ligt dan vóór de merge, en de stap `after` stopt.

Geen controle toetst de volgende uitspraken uit het beeld en de ondertitels.

- Het platform draait bij OVHcloud, en alle gegevens zijn fictief.
- Flux haalt de code op en controleert de onderdelen op het genoemde interval.
  De opname leest alleen de instelling.
- Flux controleert elk onderdeel van het platform.
- De twee wijzigingen in het plan zijn aanpassingen aan Flux.
  Atlantis toont alleen de aantallen.
- Beide onderdelen voor webadressen krijgen elke 10 minuten een controle.
  De opname leest na de merge alleen `external-dns-ingress`.
- De pull request wijzigt verder niets.
- Het plan hoort bij de nieuwste commit van de pull request.

### Wat afwijkt van de echte pagina's

- Van GitHub staat alleen het bestand, de comment of de kop van de pull request in beeld.
  De opname haalt de rest van de pagina weg, vergroot de letters en zet een kader om de regel uit de ondertitel.
- De scènes met een commando tonen een nagemaakte terminalpagina.
  De tabel bevat alleen de naam, het interval, de status en de eerste 8 tekens van de revisie.
- Het wachten tussen de stappen is geknipt.
  De video noemt de tijden sinds het voorstel en niet de lengte van elke knip.
- De scènes met het commando en met `Merged` tonen de openbare GitHub-naam van wie het commando geeft en merget.
  De scan zoekt niet naar namen.

### Bekende beperkingen

- Vlak na een nieuwe comment kan een stap met een timeout stoppen.
  Waarschijnlijk toont GitHub zonder login dan nog de oude pagina.
  De stap kan na een halve minuut opnieuw.
- Na de merge is `external-dns-ingress` ongeveer een halve minuut niet `Ready`, omdat Flux het nieuwe interval verwerkt.
  De stap `after` stopt dan en kan opnieuw.

### Na de opname

Zet beide intervallen terug, ook als de opname is mislukt.

1. Verwijder `sync_interval` en de twee regels met `interval: 10m` op een nieuwe branch.
2. Controleer met `just padc-plan dev` dat alleen `helm_release.sync` en `helm_release.kustomizations` wijzigen.
3. Draai `just padc-apply dev`.
4. Merge de branch.
   Flux zet daarna het interval van external-dns terug.

### Opnames

| Omgeving | Commit | Datum | Duur | Bestandsnaam |
|---|---|---|---|---|
| OVHcloud dev, chart `0.1.0-rc.7` | `df6d5361` | 2026-12-25 | 121,6 s | `video-3-pr-tot-platform.webm` en `.srt` |

De video toont pull request [#500](https://github.com/ceferonl/polder/pull/500).
De volgorde van de ondertitels bij de vier knippen is na de opname gecorrigeerd in het `.srt`-bestand en in `ondertitels.md`.
De beelden zijn ongewijzigd.
Deze opname noemt nog de lengte van de knippen, en het schema en de tijden komen in de volgende opname.

![Begin, midden en einde van video 3](images/video-3.jpg)

## Video 4: een verse installatie op OVHcloud

Het bestand heet `video-4-installatie-ovhcloud`.
De video begint bij een lege lijst van OpenTofu en toont de nieuwe servers en de onderdelen van het platform.
Daarna toont hij de inlogpagina, de startpagina, een run van de HR-keten en drie antwoorden van de API.

### Voorwaarden

- `~/.config/platform/ovhcloud.secrets` bestaat, zoals [de deploymentgids](../06-deployment.md#1-prepare-the-ovhcloud-account) beschrijft.
- Het demoproject heeft geen state-bucket meer.
  Elke opname maakt eerst een eigen bucket (stap 3) en verwijdert die na de afbraak (stap 17).
- Er staat geen andere installatie in dezelfde state.
- Het vaste account van pad B kan in het demoproject geen cluster meer maken, zoals [ADR 0023](../adr/0023-dev-integration-cluster-in-demo-project.md#access-to-demo) beschrijft.
  Video 4 gebruikt daarom de tijdelijke client van `just kafka-spike-access`, die alle rechten in dat project heeft.
  Dat recept vraagt het bestand `~/.config/platform/ovhcloud-kafka-spike.secrets`, zoals voor de [spike van managed Kafka](../research/2026-12-23-managed-kafka-ovhcloud.md).
  Daarin staan `TF_VAR_service_name` van het demoproject en `TF_VAR_client_cidr` met je eigen IP-adres en `/32`.
- `uv`, `just`, `ffmpeg`, `ffprobe`, `certutil`, `git`, `tofu`, `kubectl`, `helm`, `jq`, `curl` en `systemd-run` staan geïnstalleerd.
- De variabelen `DEBUG` en `PWDEBUG` zijn leeg.
- `SRDP_KUBE_REGION` noemt de regio als het cluster niet in `GRA11` komt.
  De titelpagina toont deze waarde, en alleen de stap `empty` heeft hem nodig.

### Opnemen

1. Maak de tijdelijke client.
   Stuur de uitvoer naar `/dev/null`, want het recept toont de budgetalert met een bedrag en een ID.

   ```bash
   just kafka-spike-access > /dev/null
   ```

2. Laat `secrets.sh` de keys van deze client gebruiken.
   Staat er een symlink `deploy/opentofu/ovhcloud/secrets.sh`, verwijder die dan.
   Maak op die plek een gewoon bestand met mode 600.
   Wijzig `~/.config/platform/ovhcloud.secrets` zelf niet.
   Zet deze regels in het nieuwe bestand.

   ```bash
   source ~/.config/platform/ovhcloud.secrets
   source ~/.config/platform/ovhcloud-kafka-spike.secrets
   if [ -f ~/.config/platform/ovhcloud-video-4.secrets ]; then source ~/.config/platform/ovhcloud-video-4.secrets; fi
   export TF_VAR_service_name OVH_CLIENT_ID="$KAFKA_SPIKE_CLIENT_ID" OVH_CLIENT_SECRET="$KAFKA_SPIKE_CLIENT_SECRET"
   ```

3. Maak de state-bucket.

   ```bash
   (
     umask 077
     mkdir -p ~/.config/platform/ovhcloud-install-logs
     just prod-bootstrap > ~/.config/platform/ovhcloud-install-logs/bootstrap.log 2>&1
   )
   ```

   Ga alleen verder bij exitcode 0.
   Het plan in de log hoort vijf nieuwe resources te tonen en niets te wijzigen.
   Noemt de log `Error waiting for bucket to be ready`, volg dan de stappen voor pad B aan het eind van [Pad C: accounts per environment](../06-deployment.md#pad-c-accounts-per-environment).
   Schrijf daarna de S3-keys naar een eigen bestand, zonder ze te tonen.

   ```bash
   (
     umask 077
     cd deploy/opentofu/ovhcloud/bootstrap
     printf 'export AWS_ACCESS_KEY_ID="%s"\nexport AWS_SECRET_ACCESS_KEY="%s"\n' \
       "$(tofu output -raw state_access_key_id)" "$(tofu output -raw state_secret_access_key)" \
       > ~/.config/platform/ovhcloud-video-4.secrets
   )
   ```

   Vul daarna `backend.hcl`, zoals [de deploymentgids](../06-deployment.md#3-configure-the-backend) beschrijft.
4. Draai `tofu init` in deze werkkopie, want het recept van de opname doet dat niet.
   De haakjes houden de keys en de andere map buiten je shell.

   ```bash
   (cd deploy/opentofu/ovhcloud && source ./secrets.sh && tofu init -reconfigure -backend-config=backend.hcl)
   ```

5. Controleer de lijst van OpenTofu tegen de echte state.

   ```bash
   just prod-state-list
   ```

   Het recept hoort niets te tonen en zonder fout te eindigen.
   Mislukt later de stap `empty`, dan toont dit recept de reden.
6. Film de lege lijst voordat de installatie begint.

   ```bash
   just demo-record-install empty
   ```

7. Start `prod-apply` in een eigen unit, die de log, de tijden en de exitcode bewaart.

   ```bash
   logs="$HOME/.config/platform/ovhcloud-install-logs"
   mkdir -p "$logs" && chmod 700 "$logs" && rm -f "$logs"/prod-apply.{log,start,end,rc}
   systemd-run --user --collect --unit="prod-apply-$(date +%s)" --setenv=PATH="$PATH" -p WorkingDirectory="$PWD" \
     bash -c 'umask 077; f="$1/prod-apply"; date +%s > "$f.start"; rc=0; just prod-apply > "$f.log" 2>&1 || rc=$?; date +%s > "$f.end"; echo "$rc" > "$f.rc"' bash "$logs"
   ```

8. Wacht tot `prod-apply.rc` bestaat en `0` bevat.
9. Draai `just prod-use-kubeconfig` en film de servers.

   ```bash
   just demo-record-install cluster
   ```

10. Zet het platform op het cluster volgens [pad B](../06-deployment.md#run-the-platform-layer-on-path-b), tot en met `oidc-kind`.
11. Maak de kijkgebruiker en film meteen de login, want die heeft de keten niet nodig.

    ```bash
    just prod-demo-viewer
    just demo-record-install login
    ```

12. Film de onderdelen als alle pods draaien.

    ```bash
    just demo-record-install platform
    ```

13. Draai de testset, zoals [Testset voor een cloudrun](testset-cloudrun.md#invoer-van-een-cloudrun) beschrijft.
    De set wist de demodata, dus draai hem niet meer na de stap `chain`.

    ```bash
    (
      export KUBECONFIG="$PWD/deploy/opentofu/ovhcloud/kubeconfig.yaml"
      export SRDP_PROJECT_ID="$(kubectl -n srdp get configmap srdp-oeapi -o jsonpath='{.data.project-id}')"
      export DEMO_CLIENTS_FILE="$HOME/.config/platform/ovhcloud/zitadel-service-accounts-kind.secrets"
      just testset <domein> lakehouse kubernetes
    )
    ```

    Het domein is `global.domain` uit `values-prod.yaml`.
    Een rode test houdt de opname niet tegen zolang `just prod-hr-chain` en `just prod-oeapi-check` slagen.
14. Draai de HR-keten en film hem binnen 30 minuten.

    ```bash
    just prod-hr-chain
    just demo-record-install chain
    ```

    De schedule start elke tien minuten een nieuwe run.
    Is de nieuwste run nog bezig, dan stopt de stap.
    Draai hem dan enkele minuten later opnieuw.
15. Film de antwoorden van de API en maak de video.

    ```bash
    just demo-record-install answers
    just demo-record-install finish
    ```

16. Bekijk de video en breek daarna de installatie af, zoals [de deploymentgids](../06-deployment.md#8-clean-up) beschrijft.
17. Verwijder de state-bucket, zoals [Remove the state bucket](../06-deployment.md#remove-the-state-bucket) beschrijft.
    Verwijder ook `~/.config/platform/ovhcloud-video-4.secrets`.
18. Verwijder de tijdelijke client pas als de hele installatie en de state-bucket weg zijn.
    De afbraak heeft de keys van deze client nodig.

    ```bash
    just kafka-spike-access-destroy
    ```

    Verwijder daarna ook `secrets.sh` en `backend.hcl` uit deze werkkopie.

Doe de stappen 16, 17 en 18 ook als de opname is mislukt, want het cluster kost geld zolang het bestaat.

Na een afbraak begint een nieuwe opname weer bij stap 1.
De eerste scène is dan weer `empty`.
Een tweede `prod-apply` overschrijft de log van de eerste.
Een `retake` van `cluster` toont dan het aantal en de duur van de laatste.

### Controles per scène

| Scène | Controle |
|---|---|
| Lege lijst | `prod-state-list` geeft geen enkele regel. |
| Installatie | `prod-apply` startte na het begin van de opname, eindigde met exitcode 0 en maakte minstens één onderdeel. De duur komt uit `.start` en `.end`. |
| Servers | Er is minstens één server, en elke server is `Ready`. |
| Onderdelen | `srdp-zitadel`, `srdp-dagster-webserver` en `api` hebben een pod die gereed is. |
| Login | Het veld voor de naam verschijnt en is leeg. |
| Startpagina | Na het inloggen verschijnt minstens één kaart. |
| Run | De nieuwste `chain_job` slaagde en eindigde hooguit 30 minuten geleden, en zijn rij toont `Success`. |
| Antwoorden | De codes zijn precies 401, 403 en 200. |

De laatste regel van de scène met de onderdelen telt de pods die niet gereed zijn.
De opname stopt daar niet op.
De beheerder beslist of de stap een `retake` nodig heeft.

Geen controle toetst de volgende uitspraken uit het beeld en de ondertitels.

- Het cluster draait bij OVHcloud, in de regio van de titelpagina.
- Alle gegevens zijn fictief.
- Eén commando maakt de onderdelen in de cloud.
- Het platform kwam na het cluster.
- Elk onderdeel draait apart.
- De startpagina opent de onderdelen.
- De keten verwerkt de HR-gegevens, en de API geeft die gegevens.

Een lege lijst zegt niets over andere onderdelen in hetzelfde project.
De video zegt niet of de schedule of de beheerder de getoonde run startte.

### Wat afwijkt van de live installatie

- De scènes met een commando tonen een nagemaakte terminalpagina met een deel van de echte uitvoer.
  De tabel met servers toont een nummer in plaats van de naam.
- De tabel met pods toont hooguit tien regels.
- Het wachten op `prod-apply` is geknipt, en de ondertitel noemt de echte duur.
- Het invullen van de naam en het wachtwoord is geknipt.
- De aanmaak van de Secrets, de Helm-installatie en de inrichting van Zitadel komen niet in beeld.

### Opnames

| Omgeving | Commit | Datum | Duur | Bestandsnaam |
|---|---|---|---|---|
| OVHcloud, regio `GRA11`, Kubernetes 1.36.6, chart `0.1.0-rc.9` | `8e08aa47` | 2026-12-25 | 108,6 s | `video-4-installatie-ovhcloud.webm` en `.srt` |

Dit was een verse installatie.
`prod-apply` duurde 396 seconden en maakte 12 onderdelen.
De omgeving is op 2026-12-25 afgebroken, met de state-bucket en de tijdelijke client.
De testset met profiel `lakehouse` was de eerste keer rood op `test_step_2_mutate`, omdat één aanroep van de GraphQL-API van Dagster mislukte.
De oorzaak is niet bekend, want de set bewaart de fouttekst van zo'n aanroep niet.
De tweede keer slaagden alle 14 controles.

![Begin, midden en einde van video 4](images/video-4.jpg)

## Video 5: managed Kafka met een upgrade

Het bestand heet `video-5-managed-kafka`.
De video toont de Kafka-dienst van OVHcloud met drie brokers.
Hij volgt één wijziging uit een bron-Postgres tot het bericht op Kafka.
Daarna krijgt de dienst een nieuwere versie terwijl een testprogramma berichten stuurt.
De video eindigt met de telling van die berichten.

### Voorwaarden

- `~/.config/platform/ovhcloud-kafka-spike.secrets` bestaat, zoals voor de [spike van managed Kafka](../research/2026-12-23-managed-kafka-ovhcloud.md).
  De opname weigert te starten zonder dit bestand, want de scan zoekt de waarden eruit.
- `uv`, `just`, `ffmpeg`, `ffprobe`, `certutil`, `git`, `tofu`, `docker`, `jq`, `curl`, `openssl` en `systemd-run` staan geïnstalleerd.
- De variabelen `DEBUG` en `PWDEBUG` zijn leeg.
- Zet `KAFKA_SPIKE_HIDE_COST=1` voor elke aanroep van `kafka-spike-apply` en `kafka-spike-run`, ook als `kafka-spike-bg` het recept start.
  Deze recepten zetten anders een bedrag in hun log.
- `SRDP_KAFKA_REGION` noemt de regio als de dienst niet meer in `RBX` draait.

### Opnemen

`kafka-spike-bg-wait` eindigt met exitcode 75 zolang het recept nog draait.
Herhaal het dan tot exitcode 0.

1. Maak de tijdelijke client.
   Stuur de uitvoer naar `/dev/null`, want het recept toont de budgetalert.

   ```bash
   just kafka-spike-access > /dev/null
   ```

2. Controleer met `just kafka-spike-availability` dat versie 4.2 en 4.3 nog te bestellen zijn.
3. Bouw de images en maak de dienst.

   ```bash
   just kafka-spike-build && KAFKA_SPIKE_HIDE_COST=1 just kafka-spike-bg kafka-spike-apply
   ```

4. Wacht tot de dienst klaar is.

   ```bash
   just kafka-spike-bg-wait kafka-spike-apply
   ```

5. Film de brokers.

   ```bash
   just demo-record-kafka managed cluster
   ```

6. Maak de wijziging in de bron en film haar.

   ```bash
   KAFKA_SPIKE_HIDE_COST=1 just kafka-spike-run local
   just demo-record-kafka managed change
   ```

7. Start de testprogramma's en film de teller.

   ```bash
   KAFKA_SPIKE_HIDE_COST=1 just kafka-spike-run probe-start
   just demo-record-kafka managed flow
   ```

   Wacht na `probe-start` een halve minuut voordat je de upgrade start.
   Het testprogramma installeert namelijk eerst zijn pakketten.
8. Start de upgrade.

   ```bash
   KAFKA_SPIKE_HIDE_COST=1 just kafka-spike-bg kafka-spike-apply kafka_version=4.3
   ```

9. Wacht tot de apply klaar is en daarna tot de upgrade klaar is.

   ```bash
   just kafka-spike-bg-wait kafka-spike-apply
   just kafka-spike-bg kafka-spike-settle 4.3
   just kafka-spike-bg-wait kafka-spike-settle
   ```

   De API kan kort `READY` melden voordat OVHcloud de eerste broker vervangt.
   `kafka-spike-settle` vraagt daarom ook een broker naar zijn versie.
10. Film de upgrade.

    ```bash
    just demo-record-kafka managed upgrade
    ```

11. Stop de testprogramma's pas na de upgrade, film de telling en maak de video.

    ```bash
    KAFKA_SPIKE_HIDE_COST=1 just kafka-spike-run probe-stop
    just demo-record-kafka managed count
    just demo-record-kafka managed finish
    ```

12. Bekijk de video en breek de dienst af.

    ```bash
    just kafka-spike-destroy
    ```

13. Verwijder de client pas als `kafka-spike-destroy` de regel `no spike resource left` toont, want de afbraak heeft haar keys nodig.

    ```bash
    just kafka-spike-access-destroy
    ```

Doe de stappen 12 en 13 ook als de opname is mislukt, want de dienst kost geld zolang hij bestaat.

Draai `kafka-spike-run local` niet zolang de testprogramma's lopen.
Zet `COMPOSE_PROJECT_NAME` op een eigen naam voor alle recepten van de opname als er op dezelfde host een testsuite kan draaien.
Een test van `kafka-spike-destroy` stopt namelijk het Compose-project `kafka-spike`.
Geef die naam ook aan `kafka-spike-destroy`, want dat recept ruimt anders het verkeerde project op.
Dat recept verwijdert aan het einde het hele Compose-project, en daarmee ook de testprogramma's.
Een nieuwe wijziging voor `change` kan dus niet tijdens de upgrade.
Een `retake` van `change` zonder nieuwe wijziging kan wel, want die stap leest alleen de log.
Film `flow` vóór `probe-stop`, want dat recept verwijdert de teller.
Film `cluster` niet opnieuw na de upgrade, want de tabel toont dan de nieuwe versie.
Na de afbraak zijn `cluster`, `flow` en `upgrade` niet meer te filmen.
`finish` werkt dan nog wel.

### Controles per scène

| Scène | Controle |
|---|---|
| Brokers | De dienst en precies drie nodes hebben in de API de status `READY`. |
| Wijziging in de bron | De nieuwste `kafka-spike-run local` startte na het begin van de opname, en Postgres meldt `UPDATE 1`. |
| Bericht | Het bericht is een update van medewerker 2, met de afdeling van diezelfde run. |
| Teller | De tweede meting ligt hoger dan de eerste, met minstens vier seconden ertussen. |
| Upgrade | Beide recepten startten na het begin van de opname en eindigden met exitcode 0. Beide versies komen uit het plan van OpenTofu. De duur loopt van het begin van `kafka-spike-apply` tot het einde van `kafka-spike-settle`. |
| Na de upgrade | De API geeft de nieuwe versie uit het plan, en drie nodes hebben de status `READY`. |
| Telling | Er is minstens één bericht verstuurd, en geen bericht is verloren, dubbel of mislukt. `probe-start` was klaar vóór de upgrade, en `probe-stop` stopte het testprogramma pas erna. |

De API geeft de versie per dienst en niet per node, dus de tabel herhaalt die versie op elke regel.

Geen controle toetst de volgende uitspraken uit het beeld en de ondertitels.

- De dienst draait in de regio van de titelpagina.
  Een test vergelijkt die regio wel met de code van OpenTofu.
- Alle gegevens zijn fictief.
- OVHcloud beheert de dienst.
- Het programma Debezium maakt het bericht.
- Het testprogramma verhoogt de teller elke seconde.

De telling gaat over de berichten die het testprogramma rechtstreeks naar Kafka stuurt.
De log van `probe-stop` heeft ook een telling `cdc` van de wijzigingen uit de bron.
De opname toont en controleert die telling niet.

### Opnames

| Omgeving | Commit | Datum | Duur | Bestandsnaam |
|---|---|---|---|---|
| OVHcloud, regio `RBX`, Kafka 4.2 naar 4.3 | `2601c092` | 2026-12-25 | 93,8 s | `video-5-managed-kafka.webm` en `.srt` |

De opname staat op de machine die opnam, in de map `20261225-120604`.
De commit is die van de titelpagina, van vóór `kafka-spike-settle`.
`kafka-spike-apply` maakte de dienst in 702 seconden.
Na `kafka_version=4.3` stopte `tofu apply` al na 41 seconden, omdat de API toen kort `READY` meldde.
De brokers draaiden op dat moment nog versie 4.2.
De hele upgrade duurde 1369 seconden, tot het einde van `kafka-spike-settle`.
Het testprogramma stuurde 14.045 berichten, en alle berichten kwamen precies één keer aan.
De omgeving en de tijdelijke client zijn op 2026-12-25 verwijderd.

![Begin, midden en einde van video 5](images/video-5.jpg)

## Video 6: Strimzi met uitval

Het bestand heet `video-6-strimzi-uitval`.
De video toont Kafka op een eigen cluster, met Strimzi als beheerprogramma.
De eerste storing verwijdert één broker, en de tweede herstart de server onder een broker.
Na elke storing toont de video de tijd tot de broker terug is en de telling van de berichten.

### Voorwaarden

De voorwaarden van [video 5](#video-5-managed-kafka-met-een-upgrade) gelden ook hier, behalve die over de regio.
De titelpagina leest de regio uit het bestand dat `kafka-profile-spike-up` schrijft.
Installeer daarnaast `kubectl` en `helm`.
Zet ook hier `COMPOSE_PROJECT_NAME` op een eigen naam, en geef die naam ook aan `kafka-profile-spike-down`.

### Opnemen

Ook hier eindigt `kafka-spike-bg-wait` met exitcode 75 zolang het recept nog draait.
Herhaal het dan tot exitcode 0.

1. Maak de tijdelijke client, bouw de images en maak het cluster.

   ```bash
   just kafka-spike-access > /dev/null
   just kafka-spike-build && just kafka-spike-bg kafka-profile-spike-up
   ```

2. Wacht tot het cluster klaar is.

   ```bash
   just kafka-spike-bg-wait kafka-profile-spike-up
   ```

3. Film de brokers.

   ```bash
   just demo-record-kafka strimzi cluster
   ```

4. Start de testprogramma's en film de teller.

   ```bash
   KAFKA_SPIKE_HIDE_COST=1 just kafka-spike-run probe-start
   just demo-record-kafka strimzi flow
   ```

   Film `flow` vóór `probe-stop`, want dat recept verwijdert de teller.
5. Wacht tot `probe-start` minstens een halve minuut klaar is.
   Het testprogramma installeert namelijk eerst zijn pakketten.
6. Start de eerste storing en meteen daarna de opname.

   ```bash
   just kafka-spike-bg kafka-profile-spike-fault broker && just demo-record-kafka strimzi broker
   ```

   De broker is na ongeveer een halve minuut terug, dus wacht niet tussen beide recepten.
   De opname bewaart de tabel met de broker die niet gereed is.
   Daarna wacht ze hooguit 20 minuten op het einde van het recept.
7. Stop de testprogramma's en film de telling.

   ```bash
   KAFKA_SPIKE_HIDE_COST=1 just kafka-spike-run probe-stop
   just demo-record-kafka strimzi broker_count
   ```

8. Start de testprogramma's opnieuw voor de tweede storing.

   ```bash
   KAFKA_SPIKE_HIDE_COST=1 just kafka-spike-run probe-start
   ```

9. Wacht weer minstens een halve minuut.
10. Start de tweede storing en meteen daarna de opname.

    ```bash
    just kafka-spike-bg kafka-profile-spike-fault node && just demo-record-kafka strimzi node
    ```

11. Stop de testprogramma's en film de telling.

    ```bash
    KAFKA_SPIKE_HIDE_COST=1 just kafka-spike-run probe-stop
    just demo-record-kafka strimzi node_count
    ```

12. Maak de video.

    ```bash
    just demo-record-kafka strimzi finish
    ```

13. Bekijk de video en breek het cluster af.

    ```bash
    just kafka-spike-bg kafka-profile-spike-down
    ```

14. Wacht tot de afbraak klaar is.

    ```bash
    just kafka-spike-bg-wait kafka-profile-spike-down
    ```

15. Verwijder de client pas als het vorige recept de regel `no spike resource left` toont, want de afbraak heeft haar keys nodig.

    ```bash
    just kafka-spike-access-destroy
    ```

Doe de stappen 13 tot en met 15 ook als de opname is mislukt, want het cluster kost geld zolang het bestaat.

Film elke telling voordat de volgende storing begint, want die overschrijft de log van de vorige.

### Een storing opnieuw filmen

Een nieuwe poging van `broker` of `node` vraagt altijd een nieuwe storing.
Een nieuwe storing vraagt ook altijd een nieuwe telling.
Anders hoort de telling in de video bij een andere storing, en `finish` merkt dat niet.
De voorbeelden gaan over `broker`, en voor `node` zijn de stappen gelijk.

Kijk eerst onder `segments` in `manifest.json` welke stappen al gefilmd zijn.
Zet `retake` achter de opname van een stap die daar staat, ook als de testprogramma's nog lopen.
Laat `retake` weg bij een stap die daar niet staat.
De opname weigert een verkeerde keuze pas als de storing al is gestart, en die storing is dan voor niets.

Kijk daarna of de testprogramma's nog lopen.
Ze lopen nog als `probe-stop` na de laatste `probe-start` niet is gedraaid.
Sla `probe-start` dan over, want dat recept weigert een tweede start.

1. Wacht tot de vorige storing voorbij is.

   ```bash
   just kafka-spike-bg-wait kafka-profile-spike-fault
   ```

2. Start de testprogramma's als ze niet meer lopen, en wacht daarna een halve minuut.

   ```bash
   KAFKA_SPIKE_HIDE_COST=1 just kafka-spike-run probe-start
   ```

3. Start de storing met de opname.
   Gebruik dit commando als `broker` nog niet gefilmd is.

   ```bash
   just kafka-spike-bg kafka-profile-spike-fault broker && just demo-record-kafka strimzi broker
   ```

   Gebruik dit commando als `broker` al gefilmd is.

   ```bash
   just kafka-spike-bg kafka-profile-spike-fault broker && just demo-record-kafka strimzi broker retake
   ```

4. Stop de testprogramma's.

   ```bash
   KAFKA_SPIKE_HIDE_COST=1 just kafka-spike-run probe-stop
   ```

5. Film de telling, met `retake` als `broker_count` al gefilmd is.

   ```bash
   just demo-record-kafka strimzi broker_count
   ```

### Controles per scène

| Scène | Controle |
|---|---|
| Brokers | Er zijn precies drie brokers, en elke broker is `Ready`. |
| Teller | De tweede meting ligt hoger dan de eerste, met minstens vier seconden ertussen. |
| Storing | Kubernetes meldde dat de getroffen broker niet gereed was, of dat zijn pod even weg was. Dat moment ligt in de log tussen de start van de storing en de regel `Ready after`. |
| Herstel | Het recept startte na het begin van de opname en eindigde met exitcode 0. De log is van de soort storing van deze stap, en noemt dezelfde broker als gereed. |
| Telling | Er is minstens één bericht verstuurd, en geen bericht is verloren, dubbel of mislukt. `probe-start` was klaar vóór de storing, en `probe-stop` stopte het testprogramma pas na het einde van het recept. |

Geen controle toetst de volgende uitspraken uit het beeld en de ondertitels.

- Het cluster draait bij OVHcloud, in de regio van de titelpagina.
- Alle gegevens zijn fictief.
- Strimzi beheert de brokers.
- Het testprogramma verhoogt de teller elke seconde.

Ook hier toont en controleert de opname de telling `cdc` niet.

### Opnames

| Omgeving | Commit | Datum | Duur | Bestandsnaam |
|---|---|---|---|---|
| OVHcloud, regio `GRA11`, Kubernetes 1.36.6, Strimzi 1.4.0, Kafka 4.3.2 | `3bd34fbf` | 2026-12-25 | 106,6 s | `video-6-strimzi-uitval.webm` en `.srt` |

De opname staat op de machine die opnam, in de map `20261225-133942`.
Na het verwijderen van broker 0 was die broker na 35 seconden terug.
Het testprogramma stuurde rond die storing 1.012 berichten.
Na de herstart van de server onder broker 0 was die broker na 69 seconden terug.
Rond die storing stuurde het testprogramma 1.331 berichten.
Alle berichten kwamen precies één keer aan.
De omgeving en de tijdelijke client zijn op 2026-12-25 verwijderd.

![Begin, midden en einde van video 6](images/video-6.jpg)

### Wat afwijkt van de live uitvoering

Dit geldt voor video 5 en video 6.

- De scènes met een commando tonen een nagemaakte terminalpagina met een deel van de echte uitvoer.
  De opname maakt de tabellen zelf uit de antwoorden van de API en van Kubernetes.
- De pagina's met de wijziging tonen de kern van de opdracht die het recept in een container uitvoert.
- Het wachten op de upgrade en op het herstel is geknipt.
  De ondertitels noemen de echte duur.
- De tabel met de broker die niet gereed is, komt van het moment van de storing.
  De opname filmt haar pas na het herstel.
- De versie in die tabel is na het herstel gelezen.

## Video 7: de integratielaag op dev

Het bestand heet `video-7-integratielaag`.
De video toont dat Flux de integratielaag vanuit git installeert.
Daarna krijgt een medewerker in de HR-bron een andere achternaam, en levert UC3 een nieuw CSV-bestand af.
Tot slot stuurt een testprogramma een ondertekend SOAP-bericht, en staat er een nieuw bericht op Kafka.

### Voorwaarden

- Kafka staat aan met `just padd-kafka-up dev --yes`, zoals [Kafka on dev](../06-deployment.md#kafka-on-dev) beschrijft.
- `~/.config/platform/ovhcloud-dev.secrets` bestaat, want de scan zoekt de waarden eruit.
- Beide kubeconfigs van dev staan in `~/.config/platform/`.
- De variabelen `DEBUG` en `PWDEBUG` zijn leeg.

### Opnemen

De stap `uc3` duurt tot 20 minuten, want de keten draait elke tien minuten.

1. Film de installatie.

   ```bash
   just demo-record-integration rollout
   ```

2. Wijzig de bron en film de levering.

   ```bash
   just demo-record-integration uc3
   ```

3. Stuur het SOAP-bericht en film het bericht op Kafka.

   ```bash
   just demo-record-integration soap
   ```

4. Maak de video.

   ```bash
   just demo-record-integration finish
   ```

5. Bekijk de video en zet Kafka uit.

   ```bash
   just padd-kafka-down dev
   ```

Doe stap 5 ook als de opname is mislukt, want Kafka kost geld zolang hij bestaat.

### Controles per scène

| Scène | Controle |
|---|---|
| Installatie | De Kustomization `apps` is `Ready` op een commit van git, en de HelmReleases `gravitee` en `integration` zijn `Ready`. |
| Programma's | `kafka-connect`, `uc3`, `camel-soap` en `gravitee-apim-gateway` hebben elk minstens één pod die klaar is. |
| CSV-bestand | `padd-uc3-check` eindigde met exitcode 0, en het nieuwe bestand heeft minstens twee regels. |
| SOAP-bericht | `padd-soap-send` eindigde met exitcode 0, en het bericht is hooguit 5 seconden ouder dan de Job die het bericht verstuurt. Die marge vangt een verschil tussen de klokken op. |

Geen controle toetst de volgende uitspraken uit het beeld en de ondertitels.

- Alle gegevens zijn fictief.
- Het nieuwe bestand komt door de gewijzigde achternaam, zoals de slotpagina en de laatste ondertitel zeggen.
- De vier programma's vormen samen de keten.
- Het SOAP-bericht is ondertekend, en het nieuwe bericht op Kafka komt van dat bericht.

### Opnames

| Omgeving | Commit | Datum | Duur | Bestandsnaam |
|---|---|---|---|---|
| OVHcloud dev, chart `0.1.0-rc.9` | `a78b2079` | 2026-12-25 | 61,7 s | `video-7-integratielaag.webm` en `.srt` |
| OVHcloud dev na de upgrade met de nieuwe topics (#462), chart `0.1.0-rc.24` | `be05e3bf` | 2027-01-02 | 61,8 s | `video-7-integratielaag.webm` en `.srt` |

De opnames staan op de machine die opnam, in de mappen `20261225-093747` en `20270102-100923`.
De opnamecode stond op 25 december nog niet in een commit.
In beide opnames is de stap `soap` gefilmd vóór de stap `uc3`, terwijl de video ze andersom toont.
De afbeelding hieronder komt uit de opname van 2 januari 2027.

![Begin, midden en einde van video 7](images/video-7.jpg)

## Video 8: dev afbreken via Atlantis

Het bestand heet `video-8-destroy-via-atlantis`.
De video toont eerst het draaiende dev, met de Entra-login, de startpagina en een antwoord van de API.
Daarna toont hij de destroy-PR met het bestand `DESTROY`, het plan van Atlantis en de uitkomst van `atlantis apply`.

### Voorwaarden

- Dev draait nog volledig bij de stap `before`.
- `~/.config/platform/entra-user.secrets` bestaat met mode 600, en het account voldoet aan de voorwaarden van [video 2](#video-2-het-platform-bij-ovhcloud-gebruiken).
- `gh` is ingelogd en mag de repository lezen.
- De stap `cluster` vraagt een open Kubernetes-API en `~/.config/platform/kubeconfig-padc-dev.yaml`.
  Zet `SRDP_KUBECONFIG` als het bestand ergens anders staat.
- `uv`, `just`, `ffmpeg`, `ffprobe`, `certutil`, `git` en `gh` staan geïnstalleerd, en `kubectl` voor de stap `cluster`.
- De variabelen `DEBUG` en `PWDEBUG` zijn leeg.
- Het recept leest de hostnaam uit `padc_zone` in de `Justfile`.
  Film elke stap daarom vanaf een werkkopie waarin `padc_zone` nog de zone van het draaiende dev is.

### Opnemen

De opname wijzigt niets.
In de voorbeelden is `<pr>` het nummer van de destroy-PR.

1. Film het draaiende dev, vóór elke afbraakstap.

   ```bash
   just demo-record-destroy before
   ```

2. Film de servers als de Kubernetes-API open is.
   Deze stap is optioneel.

   ```bash
   just demo-record-destroy cluster
   ```

3. Volg [Destroy through Atlantis](../06-deployment.md#destroy-through-atlantis) tot het plan in de destroy-PR staat.
4. Film het bestand en het plan.

   ```bash
   just demo-record-destroy plan <pr>
   ```

5. Lees het plan en geef het commando `atlantis apply -d deploy/opentofu/ovhcloud/lakehouse/envs/dev` in een comment.
6. Wacht op het antwoord van Atlantis en film de uitkomst.

   ```bash
   just demo-record-destroy apply <pr>
   ```

7. Film dat het adres van de startpagina niet meer bestaat.
   Deze stap is optioneel.

   ```bash
   just demo-record-destroy gone <pr>
   ```

8. Maak de video en bekijk hem.

   ```bash
   just demo-record-destroy finish
   ```

Stopte Atlantis met een fout, en heb je de resterende onderdelen met de hand verwijderd?
Geef de stappen `apply` en `gone` dan het aantal van die onderdelen als vierde argument.
Zonder dat aantal weigeren beide stappen een mislukte apply, en met dat aantal weigeren ze een geslaagde.

```bash
just demo-record-destroy apply <pr> "" <aantal>
just demo-record-destroy gone <pr> "" <aantal>
```

Zet `retake` op de plaats van het lege argument om zo'n stap opnieuw te filmen.
Draai `gone` pas als de laatste onderdelen weg zijn.

Film een stap opnieuw met `retake` als derde argument, zoals `just demo-record-destroy plan <pr> retake`.
De stappen `before` en `cluster` hebben geen nummer, dus geef daar een leeg tweede argument.

```bash
just demo-record-destroy before "" retake
```

Een `retake` van `before` of `cluster` kan niet meer nadat dev is afgebroken.
Een `retake` van `plan` kan niet meer als er na de apply een mislukt plan in de pull request staat.

### Controles per scène

| Scène | Controle |
|---|---|
| Login, startpagina en API | Dezelfde controles als bij video 2. |
| Servers | Het cluster heeft minstens één node, en elke node is `Ready`. De tabel toont een nummer in plaats van de naam. |
| Bestand | De pull request voegt alleen `DESTROY` van dev toe, en is geopend na de start van de opname. |
| Plan | Het nieuwste antwoord op een plan gaat alleen over dev, bevat geen fout en noemt 0 toevoegingen, 0 wijzigingen en minstens 1 verwijdering. Het aantal in de ondertitel komt uit dat antwoord. |
| Geslaagde apply | Hetzelfde als bij video 3, en het laatste plan vóór dat antwoord is het destroy-plan. |
| Gestopte apply | Het nieuwste antwoord op een apply gaat alleen over dev en bevat `Apply Error` en `padc-run: apply of dev failed`. Het totaal in de ondertitel komt uit het destroy-plan ervoor, en dat is groter dan het opgegeven aantal. |
| Adres weg | De controle van de apply slaagt, en de browser meldt `ERR_NAME_NOT_RESOLVED`. |

Van de twee antwoorden van Atlantis blijft alleen de gecontroleerde regel op de pagina staan.
De opname haalt de rest van de comment weg, want daar kunnen project-ID's, IP-adressen of URN's in staan.

Geen controle toetst de volgende uitspraken uit het beeld en de ondertitels.

- Alle gegevens zijn fictief.
- Het platform draait op de getoonde servers.
- De ontwikkelomgeving is afgebroken, zoals de slotpagina zegt.
  Na een geslaagde apply volgt dat uit het antwoord van Atlantis.
- Na een gestopte apply bleef het opgegeven aantal onderdelen over, en dat is met de hand verwijderd.
  Atlantis noemt alleen de fout, dus controleer dat aantal zelf in de state.
- Het adres verdwijnt door de destroy.
  `just padc-down dev` verwijdert de DNS-records al vóór de destroy.

De scène met het commando toont de openbare GitHub-naam van wie het commando geeft.

### Opnames

| Omgeving | Commit | Datum | Duur | Bestandsnaam |
|---|---|---|---|---|
| OVHcloud dev, chart `0.1.0-rc.14` | `dd38446a`, laatste vier scènes `6edf6516` | 2026-12-27 | 116,9 s | `video-8-destroy-via-atlantis.webm` en `.srt` |

![Begin, midden en einde van video 8](images/video-8.jpg)

In deze opname stopte de apply van Atlantis met een fout nadat 47 van de 50 onderdelen weg waren.
De laatste drie zijn met de hand verwijderd, en de video zegt dat.

## Opname van het uitloggen

Deze korte video toont dat uitloggen de sessie beëindigt, met het account `demo-viewer`.
Een kopie van de cookie opent de startpagina vóór het uitloggen, en daarna niet meer.
De opname komt uit een eenmalig script dat niet in de repository staat.
De startpagina staat in beeld iets lager dan in het echt, zodat het AI-label de knop *Uitloggen* niet bedekt.

| Omgeving | Commit | Datum | Duur | Bestandsnaam |
|---|---|---|---|---|
| OVHcloud dev, chart `0.1.0-rc.25` | `14348eb6` | 2027-01-02 | 32,2 s | `uitloggen-dev-rc25.webm` en `.srt` |

De opname staat op de machine die opnam, in de map `20270102-105739`.

![Begin, midden en einde van de video over uitloggen](images/uitloggen-dev.jpg)

## De video van de hersteltest

Deze video toont het platform vóór het verlies en na het herstel uit een back-up.
De bestandsnaam is `hersteltest-platform`.
Je neemt hem op met `just restore-test-film before` en `just restore-test-film after`.
[Het runbook van de hersteltest](../06-deployment.md#film-the-test) zegt wanneer elk recept kan draaien.

De commando's in beeld staan op een nagemaakte terminalpagina.
De opname voert die commando's niet uit.
De uitvoer komt uit de bestanden van de test, en bij de API uit een echt antwoord van de API.
Op de pagina van het verlies komt alleen de duur uit die bestanden, en de andere regels zijn vaste tekst.

| Deel | Scène | Controle |
|---|---|---|
| vóór | titel | geen |
| vóór | login | een bezoeker zonder sessie krijgt de loginpagina met een leeg veld |
| vóór | run | Dagster heeft een geslaagde run van de HR-keten |
| vóór | API | een account zonder rol krijgt 403, en een account met de rol `hr-reader` krijgt 200 met medewerkers |
| vóór | rijen | geen, de aantallen komen uit het bestand van de back-up |
| na | verlies | de test heeft het begin en het einde van het opruimen vastgelegd |
| na | herstel | de test heeft het begin en het einde van elke herstelstap vastgelegd |
| na | rijen | elke tabel in het bestand van de controle heeft dezelfde rijen en checksum als bij de back-up, en elke laag heeft rijen |
| na | login | een bezoeker zonder sessie krijgt de loginpagina met een leeg veld |
| na | run | de laatste geslaagde run van de HR-keten eindigde na het herstel |
| na | API | dezelfde controle als vóór het verlies |
| na | slot | geen |

Vóór elk deel logt de opname buiten beeld in met de testgebruiker, en stopt als dat mislukt.
Na de laatste scène van het deel vóór het verlies meet de opname elk filmbestand.
Zij stopt als een bestand geen video is of korter duurt dan zijn ondertitels, en laat een eerder deel dan staan.
Bij het samenvoegen meet de opname de bestanden van beide delen op dezelfde manier.

De ondertitels en de pagina's in beeld bevatten ook uitspraken zonder controle:

- De data is fictief.
- Het platform draait bij OVHcloud.
- De back-up staat buiten het cluster en bleef bewaard.
- Het wachtwoord is hetzelfde als vóór het verlies.
- Het hele platform is terug uit een back-up buiten het cluster, zoals de ondertitel van het slot zegt.
- De slotpagina zegt dat het platform is hersteld vanaf een back-up buiten het cluster.

### Opnames van de hersteltest

| Omgeving | Commit | Datum | Duur | Bestandsnaam |
|---|---|---|---|---|
| OVHcloud, chart `0.1.0-rc.10` | `7d9a7ef8` | 2026-12-25 | 99,0 s | `hersteltest-platform.webm` en `.srt` |

De opname is gemaakt vóór `just restore-test-down`.
Alle 17 ondertitels vallen binnen de grenzen.

![Begin, midden en einde van de video van de hersteltest](images/hersteltest.jpg)
