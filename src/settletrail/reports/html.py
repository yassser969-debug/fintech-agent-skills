"""Self-contained local HTML report. Every value from input files is HTML-escaped."""

from __future__ import annotations

from html import escape

from .. import money
from ..analysis import CATEGORY_LABELS

CSS = """
:root{--navy:#1f2a44;--ink:#1b2230;--muted:#5b6474;--line:#e3e6eb;--bg:#f6f7f9;--card:#fff;
--pos:#1d6b48;--neg:#a23b2c;--warn:#8a5a00;--ok:#1d6b48}
*{box-sizing:border-box}body{margin:0;font:14px/1.5 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:var(--ink);background:var(--bg)}
header{background:var(--navy);color:#fff;padding:22px 32px}header h1{margin:0;font-size:20px;letter-spacing:.2px}
header p{margin:4px 0 0;color:#c9d1e0}main{max-width:1180px;margin:0 auto;padding:24px 16px 48px}
section{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:18px 20px;margin:0 0 18px}
h2{font-size:16px;margin:0 0 12px;color:var(--navy)}h3{font-size:14px;margin:16px 0 8px}
.banner{padding:10px 14px;border-radius:6px;margin-bottom:18px;font-weight:600}
.banner.ok{background:#e7f4ee;color:var(--ok)}.banner.bad{background:#fbe9e7;color:var(--neg)}
.banner.hyp{background:#fff4dc;color:var(--warn)}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px}
.kpi{border:1px solid var(--line);border-radius:6px;padding:10px 12px}.kpi b{display:block;font-size:17px}
.kpi span{color:var(--muted);font-size:12px}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:600;font-size:12px}td.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.neg{color:var(--neg)}.pos{color:var(--pos)}.bar{height:8px;border-radius:2px;background:#9aa6bd}
.bar.neg{background:#d7a49b}.bar.pos{background:#9cc9b4}
.st{display:inline-block;padding:1px 7px;border-radius:10px;font-size:11px;font-weight:600;background:#eef0f4;color:var(--muted)}
.st.confirmed{background:#e7f4ee;color:var(--ok)}.st.unexplained{background:#fbe9e7;color:var(--neg)}
.st.ambiguous,.st.insufficient_evidence{background:#fff4dc;color:var(--warn)}
.st.supported_unconfirmed{background:#e8eef9;color:#2b4a85}
.wrap{overflow-x:auto}small,.muted{color:var(--muted)}code{font-size:12px}
details{margin:6px 0}summary{cursor:pointer}
footer{color:var(--muted);font-size:12px;text-align:center;margin-top:24px}
@media print{body{background:#fff}section{break-inside:avoid}}
"""


def _amt(out, minor, cur):
    s = money.format_minor(minor, cur, out.table)
    cls = "neg" if minor < 0 else ("pos" if minor > 0 else "")
    return f'<td class="num {cls}">{escape(s)}</td>'


def _st(s):
    return f'<span class="st {escape(s)}">{escape(s.replace("_", " "))}</span>'


