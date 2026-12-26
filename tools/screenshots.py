# /// script
# requires-python = ">=3.13"
# dependencies = ["httpx==0.29.0", "playwright==1.66.0", "pyyaml==6.0.3"]
# ///
"""Takes the pictures of docs/tour.md from the running lab, with a browser that has no window.

    uv run tools/screenshots.py              every picture that the lab can show now
    uv run tools/screenshots.py overview     only this one

For the pictures of a payment it uploads a file to prod, as a client does. Its three payments are above the
limit of the automatic rules, so they wait in the review queue. Once the picture of the queue is taken,
operator1 approves the first and rejects the others.

Grafana shows the last half hour, and there is more to see in it after some traffic (make traffic). With
--until it shows an earlier one, so a picture can be taken again without that much traffic.

Two pictures wait for the right moment and are left as they are at any other: problem needs an open problem in
Zabbix that has a runbook (make drill), and okd needs OKD (make okd-up).
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from functools import cached_property
from urllib.parse import quote

import httpx
import yaml
from playwright.sync_api import Browser, Page, Playwright, ViewportSize, sync_playwright
from playwright.sync_api import Error as BrowserError

import smoke

IMAGES = smoke.REPO / "docs/images"
WIDE: ViewportSize = {"width": 1440, "height": 900}
CONSOLES = {
    "grafana": "http://127.0.0.1:8090/grafana",
    "kibana": "http://127.0.0.1:15601",
    "rabbitmq": "http://127.0.0.1:15672",
    "traefik": "http://127.0.0.1:8088",
    "zabbix": "http://127.0.0.1:8090",
    "okd": "https://console-openshift-console.apps-crc.testing",
}
# What covers a page and says nothing about the lab: Kibana's greetings, the filter of Zabbix, and what
# Traefik sells.
HIDDEN = (
    ".euiToast, .euiTour, .euiGlobalToastList, [data-test-subj='telemetryOptInBanner'], .tabfilter-container,"
    " hub-button-app { display: none; }"
)
PAYMENTS = (
    ("184500.00", "Оплата за насіння, рахунок 1182"),
    ("240000.00", "Оренда складу, грудень"),
)
URGENT = ("118320.50", "Доставка зерна, накладна 77-Б")
LOGS_WITHIN_S = 180
CONSOLES_WITHIN_S = 180


class NotNow(Exception):
    """The lab is not in the state that a picture needs. The text says how it gets there."""


class Studio:
    """The browser, a client and an operator of prod, and the three payments that the pictures show."""

    def __init__(self, browser: Browser, until: datetime | None) -> None:
        self.until = until
        self._browser = browser
        self._env = smoke.load_environment("prod")
        self._operator = ("operator1", smoke.read_secret("prod-operator1"))
        self._in_the_queue: list[int] = []

    @contextmanager
    def page(self, login: tuple[str, str] | None = None, *, strict: bool = False) -> Iterator[Page]:
        """A page in a browser of its own. A strict one keeps to the policy that the server sends with it."""
        context = self._browser.new_context(
            viewport=WIDE,
            device_scale_factor=1.5,
            color_scheme="light",
            locale="en-GB",
            timezone_id="Europe/Kyiv",
            # The lab's own CA and OKD's. Every address is on loopback.
            ignore_https_errors=True,
            # The back office allows no styles but its own, and HIDDEN is one of ours.
            bypass_csp=not strict,
            http_credentials={"username": login[0], "password": login[1]} if login else None,
        )
        page = context.new_page()
        try:
            yield page
        except BrowserError as e:
            raise smoke.SmokeError(f"{' '.join(str(e).split())[:200]}. The page shows: {shown(page)}") from e
        finally:
            context.close()

    def back_office(self, path: str) -> bytes:
        with self.page(self._operator) as page:
            open_page(page, f"{self._env.backoffice}/backoffice/{path}")
            return down_to(page, "main")

    @cached_property
    def uploaded(self) -> tuple[str, str, list[int]]:
        """The id of the client's request, the file's own id, and the bank's numbers of its payments, which
        are waiting for review."""
        msg_id = f"TOUR-{datetime.now(tz=UTC):%Y%m%d%H%M%S}"
        payee = self._env.payee
        transfers = [
            smoke.Transfer(f"{msg_id}-{number}", amount, payee, purpose)
            for number, (amount, purpose) in enumerate(PAYMENTS, start=1)
        ]
        transfers.append(smoke.Transfer(f"{msg_id}-3", URGENT[0], payee, URGENT[1], urgent=True))
        with self._client() as api:
            answer = smoke.expect(
                api.post(
                    "/bo-web/api/v1/documents",
                    content=smoke.pain001(self._env, msg_id, "ТОВ «Лаб Зерно»", transfers),
                    headers={"Content-Type": "application/xml"},
                ),
                201,
                "upload of the payments",
            )
            numbers = sorted(document["id"] for document in answer.json()["documents"])
            self._in_the_queue = numbers
            for number in numbers:
                smoke.wait_for_status(api, number, {"MANUAL"}, time.monotonic() + 60)
        return answer.headers["X-Request-Id"], msg_id, numbers

    @cached_property
    def approved(self) -> int:
        """The first of them, after an operator has approved it and core banking has booked it."""
        _, _, (first, *_) = self.uploaded
        with self._office() as office, self._client() as api:
            smoke.approve(office, first)
            smoke.wait_for_status(api, first, {"POSTED"}, time.monotonic() + 60)
        return first

    def tidy_up(self) -> None:
        """Nothing that was only uploaded for a picture stays in the operators' queue."""
        with self._office() as office:
            for number in self._in_the_queue:
                page = smoke.expect(office.get(f"/backoffice/documents/{number}"), 200, "document page")
                form = smoke.CSRF_FIELD.search(page.text)
                if form:
                    data = {"csrf": form[1], "reason": "Uploaded for a picture"}
                    office.post(f"/backoffice/documents/{number}/reject", data=data)

    def _client(self) -> httpx.Client:
        token = smoke.read_secret(f"prod-client-{self._env.client_code}")
        return httpx.Client(
            base_url=self._env.web,
            verify=smoke.lab_ca(),
            timeout=20,
            headers={"Authorization": f"Bearer {token}"},
        )

    def _office(self) -> httpx.Client:
        return httpx.Client(
            base_url=self._env.backoffice, verify=smoke.lab_ca(), timeout=20, auth=self._operator
        )


