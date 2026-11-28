#!/usr/bin/env python3
"""BERLIN-RADAR: holt Schlagzeilen aus den Feeds in quellen.json und schreibt daten.json.

Braucht nur Python, keine Zusatzpakete.
- Eine Quelle, die nicht antwortet, wird dreimal versucht. Klappt es nicht, bleiben
  ihre Meldungen vom letzten Lauf stehen und sie wird unter "fehler" vermerkt.
- "Breaking" zeigt nur Primaerquellen (Behoerden, Parlamente, amtliche Warnungen).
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


def lies_feed(url, art="rss"):
    if art == "nina":
        return lies_nina(url)
    wurzel = ET.fromstring(hole_roh(url))
    eintraege = []
    for knoten in wurzel.iter():
        if lokal(knoten.tag) not in ("item", "entry"):
            continue
        titel = sauber(kind_text(knoten, "title"))
        link = link_von(knoten)
        if not titel or not link.startswith("https://"):
            continue
        text = sauber(kind_text(knoten, "description") or kind_text(knoten, "summary"))[:400]
        eintraege.append({"titel": titel, "link": link, "zeit": zeit_von(knoten), "text": text})
    return eintraege


def woerter(titel):
    t = titel.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        t = t.replace(a, b)
    return {w for w in re.findall(r"[a-z0-9]{4,}", t) if w not in FUELLWOERTER}


def aehnlich(a, b):
    """Zwei Schlagzeilen meinen dasselbe Thema, wenn sie genug wichtige Woerter teilen."""
    gemeinsam = a & b
    if len(gemeinsam) < 2:
        return False
    return len(gemeinsam) / len(a | b) >= 0.25 or len(gemeinsam) >= 4


def themen_finden(meldungen):
    """Fasst Meldungen zum selben Thema zusammen. Jede Meldung: titel, quelle, link, zeit."""
    themen = []
    for m in sorted(meldungen, key=lambda m: m["zeit"], reverse=True):
        w = woerter(m["titel"])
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
            m = {"titel": e["titel"], "quelle": quelle["name"], "link": e["link"],
                 "zeit": zeit.isoformat(timespec="seconds"), "_text": e.get("text", "")}
            if quelle.get("warnung"):
                m["warnung"] = True
            if quelle.get("nicht_breaking"):
                m["_nicht_breaking"] = True
            if nur_gesehen:
                m["gesehen"] = True
            fertig.append(m)
        return fertig

    # 1. Die normalen Rubriken
    rubriken, vergeben = [], set()
    for rubrik in plan["rubriken"]:
        if "stichwoerter" in rubrik:  # Themen-Rubrik, wird weiter unten aus dem Pool gefuellt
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
                if m["link"] not in vergeben:
                    vergeben.add(m["link"])
                    meldungen.append(m)
        meldungen.sort(key=lambda m: m["zeit"], reverse=True)
        grenze_anzahl = rubrik.get("max", maximal)
        for m in meldungen[grenze_anzahl:]:
            vergeben.discard(m["link"])
        rubriken.append({"id": rubrik["id"], "name": rubrik["name"], "meldungen": meldungen[:grenze_anzahl]})

    # 2. Der Presse-Pool: breite Quellen fuer die Themen-Reiter
    pool = {}
    for quelle in plan.get("pool", []):
        for m in hole(quelle, "Pool") or []:
            pool.setdefault(m["link"], m)
    for r in rubriken:
        if r["id"] not in ("sport", "kultur"):
            for m in r["meldungen"]:
                pool.setdefault(m["link"], m)

    # 3. Primaerquellen: Behoerden, Parlamente, Gerichte, amtliche Warnungen
    amtlich = {}
    for quelle in plan.get("primaer", []):
        neu = hole(quelle, "Amtlich")
        if neu is None:  # ausgefallen: Meldungen vom letzten Lauf behalten
            neu = [m for m in alt_rubriken.get("amtlich", []) if m["quelle"] == quelle["name"]
                   and datetime.fromisoformat(m["zeit"]) >= grenze]
        for m in neu:
            amtlich.setdefault(m["link"], m)
    amtlich = sorted(amtlich.values(), key=lambda m: m["zeit"], reverse=True)

    # 4. Themen-Reiter: per Stichwort aus Presse-Pool und Primaerquellen
    sperre = stichwort_pruefer([w if w.endswith("*") else w + "*" for w in plan.get("themen_ohne_woerter", ["zzzz"])])
    ohne_adr = plan.get("breaking", {}).get("ohne_adressen", [])
    alle = dict(pool)
    for m in amtlich:
        alle.setdefault(m["link"], m)
    for rubrik, ziel in zip(plan["rubriken"], rubriken):
        if "stichwoerter" not in rubrik:
            continue
        passt = stichwort_pruefer(rubrik["stichwoerter"])
        # Nur die Schlagzeile zaehlt: Treffer im Vorspann brachten zu viele Fehltreffer
        treffer = [m for m in alle.values() if passt(m["titel"]) and not sperre(m["titel"])
                   and not any(teil in m["link"] for teil in ohne_adr)]
        treffer.sort(key=lambda m: m["zeit"], reverse=True)
        ziel["meldungen"] = treffer[:rubrik.get("max", maximal)]
        print(f"Thema {rubrik['name']:20} {len(treffer)} Treffer")

    # 5. Breaking. Die Presse bestimmt, welches Thema gross ist (je mehr Quellen, desto weiter oben).
    #    Verlinkt wird die Primaerquelle, wenn es zu dem Thema eine gibt, sonst eine frei lesbare Quelle.
    #    Amtliche Warnungen stehen immer ganz oben.
    b = plan.get("breaking", {})
    anzahl = b.get("anzahl", 6)
    try:
        bekannt_bezahlt = {l for l, v in json.loads((ORDNER / "paywall.json").read_text(encoding="utf-8")).items() if v}
    except (OSError, ValueError):
        bekannt_bezahlt = set()
    frei_zuerst = b.get("frei_zuerst", ["Tagesschau", "Deutschlandfunk", "rbb24", "Deutsche Welle"])
    kandidaten = [m for m in pool.values()
                  if not sperre(m["titel"]) and not any(teil in m["link"] for teil in ohne_adr)]
    themen = [t for t in themen_finden(kandidaten) if len(t["quellen"]) >= b.get("min_quellen", 2)]
    themen.sort(key=lambda t: (len(t["quellen"]), t["neueste"]["zeit"]), reverse=True)
    amtlich_w = [(woerter(m["titel"]), m) for m in amtlich]

    breaking = [dict(m) for m in amtlich if m.get("warnung")]
    drin = {m["link"] for m in breaking}
    for t in themen:
        if len(breaking) >= anzahl:
            break
        original = next((m for w, m in amtlich_w if len(w) >= 2 and any(aehnlich(w, w2) for w2 in t["woerter"])), None)
        if original:
            wahl = dict(original, amtlich=True)
        else:
            lesbar = [m for m in t["meldungen"] if m["link"] not in bekannt_bezahlt] or t["meldungen"]
            wahl = dict(next((m for m in lesbar if m["quelle"] in frei_zuerst), lesbar[0]))
        if wahl["link"] in drin:
            continue
        drin.add(wahl["link"])
        wahl["auch"] = [q for q in t["quellen"] if q != wahl["quelle"]]
        wahl["anzahl"] = len(t["quellen"]) + (1 if original else 0)
        breaking.append(wahl)
    if not breaking:  # nichts gefunden: lieber den letzten Stand zeigen als eine leere Rubrik
        breaking = alt_rubriken.get("breaking", [])
    rubriken.insert(0, {"id": "amtlich", "name": "Amtlich", "meldungen": amtlich[:maximal]})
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
        return link, bool(re.search(r'isAccessibleForFree"?\s*:\s*"?false', seite, re.IGNORECASE))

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

    for r in rubriken:
        r["meldungen"] = [ausgabe(m) for m in r["meldungen"]]

    gesamt = sum(len(r["meldungen"]) for r in rubriken)
    if gesamt == 0 and DATEN.exists():
        print("Keine einzige Meldung geholt, alte daten.json bleibt stehen.", file=sys.stderr)
        sys.exit(1)

    ergebnis = {"stand": jetzt.isoformat(timespec="seconds"), "rubriken": rubriken, "fehler": fehler}
    DATEN.write_text(json.dumps(ergebnis, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Fertig: {gesamt} Meldungen, {len(fehler)} Quellen mit Fehler.")
    for m in breaking:
        print("  BREAKING", "WARNUNG" if m.get("warnung") else m.get("anzahl", 1), m["quelle"], m["titel"][:80])


if __name__ == "__main__":
    main()
