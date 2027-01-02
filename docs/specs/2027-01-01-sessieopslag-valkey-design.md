# Ontwerp: uitloggen beëindigt de sessie, met Valkey als sessieopslag

Status: goedgekeurd door de maintainer op 2027-01-01, na een geslaagde proef.
Het [bouwplan](2027-01-01-sessieopslag-valkey-plan.md) verdeelt het werk in taken.
Regelnummers ontbreken bewust, omdat de bestanden nog wijzigen.

## 1. Doel en waarom

Wie uitlogt, hoort overal in die browser uitgelogd te zijn.
Nu staat de hele sessie van oauth2-proxy versleuteld in de cookie, en `/oauth2/sign_out` wist alleen die cookie in de browser.
[Wie kan inloggen](../security.md) en [Hoe lang toegang blijft](../reference/zitadel-entra.md#hoe-lang-toegang-blijft) beschrijven dat gedrag.
De sessie bij Zitadel loopt na het uitloggen door, en het platform heeft geen uitlogknop.

Na dit werk staat in de cookie alleen een verwijzing naar een sessie in Valkey.
Uitloggen verwijdert die sessie en beëindigt ook de sessie bij Zitadel.

## 2. Afbakening

### 2.1 Doelen

- Na uitloggen weigert het platform elke kopie van de oude cookie.
- Na uitloggen vraagt Zitadel bij het volgende bezoek weer om een login.
- De startpagina heeft een knop *Uitloggen*.
- Wie niet uitlogt, merkt niets: de sessie blijft 12 uur geldig, zoals nu.
- Compose en de Helm-chart krijgen hetzelfde gedrag.

### 2.2 Buiten dit ontwerp

- Het toegangstoken zelf. Een token dat iemand van `/token` kopieerde, blijft als Bearer-token geldig tot het verloopt, standaard 12 uur na uitgifte.
- Een sessie direct beëindigen als een beheerder het account in Zitadel deactiveert. Die sessie loopt tot het einde van de 12 uur.
- De sessies van OpenMetadata, Grafana en de console van Zitadel, voor zover die een eigen sessie bijhouden.
- Uitloggen op andere apparaten of in andere browsers.
- Een bericht of een dashboardpaneel bij een mislukte afmelding. Dat hoort bij #726.

### 2.3 Wat dit werk mislukt maakt

- Gebruikers moeten vaker inloggen dan nu, zonder dat ze uitlogden.
- Een storing van Valkey geeft toegang in plaats van een weigering.
- Een ID-token of het wachtwoord van Valkey staat leesbaar in Loki.

## 3. Aanpakken

De maintainer koos op 2027-01-01 voor B, met Valkey, en met A als terugval.

| Aanpak | Voordeel | Nadeel |
|---|---|---|
| A. Uitloggen bij Zitadel via de browser | Standaardroute van OIDC. De browser raakt ook zijn cookie van Zitadel kwijt. | Het terugkeeradres moet in Zitadel staan, dus bestaande omgevingen draaien het OIDC-recept opnieuw. Het ID-token staat even in de URL van de browser. |
| **B. oauth2-proxy meldt af bij Zitadel, met `backend-logout-url`** | Geen token in de browser en geen terugkeeradres. Elke weg naar `/oauth2/sign_out` logt volledig uit. | De gebruiker ziet niet dat de afmelding bij Zitadel mislukte. |
| Alleen Valkey, zonder afmelding bij Zitadel | Minste werk. | Viel af, omdat de browser bij het volgende bezoek zonder wachtwoord weer binnenkomt. |

Een kortere sessie van 1 uur is ook besproken.
Die dekt ook een gedeactiveerd account, maar stopt een sessie na het uitloggen niet direct.
De sessieduur blijft daarom 12 uur.

Valkey kreeg de voorkeur boven Redis door de BSD-licentie, het beheer door de Linux Foundation en de beheerde dienst van OVHcloud.
De documentatie van oauth2-proxy noemt alleen Redis, en de proef laat zien dat Valkey werkt.

## 4. Ontwerp

### 4.1 Uitloggen

```text
Startpagina: [Uitloggen]
   -> /oauth2/sign_out
        1. oauth2-proxy roept end_session van Zitadel aan met het ID-token
        2. oauth2-proxy verwijdert de sessie uit Valkey en de cookie uit de browser
        3. de browser gaat naar de startpagina, en die vraagt een login
```

Zitadel toont daarna een accountkeuze.
Een klik op het account vraagt het wachtwoord.

- `backend-logout-url` wordt `https://auth.<domein>/oidc/v1/end_session?id_token_hint={id_token}`.
- Zitadel stuurt na een geslaagde afmelding door naar `/logout/done`, en die pagina bestaat in onze opzet niet. oauth2-proxy logt dan een fout met code 404, ook al lukte het. Traefik krijgt daarom een route voor een GET van `/logout/done` op `auth.<domein>` naar de bestaande pagina `/ui/v2/login/logout/done`.
- De knop staat rechtsboven in de kop van de startpagina. De andere pagina's zijn grotendeels van externe programma's en krijgen geen knop.
- Zitadel 4.23.2 beëindigt volgens zijn broncode een sessie van Login V2 op basis van het ID-token alleen, zonder cookie. De proef bevestigt dat.

### 4.2 Valkey

- Eén container in Compose en één pod in de chart, met het officiële image `docker.io/valkey/valkey:9.2.2-alpine`, vastgepind op digest. De proef gebruikte `dhi.io/valkey`, maar dat vraagt een login die de meeste clusters niet hebben, en zonder Valkey start de login niet. Het officiële image startte in een losse container ook zonder rootrechten, zonder capabilities en met een alleen-lezen bestandssysteem.
- Geen opslag en geen back-up. Na een herstart van Valkey zijn alle sessies weg en gaat elke browser opnieuw langs Zitadel. Zolang de sessie bij Zitadel loopt, kan dat zonder wachtwoord.
- Een limiet van 64 MB op de data, met `volatile-ttl`. Bij een volle opslag vervalt de sessie die het eerst afloopt.
- Een eigen wachtwoord in het Secret `srdp-valkey`, sleutel `password`, via `deploy/secrets.toml`.
- In Compose een eigen intern netwerk met alleen oauth2-proxy en Valkey. In de chart een NetworkPolicy die alleen oauth2-proxy toelaat, volgens de opzet van #677. Notebooks en andere apps bereiken Valkey dus niet.
- Op OVHcloud draait dezelfde pod. De beheerde dienst kost geld en netwerkwerk voor gegevens die verloren mogen gaan.

oauth2-proxy versleutelt elke sessie in Valkey met een sleutel die alleen in de cookie staat.
Wie Valkey leest, heeft dus nog geen bruikbare sessie.

### 4.3 Als er iets uitvalt

| Situatie | Gedrag |
|---|---|
| Valkey is onbereikbaar | Niemand komt via de browser in de apps. Een aanroep met een Bearer-token heeft geen sessie nodig en blijft in Compose werken. In de chart controleert de readinessProbe via `/ready` ook Valkey, dus na ongeveer 40 seconden is de pod niet meer Ready. Reken daar niet op aanroepen met een Bearer-token. In één run werkten ze 90 seconden door, en in een andere liepen ze na 53 seconden op een time-out. Een start van oauth2-proxy mislukt zolang Valkey weg is. Na de terugkeer van Valkey wordt de oude cookie geweigerd en komt de browser zonder wachtwoord terug. |
| De sessie van oauth2-proxy is al weg als iemand op *Uitloggen* klikt, bijvoorbeeld na een herstart van Valkey | oauth2-proxy heeft dan geen ID-token om de sessie bij Zitadel te beëindigen. De browser komt vanzelf weer op de startpagina, en een tweede klik logt wel uit. |
| Zitadel antwoordt niet tijdens het uitloggen | Het uitloggen duurt tot 30 seconden en gaat dan verder. De sessie van oauth2-proxy stopt wel, die van Zitadel loopt door. oauth2-proxy schrijft `error while calling backend logout` in zijn log. |
| Valkey antwoordt enkele seconden niet | oauth2-proxy wist de sessie van wie in die tijd iets opent. De browser gaat daarna langs Zitadel en komt zonder wachtwoord terug, maar een half ingevuld formulier kan verloren gaan. |
| Alle sessies moeten direct stoppen | Herstart Valkey. Een nieuw cookiesecret is daarvoor niet meer nodig. |

Een mislukte afmelding staat alleen in de log van oauth2-proxy, tot #726 daar een bericht voor maakt.
De foutmelding van oauth2-proxy kan de URL met het ID-token bevatten.
Alloy maskeert `id_token_hint` al, en een test moet dat voor deze melding vastleggen.

### 4.4 Uitrol

- De eerste uitrol maakt alle bestaande cookies ongeldig, dus iedereen gaat één keer opnieuw langs Zitadel.
- Op bestaande omgevingen moet het Secret `srdp-valkey` er zijn vóór de nieuwe chart.
- Terugdraaien is de sessieopslag weer op `cookie` zetten. Ook dan gaat iedereen één keer opnieuw langs Zitadel.

### 4.5 Samenloop met ander werk

- #725 staat op `main`. #677 wijzigt ook de login in Compose en de chart en brengt de NetworkPolicies, dus de bouw begint pas als #677 op `main` staat.
- #725 beperkt het aantal inlogpogingen per adres. Na een herstart van Valkey gaan alle gebruikers tegelijk langs Zitadel, vaak vanaf één adres. Een test moet laten zien dat de limiet die golf doorlaat.

## 5. Proef

De proef draait op de demo-host, uit een aparte branch die niet wordt gemerged.

| Nr. | Vraag | Geslaagd als |
|---|---|---|
| 1 | Werkt oauth2-proxy 7.15.6 met Valkey 9? | Een login opent een app, en de cookie bevat alleen een verwijzing. |
| 2 | Stopt uitloggen een kopie van de cookie? | Dezelfde cookie geeft na het uitloggen geen toegang meer. |
| 3 | Stopt uitloggen de sessie bij Zitadel zonder cookie van de browser? | Dezelfde browser krijgt daarna een loginpagina. Zonder `backend-logout-url` komt hij vanzelf weer binnen. |
| 4 | Blijft het ID-token uit de logs? | De logs van oauth2-proxy, Traefik en Zitadel bevatten het token niet leesbaar in Loki. |
| 5 | Wat gebeurt er als Valkey stopt en weer start? | Tijdens de storing is er geen toegang. Daarna komt de browser weer binnen. |
| 6 | Hoeveel geheugen kost Valkey? | De meting staat in dit document. |

Mislukt vraag 3, dan volgt aanpak A.

### Uitslag

Gemeten op 2027-01-01 op de demo-host, met een verse uitrol op bestaande data, oauth2-proxy 7.15.6, Zitadel 4.23.2 en Valkey 9.2.2.
De login was een account met een wachtwoord.

| Nr. | Uitslag |
|---|---|
| 1 | Geslaagd. De cookie is 176 tekens en bevat alleen een verwijzing. |
| 2 | Geslaagd. De kopie gaf 200 voor het uitloggen en een verwijzing naar de login erna. |
| 3 | Geslaagd. Na het uitloggen vraagt Zitadel het wachtwoord. Ter controle is alleen de cookie van oauth2-proxy gewist, en toen kwam de browser vanzelf weer binnen. |
| 4 | Geslaagd voor het gewone uitloggen. De logs van de containers bevatten geen token, dus Loki krijgt het ook niet. Een verbindingsfout naar Zitadel is niet nagebootst. |
| 5 | Geslaagd, met een kanttekening. Bij een pauze van 15 seconden was er geen toegang, maar was ook de sessie daarna weg. De browser kwam na een herstart zonder wachtwoord terug. |
| 6 | 4,3 MB geheugen met één sessie, en in rust geen meetbare CPU. |

Met de route voor `/logout/done` logt een geslaagde afmelding niets meer.

### Uitslag van de gebouwde versie

Gemeten op 2027-01-01 op de demo-host met `just demo-host-run logout-check`, op commit `f327c4b0` en met een account met een wachtwoord.

- Alle zes controles slagen.
- Zonder `backend-logout-url` falen `password after logout` en `second click after a lost session`. De controle merkt een ontbrekende afmelding bij Zitadel dus op.
- Bij de golf kwamen 60 van de 60 browsers zonder wachtwoord terug op de startpagina, in 3,4 seconden en zonder HTTP 429. De limiet van #725 telt een stille terugkeer niet mee.
- Met 65 sessies nam het geheugen van Valkey toe van 1,37 MB naar 1,58 MB. Dat is 3,2 KB per sessie, dus er passen ongeveer 20.000 sessies in 64 MB.
- Een sessie van Entra kan groter zijn, omdat de tokens dan meer gegevens bevatten.
- De logs van oauth2-proxy, Traefik, Zitadel, de inlogpagina en Valkey bevatten geen token.

Deze uitslag gaat over Compose.

### Uitslag van de chart op kind

Gemeten op 2027-01-01 op kind, met een verse uitrol van de chart en een account met een wachtwoord.

- Alle zes controles slagen.
- Bij de golf kwamen 60 van de 60 browsers terug, in 5,2 seconden en zonder HTTP 429.
- De pod `hub` krijgt geen verbinding met `valkey:6379`.
- Loki toont de mislukte afmelding met `id_token_hint=<redacted>` en zonder token.
- Zonder Valkey is de pod van oauth2-proxy na ongeveer 40 seconden niet meer Ready. Aanroepen met een Bearer-token werkten in één run 90 seconden door, en liepen in een andere na 53 seconden op een time-out.

Daarna is een release met de chart van `main` bijgewerkt naar commit `846360e0`.

- Zonder Secret `srdp-valkey` bleven de nieuwe pods staan op `CreateContainerConfigError`. De oude pod van oauth2-proxy bleef draaien.
- Zodra het Secret bestond, startten de nieuwe pods vanzelf en slaagden alle zes controles.
- Een GET op `/logout/done` geeft de afmeldpagina, en een POST geeft 404. Dat geldt ook op de demo-host.

### Uitslag op OVHcloud dev

Gemeten op 2027-01-02 op OVHcloud dev, na een upgrade van chart `0.1.0-rc.24` naar `0.1.0-rc.25`.

- Alle zes controles van `just logout-check dev` slagen, met een account met een wachtwoord.
- Bij de golf kwamen 60 van de 60 browsers terug, in 9,2 seconden en zonder HTTP 429.
- Het Secret `srdp-valkey` stond klaar vóór de nieuwe chart. De oude pod van oauth2-proxy bleef draaien tot de nieuwe klaar was.
- De nieuwe pod van oauth2-proxy herstartte één keer, omdat Valkey nog startte.
- Met 66 sessies gebruikt Valkey 1,46 MB van de 64 MB.

De controle is daarna twee keer herhaald met het Entra-testaccount, met *Aangemeld blijven* op nee.

- De cookie is ook bij Entra 176 tekens.
- Een kopie van de cookie gaf 200 voor het uitloggen en een verwijzing naar de login erna.
- Zitadel toont na het uitloggen de loginpagina.
- Een klik op *Microsoft* opent daarna de startpagina zonder wachtwoord, want de sessie bij Microsoft loopt door.

Uitloggen sluit dus de sessie op het platform, en de sessie bij Microsoft blijft open.
Een video van het uitloggen staat in [Video's](../demo/videos.md#opname-van-het-uitloggen).

Niet getest zijn Azure en Scaleway.

## 6. Tests

- Compose en de chart zetten de sessieopslag op `redis` en hebben `backend-logout-url`.
- Alleen oauth2-proxy bereikt Valkey, en alleen oauth2-proxy en Valkey krijgen het wachtwoord.
- `/logout/done` geeft de afmeldpagina, in Compose en in de chart.
- De startpagina heeft de knop met het juiste adres.
- Alloy maskeert het ID-token in de foutmelding van de afmelding.
- Een test in de browser bewaart de cookie, logt uit en krijgt met de bewaarde cookie geen toegang.

## 7. Keuzes die aan de bouwer zijn

- De vormgeving van de knop, binnen de stijl van de startpagina.
- De limieten voor CPU en geheugen, op basis van de meting uit de proef.
