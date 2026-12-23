# Klootschiet standen diashow

Fullscreen diashow met de standen van alle teams van **De Toekomst** (senioren en junioren), voor een Raspberry Pi aan een tv.

## Hoe het werkt

- `server.py` (alleen Python 3, geen extra pakketten) haalt de standen op van nkbuitslagen.nl:
  1. Hij laadt `standen-senioren` en `standen-junioren` en leest daaruit de nonce, het seizoen en alle klassen.
  2. Per klasse doet hij een POST naar `wp-admin/admin-ajax.php` met `action=rcm_get_states_table`, die JSON teruggeeft.
  3. Hij houdt alleen de klassen waarin een team staat waarvan de naam begint met `KL_CLUB`.
- De server haalt de standen op de achtergrond elke 10 minuten op, zodat de pagina nooit hoeft te wachten. Lukt het ophalen niet, dan blijven de laatste standen staan en probeert hij het na 1 minuut opnieuw (na 5 mislukte pogingen weer elke 10 minuten).
  Dat geldt ook als alle klassen van senioren of junioren ineens weg zijn (de site is dan waarschijnlijk veranderd); pas na 7 dagen neemt hij dat over.
- De laatste standen staan ook in `cache/standings.json`, zodat er na een herstart zonder internet toch iets op de tv staat.
- Zijn de standen ouder dan 3 uur, of komen ze na een herstart nog uit `cache/`, dan staat er rechtsonder in oranje "Niet actueel".
- `web/index.html` toont eerst één dia met per team de vorige uitslag en de volgende wedstrijd, en daarna elke klasse als dia, met jullie team gemarkeerd.
- De wedstrijden komen uit het programma van elke klasse (`action=rcm_get_program_table`, zelfde nonce).
- De pijltjes ▲▼ in de stand tonen hoeveel plaatsen een team is gestegen of gezakt sinds de vorige speeldag.
  Op een speeldag verdwijnen de oude pijltjes om 09:00; ze komen per klasse terug zodra de eerste uitslag van die dag binnen is.
  De server rekent de stand van vóór de laatste speeldag terug uit het programma. Bij gelijke punten telt eerst het aantal 3-0 en 2-1;
  de echte tiebreak-regels van de bond zijn niet bekend, dus bij gelijke stand kan een pijltje een enkele keer afwijken.

Bij een nieuw seizoen of als een team promoveert of degradeert hoef je niets aan te passen: de klassen worden elke keer opnieuw van de site gelezen.

## Instellingen

| Waar | Instelling | Standaard |
|---|---|---|
| service (env) | `KL_CLUB`: begin van de teamnaam | `De Toekomst` |
| service (env) | `KL_PORT` | `8080` |
| service (env) | `KL_CACHE_SECONDS` | `600` |
| service (env) | `KL_NEWS_URL`: WordPress-API waar het nieuws vandaan komt (leeg = geen nieuws) | berichten van kvdetoekomst.nl |
| service (env) | `KL_NEWS_DAYS`: hoe oud nieuws mag zijn om in de balk te komen | `90` |
| service (env) | `KL_LOGO`: URL van het clublogo linksboven (leeg = geen logo) | logo van kvdetoekomst.nl |
| service (env) | `KL_BACKGROUND`: URL van de achtergrondfoto (leeg = geen foto) | clubhuisfoto van kvdetoekomst.nl |
| URL in `kiosk.sh` | `seconds`: seconden per dia | `15` |
| URL in `kiosk.sh` | `refresh`: minuten tussen verversen | `10` |
| URL in `kiosk.sh` | `reload`: uren tussen herladen van de pagina | `6` |
| URL in `kiosk.sh` | `bannerspeed`: snelheid reclamebalk (pixels per seconde) | `120` |

Met de pijltjestoetsen ← → blader je handmatig.

## Achtergrond

Achter de standen staat de clubhuisfoto van de voorpagina van kvdetoekomst.nl, met een donkere laag erover.
Linksboven staat het clublogo van kvdetoekomst.nl.
Foto en logo zitten niet in deze repo (ze zijn van de club en de repo is openbaar): de server downloadt ze één keer en bewaart ze in `cache/`.
Kies je een andere foto of logo via `KL_BACKGROUND` of `KL_LOGO`, dan haalt de server die vanzelf op na een herstart; de oude wordt dan uit `cache/` verwijderd.

