# Commit 声称与代码落点规则

## commit-claims-code-anchor

commit message / spec AC 的每句技术声称都必须有代码落点：

1. commit 前逐条核对：spec AC → 代码（grep 函数名 / 常量 / 行为路径）。
2. 声称的常量 / 函数名必须真实存在于代码，如 `AI_SUMMARY_WHISPER_MAX_SECONDS`、`_probe_duration`。
3. reviewer 独立 grep 验证 commit message 声称，不读 builder 报告。
4. 自检：对 message 中每个反引号技术符号 grep 本次改动代码；找不到 = 不 commit，先补代码或改 message。

反模式：commit message 写“实现 900s fail-fast”但代码无引用。
