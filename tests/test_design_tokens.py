"""Guard the public app's design tokens against drift.

`app/static/tokens.css` is the one place raw colors, radii and shadows are named.
Page stylesheets reference tokens; the remaining raw color literals are counted
and may only go down. `jobs.css` styles the standalone Jobs monitor, which does
not load the shared tokens, so it is out of scope here.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "static"
TEMPLATES = ROOT / "app" / "templates"
TOKENS = STATIC / "tokens.css"
EXCLUDED = {"tokens.css", "jobs.css"}

# Raw color literals still outside tokens.css. Lower these as pages move onto
# tokens; never raise them. A new color belongs in tokens.css.
RAW_COLOR_BUDGET = {
    "ask.css": 13,
    "base.css": 2,
    "compare.css": 0,
    "performance.css": 5,
    "players.css": 0,
    "research.css": 0,
    "similarity_map.css": 1,
    "what_changed.css": 0,
}

COLOR_LITERAL = re.compile(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(\s*\d")
VAR_FALLBACK = re.compile(r"var\(--[\w-]+,\s*[^()]*?\)")
VAR_REFERENCE = re.compile(r"var\(\s*(--[\w-]+)\s*([,)])")
DECLARATION = re.compile(r"(?<![\w-])(--[\w-]+)\s*:")
RUNTIME_PROPERTY = re.compile(r"""["'](--[\w-]+)["']|(?<![\w-])(--[\w-]+)\s*:""")


def _page_stylesheets() -> dict[str, str]:
    return {
        path.name: path.read_text()
        for path in sorted(STATIC.glob("*.css"))
        if path.name not in EXCLUDED
    }


def _strip_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _token_names() -> set[str]:
    return set(DECLARATION.findall(_strip_comments(TOKENS.read_text())))


def test_tokens_file_only_defines_root_custom_properties() -> None:
    css = _strip_comments(TOKENS.read_text()).strip()
    assert css.startswith(":root {") and css.endswith("}")
    body = css[len(":root {") : -1]
    assert "{" not in body and "}" not in body
    for declaration in filter(None, (part.strip() for part in body.split(";"))):
        name = declaration.split(":", 1)[0].strip()
        assert name == "color-scheme" or name.startswith("--"), declaration


def test_tokens_load_before_every_page_stylesheet() -> None:
    base = (TEMPLATES / "base.html").read_text()
    tokens_at = base.index("/static/tokens.css?v={{ static_version }}")
    assert tokens_at < base.index("/static/base.css?v={{ static_version }}")
    assert ":root" not in _strip_comments((STATIC / "base.css").read_text())


def test_primitives_are_never_redefined_outside_tokens() -> None:
    primitives = {
        name
        for name in _token_names()
        if re.match(
            r"--(gray|cream|white|black|orange|red|green|gold|blue|amber|orchid)\b",
            name,
        )
    }
    assert primitives
    for name, css in _page_stylesheets().items():
        redefined = primitives & set(DECLARATION.findall(_strip_comments(css)))
        assert not redefined, (name, sorted(redefined))


def test_every_var_without_fallback_is_defined() -> None:
    defined = _token_names()
    for css in _page_stylesheets().values():
        defined |= set(DECLARATION.findall(_strip_comments(css)))
    # Some properties are set at runtime by scripts or inline template styles.
    for path in [*STATIC.glob("*.js"), *TEMPLATES.glob("*.html")]:
        for quoted, declared in RUNTIME_PROPERTY.findall(path.read_text()):
            defined.add(quoted or declared)
    for name, css in _page_stylesheets().items():
        for prop, terminator in VAR_REFERENCE.findall(_strip_comments(css)):
            if terminator == ")":
                assert prop in defined, (name, prop)


def test_raw_color_literals_stay_within_budget() -> None:
    sheets = _page_stylesheets()
    assert set(sheets) == set(RAW_COLOR_BUDGET), "add new stylesheets to the budget"
    for name, css in sheets.items():
        # A var() fallback never applies while its token is defined.
        literals = COLOR_LITERAL.findall(VAR_FALLBACK.sub("", _strip_comments(css)))
        assert len(literals) <= RAW_COLOR_BUDGET[name], (
            f"{name} has {len(literals)} raw colors; budget is "
            f"{RAW_COLOR_BUDGET[name]}. Name new colors in tokens.css."
        )
