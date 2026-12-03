"""Recorded sessions: what a recording of an agent's work with a screen may hold.

An agent that did something through a browser or a screen, and did it well, can
record the steps as a procedure. A recording has two levels. The first is the
procedure itself: numbered steps any agent can read and follow. The second is a
replay script, kept in the same note, for a flow that is stable and repeated: the
same steps as data, in an order and with names a program can follow without
reading prose.

A recording never carries a credential. A value an agent typed that is not
public is not stored: the step names a variable (``{{password}}``) and whoever
replays the flow fills it in from where the secret is kept. This module holds the
rules for that, and the two renderings. It touches no file and knows no service.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from .validation import Issue

#: What a step may do. Each one is a thing a person does with a screen.
ACTIONS = ("open", "click", "type", "select", "press", "scroll", "wait", "assert")

#: Most steps one recording may hold. A longer flow is two procedures.
MAX_STEPS = 30

#: Name of a variable: lowercase, so that it cannot be taken for a value.
VARIABLE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")

#: Fields that, by their name, hold something private. A step that types into one
#: of them must use a variable, whatever the agent says about the value.
_SENSITIVE_TARGET = re.compile(
    r"(?i)pass[w]?o?r?d|senha|secret|token|cvv|cvc|otp|2fa|mfa|c[oó]digo|pin\b"
    r"|card|cart[aã]o|cpf|cnpj|ssn|api[ _-]?key|chave"
)

#: The fence that marks the replay script inside the note.
FENCE = "replay"

_FENCED = re.compile(rf"^```{FENCE}\n(.*?)\n```", re.DOTALL | re.MULTILINE)

#: The step fields that exist. Anything else is refused, so that a typo is reported.
_FIELDS = ("action", "target", "value", "variable", "expect")


@dataclass(frozen=True)
class Step:
    """One step of a recorded flow."""

    action: str
    target: str = ""
    value: str = ""
    variable: str = ""
    expect: str = ""

    def to_dict(self) -> dict[str, str]:
        """Return the step as the data of the replay script, without its empty fields."""
        return {key: getattr(self, key) for key in _FIELDS if getattr(self, key)}


def _issue(index: int, message: str) -> Issue:
    return Issue("recording", f"step {index}: {message}")


def parse_steps(raw: Sequence[Mapping[str, Any]]) -> tuple[list[Step], list[Issue]]:
    """Read the steps an agent sent and report everything wrong with them at once."""
    issues: list[Issue] = []
    steps: list[Step] = []
    if not raw:
        return [], [Issue("recording", "a recording needs at least one step")]
    if len(raw) > MAX_STEPS:
        issues.append(
            Issue(
                "recording",
                f"a recording holds at most {MAX_STEPS} steps; split a longer flow in two",
            )
        )
    for index, item in enumerate(raw[:MAX_STEPS], start=1):
        unknown = sorted(set(item) - set(_FIELDS))
        if unknown:
            issues.append(
                _issue(index, f"unknown fields {unknown}; the fields are {list(_FIELDS)}")
            )
            continue
        step = Step(**{key: str(item.get(key) or "").strip() for key in _FIELDS})
        steps.append(step)
        issues += _check_step(index, step)
    return steps, issues


def _check_step(index: int, step: Step) -> list[Issue]:
    issues: list[Issue] = []
    if step.action not in ACTIONS:
        return [_issue(index, f"unknown action {step.action!r}; the actions are {list(ACTIONS)}")]
    if step.variable and not VARIABLE.match(step.variable):
        issues.append(_issue(index, "a variable name is lowercase letters, digits and underscores"))
    if step.action == "open":
        issues += _check_url(index, step)
    elif step.action in ("click", "type", "select", "assert") and not step.target:
        issues.append(_issue(index, f"{step.action} needs a target: what is on the screen"))
    if step.action in ("type", "select"):
        if step.variable and step.value:
            issues.append(
                _issue(
                    index, "give a variable or a value, not both: a variable stands for the value"
                )
            )
        if not step.variable and not step.value:
            issues.append(_issue(index, f"{step.action} needs a value or a variable"))
        if not step.variable and _SENSITIVE_TARGET.search(step.target):
            issues.append(
                _issue(
                    index,
                    f"the field {step.target!r} looks private. Name a variable for what is typed"
                    " into it and keep the value where secrets are kept.",
                )
            )
    elif step.action == "press" and not step.value:
        issues.append(_issue(index, "press needs the key as its value"))
    elif step.variable and step.action != "press":
        issues.append(_issue(index, f"{step.action} takes no variable"))
    return issues


def _check_url(index: int, step: Step) -> list[Issue]:
    if not step.target:
        return [_issue(index, "open needs a URL as its target")]
    parts = urlsplit(step.target)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return [_issue(index, "open takes a complete http or https address")]
    if parts.username or parts.password:
        return [_issue(index, "an address with a user or a password in it is never recorded")]
    return []


def variables_of(steps: Sequence[Step]) -> list[str]:
    """Return the variables the steps use, in the order they first appear."""
    seen: list[str] = []
    for step in steps:
        if step.variable and step.variable not in seen:
            seen.append(step.variable)
    return seen


def describe(step: Step) -> str:
    """Return one step as a sentence a person can follow."""
    what = f"{{{{{step.variable}}}}}" if step.variable else f"`{step.value}`"
    sentence = {
        "open": f"Open `{step.target}`.",
        "click": f"Click {step.target}.",
        "type": f"Type {what} into {step.target}.",
        "select": f"Choose {what} in {step.target}.",
        "press": f"Press {what if step.variable else '`' + step.value + '`'}.",
        "scroll": f"Scroll {step.target or 'down'}.",
        "wait": f"Wait for {step.target}." if step.target else "Wait for the page to settle.",
        "assert": f"Check that {step.target} is shown.",
    }[step.action]
    return sentence + (f" Expect: {step.expect}." if step.expect else "")


def render_body(
    title: str, purpose: str, steps: Sequence[Step], *, stable: bool, recorded_by: str
) -> str:
    """Return the text of the procedure note: the readable steps and, when stable, the script."""
    lines = [f"# {title}", ""]
    if purpose.strip():
        lines += [purpose.strip(), ""]
    lines += [
        f"Recorded from a session of {recorded_by}. "
        + (
            "Stable: it has a replay script below."
            if stable
            else "Not marked stable: follow it by hand."
        ),
        "",
    ]
    lines += [f"{number}. {describe(step)}" for number, step in enumerate(steps, start=1)]
    names = variables_of(steps)
    if names:
        lines += [
            "",
            "**Variables:** "
            + ", ".join(f"`{name}`" for name in names)
            + ". Fill each one from where the value is kept; none is in this note.",
        ]
    if stable:
        lines += ["", "## Replay script", "", f"```{FENCE}"]
        lines += [
            json.dumps(step.to_dict(), ensure_ascii=False, separators=(",", ":")) for step in steps
        ]
        lines += ["```"]
    return "\n".join(lines) + "\n"


def extract_script(body: str) -> list[dict[str, str]] | None:
    """Return the steps of the replay script in a procedure, or ``None`` when it has none.

    Raises ``ValueError`` when the script is there but is not valid, which means someone
    edited it by hand and broke it.
    """
    match = _FENCED.search(body)
    if match is None:
        return None
    steps: list[dict[str, str]] = []
    for number, line in enumerate(match.group(1).splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"line {number} of the replay script is not valid JSON") from exc
        if not isinstance(item, dict):
            raise ValueError(f"line {number} of the replay script is not a step")
        steps.append({str(key): str(value) for key, value in item.items()})
    _, issues = parse_steps(steps)
    if issues:
        raise ValueError("; ".join(issue.message for issue in issues))
    return steps
