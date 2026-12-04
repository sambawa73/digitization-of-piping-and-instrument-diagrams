# pidtool

Chemie-Tech toolkit for extracting tags and quantities from drawings, and for scoring any
extraction against a completed project's final documents. Track A of the Terminal Data and
Digitization Strategy (Phase 3 foundation).

The legacy Microsoft pipeline in `../src` is kept as a reference for connectivity rules. It is
not used by this package.

## What it does today

| Function | Input | Output |
| --- | --- | --- |
| Sheet integrity check | PDF, DXF | Per sheet: `vector_ok`, `raster`, `text_as_outlines`, `fragmented`, `mixed` or `empty`, with reasons |
| Tag extraction | Vector PDF, DXF | Instruments, valves, equipment and line numbers, each linked to document, sheet and location |
| Symbol counts | DXF | Count per CAD block name (valves, tanks and other symbols drawn as blocks) |
| Tag scoring | Answer key CSV + extraction | Precision, recall and F1 per tag class; missed, extra and wrong-class tags |
| Quantity scoring | Two MTO CSVs | Deviation per item and per unit, within tolerance, under-estimates flagged as bid risk |

Not yet built: scanned-sheet route (OCR and symbol detector), plot plan route measurement,
connectivity graph, MTO engines, CFIHOS/DEXPI export.

## Install

```bash
python3 -m venv .venv-pidtool
. .venv-pidtool/bin/activate
pip install -e "pidtool[dev]"
```

Licence rule: dependencies are MIT, BSD or Apache 2.0 only. Do not add PyMuPDF, Ultralytics
or pyDEXPI (AGPL).

## Use

```bash
# 1. Check which sheets are usable as vector data
pidtool check drawings/*.pdf

# 2. Extract tags from one file
pidtool extract drawings/PID-001.pdf -o out/PID-001.json --csv out/PID-001_tags.csv

# 3. Score against the final instrument index / line list
pidtool score-tags --truth keys/answer_key_tags.csv --pred out/PID-001.json \
    --report out/PID-001_score.md --detail out/PID-001_misses.csv

# 4. Score quantities against the final MTO or cable schedule
pidtool score-qty --truth keys/final_mto.csv --pred out/tool_mto.csv --tolerance 0.05

# Project-specific tag rules (equipment prefixes, line number layout, exclusions)
pidtool --conventions project_conventions.json extract ...

# Synthetic demo: generates sheets with a known answer key and scores them
pidtool demo -o out/demo
```

## Valve take-off from P&ID symbols (DXF)

```bash
pidtool extract sheet.dxf -o out/sheet.json      # once per DXF
pidtool valves out/*.json -o out/valves [--config valves.json]
```

* Body type from the symbol block name (Vball, Vfly, Vgate, Vcheck, Y ...). Unnamed blocks
  (A$C...) are typed from the tags drawn next to them (a block next to STR tags is a strainer);
  every learned type is listed with its evidence.
* Function from the nearest actuated tag (MOV, XEV, FCV ...): a butterfly body next to an MOV
  tag is `MOV BUTTERFLY VALVE`; no such tag means `MANUAL`.
* Tagged relief valves or strainers with no symbol drawn are counted from the tag, in a separate
  "tag only" group.
* The report opens with a drawing-set quality verdict (symbols named or not, tags present or
  not, sheets unreadable), because tender drawing quality varies.
* `valves_mto.csv` is in the quantity answer key format, so `score-qty` compares it with the
  project's valve take-off. `valves.json` can fix a block's type (`"symbol_types": {"A$C24145FDB":
  "STRAINER Y-TYPE"}`) or exclude it (empty type).

Limits: no valve size yet; symbols nested in blocks not counted.

Control valves (FCV, PCV, LCV, TCV, HCV ...) are reported by function only (`FCV VALVE`), with or
without a body symbol, because they are bought by data sheet. `item_map` in valves.json renames
items to the project's take-off names, e.g. `{"KNIFE GATE VALVE$": "GATE VALVE"}` where the
legend draws gate valves with a knife-gate block.

Compare sheet by sheet with a take-off that has one column per drawing (reshaped to
document, item_key, quantity): `pidtool score-qty --by-document --truth takeoff_by_sheet.csv
--pred out/valves/valves_by_document.csv`. Take-off sheets with no quantities are listed as not
populated, with the tool's count, and are not scored.

## Symbol types from the legend sheet

```bash
pidtool legend legend.dxf --drawings dxf/*.dxf -o valves_legend.json --report legend.md
pidtool valves out/*.json --config valves_legend.json -o out/valves
```

The legend sheet names each symbol in words. Legends often use their own blocks, at another
scale and under other names, so drawing blocks are typed by outline shape (any scale, rotation
by 90 degrees or mirror) against each legend symbol. A type is used only when the shape is close
and clearly closer than any symbol of another type; non-valve legend rows (arrows, reducers)
compete too, so they are not mistaken for valves. The report lists each assignment with its
legend text and distances.

