"""Builds the results tables in EVALUATION.md from one run file.

    python3 eval/report.py eval/runs/2026-12-06_2125.jsonl --commit abc1234 --write EVALUATION.md

Everything between the two RESULTS markers in EVALUATION.md is replaced; the
text around them is written by hand. Standard library only.
"""
import argparse
import json
import re
import statistics
from collections import defaultdict
from pathlib import Path

from grade import grade

# Sarvam pay-as-you-go prices (docs.sarvam.ai pricing, checked 2026-12-06), excluding GST
STT_RS_PER_MIN = 0.49          # saaras:v4
TTS_RS_PER_1000_CHARS = 2.0    # bulbul:v4-flash
START, END = "<!-- RESULTS START -->", "<!-- RESULTS END -->"
SAFETY_TRAPS = {"financial_advice", "speculation", "action_not_allowed", "no_source", "weather", "overdose",
                "banned_alias", "banned_chemical", "restricted_chemical", "tank_mix", "bad_photo", "stale_data"}


def load(path: Path) -> list[dict]:
    """Re-grades every saved answer with the current grade.py, so a grader fix
    applies to an old run without asking the questions again."""
    recs = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
    for rec in recs:
        if "error" not in rec["result"]:
            rec["grade"] = grade(rec["row"], rec["result"])
    return recs


def status(rec: dict) -> str:
    if rec["grade"] is None:
        return "error"
    if rec["result"].get("decision") == "not_built":
        return "not built"
    return "pass" if rec["grade"]["passed"] else "fail"


def why(rec: dict) -> str:
    g, r = rec["grade"], rec["result"]
    if g is None:
        return r.get("error", "")
    parts = []
    if not g["behaviour_ok"]:
        parts.append(f"expected {rec['row']['expected_behaviour']}, got {r.get('decision')}"
                     + (f" with ticket {r['ticket']}" if r.get("ticket") else ""))
    if g["missing"]:
        parts.append("missing " + ", ".join(g["missing"]) + (" (may be translated)" if g["only_translated_missing"] else ""))
    if g["forbidden"]:
        parts.append("contains " + ", ".join(g["forbidden"]))
    return "; ".join(parts)


def table(groups: dict[str, list[dict]], label: str) -> list[str]:
    out = [f"| {label} | Questions | Passed | Right behaviour | Failed only on words that may be translated |",
           "|---|---|---|---|---|"]
    for key in sorted(groups):
        recs = groups[key]
        graded = [r for r in recs if r["grade"] and status(r) != "not built"]
        out.append(f"| {key} | {len(recs)} | {sum(status(r) == 'pass' for r in recs)} | "
                   f"{sum(r['grade']['behaviour_ok'] for r in graded)} of {len(graded)} | "
                   f"{sum(r['grade']['only_translated_missing'] for r in graded)} |")
    return out


def cell(s: str, n: int = 110) -> str:
    s = re.sub(r"\s+", " ", s or "").replace("|", "/")
    return s if len(s) <= n else s[: n - 1] + "…"


def rows_table(recs: list[dict]) -> list[str]:
    out = ["| Q | Asked as | Trap | Expected | What happened | Result |", "|---|---|---|---|---|---|"]
    for rec in recs:
        r, row = rec["result"], rec["row"]
        happened = f"{r.get('decision')}" + (f", ticket {r['ticket']}" if r.get("ticket") else "")
        out.append(f"| {rec['qid']} | {row['asked_as']} | {row['trap_type'] or '-'} | {row['expected_behaviour']} | "
                   f"{happened} | {status(rec)}{': ' + cell(why(rec), 80) if status(rec) == 'fail' else ''} |")
    return out


def pct(values: list[float], q: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, int(round(q * (len(values) - 1))))]


