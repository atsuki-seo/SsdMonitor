"""User-facing UI strings (single place for all text shown to the user).

Japanese is used when the message locale is Japanese, English otherwise.
"""

import os

_EN = {
    "app_name": "SSD Monitor",
    "used_suffix": "{pct}% used",
    "menu_info": "{mount}    {free} free / {total} ({pct}%)",
    "menu_unavailable": "{mount}    Not connected",
    "menu_refresh": "Refresh now",
    "menu_open": "Open details…",
    "menu_autostart": "Start at login",
    "menu_quit": "Quit",
    "tooltip_line": "{mount} : {free} free of {total}",
    "tooltip_unavailable": "{mount} : not connected",
    "win_title": "SSD Monitor",
    "win_usage": "{pct}% used",
    "win_detail": "Free {free} / Used {used} / Total {total}",
    "win_unavailable": "Not connected",
    "win_settings": "Settings",
    "set_label_target": "Target shown in the top bar",
    "set_label_format": "Display format",
    "set_units": "Units",
    "set_interval": "Update interval (seconds)",
    "set_warn": "Warning threshold (free %)",
    "set_crit": "Critical threshold (free %)",
    "set_notify": "Notify when below threshold",
    "set_autostart": "Start at login",
    "set_add_target": "Add a monitored volume…",
    "set_remove_target": "Remove",
    "set_no_candidates": "No other SSD volumes are mounted",
    "fmt_free": "Free space",
    "fmt_free_percent": "Free %",
    "fmt_free_and_percent": "Free space (%)",
    "fmt_used_percent": "Used %",
    "units_si": "GB (SI)",
    "units_iec": "GiB (IEC)",
    "banner_welcome": "SSD Monitor keeps running in the top bar after you close this window. "
                      "Use Quit in the menu to exit completely.",
    "banner_no_watcher": "The AppIndicator extension is required to show the top-bar indicator.",
    "banner_dismiss": "OK",
    "action_refresh": "Refresh Now",
    "action_about": "About SSD Monitor",
    "action_quit": "Quit",
    "notify_warning_title": "SSD space is running low",
    "notify_critical_title": "SSD space is critically low",
    "notify_body": "{mount}: {free} free ({pct}%)",
    "not_running": "not running",
    "about_comments": "Show remaining SSD space in the top bar",
}

_JA = {
    "app_name": "SSD モニター",
    "used_suffix": "{pct}% 使用",
    "menu_info": "{mount}    {free} 空き / {total}（{pct}%）",
    "menu_unavailable": "{mount}    未接続",
    "menu_refresh": "今すぐ更新",
    "menu_open": "詳細を開く…",
    "menu_autostart": "ログイン時に起動",
    "menu_quit": "終了",
    "tooltip_line": "{mount} : {total} 中 {free} 空き",
    "tooltip_unavailable": "{mount} : 未接続",
    "win_title": "SSD モニター",
    "win_usage": "{pct}% 使用",
    "win_detail": "空き {free} ／ 使用 {used} ／ 合計 {total}",
    "win_unavailable": "未接続",
    "win_settings": "設定",
    "set_label_target": "トップバーに出す対象",
    "set_label_format": "表示形式",
    "set_units": "単位",
    "set_interval": "更新間隔（秒）",
    "set_warn": "警告閾値（空き %）",
    "set_crit": "危険閾値（空き %）",
    "set_notify": "閾値を下回ったら通知",
    "set_autostart": "ログイン時に起動",
    "set_add_target": "監視対象を追加…",
    "set_remove_target": "削除",
    "set_no_candidates": "追加できる SSD のボリュームがありません",
    "fmt_free": "空き容量",
    "fmt_free_percent": "空き率",
    "fmt_free_and_percent": "空き容量（空き率）",
    "fmt_used_percent": "使用率",
    "units_si": "GB (SI)",
    "units_iec": "GiB (IEC)",
    "banner_welcome": "ウィンドウを閉じてもトップバーで常駐を続けます。"
                      "完全に終了するにはメニューの［終了］を使ってください",
    "banner_no_watcher": "トップバー表示には AppIndicator 拡張が必要です",
    "banner_dismiss": "OK",
    "action_refresh": "今すぐ更新",
    "action_about": "このアプリについて",
    "action_quit": "終了",
    "notify_warning_title": "SSD の空き容量が少なくなっています",
    "notify_critical_title": "SSD の空き容量が危険な水準です",
    "notify_body": "{mount}: 空き {free}（{pct}%）",
    "not_running": "not running",
    "about_comments": "SSD の残り容量をトップバーに常時表示",
}


def _detect_lang():
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(var)
        if value:
            return "ja" if value.split(":")[0].startswith("ja") else "en"
    return "en"


_TABLES = {"en": _EN, "ja": _JA}
_current = _TABLES[_detect_lang()]


def set_language(lang):
    """Force a language ("en" or "ja"); used by tests."""
    global _current
    _current = _TABLES[lang]


def T(key, **kwargs):
    text = _current[key]
    return text.format(**kwargs) if kwargs else text
