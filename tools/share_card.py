"""Remake site/share.png, the link-preview image, from site/design/share-card.html.

    py tools/share_card.py

Serves site/ and uses the headless Edge or Chrome, as the render tests do.
"""
import base64
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.render import browser, site_server, wait_for  # noqa: E402
import common  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "site" / "share.png"


def main():
    with site_server(common.ROOT / "data") as base, browser() as dt:
        dt.call("Emulation.setDeviceMetricsOverride", width=1200, height=630, deviceScaleFactor=1, mobile=False)
        dt.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": "light"}])
        dt.call("Page.navigate", url=f"{base}/design/share-card.html")
        if not wait_for(dt, "document.readyState === 'complete' && document.fonts.status === 'loaded'"):
            sys.exit("The card page didn't load.")
        shot = dt.call("Page.captureScreenshot", format="png",
                       clip={"x": 0, "y": 0, "width": 1200, "height": 630, "scale": 1})
    OUT.write_bytes(base64.b64decode(shot["data"]))
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
