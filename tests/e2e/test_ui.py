"""The app in a real browser: what people actually click and type."""

import re

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e


def test_demo_accounts_fill_the_sign_in_form(ui) -> None:
    page = ui.go("/login")
    page.click("[data-demo='vera@keel.dev']")
    expect(page.locator("#email")).to_have_value("vera@keel.dev")
    page.click("button[type=submit]")
    expect(page).to_have_url(re.compile(r"/forecast$"), timeout=5000)


def test_the_palette_jumps_anywhere(ui) -> None:
    page = ui.sign_in("admin@keel.dev")
    page.keyboard.press("Control+k")
    page.keyboard.type("explain")
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile("/admin/explain"))


def test_list_search_updates_in_place(ui) -> None:
    page = ui.sign_in("planner@keel.dev")
    ui.go("/t/fc_customers")
    page.keyboard.press("/")
    page.keyboard.type("aurora")
    expect(page.locator("#rows tr")).to_have_count(1)
    expect(page).to_have_url(re.compile("q=aurora"))


def test_creating_a_record_with_a_searchable_reference(ui) -> None:
    page = ui.sign_in("planner@keel.dev")
    ui.go("/t/dv_items/new")
    page.fill("#f-title", "Keyboard shortcuts cheat sheet")
    page.click("#f-sprint_id")
    page.keyboard.type("15")
    page.locator(".combo-list li", has_text="Sprint 15").click()
    page.select_option("#f-status", "todo")
    page.keyboard.press("Control+s")
    expect(page).to_have_url(re.compile(r"/t/dv_items\?saved=\d+"))
    expect(page.locator("tr.saved")).to_contain_text("Keyboard shortcuts cheat sheet")


def test_archive_asks_first(ui) -> None:
    page = ui.sign_in("admin@keel.dev")
    ui.go("/t/fc_regions")
    page.locator("tbody tr").first.click()
    page.get_by_role("button", name="Archive").click()
    dialog = page.locator("dialog#confirm")
    expect(dialog).to_be_visible()
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_be_hidden()


def test_the_grid_works_like_a_spreadsheet(ui) -> None:
    page = ui.sign_in("nora@keel.dev")
    page.locator(".app-card", has_text="Forecast").click()
    page.locator(".campaign-card").first.click()
    cell = page.locator("td.cell:not(.ro)").first
    grand = page.locator("[data-grand]").first.inner_text()
    cell.click()
    page.keyboard.type("77777")
    page.keyboard.press("Enter")
    expect(cell).to_have_text("77\u202f777")
    expect(page.locator("[data-grand]").first).not_to_have_text(grand)
    cell.click()
    page.keyboard.press("F2")
    page.fill("[data-comment-form] textarea", "Confirmed by the customer.")
    page.get_by_role("button", name="Add comment").click()
    expect(page.locator("[data-comments]")).to_contain_text("Confirmed by the customer.")
    page.reload()
    expect(page.locator("td.cell:not(.ro)").first).to_have_text("77\u202f777")


def test_bulk_bar_appears_with_a_selection(ui) -> None:
    page = ui.sign_in("sam@keel.dev")
    page.locator(".app-card", has_text="Forecast").click()
    page.locator(".campaign-card").first.click()
    bar = page.locator("[data-bulkbar]")
    expect(bar).to_be_hidden()
    page.locator("[data-select-all]").check()
    expect(bar).to_be_visible()
    page.get_by_role("button", name="Mark reviewed").click()
    expect(page.locator(".toast")).to_contain_text("marked as reviewed")


def test_board_cards_move_with_the_keyboard(ui) -> None:
    page = ui.sign_in("planner@keel.dev")
    ui.go("/delivery")
    card = page.locator("[data-lane='todo'] [data-item]").first
    title = card.locator("a").inner_text()
    card.focus()
    page.keyboard.press("ArrowRight")
    expect(page.locator("[data-lane='doing']")).to_contain_text(title)
    page.reload()
    expect(page.locator("[data-lane='doing']")).to_contain_text(title)


