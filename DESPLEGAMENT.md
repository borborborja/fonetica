# Desplegament amb Docker Compose

La imatge pública per defecte és `ghcr.io/borborborja/fonetica:latest`, per a Linux amd64 i CPU. Les releases amb etiqueta `vX.Y.Z` publiquen també `:X.Y.Z` i `:latest`. Els pesos dels models no van dins la imatge.

## Primera instal·lació

Cal Docker Engine i el connector Docker Compose. No es necessita una base de dades externa ni una GPU. La velocitat i la memòria d’inferència depenen del servidor; comprova-les amb una mostra pròpia abans d’un ús habitual.

```bash
git clone https://github.com/borborborja/fonetica.git
cd fonetica
cp .env.example .env
chmod 600 .env
mkdir -p data/models data/runtime
sudo chown -R 1000:1000 data
nano .env
docker compose config --quiet
docker compose pull
docker compose up -d
docker compose logs -f
```

`UID` i `GID` al `.env` han de coincidir amb l’usuari que pot escriure a la carpeta de dades. L’exemple utilitza `1000:1000`. El contenidor no s’executa com a root.

El primer inici descarrega PhoneticXeus i, amb Whisper local, els seus pesos. Les descàrregues provenen de les fonts oficials i es comproven les empremtes publicades. Els inicis posteriors reutilitzen `data/models`. La revisió de PhoneticXeus és fixa.

Obre **http://localhost:8765**. Per comprovar el servei:

```bash
docker compose ps
curl --fail http://localhost:8765/healthz
```

`/healthz` indica que el servidor web respon; no substitueix una prova d’inferència.

## Accés des d’altres dispositius

La configuració inicial publica el port només a `127.0.0.1`. Per a un servidor accessible per la xarxa local, adapta el `.env` amb la seva IP real, per exemple:

```dotenv
BIND_ADDRESS=0.0.0.0
PORT=8765
PUBLIC_URL=http://ADRECA_DEL_SERVIDOR:8765
```

Per a un domini, posa `PUBLIC_URL=https://EL_TEU_DOMINI` i configura el teu proxy HTTPS. L’origen ha de coincidir exactament amb l’adreça del navegador. No cal confiar en capçalera de proxy per validar-lo. Evita registres del proxy que conservin noms de fitxers o cossos de peticions. El mode temporal no demana contrasenya; qui tingui accés a l’adreça podrà fer servir el processament i, si està activada, l’API de pagament.

Recrea el servei després dels canvis:

```bash
docker compose up -d --force-recreate
```

## Persistència

| Element | Mode temporal, per defecte | Mode persistent |
|---|---|---|
| Accés | Sense inici de sessió | Compte compartit protegit |
| Historial | Separat per navegador | Compartit pel compte |
| Àudios, resultats, correccions, NPZ i registres | `/sessions`, en tmpfs | `DATA_DIR/sessions` al servidor |
| Models | `DATA_DIR/models` | `DATA_DIR/models` |
| Memòries cau de biblioteques | `DATA_DIR/runtime` | `DATA_DIR/runtime` |
| Aturada del contenidor | Es descarten les sessions | Les sessions es conserven |

El mode temporal elimina les dades després d’una hora d’inactivitat, o amb **Acaba i elimina**. El termini es compta des de l’última petició o finalització d’una tasca; la neteja automàtica es comprova aproximadament cada 30 segons i protegeix les tasques en curs. `EPHEMERAL_TTL_SECONDS` permet ajustar el termini. Tancar la pestanya no garanteix l’eliminació immediata: exporta abans el que vulguis conservar.

