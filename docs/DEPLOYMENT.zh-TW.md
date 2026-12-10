# 部署

> 語言：[English](DEPLOYMENT.md) · **繁體中文**

說明日曆如何安裝到 Raspberry Pi 上、如何更新，包括建置 release、發布、準備新的 SD 卡，以及在運作中的裝置上安裝 release。內容寫成可以照步驟操作，給人看，也給在這個 repo 裡工作的 AI agent 看。

---

## 組成

| 元件 | 位置 | 在哪裡執行 |
|---|---|---|
| Release 建置 | `python -m gcal_epd.build_release`（`src/gcal_epd/build_release.py`、`infrastructure/release/artifacts.py`） | Mac 或 CI |
| Release PR 與 tag | `.github/workflows/release-please.yml`、`release-please-config.json`、`.release-please-manifest.json` | GitHub Actions |
| Release workflow | `.github/workflows/release.yml`，合併 release PR 時被呼叫（或手動推 `vX.Y.Z` tag 時觸發） | GitHub Actions |
| 簽章 | `deploy/release/sign.sh`，金鑰 `~/.ssh/e-pages-release`，公鑰列在 `deploy/release/allowed_signers` | 只在維護者的 Mac 上 |
| SD 卡準備 | `deploy/sdcard/prepare.sh` | 插著 SD 卡的 Mac（或 Linux 電腦） |
| 首次開機 | `deploy/sdcard/firstboot.sh`，由 cloud-init 執行一次 | Pi |
| Release 安裝程式 | `python3 -m gcal_epd.releases`（`src/gcal_epd/releases.py`、`infrastructure/release/`） | Pi，以 root 執行 |
| OTA 自動更新 | `releases update`（`infrastructure/release/updater.py`），每次刷新前由 `epd-update.service` 執行 | Pi，以 root 執行 |
| Units | `deploy/install.sh`（由安裝程式以 `--yes` 呼叫） | Pi |

一個 release 發布成四個檔案：

| 檔案 | 內容 |
|---|---|
| `e-pages-<label>.tar.gz` | 已 commit 的程式碼（`git archive HEAD`），加上標示版本的 `RELEASE` 檔 |
| `e-pages-<label>-wheels-cp313-linux_armv6l.tar` | 所有 Python 套件，預先為 Pi Zero（ARMv6、Python 3.13）編譯好 |
| `e-pages-<label>-sdcard.zip` | 給新卡用的 `epd-bundle/`：程式碼、`wheels/`、`debs/`、`firstboot.sh` |
| `SHA256SUMS`（+ `SHA256SUMS.sig`） | 上面三個檔案的校驗碼，以及維護者對它的簽章 |

`<label>` 在 commit 有 `vX.Y.Z` tag 時是 `X.Y.Z`，否則是 `X.Y.Z+g<commit>`。

在 Pi 上，各版本並排存放：

```
/opt/e-pages/releases/<label>/   程式碼和它自己的 .venv（root 擁有，app 只能讀）
/opt/e-pages/current  -> releases/<label>   systemd units 執行的版本
/opt/e-pages/previous -> releases/<label>   rollback 回到的版本
/opt/e-pages/data/               這台裝置自己的檔案：ics_feeds.toml、config.local.toml、preview.png
```

安裝程式在執行中的版本旁邊建置新版本。新版本必須能 import、能以 app 使用者身分開啟 GPIO chip、回報的版本名稱正確，才會切換 `current`；上一個版本保留給 rollback。更新永遠不會取代 `data/`。

---

## 設定一台新裝置

需要：裝好 Waveshare 7.3" (F) 面板的 Pi Zero W/WH、一張 microSD 卡（8 GB 以上），以及裝了 [Raspberry Pi Imager](https://www.raspberrypi.com/software/) 的 Mac 或電腦。安裝過程 Pi 不需要網路，Wi-Fi 之後再用手機設定。

### 1. 用 Imager 寫入 SD 卡

