"""Customer deliverables: CSV, XLSX and PDF stockpile and cut/fill reports."""
from __future__ import annotations

import csv
import math
import os
import re
from datetime import datetime

from .. import APP_NAME, __version__
from .surface import crs_label
from .volumes import BASE_METHOD_SHORT, BASE_METHODS, METHOD_DESCRIPTIONS

INK = "#191919"
INK2 = "#666666"
HAIR = "#e7e7e7"
HEAD_BG = "#2b2f36"
ZEBRA = "#f6f7f9"


def safe_name(s: str) -> str:
    s = re.sub(r"[^\w\-. ]+", "", s).strip().replace(" ", "_")
    return s or "Report"


def base_filename(project) -> str:
    r = project.report
    return f"{safe_name(r.site or project.name)}_{project.survey_date()}"


# --------------------------------------------------------------- table model
def pile_rows(project):
    """Rows of the pile table in display units (numbers stay numeric)."""
    u = project.unit_system
    rows = []
    for p in sorted(project.stockpiles, key=lambda q: q.id):
        r = p.result
        mat = project.material(p.material)
        tons = project.tonnage_kg(p)
        rows.append({
            "id": p.id, "name": p.own_name, "material": p.material, "color": project.pile_color(p),
            "area": u.area_from_m2(r.area_m2) if r else None,
            "max_h": u.length_from_m(r.max_height_m) if r else None,
            "volume": u.volume_from_m3(r.cut_m3) if r else None,
            "below": u.volume_from_m3(r.fill_m3) if r else None,
            "net": u.volume_from_m3(r.net_m3) if r else None,
            "density": u.density_from_kgm3(mat.density_kgm3),
            "tons": u.mass_from_kg(tons) if r else None,
            "pm": u.volume_from_m3(r.uncertainty_m3) if r else None,
            "value": (u.mass_from_kg(tons) * mat.price_per_ton) if (r and mat.price_per_ton) else None,
            "method": (f"Auto: {BASE_METHOD_SHORT.get(r.method, r.method)}" if r and getattr(r, "auto", False)
                       else BASE_METHOD_SHORT.get(p.base_method, p.base_method)),
            "notes": p.notes, "stale": p.stale or r is None,
            "warnings": "; ".join(r.warnings) if r else "Not computed",
        })
    return rows


def material_rows(project):
    u = project.unit_system
    agg = {}
    for p in project.stockpiles:
        if not p.result:
            continue
        a = agg.setdefault(p.material, {"material": p.material, "piles": 0, "volume": 0.0, "tons": 0.0, "value": 0.0})
        a["piles"] += 1
        a["volume"] += u.volume_from_m3(p.result.cut_m3)
        t = u.mass_from_kg(project.tonnage_kg(p))
        a["tons"] += t
        a["value"] += t * project.material(p.material).price_per_ton
    return sorted(agg.values(), key=lambda a: -a["volume"])


def totals(project):
    rows = pile_rows(project)
    return {
        "area": sum(r["area"] or 0 for r in rows),
        "volume": sum(r["volume"] or 0 for r in rows),
        "tons": sum(r["tons"] or 0 for r in rows),
        "pm": math.sqrt(sum((r["pm"] or 0) ** 2 for r in rows)),
        "value": sum(r["value"] or 0 for r in rows),
        "count": len(rows),
    }


def _columns(project):
    u = project.unit_system
    r = project.report
    # piles are known by number and material; a Name column only when some pile has a name of its own
    named = any(p.own_name for p in project.stockpiles)
    cols = [("Pile #", "id", 0), ("Material", "material", None)] + ([("Name", "name", None)] if named else [])
    cols += [
            (f"Area ({u.area})", "area", 0), (f"Max height ({u.length})", "max_h", 1),
            (f"Volume ({u.volume})", "volume", 1)]
    cols += [(f"Density ({u.density})", "density", 2), (f"Tonnage ({u.mass})", "tons", 1)]
    if r.include_value:
        cols.append(("Value ($)", "value", 0))
    cols += [("Base method", "method", None), ("Notes", "notes", None)]
    return cols


def metadata(project):
    r = project.report
    dsm = project.dsm()
    meta = [("Company", r.company), ("Customer", r.customer), ("Site", r.site or project.name),
            ("Location", r.location), ("Survey date", project.survey_date()),
            ("Prepared by", r.prepared_by),
            ("Coordinate system", crs_label(dsm.crs) if dsm else ""),
            ("Units", project.unit_system.label),
            ("Report generated", datetime.now().strftime("%Y-%m-%d %H:%M"))]
    return [(k, v) for k, v in meta if v]


def _fmt(v, nd):
    if v is None:
        return ""
    if nd is None:
        return v
    return round(float(v), nd) if nd else int(round(float(v)))


