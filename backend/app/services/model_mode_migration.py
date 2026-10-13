"""一次性数据迁移：把已废弃的豆包三档归一到 GLM。

★ 为什么必须有这一条：`conversations.active_model_mode` 是 SQLAlchemy Enum 列
  （`native_enum=False`，按值存字符串），**读的时候会拿字符串对枚举成员做校验**。
  枚举值（manual-luna / manual-terra / manual-sol）一删，历史会话行加载时直接
  LookupError —— 老数据全打不开。所以删枚举就得配这条 UPDATE 兜住。

约束：只改这一列的值，**不删任何行**，幂等（第二次跑 WHERE 打不中，返回 0）。
"""
from __future__ import annotations

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine


#: 2026-10-08 弃用、2026-10-13 连根拔掉的三档。
LEGACY_MODEL_MODES = ("manual-luna", "manual-terra", "manual-sol")
#: 归一目标。
CANONICAL_MODEL_MODE = "manual-glm"


def migrate_legacy_model_modes(engine: Engine) -> int:
    """把 conversations 里残留的旧档位改成 manual-glm，返回受影响行数。"""
    with engine.begin() as conn:
        result = conn.execute(
            text(
                "UPDATE conversations SET active_model_mode = :canonical "
                "WHERE active_model_mode IN :legacy"
            ).bindparams(bindparam("legacy", expanding=True)),
            {"canonical": CANONICAL_MODEL_MODE, "legacy": list(LEGACY_MODEL_MODES)},
        )
        return int(result.rowcount or 0)
