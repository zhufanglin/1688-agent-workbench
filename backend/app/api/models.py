from fastapi import APIRouter, Request


router = APIRouter()


@router.get("")
def model_catalog(request: Request) -> dict:
    return {
        "models": [
            # 豆包三档（manual-luna/terra/sol）2026-10-08 弃用、2026-10-13 连根拔掉。
            {
                "mode": "manual-glm",
                "model": "glm-5-3-flash-260828",
                "reasoning_efforts": ["low", "high"],
                "availability": "unchecked",
            },
        ],
        "auto_preview": {"executes_model": False},
    }
