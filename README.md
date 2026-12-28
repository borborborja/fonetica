# Fonètica

Transcriu la parla en català i castellà, escolta-la frase a frase i compara el text amb l’alfabet fonètic internacional (AFI). PhoneticXeus proposa els sons i Whisper aporta les paraules de suport. Les correccions es desen separades de l’AFI original.

[Descarrega la versió pública](https://github.com/borborborja/fonetica/releases/latest) · [Guia d’ús](LLEGEIX-ME.md) · [Servidor Docker](DESPLEGAMENT.md) · [Assistents](ASSISTENTS.md) · [Proves i rendiment](VALIDACIO.md)

![Pantalla inicial de Fonètica amb les opcions de carregar un fitxer, enregistrar la veu o provar un exemple](docs/inici.png)

## Prova-la amb Docker

Cal un servidor Linux amd64 amb Docker Engine i Docker Compose. Funciona amb CPU. La configuració inicial utilitza els dos models al servidor, sense clau d’API.

```sh
git clone https://github.com/borborborja/fonetica.git
cd fonetica
cp .env.example .env
chmod 600 .env
mkdir -p data/models data/runtime
sudo chown 1000:1000 data/models data/runtime
docker compose config --quiet
docker compose pull
docker compose up -d
```

Obre [Fonètica a localhost](http://localhost:8765), tria la llengua, prem **Carrega l’exemple** i després **Transcriu el fragment**. L’exemple és una veu sintètica generada al servidor.

En el primer inici es descarreguen uns 2,8 GB de models. La pàgina permet carregar l’àudio i preparar la selecció mentre mostra el progrés. Els inicis posteriors reutilitzen els fitxers. Si el directori de dades pertany a un altre usuari, adapta `UID`, `GID` i els permisos seguint la [guia de desplegament](DESPLEGAMENT.md).

## Assistents a la versió 1.2.0

Amb **WebMCP**, pots demanar a un assistent del navegador que treballi amb un fragment. Tria l’àudio i els límits, obre **Assistents** i prem **Permet l’accés**. Si ja hi ha una transcripció, l’assistent només pot consultar-la. Pots retirar el permís en qualsevol moment. Cal un navegador i un assistent compatibles amb WebMCP experimental.

El **connector MCP opcional** del directori `mcp_bridge` serveix per a clients locals que treballen amb una carpeta d’àudios. Admet stdio i Streamable HTTP local amb credencial. Reutilitza el servidor de CPU i no necessita una segona còpia dels models.

Els assistents només poden iniciar tasques amb Whisper local. El seu proveïdor pot rebre el text, l’AFI, les grafies desades i els temps. Per desactivar totes dues integracions, posa **`MCP_ENABLED=0`** al fitxer `.env` amb el Compose actualitzat. Consulta la [guia de permisos, configuració i exemples](ASSISTENTS.md).

## Transcripció i revisió

- **Espera més curta en CPU.** Docker utilitza [faster-whisper](https://github.com/SYSTRAN/faster-whisper) per a `tiny`, `base` i `small`. El servidor reparteix els fils disponibles i manté els models carregats quan hi ha prou memòria.
- **Seguiment i recuperació.** Consulta la cua, el progrés de cada model i l’últim bloc transcrit. Pots aturar una tasca, canviar d’àudio o reprendre la consulta des de l’historial si perds la connexió.
- **Selecció i reproducció.** Arrossega un fitxer de fins a 1 GB o grava amb el micròfon i escolta la presa abans d’enviar-la. Ajusta el fragment amb zoom, tiradors, teclat o camps de temps.
- **Revisió per frases.** Segueix la lectura mentre sona l’àudio, cerca text o AFI, escolta a diferents velocitats, consulta alternatives fonètiques i marca cada frase revisada.
- **Cinc exportacions.** Descarrega un TXT, subtítols SRT amb temps de l’original, dos CSV de revisió i perfils o el JSON complet.

En una [comparació local amb 4 CPU i 8 GiB](VALIDACIO.md), la mediana de quatre fragments curts va baixar de 25,69 a 4,46 segons. La mostra de 36 segons va passar de 54,91 a 20,68 segons. L’AFI original va coincidir en les tres mostres sintètiques. El text de Whisper pot variar segons el motor.

![Revisió d’un exemple sintètic amb marques d’aproximació, cercador, reproducció i AFI interactiu](docs/revisio.png)

**Interpreta les sortides com a propostes per revisar.** Els colors indiquen aproximacions de l’escriptura. Les marques de temps, les grafies i les alternatives dels models requereixen comprovació amb la veu original. El projecte no acredita validesa clínica.

## Dades i accés

| Perfil de Docker | Accés | Àudios, resultats i correccions |
|---|---|---|
| `temporal` per defecte | Sense contrasenya, separat per navegador | S’eliminen amb «Acaba i elimina», després d’una hora d’inactivitat o en recrear el contenidor |
| `persistent` | Un compte compartit protegit | Es conserven al disc del servidor |

Per defecte el servei escolta a `127.0.0.1`. Revisa [l’accés remot, les credencials i la conservació](DESPLEGAMENT.md) abans d’exposar-lo a altres equips. En mode temporal les sessions utilitzen `tmpfs`, que [pot utilitzar espai d’intercanvi](https://docs.docker.com/engine/storage/tmpfs/). Tancar la pestanya no esborra immediatament la sessió.

L’opció en línia és voluntària. Si actives `WHISPER_PROVIDER=openai`, els blocs de la selecció s’envien a OpenAI i poden generar despesa. PhoneticXeus continua al servidor.

## Actualització i llicències

Abans de canviar de versió, exporta les sessions temporals que vulguis conservar. Per reutilitzar el motor PyTorch dels fitxers `.pt` anteriors, indica `WHISPER_ENGINE=original`. Consulta la [guia d’actualització](DESPLEGAMENT.md#actualitzar).

El codi propi es publica amb [llicència MIT](LICENSE). [PhoneticXeus](https://huggingface.co/changelinglab/PhoneticXeus) té llicència **CC BY-NC-SA 4.0**, amb restricció d’ús comercial. Consulta els [avisos de tercers](THIRD_PARTY_NOTICES.md). Els pesos dels models, els enregistraments i les credencials queden fora de la distribució.
