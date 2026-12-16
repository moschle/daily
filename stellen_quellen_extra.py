#!/usr/bin/env python3
"""
Stellen-Monitor — Zusatzquellen (v2.1)

Ergänzt stellen_check.py um:
  - interamt.de   (Bund/Länder/Kommunen, ersetzt den Google-Umweg)
  - bpb-Infodienst Radikalisierungsprävention
  - Landesportale (Sachsen, Hessen, Niedersachsen)
  - jobs.giz.de

Dazu ein Altlasten-Filter (`ist_leiche`), der offensichtlich abgelaufene
Ausschreibungen aussortiert — das Problem, das Google und RapidJob erzeugen.

Einbinden: Datei neben stellen_check.py legen, dann in stellen_check.py
in main() die sources-Liste erweitern (siehe README-Kommentar am Dateiende).
"""

import re
import sys
import urllib.request
import urllib.error
import time
from datetime import datetime
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urljoin

USER_AGENT = "StellenMonitor/2.1 (+https://github.com/moschle/daily)"


# ─── HTTP ───
BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/127.0 Safari/537.36"
)


def _mit_wiederholung(holen, url, versuche=3):
    """Netzaussetzer (DNS, Connection reset, Timeout) bis zu 3x versuchen."""
    for i in range(versuche):
        try:
            return holen()
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as e:
            if i == versuche - 1:
                raise
            print(f"  {url} -> {e}, neuer Versuch in {15*(i+1)} s", file=sys.stderr)
            time.sleep(15 * (i + 1))