def shown(page: Page) -> str:
    """The beginning of its text, as an error only says what did not come, and not what came instead."""
    try:
        return " ".join(page.locator("body").inner_text(timeout=2_000).split())[:200] or "nothing"
    except BrowserError:
        return "nothing that can be read"


def sign_in(page: Page, console: str, path: str, data: object, headers: dict[str, str] | None = None) -> None:
    """After make up a console takes longer to start than the bank does, and is given that time here."""
    deadline = time.monotonic() + CONSOLES_WITHIN_S
    while True:
        try:
            status = page.request.post(f"{CONSOLES[console]}{path}", data=data, headers=headers).status
        except BrowserError:  # nothing listens there yet
            status = 0
        if 200 <= status < 300:
            return
        if status not in {0, 502, 503} or time.monotonic() > deadline:
            raise smoke.SmokeError(f"the login to {console} answers {status or 'nothing'}")
        page.wait_for_timeout(5_000)


def open_page(page: Page, url: str) -> None:
    answer = page.goto(url, wait_until="load", timeout=60_000)
    if answer is not None and answer.status >= 400:
        raise smoke.SmokeError(f"{url} answers {answer.status}")
    page.add_style_tag(content=HIDDEN)


def settle(page: Page, seconds: float = 2) -> None:
    """Dashboards draw after they have their data, and say nowhere when they are done."""
    with suppress(BrowserError):  # a page that keeps asking for news is never idle
        page.wait_for_load_state("networkidle", timeout=20_000)
    page.wait_for_timeout(seconds * 1000)


def down_to(page: Page, *parts: str, margin: int = 24) -> bytes:
    """The page down to the end of the lowest of these parts, without the empty rest."""
    boxes = [element.bounding_box() for part in parts for element in page.locator(part).all()]
    end = max(box["y"] + box["height"] for box in boxes if box) + margin
    height = min(end, WIDE["height"])
    return page.screenshot(clip={"x": 0, "y": 0, "width": WIDE["width"], "height": height})


# What each picture shows


