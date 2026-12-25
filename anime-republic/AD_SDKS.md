# 动漫共和国（`com.sdmnfowa.soad.p1`）广告 SDK 全量静态扫描与适配维护文档

> **扫描对象**：`dm.apk`（211.5 MB，14 个 DEX，271 个 Activity，其中 232 个为广告/聚合相关 Activity）  
> **扫描时间**：2026-12-25  
> **适用脚本**：`anime-republic/__init__.py`（双端兼容 `1220×2712` 红米真机与 `720×1280` MuMu 12 模拟器）

---

## 一、聚合层（Mediation）清单（3 套）

| 聚合层 | 包名 | 说明 |
| --- | --- | --- |
| **ToBid / WindMill** | `com.windmill.sdk`、`com.windmill.kuaishou` | Sigmob 旗下聚合层，注册了 61 个 StubActivity 代理各广告源 |
| **BeiZi Fusion** | `com.beizi.fusion` | 倍孜融合聚合层，内置自有广告插件 ASNP（`bsyad_plg_*`） |
| **GroMore / MSdk** | `com.bytedance.msdk` | 穿山甲融合聚合层（`TTDelegateActivity` / `TTTransparentActivity`） |

---

## 二、全量广告 SDK 清单（7 家）与宿主悬浮条

### 1. 快手联盟 Kuaishou（`com.kwad.sdk`）
- **核心 Activity**：`KsRewardVideoActivity`、`KSRewardLandScapeVideoActivity`、`KsFullScreenVideoActivity`、`KsFullScreenLandScapeVideoActivity`、`AdWebViewActivity`、`WebPageActivity`、`FeedDownloadActivity`
- **原生关闭 / 跳过控件 ID**：
  `ksad_end_close_btn`、`ksad_close_btn`、`ksad_detail_close_btn`、`ksad_right_close`、`ksad_ad_endcard_close_root`、`ksad_live_end_page_close_btn`、`ksad_live_subscribe_end_btn_close`、`ksad_reward_order_end_btn_close`、`ksad_interstitial_close_outer`、`ksad_skip_view_skip`、`ksad_skip_icon`、`ksad_web_tip_close_btn`、`ksad_kwad_web_navi_close`、`ksad_auto_close_btn`、`ksad_top_toolbar_close_tip`
- **倒计时控件 ID**：`ksad_video_count_down`、`ksad_total_count_down_text`、`ksad_reward_deep_task_count_down`、`ksad_skip_view_timer`
- **次级促销/下载弹窗关闭 ID**：`ksad_reward_jinniu_dialog_btn_close`、`ksad_reward_order_dialog_btn_close`、`ksad_live_subscribe_dialog_btn_close`、`ksad_card_close`、`ksad_card_app_close`、`ksad_install_cancel`、`ksad_install_tips_close`
- **退出挽留弹窗控件与文案**：
  - 继续观看（未领奖前必点）：`ksad_continue_btn`、`ksad_reward_time_close_dialog_btn_continue`、`ksad_reward_close_extend_dialog_btn_continue`、`ksad_reward_task_dialog_continue`、`ksad_reward_jinniu_dialog_btn_continue`、`ksad_interstitial_intercept_dialog_btn_continue`、`ksad_live_subscribe_dialog_btn_continue`、`ksad_web_exit_intercept_positive_btn`（文案：`留下看看` / `继续观看`）
  - 放弃退出（**仅已领奖后可点**）：`ksad_reward_time_close_dialog_btn_deny`、`ksad_reward_close_extend_dialog_btn_deny`、`ksad_reward_task_dialog_abandon`、`ksad_reward_jinniu_dialog_btn_deny`、`ksad_interstitial_intercept_dialog_btn_deny`、`ksad_web_exit_intercept_negative_btn`（文案：`残忍离开` / `坚持退出`）
- **脚本处理策略**：
  - 识别「看 X 秒可直接拿奖励 / 点击跳转拿奖励 / 点击下载拿奖励」时主动点击并按解析时长在第三方 App 停留后拉回；
  - 奖励达成或进入落地页后，优先通过 `AD_CLOSE_IDS` 原生关闭，其次 OCR 顶栏「跳过」/「关闭」/「×」，最后使用动态比例右上角兜底坐标。

---

### 2. 倍孜 BeiZi（`com.beizi.ad`）+ BeiZi Fusion ASNP（`com.beizi.fusion` / `bsyad_plg_*`）
- **核心 Activity**：
  - BeiZi：`BeiZiNewRewardVideoActivity`、`BeiZiNewInterstitialActivity`、`BeiZiLandingActivity`、`BeiZiLandingPageActivity`、`BeiZiNewLandingPageActivity`、`BeiZiDownloadDialogActivity`、`DownloadAppInfoActivity`
  - ASNP：`ASNPRewardVideoActivity`、`ASNPAdActivity`、`ASNPLandingPageActivity`、`ASNPDownloadPromptActivity`、`ASNPDlInfoDetailActivity`
