#!/usr/bin/env python3
"""BERLIN-RADAR Mitleser: liest den kompletten Live-Strom von Bluesky (Jetstream) mit.

Laeuft dauerhaft auf dem kleinen Gratis-Server. Behalten wird jeder Beitrag, der Berlin oder
einen Berliner Ortsteil nennt, ohne feste Signalwort-Liste. Daraus entsteht alle zwei Minuten
die Datei strom.json, die in den Zweig "strom" des GitHub-Projekts geschoben wird. Das
Sammel-Skript (sammeln.py / live_netz.py) liest sie von dort.

Zusaetzlich wird gezaehlt, welche Woerter gerade ungewoehnlich oft fallen ("auffaellig"):
Schreiben in 20 Minuten mehrere verschiedene Leute ein Wort, das sonst kaum vorkommt,
dann ist vermutlich etwas los, egal welches Wort es ist.

Braucht: python3-websockets, git. Einrichtung: server/einrichten.sh
"""
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

JETSTREAM = ["wss://jetstream2.us-east.bsky.network", "wss://jetstream1.us-east.bsky.network",
             "wss://jetstream2.us-west.bsky.network", "wss://jetstream1.us-west.bsky.network"]
HEIM = Path.home()
ZUSTAND = HEIM / "mitleser-zustand.json"
AUSGABE_ORDNER = HEIM / "strom-ausgabe"            # eigenes kleines git-Verzeichnis nur fuer den Zweig "strom"
PROJEKT = Path(__file__).resolve().parent.parent   # die Kopie des GitHub-Projekts auf dem Server
SCHLUESSEL = HEIM / ".ssh" / "radar_deploy"
ZIEL = "git@github.com:VSteinert/Berlin-Radar.git"

BEHALTEN_STUNDEN = 6        # so lange bleiben Beitraege in strom.json
HOECHSTENS = 600            # mehr Beitraege kommen nie in die Datei
EIMER = 300                 # Zaehlfenster: 5 Minuten
FENSTER_EIMER = 4           # "gerade" = die letzten 20 Minuten
VERGLEICH_STUNDEN = 48      # womit "gerade" verglichen wird
ANLAUF_STUNDEN = 3          # vorher gibt es noch keinen brauchbaren Vergleich
AUFFAELLIG_LEUTE = 4        # so viele verschiedene Leute muessen das Wort gerade schreiben
AUFFAELLIG_FAKTOR = 5       # und so viel haeufiger als sonst muss es sein

ORTE = ["Wedding", "Moabit", "Friedrichshain", "Kreuzberg", "Xberg", "Pankow", "Prenzlauer Berg", "Prenzlberg",
        "Weißensee", "Charlottenburg", "Wilmersdorf", "Spandau", "Steglitz", "Zehlendorf", "Tempelhof",
        "Schöneberg", "Neukölln", "Treptow", "Köpenick", "Marzahn", "Hellersdorf", "Lichtenberg",
        "Reinickendorf", "Tegel", "Siemensstadt", "Friedenau", "Lichterfelde", "Mariendorf", "Marienfelde",
        "Britz", "Rudow", "Adlershof", "Hohenschönhausen", "Gesundbrunnen", "Alexanderplatz", "Kudamm",
        "Ku'damm", "Westhafen", "Jungfernheide", "Halensee", "Ruhleben", "Haselhorst", "Gatow", "Kladow",
        "Lankwitz", "Dahlem", "Schmargendorf", "Karlshorst", "Friedrichsfelde", "Oberschöneweide",
        "Niederschöneweide", "Johannisthal", "Buckow", "Gropiusstadt", "Lichtenrade", "Wittenau", "Hermsdorf",
        "Frohnau", "Heiligensee", "Staaken", "Rummelsburg", "Plänterwald", "Baumschulenweg", "Altglienicke",
        "Bohnsdorf", "Grünau", "Müggelsee", "Friedrichshagen", "Rahnsdorf", "Mahlsdorf", "Kaulsdorf",
        "Biesdorf", "Heinersdorf", "Blankenburg", "Karow", "Niederschönhausen", "Wilhelmsruh", "Rosenthal",
        "Märkisches Viertel", "Hansaviertel", "Ostkreuz", "Westkreuz", "Südkreuz", "Kottbusser Tor", "Kotti",
        "Görlitzer Park", "Görli", "Hermannplatz", "Tempelhofer Feld", "Mauerpark", "Warschauer Straße",
        "Potsdamer Platz", "Bahnhof Zoo", "Zoologischer Garten", "Ringbahn", "BVG", "Stadtautobahn", "A100"]