# ----------------------------------------------------------------------- CSV
def write_csv(project, path: str) -> str:
    """Excel-friendly CSV (UTF-8 BOM so ² and ³ display correctly)."""
    cols = _columns(project)
    rows = pile_rows(project)
    t = totals(project)
    u = project.unit_system
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if project.report.include_header_block:
            w.writerow(["Stockpile Volume Report"])
            for k, v in metadata(project):
                w.writerow([k, v])
            w.writerow([])
        w.writerow([c[0] for c in cols])
        for r in rows:
            w.writerow([_fmt(r[k], nd) for _, k, nd in cols])
        tot = []
        for title, k, nd in cols:
            if k == "id":
                tot.append("TOTAL")
            elif k in ("area", "volume", "tons", "value"):
                tot.append(_fmt(t[k], nd))
            elif k == "pm":
                tot.append(_fmt(t["pm"], nd))
            else:
                tot.append("")
        w.writerow(tot)
        if project.report.include_header_block:
            w.writerow([])
            w.writerow(["Inventory by material"])
            hdr = ["Material", "Piles", f"Volume ({u.volume})", f"Tonnage ({u.mass})"]
            if project.report.include_value:
                hdr.append("Value ($)")
            w.writerow(hdr)
            for m in material_rows(project):
                row = [m["material"], m["piles"], round(m["volume"], 1), round(m["tons"], 1)]
                if project.report.include_value:
                    row.append(round(m["value"]))
                w.writerow(row)
            w.writerow([])
            w.writerow(["Notes"])
            for line in methodology_lines(project):
                w.writerow([line])
    return path


def methodology_lines(project) -> list[str]:
    u = project.unit_system
    dsm = project.dsm()
    lines = []
    methods = sorted({p.base_method for p in project.stockpiles})
    for m in methods:
        lines.append(f"{BASE_METHOD_SHORT.get(m, m)}: {METHOD_DESCRIPTIONS.get(m, BASE_METHODS.get(m, m))}.")
    if dsm is not None:
        res_m = (project.volume_cell_m or dsm.res * dsm.unit_m)
        lines.append(f"Volumes computed from a {u.fmt_length(res_m, 2)} elevation grid "
                     f"({'drone photogrammetry' if project.images else 'supplied surface'}).")
    if project.images:
        from .exif import summarize
        s = summarize(project.images)
        txt = f"{s.count} images"
        if s.rtk_fixed:
            txt += f", {s.rtk_fixed_pct:.0f}% with RTK fixed positions"
        if s.gsd_cm:
            txt += f", approx. {s.gsd_cm:.1f} cm/px ground resolution"
        lines.append(txt + ".")
    lines.append("Tonnage = volume × bulk density. Densities are typical values unless calibrated; "
                 "verify against scale tickets for financial reconciliation.")
    if project.report.notes:
        lines.append(project.report.notes)
    return lines


# ------------------------------------------------ changes since the previous survey
def report_changes(project):
    """Pile-by-pile changes since the project's previous survey, for the reports: a ChangeSet, or None
    (no previous survey, it can't be found, or the report option is off)."""
    if not getattr(project.report, "include_changes", True) or not project.previous_survey:
        return None
    if not os.path.exists(project.previous_survey):
        return None
    from .changes import changes_for
    try:
        cs = changes_for(project)
    except Exception:  # noqa: BLE001  (a report without this section beats no report)
        return None
    return cs if cs is not None and cs.rows else None


def change_rows(project, cs):
    """The change table in display units (numbers stay numeric; None = not known)."""
    from .changes import STATUS
    u = project.unit_system

    def vol(v):
        return None if v is None else u.volume_from_m3(v)

    def mass(v):
        return None if v is None else u.mass_from_kg(v)

    rows = []
    for r in cs.rows:
        rows.append({
            "id": r.cur_id if r.cur_id is not None else "", "name": r.name, "material": r.material,
            "status": STATUS[r.status][1], "key": r.status, "color": r.color,
            "prev": vol(r.prev_m3), "cur": vol(r.cur_m3), "d": vol(r.d_m3),
            "pct": None if r.pct is None else 100.0 * r.pct,
            "prev_t": mass(r.prev_kg), "cur_t": mass(r.cur_kg), "d_t": mass(r.d_kg),
            "was": ", ".join(f"{i}. {n}" for i, n in zip(r.prev_ids, r.prev_names)),
            "note": _extra_note(r.note),
        })
    return rows


def _extra_note(note: str) -> str:
    """A change note without what the table's columns already say (grew/shrank by …, new, gone, ±volume)."""
    keep = []
    for part in (note or "").split("; "):
        p = part.strip()
        if not p or p.startswith(("Grew ", "Shrank ", "No significant change", "New since", "Gone since")):
            continue
        if p[:1] in "+-−" and p[1:2].isdigit():
            continue
        keep.append(p)
    return "; ".join(keep)


def change_totals(project, cs) -> dict:
    u = project.unit_system
    d = cs.cur_total_m3 - cs.prev_total_m3
    return {"prev": u.volume_from_m3(cs.prev_total_m3), "cur": u.volume_from_m3(cs.cur_total_m3),
            "d": u.volume_from_m3(d), "pct": 100.0 * d / cs.prev_total_m3 if cs.prev_total_m3 else None,
            "prev_t": u.mass_from_kg(cs.prev_total_kg), "cur_t": u.mass_from_kg(cs.cur_total_kg),
            "d_t": u.mass_from_kg(cs.cur_total_kg - cs.prev_total_kg)}


def change_material_rows(project, cs):
    u = project.unit_system
    out = []
    for a in cs.materials:
        d = a["cur_m3"] - a["prev_m3"]
        out.append({"material": a["material"], "prev": u.volume_from_m3(a["prev_m3"]),
                    "cur": u.volume_from_m3(a["cur_m3"]), "d": u.volume_from_m3(d),
                    "pct": 100.0 * d / a["prev_m3"] if a["prev_m3"] > 1e-9 else None,
                    "prev_t": u.mass_from_kg(a["prev_kg"]), "cur_t": u.mass_from_kg(a["cur_kg"]),
                    "d_t": u.mass_from_kg(a["cur_kg"] - a["prev_kg"])})
    return out


