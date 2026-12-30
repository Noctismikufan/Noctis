# -*- coding: utf-8 -*-
"""
bili_suggestion_filter.py —— 爆款视频风格 · 评论建议筛选器

功能：输入一批 B 站评论（JSON/CSV），自动完成四步：
  1. 去噪：剔除抽奖互动、官方回复、纯夸赞/纯吐槽等非建议内容
  2. 识别「建议类」评论：指向 up 主未来视频方向的建议
  3. 风格归类：把建议映射到若干「视频风格/题材方向」标签
  4. 爆款潜力评分：基于建议具体度 + 可执行度 + 同类集中度(热度) + 点赞数
最终输出：
  - suggestions_style.csv   每条建议 + 风格标签 + 爆款评分
  - style_summary.csv       每种风格的爆款潜力排行

设计原则：所有规则都集中在顶部常量区，便于反复调参、复用。
用法：
  python bili_suggestion_filter.py --input suggestions_partial.json
  python bili_suggestion_filter.py --input 你的.csv
"""

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

# ============================================================
# 一、可配置区：风格词典 / 信号词 / 评分权重
# ============================================================

# 视频风格 / 题材方向标签，每个标签配一组「触发词」。
# 命中越多的词，说明建议越明确地指向该方向。
STYLE_RULES = {
    "测评/开箱": ["测评", "评测", "开箱", "横评", "对比", "推荐", "种草", "值不值得买", "上手"],
    "DIY硬核制作": ["diy", "DIY", "做", "造", "制作", "做一个", "造一个", "亲手", "复刻", "自制", "改造", "动手"],
    "科技科普": ["科普", "原理", "解释", "讲解", "知识", "讲清楚", "为什么", "历史", "由来", "涨知识"],
    "教程教学": ["教程", "教学", "教", "学", "怎么做", "步骤", "入门", "手把手"],
    "剧情/世界观解读": ["剧情", "解读", "世界观", "设定", "结局", "剧情分析", "讲故事", "背景故事", "彩蛋", "隐喻"],
    "游戏实况/攻略": ["实况", "攻略", "通关", "PVE", "pve", "PVP", "打法", "boss", "BOSS", "操作", "连招", "build", "配装"],
    "整活/综艺效果": ["整活", "综艺", "节目效果", "搞笑", "整蛊", "挑战", "接龙", "投票", "联动", "互动"],
    "实用向/接地气": ["实用", "接地气", "生活", "日常", "省钱", "性价比", "大众化", "普通人", "能用上"],
    "硬核/极客": ["硬核", "极客", "工程", "参数", "性能", "精度", "数据", "严谨", "专业", "深度"],
    "情怀/故事叙事": ["情怀", "故事", "叙事", "感人", "梦想", "坚持", "陪伴", "浪漫", "初心"],
    "实景/实物拍摄": ["实景", "实物", "实拍", "特效", "运镜", "拍摄", "画面", "镜头", "灯光"],
}

# 建议信号词：评论里出现这些词，才可能算「建议」。
# 分「强信号」（几乎必是建议）和「弱信号」（需配合方向词）。
STRONG_SIGNALS = [
    "建议", "希望", "能不能", "可以试试", "要不要", "求", "出一期", "做一期", "来一期",
    "搞一个", "想看", "期待", "下次", "下一期", "试试", "换成", "改成", "多拍", "多放",
    "恢复", "回归", "出个", "做个", "强烈建议", "考虑", "不妨", "不如",
]
WEAK_SIGNALS = ["应该", "最好", "不要", "别", "要", "加", "加装", "设计", "让", "请", "期待你"]

# 明确剔除（非建议：抽奖互动 / 官方回复 / 纯评价）
EXCLUDE_PATTERNS = [
    "中奖", "开奖", "抽奖", "恭喜", "感谢所有参与", "已填写", "期待ing", "期待中奖",
    "希望中", "希望能中", "希望可以中", "希望我中", "求中", "送我", "送1000万",
    "应聘", "招聘", "欢迎来到", "欢迎大家", "详情见", "官方", "赞助", "支持本期",
    "感谢", "三连", "投币", "一键三连",
]

# 「讨论/评价」信号：这些是观众在表达自己的看法、争议、提问，而非建议 up 主未来做什么。
# 命中这些且没有强祈使信号时，判定为非建议。
DISCUSS_SIGNALS = [
    "我觉得", "我对于", "我有不一样", "我认为", "照这么说", "照这么理解", "在我看来",
    "我的理解", "我倒是觉得", "有没有人", "不懂就问", "求想问", "想问几个", "有个疑问",
    "有个问题", "怎么解释", "这是不是", "是不是说明", "所以最后", "这游戏", "这个游戏",
    "看完", "看完了", "没玩过", "没了解过", "云玩家", "设定集", "对于作者", "对于这个",
    "讲得好", "讲的很好", "解读得", "解读的", "其实最后", "其实我", "我感觉", "我个人",
    "最后会不会", "我在这里给个方向", "我在这里给", "有几处理解", "对于作者的解读",
    "大家好啊", "今天该大家", "我猜有人想看", "联想之前", "难道是把", "有没有可能",
]

