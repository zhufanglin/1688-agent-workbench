"""Project-owned design-only profiles for explicitly selected single previews."""
from hashlib import sha256
from pathlib import Path
from app.services.ark_skill_loader import ArkDesignProfile,ArkSkillLoader

PROFILE_RESOURCES={
    'xinghe-ecommerce-creative-image-ark':None,
    'xinghe-ecommerce-detail-ark':None,
    'xinghe-amazon-visual-suite-ark':('references/page-task-table.md',),
    'xinghe-crossborder-detail-3-ark':('references/design-archetypes.md',),
    'xinghe-model-image-generation-ark':('references/category-composition-matrix.md','references/size-scale-policy.md'),
    'xinghe-reference-image-remix-3-ark':('SKILL.md',),
    'xinghe-scene-image-generator-ark':('references/scene-matching.md','references/product-model-physics.md'),
    'xinghe-wanneng-shengtu-3-0-ark':('references/input-roles.md','references/task-recipes.md'),
}


def load_profile(name):
    if name not in PROFILE_RESOURCES:raise LookupError('未接入该设计Skill')
    if PROFILE_RESOURCES[name] is None:return ArkSkillLoader().load(name)
    root=Path(__file__).resolve().parents[3]/'skills/ark'/name
    parts=[]
    for relative in PROFILE_RESOURCES[name]:
        text=(root/relative).read_text(encoding='utf-8')
        if not text.strip():raise ValueError('Skill设计资源为空')
        # Only reference-remix stores its design rules in the main skill file.
        # Exclude project entry/frontmatter; never execute helper instructions.
        if relative=='SKILL.md':
            start=text.find('## 核心')
            if start<0:start=text.find('## Core')
            if start<0:start=text.find('## Workflow')
            if start<0:raise ValueError('二创Skill设计章节不存在')
            text=text[start:]
        parts.append('### '+relative+'\n'+text)
    content='\n\n'.join(parts)
    return ArkDesignProfile(name=name,version='single-preview-design-v1',content_sha256=sha256(content.encode()).hexdigest(),content=content)
