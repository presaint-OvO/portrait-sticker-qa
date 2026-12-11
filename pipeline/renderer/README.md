# 在本机 GPU 上恢复批量生成

生成端使用 Windows 上已配置的 ComfyUI 环境、CUDA 显卡，以及系统的微软雅黑字体。环境根目录下应有 .venv/Scripts/python.exe、.runtime/ComfyUI/main.py 和 .runtime/ComfyUI/models。所需四个权重的来源、版本、文件大小和 SHA-256 位于 [assets/models.lock.json](assets/models.lock.json)。启动时逐个核验权重。客户端绑定本机 127.0.0.1:8188，可以启动或复用同一环境的 CUDA 服务。

从仓库根目录运行下面的 PowerShell 命令，将示例路径替换为自己的环境路径。已有批次也使用这个命令恢复。后台进程会一直等候筛选结果，直到全部完成。

~~~powershell
$runtimePath = (Resolve-Path 'D:\StickerProject_GPU_Handoff').Path
$pythonPath = Join-Path $runtimePath '.venv\Scripts\python.exe'
Start-Process -FilePath $pythonPath -WorkingDirectory (Get-Location).Path -WindowStyle Hidden -ArgumentList @('-u','pipeline/generate_batch.py','--runtime',('"' + $runtimePath + '"'))
~~~

筛选端按顺序写入 .work/inputs/pNNNN.png 和 .work/selected/pNNNN.json。元数据中的 sha256 应与输入 PNG 完全一致。筛选结束后，.work/selection_complete.json 中的 accepted 表示实际入选人数。每个运行环境有一个由操作系统持有的排他文件锁。重复启动会直接退出。

生成端复用新照片模式的自动面部裁剪，将中性提示词模板中的 person 留空。原版单参考 9B 图先生成中性锚点，随后以这一张已经抠图、加影的锚点分别生成十五种表情。每项记录两次实际 GPU 作业的工作流、prompt_id、服务端事件、PNG 哈希及上游引用。原始锚点模板的 SHA-256 为 313a602dfa1bbda6e681ec669f86f757a644338969748d5c10e45e1ca33921f6。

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
