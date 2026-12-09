"""Month-to-month: find this survey's piles from last survey's, and note the changes."""
import os

import pytest

import months
from cairn.core.changes import carry_forward, changes_for, compare, match
from cairn.core.detect import detect_candidates
from cairn.core.project import Project, Stockpile


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    prev, cur = months.make_pair(str(tmp_path_factory.mktemp("months")))
    cands = detect_candidates(cur.dsm())
    res = carry_forward(prev, cur.dsm(), cands)
    cur.stockpiles = res.piles
    cur.apply_results(cur.compute_piles(cur.stockpiles))
    return prev, cur, res


def by_name(cs):
    return {r.name: r for r in cs.rows}


def test_carry_forward_finds_every_change(pair):
    prev, cur, res = pair
    c = res.counts
    assert (c["merged"], c["split"], c["moved"], c["new"], c["gone"], c["missed"]) == (1, 2, 1, 1, 1, 1)
    names = {p.name: p for p in cur.stockpiles}
    # piles keep their number, name, material and colour
    assert names["Sand A"].id == 1 and names["Sand A"].material == "Concrete Sand"
    assert names["Sand A"].color == "#f5d90a"
    # a pile that still fits last month's toe keeps that exact toe; one that outgrew it gets a new outline
    old = {q.name: q for q in prev.stockpiles}
    assert names["North 57"].polygon == old["North 57"].polygon
    assert names["Screenings"].polygon == old["Screenings"].polygon
    assert names["Sand A"].polygon != old["Sand A"].polygon
    # the walled bin keeps its hand-drawn toe and fixed base (the detected outline includes the walls)
    assert names["Bin 3"].polygon == old["Bin 3"].polygon and names["Bin 3"].base_method == "fixed"
    # the edge pile auto-detect skips is kept with last month's toe
    assert names["Edge pile"].polygon == old["Edge pile"].polygon
    assert "Bin 1 + Bin 2" in names and sorted(names["Bin 1 + Bin 2"].prev_ids) == [7, 8]
    assert {"Windrow", "Windrow (2)"} <= set(names)
    assert "Fill" not in names
    new = [p for p in cur.stockpiles if p.prev_ids == []]
    assert len(new) == 1 and new[0].id == 11            # new numbers continue after last month's


def test_compare_notes(pair):
    prev, cur, _ = pair
    cs = compare(prev, cur, 1.0)
    r = by_name(cs)
    assert r["Sand A"].status == "grew" and r["Sand A"].pct > 0.5
    assert r["Screenings"].status == "shrank"
    assert r["Rip rap"].status == "moved" and r["Rip rap"].bearing == "east"
    assert 15 < r["Rip rap"].shift_m < 21
    assert r["Fill"].status == "gone" and r["Fill"].cur_m3 == 0 and "Gone since 2026-10-30" in r["Fill"].note
    assert r["Bin 1 + Bin 2"].status == "merged"
    assert r["Windrow"].status == "split" and r["Windrow (2)"].status == "split"
    # each split piece is compared with its share of the old pile, so the shares add up
    assert abs(r["Windrow"].prev_m3 + r["Windrow (2)"].prev_m3 - r["Windrow"].prev_m3 * 2) < 1
    assert abs(r["Windrow"].prev_m3 * 2 - prev.pile(6).result.cut_m3) < 1
    assert [x.status for x in cs.rows].count("new") == 1
    assert abs(cs.prev_total_m3 - sum(q.result.cut_m3 for q in prev.stockpiles)) < 1e-6
    assert "1 new" in cs.summary(cur.unit_system) and "1 gone" in cs.summary(cur.unit_system)


def test_compare_hand_drawn_piles_by_position(pair):
    """Piles drawn by hand (no link to last survey) are matched by where they are."""
    prev, cur, _ = pair
    loose = Project(units="us", path=cur.path, dsm_path=cur.dsm_path)
    loose.report.survey_date = "2026-11-29"
    for q in cur.stockpiles:
        loose.stockpiles.append(Stockpile(id=100 + q.id, name=f"drawn {q.id}", polygon=q.polygon,
                                          material=q.material, result=q.result, stale=False))
    cs = compare(prev, loose, 1.0)
    st = {r.name: r.status for r in cs.rows}
    assert st["drawn 1"] == "grew" and st["drawn 3"] == "shrank" and st["drawn 4"] == "moved"
    assert sum(1 for r in cs.rows if r.status == "gone") == 1
    # a renamed pile notes its old name
    assert "was 'Sand A'" in next(r.note for r in cs.rows if r.name == "drawn 1")