_ORT = re.compile(r"(?<!\w)(berlin\w*|" + "|".join(re.escape(o.lower()) for o in ORTE) + r")(?!\w)", re.I)

# Ein auffaelliges Wort zaehlt nur, wenn die Beitraege dazu nach einem akuten Ereignis klingen.
# "Doener" oder eine gewoehnliche Demo fallen so heraus, eine Demo mit Schuessen nicht.
_AKUT = re.compile(r"knall|explo|detonat|schüsse|schuss|geschossen|schießerei|messer|stich|gestochen|erstochen|"
                   r"angriff|angegriffen|attacke|anschlag|sabotage|verletzt|tote[rn]?\b|leiche|polizei|feuerwehr|"
                   r"rettungs|notarzt|hubschrauber|helikopter|sirene|blaulicht|gesperrt|sperrung|abgesperrt|evakuier|"
                   r"großbrand|brennt|feuer\b|flammen|rauch|qualm|stromausfall|blackout|kein strom|gasgeruch|gasleck|"
                   r"bombe|entschärf|amok|geisel|panik|großeinsatz|razzia|sek\b|entgleist|eingestürzt|einsturz|"
                   r"überschwemm|überflutet|was ist da los|was war das|shooting|stabbing|explosion|police|fire\b", re.I)
AKUT_ANTEIL = 0.5           # mindestens die Haelfte der Beitraege zu dem Wort muss so klingen

FUELLWOERTER = set("""
aber alle allem allen aller alles also andere anderen auch beim bereits bisher dabei damit dann dass
deren dessen deshalb diese diesem diesen dieser dieses doch dort durch eine einem einen einer eines
erst etwa fuer für gegen geht gibt haben hatte heute hier immer jetzt kann kein keine können kommt
laut mehr muss nach nicht noch oder ohne schon sehr sein seine seit sich sind soll sowie über unter
viele wegen weiter werden wieder will wird wurde zwei zwischen zum zur neue neuen einfach gerade
wirklich eigentlich mal ganz halt eben wenn weil habe hast hatten wäre würde dich mich mein dein
euch uns unser ihre ihren ihrem man mir wir ihr was wie wer warum wann this that with from have has
had will would there their they them then than what when where which while about after before been
being were into just like more most much very your you're it's don't does did not and the for are
but was can all one out get got our his her she him who how new now today here also some over only
https http www com html germany deutschland deutsche deutschen german berliner berlins berlin
""".split())


def jetzt_s():
    return time.time()


def woerter(text):
    return {w for w in re.findall(r"[a-zäöüß]{4,}", text.lower()) if w not in FUELLWOERTER}


