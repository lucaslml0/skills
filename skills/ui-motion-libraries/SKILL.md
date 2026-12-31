---
name: ui-motion-libraries
description: "UI 动效美化选型与实现：Liquid Glass React、Motion、NumberFlow、dnd kit、Animate UI、React Bits、Magic UI、Bézier Easing 八个开源库的核心用法、许可证、安装、适用场景、缓动规范，以及单文件内嵌零外部请求时的原生降级做法。Trigger on: 美化UI、动效、动画、液态玻璃、数字滚动、拖拽排序、微交互、缓动、spring、layout animation、landing page polish。"
argument-hint: "[场景: glass|layout|number|drag|switch|text|background|micro] [目标页面]"
version: 1.1.0
---

# UI Motion Libraries — 八库选型与实现

来源：ren 2026-12-30 贴的清单，逐库核官方 GitHub（2026-12-30）。

**硬约束（luo 规矩，2026-12-31 经 Rumi 转告、ren 2027-01-01 确认）：页面一律使用中文。**所有页面可见文案——标题、按钮、标签、提示、空状态、报错、占位符、aria-label——一律中文；专有名词（如产品名、库名、人名）与代码标识（变量名、类名、API 字段、命令）除外。交付前逐页扫一遍英文残留，汇报时确认已清。存量页面英文文案按派单逐步改，不擅自大改已验收页。

原则：**先看项目栈再选库**——React+构建工具才装 npm 包；shadcn 项目优先 copy-in 组件；单文件/零外部请求页面一律用文末原生降级，不引 CDN、不引外部字体/图片。

## 选型表

| 需求 | 首选 | 许可证 | 安装 | 依赖/体积注意 |
|---|---|---|---|---|
| 液态玻璃/透镜折射卡片、按钮、导航条 | Liquid Glass React `rdev/liquid-glass-react` | MIT | `npm i liquid-glass-react` | React ≥19 peer；折射仅 Chromium，Safari/Firefox 无 displacement |
| 布局动画、弹簧、手势、进出场、滚动联动 | Motion `motiondivision/motion` | MIT（Motion+ 为付费增值，非必需） | `npm i motion`，React 从 `motion/react` 导入 | 功能全、包不小；可用 `LazyMotion`+`domAnimation/domMax` 按需加载 |
| 数字逐位滚动（价格、进度、计数） | NumberFlow `barvian/number-flow` | MIT | `npm i @number-flow/react`（另有 Vue/Svelte 版） | 小组件；注意 `font-variant-numeric: tabular-nums` 防抖动 |
| 拖拽排序、看板、多容器 | dnd kit `clauderic/dnd-kit` | MIT | 新版分层：`@dnd-kit/react`+`@dnd-kit/helpers`（或 `@dnd-kit/dom`）；旧项目常见 `@dnd-kit/core`+`@dnd-kit/sortable` | 装前先核项目现有版本，勿混新旧 API；键盘/ARIA 内置，勿破坏 |
| shadcn 组件加动效（开关、折叠、弹窗回弹） | Animate UI `imskyleen/animate-ui` | MIT + Commons Clause（可用产品内，不可转售组件本身） | `npx @animate-ui/cli@latest animate all` 或换 import 到 `@animate-ui/react` | 依赖 Motion+Tailwind+原 primitive（Radix/Base UI/React Aria）；先 `--dry-run` 看 diff |
| 标题逐字入场、动态背景、光标特效 | React Bits `DavidHDev/react-bits` | MIT + Commons Clause | copy-in：`npx shadcn@latest add @react-bits/SplitText-TS-TW`（后缀 JS/TS × CSS/TW）或 jsrepo | 按组件查依赖，重背景可能拉 `three`/`ogl`/`gsap`；装饰向，不做结构 UI |
| 微交互组件（复制按钮、进度条、marquee、dock） | Magic UI `magicuidesign/magicui` | MIT | copy-in：`npx shadcn@latest add @magicui/marquee` | 需 Tailwind+Motion+shadcn 的 `cn`/CSS 变量；源码进项目可改 |
| 自定义缓动曲线（JS 动画逐帧插值） | Bézier Easing `gre/bezier-easing` | MIT | `npm i bezier-easing` | 零依赖微库；CSS 能表达的直接用 `cubic-bezier()`，不必装 |

## 各库核心用法

