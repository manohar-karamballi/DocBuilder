"""Shared Playwright helpers for ATS application forms."""

from __future__ import annotations

import mimetypes
import re
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Set, TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.sync_api import Locator, Page

    from docbuilder.apply.fill_report import FillReport
    from docbuilder.apply.profile import CandidateProfile


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


def _patterns_match(text: str, patterns: Sequence[str]) -> bool:
    t = _norm(text)
    return any(_norm(p) in t for p in patterns if p.strip())


def _yes_no(value: str) -> Optional[bool]:
    v = _norm(value)
    if v in {"yes", "y", "true", "1", "agree", "willing"}:
        return True
    if v in {"no", "n", "false", "0", "not willing", "decline"}:
        return False
    return None


def fill_input_near_label(
    page: "Page",
    label_patterns: Sequence[str],
    value: str,
    *,
    filled: List[str],
    field_key: str = "",
    timeout_ms: int = 4000,
) -> bool:
    """Fill the first visible input/textarea/contenteditable whose label or placeholder matches."""

    if not value.strip():
        return False
    patterns = [_norm(p) for p in label_patterns if p.strip()]
    if not patterns:
        return False

    for label in page.locator("label").all():
        try:
            if not label.is_visible():
                continue
        except Exception:  # noqa: BLE001
            continue
        text = _norm(label.inner_text(timeout=500))
        if not any(p in text for p in patterns):
            continue
        for_attr = label.get_attribute("for")
        if for_attr:
            target = page.locator(f"#{for_attr}")
            if _try_fill_locator(target, value, timeout_ms=timeout_ms):
                filled.append(field_key or label_patterns[0])
                return True
        nested = label.locator("input, textarea, select, [contenteditable='true']")
        if nested.count() and _try_fill_locator(nested.first, value, timeout_ms=timeout_ms):
            filled.append(field_key or label_patterns[0])
            return True

    for pat in patterns:
        by_ph = page.get_by_placeholder(re.compile(re.escape(pat), re.I))
        if by_ph.count() and _try_fill_locator(by_ph.first, value, timeout_ms=timeout_ms):
            filled.append(field_key or label_patterns[0])
            return True
        by_label = page.get_by_label(re.compile(pat, re.I))
        if by_label.count() and _try_fill_locator(by_label.first, value, timeout_ms=timeout_ms):
            filled.append(field_key or label_patterns[0])
            return True
        by_role = page.get_by_role("textbox", name=re.compile(pat, re.I))
        if by_role.count() and _try_fill_locator(by_role.first, value, timeout_ms=timeout_ms):
            filled.append(field_key or label_patterns[0])
            return True
        by_combobox = page.get_by_role("combobox", name=re.compile(pat, re.I))
        if by_combobox.count() and _try_fill_combobox(by_combobox.first, value, timeout_ms=timeout_ms):
            filled.append(field_key or label_patterns[0])
            return True

    return False


def _try_fill_combobox(loc: "Locator", value: str, *, timeout_ms: int) -> bool:
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    try:
        if not loc.is_visible(timeout=timeout_ms):
            return False
        loc.click(timeout=timeout_ms)
        loc.fill(value, timeout=timeout_ms)
        loc.press("Enter")
        return True
    except PlaywrightTimeout:
        return False
    except Exception:  # noqa: BLE001
        return False


def _try_fill_locator(loc: "Locator", value: str, *, timeout_ms: int) -> bool:
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    try:
        if not loc.is_visible(timeout=timeout_ms):
            return False
    except PlaywrightTimeout:
        return False
    tag = (loc.evaluate("el => el.tagName") or "").upper()
    if tag == "SELECT":
        return _try_fill_select(loc, value, timeout_ms=timeout_ms)
    input_type = (loc.get_attribute("type") or "").lower()
    if input_type == "radio":
        return _try_click_radio_value(loc, value)
    if input_type == "checkbox":
        yn = _yes_no(value)
        if yn is None:
            return False
        if yn and not loc.is_checked():
            loc.check(timeout=timeout_ms)
            return True
        if not yn and loc.is_checked():
            loc.uncheck(timeout=timeout_ms)
            return True
        return yn == loc.is_checked()
    if loc.get_attribute("contenteditable") == "true":
        try:
            loc.fill(value, timeout=timeout_ms)
            return True
        except Exception:  # noqa: BLE001
            pass
    try:
        loc.fill(value, timeout=timeout_ms)
        return True
    except Exception:  # noqa: BLE001
        return False


def _try_fill_select(loc: "Locator", value: str, *, timeout_ms: int) -> bool:
    for attempt in (
        lambda: loc.select_option(label=value),
        lambda: loc.select_option(value=value),
        lambda: loc.select_option(label=re.compile(re.escape(value), re.I)),
        lambda: loc.select_option(value=re.compile(re.escape(value), re.I)),
    ):
        try:
            attempt()
            return True
        except Exception:  # noqa: BLE001
            continue
    # Partial label match across options
    try:
        options = loc.locator("option").all()
        target = _norm(value)
        for opt in options:
            label = _norm(opt.inner_text(timeout=500))
            if target in label or label in target:
                val = opt.get_attribute("value") or label
                loc.select_option(value=val)
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


