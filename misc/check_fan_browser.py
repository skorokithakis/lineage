#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["playwright"]
# ///
"""Browser regression check for ancestor fan pointer gestures.

Run with: uv run misc/check_fan_browser.py

Loads the real static/js/fan.js with a minimal fan fixture in Chromium and checks:
- release outside the viewport before the drag threshold leaves no gesture active;
- re-entry with no button pressed does not pan or capture;
- ordinary ancestor link clicks are delivered;
- dragging from a link captures only after threshold, pans and suppresses the click;
- ordinary clicks still work after a drag.
"""

import shutil
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
FAN_JS = (ROOT / "static" / "js" / "fan.js").read_text(encoding="utf-8")


def fixture() -> str:
    return f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<style>
body {{ margin: 0; }}
.fan-viewport {{
    position: relative;
    width: 800px;
    height: 400px;
    overflow: hidden;
}}
.fan-viewer.is-ready .fan-viewport {{
    overflow: hidden;
    touch-action: none;
    user-select: none;
}}
.fan-stage {{
    position: absolute;
    top: 0;
    left: 0;
    width: 760px;
    height: 760px;
    transform-origin: 0 0;
}}
.fan-svg {{ display: block; width: 760px; height: 760px; }}
</style>
</head>
<body>
<div class="fan-viewer" data-fan-viewer>
    <div class="fan-viewport" tabindex="0">
        <div class="fan-stage">
            <svg class="fan-svg" viewBox="0 0 760 760">
                <a href="#ancestor-one" class="fan-link">
                    <rect x="100" y="50" width="560" height="660" fill="#147d78"></rect>
                </a>
            </svg>
        </div>
    </div>
</div>
<script>{FAN_JS}</script>
</body>
</html>"""


def transform(page: Page) -> str:
    return page.locator(".fan-stage").evaluate("el => el.style.transform")


def captured(page: Page) -> bool:
    return page.locator(".fan-viewport").evaluate(
        "el => el.hasPointerCapture(window.__pointerId)"
    )


def dragging(page: Page) -> bool:
    return page.locator(".fan-viewer").evaluate(
        "el => el.classList.contains('is-dragging')"
    )


def clicks(page: Page) -> list[str | None]:
    return page.evaluate("window.__clicks.slice()")


def link_center(page: Page) -> tuple[float, float]:
    box = page.locator(".fan-link").bounding_box()
    assert box is not None
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def click_at(page: Page, x: float, y: float) -> None:
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.up()
    page.wait_for_timeout(50)


def main() -> None:
    browser = next(
        (
            executable
            for name in (
                "google-chrome",
                "google-chrome-stable",
                "chromium",
                "chromium-browser",
            )
            if (executable := shutil.which(name)) is not None
        ),
        None,
    )
    if browser is None:
        raise SystemExit("Chrome or Chromium is required for this check.")

    with sync_playwright() as playwright:
        launched = playwright.chromium.launch(executable_path=browser, headless=True)
        try:
            page = launched.new_page(viewport={"width": 1280, "height": 900})
            page.set_content(fixture())
            page.wait_for_selector(".fan-viewer.is-ready")
            page.evaluate(
                """() => {
                    window.__clicks = [];
                    window.__pointerId = null;
                    document.addEventListener("click", function (event) {
                        const link = event.target.closest
                            ? event.target.closest("a")
                            : null;
                        window.__clicks.push(
                            link ? link.getAttribute("href") : null
                        );
                        event.preventDefault();
                    });
                    window.addEventListener("pointerdown", function (event) {
                        window.__pointerId = event.pointerId;
                    }, true);
                }"""
            )

            viewport = page.locator(".fan-viewport").bounding_box()
            assert viewport is not None

            before_edge = transform(page)
            edge_x = viewport["x"] + viewport["width"] - 8
            edge_y = viewport["y"] + 20
            page.mouse.move(edge_x, edge_y)
            page.mouse.down()
            page.mouse.move(edge_x - 2, edge_y + 2)
            assert not captured(page), "captured pointer before drag threshold"
            page.mouse.move(viewport["x"] + viewport["width"] + 30, edge_y + 20)
            page.mouse.up()
            page.mouse.move(
                viewport["x"] + viewport["width"] / 2,
                viewport["y"] + viewport["height"] / 2,
            )
            page.wait_for_timeout(50)
            assert transform(page) == before_edge, "edge release panned the fan"
            assert not captured(page), "pointer remained captured"
            assert not dragging(page), "drag state remained active"

            page.evaluate("window.__clicks = []")
            center_x, center_y = link_center(page)
            before_click = transform(page)
            click_at(page, center_x, center_y)
            click_list = clicks(page)
            assert transform(page) == before_click, "ordinary click panned the fan"
            assert any(
                isinstance(href, str) and href == "#ancestor-one" for href in click_list
            ), "ordinary ancestor link click was not delivered"

            center_x, center_y = link_center(page)
            before_drag = transform(page)
            page.mouse.move(center_x, center_y)
            page.mouse.down()
            assert not captured(page), "captured pointer on press"
            page.mouse.move(center_x - 35, center_y - 25, steps=4)
            assert captured(page), "pointer was not captured after drag threshold"
            assert transform(page) != before_drag, "drag from link did not pan"
            page.mouse.up()
            page.wait_for_timeout(50)
            assert clicks(page) == click_list, "drag from link produced a click"

            center_x, center_y = link_center(page)
            click_at(page, center_x, center_y)
            assert clicks(page) == click_list + ["#ancestor-one"], (
                "ordinary click after drag was not delivered"
            )

            print("Fan browser regression checks passed.")
        finally:
            launched.close()


if __name__ == "__main__":
    main()