def test_matrix_letters_toggle(ui) -> None:
    page = ui.sign_in("admin@keel.dev")
    ui.go("/admin/matrix?app=delivery")
    letter = page.locator("tbody tr").first.locator("button.op", has_text="D").last
    pressed = letter.get_attribute("aria-pressed")
    letter.click()
    expect(page.locator("tbody tr").first.locator("button.op", has_text="D").last).not_to_have_attribute(
        "aria-pressed", pressed or ""
    )


def test_dark_theme(ui) -> None:
    page = ui.sign_in("vera@keel.dev")
    page.click("[data-theme-toggle]")
    theme = page.evaluate("document.documentElement.dataset.theme")
    assert theme in ("dark", "light")
    page.reload()
    assert page.evaluate("document.documentElement.dataset.theme") == theme


@pytest.mark.parametrize("path", ["/", "/forecast", "/t/fc_programs", "/delivery", "/account"])
def test_phones_never_scroll_sideways(ui, path: str) -> None:
    page = ui.page
    page.set_viewport_size({"width": 390, "height": 844})
    ui.sign_in("planner@keel.dev")
    ui.go(path)
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


def test_phone_menu_opens(ui) -> None:
    page = ui.page
    page.set_viewport_size({"width": 390, "height": 844})
    ui.sign_in("planner@keel.dev")
    ui.go("/forecast")
    page.click(".topbar [data-sidebar-toggle]")
    expect(page.locator("#sidebar")).to_have_class(re.compile("open"))
    page.locator("#sidebar a", has_text="Programs").click()
    expect(page).to_have_url(re.compile("/t/fc_programs"))


def test_column_filters_sort_and_pages_without_leaving_the_list(ui) -> None:
    page = ui.sign_in("planner@keel.dev")
    ui.go("/t/fc_programs")
    total = page.locator(".pager .count strong").inner_text()
    page.get_by_label("Filter Code").fill("OR-0")
    expect(page.locator(".pager .count strong")).not_to_have_text(total)
    expect(page.get_by_label("Filter Code")).to_be_focused()
    expect(page).to_have_url(re.compile(r"c\.code=OR-0"))
    page.locator("th[data-sort='nameplate'] button").click()
    expect(page.locator("th[data-sort='nameplate']")).to_have_attribute("aria-sort", "ascending")
    page.locator("th[data-sort='nameplate'] button").click()
    expect(page.locator("th[data-sort='nameplate']")).to_have_attribute("aria-sort", "descending")
    expect(page).to_have_url(re.compile("sort=-nameplate"))
    page.get_by_label("Filter Code").fill("")
    page.get_by_title("Next page").click()
    expect(page.locator(".page-no")).to_have_text(re.compile(r"^2 /"))


def test_the_menu_hides_and_remembers(ui) -> None:
    page = ui.sign_in("admin@keel.dev")
    ui.go("/t/iam_users")
    expect(page.locator("#sidebar")).to_be_visible()
    page.keyboard.press("[")
    expect(page.locator("#sidebar")).to_be_hidden()
    page.reload()
    expect(page.locator("#sidebar")).to_be_hidden()
    page.click(".topbar [data-sidebar-toggle]")
    expect(page.locator("#sidebar")).to_be_visible()
    page.get_by_label("Filter the menu").fill("timing")
    expect(page.locator("#sidebar a:visible")).to_have_count(2)


def test_saving_comes_back_to_the_same_page_of_the_list(ui) -> None:
    page = ui.sign_in("planner@keel.dev")
    ui.go("/t/fc_programs?sort=code&page=2")
    page.locator("#rows tr").first.click()
    expect(page.locator(".kind-record")).to_be_visible()
    page.get_by_role("button", name="Save").click()
    expect(page).to_have_url(re.compile(r"sort=code&page=2&saved="))