def change_summary(project, cs) -> str:
    """One line: the total change and how many piles changed in each way."""
    u = project.unit_system
    t = change_totals(project, cs)
    line = (f"Total volume {t['prev']:,.0f} → {t['cur']:,.0f} {u.volume} ({_signed_num(t['d'])} {u.volume}"
            + (f", {_signed_num(t['pct'], 1 if abs(t['pct']) < 0.95 else 0)}%" if t["pct"] is not None else "")
            + ")")
    from .changes import STATUS
    counts = [f"{cs.count(k)} {STATUS[k][1].lower()}" for k in ("grew", "shrank", "same", "moved", "new", "gone",
                                                                  "merged", "split", "outside") if cs.count(k)]
    return line + (" · " + " · ".join(counts) if counts else "")


def _signed_num(v, nd=0) -> str:
    return f"{v:+,.{nd}f}"


CHANGE_HELP = ("Each pile is matched to the previous survey's by where it sits. Volume changes within 3% "
               "are reported as no significant change. A pile that split is compared "
               "with its share of the old pile; merged piles with the old piles together. Piles outside this flight "
               "are not compared.")


def write_changes_csv(project, cs, path: str) -> str:
    u = project.unit_system
    rows = change_rows(project, cs)
    t = change_totals(project, cs)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Stockpile Changes"])
        w.writerow(["Site", project.report.site or project.name])
        w.writerow(["Previous survey", cs.prev_date])
        w.writerow(["This survey", cs.cur_date])
        w.writerow(["Summary", change_summary(project, cs)])
        w.writerow([])
        w.writerow(["Pile #", "Name", "Material", "Change", f"Previous ({u.volume})", f"This survey ({u.volume})",
                    f"Change ({u.volume})", "Change (%)", f"Previous ({u.mass})", f"This survey ({u.mass})",
                    f"Change ({u.mass})", "Previous pile(s)", "Notes"])
        for r in rows:
            w.writerow([r["id"], r["name"], r["material"], r["status"], _fmt(r["prev"], 1), _fmt(r["cur"], 1),
                        _fmt(r["d"], 1), _fmt(r["pct"], 1), _fmt(r["prev_t"], 1), _fmt(r["cur_t"], 1),
                        _fmt(r["d_t"], 1), r["was"], r["note"].replace("−", "-")])
        w.writerow(["TOTAL", "", "", "", _fmt(t["prev"], 1), _fmt(t["cur"], 1), _fmt(t["d"], 1), _fmt(t["pct"], 1),
                    _fmt(t["prev_t"], 1), _fmt(t["cur_t"], 1), _fmt(t["d_t"], 1), "", ""])
        w.writerow([])
        w.writerow(["Changes by material"])
        w.writerow(["Material", f"Previous ({u.volume})", f"This survey ({u.volume})", f"Change ({u.volume})",
                    "Change (%)", f"Previous ({u.mass})", f"This survey ({u.mass})", f"Change ({u.mass})"])
        for m in change_material_rows(project, cs):
            w.writerow([m["material"], _fmt(m["prev"], 1), _fmt(m["cur"], 1), _fmt(m["d"], 1), _fmt(m["pct"], 1),
                        _fmt(m["prev_t"], 1), _fmt(m["cur_t"], 1), _fmt(m["d_t"], 1)])
        w.writerow([])
        w.writerow([CHANGE_HELP])
    return path


