#!/usr/bin/env python3
"""BERLIN-RADAR: holt Schlagzeilen aus den Feeds in quellen.json und schreibt daten.json.

Braucht nur Python, keine Zusatzpakete. Eine Quelle, die nicht antwortet,
wird uebersprungen und unter "fehler" in daten.json vermerkt.
"""
import html
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

ORDNER = Path(__file__).resolve().parent
QUELLEN = ORDNER / "quellen.json"
DATEN = ORDNER / "daten.json"
KOPF = {"User-Agent": "Mozilla/5.0 (compatible; Berlin-Radar/1.0; privates Lernprojekt)"}


def lokal(tag):
    """Tag-Name ohne Namensraum: '{http://...}entry' -> 'entry'."""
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


def lies_feed(url):
    anfrage = urllib.request.Request(url, headers=KOPF)
    with urllib.request.urlopen(anfrage, timeout=20) as antwort:
        roh = antwort.read()
    wurzel = ET.fromstring(roh)
    eintraege = []
    for knoten in wurzel.iter():
        if lokal(knoten.tag) not in ("item", "entry"):
            continue
        titel = sauber(kind_text(knoten, "title"))
        link = link_von(knoten)
        if not titel or not link.startswith("https://"):
            continue
        eintraege.append({"titel": titel, "link": link, "zeit": zeit_von(knoten)})
    return eintraege


def main():
    jetzt = datetime.now(timezone.utc)
    plan = json.loads(QUELLEN.read_text(encoding="utf-8"))
    grenze = jetzt - timedelta(hours=plan.get("max_alter_stunden", 48))
    maximal = plan.get("max_pro_rubrik", 40)

    # Zeiten merken, zu denen eine Meldung ohne eigene Uhrzeit zuerst gesehen wurde
    gesehen = {}
    if DATEN.exists():
        try:
            alt = json.loads(DATEN.read_text(encoding="utf-8"))
            for rubrik in alt.get("rubriken", []):
                for m in rubrik.get("meldungen", []):
                    if m.get("gesehen"):
                        gesehen[m["link"]] = m["zeit"]
        except (ValueError, KeyError):
            pass

    fehler, rubriken, vergeben = [], [], set()
    for rubrik in plan["rubriken"]:
        meldungen = []
        for quelle in rubrik["quellen"]:
            try:
                eintraege = lies_feed(quelle["url"])
            except Exception as e:  # eine kaputte Quelle darf den Lauf nicht stoppen
                fehler.append({"rubrik": rubrik["name"], "quelle": quelle["name"], "grund": str(e)[:200]})
                print("FEHLER", quelle["name"], quelle["url"], e, file=sys.stderr)
                continue
            if not eintraege:
                fehler.append({"rubrik": rubrik["name"], "quelle": quelle["name"], "grund": "keine Eintraege gefunden"})
            print(f"{rubrik['name']:10} {quelle['name']:18} {len(eintraege)} Eintraege")
            for e in eintraege:
                if e["link"] in vergeben:
                    continue  # steht schon in einer frueheren Rubrik
                if e["zeit"]:
                    zeit, nur_gesehen = e["zeit"], False
                    if zeit > jetzt:
                        zeit = jetzt
                else:
                    alt_zeit = gesehen.get(e["link"])
                    zeit = datetime.fromisoformat(alt_zeit) if alt_zeit else jetzt
                    nur_gesehen = True
                if zeit < grenze:
                    continue
                vergeben.add(e["link"])
                m = {"titel": e["titel"], "quelle": quelle["name"], "link": e["link"],
                     "zeit": zeit.isoformat(timespec="seconds")}
                if nur_gesehen:
                    m["gesehen"] = True
                meldungen.append(m)
        meldungen.sort(key=lambda m: m["zeit"], reverse=True)
        for m in meldungen[rubrik.get("max", maximal):]:
            vergeben.discard(m["link"])
        rubriken.append({"id": rubrik["id"], "name": rubrik["name"], "meldungen": meldungen[:rubrik.get("max", maximal)]})

    gesamt = sum(len(r["meldungen"]) for r in rubriken)
    if gesamt == 0 and DATEN.exists():
        print("Keine einzige Meldung geholt, alte daten.json bleibt stehen.", file=sys.stderr)
        sys.exit(1)

    ergebnis = {"stand": jetzt.isoformat(timespec="seconds"), "rubriken": rubriken, "fehler": fehler}
    DATEN.write_text(json.dumps(ergebnis, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Fertig: {gesamt} Meldungen, {len(fehler)} Quellen mit Fehler.")


if __name__ == "__main__":
    main()
