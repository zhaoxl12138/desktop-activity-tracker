"""Shared utility functions used across the package."""

from decimal import Decimal, InvalidOperation

from .category_registry import group_keys
WORK_CATEGORY_KEYS = frozenset(group_keys('work'))
ENTERTAINMENT_CATEGORY_KEYS = frozenset(group_keys('entertainment'))
SOCIAL_CATEGORY_KEYS = frozenset(group_keys('social'))
BROWSER_CATEGORY_KEYS = frozenset(group_keys('browser_general'))
TOOLS_CATEGORY_KEYS = frozenset(group_keys('tools'))
IDLE_CATEGORY_KEYS = frozenset(group_keys('idle'))
HIDDEN_RULE_CATEGORY_KEYS = {"idle", "hangup"}


def parse_nonnegative_int(value) -> int | None:
    """Return a finite non-negative integer, rejecting booleans and bad data."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    if (
        not number.is_finite()
        or number != number.to_integral_value()
        or number < 0
    ):
        return None
    return int(number)


def fmt_seconds(total_seconds):
    """Format seconds into Chinese-readable duration string."""
    total_seconds = total_seconds or 0
    hours = int(total_seconds // 3600)
    minutes = int((total_seconds % 3600) // 60)
    seconds = int(total_seconds % 60)
    if hours > 0:
        if minutes == 0:
            return f"{hours}时"
        return f"{hours}时{minutes}分"
    if minutes > 0:
        return f"{minutes}分{seconds}秒"
    return f"{seconds}秒"


# ── Default config as Python dict ──────────────────────────────────
# Category order: ai_tools, coding, office, reading, video, gaming, creative, social,
# tools, browser_general, other

_DEFAULT_CATEGORIES = {
    'finance': {
        'display_name': '投资理财',
        'active_rule': 'interactive_required',
        'process_names': ['hexin.exe', '股票盯盘.exe'],
        'title_keywords': ['同花顺', '东方财富', '雪球', '股票 AI 助手', '股票AI助手'],
    },
    "ai_tools": {
        "display_name": "AI工具",
        "active_rule": "interactive_required",
        "process_names": ["chrome.exe", "claude.exe", "msedge.exe", "Doubao.exe"],
        "title_keywords": [
            "ChatGPT", "Claude", "DeepSeek", "Gemini", "Kimi",
            "通义千问", "文心一言", "豆包", "Copilot", "Grok",
            "Perplexity", "Poe",
        ],
    },
    "coding": {
        "display_name": "编程开发",
        "active_rule": "interactive_required",
        "process_names": [
            "Code.exe", "Cursor.exe", "clion64.exe", "Trae CN.exe",
            "codex.exe", "WindowsTerminal.exe", "cmd.exe", "powershell.exe",
            "MobaXterm1_CHS1.exe", "UV4.exe", "notepad++.exe",
            "Docker Desktop.exe", "com.docker.admin.exe",
        ],
        "title_keywords": [
            "VS Code", "Cursor", "Claude Code", "Codex",
            "Visual Studio", "GitHub", "GitLab", "CLion", "Trae",
        ],
    },
    "office": {
        "display_name": "办公套件",
        "active_rule": "interactive_required",
        "process_names": [
            "excel.exe", "winword.exe", "powerpnt.exe", "outlook.exe",
            "msaccess.exe", "onenote.exe", "visio.exe",
            "wps.exe", "wpspdf.exe", "wpp.exe", "et.exe",
        ],
        "title_keywords": ["BOSS直聘", "zhipin.com"],
    },
    "reading": {
        "display_name": "阅读学习",
        "active_rule": "interactive_required",
        "process_names": [
            "Obsidian.exe", "wps.exe", "wpp.exe", "wpspdf.exe",
            "AcroRd32.exe", "Acrobat.exe", "chrome.exe", "msedge.exe",
        ],
        "title_keywords": [
            "Obsidian", "PDF", "阅读", "文档", "Notion",
            "飞书文档", "语雀", "WPS",
        ],
    },
    "video": {
        "display_name": "视频娱乐",
        "active_rule": "passive_allowed",
        "process_names": [
            "QyClient.exe", "QyPlayer.exe", "QQLive.exe", "QQMusic.exe",
            "PotPlayerMini64.exe", "PotPlayer.exe", "vlc.exe",
            "chrome.exe", "msedge.exe",
        ],
        "title_keywords": [
            "YouTube", "B站", "bilibili", "腾讯视频", "爱奇艺",
            "Netflix", "抖音", "西瓜视频", "斗鱼", "虎牙", "Twitch",
        ],
    },
    "gaming": {
        "display_name": "游戏娱乐",
        "active_rule": "interactive_required",
        "process_names": [],
        "title_keywords": [],
    },
    "creative": {
        "display_name": "创作工具",
        "active_rule": "interactive_required",
        "process_names": ["JianyingPro.exe", "obs64.exe"],
        "title_keywords": [],
    },
    "social": {
        "display_name": "社交通讯",
        "active_rule": "passive_allowed",
        "process_names": [
            "weixin.exe", "WeChat.exe", "WeChatAppEx.exe",
            "WXWork.exe", "QQ.exe", "QClaw.exe",
            "Telegram.exe", "WeMail.exe",
        ],
        "title_keywords": [],
    },
    "tools": {
        "display_name": "系统工具",
        "active_rule": "interactive_required",
        "process_names": [
            "DayLens.exe",
            "ToDesk.exe", "GameViewer.exe", "msrdc.exe",
            "红海Pro兼容版.exe",
            "Everything.exe", "BaiduNetdisk.exe", "localsend_app.exe",
            "WizTree64.exe", "DiskInfo64.exe", "7zFM.exe",
            "Snipaste.exe", "Resilio Sync.exe", "clash-verge.exe",
        ],
        "title_keywords": [],
    },
    "browser_general": {
        "display_name": "浏览器",
        "active_rule": "interactive_required",
        "process_names": [
            "chrome.exe", "msedge.exe", "iexplore.exe",
            "firefox.exe", "360ChromeX.exe",
        ],
        "title_keywords": [],
    },
    "other": {
        "display_name": "其他",
        "active_rule": "interactive_required",
        "process_names": [],
        "title_keywords": [],
    },
}

_CATEGORY_ORDER = [
    'finance',
    "ai_tools", "coding", "office", "reading", "video", "gaming", "creative",
    "social", "tools", "browser_general", "other",
]

# Track which fields comment each category header
_CATEGORY_COMMENTS = {
    'finance': '投资理财',
    "ai_tools": "AI 工具",
    "coding": "编程开发",
    "office": "办公套件",
    "reading": "阅读学习",
    "video": "视频娱乐",
    "gaming": "游戏娱乐",
    "creative": "创作工具",
    "social": "社交通讯",
    "tools": "系统工具",
    "browser_general": "浏览器",
    "other": "兜底",
}


def normalize_category_bucket_key(category_key: str, category_name: str = "") -> str:
    """Map fine-grained categories into UI-facing buckets."""
    key = (category_key or "").strip()
    name = (category_name or "").strip()
    if key == 'finance':
        return 'finance'
    if key in WORK_CATEGORY_KEYS or name in {"学习/工作", "工作学习", "办公"}:
        return "work"
    if key in ENTERTAINMENT_CATEGORY_KEYS or name in {"视频娱乐", "视频与游戏", "娱乐休闲"}:
        return "entertainment"
    if key in SOCIAL_CATEGORY_KEYS or name == "社交通讯":
        return "social"
    if key in BROWSER_CATEGORY_KEYS or name in {"浏览器其他", "浏览器兜底", "浏览器"}:
        return "browser_general"
    if key in TOOLS_CATEGORY_KEYS or name == "系统工具":
        return "tools"
    return key or "other"


def normalize_category_display_name(category_key: str, category_name: str = "") -> str:
    """Return the unified UI label for category displays."""
    bucket = normalize_category_bucket_key(category_key, category_name)
    if bucket == 'finance':
        return '投资理财'
    if bucket == "work":
        return "工作学习"
    if bucket == "entertainment":
        return "娱乐休闲"
    if bucket == "social":
        return "社交通讯"
    if bucket == "browser_general":
        return "浏览器"
    if bucket == "tools":
        return "系统工具"
    if category_name in {"浏览器其他", "浏览器兜底"}:
        return "浏览器"
    if category_name in {"视频娱乐", "视频与游戏"}:
        return "娱乐休闲"
    return category_name or "其他"


def normalize_rule_category_display_name(category_key: str, category_name: str = "") -> str:
    """Return rule-list labels without broad work-category merging."""
    key = (category_key or "").strip()
    name = (category_name or "").strip()
    if key in BROWSER_CATEGORY_KEYS or name in {"浏览器其他", "浏览器兜底"}:
        return "浏览器"
    if key in {"gaming", "video"} and name == "娱乐休闲":
        return "游戏娱乐" if key == "gaming" else "视频娱乐"
    return name or normalize_category_display_name(key, name)


def should_hide_rule_category(category_key: str, category_name: str = "") -> bool:
    key = (category_key or "").strip()
    name = (category_name or "").strip()
    return key in HIDDEN_RULE_CATEGORY_KEYS or name == "挂机"


def generate_default_config(path):
    """Write deterministic, machine-independent factory configuration."""
    import copy
    import os
    import yaml

    os.makedirs(os.path.dirname(path), exist_ok=True)

    # Build categories dict preserving order
    categories = {}
    for key in _CATEGORY_ORDER:
        cat = copy.deepcopy(_DEFAULT_CATEGORIES[key])
        default_procs = cat.pop("process_names")
        title_kws = cat.pop("title_keywords")

        # Deduplicate factory entries without consulting machine state.
        merged = {}
        for p in default_procs:
            merged[p.lower()] = p

        cat["match"] = {
            "process_names": sorted(merged.values(), key=str.lower),
            "title_keywords": title_kws,
        }
        categories[key] = cat

    config = {
        "tracker": {
            "sample_interval_seconds": 1,
            "flush_interval_seconds": 5,
            "idle_threshold_seconds": 60,
            "min_session_seconds": 2,
        },
        "sample_interval_seconds": 5,
        "idle_threshold_seconds": 60,
        "db_path": "data/usage.db",
        "obsidian_output_path": "",
        "categories": categories,
    }

    # Write with header comment
    with open(path, "w", encoding="utf-8") as f:
        f.write("# DayLens 配置文件\n\n")
        f.write("# ── 记录器配置 ──\n")
        f.write(yaml.safe_dump(
            {k: config[k] for k in ["tracker"]},
            allow_unicode=True, default_flow_style=False, sort_keys=False,
        ))
        f.write("\n# ── 基础配置 ──\n")
        f.write(yaml.safe_dump(
            {k: config[k] for k in ["sample_interval_seconds", "idle_threshold_seconds",
                                      "db_path", "obsidian_output_path"]},
            allow_unicode=True, default_flow_style=False, sort_keys=False,
        ))
        f.write("\n# ── 分类规则 ──\n")
        # Write categories with section comments
        category_yaml = yaml.safe_dump(
            {"categories": categories},
            allow_unicode=True, default_flow_style=False, sort_keys=False,
        )
        # Inject category section comments
        for key in _CATEGORY_ORDER:
            comment = _CATEGORY_COMMENTS.get(key, "")
            # Replace "  {key}:" with a comment line before it
            marker = f"  {key}:"
            replacement = f"  # ── {comment} ──\n  {key}:"
            category_yaml = category_yaml.replace(marker, replacement)

        f.write(category_yaml)

    return path


# ── Persistent user config (survives PyInstaller rebuilds) ──────────

USER_CONFIG_VERSION = 1
_USER_CONFIG_KEYS = {
    "secondary_backup_dir": str,
    "theme": str,
    "db_path": str,
    "obsidian_output_path": str,
}


def _validated_user_config(value) -> dict:
    """Return a versioned, allowlisted user configuration."""
    if not isinstance(value, dict):
        raise ValueError("user config must be a mapping")
    version = value.get("config_version", 0)
    if isinstance(version, bool) or not isinstance(version, int):
        raise ValueError("invalid user config version")
    if version > USER_CONFIG_VERSION:
        raise ValueError("unsupported user config version")

    result = {"config_version": USER_CONFIG_VERSION}
    for key, expected_type in _USER_CONFIG_KEYS.items():
        item = value.get(key)
        if not isinstance(item, expected_type):
            continue
        if key == "theme" and item not in {"dark", "light"}:
            continue
        result[key] = item
    return result


def _read_user_config_file(path: str) -> dict:
    import yaml

    with open(path, "r", encoding="utf-8") as handle:
        return _validated_user_config(yaml.safe_load(handle))


def _atomic_write_user_config(path: str, value: dict, *, backup: bool) -> None:
    import os
    import yaml

    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp_path = path + ".tmp"
    backup_path = path + ".bak"
    backup_temp_path = backup_path + ".tmp"
    encoded = yaml.safe_dump(
        value,
        allow_unicode=True,
        default_flow_style=False,
        sort_keys=False,
    ).encode("utf-8")
    try:
        if backup and os.path.isfile(path):
            with open(path, "rb") as source:
                previous = source.read()
            with open(backup_temp_path, "wb") as handle:
                handle.write(previous)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(backup_temp_path, backup_path)

        with open(temp_path, "wb") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    finally:
        for leftover in (temp_path, backup_temp_path):
            try:
                os.remove(leftover)
            except FileNotFoundError:
                pass


def load_user_config() -> dict:
    """Load validated overrides, recovering from the last known good copy."""
    import os
    import yaml
    from . import get_data_dir

    user_path = os.path.join(get_data_dir(), "user_config.yaml")
    if not os.path.exists(user_path):
        return {}
    try:
        with open(user_path, "r", encoding="utf-8") as handle:
            raw = yaml.safe_load(handle)
        loaded = _validated_user_config(raw)
    except Exception:
        try:
            recovered = _read_user_config_file(user_path + ".bak")
            _atomic_write_user_config(user_path, recovered, backup=False)
            return recovered
        except Exception:
            return {}

    if loaded != raw:
        try:
            _atomic_write_user_config(user_path, loaded, backup=True)
        except Exception:
            # The primary was valid and is safe to use for this run. Migration
            # is best-effort and can be retried when the directory is writable.
            pass
    return loaded


def save_user_config(overrides: dict, remove_keys: set[str] | None = None) -> None:
    """Validate, merge, and atomically persist runtime user choices."""
    import os
    from . import get_data_dir

    user_path = os.path.join(get_data_dir(), "user_config.yaml")
    existing = _validated_user_config(load_user_config())
    for key in remove_keys or set():
        if key in _USER_CONFIG_KEYS:
            existing.pop(key, None)
    if isinstance(overrides, dict):
        candidate = {
            key: value
            for key, value in overrides.items()
            if key in _USER_CONFIG_KEYS
        }
        validated = _validated_user_config(candidate)
        validated.pop("config_version", None)
        existing.update(validated)
    existing["config_version"] = USER_CONFIG_VERSION
    _atomic_write_user_config(user_path, existing, backup=True)
