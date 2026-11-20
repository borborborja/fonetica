# Prova fonètica local: PhoneticXeus i escriptura assistida

La prova combina una proposta fonètica de **PhoneticXeus** i el text interpretat per **Whisper small**, executats localment per defecte sobre el mateix àudio. Ofereix escriptura aproximada en català i castellà, amb fragments acolorits segons un llindar d’exigència editable. Whisper també pot funcionar en línia amb OpenAI; PhoneticXeus es manté al servidor.

Per desplegar-ho amb Docker, segueix **[DESPLEGAMENT.md](DESPLEGAMENT.md)**. El paquet arriba en mode temporal, sense inici de sessió i amb eliminació automàtica de les dades. Inclou un mode persistent amb accés protegit i l’opció `WHISPER_PROVIDER=openai` amb la clau al `.env`.

## Inici

Fes doble clic a **Inicia.command**. La interfície és a http://127.0.0.1:8765. Mantén oberta la finestra que inicia el servei; Ctrl+C l’atura. Si falta la instal·lació, obre **Installa.command**. Es necessiten `uv`, Python 3.11 i FFmpeg. Models i dependències ocupen aproximadament 4 GB a `work/prova-fonetica` (configurable amb `PROVA_FONETICA_RUNTIME`). La instal·lació necessita internet; amb Whisper local, la transcripció posterior no envia enregistraments a cap servei. El servidor web utilitza Flask i Waitress; les versions són a `requirements-server.txt`.

## Interfície de revisió

La interfície és adaptable a escriptori i mòbil. La forma d’ona té tiradors d’inici i final, camps de temps, zoom i desplaçament. Admet fitxers de fins a **1 GB**: la càrrega és binària i la previsualització no descodifica l’enregistrament sencer a la memòria del navegador. La reproducció del servidor permet sol·licitar només els bytes necessaris per desplaçar-se per l’àudio.

La selecció es processa en blocs contigus de fins a 28 segons, buscant pauses quan és possible, amb els models carregats una sola vegada per sessió. No hi ha el límit anterior de 60 segons. Els talls sense pausa poden afectar la precisió prop del límit; la segmentació és automàtica i revisable.

Els resultats s’agrupen per frases, segons puntuació, pauses i durada. El text té el protagonisme i l’AFI es mostra a sota, més petit. Toca una frase per escoltar el seu interval. Les pestanyes **Producció** i **Text interpretat** permeten contrastar l’escriptura aproximada amb la hipòtesi del STT. El llapis obre les correccions de grafia de la frase.

La barra flotant inferior conté reproducció, velocitat, exigència, sensibilitat fonètica i exportació. **Sensibilitat fonètica** mostra el perfil actiu i obre un menú contextual amb els tres perfils, les seves explicacions i l’opció de comparar amb l’AFI original. El menú es tanca amb la creu, amb Esc o tocant fora. L’exigència i les correccions es desen automàticament; també es poden desar des de l’editor. **Exporta** ofereix text per frases amb AFI (TXT), taula de revisió (CSV) i sessió completa (JSON).

## Flux

1. Tria català o castellà i un enregistrament. Pots seleccionar el fragment que vols treballar d’un fitxer de fins a 1 GB. Per comprovar la fidelitat fonètica, comença amb mostres curtes, una sola veu i poc soroll.
2. PhoneticXeus genera els sons i Whisper aporta paraules de suport amb instants aproximats. Cap dels dos rep el text esperat ni les observacions del professional.
3. Es proposa un alineament entre les paraules i els sons, sense canviar ni eliminar els sons originals. L’AFI complet es conserva separat.
4. Es genera una escriptura aproximada a partir dels sons i de la grafia de les paraules de suport. Les regles contemplen algunes correspondències habituals del català central i del castellà peninsular. La llengua no tradueix l’enregistrament.
5. Mou **Exigència de les marques**, a la barra inferior. Els colors canvien immediatament i no cal tornar a executar els models. Amb més exigència, també es marquen pèrdues petites de detall fonètic.
6. Toca una frase per escoltar-la. El llapis permet consultar els sons de cada fragment, escoltar paraules i editar les lletres. **Desa les correccions** desa la revisió; també hi ha desat automàtic.
7. Exporta la vista per frases amb el seu AFI, les grafies revisades i la configuració d’exigència. Les anotacions antigues continuen al JSON de les sessions anteriors.

