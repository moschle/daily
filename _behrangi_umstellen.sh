#!/bin/bash
# 30.11.2026: Buch im Morgenbrief von Hedayat auf Behrangi „ماهی سیاه کوچولو“ umstellen.
# Holt den Text auf netcup direkt von fa.wikisource, legt ihn als ersten Text an
# und setzt den Lesestand darauf. Hedayat bleibt in der Reihe und kommt danach weiter.
cat > /tmp/nc_behrangi.py <<'EOF'
import json, re, urllib.request, urllib.parse
from pathlib import Path

ordner = Path("/automat/buch_fa")
name = "behrangi_mahi"
url = "https://fa.wikisource.org/w/index.php?title=" + urllib.parse.quote("ماهی_سیاه_کوچولو") + "&action=raw"
roh = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "morgenbrief"}), timeout=60).read().decode("utf-8")

# Wiki-Auszeichnung entfernen
t = re.sub(r"\{\{[^{}]*\}\}", "", roh)
t = re.sub(r"\{\{[^{}]*\}\}", "", t)
t = re.sub(r"<ref[^>]*>.*?</ref>|<[^>]+>", "", t, flags=re.S)
t = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", t)
t = t.replace("'''", "").replace("''", "")
absaetze = []
for z in t.splitlines():
    z = z.strip()
    if not z or z.startswith(("=", "|", "{", "}", "رده:", "__")):
        continue
    absaetze.append(re.sub(r"\s+", " ", z))
woerter = sum(len(a.split()) for a in absaetze)
print("Absätze:", len(absaetze), "Wörter:", woerter)
if woerter < 2000:
    raise SystemExit("Text zu kurz – nichts geändert. Anfang: " + " | ".join(absaetze[:3]))

(ordner / "texte").mkdir(parents=True, exist_ok=True)
(ordner / "texte" / f"{name}.json").write_text(json.dumps(
    {"titel": "صمد بهرنگی: ماهی سیاه کوچولو", "absaetze": absaetze}, ensure_ascii=False), encoding="utf-8")

rf = ordner / "reihenfolge.json"
reihe = json.loads(rf.read_text(encoding="utf-8")) if rf.exists() else []
reihe = [name] + [n for n in reihe if n != name]
rf.write_text(json.dumps(reihe, ensure_ascii=False), encoding="utf-8")

sf = ordner / "stand.json"
stand = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else {}
sf.with_name("stand_hedayat_2026-11-30.json").write_text(json.dumps(stand, ensure_ascii=False), encoding="utf-8")
stand.update({"text": name, "absatz": 0, "datum": "", "heute": None})
stand["fertig"] = [n for n in stand.get("fertig", []) if n != name]
sf.write_text(json.dumps(stand, ensure_ascii=False), encoding="utf-8")
print("Umgestellt. Erster Absatz:", absaetze[0][:120])
EOF
scp -q /tmp/nc_behrangi.py netcup:/tmp/behrangi.py
ssh -o BatchMode=yes netcup 'export PATH=/bin_local:$PATH; export LD_LIBRARY_PATH=/pylib:$LD_LIBRARY_PATH; python3 /tmp/behrangi.py' 2>&1 | tail -20