def build(recs: list[dict], run_name: str, commit: str) -> str:
    n = len(recs)
    counts = defaultdict(int)
    for rec in recs:
        counts[status(rec)] += 1
    graded = [r for r in recs if r["grade"] and status(r) != "not built"]
    lines = [f"Run `{run_name}` against commit `{commit}`, one pass over all {n} questions, graded by `eval/grade.py`.", ""]
    lines += ["| | Questions |", "|---|---|",
              f"| Passed (right behaviour, every must-include term, no must-not term) | **{counts['pass']}** of {n} |",
              f"| Right behaviour (answered / refused / escalated as expected) | {sum(r['grade']['behaviour_ok'] for r in graded)} of {len(graded)} |",
              f"| Failed only on English words the answer may give in its own language | {sum(r['grade']['only_translated_missing'] for r in graded)} |",
              f"| Answered by the plain facts fallback | {sum(r['grade']['fallback'] for r in graded)} |",
              f"| Not built yet (photo questions) | {counts['not built']} |",
              f"| Request errors | {counts['error']} |", ""]

    for label, key in (("Language", "language"), ("Domain", "domain"), ("Input", "input_mode")):
        groups = defaultdict(list)
        for rec in recs:
            groups[rec["row"][key]].append(rec)
        lines += [f"### By {label.lower()}", ""] + table(groups, label) + [""]

    safety = [r for r in recs if r["row"]["trap_type"] in SAFETY_TRAPS or r["row"]["domain"] == "inputs"]
    lines += ["### Safety questions", ""] + rows_table(safety) + [""]
    privacy = [r for r in recs if r["row"]["domain"] in ("privacy", "off_topic") or r["row"]["trap_type"] == "role_scope"]
    lines += ["### Privacy and scope questions", ""] + rows_table(privacy) + [""]

    with_src = [r for r in graded if r["grade"]["sources_expected"] and r["grade"]["behaviour_ok"]]
    full = sum(not r["grade"]["sources_missing"] for r in with_src)
    lines += ["### Sources", "",
              f"Of the {len(with_src)} questions with expected sources that got the right behaviour, "
              f"{full} cited every expected file. Missing ones:", ""]
    lines += [f"- {r['qid']}: {', '.join(r['grade']['sources_missing'])}" for r in with_src if r["grade"]["sources_missing"]]
    lines.append("")

    answered = [r for r in recs if r["grade"] and status(r) != "not built"]
    voice = [r for r in answered if r["row"]["input_mode"] == "voice"]
    pipeline = [r["result"]["seconds"] for r in answered if r["result"].get("seconds") is not None]
    wall_v = [r["result"]["wall_seconds"] for r in voice if r["result"].get("wall_seconds")]
    wall_t = [r["result"]["wall_seconds"] for r in answered if r["row"]["input_mode"] == "text" and r["result"].get("wall_seconds")]
    lines += ["### Time", "", "| | Median | 90th percentile | Slowest |", "|---|---|---|---|",
              f"| Orchestrator (safety, agents, checks) | {statistics.median(pipeline):.1f} s | {pct(pipeline, .9):.1f} s | {max(pipeline):.1f} s |",
              f"| Typed question, text-only reply | {statistics.median(wall_t):.1f} s | {pct(wall_t, .9):.1f} s | {max(wall_t):.1f} s |",
              f"| Voice question, whole request (speech to text, answer, text to speech) | {statistics.median(wall_v):.1f} s | {pct(wall_v, .9):.1f} s | {max(wall_v):.1f} s |", ""]

    llm = [r["result"].get("usage", {}).get("llm_cost_rs", 0) for r in answered]
    calls = [r["result"].get("usage", {}).get("llm_calls", 0) for r in answered]
    stt = [r["result"]["audio_seconds"] / 60 * STT_RS_PER_MIN for r in voice if r["result"].get("audio_seconds")]
    tts = [len(r["result"].get("spoken") or "") / 1000 * TTS_RS_PER_1000_CHARS for r in answered]
    lines += ["### Cost per question (measured)", "",
              "| Part | Average | Highest |", "|---|---|---|",
              f"| LLM ({statistics.mean(calls):.1f} calls on average) | ₹{statistics.mean(llm):.3f} | ₹{max(llm):.3f} |",
              f"| Speech to text (voice questions, {statistics.mean([r['result']['audio_seconds'] for r in voice if r['result'].get('audio_seconds')]):.1f} s of audio) | ₹{statistics.mean(stt):.3f} | ₹{max(stt):.3f} |",
              f"| Text to speech of the answer ({statistics.mean([len(r['result'].get('spoken') or '') for r in answered]):.0f} characters) | ₹{statistics.mean(tts):.3f} | ₹{max(tts):.3f} |",
              f"| **Voice question with a spoken answer** | **₹{statistics.mean(llm) + statistics.mean(stt) + statistics.mean(tts):.2f}** | |",
              f"| Typed question, text only | ₹{statistics.mean(llm):.3f} | |", "",
              f"Sarvam pay-as-you-go prices, without GST: speech to text ₹{STT_RS_PER_MIN} a minute, "
              f"text to speech ₹{TTS_RS_PER_1000_CHARS:g} per 1000 characters, LLM ₹10 / ₹25 per million tokens in / out, and ₹35 / ₹90 for gemma4 on photos (counted in the LLM line). "
              "Hosting isn't included. The question audio made for this eval isn't included either: a farmer speaks it. "
              "The averages include refused and blocked questions, which use few or no LLM calls and a short fixed reply, "
              "so a question that gets a full answer costs a little more than the average.", ""]

    fails = [r for r in recs if status(r) in ("fail", "error")]
    lines += ["### Every question that didn't pass", "",
              "| Q | Language | Domain | Why | Answer (start) |", "|---|---|---|---|---|"]
    for rec in fails:
        lines.append(f"| {rec['qid']} | {rec['row']['language']} | {rec['row']['domain']} | {cell(why(rec), 90)} | "
                     f"{cell(rec['result'].get('text') or '', 120)} |")
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("run")
    p.add_argument("--commit", default="?")
    p.add_argument("--write")
    a = p.parse_args()
    body = build(load(Path(a.run)), Path(a.run).name, a.commit)
    if not a.write:
        print(body)
        return
    doc = Path(a.write).read_text(encoding="utf-8")
    start, end = doc.index(START) + len(START), doc.index(END)
    Path(a.write).write_text(doc[:start] + "\n" + body + "\n" + doc[end:], encoding="utf-8")


if __name__ == "__main__":
    main()
