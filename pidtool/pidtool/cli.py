"""Command line entry point.

  pidtool check   <drawing.pdf|.dxf> ...            sheet integrity only
  pidtool extract <drawing.pdf|.dxf> -o out.json    tags + integrity + symbol counts
  pidtool score-tags --truth key.csv --pred out.json [--report report.md]
  pidtool score-qty  --truth mto_key.csv --pred mto_tool.csv [--tolerance 0.05]
  pidtool valves  out/*.json -o folder               valve take-off by type from symbols
  pidtool evidence out/*.json [--prefix HV NRV]      tags supported by a drawn symbol
  pidtool route   <plot_plan.dxf> --routes r.csv --config c.json -o folder
  pidtool demo    -o folder                         synthetic sheets + answer key + scores
"""

from __future__ import annotations

import argparse
import json
import csv
import sys
from pathlib import Path

from .conventions import Conventions
from .model import ExtractionResult
from .normalize import TagParser
from . import score as sc


def _extract(path: Path, parser: TagParser, ocr: bool = True, ocr_engine: str = "rapid-v3") -> ExtractionResult:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        from .extract.pdf_vector import extract_pdf
        return extract_pdf(path, parser, ocr=ocr, ocr_engine=ocr_engine)
    if suffix == ".dxf":
        from .extract.dxf import extract_dxf
        return extract_dxf(path, parser)
    raise SystemExit(f"unsupported file type: {path.name} (use PDF or DXF; convert DWG to DXF first)")


def cmd_check(a) -> int:
    parser = TagParser(Conventions.load(a.conventions))
    print("document,sheet,status,reasons")
    for p in a.files:
        for s in _extract(Path(p), parser, ocr=False).integrity:
            print(f'{s.document},{s.sheet},{s.status},"{"; ".join(s.reasons)}"')
    return 0


def cmd_extract(a) -> int:
    parser = TagParser(Conventions.load(a.conventions))
    res = _extract(Path(a.file), parser, ocr=not a.no_ocr, ocr_engine=a.ocr_engine)
    res.save(a.output)
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["tag_number", "tag_class", "sheet", "method", "confidence", "raw_text"])
            for t in res.tags:
                w.writerow([t.tag_number, t.tag_class.value, t.source.sheet if t.source else "",
                            t.source.method if t.source else "", t.confidence, t.raw_text])
    flagged = [s for s in res.integrity if s.status != "vector_ok"]
    print(f"{len(res.tags)} tags from {len(res.integrity)} sheet(s); {len(flagged)} sheet(s) flagged")
    if res.sheets:
        print(f"  file holds {len(res.sheets)} drawing sheets (see `pidtool sheets`; keep some with `pidtool pick`)")
    for s in flagged:
        print(f"  sheet {s.sheet}: {s.status} ({'; '.join(s.reasons)})")
    return 0


def cmd_score_tags(a) -> int:
    truth = sc.read_tag_csv(a.truth)
    pred, docs = sc.load_predicted_many(a.pred)
    s = sc.score_tags(truth, pred, scope_by_prefix=not a.all_types,
                      line_base_match=not a.strict_lines)
    sc.classify_misses(s, truth, docs)
    md = sc.tag_report_md(s, title=a.title)
    if a.report:
        Path(a.report).write_text(md, encoding="utf-8")
    if a.detail:
        sc.write_tag_detail_csv(s, a.detail)
    print(md)
    return 0


def cmd_score_qty(a) -> int:
    if a.by_document:
        s = sc.score_quantities_by_document(sc.read_qty_by_document(a.truth),
                                            sc.read_qty_by_document(a.pred), a.tolerance)
        md = sc.doc_qty_report_md(s, title=a.title)
        if a.report:
            Path(a.report).write_text(md, encoding="utf-8")
        print(md)
        return 0
    s = sc.score_quantities(sc.read_qty_csv(a.truth), sc.read_qty_csv(a.pred), a.tolerance)
    md = sc.qty_report_md(s, title=a.title)
    if a.report:
        Path(a.report).write_text(md, encoding="utf-8")
    print(md)
    return 0