- **原生关闭 / 跳过控件 ID**：
  - BeiZi：`beizi_reward_video_ad_end_car_close_tv`、`beizi_reward_video_ad_get_rewards_close_tv`（注意：播放中显示 `观看24秒广告领取奖励`，**不可在带倒计时数字时误点**）、`beizi_interstitial_ad_close_iv`、`beizi_close`、`beizi_close_view`
  - ASNP：`bsyad_plg_iv_ad_close`、`bsyad_plg_iv_close`、`bsyad_plg_iv_patch_close`、`bsyad_plg_tv_skip`、`bsyad_plg_btn_circle_skip`
- **倒计时控件 ID**：`beizi_reward_video_ad_get_rewards_close_tv`、`bsyad_plg_tv_countdown`、`bsyad_plg_btn_skip_countdown`
- **关键中途弹窗逻辑（重点防坑）**：
  - **BeiZi 提前领奖遮罩弹窗**（`beizi_reward_video_privilege_dialog_container_ll` / `beizi_custom_reward_video_privilege_dialog_container_ll`）：
    - 弹出「点击进入浏览5秒 提前领奖 / 机会只有一次！ / 抓住机会 领取奖励」遮罩，并将主视频倒计时暂停。
    - 按钮 `beizi_reward_video_privilege_dialog_interaction_container_ll`（文案「提前领奖」/「继续领奖」）会跳落地页或外链；
    - 按钮 `beizi_reward_video_cancel_privilege_dialog_tv`（文案「**残忍离开**」）的真实语义是 **取消提前领奖遮罩弹窗并恢复主视频正常倒计时**（与快手/Sigmob 退出挽留弹窗的「残忍离开」含义完全不同！）。
  - **ASNP 加速机会弹窗（qget）**：`bsyad_plg_reward_qget_close` / `bsyad_plg_tv_cancel` 关闭弹窗；文案含 `获取加速机会`、`浏览广告%d秒，奖励立即到账！`、`%d秒后自动放弃继续看视频`。
  - **ASNP 强制点击浏览型（hcli）**：文案 `点击浏览%d秒可获得奖励`、`点击继续浏览%d秒可获得奖励`、`点击可获得奖励`，需主动点击跳转。
  - **ASNP 领奖完成文案**：`奖励已发放`、`已完成观看任务，提前获得奖励`、`恭喜获得奖励`、`恭喜提前获得奖励继续看视频`。
  - **下载/合规弹窗关闭 ID**：`beizi_download_dialog_close_iv`、`beizi_download_dialog_market_cancel_tv`、`adscope_download_dialog_close_iv`、`adscope_custom_dialog_cancel_tv`。
- **脚本处理策略**：
  - 通过 `PRIVILEGE_CANCEL_IDS` 原生通道 + OCR 上下文精确区分 BeiZi 提前领奖弹窗，优先点击 `beizi_reward_video_cancel_privilege_dialog_tv` / `bsyad_plg_reward_qget_close` 关闭遮罩，安全恢复主视频倒计时，避免掉入应用内 WebView / 外部跳转死循环；
  - 对 ASNP 强制 `hcli` 文案仍执行主动点击浏览与拉回。

---

### 3. Sigmob（`com.sigmob.sdk`）
- **核心 Activity**：`AdActivity`、`PortraitAdActivity`、`LandscapeAdActivity`、`TransparentAdActivity`、`PortraitTransparentAdActivity`、`LandscapeTransparentAdActivity`、`QuickRewardVideoActivity`
- **原生关闭 / 倒计时 ID**：`sig_ad_close`、`sig_ad_rl_close`、`sig_native_video_back`、`sig_native_video_back_rl`、`sig_ad_timer`
- **退出挽留弹窗文案**：
  - 标题：`要放弃领取奖励吗?`
  - 内容：`仅需再浏览 _SEC_ 秒广告，即可领取奖励`
  - 按钮：`继续观看`（`sig_close_ad_cancel`，未领奖前必点）、`关闭广告`（`sig_close_ad_ok`，仅已领奖后可点）
- **脚本处理策略**：原生 `sig_ad_close` / `sig_ad_rl_close` 关闭 + OCR 挽留弹窗区分（未领奖点「继续观看」，已领奖点「关闭广告」）。

---

