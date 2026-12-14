"""BERLIN-RADAR: Reiter "Live aus dem Netz" – Beitraege aus Bluesky und Mastodon.

Hier steht nichts Bestaetigtes. Gesucht werden Beitraege von Menschen in Berlin, die gerade
etwas Ungewoehnliches hoeren oder sehen (Knall, Rauch, Sirenen, Hubschrauber, Stromausfall ...).
Schreiben mehrere verschiedene Leute in kurzer Zeit ueber dasselbe, entsteht oben eine "Haeufung".

- Bluesky: Die Suche braucht eine Anmeldung. Liegen bei GitHub die Geheimnisse BSKY_HANDLE und
  BSKY_APP_PASSWORD, meldet sich das Skript damit an. Sonst wird ein Umweg ohne Anmeldung versucht,
  der jederzeit wegfallen kann.
- Mastodon: Die oertliche Zeitleiste von berlin.social und der Hashtag #berlin gehen ohne Konto.
- Reddit sperrt Abrufe von GitHub aus (Test vom 12.12.2026: 403/429), deshalb fehlt es hier.
"""
import html as _html
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

KOPF = {"User-Agent": "Mozilla/5.0 (compatible; Berlin-Radar/1.0; privates Lernprojekt)"}

# Woerter, die auf ein Live-Ereignis hindeuten. * = beliebige Endung.
SIGNALE = {
    "Knall": ["knall*", "geknallt", "gerumst", "rums", "wumms", "bang*", "boom"],
    "Explosion": ["explosion*", "explodiert*", "detonation*", "verpuffung"],
    "Rauch": ["rauchwolke*", "rauchsäule*", "qualm*", "smoke"],
    "Brand": ["großbrand", "es brennt", "brennt es", "brennt in", "brennt am", "brennt an", "brennt im",
              "brennt gerade", "feuer in", "feuer am", "feuer im", "flammen", "feuerwehreinsatz"],
    "Sirenen": ["sirene*", "martinshorn", "blaulicht", "sirens"],
    "Hubschrauber": ["hubschrauber*", "helikopter*", "heli", "helicopter*"],
    "Schüsse": ["schüsse", "schuss", "geschossen", "schießerei", "gunshot*", "shots"],
    "Gewalt": ["messerangriff", "messerattacke", "messerstecherei", "niedergestochen", "erstochen", "stichverletzung*",
               "angeschossen", "erschossen", "amok*", "geiselnahme", "stabbing", "stabbed"],
    "Anschlag": ["anschlag", "brandanschlag", "sabotage", "bombe", "bombendrohung", "sprengsatz"],
    "Polizeieinsatz": ["polizeieinsatz", "großeinsatz", "polizeiaufgebot", "absperrung", "abgesperrt", "evakuiert*", "evakuierung"],
    "Stromausfall": ["stromausfall", "kein strom", "blackout", "power outage", "power cut"],
    "Gasgeruch": ["gasgeruch", "riecht nach gas", "gas leak"],
    "Erschütterung": ["erschütterung", "vibriert", "erdbeben", "beben"],
}
# Wer so fragt, hat meist gerade selbst etwas mitbekommen
FRAGEN = ["was war das", "hat jemand", "habt ihr", "wer weiß", "weiß jemand", "anyone know", "anyone hear",
          "what was that", "did anyone", "gerade eben", "grade eben", "eben gerade", "gerade ein", "grad ein"]

BEZIRKE = ["Mitte", "Wedding", "Moabit", "Tiergarten", "Friedrichshain", "Kreuzberg", "Pankow", "Prenzlauer Berg",
           "Weißensee", "Charlottenburg", "Wilmersdorf", "Spandau", "Steglitz", "Zehlendorf", "Tempelhof",
           "Schöneberg", "Neukölln", "Treptow", "Köpenick", "Marzahn", "Hellersdorf", "Lichtenberg", "Reinickendorf",
           "Tegel", "Siemensstadt", "Wannsee", "Grunewald", "Westend", "Friedenau", "Lichterfelde", "Mariendorf",
           "Britz", "Rudow", "Adlershof", "Hohenschönhausen", "Gesundbrunnen", "Alexanderplatz", "Ku'damm",
           "Kudamm", "Westhafen", "Jungfernheide", "Halensee", "Ruhleben", "Haselhorst", "Gatow", "Kladow"]

# Bluesky-Suchen: jeweils Berlin + Signalwort, neueste zuerst
BSKY_SUCHEN = ["Berlin Knall", "Berlin Explosion", "Berlin Rauch", "Berlin Feuer", "Berlin brennt",
               "Berlin Sirenen", "Berlin Hubschrauber", "Berlin Stromausfall", "Berlin Polizei Einsatz",
               "Berlin Schüsse", "Berlin explosion loud", "Berlin \"was war das\""]

# Zusaetzlich ohne das Wort "Berlin": Die ersten Beitraege nennen oft nur den Bezirk
# ("Was war das fuer ein Knall in Wilmersdorf?"). Behalten wird davon nur, was einen Bezirk nennt.
BSKY_SUCHEN_BREIT = ["Knall", "geknallt", "Explosion", "Rauchwolke", "Sirenen", "Hubschrauber", "Stromausfall",
                     "\"was war das\"", "Polizeieinsatz"]
