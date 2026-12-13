# BERLIN-RADAR

Schlagzeilen aus Berlin und der Welt, nach Rubriken sortiert. Privates Lernprojekt.

- `index.html` – Startseite (Begrüßung); alte Links mit `#…` leiten ins Radar weiter
- `radar.html` – das Radar selbst
- `whitepaper.html`, `kontakt.html`, `seiten.css` – Whitepaper, Kontakt & Datenschutz und deren Aussehen
- `quellen.json` – Rubriken und Quellen (hier wird geändert)
- `sammeln.py` – holt die Schlagzeilen und schreibt `daten.json`
- `live_netz.py` – sucht bei Bluesky und Mastodon nach unbestätigten Beiträgen zu Knall, Rauch, Sirenen usw. (Reiter „Live aus dem Netz“)
- `.github/workflows/sammeln.yml` – lässt `sammeln.py` alle 5 Minuten bei GitHub laufen