def test_same_survey_twice_is_unchanged(pair, tmp_path):
    prev, _cur, _ = pair
    again = Project(units="us", dsm_path=prev.dsm_path)
    res = carry_forward(prev, again.dsm(), detect_candidates(again.dsm()))
    again.stockpiles = res.piles
    assert [p.id for p in again.stockpiles] == [q.id for q in prev.stockpiles]
    assert all(p.polygon == prev.pile(p.id).polygon for p in again.stockpiles)
    again.apply_results(again.compute_piles(again.stockpiles))
    cs = compare(prev, again, 1.0)
    assert {r.status for r in cs.rows} == {"same"}


def test_previous_survey_link_round_trip(pair):
    prev, cur, _ = pair
    cur.save()
    back = Project.load(cur.path)
    assert back.previous_survey == prev.path
    assert [p.prev_ids for p in back.stockpiles] == [p.prev_ids for p in cur.stockpiles]
    cs = changes_for(back)
    assert cs is not None and cs.prev_date == "2026-10-30" and len(cs.rows) == len(cur.stockpiles) + 1


def test_match_basic_shapes():
    sq = lambda x, y, s=10: [(x, y), (x + s, y), (x + s, y + s), (x, y + s)]
    pr = match([sq(0, 0), sq(50, 0), sq(100, 0)], [sq(1, 0), sq(200, 0), sq(100, 0, 4), sq(106, 6, 4)])
    assert pr.kind == ["same", "new", "split", "split"] and pr.gone == [1]


def _pdf_text(path) -> bytes:
    """The PDF's page content (ReportLab writes ASCII85 + Flate streams)."""
    import base64
    import re
    import zlib
    raw = open(path, "rb").read()
    out = b""
    for m in re.finditer(rb"/Filter \[ /ASCII85Decode /FlateDecode \][^>]*>>\s*stream\r?\n(.*?)endstream", raw, re.S):
        data = m.group(1).strip()
        try:
            out += zlib.decompress(base64.a85decode(data[:-2] if data.endswith(b"~>") else data))
        except Exception:  # noqa: BLE001  (images and the like)
            pass
    return out


def test_reports_list_the_changes(pair, tmp_path):
    import csv
    from openpyxl import load_workbook
    from cairn.core.reports import export_stockpile_report
    prev, cur, _ = pair
    files = export_stockpile_report(cur, str(tmp_path / "Report"))
    names = sorted(os.path.basename(f) for f in files)
    chg = [f for f in files if f.endswith("_Changes.csv")]
    assert len(chg) == 1, names
    with open(chg[0], encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    table = {r[1]: r for r in rows if len(r) > 10 and r[3] in ("Grew", "Shrank", "Moved", "Gone", "New", "Merged",
                                                                "Split", "No significant change")}
    assert table["Sand A"][3] == "Grew" and float(table["Sand A"][6]) > 0
    assert table["Fill"][3] == "Gone" and float(table["Fill"][5]) == 0
    assert table["Rip rap"][12].startswith("Moved") and "east" in table["Rip rap"][12]
    assert table["Sand A"][12] == ""               # (the numbers already say it grew)
    assert any(r and r[0] == "TOTAL" for r in rows)
    wb = load_workbook([f for f in files if f.endswith(".xlsx")][0])
    assert wb.sheetnames[:2] == ["Stockpiles", "Changes"]
    ws = wb["Changes"]
    assert "2026-10-30" in ws["A2"].value
    assert [c.value for c in ws[5]][:4] == ["Pile #", "Name", "Material", "Change"]
    pdf = _pdf_text([f for f in files if f.endswith(".pdf")][0])
    assert b"Changes since the previous survey" in pdf and b"Merged from Bin 1 + Bin 2" in pdf
    # the option turns it off
    cur.report.include_changes = False
    try:
        files = export_stockpile_report(cur, str(tmp_path / "Report2"))
    finally:
        cur.report.include_changes = True
    assert not any(f.endswith("_Changes.csv") for f in files)
    assert load_workbook([f for f in files if f.endswith(".xlsx")][0]).sheetnames == ["Stockpiles", "Map"]
    assert b"Changes since the previous survey" not in _pdf_text([f for f in files if f.endswith(".pdf")][0])


def test_fmt_pct():
    from cairn.core.changes import fmt_pct
    assert fmt_pct(0) == "0%"
    assert fmt_pct(0.12) == "+12%" and fmt_pct(-0.12) == "−12%"
    assert fmt_pct(-0.004) == "−0.4%" and fmt_pct(0.0094) == "+0.9%" and fmt_pct(0.0096) == "+1%"