def _try_click_radio_value(loc: "Locator", value: str) -> bool:
    try:
        label = loc.evaluate(
            """el => {
            const id = el.id;
            if (id) {
                const lab = document.querySelector(`label[for="${id}"]`);
                if (lab) return lab.innerText;
            }
            return el.value || '';
        }"""
        )
        if _norm(value) in _norm(str(label)) or _norm(str(label)) in _norm(value):
            loc.check()
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def fill_choice_near_label(
    page: "Page",
    label_patterns: Sequence[str],
    value: str,
    *,
    filled: List[str],
    field_key: str = "",
) -> bool:
    """Fill select, radio group, or yes/no checkbox matched by nearby label text."""

    if not value.strip():
        return False

    yn = _yes_no(value)

    for sel in page.locator("select").all():
        try:
            if not sel.is_visible():
                continue
        except Exception:  # noqa: BLE001
            continue
        meta = _control_label_text(page, sel)
        if not _patterns_match(meta, label_patterns):
            continue
        if _try_fill_select(sel, value, timeout_ms=3000):
            filled.append(field_key or label_patterns[0])
            return True

    for fieldset in page.locator("fieldset").all():
        try:
            if not fieldset.is_visible():
                continue
        except Exception:  # noqa: BLE001
            continue
        legend = ""
        leg = fieldset.locator("legend")
        if leg.count():
            try:
                legend = leg.first.inner_text(timeout=500)
            except Exception:  # noqa: BLE001
                legend = ""
        if not _patterns_match(legend, label_patterns):
            continue
        if _fill_fieldset_choice(fieldset, value, yn=yn):
            filled.append(field_key or label_patterns[0])
            return True

    for pat in label_patterns:
        try:
            group = page.get_by_role("radiogroup", name=re.compile(re.escape(pat), re.I))
            if group.count():
                radio = group.first.get_by_role("radio", name=re.compile(re.escape(value), re.I))
                if radio.count():
                    radio.first.check()
                    filled.append(field_key or pat)
                    return True
        except Exception:  # noqa: BLE001
            continue

    return False


def _fill_fieldset_choice(fieldset: "Locator", value: str, *, yn: Optional[bool]) -> bool:
    radios = fieldset.locator('input[type="radio"]')
    if radios.count():
        for radio in radios.all():
            if _try_click_radio_value(radio, value):
                return True
        if yn is not None:
            want = "yes" if yn else "no"
            for radio in radios.all():
                if _try_click_radio_value(radio, want):
                    return True
    checks = fieldset.locator('input[type="checkbox"]')
    if checks.count() and yn is not None:
        box = checks.first
        if yn:
            box.check()
        else:
            box.uncheck()
        return True
    return False


def _control_label_text(page: "Page", loc: "Locator") -> str:
    parts: List[str] = []
    for attr in ("id", "name", "aria-label", "data-automation-id", "placeholder"):
        val = loc.get_attribute(attr)
        if val:
            parts.append(val)
    cid = loc.get_attribute("id")
    if cid:
        lab = page.locator(f'label[for="{cid}"]')
        if lab.count():
            try:
                parts.append(lab.first.inner_text(timeout=500))
            except Exception:  # noqa: BLE001
                pass
    return " ".join(parts)


def fill_by_automation_id(page: "Page", automation_id: str, value: str, *, filled: List[str]) -> bool:
    loc = page.locator(f'[data-automation-id="{automation_id}"]')
    if loc.count() and _try_fill_locator(loc.first, value, timeout_ms=5000):
        filled.append(automation_id)
        return True
    return False


def fill_selects_for_profile(
    page: "Page",
    profile: "CandidateProfile",
    *,
    filled: List[str],
    report: "FillReport",
    seen_keys: Set[str],
    log: Callable[[str], None],
) -> None:
    """Second pass: match remaining visible selects (e.g. gender) by id/name metadata."""

    gender = profile.gender.strip()
    if not gender:
        return
    if "gender" in seen_keys:
        return
    for sel in page.locator("select").all():
        try:
            if not sel.is_visible():
                continue
        except Exception:  # noqa: BLE001
            continue
        meta = _control_label_text(page, sel)
        if "gender" not in _norm(meta):
            continue
        if _try_fill_select(sel, gender, timeout_ms=3000):
            filled.append("gender")
            report.add("gender", "filled", "Matched visible gender select", value_preview=gender)
            log("Filled gender select")
            return


