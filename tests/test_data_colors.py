"""Data marks use the data color roles, never the brand accent.

The brand orange/red marks interaction and identity. Percentile meters, trend
lines, chart bars and better/worse changes each have a `--data-*` role so a
top percentile or a decline never reads as the brand (or as an error).
"""

from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).parents[1] / "app/static"
TOKENS = (STATIC / "tokens.css").read_text()
BRAND_PRIMITIVES = {
    "--orange-500",
    "--orange-400",
    "--orange-soft-500",
    "--red-orange-500",
    "--red-orange-400",
}
DATA_ROLES = (
    "--data-magnitude",
    "--data-series-1",
    "--data-series-2",
    "--data-positive",
    "--data-negative",
)


def _token_map() -> dict[str, str]:
    body = re.sub(r"/\*.*?\*/", "", TOKENS, flags=re.S)
    return dict(re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", body))


def _resolve(name: str, tokens: dict[str, str]) -> tuple[str, list[str]]:
    chain = [name]
    value = tokens[name].strip()
    while (match := re.fullmatch(r"var\((--[\w-]+)\)", value)) is not None:
        chain.append(match.group(1))
        value = tokens[match.group(1)].strip()
    return value, chain


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))


def test_data_roles_resolve_to_hues_outside_the_brand() -> None:
    tokens = _token_map()
    brand = {_resolve(name, tokens)[0].lower() for name in BRAND_PRIMITIVES}
    for role in DATA_ROLES:
        value, chain = _resolve(role, tokens)
        assert re.fullmatch(r"#[0-9a-fA-F]{6}", value), (role, value)
        assert not BRAND_PRIMITIVES & set(chain), (role, chain)
        assert value.lower() not in brand, (role, value)


def test_negative_change_stays_far_from_brand_reds() -> None:
    # Coarse RGB guard for the validator result recorded in tokens.css: the
    # negative hue must keep a strong blue channel so it never drifts back
    # toward the orange-red brand.
    tokens = _token_map()
    red, green, blue = _hex_to_rgb(_resolve("--data-negative", tokens)[0])
    assert blue >= 0.8 * red and blue > green


def _rule(css: str, selector: str) -> str:
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    assert match, selector
    return match.group(1)


def test_data_marks_use_data_roles() -> None:
    ask = (STATIC / "ask.css").read_text()
    base = (STATIC / "base.css").read_text()
    expectations = {
        (
            ask,
            ".percentile-cell meter::-webkit-meter-optimum-value",
        ): "--data-magnitude",
        (ask, ".percentile-cell meter::-moz-meter-bar"): "--data-magnitude",
        (ask, ".change-up"): "--data-positive",
        (ask, ".change-down"): "--data-negative",
        (ask, ".agent-line"): "--data-series-1",
        (ask, ".agent-dot"): "--data-series-1",
        (ask, ".agent-bar"): "--data-series-1",
        (ask, ".comparison-game-dot.both"): "--data-series-1",
        (ask, ".distribution-chart .drawer-marker"): "--data-series-1",
        (ask, ".distribution-chart .drawer-game-point"): "--data-series-1",
        (base, ".trend-line"): "--data-series-1",
        (base, ".trend-dot"): "--data-series-1",
        (base, ".percentile-fill"): "--data-magnitude",
        (base, ".good"): "--data-positive",
        (base, ".bad"): "--data-negative",
    }
    for (css, selector), role in expectations.items():
        body = _rule(css, selector)
        assert f"var({role})" in body, (selector, body)
        assert "--accent" not in body, (selector, body)


def test_metric_drawer_marks_carry_no_inline_brand_color() -> None:
    drawer = (STATIC / "metric_drawer.js").read_text()
    assert "#ff6253" not in drawer
    assert 'class="drawer-game-point"' in drawer
    assert "drawer-marker" in drawer