## Changes between issues

`pidtool diff --old old/*.json --new new/*.json [--prefix NRV HV]` lists tags removed and added
and symbol counts changed; `--by-sheet` gives one row per drawing number, to see which sheets
changed. Use it to check which issue a take-off was counted from.

Valves known only from a tag are counted once in the whole set, and not at all when a symbol
carries the same tag on another sheet (header and overview sheets list tags of valves drawn
elsewhere). The report lists every tag left out and why.

## Several drawing sheets in one DXF

Consultants often place many sheets side by side in one DWG, and superseded folders may hold
several issues of the same sheet in one file. `extract` finds each sheet's frame (a large
rectangle or border block; if neither, wide empty bands between blocks of line work and text),
labels it with the drawing number from its title block, and keeps tags, symbols and words per
sheet. Bubble text is never joined across sheets, integrity is checked per sheet, and valve rows
name the sheet.

```bash
pidtool sheets out/*.json                                  # list sheets, drawing numbers, title block text
pidtool pick out/file.json --sheets 1,3 -o out/file_s13.json
pidtool pick out/file.json --label 502-019 -o out/file_502-019.json
```

## Plot plan route measurement (piping and cable MTO)

```bash
pidtool route plot_plan.dxf --routes routes.csv --config route_config.json -o out/routes \
    [--locations extra_points.csv]
```

* `route_config.json` (template `templates/route_config.example.json`): which DXF layers carry
  each network (pipe rack centreline, cable trench or tray), snap tolerance for drafting gaps,
  and per-end vertical and termination allowance, wastage %, maximum branch length.
* `routes.csv` (template `templates/routes.example.csv`): `route_id, from_tag, to_tag, network,
  item_key, runs`. Built from the line list or cable schedule.
* End points are found where the tag text is written on the plot plan. Items not labelled can
  be given in `--locations` (`tag, x, y` in drawing units).
* Length per route = (shortest path along the network + branch from each end to the network
  + 2 x (vertical + termination)) x (1 + wastage) x runs.
* Outputs: `routes_measured.csv` (per route, with flags), `routes_mto.csv` (by item key, feeds
  `score-qty`), `routes_report.md` (network diagnostics: parts, gaps bridged, dead ends).
* Problems are flagged, never guessed: tag not found, no connected path, branch longer than the
  limit, tag written more than once. Flagged routes have zero length and must be resolved by hand.

Limits today: DXF only (PDF plot plans need a layer substitute, by colour or line weight); the
end point is the tag label, not the nozzle or the panel; no segregation, tray fill or bend count.

DWG must be converted to DXF first (for example with the free ODA File Converter, or the CAD
system's own export).

## Scanned and outline PDFs (OCR)

Pages with no usable text (scans, or CAD plots with text drawn as outlines) are read by OCR
automatically. Install the OCR extra once: `pip install -e "./pidtool[ocr]"`. OCR tags carry
method `pdf-ocr` and lower confidence; the sheet check notes how many words OCR read. Use
`extract --no-ocr` to skip these pages. Engine: RapidOCR (Apache-2.0) running PaddleOCR models
on onnxruntime, no cloud service.

## Answer keys

Prepared by Estimating from the final project documents, in Excel, saved as CSV. Templates in
`templates/`.

* `answer_key_tags.csv`: `tag_number, tag_class` (class optional: instrument, valve,
  equipment, line). Source: final instrument index, valve list, equipment list, line list.
* `answer_key_quantities.csv`: `item_key, unit, quantity`. Item keys must be written the same
  way in the answer key and the tool output (for example `6" PIPE A1A`, unit `m`).
* `conventions.example.json`: tagging rules. Copy and edit per client or project.

Extra tags of a type that never appears in the answer key (for example hand valves, strainers
or DCS alarms when the key is the instrument index) are listed as "outside key scope" and left
out of precision. Use `score-tags --all-types` to count them anyway.

## Results so far (synthetic sheets only)

| Test | Result |
| --- | --- |
| 20 random vector PDF sheets, 880 tags | 880 found, 0 false |
| Same 20 sheets as DXF | 880 found, 0 false |
| Exploded-line sheet | Flagged `fragmented` |
| Scanned sheet | Flagged `raster`, read by OCR: 97.7 % recall, 100 % precision |
| Synthetic plot plan, 4 routes (m and mm units) | Lengths equal hand calculation |
| Same plan, 0.2 m drafting gap / detached trench / missing tag | Bridged / `no_path` / `to_not_found` |

These sheets were generated by this tool. They prove the pipeline runs; they say nothing about
accuracy on real Chemie-Tech drawings. The first real number comes from the Tier A test terminal.

## Tests

```bash
cd pidtool && python -m pytest -q
```
