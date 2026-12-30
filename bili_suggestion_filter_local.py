"""B站评论「建议类」筛选 + 视频风格归类 + 爆款潜力评分（可复用工具）。

设计：句子级识别「指向 UP 主 / 未来视频动作」的建议，避免把长篇历史讨论误判为建议。
用法：
  python bili_suggestion_filter.py --input xiaoyuehan_comments.json
  python bili_suggestion_filter.py --input xxx.csv
"""
import argparse
import csv
import html
import json
import os
import re
from collections import Counter

# ============ 可配置规则区 ============
UP_WORDS = r"(?:可汗|耗子|约翰|鸽宗|通辽|up主|UP主|up|UP|你|您|博主|作者)"
ACTION = r"(?:出|做|讲|更|拍|补|开|录|搞|聊|盘点|科普|介绍|分析|整理|剪|加|改|换|检查|休息|放缓|检修)"

# 强建议句式（句子级）
PAT_UP_REQUEST = re.compile(
    rf"(?:{UP_WORDS}.{{0,8}}(?:能不能|可不可以|可以|能否|可否|不如|不妨|试试|要是能|求|麻烦|请|抽空|有空|帮忙)"
    rf"|(?:能不能|可不可以|可以|能否|可否|不如|不妨|求|希望|期待|想看|盼|建议).{{0,8}}{UP_WORDS})"
    rf".{{0,16}}{ACTION}"
)
PAT_EXPLICIT_TOPIC = re.compile(
    r"(?:(?:能|可以|能否|能不能|求|希望|想看|期待|盼望|建议|麻烦|请|不妨|不如)"
    r".{0,6}(?:出一期|做一期|做几期|来一期|更一期|补一期|出个|做个|讲一讲|讲讲|讲一下"
    r"|聊聊|盘点|科普一下|介绍一下|分析一下|开个系列|开一档|继续出|继续更|催更)"
    r"|(?:继续出一期|继续更一期|再来一期|催更[「\"'《]?[^，。]{2,})"
    r")"
)
PAT_NEXT_EPISODE = re.compile(r"(?:下一期|下下期|接下来|新系列|下期).{0,12}(?:讲|更|出|做|聊|拍|开)")
PAT_SUGGEST_NOUN = re.compile(
    rf"(?:我的|一点|一个小|有个|提个|给个|发个)?建议.{{0,14}}(?:是|做|出|讲|拍|开|加|改|换|更|补|希望|{UP_WORDS})"
)
PAT_PRODUCTION = re.compile(
    r"(?:捉个虫|勘误|纠错|口误|念错|写错|说错|字幕|杂音|录音设备|室内装修|插头|检修"
    r"|劳逸结合|多休息|放缓|注意身体|保护嗓子|检查一下|换个标题|换个封面|加个字幕|把.{0,12}删掉|希望.{0,12}删掉)"
)

# 反制：非指向 UP 的建议/讨论/抽奖
PAT_NOISE = re.compile(
    r"(?:抽奖|中奖|福利|礼物|红包|转发抽|给我送|希望能中|希望我得到|粉丝群|充电专属|拍成电影|版权卖"
    r"|拖更战术|四面楚鸽|长鸽当哭|可鸽可泣|如果我们市有一个|派一员秒更|做个演讲"
    r"|按摩仪|催更业绩|第一甲方|金主催更|我来催更|献上一计|承包商|转自知乎|钢四联机|加强波兰"
    r"|饥饿营销|组合拳|回旋镖|婚姻法|退伍老兵的建议|销量就拜托|月底给大家加更|花店玫瑰|名字写错谁"
    r"|鸽子鸽子来|家传兵书|小胡子养成|补档|催更成|又来催更|下次再来催|准备下一期的更新)"
)
PAT_AUDIENCE_ADVICE = re.compile(r"(?:建议所有|建议各位|建议大家(?:看|开|别|多|都)|建议观众|建议孩子们|建议同学|希望我们大家|希望各位|希望大家)")
PAT_THIRD_PARTY = re.compile(r"(?:对.{0,8}的建议|给.{0,8}提建议|我给.{0,8}建议|向.{0,8}建议|提供过.{0,12}建议|技术建议)")
PAT_PAST_NARRATIVE = re.compile(r"(?:可以说.{0,10}可汗|可汗.{0,10}(?:用一期|已经|曾经|讲过|做过|出过|分析了)|我记得|当时|后来|回忆)")
PAT_QUESTION_ONLY = re.compile(r"(?:想问一下|想问下|请问|是不是真的|有谁知道|求科普|这是什么|为啥|为什么)")