# 爆款潜力评分权重（总和用于归一化，可调）
WEIGHTS = {
    "specific": 0.30,   # 具体度：有没有给出可落地的具体对象/动作
    "actionable": 0.25,  # 可执行度：up 主能不能据此直接做一期
    "heat": 0.30,        # 同类集中度：同样建议出现的人多不多（热度）
    "like": 0.15,        # 点赞数：该评论被认可程度
}

# 具体度信号：出现这些词说明建议很具体（提到了明确对象/题材）
SPECIFIC_SIGNALS = [
    "做一个", "造一个", "出一期", "做一期", "光刻机", "垃圾桶", "计时器", "教程",
    "原子之心", "求生之路", "PVE", "pve", "测评", "硬核", "科普", "实景",
    "回归", "恢复", "简洁", "剧情", "世界观", "攻略", "整活",
]


# ============================================================
# 二、核心逻辑
# ============================================================

def clean_text(text: str) -> str:
    """去掉表情占位符 [xxx]、@、链接等噪音，便于匹配。"""
    t = re.sub(r"\[[^\]]*\]", "", text or "")      # 去掉 [热词系列_xx] 这类
    t = re.sub(r"https?://\S+", "", t)              # 去链接
    t = re.sub(r"\s+", " ", t).strip()
    return t


def is_noise(text: str) -> bool:
    """判断是否属于「非建议噪音」（抽奖/官方/纯夸赞）。"""
    return any(k in text for k in EXCLUDE_PATTERNS)


def is_suggestion(text: str) -> bool:
    """
    判断一条评论是否属于「对 up 主未来视频方向的建议」。
    规则：
      1. 强信号词命中 → 建议（但仍排除纯讨论句）。
      2. 弱信号词 + 方向词 → 建议。
      3. 出现「讨论/评价」信号且无强祈使词 → 判为非建议（观众在表达看法，不是建议）。
    """
    t = text
    if len(t) < 4 or len(t) > 600:
        return False

    has_strong = any(k in t for k in STRONG_SIGNALS)
    has_discuss = any(k in t for k in DISCUSS_SIGNALS)

    # 讨论句 + 无强信号 → 剔除（观众在聊看法，不是提建议）
    if has_discuss and not has_strong:
        return False

    # 强信号直接命中
    if has_strong:
        return True

    # 弱信号需要配合「方向性」表达（风格触发词）
    if any(k in t for k in WEAK_SIGNALS):
        return any(k in t for _rule_words in STYLE_RULES.values() for k in _rule_words)
    return False


def classify_styles(text: str):
    """把建议归类到一个或多个风格标签，返回 [(标签, 命中词数)]，按命中数排序。"""
    scored = []
    for style, words in STYLE_RULES.items():
        hits = sum(1 for w in words if w.lower() in text.lower())
        if hits > 0:
            scored.append((style, hits))
    scored.sort(key=lambda x: -x[1])
    return scored


def specificity_score(text: str) -> float:
    """具体度 0~1：含具体对象/动作词越多，越具体。"""
    hits = sum(1 for k in SPECIFIC_SIGNALS if k in text)
    return min(1.0, hits / 2.0)


def actionable_score(text: str) -> float:
    """可执行度 0~1：是否祈使/期望句式，up 主能否直接照做。"""
    t = text
    if any(k in t for k in ["能不能", "可以做", "出一个", "做一期", "来一期", "试试", "建议", "求", "造一个", "做一个", "出个", "做个"]):
        return 0.9
    if any(k in t for k in ["希望", "想看", "期待", "恢复", "回归", "下次", "下一期"]):
        return 0.7
    if any(k in t for k in ["应该", "最好", "要", "别", "不要"]):
        return 0.4
    return 0.3


def normalize(v, vmin, vmax):
    """把数值归一化到 0~1。"""
    if vmax == vmin:
        return 0.5
    return (v - vmin) / (vmax - vmin)


