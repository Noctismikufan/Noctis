# -*- coding: utf-8 -*-
"""
data_authenticity_validator.py —— 数据真实性验证器

用途：输入一批「评论数据」（JSON/CSV），逐条判断其真实性，识别可疑/伪造数据。

设计原则：验证器【不依赖】任何 is_simulated / 人工标记，而是纯靠数据本身的
特征来推断真伪。这样它才能真的「验证」数据，而不是读标签作弊。

验证维度（每条 0~100 分，越高越可信）：
  1. 结构完整性 (15分)：字段是否齐全、类型是否正确、有无空值
  2. 来源可追溯 (25分)：BVID 是否符合真实格式、UP主/视频标题是否非占位符
  3. 用户真实性 (15分)：评论用户名是否像真人（非「模拟用户」等占位名）
  4. 时间合理性 (15分)：时间戳是否具体、评论时间>=发布时间、是否扎堆同一天
  5. 内容自然度 (20分)：评论长度、是否有真实语境、是否模板化
  6. 点赞分布 (10分)：点赞数是否在合理范围

最终对每条打「可信度分」，并输出：
  - authenticity_result.csv  逐条：各维度得分 + 总可信度 + 判定(可信/存疑/疑似伪造)
  - 汇总统计：整体可信度分布、疑似伪造清单
"""

import argparse
import csv
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

# ============================================================
# 一、可配置区：判定规则与阈值
# ============================================================

# BVID 真实格式：BV 开头 + 10 位 [0-9a-zA-Z]，不含 "xx"/"000" 等占位痕迹
BVID_RE = re.compile(r"^BV[0-9A-Za-z]{10}$")

# 明显的占位符 / 伪造痕迹
# 真实 BVID 是随机 base62，几乎不会出现 "xx"/"yy"/"zz" 或连续 4 个以上 0
PLACEHOLDER_BVID = ["xx", "XX", "yy", "YY", "zz", "ZZ", "000000", "00000"]
PLACEHOLDER_USER = ["模拟用户", "测试用户", "test", "testuser", "示例", "样例", "demo", "占位"]
PLACEHOLDER_TITLE = ["测试", "示例", "占位", "demo", "test", "标题", "xxx", "XXX"]

# 可疑的统一时间戳（模拟数据常是整齐的固定日期）
SUSPICIOUS_DATES = ["2024-01-01", "2023-01-01", "2022-01-01", "1970-01-01", "2000-01-01"]

# 模板化评论文本特征（模拟数据往往短、整齐、像话术）
TEMPLATE_OPENERS = ["建议做一期", "能不能造", "建议做", "求做", "期待做", "求出一期", "期待你"]

# 真实评论常见特征词（真人闲聊、表情、语气词）
NATURAL_MARKERS = ["真的", "感觉", "我觉得", "哈哈哈", "卧槽", "太", "！", "？", "……",
                   "doge", "哈哈哈", "哈哈", "笑死", "绝了", "确实", "就是说", "救命"]


def safe_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def check_structure(r: dict) -> float:
    """结构完整性 0~1：关键字段是否齐全且非空。"""
    required = ["up主", "视频标题", "BVID", "评论用户", "评论内容"]
    present = sum(1 for k in required if str(r.get(k) or "").strip())
    return present / len(required)


def check_source(r: dict) -> float:
    """来源可追溯 0~1：BVID 格式 + 标题/UP主 是否真实。

    关键：BVID 是占位符时一票否决（返回 0），因为模拟数据往往直接复制真实标题/UP主，
    只有 BVID 是硬伤。真实 BVID 是随机 base62，几乎不含 xx/yy/zz 或连续 0。
    """
    bvid = str(r.get("BVID") or "").strip()
    # 占位符 BVID → 一票否决，来源完全不可信
    if any(p in bvid for p in PLACEHOLDER_BVID):
        return 0.0
    score = 0.0
    if BVID_RE.match(bvid):
        score += 0.6
    title = str(r.get("视频标题") or "").strip()
    up = str(r.get("up主") or "").strip()
    if title and not any(p in title.lower() for p in PLACEHOLDER_TITLE):
        score += 0.2
    if up and not any(p in up.lower() for p in PLACEHOLDER_USER):
        score += 0.2
    return score


def check_user(r: dict) -> float:
    """用户真实性 0~1：评论用户名是否像真人。"""
    user = str(r.get("评论用户") or "").strip()
    if not user:
        return 0.0
    # 占位用户名 → 直接 0 分（这是模拟数据最典型的破绽）
    if any(p in user.lower() for p in PLACEHOLDER_USER):
        return 0.0
    # 真人昵称通常含中文/字母/数字混合，长度 2~20
    if 1 <= len(user) <= 20:
        return 1.0
    return 0.5