# 视频风格词典（按小约翰可汗内容体系 + 通用风格扩展）
STYLE_RULES = [
    ("奇葩小国/国别史", r"奇葩小国|小国|国别|国家|土耳其|伊朗|希腊|埃及|布基纳法索|博茨瓦纳|乌拉圭|阿富汗|非洲|拉美|南美|中东|印度|巴尔干|英联邦|古国末裔|奥斯曼|波斯"),
    ("大案精讲/案件系列", r"大案|案件|棉花案|乌兹别克|苏联大案|案子|精讲|一案|苏共|清洗|审判|调查|克格勃|斯塔西"),
    ("硬核狠人/人物传奇", r"硬核狠人|狠人|人物|传奇|工程师|布鲁内尔|卡利尼琴科|安倍|卡特|卡马|桑卡拉|诺列加|传记|这个人|这哥们|谁.*(?:是|叫)|王室|北欧|沙皇|妖僧|福尔贝克|贺川丰彦|林弥一郎|指挥官|总统|首相|国王|皇帝|将军"),
    ("基建/工程奇迹", r"发电站|地铁|火车站|机场|高铁|基建|工程|建筑|港口|地标|桥梁|大坝|隧道|造桥"),
    ("神奇组织/机构揭秘", r"神奇组织|组织|公司|机构|部门|内阁|情报|间谍|协会|集团|银行|计划|工程|骗局"),
    ("苏联/冷战专题", r"苏联|冷战|老大哥|勋宗|苏共|斯大林|赫鲁晓夫|戈尔巴乔夫|俄罗斯|东欧|华约|铁幕|红色"),
    ("系列规划/栏目形式", r"系列|栏目|分支|续集|完结|下一期|下期|开新|做几期|合集|特辑|番外|互动|投票|点播|盘点|排期|节奏"),
    ("制作与考据改进", r"字幕|口误|念错|写错|捉个虫|勘误|纠错|杂音|录音|剪辑|配乐|BGM|镜头|封面|标题|史料|资料|素材|数据|检修|休息|放缓|身体"),
    ("近现代/战争史", r"二战|一战|战争|中东战争|赎罪日|纳赛尔|萨达特|以色列|犹太|巴勒斯坦|阿根廷|智利|阿连德|革命|政变"),
    ("中国史/本土议题", r"中国|明朝|李自成|清朝|民国|洛阳|福王|古代|王朝|历史唯物|近代史"),
    ("游戏剧情/设定解读", r"剧情|设定|解读|黑神话|艾尔登|蔑视|逃生|Undertale|BOSS|世界观|结局|角色|游戏|怪物|神话|设定集"),
    ("游戏测评/攻略实况", r"测评|试玩|攻略|通关|上手|体验|实况|玩法|难度|实机|DLC|mod|MOD|恐怖游戏"),
]


def split_sentences(text):
    return [s.strip() for s in re.split(r"[。！？!?；;\n]+", text or "") if s.strip()]


def is_suggestion(text):
    """返回 (是否建议, 命中依据)。"""
    if PAT_NOISE.search(text):
        return False, "noise"
    sents = split_sentences(text)
    for s in sents:
        if PAT_AUDIENCE_ADVICE.search(s) or PAT_THIRD_PARTY.search(s) or PAT_PAST_NARRATIVE.search(s):
            continue
        if PAT_UP_REQUEST.search(s):
            return True, "up_request"
        if PAT_EXPLICIT_TOPIC.search(s):
            return True, "explicit_topic"
        if PAT_NEXT_EPISODE.search(s):
            return True, "next_episode"
        if PAT_SUGGEST_NOUN.search(s) and not PAT_AUDIENCE_ADVICE.search(s):
            return True, "suggest_noun"
        if PAT_PRODUCTION.search(s):
            return True, "production"
    return False, ""


def classify_style(text, hit=""):
    if hit == "production":
        return "制作与考据改进"
    scores = {}
    for name, pattern in STYLE_RULES:
        if name == "制作与考据改进":
            continue
        hits = len(re.findall(pattern, text))
        if hits:
            scores[name] = hits
    if not scores and re.search(STYLE_RULES[6][1], text):
        return "制作与考据改进"
    if not scores:
        return "其他/泛建议"
    return max(scores.items(), key=lambda x: x[1])[0]


