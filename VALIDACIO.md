# Validació de Fonètica 1.2.0

## Assistents i control del servidor

Amb **Chromium 156** i les opcions de prova de WebMCP, s’han invocat les eines natives de la pàgina. S’ha comprovat el permís explícit, l’accés de només lectura, la retirada del permís mentre arriba una resposta, la cancel·lació i l’enviament únic davant de dues peticions simultànies. Amb `MCP_ENABLED=0`, s’ha completat una transcripció manual sense registrar cap eina i s’ha verificat el bloqueig del resultat per als assistents.

El client oficial de l’SDK de Python ha executat el connector per **stdio i Streamable HTTP** en local. Les proves inclouen una transcripció real amb veu sintètica, pàgines amb temps de l’original, l’aïllament entre processos, el rebuig de connexions sense credencial i els controls d’origen i d’amfitrió. La prova d’un servidor configurat amb Whisper en línia simula la configuració i no envia veu a cap proveïdor.

Amb una mostra sintètica de 100 segons, el contenidor de 4 CPU i 8 GiB ha produït 248 paraules. En consultar el resultat en set pàgines de fins a 40 paraules, el text i l’AFI concatenats han coincidit amb la lectura completa. Sense compressió HTTP, el conjunt de pàgines de text, grafies i AFI ha ocupat 5.842 bytes. Amb temps i detall de cada paraula ha ocupat uns 36 kB. La consulta d’estat final ha ocupat 102 bytes. La primera pàgina ha necessitat 16,2 ms i la mediana de les sis següents ha estat de 2,2 ms a la interfície local amb la memòria cau activa. Aquestes mesures corresponen a la lectura del resultat ja calculat.

En una prova amb tres peticions per a dos fragments diferents del mateix WAV, el connector ha fet una sola càrrega i dues transcripcions. S’ha comprovat que totes les marques de temps retornades quedin dins dels límits del fragment, fins i tot si l’última finestra del model acaba uns mil·lisegons més tard.

Per repetir-les, utilitza una instància temporal de prova amb Whisper local, Playwright instal·lat com s’indica més avall i un fitxer curt de veu sintètica. Ajusta la ruta de l’àudio.

```sh
python3 -m venv mcp_bridge/.venv
mcp_bridge/.venv/bin/python -m pip install -r mcp_bridge/requirements.txt
mcp_bridge/.venv/bin/python -m unittest discover -s mcp_bridge
mcp_bridge/.venv/bin/python ci/mcp_smoke.py http://127.0.0.1:8765 /ruta/mostra.wav
NODE_PATH="$PWD/work/browser/node_modules" node ci/webmcp.cjs http://127.0.0.1:8765
```

En una segona instància temporal amb `MCP_ENABLED=0`, repeteix l’última ordre amb el port corresponent i afegeix `disabled` després de l’URL.

## Comparació en CPU entre les versions 1.0.1 i 1.1.0

Prova local amb contenidors Linux amd64 sobre un AMD Ryzen 9 3900X. A les dues versions s’han aplicat la mateixa quota de 4 CPU i 8 GiB de memòria, els mateixos fitxers sintètics i el model multilingüe Whisper small. El sistema estava compartit amb altres processos. La mesura comença en enviar la tasca amb l’àudio ja carregat i acaba en rebre el primer estat final. La consulta es repeteix cada 150 ms.

| Prova | 1.0.1 | 1.1.0 |
|---|---:|---:|
| Primera mostra catalana, Opus de 6,56 s, sense precàrrega | 27,69 s | 10,26 s |
| Mostra castellana, WAV de 6,66 s | 21,85 s | 4,31 s |
| Repetició catalana | 25,25 s | 4,46 s |
| Segona repetició catalana | 26,13 s | 4,46 s |
| **Mediana dels quatre fragments curts** | **25,69 s** | **4,46 s** |
| Àudio català de 36 s en dos blocs, després dels quatre anteriors | 54,91 s | 20,68 s |

A la 1.0.1, els dos primers casos van indicar que havien acabat mentre la lectura encara no tenia paraules. El temps mesurat de la versió anterior, en aquests casos, és inferior al temps necessari per disposar del resultat complet. A la 1.1.0, la primera resposta final ja incloïa les paraules. Les empremtes del WAV dels tres fitxers i el text AFI original de PhoneticXeus han coincidit entre versions.

La 1.0.1 carregava els processos per a cada petició. La 1.1.0 d’aquesta prova té `CPU_MODE=auto`, `CPU_THREADS=0`, `MODEL_PRELOAD=0`, `MODEL_KEEPALIVE_SECONDS=900` i `WHISPER_ENGINE=auto`. La precàrrega està desactivada per poder observar també el primer ús. La configuració de distribució activa la precàrrega. La quantificació de CTranslate2 pot canviar el text de suport de Whisper i l’alineació. El resultat de rendiment és orientatiu i depèn de l’equip i la càrrega.