Les proves de la versió anterior es mantenen accessibles. **Prepara la lectura** en genera una de nova amb el flux actual; la prova antiga no se sobreescriu. Allosaurus ja no participa en les proves noves.

## Perfils de sensibilitat fonètica

Les sessions noves guarden les puntuacions completes de PhoneticXeus en `sensitivity-cache/`, amb precisió float32 i compressió sense pèrdua, juntament amb la revisió del model i l’empremta de l’àudio. Es descodifiquen tres perfils a partir de les mateixes prediccions:

- **Conservador**: biaix de +0,7 al símbol CTC blank; prioritza emissions amb més suport.
- **Estàndard**: biaix zero; coincideix amb el greedy argmax original. Es comprova aquesta igualtat durant el processament.
- **Exploratori**: biaix de −0,7 al blank; permet aflorar emissions més febles.

Aquests són ajustos experimentals de descodificació, no paràmetres clínics validats. El blank és un símbol d’alineament CTC, no el silenci físic. L’ajust pot ometre o afegir emissions i canviar repeticions; un perfil no és necessàriament més precís que un altre. Segons l’àudio, dos perfils poden donar el mateix resultat.

La selecció del perfil és **immediata al navegador**: les tres seqüències ja estan guardades. No torna a executar el model, no descodifica l’àudio i no recalcula l’escriptura. El perfil seleccionat i l’opció de comparar amb l’original es desen per sessió, separats de l’exigència de les marques ortogràfiques.

Cada frase conserva el seu **AFI original** i incorpora la línia del perfil escollit. Les diferències d’emissió es destaquen en lila, separat del taronja de les aproximacions ortogràfiques. El text escrit i les correccions del professional continuen intactes. Toca un símbol de la línia del perfil per veure fins a tres candidats reals del model en el punt d’emissió i escoltar el context. Les puntuacions, accessibles en un desplegable, no són percentatges de correcció ni confiança clínica calibrada.

Les sessions antigues mostren **Prepara els perfils una vegada**. Aquesta acció fa una única passada addicional de PhoneticXeus, sobre el WAV compartit i les mateixes finestres originals, sense repetir Whisper ni modificar `phoneticxeus.json`, l’AFI conservat, les grafies o les correccions. Si la nova passada estàndard diferís de l’original, la interfície ho indica i manté les dues versions. Després de preparar la sessió, tots els canvis de perfil utilitzen les puntuacions guardades.

Fitxers addicionals: `sensibilitat.json` (tres seqüències, alternatives i referències a les emissions estàndard), `sensitivity-cache/*.npz` (puntuacions float32), i `sensitivity-cache/manifest.json` (empremtes i metadades). En sessions antigues, `phoneticxeus-sensitivity.json` conserva el resultat suplementari. `from_score_cache()` a `sensitivity.py` permet reconstruir els perfils sense àudio ni model.

**Exporta** ofereix també una comparació fonètica en CSV amb els tres perfils i els candidats. El JSON complet incorpora `sensitivity_data`, les puntuacions dels candidats i el perfil seleccionat; el TXT conserva l’AFI original i afegeix el del perfil actiu. Els pesos i l’àudio no s’inclouen dins del JSON.

## Què significa el color

El ressaltat taronja indica que la conversió a lletres perd prou informació fonètica per superar el llindar escollit. També es subratlla amb punts perquè la distinció no depengui només del color. Les grafies editades manualment tenen una línia blava.

La pèrdua es calcula amb **regles heurístiques**, a `orthography.py`, i no és una probabilitat calibrada. Un canvi ben representable, com [r] → [l] escrit amb «l», es pot conservar sense necessitat de taronja. Un [s̪] aproximat amb «s» perd el detall del diacrític i rep una pèrdua alta. Un so representable només aproximadament pot mantenir-se sense color amb un llindar poc estricte; l’AFI i l’explicació continuen accessibles.

Regla de ressaltat: una pèrdua positiva es marca quan `pèrdua × 100 ≥ 100 − exigència`. Una representació amb pèrdua zero no es marca. El llindar canvia només la presentació: no modifica grafies, sons, límits ni resultats dels models.

