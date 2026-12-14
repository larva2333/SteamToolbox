from concurrent.futures import ThreadPoolExecutor
from html import unescape
import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests
from requests.adapters import HTTPAdapter

from config import DEFAULT_CACHE_DIR, config
from services.steam_service import get_stplugin_dir

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
}

_HTTP_SESSION = requests.Session()
_HTTP_SESSION.headers.update(HEADERS)
_HTTP_ADAPTER = HTTPAdapter(pool_connections=24, pool_maxsize=24)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)
_HTTP_SESSION.mount("http://", _HTTP_ADAPTER)

_META_LOCK = threading.Lock()
_META_CACHE_FILE = DEFAULT_CACHE_DIR / "app_meta_cache.json"
_META_CACHE_MEM: Optional[Dict[str, Dict[str, str]]] = None

_CHART_CACHE: Dict[Tuple[str, bool], Tuple[float, List[Dict[str, Any]]]] = {}
_CHART_TTL_SEC = 300.0


def fetch_server_stats() -> Dict[str, Any]:
    """获取密钥服务器今日新增统计。"""
    resp = requests.get("https://api.993499094.xyz/api/status", headers=HEADERS, timeout=8)
    resp.raise_for_status()
    return resp.json()


def load_local_keys() -> Tuple[Dict[str, str], Dict[str, str]]:
    """从自定义/安装目录读取 depotkeys.json 和 appaccesstokens.json。"""
    keys_dir = config.keys_dir
    depot_keys: Dict[str, str] = {}
    app_tokens: Dict[str, str] = {}

    dk_file = keys_dir / "depotkeys.json"
    if dk_file.is_file():
        try:
            data = json.loads(dk_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                depot_keys = {str(k): str(v) for k, v in data.items() if v}
        except Exception:
            pass

    tk_file = keys_dir / "appaccesstokens.json"
    if tk_file.is_file():
        try:
            data = json.loads(tk_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                app_tokens = {str(k): str(v) for k, v in data.items() if v}
        except Exception:
            pass

    return depot_keys, app_tokens


def get_app_details(appid: str) -> Optional[Dict[str, Any]]:
    """查询单个 AppID 详情（优先 proxy，回退官方商店）。"""
    urls = [
        f"https://api.121058.xyz/api/appdetails?appids={appid}&l=schinese",
        f"https://store.steampowered.com/api/appdetails?appids={appid}&l=schinese",
    ]
    for url in urls:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=10)
            if resp.status_code != 200:
                continue
            payload = resp.json()
            entry = payload.get(str(appid), {})
            if entry.get("success") and isinstance(entry.get("data"), dict):
                return entry["data"]
        except Exception:
            continue
    return None


def search_games(query: str) -> List[Dict[str, Any]]:
    """支持 AppID 精准搜索或游戏名称在线搜索（自动过滤 EPIC 来源）。"""
    q = query.strip()
    if not q:
        return []

    if q.isdigit():
        data = get_app_details(q)
        if data:
            return [
                {
                    "appid": str(data.get("steam_appid", q)),
                    "name": data.get("name", f"App {q}"),
                    "header_image": data.get(
                        "header_image",
                        f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{q}/header.jpg",
                    ),
                    "type": data.get("type", "game"),
                    "dlc_count": len(data.get("dlc", []) or []),
                }
            ]
        return []

    results: List[Dict[str, Any]] = []
    try:
        resp = requests.get(
            "https://api.121058.xyz/search",
            params={"term": q},
            headers=HEADERS,
            timeout=10,
        )
        if resp.status_code == 200:
            raw = resp.json()
            items = raw.get("results", raw) if isinstance(raw, dict) else raw
            if isinstance(items, list):
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    source = str(item.get("source", "")).lower()
                    if "epic" in source:
                        continue
                    aid = str(item.get("appid") or item.get("id") or "")
                    if not aid.isdigit():
                        continue
                    results.append(
                        {
                            "appid": aid,
                            "name": item.get("name") or item.get("title") or f"App {aid}",
                            "header_image": item.get("header_image")
                            or item.get("img")
                            or f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{aid}/header.jpg",
                            "type": item.get("type", "game"),
                        }
                    )
    except Exception:
        pass

    # 若 proxy 搜索无结果，回退 Steam Store 搜索建议接口
    if not results:
        try:
            resp = requests.get(
                "https://store.steampowered.com/api/storesearch/",
                params={"term": q, "l": "schinese", "cc": "cn"},
                headers=HEADERS,
                timeout=10,
            )
            if resp.status_code == 200:
                for item in resp.json().get("items", []):
                    aid = str(item.get("id", ""))
                    if aid.isdigit():
                        results.append(
                            {
                                "appid": aid,
                                "name": item.get("name", f"App {aid}"),
                                "header_image": item.get(
                                    "tiny_image",
                                    f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{aid}/header.jpg",
                                ),
                                "type": item.get("type", "game"),
                            }
                        )
        except Exception:
            pass

    return results[:30]


def _prefer_akamai(url: str) -> str:
    return url.replace("shared.akamai.steamstatic.com", "shared.fastly.steamstatic.com") if url else ""


def _get_meta_cache() -> Dict[str, Dict[str, str]]:
    global _META_CACHE_MEM
    with _META_LOCK:
        if _META_CACHE_MEM is None:
            if _META_CACHE_FILE.is_file():
                try:
                    _META_CACHE_MEM = json.loads(_META_CACHE_FILE.read_text(encoding="utf-8"))
                except Exception:
                    _META_CACHE_MEM = {}
            else:
                _META_CACHE_MEM = {}
        return _META_CACHE_MEM


def _resolve_app_info(appid: str) -> Tuple[str, str]:
    """快速查询单个 AppID 的简体中文游戏名与真实封面图（优先命中本地缓存，使用长连接池）。"""
    aid = str(appid)
    cached = _get_meta_cache().get(aid)
    if cached and cached.get("name") and cached.get("header_image"):
        return cached["name"], _prefer_akamai(cached["header_image"])
    try:
        resp = _HTTP_SESSION.get(
            f"https://store.steampowered.com/api/appdetails?appids={aid}&filters=basic&l=schinese",
            timeout=6,
        )
        if resp.status_code == 200:
            entry = resp.json().get(aid, {})
            if entry.get("success") and isinstance(entry.get("data"), dict):
                d = entry["data"]
                name = d.get("name") or f"App {aid}"
                img = _prefer_akamai(d.get("header_image", ""))
                with _META_LOCK:
                    c = _get_meta_cache() if _META_CACHE_MEM is None else _META_CACHE_MEM
                    c[aid] = {"name": name, "header_image": img}
                    try:
                        _META_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
                        _META_CACHE_FILE.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
                    except Exception:
                        pass
                return name, img
    except Exception:
        pass
    return f"App {aid}", ""


def _fetch_current_players(appid: str) -> int:
    """调用 Steam 官方接口获取游戏当前真实实时在线人数（复用长连接池）。"""
    try:
        r = _HTTP_SESSION.get(
            f"https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/?appid={appid}",
            timeout=5,
        )
        if r.status_code == 200:
            return int(r.json().get("response", {}).get("player_count") or 0)
    except Exception:
        pass
    return 0


def _enrich_page_items(page_slice: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """仅对当前页需要补全名称或高清封面的条目并发查一次详情（带缓存）。"""
    need = [
        x for x in page_slice
        if x.get("name", "").startswith(("App ", "热门榜单 ")) or "capsule_sm_120" in x.get("header_image", "") or not x.get("header_image")
    ]
    if need:
        aids = [x["appid"] for x in need]
        with ThreadPoolExecutor(max_workers=10) as pool:
            infos = dict(zip(aids, pool.map(_resolve_app_info, aids)))
        for x in need:
            nm, hd = infos.get(x["appid"], ("", ""))
            if nm and not nm.startswith("App "):
                x["name"] = nm
            if hd:
                x["header_image"] = hd
    return page_slice


def fetch_game_chart(
    chart_type: str = "top_sellers",
    page: int = 1,
    page_size: int = 10,
    adult_only: bool = False,
    force_refresh: bool = False,
) -> Tuple[List[Dict[str, Any]], int]:
    """
    获取 Steam 官方多维度游戏榜单（带 5 分钟榜单缓存 + 长连接池 + 按页懒补全，翻页秒开）：
    返回 (当前页游戏列表, 总页数)
    """
    max_total = 100
    start = max(0, (page - 1) * page_size)
    end = start + page_size
    cache_key = (chart_type, adult_only)

    cached_entry = _CHART_CACHE.get(cache_key)
    if not force_refresh and cached_entry and (time.monotonic() - cached_entry[0] < _CHART_TTL_SEC):
        full_list = cached_entry[1]
        total_pages = max(1, (len(full_list) + page_size - 1) // page_size)
        return _enrich_page_items([dict(x) for x in full_list[start:end]]), total_pages

    full_list: List[Dict[str, Any]] = []
    seen = set()

    if adult_only:
        cookies = {"birthtime": "631152000", "wants_mature_content": "1", "lastagecheckage": "1-0-1990"}
        url_map = {
            "top_sellers": "https://store.steampowered.com/search/results/?tags=9130,12095&category1=998&filter=topsellers&l=schinese&cc=cn&json=1",
            "new_releases": "https://store.steampowered.com/search/results/?tags=9130,12095&category1=998&sort_by=Released_DESC&l=schinese&cc=cn&json=1",
            "most_played": "https://store.steampowered.com/search/results/?tags=9130&category1=998&filter=topsellers&l=schinese&cc=cn&json=1",
        }
        base_url = url_map.get(chart_type, url_map["top_sellers"])
        for start_idx in (0, 50):
            if len(full_list) >= max_total:
                break
            try:
                resp = _HTTP_SESSION.get(f"{base_url}&start={start_idx}&count=50", cookies=cookies, timeout=10)
                if resp.status_code != 200:
                    break
                batch = resp.json().get("items", []) or []
                if not batch:
                    break
                for item in batch:
                    logo = str(item.get("logo", ""))
                    m = re.search(r"/apps/(\d+)/", logo)
                    if not m:
                        continue
                    aid = m.group(1)
                    if aid in seen:
                        continue
                    seen.add(aid)
                    full_list.append(
                        {
                            "appid": aid,
                            "name": item.get("name") or f"App {aid}",
                            "header_image": _prefer_akamai(logo),
                        }
                    )
                    if len(full_list) >= max_total:
                        break
            except Exception:
                break

        if chart_type == "most_played" and full_list:
            aids_all = [x["appid"] for x in full_list]
            with ThreadPoolExecutor(max_workers=20) as pool:
                counts = list(pool.map(_fetch_current_players, aids_all))
            for item, cnt in zip(full_list, counts):
                item["concurrent_in_game"] = cnt
            full_list.sort(key=lambda x: x.get("concurrent_in_game", 0), reverse=True)

    elif chart_type in ("top_sellers", "new_releases"):
        try:
            resp = _HTTP_SESSION.get(
                "https://store.steampowered.com/api/featuredcategories/?l=schinese&cc=cn",
                timeout=10,
            )
            if resp.status_code == 200:
                data = resp.json()
                buckets = [chart_type] + (["specials"] if chart_type == "top_sellers" else [])
                for b in buckets:
                    for item in data.get(b, {}).get("items", []) or []:
                        aid = str(item.get("id", ""))
                        if not aid.isdigit() or aid in seen:
                            continue
                        seen.add(aid)
                        img = item.get("header_image") or item.get("large_capsule_image") or ""
                        full_list.append(
                            {
                                "appid": aid,
                                "name": item.get("name") or f"App {aid}",
                                "header_image": _prefer_akamai(img)
                                or f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{aid}/header.jpg",
                            }
                        )
        except Exception:
            pass

        if len(full_list) < max_total:
            extra_url = (
                "https://store.steampowered.com/search/results/?filter=topsellers&category1=998&l=schinese&cc=cn&json=1"
                if chart_type == "top_sellers"
                else "https://store.steampowered.com/search/results/?filter=popularnew&category1=998&l=schinese&cc=cn&json=1"
            )
            for start_idx in (0, 50):
                if len(full_list) >= max_total:
                    break
                try:
                    r2 = _HTTP_SESSION.get(f"{extra_url}&start={start_idx}&count=50", timeout=10)
                    if r2.status_code != 200:
                        break
                    batch = r2.json().get("items", []) or []
                    if not batch:
                        break
                    for it in batch:
                        logo = str(it.get("logo", ""))
                        m = re.search(r"/apps/(\d+)/", logo)
                        if not m:
                            continue
                        aid = m.group(1)
                        if aid in seen:
                            continue
                        seen.add(aid)
                        full_list.append(
                            {
                                "appid": aid,
                                "name": it.get("name") or f"App {aid}",
                                "header_image": _prefer_akamai(logo),
                            }
                        )
                        if len(full_list) >= max_total:
                            break
                except Exception:
                    break
    else:
        try:
            resp = _HTTP_SESSION.get(
                "https://api.steampowered.com/ISteamChartsService/GetMostPlayedGames/v1/",
                timeout=10,
            )
            if resp.status_code == 200:
                for r in resp.json().get("response", {}).get("ranks", [])[:max_total]:
                    aid = str(r.get("appid", ""))
                    if not aid or aid in seen:
                        continue
                    seen.add(aid)
                    full_list.append(
                        {
                            "appid": aid,
                            "name": f"热门榜单 #{r.get('rank', '')} (AppID {aid})",
                            "rank": r.get("rank", 0),
                            "concurrent_in_game": r.get("peak_in_game", 0),
                            "header_image": "",
                        }
                    )
        except Exception:
            pass

    full_list = full_list[:max_total]
    if full_list:
        _CHART_CACHE[cache_key] = (time.monotonic(), full_list)
    total_pages = max(1, (len(full_list) + page_size - 1) // page_size)
    return _enrich_page_items([dict(x) for x in full_list[start:end]]), total_pages


def fetch_popular_games(limit: int = 10) -> List[Dict[str, Any]]:
    """兼容默认入口：返回热门游戏销量排行第一页。"""
    items, _ = fetch_game_chart("top_sellers", page=1, page_size=limit)
    return items


def fetch_steam_reviews(appid: str, limit: int = 8) -> Dict[str, Any]:
    """
    获取 Steam 官方评测概览（全部评测 / 最近评测）以及玩家热门评论列表。
    """
    cookies = {
        "birthtime": "631152000",
        "wants_mature_content": "1",
        "lastagecheckage": "1-0-1990",
        "Steam_Language": "schinese",
    }
    summary_items: List[Dict[str, str]] = []
    reviews: List[Dict[str, str]] = []

    def _get_summary():
        try:
            r = requests.get(
                f"https://store.steampowered.com/app/{appid}/?l=schinese",
                headers=HEADERS,
                cookies=cookies,
                timeout=10,
            )
            if r.status_code != 200:
                return
            # 提取 user_reviews_summary_row 块（最近评测 & 简体中文/所有评测）
            rows = re.findall(
                r'class="user_reviews_summary_row"([^>]*)>(.*?)</a>',
                r.text,
                re.S,
            )
            seen_sub = set()
            for attrs, body in rows:
                m_sub = re.search(r'class="subtitle[^"]*">([^<]+)<', body)
                m_rat = re.search(r'class="game_review_summary[^"]*"[^>]*>([^<]+)<', body)
                if not m_sub or not m_rat:
                    continue
                sub_t = unescape(m_sub.group(1)).strip().rstrip(":：")
                rat_t = unescape(m_rat.group(1)).strip()
                if not sub_t or sub_t in seen_sub:
                    continue
                seen_sub.add(sub_t)
                m_tip = re.search(r'data-tooltip-html="([^"]+)"', attrs)
                m_desc = re.search(r'responsive_reviewdesc[^>]*>(.*?)<', body, re.S)
                desc_t = ""
                if m_tip:
                    desc_t = unescape(m_tip.group(1)).strip()
                elif m_desc:
                    desc_t = unescape(m_desc.group(1)).strip().lstrip("-").strip()
                m_pct = re.search(r"(\d+%)", desc_t)
                summary_items.append(
                    {
                        "label": sub_t,
                        "rating": rat_t,
                        "pct": m_pct.group(1) if m_pct else "",
                        "desc": desc_t,
                    }
                )
        except Exception:
            pass

    def _get_comments():
        try:
            r = requests.get(
                f"https://steamcommunity.com/app/{appid}/reviews/?browsefilter=toprated&l=schinese",
                headers=HEADERS,
                cookies=cookies,
                timeout=10,
            )
            if r.status_code != 200:
                return
            blocks = r.text.split('class="apphub_Card modalContentLink')[1:]
            for b in blocks[:limit]:
                title = re.search(r'class="title">([^<]+)<', b)
                hours = re.search(r'class="hours">([^<]+)<', b)
                date = re.search(r'class="date_posted">([^<]+)<', b)
                author = re.search(r'class="apphub_CardContentAuthorName[^"]*"[^>]*>(?:<a[^>]*>)?([^<]+)', b)
                helpful = re.search(r'class="found_helpful">([^<]+)<', b)
                m_body = re.search(r'class="apphub_CardTextContent">(.*?)<div class="UserReviewCardContent_Footer', b, re.S)
                if not m_body:
                    m_body = re.search(r'class="apphub_CardTextContent">(.*?)<div class="apphub_CardContentAuthorBlock', b, re.S)
                body_txt = ""
                if m_body:
                    raw = m_body.group(1)
                    raw = re.sub(r'<div class="date_posted">.*?</div>', "", raw, flags=re.S)
                    raw = re.sub(r'<div class="early_access_review">.*?</div>', "", raw, flags=re.S)
                    raw = re.sub(r"<br\s*/?>", "\n", raw)
                    body_txt = unescape(re.sub(r"<[^>]+>", "", raw)).strip()
                    body_txt = re.sub(r"\n{3,}", "\n\n", body_txt)
                if not body_txt:
                    continue
                reviews.append(
                    {
                        "author": unescape(author.group(1)).strip() if author else "Steam 玩家",
                        "recommended": ("不推荐" not in (title.group(1) if title else "")),
                        "title": unescape(title.group(1)).strip() if title else "推荐",
                        "hours": unescape(hours.group(1)).strip() if hours else "",
                        "date": unescape(date.group(1)).strip() if date else "",
                        "helpful": unescape(helpful.group(1)).strip() if helpful else "",
                        "body": body_txt,
                    }
                )
        except Exception:
            pass

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_get_summary)
        f2 = pool.submit(_get_comments)
        f1.result()
        f2.result()

    return {"summary": summary_items, "reviews": reviews}


_REV_LOCK = threading.Lock()
_REV_SEMAPHORE = threading.Semaphore(4)
_REV_CACHE_FILE = DEFAULT_CACHE_DIR / "review_cache.json"
_REV_CACHE_MEM: Optional[Dict[str, Dict[str, str]]] = None


def _get_review_cache() -> Dict[str, Dict[str, str]]:
    global _REV_CACHE_MEM
    with _REV_LOCK:
        if _REV_CACHE_MEM is None:
            if _REV_CACHE_FILE.is_file():
                try:
                    _REV_CACHE_MEM = json.loads(_REV_CACHE_FILE.read_text(encoding="utf-8"))
                except Exception:
                    _REV_CACHE_MEM = {}
            else:
                _REV_CACHE_MEM = {}
        return _REV_CACHE_MEM


def fetch_brief_review(appid: str) -> Optional[Dict[str, str]]:
    """获取单个游戏的简要评测标签与好评率（带本地磁盘缓存与并发限流）。"""
    aid = str(appid)
    cache = _get_review_cache()
    if aid in cache:
        return cache[aid] if cache[aid].get("rating") else None

    cookies = {
        "birthtime": "631152000",
        "wants_mature_content": "1",
        "lastagecheckage": "1-0-1990",
        "Steam_Language": "schinese",
    }
    with _REV_SEMAPHORE:
        # 双重检查缓存
        if aid in _get_review_cache():
            c = _get_review_cache()[aid]
            return c if c.get("rating") else None
        result: Dict[str, str] = {}
        try:
            r = requests.get(
                f"https://store.steampowered.com/app/{aid}/?l=schinese",
                headers=HEADERS,
                cookies=cookies,
                timeout=8,
            )
            if r.status_code == 200:
                rows = re.findall(
                    r'class="user_reviews_summary_row"([^>]*)>(.*?)</a>',
                    r.text,
                    re.S,
                )
                picked = None
                for attrs, body in rows:
                    m_sub = re.search(r'class="subtitle[^"]*">([^<]+)<', body)
                    m_rat = re.search(r'class="game_review_summary[^"]*"[^>]*>([^<]+)<', body)
                    if not m_rat:
                        continue
                    sub_t = unescape(m_sub.group(1)).strip() if m_sub else ""
                    rat_t = unescape(m_rat.group(1)).strip()
                    m_tip = re.search(r'data-tooltip-html="([^"]+)"', attrs)
                    tip_t = unescape(m_tip.group(1)).strip() if m_tip else ""
                    m_pct = re.search(r"(\d+%)", tip_t)
                    entry = {"rating": rat_t, "pct": m_pct.group(1) if m_pct else "", "label": sub_t}
                    if "所有" in sub_t or "简体中文" in sub_t:
                        picked = entry
                        break
                    if picked is None:
                        picked = entry
                if picked:
                    result = picked
        except Exception:
            pass

        with _REV_LOCK:
            c = _get_review_cache()
            c[aid] = result
            try:
                _REV_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
                _REV_CACHE_FILE.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
        return result if result.get("rating") else None


def _fetch_depots_from_apis(appid: str) -> Dict[str, Any]:
    """从 manifest.steam.run 或 api.steamcmd.net 获取主游戏与 DLC 仓库信息。"""
    # 1. manifest.steam.run
    try:
        resp = requests.get(f"https://manifest.steam.run/api/depot/{appid}", headers=HEADERS, timeout=12)
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, dict) and data:
                return {"source": "manifest.steam.run", "data": data}
    except Exception:
        pass

    # 2. steamcmd.net
    try:
        resp = requests.get(f"https://api.steamcmd.net/v1/info/{appid}", headers=HEADERS, timeout=12)
        if resp.status_code == 200:
            data = resp.json().get("data", {}).get(str(appid), {})
            if data:
                return {"source": "steamcmd", "data": data}
    except Exception:
        pass

    return {"source": "none", "data": {}}


def unlock_game(
    appid: str,
    game_name: str = "",
    log_cb: Optional[Callable[[str], None]] = None,
) -> Tuple[bool, str]:
    """
    核心一键入库功能：
    1. 加载本地 depotkeys.json & appaccesstokens.json
    2. 查询 App 详情与 DLC 列表
    3. 查询主游戏及 DLC 仓库与最新 Manifest ID
    4. 生成 Lua 脚本写入 {Steam}/config/stplug-in/{appid}.lua
    """
    def log(msg: str) -> None:
        if log_cb:
            log_cb(msg)

    st_dir = get_stplugin_dir()
    if not st_dir:
        return False, "未配置有效的 Steam 安装路径，请先在设置中配置"

    depot_keys, app_tokens = load_local_keys()
    if not depot_keys:
        return False, "本地未找到 depotkeys.json 或密钥为空，请先在设置中下载密钥"

    log(f"开始入库 AppID: {appid}，已加载 {len(depot_keys)} 个密钥")

    details = get_app_details(appid)
    if details and not game_name:
        game_name = details.get("name", f"App {appid}")
    elif not game_name:
        game_name = f"App {appid}"

    dlc_ids: List[str] = [str(d) for d in (details.get("dlc", []) or [])] if details else []
    log(f"游戏名称: {game_name} | 检测到 DLC 数量: {len(dlc_ids)}")

    main_depots: List[Tuple[str, str]] = []  # (depot_id, manifest_id)
    dlc_depots: List[Tuple[str, str, str]] = []  # (depot_id, manifest_id, dlc_id)
    missing_keys: List[str] = []
    no_depot_dlcs: List[str] = []

    api_res = _fetch_depots_from_apis(appid)
    if api_res["source"] == "manifest.steam.run":
        depots = api_res["data"].get("depots", {})
        if isinstance(depots, dict):
            for did, dinfo in depots.items():
                if not str(did).isdigit():
                    continue
                if isinstance(dinfo, dict):
                    oslist = str(dinfo.get("config", {}).get("oslist", "windows")).lower()
                    if oslist and "windows" not in oslist:
                        continue
                    gid = str(dinfo.get("manifests", {}).get("public", {}).get("gid", "") or dinfo.get("gid", "") or "")
                    dlc_ref = str(dinfo.get("dlcappid", "") or "")
                else:
                    gid, dlc_ref = "", ""
                if dlc_ref:
                    dlc_depots.append((str(did), gid, dlc_ref))
                else:
                    main_depots.append((str(did), gid))
    elif api_res["source"] == "steamcmd":
        depots = api_res["data"].get("depots", {})
        if isinstance(depots, dict):
            for did, dinfo in depots.items():
                if not str(did).isdigit() or not isinstance(dinfo, dict):
                    continue
                oslist = str(dinfo.get("config", {}).get("oslist", "windows")).lower()
                if oslist and "windows" not in oslist:
                    continue
                gid = str(dinfo.get("manifests", {}).get("public", {}).get("gid", "") or "")
                dlc_ref = str(dinfo.get("dlcappid", "") or "")
                if dlc_ref:
                    dlc_depots.append((str(did), gid, dlc_ref))
                else:
                    main_depots.append((str(did), gid))

    lines: List[str] = [
        f"-- 游戏名称: {game_name}",
        f"-- 主游戏APPID: {appid}",
        f"addappid({appid}, 1, \"{app_tokens[appid]}\")" if appid in app_tokens else f"addappid({appid})",
        "",
        "-- 主游戏仓库",
    ]

    added_depots = set()
    matched_count = 0

    for did, gid in main_depots:
        if did in depot_keys:
            lines.append(f'addappid({did}, 1, "{depot_keys[did]}")')
            if gid:
                lines.append(f'setManifestid({did}, "{gid}", 0)')
            added_depots.add(did)
            matched_count += 1
        else:
            missing_keys.append(did)
            lines.append(f"-- 缺少密钥 addappid({did})")

    # 主游戏内标记为 dlcappid 的仓库
    if dlc_depots:
        lines.append("")
        lines.append("-- 主游戏内DLC仓库")
        for did, gid, dlcid in dlc_depots:
            if did in depot_keys:
                lines.append(f'addappid({did}, 1, "{depot_keys[did]}")  -- 属于DLC {dlcid}')
                if gid:
                    lines.append(f'setManifestid({did}, "{gid}", 0)')
                added_depots.add(did)
                matched_count += 1

    # 处理 DLC 列表（同时复查 depotkeys.json 中以 DLC ID 作为 depot ID 的情况）
    if dlc_ids:
        lines.append("")
        lines.append("-- DLC 列表与复查密钥")
        for dlcid in dlc_ids:
            if dlcid in depot_keys and dlcid not in added_depots:
                lines.append(f'addappid({dlcid}, 1, "{depot_keys[dlcid]}")')
                added_depots.add(dlcid)
                matched_count += 1
            else:
                no_depot_dlcs.append(dlcid)

    if no_depot_dlcs:
        lines.append("")
        lines.append("-- 无仓库/无密钥DLC（如需解锁仅激活条目可取消注释）")
        for dlcid in no_depot_dlcs:
            lines.append(f"addappid({dlcid})")

    if matched_count == 0 and appid not in depot_keys:
        log("警告: 未在 depotkeys.json 中匹配到主游戏仓库密钥，已生成基础 Lua。")

    lua_path = st_dir / f"{appid}.lua"
    lua_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log(f"Lua 配置已保存: {lua_path} (匹配 {matched_count} 个密钥)")
    return True, f"入库成功！已生成 {lua_path.name}（匹配 {matched_count} 个仓库密钥）"
