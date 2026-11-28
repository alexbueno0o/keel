"""Every main screen at the sizes people actually use: nothing spills, nothing overlaps, the pager is in sight."""

import pytest

pytestmark = pytest.mark.e2e

SIZES = [(1024, 768), (1280, 720), (1366, 768), (1920, 1080), (2560, 1440)]
PAGES = [
    "/",
    "/t/fc_programs",
    "/t/fc_campaigns/1",
    "/forecast",
    "/forecast/campaigns/1",
    "/delivery",
    "/admin/matrix",
    "/admin/system",
]

CHECK = """() => {
  const problems = [];
  const doc = document.documentElement;
  if (doc.scrollWidth > innerWidth + 1) problems.push(`page is ${doc.scrollWidth}px wide`);
  const box = (el) => el.getBoundingClientRect();
  const pager = document.querySelector(".pager");
  if (pager && box(pager).bottom > innerHeight) problems.push("pager below the fold");
  const title = document.querySelector(".page-title h1"), actions = document.querySelector(".page-actions");
  if (title && actions && actions.children.length) {
    const a = box(title), b = box(actions);
    const overlap = !(a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top);
    if (overlap) problems.push("title under the buttons");
  }
  for (const el of document.querySelectorAll(".avatar, .points, .lane-count, .app-mark")) {
    const r = box(el), range = document.createRange();
    range.selectNodeContents(el);
    const t = range.getBoundingClientRect();
    const off = Math.abs((t.left + t.right) / 2 - (r.left + r.right) / 2);
    if (r.width && off > 1.5) problems.push(`${el.className} text off centre`);
  }
  for (const lane of document.querySelectorAll(".lane")) {
    const l = box(lane);
    for (const card of lane.querySelectorAll(".ticket")) {
      if (box(card).right > l.right + 0.5) problems.push("card wider than its lane");
    }
  }
  const heads = document.querySelectorAll(".grid thead tr:first-child th");
  for (let i = 1; i < heads.length; i++) {
    if (box(heads[i]).left < box(heads[i - 1]).right - 1) problems.push("grid headers overlap");
  }
  return problems;
}"""


@pytest.mark.parametrize(("width", "height"), SIZES, ids=[f"{w}x{h}" for w, h in SIZES])
def test_screens_fit(ui, width: int, height: int) -> None:
    page = ui.page
    page.set_viewport_size({"width": width, "height": height})
    ui.sign_in("admin@keel.dev")
    for path in PAGES:
        ui.go(path)
        assert page.evaluate(CHECK) == [], f"{path} at {width}x{height}"


def test_data_gets_the_space(ui) -> None:
    page = ui.page
    page.set_viewport_size({"width": 1366, "height": 768})
    ui.sign_in("planner@keel.dev")
    ui.go("/t/fc_programs")
    table = page.locator(".table-scroll").bounding_box()
    assert table and table["height"] > 768 * 0.7, "the table takes most of the screen"
    ui.go("/forecast/campaigns/1")
    grid = page.locator(".grid-wrap").bounding_box()
    assert grid and grid["height"] > 768 * 0.65, "the grid takes most of the screen"
