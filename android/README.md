# ncmp mobile（Android）

Android 客户端。**完整的功能说明、使用教程、常见问题请见仓库根目录的 [README](../README.md)**；这里只保留 Android 开发相关内容。

## 环境

- JDK 17+
- Android SDK：`platforms;android-34`、`build-tools;34.0.0`、`platform-tools`
- SDK 位置通过 `ANDROID_HOME` 环境变量或 `local.properties`（`sdk.dir=...`）指定

## 构建

在**仓库根目录**执行一键打包（产物：`dist/android/ncmp-mobile.apk`）：

```bash
build_android.bat
```

或在本目录用 Gradle：

```bash
./gradlew :app:assembleDebug
# 产物：app/build/outputs/apk/debug/app-debug.apk
```

> 首次构建会通过 Gradle wrapper 下载 Gradle 8.7（腾讯镜像）；依赖走 `settings.gradle.kts` 中的阿里云 Maven 镜像。

## 签名

**release 包用固定密钥库**：`android/ncmp-release.jks`（4096 位 RSA，有效期 30 年）。

密钥库文件入库，密码走环境变量 / GitHub Secrets：

| 环境变量 | 说明 |
|---|---|
| `NCMP_KEYSTORE_PASSWORD` | 密钥库密码（必需） |
| `NCMP_KEY_ALIAS` | 别名，默认 `ncmp` |
| `NCMP_KEY_PASSWORD` | 密钥密码，默认同库密码 |

本地出包：

```bash
set NCMP_KEYSTORE_PASSWORD=你的密码
gradlew :app:assembleRelease
# 产物：app/build/outputs/apk/release/app-release.apk
```

没配密码时 `signingConfigs.release` 留空，Gradle 回落到 debug 签名——
本地调试仍能出包，但**这样的包不能发**：debug 签名用的是
`~/.android/debug.keystore`，CI 每次跑在新机器上都会重新生成，
签名每次都不同，用户升级时会遇到「签名不一致，需卸载后重装」。

证书指纹（升级排查用）：

```
SHA-256: bac049f4126ddb718dcc9c3ebfdaec3155c54cf83a3a49135afa0c21539b08f9
SHA-1:   8206ab85b862ac34fb559344e409015a6b6a5536
```

> 密钥库丢了就再也签不出同签名的包，所有用户只能卸载重装（本地数据会丢）。
> 建议把 `ncmp-release.jks` 和密码一起备份到密码管理器。

## 目录结构

```
app/src/main/java/com/ncmp/mobile/
├── MainActivity.kt        入口（通知权限申请）
├── TaskService.kt         前台服务：后台执行任务（WakeLock + 常驻通知）
├── AlarmReceiver.kt       定时闹钟触发 / 开机重排
├── data/
│   ├── NeteaseCrypto.kt   WeAPI / EAPI / AES / RSA 加密
│   ├── NeteaseApi.kt      HTTP 客户端（登录 + 任务 + 积分接口）
│   ├── TaskRunner.kt      任务编排 + 失败分类 + 额外任务补跑
│   ├── TaskBus.kt         任务状态中转（服务 → 界面）
│   ├── TaskHistory.kt     打卡记录存储 + 按天聚合
│   ├── TrackLog.kt        按曲目记录（歌名/分数/批注）+ 统计
│   ├── Notes.kt           批注生成（与桌面端 core/notes 同一套语料）
│   ├── PartnerTitles.kt   合伙人称号换算（320 / 400 / 480）
│   ├── Models.kt          数据模型（Work / TrackItem / TaskConfig）
│   ├── AlarmScheduler.kt  每日定时（AlarmManager）
│   └── SessionStore.kt    Cookie / 配置加密存储
└── ui/
    ├── Screens.kt         登录 / 今日 / 记录 / 关于
    ├── AppViewModel.kt    界面状态
    ├── Qr.kt              二维码
    ├── theme/             配色（跟随系统深浅色）
    └── widgets/           分段电平表、年度打卡格子图
```

## 说明

- 核心逻辑（加密、接口、评分策略）与桌面端 `core/` 逐行对应
- 评分时可同时提交一条批注（默认关闭，需在设置里手动打开并保存）：本地模板生成，三套语气（克制 / 热络 / 简短）× 三档长度（简短 / 标准 / 详细）
- 额外任务单首失败会跳过，整轮结束后自动补跑一轮；服务端提示「今日没有更多可评定歌曲」时按完成处理
- 同一天重跑会先读本地记录：额度缓存命中或本地账本已评满时直接跳过额外阶段，不再等待、不再发评分请求
- 结果不明的评分只查一次服务端确认，**不重复提交**；日志中的 key / Cookie 会被遮蔽
- 「今日」页的曲目表先摆出当天已放出的曲目（基础 + 额外）；基础 5 首评完后自动补到 20 首，服务端拒绝的作品标为「跳过」
- 「记录」页：年度打卡图（点一下放大横看）、连续 / 累计曲目 / 累计批注、口味曲线、最近曲目；
  「合伙人」可手动刷新积分与称号
- 「关于」页：版本、项目主页 / 更新与下载（直达国内镜像的 Releases 取链页）、
  致谢（ACAne0320/ncmp · 3899/ncmm）、免责声明
- 启动时查一次 GitHub Releases：发现新版本弹窗提示，可打开下载页；同一版本只提醒一次，不自动下载或安装
- 曲目明细里，服务端标为已评过的歌会自动补进本机记录（电脑端评过的歌也能看到）
- 配色跟随系统深浅色（与桌面端同一套语义）
- Cookie 存 Android Keystore 加密的 SharedPreferences
- 本项目为**非官方**第三方程序，仅供个人学习、研究和技术交流，使用风险自负
