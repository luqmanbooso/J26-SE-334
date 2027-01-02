"""The run as one page a person can read. Everything on it is in `heart_run.json` too."""
from html import escape
from pathlib import Path

_STYLE = """
body{font:15px/1.5 "Segoe UI",system-ui,sans-serif;max-width:1000px;margin:32px auto;padding:0 20px;color:#1c2333;background:#fff}
h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:32px 0 8px}p{margin:6px 0}
.wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:14px}
th,td{text-align:left;padding:6px 10px;border-bottom:1px solid #dfe3ec;vertical-align:top}th{color:#5a6378;font-weight:600}
.bad{color:#b42318;font-weight:600}.note{background:#fff6e5;border:1px solid #f0d49a;padding:8px 12px;border-radius:6px}
code{font:13px Consolas,monospace}
"""


def _table(head, rows):
    cells = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    return ('<div class="wrap"><table><tr>' + "".join(f"<th>{escape(h)}</th>" for h in head)
            + f"</tr>{cells}</table></div>")


def _e(value):
    return escape("-" if value is None else str(value))


def _failure_row(number, failure):
    cause, test = failure["attribution"], failure.get("c4") or {}
    explained = cause["attribution_basis"] != "none"
    words = {True: ["the test makes the app crash again"], False: ["the test passes: the app did not crash again"]}.get(
        test.get("reproduced"), [test.get("status"), test.get("execution")])
    outcome = ", ".join(_e(x) for x in (*words, test.get("healing")) if x)
    return (number, f'<span class="bad">{_e(failure["type"])}</span><br>{_e(failure["message"])[:300]}',
            f"{_e(failure['source'])}<br>action {failure['action']}, seen {failure['times']}x",
            f"{_e(cause['primary_trigger'])}<br>rule score {cause['confidence']:.2f}" if explained
            else _e(cause["root_cause_explanation"]),
            outcome + (f"<br>{_e(test['reason'])}" if test.get("reason") else ""))


def write_html(run, records, events, path):
    c2, c3 = run["c2"], run["c3"]
    judged = ", ".join(f"{n} {d.replace('_', ' ')}" for d, n in c3.items() if d != "screens")
    parts = [f"<!DOCTYPE html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'>"
             f"<title>HEART run {_e(run['run_id'])}</title><style>{_STYLE}</style>",
             f"<h1>HEART run of {_e(run['package'])}</h1><p>{_e(run['run_id'])}, finished {_e(run['finished'])}</p>"]
    if not run["live"]:
        parts.append('<p class="note">Practice run without a phone. Nothing on this page is a measurement.</p>')
    if run["cut_short"]:
        parts.append(f'<p class="note">This run was cut short and says nothing about the app: {_e(run["cut_short"])}</p>')
    if not c3["screens"]:
        parts.append('<p class="note">C3 looked at no screen in this run, so nothing is said about how the app looked.</p>')
    parts.append(_table(("Component", "What it did"), [
        ("C1 environment", f"{run['c1']['events']} logged events. Profiles: {_e(', '.join(filter(None, run['c1']['profiles'])) or 'none')}"),
        ("C2 touch", f"{c2['actions']} actions as persona {_e(c2['persona'])}, {c2['misses']} of {c2['taps']} taps missed, "
                     f"peak stress {c2['peak_stress']:.2f} ({_e(c2['strength'])} effect of stress on touch)"),
        ("C3 screen", f"{c3['screens']} screens" + (f": {_e(judged)}" if judged else "")),
        ("C4 tests", f"{sum(1 for f in run['failures'] if (f.get('c4') or {}).get('script_file'))} scripts for "
                     f"{len(run['failures'])} distinct failures")]))
    parts.append("<h2>Failures</h2>")
    parts.append(_table(("#", "Failure", "Seen by", "Cause named by C1", "Test by C4"),
                        [_failure_row(n, f) for n, f in enumerate(run["failures"], start=1)])
                 if run["failures"] else "<p>No failure was seen. That does not prove the app has none.</p>")
    first = min([e["epoch_ms"] for e in events] + [r.started_epoch_ms for r in records if r.started_epoch_ms], default=0)
    lines = [(e["epoch_ms"], "C1", _e(e["action"]), _e(", ".join(f"{k}={v}" for k, v in e["parameters"].items()))[:200])
             for e in events if e["category"] not in ("APP_TELEMETRY", "SCHEDULER")]
    lines += [(r.started_epoch_ms, "C2", f"{r.gesture} {_e(r.target_element_id)}",
               ", ".join([f"stress {r.stress_s:.2f}", _e(r.signal), *([] if r.sent_hit or r.signal == "missed" else ["missed"]),
                          *(f'<span class="bad">{_e(f["detail"])}</span>' for f in r.faults)]))
              for r in records if r.started_epoch_ms]
    parts.append("<h2>Timeline</h2>" + _table(("Seconds", "By", "Event", "Detail"), [
        (f"{(at - first) / 1000:.1f}", *rest) for at, *rest in sorted(lines)]) + "</html>")
    Path(path).write_text("\n".join(parts), encoding="utf-8")
