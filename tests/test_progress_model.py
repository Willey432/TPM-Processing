from cairn.engine.odm import ProgressModel


class Clock:
    t = 0.0
    def __call__(self):
        return self.t


def test_progress_is_smooth_and_never_goes_back():
    c = Clock()
    m = ProgressModel(images=10, expected_s=1000, clock=c)
    vals = [m.value()]
    m.feed("[INFO] Running dataset stage")
    for line in ["[INFO] Running opensfm stage"] + [f"Extracting ROOT_HAHOG features for image {i}" for i in range(10)]:
        c.t += 5
        m.feed(line)
        vals.append(m.value())
    for _ in range(20):
        c.t += 30
        vals.append(m.value())
    m.feed("[INFO] Running openmvs stage")
    vals.append(m.value())
    m.feed("garbage 3% line")
    vals.append(m.value())
    assert all(b >= a for a, b in zip(vals, vals[1:]))
    assert vals[-1] < 70
    assert max(b - a for a, b in zip(vals, vals[1:])) < 40
    m.set_floor(80)
    assert m.value() >= 80
