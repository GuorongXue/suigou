# 随构 Suigou · 项目记忆（Claude Code 上下文）

AI 驱动的铝型材参数化设计平台：用户一句话 → 抽取参数 → 确定性生成结构 → 3D 预览 → 校验/BOM/切割清单/装配说明。Phase 0 单人开发。

## 技术栈与命令

- Vite + React + TypeScript + Three.js；`yaml` 解析知识库。
- 开发：`npm run dev`（端口 5173）
- 类型检查：`npx tsc -p tsconfig.json --noEmit`
- 回归（必须过）：`npm run golden`（知识库完整性 + Golden 用例 + 生成不变量 + 三个真实案例黄金锚点）
- AI 链路回归：`npm run m5`（需 `$env:LONGCAT_API_KEY` + `$env:NODE_TLS_REJECT_UNAUTHORIZED=0` 过公司网络）
- 生产构建：`npm run build`
- 单句诊断：`npx tsx scripts/diag.ts`（抽取→意图→生成逐环打印，同样需上面两个环境变量）

## 目录结构

- `knowledge/`：知识库 YAML（单一事实源）
  - `sections/`（截面 2020/3030/4040）、`connectors/`（角码/锚式/内置/三通/内置角槽）、`rules/`、`tests/golden.yaml`
  - `archetypes.yaml`：真实物件尺寸档位（电脑桌/置物架/衣柜/鞋柜/鱼缸架/抽屉塔）
  - `panels.yaml`（板材+固定档位）、`fasteners.yaml`（SKU 单价）
- `src/engine/`：`extract.ts`(LLM抽取) → `intent.ts`(意图→FrameSpec) → `generate.ts`(确定性生成，拓扑分派到 `topology/aluminum.ts`/`topology/shaft.ts`/`topology/panels.ts`) → `validate.ts`(校验) → `select.ts`(选型)/`golden.ts`/`assembly.ts`/`nesting.ts`
- `src/app/use-cases/`：Application 层纯函数用例（`exports.ts` 导出四件套、`intent-turn.ts` AI 对话一轮、`presets.ts` 样例预设），DTO 进出不碰 React 状态
- `src/knowledge/loader.ts`：浏览器侧知识库装载；`scripts/kb-node.ts`：Node CLI 侧（两处都要同步改）
- `src/viewer/Viewer.tsx`：Three.js 渲染
- `src/App.tsx`：工作台 UI（806 行，主组件）；子组件已提取到 `src/components/`：
  - `PartitionsConfig.tsx`：多列分区配置（三列+）
  - `CenterColumnConfig.tsx`：中柱双列配置
  - `SelectionDetail.tsx`：选中构件/连接件/板材详情浮层
  - `ResultPanel.tsx`：右侧栏结果面板（对比/校验/清单/下料/价格/装配）
  - `PanelSection.tsx`：折叠分区控件 + ParamRow + ChangeDot
  - `PartDrawing.tsx`：单件加工图

## 核心工作纪律（重要）