## Kleuren

De kleuren staan in `web/config.json`:

| Sleutel | Betekenis | Standaard |
|---|---|---|
| `photo` | achtergrondfoto tonen (`true`/`false`) | `true` |
| `overlay` | kleur van de laag over de foto | `#000000` |
| `overlayOpacity` | hoe dekkend die laag is: 0 = alleen foto, 1 = geen foto zichtbaar | `0.6` |
| `background` | achtergrondkleur zonder foto | `#141414` |
| `text` | tekstkleur | `#ffffff` |
| `accent` | kleur van jullie rij en de rand van de reclamebalk (Toekomst-groen) | `#007128` |
| `accentOpacity` | hoe dekkend jullie rij is | `0.75` |
| `accentText` | tekstkleur in jullie rij | `#ffffff` |
| `highlight` | lichte kleur voor het streepje voor jullie rij, de klassegroep en de bolletjes | `#77e06d` |

Lange klassen worden vanzelf passend gemaakt: de tekst wordt kleiner tot alle teams op het scherm passen.

## Reclamebalk

Onderaan loopt een balk met reclame die continu doorschuift.

### Via de reclamepagina

Op https://bulthuisrick.github.io/klootschiet-standen/ voeg je reclame toe (afbeelding, tekst, eerste en laatste dag of geen einddatum), verleng je die of gooi je die weg.
Elke wijziging gaat via een pull request: de pagina maakt die aan, wacht tot de tests groen zijn en merget dan zelf. Laat de pagina zolang open; ga je toch weg, dan gaat hij verder als je hem weer opent.

- De eerste keer vraagt de pagina om een GitHub-token met alleen toegang tot deze repo (Contents en Pull requests: read and write).
  Het blijft in de browser van dat apparaat. Wie het token heeft kan de code op de Pi aanpassen: gebruik het alleen op je eigen apparaten.
- Zonder token kan niemand iets wijzigen. Een token intrekken kan bij GitHub onder *Settings > Developer settings*.
- De pagina staat in `docs/` en wordt gepubliceerd met GitHub Pages (branch `main`, map `/docs`).

### Met de hand

De inhoud staat in `web/sponsors.json`:

```json
[
  { "text": "Bakkerij Jansen - vers brood elke dag" },
  { "logo": "logos/jansen.png", "text": "Bakkerij Jansen" },
  { "logo": "logos/garage.png", "from": "2027-01-01", "until": "2027-12-31" }
]
```

- Per sponsor geef je `text`, `logo` of allebei.
- `from` en `until` zijn de eerste en laatste dag waarop de reclame te zien is. Laat je ze weg, dan blijft de reclame altijd staan.
- Een regel met `news` toont automatisch de nieuwste berichten van kvdetoekomst.nl. `{titel}` wordt de titel van het bericht, `count` is het aantal berichten.
  Berichten ouder dan 90 dagen (`KL_NEWS_DAYS`) worden overgeslagen; is er geen recent nieuws, dan komt de `fallback`-tekst in de balk.
- Zet logo's in `web/logos/` (png, jpg of svg). Ze worden automatisch geschaald naar de hoogte van de balk.
- Wijzigingen verschijnen binnen 10 minuten vanzelf, zonder herstart.
- Is de lijst leeg (`[]`), dan verdwijnt de balk.

## Testen op je pc

```sh
python3 server.py      # Windows: py server.py
```
Open daarna http://localhost:8080

## Versie

Rechtsonder op de tv staat de versie, bijvoorbeeld `v0.4`. Die rekent git zelf uit:
de laatste tag `vX.Y` plus 0.1 voor elke pull request die daarna in `main` is gemerged (de commits binnen een PR tellen niet apart).

Een grote stap, bijvoorbeeld naar 1.0, maak je met een tag op `main`:
```sh
git switch main && git pull
git tag v1.0 && git push origin v1.0
```
De tv toont de nieuwe versie na de volgende merge (of na een herstart van de server); de PR daarna wordt `v1.1`.

## Automatische tests

```sh
python3 -m unittest discover -s tests      # Windows: py -m unittest discover -s tests
```

