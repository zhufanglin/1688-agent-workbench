from __future__ import annotations

from pathlib import Path

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "sqlite:///./data/agent-pilot.db"
    storage_dir: Path = Path("./data/storage")
    frontend_dist_dir: Path = Path("../dist")
    frontend_next_dist_dir: Path | None = None
    ark_api_key: SecretStr | None = None
    ark_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    openai_api_key: SecretStr | None = None
    openai_admin_key: SecretStr | None = None
    openai_project_id: str | None = None
    ecommerce_generation_enabled: bool = False
    ecommerce_image_key: SecretStr | None = None
    ecommerce_image_base_url: str = 'https://api.hanhegufei.online/v1'
    ecommerce_image_model: str = 'gpt-image-2.5'
    ecommerce_image_provider: str = 'openai'
    ecommerce_vision_key: SecretStr | None = None
    ecommerce_vision_base_url: str = 'https://ark.cn-beijing.volces.com/api/v3'
    ecommerce_vision_model: str = 'doubao-seed-2-0-lite-260428'
    # 豆包三档（fast/balanced/deep）已随 manual-luna/terra/sol 一同退休；
    # balanced/deep 保留给 listing_title_assist（它还在直调豆包，本次未迁），
    # fast 已无人引用，删掉了。
    ark_model_balanced: str = "doubao-seed-2-0-lite-260428"
    ark_model_deep: str = "doubao-seed-2-1-pro-260628"
    image_model: str = "doubao-seedream-5-0-260128"
    detail_visual_director_enabled: bool = False
    detail_visual_model: str | None = None
    internal_access_token: SecretStr
    safety_hash_secret: SecretStr
    max_upload_bytes: int = 52_428_800
    login_username: str | None = None
    login_password: SecretStr | None = None
    # 多账号（W3-B）：JSON 数组，每项 {"username","password","user_id"}。
    # 主账号（login_username/login_password → pilot）之外的其他登录凭据；
    # user_id 必须已通过 tenancy_admin create-user 建好并绑定租户。
    login_users: str = ""
    session_required: bool = True
    session_ttl_seconds: int = 43_200
    # 会话 cookie 要不要带 Secure 标记。默认 False 是照顾本机 http://127.0.0.1
    # 的单机试用：那里设 True，浏览器在 http 下不会回传 cookie，表现成"输了口令
    # 还是没登录"，而且看不出原因。**HTTPS 部署必须设 True**
    # （.env 里 SESSION_COOKIE_SECURE=true，见 deploy/env.example）。
    session_cookie_secure: bool = False
    # Verified worst-case CNY cost per capped request, not token unit prices.
    # Empty by default: real provider calls fail closed until reviewed.
    trial_request_ceiling_cny: dict[str, str] = {}
    trial_limits_enabled: bool = True
    # 0 keeps the controlled browser worker offline. Setting a port only makes a
    # local Chrome reachable; the worker still refuses to act on a draft page
    # whose draftId does not match the request.
    listing_browser_cdp_port: int = 0
    # 图片弹层里往哪个相册传。**单相册是有限额的**（实测 500 张），而账户的默认相册
    # 很容易被填满 —— 满了之后平台只在弹层里写一句「抱歉，您的相册已满。以下 N 张
    # 图片无法上传」，从外面看就是"推入文件后计数不动"，回执只会说"上传没有启动"，
    # 很容易被当成选择器或风控的问题（为此真排了好几轮）。
    # 所以这里显式指定一个相册。留空则用平台默认相册，但**默认相册若已满会当场挡住
    # 并说清原因**，不静默失败。
    listing_image_album: str | None = None

    # ---- 同行采集（collector）的配额闸门 ----
    # 采集是**只读**的，所以它不挂人工内容确认门 —— 但它必须挂配额闸门。
    # 上架是几十次页面访问，采集是成百上千次，量级完全不同；撞一次风控会影响店铺
    # 正常使用，而且不可逆（不像草稿写错了还能删）。
    #
    # 下面这些**不是保守估计的拍脑袋值**，而是要在 1.4「风控边界实测」里量出来之后
    # 回填的数字。在量出来之前一律取小值：宁可少采，不可撞墙。
    # 间隔用区间而不是定值 —— 固定节奏本身就是机器特征。
    collector_max_items_per_run: int = 50
    collector_interval_min_seconds: float = 6.0
    collector_interval_max_seconds: float = 18.0
    collector_max_run_seconds: int = 1800
    collector_items_before_rest: int = 10
    collector_rest_seconds: float = 90.0

    @field_validator("ark_api_key", "openai_api_key", "openai_admin_key", "ecommerce_image_key", "ecommerce_vision_key", mode="before")
    @classmethod
    def blank_secret_is_none(cls, value):
        if value is None:
            return None
        raw = value.get_secret_value() if isinstance(value, SecretStr) else str(value)
        return value if raw.strip() else None
