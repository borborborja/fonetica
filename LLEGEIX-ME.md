# Guia de Fonètica

Fonètica permet escoltar una mostra, comparar la proposta de sons amb les paraules de suport i revisar l’escriptura de cada frase. Per instal·lar la versió de servidor consulta [Desplegament amb Docker](DESPLEGAMENT.md).

## Primera transcripció

1. **Tria la llengua de l’àudio.** Català o castellà orienten el reconeixement de les paraules i les regles d’escriptura. L’àudio no es tradueix.
2. **Carrega una mostra.** Arrossega un fitxer, selecciona’l o prem **Carrega l’exemple** per provar el recorregut amb veu sintètica. La càrrega admet fins a 1 GB. El navegador envia el fitxer original al servidor i en rep una representació reduïda per dibuixar les ones.
3. **Delimita el fragment.** Mou els tiradors, escriu els temps o tria **Tot l’àudio**. Pots introduir segons, minuts i segons o hores, minuts i segons. S’admet punt o coma decimal. Fes servir el zoom i **Ajusta** per afinar la selecció. El mínim és 0,1 segons. El màxim és 24 hores, sempre que hi hagi prou espai i memòria.
4. **Escolta abans de transcriure.** Prem la forma d’ona per situar la reproducció dins el fragment. Pots tornar al principi, repetir en bucle i canviar la velocitat. Si el format original és incompatible amb el navegador, el servidor pot preparar una còpia WAV per a l’escolta.
5. Prem **Transcriu el fragment**. La cua indica quantes tasques tens davant. Després veuràs per separat els sons i les paraules, amb l’últim bloc complet com a avançament. L’última fase alinea les dues sortides abans de mostrar la lectura.
6. Si tanques la pestanya, torna-hi amb el mateix navegador i obre **Historial**. En una sessió temporal, fes-ho abans que caduqui. Si es perd la confirmació d’un enviament, la interfície consulta l’historial sense repetir la transcripció. Comprova’l abans d’enviar de nou el fragment.
7. **Atura** cancel·la una tasca a la cua o en curs. Pots ajustar la selecció i començar una altra transcripció. Una petició que ja s’hagi enviat a un proveïdor extern pot haver generat despesa.

Si falten models, la pàgina mostra el progrés d’instal·lació i permet preparar l’àudio. Quan el servidor estigui a punt, s’activarà el botó de transcripció. Si només un dels models acaba bé, les sortides disponibles es mantenen consultables.

### Enregistrar amb el micròfon

Prem **Enregistra** i concedeix permís al navegador. Atura la gravació, escolta-la i decideix si vols repetir-la o prémer **Utilitza l’àudio**. Fins a aquesta confirmació la presa es queda al navegador. Tancar el diàleg descarta la gravació. La durada màxima de cada presa és una hora. El botó requereix un navegador compatible amb el micròfon i un [context segur](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia).

## Treballar amb un assistent

Tria un fragment o obre una transcripció i prem **Assistents**. Comprova l’interval i els permisos abans d’autoritzar l’accés amb WebMCP. El teu assistent pot rebre el text i l’AFI. Per acabar, prem **Retira l’accés**. Per aturar també la transcripció, prem **Atura**.

La [guia d’assistents](ASSISTENTS.md) explica quins navegadors són compatibles, com es configura el connector MCP per treballar amb una carpeta i com es desactiva la funcionalitat amb `MCP_ENABLED=0`.

## Revisar la lectura

**Escolta-ho tot** reprodueix el fragment transcrit i ressalta la frase activa. Si no hi ha filtres, la vista segueix la lectura. Pots pausar-la i continuar des del mateix punt. Per escoltar només una frase, prem el text o el botó circular corresponent.

- **Producció** aproxima amb lletres els sons de PhoneticXeus a partir de les grafies de suport. A sota hi ha la proposta en alfabet fonètic internacional (AFI).
- **∅** indica que una paraula de suport ha quedat sense sons assignats o sense grafia. Escolta-la en context i consulta la vista **Text interpretat** abans d’interpretar aquesta marca com una omissió.
- **Text interpretat** mostra les paraules que ha proposat Whisper. Les dues vistes comparteixen els mateixos intervals aproximats.
- **Llapis** obre les grafies d’una frase. Tria un fragment per consultar l’AFI, el motiu de l’aproximació o escoltar la paraula. Pots editar les lletres i recuperar la grafia automàtica. L’AFI original queda intacte.
- **Exigència** regula el llindar del ressaltat taronja. Les grafies editades queden subratllades en blau. L’exigència i les correccions es desen automàticament. Si apareix «Pendent de desar», mantén la pestanya oberta fins que recuperis la connexió i es mostri «Desat».
- **Marca de revisió** indica que has revisat una frase. Fes servir els comptadors d’aproximacions i de pendents per filtrar-les. La cerca admet text i símbols AFI. En transcripcions llargues, **Mostra més frases** amplia la llista.

| Drecera | Acció |
|---|---|
| Espai, fora dels camps i botons | Reprodueix o pausa |
| Fletxes amb un tirador seleccionat | Ajust de 0,1 segons |
| Majúscules i fletxa | Ajust d’un segon |
| `/` | Porta el focus a la cerca de la transcripció |
| Esc | Tanca el diàleg obert |

## Perfils fonètics

