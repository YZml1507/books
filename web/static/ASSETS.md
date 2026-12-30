# 静态资产来源登记（R230n·R26-P3）

## AI 生图（cream/ink 系列）

`web/static/cream/` 下的插画为本项目用文生图模型生成的原创资产
（旧水墨 `ink/` 与出图原稿 `cream/*-full.png` 已于 R233o 移到仓库内
`assets_src/`——仍在 git，但不再挂在 /static 公开分发）：

- 生成后端：`agnes-image-2.x-flash`（apihub.agnes-ai.com）与
  image.pollinations.ai（早期批次）
- 生成脚本：`scripts/image_gen.py`（AGNES_API_KEY/AGNES_KEY_FILE 驱动）
- 生成时间：2026-08 前后（见 .hermes 台账记录）
- 口径：AI 生成图无第三方版权负担；页内展示均带「仅供娱乐」语境。
- R111 派生资产：`avatar-xiaoman-cream-closeup.jpg` 是
  `avatar-xiaoman-cream.jpg` 的本地裁剪/缩放派生（非新增模型生成），
  只裁掉外圈留白；原头像仍供侧栏使用。
- R113 派生资产：`xiaoman-mascot-wave.webp` 是 `gate-bear.jpg` 的
  本地抠图/裁门景/缩放派生（非新增模型生成），保留奶油头巾、
  绿围裙、挥手爪势，供桌面聊天入口的全身小满 mascot 使用。
- R3251 批次（scripts/gen_r3250_assets.py，agnes-image-2.1-flash）：
  - `persona-{wood,fire,earth,metal,water}.jpg` 五行人格拟人熊——
    木=抱树苗/火=举星火/土=坐山丘/金=托星钻/水=乘水滴；
  - `icon-renge.jpg` 五花图标——五行人格功能卡图标
    （与 cream-icon-bazi.jpg 解复用）。
- R3252 批次（同脚本同后端）：
  - `sign-*.jpg` 9 张签面小插画——开运蛋/吃瓜/摸鱼/破水逆/暴富/
    甜甜/上岸/顺顺/生日签各一张同 IP 熊图（亮面态卡面+分享图）；
  - `hehun-bear.jpg` 双熊牵手——合婚结果页顶部插画。
- R3253 批次（同脚本同后端）：
  - `dream-*.jpg` 13 张梦境符号缩略图——掉牙/被追/坠落/飞翔/
    考试/前任/心动/蛇/水海/迷路/婚礼/猫 + 兜底月熊 dream-bear；
  - `scene-*.jpg` 6 张黄历「我打算」场景小图——搬家/开业/约会/
    面试/出行/签约。
- R3255 批次（`scripts/gen_r3255_dream1.py`，同后端）：
  - `dream-*.jpg` 再补 15 张噩梦/情绪向——鬼压床走 dream-frozen
    （被窝压影）、去世的人走 dream-gone（望星）、鬼怪 dream-ghost、
    大哭/掉发/分手/吵架/出轨/赶不上车/被困/上班/丢手机/已读不回/
    捡钱/着火各一张；累计 27/52 符号覆盖，余者仍回落 dream-bear。
- R3256 批次（`scripts/gen_r3256_dream2.py`，同后端）：
  - `dream-*.jpg` 最后 25 张补齐——亲人出事/自己出事/家人/没穿衣/
    电梯/怀孕/血伤/狗/老家/回学校/聚餐/镜子/虫子/找厕所/亲密/生理期/
    偶像/开车/剪发/丢东西/钓鱼/被孤立/丧尸末日/梦中梦/长痘变丑；
    **52 个梦境符号 100% 专图覆盖**，dream-bear 退居纯兜底。
- R3257 批次（`scripts/gen_r3257_scenes.py`）：
  - `bear-scene-{good,sml,mid,bad}.jpg` 4 张日签场景横幅——
    吉=向阳山坡/小吉=暖灯茶席/平=灰窗静坐/凶=雨窗毯堡可可；
    daily-level 由 80px 圆盘改 160×108 横幅，图本身承载档位。

## 溯源清单（不入壳、不运行时引用）

- `cream/manifest.json`（13KB）——**不是** PWA manifest，是 cream
  系列 21 张图（12 星座 + 8 功能卡 + hero）的 Agnes 生图溯源表：
  file/size/bytes/source_url/原始 prompt。运行时零引用、不入
  SHELL/EXTRA_GLOBS，纯留档（版权/来源回查用，勿删）。R3405-F7
  登记前是磁盘孤儿。

## 其它来源

| 目录 | 内容 | 来源/许可 |
|---|---|---|
| `fonts/` | 得意黑/霞鹜文楷/站酷快乐体子集 | SIL OFL 1.1，见 `fonts/licenses/` |
| `tarot/` | 塔罗牌面奶油系重绘（非韦特扫描；R115 起语义按韦特/现代通用牌义校准） | AI 生图派生，同 AI 生图口径 |
| `animotion/` | 动画库 vendored | 见 `data/catalog/external_manifest.json` |
| `assets_src/candidates/` | 出图候选/原稿（不随静态分发） | 同 AI 生图口径 |
| `assets_src/ink/` | 旧水墨主题资产（退役，存档） | 同 AI 生图口径 |
| `assets_src/cream-full/` | cream 系列全尺寸原稿 | 同 AI 生图口径 |
S4.2 批次（StepFun Studio 自主优化·周期一 R3，agnes-image-2.5-flash）：`bear-scene-{good,sml,mid,bad}.jpg` 日签场景主视觉提质——沿 R3257 同 prompt 同裁剪逻辑 drop-in 替换（cozy/lantern 两张无脚本溯源未动），480×360 q84 → **960×720 q85**（3x 视网膜覆盖 ×2 冗余），57–135KB。批次脚本 `scripts/gen_opt_r3_scenes.py`。
S4.3 批次（StepFun Studio 自主优化·周期一 R4，agnes-image-2.5-flash）：`gate-curious.jpg` 门页错误态好奇熊——与 gate-bear 同角色（头巾/围裙/腮红），歪头+执 brass 钥匙+问号，288×288 12KB。挂两处：服务端门页错匙提示上方（app.py _GATE_HINT）、壳内 401 浮层错误态（app.js #gateCurious）。
R116 批次（2026-12-30，`scripts/gen_round116_tarot.py`，agnes-image-2.5-flash，中文站 `1K`+`9:16`）：15 张数字小牌高置信语义错配重绘——`minor-wand-{04,05,06,09,10}.jpg`、`minor-cup-{03,05}.jpg`、`minor-sword-{03,05,06,08,10}.jpg`、`minor-coin-{03,04,08}.jpg`。画面保留奶油小动物重绘口径，但补齐花色核心物件/动作/关系；统一缩压为 380×677 JPEG，27–56KB。杯5/币8/剑8 经图生图二次修正物件数量；临时密钥不入库、不入档。
R123 批次（2026-12-30，`scripts/gen_round123_visual_unify.py`，agnes-image-2.5-flash，中文站 `1K`）：首页陪伴/开运插画风格统一——`wallpapers/wap-{30..36,38,39}.jpg` 九张补位壁纸重绘为多数派柔软奶油绘本小熊（720×1280）；`cream/bear-scene-{good,sml,mid,bad,cozy,lantern}.jpg` 六张陪伴场景同风格重绘并保持 S4.2 的 960×720 视网膜规格。参考 `wap-00/01/22` 的角色比例/色光，不复制构图；临时密钥不入库、不入档，运行时无生成 API。