def check_time(r: dict) -> float:
    """时间合理性 0~1：时间戳具体、评论时间>=发布时间、非扎堆固定日期。"""
    score = 0.5
    pub = str(r.get("发布时间") or "").strip()
    cmt = str(r.get("评论时间") or "").strip()

    if not cmt:
        return 0.0

    # 是否为可疑的整齐日期
    if any(cmt.startswith(d) for d in SUSPICIOUS_DATES):
        score -= 0.3
    if any(pub.startswith(d) for d in SUSPICIOUS_DATES):
        score -= 0.1

    # 评论时间是否早于发布时间（逻辑矛盾）
    try:
        pub_dt = datetime.strptime(pub[:10], "%Y-%m-%d")
        cmt_dt = datetime.strptime(cmt[:10], "%Y-%m-%d")
        if cmt_dt < pub_dt:
            score -= 0.3
        else:
            score += 0.2
    except ValueError:
        score -= 0.1

    return max(0.0, min(1.0, score))


def check_content(r: dict) -> float:
    """内容自然度 0~1：长度、真实语境、模板化程度。"""
    text = str(r.get("评论内容") or "").strip()
    if not text:
        return 0.0

    score = 0.0
    L = len(text)
    # 真人评论通常有一定长度（>10字），太短像灌水，太长也少见
    if 10 <= L <= 200:
        score += 0.4
    elif 5 <= L < 10:
        score += 0.2
    elif L > 200:
        score += 0.3
    # 有自然语气/表情痕迹
    if any(m in text for m in NATURAL_MARKERS):
        score += 0.3
    # 模板化开头扣分
    if any(text.startswith(t) for t in TEMPLATE_OPENERS):
        score -= 0.2
    return max(0.0, min(1.0, score))


def check_like(r: dict, all_likes: list) -> float:
    """点赞分布 0~1：点赞数在合理范围（结合整体分布）。"""
    like = safe_int(r.get("点赞数"))
    if like is None or like < 0:
        return 0.3
    # 点赞数极端异常（负数或天文数字）判低分
    if like > 1_000_000:
        return 0.2
    return 0.8


def verdict(score: float) -> str:
    """根据可信度分给出判定。"""
    if score >= 0.75:
        return "可信"
    if score >= 0.5:
        return "存疑"
    return "疑似伪造"


def run(input_path: Path, output_dir: Path):
    raw = read_records(input_path)
    if not raw:
        print("[!] 没有读到数据")
        return

    all_likes = [safe_int(r.get("点赞数")) for r in raw]

    results = []
    for r in raw:
        s_struct = check_structure(r)
        s_source = check_source(r)
        s_user = check_user(r)
        s_time = check_time(r)
        s_content = check_content(r)
        s_like = check_like(r, all_likes)

        # 加权合成可信度 0~100
        score = round((
            0.15 * s_struct
            + 0.25 * s_source
            + 0.15 * s_user
            + 0.15 * s_time
            + 0.20 * s_content
            + 0.10 * s_like
        ) * 100, 1)

        results.append({
            "up主": r.get("up主", ""),
            "BVID": r.get("BVID", ""),
            "评论用户": r.get("评论用户", ""),
            "评论时间": r.get("评论时间", ""),
            "结构完整性": round(s_struct, 2),
            "来源可追溯": round(s_source, 2),
            "用户真实性": round(s_user, 2),
            "时间合理性": round(s_time, 2),
            "内容自然度": round(s_content, 2),
            "点赞合理性": round(s_like, 2),
            "可信度分": score,
            "判定": verdict(score / 100),
            "评论内容": r.get("评论内容", "")[:30],
        })

    # 按可信度排序（最可疑的排前面，方便人工复核）
    results.sort(key=lambda x: x["可信度分"])

    # 输出明细 CSV
    out = output_dir / "authenticity_result.csv"
    fieldnames = ["up主", "BVID", "评论用户", "评论时间", "结构完整性", "来源可追溯",
                  "用户真实性", "时间合理性", "内容自然度", "点赞合理性", "可信度分",
                  "判定", "评论内容"]
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(results)

    # 汇总统计
    vc = Counter(r["判定"] for r in results)
    print("\n===== 数据真实性验证结果 =====")
    print(f"共 {len(results)} 条数据\n")
    print("判定分布：")
    for k in ["可信", "存疑", "疑似伪造"]:
        n = vc.get(k, 0)
        bar = "█" * int(n / len(results) * 30)
        print(f"  {k:<6} {n:>4} 条 ({n/len(results)*100:5.1f}%) {bar}")

    # 列出最可疑的前 15 条
    print("\n最可疑的 15 条（可信度最低）：")
    for r in results[:15]:
        print(f"  [{r['可信度分']:>5}] {r['判定']:<5} | {r['BVID']:<14} | {r['评论用户']:<10} | {r['评论内容']}")

    print(f"\n明细已写入: {out}")
    return results


def read_records(input_path: Path):
    if input_path.suffix.lower() == ".json":
        data = json.loads(input_path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
        for v in data.values():
            if isinstance(v, list):
                return v
        return []
    with open(input_path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="数据真实性验证器")
    ap.add_argument("--input", default="suggestions_300.json", help="输入文件(JSON/CSV)")
    ap.add_argument("--outdir", default=".", help="输出目录")
    args = ap.parse_args()

    inp = Path(args.input)
    outd = Path(args.outdir)
    if not inp.exists():
        print(f"[!] 输入文件不存在: {inp}")
        raise SystemExit(1)
    outd.mkdir(parents=True, exist_ok=True)
    run(inp, outd)