# ---------------------------------------------------------------------- XLSX
def write_xlsx(project, path: str, map_png: str | None = None, changes=None) -> str:
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image as XLImage
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    cols = _columns(project)
    rows = pile_rows(project)
    t = totals(project)
    u = project.unit_system
    wb = Workbook()
    ws = wb.active
    ws.title = "Stockpiles"
    ws.sheet_view.showGridLines = False
    thin = Side(style="thin", color="C2C2C2")
    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor=HEAD_BG.lstrip("#"))
    zebra = PatternFill("solid", fgColor=ZEBRA.lstrip("#"))
    r = project.report

    ws["A1"] = r.site or project.name
    ws["A1"].font = Font(bold=True, size=16)
    ws["A2"] = "Stockpile Volume Report"
    ws["A2"].font = Font(size=11, color="666666")
    row = 4
    for k, v in metadata(project):
        ws.cell(row, 1, k).font = Font(color="666666")
        ws.cell(row, 2, v)
        row += 1
    row += 1
    hdr_row = row
    for ci, (title, _k, _nd) in enumerate(cols, 1):
        c = ws.cell(row, ci, title)
        c.font = head_font
        c.fill = head_fill
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[row].height = 30
    numfmt = {0: "#,##0", 1: "#,##0.0", 2: "0.00"}
    for i, rr in enumerate(rows):
        row += 1
        for ci, (_title, k, nd) in enumerate(cols, 1):
            c = ws.cell(row, ci, _fmt(rr[k], nd))
            if nd is not None and k != "id":
                c.number_format = numfmt.get(nd, "General")
            if i % 2 == 1:
                c.fill = zebra
            if k == "id":
                c.alignment = Alignment(horizontal="center")
                pc = rr.get("color")
                if pc:
                    from .project import ink_on
                    c.fill = PatternFill("solid", fgColor=pc.lstrip("#"))
                    c.font = Font(bold=True, color=ink_on(pc).lstrip("#"))
            c.border = Border(bottom=Side(style="hair", color="E7E7E7"))
    row += 1
    for ci, (_title, k, nd) in enumerate(cols, 1):
        if k == "id":
            v = "TOTAL"
        elif k in ("area", "volume", "tons", "value", "pm"):
            v = _fmt(t[k], nd)
        else:
            v = None
        c = ws.cell(row, ci, v)
        c.font = Font(bold=True)
        c.border = Border(top=Side(style="medium", color="191919"))
        if nd is not None and k != "id":
            c.number_format = numfmt.get(nd, "General")
    ws.freeze_panes = ws.cell(hdr_row + 1, 1)
    widths = {"id": 8, "name": 22, "material": 22, "method": 14, "notes": 40}
    for ci, (_title, k, _nd) in enumerate(cols, 1):
        ws.column_dimensions[get_column_letter(ci)].width = widths.get(k, 15)

    # materials ---------------------------------------------------------------
    row += 3
    ws.cell(row, 1, "Inventory by material").font = Font(bold=True, size=12)
    row += 1
    mh = ["Material", "Piles", f"Volume ({u.volume})", f"Tonnage ({u.mass})"] + (["Value ($)"] if r.include_value else [])
    for ci, h in enumerate(mh, 1):
        c = ws.cell(row, ci, h)
        c.font = head_font
        c.fill = head_fill
    for i, m in enumerate(material_rows(project)):
        row += 1
        vals = [m["material"], m["piles"], round(m["volume"], 1), round(m["tons"], 1)]
        if r.include_value:
            vals.append(round(m["value"]))
        for ci, v in enumerate(vals, 1):
            c = ws.cell(row, ci, v)
            if ci >= 3:
                c.number_format = "#,##0"
            if i % 2:
                c.fill = zebra
    row += 2
    ws.cell(row, 1, "Notes").font = Font(bold=True)
    for line in methodology_lines(project):
        row += 1
        ws.cell(row, 1, line).font = Font(color="666666", size=9)

    if changes is not None:
        _xlsx_changes(wb, project, changes)
    if map_png and os.path.exists(map_png):
        ms = wb.create_sheet("Map")
        ms.sheet_view.showGridLines = False
        img = XLImage(map_png)
        scale = 1100 / img.width
        img.width = int(img.width * scale)
        img.height = int(img.height * scale)
        ms.add_image(img, "A1")
    wb.save(path)
    return path


def _xlsx_changes(wb, project, cs):
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from .project import ink_on
    u = project.unit_system
    ws = wb.create_sheet("Changes")
    ws.sheet_view.showGridLines = False
    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor=HEAD_BG.lstrip("#"))
    zebra = PatternFill("solid", fgColor=ZEBRA.lstrip("#"))
    ws["A1"] = project.report.site or project.name
    ws["A1"].font = Font(bold=True, size=16)
    ws["A2"] = f"Changes since the previous survey ({cs.prev_date} → {cs.cur_date})"
    ws["A2"].font = Font(size=11, color="666666")
    ws["A3"] = change_summary(project, cs)
    hdr = ["Pile #", "Name", "Material", "Change", f"Previous ({u.volume})", f"This survey ({u.volume})",
           f"Change ({u.volume})", "Change (%)", f"Previous ({u.mass})", f"This survey ({u.mass})",
           f"Change ({u.mass})", "Previous pile(s)", "Notes"]
    keys = ["id", "name", "material", "status", "prev", "cur", "d", "pct", "prev_t", "cur_t", "d_t", "was", "note"]
    nums = {"prev", "cur", "d", "prev_t", "cur_t", "d_t"}
    row = 5
    for ci, h in enumerate(hdr, 1):
        c = ws.cell(row, ci, h)
        c.font, c.fill = head_font, head_fill
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[row].height = 30
    hdr_row = row
    for i, r in enumerate(change_rows(project, cs)):
        row += 1
        for ci, k in enumerate(keys, 1):
            v = r[k]
            if k in nums or k == "pct":
                v = _fmt(v, 1)
            elif k == "note":
                v = v.replace("−", "-")
            c = ws.cell(row, ci, v)
            if k in nums:
                c.number_format = '+#,##0;-#,##0;0' if k in ("d", "d_t") else "#,##0"
            elif k == "pct":
                c.number_format = '+0.0"%";-0.0"%";0"%"'
            if i % 2 == 1:
                c.fill = zebra
            if k == "id":
                c.alignment = Alignment(horizontal="center")
                if r["color"]:
                    c.fill = PatternFill("solid", fgColor=r["color"].lstrip("#"))
                    c.font = Font(bold=True, color=ink_on(r["color"]).lstrip("#"))
            c.border = Border(bottom=Side(style="hair", color="E7E7E7"))
    row += 1
    t = change_totals(project, cs)
    for ci, k in enumerate(keys, 1):
        v = {"id": "TOTAL"}.get(k, _fmt(t[k], 1) if k in t else None)
        c = ws.cell(row, ci, v)
        c.font = Font(bold=True)
        c.border = Border(top=Side(style="medium", color="191919"))
        if k in nums:
            c.number_format = '+#,##0;-#,##0;0' if k in ("d", "d_t") else "#,##0"
        elif k == "pct":
            c.number_format = '+0.0"%";-0.0"%";0"%"'
    ws.freeze_panes = ws.cell(hdr_row + 1, 1)
    widths = {"id": 8, "name": 22, "material": 20, "status": 20, "was": 26, "note": 48}
    for ci, k in enumerate(keys, 1):
        ws.column_dimensions[get_column_letter(ci)].width = widths.get(k, 13)
    row += 3
    ws.cell(row, 1, "Changes by material").font = Font(bold=True, size=12)
    row += 1
    mh = ["Material", f"Previous ({u.volume})", f"This survey ({u.volume})", f"Change ({u.volume})", "Change (%)",
          f"Previous ({u.mass})", f"This survey ({u.mass})", f"Change ({u.mass})"]
    for ci, h in enumerate(mh, 1):
        c = ws.cell(row, ci, h)
        c.font, c.fill = head_font, head_fill
        c.alignment = Alignment(wrap_text=True, vertical="center")
    for i, m in enumerate(change_material_rows(project, cs)):
        row += 1
        for ci, k in enumerate(["material", "prev", "cur", "d", "pct", "prev_t", "cur_t", "d_t"], 1):
            v = m[k] if k == "material" else _fmt(m[k], 1)
            c = ws.cell(row, ci, v)
            if k == "pct":
                c.number_format = '+0.0"%";-0.0"%";0"%"'
            elif k != "material":
                c.number_format = '+#,##0;-#,##0;0' if k in ("d", "d_t") else "#,##0"
            if i % 2:
                c.fill = zebra
    row += 2
    ws.cell(row, 1, CHANGE_HELP).font = Font(color="666666", size=9)