- `tests/test_server.py` test de server zonder internet: nkbuitslagen.nl en kvdetoekomst.nl worden nagebootst (`tests/fakesite.py`).
- `tests/test_page.py` draait `web/index.html` in headless Chrome (of Edge) tegen nepgegevens en controleert wat er op het scherm komt:
  dia's, pijltjes, tekstgrootte, reclamebalk, kleuren en het herladen na een update. Chrome spoelt de tijd door, dus minuten diashow duren een seconde.
  Staat er geen Chrome of Edge op de pc, dan worden deze tests overgeslagen (of zet `CHROME` op het pad van de browser).
- `tests/test_upload_page.py` draait de reclamepagina in headless Chrome tegen een nagebootste GitHub.
- Ook `web/config.json` en `web/sponsors.json` worden gecontroleerd, zodat een tikfout niet ongemerkt op de tv komt.
- Er is niets extra's nodig: alleen Python en een browser.

GitHub draait de tests bij elke pull request en na elke merge in `main` (zie het tabblad *Actions*). `main` is beveiligd: alleen een pull request met een groene `test` kan erin. Kijk na de merge of de tests op `main` ook groen zijn: de Pi haalt `main` altijd op.

## Installeren op de Raspberry Pi (Raspberry Pi OS met desktop)

```sh
# 1. Code ophalen (publieke repo, geen GitHub-account nodig)
cd /home/pi
git clone https://github.com/BulthuisRick/klootschiet-standen.git
cd klootschiet-standen
chmod +x *.sh

# 2. Server als service starten, plus elk kwartier automatisch updaten van GitHub
sudo cp klootschiet-standen.service klootschiet-standen-update.service klootschiet-standen-update.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now klootschiet-standen klootschiet-standen-update.timer
curl -s localhost:8080/api/standings | head -c 300   # controle

# 3. Chromium fullscreen laten starten na inloggen
mkdir -p ~/.config/autostart
cat > ~/.config/autostart/klootschiet-standen.desktop <<'EOF'
[Desktop Entry]
Type=Application
Name=Klootschiet diashow
Exec=/home/pi/klootschiet-standen/kiosk.sh
EOF
```

Zet ook in `sudo raspi-config`:
- *System Options → Boot / Auto Login → Desktop Autologin*
- *Display Options → Screen Blanking → No* (anders gaat het scherm na 10 minuten uit)

Is je gebruiker niet `pi`? Pas dan `User=` en de paden in de `.service`-bestanden en het autostart-bestand aan.

> Nieuwere Raspberry Pi OS-versies (Bookworm met labwc/Wayland) lezen `~/.config/autostart` ook. Start de diashow niet, zet dan `/home/pi/klootschiet-standen/kiosk.sh &` in `~/.config/labwc/autostart`.

Crasht Chromium, dan start `kiosk.sh` hem na 5 seconden opnieuw. Loopt alleen de pagina vast ("Aw, Snap"), dan herstart hij Chromium na ongeveer 5 minuten: de pagina meldt zich elke minuut bij de server, en `/api/page-alive` geeft een 503 als dat uitblijft.
Sluit je hem zelf af (Alt+F4), dan blijft hij dicht.
Een wijziging in `kiosk.sh` werkt pas na een herstart van de Pi.

## Automatisch updaten

`klootschiet-standen-update.timer` draait 2 minuten na opstarten en daarna elk kwartier `update.sh`:
als er op GitHub iets nieuws staat, haalt hij dat op en herstart hij de server.
De pagina controleert elke minuut of de server een nieuwe versie draait en herlaadt zich dan vanzelf, zodat ook een nieuwe `index.html` meteen op het scherm komt.
Daarnaast herlaadt de pagina zich elke 6 uur (`reload` in de URL), zodat de browser fris blijft.

Dus: code aanpassen = een branch maken, pushen, een pull request openen en die mergen zodra de tests groen zijn. Reclame aanpassen kan via de [reclamepagina](#via-de-reclamepagina). Binnen een kwartier na de merge staat het op de Pi.

> Lokale wijzigingen op de Pi worden bij een update overschreven: GitHub is leidend.

Handmatig updaten of het log bekijken:
```sh
sudo systemctl start klootschiet-standen-update
journalctl -u klootschiet-standen-update -n 20
```
