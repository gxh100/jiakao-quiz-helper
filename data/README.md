# data/bank.jsonl 说明

## 这是什么

`data/bank.jsonl` 是供本程序离线检索的**精简驾考科目一题库**，共 **4922 题**，每行一道题（JSONL 格式，UTF-8），大小约 5.3 MB。

字段说明见 [docs/架构与数据格式.md](../docs/架构与数据格式.md#51-题库格式databankjsonl)，主要字段：

- `uid`、`question`、`options`
- `answer_letters`、`answer_texts`、`option_type`
- `explain`、`concise_explain`、`has_image`、`chapter_names` 等

## 来源与用途

- 题库内容来自公开渠道可获取的驾考学习资料整理（原始完整导出在本地归档 `_archive/原始资料/`，未提交到仓库）。
- 收录于本仓库**仅用于个人学习、研究与离线检索演示**，方便克隆后开箱即用。
- 题目与解析的著作权归原权利人所有；**数据文件不适用根目录的 MIT 许可证**。

## 版权与删除请求

如果权利人认为本仓库收录的内容侵犯了您的权益，请通过 GitHub Issues 联系仓库维护者，我们会尽快删除相关内容。请勿将本数据用于商业再分发。

## 重建 / 替换

如不希望使用本仓库自带题库，可删除 `data/bank.jsonl`，用自己合法持有的完整题库重新生成：

```bat
python scripts/build_bank.py 你的完整题库.jsonl --output data/bank.jsonl
```

完整题库 JSONL 每行至少包含 `question`、`options`、`answer_letters`（或 `answer`）、`answer_texts`（或 `answer_text`）字段；`scripts/build_bank.py` 会裁剪为精简格式。
