# Validació

La suite conté 53 proves Python: lectura i sensibilitat (21), Whisper en línia amb respostes simulades (13), autenticació, aïllament i conservació de dades (14), i disponibilitat del model configurat (5). També hi ha 9 proves JavaScript de mida de fitxers, arrencada i recuperació del servei.

GitHub Actions construeix la imatge Linux amd64 i executa aquestes proves dins del contenidor, sense descarregar els pesos. La comprovació contra el descodificador oficial baixa només el fitxer de codi fixat i en verifica l’empremta. Les comprovacions del servidor utilitzen dades sintètiques: no hi ha enregistraments reals ni peticions de pagament a OpenAI.

La publicació d’una etiqueta requereix passar la construcció, els tests i les comprovacions del servidor. La release identifica el commit i el digest de la imatge. La disponibilitat anònima a GHCR es comprova separadament.

Aquestes proves validen el funcionament del programari; no acrediten precisió clínica, preservació completa d’errors infantils ni el rendiment d’un servidor concret. La primera descàrrega i inferència dels pesos, la memòria disponible i la configuració del proxy s’han de comprovar al destí.
