# Fonètica

Transcripció fonètica i escriptura assistida en català i castellà, amb PhoneticXeus i Whisper. Una interfície per seleccionar fragments d’àudio, escoltar frases i contrastar el text amb l’AFI sense perdre la proposta fonètica original.

Les transcripcions i les aproximacions són **propostes per revisar pel professional**. Aquest projecte no acredita validesa clínica ni detecció automàtica de trastorns.

## Funcions

- Forma d’ona, selecció amb tiradors, zoom i àudios llargs, processats en blocs contigus.
- Text interpretat i escriptura aproximada de la producció, amb l’AFI original conservat.
- Perfils Conservador, Estàndard i Exploratori; canvi immediat sense repetir la inferència.
- Alternatives fonètiques reals del model, reproducció contextual i correccions de grafia.
- Marques d’aproximació amb exigència editable i exportació TXT, CSV i JSON.
- Sessions temporals separades per navegador, o espai persistent amb accés protegit.
- Whisper local per defecte; OpenAI `whisper-1` opcional amb clau al servidor.

## Inici amb la imatge pública

La imatge es publica a **`ghcr.io/borborborja/fonetica`** per a **Linux amd64**, amb etiquetes de versió i `latest`. Els models es descarreguen al primer inici i es conserven fora de la imatge.

```bash
git clone https://github.com/borborborja/fonetica.git
cd fonetica
cp .env.example .env
chmod 600 .env
mkdir -p data/models data/runtime
sudo chown -R 1000:1000 data
docker compose pull
docker compose up -d
docker compose logs -f
```

Obre **http://localhost:8765**. El primer inici pot trigar mentre es descarreguen els models. Si el teu usuari de dades té un altre UID/GID, ajusta el `.env` i els permisos abans d’iniciar.

La configuració inicial escolta només a l’equip servidor. Per accedir-hi des d’un altre dispositiu, configura `BIND_ADDRESS`, `PUBLIC_URL` i, si cal, un proxy HTTPS. Consulta **[DESPLEGAMENT.md](DESPLEGAMENT.md)**.

## Què es conserva

| Mode | Accés | Àudios, resultats i correccions |
|---|---|---|
| `temporal`, per defecte | Sense inici de sessió | Separats per navegador; s’eliminen després d’inactivitat o amb «Acaba i elimina» |
| `persistent` | Usuari i contrasenya | Espai compartit, conservat al disc del servidor |

Els models i les memòries cau de biblioteques es conserven en tots dos modes. Les sessions temporals utilitzen `tmpfs`; consumeixen RAM i Linux pot utilitzar swap. El termini inicial és una hora, amb protecció de les tasques en curs. Tancar la pestanya no garanteix l’eliminació immediata.

## Whisper en línia

```dotenv
WHISPER_PROVIDER=openai
OPENAI_API_KEY='LA_TEVA_CLAU'
OPENAI_TRANSCRIPTION_MODEL=whisper-1
```

La clau només es llegeix al servidor. El STT en línia envia únicament les finestres del fragment seleccionat a OpenAI i pot generar despesa. PhoneticXeus es continua executant al servidor. L’eliminació temporal del projecte no controla la conservació de dades del proveïdor extern.

La integració necessita les marques de temps per paraula de `whisper-1`. La [documentació d’OpenAI](https://developers.openai.com/api/docs/guides/speech-to-text) anuncia la seva retirada el **26 de febrer de 2027**. Caldrà adaptar l’opció en línia abans d’aquella data; Whisper local continua disponible.

## Desenvolupament i releases

- [Ús detallat de la interfície](LLEGEIX-ME.md).
- [Desplegament i construcció local de la imatge](DESPLEGAMENT.md).
- [Abast de les proves](VALIDACIO.md).
- GitHub Actions construeix la imatge Linux, executa les proves i comprova el servidor.
- Les etiquetes `vX.Y.Z` publiquen la imatge a GHCR i generen una release amb els fitxers de desplegament i el digest de la imatge.

No es publiquen enregistraments, sessions, claus ni pesos de models. No cal cap clau d’OpenAI per executar les proves automatitzades.

## Llicències

El codi propi del projecte es publica amb [llicència MIT](LICENSE). Les dependències i els models tenen les seves pròpies llicències: **PhoneticXeus és CC BY-NC-SA 4.0**, amb restricció d’ús comercial. La llicència del codi d’aquesta interfície no concedeix drets comercials sobre el model. Consulta [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
