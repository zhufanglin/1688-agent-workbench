from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path


class UnknownArkDesignProfile(LookupError):
    pass


class ArkSkillResourceError(RuntimeError):
    pass


@dataclass(frozen=True)
class ArkDesignProfile:
    name: str
    version: str
    content_sha256: str
    content: str

    def source_metadata(self) -> dict[str, str]:
        return {
            "name": self.name,
            "version": self.version,
            "content_sha256": self.content_sha256,
        }


@dataclass(frozen=True)
class _ProfileSpec:
    group: str
    resources: tuple["_ResourceSpec", ...]


@dataclass(frozen=True)
class _ResourceSpec:
    path: str
    sections: tuple[str, ...] | None = None


ADAPTER_VERSION = "ark-planning-v1"
_PROFILE_SPECS = {
    "xinghe-ecommerce-creative-image-ark": _ProfileSpec(
        group="main_images",
        resources=(
            _ResourceSpec(
                "references/input-routing.md",
                ("产品图 Only", "产品图 + 文案 / 卖点", "产品图缺失"),
            ),
            _ResourceSpec("references/competitor-analysis.md"),
            _ResourceSpec(
                "references/platform-strategies.md",
                ("通用电商主图", "淘宝 / 天猫", "拼多多", "抖音 / 快手", "小红书", "亚马逊 / 跨境"),
            ),
            _ResourceSpec("references/title-formulas.md"),
            _ResourceSpec("references/compliance-qc.md", ("高风险品类",)),
        ),
    ),
    "xinghe-ecommerce-detail-ark": _ProfileSpec(
        group="detail_images",
        resources=(
            _ResourceSpec(
                "references/buyer-demand-strategy.md",
                ("Demand-Led Principle", "Information Confidence", "Buyer Demand Map", "Product Type Strategy", "Demand-to-Selling-Point Match"),
            ),
            _ResourceSpec(
                "references/page-planning-strategy.md",
                ("Purchase Decision Type", "Page Strategy", "Best Hero Direction", "Visual Rhythm", "Evidence And Compliance"),
            ),
            _ResourceSpec("references/scene-layout-standard.md"),
            _ResourceSpec("references/style-system-standard.md"),
            _ResourceSpec("references/anti-template-check.md"),
            _ResourceSpec("references/product-consistency-physics.md"),
            _ResourceSpec("references/compliance.md"),
        ),
    ),
}


class ArkSkillLoader:
    """Loads immutable, project-owned design profiles from a code whitelist."""

    def __init__(self, project_root: Path | None = None) -> None:
        self.project_root = (
            Path(project_root).resolve()
            if project_root is not None
            else Path(__file__).resolve().parents[3]
        )
        self.skills_root = (self.project_root / "skills" / "ark").resolve()

    def names(self) -> tuple[str, ...]:
        return tuple(_PROFILE_SPECS)

    def group_for(self, name: str) -> str:
        return self._spec(name).group

    def load(self, name: str) -> ArkDesignProfile:
        spec = self._spec(name)
        profile_root = (self.skills_root / name).resolve()
        if profile_root.parent != self.skills_root:
            raise ArkSkillResourceError(f"invalid Ark design profile path: {name}")

        sections: list[str] = []
        for resource_spec in spec.resources:
            relative_name = resource_spec.path
            resource = (profile_root / relative_name).resolve()
            if resource != profile_root and profile_root not in resource.parents:
                raise ArkSkillResourceError(f"invalid Ark design resource path: {relative_name}")
            try:
                content = resource.read_text(encoding="utf-8")
            except FileNotFoundError as error:
                raise ArkSkillResourceError(
                    f"missing Ark design resource: {name}/{relative_name}"
                ) from error
            except (OSError, UnicodeError) as error:
                raise ArkSkillResourceError(
                    f"unable to read Ark design resource: {name}/{relative_name}"
                ) from error
            if not content.strip():
                raise ArkSkillResourceError(f"empty Ark design resource: {name}/{relative_name}")
            if resource_spec.sections is not None:
                content = self._select_sections(
                    content, resource_spec.sections, resource_name=f"{name}/{relative_name}"
                )
            sections.append(f"### {relative_name}\n{content.strip()}")

        combined = "\n\n".join(sections)
        return ArkDesignProfile(
            name=name,
            version=ADAPTER_VERSION,
            content_sha256=sha256(combined.encode("utf-8")).hexdigest(),
            content=combined,
        )

    @staticmethod
    def _spec(name: str) -> _ProfileSpec:
        try:
            return _PROFILE_SPECS[name]
        except KeyError as error:
            raise UnknownArkDesignProfile(f"unknown Ark design profile: {name}") from error

    @staticmethod
    def _select_sections(content: str, headings: tuple[str, ...], *, resource_name: str) -> str:
        lines = content.splitlines()
        selected: list[str] = []
        active = False
        found: set[str] = set()
        for line in lines:
            if line.startswith("## "):
                heading = line[3:].strip()
                active = heading in headings
                if active:
                    found.add(heading)
            if active:
                selected.append(line)
        missing = set(headings) - found
        if missing:
            raise ArkSkillResourceError(
                f"missing Ark design section in {resource_name}: {', '.join(sorted(missing))}"
            )
        return "\n".join(selected).strip()