def overview(studio: Studio) -> bytes:
    with studio.page() as page:
        login = {"user": "admin", "password": smoke.read_secret("grafana-admin")}
        sign_in(page, "grafana", "/login", login)
        page.set_viewport_size({"width": 1440, "height": 1060})
        times = "from=now-30m&to=now"
        if studio.until:
            end = int(studio.until.timestamp())
            times = f"from={end - 30 * 60}000&to={end}000"
        open_page(
            page,
            f"{CONSOLES['grafana']}/d/bankops-overview?var-env=prod&{times}&kiosk&theme=light",
        )
        page.get_by_text("Payments waiting").first.wait_for()
        settle(page, 5)
        # The problems and the two rows of graphs below them, without the beginning of the next one.
        return page.screenshot(clip={"x": 0, "y": 0, "width": 1440, "height": 973})


def review_queue(studio: Studio) -> bytes:
    _ = studio.uploaded
    return studio.back_office("")


def payment(studio: Studio) -> bytes:
    return studio.back_office(f"documents/{studio.approved}")


def trace(studio: Studio) -> bytes:
    """One payment in the logs of every service that it passed, without the client's questions about it."""
    request_id, msg_id, _ = studio.uploaded
    number = studio.approved
    query = (
        f'(http.request.id : "{request_id}" or message : "msg_id={msg_id}"'
        f' or message : "document {number}" or message : "document={number}"'
        f" or url.path : *documents/{number}* or url.original : *documents/{number}*)"
        ' and not http.request.method : "GET"'
    )
    state = (
        "columns:!(service.name,host.name,message),dataSource:(dataViewId:bankops-prod,type:dataView),"
        "grid:(columns:(host.name:(width:130),service.name:(width:130))),hideChart:!t,hideSidebar:!t,rowHeight:1,"
        f"query:(language:kuery,query:{rison(query)}),sort:!(!('@timestamp',asc))"
    )
    # Kibana does not start in a browser that passes over its policy. It allows styles like HIDDEN itself.
    with studio.page(strict=True) as page:
        login = {
            "providerType": "basic",
            "providerName": "basic",
            "currentURL": f"{CONSOLES['kibana']}/login",
            "params": {
                "username": "elastic",
                "password": smoke.read_secret("elasticsearch-elastic"),
            },
        }
        sent_by = {"kbn-xsrf": "bank-ops-lab", "x-elastic-internal-origin": "bank-ops-lab"}
        sign_in(page, "kibana", "/internal/security/login", login, sent_by)
        discover = f"{CONSOLES['kibana']}/app/discover#/?_g=(time:(from:now-15m,to:now))"
        open_page(page, f"{discover}&_a=({quote(state, safe='():!,')})")
        refresh_until_complete(page)
        # The eight lines, without the empty rest of the page.
        return page.screenshot(clip={"x": 0, "y": 0, "width": WIDE["width"], "height": 520})


def refresh_until_complete(page: Page) -> None:
    """Discover looks once, and the lines of a payment come from several hosts, one after another. They are
    all there when it finds as many as the time before."""
    found, before = "", ""
    deadline = time.monotonic() + LOGS_WITHIN_S
    while (not found or found != before) and time.monotonic() < deadline:
        page.wait_for_timeout(20_000)
        page.locator("[data-test-subj='querySubmitButton']").first.click()
        settle(page)
        count = page.locator("[data-test-subj='discoverQueryHits']").first
        before, found = found, count.inner_text() if count.count() else ""
    page.locator("[data-test-subj='discoverDocTable'], [data-test-subj='docTable']").first.wait_for()


def queues(studio: Studio) -> bytes:
    with studio.page() as page:
        open_page(page, CONSOLES["rabbitmq"])
        page.locator("input[name=username]").fill("bankops-admin")
        page.locator("input[name=password]").fill(smoke.read_secret("prod-rabbitmq-admin"))
        page.locator("input[type=submit]").click()
        page.locator("#menu").wait_for()
        page.goto(f"{CONSOLES['rabbitmq']}/#/queues")
        page.locator("table.list").first.wait_for()
        settle(page)
        return down_to(page, "table.list", margin=10)


def nodes(studio: Studio) -> bytes:
    """Both nodes of bo-web, as Traefik knows them from Consul."""
    with studio.page() as page:
        services = page.request.get(f"{CONSOLES['traefik']}/api/http/services").json()
        (name,) = [service["name"] for service in services if service["name"].startswith("bo-web@")]
        page.set_viewport_size({"width": WIDE["width"], "height": 640})
        open_page(page, f"{CONSOLES['traefik']}/dashboard/#/http/services/{name}")
        page.get_by_text("Servers", exact=True).first.wait_for()
        settle(page)
        return page.screenshot()