# Diese Namen sind auch gewoehnliche Woerter und reichen allein nicht als Berlin-Beleg
MEHRDEUTIG = {"Mitte", "Wedding", "Westend", "Tiergarten", "Grunewald", "Wannsee"}

LAUTERKNALL = "https://lauterknall.com/de/region/berlin"   # Melde-Plattform fuer Knallgeraeusche
LAUTERKNALL_AB = 3          # ab so vielen Meldungen erscheint ein Eintrag
LAUTERKNALL_HAEUFUNG = 10   # ab so vielen gilt er als Haeufung

MASTODON = [
    ("berlin.social", "https://berlin.social/api/v1/timelines/public?local=true&limit=40", True),
    ("berlin.social", "https://berlin.social/api/v1/timelines/tag/berlin?limit=40", False),
    ("mastodon.social", "https://mastodon.social/api/v1/timelines/tag/berlin?limit=40", False),
]

# Nachrichten-Bots und Presse-Konten sind keine Live-Beobachtungen
# Nachrichten-Bots, Presse, dazu Verkehrs- und Behoerdenkonten (die stehen schon unter Amtlich)
_BOT_NAME = re.compile(r"news|bot|ticker|feed|headline|presse|zeitung|rss|bvg|opnv|oepnv|vbb|sbahn|s-bahn|"
                       r"verkehr|info\b|info\.|polizei|feuerwehr", re.I)
_LINK = re.compile(r"https?://|www\.|\b[a-z0-9-]+\.(de|com|net|org)\b", re.I)

# Sprache von Nachrichten ueber Ereignisse anderswo (Opferzahlen, Ausland, Krieg) statt eigener Beobachtung
_FERN = re.compile(r"\btote[nr]?\b|todesopfer|verletzte[nr]?\b|zahl der|laut behörden|staatsanwalt|ukrain|russland|"
                   r"serbien|gaza|israel|iran|libanon|syrien|usa\b|trump|krieg|drohne|rakete|anschlag in|"
                   r"offizieller seite|medienbericht", re.I)

FENSTER_STUNDEN = 6          # so lange bleibt ein Beitrag im Reiter
HAEUFUNG_MINUTEN = 20        # Zeitfenster fuer eine Haeufung
HAEUFUNG_LEUTE = 3           # so viele verschiedene Leute muessen es sein


def _hole(url, kopf=None, daten=None):
    k = dict(KOPF)
    k.update(kopf or {})
    if daten is not None:
        daten = json.dumps(daten).encode()
        k["Content-Type"] = "application/json"
    anfrage = urllib.request.Request(url, headers=k, data=daten)
    with urllib.request.urlopen(anfrage, timeout=20) as antwort:
        return json.loads(antwort.read())


def _muster(wort):
    w = re.escape(wort.lower()).replace(r"\*", r"\w*")
    return re.compile(r"(?<!\w)" + w + r"(?!\w)")


_SIGNAL_MUSTER = {thema: [_muster(w) for w in woerter] for thema, woerter in SIGNALE.items()}
_BEZIRK_MUSTER = [(b, re.compile(r"(?<!\w)" + re.escape(b.lower()) + r"(?!\w)")) for b in BEZIRKE]
# Feuerwerk, Feuerwehr-Uebung usw. sind keine Signale fuer "Brand"
_FEHLTREFFER = re.compile(r"feuerwerk|silvester|böller|feuerzeug|lagerfeuer|kaminfeuer|on fire|fire ?fox|"
                          r"brandenburg|brandneu|brand new|fireworks", re.I)


def themen_von(text):
    t = text.lower()
    gefunden = [thema for thema, muster in _SIGNAL_MUSTER.items() if any(m.search(t) for m in muster)]
    if _FEHLTREFFER.search(t):
        gefunden = [g for g in gefunden if g not in ("Brand", "Knall", "Explosion")]
    return gefunden


def orte_von(text):
    t = text.lower()
    return [b for b, m in _BEZIRK_MUSTER if m.search(t)]


def _zeit(roh):
    try:
        return datetime.fromisoformat(roh.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, AttributeError):
        return None


def _text_kuerzen(text, laenge=220):
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= laenge else text[:laenge - 1].rsplit(" ", 1)[0] + " …"


# ---------- Bluesky ----------