### Repetir la mesura

Utilitza una instància temporal de prova sense altres usuaris, amb models preparats, Whisper local i el port publicat només a la interfície local. Les proves següents necessiten Python 3, FFmpeg i eSpeak NG a l’equip des d’on s’executen.

```sh
python3 ci/benchmark.py 8765
```

L’ordre genera fitxers en un directori temporal, mesura quatre peticions curtes i una de 36 segons, imprimeix els temps i prefixos de les empremtes d’àudio i AFI, i acaba la seva sessió. Per comparar amb la versió anterior utilitza el mateix script, la mateixa quota, la mateixa versió d’eSpeak i un directori de sessions de prova amb permís de càrrega de biblioteques en tots dos casos. La protecció `noexec` del perfil temporal es comprova també per separat a la versió nova.

## Proves automatitzades

La versió 1.2.0 té 91 proves Python del servidor, 6 proves independents del connector i 15 proves JavaScript. Les proves de l’API d’OpenAI simulen les respostes i bloquegen les connexions reals. Les proves d’instal·lació inclouen respostes parcials, empremtes incorrectes i la recuperació de descàrregues. Les proves dels processos simulen cancel·lacions, avaries, temps d’espera excedits, alliberament de memòria i reutilització. També es comprova el límit de memòria de lectura de les ones, l’aturada d’un descodificador bloquejat i la separació entre la memòria cau de la interfície i les dades privades.

Per executar les proves sobre la imatge des de l’arrel del repositori, fes servir aquestes ordres.

```sh
node --test test_app_state.cjs
docker build -t fonetica:prova .
docker run --rm --entrypoint python -v "$PWD/ci:/ci:ro" fonetica:prova /ci/test_container.py
docker run --rm --entrypoint python -v "$PWD/ci:/ci:ro" fonetica:prova /ci/smoke_container.py
```

El primer contenidor baixa el descodificador oficial de la revisió fixada de PhoneticXeus i en comprova l’empremta per contrastar el col·lapse CTC. El segon comprova el servidor HTTP real, l’aïllament entre navegadors, la persistència, els inicis de sessió i el comportament sense models.

## Proves amb els models complets

En les pujades a la branca principal i les etiquetes de versió, [GitHub Actions](.github/workflows/docker-release.yml) inicia un contenidor temporal amb una carpeta de sessions `noexec`. El flux instal·la els models locals, transcriu mostres sintètiques en català i castellà i comprova les dues empremtes d’entrada, la lectura final i el perfil estàndard. La imatge que passa aquestes proves és la que es transfereix per publicar a GHCR.

En una instal·lació temporal ja preparada, es pot repetir el recorregut amb aquestes ordres.

```sh
python3 ci/inference_smoke.py 8765
npm install --prefix work/browser --no-audit --no-fund playwright@1.64.1
work/browser/node_modules/.bin/playwright install chromium
NODE_PATH="$PWD/work/browser/node_modules" node ci/browser.cjs http://127.0.0.1:8765 chromium
```

El navegador simula la pèrdua de la confirmació d’una tasca, d’una consulta de progrés i d’un desat. Verifica una única tramesa de la transcripció, la recuperació de les correccions i dels perfils, les cinc exportacions, la cancel·lació i l’eliminació. Amb `FONETICA_FAKE_MIC` establert a la ruta absoluta d’un WAV sintètic, Chromium prova també la gravació, la previsualització i el descart. No cal donar accés al micròfon real.

## Comprovacions locals addicionals

- Chromium, Firefox i WebKit han completat el recorregut. S’han comprovat les amplades de 320 a 1920 píxels i s’han executat comprovacions automatitzades d’accessibilitat amb axe en la pantalla principal, el processament, els resultats i els diàlegs.
- Un desplegament persistent amb descàrregues desactivades ha reutilitzat el fitxer `.pt` anterior. Després de reiniciar-lo, altres navegadors autenticats han recuperat les correccions i les frases revisades.
- Amb 4 CPU i 5 GiB s’han completat les dues mostres d’inferència amb els models en sèrie. En una prova de cua amb dues sessions i 8 GiB s’ha cancel·lat una tasca en espera i una altra durant la inferència. La sessió següent ha acabat correctament.
- Dues passades amb una mostra sintètica de 100 segons, 4 CPU i 8 GiB s’han completat en 56,61 i 75,72 segons. Les dues han generat cinc blocs contigus, 248 paraules i 986 emissions de PhoneticXeus.

Les proves comproven el funcionament del programari. No mesuren la precisió en parla espontània, l’adequació dialectal, la sensibilitat clínica o la preservació d’errors infantils. La prova del servei de pagament queda fora de la validació amb models reals.
