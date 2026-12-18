"""Contrat YAML/Pydantic — patchtally/contract.py.

Sujets couverts (comportements actuels, impliqués dans contract.py) :
  * YAML malformé
  * champs inconnus et champs obligatoires manquants
  * types incorrects et coercitions implicites (int strict, littéral, Decimal)
  * valeurs nulles et listes vides
  * chemins absolus et traversées ../
  * clés YAML dupliquées
  * références Git invalides (base_sha, format seulement)
  * images Docker sans digest en mode strict
  * confusion entre mode quotidien et mode strict

Comportements cibles V0.2 / futurs (non assertés ici, hors périmètre de
contract.py) : existence réelle du SHA dans Git, pull de l'image Docker,
isolation sandbox, politique protégée.
"""

import decimal

import pytest
import yaml
from pydantic import ValidationError

from patchtally.contract import Budget, Check, Policy, RepoPolicy, Scope, Task, parse

DAILY = dict(
    version=1,
    base_ref="HEAD",
    scope=dict(forbidden=[".env*", ".github/workflows/**"]),
    checks=[
        dict(
            id="tests",
            type="pytest",
            argv=["python", "-m", "pytest", "tests"],
            baseline="candidate_only",
            timeout_s=180,
        )
    ],
)

STRICT = dict(
    version=1,
    id="parse-leap-day",
    objective="Accepter la date ISO 2024-02-29.",
    base_sha="1" * 40,
    image="patchtally-python@sha256:" + "a" * 64,
    scope=dict(
        allowed=["src/**", "tests/**"],
        forbidden=[".github/**"],
        required_changed=["src/dates.py"],
    ),
    checks=[
        dict(
            id="leap_day",
            type="pytest",
            argv=["python", "-m", "pytest", "/acceptance/test_dates.py"],
            expected_cases=["test_dates.py::test_day"],
            baseline="fail_to_pass",
            timeout_s=60,
        )
    ],
    budget=dict(max_attempts=3, max_api_usd="2.00"),
)


def _dump(obj):
    return yaml.safe_dump(obj)


# ---------------------------------------------------------------------------
# YAML malformé
# ---------------------------------------------------------------------------

MALFORMED = [
    "version: 1\n  base_ref: HEAD\n   \tmauvaise indentation",
    "{mapping non ferme",
    "version: 1\nbase_ref: HEAD\nscope:\n  forbidden: [\nchecks: []",
    "version: 1\nbase_ref: HEAD\n\"guillemet non ferme",
    "\tcaractere tabulaire en debut",
]


@pytest.mark.parametrize("raw", MALFORMED, ids=[f"malformed-{i}" for i in range(len(MALFORMED))])
def test_malformed_yaml(raw):
    with pytest.raises(yaml.YAMLError):
        parse(raw, benchmark=False)


# ---------------------------------------------------------------------------
# Champs inconnus et obligatoires manquants
# ---------------------------------------------------------------------------

UNKNOWN_OR_MISSING_DAILY = [
    (dict(DAILY, unknown=True), "champ inconnu quotidien"),
    (dict(DAILY, base_ref=None), "base_ref manquant (null) quotidien"),
    ({k: v for k, v in DAILY.items() if k != "base_ref"}, "base_ref absent quotidien"),
    ({k: v for k, v in DAILY.items() if k != "checks"}, "checks absent quotidien"),
    ({**DAILY, "checks": []}, "checks vide quotidien"),
]


@pytest.mark.parametrize("obj,label", UNKNOWN_OR_MISSING_DAILY, ids=[l for _, l in UNKNOWN_OR_MISSING_DAILY])
def test_unknown_or_missing_daily(obj, label):
    with pytest.raises(ValueError):
        parse(_dump(obj), benchmark=False)


UNKNOWN_OR_MISSING_STRICT = [
    (dict(STRICT, unknown=True), "champ inconnu strict"),
    ({k: v for k, v in STRICT.items() if k != "budget"}, "budget absent strict"),
    ({k: v for k, v in STRICT.items() if k != "image"}, "image absent strict"),
    ({k: v for k, v in STRICT.items() if k != "base_sha"}, "base_sha absent strict"),
    ({k: v for k, v in STRICT.items() if k != "id"}, "id absent strict"),
    ({k: v for k, v in STRICT.items() if k != "checks"}, "checks absent strict"),
    ({**STRICT, "checks": []}, "checks vide strict"),
]


@pytest.mark.parametrize("obj,label", UNKNOWN_OR_MISSING_STRICT, ids=[l for _, l in UNKNOWN_OR_MISSING_STRICT])
def test_unknown_or_missing_strict(obj, label):
    with pytest.raises(ValueError):
        parse(_dump(obj), benchmark=True)


# ---------------------------------------------------------------------------
# Types incorrects et coercitions implicites
# ---------------------------------------------------------------------------

