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
_BOT_NAME = re.compile(r"news|bot|ticker|feed|headline|presse|zeitung|rss", re.I)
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
    Jeder Eintrag endet mit einem Link .../de/events?id=..., davor stehen Uhrzeit, Art, Anzahl und Ort."""
    from zoneinfo import ZoneInfo
    berlin = ZoneInfo("Europe/Berlin")
    anfrage = urllib.request.Request(LAUTERKNALL, headers=KOPF)
    with urllib.request.urlopen(anfrage, timeout=20) as antwort:
        seite = antwort.read(1500000).decode("utf-8", "replace")
    seite = re.sub(r"<script.*?</script>|<style.*?</style>", " ", seite, flags=re.S | re.I)
    eintraege, gesehen, ende_davor = [], set(), 0
    for t in re.finditer(r'href="((?:https://lauterknall\.com)?/de/events\?id=[0-9a-f]{16,})"', seite):
        link = t.group(1)
        if link.startswith("/"):
            link = "https://lauterknall.com" + link
        block = seite[max(ende_davor, t.start() - 6000): t.start()]
        ende_davor = t.end()
        if link in gesehen:
            continue
        gesehen.add(link)
        text = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", block)))
        uhr = list(re.finditer(r"(?:(\d{1,2})\.(\d{1,2})\.\s*)?\b(\d{1,2}):(\d{2})\b", text))
        if not uhr:
            continue
        u = uhr[0]
        rest = text[u.end():]
        tag, monat, std, mi = u.groups()
        heute = jetzt.astimezone(berlin)
        try:
            zeit = heute.replace(hour=int(std), minute=int(mi), second=0, microsecond=0)
            if tag:
                zeit = zeit.replace(month=int(monat), day=int(tag))
        except ValueError:
            continue
        if zeit > heute + timedelta(minutes=5):
            zeit -= timedelta(days=1 if not tag else 365)
        anzahl = re.search(r"(\d[\d.']*)\s*[×x]\s*gehört", rest)
        anzahl = int(re.sub(r"\D", "", anzahl.group(1))) if anzahl else 1
        staerke = re.search(r"Stärke\s*Ø\s*([\d,.]+)\s*/\s*10", rest)
        art = next((a for a in _LK_ARTEN if a in rest), "Geräusch")
        ort = re.search(r"([A-ZÄÖÜ][\wäöüß\-]+(?: [A-ZÄÖÜ][\wäöüß\-]+)?)\s*·\s*Berlin", rest)
        ort = ort.group(1) if ort else "Berlin"
        eintraege.append({"zeit": zeit.astimezone(timezone.utc), "anzahl": anzahl, "art": art, "ort": ort,
                          "staerke": staerke.group(1) if staerke else "", "link": link})
    if not eintraege:  # Aufbau der Seite geaendert? Ein Ausschnitt hilft bei der Fehlersuche
        i = seite.find("events?id=")
        protokoll.append("LauterKnall-Ausschnitt: " + re.sub(r"\s+", " ", seite[max(0, i - 1500): i + 200] if i >= 0 else seite[:1500]))
    protokoll.append(f"LauterKnall: {len(eintraege)} Eintraege gelesen"
                     + (f", z. B. {eintraege[0]['zeit']:%H:%M} {eintraege[0]['art']} {eintraege[0]['ort']} {eintraege[0]['anzahl']}x"
                        if eintraege else ""))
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


# ---------- Zusammenfuehren ----------

def live_aus_dem_netz(alt_meldungen, jetzt):
    """Gibt (meldungen, protokoll, fehler) zurueck. Meldungen: erst Haeufungen, dann Einzelbeitraege."""
    protokoll, fehler = [], []
    seit = jetzt - timedelta(hours=FENSTER_STUNDEN)
    roh, bs_aus = bluesky(seit, protokoll)
    m_roh, ma_aus = mastodon(protokoll)
    roh += m_roh
    if bs_aus:
        fehler.append({"rubrik": "Live aus dem Netz", "quelle": "Bluesky", "grund": "Suche nicht erreichbar"})
    if ma_aus:
        fehler.append({"rubrik": "Live aus dem Netz", "quelle": "Mastodon", "grund": "nicht erreichbar"})

    knall = []
    try:
        for e in lauterknall(jetzt, protokoll):
            if e["zeit"] < seit or e["anzahl"] < LAUTERKNALL_AB:
                continue
            art = "Knall, Ursache unklar" if e["art"].startswith("Unklar") else e["art"]
            m = {"titel": f"{e['anzahl']} Meldungen: {art} · {e['ort']}"
                          + (f" (Stärke {e['staerke']} von 10)" if e["staerke"] else ""),
                 "quelle": "LauterKnall", "link": e["link"], "zeit": e["zeit"].isoformat(timespec="seconds"),
                 "unbestaetigt": True, "signale": [], "orte": [], "_autor": "lauterknall"}
            if e["anzahl"] >= LAUTERKNALL_HAEUFUNG:
                m.update({"haeufung": True, "leute": e["anzahl"]})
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
        if _BOT_NAME.search(b["autor"]) or _LINK.search(b["text"]):
            continue  # Presse, Bots und geteilte Artikel
        kern = re.sub(r"\W+", "", b["text"].lower())[:80]
        if kern in texte:
            continue  # derselbe Text von mehreren Konten
        texte.add(kern)
        themen = themen_von(b["text"])
        if not themen:
            continue
        if _FERN.search(b["text"]):
            continue
        orte = orte_von(b["text"])
        frage = any(f in b["text"].lower() for f in FRAGEN)
        klein = b["text"].lower()
        # Strikt Berlin: Der Text muss Berlin oder einen Bezirk nennen. Einzige Ausnahme: jemand auf dem
        # Berliner Server berlin.social fragt gerade selbst nach ("was war das?", "hat jemand ...").
        eindeutig = [o for o in orte if o not in MEHRDEUTIG]
        if not (eindeutig or "berlin" in klein or (b["netz"] == "Mastodon" and b["berlin_sicher"] and frage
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
        if m.get("haeufung") or m.get("quelle") == "LauterKnall" or m["link"] in gesehen:
            continue
        netz = m.get("quelle", "").split(" ·")[0]
        if (netz == "Bluesky" and bs_aus) or (netz == "Mastodon" and ma_aus):
            if datetime.fromisoformat(m["zeit"]) >= seit:
                m = dict(m)
                m["_autor"] = m["quelle"].split("@", 1)[-1]
                neu.append(m)
                gesehen.add(m["link"])

    neu.sort(key=lambda m: m["zeit"], reverse=True)
    haeufungen = haeufungen_finden(neu, jetzt)
    protokoll.append(f"Live aus dem Netz: {len(neu)} Beitraege, {len(haeufungen)} Haeufungen")
    oben = sorted(haeufungen + [m for m in knall if m.get("haeufung")], key=lambda m: m["zeit"], reverse=True)
    rest = sorted(neu[:40] + [m for m in knall if not m.get("haeufung")], key=lambda m: m["zeit"], reverse=True)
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
        })
    ergebnis.sort(key=lambda h: h["zeit"], reverse=True)
    return ergebnis
