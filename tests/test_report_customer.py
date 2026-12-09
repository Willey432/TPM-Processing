"""What the customer sees: no uncertainty on reports; the survey date is the day the photos were taken."""
from cairn.core import reports as R
from cairn.core.exif import ImageMeta
from cairn.core.project import Project


def test_reports_never_show_uncertainty():
    p = Project()
    p.report.include_uncertainty = True          # an older project with the box ticked
    keys = [k for _t, k, _n in R._columns(p)]
    assert "pm" not in keys
    assert not any("±" in line or "sigma" in line for line in R.methodology_lines(p))
    assert "uncertainty" not in R.CHANGE_HELP


def test_survey_date_comes_from_the_photos():
    p = Project()
    p.report.survey_date = "2026-12-01"          # picked on the calendar: it wins over the photos
    assert p.survey_date() == "2026-12-01"
    p.images = [ImageMeta(path="a.jpg", name="a.jpg", timestamp="2026-11-29T15:02:11"),
                ImageMeta(path="b.jpg", name="b.jpg", timestamp="2026-11-28T09:41:00"),
                ImageMeta(path="c.jpg", name="c.jpg", timestamp="2000-01-01T00:00:00")]   # unset clock: ignored
    assert p.flight_days() == ["2026-11-28", "2026-11-29"]
    assert p.survey_date() == "2026-12-01"
    p.report.survey_date = ""                    # none picked: the day the photos were taken
    assert p.survey_date() == "2026-11-28"