def score_potential(sug, all_sugs):
    """爆款潜力 = 0.30×具体度 + 0.25×可执行度 + 0.30×同类集中度 + 0.15×点赞归一。"""
    text = sug["content"]
    # 具体度：含具体人名/地名/事件名/系列名、长度适中
    specificity = 0.25
    if re.search(r"[《【「]|「[^」]{2,}」|【[^】]{2,}】|约?\d{3,4}年", text):
        specificity += 0.25
    if re.search(r"[\u4e00-\u9fa5]{2,8}(?:总统|工程师|案|系列|组织|帝国|王朝|首相|将军|国王|总理)", text):
        specificity += 0.25
    if 20 <= len(text) <= 180:
        specificity += 0.25
    elif len(text) > 400:
        specificity -= 0.15
    specificity = min(1.0, max(0.0, specificity))

    # 可执行度：明确的动作请求 + 非纯情绪/玩笑
    executability = 0.45
    if sug["hit"] in ("up_request", "explicit_topic", "next_episode"):
        executability += 0.3
    if re.search(r"(?:出一期|做一期|做几期|讲讲|讲一讲|开个|出一期关于|能不能|可以)", text):
        executability += 0.15
    if re.search(r"(?:拍成电影|卖版权|玩梗|哈哈哈|狗头|调侃)", text):
        executability -= 0.3
    executability = min(1.0, max(0.0, executability))

    # 同类集中度：该风格下建议条数 / 最多风格条数
    counts = Counter(s["style"] for s in all_sugs)
    maxc = max(counts.values()) or 1
    concentration = counts[sug["style"]] / maxc

    # 点赞归一（对数缩放）
    import math
    like_norm = min(1.0, math.log10(max(1, sug["like"]) + 1) / 4.5)

    return round(0.30 * specificity + 0.25 * executability + 0.30 * concentration + 0.15 * like_norm, 3)


def load_comments(path):
    if path.lower().endswith(".json"):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--out-prefix", default="")
    ap.add_argument("--up-name", default="小约翰可汗")
    ap.add_argument("--up-mid", default="23947287")
    args = ap.parse_args()
    base = args.out_prefix or os.path.splitext(os.path.basename(args.input))[0]
    out_dir = os.path.dirname(os.path.abspath(args.input))
    comments = load_comments(args.input)
    sugs = []
    for c in comments:
        # 排除 UP 主本人置顶/自述评论
        if str(c.get("uname", "")) in (args.up_name, "up主", "UP主") or str(c.get("mid", "")) == args.up_mid:
            continue
        text = html.unescape(re.sub(r"<[^>]+>", "", str(c.get("content", ""))))
        ok, hit = is_suggestion(text)
        if not ok:
            continue
        try:
            like = int(c.get("like", 0) or 0)
        except (TypeError, ValueError):
            like = 0
        sugs.append({
            "rpid": c.get("rpid", ""),
            "bvid": c.get("bvid", ""),
            "video_title": c.get("video_title", ""),
            "up_name": c.get("up_name", "小约翰可汗"),
            "uname": c.get("uname", ""),
            "content": text,
            "like": like,
            "hit": hit,
            "style": classify_style(text, hit),
            "is_simulated": c.get("is_simulated", False),
            "source": c.get("source", "bilibili_api"),
        })
    for s in sugs:
        s["potential"] = score_potential(s, sugs)
    sugs.sort(key=lambda x: (-x["potential"], -x["like"]))

    sug_path = os.path.join(out_dir, f"{base}_suggestions.csv")
    sum_path = os.path.join(out_dir, f"{base}_style_summary.csv")
    cols = ["potential", "style", "like", "up_name", "hit", "video_title", "bvid", "uname", "content", "is_simulated", "source"]
    with open(sug_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(sugs)

    summary = {}
    for s in sugs:
        d = summary.setdefault(s["style"], {"style": s["style"], "count": 0, "avg_potential": 0.0, "max_like": 0, "total_like": 0})
        d["count"] += 1
        d["avg_potential"] += s["potential"]
        d["max_like"] = max(d["max_like"], s["like"])
        d["total_like"] += s["like"]
    rows = sorted(summary.values(), key=lambda x: (-x["avg_potential"], -x["count"]))
    for r in rows:
        r["avg_potential"] = round(r["avg_potential"] / r["count"], 3)
    with open(sum_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["style", "count", "avg_potential", "max_like", "total_like"])
        w.writeheader()
        w.writerows(rows)

    print(f"输入 {len(comments)} 条真实评论 → 筛出 {len(sugs)} 条建议类")
    print("输出:", sug_path, sum_path)
    print("\n风格汇总（按平均爆款潜力）：")
    for r in rows:
        print(f"  {r['style']:<18} 条数={r['count']:<3} 平均潜力={r['avg_potential']:.3f} 最高赞={r['max_like']}")
    print("\nTop 15 建议：")
    for s in sugs[:15]:
        print(f"  [{s['potential']:.3f}|{s['like']:>5}|{s['style']}] {s['content'][:100].replace(chr(10),' ')}")


if __name__ == "__main__":
    main()
