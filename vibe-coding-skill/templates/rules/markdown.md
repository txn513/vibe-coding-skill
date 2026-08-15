# Markdown 文档规则

## frontmatter-trap

写 `.agents/` 下 markdown（spec / intent / plan / evidence / review / retro）时，正文中禁止使用独立成行的裸 `---`：

- frontmatter 解析器会把正文 `---` 当成元数据结束，导致后续内容被吞或解析错乱。
- 改用 `***`、标题分隔，或 `---` 前后加非空文字。
- 自检：`grep -n '^---$' .agents/**/*.md` 除文件首尾 frontmatter 外不应出现。