def run(input_path: Path, output_dir: Path):
    """主流程：读数据 → 筛选 → 归类 → 评分 → 输出。"""
    # 1. 读取数据
    raw = read_records(input_path)

    # 2. 筛选 + 归类 + 打分
    suggestions = []
    style_counter = Counter()          # 每个风格的建议条数（用于热度）
    style_like_sum = defaultdict(int)  # 每个风格的点赞总和

    for r in raw:
        text = clean_text(r.get("评论内容", ""))
        if not text or is_noise(text):
            continue
        if not is_suggestion(text):
            continue
        styles = classify_styles(text)
        # 风格为空但命中强信号的，归入「泛建议/其他」
        if not styles:
            styles = [("其他/泛建议", 1)]

        like = int(r.get("点赞数") or 0)
        suggestions.append({
            "up主": r.get("up主", ""),
            "视频标题": r.get("视频标题", ""),
            "BVID": r.get("BVID", ""),
            "评论时间": r.get("评论时间", ""),
            "点赞数": like,
            "评论内容": r.get("评论内容", ""),
            "主风格": styles[0][0],
            "全部风格": "/".join(s for s, _ in styles),
            "具体度": round(specificity_score(text), 2),
            "可执行度": round(actionable_score(text), 2),
        })
        style_counter[styles[0][0]] += 1
        style_like_sum[styles[0][0]] += like

    if not suggestions:
        print("[!] 没有筛选出任何建议类评论，请检查输入数据或放宽规则。")
        return

    # 3. 计算热度（同类集中度）并归一化
    max_cnt = max(style_counter.values())
    like_values = [s["点赞数"] for s in suggestions]
    like_min, like_max = min(like_values), max(like_values)

    for s in suggestions:
        heat = style_counter[s["主风格"]] / max_cnt          # 0~1 同类集中度
        like_n = normalize(s["点赞数"], like_min, like_max)   # 0~1 点赞
        # 爆款潜力 = 加权
        s["热度"] = round(heat, 2)
        s["爆款潜力"] = round(
            WEIGHTS["specific"] * s["具体度"]
            + WEIGHTS["actionable"] * s["可执行度"]
            + WEIGHTS["heat"] * heat
            + WEIGHTS["like"] * like_n, 3)

    suggestions.sort(key=lambda x: -x["爆款潜力"])

    # 4. 输出明细 CSV
    out_csv = output_dir / "suggestions_style.csv"
    fieldnames = ["up主", "视频标题", "BVID", "评论时间", "点赞数",
                  "主风格", "全部风格", "具体度", "可执行度", "热度", "爆款潜力", "评论内容"]
    with open(out_csv, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(suggestions)

    # 5. 输出风格汇总 CSV（爆款潜力排行）
    style_rows = []
    for style, cnt in style_counter.most_common():
        style_sugs = [s for s in suggestions if s["主风格"] == style]
        avg_potential = sum(s["爆款潜力"] for s in style_sugs) / len(style_sugs)
        total_like = style_like_sum[style]
        style_rows.append({
            "视频风格": style,
            "建议条数": cnt,
            "占比%": round(cnt / len(suggestions) * 100, 1),
            "平均爆款潜力": round(avg_potential, 3),
            "点赞总和": total_like,
        })
    style_rows.sort(key=lambda x: (-x["平均爆款潜力"], -x["建议条数"]))
    out_summary = output_dir / "style_summary.csv"
    with open(out_summary, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["视频风格", "建议条数", "占比%", "平均爆款潜力", "点赞总和"])
        w.writeheader()
        w.writerows(style_rows)

    # 6. 打印汇总
    print(f"\n===== 筛选结果 =====")
    print(f"输入评论 {len(raw)} 条 -> 筛出建议类 {len(suggestions)} 条\n")
    print("爆款潜力 TOP 风格：")
    for r in style_rows[:8]:
        bar = "█" * int(r["平均爆款潜力"] * 20)
        print(f"  {r['视频风格']:<10} 建议{r['建议条数']:>3}条({r['占比%']:>4}%)  爆款潜力 {r['平均爆款潜力']:.2f} {bar}")
    print(f"\n明细已写入: {out_csv}")
    print(f"汇总已写入: {out_summary}")
    return suggestions, style_rows


def read_records(input_path: Path):
    """读取 JSON 或 CSV，统一成 dict 列表。"""
    if input_path.suffix.lower() == ".json":
        data = json.loads(input_path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
        # 兼容 {"data": [...]}
        for v in data.values():
            if isinstance(v, list):
                return v
        return []
    else:
        with open(input_path, encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="爆款视频风格评论建议筛选器")
    ap.add_argument("--input", default="suggestions_partial.json", help="输入文件(JSON/CSV)")
    ap.add_argument("--outdir", default=".", help="输出目录")
    args = ap.parse_args()

    inp = Path(args.input)
    outd = Path(args.outdir)
    if not inp.exists():
        print(f"[!] 输入文件不存在: {inp}")
        raise SystemExit(1)
    outd.mkdir(parents=True, exist_ok=True)
    run(inp, outd)