TYPE_CASES = [
    (dict(DAILY, checks=[{**DAILY["checks"][0], "timeout_s": "180"}]), "timeout_s en chaîne rejete (int strict)", False),
    (dict(DAILY, checks=[{**DAILY["checks"][0], "timeout_s": 180.0}]), "timeout_s flottant rejete (int strict)", False),
    (dict(DAILY, checks=[{**DAILY["checks"][0], "timeout_s": 0}]), "timeout_s nul rejete (gt=0)", False),
    (
        dict(DAILY, budget=dict(max_attempts="2", max_api_usd="1.00")),
        "max_attempts en chaîne rejete (int strict)",
        True,
    ),
    (dict(DAILY, version="1"), "version \"1\" rejete (littéral, pas de coercition)", False),
    (dict(DAILY, version=2), "version 2 rejete (littéral)", False),
    (dict(DAILY, checks=[{**DAILY["checks"][0], "type": "shell"}]), "type invalide rejete", False),
    (dict(DAILY, checks=[{**DAILY["checks"][0], "baseline": "weird"}]), "baseline invalide rejete", False),
    (dict(DAILY, scope=dict(forbidden=["a\\\\b"])), "chemin avec antislash rejete", False),
    (
        dict(STRICT, budget={**STRICT["budget"], "max_api_usd": "abc"}),
        "max_api_usd non numérique rejete",
        True,
    ),
    (
        dict(STRICT, budget={**STRICT["budget"], "max_api_usd": float("nan")}),
        "max_api_usd NaN rejete",
        True,
    ),
    (
        dict(STRICT, budget={**STRICT["budget"], "max_api_usd": "-1"}),
        "max_api_usd négatif rejete",
        True,
    ),
    (
        dict(STRICT, budget={**STRICT["budget"], "max_api_usd": "2.00"}),
        "max_api_usd chaîne décimale acceptée (coercition implicite)",
        True,
    ),
]


@pytest.mark.parametrize("obj,label,bench", TYPE_CASES, ids=[l for _, l, _ in TYPE_CASES])
def test_wrong_types_and_coercions(obj, label, bench):
    try:
        parse(_dump(obj), benchmark=bench)
        accepted = True
    except ValueError:
        accepted = False
    if "acceptée" in label:
        assert accepted, label
    else:
        assert not accepted, label


# ---------------------------------------------------------------------------
# Valeurs nulles et listes vides
# ---------------------------------------------------------------------------

NULL_OR_EMPTY = [
    (dict(STRICT, id=None), "id nul strict", True),
    (dict(STRICT, objective=None), "objective nul strict", True),
    (dict(DAILY, base_ref=None), "base_ref nul quotidien", False),
    (dict(STRICT, checks=[{**STRICT["checks"][0], "timeout_s": None}]), "timeout_s nul strict", True),
    (dict(STRICT, budget={**STRICT["budget"], "max_attempts": None}), "max_attempts nul strict", True),
    (dict(STRICT, checks=[]), "checks vide strict", True),
    (dict(DAILY, checks=[]), "checks vide quotidien", False),
    (dict(STRICT, scope=dict(allowed=[], forbidden=[], required_changed=[])), "allowed vide strict", True),
    (dict(STRICT, checks=[{**STRICT["checks"][0], "argv": []}]), "argv vide strict", True),
    ({k: v for k, v in STRICT.items() if k != "budget"}, "budget absent strict", True),
]


@pytest.mark.parametrize("obj,label,bench", NULL_OR_EMPTY, ids=[l for _, l, _ in NULL_OR_EMPTY])
def test_nulls_and_empty_lists(obj, label, bench):
    with pytest.raises(ValueError):
        parse(_dump(obj), benchmark=bench)


# ---------------------------------------------------------------------------
# Chemins absolus et traversées ../
# ---------------------------------------------------------------------------

BAD_PATHS = ["../outside", "/absolute", "a/./b", "a//b", ".", "..", "a\\\\b", ""]


@pytest.mark.parametrize("pattern", BAD_PATHS, ids=[f"path-{p!r}" for p in BAD_PATHS])
def test_forbidden_paths(pattern):
    obj = dict(STRICT, scope=dict(allowed=[pattern], forbidden=[], required_changed=[]))
    with pytest.raises(ValueError):
        parse(_dump(obj), benchmark=True)


def test_valid_paths_accepted():
    obj = dict(STRICT, scope=dict(allowed=["src/**", "tests/**"], forbidden=[".env*"], required_changed=["src/dates.py"]))
    contract = parse(_dump(obj), benchmark=True)
    assert isinstance(contract, Task)
    issues = contract.scope.violations(["src/dates.py", "tests/test_dates.py"])
    assert issues == []
    issues = contract.scope.violations(["src/dates.py", ".env.local"])
    assert issues == ["forbidden: .env.local"]


# ---------------------------------------------------------------------------
# Clés YAML dupliquées
# ---------------------------------------------------------------------------

def test_duplicate_yaml_keys():
    raw = _dump(dict(version=1, base_ref="HEAD", scope=dict(forbidden=[]), checks=[])) + "version: 2\n"
    with pytest.raises(ValueError):
        parse(raw, benchmark=False)


# ---------------------------------------------------------------------------
# Références Git invalides (format du contrat)
# ---------------------------------------------------------------------------