A cada bloc es conserven les puntuacions completes de PhoneticXeus, amb precisió float32 i compressió sense pèrdua. Els perfils varien el biaix del símbol CTC de no-emissió (*blank*). Aquest símbol forma part de l’alineació del model i no equival necessàriament a silenci físic.

| Perfil | Biaix | Lectura |
|---|---:|---|
| Conservador | +0,7 | Prioritza les emissions amb més suport |
| Estàndard | 0 | Conserva la descodificació original. En cada transcripció nova es comprova la coincidència |
| Exploratori | −0,7 | Pot afegir emissions febles que cal contrastar amb l’àudio |

Canviar de perfil mostra les seqüències ja calculades i conserva la lectura i les teves correccions. Pots comparar el perfil amb l’AFI original. Les diferències apareixen en lila. Prem un símbol per consultar fins a tres candidats del model en aquell punt i escoltar-ne el context. Les puntuacions disponibles al desplegable són internes i no estan calibrades clínicament.

A les sessions anteriors, **Prepara els perfils una vegada** torna a executar PhoneticXeus sobre el WAV compartit i les finestres originals. Es conserven els resultats antics i les correccions. Si l’estàndard recalculat difereix de l’original, la pàgina ho indica. **Prepara una lectura nova** crea una tasca independent amb el flux actual per a transcripcions antigues sense lectura.

## Què indiquen les marques

El taronja i el subratllat de punts indiquen que passar un so a lletres perd prou informació fonètica per superar el llindar escollit. Un [s̪] escrit amb «s» perd el detall del diacrític. En canvi, un [l] escrit amb «l» pot conservar-se sense marca encara que la paraula esperada fos una altra.

Les regles de `orthography.py` assignen una pèrdua heurística. Es marca una pèrdua positiva si `pèrdua × 100 ≥ 100 − exigència`. Els valors `ctc_peak` queden separats i no intervenen en el color. Canviar el llindar conserva totes les grafies, marques de temps i sortides dels models.

**Revisa sempre la veu original.** Whisper pot normalitzar, ometre o inventar paraules. Les aproximacions d’eSpeak NG i les regles d’escriptura no cobreixen totes les varietats dialectals o distorsions. Els instants d’emissió CTC i els intervals de paraula són aproximats. El sistema no diagnostica trastorns ni acredita la preservació d’errors de parla infantil.

## Desar i exportar

El botó de còpia envia al porta-retalls la vista de text i l’AFI quan el navegador ho permet. **Exporta** inclou totes les frases, també les que queden fora de la cerca o dels filtres.

| Fitxer | Contingut |
|---|---|
| TXT | Vista escollida, temps relatius al fragment, AFI original i perfil seleccionat |
| SRT | Subtítols de la vista escollida, sincronitzats amb el temps de l’enregistrament original |
| CSV de revisió | Grafies automàtiques i revisades, text de suport, AFI, pèrdua i llindar, instants aproximats |
| CSV de perfils | Tres perfils, emissions, omissions i alternatives |
| JSON | Resultats originals, dades d’alineació, revisions, perfils i empremtes dels fitxers. L’àudio i els pesos queden fora |

El navegador genera el TXT i l’SRT a partir de la lectura que tens oberta, fins i tot si es perd la connexió. Els CSV i el JSON consulten la sessió del servidor després de desar els canvis. Conserva també l’enregistrament si el necessites.

En mode **temporal**, exporta abans de prémer **Acaba i elimina**, de deixar caducar la sessió o de recrear el contenidor. En mode **persistent**, tancar la sessió manté les dades al servidor. Consulta [l’emmagatzematge de cada perfil](DESPLEGAMENT.md#accés-i-privacitat).

## Detalls del processament

El servidor converteix la selecció a `compartit.wav`, mono, 16 kHz i PCM de 16 bits. Conserva els silencis i el volum originals. Les finestres són contigües, de fins a 28 segons, amb preferència per pauses. Les transicions poden afectar les paraules properes als límits. Els dos models reben el mateix WAV i se’n comprova l’empremta SHA-256. En mode en línia, s’envien a OpenAI les mostres de cada finestra seleccionada.

Cada carpeta de resultats conté `resultat.json`, les sortides dels models i un índex resumit per a l’historial. `sensibilitat.json` conserva els perfils i candidats. `sensitivity-cache/` guarda les puntuacions NPZ i el manifest. La funció `from_score_cache()` de `sensitivity.py` pot reconstruir els perfils a partir d’aquests fitxers. Les versions, les fonts i els límits d’ús s’expliquen als [avisos de tercers](THIRD_PARTY_NOTICES.md).

## Instal·lació local a macOS i terminal

Amb `uv`, Python 3.11 i FFmpeg disponibles, obre **Installa.command** per preparar l’entorn i els models. Després obre **Inicia.command**. Mantén oberta la finestra del servidor i visita [127.0.0.1:8765](http://127.0.0.1:8765). Ctrl+C l’atura. La instal·lació nativa utilitza Whisper PyTorch per defecte, desa els models a `work/prova-fonetica` i els resultats a `resultats/`. Pots ajustar la carpeta de treball amb `PROVA_FONETICA_RUNTIME`.

Per a una transcripció directa amb la instal·lació local, executa una ordre com aquesta.

```sh
work/prova-fonetica/.venv/bin/python compare.py /ruta/audio.m4a --language ca --start 2 --end 15 --expected 'La rata corre'
```

El text de `--expected` es desa per a la revisió. No es passa als models. Consulta [Validació](VALIDACIO.md) per reproduir les comprovacions.
