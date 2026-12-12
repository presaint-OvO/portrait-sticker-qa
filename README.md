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

人工判定保存在当前浏览器。导出的 CSV 包含样本编号、表情编号及成品 SHA-256，导入时核对这三个字段。第一版的判定可在同一浏览器的[废稿标注页](废稿/20261211_单参考/index.html)查看和导出。每次判断对应右侧及下方的 15 个表情格。

## 数据与生成

来源为 Open Images V7 在 ModelScope 上的 `GoatGroup/StickerProject_train_v3`。逐图保留原作者、原始链接、许可和源文件哈希。源照片经实例分割，先筛选主体、脸部、肩胸可见度和重复项，再生成正面 Q 版中性锚点与 15 种表情。页面显示适合浏览的预览，GitHub Releases 保存原始输入 PNG 及完整的 2082×2282 成品 PNG。可通过主清单中的 SHA-256 校验下载。

源照片按各行所列 CC BY 2.0 署名。实例标注来自 Google Open Images，按 CC BY 4.0 提供。使用的 FLUX.2 Klein 9B 模型遵循其模型许可。模型权重可按生成目录的锁定版本获取。

[Open Images](https://storage.googleapis.com/openimages/web/index.html) · [源数据仓](https://www.modelscope.ai/datasets/GoatGroup/StickerProject_train_v3) · [参考标注项目](https://www.modelscope.ai/datasets/GoatGroup/StickerProject_train_v3/tree/master/final_images/final_images_qa/stage2/qa_1200) · [模型说明](https://huggingface.co/black-forest-labs/FLUX.2-klein-9b-fp8)

## 本批筛选

在固定版本的 9,989 张可获取人物分割图中，顺序检查了 2,708 张。通过 1,000 张，筛除 1,708 张。按上游类别，Boy 276、Girl 260、Man 213、Woman 251。YuNet 检测人脸，MediaPipe 估计肩部位置，再用透明蒙版检查肩和上胸确实可见。筛选记录包含源图分辨率、清晰度、裁图坐标及去重指纹。[入选清单](selected.json) · [各项筛除统计](screening_summary.json)

## 复现

在 Windows、Python 3.12 和 NVIDIA CUDA 环境中，从仓库根目录运行。筛选与 GPU 环境分别安装依赖。在已配置的环境上可直接运行第 3 步。

1. **准备输入。** 在筛选环境执行 `python -m pip install -r pipeline/requirements-selector.txt`。用 `python pipeline/restore_inputs.py` 恢复本批相同编号和哈希的样本，或在新的工作目录用 `python pipeline/select_people.py` 从头筛选。尚未发布到 Releases 的输入以及重新筛选所需的源仓文件，通过已登录的 ModelScope 国际站账号读取。
2. **准备 GPU。** 在运行环境目录建 `.venv`，将 [ComfyUI](https://github.com/Comfy-Org/ComfyUI/tree/fdeffc249c0d2758f3c10c9f999294f40a6e20dc) 检出到 `.runtime/ComfyUI`。本次使用 PyTorch 2.14.1+cu130、torchvision 0.29.1+cu130。在 GPU 虚拟环境安装对应 CUDA 轮子，再安装 ComfyUI 的 `requirements.txt`、`opencv-python-headless` 和 `huggingface_hub`。可通过 pip 的 `-c` 选项使用[本机已验证版本](pipeline/renderer/windows-cu130.constraints.txt)。运行 `python pipeline/fetch_models.py "D:\运行环境\.runtime\ComfyUI\models"` 获取并校验模型。源仓库要求登录时，使用其官方客户端完成登录。
3. **生成。** 每张照片的外观描述按输入 SHA-256 存在 [appearances](appearances/)。用 GPU 环境的 Python 运行 `python pipeline/describe_people.py` 可为新增原图补充描述，再运行 `python pipeline/generate_batch.py --runtime "D:\运行环境"`。生成器使用 2026-12-11 19:20 双参考模板。成品写入 `.work/completed/pNNNN/pNNNN_4x4.png`，发布时在本地对应的 `taskNN/png/` 同步完整 PNG。线上各组提供预览和原尺寸下载。[生成记录与续跑说明](pipeline/renderer/README.md)
4. **本地标注。** 克隆仓库后打开 `index.html`。每个 `taskNN/manifest.csv` 是该组的空判定模板，CSV 按 `id + emotion` 对齐。下载的原分辨率文件可用根目录清单的哈希校验。
5. **自动发布与恢复。** 在自有公开仓库配置好 Git 远端和 GitHub CLI 登录后，用筛选环境运行 `python pipeline/publish.py --repo 用户名/仓库名` 发布已校验成品。长期任务可执行下列命令。监督程序在筛选、生成、远端发布数量和在线页面都核对完成后退出，并移除本批的登录恢复设置。

```powershell
.\pipeline\start_batch.ps1 -Runtime "D:\运行环境" -SelectorPython "D:\筛选环境\Scripts\python.exe" -Repo "用户名/仓库名"
Get-Content .work\progress.json
```

每人执行 16 次生图和 16 次抠图，产生一张拼图和 15 个待判项目。生成计数与人工标注计数分别保存。首页展示已经发布、可以立即标注的样本。[筛选程序](pipeline/select_people.py) · [标注页生成器](pipeline/build_pages.py) · [发布程序](pipeline/publish.py)
