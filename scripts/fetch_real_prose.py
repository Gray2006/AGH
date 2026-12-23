"""抓真实中文散文语料，落成 AGH 可用的 HiveCase 格式。

## 为什么要这个东西

上一轮查出：AGH 现有的 v3 / v9 两套题库**都是自造的**。
v3 的 docstring 写着「写题时照抄」，`三者串行推进` 逐字出现在 27/30 题里。
所以「缺口检测在真实自然语言上到底行不行」这个问题，项目一次都没测过。

这个脚本补的是那份缺失的材料：直接从公开网页抓正文，
不加工措辞、不改句式，只做去噪。

## 关键设计：材料不改写，只做减法

**绝对不能**为了让缺口检测好看而去改写句子。那样等于又造一遍题。
这里只做三件事：抽正文、去 UI 噪声、按句子切分成合适长度的材料。

## 关键项怎么办（诚实说明）

真散文**没有人工标注的关键项**。这是把它接进 AGH 的真实困难：
`HiveCase.key_items` 是「人工判定必须当前景的项」，谁也不给网页文章标这个。

本脚本因此**不伪造 key_items**。产出的 case 里 `key_items=()`，
专门用来测**缺口检测**（不依赖关键项）。
分数类评测仍然只能用 v3/v9——这一点必须写清楚，
不能因为没有 key_items 就顺手编一批出来。

## 用法

    python scripts/fetch_real_prose.py --out data/cases_real.jsonl
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

#: 页面上的 UI 噪声。正文里出现这些行就不要。
NOISE = (
    "扫码", "下载客户端", "关注我们", "版权声明", "转载", "责任编辑", "广告",
    "登录", "注册", "分享到", "收藏", "评论区", "阅读原文", "免责声明",
    "本文来自", "投稿", "举报", "京ICP", "ICP备", "增值电信", "违法和不良",
    "特别声明", "未经授权", "点击查看", "查看更多", "相关阅读", "热门推荐",
    "以上内容", "编辑：", "来源：", "校对：", "排版：", "题图",
    # 站点文末推广语。实测混进 4 篇，会污染「跨篇短语复现」这项指标。
    "不定期挑选", "主张分享", "写作社区", "Matrix 是",
)

#: 只保留讲机制的正文段落：太短的、纯标题的都不要。
MIN_PARA_CJK = 40


@dataclass
class RealCase:
    case_id: str
    material: str
    key_items: tuple[str, ...] = ()
    open_gaps: tuple[str, ...] = ()
    note: str = ""
    source_url: str = ""
    fetched_at: str = ""
    site: str = ""
    title: str = ""


def fetch(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        ctype = r.headers.get("Content-Type", "")
    encs: list[str] = []
    m = re.search(r"charset=([\w-]+)", ctype, re.I)
    if m:
        encs.append(m.group(1))
    encs += ["utf-8", "gb18030"]
    for enc in encs:
        try:
            text = raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        if len(re.findall(r"[\u4e00-\u9fff]", text)) > 50:
            return text
    return raw.decode("utf-8", errors="replace")


def strip_html(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|nav|footer|header|aside)[^>]*>.*?</\1>", "", html)
    html = re.sub(r"(?i)<br\s*/?>", "\n", html)
    html = re.sub(r"(?i)</(p|div|li|h\d|section|article|blockquote)>", "\n", html)
    html = re.sub(r"<[^>]+>", "", html)
    for a, b in (
        ("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"),
        ("&quot;", '"'), ("&#39;", "'"), ("&ldquo;", "“"), ("&rdquo;", "”"),
        ("&mdash;", "—"), ("&hellip;", "…"),
    ):
        html = html.replace(a, b)
    return "\n".join(ln.strip() for ln in html.splitlines() if ln.strip())


def is_clean(p: str) -> bool:
    if any(n in p for n in NOISE):
        return False
    cjk = len(re.findall(r"[\u4e00-\u9fff]", p))
    if cjk < MIN_PARA_CJK:
        return False
    # 英文/数字占太高说明是参数表，不是散文
    return cjk / max(1, len(p)) >= 0.5


def paragraphs(html: str) -> list[str]:
    return [p for p in strip_html(html).splitlines() if is_clean(p)]


def article_links(index_html: str, index_url: str, pat: str, limit: int) -> list[str]:
    out: list[str] = []
    for m in re.finditer(r'<a[^>]+href="([^"]+)"', index_html):
        href = m.group(1)
        if not re.search(pat, href):
            continue
        full = urllib.parse.urljoin(index_url, href)
        if full not in out:
            out.append(full)
        if len(out) >= limit:
            break
    return out


def title_of(html: str) -> str:
    m = re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
    if not m:
        return ""
    return re.sub(r"\s*[-|_—].*$", "", m.group(1).strip())[:60]


def build_case(url: str, paras: list[str], site: str, title: str) -> RealCase | None:
    body = "\n".join(paras)
    if len(re.findall(r"[\u4e00-\u9fff]", body)) < 400:
        return None
    cid = "real-" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:8]
    return RealCase(
        case_id=cid,
        material=body,
        key_items=(),  # 真散文没有人工标注，不伪造
        open_gaps=(),
        note=f"真实网页正文，未改写措辞。来源站点 {site}。无人工标注关键项。",
        source_url=url,
        fetched_at=datetime.now(UTC).isoformat(timespec="seconds"),
        site=site,
        title=title,
    )


SOURCES: list[tuple[str, str, str, int]] = [
    # (站点名, 列表页, 文章 URL 正则, 目标篇数)
    ("少数派", "https://sspai.com/", r"/post/\d+", 6),
    ("IT之家", "https://www.ithome.com/", r"/\d+/\d+/\d+\.htm", 6),
    ("界面新闻", "https://www.jiemian.com/", r"/article/\d+\.html", 5),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/cases_real.jsonl")
    ap.add_argument("--max-per-site", type=int, default=6)
    ap.add_argument("--sleep", type=float, default=1.5, help="每篇之间等多久，别打人家服务器")
    args = ap.parse_args()

    cases: list[RealCase] = []
    for site, index, pat, limit in SOURCES:
        want = min(limit, args.max_per_site)
        print(f"\n[{site}] 列表页 {index}")
        try:
            index_html = fetch(index)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            print(f"  列表页失败：{type(e).__name__} {e}")
            continue
        links = article_links(index_html, index, pat, want * 4)
        print(f"  候选 {len(links)} 条，目标 {want} 篇")

        got = 0
        for link in links:
            if got >= want:
                break
            try:
                html = fetch(link)
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                print(f"    跳过（{type(e).__name__}）：{link[:70]}")
                continue
            case = build_case(link, paragraphs(html), site, title_of(html))
            if case is None:
                continue
            cases.append(case)
            got += 1
            n = len(re.findall(r"[\u4e00-\u9fff]", case.material))
            print(f"    OK {n:5d} 汉字  {case.title[:40]}")
            time.sleep(args.sleep)

        if got == 0:
            print("  一篇都没拿到")

    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as f:
        for c in cases:
            f.write(json.dumps(asdict(c) | {"key_items": list(c.key_items),
                                            "open_gaps": list(c.open_gaps)},
                               ensure_ascii=False) + "\n")

    total = sum(len(re.findall(r"[\u4e00-\u9fff]", c.material)) for c in cases)
    print(f"\n共 {len(cases)} 篇，{total} 汉字 -> {out}")
    if len(cases) < 10:
        print("警告：篇数偏少，结论的统计意义有限")


if __name__ == "__main__":
    main()
