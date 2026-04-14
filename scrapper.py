import asyncio
import json
import re
from datetime import datetime

from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from playwright.async_api import async_playwright

#Credentials
DASHBOARD_URL = "https://us-east-1.quicksight.aws.amazon.com/sn/account/vault-network-inteview/dashboards/3b1cdcb4-3d00-4612-9ff3-4940982b2e99"
ACCOUNT_NAME = "vault-network-inteview"
USERNAME = "candidate@vaultsportshq.com"
PASSWORD = "Vault!nterview1"

OUTPUT_FILE = "output.json"
TITLE = "Sum of Ftds and Sum of Registrations by Code, Date, and State"
HEADERS = {"Code", "Date", "State", "FTDs", "Registrations"}
#Keys to match the dashboard
ROW_KEY = re.compile(r"AFF\d+")
STATE_RE = re.compile(r"[A-Z]{2}")
NUMBER_RE = re.compile(r"\d[\d,]*")

#Converting into ISO format date
def normalize_date(value: str) -> str:
    return datetime.strptime(value.strip(), "%b %d, %Y").strftime("%Y-%m-%d")

def row_id(row: dict) -> tuple[str, str, str]:
    return row["date"], row["code"], row["state"]

#not considering headers  as data rows, validating each field of data
def is_data_row(parts: list[str]) -> bool:
    code, _, state, ftds, registrations = parts
    return bool(
        ROW_KEY.fullmatch(code)
        and STATE_RE.fullmatch(state)
        and NUMBER_RE.fullmatch(ftds)
        and NUMBER_RE.fullmatch(registrations)
    )


def parse_visual_text(text: str) -> list[dict]:
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip()
        and line.strip() != TITLE
        and line.strip() not in HEADERS
        and not line.strip().startswith("New data present for visual")
    ]

    rows = {}
    index = 0
    while index + 4 < len(lines):
        parts = lines[index : index + 5]
        if is_data_row(parts):
            code, date_text, state, ftds, registrations = parts
            row = {
                "date": normalize_date(date_text),
                "code": code,
                "state": state,
                "ftds": int(ftds.replace(",", "")),
                "registrations": int(registrations.replace(",", "")),
            }
            rows[row_id(row)] = row
            index += 5
            continue
        index += 1

    return list(rows.values())


async def click_first_visible(locator, timeout: int = 1000) -> bool:
    count = await locator.count()
    for index in range(count):
        candidate = locator.nth(index)
        try:
            if await candidate.is_visible():
                await candidate.click(timeout=timeout)
                return True
        except Exception:
            continue
    return False

#dismiss any popups if there on screen 
async def dismiss_popups(page) -> None:
    modal_selectors = [
        '[data-automation-id="welcome-modal"]',
        '[role="dialog"]',
        ".MuiDialog-root",
        ".MuiModal-root",
    ]

    for _ in range(4):
        closed_any = False
        for selector in modal_selectors:
            modals = page.locator(selector)
            for index in range(await modals.count()):
                modal = modals.nth(index)
                try:
                    if not await modal.is_visible():
                        continue
                    buttons = modal.locator("button")
                    if await click_first_visible(buttons):
                        await page.wait_for_timeout(400)
                        closed_any = True
                        continue
                    await page.keyboard.press("Escape")
                    await page.wait_for_timeout(400)
                    closed_any = True
                except Exception:
                    continue
        if not closed_any:
            return

#fills input
async def fill_input(page, label: str, value: str) -> None:
    field = page.get_by_label(label, exact=False)
    await field.wait_for(state="visible", timeout=15000)
    await field.fill(value)

#fills login page
async def login(page) -> None:
    await page.goto(DASHBOARD_URL, wait_until="domcontentloaded")

    try:
        await fill_input(page, "account name", ACCOUNT_NAME)
        await page.get_by_role("button", name="Next").click()
    except PlaywrightTimeoutError:
        pass

    await fill_input(page, "Username", USERNAME)
    await page.get_by_role("button", name="Next").click()

    password = page.locator('input[type="password"]')
    await password.wait_for(state="visible", timeout=15000)
    await password.fill(PASSWORD)
    await page.get_by_role("button", name="Sign in").click()

    await page.wait_for_load_state("networkidle", timeout=60000)
    await page.wait_for_timeout(2000)
    await dismiss_popups(page)


async def wait_for_dashboard(page, timeout_ms: int = 90000) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + (timeout_ms / 1000)
    while loop.time() < deadline:
        await dismiss_popups(page)
        container = await find_visual_container(page, timeout_ms=2500)
        if container:
            return
        await page.wait_for_timeout(1500)
    raise RuntimeError(f"Dashboard visual did not load within {timeout_ms} ms")

#see the page visual container
async def find_visual_container(page, timeout_ms: int = 2000):
    for context in [page, *page.frames]:
        try:
            title = context.get_by_text(TITLE, exact=True).first
            await title.wait_for(state="visible", timeout=timeout_ms)

            container = title.locator("xpath=ancestor::div[1]")
            for _ in range(10):
                parent = container.locator("xpath=..")
                if await parent.count() == 0:
                    break
                text = await parent.inner_text()
                if "AFF" in text and "Registrations" in text and "FTDs" in text:
                    return parent
                container = parent
        except Exception:
            continue
    return None

#for scrolling the container
async def scroll_visual(container) -> bool:
    state = await container.evaluate(
        """node => {
            let target = node;
            while (target) {
                const style = window.getComputedStyle(target);
                const canScroll = /(auto|scroll)/.test(style.overflowY || "");
                if (canScroll && target.scrollHeight > target.clientHeight + 20) {
                    break;
                }
                target = target.parentElement;
            }

            target = target || node;
            const before = target.scrollTop;
            const step = Math.max(target.clientHeight * 0.85, 300);
            target.scrollTop = Math.min(target.scrollTop + step, target.scrollHeight);
            return {
                before,
                after: target.scrollTop,
                maxTop: Math.max(target.scrollHeight - target.clientHeight, 0),
            };
        }"""
    )
    return state["after"] > state["before"] and state["after"] <= state["maxTop"]


async def extract_table(page) -> list[dict]:
    await wait_for_dashboard(page)
    container = await find_visual_container(page, timeout_ms=5000)
    if not container:
        raise RuntimeError("Dashboard visual was not found after waiting for it to load")

    rows = {}
    stalled = 0

    for _ in range(60):
        await dismiss_popups(page)
        for row in parse_visual_text(await container.inner_text()):
            rows[row_id(row)] = row

        moved = await scroll_visual(container)
        if moved:
            stalled = 0
            await page.wait_for_timeout(1200)
            continue

        stalled += 1
        if stalled >= 2:
            break
        await page.wait_for_timeout(800)

    return sorted(rows.values(), key=lambda row: row_id(row))


async def scrape_dashboard() -> list[dict]:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=False)
        page = await browser.new_page()

        try:
            await login(page)
            data = await extract_table(page)
            if not data:
                
                raise RuntimeError(
                    f"No rows were captured."
                )
            with open(OUTPUT_FILE, "w", encoding="utf-8") as file:
                json.dump(data, file, indent=2)
            return data
        finally:
            await browser.close()


async def main() -> None:
    
    try:
        data = await scrape_dashboard()
    except Exception as error:
        print(f"Scrape failed: {error}")
        return

    print(f"Captured {len(data)} rows")
    print(f"Saved {OUTPUT_FILE}")


if __name__ == "__main__":
    asyncio.run(main())