class Speicher:
    def __init__(self):
        self.beitraege = []            # neueste hinten
        self.eimer = {}                # Eimer-Nummer -> {wort: [autor, ...]} (laufend) bzw. {wort: anzahl} (abgeschlossen)
        self.start = jetzt_s()
        self.gelesen = 0
        self.namen = {}                # did -> handle
        self.laden()

    def laden(self):
        try:
            d = json.loads(ZUSTAND.read_text(encoding="utf-8"))
            self.beitraege = d.get("beitraege", [])
            self.eimer = {int(k): v for k, v in d.get("eimer", {}).items()}
            self.start = d.get("start", self.start)
            self.namen = d.get("namen", {})
        except (OSError, ValueError):
            pass

    def sichern(self):
        d = {"beitraege": self.beitraege, "eimer": self.eimer, "start": self.start,
             "namen": dict(list(self.namen.items())[-3000:])}
        tmp = ZUSTAND.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        tmp.replace(ZUSTAND)

    def aufnehmen(self, ereignis):
        self.gelesen += 1
        c = ereignis.get("commit") or {}
        if ereignis.get("kind") != "commit" or c.get("operation") != "create" \
                or c.get("collection") != "app.bsky.feed.post":
            return
        rec = c.get("record") or {}
        text = rec.get("text") or ""
        if not text:
            return
        funde = {f.lower() for f in _ORT.findall(text)}
        if not funde:
            return
        if funde == {"wedding"} and (rec.get("langs") or [""])[0][:2] != "de":
            return  # englisch "wedding" = Hochzeit, nicht der Ortsteil
        did, rkey = ereignis.get("did", ""), c.get("rkey", "")
        if not did or not rkey:
            return
        emb = (rec.get("embed") or {}).get("$type", "")
        hat_link = "external" in emb or any(
            f.get("$type", "").endswith("#link") for fa in rec.get("facets") or [] for f in fa.get("features") or [])
        b = {"t": int(jetzt_s()), "did": did, "rkey": rkey, "text": text[:600],
             "sprache": (rec.get("langs") or [""])[0][:5]}
        if rec.get("reply"):
            b["antwort"] = 1
        if hat_link:
            b["link"] = 1
        if "images" in emb or "video" in emb:
            b["bild"] = 1
        self.beitraege.append(b)
        nr = b["t"] // EIMER
        e = self.eimer.setdefault(nr, {})
        for w in woerter(text):
            liste = e.setdefault(w, [])
            if isinstance(liste, list) and did not in liste:
                liste.append(did)

    def aufraeumen(self):
        grenze = jetzt_s() - BEHALTEN_STUNDEN * 3600
        self.beitraege = [b for b in self.beitraege if b["t"] >= grenze][-HOECHSTENS * 3:]
        nr_jetzt = int(jetzt_s()) // EIMER
        alt = nr_jetzt - VERGLEICH_STUNDEN * 3600 // EIMER
        for nr in list(self.eimer):
            if nr < alt:
                del self.eimer[nr]
            elif nr < nr_jetzt - FENSTER_EIMER:   # abgeschlossen: nur noch Zahlen merken, das spart Platz
                self.eimer[nr] = {w: (len(v) if isinstance(v, list) else v) for w, v in self.eimer[nr].items()}

    def auffaellig(self):
        """Woerter, die gerade von mehreren Leuten kommen und sonst kaum vorkommen."""
        if jetzt_s() - self.start < ANLAUF_STUNDEN * 3600:
            return []
        nr_jetzt = int(jetzt_s()) // EIMER
        frisch, sonst, alte_eimer = {}, Counter(), 0
        for nr, e in self.eimer.items():
            if nr > nr_jetzt - FENSTER_EIMER:
                for w, v in e.items():
                    if isinstance(v, list):
                        frisch.setdefault(w, set()).update(v)
            else:
                alte_eimer += 1
                for w, v in e.items():
                    sonst[w] += len(v) if isinstance(v, list) else v
        fenster_alt = max(1.0, alte_eimer / FENSTER_EIMER)
        treffer = []
        for w, leute in frisch.items():
            n = len(leute)
            ueblich = sonst[w] / fenster_alt
            if n >= AUFFAELLIG_LEUTE and n >= AUFFAELLIG_FAKTOR * (ueblich + 0.2):
                treffer.append({"wort": w, "leute": n, "ueblich": round(ueblich, 2)})
        treffer.sort(key=lambda t: t["leute"], reverse=True)
        beginn = (nr_jetzt - FENSTER_EIMER + 1) * EIMER
        for t in treffer[:20]:
            bsp = [b for b in self.beitraege if b["t"] >= beginn and t["wort"] in woerter(b["text"])]
            t["akut"] = bool(bsp) and sum(1 for b in bsp if _AKUT.search(b["text"])) / len(bsp) >= AKUT_ANTEIL
            t["beispiele"] = [{"did": b["did"], "rkey": b["rkey"], "text": b["text"][:200], "t": b["t"]} for b in bsp[-4:]]
            t["seit"] = bsp[0]["t"] if bsp else beginn
        return [t for t in treffer[:20] if t["akut"]][:8]

    def name(self, did):
        """Der lesbare Kontoname zu einer Konto-Nummer (wird nur fuer die Ausgabe nachgeschlagen)."""
        if did in self.namen:
            return self.namen[did]
        try:
            with urllib.request.urlopen("https://plc.directory/" + did, timeout=6) as a:
                for n in json.loads(a.read()).get("alsoKnownAs", []):
                    if n.startswith("at://"):
                        self.namen[did] = n[5:]
                        return n[5:]
        except Exception:
            pass
        return ""

    def ausgabe(self):
        neueste = self.beitraege[-HOECHSTENS:]
        nachschlagen = 0
        liste = []
        for b in reversed(neueste):
            name = self.namen.get(b["did"], "")
            if not name and nachschlagen < 40 and not b.get("antwort"):
                name = self.name(b["did"])
                nachschlagen += 1
            e = dict(b)
            e["name"] = name
            liste.append(e)
        auff = self.auffaellig()
        for t in auff:
            for bsp in t.get("beispiele", []):
                bsp["name"] = self.name(bsp["did"])
        return {"stand": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "laeuft_seit": datetime.fromtimestamp(self.start, timezone.utc).isoformat(timespec="seconds"),
                "gelesen_seit_start": self.gelesen, "beitraege": liste, "auffaellig": auff}


