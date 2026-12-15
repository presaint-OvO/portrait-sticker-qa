# 在本机 GPU 上恢复批量生成

生成端使用 Windows 上已配置的 ComfyUI 环境、CUDA 显卡，以及系统的微软雅黑字体。环境根目录下应有 .venv/Scripts/python.exe、.runtime/ComfyUI/main.py 和 .runtime/ComfyUI/models。所需四个权重的来源、版本、文件大小和 SHA-256 位于 [assets/models.lock.json](assets/models.lock.json)。启动时逐个核验权重。客户端绑定本机 127.0.0.1:8188，可以启动或复用同一环境的 CUDA 服务。

从仓库根目录运行下面的 PowerShell 命令，将示例路径替换为自己的环境路径。已有批次也使用这个命令恢复。后台进程会一直等候筛选结果，直到全部完成。

~~~powershell
$runtimePath = (Resolve-Path 'D:\StickerProject_GPU_Handoff').Path
$pythonPath = Join-Path $runtimePath '.venv\Scripts\python.exe'
Start-Process -FilePath $pythonPath -WorkingDirectory (Get-Location).Path -WindowStyle Hidden -ArgumentList @('-u','pipeline/generate_batch.py','--runtime',('"' + $runtimePath + '"'))
~~~

筛选端按顺序写入 .work/inputs/pNNNN.png 和 .work/selected/pNNNN.json。元数据中的 sha256 应与输入 PNG 完全一致。筛选结束后，.work/selection_complete.json 中的 accepted 表示实际入选人数。每个运行环境有一个由操作系统持有的排他文件锁。重复启动会直接退出。

生成端将原图自动裁为头肩参考，以第二张固定参考图提供 Q 版构图。19:20 的锚点模板保存在 `assets/neutral_prompt.txt`，SHA-256 为 `8c62234bcfa66aeba60c3f9142f22a4c7024f64666a8d155d1f3f465d2447524`。模板的人物描述来自与原图哈希匹配的外观记录。每种表情读取同一张已经抠图、加影的锚点。每项记录实际工作流、prompt_id、服务端事件、PNG 哈希及上游引用。

已发布的外观描述随仓库保存。补充新照片时，`pipeline/describe_people.py` 在本机 CPU 上运行，照片由本地模型读取。它先使用人工核对过的描述，再对缺少记录的原图生成描述。外观模型权重约 4.3 GB，锁定的模型版本和 SHA-256 在脚本内。监督程序会同时照看描述、生成和发布。[外观描述模型](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct)

## 进度与证据

~~~powershell
Get-Content .work/logs/generation.log -Encoding utf8 -Tail 20 -Wait
~~~

在另一个 PowerShell 窗口可以查看当前进程状态、通过整图校验的人数，以及最后完成的样本。

~~~powershell
Get-Content .work/generation/status.json -Raw
$sheets = @(Get-ChildItem .work/completed -Filter complete.json -Recurse -File)
$sheets.Count
$sheets | Sort-Object LastWriteTime -Descending | Select-Object -First 1 FullName,LastWriteTime
~~~

每人的 .work/completed/pNNNN 目录中保留输入照片的白底版本、锚点输入、中性锚点、十五张单表情 PNG、每阶段 JSON 证据，以及完整联系表 pNNNN_4x4.png。全部阶段和整图通过校验后，生成端清理当前样本在 ComfyUI 中的已核验临时副本，最后原子写入 complete.json。整图尺寸为 2082×2282。

瞬时故障会写入日志。生成端会继续处理可用样本，约 45 秒后可重试故障项。机器或客户端重启后可依据作业 ID 接续已提交任务，依据上游指纹、文件及证据哈希复用已完成阶段。所有入选样本均具备可校验成品时才写 .work/generation/finished.json，其中 completed 为全批完成数。

## 按成品总数暂停

例如，要在第 500 张成品通过校验后暂停，在本机 `.work/generation/pause_at.json` 中保存 `{"sheets": 500}`。数量包含此前已完成的整图。生成端在每个人物完成后检查上限，监督程序会上传余下的成品，核对在线标注页，然后将 `.work/progress.json` 的 `status` 设为 `paused` 并退出。仅运行生成器时可查看 `.work/generation/status.json`，发布仍需单独执行。

上限只对本机有效。保留该文件时，重新启动也会遵守同一上限。需要续跑时，调高上限或移除该文件，再启动原来的流程。已筛选的原图、生成记录和标注分组保持不变。