BAD_SHAS = ["", "1", "1" * 39, "1" * 41, "1" * 39 + "g", "1" * 39 + "G", "1" * 63, "1" * 65]


@pytest.mark.parametrize("sha", BAD_SHAS, ids=[f"sha-{s[:8]!r}" for s in BAD_SHAS])
def test_invalid_git_references(sha):
    obj = dict(STRICT, base_sha=sha)
    with pytest.raises(ValueError):
        parse(_dump(obj), benchmark=True)


@pytest.mark.parametrize("sha", ["1" * 40, "1" * 64, "0" * 40, "0" * 64])
def test_valid_git_references(sha):
    obj = dict(STRICT, base_sha=sha)
    contract = parse(_dump(obj), benchmark=True)
    assert isinstance(contract, Task)
    assert contract.base_sha == sha


# ---------------------------------------------------------------------------
# Images Docker sans digest en mode strict
# ---------------------------------------------------------------------------

BAD_IMAGES = ["python:latest", "python", "python@sha256:" + "a" * 10, "python@sha256:" + "g" * 64, ""]


@pytest.mark.parametrize("image", BAD_IMAGES, ids=[f"img-{i}" for i in range(len(BAD_IMAGES))])
def test_docker_image_without_digest_strict(image):
    obj = dict(STRICT, image=image)
    with pytest.raises(ValueError):
        parse(_dump(obj), benchmark=True)


@pytest.mark.parametrize("digest_len", [64])
def test_docker_image_with_digest_accepted(digest_len):
    obj = dict(STRICT, image="patchtally-python@sha256:" + "a" * digest_len)
    contract = parse(_dump(obj), benchmark=True)
    assert isinstance(contract, Task)
    assert contract.image.endswith("@sha256:" + "a" * digest_len)


# ---------------------------------------------------------------------------
# Confusion entre mode quotidien et strict
# ---------------------------------------------------------------------------

def test_strict_task_parsed_as_daily_rejected():
    with pytest.raises(ValueError):
        parse(_dump(STRICT), benchmark=False)


def test_daily_policy_parsed_as_strict_rejected():
    with pytest.raises(ValueError):
        parse(_dump(DAILY), benchmark=True)


def test_daily_policy_returns_repo_policy():
    contract = parse(_dump(DAILY), benchmark=False)
    assert isinstance(contract, RepoPolicy)
    assert contract.base_ref == "HEAD"


def test_strict_task_returns_task():
    contract = parse(_dump(STRICT), benchmark=True)
    assert isinstance(contract, Task)
    assert contract.id == "parse-leap-day"


# ---------------------------------------------------------------------------
# Modèles directement (coercitions de champs scalaires)
# ---------------------------------------------------------------------------

_CHECK_BASE = dict(id="x", type="pytest", argv=["a"], baseline="candidate_only", timeout_s=1)


@pytest.mark.parametrize(
    "version,timeout_s,error",
    [
        (1, 1, None),
        (2, 1, ValueError),
        (1, -1, ValueError),
    ],
)
def test_policy_model_validation(version, timeout_s, error):
    check_kwargs = {**_CHECK_BASE, "timeout_s": timeout_s}
    if error is ValueError and timeout_s == -1:
        with pytest.raises(ValueError):
            Check(**check_kwargs)
        return
    check = Check(**check_kwargs)
    kwargs = dict(version=version, scope=Scope(), checks=[check])
    if error is None:
        Policy(**kwargs)
    else:
        with pytest.raises(error):
            Policy(**kwargs)


def test_budget_decimal_coercion():
    b = Budget(max_attempts=3, max_api_usd="2.00")
    assert isinstance(b.max_api_usd, decimal.Decimal)
    assert b.max_api_usd == decimal.Decimal("2.00")
    with pytest.raises(ValidationError):
        Budget(max_attempts=0, max_api_usd="1.00")
    with pytest.raises(ValidationError):
        Budget(max_attempts=3, max_api_usd="abc")


def test_sha256_git_object_format():
    sha = "b" * 64
    assert Task.model_validate(dict(STRICT, base_sha=sha)).base_sha == sha


def test_local_image_requires_complete_id():
    image = "sha256:" + "a" * 64
    assert Task.model_validate(dict(STRICT, image=image)).image == image
    with pytest.raises(ValidationError):
        Task.model_validate(dict(STRICT, image=image[:-1]))


@pytest.mark.parametrize("baseline", ["candidate_only", "pass_to_pass", "fail_to_pass"])
def test_strict_requires_expected_cases(baseline):
    check = dict(STRICT["checks"][0], baseline=baseline, expected_cases=[])
    with pytest.raises(ValueError, match="expected_cases"):
        Task.model_validate(dict(STRICT, checks=[check]))


@pytest.mark.parametrize("target", ["tests", "/work/tests", "/acceptance/../work/tests"])
def test_protected_suite_for_every_check(target):
    extra = dict(STRICT["checks"][0], id="extra", argv=["pytest", target])
    with pytest.raises(ValueError, match="protected pytest"):
        Task.model_validate(dict(STRICT, checks=[*STRICT["checks"], extra]))
