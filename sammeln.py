#!/usr/bin/env python3
"""BERLIN-RADAR: holt Schlagzeilen aus den Feeds in quellen.json und schreibt daten.json.

Braucht nur Python, keine Zusatzpakete.
- Eine Quelle, die nicht antwortet, wird dreimal versucht. Klappt es nicht, bleiben
  ihre Meldungen vom letzten Lauf stehen und sie wird unter "fehler" vermerkt.
- "Breaking" wird berechnet: Eilmeldungen zuerst, danach die Themen, ueber die in
  den letzten 48 Stunden die meisten Quellen berichtet haben.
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


def lies_feed(url, versuche=3):
    letzter = None
    for nr in range(versuche):
        try:
            anfrage = urllib.request.Request(url, headers=KOPF)
            with urllib.request.urlopen(anfrage, timeout=25) as antwort:
                roh = antwort.read()
            break
        except Exception as e:
            letzter = e
            time.sleep(2 + 3 * nr)
    else:
        raise letzter
    wurzel = ET.fromstring(roh)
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
            eintraege = lies_feed(quelle["url"])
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

    # 2. Breaking: Eilmeldungen, dann die Themen mit den meisten Quellen
    b = plan.get("breaking", {})
    anzahl = b.get("anzahl", 6)
    breaking, drin = [], set()
    for quelle in b.get("eil", []):
        for m in hole(quelle, "Eil") or []:
            if m["link"] not in drin:
                drin.add(m["link"])
                breaking.append(dict(m, eil=True))
    breaking.sort(key=lambda m: m["zeit"], reverse=True)

    becken = []
    for r in rubriken:
        if r["id"] in b.get("aus_rubriken", []):
            becken.extend(r["meldungen"])
    # Der Pool: breite Quellen, aus denen die Themen-Rubriken per Stichwort gefuellt werden
    pool = {}
    for quelle in plan.get("pool", []):
        for m in hole(quelle, "Pool") or []:
            pool.setdefault(m["link"], m)
    becken.extend(pool.values())
    for r in rubriken:
        if r["id"] not in ("sport", "kultur"):
            for m in r["meldungen"]:
                pool.setdefault(m["link"], m)
    sperre = stichwort_pruefer([w if w.endswith("*") else w + "*" for w in plan.get("themen_ohne_woerter", ["zzzz"])])
    ohne_adr = plan.get("breaking", {}).get("ohne_adressen", [])
    for rubrik, ziel in zip(plan["rubriken"], rubriken):
        if "stichwoerter" not in rubrik:
            continue
        passt = stichwort_pruefer(rubrik["stichwoerter"])
        # Nur die Schlagzeile zaehlt: Treffer im Vorspann brachten zu viele Fehltreffer
        treffer = [m for m in pool.values() if passt(m["titel"]) and not sperre(m["titel"])
                   and not any(teil in m["link"] for teil in ohne_adr)]
        treffer.sort(key=lambda m: m["zeit"], reverse=True)
        ziel["meldungen"] = treffer[:rubrik.get("max", maximal)]
        print(f"Thema {rubrik['name']:20} {len(treffer)} Treffer")
    ohne = b.get("ohne_adressen", [])  # z. B. Sport soll nicht in Breaking landen
    einmalig = {}
    for m in becken:
        if any(teil in m["link"] for teil in ohne):
            continue
        if not any(wort in m["titel"].lower() for wort in b.get("ohne_woerter", [])):
            einmalig.setdefault(m["link"], m)
    themen = [t for t in themen_finden(list(einmalig.values())) if len(t["quellen"]) >= 2]
    themen.sort(key=lambda t: (len(t["quellen"]), t["neueste"]["zeit"]), reverse=True)
    eil_woerter = [woerter(m["titel"]) for m in breaking]
    for t in themen:
        if len(breaking) >= anzahl:
            break
        m = t["neueste"]
        if m["link"] in drin or any(aehnlich(woerter(m["titel"]), w) for w in eil_woerter if len(w) >= 2):
            continue
        drin.add(m["link"])
        breaking.append(dict(m, anzahl=len(t["quellen"]), auch=[q for q in t["quellen"] if q != m["quelle"]]))
    if not breaking:  # nichts gefunden: lieber den letzten Stand zeigen als eine leere Rubrik
        breaking = [m for m in alt_rubriken.get("breaking", []) if datetime.fromisoformat(m["zeit"]) >= grenze]
    rubriken.insert(0, {"id": "breaking", "name": "Breaking", "meldungen": breaking[:anzahl]})
    for r in rubriken:
        r["meldungen"] = [ausgabe(m) for m in r["meldungen"]]

    gesamt = sum(len(r["meldungen"]) for r in rubriken)
    if gesamt == 0 and DATEN.exists():
        print("Keine einzige Meldung geholt, alte daten.json bleibt stehen.", file=sys.stderr)
        sys.exit(1)

    ergebnis = {"stand": jetzt.isoformat(timespec="seconds"), "rubriken": rubriken, "fehler": fehler}
    DATEN.write_text(json.dumps(ergebnis, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Fertig: {gesamt} Meldungen, {len(fehler)} Quellen mit Fehler.")
    for m in breaking[:anzahl]:
        print("  BREAKING", "EIL" if m.get("eil") else m.get("anzahl"), m["quelle"], m["titel"][:80])


if __name__ == "__main__":
    main()
