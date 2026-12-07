# HTML/ZIP 原型摄取 · 性能与易用性验证报告（2026-12-07）

> 范围：方案 31 **阶段 A（已有模块，`.html/.htm`）** 与**阶段 B（未开发模块→本轮新上线，`.zip` 原型包）** 的性能与易用性验证。
> 方法：真实开源样本（[Axure-QQMusic 高仿真原型](https://github.com/enjoy-learning-everything/Axure-QQMusic)（GitHub 公开仓库，Axure 导出的完整 HTML 包：17 个页面 + resources/data/files/images/plugins，仓库 70MB / 打包后 411 成员 / 解压 36MB）；[后台管理框架 Axure 原型模板](https://gitcode.com/open-source-toolkit/a56cb)（`.rp` 源文件包，GBK 文件名））+ 合成极限样本 + 真实库端到端。基线：pytest **728 passed**。

## 1. 性能验证

| 场景 | 样本 | 实测耗时 | 结论 |
|---|---|---|---|
| 阶段 A：真实大单页 | Axure 主界面.html（261KB，36 个脚本） | **33 ms** | ✅ 远低于体感阈值 |
| 阶段 A：超大单页（接近体积上限） | 5MB / 48 万可见字 | **1.6 s** | ✅ 线性可接受；上限生效 |
| 阶段 A：极限控件页 | 3000 控件合成页 | <5 s（测试固化 `test_perf_large_single_html_under_5s`） | ✅ |
| 阶段 B：真实子集包 | Axure 子集（31 成员 / 解压 0.53MB） | **37 ms** | ✅ |
| 阶段 B：真实全量包 | Axure 全量（411 成员 / 解压 36MB） | **56 ms** | ✅ 只读 HTML 成员、资源不落库（忽略 121 运行时 + 241 资产文件） |
| 阶段 B：多页面合成包 | 41 页原型包 | <5 s（测试固化 `test_perf_many_page_zip_under_5s`） | ✅ |
| LLM 调用规模 | 分块=页面/标题分区数（全量 Axure 2 块、紧凑包 4 块） | 紧凑包 32s、Axure 包 82s 真实 LLM 全成功 | ✅ 分块预算复用，无逐元素放大 |

安全上限（全部测试固化）：20 万节点 / 100 万可见字（单页）；5000 成员 / 解压 200MB / 单页 5MB / 页面总数 500 / 压缩比 200（包）。

## 2. 易用性验证

| 场景 | 表现 | 验证方式 |
|---|---|---|
| 上传后诊断 | 页面清单（每页标题/路径/控件/链接/可见字数/编码/SPA 标志）、入口页面、忽略的资源与运行时文件数、警告列表 | 真实库 API 实测（文档 10/11 diagnosis） |
| 错误提示（中文、可行动） | 非 ZIP →「不是有效的 ZIP 压缩包，请重新导出后上传」；无 HTML 包 → 提示「若是 Axure .rp 源文件，请先在 Axure 中『发布→生成 HTML 文件』后打包上传」；加密包 →「请导出未加密的原型包」；穿越 →「路径穿越防护」；压缩炸弹 →「疑似压缩炸弹」；成员/页面过多、超大页跳过均明确提示 | 测试固化 + 真实 `.rp` 样本实测 |
| 中文文件名 | 无 UTF-8 标志（macOS zip）与 GBK（Windows zip）两种成员名均还原为真实中文名 | `test_zip_member_name_gbk_roundtrip` + 真实 Axure 全量包 |
| 重新解析 | 生成新版本（页面源码清单随版本保留），无需重新上传 | 真实库文档 9/10/11 均实测 |
| 前端 | 类型标签「HTML 原型包」、上传 accept、reparse 白名单、支持文案 | 前端 build 通过 |

## 3. 验证中发现并修复的 3 个缺陷（真实 Axure 样本暴露）

1. **正文段落缺失证据条目（P0）**：纯正文页面（如 Axure 隐私保护页）的可见文字段不产生 evidence 条目，导致 LLM 引文无从校验、证据链系统性断裂。修复：`_flush_seg` 的每个可见文字段自身成为原子条目；回归测试 `test_html_prose_text_is_atomic_evidence`。
2. **空条目列表回退 chunk.text（P0）**：`_html` 分块把空条目列表转成 `None`，触发其余格式的 chunk.text 回退语义，绕过原子边界（合成标注可成证据）。修复：空列表≠None，HTML 家族无条目=无证据；回归测试 `test_quote_ok_in_chunk_empty_entries_never_fall_back`。
3. **Axure div 排版换行导致逐字误杀（P1 易用性）**：Axure 组件文本跨元素换行，折叠后与 LLM 引文的空白形态不一致，真实页面证据 0 条通过。修复：仅 HTML 家族在**单个原子条目内**增加"去空白"兜底匹配（跨控件拼接仍被拒，其余格式语义零变化）；回归测试 `test_quote_ok_in_chunk_whitespace_flexible_only_html_family`。

## 4. 真实库端到端（修复后重解析 + 真实 LLM 重分析）

| 文档 | 内容 | 结果 |
|---|---|---|
| 9 · leave-prototype.html | 单 HTML（阶段 A） | v3：6 条有效需求 / 13 规则 / 需求证据 8 + 规则证据 30，**越界 0** |
| 10 · selfservice.zip | 自造 3 页原型包（员工自助/请假/报销） | v2：15 条有效需求 / 24 规则 / 证据 24+18，**越界 0** |
| 11 · axure-subset.zip | **真实 Axure 导出包**（QQMusic：主界面+隐私保护页） | v2：**35 条有效需求 / 87 规则 / 证据 88+88，越界 0，待复核 0** |

*验证口径：证据 quote 必须命中最新文档版本分块的原子证据条目（与平台落库校验同函数 `_quote_ok_in_chunk`），失效（stale）资产不参与核验。*