def problem(studio: Studio) -> bytes:
    """An alert, with the menu that leads to its runbook."""
    with studio.page() as page:
        password = smoke.read_secret("zabbix-admin")
        page.request.post(
            f"{CONSOLES['zabbix']}/index.php",
            form={"name": "Admin", "password": password, "enter": "Sign in"},
        )
        open_page(
            page,
            f"{CONSOLES['zabbix']}/zabbix.php?action=problem.view&filter_set=1&show=3&show_opdata=2&sort=clock&sortorder=DESC"
            "&severities[4]=4&severities[5]=5",
        )
        settle(page)
        for name in reversed(page.locator("table.list-table a[data-menu-popup*='\"trigger\"']").all()):
            # Opened with the keyboard, the menu hangs below the name and does not cover it.
            name.press("Enter")
            menu = page.locator(".menu-popup").first
            menu.wait_for()
            runbook = menu.get_by_text("Runbook", exact=True)
            if runbook.count():
                runbook.hover()
                return down_to(page, "table.list-table", ".menu-popup")
            page.keyboard.press("Escape")
            menu.wait_for(state="detached")
    raise NotNow("no open problem has a runbook: make drill opens one")


def okd(studio: Studio) -> bytes:
    environment = yaml.safe_load(smoke.OKD_VARS.read_text(encoding="utf-8"))["okd_bo_env"]
    with studio.page() as page:
        sign_in_to_okd(page)
        page.goto(f"{CONSOLES['okd']}/k8s/ns/bankops-{environment}/deployments/bo-web")
        page.locator("[data-test-id=resource-title]").wait_for()
        settle(page, 5)
        return page.screenshot()


def sign_in_to_okd(page: Page) -> None:
    try:
        page.goto(CONSOLES["okd"], timeout=20_000)
    except BrowserError as e:
        raise NotNow("OKD does not run: make okd-up starts it") from e
    page.locator("#inputUsername").fill("kubeadmin")
    page.locator("#inputPassword").fill(smoke.read_secret("okd-kubeadmin"))
    page.locator("button[type=submit]").click()
    page.wait_for_url(f"{CONSOLES['okd']}/**")
    # The console offers a tour to someone new, some seconds after the first page.
    with suppress(BrowserError):
        page.get_by_role("button", name="Skip tour").click(timeout=20_000)


def rison(text: str) -> str:
    """A string as Kibana writes it into its addresses."""
    return "'" + text.replace("!", "!!").replace("'", "!'") + "'"


SHOTS: dict[str, Callable[[Studio], bytes]] = {
    "overview": overview,
    "review-queue": review_queue,
    "payment": payment,
    "trace": trace,
    "nodes": nodes,
    "queues": queues,
    "problem": problem,
    "okd": okd,
}


def launch(playwright: Playwright) -> Browser:
    """The Chrome that is installed, or else a Chromium that Playwright brings."""
    try:
        return playwright.chromium.launch(channel="chrome")
    except BrowserError:
        subprocess.run(
            [sys.executable, "-m", "playwright", "install", "--only-shell", "chromium"], check=True
        )
        return playwright.chromium.launch()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The pictures of docs/tour.md, from the running lab.")
    parser.add_argument("names", nargs="*", metavar="NAME", help=f"one of {', '.join(SHOTS)}")
    parser.add_argument(
        "--until",
        type=datetime.fromisoformat,
        metavar="TIME",
        help="the end of the half hour that Grafana shows, such as 2026-12-25T16:36",
    )
    arguments = parser.parse_args(argv)
    names = arguments.names or list(SHOTS)
    unknown = set(names) - SHOTS.keys()
    if unknown:
        parser.error(f"there is no picture {', '.join(sorted(unknown))}; there are {', '.join(SHOTS)}")

    IMAGES.mkdir(parents=True, exist_ok=True)
    failed = False
    with sync_playwright() as playwright:
        browser = launch(playwright)
        studio = Studio(browser, arguments.until)
        try:
            for name in names:
                try:
                    (IMAGES / f"{name}.png").write_bytes(SHOTS[name](studio))
                    print(f"ok     {name}")
                except NotNow as e:
                    print(f"later  {name}: {e}")
                except (smoke.SmokeError, httpx.HTTPError, BrowserError) as e:
                    failed = True
                    print(f"FAIL   {name}: {' '.join(str(e).split())[:450]}", file=sys.stderr)
        finally:
            studio.tidy_up()
            browser.close()
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