# ----------------------------------------------------------------------- PDF
def _pdf_styles():
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    ss = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("t", parent=ss["Title"], fontName="Helvetica-Bold", fontSize=18,
                                leading=22, alignment=0, textColor=INK, spaceAfter=2),
        "sub": ParagraphStyle("s", parent=ss["Normal"], fontSize=10, textColor=INK2, leading=13),
        "h2": ParagraphStyle("h2", parent=ss["Heading2"], fontName="Helvetica-Bold", fontSize=12,
                             textColor=INK, spaceBefore=10, spaceAfter=6),
        "body": ParagraphStyle("b", parent=ss["Normal"], fontSize=8.5, textColor=INK, leading=11),
        "small": ParagraphStyle("sm", parent=ss["Normal"], fontSize=7.5, textColor=INK2, leading=10),
        "cell": ParagraphStyle("c", parent=ss["Normal"], fontSize=8, textColor=INK, leading=10),
        "kpi_v": ParagraphStyle("kv", parent=ss["Normal"], fontName="Helvetica-Bold", fontSize=16,
                                textColor=INK, leading=19),
        "kpi_l": ParagraphStyle("kl", parent=ss["Normal"], fontSize=8, textColor=INK2, leading=10),
    }


def _footer(project):
    def draw(canvas, doc):
        from reportlab.lib.colors import HexColor
        canvas.saveState()
        w, h = doc.pagesize
        canvas.setStrokeColor(HexColor(HAIR))
        canvas.line(doc.leftMargin, 0.45 * 72, w - doc.rightMargin, 0.45 * 72)
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(HexColor(INK2))
        r = project.report
        canvas.drawString(doc.leftMargin, 0.3 * 72, f"{r.site or project.name}  ·  {project.survey_date()}"
                          + (f"  ·  {r.company}" if r.company else ""))
        canvas.drawRightString(w - doc.rightMargin, 0.3 * 72, f"Page {doc.page}")
        canvas.restoreState()
    return draw


def _header_block(project, st, width):
    from reportlab.lib.units import inch
    from reportlab.platypus import Image, Paragraph, Table, TableStyle
    r = project.report
    left = [Paragraph(r.site or project.name, st["title"]),
            Paragraph(" · ".join(x for x in [r.customer, f"Survey date {project.survey_date()}"] if x), st["sub"])]
    right = []
    if r.logo_path and os.path.exists(r.logo_path):
        try:
            from PIL import Image as PILImage
            with PILImage.open(r.logo_path) as im:
                aw, ah = im.size
            hgt = 0.55 * inch
            right.append(Image(r.logo_path, width=hgt * aw / ah, height=hgt))
        except Exception:
            pass
    if r.company:
        right.append(Paragraph(f"<b>{r.company}</b>", st["body"]))
    if r.company_contact:
        right.append(Paragraph(r.company_contact, st["small"]))
    t = Table([[left, right]], colWidths=[width * 0.68, width * 0.32])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                           ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    return t


def _kpis(items, st, width):
    from reportlab.lib.colors import HexColor
    from reportlab.platypus import Paragraph, Table, TableStyle
    cells = [[Paragraph(v, st["kpi_v"]), Paragraph(l, st["kpi_l"])] for l, v in items]
    t = Table([cells], colWidths=[width / len(items)] * len(items))
    t.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.5, HexColor(HAIR)), ("INNERGRID", (0, 0), (-1, -1), 0.5, HexColor(HAIR)),
        ("BACKGROUND", (0, 0), (-1, -1), HexColor("#fbfbfb")),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
    ]))
    return t