### 4. 美数 Meishu（`com.meishu.sdk`）
- **核心 Activity**：`MeishuRewardVideoPlayerActivity`、`MeishuRewardH5Activity`、`SdkInterstitialActivity`、`MeishuWebviewActivity`、`MeishuDetailActivity`、`MeishuAlertDialogActivity`、`MeishuOpenDeepLinkActivity`
- **原生关闭 / 跳过 / 倒计时 ID**：`ms_reward_close_button`、`ms_reward_close_button_parent`、`ms_reward_skip_button`、`ms_skipView`、`ms_skipView_container`、`ms_btn_close`、`ms_img_close`、`ms_interstitial_v2_close`、`ms_reward_back`、`ms_reward_back_layout`、`ms_instream_count_down`
- **下载/弹窗取消 ID**：`ms_dialog_meishu_download_cancel`、`ms_dialog_close`、`ms_ic_back`
- **脚本处理策略**：纳入 `AD_CLOSE_IDS`、`SUB_DIALOG_DISMISS_IDS` 与 `COUNTDOWN_IDS` 原生匹配，并配合 OCR 兜底。

---

### 5. 穿山甲 CSJ / Pangle（`com.bytedance.sdk.openadsdk` / `com.bytedance.pangle`）
- **核心 Activity**：`TTRewardVideoActivity`、`TTRewardVideoLandscapeActivity`、`TTFullScreenVideoActivity`、`TTFullScreenVideoLandscapeActivity`、`TTWebPageActivity`、`TTVideoWebPageActivity`、`TTNativePageActivity`、`TTDelegateActivity`
- **UI 特点**：通过 Pangle 动态插件加载布局，`resources.arsc` 中无静态 `tt_*` ID。
- **关键文案**：`已获得奖励`、`领取成功`、`跳过`、`关闭`、`继续观看`、`坚持退出`、`再看一个获取更多奖励`、`恭喜您已经获得奖励，是否要继续观看视频，再得超值奖励`。
- **脚本处理策略**：通过 OCR 识别奖励达成与顶栏关闭；当奖励已获得后弹出「再看一个 / 是否要继续观看」时，主动点击「坚持退出 / 残忍离开 / 退出」结束广告，不进入二段视频。

---

### 6. 优量汇 GDT 腾讯广告（`com.qq.e`）
- **核心 Activity**：`RewardvideoPortraitADActivity`、`RewardvideoLandscapeADActivity`、`PortraitADActivity`、`LandscapeADActivity`、`ADActivity`、`DialogActivity`
- **UI 特点**：动态构建 View / WebView，静态资源表无固定 ID。
- **关键文案**：`恭喜已获得奖励`、`已获得奖励`、`已领取奖励`、`跳过`、`关闭`、`继续观看`、`放弃奖励`、`坚持退出`。
- **脚本处理策略**：OCR 状态机识别领奖完成态、挽留弹窗与顶栏关闭按钮，并配合右上角动态比例坐标兜底。

---

### 7. 百度百青藤 MobAds（`com.baidu.mobads`）
- **核心 Activity**：`MobRewardVideoActivity`、`AppActivity`、`BdShellActivity`
- **UI 特点**：动态插件渲染，无静态 XML ID。
- **脚本处理策略**：与 GDT / CSJ 共用 OCR 通用完成态、挽留弹窗、倒计时停滞检测与顶栏关闭兜底逻辑。

---

### 8. 宿主自带顶栏悬浮条（`com.sdmnfowa.soad.p1`）
- **现象**：部分激励广告左上角会出现宿主绘制的无 ID `TextView`：播放中显示 `关闭 ×`，领奖后显示 `已获得奖励 · 关闭 ×`。
- **脚本处理策略**：
  - 看到 `已获得奖励 · 关闭 ×` 时直接标记 `reward_earned = True` 并点击关闭；
  - 倒计时仍在正常递减时，**绝不提前点击**左上角普通 `关闭 ×`，避免中途放弃奖励。

---

## 三、通用防卡死与双端兼容机制

1. **原生 ID + OCR 双通道**：`find_first_node_by_ids()` 一次扫描控件树按优先级匹配，解决纯 OCR 漏识图标 `×` 的问题；OCR 负责动态插件 SDK（穿山甲/优量汇/百度）及视频播放中 `uiautomator` 无法 idle 的场景。
2. **通用倒计时停滞检测**：每轮提取顶栏倒计时秒数（`extract_countdown_sec()`）；若同一秒数连续停滞 `>= 8s` 且未领奖，自动排查并点击「继续观看 / 留下看看 / 残忍离开（遮罩区）/ 互动跳转」类按钮解除冻结。
3. **动态分辨率适配**：所有坐标与容差均基于 `get_screen_size()` 动态比例 `rx()` / `ry()` 计算，同一份脚本兼容 `1220×2712` 红米真机与 `720×1280` MuMu 12 模拟器。
4. **严格任务范围**：仅执行「每日签到 + 签到翻倍」「看视频领 SVIP (3/3)」「看广告领金币 (3/3)」，绝不触发排除项。
