# 长跑批处理协议（Long-Run Batch Protocol）

> 来源: SKILL-PROPOSAL-20261104-LONG-TEST-BATCH-RUN（2026-11-04，项目实测提炼）
> 工具: `vibe long-run split|run|validate`（`scripts/long_run_batch.py`）
> 性质: 语言无关——pytest 只是实例，任何 harness 都是「命令模板 + 汇总正则」

## 0. 一句话

**任何预期 >5 分钟（或超过工具超时）的测试 run，必须可观测**：要么在支持轮询的
后台任务里跑单命令，要么拆成 bounded batch（每批独立三件套 + 独立退出码），
用轮询看进度，汇总时**先验「跑起来了」再比失败清单**。

三条被实测验证过的失败模式，本协议逐一封死：

| 失败模式 | 实测代价 | 封死手段 |
|---|---|---|
| 整单被杀 | 30 分钟跑完只留下 16% 进度，零失败清单 | bounded batch，被杀只损失一批 |
| 假绿 | `grep FAILED` 得 0 被记成「全过」 | 判器先验 exit 数字 + 汇总行 + 无效标记 |
| 判据漂移 | 每个项目/每条管道各写一份 aggregate，判据各不相同 | 全部调同一个 judge（aggregate 即 validate 的别名） |

## 1. 拆分标准

- 文件数上限二选一取严：每批 ≤10 个文件；或按历史 log 的 `passed in Xs`
  折算每批 ≤5 分钟（时间估算依赖 harness，工具只做计数拆分）。
- 拆分输入是**显式清单**（`manifest-NN.txt`），不是 shell glob——
  「基线与新分支取交集」这类 bug 来自 glob 的隐式行为。
- 基线对比前先做清单交集：新分支多出的文件在基线不存在，直接比会假报。

## 2. 三件套（每批，缺一不可）

```
logs/batch-N.log     # 全输出重定向（工具直写文件，不过 shell 管道）
logs/batch-N.exit    # 独立退出码文件——log 尾行不可靠，被杀的 run 没有尾行
logs/batch-N.files   # 本批清单副本（复算/审计用）
```

启动命令由 `run` 代管：`vibe long-run run "<cmd> {files}" manifest-NN.txt --logs-dir logs`。
**禁止**靠「log 尾行有没有 passed」判断成败；**禁止** `cmd | tee log; echo $?`
（拿到的是 tee 的退出码——真实踩过的坑）。

超时语义：`run` 超时会在 exit 文件写 `timeout`；被硬杀则什么都写不了——
**缺失的 exit 文件就是「被杀」信号**，`validate` 据此判无效，绝不判绿。

## 3. 轮询（进度可见）

- `tail -2 logs/batch-N.log` 看百分比行；
- `ls -l logs/*.exit` 看哪些批已结束；
- **全部批结束前不做任何结论**（16% 就下结论是本轮审计的真实教训）。

有后台任务能力的 harness 也可以不拆批、单命令后台 + 轮询——但 §4 的判绿门禁
两条路都适用：**没有汇总行就没有结论**。

## 4. 汇总判据（假绿门禁，先验「跑起来了」）

`vibe long-run validate <logs_dir>` 对每批依次判定，任一不过即无效：

1. exit 文件存在且内容为纯数字（缺失=被杀，`timeout`=超时——都是无效）；
2. log 无无效标记：`no tests ran` / `INTERNALERROR` / `Traceback (most recent call last)`；
3. 汇总行正则命中 ≥1（默认 `^\d+ (passed|failed)`，`--summary-re` 可换）。

有效批才允许提取失败清单（默认 `^FAILED` 行，sort -u 后跨分支 `comm`）：

- 当前有、基线无 = 新引入（修）；
- 基线有、当前无 = 修好了；
- 两边都有 = 预存红基线（不动，或另开 spec）。

**反向探针已注册**（`GATE_PROBES: s4_long_run_fake_green`）：被杀在 16% 的输出
必须判无效、真跑过的输出必须仍有效——判器腐烂由 pytest 即 CI 兜底。

## 5. worktree 对比三查（基线侧的血泪清单）

- [ ] `.env` / 密钥文件是否拷入——缺了就是 `SystemExit: 1` 假绿；
- [ ] `.venv` 是否 symlink 到主仓；
- [ ] 基线 run 必须看到汇总行才算数——`grep` 得 0 不算数。

## 6. 并行边界

**本地批次永远串行**：本地批次共享 DB/端口/tmp 目录，并行是互踩。
并行只属于 CI matrix（runner 天然隔离）。

## 7. 定性纪律

批拆分**只用于读失败清单**。定性一个失败必须单文件重跑——
拆分可能掩盖 cross-batch 污染，批结果不是行为证据。

## 8. 计量资源共享（云端 vs 本地派活，§8 提炼）

对月配额型的共享资源（GitHub Actions 等）：

- **≤5 分钟的任务永远本地**——本地闲着也是浪费，上云纯烧配额；
- 云端**已在跑任何一单** → 新任务全部本地，不排队：排队不花钱但照样
  计费的是在途那单，第二单并行 = 双倍燃烧、总时长不变；
- 云端空闲 → 只有本地跑不动的档（>5 分钟）才上云；
- 同名 run 加 `concurrency`（`cancel-in-progress: false`，排队不杀在途）
  作**被动安全网**——主动派活规则仍是第一道防线。

## 9. 配额降级（§9 提炼：事后降级，不做预测）

配额余量**没有可读 API** 时，任何「先查余量再决定」都是假自动。用事后信号：

- run 未能启动且日志含 billing/spending limit 类关键词 → 立即转本地；
- 排队超时（如 15 分钟未开始）→ 转本地；
- 月度人工预算兜底。

**降级只换执行器，不换判据**：云端与本地必须调同一个 judge、同一份清单，
判据逐字一致。降级跑出来的红也是红，不得当成「环境问题」跳过。
云端绿同样要证据：job 图标全 ✓ 但零测试执行的假绿真实发生过——
**判绿必须看到汇总行 + 用例数 > 0**，云端本地一律如此。

## 10. 快速上手

```bash
# 1. 拆（显式清单，每批 ≤10）
vibe long-run split all-tests.txt manifest --size 10

# 2. 串行跑每批（模板含 {files}；输出直写 log，不经 shell）
for m in manifest-*.txt; do
  vibe long-run run "pytest {files} -q --tb=no -p no:cacheprovider" "$m" --logs-dir logs
done

# 3. 判（先验跑起来了，再谈失败清单）
vibe long-run validate logs    # rc 0=全有效 1=有无效批
```