### 1. Liquid Glass React
```tsx
import LiquidGlass from 'liquid-glass-react'
<LiquidGlass displacementScale={64} blurAmount={0.1} saturation={140}
  aberrationIntensity={2} elasticity={0.35} cornerRadius={24}>
  内容
</LiquidGlass>
```
- 关键 props：`displacementScale` 折射强度、`blurAmount` 磨砂、`saturation`、`aberrationIntensity` 色散、`elasticity` 按压液态感、`cornerRadius`，及 refraction mode（standard/polar/prominent/shader）。
- 玻璃后必须有图/渐变/文字才显质感；纯色底上几乎看不见。
- 降级意识：Safari/Firefox 只剩 blur+saturate，设计不能依赖折射传达信息；文字对比度按最差情况验。

### 2. Motion（原 Framer Motion）
```tsx
import { motion, AnimatePresence } from 'motion/react'
<motion.div layout initial={{opacity:0,y:12}} animate={{opacity:1,y:0}}
  exit={{opacity:0}} transition={{type:'spring',stiffness:320,damping:30}} />
```
- `layout`：尺寸/位置/顺序变化自动补间（面板改宽、相邻让位）；`layoutId`：跨组件共享元素（如 tab 下划线、卡片展开）。
- `AnimatePresence` 管 exit；`whileHover/whileTap` 手势；`useScroll/useTransform` 滚动联动；`variants`+`staggerChildren` 列表入场。
- 性能：优先 transform/opacity；大列表慎用全员 `layout`；包体积敏感用 `LazyMotion`。
- 纯 JS 场景 `import { animate, scroll, inView, stagger } from 'motion'`，不必上 React。

### 3. NumberFlow
```tsx
import NumberFlow from '@number-flow/react'
<NumberFlow value={progress} format={{style:'percent'}} />
```
- `value` 变化逐位滚动；`format` 传 Intl.NumberFormat 选项（货币/百分比/小数位）；可调 `transformTiming`/`spinTiming`/`opacityTiming`（duration+easing）。
- 适用：仪表盘指标、价格切换、进度环中心数字。容器预留宽度，数字等宽，防布局跳动。

### 4. dnd kit
- 新版心智：`DragDropProvider` 包裹 + `useSortable({id,index})` 拿 `ref` + `onDragEnd` 里用 `@dnd-kit/helpers` 的 `move()` 更新数组；拖起时相邻项提前让位、松手落位。
- 旧版心智（存量项目）：`DndContext`+`SortableContext`+`useSortable` 的 transform/transition+`arrayMove`。
- 动手前先看 `package.json` 里已有哪代 API，照那代写；键盘拖拽与 ARIA 是卖点，自定义样式别把 focus/announcement 弄丢。
- 不适用：文件拖放上传（用原生 drop/react-dropzone）、分栏拖宽（用 resizable panels）。

### 5. Animate UI
- 思路：不动 shadcn 组件本体，换掉其底层 primitive 的 import 为带 Motion 的版本，API 不变：
  `radix-ui` → `@animate-ui/react/primitives/radix-ui`。
- 全量：`npx @animate-ui/cli@latest animate all`（先 `--dry-run`，在 git 干净状态跑，逐文件看 diff）；单个组件有对应命令，也可手动 copy。
- 适合已有 shadcn/ui（或 shadcn-vue）项目批量补开关回弹、折叠、弹窗、等待态；无 shadcn 的项目别为它引入整套。

### 6. React Bits
- copy-in 不是 npm 依赖：shadcn CLI / jsrepo 把组件源码拷进项目，按 props 调或直接改源码。
- 四种风味后缀选与项目一致的：`JS-CSS`/`JS-TW`/`TS-CSS`/`TS-TW`。
- 常用：文字 SplitText/BlurText/RotatingText/ShinyText；背景 Aurora/Particles/Grid；组件 Dock/Bento/Carousel。
- 装前读组件 imports：重背景依赖 three/ogl/gsap 的先确认可接受；一页最多一个重背景+一个文字特效，低速、低对比、不抢内容。

### 7. Magic UI
- copy-in：`npx shadcn@latest add @magicui/<name>`，源码落 `components/ui`，依赖 Tailwind+Motion 与 shadcn 的 `cn()`/主题变量，缺了先补。
- 常用微交互：Marquee、NumberTicker、AnimatedBeam、BorderBeam、ShimmerButton、Dock、BlurFade（入场）。
- 与 React Bits 分工：Magic UI 偏产品站微交互/区块件，React Bits 偏文字与背景特效；同一页别两套都堆。

