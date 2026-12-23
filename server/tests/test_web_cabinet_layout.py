"""Authenticated web cabinet presentation preserves the existing action contract."""
from collections import Counter
from html.parser import HTMLParser
from test_browser_cabinet import BASE, browser_login
from test_personal_accounts import _register, EMAIL
from admincenter import create_app


class Page(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.tags = []
        self.feed(source)

    def handle_starttag(self, name, attrs):
        self.tags.append((name, dict(attrs)))

    def ids(self):
        return Counter(attrs["id"] for _, attrs in self.tags if "id" in attrs)

    def node(self, element_id):
        return next((tag, attrs) for tag, attrs in self.tags if attrs.get("id") == element_id)


def test_authenticated_cabinet_modular_layout(tmp_path):
    sent = []
    app = create_app(tmp_path / "synthetic.db", public_base_url=BASE,
                     account_mailer=lambda *a: sent.append(a))
    client = app.test_client()
    _register((client, app.config["ACCOUNTS"], sent, None))
    assert browser_login(client).status_code == 200
    response = client.get("/account", base_url=BASE)
    page = Page(response.text)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert "script-src 'self'" in response.headers["Content-Security-Policy"]
    assert "form-action 'none'" in response.headers["Content-Security-Policy"]
    assert all(value == 1 for value in page.ids().values())
    assert {"message", "cabinet", "email", "status", "until", "trial", "price",
            "save-method", "payment-note", "pay", "reconcile", "renew-status",
            "renew", "orders", "support-reports", "support-note", "support-refresh",
            "logout"} <= set(page.ids())
    for button in ("pay", "reconcile", "renew"):
        assert page.node(button)[0] == "button"
        assert "disabled" in page.node(button)[1]
    assert page.node("status")[1]["data-state"] == "loading"
    assert page.node("message")[1]["aria-live"] == "polite"
    cards = {attrs.get("class") for _, attrs in page.tags}
    assert {"card subscription-card", "card renewal-card", "card auto-card",
            "card history-card", "card support-card", "card device-card"} <= cards
    menu_targets = {"section-subscription", "section-renewal", "section-auto",
                    "section-history", "section-support", "section-devices"}
    links = [attrs for tag, attrs in page.tags if tag == "a"]
    assert {attrs["href"] for attrs in links} == {"#" + name for name in menu_targets}
    assert len(links) == len(menu_targets)
    for name in menu_targets:
        tag, attrs = page.node(name)
        assert tag == "h2" and attrs["tabindex"] == "-1"
    tag, attrs = page.node("sections-menu")
    assert tag == "details" and "open" not in attrs
    assert sum(tag == "summary" for tag, _ in page.tags) == 1
    assert any(tag == "nav" and attrs.get("aria-label") for tag, attrs in page.tags)
    assert not any("style" in attrs for _, attrs in page.tags)
    profile = client.get("/api/account/me", base_url=BASE).json
    assert profile["email"] == EMAIL
    assert profile["price_rub"] == "2000.00"
    assert profile["period_days"] == 30
    assert profile["unlimited_cases"] is True


def test_unauthed_cabinet_and_challenge_keep_existing_controls(tmp_path):
    app = create_app(tmp_path / "synthetic.db", public_base_url=BASE)
    client = app.test_client()
    page = Page(client.get("/account", base_url=BASE).text)
    assert set(page.ids()) == {"message", "login", "email", "password",
                              "enter", "register", "reset"}
    assert page.node("password")[1]["autocomplete"] == "current-password"
    assert page.node("enter")[1]["type"] == "submit"
    for path in ("/account/verify", "/account/reset"):
        page = Page(client.get(path, base_url=BASE).text)
        assert page.node("password")[1]["autocomplete"] == "new-password"
        assert not any("account-shell" in attrs.get("class", "") for _, attrs in page.tags)
    css = client.get("/static/account.css", base_url=BASE).text
    assert all(token in css for token in ("#F6F7FA", "#252A34", "#5B3980",
                                         ".account-shell", "max-width:680px", "system-ui", ".section-menu nav",
                                         "grid-template-columns:minmax(0,1fr)"))
