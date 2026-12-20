#!/usr/bin/env python3
"""BERLIN-RADAR: holt Schlagzeilen aus den Feeds in quellen.json und schreibt daten.json.

Braucht nur Python, keine Zusatzpakete.
- Eine Quelle, die nicht antwortet, wird dreimal versucht. Klappt es nicht, bleiben
  ihre Meldungen vom letzten Lauf stehen und sie wird unter "fehler" vermerkt.
- "Breaking": nur Berlin, nur wenn genug unabhaengige Redaktionen berichten (siehe breaking_berechnen).
- Bezahl-Artikel werden erkannt und mit "plus" markiert.
"""
import html
import json
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BERLIN_ZEIT = ZoneInfo("Europe/Berlin")

ORDNER = Path(__file__).resolve().parent
QUELLEN = ORDNER / "quellen.json"
DATEN = ORDNER / "daten.json"
KOPF = {"User-Agent": "Mozilla/5.0 (compatible; Berlin-Radar/1.0; privates Lernprojekt)"}

# Woerter, die fuer den Themenvergleich nichts aussagen
FUELLWOERTER = set("""
aber alle allem allen aller alles also andere anderen auch beim bereits bisher dabei damit dann dass
deren dessen deshalb deutlich diese diesem diesen dieser dieses doch dort durch eine einem einen einer
eines erst erste ersten etwa fuer gegen geht gibt haben hatte heute hier immer jetzt kann kein keine
koennen kommt laut mehr mehrere muss nach nicht noch oder ohne schon sehr sein seine seinen seiner
seit sich sind sollen soll sowie ueber unter viele vier wegen weiter weitere werden wieder will wird
wurde wurden zwei zwischen zum zur drei neue neuen neuer neues nun offenbar warum was wie wer wo
berlin berliner deutschland deutsche deutschen deutscher jahr jahre jahren uhr update liveblog
""".split())


def lokal(tag):
    return tag.rsplit("}", 1)[-1].lower()


def kind_text(knoten, name):
    for k in knoten:
        if lokal(k.tag) == name and k.text:
            return k.text.strip()
    return ""


def link_von(knoten):
    for k in knoten:
        if lokal(k.tag) != "link":
            continue
        if k.text and k.text.strip():
            return k.text.strip()
        if k.get("href") and k.get("rel", "alternate") == "alternate":
            return k.get("href").strip()
    return ""


def zeit_von(knoten):
    for name in ("pubdate", "published", "updated", "date"):
        roh = kind_text(knoten, name)
        if not roh:
            continue
        try:
            d = parsedate_to_datetime(roh)
        except (TypeError, ValueError):
            try:
                d = datetime.fromisoformat(roh.replace("Z", "+00:00"))
            except ValueError:
                continue
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc)
    return None