def bluesky(seit, protokoll):
    handle, passwort = os.environ.get("BSKY_HANDLE", "").strip(), os.environ.get("BSKY_APP_PASSWORD", "").strip()
    kopf, basis = {}, "https://api.bsky.app/xrpc/app.bsky.feed.searchposts"  # Umweg ohne Anmeldung
    if handle and passwort:
        handle = handle.lstrip("@")
        if "." not in handle and "@" not in handle:  # nur der Name ohne Endung eingetragen
            handle += ".bsky.social"
        try:
            sitzung = _hole("https://bsky.social/xrpc/com.atproto.server.createSession",
                            daten={"identifier": handle.lstrip("@"), "password": passwort})
            kopf = {"Authorization": "Bearer " + sitzung["accessJwt"]}
            basis = "https://bsky.social/xrpc/app.bsky.feed.searchPosts"
            protokoll.append("Bluesky: angemeldet")
        except Exception as e:
            protokoll.append(f"Bluesky: Anmeldung fehlgeschlagen ({e}), versuche ohne")
    else:
        protokoll.append("Bluesky: keine Zugangsdaten, versuche ohne Anmeldung")

    beitraege, fehler = [], 0
    alle_suchen = [(q, True) for q in BSKY_SUCHEN] + [(q, False) for q in BSKY_SUCHEN_BREIT]
    for suche, mit_berlin in alle_suchen:
        werte = {"q": suche, "sort": "latest", "limit": 50 if mit_berlin else 100,
                 "since": seit.strftime("%Y-%m-%dT%H:%M:%SZ")}
        if not mit_berlin:
            werte["lang"] = "de"
        q = urllib.parse.urlencode(werte)
        try:
            antwort = _hole(basis + "?" + q, kopf)
        except Exception as e:
            fehler += 1
            if fehler == 1:
                protokoll.append(f"Bluesky-Suche fehlgeschlagen: {e}")
            continue
        for p in antwort.get("posts", []):
            rec = p.get("record") or {}
            text = rec.get("text") or ""
            emb = (p.get("embed") or {}).get("$type", "")
            if "external" in emb:  # Beitraege mit Artikel-Link sind fast immer Presse
                continue
            autor = (p.get("author") or {}).get("handle", "")
            if (p.get("author") or {}).get("labels") and any(l.get("val") == "bot" for l in p["author"]["labels"]):
                continue
            rkey = p.get("uri", "").rsplit("/", 1)[-1]
            if not autor or not rkey:
                continue
            beitraege.append({"text": text, "autor": autor, "zeit": _zeit(rec.get("createdAt") or p.get("indexedAt")),
                              "link": f"https://bsky.app/profile/{autor}/post/{rkey}", "netz": "Bluesky",
                              "berlin_sicher": mit_berlin})
    protokoll.append(f"Bluesky: {len(beitraege)} Treffer aus {len(alle_suchen) - fehler} Suchen")
    return beitraege, fehler == len(alle_suchen)


# ---------- LauterKnall ----------

_LK_ARTEN = ["Explosion / Knall", "Unklar / Weiss nicht", "Donner", "Militär / Artillerie", "Überschallknall",
             "Feuerwerk", "Baustelle", "Erdbeben", "Schüsse", "Explosion", "Unklar"]


def lauterknall(jetzt, protokoll):
    """Liest die oeffentliche Berlin-Seite von lauterknall.com (keine Schnittstelle, die ist gesperrt).
    Jedes Ereignis ist ein <article class="lk-event"> mit <time datetime=...>, Art, Anzahl und Ort."""
    anfrage = urllib.request.Request(LAUTERKNALL, headers=KOPF)
    with urllib.request.urlopen(anfrage, timeout=20) as antwort:
        seite = antwort.read(1500000).decode("utf-8", "replace")
    eintraege, gesehen = [], set()
    for t in re.finditer(r'<article class="lk-event.*?</article>', seite, re.S):
        block = t.group(0)
        zeit = re.search(r'<time[^>]*datetime="([^"]+)"', block)
        link = re.search(r'href="(/de/events\?id=[0-9a-f]+)"', block)
        zeit = _zeit(zeit.group(1)) if zeit else None
        if not zeit or not link or link.group(1) in gesehen:
            continue
        gesehen.add(link.group(1))
        titel = re.search(r'<a class="lk-event__title".*?</a>', block, re.S)
        text = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", titel.group(0) if titel else block)))
        anzahl = re.search(r"(\d[\d.']*)\s*[×x]\s*gehört", text)
        anzahl = int(re.sub(r"\D", "", anzahl.group(1))) if anzahl else 1
        staerke = re.search(r"Stärke\s*Ø\s*([\d,.]+)\s*/\s*10", text)
        art = next((a for a in _LK_ARTEN if a in text), "Geräusch")
        ort = re.search(r'<p class="lk-event__place">\s*<strong>([^<]+)</strong>', block)
        eintraege.append({"zeit": zeit, "anzahl": anzahl, "art": art,
                          "ort": _html.unescape(ort.group(1)).strip() if ort else "Berlin",
                          "staerke": staerke.group(1) if staerke else "",
                          "link": "https://lauterknall.com" + link.group(1)})
    if not eintraege:  # Aufbau der Seite geaendert? Ein Ausschnitt hilft bei der Fehlersuche
        i = seite.find("/de/events?id=")
        protokoll.append("LauterKnall-Ausschnitt: " + re.sub(r"\s+", " ", seite[max(0, i - 1500): i + 500] if i >= 0 else seite[:1500]))
    protokoll.append(f"LauterKnall: {len(eintraege)} Eintraege gelesen, groesste: "
                     + ", ".join(f"{e['zeit']:%H:%M} {e['ort']} {e['anzahl']}x"
                                 for e in sorted(eintraege, key=lambda e: -e["anzahl"])[:3]))
    return eintraege


# ---------- Mastodon ----------