El color **no identifica automàticament errors de parla**, no expressa la confiança de PhoneticXeus i no confirma cap diagnòstic. Els valors `ctc_peak` dels sons es conserven per separat com a puntuacions internes no calibrades i no intervenen en el llindar de color.

## Límits de la prova

- Les correspondències entre sons, paraules i grafies són experimentals. El STT pot normalitzar, ometre o inventar paraules, i aquestes hipòtesis poden desplaçar la separació. La proposta de lectura requereix revisió.
- Les referències de pronunciació es generen amb eSpeak NG. Es fan servir per a les correspondències, no per substituir els sons de PhoneticXeus. Les regles no cobreixen totes les varietats dialectals, contextos o distorsions.
- Els instants de PhoneticXeus són ancoratges d’emissió CTC, no límits fonètics verificats. Els intervals d’escolta de paraula són aproximats.
- La correcció interactiva actual modifica les grafies; l’AFI automàtic original es manté intacte. Les anotacions AFI professionals anteriors es conserven als resultats originals.
- La mostra sintètica verifica l’execució del sistema; no valida la preservació d’errors en parla infantil. Cal contrastar els enregistraments reals amb professionals.

## Fitxers i exportació

Cada prova es desa a `resultats/IDENTIFICADOR/`: original, `compartit.wav`, sortides completes de cada model, registres i `resultat.json`. L’original es converteix una sola vegada a WAV mono de 16 kHz i 16 bits, sense reducció de soroll, normalització de volum ni eliminació de silencis. Es verifica que els dos models rebin la mateixa empremta SHA-256.

El JSON inclou les sortides originals, les correspondències, pèrdues, motius, configuració del llindar i correccions. L’exportació TXT conté text i AFI per frases. El CSV de lectura exporta grafia automàtica, grafia revisada, AFI, pèrdua, marca resultant i instants aproximats. Cal desar els canvis abans d’exportar-los.

## Models i procedència

- [PhoneticXeus](https://huggingface.co/changelinglab/PhoneticXeus), revisió `ed64f14aeb0e903a80a825cf67a079aa8f93d3ac`, pesos oficials float32, descodificació greedy CTC amb autocondicionament a les capes 4, 8 i 12. La fitxa declara CC-BY-NC-SA-4.0.
- [Whisper](https://github.com/openai/whisper), paquet `20250625`, model multilingüe `small`, marques de temps per paraula, temperatura 0, sense traducció ni prompt de text.
- [eSpeak NG](https://github.com/espeak-ng/espeak-ng), biblioteca empaquetada amb `espeakng-loader`, i `phonemizer`, per a referències de pronunciació.
- Les dependències estan fixades a `requirements.lock` i les empremtes dels pesos a `models/manifest.json` dins la carpeta de treball.

## Comprovacions

`test_sensitivity.py` comprova la coincidència amb el col·lapse CTC oficial, les alternatives reals, els biaixos d’emissió, la compressió sense pèrdua, la detecció de corrupció i els identificadors entre blocs. `test_reading.py` comprova substitucions i omissions conservades, diacrítics, aproximacions, assimilació contextual i preservació de tots els sons i del seu ordre. El control d’exigència s’ha comprovat separadament als seus extrems i als valors de frontera. S’ha completat també una prova amb una font de més de tres minuts i una selecció de 65 segons, verificant els blocs contigus, el mateix àudio als dos models i la preservació de l’ordre dels sons. La interfície s’ha revisat a 1280 i 390 píxels d’amplada, amb reproducció per frase i exportació TXT real.

`test_online_whisper.py` comprova l’enviament exclusiu dels blocs seleccionats, les marques de temps i els errors sense secrets, amb respostes simulades. `test_deployment.py` comprova l’accés, l’aïllament entre navegadors, la caducitat i la persistència. Les 48 proves passen. No s’han fet peticions reals de transcripció a OpenAI ni s’ha executat encara el contenidor Linux.

## Terminal

```sh
work/prova-fonetica/.venv/bin/python compare.py /ruta/audio.m4a --language ca --start 2 --end 15 --expected 'La rata corre'
```

`--expected` només es desa per a la revisió, sense passar-se als models.