def git(*teile, pruefen=True):
    umgebung = dict(os.environ, GIT_SSH_COMMAND=f"ssh -i {SCHLUESSEL} -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new")
    return subprocess.run(["git", "-C", str(AUSGABE_ORDNER), *teile], env=umgebung, check=pruefen,
                          capture_output=True, text=True, timeout=90)


def hochladen(daten):
    """Schreibt strom.json und schiebt sie als einzigen Stand in den Zweig "strom" (ohne Verlauf)."""
    AUSGABE_ORDNER.mkdir(exist_ok=True)
    if not (AUSGABE_ORDNER / ".git").exists():
        git("init", "-q", "-b", "strom")
        git("config", "user.name", "Berlin-Radar Mitleser")
        git("config", "user.email", "mitleser@users.noreply.github.com")
        git("remote", "add", "origin", ZIEL)
    (AUSGABE_ORDNER / "strom.json").write_text(
        json.dumps(daten, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    git("add", "strom.json")
    hat_stand = git("rev-parse", "HEAD", pruefen=False).returncode == 0
    git("commit", "-q", "--amend" if hat_stand else "--allow-empty-message", "-m", "Bluesky-Strom")
    erg = git("push", "-q", "-f", "origin", "strom", pruefen=False)
    if erg.returncode != 0:
        print("Hochladen fehlgeschlagen:", erg.stderr.strip()[-300:], flush=True)
    return erg.returncode == 0


def eigener_stand():
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


async def lesen(speicher):
    import websockets
    versuch = 0
    while True:
        adresse = JETSTREAM[versuch % len(JETSTREAM)] + "/subscribe?wantedCollections=app.bsky.feed.post"
        try:
            async with websockets.connect(adresse, max_size=2 ** 22, ping_interval=30, open_timeout=30) as ws:
                print("verbunden mit", adresse, flush=True)
                versuch = 0
                async for nachricht in ws:
                    try:
                        speicher.aufnehmen(json.loads(nachricht))
                    except Exception as e:  # ein kaputter Beitrag darf nichts anhalten
                        print("Beitrag uebersprungen:", e, flush=True)
        except Exception as e:
            print("Verbindung verloren:", e, flush=True)
        versuch += 1
        await asyncio.sleep(min(60, 3 * versuch))


async def regelmaessig(speicher):
    schleife = asyncio.get_running_loop()
    stand_am_start, runde = eigener_stand(), 0
    while True:
        await asyncio.sleep(120)
        runde += 1
        try:
            speicher.aufraeumen()
            daten = await schleife.run_in_executor(None, speicher.ausgabe)
            ok = await schleife.run_in_executor(None, hochladen, daten)
            speicher.sichern()
            print(f"{daten['stand']} gelesen {speicher.gelesen}, Berlin-Beitraege {len(speicher.beitraege)}, "
                  f"auffaellig {[t['wort'] for t in daten['auffaellig']]}, hochgeladen {ok}", flush=True)
        except Exception as e:
            print("Fehler in der Runde:", e, flush=True)
        if runde % 15 == 0:  # alle 30 Minuten: neue Fassung vom GitHub-Projekt holen, bei Aenderung neu starten
            try:
                subprocess.run(["git", "-C", str(PROJEKT), "pull", "-q", "--ff-only"], timeout=120, check=False)
                if eigener_stand() != stand_am_start:
                    print("Neue Fassung geholt, starte neu.", flush=True)
                    speicher.sichern()
                    os._exit(0)  # systemd startet das Programm sofort wieder
            except Exception as e:
                print("Aktualisieren fehlgeschlagen:", e, flush=True)


async def haupt():
    speicher = Speicher()
    await asyncio.gather(lesen(speicher), regelmaessig(speicher))


if __name__ == "__main__":
    try:
        asyncio.run(haupt())
    except KeyboardInterrupt:
        sys.exit(0)