def mastodon(protokoll):
    beitraege, ausfaelle = [], 0
    for name, url, oertlich in MASTODON:
        try:
            liste = _hole(url)
        except Exception as e:
            ausfaelle += 1
            protokoll.append(f"Mastodon {name}: {e}")
            continue
        for s in liste:
            if s.get("reblog") or s.get("card") or (s.get("account") or {}).get("bot"):
                continue  # geteilte Beitraege, Artikel-Links und Bots auslassen
            text = re.sub(r"<br\s*/?>|</p>", " ", s.get("content") or "")
            text = re.sub(r"<[^>]+>", "", text)
            text = _html.unescape(text)
            konto = (s.get("account") or {}).get("acct", "")
            if "@" not in konto:
                konto += "@" + name
            beitraege.append({"text": text, "autor": konto, "zeit": _zeit(s.get("created_at")),
                              "link": s.get("url") or s.get("uri"), "netz": "Mastodon",
                              "berlin_sicher": oertlich or "#berlin" in text.lower()})
    protokoll.append(f"Mastodon: {len(beitraege)} Beitraege gelesen")
    return beitraege, ausfaelle == len(MASTODON)


# ---------- Bluesky-Strom vom Server ----------

STROM = Path(__file__).resolve().parent / "strom.json"
STROM_HOECHSTALTER_MIN = 20


def strom_lesen(jetzt, protokoll):
    """Liest strom.json, die der Mitleser auf dem Server (server/mitleser.py) alle zwei Minuten schreibt.
    Gibt (beitraege, auffaellig) zurueck oder (None, []), wenn die Datei fehlt oder veraltet ist."""
    try:
        d = json.loads(STROM.read_text(encoding="utf-8"))
        stand = _zeit(d["stand"])
    except (OSError, ValueError, KeyError):
        protokoll.append("Strom: keine Datei vom Server, nutze die Bluesky-Suche")
        return None, []
    alter = (jetzt - stand).total_seconds() / 60
    if alter > STROM_HOECHSTALTER_MIN:
        protokoll.append(f"Strom: Datei ist {alter:.0f} Min alt (Server haengt?), nutze die Bluesky-Suche")
        return None, []

    def link(x):
        return f"https://bsky.app/profile/{x['did']}/post/{x['rkey']}"

    def zeit(x):
        return datetime.fromtimestamp(x["t"], timezone.utc)

    beitraege = []
    for b in d.get("beitraege", []):
        if b.get("sprache", "")[:2] not in ("", "de", "en"):
            continue
        beitraege.append({"text": b["text"], "autor": b.get("name") or b["did"], "zeit": zeit(b), "link": link(b),
                          "netz": "Bluesky", "berlin_sicher": True, "vom_strom": True,
                          "hat_link": bool(b.get("link")), "antwort": bool(b.get("antwort")),
                          "deutsch": b.get("sprache", "")[:2] == "de"})
    auffaellig = []
    for a in d.get("auffaellig", []):
        bsp = [{"text": x["text"], "link": link(x), "zeit": zeit(x).isoformat(timespec="seconds"),
                "quelle": "Bluesky · @" + (x.get("name") or x["did"])} for x in a.get("beispiele", [])]
        auffaellig.append({"wort": a["wort"], "leute": a["leute"], "beispiele": bsp, "akut": a.get("akut")})
    protokoll.append(f"Strom: {len(beitraege)} Beitraege vom Server (Stand vor {alter:.0f} Min), "
                     f"auffaellig: {[a['wort'] for a in auffaellig]}")
    return beitraege, auffaellig


# ---------- KI als Tuersteher ----------
# Die Regeln oben finden Kandidaten. Eine kleine Gratis-KI (Cloudflare Workers AI) entscheidet dann, ob
# wirklich jemand von einem akuten Ereignis in Berlin berichtet, und schreibt einen Satz dazu.
# Ohne Zugangsdaten (CF_ACCOUNT_ID, CF_API_TOKEN) oder bei einem Fehler gelten nur die Regeln.

KI_MODELLE = ["@cf/meta/llama-3.3-70b-instruct-fp8-fast", "@cf/meta/llama-3.1-8b-instruct-fp8-fast"]
KI_MERKER = Path(__file__).resolve().parent / "ki-merker.json"
KI_FASSUNG = "v2:"               # aendert sich der Auftrag unten, hier hochzaehlen: dann wird alles neu beurteilt
KI_MINDEST_SCHWERE = 2           # gezeigt wird nur, was gross werden kann; Kleines und Oertliches bleibt draussen
KI_HOECHSTENS_PRO_LAUF = 30      # so viele neue Kandidaten werden pro Lauf hoechstens beurteilt
KI_AUFTRAG = """Du pruefst Beitraege aus sozialen Netzen fuer ein Berliner Fruehwarn-Radar.
Entscheide fuer jeden Beitrag: Berichtet hier jemand von einem AKUTEN Ereignis, das gerade oder in den letzten Stunden in Berlin passiert und das Zeug zur Eilmeldung hat? Gemeint sind zum Beispiel: Gewalttat (Messerangriff, Schuesse), Explosion oder raetselhafte Knalle, Grossbrand, grosser Polizei- oder Rettungseinsatz, Stromausfall, Anschlag oder Sabotage, schweres Unglueck, grosse Stoerung, Evakuierung.
KEIN Ereignis sind: politische Meinung, Geschichte, Ausland, Sport, Kultur, Werbung, Witze, Redensarten ("die Stimmung explodiert"), Alltag, gewoehnliche Demos oder deren Ankuendigung, Rueckblicke und Nachrichten ueber Vergangenes, Feuerwerk. KEIN Ereignis sind auch Routine-Meldungen des Nahverkehrs: Bus oder Bahn wird "wegen eines Feuerwehreinsatzes", "Polizeieinsatzes" oder "Notarzteinsatzes" umgeleitet, faellt aus oder faehrt wieder. Das passiert jeden Tag dutzendfach und ist keine Eilmeldung. Ebenso alles, was schon beendet ist.
Schwere: 0 = kein Ereignis, 1 = klein und oertlich (einzelner Einsatz, kleiner Brand, Unfall), 2 = koennte gross werden oder betrifft viele Menschen (Gewalttat mit Verletzten, raetselhafte laute Knalle, grosse Rauchwolke, auffaellig viele Einsatzkraefte, Stromausfall in einem Viertel), 3 = Grosslage fuer die Stadt.
Wenn eine Privatperson gerade selbst etwas Ungewoehnliches hoert oder sieht und fragt, was los ist, ist das mindestens Schwere 2.
Antworte NUR mit einer JSON-Liste, ein Eintrag pro Beitrag, in derselben Reihenfolge:
[{"nr": 1, "ereignis": true, "schwere": 2, "satz": "Kurzer sachlicher deutscher Satz, was los ist und wo."}]
Bei "ereignis": false bleibt "satz" leer. Erfinde nichts dazu, was nicht im Beitrag steht."""