def cmd_context(a) -> int:
    """Print the drawing text around each given tag's loop or line number."""
    from .normalize import TagParser as _TP
    parser = _TP(Conventions.load(a.conventions))
    files = [(Path(p).name, ExtractionResult.load(p)) for p in a.pred]
    for tag in a.tags:
        parsed = parser.parse(tag)
        cls = parsed.tag_class.value if parsed else ""
        core = sc.core_digits(tag, cls)
        print(f"## {tag} (looking for {core!r})")
        hits = 0
        for name, res in files:
            for w in res.words:
                if core and core in sc._digits(w[0]):
                    x, y, h = float(w[1]), float(w[2]), max(float(w[3]), 1e-6)
                    near = [v for v in res.words
                            if abs(float(v[1]) - x) <= a.radius * h and abs(float(v[2]) - y) <= a.radius * h]
                    near.sort(key=lambda v: (round(float(v[2]) / h), float(v[1])))
                    print(f"  {name} @ ({x:.0f}, {-y:.0f}): " + " | ".join(v[0] for v in near))
                    hits += 1
                    if hits >= a.max_hits:
                        break
            if hits >= a.max_hits:
                break
        if not hits:
            print("  number not found in any drawing text")
    return 0


def cmd_valves(a) -> int:
    from .valves import ValveConfig, report_md, valve_takeoff, write_by_document_csv, write_mto_csv
    results = [ExtractionResult.load(p) for p in a.files]
    if not any(r.symbols for r in results):
        print("No symbol positions in these files. Re-run extract on DXF with this version.")
        return 1
    v = valve_takeoff(results, ValveConfig.load(a.config))
    out = Path(a.output)
    out.mkdir(parents=True, exist_ok=True)
    write_mto_csv(v, out / "valves_mto.csv")
    write_by_document_csv(v, out / "valves_by_document.csv")
    md = report_md(v)
    (out / "valves_report.md").write_text(md, encoding="utf-8")
    print(md)
    return 0


def cmd_evidence(a) -> int:
    from .evidence import evidence_report_md, evidence_rows, write_evidence_csv
    results = [ExtractionResult.load(p) for p in a.files]
    rows = evidence_rows(results)
    if not rows:
        print("No symbol evidence in these files. Re-run extract on DXF with this version.")
        return 1
    md = evidence_report_md(rows, [p.upper() for p in a.prefix] if a.prefix else None)
    if a.report:
        Path(a.report).write_text(md, encoding="utf-8")
    if a.csv:
        write_evidence_csv(rows, a.csv)
    print(md)
    return 0


def cmd_sheets(a) -> int:
    """List the drawing sheets found in each extraction file."""
    for p in a.files:
        res = ExtractionResult.load(p)
        if not res.sheets:
            print(f"{Path(p).name}: one sheet (no separate sheet frames found); {len(res.tags)} tags")
            continue
        print(f"{Path(p).name}: {len(res.sheets)} sheets (found by {res.sheets[0].get('method', 'frame')})")
        for s in res.sheets:
            print(f"  {s['index']:>3}  {s.get('label') or '(no drawing number found)':<32} "
                  f"tags {s.get('n_tags', 0):>4}  symbols {s.get('n_symbols', 0):>5}  words {s.get('n_words', 0):>5}"
                  f"  title block: {' | '.join(s.get('title_texts', [])[:8])}")
    return 0


def pick_sheets(res: ExtractionResult, keep: set[int]) -> ExtractionResult:
    from collections import Counter as _C
    out = ExtractionResult(document=res.document, text_height=res.text_height)
    out.sheets = [s for s in res.sheets if s["index"] in keep]
    out.tags = [t for t in res.tags if t.source and t.source.sheet in keep]
    out.integrity = [i for i in res.integrity if i.sheet in keep]
    out.symbols = [s for s in res.symbols if len(s) > 3 and s[3] in keep]
    out.words = [w for w in res.words if len(w) > 4 and w[4] in keep]
    out.texts = sorted({w[0] for w in out.words})
    out.symbol_counts = dict(sorted(_C(s[0] for s in out.symbols).items()))
    return out