El tmpfs té un màxim inicial de 4 GiB i consumeix RAM juntament amb els models. Linux pot utilitzar swap; no és una garantia d’absència de rastres a tot el sistema. Per sessió temporal s’admeten 2 GiB d’àudios originals i dues tasques en curs; globalment, dues càrregues d’àudio simultànies i un worker de models. [Documentació de tmpfs](https://docs.docker.com/engine/storage/tmpfs/).

## Activar el mode persistent

Atura el perfil actiu abans de canviar. Aturar el mode temporal descarta les seves sessions pendents d’exportar.

```bash
docker compose down
mkdir -p data/sessions
sudo chown -R 1000:1000 data/sessions
openssl rand -hex 32
```

Edita el `.env`:

```dotenv
COMPOSE_PROFILES=persistent
APP_USERNAME=professional
APP_PASSWORD='TRIA_UNA_CONTRASENYA_DE_12_CARACTERS_O_MES'
APP_SECRET_KEY='COPIA_HI_LA_CLAU_ALEATORIA_GENERADA'
```

```bash
docker compose up -d
```

El servidor refusa iniciar el mode persistent amb credencials buides o claus de mostra. És un compte compartit, no una gestió de comptes independents per professional. Utilitza HTTPS per a l’accés remot. Conserva `data/sessions` amb el servei aturat si necessites una còpia de seguretat, i protegeix-ne l’accés.

Activa només un perfil: `temporal` o `persistent`. Canviar a temporal no esborra una carpeta persistent ni les còpies de seguretat creades anteriorment.

## Model de Whisper local

El model local es pot triar al `.env`, per exemple `WHISPER_MODEL=small` o `WHISPER_MODEL=large-v3-turbo`. S’aplica a la descàrrega, la comprovació de disponibilitat i la inferència; no cal substituir `settings.py`. Els models més grans necessiten més memòria i temps de processament. Recrea el contenidor després de canviar-lo.

## Whisper en línia

```dotenv
WHISPER_PROVIDER=openai
OPENAI_API_KEY='LA_TEVA_CLAU'
OPENAI_TRANSCRIPTION_MODEL=whisper-1
```

```bash
docker compose up -d --force-recreate
```

La clau queda al servidor. No arriba al navegador ni entra a la imatge. El servidor envia únicament els blocs del fragment seleccionat; no envia el nom original ni un text esperat. PhoneticXeus continua al servidor. Les peticions poden generar despesa i no es repeteixen ni canvien de proveïdor automàticament davant d’errors. El mode temporal només regula la conservació local; la política del proveïdor extern és independent.

`whisper-1` s’utilitza per les marques de temps per paraula. La [documentació oficial](https://developers.openai.com/api/docs/guides/speech-to-text) anuncia la retirada el **26 de febrer de 2027**; caldrà adaptar aquesta opció abans d’aquella data. Altres noms de model es rebutgen perquè el flux no els atribueixi marques de temps inexistents. Per tornar al mode local, posa `WHISPER_PROVIDER=local` i recrea el contenidor.

## Actualitzar

Selecciona una versió publicada a `FONETICA_IMAGE` del `.env` i executa:

```bash
docker compose pull
docker compose up -d
```

Les dades persistents i els models queden fora de la imatge. En mode temporal, recrear el contenidor descarta les sessions. Watchtower està desactivat.

## Construir des del codi

```bash
docker build -t fonetica:dev .
```

Per fer servir aquesta imatge local, configura `FONETICA_IMAGE=fonetica:dev` i executa `docker compose up -d` sense fer pull. El Dockerfile utilitza Python 3.11, Flask/Waitress, FFmpeg i PyTorch CPU; Triton s’omet expressament perquè no s’utilitza CUDA.

## Publicar una release

La configuració de GitHub Actions comprova el codi i la imatge. Per a una versió nova:

```bash
git tag -a vX.Y.Z -m 'Fonètica X.Y.Z'
git push origin vX.Y.Z
```

El workflow comprova la imatge i, si tot passa, publica les etiquetes de GHCR i una release amb el digest i els fitxers de desplegament. La visibilitat del paquet GHCR s’ha de configurar pública perquè es pugui descarregar sense autenticació; un push correcte no ho demostra per si sol.

## Llicència

El codi propi és MIT; el model PhoneticXeus és CC BY-NC-SA 4.0. La imatge no concedeix drets comercials sobre el model. Consulta `THIRD_PARTY_NOTICES.md` abans de redistribuir o utilitzar models i dependències.
