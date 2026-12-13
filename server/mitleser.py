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


def git(*teile, pruefen=True, ordner=None):
    umgebung = dict(os.environ, GIT_SSH_COMMAND=f"ssh -i {SCHLUESSEL} -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new")
    return subprocess.run(["git", "-C", str(ordner or AUSGABE_ORDNER), *teile], env=umgebung, check=pruefen,
                          capture_output=True, text=True, timeout=90)


def hochladen(daten, zweig="strom", datei="strom.json"):
    """Schreibt die Datei und schiebt sie als einzigen Stand in den Zweig (ohne Verlauf)."""
    ordner = AUSGABE_ORDNER if zweig == "strom" else HEIM / (zweig + "-ausgabe")
    ordner.mkdir(exist_ok=True)
    if not (ordner / ".git").exists():
        git("init", "-q", "-b", zweig, ordner=ordner)
        git("config", "user.name", "Berlin-Radar Mitleser", ordner=ordner)
        git("config", "user.email", "mitleser@users.noreply.github.com", ordner=ordner)
        git("remote", "add", "origin", ZIEL, ordner=ordner)
    (ordner / datei).write_text(json.dumps(daten, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    if zweig == "alarm":
        # GitHub startet bei einem Push den Ablauf, der IM geschobenen Zweig liegt. Deshalb reist er mit.
        ablauf = ordner / ".github" / "workflows"
        ablauf.mkdir(parents=True, exist_ok=True)
        (ablauf / "sammeln.yml").write_bytes((PROJEKT / ".github" / "workflows" / "sammeln.yml").read_bytes())
        git("add", ".github", ordner=ordner)
    git("add", datei, ordner=ordner)
    hat_stand = git("rev-parse", "HEAD", pruefen=False, ordner=ordner).returncode == 0
    git("commit", "-q", "--amend" if hat_stand else "--allow-empty-message", "-m", zweig, ordner=ordner)
    erg = git("push", "-q", "-f", "origin", zweig, pruefen=False, ordner=ordner)
    if erg.returncode != 0:
        print("Hochladen fehlgeschlagen:", erg.stderr.strip()[-300:], flush=True)
    return erg.returncode == 0


def eigener_stand():
    """Aendert sich eine dieser Dateien im GitHub-Projekt, startet der Mitleser neu."""
    h = hashlib.sha256()
    for name in ("server/mitleser.py", "sammeln.py", "live_netz.py", "quellen.json"):
        try:
            h.update((PROJEKT / name).read_bytes())
        except OSError:
            pass
    return h.hexdigest()


# ---------- Waechter: amtliche Quellen und LauterKnall im Minutentakt ----------
# GitHub sammelt nur alle 5 bis 10 Minuten. Der Waechter schaut jede Minute bei Polizei, Feuerwehr,
# Bundespolizei, den amtlichen Warnungen und bei LauterKnall nach. Taucht dort etwas Neues auf, schiebt er
# eine kleine Datei in den Zweig "alarm". Das stoesst bei GitHub sofort einen Sammel-Lauf an.

WAECHTER_QUELLEN = ("Warnung (NINA)", "Polizei Berlin", "Feuerwehr Berlin", "Bundespolizei Berlin")
ALARM_ABSTAND = 240          # hoechstens ein Alarm alle 4 Minuten
LAUTERKNALL_ALARM_AB = 5     # so viele Knall-Meldungen in 30 Minuten loesen einen Alarm aus


class Waechter:
    def __init__(self):
        self.bekannt = None          # Links, die schon gesehen wurden (None = erste Runde, noch nichts melden)
        self.knall_stand = 0
        self.letzter_alarm = 0
        self.runde = 0
        self.gruende = []

    def pruefen(self, auffaellige_woerter):
        """Eine Runde. Gibt eine Liste von Gruenden zurueck, wenn es etwas Neues gibt."""
        sys.path.insert(0, str(PROJEKT)) if str(PROJEKT) not in sys.path else None
        import sammeln
        import live_netz
        self.runde += 1
        plan = json.loads((PROJEKT / "quellen.json").read_text(encoding="utf-8"))
        gesehen, gruende = set(), []
        for q in plan.get("primaer", []):
            if q.get("name") not in WAECHTER_QUELLEN:
                continue
            try:
                roh = sammeln.hole_roh  # nur ein Versuch und kurze Wartezeit, damit die Runde nicht haengt
                sammeln.hole_roh = lambda url, versuche=1, wartezeit=12, hoechstens=None: roh(url, 1, 12, hoechstens)
                try:
                    eintraege = sammeln.lies_feed(q["url"], q.get("art", "rss"))
                finally:
                    sammeln.hole_roh = roh
            except Exception as e:
                if self.runde % 30 == 1:
                    print("Waechter:", q["name"], "nicht erreichbar:", str(e)[:100], flush=True)
                continue
            for e in eintraege:
                gesehen.add(e["link"])
                if self.bekannt is not None and e["link"] not in self.bekannt:
                    gruende.append(f"{q['name']}: {e['titel'][:100]}")
        if self.bekannt is None:
            self.bekannt = set()
        self.bekannt |= gesehen
        if len(self.bekannt) > 5000:
            self.bekannt = set(list(self.bekannt)[-3000:])

        if self.runde % 2 == 0:  # LauterKnall nur jede zweite Minute, die Seite ist klein
            try:
                jetzt = datetime.now(timezone.utc)
                frisch = sum(e["anzahl"] for e in live_netz.lauterknall(jetzt, [])
                             if (jetzt - e["zeit"]).total_seconds() < 1800)
                if frisch >= LAUTERKNALL_ALARM_AB and frisch >= self.knall_stand + 5:
                    gruende.append(f"LauterKnall: {frisch} Meldungen in 30 Minuten")
                    self.knall_stand = frisch
                elif frisch < LAUTERKNALL_ALARM_AB:
                    self.knall_stand = 0
            except Exception as e:
                if self.runde % 30 == 2:
                    print("Waechter: LauterKnall nicht erreichbar:", str(e)[:100], flush=True)

        for w in auffaellige_woerter:
            if w not in self.bekannt:
                self.bekannt.add(w)
                gruende.append("Auffälliges Wort bei Bluesky: " + w.split(":", 1)[-1])
        return gruende


async def waechter_schleife(speicher):
    schleife = asyncio.get_running_loop()
    w = Waechter()
    while True:
        await asyncio.sleep(60)
        try:
            woerter_jetzt = ["wort:" + t["wort"] for t in speicher.auffaellig()]
            gruende = await asyncio.wait_for(schleife.run_in_executor(None, w.pruefen, woerter_jetzt), timeout=150)
            w.gruende = (w.gruende + gruende)[-10:]
            if w.gruende and jetzt_s() - w.letzter_alarm >= ALARM_ABSTAND:
                daten = {"zeit": datetime.now(timezone.utc).isoformat(timespec="seconds"), "gruende": w.gruende}
                ok = await schleife.run_in_executor(None, hochladen, daten, "alarm", "alarm.json")
                print("ALARM:", w.gruende, "hochgeladen", ok, flush=True)
                w.letzter_alarm, w.gruende = jetzt_s(), []
        except Exception as e:
            print("Waechter-Fehler:", str(e)[:200], flush=True)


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
    await asyncio.gather(lesen(speicher), regelmaessig(speicher), waechter_schleife(speicher))


if __name__ == "__main__":
    try:
        asyncio.run(haupt())
    except KeyboardInterrupt:
        sys.exit(0)
