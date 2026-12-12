# BERLIN-RADAR

Schlagzeilen aus Berlin und der Welt, nach Rubriken sortiert. Privates Lernprojekt.

- `index.html` – die Seite
- `quellen.json` – Rubriken und Quellen (hier wird geändert)
- `sammeln.py` – holt die Schlagzeilen und schreibt `daten.json`
- `augenzeugen.py` – sucht bei Bluesky und Mastodon nach unbestätigten Augenzeugen-Beiträgen (Reiter „Augenzeugen“)
- `.github/workflows/sammeln.yml` – lässt `sammeln.py` alle 5 Minuten bei GitHub laufen
