# Fonètica en un servidor Docker amb CPU

La imatge pública és `ghcr.io/borborborja/fonetica` per a Linux amd64. Cada publicació ofereix etiquetes com `v1.2.0`, `1.2.0` i `latest`. Per repetir una instal·lació, fes servir l’etiqueta de versió o el digest del fitxer `IMAGE-DIGEST.txt` de la [publicació](https://github.com/borborborja/fonetica/releases/latest).

## Primera instal·lació

Cal Docker Engine i Docker Compose amb perfils. La configuració de partida utilitza processament local en CPU i emmagatzematge temporal. No necessita GPU, base de dades ni clau d’OpenAI.

Per començar des del repositori, executa aquestes ordres.

```sh
git clone https://github.com/borborborja/fonetica.git
cd fonetica
cp .env.example .env
```

Si ja has descarregat els fitxers independents de la publicació, posa `compose.yaml` i `env.example` a la mateixa carpeta i fes `cp env.example .env`. El ZIP del codi conté `.env.example`, amb punt inicial.

Les ordres següents assumeixen que el contenidor treballa amb l’usuari i grup `1000:1000`. Adapta el propietari de les carpetes i els valors `UID` i `GID` del fitxer `.env` si són diferents. A les instal·lacions sense privilegis, comprova també el mapatge d’usuaris dels volums.

```sh
chmod 600 .env
mkdir -p data/models data/runtime
sudo chown 1000:1000 data/models data/runtime
docker compose config --quiet
docker compose pull
docker compose up -d
docker compose ps
```

Obre [Fonètica a localhost](http://localhost:8765) a l’equip que executa Docker. Tria **Català** i prem **Carrega l’exemple**. Pots escoltar la mostra i ajustar el fragment mentre el servidor prepara els models. Quan s’activi **Transcriu el fragment**, prem el botó i comprova que obtens frases, AFI i so. Repeteix la prova en castellà.

## Primera descàrrega i funcionament sense connexió

- Al primer inici cal accés a Hugging Face per descarregar el codi i els pesos de PhoneticXeus i, per defecte, els de faster-whisper. Són aproximadament **2,8 GB** en total amb `small`. Reserva espai addicional per a la imatge, la memòria cau i els àudios. El motor PyTorch original descarrega el seu propi fitxer `.pt`.
- Les revisions i les empremtes dels fitxers d’inferència estan fixades a `model_catalog.py`. Els pesos es verifiquen abans de substituir els fitxers instal·lats. Si la connexió s’interromp, s’intenta reprendre la descàrrega quan l’origen admet intervals. Els nous intents es fan amb espera progressiva.
- Després de completar la instal·lació pots posar `DOWNLOAD_MODELS=0` i recrear el servei. Si falten fitxers o canvia el model, el contenidor avisa i s’atura. Una instal·lació anterior amb el manifest i el `.pt` corresponents pot conservar el motor original amb `WHISPER_ENGINE=auto` i les descàrregues desactivades.
- Amb `WHISPER_PROVIDER=local`, la inferència utilitza els fitxers del servidor. Els models no reben el text esperat ni les correccions.

Comprova la disponibilitat amb aquestes ordres.

```sh
docker compose logs --tail=80
curl --fail http://localhost:8765/healthz
curl --fail http://localhost:8765/api/status
```

`/healthz` indica que el servidor HTTP respon. El camp `ready` de `/api/status` indica si admet tasques. Quan és fals, `ready_reason` informa del motiu i `setup` pot incloure els bytes descarregats. La primera petició encara pot haver d’esperar la càrrega dels pesos a memòria. En el perfil persistent, inicia la sessió des del navegador per consultar `/api/status`.

## Ajustos de CPU i memòria

Comença amb els valors predeterminats. En les proves d’aquesta versió s’han utilitzat límits de 4 CPU i 8 GiB per al processament en paral·lel, i de 4 CPU i 5 GiB per al mode en sèrie. Consulta les [mesures locals](https://github.com/borborborja/fonetica/blob/main/VALIDACIO.md).

| Variable del fitxer `.env` | Valor inicial | Efecte |
|---|---|---|
| `WHISPER_PROVIDER` | `local` | El text es calcula al servidor. `openai` activa l’enviament extern |
| `WHISPER_MODEL` | `small` | Model multilingüe. `base` i `tiny` ocupen menys. Els models `.en` són per a anglès |
| `WHISPER_ENGINE` | `auto` | faster-whisper amb CTranslate2 per a `tiny`, `base` i `small`. PyTorch per als altres models locals |
| `CPU_MODE` | `auto` | Detecta recursos. `serial` descarrega un model de la memòria abans de carregar l’altre. `parallel` permet simultaneïtat amb almenys dos fils locals |
| `CPU_THREADS` | `0` | Pressupost de fils d’inferència. Amb 0 es detecta la CPU disponible, fins a 12 fils. Un valor positiu permet limitar-los |
| `MODEL_KEEPALIVE_SECONDS` | `900` | Segons sense ús abans d’alliberar cada model. 0 evita mantenir-lo entre tasques |
| `MODEL_PRELOAD` | `1` | Carrega els models locals en segon pla quan es poden mantenir a memòria. Posa 0 per iniciar la càrrega amb la primera petició |
| `DOWNLOAD_MODELS` | `1` | Permet preparar automàticament els models que faltin |

En mode automàtic, el servidor considera l’afinitat de CPU, la quota de cgroup v2, la memòria disponible i el límit de memòria del contenidor. Amb faster-whisper activa el paral·lelisme a partir de quatre fils i 6 GiB detectats. Amb PyTorch original els llindars de memòria són superiors. Són criteris de planificació. El consum real depèn també de l’àudio, de les sessions i de la resta del servidor.

Si el servidor es queda sense memòria, prova `CPU_MODE=serial`, redueix els fragments o fes servir el model multilingüe `base`. Canviar el model o el motor pot canviar el text, l’alineació i l’escriptura assistida. Per conservar PyTorch selecciona `WHISPER_ENGINE=original`. L’opció explícita `faster-whisper` admet els tres models multilingües petits de la taula.

El servidor atén una transcripció cada vegada. Els dos models d’una mateixa tasca poden compartir CPU. S’admeten quatre tasques en espera i dues càrregues d’àudio simultànies. El mode temporal limita cada sessió a dues tasques actives. Una petició d’OpenAI no es repeteix automàticament si falla.

## Activar o desactivar els assistents

Per desactivar WebMCP i el connector extern a qualsevol dels dos perfils, afegeix `MCP_ENABLED=0` al fitxer `.env`. Utilitza el `compose.yaml` de la versió 1.2.0 o posterior. Si tens un Compose propi, inclou `MCP_ENABLED: "${MCP_ENABLED-1}"` a l’entorn del servei. **Exporta les sessions temporals abans del canvi**, aplica’l amb `docker compose up -d` i recarrega les pestanyes. El camp `mcp_enabled` de `/api/status` ha de valer `false`.

El valor inicial `MCP_ENABLED=1` permet oferir el control **Assistents**. Per compartir dades via WebMCP cal autoritzar cada selecció al navegador. L’ús manual de l’aplicació i l’API ordinària continuen disponibles amb tots dos valors.

La imatge de CPU incorpora WebMCP. El connector MCP per a fitxers s’instal·la per separat a l’equip del client i només admet Whisper local. El contenidor no obre ports addicionals. Consulta la [guia d’assistents](ASSISTENTS.md) abans d’habilitar l’accés a dades sensibles.

## Accés i privacitat

L’adreça inicial és local a l’equip que executa Docker. Per a accés remot situa el servei darrere d’un proxy HTTPS amb control d’accés. Fes coincidir `PUBLIC_URL` amb l’origen exacte que obrirà el navegador, amb esquema, domini i port quan calgui. No hi afegeixis cap ruta. Si el proxy corre al mateix host, pots mantenir `BIND_ADDRESS=127.0.0.1`.

```dotenv
BIND_ADDRESS=127.0.0.1
PORT=8765
PUBLIC_URL=https://fonetica.example.org
```

Revisa els límits de mida i temps del proxy abans de carregar fitxers grans. Evita registrar els noms dels fitxers o cossos de peticions. [El micròfon del navegador](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia) necessita un context segur, habitualment HTTPS o localhost. En un navegador sense micròfon continua disponible la càrrega de fitxers.

**El perfil temporal no demana identificació.** Qui pugui accedir al servei pot consumir CPU i, si has activat OpenAI, generar despesa. Canviar `PUBLIC_URL` serveix per validar l’origen de les peticions. Controla l’accés també a nivell de xarxa.

| Dada | Perfil temporal | Perfil persistent |
|---|---|---|
| Accés i historial | Sessió separada per navegador | Un compte compartit protegit |
| Àudios, previsualitzacions, revisions, puntuacions i registres | `/sessions` en tmpfs | `DATA_DIR/sessions` |
| Models | `DATA_DIR/models` | `DATA_DIR/models` |
| Memòria cau de les biblioteques | `DATA_DIR/runtime` | `DATA_DIR/runtime` |
| Si es recrea el contenidor | S’eliminen les sessions | Es mantenen les sessions |

En mode temporal, **Acaba i elimina** esborra les dades d’aquell navegador al servidor. Atura abans les tasques en curs o espera que acabin. La neteja automàtica comprova la inactivitat aproximadament cada 30 segons, protegeix la feina en curs i compta des de l’última petició o finalització d’una tasca. `EPHEMERAL_TTL_SECONDS` val 3600 i té un mínim de 60. Tancar la pestanya no esborra la sessió immediatament.

El límit inicial de `EPHEMERAL_TMPFS_SIZE` és 4 GiB compartits entre sessions. Els fitxers consumeixen RAM i [poden passar a l’espai d’intercanvi](https://docs.docker.com/engine/storage/tmpfs/). Hi ha un límit de 2 GiB d’originals per sessió temporal i 1 GB per fitxer. El volum conserva la protecció `noexec`. La còpia de la biblioteca d’eSpeak es carrega en un procés separat quan el directori temporal té aquesta protecció.

## Activar el perfil persistent

Exporta les sessions temporals que vulguis conservar i atura el servei abans de canviar de perfil. Genera una clau aleatòria en un terminal privat.

```sh
docker compose down
mkdir -p data/sessions
sudo chown 1000:1000 data/sessions
openssl rand -hex 32
```

Ajusta el propietari segons el teu servidor i edita `.env`. Substitueix completament els marcadors entre angles.

```dotenv
COMPOSE_PROFILES=persistent
APP_USERNAME=professional
APP_PASSWORD='<contrasenya única de 12 caràcters o més>'
APP_SECRET_KEY='<clau aleatòria generada amb openssl>'
```

```sh
docker compose up -d
```

Activa un sol perfil. Les persones que fan servir el mateix compte veuen les mateixes sessions. **Tanca la sessió** conserva les dades al servidor. Per fer una còpia de seguretat, atura el servei, copia `DATA_DIR/sessions` i protegeix la còpia. Canviar a temporal manté intacta la carpeta persistent.

## Whisper en línia, opcional

```dotenv
WHISPER_PROVIDER=openai
OPENAI_API_KEY='<clau del servidor>'
OPENAI_TRANSCRIPTION_MODEL=whisper-1
```

La clau queda al servidor. Els blocs de la selecció s’envien a OpenAI per obtenir paraules i marques de temps. La política de conservació del proveïdor i els costos de les peticions ja enviades són independents de la cancel·lació i de l’eliminació local. PhoneticXeus continua al servidor.

Aquest flux utilitza les [marques de temps de paraula](https://developers.openai.com/api/docs/guides/speech-to-text) de `whisper-1`. OpenAI [n’ha anunciat la retirada per al 26 de febrer de 2027](https://developers.openai.com/api/docs/deprecations). Aquesta versió només accepta aquest model en línia. Per tornar al motor local indica `WHISPER_PROVIDER=local` i recrea el servei.

## Actualitzar

1. Exporta el que necessitis del perfil temporal o protegeix les dades persistents. Conserva el fitxer `.env` actual.
2. Actualitza `compose.yaml` amb el de la publicació. Si has clonat el repositori, pots fer `git pull --ff-only`. Revisa les variables noves a `.env.example` sense substituir les teves credencials.
3. Per fixar aquesta versió indica `FONETICA_IMAGE=ghcr.io/borborborja/fonetica:v1.2.0`. Si vens de la 1.0.1, el mode automàtic pot descarregar uns 486 MB addicionals per a Whisper small. Pots evitar aquesta descàrrega amb `WHISPER_ENGINE=original`.
4. Valida la configuració, actualitza el contenidor i comprova una mostra.

```sh
docker compose config --quiet
docker compose pull
docker compose up -d --force-recreate
curl --fail http://localhost:8765/healthz
```

Si has canviat el port, adapta l’ordre. Per tornar a una imatge anterior, selecciona l’etiqueta corresponent i el seu fitxer Compose, recupera la configuració i la còpia de les sessions si cal i repeteix l’actualització. Watchtower està desactivat.

## Construcció i publicació

Per construir al teu equip, executa `docker build -t fonetica:dev .` i indica `FONETICA_IMAGE=fonetica:dev` abans d’executar `docker compose up -d`. La imatge utilitza Python 3.11, Flask, Waitress, FFmpeg, eSpeak NG, PyTorch CPU i CTranslate2.

GitHub Actions comprova la branca principal. Per publicar una nova versió, actualitza `APP_VERSION`, valida els canvis i crea una etiqueta anotada amb el format `vX.Y.Z`. El flux de publicació prova la imatge, la puja a GHCR i crea la publicació amb el digest, les sumes SHA-256, el codi i els fitxers de desplegament. Comprova l’accés anònim al paquet després de publicar.

El codi propi utilitza la llicència MIT. [PhoneticXeus](https://huggingface.co/changelinglab/PhoneticXeus) té llicència CC BY-NC-SA 4.0. Consulta `THIRD_PARTY_NOTICES.md` per conèixer els avisos dels models i les biblioteques.
