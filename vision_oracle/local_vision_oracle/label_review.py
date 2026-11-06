"""Browser tool for a person to verify or create C3 ground-truth labels, one screen at a time.

Used for three jobs (EXP-13, EXP-14 and the OwlEye verification in DELIV-03):
  * confirm or correct model-assisted OwlEye labels (sets ``human_verified: true``),
  * check that "clean" screens really have no defect,
  * draw tight boxes around defects.

Labels use the ``owleye_labeling`` format, keyed by image file name::

    {"status": "labelled" | "unclear" | "no_visible_defect", "defect_type": ..., "bounding_box": [ymin, xmin, ymax, xmax] 0-1000,
     "note": "...", "labeller": "human:<name>", "human_verified": true, "reviewed_at": "<ISO time>"}

Everything stays on this machine: the server binds to 127.0.0.1 and serves only the images in the manifest.

Usage:
    python -m local_vision_oracle.label_review serve --manifest <llamafactory json> --labels <labels.json> --reviewer <name>
    python -m local_vision_oracle.label_review kappa <labels_a.json> <labels_b.json>
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from local_vision_oracle.owleye_labeling import DEFECT_TYPES, STATUSES, validate_label


def label_key(image_path: str) -> str:
    """Labels are keyed by file name, as in owleye_labels_v3.json."""
    return os.path.basename(image_path.replace("\\", "/"))


def load_items(manifest: str, limit: Optional[int] = None) -> List[str]:
    """Image paths from a LLaMA-Factory manifest (or a JSON list of paths), de-duplicated, order kept."""
    data = json.loads(Path(manifest).read_text(encoding="utf-8"))
    paths = [row if isinstance(row, str) else row["images"][0] for row in data]
    seen, out = set(), []
    for p in paths:
        if label_key(p) not in seen:
            seen.add(label_key(p))
            out.append(p)
    return out[:limit] if limit else out


class LabelStore:
    """JSON label file with atomic writes; keeps entries it did not touch."""

    def __init__(self, path: str):
        self.path = Path(path)
        self.labels: Dict[str, Dict] = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def get(self, key: str) -> Optional[Dict]:
        return self.labels.get(key)

    def put(self, key: str, entry: Dict, reviewer: str) -> Dict:
        lab = dict(self.labels.get(key, {}))
        lab.update({k: entry.get(k) for k in ("status", "defect_type", "bounding_box", "note")})
        if lab["status"] != "labelled":
            lab["defect_type"], lab["bounding_box"] = None, None
        lab.update({"labeller": f"human:{reviewer}", "human_verified": True,
                    "reviewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        errors = validate_label(key, lab)
        if errors:
            raise ValueError("; ".join(errors))
        self.labels[key] = lab
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.labels, indent=1), encoding="utf-8")
        tmp.replace(self.path)
        return lab


def _binary(lab: Dict) -> Optional[str]:
    return {"labelled": "defect", "no_visible_defect": "clean"}.get(lab.get("status"))


def cohen_kappa(a: Dict[str, Dict], b: Dict[str, Dict], field: str = "binary") -> Dict:
    """Agreement between two reviewers on screens both judged (human_verified only).

    ``field="binary"`` compares defect vs clean (unclear screens are left out);
    ``field="defect_type"`` compares the type on screens both called defective.
    """
    shared = sorted(k for k in set(a) & set(b) if a[k].get("human_verified") and b[k].get("human_verified"))
    pairs: List[Tuple[str, str]] = []
    for k in shared:
        if field == "binary":
            x, y = _binary(a[k]), _binary(b[k])
        else:
            if _binary(a[k]) != "defect" or _binary(b[k]) != "defect":
                continue
            x, y = a[k].get("defect_type"), b[k].get("defect_type")
        if x is not None and y is not None:
            pairs.append((x, y))
    n = len(pairs)
    if n == 0:
        return {"n": 0, "kappa": None, "observed_agreement": None}
    cats = sorted({c for p in pairs for c in p})
    po = sum(x == y for x, y in pairs) / n
    pe = sum((sum(x == c for x, _ in pairs) / n) * (sum(y == c for _, y in pairs) / n) for c in cats)
    kappa = 1.0 if pe == 1 else (po - pe) / (1 - pe)
    return {"n": n, "kappa": round(kappa, 4), "observed_agreement": round(po, 4), "categories": cats}


def progress(items: Iterable[str], store: LabelStore) -> Dict:
    keys = [label_key(p) for p in items]
    done = [store.get(k) for k in keys if (store.get(k) or {}).get("human_verified")]
    counts: Dict[str, int] = {}
    for lab in done:
        counts[lab["status"]] = counts.get(lab["status"], 0) + 1
    return {"total": len(keys), "reviewed": len(done), "by_status": counts}


PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>C3 label review</title>
<style>
body{font-family:system-ui,sans-serif;margin:0;background:#0f172a;color:#e2e8f0;display:flex;height:100vh}
#left{flex:1;display:flex;align-items:center;justify-content:center;overflow:auto}
canvas{max-height:96vh;cursor:crosshair;background:#fff}
#right{width:340px;padding:16px;background:#1e293b;overflow:auto}
button{margin:3px 2px;padding:7px 9px;border:0;border-radius:6px;background:#334155;color:#e2e8f0;cursor:pointer}
button.on{background:#2563eb}.k{opacity:.6;font-size:11px}
textarea{width:100%;height:60px;background:#0f172a;color:#e2e8f0;border:1px solid #334155}
.tag{display:inline-block;padding:2px 8px;border-radius:10px;background:#334155;margin:2px 0}
</style></head><body>
<div id="left"><canvas id="c"></canvas></div>
<div id="right">
<div id="pos"></div><div id="name" class="k"></div><p id="prior" class="tag"></p>
<h4>Verdict</h4>
<button data-s="no_visible_defect">Clean <span class="k">C</span></button>
<button data-s="labelled">Defect <span class="k">D</span></button>
<button data-s="unclear">Unclear <span class="k">U</span></button>
<h4>Defect type</h4><div id="types"></div>
<p class="k">Drag on the image to draw the box. Backspace clears it.</p>
<textarea id="note" placeholder="what is wrong, in a few words"></textarea>
<button id="save" class="on">Save and next <span class="k">Enter</span></button>
<button id="prev">Back <span class="k">&larr;</span></button><button id="next">Skip <span class="k">&rarr;</span></button>
<p id="msg"></p><p id="stats" class="k"></p>
</div>
<script>
let S=null,i=0,cur={},img=new Image(),drag=null;const cv=document.getElementById('c'),cx=cv.getContext('2d');
const $=id=>document.getElementById(id);
async function load(){S=await (await fetch('/api/state')).json();
 $('types').innerHTML=S.types.map((t,j)=>`<button data-t="${t}">${t} <span class="k">${j+1}</span></button>`).join('');
 document.querySelectorAll('[data-t]').forEach(b=>b.onclick=()=>{cur.status='labelled';cur.defect_type=b.dataset.t;paint()});
 i=Math.max(0,S.items.findIndex(x=>!(x.label&&x.label.human_verified)));if(i<0)i=0;show()}
function show(){const it=S.items[i];const L=it.label||{};
 cur={status:L.status||null,defect_type:L.defect_type||null,bounding_box:L.bounding_box||null,note:L.note||''};
 $('pos').textContent=`Screen ${i+1} of ${S.items.length}`;$('name').textContent=it.name;$('note').value=cur.note;
 $('prior').textContent=L.status?(L.human_verified?'Reviewed: ':'Model-assisted (check it): ')+L.status+(L.defect_type?' / '+L.defect_type:''):'No label yet';
 img.onload=()=>{cv.width=img.naturalWidth;cv.height=img.naturalHeight;paint()};img.src='/img/'+i;$('msg').textContent=''}
function paint(){cx.drawImage(img,0,0);const b=cur.bounding_box;if(b){const[y0,x0,y1,x1]=b;cx.lineWidth=Math.max(3,cv.width/200);
 cx.strokeStyle='#ef4444';cx.strokeRect(x0*cv.width/1000,y0*cv.height/1000,(x1-x0)*cv.width/1000,(y1-y0)*cv.height/1000)}
 document.querySelectorAll('[data-s]').forEach(b=>b.classList.toggle('on',b.dataset.s===cur.status));
 document.querySelectorAll('[data-t]').forEach(b=>b.classList.toggle('on',b.dataset.t===cur.defect_type))}
function pt(e){const r=cv.getBoundingClientRect();return[Math.round(Math.min(1000,Math.max(0,(e.clientY-r.top)/r.height*1000))),Math.round(Math.min(1000,Math.max(0,(e.clientX-r.left)/r.width*1000)))]}
cv.onmousedown=e=>{drag=pt(e)};cv.onmousemove=e=>{if(!drag)return;const p=pt(e);
 cur.bounding_box=[Math.min(drag[0],p[0]),Math.min(drag[1],p[1]),Math.max(drag[0],p[0]),Math.max(drag[1],p[1])];paint()};
cv.onmouseup=()=>{drag=null;const b=cur.bounding_box;if(b&&(b[2]-b[0]<3||b[3]-b[1]<3))cur.bounding_box=null;else if(b)cur.status='labelled';paint()};
document.querySelectorAll('[data-s]').forEach(b=>b.onclick=()=>{cur.status=b.dataset.s;paint()});
async function save(){cur.note=$('note').value;const r=await fetch('/api/label',{method:'POST',body:JSON.stringify({i,...cur})});const j=await r.json();
 if(!r.ok){$('msg').textContent=j.error;return}S.items[i].label=j.label;$('stats').textContent=JSON.stringify(j.progress);if(i<S.items.length-1){i++;show()}}
$('save').onclick=save;$('prev').onclick=()=>{if(i>0){i--;show()}};$('next').onclick=()=>{if(i<S.items.length-1){i++;show()}};
document.onkeydown=e=>{if(e.target.tagName==='TEXTAREA')return;const k=e.key.toLowerCase();
 if(k==='c'){cur.status='no_visible_defect';cur.defect_type=null;cur.bounding_box=null;paint()}
 else if(k==='d'){cur.status='labelled';paint()}else if(k==='u'){cur.status='unclear';paint()}
 else if(k>='1'&&k<=String(S.types.length)){cur.status='labelled';cur.defect_type=S.types[+k-1];paint()}
 else if(k==='backspace'){cur.bounding_box=null;paint()}else if(k==='enter')save();
 else if(k==='arrowright')$('next').click();else if(k==='arrowleft')$('prev').click()};
load();
</script></body></html>"""


