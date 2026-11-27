import sqlalchemy as sa

from tests.conftest import post


def item(kit, title: str) -> int:
    with kit.engine.connect() as conn:
        return conn.execute(sa.text("select id from dv_items where title like :t"), {"t": f"{title}%"}).scalar()


def test_board_shows_the_active_sprint(kit) -> None:
    page = kit.client("planner@keel.dev").get("/delivery").text
    assert "Sprint 15" in page and "In progress" in page and "Email a reminder" in page


def test_moving_a_card(kit) -> None:
    client = kit.client("nora@keel.dev")
    card = item(kit, "Single sign-on")
    response = post(
        client,
        f"/delivery/items/{card}/move",
        {"status": "doing"},
        headers={"X-CSRF-Token": client.cookies["keel_csrf"]},
    )
    assert response.json() == {"id": card, "status": "doing"}
    assert post(client, f"/delivery/items/{card}/move", {"status": "nowhere"}).status_code == 422


def test_backlog_items_need_a_sprint(kit) -> None:
    client = kit.client("planner@keel.dev")
    response = post(client, f"/delivery/items/{item(kit, 'Two-factor')}/move", {"status": "todo"})
    assert response.status_code == 422 and "sprint" in response.json()["error"]


def test_points_follow_fibonacci(kit) -> None:
    response = post(
        kit.client("planner@keel.dev"),
        "/t/dv_items/new",
        {"title": "Odd", "kind": "task", "status": "backlog", "priority": "low", "points": "4"},
    )
    assert response.status_code == 422 and "Use one of" in response.text


def test_viewers_cannot_move_cards(kit) -> None:
    assert kit.client("vera@keel.dev").get("/delivery").status_code == 403
