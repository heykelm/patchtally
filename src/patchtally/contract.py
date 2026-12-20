"""Validated contracts. A daily policy cannot silently replace a strict task."""
from decimal import Decimal
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from wcmatch import glob

Text = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Scope(StrictModel):
    allowed: list[Text] = Field(default_factory=lambda: ["**"], min_length=1)
    forbidden: list[Text] = Field(default_factory=list)
    required_changed: list[Text] = Field(default_factory=list)
    ignore: list[Text] = Field(default_factory=list)

    @model_validator(mode="after")
    def paths(self):
        for pattern in self.allowed + self.forbidden + self.required_changed + self.ignore:
            if "\\" in pattern or set(pattern.split("/")) & {"", ".", ".."}:
                raise ValueError("use repository-relative patterns")
        return self

    def is_ignored(self, path: str) -> bool:
        if not self.ignore:
            return False
        flags = glob.GLOBSTAR | glob.DOTMATCH
        return bool(glob.globmatch(path, self.ignore, flags=flags))

    def violations(self, changed: list[str], *, substantive: list[str] | None = None) -> list[str]:
        flags = glob.GLOBSTAR | glob.DOTMATCH
        issues = []
        active_changed = [p for p in changed if not self.is_ignored(p)]
        for path in active_changed:
            if self.forbidden and glob.globmatch(path, self.forbidden, flags=flags):
                issues.append(f"forbidden: {path}")
            elif not glob.globmatch(path, self.allowed, flags=flags):
                issues.append(f"outside scope: {path}")
        eligible = active_changed if substantive is None else [p for p in substantive if not self.is_ignored(p)]
        for pattern in self.required_changed:
            if not any(glob.globmatch(p, pattern, flags=flags) for p in eligible):
                issues.append(f"missing change: {pattern}")
        return issues


class Check(StrictModel):
    id: Text
    type: Literal["pytest", "exit"]
    argv: list[Text] = Field(min_length=1)
    cwd: Text | None = None
    expected_cases: list[Text] = Field(default_factory=list)
    baseline: Literal["candidate_only", "pass_to_pass", "fail_to_pass"]
    timeout_s: int = Field(strict=True, gt=0)

    @model_validator(mode="after")
    def validate_cwd(self):
        if self.cwd is not None:
            if "\\" in self.cwd or set(self.cwd.split("/")) & {"", ".", ".."}:
                raise ValueError("use repository-relative cwd")
        return self


class Policy(StrictModel):
    version: Literal[1]
    scope: Scope
    checks: list[Check] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_checks(self):
        if len({c.id for c in self.checks}) != len(self.checks):
            raise ValueError("duplicate check id")
        return self


class RepoCheck(Check):
    when_changed: list[Text] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def validate_patterns(self):
        if self.when_changed:
            Scope(allowed=self.when_changed)
        return self


class RepoPolicy(Policy):
    base_ref: Text
    checks: list[RepoCheck] = Field(min_length=1)

    def required_checks(self, paths: list[str]) -> list[RepoCheck]:
        active = [p for p in paths if not self.scope.is_ignored(p)]
        return [
            c for c in self.checks
            if not c.when_changed or any(
                glob.globmatch(p, c.when_changed, flags=glob.GLOBSTAR | glob.DOTMATCH)
                for p in active
            )
        ]


class Budget(StrictModel):
    max_attempts: int = Field(strict=True, gt=0)
    max_api_usd: Decimal = Field(ge=0, allow_inf_nan=False)


class Task(Policy):
    id: Text
    objective: Text
    base_sha: str = Field(pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
    image: str = Field(pattern=r"^(?:[a-zA-Z0-9][a-zA-Z0-9._:/-]*@)?sha256:[0-9a-f]{64}$")
    budget: Budget

    @model_validator(mode="after")
    def external_suite(self):
        acceptance = False
        for check in self.checks:
            if check.type != "pytest":
                continue
            args = check.argv
            if args[:3] == ["python", "-m", "pytest"]:
                args = args[3:]
            elif args[0] == "pytest":
                args = args[1:]
            else:
                raise ValueError("invalid pytest command")
            if len(args) != 1 or ".." in args[0].split("/") or not (
                args[0].startswith(("/acceptance/", "/baseline_tests/"))
                or args[0] in ("/acceptance", "/baseline_tests")
            ):
                raise ValueError("expected one protected pytest path")
            acceptance |= args[0].split("/")[1] == "acceptance"
            if not check.expected_cases:
                raise ValueError("strict pytest requires expected_cases")
        if not acceptance:
            raise ValueError("external pytest suite under /acceptance/ required")
        return self


class UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        mapping = super().construct_mapping(node, deep)
        if len(mapping) != len(node.value):
            raise ValueError("duplicate YAML key")
        return mapping


def parse(raw: str, *, benchmark: bool) -> Task | RepoPolicy:
    model = Task if benchmark else RepoPolicy
    return model.model_validate(yaml.load(raw, Loader=UniqueLoader))