def _hole(url, ua, timeout):
    req = urllib.request.Request(url, headers={
        "User-Agent": ua,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "de-DE,de;q=0.9",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _fetch(url, timeout=30):
    """Wie stellen_check.fetch_url: bei 401/403/429 einmal mit Browser-UA
    nachfassen. Runner-IPs werden von Cloudflare-Seiten geblockt."""
    try:
        raw = _mit_wiederholung(lambda: _hole(url, USER_AGENT, timeout), url)
    except urllib.error.HTTPError as e:
        if e.code not in (401, 403, 429):
            raise
        print(f"  {url} -> HTTP {e.code}, Retry mit Browser-UA", file=sys.stderr)
        raw = _mit_wiederholung(lambda: _hole(url, BROWSER_UA, timeout), url)
    for enc in ("utf-8", "iso-8859-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


# ─── Generischer Link-Ernter ───
class LinkHarvester(HTMLParser):
    """Sammelt <a href>-Elemente, deren href auf ein Muster passt,
    zusammen mit dem sichtbaren Linktext."""

    def __init__(self, href_pattern):
        super().__init__()
        self.pattern = re.compile(href_pattern, re.I)
        self.hits = []
        self._href = None
        self._buf = []
        self._depth = 0

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            if self._href is not None:
                self._depth += 1
            return
        d = dict(attrs)
        href = d.get("href", "")
        if href and self.pattern.search(href):
            self._href = href
            self._buf = []
            if d.get("title"):
                self._buf.append(d["title"])
            self._depth = 0

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            text = re.sub(r"\s+", " ", " ".join(self._buf)).strip()
            # title-Attribut und Linktext sind oft identisch -> Dopplung weg
            haelfte = len(text) // 2
            if len(text) > 20 and text[:haelfte].strip() == text[haelfte:].strip():
                text = text[:haelfte].strip()
            if text:
                self.hits.append((self._href, unescape(text)))
            self._href = None
            self._buf = []

    def handle_data(self, data):
        if self._href is not None:
            s = data.strip()
            if s:
                self._buf.append(s)


def _harvest(name, url, href_pattern, id_prefix, min_titel_len=12, timeout=30,
             strikt=True):
    """Holt eine HTML-Seite und erntet passende Stellenlinks.

    strikt=True (Normalbetrieb): Fehler werden GEWORFEN, damit ein 404 oder
    ein verschobenes href-Muster in der Mail als AUSFALL sichtbar wird statt
    als '0 geladen'. Genau daran sind Sachsen, Hessen, Niedersachsen und GIZ
    still gestorben.
    strikt=False: nur fuer bpb_diagnose(), die Muster reihum durchprobiert
    und dabei 0 Treffer als normales Ergebnis braucht.
    """
    try:
        html = _fetch(url, timeout=timeout)
    except Exception as e:
        if not strikt:
            print(f"{name} Fehler: {e}", file=sys.stderr)
            return []
        raise RuntimeError(f"Abruf fehlgeschlagen: {e}") from e

    p = LinkHarvester(href_pattern)
    try:
        p.feed(html)
    except Exception as e:
        if not strikt:
            print(f"{name} Parse-Fehler: {e}", file=sys.stderr)
            return []
        raise RuntimeError(f"Parse-Fehler ({len(html)} Zeichen): {e}") from e

    jobs, gesehen = [], set()
    for href, text in p.hits:
        if len(text) < min_titel_len:
            continue                      # "mehr", "Details", Navigation
        full = urljoin(url, href)
        jid = f"{id_prefix}-{re.sub(r'[^A-Za-z0-9]+', '', full)[-40:]}"
        if jid in gesehen:
            continue
        gesehen.add(jid)
        jobs.append({
            "source": name,
            "id": jid,
            "title": text[:250],
            "url": full,
            "summary": "",
            "updated": "",
        })
    if not jobs and strikt:
        raise RuntimeError(
            f"Seite geladen ({len(html)} Zeichen, {len(p.hits)} Links), aber 0 "
            f"Treffer fuer Muster {href_pattern!r} — Muster oder URL pruefen"
        )
    print(f"{name}: {len(jobs)} Stellen geladen", file=sys.stderr)
    return jobs


# ─── Altlasten-Filter ───
_MONATE = {
    "januar": 1, "februar": 2, "märz": 3, "maerz": 3, "april": 4, "mai": 5,
    "juni": 6, "juli": 7, "august": 8, "september": 9, "oktober": 10,
    "november": 11, "dezember": 12,
}


def ist_leiche(text, heute=None):
    """True, wenn die Ausschreibung erkennbar abgelaufen ist.

    Greift die vier Tells auf, die bei Google/RapidJob auffielen:
    Jahreszahl in der Kennziffer, Frist in der Vergangenheit,
    Befristungsende in der Vergangenheit, alte Gesetzesfassung.
    Konservativ: im Zweifel False, damit nichts Gutes wegfällt.
    """
    heute = heute or datetime.now()
    t = text.lower()

    # 1) Kennziffer mit Jahreszahl: "AWV-2019-048", "A 9 / 2019", "Kz 12/2021"
    for m in re.finditer(r"(?:kennziffer|kz\.?|az\.?|ausschreibung)\D{0,12}(20\d{2})", t):
        if int(m.group(1)) < heute.year - 1:
            return True
    for m in re.finditer(r"\b[a-z]{2,4}[-/\s](20\d{2})[-/]\d{2,4}\b", t):
        if int(m.group(1)) < heute.year - 1:
            return True

    # 2) Bewerbungsfrist explizit in der Vergangenheit
    for m in re.finditer(
        r"(?:frist|bewerbungsschluss|bewerben sie sich bis|bis zum)\D{0,20}"
        r"(\d{1,2})\.\s*(\d{1,2})\.\s*(20\d{2})", t):
        try:
            frist = datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            continue
        if frist < heute:
            return True
    for m in re.finditer(
        r"(?:frist|bewerbungsschluss|bis zum)\D{0,20}"
        r"(\d{1,2})\.\s*([a-zä]+)\s*(20\d{2})", t):
        mon = _MONATE.get(m.group(2))
        if not mon:
            continue
        try:
            frist = datetime(int(m.group(3)), mon, int(m.group(1)))
        except ValueError:
            continue
        if frist < heute:
            return True

    # 3) Befristung endet in der Vergangenheit
    for m in re.finditer(r"befristet bis\D{0,15}(?:\d{1,2}\.\s*\d{1,2}\.\s*)?(20\d{2})", t):
        if int(m.group(1)) < heute.year:
            return True

    # 4) Gesetzesfassung mit altem Stand
    for m in re.finditer(
            r"i\.\s?d\.\s?f\.[^\d]{0,12}(?:\d{1,2}\.\s?\d{1,2}\.\s?)?(19|20)?(\d{2})\b", t):
        jahr = int(f"{m.group(1) or '20'}{m.group(2)}")
        if jahr < heute.year - 5:
            return True
    for m in re.finditer(r"in der fassung vom[^\d]{0,12}(?:\d{1,2}\.\s?\d{1,2}\.\s?)?(20\d{2})", t):
        if int(m.group(1)) < heute.year - 5:
            return True

    return False


# ─── Quelle: interamt.de — DEAKTIVIERT ───
# Befund 09.09.2026: interamt läuft auf Apache Wicket. /trefferliste
# schickt ohne Session einen 302 auf sich selbst (?0). Mit Cookie-Jar
# kommt zwar die Seite (95 KB), aber leer — die Ergebnistabelle
# (data-field="StellenangebotId", "Stellenbezeichnung", "Behoerde",
# "Bewerbungsfrist") wird erst nach einem Wicket-POST befüllt, dessen
# Komponentenpfade sich bei jedem UI-Release ändern.
# Nicht scrapebar mit vertretbarem Aufwand.
# Stattdessen: bei interamt registrieren und 2–3 Suchaufträge mit
# E-Mail-Benachrichtigung anlegen. Null Code, keine Wartung, und die
# Fristenfilterung ist dort echt.


# ─── Quelle: bpb-Infodienst Radikalisierungsprävention ───
BPB_URL = "https://www.bpb.de/themen/infodienst/304029/stellenangebote/"

# Das Muster /themen/infodienst/ war zu breit — es hat die Navigation
# eingesammelt. Welcher Pfad die Ausschreibungen trägt, lässt sich von
# außen nicht raten; der Diagnoselauf unten probiert drei Kandidaten
# durch und zeigt, welcher echte Stellen liefert.
BPB_KANDIDATEN = [
    ("intern, tiefer Pfad", r"/themen/infodienst/\d{6,}/[a-z0-9-]{15,}"),
    ("externe Links",       r"^https?://(?!www\.bpb\.de)"),
    ("PDF-Ausschreibungen", r"\.pdf$"),
]


# Solange kein Muster echte Ausschreibungen trifft: aus.
# bpb_diagnose() laeuft unabhaengig davon weiter.
BPB_AKTIV = False


def fetch_bpb_infodienst(pattern=None):
    if not BPB_AKTIV and pattern is None:
        print("bpb Infodienst: deaktiviert (Muster ungeklaert)", file=sys.stderr)
        return []
    return _harvest(
        "bpb Infodienst",
        BPB_URL,
        pattern or BPB_KANDIDATEN[0][1],
        "bpb",
        min_titel_len=25,
        strikt=pattern is None,   # Diagnoselauf darf 0 Treffer melden
    )


def bpb_diagnose():
    """Zeigt, welches href-Muster auf der bpb-Seite echte Stellen trifft."""
    print("\n=== bpb-Diagnose ===")
    for label, muster in BPB_KANDIDATEN:
        jobs = fetch_bpb_infodienst(muster)
        print(f"\n-- {label}: {len(jobs)} Treffer")
        for j in jobs[:6]:
            print(f"   {j['title'][:85]}")
            print(f"     {j['url'][:100]}")


# ─── Quelle: Deutscher Museumsbund ───
# Fundort der DHMD-Stelle. Deckt Volontariate, Kuratorisches und
# Wissenschaftskommunikation an Museen ab — kommt über keinen der
# bisherigen Feeds rein.
def fetch_museumsbund():
    return _harvest(
        "museumsbund",
        "https://www.museumsbund.de/stellenangebote/",
        r"/stellenangebote/[a-z0-9-]{12,}",
        "mbund",
        min_titel_len=15,
    )


# ─── Quelle: Gesines Jobtipps, Region Halle-Leipzig ───
# Handverlesene Stellen in Bildung, Kultur & NGOs, erscheint mittwochs.
# Fundort der Dubnow-Stelle (29.09.2026). Die Titel verlinken direkt auf
# die Ausschreibung beim Arbeitgeber, daher: alle externen Links.
def fetch_gesine():
    return _harvest(
        "gesinesjobtipps",
        "https://gesinesjobtipps.de/region/halle-leipzig/",
        r"^https?://(?!(www\.)?gesinesjobtipps\.de)(?!.*(facebook|instagram|linkedin|wordpress|twitter|x\.com))",
        "gesine",
        min_titel_len=15,
    )


# ─── Quelle: Stiftung Gedenkstätten Sachsen-Anhalt ───
# Lichtenburg, Langenstein-Zwieberge, Marienborn u.a. Die Ausschreibungen
# liegen als PDF unter /Chancen/, der Linktext ist nur "hier" — Titel
# deshalb aus dem Dateinamen.
def fetch_stgs():
    jobs = _harvest(
        "stgs sachsen-anhalt",
        "https://stgs.sachsen-anhalt.de/geschaeftsstelle/chancen",
        r"/Chancen/.+\.pdf$",
        "stgs",
        min_titel_len=1,
    )
    for j in jobs:
        name = j["url"].rsplit("/", 1)[-1].rsplit(".", 1)[0]
        j["title"] = "Stiftung Gedenkstätten Sachsen-Anhalt: " + name.replace("_", " ")
    return jobs


# ─── Quelle: hochschul-job.de ───
# WordPress/WP Job Manager. Die Liste kommt per JS, die Daten aber als
# JSON aus /jm-ajax/get_listings/ (Feld 'html' mit <li>-Eintraegen).
# Ohne Kategorie liefert der Endpunkt alle ~2.700 Stellen; wir ziehen
# nur die geistes-/sozialwissenschaftlichen Kategorien.
HJ_URL = "https://hochschul-job.de/jm-ajax/get_listings/"
HJ_KATEGORIEN = [
    "geisteswissenschaften", "sprach-literaturwissenschaften",
    "religionswissenschaft", "kulturwissenschaften",
    "politikwissenschaften", "sozialwissenschaften",
    "geschichtswissenschaft",
]


def _hj_strip(s):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def parse_hochschuljob(html):
    jobs = []
    for li in re.findall(r'<li id="job_listing-\d+.*?</li>\s*(?=<li id="job_listing-|$)', html, re.S):
        jid = re.search(r'job_listing-(\d+)', li).group(1)
        href = re.search(r'data-href="([^"]+)"', li)
        titel = re.search(r'<h3 class="job_listing-title">(.*?)</h3>', li, re.S)
        beschr = re.search(r'class="job_short_description">(.*?)</div>', li, re.S)
        firma = re.search(r'class="job_listing-company">(.*?)</div>', li, re.S)
        ort = re.search(r'class="job_listing-location[^"]*">(.*?)</div>', li, re.S)
        typ = re.search(r'class="job_listing-type[^"]*">(.*?)</li>', li, re.S)
        if not (href and titel):
            continue
        t = _hj_strip(titel.group(1))
        f = _hj_strip(firma.group(1)) if firma else ""
        o = _hj_strip(ort.group(1)) if ort else ""
        jobs.append({
            "source": "hochschul-job",
            "id": f"hj-{jid}",
            "title": f"{t} | {f}, {o}".strip(" |,"),
            "url": href.group(1).replace("\\/", "/"),
            "summary": " ".join(x for x in [
                _hj_strip(beschr.group(1)) if beschr else "",
                f"Arbeitgeber: {f}" if f else "",
                _hj_strip(typ.group(1)) if typ else ""] if x)[:500],
            "updated": "",
        })
    return jobs


def fetch_hochschuljob(kategorien=HJ_KATEGORIEN, max_seiten=10):
    import json
    from urllib.parse import urlencode
    alle, ids = [], set()
    for kat in kategorien or [None]:
        for seite in range(1, max_seiten + 1):
            q = {"per_page": 100, "page": seite}
            if kat:
                q["search_categories[]"] = kat
            data = json.loads(_fetch(f"{HJ_URL}?{urlencode(q)}", timeout=45))
            for j in parse_hochschuljob(data.get("html", "")):
                if j["id"] not in ids:
                    ids.add(j["id"])
                    alle.append(j)
            if seite >= int(data.get("max_num_pages") or 1):
                break
    if not alle:
        raise RuntimeError("Endpunkt geantwortet, aber 0 Stellen geparst — Markup pruefen")
    print(f"hochschul-job: {len(alle)} Stellen geladen", file=sys.stderr)
    return alle


# ─── Landesportale und GIZ — DEAKTIVIERT ───
# Befund 09.09.2026:
#   karriere.sachsen.de/stellenmarkt.html  → 404, Seite umgezogen
#   stellenmarkt.hessen.de                 → SAP UI5, Liste per JS
#   karriere.niedersachsen.de              → HTML ohne Stellen-hrefs
#   jobs.giz.de                            → SPA, im HTML stehen nur
#                                            ZZZZZ_JS_-Platzhalter
# Alle vier liefern still 0 Treffer — dieselbe Sackgasse wie die
# Schweizer Unis und die onapply-Portale von BfV und LfV Bayern.
# Für diese Häuser ist ein Suchauftrag per E-Mail der richtige Weg.


# ─── Selbsttest ───
def selbsttest():
    """python3 stellen_quellen_extra.py — prüft jede Quelle einzeln."""
    for label, fn in [
        ("museumsbund", fetch_museumsbund),
        ("gesinesjobtipps", fetch_gesine),
        ("stgs sachsen-anhalt", fetch_stgs),
    ]:
        try:
            jobs = fn()
            print(f"\n### {label}: {len(jobs)} Treffer")
            for j in jobs[:5]:
                mark = "LEICHE" if ist_leiche(j["title"]) else "ok"
                print(f"  [{mark}] {j['title'][:90]}")
                print(f"         {j['url']}")
            if not jobs:
                print("  ⚠ 0 Treffer — URL oder href-Muster stimmt nicht mehr.")
        except Exception as e:
            print(f"\n### {label}: FEHLER {e}")


if __name__ == "__main__":
    selbsttest()
    bpb_diagnose()


# ─── Einbau in stellen_check.py ────────────────────────────────────────
#
# 1) Oben bei den Imports ergänzen:
#
#        from stellen_quellen_extra import (
#            fetch_museumsbund, fetch_bpb_infodienst, ist_leiche,
#        )
#
# 2) In main() die sources-Liste erweitern:
#
#        ("museumsbund", fetch_museumsbund),
#        ("bpb Infodienst", fetch_bpb_infodienst),
#
# 3) In der Scoring-Schleife von main(), direkt nach
#    `full_text = f"{job['title']} {job.get('summary','')}"`:
#
#        if ist_leiche(full_text):
#            continue
#
# ──────────────────────────────────────────────────────────────


# ─── Quelle: Börsenblatt Medienjobs (02.11.2026) ───
# ~470 Stellen aus Verlagen und Buchhandel, 20 pro Seite (?page=N).
def fetch_boersenblatt(max_seiten=25):
    basis = "https://medienjobs.boersenblatt.net/jobs"
    jobs = _harvest("boersenblatt", basis, r"/job/[a-z0-9-]{8,}", "bbl", min_titel_len=10)
    ids = {j["id"] for j in jobs}
    for n in range(1, max_seiten):
        neu = [j for j in _harvest("boersenblatt", f"{basis}?page={n}", r"/job/[a-z0-9-]{8,}",
                                   "bbl", min_titel_len=10, strikt=False) if j["id"] not in ids]
        if not neu:
            break
        ids.update(j["id"] for j in neu)
        jobs.extend(neu)
    return jobs


# ─── Quelle: akademische-jobs.de (02.11.2026) ───
AKA_FACHGEBIETE = ["literaturwissenschaft", "germanistik", "geisteswissenschaften"]


def fetch_akademischejobs():
    jobs, ids = [], set()
    for fg in AKA_FACHGEBIETE:
        for j in _harvest("akademische-jobs", f"https://akademische-jobs.de/fachgebiet/{fg}/",
                          r"/job/[a-z0-9-]{8,}/?$", "aka", min_titel_len=10):
            if j["id"] not in ids:
                ids.add(j["id"])
                jobs.append(j)
    return jobs


# --- JOURNOJOBS.COOL (Oskar Vitlif) ------------------------------------------
# Die Website selbst listet keine Stellen, sie ist nur die Anmeldeseite des
# Newsletters. Jede Ausgabe erscheint aber auch im oeffentlichen Telegram-Kanal,
# dessen Webansicht (t.me/s/journojobs) ohne Anmeldung lesbar ist: pro Zeile
# "Ort – Medium sucht Titel <kurzlink jobs.vit.li>", Abschnitte fett
# (Praktikum, Nebenjobs, Volontariate, Berufseinstieg). Die Seite zeigt die
# letzten ~20 Beitraege, das deckt die aktuelle Ausgabe ab.
JJ_URL = "https://t.me/s/journojobs"
JJ_MAX_TAGE = 30


def fetch_journojobs():
    from datetime import date, timedelta
    req = urllib.request.Request(JJ_URL, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            html = r.read().decode("utf-8", "replace")
    except Exception as e:
        print(f"journojobs: {e}", file=sys.stderr)
        return []
    grenze = (date.today() - timedelta(days=JJ_MAX_TAGE)).isoformat()
    jobs, ids = [], set()
    for block in re.split(r'(?=<div class="tgme_widget_message_wrap)', html)[1:]:
        m_dt = re.search(r'<time[^>]*datetime="([^"]+)"', block)
        datum = m_dt.group(1)[:10] if m_dt else ""
        if datum and datum < grenze:
            continue
        m_txt = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', block, re.S)
        if not m_txt:
            continue
        abschnitt = ""
        for zeile in re.split(r"<br\s*/?>", m_txt.group(1)):
            m_link = re.search(r'href="(https?://jobs\.vit\.li/[A-Za-z0-9]+)', zeile)
            text = unescape(re.sub(r"<[^>]+>", "", re.sub(r"<a\b.*?</a>", "", zeile, flags=re.S))).strip()
            if not m_link:
                if text and len(text) < 40 and "<b>" in zeile:
                    abschnitt = text
                continue
            text = re.sub(r"\s*https?://\S+", "", text).replace("(Anzeige)", "").strip()
            if " sucht " not in text:
                continue
            url = m_link.group(1)
            jid = "jj-" + url.rsplit("/", 1)[-1]
            ort_org, titel = text.split(" sucht ", 1)
            ort, _, org = ort_org.partition(" – ")
            if jid in ids:
                continue
            ids.add(jid)
            jobs.append({
                "source": "journojobs",
                "id": jid,
                "title": f"{titel} – {org or ort_org}"[:250],
                "url": url,
                "summary": f"{abschnitt} · {org} · {ort} · Journalismus (journojobs.cool)",
                "updated": datum,
            })
    print(f"journojobs: {len(jobs)} Stellen geladen", file=sys.stderr)
    return jobs


# --- Bundesagentur fuer Arbeit, Jobsuche (oeffentliche API, v6) -------------
# DaF/DaZ- und Deutsch-Lehrstellen bei Bildungstraegern und Schulen tauchen in
# den Fachportalen kaum auf, in der BA-Jobsuche aber fast immer.
BA_SUCHEN = [
    "Deutsch als Fremdsprache",
    "Deutsch als Zweitsprache",
    "Integrationskurs",
    "Lehrkraft Deutsch",
    "Dozent Deutsch",
    "Germanistik",
]
BA_ORTE = [("Leipzig", 75), ("Berlin", 30)]   # Leipzig-Umkreis deckt Halle/Dessau ab
BA_MAX_TAGE = 21


def fetch_arbeitsagentur():
    import json
    from datetime import date, timedelta
    from urllib.parse import urlencode
    grenze = (date.today() - timedelta(days=BA_MAX_TAGE)).isoformat()
    jobs, ids = [], set()
    for was in BA_SUCHEN:
        for wo, km in BA_ORTE:
            q = urlencode({"was": was, "wo": wo, "umkreis": km,
                           "angebotsart": 1, "size": 100, "page": 1})
            req = urllib.request.Request(
                "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs?" + q,
                headers={"X-API-Key": "jobboerse-jobsuche", "User-Agent": "Mozilla/5.0"})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    daten = json.load(r)
            except Exception as e:
                print(f"arbeitsagentur {was}/{wo}: {e}", file=sys.stderr)
                continue
            for s in daten.get("ergebnisliste", []):
                ref = s.get("referenznummer")
                if not ref or ref in ids:
                    continue
                if (s.get("datumErsteVeroeffentlichung") or "") < grenze:
                    continue
                if not re.search(r"deutsch|daf|daz|integrationskurs|berufssprach|germanist", ((s.get("stellenangebotsTitel") or "") + " " + (s.get("hauptberuf") or "")).lower()):
                    continue
                ids.add(ref)
                orte = ", ".join(l.get("adresse", {}).get("ort", "")
                                  for l in s.get("stellenlokationen", [])[:2])
                umfang = "Vollzeit" if s.get("arbeitszeitVollzeit") else "Teilzeit"
                jobs.append({
                    "source": "arbeitsagentur",
                    "id": "ba-" + ref,
                    "title": (s.get("stellenangebotsTitel") or "")[:250],
                    "url": "https://www.arbeitsagentur.de/jobsuche/jobdetail/" + ref,
                    "summary": f"{s.get('hauptberuf','')} · {s.get('firma','')} · {orte} · {umfang} · Suche: {was} (DaF/DaZ, Deutschunterricht)",
                    "updated": s.get("datumErsteVeroeffentlichung", ""),
                })
            time.sleep(0.5)
    print(f"arbeitsagentur: {len(jobs)} Stellen geladen", file=sys.stderr)
    return jobs


# --- OSINT/Analyse bei Sicherheitsbehoerden (BA-Jobsuche, bundesweit) -------
# Seit 16.12.2026 fester Suchauftrag: Polizei-, LKA- und Behoerdenstellen
# erscheinen fast alle in der BA-Jobsuche, aber kaum in Fachportalen.
BA_OSINT_SUCHEN = [
    "OSINT",
    "Open Source Intelligence",
    "SOCMINT",
    "OSINT Analyst",
    "Internetrecherche Polizei",
    "Analyst Landeskriminalamt",
    "Auswerter Polizei",
    "Sprachauswerter",
]
BA_OSINT_RE = re.compile(r"osint|socmint|open.?source|internetrecherche|online-recherche|"
                         r"analyst|auswert|lagebild|ermittlungsunterst|islamis|extremis|"
                         r"sprachkompetenz|arabisch|persisch|farsi|dari")


def fetch_arbeitsagentur_osint():
    import json
    from datetime import date, timedelta
    from urllib.parse import urlencode
    grenze = (date.today() - timedelta(days=45)).isoformat()
    jobs, ids = [], set()
    for was in BA_OSINT_SUCHEN:
        q = urlencode({"was": was, "angebotsart": 1, "size": 100, "page": 1})
        req = urllib.request.Request(
            "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs?" + q,
            headers={"X-API-Key": "jobboerse-jobsuche", "User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                daten = json.load(r)
        except Exception as e:
            print(f"arbeitsagentur-osint {was}: {e}", file=sys.stderr)
            continue
        for s in daten.get("ergebnisliste", []):
            ref = s.get("referenznummer")
            if not ref or ref in ids:
                continue
            if (s.get("datumErsteVeroeffentlichung") or "") < grenze:
                continue
            titel = s.get("stellenangebotsTitel") or ""
            if not BA_OSINT_RE.search((titel + " " + (s.get("hauptberuf") or "")).lower()):
                continue
            ids.add(ref)
            orte = ", ".join(l.get("adresse", {}).get("ort", "")
                              for l in s.get("stellenlokationen", [])[:2])
            umfang = "Vollzeit" if s.get("arbeitszeitVollzeit") else "Teilzeit"
            jobs.append({
                "source": "arbeitsagentur-osint",
                "id": "ba-" + ref,
                "title": titel[:250],
                "url": "https://www.arbeitsagentur.de/jobsuche/jobdetail/" + ref,
                "summary": f"{s.get('hauptberuf','')} · {s.get('firma','')} · {orte} · {umfang} · OSINT/Sicherheitsbehörden (Suche: {was})",
                "updated": s.get("datumErsteVeroeffentlichung", ""),
            })
        time.sleep(0.5)
    print(f"arbeitsagentur-osint: {len(jobs)} Stellen geladen", file=sys.stderr)
    return jobs