def sauber(text):
    text = re.sub(r"<[^>]+>", "", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def hole_roh(url, versuche=3, wartezeit=25, hoechstens=None):
    letzter = None
    for nr in range(versuche):
        try:
            anfrage = urllib.request.Request(url, headers=KOPF)
            with urllib.request.urlopen(anfrage, timeout=wartezeit) as antwort:
                return antwort.read(hoechstens) if hoechstens else antwort.read()
        except Exception as e:
            letzter = e
            if nr + 1 < versuche:
                time.sleep(2 + 3 * nr)
    raise letzter


def lies_nina(url):
    """Amtliche Warnungen fuer Berlin (Warn-App NINA des Bundes)."""
    eintraege = []
    for w in json.loads(hole_roh(url)):
        daten = (w.get("payload") or {}).get("data") or {}
        titel = sauber((w.get("i18nTitle") or {}).get("de") or daten.get("headline") or "")
        if not titel or not w.get("id"):
            continue
        zeit = None
        try:
            zeit = datetime.fromisoformat(w.get("sent", "").replace("Z", "+00:00")).astimezone(timezone.utc)
        except ValueError:
            pass
        eintraege.append({"titel": titel, "link": "https://warnung.bund.de/meldungen#" + str(w["id"]),
                          "zeit": zeit, "text": ""})
    return eintraege


def lies_bvg(url):
    """Stoerungsmeldungen der BVG (dieselbe Schnittstelle, die bvg.de selbst nutzt).
    Nur Verkehrsstoerungen, keine Aufzuege. Lange Baustellen fallen ueber die 48-Stunden-Grenze heraus."""
    eintraege, gesehen = [], set()
    seiten = 1
    nr = 0
    while nr < min(seiten, 6):
        adresse = url if nr == 0 else f"{url}?page={nr}"
        daten = json.loads(hole_roh(adresse))
        seiten = int(daten.get("numPages") or 1)
        for e in daten.get("elements", []):
            if e.get("messageType") != "TRAFFIC" or e.get("id") in gesehen:
                continue
            gesehen.add(e.get("id"))
            inhalt = (e.get("content") or [{}])[0]
            kopf = sauber(inhalt.get("headline") or "")
            if not kopf:
                continue
            linien = []
            for gruppe in e.get("lines") or []:
                for liste in gruppe.values():
                    for linie in liste or []:
                        if linie.get("name") and linie["name"] not in linien:
                            linien.append(linie["name"])
            titel = (", ".join(linien[:4]) + ": " if linien else "") + kopf
            zeit = None
            for feld in ("startDate", "modDate"):
                try:
                    zeit = datetime.fromisoformat(e[feld]).astimezone(timezone.utc)
                    break
                except (KeyError, TypeError, ValueError):
                    continue
            eintraege.append({"titel": titel, "link": "https://www.bvg.de/de/verbindungen/stoerungsmeldungen#" + str(e.get("id")),
                              "zeit": zeit, "text": sauber(inhalt.get("content") or "")[:300]})
        nr += 1
    return eintraege


def lies_feuerwehr(url):
    """Die Berliner Feuerwehr hat keinen passenden Feed: ihre Einsatz-Seite wird direkt gelesen.
    Jeder Einsatz hat einen Link "Mehr" mit dem Titel im title-Attribut und davor ein <time>-Feld."""
    seite = hole_roh(url).decode("utf-8", "replace")
    eintraege, gesehen = [], set()
    for t in re.finditer(r'<a\s[^>]*?title="([^"]+)"[^>]*?href="(/aktuelles/einsaetze/[a-z0-9\-]+-\d+/)"', seite, re.I):
        titel, link = sauber(t.group(1)), "https://www.berliner-feuerwehr.de" + t.group(2)
        if len(titel) < 6 or link in gesehen:
            continue
        gesehen.add(link)
        davor = seite[max(0, t.start() - 2500): t.start()]
        zeiten = list(re.finditer(r'<time datetime="(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?', davor))
        zeit = None
        if zeiten:
            z = zeiten[-1]
            jahr, mon, tag, std, mi = z.groups()
            if std is None:  # Uhrzeit steht manchmal als Text hinter dem Datum
                u = re.search(r"(\d{1,2}):(\d{2})\s*Uhr", davor[z.end():])
                std, mi = (u.groups() if u else ("12", "00"))
            zeit = datetime(int(jahr), int(mon), int(tag), int(std), int(mi), tzinfo=BERLIN_ZEIT).astimezone(timezone.utc)
        eintraege.append({"titel": titel, "link": link, "zeit": zeit, "text": ""})
    return eintraege


def lies_feed(url, art="rss"):
    if art == "nina":
        return lies_nina(url)
    if art == "feuerwehr":
        return lies_feuerwehr(url)
    if art == "bvg":
        return lies_bvg(url)
    wurzel = ET.fromstring(hole_roh(url))
    eintraege = []
    for knoten in wurzel.iter():
        if lokal(knoten.tag) not in ("item", "entry"):
            continue
        titel = sauber(kind_text(knoten, "title"))
        link = link_von(knoten)
        if link.startswith("http://"):
            link = "https://" + link[7:]
        if not titel or not link.startswith("https://"):
            continue
        text = sauber(kind_text(knoten, "description") or kind_text(knoten, "summary"))[:400]
        eintraege.append({"titel": titel, "link": link, "zeit": zeit_von(knoten), "text": text})
    return eintraege


import math

# Gewichte fuer den Themenvergleich: seltene Woerter (Namen, Orte, Fachbegriffe) zaehlen mehr
# als haeufige. Wird in main() aus allen Schlagzeilen des Laufs berechnet.
GEWICHT = {}
GEWICHT_STANDARD = 3.0


def stamm(w):
    """Grobe Wortstamm-Bildung, damit 'Linke' und 'Linken' oder 'Brand' und 'Brandes' zusammenpassen."""
    for endung in ("ungen", "ung", "en", "er", "es", "em", "e", "n", "s"):
        if w.endswith(endung) and len(w) - len(endung) >= 4:
            return w[: -len(endung)]
    return w


def woerter(titel, vorspann=""):
    t = (titel + " " + vorspann[:160]).lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        t = t.replace(a, b)
    return {stamm(w) for w in re.findall(r"[a-z0-9]{4,}", t) if w not in FUELLWOERTER}


def gewichte_berechnen(meldungen):
    """Je seltener ein Wort in allen Schlagzeilen vorkommt, desto mehr Gewicht bekommt es."""
    global GEWICHT
    zaehler = {}
    for m in meldungen:
        for w in woerter(m["titel"]):
            zaehler[w] = zaehler.get(w, 0) + 1
    n = max(len(meldungen), 1)
    GEWICHT = {w: math.log(n / (1 + z)) + 1 for w, z in zaehler.items()}


def aehnlich(a, b, schwelle=0.38):
    """Zwei Meldungen meinen dasselbe Thema, wenn sie genug gewichtige Woerter teilen."""
    gemeinsam = a & b
    if len(gemeinsam) < 2:
        return False
    g = lambda menge: sum(GEWICHT.get(w, GEWICHT_STANDARD) for w in menge)
    kleiner = min(g(a), g(b)) or 1
    return g(gemeinsam) / kleiner >= schwelle or len(gemeinsam) >= 5


def woerter_von(m):
    return woerter(m["titel"], m.get("_text", ""))


def themen_finden(meldungen):
    """Fasst Meldungen zum selben Thema zusammen. Jede Meldung: titel, quelle, link, zeit."""
    themen = []
    for m in sorted(meldungen, key=lambda m: m["zeit"], reverse=True):
        w = woerter_von(m)
        if len(w) < 2:
            continue
        for t in themen:
            if any(aehnlich(w, w2) for w2 in t["woerter"]):
                t["meldungen"].append(m)
                t["woerter"].append(w)
                break
        else:
            themen.append({"meldungen": [m], "woerter": [w]})
    for t in themen:
        t["quellen"] = sorted({m["quelle"] for m in t["meldungen"]})
        t["neueste"] = t["meldungen"][0]
    return themen


def stichwort_pruefer(stichwoerter):
    """'Klima*' passt auf Wortanfang (Klimaschutz), 'Xi' nur auf das ganze Wort.
    Woerter ganz in Grossbuchstaben (EU, KI) muessen auch gross geschrieben sein."""
    gross, normal = [], []
    for w in stichwoerter:
        anfang = w.endswith("*")
        kern = re.escape(w.rstrip("*"))
        muster = r"(?<![\wäöüÄÖÜß])" + kern + ("" if anfang else r"(?![\wäöüÄÖÜß])")
        (gross if w.rstrip("*-").isupper() else normal).append(muster)
    r_gross = re.compile("|".join(gross)) if gross else None
    r_normal = re.compile("|".join(normal), re.IGNORECASE) if normal else None

    def passt(text):
        return bool((r_gross and r_gross.search(text)) or (r_normal and r_normal.search(text)))
    return passt


def breaking_berechnen(plan, pool, amtlich, jetzt):
    """Breaking nur mit Berlin-Bezug. Ein Thema loest aus, wenn genug UNABHAENGIGE Redaktionen
    darueber berichten (gleicher Eigentuemer = eine Redaktion, Agenturmeldungen zusammen = eine),
    davon genug aus Berlin und genug bundesweite. Das Thema bleibt stehen, bis ein neues ausloest."""
    cfg = plan.get("breaking", {})
    red = plan.get("redaktionen", {})
    agentur = cfg.get("agentur_muster", [])
    min_ges, min_b, min_n = cfg.get("min_redaktionen", 4), cfg.get("min_berlin", 2), cfg.get("min_bund", 2)
    fenster = jetzt - timedelta(hours=cfg.get("fenster_stunden", 12))
    berlin_ort = stichwort_pruefer(cfg.get("berlin_orte", ["Berlin*"]))
    sperre = stichwort_pruefer([w if w.endswith("*") else w + "*" for w in cfg.get("ohne_woerter", ["zzzz"])])

    def redaktion(m):
        if any(teil in m["link"] for teil in agentur):
            return "Agentur", False
        r = red[m["quelle"]]
        # Als Berliner Redaktion zaehlt ein Artikel nur aus einem reinen Berlin-Feed,
        # oder aus einem gemischten Feed einer Berliner Zeitung, wenn die Schlagzeile einen Berliner Ort nennt
        berliner = bool(m.get("_nur_berlin")) or (bool(m.get("_berlinfeed")) and berlin_ort(m["titel"]))
        return r["gruppe"], berliner

    def bewerte(meldungen):
        themen = []
        for t in themen_finden(meldungen):
            gruppen = {}
            for m in t["meldungen"]:
                g, b = redaktion(m)
                gruppen[g] = gruppen.get(g, False) or b
            nb = sum(1 for v in gruppen.values() if v)
            t.update(gruppen=gruppen, nb=nb, nn=len(gruppen) - nb,
                     # Berlin-Bezug: mindestens zwei Redaktionen nennen Berlin oder einen Berliner Ort in der Schlagzeile
                     berlin=len({redaktion(m)[0] for m in t["meldungen"] if berlin_ort(m["titel"])})
                     >= cfg.get("min_berlin_titel", 2),
                     sport=any(sperre(m["titel"]) for m in t["meldungen"]))
            themen.append(t)
        return themen

    ohne_adr = cfg.get("ohne_adressen", [])
    presse = [m for m in pool.values() if m["quelle"] in red and not any(teil in m["link"] for teil in ohne_adr)]
    frisch = bewerte([m for m in presse if datetime.fromisoformat(m["zeit"]) >= fenster])
    ausgeloest = [t for t in frisch if t["berlin"] and not t["sport"] and len(t["gruppen"]) >= min_ges
                  and t["nb"] >= min_b and t["nn"] >= min_n]
    ausgeloest.sort(key=lambda t: (len(t["gruppen"]), t["neueste"]["zeit"]), reverse=True)

    berlin_amtlich = [m for m in amtlich if m.get("_berlin") and not m.get("warnung")]

    def eintrag(t, art):
        # Verlinkt wird die passende Primaerquelle, sonst eine oeffentlich-rechtliche (immer frei), sonst die erste
        primaer = [m for m in berlin_amtlich
                   if any(aehnlich(woerter_von(m), w) for w in t["woerter"] if len(w) >= 2)]
        bevorzugt = sorted(t["meldungen"], key=lambda m: (m["quelle"] not in ("rbb24", "Tagesschau",
                           "Deutschlandfunk"), m["zeit"]))
        haupt = primaer[0] if primaer else bevorzugt[0]
        quellen = sorted({m["quelle"] for m in t["meldungen"]} - {haupt["quelle"]})
        return {"titel": haupt["titel"], "quelle": haupt["quelle"], "link": haupt["link"], "zeit": haupt["zeit"],
                art: True, "bestaetigt": quellen, "redaktionen": len(t["gruppen"]),
                "_woerter": [sorted(w) for w in t["woerter"][:12]]}

    datei = ORDNER / "breaking.json"
    try:
        stand = json.loads(datei.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stand = {}
    aktuell = stand.get("thema")

    def gleiches_thema(t, gemerkt):
        alte = [set(w) for w in gemerkt.get("_woerter", [])]
        return any(aehnlich(w, a) for w in t["woerter"] for a in alte if len(w) >= 2 and len(a) >= 2)

    protokoll_datei = ORDNER / "breaking-protokoll.json"
    try:
        protokoll = json.loads(protokoll_datei.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        protokoll = []

    if ausgeloest:
        best = ausgeloest[0]
        if aktuell and aktuell.get("breaking") and gleiches_thema(best, aktuell):
            neu = eintrag(best, "breaking")
            neu["seit"] = aktuell.get("seit", jetzt.isoformat(timespec="seconds"))
            neu["bestaetigt"] = sorted((set(neu["bestaetigt"]) | set(aktuell.get("bestaetigt", []))) - {neu["quelle"]})
            neu["redaktionen"] = max(neu["redaktionen"], aktuell.get("redaktionen", 0))
            aktuell = neu
        else:
            aktuell = eintrag(best, "breaking")
            aktuell["seit"] = jetzt.isoformat(timespec="seconds")
            protokoll.append({"zeit": aktuell["seit"], "titel": aktuell["titel"], "ausgeloest": True,
                              "redaktionen": sorted(best["gruppen"])})
            print("NEUES BREAKING:", aktuell["titel"], sorted(best["gruppen"]))
    elif not aktuell or not aktuell.get("breaking"):
        # Noch nie etwas ausgeloest: das groesste Berlin-Thema der letzten 48 Stunden, als Top-Thema gekennzeichnet
        alle = [t for t in bewerte(presse) if t["berlin"] and not t["sport"] and t["nb"] >= 1]
        alle.sort(key=lambda t: (len(t["gruppen"]), t["neueste"]["zeit"]), reverse=True)
        aktuell = eintrag(alle[0], "top") if alle else None

    # Knappe Faelle mitschreiben, um die Schwelle spaeter einzustellen
    for t in frisch:
        if t["berlin"] and not t["sport"] and len(t["gruppen"]) >= 3 and t not in ausgeloest:
            titel = t["neueste"]["titel"]
            if not any(e["titel"] == titel for e in protokoll[-80:]):
                protokoll.append({"zeit": jetzt.isoformat(timespec="seconds"), "titel": titel, "ausgeloest": False,
                                  "redaktionen": sorted(t["gruppen"]), "berlin": t["nb"], "bund": t["nn"]})
    protokoll_datei.write_text(json.dumps(protokoll[-300:], ensure_ascii=False, indent=1), encoding="utf-8")
    datei.write_text(json.dumps({"thema": aktuell}, ensure_ascii=False, indent=1), encoding="utf-8")

    # Fruehwarnung: ein Berlin-Thema, das in kurzer Zeit bei mehreren Redaktionen auftaucht,
    # aber die Breaking-Schwelle noch nicht erreicht hat
    fw = cfg.get("fruehwarnung", {})
    seit_fw = jetzt - timedelta(hours=fw.get("stunden", 2))
    frueh = []
    for t in frisch:
        if t in ausgeloest or not t["berlin"] or t["sport"]:
            continue
        erste = min(datetime.fromisoformat(m["zeit"]) for m in t["meldungen"])
        if erste >= seit_fw and len(t["gruppen"]) >= fw.get("min_redaktionen", 3) and t["nb"] >= fw.get("min_berlin", 1):
            if aktuell and gleiches_thema(t, aktuell):
                continue
            e = eintrag(t, "fruehwarnung")
            e["minuten"] = max(1, round((datetime.fromisoformat(t["neueste"]["zeit"]) - erste).total_seconds() / 60))
            frueh.append(e)
    frueh.sort(key=lambda e: (e["redaktionen"], e["zeit"]), reverse=True)

    warnungen = [m for m in amtlich if m.get("warnung")]
    return warnungen + ([aktuell] if aktuell else []) + frueh[:2]


def grosse_themen(plan, pool, jetzt):
    """Reiter "Große Themen": Geschichten aus Deutschland und der Welt, ueber die viele unabhaengige
    Redaktionen berichten (z. B. ein Urteil in den USA, ein Regierungswechsel, eine Katastrophe).
    Gezaehlt wird wie bei Breaking: gleicher Verlag = eine Redaktion, Agenturmeldungen zusammen = eine.
    Berlin-Themen bleiben in Breaking und Berlin, Sport im Reiter Sport. Sortiert nach Zahl der Redaktionen."""
    cfg = plan.get("grosse_themen", {})
    bcfg = plan.get("breaking", {})
    red = plan.get("redaktionen", {})
    agentur = bcfg.get("agentur_muster", [])
    fenster = jetzt - timedelta(hours=cfg.get("fenster_stunden", 24))
    berlin_ort = stichwort_pruefer(bcfg.get("berlin_orte", ["Berlin*"]))
    sperr_woerter = bcfg.get("ohne_woerter", []) + plan.get("themen_ohne_woerter", [])
    sperre = stichwort_pruefer([w if w.endswith("*") else w + "*" for w in sperr_woerter] or ["zzzz"])
    ohne_adr = bcfg.get("ohne_adressen", [])

    def redaktion(m):
        return "Agentur" if any(teil in m["link"] for teil in agentur) else red[m["quelle"]]["gruppe"]

    presse = [m for m in pool.values() if m["quelle"] in red and datetime.fromisoformat(m["zeit"]) >= fenster
              and not any(teil in m["link"] for teil in ohne_adr) and not sperre(m["titel"])]
    ergebnis = []
    for t in themen_finden(presse):
        gruppen = {redaktion(m) for m in t["meldungen"]}
        if len(gruppen) < cfg.get("min_redaktionen", 4):
            continue
        # Berlin-Thema: mindestens zwei Redaktionen nennen Berlin oder einen Berliner Ort in der Schlagzeile
        if len({redaktion(m) for m in t["meldungen"] if berlin_ort(m["titel"])}) >= bcfg.get("min_berlin_titel", 2):
            continue
        # Verlinkt wird bevorzugt eine frei lesbare Quelle (oeffentlich-rechtlich), sonst die neueste
        frei = ("Tagesschau", "Deutschlandfunk", "Deutsche Welle", "rbb24")
        nach_zeit = sorted(t["meldungen"], key=lambda m: m["zeit"], reverse=True)
        haupt = sorted(nach_zeit, key=lambda m: m["quelle"] not in frei)[0]
        neueste = nach_zeit[0]["zeit"]
        ergebnis.append({"titel": haupt["titel"], "quelle": haupt["quelle"], "link": haupt["link"], "zeit": neueste,
                         "gross": True, "redaktionen": len(gruppen),
                         "bestaetigt": sorted({m["quelle"] for m in t["meldungen"]} - {haupt["quelle"]}),
                         "_text": haupt.get("_text", "")})
    ergebnis.sort(key=lambda e: (e["redaktionen"], e["zeit"]), reverse=True)
    return ergebnis[:cfg.get("max", 15)]


def bezahl_artikel(seite):
    """Liest aus den Artikel-Daten fuer Suchmaschinen (JSON-LD), ob der Haupt-Artikel frei lesbar ist."""
    artikel_typen = {"newsarticle", "article", "reportagenewsarticle", "analysisnewsarticle", "opinionnewsarticle"}
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', seite, re.S | re.I):
        try:
            daten = json.loads(block.strip())
        except ValueError:
            continue
        stapel = daten if isinstance(daten, list) else [daten]
        stapel = stapel + [x for d in stapel if isinstance(d, dict) for x in d.get("@graph", [])]
        for d in stapel:
            if not isinstance(d, dict):
                continue
            typ = d.get("@type")
            typen = {str(x).lower() for x in (typ if isinstance(typ, list) else [typ])}
            if typen & artikel_typen and "isAccessibleForFree" in d:
                wert = d["isAccessibleForFree"]
                return str(wert).lower() in ("false", "0", "no")
    return bool(re.search(r'isAccessibleForFree"?\s*:\s*"?false', seite, re.IGNORECASE))


def buendeln(meldungen, schwelle, stunden=24):
    """Fasst Meldungen zur selben Geschichte zu einem Eintrag zusammen. Vorne steht die neueste frei
    lesbare Meldung, die anderen kommen unter "auch". Verglichen wird nur mit dem ersten Eintrag
    jeder Gruppe, damit sich keine langen Ketten bilden, die verschiedene Geschichten verbinden."""
    gruppen = []
    for m in sorted(meldungen, key=lambda m: m["zeit"], reverse=True):
        w = woerter_von(m)
        zeit = datetime.fromisoformat(m["zeit"])
        for g in gruppen:
            if (abs((g["zeit"] - zeit).total_seconds()) <= stunden * 3600 and len(w) >= 2
                    and aehnlich(w, g["woerter"], schwelle)):
                g["alle"].append(m)
                break
        else:
            gruppen.append({"woerter": w, "zeit": zeit, "alle": [m]})
    ergebnis = []
    for g in gruppen:
        frei = [m for m in g["alle"] if not m.get("plus")]
        kopf = frei[0] if frei else g["alle"][0]
        rest = [x for x in g["alle"] if x is not kopf]
        neu = dict(kopf)
        if rest:
            neu["auch"] = [{"quelle": x["quelle"], "link": x["link"], **({"plus": True} if x.get("plus") else {})}
                           for x in rest]
        ergebnis.append(neu)
    return ergebnis


def ausgabe(m):
    """Nur die Felder, die auf die Seite sollen (ohne den Hilfstext)."""
    return {k: v for k, v in m.items() if not k.startswith("_")}


def main():
    jetzt = datetime.now(timezone.utc)
    plan = json.loads(QUELLEN.read_text(encoding="utf-8"))
    grenze = jetzt - timedelta(hours=plan.get("max_alter_stunden", 48))
    maximal = plan.get("max_pro_rubrik", 40)

    alt = {}
    if DATEN.exists():
        try:
            alt = json.loads(DATEN.read_text(encoding="utf-8"))
        except ValueError:
            alt = {}
    alt_rubriken = {r["id"]: r.get("meldungen", []) for r in alt.get("rubriken", [])}
    gesehen = {m["link"]: m["zeit"] for ms in alt_rubriken.values() for m in ms if m.get("gesehen")}

    fehler = []

    # Klatsch, Promi-Geschichten, Horoskope, Rezepte und Ratgeber-Listen gehoeren nicht ins Radar.
    # Gilt fuer alle Presse-Reiter, nicht fuer Behoerden (Amtlich).
    kl = plan.get("klatsch", {})
    ist_klatsch = stichwort_pruefer(kl.get("woerter", ["zzzz"]))
    klatsch_adr = kl.get("adressen", [])
    berlin_bezug = stichwort_pruefer(plan.get("breaking", {}).get("berlin_orte", ["Berlin*"]))
    aussortiert = []

    def hole(quelle, rubrik_name):
        """Liest einen Feed. Gibt None zurueck, wenn die Quelle nicht antwortet."""
        try:
            eintraege = lies_feed(quelle["url"], quelle.get("art", "rss"))
        except Exception as e:
            fehler.append({"rubrik": rubrik_name, "quelle": quelle["name"], "adresse": quelle["url"], "grund": str(e)[:200]})
            print("FEHLER", quelle["name"], quelle["url"], e, file=sys.stderr)
            return None
        print(f"{rubrik_name:10} {quelle['name']:18} {len(eintraege)} Eintraege")
        fertig = []
        for e in eintraege:
            if e["zeit"]:
                zeit, nur_gesehen = min(e["zeit"], jetzt), False
            else:
                alt_zeit = gesehen.get(e["link"])
                zeit = datetime.fromisoformat(alt_zeit) if alt_zeit else jetzt
                nur_gesehen = True
            if zeit < grenze:
                continue
            if rubrik_name != "Amtlich":
                if ist_klatsch(e["titel"]) or any(t in e["link"] for t in klatsch_adr):
                    aussortiert.append(e["titel"])
                    continue
                # Boulevard-Quellen (z. B. Berliner Kurier): nur Meldungen, die Berlin in der Schlagzeile nennen
                if quelle.get("nur_mit_berlin_bezug") and not berlin_bezug(e["titel"]):
                    continue
            m = {"titel": e["titel"], "quelle": quelle["name"], "link": e["link"],
                 "zeit": zeit.isoformat(timespec="seconds"), "_text": e.get("text", "")}
            if quelle.get("warnung"):
                m["warnung"] = True
            if quelle.get("berlin"):
                m["_berlin"] = True
            if nur_gesehen:
                m["gesehen"] = True
            fertig.append(m)
        return fertig

    # 1. Die normalen Rubriken
    rubriken, vergeben = [], set()
    bs = plan.get("berlin_sport", {})
    ist_sport = stichwort_pruefer(bs.get("woerter", ["zzzz"]))
    berlin_sport = []
    for rubrik in plan["rubriken"]:
        if "stichwoerter" in rubrik or rubrik.get("art") in ("gross", "kiez", "berlin_sport", "bund"):  # wird weiter unten gefuellt
            rubriken.append({"id": rubrik["id"], "name": rubrik["name"], "meldungen": []})
            continue
        meldungen = []
        for quelle in rubrik["quellen"]:
            neu = hole(quelle, rubrik["name"])
            if neu is None:  # Quelle ausgefallen: Meldungen vom letzten Lauf behalten
                neu = [m for m in alt_rubriken.get(rubrik["id"], [])
                       if m["quelle"] == quelle["name"] and datetime.fromisoformat(m["zeit"]) >= grenze]
            elif not neu:
                fehler.append({"rubrik": rubrik["name"], "quelle": quelle["name"], "grund": "keine Eintraege gefunden"})
            for m in neu:
                if rubrik["id"] == "berlin":
                    m["_berlinfeed"] = True
                    if quelle.get("nur_berlin"):
                        m["_nur_berlin"] = True
                if m["link"] in vergeben:
                    continue
                if rubrik["id"] == "berlin" and (any(t in m["link"] for t in bs.get("adressen", []))
                                                 or ist_sport(m["titel"])):
                    berlin_sport.append(m)  # kommt spaeter in den Reiter Sport
                    vergeben.add(m["link"])
                    continue
                vergeben.add(m["link"])
                meldungen.append(m)
        meldungen.sort(key=lambda m: m["zeit"], reverse=True)
        grenze_anzahl = rubrik.get("max", maximal)
        for m in meldungen[grenze_anzahl:]:
            vergeben.discard(m["link"])
        rubriken.append({"id": rubrik["id"], "name": rubrik["name"], "meldungen": meldungen[:grenze_anzahl]})

    # Berliner Vereine: Sport aus den Berlin-Feeds plus Meldungen der Sport-Feeds, die einen Berliner Verein nennen
    ist_verein = stichwort_pruefer(bs.get("vereine", ["zzzz"]))
    for r in rubriken:
        if r["id"] == "sport":
            vereine = [m for m in r["meldungen"] if ist_verein(m["titel"])]
            # Aus den Berlin-Feeds nur, was einen Berliner Verein oder Berlin nennt; der Rest (Darts-WM, Bob-Weltcup …)
            # kommt zu "Alles aus dem Sport"
            aus_berlin = [m for m in berlin_sport if ist_verein(m["titel"]) or berlin_bezug(m["titel"])]
            rest = [m for m in berlin_sport if m not in aus_berlin]
            r["meldungen"] = sorted(r["meldungen"] + rest, key=lambda m: m["zeit"], reverse=True)[:maximal + 10]
            for z in rubriken:
                if z["id"] == "sport_berlin":
                    z["meldungen"] = sorted(aus_berlin + vereine, key=lambda m: m["zeit"], reverse=True)[:maximal]
                    print(f"Berliner Vereine: {len(aus_berlin)} aus Berlin-Feeds, {len(vereine)} aus Sport-Feeds, {len(rest)} zu Sport")

    # 2. Der Presse-Pool: breite Quellen fuer die Themen-Reiter
    pool = {}
    for quelle in plan.get("pool", []):
        for m in hole(quelle, "Pool") or []:
            pool.setdefault(m["link"], m)
    for r in rubriken:
        if r["id"] not in ("sport", "kultur"):
            for m in r["meldungen"]:
                pool.setdefault(m["link"], m)

    if aussortiert:
        print(f"Klatsch aussortiert: {len(set(aussortiert))}")

    # 3. Primaerquellen: Behoerden, Parlamente, Gerichte, amtliche Warnungen
    amtlich = {}
    for quelle in plan.get("primaer", []):
        neu = hole(quelle, "Amtlich")
        if neu is None:  # ausgefallen: Meldungen vom letzten Lauf behalten
            neu = [m for m in alt_rubriken.get("amtlich", []) if m["quelle"] == quelle["name"]
                   and datetime.fromisoformat(m["zeit"]) >= grenze]
        for m in neu:
            amtlich.setdefault(m["link"], m)
    bvg_grund = stichwort_pruefer(plan.get("bvg_gruende", ["Polizei*"]))
    amtlich = [m for m in amtlich.values()
               if m["quelle"] != "BVG" or bvg_grund(m["titel"] + " " + m.get("_text", ""))]
    amtlich = sorted(amtlich, key=lambda m: m["zeit"], reverse=True)

    # 4. Themen-Reiter: per Stichwort aus Presse-Pool und Primaerquellen
    sperre = stichwort_pruefer([w if w.endswith("*") else w + "*" for w in plan.get("themen_ohne_woerter", ["zzzz"])])
    ohne_adr = plan.get("breaking", {}).get("ohne_adressen", [])
    alle = dict(pool)
    for m in amtlich:
        alle.setdefault(m["link"], m)
    gewichte_berechnen(list(alle.values()))
    for rubrik, ziel in zip(plan["rubriken"], rubriken):
        if "stichwoerter" not in rubrik:
            continue
        passt = stichwort_pruefer(rubrik["stichwoerter"])
        eigene_sperre = stichwort_pruefer(rubrik.get("ohne_stichwoerter", ["zzzz"]))
        # Nur die Schlagzeile zaehlt: Treffer im Vorspann brachten zu viele Fehltreffer
        treffer = [m for m in alle.values() if passt(m["titel"]) and not sperre(m["titel"])
                   and not eigene_sperre(m["titel"]) and not any(teil in m["link"] for teil in ohne_adr)]
        if rubrik.get("nur_berlin"):  # Berlin-Unter-Reiter (Wohnen, Verkehr, Ausgehen): nur Meldungen mit Berlin-Bezug
            treffer = [m for m in treffer if m.get("_nur_berlin") or m.get("_berlin") or berlin_bezug(m["titel"])]
        treffer.sort(key=lambda m: m["zeit"], reverse=True)
        ziel["meldungen"] = treffer[:rubrik.get("max", maximal)]
        print(f"Thema {rubrik['name']:20} {len(treffer)} Treffer")

    # 5. Breaking und Amtlich (Amtlich = Berliner Primaerquellen: Polizei, Feuerwehr, Senat, Warnungen)
    breaking = breaking_berechnen(plan, pool, amtlich, jetzt)
    for r in rubriken:
        if r["id"] == "gross":
            r["meldungen"] = grosse_themen(plan, pool, jetzt)
            print(f"Große Themen: {len(r['meldungen'])}")
    amtlich_berlin = [m for m in amtlich if m.get("_berlin")]
    # Bundestag & Regierung: die bundesweiten Primaerquellen (Bundestag, Bundesregierung, Bundesrat)
    for rubrik, ziel in zip(plan["rubriken"], rubriken):
        if rubrik.get("art") == "bund":
            namen = set(rubrik.get("aus_quellen", []))
            ziel["meldungen"] = [m for m in amtlich if m["quelle"] in namen][:rubrik.get("max", maximal)]
            print(f"{rubrik['name']}: {len(ziel['meldungen'])}")
    rubriken.insert(0, {"id": "amtlich", "name": "Polizei, Feuerwehr & Ämter", "meldungen": amtlich_berlin[:maximal]})
    # Live aus dem Netz (Bluesky, Mastodon): unbestaetigt, getrennt von Breaking und Amtlich
    try:
        from live_netz import live_aus_dem_netz
        alt_live = alt_rubriken.get("live", alt_rubriken.get("augenzeugen", []))
        live, live_protokoll, live_fehler = live_aus_dem_netz(alt_live, jetzt)
        fehler.extend(live_fehler)
        # Haben Presse oder Behoerden das Thema inzwischen aufgegriffen? Dann als "bestaetigt" markieren.
        from live_netz import abgleich
        schlagzeilen = list(amtlich_berlin) + [m for r in rubriken if r["id"] == "berlin" for m in r["meldungen"]]
        abgleich(live, schlagzeilen)
        for zeile in live_protokoll:
            print(zeile)
    except Exception as e:  # ein Fehler hier darf den Rest der Seite nie aufhalten
        print("FEHLER Live aus dem Netz", e, file=sys.stderr)
        live = alt_rubriken.get("live", [])
        fehler.append({"rubrik": "Live aus dem Netz", "quelle": "alle", "grund": str(e)[:200]})
    rubriken.insert(1, {"id": "live", "name": "Live aus dem Netz", "meldungen": live})

    # Mein Kiez: Berliner Meldungen (Presse, Behoerden, Live aus dem Netz), die einen Bezirk oder Ortsteil nennen.
    # Die Seite filtert dann nach dem Bezirk, den man gewaehlt hat.
    bezirk_pruefer = {name: stichwort_pruefer(orte + ([] if name == "Mitte" else [name]))
                      for name, orte in plan.get("bezirke", {}).items()}
    if bezirk_pruefer:
        kiez, schon = [], set()
        quellen_kiez = list(amtlich_berlin) + list(live) + [m for r in rubriken if r["id"] in ("berlin", "wohnen", "verkehr", "ausgehen") for m in r["meldungen"]]
        for m in quellen_kiez:
            if m["link"] in schon:
                continue
            text = m["titel"] + " " + m.get("_text", "")[:400]
            treffer = [name for name, passt in bezirk_pruefer.items() if passt(text)]
            if treffer:
                schon.add(m["link"])
                kiez.append(dict(m, bezirke=treffer))
        kiez.sort(key=lambda m: m["zeit"], reverse=True)
        for r in rubriken:
            if r["id"] == "kiez":
                r["meldungen"] = kiez[:150]
                print(f"Mein Kiez: {len(kiez)} Meldungen mit Bezirk")
    rubriken.insert(0, {"id": "breaking", "name": "Breaking", "meldungen": breaking})

    # 6. Bezahlschranken erkennen. Viele Verlage schreiben in ihre Seiten fuer Suchmaschinen,
    #    ob ein Artikel frei lesbar ist ("isAccessibleForFree"). Das Ergebnis wird gemerkt,
    #    damit jeder Artikel nur einmal geprueft wird.
    merker_datei = ORDNER / "paywall.json"
    try:
        merker = json.loads(merker_datei.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        merker = {}
    verlage = set(plan.get("paywall_quellen", []))
    sichtbar = {m["link"]: m for r in rubriken for m in r["meldungen"] if m["quelle"] in verlage}
    offen = [l for l in sichtbar if l not in merker][:plan.get("paywall_pruefungen_pro_lauf", 120)]

    def pruefe(link):
        try:
            seite = hole_roh(link, versuche=1, wartezeit=12, hoechstens=600000).decode("utf-8", "replace")
        except Exception:
            return link, None  # nicht erreichbar: beim naechsten Lauf noch einmal
        return link, bezahl_artikel(seite)

    if offen:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as helfer:
            for link, ergebnis in helfer.map(pruefe, offen):
                if ergebnis is not None:
                    merker[link] = ergebnis
    merker = {l: v for l, v in merker.items() if l in sichtbar}
    merker_datei.write_text(json.dumps(merker, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    bezahlt = 0
    for r in rubriken:
        for m in r["meldungen"]:
            if merker.get(m["link"]):
                m["plus"] = True
                bezahlt += 1
    print(f"Bezahlschranke: {len(offen)} neu geprueft, {sum(1 for v in merker.values() if v)} von {len(merker)} Artikeln sind Bezahl-Artikel")

    # 7. Gleiche Geschichten in einer Liste zu einem Eintrag buendeln (nicht in Breaking und Amtlich)
    for r in rubriken:
        if r["id"] not in ("breaking", "amtlich", "live", "gross"):
            vorher = len(r["meldungen"])
            r["meldungen"] = buendeln(r["meldungen"], plan.get("buendeln_schwelle", 0.5))
            if vorher != len(r["meldungen"]):
                print(f"Buendeln {r['name']:20} {vorher} -> {len(r['meldungen'])}")

    for r in rubriken:
        r["meldungen"] = [ausgabe(m) for m in r["meldungen"]]

    gesamt = sum(len(r["meldungen"]) for r in rubriken)
    if gesamt == 0 and DATEN.exists():
        print("Keine einzige Meldung geholt, alte daten.json bleibt stehen.", file=sys.stderr)
        sys.exit(1)

    ergebnis = {"stand": jetzt.isoformat(timespec="seconds"), "reiter": plan.get("reiter", []),
                "rubriken": rubriken, "fehler": fehler}
    DATEN.write_text(json.dumps(ergebnis, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Fertig: {gesamt} Meldungen, {len(fehler)} Quellen mit Fehler.")
    for m in breaking:
        art = "WARNUNG" if m.get("warnung") else ("BREAKING" if m.get("breaking") else "TOP")
        print(" ", art, m.get("redaktionen", ""), m["quelle"], m["titel"][:80], m.get("bestaetigt", ""))


if __name__ == "__main__":
    main()