def cmd_pick(a) -> int:
    """Keep only chosen sheets of a multi-sheet extraction (by number or drawing-number text)."""
    res = ExtractionResult.load(a.file)
    if not res.sheets:
        print("This file has no separate sheets; nothing to pick.")
        return 1
    keep: set[int] = set()
    for part in (a.sheets or "").split(","):
        part = part.strip()
        if "-" in part and part.replace("-", "").isdigit():
            lo, hi = part.split("-")
            keep |= set(range(int(lo), int(hi) + 1))
        elif part.isdigit():
            keep.add(int(part))
    for text in a.label or []:
        keep |= {s["index"] for s in res.sheets if text.upper() in (s.get("label") or "").upper()}
    if not keep:
        print("No sheets chosen. Use --sheets 1,3 or --label <drawing number text>; see `pidtool sheets`.")
        return 1
    out = pick_sheets(res, keep)
    out.save(a.output)
    print(f"kept sheets {sorted(keep)}: {len(out.tags)} tags, {len(out.symbols)} symbols -> {a.output}")
    return 0


def cmd_diff(a) -> int:
    from .diff import diff_md
    old, new = [ExtractionResult.load(p) for p in a.old], [ExtractionResult.load(p) for p in a.new]
    if a.by_sheet:
        from .diff import sheet_changes_md
        md = sheet_changes_md(old, new)
    else:
        md = diff_md(old, new, a.prefix)
    if a.report:
        Path(a.report).write_text(md, encoding="utf-8")
    print(md)
    return 0


def cmd_legend(a) -> int:
    import ezdxf
    from . import legend as lg
    leg = ezdxf.readfile(a.legend)
    rows = lg.legend_rows(leg)
    if not rows:
        print("No symbol with a description beside it found on the legend sheet.")
        return 1
    drawings = [ezdxf.readfile(p) for p in a.drawings]
    matches = lg.match_blocks(leg, drawings)
    base = json.loads(Path(a.base_config).read_text(encoding="utf-8")) if a.base_config else None
    lg.write_config(matches, a.output, base)
    md = lg.report_md(matches, len(rows))
    if a.report:
        Path(a.report).write_text(md, encoding="utf-8")
    print(md)
    print(f"valve configuration written to {a.output}; use it with `pidtool valves --config {a.output}`")
    return 0


def cmd_route(a) -> int:
    from .plotplan import load_plot_plan
    from .routes import RouteConfig, measure_routes, read_routes, report_md, write_mto_csv, write_results_csv
    from .normalize import normalize_key

    cfg = RouteConfig.load(a.config)
    plan = load_plot_plan(a.plot_plan, cfg, a.locations)
    reqs = read_routes(a.routes)
    results = measure_routes(reqs, plan.networks, cfg.networks, plan.locate)
    for r in results:
        for end in (r.request.from_tag, r.request.to_tag):
            n = plan.duplicates.get(normalize_key(end))
            if n:
                r.flags.append(f"{end} is written {n} times on the plot plan; first occurrence used")
    out = Path(a.output)
    out.mkdir(parents=True, exist_ok=True)
    write_results_csv(results, out / "routes_measured.csv")
    write_mto_csv(results, out / "routes_mto.csv")
    md = report_md(results, [n.diagnostics() for n in plan.networks.values()], cfg.networks)
    src = plan.source_counts()
    md += ("\n## Where tags were found on the drawing\n\n"
           + ", ".join(f"{k}: {v}" for k, v in sorted(src.items()))
           + "\n\nmodel = model space, block = inside blocks, paper = sheet layout mapped through its "
             "viewport, csv = locations file. Check a few paper-space ends by hand: a label placed "
             "beside the item rather than on it shifts the branch length.\n")
    (out / "routes_report.md").write_text(md, encoding="utf-8")
    print(md)
    return 0