1. **每个改动点单独 git commit**（方便回退），提交信息用 `feat/fix/chore(scope): ...`。
2. **每项进展实时同步到 Obsidian**（不在 repo 里建 markdown）：`C:\Users\wk074\Documents\Obsidian Vault\随构\` 下 21 份文档是项目大脑。开发日志=`14-Phase0-开发日志.md`，真实案例库=`21-真实案例库.md`。
3. **改任何逻辑后必须跑** `tsc` + `npm run golden`，通过才提交。
4. `图片/`、`archive/`、`out/`、`dist/` 已 gitignore，绝不提交（含 API key 的旧会话在 archive/）。

## 已验证的硬事实（真实案例反推，勿推翻）

- **梁长公式**：梁长 = 总尺寸 − 2×柱宽 + 2×连接件修正。三个真实产品 BOM 实证（670=630+40、350=290+60、1342→1302）。
- **抽屉节距**：160~165mm（周转箱 148 + 间隙 / 490÷3）。
- **系列主连接件**：2020→内置角槽(primary)，3030→三通端面件，30系列通用→角码/锚式。
- **电脑桌语义**：纯桌 680~800（四腿全高 + 桌面凹嵌 top-inset + 底部后长撑+左右侧短撑、正面全开不挡椅子五爪（2026-08-21 用户裁决，实物双长撑是站立吧台用法） + 跨度>1200加中横梁）；带上架 1100~1800（后柱全高+前腿止于桌面+桌下仅后撑+上层浅后靠）。桌下正面永远开放。
- **mobility 三态**：fixed / leveling-feet(调平地脚) / caster(脚轮)，后两者拧入落地柱底端 M8 攻牙。
- **板材固定按板厚分档**：6mm→corner-flat，12mm→shelf-support(平嵌隐形)，15-18mm→t-nut-screw，脆性板→gasket-clamp。
- **抽屉两方案**：成品抽屉+反弹轨(家具无拉手) / 周转箱+三折轨(工具)。- **光轴体系（案例7 小推车）**：shaft-8 圆截面+cross-clamp-8 十字夹持。梁长=外尺寸全长（无−2×柱宽修正）；错层搭接（Z轨=X轨+8）；柱不落地（总高=最长光轴+13cm，caster 堆叠130）；零加工零钻孔（板搁双轨）；接线器+M10轮；EI≈2020的8.6% 仅适篮筐级轻载；workbench/分区/抽屉阻断，侧板/门/斜撑降级 warning；AI：cart 默认光轴/10kg/万向轮。
- **光轴 2.0 挂杆横轨 `hangRail`**（案例7 BOM：35cm 轨+1、十字件+2）：前柱外侧全长 X 轨（顶层下方80mm 悬挂净空，z 向外错一杆径），挂 S 钩/挂桶/毛巾；铝体系双层诚实降级（intent unsupported + generate warning）；抽取规则 18。
## Golden 黄金锚点（生成 BOM 必须与真实产品对齐，改动不能破坏）

1. 极简桌 1342×545×740 → 1302×4 / 505×3 / 740×4 + 凹嵌桌面
2. 三抽屉柜 350×400×490 → 490×4 / 340×10 / 290×4 + 3抽屉盒 + 4调平地脚
3. 光轴小推车 350×260×880 → 柱750×4(不落地) / X轨350×8 / Z轨260×8 + 十字件×32 + 接线器+M10轮×4（零加工）

## 范围红线（Phase 0）

正交框架 + 隔板 + 抽屉 + 脚轮/地脚 + 板材。无登录、无交易、无自由几何编辑。超纲需求（悬挑/曲面/人体承重椅等）诚实降级记录到 unsupported，绝不静默丢弃或编造尺寸。

## 待办（下一批）

- ~~黄金锚点①工具收纳柜 670×400×815~~ ✅ 中柱拓扑+偏置+三列类型已完整，golden 通过
- ~~LLM 数量词解析~~ ✅ "5层→5抽屉"联动已落地
- ~~顶板 top-recessed / 型材颜色 / 洞洞板 side / 预装约束~~ ✅ 全部完成
- ~~爆炸图可视化~~ ✅ 形心乘性外扩滑杆（外观/结构模式，爆炸时隐藏细节标注）
- ~~DXF 导出~~ ✅ R12 ASCII 全件号平铺（轮廓+孔位+件号标注，golden 第13节断言）
- ~~多句对话记忆~~ ✅ 10轮窗口+完整spec状态+降级历史回传
- ~~变高立柱~~ ✅ **中柱夹梁拓扑（2026-08-20 用户成本决策）**：顶底梁均通长，中柱骑底梁顶到顶梁底，长 = H−顶板厚−2×梁高（锚点① 755）；断梁仅剩分区+隔板中间层；中柱不落地（脚轮/地脚只在角柱，W≥1500 才考虑中部支撑）
- ~~2040 矩形梁~~ ✅ 梁柱双截面 `beamSectionId`：层框梁 2040 立放（宽=柱宽槽对齐），底框底对齐/其余层顶对齐（beamDrop=(bh−s)/2），撑杆不升级，切割清单按件截面分组；内部结构 y 基准 = 梁高 bh（innerBottomY/innerClearH），抽屉/分区组合已解锁；仅剩阻断：梁宽≠柱宽
- 多列分区 `partitions`：N 列 = N−1 中柱（centerColumn 为两列特例自动归一）；分区中柱是通长梁支点——val-001/002 有效跨度 = 最大列净跨
- 中柱分区几何：列中心必须用 `(colXLeft+colXRight)/2`（不能 `colXLeft+colWidth/2`，偏 s/2）；门宽 `colWidth+2s` 居中真正中点（commit 7722d7d）
- ~~STEP 导出~~ ✅ replicad v1.0 Worker 惰性加载 wasm：src/engine/sectionOutline.ts 共享轮廓（THREE/STEP 同源）→ draw→extrude→compound→blobSTEP（Y-up 转 Z-up）；3dviewer.net 实测 3.08MB、外包尺寸与设计精确一致、每根型材独立实体
- ~~光轴体系~~ ✅ 2026-08-21 案例7 全链路（golden 第17节锚点④）；~~2.0 版挂桶横杆~~ ✅ 2026-08-25 hangRail 全链路；待办：藤编篮/收纳篮成品 SKU 配件化（搁双轨语义）、十字件 3D 造型精化
- ~~22号 UX P2~~ ✅ 2026-08-25 方案 A/B 对比（右栏定格基准A→差值对比→一键恢复）+ 深色模式（整站反色+色相回旋，canvas 二次反色保真）；22号评审全部清零
- ~~M9 PyNite~~ ✅ 2026-08-28 TypeScript 直接刚度法 FEA 全链路：12×12 梁单元 + 立柱接点高度断开 + 刚性偏置短杆（E×100）+ 斜撑 tilt 支持 + Gaussian 消元求解；val-007 应力校核（有斜撑/围板时启用）；feaSection.ts 截面属性推导（A/J/G/屈服强度）；知识库补材料常数；golden 第18节验证
- ~~UI 组件拆分~~ ✅ 2026-08-31 App.tsx 1046→806 行，提取 5 个子组件到 src/components/（PartitionsConfig/CenterColumnConfig/SelectionDetail/ResultPanel + 既有 PanelSection/PartDrawing）
- 架构欠账进度：拓扑拆分三步完成（shaft/aluminum/panels）；Application 层两步完成（exports/intent-turn+presets）；M9 FEA 完成；UI 组件拆分完成

## 2026-09-07 可落地性加固

- 验证命令新增 `npm test`（28条离线回归，AI全mock无需Key），CI在Golden之后执行；VS Code任务支持开发/构建/预览/回归。
- 结构：X向分区支点不缩短Z向跨度；屈曲用立柱自身弱轴I与落地支承柱数；FEA失败必须warning，不能静默通过。
- 混合截面价格/重量按每根member.sectionId计算。制造导出invalid/incomplete在用例层阻断，CSV转义/公式防护；“规则通过”不等于承重认证。
- `src/app/use-cases/project.ts`：Zod白名单校验、版本化JSON方案备份/打开；恢复不改545mm等原尺寸。坏缓存不自动覆盖，存储失败提示备份。
- `src/engine/extraction-schema.ts`：AI返回结构和单位校验；请求45s超时/可取消，失败轮不入对话；旧响应不能覆盖后续编辑。Key默认会话内保存，可清除，无Key仍可手工使用。
- 续聊回传完整spec（独立状态消息），保留分区/梁截面/未支持需求；不依赖LLM重建所有高级参数。分区结构调整仍以手工配置为准。
- 默认电脑桌样例4040；推荐截面同步适配连接件；中柱/短梁/斜撑不能用整尺寸公式反改。窄屏三面板切换+适合窗口。
- STEP每次独占Worker，90s超时并释放；仅型材/板材外形，不包含加工孔与连接件。22.97MB CAD内核按需加载。
- 详细审查/验收/待办在Obsidian `随构/23-可落地性审查与修复.md`；真实载重/供应商孔位/商用后端代理仍是发布前边界，未推送远端。
