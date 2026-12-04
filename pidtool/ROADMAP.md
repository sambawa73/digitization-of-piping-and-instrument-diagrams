# pidtool roadmap

Purpose: read tender and archive drawings and give Estimating the lists and quantities it now
takes off by hand, with every number traceable to the drawing. The tool reads drawings; it does
not design them and does not price them.

Rule for every phase: a feature is done only when it is scored against an answer key from a
real project, and the report says how far to trust it. No manual checking steps in the workflow.

## Phase 1: P&IDs and plot plans (current)

| Step | Scope | Status |
| --- | --- | --- |
| 1.1 | CAD (DXF) P&ID tags: instruments, valves, equipment, lines | Done. First real project: 83 % of index tags found, at least 96 % of tags the drawings show; equipment precision 100 % |
| 1.2 | Scoring and self-diagnosis: answer-key scoring, misses split into "not on drawing" and "tool miss", line size/spec discrepancies, symbol evidence | Done |
| 1.3 | Valve take-off by type from P&ID symbols, with learned block types and a drawing-quality verdict | Built. Sheet by sheet on the 71 populated take-off sheets: 2,096 against 1,805 (+16.1 %); 19 sheets within 5 %. Take-off errors found: 23 blank sheets, bay sheets counted one arm, 6 tank sheets counted from issue 1 |
| 1.4 | Plot plan route lengths for piping and cable MTO | Built; first real plot plan had no route lines |
| 1.5 | PDF route: real text read directly; scans and text-as-outlines read by OCR (RapidOCR, PaddleOCR models) | Built. Synthetic scan: 97.7 % recall, 100 % precision. Real outline PDFs next |
| 1.6 | OCR engine benchmark on real outline PDFs | Done on 10 sheets: RapidOCR v3 81.1 % recall, v6 74.9 %, Tesseract 33.3 %; v3 kept. All 94 PDFs: 69.0 % recall against 83.4 % for DXF |
| 1.7 | Valve symbols in PDFs: symbol detector trained on DWG/PDF pairs from completed projects (the DWG labels the PDF) | Planned |
| 1.8 | Split multi-sheet DXF files into sheets (frame and title block detection), `sheets` and `pick` commands | Done. First project: 43 files to 94 sheets, 43 superseded files to 232 sheets, all by frame; label fix for phrases in the title corner |
| 1.10 | Legend sheet: type drawing symbols by shape against the legend; issue diff (tags and symbols added or removed) | Done on first project: knife-gate block confirmed as the legend gate valve (gate 103 against 96); diff confirmed 7 sheets of the take-off follow issue 1. Ball and globe outlines not separable by shape: block name kept unless the match is exact |
| 1.9 | Three more projects, chosen for difference: other consultant (CAD), older project, PDF-only tender | Waiting for project selection |

Exit criteria for Phase 1, on at least three projects:
* tags the drawings show: recall at least 95 % on CAD, 90 % on PDF; precision at least 95 %;
* valve counts by type within 5 % of a same-revision take-off;
* every report states drawing quality and the basis of each number.

## Phase 2: tank GA drawings and data sheets

Tank diameter, height, roof and bottom type, nozzle schedule, shell course table; from these,
steel tonnage per tank. Mostly tables and dimensions, so a good fit for the existing readers.

## Phase 3: electrical single-line diagrams and cable schedules

Equipment counts (transformers, switchboards, MCC feeders), cable sizes and counts; link to the
plot plan route lengths from step 1.4.

## Phase 4: piping isometrics and the historic data bank

Bill of materials tables from isometrics for a full piping MTO. Run all phases over the
completed terminals to build comparable data (valves per tank, pipe metres per m3 stored) for
budget estimates and tender benchmarking.

## Phase 5: piping, structural and civil GA

Last: hardest to read reliably (2D views of 3D routing) and least needed at tender stage.