- 裝置：**Raspberry Pi Zero**（Zero W/WH）。
- 作業系統：**Raspberry Pi OS (other) → Raspberry Pi OS Lite (32-bit)**，Trixie 版。不要選 64-bit：Pi Zero 是 ARMv6 CPU。
- 自訂設定：
  - 主機名稱，例如 `epaper`；
  - **使用者名稱**和密碼（app 會以這個使用者執行）；
  - 時區；
  - 如果之後要登入，開啟 SSH 並放入你的公鑰；
  - Wi-Fi：可不填。沒填的話，裝置會開自己的設定熱點。

Imager 完成後，把卡拔出再插回去，讓電腦掛載開機分割區（Mac 上是 `/Volumes/bootfs`）。**這時還不要把卡放進 Pi：**cloud-init 只在第一次開機時讀取下面的設定。

### 2. 把日曆加到卡上

在同一台電腦上，從這個 repo 的 checkout 執行：

```bash
bash deploy/sdcard/prepare.sh --release v0.2.0     # 已發布的 release
```

或者，要安裝還沒發布的程式碼（測試中的分支）：

```bash
venv/bin/python -m gcal_epd.build_release          # 會印出 dist/<label>/
bash deploy/sdcard/prepare.sh --bundle dist/<label>/e-pages-<label>-sdcard.zip
```

`prepare.sh` 會：

1. 把 `epd-bundle/` 複製到開機分割區（約 25 MB）；
2. 在 `config.txt` 開啟 SPI（面板用的匯流排）和 I2C（PiSugar 電池用的匯流排）；
3. 在 `cmdline.txt` 設定 Wi-Fi 國家（`--country`，預設 `TW`）；
4. 在 Imager 產生的 `user-data` 中加入：以 Imager 建立的使用者執行 `epd-bundle/firstboot.sh`，完成後重新開機。

選項：分割區掛在別處時用 `--boot DIR`；release 還沒簽章時用 `--allow-unsigned`。它會拒絕已經開機過的卡，也會拒絕簽章或校驗碼不符的 release。

### 3. 首次開機

退出 SD 卡，放進 Pi，接上電源。Pi Zero 的首次開機約需 10 分鐘，期間面板保持空白：

1. cloud-init 建立使用者，然後執行 `firstboot.sh`；
2. `firstboot.sh` 用 `dpkg` 安裝 `debs/`（Pillow 需要的函式庫、watchdog、PiSugar 的 `pisugar-server` 和 `pisugar-poweroff`），再用附帶的 wheels、在沒有網路的情況下執行 release 安裝程式。pisugar-server 設定為 PiSugar 3、只聽 127.0.0.1、不開網頁介面（它的預設值會讓同網路的任何人都能把 Pi 關機）。沒有接 PiSugar 時它找不到電路板，Pi 就一直開著；
3. 安裝程式建置 `/opt/e-pages/releases/<label>`，切換過去，並安裝 systemd units；
4. cloud-init 重新開機。