def make_handler(items: List[str], store: LabelStore, reviewer: str):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the terminal quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj) -> None:
            self._send(code, json.dumps(obj).encode("utf-8"), "application/json")

        def do_GET(self):
            if self.path == "/":
                return self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
            if self.path == "/api/state":
                return self._json(200, {"reviewer": reviewer, "types": list(DEFECT_TYPES), "statuses": list(STATUSES),
                                        "items": [{"name": label_key(p), "label": store.get(label_key(p))} for p in items]})
            if self.path.startswith("/img/"):
                try:
                    p = items[int(self.path[5:])]  # index into the manifest only: no arbitrary file reads
                except (ValueError, IndexError):
                    return self._json(404, {"error": "no such screen"})
                return self._send(200, Path(p).read_bytes(), mimetypes.guess_type(p)[0] or "image/jpeg")
            return self._json(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/api/label":
                return self._json(404, {"error": "not found"})
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                key = label_key(items[int(body["i"])])
                lab = store.put(key, body, reviewer)
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                return self._json(400, {"error": str(exc)})
            return self._json(200, {"label": lab, "progress": progress(items, store)})

    return Handler


def serve(manifest: str, labels: str, reviewer: str, port: int = 8765, limit: Optional[int] = None,
          open_browser: bool = True) -> None:
    items = load_items(manifest, limit)
    store = LabelStore(labels)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(items, store, reviewer))
    url = f"http://127.0.0.1:{port}/"
    print(f"Reviewing {len(items)} screens as '{reviewer}'. Labels -> {labels}. Open {url}  (Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        print(json.dumps(progress(items, store)))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--manifest", required=True)
    s.add_argument("--labels", required=True)
    s.add_argument("--reviewer", required=True)
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--limit", type=int, default=None)
    s.add_argument("--no-browser", action="store_true")
    k = sub.add_parser("kappa")
    k.add_argument("a")
    k.add_argument("b")
    k.add_argument("--field", choices=["binary", "defect_type"], default="binary")
    args = ap.parse_args(argv)
    if args.cmd == "serve":
        serve(args.manifest, args.labels, args.reviewer, args.port, args.limit, not args.no_browser)
    else:
        a = json.loads(Path(args.a).read_text(encoding="utf-8"))
        b = json.loads(Path(args.b).read_text(encoding="utf-8"))
        print(json.dumps(cohen_kappa(a, b, args.field), indent=1))


if __name__ == "__main__":
    main()