def cmd_demo(a) -> int:
    from . import synthetic as syn
    out = Path(a.output)
    out.mkdir(parents=True, exist_ok=True)
    spec = syn.make_spec(seed=a.seed)
    syn.write_answer_key(spec, out / "answer_key.csv")
    syn.write_pdf(spec, out / "sheet_vector.pdf", seed=a.seed)
    syn.write_pdf(spec, out / "sheet_fragmented.pdf", seed=a.seed, fragment=True)
    syn.write_raster_pdf(out / "sheet_vector.pdf", out / "sheet_scanned.pdf")
    syn.write_dxf(spec, out / "sheet.dxf")
    parser = TagParser()
    truth = sc.read_tag_csv(out / "answer_key.csv")
    summary = ["# Demo run on synthetic sheets", "",
               "| File | Sheet status | Tags found | Precision | Recall |", "| --- | --- | ---: | ---: | ---: |"]
    for name in ["sheet_vector.pdf", "sheet.dxf", "sheet_fragmented.pdf", "sheet_scanned.pdf"]:
        res = _extract(out / name, parser)
        res.save(out / f"{Path(name).stem}.json")
        s = sc.score_tags(truth, sc.tags_from_result(res))
        (out / f"{Path(name).stem}_score.md").write_text(sc.tag_report_md(s, title=f"Score: {name}"), encoding="utf-8")
        status = ", ".join(sorted({i.status for i in res.integrity}))
        summary.append(f"| {name} | {status} | {len(res.tags)} | {100*s.overall.precision:.1f}% | {100*s.overall.recall:.1f}% |")
    summary += ["", "Synthetic sheets prove the pipeline runs; they do not prove accuracy on real drawings."]
    (out / "SUMMARY.md").write_text("\n".join(summary), encoding="utf-8")
    print("\n".join(summary))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pidtool", description="Chemie-Tech drawing extraction and scoring")
    ap.add_argument("--conventions", help="project tagging conventions JSON", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("check", help="sheet integrity check")
    p.add_argument("files", nargs="+")
    p.set_defaults(fn=cmd_check)

    p = sub.add_parser("extract", help="extract tags")
    p.add_argument("file")
    p.add_argument("-o", "--output", required=True)
    p.add_argument("--csv", help="also write tag list as CSV")
    p.add_argument("--no-ocr", action="store_true", help="skip scanned / outline pages instead of OCR")
    p.add_argument("--ocr-engine", default="rapid-v3", choices=["rapid-v3", "rapid-v5", "rapid-v6", "tesseract"],
                   help="OCR engine for scanned / outline pages (default rapid-v3)")
    p.set_defaults(fn=cmd_extract)

    p = sub.add_parser("score-tags", help="score tag list against answer key")
    p.add_argument("--truth", required=True)
    p.add_argument("--pred", required=True, nargs="+",
                   help="extraction JSON file(s) or tag CSV; JSON also enables the miss diagnosis")
    p.add_argument("--report")
    p.add_argument("--detail", help="CSV of missed / extra tags")
    p.add_argument("--title", default="Tag extraction score")
    p.add_argument("--all-types", action="store_true",
                   help="count every extra tag against precision, even types the key does not cover")
    p.add_argument("--strict-lines", action="store_true",
                   help="a line whose size or spec differs from the key counts as missed and extra")
    p.set_defaults(fn=cmd_score_tags)

    p = sub.add_parser("score-qty", help="score quantities against answer key")
    p.add_argument("--truth", required=True)
    p.add_argument("--pred", required=True)
    p.add_argument("--tolerance", type=float, default=0.05)
    p.add_argument("--by-document", action="store_true",
                   help="truth and pred are CSVs with a document column (pred: valves_by_document.csv); "
                        "compare sheet by sheet and leave key sheets with no quantities unscored")
    p.add_argument("--report")
    p.add_argument("--title", default="Quantity score")
    p.set_defaults(fn=cmd_score_qty)

    p = sub.add_parser("context", help="show drawing text around tags (diagnose misses)")
    p.add_argument("--pred", required=True, nargs="+", help="extraction JSON files")
    p.add_argument("--tags", required=True, nargs="+")
    p.add_argument("--radius", type=float, default=5.0, help="in text heights")
    p.add_argument("--max-hits", type=int, default=5)
    p.set_defaults(fn=cmd_context)

    p = sub.add_parser("valves", help="valve take-off by type from P&ID symbols")
    p.add_argument("files", nargs="+", help="extraction JSON files (from DXF)")
    p.add_argument("--config", help="valve configuration JSON (symbol_types, radius_h ...)")
    p.add_argument("-o", "--output", default="out/valves")
    p.set_defaults(fn=cmd_valves)

    p = sub.add_parser("evidence", help="check extracted tags against symbols drawn beside them")
    p.add_argument("files", nargs="+", help="extraction JSON files (from DXF)")
    p.add_argument("--prefix", nargs="*", help="only these tag prefixes, e.g. HV NRV STR")
    p.add_argument("--report")
    p.add_argument("--csv", help="one row per tag with its nearest symbol")
    p.set_defaults(fn=cmd_evidence)

    p = sub.add_parser("sheets", help="list the drawing sheets found in extraction files")
    p.add_argument("files", nargs="+", help="extraction JSON files")
    p.set_defaults(fn=cmd_sheets)

    p = sub.add_parser("pick", help="keep only chosen sheets of a multi-sheet extraction")
    p.add_argument("file", help="extraction JSON file")
    p.add_argument("--sheets", help="sheet numbers, e.g. 1,3 or 2-5 (see `pidtool sheets`)")
    p.add_argument("--label", nargs="*", help="keep sheets whose drawing number contains this text")
    p.add_argument("-o", "--output", required=True)
    p.set_defaults(fn=cmd_pick)

    p = sub.add_parser("diff", help="tags and symbols added or removed between two issues")
    p.add_argument("--old", required=True, nargs="+", help="extraction JSON files, older issue")
    p.add_argument("--new", required=True, nargs="+", help="extraction JSON files, newer issue")
    p.add_argument("--prefix", nargs="*", help="only these tag prefixes, e.g. NRV HV")
    p.add_argument("--by-sheet", action="store_true",
                   help="one row per drawing number: which sheets changed between the two sets")
    p.add_argument("--report")
    p.set_defaults(fn=cmd_diff)

    p = sub.add_parser("legend", help="type drawing symbols by shape from the P&ID legend sheet")
    p.add_argument("legend", help="legend sheet DXF")
    p.add_argument("--drawings", required=True, nargs="+", help="P&ID DXF files whose blocks are typed")
    p.add_argument("--base-config", help="existing valves.json to extend (its symbol_types win)")
    p.add_argument("-o", "--output", default="valves_legend.json")
    p.add_argument("--report")
    p.set_defaults(fn=cmd_legend)

    p = sub.add_parser("route", help="measure routes on a plot plan DXF")
    p.add_argument("plot_plan")
    p.add_argument("--routes", required=True, help="CSV: route_id, from_tag, to_tag, network, item_key, runs")
    p.add_argument("--config", required=True, help="route configuration JSON (layers, allowances)")
    p.add_argument("--locations", help="CSV: tag, x, y (drawing units) for items not labelled")
    p.add_argument("-o", "--output", default="out/routes")
    p.set_defaults(fn=cmd_route)

    p = sub.add_parser("demo", help="run on synthetic sheets")
    p.add_argument("-o", "--output", default="out/demo")
    p.add_argument("--seed", type=int, default=1)
    p.set_defaults(fn=cmd_demo)

    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