def _ki_fragen(texte, protokoll):
    """Schickt bis zu 10 Texte an die KI. Gibt eine Liste von Urteilen zurueck oder None bei einem Fehler."""
    konto, token = os.environ.get("CF_ACCOUNT_ID", "").strip(), os.environ.get("CF_API_TOKEN", "").strip()
    if not konto or not token:
        return None
    frage = "\n".join(f"{i + 1}. {re.sub(chr(10), ' ', t)[:500]}" for i, t in enumerate(texte))
    for modell in KI_MODELLE:
        try:
            antwort = _hole(f"https://api.cloudflare.com/client/v4/accounts/{konto}/ai/run/{modell}",
                            kopf={"Authorization": "Bearer " + token},
                            daten={"messages": [{"role": "system", "content": KI_AUFTRAG},
                                                {"role": "user", "content": frage}],
                                   "max_tokens": 900, "temperature": 0})
            ergebnis = antwort.get("result") or {}
            roh = ergebnis.get("response")
            if roh is None and ergebnis.get("choices"):
                roh = ergebnis["choices"][0]["message"]["content"]
            if isinstance(roh, (list, dict)):
                liste = roh
            else:
                roh = re.sub(r"<think>.*?</think>", "", str(roh), flags=re.S)
                liste = json.loads(roh[roh.index("["): roh.rindex("]") + 1])
            if isinstance(liste, dict):
                liste = [liste]
            urteile = {int(u.get("nr", i + 1)): u for i, u in enumerate(liste) if isinstance(u, dict)}
            if len(urteile) < len(texte):
                raise ValueError(f"nur {len(urteile)} von {len(texte)} Urteilen")
            return [{"ok": bool(urteile[i + 1].get("ereignis")), "schwere": int(urteile[i + 1].get("schwere") or 0),
                     "satz": str(urteile[i + 1].get("satz") or "")[:200]} for i in range(len(texte))]
        except Exception as e:
            protokoll.append(f"KI {modell.rsplit('/', 1)[-1]}: {str(e)[:160]}")
    return None


