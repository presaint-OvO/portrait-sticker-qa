# 人像贴纸 · 逐表情标注集

从可辨认的单人上半身照片制作 4×4 表情图。左上格是输入照片，其余 15 格是从同一中性锚点独立生成的表情。每格带有中文名称。标注员逐格判断情绪是否清楚、人物是否一致、画面是否可用。

[进入标注页](https://presaint-ovo.github.io/portrait-sticker-qa/) · [下载原图与完整 PNG](https://github.com/presaint-OvO/portrait-sticker-qa/releases) · [已发布样本清单](manifest.csv)

## 标注

每组最多 100 人。进入任务后，亮绿色圆点表示当前表情。点击任一表情格可直接跳转，包括已标注的格子。按键或按钮保存判定后自动前往下一项，完成一张图的 15 项后继续下一张。

| 按键 | 判定 | 人工判断 |
|---|---|---|
| 1 | pass | 情绪明确，人物和画面可以使用 |
| 2 | unsure | 情绪、人物特征或画质需要复核 |
| 3 | failed | 情绪错误、人物明显失真或画面存在严重缺陷 |

人工判定保存在当前浏览器。可导出 CSV 备份或分发，再按样本编号和表情编号导入。输入照片不参与表情判定。

## 数据与生成

来源为 Open Images V7 在 ModelScope 上的 `GoatGroup/StickerProject_train_v3`。逐图保留原作者、原始链接、许可和源文件哈希。源照片经实例分割，先筛选主体、脸部、肩胸可见度和重复项，再生成正面 Q 版中性锚点与 15 种表情。页面显示适合浏览的预览，GitHub Releases 保存原始输入 PNG 及完整的 2082×2282 成品 PNG。可通过主清单中的 SHA-256 校验下载。

源照片按各行所列 CC BY 2.0 署名。实例标注来自 Google Open Images，按 CC BY 4.0 提供。使用的 FLUX.2 Klein 9B 模型遵循其模型许可。模型权重可按生成目录的锁定版本获取。

[Open Images](https://storage.googleapis.com/openimages/web/index.html) · [源数据仓](https://www.modelscope.ai/datasets/GoatGroup/StickerProject_train_v3) · [参考标注项目](https://www.modelscope.ai/datasets/GoatGroup/StickerProject_train_v3/tree/master/final_images/final_images_qa/stage2/qa_1200) · [模型说明](https://huggingface.co/black-forest-labs/FLUX.2-klein-9b-fp8)
