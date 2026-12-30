# Noctis

B 站建议类评论分析与数据真实性验证工具，配套初步分析报告。仅依赖 Python 标准库。

## 文件清单

| 文件 | 原文件名 | 说明 |
| --- | --- | --- |
| `bili_suggestion_filter.py` | 分类器代码.py | 从评论数据（JSON/CSV）中筛选建议类评论，归类视频风格并计算爆款潜力评分 |
| `data_authenticity_validator.py` | 数据真实性验证器.py | 从结构、来源、用户、时间、内容、点赞六个维度评估评论数据可信度，识别疑似伪造数据 |
| `report/B站建议类评论分析报告.docx` | B站建议类评论分析报告.docx | 初步分析报告 |

## 用法

两个脚本都接受 `--input`（JSON/CSV）与 `--outdir`（输出目录）参数，无需第三方库。

```bash
# 筛选建议类评论并输出风格排行
python bili_suggestion_filter.py --input suggestions_partial.json --outdir output

# 验证评论数据真实性
python data_authenticity_validator.py --input suggestions_300.json --outdir output
```

输出：

- `bili_suggestion_filter.py` → `suggestions_style.csv`（建议明细 + 爆款潜力）、`style_summary.csv`（风格潜力排行）
- `data_authenticity_validator.py` → `authenticity_result.csv`（逐条可信度分与判定）

所有规则词表与评分权重集中在各脚本顶部的「可配置区」，可直接改参数复用。