def ki_pruefen(kandidaten, jetzt, protokoll):
    """kandidaten: Liste von (schluessel, text). Gibt {schluessel: urteil} fuer alles zurueck, was beurteilt ist.
    Jeder Kandidat wird nur einmal gefragt, das Ergebnis steht in ki-merker.json."""
    try:
        merker = json.loads(KI_MERKER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        merker = {}
    offen = [(k, t) for k, t in kandidaten if k not in merker][:KI_HOECHSTENS_PRO_LAUF]
    gefragt = 0
    for i in range(0, len(offen), 10):
        teil = offen[i:i + 10]
        urteile = _ki_fragen([t for _, t in teil], protokoll)
        if urteile is None:
            break
        for (k, _), u in zip(teil, urteile):
            u["t"] = jetzt.isoformat(timespec="seconds")
            merker[k] = u
            gefragt += 1
    grenze = (jetzt - timedelta(hours=48)).isoformat(timespec="seconds")
    merker = {k: u for k, u in merker.items() if u.get("t", "") >= grenze}
    KI_MERKER.write_text(json.dumps(merker, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    if kandidaten:
        hat = sum(1 for k, _ in kandidaten if k in merker)
        protokoll.append(f"KI: {gefragt} neu beurteilt, {hat} von {len(kandidaten)} Kandidaten haben ein Urteil"
                         + ("" if os.environ.get("CF_API_TOKEN") else " (keine Zugangsdaten, es gelten nur die Regeln)"))
    return {k: merker[k] for k, _ in kandidaten if k in merker}


# ---------- Abgleich mit Presse und Behoerden ----------

_STARK = ("knall", "explosion", "stromausfall", "schüsse", "schuss", "messer", "anschlag", "großbrand", "evaku",
          "sabotage", "bombe")


def _kernwoerter(text):
    return {w for w in re.findall(r"[a-zäöüß]{5,}", text.lower())
            if w not in ("berlin", "berliner", "berlins", "meldungen", "leute", "gerade", "heute", "polizei",
                         "ursache", "unklar", "stärke", "einem", "einer", "nicht", "schon", "immer", "wieder")}


def abgleich(live, schlagzeilen):
    """Markiert Live-Eintraege, die Presse oder Behoerden spaeter aufgegriffen haben ("bestaetigt")."""
    for m in live:
        if m.get("bestaetigt_durch"):
            continue
        text = m["titel"] + " " + m.get("ki_satz", "") + " " + " ".join(b["titel"] for b in m.get("beispiele", []))
        eigene = _kernwoerter(text)
        beginn = datetime.fromisoformat(m.get("seit") or m["zeit"])
        beste = None
        for s in schlagzeilen:
            try:
                wann = datetime.fromisoformat(s["zeit"])
            except (KeyError, ValueError):
                continue
            if not (beginn - timedelta(minutes=30) <= wann <= beginn + timedelta(hours=12)):
                continue
            fremde = _kernwoerter(s["titel"])
            gemeinsam = {a for a in eigene for b in fremde if a.startswith(b) or b.startswith(a)}
            stark = any(g.startswith(x) or x.startswith(g) for g in gemeinsam for x in _STARK)
            genauer_ort = any(re.search(r"(straße|strasse|platz|allee|damm|brücke|bahnhof|ufer|chaussee)$", g)
                              for g in gemeinsam)   # dieselbe Strasse in beiden: sehr wahrscheinlich dasselbe Ereignis
            if len(gemeinsam) >= 2 or stark or genauer_ort:
                if beste is None or wann < beste[0]:
                    beste = (wann, s)
        if beste:
            wann, s = beste
            m["bestaetigt_durch"] = {"quelle": s["quelle"], "titel": s["titel"][:140], "link": s["link"],
                                     "zeit": s["zeit"]}
            vorsprung = round((wann - beginn).total_seconds() / 60)
            if vorsprung > 0:
                m["vorsprung_min"] = vorsprung
    return live


# ---------- Zusammenfuehren ----------

def live_aus_dem_netz(alt_meldungen, jetzt):
    """Gibt (meldungen, protokoll, fehler) zurueck. Meldungen: erst Haeufungen, dann Einzelbeitraege."""
    protokoll, fehler = [], []
    seit = jetzt - timedelta(hours=FENSTER_STUNDEN)
    strom, auffaellig = strom_lesen(jetzt, protokoll)
    if strom is None:   # Server liefert gerade nicht: wie frueher ueber die Suche
        roh, bs_aus = bluesky(seit, protokoll)
    else:
        roh, bs_aus = strom, False
    m_roh, ma_aus = mastodon(protokoll)
    roh += m_roh
    if bs_aus:
        fehler.append({"rubrik": "Live aus dem Netz", "quelle": "Bluesky", "grund": "Suche nicht erreichbar"})
    if ma_aus:
        fehler.append({"rubrik": "Live aus dem Netz", "quelle": "Mastodon", "grund": "nicht erreichbar"})

    knall = []
    try:
        roh_knall = sorted((e for e in lauterknall(jetzt, protokoll) if e["zeit"] >= seit), key=lambda e: e["zeit"])
        # Meldungen aus mehreren Stadtteilen, die zeitlich zusammenhaengen (Luecke hoechstens 30 Min), sind ein Ereignis
        gruppen = []
        for e in roh_knall:
            if gruppen and e["zeit"] - gruppen[-1][-1]["zeit"] <= timedelta(minutes=30):
                gruppen[-1].append(e)
            else:
                gruppen.append([e])
        for g in gruppen:
            summe = sum(e["anzahl"] for e in g)
            if summe < LAUTERKNALL_AB:
                continue
            groesste = max(g, key=lambda e: e["anzahl"])
            art = "Knall, Ursache unklar" if groesste["art"].startswith("Unklar") else groesste["art"]
            orte = {}
            for e in g:
                if e["ort"] != "Berlin":
                    orte[e["ort"]] = orte.get(e["ort"], 0) + e["anzahl"]
            ort_text = ", ".join(sorted(orte, key=orte.get, reverse=True)[:4]) or "Berlin"
            minuten = round((g[-1]["zeit"] - g[0]["zeit"]).total_seconds() / 60)
            m = {"titel": f"{summe} Meldungen: {art} · {ort_text}"
                          + (f" (Stärke {groesste['staerke']} von 10)" if groesste["staerke"] else ""),
                 "quelle": "LauterKnall", "link": groesste["link"],
                 "zeit": g[-1]["zeit"].isoformat(timespec="seconds"), "seit": g[0]["zeit"].isoformat(timespec="seconds"),
                 "unbestaetigt": True, "signale": [], "orte": [], "_autor": "lauterknall", "_summe": summe}
            if summe >= LAUTERKNALL_HAEUFUNG:
                m.update({"haeufung": True, "leute": summe})
                if minuten:
                    m["minuten"] = minuten
            knall.append(m)
    except Exception as e:
        protokoll.append(f"LauterKnall: {e}")
        fehler.append({"rubrik": "Live aus dem Netz", "quelle": "LauterKnall", "grund": str(e)[:200]})
        knall = [dict(m, _autor="lauterknall") for m in alt_meldungen
                 if m.get("quelle") == "LauterKnall" and datetime.fromisoformat(m["zeit"]) >= seit]
    knall.sort(key=lambda m: m["zeit"], reverse=True)

    neu, gesehen, texte = [], set(), set()
    for b in roh:
        if not b["zeit"] or b["zeit"] < seit or not b["link"] or b["link"] in gesehen:
            continue
        if _BOT_NAME.search(b["autor"]) or _LINK.search(b["text"]) or b.get("hat_link"):
            continue  # Presse, Bots und geteilte Artikel
        kern = re.sub(r"\W+", "", b["text"].lower())[:80]
        if kern in texte:
            continue  # derselbe Text von mehreren Konten
        texte.add(kern)
        themen = themen_von(b["text"])
        if not themen and not b.get("vom_strom"):
            continue  # ausserhalb des Stroms zaehlt nur, was ein Signalwort enthaelt
        if not themen and (b.get("antwort") or not b.get("deutsch") or len(b["text"]) < 25):
            continue  # Antworten, Fremdsprachiges und Kurzes ohne Signalwort sind meist Geplauder
        if _FERN.search(b["text"]):
            continue
        orte = orte_von(b["text"])
        frage = any(f in b["text"].lower() for f in FRAGEN)
        klein = b["text"].lower()
        # Strikt Berlin: Der Text muss Berlin oder einen Bezirk nennen. Einzige Ausnahme: jemand auf dem
        # Berliner Server berlin.social fragt gerade selbst nach ("was war das?", "hat jemand ...").
        eindeutig = [o for o in orte if o not in MEHRDEUTIG]
        if not (eindeutig or "berlin" in klein or b.get("vom_strom") or (b["netz"] == "Mastodon" and b["berlin_sicher"] and frage
                                              and "#berlin" not in klein)):
            continue
        buchstaben = [c for c in b["text"] if c.isalpha()]
        if len(buchstaben) > 20 and sum(c.isupper() for c in buchstaben) / len(buchstaben) > 0.7:
            continue  # fast alles in Grossbuchstaben: Werbung, Songtexte, Geschrei
        gesehen.add(b["link"])
        neu.append({"titel": _text_kuerzen(b["text"]), "quelle": f"{b['netz']} · @{b['autor']}",
                    "link": b["link"], "zeit": min(b["zeit"], jetzt).isoformat(timespec="seconds"),
                    "unbestaetigt": True, "signale": themen, "orte": orte,
                    **({"frage": True} if frage else {}), "_autor": b["autor"]})

    # Faellt eine Quelle aus, bleiben ihre Beitraege vom letzten Lauf stehen
    for m in alt_meldungen:
        if m.get("quelle") == "LauterKnall" or m.get("quelle") == "Häufung im Netz" or m["link"] in gesehen:
            continue
        netz = m.get("quelle", "").split(" ·")[0]
        if (netz == "Bluesky" and bs_aus) or (netz == "Mastodon" and ma_aus):
            if datetime.fromisoformat(m["zeit"]) >= seit:
                m = dict(m)
                m["_autor"] = m["quelle"].split("@", 1)[-1]
                neu.append(m)
                gesehen.add(m["link"])

    neu.sort(key=lambda m: m["zeit"], reverse=True)

    # KI als Tuersteher: Beitraege mit Signalwort und auffaellige Woerter sind nur Kandidaten
    def wort_schluessel(a):
        return KI_FASSUNG + "wort:" + a["wort"] + ":" + (a["beispiele"][0]["link"] if a.get("beispiele") else "")

    kandidaten = [(KI_FASSUNG + m["link"], m["titel"]) for m in neu if m.get("signale")]
    kandidaten += [(wort_schluessel(a), " / ".join(x["text"][:160] for x in a["beispiele"]))
                   for a in auffaellig if a.get("akut") and a.get("beispiele")]
    urteile = ki_pruefen(kandidaten, jetzt, protokoll)
    abgelehnt = 0
    for m in list(neu):
        u = urteile.get(KI_FASSUNG + m["link"])
        if u is None:
            continue           # noch kein Urteil (KI nicht erreichbar): die Regeln gelten weiter
        if not u["ok"] or u["schwere"] < KI_MINDEST_SCHWERE:
            neu.remove(m)
            abgelehnt += 1
        else:
            m["ki_satz"], m["schwere"] = u["satz"], u["schwere"]
    if abgelehnt:
        protokoll.append(f"KI: {abgelehnt} Beitraege aussortiert (kein akutes oder nur ein kleines Ereignis)")
    haeufungen = haeufungen_finden(neu, jetzt)
    # Auffaellige Woerter aus dem Strom: mehrere Leute schreiben ploetzlich ein sonst seltenes Wort
    schon = " ".join(h["titel"].lower() for h in haeufungen)
    for a in auffaellig:
        bsp = a.get("beispiele") or []
        u = urteile.get(wort_schluessel(a))
        if u is not None and (not u["ok"] or u["schwere"] < KI_MINDEST_SCHWERE):
            continue  # die KI sieht darin kein oder nur ein kleines Ereignis
        if not bsp or not a.get("akut") or a["wort"] in schon or len({re.sub(r"\W+", "", x["text"].lower())[:60] for x in bsp}) < 2:
            continue  # ohne Beispiele oder immer derselbe Text (Kettenpost)
        haeufungen.append({
            "titel": f"{a['leute']} Leute schreiben gerade „{a['wort']}“ in Beiträgen zu Berlin",
            "quelle": "Häufung im Netz", "link": bsp[-1]["link"], "zeit": bsp[-1]["zeit"], "seit": bsp[0]["zeit"],
            "haeufung": True, "unbestaetigt": True, "leute": a["leute"], "minuten": 20,
            "beispiele": [{"titel": x["text"][:140], "link": x["link"], "quelle": x["quelle"]} for x in bsp],
            **({"ki_satz": u["satz"], "schwere": u["schwere"]} if u else {})})
    # LauterKnall und Posts gemeinsam zaehlen: Knall-Meldungen dort und Knall-Posts zur selben Zeit sind ein Ereignis
    for k in knall:
        von = datetime.fromisoformat(k.get("seit") or k["zeit"]) - timedelta(minutes=30)
        bis = datetime.fromisoformat(k["zeit"]) + timedelta(minutes=30)
        dazu = [m for m in neu if {"Knall", "Explosion"} & set(m.get("signale", []))
                and von <= datetime.fromisoformat(m["zeit"]) <= bis]
        leute = {m["_autor"] for m in dazu}
        if not leute:
            continue
        summe = k.get("_summe", 0)
        k["titel"] += f" · dazu {len(leute)} " + ("Post" if len(leute) == 1 else "Posts")
        k["beispiele"] = [{"titel": m["titel"][:140], "link": m["link"], "quelle": m["quelle"]} for m in dazu[:4]]
        satz = next((m["ki_satz"] for m in dazu if m.get("ki_satz")), "")
        if satz:
            k["ki_satz"] = satz
        if not k.get("haeufung") and summe + len(leute) >= 5:
            k.update({"haeufung": True, "leute": summe + len(leute)})
        elif k.get("haeufung"):
            k["leute"] = summe + len(leute)
        # eine eigene Haeufung aus denselben Posts waere doppelt
        links = {m["link"] for m in dazu}
        haeufungen = [h for h in haeufungen if h.get("quelle") != "Häufung im Netz"
                      or not any(b["link"] in links for b in h.get("beispiele", []))]
    mit_signal = [m for m in neu if m.get("signale")]
    ohne_signal = [m for m in neu if not m.get("signale")]
    protokoll.append(f"Live aus dem Netz: {len(mit_signal)} Beitraege mit Signalwort, {len(ohne_signal)} weitere "
                     f"zu Berlin, {len(haeufungen)} Haeufungen")
    oben = sorted(haeufungen + [m for m in knall if m.get("haeufung")], key=lambda m: m["zeit"], reverse=True)
    # Beitraege ohne Signalwort werden nicht gezeigt (waren fast nur Politik und Geplauder); sie zaehlen
    # aber auf dem Server weiter mit, wenn es um auffaellige Woerter geht.
    rest = sorted(mit_signal[:40] + [m for m in knall if not m.get("haeufung")],
                  key=lambda m: m["zeit"], reverse=True)
    return oben + rest, protokoll, fehler


def haeufungen_finden(beitraege, jetzt):
    """Mindestens HAEUFUNG_LEUTE verschiedene Leute schreiben innerhalb von HAEUFUNG_MINUTEN ueber dasselbe Signal."""
    ergebnis, benutzt = [], set()
    fenster = timedelta(minutes=HAEUFUNG_MINUTEN)
    for thema in SIGNALE:
        passende = sorted((b for b in beitraege if thema in b.get("signale", [])), key=lambda b: b["zeit"])
        beste = None
        for i, start in enumerate(passende):
            t0 = datetime.fromisoformat(start["zeit"])
            gruppe = [b for b in passende[i:] if datetime.fromisoformat(b["zeit"]) - t0 <= fenster]
            leute = {b["_autor"] for b in gruppe}
            if len(leute) >= HAEUFUNG_LEUTE and (beste is None or len(leute) > beste[0]):
                beste = (len(leute), gruppe)
        if not beste:
            continue
        anzahl, gruppe = beste
        if all(b["link"] in benutzt for b in gruppe):
            continue  # dieselben Beitraege schon unter einem anderen Signal gezaehlt
        benutzt.update(b["link"] for b in gruppe)
        orte = {}
        for b in gruppe:
            for o in b.get("orte", []):
                orte[o] = orte.get(o, 0) + 1
        ort_text = (" · vor allem " + ", ".join(sorted(orte, key=orte.get, reverse=True)[:3])) if orte else ""
        erste = datetime.fromisoformat(gruppe[0]["zeit"])
        letzte = datetime.fromisoformat(gruppe[-1]["zeit"])
        minuten = max(1, round((letzte - erste).total_seconds() / 60))
        ergebnis.append({
            "titel": f"{anzahl} Leute melden „{thema}“ in Berlin innerhalb von {minuten} Min{ort_text}",
            "quelle": "Häufung im Netz", "link": gruppe[-1]["link"],
            "zeit": gruppe[-1]["zeit"], "seit": gruppe[0]["zeit"],
            "haeufung": True, "unbestaetigt": True, "leute": anzahl, "minuten": minuten,
            "beispiele": [{"titel": b["titel"][:140], "link": b["link"], "quelle": b["quelle"]} for b in gruppe[-4:]],
            **({"ki_satz": next(b["ki_satz"] for b in reversed(gruppe) if b.get("ki_satz")),
                "schwere": max(b.get("schwere", 0) for b in gruppe)}
               if any(b.get("ki_satz") for b in gruppe) else {}),
        })
    ergebnis.sort(key=lambda h: h["zeit"], reverse=True)
    return ergebnis