### 8. Bézier Easing
```js
import BezierEasing from 'bezier-easing'
const ease = BezierEasing(0.22, 1, 0.36, 1) // x∈[0,1] → y
```
- 等价 CSS `cubic-bezier(x1,y1,x2,y2)`，用于 JS 逐帧动画（canvas、WebGL、自定义 rAF 插值）。
- CSS transition/animation 能写的不要装库，直接写曲线。

## 缓动规范（全库通用）

- 时长：微交互 120–200ms；组件进出 200–320ms；布局/共享元素 300–450ms；背景氛围 ≥8s 慢循环。超过 500ms 的 UI 动效基本都太慢。
- 曲线：入场 ease-out 系 `cubic-bezier(0.22,1,0.36,1)`；退场 ease-in 系 `cubic-bezier(0.5,0,0.75,0)` 且比入场快 ~30%；位移/让位 `cubic-bezier(0.65,0,0.35,1)`；开关/按钮回弹用 spring（stiffness 300–500, damping 22–32）或 overshoot 曲线 `cubic-bezier(0.34,1.56,0.64,1)`（幅度克制）。
- 只动 `transform` 与 `opacity`（及必要的 `filter` 小范围）；不动 width/height/top/left 做动画，布局变化交给 FLIP/Motion `layout`。
- 列表 stagger 每项 30–60ms，总时长封顶 ~400ms；文字逐字入场每字 20–40ms。
- 必带 `prefers-reduced-motion: reduce` 降级：关位移/滚动/背景动画，只留瞬时或淡入。
- 动效不承载唯一信息：状态变化同时有颜色/文字/图标变化。

## 单文件内嵌、零外部请求时（Muse 空间/公开链接副本等）

不引 CDN、不引 npm 包、不引外部字体图片；用原生等价实现各库的「效果」而非库本身：

| 库效果 | 原生降级 |
|---|---|
| Liquid Glass | `backdrop-filter: blur(18px) saturate(160%)` + 半透明底 + 1px 内高光边（`box-shadow: inset 0 1px 0 rgba(255,255,255,.35)`）+ 圆角；折射放弃，按压 `transform: scale(.98)` 给液态感 |
| Motion layout/spring | FLIP 手写：记录旧 rect→改布局→transform 补差→WAAPI `element.animate()` 播回；spring 用 overshoot cubic-bezier 近似，或 rAF 积分真弹簧（stiffness/damping 同上） |
| NumberFlow | 每位数字一列 0–9 竖排，`transform: translateY(-d em)` + transition 滚动；或 rAF 插值+`tabular-nums` 计数 |
| dnd kit 排序 | Pointer Events 拖拽：拖起项 `position/transform` 跟随、其余项按目标 index 用 transform 让位（transition 200ms）、松手落位后重排 DOM；补键盘上下移按钮保可达 |
| Animate UI 开关 | 纯 CSS：轨道+滑块 transform，`cubic-bezier(0.34,1.56,0.64,1)` 回弹；等待态滑块内 spinner（CSS rotate） |
| React Bits 文字/背景 | JS 切字 span+stagger transition 入场；背景用 CSS 渐变动画/低速 `background-position` 或 canvas 粒子（限帧、reduced-motion 关） |
| Magic UI 微交互 | Marquee：双份内容+`translateX(-50%)` 线性循环；BorderBeam：conic-gradient 旋转遮罩；Shimmer：linear-gradient 扫光；复制按钮：图标切换+scale 弹跳 |
| Bézier Easing | CSS `cubic-bezier()` 直接写；JS 逐帧需要时内嵌 ~30 行三次贝塞尔求解（牛顿迭代）或用 WAAPI 的 easing 字符串 |

单文件还要守：全部内嵌进页面本体、零外部引用（公开副本不带 assets 文件的教训）；动效代码与业务逻辑同文件但分区注释；先保证无动效时功能完整，再叠动效。

## 落地流程

1. 看栈：React? shadcn? Tailwind? 单文件? 据此从选型表定 1–2 个库，不全装。
2. 核许可证与依赖（Commons Clause 两库不可转售组件本身；重依赖先确认）。
3. 先做静态版式与状态，再叠动效；每加一个动效验：reduced-motion、移动端触摸、文字对比、布局不跳。
4. 交付前扫页面文案：可见文案一律中文（专有名词/代码标识除外），英文残留清零。
5. 汇报时写明用了哪个库/哪种降级、关键参数（时长/曲线/spring）、未验项（如 Safari 折射缺失）。