def remove_existing_file_uploads(page: "Page", *, log: Callable[[str], None]) -> None:
    """Click common remove/delete controls on already-attached resume or cover files."""

    remove_patterns = [
        re.compile(r"remove", re.I),
        re.compile(r"delete", re.I),
        re.compile(r"clear", re.I),
        re.compile(r"×"),
    ]
    for pat in remove_patterns:
        for btn in page.get_by_role("button", name=pat).all():
            try:
                if btn.is_visible():
                    btn.click(timeout=1500)
                    log("Removed an existing attachment")
            except Exception:  # noqa: BLE001
                continue
    for link in page.locator("a").all():
        try:
            if not link.is_visible():
                continue
            t = _norm(link.inner_text(timeout=300))
            if t in ("remove", "delete", "clear attachment"):
                link.click(timeout=1500)
                log("Removed attachment via link")
        except Exception:  # noqa: BLE001
            continue


def _upload_payload(path: Path, *, upload_as_name: Optional[str] = None) -> dict:
    data = path.read_bytes()
    name = upload_as_name or path.name
    if not name.lower().endswith(path.suffix.lower()):
        name = f"{name}{path.suffix}"
    mime, _ = mimetypes.guess_type(name)
    return {
        "name": name,
        "mimeType": mime or "application/octet-stream",
        "buffer": data,
    }


def upload_file_inputs(
    page: "Page",
    file_path: Path,
    *,
    keywords: Sequence[str],
    filled: List[str],
    log: Callable[[str], None],
    upload_as_name: Optional[str] = None,
) -> int:
    """
    Set ``file_path`` on file inputs whose id/name/label/aria-label suggests a document type.

    Returns count of inputs successfully set.
    """

    if not file_path.is_file():
        return 0
    kws = [_norm(k) for k in keywords]
    payload = _upload_payload(file_path, upload_as_name=upload_as_name)
    display_name = payload["name"]
    count = 0
    file_inputs = page.locator('input[type="file"]').all()
    for inp in file_inputs:
        try:
            if not inp.is_visible():
                continue
        except Exception:  # noqa: BLE001
            continue
        meta = " ".join(
            filter(
                None,
                [
                    inp.get_attribute("id") or "",
                    inp.get_attribute("name") or "",
                    inp.get_attribute("aria-label") or "",
                    inp.get_attribute("data-automation-id") or "",
                ],
            )
        )
        meta_n = _norm(meta)
        label_text = ""
        inp_id = inp.get_attribute("id")
        if inp_id:
            lab = page.locator(f'label[for="{inp_id}"]')
            if lab.count():
                try:
                    label_text = _norm(lab.first.inner_text(timeout=500))
                except Exception:  # noqa: BLE001
                    label_text = ""
        combined = f"{meta_n} {label_text}"
        if kws and not any(k in combined for k in kws):
            if len(file_inputs) > 2:
                continue
        try:
            inp.set_input_files(payload)
            count += 1
            filled.append(f"upload:{display_name}")
            log(f"Uploaded {display_name}")
        except Exception:  # noqa: BLE001
            continue
    return count


def fill_cover_letter_textarea(
    page: "Page",
    text: str,
    *,
    filled: List[str],
) -> bool:
    if not text.strip():
        return False
    patterns = ["cover letter", "covering letter", "motivation", "why do you want"]
    for area in page.locator("textarea").all():
        try:
            if not area.is_visible():
                continue
        except Exception:  # noqa: BLE001
            continue
        meta = _control_label_text(page, area)
        if any(p in _norm(meta) for p in patterns) or "cover" in (area.get_attribute("name") or "").lower():
            area.fill(text)
            filled.append("cover_letter_text")
            return True
    return fill_input_near_label(page, patterns, text, filled=filled, field_key="cover_letter_text")


def click_apply_entry(page: "Page", *, log: Callable[[str], None], timeout_ms: int = 15000) -> None:
    """Open the application form from a job posting page."""

    patterns = [
        re.compile(r"apply for this job", re.I),
        re.compile(r"apply now", re.I),
        re.compile(r"^apply$", re.I),
        re.compile(r"submit application", re.I),
    ]
    for pat in patterns:
        link = page.get_by_role("link", name=pat)
        if link.count():
            link.first.click(timeout=timeout_ms)
            log("Clicked apply link")
            page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
            return
        btn = page.get_by_role("button", name=pat)
        if btn.count():
            btn.first.click(timeout=timeout_ms)
            log("Clicked apply button")
            page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
            return

    gh = page.locator("a#apply_button, a[data-source='apply']")
    if gh.count():
        gh.first.click(timeout=timeout_ms)
        log("Clicked Greenhouse apply")
        page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)


def show_review_prompt(page: "Page", *, report_lines: Optional[Sequence[str]] = None) -> None:
    extra = ""
    if report_lines:
        preview = report_lines[:12]
        extra = "\\n\\nFill summary:\\n" + "\\n".join(f"• {line}" for line in preview)
        if len(report_lines) > 12:
            extra += f"\\n… and {len(report_lines) - 12} more (see Apply log in DocBuilder)."
    page.evaluate(
        f"""() => {{
        alert(
          'DocBuilder: Application fields and documents have been prefilled.{extra}\\n\\n'
          + 'Please review every page and question, then click Submit when you are ready.'
        );
    }}"""
    )