重新開機後，面板顯示 Wi-Fi 設定的 QR code（如果在 Imager 設了 Wi-Fi，則顯示日曆設定畫面）。接下來照面板指示操作，參考 [Wi-Fi 設定](../README.zh-TW.md#wi-fi-設定)與[日曆網址](../README.zh-TW.md#日曆網址)。

每次日曆刷新時，所有日曆與天氣共用 90 秒抓取預算：連線最多 10 秒、
每次讀取最多 30 秒、含本文的請求期限為 40 秒。預算用完便跳過剩餘來源，
讓面板畫出已抓到的結果。

### 4. 面板一直空白時

把卡插回電腦，讀開機分割區上的 `epd-firstboot.log`：最後一行會是 `=== done`，或是 `FAILED ... at line N`。用 SSH 的話：

```bash
sudo cat /var/log/epd-firstboot.log
sudo cloud-init status --long
python3 -m gcal_epd.releases list 2>/dev/null || ls -l /opt/e-pages
journalctl -b -u epd-wifi-setup -u gcal-epd --no-pager | tail -50
```

要重跑首次開機，用 Imager 重新寫入 SD 卡，從步驟 1 重來（cloud-init 每張卡只執行一次 `user-data`）。

---

## 發布 release

Release 從 `develop` 發布。版本號和 tag 都不用自己改、自己打。

1. 用 [Conventional Commits](https://www.conventionalcommits.org/) 格式的訊息把 pull request 合併進 `develop`。只有 `feat:`、`fix:` 和破壞性變更會產生 release。`feat:` 產生 minor 版本，`fix:` 產生 patch 版本。1.0 之前，破壞性變更（任何類型後加 `!`，或 `BREAKING CHANGE:` footer）只升 minor。`docs:`、`perf:`、`revert:`、`deps:`、`build:`、`chore:`、`ci:`、`refactor:`、`style:`、`test:` 不會產生 release，也不會列在 changelog（破壞性變更除外）。所以裝置需要拿到的改動要有 `fix:` 或 `feat:` commit，revert 和相依套件更新也一樣。git 預設的 `Revert "..."` 標題不會產生任何 release。`Release-As: X.Y.Z` footer 仍會強制產生 release。changelog 的行來自 commit，合併分支裡的也算。如果 merge commit 的訊息重複了 PR 標題，同一件事會再列一次：合併時把內文留空（`gh pr merge N --merge --body ""`）。

2. [release-please](https://github.com/googleapis/release-please-action)（`release-please.yml`）會維持一個開著的 release PR：`chore(develop): release X.Y.Z`。它修改 `pyproject.toml` 的 `version`、`CHANGELOG.md` 和 `.release-please-manifest.json`；這三處不要手動改。這個 PR 是用 workflow 自己的 token 開的，所以它的 CI 會等待核准：在 PR 上按 **Approve workflows to run**。

3. 想發布時，合併 release PR。release-please 會在 merge commit 打上 `vX.Y.Z` tag、建立**草稿（draft）** GitHub Release，並呼叫 `release.yml`：跑測試、確認 tag 和 `pyproject.toml` 一致、建置四個檔案、上傳，然後發布成 GitHub **pre-release**，也就是 beta 頻道。裝置看不到草稿。

4. 在維護者的 Mac 上簽章：

   ```bash
   bash deploy/release/sign.sh vX.Y.Z
   ```

   它會下載所有檔案、逐一對照 `SHA256SUMS`、簽署 `SHA256SUMS`，並上傳 `SHA256SUMS.sig`。簽好之後，beta 頻道的裝置會在下次刷新時安裝它。

5. 在 beta 裝置上運作正常後，升級為 stable；stable 頻道的裝置會在下次檢查時安裝：

   ```bash
   gh release edit vX.Y.Z --prerelease=false --latest
   ```

**如果 release 建置失敗**，tag 已經存在，release 會停在草稿。原因在程式之外時（下載失敗、GitHub 問題），在那次執行上按 **Re-run failed jobs**，或對該 tag 執行 Release workflow：

```bash
gh workflow run release.yml --ref vX.Y.Z
```

需要改程式時，不要移動 tag：用 `fix:` commit 合併修正、發布下一個版本，再手動刪掉舊草稿。這個 workflow 絕不會替換已發布的 release 或已簽章草稿裡的檔案。

**如果 release-please job 在建立 tag 之後才失敗**，同一次執行會找到尚未發布的 tag 並呼叫 `release.yml`，之後任何一次 push 到 `develop` 也會，直到目前版本發布為止。所以建置失敗留下的草稿，每次 push 都會再試一次。合併過的 release PR 還沒標上 `autorelease: tagged` 時，這些執行會跳過 release-please（否則可能多出第二個草稿），手動執行 Release workflow 也會失敗。release 發布後，release-please 會在下一次執行標上 label，那次可能顯示一次失敗。如果只有改程式才能修好建置，手動把 label 改成 `autorelease: tagged`，讓 release-please 能發布修正版。如果 release 已經發布，但 PR 上既沒有 `autorelease: pending` 也沒有 `autorelease: tagged`，手動加上 `autorelease: tagged`：release-please 已經找不到它了。

**tag 只會從它的 release commit 發布**：也就是 `develop` 上把 `.release-please-manifest.json` 改成該版本的那個 commit（合併 release PR 就是）。tag 指在別處，或建置途中被移動，`release.yml` 都會失敗。目前版本的 tag 指在別的 commit 時，release-please workflow 也會在 release-please 做任何事之前停下：手動刪掉該 tag 和草稿，再重新執行 workflow。如果它的 release PR 已經標上 `autorelease: tagged`，先把 label 改回 `autorelease: pending`。這個提前檢查看的是執行開始時的 `develop`。之後才指錯的 tag 會改由 `release.yml` 擋下；修復方式相同。

**只需在 repo 設定做一次**（Actions → General）：開啟「Allow GitHub Actions to create and approve pull requests」。不需要額外的 secret。手動推 `vX.Y.Z` tag 仍然會建置並發布 pre-release，作為備用方式：先在 `develop` 上用一個 commit 同時把版本寫進 `pyproject.toml` 和 `.release-please-manifest.json`，再對那個 commit 打 tag。release-please 還沒處理完該版本時，推 tag 或手動對 tag 執行都會失敗；交給 release-please 就好。

### 簽章金鑰（只需做一次）

在第一個 release 打 tag 之前，建立兩把金鑰：

| 金鑰 | 存放位置 | 用來簽 |
|---|---|---|
| 日常金鑰，`~/.ssh/e-pages-release` | 維護者的 Mac | 每一個 release |
| 備用金鑰 | 離線保存：密碼管理器，或收好的 USB 隨身碟 | 只簽「取代遺失或外洩的日常金鑰」的那一個 release |

裝置接受的 release，必須由它**目前執行中**那個版本的 `allowed_signers` 裡任一把金鑰簽章。從一開始就列入備用金鑰，日常金鑰遺失時只需要多發一個版本，不必逐台處理。

1. 建立兩把金鑰，都設定密碼：

   ```bash
   ssh-keygen -t ed25519 -f ~/.ssh/e-pages-release -C e-pages-release
   ssh-keygen -t ed25519 -f ~/e-pages-release-backup -C e-pages-release-backup
   ```

2. 把兩把公鑰都列進 `deploy/release/allowed_signers`：

   ```bash
   for k in ~/.ssh/e-pages-release ~/e-pages-release-backup; do
       echo "e-pages-release namespaces=\"e-pages-release\" $(cat "$k.pub")"
   done >> deploy/release/allowed_signers
   ```

3. 保存備用金鑰：把 `~/e-pages-release-backup`（私鑰檔）存進密碼管理器或 USB 隨身碟，它的密碼另外分開保存。然後從 Mac 上刪除：

   ```bash
   rm ~/e-pages-release-backup ~/e-pages-release-backup.pub
   ```

4. Commit `allowed_signers`，再為第一個 release 打 tag；之後每台裝置都會信任這兩把金鑰。

私鑰絕不放進 repo、CI secrets 或對話中。公鑰不是機密。

### 金鑰遺失或外洩時

用備用金鑰簽一個 release，換掉日常金鑰：

1. 建立新的日常金鑰（上面步驟 1 的第一行）。在 `allowed_signers` 中，把舊的日常金鑰那行換成新的；備用金鑰那行保留。
2. 用 `fix:` commit 合併這個改動，再合併 release PR（見[發布 release](#發布-release)）。release 發布後，暫時把備用金鑰放回 Mac，用它簽章：

   ```bash
   bash deploy/release/sign.sh v0.5.0 --key /path/to/e-pages-release-backup
   rm /path/to/e-pages-release-backup
   ```

3. 裝置用它已經信任的備用金鑰驗證、安裝這個版本，之後就改為信任新的日常金鑰；舊的日常金鑰在任何裝置上都不再有效。新卡不需要額外處理：執行 `prepare.sh` 前先 `git pull` 即可。
4. 如果連備用金鑰也外洩了，用同樣方式建立新的備用金鑰，放進下一個 release，用新的日常金鑰簽章。

在這個版本發布期間一直沒開機的裝置，仍然只信任舊金鑰：用備用金鑰簽的那個 release 必須保留，直到它也更新完成。如果兩把金鑰都遺失，每台裝置都只能手動重裝：透過 SSH 執行 `deploy/install-release.sh`，或重新寫入 SD 卡。

### 只建置不發布

```bash
venv/bin/python -m gcal_epd.build_release             # dist/<label>/
venv/bin/python -m gcal_epd.build_release --out DIR
```

它建置已 commit 的 `HEAD`（未 commit 的修改不會包含，並會警告），而且需要網路：piwheels、PyPI 和 Raspberry Pi OS 的套件庫。在 Actions 頁面對某個分支手動執行 Release workflow 也一樣，檔案會保留為 workflow artifact；對 tag 執行則會發布那個 tag。

### .deb 下載失敗時

`deploy/sdcard/debs.lock` 釘住新卡需要的每個 `.deb` 和它的 SHA-256。套件庫只保留最新版，所以安全更新後釘住的版本會失效。重新釘選、檢查差異、commit（用 `fix:`，才會被發布）：

```bash
venv/bin/python -m gcal_epd.build_release --refresh-debs
git diff deploy/sdcard/debs.lock
```

PiSugar 的套件用網址釘住（PiSugar 在 GitHub 的 release），`--refresh-debs` 不會動它們：要升級時，手動改兩個網址和 SHA-256，再用新卡測試。

---

## 更新運作中的裝置

### 自動更新

安裝成 release 的裝置會自己更新。`gcal-epd.service` 每一次刷新（早上、晚上、排程、開機，或用 `sudo systemctl start gcal-epd.service` 手動刷新都算），都會先執行 `epd-update.service`（`python3 -m gcal_epd.releases update`），再畫面板，所以面板永遠是最新版本畫的（`gcal-epd.service` 設定了 `Wants=epd-update.service`，而它的順序是 `Before=` 刷新）。不管檢查結果是沒有新版本、已更新，還是失敗（例如沒網路），刷新都照常執行。自己直接執行 `gcal_epd.main` 不會檢查更新。沒有新版本時，檢查只會讓刷新晚幾秒；更新最多可以跑 15 分鐘（見[時間限制](#時間限制)），期間面板維持上一次的日曆。它沒有自己的時間表，所以 Pi 就算關機過、或開機時時鐘還沒校正，下一次刷新還是會檢查。用 PiSugar 電池時，更新檢查或刷新正在執行時，電源管理都不會關機；在排隊等待時，最多從上一個工作結束起再等 5 分鐘，避免卡住的排隊把電池耗光。舊版每天 19:01 的 `epd-update.timer`，更新到這個版本時會被移除。步驟如下：

1. 列出 repo 在 GitHub 上的所有 release；
2. 挑出符合裝置頻道、比目前版本新（絕不降版）、而且之前沒在這台失敗過的最新版本；
3. 用**目前執行中**那個版本的 `allowed_signers` 驗證 `SHA256SUMS.sig`，再逐一比對 `SHA256SUMS`；還沒簽章的版本會等到簽好才裝；
4. 建置並切換過去，跟一般安裝一樣（新版本能 import 之前，舊版本照常運作）；
5. 用新版本以 app 使用者身分畫一次日曆，但不推到面板。如果當掉或卡住，就 rollback 回上一個版本，之後也不會再試這個版本。建置連續失敗三次的版本同樣會放棄。

接著，原本在等它的那次刷新會用新版本畫面板（手動啟動的更新會自己啟動一次刷新）；電池供電的 Pi 會在這次刷新後關機。

### 時間限制

每個 unit 都有自己的執行時間上限（`TimeoutStartSec`），從那個 unit 自己開始執行時起算；時間到了，systemd 會停掉這個 unit 的整個 process group（包括 pip 與建置）。在佇列中等待的時間不算，那段由電源管理限制。

| 項目 | 上限 | 時間到時 |
|---|---|---|
| `epd-update.service`：檢查、下載、驗證、建置、試畫 | 15 分鐘（Pi Zero 上實測 7–12 分鐘） | Pi 回到原本執行中的版本（包括 unit）；算一次失敗，同一版本失敗 3 次就放棄；殘留的檔案在下次檢查時清掉；刷新照常用舊版本執行 |
| `gcal-epd.service`：抓日曆與天氣、畫面板 | 3 分鐘 | 被停掉；電源管理照一般刷新後的流程關機 |
| `epd-power.service` 的準備步驟：用 RTC 設定時鐘、排程 | 2 分鐘 | 被停掉；Wi-Fi 設定與刷新照常進行 |
| `epd-button@.service`：PiSugar 按鈕的動作（最多一次刷新） | 3 分鐘 | 被停掉；電源管理照一般刷新後的流程關機 |
| `epd-factory-reset.service`：清除資料、刪 Wi‑Fi、重新開機 | 3 分鐘 | 被停掉；若只清到一半，可能需要再長按一次重置 |
| `epd-reset-expire.service`：確認視窗，然後重畫一次 | 4 分鐘 | 被停掉；若仍持有確認檔會清掉，避免 path unit 反覆啟動 |
| 在佇列中等待開始的刷新或更新檢查 | 上一個 unit 結束（或開機）後 5 分鐘 | 電源管理不再為它保持開機 |

### 頻道

| 頻道 | 接受 | 適合 |
|---|---|---|
| `stable`（預設） | 正式版 | 朋友的裝置 |
| `beta` | 也接受 pre-release | 維護者自己的裝置 |

每台裝置在 `/opt/e-pages/data/config.local.toml` 個別設定：

```toml
[update]
channel = "beta"      # 或 "stable"
enabled = true        # false：關閉自動更新
```

### 手動檢查與更新

```bash
P="sudo env PYTHONPATH=/opt/e-pages/current/src python3 -m gcal_epd.releases"
$P status               # 目前版本、頻道、上次檢查時間與結果
$P update --check       # 有沒有新版本？
$P update               # 立刻更新（關閉自動更新時也可以）
$P update --channel beta
journalctl -u epd-update -n 50
```

`status` 也會列出被拒絕的版本。要重試某個版本，把它從 `/opt/e-pages/data/update-state.json` 的 `rejected` 中刪除。

### 手動安裝、切換與 rollback

從 checkout 安裝（安裝它已 commit 的 `HEAD`）：

```bash
cd ~/google-calendar-api && git pull
bash deploy/install-release.sh
```

從發布的檔案安裝（同一個 release 的程式碼與 wheels 兩個 tar）：

```bash
mkdir -p /tmp/rel && cd /tmp/rel
tar -xzf e-pages-0.2.0.tar.gz && tar -xf e-pages-0.2.0-wheels-cp313-linux_armv6l.tar
sudo env PYTHONPATH=/tmp/rel/src python3 -m gcal_epd.releases install \
    --source e-pages-0.2.0.tar.gz --wheels wheels --user "$USER"
```

新版本建置期間（Pi Zero 上要好幾分鐘），裝置繼續跑舊版本。之後：

```bash
$P list                 # 已安裝的版本，標出 current 和 previous
$P rollback             # 回到上一個版本
$P switch 0.2.0         # 切到任一已安裝的版本
$P prune                # 刪除舊的和未完成的版本
```

`switch` 和 `rollback` 也會用切換過去那個版本的檔案重新安裝 systemd units，讓 units 和程式碼永遠一致。切換在下次刷新或開機時生效。

還在用 git checkout 執行的裝置，用 `bash deploy/install-release.sh --migrate-from ~/google-calendar-api` 搬到這個結構一次即可。在自動更新功能出現前就安裝的裝置，要先手動安裝一次含有這個功能的版本，之後才會自動更新。

---

## 規則與陷阱

| 規則 | 原因 |
|---|---|
| 絕不 commit、印出或記錄 `ics_feeds.toml` 或其中的網址 | 每個網址都是私人日曆的存取憑證 |
| 絕不把簽章私鑰或裝置密碼複製到任何地方 | 私鑰是 release 可信的依據 |
| Wheels 必須是 `linux_armv6l` 或 `any` | ARMv7 的 wheel 在 Pi Zero 上會 "Illegal instruction" 當掉；建置會拒絕它們 |
| 用 Python 的 `tarfile` 打包，不用 Mac 的 `tar` | macOS 會加上延伸屬性和 `._` 檔案 |
| 不要把 `PYTHONPATH` 傳給 release 自己的指令 | 新版本會 import 到安裝程式那份；`installer.child_env()` 會移除它 |
| App 需要 `LG_WD` 指向 `data/` | lgpio 在工作目錄建立 pipe，而 release 目錄是唯讀的 |
| `prepare.sh` 只對從未開機過的卡有效 | cloud-init 每張卡只執行一次 `user-data` |
| `firstboot.sh` 不能依賴網路 | 新裝置在擁有者設定前沒有 Wi-Fi |