def write_html(out, path, summ):
    r = out.result
    e = escape
    parts = [f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
             f"<title>SettleTrail report</title><style>{CSS}</style></head><body>"
             f"<header><h1>SettleTrail reconciliation report</h1><p>Every financial discrepancy deserves evidence. "
             f"As of {e(summ['as_of'])}.</p></header><main>"]
    if out.scenario:
        parts.append(f"<div class='banner hyp'>{e(out.scenario['label'])}: {e(out.scenario['name'])}</div>")
    if summ["valid"]:
        parts.append("<div class='banner ok'>All financial invariants passed. Figures are reproducible from the input files.</div>")
    else:
        failed = [i for i in summ["invariants"] if not i["passed"]]
        parts.append("<div class='banner bad'>INVALID RESULT - do not rely on these figures. Failed: "
                     + e("; ".join(f"{i['invariant']}: {i['detail']}" for i in failed)) + "</div>")
    for cur, br in out.bridge.items():
        m = out.metrics[cur]
        pc = summ["per_currency"][cur]
        pct = lambda v: "n/a" if v is None else f"{v * 100:.1f}%"
        kp = [("Internal total", br["internal_total_minor"]), ("Bank total", br["bank_total_minor"]),
              ("Signed net difference", br["signed_net_difference_minor"]),
              ("Explained (confirmed)", br["confirmed_explained_minor"]),
              ("Not confirmed", br["not_confirmed_minor"]), ("Unresolved gross exposure", m["unresolved_gross_exposure_minor"])]
        parts.append(f"<section><h2>Summary - {e(cur)}</h2><div class='kpis'>")
        for label, v in kp:
            parts.append(f"<div class='kpi'><span>{e(label)}</span><b>{e(out.fmt(v, cur))}</b></div>")
        for label, v in [("Count coverage (confirmed)", pct(m["transaction_count_coverage"])),
                         ("Monetary coverage (confirmed)", pct(m["monetary_coverage_confirmed"])),
                         ("Explained discrepancy coverage", pct(m["explained_discrepancy_coverage"])),
                         ("Open review items", str(m["open_review_items"]))]:
            parts.append(f"<div class='kpi'><span>{e(label)}</span><b>{e(v)}</b></div>")
        parts.append("</div>")
        biggest = max([abs(l["amount_minor"]) for l in br["lines"]] + [1])
        parts.append("<h3>Reconciliation bridge</h3><div class='wrap'><table><tr><th>Line</th><th>Evidence</th>"
                     "<th style='text-align:right'>Amount</th><th style='width:22%'></th><th>Items</th></tr>")
        parts.append(f"<tr><td><b>Internal records total</b></td><td></td>{_amt(out, br['internal_total_minor'], cur)}<td></td><td></td></tr>")
        for l in br["lines"]:
            w = int(100 * abs(l["amount_minor"]) / biggest)
            cls = "neg" if l["amount_minor"] < 0 else "pos"
            parts.append(f"<tr><td>{e(l['label'])}</td><td>{_st(l['status'])}</td>{_amt(out, l['amount_minor'], cur)}"
                         f"<td><div class='bar {cls}' style='width:{w}%'></div></td><td>{l['items']}</td></tr>")
        parts.append(f"<tr><td><b>Bank total</b></td><td></td>{_amt(out, br['bank_total_minor'], cur)}<td></td><td></td></tr></table></div>")
        parts.append("<p class='muted'>Each line is computed from identified source records. Confirmed lines are "
                     "supported by provider or bank records; other lines need review before they can be relied on. "
                     "Positive and negative items are shown separately in the CSV and Excel outputs.</p></section>")
    parts.append("<section><h2>Review queue</h2><p class='muted'>Priority = documented score of impact, evidence status and age "
                 "(see the 'why' column). Showing the top 40.</p><div class='wrap'><table><tr><th>#</th><th>Exception</th>"
                 "<th>Evidence</th><th style='text-align:right'>Amount</th><th>Why</th><th>Next step</th></tr>")
    exc = {x.exception_id: x for x in r.exceptions}
    for q in out.queue[:40]:
        parts.append(f"<tr><td>{q['rank']}</td><td><b>{e(q['exception_id'])}</b><br><small>{e(CATEGORY_LABELS.get(q['category'], q['category']))}</small></td>"
                     f"<td>{_st(q['status'])}</td>{_amt(out, q['amount_minor'], q['currency'])}<td><small>{e(q['why'])}</small></td>"
                     f"<td>{e(q['next_step'])}</td></tr>")
    parts.append("</table></div></section>")
    parts.append("<section><h2>Exceptions and evidence</h2><p class='muted'>Each exception lists the source rows it rests on.</p>")
    for x in r.exceptions[:300]:
        srcs = "".join(f"<li><code>{e(i)}</code> - {e(r.events[i].provenance.ref())}</li>" for i in x.record_ids if i in r.events)
        parts.append(f"<details><summary><b>{e(x.exception_id)}</b> {_st(x.status)} {e(CATEGORY_LABELS.get(x.category, x.category))} - "
                     f"{e(money.format_minor(x.amount_minor, x.currency, out.table))}</summary>"
                     f"<p>{e(x.explanation)}</p><p><small>Calculation: {e(x.calculation)} | Rule {e(x.rule)}</small></p>"
                     f"<ul>{srcs}</ul>"
                     + (f"<p><small>Evidence needed: {e('; '.join(x.evidence_needed))}</small></p>" if x.evidence_needed else "")
                     + "</details>")
    if len(r.exceptions) > 300:
        parts.append(f"<p class='muted'>{len(r.exceptions) - 300} more exceptions in exceptions.csv.</p>")
    parts.append("</section>")
    dq = summ["data_quality"]
    parts.append(f"<section><h2>Data quality</h2><p>{dq['error']} errors (rows excluded), {dq['warning']} warnings, {dq['info']} notes. "
                 "Excluded rows never enter the reconciliation; see data_quality.csv.</p><table><tr><th>Source</th><th>File</th>"
                 "<th>Rows read</th><th>Events</th><th>Excluded</th></tr>")
    for s, i in summ["inputs"].items():
        parts.append(f"<tr><td>{e(s)}</td><td>{e(i['file'])}</td><td>{i['rows_read']}</td><td>{i['events']}</td><td>{i['excluded_rows']}</td></tr>")
    parts.append("</table></section>")
    man = out.manifest["reproducible"]
    parts.append("<section><h2>Run information</h2><table>")
    for k in ("engine_version", "methodology_version", "ruleset_version", "config_fingerprint", "content_fingerprint"):
        parts.append(f"<tr><th>{e(k.replace('_', ' '))}</th><td><code>{e(str(man[k]))}</code></td></tr>")
    for inv in man["invariants"]:
        parts.append(f"<tr><th>{e(inv['invariant'])}</th><td>{'PASS' if inv['passed'] else 'FAIL'} - {e(inv['detail'])}</td></tr>")
    parts.append("</table></section>")
    parts.append("<footer>Generated locally by SettleTrail " + e(man["engine_version"]) +
                 ". This report assists review; it is not an audit opinion and authorises no transaction.</footer></main></body></html>")
    path.write_text("".join(parts), encoding="utf-8")
