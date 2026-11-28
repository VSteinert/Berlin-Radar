# Cloudflare-Worker einrichten

Der Worker stößt das Sammeln bei GitHub alle 10 Minuten an und macht den Aktualisieren-Knopf zu einem echten "Jetzt neu sammeln".

## 1. GitHub-Schlüssel anlegen
1. github.com → oben rechts Profilbild → Settings → ganz unten links "Developer settings" → "Personal access tokens" → "Fine-grained tokens" → "Generate new token".
2. Name: `berlin-radar-worker`. Ablauf: nach Wunsch (z. B. 1 Jahr).
3. Repository access: "Only select repositories" → `Berlin-Radar`.
4. Permissions → Repository permissions → **Actions: Read and write**. Sonst nichts.
5. "Generate token" und den Schlüssel kopieren. Er wird nur einmal angezeigt.

## 2. Worker anlegen
1. Bei cloudflare.com kostenlos registrieren.
2. Links "Workers & Pages" → "Create" → "Create Worker" → Name `berlin-radar` → "Deploy".
3. "Edit code", den Inhalt von `cloudflare/worker.js` einfügen, "Deploy".
4. Settings → "Variables and Secrets" → "Add" → Typ **Secret**, Name `GITHUB_TOKEN`, Wert: der Schlüssel aus Schritt 1.
5. Settings → "Trigger Events" (oder "Triggers") → "Cron Triggers" → `*/10 * * * *` hinzufügen.
6. Die Adresse des Workers notieren, etwa `https://berlin-radar.<name>.workers.dev`.

## 3. Seite verbinden
In `index.html` die Zeile `var WORKER = "";` mit dieser Adresse füllen. Das kann Claude übernehmen.