def _data_table(header, body, total_row, col_widths, st, numeric_cols, swatches=None):
    from reportlab.lib.colors import HexColor, white
    from reportlab.platypus import Paragraph, Table, TableStyle
    data = [[Paragraph(f"<font color='white'><b>{h}</b></font>", st["cell"]) for h in header]]
    for row in body:      # (a swatch cell stays plain text so its ink can follow the pile's colour)
        data.append([Paragraph(str(v), st["cell"]) if i not in numeric_cols and not (swatches and i == 0) else v
                     for i, v in enumerate(row)])
    if total_row:
        data.append(total_row)
    t = Table(data, colWidths=col_widths, repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), HexColor(HEAD_BG)),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("FONTSIZE", (0, 1), (-1, -1), 8),
        ("TEXTCOLOR", (0, 1), (-1, -1), HexColor(INK)),
        ("LINEBELOW", (0, 1), (-1, -1), 0.25, HexColor(HAIR)),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]
    for c in numeric_cols:
        style.append(("ALIGN", (c, 1), (c, -1), "RIGHT"))
    for i in range(1, len(body) + 1):
        if i % 2 == 0:
            style.append(("BACKGROUND", (0, i), (-1, i), HexColor(ZEBRA)))
    if swatches:
        for i, col in enumerate(swatches, 1):
            style.append(("BACKGROUND", (0, i), (0, i), HexColor(col)))
            from .project import ink_on
            style.append(("TEXTCOLOR", (0, i), (0, i), HexColor(ink_on(col))))
            style.append(("ALIGN", (0, i), (0, i), "CENTER"))
            style.append(("FONTNAME", (0, i), (0, i), "Helvetica-Bold"))
    if total_row:
        style += [("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                  ("LINEABOVE", (0, -1), (-1, -1), 1.0, HexColor(INK)),
                  ("BACKGROUND", (0, -1), (-1, -1), white)]
    t.setStyle(TableStyle(style))
    return t


def _pdf_text(s) -> str:
    """Text for the PDF's built-in fonts (Latin-1 only) inside a Paragraph: '&', '<' escaped."""
    from xml.sax.saxutils import escape
    s = str(s).replace("−", "-").replace("→", "to").replace("’", "'")
    s = "".join(c if ord(c) < 256 else "?" for c in s)
    return escape(s)


def _pdf_changes(project, cs, st, W):
    """'Changes since the previous survey': the summary, each pile, and each material."""
    from reportlab.platypus import CondPageBreak, Paragraph
    from reportlab.lib.units import inch
    u = project.unit_system

    def num(v, nd=0, signed=False):
        if v is None:
            return ""
        return f"{v:+,.{nd}f}" if signed else f"{v:,.{nd}f}"

    def pct(v):
        if v is None:
            return ""
        return f"{v:+.1f}%" if abs(v) < 0.95 and v != 0 else (f"{v:+.0f}%" if v else "0%")

    out = [CondPageBreak(2.2 * inch),
           Paragraph(_pdf_text(f"Changes since the previous survey ({cs.prev_date})"), st["h2"]),
           Paragraph(_pdf_text(change_summary(project, cs)), st["body"])]
    rows = change_rows(project, cs)
    header = ["#", "Pile", "Material", "Change", f"Previous ({u.volume})", f"Now ({u.volume})",
              f"Change ({u.volume})", "Change (%)", f"Change ({u.mass})", "Notes"]
    body = []
    for r in rows:
        body.append([str(r["id"]), _pdf_text(r["name"]), _pdf_text(r["material"]), _pdf_text(r["status"]),
                     num(r["prev"]), num(r["cur"]), num(r["d"], signed=True), pct(r["pct"]),
                     num(r["d_t"], signed=True), _pdf_text(r["note"])])
    t = change_totals(project, cs)
    tot = ["", "TOTAL", "", "", num(t["prev"]), num(t["cur"]), num(t["d"], signed=True), pct(t["pct"]),
           num(t["d_t"], signed=True), ""]
    weights = [0.45, 1.5, 1.4, 1.0, 0.95, 0.85, 0.95, 0.7, 0.9, 2.9]
    cw = [W * w / sum(weights) for w in weights]
    sw = [r["color"] or "#ffffff" for r in rows]
    out.append(_data_table(header, body, tot, cw, st, {4, 5, 6, 7, 8}, swatches=sw))
    mrows = change_material_rows(project, cs)
    if len(mrows) > 1:
        out.append(Paragraph("Changes by material", st["h2"]))
        mh = ["Material", f"Previous ({u.volume})", f"Now ({u.volume})", f"Change ({u.volume})", "Change (%)",
              f"Previous ({u.mass})", f"Now ({u.mass})", f"Change ({u.mass})"]
        mb = [[_pdf_text(m["material"]), num(m["prev"]), num(m["cur"]), num(m["d"], signed=True), pct(m["pct"]),
               num(m["prev_t"]), num(m["cur_t"]), num(m["d_t"], signed=True)] for m in mrows]
        out.append(_data_table(mh, mb, None, [W * 0.3] + [W * 0.1] * 7, st, set(range(1, 8))))
    out.append(Paragraph(_pdf_text(CHANGE_HELP), st["small"]))
    return out


def write_pdf(project, path: str, map_png: str | None = None, changes=None) -> str:
    from reportlab.lib.pagesizes import letter, landscape
    from reportlab.lib.units import inch
    from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer

    u = project.unit_system
    st = _pdf_styles()
    doc = SimpleDocTemplate(path, pagesize=landscape(letter), leftMargin=0.5 * inch, rightMargin=0.5 * inch,
                            topMargin=0.45 * inch, bottomMargin=0.6 * inch,
                            title=f"Stockpile report - {project.report.site or project.name}",
                            author=project.report.company or APP_NAME)
    W = doc.width
    t = totals(project)
    story = [_header_block(project, st, W), Spacer(1, 6)]
    story.append(_kpis([
        ("Total volume", f"{t['volume']:,.0f} {u.volume}"),
        ("Total tonnage", f"{t['tons']:,.0f} {u.mass}"),
        ("Stockpiles", f"{t['count']}"),
        ("Total footprint", f"{t['area']:,.0f} {u.area}"),
    ], st, W))
    story.append(Spacer(1, 8))
    from PIL import Image as PILImage
    if map_png is None:
        from .mapping import render_site_map
        map_png = os.path.splitext(path)[0] + "_pdfmap.png"
        render_site_map(project, map_png, size=(13.0, 6.6), dpi=220, title_block=False)
        _tmp_map = map_png
    else:
        _tmp_map = None
    with PILImage.open(map_png) as im:
        iw, ih = im.size
    max_h = doc.height - 1.75 * inch
    mw = W
    mh = mw * ih / iw
    if mh > max_h:
        mh = max_h
        mw = mh * iw / ih
    story.append(Image(map_png, width=mw, height=mh))
    story.append(PageBreak())

    # table page ----------------------------------------------------------------
    story.append(Paragraph("Stockpile volumes", st["h2"]))
    cols = [c for c in _columns(project) if c[1] != "notes"]
    header = [c[0] for c in cols]
    rows = pile_rows(project)
    numeric = {i for i, c in enumerate(cols) if c[2] is not None and c[1] != "id"}
    body = []
    for r in rows:
        line = []
        for title, k, nd in cols:
            v = r[k]
            if k == "id":
                line.append(str(v))
            elif nd is None:
                line.append(v or "")
            else:
                line.append("" if v is None else (f"{v:,.{nd}f}"))
        body.append(line)
    tot = []
    for title, k, nd in cols:
        if k == "id":
            tot.append("")
        elif k == "name":
            tot.append("TOTAL")
        elif k in ("area", "volume", "tons", "value", "pm"):
            tot.append(f"{t[k]:,.{nd}f}")
        else:
            tot.append("")
    weights = {"id": 0.5, "name": 1.6, "material": 1.6, "method": 1.0}
    ws = [weights.get(c[1], 1.0) for c in cols]
    cw = [W * w / sum(ws) for w in ws]
    sw = [project.pile_color(p) for p in sorted(project.stockpiles, key=lambda q: q.id)]
    story.append(_data_table(header, body, tot, cw, st, numeric, swatches=sw))

    story.append(Paragraph("Inventory by material", st["h2"]))
    mrows = material_rows(project)
    mh_ = ["Material", "Piles", f"Volume ({u.volume})", f"Tonnage ({u.mass})"]
    mb = [[m["material"], str(m["piles"]), f"{m['volume']:,.0f}", f"{m['tons']:,.0f}"] for m in mrows]
    if project.report.include_value:
        mh_.append("Value ($)")
        for row_, m in zip(mb, mrows):
            row_.append(f"{m['value']:,.0f}")
    story.append(_data_table(mh_, mb, None, [W * 0.4] + [W * 0.6 / (len(mh_) - 1)] * (len(mh_) - 1), st,
                             set(range(1, len(mh_)))))

    if changes is not None:
        story += _pdf_changes(project, changes, st, W)

    notes_rows = [p for p in rows if p["notes"]]          # the program's own checks stay off the customer's copy
    if notes_rows:
        story.append(Paragraph("Pile notes", st["h2"]))
        for r in notes_rows:
            txt = f"<b>{r['id']}. {r['name']}</b> - {r['notes']}" if r["notes"] else f"<b>{r['id']}. {r['name']}</b>"
            story.append(Paragraph(txt, st["body"]))
    story.append(Paragraph("Method", st["h2"]))
    for line in methodology_lines(project):
        story.append(Paragraph(line, st["small"]))
    doc.build(story, onFirstPage=_footer(project), onLaterPages=_footer(project))
    if _tmp_map:
        try:
            os.remove(_tmp_map)
        except OSError:
            pass
    return path


# -------------------------------------------------------------- the bundle
def export_stockpile_report(project, folder: str, csv_on=True, xlsx_on=True, pdf_on=True, png_on=True,
                            dpi=200) -> list[str]:
    from .mapping import render_site_map
    os.makedirs(folder, exist_ok=True)
    stem = os.path.join(folder, base_filename(project) + "_Stockpiles")
    for p in project.stockpiles:
        if p.stale or p.result is None:
            project.compute_pile(p)
    out = []
    png = stem + "_Map.png"
    render_site_map(project, png, dpi=dpi)
    if png_on:
        out.append(png)
    cs = report_changes(project) if (csv_on or xlsx_on or pdf_on) else None
    if csv_on:
        out.append(write_csv(project, stem + ".csv"))
        if cs is not None:
            out.append(write_changes_csv(project, cs, os.path.join(folder, base_filename(project) + "_Changes.csv")))
    if xlsx_on:
        out.append(write_xlsx(project, stem + ".xlsx", png, changes=cs))
    if pdf_on:
        out.append(write_pdf(project, stem + ".pdf", changes=cs))
    if not png_on:
        try:
            os.remove(png)
        except OSError:
            pass
    return out


# ------------------------------------------------------------- cut / fill
def write_cutfill_csv(project, result, path: str) -> str:
    u = project.unit_system
    from .cutfill import MODES
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Cut / Fill Report"])
        for k, v in metadata(project):
            w.writerow([k, v])
        w.writerow(["Comparison", MODES.get(result.mode, result.mode)])
        w.writerow(["Reference surface", result.reference_label])
        w.writerow(["Grid cell", u.fmt_length(result.cell_m, 2)])
        if result.tolerance_m:
            w.writerow(["On-grade tolerance", "± " + u.fmt_length(result.tolerance_m, 2)])
        w.writerow([])
        hdr = ["Region", f"Cut ({u.volume})", f"Fill ({u.volume})", f"Net fill - cut ({u.volume})",
               f"Cut area ({u.area})", f"Fill area ({u.area})", f"Total area ({u.area})"]
        w.writerow(hdr)
        for reg in list(result.regions) + [result.total]:
            w.writerow([reg.name if reg is not result.total else "TOTAL",
                        round(u.volume_from_m3(reg.cut_m3), 1), round(u.volume_from_m3(reg.fill_m3), 1),
                        round(u.volume_from_m3(reg.net_m3), 1), round(u.area_from_m2(reg.cut_area_m2)),
                        round(u.area_from_m2(reg.fill_area_m2)), round(u.area_from_m2(reg.area_m2))])
        w.writerow([])
        w.writerow(["Max cut depth", u.fmt_length(result.max_cut_m)])
        w.writerow(["Max fill depth", u.fmt_length(result.max_fill_m)])
        w.writerow(["Data coverage", f"{result.coverage_pct:.1f}%"])
        for wmsg in result.warnings:
            w.writerow(["Warning", wmsg])
    return path


def write_cutfill_pdf(project, result, path: str, map_png: str | None = None) -> str:
    from reportlab.lib.pagesizes import letter, landscape
    from reportlab.lib.units import inch
    from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer
    from .cutfill import MODES
    u = project.unit_system
    st = _pdf_styles()
    doc = SimpleDocTemplate(path, pagesize=landscape(letter), leftMargin=0.5 * inch, rightMargin=0.5 * inch,
                            topMargin=0.45 * inch, bottomMargin=0.6 * inch,
                            title=f"Cut/fill report - {project.report.site or project.name}")
    W = doc.width
    t = result.total
    story = [_header_block(project, st, W), Spacer(1, 6),
             _kpis([("Cut", u.fmt_volume(t.cut_m3)), ("Fill", u.fmt_volume(t.fill_m3)),
                    ("Net (fill - cut)", u.fmt_volume(t.net_m3)),
                    ("Area", f"{u.fmt_area(t.area_m2)}")], st, W), Spacer(1, 8)]
    from PIL import Image as PILImage
    from .mapping import render_cutfill_map
    tmp = os.path.splitext(path)[0] + "_pdfmap.png"
    render_cutfill_map(project, result, tmp, size=(13.0, 6.6), dpi=220, title_block=False)
    with PILImage.open(tmp) as im:
        iw, ih = im.size
    mh = min(doc.height - 1.75 * inch, W * ih / iw)
    story.append(Image(tmp, width=mh * iw / ih, height=mh))
    if result.regions:
        story.append(PageBreak())
        story.append(Paragraph("Cut / fill by region", st["h2"]))
        hdr = ["Region", f"Cut ({u.volume})", f"Fill ({u.volume})", f"Net ({u.volume})", f"Area ({u.area})"]
        body = [[r.name, f"{u.volume_from_m3(r.cut_m3):,.0f}", f"{u.volume_from_m3(r.fill_m3):,.0f}",
                 f"{u.volume_from_m3(r.net_m3):,.0f}", f"{u.area_from_m2(r.area_m2):,.0f}"] for r in result.regions]
        story.append(_data_table(hdr, body, None, [W * 0.36] + [W * 0.16] * 4, st, {1, 2, 3, 4}))
    story.append(Paragraph("Method", st["h2"]))
    story.append(Paragraph(
        f"{MODES.get(result.mode)}. Reference: {result.reference_label}. Surfaces were compared on a "
        f"{u.fmt_length(result.cell_m, 2)} grid. " +
        ("Cut = survey above design; fill = survey below design." if result.mode == "design" else
         "Cut = material removed since the earlier survey; fill = material added."), st["small"]))
    if result.warnings:
        for wmsg in result.warnings:
            story.append(Paragraph("Note: " + wmsg, st["small"]))
    doc.build(story, onFirstPage=_footer(project), onLaterPages=_footer(project))
    try:
        os.remove(tmp)
    except OSError:
        pass
    return path


def export_cutfill_report(project, result, folder: str, dpi=200) -> list[str]:
    from .mapping import render_cutfill_map
    from .exports import cutfill_to_geotiff
    os.makedirs(folder, exist_ok=True)
    stem = os.path.join(folder, base_filename(project) + "_CutFill")
    png = stem + "_Map.png"
    render_cutfill_map(project, result, png, dpi=dpi)
    return [png, write_cutfill_csv(project, result, stem + ".csv"),
            write_cutfill_pdf(project, result, stem + ".pdf", png),
            cutfill_to_geotiff(result, stem + "_depth_m.tif")]
