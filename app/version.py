"""版本号与仓库地址的唯一来源。

以前 ``__version__`` 硬编码在 about_page.py 里，更新检查也要用版本号，
放在页面文件里不合适。统一挪到这里。
"""

__version__ = "1.2.9"

GITHUB_REPO = "longyanbo1224-debug/ncmp_desktop"
RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases/latest"
API_LATEST_RELEASE = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
#: releases/latest 的 302 跳转入口。api.github.com 国内常连不上，
#: 走这个网页通道只读最终地址就能拿到 tag，不必解析 HTML。
WEB_LATEST_RELEASE = f"https://github.com/{GITHUB_REPO}/releases/latest"
RELEASES_LIST_URL = f"https://github.com/{GITHUB_REPO}/releases"

#: GitHub 国内镜像代理。给用户点的「下载页」走它，github.com 国内直连常常打不开。
MIRROR_PROXY = "https://github.akams.cn/?url="


def mirror_url(url: str) -> str:
    """把 github.com 的地址套上国内镜像入口（整串百分号编码，跟镜像的格式一致）。"""
    from urllib.parse import quote
    return MIRROR_PROXY + quote(str(url), safe="")


def parse_version(text: str) -> tuple:
    """把 "v1.2.3" / "1.2.3" 解析成 (1, 2, 3)；解析不出来返回空元组。

    只认数字段，遇到非数字（如 "1.2.0-beta"）就截断，够用了。
    """
    cleaned = str(text or "").strip().lstrip("vV")
    parts = []
    for chunk in cleaned.split("."):
        digits = ""
        for ch in chunk:
            if ch.isdigit():
                digits += ch
            else:
                break
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def is_newer(candidate: str, current: str = __version__) -> bool:
    """candidate 是否比 current 新。任一边解析不出来都返回 False（宁可不提示）。"""
    a, b = parse_version(candidate), parse_version(current)
    if not a or not b:
        return False
    # 补齐长度再比，避免 (1,2) 和 (1,2,0) 判错
    n = max(len(a), len(b))
    a = a + (0,) * (n - len(a))
    b = b + (0,) * (n - len(b))
    return a > b
