# my-ai-butler 專案筆記

> 2026-11-29 由以下 5 份文件合併而成，原檔已刪除：
> `HANDOFF.md`、`refactor-plan-v2-addendum-任務八九.md`、`plan-dialogue-naturalness.md`、`AI桌寵說話自然度優化筆記.md`、`plan-tts-tensorrt.md`。
> 技術內容沒有刪減，只把重複的部分合併，並依當下的程式碼標上現況。
> 「自由對話（非回合制）」另有獨立計畫：[plan-freeform-conversation.md](../plan-freeform-conversation.md)。

## 目錄與現況總覽

| 章節 | 主題 | 現況 |
|---|---|---|
| [1](#1-cosyvoice2-芙卡洛斯語音微調) | CosyVoice2 芙卡洛斯語音微調 | ✅ 完成，最終模型已串接進桌寵 |
| [2](#2-任務八句級串流並行-tts-管線) | 任務八：句級串流並行 TTS 管線 | ✅ 完成 |
| [3](#3-任務九語音打斷barge-in機制) | 任務九：語音打斷（Barge-in） | ✅ 完成（預設半雙工，barge-in 可開關） |
| [4](#4-對話自然度去除像-ai的感覺) | 對話自然度 | ⏳ 階段一（提示詞）大致完成；階段二（LoRA）未開始 |
| [5](#5-cosyvoice2-tensorrt-加速) | CosyVoice2 TensorRT 加速 | 🔴 延後，一定要記著 |

---

## 1. CosyVoice2 芙卡洛斯語音微調

> **現況：✅ 完成。** 最終模型 `CosyVoice2-0.5B-fukalos-final` 已透過 WSL 常駐服務 [tts_service/butler_tts_server.py](../tts_service/butler_tts_server.py) 串接進桌寵，並用 `add_zero_shot_spk` 預快取說話人（單句約 2–5 秒）。
> 以下是原交接文件（v2，2026-08-03）全文，訓練和環境的踩坑紀錄日後重訓或訓練其他角色時都用得到。

> 這份文件是給接手這個專案的 Claude Code 看的。上一版交接文件（79 句版本）的內容大部分仍然有效，這一版在原本基礎上補上了 1287 句（實際可用 1164 句）版本的完整過程，包含一次差點搞砸的磁碟危機、以及最終確認可用的模型。**核心結論已經改變**：先前 79 句版本得出「資料量不足導致無法泛化到新句子」的結論，這次已經用更多資料驗證並解決了這個問題，目前已有一個效果良好、可以交給 `my-ai-butler` 專案使用的最終模型。

---

### 專案目標

使用者正在開發一個名為 `my-ai-butler` 的個人 AI 桌寵應用（另一個獨立專案，這次交接不涉及）。其中一環是想要用 **CosyVoice2**（阿里巴巴的開源 TTS 專案）微調出「芙卡洛斯」（原神角色，遊戲內顯示名稱為「芙寧娜」，芙卡洛斯是劇情中的真名/別名，兩者是同一個角色、同一個聲音）的專屬語音，供桌寵對話時使用的 TTS 引擎。

**素材來源**：原神遊戲語音包（社群整理的音檔+文本對照表），純自用、不公開、不商用，這件事使用者已經明確確認過，不需要在後續對話中反覆提醒版權問題。

---

### 環境資訊

- **作業系統**：Windows + WSL2（Ubuntu）
- **顯卡**：NVIDIA RTX 5070 Ti（Blackwell 架構，sm_120，16GB VRAM）—— 這張顯卡是絕大多數環境問題的根源，因為它是很新的架構，PyTorch 穩定版尚未支援，必須用 PyTorch **Nightly** 版本（目前裝的是 `2.12.0.dev20260408+cu128`），這導致一連串連鎖的生態系相容性問題（詳見下方「已解決的環境問題」）
- **CUDA Toolkit**：12.8，已安裝在 `/usr/local/cuda-12.8`，`CUDA_HOME` 環境變數已設定在 conda `cosyvoice` 環境的 activate script 裡
- **Conda 環境名稱**：`cosyvoice`（Python 3.10），conda 安裝於 `/home/sean/miniconda3`
- **專案路徑**：`~/CosyVoice`（即 `/home/sean/CosyVoice`，這是 `git clone` 官方 `FunAudioLLM/CosyVoice` 倉庫的位置）
- **模型**：`CosyVoice2-0.5B`，下載在 `pretrained_models/CosyVoice2-0.5B/`
- **硬碟空間注意事項（非常重要，這次又踩到一次）**：WSL2 用一個動態成長的虛擬磁碟檔案（`ext4.vhdx`，位於 `C:\Users\User\AppData\Local\wsl\{b1ea90de-0b1c-4c4a-9a58-f407c0897903}\ext4.vhdx`）。**WSL2 內部 `df -h` 顯示的可用空間是不可信的**——這個檔案只會膨脹、不會因為刪檔案自動縮小，Windows C 槽的實際剩餘空間才是真正的硬限制。過去曾經因為這個檔案暴漲到 232GB 導致 C 槽只剩 29GB、WSL2 開機失敗過一次。**這次訓練 1287 句版本時又發生了一次規模較小的同樣問題**（見下方「磁碟危機」章節），即使有 checkpoint 自動清理機制在運作，vhdx 還是照樣膨脹，代表**清理機制不足以保護 host 端磁碟**，長時間、高頻寫入的訓練任務必須主動、定期去 Windows 端確認 C 槽真實剩餘空間。解法固定是用 `diskpart` 的 `compact vdisk` 指令壓縮（見下方指令）。

---

### 已解決的環境問題（重要，避免重複踩坑）

以下問題都已經排查並解決，如果之後又遇到類似錯誤，可以直接套用對應解法：

1. **`conda tos accept` 未同意服務條款**：`conda create` 報錯要求先跑 `conda tos accept --override-channels --channel https://repo.anaconda.com/pkgs/main`（以及 `pkgs/r`）
2. **`setuptools<81` 版本要求**：`openai-whisper` 建置需要舊版 setuptools，需先 `pip install "setuptools<81"`
3. **numpy 需要提前手動安裝**：用 `--no-build-isolation` 安裝 requirements.txt 時，`pyworld` 建置階段需要 `numpy` 已存在，需提前 `pip install numpy==1.26.4`
4. **TensorRT 相關套件裝不起來**：`tensorrt-cu12` 系列三個套件在安裝時持續出錯，已從 `requirements.txt` 註解移除，這是可選的推論加速套件，不影響核心功能
5. **`g++` 編譯器缺失**：`pyworld` 建置需要 C++ 編譯器，需 `sudo apt install build-essential`
6. **`deepspeed` 需要完整 CUDA Toolkit**：`deepspeed` import 時會檢查 `CUDA_HOME`/`nvcc`，只有驅動沒有完整 Toolkit 會報錯。**已透過安裝完整 CUDA Toolkit 12.8 解決**
7. **`libxml2.so.2` 缺失**（安裝 CUDA Toolkit 時）：新版 Ubuntu 只有 `libxml2.so.16`，安裝程式要求舊版 API。解法是建立符號連結：`sudo ln -s /usr/lib/x86_64-linux-gnu/libxml2.so.16 /usr/lib/x86_64-linux-gnu/libxml2.so.2` 並跑 `sudo ldconfig`
8. **torchaudio/torchcodec 相容性問題（貫穿整個專案最頻繁出現的坑）**：新版 torchaudio nightly 已經棄用 `backend='soundfile'` 參數，強制要求透過 `torchcodec` 讀取音檔，但 `torchcodec` 版本與這麼新的 torch nightly 版本常常對不上（版本地獄）。**最終解法是完全繞開 torchaudio 的音檔載入機制，改用 `soundfile` 直接讀取**。這個修改套用在多個檔案：
   - `cosyvoice/utils/file_utils.py` 的 `load_wav()` 函式
   - `tools/extract_embedding.py` 的 `single_job()` 函式
   - `tools/extract_speech_token.py` 的 `single_job()` 函式
   - `cosyvoice/dataset/processor.py` 的 `filter()` 函式（讀的是 `BytesIO` 記憶體物件，不是檔案路徑，因為資料來自 parquet）

   標準修改模式：
   ```python
   import soundfile as sf
   data, sample_rate = sf.read(wav_path_or_bytesio, dtype='float32')
   if data.ndim > 1:
       data = data.mean(axis=1)
   speech = torch.from_numpy(data).unsqueeze(0)
   ```
9. **`zero_to_fp32.py` 的 `torch.load` 在 PyTorch 2.6+ 預設 `weights_only=True`**：DeepSpeed 官方轉換腳本建置年代早於這個安全性變更，讀取 checkpoint 時會報 `UnpicklingError`。解法：`sed -i` 把兩處 `torch.load(...)` 呼叫都加上 `weights_only=False`（檔案自己訓練產生，來源可信）。**這個腳本是 DeepSpeed 每次訓練時自動複製一份到 `model_dir` 底下的，只要 `model_dir` 有新的訓練跑過（哪怕是同一個資料夾續訓），這個檔案都可能被覆蓋回未修改版本，每次要轉換前務必先確認 `grep weights_only zero_to_fp32.py` 有沒有內容，沒有就要重新套用 sed**
10. **`ConstantLR` 排程器不支援 `warmup_steps` 參數**：`examples/libritts/cosyvoice2/conf/cosyvoice2.yaml` 裡的 `scheduler_conf` 不能寫 `warmup_steps`，必須是空字典 `{}`
11. **`cosyvoice_join()` 在單卡環境呼叫已棄用的 PyTorch API**：解法：在 `cosyvoice/utils/train_utils.py` 的 `cosyvoice_join()` 函式開頭加上 `if world_size == 1: return False`
12. **`PYTHONPATH` 需要手動設定**：因為是在 `~/CosyVoice` 根目錄執行訓練指令（不是官方預期的 `examples/.../cosyvoice2/` 子目錄），需要手動：
    ```bash
    export PYTHONPATH=$(pwd):$(pwd)/third_party/Matcha-TTS:$PYTHONPATH
    ```
13. **`tmux new-session -d -s <name> "指令..."` 裡面用 `conda activate` 會失敗**：非互動式 shell 不會自動 source `.bashrc`，所以 `conda` 指令根本不存在，會報 `torchrun: command not found`。**解法：在 tmux 指令字串最前面手動加上 `source /home/sean/miniconda3/etc/profile.d/conda.sh`，再接 `conda activate cosyvoice`**
14. **`tools/make_parquet_list.py` 不會自己建立輸出資料夾，而且會靜默失敗**：腳本用 `multiprocessing.Pool.apply_async()` 但沒有呼叫 `.get()` 收集結果，所以子行程裡任何例外（包含 `des_dir` 不存在導致 `df.to_parquet()` 失敗）都會被吞掉、不會拋到主行程。表面上看起來 tqdm 進度條跑到 100% 一切正常，但實際上 parquet 檔案根本沒寫出來，直到腳本最後要寫 `data.list` 時才會報 `FileNotFoundError`。**解法：執行前先手動 `mkdir -p <des_dir>`**。另外這個腳本裡 `job()` 函式引用了一個從未定義的變數 `spk_list`（應該是上游的既有 bug），會導致 `spk2parquet_*.json` 永遠是 0 bytes 的空檔案——這個不影響訓練（訓練只讀 `data.list`），不用管它。
15. **`tools/extract_speech_token.py` 比 `extract_embedding.py`慢得多**：1164 個音檔，`extract_embedding.py` 只要 13 秒，但 `extract_speech_token.py` 需要約 15-16 分鐘（用 `CUDAExecutionProvider` + 8 threads 都一樣）。**執行時務必用背景執行或給足夠長的 timeout，不要用預設的短 timeout 等它，會被砍斷**（且這個腳本失敗時不會留下部分輸出檔案，是全有或全無）。

---

### 一個非常關鍵、耗費大量時間才找到的 bug：學習率設定衝突（79 句版本時期發現，已解決）

`examples/libritts/cosyvoice2/conf/cosyvoice2.yaml` 裡的 `optim_conf.lr: 1e-5`，會被同時指定的 `--deepspeed_config examples/libritts/cosyvoice2/conf/ds_stage2.json` 裡的 `optimizer.params.lr` 覆蓋掉。**這個 JSON 檔案的 lr 必須手動確認跟 yaml 一致（1e-5），每次開新訓練前都要檢查一次**：
```bash
grep '"lr"' examples/libritts/cosyvoice2/conf/ds_stage2.json
```
如果看到 `0.001` 之類明顯偏大的值，就是這個 bug 重現了，訓練出來的模型會完全損壞（像「外星人」講話）。

---

### 硬碟空間管理：checkpoint 自動清理機制（已存在，但這次證明「不夠用」）

因為每個 epoch 的完整 checkpoint（含 optimizer state）高達 **7.6GB**，原始程式碼沒有任何自動清理機制，已在 `cosyvoice/utils/train_utils.py` 的 `save_model()` 函式結尾加上自訂清理邏輯（需要 `import shutil` 和 `import re`，檔案開頭已加入）：

```python
# NOTE 自動清理舊 checkpoint：只保留每 5 個 epoch 的代表性版本，
# 以及最新的 2 份（不論是否為 5 的倍數），避免磁碟被塞爆
keep_interval = 5
keep_recent = 2
pattern = re.compile(r'^epoch_(\d+)_whole$')
checkpoints = []
for name in os.listdir(model_dir):
    m = pattern.match(name)
    full_path = os.path.join(model_dir, name)
    if m and os.path.isdir(full_path):
        checkpoints.append((int(m.group(1)), name))
checkpoints.sort(key=lambda x: x[0])

recent_epochs = set(ep for ep, _ in checkpoints[-keep_recent:]) if checkpoints else set()

for ep, name in checkpoints:
    should_keep = (ep % keep_interval == 0) or (ep in recent_epochs)
    if not should_keep:
        old_dir = os.path.join(model_dir, name)
        old_yaml = os.path.join(model_dir, name + '.yaml')
        if os.path.isdir(old_dir):
            shutil.rmtree(old_dir, ignore_errors=True)
        if os.path.isfile(old_yaml):
            os.remove(old_yaml)
        logging.info('[Rank {}] Checkpoint cleanup: removed old checkpoint {}'.format(rank, old_dir))
```

**⚠️ 重要教訓（2026-08-01 發生）**：這個清理機制在 WSL 內部確實有效（`df -h` 看起來很正常，用量穩定），**但 Windows 端的 `ext4.vhdx` 照樣持續膨脹**。訓練 1287 句版本、用 `--deepspeed.save_states model+optimizer`（每個 checkpoint 7.6GB）跑到 20 個 epoch 時，C 槽從 163GB 憑空掉到只剩 64.9GB，WSL 內部卻只顯示用了 106GB（跟清理前後幾乎沒差）。**結論：刪除 WSL 內部檔案不保證 vhdx 會把那塊空間還給 host。清理機制只是必要條件、不是充分條件。**

處置方式（詳見下方「磁碟危機處置全記錄」）：改用 `--deepspeed.save_states model_only`（checkpoint 縮小到約 2GB，只存模型權重不存 optimizer state），大幅減緩（但**不保證完全消除**）膨脹速度。**以後任何會產生大量 checkpoint 的長時間訓練，建議預設就用 `model_only`，除非真的需要 optimizer state 來做精確續訓（本專案目前的續訓方式是用轉換後的 flat weights 當新的初始權重重新開始，本來就不需要 optimizer state）。而且訓練途中要主動排程定期檢查 Windows C 槽（例如每 10 epoch 提醒一次），不要等到訓練完才發現空間見底。**

---

### 資料準備流程

#### 79 句版本（已跑過，歷史紀錄，效果已被 1287 句版本取代）

轉換腳本 `prepare_finetune_data.py`（在 `~/CosyVoice/` 根目錄），把 Excel（檔名+文本兩欄，無標題列）轉成 Kaldi 格式：
```bash
python3 prepare_finetune_data.py \
    --excel 芙卡洛斯語音文字對照表.xlsx \
    --wav_dir "/mnt/c/Users/User/Documents/原神语音包6.3（中）.7z/原神语音包6.3（中）/芙卡洛斯" \
    --spk_id fukalos \
    --out_dir data/fukalos_train \
    --min_chars 8
```
這個版本現在**已無使用價值**，`exp/fukalos/` 和對應的 `pretrained_models/CosyVoice2-0.5B-fukalos-ep5/10/15` 都已在後續清理中刪除，只留這裡記錄過程。核心結論是「79 句（~9分鐘）資料量不足，模型只能複誦訓練句、無法泛化到新句子」——這個結論被下面的 1287 句實驗推翻了（不是資料量真的不夠，是原本那 79 句真的太少）。

#### 1287 句版本（目前有效版本，已完成，模型已產出）

素材路徑（Windows 端）：
- Excel：`C:\Users\User\Documents\芙寧娜語音文字檔案.xlsx`
- 音檔資料夾：`C:\Users\User\Documents\原神语音包6.3（中）.7z\原神语音包6.3（中）\芙宁娜`

換算成 WSL 路徑就是 `/mnt/c/Users/User/Documents/...`。這份素材是同一個角色（芙卡洛斯／芙寧娜）更完整的語音，檔名用雜湊值命名（例如 `4c466fb3d01174a0.wav`），格式跟 79 句版本一致（兩欄、無標題列），**`prepare_finetune_data.py` 完全不用改**。

完整管線（已跑過一次，可作為範本）：
```bash
# 1. 轉換 Excel + wav 成 Kaldi 格式
python3 prepare_finetune_data.py \
    --excel "/mnt/c/Users/User/Documents/芙寧娜語音文字檔案.xlsx" \
    --wav_dir "/mnt/c/Users/User/Documents/原神语音包6.3（中）.7z/原神语音包6.3（中）/芙宁娜" \
    --spk_id fukalos \
    --out_dir data/fukalos_train_1287 \
    --min_chars 8
# 結果：1287 筆原始資料 -> 1164 筆可用（123 筆文字太短被跳過，1 筆找不到對應音檔）

# 2. 抽 speaker embedding（很快，~13秒）
python3 tools/extract_embedding.py \
    --dir data/fukalos_train_1287 \
    --onnx_path pretrained_models/CosyVoice2-0.5B/campplus.onnx

# 3. 抽 speech token（慢，~15-16分鐘，務必背景執行或給長 timeout）
python3 tools/extract_speech_token.py \
    --dir data/fukalos_train_1287 \
    --onnx_path pretrained_models/CosyVoice2-0.5B/speech_tokenizer_v2.onnx
# 1164 句中有 1 句因為音檔超過 30 秒被跳過（"do not support extract speech token for audio longer than 30s"），正常現象

# 4. 打包成 parquet（記得先手動建立 des_dir，見上方已解決問題 #14）
mkdir -p data/fukalos_train_1287/parquet
python3 tools/make_parquet_list.py \
    --num_utts_per_parquet 1000 \
    --num_processes 1 \
    --src_dir data/fukalos_train_1287 \
    --des_dir data/fukalos_train_1287/parquet

# 5. train/dev 用同一份資料（資料量還是不足以另外切驗證集）
cp data/fukalos_train_1287/parquet/data.list data/fukalos_train_1287/train.data.list
cp data/fukalos_train_1287/parquet/data.list data/fukalos_train_1287/dev.data.list
```

---

### 訓練指令範本（含 tmux 正確寫法）

```bash
cd ~/CosyVoice
tmux new-session -d -s <session名稱> "
cd ~/CosyVoice
source /home/sean/miniconda3/etc/profile.d/conda.sh
conda activate cosyvoice
export PYTHONPATH=\$(pwd):\$(pwd)/third_party/Matcha-TTS:\$PYTHONPATH
torchrun --nnodes=1 --nproc_per_node=1 \
    --rdzv_id=<唯一識別碼> --rdzv_backend=c10d --rdzv_endpoint=localhost:1234 \
    cosyvoice/bin/train.py \
    --train_engine deepspeed \
    --config examples/libritts/cosyvoice2/conf/cosyvoice2.yaml \
    --train_data data/<資料夾>/train.data.list \
    --cv_data data/<資料夾>/dev.data.list \
    --qwen_pretrain_path pretrained_models/CosyVoice2-0.5B/CosyVoice-BlankEN \
    --onnx_path pretrained_models/CosyVoice2-0.5B \
    --model llm \
    --checkpoint <起始權重路徑，例如 pretrained_models/CosyVoice2-0.5B/llm.pt 或先前轉換好的 converted_xxx.pt> \
    --model_dir exp/<實驗名稱>/llm/deepspeed \
    --tensorboard_dir tensorboard/<實驗名稱>/llm/deepspeed \
    --ddp.dist_backend nccl \
    --num_workers 2 \
    --prefetch 100 \
    --pin_memory \
    --use_amp \
    --deepspeed_config examples/libritts/cosyvoice2/conf/ds_stage2.json \
    --deepspeed.save_states model_only 2>&1 | tee <log檔名>.log
"
```

**重要提醒**：
- 只有單張 GPU（RTX 5070 Ti，16GB VRAM），`--nproc_per_node=1` 固定；訓練中 VRAM 用量會逼近滿載（~15.9/16.3GB），是正常現象，不代表快 OOM
- `--deepspeed.save_states` **預設建議用 `model_only`**（除非真的需要 optimizer state 來做精確續訓），可以把每個 checkpoint 從 7.6GB 降到約 2GB，大幅減緩磁碟膨脹速度
- tmux 指令字串裡一定要先 `source /home/sean/miniconda3/etc/profile.d/conda.sh` 再 `conda activate`，否則 `conda activate` 是無效指令，`torchrun` 會找不到
- **`train.py` 每次啟動都會把 epoch/step 計數器重設為 0**（log 裡會看到 `start step 0 start epoch -1`），不管 `--checkpoint` 有沒有指定續訓權重。**這代表沒有真正的「接續 epoch 數」機制**——如果從某個 checkpoint 續訓，這一輪的 epoch 0 實際上是「累計 epoch = 上一輪的 epoch 數 + 這一輪的 epoch 數」，要自己心算/記錄累計進度，程式不會幫你算
- **一定要用 `tmux` 包住這個指令執行**，否則終端機視窗一關閉，訓練會被中斷。`.wslconfig` 已設定 `vmIdleTimeout=-1` 防止 WSL2 閒置自動關閉，但**這次訓練 1287 句版本時仍然在 epoch 78/80 遇到 WSL 整個被重啟中斷**（推測是 Windows 端重開機或睡眠，不是訓練本身出錯，log 裡沒有任何 Traceback/OOM），所以 tmux 只能保證「終端機視窗關閉不影響訓練」，**不能保證 WSL 本身不會被外部因素關掉**。訓練被中斷後，最後一個「完整寫入完成」的 checkpoint 還是可用的（判斷方式：log 裡有沒有看到對應 epoch 的 `Checkpoint epoch_N_whole is ready now!`），最新那個如果是寫到一半被切斷的（log 停在 `Saving ... zero_pp_rank_0_mp_rank_00_optim_states.pt...` 沒有接著的 `Saved`），要當成損毀檔案直接刪掉，往前一個 epoch 才是安全的
- 每次重新建立 `model_dir`（或沿用同一個 `model_dir` 跑新一輪），`zero_to_fp32.py` 會被 DeepSpeed 重新複製一份全新、未修改的版本進去，`weights_only=False` 的 sed 修改需要重新套用一次才能轉換 checkpoint

---

### Checkpoint 轉換為推論可用格式

```bash
cd ~/CosyVoice/exp/<實驗名稱>/llm/deepspeed/
sed -i 's/torch.load(file, map_location=device)/torch.load(file, map_location=device, weights_only=False)/' zero_to_fp32.py
sed -i 's/torch.load(f, map_location=device)/torch.load(f, map_location=device, weights_only=False)/' zero_to_fp32.py
python3 zero_to_fp32.py . converted_epochN.pt -t epoch_N_whole
```

轉換出來的 `converted_epochN.pt` 是純 state_dict（純 tensor，沒有自訂 class，`torch.load` 在 PyTorch 2.6+ 預設的 `weights_only=True` 下可以直接讀，不會報錯），可以：
1. 當作 `--checkpoint` 參數餵給下一輪訓練，作為續訓的起始權重
2. 複製到某個模型資料夾底下取代 `llm.pt`，拿來做推論（因為 `CosyVoice2.__init__()` 寫死去讀 `{model_dir}/llm.pt`，不支援單獨指定子模型路徑）

**評估多個 checkpoint 時的省空間做法**：不要每個 epoch 都複製一份完整的 5.3GB 模型資料夾（79 句版本早期是這樣做的，很浪費空間）。**建議做法是只建立「一個」共用的測試模型資料夾（完整複製一次 `CosyVoice2-0.5B`），每次測試前用 `shutil.copy` 把要測的 `converted_epochN.pt` 蓋掉裡面的 `llm.pt` 就好**，一次只需要 5.3GB，不用 N 份：
```python
shutil.copy(f'exp/xxx/llm/deepspeed/converted_epochN.pt', f'{shared_model_dir}/llm.pt')
cosyvoice = CosyVoice2(shared_model_dir, load_jit=False, load_trt=False, fp16=False)
```

---

### 磁碟危機處置全記錄（2026-08-01，供未來參考完整流程）

訓練到累計 epoch 20 時，使用者回報「C槽剩64.9GB」，比壓縮 vhdx 後的 163GB 少了將近 100GB，但 WSL 內部 `df -h` 只顯示用了 106GB（跟清理前後幾乎沒差）。這證實了 vhdx 只增不減的問題又發生了。處置步驟：

1. **安全停止訓練**：因為 epoch 20 剛好是 5 的倍數（會被清理機制永久保留），可以放心在這個點停下來不會遺失進度。`tmux send-keys -t <session> C-c` 之後 `tmux kill-session`，如果行程沒完全退掉要 `pkill -9 -f "cosyvoice/bin/train.py"` 強制清乾淨（連帶確認 `nvidia-smi` 顯示 VRAM 已釋放）
2. **轉換該 epoch checkpoint 成 flat weights**（見上方轉換指令），這樣就有一份可以續訓的起點，不再需要原本 7.6GB 的分散式 checkpoint 資料夾
3. **刪掉所有原始 deepspeed checkpoint 資料夾**（`epoch_*_whole`、`init`），只留轉換出來的 flat `.pt` 檔案，大幅縮減 WSL 內部佔用（這次從 51GB 降到 1.9GB）
4. **請使用者在 Windows 端手動壓縮 vhdx**（這步驟必須由使用者在 Windows PowerShell 操作，Claude Code 不能自己執行 `wsl --shutdown`，因為那樣會把自己所在的 WSL session 也關掉）：
   ```powershell
   wsl --shutdown
   ```
   然後開啟系統管理員權限的 `diskpart`：
   ```
   select vdisk file="C:\Users\User\AppData\Local\wsl\{b1ea90de-0b1c-4c4a-9a58-f407c0897903}\ext4.vhdx"
   attach vdisk readonly
   compact vdisk
   detach vdisk
   exit
   ```
5. **改用 `model_only` 續訓**：從轉換好的 flat weights 當 `--checkpoint`，`--deepspeed.save_states model_only`，沿用同一個 `model_dir`（記得先刪掉裡面殘留的 `latest` 指標檔避免混淆）
6. **設定定期提醒**：每完成 N 個 epoch 就提醒使用者去 Windows 端確認一次 C 槽空間，不要等到訓練全部跑完才發現又见底。這次用背景 Monitor 每 10 epoch 提醒一次，證實 `model_only` 確實讓膨脹速度慢下來很多（雖然沒有完全消失）

這一整套流程之後如果又遇到磁碟危機，可以直接照做。

---

### 目前已驗證的核心結論（2026-08-03 更新，取代舊結論）

1. **學習率問題已徹底解決**，不再是問題來源
2. **訓練本身能正常收斂**：無論 79 句或 1287 句版本，loss/accuracy 都在訓練初期（約 epoch 15-22）就會快速收斂到 accuracy ~99-100%
3. **79 句（~9分鐘）版本的核心問題已確認是資料量不足**：模型能完美複誦訓練句，但新句子只有開頭幾字清楚、後面模糊，效果跟 zero-shot 沒兩樣，跟訓練 epoch 數無關（測過 4、5、6、7、10、15、40 epoch 都一樣）
4. **1287 句（實際可用 1164 句）版本已證實解決了這個問題**：橫跨累計 epoch 20~97 的多個 checkpoint 測試、總共約 26 句涵蓋各種類型的全新句子（長句、疑問句、情緒句、數字、中英混雜、指令句、短句等），**幾乎每個字都清晰自然**，跟 79 句版本的效果差異非常明顯
5. **選定最終模型**：累計 epoch 97（對應 `exp/fukalos_1287/llm/deepspeed/converted_r2_epoch77.pt`），已整理成完整可推論的模型目錄 `pretrained_models/CosyVoice2-0.5B-fukalos-final/`
6. **已知的小限制**：
   - 極少數新句子開頭偶爾會有輕微氣音/類似笑聲的雜音，測試中發現同一句子在不同 checkpoint（epoch 81 跟 97）都會觸發，判斷比較像是 zero-shot 取樣本身的隨機雜訊、或該句子開頭音素跟 prompt 音檔的交互作用，不是特定 checkpoint 的訓練缺陷
   - 有一句刻意設計的長複合句（換主題子句，例如「上午十點有會議...晚上別忘了買牛奶回家」這種轉折），在轉折處偶爾語氣會怪怪的，同樣是兩個 checkpoint 都有，判斷是長句韻律建模本身的通病，不是這個模型獨有的問題。**建議 `my-ai-butler` 串接時，如果要合成的文字偏長，可以在應用層先拆成較短的句子再送進 TTS，繞開這個問題**

---

### 目前產出物一覽

- **最終模型**：`~/CosyVoice/pretrained_models/CosyVoice2-0.5B-fukalos-final/`（llm.pt 已替換成累計 epoch 97 的權重，其他檔案跟原版 CosyVoice2-0.5B 相同），用法：
  ```python
  import sys
  sys.path.append('third_party/Matcha-TTS')
  from cosyvoice.cli.cosyvoice import CosyVoice2
  cosyvoice = CosyVoice2('pretrained_models/CosyVoice2-0.5B-fukalos-final', load_jit=False, load_trt=False, fp16=False)
  for _, j in enumerate(cosyvoice.inference_zero_shot(要合成的文字, PROMPT_TEXT, PROMPT_WAV, stream=False)):
      # j['tts_speech'] 是 tensor，搭配 cosyvoice.sample_rate 存成 wav
  ```
  其中 `PROMPT_TEXT`/`PROMPT_WAV` 是 zero-shot 用的參考音檔+對應文本，目前用的是 `./asset/fukalos_prompt.wav`，文本是 `放心，你要做的，不是让自己变成真正的神明的样子，你只要扮演人类想象中神明的样子就好了。`
- **保留的中間產物**（`exp/fukalos_1287/llm/deepspeed/` 底下）：6 個轉換過的 flat checkpoint（累計 epoch 20/21/41/61/81/97），供之後想重新比較或選別的 epoch 時使用，不用重新訓練
- **測試腳本**（repo 根目錄）：`test_eval_1287.py`（第一輪，6 epoch × 複誦句/單一新句）、`test_eval_1287_multi.py`（第二輪，2 epoch × 5 個含「我」字的新句）、`test_eval_1287_round2.py`（第三輪，2 epoch × 8 個貼近 butler app 場景的句子），可以參考這些腳本的寫法測試新句子
- **測試音檔**：已複製一份到 Windows 端 `C:\Users\User\Documents\fukalos_eval_1287\`，方便使用者用 Windows 播放器直接聽

---

### 下一步建議

1. ✅ **把 `pretrained_models/CosyVoice2-0.5B-fukalos-final/` 整合進 `my-ai-butler` 專案**，作為正式的 TTS 引擎（已完成，見 `tts_service/butler_tts_server.py`）
2. ✅ **長句要在應用層先拆短**，避開已知的長句轉折語氣問題（已完成：`utils/text.py` 的 `preprocess_for_tts()` 加上第 2 章的 `SentenceSegmenter`）
3. 如果之後想進一步微調品質，可以考慮：
   - 針對開頭氣音/雜音的問題，嘗試換一個更乾淨、更短的 prompt 參考音檔測試看看是否能改善
   - 目前只測試了 26 句左右，如果 `my-ai-butler` 實際使用中發現特定類型的句子效果不好，可以用同樣的方法論（`test_eval_1287*.py` 的寫法）針對性測試
4. 硬碟部分沒有急迫性，但如果使用者之後還要在這台機器上跑其他大量寫入的任務（例如再訓練其他角色），建議先確認一次 C 槽空間、必要時壓縮 vhdx

---

### 其他背景資訊（可能用得到）

- 使用者對 `my-ai-butler`（會用到這個微調完成的 TTS）的其他架構決策（LLM provider、視覺感知等）不在這份文件範圍內，如果需要可另外詢問使用者或查閱該專案的 `memory.md`
- 使用者先前有考慮過雲端 TTS 方案（ElevenLabs），因訂閱費與聲音克隆條款限制（只能克隆自己或授權聲音，無法使用遊戲角色配音）而放棄，改採本地 CosyVoice2 方案
- 使用者對過程中反覆出現的環境問題有一定的疲勞與挫折，請在解決問題時盡量一次到位、減少反覆試錯，遇到不確定的地方寧可先查證（讀原始碼、搜尋文件）再動手，避免重蹈覆轍

---

## 2. 任務八：句級串流並行 TTS 管線

> **現況：✅ 完成。**
> - 斷句：[backend/services/sentence_segmenter.py](../backend/services/sentence_segmenter.py)
> - 平行合成、依序送出：[backend/services/tts_task_queue.py](../backend/services/tts_task_queue.py)
> - 串接：[backend/conversation.py](../backend/conversation.py) 的 `run_turn_streaming`（`chat_stream` → `_emotion_then_text` → `SentenceSegmenter` → 逐句 `TTSTaskQueue`，依序 emit `reply_chunk` / `audio`）
> - 測試：`tests/test_sentence_segmenter.py`、`tests/test_tts_task_queue.py`
> - `faster_first_response` 目前是開啟的（commit `fcff46d`）。
>
> 原本規劃（`my-ai-butler-refactor-plan-v2.md` 的追加任務）參考 `Open-LLM-VTuber` 的實作模式，但不照抄，改寫成符合本專案服務介面層（抽象基底類別 + factory）的版本。原文的程式骨架已經被實際實作取代，這裡不再保留，以原始碼為準。

### 背景與動機

原本的流程是 **LLM 整段回應生成完、才把全文送給 TTS 合成、合成完才播放**。使用者從送出訊息到聽到第一個聲音的等待時間 = LLM 生成全文時間 + TTS 合成全文時間，兩段是序列疊加的。

參考專案把這兩段改成管線化、可平行處理，讓「開始聽到聲音」的時間縮短到只需要「LLM 生成第一句 + 這一句的 TTS 合成」，後續句子在背景平行合成，不會拖慢第一句的播放。

### 參考實作（`references/Open-LLM-VTuber/src/open_llm_vtuber/`）

1. `utils/sentence_divider.py`：`SentenceDivider` 如何用增量方式處理 token 串流、如何判斷一句話已完整（含縮寫例外處理、`faster_first_response` 的逗號優先切法）。
2. `conversations/tts_manager.py`：`TTSTaskManager` 如何用 `_sequence_counter` / `_next_sequence_to_send` 搭配 `asyncio.Queue`，做到「平行合成、依序送達」。
3. `agent/transformers.py`：用 decorator 疊加（斷句 → 表情擷取 → 顯示文字處理 → TTS 前處理）串接管線的思路。僅供理解概念，本專案改用 service 的方法呼叫鏈實作同樣邏輯。

### 設計規格

**`services/sentence_segmenter.py`**
- 接收 LLM 逐 token 的非同步串流，即時判斷句子邊界，一句話完整就立刻 yield，不等後續文字。
- 中文斷句以句尾標點（。！？）為主，需處理網址、縮寫等會誤判邊界的情況。
- `faster_first_response: bool`：開啟時，第一個片段遇到逗號就可以提前切出，犧牲語意完整性換取更快的首句延遲。

**`services/tts_task_queue.py`**
- 每一句建立獨立的非同步 TTS 合成任務，任務彼此平行執行。
- 用序號標記順序：即使句子 3 比句子 2 先合成完，也要等句子 2 送出後才送句子 3。
- 與任務九的打斷機制介接：收到中斷信號時，清空佇列並取消所有未完成的合成任務。

### 整合點

- `SentenceSegmenter` 接在 LLM provider 抽象層的輸出之後。
- `TTSTaskQueue` 內部呼叫 CosyVoice2 TTS 介面。
- 音檔送到前端後，對嘴沿用既有邏輯（現在是 Live2D 引擎的 `model.speak(blobURL)`）。

### 驗收標準（pytest）

1. 模擬 LLM 用多個不等長的 chunk 吐出含 3 句話的文字（句子邊界跨 chunk），斷言切出剛好 3 句、內容正確。
2. 用 `asyncio.sleep` 讓 3 句的合成時間刻意錯開（句子 3 最快、句子 1 最慢），斷言 `on_audio_ready` 的呼叫順序仍是 1 → 2 → 3。
3. `faster_first_response=True` 時，第一句含逗號的文字會被提前切出一個片段。
4. 呼叫 `cancel_all()` 後，未完成的任務確實被取消，且不會有殘留的 callback 被觸發。

### 邊界情況

- LLM 輸出完全沒有標點（例如程式碼區塊）時不能無限等待，要有最大緩衝長度或超時，超過就強制切出。
- 空白或純標點的句子（例如只回一個表情符號）要安全跳過，不觸發 TTS。

---

## 3. 任務九：語音打斷（Barge-in）機制

> **現況：✅ 完成，但預設關閉打斷。**
> - VAD 在前端（[index.html](../index.html) 的 `vadCfg`），目前預設值 `threshold 0.006 / hits 2 / misses 18 / graceMs 400 / prerollMs 300`。
> - **預設半雙工**：她回覆期間麥克風不收音，避免被她自己的聲音誤觸發打斷（commit `5f1b5e3`、`aba8ae5`）。
> - 打斷可以開啟（`bargeIn: true`，可在設定視窗切換或 Console `vadTune({ bargeIn: true })`），開啟時音量門檻和平常相同（跟著靈敏度滑桿），只多要求連續 5 格（`bargeHits 5`，約 160ms）。2026-12-08 起拿掉了原本另設的 `bargeThreshold 0.03`：實測戴耳機時麥克風幾乎收不到她的聲音，0.03 反而讓正常音量的插話插不進去。用喇叭外放會自我打斷，需戴耳機。
> - 麥克風關掉 `echoCancellation`，否則會把播放聲音一起壓掉（commit `c79a5b2`）。
> - 「取消上一輪、開始新一輪」的決策後來抽到 [backend/conversation_manager.py](../backend/conversation_manager.py)（自由對話 Phase 1）。
> - 原文的程式骨架（`VADInterface`、`ConversationSupervisor`）已被實際實作取代，這裡不再保留。

### 背景與動機

沒有打斷機制時，使用者在 AI 講話途中開口，AI 還是會自顧自把整句講完，體感像在跟一個不會聽人說話的機器對話，對陪伴類應用是致命傷。

參考專案用輕量 VAD 持續監聽麥克風，偵測到使用者開始說話時，立刻取消整條回應鏈（LLM 生成、任務八的 TTS 佇列、尚未送出的音檔全部一起砍掉），而不是讓它們在背景繼續空轉。

### 參考實作

1. `references/Open-LLM-VTuber/src/open_llm_vtuber/vad/silero.py`：`StateMachine` 的 IDLE / ACTIVE / INACTIVE 三態，用「連續命中/連續漏失次數」加滑動平均避免環境雜音誤觸發（他們是連續 3 次判定語音才開始、連續 24 次靜音才結束）。
2. `references/Open-LLM-VTuber/src/open_llm_vtuber/websocket_handler.py` 的 `_handle_interrupt` 與 `current_conversation_tasks`：用 `Dict[client_uid, asyncio.Task]` 追蹤每個使用者正在跑的對話任務，收到打斷就直接 `task.cancel()`，不需要一個個元件去停。

### 設計規格

本專案是單一使用者的桌面應用，可以比參考專案簡單：
- VAD 做成可替換的介面（之後換模型不影響上層）。核心是分塊偵測語音、用「連續命中次數」門檻判斷「開始說話」和「說完話」兩個事件。
- 不需要 `Dict[client_uid, task]`，一個 `current_turn_task: Optional[asyncio.Task]` 就夠。
- 偵測到「開始說話」時：若 `current_turn_task` 還在跑就 `.cancel()`，同時呼叫 `TTSTaskQueue.cancel_all()`，並通知前端立刻停止播放。

### 整合點

- 打斷管理是任務八 `TTSTaskQueue` 與整條 LLM 對話流程的上層。
- 被打斷的那句要不要記進對話歷史：參考專案把已說出口的部分標成 `"...[被使用者打斷]"` 存進記憶，讓 LLM 下一輪知道自己被打斷過。建議沿用，屬於記憶處理範圍。

### 驗收標準（pytest，mock VAD 與 TTS）

1. 一輪對話正在執行時觸發 `SPEECH_START`，斷言 `current_turn_task` 被 cancel、`TTSTaskQueue.cancel_all()` 被呼叫。
2. 沒有進行中的任務時觸發 `SPEECH_START`，不會拋出例外。
3. 連續兩次 `start_turn()`（使用者連續打斷兩次），每次都正確中斷前一輪，最後只剩最新一個任務在跑。

### 邊界情況

- 避免清喉嚨或環境雜音被誤判成打斷：先用機率門檻加「連續 N 次偵測到語音才觸發」起步，有誤觸發再加 dB 門檻或滑動平均。
- 打斷與取消要同步且立即：`TTSTaskQueue.cancel_all()` 必須在偵測到 `SPEECH_START` 的同一個事件迴圈 tick 內呼叫，避免「使用者已經在講話，AI 還在念完當前這句」。

---

## 4. 對話自然度（去除「像 AI」的感覺）

> **現況：⏳ 階段一（提示詞）大致完成；階段二（LoRA 微調）未開始。**
> 問題：qwen2.5:7b 靠提示詞驅動人設，講話僵硬、書面語、缺乏常識，帶有「僞人感」，常用一般人不會用的詞。
> 另外，「嚴格回合制」是像 AI 的結構性原因，另見 [plan-freeform-conversation.md](../plan-freeform-conversation.md)。

### 4.1 為什麼純提示詞救不了「僞人感」

- **RLHF 對齊的底層拉力**：7B 模型在對齊訓練時被塑造成「客服助理」語氣，閒聊情境下的機率分布仍傾向正式、書面、資訊完整的回答，提示詞很難完全蓋過。
- **中文口語資料密度低**：中文語料裡口語對話的比例本來就比英文低，模型更容易退回書面語，在中文角色扮演上更明顯。
- **指令遵循能力有限**：7B 級模型的指令遵循較弱，人設描述太長、太抽象時，效果會隨對話輪數增加而稀釋。

**結論**：提示詞優化有效但有天花板，真正的解法是把人設練進權重（微調）。

### 4.2 關鍵取捨

- **提示詞治標**：品質提升，但 few-shot 變多 → prompt 變大 → 首 token 略慢。
- **LoRA 治本**：人設練進權重 → prompt 可以大幅精簡 → **品質和速度都提升**，這才是真正想要的。
- 不影響品質的純速度技巧：system prompt 的**穩定內容放最前、動態內容放最後**，讓 Ollama 快取穩定前綴。

### 4.3 階段一：提示詞治標  ✅ 大致完成

檔案：[backend/services/llm/prompts.py](../backend/services/llm/prompts.py)、[backend/services/llm/providers/ollama_provider.py](../backend/services/llm/providers/ollama_provider.py)

| 項目 | 原計畫 | 現況 |
|---|---|---|
| few-shot 範例 | 從 3 組擴到 8–10 組，涵蓋閒聊、被吐槽、關心主人、傲嬌、被打斷、主人沉默、深夜疲累等情境。用範例取代抽象描述，效果遠大於「請用輕鬆自然的語氣」這類指令 | ✅ 已有 10 組（早安、被吐槽、累了、道謝、稱讚、沉默、深夜、無聊、問她在幹嘛、先去忙） |
| 詞彙黑名單 | 明列禁用 AI 助理腔：「首先」「其次」「總的來說」「值得注意的是」「作為一個」「我建議」「希望能幫到你」「有什麼可以幫你的嗎」「總而言之」等 | ✅ 已寫進角色卡 |
| sampling 參數 | temperature 0.4 → 0.8–0.9（筆記建議 0.8–1.0），加 repetition_penalty（Ollama 的 OpenAI 端點可用 `extra_body={"repeat_penalty": 1.1}` 或標準 `frequency_penalty`） | ✅ 實際採 temperature **0.7**（`CHAT_TEMPERATURE`，可用環境變數調整）+ `frequency_penalty=0.3`，本地與雲端 provider 都有 |
| prompt 結構（純速度） | 角色卡、few-shot 等穩定內容放前面；身心狀態、視覺、記憶等每輪會變的放最後 | ✅ `get_dynamic_system_prompt` 已照這個順序 |

**驗收**
- 主觀：回覆更口語、少 AI 腔。
- 客觀：黑名單詞出現率明顯下降；空回覆率不上升；情緒標記格式不亂。

### 4.4 階段二：LoRA 微調治本  🔴 未開始

> 把人設練進權重後，system prompt 可以精簡掉大半 few-shot → 品質更穩、首 token 更快。

**訓練成本釐清**

| 類型 | 說明 | 需不需要 |
|---|---|---|
| 從零 Pretrain | 從零學語言能力，需要幾兆 token 語料、千張級 GPU、數百萬美元 | ❌ 不需要，這是 Qwen / Llama 官方在做的事 |
| 全參數微調 | 調整全部 70 億參數，VRAM 需求約為模型大小 4 倍以上（60GB+） | ❌ 沒必要，消費級顯卡跑不動 |
| **LoRA / QLoRA 微調** | 只訓練插入的小型低秩矩陣，凍結 99%+ 原參數；7B + 4-bit 量化可壓到 8–16GB VRAM | ✅ **要做的是這個**，RTX 5070 Ti 跑得動 |

**資料來源：「蒸餾」的實務做法**

嚴格定義的蒸餾是讓小模型逼近大模型的輸出分布（甚至對齊 logits），實務上用簡化版：

1. **生成合成資料**：用大模型（Claude / GPT）依芙寧娜人設 prompt，大量生成 in-character 對話（數百到數千組）。
2. **人工篩選**：砍掉不像角色、太生硬的範例。
3. **整理格式**：instruction-tuning 格式（ChatML 或 `{"instruction": ..., "output": ...}`），**保留本專案的 `[emotion]台詞` 輸出格式**，讓微調後仍相容現有 pipeline。
4. **QLoRA 微調**：對 qwen2.5:7b 做 SFT，環境沿用 WSL2 + conda（類似 CosyVoice 的安裝經驗，見第 1 章的環境踩坑紀錄）。
5. **部署**：LoRA adapter 用 Ollama Modelfile 的 `ADAPTER` 載入，或合併權重後 `ollama create`。
6. **精簡 prompt**：微調生效後，把 `prompts.py` 的 few-shot 縮到最少，換取首 token 提速。

**可用工具**
- **unsloth**：針對消費級顯卡優化，速度快、省記憶體，建議先用這個上手。
- **axolotl**：設定彈性大，適合後續客製化。
- **LLaMA-Factory**：介面友善，對 Qwen 系列支援完整。

**預估工作量**
- 資料量：幾百到幾千組對話範例。
- 訓練時間：單輪約數十分鐘到數小時（依資料量與硬體）。

**驗收**
- 主觀：不需要一堆 few-shot 也能穩定貼人設、口語自然。
- 客觀：LLM 首句延遲下降（prompt 變小）；黑名單詞幾乎不出現。

**待辦**
- [ ] 撰寫角色人設 prompt，請大模型生成合成對話資料
- [ ] 人工篩選整理資料集
- [ ] 選定微調工具（建議先試 unsloth）
- [ ] 在 WSL2 環境安裝 LoRA 微調工具鏈
- [ ] 跑第一輪 LoRA 微調，人工評估效果

### 4.5 建議順序

先做階段一（快、可逆、當天有感，✅ 已完成）；穩定後再評估是否投入階段二 LoRA。LoRA 才是品質和速度雙贏，但工程量大。

---

## 5. CosyVoice2 TensorRT 加速

> **現況：🔴 延後，一定要記著。** 目前 TTS 已用 `add_zero_shot_spk` 預快取說話人（13–15 秒 → 約 2–5 秒，RTF 約 0.5–0.6）。
> TensorRT 是「讓合成本身更快」唯一的實質槓桿，但投入大、風險高，所以排到後面。
> ⚠️ 第 1 章「已解決的環境問題 #4」記錄過：`tensorrt-cu12` 系列套件當初在這台機器上就裝不起來，被從 `requirements.txt` 註解掉。開工前先從這裡查起。

### 目標

合成速度再快約 1.5–2 倍（RTF 0.6 → 約 0.3–0.4），縮短單句合成時間。

### 原理

CosyVoice2 的 TRT 只加速 **flow-matching 的 estimator / decoder** 那段（不是整條 pipeline），把該模組匯出成 TensorRT engine（fp16）取代 PyTorch 執行。

### 前提與風險（都要先確認）

- 在 WSL 的 `cosyvoice` conda 環境內建 engine。
- **版本綁死**：TensorRT、CUDA、torch 必須互相相容，而且要支援 **RTX 5070 Ti（Blackwell / sm_120）**。這張卡很新，TRT 版本要夠新才有 sm_120 kernel，否則建不起來。
- engine 綁定 GPU 型號和 TRT 版本，換卡或升級都要重建。
- 音質可能因 fp16 或近似運算而輕微變化，需要聽感驗證。

### 步驟

1. 查 CosyVoice repo 的 TRT 匯出方式（通常在 `cosyvoice/bin/` 的 export 腳本，或 README、官方 issue 的 TRT 說明）。
2. 在 WSL 裝對應版本的 `tensorrt`（pip wheel 或 tar），確認與現有 torch nightly 相容、支援 sm_120。
3. 匯出 flow decoder 的 TRT engine（fp16），放到模型目錄。
4. 在 `tts_service/butler_tts_server.py` 把 `CosyVoice2(..., load_trt=True)` 打開，確認 engine 有載入。
5. 量 RTF（對比現在約 0.6），A/B 聽音質。

### 退場條件

- 建不起來（sm_120 不支援、版本衝突）→ 維持 `load_trt=False`（現狀，可用）。
- 音質退化 → 退回。

### 驗收

- 單句合成時間明顯下降（RTF < 0.4）。
- 音色、咬字與現在無明顯差異。

### 備選（TRT 太難時）

CosyVoice `stream=True` 邊生成邊吐音檔塊，讓第一個聲音更早出來。但要把 HTTP 改成串流、前端改成漸進播放，屬於架構改動。
